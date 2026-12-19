"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.reports import lowball_select  # 紅＝契約
CAL = {"ratio": 0.5, "area_min": 50, "area_max": 100,
       "parking_ratio": 0.2, "parking_price_max": 5_000_000, "types": ["華廈", "公寓"]}

def test_boundary_equal_median_half_included():
    rows = [row(50000, 100000, 60, type="華廈")]   # 恰等 50% → 收
    assert lowball_select(rows, CAL) == rows

def test_above_threshold_excluded():
    assert lowball_select([row(50001, 100000, 60, type="華廈")], CAL) == []

def test_area_bounds_inclusive():
    assert len(lowball_select([row(10, 100, 50, type="華廈"), row(10, 100, 100, type="華廈")], CAL)) == 2
    assert lowball_select([row(10, 100, 49.9, type="華廈")], CAL) == []

def test_parking_exclusion_is_AND():
    # 車位占比>20% 且 車位價>500萬 才剔；缺一不剔（3A 定案）
    both = row(10, 100, 60, type="華廈", pk_ratio=0.3, pk_price=6_000_000)
    only_ratio = row(10, 100, 60, type="華廈", pk_ratio=0.3, pk_price=4_000_000)
    only_price = row(10, 100, 60, type="華廈", pk_ratio=0.1, pk_price=6_000_000)
    out = lowball_select([both, only_ratio, only_price], CAL)
    assert only_ratio in out and only_price in out and both not in out

def test_apartment_shop_only():
    apt_shop = row(10, 100, 60, type="公寓", use="店面")
    apt_home = row(10, 100, 60, type="公寓", use="住家")
    out = lowball_select([apt_shop, apt_home], CAL)
    assert out == [apt_shop]
