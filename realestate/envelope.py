"""L1 envelope 適配（C2：掃描戳只進 envelope.fetched_at，絕不進 payload）。

payload 冪等：同實質資料重跑 → 同 payload hash → L1 零新 revision。
"""
from __future__ import annotations

_STAMP_KEYS = {"observed_at_s", "observed_last", "scan_ts", "scanned_at", "fetched_at"}


def to_envelope(std: dict, *, fetched_at_s: int, key: str | None = None) -> dict:
    """標準列 → L1 ingest 列。key 缺省用 std['id']；掃描戳只落 fetched_at。"""
    payload = {k: v for k, v in std.items() if k not in _STAMP_KEYS and k not in ("lat", "lng")}
    return {
        "key": key if key is not None else std["id"],
        "payload": payload,
        "fetched_at": int(fetched_at_s),
        "lat": std.get("lat"),
        "lng": std.get("lng"),
    }
