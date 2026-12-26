"""One BUSY company-year as Python data: masters, groups, balances, voucher lines.

Sign convention everywhere inside this package is BUSY's own: negative = debit, positive = credit.
For stock, positive = inward, negative = outward.
"""

from __future__ import annotations

import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import wraps

from . import BusyError
from .backends import Backend, Db

VCH = {1: "Opening Balance", 2: "Purchase", 3: "Sales Return", 4: "Material Received", 5: "Stock Transfer",
       8: "Stock Journal", 9: "Sales", 10: "Purchase Return", 11: "Material Issued", 12: "Sales Order",
       13: "Purchase Order", 14: "Receipt", 15: "Contra", 16: "Journal", 17: "Credit Note", 18: "Debit Note",
       19: "Payment", 61: "Opening Stock"}
# Seen consistently in several independent BUSY projects; the remaining names above are likely, not proven.
VCH_CONFIRMED = {2, 3, 9, 10, 14, 15, 16, 19}

M_GROUP, M_ACCOUNT, M_ITEM_GROUP, M_ITEM, M_UNIT, M_SUNDRY, M_GODOWN, M_SERIES = 1, 2, 5, 6, 8, 9, 11, 21
MASTER_TYPES = {"account_group": 1, "account": 2, "item_group": 5, "item": 6, "unit": 8, "bill_sundry": 9,
                "godown": 11, "sale_type": 13, "purchase_type": 14, "voucher_series": 21, "tax_category": 25}

G_CASH, G_BANK, G_DEBTORS, G_CREDITORS, G_TAXES, G_REVENUE, G_PURCHASE, G_SALE = 111, 112, 116, 117, 118, 109, 122, 123
G_DIRECT_EXP, G_INDIRECT_EXP, G_DIRECT_INC, G_INDIRECT_INC = 124, 125, 126, 127
G_STOCK, G_SUSPENSE, G_BANK_OD, G_PL = 115, 110, 128, 108
REVENUE_SECTIONS = {G_SALE: "sales", G_PURCHASE: "purchases", G_DIRECT_EXP: "direct_expenses",
                    G_DIRECT_INC: "direct_income", G_INDIRECT_EXP: "indirect_expenses",
                    G_INDIRECT_INC: "indirect_income"}


@dataclass(slots=True)
class Master:
    code: int
    type: int
    name: str
    alias: str = ""
    parent: int = 0
    cm1: int = 0
    cm2: int = 0
    d1: float = 0
    d2: float = 0
    d3: float = 0
    d4: float = 0
    hsn: str = ""
    credit_days: int = 0
    inactive: bool = False


def to_date(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return datetime.fromisoformat(str(v)[:10]).date()
    except ValueError:
        return None


def parse_date(text: str, what: str = "date") -> date:
    t = text.strip()
    for f in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(t, f).date()
        except ValueError:
            pass
    raise BusyError(f"Could not read {what} {text!r}. Use YYYY-MM-DD or DD-MM-YYYY.")


def cached(fn):
    @wraps(fn)
    def inner(self, *a):
        key = (fn.__name__, *a)
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < self.backend.cfg.cache_seconds:
            return hit[1]
        val = fn(self, *a)
        if len(self._cache) > 200:
            self._cache.clear()
        self._cache[key] = (time.monotonic(), val)
        return val
    return inner


def chunks(seq, n=400):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


class Book:
    def __init__(self, backend: Backend, db: Db, name: str = ""):
        self.backend, self.db, self.name = backend, db, name
        self._cache: dict = {}

    # ---- basics
    @property
    def start(self) -> date:
        return date(self.db.fy, 4, 1)

    @property
    def end(self) -> date:
        return date(self.db.fy + 1, 3, 31)

    @property
    def label(self) -> str:
        return f"{self.db.fy}-{(self.db.fy + 1) % 100:02d}"

    def stamp(self) -> dict:
        d = {"company": self.db.company, "fy": self.label}
        if self.name:
            d["company_name"] = self.name
        return d

    def period(self, from_date: str | None, to_date_: str | None) -> tuple[date, date]:
        a = parse_date(from_date, "from_date") if from_date else self.start
        b = parse_date(to_date_, "to_date") if to_date_ else self.end
        if a > b:
            raise BusyError(f"from_date {a} is after to_date {b}.")
        if b < self.start or a > self.end:
            raise BusyError(f"{a} to {b} is outside FY {self.label}. BUSY keeps each year in its own file, so pass "
                            f"fy for the year you want.")
        return max(a, self.start), min(b, self.end)

    def has(self, table: str, *cols: str) -> bool:
        have = {c.lower() for c in self.backend.columns(self.db, table)}
        return bool(have) and all(c.lower() in have for c in cols)

    def select(self, table: str, cols: list[str], where: str = "", tail: str = "", limit: int | None = None) -> list[dict]:
        """SELECT the columns this BUSY release has; missing ones come back as None."""
        have = {c.lower(): c for c in self.backend.columns(self.db, table)}
        if not have:
            raise BusyError(f"This BUSY company has no readable {table} table.")
        use = [c for c in cols if c.lower() in have]
        if not use:
            raise BusyError(f"{table} does not have the expected columns in this BUSY release.")
        sql = f"SELECT {', '.join(f'[{c}]' for c in use)} FROM {table}"
        if where:
            sql += f" WHERE {where}"
        rows = self.backend.query(self.db, sql + (" " + tail if tail else ""), limit)
        missing = {c: None for c in cols if c not in use}
        return [{**r, **missing} for r in rows] if missing else rows

    def between(self, a: date | None, b: date | None, col: str = "[Date]") -> str:
        d = self.backend.date
        parts = []
        if a:
            parts.append(f"{col} >= {d(a)}")
        if b:
            parts.append(f"{col} < {d(b + timedelta(days=1))}")
        return " AND ".join(parts) or "1=1"

    # ---- masters
    @cached
    def masters(self) -> dict[int, Master]:
        rows = self.select("Master1", ["Code", "MasterType", "Name", "Alias", "ParentGrp", "CM1", "CM2", "D1", "D2",
                                       "D3", "D4", "HSNCode", "I2", "DeactiveMaster"])
        return {int(r["Code"]): Master(
            int(r["Code"]), int(r["MasterType"] or 0), r["Name"] or "", r["Alias"] or "", int(r["ParentGrp"] or 0),
            int(r["CM1"] or 0), int(r["CM2"] or 0), r["D1"] or 0, r["D2"] or 0, r["D3"] or 0, r["D4"] or 0,
            str(r["HSNCode"] or ""), int(r["I2"] or 0), bool(r["DeactiveMaster"])) for r in rows}

    def of_type(self, t: int) -> list[Master]:
        return [m for m in self.masters().values() if m.type == t]

    def nm(self, code) -> str | None:
        m = self.masters().get(int(code or 0))
        return m.name if m else None

    @cached
    def addresses(self) -> dict[int, dict]:
        if not self.has("MasterAddressInfo", "MasterCode"):
            return {}
        rows = self.select("MasterAddressInfo", ["MasterCode", "Address1", "Address2", "Address3", "Address4", "TelNo",
                                                 "Mobile", "Email", "Contact", "GSTNo", "GSTIN", "TINNo", "ITPAN", "PAN"])
        out = {}
        for r in rows:
            ids = [str(r[c] or "").upper().replace(" ", "") for c in ("GSTNo", "GSTIN", "TINNo")]
            gst = next((x for x in ids if re.fullmatch(r"\d{2}[A-Z0-9]{13}", x)), "") or next((x for x in ids if x), "")
            out[int(r["MasterCode"])] = {
                "address": ", ".join(x for x in (r["Address1"], r["Address2"], r["Address3"], r["Address4"]) if x),
                "phone": r["TelNo"] or "", "mobile": r["Mobile"] or "", "email": r["Email"] or "",
                "contact": r["Contact"] or "", "gstin": gst, "pan": r["ITPAN"] or r["PAN"] or ""}
        return out

    def chain(self, code: int) -> list[int]:
        """Group codes above a master, nearest first."""
        ms, out, seen = self.masters(), [], set()
        cur = ms[code].parent if code in ms else 0
        while cur and cur in ms and cur not in seen:
            seen.add(cur)
            out.append(cur)
            cur = ms[cur].parent
        return out

    def under(self, group: int, mtype: int = M_ACCOUNT) -> set[int]:
        return {m.code for m in self.of_type(mtype) if group in self.chain(m.code)}

    def find(self, text: str | int, mtype: int, what: str) -> Master:
        """Resolve a name, alias or code to one master, or explain the choices."""
        ms = self.of_type(mtype)
        t = str(text).strip().lower()
        if not t:
            raise BusyError(f"Give the {what} name or code.")
        for test in (lambda m: m.name.lower() == t, lambda m: m.alias.lower() == t, lambda m: str(m.code) == t):
            hit = [m for m in ms if test(m)]
            if len(hit) == 1:
                return hit[0]
        words = t.split()
        hit = [m for m in ms if all(w in f"{m.name} {m.alias}".lower() for w in words)]
        if len(hit) == 1:
            return hit[0]
        if not hit:
            raise BusyError(f"No {what} matches {text!r}. Try search_masters with part of the name.")
        names = "; ".join(f"{m.name} (code {m.code})" for m in sorted(hit, key=lambda m: len(m.name))[:12])
        raise BusyError(f"{len(hit)} {what}s match {text!r}: {names}{' ...' if len(hit) > 12 else ''}. "
                        "Use the exact name or the code.")

    # ---- which vouchers count
    @cached
    def cancelled(self) -> frozenset[int]:
        out: set[int] = set()
        for col in ("Cancelled", "VchCancelled"):
            if self.has("Tran1", col):
                out |= {int(r["VchCode"]) for r in self.select("Tran1", ["VchCode"], f"[{col}] <> 0")}
        return frozenset(out)

    def live(self, alias: str = "") -> str:
        """WHERE text that drops cancelled vouchers and orders."""
        p = alias + "." if alias else ""
        parts = []
        types = self.backend.cfg.nonposting
        if types:
            parts.append(f"{p}VchType NOT IN ({', '.join(map(str, types))})")
        gone = self.cancelled()
        if 0 < len(gone) <= 800:
            parts.append(f"{p}VchCode NOT IN ({', '.join(map(str, sorted(gone)))})")
        elif gone:
            col = "Cancelled" if self.has("Tran1", "Cancelled") else "VchCancelled"
            parts.append(f"{p}VchCode NOT IN (SELECT VchCode FROM Tran1 WHERE [{col}] <> 0)")
        return " AND ".join(parts) or "1=1"

    @cached
    def last_date(self) -> date:
        """Latest voucher date in the year (or the year's start when it is empty)."""
        r = self.backend.query(self.db, "SELECT MAX([Date]) AS LastDt FROM Tran1 WHERE VchType NOT IN (1, 61)")
        d = to_date(r[0]["LastDt"]) if r else None
        return min(max(d, self.start), self.end) if d else self.start

    # ---- balances
    @cached
    def openings(self) -> dict[int, float]:
        """Account opening balances for the year."""
        rows = self.backend.query(self.db, "SELECT MasterCode, SUM(D1) AS Amt FROM Folio1 GROUP BY MasterCode")
        ms = self.masters()
        return {int(r["MasterCode"]): r["Amt"] or 0 for r in rows
                if r["MasterCode"] in ms and ms[int(r["MasterCode"])].type == M_ACCOUNT}

    def sums(self, rec: int, a: date | None, b: date | None, extra: str = "", col: str = "Value1") -> dict[int, list[float]]:
        """{master: [sum of negatives, sum of positives]} of Tran2 lines. Negatives are debits / stock out."""
        out: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
        base = f"RecType = {rec} AND {self.live()} AND {self.between(a, b)}" + (f" AND {extra}" if extra else "")
        for i, op in ((0, "<"), (1, ">")):
            for r in self.backend.query(self.db, f"SELECT MasterCode1, SUM([{col}]) AS Amt FROM Tran2 "
                                                 f"WHERE {base} AND [{col}] {op} 0 GROUP BY MasterCode1"):
                out[int(r["MasterCode1"])][i] += r["Amt"] or 0
        return out

    @cached
    def balances(self, a: date, b: date) -> dict[int, dict]:
        """Per account: opening at a, debit and credit from a to b, closing at b."""
        opening = dict(self.openings())
        if a > self.start:
            for code, (dr, cr) in self.sums(1, None, a - timedelta(days=1)).items():
                opening[code] = opening.get(code, 0) + dr + cr
        # Anything dated before the year start would be opening matter; keep it out of the period.
        moves = self.sums(1, a if a > self.start else None, b)
        out = {}
        for m in self.of_type(M_ACCOUNT):
            o = opening.get(m.code, 0)
            dr, cr = moves.get(m.code, (0, 0))
            out[m.code] = {"open": o, "dr": -dr, "cr": cr, "close": o + dr + cr}
        return out

    def closing(self, code: int, on: date) -> float:
        return self.balances(self.start, on).get(code, {}).get("close", 0.0)

    # ---- vouchers and lines
    HEAD = ["VchCode", "VchType", "Date", "VchNo", "VchSeriesCode", "MasterCode1", "MasterCode2", "VchAmtBaseCur",
            "Cancelled", "CreatedBy", "CreationTime", "ModifiedBy", "ModificationTime"]

    def heads(self, where: str) -> list[dict]:
        rows = self.select("Tran1", self.HEAD, where)
        for r in rows:
            r["Date"] = to_date(r["Date"])
            r["VchNo"] = str(r["VchNo"] or "").strip()
        rows.sort(key=lambda r: (r["Date"] or date.min, r["VchCode"]))
        return rows

    def heads_for(self, codes) -> dict[int, dict]:
        out = {}
        for part in chunks(set(codes)):
            for r in self.heads(f"VchCode IN ({', '.join(map(str, part))})"):
                out[r["VchCode"]] = r
        return out

    LINE = ["VchCode", "VchType", "Date", "SrNo", "RecType", "MasterCode1", "MasterCode2", "Value1", "Value2",
            "Value3", "D1", "D2", "D5", "CM3", "ShortNar", "ClrDate"]

    def lines(self, rec: int | None, where: str) -> list[dict]:
        rows = self.select("Tran2", self.LINE, (f"RecType = {rec} AND " if rec else "") + where)
        for r in rows:
            r["Date"] = to_date(r["Date"])
            for c in ("Value1", "Value2", "Value3", "D1", "D2", "D5"):
                r[c] = r[c] or 0.0
        rows.sort(key=lambda r: (r["Date"] or date.min, r["VchCode"], r["SrNo"] or 0))
        return rows

    def lines_for(self, rec: int | None, codes) -> list[dict]:
        out = []
        for part in chunks(set(codes)):
            out += self.lines(rec, f"VchCode IN ({', '.join(map(str, part))})")
        return out

    def narrations(self, codes=None) -> dict[int, str]:
        if not self.has("VchOtherInfo", "VchCode"):
            return {}
        out = {}
        cond = [f"VchCode IN ({', '.join(map(str, p))})" for p in chunks(set(codes))] if codes is not None else [""]
        for w in cond:
            for r in self.select("VchOtherInfo", ["VchCode", "Narration1", "Narration2"], w):
                t = " ".join(x for x in (r["Narration1"], r["Narration2"]) if x)
                if t:
                    out[int(r["VchCode"])] = t
        return out

    @staticmethod
    def line_amount(l: dict) -> float:
        """Unsigned rupee value of an item line."""
        return abs(l["Value3"]) or abs(l["D5"])

    # ---- stock
    @cached
    def item_openings(self) -> tuple[dict[tuple[int, int], tuple[float, float]], str]:
        """{(item, godown): (qty, value)} and where it was read from.

        Releases differ: some keep item openings in Tran4 (per godown), some in Folio1.
        """
        items = {m.code for m in self.of_type(M_ITEM)}
        out: dict[tuple[int, int], list[float]] = defaultdict(lambda: [0.0, 0.0])
        if self.has("Tran4", "MasterCode1", "D1", "D3"):
            for r in self.select("Tran4", ["MasterCode1", "MasterCode2", "D1", "D3"]):
                if r["MasterCode1"] in items:
                    e = out[(int(r["MasterCode1"]), int(r["MasterCode2"] or 0))]
                    e[0] += r["D1"] or 0
                    e[1] += r["D3"] or 0
        if out:
            return {k: (v[0], v[1]) for k, v in out.items()}, "Tran4"
        for r in self.select("Folio1", ["MasterCode", "D1", "D3"]):
            if r["MasterCode"] in items:
                e = out[(int(r["MasterCode"]), 0)]
                e[0] += r["D1"] or 0
                e[1] += r["D3"] or 0
        return {k: (v[0], v[1]) for k, v in out.items()}, "Folio1"

    @cached
    def stock(self, on: date) -> dict[int, dict]:
        """Per item: quantities and the raw material for valuation, at the end of `on`."""
        op, _ = self.item_openings()
        out = {m.code: {"open_qty": 0.0, "open_val": 0.0, "in": 0.0, "out": 0.0, "pur_qty": 0.0, "pur_val": 0.0}
               for m in self.of_type(M_ITEM)}
        for (item, _g), (q, v) in op.items():
            out[item]["open_qty"] += q
            out[item]["open_val"] += v
        for item, (neg, pos) in self.sums(2, None, on).items():
            if item in out:
                out[item]["in"] += pos
                out[item]["out"] -= neg
        for item, (_n, pos) in self.sums(2, None, on, "VchType = 2").items():
            if item in out:
                out[item]["pur_qty"] += pos
        for item, (neg, pos) in self.sums(2, None, on, "VchType = 2", "Value3").items():
            if item in out:
                out[item]["pur_val"] += abs(neg) + pos
        ms = self.masters()
        for item, s in out.items():
            s["qty"] = s["open_qty"] + s["in"] - s["out"]
            q, v = s["open_qty"] + s["pur_qty"], s["open_val"] + s["pur_val"]
            s["rate"] = v / q if q > 0 and v > 0 else ms[item].d4
            s["value"] = max(s["qty"], 0) * s["rate"]
        return out


class Library:
    """Finds companies and hands out Books."""

    def __init__(self, backend: Backend):
        self.backend = backend
        self._books: dict[str, Book] = {}
        self._found: tuple[float, list[Db]] | None = None
        self._lock = threading.Lock()

    def all(self) -> list[Db]:
        if not self._found or time.monotonic() - self._found[0] > 300:
            dbs = self.backend.companies()
            allow = self.backend.cfg.allowed
            if allow:
                dbs = [d for d in dbs if d.company in allow]
            self._found = (time.monotonic(), sorted(dbs, key=lambda d: (d.company, d.fy)))
        return self._found[1]

    def title(self, company: str) -> str:
        return self.backend.cfg.aliases.get(company, "")

    def open(self, company: str | None = None, fy: str | int | None = None) -> Book:
        dbs = self.all()
        if not dbs:
            raise BusyError("No BUSY companies were found with the current settings. Run: busy-ledger-mcp doctor")
        cfg = self.backend.cfg
        codes = sorted({d.company for d in dbs})
        listing = "; ".join(f"{c} {('= ' + self.title(c)) if self.title(c) else ''}".strip() for c in codes[:40])
        want = (company or cfg.company or "").strip()
        if want:
            w = want.lower()
            hit = [c for c in codes if c.lower() == w or self.title(c).lower() == w]
            if not hit and w.isdigit():
                hit = [c for c in codes if int(re.search(r"\d+$", c)[0]) == int(w)] if all(
                    re.search(r"\d+$", c) for c in codes) else []
            hit = hit or [c for c in codes if w in self.title(c).lower() and self.title(c)]
            if len(hit) != 1:
                raise BusyError(f"{'No' if not hit else 'More than one'} company matches {want!r}. Available: {listing}")
            code = hit[0]
        elif len(codes) == 1:
            code = codes[0]
        else:
            raise BusyError(f"Several companies are available, so say which one: {listing}")
        years = {d.fy: d for d in dbs if d.company == code}
        if fy or cfg.fy:
            y = str(fy or cfg.fy).strip()
            m = re.fullmatch(r"(?:fy\s*)?(20\d\d)(?:\s*[-/]\s*(?:20)?\d\d)?", y, re.I)
            if not m:
                raise BusyError(f"Could not read financial year {y!r}. Use 2026 or 2026-27.")
            year = int(m[1])
            if year not in years:
                raise BusyError(f"{code} has no FY {year}-{(year + 1) % 100:02d}. Years available: "
                                + ", ".join(f"{k}-{(k + 1) % 100:02d}" for k in sorted(years)))
        else:
            year = max(years)
        db = years[year]
        with self._lock:
            key = f"{db.company}|{db.fy}|{db.handle}"
            if key not in self._books:
                self._books[key] = Book(self.backend, db, self.title(code))
            return self._books[key]
