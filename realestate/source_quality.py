"""源品質∕覆蓋觀測台帳（X3 採納：外部專家 Hermes-L4-Extensions-Reference-2026-12-19，Ed 12-19 准）。
Read-only source coverage and quality projections. 整合擴充：scope_id（整合時補的缺口）。

Observations describe scan attempts; this module never writes source rows,
changes source completeness, or synthesizes a `gone`/removal event.
Time is integer Unix seconds, matching the pinned Datacore `now` contract.
"""

from __future__ import annotations

from dataclasses import dataclass


def _nonnegative(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class ScanObservation:
    source: str
    dataset: str
    scan_id: str
    adapter_version: str
    observed_at_s: int
    expected_pages: int | None
    fetched_pages: int
    coverage_final: bool
    fetch_error: str | None = None
    parse_errors: int = 0
    rows_seen: int = 0
    valid_rows: int = 0
    stable_id_rows: int = 0
    coordinate_rows: int = 0
    unknown_status_rows: int = 0
    crosswalk_candidates: int = 0
    crosswalk_abstentions: int = 0
    scope_id: str | None = None

    def __post_init__(self) -> None:
        if any(not s for s in (self.source, self.dataset, self.scan_id, self.adapter_version)):
            raise ValueError("source, dataset, scan_id and adapter_version are required")
        for name in ("observed_at_s", "fetched_pages", "parse_errors", "rows_seen", "valid_rows",
                     "stable_id_rows", "coordinate_rows", "unknown_status_rows",
                     "crosswalk_candidates", "crosswalk_abstentions"):
            _nonnegative(name, getattr(self, name))
        if self.expected_pages is not None:
            _nonnegative("expected_pages", self.expected_pages)
            if self.fetched_pages > self.expected_pages:
                raise ValueError("fetched_pages exceeds expected_pages")
        if not isinstance(self.coverage_final, bool):
            raise ValueError("coverage_final must be boolean")
        if self.valid_rows > self.rows_seen or max(self.stable_id_rows, self.coordinate_rows,
                                                   self.unknown_status_rows) > self.valid_rows:
            raise ValueError("row counters are inconsistent")
        if self.crosswalk_abstentions > self.crosswalk_candidates:
            raise ValueError("crosswalk counters are inconsistent")

    @property
    def complete(self) -> bool:
        return (self.coverage_final and self.expected_pages is not None
                and self.fetched_pages == self.expected_pages
                and self.fetch_error is None and self.parse_errors == 0
                and self.valid_rows == self.rows_seen)


@dataclass(frozen=True, slots=True)
class QualityThresholds:
    min_complete_rate: float = 0.95
    min_stable_id_rate: float = 0.95
    max_unknown_status_rate: float = 0.05
    max_staleness_s: int = 86_400

    def __post_init__(self) -> None:
        for name in ("min_complete_rate", "min_stable_id_rate", "max_unknown_status_rate"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                raise ValueError(f"{name} must be in [0, 1]")
        _nonnegative("max_staleness_s", self.max_staleness_s)


@dataclass(frozen=True, slots=True)
class QualitySummary:
    source: str
    dataset: str
    attempted: int
    completed: int
    complete_rate: float | None
    stable_id_rate: float | None
    coordinate_rate: float | None
    unknown_status_rate: float | None
    crosswalk_abstention_rate: float | None
    last_complete_at_s: int | None
    freshness: str  # FRESH, STALE or UNKNOWN
    alert_codes: tuple[str, ...]


class QualityLedger:
    """In-memory projection. A caller may persist immutable observations.

    Duplicate scan identities are rejected so a replay cannot inflate rates.
    The ledger never changes SourceScanResult.complete or L1's gone state.
    """

    def __init__(self) -> None:
        self._events: dict[tuple[str, str, str], ScanObservation] = {}

    def add(self, observation: ScanObservation) -> None:
        key = (observation.source, observation.dataset, observation.scan_id)
        if key in self._events:
            raise ValueError("duplicate source/dataset/scan_id")
        self._events[key] = observation

    def summarize(self, source: str, dataset: str, *, scope_id: str | None = None,
                  since_s: int, as_of_s: int,
                  thresholds: QualityThresholds = QualityThresholds()) -> QualitySummary:
        _nonnegative("since_s", since_s)
        _nonnegative("as_of_s", as_of_s)
        if since_s > as_of_s:
            raise ValueError("since_s after as_of_s")

        def _match(e) -> bool:
            if e.source != source or e.dataset != dataset:
                return False
            # 覆核 R2 X3：scope 是身分的一部分——指定 scope 時只看該 scope，
            # 東區掃描不得把西區過期覆蓋洗成 FRESH。
            if scope_id is not None and e.scope_id != scope_id:
                return False
            return True

        events = [e for e in self._events.values()
                  if _match(e) and since_s <= e.observed_at_s <= as_of_s]
        completed = sum(e.complete for e in events)
        # Row quality is measured over observed valid rows, including partial
        # scans; it cannot make a scan complete or authorize a full round.
        valid = sum(e.valid_rows for e in events)
        candidates = sum(e.crosswalk_candidates for e in events)
        def ratio(a: int, b: int) -> float | None:
            return a / b if b else None
        complete_rate = ratio(completed, len(events))
        stable_rate = ratio(sum(e.stable_id_rows for e in events), valid)
        coordinate_rate = ratio(sum(e.coordinate_rows for e in events), valid)
        unknown_rate = ratio(sum(e.unknown_status_rows for e in events), valid)
        abstention_rate = ratio(sum(e.crosswalk_abstentions for e in events), candidates)
        # Rates use the requested reporting window. Freshness uses the most
        # recent complete observation in all history up to as_of_s; otherwise
        # a previously known but now stale source would appear UNKNOWN.
        last = max((e.observed_at_s for e in self._events.values()
                    if _match(e) and e.complete and e.observed_at_s <= as_of_s
                    and (scope_id is not None or e.scope_id is not None)),
                   default=None)
        freshness = "UNKNOWN" if last is None else (
            "FRESH" if as_of_s - last <= thresholds.max_staleness_s else "STALE")
        # 口徑（12-19 覆核 P1∕X3）：scope 是身分的一部分——無 scope 的觀測
        # 不能斷言「該 scope 的新鮮度」；未指定 scope 的匯總若窗口內有
        # 無 scope 觀測 → UNKNOWN（指定 scope 的查詢不受其他 scope 污染）。
        if scope_id is None and any(e.scope_id is None for e in events):
            freshness = "UNKNOWN"
        alerts = []
        if complete_rate is not None and complete_rate < thresholds.min_complete_rate:
            alerts.append("incomplete_coverage")
        if stable_rate is not None and stable_rate < thresholds.min_stable_id_rate:
            alerts.append("unstable_ids")
        if unknown_rate is not None and unknown_rate > thresholds.max_unknown_status_rate:
            alerts.append("status_vocabulary_drift")
        if freshness != "FRESH":
            alerts.append("source_" + freshness.lower())
        return QualitySummary(source, dataset, len(events), completed, complete_rate,
                              stable_rate, coordinate_rate, unknown_rate, abstention_rate,
                              last, freshness, tuple(alerts))
