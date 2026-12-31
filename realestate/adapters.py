"""五源正式 parser／分頁（SPEC §0-B2：經 EgressdPort，唯一出口 egressd）。

正典出處：出售 591＝Task3 house_scan_1103（bff v1，type=2 中古屋、
off += max(len(lst),1) 依原始窗口推進）；出租 591＝tsmc5/rent_scan_v3
（bff v3 items）；信義出租＝sinyi/sinyi_scan rent_sitemap＋rent_detail；
信義出售＝同檔 SCRAPE_JS＋parse（JS 殼需瀏覽器，PV venv）；
法拍＝toestate.tw 轉正源（舊管線正典；司法院 aomp JSON 線 12-19 實測 DNS 已死）；
實價＝plvr DownloadSeason zip（Ed 11-04 池正典），pk 用官方「編號」。

誠實邊界：任何 cap（限頁／限件）耗盡而源還有更多 → 拋 Capped（帶 .source），
由 scan 標 partial／full_round=False——嚴禁把「抽樣」寫成「完整列舉」。
"""
from __future__ import annotations

import csv
import io
import re
import time
import unicodedata
import zipfile
from urllib.parse import unquote, quote
from xml.etree import ElementTree

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/129.0 Safari/537.36")

# 雙存鐵則（Ed 12-31）：抓取＝raw 原文層＋payload 全欄直通，禁只留選定欄。
# 列表源 target 為 60+ 欄（probe 實測）；全量入 payload 前必剔除「揮發欄」，
# 否則同掛牌每輪爬取 hash 必變 → 池假 revision 連發、下游 diff 全是噪音。
# 剔除推導（三類，逐欄有因）：
#   ① 請求級排序/推薦（同一秒重發就可能不同）：bid_rank, m_recom
#   ② 隨時間遞增計數器（無業務事件也變）：browsenum, customer_view_count_total
#   ③ 刷新/行銷旗標（仲介買曝光產生，非物件實質變化）：refreshtime,
#      is_refresh, refresh_package_tag, operation_tag
# 其餘欄位（含 is_down_price/is_hurry_price 等——它們反映仲介真實調價）全留。
# 契約 t03-591-row-v2：手機端 conv_row 逐字一致，勿單邊改。
VOLATILE_591 = frozenset({"bid_rank", "m_recom", "browsenum",
                          "customer_view_count_total", "refreshtime",
                          "is_refresh", "refresh_package_tag",
                          "operation_tag"})


def clean_raw(t: dict) -> dict:
    """源 target 全欄直通（減揮發欄）——payload 的 raw 欄正典。"""
    return {k: v for k, v in t.items() if k not in VOLATILE_591}
# 12-27 加固：591 WAF 自 12-26 午后起對最小頭回 403（本機最後成功 12-26 09:48；
# 同 IP Chrome 通行、python 最小頭死）。改為完整 XHR 頭組——瀏覽器對
# bff-house 發 JSON XHR 時就是這組（sec-ch-ua／Sec-Fetch-*／Origin 齊全）。
# Origin 為每腿覆寫值（sale／rent 站別），此處預設 www 站僅防漏帶。
H591 = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    "Origin": "https://www.591.com.tw",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
    "sec-ch-ua": '"Chromium";v="129", "Not(A:Brand";v="24", '
                 '"Google Chrome";v="129"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Linux"',
}
PROP_FORM = {"公寓": "apartment", "華廈": "mansion", "电梯大楼": "building",
             "電梯大樓": "building", "透天": "townhouse", "土地": "land",
             "車位": "parking", "倉庫": "storage", "店鋪": "shop"}
PAUSE = 0.35          # 591 舊鏈正典節奏（桶級 10/分另有閘，這裡是雙保險）


class Capped(Exception):
    """cap 命中且源還有更多 → 本輪非完整列舉（帶 .source 供 scan 隔離判別）。"""

    def __init__(self, source: str, why: str):
        self.source = source
        self.code = "capped"
        super().__init__(f"{why}（本輪為抽樣，非完整列舉）")


class SourceDegraded(Exception):
    """頁面上得去但內容不可解析（0 卡／殼不水合）＝失敗不是缺席（帶 .source）。"""

    def __init__(self, source: str, why: str):
        self.source = source
        self.code = "degraded"
        super().__init__(f"{source}: {why}")


PAGE_WINDOW = 30  # 591 BFF 每頁窗口（正典 rent firstRow=30*(page-1)；跳过空頁同窗口推進）


class DegradeCollector:
    """單點異常＝記帳（URL＋原因）續跑；只有「連續」異常才判源級停止。

    Ed 12-22 令：單點異常不等裁決——記下異常網址直接往下繼續掃。
    連續閘（max_consecutive）是 fail-closed 兜底：整站改版／被封頁會是
    「連續」壞，此時停源維持 R2「失敗≠缺席」語意，單點壞不許打死整條腿。
    degrade=None（未注入）＝維持舊 fail-closed 行為（舊測試∕呼叫端不變）。
    """

    def __init__(self, tag: str, max_consecutive: int, sink=None):
        self.tag = tag
        self.max = max_consecutive
        self.sink = sink if sink is not None else []
        self.entries: list[dict] = []
        self._streak = 0

    def record(self, url: str, reason: str) -> int:
        entry = {"tag": self.tag, "url": url, "reason": reason}
        self.entries.append(entry)
        self.sink.append(entry)
        self._streak += 1
        return self._streak

    def ok(self) -> None:
        self._streak = 0

    def blown(self, streak: int) -> SourceDegraded:
        return SourceDegraded(
            self.tag.split("/", 1)[-1],
            f"連續 {streak} 筆異常（末筆 {self.entries[-1]['reason']}；"
            f"本輪共 {len(self.entries)} 筆異常已記帳）")


def _bff_page(response, field: str) -> tuple[list, int, dict]:
    """A successful HTTP status alone cannot prove a complete 591 snapshot.

    回傳 (rows, total, payload)——payload 為整頁原始 JSON（raw 原文層用）。
    """
    try:
        payload = response.json()
    except (TypeError, ValueError) as exc:
        raise SourceDegraded("591", f"invalid {field} JSON: {exc}") from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or field not in data or "total" not in data:
        raise SourceDegraded("591", f"missing {field}/total in BFF response")
    rows = data[field]
    raw_total = data["total"]
    if type(raw_total) is int:
        total = raw_total
    elif isinstance(raw_total, str) and raw_total.isdecimal():
        total = int(raw_total)
    else:
        raise SourceDegraded("591", "invalid BFF total")
    if (not isinstance(rows, list) or total < 0 or
            (total == 0 and rows) or
            not all(isinstance(row, dict) for row in rows)):
        raise SourceDegraded("591", f"invalid {field}/total shape")
    return rows, total, payload


def _num(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = re.search(r"[\d.]+", str(s).replace(",", ""))
    return float(m.group(0)) if m else None


# ---------------------------------------------------------------- 出售 591
def rows_sale_591(port, *, regionid: int, price="0_1500", max_pages=3, city="",
                  category=1,
                  degrade: DegradeCollector | None = None, human=None,
                  raw_sink=None):
    """bff v1 正常售（中古屋 type=2）。完整耗盡才正常結束；cap → Capped。

    price=None ＝全價帶（housedb 正典口徑：全量非篩選池，requirements/01；
    0_1500 僅供 3A 試跑）。degrade 注入時單點壞行／壞頁記帳續跑。
    human（realestate.humanize.HumanDriver）注入時走真人化序列：開場網頁、
    log-normal 停留、穿插看詳情；缺席＝舊態（PAUSE 節拍，測試路徑不變）。
    """
    if human is not None:
        human.warmup(port, "sale")
    off, seen = 0, set()
    for page in range(max_pages):
        params = {"type": 2, "category": category, "regionid": regionid,
                  "firstRow": off, "shType": "list",
                  "sort": 1}
        if price:
            params["price"] = price
        purl = "https://bff-house.591.com.tw/v1/web/sale/list"
        r = port.get(purl, params=params,
                     headers={**H591, "Referer": "https://sale.591.com.tw/",
                              "Origin": "https://sale.591.com.tw",
                              **(human.profile.hdr_over() if human else {})})
        if human is not None:
            human.depart()
        lst, total, payload = _bff_page(r, "house_list")
        page_ids = [t.get("houseid") for t in lst if t.get("houseid")]
        if not lst:
            if total == 0:
                return                         # Explicit, validated empty set.
            shown = f"{purl}?firstRow={off}&regionid={regionid}"
            if degrade is None:
                raise SourceDegraded("591", f"empty sale page before total={total}")
            n = degrade.record(shown, f"空頁 off={off}（total={total}）")
            if n >= degrade.max:
                raise degrade.blown(n)
            off += PAGE_WINDOW                 # 跳頁續掃（窗口固定）
            if human is not None:
                human.page_gap("sale")
            else:
                time.sleep(PAUSE)
            continue
        if degrade is not None:
            degrade.ok()                       # 頁面可解析＝連續計數歸零
        if raw_sink is not None:               # raw 原文層（雙存鐵則 12-31）
            raw_sink(purl, params, payload)
        for t in lst:
            if t.get("type") != "2":
                continue                       # 只留中古屋（正典規則）
            hid = t.get("houseid")
            if hid is None or hid == "":
                if degrade is None:
                    raise SourceDegraded("591", "sale row missing houseid")
                n = degrade.record(
                    f"{purl}?firstRow={off}&regionid={regionid}",
                    f"列缺 houseid（title={t.get('title')!r}）")
                if n >= degrade.max:
                    raise degrade.blown(n)
                continue
            if hid in seen:
                continue
            seen.add(hid)
            yield {"pk": str(hid), "tx_kind": "sale",
                   "photo": str(t.get("photo_url") or "").split("!")[0],
                   "prop_form": PROP_FORM.get(t.get("build_purpose", ""), "house"),
                   "title": t.get("title"), "price": _num(t.get("price")),
                   "unit_price": _num(t.get("unitprice")),
                   "town": f"{t.get('region_name', '')}{t.get('section_name', '')}",
                   "street": t.get("street_name"), "address": t.get("address"),
                   "ping": _num(t.get("area")), "floor": t.get("floor"),
                   "houseage": _num(t.get("houseage")),
                   "community_name": t.get("community_name"),
                   "posttime": t.get("posttime"),
                   "url": f"https://sale.591.com.tw/home/house/detail/2/{hid}.html",
                   "city": city,
                   "raw": clean_raw(t)}
        off += max(len(lst), 1)                # 依原始回傳窗口推進（含置頂廣告）
        if off >= total:
            return
        if human is not None:
            human.page_gap("sale")
            human.maybe_look_detail(port, "sale", page_ids)
        else:
            time.sleep(PAUSE)
    raise Capped("591", f"出售頁數上限 {max_pages}")


# ---------------------------------------------------------------- 出租 591
def rows_rent_591(port, *, regionid: int, max_pages=3,
                  degrade: DegradeCollector | None = None, human=None,
                  raw_sink=None):
    """bff v3 出租（items）。正典 rent_scan_v3 參數組。degrade 注入同售線。
    human 注入走真人化序列（見 rows_sale_591 說明）。"""
    if human is not None:
        human.warmup(port, "rent")
    seen = set()
    for page in range(1, max_pages + 1):
        purl = "https://bff-house.591.com.tw/v3/web/rent/list"
        params = {"timestamp": int(time.time() * 1000),
                  "regionid": regionid, "group": 0,
                  "firstRow": PAGE_WINDOW * (page - 1), "page": page,
                  "shType": "list", "sort": 1}
        r = port.get(purl, params=params,
                     headers={**H591, "Referer": "https://rent.591.com.tw/",
                              "Origin": "https://rent.591.com.tw",
                              **(human.profile.hdr_over() if human else {})})
        if human is not None:
            human.depart()
        items, total, payload = _bff_page(r, "items")
        page_ids = [t.get("id") for t in items if t.get("id")]
        if not items:
            if total == 0:
                return
            shown = f"{purl}?page={page}&regionid={regionid}"
            if degrade is None:
                raise SourceDegraded("591", f"empty rent page before total={total}")
            n = degrade.record(shown, f"空頁 page={page}（total={total}）")
            if n >= degrade.max:
                raise degrade.blown(n)
            continue                           # 跳頁續掃（page 制自然推進）
        if degrade is not None:
            degrade.ok()
        if raw_sink is not None:               # raw 原文層（雙存鐵則 12-31）
            raw_sink(purl, params, payload)
        for t in items:
            hid = t.get("id")
            if hid is None or hid == "":
                if degrade is None:
                    raise SourceDegraded("591", "rent row missing id")
                n = degrade.record(
                    f"{purl}?page={page}&regionid={regionid}",
                    f"列缺 id（title={t.get('title')!r}）")
                if n >= degrade.max:
                    raise degrade.blown(n)
                continue
            if hid in seen:
                continue
            seen.add(hid)
            price = _num(t.get("price"))
            if t.get("price_unit") == "萬/月" and price is not None:
                price *= 10000
            yield {"pk": str(hid), "tx_kind": "rent",
                   "photo": str(t.get("cover") or t.get("default_big_cover")
                                or "").split("!")[0],
                   "title": t.get("title"), "price": price,
                   "price_unit": t.get("price_unit"), "address": t.get("address"),
                   "town": t.get("region_name", ""), "floor": t.get("floor"),
                   "houseage": _num(t.get("houseage")),
                   "community_name": t.get("community_name"),
                   "url": f"https://rent.591.com.tw/detail/{t.get('type', 1)}-{hid}",
                   "raw": clean_raw(t)}
        if PAGE_WINDOW * page >= total:
            return
        if human is not None:
            human.page_gap("rent")
            human.maybe_look_detail(port, "rent", page_ids)
        else:
            time.sleep(PAUSE)
    raise Capped("591", f"出租頁數上限 {max_pages}")


# ---------------------------------------------------------------- 法拍 toestate
def rows_court_toestate(port, *, city="台北市", max_pages=1,
                        degrade: DegradeCollector | None = None):
    """toestate 清單（房屋 pill 預設）。pk＝官方 key（法院|年|字|號|標別|拍賣日）。

    degrade 注入：單頁結構異常（無表格／無連結且非「查無資料」）記帳跳頁續掃；
    連續閘命中才停源（整站改版兜底）。
    """
    for page in range(1, max_pages + 1):
        url = f"https://toestate.tw/foreclosures?city={quote(city)}" + \
              (f"&page={page}" if page > 1 else "")
        r = port.get(url, headers={"User-Agent": UA})
        table = re.search(r"<tbody\b[^>]*>(.*?)</tbody\s*>", r.text, re.S | re.I)
        if table is None:
            if degrade is None:
                raise SourceDegraded("court", f"page {page} missing foreclosure table")
            n = degrade.record(url, f"page {page} missing foreclosure table")
            if n >= degrade.max:
                raise degrade.blown(n)
            continue
        got = 0
        for block in re.findall(r"<tr\b[^>]*>(.*?)</tr\s*>", table.group(1), re.S | re.I):
            m = re.search(r"/foreclosures/lot\?key=([^\"']+)", block)
            if not m:
                continue
            key = unquote(m.group(1))
            txt = re.sub(r"<[^>]+>", "|", block)
            txt = unicodedata.normalize("NFKC", re.sub(r"\|+", "|", txt))
            addr = re.search(r"\|([^|]*(?:市|縣)[^|]*(?:路|街|道|區)[^|]*?)\|", txt)
            date = re.search(r"(\d{4}-\d{2}-\d{2})", txt)
            court = re.search(r"\|\s*([ㄱ-龥]{2,8}地院)\s*\|", txt)
            rnd = re.search(r"(第\d拍|拍定|流標|應買)", txt)
            price = re.search(r"\|\s*(\d[\d,]*)\s*\|\s*萬", txt) \
                or re.search(r"(\d[\d,]{2,})\s*\|\s*萬", txt)
            ping = re.search(r"\|\s*([\d.]+)\s*\|[^|]*\|\s*([\d.]+)\s*\|", txt)
            parts = key.split("|")
            yield {"pk": key, "aid": key, "tx_kind": "auction",
                   "prop_form": "house",
                   "court": court.group(1) if court else "",
                   "case_no": "-".join(parts[1:4]) + (f"-標別{parts[4]}" if parts[4] else ""),
                   "sale_date": date.group(1) if date else "",
                   "address": (addr.group(1).strip() if addr else ""),
                   "round": rnd.group(1) if rnd else "",
                   "min_price_wan": _num(price.group(1)) if price else None,
                   "ping": _num(ping.group(1)) if ping else None,
                   "city": city,
                   "url": f"https://toestate.tw/foreclosures/lot?key={m.group(1)}"}
            got += 1
        if not got:
            # 空頁（有表格∕無標的連結∕非「查無資料」）＝翻到盡頭。
            # 實測（1222d∕1500）：北市房屋類翻到最後之後回空頁，連續空頁
            # 不是故障；整站改版的真正兜底＝上面 missing foreclosure table
            # fail-closed（表格本體消失才會炸），故這裡正常收頁。
            return
        if degrade is not None:
            degrade.ok()
        time.sleep(PAUSE)
    raise Capped("court", f"法拍頁數上限 {max_pages}")


# ---------------------------------------------------------------- 實價 plvr
def rows_lvr_zip(port, *, season="115S3", city_prefix="a", file="a_lvr_land_a.csv",
                 limit=None, degrade: DegradeCollector | None = None,
                 tx_kind="sale"):
    """國土署實價登錄 season zip（Ed 11-04 正典源）。pk＝官方「編號」。

    tx_kind：租賃登錄檔（*_land_c.csv）傳 "rent"，預設售＝舊語意不變。
    """
    if tx_kind not in ("sale", "rent"):
        raise ValueError(f"tx_kind 須 sale/rent，收到 {tx_kind!r}")
    url = ("https://plvr.land.moi.gov.tw/DownloadSeason"
           f"?season={season}&type=zip&fileName=lvr_landcsv.zip")
    r = port.get(url, headers={"User-Agent": UA}, timeout_s=180.0)
    try:
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            raw = z.read(file).decode("utf-8-sig")
    except (zipfile.BadZipFile, KeyError, UnicodeError) as exc:
        raise SourceDegraded("lvr", f"invalid season archive: {exc}") from exc
    reader = csv.DictReader(io.StringIO(raw))
    required = {"編號", "鄉鎮市區", "交易標的"}
    if not reader.fieldnames or not required.issubset(reader.fieldnames):
        raise SourceDegraded("lvr", f"missing season CSV columns: {sorted(required)}")
    n = 0
    for row in reader:
        no = (row.get("編號") or "").strip()
        if no == "serial number":
            # plvr CSV 雙表頭（中文＋英文列）——英文表頭列不是資料。
            continue
        if not no:
            if any(str(value or "").strip() for value in row.values()):
                if degrade is None:
                    raise SourceDegraded("lvr", "nonempty CSV row missing 編號")
                n_bad = degrade.record(
                    f"zip:{file}",
                    f"列缺編號（鄉鎮={row.get('鄉鎮市區', '?')} 標的={row.get('交易標的', '?')}）")
                if n_bad >= degrade.max:
                    raise degrade.blown(n_bad)
                continue
            continue
        yield {"pk": f"{season}:{city_prefix}:{no}", "tx_kind": tx_kind,
               "dataset": "actual_price",
               "district": row.get("鄉鎮市區"), "object": row.get("交易標的"),
               "address": row.get("土地位置建物門牌"),
               "area_sqm": _num(row.get("建物移轉總面積平方公尺")),
               "land_sqm": _num(row.get("土地移轉總面積平方公尺")),
               "total_price": _num(row.get("總價元")),
               "unit_price_sqm": _num(row.get("單價元平方公尺")),
               "build_form": row.get("建物型態"), "finish_date": row.get("建築完成年月"),
               "season": season}
        n += 1
        if limit and n >= limit:
            raise Capped("lvr", f"限 {limit} 筆（season {season} 全量更多）")


# ---------------------------------------------------------------- 信義出租（免瀏覽器）
RENT_DETAIL = None  # 延後綁定，見函式內正典 regex


def rows_sinyi_rent(port, *, limit=8, degrade: DegradeCollector | None = None,
                    city=None):
    """rent.xml sitemap（全站正源）→ 詳情 SSR。cap=limit 詳情（本輪抽樣）。

    city 傳六都字串＝只收該都（詳情照抓、非該都略計，sitemap 無城市欄位）；
    None＝全館舊語意。

    degrade 注入：單筆詳情抓取失敗／缺標題 → 記帳跳過續跑（Ed 12-22 令）；
    連續 limit 閘命中才停源。
    """
    r = port.get("https://www.sinyi.com.tw/rent.xml", headers={"User-Agent": UA})
    try:
        root = ElementTree.fromstring(r.text)
    except ElementTree.ParseError as exc:
        raise SourceDegraded("sinyi", f"rent sitemap is not XML: {exc}") from exc
    if root.tag.rsplit("}", 1)[-1] != "urlset":
        raise SourceDegraded("sinyi", "rent sitemap is not a urlset")
    locs = [(el.text or "") for el in root.iter()
            if el.tag.rsplit("}", 1)[-1] == "loc"]
    codes = list(dict.fromkeys(
        code for loc in locs
        for code in re.findall(r"rent/houseno/([A-Z0-9]+)", loc)))
    if not codes:
        raise SourceDegraded("sinyi", "rent sitemap has no detail links")
    n = 0
    for index, code in enumerate(codes):
        durl = f"https://www.sinyi.com.tw/rent/houseno/{code}"
        try:
            d = port.get(durl, headers={"User-Agent": UA}, timeout_s=25.0).text
        except Exception as exc:                  # noqa: BLE001
            if degrade is None:                   # 未注入＝舊語意：缺一筆即不完整
                raise SourceDegraded("sinyi", f"rent detail {code} failed: {exc}") from exc
            n_bad = degrade.record(durl, f"rent detail {code} fetch failed: {exc}")
            if n_bad >= degrade.max:
                raise degrade.blown(n_bad)
            continue
        m = re.search(r"<title>([^<]*)</title>", d)
        title = (m.group(1) if m else "").strip()
        mc = re.match(r"(台北市|新北市|桃園市|台中市|台南市|高雄市)"
                      r"([一-龥]{1,4}[區市鄉鎮])", title)
        if not mc:
            if degrade is None:
                raise SourceDegraded("sinyi", f"rent detail {code} lacks expected title")
            n_bad = degrade.record(durl, f"rent detail {code} lacks expected title")
            if n_bad >= degrade.max:
                raise degrade.blown(n_bad)
            continue
        mp = re.search(r"租金([\d,，]+)", title) or re.search(r"([\d,]{2,})\s*元/月", d)
        mp2 = re.search(r"坪數[：:]\s*([\d.]+)\s*坪", d)
        if city and mc.group(1) != city:
            continue                           # 城市過濾：不計入 limit
        yield {"pk": code, "tx_kind": "rent", "source": "sinyi",
               "city": mc.group(1), "town": mc.group(2), "title": title[:70],
               "price": _num((mp or mp).group(1)) if mp else None,
               "ping": _num(mp2.group(1)) if mp2 else None,
               "url": f"https://www.sinyi.com.tw/rent/houseno/{code}"}
        n += 1
        if degrade is not None:
            degrade.ok()                          # 成功一笔＝连续计数归零
        if n >= limit:
            if index < len(codes) - 1:
                raise Capped("sinyi", f"租屋詳情限 {limit} 筆（sitemap 全量更多）")
            return
        time.sleep(PAUSE)


# ---------------------------------------------------------------- 信義出售（瀏覽器）
CARD_TYPE = r"(透天|華廈|公寓|別墅|别墅|店鋪|店面|產品增建|大樓|土地|車位|廠房|辦公室)"
SCRAPE_JS = """(() => {
  const sel='a[href*="/buy/house/"]';
  const cards=[...document.querySelectorAll(sel)].filter(a=>a.closest('[class*="list-item"]'));
  const seen=new Set(); const out=[];
  for(const a of cards){const m=a.getAttribute('href').match(/house\\/([A-Z0-9]+)/);
    if(!m)continue; const code=m[1]; if(seen.has(code))continue; seen.add(code);
    out.push([code, a.textContent.replace(/\\s+/g,'|').slice(0,420)]);}
  return JSON.stringify(out);
})()"""


def _sinyi_card_row(code, txt):
    """卡片文字 → 列（正典 sinyi_scan.parse 子集：地址∕型態∕建坪∕價）。

    卡片以「|」分段（台北市|中山區|民權東路二段|…號|公寓2|…），故逐段判定，
    不用一口氣的全地址 regex（段間隔管線符）。
    """
    a = unicodedata.normalize("NFKC", txt)
    toks = [t.strip() for t in a.split("|") if t.strip()]
    city = next((t for t in toks if re.fullmatch(r"[\u4e00-\u9fa5]{2}(?:市|縣)", t)), None)
    if city is None:
        city = next((c for c in ("台北市", "新北市", "桃園市", "台中市",
                                 "台南市", "高雄市") if c in a), None)
    town = next((t for t in toks if re.fullmatch(r"[\u4e00-\u9fa5]{1,4}(?:區|鄉|鎮)", t)), None)
    street = next((t for t in toks if re.search(r"(?:路|街|道|段).{0,12}號", t)), None)
    typ = re.search(CARD_TYPE + r"\d", a) or re.search(CARD_TYPE, a)
    typ = typ.group(1) if typ else ""
    age = (re.search(r"([0-9]{1,2}\.[0-9])年", a) or [None, None])[1]
    area = (re.search(r"建坪\|?([0-9.]+)", a) or [None, None])[1]
    prices = [int(x.replace(",", "")) for x in re.findall(r"([0-9,]{2,9})萬", a)]
    return {"pk": code, "tx_kind": "sale", "source": "sinyi",
            "prop_form": PROP_FORM.get(typ, "house"),
            "city": city, "town": town or "", "street": street or "",
            "ping": _num(area), "houseage": _num(age),
            "price": (min(prices) * 10000) if prices else None,
            "url": f"https://www.sinyi.com.tw/buy/house/{code}"}


def rows_sinyi_sale(port, *, city_slug="Taipei-city", zip3="103", max_pages=1):
    """buy/list JS 殼 → L0 受管瀏覽器渲染（政策紀律 1：禁止裸 launch 直連）。

    URL slug 正典 12-20 修：站方列表改採 `Taipei-city` 格式（Q1 trace 實測
    舊 slug `taipei` 主文件 404→0 卡；新 slug 渲染 18 卡，docs Q1 覆核）。

    zip3=None ＝整城列表（12-29 台南腿：站方導航直出 `/buy/list/Tainan-city`
    全類清單，實測 18 卡/頁、站方最大頁碼 1116；不接 `/{zip3}-zip` 後綴）。

    port 不用——渲染出口走 sidecar 代理（同桶∕同熔斷∕同每日額度），
    非 EgressdPort。受管瀏覽器不可用 → RuntimeError → 源隔離，
    絕不降級回裸 playwright。
    """
    import json as _json
    from .managed_browser import render
    base = (f"https://www.sinyi.com.tw/buy/list/{city_slug}"
            + (f"/{zip3}-zip" if zip3 else ""))
    n_new = 0
    for n in range(1, max_pages + 1):
        out = render(base + ("" if n == 1 else f"/{n}"),
                     js=SCRAPE_JS,
                     wait_js="document.querySelectorAll('a[href*=\"/" "buy/house/\"]').length > 0",
                     settle_s=1.5, user_agent=UA)
        rows = _json.loads(out) if isinstance(out, str) else (out or [])
        if not rows and n == 1:
            # 第一頁 0 卡＝失敗不是缺席（選擇器失效／headless 被站擋，12-20 實測：
            # 信義 list 已轉 Next.js SPA，骨架不水合→0 卡），必須如實報錯。
            raise SourceDegraded("sinyi", "第一頁渲染 0 卡：選擇器失效或受管瀏覽器被站側抵製")
        for code, txt in rows:
            yield _sinyi_card_row(code, txt)
            n_new += 1
        if not rows:
            break
    raise Capped("sinyi", f"出售清單頁上限 {max_pages}（zip {zip3}）")


# ---------------------------------------------------------------- 591 詳情頁探測
def probe_591_detail(port, hid: str) -> dict:
    """掛牌詳情頁探測（舊鏈 watch_1114d 解析紀律收編，12-21 P7）。

    回 {state: ONSALE|SOLD|GONE|NOPRICE, price(萬|None)}。
    591 改版（12-21 實證）：已下架物件詳情頁直接回 HTTP 404（舊為「物件不存在」
    頁），在政策下 404＝掛牌不在册＝GONE；其餘 HTTP∕抓取失敗由 port raise
    FetchError——探測層不偽造成功（誠實原則）；「假下架」紀律（單班不宣告）
    屬狀態機，在 L2 watch 引擎（confirm_streak），不在解析層。
    """
    url = f"https://sale.591.com.tw/home/house/detail/2/{hid}.html"
    try:
        r = port.get(url, headers={"User-Agent": UA})
    except Exception as e:                      # duck-typing：port 異常帶 .code
        if getattr(e, "code", None) == "http_404":
            return {"state": "GONE", "price": None}
        raise
    h = r.text
    if "物件不存在" in h:
        return {"state": "GONE", "price": None}
    m = re.search(r'"price"\s*:\s*(\d{6,})', h)
    price = int(m.group(1)) // 10000 if m else None
    i = h.find("itemProp")
    blob = re.sub(r"<[^>]+>", " ", h[i:i + 4000]) if i > 0 else ""
    sold = ("已售出" in h) or ("成交" in blob)
    state = "SOLD" if sold and not price else ("ONSALE" if price else "NOPRICE")
    return {"state": state, "price": price}
