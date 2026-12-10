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
from contextlib import closing
from pathlib import Path

from mcp.server.mcpserver import Image, MCPServer
from mcp.types import ToolAnnotations

from . import db, query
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
"""

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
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


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
