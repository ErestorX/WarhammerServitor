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


class Stub:
    def __init__(self, mode: str = "app"):
        self.mode, self.token = mode, secrets.token_urlsafe(32)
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

            def do_GET(self):
                port = stub.server.server_address[1]
                if self.headers.get("Origin") or self.headers.get("Host") not in (
                        f"127.0.0.1:{port}", f"localhost:{port}"):
                    return self.error(403, "forbidden", "Not for browsers")
                if self.headers.get("Authorization") != f"Bearer {stub.token}":
                    return self.error(401, "unauthorized", "Wrong token")
                path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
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
