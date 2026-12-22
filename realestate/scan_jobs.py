"""掃描任務接線件（live_round／cron_daily 共用同源；unit CI 可 import）。

契约（覆核 R2）：
- guarded(source, genfn)：adapter 任何例外補 .source → run_scan 的源隔離協定
  （失敗≠缺席）；已帶同 .source 的例外（Capped／SourceDegraded）原樣通過。
- ParserEgress：caliber 源名 → adapter job；接線錯誤（KeyError/TypeError…）
  同樣補 .source，讓該源如實記 failure，不炸整輪。
"""
from __future__ import annotations

import time


class AdapterError(Exception):
    """任何 adapter 例外都補 .source → scan 的隔離協定（失敗≠缺席，R2）。"""

    def __init__(self, source: str, cause: Exception):
        self.source = source
        self.code = getattr(cause, "code", type(cause).__name__)
        super().__init__(f"{type(cause).__name__}: {cause}")


class SystemClock:
    def now(self):
        return int(time.time())


def guarded(source: str, genfn):
    def run():
        try:
            yield from genfn()
        except Exception as e:  # noqa: BLE001 —— 隔離協定
            if getattr(e, "source", None) == source:  # Capped 原樣通過
                raise
            raise AdapterError(source, e) from e
    return run


class ParserEgress:
    """caliber 源名 → 正式 adapter（jobs 由調度腳本注入，任務模組不內嵌口徑）。"""

    def __init__(self, port_factory, jobs: dict):
        self.port_factory, self.jobs = port_factory, jobs

    def fetch(self, name: str, **kw):
        try:
            it = self.jobs[name](self.port_factory(name))
        except Exception as e:  # noqa: BLE001 —— 接線錯誤（KeyError/TypeError…）
            if getattr(e, "source", None) == name:
                raise
            raise AdapterError(name, e) from e  # 補 .source → run_scan 當該源失敗
        return it() if callable(it) else it
