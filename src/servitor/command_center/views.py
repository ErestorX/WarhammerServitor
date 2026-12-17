"""Bridge answers as text for the MCP tools, each with where and when it comes from."""

from __future__ import annotations

ENVELOPE = ("as_of", "source", "saved")
SMALL_SAMPLE = 30  # results: under it a figure is flagged, and nothing is called "the best"
WINDOWS = {"launcher": "launcher", "auspex": "Armies Auspex", "optimizer": "Engagement Optimizer",
           "optimizer_results": "Engagement Optimizer results", "holomap": "Field Holomap",
           "score_oracle": "Score Oracle", "cogitator": "Disposition Cogitator",
           "faction_review": "Faction Review"}


def _source(d: dict) -> str:
    when = d.get("as_of", "?").replace("T", " ")[:16]
    return f"(source: Command Center {d.get('source', '')}, {'saved' if d.get('saved') else 'live'}, " \
           f"as of {when})"


def render(value, indent: int = 0) -> list[str]:
    """Any JSON as compact indented text (for the app's looser structures: planner reports,
    score sheets, saved tests), so a change of shape on the app's side never breaks a tool."""
    pad = "  " * indent
    if isinstance(value, dict):
        lines = []
        for k, v in value.items():
            if v in (None, [], {}, "") or k in ENVELOPE:
                continue
            if isinstance(v, (dict, list)) and not _flat(v):
                lines += [f"{pad}{k}:"] + render(v, indent + 1)
            else:
                lines.append(f"{pad}{k}: {_scalar(v)}")
        return lines
    if isinstance(value, list):
        lines = []
        for v in value:
            sub = render(v, indent + 1)
            if sub:
                lines.append(f"{pad}- {sub[0].strip()}")
                lines += sub[1:]
        return lines
    return [f"{pad}{_scalar(value)}"]


def _flat(v) -> bool:
    return isinstance(v, list) and all(not isinstance(x, (dict, list)) for x in v) or \
        isinstance(v, dict) and len(v) <= 8 and all(not isinstance(x, (dict, list)) for x in v.values())


def _scalar(v) -> str:
    if isinstance(v, float):
        return f"{v:.3g}" if abs(v) < 1000 else f"{v:.0f}"
    if isinstance(v, list):
        return ", ".join(_scalar(x) for x in v)
    if isinstance(v, dict):
        return ", ".join(f"{k} {_scalar(x)}" for k, x in v.items())
    return str(v)


def _pct(x: float | None) -> str:
    return "?" if x is None else f"{100 * x:.1f}%"


def _rate(r: dict) -> str:
    """win rate 47.8% ± 1.0 (2439 results, 8724 games), with a small-sample warning."""
    out = f"win rate {_pct(r.get('win_rate'))} ± {100 * (r.get('margin') or 0):.1f}"
    counts = [f"{r['n']} results" if "n" in r else "", f"{r['games']} games" if r.get("games") else ""]
    out += f" ({', '.join(c for c in counts if c)})"
    if r.get("few") or r.get("relevant") is False or r.get("n", SMALL_SAMPLE) < SMALL_SAMPLE:
        out += " [small sample: not conclusive]"
    return out


def format_context(d: dict) -> str:
    lines = [f"# The user is in Command Center's {WINDOWS.get(d.get('window'), d.get('window'))} "
             f"(the last window they used)"]
    if d.get("lists"):
        lines.append(f"Lists: {' vs '.join(d['lists'])}")
    for u in d.get("units", []):
        role = f" ({u['role']})" if u.get("role") else ""
        lines.append(f"- selected{role}: {u['name']} = list {u['list']!r}, unit index {u['index']}")
    skip = {"window", "lists", "units", *ENVELOPE}
    lines += [f"{k}: {v}" for k, v in d.items() if k not in skip and v not in (None, [], {})]
    lines.append(_source(d))
    return "\n".join(lines)


def format_lists(d: dict) -> str:
    lines = ["# Command Center's lists (name -> faction, detachments, points, units)"]
    for x in d["lists"]:
        name = x["name"] if x["title"] == x["name"] else f"{x['name']} ({x['title']})"
        lines.append(f"- {name}: {x['faction']}, {', '.join(x['detachments'])}, {x['points']} pts, "
                     f"{x['units']} units" + (" [demo]" if x.get("demo") else ""))
    return "\n".join(lines + [_source(d)])


def format_list(d: dict) -> str:
    r = d["report"]
    army = d["army"]
    title = army.get("name") if army.get("name") not in (None, "", d["name"]) else army["view"]
    lines = [f"# {d['name']}: {title}, {', '.join(army.get('detachments', []))}, {r['points']} pts"
             + ("" if r["ok"] else " (NOT VALID)")]
    if d.get("source_link"):
        lines.append(f"Source: {d['source_link']}")
    lines.append("Units (index: label, points; the index names the unit in other tools):")
    for i, (label, u) in enumerate(zip(d["labels"], r["units"])):
        notes = f" ({'; '.join(u['notes'])})" if u["notes"] else ""
        lines.append(f"{i}: {label}, {u['points']} pts{notes}")
    lines += [f"Warning: {w}" for w in r["warnings"]]
    return "\n".join(lines + [_source(d)])


# --------------------------------------------------------------------------- Armies Auspex
def _unit(u: dict) -> str:
    """A UWUr UnitSpec dict: "10 Intercessor Squad (Bolt Rifle...) + Captain"."""
    counts = u.get("counts")
    size = f"{sum(counts.values())} " if counts else ""
    gear = sorted({w for ws in (u.get("wargear") or {}).values() for w in ws})
    text = f"{size}{u['datasheet']}" + (f" ({', '.join(gear)})" if gear else "")
    if u.get("enhancement"):
        text += f" with {u['enhancement']}"
    return " + ".join([text] + [_unit(a) for a in u.get("attached") or []])


def _side(role: str, s: dict) -> list[str]:
    side = s["side"]
    lines = [f"{role}: {s['name']} = list {s['list']!r}, unit index {s['index']}: "
             f"{_unit(side['unit'])}"]
    for key, label in (("detachments", "detachments"), ("stratagems", "stratagems used"),
                       ("activated", "optional rules used"), ("selections", "choices")):
        if side.get(key):
            lines.append(f"  {label}: {_scalar(side[key])}")
    if side.get("support"):
        lines.append("  supported by: " + ", ".join(_unit(x["unit"]) for x in side["support"]))
    state = side.get("state") or {}
    if state.get("lost") or state.get("wounds"):
        lines.append(f"  already lost: {_scalar(state.get('lost') or [])}"
                     + (f"; wounds lost: {_scalar(state['wounds'])}" if state.get("wounds") else ""))
    return lines


def format_auspex(d: dict) -> str:
    c, r = d.get("conditions") or {}, d.get("result") or {}
    lines = [f"# Armies Auspex: {d['attacker']['name']} -> {d['defender']['name']}, {d['phase']}"]
    lines += _side("Attacker", d["attacker"]) + _side("Defender", d["defender"])
    situation = [f"distance {c['distance']:g}\"" if c.get("distance") is not None else
                 "in range (no distance)"] + list(c.get("flags") or [])
    lines.append("Situation: " + ", ".join(situation))
    for key in ("activated", "selections", "allocation", "precision_target", "turn"):
        if c.get(key):
            lines.append(f"  {key}: {_scalar(c[key])}")
    if d.get("weapons"):
        lines.append(f"Weapons selected: {', '.join(d['weapons'])}")
    dfn = r.get("defender") or {}
    lines.append(f"Result ({d.get('trials') or 0} simulated attacks): {r.get('kills', 0):.2f} "
                 f"models destroyed, {r.get('damage', 0):.2f} damage ({_pct(r.get('wounds_fraction'))}"
                 f" of {dfn.get('wounds', '?')} wounds), {r.get('points_removed', 0):.1f} of "
                 f"{dfn.get('points', '?')} pts removed, wiped out {_pct(r.get('p_wipe'))}")
    if r.get("kills_dist"):
        lines.append("Models destroyed (chance): " + ", ".join(
            f"{k}: {100 * p:.0f}%" for k, p in enumerate(r["kills_dist"]) if p >= 0.005))
    lines.append("Attacks (after rules):")
    for p in r.get("pools", []):
        extras = [f"re-roll hit {p['hit_reroll']}" if p.get("hit_reroll") else "",
                  f"re-roll wound {p['wound_reroll']}" if p.get("wound_reroll") else "",
                  "Lethal Hits" if p.get("lethal") else "",
                  "Devastating Wounds" if p.get("devastating") else "",
                  f"Sustained Hits {p['sustained']}" if p.get("sustained") else ""]
        exp = p.get("expected")
        total = exp.get("total") if isinstance(exp, dict) else exp
        lines.append(f"- {p.get('count', '')}x {p['weapon']}: A{p.get('attacks')} {p.get('skill')}+ "
                     f"S{p.get('S')} AP{p.get('AP')} D{p.get('D')} vs T{p.get('T')} "
                     f"{_scalar(p.get('save'))}" + "".join(f"; {e}" for e in extras if e)
                     + (f"; rules applied: {', '.join(p['applied'])}" if p.get("applied") else "")
                     + (f" -> {total:.2f} damage" if isinstance(total, (int, float)) else ""))
    lines += [f"Note: {n}" for n in dfn.get("notes") or []]
    return "\n".join(lines + [_source(d)])


# --------------------------------------------------------------------------- Engagement Optimizer
def _rows(d: dict) -> list[dict]:
    """The answer's list of rows, whatever its key."""
    return next((v for v in d.values() if isinstance(v, list) and v and isinstance(v[0], dict)), [])


def format_results(d: dict) -> str:
    cells = _rows(d)
    lines = [f"# Engagement Optimizer results: {d.get('a')} vs {d.get('b')} "
             f"({len(cells)} of {d.get('total', len(cells))} cells)",
             "attacker -> defender (phase; attacker's test / defender's test): pts removed "
             "(per 100 pts of attacker), models destroyed, share of wounds, wipe chance"]
    for c in cells:
        tests = " / ".join((c.get(t) or {}).get("label") or "default"
                           for t in ("test", "defender_test"))
        lines.append(f"- [{c.get('direction')}] {c['attacker']} -> {c['defender']} ({c['phase']}; "
                     f"{tests}): {c.get('points_removed', 0):.1f} pts "
                     f"({c.get('points_per_100', 0):.1f}/100), {c.get('kills', 0):.2f} models, "
                     f"{_pct(c.get('wounds_fraction'))} wounds, wipe {_pct(c.get('p_wipe'))}")
    return "\n".join(lines + [_source(d)])


def format_plan(d: dict) -> str:
    lines = [f"# Army plan: {d.get('a')} attacking {d.get('b')}"]
    saved = d.get("saved_plan")
    if saved is None:  # live: the planner's report as it is
        return "\n".join(lines + render({k: v for k, v in d.items() if k not in ("a", "b")})
                         + [_source(d)])
    if d.get("note"):
        lines.append(d["note"])
    lines.append("Each attacker: 1st target, then 2nd target (share of its wounds, pts per 100 "
                 "pts of attacker)")
    for e in saved.get("entries", []):
        targets = [f"{t['name']} ({_pct(t.get('frac_wounds'))}, {t.get('pts_per_100', 0):g}/100)"
                   for t in (e.get("primary"), e.get("secondary")) if t]
        lines.append(f"- {e['attacker']}: {' then '.join(targets) or 'no target'}")
    rest = {k: v for k, v in saved.items() if k not in ("entries", "attacker_list", "defender_list")}
    return "\n".join(lines + render(rest) + [_source(d)])


# --------------------------------------------------------------------------- Field Holomap
def format_game(d: dict) -> str:
    p = d.get("pairing") or {}
    lines = [f"# Field Holomap: {d.get('a')} vs {d.get('b')} "
             f"({p.get('a_disposition')} vs {p.get('b_disposition')})",
             "Positions in inches from the board's (0, 0) corner; units: [role] name (list, index)"]
    for shown, b in zip(d.get("shown") or [True] * 3, d.get("boards", [])):
        lines.append(f"\n## Board {b['layout_id']} (layout {b.get('variant')}; attacker edge "
                     f"{b.get('attacker_edge')}, defender edge {b.get('defender_edge')})"
                     + ("" if shown else " [not on screen]"))
        lines.append("Objectives: " + "; ".join(
            f"{o['id']} {o.get('kind')}{' (' + o['owner'] + ')' if o.get('owner') else ''} "
            f"at ({o['x']:g}, {o['y']:g})" for o in b.get("objectives", [])))
        for u in b.get("units", []):
            where = "in reserve" if u.get("reserve") else f"at ({u['x']:.1f}, {u['y']:.1f})"
            state = "destroyed" if u.get("destroyed") else (
                f"{u['models_left']}/{u['strength']} models" if u.get("strength") else
                f"{u['lost']} models lost" if u.get("lost") else "")
            lines.append(f"- [{u.get('role')}] {u['name']} ({u['list']}, {u['index']}) {where}"
                         + (f", {state}" if state else ""))
    if d.get("splits"):
        lines.append("Split units: " + _scalar(d["splits"]))
    return "\n".join(lines + [_source(d)])


def format_relations(d: dict, unit: str) -> str:
    lines = [f"# {unit} on board {d.get('board')}: every other unit",
             "distance edge to edge; visible = some line of sight; cover = in a terrain "
             "footprint; engaged = within 2\""]
    for r in _rows(d):
        to = r["to"]
        flags = [f for f in ("visible", "cover", "engaged") if r.get(f)]
        reach = ", ".join(f"{k} {'yes' if v else 'no'}" for k, v in (r.get("in_range") or {}).items())
        lines.append(f"- [{to.get('role')}] {to['name']} ({to['list']}, {to['index']}): "
                     f"{r['distance']:.1f}\"" + (f", {', '.join(flags)}" if "visible" in flags
                                                 else f", not visible{''.join(', ' + f for f in flags)}")
                     + (f"; in range: {reach}" if reach else ""))
    return "\n".join(lines + [_source(d)])


# --------------------------------------------------------------------------- actions
def format_action(what: str, a: dict) -> str:
    """`what` is the Servitor's wording, replaced by the app's own description when it gives one."""
    status, msg = a.get("status"), a.get("message") or ""
    what = a.get("description") or what
    text = {
        "done": f"Done in Command Center: {what}.",
        "accepted": f"The user accepted in Command Center: {what}.",
        "declined": f"The user declined in Command Center: {what}. Don't ask again unless they do.",
        "failed": f"Command Center couldn't do it: {what}.",
        "expired": f"Not answered in time in Command Center, so not done: {what}.",
    }.get(status, f"Waiting for the user to accept in Command Center: {what}. Check later with "
                  f"action_status(\"{a.get('id')}\").")
    return text + (f" ({msg})" if msg else "")


# --------------------------------------------------------------------------- meta
def _meta_header(d: dict, title: str) -> list[str]:
    return [f"# {title}" + (f" since {d['since']}" if d.get("since") else " (all results)")]


def _meta_footer(d: dict) -> list[str]:
    return ([f"Meta database: {d['status']}"] if d.get("status") else []) + [_source(d)]


def format_meta_factions(d: dict) -> str:
    lines = _meta_header(d, "Factions in the meta") + [
        "faction [view]: share of results, lists known, win rate ± margin"]
    for f in d["factions"]:
        lines.append(f"- {f['name']} [{f['view']}]: {_pct(f.get('share'))}, {f.get('lists')} lists, "
                     + _rate(f))
    return "\n".join(lines + _meta_footer(d))


def format_meta_faction(d: dict, standings: dict[str, dict], top: int) -> str:
    lines = _meta_header(d, f"{d.get('name', d['view'])} in the meta")
    lines.append("Overall: " + _rate(d["sample"]))
    for kind, s in standings.items():
        lines.append(f"\n## {kind.title()} (popularity = share of the faction's lists)")
        for r in s["rows"][:top]:
            copies = f", {r['copies']:.1f} per list" if kind == "units" and r.get("copies") else ""
            lines.append(f"- {r['name']}: {_pct(r.get('popularity'))}{copies}, " + _rate(r))
    return "\n".join(lines + _meta_footer(d))


def format_archetypes(d: dict, top: int) -> str:
    lines = _meta_header(d, f"Archetypes of {d['view']}") + [
        "core = in most lists of the archetype (with copies), flex = often added"]
    for a in d["archetypes"][:top]:
        lines.append(f"\n## {a['detachment']}, {a.get('disposition')} ({a['n']} lists, "
                     f"~{a.get('points')} pts): " + _rate(a))
        lines.append("core: " + ", ".join(f"{k} x{v}" for k, v in (a.get("core") or {}).items()))
        if a.get("flex"):
            lines.append("flex: " + ", ".join(f"{k} x{v}" for k, v in a["flex"].items()))
    return "\n".join(lines + _meta_footer(d))


def format_trends(d: dict) -> str:
    lines = _meta_header(d, f"Trends of {d['view']}") + [
        "month: lists, win rate; detachments' share of the month's lists"]
    for m in d["months"]:
        dets = ", ".join(f"{k} {_pct(v)}" for k, v in (m.get("detachments") or {}).items() if v)
        lines.append(f"- {m['month']}: {m.get('lists')} lists, " + _rate(m)
                     + (f"; {dets}" if dets else ""))
    return "\n".join(lines + _meta_footer(d))


def format_meta_lists(d: dict) -> str:
    lists = d["lists"]
    lines = _meta_header(d, f"Tournament lists of {d['view']} "
                            f"({len(lists)} of {d.get('total', len(lists))})")
    for x in lists:
        units = ", ".join(f"{k}{' x' + str(v) if v > 1 else ''}"
                          for k, v in (x.get("units") or {}).items())
        lines.append(f"\n- {x['date']} {x['event']}: {x.get('record')} with "
                     f"{x.get('title') or 'a list'} ({', '.join(x.get('detachments') or [])}; "
                     f"{x.get('disposition')}; {x.get('points')} pts)")
        lines.append(f"  units: {units or 'not given'}")
        lines.append(f"  source: {x.get('source')} {x.get('url') or ''}".rstrip())
    return "\n".join(lines + _meta_footer(d))
