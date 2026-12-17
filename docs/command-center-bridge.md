# The Command Center bridge (API 1)

How the Servitor (`servitor-mcp`, run by Claude Code or Claude Desktop) reads Command Center's
state and asks it to act. Command Center serves; the Servitor is the only client.

Revision 2026-12-18, API 1 (`/v1`): every read endpoint, the four actions, and "Ask the
Servitor" (`servitor setup`, `servitor.json`), as built by Command Center v2.2.0.

Status (2026-12-18):
- **App side:** every read endpoint answers, in Command Center's working tree. Actions come next.
- **Servitor side:** `src/servitor/command_center/` (`client.py`, `views.py`, `tools.py`), tested
  against `tests/bridge_stub.py`, a stub that follows this document, and checked against the real
  headless bridge for saved work and the meta.
- **Where the app's answers differ from the sketches below, the app's shapes win:**
  - Optimizer results: `attacker` and `defender` are unit labels, not indexes; each cell also has
    `defender_test` and `damage`.
  - The live plan is the planner's own report. The Servitor renders it generically, so changes on
    the app's side don't break it.
  - Holomap units carry `role`, plus `lost` in saved games. `relations` takes `role` for a mirror
    match.
  - Meta rows carry `smoothed`, `success`, `copies` and `few`. Every meta answer has `status`.
  - Actions:
    - `open_auspex` takes the attacker's `stratagems`; `weapons` is ignored.
    - `add_optimizer_test` takes `{role?, test: {flags, stratagems, activated, selections,
      distance, phases}}`; the app builds the label.
    - `place_unit` takes `role` for a mirror match.
    - POST and GET both return `description`, the app's own sentence, which the Servitor
      quotes. GET also returns `kind`.
  - Any list file can be named by its absolute path, e.g. UWUr's corpus.

## 1. Principles

- **The app owns its data.** Lists, the windows' state, saved work and the meta database are
  read through the bridge, never by opening the app's files or its PostgreSQL directly. The
  Servitor never duplicates the app's SQL or file formats.
- **UWUr's own JSON for everything UWUr knows.** A list is `ArmyList.to_dict()`, a side
  `Side.to_dict()`, a situation `Conditions.to_dict()`. The Servitor runs the same engine and
  can re-run any duel, `explain` it, or vary it, from exactly what the user sees.
- **Read freely, act only after the user agrees in the app.** Read endpoints are GET. Actions are
  POST, and nothing happens until the user accepts the action in the app.
- **No hand-made effects.** Nothing in the contract carries ad-hoc effects
  (`Side.extra_effects` is always empty). Every effect comes from a rule or stratagem of the lists.

## 2. Discovery

The app writes one file at a fixed place for the user, whatever folder the app is installed in:

```
%LOCALAPPDATA%\CommandCenter40K\servitor_bridge.json      (Windows)
~/Library/Application Support/CommandCenter40K/...        (macOS)
$XDG_STATE_HOME/CommandCenter40K/... (~/.local/state)     (Linux)
```

```json
{
  "api": 1,
  "app_version": "v0.14.0",
  "user_data": "E:\\Developement\\40k App\\user_data",
  "live": {"port": 51234, "token": "<43 url-safe chars>", "pid": 12345, "mode": "app",
           "started_at": "2026-12-17T10:02:00+09:00"},
  "headless": ["E:\\...\\CommandCenter40K.exe", "--bridge-only"]
}
```

- `app_version`: the release tag (`version.txt`), or `"dev"` when run from source.
- `user_data`: the app's real data folder. On macOS it is under
  `~/Library/Application Support/Command Center 40K`.

- The environment variable `CC40K_BRIDGE_FILE` overrides the path. Both sides' tests use it.
- From source, `headless` is `[<venv python>, <app>/main.py, "--bridge-only"]`. The headless
  bridge finds the UWUr key the way the app does (`UWUR_KEY_FILE`, or `user_data/uwur.key`).
- When the app starts, it stops a running headless bridge (SIGTERM to its pid). A headless bridge
  also exits once the file names another pid, or after 10 minutes idle.
- **Why not `user_data/servitor_bridge.json`:** the Servitor runs from another folder (Claude Code's
  or Claude Desktop's) and doesn't know where the app is installed. A fixed per-user path needs no
  configuration. `user_data` is still given, for display only.
- **On start**, the app writes `live`. **On quit**, it rewrites the file with `"live": null` rather
  than deleting it, so the file still says where to find the app.
- `token` is new at each start: `secrets.token_urlsafe(32)`. The folder is the user's own, so
  other users can't read the token.
- `headless`: the command that starts the bridge without windows (section 6). The Servitor runs it
  when `live` is null or stale.
- **Stale file:** `live` is used only if `pid` is alive and `GET /v1/health` answers with the same
  `pid`. Otherwise the app crashed, and the Servitor treats the app as closed.

## 3. Transport and security

- HTTP/1.1 on `127.0.0.1` only (never `0.0.0.0`). JSON, UTF-8. Every path starts with `/v1`.
- Every request carries `Authorization: Bearer <token>`. A missing or wrong token gets `401`.
- **DNS rebinding guard:** a request whose `Host` is not `127.0.0.1:<port>` or `localhost:<port>`
  gets `403`, and so does any request with an `Origin` header. No CORS. The bridge is not for
  browsers.
- One request at a time is enough. The engine already serialises through `engine.lock`.
- Read requests must answer within 10 s. Heavier work (a matchup, a plan) is read from what the app
  already computed, never recomputed by a GET.

### Errors

```json
{"error": {"code": "not_found", "message": "No list named 'Orks 2k'", "names": ["DemOrks", "Kaan EC"]}}
```

| HTTP | code | when |
|---|---|---|
| 400 | `bad_request` | missing or invalid parameter |
| 401 | `unauthorized` | token |
| 404 | `not_found` | unknown list, pair, unit or action. `names` lists the valid ones, so the Servitor can suggest. |
| 409 | `no_state` | nothing to show: the Auspex is empty, no plan computed for this pair yet, no game on the Holomap |
| 409 | `not_live` | a live-window endpoint while running headless |
| 503 | `busy` | the app is computing; `retry_after` seconds |

### Envelope

Every successful read is a JSON object with these fields, plus its own:

```json
{"as_of": "2026-12-17T10:05:31+09:00", "source": "Engagement Optimizer", "saved": false}
```

- `as_of`: when that state last changed, not when it was read.
- `source`: the window or store it comes from. The Servitor cites it ("from your Engagement
  Optimizer results, computed 10:05").
- `saved`: true when read from saved work rather than a live window.

### Names

- **A list** is named by its file stem when the file is in the app's lists folder (`"DemOrks"`).
  Otherwise its name is the file's absolute path: the launcher's Browse... opens lists anywhere,
  such as the test corpus. Errors' `names` give the stems.
- A pair is `a=<list>&b=<list>`, attacker list first, as the Optimizer orders them.
- A unit within a list is its index in `army.units`. Responses also give its display name.

## 4. Read endpoints

### App

| GET | returns |
|---|---|
| `/v1/health` | `{api, app_version, pid, mode: "app"\|"headless", windows_open: [...]}` |
| `/v1/context` | What the user is looking at: `{window, lists, units: [{list, index, name, role}], ...}`. The Servitor reads this first to resolve "this unit" or "my list". See below. |

- `window` is the last app window that had the focus, since the user is in Claude when asking:
  `launcher`, `auspex`, `optimizer`, `optimizer_results`, `holomap`, `score_oracle`, `cogitator`
  or `faction_review`.
- Each window adds its own fields:
  - launcher: its two lists;
  - auspex: `phase` and the two selected units;
  - optimizer: `swing` and the selected units;
  - holomap: the selected token's unit, `board` (layout id) and `boards` (those viewed);
  - faction_review: `faction` (view);
  - cogitator: `pairing`.
- If the user split units in the Auspex, indexes follow the split list, and the names in the
  context are then authoritative.

### Lists

| GET | returns |
|---|---|
| `/v1/lists` | `{lists: [{name, path, title, faction, view, detachments, points, units, modified, demo}]}` |
| `/v1/lists/{name}` | `{name, path, army: ArmyList.to_dict(), labels, source_link, report: {points, ok, warnings, units: [{name, points, notes}]}}`. `labels[i]` is unit i's display name ("Boyz #2"). The name is URL-encoded. |

### Armies Auspex

| GET | returns |
|---|---|
| `/v1/auspex` | See below. `409 no_state` if empty. |

```json
{
  "attacker": {"list": "DemOrks", "index": 1, "side": "<Side.to_dict()>"},
  "defender": {"list": "TestMarines", "index": 3, "side": "<Side.to_dict()>"},
  "conditions": "<Conditions.to_dict()>",
  "weapons": ["Twin Killsaws"],
  "trials": 20000,
  "result": "<summary: damage, kills, points_removed, p_wipe, pools: [{id, weapon, applied}]>"
}
```

`side.state` carries losses when the Auspex shows a damaged unit.

### Engagement Optimizer

| GET | returns |
|---|---|
| `/v1/optimizer/results?a=&b=` | The pair's computed cells (live only: results are not saved). Optional filters: `phase=shooting\|fight`, `attacker=<index>`, `defender=<index>`, `limit=`. Each cell: `{direction, attacker, defender, phase, points_removed, kills, wounds_fraction, p_wipe, test}`, with `test` the attacker's test the cell was computed with (`{key, label}`). |
| `/v1/optimizer/tests?list=` | The list's per-unit tests (`test_plans.json`). Each test has a `key` and a `label`, and holds its weapons, flags, stratagems, optional rules and choices. |
| `/v1/optimizer/plan?a=&b=` | The two-swing army plan (saved in `army_plans.json`). See below. |

Response of `/v1/optimizer/plan`:

```json
{
  "swings": [{
    "swing": "yours",
    "parts": [{"attacks": [{"attacker": 1, "target": 3, "phase": "shooting",
                            "test": {"key": "...", "label": "..."}, "stratagems": ["..."],
                            "removes": 0.0, "p_destroyed": 0.0}],
               "answers": []}],
    "cp": 0,
    "enemy_cp": 0
  }],
  "units": [{"unit": "<list>:<index>", "value": 0.0, "status": "...", "removed": 0.0, "p": 0.0}]
}
```

- `swing` is `"yours"` or `"theirs"`.
- `parts` holds the swing's 1st and 2nd parts. Each attack carries the attacker's test, not a weapon
  list: the weapons are part of the test.

### Field Holomap and Score Oracle

| GET | returns |
|---|---|
| `/v1/holomap/game?a=&b=` | The pairing's three boards. See below. |
| `/v1/holomap/relations?a=&b=&board=<layout_id>&unit=<list>:<index>` | One unit against every other unit on that board. Positions differ per board, so `board` is required. See below. |
| `/v1/holomap/score?a=&b=` | The Score Oracle's sheet: rounds, primaries and secondaries scored, totals. |

Response of `/v1/holomap/game`:

```json
{
  "pairing": {"a_disposition": "...", "b_disposition": "..."},
  "shown": [true, false, false],
  "boards": [{
    "layout_id": "...", "variant": "A", "attacker_edge": "...", "defender_edge": "...",
    "objectives": [{"id": 1, "kind": "...", "x": 22.0, "y": 30.0}],
    "units": [{"list": "DemOrks", "index": 1, "name": "Meganobz", "x": 12.5, "y": 30.0,
               "angle": 0, "reserve": false, "formation": "...", "models_left": 3,
               "strength": 3, "destroyed": false}]
  }],
  "score": {}
}
```

- Three boards at once, layouts A/B/C. `shown` says which are on screen.
- Positions are in inches, with the origin at board corner (0, 0) as the Holomap draws it.
- **Losses are a model count** (`models_left` out of `strength`), not per-model state. The
  Servitor passes them to UWUr as the first models in allocation order and says so.
- **Not tracked yet:** battle round, turn and objective control. They will come as compatible
  additions (`round`, `turn`, `objectives[].controlled_by`).

Each row of `relations`:

```json
{"to": "<list>:<index>", "distance": 8.5, "visible": true, "cover": false, "engaged": false,
 "in_range": {"Kustom Shoota": true, "Rokkit Launcha": true}}
```

- `distance`: base edge to base edge, in inches.
- `visible`: true when any ray reaches any point of the other base. A "partial" value may come later.
- `cover`: the target is in a terrain area.
- `engaged`: edge to edge within 2", the 11th edition's engagement range, as in the Auspex.
- `in_range`: per ranged weapon of the unit.
- Line of sight and distances come from the app, so the Servitor never computes geometry the app
  already knows.

### Disposition Cogitator

| GET | returns |
|---|---|
| `/v1/cogitator/estimate?a=&b=` | The pairing's primary-mission estimates, with the inputs they assume |

### Meta

Each meta result carries its sample: `{n, since, until, sources}`. The Servitor refuses "X is the
best" when `n < 30`, so it needs `n` on every figure, not only on the total.

| GET | returns |
|---|---|
| `/v1/meta/factions?since=` | Per faction: `{view, name, n, win_rate, margin}` |
| `/v1/meta/factions/{view}?since=` | The faction's summary, plus its sample |
| `/v1/meta/factions/{view}/standings?kind=detachments\|dispositions\|combinations\|units&since=` | Ranked rows, each with `n`, `win_rate` and `margin` |
| `/v1/meta/factions/{view}/archetypes?since=` | Archetypes, with their defining units and their sample |
| `/v1/meta/factions/{view}/trends?since=` | Win rate and play rate over time |
| `/v1/meta/factions/{view}/lists?detachment=&disposition=&record=&since=&limit=` | Lists with their event, date, record (W-L-D), detachments, disposition and source link, and the list as `ArmyList` when parsed. No placings: the database has none. For an archetype's lists, use the archetypes endpoint. |

- **Why the meta goes through the bridge:** the PostgreSQL schema stays the app's to change. There is
  one implementation of the meta queries, the app's.
- **Offline:** meta questions start the headless bridge (section 6).

## 5. Actions

Requests ask; the user decides, in the app.

```
POST /v1/actions/open_auspex             {attacker: {list, index}, defender: {list, index},
                                          conditions?, weapons?}
POST /v1/actions/show_in_faction_review  {view, item: {kind: datasheet|stratagem|enhancement|
                                          detachment|rule, name}}
POST /v1/actions/add_optimizer_test      {list, index, test: {label, weapons?, stratagems?,
                                          activated?, selections?}}
POST /v1/actions/place_unit              {a, b, board: <layout_id>, unit: "<list>:<index>",
                                          x, y, angle?}
-> 202 {"id": "act-7", "status": "pending"}

GET /v1/actions/{id}
-> {"id": "act-7", "status": "pending|accepted|declined|done|failed|expired", "message": "..."}
```

- **Confirmation in the app:** the app shows a non-modal prompt describing exactly what will change
  ("The Servitor wants to open the Armies Auspex: Meganobz (DemOrks) → Terminator Squad
  (TestMarines), charged"). Its buttons are Accept and Decline.
- **Expiry:** pending actions expire after 2 minutes.
- **The Servitor waits** up to 60 s, then answers "waiting for you to accept in Command Center",
  and can check again later.
- **Headless:** every action is `409 not_live`.
- **Order:** no action is implemented on either side before the read endpoints work (phase S5).

## 6. When the app isn't running: headless mode

The headless bridge runs the same server without Qt windows. It is started by:
- from source: `python -m command_center bridge` (a subcommand beside `ui` and `fetch`);
- Windows build: `"<app>.exe" --bridge-only`;
- macOS build: the .app's binary with `--bridge-only`.

It:
- it writes `live` with `"mode": "headless"`;
- it starts the meta PostgreSQL like the app does;
- it exits after 10 minutes without requests, or when the app starts. The app then takes over the
  file and can stop the headless process: its pid is in the file.

What it serves:

| Works headless | `409 not_live` |
|---|---|
| `/lists`, `/optimizer/tests`, `/optimizer/plan` (saved `army_plans.json`), `/holomap/game`, `/relations` and `/score` (saved games), `/cogitator/estimate` (saved `estimates.json`), all `/meta` | `/context`, `/auspex`, `/optimizer/results` (results are not saved), actions |

If the app starts saving Optimizer results, headless serves them with `"saved": true`.

**If neither the app nor the headless bridge is available** (no file, or the command fails):
- the Servitor still answers rules, datasheet and mathhammer questions;
- for lists, the user can paste a list;
- app and meta questions are answered with "Command Center isn't running and its bridge couldn't
  start", and the reason.

**Why headless instead of the Servitor reading the files:** the app's formats and the meta
database stay private to the app, and one contract covers both cases.

## 7. Versioning

- `api` is an integer.
- **Compatible changes** (new fields, new endpoints) keep `api: 1`. The Servitor ignores fields it
  doesn't know.
- **Breaking changes** take `/v2` and `api: 2`. The app serves `/v1` for at least one release more.

## 8. Launching the Servitor from the app ("Ask the Servitor")

- **Claude Code** (preferred: it shows tool calls and runs in a terminal). The button opens a
  terminal:

  ```
  wt -d "<WarhammerServitor folder>" claude "<context prompt>"
  ```

  It falls back to `cmd /c start` when Windows Terminal is missing. The context prompt is short and
  generated by the app, e.g.:

  > I'm in Command Center's Armies Auspex: Meganobz (DemOrks) vs Terminator Squad
  > (TestMarines). Read the app context first.

  The Servitor reads `/v1/context` for the details. Large state never goes on the command line.
  `servitor setup --launch "<prompt>"` prints the exact command for this platform: Windows
  Terminal, else `cmd /c start`; Terminal on macOS; `x-terminal-emulator` on Linux.
- **How the app finds the Servitor:** `servitor setup` writes `servitor.json` beside the
  discovery file: `{"command": ["<venv>\\Scripts\\servitor.exe"]}`, or
  `[python, "-m", "servitor.cli"]` when there is no executable. The app runs
  `<command> setup --launch "<prompt>"` and runs the last line it prints, detached. As built in
  the app: a button on the launcher, and Ctrl+Shift+S in every tool window.
- **Claude Desktop:** it has no way to start a chat with a prompt, so the button copies the context
  prompt to the clipboard, opens Claude Desktop, and says "paste in Claude".
- **One-time setup:** `servitor setup` registers the MCP server with Claude Code
  (`claude mcp add servitor --scope user -- <servitor-mcp>`) and with Claude Desktop (it merges
  `mcpServers.servitor` into `claude_desktop_config.json`). If the server isn't registered, the
  button says to run it.
