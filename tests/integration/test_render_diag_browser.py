"""Run L4 -> pinned L0 -> real Chromium -> L4 artifact on loopback only."""
import importlib.util
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from realestate.managed_browser import render
from realestate.render_diag import DiagnosticCollector


class Site(BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def do_GET(self):
        body = (b'<html><body><div class="card"></div><script>'
                b'console.error("fixture-secret");'
                b'throw new Error("fixture-secret")</script></body></html>')
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_governed_render_to_upper_artifact(tmp_path, monkeypatch):
    repo = Path(os.environ["HERMES_EGRESSD_REPO"])
    # Load the pinned repository's already maintained daemon fixture under a
    # unique name, without importing or changing L0 application code.
    spec = importlib.util.spec_from_file_location(
        "pinned_l0_fixtures", repo / "tests" / "conftest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    daemon = module.DaemonCtl(tmp_path, policy=module.base_policy(), name="diag")
    site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    worker = threading.Thread(target=site.serve_forever, daemon=True)
    worker.start()
    monkeypatch.setenv("EGRESSD_SOCK", daemon.sock)
    trace_path = tmp_path / "l0-trace.jsonl"
    monkeypatch.setenv("EGRESSD_CDP_TRACE", str(trace_path))
    out = tmp_path / "private-diag"
    collector = DiagnosticCollector(out, selector=".card")
    try:
        value = render(f"http://127.0.0.1:{site.server_address[1]}/diag",
                       js="document.querySelectorAll('.card').length",
                       settle_s=0.5, diagnostic_sink=collector)
        assert value == 1
        artifact = next(out.glob("*.jsonl"))
        data = artifact.read_text()
        header = json.loads(data.splitlines()[0])
        methods = {json.loads(row).get("method") for row in
                   data.splitlines()[1:]}
        assert header["dom"]["selector_hits"] == 1
        assert header["incomplete"] is False, header
        assert {"Runtime.exceptionThrown", "Runtime.consoleAPICalled",
                "Page.loadEventFired"} <= methods, methods
        assert "fixture-secret" not in data
        if trace_path.exists():
            assert "fixture-secret" not in trace_path.read_text()
        from egressd_sidecar.governor import UnixGovernor
        from egressd_sidecar.ledger import PairingLedger
        # ManagedBrowser.close() already settled permits. Count by daemon
        # state; additional background browser requests are also governed.
        import asyncio
        async def check():
            gov = UnixGovernor(daemon.sock)
            st = await gov._rpc("state", {"bucket": "fixture"}, 15)
            assert st["counters"]["acquired"] == st["counters"]["completed"]
        asyncio.run(check())
    finally:
        site.shutdown()
        site.server_close()
        daemon.stop()
