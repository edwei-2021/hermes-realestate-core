"""真 L4→L1 掃描整合（覆核 12-19 結案要求2）：run_scan 打真 Datacore（pin 52f3989）。

覆蓋：末頁 FetchError → partial（full_round=False，零缺席推進）；
兩源同 native ID → 各自物理池、歷史互不覆寫；缺座標列可入庫；
同 scan_round_id＋同內容重放 → 零新 revision（冪等）。
"""
import json
import os
import pathlib
import sys
import tempfile

_ROOT = pathlib.Path(__file__).resolve().parents[2]
for _p in (os.environ.get("HERMES_DATACORE_ROOT"),
           _ROOT / "_pins" / "hermes-datacore",
           _ROOT.parent / "hermes-datacore"):
    if _p and pathlib.Path(_p).is_dir():
        sys.path.insert(0, str(_p))
        break
from datacore import Datacore     # 缺件＝collection error，不是 skip（P1-7）

from conftest import FakeClock, listing
from realestate.scan import pool_name, run_scan


class FetchError(Exception):
    pass


class Egress:
    """覆核證物替身協定：值＝Exception 拋、callable 調用、iterator 逐頁。"""
    def __init__(self, sources):
        self.sources, self.calls = sources, []

    def fetch(self, name, **k):
        self.calls.append(name)
        v = self.sources[name]
        if isinstance(v, Exception):
            raise v
        return v(**k) if callable(v) else v


def _dc():
    dc = Datacore(tempfile.mkdtemp(prefix="l4e2e_"))
    for s in ("591", "sinyi"):
        dc.pool_register(pool_name("t03", s), source_url=f"fixture://{s}",
                         freshness_max_days=30, gone_rounds=3)
    return dc


def _payload(dc, pool, key):
    r = dc.query(pool, f"SELECT payload FROM records WHERE key='{key}'")
    return json.loads(r[0]["payload"]) if r else None


def _gone(dc, pool, key):
    r = dc.query(pool, f"SELECT missing_rounds, gone_at FROM records WHERE key='{key}'")
    return (r[0]["missing_rounds"], r[0]["gone_at"]) if r else (None, None)


_X591 = lambda: listing("X", 100, 10, lat=25.0, lng=121.5)
_XSIN = lambda: listing("X", 90, 10, lat=25.0, lng=121.5)
_NOC = lambda: listing("NOC", 60, 8)          # 缺座標列（P0-2 E2E）


def test_run_scan_real_l1_two_sources_same_native_id_and_partial_last_page():
    dc = _dc()
    p591, psin = pool_name("t03", "591"), pool_name("t03", "sinyi")
    # r1 完整輪：兩源同 native ID `X`＋一筆缺座標列
    r1 = run_scan("t03", egress=Egress({"591": [_X591(), _NOC(), listing("GONE", 50, 20, lat=25.1, lng=121.6)],
                                        "sinyi": [_XSIN()]}),
                  pool=dc, clock=FakeClock(), scan_round_id="r1")
    assert r1.status == "done"
    assert _payload(dc, p591, "591:X")["price"] == 100
    assert _payload(dc, psin, "sinyi:X")["price"] == 90   # 互不覆寫
    assert _payload(dc, p591, "591:NOC") is not None            # 缺座標可入庫
    n_rev_x = len(dc.revisions(p591, key="591:X"))

    # r2：591 末頁失敗（iterator 第 2 頁拋）→ partial；sinyi 正常完整輪
    def flaky(**k):
        yield _X591()
        raise FetchError("second page unavailable")

    r2 = run_scan("t03", egress=Egress({"591": flaky, "sinyi": [_XSIN()]}),
                  pool=dc, clock=FakeClock(), scan_round_id="r2")
    assert r2.status == "partial"
    assert any("591" in n for n in r2.notes)
    assert _gone(dc, p591, "591:GONE") == (0, None)     # partial 輪零缺席推進
    assert _gone(dc, psin, "sinyi:X") == (0, None)      # B 源歷史不受 A 源動搖

    # 冪等：同 scan_round_id＋同內容重放 → 零新 revision
    run_scan("t03", egress=Egress({"591": [_X591(), _NOC(), listing("GONE", 50, 20, lat=25.1, lng=121.6)],
                                   "sinyi": [_XSIN()]}),
             pool=dc, clock=FakeClock(), scan_round_id="r1")
    assert len(dc.revisions(p591, key="591:X")) == n_rev_x
