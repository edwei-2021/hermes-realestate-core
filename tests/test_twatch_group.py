"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.registry import load            # 紅＝契約
from realestate.watch import Watchdog

def test_four_watchdogs_registered_with_schedule():
    reg = load("reg/tasks.yaml")
    for name in ["1108A-shuiyuan", "1108B-xinsheng", "1108C-minquan", "auc5a"]:
        j = reg.entry(name).cron
        assert j == "30 12,19 * * *"
    reg.validate()                                # 死路徑零容忍

def test_terminal_asking_before_stop():
    spec = {"name": "x", "targets": ["048892"], "terminal_states": ["拍定", "承受", "撤回"]}
    wd = Watchdog(spec, delivery=FakeDelivery(), human=False)
    wd.observe({"048892": "在_list"}); wd.observe({"048892": "承受"})
    assert wd.pending_confirm and not wd.stopped

def test_only_change_and_merge():
    spec = {"name": "y", "targets": ["T1", "T2"], "terminal_states": []}
    d = FakeDelivery(); wd = Watchdog(spec, delivery=d, human=False)
    wd.observe({"T1": "在_list", "T2": "在_list"})
    wd.observe({"T1": "降价", "T2": "在_list"})
    assert len(wd.flush(d)) == 1                   # 一次觀測多變動→合併一則
