"""Stockage SQLite (volume /data) : paramètres récupérés, ajustements manuels,
profils de simulation, scénarios, lignes de prélèvement à la source, journal."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

DB_PATH = os.environ.get("DB_PATH", "/data/impots.db")
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS fetched_params (
  year INTEGER, key TEXT, value TEXT, source TEXT, source_date TEXT,
  provisional INTEGER DEFAULT 0, fetched_at TEXT, PRIMARY KEY(year, key));
CREATE TABLE IF NOT EXISTS overrides (
  year INTEGER, key TEXT, value TEXT, PRIMARY KEY(year, key));
CREATE TABLE IF NOT EXISTS profiles (year INTEGER PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS scenarios (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, data TEXT, position INTEGER);
CREATE TABLE IF NOT EXISTS pas_lines (
  id INTEGER PRIMARY KEY AUTOINCREMENT, year INTEGER, month INTEGER,
  declarant TEXT, kind TEXT, base REAL, amount REAL, rate REAL,
  origin TEXT, note TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS update_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, source TEXT, status TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def conn():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    with _lock:
        c = sqlite3.connect(DB_PATH)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        finally:
            c.close()


def init():
    with conn() as c:
        c.executescript(SCHEMA)


def rows(sql: str, args=()) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def execute(sql: str, args=()) -> int:
    with conn() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid


def log(source: str, status: str, message: str):
    execute("INSERT INTO update_log(ts,source,status,message) VALUES(?,?,?,?)",
            (now(), source, status, message))


def get_setting(key: str, default=None):
    r = rows("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(r[0]["value"]) if r else default


def set_setting(key: str, value):
    execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, json.dumps(value)))
