"""看門狗（SPEC-ARCH §2／C8）。

狀態契約（v1）：state[target] = 正規化後的被追蹤欄位 dict（純值來源包成
{"state": v}）。終態（拍定∕承受∕賣出）→ 僅進 pending_confirm，永不自動停追；
confirm_stop 由人工執行。
首觀規則：非終態＝基線靜默；終態＝發 Alert＋待確認（caliber
first_obs_terminal_confirm，v1 預設 True，T1122A 若要基線制由 caliber 關）。
同觀測多筆變更 → flush 合併一則訊息。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Alert:
    target: str
    text: str


class Watchdog:
    SCHEMA_VERSION = 1

    def __init__(self, spec: dict, *, delivery, human):
        self.spec = spec
        self.delivery = delivery
        self.human = human
        self.targets = list(spec.get("targets") or [])
        self.only = spec.get("only")
        self.terminal = set(spec.get("terminal_states") or [])
        self.delist_is_sold = bool(spec.get("delist_is_sold", False))
        self.first_obs_terminal_confirm = bool(spec.get("first_obs_terminal_confirm", True))
        self._state: dict = {}
        self._queue: list[Alert] = []
        self.pending_confirm: set = set()
        self.stopped: set = set()

    def _normalize(self, value):
        if isinstance(value, dict):
            keys = self.only or list(value)
            tracked = {k: value.get(k) for k in keys}
            state = value.get("state")
        else:
            tracked = {"state": value}
            state = value
        if self.delist_is_sold and state == "下架":
            self.terminal = self.terminal | {"下架"}
        return tracked, state

    def observe(self, snapshot: dict) -> list:
        alerts: list[Alert] = []
        for target, value in snapshot.items():
            if target not in self.targets or target in self.stopped:
                continue
            tracked, state = self._normalize(value)
            prev = self._state.get(target)
            if prev is None:
                self._state[target] = tracked
                if state in self.terminal and self.first_obs_terminal_confirm:
                    a = Alert(target, f"{self.spec.get('name', '')} {target}: 首見終態 {state}（待人工確認）")
                    alerts.append(a)
                    self._queue.append(a)
                    self.pending_confirm.add(target)
                continue
            if tracked != prev:
                diffs = "; ".join(
                    f"{self.spec.get('name', '')} {target} {k} {prev.get(k)}→{tracked.get(k)}"
                    for k in tracked if prev.get(k) != tracked.get(k))
                a = Alert(target, diffs if diffs else
                          f"{self.spec.get('name', '')} {target}: {state}")
                alerts.append(a)
                self._queue.append(a)
                self._state[target] = tracked
                if state in self.terminal:
                    self.pending_confirm.add(target)
        return alerts

    def flush(self, delivery=None) -> list:
        if not self._queue:
            return []
        merged = "\n".join(a.text for a in self._queue)
        self._queue.clear()
        d = delivery or self.delivery
        d.send(self.spec.get("channel", "task"), merged)
        return [merged]

    def confirm_stop(self, target: str) -> None:
        self.pending_confirm.discard(target)
        self.stopped.add(target)

    def stopped_or_running(self) -> str:
        running = [t for t in self.targets if t not in self.stopped]
        if not running:
            return "all stopped"
        return " ".join(f"{t} running" for t in running)
