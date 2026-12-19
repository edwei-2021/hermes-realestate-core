"""任務註冊表（L2 SPEC-REGISTRY 對應）＋死路徑閘（C10：RegistryError 帶碼）.

validate() 檢查：cron 五欄可解析且值域合法、deliver 平台在核准清單、
script 非空副檔名正確、名稱不重複。腳本檔案存在性屬部署器（cron installer）
的閘，不在載入層——本 kit 內無真實腳本。
"""
from __future__ import annotations

import pathlib
import re

import yaml

_PLATFORMS = {"telegram", "line"}
_CRON_RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


class RegistryError(Exception):
    def __init__(self, code: str, msg: str = ""):
        super().__init__(f"{code}: {msg}" if msg else code)
        self.code = code


class Entry:
    def __init__(self, name: str, cfg: dict):
        self.name = name
        self.script = cfg.get("script", "")
        self.cron = cfg.get("cron", "")
        self.deliver = cfg.get("deliver", "")
        self.kind = cfg.get("kind", "task")


class Registry:
    def __init__(self, tasks: dict):
        self._tasks = tasks

    def entry(self, name: str) -> Entry:
        if name not in self._tasks:
            raise RegistryError("unknown_task", name)
        return Entry(name, self._tasks[name] or {})

    def names(self):
        return list(self._tasks)

    def validate(self) -> None:
        for name, cfg in self._tasks.items():
            cfg = cfg or {}
            if not _NAME_RE.match(name):
                raise RegistryError("bad_name", name)
            self._check_cron(name, cfg.get("cron", ""))
            deliver = cfg.get("deliver", "")
            if ":" not in deliver or deliver.split(":", 1)[0] not in _PLATFORMS:
                raise RegistryError("bad_platform", f"{name}: deliver={deliver!r}")
            script = cfg.get("script", "")
            if not isinstance(script, str) or not script.endswith((".py", ".sh")):
                raise RegistryError("bad_script", f"{name}: script={script!r}")

    @staticmethod
    def _check_cron(name: str, cron: str) -> None:
        fields = str(cron).split()
        if len(fields) != 5:
            raise RegistryError("bad_cron", f"{name}: {cron!r} 非五欄")
        for f, (lo, hi) in zip(fields, _CRON_RANGES):
            for part in f.split(","):
                base = part.split("/")[0]
                if base == "*":
                    continue
                span = base.split("-")
                try:
                    vals = [int(x) for x in span]
                except ValueError:
                    raise RegistryError("bad_cron", f"{name}: {cron!r}") from None
                if len(vals) == 2 and vals[0] > vals[1]:
                    raise RegistryError("bad_cron", f"{name}: {cron!r}")
                if any(v < lo or v > hi for v in vals):
                    raise RegistryError("bad_cron", f"{name}: {cron!r}")


def load(path) -> Registry:
    p = pathlib.Path(path)
    if not p.is_absolute():
        p = pathlib.Path(__file__).resolve().parents[1] / p
    if not p.exists():
        raise RegistryError("registry_not_found", str(p))
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return Registry(data.get("tasks", data))
