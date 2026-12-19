"""外部獨立覆核 R3 紅轉綠證物（head 09214cf2，2026-12-19）逐字收編、未改寫。
對應空 pk 誤除牌與摘要讀失敗報零；修復 patch 由專家交付、原样套用。"""
"""Two independent negative cases for PR #1 at 09214cf2.

Both tests use the pinned real Datacore interface and should be added to the
required integration gate. They are intentionally kept outside the PR tree.
"""

from datacore import Datacore

from realestate.pipeline import run_task
from realestate.scan import pool_name, run_scan


class Clock:
    def now(self):
        return 200


class Egress:
    def __init__(self, pages):
        self.pages = pages

    def fetch(self, source):
        return self.pages[source]


class Delivery:
    def send(self, key, text):
        return None


def _register(dc, task, *sources, gone_rounds=1):
    for source in sources:
        dc.pool_register(pool_name(task, source),
                         source_url=f"fixture://{source}",
                         freshness_max_days=30, gone_rounds=gone_rounds)


def test_empty_native_id_cannot_authorize_absence(tmp_path):
    """An empty native ID represents a schema failure, not a completed scope."""
    dc = Datacore(tmp_path / "dc")
    _register(dc, "t03", "591", "sinyi")
    run_scan("t03", egress=Egress({"591": [{"pk": "A"}], "sinyi": []}),
             pool=dc, clock=Clock(), scan_round_id="baseline")
    result = run_scan("t03", egress=Egress({"591": [{"pk": "", "price": 1}],
                                            "sinyi": []}),
                      pool=dc, clock=Clock(), scan_round_id="empty-id")
    state = dc.query(pool_name("t03", "591"),
                     "SELECT missing_rounds, gone_at FROM records WHERE key='591:A'")[0]
    # At this pin, result is done and real L1 marks A gone; it also stores 591:.
    assert state["missing_rounds"] == 0 and state["gone_at"] is None
    assert result.status == "partial" and not result.results[0].complete


def test_digest_query_failure_cannot_be_reported_as_zero(tmp_path):
    """A failed read is an unknown count; the digest cannot claim total=0."""
    dc = Datacore(tmp_path / "dc")
    _register(dc, "thdb_digest", "591", "sinyi")

    class QueryFailure:
        def ingest(self, *args, **kwargs):
            return dc.ingest(*args, **kwargs)

        def query(self, *args, **kwargs):
            raise RuntimeError("datastore read unavailable")

    result = run_task("thdb_digest", egress=Egress({"591": [], "sinyi": []}),
                      pool=QueryFailure(), delivery=Delivery(), clock=Clock(),
                      scan_round_id="read-failure")
    # At this pin, run_task says done with counts['total'] == 0.
    assert result.counts.get("total") is None
    assert result.status in ("error", "partial")
