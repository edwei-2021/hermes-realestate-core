"""口徑加載（REBUILD-PLAN §3.5／SPEC-CALIBERS）＋ Ed 掃瞄器（C4）。

口徑數字只准出現在 reg/calibers/*.yaml；任務模組內嵌數字＝違規。
floors 等區間欄位載入後轉 tuple（可比較、可 hash）。
"""
from __future__ import annotations

import ast
import pathlib
import re

import yaml

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_TUPLE_FIELDS = {"floors"}


def _conv(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            v2 = _conv(v)
            if k in _TUPLE_FIELDS and isinstance(v2, list):
                v2 = tuple(v2)
            out[k] = v2
        return out
    if isinstance(obj, list):
        return [_conv(v) for v in obj]
    return obj


_TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")


def load(task_id: str) -> dict:
    if not isinstance(task_id, str) or not _TASK_ID_RE.match(task_id or ""):
        raise KeyError(f"illegal task_id {task_id!r} (path-safe [A-Za-z0-9_-] only)")
    p = _ROOT / "reg" / "calibers" / f"{task_id}.yaml"
    if not p.exists():
        raise KeyError(f"caliber not registered for task '{task_id}' (R7: 口徑未登錄)")
    return _conv(yaml.safe_load(p.read_text(encoding="utf-8")) or {})


def audit_module(dotted: str) -> list:
    """Ed 掃瞄器：回傳任務模組內嵌的字面數字（口徑外流）。空清單＝乾淨。"""
    import importlib

    mod = importlib.import_module(dotted)
    if not mod.__file__:
        raise ValueError(f"{dotted} 不是檔案模組，無法稽核")
    src = pathlib.Path(mod.__file__).read_text(encoding="utf-8")
    hits = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
                and not isinstance(node.value, bool):
            hits.append((node.lineno, node.value))
    return hits