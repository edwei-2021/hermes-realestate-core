"""EGRESSD_PAGE_UNIT=1 必須透傳到 ManagedBrowser.launch（G2′ 頁次灰度，Ed 12-21）。

雙閘語意（L0 SPEC §6.7.8／R3 探測實證）：桶切 unit: page 只是政策半閘；
客戶端未表態 page_unit=True 時 sidecar 仍逐請求領證、不發頁次相。
本測鎖住 L4 這半閘的接線：env=1 才傳，未設∕其他值一律不傳。
"""
import asyncio

from realestate import managed_browser


class _LaunchCaptured(Exception):
    """在 launch 參數捕獲後即止，避免真的開瀏覽器（離線測）。"""


def _fake_sidecar(captured):
    class Governor:
        def __init__(self, socket_path):
            pass

    class Proxy:
        def __init__(self, gov, registry):
            pass

        async def start(self, *, port):
            return 13000

        async def close(self):
            pass

    class Browser:
        @classmethod
        async def launch(cls, *args, **kwargs):
            captured.update(kwargs)
            raise _LaunchCaptured("launch args captured")

    return (lambda ledger: ledger, Browser, Governor, lambda gov: gov, Proxy,
            lambda: object())


def _run(monkeypatch, env_value, block_env=None):
    captured = {}
    monkeypatch.setattr(managed_browser, "_load_sidecar",
                        lambda: _fake_sidecar(captured))
    if env_value is None:
        monkeypatch.delenv("EGRESSD_PAGE_UNIT", raising=False)
    else:
        monkeypatch.setenv("EGRESSD_PAGE_UNIT", env_value)
    if block_env is None:
        monkeypatch.delenv("EGRESSD_BLOCK_MEDIA", raising=False)
    else:
        monkeypatch.setenv("EGRESSD_BLOCK_MEDIA", block_env)
    try:
        asyncio.run(managed_browser._render_one(
            "https://example.test", js=None, wait_js=None,
            settle_s=0, timeout_s=1, user_agent=None, executable="chromium"))
    except _LaunchCaptured:
        pass
    return captured


def test_page_unit_env_enables_launch_kwarg(monkeypatch):
    assert _run(monkeypatch, "1").get("page_unit") is True


def test_default_never_passes_page_unit(monkeypatch):
    assert "page_unit" not in _run(monkeypatch, None)
    assert "page_unit" not in _run(monkeypatch, "0")


def test_block_media_env_passes_resource_types(monkeypatch):
    # 子資源攔除表態（Ed 12-21 准）：env=1 才傳，清單＝圖片/字型/影音。
    assert _run(monkeypatch, "1", block_env="1").get(
        "block_resource_types") == ("Image", "Font", "Media")


def test_default_never_passes_block_resource_types(monkeypatch):
    assert "block_resource_types" not in _run(monkeypatch, "1", None)
    assert "block_resource_types" not in _run(monkeypatch, "1", "0")
