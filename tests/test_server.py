"""Figures are checked against raw SQL or known planted facts, not against the server's own helpers."""
import asyncio
import json
import re
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from xml.sax.saxutils import quoteattr

import pytest
import sqlglot

from busy_ledger_mcp import BusyError, config, guard, server
from busy_ledger_mcp.backends import (AccessBackend, ComBackend, Db, DemoBackend, SqlServerBackend, WebServiceBackend,
                                      parse_rowset)
from busy_ledger_mcp.books import Library
from busy_ledger_mcp.demo import PLANTED

T = server.TOOLS
ARGS = {
    "search_masters": {"text": "anand"}, "list_masters": {"kind": "account"}, "account_details": {"account": "anand"},
    "item_details": {"item": "fan"}, "account_ledger": {"account": "Anand Traders"}, "monthly_summary": {"group": "Sale"},
    "bank_reconciliation": {"account": "HDFC"}, "get_voucher": {"number": "S/0003"}, "outstanding": {"kind": "receivable"},
    "party_bills": {"party": "Bharat"}, "trade_analysis": {"kind": "sales"}, "invoice_register": {"kind": "sales"},
    "item_ledger": {"item": "LED9"}, "run_select": {"sql": "SELECT Code, Name FROM Master1 WHERE MasterType = 2"},
}


@pytest.fixture(autouse=True)
def demo():
    be = DemoBackend(config.load({"BUSY_MODE": "demo"}))
    server.set_library(Library(be))
    yield be
    server.set_library(None)


def raw(be, sql, fy="2026"):
    return be._dbs[fy].execute(sql).fetchone()[0] or 0


LIVE = "VchCode NOT IN (SELECT VchCode FROM Tran1 WHERE Cancelled=1)"


# ---- figures

def test_ledger_matches_raw(demo):
    r = T["account_ledger"](account="Anand Traders", limit=1000)
    want = raw(demo, "SELECT D1 FROM Folio1 WHERE MasterCode=3101") + raw(demo, f"SELECT SUM(Value1) FROM Tran2 WHERE RecType=1 AND MasterCode1=3101 AND {LIVE}")
    got = r["closing"] * (-1 if r["closing_side"] == "Dr" else 1)
    assert got == pytest.approx(want)
    last = r["rows"][-1]
    assert last["balance"] == pytest.approx(r["closing"]) and last["balance_side"] == r["closing_side"]


def test_part_period_ledger_joins_up():
    a = T["account_ledger"](account="HDFC", to_date="30-09-2026")
    b = T["account_ledger"](account="HDFC", from_date="2026-10-01")
    assert (a["closing"], a["closing_side"]) == (b["opening"], b["opening_side"])


@pytest.mark.parametrize("fy", ["2025", "2026"])
def test_trial_balance_tallies(demo, fy):
    r = T["trial_balance"](level="account", fy=fy)
    t = r["totals"]
    assert t["debit"] == pytest.approx(t["credit"])
    stock = raw(demo, "SELECT SUM(D3) FROM Tran4", fy)
    assert t["closing_credit"] - t["closing_debit"] == pytest.approx(stock)
    assert "opening stock" in r["difference_note"]


@pytest.mark.parametrize("cs", [None, 123456.0])
@pytest.mark.parametrize("on", [None, "2026-08-31"])
def test_balance_sheet_balances_and_agrees_with_pl(cs, on):
    bs = T["balance_sheet"](as_on=on, closing_stock=cs)
    assert "difference" not in bs
    pl = T["profit_and_loss"](to_date=on, closing_stock=cs)
    assert next(v["total"] for k, v in bs["liabilities"].items() if "for the period" in k) == pytest.approx(pl["net_profit"])
    assert ("note" in pl) == (cs is None)


def test_profit_by_hand(demo):
    pl = T["profit_and_loss"](closing_stock=0)
    s = raw(demo, f"SELECT SUM(Value1) FROM Tran2 WHERE RecType=1 AND MasterCode1 IN (3003,3004,3007,3008,3009) AND {LIVE}")
    assert pl["net_profit"] == pytest.approx(s - raw(demo, "SELECT SUM(D3) FROM Tran4"))


def test_part_year_profits_add_up():
    a, b, c = (T["profit_and_loss"](from_date=f, to_date=t)["net_profit"] for f, t in ((None, "2026-09-30"), ("2026-10-01", None), (None, None)))
    assert a + b == pytest.approx(c, abs=0.1)


def test_receivables_tie_to_ledgers(demo):
    r = T["outstanding"](kind="receivable")
    for p in r["rows"]:
        led = p["ledger_balance"] * (1 if p["side"] == "Dr" else -1)
        assert p["bills_pending"] + p["on_account"] == pytest.approx(led)
    pend = raw(demo, f"SELECT -SUM(Value1) FROM Tran3 WHERE MasterCode1 < 3200 AND {LIVE}")
    assert sum(p["bills_pending"] for p in r["rows"]) == pytest.approx(pend)


def test_outstanding_in_the_past_ignores_later_receipts(demo):
    on = "2026-07-31"
    r = T["outstanding"](kind="receivable", as_on=on)
    want = raw(demo, f"SELECT -SUM(t.Value1) FROM Tran3 t LEFT JOIN Tran1 h ON h.VchCode=t.VchCode WHERE t.MasterCode1<3200 AND (h.VchCode IS NULL OR (h.Cancelled=0 AND h.[Date]<='2026-07-31 00:00:00'))")
    assert sum(p["bills_pending"] for p in r["rows"]) == pytest.approx(want)


def test_sales_views_agree(demo):
    want = raw(demo, f"SELECT SUM(Value1) FROM Tran2 WHERE RecType=1 AND MasterCode1=3003 AND {LIVE}")
    for by in ("item", "item_group", "party", "month", "hsn", "godown", "series", "party_and_item", "party_group"):
        assert T["trade_analysis"](kind="sales", by=by)["net_total"] == pytest.approx(want)
    reg = T["invoice_register"](kind="sales")["totals"]
    assert reg["item_value"] == pytest.approx(want)
    assert reg["item_value"] + reg["cgst"] + reg["sgst"] + reg["igst"] == pytest.approx(reg["bill_total"])
    assert T["hsn_summary"]()["total_value"] == pytest.approx(want)


def test_gst_matches_register():
    g = T["gst_summary"](monthly=False)["rows"][0]
    reg = T["invoice_register"](kind="sales")["totals"]
    assert g["output_on_sales"]["CGST"] - g["less_sales_returns"]["CGST"] == pytest.approx(reg["cgst"])


def test_stock(demo):
    r = T["stock_status"](show="all", godown_wise=True)
    for x in r["rows"]:
        want = raw(demo, f"SELECT SUM(D1) FROM Tran4 WHERE MasterCode1={x['code']}") + raw(demo, f"SELECT SUM(Value1) FROM Tran2 WHERE RecType=2 AND MasterCode1={x['code']} AND {LIVE}")
        assert x["closing_qty"] == pytest.approx(want)
        assert sum(x["godowns"].values()) == pytest.approx(want)
        assert T["item_ledger"](item=str(x["code"]))["closing_qty"] == pytest.approx(want)
        assert T["item_ledger"](item=str(x["code"]), from_date="2026-09-01")["closing_qty"] == pytest.approx(want)


def test_stock_openings_fall_back_to_folio1(demo):
    c = demo._dbs["2026"]
    want = T["stock_status"](show="all")["total_value_estimate"]
    c.execute("INSERT INTO Folio1 SELECT MasterCode1, 6, SUM(D1), 0, SUM(D3) FROM Tran4 GROUP BY MasterCode1")
    c.execute("DROP TABLE Tran4")
    server.set_library(Library(demo))
    demo._cols.clear()
    assert T["stock_status"](show="all")["total_value_estimate"] == pytest.approx(want)
    assert T["verify_books"]()["opening_stock_read_from"] == "Folio1"


def test_orders_and_cancelled_are_left_out(demo):
    before = T["stock_status"](show="all")["rows"], T["trial_balance"]()["totals"]
    c = demo._dbs["2026"]
    c.execute("INSERT INTO Tran1 (VchCode, VchType, [Date], VchNo, MasterCode1, VchAmtBaseCur, Cancelled) VALUES (9001,12,'2026-06-01 00:00:00','SO/1',3101,500,0)")
    c.execute("INSERT INTO Tran2 (RecType, VchCode, VchType, [Date], MasterCode1, Value1, Value3) VALUES (2,9001,12,'2026-06-01 00:00:00',4001,-50,-500)")
    server.set_library(Library(demo))
    assert (T["stock_status"](show="all")["rows"], T["trial_balance"]()["totals"]) == before


def test_bank_reco(demo):
    r = T["bank_reconciliation"](account="HDFC")
    cleared = raw(demo, "SELECT D1 FROM Folio1 WHERE MasterCode=3002") + raw(demo, f"SELECT SUM(Value1) FROM Tran2 WHERE RecType=1 AND MasterCode1=3002 AND ClrDate > '2000' AND ClrDate <= '2026-12-20 00:00:00' AND {LIVE}")
    got = r["expected_bank_statement_balance"] * (-1 if r["expected_bank_statement_balance_side"] == "Dr" else 1)
    assert got == pytest.approx(cleared)


def test_cash_flow_explains_movement():
    r = T["cash_flow_by_head"]()

    def sg(k):
        return r[k] * (1 if r[k + "_side"] == "Dr" else -1)
    assert sg("opening") + r["total_received"] - r["total_paid"] == pytest.approx(sg("closing"))


# ---- audit tools find what was planted

def test_planted_findings():
    c = T["cash_over_limit"]()
    assert [r["amount"] for r in c["rows"]] == [PLANTED["cash_payment"]] and c["rows"][0]["vouchers"] == 2
    g = T["voucher_number_gaps"]()["series"][0]
    assert g["missing"] == ["7"]
    assert PLANTED["duplicate_purchase"] in [r["amount"] for r in T["possible_duplicates"]()["rows"]]
    assert [r["party"] for r in T["check_gstins"]()["rows"]] == [PLANTED["bad_gstin"]]
    assert "S/0007" in T["deleted_records"]()["rows"][0]["identity"]
    assert T["unusual_balances"]()["by_problem"]["suspense balance"] == 1
    assert len(T["edited_vouchers"](min_days_after=PLANTED["late_edit_days"])["rows"]) == 1
    assert [r["item"] for r in T["slow_moving_stock"](days=90)["rows"]] == ["Table Lamp"]


def test_carry_forward(demo):
    r = T["check_opening_balances"]()
    assert r["accounts_differing"] == 0 and r["profit_and_loss_account"]
    demo._dbs["2026"].execute("UPDATE Folio1 SET D1 = D1 - 100 WHERE MasterCode = 3001")
    server.set_library(Library(demo))
    r = T["check_opening_balances"]()
    assert [x["account"] for x in r["rows"]] == ["Cash"] and r["rows"][0]["difference"] == pytest.approx(100)
    assert not T["verify_books"]()["ok"]


def test_verify_flags_unbalanced(demo):
    assert T["verify_books"]()["ok"]
    demo._dbs["2026"].execute("UPDATE Tran2 SET Value1 = Value1 - 5 WHERE RecType=1 AND VchCode=2 AND SrNo=1")
    server.set_library(Library(demo))
    v = T["verify_books"]()
    assert v["unbalanced_vouchers"][0]["voucher_code"] == 2


def test_gstin_check_digit():
    # GSTIN printed in the GST council's own published examples
    assert server.gstin_problem("27AAPFU0939F1ZV") is None
    assert server.gstin_problem("27AAPFU0939F1ZX") == "check digit does not match"
    assert server.gstin_problem("ABC") == "wrong format"


# ---- choosing company, year, names, dates

def test_choices():
    with pytest.raises(BusyError, match="4 accounts? match|accounts match"):
        T["account_details"](account="put")
    with pytest.raises(BusyError, match="Years available"):
        T["trial_balance"](fy="2019")
    with pytest.raises(BusyError, match="outside FY"):
        T["trial_balance"](from_date="2024-01-01", to_date="2024-02-01")
    assert T["trial_balance"](fy="2025-26")["fy"] == "2025-26"


def test_several_companies(demo):
    class Two(DemoBackend):
        def companies(self):
            return [Db("COMP0001", 2026, "2026"), Db("COMP0002", 2026, "2025")]
    server.set_library(Library(Two(config.load({"BUSY_MODE": "demo", "BUSY_COMPANY_NAMES": "COMP0002=Shree Agencies"}))))
    with pytest.raises(BusyError, match="say which one"):
        T["trial_balance"]()
    assert T["trial_balance"](company="shree")["company"] == "COMP0002"
    assert T["trial_balance"](company="2")["company"] == "COMP0002"
    server.set_library(Library(Two(config.load({"BUSY_MODE": "demo", "BUSY_ALLOWED_COMPANIES": "COMP0001"}))))
    with pytest.raises(BusyError, match="No company"):
        T["trial_balance"](company="COMP0002")


# ---- nothing but reading

TABLES = {"Master1", "Tran1", "Tran2", "Config", "Folio1"}


@pytest.mark.parametrize("sql", [
    "DELETE FROM Tran1", "UPDATE Tran1 SET VchNo='1'", "SELECT * INTO x FROM Tran1", "SELECT 1; DROP TABLE Tran1",
    "SELECT * FROM Config", "SELECT * FROM [Config]", "SELECT a.C1 FROM (SELECT * FROM Config) AS a",
    "SELECT * FROM Tran1 WHERE VchCode IN (SELECT 1 FROM Config)", "SELECT * FROM sys.sql_logins",
    "SELECT * FROM master.dbo.Tran1", "SELECT * FROM otherdb..Tran1", "EXEC xp_cmdshell 'dir'",
    "SELECT * FROM OPENROWSET('x','y','z')", "SELECT * FROM Tran1 IN 'C:\\other.mdb'",
    r"SELECT * FROM [;DATABASE=C:\other.mdb].Tran1", r"SELECT * FROM [Text;DATABASE=C:\].[secret#txt]",
    "SELECT Shell('calc') FROM Tran1", "SELECT Environ('PATH') FROM Tran1", "SELECT CurrentUser() FROM Tran1",
    "SELECT * FROM Tran1 -- x", "SELECT /* */ * FROM Tran1", "SELECT GSTPortalPassword AS x FROM Tran1",
    "SELECT * FROM Tran1 UNION SELECT * FROM Tran2", "WITH a AS (SELECT 1 AS b) SELECT * FROM a", "SELECT * FROM MSysObjects",
    "TRANSFORM SUM(D1) SELECT 1 FROM Tran2 PIVOT 1", "SELECT * FROM Nope", "SELECT DLookup('C1','Config') FROM Tran1",
    "SELECT Code AS a# FROM Config AS b# , Tran1", "SELECT DB_NAME() FROM Tran1", "SELECT USER_NAME() FROM Tran1", "SELECT @@VERSION FROM Tran1", "SELECT OBJECT_DEFINITION(1) FROM Tran1",
    "SELECT HAS_DBACCESS('x') FROM Tran1", "SELECT SUSER_SNAME() FROM Tran1", "PRAGMA table_info(Tran1)", "",
    "SELECT * FROM Tran1, Config", "SELECT * FROM Tran1 AS Master1 INNER JOIN Config ON 1=1",
])
def test_guard_refuses(sql):
    with pytest.raises(BusyError):
        guard.check_user_sql(sql, TABLES)


@pytest.mark.parametrize("sql", [
    "SELECT TOP 5 VchNo, [Date] FROM Tran1 WHERE [Date] >= #2026-04-01# AND VchType = 9 ORDER BY VchCode DESC",
    "SELECT t.VchNo, m.Name FROM Tran1 AS t INNER JOIN Master1 AS m ON t.MasterCode1 = m.Code WHERE m.Name LIKE '%delete; from Config%'",
    "SELECT MasterCode1, SUM(Value1) AS q FROM Tran2 WHERE RecType = 2 GROUP BY MasterCode1 HAVING SUM(Value1) < 0",
    "SELECT COUNT(*) FROM Tran1 WHERE YEAR([Date]) = 2026;",
    "SELECT MONTH([Date]) AS m, IIF(SUM(Value1) > 0, 1, 0) AS s FROM Tran2 GROUP BY MONTH([Date])",
    "SELECT LEFT(Name, 3), LEN(Name), UPPER(Name), ISNULL(Alias, ''), CAST(Code AS varchar(9)), GETDATE() FROM Master1",
    "SELECT DATEDIFF(day, [Date], GETDATE()), Mid(VchNo, 1, 2), DateSerial(2026, 4, 1), Nz(VchNo, '') FROM Tran1",
    "SELECT Format([Date], 'yyyy-mm'), DATEPART(month, [Date]) FROM Tran1",
])
def test_guard_allows(sql):
    guard.check_user_sql(sql, TABLES)


def test_config_table_never_listed_or_read():
    assert "Config" not in T["list_tables"]()["tables"]
    for f in (lambda: T["list_tables"](table="Config"), lambda: T["run_select"](sql="SELECT * FROM Config")):
        with pytest.raises(BusyError, match="credentials"):
            f()


def test_mask():
    assert guard.mask([{"a": 1, "UserPwd": "x"}]) == [{"a": 1, "UserPwd": "(hidden)"}]


def test_no_tool_changes_the_data(demo):
    before = {y: "\n".join(c.iterdump()) for y, c in demo._dbs.items()}
    for n, f in T.items():
        f(**ARGS.get(n, {}))
    assert before == {y: "\n".join(c.iterdump()) for y, c in demo._dbs.items()}


# ---- the other ways to connect

ACCESS_UNSAFE = re.compile(r"\bCASE\b|\bLIMIT\b|\bWITH\b|\bCOALESCE\b|\bISNULL\(|\bIIF\b|COUNT\(DISTINCT|\|\|", re.I)


def rowset_xml(cols, rows):
    """The XML ADO writes when a recordset is saved, which is what BUSY's web service returns."""
    def kind(i):
        vals = [r[i] for r in rows if r[i] is not None]
        return "int" if vals and all(isinstance(v, int) for v in vals) else "float" if vals and all(isinstance(v, (int, float)) for v in vals) else "string"
    attrs = "".join(f"<s:AttributeType name='c{i}' rs:name={quoteattr(c)} rs:number='{i + 1}'><s:datatype dt:type='{kind(i)}'/></s:AttributeType>" for i, c in enumerate(cols))
    data = "".join("<z:row " + " ".join(f"c{i}={quoteattr(str(v))}" for i, v in enumerate(r) if v is not None) + "/>" for r in rows)
    return ("<xml xmlns:s='uuid:BDC6E3F0-6DA3-11d1-A2A3-00AA00C14882' xmlns:dt='uuid:C2F41010-65B3-11d1-A29F-00AA00C14882' xmlns:rs='urn:schemas-microsoft-com:rowset' xmlns:z='#RowsetSchema'>"
            f"<s:Schema id='RowsetSchema'><s:ElementType name='row'>{attrs}</s:ElementType></s:Schema><rs:data>{data}</rs:data></xml>")


@pytest.fixture
def fake_busy(demo):
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            sql = self.headers["Qry"]
            seen.append(sql)
            ok = (self.headers["SC"], self.headers["UserName"], self.headers["Pwd"]) == ("1", "viewer", "pw")
            self.send_response(200)
            body = b""
            if not ok:
                self.send_header("Result", "F")
                self.send_header("Description", "Invalid user or password pw")
            else:
                sql = re.sub(r"#(\d{4}-\d\d-\d\d)#", r"'\1 00:00:00'", sql)
                sql = re.sub(r"'(20\d\d)(\d\d)(\d\d)'", r"'\1-\2-\3 00:00:00'", sql)
                try:
                    cur = demo._dbs["2026"].execute(sql)
                    body = rowset_xml([d[0] for d in cur.description], cur.fetchall()).replace(" 00:00:00", "T00:00:00").encode()
                    self.send_header("Result", "T")
                except Exception as e:  # noqa: BLE001
                    self.send_header("Result", "F")
                    self.send_header("Description", str(e))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", seen
    srv.shutdown()


@pytest.mark.parametrize("dialect", ["access", "tsql"])
def test_web_service_gives_the_same_answers(fake_busy, dialect):
    url, seen = fake_busy
    skip = {"list_companies", "connection_status", "compare_years", "check_opening_balances", "list_tables"}
    want = {n: json.dumps(server._tidy(f(**ARGS.get(n, {}))), default=server._default).replace(" 00:00:00", "") for n, f in T.items() if n not in skip}
    cfg = config.load({"BUSY_MODE": "webservice", "BUSY_WS_URL": url, "BUSY_WS_USER": "viewer", "BUSY_WS_PASSWORD": "pw", "BUSY_COMPANY": "COMP0001", "BUSY_FY": "2026", "BUSY_WS_DIALECT": dialect})
    server.set_library(Library(WebServiceBackend(cfg)))
    for n in want:
        got = json.dumps(server._tidy(T[n](**ARGS.get(n, {}))), default=server._default).replace("T00:00:00", "")
        assert json.loads(got) == json.loads(want[n]), n
    # Every statement must stay inside what both Access and old SQL Server accept.
    for sql in set(seen):
        assert not ACCESS_UNSAFE.search(sql), sql
        sqlglot.parse_one(re.sub(r"#[\d-]+#", "'x'", sql), read="tsql")
        assert "\n" not in sql


def test_web_service_errors(fake_busy):
    url, _ = fake_busy
    base = {"BUSY_MODE": "webservice", "BUSY_WS_USER": "viewer", "BUSY_WS_PASSWORD": "pwx", "BUSY_FY": "2026"}
    be = WebServiceBackend(config.load({**base, "BUSY_WS_URL": url}))
    with pytest.raises(BusyError, match="Invalid user"):
        be.query(be.companies()[0], "SELECT Code FROM Master1")
    be = WebServiceBackend(config.load({**base, "BUSY_WS_URL": "http://127.0.0.1:1"}))
    with pytest.raises(BusyError, match="did not answer"):
        be.query(be.companies()[0], "SELECT Code FROM Master1")
    with pytest.raises(BusyError):
        parse_rowset("<!DOCTYPE x [<!ENTITY a 'b'>]><x>&a;</x>")


def test_access_and_sql_discovery(tmp_path):
    for p in ("COMP0001/db12025.bds", "COMP0001/db12026.bds", "COMP0001/db.bds", "COMP0002/DB12026.BDS", "Backup/db12026.bds"):
        f = tmp_path / p
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(b"")
    be = AccessBackend(config.load({"BUSY_DATA_DIR": str(tmp_path), "BUSY_DB_PASSWORD": "abc"}))
    assert sorted((d.company, d.fy) for d in be.companies()) == [("COMP0001", 2025), ("COMP0001", 2026), ("COMP0002", 2026)]
    # The newer engine wins when present; otherwise the one every Windows has.
    for have in (["Microsoft Access Driver (*.mdb)"], ["Microsoft Access Driver (*.mdb)", "Microsoft Access Driver (*.mdb, *.accdb)"]):
        be.pyodbc = type("P", (), {"drivers": staticmethod(lambda have=have: have)})
        assert f"DRIVER={{{have[-1]}}}" in be._string("x.bds")
    assert "ReadOnly=1" in be._string("x.bds") and "PWD=abc;" in be._string("x.bds")
    ss = SqlServerBackend(config.load({"BUSY_SQL_SERVER": r"PC\SQL", "BUSY_SQL_USER": "u", "BUSY_SQL_PASSWORD": "p}w;x"}))
    ss._pick_driver = lambda *a: "ODBC Driver 18 for SQL Server"
    assert "PWD={p}}w;x}" in ss._string("db") and "ApplicationIntent=ReadOnly" in ss._string("db")
    ss.query = lambda db, sql, limit=None: [{"name": n} for n in ("BusyComp0021_db12026", "BusyComp0021_db12025", "BusyComp0021", "master")]
    assert [(d.company, d.fy) for d in ss.companies()] == [("COMP0021", 2026), ("COMP0021", 2025)]


def test_com_component_only_reads(demo, tmp_path):
    (tmp_path / "COMP0001").mkdir()
    (tmp_path / "COMP0001" / "db12026.bds").write_bytes(b"")
    calls = []

    class RS:
        def __init__(self, cur):
            self.cols, self.rows = [d[0] for d in cur.description], cur.fetchall()
            self.EOF = not self.rows
            me = self
            self.Fields = type("F", (), {"Count": len(me.cols), "Item": staticmethod(lambda i: type("X", (), {"Name": me.cols[i]}))})

        def GetRows(self, n=None):
            return tuple(zip(*self.rows[:n]))

        def Close(self):
            pass

    class Fi:
        def __getattr__(self, name):
            def call(*a):
                calls.append(name)
                if name == "GetRecordset":
                    return RS(demo._dbs["2026"].execute(re.sub(r"#(\d{4}-\d\d-\d\d)#", r"'\1 00:00:00'", a[0])))
                return True
            return call
    want = T["trial_balance"](level="account")
    be = ComBackend(config.load({"BUSY_MODE": "com", "BUSY_DATA_DIR": str(tmp_path)}))
    be._dispatch = Fi
    server.set_library(Library(be))
    assert T["trial_balance"](level="account") == want
    assert set(calls) <= {"OpenDB", "GetRecordset", "CloseDB"}


# ---- over the MCP protocol itself

def test_over_mcp_stdio():
    import sys

    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def go():
        async with stdio_client(StdioServerParameters(command=sys.executable, args=["-m", "busy_ledger_mcp", "--demo"])) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = (await s.list_tools()).tools
                res = await s.call_tool("trial_balance", {"level": "group"})
                bad = await s.call_tool("account_details", {"account": "nobody"})
                prompts = (await s.list_prompts()).prompts
                return tools, res, bad, prompts
    tools, res, bad, prompts = asyncio.run(go())
    assert len(tools) == len(T) and len(prompts) == 4
    assert all(t.annotations.read_only_hint and not t.annotations.destructive_hint and t.description for t in tools)
    assert json.loads(res.content[0].text)["company"] == "COMP0001"
    assert bad.is_error and "No account matches" in bad.content[0].text
