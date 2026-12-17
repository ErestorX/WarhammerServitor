"""A stand-in for Command Center's bridge, following docs/command-center-bridge.md, on invented
lists. In-process (``Stub``) or as a headless process (``python bridge_stub.py <discovery file>``,
which writes the discovery file the way the app does)."""

from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ENV = {"as_of": "2026-12-17T10:00:00+09:00", "saved": True}
ARMY = {"view": "orks", "detachments": ["War Horde"],
        "units": [{"datasheet": "Boyz"}, {"datasheet": "Meganobz"}]}
LISTS = {"Test Orks": {"name": "Test Orks", "path": "C:\\lists\\Test Orks.json", "title": "Waaagh",
                       "faction": "Orks", "view": "orks", "detachments": ["War Horde"],
                       "points": 300, "units": 2, "modified": ENV["as_of"], "demo": True}}
REPORT = {"points": 300, "ok": False, "warnings": ["Declared 250 pts, the units cost 300"],
          "units": [{"name": "Boyz", "points": 85, "notes": []},
                    {"name": "Meganobz", "points": 215, "notes": ["2nd copy"]}]}
CONTEXT = {"window": "auspex", "lists": ["Test Orks", "Test Orks"], "phase": "fight",
           "units": [{"list": "Test Orks", "index": 1, "name": "Meganobz", "role": "attacker"},
                     {"list": "Test Orks", "index": 0, "name": "Boyz", "role": "defender"}]}
BA = "/v1/meta/factions/space_marines/blood_angels"  # the client sends %2F, the stub unquotes
SAMPLE = {"n": 400, "games": 1500, "win_rate": 0.52, "margin": 0.025, "relevant": True}
ROUTES = {
    "/v1/auspex": {
        "attacker": {"list": "Test Orks", "index": 1, "name": "Meganobz",
                     "side": {"view": "orks", "unit": {"datasheet": "Meganobz", "counts": {"Meganob": 3}},
                              "stratagems": ["Command Re-Roll"]}},
        "defender": {"list": "Test Orks", "index": 0, "name": "Boyz",
                     "side": {"view": "orks", "unit": {"datasheet": "Boyz"},
                              "state": {"lost": ["Boy#0"]}}},
        "phase": "fight", "conditions": {"flags": ["attacker.charged"]}, "weapons": [],
        "trials": 20000,
        "result": {"damage": 9.5, "kills": 8.1, "points_removed": 69.0, "wounds_fraction": 0.79,
                   "p_wipe": 0.12, "kills_dist": [0.0, 0.5, 0.5],
                   "defender": {"name": "Boyz", "points": 85, "models": 10, "wounds": 12, "notes": []},
                   "pools": [{"id": "Meganobz/Power Klaw", "weapon": "Power Klaw", "count": 3,
                              "attacks": 3, "skill": 4, "S": 10, "T": 5, "AP": -2, "D": 2,
                              "save": "Sv 5+", "lethal": False, "sustained": 0,
                              "applied": ["Waaagh!"],
                              "expected": {"attacks": 9, "hits": 6, "crit_hits": 1.5, "wounds": 5,
                                           "crit_wounds": 0.8, "unsaved": 4.75, "mortal_wounds": 0,
                                           "damage": 9.5, "damage_capped": 9.5, "total": 9.5}}]}},
    "/v1/optimizer/results": {
        "a": "Test Orks", "b": "Test Orks", "total": 40,
        "cells": [{"direction": "ab", "attacker": "Meganobz", "defender": "Boyz", "phase": "fight",
                   "test": {"key": "t1", "label": "Klaws, charged"}, "defender_test": None,
                   "damage": 9.5, "kills": 8.1, "wounds_fraction": 0.79, "p_wipe": 0.12,
                   "points_removed": 69.0, "points_per_100": 32.1}]},
    "/v1/holomap/relations": {
        "relations": [{"to": {"list": "Test Orks", "index": 0, "name": "Boyz", "role": "defender"},
                  "distance": 7.25, "visible": True, "cover": True, "engaged": False,
                  "in_range": {'18"': True}}]},
    "/v1/meta/factions": {"since": None, "status": "3 results, invented", "factions": [
        {"view": "space_marines/blood_angels", "name": "Blood Angels", "n": 400, "lists": 50,
         "share": 0.04, **SAMPLE}]},
    BA: {"view": "space_marines/blood_angels", "name": "Blood Angels", "since": None,
         "sample": SAMPLE},
    BA + "/standings": {"view": "space_marines/blood_angels", "since": None, "rows": [
        {"name": "Wing Assault", "n": 300, "games": 1100, "popularity": 0.75, "win_rate": 0.55,
         "margin": 0.03, "few": False},
        {"name": "Rare Host", "n": 12, "games": 40, "popularity": 0.03, "win_rate": 0.8,
         "margin": 0.12, "few": False}]},
}
LIVE_ONLY = {"/v1/auspex", "/v1/optimizer/results", "/v1/holomap/relations"}


class Stub:
    def __init__(self, mode: str = "app"):
        self.mode, self.token = mode, secrets.token_urlsafe(32)
        self.requests: list[tuple[str, dict]] = []  # (path, query) of the ROUTES answered
        self.actions: dict[str, dict] = {}  # id -> {name, body} posted
        self.decision = "done"  # what the user answers in the app, as GET /v1/actions/{id} says
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code: int, body: dict):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def error(self, code: int, kind: str, message: str, names=None):
                self.send(code, {"error": {"code": kind, "message": message,
                                           **({"names": names} if names else {})}})

            def allowed(self) -> bool:
                port = stub.server.server_address[1]
                if self.headers.get("Origin") or self.headers.get("Host") not in (
                        f"127.0.0.1:{port}", f"localhost:{port}"):
                    self.error(403, "forbidden", "Not for browsers")
                    return False
                if self.headers.get("Authorization") != f"Bearer {stub.token}":
                    self.error(401, "unauthorized", "Wrong token")
                    return False
                return True

            def do_POST(self):
                if not self.allowed():
                    return
                path = urllib.parse.urlparse(self.path).path
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                if stub.mode != "app":
                    return self.error(409, "not_live", "Command Center runs without windows")
                if not path.startswith("/v1/actions/"):
                    return self.error(404, "not_found", f"No endpoint {path}")
                action_id = f"act-{len(stub.actions) + 1}"
                name = path.removeprefix("/v1/actions/")
                stub.actions[action_id] = {"name": name, "body": body}
                self.send(202, {"id": action_id, "status": "pending",
                                "description": f"{name.replace('_', ' ')} (as the app says it)"})

            def do_GET(self):
                if not self.allowed():
                    return
                path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
                if path.startswith("/v1/actions/"):
                    action_id = path.removeprefix("/v1/actions/")
                    if action_id not in stub.actions:
                        return self.error(404, "not_found", f"No action {action_id}")
                    name = stub.actions[action_id]["name"]
                    return self.send(200, {"id": action_id, "kind": name, "status": stub.decision,
                                           "message": "" if stub.decision == "pending" else "ok",
                                           "description": f"{name.replace('_', ' ')} (as the app says it)"})
                if path == "/v1/health":
                    return self.send(200, {"api": 1, "app_version": "dev", "pid": os.getpid(),
                                           "mode": stub.mode, "windows_open": [], **ENV,
                                           "source": "Command Center"})
                if path == "/v1/context":
                    if stub.mode != "app":
                        return self.error(409, "not_live", "Command Center runs without windows")
                    return self.send(200, {**CONTEXT, **ENV, "saved": False, "source": "Armies Auspex"})
                if path == "/v1/lists":
                    return self.send(200, {"lists": list(LISTS.values()), **ENV, "source": "Lists"})
                if path.startswith("/v1/lists/"):
                    name = path.removeprefix("/v1/lists/")
                    if name not in LISTS:
                        return self.error(404, "not_found", f"No list named {name!r}", list(LISTS))
                    return self.send(200, {"name": name, "path": LISTS[name]["path"], "army": ARMY,
                                           "labels": ["Boyz", "Meganobz"], "source_link": "",
                                           "report": REPORT, **ENV, "source": "Lists"})
                if path in LIVE_ONLY and stub.mode != "app":
                    return self.error(409, "not_live", "Command Center runs without windows")
                if path in ROUTES:
                    query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
                    stub.requests.append((path, query))
                    return self.send(200, {**ROUTES[path], **ENV})
                return self.error(404, "not_found", f"No endpoint {path}")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def live(self) -> dict:
        return {"port": self.server.server_address[1], "token": self.token, "pid": os.getpid(),
                "mode": self.mode, "started_at": ENV["as_of"]}

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def discovery(live: dict | None, headless: list[str] | None = None) -> dict:
    return {"api": 1, "app_version": "dev", "user_data": "C:\\user_data", "live": live,
            "headless": headless}


if __name__ == "__main__":  # a headless bridge: writes the discovery file, serves until killed
    path = Path(sys.argv[1])
    stub = Stub("headless")
    found = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**found, "live": stub.live()}), encoding="utf-8")
    threading.Event().wait()
