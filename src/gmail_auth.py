"""Get a read-only Gmail refresh token for the newsletter inbox and save it to .env (19/11/2026).

    python -X utf8 -B gmail_auth.py                      # BC53_NEWSLETTER_ADDRESS, gmail.readonly
    python -X utf8 -B gmail_auth.py --account reader@example.com --env-name BC53_OTHER_REFRESH_TOKEN
    python -X utf8 -B gmail_auth.py --send                # token GỬI báo cáo (gmail.send) cho BC53_GMAIL_ADDRESS (26/11)

A browser opens Google's consent page. The owner signs in there (this script never sees a password) and allows
"Read your email messages and settings". Google sends the code back to a one-time local address on 127.0.0.1;
the script exchanges it, checks that the token belongs to the expected account, and writes only the refresh token
to .env. Uses the OAuth client already in .env (BC53_GMAIL_OAUTH_CLIENT_ID/SECRET). The client must allow
loopback redirects (type "Desktop app"); with a "Web application" client Google shows redirect_uri_mismatch, and
the token can be made in the OAuth Playground instead (docs/NoteUpdate.md, 19/11/2026).
"""
import argparse
import base64
import hashlib
import http.server
import json
import os
import secrets
import socket
import threading
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
PROFILE = "https://gmail.googleapis.com/gmail/v1/users/me/profile"


def dotenv():
    values = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.partition("=")
        if sep and not name.strip().startswith("#"):
            values[name.strip()] = value.strip()
    return values


def save(name, value, note):
    path = ROOT / ".env"
    lines = [l for l in path.read_text(encoding="utf-8-sig").splitlines() if not l.startswith(name + "=")]
    lines += [f"# {note}", f"{name}={value}"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--account")
    parser.add_argument("--env-name")
    parser.add_argument("--send", action="store_true", help="token to send the report (gmail.send) instead of read-only")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    env = {**dotenv(), **os.environ}
    account_var = "BC53_GMAIL_ADDRESS" if args.send else "BC53_NEWSLETTER_ADDRESS"
    args.account = args.account or env.get(account_var, "").strip()
    if not args.account:
        parser.error(f"Thiết lập {account_var} trong .env hoặc dùng --account.")
    args.env_name = args.env_name or ("BC53_GMAIL_OAUTH_REFRESH_TOKEN" if args.send else "BC53_NEWSLETTER_OAUTH_REFRESH_TOKEN")
    # gmail.send cannot read the profile, so the account is checked from the OpenID e-mail instead.
    scope = f"{SEND_SCOPE} openid email" if args.send else SCOPE
    wanted = SEND_SCOPE if args.send else SCOPE
    client_id, secret = env["BC53_GMAIL_OAUTH_CLIENT_ID"], env["BC53_GMAIL_OAUTH_CLIENT_SECRET"]
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    redirect = f"http://127.0.0.1:{port}/"
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(16)
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if query.get("state", [""])[0] == state:
                result.update({k: v[0] for k, v in query.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<p>BC53: đã nhận phản hồi của Google. Có thể đóng tab này.</p>".encode("utf-8"))

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", port), Handler)
    server.timeout = args.timeout
    url = AUTH + "?" + urllib.parse.urlencode(dict(
        client_id=client_id, redirect_uri=redirect, response_type="code", scope=scope, access_type="offline",
        prompt="consent", login_hint=args.account, state=state, code_challenge=challenge,
        code_challenge_method="S256"))
    print(f"Mở trình duyệt để {args.account} đồng ý quyền {'gửi thư' if args.send else 'chỉ đọc'} Gmail. Nếu không tự mở, dán link này vào trình duyệt:")
    print(url, flush=True)
    webbrowser.open(url)
    thread = threading.Thread(target=server.handle_request)
    thread.start()
    thread.join(args.timeout + 5)
    server.server_close()
    if "code" not in result:
        raise SystemExit(f"Không nhận được mã từ Google ({result.get('error') or 'hết giờ'}).")
    body = urllib.parse.urlencode(dict(code=result["code"], client_id=client_id, client_secret=secret,
                                       redirect_uri=redirect, grant_type="authorization_code",
                                       code_verifier=verifier)).encode()
    token = json.load(urllib.request.urlopen(urllib.request.Request(TOKEN, data=body), timeout=30))
    if wanted not in token.get("scope", "") or not token.get("refresh_token"):
        raise SystemExit(f"Google không cấp quyền {wanted.rsplit('/', 1)[1]} hoặc không trả refresh token.")
    if args.send:
        part = token.get("id_token", "..").split(".")[1]
        owner = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("email", "")
        note = "Gmail send token"
    else:
        profile = json.load(urllib.request.urlopen(urllib.request.Request(
            PROFILE, headers={"Authorization": f"Bearer {token['access_token']}"}), timeout=30))
        owner, note = profile.get("emailAddress", ""), "Gmail read-only token"
    if owner.lower() != args.account.lower():
        raise SystemExit(f"Token thuộc {owner}, không phải {args.account}; không lưu.")
    save(args.env_name, token["refresh_token"], f"{note} for {args.account} (gmail_auth.py)")
    print(f"Đã lưu {args.env_name} cho {args.account}.")


if __name__ == "__main__":
    main()
