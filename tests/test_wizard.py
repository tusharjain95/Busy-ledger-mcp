import json
import tomllib

import pytest

from busy_ledger_mcp import BusyError, settings, wizard
from busy_ledger_mcp.__main__ import main


@pytest.fixture
def pc(tmp_path, monkeypatch):
    for k, v in {"APPDATA": "Roaming", "LOCALAPPDATA": "Local", "CODEX_HOME": "codex"}.items():
        monkeypatch.setenv(k, str(tmp_path / v))
    for k in ("BUSY_MODE", "BUSY_SETTINGS", "BUSY_DATA_DIR"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "Local/Packages/Claude_pzs8sxrjxfjjc").mkdir(parents=True)
    return tmp_path


def test_setup_and_remove_keep_everything_else(pc, capsys):
    claude = pc / "Roaming/Claude/claude_desktop_config.json"
    claude.parent.mkdir(parents=True)
    claude.write_text('\ufeff{"theme":"dark","mcpServers":{"other":{"command":"x"}}}', encoding="utf-8")
    toml = pc / "codex/config.toml"
    toml.parent.mkdir()
    before = 'model = "abc" # keep me\n\n[mcp_servers.other]\ncommand = "y"\n\n[mcp_servers.busy]\ncommand = "old"\n[mcp_servers.busy.env]\nA = "1"\n\n[tools]\nweb = true\n'
    toml.write_text(before)
    for _ in range(2):  # running it again must not pile up
        assert main(["setup", "--demo"]) == 0
        packaged = pc / "Local/Packages/Claude_pzs8sxrjxfjjc/LocalCache/Roaming/Claude/claude_desktop_config.json"
        for f in (claude, packaged):
            assert json.loads(f.read_text())["mcpServers"]["busy"] == wizard.entry()
        d = tomllib.loads(toml.read_text())
        assert d["mcp_servers"]["busy"]["env"] == wizard.entry()["env"] and d["tools"] == {"web": True}
        assert "# keep me" in toml.read_text() and toml.read_text().count("[mcp_servers.busy]") == 1
    assert list(claude.parent.glob("*.bak")) and list(toml.parent.glob("*.bak"))
    assert settings.read(settings.path()) == {"BUSY_MODE": "demo"}
    assert main(["remove"]) == 0
    assert json.loads(claude.read_text()) == {"theme": "dark", "mcpServers": {"other": {"command": "x"}}}
    assert "busy" not in toml.read_text() and not settings.path().exists()


@pytest.mark.parametrize("bad", ["{oops", '{"mcpServers": []}'])
def test_broken_config_is_left_alone(pc, bad):
    f = pc / "Roaming/Claude/claude_desktop_config.json"
    f.parent.mkdir(parents=True)
    f.write_text(bad)
    assert main(["setup", "--demo"]) == 1
    assert f.read_text() == bad
    t = pc / "codex/config.toml"
    t.write_text("mcp_servers = 3\n")
    with pytest.raises(Exception):
        wizard.edit_chatgpt(t, wizard.entry())
    assert t.read_text() == "mcp_servers = 3\n"


def test_failed_connection_changes_nothing(pc, monkeypatch):
    monkeypatch.setenv("BUSY_DATA_DIR", str(pc / "nowhere"))
    assert main(["setup", "--yes"]) == 1
    assert not (pc / "codex").exists() and not settings.path().exists()


def test_guided_questions(pc, monkeypatch):
    answers = iter(["1", "/no/such/folder", "y", "3"])
    monkeypatch.setattr("builtins.input", lambda q="": next(answers))
    monkeypatch.setattr(wizard, "find_data", lambda: [])
    monkeypatch.setattr(wizard, "find_component", lambda: None)
    monkeypatch.setattr(wizard.getpass, "getpass", lambda q="": "secret")
    assert main(["setup"]) == 0
    assert settings.read(settings.path())["BUSY_MODE"] == "demo"


def test_find_data(tmp_path):
    for p in ("BusyWin/DATA/COMP0001/db12026.bds", "Busy21/COMP0003/db12025.bds", "Other/COMP0001/db12026.bds"):
        f = tmp_path / p
        f.parent.mkdir(parents=True)
        f.write_bytes(b"")
    assert {p.relative_to(tmp_path).as_posix() for p in wizard.find_data([tmp_path])} == {"BusyWin/DATA", "Busy21"}


def test_password_not_in_app_configs(pc):
    settings.save({"BUSY_DB_PASSWORD": "S3cret"}, settings.path())
    wizard.connect_apps(wizard.entry())
    for f in pc.rglob("*"):
        if f.is_file() and f != settings.path():
            assert "S3cret" not in f.read_text()
    assert settings.read(settings.path())["BUSY_DB_PASSWORD"] == "S3cret"
    if settings._crypt():
        assert "S3cret" not in settings.path().read_text()


def test_unreadable_settings(pc):
    settings.path().parent.mkdir(parents=True, exist_ok=True)
    settings.path().write_text("junk")
    with pytest.raises(BusyError, match="installer again"):
        settings.read(settings.path())
