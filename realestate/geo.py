"""幾何∕座標驗證（SPEC-ARCH §0 規則1／§11 空間閘）。

鐵律：bbox 預篩必須與全掃逐點結果相同（bbox==full-scan）。
本實作 bbox 僅做「先粗減」、判定一律 haversine；bbox 邊界取 1.2 倍
安全邊際，經度收斂用 wrap-around 差值，極區∕反經線不早漏。
缺座標列不入圈（不編造座標）。
"""
from __future__ import annotations

import math

R_EARTH_M = 6371000.0


def validate_point(lat, lon) -> None:
    """座標型別∕值域驗證（X1∕X3 共用；缺座標＝None/None 成對，不編造）。"""
    from math import isfinite

    for name, v, hi in (("lat", lat, 90.0), ("lon", lon, 180.0)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(float(v)) \
                or abs(v) > hi:
            raise ValueError(f"{name} must be a finite number within ±{hi}")


def distance_m(a, b) -> float:
    return _hav_m(a[0], a[1], b[0], b[1])


class CenterAnchorError(Exception):
    """中心點多源差距超過 max_diff_m（§0 規則：>100m 停）。"""


def _hav_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * R_EARTH_M * math.asin(math.sqrt(a))


def near(rows, center, radius_m: float) -> list:
    """bbox 預篩 == 全掃不變量（覆核 12-19 P1-5）。

    保守界：緯度帶 ±dlat（1.2 安全邊際）；經度帶以環帶內 |lat| 最大處
    （cos 最小）展開——圓觸極（|clat|+dlat ≥ 90）時經度全開 180°，
    經線反折（wrap）以環面差值判定。最後一律 haversine 精篩。
    """
    clat, clon = float(center[0]), float(center[1])
    dlat = radius_m / 111000.0 * 1.2
    if abs(clat) + dlat >= 90.0:                   # 圓觸及極點：經度無界
        dlon = 180.0
    else:
        edge = max(abs(clat + dlat), abs(clat - dlat))
        dlon = min(dlat / max(math.cos(math.radians(edge)), 1e-9) * 1.2, 180.0)

    def in_bbox(r):
        d = abs(float(r["lon"]) - clon) % 360.0
        return min(d, 360.0 - d) <= dlon

    cand = [r for r in rows
            if r.get("lat") is not None and r.get("lon") is not None
            and abs(float(r["lat"]) - clat) <= dlat and in_bbox(r)]
    return [r for r in cand if _hav_m(float(r["lat"]), float(r["lon"]), clat, clon) <= radius_m]


def verify_center(center, *, sources: dict, max_diff_m: float = 100.0):
    """中心錨定：OSM／實價／掛牌 pin 多源互差 >max_diff_m 即停（兩源差>100m 停）。"""
    pts = {"<center>": tuple(center)}
    pts.update({k: tuple(v) for k, v in sources.items()})
    names = list(pts)
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            d = _hav_m(*pts[names[i]], *pts[names[j]])
            if d > max_diff_m:
                raise CenterAnchorError(
                    f"center anchor mismatch {names[i]}↔{names[j]}: {d:.0f}m > {max_diff_m:.0f}m")
    return tuple(center)
