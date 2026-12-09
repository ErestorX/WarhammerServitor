"""Normalized layer + history tests on invented fixtures (no real rules text).

wahapedia_build/v1 and v2 are two exports a month apart: in v2 the Test Squad's
10-model price (copies 1-2) goes 180 -> 190 and the Shiny Gear enhancement 15 -> 20.
"""

from pathlib import Path

import pytest

from servitor import build, db, history, query
from servitor.sources import wahapedia, wahapedia_rules

FIXTURES = Path(__file__).parent / "fixtures"
V1, V2 = FIXTURES / "wahapedia_build" / "v1", FIXTURES / "wahapedia_build" / "v2"


def _cost(*pairs):
    return [{"description": d, "cost": c} for d, c in pairs]


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.sqlite")
    wahapedia_rules.import_factions(c, FIXTURES / "wahapedia_factions")
    wahapedia.import_snapshot(c, V1)
    build.build(c)
    yield c
    c.close()


# --- points parser ---------------------------------------------------------------------

def test_parse_costs_tiers_and_wargear():
    units, wargear, problems = build.parse_costs(_cost(
        ("YOUR 1ST TO 2ND UNITS COST", ""), ("5 models", "90"),
        ("YOUR 3RD+ UNIT COSTS", ""), ("5 models", "100"),
        ("YOUR 1ST UNIT COSTS", ""), ("1 model", "50"),
        ("WARGEAR OPTIONS", ""), ("per Storm Shield", "5")))
    assert problems == []
    assert [(u.copies_from, u.copies_to, u.models_min, u.points) for u in units] == [
        (1, 2, 5, 90), (3, None, 5, 100), (1, 1, 1, 50)]
    assert [(w.option, w.points) for w in wargear] == [("Storm Shield", 5)]


def test_parse_costs_compositions_inherited_by_position():
    comp = '<div class="dsHeaderComp">{}</div>'
    units, _, problems = build.parse_costs(_cost(
        ("YOUR 1ST TO 2ND UNITS COST", ""),
        (comp.format("3 Riders"), ""), (comp.format("0 Wolves"), ""), ("3 models", "85"),
        (comp.format("3 Riders"), ""), (comp.format("3 Wolves"), ""), ("6 models", "115"),
        ("YOUR 3RD+ UNIT COSTS", ""), ("3 models", "95"), ("6 models", "125")))
    assert problems == []
    assert [(u.copies_from, u.composition, u.points) for u in units] == [
        (1, "3 Riders; 0 Wolves", 85), (1, "3 Riders; 3 Wolves", 115),
        (3, "3 Riders; 0 Wolves", 95), (3, "3 Riders; 3 Wolves", 125)]


def test_parse_costs_contexts_ranges_and_problems():
    units, wargear, problems = build.parse_costs(_cost(
        ('<div class="dsHeaderAoI">Assigned Agent</div>', ""), ("YOUR UNIT COSTS", ""),
        ("6-10 models", "140"), ("WARGEAR OPTIONS", ""), ("per Psycannon", "5"),
        ("something odd", "7")))
    assert [(u.context, u.models_min, u.models_max) for u in units] == [("Assigned Agent", 6, 10)]
    assert wargear[0].context == ""  # extras apply whatever the context
    assert problems and "something odd" in problems[0]


# --- build -----------------------------------------------------------------------------

def test_build_excludes_legends_boarding_and_outdated_core(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM datasheets")}
    assert names == {"Test Squad", "Test Captain", "Agent Team"}  # Old Walker is Legends
    assert [r[0] for r in conn.execute("SELECT name FROM detachments")] == ["Widget Host"]
    assert [r[0] for r in conn.execute("SELECT name FROM enhancements")] == ["Shiny Gear"]
    strats = {r[0] for r in conn.execute("SELECT name FROM stratagems")}
    assert strats == {"WIDGET SURGE", "COMMAND RE-ROLL"}  # not NEW ORDERS / moves / boarding
    links = conn.execute("SELECT * FROM stratagem_datasheets").fetchall()
    assert sorted(tuple(r) for r in links) == [("S1", "000001"), ("S2", "000001")]
    assert [tuple(r) for r in conn.execute("SELECT * FROM leader_attachments")] == [
        ("000002", "000001")]


def test_build_clean_text_numbers_and_multiline_fields(conn):
    squad = conn.execute("SELECT loadout, keywords, faction_keywords FROM datasheets "
                         "WHERE id = '000001'").fetchone()
    assert tuple(squad) == ("Each model has a test gun.", "Infantry", "Test Legion")
    model = conn.execute("SELECT move_in, toughness, save, invuln, wounds, leadership "
                         "FROM models WHERE datasheet_id = '000002'").fetchone()
    assert tuple(model) == (6, 4, 3, 4, 5, 6)
    strat = conn.execute("SELECT cp, description FROM stratagems WHERE id = 'S1'").fetchone()
    assert tuple(strat) == (1, "WHEN: Your Shooting phase.")
    enh = conn.execute("SELECT description FROM enhancements").fetchone()[0]
    assert enh == "WIDGET model only.\nShines."


def test_build_links_rules_entries_and_reports_gaps(conn):
    det = conn.execute("SELECT dp, force_dispositions, unique_tag, rule_key FROM detachments"
                       ).fetchone()
    assert tuple(det) == (2, "Take and Hold, Disruption", "GADGETS",
                          "test-faction|detachment|Widget Host||Widget Host")
    assert conn.execute("SELECT rule_key FROM enhancements").fetchone()[0] == \
        "test-faction|enhancement|Widget Host||Shiny Gear"
    assert conn.execute("SELECT rule_key FROM stratagems WHERE id = 'S1'").fetchone()[0] == \
        "test-faction|stratagem|Widget Host||WIDGET SURGE"
    pride = conn.execute("SELECT rule_key FROM datasheet_abilities WHERE name = 'Widget Pride'"
                         ).fetchone()[0]
    assert pride == "test-faction|army_rule|Army Rules||Widget Pride"
    issues = {(a, i) for a, i, _ in conn.execute("SELECT * FROM build_issues")}
    # No core rules page imported in this test: core links are reported, not guessed.
    assert ("abilities", "Deep Strike") in issues and ("stratagems", "COMMAND RE-ROLL") in issues


def test_points_rows(conn):
    rows = query.current_prices(conn, "unit", "000004")
    assert [(r["context"], r["composition"], r["points"]) for r in rows] == [
        ("AGENTS OF THE IMPERIUM Detachment", "1 Leader; 4 Agents", 60),
        ("Assigned Agent", "", 75)]
    dp = query.current_prices(conn, "detachment", "D1")
    assert [r["points"] for r in dp] == [2]
    text = "\n".join(query.format_prices(query.current_prices(conn, "unit", "000001")
                                         + query.current_prices(conn, "wargear", "000001")))
    assert text == ("  copies 1-2:\n- 5 models: 90\n- 10 models: 180\n  copies 3+:\n"
                    "- 5 models: 100\n- 10 models: 200\n- +5 per Storm Shield")


# --- history ---------------------------------------------------------------------------

def test_points_history_across_exports(conn):
    wahapedia.import_snapshot(conn, V2)
    counts = build.build(conn)
    assert (counts["points changed"], counts["points new"], counts["points removed"]) == (2, 0, 0)
    hist = query.price_history(conn, "unit", "000001")
    ten = [(r["points"], r["valid_from"], r["valid_to"]) for r in hist
           if r["models_min"] == 10 and r["copies_from"] == 1]
    assert ten == [(180, "2026-11-01", "2026-12-01"), (190, "2026-12-01", None)]
    report = query.format_changes(query.changes(conn, "2026-11-15"), "2026-11-15")
    assert "changed: Test Squad [unit / copies 1-2 / 10 models] 180 -> 190" in report
    assert "changed: Shiny Gear [enhancement] 15 -> 20" in report


def test_rebuild_same_export_keeps_history_flat(conn):
    before = conn.execute("SELECT COUNT(*) FROM points").fetchone()[0]
    counts = build.build(conn)
    assert (counts["points changed"], counts["points new"]) == (0, 0)
    assert conn.execute("SELECT COUNT(*) FROM points").fetchone()[0] == before


def test_older_export_does_not_rewrite_history(conn):
    wahapedia.import_snapshot(conn, V2)
    build.build(conn)
    wahapedia.import_snapshot(conn, V1)  # going back in time
    build.build(conn)
    issues = [m for a, _, m in conn.execute("SELECT * FROM build_issues") if a == "points"]
    assert any("older than the points history" in m for m in issues)
    current = query.current_prices(conn, "enhancement", "E1")
    assert [r["points"] for r in current] == [20]


def test_history_sync_same_day_replaces_version(tmp_path):
    c = db.connect(tmp_path / "h.sqlite")
    c.execute("CREATE TABLE h (key TEXT, v INTEGER, content_hash TEXT, valid_from TEXT, "
              "valid_to TEXT)")
    row = lambda v: {"v": v, "content_hash": history.content_hash(v)}  # noqa: E731
    history.sync(c, "h", {"a": row(1), "b": row(1)}, "2026-01-01")
    history.sync(c, "h", {"a": row(2)}, "2026-02-01")          # a changed, b removed
    history.sync(c, "h", {"a": row(3)}, "2026-02-01")          # same-day correction
    assert [tuple(r) for r in c.execute(
        "SELECT key, v, valid_from, valid_to FROM h ORDER BY key, valid_from")] == [("a", 1, "2026-01-01", "2026-02-01"),
                                      ("a", 3, "2026-02-01", None),
                                      ("b", 1, "2026-01-01", "2026-02-01")]
    c.close()


def test_rules_history_records_text_changes(tmp_path):
    c = db.connect(tmp_path / "r.sqlite")
    page = (FIXTURES / "wahapedia_rules" / "core-rules.html").read_text(encoding="utf-8")
    for day, text in (("2026-06-01", page), ("2026-07-01", page.replace("Gadget text.",
                                                                          "New gadget text."))):
        folder = tmp_path / day
        folder.mkdir()
        (folder / "core-rules.html").write_text(text, encoding="utf-8")
        wahapedia_rules.import_rules(c, folder)
    rows = [tuple(r) for r in c.execute("SELECT text, valid_from, valid_to FROM rules_history "
                                        "WHERE title = 'Gadgets' ORDER BY valid_from")]
    assert rows == [("Gadget text.", "2026-06-01", "2026-07-01"),
                    ("New gadget text.", "2026-07-01", None)]
    report = query.format_changes(query.changes(c, "2026-06-15"), "2026-06-15")
    assert "changed: Gadgets (heading; core-rules)" in report
    c.close()
