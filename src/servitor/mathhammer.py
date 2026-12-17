"""Mathhammer through the UWUr engine (``uwur.api``, installed from ../UWUr).

UWUr holds structured datasheets and encoded rules; this module turns loose input (faction
"Blood Angels", unit "death company", model counts as a total) into UWUr specs, runs the
engine, and formats the results as text for the MCP tools. Unmatched names raise
``LookupError`` with suggestions instead of being guessed.
"""

from __future__ import annotations

import difflib
import re
from functools import lru_cache

from pydantic import BaseModel, ConfigDict, Field

try:
    from uwur.api import (ApiError, ArmyList, Conditions, Engine, Side, Support, UnitSpec,
                          UnitState)
except ImportError:  # optional dependency: pip install -e ../UWUr
    Engine = None  # type: ignore[assignment,misc]


class UnitInput(BaseModel):
    """One unit: a datasheet with its models, wargear, enhancement and attached units."""

    model_config = ConfigDict(extra="forbid")  # an unknown field is an error, not ignored

    unit: str = Field(description="Datasheet name, e.g. 'Intercessor Squad', 'Boyz'.")
    models: int | dict[str, int] | None = Field(
        None, description="Total number of models (e.g. 10), or model type -> number "
        "(e.g. {'Boy': 19, 'Boss Nob': 1}). Default: the unit's minimum size.")
    wargear: dict[str, list[str]] | None = Field(
        None, description="Model type -> weapon names, replacing that model's default "
        "wargear. Default: the datasheet's default wargear.")
    enhancement: str | None = Field(None, description="Enhancement carried by this unit's "
                                    "CHARACTER model.")
    keyword_choice: str | None = Field(None, description="For units that pick a keyword "
                                       "(e.g. a Daemon Prince's KHORNE).")
    attached: list[UnitInput] = Field(default_factory=list, description="Leader / support "
                                      "units attached to this one, e.g. [{'unit': 'Captain'}].")


class SupportInput(UnitInput):
    """A unit of the same army, not in the fight, lending it its rules (auras, abilities
    selecting a friendly unit, marks left on the enemy, enemy-scoped rules)."""

    activated: list[str] = Field(default_factory=list, description="Its optional rules used.")
    selections: dict[str, str | list[str]] = Field(default_factory=dict, description=
                                                   "Rule name -> chosen option for its rules.")
    distance: float | None = Field(None, description="Inches to the supported unit (rules "
                                   "'within X\"' lend their effects only within X). Default: "
                                   "within any aura range.")


class SideInput(UnitInput):
    """A unit with its army context, as it fights in a matchup."""

    faction: str = Field(description="Faction or sub-faction: 'Orks', 'Blood Angels', "
                         "'Space Marines' (codex), 'Necrons'...")
    detachments: list[str] = Field(default_factory=list, description="The army's detachments.")
    stratagems: list[str] = Field(default_factory=list, description="Stratagems this side uses "
                                  "in this attack (see mathhammer_options).")
    activated: list[str] = Field(default_factory=list, description="Optional rules this side "
                                 "uses ('once per battle', 'you can...'; see mathhammer_options).")
    selections: dict[str, str | list[str]] = Field(
        default_factory=dict, description="Rule name -> chosen option for this side's rules "
        "(e.g. {'Combat Doctrines': 'assault'}; see mathhammer_options).")
    support: list[SupportInput] = Field(
        default_factory=list, description="Other units of this army lending it their rules, "
        "e.g. [{'unit': 'Immolator'}]; their rules show in mathhammer_options as "
        "'<rule> (<unit>)'.")
    # No ad-hoc effects (UWUr's Side.extra_effects): every effect must come from a rule or
    # stratagem of the lists, as in Command Center.
    lost: list[str] = Field(default_factory=list, description="Models already removed, by "
                            "model name as mathhammer_duel lists them ('Terminator#2', "
                            "'Captain In Terminator Armour'): a damaged unit, as attacker or "
                            "defender (below half strength, Leader alone... follow).")
    wounds_lost: dict[str, int] = Field(default_factory=dict, description="Model name -> "
                                        "wounds lost by a model still on the table.")


class AttackInput(BaseModel):
    """One attack of a sequence into the same unit."""

    attacker: SideInput
    phase: str = "shooting"
    distance: float | None = None
    flags: list[str] = Field(default_factory=list)
    weapons: list[str] | None = None


class ArmyInput(BaseModel):
    """An army: a NewRecruit share link, or a faction with detachments and units."""

    newrecruit: str = Field("", description="NewRecruit share link or key; the other fields "
                            "are then ignored.")
    faction: str = ""
    detachments: list[str] = Field(default_factory=list)
    units: list[UnitInput] = Field(default_factory=list)
    selections: dict[str, str | list[str]] = Field(default_factory=dict, description=
                                                   "Army-wide rule choices.")


class NotInstalled(RuntimeError):
    pass


@lru_cache(maxsize=1)
def engine() -> Engine:
    if Engine is None:
        raise NotInstalled("The UWUr engine is not installed: run `pip install -e ../UWUr` "
                           "in the Servitor environment.")
    return Engine()


# --------------------------------------------------------------------------- name matching
def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _singular(key: str) -> str:
    return key[:-1] if key.endswith("s") else key


def pick(name: str, choices: list[str], what: str) -> str:
    """The choice ``name`` designates: exact, then ignoring case/punctuation and plurals, then
    a unique containment, then the closest spelling. LookupError with suggestions otherwise."""
    if name in choices:
        return name
    keys = {c: _key(c) for c in choices}
    k = _key(name)
    for test in (lambda c: keys[c] == k, lambda c: _singular(keys[c]) == _singular(k),
                 lambda c: keys[c] == _singular(k) + "squad"):  # "Terminators"
        found = [c for c in choices if test(c)]
        if found:
            return found[0]
    # "Intercessors" -> Intercessor Squad (not Heavy Intercessor Squad)
    found = [c for c in choices if k and keys[c].startswith(_singular(k))]
    if len(found) == 1:
        return found[0]
    found = [c for c in choices if k and k in keys[c]]
    if len(found) == 1:
        return found[0]
    close = difflib.get_close_matches(k, list(keys.values()), n=1, cutoff=0.85)
    if close and not found:
        return next(c for c in choices if keys[c] == close[0])
    hints = found[:8] or [c for c in choices if keys[c] in
                          difflib.get_close_matches(k, list(keys.values()), n=6, cutoff=0.5)]
    if not hints and len(choices) <= 30:
        hints = choices
    raise LookupError(f"No {what} matches {name!r}"
                      + (f". Did you mean: {', '.join(dict.fromkeys(hints))}?" if hints else "."))


def views() -> dict[str, str]:
    """Names a faction view can be called by -> view. A family name (Space Marines) is its
    codex view; a sub-faction is also reached by its folder name (blood_angels)."""
    out: dict[str, str] = {}
    for fam in engine().factions():
        out.setdefault(fam["name"], fam["views"][0]["view"])
        for v in fam["views"]:
            out.setdefault(v["view"], v["view"])
            out.setdefault(v["view"].rsplit("/", 1)[-1].strip("_"), v["view"])
            if not v["name"].startswith("Codex"):
                out.setdefault(v["name"], v["view"])
    return out


def resolve_view(faction: str) -> str:
    names = views()
    try:
        return names[pick(faction, list(names), "faction")]
    except LookupError:
        factions = [f["name"] for f in engine().factions()]
        subs = [v["name"] for f in engine().factions() for v in f["views"][1:]]
        raise LookupError(f"No faction matches {faction!r}. Factions: {', '.join(factions)}; "
                          f"sub-factions: {', '.join(subs)}.") from None


# --------------------------------------------------------------------------- specs
def _counts(ds, models: int | dict[str, int] | None, notes: list[str]) -> dict[str, int] | None:
    if models is None:
        return None
    lines = {ln.model: ln for ln in ds.composition if not ln.split_from}
    if isinstance(models, dict):
        return {pick(m, list(lines), f"model type of {ds.name}"): n for m, n in models.items()}
    counts = ds.clamp_counts(None)
    missing = models - sum(counts[m] for m in lines)
    for ln in sorted(lines.values(), key=lambda ln: ln.min - ln.max):  # widest line first
        add = max(0, min(missing, ln.max - counts[ln.model]))
        counts[ln.model] += add
        missing -= add
    if missing:
        notes.append(f"{ds.name}: {models} models is outside its size; using "
                     f"{sum(counts.values())}.")
    return counts


def _unit_spec(view: str, unit: UnitInput, detachments: list[str], notes: list[str]) -> UnitSpec:
    e = engine()
    name = pick(unit.unit, [ds.name for ds in e.faction(view).datasheets], "datasheet")
    ds = e.datasheet(view, name)
    wargear = None
    if unit.wargear:
        models = [ln.model for ln in ds.composition]
        gear = [w.name for w in ds.weapons] + [r.name for r in ds.wargear_abilities]
        wargear = {pick(m, models, f"model type of {name}"): [pick(w, gear, "weapon") for w in ws]
                   for m, ws in unit.wargear.items()}
    enhancement = None
    if unit.enhancement:
        enhancement = pick(unit.enhancement,
                           [x.name for x in e.enhancements(view, detachments)], "enhancement")
    return UnitSpec(name, counts=_counts(ds, unit.models, notes), wargear=wargear,
                    keyword_choice=unit.keyword_choice, enhancement=enhancement,
                    attached=[_unit_spec(view, a, detachments, notes) for a in unit.attached])


def _detachments(view: str, names: list[str]) -> list[str]:
    return [pick(n, [d.name for d in engine().detachments(view)], "detachment") for n in names]


def side(inp: SideInput, notes: list[str]) -> Side:
    e = engine()
    view = resolve_view(inp.faction)
    dets = _detachments(view, inp.detachments)
    spec = _unit_spec(view, inp, dets, notes)
    strats = [pick(s, [x.name for x in e.stratagems(view, dets)], "stratagem")
              for s in inp.stratagems]
    out = Side(view, spec, dets, strats)
    out.selections = _selections(out, inp.selections)
    out.activated = list(inp.activated)
    for s in inp.support:
        unit = _unit_spec(view, s, dets, notes)
        out.support.append(Support(unit, list(s.activated),
                                   _selections(Side(view, unit, dets), s.selections), s.distance))
    if inp.lost or inp.wounds_lost:
        out.state = UnitState(list(inp.lost), dict(inp.wounds_lost))
    return out


def _selections(side: Side, given: dict) -> dict:
    names = [r.name for r in engine().rules(side)]
    return {pick(k, names, "rule") if names else k: v for k, v in given.items()}


def army(inp: ArmyInput, notes: list[str]) -> ArmyList:
    if inp.newrecruit:
        a = engine().load_newrecruit(inp.newrecruit)
        notes += [f"import: {w}" for w in a.warnings]
        return a
    if not inp.faction:
        raise LookupError("An army needs a NewRecruit link, or a faction and units.")
    view = resolve_view(inp.faction)
    dets = _detachments(view, inp.detachments)
    name = next(k for k, v in views().items() if v == view and "_" not in k and "/" not in k)
    return ArmyList(view, dets, [_unit_spec(view, u, dets, notes) for u in inp.units],
                    name=name, selections=dict(inp.selections))


# --------------------------------------------------------------------------- formatting
def _signed(n: int) -> str:
    return f"{n:+d}" if n else "0"


def _pool_line(p: dict) -> str:
    skill = "auto-hit" if p["auto_hit"] else f"{p['skill']}+"
    extras = []
    if p["hit_mod"]:
        extras.append(f"hit {_signed(p['hit_mod'])}")
    if p["wound_mod"]:
        extras.append(f"wound {_signed(p['wound_mod'])}")
    for roll in ("hit", "wound"):
        if p[f"{roll}_reroll"]:
            extras.append(f"re-roll {roll} {p[f'{roll}_reroll']}")
        if p[f"crit_{roll}"] and p[f"crit_{roll}"] != 6:
            extras.append(f"crit {roll} {p[f'crit_{roll}']}+")
    extras += [n for n, on in (("Lethal Hits", p["lethal"]), ("Devastating Wounds", p["devastating"]),
                               ("Precision", p["precision"]), ("Hazardous", p["hazardous"])) if on]
    if p["sustained"]:
        extras.append(f"Sustained Hits {p['sustained']}")
    sv = p["save"]
    save = f"Sv {sv['Sv']}+" if sv["Sv"] else "no save"
    if sv["InSv"]:
        save += f", InSv {sv['InSv']}+"
    if sv["fnp"]:
        save += f", FNP {sv['fnp']}+"
    line = (f"- {p['count']}x {p['weapon']} ({p['carrier']}): A{p['attacks']} {skill} S{p['S']} "
            f"AP{p['AP']} D{p['D']} vs T{p['T']} {save} W{sv['W']}")
    if extras:
        line += f"; {', '.join(extras)}"
    if p["applied"]:
        line += f"; rules applied: {', '.join(p['applied'])}"
    return line + f" -> {p['expected']['total']:.2f} damage"


def format_duel(r, cond: Conditions, notes: list[str]) -> str:
    a, d = r.attacker, r.defender
    lines = [f"# {a['name']} ({a['models']} models, {a['points']} pts) -> {d['name']} "
             f"({d['models']} models, {d['wounds']} wounds, {d['points']} pts), {cond.phase}"]
    situation = [f"distance {cond.distance:g}\"" if cond.distance is not None else
                 "in range (no distance given)"] + cond.flags
    lines.append("Situation: " + ", ".join(situation))
    if not r.pools:
        lines.append(f"No weapon of {a['name']} can attack in the {cond.phase} phase.")
        return "\n".join(lines + [f"Note: {n}" for n in notes + a["notes"] + d["notes"]])
    x = r.expected
    if r.sim:
        s = r.sim
        lines.append(f"Result: {s['mean_kills']:.2f} models destroyed and {s['mean_wounds']:.2f} "
                     f"wounds lost on average ({100 * s['mean_wounds'] / max(d['wounds'], 1):.0f}% "
                     f"of the unit), {r.points_removed:.1f} pts removed, unit wiped out "
                     f"{100 * s['p_wipe']:.1f}% of the time ({s['trials']} simulated attacks)")
        lines.append(f"Damage dealt: {r.damage:.2f} on average, before damage lost on models "
                     f"with fewer wounds left than the attack's Damage")
    else:
        lines.append(f"Expected: {r.damage:.2f} damage ({100 * r.wounds_fraction:.0f}% of the "
                     f"unit's wounds), about {r.kills:.1f} models destroyed (estimate: no "
                     f"simulation, damage lost on low-wound models not counted)")
    lines.append(f"Funnel: {x['attacks']:.1f} attacks -> {x['hits']:.2f} hits "
                 f"({x['crit_hits']:.2f} critical) -> {x['wounds']:.2f} wounds "
                 f"({x['crit_wounds']:.2f} critical) -> {x['unsaved']:.2f} unsaved"
                 + (f" + {x['mortal_wounds']:.2f} mortal wounds" if x["mortal_wounds"] else "")
                 + f" -> {x['total']:.2f} damage")
    if r.sim:
        s = r.sim
        dist = ", ".join(f"{k}: {100 * p:.0f}%" for k, p in enumerate(s["kills_dist"]) if p >= 0.005)
        lines.append(f"Models destroyed (chance): {dist}")
        if s["hazard_mortals"]:
            lines.append(f"Hazardous: {s['hazard_mortals']:.2f} mortal wounds to the attacker")
    lines.append("Attacks (after rules):")
    lines += [_pool_line(p) for p in r.pools]
    if r.sim:
        alive = r.sim["alive"]
        lines.append("Defender's models, in allocation order, with their chance to survive: "
                     + ", ".join(f"{i['name']}{' (precision target)' if i['precision_target'] else ''}"
                                 f" {100 * alive[i['name']]:.0f}%" for i in d["instances"]))
    else:
        order = ", ".join(f"{t['count']} {t['name']}" for t in d["model_types"])
        lines.append(f"Defender's models, in allocation order: {order}")
    lines += [f"Note: {n}" for n in notes + a["notes"] + d["notes"]]
    return "\n".join(lines)


def format_options(o, att: Side, dfn: Side, phase: str) -> str:
    lines = [f"# Options: {att.unit.name} attacking {dfn.unit.name}, {phase}",
             "Flags (Conditions.flags) and the rules that test them:"]
    lines += [f"- {f}" + (f": {', '.join(src)}" if src else " (standard)")
              for f, src in o.flags.items()]
    for role in ("attacker", "defender"):
        lines.append(f"{role.title()}:")
        res = {x.name: x for x in o.resources.get(role, [])}
        lines.append(f"- stratagems: {', '.join(_stratagem(s, res.get(s)) for s in o.stratagems.get(role, [])) or 'none'}")
        lines.append(f"- optional rules (activated): {', '.join(o.optional[role]) or 'none'}")
        for c in o.choices[role].values():
            picks = f" (pick {c.picks})" if c.picks > 1 else ""
            lines.append(f"- choice '{c.rule}' ({c.kind}){picks}: {', '.join(c.labels)}")
    return "\n".join(lines)


def _stratagem(name: str, r) -> str:
    """Counteroffensive (2 CP, opponent's turn, lasts the phase)."""
    if r is None:
        return name
    info = [f"{r.cp} CP"]
    if r.turn in ("your", "opponent"):
        info.append({"your": "your turn", "opponent": "opponent's turn"}[r.turn])
    if r.lasts:
        info.append({"attack": "lasts one unit's attacks", "command": "lasts until your next "
                     "Command phase"}.get(r.lasts, f"lasts the {r.lasts}"))
    return f"{name} ({', '.join(info)})"


def format_charge(name: str, distance: float, p: float, p_reroll: float | None) -> str:
    line = f"{name}: {100 * p:.0f}% chance to make a {distance:g}\" charge"
    if p_reroll is not None:
        line += f" ({100 * p_reroll:.0f}% with a Command Re-Roll)"
    return line + " (2D6 with the unit's charge modifiers and re-rolls)"


def format_sequence(r, attacks: list[str]) -> str:
    d = r.defender
    sim = r.p_destroyed is not None
    lines = [f"# {' then '.join(attacks)} -> {d['name']} ({d['models']} models, {d['wounds']} "
             f"wounds, {d['points']} pts)"]
    if sim:
        lines.append(f"Destroyed by the end: {100 * r.p_destroyed:.1f}%")
    for i, s in enumerate(r.steps, 1):
        line = (f"{i}. {s.attacker} ({', '.join(s.weapons)}): {s.mean_kills:.2f} models destroyed, "
                f"{s.mean_wounds:.2f} wounds lost on average")
        if sim:
            line += f"; unit destroyed by now {100 * s.p_destroyed:.1f}%"
        lines.append(line + "".join(f"; note: {n}" for n in s.notes))
    if sim and r.outcomes:
        lines.append("Most likely end states:")
        for state, p in r.outcomes[:6]:
            if len(state.lost) == d["models"]:
                lines.append(f"- {100 * p:.1f}%: unit destroyed")
                continue
            left = [m["name"] + (f" (-{state.wounds[m['name']]}W)" if m["name"] in state.wounds
                                 else "")
                    for m in d["instances"] if m["name"] not in state.lost]
            lines.append(f"- {100 * p:.1f}%: {len(left)} model{'s' * (len(left) > 1)} left: "
                         + ", ".join(left))
    if not sim:
        lines.append("(estimates without simulation)")
    return "\n".join(lines)


def format_matrix(m, top: int = 3) -> str:
    """Each unit's best targets and its worst threats, by points removed."""
    names = {"a": m.a.name or "Army A", "b": m.b.name or "Army B"}
    sim = any(c.p_wipe is not None for c in m.cells)
    lines = [f"# {names['a']} vs {names['b']} ({', '.join(m.phases)})",
             "Each line: target (phase), points removed, models destroyed, share of its wounds"
             + ("" if sim else " (estimates without simulation)")]
    for army, other in (("a", "b"), ("b", "a")):
        units = (m.a if army == "a" else m.b).units
        targets = (m.b if army == "a" else m.a).units
        lines.append(f"\n## {names[army]} attacking (best targets, points removed per phase)")
        for i, u in enumerate(units):
            best = m.best_targets(army, i)[:top]
            if best:
                lines.append(f"- {u.name}: " + "; ".join(
                    f"{targets[c.defender].name} ({c.phase}) {c.points_removed:g} pts, "
                    f"{c.kills:.1f} models, {100 * c.wounds_fraction:.0f}% wounds" for c in best))
        lines.append(f"\n## Biggest threats to {names[army]} units")
        for i, u in enumerate(units):
            worst = m.threats_to(army, i)[:top]
            if worst:
                lines.append(f"- {u.name}: " + "; ".join(
                    f"{targets[c.attacker].name} ({c.phase}) {100 * c.wounds_fraction:.0f}% wounds"
                    for c in worst))
    lines += [f"Error: {e}" for e in m.errors]
    return "\n".join(lines)


def format_plan(plan) -> str:
    lines = [f"# Target plan, {plan.phase} (objective: {plan.objective}): "
             f"{plan.points_removed:.0f} pts removed in expectation"]
    lines += [f"- {a.attacker_name} -> {a.target_name}: {a.damage:.2f} damage "
              f"(weapons: {', '.join(a.weapons)})" for a in plan.assignments]
    lines.append("Targets:")
    for t in plan.targets:
        line = (f"- {t.name} ({t.points} pts, {t.wounds} wounds): {t.points_removed:g} pts "
                f"removed, expected damage {t.expected_damage:.2f}")
        if t.p_destroyed is not None:
            line += f", destroyed {100 * t.p_destroyed:.0f}% of the time"
        lines.append(line)
    if plan.unassigned:
        lines.append(f"Nothing useful to attack: {', '.join(plan.unassigned)}")
    lines += [f"Error: {e}" for e in plan.errors]
    return "\n".join(lines)


def _ability(a) -> str:
    """LethalHits() -> "LETHAL HITS"; SustainedHits(x=1, keywords="INFANTRY") ->
    "SUSTAINED HITS 1: INFANTRY"; an unknown ability keeps its printed name."""
    values = [str(v) for k, v in vars(a).items() if k != "keywords" and v not in (None, "")]
    name = type(a).__name__
    if name == "OtherWeaponAbility" and values:
        name, values = values[0], values[1:]
    else:
        name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).upper()
    text = " ".join([name, *values])
    return f"{text}: {a.keywords}" if a.keywords else text


def format_unit(view: str, ds, rules, profile=None) -> str:
    lines = [f"# {ds.name} ({view})"]
    if profile is not None:
        lines.append(f"Default unit: {profile.models} models, {profile.wounds} wounds, "
                     f"{profile.points} pts; keywords: {', '.join(profile.keywords)}")
        lines.append("Defensive profile with its own rules applied:")
        lines += [f"- {b.count}x {b.type}{' (CHARACTER)' if b.character else ''}: M{b.M} T{b.T} "
                  f"Sv{b.Sv}+" + (f" InSv{b.InSv}+" if b.InSv else "") + f" W{b.W} OC{b.OC}"
                  for b in profile.bodies]
        for kind, srcs in profile.defences.items():
            best = profile.best.get(kind)
            lines.append(f"- {kind.replace('_', ' ')}" + (f" {best}" if best is not None else "")
                         + f": {', '.join(srcs)}")
        lines.append("Datasheet profiles:")
    for m in ds.models:
        p = m.profile
        lines.append(f"- {m.name}: M{p.M} T{p.T} Sv{p.Sv}+ W{p.W} Ld{p.Ld}+ OC{p.OC}"
                     + (f" InSv{p.InSv}+" if p.InSv else ""))
    lines.append("Composition (min-max, default wargear):")
    lines += [f"- {ln.model} {ln.min}-{ln.max}: {', '.join(ln.wargear) or '-'}"
              for ln in ds.composition]
    lines.append("Weapons:")
    for w in ds.weapons:
        for p in w.profiles:
            rng = "Melee" if p.range is None else f"{p.range}\""
            abil = ", ".join(_ability(a) for a in p.abilities)
            skill = "auto-hit" if p.skill is None else f"{p.skill}+"
            lines.append(f"- {p.name}: {rng} A{p.A} {skill} S{p.S} AP{p.AP} D{p.D}"
                         + (f" [{abil}]" if abil else ""))
    if ds.points:
        lines.append("Points: " + "; ".join(
            f"{p.item or f'{p.models} models'}: {p.points}" + (f" ({p.tier})" if p.tier else "")
            for p in ds.points))
    lines.append("Rules in play (encoding fidelity: full / partial / none = not modelled):")
    for r in rules:
        lines.append(f"- {r.name} [{r.rule.fidelity}] ({r.source})"
                     + (f": {r.rule.encoding.strip()}" if r.rule.encoding else ""))
    return "\n".join(lines)
