"""單點異常容錯測（Ed 12-22 令：異常記帳 URL 續跑，連續異常才停源）。"""
import io
import zipfile

import pytest

from realestate import adapters
from realestate.adapters import (Capped, DegradeCollector, SourceDegraded)


class Resp:
    def __init__(self, *, text="", content=b"", payload=None):
        self.text, self.content, self._payload = text, content, payload

    def json(self):
        return self._payload


class Port:
    def __init__(self, seq):
        self.seq = list(seq)
        self.calls = []

    def get(self, url, **kw):
        self.calls.append(url)
        return self.seq.pop(0)


class FailPort(Port):
    """指定 URL 子字串拋例外（模擬詳情抓取失敗）。"""

    def __init__(self, seq, fail_sub):
        super().__init__(seq)
        self.fail_sub = fail_sub

    def get(self, url, **kw):
        if self.fail_sub in url:
            raise RuntimeError("boom")
        return super().get(url, **kw)


def _collect(gen):
    rows = []
    try:
        for r in gen:
            rows.append(r)
    except (Capped, SourceDegraded):
        pass
    return rows


def _sale_payload(rows, total):
    return Resp(payload={"data": {"house_list": rows, "total": total}})


# ------------------------------------------------------------------ 591 售
def test_sale_single_bad_row_skipped_not_fatal():
    rows = [{"type": "2", "houseid": i, "title": f"t{i}"} for i in range(29)]
    rows.append({"type": "2", "title": "bad-row"})          # 缺 houseid
    sink = []
    dl = DegradeCollector("t03/591", 20, sink)
    got = _collect(adapters.rows_sale_591(
        Port([_sale_payload(rows, 29)]), regionid=1, price=None,
        max_pages=3, degrade=dl))
    assert len(got) == 29
    assert len(sink) == 1 and "houseid" in sink[0]["reason"]
    assert "firstRow=0" in sink[0]["url"]                   # 異常位置可回溯


def test_sale_without_collector_keeps_fail_closed():
    rows = [{"type": "2", "title": "bad-row"}]
    with pytest.raises(SourceDegraded):
        list(adapters.rows_sale_591(Port([_sale_payload(rows, 10)]),
                                    regionid=1, price=None, max_pages=3))


def test_sale_consecutive_bad_blows_source():
    rows = [{"type": "2", "title": f"b{i}"} for i in range(20)]   # 全缺 houseid
    dl = DegradeCollector("t03/591", 20, [])
    with pytest.raises(SourceDegraded) as ei:
        list(adapters.rows_sale_591(Port([_sale_payload(rows, 999)]),
                                    regionid=1, price=None, max_pages=3,
                                    degrade=dl))
    assert "連續 20" in str(ei.value)


def test_sale_empty_page_skips_and_resumes():
    good = [{"type": "2", "houseid": i} for i in range(5)]
    port = Port([_sale_payload([], 999), _sale_payload(good, 999)])
    dl = DegradeCollector("t03/591", 3, sink := [])
    rows = []
    try:                                    # 第2頁後 off=60 < total → Capped 收
        for r in adapters.rows_sale_591(port, regionid=1, price=None,
                                        max_pages=2, degrade=dl):
            rows.append(r)
    except Capped:
        pass
    assert len(rows) == 5 and len(sink) == 1 and "空頁" in sink[0]["reason"]


# ------------------------------------------------------------------ 法拍 court
LOT = ("<tbody><tr><td><a href='/foreclosures/lot?key=%s'>x</a>"
       "|台北市某某路|台北地院|第一拍|1,234|萬|</td></tr></tbody>")
KEY = "tw114|114|拜|123|1|2026-01-01"


def test_court_bad_page_skipped_and_scan_continues():
    seq = [Resp(text=LOT % KEY.replace("|", "%7C")),
           Resp(text="<html>wrecked</html>"),          # 無表格 → 跳頁
           Resp(text=LOT % KEY.replace("|", "%7C"))]
    dl = DegradeCollector("tauc/court", 3, sink := [])
    got = _collect(adapters.rows_court_toestate(Port(seq), max_pages=3,
                                                degrade=dl))
    assert len(got) == 2 and len(sink) == 1            # 壞頁跳過，第3頁續到
    assert "page 2" in sink[0]["reason"]


def test_court_no_lot_link_page_ends_pagination_not_skipped():
    """空頁語意換軌（1222d 實測）：翻到空＝盡頭，直接收，不再往後燒頁。"""
    seq = [Resp(text="<tbody><tr><td>nothing</td></tr></tbody>"),
           RuntimeError("不該再往後翻頁")]
    dl = DegradeCollector("tauc/court", 3, sink := [])
    got = _collect(adapters.rows_court_toestate(Port(seq), max_pages=2,
                                                degrade=dl))
    assert got == [] and sink == []                     # 盡頭＝正常結束非異常


def test_court_consecutive_blows_source():
    seq = [Resp(text="<html>x</html>") for _ in range(3)]
    dl = DegradeCollector("tauc/court", 3, [])
    with pytest.raises(SourceDegraded):
        list(adapters.rows_court_toestate(Port(seq), max_pages=3, degrade=dl))


def test_court_no_results_still_ends_clean():
    seq = [Resp(text="<tbody><tr><td>查無資料</td></tr></tbody>")]
    dl = DegradeCollector("tauc/court", 3, sink := [])
    got = list(adapters.rows_court_toestate(Port(seq), max_pages=5,
                                            degrade=dl))
    assert got == [] and sink == []                    # 合法空集≠異常


# ------------------------------------------------------------------ 信義租
SITEMAP = ("<urlset><url><loc>https://www.sinyi.com.tw/rent/houseno/C1</loc>"
           "</url><url><loc>https://www.sinyi.com.tw/rent/houseno/C2</loc>"
           "</url><url><loc>https://www.sinyi.com.tw/rent/houseno/C3</loc>"
           "</url></urlset>")


def test_sinyi_rent_bad_titles_skipped_next_continues():
    seq = [Resp(text=SITEMAP),
           Resp(text="<html>無標題</html>"),
           Resp(text="<html>也無</html>"),
           Resp(text="<title>台北市中山區民權東路 租金2萬</title>")]
    dl = DegradeCollector("trent/sinyi-rent", 10, sink := [])
    got = _collect(adapters.rows_sinyi_rent(Port(seq), limit=10, degrade=dl))
    assert [r["pk"] for r in got] == ["C3"]
    assert len(sink) == 2 and sink[0]["url"].endswith("/C1")


def test_sinyi_rent_fetch_fail_skipped():
    seq = [Resp(text=SITEMAP), Resp(text="<title>台北市中山區x</title>"),
           Resp(text="<title>台北市大同區y</title>"),
           Resp(text="<title>台北市中正區z</title>")]
    port = FailPort(seq, "/C2")
    dl = DegradeCollector("trent/sinyi-rent", 10, sink := [])
    got = _collect(adapters.rows_sinyi_rent(port, limit=10, degrade=dl))
    assert [r["pk"] for r in got] == ["C1", "C3"] and len(sink) == 1


def test_sinyi_rent_consecutive_blows_source():
    big = "<urlset>" + "".join(
        f"<url><loc>https://www.sinyi.com.tw/rent/houseno/C{i}</loc></url>"
        for i in range(12)) + "</urlset>"
    seq = [Resp(text=big)] + [Resp(text="<html>x</html>")] * 12
    dl = DegradeCollector("trent/sinyi-rent", 10, [])
    with pytest.raises(SourceDegraded):
        list(adapters.rows_sinyi_rent(Port(seq), limit=50, degrade=dl))


# ------------------------------------------------------------------ 實價 lvr
def _lvr_zip(csv_text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a_lvr_land_a.csv", csv_text)
    return Resp(content=buf.getvalue())


CSV = ("編號,鄉鎮市區,交易標的\n"
       "1,a,建物\n"
       ",a,建物缺編號\n"
       "2,b,建物\n")


def test_lvr_bad_row_skipped():
    dl = DegradeCollector("tlvr/lvr", 20, sink := [])
    got = _collect(adapters.rows_lvr_zip(Port([_lvr_zip(CSV)]), degrade=dl))
    assert [r["pk"].split(":")[-1] for r in got] == ["1", "2"]
    assert len(sink) == 1 and "缺編號" in sink[0]["reason"]
