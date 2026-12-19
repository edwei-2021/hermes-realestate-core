"""L1 envelope 適配（C2：掃描戳只進 envelope.fetched_at，絕不進 payload）。

覆核 12-19 P0-3：真 L1 pin 區分「欄位缺席（准）」與「欄位存在但為 None
（拒）」——缺座標必須整組省略，不得發 lat=None；座標成對出現時先驗
型別∕值域再帶入。缺 lat∕lng 只有一邊＝資料錯誤，直接拒。
payload 冪等：同實質資料重跑 → 同 payload hash → L1 零新 revision。
"""
from __future__ import annotations

from .geo import validate_point

_STAMP_KEYS = {"observed_at_s", "observed_last", "scan_ts", "scanned_at", "fetched_at"}


def to_envelope(std: dict, *, fetched_at_s: int, key: str | None = None) -> dict:
    """標準列 → L1 ingest 列。key 缺省用 std['id']；掃描戳只落 fetched_at。"""
    if key is None:
        key = std["id"]
    if not isinstance(key, str) or not key:
        raise ValueError(f"envelope key must be a non-empty str, got {key!r}")
    if isinstance(fetched_at_s, bool) or not isinstance(fetched_at_s, (int, float)):
        raise ValueError(f"fetched_at_s must be epoch seconds (int/float), got {fetched_at_s!r}")
    fetched_at = int(fetched_at_s)          # 整數 Unix 秒（X3 同時間基準）
    if fetched_at < 0:
        raise ValueError(f"fetched_at must be non-negative epoch seconds: {fetched_at}")
    payload = {k: v for k, v in std.items()
               if k not in _STAMP_KEYS and k not in ("lat", "lng")}
    env = {"key": key, "payload": payload, "fetched_at": fetched_at}
    lat, lng = std.get("lat"), std.get("lng")
    if (lat is None) != (lng is None):
        raise ValueError(f"lat/lng must appear paired for key {key}: lat={lat!r} lng={lng!r}")
    if lat is not None:
        validate_point(lat, lng)            # 型別∕值域（NaN∕bool∕>90∕180 拒）
        env["lat"] = float(lat)
        env["lng"] = float(lng)
    return env