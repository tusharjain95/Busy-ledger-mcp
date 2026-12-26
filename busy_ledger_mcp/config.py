"""Settings, all from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from . import BusyError, settings

MODES = ("access", "sqlserver", "webservice", "com", "demo")


@dataclass
class Config:
    mode: str = "access"
    company: str = ""                 # default company code, e.g. COMP0001
    fy: int | None = None             # default FY start year, e.g. 2026
    aliases: dict[str, str] = field(default_factory=dict)  # COMP0001 -> friendly name
    allowed: tuple[str, ...] = ()     # if set, only these companies are visible
    # Access edition
    data_dir: str = ""
    db_password: str = ""
    access_driver: str = ""
    # SQL Server edition
    sql_server: str = ""
    sql_user: str = ""
    sql_password: str = ""
    sql_driver: str = ""
    # BUSY web service
    ws_url: str = "http://localhost:981"
    ws_user: str = ""
    ws_password: str = ""
    ws_dialect: str = "access"        # which edition sits behind the web service
    # BUSY's COM component
    busy_path: str = r"C:\BusyWin"
    prog_id: str = "Busy2L21.CFixedInterface"
    # Behaviour
    nonposting: tuple[int, ...] = (12, 13)  # sales / purchase orders
    timeout: int = 60
    cache_seconds: int = 60


def _ints(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in text.replace(";", ",").split(",") if x.strip())
    except ValueError as e:
        raise BusyError(f"Expected comma separated numbers, got {text!r}") from e


def load(env=None) -> Config:
    # Real environment variables win over the settings file written by the installer.
    e = {**settings.read(settings.path()), **{k: v for k, v in os.environ.items() if v}} if env is None else env

    def g(key: str, default: str = "") -> str:
        return (e.get("BUSY_" + key) or default).strip()

    mode = g("MODE").lower()
    if not mode:
        mode = "sqlserver" if g("SQL_SERVER") else "access"
    if mode not in MODES:
        raise BusyError(f"BUSY_MODE must be one of {', '.join(MODES)}, not {mode!r}")
    aliases = {}
    for part in g("COMPANY_NAMES").split(";"):
        if "=" in part:
            code, name = part.split("=", 1)
            aliases[code.strip().upper()] = name.strip()
    fy = g("FY")
    if fy and not (fy.isdigit() and len(fy) == 4):
        raise BusyError("BUSY_FY must be the year the financial year starts in, e.g. 2026 for FY 2026-27")
    d = Config()
    try:
        timeout, cache = int(g("TIMEOUT", "60")), int(g("CACHE_SECONDS", "60"))
    except ValueError as err:
        raise BusyError("BUSY_TIMEOUT and BUSY_CACHE_SECONDS must be whole numbers") from err
    return Config(
        mode=mode, company=g("COMPANY").upper(), fy=int(fy) if fy else None, aliases=aliases,
        allowed=tuple(x.strip().upper() for x in g("ALLOWED_COMPANIES").split(",") if x.strip()),
        data_dir=g("DATA_DIR"), db_password=e.get("BUSY_DB_PASSWORD") or "", access_driver=g("ACCESS_DRIVER"),
        sql_server=g("SQL_SERVER"), sql_user=g("SQL_USER"), sql_password=e.get("BUSY_SQL_PASSWORD") or "",
        sql_driver=g("SQL_DRIVER"),
        ws_url=g("WS_URL", d.ws_url), ws_user=g("WS_USER"), ws_password=e.get("BUSY_WS_PASSWORD") or "",
        ws_dialect=g("WS_DIALECT", d.ws_dialect).lower(),
        busy_path=g("PATH", d.busy_path), prog_id=g("PROG_ID", d.prog_id),
        nonposting=_ints(g("NONPOSTING_TYPES", "12,13")), timeout=timeout, cache_seconds=cache,
    )
