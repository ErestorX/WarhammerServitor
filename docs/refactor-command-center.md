# Refactor: the Servitor for Command Center

The goal comes from the user, relayed by Command Center's session on 2026-12-17:
- WarhammerServitor primarily serves Command Center 40K, keeping a small margin to be used on its
  own and grown by future projects;
- the chat is MCP in Claude (Claude Code or Claude Desktop, on the user's subscription), not a panel
  inside the app;
- rules text may be sent to the provider, and stays out of public repositories.

## 1. Who owns what

| Data | Owner | The Servitor's part |
|---|---|---|
| Datasheets, weapons, abilities, detachments, stratagems, enhancements, rules as data, fidelity | **UWUr** | reads them, adds citations, FAQ and errata |
| Mathhammer: duel, sequence, charge, profile, matrix, plan, `explain` (to come) | **UWUr** | wraps it for Claude |
| Core rules with numbers, rules appendix, FAQ, errata, missions and layouts | **Servitor** (Wahapedia rules pages) | owns it |
| Points with history, rules-text history, `rules_changes` | **Servitor** (Wahapedia export, versioned) | owns it |
| List validation (muster rules 25, 19.01, 24.22) and the text-list importer | **Servitor** | owns it; datasheet facts from UWUr (phase R3) |
| The user's lists, the windows' state, saved work, the meta database | **Command Center** | reads them through the bridge ([command-center-bridge.md](command-center-bridge.md)) |

**One database per fact.** Where UWUr and the Servitor both hold a fact (datasheet names, points),
UWUr is the reference for the structure. The Servitor keeps the points history and runs a
cross-check report instead of serving a second copy.

## 2. What stays of the Wahapedia import

| Import | Decision |
|---|---|
| Rules pages: core rules, appendix, Mission Deck, Event Companion | **Stays.** UWUr doesn't have the text with rule numbers, FAQ and errata. |
| Faction front pages: army rules, FAQ / errata per entry, DP, force dispositions | **Stays** for FAQ, errata, DP and dispositions. The rules' own texts are shown from UWUr. |
| CSV export: datasheets, wargear, abilities, keywords | **Stays internal**, for the validator and the cross-check, until the validator reads UWUr. It leaves the MCP surface: `get_datasheet` becomes a UWUr card. |
| CSV export: points | **Stays.** Points history (`valid_from`), `get_points`, `rules_changes`. |

## 3. Tools for Claude (the MCP surface)

Each group is a module of `servitor/mcp/`. The server stays one stdio process, `servitor-mcp`.

| Group | Tools | Works without the app |
|---|---|---|
| **Rules** | `search_rules`, `get_rule` (core rule by number, with FAQ / errata), `get_rule_image`, `rules_changes` | yes |
| **Cards** | `unit_card` (UWUr datasheet with fidelity, plus points history, FAQ and errata), `detachment_card` (UWUr rules, enhancements and stratagems with CP / phase / turn / duration, plus DP, dispositions and errata), `stratagem_card`; later `search`, `targets`, `datasheets_with` once UWUr has them | yes |
| **Lists** | `validate_army_list` (pasted text, or an app list by name), `get_points` | yes |
| **Engine** | `mathhammer_duel`, `_options`, `_sequence`, `_charge`, `_unit`, `_list_matchup`, `_plan_targets`; `explain` once UWUr lands it. Units can be named as `{list, index}` from the app, as well as by faction and datasheet. | yes (with pasted or named units) |
| **App** | `app_context`, `app_lists`, `auspex_state` (and "explain this result"), `optimizer_results`, `optimizer_plan`, `holomap_game`, `holomap_relations`, `score_sheet`, `cogitator_estimate` | headless for the saved state |
| **Meta** | `meta_factions`, `meta_faction`, `meta_standings`, `meta_archetypes`, `meta_trends`, `meta_lists` | headless |
| **Actions** (phase R7, each confirmed in the app) | `open_auspex`, `show_in_faction_review`, `add_optimizer_test`, `place_unit` | no |

**Server instructions** (the system prompt Claude receives):
- numbers and rules come from tools only, with a citation;
- `fidelity none` means "not modelled by the engine";
- meta figures always come with their sample, and nothing is called "the best" under 30 results;
- every effect comes from a rule or stratagem of the lists;
- for "this" or "here", read `app_context` first.

## 4. Package layout

```
src/servitor/
  sources/            Wahapedia import (unchanged)
  build.py, history.py, db.py, query.py
  army/               roster, validator, text importer (unchanged; datasheet facts from UWUr in R3)
  engine/             the UWUr adapter (today's mathhammer.py: specs, name matching, formatting)
  command_center/     bridge client: discovery, HTTP, errors -> text; a stub server for tests
  mcp/                server.py (instructions, annotations) + rules.py, cards.py, lists.py,
                      engine.py, app.py, meta.py, actions.py
  setup.py            `servitor setup`: Claude Code and Claude Desktop registration
  cli.py
```

**The independent margin:**
- the CLI and the Rules, Cards, Lists and Engine tools need no Command Center;
- the `command_center` package is the only code that knows the app;
- another client could sit beside it, with the same MCP server.

## 5. Phases

| Phase | What | Depends on |
|---|---|---|
| R1 | Contract and plan (these documents). Ad-hoc effects removed from the tools. Commit the UWUr-update work. | the user (commit) |
| R2 | Split `mcp_server.py` into `mcp/` and move `mathhammer.py` to `engine/`, with no behaviour change (tests unchanged) | R1 |
| R3 | Cards from UWUr (`unit_card`, `detachment_card`, `stratagem_card`) with our FAQ, errata and points history; `get_datasheet` retired; the UWUr ↔ Wahapedia cross-check (names, points) as a `servitor check` report | - |
| R4 | Bridge client and the App + Meta tools against a stub server that follows the contract; then against the real app | the app's bridge |
| R5 | Engine tools take app units (`{list, index}`); `auspex_state` + `explain` ("why didn't my +1 apply?") | UWUr `explain` |
| R6 | `servitor setup` (one step for Claude Code and Claude Desktop); the "Ask the Servitor" launch line | - |
| R7 | Actions | R4, the app's confirmation prompt |
| R8 | Validator on UWUr datasheets; app lists validated by name | R3 |
| later | Strategy corpus (roadmap 6), eval set (roadmap 7, plus questions generated from the test lists) | - |

## 6. Constraints

- UWUr's key file (`uwur.key`) is never copied into this repository, never printed and never logged.
  The Servitor uses UWUr's own lookup.
- Rules text goes to the provider in tool results (the user's decision). It stays out of
  repositories: `data/` is git-ignored, and tests use invented fixtures.
- No ad-hoc effects in any tool. Unknown input fields are rejected, not silently ignored.
