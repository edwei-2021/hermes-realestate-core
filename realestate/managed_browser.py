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

from .render_diag import DiagnosticCollector, HTML_EXPRESSION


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
                      user_agent: str | None, executable: str,
                      diagnostic_sink: DiagnosticCollector | None = None) -> object:
    (BrowserGate, ManagedBrowser, UnixGovernor, PairingLedger,
     AuthenticatedProxy, SessionRegistry) = _load_sidecar()
    sock = os.environ.get("EGRESSD_SOCK",
                          "/run/user/1000/hermes-egressd/egressd.sock")
    exe = executable
    gov = UnixGovernor(sock)
    registry = SessionRegistry()
    proxy = AuthenticatedProxy(gov, registry)
    px_port = await proxy.start(port=0)          # loopback only（SPEC §13）
    mb = None
    try:
        ledger = PairingLedger(gov)
        args = [f"--user-agent={user_agent}"] if user_agent else []
        kwargs: dict = ({"on_event": diagnostic_sink.offer_nowait}
                        if diagnostic_sink is not None else {})
        # G2′ 頁次灰度（Ed 12-21）：EGRESSD_PAGE_UNIT=1 → sidecar 以頁次模式跑。
        # 計價閘門的正典在 L0（桶 unit: page）；此位只是客戶端表態——未表態時
        # 桶即便切了頁次，sidecar 仍按逐請求領證（R3 雙閘，探測實證 phases 空）。
        if os.environ.get("EGRESSD_PAGE_UNIT") == "1":
            kwargs["page_unit"] = True
        # 子資源攔除（Ed 12-21 准）：EGRESSD_BLOCK_MEDIA=1 → 圖片/字型/影音
        # 在攔截最前段就地拒絕，不出門、不領證、不計費。資料抽取不需要圖；
        # 順帶把灰度殘留的 child 槽 deny 歸零。預設未表態＝行為逐位元組不變。
        if os.environ.get("EGRESSD_BLOCK_MEDIA") == "1":
            kwargs["block_resource_types"] = ("Image", "Font", "Media")
        mb = await ManagedBrowser.launch(BrowserGate(ledger), registry, px_port,
                                         executable=exe, extra_args=args, **kwargs)
        await mb.new_context("l4-render")
        if diagnostic_sink is not None:
            diagnostic_sink.bind("l4-render")
        tid = (await mb.new_page("l4-render"))["targetId"]
        r = await mb.navigate(tid, url, timeout=timeout_s)
        if r.get("errorText"):               # 導航失敗＝錯，不吞成空結果
            raise RuntimeError(f"browser_nav_error: {r['errorText']} for {url}")
        if wait_js:
            deadline = asyncio.get_running_loop().time() + 15.0
            while asyncio.get_running_loop().time() < deadline:
                if await mb.evaluate(tid, wait_js):
                    break
                await asyncio.sleep(0.5)
        await asyncio.sleep(settle_s)
        result = await mb.evaluate(tid, js) if js else None
        if diagnostic_sink is not None:
            try:
                diagnostic_sink.record_dom(await mb.evaluate(
                    tid, diagnostic_sink.dom_expression()))
            except Exception:
                # Diagnostics are evidence; a broken probe cannot turn an
                # otherwise successful governed render into a source failure.
                diagnostic_sink.fail("dom_probe_failed")
            if diagnostic_sink.raw_dir is not None:
                try:
                    diagnostic_sink.record_html(await mb.evaluate(
                        tid, HTML_EXPRESSION))
                except Exception:
                    diagnostic_sink.fail("raw_html_probe_failed")
        return result
    except BaseException as exc:
        if diagnostic_sink is not None:
            diagnostic_sink.fail(type(exc).__name__)
        raise
    finally:
        primary_error = sys.exc_info()[1]
        cleanup_errors = []
        try:
            if mb is not None:
                await mb.close()
                # A failed page close is logged by L0 and returned as transport
                # status. Do not publish a scan as complete with unresolved
                # page accounting, even when DOM extraction succeeded.
                if (primary_error is None
                        and mb.diagnostic_status().get("page_degraded")):
                    cleanup_errors.append(RuntimeError(
                        "browser_page_accounting_degraded"))
        except BaseException as exc:
            cleanup_errors.append(exc)
            if diagnostic_sink is not None:
                diagnostic_sink.fail("browser_close_failed")
        try:
            if diagnostic_sink is not None:
                diagnostic_sink.flush(
                    mb.diagnostic_status() if mb is not None else
                    {"incomplete": True, "launch_failed": True})
        except BaseException as exc:
            cleanup_errors.append(exc)
        try:
            await proxy.close()
        except BaseException as exc:
            cleanup_errors.append(exc)
        # Preserve the source/navigation failure. A cleanup failure is raised
        # only when there was no earlier failure to preserve.
        if primary_error is None and cleanup_errors:
            raise cleanup_errors[0]


def render(url: str, *, js: str | None = None, wait_js: str | None = None,
           settle_s: float = 1.0, timeout_s: float = 45.0,
           user_agent: str | None = None,
           diagnostic_sink: DiagnosticCollector | None = None) -> object:
    """同步入口：受管瀏覽器開頁→等渲染→取回 js 表達式結果（JSON 可序列化）。

    同步∕非同步混用注意：內部 asyncio.run，不得在已運行的 event loop 中調用
    （掃描∕矩陣調度端均同步執行，屬合法使用情境）。playwright Sync API 同理
    不得在 loop 內呼叫 → chromium 路徑必須在同步側先解析再進 loop（12-20 實測）。
    """
    return asyncio.run(_render_one(url, js=js, wait_js=wait_js,
                                   settle_s=settle_s, timeout_s=timeout_s,
                                   user_agent=user_agent,
                                   executable=_chromium_exe(),
                                   diagnostic_sink=diagnostic_sink))
