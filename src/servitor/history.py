"""Versioned rows: ``valid_from`` / ``valid_to`` dates on tables keyed by a stable ``key``.

A history table has at least: ``key``, ``content_hash``, ``valid_from``, ``valid_to`` (NULL
while current). ``sync`` compares the items of one import with the open rows of a scope
(e.g. one rules page): unchanged rows stay open, changed rows are closed on ``day`` and a new
version is opened, vanished rows are closed. Re-importing on the same day replaces that
day's versions instead of stacking history. An import dated before the scope's latest
version is refused, so an old snapshot can't rewrite the timeline.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from typing import Any


@dataclass
class SyncResult:
    opened: int = 0  # new keys
    changed: int = 0  # new version of an existing key
    closed: int = 0  # key no longer present
    skipped: bool = False  # import older than the history: nothing written


def content_hash(*parts: Any) -> str:
    data = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(data.encode("utf-8")).hexdigest()


def sync(
    conn: sqlite3.Connection,
    table: str,
    items: dict[str, dict[str, Any]],
    day: str,
    scope: str = "1 = 1",
    scope_params: tuple = (),
) -> SyncResult:
    """Bring ``table``'s open rows within ``scope`` in line with ``items`` ({key: row}).

    Each row dict holds the table's columns except ``key``, ``valid_from`` and ``valid_to``,
    and must include ``content_hash``.
    """
    result = SyncResult()
    latest = conn.execute(
        f"SELECT MAX(valid_from) FROM {table} WHERE {scope}", scope_params).fetchone()[0]
    if latest and day < latest:
        result.skipped = True
        return result

    open_rows = {
        r[1]: (r[0], r[2], r[3])
        for r in conn.execute(
            f"SELECT rowid, key, content_hash, valid_from FROM {table} "
            f"WHERE valid_to IS NULL AND {scope}", scope_params)
    }

    def retire(rowid: int, since: str) -> None:
        if since == day:  # same-day re-import: that version never really existed
            conn.execute(f"DELETE FROM {table} WHERE rowid = ?", (rowid,))
        else:
            conn.execute(f"UPDATE {table} SET valid_to = ? WHERE rowid = ?", (day, rowid))

    for key, row in items.items():
        current = open_rows.pop(key, None)
        if current and current[1] == row["content_hash"]:
            continue
        if current:
            retire(current[0], current[2])
            result.changed += 1
        else:
            result.opened += 1
        cols = ["key", *row, "valid_from"]
        conn.execute(
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            (key, *row.values(), day),
        )
    for rowid, _, since in open_rows.values():
        retire(rowid, since)
        result.closed += 1
    return result
