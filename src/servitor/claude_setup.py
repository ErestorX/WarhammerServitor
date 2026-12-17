"""One-step setup: register servitor-mcp with Claude Code and Claude Desktop (`servitor setup`),
and the command Command Center's "Ask the Servitor" button runs (`servitor setup --launch`).

Claude Code is set up through its own CLI (`claude mcp add ... --scope user`), so the server
works from any folder. Claude Desktop's config file is merged, never overwritten: other servers
stay, and the previous file is kept as a .bak."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

NAME = "servitor"
PROJECT_DIR = Path(__file__).resolve().parents[2]  # the repository (editable install)


def mcp_command() -> str:
    """The servitor-mcp executable of this environment."""
    found = shutil.which("servitor-mcp")
    if found:
        return found
    exe = Path(sys.executable).parent / ("servitor-mcp.exe" if sys.platform == "win32"
                                         else "servitor-mcp")
    return str(exe)


def servitor_command() -> list[str]:
    """How to run this environment's `servitor` CLI (not on the user's PATH: it lives in the venv)."""
    exe = Path(sys.executable).parent / ("servitor.exe" if sys.platform == "win32" else "servitor")
    return [str(exe)] if exe.exists() else [sys.executable, "-m", "servitor.cli"]


def command_center_file() -> Path:
    """Where Command Center looks for the Servitor: beside its bridge discovery file."""
    from .command_center.client import discovery_path
    return discovery_path().parent / "servitor.json"


def claude_code_command(exe: str) -> list[str]:
    return ["claude", "mcp", "add", NAME, "--scope", "user", "--", exe]


def desktop_config_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "Claude" / "claude_desktop_config.json"


def merged_desktop_config(path: Path, exe: str) -> dict:
    """The config with mcpServers.servitor set; everything else as it was."""
    config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    config.setdefault("mcpServers", {})[NAME] = {"command": exe, "args": []}
    return config


def write_desktop_config(path: Path, config: dict) -> Path | None:
    """Write it, keeping the previous file as .bak; returns the backup's path, if any."""
    backup = None
    if path.exists():
        backup = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return backup


def launch_command(prompt: str) -> list[str]:
    """What "Ask the Servitor" runs: Claude Code in a new terminal, in this project, with the
    app's short context prompt (the Servitor reads the details through app_context)."""
    claude = ["claude", prompt]
    if sys.platform == "win32":
        if shutil.which("wt"):
            return ["wt", "-d", str(PROJECT_DIR), *claude]
        return ["cmd", "/c", "start", "", "/d", str(PROJECT_DIR), *claude]
    if sys.platform == "darwin":
        script = f"cd {json.dumps(str(PROJECT_DIR))} && claude {json.dumps(prompt)}"
        return ["osascript", "-e", f'tell app "Terminal" to do script {json.dumps(script)}']
    return ["x-terminal-emulator", "-e", "sh", "-c",
            f"cd {json.dumps(str(PROJECT_DIR))} && claude {json.dumps(prompt)}"]


def setup(claude_code: bool = True, desktop: bool = True, command_center: bool = True,
          dry_run: bool = False) -> list[str]:
    """Register the server; the report, one line per step."""
    exe = mcp_command()
    report = [f"Servitor MCP server: {exe}"]
    if not Path(exe).exists():
        report.append("  ! not found: run `pip install -e .` in the Servitor's environment first")
        return report
    if claude_code:
        cmd = claude_code_command(exe)
        if dry_run or not shutil.which("claude"):
            why = "would run" if dry_run else "Claude Code's `claude` isn't on PATH; run"
            report.append(f"Claude Code: {why}: {subprocess.list2cmdline(cmd)}")
        else:
            done = subprocess.run(cmd, capture_output=True, text=True)
            out = (done.stdout + done.stderr).strip()
            if done.returncode == 0:
                report.append(f"Claude Code: registered ({NAME}, user scope).")
            elif "already exists" in out:
                report.append(f"Claude Code: already registered ({NAME}). To replace it: "
                              f"claude mcp remove {NAME} --scope user, then run setup again.")
            else:
                report.append(f"Claude Code: failed: {out}")
    if desktop:
        path = desktop_config_path()
        config = merged_desktop_config(path, exe)
        if dry_run:
            report.append(f"Claude Desktop: would set mcpServers.{NAME} in {path}")
        else:
            backup = write_desktop_config(path, config)
            report.append(f"Claude Desktop: mcpServers.{NAME} set in {path}"
                          + (f" (previous file kept as {backup.name})" if backup else "")
                          + "; restart Claude Desktop to load it.")
    if command_center:  # "Ask the Servitor" runs `<command> setup --launch "<prompt>"`
        path, content = command_center_file(), {"command": servitor_command()}
        if dry_run:
            report.append(f"Command Center: would write {path}: {json.dumps(content)}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")
            report.append(f"Command Center: wrote {path}, so \"Ask the Servitor\" finds the Servitor.")
    return report
