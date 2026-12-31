"""adapters parser 離線單元測（fragments 取自 12-19 live 探針實抓形勢；CI 不打真實站）。"""
import io
import json
import zipfile

import pytest

from realestate import adapters
from realestate.adapters import Capped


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


def _collect(gen):
    rows = []
    try:
        for r in gen:
            rows.append(r)
    except Capped:
        pass
    return rows


# ------------------------------------------------------------------ 出售 591
def test_sale_591_filters_ads_and_paginates_by_raw_window():
    page = {"data": {"total": 2, "house_list": [
        {"houseid": 111, "type": "2", "build_purpose": "公寓", "title": "A",
         "price": "850", "unitprice": "30", "region_name": "台北市",
         "section_name": "中山區", "street_name": "中山北路", "address": "x",
         "area": "28.5", "floor": "5/7", "houseage": "30", "posttime": "1天內"},
        {"houseid": 222, "type": "1", "build_purpose": "倉庫", "title": "新案"},
    ]}}
    rows = list(adapters.rows_sale_591(Port([Resp(payload=page)]), regionid=1))
    assert [r["pk"] for r in rows] == ["111"]          # type=2 中古屋正典過濾
    assert rows[0]["prop_form"] == "apartment"
    assert rows[0]["price"] == 850.0 and rows[0]["town"] == "台北市中山區"


def test_sale_591_cap_marks_partial_sample():
    page = {"data": {"total": 999, "house_list": [
        {"houseid": i, "type": "2", "build_purpose": "公寓"} for i in range(33)]}}
    with pytest.raises(Capped) as e:
        list(adapters.rows_sale_591(Port([Resp(payload=page)] * 2),
                                    regionid=1, max_pages=2))
    assert e.value.source == "591"


# ------------------------------------------------------------------ 出租 591
def test_rent_591_items_and_wan_conversion():
    items = [{"id": 22534062, "type": 1, "price": "18,999", "price_unit": "元/月",
              "address": "中山區-新生北路二段28巷", "title": "t"},
             {"id": 7, "type": 2, "price": "1.2", "price_unit": "萬/月",
              "address": "a", "title": "b"}]
    page = {"data": {"total": 30, "items": items}}
    rows = list(adapters.rows_rent_591(Port([Resp(payload=page)]), regionid=1))
    assert rows[0]["pk"] == "22534062" and rows[0]["price"] == 18999.0
    assert rows[1]["price"] == 12000.0                  # 萬/月 → 元
    assert rows[0]["url"] == "https://rent.591.com.tw/detail/1-22534062"


# ------------------------------------------------------------------ 法拍 toestate
TR = ("""<tr><td><div>2026-12-21</div><div>士林地院</div></td>"""
      """<td><a class="font-medium" href="/foreclosures/lot?key="""
      """SLD%7C114%7C%E5%8F%B8%E5%9F%B7%7C108328%7C%7C1151221">"""
      """新北市汐止區翠峰街25號10樓之3</a><div>伯爵山莊一期</div></td>"""
      """<td>25.8|主建物</td><td>18.9</td><td>422</td><td>萬</td>"""
      """<td>16.4 萬/坪</td><td>第4拍</td></tr>""")


def test_court_toestate_row_contract():
    port = Port([Resp(text="<tbody>" + TR + "</tbody>")])
    rows = _collect(adapters.rows_court_toestate(port, city="台北市", max_pages=1))
    assert len(rows) == 1
    r = rows[0]
    assert r["pk"].startswith("SLD|114|司執|108328")     # key 還原＝官方標識
    assert r["aid"] == r["pk"]                           # tauc caliber pk_field
    assert r["sale_date"] == "2026-12-21" and r["court"] == "士林地院"
    assert "翠峰街25號" in r["address"]
    assert r["round"] == "第4拍"


def test_court_cap_when_more_pages_possible():
    port = Port([Resp(text="<tbody>" + TR + "</tbody>")])
    with pytest.raises(Capped) as e:
        list(adapters.rows_court_toestate(port, max_pages=1))
    assert e.value.source == "court"


# ------------------------------------------------------------------ 實價 plvr
def _zip_bytes(rows):
    head = "鄉鎮市區,交易標的,土地位置建物門牌,建物移轉總面積平方公尺,總價元," \
           "單價元平方公尺,建物型態,建築完成年月,編號"
    buf = "\n".join([head] + rows)
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("a_lvr_land_a.csv", "\ufeff" + buf)
    return z.getvalue()


def test_lvr_zip_pk_official_number_and_cap():
    body = ["台北市,房地,中山區中山北路二段22巷6號,52.1,25880000,496737,住宅大樓,00870515,AABBL00001",
            "台北市,房地,中山區中山北路二段22巷6號,60.0,30000000,500000,住宅大樓,00870515,AABBL00002"]
    en = [""] * 31
    en[0] = "The villages and towns urban"
    # 本測試的 CSV 表頭正典列「編號」在第 9 欄（index 8），英文表頭同位
    en[8] = "serial number"
    en_head = ",".join(en)              # plvr 真實雙表頭
    port = Port([Resp(content=_zip_bytes(body))])
    rows = list(adapters.rows_lvr_zip(port, season="115S3"))
    assert [r["pk"] for r in rows] == ["115S3:a:AABBL00001", "115S3:a:AABBL00002"]
    port_en = Port([Resp(content=_zip_bytes([en_head] + body))])
    rows2 = list(adapters.rows_lvr_zip(port_en, season="115S3"))
    assert [r["pk"] for r in rows2] == ["115S3:a:AABBL00001", "115S3:a:AABBL00002"]
    assert rows[0]["total_price"] == 25880000.0
    assert rows[0]["dataset"] == "actual_price"
    port2 = Port([Resp(content=_zip_bytes(body))])
    with pytest.raises(Capped) as e:
        list(adapters.rows_lvr_zip(port2, season="115S3", limit=1))
    assert e.value.source == "lvr"


# ------------------------------------------------------------------ 信義卡片
CARD = ("台北市|中山區|民權東路二段|168巷12弄3號|公寓2|屋齡33.3年|建坪24.5|"
        "450萬|34.9萬/坪")


def test_sinyi_card_row_subset():
    r = adapters._sinyi_card_row("C1234", CARD)
    assert r["pk"] == "C1234" and r["tx_kind"] == "sale"
    assert r["city"] == "台北市" and r["town"] == "中山區"
    assert r["prop_form"] == "apartment"
    assert r["price"] == 4500000 and r["ping"] == 24.5


def test_managed_browser_fail_closed(monkeypatch):
    """政策紀律 1（12-20 補條）：受管瀏覽器不可用＝拋錯源隔離，
    rows_sinyi_sale 絕不降級回裸 playwright 直連。"""
    from realestate import managed_browser as mbmod
    monkeypatch.delenv("HERMES_EGRESSD_REPO", raising=False)
    with pytest.raises(RuntimeError, match="browser_egress_unavailable"):
        mbmod.render("https://www.sinyi.com.tw/buy/list/Taipei-city/103-zip")
    with pytest.raises(RuntimeError, match="browser_egress_unavailable"):
        list(adapters.rows_sinyi_sale(None))


def test_sinyi_sale_canonical_slug(monkeypatch):
    """Q1 正典閘（12-20）：列表 URL 必用站方新 slug `Taipei-city`。
    舊 slug `taipei` 主文件 404→0 卡（真站 trace 實測，docs Q1 覆核）。"""
    from realestate import managed_browser as mbmod
    seen = {}

    def fake_render(url, **kw):
        seen["url"] = url
        return '[["C001", "测试建坪10坪"]]'

    monkeypatch.setattr(mbmod, "render", fake_render)
    with pytest.raises(adapters.Capped):      # max_pages=1 → 頁上限語義
        list(adapters.rows_sinyi_sale(None, zip3="103"))
    assert seen["url"] == ("https://www.sinyi.com.tw/buy/list/"
                           "Taipei-city/103-zip")


# ------------------------------------------------ 雙存鐵則 raw 直通（Ed 12-31）
# 契約 t03-591-row-v2：payload.raw ＝源 target 全欄 − 揮發欄（VOLATILE_591）。
_SALE_T = {"houseid": 5527536, "type": "2", "build_purpose": "公寓",
           "title": "測試透天", "price": "350", "unitprice": "18.42",
           "region_name": "台南市", "section_name": "永康區",
           "street_name": "大興十七街", "address": "x", "area": "18.71",
           "floor": "2/3", "houseage": "26", "posttime": "1天內",
           "car_space_type": "5", "is_discount": "0", "is_map_search": "1",
           "near_transport": "1", "type2": "公寓", "storage": "",
           # 揮發欄三類各一（請求級/計數器/刷新旗標）——必須被剔除：
           "bid_rank": "3", "browsenum": "999", "refreshtime": "1767111888",
           "is_refresh": "1", "refresh_package_tag": "P1",
           "m_recom": "1", "customer_view_count_total": "12",
           "operation_tag": "hot"}


def test_sale_591_raw_passthrough_drops_volatile():
    page = {"data": {"total": 1, "house_list": [_SALE_T]}}
    rows = list(adapters.rows_sale_591(Port([Resp(payload=page)]), regionid=1))
    raw = rows[0]["raw"]
    assert raw["title"] == "測試透天" and raw["area"] == "18.71"
    assert "storage" in raw                       # 非選定欄也要在（全欄直通）
    for k in adapters.VOLATILE_591:
        assert k not in raw, k
    assert raw["is_discount"] == "0"              # 真實調價旗標保留


def test_sale_591_raw_stable_hash_across_crawls():
    """同 target 兩輪爬取（揮發欄不同）→ raw 必相同＝池不產假 revision。"""
    import hashlib as _h

    def _fp(t):
        page = {"data": {"total": 1, "house_list": [t]}}
        rows = list(adapters.rows_sale_591(Port([Resp(payload=page)]),
                                           regionid=1))
        return _h.sha256(json.dumps(rows[0]["raw"], sort_keys=True,
                                    ensure_ascii=False).encode()).hexdigest()
    t2 = dict(_SALE_T, browsenum="1001", refreshtime="1767222222",
              bid_rank="7")
    assert _fp(_SALE_T) == _fp(t2)


def test_rent_591_raw_passthrough():
    t = {"id": 22534062, "type": 1, "price": "9,000", "price_unit": "元/月",
         "address": "a", "title": "t", "floor": "4/5", "browsenum": "5",
         "refreshtime": "1", "m_recom": "0"}
    page = {"data": {"total": 1, "items": [t]}}
    rows = list(adapters.rows_rent_591(Port([Resp(payload=page)]), regionid=1))
    assert rows[0]["raw"]["floor"] == "4/5"
    assert "browsenum" not in rows[0]["raw"]


def test_raw_sink_receives_full_page_payload():
    got = []
    page = {"data": {"total": 1, "house_list": [_SALE_T]}}
    list(adapters.rows_sale_591(Port([Resp(payload=page)]), regionid=1,
                                raw_sink=lambda u, p, b: got.append((u, p, b))))
    assert len(got) == 1
    url, params, payload = got[0]
    assert url.endswith("/v1/web/sale/list")
    assert params["regionid"] == 1
    assert payload["data"]["house_list"][0]["houseid"] == 5527536  # raw 未經篩選
