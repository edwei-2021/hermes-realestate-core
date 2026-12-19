"""報告層（SPEC-ARCH §3）。

C9：報告條目一律用永久識別號（591 完整掛牌代碼∕實價案號），禁流水號。
lowball∕segment_median 住在 common.calc，此處同名再匯出保持呼叫面。
"""
from __future__ import annotations

from ..calc import lowball_select, segment_median  # noqa: F401  (呼叫面穩定)


def render(kind: str, rows) -> str:
    """渲染報告：列名以永久識別號排序，絕不產生流水號。"""
    lines = [f"[{kind}] 報告（条目以永久識別號列示）"]
    for r in sorted(rows, key=lambda x: str(x.get("pk", ""))):
        seg = f" {r['seg']}" if r.get("seg") else ""
        lines.append(f"- {r.get('pk')}{seg}: {r.get('type', '')} "
                     f"{r.get('ping', '')}坪 總價{r.get('price', '')} "
                     f"單價{r.get('ppp', '')}")
    return "\n".join(lines)
