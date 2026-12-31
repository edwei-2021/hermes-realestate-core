"""真人化層（realestate.humanize）離線測試——零網路、假 Port、假 sleep。"""
import json
import statistics

import pytest

from realestate import humanize
from realestate.adapters import rows_rent_591, rows_sale_591


class FakeResp:
    def __init__(self, payload=None):
        self._payload = payload if payload is not None else {"data": {}}
        self.status_code = 200
        self.headers = {}

    def json(self):
        return self._payload


class FakePort:
    """記錄呼叫序；文件頁回 HTML（非 JSON），API 頁回 BFF payload。"""

    def __init__(self, total=100, n_rows=20):
        self.calls = []
        self.total = total
        self.n_rows = n_rows

    def get(self, url, **kw):
        self.calls.append((url, kw.get("headers") or {}))
        if "bff-house" not in url:            # 文件頁
            return FakeResp()
        field = "items" if "/v3/" in url else "house_list"
        key = "id" if "/v3/" in url else "houseid"
        rows = [{key: 1000 + i, "title": f"物件{i}",
                 "type": 1 if key == "id" else "2",   # sale 過濾 type=="2"（字串）
                 "price": 10000, "region_name": "中山區"} for i in range(self.n_rows)]
        return FakeResp({"data": {field: rows, "total": self.total}})


def _drv(seed=7, waits=None):
    return humanize.HumanDriver(seed=seed,
                                wait_fn=(waits.append if waits is not None
                                         else lambda s: None))


# ---------------------------------------------------------------- 分佈
def test_list_dwell_bounds_and_median():
    drv = _drv(seed=42)
    got = []
    for _ in range(2000):
        drv._pages_since_pause = 0          # 長休需 ≥4 頁累計，此處永擋
        drv._sleep_to = lambda t: (got.append(t), 0.0)[1]
        drv.page_gap("rent")
        assert "long_pause" not in ",".join(drv.log)
    med = statistics.median(got)
    assert 24 <= med <= 33, med
    assert all(humanize.LIST_FLOOR_S <= g <= humanize.LIST_CAP_S for g in got)
    # 長尾存在：至少 10% 超過中位 1.5 倍（log-normal ≠ 窄抖动）
    assert sum(1 for g in got if g > med * 1.5) / len(got) >= 0.10


def test_long_pause_fires_periodically():
    drv = _drv(seed=3)
    pauses = 0
    drv._sleep_to = lambda t: 0.0
    for _ in range(700):
        n_before = len(drv.log)
        drv.page_gap("rent")
        pauses += len(drv.log) - n_before
    assert 60 <= pauses <= 180              # 期望 ≈100（1/7、下限 4 頁）


# ---------------------------------------------------------------- Profile
def test_profile_grouped_and_varied():
    a = humanize.HumanProfile.pick(__import__("random").Random("r1"))
    b = humanize.HumanProfile.pick(__import__("random").Random("r2"))
    assert a.impersonate in humanize.TARGETS
    assert a.accept_language in humanize.LANGS
    assert a.chrome_major in a.impersonate
    assert a.hdr_over()["Accept-Language"] == a.accept_language
    # 不同種子可輪替身分（至少 3 個 target 池可選，不會天天同字串）
    assert len(set(humanize.HumanProfile.pick(__import__("random").Random(i))
                   .impersonate for i in range(30))) > 1
    assert (a.impersonate, a.accept_language) != (b.impersonate, b.accept_language) \
        or a.impersonate == b.impersonate  # 同組也合法，但池必須多於一


def test_session_fallback_without_curl_cffi(monkeypatch):
    """缺 curl_cffi 時退回 requests（降級可見靠 transport 記帳，不在這炸）。"""
    import sys
    import types
    fake = types.ModuleType("requests")
    fake.Session = lambda **k: types.SimpleNamespace(injected=True)
    monkeypatch.setitem(sys.modules, "curl_cffi", None)
    monkeypatch.setitem(sys.modules, "requests", fake)
    sess = humanize.HumanProfile.pick().session()
    assert getattr(sess, "injected", False)


# ---------------------------------------------------------------- 序列
def test_warmup_uses_document_sequence():
    port = FakePort()
    drv = _drv()
    drv.warmup(port, "rent")
    url, hdrs = port.calls[0]
    assert url == humanize.DOC_ENTRY["rent"]
    assert hdrs["Sec-Fetch-Mode"] == "navigate"
    assert hdrs["Sec-Fetch-Dest"] == "document"
    assert hdrs["Accept-Language"] == drv.profile.accept_language
    assert drv.log == ["warmup:rent"]


def test_warmup_failure_does_not_kill_round():
    class Boom(FakePort):
        def get(self, url, **kw):
            raise RuntimeError("stalled")
    drv = _drv()
    drv.warmup(Boom(), "sale")               # 不raise
    assert drv.warmup_error.startswith("RuntimeError")
    assert drv.maybe_look_detail(FakePort(), "sale", [1]) is None  # 身分鏈斷＝不看


def test_detail_pacing_and_url():
    port = FakePort()
    drv = _drv(seed=11)
    seen = 0
    for _ in range(20):
        if drv.maybe_look_detail(port, "rent", [1000, 1001, 1002]):
            seen += 1
    docs = [c for c in port.calls if "bff-house" not in c[0]]  # 文件頁＝非列表API
    assert seen == len(docs)
    assert 3 <= seen <= 7                    # 每 3~5 頁一次（20 頁 → 4~6 上下）
    for url, hdrs in docs:
        assert url.startswith("https://rent.591.com.tw/")  # 詳情真格式＝裸 pk（detail/1- 為591不存在的自造格式，12-31實證）
        assert hdrs["Sec-Fetch-Mode"] == "navigate"
        assert hdrs["Sec-Fetch-Site"] == "same-origin"
    # 只用樣本內 id（前 5 筆）：
    assert all(any(str(i) in url for i in (1000, 1001, 1002)) for url, _ in docs)


# ---------------------------------------------------------------- 適配層整合
def test_rent_line_with_human_sequence():
    port = FakePort(total=60, n_rows=20)
    waits = []
    drv = humanize.HumanDriver(seed=5, wait_fn=waits.append)
    drv._pages_since_detail = 10               # 決定論：第 1 頁後必穿插看物件
    rows = list(rows_rent_591(port, regionid=15, max_pages=6, human=drv))
    urls = [u for u, _ in port.calls]
    assert urls[0] == humanize.DOC_ENTRY["rent"]          # 開場必先開網頁
    docs = [u for u in urls if "bff-house" not in u
            and u.rstrip("/") != humanize.DOC_ENTRY["rent"].rstrip("/")]  # 排除開場網頁
    assert len(docs) == 1                                 # 穿插看物件×1
    assert len(rows) == 20
    assert waits                                          # 有真人化等待
    api = [u for u, _ in port.calls if "bff-house" in u]
    assert len(api) == 2                                  # 窗口 30×2 頁耗盡 total=60
    # 每個 API 頁都帶本輪語系（profile 成組）
    for _, h in [c for c in port.calls if "bff-house" in c[0]]:
        assert h["Accept-Language"] == drv.profile.accept_language


def test_sale_line_human_and_report_shape():
    port = FakePort(total=60, n_rows=20)
    drv = humanize.HumanDriver(seed=9, wait_fn=lambda s: None)
    drv._pages_since_detail = 10              # 決定論穿插
    rows = list(rows_sale_591(port, regionid=1, price=None, max_pages=3,
                              city="台北市", human=drv))
    assert port.calls[0][0] == humanize.DOC_ENTRY["sale"]
    assert len(rows) == 20                    # 同 id 重複 → seen 去重 20 列
    assert any(a.startswith("look_detail:") for a in drv.log)


def test_no_human_path_unchanged():
    """human=None ＝舊態：無文件頁、無 warmup（回歸鎖）。"""
    port = FakePort(total=40, n_rows=20)
    rows = list(rows_rent_591(port, regionid=15, max_pages=2))
    assert all("bff-house" in u for u, _ in port.calls)     # 零文件頁
    assert len(rows) > 0
