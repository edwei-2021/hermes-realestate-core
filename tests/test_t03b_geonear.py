"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

import math
from realestate.geo import near                 # 紅＝契約

def _d(lat1, lon1, lat2, lon2):
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2-lat1), math.radians(lon2-lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*R*math.asin(math.sqrt(a))

def test_bbox_prefilter_never_drops_in_radius():
    # 3D 級聯漏件教訓：bbox 預篩結果必等於全算
    c = (22.7, 120.3)
    pts = [{"lat": c[0]+dx/111000, "lon": c[1]+dy/102000} for dx in (-2999, -3001, 0, 2999, 3001, 5000) for dy in (-2999, 0, 2999)]
    got = {(p["lat"], p["lon"]) for p in near(pts, c, 3000)}
    want = {(p["lat"], p["lon"]) for p in pts if _d(c[0], c[1], p["lat"], p["lon"]) <= 3000}
    assert got == want

def test_5km_superset_of_3km():
    c = (22.7, 120.3)
    pts = [{"lat": c[0], "lon": c[1]+0.01}, {"lat": c[0]+0.05, "lon": c[1]}]
    assert set(map(id, near(pts, c, 3000))) <= set(map(id, near(pts, c, 5000)))

def test_median_universe_is_all_shapes_same_segment_type():
    # 低利母體=同區段同類全形件數（3A/3B/3C 定案）
    from realestate.reports import segment_median
    rows = [row(10, 0, 10, seg="A", type="華廈"), row(90, 0, 10, seg="A", type="華廈"),
            row(70, 0, 10, seg="A", type="華廈"), row(5, 0, 10, seg="A", type="公寓")]
    assert segment_median(rows, seg="A", type="華廈") == 70
