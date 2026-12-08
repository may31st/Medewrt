"""Polite pacing for hosts that rate-limit us (HTTP 429).

Routes on one host run one after another inside collect.py, so a per-host
"last call" time is enough to space them; the lock only guards the dict.
"""
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit

# Seconds between two calls to the same host, and waits before each retry after a 429.
# GDELT asks for one request every 5 s per IP but still throttles at 6 s; NDL and
# OpenAlex answered 429 a few times a week since 16/11 (runs table on Lightsail).
HOSTS = {
    "api.gdeltproject.org": dict(spacing=10, backoff=(30, 90, 180)),
    "ndlsearch.ndl.go.jp": dict(spacing=3, backoff=(20, 60)),
    "api.openalex.org": dict(spacing=2, backoff=(15, 45)),
}
RETRY_AFTER_CAP = 300

_last = {}
_lock = threading.Lock()


def retry_after(exc):
    """Seconds asked for by a Retry-After header in seconds form, else None."""
    headers = getattr(exc, "hdrs", None) or getattr(exc, "headers", None)
    value = headers.get("Retry-After") if headers is not None else None
    try:
        return min(max(float(value), 0), RETRY_AFTER_CAP)
    except (TypeError, ValueError):
        return None


def paced(fetch, url, *args, sleep=time.sleep, clock=time.monotonic, **kwargs):
    """fetch(url, ...) spaced from the previous call to the same host and retried on 429."""
    host = urlsplit(url).hostname or ""
    rule = HOSTS.get(host)
    if not rule:
        return fetch(url, *args, **kwargs)
    pause = 0
    for attempt in range(len(rule["backoff"]) + 1):
        with _lock:
            wait = max(pause, _last.get(host, float("-inf")) + rule["spacing"] - clock())
        sleep(max(wait, 0))
        with _lock:
            _last[host] = clock()
        try:
            return fetch(url, *args, **kwargs)
        except HTTPError as exc:
            if exc.code != 429 or attempt == len(rule["backoff"]):
                raise
            pause = max(rule["backoff"][attempt], retry_after(exc) or 0)
    raise RuntimeError("unreachable")
