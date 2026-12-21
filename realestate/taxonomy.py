"""L5 taxonomy：受控詞映射＋建物形態覆核（P6 出口閘「誤標覆核」）。

覆核正典（REBUILD-PLAN §3.6／Ed 定案；14 件透天 6 件誤標教訓）：
網站「建物形態」欄不可採信，以樓層＋格局證據反推；只有**證據與
declared 矛盾**才回報 suspect——缺證據不下判斷、絕不自動改標
（保守律同 crosswalk：建議不是合併）。詞彙與參數正典在 reg/taxonomy.yaml。
"""
from __future__ import annotations

import pathlib

import yaml

_ROOT = pathlib.Path(__file__).resolve().parents[1]


def load_taxonomy() -> dict:
    return yaml.safe_load((_ROOT / "reg" / "taxonomy.yaml").read_text(encoding="utf-8"))


def normalize(raw_form: str, tax: dict | None = None) -> str:
    tax = tax or load_taxonomy()
    key = (raw_form or "").strip()
    if key in tax["synonyms"]:
        return tax["synonyms"][key]
    raise KeyError(f"未受控的建物形態詞 {raw_form!r}（先入 synonyms 映射再送）")


def review_form(row: dict, tax: dict | None = None) -> dict:
    """回 {declared, verdict: ok|suspect|no_evidence, reasons:[...]}。

    row 欄位（缺=None）：form（受控詞）、floors（棟最高樓數）、
    has_elevator、is_whole_building。
    """
    tax = tax or load_taxonomy()
    rv = tax["review"]
    declared = row.get("form")
    floors = row.get("floors")
    elev = row.get("has_elevator")
    whole = row.get("is_whole_building")
    reasons: list[str] = []

    if declared == "apartment":
        if elev is True:
            reasons.append("公寓但有電梯")
        if floors is not None and floors > rv["apartment_floor_max"]:
            reasons.append(f"公寓但 {floors} 樓 > {rv['apartment_floor_max']}")
        if whole is True:
            reasons.append("公寓但整棟出售（透天族證據）")
    elif declared == "townhouse":
        if floors is not None and floors > rv["townhouse_max_floors"]:
            reasons.append(f"透天但 {floors} 樓 > {rv['townhouse_max_floors']}")
    elif declared in ("elevator_building", "flash"):
        if elev is False and floors is not None \
                and floors <= rv["apartment_floor_max"]:
            reasons.append("電梯大樓/華廈卻無電梯且低樓層（公寓證據）")
    else:
        return {"declared": declared, "verdict": "no_evidence", "reasons": []}

    has_evidence = any(v is not None for v in (floors, elev, whole))
    if not has_evidence:
        return {"declared": declared, "verdict": "no_evidence", "reasons": []}
    return {"declared": declared,
            "verdict": "suspect" if reasons else "ok",
            "reasons": reasons}
