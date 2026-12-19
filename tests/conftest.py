"""Fakes for L0/L1/L3 dependencies. Tests exercise ONLY L4 logic."""
import pytest

class FetchError(Exception):
    pass

class FakeEgress:
    """Stand-in for L0 egressd client."""
    def __init__(self, sources=None):
        self.sources = sources or {}   # name -> callable-or-exception
        self.calls = []
    def fetch(self, name, **kw):
        self.calls.append(name)
        s = self.sources[name]
        if isinstance(s, Exception):
            raise s
        return s(**kw)

class FakePool:
    """Stand-in for L1 datacore pool: append-only revisions."""
    def __init__(self):
        self.rows = {}       # pk -> row
        self.revisions = []  # (pk, old, new)
    def upsert(self, pk, row):
        old = self.rows.get(pk)
        if old != row:
            self.rows[pk] = row
            self.revisions.append((pk, old, row))
    def remove(self, pk):
        old = self.rows.pop(pk, None)
        if old is not None:
            self.revisions.append((pk, old, None))
    def absent(self, pk):
        return self.rows.get(pk)

class FakeClock:
    def __init__(self, t=0): self.t = t
    def now(self): return self.t

import types

class FakeScheduler:
    """L2 Scheduler 替身（C6）：run_begin 回 'proceed'（准入）或帶 reason 的
    Yielded 型物件；manual 觸發不受暫停擋（L2/L3 正典語意）。簽名對齊真 L2：
    run_begin(name, priority=...)。"""
    def __init__(self, paused=False):
        self.paused = paused
    def run_begin(self, name, priority="scheduled", **kw):
        if priority == "manual":
            return "proceed"
        if self.paused:
            return types.SimpleNamespace(reason="paused")
        return "proceed"

class FakeDelivery:
    def __init__(self): self.sent = []
    def send(self, channel, text): self.sent.append((channel, text))

def listing(pk, price, ping, **kw):
    row = {"pk": pk, "price": price, "ping": ping, "tx_kind": "sale"}
    row.update(kw)
    return row

def row(price_per_ping, median, ping, **kw):
    r = {"ppp": price_per_ping, "median": median, "ping": ping}
    r.update(kw)
    return r
