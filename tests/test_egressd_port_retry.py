"""EgressdPort RETRY_AFTER 遵從重試（Ed 12-22 A 准）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from realestate import egressd_port as ep
from realestate.egressd_port import EgressdPort, FetchError


class RetryAfter(Exception):
    class_ = "RETRY_AFTER"

    def __init__(self, s=1.0):
        self.retry_after_s = s
        super().__init__("rate_exhausted")


class Uncertain(Exception):
    class_ = "ACQUIRE_UNCERTAIN"

    def __init__(self):
        super().__init__("uncertain")


class Resp:
    status_code = 200


class Client:
    def __init__(self, fails):
        self.fails = list(fails)
        self.calls = 0
        self.slept = []

    def get(self, url, **kw):
        self.calls += 1
        if self.fails:
            raise self.fails.pop(0)
        return Resp()


class RetryTest(unittest.TestCase):
    def setUp(self):
        self._sleep = ep.time.sleep
        ep.time.sleep = lambda s: self.slept.append(s)
        self.slept = []

    def tearDown(self):
        ep.time.sleep = self._sleep

    def test_retry_after_waits_then_succeeds(self):
        c = Client([RetryAfter(3.0), RetryAfter(1.5)])
        r = EgressdPort(c, source="591").get("https://x")
        self.assertEqual(200, r.status_code)
        self.assertEqual(3, c.calls)
        self.assertEqual([3.0, 1.5], self.slept)

    def test_uncertain_never_retried(self):
        c = Client([Uncertain()])
        with self.assertRaises(FetchError):
            EgressdPort(c, source="591").get("https://x")
        self.assertEqual(1, c.calls)

    def test_missing_retry_after_uses_default_wait(self):
        class Bare(Exception):
            class_ = "RETRY_AFTER"

        c = Client([Bare()])
        r = EgressdPort(c, source="591").get("https://x")
        self.assertEqual(200, r.status_code)
        self.assertEqual([2.0], self.slept)


if __name__ == "__main__":
    unittest.main()
