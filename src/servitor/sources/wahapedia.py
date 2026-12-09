"""Wahapedia data export adapter (personal use only; keep snapshots out of git).

Files are pipe-delimited ("|"), UTF-8 (sometimes with BOM), and rows usually end with a
trailing "|", which produces an empty last column that we drop.

Usage:
    snapshot = fetch_snapshot()            # downloads into data/snapshots/wahapedia/<date>/
    import_snapshot(conn, snapshot)        # loads every CSV in that folder into wh_* tables
"""

from __future__ import annotations

import sqlite3
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from .. import config, db

SOURCE = "wahapedia"
USER_AGENT = "WarhammerServitor/0.1 (personal use)"


def parse_csv(text: str) -> tuple[list[str], list[list[str]]]:
    """Parse one Wahapedia export file into (header, rows).

    Fields are never quoted (quotes are literal, e.g. in HTML attributes) and text fields can
    contain line breaks, so a record is complete once it holds as many "|" as the header line;
    until then the following lines are joined to it.
    """
    lines = [line.removesuffix("\r") for line in text.lstrip("﻿").split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return [], []
    separators = lines[0].count("|")
    header = lines[0].split("|")
    # Drop the empty trailing column created by a final "|".
    if header and header[-1] == "":
        header = header[:-1]
    width = len(header)
    rows: list[list[str]] = []
    record: str | None = None
    for line in lines[1:]:
        record = line if record is None else f"{record}\n{line}"
        if record.count("|") >= separators:
            if record.strip():
                rows.append(record.split("|")[:width])
            record = None
    if record and record.strip():  # truncated last record
        rows.append(record.split("|")[:width])
    return header, rows


def fetch_snapshot(
    dest_root: Path | None = None,
    files: list[str] | None = None,
    base_url: str = config.WAHAPEDIA_BASE_URL,
    delay_s: float = 1.0,
) -> Path:
    """Download the export files into a dated folder and return that folder.

    Files that return 404 are skipped (the list of files can change between editions).
    """
    dest = (dest_root or config.SNAPSHOT_DIR / SOURCE) / date.today().isoformat()
    dest.mkdir(parents=True, exist_ok=True)
    for name in files or config.WAHAPEDIA_FILES:
        url = f"{base_url}{name}.csv"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                print(f"  skip {name}.csv (404)")
                continue
            raise
        (dest / f"{name}.csv").write_bytes(data)
        print(f"  got  {name}.csv ({len(data):,} bytes)")
        time.sleep(delay_s)  # be polite to a volunteer-run site
    return dest


def read_version(folder: Path) -> str | None:
    f = folder / "Last_update.csv"
    if not f.exists():
        return None
    header, rows = parse_csv(f.read_text(encoding="utf-8", errors="replace"))
    return rows[0][0] if rows and rows[0] else None


def import_snapshot(conn: sqlite3.Connection, folder: Path) -> dict[str, int]:
    """Load every *.csv in ``folder`` into wh_* tables. Returns {table: row_count}."""
    folder = Path(folder)
    csv_files = sorted(folder.glob("*.csv"))
    if not csv_files:
        raise FileNotFoundError(f"No CSV files in {folder}")

    counts: dict[str, int] = {}
    with conn:  # one transaction for the whole snapshot
        snapshot_id = db.record_snapshot(conn, SOURCE, folder, read_version(folder))
        for path in csv_files:
            header, rows = parse_csv(path.read_text(encoding="utf-8", errors="replace"))
            if not header:
                continue
            table = db.replace_raw_table(
                conn,
                source=SOURCE,
                file_name=path.stem,
                header=header,
                rows=rows,
                snapshot_id=snapshot_id,
            )
            counts[table] = len(rows)
    return counts
