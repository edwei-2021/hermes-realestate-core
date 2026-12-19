"""任務管線（SPEC-ARCH §0 規則3／C6）。

調度准入走 scheduler port（L2 正典回 Yielded 型物件；禁布林 paused 旗標）。
投递是 effectful 整合層；崩潰路徑也必須收尾（Ed 全局觀規則：error 同樣
發收尾訊息，不留半輪）。
"""
from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass, field

from . import calibers, scan


@dataclass
class RunResult:
    status: str                      # done | partial | error | yielded
    counts: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    yielded: str | None = None       # L2 Yielded.reason（C6）
    results: list = field(default_factory=list)
    cursor: int | None = None
    resumed_from: int | None = None


def _cursor_path(cursor_dir, task_id: str) -> pathlib.Path:
    return pathlib.Path(cursor_dir) / f"{task_id}.json"


def run_task(task_id: str, *, scheduler=None, egress, pool, delivery, clock,
             trigger: str = "scheduled", cursor_dir=None) -> RunResult:
    if scheduler is not None:
        res = scheduler.run_begin(task_id, trigger)
        if res != "proceed":
            reason = getattr(res, "reason", None) or str(res)
            return RunResult(status="yielded", yielded=reason,
                             notes=[f"scheduler yielded: {reason}"])

    cal = calibers.load(task_id)
    kind = cal.get("kind", "scan")
    try:
        if kind == "scan":
            r = scan.run_scan(task_id, egress=egress, pool=pool, clock=clock)
            rr = RunResult(status=r.status, counts=r.counts, notes=list(r.notes),
                           results=r.results)
        elif kind == "digest":
            rr = _run_digest(task_id, cal, egress, pool, clock)
        elif kind == "backfill":
            rr = _run_backfill(task_id, cal, egress, pool, clock, cursor_dir, delivery)
        elif kind == "crawl":
            rr = _run_crawl(task_id, cal, egress, pool, clock)
        else:
            raise ValueError(f"unknown task kind {kind!r} for {task_id}")
    except Exception as e:
        msg = f"task {task_id} error: {e}"
        delivery.send("system", msg)                 # 收尾訊息必發（崩潰也收尾）
        return RunResult(status="error", notes=[msg])

    if rr.status in ("partial", "error"):
        delivery.send("system", f"task {task_id} {rr.status}: {'; '.join(rr.notes)}")
    return rr


def _run_digest(task_id, cal, egress, pool, clock) -> RunResult:
    r = scan.run_scan(task_id, egress=egress, pool=pool, clock=clock)
    counts = dict(r.counts)
    counts["total"] = len(pool.rows)               # 摘要一律從池驗證（驗收規格）
    return RunResult(status=r.status, counts=counts, notes=list(r.notes), results=r.results)


def _run_backfill(task_id, cal, egress, pool, clock, cursor_dir, delivery) -> RunResult:
    src = (cal.get("sources") or ["seed"])[0]
    pkf = (cal.get("pk_field") or {}).get(src, "pk")
    path = _cursor_path(cursor_dir, task_id) if cursor_dir else None
    cursor = 0
    resumed_from = None
    if path and path.exists():
        cursor = json.loads(path.read_text(encoding="utf-8"))["cursor"]
        resumed_from = cursor
    try:
        while True:
            rows = egress.fetch(src)
            if not rows:
                break
            for raw in rows:
                pk, row = _norm(pkf, raw)
                pool.upsert(pk, row)
            cursor += len(rows)
            if path:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"cursor": cursor}), encoding="utf-8")
    except Exception as e:
        if type(e).__name__ != "FetchError" and not hasattr(e, "source"):
            raise
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"cursor": cursor}), encoding="utf-8")
        msg = f"task {task_id} error: {e} (cursor={cursor} saved)"
        delivery.send("system", msg)                 # 崩潰收尾：游標已存＋告警
        return RunResult(status="error", notes=[msg], cursor=cursor)
    return RunResult(status="done", counts={"processed": cursor}, cursor=cursor,
                     resumed_from=resumed_from,
                     notes=[f"resumed from {resumed_from}"] if resumed_from is not None else [])


def _run_crawl(task_id, cal, egress, pool, clock) -> RunResult:
    pkf_map = cal.get("pk_field") or {}
    n = 0
    for src in cal.get("sources") or []:
        for raw in egress.fetch(src):
            pk, row = _norm(pkf_map.get(src, "pk"), raw)
            pool.upsert(pk, row)
            n += 1
    return RunResult(status="done", counts={"crawled": n})


def _norm(pkf, raw):
    from . import norm as _n
    return _n.normalize(raw, pk_field=pkf)
