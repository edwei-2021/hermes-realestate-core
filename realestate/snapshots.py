"""掛牌快照存檔（Ed 12-22 令：下架前留住價格與標的物資訊）。

原則：下架確認那一刻頁面通常已 404，快照**必須在活着時存**——所以歸檔對象是
「今日新掛牌＋今日有價格修訂」的標的（下架前最後狀態一定有快照）；存量每日限額
慢慢排（backlog 逐日消化）。內容＝詳情頁本文（html.gz）＋封面圖原圖。

帳本 snapshots.db 與快照檔同根目錄；冪等＝同內容 sha 不重存。
單點異常＝記帳 URL 續跑（Ed 12-22 令，複用 adapters.DegradeCollector）。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path

HTML_GZ = ".html.gz"


def open_index(root: Path) -> sqlite3.Connection:
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root / "snapshots.db", timeout=30)
    conn.execute("""CREATE TABLE IF NOT EXISTS snaps(
        key TEXT PRIMARY KEY, source TEXT, url TEXT, photo_url TEXT,
        html_path TEXT, photo_path TEXT, html_sha TEXT,
        ts REAL, err TEXT)""")
    conn.commit()
    return conn


def _photo_original(url: str) -> str:
    """591 圖床尺寸後綴（xxx.jpg!208x156.jpg）→ 原圖。"""
    return url.split("!", 1)[0] if url else ""


def queue(pool_dirs: list[Path], index: sqlite3.Connection, *,
          since_epoch: int, limit: int) -> list[dict]:
    """今日新掛牌或今日價格修訂、且尚未有最新快照者 → 佇列。

    pool db = L1 datacore 池檔（records/revisions 正典 schema）。
    """
    have = {r[0]: r[1] for r in index.execute(
        "SELECT key, html_sha FROM snaps WHERE err IS NULL")}
    items, seen = [], set()
    for dbf in sorted(pool_dirs):
        conn = sqlite3.connect(f"file:{dbf}?mode=ro", uri=True, timeout=30)
        try:
            rows = conn.execute(
                "SELECT key, payload FROM records "
                "WHERE gone_at IS NULL AND created_at>=?",
                (since_epoch,)).fetchall()
            changed = {r[0] for r in conn.execute(
                "SELECT DISTINCT key FROM revisions "
                "WHERE ts>=? AND diff LIKE '%price%'",
                (since_epoch,)).fetchall()}
        except sqlite3.Error:
            continue                                   # 池檔被寫者鎖住≠錯誤
        finally:
            conn.close()
        for key, payload in rows:
            if key in have and key not in changed or key in seen:
                continue
            seen.add(key)
            try:
                pay = json.loads(payload)
            except (TypeError, ValueError):
                continue
            url = pay.get("url") or ""
            if not url:
                continue
            items.append({"key": key, "pool": dbf.name, "url": url,
                          "photo": _photo_original(pay.get("photo", "") or ""),
                          "why": "price" if key in changed else "new"})
            if len(items) >= limit:
                return items
    # 只有價格修訂（非今日新增）的存量補拍：第二輪掃
    for dbf in sorted(pool_dirs):
        conn = sqlite3.connect(f"file:{dbf}?mode=ro", uri=True, timeout=30)
        try:
            changed = {r[0] for r in conn.execute(
                "SELECT DISTINCT key FROM revisions "
                "WHERE ts>=? AND diff LIKE '%price%'", (since_epoch,))}
            for key, payload in conn.execute(
                    "SELECT key, payload FROM records "
                    "WHERE gone_at IS NULL AND created_at<?",
                    (since_epoch,)):
                if key in seen or key not in changed or key in have:
                    continue
                seen.add(key)
                try:
                    pay = json.loads(payload)
                except (TypeError, ValueError):
                    continue
                url = pay.get("url") or ""
                if not url:
                    continue
                items.append({"key": key, "pool": dbf.name, "url": url,
                              "photo": _photo_original(pay.get("photo", "") or ""),
                              "why": "price"})
                if len(items) >= limit:
                    return items
        except sqlite3.Error:
            continue
        finally:
            conn.close()
    return items


_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def _safe(key: str) -> str:
    return _SAFE.sub("_", key)[:120]


def run_round(ports, pool_dirs: list[Path], root: Path, *,
              since_epoch: int, limit: int, degrade) -> dict:
    """佇列→抓詳情＋封面→落檔→記帳。ports: {source: port}（與掛牌腿同閘同速）。

    degrade: adapters.DegradeCollector（失敗記 URL 續跑）。回传统計。
    """
    index = open_index(root)
    items = queue(pool_dirs, index, since_epoch=since_epoch, limit=limit)
    saved = photos = failed = 0
    for it in items:
        source = it["key"].split(":", 1)[0]
        port = ports.get(source, ports.get("591"))
        if port is None:
            degrade.record(it["url"], f"snap: no port for {source}")
            failed += 1
            continue
        html = photo = None
        err = ""
        try:
            r = port.get(it["url"])
            html = (getattr(r, "content", None) or getattr(r, "text", "").encode())
        except Exception as exc:                       # noqa: BLE001 —— 記帳續跑
            err = f"detail fetch failed: {exc}"
        sha = hashlib.sha256(html or b"").hexdigest() if html else ""
        prev = index.execute(
            "SELECT html_sha FROM snaps WHERE key=?", (it["key"],)).fetchone()
        if html and prev and prev[0] == sha:
            continue                                   # 內容沒變＝不重存
        if it.get("photo"):
            try:
                p = port.get(it["photo"])
                photo = getattr(p, "content", None) or b""
            except Exception as exc:                   # noqa: BLE001
                err = (err + "; " if err else "") + f"photo failed: {exc}"
        if err or not html:
            degrade.record(it["url"], f"snap[{it['why']}]: {err or 'empty detail'}")
            index.execute(
                "INSERT INTO snaps(key,source,url,photo_url,ts,err) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET err=excluded.err",
                (it["key"], source, it["url"], it.get("photo", ""),
                 time.time(), err))
            index.commit()
            failed += 1
            continue
        d = root / source
        d.mkdir(parents=True, exist_ok=True)
        hp = d / (_safe(it["key"]) + HTML_GZ)
        hp.write_bytes(gzip.compress(html, compresslevel=6))
        pp = ""
        if photo:
            pp = str(d / (_safe(it["key"]) + ".img"))
            Path(pp).write_bytes(photo)
            photos += 1
        index.execute(
            "INSERT INTO snaps(key,source,url,photo_url,html_path,photo_path,"
            "html_sha,ts,err) VALUES(?,?,?,?,?,?,?,?,NULL) "
            "ON CONFLICT(key) DO UPDATE SET url=excluded.url,"
            "photo_url=excluded.photo_url,html_path=excluded.html_path,"
            "photo_path=excluded.photo_path,html_sha=excluded.html_sha,"
            "ts=excluded.ts,err=NULL",
            (it["key"], source, it["url"], it.get("photo", ""),
             str(hp), pp, sha, time.time()))
        index.commit()
        degrade.ok()
        saved += 1
    index.close()
    return {"queued": len(items), "saved": saved, "photos": photos,
            "failed": failed}
