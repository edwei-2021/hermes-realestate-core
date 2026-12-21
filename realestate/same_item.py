"""同件判定器 same_item_v2（P6 出口閘三元件之一，REBUILD-PLAN §3.6）。

三閘依序＝座標錨（anchor_m）→ 屬性閘（形態/段別、坪數容差、樓層）→
影像閘（dHash Hamming ≤ hash_max_hamming）。任一閘矛盾＝different；
閘 needed 但證據缺＝uncertain（不編造、保守律同 crosswalk：建議不是合併，
L1 源內建鍵永不動）。口徑參數正典 reg/calibers/l5_same_item.yaml。
"""
from __future__ import annotations

from .calibers import load as load_caliber
from .geo import distance_m


def _hamming(h1: str, h2: str) -> int:
    a, b = int(h1, 16), int(h2, 16)
    if a.bit_length() > 64 or b.bit_length() > 64:
        raise ValueError("dHash 超過 64-bit")
    return (a ^ b).bit_count()


def verdict(a: dict, b: dict, cal: dict | None = None) -> str:
    """'same' | 'different' | 'uncertain'。row 欄位（缺=None）：
    lat/lon、form、area_ping、floor、dhash。"""
    cal = cal or load_caliber("l5_same_item")

    for r in (a, b):
        if r.get("form") is None:
            return "uncertain"
    if a["form"] != b["form"]:
        return "different"

    # 閘1 座標錨
    if (a.get("lat") is None) != (b.get("lat") is None):
        return "uncertain"
    if a.get("lat") is not None:
        if distance_m((a["lat"], a["lon"]), (b["lat"], b["lon"])) > cal["anchor_m"]:
            return "different"
    else:
        return "uncertain"        # 無座標＝第一閘無法過（缺座標列不入圈）

    # 閘2 屬性閘
    if a.get("area_ping") is not None and b.get("area_ping") is not None:
        hi = max(a["area_ping"], b["area_ping"])
        if hi > 0 and abs(a["area_ping"] - b["area_ping"]) / hi > cal["area_rel_tol"]:
            return "different"
    if a.get("floor") is not None and b.get("floor") is not None \
            and a["floor"] != b["floor"]:
        return "different"

    # 閘3 影像閘
    h1, h2 = a.get("dhash"), b.get("dhash")
    if h1 is None or h2 is None:
        return "uncertain"        # 屬性閘過了但影像閘無法核
    return "same" if _hamming(h1, h2) <= cal["hash_max_hamming"] else "different"
