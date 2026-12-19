"""外部獨立覆核 R2（head 4534089，2026-12-19）的 6 支期望，逐字收編、未改寫。
對應 B1/B2×2/B3/M1/X3；原檔 MANIFEST 在專家交付 ZIP。"""
"""Independent regression expectations for PR #1 at 4534089.

These tests are intentionally outside the repository. They use pinned real
Datacore and Scheduler APIs. At the reviewed head, all six tests should fail
at their target assertions; green results mean Hermes addressed the gaps.

Run from the PR source directory with PYTHONPATH pointing to this PR, the L1
pin 52f3989 and the L2/L3 pin 0134ed2. No network or real transport is used.
"""

from datacore import Datacore
from opscore.scheduler import Scheduler

from realestate.pipeline import run_task
from realestate.scan import pool_name, run_scan
from realestate.source_quality import QualityLedger, QualityThresholds, ScanObservation


class Clock:
    def now(self):
        return 200


class Egress:
    def __init__(self, data):
        self.data = data

    def fetch(self, source):
        return self.data[source]


class Delivery:
    def send(self, key, text):
        pass


def register(dc, task, *sources, gone_rounds=3):
    for source in sources:
        dc.pool_register(pool_name(task, source),
                         source_url=f"fixture://{source}",
                         freshness_max_days=30, gone_rounds=gone_rounds)


def test_invalid_row_must_not_authorize_absence(tmp_path):
    """A complete HTTP response with a bad row is not a validated snapshot."""
    dc = Datacore(tmp_path / "dc")
    register(dc, "t03", "591", "sinyi", gone_rounds=1)
    run_scan("t03", egress=Egress({"591": [{"pk": "A", "price": 100}],
                                    "sinyi": []}), pool=dc, clock=Clock(),
             scan_round_id="round-good")
    result = run_scan("t03", egress=Egress({"591": [{"price": 100}],
                                            "sinyi": []}), pool=dc, clock=Clock(),
                      scan_round_id="round-bad-schema")
    state = dc.query(pool_name("t03", "591"),
                     "SELECT missing_rounds, gone_at FROM records WHERE key='591:A'")[0]
    # Current head: result.status == 'done', complete True, gone_at non-null.
    assert result.status == "partial"
    assert not result.results[0].complete
    assert state["missing_rounds"] == 0 and state["gone_at"] is None


def test_l1_round_uses_injected_observation_time(tmp_path):
    """An L1 absence event must use the same epoch seconds as its scan clock."""
    dc = Datacore(tmp_path / "dc")
    register(dc, "t03", "591", "sinyi", gone_rounds=1)
    run_scan("t03", egress=Egress({"591": [{"pk": "A"}], "sinyi": []}),
             pool=dc, clock=Clock(), scan_round_id="initial")
    run_scan("t03", egress=Egress({"591": [], "sinyi": []}),
             pool=dc, clock=Clock(), scan_round_id="gone")
    state = dc.query(pool_name("t03", "591"),
                     "SELECT gone_at FROM records WHERE key='591:A'")[0]
    # Current head: Datacore defaults to host wall clock, instead of 200.
    assert state["gone_at"] == Clock().now()


def test_digest_runs_with_real_l1(tmp_path):
    """A digest's count must come from a Datacore query, not FakePool.rows."""
    dc = Datacore(tmp_path / "dc")
    register(dc, "thdb_digest", "591", "sinyi")
    result = run_task("thdb_digest", egress=Egress({"591": [], "sinyi": []}),
                      pool=dc, delivery=Delivery(), clock=Clock(),
                      scan_round_id="digest-r1")
    # Current head: error, AttributeError on Datacore.rows.
    assert result.status == "done"
    assert result.counts["total"] == 0


def test_backfill_runs_with_real_l1(tmp_path):
    """Backfill must share the L1 ingest port used by scan/crawl."""
    dc = Datacore(tmp_path / "dc")
    register(dc, "thdb_backfill", "seed")

    class OnePage:
        calls = 0

        def fetch(self, source):
            self.calls += 1
            return [{"pk": "S1"}] if self.calls == 1 else []

    result = run_task("thdb_backfill", egress=OnePage(), pool=dc,
                      delivery=Delivery(), clock=Clock(),
                      cursor_dir=tmp_path / "cursor")
    # Current head: error, AttributeError on Datacore.upsert.
    assert result.status == "done"
    assert result.cursor == 1


def test_missing_caliber_releases_real_slot():
    """Even a preflight exception after admission must end the L2 Slot."""
    scheduler = Scheduler()
    try:
        run_task("missing_caliber", scheduler=scheduler, egress=Egress({}),
                 pool=object(), delivery=Delivery(), clock=Clock())
    except KeyError:
        pass
    # Current head: the exception occurs before the try block and leaks Slot.
    assert scheduler.is_idle()


def test_quality_freshness_is_scoped():
    """An east scan cannot make the stale west coverage scope FRESH."""
    ledger = QualityLedger()
    for scope, stamp in (("west", 100), ("east", 200)):
        ledger.add(ScanObservation(source="591", dataset="homes", scan_id=scope,
                                   adapter_version="v1", observed_at_s=stamp,
                                   expected_pages=1, fetched_pages=1,
                                   coverage_final=True, rows_seen=1,
                                   valid_rows=1, stable_id_rows=1,
                                   scope_id=scope))
    # Current head: TypeError because summarize has no scope_id parameter.
    west = ledger.summarize("591", "homes", scope_id="west", since_s=0,
                            as_of_s=200,
                            thresholds=QualityThresholds(max_staleness_s=20))
    assert west.freshness == "STALE"
