"""L4 must not publish a successful render after L0 page-close failure."""
import asyncio

import pytest

from realestate import managed_browser as subject


class _Proxy:
    def __init__(self, *_):
        pass

    async def start(self, port=0):
        return 12345

    async def close(self):
        pass


class _Browser:
    @classmethod
    async def launch(cls, *_args, **_kwargs):
        return cls()

    async def new_context(self, _):
        pass

    async def new_page(self, _):
        return {"targetId": "tab"}

    async def navigate(self, *_args, **_kwargs):
        return {}

    async def evaluate(self, *_args, **_kwargs):
        return [{"id": "row"}]

    async def close(self):
        # L0 records a close failure as status; its close() returns normally.
        pass

    def diagnostic_status(self):
        return {"page_degraded": True}


def test_page_degraded_turns_successful_dom_into_source_failure(monkeypatch):
    class _OneArg:
        def __init__(self, *_):
            pass

    monkeypatch.setattr(subject, "_load_sidecar", lambda: (
        _OneArg, _Browser, _OneArg, _OneArg, _Proxy, _OneArg))
    with pytest.raises(RuntimeError, match="browser_page_accounting_degraded"):
        asyncio.run(subject._render_one(
            "https://fixture.test/page", js="1", wait_js=None, settle_s=0,
            timeout_s=1, user_agent=None, executable="synthetic"))
