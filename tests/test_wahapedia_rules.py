"""Rules page parser + lookup tests on an invented fixture page (no real rules text)."""

from pathlib import Path

import pytest

from servitor import db, query
from servitor.sources import wahapedia_rules

FIXTURES = Path(__file__).parent / "fixtures" / "wahapedia_rules"


@pytest.fixture
def parsed():
    html = (FIXTURES / "core-rules.html").read_text(encoding="utf-8")
    return wahapedia_rules.parse_page(html, "core-rules")


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.sqlite")
    wahapedia_rules.import_rules(c, FIXTURES)
    yield c
    c.close()


def _by_number(rules, number):
    return next(r for r in rules if r.number == number)


def test_page_version_and_numbers(parsed):
    rules, version = parsed
    assert version == "June 2026"
    assert [r.number for r in rules] == ["01", "01.01", "01.01.01", "01.02", "01.03", "01.04"]


def test_skips_navigation_tooltips_ads_and_fluff(parsed):
    rules, _ = parsed
    text = "\n".join(r.text for r in rules)
    assert "Tooltip copy" not in text and "ADVERT" not in text and "Fluff" not in text
    assert "Contents" not in text and "Test Core Rules" not in text
    assert all(r.title not in ("Books", "BASIC RULES") for r in rules)


def test_rule_text_keeps_lists_and_subheadings(parsed):
    rules, _ = parsed
    widgets = _by_number(rules, "01.01")
    assert widgets.title == "Widgets" and widgets.parent_number == "01"
    assert '- First point.\n\n- Second point.' in widgets.text
    assert "REGAINING WIDGETS\nRemove a gadget." in widgets.text
    # Unnumbered plain h3 is a sub-heading of the rule above, not a new rule.
    assert "Rotating a Widget\n\nWidgets can be rotated." in widgets.text
    assert "This widget is within range" not in widgets.text  # moved to the image


def test_faq_errata_and_images(parsed):
    rules, _ = parsed
    widgets = _by_number(rules, "01.01")
    assert widgets.faqs == [("Can a widget be a gadget?", "No.")]
    assert widgets.images == [{
        "url": "https://wahapedia.ru/wh40k11ed/img/ex1.png",
        "caption": "WIDGET RANGE",
        "description": "This widget is within range.",
    }]
    gadgets = _by_number(rules, "01.02")
    assert gadgets.errata == [("Gadget Change", "Gadget text.")]
    assert "FAQ" not in widgets.text and "Gadget Change" not in gadgets.text


def test_action_cards_and_abilities(parsed):
    rules, _ = parsed
    move = _by_number(rules, "01.03")
    assert (move.kind, move.title, move.anchor) == ("action", "TWIRL MOVE", "TWIRL-MOVE")
    assert "EFFECT: The unit twirls." in move.text
    boss = _by_number(rules, "01.04")
    assert (boss.kind, boss.title, boss.aliases) == ("ability", "BOSS / HELPER", ["01.05"])
    assert boss.anchor == "TWIRL-MOVE"  # nearest anchor above: abilities have none


def test_import_and_lookup_by_number(conn):
    hits = query.find_rules(conn, "01.05")  # alias number
    assert [h["title"] for h in hits] == ["BOSS / HELPER"]
    text = query.format_rule(query.rule(conn, query.find_rules(conn, "01.01")[0]["id"]))
    assert "Source: https://wahapedia.ru/wh40k11ed/the-rules/core-rules/#Widgets" in text
    assert "Q: Can a widget be a gadget?\nA: No." in text
    assert "- WIDGET RANGE: This widget is within range." in text
    assert "- 01.01.01 Widget Detail" in text


def test_full_text_search_stems_and_ignores_stopwords(conn):
    hits = query.find_rules(conn, "can I twirling")
    assert hits[0]["number"] == "01.03"


def test_reimport_replaces_rules(conn):
    wahapedia_rules.import_rules(conn, FIXTURES)
    assert conn.execute("SELECT COUNT(*) FROM rules").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM rules_fts").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM rule_faqs").fetchone()[0] == 1


# --- Mission pages (cards, layouts) ----------------------------------------------------

MISSIONS = Path(__file__).parent / "fixtures" / "wahapedia_missions"


@pytest.fixture
def missions():
    html = (MISSIONS / "test-missions.html").read_text(encoding="utf-8")
    return {(r.kind, r.title): r for r in wahapedia_rules.parse_page(html, "test-missions")[0]}


def test_mission_page_entries_and_skipped_generator(missions):
    assert ("primary_mission", "GENERATOR COPY") not in missions
    assert missions["heading", "Roll Dice"].text == "Roll off: the winner goes first."
    faq = missions["heading", "FAQ"].faqs
    assert faq == [("Does the widget score at the end of the battle?", "Yes.")]


def test_primary_mission_scoring_lines(missions):
    card = missions["primary_mission", "WIDGET GRAB"]
    assert card.anchor == "Primary-Mission-deck"
    assert "Fluff" not in card.text
    assert "ANY BATTLE ROUND\n\nWHEN: End of your turn." in card.text
    assert "- For each widget you control. -> 3VP" in card.text
    assert "- + If you control your home widget. -> +2VP (CUMULATIVE)" in card.text
    assert "- OR You control every widget. -> 6VP" in card.text
    assert "POKE" in card.text and "STARTS: Your Shooting phase." in card.text
    assert "Force dispositions: yours Hold Fast, opponent's Run Around." in card.text


def test_secondary_fixed_tactical_and_other_cards(missions):
    sec = missions["secondary_mission", "SPREAD OUT"]
    assert sec.text.startswith("Can be selected as a Fixed Mission.")
    assert "- You are in three corners. -> 2VP (FIXED) / 3VP (TACTICAL)" in sec.text
    fd = missions["force_disposition", "Hold Fast"]
    assert fd.text == "- Hold Fast vs opponent Run Around: WIDGET GRAB"
    dep = missions["deployment", "FLAT LINES"]
    assert dep.images[0]["url"].endswith("/maps/cards/Test_FlatLines.png")


def test_layouts_from_generator_script(missions):
    layouts = sorted(t for k, t in missions if k == "layout")
    assert layouts == ["Hold Fast vs Run Around: Layout A", "Hold Fast vs Run Around: Layout B"]
    a = missions["layout", "Hold Fast vs Run Around: Layout A"]
    assert a.images[0]["url"] == "https://wahapedia.ru/wh40k11ed/img/maps/layouts/01_Test_A.png"


def test_identical_entries_on_two_pages_are_merged(tmp_path):
    for name in ("deck-a", "deck-b"):
        (tmp_path / f"{name}.html").write_text(
            (MISSIONS / "test-missions.html").read_text(encoding="utf-8"), encoding="utf-8")
    c = db.connect(tmp_path / "test.sqlite")
    wahapedia_rules.import_rules(c, tmp_path)
    hits = query.find_rules(c, "", kind="deployment")
    assert [(h["title"], h["page"], h["also_on"]) for h in hits] == [
        ("FLAT LINES", "deck-a", ["deck-b"])]
    sheet = query.format_rule(query.rule(c, query.find_rules(c, "widget grab")[0]["id"]))
    assert sheet.startswith("# WIDGET GRAB  [primary mission]")
    c.close()


# --- Faction front pages ------------------------------------------------------------

FACTIONS = Path(__file__).parent / "fixtures" / "wahapedia_factions"


@pytest.fixture
def faction():
    html = (FACTIONS / "test-faction.html").read_text(encoding="utf-8")
    rules, version = wahapedia_rules.parse_page(html, "test-faction", faction=True)
    return {(r.kind, r.title): r for r in rules}, rules, version


def test_faction_version_is_latest_book_date(faction):
    assert faction[2] == "September 2026"


def test_faction_skips_lists_boarding_crusade_and_footer(faction):
    entries, rules, _ = faction
    text = "\n".join(r.text for r in rules)
    for gone in ("navigation", "WIDGET (12)", "Legendary", "Boarding", "Crusade", "©", "Fluff"):
        assert gone not in text
    assert all(r.title not in ("Keywords", "Crusade Rules", "Widget Points") for r in rules)


def test_faction_faq_and_army_rule(faction):
    entries, _, _ = faction
    assert entries["heading", "FAQ"].faqs == [("Does a widget stack?", "No.")]
    rule = entries["army_rule", "Widget Pride"]
    assert rule.section == "Army Rules"
    assert rule.text == "Each widget gets +1 pride."
    assert rule.errata == [("Army Rules, Widget Pride", "Change to: +1 pride.")]


def test_detachment_enhancement_and_stratagem(faction):
    entries, rules, _ = faction
    det = entries["detachment", "Widget Host"]  # outside #wahMainContent: still parsed
    assert det.text == ("UNIQUE: GADGETS\nCost: 2DP\nForce dispositions: Take and Hold, "
                        "Disruption\n\nHost Rule\nWidgets in this host get +1 to hit.")
    enh = entries["enhancement", "Shiny Gear"]
    assert (enh.section, enh.text) == ("Widget Host", "Cost: 15 pts\n\nWIDGET model only. "
                                                      "The bearer shines.")
    assert enh.errata == [("Widget Host Detachment, Shiny Gear Enhancement",
                           "Change to: shines brightly.")]
    strat = entries["stratagem", "WIDGET SURGE"]
    assert strat.section == "Widget Host"
    assert strat.text.startswith("1CP\n\nWidget Host – Battle Tactic Stratagem\n\nWHEN:")
    # same-named stratagem of another detachment: its erratum is not this one's
    assert strat.errata == [("Widget Hots Detachment, Widget Surge Stratagem",
                             "Typo in the title: kept."),
                            ("Surge Doctrine Detachment Rule",
                             "Names a rule, not a detachment: kept.")]
    overview = rules[0]
    assert overview.kind == "detachments_overview"
    assert overview.text.endswith(
        "- Widget Host: 2DP; force dispositions: Take and Hold, Disruption; unique: GADGETS")


def test_import_factions_urls_and_sections(tmp_path):
    c = db.connect(tmp_path / "test.sqlite")
    wahapedia_rules.import_factions(c, FACTIONS)
    hit = query.find_rules(c, "widget surge")[0]
    assert hit["section"] == "Widget Host"
    text = query.format_rule(query.rule(c, hit["id"]))
    assert "Section: Widget Host (test-faction)" in text
    assert "Source: https://wahapedia.ru/wh40k11ed/factions/test-faction/#WIDGET-SURGE" in text
    c.close()
