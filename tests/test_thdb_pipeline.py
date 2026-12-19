"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.pipeline import run_task         # 紅＝契約

def test_digest_counts_only_verified():
    # digest 數值來源＝池，非當次抓取
    e = FakeEgress({"591": FetchError("429"), "sinyi": lambda **k: []})
    p = FakePool(); p.upsert("A", listing("A", 1, 1))
    r = run_task("thdb_digest", egress=e, pool=p, delivery=FakeDelivery(), clock=FakeClock())
    assert r.status == "partial" and r.counts["total"] == 1   # 誠實：池內 1，不編 0 也不編抓取數

def test_backfill_resumes_from_cursor(tmp_path):
    p = FakePool(); e = FakeEgress()
    class Boom(FakeEgress):
        def __init__(self): super().__init__({"seed": self.f}); self.n = 0
        def f(self, **k):
            self.n += 1
            if self.n == 3: raise FetchError("crash")
            return [{"pk": f"S{self.n}"}]
    r1 = run_task("thdb_backfill", egress=Boom(), pool=p, delivery=FakeDelivery(), clock=FakeClock(), cursor_dir=tmp_path)
    assert r1.status == "error" and r1.cursor == 2
    r2 = run_task("thdb_backfill", egress=FakeEgress({"seed": lambda **k: []}), pool=p,
                  delivery=FakeDelivery(), clock=FakeClock(), cursor_dir=tmp_path)
    assert r2.status == "done" and r2.resumed_from == 2

def test_crash_still_delivers_closure():
    d = FakeDelivery()
    class Boom(FakeEgress):
        def fetch(self, *a, **k): raise RuntimeError("crash")   # 崩潰＝非預期例外
    run_task("thdb_crawl", egress=Boom(), pool=FakePool(), delivery=d, clock=FakeClock())
    assert d.sent and "error" in d.sent[-1][1].lower()      # 崩潰路徑也收尾送達
    assert len(d.sent) == 1                                 # 每 run 唯一一則（覆核 P0-4）
