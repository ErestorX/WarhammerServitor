"""The Command Center tools against a stub bridge (tests/bridge_stub.py): discovery, liveness,
token, errors as text, and the headless bridge started on demand."""

import asyncio
import json
import os
import signal
import sys
from pathlib import Path

import pytest
from mcp import Client

import bridge_stub
from servitor import mcp_server


def call(tool, **args):
    async def go():
        async with Client(mcp_server.server) as client:
            r = await client.call_tool(tool, args)
            return "\n".join(p.text for p in r.content if p.type == "text")
    return asyncio.run(go())


@pytest.fixture
def bridge_file(tmp_path, monkeypatch):
    path = tmp_path / "servitor_bridge.json"
    monkeypatch.setenv("CC40K_BRIDGE_FILE", str(path))
    return path


@pytest.fixture
def stub(bridge_file):
    s = bridge_stub.Stub("app")
    bridge_file.write_text(json.dumps(bridge_stub.discovery(s.live())))
    yield s
    s.close()


def test_lists_and_context_from_the_live_app(stub):
    out = call("app_lists")
    assert "- Test Orks (Waaagh): Orks, War Horde, 300 pts, 2 units [demo]" in out
    assert "(source: Command Center Lists, saved, as of 2026-12-17 10:00)" in out
    out = call("app_list", name="Test Orks")
    assert "# Test Orks: orks, War Horde, 300 pts (NOT VALID)" in out
    assert "1: Meganobz, 215 pts (2nd copy)" in out
    assert "Warning: Declared 250 pts" in out
    assert call("app_list", name="Nope") == \
        "No list named 'Nope'. Valid names: Test Orks."
    out = call("app_context")
    assert out.startswith("# The user is in Command Center's Armies Auspex")
    assert "- selected (attacker): Meganobz = list 'Test Orks', unit index 1" in out
    assert "phase: fight" in out


def test_auspex_results_and_relations(stub):
    out = call("auspex_state")
    assert out.startswith("# Armies Auspex: Meganobz -> Boyz, fight")
    assert "Attacker: Meganobz = list 'Test Orks', unit index 1: 3 Meganobz" in out
    assert "  stratagems used: Command Re-Roll" in out
    assert "  already lost: Boy#0" in out
    assert "Situation: in range (no distance), attacker.charged" in out
    assert "wiped out 12.0%" in out
    assert "- 3x Power Klaw: A3 4+ S10 AP-2 D2 vs T5 Sv 5+; rules applied: Waaagh! -> 9.50" in out
    out = call("optimizer_results", a="Test Orks", b="Test Orks", phase="fight")
    assert "(1 of 40 cells)" in out
    assert "- [ab] Meganobz -> Boyz (fight; Klaws, charged / default): 69.0 pts (32.1/100)" in out
    assert ("/v1/optimizer/results", {"a": "Test Orks", "b": "Test Orks", "phase": "fight",
                                      "limit": "60"}) in stub.requests
    out = call("holomap_relations", a="Test Orks", b="Test Orks", board="A1",
               list_name="Test Orks", index=1, role="attacker")
    assert out.startswith("# Test Orks:1 on board A1")
    assert "- [defender] Boyz (Test Orks, 0): 7.2\", visible, cover; in range: 18\" yes" in out


def test_meta_with_samples(stub):
    out = call("meta_factions")
    assert "- Blood Angels [space_marines/blood_angels]: 4.0%, 50 lists, win rate 52.0% ± 2.5 " \
           "(400 results, 1500 games)" in out
    assert "Meta database: 3 results, invented" in out
    out = call("meta_faction", faction="blood angels", top=5)
    assert out.startswith("# Blood Angels in the meta (all results)")
    assert "- Wing Assault: 75.0%, win rate 55.0% ± 3.0 (300 results, 1100 games)\n" in out
    # under 30 results: flagged, whatever the app says
    assert "- Rare Host: 3.0%, win rate 80.0% ± 12.0 (12 results, 40 games) " \
           "[small sample: not conclusive]" in out
    assert "No faction in the meta matches 'Elves'" in call("meta_faction", faction="Elves")


def test_actions_wait_for_the_user(stub, monkeypatch):
    from servitor.command_center import client
    monkeypatch.setattr(client, "ACTION_POLL", 0.01)
    out = call("open_auspex", attacker_list="Test Orks", attacker_index=1,
               defender_list="Test Orks", defender_index=0, phase="fight",
               flags=["attacker.charged"], stratagems=["Command Re-Roll"])
    # the app's own description of the action replaces the Servitor's
    assert out == "Done in Command Center: open auspex (as the app says it). (ok)"
    assert stub.actions["act-1"] == {"name": "open_auspex", "body": {
        "attacker": {"list": "Test Orks", "index": 1}, "defender": {"list": "Test Orks", "index": 0},
        "conditions": {"phase": "fight", "flags": ["attacker.charged"]},
        "stratagems": ["Command Re-Roll"]}}
    stub.decision = "declined"
    out = call("place_unit", a="Test Orks", b="Test Orks", board="A1", list_name="Test Orks",
               index=1, x=12, y=30.5, role="attacker")
    assert out.startswith("The user declined in Command Center: place unit")
    assert stub.actions["act-2"]["body"] == {"a": "Test Orks", "b": "Test Orks", "board": "A1",
                                             "unit": "Test Orks:1", "x": 12, "y": 30.5,
                                             "role": "attacker"}
    # no answer within the wait: the id to check later
    monkeypatch.setattr(client, "ACTION_WAIT", 0.05)
    stub.decision = "pending"
    out = call("add_optimizer_test", list_name="Test Orks", index=1,
               flags=["attacker.charged"], phases=["fight"])
    assert 'Check later with action_status("act-3")' in out
    assert stub.actions["act-3"]["body"] == {"list": "Test Orks", "index": 1, "role": "attacker",
                                             "test": {"flags": ["attacker.charged"],
                                                      "phases": ["fight"]}}
    stub.decision = "accepted"
    assert call("action_status", action_id="act-3").startswith("The user accepted")


def test_headless_and_missing_app(bridge_file):
    s = bridge_stub.Stub("headless")
    try:
        bridge_file.write_text(json.dumps(bridge_stub.discovery(s.live())))
        assert call("app_context").startswith("This needs Command Center open:")
        assert call("auspex_state").startswith("This needs Command Center open:")
        assert call("show_in_faction_review", faction="orks", kind="datasheet",
                    name="Boyz").startswith("This needs Command Center open:")
        assert "Test Orks" in call("app_lists")
    finally:
        s.close()
    # the file names a bridge that is gone, and no headless command: not running
    assert call("app_lists") == "Command Center isn't running."
    bridge_file.write_text(json.dumps({**bridge_stub.discovery(None), "api": 2}))
    assert "bridge API 2" in call("app_lists")
    bridge_file.unlink()
    assert "Command Center isn't set up on this computer" in call("app_lists")


def test_wrong_token_is_an_error_not_a_crash(stub, bridge_file):
    bridge_file.write_text(json.dumps(bridge_stub.discovery({**stub.live(), "token": "x"})))
    assert call("app_lists") == "Command Center isn't running."  # health refused too


def test_headless_bridge_started_on_demand(bridge_file):
    script = Path(bridge_stub.__file__)
    bridge_file.write_text(json.dumps(bridge_stub.discovery(
        None, [sys.executable, str(script), str(bridge_file)])))
    try:
        assert "Test Orks" in call("app_lists")
        assert json.loads(bridge_file.read_text())["live"]["mode"] == "headless"
        assert call("app_context").startswith("This needs Command Center open:")
    finally:
        live = json.loads(bridge_file.read_text()).get("live")
        if live:
            os.kill(live["pid"], signal.SIGTERM)
