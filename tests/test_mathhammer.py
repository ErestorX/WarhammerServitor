"""Mathhammer tools over the UWUr engine (skipped when uwur is not installed).

These run against UWUr's own database (../UWUr/UWUr_db), so they check behaviour that holds
across data refreshes (name matching, flags, output shape), not exact numbers."""

import asyncio
import importlib.util

import pytest

if importlib.util.find_spec("uwur") is None:  # installed but broken (e.g. a new dependency) fails
    pytest.skip("uwur is not installed", allow_module_level=True)

from mcp import Client  # noqa: E402

from servitor import mathhammer as mh  # noqa: E402
from servitor import mcp_server  # noqa: E402

INTERCESSORS = {"faction": "Space Marines", "unit": "Intercessors", "models": 10}
BOYZ = {"faction": "orks", "unit": "Boyz", "models": 20}


def call(tool, **args):
    async def go():
        async with Client(mcp_server.server) as client:
            r = await client.call_tool(tool, args)
            return "\n".join(p.text for p in r.content if p.type == "text")
    return asyncio.run(go())


def test_pick_matches_loosely_or_suggests():
    names = ["Intercessor Squad", "Heavy Intercessor Squad", "Boyz", "Nobz", "Terminator Squad",
             "Terminator Assault Squad", "Deathwatch Terminator Squad"]
    assert mh.pick("intercessors", names, "datasheet") == "Intercessor Squad"
    assert mh.pick("Terminators", names, "datasheet") == "Terminator Squad"
    assert mh.pick("BOYZ", names, "datasheet") == "Boyz"
    assert mh.pick("Nob", names, "datasheet") == "Nobz"
    with pytest.raises(LookupError, match="Did you mean: Boyz, Nobz"):
        mh.pick("Boyzz Nob", names, "datasheet")


def test_factions_and_model_counts():
    assert mh.resolve_view("Blood Angels") == "space_marines/blood_angels"
    assert mh.resolve_view("space marines") == "space_marines/_space_marines"
    assert mh.resolve_view("Orks") == "orks"
    with pytest.raises(LookupError, match="Factions: .*Aeldari"):
        mh.resolve_view("Elves")
    ds = mh.engine().datasheet("space_marines/_space_marines", "Intercessor Squad")
    counts = mh._counts(ds, 10, [])
    assert sum(counts.values()) == 10 and min(counts.values()) == 1  # 1 sergeant + 9


def test_duel_reports_result_funnel_and_rules():
    out = call("mathhammer_duel", attacker=INTERCESSORS, defender=BOYZ, distance=12, trials=500)
    assert out.startswith("# Intercessor Squad (10 models")
    assert "-> Boyz (20 models" in out and ", shooting" in out
    assert "models destroyed and" in out and "500 simulated attacks" in out
    assert "Funnel: 20.0 attacks" in out
    assert "rules applied: [HEAVY]" in out  # 24.16: not moved over 3", not engaged
    moved = call("mathhammer_duel", attacker=INTERCESSORS, defender=BOYZ, distance=12,
                 flags=["attacker.moved_over_3in", "attacker.flying"], trials=0)
    assert "[HEAVY]" not in moved and "estimate: no simulation" in moved
    assert "flag 'attacker.flying' is not tested by any rule" in moved


def test_support_and_allocation():
    sisters = {"faction": "Adepta Sororitas", "unit": "Battle Sisters Squad",
               "detachments": ["Army of Faith"], "support": [{"unit": "Immolator"}]}
    assert "target.marked: Purge and Cleanse (Immolator)" in call(
        "mathhammer_options", attacker=sisters, defender=BOYZ)
    out = call("mathhammer_duel", attacker=sisters, defender=BOYZ, distance=18,
               flags=["target.marked"], trials=200)
    assert "rules applied: Purge and Cleanse (Immolator)" in out
    terminators = {"faction": "Space Marines", "unit": "Terminators",
                   "attached": [{"unit": "Captain in Terminator Armour"}]}
    out = call("mathhammer_duel", defender=terminators, precision_target="captain",
               allocation=["Terminator#3"], trials=200,
               attacker={"faction": "Space Marines", "unit": "Eliminator Squad"})
    assert "chance to survive: Terminator#3 " in out
    assert "Captain In Terminator Armour (precision target)" in out
    # effects come only from the lists' rules: no ad-hoc buffs
    assert "extra_effects" in call("mathhammer_duel", defender=BOYZ,
                                   attacker={**BOYZ, "extra_effects": ["off: hit+1"]})


TERMINATORS = {"faction": "Space Marines", "unit": "Terminators",
               "attached": [{"unit": "Captain in Terminator Armour"}]}
MEGANOBZ = {"faction": "Orks", "unit": "Meganobz", "models": 3}


def test_sequence_charge_and_damaged_units():
    out = call("mathhammer_sequence", defender=TERMINATORS, trials=500, attacks=[
        {"attacker": {"faction": "Space Marines", "unit": "Hellblasters"}, "distance": 12},
        {"attacker": MEGANOBZ, "phase": "fight", "flags": ["attacker.charged"]}])
    assert out.startswith("# Hellblaster Squad then Meganobz -> Captain In Terminator Armour")
    assert "Destroyed by the end: " in out and "2. Meganobz (Power Klaw): " in out
    assert "Most likely end states:" in out
    charge = call("mathhammer_charge", unit=MEGANOBZ, distance=9)
    assert charge.startswith("Meganobz: 28% chance to make a 9\" charge (48% with a Command")
    hurt = {**TERMINATORS, "lost": ["Terminator#0", "Terminator#1"],
            "wounds_lost": {"Terminator#2": 2}}
    assert "(4 models, 13 wounds" in call("mathhammer_duel", attacker=MEGANOBZ, defender=hurt,
                                         phase="fight", trials=0)
    assert "has no model 'Nobody'" in call("mathhammer_duel", attacker=MEGANOBZ, phase="fight",
                                            defender={**TERMINATORS, "lost": ["Nobody"]})


def test_options_and_unit():
    out = call("mathhammer_options", attacker={**BOYZ, "unit": "Nobz"}, defender=INTERCESSORS,
               phase="fight")
    assert "- attacker.charged (standard)" in out and "Attacker:" in out and "stratagems:" in out
    assert "Command Re-Roll (1 CP)" in out
    unit = call("mathhammer_unit", faction="Necrons", unit="Lokhust Heavy Destroyer")
    assert unit.startswith("# Lokhust Heavy Destroyers (necrons)")
    assert "Defensive profile with its own rules applied:" in unit
    assert "[HEAVY, LETHAL HITS]" in unit and "Rules in play" in unit and "[full]" in unit


def test_lookup_errors_come_back_as_text():
    assert "No faction matches 'Elves'" in call("mathhammer_duel",
                                                attacker={"faction": "Elves", "unit": "x"},
                                                defender=BOYZ)
    assert "Did you mean" in call("mathhammer_duel", attacker={**BOYZ, "unit": "Boyzz Nob"},
                                  defender=BOYZ)


def test_list_matchup_and_target_plan():
    sm = {"faction": "Space Marines", "units": [
        {"unit": "Intercessor Squad", "models": 10},
        {"unit": "Terminator Squad", "attached": [{"unit": "Captain in Terminator Armour"}]}]}
    orks = {"faction": "Orks", "units": [{"unit": "Boyz", "models": 20}, {"unit": "Meganobz"}]}
    out = call("mathhammer_list_matchup", army_a=sm, army_b=orks, trials=0)
    assert out.startswith("# Space Marines vs Orks (shooting, fight)")
    assert "(estimates without simulation)" in out
    assert "- Captain In Terminator Armour + Terminator Squad: " in out
    assert "## Biggest threats to Orks units" in out
    plan = call("mathhammer_plan_targets", attackers=sm, targets=orks, objective="kills")
    assert plan.startswith("# Target plan, shooting (objective: kills)")
    assert "Intercessor Squad -> " in plan and "destroyed" in plan
