"""Q5 Stage 1 源抽樣（專家覆核 2026-12-20 分級閘門 第 1 級）。

每任務各自暫存池（pool 按 (task,source) 隔離）、1 頁／≤3 詳情、
走本機 egressd 受管出口；gone_rounds=1（對誤刪最敏感）。
誠實回報：done/partial/degraded 照實記；零卡源不得標 complete。
前後比較四桶 violations／熔斷，新增 violations 一律紅。
手動執行（真站流量，嚴禁進 CI）：
  .venv/bin/python3 scripts/stage1_sample.py --out <report.json>
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HERMES_EGRESSD_REPO", str(_ROOT.parent / "hermes-egressd"))
for p in (_ROOT, _ROOT.parent / "hermes-datacore", _ROOT.parent / "hermes-egressd",
          Path.home() / ".hermes/cache/scratch/opscore-pin"):
    if p.is_dir() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

_spec = importlib.util.spec_from_file_location("live_round", _ROOT / "scripts" / "live_round.py")
lr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lr)

from datacore import Datacore                       # noqa: E402
from egressd_client import EgressClient             # noqa: E402
from realestate import adapters, calibers           # noqa: E402
from realestate.egressd_port import EgressdPort     # noqa: E402
from realestate.scan import pool_name, run_scan     # noqa: E402

SOCK = os.environ.get("EGRESSD_SOCK", "/run/user/1000/hermes-egressd/egressd.sock")
BUCKETS = ("b591", "bsinyi", "b_auct3p", "bgov_open")


def snapshot(client):
    out = {}
    for b in BUCKETS:
        st = client.state(b)
        out[b] = {"used": st["daily"]["used"], "limit": st["daily"]["limit"],
                  "breaker_open": st["breaker"]["open"],
                  "violations": st["violations"]}
    return out


def run_task(client, port_for, task, jobs_map, db_dir, round_id):
    """單任務入独立暫存池一輪；回傳逐源誠實摘要。"""
    jobs_map = {k: (lambda p, _f=v: _f()) for k, v in jobs_map.items()}
    dc = Datacore(db_dir)
    cal = calibers.load(task)
    for src in cal.get("sources") or []:
        name = pool_name(task, src)
        try:
            dc.pool_register(name, source_url=f"egressd://{src}",
                             freshness_max_days=30, gone_rounds=1)
        except Exception:                            # noqa: BLE001 — 已在册
            pass
    egress = lr.ParserEgress(lambda s: port_for(s), jobs_map)
    res = run_scan(task, egress=egress, pool=dc, clock=lr.SystemClock(),
                   scan_round_id=round_id, trace_id=round_id)
    sources = []
    for s in res.results:
        sources.append({"source": s.source, "rows": s.rows,
                        "complete": bool(s.complete), "failure": s.failure})
    verdict = {"done": "done", "partial": "partial"}.get(
        res.status, f"ILLEGAL:{res.status}")
    # 誠實閘：零筆且無失敗記號 → 必是假 complete
    for s in sources:
        if s["rows"] == 0 and s["complete"]:
            raise AssertionError(f"{task}/{s['source']} 零筆卻標 complete——閘失效")
    notes = {"task": task, "db": str(db_dir), "status": verdict,
             "sources": sources, "scan_notes": getattr(res, "notes", None)}
    return notes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scratch", default=str(Path.home()
                                             / ".hermes/cache/scratch/stage1-20261220"))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    scratch = Path(a.scratch)
    scratch.mkdir(parents=True, exist_ok=True)

    client = EgressClient(SOCK, default_trace_id=f"stage1-{time.strftime('%Y%m%d%H%M')}")
    ports = {}

    def port_for(source):
        if source not in ports:
            ports[source] = EgressdPort(client, source=source)
        return ports[source]

    before = snapshot(client)
    round_id = f"stage1-{int(time.time())}"
    cases = {
        "t03": {
            "591": lr.guarded("591", lambda: adapters.rows_sale_591(
                port_for("591"), regionid=1, price="0_1500", max_pages=1,
                city="台北市")),
            "sinyi": lr.guarded("sinyi", lambda: adapters.rows_sinyi_sale(
                port_for("sinyi"), city_slug="taipei", zip3="103", max_pages=1)),
        },
        "trent": {
            "591": lr.guarded("591", lambda: adapters.rows_rent_591(
                port_for("591"), regionid=1, max_pages=1)),
            "sinyi": lr.guarded("sinyi", lambda: adapters.rows_sinyi_rent(
                port_for("sinyi"), limit=3)),
        },
        "tauc": {
            "court": lr.guarded("court", lambda: adapters.rows_court_toestate(
                port_for("court"), city="台北市", max_pages=1)),
        },
        "tlvr": {
            "lvr": lr.guarded("lvr", lambda: adapters.rows_lvr_zip(
                port_for("lvr"), season="115S3")),
        },
    }
    results = []
    for task, jobs in cases.items():
        t0 = time.time()
        try:
            notes = run_task(client, port_for, task, jobs,
                             scratch / f"{task}-db", round_id)
            notes["status_run"] = "ok"
        except Exception as e:                       # noqa: BLE001 — 記錄不中斷
            notes = {"task": task, "status_run": "ERROR",
                     "error": f"{type(e).__name__}: {e}"}
        notes["elapsed_s"] = round(time.time() - t0, 1)
        results.append(notes)
        print(json.dumps(notes, ensure_ascii=False), flush=True)

    after = snapshot(client)
    client.close()
    new_violations = {b: after[b]["violations"] - before[b]["violations"]
                      for b in BUCKETS}
    report = {"ts": int(time.time()), "round_id": round_id,
              "stage": "Q5-1 bounded source sample",
              "budget_before": before, "budget_after": after,
              "new_violations": new_violations, "cases": results}
    Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=1),
                           encoding="utf-8")
    ok = (sum(new_violations.values()) == 0
          and all(r.get("status_run") == "ok" for r in results))
    print(json.dumps({"new_violations": new_violations, "gate": ok},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
