"""快照層測（snapshots.run_round／queue）。假 port，不碰真站。"""
import gzip
import json
import sqlite3
import time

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


SINCE = 1_797_900_000
REC = [
    ("591:new1", json.dumps({"url": "https://sale.591.com.tw/x/1",
                             "photo": "https://img1.591.com.tw/a.jpg!208x156.jpg"}),
     None, SINCE + 100),
    ("591:old2", json.dumps({"url": "https://sale.591.com.tw/x/2", "photo": ""}),
     None, SINCE - 86400 * 30),
    ("591:gone3", json.dumps({"url": "https://sale.591.com.tw/x/3"}),
     SINCE - 86400, SINCE - 86400 * 30),
    ("591:price4", json.dumps({"url": "https://sale.591.com.tw/x/4"}),
     None, SINCE - 86400 * 20),
]
REV = [("591:price4", SINCE + 50, '{"price": [4000, 3800]}')]


def _tmp_pool(tmp_path):
    p = tmp_path / "t03_591.db"
    _pool(p, REC, REV)
    return [p]


def test_queue_picks_new_and_price_changed(tmp_path):
    idx = snapshots.open_index(tmp_path / "snap")
    q = snapshots.queue(_tmp_pool(tmp_path), idx,
                        since_epoch=SINCE, limit=50)
    keys = {i["key"]: i["why"] for i in q}
    assert keys == {"591:new1": "new", "591:price4": "price"}   # 下架者/未變者不入列
    assert [i for i in q if i["key"] == "591:new1"][0]["photo"] \
        == "https://img1.591.com.tw/a.jpg"                       # 尺寸後綴已去


def test_run_round_saves_html_and_photo(tmp_path):
    idx_root = tmp_path / "snap"
    ports = {"591": Port({
        "https://sale.591.com.tw/x/1": Resp("<html>1</html>"),
        "https://sale.591.com.tw/x/4": Resp("<html>4</html>"),
        "https://img1.591.com.tw/a.jpg": Resp(content=b"JPGDATA"),
    })}
    sink = []
    dl = DegradeCollector("snap", 20, sink)
    stat = snapshots.run_round(ports, _tmp_pool(tmp_path), idx_root,
                               since_epoch=SINCE, limit=50, degrade=dl)
    assert stat == {"queued": 2, "saved": 2, "photos": 1, "failed": 0}
    hp = idx_root / "591" / "591_new1.html.gz"
    assert gzip.decompress(hp.read_bytes()) == b"<html>1</html>"
    assert (idx_root / "591" / "591_new1.img").read_bytes() == b"JPGDATA"
    # 重跑同內容＝冪等（不重存）
    stat2 = snapshots.run_round(ports, _tmp_pool(tmp_path), idx_root,
                                since_epoch=SINCE, limit=50,
                                degrade=DegradeCollector("snap", 20, []))
    assert stat2["saved"] == 0


def test_run_round_failure_records_and_continues(tmp_path):
    ports = {"591": Port({
        "https://sale.591.com.tw/x/1": RuntimeError("403"),
        "https://sale.591.com.tw/x/4": Resp("<html>4</html>"),
    })}
    sink = []
    dl = DegradeCollector("snap", 20, sink)
    stat = snapshots.run_round(ports, _tmp_pool(tmp_path), tmp_path / "s",
                               since_epoch=SINCE, limit=50, degrade=dl)
    assert stat["failed"] == 1 and stat["saved"] == 1
    assert sink[0]["url"] == "https://sale.591.com.tw/x/1"        # 異常網址入帳
