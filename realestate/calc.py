"""純計算（SPEC-ARCH §3 common.calc）。口徑數字一律由呼叫端自 calibers 傳入。

C9 規則：中位數偶數取中間平均；門檻比較含等號。
車位雙條件排除（AND）：車位總價比與車位單價「同時」超標才排除，
僅一條件超標保留。
"""
from __future__ import annotations


def segment_median(rows, *, seg: str, type: str) -> float:
    """同段落＋同型態全形population 的單價中位數（禁只取同坪數）。"""
    vals = sorted(r["ppp"] for r in rows if r.get("seg") == seg and r.get("type") == type)
    n = len(vals)
    if n == 0:
        raise ValueError(f"no comparable rows in segment {seg!r} type {type!r}")
    mid = n // 2
    if n % 2:
        return vals[mid]
    return (vals[mid - 1] + vals[mid]) / 2.0


def _parking_excluded(row, cal) -> bool:
    ratio = cal.get("parking_ratio")
    price_max = cal.get("parking_price_max")
    if ratio is None and price_max is None:
        return False
    over_ratio = ratio is not None and row.get("pk_ratio", 0) > ratio
    over_price = price_max is not None and row.get("pk_price", 0) > price_max
    return over_ratio and over_price


def lowball_select(rows, cal) -> list:
    """低單價圈選（t03a／5A 族口徑由 cal 給）：
    - 型態在 cal.types
    - 單價 ≤ 中位 × ratio（含等號）
    - 坪數面積帶（含兩端）
    - 公寓僅店面（cal.apartment_use，預設 店面）
    - 車位雙條件排除（AND）
    """
    types = cal["types"]
    ratio = cal["ratio"]
    amin, amax = cal["area_min"], cal["area_max"]
    apt_use = cal.get("apartment_use", "店面")
    out = []
    for r in rows:
        if r.get("type") not in types:
            continue
        if not r["ppp"] <= r["median"] * ratio:
            continue
        if not (amin <= r["ping"] <= amax):
            continue
        if r.get("type") == "公寓" and r.get("use") != apt_use:
            continue
        if _parking_excluded(r, cal):
            continue
        out.append(r)
    return out
