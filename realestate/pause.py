"""403/429 全面暫停（Ed 12-28 令：見 403/429 立即全停，不續跑、不重試）。

因果（1228 實證）：舊行為是「記帳續跑」——熔斷後快照腿照樣把 600 筆送進
deny、清單腿失败後後續腿照跑，等於在對方牆前反覆撞頭。新契約：
- 任何層（清單／快照／圖床）出現 403、429 或熔斷拒發（breaker_open）
  → 擷取層立即 PauseSignal，整輪中止，不發後續請求；
- 熔斷保持開＝出站零；恢復只能由人工（Ed）明示後 reset。
註：timeout／5xx 不在 pause 類（軟性網通問題，仍走記帳 partial 軌）。
"""

PAUSE_MARKERS = ("breaker_open", "http_403", "http_429")


class PauseSignal(RuntimeError):
    """403/429/熔斷拒發 → 整輪暫停信號（一路竄到 cron_daily 收口）。"""

    def __init__(self, where: str, detail: str):
        super().__init__(f"paused(403/429)@{where}: {detail}")
        self.where = where
        self.detail = detail


def is_pause_class(msg: str) -> bool:
    """錯誤字串是否屬 pause 類（含被 AdapterError/FetchError 層層包住者）。"""
    return any(m in msg for m in PAUSE_MARKERS)
