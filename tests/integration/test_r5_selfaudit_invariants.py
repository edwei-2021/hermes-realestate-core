"""R5 自主對抗性自查（H 自製、非外部專家，2026-12-19）。
邊界不變量七條修前紅→修後綠，另三條綠釘。對應修復見 SPEC §17。"""
import json
import pytest
from datacore import Datacore
from realestate import calibers
from realestate.pipeline import run_task, _cursor_path
from realestate.scan import pool_name, run_scan


class Clock:
    def now(self):
        return 200


class Egress:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def fetch(self, source):
        self.calls.append(source)
        return self.data[source]


class Delivery:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    def send(self, key, text):
        if self.fail:
            raise RuntimeError("transport down")
        self.sent.append((key, text))


class FakePool:
    def __init__(self):
        self.rows = {}

    def upsert(self, k, v):
        self.rows[k] = v


def reg(dc, task, *sources, gone_rounds=3):
    for s in sources:
        dc.pool_register(pool_name(task, s), source_url=f"fixture://{s}",
                         freshness_max_days=30, gone_rounds=gone_rounds)


def mkcal(tmp_path, monkeypatch, name, text):
    d = tmp_path / "reg" / "calibers"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.yaml").write_text(text, encoding="utf-8")
    monkeypatch.setattr(calibers, "_ROOT", tmp_path)


# ---- RED@7df1e03/ca50ef4：以下每個都是修前紅 ----

def test_unregistered_pool_must_not_block_other_sources(tmp_path):
    """[R5-1] 一源的 L1 宣告錯誤不得炸掉其他源（失敗隔離延伸到 ingest）。"""
    dc = Datacore(tmp_path / "dc")
    reg(dc, "t03", "sinyi")                    # 591 池故意未註冊
    r = run_scan("t03", egress=Egress({"591": [{"pk": "A"}],
                                       "sinyi": [{"pk": "S"}]}),
                 pool=dc, clock=Clock(), scan_round_id="r1")
    assert r.status == "partial"
    assert r.results[0].failure and "591" in r.results[0].failure
    assert "pool_unknown" in r.results[0].failure   # L1 宣告碼不得被本層標籤改寫掉
    assert r.results[1].complete and r.results[1].rows == 1


def test_full_round_without_round_id_rejected(tmp_path):
    """[R5-2] live probe 實測：full_round＋scan_round_id=None 繞過 L1 去重、
    重放即重複結算除牌（marked_gone+1）。缺輪次 ID＝配置錯，大聲拒。"""
    dc = Datacore(tmp_path / "dc")
    reg(dc, "t03", "591", gone_rounds=1)
    with pytest.raises(ValueError, match="scan_round_id"):
        run_scan("t03", egress=Egress({"591": []}), pool=dc, clock=Clock(),
                 scan_round_id=None)


def test_structured_pk_is_invalid_row(tmp_path):
    """[R5-3] dict/list pk 經 str() 變成合法鍵字串＝垃圾進庫；值級拒收。"""
    dc = Datacore(tmp_path / "dc")
    reg(dc, "t03", "591", "sinyi")
    r = run_scan("t03", egress=Egress({"591": [{"pk": {"a": 1}}],
                                       "sinyi": [{"pk": "S"}]}),
                 pool=dc, clock=Clock(), scan_round_id="r1")
    assert r.status == "partial" and r.results[0].invalid == 1
    assert r.results[1].rows == 1


def test_admitted_object_without_end_rejected():
    """[R5-4] 准入回傳怪物件＝未取得 Slot，不得無 Slot 硬跑。"""
    class Weird:
        pass

    class Sched:
        def run_begin(self, *a, **k):
            return Weird()

    r = run_task("t03", scheduler=Sched(), egress=Egress({}), pool=FakePool(),
                 delivery=Delivery(), clock=Clock())
    assert r.status == "error" and "unexpected object" in r.notes[0]


def test_cursor_path_traversal_rejected(tmp_path):
    """[R5-5] task_id 帶路徑元素不得寫到游標目錄外。"""
    with pytest.raises(ValueError):
        _cursor_path(tmp_path, "../evil")
    with pytest.raises(ValueError):
        _cursor_path(tmp_path, "a/b")


def test_caliber_task_id_traversal_rejected():
    with pytest.raises(KeyError):
        calibers.load("../../etc/passwd")


def test_fetched_at_bool_rejected():
    """[R5-6] bool 不是時間戳（int(True)==1 會無聲通過）。"""
    from realestate.envelope import to_envelope
    with pytest.raises(ValueError):
        to_envelope({"id": "k", "x": 1}, fetched_at_s=True)
    with pytest.raises(ValueError):
        to_envelope({"id": "k", "x": 1}, fetched_at_s="200")


def test_backfill_poison_row_does_not_stall_cursor(tmp_path, monkeypatch):
    """[R5-7] 回填路徑的坏列必須行級隔離：跳過＋記帳＋游標前進，
    否則一列壞資料永久卡死整個回填。"""
    mkcal(tmp_path, monkeypatch, "bfx", "task_id: bfx\nkind: backfill\nsources: [seed]\n")

    class Pages:
        def fetch(self, source, cursor=0):
            if cursor == 0:
                return [{"pk": "A", "price": 1}, {"price": 999}]   # 第二列無 pk
            return []

    pool = FakePool()
    r1 = run_task("bfx", egress=Pages(), pool=pool, delivery=Delivery(),
                  clock=Clock(), cursor_dir=tmp_path / "c")
    assert r1.status == "done" and r1.cursor == 2
    assert r1.counts["invalid_rows"] == 1
    assert list(pool.rows) == ["seed:A"]
    r2 = run_task("bfx", egress=Pages(), pool=pool, delivery=Delivery(),
                  clock=Clock(), cursor_dir=tmp_path / "c")
    assert r2.status == "done"                      # 不卡死：第二次正常收尾


# ---- PIN＝修前已綠，釘成回歸（證明非我改壞）----

def test_duplicate_pk_same_response_last_wins(tmp_path):
    dc = Datacore(tmp_path / "dc")
    reg(dc, "t03", "591", "sinyi")
    r = run_scan("t03", egress=Egress({"591": [{"pk": "A", "price": 1},
                                               {"pk": "A", "price": 2}],
                                       "sinyi": []}),
                 pool=dc, clock=Clock(), scan_round_id="r1")
    assert r.status == "done"
    row = dc.query(pool_name("t03", "591"),
                   "SELECT payload FROM records WHERE key='591:A'")[0]
    assert json.loads(row["payload"])["price"] == 2


def test_notify_failure_in_error_closure(tmp_path, monkeypatch):
    """error 收尾的投遞也失敗：仍回 error、Slot 照常釋放、失敗記帳。"""
    mkcal(tmp_path, monkeypatch, "tX", "task_id: tX\nkind: bogus\n")
    from opscore.scheduler import Scheduler
    sch = Scheduler()
    r = run_task("tX", scheduler=sch, egress=Egress({}), pool=FakePool(),
                 delivery=Delivery(fail=True), clock=Clock())
    assert r.status == "error" and r.slot_end == "failed"
    assert any("delivery_failed" in n for n in r.notes)
    assert sch.is_idle()


def test_non_datacore_ingest_error_propagates(tmp_path):
    """隔離只限 L1 宣告的錯誤族；其他例外＝程式錯誤，必須外逃可見。"""
    class OddPool:
        def ingest(self, *a, **k):
            raise RuntimeError("programmer bug")
        def query(self, *a, **k):
            return []

    with pytest.raises(RuntimeError, match="programmer bug"):
        run_scan("t03", egress=Egress({"591": [{"pk": "A"}]}), pool=OddPool(),
                 clock=Clock(), scan_round_id="r1")