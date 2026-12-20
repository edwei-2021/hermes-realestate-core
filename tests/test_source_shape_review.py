"""Offline source-shape evidence at L4 pin 2f940dd, with pinned real L1."""

import io
import zipfile

import pytest
from datacore import Datacore

from realestate import adapters
from realestate.scan import pool_name, run_scan


class Response:
    def __init__(self, *, text="", payload=None, content=b""):
        self.text, self.payload, self.content = text, payload, content

    def json(self):
        return self.payload


class Port:
    def __init__(self, replies):
        self.replies = list(replies)

    def get(self, *args, **kwargs):
        value = self.replies.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


class Clock:
    def now(self):
        return 200


class Egress:
    def __init__(self, port):
        self.port = port

    def fetch(self, source):
        if source == "591":
            return []
        return adapters.rows_sinyi_rent(self.port, limit=8)


SITEMAP = ("<?xml version='1.0'?><urlset xmlns='http://www.sitemaps.org/"
           "schemas/sitemap/0.9'><url><loc>https://www.sinyi.com.tw/"
           "rent/houseno/A1</loc></url></urlset>")


@pytest.mark.parametrize("replies", [
    [Response(text=SITEMAP), RuntimeError("detail connection failed")],
    [Response(text="<html><title>soft 200</title></html>")],
])
def test_sinyi_rent_failure_does_not_mark_existing_listing_gone(tmp_path, replies):
    dc = Datacore(tmp_path / "dc")
    for source in ("591", "sinyi"):
        dc.pool_register(pool_name("trent", source),
                         source_url=f"fixture://{source}",
                         freshness_max_days=30, gone_rounds=1)

    class Baseline:
        def fetch(self, source):
            return [{"pk": "A1"}] if source == "sinyi" else []

    run_scan("trent", egress=Baseline(), pool=dc, clock=Clock(),
             scan_round_id="baseline")
    result = run_scan("trent", egress=Egress(Port(replies)), pool=dc,
                      clock=Clock(), scan_round_id="bad-details")
    state = dc.query(pool_name("trent", "sinyi"),
                     "SELECT missing_rounds, gone_at FROM records WHERE key='sinyi:A1'")[0]
    assert result.status == "partial" and not result.results[1].complete
    assert state == {"missing_rounds": 0, "gone_at": None}


def test_591_confirmed_empty_is_complete():
    port = Port([Response(payload={"data": {"total": 0, "house_list": []}})])
    assert list(adapters.rows_sale_591(port, regionid=1, max_pages=1)) == []


def test_591_soft_200_is_degraded():
    port = Port([Response(payload={"page": "shell"})])
    with pytest.raises(adapters.SourceDegraded):
        list(adapters.rows_sale_591(port, regionid=1, max_pages=1))


@pytest.mark.parametrize("page", [
    {"data": {"total": 1, "house_list": [{"type": "2"}]}},
    {"data": {"total": 1, "house_list": ["bad row"]}},
    {"data": {"total": 0.5, "house_list": []}},
])
def test_591_malformed_sale_row_or_total_is_degraded(page):
    with pytest.raises(adapters.SourceDegraded):
        list(adapters.rows_sale_591(Port([Response(payload=page)]),
                                    regionid=1, max_pages=1))


def test_591_rent_missing_id_is_degraded():
    page = {"data": {"total": 1, "items": [{"title": "missing id"}]}}
    with pytest.raises(adapters.SourceDegraded):
        list(adapters.rows_rent_591(Port([Response(payload=page)]),
                                    regionid=1, max_pages=1))


def test_court_soft_200_is_degraded():
    port = Port([Response(text="<html><title>SPA shell</title></html>")])
    with pytest.raises(adapters.SourceDegraded):
        list(adapters.rows_court_toestate(port, max_pages=1))


def test_lvr_zip_with_wrong_csv_schema_is_degraded():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr("a_lvr_land_a.csv", "foo,bar\na,b\n")
    port = Port([Response(content=stream.getvalue())])
    with pytest.raises(adapters.SourceDegraded):
        list(adapters.rows_lvr_zip(port, season="115S3"))


def test_sinyi_empty_sitemap_requires_explicit_source_decision():
    port = Port([Response(text="<urlset></urlset>")])
    with pytest.raises(adapters.SourceDegraded):
        list(adapters.rows_sinyi_rent(port))
