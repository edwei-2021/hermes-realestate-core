"""投遞路由（L3 薄適配，C6）。

v1：send 回傳通道字串作為最小 receipt；對齊 L3 Receipt 的完整物件在
switch 換軌時升級（規格 ACCEPTANCE-SPEC v0.2）。
紅線：system 告警一律只進 TG Home，不得被任務路由捎帶。
"""
from __future__ import annotations


class RouteError(Exception):
    def __init__(self, code: str, msg: str = ""):
        super().__init__(f"{code}: {msg}" if msg else code)
        self.code = code


class Delivery:
    def __init__(self, table: dict):
        self._table = table or {}

    def task_channel(self, task_id: str) -> str:
        ch = (self._table.get("tasks") or {}).get(task_id)
        if ch is None:
            raise RouteError("no_route", task_id)
        return ch

    def send(self, kind: str, task_id, text: str) -> str:
        if kind == "system":
            return self._table.get("system", "tg_home")
        if kind == "task":
            return self.task_channel(task_id)
        raise RouteError("bad_kind", f"kind={kind!r}")
