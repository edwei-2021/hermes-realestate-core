"""跨源連結建議（X1 採納：外部專家 Hermes-L4-Extensions-Reference-2026-12-19，Ed 12-19 准）。
Conservative cross-source link suggestions, never automatic row merges.

This is a versioned, deterministic scoring baseline, NOT a calibrated
probability model. A reviewer or later validated process must decide links.
Price and status are recorded as conflicts but never used to discard source
records or infer disappearance. The source-qualified L1 key stays immutable.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from math import isfinite
from unicodedata import normalize

from .geo import distance_m, validate_point

MODEL_VERSION = "rules-v1"


def _norm_text(value: str | None) -> str:
    return "" if value is None else "".join(normalize("NFKC", value).replace("臺", "台").lower().split())


@dataclass(frozen=True, slots=True)
class SourceRecord:
    source_key: str
    source: str
    city: str | None = None
    district: str | None = None
    address: str | None = None
    property_type: str | None = None
    area_ping: float | None = None
    lat: float | None = None
    lon: float | None = None
    price_total: int | None = None
    status_norm: str | None = None

    def __post_init__(self) -> None:
        for name in ("source_key", "source"):
            if not isinstance(getattr(self, name), str):
                raise ValueError(f"{name} must be text")
        for name in ("city", "district", "address", "property_type", "status_norm"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{name} must be text or None")
        if not self.source or not self.source_key.startswith(self.source + ":") or self.source_key == self.source + ":":
            raise ValueError("source_key must contain the stable ID under its source")
        if (self.lat is None) != (self.lon is None):
            raise ValueError("coordinates must both be present or absent")
        if self.lat is not None:
            validate_point(self.lat, self.lon)
        if self.area_ping is not None:
            if isinstance(self.area_ping, bool) or not isinstance(self.area_ping, (int, float)):
                raise ValueError("area_ping must be numeric")
            if not isfinite(float(self.area_ping)) or self.area_ping <= 0:
                raise ValueError("area_ping must be finite and positive")
        if self.price_total is not None and (isinstance(self.price_total, bool)
                                             or not isinstance(self.price_total, int)
                                             or self.price_total < 0):
            raise ValueError("price_total must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class LinkCandidate:
    left_key: str
    right_key: str
    score: float
    evidence: tuple[str, ...]
    ambiguous: bool
    model_version: str = MODEL_VERSION


@dataclass(frozen=True, slots=True)
class ReviewDecision:
    left_key: str
    right_key: str
    accepted: bool
    decided_by: str
    reason: str
    model_version: str


def decide(candidate: LinkCandidate, *, accepted: bool, decided_by: str, reason: str) -> ReviewDecision:
    """Produce a review record for an external persistence adapter to store."""
    if not isinstance(accepted, bool) or not decided_by.strip() or not reason.strip():
        raise ValueError("a human or validated reviewer and a reason are required")
    return ReviewDecision(candidate.left_key, candidate.right_key, accepted,
                          decided_by, reason, candidate.model_version)


def _candidate(a: SourceRecord, b: SourceRecord, max_distance_m: float) -> tuple[float, tuple[str, ...]]:
    if a.source == b.source:
        return 0.0, ()
    for field in ("city", "district", "property_type"):
        left, right = _norm_text(getattr(a, field)), _norm_text(getattr(b, field))
        if left and right and left != right:
            return 0.0, ()
    evidence = []
    score = 0.0
    if _norm_text(a.address) and _norm_text(a.address) == _norm_text(b.address):
        score += 0.60
        evidence.append("same_address")
    if a.lat is not None and b.lat is not None:
        meters = distance_m((a.lat, a.lon), (b.lat, b.lon))
        if meters <= max_distance_m:
            score += 0.25
            evidence.append("near_coordinates")
    if a.area_ping is not None and b.area_ping is not None:
        relative = abs(a.area_ping - b.area_ping) / max(a.area_ping, b.area_ping)
        if relative <= 0.05:
            score += 0.15
            evidence.append("area_within_5pct")
    if a.price_total is not None and b.price_total is not None and a.price_total != b.price_total:
        evidence.append("price_conflict")
    if a.status_norm and b.status_norm and a.status_norm != b.status_norm:
        evidence.append("status_conflict")
    return round(score, 6), tuple(evidence)


def suggest_links(records: list[SourceRecord], *, min_score: float = 0.70,
                  ambiguity_margin: float = 0.10, max_distance_m: float = 50.0) -> list[LinkCandidate]:
    """Return review candidates; scores have no calibrated probability claim.

    An edge is ambiguous if either endpoint has a second edge within margin
    of its best score. We never choose one silently or change a source row.
    """
    if len({r.source_key for r in records}) != len(records):
        raise ValueError("duplicate source_key")
    if not 0 <= min_score <= 1 or not 0 <= ambiguity_margin <= 1 or not 0 <= max_distance_m <= 20_000_000:
        raise ValueError("invalid scoring bounds")
    raw = []
    for a, b in combinations(sorted(records, key=lambda r: r.source_key), 2):
        score, evidence = _candidate(a, b, max_distance_m)
        if score >= min_score:
            raw.append((a.source_key, b.source_key, score, evidence))
    by_key: dict[str, list[float]] = {}
    for left, right, score, _ in raw:
        by_key.setdefault(left, []).append(score)
        by_key.setdefault(right, []).append(score)
    ambiguous_keys = {key for key, scores in by_key.items()
                      if len(scores) > 1 and sorted(scores, reverse=True)[0] - sorted(scores, reverse=True)[1] <= ambiguity_margin}
    return sorted((LinkCandidate(left, right, score, evidence,
                                 left in ambiguous_keys or right in ambiguous_keys)
                   for left, right, score, evidence in raw),
                  key=lambda c: (-c.score, c.left_key, c.right_key))
