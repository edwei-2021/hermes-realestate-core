# 外部專家覆核證物收錄（Hermes-PR1-Independent-Probes-6ff6b517，MANIFEST sha256
# 已核；原檔 8 支探針逐字保留）。本檔只在整合環境跑（PYTHONPATH 帶 pin 三源），
# 缺件＝collection error，不是 skip。
"""Independent regression probes for hermes-realestate-core@6ff6b517.

These encode the published v1.2 behavior. They are expected to FAIL at this
pin. They do not edit a repository or contact an external source. Set
PYTHONPATH to pinned L4, L1 and L2/L3 source roots; no importorskip is used.
"""

from __future__ import annotations

import pytest

from datacore import Datacore
from opscore.scheduler import Scheduler
from realestate.delivery import Delivery
from realestate.envelope import to_envelope
from realestate.geo import distance_m, near
from realestate.pipeline import run_task
from realestate.registry import Registry, RegistryError
from realestate.scan import run_scan
from realestate.source_quality import QualityLedger, ScanObservation


class Egress:
    def __init__(self, sources):
        self.sources, self.calls = sources, []

    def fetch(self, name):
        self.calls.append(name)
        value = self.sources[name]
        if isinstance(value, Exception):
            raise value
        return value() if callable(value) else value


class FetchError(Exception):
    pass


class Pool:
    def __init__(self):
        self.rows = {}

    def upsert(self, key, row):
        self.rows[key] = row


class Clock:
    def now(self):
        return 100


class DeliveryPort:
    def __init__(self):
        self.sent = []

    def send(self, *args):
        self.sent.append(args)


def test_real_scheduler_slot_is_used_and_released():
    """A real L2 Scheduler grants Slot, never the fake string 'proceed'."""
    scheduler = Scheduler(max_wait_s=0)
    egress = Egress({"591": [], "sinyi": []})
    result = run_task("t03", scheduler=scheduler, egress=egress,
                      pool=Pool(), delivery=DeliveryPort(), clock=Clock())
    assert result.status == "done"
    assert egress.calls == ["591", "sinyi"]
    assert scheduler.is_idle(), "every acquired Slot must end on every path"


def test_optional_coordinates_can_be_ingested_into_real_l1(tmp_path):
    """The L1 envelope omits absent optional lat/lng; it cannot contain None."""
    dc = Datacore(tmp_path / "db")
    dc.pool_register("src_591", source_url="fixture://591", freshness_max_days=1)
    row = to_envelope({"id": "591:1", "price_total": 100}, fetched_at_s=100)
    result = dc.ingest("src_591", [row], trace_id="probe", now=100)
    assert result["inserted"] == 1


def test_distinct_sources_with_same_native_id_do_not_overwrite():
    """Source identity must survive the L4 scan, before any crosswalk link."""
    egress = Egress({"591": [{"pk": "X", "price": 100}],
                     "sinyi": [{"pk": "X", "price": 90}]})
    pool = Pool()
    result = run_scan("t03", egress=egress, pool=pool, clock=Clock())
    assert result.status == "done"
    assert pool.rows["591:X"]["price"] == 100
    assert pool.rows["sinyi:X"]["price"] == 90


def test_error_on_later_page_is_partial_not_an_uncaught_exception():
    """The fetch port cannot declare a source complete from page one alone."""
    def pages():
        yield {"pk": "A", "price": 100}
        raise FetchError("second page unavailable")
    egress = Egress({"591": pages, "sinyi": []})
    result = run_scan("t03", egress=egress, pool=Pool(), clock=Clock())
    assert result.status == "partial"
    assert result.results[0].source == "591" and not result.results[0].complete
    assert result.results[0].failure


def test_pipeline_can_use_its_own_advertised_delivery_adapter():
    """A partial result must not escape with a send() arity error."""
    adapter = Delivery({"system": "home", "tasks": {"t03": "team"}})
    egress = Egress({"591": FetchError("429"), "sinyi": []})
    result = run_task("t03", egress=egress, pool=Pool(),
                      delivery=adapter, clock=Clock())
    assert result.status == "partial"


def test_bbox_does_not_drop_a_point_across_the_pole():
    """The documented bbox prefilter must equal an exact distance scan."""
    center = (89.0, 0.0)
    point = {"lat": 89.9, "lon": 150.0}
    radius_m = 200_000
    assert distance_m(center, (point["lat"], point["lon"])) < radius_m
    assert near([point], center, radius_m) == [point]


def test_registry_rejects_valid_suffix_but_missing_script():
    """A live-looking .py suffix does not make a dead entrypoint runnable."""
    registry = Registry({"ghost": {"script": "scripts/missing.py",
                                    "cron": "0 1 * * *", "deliver": "telegram:team"}})
    with pytest.raises(RegistryError) as err:
        registry.validate()
    assert err.value.code == "dead_script"


def test_quality_without_scope_cannot_claim_scope_freshness():
    """The v1.2 source test plan says a missing scope is UNKNOWN."""
    observation = ScanObservation(source="a", dataset="sale", scan_id="r1",
                                  adapter_version="v1", observed_at_s=100,
                                  expected_pages=1, fetched_pages=1,
                                  coverage_final=True, scope_id=None)
    ledger = QualityLedger()
    ledger.add(observation)
    summary = ledger.summarize("a", "sale", since_s=0, as_of_s=100)
    assert summary.freshness == "UNKNOWN"
