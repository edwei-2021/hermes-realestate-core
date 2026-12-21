"""比率分母器（P6 出口閘三元件之一；Ed 11-03 二修正典，requirements/02）。

分母正典：房屋＝**2km 內同建物形態**實價；土地＝**同段同使用類別**實價；
**行政區中位數禁用**（district 分母＝直接 raise，不是不推薦）。可比件數
< min_n ＝不列比率（回 None，3C 規則）。假折價＝折價比率 ≤ 門檻
（房屋 0.15／土地 0.25，「以下」含等號，C9）→ 排除。
口徑參數正典 reg/calibers/l5_ratio.yaml；中位數演算法與 calc.segment_median
同口徑（C9：偶數取中間平均），一致性由驗收集鎖住。
"""
from __future__ import annotations

from .calibers import load as load_caliber
from .calc import segment_median
from .geo import distance_m


class ProhibitedDenominator(Exception):
    """行政區中位數當分母＝正典禁用（Ed 11-03 二修）。"""


def guard_denominator(kind: str) -> None:
    if kind in ("district", "district_median", "行政區"):
        raise ProhibitedDenominator(
            "行政區中位數禁用為比率分母（Ed 11-03 二修）")


def comparable(rows: list[dict], target: dict, cal: dict | None = None) -> list[dict]:
    """挑出可比分母列。target.kind='house'|'land'；列欄位：
    kind/form/seg/land_use/lat/lon/ppp。缺座標∕缺關鍵欄的列不entry。"""
    cal = cal or load_caliber("l5_ratio")
    guard_denominator(target.get("denominator", ""))
    kind = target.get("kind")
    if kind == "house":
        def ok(r):
            return (r.get("kind") == "house" and r.get("form") == target.get("form")
                    and None not in (r.get("lat"), r.get("lon"))
                    and r.get("ppp") is not None
                    and distance_m((r["lat"], r["lon"]),
                                   (target["lat"], target["lon"])) <= cal["house_radius_m"])
    elif kind == "land":
        def ok(r):
            return (r.get("kind") == "land" and r.get("seg") == target.get("seg")
                    and r.get("land_use") == target.get("land_use")
                    and r.get("ppp") is not None)
    else:
        raise ValueError(f"未知 target.kind {kind!r}（house|land）")
    return [r for r in rows if ok(r)]


def reference_median(rows: list[dict], target: dict, cal: dict | None = None) -> float | None:
    """可比 <min_n 件 → None（不列比率）。中位數含等號∕偶數平均＝C9，
    直接走 calc.segment_median 同實作路徑（禁分叉）。"""
    cal = cal or load_caliber("l5_ratio")
    cand = comparable(rows, target, cal)
    if len(cand) < cal["min_n"]:
        return None
    # 偽造 seg/type 鍵走同一函數，避免第二份中位數實作。
    tagged = [dict(r, seg="_", type="_") for r in cand]
    return segment_median(tagged, seg="_", type="_")


def is_fake_discount(ratio: float, kind: str, cal: dict | None = None) -> bool:
    """折價比率 ≤ 門檻（含等號）＝假折價，排除。"""
    cal = cal or load_caliber("l5_ratio")
    thr = cal["fake_discount_max"].get(kind)
    if thr is None:
        raise ValueError(f"無假折價門檻：kind={kind!r}（house|land）")
    return ratio <= thr
