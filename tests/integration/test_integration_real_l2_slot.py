"""真 L4→L2 整合（覆核 12-19 結案要求2）：真 Scheduler（pin 0134ed2）。

Slot 生命週期全覆蓋：准入→done／崩潰→failed／讓路→yielded，
每條收口後 is_idle() 回復、下一次 run 取得到槽；槽被佔用且等待逾時
→Yielded(slot_timeout)，零抓取。非生產 Scheduler 免 startup（覆核 R5-B1
只約束生產模式）。
"""
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, listing
from opscore.scheduler import Scheduler

from realestate.pipeline import run_task

_SRC = {"591": lambda **k: [listing("A", 1, 1)], "sinyi": lambda **k: []}


def _run(sched, sources=None):
    e = FakeEgress(sources or _SRC)
    return e, run_task("t03", scheduler=sched, egress=e, pool=FakePool(),
                       delivery=FakeDelivery(), clock=FakeClock())


def test_real_slot_success_closes_and_releases():
    sched = Scheduler()
    e, r = _run(sched)
    assert r.status == "done" and r.slot_end == "done"
    assert e.calls == ["591", "sinyi"]                  # Slot＝准入，真的抓了
    assert sched.is_idle()                              # 槽已釋放（exactly-once end）
    _, r2 = _run(sched)                                 # 下一次 run 取得到槽
    assert r2.status == "done" and sched.is_idle()


def test_real_slot_crash_ends_failed():
    sched = Scheduler()

    class Boom(FakeEgress):
        def fetch(self, *a, **k):
            raise RuntimeError("crash")

    r = run_task("t03", scheduler=sched, egress=Boom(), pool=FakePool(),
                 delivery=FakeDelivery(), clock=FakeClock())
    assert r.status == "error" and r.slot_end == "failed"
    assert sched.is_idle()                              # 崩潰路徑也收槽


def test_real_slot_cooperative_preempt_yields():
    sched = Scheduler()

    def preempting_fetch(**k):
        sched.preempt("t03", "drill")                   # 抓取中被打斷
        return [listing("A", 1, 1)]

    e, r = _run(sched, {"591": preempting_fetch, "sinyi": lambda **k: []})
    assert r.status == "yielded" and r.slot_end == "yielded"
    assert "sinyi" not in e.calls                       # checkpoint 後立即讓路
    assert sched.is_idle()


def test_slot_timeout_denial_yields_without_fetch():
    sched = Scheduler(max_wait_s=0.05)
    holder = sched.run_begin("other")                   # 別的任務佔槽
    e, r = _run(sched)
    assert r.status == "yielded" and r.yielded == "slot_timeout"
    assert e.calls == []                                # 拒絕＝零對外請求
    holder.end("done")
    assert sched.is_idle()
