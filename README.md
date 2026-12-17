# Warhammer Servitor

A personal, local-first Warhammer 40k companion: a rules database, list building and strategy help.

> Personal use only. Game data (snapshots, the SQLite file) lives in `data/` and is git-ignored.
> Never publish rules text. Wahapedia data: "powered by Wahapedia".

## Setup (Windows, from the project folder)

```powershell
.venv\Scripts\activate
pip install -e ".[dev]"
pip install -e ..\UWUr          # mathhammer engine (optional, sibling repository); re-run
                                #   when UWUr adds dependencies (numpy, cryptography)
pytest
```

## Usage

```powershell
servitor fetch --import          # download Wahapedia 11th ed. export + load into data/servitor.sqlite
servitor status                  # snapshots and table sizes
servitor factions blood          # find a faction id
servitor unit "Death Company" -f "Blood Angels"
servitor columns wh_datasheets   # check real column names if a lookup complains

servitor fetch-rules --import    # core rules, rules appendix, Mission Deck 2026-27, Event Companion
servitor rule 03.03              # a rule by number, with FAQ, errata, illustrations, sub-rules
servitor rule fall back          # search rule titles, then full text
servitor rule -k primary_mission # list a card type: primary_mission, secondary_mission,
                                 #   deployment, twist, force_disposition, layout
servitor rule battlefield dominance   # a mission card with its scoring lines

servitor fetch-factions --import # each faction's front page (needs `fetch --import` first)
servitor rule -p necrons -k detachments_overview   # DP, force dispositions, unique tags
servitor rule armour of contempt # stratagems/enhancements show their detachment + faction

servitor build                   # rebuild the normalized tables (runs after every import)
servitor detachment "awakened dynasty"   # DP, dispositions, rule, enhancements, stratagems
servitor points "terminator assault"     # current points (tiers by copy) + history
servitor changes --since 2026-12-01      # points and rules text changed since a date

servitor validate examples/necrons-strike-force.toml   # check an army list
servitor validate my-list.toml --date 2026-12-04       # ... with the points of that day
servitor validate pasted-list.txt                      # GW app / NewRecruit text export
servitor import-list pasted-list.txt -o my-list.toml   # convert it to an editable roster
```

Text lists (Warhammer 40,000 app and NewRecruit exports, as found on Listhammer, and looser
hand-edited variants) are imported by `army/importer.py`. Each unit's stated points are
compared with the data (a difference usually means another points update). These exports
don't say which leader is attached to which unit: add `attach_to` in the TOML roster.

Army lists are TOML rosters (format in `src/servitor/army/roster.py`, example in
`examples/`). The validator checks the Muster Armies rules (core rules 25: battle size
limits, detachments and DP, unit limits, warlord, enhancements and Upgrades) and attached
units (19.01, 24.22), and prices units by copy (1st-2nd, 3rd+...). Allied units brought in
by army rules (Assigned Agents...) and detachment rules that require or forbid units are
reported but not validated yet.

Recommended order after a fresh clone: `fetch --import`, `fetch-rules --import`,
`fetch-factions --import` (each import rebuilds the normalized tables).

Rules pages are listed in `config.WAHAPEDIA_RULES_PAGES`. Mission cards and the
tournament terrain layouts (one image per force disposition pair and letter A/B/C)
are stored as entries of their own `kind`; identical entries found on both mission
pages are merged in search results.

Faction front pages give the army rules, the faction FAQ, and every detachment (rule,
enhancements with points, stratagems), with errata attached to the entry they change;
`section` records the detachment. Crusade rules and Boarding Actions are skipped.

## Use it from Claude (MCP server)

`servitor-mcp` is an MCP server (stdio) exposing the database to Claude: `search_rules`,
`get_rule`, `get_rule_image` (deployment maps, layouts, illustrations), `get_datasheet`,
`get_detachment`, `list_detachments`, `list_factions`, `get_points`, `validate_army_list`
(paste a GW app / NewRecruit list) and `rules_changes`. All tools are read-only.

Mathhammer tools run the UWUr engine (`../UWUr`: structured datasheets, rules encoded as
effects, analytic + Monte-Carlo resolution), adapted by `mathhammer.py` (loose names ->
UWUr specs, text output):
- `mathhammer_duel`: one unit attacking another in a phase, all rules in play applied,
  with distance, board-state flags (shooting while engaged included), stratagems and rule
  choices, supporting units of the army lending their rules (auras, marks), the
  defender's allocation order and precision target (no ad-hoc effects: every effect
  comes from a rule or stratagem of the lists); expected funnel, each weapon's final profile, simulated models-destroyed
  distribution, wipe chance and each model's chance to survive. Either side can be a
  damaged unit (`lost`, `wounds_lost`).
- `mathhammer_sequence`: several attacks into one unit in order, damage carrying over
  (focus fire): chance it is destroyed after each, most likely end states.
- `mathhammer_charge`: charge odds over a distance, with the unit's rules and a Command
  Re-Roll.
- `mathhammer_options`: the flags, stratagems (CP, turn, duration), optional rules and
  choices that matter, in a given turn.
- `mathhammer_unit`: the engine's view of a datasheet, its defensive profile with its own
  rules applied, and each rule's encoding and fidelity (full / partial / none = not
  modelled).
- `mathhammer_list_matchup` and `mathhammer_plan_targets`: whole armies (a NewRecruit
  share link, or faction + units), every unit against every unit, and who should shoot
  or fight what.

Command Center 40K tools read the app through its local bridge
(`docs/command-center-bridge.md`, code in `command_center/`):
- `app_context`, `app_lists`, `app_list`: what the user is looking at, their lists;
- `auspex_state`, `optimizer_results`, `optimizer_plan`, `optimizer_tests`, `holomap_game`,
  `holomap_relations`, `score_sheet`, `cogitator_estimate`: each window's state;
- `meta_factions`, `meta_faction`, `meta_archetypes`, `meta_trends`, `meta_lists`: the
  tournament meta, every figure with its sample (under 30 results: flagged).

- `open_auspex`, `show_in_faction_review`, `add_optimizer_test`, `place_unit`: actions the
  app carries out only after the user accepts them in the app (`action_status` checks one
  still waiting). These are the only tools that change anything.

When the app is closed, the Servitor starts its bridge without windows for saved work and the
meta. Live-only state (the Auspex, Optimizer results, Holomap relations) then says so.

Setup in one step: `servitor setup` registers the server with Claude Code (user scope, any
folder) and Claude Desktop (merged into its config, previous file kept as `.bak`);
`servitor setup --dry-run` shows what it would do. `servitor setup --launch "<prompt>"`
prints the command Command Center's "Ask the Servitor" button runs.

By hand, Claude Code, from the project folder:

```powershell
claude mcp add servitor --scope project -- E:\Developement\WarhammerServitor\.venv\Scripts\servitor-mcp.exe
```

Claude Desktop (`%APPDATA%\Claude\claude_desktop_config.json`):

```json
{ "mcpServers": { "servitor": {
    "command": "E:\\Developement\\WarhammerServitor\\.venv\\Scripts\\servitor-mcp.exe" } } }
```

The database must be built first (`fetch --import`, `fetch-rules --import`,
`fetch-factions --import`); set `SERVITOR_DATA` to use another data folder.

## Layout

```
src/servitor/
  config.py            paths, Wahapedia file list
  db.py                SQLite: raw tables built from each file's own header + snapshot log
  query.py             lookups and text formatting (datasheets, factions)
  cli.py               `servitor` command
  sources/wahapedia.py fetch + import adapter (one module per source, swappable)
  sources/wahapedia_rules.py  rules pages (HTML) -> rules, rule_faqs, rule_errata, rule_images, rules_fts
  build.py             normalized layer: datasheets, detachments, enhancements, stratagems,
                       points (parsed tiers), links to rules entries, build_issues
  history.py           valid_from / valid_to versioning (points, rules_history)
  army/roster.py       army roster model + TOML loader
  army/validate.py     list validation (core rules 25, 19.01, 24.22), points breakdown
  army/importer.py     text lists (GW app, NewRecruit, loose variants) -> roster
  mathhammer.py        adapter to the UWUr engine (../UWUr): name matching, specs, text output
  mcp_server.py        MCP server (servitor-mcp): read-only tools over all of the above
tests/                 tests on invented fixtures (no real rules text)
```

## Roadmap

1. ~~Wahapedia snapshot -> SQLite~~
1b. ~~Core rules + appendix from Wahapedia rules pages (errata applied inline, FAQ, illustrations)~~
1c. ~~Mission Deck 2026-27 + Warhammer Event Companion: missions, scoring, deployments, layouts~~
1d. ~~Faction front pages: army rules, FAQ/errata, detachments, enhancements, stratagems~~
2. ~~Normalized layer: detachments, stratagems, enhancements, points with `valid_from`~~
   (+ rules text history; Legends and Boarding Actions left out)
3. Official PDF adapter (dataslate, points) overriding Wahapedia where newer; not for core
   rules: the core rules PDF isn't updated with errata, Wahapedia's rules pages are
4. ~~Army list model + validator (points, unit limits, enhancements)~~
   + text list import (GW app / NewRecruit); next: allied units per army rule,
   detachment unit requirements
5. ~~MCP server exposing the lookups to Claude~~ (next: semantic search for rules questions)
5b. ~~Mathhammer tools on the UWUr engine~~; next: UWUr as the datasheet reference, points
   cross-check between both imports, validator unit checks on UWUr datasheets (text lists
   -> UWUr lists)
6. Strategy corpus: YouTube/podcast transcripts tagged by creator, date, edition
7. Eval set: ~40 rules/points questions with verified answers
