"""One SQLite database holds the translation memory, the termbase and the jobs."""
import sqlite3
import threading

from . import config

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS tm (
    id INTEGER PRIMARY KEY,
    src_lang TEXT NOT NULL,
    tgt_lang TEXT NOT NULL,
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    source_norm TEXT NOT NULL,
    origin TEXT DEFAULT 'human',      -- human | import | mt
    client TEXT DEFAULT '',
    created TEXT DEFAULT (datetime('now')),
    updated TEXT DEFAULT (datetime('now')),
    UNIQUE (src_lang, tgt_lang, source_norm, target)
);
CREATE INDEX IF NOT EXISTS tm_pair ON tm (src_lang, tgt_lang);
CREATE INDEX IF NOT EXISTS tm_norm ON tm (source_norm);

CREATE TABLE IF NOT EXISTS terms (
    id INTEGER PRIMARY KEY,
    vi TEXT DEFAULT '',
    en TEXT DEFAULT '',
    ru TEXT DEFAULT '',
    note TEXT DEFAULT '',
    forbidden TEXT DEFAULT '',        -- translations that must NOT be used
    created TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    kind TEXT NOT NULL,
    src_lang TEXT NOT NULL,
    tgt_lang TEXT NOT NULL,
    status TEXT DEFAULT 'new',        -- new | extracting | ready | translating | done | error
    progress INTEGER DEFAULT 0,
    total INTEGER DEFAULT 0,
    message TEXT DEFAULT '',
    created TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS corrections (
    job_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    src_lang TEXT, tgt_lang TEXT,
    source TEXT, mt TEXT, final TEXT,
    changed INTEGER,                  -- 1 if the translator changed the machine/memory proposal
    similarity REAL,                  -- 0-100, machine proposal vs final
    updated TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (job_id, idx)
);

CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY,
    tgt_lang TEXT NOT NULL,
    wrong TEXT NOT NULL,
    right TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    hits INTEGER DEFAULT 0,
    created TEXT DEFAULT (datetime('now')),
    UNIQUE (tgt_lang, wrong)
);

CREATE TABLE IF NOT EXISTS dismissed (
    tgt_lang TEXT, wrong TEXT, right TEXT,
    PRIMARY KEY (tgt_lang, wrong, right)
);

CREATE TABLE IF NOT EXISTS segments (
    job_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    source TEXT NOT NULL,
    target TEXT DEFAULT '',
    status TEXT DEFAULT 'new',        -- new | tm | mt | edited | approved | skip
    score INTEGER DEFAULT 0,
    qa TEXT DEFAULT '[]',
    meta TEXT DEFAULT '{}',
    PRIMARY KEY (job_id, idx)
);
"""


def connect() -> sqlite3.Connection:
    config.ensure_dirs()
    con = sqlite3.connect(config.DB_PATH, check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    if "mt" not in {r[1] for r in con.execute("PRAGMA table_info(segments)")}:
        con.execute("ALTER TABLE segments ADD COLUMN mt TEXT DEFAULT ''")   # what the machine proposed
    cols = {r[1] for r in con.execute("PRAGMA table_info(jobs)")}
    for col, decl in (("auto_translate", "INTEGER DEFAULT 1"), ("force_ocr", "INTEGER DEFAULT 0"),
                      ("priority", "INTEGER DEFAULT 0"), ("read_ai", "INTEGER DEFAULT -1")):
        if col not in cols:
            con.execute(f"ALTER TABLE jobs ADD COLUMN {col} {decl}")
    con.commit()
    return con


_con = None


def get() -> sqlite3.Connection:
    global _con
    with _lock:
        if _con is None:
            _con = connect()
        return _con


def reset_for_tests():
    global _con
    with _lock:
        if _con is not None:
            _con.close()
        _con = None


def execute(sql, params=()):
    with _lock:
        con = get()
        cur = con.execute(sql, params)
        con.commit()
        return cur


def executemany(sql, rows):
    with _lock:
        con = get()
        con.executemany(sql, rows)
        con.commit()


def query(sql, params=()):
    with _lock:
        return [dict(r) for r in get().execute(sql, params).fetchall()]
