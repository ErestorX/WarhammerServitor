"""Import + lookup tests on small invented fixtures (no real rules text)."""

from pathlib import Path

import pytest

from servitor import db, query
from servitor.sources import wahapedia

FIXTURES = Path(__file__).parent / "fixtures" / "wahapedia"


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.sqlite")
    wahapedia.import_snapshot(c, FIXTURES)
    yield c
    c.close()


def test_parse_drops_trailing_column_and_bom():
    header, rows = wahapedia.parse_csv("﻿a|b|\n1|2|\n")
    assert header == ["a", "b"]
    assert rows == [["1", "2"]]


def test_parse_joins_fields_with_line_breaks_and_keeps_quotes():
    text = 'id|name|text|\r\n1|A|first line\nsecond <b class="x">line</b>|\r\n2|B|"quoted"|\r\n'
    header, rows = wahapedia.parse_csv(text)
    assert header == ["id", "name", "text"]
    assert rows == [["1", "A", 'first line\nsecond <b class="x">line</b>'],
                    ["2", "B", '"quoted"']]


def test_import_records_snapshot_and_version(conn):
    snap = conn.execute("SELECT * FROM snapshots").fetchone()
    assert snap["source"] == "wahapedia"
    assert snap["source_version"] == "2026-12-01 10:00:00"
    assert db.has_table(conn, "wh_datasheets")


def test_reimport_replaces_tables(conn):
    wahapedia.import_snapshot(conn, FIXTURES)
    n = conn.execute("SELECT COUNT(*) FROM wh_datasheets").fetchone()[0]
    assert n == 5


def test_find_datasheets_exact_match_first(conn):
    hits = query.find_datasheets(conn, "Test Squad")
    assert hits[0]["name"] == "Test Squad"
    assert {h["name"] for h in hits} == {"Test Squad", "Test Squad Veterans"}


def test_find_datasheets_faction_filter(conn):
    assert query.find_datasheets(conn, "Squad", faction="Other")[0]["name"] == "Rival Squad"


def test_datasheet_text(conn):
    text = query.format_datasheet(query.datasheet(conn, "000001"))
    assert "Test Trooper" in text
    assert "Test gun" in text and "assault" in text
    assert "Re-roll & test.\nTwice." in text
    assert "10 models: 180" in text
    assert "YOUR UNIT COSTS:" in text


def _cost(*pairs):
    return [{"description": d, "cost": c} for d, c in pairs]


def test_dedupe_cost_lines_collapses_doubled_block():
    block = [("YOUR UNIT COSTS", ""), ("5 models", "85"), ("10 models", "170")]
    doubled = [p for p in block for _ in (0, 1)] + block
    assert query.dedupe_cost_lines(_cost(*doubled)) == _cost(*block)


def test_dedupe_cost_lines_keeps_meaningful_repeats():
    # Same header twice with different prices (e.g. Agents of the Imperium contexts).
    rows = _cost(("YOUR UNIT COSTS", ""), ("1 model", "110"),
                 ("YOUR UNIT COSTS", ""), ("1 model", "125"))
    assert query.dedupe_cost_lines(rows) == rows


def test_points_follow_line_order(conn):
    text = query.format_datasheet(query.datasheet(conn, "000001"))
    assert text.index("YOUR UNIT COSTS:") < text.index("5 models: 90")


def test_missing_column_message(conn):
    conn.execute("DROP TABLE wh_factions")
    conn.execute("CREATE TABLE wh_factions (faction_code TEXT)")
    with pytest.raises(LookupError, match="Actual columns"):
        query.list_factions(conn)


def test_chapter_keyword_includes_generic_units_only(conn):
    names = {h["name"] for h in query.find_datasheets(conn, "Squad", faction="Red Chapter")}
    assert names == {"Test Squad", "Test Squad Veterans", "Red Squad"}


def test_unknown_faction_raises(conn):
    with pytest.raises(LookupError, match="No faction"):
        query.find_datasheets(conn, "Squad", faction="Nope")
