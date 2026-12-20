"""L0~L4 低負載實測矩陣（真站∕真閘道∕真 parse∕真入庫→**暫存池**）。

定位（Ed 12-20 定案）：把各房地產任務轉成可重覆跑的測試項目，
目標＝找出 L0~L4 的漏洞。**不是正式服務**：
  - 一律寫入 --db 暫存池（預設 scratch），絕不碰 /mnt/d/h-data/datacore；
  - 不掛 cron∕不註冊 systemd∕不動正式池的缺輪∕除牌結算；
  - 每案例低 cap（1 頁∕少量詳情），單輪對外請求 ≲15 次。

執行（本機，PV 直譯器；離線 CI 嚴禁打真實站）：
  <PV venv>/bin/python3 scripts/live_matrix.py --out ~/.hermes/cache/scratch/matrix.json

退出碼：0＝全案例如預期；1＝有案例失敗（漏洞候選，報告逐條）。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HERMES_EGRESSD_REPO", str(_ROOT.parent / "hermes-egressd"))

_spec = importlib.util.spec_from_file_location("live_round", _ROOT / "scripts" / "live_round.py")
assert _spec and _spec.loader
lr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lr)                       # 復用 guarded∕ParserEgress∕路徑注入

from datacore import Datacore                      # noqa: E402
from egressd_client import EgressClient            # noqa: E402
from realestate import adapters, calibers          # noqa: E402
from realestate import managed_browser             # noqa: E402
from realestate.adapters import Capped             # noqa: E402
from realestate.egressd_port import EgressdPort, FetchError  # noqa: E402
from realestate.scan import pool_name, run_scan    # noqa: E402

SOCK = os.environ.get("EGRESSD_SOCK", "/run/user/1000/hermes-egressd/egressd.sock")


class Case:
    def __init__(self, cid, desc, fn):
        self.cid, self.desc, self.fn = cid, desc, fn


def run_cases(cases, ctx):
    out = []
    for c in cases:
        t0 = time.time()
        try:
            notes = c.fn(ctx) or []
            entry = {"id": c.cid, "desc": c.desc, "status": "pass",
                     "notes": list(notes)}
        except Exception as e:                      # noqa: BLE001 —— 案例失敗＝漏洞候選，記錄不中斷
            entry = {"id": c.cid, "desc": c.desc, "status": "FAIL",
                     "error": f"{type(e).__name__}: {e}"}
        entry["elapsed_s"] = round(time.time() - t0, 1)
        out.append(entry)
        print(json.dumps(entry, ensure_ascii=False), flush=True)
    return out


# ---------------------------------------------------------------- 掃描任務案例
def _scan_task(ctx, task, jobs_map):
    """暫存池跑一輪 run_scan；回傳逐源摘要（誠實語义照單全收）。"""
    # ParserEgress 契約：jobs[name] 吃 port 位置參（live_round 的 lambda p: …）。
    # 本矩陣的 jobs 是已預綁 port 的零參工廠 → 在此適配，勿再踩（12-20 實測教訓）。
    jobs_map = {k: (lambda p, _f=v: _f()) for k, v in jobs_map.items()}
    dc = ctx["dc"]
    cal = calibers.load(task)
    for src in cal.get("sources") or []:
        name = pool_name(task, src)
        try:
            dc.pool_register(name, source_url=f"egressd://{src}",
                             freshness_max_days=30, gone_rounds=3)
        except Exception:                           # noqa: BLE001 —— 已在册
            pass
    egress = lr.ParserEgress(lambda s: ctx["port_for"](s), jobs_map)
    res = run_scan(task, egress=egress, pool=dc, clock=lr.SystemClock(),
                   scan_round_id=ctx["round_id"], trace_id=ctx["round_id"])
    notes = [f"status={res.status}"]
    for s in res.results:
        notes.append(f"{s.source}: rows={s.rows} complete={s.complete} "
                     f"failure={s.failure}")
    if res.status not in ("done", "partial"):
        raise AssertionError(f"{task} 狀態異常: {res.status} {res.notes}")
    if sum(s.rows for s in res.results) == 0:
        raise AssertionError(f"{task} 零筆——真站不可能全空，檢查解析∕閘道")
    return notes


def m_t03(ctx):
    jobs = {
        "591": lr.guarded("591", lambda: adapters.rows_sale_591(
            ctx["port_for"]("591"), regionid=1, price="0_1500",
            max_pages=1, city="台北市")),
        "sinyi": lr.guarded("sinyi", lambda: adapters.rows_sinyi_sale(
            ctx["port_for"]("sinyi"), city_slug="Taipei-city", zip3="103",
            max_pages=1)),
    }
    return _scan_task(ctx, "t03", jobs)


def m_trent(ctx):
    jobs = {
        "591": lr.guarded("591", lambda: adapters.rows_rent_591(
            ctx["port_for"]("591"), regionid=1, max_pages=1)),
        "sinyi": lr.guarded("sinyi", lambda: adapters.rows_sinyi_rent(
            ctx["port_for"]("sinyi"), limit=3)),
    }
    return _scan_task(ctx, "trent", jobs)


def m_tauc(ctx):
    jobs = {"court": lr.guarded("court", lambda: adapters.rows_court_toestate(
        ctx["port_for"]("court"), city="台北市", max_pages=1))}
    return _scan_task(ctx, "tauc", jobs)


def m_tlvr(ctx):
    jobs = {"lvr": lr.guarded("lvr", lambda: adapters.rows_lvr_zip(
        ctx["port_for"]("lvr"), season="115S3"))}
    return _scan_task(ctx, "tlvr", jobs)


# ---------------------------------------------------------------- 瀏覽器∕閘門
def m_browser_managed(ctx):
    """受管瀏覽器渲染真站＋治理證據（渲染流量必計入所屬桶每日額度）。

    12-20 實測：sinyi 對本機軟封鎖（TCP 收但不回包）→ 允許換源完成治理驗證，
    封鎖事實記為觀察，不掩蓋。"""
    targets = [("bsinyi", "https://www.sinyi.com.tw/buy/list/Taipei-city/103-zip"),
               ("b591", "https://buy.591.com.tw/buy/house?regionId=1")]
    last = None
    for bucket, url in targets:
        before = ctx["client"].state(bucket)["daily"]["used"]
        try:
            data = managed_browser.render(
                url, js=adapters.SCRAPE_JS, settle_s=2.0,
                user_agent=adapters.UA)
        except Exception as e:                       # noqa: BLE001 —— 換下一目標
            last = f"{bucket} 渲染不可用：{type(e).__name__}: {str(e)[:140]}"
            continue
        rows = json.loads(data) if isinstance(data, str) else (data or [])
        if not isinstance(rows, list):
            rows = []
        time.sleep(0.8)                              # 讓結算收口再讀計數
        after = ctx["client"].state(bucket)["daily"]["used"]
        notes = [f"target={bucket}", f"cards={len(rows)}",
                 f"{bucket}_daily {before}→{after}"]
        if last:
            notes.append(last + "（列入觀察：源軟封鎖）")
        if after <= before:
            raise AssertionError(f"{bucket} 渲染流量未計入每日額度＝治理旁路！")
        if not rows:
            notes.append("cards=0（空頁或 JS 不匹配——列入觀察）")
        return notes
    raise RuntimeError(last or "無可用渲染目標")


def m_failclosed_bucketmap(ctx):
    """未在册域名必須物理不外出（no_bucket_map），不得回空結果。"""
    try:
        ctx["port_for"]("misc").get("https://example.com/probe")
    except Exception as e:                           # noqa: BLE001
        if "no_bucket_map" in str(e):
            return [f"如預期拒绝: {e}"]
        raise AssertionError(f"拒絕原因異常: {type(e).__name__}: {e}") from None
    raise AssertionError("未在册域名竟然回資料＝閘道破口！")


def m_http_404_is_error(ctx):
    """404 必須是 FetchError，不得被吞成空清單（失敗≠缺席）。

    12-20 實測：sinyi 該路徑軟封鎖掛死、plvr 對無效路徑回 200 SPA 回落
    （＝「404 當空」風險實例，政府站不能靠 HTTP 碼判存在）→ 用 toestate 真 404。"""
    try:
        ctx["port_for"]("misc").get("https://toestate.tw/nope-99999.htm")
    except FetchError as e:
        assert "404" in str(e), e
        return [f"如預期: {e}"]
    raise AssertionError("404 未報錯——失敗被吞掉的风险")


def m_empty_is_honest(ctx):
    """Only a validated total=0 and empty list proves a complete empty result.

    A cap, even with zero emitted rows, cannot authorize full-round absence.
    """
    rows = list(adapters.rows_sale_591(ctx["port_for"]("591"), regionid=1,
                                       price="99999_99999", max_pages=1,
                                       city="台北市"))
    if rows:
        raise AssertionError(f"expected empty price band, got {len(rows)} rows")
    return ["validated total=0 and rows=0 (complete empty)"]


# ---------------------------------------------------------------- 源拓撲探測
def m_land_probe(ctx):
    """法拍「純土地」線：從首頁找出 land 清單路徑＋同格式驗證（可擴充性取證）。"""
    home = ctx["port_for"]("court").get("https://toestate.tw/").text
    cands = sorted(set(re.findall(r'href="(/[a-z]*land[^"]*)"', home)))
    if not cands:
        return ["首頁未見 land 連結——土地線需另找入口（列入漏洞清單）"]
    page = ctx["port_for"]("court").get("https://toestate.tw" + cands[0]).text
    lots = re.findall(r'lot\?key=([^"&]+)', page)
    return [f"land 路徑={cands[:3]}", f"lot 樣本={lots[:2]}",
            f"lot 數={len(lots)}（格式與房屋線{'相同' if lots else '待查'}）"]


def m_treelazy_robots(ctx):
    """treelazy 政策取證：只讀 robots.txt，不掃站上內容。
    bmisc 共用桶低速率，撞 rate_exhausted 屬閘門正解 → 等一個窗口重試一次。"""
    for attempt in (1, 2):
        try:
            txt = ctx["port_for"]("misc").get(
                "https://www.treelazy.com/robots.txt").text
            break
        except FetchError as e:
            if "rate_exhausted" not in str(e) or attempt == 2:
                raise
            time.sleep(65)
    dis = re.findall(r"Disallow:\s*(\S+)", txt)[:10]
    return [f"Disallow={dis}"]


def m_quota_snapshot(ctx):
    """每日額度快照（預算觀察，無外部請求）。"""
    notes = []
    for b in ("b591", "bsinyi", "b_auct3p", "bgov_open"):
        st = ctx["client"].state(b)
        d = st["daily"]
        notes.append(f"{b}: {d['used']}/{d['limit']} breaker_open="
                     f"{st['breaker']['open']} violations={st['violations']}")
    return notes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(Path.home() /
                                        ".hermes/cache/scratch/matrix-db"))
    ap.add_argument("--out", default="")
    ap.add_argument("--cases", default="", help="逗號子集（預設全部）")
    a = ap.parse_args()

    client = EgressClient(SOCK, default_trace_id=f"matrix-{time.strftime('%Y%m%d%H%M')}")
    ports = {}

    def port_for(source):
        if source not in ports:
            ports[source] = EgressdPort(client, source=source)
        return ports[source]

    ctx = {"client": client, "port_for": port_for,
           "dc": Datacore(a.db), "round_id": f"matrix-{int(time.time())}"}

    cases = [
        Case("M01_出售双源", "591∕信義(瀏覽器) t03 全鏈入庫", m_t03),
        Case("M02_出租双源", "591∕信義(SSR+詳情) trent 入庫", m_trent),
        Case("M03_法拍", "toestate 房屋 1 頁→入庫", m_tauc),
        Case("M04_實價", "plvr 115S3 全季→入庫", m_tlvr),
        Case("M05_受管瀏覽器治理", "渲染流量計入桶額度（無旁路）", m_browser_managed),
        Case("M06_未在册域名", "no_bucket_map fail-closed", m_failclosed_bucketmap),
        Case("M07_404不等空", "http_404 必須 FetchError", m_http_404_is_error),
        Case("M08_空不等錯", "合法空價帶 rows=0 不拋錯", m_empty_is_honest),
        Case("M09_法拍土地線", "toestate land 入口∕格式取證", m_land_probe),
        Case("M10_treelazy", "robots.txt 政策取證（不掃站）", m_treelazy_robots),
        Case("M11_額度快照", "四桶每日額度∕熔斷∕violations", m_quota_snapshot),
    ]
    if a.cases:
        want = {c.strip() for c in a.cases.split(",")}
        cases = [c for c in cases if c.cid.split("_")[0] in want]

    results = run_cases(cases, ctx)
    client.close()
    report = {"ts": int(time.time()), "db": a.db, "round_id": ctx["round_id"],
              "cases": results,
              "summary": {"total": len(results),
                          "pass": sum(r["status"] == "pass" for r in results),
                          "fail": sum(r["status"] == "FAIL" for r in results)}}
    print(json.dumps(report["summary"], ensure_ascii=False))
    if a.out:
        Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=1),
                               encoding="utf-8")
    return 1 if report["summary"]["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
