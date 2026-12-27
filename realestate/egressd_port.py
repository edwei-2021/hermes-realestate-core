"""L0 egressd 的 FetchPort 實作（SPEC §0-B2：端口由核准 EgressClient 實作）。

紀律：
- 唯一出口是 `EgressClient`（未經領證物理上不外出）；本模組不自帶 requests。
- 下層例外分類（SPEC §7）轉成本層的 `FetchError` 時，**分類疊加、原因不改寫**
  （§17.1 勘誤）：code∕detail∕retry_after 原样保留在 .code∕str(exc)。
- `EgressAcquireUncertain` 絕不在本層自動重試（可能已扣額度，L0 紀律）。
"""
from __future__ import annotations

import time

MAX_WAIT_S = 90.0   # 遵從閘道等待指示的累计上限；超時才記 FetchError（partial）


class FetchError(Exception):
    """本層抓取失敗：type 名稱為 `FetchError` 且帶 .source（scan 的隔離判別）。"""

    def __init__(self, source: str, cause: Exception):
        self.source = source
        self.code = getattr(cause, "code", None) or type(cause).__name__
        self.retry_after_s = getattr(cause, "retry_after_s", None)
        detail = str(cause) or type(cause).__name__
        super().__init__(f"{self.code}:{detail}" if self.code not in detail else detail)


class EgressdPort:
    """EgressdPort(client, source):client 為 egressd_client.EgressClient（注入）。"""

    def __init__(self, client, source: str = "egressd"):
        self.client = client
        self.source = source

    def get(self, url: str, **kw):
        return self._call("get", url, **kw)

    def post(self, url: str, **kw):
        return self._call("post", url, **kw)

    def _call(self, verb: str, url: str, **kw):
        """回 requests.Response；任何 L0∕網路∕HTTP≥400 失敗 → FetchError
        （下層 code∕明細原样保留，§17.1）。

        RETRY_AFTER（閘道說「等 N 秒」）＝L0 協定的一部分：照指示等待後
        重試，累计不超過 MAX_WAIT_S；`EgressAcquireUncertain` 一律不重試
        （可能已扣額度，紀律不变）。
        """
        deadline = time.monotonic() + MAX_WAIT_S
        while True:
            try:
                resp = getattr(self.client, verb)(url, **kw)
                break
            except Exception as e:  # noqa: BLE001 —— 全收後按 §17.1 疊加轉譯
                if (getattr(e, "class_", None) == "RETRY_AFTER"
                        and time.monotonic() < deadline):
                    wait = getattr(e, "retry_after_s", None) or 2.0
                    time.sleep(min(wait, max(0.5, deadline - time.monotonic())))
                    continue
                raise FetchError(self.source, e) from e
        if resp.status_code >= 400:
            # 12-27：帶回應本體摘要（WAF 攔除原因常寫在 body），摺平空白限 180 字
            raise FetchError(self.source, _HttpStatus(
                resp.status_code, url, getattr(resp, "text", "") or ""))
        return resp


class _HttpStatus(Exception):
    def __init__(self, status: int, url: str, body: str = ""):
        self.code = f"http_{status}"
        excerpt = " ".join(body.split())[:180]
        super().__init__(f"http_{status} for {url}"
                         + (f" | {excerpt}" if excerpt else ""))
