"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.calibers import load            # 紅＝契約
from realestate.geo import near

def test_center_is_corrected_anchor():
    c = load("t1127a")
    assert (round(c["center"][0], 6), round(c["center"][1], 6)) == (25.056948, 121.540387)  # 11-28 正典
    assert c["radius_m"] == 1000

def test_three_source_gate_blocks_bad_center():
    from realestate.geo import verify_center
    with pytest.raises(Exception):
        verify_center((25.056948, 121.540387),
                      sources={"osm": (25.056948, 121.540387), "real_price": (25.0620, 121.5404),
                               "pin": (25.0570, 121.5404)}, max_diff_m=100)   # 兩源差>100m→停

def test_scope_filters():
    c = load("t1127a")
    assert c["sale"]["building_types"] == ["公寓"] and c["sale"]["floors"] == (2, 4) and c["sale"]["ping_min"] == 15
    assert c["rent_suite"]["ping_max"] == 10 and c["parking"]["kinds"] == ["機車"]
