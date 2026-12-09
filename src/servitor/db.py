"""SQLite storage.

Two layers:
  * raw layer   -- one table per source file (``wh_<file>``), columns taken from the
                   file's own header, so format changes between editions don't break import.
  * meta tables -- ``snapshots`` records where and when each import came from.

Query code (``query.py``) reads the raw layer; a cleaner normalized layer can be built on
top later without touching the importers.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    source         TEXT NOT NULL,          -- e.g. 'wahapedia'
    source_version TEXT,                   -- e.g. Wahapedia Last_update value
    path           TEXT NOT NULL,          -- folder the files were read from
    imported_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_tables (
    table_name  TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    file_name   TEXT NOT NULL,
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
    row_count   INTEGER NOT NULL
);

-- Rules text parsed from HTML rule pages: one row per numbered rule (or heading).
CREATE TABLE IF NOT EXISTS rules (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source        TEXT NOT NULL,          -- e.g. 'wahapedia'
    page          TEXT NOT NULL,          -- e.g. 'core-rules'
    ord           INTEGER NOT NULL,       -- position on the page
    number        TEXT,                   -- e.g. '03.03.01'; NULL for unnumbered headings
    aliases       TEXT NOT NULL DEFAULT '', -- extra numbers on the same block, space-separated
    parent_number TEXT,                   -- '03.03' for '03.03.01'
    kind          TEXT NOT NULL,          -- heading | action | ability | stratagem | ...
    section       TEXT,                   -- faction pages: 'Army Rules', 'FAQ', a detachment
    key           TEXT,                   -- stable across imports: page|kind|section|number|title
    title         TEXT NOT NULL,
    text          TEXT NOT NULL,
    url           TEXT NOT NULL,
    snapshot_id   INTEGER NOT NULL REFERENCES snapshots(id)
);
CREATE INDEX IF NOT EXISTS rules_number ON rules(number);

CREATE TABLE IF NOT EXISTS rule_faqs (
    rule_id  INTEGER NOT NULL REFERENCES rules(id),
    ord      INTEGER NOT NULL,
    question TEXT NOT NULL,
    answer   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rule_errata (
    rule_id INTEGER NOT NULL REFERENCES rules(id),
    ord     INTEGER NOT NULL,
    title   TEXT NOT NULL,
    text    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rule_images (
    rule_id     INTEGER NOT NULL REFERENCES rules(id),
    ord         INTEGER NOT NULL,
    url         TEXT NOT NULL,
    local_path  TEXT,                     -- NULL if the image wasn't downloaded
    caption     TEXT NOT NULL,
    description TEXT NOT NULL
);

-- Full-text index over rules; rowid = rules.id. body = text + FAQ + errata + image notes.
CREATE VIRTUAL TABLE IF NOT EXISTS rules_fts USING fts5(
    number, title, body, tokenize = 'porter unicode61'  -- porter: "advancing" finds "Advance"
);

-- Every version of every rules entry (text + FAQ + errata), see history.py.
CREATE TABLE IF NOT EXISTS rules_history (
    key          TEXT NOT NULL,           -- rules.key
    page         TEXT NOT NULL,
    kind         TEXT NOT NULL,
    section      TEXT,
    number       TEXT,
    title        TEXT NOT NULL,
    text         TEXT NOT NULL,
    faqs         TEXT NOT NULL,           -- JSON [[question, answer], ...]
    errata       TEXT NOT NULL,           -- JSON [[title, text], ...]
    content_hash TEXT NOT NULL,
    snapshot_id  INTEGER REFERENCES snapshots(id),
    valid_from   TEXT NOT NULL,           -- snapshot date (YYYY-MM-DD)
    valid_to     TEXT                     -- NULL while current
);
CREATE INDEX IF NOT EXISTS rules_history_key ON rules_history(key, valid_to);
CREATE INDEX IF NOT EXISTS rules_history_page ON rules_history(page, valid_to);
"""

_IDENT = re.compile(r"[^0-9a-zA-Z_]")


def safe_ident(name: str) -> str:
    """Turn a header or file name into a safe SQL identifier."""
    ident = _IDENT.sub("_", name.strip()).lower() or "col"
    if ident[0].isdigit():
        ident = "c_" + ident
    return ident


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path) if path else config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for col in ("section", "key"):  # databases created before these columns existed
        if col not in table_columns(conn, "rules"):
            conn.execute(f"ALTER TABLE rules ADD COLUMN {col} TEXT")
    return conn


def record_snapshot(conn: sqlite3.Connection, source: str, path: Path, version: str | None) -> int:
    cur = conn.execute(
        "INSERT INTO snapshots (source, source_version, path, imported_at) VALUES (?, ?, ?, ?)",
        (source, version, str(path), datetime.now(timezone.utc).isoformat(timespec="seconds")),
    )
    return int(cur.lastrowid)


def replace_raw_table(
    conn: sqlite3.Connection,
    *,
    source: str,
    file_name: str,
    header: list[str],
    rows: list[list[str]],
    snapshot_id: int,
) -> str:
    """(Re)create ``<source>_<file>`` with the given header and rows."""
    prefix = {"wahapedia": "wh"}.get(source, safe_ident(source))
    table = f"{prefix}_{safe_ident(file_name)}"

    cols: list[str] = []
    for h in header:
        c = safe_ident(h)
        while c in cols:  # de-duplicate repeated headers
            c += "_"
        cols.append(c)

    conn.execute(f'DROP TABLE IF EXISTS "{table}"')
    col_sql = ", ".join(f'"{c}" TEXT' for c in cols)
    conn.execute(f'CREATE TABLE "{table}" ({col_sql})')

    width = len(cols)
    fixed = [(r + [""] * width)[:width] for r in rows]
    placeholders = ", ".join("?" for _ in cols)
    conn.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})', fixed)

    conn.execute(
        "INSERT OR REPLACE INTO raw_tables VALUES (?, ?, ?, ?, ?)",
        (table, source, file_name, snapshot_id, len(fixed)),
    )
    return table


def table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r["name"] for r in conn.execute(f'PRAGMA table_info("{table}")')]


def has_table(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None
