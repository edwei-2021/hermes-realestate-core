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


# ---- P7 第一批（12-21）：假下架紀律（舊鏈正典）＋ 591 詳情頁解析 ＋ YAML 組裝 ----
import pathlib
import yaml as _yaml
from realestate import adapters


class _Resp:
    def __init__(self, text, status_code=200):
        self.text, self.status_code = text, status_code


class _Port:
    def __init__(self, pages):
        self.pages = pages
    def get(self, url, **kw):
        v = self.pages[url.split("/")[-1].split(".")[0]]
        if isinstance(v, Exception):
            raise v
        return v


class _Http404(Exception):
    code = "http_404"


SPEC_STREAK = {"name": "1114d", "targets": ["21123431"],
               "only": ["state", "price"], "terminal_states": ["SOLD"],
               "confirm_streak": {"GONE": 2}}


def test_gone_first_shift_silent():
    wd = Watchdog(SPEC_STREAK, delivery=FakeDelivery(), human=False)
    wd.observe({"21123431": {"state": "ONSALE", "price": 1200}})
    assert wd.observe({"21123431": {"state": "GONE", "price": None}}) == []
    assert not wd.pending_confirm                    # 單班不宣告（假下架紀律）


def test_gone_two_shifts_confirms():
    wd = Watchdog(SPEC_STREAK, delivery=FakeDelivery(), human=False)
    wd.observe({"21123431": {"state": "ONSALE", "price": 1200}})
    wd.observe({"21123431": {"state": "GONE", "price": None}})
    a = wd.observe({"21123431": {"state": "GONE", "price": None}})
    assert len(a) == 1 and "連續 2 班" in a[0].text
    assert "21123431" in wd.pending_confirm          # 成立也要人工確認才停追
    assert wd.observe({"21123431": {"state": "GONE", "price": None}}) == []


def test_gone_interrupted_resets_streak():
    wd = Watchdog(SPEC_STREAK, delivery=FakeDelivery(), human=False)
    wd.observe({"21123431": {"state": "ONSALE", "price": 1200}})
    wd.observe({"21123431": {"state": "GONE", "price": None}})
    wd.observe({"21123431": {"state": "ONSALE", "price": 1200}})   # 回掛→重計
    assert wd.observe({"21123431": {"state": "GONE", "price": None}}) == []
    assert not wd.pending_confirm


def test_probe_detail_parse():
    ok = _Port({
        "21123431": _Resp('<div id="itemProp">單價 60 萬</div>'
                          'stuff "price" : 15000000 more'),
        "21099548": _Resp("查無資料 物件不存在"),
        "99999999": _Resp('<div id="itemProp">已售出</div>'),
        "88888888": _Resp("<html>無價欄</html>"),
        "77777777": _Http404(),      # 591 改版（12-21 實證）：下架物件回 404
    })
    assert adapters.probe_591_detail(ok, "21123431") == {"state": "ONSALE", "price": 1500}
    assert adapters.probe_591_detail(ok, "21099548")["state"] == "GONE"
    assert adapters.probe_591_detail(ok, "99999999")["state"] == "SOLD"
    assert adapters.probe_591_detail(ok, "88888888")["state"] == "NOPRICE"
    assert adapters.probe_591_detail(ok, "77777777") == {"state": "GONE", "price": None}


def test_task_yaml_assembles():
    p = pathlib.Path(__file__).resolve().parents[1] / "reg/tasks/t1114d.yaml"
    spec = _yaml.safe_load(p.read_text(encoding="utf-8"))
    wd = Watchdog(dict(spec["watch"], name=spec["name"]),
                  delivery=FakeDelivery(), human=False)
    assert wd.targets == ["21123431", "21099548"]
    assert wd.confirm_streak == {"GONE": 2}
    assert wd.observe({"21099548": {"state": "ONSALE", "price": 1180}}) == []  # 基線靜默
    a = wd.observe({"21099548": {"state": "ONSALE", "price": 1150}})
    assert len(a) == 1 and "1180" in a[0].text and "1150" in a[0].text
