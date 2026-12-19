"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.scan import run_scan           # 尚未實作→紅＝契約

def test_dual_source_both_required():
    # 來源：Ed 11-19 規則（掃 591 必併信義）
    e = FakeEgress({"591": lambda **k: [listing("20993725", 3000, 40)],
                    "sinyi": FetchError("wall")})
    r = run_scan("t03", egress=e, pool=FakePool(), clock=FakeClock())
    assert r.status == "partial" and "sinyi" in " ".join(r.notes)

def test_fetch_failure_is_not_absent():
    # R2：信義渲染失敗不得被寫成「下架」revision
    p = FakePool(); p.upsert("20993725", listing("20993725", 3000, 40))
    e = FakeEgress({"591": lambda **k: [listing("20993725", 3000, 40)],
                    "sinyi": FetchError("render-fail")})
    r = run_scan("t03", egress=e, pool=p, clock=FakeClock())
    assert not [rev for rev in p.revisions if rev[2] is None]  # 零 removal

def test_rerun_is_idempotent():
    e = FakeEgress({"591": lambda **k: [listing("20993725", 3000, 40)],
                    "sinyi": lambda **k: []})
    p = FakePool()
    run_scan("t03", egress=e, pool=p, clock=FakeClock())
    n = len(p.revisions)
    run_scan("t03", egress=e, pool=p, clock=FakeClock())
    assert len(p.revisions) == n

def test_land_included_no_filter():
    # 口徑：土地全收（含農地）；特殊件保留加註記
    e = FakeEgress({"591": lambda **k: [listing("L1", 999, 60, tx_kind="sale", prop_form="land", use="農地"),
                                        listing("B1", 1, 10, note="海砂")],
                    "sinyi": lambda **k: []})
    p = FakePool()
    run_scan("t03", egress=e, pool=p, clock=FakeClock())
    assert set(p.rows) == {"591:L1", "591:B1"}   # 源限定身分（覆核 12-19 P0-2）
