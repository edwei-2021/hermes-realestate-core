"""新軌每日蒐集（P7 第二批；取代舊軌 housedb-daily-crawl＋任務3 蒐集腿）。

口徑來源（不另創）：
- 591 售/租：regionid=1 台北市、**全價帶**（requirements/01 全量非篩選池）；
  每日跑「自然耗盡＝完整列舉」（Ed 12-22 令：每日至少 200 頁、L0 控速有效即可；
  實測 total 25,522 售／12,073 租 ÷ 30 頁窗口 ⇒ 全量 ≈ 1,254 請求 ≈ 2.1h@10頁/分）。
- 信義售：1127A 涵蓋行政區 zip3 正典（103 大同＋104 中山）各 100 頁（合 200 頁/日），
  受管瀏覽器渲染。
- 信義租：rent.xml 詳情樣本 400（全站全量待 P8 全量對照後放開——誠實 partial）。
- 法拍 toestate 台北市（fuse 250 頁）；實價 lvr 當季全量。

單點異常（缺 ID／缺標題／單頁結構壞）＝記帳 URL 續跑，輪末列清單給 Ed 覆核；
連續異常才停源（adapters.DegradeCollector，Ed 12-22 令）。

成功安静（舊鏈慣例）；只有 crashed/異常失敗才輸出（cron deliver→TG Home）。
partial（源 cap/失敗）一律記入報告檔並在 stdout 列一行——換軌初期要可見性。

手動：
  <core venv>/bin/python scripts/cron_daily.py [--db /mnt/d/h-data/datacore]
      [--tasks t03,trent,tauc,tlvr] [--out FILE]
"""
from __future__ import annotations

import argparse
import dataclasses
import gzip
import hashlib
import json
import os
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HERMES_EGRESSD_REPO", str(_ROOT.parent / "hermes-egressd"))
for _p in (_ROOT, _ROOT.parent / "hermes-datacore",
           _ROOT.parent / "hermes-egressd",
           Path.home() / ".hermes/cache/scratch/opscore-pin"):
    # 路徑鏡像 live_round：正式環境（egressd venv）沒有裝 datacore∕egressd_client
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from realestate import adapters, calibers            # noqa: E402
from realestate.scan import pool_name, run_scan      # noqa: E402
from realestate.scan_jobs import ParserEgress, SystemClock, guarded  # noqa: E402
from realestate.pause import is_pause_class  # noqa: E402  (12-28：403/429 全停)

SOCK = "/run/user/1000/hermes-egressd/egressd.sock"  # 同 live_round（EGRESSD_SOCK 由 client 讀）
STATE_DIR = Path.home() / ".hermes" / "data" / "newtrack" / "daily"

# ── 容量口徑（Ed 12-22 令：不管舊軌限制，重新估算；每日至少 200 頁；L0 控速）──
# 推算基礎＝12-22 實測 BFF total：售 25,522 件／租 12,073 件（台北市全價帶）。
# 12-22 定案（Ed 核准）：單 IP 安全線＝b591 daily 250（政策正典 buckets.yaml），
# 列表 fuse 依額度分攤、不再追求單日全量列舉；全量輪替（深頁層）屬後續規劃。
SALE_FUSE = 150           # 12-22 改（Ed 核准單 IP 安全線 250）：與 RENT_FUSE 合計
RENT_FUSE = 80            #   230 頁 ≤ b591 日額 250（留 20 重試餘裕）；≥200 頁/日
COURT_FUSE = 250          #   門檻由兩腿列表分攤（Ed 定案單 IP 合計口徑）。
                          #   12-22 實證 900/450 全量口徑單日 495 筆→被標，作廢。
                          # 台北市法拍全量走 b_auct3p（非 b591），額度獨立不動。
SINYI_SALE_ZIP3 = ("103", "104")   # 1127A 涵蓋區（大同/中山）
# 台南補件（Ed 12-27 令：本機優先補台南；手機軌兩端被標暫停）。額度與台北共用
# b591 日額 250——由 egressd 日閘統一擋，此處 fuse 僅為單腿上限。信義台南腿
# 待登錄（雙源規則），本批誠實登錄 591 單源。
TN_SALE_FUSE = 150  # 本機不跑：台南售已由手機 5534 筆全量入庫 t03_591phone（12-27 覆核）
TN_RENT_FUSE = 80   # 12-28 補回正典值（12-27 23:54 Ed「能抓多少算多少」臨時 60，已約定做復）
SINYI_SALE_PAGES = 100    # 每 zip3；兩區合計 200 頁/日＝Ed 下限（頁次制 10 頁/分）
SINYI_RENT_SAMPLE = 400   # 詳情樣本（sitemap 全量更大——誠實 partial，P8 對照放開）
# 信義台南腿（Ed 12-29 令開腿補雙源；獨立任務＝獨立池，分軌：本機管信義、
# 手機管 591 台南，housedb 聚合自然併入）。fuse 推導：bsinyi rate 5 頁/分
# ×40 分鐘輪距＝200 頁/日（daily 3000 非瓶頸；含台北信義 200 頁仍留 2600）。
# 整城 1116 頁（站方導航實測 12-29）→ 回填約 6 個工作天，partial 續跑。
SINYI_TNN_PAGES = 200

# 單點異常記帳簿（URL＋原因）；閾值推導見 adapters.DegradeCollector docstring：
# 列級 20（=一頁窗口 30 的 2/3，連續即結構問題）、頁級 3（連續 3 頁壞＝改版/封頁）、
# 詳情級 10（詳情缺率歷史≈0，連續 10＝sitemap 與站台脫節）。
DEGRADES: list[dict] = []


def _dl(tag: str, streak: int) -> adapters.DegradeCollector:
    return adapters.DegradeCollector(tag, streak, DEGRADES)


# ── raw 原文層（Ed 12-31 雙存鐵則：raw 原文＋payload 全欄直通）──────────────
# 列表頁整頁 JSON 落 /mnt/d/h-data/raw/591list/<腿>/<UTC日>/<epoch>-<sha12>.json.gz。
# 失敗＝高聲（stderr ⛔）但不殺爬輪：D 碟離線時丟的是原文層，不是掛牌資料本身；
# 寧可降為單存＋見報，不可靜默（12-31 鐵則的反面同样是事故）。
RAW_LIST_ROOT = Path("/mnt/d/h-data/raw/591list")
RAW_FAILS: list[str] = []


def _raw_sink(tag: str):
    def sink(purl, params, payload):
        try:
            body = json.dumps({"url": purl, "params": params,
                               "ts_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                       time.gmtime()),
                               "payload": payload},
                              ensure_ascii=False).encode("utf-8")
            day = time.strftime("%Y%m%d", time.gmtime())
            d = RAW_LIST_ROOT / tag / day
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{int(time.time())}-{hashlib.sha256(body).hexdigest()[:12]}"
                  ".json.gz").write_bytes(gzip.compress(body, compresslevel=6))
        except Exception as e:  # noqa: BLE001 —— 降單存必見報，禁靜默
            msg = f"⛔raw層落檔失敗(自家盤問題非591) {tag}: {type(e).__name__}:{e}"
            print(msg, file=sys.stderr)
            RAW_FAILS.append(msg)
    return sink


def _concat(*gens):
    """串接多個 generator，延遲求值（第一段 Capped 照常向外傳＝誠實 partial）。

    回傳**產生器本身**（呼叫者直接迭代）；回傳函式會讓 guarded 的
    `yield from` 炸 TypeError（1222b 實跑教訓）。
    """
    def run():
        for g in gens:
            yield from g
    return run()


def build_jobs(port_for, human=None):
    """task → source → job（每日量級口徑；與 live_round 試跑版的差異全在這裡）。

    degrade 收集器在 job 執行時建立（每輪新帳），單點異常記帳續跑。
    """
    return {
        "t03": {
            "591": lambda p: guarded("591", lambda: adapters.rows_sale_591(
                p, regionid=1, price=None, max_pages=SALE_FUSE, city="台北市",
                degrade=_dl("t03/591-sale", 20), human=human,
                raw_sink=_raw_sink("t03sale"))),
            "sinyi": lambda p: guarded("sinyi", lambda: _concat(
                adapters.rows_sinyi_sale(p, city_slug="Taipei-city",
                                         zip3=SINYI_SALE_ZIP3[0],
                                         max_pages=SINYI_SALE_PAGES),
                adapters.rows_sinyi_sale(p, city_slug="Taipei-city",
                                         zip3=SINYI_SALE_ZIP3[1],
                                         max_pages=SINYI_SALE_PAGES))),
        },
        "trent": {
            "591": lambda p: guarded("591", lambda: adapters.rows_rent_591(
                p, regionid=1, max_pages=RENT_FUSE,
                degrade=_dl("trent/591-rent", 20), human=human,
                raw_sink=_raw_sink("trent591"))),
            "sinyi": lambda p: guarded("sinyi", lambda: adapters.rows_sinyi_rent(
                p, limit=SINYI_RENT_SAMPLE, degrade=_dl("trent/sinyi-rent", 10))),
        },
        "tnnsale": {
            "591": lambda p: guarded("591", lambda: adapters.rows_sale_591(
                p, regionid=15, price=None, max_pages=TN_SALE_FUSE, city="台南市",
                degrade=_dl("tnnsale/591-sale", 20), human=human,
                raw_sink=_raw_sink("tnnsale"))),
        },
        "tnnrent": {
            "591": lambda p: guarded("591", lambda: adapters.rows_rent_591(
                p, regionid=15, max_pages=TN_RENT_FUSE,
                degrade=_dl("tnnrent/591-rent", 20), human=human,
                raw_sink=_raw_sink("tnnrent"))),
        },
        "tnnsinyi": {
            # 信義台南整城（Ed 12-29 補雙源）：zip3=None 整城列表；渲染出口
            # 走受管瀏覽器 sidecar（bsinyi 桶），被擋＝源隔離 partial 續跑。
            "sinyi": lambda p: guarded("sinyi", lambda: adapters.rows_sinyi_sale(
                p, city_slug="Tainan-city", zip3=None,
                max_pages=SINYI_TNN_PAGES)),
        },
        "tauc": {
            "court": lambda p: guarded("court", lambda: adapters.rows_court_toestate(
                p, city="台北市", max_pages=COURT_FUSE,
                degrade=_dl("tauc/court", 3))),
        },
        "tnauc": {
            # 台南法拍全量（toestate city 過濾；12-31 台南補齊 sprint）
            "court": lambda p: guarded("court", lambda: adapters.rows_court_toestate(
                p, city="台南市", max_pages=COURT_FUSE,
                degrade=_dl("tnauc/court", 3))),
        },
        "tnnreal": {
            # 台南實價登錄 115S3 整季（國土署 zip；d＝台南）。售檔含土地／車位
            # 交易標的（object 欄區分）；租賃登錄檔另立池、tx_kind=rent。
            "lvr": lambda p: guarded("lvr", lambda: adapters.rows_lvr_zip(
                p, city_prefix="d", file="d_lvr_land_a.csv",
                degrade=_dl("tnnreal/lvr", 20))),
            "lvrrent": lambda p: guarded("lvr", lambda: adapters.rows_lvr_zip(
                p, city_prefix="d", file="d_lvr_land_c.csv", tx_kind="rent",
                degrade=_dl("tnnreal/lvrrent", 20))),
        },
        "tnnsinyirent": {
            # 信義租屋整城台南（rent.xml sitemap 全量詳情→城市過濾；
            # 12-31 補齊 sprint：Trent 抽樣 400 以整城掃替代，誠實耗盡才 complete）
            "sinyi": lambda p: guarded("sinyi", lambda: adapters.rows_sinyi_rent(
                p, limit=10000, city="台南市",
                degrade=_dl("tnnsinyirent/sinyi", 60))),
        },
        "tlvr": {
            "lvr": lambda p: guarded("lvr", lambda: adapters.rows_lvr_zip(
                p, degrade=_dl("tlvr/lvr", 20))),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="/mnt/d/h-data/datacore")
    ap.add_argument("--snap-root", default="/mnt/d/h-data/snapshots")
    ap.add_argument("--snap-limit", type=int, default=600)
    ap.add_argument("--round-id", default=f"daily-{time.strftime('%Y%m%d-%H%M')}")
    ap.add_argument("--tasks", default="t03,trent,tauc,tlvr")
    ap.add_argument("--out", default="")
    a = ap.parse_args()

    want = {t.strip() for t in a.tasks.split(",") if t.strip()}
    # L1/L0 依賴延遲到 main（unit CI 不裝 datacore/egressd，import 本檔需無害）
    from datacore import Datacore
    from egressd_client import EgressClient
    from realestate.egressd_port import EgressdPort

    # Ed 12-28 實測：591 WAF 對 python-requests 的 TLS 指紋靜默丟包——同 IP、
    # 同 URL、同 H591 頭，requests 掛死 vs Chrome 指紋 200＋資料。故在此注入
    # Chrome 指紋 session（egressd_client 本就支援注入）。缺庫時退回 requests
    # 並把 transport 寫進報告＝降級必須可見，禁無聲換指紋。
    # 12-28 真人化（准試）：含 591 腿的輪次建 HumanDriver——指紋身分每日
    # 輪替（impersonate＋UA＋語系成組）、開場網頁、log-normal 停留、穿插看詳情。
    from realestate import humanize
    human = None
    if want & {"t03", "trent", "tnnsale", "tnnrent"}:
        human = humanize.HumanDriver(seed=a.round_id)
    chrome_sess = None
    transport = "requests"
    if human is not None:
        chrome_sess = human.profile.session()
        transport = f"curl_cffi/{human.profile.impersonate}+human"
    else:
        try:
            from curl_cffi import requests as _cr
            chrome_sess = _cr.Session(impersonate="chrome")
            transport = "curl_cffi/chrome"
        except ImportError:
            pass
    client = EgressClient(SOCK, default_trace_id=a.round_id, session=chrome_sess)
    ports: dict = {}

    def port_for(source):
        if source not in ports:
            ports[source] = EgressdPort(client, source=source)
        return ports[source]

    task_jobs = {k: v for k, v in build_jobs(port_for, human=human).items()
                 if k in want}
    dc = Datacore(a.db)
    report = {"round_id": a.round_id, "ts": int(time.time()),
              "transport": transport, "tasks": {}}
    if human is not None:
        report["human"] = {"profile": human.profile.impersonate,
                           "warmup_error": human.warmup_error,
                           "actions": human.log[:200]}
    hard_fail, partials = [], []
    # Ed 12-28 令：403/429/熔斷拒發＝見一次即全停（含後續腿與快照腿），
    # 不重試、不續跑；熔斷保持開＝出站零；恢復须人工（Ed）明示。
    paused = ""

    for task, jm in task_jobs.items():
        cal = calibers.load(task)
        for src in cal.get("sources") or []:
            try:
                dc.pool_register(pool_name(task, src), source_url=f"egressd://{src}",
                                 freshness_max_days=30, gone_rounds=3)
            except Exception:  # noqa: BLE001 —— 已在册
                pass
        egress = ParserEgress(port_for, jm)
        t0 = time.time()
        try:
            res = run_scan(task, egress=egress, pool=dc,
                           clock=SystemClock(),
                           scan_round_id=a.round_id, trace_id=a.round_id)
            entry = {"status": res.status, "notes": list(res.notes),
                     "counts": dict(res.counts),
                     "per_source": [{"source": s.source, "rows": s.rows,
                                     "invalid": s.invalid, "complete": s.complete,
                                     "failure": s.failure} for s in res.results]}
            hits = [f"{s['source']}({s['failure']})"
                    for s in entry["per_source"]
                    if s["failure"] and is_pause_class(s["failure"])]
            if hits:
                paused = f"{task}: " + "；".join(hits)
        except Exception as e:  # noqa: BLE001 —— 崩潰也收尾
            entry = {"status": "crashed", "error": f"{type(e).__name__}: {e}"}
            if is_pause_class(entry["error"]):
                entry["status"] = "paused"
                paused = f"{task}: {entry['error']}"
        entry["elapsed_s"] = round(time.time() - t0, 1)
        report["tasks"][task] = entry
        if paused:
            break                       # 全停：後續腿一律不發請求
        if entry["status"] == "crashed":
            hard_fail.append(f"{task} crashed: {entry.get('error')}")
        if entry["status"] == "partial":
            bad = [f"{s['source']}({s['failure'] or 'capped'})"
                   for s in entry.get("per_source", []) if not s["complete"]]
            partials.append(f"{task}: " + ",".join(bad))

    # 快照腿（Ed 12-22 令：下架前留價格與標的物——今日新掛牌＋今日價格修訂必拍）
    if paused:
        report["snapshot"] = {"skipped": f"403/429 全停：{paused}"}
    else:
        try:
            from realestate import snapshots
            pool_dirs = [p for p in sorted((Path(a.db) / "pools").glob("*.db"))
                         if "lvr" not in p.name]
            snap = snapshots.run_round(
                ports, pool_dirs, Path(a.snap_root),
                since_epoch=int(time.time()) - 86400, limit=a.snap_limit,
                degrade=_dl("snap", 20))
            report["snapshot"] = snap
        except Exception as e:  # noqa: BLE001 —— 快照失敗不打死清單輪
            if is_pause_class(f"{e}"):
                paused = f"snap: {e}"          # 快照撞 403/429＝同样全停收口
                report["snapshot"] = {"paused": str(e)}
            else:
                report["snapshot"] = {"error": f"{type(e).__name__}: {e}"}
    client.close()
    entry_extra = {"degraded": list(DEGRADES)}
    for task in report["tasks"]:
        report["tasks"][task].update(entry_extra)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    report["degraded_count"] = len(DEGRADES)
    if paused:
        report["paused"] = paused
    report_path = STATE_DIR / f"{a.round_id}.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    if paused:
        print("⛔ 403/429 見一次即全停（Ed 12-28 令）：" + paused
              + f"（round {a.round_id}）——不重試、後續腿與快照腿已跳過、"
                "熔斷保持開＝出站零；恢復须 Ed 明示後人工 reset")
        return 2
    if hard_fail:
        print("每日蒐集失敗：" + "；".join(hard_fail)
              + f"（round {a.round_id}）")
        return 1
    if DEGRADES:
        # Ed 12-22 令：異常直接列網址給你看，不等裁決——已自動跳過續掃。
        print(f"異常物件 {len(DEGRADES)} 筆（已跳過續掃，網址供覆核）：")
        for e in DEGRADES[:12]:
            print(f"  [{e['tag']}] {e['reason']}  ←  {e['url']}")
        if len(DEGRADES) > 12:
            print(f"  …（其餘 {len(DEGRADES) - 12} 筆全文見報告檔 {report_path}）")
    if partials:
        print(f"每日蒐集完成（有源未完整）：{'；'.join(partials)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
