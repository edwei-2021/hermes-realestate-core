"""快照層測（snapshots.run_round／queue）。假 port，不碰真站。

口徑（1222 定案）：591 詳情頁／圖床被 JS challenge 牆（裸 HTTP、API 詳情、
受管瀏覽器渲染三實測全 403，渲染存的也是 403 殼），故 591 快照＝L1 payload
（列表 API 全欄位）存 json.gz、零外打；信義／法拍詳情走 port.get 存 html.gz。
"""
import gzip
import json
import sqlite3

from realestate import snapshots
from realestate.adapters import DegradeCollector


class Resp:
    def __init__(self, text="", content=None):
        self.text = text
        self.content = content if content is not None else text.encode()


class Port:
    def __init__(self, table):
        self.table = table
        self.calls = []

    def get(self, url, **kw):
        self.calls.append(url)
        r = self.table[url]
        if isinstance(r, Exception):
            raise r
        return r


SINCE = 1_797_900_000
PAY1 = json.dumps({"url": "https://sale.591.com.tw/x/1",
                   "photo": "https://img1.591.com.tw/a.jpg!208x156.jpg"})
REC591 = [
    ("591:new1", PAY1, None, SINCE + 100),
    ("591:old2", json.dumps({"url": "https://sale.591.com.tw/x/2"}),
     None, SINCE - 86400 * 30),
    ("591:gone3", json.dumps({"url": "https://sale.591.com.tw/x/3"}),
     SINCE - 86400, SINCE - 86400 * 30),
    ("591:price4", json.dumps({"url": "https://sale.591.com.tw/x/4"}),
     None, SINCE - 86400 * 20),
]
REVS = [("591:price4", SINCE + 50, '{"price": [4000, 3800]}')]
RECSY = [("sinyi:s5",
          json.dumps({"url": "https://www.sinyi.com.tw/buy/house/S5",
                      "photo": "https://img.sinyi.com.tw/s5.jpg"}),
          None, SINCE + 200)]


def _pool(path, records, revisions=()):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE IF NOT EXISTS records(key TEXT PRIMARY KEY,"
              " payload TEXT, gone_at TEXT, created_at TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS revisions(key TEXT, ts TEXT, diff TEXT)")
    c.execute("DELETE FROM records")
    c.execute("DELETE FROM revisions")
    c.executemany("INSERT INTO records VALUES(?,?,?,?)", records)
    c.executemany("INSERT INTO revisions VALUES(?,?,?)", revisions)
    c.commit()
    c.close()


def _pools(tmp_path):
    _pool(tmp_path / "t03_591.db", REC591, REVS)
    _pool(tmp_path / "t03_sinyi.db", RECSY)
    return [tmp_path / "t03_591.db", tmp_path / "t03_sinyi.db"]


def test_queue_picks_new_and_price_changed(tmp_path):
    idx = snapshots.open_index(tmp_path / "snap")
    q = snapshots.queue(_pools(tmp_path), idx, since_epoch=SINCE, limit=50)
    keys = {i["key"]: i["why"] for i in q}
    assert keys == {"591:new1": "new", "591:price4": "price", "sinyi:s5": "new"}
    n1 = [i for i in q if i["key"] == "591:new1"][0]
    assert n1["photo"] == "https://img1.591.com.tw/a.jpg"       # 尺寸後綴已去
    assert n1["payload"] == PAY1                                # 591 快照源＝L1 欄位


def test_591_stores_payload_json_not_blocked_html(tmp_path):
    idx_root = tmp_path / "snap"
    ports = {"591": Port({}), "sinyi": Port({
        "https://www.sinyi.com.tw/buy/house/S5": Resp("<html>S5</html>"),
        "https://img.sinyi.com.tw/s5.jpg": Resp(content=b"SYIMG"),
    })}
    dl = DegradeCollector("snap", 20, [])
    stat = snapshots.run_round(ports, _pools(tmp_path), idx_root,
                               since_epoch=SINCE, limit=50, degrade=dl)
    assert stat["saved"] == 3 and stat["failed"] == 0
    # 591：存 payload json.gz，零外打（詳情／圖床被牆）
    blob = gzip.decompress((idx_root / "591" / "591_new1.json.gz").read_bytes())
    assert json.loads(blob)["url"] == "https://sale.591.com.tw/x/1"
    assert ports["591"].calls == []
    # 信義：存 html 原文＋抓圖
    assert gzip.decompress(
        (idx_root / "sinyi" / "sinyi_s5.html.gz").read_bytes()) == b"<html>S5</html>"
    assert (idx_root / "sinyi" / "sinyi_s5.img").read_bytes() == b"SYIMG"
    # 重跑同內容＝冪等
    stat2 = snapshots.run_round(ports, _pools(tmp_path), idx_root,
                                since_epoch=SINCE, limit=50,
                                degrade=DegradeCollector("snap", 20, []))
    assert stat2["saved"] == 0


def test_run_round_failure_records_and_continues(tmp_path):
    ports = {"591": Port({}), "sinyi": Port({
        "https://www.sinyi.com.tw/buy/house/S5": RuntimeError("403"),
    })}
    sink = []
    dl = DegradeCollector("snap", 20, sink)
    stat = snapshots.run_round(ports, _pools(tmp_path), tmp_path / "s",
                               since_epoch=SINCE, limit=50, degrade=dl)
    assert stat["failed"] == 1 and stat["saved"] == 2
    assert sink[0]["url"] == "https://www.sinyi.com.tw/buy/house/S5"  # 記帳 URL 續跑


def test_phone_pool_keys_bare_still_no_fetch_591(tmp_path):
    """1228 回歸：手機中繼池 key 是裸代碼（無 591: 前綴），源口徑以池名判
    ——誤判成非 591 源會外打 591 詳情／圖床牆（photo 403 誤觸熔斷根因）。"""
    rec = [("11789460", json.dumps({
        "url": "https://sale.591.com.tw/home/house/detail/2/11789460.html",
        "photo": "https://img2.591.com.tw/video/cover/3336931.png"}),
        None, SINCE + 100)]
    _pool(tmp_path / "t03_591phone.db", rec)
    ports = {"591": Port({})}
    stat = snapshots.run_round(ports, [tmp_path / "t03_591phone.db"],
                               tmp_path / "s2", since_epoch=SINCE, limit=50,
                               degrade=DegradeCollector("snap", 20, []))
    assert stat["saved"] == 1 and stat["failed"] == 0
    assert ports["591"].calls == []                     # 零外打
    assert (tmp_path / "s2" / "591" / "11789460.json.gz").exists()


def test_591_snap_survives_round_without_591_port(tmp_path):
    """1229 回歸：591 快照＝L1 payload 落檔、不需要 port（1222 牆實證）。
    純信義輪（如 tnnsinyi 回填）ports 無 591 鍵——舊閘門照樣要求 port，
    手機池中繼整批白燒記「no port」（600 筆事故）。不用 port 的軌不受
    port 必需性擋；只有真要外打的源才受閘門管。"""
    rec = [("21496270", json.dumps({
        "url": "https://sale.591.com.tw/home/house/detail/2/21496270.html"}),
        None, SINCE + 100)]
    _pool(tmp_path / "t03_591phone.db", rec)
    stat = snapshots.run_round({"sinyi": Port({})}, [tmp_path / "t03_591phone.db"],
                               tmp_path / "s3", since_epoch=SINCE, limit=50,
                               degrade=DegradeCollector("snap", 20, []))
    assert stat["saved"] == 1 and stat["failed"] == 0
    assert (tmp_path / "s3" / "591" / "21496270.json.gz").exists()


def test_403_first_hit_aborts_whole_round(tmp_path):
    """Ed 12-28 令：403/429/熔斷見一次即全停——不得再碰後面的物件。"""
    from realestate.pause import PauseSignal
    recs = [("sinyi:s1", json.dumps(
                {"url": "https://www.sinyi.com.tw/buy/house/S1"}), None,
             SINCE + 200),
            ("sinyi:s2", json.dumps(
                {"url": "https://www.sinyi.com.tw/buy/house/S2"}), None,
             SINCE + 201)]
    _pool(tmp_path / "t03_sinyi.db", recs)
    port = Port({"https://www.sinyi.com.tw/buy/house/S1":
                 RuntimeError("http_403 for https://www.sinyi.com.tw/..."),
                 "https://www.sinyi.com.tw/buy/house/S2": Resp("never")})
    import pytest
    with pytest.raises(PauseSignal):
        snapshots.run_round({"sinyi": port}, [tmp_path / "t03_sinyi.db"],
                            tmp_path / "s3", since_epoch=SINCE, limit=50,
                            degrade=DegradeCollector("snap", 20, []))
    assert port.calls[-1].endswith("/S1")   # 403 之後零請求（排序無關）


def test_breaker_open_is_pause_class_too():
    """熔斷拒發（deny: breaker_open）與 403/429 同屬 pause 類；timeout 不是。"""
    from realestate.pause import is_pause_class
    assert is_pause_class(
        "AdapterError: FetchError:breaker_open:egressd deny: breaker_open@591")
    assert is_pause_class("photo failed: http_403 for https://img2.591...")
    assert is_pause_class("http_429 for https://bff-house.591.com.tw/...")
    assert not is_pause_class(
        "FetchError:ReadTimeout:Read timed out (read timeout=10.0)")  # 軟性網通

