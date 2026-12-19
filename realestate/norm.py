"""正規化＋詞彙表（SPEC-ARCH §3；§0 規則4：缺欄＝保留＋品質旗標，不編造）。

C9：交易別 tx_kind(sale|rent|auction) 與物件型態 prop_form 分離；
來源中文詞映射為正體枚舉值。缺欄位不拒收、不補值。
"""
from __future__ import annotations

TX_KIND = {"sale": "sale", "rent": "rent", "auction": "auction",
           "出售": "sale", "出租": "rent", "拍賣": "auction"}
PROP_FORM = {"房屋": "house", "土地": "land", "公寓": "apartment",
             "華廈": "mansion", "電梯大樓": "building", "透天": "townhouse",
             "車位": "parking", "套房": "suite"}


def normalize(raw: dict, *, pk_field: str = "pk") -> tuple:
    """回傳 (pk, row)。row 只含實質欄位——嚴禁塞掃描時間戳（C2 冪等）。"""
    row = dict(raw)
    pk = row.get(pk_field)
    if pk is None:
        raise ValueError(f"source row missing pk field {pk_field!r}: keys={sorted(row)}")
    # Validate the source's own identifier before run_scan adds a source prefix.
    # L1 only checks the final envelope key; otherwise an empty native ID would
    # become e.g. "591:", pass L1 validation, and authorize a false removal.
    if (isinstance(pk, bool) or not isinstance(pk, (str, int))
            or not str(pk).strip()):
        raise ValueError(
            f"source row has invalid pk field {pk_field!r}: {pk!r} "
            f"(must be non-blank str/int, got {type(pk).__name__})")
    if "tx_kind" in row:
        row["tx_kind"] = TX_KIND.get(row["tx_kind"], row["tx_kind"])
    if "prop_form" in row:
        row["prop_form"] = PROP_FORM.get(row["prop_form"], row["prop_form"])
    return str(pk), row


def match_key(std: dict) -> str:
    """嚴格 crosswalk 鍵：city|district|address 正規化（X1 未採納前的比對面）。"""
    parts = [str(std.get(k, "")).strip() for k in ("city", "district", "address")]
    return "|".join(p.replace(" ", "") for p in parts)