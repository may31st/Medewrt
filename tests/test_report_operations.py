import os
import smtplib
import sqlite3
import unittest
from contextlib import closing
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openpyxl import load_workbook

import delivery
import report_operations as operations
from baseline import run
from test_baseline import FakeLuna


TEST_SENDER = "sender@example.com"
RECIPIENTS = ("first@example.com", "second@example.com")


class FakeSMTP:
    messages = []
    refused = ""
    disconnect = ""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def login(self, sender, password):
        assert sender == TEST_SENDER and password == "test"

    def send_message(self, message):
        email = str(message["To"])
        if email == self.refused:
            raise smtplib.SMTPRecipientsRefused({})
        if email == self.disconnect:
            raise smtplib.SMTPServerDisconnected()
        self.messages.append(message)


class GmailApiTest(unittest.TestCase):
    """19/11/2026: with OAuth set, mail goes through the Gmail API (scope gmail.send), never SMTP."""

    def test_api_sender_refreshes_token_and_sends_raw_message(self):
        import json
        from email.message import EmailMessage
        from urllib.error import HTTPError
        calls = []

        class Response(BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def opener(request, timeout=None):
            calls.append(request)
            if request.full_url == operations.TOKEN_URL:
                return Response(json.dumps({"access_token": "fresh"}).encode())
            if json.loads(request.data)["raw"] and "bad" in str(calls):
                raise HTTPError(request.full_url, 400, "bad", {}, None)
            return Response(b'{"id": "m1"}')

        env = {"BC53_GMAIL_OAUTH_CLIENT_ID": "id", "BC53_GMAIL_OAUTH_CLIENT_SECRET": "secret",
               "BC53_GMAIL_OAUTH_REFRESH_TOKEN": "refresh", "BC53_GMAIL_ADDRESS": "owner@example.com",
               "BC53_GMAIL_APP_PASSWORD": ""}
        with patch.dict(os.environ, env), patch.object(operations.smtplib, "SMTP_SSL", side_effect=AssertionError("SMTP")):
            self.assertTrue(operations.mail_ready())
            self.assertEqual(operations.sender_address(), "owner@example.com")
            message = EmailMessage()
            message["To"], message["Subject"] = "reader@example.com", "BC53"
            message.set_content("x")
            with operations.GmailApi(opener) as api:
                self.assertEqual(api.send_message(message), {"id": "m1"})
        send = calls[-1]
        self.assertEqual(send.full_url, operations.GMAIL_SEND)
        self.assertEqual(send.headers["Authorization"], "Bearer fresh")
        import base64
        self.assertIn(b"reader@example.com", base64.urlsafe_b64decode(json.loads(send.data)["raw"]))


class ReportOperationsTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.object(operations, "RUNS", root / "reports"))
        self.enterContext(patch.object(delivery, "DATABASE", root / "delivery.sqlite3"))
        # No real account in tests: the OAuth keys from .env are blanked so only the fake SMTP can be used.
        self.enterContext(patch.dict(os.environ, {"BC53_GMAIL_APP_PASSWORD": "test",
                                                  **dict.fromkeys(operations.OAUTH_KEYS, ""),
                                                  "BC53_GMAIL_ADDRESS": TEST_SENDER}))
        for email in RECIPIENTS:
            delivery.recipient_settings(email=email, add=True)
        self.enterContext(patch.object(operations.smtplib, "SMTP_SSL", FakeSMTP))
        FakeSMTP.messages = []
        FakeSMTP.refused = FakeSMTP.disconnect = ""
        self.run_id = "a"*32
        self.folder = operations.run_path(self.run_id)
        provider = FakeLuna()
        provider.supported = True
        manifest = run([dict(url="https://example.com/article", title="Postpartum care at home",
                             published_at="2026-11-08", kind="research", group=["search"])],
                       date(2026, 11, 9), self.folder / "baseline", provider)
        operations.write_state(self.folder, dict(phase="ready", profile="baseline", stats=manifest["stats"]))

    def test_partial_delivery_retry_and_workbook(self):
        first, second = RECIPIENTS
        FakeSMTP.refused = first
        self.assertEqual(operations.send(self.run_id), {first:"failed", second:"sent"})
        FakeSMTP.refused = ""
        self.assertEqual(operations.send(self.run_id), {first:"sent", second:"sent"})
        operations.send(self.run_id)
        self.assertEqual([str(m["To"]) for m in FakeSMTP.messages], [second, first])
        self.assertEqual(len(delivery.delivery_history()), 2)
        self.assertTrue(all(m["Bcc"] is None for m in FakeSMTP.messages))
        attachment = next(FakeSMTP.messages[0].iter_attachments()).get_payload(decode=True)
        with BytesIO(attachment) as stream:
            book = load_workbook(stream)
            self.assertEqual(book.sheetnames, ["Danh sách tin", "Tổng hợp kỳ"])
            book.close()
        with closing(sqlite3.connect(delivery.DATABASE)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM published_items").fetchone()[0], 1)

    def test_second_send_reports_skip_and_resend(self):
        """26/11/2026: a second send of the same period sends nothing and says so; resend sends again."""
        original = (self.folder / "baseline" / "BC53.eml").read_bytes()
        first, second = RECIPIENTS
        now = []
        operations.deliver("weekly-2026-11-09", original, ["i1"], sent_now=now)
        self.assertEqual(sorted(now), sorted([first, second]))
        again = []
        states = operations.deliver("weekly-2026-11-09", original, ["i1"], sent_now=again)
        self.assertEqual((again, states), ([], {first: "sent", second: "sent"}))
        self.assertEqual(len(FakeSMTP.messages), 2)
        forced = []
        operations.deliver("weekly-2026-11-09", original, ["i1"], resend=True, sent_now=forced)
        self.assertEqual(sorted(forced), sorted([first, second]))
        self.assertEqual(len(FakeSMTP.messages), 4)

    def test_send_restores_space_in_saved_market_report_subject(self):
        from email import policy
        from email.parser import BytesParser

        # Python 3.12.3 wrote these adjacent encoded words without the space inside either word.
        original = (
            b"Subject: [MediReport] =?utf-8?b?QsOhbyBjw6FvIGvhu7M6IFh1IGjGsOG7m25nIHRo4buL?=\n"
            b" =?utf-8?b?dHLGsOG7nW5nIOG7nyBj4buvIHbDoCBjaMSDbSBzw7NjIHNhdSBzaW5oIHwgSw==?=\n"
            b" =?utf-8?q?=E1=BB=B3_29/11=E2=80=9330/11/2026?=\n\nSample mail.\n"
        )
        operations.deliver("range-2026-11-29_2026-11-30", original, (), only=RECIPIENTS[0], record_published=False)
        sent = BytesParser(policy=policy.default).parsebytes(FakeSMTP.messages[0].as_bytes())
        self.assertEqual(str(sent["Subject"]),
                         "[MediReport] Báo cáo kỳ: Xu hướng thị trường ở cữ và chăm sóc sau sinh | Kỳ 29/11–30/11/2026")

    def test_custom_period_does_not_mark_items_published(self):
        original = (self.folder / "baseline" / "BC53.eml").read_bytes()
        operations.deliver("range-2026-11-17_2026-11-19", original, ["custom-item"], record_published=False)
        with closing(sqlite3.connect(delivery.DATABASE)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM published_items").fetchone()[0], 0)
        self.assertEqual(len(FakeSMTP.messages), 2)

    def test_disabled_and_uncertain_address(self):
        first, second = RECIPIENTS
        delivery.recipient_settings(email=second, enabled=False)
        FakeSMTP.disconnect = first
        with self.assertRaises(ValueError):
            operations.send(self.run_id)
        FakeSMTP.disconnect = ""
        self.assertEqual(operations.send(self.run_id), {first:"unknown"})
        self.assertEqual(FakeSMTP.messages, [])
        self.assertEqual(delivery.delivery_history(), [])

    def test_worker_can_export_filter_and_generate(self):
        import subprocess

        data_dir = self.folder / "data"
        data_dir.mkdir()
        from collect import connect, save
        with closing(connect(data_dir / "collection.sqlite3")) as db:
            save(db, "D02-confinement", "confinement", [
                dict(url="https://example.com/within", title="Postpartum care at home",
                     published_at="2026-11-08", kind="research"),
                dict(url="https://example.com/outside", title="Older result",
                     published_at="2026-10-08", kind="research"),
            ])
        next_id = "b"*32
        folder = operations.run_path(next_id)
        folder.mkdir()
        provider = FakeLuna()
        provider.supported = True

        def export(command, **kwargs):
            return subprocess.run(command + ["--data-dir", str(data_dir)], **kwargs)

        state = dict(collect=False, profile="baseline")
        with patch.object(operations, "subprocess") as process, \
             patch.object(operations, "Luna"), patch.object(operations, "RoutedProvider", return_value=provider), \
             patch.dict(os.environ, {"OPENAI_API_KEY":"test"}):
            process.run.side_effect = export
            operations.worker(next_id, state, date(2026,11,2), date(2026,11,8), 14)
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(state["stats"]["input"], 1)
        self.assertTrue((folder / "baseline" / "BC53.xlsx").is_file())
