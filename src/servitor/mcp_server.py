"""MCP server: exposes the rules database and the army list validator to Claude.

Run over stdio (Claude Code / Claude Desktop launch it as a subprocess):

    servitor-mcp                     # entry point from pyproject
    python -m servitor.mcp_server

Every tool is read-only and wraps the lookups the CLI uses (``query``, ``army``), so both
give the same answers. Built on the official MCP Python SDK 2.x (``MCPServer``).
Nothing may be printed to stdout here: stdout is the MCP channel.
"""

from __future__ import annotations

import sqlite3
import tomllib
import urllib.parse
from contextlib import closing
from pathlib import Path

from mcp.server.mcpserver import Image, MCPServer
from mcp.types import ToolAnnotations

from . import db, mathhammer, query
from .command_center import client as cc
from .command_center import views as cc_views
from .army import importer as army_importer
from .army import roster as army_roster
from .army import validate as army_validate

INSTRUCTIONS = """\
Warhammer 40,000 11th edition reference for rules, datasheets, detachments, stratagems,
enhancements, points, missions (Chapter Approved 2026-27 Mission Deck, Warhammer Event
Companion) and army list validation. Data comes from Wahapedia (errata applied inline,
official FAQ attached) and is versioned: points and rules text keep their history.

- Answer rules questions from these tools, not from memory: earlier editions differ.
  Look the rule up (search_rules, then get_rule) and quote or paraphrase it.
- Cite your sources: rule number when there is one (e.g. 03.03), entry title, and the
  source link the tool returns. Mention relevant FAQ and errata.
- If the data does not cover something, say so instead of filling the gap.
- Points: get_points / get_datasheet. Prices can depend on how many copies of a unit
  the army has (e.g. copies 1-2 vs 3+).
- Army lists: pass the whole pasted list to validate_army_list (GW app and NewRecruit
  exports are recognised) and explain each finding with its rule.
- Deployment maps, terrain layouts and illustrations: get_rule_image.

Mathhammer (UWUr engine: datasheets with their rules encoded as effects):
- "How much damage does X do to Y": mathhammer_duel. Ask for or state the assumptions
  (phase, distance, charged, cover, stratagems): they change the result. Use
  mathhammer_options first to see which flags, stratagems and rule choices matter.
- Other units of the army affect a fight (auras, buffs selecting a friendly unit, marks on
  the enemy): put them in the side's `support`. A damaged unit: its `lost` / `wounds_lost`.
- Every effect discussed comes from a rule or stratagem of the lists: never suggest or
  assume a buff that isn't there.
- Several units into one target (focus fire): mathhammer_sequence. Charge odds:
  mathhammer_charge.
- Report expected damage, models destroyed and the wipe chance; mention rules the engine
  marks as partially modelled or not modelled (mathhammer_unit shows each rule's fidelity).
- Whole lists: mathhammer_list_matchup (who threatens whom), mathhammer_plan_targets
  (who should shoot or fight what).

Command Center 40K (the user's app, read through its local bridge):
- "This unit", "my list", "here": app_context first, then app_list for the units' indexes.
- app_lists / app_list work when the app is closed; app_context needs it open.
- Cite what the app answers with its source and time, as the tools give them.
"""

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                            openWorldHint=False)
# may fetch a NewRecruit list
READ_ONLY_WEB = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                                openWorldHint=True)
# reads Command Center's state: changes as the user works in the app
READ_ONLY_LOCAL = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=False,
                                  openWorldHint=False)

server = MCPServer(name="servitor", title="Warhammer Servitor", version="0.1.0",
                   instructions=INSTRUCTIONS)

# Tests point this at their own database.
DB_PATH: Path | None = None


def _connect() -> sqlite3.Connection:
    return db.connect(DB_PATH)


def _not_built(conn: sqlite3.Connection, table: str) -> str | None:
    if not db.has_table(conn, table):
        return (f"The '{table}' table is missing: the database needs `servitor fetch --import`, "
                f"`servitor fetch-rules --import` and `servitor fetch-factions --import`.")
    return None


def _matches(rows: list[dict], fmt) -> str:
    return "\n".join(fmt(r) for r in rows)


@server.tool(annotations=READ_ONLY)
def search_rules(query_text: str, kind: str = "", page: str = "", limit: int = 10) -> str:
    """Search rules entries: core rules, rules appendix, missions and faction pages.

    Args:
        query_text: rule number ("03.03"), title words ("fall back") or a question
            ("can I shoot after advancing"). Empty lists every entry of `kind`/`page`.
        kind: optional filter: heading, action, ability, stratagem, army_rule, detachment,
            enhancement, detachments_overview, primary_mission, secondary_mission,
            deployment, twist, force_disposition, layout.
        page: optional filter: core-rules, rules-appendix, mission-deck-2026-27,
            warhammer-event-companion, or a faction slug (e.g. necrons, space-marines).
        limit: maximum number of results (1-50).

    Returns one line per entry: number, title, kind, section and pages. Use get_rule
    with a number or exact title to read one.
    """
    with closing(_connect()) as conn:
        if missing := _not_built(conn, "rules"):
            return missing
        rows = query.find_rules(conn, query_text, limit=max(1, min(limit, 50)),
                                kind=kind or None, page=page or None)
        if not query_text:
            rows = rows[: max(1, min(limit, 200))]
    if not rows:
        return f"No rules entry matches {query_text!r}."
    return _matches(rows, lambda r: (
        f"{r['number'] or '-'} | {r['title']} | {r['kind']}"
        + (f" | {r['section']}" if r["section"] and r["section"] != r["title"] else "")
        + f" | {', '.join([r['page'], *r['also_on']])}"))


@server.tool(annotations=READ_ONLY)
def get_rule(rule: str, page: str = "") -> str:
    """Read one rules entry in full: text (errata already applied), FAQ, errata notes,
    illustrations, numbered sub-rules and its Wahapedia source link.

    Args:
        rule: a rule number ("19.01") or a title ("Coherency", "BATTLEFIELD DOMINANCE",
            "Armour of Contempt").
        page: optional page filter when a title exists on several pages (e.g. a stratagem
            name shared by several factions): a faction slug or rules page name.
    """
    with closing(_connect()) as conn:
        if missing := _not_built(conn, "rules"):
            return missing
        rows = query.find_rules(conn, rule, page=page or None)
        if not rows:
            return f"No rules entry matches {rule!r}. Try search_rules."
        text = query.format_rule(query.rule(conn, rows[0]["id"]))
    others = rows[1:6]
    if others:
        text += "\n\nOther matches: " + "; ".join(
            f"{r['number'] or ''} {r['title']} ({r['page']})".strip() for r in others)
    return text


@server.tool(annotations=READ_ONLY)
def get_rule_image(rule: str, index: int = 0, page: str = "") -> list:
    """Show an image attached to a rules entry: illustrated rule examples, deployment
    cards, terrain layouts ("Purge the Foe vs Reconnaissance: Layout A") or map keys.

    Args:
        rule: rule number or title of the entry (see get_rule / search_rules).
        index: which image of the entry (0 = first).
        page: optional page filter (e.g. warhammer-event-companion).
    """
    with closing(_connect()) as conn:
        if missing := _not_built(conn, "rules"):
            return [missing]
        rows = query.find_rules(conn, rule, page=page or None)
        if not rows:
            return [f"No rules entry matches {rule!r}."]
        sheet = query.rule(conn, rows[0]["id"])
    images = sheet["images"]
    if not images:
        return [f"{sheet['rule']['title']} has no image."]
    if not 0 <= index < len(images):
        return [f"{sheet['rule']['title']} has {len(images)} image(s): index 0-{len(images) - 1}."]
    img = images[index]
    caption = " - ".join(filter(None, [sheet["rule"]["title"], img["caption"],
                                        img["description"]]))
    if img["local_path"] and Path(img["local_path"]).exists():
        return [caption, Image(path=img["local_path"])]
    return [f"{caption}\n(image not downloaded locally: {img['url']})"]


@server.tool(annotations=READ_ONLY)
def get_datasheet(name: str, faction: str = "") -> str:
    """A unit's datasheet: model profiles, weapons, abilities, keywords and points
    (price tiers by copy, wargear extras).

    Args:
        name: datasheet name, or part of it ("Intercessor Squad", "Headtakers").
        faction: optional faction name, id or keyword to disambiguate ("Space Marines",
            "Blood Angels", "NEC").
    """
    with closing(_connect()) as conn:
        try:
            matches = query.find_datasheets(conn, name, faction or None)
        except LookupError as e:
            return str(e)
        if not matches:
            return f"No datasheet name contains {name!r}."
        text = query.format_datasheet(query.datasheet(conn, matches[0]["id"]))
        link = conn.execute("SELECT link FROM wh_datasheets WHERE id = ?",
                            (matches[0]["id"],)).fetchone()
    if link and link[0]:
        text += f"\n\nSource: {link[0]}"
    if len(matches) > 1 and matches[0]["name"].lower() != name.lower():
        text += "\n\nOther matches: " + "; ".join(
            f"{m['name']} ({m['faction']})" for m in matches[1:10])
    return text


@server.tool(annotations=READ_ONLY)
def get_detachment(name: str, faction: str = "") -> str:
    """A detachment: detachment points (DP), force dispositions, unique tag, its rule,
    enhancements (with points), stratagems and errata.

    Args:
        name: detachment name ("Gladius Task Force", "Awakened Dynasty").
        faction: optional faction name or id to disambiguate.
    """
    with closing(_connect()) as conn:
        if missing := _not_built(conn, "detachments"):
            return missing
        matches = query.find_detachments(conn, name, faction or None)
        if not matches:
            return f"No detachment name contains {name!r}. Try list_detachments."
        text = query.format_detachment(query.detachment(conn, matches[0]["id"]))
    if len(matches) > 1 and matches[0]["name"].lower() != name.lower():
        text += "\n\nOther matches: " + "; ".join(
            f"{m['name']} ({m['faction']})" for m in matches[1:10])
    return text


@server.tool(annotations=READ_ONLY)
def list_detachments(faction: str) -> str:
    """All detachments of a faction with their DP cost, force dispositions and unique tag.

    Args:
        faction: faction name, id or page slug ("Necrons", "NEC", "space-marines").
    """
    with closing(_connect()) as conn:
        if missing := _not_built(conn, "detachments"):
            return missing
        rows = conn.execute(
            "SELECT d.name, d.dp, d.force_dispositions, d.unique_tag, f.name FROM detachments d "
            "JOIN factions f ON f.id = d.faction_id WHERE lower(f.name) = lower(?) "
            "OR lower(f.id) = lower(?) OR f.slug = lower(?) ORDER BY d.dp DESC, d.name",
            (faction, faction, faction)).fetchall()
    if not rows:
        return f"No faction matches {faction!r}. See list_factions."
    lines = [f"# {rows[0][4]} detachments"]
    lines += [f"- {n}: {dp}DP; force dispositions: {fd or '-'}"
              + (f"; unique: {u}" if u else "") for n, dp, fd, u, _ in rows]
    return "\n".join(lines)


@server.tool(annotations=READ_ONLY)
def list_factions() -> str:
    """Factions in the database: id, name and page slug (for page filters)."""
    with closing(_connect()) as conn:
        if missing := _not_built(conn, "factions"):
            return missing
        rows = conn.execute("SELECT id, name, slug FROM factions ORDER BY name").fetchall()
    return "\n".join(f"{i} | {n} | {s}" for i, n, s in rows)


@server.tool(annotations=READ_ONLY)
def get_points(name: str) -> str:
    """Current points of a unit, enhancement or detachment (DP), with previous values and
    the dates they applied.

    Args:
        name: unit, enhancement or detachment name.
    """
    with closing(_connect()) as conn:
        if missing := _not_built(conn, "points"):
            return missing
        matches = query.find_priced_items(conn, name)
        if not matches:
            return f"Nothing priced matches {name!r}."
        m = matches[0]
        text = query.format_price_history(query.price_history(conn, m["kind"], m["item_id"]))
    if len(matches) > 1 and m["item_name"].lower() != name.lower():
        text += "\n\nOther matches: " + "; ".join(
            f"{x['item_name']} ({x['kind']})" for x in matches[1:10])
    return text


@server.tool(annotations=READ_ONLY)
def validate_army_list(army_list: str, as_of: str = "") -> str:
    """Check an army list against the 11th edition Muster Armies rules and price it.

    Accepts a pasted Warhammer 40,000 app or NewRecruit text export (or a looser
    hand-written list in the same shape), or a TOML roster. Checks battle size limits
    (points, detachment points, enhancements, unit copies), detachments and force
    disposition, points per copy, warlord, leader/support attachments and enhancements.
    Returns the priced list and errors / warnings / notes, each with its rule number.

    Args:
        army_list: the full list text.
        as_of: optional date (YYYY-MM-DD) to price the list with the points of that day.
    """
    with closing(_connect()) as conn:
        if missing := _not_built(conn, "points"):
            return missing
        text = army_list.strip()
        if text.startswith(("faction", "name", "[[unit]]", "#")) and "[[unit]]" in text:
            try:
                roster = army_roster.roster_from_dict(tomllib.loads(text))
            except (ValueError, army_roster.RosterError) as e:
                return f"Cannot read the TOML roster: {e}"
            result = army_validate.validate(conn, roster, as_of or None)
        else:
            _, result = army_importer.validate_text(conn, text, as_of or None)
    return army_validate.format_result(result)


@server.tool(annotations=READ_ONLY)
def rules_changes(since: str) -> str:
    """Points and rules text that changed since a date (new, changed, removed), from the
    database's history. Empty until a second data snapshot has been imported.

    Args:
        since: date YYYY-MM-DD.
    """
    with closing(_connect()) as conn:
        return query.format_changes(query.changes(conn, since), since)


def _engine_errors(fn):
    """Name lookups, engine errors and a missing UWUr install come back as text."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (LookupError, ValueError, mathhammer.NotInstalled) as e:
            return str(e)
    return wrapper


@server.tool(annotations=READ_ONLY)
@_engine_errors
def mathhammer_unit(faction: str, unit: str, detachments: list[str] | None = None) -> str:
    """A unit as the mathhammer engine sees it: profiles, its defensive profile with its own
    rules applied (feel no pain, invulnerable save, damage reduction... and the rules giving
    them), composition (model types and sizes, for the `models` input), weapons, points,
    and every rule in play with its encoding and fidelity (full / partial / none = not
    modelled).

    Args:
        faction: faction or sub-faction ("Orks", "Blood Angels", "Space Marines").
        unit: datasheet name.
        detachments: the army's detachments (adds their rules).
    """
    e = mathhammer.engine()
    s = mathhammer.side(mathhammer.SideInput(faction=faction, unit=unit,
                                             detachments=detachments or []), [])
    return mathhammer.format_unit(s.view, e.datasheet(s.view, s.unit.datasheet), e.rules(s),
                                  e.profile(s))


@server.tool(annotations=READ_ONLY)
@_engine_errors
def mathhammer_options(attacker: mathhammer.SideInput, defender: mathhammer.SideInput,
                       phase: str = "shooting", turn: str | None = None) -> str:
    """What can change one unit's attack on another: board-state flags (charged, in cover,
    on objective...) and the rules testing them, each side's usable stratagems (with CP
    cost, turn and duration), optional rules and rule choices. Feed them to mathhammer_duel.

    Args:
        attacker: the attacking unit with its army context.
        defender: the attacked unit with its army context.
        phase: "shooting" or "fight".
        turn: whose turn it is, "attacker" or "defender" (fight phase); default: the
            attacker's in the shooting phase, either in the fight phase.
    """
    e = mathhammer.engine()
    att, dfn = mathhammer.side(attacker, []), mathhammer.side(defender, [])
    return mathhammer.format_options(e.options(att, dfn, phase, turn), att, dfn, phase)


@server.tool(annotations=READ_ONLY)
@_engine_errors
def mathhammer_duel(attacker: mathhammer.SideInput, defender: mathhammer.SideInput,
                    phase: str = "shooting", distance: float | None = None,
                    flags: list[str] | None = None, weapons: list[str] | None = None,
                    allocation: list[str] | None = None, precision_target: str | None = None,
                    turn: str | None = None, trials: int = 10000) -> str:
    """One unit attacking another for one phase, with all rules in play applied (abilities,
    army and detachment rules, enhancements, stratagems, rules lent by supporting units):
    expected damage, models destroyed, points removed, the hit/wound/save funnel, each
    weapon's final profile, and a simulation (models-destroyed distribution, chance to wipe
    the unit, each defending model's chance to survive).

    Args:
        attacker: the attacking unit, e.g. {"faction": "Blood Angels", "unit": "Death
            Company Marines", "models": 10, "attached": [{"unit": "Chaplain"}],
            "detachments": ["Wrath of the Doomed"], "stratagems": [...]}.
        defender: the attacked unit, same shape.
        phase: "shooting" or "fight".
        distance: inches between the units (Rapid Fire, Melta, "within X\"" rules).
            Omit for "in range, not within half range".
        flags: board states, e.g. ["attacker.charged", "target.in_cover",
            "attacker.remained_stationary"] (see mathhammer_options). Shooting while
            engaged: "attacker.engaged" (close-quarters shooting at the unit it is engaged
            with), "attacker.engaged_elsewhere", "target.engaged" (only MONSTER/VEHICLE
            can shoot or be shot, at -1 to hit).
        weapons: weapons to use ("Bolt Rifle", "Frag Grenade:Frag"); default every weapon
            of the phase, best profile against this target.
        allocation: the defender's choice of which models lose wounds first, by model type
            or model name ("Terminator#2"), as far as allocation rules allow (wounded
            models first, CHARACTERs last). Default: bodyguard, then characters.
        precision_target: the CHARACTER model (or model type) [PRECISION] attacks go to.
        turn: whose turn it is, "attacker" or "defender" (fight phase): stratagems not
            usable in that turn are left out with a note.
        trials: simulation runs (0 = expected values only; max 100000).
    """
    from uwur.api import Conditions
    e = mathhammer.engine()
    notes: list[str] = []
    att, dfn = mathhammer.side(attacker, notes), mathhammer.side(defender, notes)
    flags = list(flags or [])
    known = e.options(att, dfn, phase).flags
    notes += [f"flag {f!r} is not tested by any rule in this matchup: no effect"
              for f in flags if f not in known]
    cond = Conditions(phase=phase, distance=distance, flags=flags, turn=turn)
    if allocation or precision_target:
        models = e.duel(att, dfn, cond).defender["instances"]
        names = list(dict.fromkeys([m["type"] for m in models] + [m["name"] for m in models]))
        cond.allocation = [mathhammer.pick(m, names, "defending model") for m in allocation or []]
        if precision_target:
            cond.precision_target = mathhammer.pick(precision_target, names, "defending model")
    r = e.duel(att, dfn, cond, weapons=weapons or None, trials=max(0, min(trials, 100000)))
    return mathhammer.format_duel(r, cond, notes)


@server.tool(annotations=READ_ONLY)
@_engine_errors
def mathhammer_sequence(defender: mathhammer.SideInput, attacks: list[mathhammer.AttackInput],
                        trials: int = 4000) -> str:
    """Several attacks into the same unit, in order, damage carrying over (focus fire: "can
    my Hellblasters then my Meganobz kill those Terminators?"): each step's models
    destroyed, the chance the unit is destroyed by then, and the most likely end states.

    Args:
        defender: the unit attacked (a damaged unit: its `lost` / `wounds_lost`).
        attacks: in order, each {"attacker": {...as mathhammer_duel}, "phase": "shooting",
            "distance": 12, "flags": [...], "weapons": [...]}.
        trials: simulation runs (0 = expected values only; max 50000).
    """
    from uwur.api import Attack, Conditions
    e = mathhammer.engine()
    notes: list[str] = []
    dfn = mathhammer.side(defender, notes)
    runs = [Attack(mathhammer.side(a.attacker, notes),
                   Conditions(phase=a.phase, distance=a.distance, flags=list(a.flags)),
                   a.weapons or None) for a in attacks]
    r = e.sequence(dfn, runs, trials=max(0, min(trials, 50000)))
    return "\n".join([mathhammer.format_sequence(r, [a.side.unit.datasheet for a in runs])]
                     + [f"Note: {n}" for n in notes])


@server.tool(annotations=READ_ONLY)
@_engine_errors
def mathhammer_charge(unit: mathhammer.SideInput, distance: float) -> str:
    """The chance that a unit's charge roll (2D6) reaches `distance` inches, with its rules'
    charge modifiers and re-rolls, and with a Command Re-Roll.

    Args:
        unit: the charging unit with its army context (stratagems: e.g. ["Command
            Re-Roll"]; support: units whose rules boost the charge).
        distance: inches to the target.
    """
    e = mathhammer.engine()
    s = mathhammer.side(unit, [])
    with_reroll = None
    if "Command Re-Roll" not in s.stratagems:
        s2 = mathhammer.side(unit.model_copy(update={"stratagems": [*unit.stratagems,
                                                                    "Command Re-Roll"]}), [])
        with_reroll = e.charge(s2, distance)
    return mathhammer.format_charge(s.unit.datasheet, distance, e.charge(s, distance), with_reroll)


@server.tool(annotations=READ_ONLY_WEB)
@_engine_errors
def mathhammer_list_matchup(army_a: mathhammer.ArmyInput, army_b: mathhammer.ArmyInput,
                            phases: list[str] | None = None, top: int = 3,
                            trials: int = 1000) -> str:
    """Every unit of one army attacking every unit of the other, both ways: each unit's best
    targets and the biggest threats to it (no board state: default flags, in range).

    Args:
        army_a: a NewRecruit share link ({"newrecruit": "https://www.newrecruit.eu/app/
            list/XXXX"}) or {"faction", "detachments", "units": [...]}.
        army_b: the other army, same shape.
        phases: "shooting" and/or "fight" (default both).
        top: how many targets / threats to list per unit.
        trials: simulated attacks per pairing (0 = estimates only, faster; max 5000).
    """
    e = mathhammer.engine()
    notes: list[str] = []
    a, b = mathhammer.army(army_a, notes), mathhammer.army(army_b, notes)
    m = e.matrix(a, b, tuple(phases or ("shooting", "fight")), trials=max(0, min(trials, 5000)))
    return "\n".join([mathhammer.format_matrix(m, max(1, top))] + [f"Note: {n}" for n in notes])


@server.tool(annotations=READ_ONLY_WEB)
@_engine_errors
def mathhammer_plan_targets(attackers: mathhammer.ArmyInput, targets: mathhammer.ArmyInput,
                            phase: str = "shooting", objective: str = "points",
                            flags: list[str] | None = None) -> str:
    """Which of my units should attack which enemy unit this phase: a greedy plan on
    expected damage, then simulated in order with damage carrying over, giving each
    target's chance of being destroyed. Whole units are assigned (no weapon split).

    Args:
        attackers: my army (NewRecruit link or faction + units, as mathhammer_list_matchup).
        targets: the enemy army, or just the enemy units within reach.
        phase: "shooting" or "fight".
        objective: "points" (most points removed), "kills" (most models) or "wipe"
            (favour destroying whole units).
        flags: board states applying to every attack (e.g. ["target.in_cover"]).
    """
    from uwur.api import Conditions
    e = mathhammer.engine()
    notes: list[str] = []
    a, b = mathhammer.army(attackers, notes), mathhammer.army(targets, notes)
    plan = e.allocate(a, b, phase, Conditions(flags=list(flags or [])), objective)
    return "\n".join([mathhammer.format_plan(plan)] + [f"Note: {n}" for n in notes])


def _bridge_errors(fn):
    """Command Center closed, unreachable or answering an error: said as text."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (cc.BridgeError, cc.BridgeUnavailable) as e:
            return str(e)
    return wrapper


@server.tool(annotations=READ_ONLY_LOCAL)
@_bridge_errors
def app_context() -> str:
    """What the user is looking at in Command Center 40K: the last window they used, its
    lists and the selected units (list name + unit index, for the other tools), and that
    window's own state (phase, board, faction...). Read it first when the user says "this
    unit", "my list" or "here"."""
    return cc_views.format_context(cc.get("/context", start=False))


@server.tool(annotations=READ_ONLY_LOCAL)
@_bridge_errors
def app_lists() -> str:
    """The army lists in Command Center 40K: name, faction, detachments, points, units.
    Works when the app is closed (starts its bridge without windows)."""
    return cc_views.format_lists(cc.get("/lists"))


@server.tool(annotations=READ_ONLY_LOCAL)
@_bridge_errors
def app_list(name: str) -> str:
    """One Command Center list: each unit by index (the index other tools use) with its
    label and points, the list's validity and warnings.

    Args:
        name: the list's name as app_lists gives it (or its file path).
    """
    return cc_views.format_list(cc.get(f"/lists/{urllib.parse.quote(name, safe='')}"))


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
