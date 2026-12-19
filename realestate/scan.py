"""掃描∕抓取邊界（SPEC-ARCH §1；C7/C2；覆核 12-19 P0-2）。

抓取埠契約（覆核 12-19 P0-2）：egress.fetch(source) 回
  - list／tuple ＝ 完整列舉（adapter 保證一次給齊）；
  - iterator ＝ 分頁源：完整耗盡＝complete，迭代中拋例外＝partial，
    例外一律不外逃。嚴禁從「回了一個 list」以外的事實推定 complete。
身分：池鍵一律源限定 `<source>:<pk>`——591 與 Sinyi 同名 native ID 不得
互相覆寫；真 L1 池（有 ingest）走 per-source 物理池 <task>_<source>，
經 to_envelope 提交，full_round 只在完整列舉時為 True（absence 政策歸 L1）。
失敗源 ≠ 缺席：0 筆嚴禁寫成 diff removal（R2）。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from . import calibers, norm
from .envelope import to_envelope


@dataclass
class SourceScanResult:
    source: str
    complete: bool
    rows: int = 0
    failure: str | None = None
    invalid: int = 0                 # 缺 pk 等整列校驗失敗數（不計入 complete）
    dataset: str = "default"


@dataclass
class ScanResult:
    status: str                      # done | partial | yielded
    counts: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    results: list = field(default_factory=list)   # list[SourceScanResult]


def _describe_error(exc: Exception) -> str:
    """下層的宣告碼∕明細是下游決策資訊（datacore errors.py 正典：code 為固定
    字串，下游據此決策），本層分類只做前綴、嚴禁改寫掉原因。"""
    parts = []
    code = getattr(exc, "code", None)
    msg = str(exc)
    if code:
        parts.append(str(code))
    if msg and msg not in parts:
        parts.append(msg)
    detail = ":".join(parts) or type(exc).__name__
    source = getattr(exc, "source", None)
    if source is not None and str(source) not in detail:
        detail = f"{detail}@{source}"
    return detail


def _is_fetch_error(exc: Exception) -> bool:
    return type(exc).__name__ == "FetchError" or hasattr(exc, "source")


def pool_name(task_id: str, source: str) -> str:
    """真 L1 物理池名（KEY 字符集）：每源∕任務獨立池，歷史互不覆寫。"""
    return re.sub(r"[^a-z0-9_]", "_", f"{task_id}_{source}".lower())


def run_scan(task_id: str, *, egress, pool, clock, slot=None,
             scan_round_id=None, trace_id=None) -> ScanResult:
    cal = calibers.load(task_id)
    sources = cal.get("sources") or []
    pkf = cal.get("pk_field") or {}
    use_l1 = hasattr(pool, "ingest")               # 真 L1 適配 vs 記憶體池
    if use_l1 and sources and scan_round_id is None:
        # L1 的去重鍵就是 scan_round_id；None 繞過它 → 重放會重複結算
        # missing_rounds（live probe 實測 marked_gone+1）＝重放假除牌。
        raise ValueError(
            "scan_round_id is required when scanning into L1: without a round "
            "id, full_round settlement bypasses L1 replay dedup and can "
            "falsely mark records gone on replay")
    results, notes = [], []
    n_rows = 0
    preempted = False
    for src in sources:
        rows_out: list[tuple[str, dict]] = []
        records_out: list[dict] = []
        failure = None
        invalid = 0
        complete = False
        observed = int(clock.now())                # 一源一觀測戳（覆核 R2 M1）
        try:
            it = egress.fetch(src)
            if not isinstance(it, (list, tuple)):
                it = iter(it)
            for raw in it:                         # iterator 完整耗盡才走到這之後
                try:
                    pk, row = norm.normalize(raw, pk_field=pkf.get(src, "pk"))
                    if not pk.startswith(f"{src}:"):
                        pk = f"{src}:{pk}"         # source-qualified identity
                    # Validate L1's generic envelope and JSON payload rules
                    # before authorizing full_round, also with a fake pool.
                    record = to_envelope(row, fetched_at_s=observed, key=pk)
                    json.dumps(record["payload"], ensure_ascii=False, allow_nan=False)
                except (ValueError, TypeError, OverflowError):
                    invalid += 1                   # row error => incomplete source
                    continue
                rows_out.append((pk, row))
                records_out.append(record)
            complete = True
        except Exception as e:  # noqa: BLE001 —— 含迭代中途的 FetchError
            if not _is_fetch_error(e):
                raise
            failure = f"{type(e).__name__}:{_describe_error(e)}"
            complete = False                       # 部分列舉絕不標 complete（P0-2）
            notes.append(f"source {src} fetch failed → partial（失敗≠缺席，R2）")
        if invalid:
            # 覆核 R2 B1：任何身份/結構驗證失敗 → 該源覆蓋未完成，
            # full_round 一律 False——無效列絕不授權缺席結算。
            complete = False
            failure = failure or f"invalid_rows:{src}"
        if use_l1:
            try:
                pool.ingest(pool_name(task_id, src), records_out,
                            trace_id=trace_id or f"{task_id}-scan",
                            scan_round_id=scan_round_id,
                            full_round=complete,   # 完整列舉才准 full_round
                            now=observed)          # 缺席事件用注入時鐘（R2 M1）
            except Exception as e:  # noqa: BLE001 —— 只隔離 L1 宣告的錯誤族
                if type(e).__name__ != "DatacoreError":
                    raise                          # 非 L1 契約例外＝程式錯誤，照常外逃
                complete = False
                cause = _describe_error(e)
                failure = failure or f"ingest_error:{src}:{cause}"
                notes.append(f"source {src} ingest failed（{cause}）→ partial（失敗≠缺席，R2）")
        else:
            for pk, row in rows_out:
                pool.upsert(pk, row)
        n_rows += len(rows_out)
        results.append(SourceScanResult(source=src, complete=complete,
                                        rows=len(rows_out), failure=failure,
                                        invalid=invalid))
        if invalid:
            notes.append(f"source {src} 剔除驗證失敗列 {invalid} 筆（記帳不靜默）")
        if slot is not None and not slot.checkpoint():
            preempted = True
            notes.append(f"preempted after source {src}")
            break
    if preempted:
        status = "yielded"
    else:
        status = "done" if all(r.complete for r in results) else "partial"
    counts = {"rows": n_rows,
              "sources_ok": sum(1 for r in results if r.complete),
              "sources_failed": sum(1 for r in results if not r.complete)}
    return ScanResult(status=status, counts=counts, notes=notes, results=results)


@dataclass
class ReportResult:
    rechecked: bool
    notes: list = field(default_factory=list)
    text: str = ""


def run_report(task_id: str, *, rows) -> ReportResult:
    """報告閘：下架列一律進人工覆核（下架≠售出，C5）。"""
    calibers.load(task_id)
    delisted = [r for r in rows if r.get("listed") is False]
    notes = [f"下架複核：{len(delisted)} 件需人工覆核（下架≠售出，不得自動判定）"]
    return ReportResult(rechecked=bool(delisted), notes=notes)