"""L4 真掃描一輪（本機正式閘道 egressd → 真 parser → 真 L1 池）。

手動執行（不進 CI：離線 CI 嚴禁打真實站，SPEC 合規紅線）：
  <PV venv>/bin/python3 scripts/live_round.py --db /mnt/d/h-data/datacore \
      --round-id live-YYYYMMDD-1

任務集：t03 出售（591 台北市＋信義大同區/瀏覽器）、trent 出租（591＋信義）、
tauc 法拍（toestate 台北市）、tlvr 實價（plvr 115S3 台北市全量）。
誠實回報：cap/失敗 → partial；只有完整列舉的源才標 complete。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HERMES_EGRESSD_REPO", str(_ROOT.parent / "hermes-egressd"))
for p in (_ROOT, _ROOT.parent / "hermes-datacore",
          _ROOT.parent / "hermes-egressd",
          Path.home() / ".hermes/cache/scratch/opscore-pin"):
    if p.is_dir() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

from datacore import Datacore                        # noqa: E402
from egressd_client import EgressClient              # noqa: E402
from realestate import adapters                      # noqa: E402
from realestate.egressd_port import EgressdPort      # noqa: E402
from realestate.scan import pool_name, run_scan      # noqa: E402

SOCK = "/run/user/1000/hermes-egressd/egressd.sock"


class SystemClock:
    def now(self):
        return int(time.time())


class AdapterError(Exception):
    """任何 adapter 例外都補 .source → scan 的隔離協定（失敗≠缺席，R2）。"""

    def __init__(self, source: str, cause: Exception):
        self.source = source
        self.code = getattr(cause, "code", type(cause).__name__)
        super().__init__(f"{type(cause).__name__}: {cause}")


def guarded(source: str, genfn):
    def run():
        try:
            yield from genfn()
        except Exception as e:                        # noqa: BLE001 —— 隔離協定
            if getattr(e, "source", None) == source:  # Capped 原樣通過
                raise
            raise AdapterError(source, e) from e
    return run


class ParserEgress:
    """caliber 源名 → 正式 adapter（jobs 由調度腳本注入，任務模組不內嵌口徑）。"""

    def __init__(self, port_factory, jobs: dict):
        self.port_factory, self.jobs = port_factory, jobs

    def fetch(self, name: str, **kw):
        try:
            it = self.jobs[name](self.port_factory(name))
        except Exception as e:                     # noqa: BLE001 —— 接線錯誤（KeyError/TypeError…）
            if getattr(e, "source", None) == name:
                raise
            raise AdapterError(name, e) from e     # 補 .source → run_scan 當該源失敗
        return it() if callable(it) else it


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="/mnt/d/h-data/datacore")
    ap.add_argument("--round-id", default=f"live-{time.strftime('%Y%m%d')}-1")
    ap.add_argument("--out", default="")
    ap.add_argument("--tasks", default="t03,trent,tauc,tlvr",
                    help="逗號分隔任務子集（重跑單源除錯用）")
    a = ap.parse_args()

    client = EgressClient(SOCK, default_trace_id=a.round_id)
    ports = {}

    def port_for(source):
        if source not in ports:
            ports[source] = EgressdPort(client, source=source)
        return ports[source]

    jobs = {
        # 出售：591 regionid 1=台北市、價帶 0~1500 萬（舊鏈 3A 口徑）、限 3 頁
        "591_sale": lambda p: guarded("591", lambda: adapters.rows_sale_591(
            p, regionid=1, price="0_1500", max_pages=3, city="台北市")),
        "591_rent": lambda p: guarded("591", lambda: adapters.rows_rent_591(
            p, regionid=1, max_pages=3)),
        "sinyi_sale": lambda p: guarded("sinyi", lambda: adapters.rows_sinyi_sale(
            p, city_slug="Taipei-city", zip3="103", max_pages=1)),
        "sinyi_rent": lambda p: guarded("sinyi", lambda: adapters.rows_sinyi_rent(
            p, limit=8)),
        "court": lambda p: guarded("court", lambda: adapters.rows_court_toestate(
            p, city="台北市", max_pages=1)),
        "lvr": lambda p: guarded("lvr", lambda: adapters.rows_lvr_zip(
            p, season="115S3")),
    }

    # caliber 的 sources 是 ["591","sinyi",…]；逐任務映射到各自 adapter
    task_jobs = {
        "t03": {"591": jobs["591_sale"], "sinyi": jobs["sinyi_sale"]},
        "trent": {"591": jobs["591_rent"], "sinyi": jobs["sinyi_rent"]},
        "tauc": {"court": jobs["court"]},
        "tlvr": {"lvr": jobs["lvr"]},
    }
    want = {t.strip() for t in a.tasks.split(",") if t.strip()}
    task_jobs = {k: v for k, v in task_jobs.items() if k in want}

    dc = Datacore(a.db)
    from realestate import calibers
    for task, jm in task_jobs.items():
        cal = calibers.load(task)
        for src in cal.get("sources") or []:
            name = pool_name(task, src)
            try:
                dc.pool_register(name, source_url=f"egressd://{src}",
                                 freshness_max_days=30, gone_rounds=3)
            except Exception as e:                    # noqa: BLE001 —— 已在册
                print(f"[reg] {name}: {e}", file=sys.stderr)

    report = {"round_id": a.round_id, "ts": int(time.time()), "tasks": {}}
    for task, jm in task_jobs.items():
        egress = ParserEgress(port_for, jm)
        t0 = time.time()
        entry: dict = {}
        try:
            res = run_scan(task, egress=egress, pool=dc, clock=SystemClock(),
                           scan_round_id=a.round_id, trace_id=a.round_id)
            entry.update({
                "status": res.status, "notes": list(res.notes),
                "counts": dict(res.counts),
                "per_source": [
                    {"source": s.source, "rows": s.rows,
                     "invalid": s.invalid,
                     "complete": s.complete, "failure": s.failure}
                    for s in res.results]})
        except Exception as e:                        # noqa: BLE001 —— 崩潰也收尾
            entry = {"status": "crashed", "error": f"{type(e).__name__}: {e}"}
        entry["elapsed_s"] = round(time.time() - t0, 1)
        for src in task_jobs[task]:
            name = pool_name(task, src)
            try:
                tot = dc.query(name, "SELECT COUNT(*) c FROM records")
                entry.setdefault("pools", {})[name] = tot[0]["c"] if tot else 0
            except Exception as e:                    # noqa: BLE001
                entry.setdefault("pools", {})[name] = f"query_failed:{e}"
        report["tasks"][task] = entry
        print(json.dumps({task: entry}, ensure_ascii=False, indent=1), flush=True)

    client.close()
    if a.out:
        Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=1),
                               encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
