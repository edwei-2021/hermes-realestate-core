"""Offline lifecycle regression: proxy closes even when Chromium launch fails."""
import asyncio

from realestate import managed_browser


def test_launch_failure_closes_authenticated_proxy(monkeypatch):
    events = []

    class Governor:
        def __init__(self, socket_path):
            pass

    class Proxy:
        def __init__(self, gov, registry):
            pass

        async def start(self, *, port):
            events.append("proxy_started")
            return 13000

        async def close(self):
            events.append("proxy_closed")

    class Browser:
        @classmethod
        async def launch(cls, *args, **kwargs):
            raise RuntimeError("CDP unavailable")

    monkeypatch.setattr(managed_browser, "_load_sidecar",
                        lambda: (lambda ledger: ledger, Browser, Governor,
                                 lambda gov: gov, Proxy, lambda: object()))
    try:
        asyncio.run(managed_browser._render_one(
            "https://example.test", js=None, wait_js=None,
            settle_s=0, timeout_s=1, user_agent=None, executable="chromium"))
    except RuntimeError as exc:
        assert "CDP unavailable" in str(exc)
    else:
        raise AssertionError("launch failure was swallowed")
    assert events == ["proxy_started", "proxy_closed"]
