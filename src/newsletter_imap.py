"""Read subscribed newsletters from the project Gmail inbox over IMAP (read-only) and keep article links.

Credentials, either:
  - BC53_NEWSLETTER_ADDRESS and BC53_GMAIL_APP_PASSWORD (a Google app password, 2-step verification on): IMAP; or
  - BC53_NEWSLETTER_OAUTH_REFRESH_TOKEN (scope gmail.readonly, from gmail_auth.py) with BC53_GMAIL_OAUTH_CLIENT_ID/SECRET:
    the Gmail API (19/11/2026). Same reading rules either way.

How a weekly run reads mail
1. Open "All Mail" read-only (found by its \\All flag, so Gmail filters that archive or label mail do not hide it);
   messages are fetched with BODY.PEEK and keep their unread state.
2. For each route, search SINCE <look-back> FROM <each sender>; at most 60 messages per sender.
3. Skip transactional mail by subject: confirmations, welcomes, account mail, promotions.
4. In the remaining mail, keep only links whose real target is on the publisher hosts of the route:
   - query wrappers are unwrapped (?url= / ?u= / ?redirect= ...);
   - tracking links that carry the target base64-encoded in a path segment are decoded (VnExpress /lnk/...);
   - other tracking links are dropped. They are personal to the inbox and must never be stored.
5. Drop unsubscribe, preference, account, "view in browser", social and app-store links by URL and by label in several
   languages. Nothing from a newsletter is ever requested except article pages on the publisher hosts.
6. Merge the labels of one target (image link + headline + "Read more") and keep the headline as title.
7. Routes with `min_relevance` (general newsletters such as a daily news digest) keep only links whose headline has
   a topic term (relevance.assess); topic newsletters keep every article link.

Mail content is untrusted data: nothing in it is followed or obeyed beyond these rules.
"""
import base64
import email
import imaplib
import re
from datetime import timedelta
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import parse_qs, urlsplit, urlunsplit

from record_contract import generic_title
from relevance import assess

SKIP = re.compile(
    r"unsub|unsuscri|désinscri|desinscri|desabonn|désabonn|afmeld|uitschrijv|abmeld|abbestell|disiscri|cancella|"
    r"dừng nhận|hủy đăng ký|huỷ đăng ký|opt.?out|preferen|manage|account|login|sign.?in|privacy|/token/|"
    r"view.in.(your.)?browser|web.?version|webversie|online.version|version en ligne|xem trên trình duyệt|"
    r"im browser|nel browser|newsletters?/page/|facebook|twitter|x\.com/|linkedin|instagram|youtube|tiktok|whatsapp|"
    r"telegram|apps\.apple|play\.google|docs\.google|mailto:|tel:|terms|điều khoản|dieu-khoan|conditions|impressum|"
    r"mentions.l[ée]gales|cookie|contact|advertis|quảng cáo|subscribe|abonne|abbonati|abonnier|gift", re.I)
TRANSACTIONAL = re.compile(
    r"confirm|verify|verif|welcome|bienvenue|benvenut|willkommen|welkom|bevestig|anmeldung|bestätig|registr|"
    r"account|password|xác nhận|cảm ơn bạn đã đăng ký|chào mừng|thanks for (signing|subscrib)|thank you for subscrib|"
    r"offre exclusive|almost there|scarica la tua copia", re.I)
WRAPPER_KEYS = {"url", "u", "redirect", "redirect_url", "target", "dest", "destination", "link", "r"}
LEVELS = {"low": 0, "medium": 1, "high": 2}


def _text(value):
    try:
        return str(make_header(decode_header(value or "")))
    except (UnicodeDecodeError, LookupError):
        return value or ""


def _html(message):
    for part in message.walk() if message.is_multipart() else [message]:
        if part.get_content_type() == "text/html":
            payload = part.get_payload(decode=True) or b""
            return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    return ""


def _allowed(host, hosts):
    return bool(host) and any(host == h or host.endswith("." + h) for h in hosts)


def _decoded_segments(path):
    """Targets hidden base64-encoded in path segments of a tracking link."""
    for segment in reversed(path.split("/")):
        if len(segment) < 16:
            continue
        try:
            value = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue
        if value.startswith(("http://", "https://")):
            yield value


def target(href, hosts):
    """Clean article URL on an allowed host, or None. Tracking links are unwrapped or dropped, never kept."""
    candidates = [unescape(href).strip()]
    for _ in range(3):
        if not candidates:
            return None
        url = candidates.pop(0)
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            continue
        if _allowed(parsed.hostname, hosts) and not _decoded_list(parsed.path):
            query = [(k, v) for k, v in parse_qs(parsed.query).items()
                     if not k.lower().startswith(("utm_", "mc_", "_hs", "hs", "fbclid", "gclid", "ref"))]
            return urlunsplit(("https", parsed.hostname, parsed.path.rstrip("/") or "/",
                               "&".join(f"{k}={v[0]}" for k, v in query), ""))
        candidates += [v[0] for k, v in parse_qs(parsed.query).items() if k.lower() in WRAPPER_KEYS]
        candidates += _decoded_list(parsed.path)
    return None


def _decoded_list(path):
    return list(_decoded_segments(path))


def message_rows(raw, source):
    """Article rows of one newsletter message; [] for transactional mail."""
    message = email.message_from_bytes(raw)
    subject = _text(message.get("Subject"))
    if TRANSACTIONAL.search(subject):
        return []
    message_id = (message.get("Message-ID") or "").strip()
    try:
        received = parsedate_to_datetime(message.get("Date")).isoformat()
    except (TypeError, ValueError):
        received = None
    html = _html(message)
    labels, contexts = {}, {}
    previous_end = 0
    for match in ANCHOR.finditer(html):
        href, label = match.group(1), match.group(2)
        # Text between the previous link and this one: digests often put the headline and summary there and
        # end with a "Read more" button (<p><strong>Headline</strong> summary</p><a>Xem thêm</a>).
        before = html[previous_end:match.start()]
        previous_end = match.end()
        text = _plain(label)
        if SKIP.search(href) or SKIP.search(text):
            continue
        url = target(href, source["link_hosts"])
        if not url or urlsplit(url).path in {"", "/"} or SKIP.search(url):
            continue
        labels.setdefault(url, []).append(text)
        context = _context(before)
        if context and url not in contexts:
            contexts[url] = context
    rows = []
    minimum = LEVELS.get(source.get("min_relevance") or "low", 0)
    for url, texts in labels.items():
        titles = [t for t in texts if len(t) >= 15 and not generic_title(t)]
        headline, summary = contexts.get(url, (None, None))
        title = max(titles, key=len) if titles else headline
        if not title:
            continue
        row = dict(url=url, title=title[:300], kind="article", published_at=received, date_basis="newsletter_received",
                   newsletter_subject=subject[:200], native_id=message_id, publisher=source.get("publisher"))
        # The paragraph before a link describes it only when the headline is in it (not an intro paragraph).
        if summary and title[:20] in summary:
            row.update(evidence_excerpt=summary[:1000], text_scope="feed_summary")
        if LEVELS[assess(row)["relevance_hint"]] >= minimum:
            rows.append(row)
    return rows


ANCHOR = re.compile(r'<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)


def _plain(markup):
    markup = re.sub(r"<!--.*?-->|<(style|script)\b.*?</\1>", " ", markup, flags=re.S | re.I)
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", markup)).replace("​", " ").split())


def _context(before):
    """(headline, summary) from the last paragraph before a link: bold/heading text is the headline."""
    block = before[-1500:]
    paragraphs = re.findall(r"<(p|h[1-4]|div)\b[^>]*>(.*?)</\1>", block, re.I | re.S)
    if not paragraphs:
        return None
    inner = paragraphs[-1][1]
    summary = _plain(inner)
    if len(summary) < 15:
        return None
    strong = re.search(r"<(strong|b|h[1-4])\b[^>]*>(.*?)</\1>", inner, re.I | re.S)
    headline = _plain(strong.group(2)) if strong else None
    if not headline or len(headline) < 15:
        headline = re.split(r"(?<=[.!?])\s", summary, maxsplit=1)[0][:200]
    return headline, summary


def _all_mail(box):
    """Name of Gmail's All Mail folder (localized names differ; the \\All flag does not)."""
    status, folders = box.list()
    for line in folders or []:
        text = line.decode("utf-8", "replace")
        if "\\All" in text:
            return text.rsplit(' "/" ', 1)[-1]
    return "INBOX"


GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def _http_json(url, data=None, token=None, timeout=40):
    import json
    from urllib.request import Request, urlopen
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with urlopen(Request(url, data=data, headers=headers), timeout=timeout) as response:
        return json.load(response)


def api_token(env, http=None):
    """Access token for the newsletter inbox from its read-only refresh token (scope gmail.readonly)."""
    from urllib.parse import urlencode
    http = http or _http_json
    body = urlencode(dict(client_id=env["BC53_GMAIL_OAUTH_CLIENT_ID"].strip(),
                          client_secret=env["BC53_GMAIL_OAUTH_CLIENT_SECRET"].strip(),
                          refresh_token=env["BC53_NEWSLETTER_OAUTH_REFRESH_TOKEN"].strip(),
                          grant_type="refresh_token")).encode()
    return http(TOKEN_URL, data=body)["access_token"]


def oauth_ready(env):
    return all((env.get(name) or "").strip() for name in
               ("BC53_NEWSLETTER_OAUTH_REFRESH_TOKEN", "BC53_GMAIL_OAUTH_CLIENT_ID", "BC53_GMAIL_OAUTH_CLIENT_SECRET"))


def collect_newsletter_api(source, cutoff, limit, env, http=None):
    """Same rules as the IMAP reader, through the Gmail API (19/11/2026): read-only scope, all mail except spam and
    trash, messages fetched in raw form and parsed by message_rows. Nothing is marked read or changed."""
    from urllib.parse import quote, urlencode
    http = http or _http_json
    token = api_token(env, http)
    after = (cutoff - timedelta(days=1)).strftime("%Y/%m/%d")
    rows, seen = [], set()
    for sender in source["senders"]:
        if not re.fullmatch(r"[A-Za-z0-9@._+ -]{3,100}", sender):
            raise ValueError("invalid sender filter")
        listing = http(f"{GMAIL_API}/messages?" + urlencode({"q": f'from:"{sender}" after:{after}', "maxResults": 60}),
                       token=token)
        for message in listing.get("messages") or []:
            if message["id"] in seen:
                continue
            seen.add(message["id"])
            raw = http(f"{GMAIL_API}/messages/{quote(message['id'])}?format=raw", token=token).get("raw")
            if raw:
                rows += message_rows(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), source)
    return list({row["url"]: row for row in rows}.values())[:limit]


def collect_newsletter(source, cutoff, limit, env):
    if oauth_ready(env) and not (env.get("BC53_GMAIL_APP_PASSWORD") or "").strip():
        return collect_newsletter_api(source, cutoff, limit, env)
    address, password = env.get("BC53_NEWSLETTER_ADDRESS", "").strip(), "".join(env.get("BC53_GMAIL_APP_PASSWORD", "").split())
    if not address or not password:
        raise ValueError("missing BC53_NEWSLETTER_ADDRESS or BC53_GMAIL_APP_PASSWORD")
    since = (cutoff - timedelta(days=1)).strftime("%d-%b-%Y")
    rows, seen = [], set()
    with imaplib.IMAP4_SSL("imap.gmail.com", timeout=40) as box:
        box.login(address, password)
        box.select(_all_mail(box), readonly=True)
        for sender in source["senders"]:
            if not re.fullmatch(r"[A-Za-z0-9@._+ -]{3,100}", sender):
                raise ValueError("invalid sender filter")
            status, data = box.search(None, "SINCE", since, "FROM", f'"{sender}"')
            if status != "OK":
                continue
            for number in data[0].split()[-60:]:
                if number in seen:
                    continue
                seen.add(number)
                status, parts = box.fetch(number, "(BODY.PEEK[])")
                if status == "OK" and parts and isinstance(parts[0], tuple):
                    rows += message_rows(parts[0][1], source)
    return list({row["url"]: row for row in rows}.values())[:limit]
