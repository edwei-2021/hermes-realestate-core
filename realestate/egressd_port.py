"""L0 egressd 的 FetchPort 實作（SPEC §0-B2：端口由核准 EgressClient 實作）。

紀律：
- 唯一出口是 `EgressClient`（未經領證物理上不外出）；本模組不自帶 requests。
- 下層例外分類（SPEC §7）轉成本層的 `FetchError` 時，**分類疊加、原因不改寫**
  （§17.1 勘誤）：code∕detail∕retry_after 原样保留在 .code∕str(exc)。
- `EgressAcquireUncertain` 絕不在本層自動重試（可能已扣額度，L0 紀律）。
"""
from __future__ import annotations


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
        （下層 code∕明細原样保留，§17.1）。"""
        try:
            resp = getattr(self.client, verb)(url, **kw)
        except Exception as e:  # noqa: BLE001 —— 全收後按 §17.1 疊加轉譯
            raise FetchError(self.source, e) from e
        if resp.status_code >= 400:
            raise FetchError(self.source, _HttpStatus(resp.status_code, url))
        return resp


class _HttpStatus(Exception):
    def __init__(self, status: int, url: str):
        self.code = f"http_{status}"
        super().__init__(f"http_{status} for {url}")
