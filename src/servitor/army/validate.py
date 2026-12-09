"""Check a roster against the Muster Armies rules (core rules 25) and attached units (19, 24.22).

Works on the normalized tables (``servitor build``). Every finding cites the rule it comes
from. Checked:
  * army faction keyword; units must carry it (25.04 Select Units);
  * battle size limits (25.03): points, detachment points (DP), enhancements, units with the
    same datasheet name (x2 for BATTLELINE / DEDICATED TRANSPORT, 1 for EPIC HERO);
  * detachments: army faction's, not twice, one per unique tag, DP (a 3DP detachment alone
    is allowed in Incursion), force disposition available from them;
  * points: price by model count and by copy of the datasheet (1st-2nd, 3rd+...), wargear
    extras, enhancements; optionally as of a past date (points history);
  * warlord: one CHARACTER unit with the army faction keyword; "must be your Warlord" units,
    "cannot be your Warlord" ones (which take precedence);
  * leaders/support: allowed bodyguard (datasheet, or an enhancement granting LEADER), one
    leader + one support per bodyguard unless the datasheet says otherwise, support units
    must be attached;
  * enhancements: from the selected detachments, eligible datasheet, CHARACTER and not EPIC
    HERO unless Upgrade, no duplicates (Upgrades: up to 3, extra copies don't count towards
    the limit), at most one per unit including attached units.
Not checked yet: units brought in by an army rule (allies such as Assigned Agents: a
warning when the unit shares IMPERIUM or CHAOS with the army, an error otherwise), and
detachment rules that require or forbid units (shown as notes).
"""

from __future__ import annotations

import difflib
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from ..build import norm
from .roster import Roster, RosterUnit

BATTLE_SIZES = {  # core rules 25.03
    "incursion": {"name": "Incursion", "points": 1000, "dp": 2, "enhancements": 2, "units": 2},
    "strike force": {"name": "Strike Force", "points": 2000, "dp": 3, "enhancements": 4,
                     "units": 3},
}
AOI_FACTION = "AoI"  # Agents of the Imperium: priced differently as an Assigned Agent


@dataclass
class Finding:
    severity: str  # error | warning | note
    rule: str  # e.g. '25.03'
    message: str
    unit: str = ""  # roster unit id


@dataclass
class UnitLine:
    unit: RosterUnit
    datasheet: dict[str, Any] | None = None
    copy: int = 0  # nth unit with this datasheet
    points: int = 0
    price: str = ""  # e.g. '10 models, copies 3+'
    extras: list[str] = field(default_factory=list)
    enhancement: dict[str, Any] | None = None


@dataclass
class Result:
    roster: Roster
    army_keyword: str = ""
    size: dict[str, Any] = field(default_factory=dict)
    lines: list[UnitLine] = field(default_factory=list)
    detachments: list[dict[str, Any]] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    as_of: str | None = None

    @property
    def points(self) -> int:
        return sum(line.points for line in self.lines)

    @property
    def dp(self) -> int:
        return sum(d["dp"] or 0 for d in self.detachments)

    @property
    def ok(self) -> bool:
        return not any(f.severity == "error" for f in self.findings)

    def add(self, severity: str, rule: str, message: str, unit: str = "") -> None:
        self.findings.append(Finding(severity, rule, message, unit))


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, params)]


class Validator:
    def __init__(self, conn: sqlite3.Connection, as_of: str | None = None):
        self.conn = conn
        self.as_of = as_of

    # --- data access ---

    def prices(self, kind: str, item_id: str) -> list[dict[str, Any]]:
        if self.as_of:
            return _rows(self.conn,
                         "SELECT * FROM points WHERE kind = ? AND item_id = ? AND valid_from <= ? "
                         "AND (valid_to IS NULL OR valid_to > ?) ORDER BY rowid",
                         (kind, item_id, self.as_of, self.as_of))
        return _rows(self.conn, "SELECT * FROM points WHERE kind = ? AND item_id = ? "
                                "AND valid_to IS NULL ORDER BY rowid", (kind, item_id))

    def keywords(self, datasheet_id: str) -> set[str]:
        return {norm(r[0]) for r in self.conn.execute(
            "SELECT keyword FROM datasheet_keywords WHERE datasheet_id = ?", (datasheet_id,))}

    def has_core_ability(self, datasheet_id: str, name: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM datasheet_abilities WHERE datasheet_id = ? AND type = 'Core' "
            "AND lower(name) = ?", (datasheet_id, name.lower())).fetchone() is not None

    def find_datasheet(self, name: str, army_keyword: str) -> list[dict[str, Any]]:
        rows = _rows(self.conn, "SELECT * FROM datasheets WHERE lower(name) = lower(?)", (name,))
        if len(rows) > 1:  # same name in several factions: prefer the army's
            mine = [r for r in rows if army_keyword in self.keywords(r["id"])]
            rows = mine or rows
        return rows

    def suggest(self, table: str, name: str) -> str:
        names = {norm(r[0]): r[0] for r in self.conn.execute(f"SELECT DISTINCT name FROM {table}")}
        close = difflib.get_close_matches(norm(name), names, n=5, cutoff=0.75)
        close += [n for n in names if norm(name) in n and n not in close][:5 - len(close)]
        return f" Did you mean: {', '.join(names[n] for n in close)}?" if close else ""

    # --- validation ---

    def validate(self, roster: Roster) -> Result:
        res = Result(roster=roster, as_of=self.as_of)
        self.check_faction_and_size(res)
        if not res.army_keyword or not res.size:
            return res
        self.check_detachments(res)
        self.check_units(res)
        self.check_attachments(res)
        self.check_enhancements(res)
        self.check_warlord(res)
        self.compare_stated(res)
        self.check_totals(res)
        return res

    def check_faction_and_size(self, res: Result) -> None:
        r = res.roster
        size = BATTLE_SIZES.get(norm(r.battle_size))
        if size is None:
            res.add("error", "25.03", f"Unknown battle size '{r.battle_size}' "
                                      f"(Incursion or Strike Force).")
        else:
            res.size = size
        wanted = norm(r.faction)
        kws = {norm(k): k for (k,) in self.conn.execute(
            "SELECT DISTINCT keyword FROM datasheet_keywords WHERE is_faction = 1")}
        if wanted in kws:
            res.army_keyword = wanted
        else:  # a Wahapedia faction name: use its most common faction keyword
            row = self.conn.execute(
                "SELECT k.keyword, COUNT(*) n FROM factions f JOIN datasheets d "
                "ON d.faction_id = f.id JOIN datasheet_keywords k ON k.datasheet_id = d.id "
                "AND k.is_faction = 1 WHERE lower(f.name) = lower(?) OR lower(f.id) = lower(?) "
                "GROUP BY k.keyword ORDER BY n DESC LIMIT 1", (r.faction, r.faction)).fetchone()
            if row:
                res.army_keyword = norm(row[0])
                res.add("note", "25.02", f"Army faction '{r.faction}' read as the faction "
                                         f"keyword {row[0].upper()}.")
            else:
                res.add("error", "25.02", f"'{r.faction}' is not a faction keyword or faction."
                        + self.suggest("factions", r.faction))
        self.army_factions = {row[0] for row in self.conn.execute(
            "SELECT DISTINCT d.faction_id FROM datasheets d JOIN datasheet_keywords k "
            "ON k.datasheet_id = d.id WHERE k.is_faction = 1 AND lower(k.keyword) = ?",
            (res.army_keyword,))}

    def check_detachments(self, res: Result) -> None:
        r, size = res.roster, res.size
        if not r.detachments:
            res.add("error", "25.04", "No detachment selected (Select Detachments).")
        seen: dict[str, str] = {}
        for name in r.detachments:
            rows = _rows(self.conn, "SELECT * FROM detachments WHERE lower(name) = lower(?)",
                         (name,))
            mine = [d for d in rows if d["faction_id"] in self.army_factions]
            if not rows:
                res.add("error", "25.04", f"Unknown detachment '{name}'."
                        + self.suggest("detachments", name))
                continue
            if not mine:
                res.add("error", "25.04", f"Detachment '{name}' is not available to your army "
                                          f"faction.")
                continue
            d = mine[0]
            if d["id"] in seen:
                res.add("error", "25.04", f"Detachment '{d['name']}' selected more than once.")
                continue
            if self.as_of:
                dp = self.prices("detachment", d["id"])
                d = {**d, "dp": dp[0]["points"] if dp else d["dp"]}
            seen[d["id"]] = d["name"]
            res.detachments.append(d)
            for rule in _rows(self.conn, "SELECT name, description FROM detachment_rules "
                                         "WHERE detachment_id = ?", (d["id"],)):
                m = re.search(r"[^.\n]*\b(must include|cannot include|can only include)\b[^.\n]*",
                              rule["description"], re.I)
                if m:
                    res.add("note", "25.04", f"{d['name']} ({rule['name']}) restricts your "
                                             f"units, check by hand: \"{m.group(0).strip()}\"")
        tags: dict[str, list[str]] = {}
        for d in res.detachments:
            if d["unique_tag"]:
                tags.setdefault(norm(d["unique_tag"]), []).append(d["name"])
        for tag, names in tags.items():
            if len(names) > 1:
                res.add("error", "25.04", f"Only one {tag.upper()} detachment allowed: "
                                          f"{', '.join(names)}.")
        dp = res.dp
        alone_3dp = (size["name"] == "Incursion" and len(res.detachments) == 1 and dp == 3)
        if dp > size["dp"] and not alone_3dp:
            res.add("error", "25.03", f"Detachments cost {dp}DP; {size['name']} allows "
                                      f"{size['dp']}DP.")
        if r.force_disposition:
            available = {norm(fd) for d in res.detachments
                         for fd in d["force_dispositions"].split(",") if fd.strip()}
            if norm(r.force_disposition) not in available:
                res.add("error", "Event Companion: Muster Armies",
                        f"Force disposition '{r.force_disposition}' is not available from the "
                        f"selected detachments ({', '.join(sorted(available)) or 'none'}).")

    def check_units(self, res: Result) -> None:
        copies: dict[str, int] = {}
        for unit in res.roster.units:
            line = UnitLine(unit)
            res.lines.append(line)
            rows = self.find_datasheet(unit.name, res.army_keyword)
            if not rows:
                res.add("error", "25.04", f"Unknown unit '{unit.name}'."
                        + self.suggest("datasheets", unit.name), unit.id)
                continue
            ds = line.datasheet = rows[0]
            kws = self.keywords(ds["id"])
            if res.army_keyword not in kws:
                # Allies (Assigned Agents, Freeblades, Daemonic Pact...) share IMPERIUM or
                # CHAOS with the army; anything else cannot be brought in.
                shared = kws & self.alliances(res) & {"imperium", "chaos"}
                if shared:
                    res.add("warning", "25.04",
                            f"{ds['name']} does not have your army faction keyword "
                            f"({res.army_keyword.upper()}). Only allowed through an army rule"
                            + (" (Assigned Agents)" if ds["faction_id"] == AOI_FACTION else "")
                            + "; allied units are not validated yet.", unit.id)
                else:
                    res.add("error", "25.04",
                            f"{ds['name']} cannot be included: it does not have your army "
                            f"faction keyword ({res.army_keyword.upper()}).", unit.id)
            copies[ds["id"]] = copies.get(ds["id"], 0) + 1
            line.copy = copies[ds["id"]]
            self.price_unit(res, line, kws)

        # Unit limit per datasheet name (25.03)
        by_name: dict[str, list[UnitLine]] = {}
        for line in res.lines:
            if line.datasheet:
                by_name.setdefault(line.datasheet["name"], []).append(line)
        for name, lines in by_name.items():
            kws = self.keywords(lines[0].datasheet["id"])
            limit = res.size["units"]
            if "epic hero" in kws:
                limit = 1
            elif kws & {"battleline", "dedicated transport"}:
                limit *= 2
            if len(lines) > limit:
                res.add("error", "25.03", f"{len(lines)} x {name}: the limit is {limit} in "
                                          f"{res.size['name']}.", lines[-1].unit.id)

    def alliances(self, res: Result) -> set[str]:
        """IMPERIUM / CHAOS, as carried by the army faction's datasheets."""
        return {norm(r[0]) for r in self.conn.execute(
            "SELECT DISTINCT k2.keyword FROM datasheet_keywords k JOIN datasheet_keywords k2 "
            "ON k2.datasheet_id = k.datasheet_id WHERE k.is_faction = 1 AND lower(k.keyword) = ? "
            "AND lower(k2.keyword) IN ('imperium', 'chaos')", (res.army_keyword,))}

    def ability_text(self, datasheet_id: str, pattern: str) -> bool:
        return any(re.search(pattern, (r[0] or "").lower()) for r in self.conn.execute(
            "SELECT description FROM datasheet_abilities WHERE datasheet_id = ?",
            (datasheet_id,)))

    def price_unit(self, res: Result, line: UnitLine, kws: set[str]) -> None:
        unit, ds = line.unit, line.datasheet
        rows = self.prices("unit", ds["id"])
        if not rows:
            res.add("error", "points", f"No points value for {ds['name']}.", unit.id)
            return
        contexts = sorted({r["context"] for r in rows})
        if len(contexts) > 1:
            want = ("agents of the imperium detachment"
                    if res.army_keyword in {"agents of the imperium"} else "assigned agent")
            context = next((c for c in contexts if norm(c) == want), contexts[0])
            rows = [r for r in rows if r["context"] == context]
        rows = [r for r in rows if r["copies_from"] <= line.copy
                and (r["copies_to"] is None or line.copy <= r["copies_to"])]
        sizes = sorted({(r["models_min"], r["models_max"]) for r in rows})
        models = unit.models  # not written back: validation leaves the roster as given
        if models is None:
            if len(sizes) == 1:
                models = sizes[0][1]
            else:
                res.add("error", "points", f"{ds['name']}: give 'models' "
                        f"({', '.join(_size(s) for s in sizes)}).", unit.id)
                return
        match = [r for r in rows if r["models_min"] <= models <= r["models_max"]]
        if not match:
            res.add("error", "points", f"{ds['name']} cannot have {models} models "
                    f"({', '.join(_size(s) for s in sizes)}).", unit.id)
            return
        if len(match) > 1:
            pick = [r for r in match
                    if _composition(r["composition"]) == _composition(unit.composition)]
            if len(pick) != 1:
                res.add("error", "points", f"{ds['name']}: {models} models can be "
                        + " or ".join(f"'{r['composition']}' ({r['points']})" for r in match)
                        + "; set 'composition'.", unit.id)
                return
            match = pick
        price = match[0]
        line.points = price["points"]
        tier = ""
        if price["copies_from"] > 1 or price["copies_to"] is not None:
            last = price["copies_to"]
            tier = (f", copy {line.copy} (price for copies {price['copies_from']}"
                    + (f"-{last})" if last else "+)"))
        line.price = f"{models} model{'' if models == 1 else 's'}{tier}" + (
            f", {price['context']}" if price["context"] else "")
        extras = {norm(r["option"]): r for r in self.prices("wargear", ds["id"])}
        for option, count in unit.wargear.items():
            extra = extras.get(norm(option))
            if extra is None and res.roster.source != "toml":
                continue  # imported lists name every item; only priced ones matter
            if extra is None:
                known = ", ".join(r["option"] for r in extras.values()) or "none"
                res.add("error", "points", f"{ds['name']}: no priced wargear '{option}' "
                                           f"(priced options: {known}).", unit.id)
                continue
            line.points += extra["points"] * count
            line.extras.append(f"{count} x {extra['option']} (+{extra['points'] * count})")

    def compare_stated(self, res: Result) -> None:
        """Imported lists state each unit's points: flag differences with the data."""
        for line in res.lines:
            stated = line.unit.stated_points
            if stated is None or line.datasheet is None or stated == line.points:
                continue
            res.add("note", "points", f"{line.datasheet['name']}: the list says {stated} "
                                      f"points, the data gives {line.points} (another points "
                                      f"update, or an option the list doesn't show?).",
                    line.unit.id)

    def check_attachments(self, res: Result) -> None:
        by_id = {line.unit.id: line for line in res.lines}
        attached: dict[str, list[UnitLine]] = {}
        for line in res.lines:
            unit, ds = line.unit, line.datasheet
            if ds is None:
                continue
            is_leader = self.has_core_ability(ds["id"], "Leader")
            is_support = bool(ds["is_support"])
            if not unit.attach_to:
                if is_support:
                    known = res.roster.attachments_known
                    res.add("error" if known else "note", "25.04",
                            f"{ds['name']} is a support unit and must be attached to a "
                            f"bodyguard unit" + ("." if known else
                                                 " (the list doesn't say which one)."), unit.id)
                continue
            target = by_id.get(unit.attach_to)
            if target is None:
                res.add("error", "roster", f"{ds['name']}: attach_to '{unit.attach_to}' is not "
                                           f"a unit id in this roster.", unit.id)
                continue
            if target.datasheet is None:
                continue
            if not (is_leader or is_support):
                res.add("error", "19.01", f"{ds['name']} has neither the Leader nor the "
                                          f"Support ability.", unit.id)
                continue
            allowed = self.conn.execute(
                "SELECT 1 FROM leader_attachments WHERE leader_id = ? AND bodyguard_id = ?",
                (ds["id"], target.datasheet["id"])).fetchone() is not None
            if not allowed and unit.enhancement:  # e.g. 'LEADER: BULLGRYN SQUAD'
                grant = self.conn.execute(
                    "SELECT support_leader FROM enhancements WHERE lower(name) = lower(?)",
                    (unit.enhancement,)).fetchone()
                allowed = bool(grant and norm(target.datasheet["name"]) in norm(grant[0]))
            if not allowed:
                res.add("error", "19.01", f"{ds['name']} cannot lead "
                                          f"{target.datasheet['name']}.", unit.id)
            if target.unit.attach_to:
                res.add("error", "19.01", f"{target.datasheet['name']} is itself attached to "
                                          f"another unit and cannot be a bodyguard.", unit.id)
            attached.setdefault(target.unit.id, []).append(line)
        self.attached = attached
        for bodyguard_id, lines in attached.items():
            bodyguard = by_id[bodyguard_id].datasheet["name"]
            for role, flag in (("leader", False), ("support", True)):
                group = [ln for ln in lines if bool(ln.datasheet["is_support"]) == flag]
                if len(group) > 1:
                    exempt = any("even if" in (ln.datasheet["leader_text"] or "").lower()
                                 for ln in group)
                    res.add("note" if exempt else "error", "24.22",
                            f"{len(group)} {role} units attached to {bodyguard}"
                            + (": allowed by a datasheet exception, check its wording."
                               if exempt else " (only one allowed)."), bodyguard_id)

    def check_enhancements(self, res: Result) -> None:
        det_ids = {d["id"] for d in res.detachments}
        counted, seen = 0, {}
        group_of = {ln.unit.id: ln.unit.attach_to or ln.unit.id for ln in res.lines}
        per_group: dict[str, list[str]] = {}
        for line in res.lines:
            unit, ds = line.unit, line.datasheet
            if not unit.enhancement or ds is None:
                continue
            rows = _rows(self.conn, "SELECT * FROM enhancements WHERE lower(name) = lower(?)",
                         (unit.enhancement,))
            mine = [e for e in rows if e["detachment_id"] in det_ids]
            if not rows:
                res.add("error", "25.04", f"Unknown enhancement '{unit.enhancement}'."
                        + self.suggest("enhancements", unit.enhancement), unit.id)
                continue
            if not mine:
                res.add("error", "25.04", f"Enhancement '{rows[0]['name']}' is not from a "
                                          f"selected detachment.", unit.id)
                continue
            e = line.enhancement = mine[0]
            kws = self.keywords(ds["id"])
            if "epic hero" in kws:
                res.add("error", "25.04", f"{ds['name']} is an EPIC HERO and cannot be given "
                                          f"an enhancement.", unit.id)
            elif "character" not in kws and not e["is_upgrade"]:
                res.add("error", "25.04", f"Only CHARACTER units can be given {e['name']} "
                                          f"(not an Upgrade).", unit.id)
            eligible = {r[0] for r in self.conn.execute(
                "SELECT datasheet_id FROM enhancement_datasheets WHERE enhancement_id = ?",
                (e["id"],))}
            if eligible and ds["id"] not in eligible:
                res.add("error", "25.04", f"{ds['name']} cannot take {e['name']} "
                                          f"({e['description'].splitlines()[0][:80]}).", unit.id)
            cost = self.prices("enhancement", e["id"])
            if cost:
                line.points += cost[0]["points"]
            else:
                res.add("error", "points", f"No points value for {e['name']}.", unit.id)
            seen[e["id"]] = seen.get(e["id"], 0) + 1
            limit = 3 if e["is_upgrade"] else 1
            if seen[e["id"]] > limit:
                res.add("error", "25.04", f"{e['name']} included {seen[e['id']]} times "
                                          f"(max {limit}).", unit.id)
            if seen[e["id"]] == 1:
                counted += 1  # further copies of an Upgrade don't count
            per_group.setdefault(group_of[unit.id], []).append(unit.id)
        for group, units in per_group.items():
            if len(units) > 1:
                res.add("error", "25.04", f"Attached unit with {len(units)} enhancements "
                                          f"(units {', '.join(units)}); max one per unit.", group)
        if counted > res.size["enhancements"]:
            res.add("error", "25.03", f"{counted} enhancements; {res.size['name']} allows "
                                      f"{res.size['enhancements']}.")

    def check_warlord(self, res: Result) -> None:
        warlords = [ln for ln in res.lines if ln.unit.warlord]
        if len(warlords) != 1:
            res.add("error", "25.04", f"Select exactly one Warlord ({len(warlords)} marked).")
        for ln in warlords:
            if ln.datasheet is None:
                continue
            kws = self.keywords(ln.datasheet["id"])
            if "character" not in kws:
                res.add("error", "25.04", f"Warlord {ln.datasheet['name']} is not a CHARACTER.",
                        ln.unit.id)
            if res.army_keyword not in kws:
                res.add("error", "25.04", f"Warlord {ln.datasheet['name']} must have the army "
                                          f"faction keyword.", ln.unit.id)
            if self.ability_text(ln.datasheet["id"], r"cannot be (selected to be )?your warlord"):
                res.add("error", "25.04", f"{ln.datasheet['name']} cannot be your Warlord.",
                        ln.unit.id)
        must = [ln for ln in res.lines if ln.datasheet
                and self.ability_text(ln.datasheet["id"], r"must be your warlord")]
        if must and not any(ln.unit.warlord for ln in must):
            res.add("error", "25.04", f"{must[0].datasheet['name']} must be your Warlord.",
                    must[0].unit.id)

    def check_totals(self, res: Result) -> None:
        if res.points > res.size["points"]:
            res.add("error", "25.03", f"{res.points} points; {res.size['name']} allows "
                                      f"{res.size['points']}.")


def _composition(text: str) -> dict[str, int]:
    """'3 Wolf Guard Headtaker; 0 Hunting Wolf' -> {'wolf guard headtaker': 3} (no zeros,
    order and plural 's' ignored), to compare a price's composition with a list's models."""
    out: dict[str, int] = {}
    for part in re.split(r"[;,]", text or ""):
        m = re.match(r"\s*(\d+)\s*x?\s+(.+?)\s*$", part)
        if m and int(m.group(1)):
            name = norm(m.group(2)).rstrip("s")
            out[name] = out.get(name, 0) + int(m.group(1))
    return out


def _size(s: tuple[int, int]) -> str:
    return str(s[0]) if s[0] == s[1] else f"{s[0]}-{s[1]}"


def validate(conn: sqlite3.Connection, roster: Roster, as_of: str | None = None) -> Result:
    return Validator(conn, as_of).validate(roster)


def format_result(res: Result) -> str:
    r = res.roster
    size = res.size or {}
    head = f"# {r.name or 'Army list'}: {r.faction}, {size.get('name', r.battle_size)}"
    if r.source != "toml":
        head += f"  [imported: {r.source}]"
    lines = [head + (f" (points as of {res.as_of})" if res.as_of else "")]
    if res.detachments:
        lines.append("Detachments: " + ", ".join(f"{d['name']} ({d['dp']}DP)"
                                                 for d in res.detachments)
                     + (f"; force disposition: {r.force_disposition}"
                        if r.force_disposition else ""))
    lines.append("")
    for ln in res.lines:
        name = ln.datasheet["name"] if ln.datasheet else ln.unit.name
        tags = [t for t in (
            "WARLORD" if ln.unit.warlord else "",
            f"{ln.enhancement['name']}" if ln.enhancement else "",
            f"attached to {ln.unit.attach_to}" if ln.unit.attach_to else "",
            *ln.extras) if t]
        detail = f" [{ln.price}]" if ln.price else ""
        lines.append(f"{ln.points:>5}  {name}{detail}" + (f"  ({'; '.join(tags)})" if tags else ""))
    if size:
        enh = sum(1 for ln in res.lines if ln.enhancement)
        lines += ["", f"Total: {res.points}/{size['points']} pts, {res.dp}/{size['dp']}DP, "
                      f"{enh} enhancement(s) (limit {size['enhancements']})"]
    order = {"error": 0, "warning": 1, "note": 2}
    if res.findings:
        lines.append("")
        for f in sorted(res.findings, key=lambda f: order[f.severity]):
            where = f" [{f.unit}]" if f.unit else ""
            lines.append(f"{f.severity.upper():7} ({f.rule}){where} {f.message}")
    lines.append("\nVALID" if res.ok else "\nNOT VALID")
    return "\n".join(lines)
