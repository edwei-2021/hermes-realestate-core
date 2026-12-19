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

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/129.0 Safari/537.36")
H591 = {"User-Agent": UA, "Accept": "application/json"}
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


def _num(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = re.search(r"[\d.]+", str(s).replace(",", ""))
    return float(m.group(0)) if m else None


# ---------------------------------------------------------------- 出售 591
def rows_sale_591(port, *, regionid: int, price="0_1500", max_pages=3, city=""):
    """bff v1 正常售（中古屋 type=2）。完整耗盡才正常結束；cap → Capped。"""
    off, seen = 0, set()
    for page in range(max_pages):
        r = port.get("https://bff-house.591.com.tw/v1/web/sale/list",
                     params={"type": 2, "category": 1, "regionid": regionid,
                             "price": price, "firstRow": off, "shType": "list",
                             "sort": 1},
                     headers={**H591, "Referer": "https://sale.591.com.tw/"})
        d = r.json().get("data") or {}
        lst = d.get("house_list") or []
        total = int(d.get("total") or 0)
        if not lst:
            break
        for t in lst:
            if t.get("type") != "2":
                continue                       # 只留中古屋（正典規則）
            hid = t.get("houseid")
            if not hid or hid in seen:
                continue
            seen.add(hid)
            yield {"pk": str(hid), "tx_kind": "sale",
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
                   "city": city}
        off += max(len(lst), 1)                # 依原始回傳窗口推進（含置頂廣告）
        if off >= total:
            return
        time.sleep(PAUSE)
    raise Capped("591", f"出售頁數上限 {max_pages}")


# ---------------------------------------------------------------- 出租 591
def rows_rent_591(port, *, regionid: int, max_pages=3):
    """bff v3 出租（items）。正典 rent_scan_v3 參數組。"""
    seen = set()
    for page in range(1, max_pages + 1):
        r = port.get("https://bff-house.591.com.tw/v3/web/rent/list",
                     params={"timestamp": int(time.time() * 1000),
                             "regionid": regionid, "group": 0,
                             "firstRow": 30 * (page - 1), "page": page,
                             "shType": "list", "sort": 1},
                     headers={**H591, "Referer": "https://rent.591.com.tw/"})
        d = r.json().get("data") or {}
        items = d.get("items") or []
        total = int(d.get("total") or 0)
        if not items:
            break
        for t in items:
            hid = t.get("id")
            if not hid or hid in seen:
                continue
            seen.add(hid)
            price = _num(t.get("price"))
            if t.get("price_unit") == "萬/月" and price is not None:
                price *= 10000
            yield {"pk": str(hid), "tx_kind": "rent",
                   "title": t.get("title"), "price": price,
                   "price_unit": t.get("price_unit"), "address": t.get("address"),
                   "town": t.get("region_name", ""), "floor": t.get("floor"),
                   "houseage": _num(t.get("houseage")),
                   "community_name": t.get("community_name"),
                   "url": f"https://rent.591.com.tw/detail/{t.get('type', 1)}-{hid}"}
        if 30 * page >= total:
            return
        time.sleep(PAUSE)
    raise Capped("591", f"出租頁數上限 {max_pages}")


# ---------------------------------------------------------------- 法拍 toestate
def rows_court_toestate(port, *, city="台北市", max_pages=1):
    """toestate 清單（房屋 pill 預設）。pk＝官方 key（法院|年|字|號|標別|拍賣日）。"""
    for page in range(1, max_pages + 1):
        url = f"https://toestate.tw/foreclosures?city={quote(city)}" + \
              (f"&page={page}" if page > 1 else "")
        r = port.get(url, headers={"User-Agent": UA})
        got = 0
        for block in re.findall(r"<tr>(.*?)</tr>", r.text, re.S):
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
            break
        time.sleep(PAUSE)
    raise Capped("court", f"法拍頁數上限 {max_pages}")


# ---------------------------------------------------------------- 實價 plvr
def rows_lvr_zip(port, *, season="115S3", city_prefix="a", file="a_lvr_land_a.csv",
                 limit=None):
    """國土署實價登錄 season zip（Ed 11-04 正典源）。pk＝官方「編號」。"""
    url = ("https://plvr.land.moi.gov.tw/DownloadSeason"
           f"?season={season}&type=zip&fileName=lvr_landcsv.zip")
    r = port.get(url, headers={"User-Agent": UA}, timeout_s=180.0)
    z = zipfile.ZipFile(io.BytesIO(r.content))
    raw = z.read(file).decode("utf-8-sig", "replace")
    n = 0
    for row in csv.DictReader(io.StringIO(raw)):
        no = (row.get("編號") or "").strip()
        if not no or no == "serial number":
            # plvr CSV 雙表頭（中文＋英文列）——英文表頭列不是資料。
            continue
        yield {"pk": f"{season}:{city_prefix}:{no}", "tx_kind": "sale",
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


def rows_sinyi_rent(port, *, limit=8):
    """rent.xml sitemap（全站正源）→ 詳情 SSR。cap=limit 詳情（本輪抽樣）。"""
    r = port.get("https://www.sinyi.com.tw/rent.xml", headers={"User-Agent": UA})
    codes = list(dict.fromkeys(re.findall(r"rent/houseno/([A-Z0-9]+)", r.text)))
    n = 0
    for code in codes:
        try:
            d = port.get(f"https://www.sinyi.com.tw/rent/houseno/{code}",
                         headers={"User-Agent": UA}, timeout_s=25.0).text
        except Exception:                      # noqa: BLE001 —— 單筆詳情失敗跳過
            continue
        m = re.search(r"<title>([^<]*)</title>", d)
        title = (m.group(1) if m else "").strip()
        mc = re.match(r"(台北市|新北市|桃園市|台中市|台南市|高雄市)"
                      r"([一-龥]{1,4}[區市鄉鎮])", title)
        if not mc:
            continue
        mp = re.search(r"租金([\d,，]+)", title) or re.search(r"([\d,]{2,})\s*元/月", d)
        mp2 = re.search(r"坪數[：:]\s*([\d.]+)\s*坪", d)
        yield {"pk": code, "tx_kind": "rent", "source": "sinyi",
               "city": mc.group(1), "town": mc.group(2), "title": title[:70],
               "price": _num((mp or mp).group(1)) if mp else None,
               "ping": _num(mp2.group(1)) if mp2 else None,
               "url": f"https://www.sinyi.com.tw/rent/houseno/{code}"}
        n += 1
        if n >= limit:
            raise Capped("sinyi", f"租屋詳情限 {limit} 筆（sitemap 全量更多）")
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


def rows_sinyi_sale(port, *, city_slug="taipei", zip3="103", max_pages=1):
    """buy/list JS 殼 → L0 受管瀏覽器渲染（政策紀律 1：禁止裸 launch 直連）。

    port 不用——渲染出口走 sidecar 代理（同桶∕同熔斷∕同每日額度），
    非 EgressdPort。受管瀏覽器不可用 → RuntimeError → 源隔離，
    絕不降級回裸 playwright。
    """
    import json as _json
    from .managed_browser import render
    base = f"https://www.sinyi.com.tw/buy/list/{city_slug}/{zip3}-zip"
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
