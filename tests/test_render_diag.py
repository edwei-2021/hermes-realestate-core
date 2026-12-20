"""Offline contract checks for the upper-owned collector and close path."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from realestate.render_diag import DiagnosticCollector
from realestate import managed_browser


def event(secret="fixture-secret"):
    return {"version": 1, "method": "Runtime.consoleAPICalled",
            "session_id": "s", "target_id": "t", "context_id": "l4-render",
            "timestamp_s": 1.0, "params": {"type": "error", "args":
                                              [{"value": secret}]}}


class CollectorTests(unittest.TestCase):
    def test_keyed_dom_fingerprint_detects_value_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = DiagnosticCollector(Path(tmp) / "diag", selector=".card",
                                    fingerprint_key=b"stable-task-key")
            base = {"selector_hits": 1, "script_count": 1,
                    "candidates": [{"path": ["html", "div"],
                                    "attrs": ["class"],
                                    "tokens": ["old-class"]}]}
            c.record_dom(base)
            first = c.dom["candidates"][0]["fingerprint"]
            base["candidates"][0]["tokens"] = ["new-class"]
            c.record_dom(base)
            self.assertNotEqual(first, c.dom["candidates"][0]["fingerprint"])
            self.assertEqual(c.dom["candidates"][0]["attrs"], ["class"])

    def test_default_is_bounded_and_does_not_persist_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = DiagnosticCollector(Path(tmp) / "diag", selector=".card",
                                    max_events=1)
            c.bind("l4-render")
            c.offer_nowait(event())
            c.offer_nowait(event())
            c.record_dom({"selector_hits": 0, "script_count": 1,
                          "candidates": [{"path": ["html", "div"],
                                          "attrs": ["class"],
                                          "tokens": ["fixture-secret"]}]})
            result = c.flush({"incomplete": False})
            data = result.read_text()
            self.assertNotIn("fixture-secret", data)
            self.assertIn('"dropped":1', data)
            self.assertTrue(json.loads(data.splitlines()[0])["incomplete"])

    def test_explicit_raw_is_separate_and_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = DiagnosticCollector(Path(tmp) / "diag", selector=".card",
                                    raw_dir=Path(tmp) / "raw")
            c.bind("l4-render")
            c.offer_nowait(event())
            c.record_dom({"selector_hits": 1, "script_count": 0,
                          "candidates": []})
            c.record_html({"prefix": "fixture-secret" + "界" * 30000,
                           "truncated": False})
            public = c.flush({"incomplete": False})
            private = next((Path(tmp) / "raw").glob("*.jsonl"))
            self.assertNotIn("fixture-secret", public.read_text())
            self.assertIn("fixture-secret", private.read_text())
            self.assertEqual(private.stat().st_mode & 0o777, 0o600)
            raw_html = [json.loads(line)["value"] for line in
                        private.read_text().splitlines()
                        if json.loads(line)["kind"] == "raw_html"][0]
            self.assertLessEqual(len(raw_html["fragment"].encode()), 65536)
            self.assertTrue(raw_html["truncated"])

    def test_raw_flush_registers_for_seven_day_watch(self):
        # U3（Ed 12-20 裁決）：raw 產物必須登記，供開機看門狗追蹤七日未用。
        import os
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp) / "reg" / "raw_evidence.jsonl"
            with patch.dict(os.environ, {"RAW_EVIDENCE_REGISTRY": str(reg)}):
                c = DiagnosticCollector(Path(tmp) / "diag", selector=".card",
                                        raw_dir=Path(tmp) / "raw")
                c.bind("l4-render")
                c.record_dom({"selector_hits": 0, "script_count": 0,
                              "candidates": []})
                c.flush({"incomplete": False})
                row = json.loads(reg.read_text().splitlines()[0])
                self.assertEqual(row["dir"], str(Path(tmp) / "raw"))
                self.assertTrue(Path(row["artifact"]).is_file())
                # 非 raw 模式不得登記。
                c2 = DiagnosticCollector(Path(tmp) / "diag2", selector=".c")
                c2.bind("l4-render")
                c2.record_dom({"selector_hits": 0, "script_count": 0,
                               "candidates": []})
                c2.flush({"incomplete": False})
                self.assertEqual(len(reg.read_text().splitlines()), 1)

    def test_navigation_failure_closes_and_flushes(self):
        class AnyArg:
            def __init__(self, *args, **kwargs): pass
        class Proxy:
            def __init__(self, *_): pass
            async def start(self, **kw): return 1234
            async def close(self): pass
        class Browser:
            closed = False
            @classmethod
            async def launch(cls, *args, **kwargs): return cls()
            async def new_context(self, _): pass
            async def new_page(self, _): return {"targetId": "t"}
            async def navigate(self, *_ , **kw): return {"errorText": "injected"}
            async def close(self): self.closed = True
            def diagnostic_status(self): return {"incomplete": False}
        with tempfile.TemporaryDirectory() as tmp:
            c = DiagnosticCollector(Path(tmp) / "diag", selector=".card")
            fake = (AnyArg, Browser, AnyArg, AnyArg, Proxy, AnyArg)
            with patch.object(managed_browser, "_load_sidecar", return_value=fake):
                with self.assertRaisesRegex(RuntimeError, "browser_nav_error"):
                    asyncio.run(managed_browser._render_one(
                        "http://127.0.0.1/x", js=None, wait_js=None,
                        settle_s=0, timeout_s=1, user_agent=None,
                        executable="unused", diagnostic_sink=c))
            output = next((Path(tmp) / "diag").glob("*.jsonl"))
            self.assertTrue(json.loads(output.read_text().splitlines()[0])["incomplete"])
            c2 = DiagnosticCollector(Path(tmp) / "diag2", selector=".card")
            with patch.object(managed_browser, "_load_sidecar", return_value=fake):
                with patch.object(c2, "flush", side_effect=PermissionError("no output")):
                    with self.assertRaisesRegex(RuntimeError, "browser_nav_error"):
                        asyncio.run(managed_browser._render_one(
                            "http://127.0.0.1/x", js=None, wait_js=None,
                            settle_s=0, timeout_s=1, user_agent=None,
                            executable="unused", diagnostic_sink=c2))

    def test_dom_probe_failure_does_not_break_successful_render(self):
        class AnyArg:
            def __init__(self, *args, **kwargs): pass
        class Proxy:
            def __init__(self, *_): pass
            async def start(self, **kw): return 1234
            async def close(self): pass
        class Browser:
            @classmethod
            async def launch(cls, *args, **kwargs): return cls()
            async def new_context(self, _): pass
            async def new_page(self, _): return {"targetId": "t"}
            async def navigate(self, *args, **kwargs): return {}
            async def evaluate(self, _, expression):
                if "querySelectorAll" in expression:
                    raise RuntimeError("injected probe failure")
                return 5
            async def close(self): pass
            def diagnostic_status(self): return {"incomplete": False}
        with tempfile.TemporaryDirectory() as tmp:
            c = DiagnosticCollector(Path(tmp) / "diag", selector=".card")
            fake = (AnyArg, Browser, AnyArg, AnyArg, Proxy, AnyArg)
            with patch.object(managed_browser, "_load_sidecar", return_value=fake):
                value = asyncio.run(managed_browser._render_one(
                    "http://127.0.0.1/x", js="5", wait_js=None,
                    settle_s=0, timeout_s=1, user_agent=None,
                    executable="unused", diagnostic_sink=c))
            self.assertEqual(value, 5)
            output = next((Path(tmp) / "diag").glob("*.jsonl"))
            self.assertIn("dom_probe_failed", output.read_text())


if __name__ == "__main__":
    unittest.main()
