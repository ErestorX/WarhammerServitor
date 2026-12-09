"""Army list validation tests on a small invented faction (no real rules text)."""

from pathlib import Path

import pytest

from servitor import build, db
from servitor.army.roster import RosterError, roster_from_dict
from servitor.army.validate import format_result, validate
from servitor.sources import wahapedia

H = '<div class="{}">{}</div>'
CSV = {
    "Last_update": [["last_update"], ["2026-11-01 10:00:00"]],
    "Factions": [["id", "name", "link"],
                 ["TST", "Test Legion", "https://x.invalid/factions/test-legion"],
                 ["AoI", "Agents", "https://x.invalid/factions/agents"],
                 ["OTH", "Other Host", "https://x.invalid/factions/other-host"]],
    "Source": [["id", "name", "type", "edition", "version", "errata_date", "errata_link"],
               ["1", "Test Book", "App", "11", "", "", ""]],
    "Datasheets": [
        ["id", "name", "faction_id", "source_id", "legend", "role", "loadout", "transport",
         "virtual", "is_support", "leader_head", "leader_footer", "damaged_w",
         "damaged_description", "link"],
        ["D01", "Test Captain", "TST", "1", "", "Character", "", "", "false", "false", "", "", "", "", ""],
        ["D02", "Test Squad", "TST", "1", "", "Battleline", "", "", "false", "false", "", "", "", "", ""],
        ["D03", "Test Hero", "TST", "1", "", "Epic Hero", "", "", "false", "false", "",
         "You can attach this model even if a Test Captain has already been attached.", "", "", ""],
        ["D04", "Test Tank", "TST", "1", "", "Vehicle", "", "", "false", "false", "", "", "", "", ""],
        ["D05", "Test Medic", "TST", "1", "", "Character", "", "", "false", "true", "", "", "", "", ""],
        ["D06", "Agent Team", "AoI", "1", "", "Infantry", "", "", "false", "false", "", "", "", "", ""],
        ["D07", "Rival Squad", "OTH", "1", "", "Infantry", "", "", "false", "false", "", "", "", "", ""],
        ["D08", "Test Riders", "TST", "1", "", "Mounted", "", "", "false", "false", "", "", "", "", ""],
        ["D09", "Test Outcast", "TST", "1", "", "Character", "", "", "false", "false", "", "", "", "", ""],
    ],
    "Datasheets_keywords": [["datasheet_id", "keyword", "model", "is_faction_keyword"]]
    + [[d, "Test Legion", "", "true"] for d in ("D01", "D02", "D03", "D04", "D05", "D08", "D09")]
    + [[d, "Imperium", "", "false"] for d in ("D01", "D02", "D03", "D04", "D05", "D06", "D08", "D09")]
    + [[d, "Character", "", "false"] for d in ("D01", "D03", "D05", "D09")]
    + [["D03", "Epic Hero", "", "false"], ["D02", "Battleline", "", "false"],
       ["D06", "Agents of the Imperium", "", "true"], ["D07", "Other Host", "", "true"]],
    "Abilities": [["id", "name", "legend", "faction_id", "description"],
                  ["L1", "Leader", "", "", ""], ["S1", "Support", "", "", ""]],
    "Datasheets_abilities": [
        ["datasheet_id", "line", "ability_id", "model", "name", "description", "type", "parameter"],
        ["D01", "1", "L1", "", "", "", "Core", ""], ["D03", "1", "L1", "", "", "", "Core", ""],
        ["D05", "1", "S1", "", "", "", "Core", ""], ["D09", "1", "L1", "", "", "", "Core", ""],
        ["D03", "2", "", "", "Destiny", "This model must be your WARLORD.", "Datasheet", ""],
        ["D09", "2", "", "", "Exile", "This model cannot be your WARLORD.", "Datasheet", ""],
    ],
    "Datasheets_leader": [["leader_id", "attached_id"],
                          ["D01", "D02"], ["D03", "D02"], ["D05", "D02"], ["D09", "D02"]],
    "Datasheets_models_cost": [
        ["datasheet_id", "line", "description", "cost"],
        ["D01", "1", "1 model", "60"], ["D02", "1", "5 models", "90"],
        ["D02", "2", "10 models", "180"], ["D03", "1", "1 model", "120"],
        ["D04", "1", "YOUR 1ST TO 2ND UNITS COST", ""], ["D04", "2", "1 model", "100"],
        ["D04", "3", "YOUR 3RD+ UNIT COSTS", ""], ["D04", "4", "1 model", "120"],
        ["D04", "5", "WARGEAR OPTIONS", ""], ["D04", "6", "per Big Gun", "10"],
        ["D05", "1", "1 model", "40"], ["D09", "1", "1 model", "50"],
        ["D06", "1", H.format("dsHeaderAoI", "AGENTS OF THE IMPERIUM Detachment"), ""],
        ["D06", "2", "5 models", "60"],
        ["D06", "3", H.format("dsHeaderAoI", "Assigned Agent"), ""], ["D06", "4", "5 models", "75"],
        ["D07", "1", "5 models", "80"],
        ["D08", "1", H.format("dsHeaderComp", "3 Riders"), ""],
        ["D08", "2", H.format("dsHeaderComp", "3 Wolves"), ""], ["D08", "3", "6 models", "115"],
        ["D08", "4", H.format("dsHeaderComp", "6 Riders"), ""],
        ["D08", "5", H.format("dsHeaderComp", "0 Wolves"), ""], ["D08", "6", "6 models", "170"],
    ],
    "Detachments": [["id", "faction_id", "name", "legend", "type", "dp", "force_disposition"],
                    ["DA", "TST", "Widget Host", "", "", "2", "Take and Hold, Disruption"],
                    ["DB", "TST", "Gadget Host", "", "", "1", "Purge the Foe"],
                    ["DC", "TST", "Big Host", "", "", "3", "Reconnaissance"],
                    ["DO", "OTH", "Rival Host", "", "", "1", "Disruption"]],
    "Detachment_abilities": [
        ["id", "faction_id", "name", "legend", "description", "detachment", "detachment_id"],
        ["R1", "TST", "Host Rule", "", "Your army must include at least one Test Squad unit.",
         "Widget Host", "DA"]],
    "Enhancements": [
        ["faction_id", "name", "id", "cost", "detachment", "detachment_id", "upgrade", "legend",
         "description", "support_leader"],
        ["TST", "Shiny Gear", "E1", "15", "Widget Host", "DA", "false", "", "Character only.", ""],
        ["TST", "Big Plating", "E2", "10", "Widget Host", "DA", "true", "", "Upgrade.", ""],
        ["TST", "Other Gear", "E3", "20", "Gadget Host", "DB", "false", "", "Gadget only.", ""],
        ["TST", "Third Gear", "E4", "5", "Widget Host", "DA", "false", "", "Character only.", ""],
    ],
    "Datasheets_enhancements": [["datasheet_id", "enhancement_id"],
                                ["D01", "E1"], ["D05", "E1"], ["D09", "E1"], ["D03", "E1"],
                                ["D04", "E2"], ["D02", "E2"], ["D01", "E3"], ["D01", "E4"],
                                ["D05", "E4"]],
}


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("army_export")
    for name, rows in CSV.items():
        text = "\n".join("|".join(r) + "|" for r in rows) + "\n"
        (folder / f"{name}.csv").write_text(text, encoding="utf-8")
    c = db.connect(folder / "test.sqlite")
    wahapedia.import_snapshot(c, folder)
    build.build(c)
    yield c
    c.close()


def roster(**changes):
    base = {
        "faction": "Test Legion",
        "battle_size": "Strike Force",
        "detachments": ["Widget Host"],
        "unit": [
            {"id": "cap", "name": "Test Captain", "warlord": True, "enhancement": "Shiny Gear",
             "attach_to": "squad"},
            {"id": "squad", "name": "Test Squad", "models": 10},
            {"id": "medic", "name": "Test Medic", "attach_to": "squad"},
        ],
    }
    base.update(changes)
    return roster_from_dict(base)


def units(*extra):
    """A minimal legal core (warlord + bodyguard) plus ``extra`` unit tables."""
    return [
        {"id": "cap", "name": "Test Captain", "warlord": True, "attach_to": "squad"},
        {"id": "squad", "name": "Test Squad", "models": 10},
        *extra,
    ]


def errors(result):
    return [f.message for f in result.findings if f.severity == "error"]


def test_valid_list_and_points(conn):
    res = validate(conn, roster())
    assert res.ok, format_result(res)
    assert res.points == 60 + 15 + 180 + 40  # captain + enhancement + squad + medic
    assert (res.dp, res.army_keyword) == (2, "test legion")
    notes = [f.message for f in res.findings if f.severity == "note"]
    assert any("must include at least one Test Squad" in n for n in notes)
    assert "VALID" in format_result(res)


def test_roster_file_errors():
    with pytest.raises(RosterError, match="battle_size"):
        roster_from_dict({"faction": "X"})
    with pytest.raises(RosterError, match="duplicate unit id"):
        roster_from_dict({"faction": "X", "battle_size": "Incursion",
                          "unit": [{"id": "a", "name": "A"}, {"id": "a", "name": "B"}]})


def test_faction_name_and_unknowns(conn):
    res = validate(conn, roster(faction="test-legion-typo"))
    assert any("not a faction keyword" in m for m in errors(res))
    res = validate(conn, roster(faction="TST"))  # Wahapedia faction id -> its keyword
    assert res.army_keyword == "test legion"
    res = validate(conn, roster(unit=units({"name": "Test Squd", "models": 5})))
    assert any("Unknown unit 'Test Squd'" in m and "Test Squad" in m for m in errors(res))


def test_detachment_rules(conn):
    res = validate(conn, roster(detachments=["Widget Host", "Gadget Host", "Rival Host",
                                             "Widget Host"], force_disposition="Reconnaissance"))
    errs = errors(res)
    assert any("'Rival Host' is not available" in m for m in errs)
    assert any("'Widget Host' selected more than once" in m for m in errs)
    assert any("'Reconnaissance' is not available" in m for m in errs)
    assert not any("DP" in m for m in errs)  # 2 + 1 = 3DP fits Strike Force
    res = validate(conn, roster(battle_size="Incursion", detachments=["Big Host"], unit=units()))
    assert not any("DP" in m for m in errors(res))  # a lone 3DP detachment in Incursion
    res = validate(conn, roster(battle_size="Incursion", detachments=["Widget Host", "Gadget Host"],
                                unit=units()))
    assert any("3DP; Incursion allows 2DP" in m for m in errors(res))


def test_unique_detachment_tag(conn):
    conn.execute("UPDATE detachments SET unique_tag = 'GADGETS' WHERE id IN ('DA', 'DB')")
    try:
        res = validate(conn, roster(detachments=["Widget Host", "Gadget Host"]))
        assert any("Only one GADGETS detachment" in m for m in errors(res))
    finally:
        conn.execute("UPDATE detachments SET unique_tag = NULL")


def test_copy_tiers_wargear_and_unit_limits(conn):
    tanks = [{"name": "Test Tank", "wargear": {"Big Gun": 1}} for _ in range(3)]
    res = validate(conn, roster(unit=units(*tanks)))
    assert [ln.points for ln in res.lines[2:]] == [110, 110, 130]
    assert "copy 3 (price for copies 3+)" in res.lines[4].price
    res = validate(conn, roster(unit=units(*tanks, {"name": "Test Tank"})))
    assert any("4 x Test Tank: the limit is 3" in m for m in errors(res))
    squads = [{"name": "Test Squad", "models": 5} for _ in range(5)]  # 6 in total: BATTLELINE x2
    assert not any("limit" in m for m in errors(validate(conn, roster(unit=units(*squads)))))
    res = validate(conn, roster(unit=units(*squads, {"name": "Test Squad", "models": 5})))
    assert any("7 x Test Squad: the limit is 6" in m for m in errors(res))
    res = validate(conn, roster(unit=units({"name": "Test Tank", "wargear": {"Laser": 1}})))
    assert any("no priced wargear 'Laser'" in m for m in errors(res))


def test_model_counts_and_compositions(conn):
    res = validate(conn, roster(unit=units({"name": "Test Squad", "models": 7})))
    assert any("cannot have 7 models (5, 10)" in m for m in errors(res))
    res = validate(conn, roster(unit=units({"name": "Test Riders", "models": 6})))
    assert any("set 'composition'" in m for m in errors(res))
    res = validate(conn, roster(unit=units({"name": "Test Riders", "models": 6,
                                            "composition": "6 Riders; 0 Wolves"})))
    assert res.ok and res.lines[-1].points == 170


def test_warlord_rules(conn):
    res = validate(conn, roster(unit=[{"name": "Test Squad", "models": 5}]))
    assert any("exactly one Warlord (0 marked)" in m for m in errors(res))
    res = validate(conn, roster(unit=units({"name": "Test Hero"})))
    assert any("Test Hero must be your Warlord" in m for m in errors(res))
    res = validate(conn, roster(unit=[{"name": "Test Outcast", "warlord": True}]))
    assert any("Test Outcast cannot be your Warlord" in m for m in errors(res))
    res = validate(conn, roster(unit=[{"name": "Test Squad", "models": 5, "warlord": True}]))
    assert any("is not a CHARACTER" in m for m in errors(res))


def test_attachments(conn):
    res = validate(conn, roster(unit=units({"id": "medic", "name": "Test Medic"})))
    assert any("support unit and must be attached" in m for m in errors(res))
    res = validate(conn, roster(unit=units({"name": "Test Medic", "attach_to": "nowhere"})))
    assert any("attach_to 'nowhere'" in m for m in errors(res))
    res = validate(conn, roster(unit=units({"id": "tank", "name": "Test Tank"},
                                           {"name": "Test Medic", "attach_to": "tank"})))
    assert any("Test Medic cannot lead Test Tank" in m for m in errors(res))
    res = validate(conn, roster(unit=units({"name": "Test Outcast", "attach_to": "squad"})))
    assert any("2 leader units attached to Test Squad (only one" in m for m in errors(res))
    res = validate(conn, roster(unit=[  # Test Hero's datasheet allows a second leader
        {"name": "Test Hero", "warlord": True, "attach_to": "squad"},
        {"name": "Test Captain", "attach_to": "squad"},
        {"id": "squad", "name": "Test Squad", "models": 10}]))
    assert res.ok and any("datasheet exception" in f.message for f in res.findings)


def test_enhancement_rules(conn):
    res = validate(conn, roster(unit=units({"name": "Test Medic", "enhancement": "Other Gear",
                                            "attach_to": "squad"})))
    assert any("'Other Gear' is not from a selected detachment" in m for m in errors(res))
    res = validate(conn, roster(unit=units({"name": "Test Tank", "enhancement": "Shiny Gear"})))
    errs = errors(res)
    assert any("Only CHARACTER units can be given Shiny Gear" in m for m in errs)
    res = validate(conn, roster(unit=units({"name": "Test Hero", "warlord": True,
                                            "enhancement": "Shiny Gear"})))
    assert any("EPIC HERO" in m for m in errors(res))
    res = validate(conn, roster(unit=[
        {"name": "Test Captain", "warlord": True, "enhancement": "Shiny Gear"},
        {"name": "Test Medic", "enhancement": "Shiny Gear", "attach_to": "squad"},
        {"id": "squad", "name": "Test Squad", "models": 10}]))
    assert any("Shiny Gear included 2 times (max 1)" in m for m in errors(res))


def test_upgrades_and_enhancement_limits(conn):
    tanks = [{"name": "Test Tank", "enhancement": "Big Plating"} for _ in range(3)]
    res = validate(conn, roster(unit=[
        {"name": "Test Captain", "warlord": True, "enhancement": "Shiny Gear"},
        {"name": "Test Medic", "enhancement": "Third Gear", "attach_to": "squad"},
        {"id": "squad", "name": "Test Squad", "models": 10}, *tanks]))
    assert res.ok, format_result(res)  # 3 x the same Upgrade count as one enhancement
    assert sum(ln.points for ln in res.lines[3:]) == 100 + 100 + 120 + 3 * 10
    res = validate(conn, roster(battle_size="Incursion", unit=[
        {"name": "Test Captain", "warlord": True, "enhancement": "Shiny Gear"},
        {"name": "Test Medic", "enhancement": "Third Gear", "attach_to": "squad"},
        {"id": "squad", "name": "Test Squad", "models": 10, "enhancement": "Big Plating"}]))
    errs = errors(res)
    assert any("3 enhancements; Incursion allows 2" in m for m in errs)
    assert any("Attached unit with 2 enhancements" in m for m in errs)
    res = validate(conn, roster(unit=units(*tanks, {"name": "Test Tank",
                                                    "enhancement": "Big Plating"})))
    assert any("Big Plating included 4 times (max 3)" in m for m in errors(res))


def test_other_factions_and_assigned_agents(conn):
    res = validate(conn, roster(unit=units({"name": "Agent Team"})))
    agent = res.lines[-1]
    assert (agent.points, agent.price) == (75, "5 models, Assigned Agent")
    assert any("Assigned Agents" in f.message and f.severity == "warning" for f in res.findings)
    res = validate(conn, roster(unit=units({"name": "Rival Squad", "models": 5})))
    assert any("Rival Squad cannot be included" in m for m in errors(res))


def test_points_limit_and_as_of_date(conn):
    squads = [{"name": "Test Squad", "models": 10} for _ in range(5)]
    tanks = [{"name": "Test Tank"} for _ in range(3)]
    riders = [{"name": "Test Riders", "models": 6, "composition": "6 Riders; 0 Wolves"}] * 3
    medic = {"name": "Test Medic", "attach_to": "squad"}
    res = validate(conn, roster(unit=units(*squads, *tanks, *riders, medic)))  # 2010 points
    assert any("points; Strike Force allows 2000" in m for m in errors(res))
    res = validate(conn, roster(), as_of="2026-10-01")  # before the first export
    errs = errors(res)
    assert any("No points value for Test Captain" in m for m in errs)
    assert any("No points value for Shiny Gear" in m for m in errs)
