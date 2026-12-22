"""Offline source-shape evidence at L4 pin 2f940dd (expert review 2026-12-20).

CI unit job runs WITHOUT L1 installed, so only datacore-free cases live here.
The two real-L1 false-removal cases are relocated verbatim to
tests/integration/test_source_shape_real_l1_review.py (integration job pins
real hermes-datacore at L1_PIN).
"""

import io
import zipfile

import pytest

from realestate import adapters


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


def test_court_empty_page_ends_pagination_cleanly():
    """空頁＝翻到盡頭（1222d 實測：北市房屋翻完之後回空頁，非故障）。"""
    port = Port([Response(text="<tbody><tr><td>&nbsp;</td></tr></tbody>"),
                 Response(text="<tbody><tr><td>&nbsp;</td></tr></tbody>")])
    assert list(adapters.rows_court_toestate(port, max_pages=9)) == []
    assert len(port.replies) == 1  # 第 1 頁空即收，不燒後續頁
