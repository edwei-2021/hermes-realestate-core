"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.calibers import load, audit_module          # 紅＝契約
from realestate.delivery import Delivery, RouteError
from realestate.registry import load as reg_load, RegistryError

def test_no_embedded_caliber_numbers():
    bad = audit_module("realestate.tasks.t03a")
    assert bad == []                     # 口徑一律來自 calibers（R8）

def test_registry_rejects_dead_paths():
    with pytest.raises(RegistryError) as err:
        reg_load("tests/fixtures/bad_registry.yaml").validate()
    assert err.value.code == "bad_platform"      # 精確錯誤碼（覆核 12-19 P1-6）


def test_registry_dead_script_precise_code():
    from realestate.registry import Registry     # 覆核 12-19 P1-6：鬼腳本＝載入層擋
    reg = Registry({"ghost": {"script": "scripts/missing.py",
                              "cron": "0 1 * * *", "deliver": "telegram:team"}})
    with pytest.raises(RegistryError) as err:
        reg.validate()
    assert err.value.code == "dead_script"

def test_system_alerts_route_home_only():
    dl = Delivery(load("routing"))
    assert dl.send("system", "x") == "tg_home"   # 埠＝send(key, text)（覆核 P0-4）
    assert dl.send("t03", "x") == dl.task_channel("t03")
    assert dl.receipts == []                     # 路由查證值≠送達證明
    with pytest.raises(RouteError):
        dl.send("ghost", "x")

def test_partial_never_reported_as_done():
    from realestate.pipeline import run_task
    e = FakeEgress({"591": lambda **k: [listing("A", 1, 1)], "sinyi": FetchError("x")})
    r = run_task("t03", egress=e, pool=FakePool(), delivery=FakeDelivery(), clock=FakeClock())
    assert r.status == "partial" and "sinyi" in " ".join(r.notes)   # 誠實失敗語意（R17）

def test_scheduled_paused_manual_passes():
    from realestate.pipeline import run_task
    from conftest import FakeScheduler
    sched = FakeScheduler(paused=True)               # C6：准入走 scheduler port，禁布林 paused
    p = FakePool()
    r1 = run_task("t03", scheduler=sched, egress=FakeEgress({}), pool=p,
                  delivery=FakeDelivery(), clock=FakeClock(), trigger="scheduled")
    assert r1.status == "yielded" and r1.yielded == "paused"
    r2 = run_task("t03", scheduler=sched,
                  egress=FakeEgress({"591": lambda **k: [], "sinyi": lambda **k: []}),
                  pool=p, delivery=FakeDelivery(), clock=FakeClock(), trigger="manual")
    assert r2.status != "yielded"

def test_pool_reuse_gate_rejects_stricter_old_pool():
    from realestate.poolgate import may_reuse                # R6
    old = {"filter": {"price_max": 3000}}                    # 舊池預篩嚴於新任務
    assert may_reuse(old, task_caliber={"price_max": None}) is False
