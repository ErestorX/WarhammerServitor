"""Army roster: what a player wrote down, before it is checked.

Rosters are TOML files written by hand (an importer for the Warhammer 40,000 app's text
export can produce the same structure later):

    faction = "Necrons"              # army faction keyword (or Wahapedia faction name)
    battle_size = "Strike Force"     # Incursion | Strike Force
    detachments = ["Awakened Dynasty"]
    force_disposition = "Take and Hold"   # optional (Warhammer Event battles)

    [[unit]]
    id = "lord"                      # optional, needed to attach other units to this one
    name = "Overlord"
    models = 1
    warlord = true
    enhancement = "Veil of Darkness"
    attach_to = "warriors"           # leader/support: the bodyguard unit's id

    [[unit]]
    id = "warriors"
    name = "Necron Warriors"
    models = 20
    composition = ""                 # only when several prices share a model count
    wargear = { "Storm Shield" = 2 } # priced extras ("per X" lines), with counts
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class RosterUnit:
    id: str
    name: str
    models: int | None = None
    composition: str = ""
    wargear: dict[str, int] = field(default_factory=dict)
    enhancement: str = ""
    warlord: bool = False
    attach_to: str = ""
    stated_points: int | None = None  # points written in an imported list, for comparison


@dataclass
class Roster:
    faction: str
    battle_size: str
    detachments: list[str] = field(default_factory=list)
    force_disposition: str = ""
    units: list[RosterUnit] = field(default_factory=list)
    name: str = ""
    source: str = "toml"  # toml | gw-app | newrecruit | text (see importer.py)
    attachments_known: bool = True  # app/NewRecruit exports don't say who leads whom


class RosterError(ValueError):
    """The roster file itself is malformed (not a rules problem)."""


def roster_from_dict(data: dict[str, Any]) -> Roster:
    for key in ("faction", "battle_size"):
        if not data.get(key):
            raise RosterError(f"missing '{key}'")
    units = []
    for i, u in enumerate(data.get("unit", []), 1):
        if not u.get("name"):
            raise RosterError(f"unit #{i} has no 'name'")
        wargear = u.get("wargear", {})
        if not isinstance(wargear, dict):
            raise RosterError(f"unit #{i}: 'wargear' must be a table like {{ \"Storm Shield\" = 2 }}")
        units.append(RosterUnit(
            id=str(u.get("id") or f"u{i}"),
            name=str(u["name"]),
            models=int(u["models"]) if u.get("models") is not None else None,
            composition=str(u.get("composition", "")),
            wargear={str(k): int(v) for k, v in wargear.items()},
            enhancement=str(u.get("enhancement", "")),
            warlord=bool(u.get("warlord", False)),
            attach_to=str(u.get("attach_to", "")),
            stated_points=int(u["stated_points"]) if u.get("stated_points") is not None else None,
        ))
    ids = [u.id for u in units]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise RosterError(f"duplicate unit id(s): {', '.join(sorted(dupes))}")
    return Roster(
        faction=str(data["faction"]),
        battle_size=str(data["battle_size"]),
        detachments=[str(d) for d in data.get("detachments", [])],
        force_disposition=str(data.get("force_disposition", "")),
        units=units,
        name=str(data.get("name", "")),
    )


def load_roster(path: Path | str) -> Roster:
    path = Path(path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise RosterError(f"{path.name}: {e}") from e
    roster = roster_from_dict(data)
    roster.name = roster.name or path.stem
    return roster


def _toml_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def roster_to_toml(roster: Roster) -> str:
    """Write a roster in the hand-editable TOML format (e.g. after importing a text list)."""
    out = []
    if roster.name:
        out.append(f"name = {_toml_str(roster.name)}")
    out += [f"faction = {_toml_str(roster.faction)}",
            f"battle_size = {_toml_str(roster.battle_size)}",
            "detachments = [" + ", ".join(_toml_str(d) for d in roster.detachments) + "]"]
    if roster.force_disposition:
        out.append(f"force_disposition = {_toml_str(roster.force_disposition)}")
    if not roster.attachments_known:
        out.append("# Leader/support attachments were not in the source list: add attach_to.")
    for u in roster.units:
        out += ["", "[[unit]]", f"id = {_toml_str(u.id)}", f"name = {_toml_str(u.name)}"]
        if u.models is not None:
            out.append(f"models = {u.models}")
        if u.composition:
            out.append(f"composition = {_toml_str(u.composition)}")
        if u.wargear:
            items = ", ".join(f"{_toml_str(k)} = {v}" for k, v in u.wargear.items())
            out.append(f"wargear = {{ {items} }}")
        if u.enhancement:
            out.append(f"enhancement = {_toml_str(u.enhancement)}")
        if u.warlord:
            out.append("warlord = true")
        if u.attach_to:
            out.append(f"attach_to = {_toml_str(u.attach_to)}")
        if u.stated_points is not None:
            out.append(f"stated_points = {u.stated_points}  # points in the source list")
    return "\n".join(out) + "\n"
