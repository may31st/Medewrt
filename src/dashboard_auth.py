"""Dashboard sign-in and roles (26/11/2026).

Two roles:
  admin  user name "admin" and a password (stored only as a PBKDF2 hash in data/auth.json); everything.
  staff  "Sign in with Google" with a Gmail address that is switched on in Accounts (data/delivery.sqlite3).
         No Accounts page, no Manual runs, cannot change schedules. Switching the address off in Accounts
         ends its access on the next request.

Sessions: a random token in an HttpOnly, SameSite=Lax cookie; only its SHA-256 is stored (data/auth.sqlite3), 7 days.

    python -X utf8 -B dashboard_auth.py set-admin-password      # đổi mật khẩu admin (nhập ẩn)
    python -X utf8 -B dashboard_auth.py sessions                 # các phiên đang mở
    python -X utf8 -B dashboard_auth.py logout-all               # đăng xuất tất cả

Google: authorization-code flow with PKCE against the OAuth client in .env (BC53_DASHBOARD_OAUTH_CLIENT_ID/SECRET,
or the Gmail client BC53_GMAIL_OAUTH_CLIENT_ID/SECRET). Redirect URI: http://localhost:<port>/auth/google/callback.
A "Desktop app" client accepts any loopback port; a "Web application" client needs that URI added in Google Cloud.
"""
import base64
import getpass
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path

import store
from delivery import recipient_settings

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
CONFIG = ROOT / "data" / "auth.json"
SESSIONS = ROOT / "data" / "auth.sqlite3"
COOKIE = "mr_session"
SESSION_DAYS = 7
ADMIN_USER = "admin"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"

# Pages and API paths each role may not use. The page list drives the menu; the API list is what the server enforces.
STAFF_BLOCKED_PAGES = {"accounts", "block", "runs", "review"}
STAFF_BLOCKED_API = {"/api/recipients", "/api/recipients/import", "/api/blocklist", "/api/blocklist/import", "/api/jobs",
                     "/api/schedules/change", "/api/send-preview", "/api/watch/import", "/api/story-review",
                     "/api/story-review/detail"}

_lock = threading.Lock()
_pending = {}          # Google state -> (verifier, created)
_failures = {}         # client -> [timestamps of failed admin logins]


class AuthError(Exception):
    """Shown to the person signing in."""


# ---------------------------------------------------------------- admin password

def _config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _hash(password, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), iterations).hex()


def set_admin_password(password):
    if len(password) < 8:
        raise ValueError("Mật khẩu cần ít nhất 8 ký tự.")
    salt = secrets.token_hex(16)
    cfg = _config()
    cfg["admin"] = {"salt": salt, "hash": _hash(password, salt, 240000), "iterations": 240000}
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def check_admin(username, password, client="local"):
    """Too many wrong tries from one client in 5 minutes locks it out for the rest of that window."""
    now = time.time()
    with _lock:
        recent = [t for t in _failures.get(client, []) if now - t < 300]
        _failures[client] = recent
        if len(recent) >= 5:
            raise AuthError("Sai quá 5 lần. Thử lại sau 5 phút.")
    a = _config().get("admin")
    if a is None:
        raise AuthError("Chạy dashboard_auth.py set-admin-password để thiết lập mật khẩu admin.")
    ok = (isinstance(username, str) and isinstance(password, str) and hmac.compare_digest(username, ADMIN_USER)
          and hmac.compare_digest(_hash(password, a["salt"], a["iterations"]), a["hash"]))
    if not ok:
        with _lock:
            _failures.setdefault(client, []).append(now)
        raise AuthError("Sai tên đăng nhập hoặc mật khẩu.")
    with _lock:
        _failures.pop(client, None)
    return {"role": "admin", "email": None, "name": "Admin", "picture": None}


# ---------------------------------------------------------------- sessions

# DDL SQLite; PostgreSQL: migrations/postgres/0004_app.sql.
SCHEMA = """CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, role TEXT NOT NULL, email TEXT,
              name TEXT, picture TEXT, created REAL NOT NULL, expires REAL NOT NULL);"""


def _db(path=None):
    db = store.connect(Path(path or SESSIONS), timeout=30, rows=True, create_dir=True)
    store.ensure_schema(db, SCHEMA)
    return db


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(user, path=None):
    token = secrets.token_urlsafe(32)
    now = time.time()
    with closing(_db(path)) as db, db:
        db.execute("DELETE FROM sessions WHERE expires < ?", (now,))
        db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)", (_digest(token), user["role"], user.get("email"),
                   user.get("name"), user.get("picture"), now, now + SESSION_DAYS * 86400))
    return token


def end_session(token, path=None):
    if token:
        with closing(_db(path)) as db, db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (_digest(token),))


def staff_allowed(email, recipients=None):
    rows = recipients if recipients is not None else recipient_settings()
    return any(r["email"] == email and r["enabled"] for r in rows)


def current_user(token, path=None, recipients=None):
    """The signed-in user, or None. Staff lose access as soon as their address is switched off in Accounts."""
    if not token:
        return None
    with closing(_db(path)) as db:
        row = db.execute("SELECT * FROM sessions WHERE token_hash = ? AND expires > ?", (_digest(token), time.time())).fetchone()
    if not row:
        return None
    if row["role"] == "staff" and not staff_allowed(row["email"], recipients):
        end_session(token, path)
        return None
    return {"role": row["role"], "email": row["email"], "name": row["name"], "picture": row["picture"]}


def cookie_header(token, max_age=SESSION_DAYS * 86400):
    return f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"


def token_from(cookie_text):
    for part in (cookie_text or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == COOKIE:
            return value
    return None


def can(user, path):
    if not user:
        return False
    return user["role"] == "admin" or path not in STAFF_BLOCKED_API


def public_user(user):
    if not user:
        return None
    return dict(user, blocked_pages=sorted(STAFF_BLOCKED_PAGES) if user["role"] == "staff" else [],
                can_edit_schedules=user["role"] == "admin")


# ---------------------------------------------------------------- Google (staff)

def _env():
    values = {}
    try:
        for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and not name.strip().startswith("#"):
                values[name.strip()] = value.strip()
    except OSError:
        pass
    values.update(os.environ)
    return values


def google_client():
    env = _env()
    cid = env.get("BC53_DASHBOARD_OAUTH_CLIENT_ID") or env.get("BC53_GMAIL_OAUTH_CLIENT_ID")
    secret = env.get("BC53_DASHBOARD_OAUTH_CLIENT_SECRET") or env.get("BC53_GMAIL_OAUTH_CLIENT_SECRET")
    if not cid or not secret:
        raise AuthError("Chưa cấu hình OAuth client Google trong .env.")
    return cid, secret


def redirect_uri(port):
    configured = _env().get("BC53_DASHBOARD_OAUTH_REDIRECT_URI")
    if not configured:
        return f"http://localhost:{port}/auth/google/callback"
    url = urllib.parse.urlsplit(configured)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.path != "/auth/google/callback" or url.query or url.fragment):
        raise AuthError("Callback Google phải là URL HTTPS của MediReport.")
    return configured


def google_start(port):
    """URL of Google's sign-in page. State and PKCE verifier stay in memory for 10 minutes."""
    cid, _ = google_client()
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    now = time.time()
    with _lock:
        for k in [k for k, (_, t) in _pending.items() if now - t > 600]:
            _pending.pop(k)
        _pending[state] = (verifier, now)
    return GOOGLE_AUTH + "?" + urllib.parse.urlencode(dict(
        client_id=cid, redirect_uri=redirect_uri(port), response_type="code", scope="openid email profile",
        state=state, code_challenge=challenge, code_challenge_method="S256", prompt="select_account"))


def _exchange(code, verifier, port):
    cid, secret = google_client()
    body = urllib.parse.urlencode(dict(code=code, client_id=cid, client_secret=secret, redirect_uri=redirect_uri(port),
                                       grant_type="authorization_code", code_verifier=verifier)).encode()
    with urllib.request.urlopen(urllib.request.Request(GOOGLE_TOKEN, data=body), timeout=20) as r:
        return json.loads(r.read())


def _claims(id_token, client_id):
    """The ID token came straight from Google's token endpoint over TLS, so its payload can be read without
    re-checking the signature (OpenID Connect Core 3.1.3.7); audience, issuer and expiry are still checked."""
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (AttributeError, IndexError, ValueError):
        raise AuthError("Google trả về thông tin đăng nhập không đọc được.") from None
    if claims.get("aud") != client_id or claims.get("iss") not in ("https://accounts.google.com", "accounts.google.com") \
            or float(claims.get("exp", 0)) < time.time():
        raise AuthError("Thông tin đăng nhập Google không hợp lệ.")
    return claims


def google_finish(state, code, port, exchange=None, recipients=None):
    with _lock:
        pending = _pending.pop(state or "", None)
    if not pending or time.time() - pending[1] > 600:
        raise AuthError("Phiên đăng nhập Google đã hết hạn. Bấm đăng nhập lại.")
    if not code:
        raise AuthError("Google không trả mã đăng nhập.")
    try:
        tokens = (exchange or _exchange)(code, pending[0], port)
    except OSError:
        raise AuthError("Không liên lạc được với Google. Thử lại sau.") from None
    claims = _claims(tokens.get("id_token"), google_client()[0])
    email = (claims.get("email") or "").lower()
    if not claims.get("email_verified") or not email:
        raise AuthError("Tài khoản Google chưa xác minh email.")
    if not staff_allowed(email, recipients):
        raise AuthError(f"{email} chưa được bật trong Accounts nên chưa vào được dashboard. Nhờ admin bật địa chỉ này.")
    return {"role": "staff", "email": email, "name": claims.get("name") or email.split("@")[0], "picture": claims.get("picture")}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "set-admin-password":
        first = getpass.getpass("Mật khẩu admin mới: ")
        if first != getpass.getpass("Nhập lại: "):
            sys.exit("Hai lần nhập không khớp.")
        set_admin_password(first)
        print("Đã đổi mật khẩu admin.")
    elif cmd == "sessions":
        with closing(_db()) as db:
            for r in db.execute("SELECT role, email, created, expires FROM sessions WHERE expires > ? ORDER BY created", (time.time(),)):
                print(r["role"], r["email"] or "admin", time.strftime("%d/%m %H:%M", time.localtime(r["created"])))
    elif cmd == "logout-all":
        with closing(_db()) as db, db:
            db.execute("DELETE FROM sessions")
        print("Đã đăng xuất tất cả.")
    else:
        print(__doc__)
