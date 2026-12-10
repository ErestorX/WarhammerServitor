"""Read-side lookups on the raw Wahapedia tables.

Column names follow the 10th edition export spec. If the 11th edition files differ,
``servitor columns <table>`` shows the real headers so this module can be adjusted.
"""

from __future__ import annotations

import html
import re
import sqlite3
from typing import Any

from . import db

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t]+")


def clean(text: str | None) -> str:
    """Strip Wahapedia's HTML markup down to plain text."""
    if not text:
        return ""
    text = re.sub(r"<br\s*/?>|</p>|</li>", "\n", text, flags=re.I)
    text = _TAG.sub("", text)
    text = html.unescape(text)
    return "\n".join(_WS.sub(" ", line).strip() for line in text.splitlines()).strip()


def _require(conn: sqlite3.Connection, table: str, *cols: str) -> None:
    if not db.has_table(conn, table):
        raise LookupError(f"Table {table} not found. Run `servitor import` first.")
    have = set(db.table_columns(conn, table))
    missing = [c for c in cols if c not in have]
    if missing:
        raise LookupError(
            f"{table} has no column(s) {missing}. Actual columns: {sorted(have)}"
        )


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, params)]


def list_factions(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    _require(conn, "wh_factions", "id", "name")
    return _rows(conn, "SELECT id, name FROM wh_factions ORDER BY name")


def find_faction(conn: sqlite3.Connection, query: str) -> list[dict[str, Any]]:
    _require(conn, "wh_factions", "id", "name")
    return _rows(
        conn,
        "SELECT id, name FROM wh_factions WHERE name LIKE ? OR id = ? ORDER BY name",
        (f"%{query}%", query),
    )


def _faction_keywords(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """{datasheet_id: {faction keywords}} from Datasheets_keywords."""
    if not db.has_table(conn, "wh_datasheets_keywords"):
        return {}
    out: dict[str, set[str]] = {}
    for r in conn.execute(
        "SELECT datasheet_id, keyword FROM wh_datasheets_keywords "
        "WHERE lower(is_faction_keyword) = 'true'"
    ):
        out.setdefault(r["datasheet_id"], set()).add(r["keyword"])
    return out


def datasheet_ids_for_faction(conn: sqlite3.Connection, faction: str) -> set[str] | None:
    """Datasheet ids usable by ``faction``, or None if nothing matches.

    ``faction`` can be a Wahapedia faction id/name ("SM", "Space Marines") or a faction
    keyword such as a chapter ("Blood Angels"). Chapters are not factions in the export:
    their units sit under the parent faction (SM) and carry the chapter as a faction
    keyword. For a keyword we return the units with that keyword plus the parent
    faction's generic units, i.e. those whose faction keywords are all "base" keywords
    (present on most of the faction's datasheets, like "Adeptus Astartes").
    """
    direct = _rows(
        conn,
        "SELECT d.id FROM wh_datasheets d LEFT JOIN wh_factions f ON f.id = d.faction_id "
        "WHERE lower(d.faction_id) = lower(?) OR f.name LIKE ?",
        (faction, f"%{faction}%"),
    )
    if direct:
        return {r["id"] for r in direct}

    fkw = _faction_keywords(conn)
    needle = faction.lower()
    tagged = {ds for ds, kws in fkw.items() if any(needle in k.lower() for k in kws)}
    if not tagged:
        return None

    faction_of = {r["id"]: r["faction_id"] for r in conn.execute("SELECT id, faction_id FROM wh_datasheets")}
    parents = {faction_of[ds] for ds in tagged if ds in faction_of}
    result = set(tagged)
    for parent in parents:
        members = [ds for ds, f in faction_of.items() if f == parent]
        counts: dict[str, int] = {}
        for ds in members:
            for k in fkw.get(ds, ()):
                counts[k] = counts.get(k, 0) + 1
        base = {k for k, n in counts.items() if n > len(members) / 2}
        result |= {ds for ds in members if fkw.get(ds, set()) <= base}
    return result


def find_datasheets(
    conn: sqlite3.Connection, name: str, faction: str | None = None
) -> list[dict[str, Any]]:
    """Datasheets whose name contains ``name``; optionally filtered by faction
    (id, name, or faction keyword such as a chapter, see ``datasheet_ids_for_faction``)."""
    _require(conn, "wh_datasheets", "id", "name", "faction_id")
    rows = _rows(
        conn,
        "SELECT d.id, d.name, d.faction_id, f.name AS faction "
        "FROM wh_datasheets d LEFT JOIN wh_factions f ON f.id = d.faction_id "
        "WHERE d.name LIKE ? "
        + ("AND d.id IN (SELECT id FROM datasheets) " if db.has_table(conn, "datasheets") else "")
        + "ORDER BY (lower(d.name) = lower(?)) DESC, length(d.name), d.name",
        (f"%{name}%", name),
    )
    if faction:
        allowed = datasheet_ids_for_faction(conn, faction)
        if allowed is None:
            raise LookupError(f"No faction or faction keyword matches '{faction}'.")
        rows = [r for r in rows if r["id"] in allowed]
    return rows


def _optional(conn: sqlite3.Connection, table: str, sql: str, params: tuple) -> list[dict[str, Any]]:
    return _rows(conn, sql, params) if db.has_table(conn, table) else []


def datasheet(conn: sqlite3.Connection, datasheet_id: str) -> dict[str, Any]:
    """Everything known about one datasheet, as plain Python data."""
    _require(conn, "wh_datasheets", "id")
    head = _rows(conn, "SELECT * FROM wh_datasheets WHERE id = ?", (datasheet_id,))
    if not head:
        raise LookupError(f"No datasheet with id {datasheet_id}")
    p = (datasheet_id,)
    out: dict[str, Any] = {"datasheet": head[0]}
    out["models"] = _optional(conn, "wh_datasheets_models",
                              "SELECT * FROM wh_datasheets_models WHERE datasheet_id = ?", p)
    out["wargear"] = _optional(conn, "wh_datasheets_wargear",
                               "SELECT * FROM wh_datasheets_wargear WHERE datasheet_id = ?", p)
    out["keywords"] = _optional(conn, "wh_datasheets_keywords",
                                "SELECT * FROM wh_datasheets_keywords WHERE datasheet_id = ?", p)
    if db.has_table(conn, "wh_abilities"):
        # Core/faction abilities are stored by reference: take their name from Abilities.csv.
        out["abilities"] = _rows(
            conn,
            "SELECT da.*, a.name AS ref_name FROM wh_datasheets_abilities da "
            "LEFT JOIN wh_abilities a ON a.id = da.ability_id "
            "WHERE da.datasheet_id = ? ORDER BY CAST(da.line AS INTEGER)",
            p,
        )
    else:
        out["abilities"] = _optional(conn, "wh_datasheets_abilities",
                                     "SELECT * FROM wh_datasheets_abilities WHERE datasheet_id = ?", p)
    out["points"] = dedupe_cost_lines(_optional(
        conn, "wh_datasheets_models_cost",
        "SELECT * FROM wh_datasheets_models_cost WHERE datasheet_id = ? "
        "ORDER BY CAST(line AS INTEGER)", p))
    out["prices"] = current_prices(conn, "unit", datasheet_id) + current_prices(
        conn, "wargear", datasheet_id)
    return out


def dedupe_cost_lines(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Undo a Wahapedia export glitch in Datasheets_models_cost.

    Some datasheets list every cost line twice in a row, then the whole block once more
    (A A B B C C A B C). Only that exact shape is collapsed to its last third: other
    repeats are meaningful (composition sub-headers, Agents of the Imperium prices).
    """
    key = [((r.get("description") or "").strip(), (r.get("cost") or "").strip()) for r in rows]
    n = len(key)
    if n == 0 or n % 3:
        return rows
    tail = key[2 * n // 3:]
    if key[: 2 * n // 3] == [k for k in tail for _ in (0, 1)]:
        return rows[2 * n // 3:]
    return rows


def format_datasheet(sheet: dict[str, Any]) -> str:
    """Compact human/LLM-readable text version of ``datasheet()``."""
    d = sheet["datasheet"]
    lines = [f"# {d.get('name', '?')}  (id {d.get('id')}, faction {d.get('faction_id')})"]

    if sheet["models"]:
        lines.append("\n## Profiles  M | T | Sv | W | Ld | OC | Inv")
        for m in sheet["models"]:
            lines.append(
                f"- {m.get('name', '')}: {m.get('m', '')} | {m.get('t', '')} | {m.get('sv', '')} | "
                f"{m.get('w', '')} | {m.get('ld', '')} | {m.get('oc', '')} | {m.get('inv_sv', '') or '-'}"
            )
    if sheet["wargear"]:
        lines.append("\n## Weapons  Range | A | BS/WS | S | AP | D")
        for w in sheet["wargear"]:
            desc = clean(w.get("description"))
            lines.append(
                f"- {clean(w.get('name'))}: {w.get('range', '')} | {w.get('a', '')} | "
                f"{w.get('bs_ws', '')} | {w.get('s', '')} | {w.get('ap', '')} | {w.get('d', '')}"
                + (f"  [{desc}]" if desc else "")
            )
    if sheet["abilities"]:
        lines.append("\n## Abilities")
        for a in sheet["abilities"]:
            name = clean(a.get("name")) or clean(a.get("ref_name")) or a.get("ability_id", "")
            param = (a.get("parameter") or "").strip()
            if param:
                name = f"{name} {param}"
            kind = (a.get("type") or "").strip()
            desc = clean(a.get("description"))
            if desc:
                lines.append(f"- {name}: {desc}")
            else:
                lines.append(f"- {name}" + (f" ({kind})" if kind else ""))
    if sheet["keywords"]:
        kws = sorted({k.get("keyword", "") for k in sheet["keywords"] if k.get("keyword")})
        lines.append("\n## Keywords\n" + ", ".join(kws))
    if sheet.get("prices"):
        lines.append("\n## Points")
        lines += format_prices(sheet["prices"])
    elif sheet["points"]:
        lines.append("\n## Points")
        for c in sheet["points"]:
            desc = clean(c.get("description"))
            if not (c.get("cost") or "").strip():
                # Section header, e.g. "YOUR 1ST TO 2ND UNITS COST" / "YOUR 3RD+ UNIT COSTS":
                # 11th edition prices later copies of a unit differently, so keep these.
                lines.append(f"  {desc}:")
                continue
            lines.append(f"- {desc}: {c.get('cost')}")
    return "\n".join(lines)


# --- Rules text (rules / rule_faqs / rule_errata / rule_images) ---------------------

_RULE_NUMBER = re.compile(r"^\d{2}(\.\d{2})*$")
_WORD = re.compile(r"\w+")
_STOPWORDS = {"a", "an", "and", "are", "at", "be", "by", "can", "do", "does", "for", "how",
              "i", "if", "in", "is", "it", "its", "my", "of", "on", "or", "the", "to", "what",
              "when", "with", "you", "your"}


def find_rules(
    conn: sqlite3.Connection,
    text: str,
    limit: int = 10,
    kind: str | None = None,
    page: str | None = None,
) -> list[dict[str, Any]]:
    """Rules matching a rule number ("03.03"), else title matches then full-text hits.

    ``kind`` (e.g. "primary_mission", "layout") and ``page`` (e.g. "mission-deck-2026-27")
    narrow the search; with an empty ``text`` they list every matching entry.
    """
    _require(conn, "rules", "id", "number", "title", "kind")
    text = text.strip()
    cols = "rules.id, page, kind, section, rules.number, rules.title"
    where, params = "", []
    if kind:
        where += " AND kind = ?"
        params.append(kind)
    if page:
        where += " AND page = ?"
        params.append(page)
    if not text:
        return _merge_copies(conn, _rows(
            conn, f"SELECT {cols} FROM rules WHERE 1 = 1{where} ORDER BY page, ord", tuple(params)))
    if _RULE_NUMBER.match(text):
        return _merge_copies(conn, _rows(
            conn,
            f"SELECT {cols} FROM rules WHERE (number = ? OR ' ' || aliases || ' ' LIKE ?){where} "
            "GROUP BY page, title ORDER BY page = 'core-rules' DESC, ord",
            (text, f"% {text} %", *params),
        ))

    hits = _rows(
        conn,
        f"SELECT {cols} FROM rules WHERE title LIKE ?{where} "
        "ORDER BY lower(title) = lower(?) DESC, page = 'core-rules' DESC, length(title), ord",
        (f"%{text}%", *params, text),
    )
    words = [w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS]
    if words and len(hits) < limit:
        # OR + bm25: questions rarely share every word with the rule that answers them.
        match = " OR ".join(f'"{w}"' for w in words)
        seen = {h["id"] for h in hits}
        hits += [
            h for h in _rows(
                conn,
                f"SELECT {cols} FROM rules JOIN rules_fts ON rules_fts.rowid = rules.id "
                f"WHERE rules_fts MATCH ?{where} "
                # bm25 is negative (lower = better): core rules weigh 1.5x so general rules
                # questions aren't drowned by the ~1,900 faction entries.
                "ORDER BY bm25(rules_fts, 5.0, 10.0, 1.0) * CASE WHEN page IN "
                "('core-rules', 'rules-appendix') THEN 1.5 ELSE 1.0 END LIMIT ?",
                (match, *params, limit),
            )
            if h["id"] not in seen
        ]
    return _merge_copies(conn, hits)[:limit]


def _merge_copies(conn: sqlite3.Connection, hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one of several identical entries (the Mission Deck and the Event Companion share
    cards and layouts); the others' pages go in ``also_on``."""
    if not hits:
        return hits
    ids = [h["id"] for h in hits]
    texts = {r["id"]: r["text"] for r in _rows(
        conn, f"SELECT id, text FROM rules WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))}
    kept: dict[tuple, dict[str, Any]] = {}
    for h in hits:
        key = (h["kind"], h["title"], texts[h["id"]])
        if key in kept:
            kept[key]["also_on"].append(h["page"])
        else:
            kept[key] = {**h, "also_on": []}
    return list(kept.values())


def rule(conn: sqlite3.Connection, rule_id: int) -> dict[str, Any]:
    """One rule with its FAQ, errata, images and numbered sub-rules."""
    head = _rows(conn, "SELECT * FROM rules WHERE id = ?", (rule_id,))
    if not head:
        raise LookupError(f"No rule with id {rule_id}")
    r = head[0]
    p = (rule_id,)
    return {
        "rule": r,
        "faqs": _rows(conn, "SELECT question, answer FROM rule_faqs WHERE rule_id = ? ORDER BY ord", p),
        "errata": _rows(conn, "SELECT title, text FROM rule_errata WHERE rule_id = ? ORDER BY ord", p),
        "images": _rows(conn, "SELECT * FROM rule_images WHERE rule_id = ? ORDER BY ord", p),
        "children": _rows(
            conn,
            "SELECT number, title, page FROM rules WHERE parent_number = ? "
            "GROUP BY number ORDER BY number",
            (r["number"],),
        ) if r["number"] else [],
    }


def format_rule(sheet: dict[str, Any]) -> str:
    """Human/LLM-readable text version of ``rule()``, with its source link."""
    r = sheet["rule"]
    nums = " / ".join(filter(None, [r["number"], *r["aliases"].split()]))
    kind = "" if r["kind"] == "heading" else f"  [{r['kind'].replace('_', ' ')}]"
    lines = [f"# {nums + '  ' if nums else ''}{r['title']}{kind}"]
    if r["section"] and r["section"] != r["title"]:
        lines.append(f"Section: {r['section']} ({r['page']})")
    lines += [f"Source: {r['url']}", "", r["text"]]
    if sheet["errata"]:
        lines.append("\n## Errata (already applied above)")
        for e in sheet["errata"]:
            lines.append(f"- {e['title']}: {e['text']}")
    if sheet["faqs"]:
        lines.append("\n## FAQ")
        for f in sheet["faqs"]:
            lines.append(f"Q: {f['question']}\nA: {f['answer']}")
    if sheet["images"]:
        lines.append("\n## Illustrations")
        for i in sheet["images"]:
            where = i["local_path"] or i["url"]
            lines.append(f"- {i['caption'] or 'Image'}: {i['description']}  ({where})")
    if sheet["children"]:
        lines.append("\n## Sub-rules")
        for c in sheet["children"]:
            lines.append(f"- {c['number']} {c['title']}")
    return "\n".join(lines)


# --- Normalized layer (build.py): points, detachments, changes -----------------------

def current_prices(conn: sqlite3.Connection, kind: str, item_id: str) -> list[dict[str, Any]]:
    """Open ``points`` rows of one item (ids are only unique within a kind)."""
    if not db.has_table(conn, "points"):
        return []
    return _rows(
        conn,
        "SELECT * FROM points WHERE valid_to IS NULL AND kind = ? AND item_id = ? "
        "ORDER BY context, copies_from, rowid",
        (kind, item_id),
    )


def _copies(row: dict[str, Any]) -> str:
    first, last = row["copies_from"], row["copies_to"]
    if first is None or (first == 1 and last is None):
        return ""
    if last is None:
        return f"copies {first}+"
    return f"copy {first}" if first == last else f"copies {first}-{last}"


def _models(row: dict[str, Any]) -> str:
    lo, hi = row["models_min"], row["models_max"]
    if lo is None:
        return ""
    n = str(lo) if lo == hi else f"{lo}-{hi}"
    return f"{n} model{'' if n == '1' else 's'}"


def format_prices(rows: list[dict[str, Any]]) -> list[str]:
    """Unit prices grouped by context and copy tier, then wargear extras."""
    lines: list[str] = []
    group = None
    for r in rows:
        if r["kind"] == "wargear":
            lines.append(f"- +{r['points']} per {r['option']}")
            continue
        if r["kind"] in ("enhancement", "detachment"):
            lines.append(f"- {r['points']} {'DP' if r['kind'] == 'detachment' else 'pts'}")
            continue
        head = " / ".join(filter(None, [r["context"], _copies(r)]))
        if head != group:
            group = head
            if head:
                lines.append(f"  {head}:")
        comp = f" ({r['composition']})" if r["composition"] else ""
        lines.append(f"- {_models(r)}{comp}: {r['points']}")
    return lines


def find_detachments(conn: sqlite3.Connection, name: str, faction: str | None = None
                     ) -> list[dict[str, Any]]:
    _require(conn, "detachments", "id", "name")
    sql = ("SELECT d.id, d.name, d.faction_id, f.name AS faction FROM detachments d "
           "LEFT JOIN factions f ON f.id = d.faction_id WHERE d.name LIKE ?")
    params: list[Any] = [f"%{name}%"]
    if faction:
        sql += " AND (d.faction_id = ? OR f.name LIKE ?)"
        params += [faction, f"%{faction}%"]
    sql += " ORDER BY lower(d.name) = lower(?) DESC, length(d.name), d.name"
    return _rows(conn, sql, (*params, name))


def detachment(conn: sqlite3.Connection, detachment_id: str) -> dict[str, Any]:
    """A detachment with its rule, enhancements, stratagems and the linked rules entries."""
    head = _rows(conn, "SELECT d.*, f.name AS faction FROM detachments d "
                       "LEFT JOIN factions f ON f.id = d.faction_id WHERE d.id = ?",
                 (detachment_id,))
    if not head:
        raise LookupError(f"No detachment with id {detachment_id}")
    p = (detachment_id,)
    return {
        "detachment": head[0],
        "rules": _rows(conn, "SELECT name, description FROM detachment_rules "
                             "WHERE detachment_id = ?", p),
        "enhancements": _rows(conn, "SELECT * FROM enhancements WHERE detachment_id = ? "
                                    "ORDER BY name", p),
        "stratagems": _rows(conn, "SELECT * FROM stratagems WHERE detachment_id = ? "
                                  "ORDER BY name", p),
        "errata": _rows(
            conn,
            "SELECT r.title AS item, e.title, e.text FROM rules r "
            "JOIN rule_errata e ON e.rule_id = r.id WHERE r.key IN ("
            "  SELECT rule_key FROM detachments WHERE id = ? UNION "
            "  SELECT rule_key FROM enhancements WHERE detachment_id = ? UNION "
            "  SELECT rule_key FROM stratagems WHERE detachment_id = ?) "
            "ORDER BY r.ord, e.ord",
            (detachment_id,) * 3,
        ),
        "url": (_rows(conn, "SELECT url FROM rules WHERE key = ?", (head[0]["rule_key"],))
                or [{"url": ""}])[0]["url"],
    }


def format_detachment(sheet: dict[str, Any]) -> str:
    d = sheet["detachment"]
    lines = [f"# {d['name']}  ({d['faction']})"]
    facts = [f"{d['dp']}DP" if d["dp"] is not None else "",
             f"force dispositions: {d['force_dispositions']}" if d["force_dispositions"] else "",
             f"unique: {d['unique_tag']}" if d["unique_tag"] else ""]
    lines.append("; ".join(filter(None, facts)))
    if sheet["url"]:
        lines.append(f"Source: {sheet['url']}")
    for r in sheet["rules"]:
        lines += [f"\n## Rule: {r['name']}", r["description"]]
    if sheet["enhancements"]:
        lines.append("\n## Enhancements")
        for e in sheet["enhancements"]:
            tags = ", ".join(filter(None, ["upgrade" if e["is_upgrade"] else "",
                                           e["support_leader"]]))
            lines.append(f"- {e['name']} ({e['points']} pts{'; ' + tags if tags else ''}): "
                         f"{e['description']}")
    if sheet["stratagems"]:
        lines.append("\n## Stratagems")
        for s in sheet["stratagems"]:
            lines.append(f"- {s['name']} ({s['cp']}CP, {s['type']}; {s['turn']}, {s['phase']})")
    if sheet["errata"]:
        lines.append("\n## Errata (already applied)")
        for e in sheet["errata"]:
            lines.append(f"- {e['item']}: {e['title']}")
    return "\n".join(lines)


def find_priced_items(conn: sqlite3.Connection, name: str) -> list[dict[str, Any]]:
    """Datasheets, enhancements and detachments with a price whose name contains ``name``."""
    _require(conn, "points", "item_name")
    return _rows(
        conn,
        "SELECT DISTINCT kind, item_id, item_name, faction_id FROM points "
        "WHERE kind IN ('unit', 'enhancement', 'detachment') AND item_name LIKE ? "
        "ORDER BY lower(item_name) = lower(?) DESC, length(item_name), item_name",
        (f"%{name}%", name),
    )


def price_history(conn: sqlite3.Connection, kind: str, item_id: str) -> list[dict[str, Any]]:
    kinds = ("unit", "wargear") if kind == "unit" else (kind,)
    return _rows(
        conn,
        f"SELECT * FROM points WHERE item_id = ? AND kind IN ({','.join('?' * len(kinds))}) "
        "ORDER BY kind DESC, context, copies_from, models_min, option, valid_from",
        (item_id, *kinds),
    )


def format_price_history(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No prices."
    main = next((r for r in rows if r["kind"] != "wargear"), rows[0])
    label = "DP" if main["kind"] == "detachment" else f"{main['kind']} points"
    lines = [f"# {main['item_name']}  ({label})"]
    current = [r for r in rows if r["valid_to"] is None]
    lines += ["", "## Current"] + format_prices(current)
    old = [r for r in rows if r["valid_to"] is not None]
    if old:
        lines.append("\n## Previous values")
        for r in old:
            what = " / ".join(filter(None, [r["context"], _copies(r), _models(r), r["option"]]))
            lines.append(f"- {what or 'cost'}: {r['points']} "
                         f"(from {r['valid_from']} to {r['valid_to']})")
    lines.append(f"\nValues since {min(r['valid_from'] for r in rows)} (first import).")
    return "\n".join(lines)


def changes(conn: sqlite3.Connection, since: str) -> dict[str, list[dict[str, Any]]]:
    """Points and rules versions that started or ended on or after ``since`` (YYYY-MM-DD),
    excluding each table's first import day (everything is 'new' then)."""
    out: dict[str, list[dict[str, Any]]] = {"points": [], "rules": []}
    for table, label in (("points", "item_name"), ("rules_history", "title")):
        if not db.has_table(conn, table):
            continue
        first = conn.execute(f"SELECT MIN(valid_from) FROM {table}").fetchone()[0]
        rows = _rows(
            conn,
            f"SELECT * FROM {table} WHERE (valid_from >= ? AND valid_from > ?) "
            f"OR (valid_to >= ?) ORDER BY key, valid_from",
            (since, first or "", since),
        )
        by_key: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            by_key.setdefault(r["key"], []).append(r)
        for key, versions in by_key.items():
            new = next((v for v in versions if v["valid_to"] is None), None)
            old = next((v for v in versions if v["valid_to"] is not None), None)
            status = "changed" if new and old else ("new" if new else "removed")
            entry = {"status": status, "key": key, "name": (new or old)[label],
                     "old": old, "new": new}
            out["points" if table == "points" else "rules"].append(entry)
    return out


def format_changes(result: dict[str, list[dict[str, Any]]], since: str) -> str:
    lines = [f"# Changes since {since}"]
    points = result["points"]
    lines.append(f"\n## Points ({len(points)})")
    for c in points:
        o, n = c["old"], c["new"]
        row = n or o
        what = " / ".join(filter(None, [row["kind"], row["context"], _copies(row), _models(row),
                                        row["option"]]))
        values = f"{o['points'] if o else '-'} -> {n['points'] if n else '-'}"
        lines.append(f"- {c['status']}: {c['name']} [{what}] {values}")
    rules = result["rules"]
    lines.append(f"\n## Rules text ({len(rules)})")
    for c in rules:
        row = c["new"] or c["old"]
        where = " / ".join(filter(None, [row["page"], row["section"]]))
        lines.append(f"- {c['status']}: {c['name']} ({row['kind']}; {where})")
    return "\n".join(lines)
