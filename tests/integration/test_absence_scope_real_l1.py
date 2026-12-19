"""C1/C7/C10 反例測：全部打**真 L1 pin（52f3989）**，非 FakePool。
今日即應綠＝證明「池拓撲∕complete 範圍」修法在已定稿 L1 上成立，且混池誤殺反例可執行重現。
"""
import os
import pathlib
import sys
import tempfile

_ROOT = pathlib.Path(__file__).resolve().parents[2]
for _p in (os.environ.get("HERMES_DATACORE_ROOT"),
           _ROOT / "_pins" / "hermes-datacore",
           _ROOT.parent / "hermes-datacore"):
    if _p and pathlib.Path(_p).is_dir():
        sys.path.insert(0, str(_p))
        break
from datacore import Datacore   # 缺件＝collection error，不是 skip（覆核 12-19 P1-7）


def _dc():
    tmp = tempfile.mkdtemp(prefix="l4abs_")
    return Datacore(tmp)


def _gone(dc, pool, key):
    r = dc.query(pool, f"SELECT missing_rounds, gone_at FROM records WHERE key='{key}'")
    return (r[0]["missing_rounds"], r[0]["gone_at"]) if r else (None, None)


def test_mixed_pool_full_round_kills_idle_source_hazard():
    """反例（危害文件化）：混池＋A-only full_round，gone_rounds=1 即刻誤殺 B。
    本測断言的是 L1 **現有行為**——它正是 ARCH-SPEC v1.2 §1 禁止混池的證據。"""
    dc = _dc()
    dc.pool_register("mixed", source_url="fixture://mixed", freshness_max_days=1, gone_rounds=1)
    dc.ingest("mixed", [{"key": "a:1", "payload": {"s": "a"}}, {"key": "b:1", "payload": {"s": "b"}}],
              trace_id="seed", now=100)
    out = dc.ingest("mixed", [{"key": "a:1", "payload": {"s": "a"}}],
                    trace_id="a_only", full_round=True, now=200)
    assert out["marked_gone"] == 1
    assert _gone(dc, "mixed", "b:1")[1] == 200  # B 被假下架＝禁止混池的理由


def test_per_source_pool_idle_source_survives():
    """修法正例：每源一池；A 完成輪 ×gone_rounds，B 池未動→零推進。"""
    dc = _dc()
    for p in ("src_a", "src_b"):
        dc.pool_register(p, source_url=f"fixture://{p}", freshness_max_days=30, gone_rounds=3)
    dc.ingest("src_a", [{"key": "a:1", "payload": {"price": 1}}], trace_id="seed", now=100)
    dc.ingest("src_b", [{"key": "b:1", "payload": {"price": 2}}], trace_id="seed", now=100)
    for now in (200, 300, 400):
        dc.ingest("src_a", [{"key": "a:1", "payload": {"price": 1}}],
                  trace_id=f"a{now}", scan_round_id=f"a-{now}", full_round=True, now=now)
    assert _gone(dc, "src_b", "b:1") == (0, None)


def test_partial_round_never_advances_absence_true_l1():
    """末頁失敗注入：partial（full_round=False）輪零推進；只有完整輪可推進真下架。"""
    dc = _dc()
    dc.pool_register("src_b", source_url="fixture://b", freshness_max_days=30, gone_rounds=3)
    dc.ingest("src_b", [{"key": "b:1", "payload": {"price": 1}}, {"key": "b:2", "payload": {"price": 2}}],
              trace_id="seed", now=100)
    # 兩次 partial（頁1成功、頁2失敗）：只提交 b:1，full_round=False
    for now in (200, 300):
        dc.ingest("src_b", [{"key": "b:1", "payload": {"price": 1}}],
                  trace_id=f"partial{now}", scan_round_id=f"p{now}", full_round=False, now=now)
        assert _gone(dc, "src_b", "b:2") == (0, None)
    # 完整修復輪（新 scan_round_id）帶回 b:2
    dc.ingest("src_b", [{"key": "b:1", "payload": {"price": 1}}, {"key": "b:2", "payload": {"price": 2}}],
              trace_id="repair", scan_round_id="full400", full_round=True, now=400)
    assert _gone(dc, "src_b", "b:2") == (0, None)
    # 其後完整輪 b:2 真的缺席：正常推進（真下架語意保留）
    for now in (500, 600, 700):
        dc.ingest("src_b", [{"key": "b:1", "payload": {"price": 1}}],
                  trace_id=f"c{now}", scan_round_id=f"c{now}", full_round=True, now=now)
    assert _gone(dc, "src_b", "b:2")[1] == 700


def test_cross_source_rows_independent_and_replay_idempotent():
    """跨源獨立∕同輪重放冪等：A 改價不觸動 B；同 scan_round_id 重放零新 revision。"""
    dc = _dc()
    for p in ("src_a", "src_b"):
        dc.pool_register(p, source_url=f"fixture://{p}", freshness_max_days=30, gone_rounds=3)
    dc.ingest("src_a", [{"key": "a:1", "payload": {"price": 100}}], trace_id="s", now=100)
    dc.ingest("src_b", [{"key": "b:1", "payload": {"price": 200}}], trace_id="s", now=100)
    n_b = len(dc.revisions("src_b", key="b:1"))
    # 同輪重放（同 scan_round_id＋同內容）→冪等
    dc.ingest("src_a", [{"key": "a:1", "payload": {"price": 100}}], trace_id="r", scan_round_id="R1", now=150)
    assert len(dc.revisions("src_a", key="a:1")) == 1
    # 新觀測改價→A 恰好 1 個新 revision；B 完全不動
    dc.ingest("src_a", [{"key": "a:1", "payload": {"price": 90}}], trace_id="r2", scan_round_id="R2",
              full_round=True, now=200)
    assert len(dc.revisions("src_a", key="a:1")) == 2
    assert len(dc.revisions("src_b", key="b:1")) == n_b
    # A 源下架（完整輪缺席 ×3）→B 仍不受影響
    for now in (300, 400, 500):
        dc.ingest("src_a", [], trace_id=f"g{now}", scan_round_id=f"g{now}", full_round=True, now=now)
    assert _gone(dc, "src_a", "a:1")[1] == 500
    assert _gone(dc, "src_b", "b:1") == (0, None)
