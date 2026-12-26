"""An invented trading company over two financial years, in BUSY's table layout (SQLite, in memory).

Everything here is made up. The books balance, and a few mistakes are planted on purpose so the audit tools
have something to find: see PLANTED.
"""

from __future__ import annotations

import random
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta

PLANTED = {
    "gap_number": "S/0007", "cash_payment": 18000, "duplicate_purchase": 23600, "bad_gstin": "Meena Stores",
    "deleted": "S/0007", "suspense": 1500, "late_edit_days": 45, "cancelled": "S/0012",
}

DDL = """
CREATE TABLE Master1 (Code INT, MasterType INT, Name TEXT, Alias TEXT, PrintName TEXT, ParentGrp INT, CM1 INT, CM2 INT, D1 REAL, D2 REAL, D3 REAL, D4 REAL, HSNCode TEXT, I2 INT, DeactiveMaster INT);
CREATE TABLE MasterAddressInfo (MasterCode INT, Address1 TEXT, Address2 TEXT, TelNo TEXT, Mobile TEXT, Email TEXT, GSTNo TEXT, ITPAN TEXT);
CREATE TABLE Folio1 (MasterCode INT, MasterType INT, D1 REAL, D2 REAL, D3 REAL);
CREATE TABLE Tran1 (VchCode INT, VchType INT, [Date] TEXT, VchNo TEXT, VchSeriesCode INT, MasterCode1 INT, MasterCode2 INT, VchAmtBaseCur REAL, Cancelled INT, CreatedBy TEXT, CreationTime TEXT, ModifiedBy TEXT, ModificationTime TEXT);
CREATE TABLE Tran2 (RecType INT, VchCode INT, VchType INT, [Date] TEXT, SrNo INT, MasterCode1 INT, MasterCode2 INT, Value1 REAL, Value2 REAL, Value3 REAL, D1 REAL, D2 REAL, D5 REAL, CM3 INT, ShortNar TEXT, ClrDate TEXT);
CREATE TABLE Tran3 (RefCode INT, RecType INT, Method INT, VchCode INT, VchType INT, MasterCode1 INT, [Date] TEXT, DueDate TEXT, [No] TEXT, Value1 REAL);
CREATE TABLE Tran4 (MasterCode1 INT, MasterCode2 INT, D1 REAL, D2 REAL, D3 REAL);
CREATE TABLE VchOtherInfo (VchCode INT, Narration1 TEXT, Narration2 TEXT);
CREATE TABLE CheckList ([Type] INT, Code INT, [Action] INT, ActionTime TEXT, UserName TEXT, ComputerName TEXT);
CREATE TABLE DeletedInfo ([Type] INT, VchMastType INT, [Identity] TEXT, DeletedBy TEXT, DeletionTime TEXT, OrgVchAmtBaseCur REAL, ComputerName TEXT);
CREATE TABLE Config (RecType INT, C1 TEXT, GSTPortalPassword TEXT);
"""

GROUPS = [(101, 0, "Capital Account"), (102, 0, "Current Assets"), (103, 0, "Current Liabilities"), (104, 0, "Fixed Assets"),
          (105, 0, "Investments"), (106, 0, "Loans (Liability)"), (108, 0, "Profit & Loss"), (109, 0, "Revenue Accounts"),
          (110, 0, "Suspense Account"), (111, 102, "Cash-in-hand"), (112, 102, "Bank Accounts"), (115, 102, "Stock-in-hand"),
          (116, 102, "Sundry Debtors"), (117, 103, "Sundry Creditors"), (118, 103, "Duties & Taxes"), (121, 106, "Unsecured Loans"),
          (122, 109, "Purchase"), (123, 109, "Sale"), (124, 109, "Expenses (Direct/Mfg.)"), (125, 109, "Expenses (Indirect/Admn.)"),
          (126, 109, "Income (Direct/Opr.)"), (127, 109, "Income (Indirect)"), (2001, 116, "Debtors - Outstation")]

CASH, BANK, SALES, PURCH, CAP, PL, RENT, SALARY, FREIGHT, SUSP, FURN = range(3001, 3012)
OCG, OSG, OIG, ICG, ISG, IIG, TDS = range(3021, 3028)
CUST = [(3101, "Anand Traders", 116, "27"), (3102, "Bharat Hardware", 116, "27"), (3103, "Meena Stores", 116, "27"),
        (3104, "Surya Electricals", 2001, "24"), (3105, "Walk-in Customer", 116, "")]
SUPP = [(3201, "Kaveri Industries", 117, "27"), (3202, "Omkar Distributors", 117, "24")]
ACCOUNTS = [(CASH, "Cash", 111), (BANK, "HDFC Bank Current A/c", 112), (SALES, "Sales A/c", 123), (PURCH, "Purchase A/c", 122),
            (CAP, "Proprietor's Capital", 101), (PL, "Profit & Loss A/c", 108), (RENT, "Office Rent", 125), (SALARY, "Salaries", 125),
            (FREIGHT, "Freight Inward", 124), (SUSP, "Suspense", 110), (FURN, "Furniture & Fixtures", 104),
            (OCG, "Output CGST", 118), (OSG, "Output SGST", 118), (OIG, "Output IGST", 118), (ICG, "Input CGST", 118),
            (ISG, "Input SGST", 118), (IIG, "Input IGST", 118), (TDS, "TDS Payable on Rent", 118)]
ITEMS = [(4001, "LED Bulb 9W", "LED9", 5001, "8539", 60, 100), (4002, "Copper Wire 1.5mm", "CW15", 5001, "8544", 900, 1300),
         (4003, "Ceiling Fan 48in", "CF48", 5002, "8414", 1400, 1900), (4004, "Switch Board 6M", "SB6", 5001, "", 120, 200),
         (4005, "Table Lamp", "TL1", 5002, "9405", 500, 800)]
UNIT, G1, G2 = 6001, 7001, 7002
SER = {9: 8009, 2: 8002, 14: 8014, 19: 8019, 16: 8016, 3: 8003, 15: 8015}


def gstin(state: str, pan: str) -> str:
    a = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    body = f"{state}{pan}1Z"
    s = sum(sum(divmod(a.index(c) * (2 if i % 2 else 1), 36)) for i, c in enumerate(body))
    return body + a[(36 - s % 36) % 36]


class Year:
    def __init__(self, fy: int, last: date, opening: dict, items: dict, bills: list):
        self.fy, self.last = fy, last
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.executescript(DDL)
        self.rng = random.Random(fy)
        self.code, self.ref = 0, 0
        self.no = defaultdict(int)
        self.bal = defaultdict(float, opening)
        self.qty = defaultdict(float)
        self.cost = {}
        self.open_bills: list[dict] = []
        self._masters()
        for a, v in opening.items():
            self.db.execute("INSERT INTO Folio1 VALUES (?,2,?,0,0)", (a, v))
        for (i, g), (q, v) in items.items():
            self.db.execute("INSERT INTO Tran4 VALUES (?,?,?,0,?)", (i, g, q, v))
            self.qty[(i, g)] += q
        for b in bills:
            self.ref += 1
            self.db.execute("INSERT INTO Tran3 VALUES (?,1,1,0,1,?,?,?,?,?)", (self.ref, b["party"], self.d(b["date"]), self.d(b["due"]), b["no"], b["left"]))
            self.open_bills.append({**b, "ref": self.ref})

    @staticmethod
    def d(x: date) -> str:
        return f"{x:%Y-%m-%d} 00:00:00"

    def _masters(self):
        def m(code, t, name, alias="", parent=0, cm1=0, cm2=0, d=(0, 0, 0, 0), hsn="", days=0):
            self.db.execute("INSERT INTO Master1 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)", (code, t, name, alias, name, parent, cm1, cm2, *d, hsn, days))
        for c, p, n in GROUPS:
            m(c, 1, n, parent=p)
        for c, n, g in ACCOUNTS:
            m(c, 2, n, parent=g)
        for k, (c, n, g, st) in enumerate(CUST + SUPP):
            m(c, 2, n, parent=g, days=30)
            pan = f"AAAPZ{1000 + k * 37}Q"
            g_no = gstin(st, pan) if st else ""
            if n == PLANTED["bad_gstin"]:
                g_no = g_no[:-1] + ("A" if g_no[-1] != "A" else "B")
            self.db.execute("INSERT INTO MasterAddressInfo VALUES (?,?,?,?,?,?,?,?)", (c, f"{k + 1} Market Road", "Demo Nagar", "", f"90000000{k:02d}", "", g_no, pan if st else ""))
        m(5001, 5, "Electricals")
        m(5002, 5, "Appliances")
        for c, n, al, g, h, cost, price in ITEMS:
            m(c, 6, n, al, g, UNIT, UNIT, (1, price * 1.2, price, cost), h)
        m(UNIT, 8, "Pcs")
        m(G1, 11, "Main Store")
        m(G2, 11, "Shop")
        m(9001, 9, "CGST")
        m(9002, 9, "SGST")
        m(9003, 9, "IGST")
        for t, c in SER.items():
            m(c, 21, f"Main-{t}")
        self.db.execute("INSERT INTO Config VALUES (1,'portal','not-a-real-password')")

    def vch(self, t, day, party, total, posts, items=(), sundries=(), nar="", no=None, cancelled=False, clear=None):
        self.code += 1
        self.no[t] += 1
        n = no or f"{ {9: 'S', 2: 'P', 14: 'R', 19: 'PY', 16: 'J', 3: 'SR', 15: 'C'}[t]}/{self.no[t]:04d}"
        user = self.rng.choice(["RAVI", "ASHA"])
        at = datetime(day.year, day.month, day.day, 11, 30)
        ex = self.db.execute
        ex("INSERT INTO Tran1 VALUES (?,?,?,?,?,?,?,?,?,?,?,'','')", (self.code, t, self.d(day), f"  {n}", SER[t], party, G1, total, int(cancelled), user, str(at)))
        ex("INSERT INTO CheckList VALUES (2,?,1,?,?,'PC-1')", (self.code, str(at), user))
        if nar:
            ex("INSERT INTO VchOtherInfo VALUES (?,?,'')", (self.code, nar))
        assert abs(sum(v for _, v in posts)) < 0.005, (t, posts)
        for i, (a, v) in enumerate(posts, 1):
            cd = self.d(clear) if clear and a == BANK else "1899-12-30 00:00:00"
            ex("INSERT INTO Tran2 VALUES (1,?,?,?,?,?,0,?,0,0,0,0,0,0,'',?)", (self.code, t, self.d(day), i, a, v, cd))
            if not cancelled:
                self.bal[a] += v
        for i, (it, g, q, rate) in enumerate(items, 1):
            amt = q * rate
            ex("INSERT INTO Tran2 VALUES (2,?,?,?,?,?,?,?,0,?,?,?,?,0,'',NULL)", (self.code, t, self.d(day), i, it, g, q, amt, abs(q), rate, abs(amt)))
            if not cancelled:
                self.qty[(it, g)] += q
        for i, (s, base, v) in enumerate(sundries, 1):
            ex("INSERT INTO Tran2 VALUES (3,?,?,?,?,?,0,0,?,?,0,0,0,0,'',NULL)", (self.code, t, self.d(day), i, s, base, v))
        return self.code, n

    def bill(self, vc, t, party, day, no, v):
        self.ref += 1
        due = day + timedelta(days=30)
        self.db.execute("INSERT INTO Tran3 VALUES (?,1,1,?,?,?,?,?,?,?)", (self.ref, vc, t, party, self.d(day), self.d(due), no, v))
        self.open_bills.append({"ref": self.ref, "party": party, "date": day, "due": due, "no": no, "left": v})

    def settle(self, vc, t, party, b, v):
        self.db.execute("INSERT INTO Tran3 VALUES (?,1,2,?,?,?,?,?,?,?)", (b["ref"], vc, t, party, self.d(b["date"]), self.d(b["due"]), b["no"], v))
        b["left"] = round(b["left"] + v, 2)

    def trade(self, t, day, party, inter, lines, **k):
        """Sales 9 / purchase 2 / sales return 3 with 18% GST."""
        out = t in (9, 3)
        s = {9: 1, 2: -1, 3: -1}[t]
        base = round(sum(q * r for _, _, q, r in lines), 2)
        tax = round(base * 0.18, 2)
        half = round(tax / 2, 2)
        heads = ([(OIG if out else IIG, tax)] if inter else [(OCG if out else ICG, half), (OSG if out else ISG, tax - half)])
        total = round(base + tax, 2)
        posts = [(party, -s * total), (SALES if out else PURCH, s * base)] + [(a, s * v) for a, v in heads]
        sun = [(9003, base, tax)] if inter else [(9001, base, half), (9002, base, tax - half)]
        sign = -1 if t == 9 else 1
        vc, no = self.vch(t, day, party, total, posts, [(i, g, sign * q, r) for i, g, q, r in lines], sun, **k)
        if party in (CASH, 3105) or k.get("cancelled"):
            return vc, no, total
        if t != 3:
            self.bill(vc, t, party, day, no, -s * total)
        return vc, no, total

    def money(self, t, day, party, v, via=BANK, **k):
        """Receipt 14 or payment 19, settling the oldest bills of the party."""
        s = 1 if t == 14 else -1
        vc, no = self.vch(t, day, party, v, [(party, s * v), (via, -s * v)], **k)
        left = v
        for b in [b for b in self.open_bills if b["party"] == party and b["left"] * s < -0.005]:
            if left <= 0.005:
                break
            x = min(left, abs(b["left"]))
            self.settle(vc, t, party, b, s * x)
            left = round(left - x, 2)
        return vc, no


def _year(fy: int, last: date, opening, items, bills) -> Year:
    y = Year(fy, last, opening, items, bills)
    r = y.rng
    price = {i[0]: (i[5], i[6]) for i in ITEMS}
    day, n = date(fy, 4, 1), 0
    while day <= last:
        n += 1
        if n % 14 == 1:
            s, _, _, st = SUPP[(n // 14) % 2]
            y.trade(2, day, s, st != "27", [(i, G1, r.randint(9, 15) * (10 if i == 4001 else 1), price[i][0]) for i in (4001, 4002, 4003, 4004)], nar="Being goods purchased")
        if n % 2 == 0:
            c, _, _, st = CUST[r.randrange(5)]
            if y.no[9] + 1 == 7 and fy == 2026:
                y.no[9] += 1  # S/0007 was deleted
                y.db.execute("INSERT INTO DeletedInfo VALUES (2,9,?,'RAVI',?,4720,'PC-2')", (f"Main-9\xffS/0007\xff{day:%d-%m-%Y}", str(datetime(day.year, day.month, day.day, 21, 40))))
            canc = fy == 2026 and y.no[9] + 1 == 12
            picks = r.sample([4001, 4002, 4003, 4004], 2)
            y.trade(9, day, CASH if c == 3105 else c, bool(st) and st != "27", [(i, G1, r.randint(1, 6) * (10 if i == 4001 else 1), price[i][1]) for i in picks], cancelled=canc)
        if n % 10 == 0:
            c = CUST[r.randrange(4)][0]
            due = -sum(b["left"] for b in y.open_bills if b["party"] == c)
            if due > 1000:
                y.money(14, day, c, round(due * 0.7), nar="Received by NEFT", clear=day + timedelta(days=2) if (last - day).days > 20 else None)
        if n % 21 == 0:
            s = SUPP[(n // 21) % 2][0]
            owe = sum(b["left"] for b in y.open_bills if b["party"] == s)
            if owe > 1000:
                y.money(19, day, s, round(owe * 0.6), nar="Paid by cheque", clear=day + timedelta(days=4) if (last - day).days > 20 else None)
        if day.day == 5:
            y.vch(19, day, RENT, 6000, [(RENT, -6000), (TDS, 600), (BANK, 5400)], nar="Office rent, TDS deducted", clear=day)
            y.vch(19, day, SALARY, 12000, [(SALARY, -12000), (BANK, 12000)], nar="Salaries", clear=day)
        if day.day == 7 and y.bal[TDS] > 0:
            v = y.bal[TDS]
            y.vch(19, day, TDS, v, [(TDS, -v), (BANK, v)], nar="TDS deposited", clear=day)
        if n % 45 == 0:
            y.trade(3, day, 3101, False, [(4003, G1, 1, 1900)], nar="Fan returned, defective")
        day += timedelta(days=1)
    if fy == 2026:
        p = PLANTED
        y.vch(19, date(2026, 8, 14), FREIGHT, 9000, [(FREIGHT, -9000), (CASH, 9000)], nar="Freight part 1")
        y.vch(19, date(2026, 8, 14), FREIGHT, 9000, [(FREIGHT, -9000), (CASH, 9000)], nar="Freight part 2")
        for _ in range(2):  # the same purchase entered twice
            y.trade(2, date(2026, 9, 9), 3201, False, [(4002, G2, p["duplicate_purchase"] / 1.18 / 1000, 1000)], nar="Bill KI/771")
        y.vch(16, date(2026, 10, 3), SUSP, 1500, [(SUSP, -1500), (3102, 1500)], nar="Difference to be traced")
        y.db.execute("INSERT INTO CheckList VALUES (2,3,2,?,'ASHA','PC-2')", (str(datetime(2026, 4, 1, 22, 15) + timedelta(days=p["late_edit_days"] + 30)),))
    y.db.commit()
    return y


def build() -> dict[str, sqlite3.Connection]:
    items0 = {(4001, G1): (200, 12000), (4002, G1): (40, 36000), (4003, G1): (20, 28000), (4004, G1): (60, 7200), (4005, G1): (10, 5000)}
    stock0 = sum(v for _, v in items0.values())
    op0 = {CASH: -50000, BANK: -400000, FURN: -60000, 3101: -11800, 3201: 23600}
    op0[CAP] = -sum(op0.values()) + stock0
    b0 = [{"party": 3101, "date": date(2025, 2, 10), "due": date(2025, 3, 12), "no": "S/0912", "left": -11800.0},
          {"party": 3201, "date": date(2025, 3, 1), "due": date(2025, 3, 31), "no": "KI/220", "left": 23600.0}]
    y1 = _year(2025, date(2026, 3, 31), op0, items0, b0)
    cost = {i[0]: i[5] for i in ITEMS}
    items1 = {k: (q, q * cost[k[0]]) for k, q in y1.qty.items() if abs(q) > 1e-9}
    stock1 = sum(v for _, v in items1.values())
    revenue = {c for c, _, g in ACCOUNTS if g in (122, 123, 124, 125)}
    op1 = {a: round(v, 2) for a, v in y1.bal.items() if a not in revenue and abs(v) > 0.005}
    op1[PL] = round(op1.get(PL, 0) + sum(v for a, v in y1.bal.items() if a in revenue) + stock1 - stock0, 2)
    b1 = [b for b in y1.open_bills if abs(b["left"]) > 0.005]
    y2 = _year(2026, date(2026, 12, 20), op1, items1, b1)
    return {"2025": y1.db, "2026": y2.db}
