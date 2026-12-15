"""SQLite storage. Stdlib only: one file, one connection per request/thread."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    branch      TEXT NOT NULL DEFAULT 'main',
    commit_sha  TEXT,
    author      TEXT,
    trigger     TEXT NOT NULL DEFAULT 'manual',   -- push | manual | release | room | ci
    status      TEXT NOT NULL DEFAULT 'running',  -- queued | running | passed | failed | aborted
    suites      TEXT NOT NULL DEFAULT '[]',
    expected    INTEGER NOT NULL DEFAULT 0,        -- tests planned (for live progress)
    release_id  INTEGER,
    room_id     INTEGER,
    selection   TEXT NOT NULL DEFAULT 'manual',    -- impact | full | suites | tests | manual
    changed_files TEXT NOT NULL DEFAULT '[]',      -- git diff that motivated the run
    explain     TEXT NOT NULL DEFAULT '[]',        -- why each suite was picked
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    log         TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS results (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id    INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    test_id   TEXT NOT NULL,
    status    TEXT NOT NULL,                       -- passed | failed | skipped | error
    duration  REAL NOT NULL DEFAULT 0,
    attempt   INTEGER NOT NULL DEFAULT 1,
    message   TEXT,
    money     TEXT,                                -- {"currency","lines":{CODE:{expected,actual,delta}},"context"}
    example   TEXT,                                -- {"call","test","source"} minimal failing example
    ts        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_results_test ON results(test_id, id);
CREATE INDEX IF NOT EXISTS ix_results_run ON results(run_id);
CREATE INDEX IF NOT EXISTS ix_results_run_test ON results(run_id, test_id, attempt);
CREATE TABLE IF NOT EXISTS tests (
    test_id     TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    suite       TEXT NOT NULL DEFAULT 'default',
    area        TEXT NOT NULL DEFAULT 'general',
    markers     TEXT NOT NULL DEFAULT '[]',
    file        TEXT,
    owner       TEXT,
    last_status TEXT,
    last_ts     TEXT
);
CREATE TABLE IF NOT EXISTS releases (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    version     TEXT NOT NULL,
    branch      TEXT NOT NULL DEFAULT 'main',
    status      TEXT NOT NULL DEFAULT 'planned',   -- planned | verifying | approved | blocked | shipped
    target_date TEXT,
    gate        REAL NOT NULL DEFAULT 95,          -- min pass rate (%) to approve
    suites      TEXT NOT NULL DEFAULT '[]',        -- empty = full regression
    notes       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rooms (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    branch      TEXT NOT NULL DEFAULT 'main',
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS room_tests (
    room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    test_id TEXT NOT NULL,
    ticket  TEXT,                                  -- e.g. PAY-123: tests grouped and launched per ticket
    PRIMARY KEY (room_id, test_id)
);
CREATE TABLE IF NOT EXISTS coverage (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id  INTEGER,
    branch  TEXT NOT NULL DEFAULT 'main',
    area    TEXT NOT NULL DEFAULT 'total',
    percent REAL NOT NULL,
    ts      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attachments (     -- screenshots, videos, traces of one attempt of a test
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id    INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    test_id   TEXT NOT NULL,
    attempt   INTEGER NOT NULL DEFAULT 1,
    name      TEXT NOT NULL,                       -- file name as the test produced it
    kind      TEXT NOT NULL,                       -- image | video | trace | text | file
    mime      TEXT NOT NULL,
    size      INTEGER NOT NULL,
    path      TEXT NOT NULL,                       -- relative to the attachments dir
    ts        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_attach ON attachments(run_id, test_id, attempt);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_local = threading.local()
_path: Path | None = None


def attachments_dir() -> Path:
    """Files live next to the database, so a backup of the data dir carries both."""
    return _path.parent / "attachments"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(path: str | Path) -> None:
    global _path
    _path = Path(path)
    _path.parent.mkdir(parents=True, exist_ok=True)
    old = getattr(_local, "con", None)
    if old is not None:  # re-init (tests, another file): drop this thread's old connection
        old.close()
        _local.con = None
    with connect() as con:
        con.executescript(SCHEMA)
        cols = {r[1] for r in con.execute("PRAGMA table_info(room_tests)")}
        if "ticket" not in cols:  # databases created before tickets existed
            con.execute("ALTER TABLE room_tests ADD COLUMN ticket TEXT")


def connect() -> sqlite3.Connection:
    con = getattr(_local, "con", None)
    if con is None:
        assert _path is not None, "db.init() was not called"
        con = sqlite3.connect(_path, check_same_thread=False, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=ON")
        _local.con = con
    return con


def rows(sql: str, params: tuple | list = ()) -> list[dict]:
    return [_decode(dict(r)) for r in connect().execute(sql, params).fetchall()]


def row(sql: str, params: tuple | list = ()) -> dict | None:
    r = connect().execute(sql, params).fetchone()
    return _decode(dict(r)) if r else None


def execute(sql: str, params: tuple | list = ()) -> int:
    con = connect()
    cur = con.execute(sql, params)
    con.commit()
    return cur.lastrowid


_JSON_COLS = {"suites", "markers", "changed_files", "explain", "money", "example"}


def _decode(d: dict) -> dict:
    for k in _JSON_COLS & d.keys():
        if isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                d[k] = None
    return d


def get_setting(key: str, default=None):
    r = connect().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(r["value"]) if r else default


def set_setting(key: str, value) -> None:
    execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)),
    )
