"""Dashboard sign-in, roles and admin schedule changes (26/11/2026)."""
import base64
import json
import time

import pytest

import dashboard_auth as A
import schedule_admin as SA

STAFF = [{"email": "staff@gmail.com", "enabled": True}, {"email": "off@gmail.com", "enabled": False}]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "CONFIG", tmp_path / "auth.json")
    monkeypatch.setattr(A, "SESSIONS", tmp_path / "auth.sqlite3")
    monkeypatch.setattr(A, "_failures", {})
    monkeypatch.setattr(A, "_pending", {})
    monkeypatch.setattr(A, "google_client", lambda: ("cid.apps.googleusercontent.com", "secret"))


def test_admin_password():
    with pytest.raises(A.AuthError, match="set-admin-password"):
        A.check_admin("admin", "fixture-password")
    A.set_admin_password("fixture-password")
    assert A.check_admin("admin", "fixture-password")["role"] == "admin"
    for user, pw in (("admin", "wrong"), ("Admin", "fixture-password"), ("root", "fixture-password"), (None, None)):
        with pytest.raises(A.AuthError):
            A.check_admin(user, pw, client="x")


def test_lockout_after_five_wrong_tries():
    A.set_admin_password("fixture-password")
    for _ in range(5):
        with pytest.raises(A.AuthError, match="Sai tên"):
            A.check_admin("admin", "nope", client="c1")
    with pytest.raises(A.AuthError, match="5 lần"):
        A.check_admin("admin", "fixture-password", client="c1")
    assert A.check_admin("admin", "fixture-password", client="c2")["role"] == "admin"


def test_password_can_be_changed():
    A.set_admin_password("fixture-password")
    A.set_admin_password("new-pass-2026")
    assert A.check_admin("admin", "new-pass-2026")
    with pytest.raises(A.AuthError):
        A.check_admin("admin", "fixture-password", client="y")
    assert "fixture-password" not in A.CONFIG.read_text()


def test_session_round_trip_and_logout():
    token = A.create_session({"role": "admin", "name": "Admin"})
    assert A.current_user(token)["role"] == "admin"
    assert A.token_from(f"x=1; {A.COOKIE}={token}") == token
    A.end_session(token)
    assert A.current_user(token) is None
    assert A.current_user("forged") is None and A.current_user(None) is None


def test_staff_loses_access_when_switched_off():
    token = A.create_session({"role": "staff", "email": "staff@gmail.com", "name": "S"})
    assert A.current_user(token, recipients=STAFF)["email"] == "staff@gmail.com"
    off = [{"email": "staff@gmail.com", "enabled": False}]
    assert A.current_user(token, recipients=off) is None
    assert A.current_user(token, recipients=STAFF) is None  # session was ended, not just hidden


def test_roles():
    staff, admin = {"role": "staff"}, {"role": "admin"}
    for path in ("/api/recipients", "/api/jobs", "/api/schedules/change"):
        assert not A.can(staff, path) and A.can(admin, path)
    assert A.can(staff, "/api/schedules") and A.can(staff, "/api/overview")
    assert not A.can(None, "/api/overview")
    assert A.public_user({"role": "staff", "email": "a"})["blocked_pages"] == ["accounts", "block", "review", "runs"]
    assert A.public_user({"role": "admin"})["can_edit_schedules"] is True


def _id_token(**claims):
    body = dict(aud="cid.apps.googleusercontent.com", iss="https://accounts.google.com", exp=time.time() + 600,
                email_verified=True, **claims)
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return f"{enc({'alg': 'RS256'})}.{enc(body)}.sig"


def _start():
    url = A.google_start(8768)
    assert "redirect_uri=http%3A%2F%2Flocalhost%3A8768%2Fauth%2Fgoogle%2Fcallback" in url and "code_challenge_method=S256" in url
    return url.split("state=")[1].split("&")[0]


def test_google_enabled_gmail_becomes_staff():
    state = _start()
    user = A.google_finish(state, "code", 8768, exchange=lambda c, v, p: {"id_token": _id_token(email="Staff@gmail.com", name="Chi")},
                           recipients=STAFF)
    assert user == {"role": "staff", "email": "staff@gmail.com", "name": "Chi", "picture": None}
    with pytest.raises(A.AuthError, match="hết hạn"):  # a state works once
        A.google_finish(state, "code", 8768, exchange=lambda *a: {}, recipients=STAFF)


@pytest.mark.parametrize("claims,match", [
    (dict(email="off@gmail.com"), "Accounts"), (dict(email="nobody@gmail.com"), "Accounts"),
    (dict(email="staff@gmail.com", email_verified=False), "xác minh"),
    (dict(email="staff@gmail.com", aud="someone-else"), "không hợp lệ"),
    (dict(email="staff@gmail.com", exp=1), "không hợp lệ")])
def test_google_rejects(claims, match):
    state = _start()
    base = dict(aud="cid.apps.googleusercontent.com", iss="https://accounts.google.com", exp=time.time() + 600, email_verified=True)
    base.update(claims)
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    token = f"{enc({})}.{enc(base)}.s"
    with pytest.raises(A.AuthError, match=match):
        A.google_finish(state, "code", 8768, exchange=lambda *a: {"id_token": token}, recipients=STAFF)


def test_google_unknown_state():
    with pytest.raises(A.AuthError):
        A.google_finish("made-up", "code", 8768, exchange=lambda *a: {}, recipients=STAFF)


# ---------------------------------------------------------------- schedules

NAMES = {"BC53 weekly report", "BC53 weekly cut-off"}


def run(body, monkeypatch):
    seen = {}
    monkeypatch.setattr(SA, "_refresh", lambda: None)
    monkeypatch.setattr(SA.data, "schedules", lambda: {"tasks": []})
    SA.change(body, runner=lambda env: seen.update({k: v for k, v in env.items() if k.startswith("MR_")}), existing=NAMES)
    return seen


def test_edit_weekly(monkeypatch):
    env = run(dict(action="edit", name="BC53 weekly report", kind="weekly", days=["Tuesday", "Monday"], time="10:30"), monkeypatch)
    assert env["MR_NAME"] == "BC53 weekly report" and env["MR_DAYS"] == "Monday,Tuesday" and env["MR_AT"].endswith(" 10:30")


def test_add_once_report(monkeypatch):
    env = run(dict(action="add", label="report extra", script="report", kind="once", date="2099-01-05", time="08:00",
                   week="2098-12-29"), monkeypatch)
    assert env["MR_NAME"] == "BC53 report extra" and env["MR_AT"] == "2099-01-05 08:00"
    assert env["MR_ARGS"].endswith("run_report.ps1 -WeekStart 2098-12-29")


@pytest.mark.parametrize("body", [
    dict(action="edit", name="Other task", kind="weekly", days=["Monday"], time="09:00"),
    dict(action="edit", name="BC53 nope", kind="weekly", days=["Monday"], time="09:00"),
    dict(action="edit", name="BC53 weekly report", kind="weekly", days=[], time="09:00"),
    dict(action="edit", name="BC53 weekly report", kind="weekly", days=["Funday"], time="09:00"),
    dict(action="edit", name="BC53 weekly report", kind="weekly", days=["Monday"], time="25:00"),
    dict(action="edit", name="BC53 weekly report", kind="once", date="2001-01-01", time="09:00"),
    dict(action="add", label="x; Remove-Item C:\\", script="report", kind="weekly", days=["Monday"], time="09:00"),
    dict(action="add", label="weekly report", script="report", kind="weekly", days=["Monday"], time="09:00"),
    dict(action="add", label="custom", script="calc.exe", kind="weekly", days=["Monday"], time="09:00"),
    dict(action="add", label="custom", script="report", kind="weekly", days=["Monday"], time="09:00", week="2026-11-25"),
    dict(action="delete", name="BC53 weekly report", kind="weekly", days=["Monday"], time="09:00"),
])
def test_schedule_rejects(body, monkeypatch):
    with pytest.raises(ValueError):
        run(body, monkeypatch)


# ---------------------------------------------------------------- custom report period (26/11/2026)
from datetime import date as _date

import range_report as RR
import weekly_report as WR


def test_period_rules():
    today = _date(2026, 11, 26)
    RR.check(_date(2026, 11, 1), _date(2026, 11, 26), today)
    for a, b in ((_date(2026, 11, 20), _date(2026, 11, 10)), (_date(2026, 10, 1), _date(2026, 11, 20)),
                 (_date(2026, 11, 20), _date(2026, 11, 27))):
        with pytest.raises(ValueError):
            RR.check(a, b, today)
    assert RR.lookback(_date(2026, 11, 20), today) == 8 and RR.lookback(_date(2026, 1, 1), today) == 90


def test_span_names_and_keys():
    s = WR.Span(_date(2026, 11, 17), _date(2026, 11, 19))
    assert WR.period_end(s) == _date(2026, 11, 19) and WR.period_end(_date(2026, 11, 16)) == _date(2026, 11, 22)
    assert WR.run_id(s) == "range-2026-11-17_2026-11-19" and WR.run_id(_date(2026, 11, 16)) == "weekly-2026-11-16"
    assert WR.snapshot_paths(s, WR.CUSTOM_SNAPSHOTS)[0].name == "items-2026-11-17_2026-11-19.jsonl"
    assert WR._period(s)[1] == "17/11–19/11/2026" and WR.period_word(s) == "kỳ"
def test_dashboard_google_callback_can_use_public_https(monkeypatch):
    callback = "https://medireport.example/auth/google/callback"
    monkeypatch.setattr(A, "_env", lambda: {"BC53_DASHBOARD_OAUTH_REDIRECT_URI": callback})
    assert A.redirect_uri(8768) == callback

