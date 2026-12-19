"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.watch import Watchdog           # 紅＝契約
SPEC = {"name": "1114d", "targets": ["21123431", "21099548"], "only": ["price"],
        "terminal_states": ["賣出"], "delist_is_sold": False}

def test_delist_is_not_sold():
    wd = Watchdog(SPEC, delivery=FakeDelivery(), human=False)
    wd.observe({"21123431": {"price": 1200, "state": "在售"}})
    wd.observe({"21123431": {"price": 1200, "state": "下架"}})
    assert not wd.pending_confirm                   # 下架≠賣出，仍追

def test_price_change_alerts_old_to_new():
    wd = Watchdog(SPEC, delivery=FakeDelivery(), human=False)
    wd.observe({"21123431": {"price": 1200, "state": "在售"}})
    a = wd.observe({"21123431": {"price": 1150, "state": "在售"}})
    assert len(a) == 1 and "1200" in a[0].text and "1150" in a[0].text

def test_sold_needs_confirm():
    wd = Watchdog(SPEC, delivery=FakeDelivery(), human=False)
    wd.observe({"21099548": {"price": 900, "state": "賣出"}})
    assert wd.pending_confirm
