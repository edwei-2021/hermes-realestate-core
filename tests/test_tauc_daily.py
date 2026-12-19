"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.scan import run_scan            # 紅＝契約

def test_daily_rerun_no_dup_revisions():
    e = FakeEgress({"court": lambda **k: [{"aid": "165110", "tx_kind": "auction", "prop_form": "house"}, {"aid": "L9", "tx_kind": "auction", "prop_form": "land"}]})
    p = FakePool()
    run_scan("tauc", egress=e, pool=p, clock=FakeClock())
    n = len(p.revisions); run_scan("tauc", egress=e, pool=p, clock=FakeClock(86400))
    assert len(p.revisions) == n

def test_house_land_split_tagged():
    e = FakeEgress({"court": lambda **k: [{"aid": "165110", "tx_kind": "auction", "prop_form": "房屋"}, {"aid": "L9", "tx_kind": "auction", "prop_form": "土地"}]})
    p = FakePool(); run_scan("tauc", egress=e, pool=p, clock=FakeClock())
    assert {v["prop_form"] for v in p.rows.values()} == {"house", "land"}   # C9 中文詞正規化
