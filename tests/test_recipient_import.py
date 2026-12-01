"""Excel import of staff Gmail addresses into the Accounts list. Uses a temporary delivery database only."""
import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO

import pytest
from openpyxl import Workbook

import dashboard_auth
import dashboard_server as S
import delivery
import url_blocklist


def xlsx(*sheets):
    """sheets: (rows, state) pairs."""
    book = Workbook()
    book.remove(book.active)
    for index, (rows, state) in enumerate(sheets):
        sheet = book.create_sheet(f"S{index}")
        sheet.sheet_state = state
        for row in rows:
            sheet.append(row)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def test_gmail_column_wins_below_title_rows():
    payload = xlsx(([["Danh sách nhân viên"], [],
                     ["STT", "Họ tên", "Email", "  Gmail "],
                     [1, "A", "a@congty.vn", "An.Nguyen@Gmail.com"],
                     [2, "B", "b@congty.vn", None],
                     [3, "C", "c@congty.vn", "mailto:chi@gmail.com"]], "visible"))
    assert delivery.excel_emails(payload) == ["An.Nguyen@Gmail.com", "chi@gmail.com"]


def test_without_heading_one_column_is_read_and_hidden_sheets_are_skipped():
    payload = xlsx(([["A", "an@gmail.com"], ["B", "binh@gmail.com"]], "visible"),
                   ([["nghi@gmail.com"]], "hidden"))
    assert delivery.excel_emails(payload) == ["an@gmail.com", "binh@gmail.com"]


def test_without_heading_two_email_columns_are_refused():
    with pytest.raises(ValueError, match="nhiều cột"):
        delivery.excel_emails(xlsx(([["an@gmail.com", "quanly@gmail.com"]], "visible")))


def test_empty_or_broken_files_are_refused():
    for payload in (xlsx(([["Họ tên"], ["A"]], "visible")), b"not a workbook"):
        with pytest.raises(ValueError):
            delivery.excel_emails(payload)


def test_import_adds_new_addresses_and_keeps_existing_state(tmp_path):
    path = tmp_path / "delivery.sqlite3"
    delivery.recipient_settings(path, email="Old@gmail.com", add=True)
    delivery.recipient_settings(path, email="Old@gmail.com", enabled=False)
    result = delivery.import_recipients(
        ["old@gmail.com", " New@Gmail.com ", "new@gmail.com", "x@congty.vn", "nguyễn@gmail.com",
         "a@gmail.com, b@gmail.com"], path)
    assert (result["added"], result["duplicates"], result["invalid"]) == (1, 2, 3)
    assert delivery.recipient_settings(path) == [{"email": "Old@gmail.com", "enabled": False},
                                                 {"email": "new@gmail.com", "enabled": True}]


def test_staff_cannot_import_recipients():
    assert dashboard_auth.can({"role": "admin"}, "/api/recipients/import")
    assert not dashboard_auth.can({"role": "staff"}, "/api/recipients/import")


@pytest.mark.parametrize("role, status", [("admin", 200), ("staff", 403)])
def test_import_over_http(tmp_path, monkeypatch, role, status):
    monkeypatch.setattr(delivery, "DATABASE", tmp_path / "delivery.sqlite3")
    monkeypatch.setattr(S.Dashboard, "user", lambda self: {"role": role, "email": "u@gmail.com"})
    server = ThreadingHTTPServer(("127.0.0.1", 0), S.Dashboard)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        client = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        client.request("POST", "/api/recipients/import", body=xlsx(([["Gmail"], ["an@gmail.com"]], "visible")),
                       headers={"Origin": f"http://127.0.0.1:{server.server_port}",
                                "Content-Type": url_blocklist.EXCEL_TYPE})
        response = client.getresponse()
        body = json.loads(response.read())
        assert response.status == status
    finally:
        server.shutdown()
        server.server_close()
    if role == "admin":
        assert body["added"] == 1
        assert [r["email"] for r in body["recipients"]] == ["an@gmail.com"]
    else:
        assert delivery.recipient_settings() == []
