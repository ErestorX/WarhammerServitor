"""Bridge answers as text for the MCP tools, each with where and when it comes from."""

from __future__ import annotations

ENVELOPE = ("as_of", "source", "saved")
WINDOWS = {"launcher": "launcher", "auspex": "Armies Auspex", "optimizer": "Engagement Optimizer",
           "optimizer_results": "Engagement Optimizer results", "holomap": "Field Holomap",
           "score_oracle": "Score Oracle", "cogitator": "Disposition Cogitator",
           "faction_review": "Faction Review"}


def _source(d: dict) -> str:
    when = d.get("as_of", "?").replace("T", " ")[:16]
    return f"(source: Command Center {d.get('source', '')}, {'saved' if d.get('saved') else 'live'}, " \
           f"as of {when})"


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
