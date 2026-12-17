"""`servitor setup`: Claude Desktop's config merged (never overwritten), dry run, launch line."""

import json

from servitor import claude_setup


def test_desktop_config_is_merged_with_a_backup(tmp_path):
    path = tmp_path / "Claude" / "claude_desktop_config.json"
    assert claude_setup.merged_desktop_config(path, "X:\\servitor-mcp.exe") == {
        "mcpServers": {"servitor": {"command": "X:\\servitor-mcp.exe", "args": []}}}
    path.parent.mkdir()
    path.write_text(json.dumps({"theme": "dark", "mcpServers": {"other": {"command": "o"},
                                                                 "servitor": {"command": "old"}}}))
    config = claude_setup.merged_desktop_config(path, "new")
    backup = claude_setup.write_desktop_config(path, config)
    assert json.loads(path.read_text()) == {"theme": "dark", "mcpServers": {
        "other": {"command": "o"}, "servitor": {"command": "new", "args": []}}}
    assert json.loads(backup.read_text())["mcpServers"]["servitor"] == {"command": "old"}


def test_dry_run_changes_nothing(tmp_path, monkeypatch):
    exe = tmp_path / "servitor-mcp.exe"
    exe.write_text("")
    monkeypatch.setattr(claude_setup, "mcp_command", lambda: str(exe))
    monkeypatch.setattr(claude_setup, "desktop_config_path", lambda: tmp_path / "cfg.json")
    monkeypatch.setenv("CC40K_BRIDGE_FILE", str(tmp_path / "cc" / "servitor_bridge.json"))
    report = claude_setup.setup(dry_run=True)
    assert report[1].startswith("Claude Code: would run: claude mcp add servitor --scope user --")
    assert report[2].startswith("Claude Desktop: would set mcpServers.servitor")
    assert report[3].startswith(f"Command Center: would write {tmp_path / 'cc' / 'servitor.json'}")
    assert not (tmp_path / "cfg.json").exists() and not (tmp_path / "cc").exists()


def test_command_center_finds_the_servitor(tmp_path, monkeypatch):
    monkeypatch.setenv("CC40K_BRIDGE_FILE", str(tmp_path / "cc" / "servitor_bridge.json"))
    report = claude_setup.setup(claude_code=False, desktop=False)
    written = json.loads((tmp_path / "cc" / "servitor.json").read_text())
    assert written == {"command": claude_setup.servitor_command()}
    assert written["command"][0].lower().endswith(("servitor.exe", "servitor", "python.exe"))
    assert report[-1].startswith("Command Center: wrote")


def test_launch_runs_claude_in_the_project_with_the_prompt():
    cmd = claude_setup.launch_command("I'm in the Armies Auspex. Read the app context first.")
    assert cmd[-2:] == ["claude", "I'm in the Armies Auspex. Read the app context first."] \
        or "claude" in cmd[-1]
    assert str(claude_setup.PROJECT_DIR) in " ".join(cmd)
