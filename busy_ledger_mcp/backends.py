"""Ways to read BUSY. Every backend offers the same three things: companies(), query(), columns().

All built-in SQL is kept to a subset that Access, SQL Server 2008 R2+ and SQLite all accept
(no CASE, IIF, CTE or multi-table joins); the arithmetic happens in Python.
"""

from __future__ import annotations

import os
import re
import sqlite3
import struct
import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import cached_property
from pathlib import Path

from . import BusyError
from .config import Config
from .guard import check_statement

# Tables named in public BUSY integration work. Used where the engine cannot list tables itself.
KNOWN_TABLES = (
    "Master1", "MasterAddressInfo", "MasterSupport", "Folio1", "Tran1", "Tran2", "Tran3", "Tran4",
    "VchOtherInfo", "POSDet", "CheckList", "DeletedInfo", "DeletedMasters", "EventLog",
    "ItemParamDet", "ItemSerialNo", "BRSOpBal", "BillingDet", "TDS",
)


@dataclass(frozen=True)
class Db:
    """One company in one financial year."""
    company: str
    fy: int
    handle: str  # file path or database name


def plain(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return datetime(v.year, v.month, v.day, v.hour, v.minute, v.second)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "(binary)"
    if isinstance(v, str):
        return v.strip().strip("\x00")
    return v


class Backend:
    dialect = "access"

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._lock = threading.RLock()
        self._cols: dict[tuple[str, str], list[str]] = {}

    # --- to implement
    def companies(self) -> list[Db]:
        raise NotImplementedError

    def _run(self, db: Db, sql: str, limit: int | None) -> tuple[list[str], list[tuple]]:
        raise NotImplementedError

    # --- shared
    def query(self, db: Db, sql: str, limit: int | None = None) -> list[dict]:
        check_statement(sql)
        with self._lock:
            cols, rows = self._run(db, sql, limit)
        return [dict(zip(cols, map(plain, r))) for r in rows]

    def columns(self, db: Db, table: str) -> list[str]:
        """Column names, or [] when this BUSY release has no such table."""
        key = (db.handle, table.lower())
        if key not in self._cols:
            if not re.fullmatch(r"\w+", table):
                raise BusyError("Bad table name")
            try:
                with self._lock:
                    cols, _ = self._run(db, f"SELECT * FROM {table} WHERE 1=0", None)
            except BusyError as e:
                if getattr(e, "connection", False):
                    raise
                cols = []
            self._cols[key] = cols
        return self._cols[key]

    def tables(self, db: Db) -> list[str]:
        return [t for t in KNOWN_TABLES if self.columns(db, t)]

    def date(self, d: date) -> str:
        if self.dialect == "access":
            return f"#{d:%Y-%m-%d}#"
        if self.dialect == "tsql":
            return f"'{d:%Y%m%d}'"
        return f"'{d:%Y-%m-%d} 00:00:00'"

    def describe(self) -> dict:
        return {"mode": self.cfg.mode}

    def warnings(self, db: Db) -> list[str]:
        return []


def _conn_error(msg: str) -> BusyError:
    e = BusyError(msg)
    e.connection = True
    return e


# ---------------------------------------------------------------- ODBC (Access and SQL Server)

class _Odbc(Backend):
    def __init__(self, cfg):
        super().__init__(cfg)
        self._conns: dict[str, object] = {}

    @cached_property
    def pyodbc(self):
        try:
            import pyodbc
        except ImportError as e:
            raise _conn_error(f"pyodbc could not be loaded ({e}). On Windows run: pip install pyodbc") from e
        return pyodbc

    def _pick_driver(self, wanted: str, pattern: str, help_: str) -> str:
        have = self.pyodbc.drivers()
        if wanted:
            if wanted not in have:
                raise _conn_error(f"ODBC driver {wanted!r} is not installed. Installed: {', '.join(have) or 'none'}")
            return wanted
        found = sorted((d for d in have if re.search(pattern, d, re.I)),
                       key=lambda d: [int(n) for n in re.findall(r"\d+", d)] or [0])
        if not found:
            raise _conn_error(help_)
        return found[-1]

    def _string(self, handle: str) -> str:
        raise NotImplementedError

    def _connect(self, handle: str):
        if handle not in self._conns:
            try:
                c = self.pyodbc.connect(self._string(handle), autocommit=True, timeout=15, readonly=True)
            except self.pyodbc.Error as e:
                raise _conn_error(self._explain(e)) from e
            self._after_connect(c)
            self._conns[handle] = c
        return self._conns[handle]

    def _after_connect(self, c):
        pass

    def _explain(self, e) -> str:
        return _scrub(str(e.args[-1]), self.cfg)

    def _run(self, db, sql, limit):
        for attempt in (1, 2):
            conn = self._connect(db.handle)
            try:
                cur = conn.cursor()
                cur.execute(sql)
                cols = [d[0] for d in cur.description]
                rows = cur.fetchmany(limit) if limit else cur.fetchall()
                cur.close()
                return cols, rows
            except self.pyodbc.Error as e:
                state = str(e.args[0]) if e.args else ""
                if state.startswith("08") and attempt == 1:  # link dropped: reconnect once
                    self._conns.pop(db.handle, None)
                    continue
                raise BusyError("BUSY's database refused the query: " + _scrub(str(e.args[-1]), self.cfg)) from e

    def tables(self, db):
        with self._lock:
            cur = self._connect(db.handle).cursor()
            names = [r.table_name for r in cur.tables(tableType="TABLE")]
            cur.close()
        return sorted(names)


def _scrub(text: str, cfg: Config) -> str:
    for secret in (cfg.db_password, cfg.sql_password, cfg.ws_password):
        if secret:
            text = text.replace(secret, "***")
    return text


class AccessBackend(_Odbc):
    dialect = "access"

    def companies(self):
        root = self.cfg.data_dir
        if not root:
            raise _conn_error("Set BUSY_DATA_DIR to BUSY's data folder, the one that contains COMP0001 and so on. "
                              "In BUSY it is shown under Company > Set Data Directory.")
        base = Path(root)
        if not base.is_dir():
            raise _conn_error(f"The folder {root} was not found, or this Windows user cannot open it. For a mapped "
                              r"drive such as Z:, try the \\server\share path instead.")
        out = []
        folders = [base] if re.fullmatch(r"comp\w*\d+", base.name, re.I) else [
            p for p in base.iterdir() if p.is_dir() and re.fullmatch(r"comp\w*\d+", p.name, re.I)]
        for folder in folders:
            for f in folder.iterdir():
                m = re.fullmatch(r"db1(\d{4})\.bds", f.name, re.I)
                if m:
                    out.append(Db(folder.name.upper(), int(m[1]), str(f)))
        return out

    def _string(self, handle):
        have = self.pyodbc.drivers()
        # Prefer the newer engine; every Windows also has the older 32-bit one, which reads BUSY's usual format.
        newer = any(re.search(r"access driver.*accdb", d, re.I) for d in have)
        driver = self._pick_driver(
            self.cfg.access_driver, r"access driver.*accdb" if newer else r"^microsoft access driver",
            "The Microsoft Access ODBC driver is missing for this Python. " + ACE_HELP)
        pw = self.cfg.db_password
        if ";" in pw:
            raise _conn_error("BUSY_DB_PASSWORD cannot contain a semicolon.")
        return f"DRIVER={{{driver}}};DBQ={handle};ReadOnly=1;Exclusive=0;" + (f"PWD={pw};" if pw else "")

    def _explain(self, e):
        text = super()._explain(e)
        if "password" in text.lower():
            return ("BUSY's data file did not accept the password. BUSY protects its .bds files with a database "
                    "password (not your BUSY login). Ask BUSY support or your dealer for it and set "
                    "BUSY_DB_PASSWORD.")
        if "unrecognized database format" in text.lower():
            return "BUSY's data file is in a newer Access format than the installed driver can read. " + ACE_HELP
        return "Could not open the BUSY data file: " + text

    def describe(self):
        return {"mode": "access", "data_dir": self.cfg.data_dir}


def _bits() -> int:
    return struct.calcsize("P") * 8


ACE_HELP = (f"Install Microsoft's 'Access Database Engine 2016 Redistributable', {_bits()}-bit version, then try again. "
            "If Office is installed in the other bit version, ask your IT person first.")


class SqlServerBackend(_Odbc):
    dialect = "tsql"

    def _string(self, handle):
        if not self.cfg.sql_server:
            raise _conn_error(r"Set BUSY_SQL_SERVER to the SQL Server BUSY uses, e.g. SERVERPC\SQLEXPRESS")
        driver = self._pick_driver(self.cfg.sql_driver, r"^(odbc driver \d+ for sql server|sql server.*)$",
                                   "No SQL Server ODBC driver found. Install 'ODBC Driver 18 for SQL Server'.")

        def esc(v):
            return "{" + v.replace("}", "}}") + "}"
        s = f"DRIVER={{{driver}}};SERVER={esc(self.cfg.sql_server)};DATABASE={esc(handle)};APP=busy-ledger-mcp;"
        if driver.lower().startswith("odbc driver"):
            # BUSY's local SQL Server normally has a self-signed certificate.
            s += "ApplicationIntent=ReadOnly;TrustServerCertificate=yes;"
        if self.cfg.sql_user:
            return s + f"UID={esc(self.cfg.sql_user)};PWD={esc(self.cfg.sql_password)};"
        return s + "Trusted_Connection=yes;"

    def _after_connect(self, c):
        c.timeout = self.cfg.timeout
        # Do not hold locks that would make BUSY users wait.
        c.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")

    def _explain(self, e):
        return "Could not connect to BUSY's SQL Server: " + super()._explain(e)

    def companies(self):
        rows = self.query(Db("", 0, "master"), "SELECT name FROM sys.databases WHERE state = 0")
        out = []
        for r in rows:
            m = re.fullmatch(r"busy(comp\w*\d+)_db1(\d{4})", r["name"], re.I)
            if m:
                out.append(Db(m[1].upper(), int(m[2]), r["name"]))
        return out

    def warnings(self, db):
        r = self.query(db, "SELECT HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'UPDATE') AS w")
        if r and r[0]["w"]:
            return ["The SQL login in use is able to write. This server never does, but a login with only "
                    "db_datareader is safer. See sql/readonly-login.sql."]
        return []

    def describe(self):
        return {"mode": "sqlserver", "server": self.cfg.sql_server,
                "login": self.cfg.sql_user or "Windows authentication"}


# ---------------------------------------------------------------- BUSY web service (port 981)

_RS = "{urn:schemas-microsoft-com:rowset}"
_S = "{uuid:BDC6E3F0-6DA3-11d1-A2A3-00AA00C14882}"
_DT = "{uuid:C2F41010-65B3-11d1-A29F-00AA00C14882}"
_Z = "{#RowsetSchema}"


def parse_rowset(text: str) -> tuple[list[str], list[tuple]]:
    """ADO 'persisted recordset' XML to columns and rows."""
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise BusyError("Unexpected document type in the web service reply.")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise BusyError("BUSY's web service sent a reply that is not a recordset: " + text[:200]) from e
    fields = []
    for a in root.iter(_S + "AttributeType"):
        dtype = a.find(_S + "datatype")
        kind = (dtype.get(_DT + "type") if dtype is not None else a.get(_DT + "type")) or "string"
        fields.append((a.get("name"), a.get(_RS + "name") or a.get("name"), kind.lower()))
    raw = [r.attrib for r in root.iter(_Z + "row")]
    if not fields and raw:  # no schema section: take names from the data
        fields = [(k, k, "string") for k in dict.fromkeys(k for r in raw for k in r)]

    def conv(v, kind):
        if v is None:
            return None
        if kind in ("int", "i1", "i2", "i4", "i8", "ui1", "ui2", "ui4"):
            return int(float(v))
        if kind in ("float", "r4", "r8", "number", "fixed.14.4", "currency"):
            return float(v)
        if kind == "boolean":
            return v.strip().lower() in ("true", "-1", "1")
        return v  # dates stay text; Book turns them into dates
    return [f[1] for f in fields], [tuple(conv(r.get(k), t) for k, _, t in fields) for r in raw]


class WebServiceBackend(Backend):
    def __init__(self, cfg):
        super().__init__(cfg)
        if cfg.ws_dialect not in ("access", "tsql"):
            raise BusyError("BUSY_WS_DIALECT must be 'access' or 'tsql', whichever edition of BUSY is running.")
        self.dialect = cfg.ws_dialect
        if urllib.parse.urlparse(cfg.ws_url).scheme not in ("http", "https"):
            raise BusyError("BUSY_WS_URL must start with http:// or https://")
        # Never send the BUSY login through a system proxy.
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open

    def companies(self):
        if not self.cfg.fy:
            raise _conn_error("With the web service, set BUSY_FY (e.g. 2026) and BUSY_COMPANY to match the company "
                              "BUSY's web server has open; the service does not report them.")
        return [Db(self.cfg.company or "OPEN-COMPANY", self.cfg.fy, "ws")]

    def _run(self, db, sql, limit):
        headers = {"SC": "1", "Qry": sql, "UserName": self.cfg.ws_user, "Pwd": self.cfg.ws_password}
        try:
            for v in headers.values():
                v.encode("latin-1")
        except UnicodeEncodeError as e:
            raise BusyError("The web service only accepts plain English characters in a query.") from e
        req = urllib.request.Request(self.cfg.ws_url, headers=headers, method="GET")
        try:
            with self._open(req, timeout=self.cfg.timeout) as resp:
                result, why = resp.headers.get("Result"), resp.headers.get("Description")
                body = resp.read()
        except urllib.error.HTTPError as e:
            raise BusyError(f"BUSY's web service answered HTTP {e.code}.") from e
        except OSError as e:
            raise _conn_error(f"BUSY's web service at {self.cfg.ws_url} did not answer. Check that BUSY is running on "
                              f"that PC and the web server port is on (default 981). ({e})") from e
        if (result or "T").strip().upper().startswith("F"):
            raise BusyError("BUSY's web service refused: " + _scrub(why or "no reason given", self.cfg))
        head = body[:4]
        text = body.decode("utf-16" if head[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace").lstrip("\ufeff")
        if not text.strip():
            return [], []
        cols, rows = parse_rowset(text)
        return cols, rows[:limit] if limit else rows

    def warnings(self, db):
        host = urllib.parse.urlparse(self.cfg.ws_url)
        if host.scheme == "http" and host.hostname not in ("localhost", "127.0.0.1", "::1"):
            return ["BUSY's web service sends the login and data unencrypted. Use it only inside your office "
                    "network or a VPN."]
        return []

    def describe(self):
        return {"mode": "webservice", "url": self.cfg.ws_url, "user": self.cfg.ws_user}


# ---------------------------------------------------------------- BUSY's own COM component

class ComBackend(Backend):
    """Reads through GetRecordset of BUSY's integration component. Needs 32-bit Python and BUSY installed.

    Only OpenDB / OpenCSDBForYear, GetRecordset and CloseDB are ever called.
    """

    def __init__(self, cfg):
        super().__init__(cfg)
        self.dialect = "tsql" if cfg.sql_server else "access"
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="busy-com")  # COM objects stay on one thread
        self._fi, self._open_handle = None, None

    def companies(self):
        if not self.cfg.sql_server:
            return AccessBackend.companies(self)
        if not (self.cfg.company and self.cfg.fy):
            raise _conn_error("Set BUSY_COMPANY and BUSY_FY for this connection type.")
        return [Db(self.cfg.company, self.cfg.fy, f"{self.cfg.company}:{self.cfg.fy}")]

    def _run(self, db, sql, limit):
        return self._thread.submit(self._work, db, sql, limit).result()

    def _dispatch(self):
        try:
            import pythoncom
            import win32com.client
        except ImportError as e:
            raise _conn_error("This connection type needs Windows and pywin32: pip install pywin32") from e
        pythoncom.CoInitialize()
        return win32com.client.Dispatch(self.cfg.prog_id)

    def _work(self, db, sql, limit):
        try:
            if self._open_handle != db.handle:
                if self._fi is not None:
                    self._fi.CloseDB()
                    self._open_handle = None
                else:
                    self._fi = self._dispatch()
                c = self.cfg
                if c.sql_server:
                    ok = self._fi.OpenCSDBForYear(c.busy_path, c.sql_server, c.sql_user, c.sql_password, db.company, db.fy)
                else:
                    root = str(Path(db.handle).parent.parent)
                    ok = self._fi.OpenDB(c.busy_path, root, db.company, db.fy)
                if not (ok[0] if isinstance(ok, tuple) else ok):
                    raise _conn_error(f"BUSY refused to open {db.company} for {db.fy}.")
                self._open_handle = db.handle
            rs = self._fi.GetRecordset(sql)
            if isinstance(rs, tuple):
                err = next((x for x in rs[1:] if isinstance(x, str) and x.strip()), "")
                rs = rs[0]
                if rs is None and err:
                    raise BusyError("BUSY refused the query: " + err)
            if rs is None:
                raise BusyError("BUSY returned nothing for the query.")
            cols = [rs.Fields.Item(i).Name for i in range(rs.Fields.Count)]
            rows = []
            if not rs.EOF:
                rows = list(zip(*(rs.GetRows(limit) if limit else rs.GetRows())))
            rs.Close()
            return cols, rows
        except BusyError:
            raise
        except Exception as e:  # noqa: BLE001 - pywin32 raises its own family of errors
            text = _scrub(str(e), self.cfg)
            if self._fi is None:
                raise _conn_error(f"Could not start BUSY's component {self.cfg.prog_id}. It needs BUSY installed on "
                                  f"this PC and 32-bit Python (this one is {_bits()}-bit). ({text})") from e
            raise BusyError("BUSY refused the query: " + text) from e

    def describe(self):
        return {"mode": "com", "component": self.cfg.prog_id}


# ---------------------------------------------------------------- Demo data (SQLite in memory)

class DemoBackend(Backend):
    dialect = "sqlite"

    def __init__(self, cfg):
        super().__init__(cfg)
        from . import demo
        self._dbs: dict[str, sqlite3.Connection] = demo.build()

    def companies(self):
        return [Db("COMP0001", int(y), y) for y in self._dbs]

    def _run(self, db, sql, limit):
        top = re.match(r"\s*select\s+top\s+(\d+)\s", sql, re.I)  # SQLite spells TOP as LIMIT
        if top:
            sql = "SELECT " + sql[top.end():] + f" LIMIT {top[1]}"
        try:
            cur = self._dbs[db.handle].execute(sql)
        except sqlite3.Error as e:
            raise BusyError(f"The demo database refused the query: {e}") from e
        return [d[0] for d in cur.description], (cur.fetchmany(limit) if limit else cur.fetchall())

    def tables(self, db):
        return [r[0] for r in self._dbs[db.handle].execute("SELECT name FROM sqlite_master WHERE type='table'")]


def make(cfg: Config) -> Backend:
    return {"access": AccessBackend, "sqlserver": SqlServerBackend, "webservice": WebServiceBackend,
            "com": ComBackend, "demo": DemoBackend}[cfg.mode](cfg)
