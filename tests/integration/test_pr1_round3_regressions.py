"""Regression cases for L4 at 09214cf2 against the pinned real L1 port.

These tests prove two failure boundaries: a blank native ID cannot settle
absence, and a failed/malformed digest read cannot claim a verified zero.
No external network or message transport is involved.
"""

import pytest
from datacore import Datacore
from opscore.scheduler import Scheduler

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
    def __init__(self):
        self.sent = []

    def send(self, key, text):
        self.sent.append((key, text))


def register(dc, task, *sources):
    for source in sources:
        dc.pool_register(pool_name(task, source),
                         source_url=f"fixture://{source}",
                         freshness_max_days=30, gone_rounds=1)


@pytest.mark.parametrize("native_id", ["", "  ", "\t", False])
def test_invalid_native_id_never_settles_absence(tmp_path, native_id):
    dc = Datacore(tmp_path / "dc")
    register(dc, "t03", "591", "sinyi")
    run_scan("t03", egress=Egress({"591": [{"pk": "A"}], "sinyi": []}),
             pool=dc, clock=Clock(), scan_round_id="baseline")

    result = run_scan("t03", egress=Egress({"591": [{"pk": native_id}],
                                            "sinyi": []}),
                      pool=dc, clock=Clock(), scan_round_id="invalid-id")
    state = dc.query(pool_name("t03", "591"),
                     "SELECT missing_rounds, gone_at FROM records WHERE key='591:A'")[0]
    assert result.status == "partial"
    assert not result.results[0].complete and result.results[0].invalid == 1
    assert state["missing_rounds"] == 0 and state["gone_at"] is None


@pytest.mark.parametrize("read_mode", ["exception", "empty_result"])
def test_digest_does_not_mask_l1_read_failure(tmp_path, read_mode):
    dc = Datacore(tmp_path / "dc")
    register(dc, "thdb_digest", "591", "sinyi")

    class ReadPort:
        def ingest(self, *args, **kwargs):
            return dc.ingest(*args, **kwargs)

        def query(self, *args, **kwargs):
            if read_mode == "exception":
                raise RuntimeError("datastore read unavailable")
            return []  # COUNT(*) must return exactly one row, even for zero.

    scheduler, delivery = Scheduler(), Delivery()
    result = run_task("thdb_digest", scheduler=scheduler,
                      egress=Egress({"591": [], "sinyi": []}),
                      pool=ReadPort(), delivery=delivery, clock=Clock(),
                      scan_round_id="read-failure")
    assert result.status == "error" and result.slot_end == "failed"
    assert "total" not in result.counts
    assert len(delivery.sent) == 1 and delivery.sent[0][0] == "system"
    assert scheduler.is_idle()


def test_digest_real_l1_empty_count_is_verified_zero(tmp_path):
    dc = Datacore(tmp_path / "dc")
    register(dc, "thdb_digest", "591", "sinyi")
    result = run_task("thdb_digest", egress=Egress({"591": [], "sinyi": []}),
                      pool=dc, delivery=Delivery(), clock=Clock(),
                      scan_round_id="valid-empty")
    assert result.status == "done" and result.counts["total"] == 0
