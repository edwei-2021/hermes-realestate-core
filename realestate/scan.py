"""掃描∕投递邊界（SPEC-ARCH §1；C7/C2）。

- 抓取失敗源 ≠ 缺席：失敗源 0 筆嚴禁寫成 diff removal（R2）。
- complete 語意屬整個源∕dataset∕scan 範圍（含分頁∕驗證）；v1 每源單次
  fetch，多頁源由 adapter 的 fetch_pages 延伸。
- 提交列只含實質欄位；同資料重跑零新 revision（冪等，C2）。
- absence∕full_round 屬 L1 輪政策（test_absence_scope_real_l1 於 pin 驗證），
  本模組 v1 不做下架判定——観測面由 realestate.source_quality 記錄。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import calibers, norm


@dataclass
class SourceScanResult:
    source: str
    complete: bool
    rows: int = 0
    failure: str | None = None


@dataclass
class ScanResult:
    status: str                      # done | partial | error | yielded
    counts: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    results: list = field(default_factory=list)   # list[SourceScanResult]


def _is_fetch_error(exc: Exception) -> bool:
    return type(exc).__name__ == "FetchError" or hasattr(exc, "source")


def run_scan(task_id: str, *, egress, pool, clock) -> ScanResult:
    cal = calibers.load(task_id)
    sources = cal.get("sources") or []
    pkf = cal.get("pk_field") or {}
    results, notes = [], []
    n_rows = 0
    for src in sources:
        try:
            raw_rows = egress.fetch(src)
        except Exception as e:  # FetchError（duck-typed port 例外）
            if not _is_fetch_error(e):
                raise
            results.append(SourceScanResult(source=src, complete=False,
                                            failure=f"FetchError:{getattr(e, 'source', src)}"))
            notes.append(f"source {src} fetch failed → partial（失敗≠缺席，R2）")
            continue
        stored = 0
        for raw in raw_rows:
            pk, row = norm.normalize(raw, pk_field=pkf.get(src, "pk"))
            pool.upsert(pk, row)
            stored += 1
        n_rows += stored
        results.append(SourceScanResult(source=src, complete=True, rows=stored))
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
