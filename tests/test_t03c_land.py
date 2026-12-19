"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.reports import lowball_select   # 紅＝契約
CAL = {"ratio": 0.5, "area_min": 50, "area_max": 100, "types": ["土地"]}

def test_all_land_uses_included():
    rows = [row(1, 10, 60, type="土地", use="建地"), row(1, 10, 60, type="土地", use="農地"),
            row(1, 10, 60, type="土地", use="工業區")]
    assert len(lowball_select(rows, CAL)) == 3

def test_segment_median_for_land():
    from realestate.reports import segment_median
    rows = [row(3, 0, 10, seg="甲段", type="土地"), row(1, 0, 10, seg="甲段", type="土地"),
            row(2, 0, 10, seg="甲段", type="土地")]
    assert segment_median(rows, seg="甲段", type="土地") == 2
