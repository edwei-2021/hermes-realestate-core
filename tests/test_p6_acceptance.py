"""P6 出口閘驗收集（REBUILD-PLAN 階段表 P6：誤標覆核、比率分母、
三源定錨全部案例過，含 11-21 合江街偏移反例）。

案例溯源：
- 誤標覆核＝§3.6「建物形態欄不可採信→樓層＋格局反推；14 件透天 6 件誤標」
- 比率分母＝requirements/02（Ed 11-03 二修：2km 同型／同段同使用類別／
  行政區中位禁用；假折價 0.15∕0.25 以下排除；3C <3 件不列）
- 三源定錨＝requirements/09∕10（OSM＋實價＋掛牌 pin，兩源差>100m 停；
  11-21 合江街 e/n 偏 ~650m 反例）
- 同件判定＝§3.6（座標錨＋屬性閘＋dHash≤6）
純合成資料，無網路∕無真站。

Run: python -m unittest discover -s tests -p 'test_p6_acceptance.py' -v
"""
import math
import unittest

from realestate import ratio, same_item, taxonomy
from realestate.geo import CenterAnchorError, distance_m, verify_center

# 合江街一带中心（案例基準，非精確地址座標）
C = (25.056948, 121.540387)


def shifted(point, meters_north=0.0, meters_east=0.0):
    lat, lon = point
    dlat = meters_north / 111000.0
    dlon = meters_east / (111000.0 * math.cos(math.radians(lat)))
    return (lat + dlat, lon + dlon)


class MislabelReview(unittest.TestCase):
    """14 件透天 6 件誤標：覆核要全數抓到、正常件不误傷。"""

    def test_six_of_fourteen_flagged(self):
        rows = []
        # 6 件誤標：實為透天（無電梯低樓層∕整棟），網站標 apartment∕電梯大樓
        rows += [{"form": "apartment", "floors": 3, "has_elevator": False,
                  "is_whole_building": True} for _ in range(4)]
        rows += [{"form": "elevator_building", "floors": 3,
                  "has_elevator": False, "is_whole_building": False}
                 for _ in range(2)]
        # 8 件正確：公寓 2-4 樓無電梯非整棟∕電梯大樓高樓有電梯
        rows += [{"form": "apartment", "floors": f % 3 + 2, "has_elevator": False,
                  "is_whole_building": False} for f in range(4)]
        rows += [{"form": "elevator_building", "floors": 14, "has_elevator": True,
                  "is_whole_building": False} for _ in range(4)]
        verdicts = [taxonomy.review_form(r) for r in rows]
        self.assertEqual(sum(1 for v in verdicts if v["verdict"] == "suspect"), 6)
        self.assertEqual(sum(1 for v in verdicts if v["verdict"] == "ok"), 8)
        # 前 6 件（誤標群）must all be caught
        self.assertTrue(all(v["verdict"] == "suspect" for v in verdicts[:6]))

    def test_no_evidence_no_judgement(self):
        v = taxonomy.review_form({"form": "townhouse"})
        self.assertEqual(v["verdict"], "no_evidence")

    def test_synonym_mapping(self):
        self.assertEqual(taxonomy.normalize("透天厝"), "townhouse")
        with self.assertRaises(KeyError):
            taxonomy.normalize("鬼屋")


class RatioDenominator(unittest.TestCase):
    def test_house_2km_same_form_only(self):
        rows = [
            {"kind": "house", "form": "公寓", "ppp": 30.0, **_pt(C)},
            {"kind": "house", "form": "公寓", "ppp": 34.0, **_pt(shifted(C, 1800))},
            {"kind": "house", "form": "公寓", "ppp": 40.0, **_pt(shifted(C, 2100))},   # >2km out
            {"kind": "house", "form": "電梯大樓", "ppp": 60.0, **_pt(C)},              # 不同型 out
            {"kind": "house", "form": "公寓", "ppp": 32.0},                             # 缺座標 out
        ]
        target = {"kind": "house", "form": "公寓", **_pt(C)}
        cand = ratio.comparable(rows, target)
        self.assertEqual([r["ppp"] for r in cand], [30.0, 34.0])
        self.assertIsNone(ratio.reference_median(rows, target))  # <3 件不列

    def test_land_same_seg_same_use(self):
        rows = [
            {"kind": "land", "seg": "金蘭段", "land_use": "建地", "ppp": 50.0},
            {"kind": "land", "seg": "金蘭段", "land_use": "建地", "ppp": 60.0},
            {"kind": "land", "seg": "金蘭段", "land_use": "農地", "ppp": 5.0},   # 不同使用 out
            {"kind": "land", "seg": "大佳段", "land_use": "建地", "ppp": 90.0},  # 不同段 out
            {"kind": "land", "seg": "金蘭段", "land_use": "建地", "ppp": 70.0},
        ]
        target = {"kind": "land", "seg": "金蘭段", "land_use": "建地"}
        med = ratio.reference_median(rows, target)
        self.assertEqual(med, 60.0)                             # 中位（奇數）

    def test_even_median_c9(self):
        rows = [{"kind": "land", "seg": "S", "land_use": "建地", "ppp": p}
                for p in (10.0, 20.0, 30.0, 40.0)]
        med = ratio.reference_median(rows, {"kind": "land", "seg": "S",
                                            "land_use": "建地"})
        self.assertEqual(med, 25.0)                             # C9 中間平均

    def test_district_median_prohibited(self):
        with self.assertRaises(ratio.ProhibitedDenominator):
            ratio.comparable([], {"kind": "house", "form": "公寓",
                                  "denominator": "district_median", **_pt(C)})

    def test_fake_discount_thresholds_inclusive(self):
        self.assertTrue(ratio.is_fake_discount(0.15, "house"))    # 含等號
        self.assertFalse(ratio.is_fake_discount(0.1501, "house"))
        self.assertTrue(ratio.is_fake_discount(0.25, "land"))
        self.assertFalse(ratio.is_fake_discount(0.26, "land"))
        with self.assertRaises(ValueError):
            ratio.is_fake_discount(0.1, "parking")


def _pt(p):
    return {"lat": p[0], "lon": p[1]}


class ThreeSourceAnchoring(unittest.TestCase):
    def test_hejiang_650m_counterexample(self):
        """11-21 反例：掛牌 pin 偏 ~650m → 停。"""
        off = shifted(C, meters_north=450, meters_east=470)       # ≈651m
        self.assertGreater(distance_m(C, off), 600)
        with self.assertRaises(CenterAnchorError):
            verify_center(C, sources={"實價geocode": shifted(C, 20),
                                      "掛牌pin": off})

    def test_within_100m_passes(self):
        out = verify_center(C, sources={"osm_addr": shifted(C, 30),
                                        "實價geocode": shifted(C, 0, 40),
                                        "掛牌pin": shifted(C, -30, -40)})
        self.assertEqual(tuple(out), C)

    def test_just_over_100m_stops(self):
        with self.assertRaises(CenterAnchorError):
            verify_center(C, sources={"s": shifted(C, 101)})


class SameItemV2(unittest.TestCase):
    def _base(self):
        a = {"form": "公寓", "lat": C[0], "lon": C[1], "area_ping": 20.0,
             "floor": 3, "dhash": "ffffffffffffffff"}
        b = dict(a, dhash="ffffffffffffffc0")                     # 差 2 bit
        return a, b

    def test_all_gates_pass_same(self):
        a, b = self._base()
        self.assertEqual(same_item.verdict(a, b), "same")

    def test_hash_over_6_bits_different(self):
        a, b = self._base()
        b["dhash"] = "ffffffffffffff00"                            # 差 8 bit
        self.assertEqual(same_item.verdict(a, b), "different")

    def test_coordinate_gate(self):
        a, b = self._base()
        b["lat"] = shifted(C, 50)[0]                              # 50m > anchor 30
        self.assertEqual(same_item.verdict(a, b), "different")

    def test_missing_hash_uncertain(self):
        a, b = self._base()
        del b["dhash"]
        self.assertEqual(same_item.verdict(a, b), "uncertain")

    def test_attribute_gate(self):
        a, b = self._base()
        b["form"] = "電梯大樓"
        self.assertEqual(same_item.verdict(a, b), "different")
        a, b = self._base()
        b["area_ping"] = 30.0                                     # +50% > tol
        self.assertEqual(same_item.verdict(a, b), "different")


if __name__ == "__main__":
    unittest.main()
