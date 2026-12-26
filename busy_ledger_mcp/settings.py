"""One settings file shared by Claude and ChatGPT, so passwords are not copied into their config files.

On Windows, passwords are encrypted for the current Windows user (DPAPI).
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from . import BusyError

PREFIX = "dpapi:"


def home() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "busy-ledger-mcp" if base else Path.home() / ".busy-ledger-mcp"


def path(env=None) -> Path:
    return Path((env or os.environ).get("BUSY_SETTINGS") or home() / "settings.json")


def _crypt():
    try:
        import win32crypt
        return win32crypt
    except ImportError:
        return None


def save(values: dict[str, str], where: Path) -> None:
    out, w = {}, _crypt()
    for k, v in values.items():
        if v and "PASSWORD" in k and w:
            v = PREFIX + base64.b64encode(w.CryptProtectData(v.encode("utf-8"), "busy-ledger-mcp", None, None, None, 0)).decode()
        out[k] = v
    where.parent.mkdir(parents=True, exist_ok=True)
    where.write_text(json.dumps(out, indent=2), encoding="utf-8")
    if os.name != "nt":
        where.chmod(0o600)


def read(where: Path) -> dict[str, str]:
    if not where.is_file():
        return {}
    try:
        raw = json.loads(where.read_text(encoding="utf-8-sig"))
        out = {}
        for k, v in raw.items():
            if isinstance(v, str) and v.startswith(PREFIX):
                v = _crypt().CryptUnprotectData(base64.b64decode(v[len(PREFIX):]), None, None, None, 0)[1].decode("utf-8")
            out[k] = str(v)
        return out
    except Exception as e:  # noqa: BLE001 - damaged file, or saved by another Windows user
        raise BusyError(f"The settings file {where} could not be read by this Windows user. Run the installer again.") from e
