"""Real-L1 false-removal cases from the 2026-12-20 expert review.

Relocated verbatim from the package's tests/test_source_shape_review.py:
the CI unit job runs without hermes-datacore by design, so the seeded-real-L1
cases belong in the integration job (pinned L1 via PYTHONPATH=_pins).
"""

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
