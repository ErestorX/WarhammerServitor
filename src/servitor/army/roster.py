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


@dataclass
class Roster:
    faction: str
    battle_size: str
    detachments: list[str] = field(default_factory=list)
    force_disposition: str = ""
    units: list[RosterUnit] = field(default_factory=list)
    name: str = ""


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
