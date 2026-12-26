"""Not run by pytest. Copies the demo company into a real Access or SQL Server database and checks that every tool gives
the same answers from it. Used by CI:

    python tests/real_databases.py make-access DATA_DIR PASSWORD
    python tests/real_databases.py make-sql "ODBC connection string"
    python tests/real_databases.py compare           (connection from the saved settings or BUSY_* variables)
"""
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from busy_ledger_mcp import BusyError, config, demo, server
from busy_ledger_mcp.backends import DemoBackend, make
from busy_ledger_mcp.books import Library

DATES = {"Date", "DueDate", "ClrDate", "CreationTime", "ModificationTime", "ActionTime", "DeletionTime"}
BITS = {"Cancelled", "DeactiveMaster"}


def tables(con):
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        cols = [(r[1], "DATE" if r[1] in DATES else "BIT" if r[1] in BITS else r[2]) for r in con.execute(f"PRAGMA table_info({t})")]
        rows = []
        for r in con.execute(f"SELECT * FROM {t}"):
            rows.append([(datetime.fromisoformat(v) if v else None) if k == "DATE" else bool(v) if k == "BIT" else v for v, (_, k) in zip(r, cols)])
        yield t, cols, rows


def fill(cur, con, types):
    for t, cols, rows in tables(con):
        cur.execute(f"CREATE TABLE {t} ({', '.join(f'[{c}] {types[k]}' for c, k in cols)})")
        if rows:
            cur.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * len(cols))})", rows)


def make_access(folder, password):
    import pyodbc
    import win32com.client
    d = Path(folder) / "COMP0001"
    d.mkdir(parents=True)
    for fy, con in demo.build().items():
        f = d / f"db1{fy}.bds"
        # Jet 4 format, as BUSY's own files
        win32com.client.Dispatch("ADOX.Catalog").Create(f"Provider=Microsoft.Jet.OLEDB.4.0;Data Source={f};Jet OLEDB:Engine Type=5;Jet OLEDB:Database Password={password};")
        c = pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb)}};DBQ={f};PWD={password};")
        fill(c.cursor(), con, {"INT": "LONG", "REAL": "DOUBLE", "TEXT": "VARCHAR(255)", "DATE": "DATETIME", "BIT": "BIT"})
        c.commit()
        c.close()
        print("made", f, f.stat().st_size)


def make_sql(conn):
    import pyodbc
    c = pyodbc.connect(conn, autocommit=True)
    for fy, con in demo.build().items():
        c.execute(f"CREATE DATABASE BusyComp0001_db1{fy}")
        c.execute(f"USE BusyComp0001_db1{fy}")
        fill(c.cursor(), con, {"INT": "int", "REAL": "float", "TEXT": "nvarchar(255)", "DATE": "datetime", "BIT": "bit"})
        print("made", fy)


def answers():
    from test_server import ARGS
    skip = {"connection_status", "list_tables", "run_select"}
    out = {}
    for n, f in server.TOOLS.items():
        if n in skip:
            continue
        for fy in ("2025", "2026"):
            a = dict(ARGS.get(n, {}))
            if n not in ("list_companies", "compare_years", "check_opening_balances"):
                a["fy"] = fy
            txt = json.dumps(server._tidy(f(**a)), default=server._default, sort_keys=True)
            out[f"{n} {fy}"] = json.loads(re.sub(r"(\d\d:\d\d):\d\d\b", r"\1", txt))
    return out


def compare():
    sys.path.insert(0, str(Path(__file__).parent))
    server.set_library(Library(DemoBackend(config.load({"BUSY_MODE": "demo"}))))
    want = answers()
    cfg = config.load()
    files = sorted(Path(cfg.data_dir).glob("*/*.bds")) if cfg.mode in ("access", "com") else []
    before = [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]
    lib = Library(make(cfg))
    server.set_library(lib)
    got = answers()
    bad = [k for k in want if want[k] != got[k]]
    for k in bad[:5]:
        print("DIFFERS", k, "\n  want", json.dumps(want[k])[:1500], "\n  got ", json.dumps(got[k])[:1500])
    db = lib.open().db
    lit = lib.backend.date(datetime(2026, 9, 1).date())
    n = server.TOOLS["run_select"](sql=f"SELECT COUNT(*) AS n FROM Tran1 WHERE [Date] >= {lit} AND YEAR([Date]) = 2026")["rows"][0]["n"]
    assert n == len(server.TOOLS["list_vouchers"](from_date="2026-09-01", include_cancelled=True, limit=1000)["rows"]), n
    print("driver:", lib.backend._connect(db.handle).getinfo(6), "| tables:", len(lib.backend.tables(db)), "| warnings:", lib.backend.warnings(db))
    for sql in ("DELETE FROM Tran1", "UPDATE Master1 SET Name = 'x'", "CREATE TABLE zz (a INT)"):
        try:
            lib.backend._connect(db.handle).execute(sql)  # straight past our own checks: the database itself must refuse
        except Exception as e:  # noqa: BLE001
            print("database refused:", sql, "->", str(e)[:90])
        else:
            raise SystemExit(f"NOT READ ONLY: {sql} went through")
    assert before == [hashlib.sha256(f.read_bytes()).hexdigest() for f in files], "file changed"
    if cfg.mode == "access":
        cfg.db_password = "wrong"
        try:
            make(cfg).query(db, "SELECT Code FROM Master1")
        except BusyError as e:
            print("wrong password:", e)
    print(f"{len(want) - len(bad)} of {len(want)} answers identical")
    raise SystemExit(bool(bad))


if __name__ == "__main__":
    {"make-access": make_access, "make-sql": make_sql, "compare": compare}[sys.argv[1]](*sys.argv[2:])
