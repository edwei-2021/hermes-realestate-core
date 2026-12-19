"""投递埠＋L3 薄適配（C6；覆核 12-19 P0-4）。

單一埠簽名：send(key, text)。key=="system" → 系統通道；否則 key＝task_id
→ tasks 路由。紅線：system 一律只進 TG Home，不得被任務路由捎帶。
兩種模式：
  - 路由模式（未注入 deliver，單元∕部署交接）：回通道名。這是路由查證，
    不是送達證明——呼叫端不得據此宣稱已送達。
  - L3 接線模式（注入 deliver callable）：以真 L3 Message 驗證後送出，
    保留回傳的 Receipt；任何失敗拋 DeliveryError，由管線記為失敗。
"""
from __future__ import annotations

import re

_KEY_SAFE = re.compile(r"[^a-z0-9_]+")


class RouteError(Exception):
    def __init__(self, code: str, msg: str = ""):
        super().__init__(f"{code}: {msg}" if msg else code)
        self.code = code


class DeliveryError(Exception):
    def __init__(self, code: str, msg: str = ""):
        super().__init__(f"{code}: {msg}" if msg else code)
        self.code = code


def _slug(value: str) -> str:
    """L3 KEY_RE（^[a-z0-9_]+$）安全化：大寫∕連字號∕冒號 → 底線。"""
    out = _KEY_SAFE.sub("_", str(value).lower()).strip("_")
    if not out:
        raise RouteError("bad_key", repr(value))
    return out


class Delivery:
    def __init__(self, table: dict | None = None, *, deliver=None):
        self._table = table or {}
        self._deliver = deliver
        self.receipts: list = []           # L3 模式的 Receipt 留存（送達證據）

    def task_channel(self, task_id: str) -> str:
        ch = (self._table.get("tasks") or {}).get(task_id)
        if ch is None:
            raise RouteError("no_route", task_id)
        return ch

    def resolve(self, key: str) -> str:
        if key == "system":
            ch = self._table.get("system")
            if ch is None:
                raise RouteError("no_route", "system")
            return ch
        return self.task_channel(key)

    def send(self, key: str, text: str):
        channel = self.resolve(key)
        if self._deliver is None:
            return channel                 # 路由查證值，非送達證明
        try:
            from opscore.delivery import Message
        except ImportError as e:           # pragma: no cover —— 部署缺件
            raise DeliveryError("l3_unavailable", str(e)) from e
        msg = Message(task_id=_slug(key),
                      intent="alert" if key == "system" else "report",
                      channel=_slug(channel), text=text)
        try:
            receipt = self._deliver(msg)
        except Exception as e:  # noqa: BLE001 —— 任何投遞失敗都是失敗
            raise DeliveryError("delivery_failed", f"{channel}: {e}") from e
        self.receipts.append(receipt)
        return receipt
