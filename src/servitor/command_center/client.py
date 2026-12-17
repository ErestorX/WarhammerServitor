"""The bridge client: discovery file, liveness check, HTTP + bearer token, errors.

The app writes a discovery file at a fixed place per user (CC40K_BRIDGE_FILE overrides it):
``live`` gives the running bridge's port and token, ``headless`` the command starting a bridge
without windows, used for saved work and the meta when the app is closed."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = 1
START_TIMEOUT = 45.0  # the headless bridge loads UWUr before it answers


class BridgeError(Exception):
    """An error answered by the bridge: {"error": {"code", "message", "names"?}}."""

    def __init__(self, code: str, message: str, names: list[str] | None = None):
        super().__init__(message)
        self.code, self.names = code, names or []

    def __str__(self) -> str:
        text = self.args[0].rstrip(".") + "."
        if self.code == "not_live":
            text = f"This needs Command Center open: {text}"
        if self.names:
            text += f" Valid names: {', '.join(self.names)}."
        return text


class BridgeUnavailable(Exception):
    """No bridge to talk to: the app isn't installed, isn't running, or its bridge failed."""


def discovery_path() -> Path:
    if os.environ.get("CC40K_BRIDGE_FILE"):
        return Path(os.environ["CC40K_BRIDGE_FILE"])
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return base / "CommandCenter40K" / "servitor_bridge.json"


def _read_discovery() -> dict | None:
    try:
        return json.loads(discovery_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _request(live: dict, method: str, path: str, params: dict | None = None,
             body: dict | None = None, timeout: float = 15.0) -> dict:
    query = {k: v for k, v in (params or {}).items() if v is not None}
    url = f"http://127.0.0.1:{live['port']}/v{API}{path}"
    if query:
        url += "?" + urllib.parse.urlencode(query)
    req = urllib.request.Request(url, method=method, headers={
        "Authorization": f"Bearer {live['token']}", "Content-Type": "application/json"},
        data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        try:
            err = json.load(e)["error"]
        except (ValueError, KeyError, TypeError):
            raise BridgeError("http", f"Command Center answered HTTP {e.code}") from None
        raise BridgeError(err.get("code", "error"), err.get("message", ""),
                          err.get("names")) from None


def _alive(live: dict | None) -> bool:
    """The bridge the file names answers, and is the process the file names (not a stale file
    whose port another program reused)."""
    if not live or not live.get("port") or not live.get("token"):
        return False
    try:
        return _request(live, "GET", "/health", timeout=3).get("pid") == live.get("pid")
    except (OSError, BridgeError):
        return False


def _start_headless(argv: list[str]) -> dict:
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL, "close_fds": True}
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    try:
        proc = subprocess.Popen(argv, **kw)
    except OSError as e:
        raise BridgeUnavailable(f"Command Center's bridge couldn't start: {e}") from None
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        live = (_read_discovery() or {}).get("live")
        if _alive(live):
            return live
        if proc.poll() is not None:
            raise BridgeUnavailable(f"Command Center's bridge exited at start "
                                    f"(code {proc.returncode}).")
        time.sleep(0.5)
    raise BridgeUnavailable(f"Command Center's bridge didn't answer within {START_TIMEOUT:.0f} s.")


def connect(start: bool = True) -> dict:
    """The live bridge's {port, token, pid, mode}. With start, a headless bridge is started when
    the app isn't running. BridgeUnavailable says why there is none."""
    found = _read_discovery()
    if found is None:
        raise BridgeUnavailable(f"Command Center isn't set up on this computer (no "
                                f"{discovery_path()}): only rules, datasheets, pasted lists "
                                f"and mathhammer are available.")
    if found.get("api") != API:
        raise BridgeUnavailable(f"Command Center speaks bridge API {found.get('api')}, the "
                                f"Servitor {API}: update the older of the two.")
    if _alive(found.get("live")):
        return found["live"]
    if not start or not found.get("headless"):
        raise BridgeUnavailable("Command Center isn't running.")
    return _start_headless(found["headless"])


def get(path: str, start: bool = True, **params) -> dict:
    return _request(connect(start), "GET", path, params)


ACTION_WAIT = 60.0  # seconds the Servitor waits for the user to accept or decline in the app
ACTION_POLL = 1.0
DONE = ("accepted", "declined", "done", "failed", "expired")


def act(name: str, body: dict) -> dict:
    """Ask the app to do something: it asks the user, who accepts or declines in the app. Waits
    up to ACTION_WAIT for an answer; the last {id, status, message} either way. Needs the app."""
    live = connect(start=False)
    action = _request(live, "POST", f"/actions/{name}", body=body)
    return wait(action["id"], action, live)


def wait(action_id: str, last: dict | None = None, live: dict | None = None) -> dict:
    live = live or connect(start=False)
    last = last or {"id": action_id, "status": "pending"}
    deadline = time.monotonic() + ACTION_WAIT
    while last.get("status") not in DONE and time.monotonic() < deadline:
        time.sleep(ACTION_POLL)
        last = _request(live, "GET", f"/actions/{urllib.parse.quote(action_id, safe='')}")
    return last
