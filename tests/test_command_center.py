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


def test_headless_and_missing_app(bridge_file):
    s = bridge_stub.Stub("headless")
    try:
        bridge_file.write_text(json.dumps(bridge_stub.discovery(s.live())))
        assert call("app_context").startswith("This needs Command Center open:")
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
