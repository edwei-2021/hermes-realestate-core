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
import re
from dataclasses import dataclass, field

from . import calibers, scan
from .envelope import to_envelope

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


_TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")


def _cursor_path(cursor_dir, task_id: str) -> pathlib.Path:
    if not isinstance(task_id, str) or not _TASK_ID_RE.match(task_id or ""):
        raise ValueError(f"illegal task_id for cursor path: {task_id!r}")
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
    cal = None
    slot = None
    notes: list = []
    try:
        if scheduler is not None:
            admitted = scheduler.run_begin(
                task_id, priority=_PRIORITY.get(trigger, "scheduled"))
            if hasattr(admitted, "reason"):        # L2 Yielded(name, reason, waited_s)
                reason = admitted.reason
                return RunResult(status="yielded", yielded=reason,
                                 notes=[f"scheduler yielded: {reason}"])
            if hasattr(admitted, "end"):           # L2 Slot＝准入（覆核 12-19 P0-1）
                slot = admitted
            else:
                # 准入回傳不认识的物件＝未取得 Slot，禁止無 Slot 硬跑。
                raise TypeError(
                    f"scheduler.run_begin returned unexpected object "
                    f"{admitted!r}; admission not enforced")
        # 准入後的一切（含口徑載入）都在同一保護域（覆核 R2 B3：
        # preflight 例外不得外逃洩漏 Slot）——exactly-once 收尾。
        cal = calibers.load(task_id)
        kind = cal.get("kind", "scan")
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
    # 覆核 R2 B2：total＝對宣告的各源池下真 L1 SELECT（非 FakePool.rows）；
    # 定義＝目前未 gone 的列數（未经 crosswalk 去重——去重视图另案）。
    if hasattr(pool, "query"):
        total = 0
        for src in (cal.get("sources") or []):
            # COUNT(*) returns one row even for an empty, registered pool.
            # A failed read cannot be presented as a verified zero. Let the
            # task's error closure preserve the failure and release its Slot.
            got = pool.query(scan.pool_name(task_id, src),
                             "SELECT COUNT(*) AS n FROM records "
                             "WHERE gone_at IS NULL")
            if (not isinstance(got, list) or len(got) != 1
                    or not isinstance(got[0], dict)
                    or type(got[0].get("n")) is not int or got[0]["n"] < 0):
                raise ValueError(f"invalid L1 digest count for source {src!r}: {got!r}")
            total += got[0]["n"]
    else:
        total = len(pool.rows)                     # 記憶體池（單元測路徑）
    counts["total"] = total
    return RunResult(status=r.status, counts=counts, notes=list(r.notes), results=r.results)


def _run_backfill(task_id, cal, egress, pool, clock, cursor_dir, slot) -> RunResult:
    """分頁回填：游標＝已驗證處理列數；中斷一律存游標，告警由 run_task 發唯一一則。"""
    src = (cal.get("sources") or ["seed"])[0]
    pkf = (cal.get("pk_field") or {}).get(src, "pk")
    path = _cursor_path(cursor_dir, task_id) if cursor_dir else None
    cursor = 0
    resumed_from = None
    invalid_total = 0
    bf_notes: list = []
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
            rows = _fetch(egress, src, cursor)     # 重啟帶游標（支援的 adapter）
            if not rows:
                break
            # 覆核 R2 B2＋R5：真 L1 回填走與掃描同一 ingest 埠——源限定
            # envelope＋full_round=False（回填≠全集，不推進缺席）＋穩定
            # scan_round_id 可重放；行級驗證隔離（ poison 列跳過記帳，
            # 游標照常前進——否則一列壞資料永久卡死回填）。
            observed = int(clock.now())
            page, bad = [], 0
            for raw in rows:
                try:
                    pk, row = _norm(pkf, raw)
                    if not pk.startswith(f"{src}:"):
                        pk = f"{src}:{pk}"
                    env = to_envelope(row, fetched_at_s=observed, key=pk)
                    json.dumps(env["payload"], ensure_ascii=False, allow_nan=False)
                except (ValueError, TypeError, OverflowError):
                    bad += 1
                    continue
                page.append((pk, row, env))
            if bad:
                invalid_total += bad
                bf_notes.append(f"backfill skipped {bad} invalid rows at cursor={cursor}")
            if hasattr(pool, "ingest"):
                pool.ingest(scan.pool_name(task_id, src), [e for _, _, e in page],
                            trace_id=f"backfill:{task_id}",
                            scan_round_id=f"backfill-p{cursor}",
                            full_round=False, now=observed)
            else:
                for pk, row, _ in page:
                    pool.upsert(pk, row)
            cursor += len(rows)                    # 壞列已記帳＝已處理，游標前進
            save()
    except Exception as e:  # noqa: BLE001 —— 任何中斷都存游標，回 error 由上層發一則
        save()
        return RunResult(
            status="error",
            notes=[f"{type(e).__name__}: {e} (cursor={cursor} saved)"],
            cursor=cursor)
    counts = {"processed": cursor, "invalid_rows": invalid_total}
    done_notes = [f"resumed from {resumed_from}"] if resumed_from is not None else []
    return RunResult(status="done", counts=counts, cursor=cursor,
                     resumed_from=resumed_from, notes=done_notes + bf_notes)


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


def _fetch(egress, src, cursor):
    """抓取埠向後相容：adapter 宣告 cursor 參數才傳重啟頁碼（覆核 R2 B2）。"""
    import inspect
    try:
        signature = inspect.signature(egress.fetch)
    except (TypeError, ValueError):  # Only introspection failures use the old port.
        signature = None
    # Call the adapter outside the try: its TypeError/ValueError is a fetch
    # failure, never a reason to silently repeat a request without cursor.
    if signature is not None and "cursor" in signature.parameters:
        return egress.fetch(src, cursor=cursor)
    return egress.fetch(src)