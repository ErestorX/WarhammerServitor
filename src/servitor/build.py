"""Normalized layer: clean, linked tables built from the raw ``wh_*`` tables.

``build(conn)`` recreates the current tables below from the raw layer (so it is safe to run
after every import), links them to rules entries (``rules.key``) and updates the ``points``
history. Out of scope and left out here: Warhammer Legends datasheets (source book named
"... Legends"), Boarding Actions detachments with their enhancements, stratagems and rules,
and the placeholder ("virtual") datasheet. Faction-less stratagems are kept only when typed
"Core Stratagem" (the ones on the core rules page, used by every datasheet); the export also
carries Boarding Actions, Challenger, mission-pack and older core stratagems, plus move and
shooting types (core rules entries of kind 'action'), none of them linked to a datasheet.

Tables
  factions, datasheets, datasheet_keywords, models, weapons, datasheet_abilities,
  unit_composition, wargear_options, leader_attachments,
  detachments, detachment_rules, detachment_rule_datasheets,
  enhancements, enhancement_datasheets, stratagems, stratagem_datasheets,
  points (history: valid_from / valid_to; current_points is the open rows),
  build_issues (what could not be parsed or linked, recreated by each build).

Points (``Datasheets_models_cost``) come as ordered lines per datasheet, parsed by
``parse_costs``:
  "YOUR UNIT COSTS" / "YOUR 1ST TO 2ND UNITS COST" / "YOUR 3RD+ UNIT COSTS"
        -> which copies of the unit the following prices apply to (copies_from/to);
  "5 models" / "6-10 models" -> a price (models_min/max);
  composition sub-headers ("3 Wolf Guard Headtaker") -> composition of the next price,
        given for the first tier only: later tiers inherit them by position;
  "AGENTS OF THE IMPERIUM Detachment" / "Assigned Agent" -> price context;
  "WARGEAR OPTIONS" then "per Storm Shield" -> wargear extras.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from . import db, history
from .query import clean, dedupe_cost_lines

SCHEMA = """
DROP TABLE IF EXISTS factions;
CREATE TABLE factions (
    id    TEXT PRIMARY KEY,
    name  TEXT NOT NULL,
    slug  TEXT NOT NULL,            -- rules.page of the faction's front page
    link  TEXT NOT NULL
);

DROP TABLE IF EXISTS datasheets;
CREATE TABLE datasheets (
    id                  TEXT PRIMARY KEY,
    faction_id          TEXT NOT NULL,
    name                TEXT NOT NULL,
    role                TEXT NOT NULL,
    source_id           TEXT,
    source_name         TEXT,
    loadout             TEXT NOT NULL,
    transport           TEXT NOT NULL,
    is_support          INTEGER NOT NULL,
    leader_text         TEXT NOT NULL,   -- leader_head + leader_footer
    damaged_w           TEXT NOT NULL,
    damaged_description TEXT NOT NULL,
    faction_keywords    TEXT NOT NULL,   -- comma-separated
    keywords            TEXT NOT NULL,   -- comma-separated, unit-wide ones
    link                TEXT NOT NULL
);

DROP TABLE IF EXISTS datasheet_keywords;
CREATE TABLE datasheet_keywords (
    datasheet_id TEXT NOT NULL,
    keyword      TEXT NOT NULL,
    model        TEXT NOT NULL,          -- '' = whole unit
    is_faction   INTEGER NOT NULL
);

DROP TABLE IF EXISTS models;
CREATE TABLE models (
    datasheet_id     TEXT NOT NULL,
    line             INTEGER NOT NULL,
    name             TEXT NOT NULL,
    m TEXT, t TEXT, sv TEXT, inv_sv TEXT, inv_sv_descr TEXT, w TEXT, ld TEXT, oc TEXT,
    base_size        TEXT,
    -- numeric copies for filtering / maths (NULL when not a plain number)
    move_in INTEGER, toughness INTEGER, save INTEGER, invuln INTEGER,
    wounds INTEGER, leadership INTEGER, objective_control INTEGER
);

DROP TABLE IF EXISTS weapons;
CREATE TABLE weapons (
    datasheet_id    TEXT NOT NULL,
    line            INTEGER NOT NULL,
    line_in_wargear INTEGER,
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL,       -- ranged | melee | ''
    range TEXT, a TEXT, bs_ws TEXT, s TEXT, ap TEXT, d TEXT,
    abilities       TEXT NOT NULL        -- e.g. 'ASSAULT, Rapid Fire 1'
);

DROP TABLE IF EXISTS datasheet_abilities;
CREATE TABLE datasheet_abilities (
    datasheet_id TEXT NOT NULL,
    line         INTEGER NOT NULL,
    name         TEXT NOT NULL,
    type         TEXT NOT NULL,          -- Core | Faction | Datasheet | Wargear | ...
    parameter    TEXT NOT NULL,          -- e.g. '5+' for Feel No Pain
    model        TEXT NOT NULL,
    description  TEXT NOT NULL,          -- empty for Core/Faction: see rule_key
    rule_key     TEXT                    -- rules.key of the core/faction rule
);

DROP TABLE IF EXISTS unit_composition;
CREATE TABLE unit_composition (datasheet_id TEXT NOT NULL, line INTEGER NOT NULL, text TEXT NOT NULL);

DROP TABLE IF EXISTS wargear_options;
CREATE TABLE wargear_options (datasheet_id TEXT NOT NULL, line INTEGER NOT NULL, text TEXT NOT NULL);

DROP TABLE IF EXISTS leader_attachments;
CREATE TABLE leader_attachments (leader_id TEXT NOT NULL, bodyguard_id TEXT NOT NULL);

DROP TABLE IF EXISTS detachments;
CREATE TABLE detachments (
    id                TEXT PRIMARY KEY,
    faction_id        TEXT NOT NULL,
    name              TEXT NOT NULL,
    dp                INTEGER,           -- detachment points cost
    force_dispositions TEXT NOT NULL,    -- comma-separated
    unique_tag        TEXT,              -- one detachment per tag (from the faction page)
    rule_key          TEXT
);

DROP TABLE IF EXISTS detachment_rules;
CREATE TABLE detachment_rules (
    id           TEXT PRIMARY KEY,
    detachment_id TEXT NOT NULL,
    faction_id   TEXT NOT NULL,
    name         TEXT NOT NULL,
    description  TEXT NOT NULL
);

DROP TABLE IF EXISTS detachment_rule_datasheets;
CREATE TABLE detachment_rule_datasheets (detachment_rule_id TEXT NOT NULL, datasheet_id TEXT NOT NULL);

DROP TABLE IF EXISTS enhancements;
CREATE TABLE enhancements (
    id             TEXT PRIMARY KEY,
    faction_id     TEXT NOT NULL,
    detachment_id  TEXT,
    name           TEXT NOT NULL,
    points         INTEGER,
    is_upgrade     INTEGER NOT NULL,     -- 'Upgrade' enhancements can go on non-characters
    support_leader TEXT NOT NULL,        -- e.g. 'LEADER: BULLGRYN SQUAD, OGRYN SQUAD'
    description    TEXT NOT NULL,
    rule_key       TEXT
);

DROP TABLE IF EXISTS enhancement_datasheets;
CREATE TABLE enhancement_datasheets (enhancement_id TEXT NOT NULL, datasheet_id TEXT NOT NULL);

DROP TABLE IF EXISTS stratagems;
CREATE TABLE stratagems (
    id            TEXT PRIMARY KEY,
    faction_id    TEXT NOT NULL,         -- '' for core stratagems
    detachment_id TEXT,                  -- NULL for core / faction-wide stratagems
    name          TEXT NOT NULL,
    type          TEXT NOT NULL,         -- e.g. 'Awakened Dynasty – Epic Deed Stratagem'
    cp            INTEGER,
    turn          TEXT NOT NULL,
    phase         TEXT NOT NULL,
    description   TEXT NOT NULL,
    rule_key      TEXT
);

DROP TABLE IF EXISTS stratagem_datasheets;
CREATE TABLE stratagem_datasheets (stratagem_id TEXT NOT NULL, datasheet_id TEXT NOT NULL);

DROP TABLE IF EXISTS build_issues;
CREATE TABLE build_issues (area TEXT NOT NULL, item TEXT NOT NULL, message TEXT NOT NULL);

CREATE INDEX IF NOT EXISTS datasheets_faction ON datasheets(faction_id);
CREATE INDEX IF NOT EXISTS models_ds ON models(datasheet_id);
CREATE INDEX IF NOT EXISTS weapons_ds ON weapons(datasheet_id);
CREATE INDEX IF NOT EXISTS abilities_ds ON datasheet_abilities(datasheet_id);
CREATE INDEX IF NOT EXISTS keywords_ds ON datasheet_keywords(datasheet_id);
CREATE INDEX IF NOT EXISTS strat_ds ON stratagem_datasheets(datasheet_id);
CREATE INDEX IF NOT EXISTS enh_ds ON enhancement_datasheets(datasheet_id);

-- Points history, kept across builds (never dropped).
CREATE TABLE IF NOT EXISTS points (
    key          TEXT NOT NULL,          -- kind|item_id|context|copies|models|composition|option
    kind         TEXT NOT NULL,          -- unit | wargear | enhancement | detachment (DP)
    faction_id   TEXT,
    item_id      TEXT NOT NULL,          -- datasheet / enhancement / detachment id: ids are
                                         -- only unique within a kind, always filter on kind
    item_name    TEXT NOT NULL,
    context      TEXT NOT NULL,          -- e.g. 'Assigned Agent'; '' normally
    copies_from  INTEGER,                -- price applies to the Nth..Mth copy of the unit
    copies_to    INTEGER,                -- NULL = and every further copy
    models_min   INTEGER,
    models_max   INTEGER,
    composition  TEXT NOT NULL,          -- e.g. '3 Wolf Guard Headtaker; 3 Hunting Wolf'
    option       TEXT NOT NULL,          -- wargear extra, e.g. 'Storm Shield'
    points       INTEGER NOT NULL,       -- DP for kind 'detachment'
    content_hash TEXT NOT NULL,
    snapshot_id  INTEGER,
    valid_from   TEXT NOT NULL,          -- Wahapedia export date (YYYY-MM-DD)
    valid_to     TEXT                    -- NULL while current
);
CREATE INDEX IF NOT EXISTS points_item ON points(item_id, valid_to);
CREATE INDEX IF NOT EXISTS points_key ON points(key, valid_to);
DROP VIEW IF EXISTS current_points;
CREATE VIEW current_points AS SELECT * FROM points WHERE valid_to IS NULL;
"""


# --- small helpers ---------------------------------------------------------------------

_CONFUSABLES = str.maketrans("аеорсухіАЕОРСХ’‘`", "aeopcyxiAEOPCX'''")  # Cyrillic lookalikes


def norm(text: str | None) -> str:
    """Comparison form of a name: NFKC, Latin lookalikes, straight quotes, no case/spaces."""
    text = unicodedata.normalize("NFKC", text or "").translate(_CONFUSABLES)
    return re.sub(r"\s+", " ", text).strip().casefold()


def _int(value: str | None) -> int | None:
    m = re.fullmatch(r"\s*(\d+)\s*(?:\+|\"|”)?\s*", value or "")
    return int(m.group(1)) if m else None


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, params)]


def _table(conn: sqlite3.Connection, name: str) -> list[dict[str, Any]]:
    return _rows(conn, f'SELECT * FROM "{name}"') if db.has_table(conn, name) else []


def _col(row: dict[str, Any], name: str) -> str:
    return (row.get(name) or "").strip()


@dataclass
class Issues:
    rows: list[tuple[str, str, str]] = field(default_factory=list)

    def add(self, area: str, item: str, message: str) -> None:
        self.rows.append((area, item, message))


# --- points ----------------------------------------------------------------------------

_TIER = re.compile(r"^YOUR (\d+)(?:ST|ND|RD|TH)(\+)?(?: TO (\d+)(?:ST|ND|RD|TH))? UNITS? COSTS?$")
_MODELS = re.compile(r"^(\d+)(?:\s*-\s*(\d+))? models?$", re.I)
_PER = re.compile(r"^per (.+)$", re.I)


@dataclass
class CostRow:
    context: str
    copies_from: int
    copies_to: int | None
    models_min: int | None
    models_max: int | None
    composition: str
    option: str
    points: int
    tier_index: int = 0  # position among the prices of its tier


def parse_costs(lines: list[dict[str, Any]]) -> tuple[list[CostRow], list[CostRow], list[str]]:
    """Parse one datasheet's ordered cost lines. Returns (unit prices, wargear extras, problems)."""
    units: list[CostRow] = []
    wargear: list[CostRow] = []
    problems: list[str] = []
    context, tier, section, pending = "", (1, None), "unit", []
    tier_count = 0
    for line in lines:
        raw = line.get("description") or ""
        text = clean(raw)
        cost = (line.get("cost") or "").strip()
        if "dsHeaderAoI" in raw:
            context, tier, section, pending, tier_count = text, (1, None), "unit", [], 0
            continue
        if "dsHeaderComp" in raw:
            pending.append(text)
            continue
        upper = text.upper()
        if upper == "YOUR UNIT COSTS":
            tier, section, tier_count = (1, None), "unit", 0
            continue
        m = _TIER.match(upper)
        if m:
            first, plus, last = int(m.group(1)), m.group(2), m.group(3)
            tier = (first, int(last) if last else (None if plus else first))
            section, tier_count = "unit", 0
            continue
        if upper == "WARGEAR OPTIONS":
            section = "wargear"
            continue
        points = _int(cost)
        if points is None:
            problems.append(f"unrecognised line {text!r} (cost {cost!r})")
            continue
        if section == "wargear":
            m = _PER.match(text)
            if m:
                # Wargear extras apply whatever the context (e.g. both Agents prices).
                wargear.append(CostRow("", 1, None, None, None, "", m.group(1), points))
                continue
        m = _MODELS.match(text)
        if m and section == "unit":
            lo = int(m.group(1))
            hi = int(m.group(2)) if m.group(2) else lo
            units.append(CostRow(context, tier[0], tier[1], lo, hi, "; ".join(pending), "",
                                 points, tier_count))
            pending, tier_count = [], tier_count + 1
            continue
        problems.append(f"unrecognised priced line {text!r} ({cost})")

    # Compositions are usually printed for the first tier only: copy them by position.
    first_tiers: dict[str, list[CostRow]] = {}
    for row in units:
        first_tiers.setdefault(row.context, [])
        if row.copies_from == min(r.copies_from for r in units if r.context == row.context):
            first_tiers[row.context].append(row)
    for row in units:
        ref = first_tiers.get(row.context, [])
        if row.composition or row in ref or not any(r.composition for r in ref):
            continue
        if row.tier_index < len(ref) and ref[row.tier_index].models_min == row.models_min:
            row.composition = ref[row.tier_index].composition
        else:
            problems.append(f"no composition for {row.models_min} models "
                            f"(copies {row.copies_from}+)")
    return units, wargear, problems


def _points_key(kind: str, item_id: str, row: CostRow | None = None) -> str:
    if row is None:
        return f"{kind}|{item_id}"
    copies = f"{row.copies_from}-{row.copies_to or ''}"
    models = f"{row.models_min or ''}-{row.models_max or ''}"
    return "|".join([kind, item_id, row.context, copies, models, row.composition, row.option])


# --- rules links -----------------------------------------------------------------------

class RuleIndex:
    """Finds rules entries by (kind, section, title), preferring a given page."""

    def __init__(self, conn: sqlite3.Connection):
        self.by_name: dict[tuple[str, str, str], list[tuple[str, str]]] = {}
        self.core_abilities: dict[str, str] = {}
        if not db.has_table(conn, "rules") or "key" not in db.table_columns(conn, "rules"):
            return
        for r in conn.execute("SELECT page, kind, section, title, key FROM rules WHERE key IS NOT NULL"):
            page, kind, section, title, key = r
            title_n = norm(re.sub(r"\s+UPGRADE$", "", title))
            self.by_name.setdefault((kind, norm(section), title_n), []).append((page, key))
            self.by_name.setdefault((kind, "", title_n), []).append((page, key))
            if page == "core-rules" and kind == "ability":
                for part in title.split(" / "):  # "LEADER / SUPPORT", "[ANTI]"
                    self.core_abilities.setdefault(norm(part.strip("[] ")), key)

    def find(self, kind: str, title: str, section: str = "", page: str = "") -> str | None:
        hits = self.by_name.get((kind, norm(section), norm(title)), [])
        for p, key in hits:
            if p == page:
                return key
        return hits[0][1] if hits else None


# --- build -----------------------------------------------------------------------------

def _export_day(conn: sqlite3.Connection) -> str:
    rows = _table(conn, "wh_last_update")
    value = next(iter(rows[0].values()), "") if rows else ""
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return date.today().isoformat()


def build(conn: sqlite3.Connection) -> dict[str, int]:
    """Recreate the normalized tables from the raw layer. Returns {table: rows}."""
    if not db.has_table(conn, "wh_datasheets"):
        raise LookupError("Raw Wahapedia tables not found. Run `servitor fetch --import` first.")
    issues = Issues()
    rules = RuleIndex(conn)
    day = _export_day(conn)
    snapshot = conn.execute(
        "SELECT MAX(snapshot_id) FROM raw_tables WHERE source = 'wahapedia'").fetchone()[0]

    with conn:
        conn.executescript(SCHEMA)

        # Factions
        slugs: dict[str, str] = {}
        for f in _table(conn, "wh_factions"):
            slug = _col(f, "link").rstrip("/").rsplit("/", 1)[-1]
            slugs[f["id"]] = slug
            conn.execute("INSERT INTO factions VALUES (?, ?, ?, ?)",
                         (f["id"], _col(f, "name"), slug, _col(f, "link")))

        # Datasheets (minus Legends and placeholders)
        sources = {s["id"]: s for s in _table(conn, "wh_source")}
        keywords: dict[str, list[dict[str, Any]]] = {}
        for k in _table(conn, "wh_datasheets_keywords"):
            keywords.setdefault(k["datasheet_id"], []).append(k)
        kept: set[str] = set()
        for d in _table(conn, "wh_datasheets"):
            source = sources.get(_col(d, "source_id"), {})
            if "legends" in _col(source, "name").lower() or _col(d, "virtual") == "true":
                continue
            kws = keywords.get(d["id"], [])
            fkw = sorted({_col(k, "keyword") for k in kws if _col(k, "is_faction_keyword") == "true"})
            ukw = sorted({_col(k, "keyword") for k in kws
                          if _col(k, "is_faction_keyword") != "true" and not _col(k, "model")})
            conn.execute(
                "INSERT INTO datasheets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (d["id"], _col(d, "faction_id"), _col(d, "name"), _col(d, "role"),
                 _col(d, "source_id") or None, _col(source, "name") or None,
                 clean(d.get("loadout")), clean(d.get("transport")),
                 int(_col(d, "is_support") == "true"),
                 clean("\n".join(filter(None, [d.get("leader_head"), d.get("leader_footer")]))),
                 _col(d, "damaged_w"), clean(d.get("damaged_description")),
                 ", ".join(fkw), ", ".join(ukw), _col(d, "link")),
            )
            kept.add(d["id"])
            if not source:
                issues.add("datasheets", d["name"], "no source book")
        conn.executemany(
            "INSERT INTO datasheet_keywords VALUES (?, ?, ?, ?)",
            [(k["datasheet_id"], _col(k, "keyword"), _col(k, "model"),
              int(_col(k, "is_faction_keyword") == "true"))
             for ks in keywords.values() for k in ks if k["datasheet_id"] in kept],
        )
        faction_of = {r[0]: r[1] for r in conn.execute("SELECT id, faction_id FROM datasheets")}

        conn.executemany(
            "INSERT INTO models VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(m["datasheet_id"], _int(m.get("line")) or 0, _col(m, "name"),
              _col(m, "m"), _col(m, "t"), _col(m, "sv"), _col(m, "inv_sv"),
              clean(m.get("inv_sv_descr")), _col(m, "w"), _col(m, "ld"), _col(m, "oc"),
              _col(m, "base_size"),
              _int(m.get("m")), _int(m.get("t")), _int(m.get("sv")), _int(m.get("inv_sv")),
              _int(m.get("w")), _int(m.get("ld")), _int(m.get("oc")))
             for m in _table(conn, "wh_datasheets_models") if m["datasheet_id"] in kept],
        )
        conn.executemany(
            "INSERT INTO weapons VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(w["datasheet_id"], _int(w.get("line")) or 0, _int(w.get("line_in_wargear")),
              clean(w.get("name")), _col(w, "type").lower(), _col(w, "range"), _col(w, "a"),
              _col(w, "bs_ws"), _col(w, "s"), _col(w, "ap"), _col(w, "d"),
              clean(w.get("description")))
             for w in _table(conn, "wh_datasheets_wargear") if w["datasheet_id"] in kept],
        )

        # Abilities: core/faction ones are references, linked to their rules entry.
        shared = {a["id"]: a for a in _table(conn, "wh_abilities")}
        ability_rows = []
        for a in _table(conn, "wh_datasheets_abilities"):
            if a["datasheet_id"] not in kept:
                continue
            ref = shared.get(_col(a, "ability_id"), {})
            name = clean(a.get("name")) or clean(ref.get("name"))
            kind = _col(a, "type")
            rule_key = None
            if kind == "Core":
                rule_key = rules.core_abilities.get(norm(name))
            elif kind == "Faction":
                page = slugs.get(faction_of.get(a["datasheet_id"], ""), "")
                rule_key = rules.find("army_rule", name, "Army Rules", page)
            if kind == "Faction" and rule_key is None:  # "Cabal of Sorcerers (X only)"
                rule_key = rules.find("army_rule", re.sub(r"\s*\([^)]*\bonly\)$", "", name),
                                      "Army Rules", page)
            if kind in ("Core", "Faction") and rule_key is None and rules.by_name:
                issues.add("abilities", name, f"no {kind.lower()} rules entry")
            ability_rows.append((a["datasheet_id"], _int(a.get("line")) or 0, name, kind,
                                 _col(a, "parameter"), _col(a, "model"),
                                 clean(a.get("description")), rule_key))
        conn.executemany("INSERT INTO datasheet_abilities VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         ability_rows)

        for table, raw in (("unit_composition", "wh_datasheets_unit_composition"),
                           ("wargear_options", "wh_datasheets_options")):
            conn.executemany(
                f"INSERT INTO {table} VALUES (?, ?, ?)",
                [(r["datasheet_id"], _int(r.get("line")) or 0, clean(r.get("description")))
                 for r in _table(conn, raw) if r["datasheet_id"] in kept],
            )
        conn.executemany(
            "INSERT INTO leader_attachments VALUES (?, ?)",
            [(r["leader_id"], r["attached_id"]) for r in _table(conn, "wh_datasheets_leader")
             if r["leader_id"] in kept and r["attached_id"] in kept],
        )

        # Detachments (minus Boarding Actions) and everything hanging off them.
        detachments: dict[str, dict[str, Any]] = {}
        for d in _table(conn, "wh_detachments"):
            if _col(d, "type") == "Boarding Actions":
                continue
            page = slugs.get(_col(d, "faction_id"), "")
            key = rules.find("detachment", _col(d, "name"), _col(d, "name"), page)
            unique = None
            if key:
                text = conn.execute("SELECT text FROM rules WHERE key = ?", (key,)).fetchone()
                m = re.match(r"UNIQUE: (.+)", text[0] if text else "")
                unique = m.group(1).strip() if m else None
            elif rules.by_name:
                issues.add("detachments", d["name"], "no rules entry on the faction page")
            detachments[d["id"]] = d
            conn.execute("INSERT INTO detachments VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (d["id"], _col(d, "faction_id"), _col(d, "name"), _int(d.get("dp")),
                          _col(d, "force_disposition"), unique, key))

        detachment_rules = set()
        for a in _table(conn, "wh_detachment_abilities"):
            if _col(a, "detachment_id") not in detachments:
                continue
            detachment_rules.add(a["id"])
            conn.execute("INSERT INTO detachment_rules VALUES (?, ?, ?, ?, ?)",
                         (a["id"], _col(a, "detachment_id"), _col(a, "faction_id"),
                          clean(a.get("name")), clean(a.get("description"))))
        conn.executemany(
            "INSERT INTO detachment_rule_datasheets VALUES (?, ?)",
            [(r["detachment_ability_id"], r["datasheet_id"])
             for r in _table(conn, "wh_datasheets_detachment_abilities")
             if r["detachment_ability_id"] in detachment_rules and r["datasheet_id"] in kept],
        )

        enhancements: dict[str, dict[str, Any]] = {}
        for e in _table(conn, "wh_enhancements"):
            det = detachments.get(_col(e, "detachment_id"))
            if det is None:
                if _col(e, "detachment_id"):
                    continue  # Boarding Actions
                issues.add("enhancements", e["name"], "no detachment")
            page = slugs.get(_col(e, "faction_id"), "")
            key = rules.find("enhancement", _col(e, "name"), _col(det, "name") if det else "", page)
            if key is None and rules.by_name:
                issues.add("enhancements", e["name"], "no rules entry")
            enhancements[e["id"]] = e
            conn.execute(
                "INSERT INTO enhancements VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (e["id"], _col(e, "faction_id"), _col(e, "detachment_id") or None,
                 clean(e.get("name")), _int(e.get("cost")), int(_col(e, "upgrade") == "true"),
                 clean(e.get("support_leader")), clean(e.get("description")), key),
            )
        conn.executemany(
            "INSERT INTO enhancement_datasheets VALUES (?, ?)",
            [(r["enhancement_id"], r["datasheet_id"])
             for r in _table(conn, "wh_datasheets_enhancements")
             if r["enhancement_id"] in enhancements and r["datasheet_id"] in kept],
        )

        stratagems = set()
        dropped = 0
        for s in _table(conn, "wh_stratagems"):
            det = detachments.get(_col(s, "detachment_id"))
            if det is None and _col(s, "detachment_id"):
                continue  # Boarding Actions
            faction = _col(s, "faction_id")
            if not faction and _col(s, "type") != "Core Stratagem":
                dropped += 1  # not a current core stratagem, see the module docstring
                continue
            if det:
                key = rules.find("stratagem", _col(s, "name"), _col(det, "name"),
                                 slugs.get(faction, ""))
            else:
                key = rules.find("stratagem", _col(s, "name"), "", "core-rules" if not faction
                                 else slugs.get(faction, ""))
            if key is None and rules.by_name:
                issues.add("stratagems", s["name"], "no rules entry")
            stratagems.add(s["id"])
            conn.execute(
                "INSERT INTO stratagems VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (s["id"], faction, _col(s, "detachment_id") or None, clean(s.get("name")),
                 clean(s.get("type")), _int(s.get("cp_cost")), _col(s, "turn"),
                 _col(s, "phase"), clean(s.get("description")), key),
            )
        conn.executemany(
            "INSERT INTO stratagem_datasheets VALUES (?, ?)",
            [(r["stratagem_id"], r["datasheet_id"])
             for r in _table(conn, "wh_datasheets_stratagems")
             if r["stratagem_id"] in stratagems and r["datasheet_id"] in kept],
        )

        # Points, with history.
        names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM datasheets")}
        cost_lines: dict[str, list[dict[str, Any]]] = {}
        for line in _table(conn, "wh_datasheets_models_cost"):
            cost_lines.setdefault(line["datasheet_id"], []).append(line)
        items: dict[str, dict[str, Any]] = {}

        def add(kind: str, item_id: str, name: str, faction: str, value: int,
                row: CostRow | None = None) -> None:
            key = _points_key(kind, item_id, row)
            if key in items:
                issues.add("points", name, f"duplicate price key {key}")
                return
            items[key] = {
                "kind": kind, "faction_id": faction, "item_id": item_id, "item_name": name,
                "context": row.context if row else "",
                "copies_from": row.copies_from if row else None,
                "copies_to": row.copies_to if row else None,
                "models_min": row.models_min if row else None,
                "models_max": row.models_max if row else None,
                "composition": row.composition if row else "",
                "option": row.option if row else "",
                "points": value, "content_hash": history.content_hash(value),
                "snapshot_id": snapshot,
            }

        for ds_id in kept:
            lines = sorted(cost_lines.get(ds_id, []), key=lambda r: _int(r.get("line")) or 0)
            units, wargear, problems = parse_costs(dedupe_cost_lines(lines))
            for p in problems:
                issues.add("points", names[ds_id], p)
            if not units:
                issues.add("points", names[ds_id], "no unit price")
            for row in units:
                add("unit", ds_id, names[ds_id], faction_of[ds_id], row.points, row)
            for row in wargear:
                add("wargear", ds_id, names[ds_id], faction_of[ds_id], row.points, row)
        for e in enhancements.values():
            if _int(e.get("cost")) is not None:
                add("enhancement", e["id"], clean(e.get("name")), _col(e, "faction_id"),
                    _int(e.get("cost")))
        for d in detachments.values():
            if _int(d.get("dp")) is not None:
                add("detachment", d["id"], _col(d, "name"), _col(d, "faction_id"),
                    _int(d.get("dp")))
        synced = history.sync(conn, "points", items, day)
        if synced.skipped:
            issues.add("points", "history", f"export dated {day} is older than the points "
                       "history: history left unchanged")

        conn.executemany("INSERT INTO build_issues VALUES (?, ?, ?)", issues.rows)

    tables = ["factions", "datasheets", "models", "weapons", "datasheet_abilities",
              "leader_attachments", "detachments", "detachment_rules", "enhancements",
              "stratagems", "stratagem_datasheets", "current_points", "build_issues"]
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
    counts["outdated core stratagems skipped"] = dropped
    counts["points changed"] = synced.changed
    counts["points new"] = synced.opened
    counts["points removed"] = synced.closed
    return counts
