"""Upper-owned, opt-in evidence for one governed browser render.

L0 only forwards bounded CDP events. This module decides what to keep and
never writes page data to the L0 trace or the shared L1 database.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path


DOM_EXPRESSION = r"""(() => {
  const selector = __SELECTOR__;
  const nodes = Array.from(document.querySelectorAll(selector)).slice(0, 32);
  const shape = (node) => ({
    path: Array.from((function* () {
      for (let n = node, i = 0; n && i < 6; n = n.parentElement, i++)
        yield n.tagName.toLowerCase();
    })()).reverse(),
    attrs: Array.from(node.attributes, a => a.name).sort().slice(0, 16),
    tokens: [node.id, ...node.classList].filter(Boolean).slice(0, 16),
  });
  return {selector_hits: document.querySelectorAll(selector).length,
          script_count: document.scripts.length,
          candidates: nodes.map(shape)};
})()"""
HTML_EXPRESSION = """(() => { const html = document.documentElement?.outerHTML || '';
  return {prefix: html.slice(0, 65536), truncated: html.length > 65536}; })()"""


class DiagnosticCollector:
    """Synchronous bounded sink; flush only after the managed browser closes.

    Supply a task-owned directory. Raw mode needs a separate restricted
    directory and a deliberate caller decision; it never turns on implicitly.
    """

    def __init__(self, out_dir: str | Path, *, selector: str,
                 raw_dir: str | Path | None = None,
                 fingerprint_key: bytes | None = None,
                 max_events: int = 300, max_bytes: int = 1024 * 1024):
        if max_events < 1 or max_bytes < 1 or not selector:
            raise ValueError("invalid diagnostic limits or selector")
        self.out_dir = Path(out_dir)
        self.raw_dir = Path(raw_dir) if raw_dir is not None else None
        if self.raw_dir is not None and self.raw_dir.resolve() == self.out_dir.resolve():
            raise ValueError("raw evidence needs a separate directory")
        self.selector = selector
        self.key = fingerprint_key
        self.max_events, self.max_bytes = max_events, max_bytes
        self.context_id: str | None = None
        self.events: list[dict] = []
        self.raw_events: list[dict] = []
        self.used_bytes = 0
        self.dropped = 0
        self.errors: list[str] = []
        self.dom: dict | None = None
        self._flushed = False

    def bind(self, context_id: str) -> None:
        if self.context_id is not None:
            raise RuntimeError("collector belongs to one render")
        self.context_id = context_id

    def offer_nowait(self, envelope: dict) -> None:
        """Called by L0's CDP reader: CPU/memory only, no I/O or await."""
        if envelope.get("context_id") != self.context_id or self.context_id is None:
            return
        # A size limit applies to the complete transport payload, even when
        # default mode records only a field-name/position summary.
        encoded = json.dumps(envelope, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8")
        if (len(self.events) >= self.max_events or
                self.used_bytes + len(encoded) > self.max_bytes):
            self.dropped += 1
            return
        self.used_bytes += len(encoded)
        params = envelope.get("params") or {}
        details = params.get("exceptionDetails") or {}
        record = {k: envelope.get(k) for k in
                  ("version", "method", "session_id", "target_id",
                   "context_id", "timestamp_s")}
        record["level"] = params.get("type") or (params.get("entry") or {}).get("level")
        record["line"] = details.get("lineNumber")
        record["column"] = details.get("columnNumber")
        # No URL, text, JS value, headers, cookie or DOM token in default mode.
        self.events.append(record)
        if self.raw_dir is not None:
            self.raw_events.append(envelope)

    def dom_expression(self) -> str:
        return DOM_EXPRESSION.replace("__SELECTOR__", json.dumps(self.selector))

    def record_dom(self, result: object) -> None:
        if not isinstance(result, dict):
            self.errors.append("dom_shape_invalid")
            return
        candidates = []
        for node in result.get("candidates", [])[:32]:
            item = {"path": node.get("path", [])[:6],
                    "attrs": node.get("attrs", [])[:16],
                    "token_count": len(node.get("tokens", [])[:16])}
            if self.key is not None:
                tokens = node.get("tokens", [])[:16]
                item["fingerprint"] = hmac.new(
                    self.key, json.dumps(tokens, ensure_ascii=False).encode(),
                    hashlib.sha256).hexdigest()[:24]
            candidates.append(item)
        self.dom = {"selector_hits": result.get("selector_hits"),
                    "script_count": result.get("script_count"),
                    "candidates": candidates}
        if self.raw_dir is not None:
            self._raw_dom = result

    def record_html(self, result: object) -> None:
        """Keep at most 64KiB UTF-8 in the explicit upper raw artifact."""
        if self.raw_dir is None:
            raise RuntimeError("HTML capture requires explicit raw mode")
        if not isinstance(result, dict) or not isinstance(result.get("prefix"), str):
            self.errors.append("html_shape_invalid")
            return
        value = result["prefix"].encode("utf-8")
        fragment = value[:65536].decode("utf-8", errors="ignore")
        self._raw_html = {"fragment": fragment,
                          "truncated": bool(result.get("truncated") or
                                            len(value) > 65536),
                          "fragment_sha256": hashlib.sha256(
                              fragment.encode("utf-8")).hexdigest()}

    def fail(self, reason: str) -> None:
        # Do not persist exception text: it can contain URLs or page secrets.
        self.errors.append(reason)

    @staticmethod
    def _write_private(path: Path, rows: list[dict]) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.parent.stat().st_mode & 0o077:
            raise PermissionError(f"diagnostic directory is not private: {path.parent}")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            for row in rows:
                fp.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")

    def flush(self, transport_status: dict | None) -> Path:
        """Write a sanitized artifact and optional separate raw artifact."""
        if self._flushed:
            raise RuntimeError("collector flushed twice")
        self._flushed = True
        status = transport_status or {}
        incomplete = bool(self.dropped or self.errors or
                          status.get("incomplete") or self.dom is None)
        stamp = f"{time.time_ns()}_{os.getpid()}"
        path = self.out_dir / f"render_{stamp}.jsonl"
        header = {"kind": "summary", "incomplete": incomplete,
                  "dropped": self.dropped, "errors": self.errors,
                  "transport": status, "dom": self.dom,
                  "event_count": len(self.events)}
        self._write_private(path, [header] +
                            [{"kind": "event", **row} for row in self.events])
        if self.raw_dir is not None:
            raw = self.raw_dir / f"render_{stamp}.jsonl"
            self._write_private(raw, [{"kind": "raw_event", **row}
                                      for row in self.raw_events] +
                                [{"kind": "raw_dom", "value":
                                  getattr(self, "_raw_dom", None)},
                                 {"kind": "raw_html", "value":
                                  getattr(self, "_raw_html", None)}])
            self._register_raw(raw)
        return path

    def _register_raw(self, raw: Path) -> None:
        """U3（Ed 12-20 裁決）：raw 產物登記給七天看門狗；登記失敗不影響
        渲染（治理是旁路），但吞的必須是 IO 類，邏輯錯照常抛。"""
        reg = Path(os.environ.get(
            "RAW_EVIDENCE_REGISTRY",
            os.path.expanduser("~/.hermes/data/raw_evidence.jsonl")))
        try:
            reg.parent.mkdir(parents=True, exist_ok=True)
            with open(reg, "a", encoding="utf-8") as fp:
                fp.write(json.dumps(
                    {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                     "dir": str(self.raw_dir), "artifact": str(raw)},
                    ensure_ascii=False) + "\n")
        except OSError:
            pass
