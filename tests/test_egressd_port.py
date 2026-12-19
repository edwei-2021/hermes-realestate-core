"""EgressdPort 離線單元測（CI 內不打真實站；live 煙測另於本機正式閘道跑）。"""
import types

import pytest

from realestate import scan
from realestate.egressd_port import EgressdPort, FetchError


class Resp:
    status_code = 200
    text = '{"ok": 1}'


class OkClient:
    def get(self, url, **kw):
        return Resp()

    def post(self, url, **kw):
        return Resp()


class Blocked(Exception):
    def __init__(self):
        super().__init__("egressd deny: breaker_open")
        self.code = "breaker_open"
        self.retry_after_s = 30


class DenyClient:
    def get(self, url, **kw):
        raise Blocked()


class NotFound:
    status_code = 404
    text = ""


class Four0Four:
    def get(self, url, **kw):
        return NotFound()


def test_passes_through_ok():
    port = EgressdPort(OkClient(), source="591")
    assert port.get("https://x").status_code == 200
    assert port.post("https://x").status_code == 200


def test_l0_error_code_is_preserved_not_overwritten():
    port = EgressdPort(DenyClient(), source="591")
    with pytest.raises(FetchError) as ei:
        port.get("https://x")
    e = ei.value
    assert e.source == "591"
    assert e.code == "breaker_open"          # §17.1：下層宣告碼不改寫
    assert "breaker_open" in str(e)
    assert e.retry_after_s == 30


def test_http_status_becomes_code():
    port = EgressdPort(Four0Four(), source="sinyi")
    with pytest.raises(FetchError) as ei:
        port.get("https://y")
    assert ei.value.code == "http_404"
    assert "http_404" in str(ei.value)


def test_port_error_is_a_fetch_failure_for_scan():
    # scan 的隔離判別：type 名 FetchError ∕ .source → 記失敗不炸全輪
    assert scan._is_fetch_error(FetchError("591", Blocked()))
