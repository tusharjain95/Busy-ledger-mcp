"""Set up in one go: find BUSY, test the connection, then add this server to Claude and ChatGPT."""

from __future__ import annotations

import getpass
import json
import os
import re
import shutil
import string
import sys
import time
import tomllib
from pathlib import Path

from . import BusyError, settings

NAME = "busy"


def entry() -> dict:
    return {"command": sys.executable, "args": ["-m", "busy_ledger_mcp"], "env": {"BUSY_SETTINGS": str(settings.path())}}


# ---------------------------------------------------------------- the two apps

def claude_files() -> list[Path]:
    """Where Claude Desktop keeps its settings. The Windows Store style install reads its own private copy."""
    roaming, local = os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")
    out = [Path(roaming) / "Claude"] if roaming else [Path.home() / ".config" / "Claude"]
    if local:
        for p in sorted((Path(local) / "Packages").glob("*Claude_*")):
            out.append(p / "LocalCache" / "Roaming" / "Claude")
    return [d / "claude_desktop_config.json" for d in out]


def chatgpt_file() -> Path:
    """The ChatGPT desktop app shares this file with Codex."""
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_name(f"{path.name}.{time.strftime('%Y%m%d-%H%M%S')}.bak"))
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def edit_claude(path: Path, server: dict | None) -> bool:
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    try:
        data = json.loads(text) if text.strip() else {}
        servers = data.setdefault("mcpServers", {})
        servers.get  # noqa: B018 - must be an object
    except (ValueError, AttributeError) as e:
        raise BusyError(f"{path} is not valid JSON, so it was left untouched. Fix it, then run this again. ({e})") from e
    before = json.dumps(data)
    if server:
        servers[NAME] = server
    else:
        servers.pop(NAME, None)
    if json.dumps(data) == before:
        return False
    _write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return True


def _toml(v: str) -> str:
    # JSON string escapes are valid in TOML basic strings.
    return json.dumps(v, ensure_ascii=True)


def edit_chatgpt(path: Path, server: dict | None) -> bool:
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    try:
        old = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise BusyError(f"{path} is not valid TOML, so it was left untouched. Fix it, then run this again. ({e})") from e
    keep, skipping = [], False
    for line in text.splitlines():
        head = re.match(r"\s*\[+\s*([^\]]+?)\s*\]", line)
        if head:
            skipping = re.sub(r"[\s\"']", "", head[1]).split(".")[:2] == ["mcp_servers", NAME]
        if not skipping:
            keep.append(line)
    new = "\n".join(keep).rstrip()
    if server:
        new += ("\n\n" if new else "") + "\n".join([
            f"[mcp_servers.{NAME}]", f"command = {_toml(server['command'])}",
            f"args = [{', '.join(map(_toml, server['args']))}]", "startup_timeout_sec = 60", "tool_timeout_sec = 120", "",
            f"[mcp_servers.{NAME}.env]", *(f"{k} = {_toml(v)}" for k, v in server["env"].items())])
    new = new + "\n" if new else ""
    # Prove that only our own entry changed before touching the file.
    got = tomllib.loads(new)
    if server and got["mcp_servers"][NAME]["env"] != server["env"]:
        raise BusyError(f"{path} could not be updated safely, so it was left untouched.")
    for d in (old, got):
        d.get("mcp_servers", {}).pop(NAME, None)
        if not d.get("mcp_servers", True):
            d.pop("mcp_servers")
    if old != got:
        raise BusyError(f"{path} could not be updated safely, so it was left untouched.")
    if new == text:
        return False
    _write(path, new)
    return True


def connect_apps(server: dict | None) -> bool:
    ok = True
    word = "Added to" if server else "Removed from"
    for label, files, edit in (("Claude", claude_files(), edit_claude), ("ChatGPT", [chatgpt_file()], edit_chatgpt)):
        try:
            for f in files:
                if server or f.exists():
                    edit(f, server)
            print(f"  {word} {label}.")
        except (BusyError, OSError) as e:
            ok = False
            print(f"  {label} was NOT changed: {e}")
    return ok


# ---------------------------------------------------------------- finding BUSY

def _has_data(folder: Path) -> bool:
    try:
        return any(re.fullmatch(r"comp\w*\d+", c.name, re.I) and any(re.fullmatch(r"db1\d{4}\.bds", f.name, re.I) for f in c.iterdir())
                   for c in folder.iterdir() if c.is_dir())
    except OSError:
        return False


def find_data(roots: list[Path] | None = None) -> list[Path]:
    """Folders holding COMP0001 and so on: any folder with 'busy' in its name near the top of a drive, and one level in."""
    if roots is None:
        roots = [Path(f"{d}:\\") for d in string.ascii_uppercase if os.path.isdir(f"{d}:\\")] if os.name == "nt" else []
        roots += [Path(p) for p in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")) if p]
    out: list[Path] = []
    for r in roots:
        try:
            near = [r] + [p for p in r.iterdir() if p.is_dir() and re.search(r"busy|^data$", p.name, re.I)]
        except OSError:
            continue
        for p in near:
            try:
                inner = [c for c in p.iterdir() if c.is_dir()] if p != r else []
            except OSError:
                inner = []
            out += [c for c in [p, *inner] if _has_data(c)]
    return list(dict.fromkeys(out))


def find_component() -> str | None:
    """Newest BUSY integration component registered on this PC (32-bit)."""
    try:
        import winreg
    except ImportError:
        return None
    best = None
    for n in range(30, 13, -1):
        pid = f"Busy2L{n}.CFixedInterface"
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, pid))
            best = pid
            break
        except OSError:
            continue
    return best


# ---------------------------------------------------------------- the conversation

def _ask(q: str, default: str = "") -> str:
    v = input(f"{q}{f' [{default}]' if default else ''}: ").strip().strip('"')
    return v or default


def _choices() -> dict[str, str]:
    """Ask for the connection details."""
    print("\nHow is BUSY's data kept?\n  1  In BUSY data files on this PC or a shared folder (most common)\n"
          "  2  In SQL Server (client-server edition)\n  3  I only want to try it with made-up data")
    kind = _ask("Type 1, 2 or 3", "1")
    if kind == "3":
        return {"BUSY_MODE": "demo"}
    if kind == "2":
        v = {"BUSY_MODE": "sqlserver", "BUSY_SQL_SERVER": _ask(r"SQL Server name, e.g. SERVERPC\SQLEXPRESS")}
        user = _ask("SQL login (leave blank to use your Windows login)")
        if user:
            v |= {"BUSY_SQL_USER": user, "BUSY_SQL_PASSWORD": getpass.getpass("SQL password (nothing shows while you type): ")}
        return v
    print("\nLooking for BUSY's data ...")
    found = find_data()
    for i, p in enumerate(found, 1):
        print(f"  {i}  {p}")
    if not found:
        print("  Not found by itself. In BUSY, Company > Set Data Directory shows the folder.")
    pick = _ask("Type a number, or the full folder path" if found else "Full path of the data folder", "1" if found else "")
    folder = str(found[int(pick) - 1]) if pick.isdigit() and 0 < int(pick) <= len(found) else pick
    v = {"BUSY_MODE": "access", "BUSY_DATA_DIR": folder}
    print("\nBUSY's data files have their own password. It is not your BUSY login; your BUSY dealer or support can tell you.")
    v["BUSY_DB_PASSWORD"] = getpass.getpass("Data file password (nothing shows while you type; press Enter if you do not have it): ")
    comp = find_component()
    if not v["BUSY_DB_PASSWORD"] and comp:
        print("\nBUSY is installed on this PC, so its own component can read the data without that password.")
        if _ask("Try that? (y/n)", "y").lower().startswith("y"):
            v = {"BUSY_MODE": "com", "BUSY_DATA_DIR": folder, "BUSY_PROG_ID": comp,
                 "BUSY_PATH": _ask("Folder where BUSY is installed", str(Path(folder).parent))}
    return v


def _from_env() -> dict[str, str]:
    v = {k: x for k, x in os.environ.items() if k.startswith("BUSY_") and k != "BUSY_SETTINGS" and x}
    if not v:
        found = find_data()
        if not found:
            raise BusyError("BUSY's data folder was not found. Set BUSY_DATA_DIR, or run setup without --yes.")
        v = {"BUSY_DATA_DIR": str(found[0])}
    return v


def test(values: dict[str, str]) -> None:
    """Open BUSY with these settings and read something, or raise BusyError."""
    from . import config
    from .backends import make
    from .books import Library
    lib = Library(make(config.load(values)))
    dbs = lib.all()
    if not dbs:
        raise BusyError("No BUSY companies were found there.")
    newest = max(dbs, key=lambda d: d.fy)
    b = lib.open(newest.company, newest.fy)
    accounts = len(b.of_type(2))
    if not accounts:
        raise BusyError(f"{newest.company} opened, but no accounts were found in it.")
    print(f"  Connected. {len({d.company for d in dbs})} companies found. {newest.company} for {b.label} has {accounts} accounts, "
          f"last voucher {b.last_date():%d-%m-%Y}.")


def setup(ask: bool = True, demo: bool = False) -> int:
    where = settings.path()
    values: dict[str, str] | None = {"BUSY_MODE": "demo"} if demo else None
    if values is None and ask:
        try:
            saved = settings.read(where)
        except BusyError:
            saved = {}
        if saved and _ask("\nSettings from last time were found. Keep them? (y/n)", "y").lower().startswith("y"):
            values = saved
    while True:
        try:
            v = values or (_choices() if ask else _from_env())
            print("\nTesting the connection to BUSY ...")
            test(v)
            break
        except BusyError as e:
            print(f"\n  That did not work: {e}")
            if not ask or not _ask("\nTry again? (y/n)", "y").lower().startswith("y"):
                print("\nNothing was added to Claude or ChatGPT.")
                return 1
            values = None
    settings.save(v, where)
    print("\nAdding BUSY to your apps ...")
    ok = connect_apps(entry())
    print("\nReady. Now close Claude and ChatGPT fully (right-click their icons near the clock, Quit) and open them again."
          "\nThen ask:  Use BUSY to list my companies"
          "\n\nBefore relying on figures, ask:  Run verify_books and show the totals  - and compare them with BUSY's trial balance.")
    return 0 if ok else 1


def remove() -> int:
    ok = connect_apps(None)
    settings.path().unlink(missing_ok=True)
    print("  Saved settings deleted. BUSY itself was never changed.")
    return 0 if ok else 1
