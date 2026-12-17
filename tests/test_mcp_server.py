"""MCP server tests: real MCP client (in-process) against invented fixtures."""

import asyncio
from pathlib import Path

import pytest
from mcp import Client

from servitor import build, db, mcp_server
from servitor.sources import wahapedia, wahapedia_rules

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    path = tmp_path_factory.mktemp("mcp") / "servitor.sqlite"
    conn = db.connect(path)
    wahapedia_rules.import_rules(conn, FIXTURES / "wahapedia_rules")
    wahapedia_rules.import_factions(conn, FIXTURES / "wahapedia_factions")
    wahapedia.import_snapshot(conn, FIXTURES / "wahapedia_build" / "v1")
    build.build(conn)
    conn.close()
    return path


@pytest.fixture
def call(database, monkeypatch):
    monkeypatch.setattr(mcp_server, "DB_PATH", database)

    def run(tool, **args):
        async def go():
            async with Client(mcp_server.server) as client:
                return await client.call_tool(tool, args)
        return asyncio.run(go())
    return run


def text(result):
    return "\n".join(p.text for p in result.content if p.type == "text")


def test_tools_are_listed_and_read_only_but_actions():
    async def go():
        async with Client(mcp_server.server) as client:
            return (await client.list_tools()).tools
    tools = {t.name: t for t in asyncio.run(go())}
    assert set(tools) == {"search_rules", "get_rule", "get_rule_image", "get_datasheet",
                          "get_detachment", "list_detachments", "list_factions", "get_points",
                          "validate_army_list", "rules_changes", "mathhammer_unit",
                          "mathhammer_options", "mathhammer_duel", "mathhammer_list_matchup",
                          "mathhammer_plan_targets", "mathhammer_sequence",
                          "mathhammer_charge", "app_context", "app_lists", "app_list",
                          "auspex_state", "optimizer_results", "optimizer_plan",
                          "optimizer_tests", "holomap_game", "holomap_relations", "score_sheet",
                          "cogitator_estimate", "meta_factions", "meta_faction",
                          "meta_archetypes", "meta_trends", "meta_lists", "open_auspex",
                          "show_in_faction_review", "add_optimizer_test", "place_unit",
                          "action_status"}
    # only the Command Center actions change anything, each after the user accepts in the app
    actions = {"open_auspex", "show_in_faction_review", "add_optimizer_test", "place_unit"}
    assert {n for n, t in tools.items() if not t.annotations.read_only_hint} == actions
    assert {n for n, t in tools.items() if t.annotations.destructive_hint} == {"place_unit"}
    assert "query_text" in tools["search_rules"].input_schema["properties"]


def test_search_and_get_rule(call):
    found = text(call("search_rules", query_text="widget"))
    assert "01.01 | Widgets | heading" in found
    rule = text(call("get_rule", rule="01.01"))
    assert rule.startswith("# 01.01  Widgets")
    assert "Q: Can a widget be a gadget?\nA: No." in rule
    assert "Source: https://wahapedia.ru/wh40k11ed/the-rules/core-rules/#Widgets" in rule
    assert "No rules entry matches" in text(call("get_rule", rule="zzz qqq"))


def test_rule_image_without_local_file(call):
    out = text(call("get_rule_image", rule="01.01"))
    assert "WIDGET RANGE" in out and "not downloaded locally" in out
    assert "has 1 image(s)" in text(call("get_rule_image", rule="01.01", index=3))


def test_detachments_points_and_factions(call):
    det = text(call("get_detachment", name="Widget Host"))
    assert det.startswith("# Widget Host  (Test Legion)")
    assert "2DP; force dispositions: Take and Hold, Disruption; unique: GADGETS" in det
    assert "Shiny Gear (15 pts" in det and "WIDGET SURGE (1CP" in det
    assert "- Widget Host: 2DP" in text(call("list_detachments", faction="TST"))
    assert "TST | Test Legion | test-faction" in text(call("list_factions"))
    points = text(call("get_points", name="Test Squad"))
    assert "copies 1-2:\n- 5 models: 90" in points and "+5 per Storm Shield" in points


def test_datasheet(call):
    sheet = text(call("get_datasheet", name="Test Squad"))
    assert sheet.startswith("# Test Squad")
    assert "copies 3+:" in sheet


def test_validate_text_and_toml_lists(call):
    gw = ("My list (2,000 Points)\n\nTest Legion\nWidget Host (2 Detachment Points)\n"
          "Strike Force (2,000 Points)\n\nCHARACTERS\n\nTest Captain (85 Points)\n• Warlord\n"
          "• Enhancements: Shiny Gear\n\nOTHER DATASHEETS\n\nTest Squad (90 Points)\n"
          "• 5x Test Trooper\n◦ 5x Test gun\n")
    report = text(call("validate_army_list", army_list=gw))
    assert "[imported: text]" in report and "VALID" in report
    assert "the list says 85 points, the data gives 85" not in report
    toml = ('faction = "Test Legion"\nbattle_size = "Incursion"\ndetachments = ["Widget Host"]\n'
            '[[unit]]\nname = "Test Captain"\nwarlord = true\n')
    assert "\nVALID" in text(call("validate_army_list", army_list=toml))
    assert "Cannot read the TOML roster" in text(call(
        "validate_army_list", army_list='name = "x"\n[[unit]]\nname = "A"\n'))


def test_missing_database_is_explained(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "DB_PATH", tmp_path / "empty.sqlite")

    async def go():
        async with Client(mcp_server.server) as client:
            return await client.call_tool("get_detachment", {"name": "x"})
    assert "servitor fetch --import" in text(asyncio.run(go()))
