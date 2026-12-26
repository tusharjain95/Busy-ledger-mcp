"""Only plain SELECTs on BUSY's own tables get through.

Free-form SQL is parsed, never pattern-matched alone: anything that does not parse into a
single SELECT over known, non-sensitive tables using known functions is refused.
"""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

from . import BusyError

# Config can hold GST portal credentials; user tables hold logins; MSys* / sys* are engine internals.
BLOCKED_TABLE = re.compile(r"(^config|user|passw|login|credential|^msys|^sys)", re.I)
SECRET_COLUMN = re.compile(r"(passw|pwd|secret|token|api_?key|credential)", re.I)

FUNCTIONS = {
    "abs", "avg", "count", "max", "min", "sum", "round", "int", "fix", "sgn", "sign", "iif", "nz", "isnull",
    "coalesce", "nullif", "year", "month", "day", "weekday", "datepart", "datediff", "dateadd", "dateserial",
    "format", "left", "right", "mid", "len", "length", "ltrim", "rtrim", "trim", "ucase", "lcase", "upper",
    "lower", "replace", "instr", "charindex", "substring", "cstr", "cdbl", "clng", "cint", "cdate", "cast",
    "convert", "strftime", "row_number", "rank", "first", "last", "stdev", "val", "str", "concat", "floor",
    "ceiling", "date", "now", "getdate", "switch",
}
# Functions sqlglot recognises are checked by its own name for them (LEN becomes length, GETDATE current_timestamp ...).
BUILTINS = {
    "abs", "avg", "count", "max", "min", "sum", "round", "sign", "coalesce", "nullif", "year", "month", "day",
    "dayofmonth", "dayofweek", "extract", "datediff", "dateadd", "tsordsadd", "tsordsdiff", "tsordstodate",
    "datefromparts", "timetostr", "numbertostr", "left", "right", "length", "trim", "upper", "lower", "replace",
    "strposition", "substring", "cast", "trycast", "convert", "rownumber", "rank", "first", "last", "stddev", "concat",
    "floor", "ceil", "date", "currenttimestamp", "currentdate", "if", "case", "isnull", "strtotime", "timestrtotime", "tsordstotimestamp", "datetrunc", "mod", "int64", "int",
}
_BANNED_WORDS = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|exec|execute|grant|revoke|deny|backup|restore|"
    r"dbcc|shutdown|kill|openrowset|opendatasource|openquery|openxml|bulk|into|waitfor|transform|procedure|"
    r"attach|detach|pragma|reconfigure|declare|union)\b|\b(xp|sp)_", re.I)


def check_statement(sql: str) -> str:
    """Last line of defence, applied to every statement the server sends, its own included."""
    bare = re.sub(r"'(?:[^']|'')*'", "''", sql)
    if not re.match(r"\s*select\b", bare, re.I):
        raise BusyError("Refused: only SELECT statements are allowed. This server never changes BUSY data.")
    if ";" in bare or "--" in bare or "/*" in bare:
        raise BusyError("Refused: one plain SELECT only, without semicolons or comments.")
    names = re.sub(r"\[[^\]]*\]", "[]", bare)
    bad = _BANNED_WORDS.search(names)
    if bad:
        raise BusyError(f"Refused: '{bad.group(0)}' is not allowed. This server only reads BUSY data.")
    return sql


def check_user_sql(sql: str, tables: set[str]) -> str:
    """Validate SQL written by the assistant or user. Returns the text to run."""
    sql = " ".join(sql.strip().rstrip(";").split())
    check_statement(sql)
    # Access date literals (#2026-04-01#) are not in any sqlglot dialect; swap them out for parsing only.
    parseable = re.sub(r"#\d{1,4}[-/]\d{1,2}[-/]\d{1,4}( \d{1,2}:\d\d(:\d\d)?)?#", "'2000-01-01'", sql)
    if re.search(r"#|@@", re.sub(r"'(?:[^']|'')*'", "''", parseable)):
        raise BusyError("Refused: '#' is only for dates such as #2026-04-01#, and '@@' is not allowed.")
    try:
        trees = sqlglot.parse(parseable, read="tsql")
    except Exception as e:  # noqa: BLE001 - any parse problem means "cannot prove it is safe"
        raise BusyError("Refused: that SQL could not be understood well enough to confirm it is safe. "
                        "Use a simple SELECT.") from e
    if len(trees) != 1 or not isinstance(trees[0], exp.Select):
        raise BusyError("Refused: exactly one SELECT is allowed.")
    tree = trees[0]
    known = {t.lower() for t in tables}
    local = {c.alias.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):
            raise BusyError("Refused: only tables can appear after FROM or JOIN.")
        if t.args.get("db") or t.args.get("catalog"):
            raise BusyError("Refused: use plain table names, without a database or schema prefix.")
        name = t.name.lower()
        if name in local:
            continue
        if BLOCKED_TABLE.search(name):
            raise BusyError(f"Refused: {t.name} can hold logins or portal credentials, so it is never read.")
        if name not in known:
            raise BusyError(f"There is no readable table named {t.name}. Call list_tables to see them.")
    for c in tree.find_all(exp.Column):
        if SECRET_COLUMN.search(c.name):
            raise BusyError(f"Refused: column {c.name} looks like a credential.")
    for f in tree.find_all(exp.Func):
        # Connectors such as AND / OR are Func subclasses in sqlglot.
        if isinstance(f, (exp.Connector, exp.Predicate)):
            continue
        if isinstance(f, exp.Anonymous):
            ok, name = f.name.lower() in FUNCTIONS, f.name
        else:
            ok, name = type(f).__name__.lower() in BUILTINS, type(f).__name__
        if not ok:
            raise BusyError(f"Refused: function {name}() is not on the allowed list.")
    return sql


def mask(rows: list[dict]) -> list[dict]:
    """Hide credential-like columns that arrive through SELECT *."""
    if not rows:
        return rows
    hide = [c for c in rows[0] if SECRET_COLUMN.search(c)]
    for r in rows:
        for c in hide:
            if r.get(c):
                r[c] = "(hidden)"
    return rows
