"""外部獨立覆核 R4 紅轉綠證物（head 7df1e03，2026-12-19）逐字收編、未改寫。
對應壞列阻斷其他來源、adapter 錯誤被二次抓取掩蓋；修復 patch 由專家交付、原样套用。"""
"""Independent core boundary probes for L4 pin 7df1e03.

The original commit fails these expectations; a safe fix should preserve
source isolation and one-attempt backfill error reporting with real L1.
"""

import pytest
from datacore import Datacore

from realestate.pipeline import run_task
from realestate.scan import pool_name, run_scan


class Clock:
    def now(self):
        return 200


class Egress:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def fetch(self, source):
        self.calls.append(source)
        return self.rows[source]


class Delivery:
    def __init__(self):
        self.sent = []

    def send(self, key, text):
        self.sent.append((key, text))


def register(dc, task, *sources):
    for src in sources:
        dc.pool_register(pool_name(task, src), source_url=f"fixture://{src}",
                         freshness_max_days=30, gone_rounds=1)


@pytest.mark.parametrize("bad_row", [
    None,
    {"pk": "B", "lat": 91, "lng": 121},
    {"pk": "B", "odd": {1}},  # L1 rejects a non-JSON payload atomically.
])
def test_bad_row_is_partial_without_blocking_other_source(tmp_path, bad_row):
    dc = Datacore(tmp_path / "dc")
    register(dc, "t03", "591", "sinyi")
    run_scan("t03", egress=Egress({"591": [{"pk": "A"}], "sinyi": []}),
             pool=dc, clock=Clock(), scan_round_id="baseline")
    egress = Egress({"591": [bad_row], "sinyi": [{"pk": "S"}]})
    result = run_scan("t03", egress=egress, pool=dc, clock=Clock(),
                      scan_round_id="bad-row")
    a = dc.query(pool_name("t03", "591"),
                 "SELECT missing_rounds, gone_at FROM records WHERE key='591:A'")[0]
    s = dc.query(pool_name("t03", "sinyi"),
                 "SELECT key FROM records WHERE key='sinyi:S'")
    assert result.status == "partial"
    assert not result.results[0].complete and result.results[0].invalid == 1
    assert result.results[1].complete and egress.calls == ["591", "sinyi"]
    assert a["missing_rounds"] == 0 and a["gone_at"] is None
    assert s == [{"key": "sinyi:S"}]


@pytest.mark.parametrize("error_type", [TypeError, ValueError])
def test_backfill_adapter_error_is_not_retried_or_hidden(tmp_path, error_type):
    dc = Datacore(tmp_path / "dc")
    register(dc, "thdb_backfill", "seed")

    class BrokenPage:
        calls = 0

        def fetch(self, source, cursor=0):
            self.calls += 1
            if self.calls == 1:
                raise error_type("parse failed after one fetch attempt")
            return []

    egress, delivery = BrokenPage(), Delivery()
    result = run_task("thdb_backfill", egress=egress, pool=dc,
                      delivery=delivery, clock=Clock(), cursor_dir=tmp_path / "cursor")
    assert result.status == "error" and result.cursor == 0
    assert egress.calls == 1 and len(delivery.sent) == 1
