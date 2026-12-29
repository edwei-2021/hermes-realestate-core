"""cron_daily 接線單測（P7 第二批；離線零真請求，本輪全跑）。

守的紅線：
- import scripts/cron_daily 不依賴 datacore/egressd（unit CI 不裝 L1/L0 套件）。
- 591 售源＝全價帶（price=None 不得把 price 參數發出去；requirements/01 全量池）。
- 信義售兩 admin 區串接：第一段 Capped 照常外傳（誠實 partial，不吞）。
- guarded 協定：任意例外 → AdapterError 帶 .source；同站 Capped 原樣通過。
- live_round 重構回歸：接線件搬到 realestate.scan_jobs 後同源可匯入。
"""
import importlib.util
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from realestate.adapters import Capped                # noqa: E402
from realestate.scan_jobs import AdapterError, guarded  # noqa: E402


def _load_cron_daily():
    spec = importlib.util.spec_from_file_location(
        "cron_daily", _ROOT / "scripts" / "cron_daily.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)          # 必須在無 datacore/egressd 環境成功
    return mod


class FakeResp:
    def __init__(self, payload):
        self._p = payload

    def json(self):
        return self._p


class FakePort:
    """記錄每次 get 的 params；回空頁（total=0 → 正常完結）。"""

    def __init__(self, pages=None):
        self.calls = []
        self.pages = pages or []

    def get(self, url, params=None, headers=None, timeout_s=None, **kw):
        self.calls.append({"url": url, "params": dict(params or {}),
                           "headers": dict(headers or {})})
        if self.pages:
            return self.pages.pop(0)
        return FakeResp({"data": {"house_list": [], "items": [], "total": 0}})


class TestCronDailyWiring(unittest.TestCase):
    def test_import_without_l1_l0(self):
        m = _load_cron_daily()
        # 12-22 定案（Ed 核准單 IP 安全線 250；b591 政策正典在 hermes-egressd
        # buckets.yaml daily=250）：兩腿列表合計必須落在 [200, 250] 帶內——
        # ≥200＝Ed 每日列表頁下限（單 IP 合計口徑），≤250＝日額留重試餘裕。
        self.assertEqual(m.SALE_FUSE, 150)
        self.assertEqual(m.RENT_FUSE, 80)
        self.assertGreaterEqual(m.SALE_FUSE + m.RENT_FUSE, 200)
        self.assertLessEqual(m.SALE_FUSE + m.RENT_FUSE, 250)
        self.assertEqual(m.COURT_FUSE, 250)   # 法拍走 b_auct3p 獨立額度
        self.assertGreaterEqual(m.SINYI_SALE_PAGES * len(m.SINYI_SALE_ZIP3), 200)
        self.assertEqual(m.SINYI_SALE_ZIP3, ("103", "104"))

    def test_sale_591_full_price_band(self):
        m = _load_cron_daily()
        port = FakePort()
        jobs = m.build_jobs(lambda s: port)
        job = jobs["t03"]["591"](port)               # ParserEgress 契約：callable→呼叫
        list(job() if callable(job) else job)        # total=0 → 空完結
        self.assertEqual(len(port.calls), 1)
        p = port.calls[0]["params"]
        self.assertNotIn("price", p)                 # 全價帶：不得發 price
        self.assertEqual(p["type"], 2)
        self.assertEqual(p["regionid"], 1)

    def test_sinyi_sale_two_districts_concat(self):
        m = _load_cron_daily()
        port = FakePort()
        jobs = m.build_jobs(lambda s: port)
        job = jobs["t03"]["sinyi"](port)             # 不實際呼叫：render 走真站受管瀏覽器
        self.assertTrue(callable(job))               # 只驗接線可組裝（concat 邏輯另測）

    def test_tnnsinyi_citywide_wiring(self):
        """信義台南整城腿（Ed 12-29 補雙源）：zip3=None → URL 不接 -zip 後綴。"""
        from unittest import mock
        m = _load_cron_daily()
        calls = []

        def fake_render(url, **kw):
            calls.append(url)
            return '[["A1", "100萬|台南市中西區|測試路1號|建坪10坪"]]'

        jobs = m.build_jobs(lambda s: FakePort())
        rows = []
        with mock.patch("realestate.managed_browser.render", fake_render):
            try:
                for row in jobs["tnnsinyi"]["sinyi"](FakePort())():
                    rows.append(row)
            except Capped:
                pass                                  # 到 fuse 上限＝誠實 partial
        self.assertEqual(calls[0], "https://www.sinyi.com.tw/buy/list/Tainan-city")
        self.assertEqual(calls[1], "https://www.sinyi.com.tw/buy/list/Tainan-city/2")
        self.assertTrue(all("/zip" not in u for u in calls))
        self.assertTrue(rows and rows[0]["city"] == "台南市")
        self.assertEqual(m.SINYI_TNN_PAGES, 200)      # 節拍推導 5頁/分×40分

    def test_concat_propagates_capped(self):
        m = _load_cron_daily()

        def g1():
            yield {"pk": "a"}
            yield {"pk": "b"}
            raise Capped("591", "cap")

        def g2():
            yield {"pk": "c"}

        out, capped = [], None
        try:
            for row in m._concat(g1(), g2()):
                out.append(row)
        except Capped as e:
            capped = e
        self.assertEqual([r["pk"] for r in out], ["a", "b"])
        self.assertIsNotNone(capped)                 # cap 不吞＝誠實 partial

    def test_guarded_wraps_foreign_errors(self):
        def boom():
            raise RuntimeError("parser exploded")
            yield  # noqa

        with self.assertRaises(AdapterError) as cm:
            list(guarded("591", boom)())
        self.assertEqual(cm.exception.source, "591")

    def test_guarded_passes_same_source_capped(self):
        def capped_gen():
            yield {"pk": "a"}
            raise Capped("sinyi", "cap")

        with self.assertRaises(Capped):
            list(guarded("sinyi", capped_gen)())

    def test_live_round_shares_scan_jobs(self):
        # 重構回歸：live_round 必須從 scan_jobs 匯入（不得留重複定義）
        src = (_ROOT / "scripts" / "live_round.py").read_text(encoding="utf-8")
        self.assertIn("from realestate.scan_jobs import", src)
        self.assertNotIn("class ParserEgress", src)
        self.assertNotIn("def guarded(", src)


class TestTnnLegs(unittest.TestCase):
    """12-27 台南補件腿（Ed 令：本機優先補台南；手機軌被標暫停）。

    守的紅線：regionid=15 釘台南；全價帶不得發 price；12-27 加固後 591 腿
    必帶完整 XHR 頭（Origin 站別正確＋Sec-Fetch-＊／sec-ch-ua 齊全）；
    口徑誠實登錄 591 單源（信義台南腿待登錄）。
    """

    def test_tnn_sale_registered_regionid15_full_band_headers(self):
        m = _load_cron_daily()
        port = FakePort()
        jobs = m.build_jobs(lambda s: port)
        self.assertEqual(list(jobs["tnnsale"]), ["591"])
        job = jobs["tnnsale"]["591"](port)
        list(job() if callable(job) else job)
        self.assertEqual(len(port.calls), 1)
        p = port.calls[0]["params"]
        self.assertEqual(p["regionid"], 15)
        self.assertNotIn("price", p)
        hdr = port.calls[0]["headers"]
        self.assertEqual(hdr["Origin"], "https://sale.591.com.tw")
        self.assertEqual(hdr["Sec-Fetch-Site"], "same-site")
        self.assertIn("sec-ch-ua", hdr)

    def test_tnn_rent_regionid15_origin_rent(self):
        m = _load_cron_daily()
        port = FakePort()
        jobs = m.build_jobs(lambda s: port)
        job = jobs["tnnrent"]["591"](port)
        list(job() if callable(job) else job)
        self.assertEqual(port.calls[0]["params"]["regionid"], 15)
        self.assertEqual(port.calls[0]["headers"]["Origin"],
                         "https://rent.591.com.tw")

    def test_tnn_fuse_values(self):
        m = _load_cron_daily()
        self.assertEqual(m.TN_SALE_FUSE, 150)
        self.assertEqual(m.TN_RENT_FUSE, 80)

    def test_calibers_registered(self):
        from realestate import calibers
        for t in ("tnnsale", "tnnrent"):
            cal = calibers.load(t)
            self.assertEqual(cal.get("sources"), ["591"])
            self.assertEqual(cal.get("pk_field"), {"591": "pk"})


if __name__ == "__main__":
    unittest.main()


class ConcatTest(unittest.TestCase):
    """1222b 實跑教訓：_concat 必須回傳可迭代產生器（guarded yield from 它）。"""

    def test_concat_yields_rows_and_propagates_capped(self):
        from scripts import cron_daily as cd

        class Capped(Exception):
            source = "x"

        def g_ok():
            yield {"a": 1}
            yield {"a": 2}

        def g_capped():
            yield {"b": 1}
            raise Capped("capped:抽樣")

        rows, err = [], None
        try:  # 模擬 guarded: genfn() 結果要能直接 yield from；Capped 原樣外傳
            for row in cd._concat(g_ok(), g_capped()):
                rows.append(row)
        except Capped as e:
            err = e
        self.assertEqual([{"a": 1}, {"a": 2}, {"b": 1}], rows)
        self.assertIsNotNone(err)


if __name__ == "__main__":
    unittest.main()
