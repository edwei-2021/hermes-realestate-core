"""L4→L0 受管瀏覽器客戶端（政策：hermes-egressd policy/buckets.yaml §瀏覽器出口紀律）。

所有渲染請求必經 egressd sidecar：ManagedBrowser＋AuthenticatedProxy＋
PairingLedger——速率∕熔斷∕每日額度與 HTTP 出口同桶（政策紀律 2），
程式結束前必經 close() 就地結算（紀律 3）。

fail-closed 鐵則：依賴缺失∕憑證未配∕閘道不可達時一律拋
RuntimeError("browser_egress_unavailable…") 由調用端源隔離，
**絕不降級回裸 playwright 直連**（紀律 1：直接 launch＝繞道，政策禁止）。

相依解析：環境變數 HERMES_EGRESSD_REPO 指向 hermes-egressd checkout
（執行入口 live_round∕matrix 開機注入）；websockets∕playwright（取
chromium 執行檔路徑用）由執行直譯器提供。
"""
from __future__ import annotations

import asyncio
import os
import sys


def _unavailable(why: str) -> RuntimeError:
    return RuntimeError(f"browser_egress_unavailable: {why}")


def _load_sidecar():
    """載入 L0 sidecar 模組；任何缺件＝不可用（不降級）。"""
    repo = os.environ.get("HERMES_EGRESSD_REPO")
    if not repo:
        raise _unavailable("HERMES_EGRESSD_REPO 未設定（fail-closed，不直連）")
    if repo not in sys.path:
        sys.path.insert(0, repo)
    try:
        from egressd_sidecar.browser_gate import BrowserGate
        from egressd_sidecar.cdp import ManagedBrowser
        from egressd_sidecar.governor import UnixGovernor
        from egressd_sidecar.ledger import PairingLedger
        from egressd_sidecar.proxy import AuthenticatedProxy, SessionRegistry
    except ImportError as e:                     # noqa: BLE001 — 意圖：收斂為不可用
        raise _unavailable(f"sidecar 相依缺失：{e}") from e
    return (BrowserGate, ManagedBrowser, UnixGovernor, PairingLedger,
            AuthenticatedProxy, SessionRegistry)


def _chromium_exe() -> str:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            return p.chromium.executable_path
    except Exception as e:                       # noqa: BLE001 — 同上
        raise _unavailable(f"chromium 路徑解析失敗：{e}") from e


async def _render_one(url: str, *, js: str | None, wait_js: str | None,
                      settle_s: float, timeout_s: float,
                      user_agent: str | None, executable: str) -> object:
    (BrowserGate, ManagedBrowser, UnixGovernor, PairingLedger,
     AuthenticatedProxy, SessionRegistry) = _load_sidecar()
    sock = os.environ.get("EGRESSD_SOCK",
                          "/run/user/1000/hermes-egressd/egressd.sock")
    exe = executable
    gov = UnixGovernor(sock)
    registry = SessionRegistry()
    proxy = AuthenticatedProxy(gov, registry)
    px_port = await proxy.start(port=0)          # loopback only（SPEC §13）
    ledger = PairingLedger(gov)
    args = [f"--user-agent={user_agent}"] if user_agent else []
    mb = await ManagedBrowser.launch(BrowserGate(ledger), registry, px_port,
                                     executable=exe, extra_args=args)
    try:
        await mb.new_context("l4-render")
        tid = (await mb.new_page("l4-render"))["targetId"]
        r = await mb.navigate(tid, url, timeout=timeout_s)
        if r.get("errorText"):                   # 導航失敗＝錯，不吞成空結果
            raise RuntimeError(f"browser_nav_error: {r['errorText']} for {url}")
        if wait_js:                              # 輪詢等渲染完成；逾時＝空頁路徑
            deadline = asyncio.get_running_loop().time() + 15.0
            while asyncio.get_running_loop().time() < deadline:
                if await mb.evaluate(tid, wait_js):
                    break
                await asyncio.sleep(0.5)
        await asyncio.sleep(settle_s)
        return await mb.evaluate(tid, js) if js else None
    finally:
        # 紀律 3：close 就地結算在途請求（12-20 實測：未收尾→violations 誤記）
        await mb.close()
        await proxy.close()


def render(url: str, *, js: str | None = None, wait_js: str | None = None,
           settle_s: float = 1.0, timeout_s: float = 45.0,
           user_agent: str | None = None) -> object:
    """同步入口：受管瀏覽器開頁→等渲染→取回 js 表達式結果（JSON 可序列化）。

    同步∕非同步混用注意：內部 asyncio.run，不得在已運行的 event loop 中調用
    （掃描∕矩陣調度端均同步執行，屬合法使用情境）。playwright Sync API 同理
    不得在 loop 內呼叫 → chromium 路徑必須在同步側先解析再進 loop（12-20 實測）。
    """
    return asyncio.run(_render_one(url, js=js, wait_js=wait_js,
                                   settle_s=settle_s, timeout_s=timeout_s,
                                   user_agent=user_agent,
                                   executable=_chromium_exe()))
