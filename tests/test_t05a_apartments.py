"""驗收契約（先紅後綠）。口徑來源見 docstring；依赖以 conftest fake 注入，只驗 L4 邏輯。"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FakeDelivery, FetchError, listing, row

from realestate.calibers import load            # 紅＝契約

def test_v61_caliber_externalized():
    c = load("t05a")
    assert c["source_of_truth"].endswith("RESUME.md") and c["version"].startswith("v6.1")

def test_entries_use_permanent_591_ids():
    import re
    from realestate.reports import render
    rows = [{"pk": "20993725", "price": 800, "ping": 25}]
    txt = render("t05a", rows)
    assert "20993725" in txt
    assert not re.search(r"\b\d+[A-Z]-\d{3}\b", txt)   # 禁流水號（Ed 11-13）

def test_delist_recheck_step_present():
    from realestate.scan import run_report
    r = run_report("t05a", rows=[{"pk": "1", "listed": False}])
    assert r.rechecked and "下架" in r.notes[0]
