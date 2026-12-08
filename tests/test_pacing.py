import sys
import unittest
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import pacing  # noqa: E402


def too_many(after=None):
    headers = Message()
    if after is not None:
        headers["Retry-After"] = str(after)
    return HTTPError("https://x", 429, "Too Many Requests", headers, None)


class FakeTime:
    def __init__(self):
        self.now, self.waits = 1000.0, []

    def sleep(self, s):
        self.waits.append(s)
        self.now += s

    def clock(self):
        return self.now


class PacingTest(unittest.TestCase):
    def setUp(self):
        pacing._last.clear()
        self.t = FakeTime()

    def call(self, fetch, url):
        return pacing.paced(fetch, url, sleep=self.t.sleep, clock=self.t.clock)

    def test_other_hosts_are_untouched(self):
        self.assertEqual(self.call(lambda u: "ok", "https://example.com/a"), "ok")
        self.assertEqual(self.t.waits, [])

    def test_same_host_calls_are_spaced(self):
        url = "https://ndlsearch.ndl.go.jp/api/opensearch?q=1"
        self.call(lambda u: "a", url)
        self.call(lambda u: "b", url)
        self.assertEqual(self.t.waits, [0, 3])

    def test_429_retries_with_backoff_then_succeeds(self):
        answers = [too_many(), "ok"]
        def fetch(u, timeout=None):
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        self.assertEqual(self.call(fetch, "https://api.openalex.org/works?x"), "ok")
        self.assertEqual(self.t.waits, [0, 15])

    def test_retry_after_is_honored_and_capped(self):
        answers = [too_many(1000), "ok"]
        def fetch(u):
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        self.call(fetch, "https://ndlsearch.ndl.go.jp/api/opensearch")
        self.assertEqual(self.t.waits[-1], pacing.RETRY_AFTER_CAP)

    def test_gives_up_after_backoff_and_other_errors_raise_at_once(self):
        calls = []
        def fetch(u):
            calls.append(u)
            raise too_many()
        with self.assertRaises(HTTPError):
            self.call(fetch, "https://api.gdeltproject.org/api/v2/doc/doc?q")
        self.assertEqual(len(calls), 1 + len(pacing.HOSTS["api.gdeltproject.org"]["backoff"]))
        calls.clear()
        def broken(u):
            calls.append(u)
            raise HTTPError(u, 500, "x", Message(), None)
        with self.assertRaises(HTTPError):
            self.call(broken, "https://api.openalex.org/works")
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
