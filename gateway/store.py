"""SQLite 本地存储。

网关断电或断网时先落本地，恢复后再补传——这就是简历里写的
「断线重连与本地缓存补传」，落在这两个表上：
  spool    待上传的消息队列（含重试次数）
  history  点位历史（用于曲线与事后追溯）
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshot (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    ts    REAL NOT NULL,
    key   TEXT NOT NULL,
    value REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_key_ts ON history(key, ts);
CREATE TABLE IF NOT EXISTS alarm_log (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    ts    REAL NOT NULL,
    text  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS spool (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    topic   TEXT NOT NULL,
    payload TEXT NOT NULL,
    retain  INTEGER DEFAULT 0,
    created REAL NOT NULL,
    tries   INTEGER DEFAULT 0
);
"""


class Store:
    def __init__(self, path: str | Path = "smart_site.db"):
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ── 写入 ────────────────────────────────────────────────
    def save_snapshot(self, snap) -> int:
        d = snap.as_dict()
        cur = self.conn.execute(
            "INSERT INTO snapshot(ts, payload) VALUES(?, ?)",
            (snap.ts, json.dumps(d, ensure_ascii=False)),
        )
        rows = [(snap.ts, r.key, r.filtered)
                for r in snap.readings if r.valid]
        if rows:
            self.conn.executemany(
                "INSERT INTO history(ts, key, value) VALUES(?,?,?)", rows)
        for a in snap.alarms:
            self.conn.execute(
                "INSERT INTO alarm_log(ts, text) VALUES(?,?)", (snap.ts, a))
        self.conn.commit()
        return cur.lastrowid

    def spool_add(self, topic: str, payload: str, retain: bool = False) -> None:
        self.conn.execute(
            "INSERT INTO spool(topic, payload, retain, created) VALUES(?,?,?,?)",
            (topic, payload, 1 if retain else 0, time.time()))
        self.conn.commit()

    def spool_pop(self, limit: int = 50) -> list[tuple[int, str, str, bool]]:
        cur = self.conn.execute(
            "SELECT id, topic, payload, retain FROM spool ORDER BY id LIMIT ?",
            (limit,))
        return [(i, t, p, bool(r)) for i, t, p, r in cur.fetchall()]

    def spool_ack(self, ids: list[int]) -> None:
        if not ids:
            return
        self.conn.executemany("DELETE FROM spool WHERE id=?", [(i,) for i in ids])
        self.conn.commit()

    def spool_fail(self, ids: list[int]) -> None:
        if not ids:
            return
        self.conn.executemany("UPDATE spool SET tries=tries+1 WHERE id=?",
                              [(i,) for i in ids])
        self.conn.commit()

    def spool_size(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM spool").fetchone()[0]

    # ── 查询 ────────────────────────────────────────────────
    def latest(self) -> dict | None:
        row = self.conn.execute(
            "SELECT payload FROM snapshot ORDER BY id DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row else None

    def history(self, key: str, limit: int = 120) -> list[tuple[float, float]]:
        cur = self.conn.execute(
            "SELECT ts, value FROM history WHERE key=? ORDER BY id DESC LIMIT ?",
            (key, limit))
        return list(reversed(cur.fetchall()))

    def alarms(self, limit: int = 50) -> list[tuple[float, str]]:
        return self.conn.execute(
            "SELECT ts, text FROM alarm_log ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()

    def purge(self, keep_days: float = 7.0) -> int:
        cut = time.time() - keep_days * 86400
        n = self.conn.execute("DELETE FROM history WHERE ts < ?", (cut,)).rowcount
        self.conn.execute("DELETE FROM snapshot WHERE ts < ?", (cut,))
        self.conn.execute("DELETE FROM alarm_log WHERE ts < ?", (cut,))
        self.conn.commit()
        return n

    def close(self) -> None:
        self.conn.close()
