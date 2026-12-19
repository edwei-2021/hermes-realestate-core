"""舊池沿用閘（Ed 規則 11-07）。

只有「舊池篩選條件不嚴於新任務」才可沿用：舊池每有一道限制，新任務
口徑必須被舊池完全涵蓋；新任務未設限的欄位，舊池若設限即缺族 → 不可沿用。
不確定一律重掃（回 False）。
"""
from __future__ import annotations


def _is_min_key(key: str) -> bool:
    return "min" in key


def may_reuse(old, *, task_caliber: dict) -> bool:
    old_filter = (old or {}).get("filter") or {}
    for key, ov in old_filter.items():
        if ov is None:
            continue
        nv = task_caliber.get(key)
        if nv is None:                       # 舊池設限、新任務全帶 → 舊池缺族
            return False
        if _is_min_key(key):
            if ov > nv:                      # 舊下限高于新下限 → 舊池漏掉 [nv, ov)
                return False
        else:
            if ov < nv:                      # 舊上限低于新上限 → 舊池漏掉 (ov, nv]
                return False
    return True
