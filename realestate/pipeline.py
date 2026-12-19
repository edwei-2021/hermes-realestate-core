"""任務管線（SPEC-ARCH §0 規則3／C6）。

調度准入＝真 L2 契約：Scheduler.run_begin 回 Slot（准入）或 Yielded
（拒絕）。Slot 一律收尾 exactly-once（done|failed|yielded），可讓路段落
呼叫 checkpoint()；禁把 Slot 當拒絕、禁漏 end（覆核 12-19 P0-1）。
投递埠＝send(key, text) 單一簽名；每個 run 只發一則終態通知；
發送失敗記 notes、絕不宣稱送達（覆核 12-19 P0-4）。
"""
from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass, field

from . import calibers, scan

_PRIORITY = {"manual": "manual", "scheduled": "scheduled",
             "interactive": "interactive"}


@dataclass
class RunResult:
    status: str                      # done | partial | error | yielded
    counts: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    yielded: str | None = None       # L2 Yielded.reason（C6）
    results: list = field(default_factory=list)
    cursor: int | None = None
    resumed_from: int | None = None
    slot_end: str | None = None      # Slot 收口狀態（done|failed|yielded，可觀測）


def _cursor_path(cursor_dir, task_id: str) -> pathlib.Path:
    return pathlib.Path(cursor_dir) / f"{task_id}.json"


def _notify(delivery, key: str, text: str, notes: list) -> None:
    """投遞失敗＝記錄失敗；不改任務終態、不重試成兩則（覆核 12-19 P0-4）。"""
    try:
        delivery.send(key, text)
    except Exception as e:  # noqa: BLE001 —— 投遞失敗不改任務終態
        notes.append(f"delivery_failed:{type(e).__name__}:{e}")


def _end(slot, status: str) -> None:
    """Slot exactly-once 收尾；已收口者不重複 end。"""
    if slot is not None and getattr(slot, "ended", None) is None:
        slot.end(status)


def run_task(task_id: str, *, scheduler=None, egress, pool, delivery, clock,
             trigger: str = "scheduled", cursor_dir=None,
             scan_round_id=None, trace_id=None) -> RunResult:
    slot = None
    if scheduler is not None:
        admitted = scheduler.run_begin(
            task_id, priority=_PRIORITY.get(trigger, "scheduled"))
        if hasattr(admitted, "reason"):            # L2 Yielded(name, reason, waited_s)
            reason = admitted.reason
            return RunResult(status="yielded", yielded=reason,
                             notes=[f"scheduler yielded: {reason}"])
        if hasattr(admitted, "end"):               # L2 Slot＝准入（覆核 12-19 P0-1）
            slot = admitted

    cal = calibers.load(task_id)
    kind = cal.get("kind", "scan")
    notes: list = []
    try:
        if kind == "scan":
            r = scan.run_scan(task_id, egress=egress, pool=pool, clock=clock,
                              slot=slot, scan_round_id=scan_round_id,
                              trace_id=trace_id)
            rr = RunResult(status=r.status, counts=r.counts, notes=list(r.notes),
                           results=r.results)
        elif kind == "digest":
            rr = _run_digest(task_id, cal, egress, pool, clock, slot,
                             scan_round_id, trace_id)
        elif kind == "backfill":
            rr = _run_backfill(task_id, cal, egress, pool, clock, cursor_dir, slot)
        elif kind == "crawl":
            rr = _run_crawl(task_id, cal, egress, pool, clock, slot,
                            scan_round_id, trace_id)
        else:
            raise ValueError(f"unknown task kind {kind!r} for {task_id}")
    except Exception as e:  # noqa: BLE001 —— 崩潰也收尾（不裸 raise，Ed 全局觀規則）
        msg = f"task {task_id} error: {e}"
        _notify(delivery, "system", msg, notes)
        _end(slot, "failed")
        return RunResult(status="error", notes=[msg, *notes],
                         slot_end=getattr(slot, "ended", None) if slot else None)

    if rr.status in ("partial", "error"):
        # 每 run 唯一一則終態通知（覆核 12-19 P0-4：禁 error 路徑雙語兩則）
        _notify(delivery, "system",
                f"task {task_id} {rr.status}: {'; '.join(rr.notes)}", notes)
    if notes:
        rr.notes = list(rr.notes) + notes
    if rr.status == "yielded":
        _end(slot, "yielded")
        rr.yielded = rr.yielded or "preempted"
    else:
        _end(slot, "done")
    if slot is not None:
        rr.slot_end = getattr(slot, "ended", None)
    return rr


def _run_digest(task_id, cal, egress, pool, clock, slot, scan_round_id, trace_id) -> RunResult:
    r = scan.run_scan(task_id, egress=egress, pool=pool, clock=clock, slot=slot,
                      scan_round_id=scan_round_id, trace_id=trace_id)
    counts = dict(r.counts)
    counts["total"] = len(pool.rows)               # 摘要一律從池驗證（驗收規格）
    return RunResult(status=r.status, counts=counts, notes=list(r.notes), results=r.results)


def _run_backfill(task_id, cal, egress, pool, clock, cursor_dir, slot) -> RunResult:
    """分頁回填：游標＝已驗證處理列數；中斷一律存游標，告警由 run_task 發唯一一則。"""
    src = (cal.get("sources") or ["seed"])[0]
    pkf = (cal.get("pk_field") or {}).get(src, "pk")
    path = _cursor_path(cursor_dir, task_id) if cursor_dir else None
    cursor = 0
    resumed_from = None
    if path and path.exists():
        cursor = json.loads(path.read_text(encoding="utf-8"))["cursor"]
        resumed_from = cursor

    def save():
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"cursor": cursor}), encoding="utf-8")

    try:
        while True:
            if slot is not None and not slot.checkpoint():
                save()
                return RunResult(status="yielded", cursor=cursor,
                                 resumed_from=resumed_from,
                                 notes=[f"yielded at cursor={cursor}"])
            rows = egress.fetch(src)
            if not rows:
                break
            for raw in rows:
                pk, row = _norm(pkf, raw)
                if not pk.startswith(f"{src}:"):
                    pk = f"{src}:{pk}"
                pool.upsert(pk, row)
            cursor += len(rows)
            save()
    except Exception as e:  # noqa: BLE001 —— 任何中斷都存游標，回 error 由上層發一則
        save()
        return RunResult(
            status="error",
            notes=[f"{type(e).__name__}: {e} (cursor={cursor} saved)"],
            cursor=cursor)
    return RunResult(status="done", counts={"processed": cursor}, cursor=cursor,
                     resumed_from=resumed_from,
                     notes=[f"resumed from {resumed_from}"] if resumed_from is not None else [])


def _run_crawl(task_id, cal, egress, pool, clock, slot, scan_round_id, trace_id) -> RunResult:
    r = scan.run_scan(task_id, egress=egress, pool=pool, clock=clock, slot=slot,
                      scan_round_id=scan_round_id, trace_id=trace_id)
    counts = dict(r.counts)
    counts["crawled"] = counts.get("rows", 0)
    return RunResult(status=r.status, counts=counts, notes=list(r.notes),
                     results=r.results)


def _norm(pkf, raw):
    from . import norm as _n
    return _n.normalize(raw, pk_field=pkf)
