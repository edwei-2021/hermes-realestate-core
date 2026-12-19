"""任務註冊表（L2 SPEC-REGISTRY 對應）＋死路徑閘（C10：RegistryError 帶碼）.

validate() 檢查順序（每條獨立錯誤碼，覆核 12-19 P1-6）：
bad_name → bad_cron → bad_platform → bad_script（副檔名）→ dead_script
（腳本檔在 base_dir 下必須存在）。存在性檢查屬載入層而非只靠部署器：
「副檔名對的鬼腳本」在激活前就必须擋下（12-14 孤兒檔教訓）。
交付路由目標的存在性屬部署期 L3 routing 配置，見部署閘文件。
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
    def __init__(self, tasks: dict, base_dir=None):
        self._tasks = tasks
        self._base = (pathlib.Path(base_dir) if base_dir is not None
                      else pathlib.Path(__file__).resolve().parents[1])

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
            if not (self._base / script).exists():
                raise RegistryError("dead_script", f"{name}: {script} 不存在")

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
