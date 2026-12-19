"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.watch import Watchdog           # 紅＝契約

SPEC = {"name": "t1122a", "targets": ["1141276", "1141280"],
        "terminal_states": ["標售完結", "拍定", "承受"], "withdrawal_terminal": False}

def test_only_change_alerts():
    wd = Watchdog(SPEC, delivery=FakeDelivery(), human=False)
    assert wd.observe({"1141276": "在_list"}) == []          # 首見建基線不告警? → 定義：基線靜默
    a = wd.observe({"1141276": "已下架"})
    assert len(a) == 1 and "已下架" in a[0].text
    assert wd.observe({"1141276": "已下架"}) == []           # 同狀態去重

def test_terminal_needs_human_confirm_before_stop():
    wd = Watchdog(SPEC, delivery=FakeDelivery(), human=False)
    wd.observe({"1141276": "在_list"})
    wd.observe({"1141276": "拍定"})
    assert wd.pending_confirm and not wd.stopped            # 拍定→先問才停追（Ed 規則）
    wd.confirm_stop("1141276")
    assert wd.stopped_or_running() == "1141280 running"

def test_withdrawn_keeps_tracking():
    wd = Watchdog(SPEC, delivery=FakeDelivery(), human=False)
    wd.observe({"1141280": "在_list"}); wd.observe({"1141280": "撤回"})
    assert not wd.pending_confirm
