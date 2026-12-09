"""Import army lists written as text: Warhammer 40,000 app exports, NewRecruit exports, and
looser hand-edited variants of them (as posted on Listhammer, Reddit, Discord...).

The app and NewRecruit share one layout:

    <list name> (2,000 Points)              header block: name, faction, sub-faction,
    Space Marines                           detachments with their total DP, force
    Iron Hands                              disposition and battle size, in this order
    Medusa's Wrath and Phobos Shadow Force (3 Detachment Points)
    Purge the Foe
    Strike Force (2,000 Points)

    CHARACTERS                              section headings (ignored)

    Librarian in Phobos Armour (100 Points) unit line: name + points as listed (including
    • Warlord                               enhancement and priced wargear)
    • 1x Force Weapon                       single-model units: wargear bullets
    • Enhancements: Master of the Machine War

    Eliminator Squad (85 Points)
    • 2x Eliminator                         "•" model lines, "◦" their wargear
    ◦ 2x Las fusil

    Exported with App Version: ...          footer: tells the formats apart

Neither format says which leader is attached to which unit, so imported rosters have
``attachments_known = False``. Unit names are matched by the validator (case-insensitive,
with suggestions); detachment lines are split on "," / "and" using the known names.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from ..build import norm
from .roster import Roster, RosterUnit
from .validate import Result, validate

_POINTS = r"[\(\[]\s*(\d[\d,.]*)\s*(?:points|pts|pt|p)?\.?\s*[\)\]]"
_UNIT = re.compile(rf"^(?:(\d+)\s*x\s+)?(.+?)\s*{_POINTS}\s*$", re.I)
_LOOSE_UNIT = re.compile(r"^(?:(\d+)\s*x\s+)?(.+?)\s*[:\-–]?\s*(\d[\d,]*)\s*(?:points|pts)\s*$", re.I)
_BULLET = re.compile(r"^\s*([•◦\-\*+>]|▪|•|◦)\s*(.*)$")
_COUNT = re.compile(r"^(\d+)\s*x\s*(.+)$", re.I)
_DP = re.compile(r"^(.+?)\s*\(\s*(\d+)\s*Detachment Points?\s*\)\s*$", re.I)
_SIZE = re.compile(r"^(Incursion|Strike Force|Onslaught)\b", re.I)
_DISPOSITIONS = {"take and hold", "purge the foe", "disruption", "reconnaissance",
                 "priority assets"}
_SECTIONS = {"characters", "character", "battleline", "dedicated transports",
             "dedicated transport", "other datasheets", "allied units", "fortifications",
             "epic heroes", "infantry", "vehicles", "monsters", "units"}
_SUB_BULLETS = ("◦", "◦", "-", "*", "+", ">")


@dataclass
class ImportedList:
    roster: Roster
    source_format: str  # gw-app | newrecruit | text
    stated_total: int | None = None
    stated_dp: int | None = None
    subfactions: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)  # lines the importer could not place


def _int(text: str) -> int:
    return int(re.sub(r"[^\d]", "", text))


def detect_format(text: str) -> str:
    if re.search(r"Exported with App Version", text, re.I):
        return "gw-app"
    if re.search(r"New ?Recruit", text, re.I):
        return "newrecruit"
    return "text"


def split_detachments(text: str, known: set[str]) -> list[str]:
    """'A, B and C' -> names, keeping names that themselves contain 'and' or commas."""
    parts = [p for p in re.split(r"\s*,\s*|\s+(?:and|&|\+)\s+", text.strip()) if p]
    out, i = [], 0
    while i < len(parts):
        for j in range(len(parts), i, -1):  # longest known name first
            joined = " and ".join(parts[i:j])
            if norm(joined) in known or j == i + 1:
                out.append(joined)
                i = j
                break
    return out


def parse_list(text: str, conn: sqlite3.Connection | None = None) -> ImportedList:
    """Parse an exported/pasted list into a Roster (not validated)."""
    fmt = detect_format(text)
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").split("\n")]
    known_detachments = ({norm(r[0]) for r in conn.execute("SELECT name FROM detachments")}
                         if conn is not None else set())

    roster = Roster(faction="", battle_size="")
    result = ImportedList(roster, fmt)
    units: list[RosterUnit] = []
    group: list[RosterUnit] = []  # the current unit line ("2x Unit" gives two copies)
    unit: RosterUnit | None = None  # its first copy: gets Warlord / enhancement
    models: dict[str, int] = {}
    items: dict[str, int] = {}
    has_models = False

    def close_unit() -> None:
        for u in group:  # copies share the listed models and wargear
            if has_models:
                u.models = sum(models.values())
                u.composition = "; ".join(f"{n} {name}" for name, n in models.items())
            u.wargear = dict(items)  # every item for now; priced ones are kept below

    in_header = True
    seen = 0  # non-empty lines so far: only the very first one can be the list's title
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        seen += 1
        if re.match(r"^(Exported (with|from)|Created with|https?://)", line, re.I):
            continue
        bullet = _BULLET.match(raw)
        if bullet and unit is not None:
            mark, body = bullet.group(1), bullet.group(2).strip()
            # "◦" is always a sub-item; other marks ("-", "*"...) only when indented under
            # a model line of this unit.
            indent = len(raw) - len(raw.lstrip())
            sub = mark in ("◦", "◦") or (mark in _SUB_BULLETS and indent > 0 and models)
            low = body.lower()
            if low == "warlord":
                unit.warlord = True
            elif re.match(r"^enhancements?\s*:", low):
                unit.enhancement = re.sub(r"\s*[\(\[].*$", "", body.split(":", 1)[1]).strip()
            else:
                m = _COUNT.match(body)
                count, name = (int(m.group(1)), m.group(2).strip()) if m else (1, body)
                if sub:  # "◦ 2x Las fusil": wargear of the model line above
                    has_models = True
                    items[name] = items.get(name, 0) + count
                else:
                    # A "•" line is a model line if "◦" lines follow; decide when they do.
                    models[name] = models.get(name, 0) + count
                    items[name] = items.get(name, 0) + count
            continue
        m = _UNIT.match(line) or (None if in_header and not units else _LOOSE_UNIT.match(line))
        if m and not _DP.match(line):
            if seen == 1 and not _SIZE.match(line):  # title line: list name and total
                roster.name = m.group(2).strip()
                result.stated_total = _int(m.group(3))
                continue
            if in_header and _SIZE.match(line):
                roster.battle_size = _SIZE.match(line).group(1)
                continue
            close_unit()
            in_header = False
            copies = int(m.group(1) or 1)
            group = [RosterUnit(id=f"u{len(units) + i + 1}", name=m.group(2).strip(),
                                stated_points=_int(m.group(3)) // copies) for i in range(copies)]
            units += group
            unit = group[0]
            models, items, has_models = {}, {}, False
            continue
        if line.lower().rstrip(":") in _SECTIONS:
            in_header = False
            continue
        if in_header:
            dp = _DP.match(line)
            if dp:
                roster.detachments = split_detachments(dp.group(1), known_detachments)
                result.stated_dp = int(dp.group(2))
            elif _SIZE.match(line):
                roster.battle_size = _SIZE.match(line).group(1)
            elif norm(line) in _DISPOSITIONS:
                roster.force_disposition = line
            elif not roster.faction:
                roster.faction = line
            else:
                result.subfactions.append(line)
            continue
        result.unread.append(line)
    close_unit()

    if conn is not None:  # keep only the options priced for that datasheet
        for u in units:
            priced = {norm(r[0]): r[0] for r in conn.execute(
                "SELECT DISTINCT p.option FROM points p JOIN datasheets d ON d.id = p.item_id "
                "WHERE p.kind = 'wargear' AND lower(d.name) = lower(?)", (u.name,))}
            u.wargear = {priced[norm(k)]: v for k, v in u.wargear.items() if norm(k) in priced}
    roster.units = units
    roster.attachments_known = False
    roster.source = fmt
    return result


def validate_text(conn: sqlite3.Connection, text: str, as_of: str | None = None
                  ) -> tuple[ImportedList, Result]:
    """Import a text list and validate it, adding import problems to the findings."""
    imported = parse_list(text, conn)
    res = validate(conn, imported.roster, as_of)
    for line in imported.unread:
        res.add("warning", "import", f"Line not understood, ignored: {line!r}")
    if imported.stated_total is not None and res.size and imported.stated_total != res.points:
        res.add("note", "points", f"The list states {imported.stated_total} points in total, "
                                  f"the data gives {res.points}.")
    if imported.stated_dp is not None and res.detachments and imported.stated_dp != res.dp:
        res.add("note", "25.03", f"The list states {imported.stated_dp} detachment points, "
                                 f"the data gives {res.dp}.")
    if imported.subfactions:
        res.add("note", "25.02", "Sub-faction line(s) kept for reference only: "
                                 + ", ".join(imported.subfactions) + ".")
    return imported, res
