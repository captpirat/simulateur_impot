"""Stockage SQLite (volume /data).

Données partagées (publiques) : paramètres officiels récupérés, journal.
Données privées, toujours filtrées par user_id : profils, scénarios,
prélèvements, ajustements de paramètres.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

DB_PATH = os.environ.get("DB_PATH", "/data/impots.db")
_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS fetched_params (
  year INTEGER, key TEXT, value TEXT, source TEXT, source_date TEXT,
  provisional INTEGER DEFAULT 0, fetched_at TEXT, PRIMARY KEY(year, key));
CREATE TABLE IF NOT EXISTS update_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, source TEXT, status TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  name TEXT, password_hash TEXT, is_admin INTEGER DEFAULT 0, active INTEGER DEFAULT 1,
  created_at TEXT, last_login TEXT);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT, expires_at TEXT);
CREATE TABLE IF NOT EXISTS tokens (
  token_hash TEXT PRIMARY KEY, purpose TEXT, user_id INTEGER, email TEXT, name TEXT,
  is_admin INTEGER DEFAULT 0, created_by INTEGER, created_at TEXT, expires_at TEXT, used_at TEXT);

CREATE TABLE IF NOT EXISTS overrides (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  year INTEGER, key TEXT, value TEXT, PRIMARY KEY(user_id, year, key));
CREATE TABLE IF NOT EXISTS profiles (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  year INTEGER, data TEXT, PRIMARY KEY(user_id, year));
CREATE TABLE IF NOT EXISTS scenarios (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT, data TEXT, position INTEGER);
CREATE TABLE IF NOT EXISTS pas_lines (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  year INTEGER, month INTEGER, declarant TEXT, kind TEXT, base REAL, amount REAL, rate REAL,
  origin TEXT, note TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS idx_pas_user_year ON pas_lines(user_id, year);

CREATE TABLE IF NOT EXISTS properties (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  data TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS property_years (
  property_id INTEGER NOT NULL REFERENCES properties(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  year INTEGER, data TEXT, PRIMARY KEY(property_id, year));
CREATE TABLE IF NOT EXISTS loans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  property_id INTEGER NOT NULL REFERENCES properties(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT, source TEXT, filename TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS loan_rows (
  loan_id INTEGER NOT NULL REFERENCES loans(id) ON DELETE CASCADE,
  date TEXT, capital REAL, interets REAL, assurance REAL, crd REAL);
CREATE INDEX IF NOT EXISTS idx_loan_rows ON loan_rows(loan_id, date);
"""

PRIVATE_TABLES = ("profiles", "scenarios", "pas_lines", "overrides")
EXPORT_TABLES = PRIVATE_TABLES + ("properties", "property_years", "loans")


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def conn():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    with _lock:
        c = sqlite3.connect(DB_PATH)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        try:
            yield c
            c.commit()
        finally:
            c.close()


def _columns(c, table: str) -> set[str]:
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}


def init():
    with conn() as c:
        # Migration de la version mono-utilisateur : les anciennes tables sont
        # mises de côté puis rattachées au premier compte administrateur.
        for t in PRIVATE_TABLES:
            cols = _columns(c, t)
            if cols and "user_id" not in cols:
                c.execute(f"ALTER TABLE {t} RENAME TO legacy_{t}")
        c.executescript(SCHEMA)


def claim_legacy(user_id: int) -> int:
    """Rattache les données de la version mono-utilisateur à user_id."""
    moved = 0
    with conn() as c:
        existing = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "legacy_profiles" in existing:
            moved += c.execute("INSERT OR IGNORE INTO profiles(user_id,year,data) "
                               "SELECT ?, year, data FROM legacy_profiles", (user_id,)).rowcount
        if "legacy_scenarios" in existing:
            moved += c.execute("INSERT INTO scenarios(user_id,name,data,position) "
                               "SELECT ?, name, data, position FROM legacy_scenarios", (user_id,)).rowcount
        if "legacy_pas_lines" in existing:
            moved += c.execute(
                "INSERT INTO pas_lines(user_id,year,month,declarant,kind,base,amount,rate,origin,note,created_at) "
                "SELECT ?, year,month,declarant,kind,base,amount,rate,origin,note,created_at FROM legacy_pas_lines",
                (user_id,)).rowcount
        if "legacy_overrides" in existing:
            moved += c.execute("INSERT OR IGNORE INTO overrides(user_id,year,key,value) "
                               "SELECT ?, year, key, value FROM legacy_overrides", (user_id,)).rowcount
        for t in PRIVATE_TABLES:
            c.execute(f"DROP TABLE IF EXISTS legacy_{t}")
    return moved


def rows(sql: str, args=()) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def execute(sql: str, args=()) -> int:
    with conn() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid


def execute_count(sql: str, args=()) -> int:
    with conn() as c:
        return c.execute(sql, args).rowcount


def log(source: str, status: str, message: str):
    execute("INSERT INTO update_log(ts,source,status,message) VALUES(?,?,?,?)",
            (now(), source, status, message))


def get_setting(key: str, default=None):
    r = rows("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(r[0]["value"]) if r else default


def set_setting(key: str, value):
    execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, json.dumps(value)))
