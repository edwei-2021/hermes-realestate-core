"""591 真人化層（Ed 12-28 准試，第 1~6 點）。

因果鏈：站方行為偵測看的不是 header（Chrome 指紋已證實放行），而是
**行為序列＋節拍分佈＋身分連續性**。腳本舊態＝憑空直打 API（零網頁文件）、
節拍器式等距、天天同一組 header——指紋再真，曲線一眼假。本層補三件事：

1. 開場先開清單網頁（document＋Sec-Fetch navigate），API 才有「從網頁進來」
   的因果；cookie 由同一 Session 承接（curl_cffi Session 自帶 cookie jar）。
2. 停留改 log-normal 長尾：真人掃一頁清單（15~20 個物件）中位約 20~40 秒
   → 取中位 28s、σ=0.45（90% 落在 13~60s）；每 geometric(1/7) 頁一次
   120~360s 長休＝起身倒水級（真人每 ~20 分鐘離座一次）。
3. 穿插看物件：每 3~5 頁真開 1 個詳情頁（document），停留 30~120s——
   清單:詳情≈4:1，落在真人找屋比例；詳情只用本輪剛出現的 id（不掃池外件）。
4. 每日輪替指紋身分：UA 只能與 TLS 指紋成組換（curl_cffi impersonate 目標
   自帶自洽 UA＋JA3）；**禁單改 UA 字串**——UA 與指紋互相矛盾比天天重複
   更可疑。接受語系微調屬文件層小變化，同 Profile 成組固定。

與閘門的分工：b591 閘門管「最快不能快過」（硬節拍＋RETRY_AFTER），本層管
「實際怎麼停」——本層等待是目標間隔減去已流逝時間，與閘門取 max，不相衝。
"""
from __future__ import annotations

import math
import random
import time

# 與 TLS 自洽的 impersonate 目標（curl_cffi 0.17 可用、桌面 Chrome 系）。
TARGETS = ("chrome124", "chrome131", "chrome133a")

# 文件層語系池（繁中主流兩寫法＋少量英文尾綴；與 Profile 成組固定）。
LANGS = (
    "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    "zh-Hant-TW,zh-Hant;q=0.9,zh;q=0.8,en;q=0.7",
    "zh-TW,zh;q=0.9",
)

# 清單頁停留（秒）：lognormal 中位與 σ 見模組 docstring 推導。
LIST_MEDIAN_S = 28.0
LIST_SIGMA = 0.45
LIST_FLOOR_S = 15.0
LIST_CAP_S = 120.0
# 長休：幾何分佈期望 7 頁一次；長度均匀 2~6 分鐘。
LONG_PAUSE_P = 1.0 / 7.0
LONG_PAUSE_S = (120.0, 360.0)
# 看物件：每 3~5 頁插 1 次詳情，停留 30~120s。
DETAIL_EVERY = (3, 5)
DETAIL_DWELL_S = (30.0, 120.0)

# 各站-kind 的「開場網頁」與詳情 URL（document 層，非 API）。
DOC_ENTRY = {
    "rent": "https://rent.591.com.tw/",
    "sale": "https://sale.591.com.tw/",
}
DOC_REFERER = {"rent": "https://rent.591.com.tw/", "sale": "https://sale.591.com.tw/"}

DOC_HEADERS = {
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/avif,image/webp,image/apng,*/*;q=0.8"),
    "Accept-Encoding": "gzip, deflate, br, zstd",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}


class HumanProfile:
    """一輪一個指紋身分：impersonate＋UA＋語系成組（禁拆改）。"""

    def __init__(self, target: str, lang: str):
        self.impersonate = target
        self.accept_language = lang
        # curl_cffi 目標→UA 的映射由庫內建；此處只記錄 major 供測試對帳。
        self.chrome_major = "".join(c for c in target if c.isdigit())[:3]

    @classmethod
    def pick(cls, rng: random.Random | None = None) -> "HumanProfile":
        rng = rng or random.Random()
        return cls(rng.choice(TARGETS), rng.choice(LANGS))

    def session(self):
        """建成組 Session（指紋＋cookie jar 一輪連續）。缺庫退回 requests。"""
        try:
            from curl_cffi import requests as _cr
            return _cr.Session(impersonate=self.impersonate)
        except ImportError:
            import requests
            return requests.Session()

    def hdr_over(self) -> dict:
        return {"Accept-Language": self.accept_language}


class HumanDriver:
    """一輪的行為序列。呼叫點：warmup → [api 頁 → page_gap →(每3~5頁)
    maybe_look_detail]。所有等待減去已流逝時間，不重複計時。

    wait_fn 注入為測試鉤（預設 time.sleep）；只記錄不睡＝離線驗證可行。
    """

    def __init__(self, seed=None, profile: HumanProfile | None = None,
                 wait_fn=None):
        self.rng = random.Random(seed)
        self.profile = profile or HumanProfile.pick(self.rng)
        self._wait = wait_fn if wait_fn is not None else time.sleep
        self._last_depart = None            # monotonic：上一發離開時刻
        self._pages_since_pause = 0
        self._pages_since_detail = 0
        self._detail_next = self.rng.randint(*DETAIL_EVERY)
        self.warmup_error = ""
        self.log: list[str] = []            # 供報告：本輪做了哪些真人化動作
        self._first = True

    # ---------------------------------------------------------------- 计时
    def _sleep_to(self, target_s: float) -> float:
        """距上一發出發時刻湊滿 target_s；回傳實際睡秒。"""
        now = time.monotonic()
        if self._last_depart is None:
            return 0.0
        wait = target_s - (now - self._last_depart)
        slept = max(0.0, wait)
        if slept > 0:
            self._wait(slept)
        return slept

    def depart(self):
        """API/文件每發出發後呼叫（適配層自動呼叫）。"""
        self._last_depart = time.monotonic()

    # ---------------------------------------------------------------- 序列
    def warmup(self, port, kind: str) -> None:
        """開場先開清單網頁（document）。失敗不殺整輪——記 warmup_error，
        後續照跑（API 鏈與舊態相同，劣化必須可見於 log）。"""
        url = DOC_ENTRY.get(kind, "")
        if not url:
            return
        try:
            port.get(url, headers=self.doc_headers(kind, first=True))
            self.log.append(f"warmup:{kind}")
        except Exception as e:  # noqa: BLE001 —— 暖機失敗不殺整輪，報告可見
            self.warmup_error = f"{type(e).__name__}: {e}"[:160]
        self.depart()

    def page_gap(self, kind: str) -> None:
        """清單頁之間的真人停留（lognormal；幾何分佈觸發長休）。"""
        self._pages_since_pause += 1
        if self.rng.random() < LONG_PAUSE_P and self._pages_since_pause >= 4:
            target = self.rng.uniform(*LONG_PAUSE_S)
            self._pages_since_pause = 0
            slept = self._sleep_to(target)
            self.log.append(f"long_pause:{target:.0f}s")
            return
        u = self.rng.gauss(0.0, LIST_SIGMA)
        target = min(LIST_CAP_S, max(LIST_FLOOR_S, LIST_MEDIAN_S * math.exp(u)))
        self._sleep_to(target)

    def maybe_look_detail(self, port, kind: str, sample_ids: list):
        """每 3~5 頁真開一個詳情頁（用本輪樣本 id，不掃池外件）。
        回傳看的 url；未到期回 None。暖機失敗後不再看（身分鏈斷）。"""
        if self.warmup_error or not sample_ids:
            return None
        self._pages_since_detail += 1
        if self._pages_since_detail < self._detail_next:
            return None
        self._pages_since_detail = 0
        self._detail_next = self.rng.randint(*DETAIL_EVERY)
        hid = self.rng.choice(sample_ids[:5])
        url = (f"https://rent.591.com.tw/detail/1-{hid}" if kind == "rent"
               else f"https://sale.591.com.tw/home/house/detail/2/{hid}.html")
        try:
            port.get(url, headers=self.doc_headers(kind))
            self.log.append(f"look_detail:{url}")
        except Exception:  # noqa: BLE001 —— 看物件失敗＝那間不看了，不殺整輪
            pass
        self.depart()
        dwell = self.rng.uniform(*DETAIL_DWELL_S)
        self._sleep_to(dwell)
        return url

    # ---------------------------------------------------------------- headers
    def doc_headers(self, kind: str, first: bool = False) -> dict:
        h = dict(DOC_HEADERS)
        h["Accept-Language"] = self.profile.accept_language
        if not first:
            h["Sec-Fetch-Site"] = "same-origin"
        h["Referer"] = DOC_REFERER[kind] if not first else DOC_ENTRY[kind]
        return h
