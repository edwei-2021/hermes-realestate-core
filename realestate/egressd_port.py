"""L0 egressd 的 FetchPort 實作（SPEC §0-B2：端口由核准 EgressClient 實作）。

紀律：
- 唯一出口是 `EgressClient`（未經領證物理上不外出）；本模組不自帶 requests。
- 下層例外分類（SPEC §7）轉成本層的 `FetchError` 時，**分類疊加、原因不改寫**
  （§17.1 勘誤）：code∕detail∕retry_after 原样保留在 .code∕str(exc)。
- `EgressAcquireUncertain` 絕不在本層自動重試（可能已扣額度，L0 紀律）。
"""
from __future__ import annotations

import time

# 遵從閘道等待指示的累计上限；超時才記 FetchError（partial）。
# 12-28 推導修 90→600：上限必須 ≥ 政策最長合法單次等待。b591 政策最壞＝
# 頁距上限(20+60)＋長休(180+300)≈560s；舊值 90s 會在閘門合法 RETRY_AFTER
# 指示的中途放棄＝自己偽造出 rate_exhausted 中斷（12-28 台南租 p2 即此因）。
MAX_WAIT_S = 600.0

# Ed 12-28 鐵令：所有對外 request 必帶 header，嚴禁裸 UA。本端口是唯一出口，
# 故在此結構性兜底——呼叫端沒帶 UA 就補瀏覽器 UA（帶了就不動，H591 等完整頭
# 組原样通過）。教訓：12-26 裸 python-requests UA 被 591 擋、12-27 最小頭又被
# WAF 擋；各呼叫點漏帶是常態，防呆必須做在收口處而非逐點自律。
DEFAULT_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/129.0 Safari/537.36")


class FetchError(Exception):
    """本層抓取失敗：type 名稱為 `FetchError` 且帶 .source（scan 的隔離判別）。"""

    def __init__(self, source: str, cause: Exception):
        self.source = source
        # code 可能是 int（curl_cffi 例外自帶 libcurl 數值碼，12-28 實證）——一律
        # 摺成字串；為 None 時退回例外型名。
        code = getattr(cause, "code", None)
        self.code = str(code) if code is not None else type(cause).__name__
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
        kw["headers"] = {**(kw.get("headers") or {})}
        kw["headers"].setdefault("User-Agent", DEFAULT_UA)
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
