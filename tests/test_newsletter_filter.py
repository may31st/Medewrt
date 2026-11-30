"""Newsletter mail filtering: tracking links, unsubscribe safety, digest headlines, transactional mail, topic gate."""
import base64
import unittest
from email.message import EmailMessage

from newsletter_imap import message_rows, target


def b64(url):
    return base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")


def mail(html, subject="Tin đáng chú ý hôm nay"):
    message = EmailMessage()
    message["Subject"], message["Date"], message["Message-ID"] = subject, "Mon, 16 Nov 2026 08:00:00 +0700", "<m1@x>"
    message.set_content("plain")
    message.add_alternative(html, subtype="html")
    return bytes(message)


TRACK = "https://newsletters.vnexpress.net/lnk/AcYAAFPGDbEAAc/9/HrDy47rwSw/"
DIGEST = f"""
<p>Dưới đây là các tin tức nổi bật trên VnExpress hôm nay.</p>
<a href="{TRACK}{b64('https://vnexpress.net/newsletters/page/11233701')}">Xem trên trình duyệt</a>
<a href="{TRACK}{b64('https://vnexpress.net/me-ở-cữ-dung-cach-5145001.html')}">Mẹ ở cữ đúng cách sau sinh mổ</a>
<a href="{TRACK}{b64('https://vnexpress.net/me-ở-cữ-dung-cach-5145001.html')}"><img src="x.jpg"></a>
<div><p><strong>Trung tâm chăm sóc sau sinh mở rộng tại Hà Nội</strong> nhu cầu tăng mạnh.</p>
<a href="{TRACK}{b64('https://vnexpress.net/trung-tam-cham-soc-sau-sinh-5145002.html?utm_source=nl')}">Xem thêm</a></div>
<div><p><strong>Cựu Phó chủ tịch UEFA nói về Guardiola</strong> bình luận gây tranh cãi.</p>
<a href="{TRACK}{b64('https://vnexpress.net/uefa-guardiola-5145003.html')}">Xem thêm</a></div>
<a href="https://vnexpress.net/dieu-khoan-su-dung">Điều khoản sử dụng</a>
<a href="https://vnexpress.net/newsletters/unsubcrible/token/TRJYHRcPVG1CEgZKQDsKVxUDGxBOFgYI">Dừng nhận bản tin</a>
<a href="https://vnexpress.us1.list-manage.com/track/click?u=abc&id=def">Chăm sóc mẹ sau sinh: hướng dẫn mới</a>
<a href="https://www.facebook.com/congdongvnexpress/">Facebook</a>
"""
SOURCE = dict(link_hosts=["vnexpress.net"], publisher="VnExpress")


class NewsletterFilterTest(unittest.TestCase):
    def test_digest_keeps_clean_article_urls_with_headlines(self):
        rows = {row["url"]: row for row in message_rows(mail(DIGEST), SOURCE)}
        self.assertEqual(set(rows), {
            "https://vnexpress.net/me-ở-cữ-dung-cach-5145001.html",
            "https://vnexpress.net/trung-tam-cham-soc-sau-sinh-5145002.html",
            "https://vnexpress.net/uefa-guardiola-5145003.html"})
        second = rows["https://vnexpress.net/trung-tam-cham-soc-sau-sinh-5145002.html"]
        self.assertEqual(second["title"], "Trung tâm chăm sóc sau sinh mở rộng tại Hà Nội")
        self.assertIn("nhu cầu tăng mạnh", second["evidence_excerpt"])
        self.assertEqual((second["date_basis"], second["native_id"]), ("newsletter_received", "<m1@x>"))
        self.assertNotIn("evidence_excerpt", rows["https://vnexpress.net/me-ở-cữ-dung-cach-5145001.html"])

    def test_no_tracking_unsubscribe_or_site_links_are_stored(self):
        urls = " ".join(row["url"] for row in message_rows(mail(DIGEST), SOURCE))
        for fragment in ("lnk/", "token", "unsubcrible", "dieu-khoan", "newsletters/page", "list-manage", "facebook", "utm_"):
            self.assertNotIn(fragment, urls)

    def test_topic_gate_for_general_newsletters(self):
        rows = message_rows(mail(DIGEST), dict(SOURCE, min_relevance="medium"))
        self.assertEqual(len(rows), 2)
        self.assertFalse(any("uefa" in row["url"] for row in rows))

    def test_transactional_mail_is_skipped(self):
        for subject in ("Xác nhận đăng ký VnExpress Newsletters", "You're almost there! STAT newsletter confirmation",
                        "Bienvenue dans la communauté Parents !", "Bevestig je inschrijving op de nieuwsbrief",
                        "Anmeldung Info-Newsletter", "Une offre exclusive rien que pour vous !"):
            self.assertEqual(message_rows(mail(DIGEST, subject), SOURCE), [], subject)

    def test_target_unwraps_query_wrappers_and_rejects_other_hosts(self):
        self.assertEqual(target("https://t.example/r?url=https%3A%2F%2Fwww.statnews.com%2F2026%2F11%2F16%2Fpostpartum%2F%3Futm_source%3Dx",
                                ["statnews.com"]), "https://www.statnews.com/2026/11/16/postpartum")
        self.assertIsNone(target("https://evil.example/x?url=https://evil.example/y", ["statnews.com"]))
        self.assertIsNone(target("javascript:alert(1)", ["statnews.com"]))
        self.assertIsNone(target("https://statnews.com.evil.example/a", ["statnews.com"]))


if __name__ == "__main__":
    unittest.main()


class GmailApiReader(unittest.TestCase):
    """19/11/2026: read-only Gmail API path (gmail_auth.py token) gives the same rows as IMAP."""

    def test_api_reader_lists_by_sender_and_parses_raw_mail(self):
        from datetime import datetime, timezone
        import newsletter_imap as N
        raw = base64.urlsafe_b64encode(mail(DIGEST)).decode().rstrip("=")
        calls = []

        def http(url, data=None, token=None, timeout=40):
            calls.append((url, token))
            if url == N.TOKEN_URL:
                return {"access_token": "read-only"}
            if "/messages?" in url:
                return {"messages": [{"id": "a1"}, {"id": "a1"}]}
            return {"raw": raw}
        env = {"BC53_NEWSLETTER_OAUTH_REFRESH_TOKEN": "r", "BC53_GMAIL_OAUTH_CLIENT_ID": "c",
               "BC53_GMAIL_OAUTH_CLIENT_SECRET": "s"}
        source = dict(SOURCE, senders=["vnexpress.net"])
        rows = N.collect_newsletter_api(source, datetime(2026, 11, 14, tzinfo=timezone.utc), 50, env, http)
        self.assertEqual(sorted(r["url"] for r in rows), sorted(r["url"] for r in message_rows(mail(DIGEST), SOURCE)))
        self.assertIn("from%3A%22", calls[1][0])
        self.assertIn("after%3A2026%2F11%2F13", calls[1][0])
        self.assertEqual(sum("/messages/a1" in u for u, _ in calls), 1)  # one fetch per message
        self.assertTrue(all(t == "read-only" for u, t in calls[1:]))

    def test_routes_turn_on_with_either_credential(self):
        import os
        from unittest.mock import patch
        import collect
        route = {"mode": "newsletter_imap", "access": "credentials_required"}
        blank = {"BC53_GMAIL_APP_PASSWORD": "", "BC53_NEWSLETTER_OAUTH_REFRESH_TOKEN": "",
                 "BC53_GMAIL_OAUTH_CLIENT_ID": "c", "BC53_GMAIL_OAUTH_CLIENT_SECRET": "s"}
        with patch.dict(os.environ, blank):
            self.assertFalse(collect.source_enabled(route))
        with patch.dict(os.environ, dict(blank, BC53_NEWSLETTER_OAUTH_REFRESH_TOKEN="r")):
            self.assertTrue(collect.source_enabled(route))
        with patch.dict(os.environ, dict(blank, BC53_GMAIL_APP_PASSWORD="p")):
            self.assertTrue(collect.source_enabled(route))
