"""MCP tools over Command Center's bridge: the app's state (lists, Armies Auspex, Engagement
Optimizer, Field Holomap, Score Oracle, Disposition Cogitator) and its meta database.

``register(server)`` adds them to the Servitor's MCP server. Every answer says where and when
it comes from; the bridge being closed or answering an error comes back as text."""

from __future__ import annotations

import functools
import urllib.parse
from typing import Literal

from mcp.types import ToolAnnotations

from .. import mathhammer
from . import client as cc
from . import views

# reads Command Center's state: changes as the user works in the app
READ_ONLY_LOCAL = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=False,
                                  openWorldHint=False)
# asks the app to change something; the user accepts or declines in the app
ACTS = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False,
                       openWorldHint=False)
ACTS_REPLACING = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False,
                                 openWorldHint=False)

INSTRUCTIONS = """
Command Center 40K (the user's app, read through its local bridge):
- "This unit", "my list", "here", "this game": app_context first; app_list for the units'
  indexes. Units are named by list and index everywhere.
- Lists, saved plans, Holomap games, estimates and the meta work with the app closed.
  The Auspex, Optimizer results and context need it open.
- Cite what the app answers with its source and time, as the tools give them.
- Meta: always give win rates with their margin and sample. Never call anything "the best"
  or a trend real on fewer than 30 results, or when the tool marks it a small sample.
- Actions (open_auspex, show_in_faction_review, add_optimizer_test, place_unit) only when
  the user asks for them or agrees: the app then asks them to accept. Say what you asked
  for; a declined action is not asked again unless the user wants it.
"""


def _errors(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except KeyError as e:  # an unexpected answer shape, not a name lookup (LookupError)
            return f"Command Center's answer wasn't understood (missing {e}): the app and the " \
                   f"Servitor may disagree on the bridge contract."
        except (cc.BridgeError, cc.BridgeUnavailable, LookupError) as e:
            return str(e)
    return wrapper


def _q(text: str) -> str:
    return urllib.parse.quote(text, safe="")


def _view(faction: str, since: str | None = None) -> str:
    """A faction name or view ("Blood Angels", "space_marines/blood_angels") -> the meta's view."""
    rows = cc.get("/meta/factions", since=since)["factions"]
    names = {r["name"]: r["view"] for r in rows} | {r["view"]: r["view"] for r in rows}
    return names[mathhammer.pick(faction, list(names), "faction in the meta")]


def _faction_view(faction: str) -> str:
    """A faction name -> its view (UWUr's names, as Faction Review uses them); as given when
    the engine isn't available."""
    try:
        return mathhammer.resolve_view(faction)
    except mathhammer.NotInstalled:
        return faction


def register(server) -> None:
    tool = functools.partial(server.tool, annotations=READ_ONLY_LOCAL)

    # ------------------------------------------------------------------ app
    @tool()
    @_errors
    def app_context() -> str:
        """What the user is looking at in Command Center 40K: the last window they used, its
        lists and the selected units (list name + unit index, for the other tools), and that
        window's own state (phase, board, faction...). Read it first when the user says "this
        unit", "my list" or "here"."""
        return views.format_context(cc.get("/context", start=False))

    @tool()
    @_errors
    def app_lists() -> str:
        """The army lists in Command Center 40K: name, faction, detachments, points, units.
        Works when the app is closed (starts its bridge without windows)."""
        return views.format_lists(cc.get("/lists"))

    @tool()
    @_errors
    def app_list(name: str) -> str:
        """One Command Center list: each unit by index (the index other tools use) with its
        label and points, the list's validity and warnings.

        Args:
            name: the list's name as app_lists gives it (or its file path).
        """
        return views.format_list(cc.get(f"/lists/{_q(name)}"))

    @tool()
    @_errors
    def auspex_state() -> str:
        """The duel on show in the Armies Auspex, as the app computed it: both units (list,
        index, models, wargear, stratagems, choices, support, losses), the situation (phase,
        distance, flags), the weapons, and the result with each attack's final profile and
        the rules applied. Needs the app open. To vary it, run mathhammer_duel with the same
        units."""
        return views.format_auspex(cc.get("/auspex", start=False))

    @tool()
    @_errors
    def optimizer_results(a: str, b: str, phase: Literal["shooting", "fight"] | None = None,
                          attacker: str | None = None, defender: str | None = None,
                          limit: int = 60) -> str:
        """The Engagement Optimizer's results for a pair of lists, as computed in the open
        results window: every attacker against every defender per phase, with the tests
        used (points removed, per 100 pts, models destroyed, wipe chance). Needs the app open.

        Args:
            a: attacker list name. b: defender list name.
            phase: only this phase.
            attacker / defender: only this unit (its label, e.g. "Boyz #2").
            limit: at most this many cells.
        """
        return views.format_results(cc.get("/optimizer/results", start=False, a=a, b=b,
                                           phase=phase, attacker=attacker, defender=defender,
                                           limit=max(1, min(limit, 500))))

    @tool()
    @_errors
    def optimizer_plan(a: str, b: str) -> str:
        """The Engagement Optimizer's two-swing army plan for list `a` attacking list `b`:
        live from the app (attacks, answers, stratagems, CP per swing), or the saved plan
        (each attacker's 1st and 2nd targets) when the app is closed.

        Args:
            a: attacker list name. b: defender list name.
        """
        return views.format_plan(cc.get("/optimizer/plan", a=a, b=b))

    @tool()
    @_errors
    def optimizer_tests(list_name: str) -> str:
        """The per-unit tests saved for a list in the Engagement Optimizer (each a selection
        of weapons, flags, stratagems and choices the user wants tried).

        Args:
            list_name: the list's name.
        """
        d = cc.get("/optimizer/tests", list=list_name)
        body = views.render(d.get("tests")) or ["No tests saved for this list."]
        return "\n".join([f"# Optimizer tests of {list_name}"] + body + [views._source(d)])

    @tool()
    @_errors
    def holomap_game(a: str, b: str) -> str:
        """The Field Holomap's game for a pair of lists: the force dispositions, the three
        boards (layouts A/B/C) with objectives and every unit's position, reserve and losses.
        Live from the app, or the saved game when it is closed.

        Args:
            a: attacker list name. b: defender list name.
        """
        return views.format_game(cc.get("/holomap/game", a=a, b=b))

    @tool()
    @_errors
    def holomap_relations(a: str, b: str, board: str, list_name: str, index: int,
                          role: Literal["attacker", "defender"] | None = None) -> str:
        """One unit on one Holomap board against every other unit: distance edge to edge,
        line of sight, cover, engagement (within 2"), and which of its weapons are in range.
        Computed by the app; needs it open with that board.

        Args:
            a: attacker list name. b: defender list name.
            board: the board's layout id (holomap_game lists them).
            list_name, index: the unit.
            role: "attacker" or "defender", when both lists are the same (mirror match).
        """
        unit = f"{list_name}:{index}"
        d = cc.get("/holomap/relations", start=False, a=a, b=b, board=board, unit=unit, role=role)
        return views.format_relations({"board": board, **d}, unit)

    @tool()
    @_errors
    def score_sheet(a: str, b: str) -> str:
        """The Score Oracle's sheet for a pair of lists, as saved: who went first, primaries,
        secondaries, CP.

        Args:
            a: attacker list name. b: defender list name.
        """
        d = cc.get("/holomap/score", a=a, b=b)
        return "\n".join([f"# Score sheet: {a} vs {b}"] + views.render(d) + [views._source(d)])

    @tool()
    @_errors
    def cogitator_estimate(a: str, b: str) -> str:
        """The Disposition Cogitator's primary-mission Estimate for a pairing of force
        dispositions, with each player going first.

        Args:
            a: Player 1's force disposition. b: Player 2's.
        """
        d = cc.get("/cogitator/estimate", a=a, b=b)
        return "\n".join([f"# Estimate: {a} vs {b}"] + views.render(d.get("estimates"))
                         + [views._source(d)])

    # ------------------------------------------------------------------ actions
    @server.tool(annotations=ACTS)
    @_errors
    def open_auspex(attacker_list: str, attacker_index: int, defender_list: str,
                    defender_index: int, phase: Literal["shooting", "fight"] = "shooting",
                    distance: float | None = None, flags: list[str] | None = None,
                    stratagems: list[str] | None = None) -> str:
        """Ask Command Center to open the Armies Auspex on two units, with a situation (the
        Auspex fires the attacker's default weapons). The user accepts or declines in the app;
        this waits up to a minute for the answer, whose message names anything not offered in
        that matchup.

        Args:
            attacker_list, attacker_index: the attacking unit (app_list gives indexes).
            defender_list, defender_index: the attacked unit.
            phase: "shooting" or "fight".
            distance: inches between the units.
            flags: board states, e.g. ["attacker.charged", "target.in_cover"].
            stratagems: the attacker's stratagems to tick (if offered there).
        """
        conditions = {"phase": phase, "distance": distance, "flags": list(flags or [])}
        a = cc.act("open_auspex", {
            "attacker": {"list": attacker_list, "index": attacker_index},
            "defender": {"list": defender_list, "index": defender_index},
            "conditions": {k: v for k, v in conditions.items() if v not in (None, [])},
            **({"stratagems": stratagems} if stratagems else {})})
        return views.format_action(f"open the Armies Auspex on {attacker_list} #{attacker_index}"
                                   f" -> {defender_list} #{defender_index} ({phase})", a)

    @server.tool(annotations=ACTS)
    @_errors
    def show_in_faction_review(faction: str, kind: Literal["datasheet", "stratagem", "enhancement",
                                                           "detachment", "rule"], name: str) -> str:
        """Ask Command Center to show an item in Faction Review. The user accepts or declines
        in the app.

        Args:
            faction: faction or sub-faction name.
            kind: "datasheet", "stratagem", "enhancement", "detachment" or "rule".
            name: the item's name.
        """
        view = _faction_view(faction)
        a = cc.act("show_in_faction_review", {"view": view, "item": {"kind": kind, "name": name}})
        return views.format_action(f"show {kind} {name!r} of {view} in Faction Review", a)

    @server.tool(annotations=ACTS)
    @_errors
    def add_optimizer_test(list_name: str, index: int,
                           role: Literal["attacker", "defender"] = "attacker",
                           flags: list[str] | None = None, stratagems: list[str] | None = None,
                           activated: list[str] | None = None,
                           selections: dict[str, str | list[str]] | None = None,
                           distance: float | None = None,
                           phases: list[Literal["shooting", "fight"]] | None = None) -> str:
        """Ask Command Center to add a test for one unit in the Engagement Optimizer: a
        situation (flags, stratagems, optional rules, choices, distance, phases) to try against
        every enemy unit. Only rules and stratagems the list has; the app names the test from
        what it selects. The user accepts in the app.

        Args:
            list_name, index: the unit.
            role: the unit tested as "attacker" (default) or "defender".
            flags / stratagems / activated / selections / distance / phases: what the test uses.
        """
        test = {"flags": flags, "stratagems": stratagems, "activated": activated,
                "selections": selections, "distance": distance, "phases": phases}
        a = cc.act("add_optimizer_test", {"list": list_name, "index": index, "role": role,
                                          "test": {k: v for k, v in test.items()
                                                   if v not in (None, [], {})}})
        return views.format_action(f"add a test to {list_name} #{index} ({role})", a)

    @server.tool(annotations=ACTS_REPLACING)
    @_errors
    def place_unit(a: str, b: str, board: str, list_name: str, index: int, x: float, y: float,
                   angle: float | None = None,
                   role: Literal["attacker", "defender"] | None = None) -> str:
        """Ask Command Center to move a unit on a Field Holomap board (its previous position is
        replaced; the app opens that pair's Holomap and keeps the unit inside the board). The
        user accepts or declines in the app.

        Args:
            a, b: the pair of lists. board: the board's layout id (holomap_game lists them).
            list_name, index: the unit.
            x, y: the new position, inches from the board's (0, 0) corner.
            angle: its facing, in degrees.
            role: "attacker" or "defender", when both lists are the same (mirror match).
        """
        body = {"a": a, "b": b, "board": board, "unit": f"{list_name}:{index}", "x": x, "y": y,
                "angle": angle, "role": role}
        body = {k: v for k, v in body.items() if v is not None}
        r = cc.act("place_unit", body)
        return views.format_action(f"place {list_name} #{index} at ({x:g}, {y:g}) on {board}", r)

    @tool()
    @_errors
    def action_status(action_id: str) -> str:
        """Whether the user has accepted an action asked earlier (when its tool stopped
        waiting). Waits up to a minute more for the answer.

        Args:
            action_id: the id the action's tool gave.
        """
        return views.format_action(f"action {action_id}", cc.wait(action_id))

    # ------------------------------------------------------------------ meta
    @tool()
    @_errors
    def meta_factions(since: str | None = None) -> str:
        """Every faction in the tournament meta (the app's database): share of results,
        lists known, win rate with its margin and sample.

        Args:
            since: only results from this date (YYYY-MM-DD).
        """
        return views.format_meta_factions(cc.get("/meta/factions", since=since))

    @tool()
    @_errors
    def meta_faction(faction: str, since: str | None = None, top: int = 8) -> str:
        """One faction in the meta: its overall win rate, then its detachments, force
        dispositions, detachment combinations and units ranked, each with popularity, win
        rate, margin and sample.

        Args:
            faction: faction or sub-faction name ("Blood Angels", "Orks").
            since: only results from this date (YYYY-MM-DD).
            top: rows per ranking.
        """
        view = _q(_view(faction, since))
        d = cc.get(f"/meta/factions/{view}", since=since)
        standings = {k: cc.get(f"/meta/factions/{view}/standings", kind=k, since=since)
                     for k in ("detachments", "dispositions", "combinations", "units")}
        return views.format_meta_faction(d, standings, max(1, top))

    @tool()
    @_errors
    def meta_archetypes(faction: str, since: str | None = None, top: int = 5) -> str:
        """A faction's archetypes in the meta: detachment and disposition, the core units
        most lists share, the flex picks, and how the archetype does.

        Args:
            faction: faction or sub-faction name.
            since: only results from this date (YYYY-MM-DD).
            top: how many archetypes.
        """
        d = cc.get(f"/meta/factions/{_q(_view(faction, since))}/archetypes", since=since)
        return views.format_archetypes(d, max(1, top))

    @tool()
    @_errors
    def meta_trends(faction: str, since: str | None = None) -> str:
        """A faction month by month: lists, win rate with margin, its detachments' share.

        Args:
            faction: faction or sub-faction name.
            since: from this date (YYYY-MM-DD).
        """
        return views.format_trends(cc.get(f"/meta/factions/{_q(_view(faction, since))}/trends",
                                          since=since))

    @tool()
    @_errors
    def meta_lists(faction: str, detachment: str | None = None,
                   disposition: str | None = None, record: str | None = None,
                   since: str | None = None, limit: int = 10) -> str:
        """Tournament lists of a faction, most recent first: event, date, record, detachments,
        disposition, units and source link.

        Args:
            faction: faction or sub-faction name.
            detachment: only lists with this detachment.
            disposition: only lists with this force disposition.
            record: only this record, W-L-D (e.g. "4-1-0").
            since: from this date (YYYY-MM-DD).
            limit: at most this many lists (max 50).
        """
        d = cc.get(f"/meta/factions/{_q(_view(faction, since))}/lists", detachment=detachment,
                   disposition=disposition, record=record, since=since,
                   limit=max(1, min(limit, 50)))
        return views.format_meta_lists(d)
