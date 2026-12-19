"""真 L4→L3 整合（覆核 12-19 結案要求2，最小切片）：pin 0134ed2 delivery。

L4 域事件 → 真 L3 Message（意圖∕KEY 驗證由 L3 執行）→ Receipt 留存；
传输失敗必須留在 RunResult.notes，零 Receipt、不宣稱送達（P0-4）。
"""
import pytest
from conftest import FakeEgress, FakePool, FakeClock, FetchError, listing
from opscore.delivery import Message, Receipt, ReceiptItem, content_hash

from realestate.calibers import load
from realestate.delivery import Delivery, DeliveryError
from realestate.pipeline import run_task


def _sent(msg, platform="telegram"):
    """以真 L3 型別構造送達收據（transport 由注入件模擬）。"""
    return Receipt(task_id=msg.task_id, channel=msg.channel,
                   items=[ReceiptItem(item_id="i1", channel=msg.channel,
                                      platform=platform,
                                      target_hash=content_hash(msg, platform),
                                      outcome="SENT")])


def test_delivery_l3_mode_returns_receipt():
    got = []

    def transport(m):
        got.append(m)
        return _sent(m)

    dl = Delivery(load("routing"), deliver=transport)
    r = dl.send("t03", "done")
    assert isinstance(got[0], Message) and got[0].intent == "report"
    assert isinstance(r, Receipt) and r.items[0].outcome == "SENT"
    assert dl.receipts == [r]                           # 送達證據留存


def test_system_routes_alert_intent_home_channel():
    got = []
    dl = Delivery(load("routing"), deliver=lambda m: got.append(m) or _sent(m))
    dl.send("system", "alert!")
    assert got[0].intent == "alert"
    assert got[0].channel == "tg_home"                  # 系統告警只進 Home（C6）


def test_transport_failure_is_not_claimed_sent():
    def boom(m):
        raise RuntimeError("telegram 502")

    dl = Delivery(load("routing"), deliver=boom)
    with pytest.raises(DeliveryError) as err:
        dl.send("t03", "x")
    assert err.value.code == "delivery_failed"
    assert dl.receipts == []                            # 失敗＝零收據


def test_pipeline_partial_closure_survives_transport_failure():
    def boom(m):
        raise RuntimeError("telegram 502")

    dl = Delivery(load("routing"), deliver=boom)
    e = FakeEgress({"591": lambda **k: [listing("A", 1, 1)],
                    "sinyi": FetchError("x")})
    r = run_task("t03", egress=e, pool=FakePool(), delivery=dl, clock=FakeClock())
    assert r.status == "partial"                        # 投遞失敗不改任務終態
    assert any(n.startswith("delivery_failed") for n in r.notes)   # 但必留痕
    assert dl.receipts == []                            # 不宣稱送達
