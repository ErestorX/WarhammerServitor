"""Text list import: real GW app / NewRecruit exports (structure only) and invented lists
validated against the invented faction of test_army.py."""

from pathlib import Path

from servitor.army.importer import detect_format, parse_list, split_detachments, validate_text
from servitor.army.roster import load_roster, roster_to_toml
from test_army import conn  # noqa: F401  (module-scoped fixture: invented faction database)

LISTS = Path(__file__).parent / "fixtures" / "lists"


def _read(name):
    return (LISTS / name).read_text(encoding="utf-8")


def test_gw_app_export_structure():
    imp = parse_list(_read("gw-app-iron-hands.txt"))
    r = imp.roster
    assert (imp.source_format, r.name, imp.stated_total) == ("gw-app", "Warcrimes wcw", 2000)
    assert (r.faction, imp.subfactions) == ("Space Marines", ["Iron Hands"])
    assert (r.detachments, imp.stated_dp) == (["Medusa's Wrath", "Phobos Shadow Force"], 3)
    assert (r.force_disposition, r.battle_size) == ("Purge the Foe", "Strike Force")
    assert imp.unread == [] and len(r.units) == 19 and not r.attachments_known
    feirros, librarian = r.units[1], r.units[2]
    assert (feirros.name, feirros.warlord, feirros.models) == ("Iron Father Feirros", True, None)
    assert (librarian.enhancement, librarian.stated_points) == ("Master of the Machine War", 100)
    eliminators = r.units[7]
    assert (eliminators.models, eliminators.composition) == (
        3, "1 Eliminator Sergeant; 2 Eliminator")
    assert eliminators.wargear["Las Fusil"] == 3  # all items until priced ones are picked
    assert sum(u.stated_points for u in r.units) == 2000


def test_newrecruit_export_structure():
    imp = parse_list(_read("newrecruit-iron-hands.txt"))
    r = imp.roster
    assert (imp.source_format, len(r.units), imp.unread) == ("newrecruit", 17, [])
    assert r.units[0].warlord and r.units[0].name == "Caanok Var"
    eradicators = next(u for u in r.units if u.name.startswith("Eradicator"))
    assert eradicators.models == 3
    assert eradicators.composition == ("1 Eradicator; 1 Eradicator Sergeant; "
                                       "1 Eradicator with Multi-melta")
    assert sum(u.stated_points for u in r.units) == 2000


def test_detect_format_and_split_detachments():
    assert detect_format("Exported with App Version: v2") == "gw-app"
    assert detect_format("Exported with New Recruit v38") == "newrecruit"
    assert detect_format("my list") == "text"
    known = {"hammer and anvil host", "widget host", "gadget host"}
    assert split_detachments("Widget Host, Gadget Host and Hammer and Anvil Host", known) == [
        "Widget Host", "Gadget Host", "Hammer and Anvil Host"]


GW_STYLE = """My test list (2,000 Points)

Test Legion
Widget Host (2 Detachment Points)
Take and Hold
Strike Force (2,000 Points)

CHARACTERS

Test Captain (75 Points)
• Warlord
• 1x Sword
• Enhancements: Shiny Gear

OTHER DATASHEETS

Test Squad (180 Points)
• 1x Test Sergeant
◦ 1x Rifle
• 9x Test Trooper
◦ 9x Rifle

Test Tank (110 Points)
• 1x Big Gun
• 1x Hull

Test Riders (170 Points)
• 6x Riders
◦ 6x Lance

Test Medic (40 Points)
• 1x Kit

Exported with App Version: v2.8.1 (1), Data Version: v995
"""


def test_validate_imported_list(conn):  # noqa: F811
    imp, res = validate_text(conn, GW_STYLE)
    assert res.ok, [f.message for f in res.findings]
    assert res.points == 75 + 180 + 110 + 170 + 40
    tank = next(ln for ln in res.lines if ln.unit.name == "Test Tank")
    assert tank.unit.wargear == {"Big Gun": 1} and tank.points == 110  # Hull is not priced
    riders = next(ln for ln in res.lines if ln.unit.name == "Test Riders")
    assert riders.points == 170  # "6x Riders" picks the 6 Riders / 0 Wolves price
    notes = " ".join(f.message for f in res.findings if f.severity == "note")
    assert "support unit and must be attached" in notes  # not an error: list can't say


def test_imported_points_differences_are_reported(conn):  # noqa: F811
    text = GW_STYLE.replace("Test Tank (110 Points)", "Test Tank (100 Points)").replace(
        "My test list (2,000 Points)", "My test list (1,990 Points)")
    _, res = validate_text(conn, text)
    notes = [f.message for f in res.findings if f.severity == "note"]
    assert any("Test Tank: the list says 100 points, the data gives 110" in n for n in notes)
    assert any("states 1990 points in total, the data gives 575" in n for n in notes)


LOOSE = """Test Legion
Strike Force
Widget Host (2 Detachment Points)

Test Captain [60 pts]
- Warlord
2x Test Squad (180 pts)
- 10x Test Trooper
  - 10x Rifle
Test Medic 40pts
Some random comment here
"""


def test_loose_hand_edited_list(conn):  # noqa: F811
    imp, res = validate_text(conn, LOOSE)
    names = [u.name for u in imp.roster.units]
    assert names == ["Test Captain", "Test Squad", "Test Squad", "Test Medic"]
    assert imp.roster.units[0].warlord
    assert [u.stated_points for u in imp.roster.units] == [60, 90, 90, 40]
    assert [u.models for u in imp.roster.units] == [None, 10, 10, None]  # copies share models
    assert any("Some random comment here" in f.message for f in res.findings
               if f.severity == "warning")


def test_roster_toml_round_trip(conn, tmp_path):  # noqa: F811
    imp = parse_list(GW_STYLE, conn)
    path = tmp_path / "list.toml"
    path.write_text(roster_to_toml(imp.roster), encoding="utf-8")
    again = load_roster(path)
    assert [(u.name, u.models, u.wargear, u.enhancement, u.warlord, u.stated_points)
            for u in again.units] == [
        (u.name, u.models, u.wargear, u.enhancement, u.warlord, u.stated_points)
        for u in imp.roster.units]
