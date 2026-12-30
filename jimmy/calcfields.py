"""Kintone's calculated fields, worked out by Jimmy once he keeps the car records himself (carbook.py).

In Kintone a Calculated field fills itself in from its formula on every save. A copied record only has the last answer, so
without this a total would freeze on switch-over day. Formulas come with the form (field "expression").

Supported: + - * / ^ & , comparisons, brackets, text in quotes, SUM, IF, AND, OR, NOT, ROUND, ROUNDUP, ROUNDDOWN,
CONTAINS, MIN, MAX, DATE_FORMAT (dates only). Dates and times count in seconds, a blank number is 0, and SUM over a table's
column adds its rows, as in Kintone. Anything else raises Unsupported and the field keeps its value. Before the switch
carcopy.py works out every formula on every car in stock and compares it with Kintone's own answer; a formula that gets
even one wrong is never used.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal, DivisionByZero, InvalidOperation
from typing import Any, Callable

NUMERIC = {"NUMBER", "CALC", "RECORD_NUMBER"}
DATES = {"DATE", "DATETIME", "CREATED_TIME", "UPDATED_TIME"}
_TOK = re.compile(r'\s*(?:(\d+(?:\.\d+)?)(?![\w])|("(?:[^"\\]|\\.)*")|(<=|>=|!=|<>|[-+*/^&=<>(),])|([^\s"+\-*/^&=<>(),!]+))')


class Unsupported(ValueError):
    pass


def tokens(text: str) -> list[tuple[str, str]]:
    out, i, text = [], 0, text.strip()
    while i < len(text):
        m = _TOK.match(text, i)
        if not m:
            raise Unsupported(text[i:i + 20])
        kind = ("num", "str", "op", "name")[next(n for n in range(4) if m.group(n + 1) is not None)]
        out.append((kind, m.group(m.lastindex)))
        i = m.end()
    return out


def _dec(v: Any) -> Decimal:
    if isinstance(v, bool):
        raise Unsupported("yes/no used as a number")
    if isinstance(v, Decimal):
        return v
    if isinstance(v, list):
        raise Unsupported("a list used as a number")
    try:
        return Decimal(str(v or "0").replace(",", ""))
    except InvalidOperation as e:
        raise Unsupported(f"{v!r} isn't a number") from e


def _text(v: Any) -> str:
    return fmt(v) if isinstance(v, Decimal) else str(v)


def fmt(d: Decimal) -> str:
    s = f"{d:f}"
    s = s.rstrip("0").rstrip(".") if "." in s else s
    return "0" if s in ("", "-0", "-") else s


class _Eval:
    def __init__(self, toks: list[tuple[str, str]], look: Callable[[str], Any]):
        self.t, self.i, self.look = toks, 0, look

    def peek(self) -> tuple[str, str]:
        return self.t[self.i] if self.i < len(self.t) else ("end", "")

    def take(self, want: str = "") -> tuple[str, str]:
        k = self.peek()
        if want and k != ("op", want):
            raise Unsupported(f"expected {want}")
        self.i += 1
        return k

    def run(self) -> Any:
        v = self.compare()
        if self.peek()[0] != "end":
            raise Unsupported(self.peek()[1])
        return v

    def compare(self) -> Any:
        a = self.join()
        while self.peek()[0] == "op" and self.peek()[1] in ("=", "!=", "<>", "<", ">", "<=", ">="):
            op, b = self.take()[1], self.join()
            if op in ("=", "!=", "<>"):
                same = a == b if isinstance(a, str) and isinstance(b, str) else _dec(a) == _dec(b)
                a = same if op == "=" else not same
            else:
                x, y = _dec(a), _dec(b)
                a = {"<": x < y, ">": x > y, "<=": x <= y, ">=": x >= y}[op]
        return a

    def join(self) -> Any:
        a = self.add()
        while self.peek() == ("op", "&"):
            self.take()
            a = _text(a) + _text(self.add())
        return a

    def add(self) -> Any:
        a = self.mul()
        while self.peek() in (("op", "+"), ("op", "-")):
            op, b = self.take()[1], self.mul()
            a = _dec(a) + _dec(b) if op == "+" else _dec(a) - _dec(b)
        return a

    def mul(self) -> Any:
        a = self.power()
        while self.peek() in (("op", "*"), ("op", "/")):
            op, b = self.take()[1], self.power()
            try:
                a = _dec(a) * _dec(b) if op == "*" else _dec(a) / _dec(b)
            except (DivisionByZero, InvalidOperation) as e:
                raise ZeroDivisionError from e
        return a

    def power(self) -> Any:
        a = self.unary()
        if self.peek() == ("op", "^"):
            self.take()
            return _dec(a) ** _dec(self.power())
        return a

    def unary(self) -> Any:
        if self.peek() == ("op", "-"):
            self.take()
            return -_dec(self.unary())
        if self.peek() == ("op", "+"):
            self.take()
            return self.unary()
        return self.atom()

    def atom(self) -> Any:
        kind, v = self.take()
        if kind == "num":
            return Decimal(v)
        if kind == "str":
            return re.sub(r"\\(.)", r"\1", v[1:-1])
        if (kind, v) == ("op", "("):
            out = self.compare()
            self.take(")")
            return out
        if kind != "name":
            raise Unsupported(v or "end of formula")
        if self.peek() != ("op", "("):
            return self.look(v)
        return self.call(v.upper())

    def call(self, f: str) -> Any:
        self.take("(")
        args: list[Any] = []
        while self.peek() != ("op", ")"):
            try:
                args.append(self.compare())
            except ZeroDivisionError as e:  # the branch of an IF that isn't used may divide by zero
                if f != "IF":
                    raise
                args.append(e)
                self._skip()
            if self.peek() == ("op", ","):
                self.take()
            elif self.peek() != ("op", ")"):
                raise Unsupported("formula")
        self.take(")")
        flat = [y for x in args for y in (x if isinstance(x, list) else [x])]
        if f == "SUM":
            return sum((_dec(x) for x in flat), Decimal(0))
        if f in ("MIN", "MAX") and flat:
            return (min if f == "MIN" else max)(_dec(x) for x in flat)
        if f == "IF" and len(args) == 3 and isinstance(args[0], bool):
            got = args[1] if args[0] else args[2]
            if isinstance(got, Exception):
                raise got
            return got
        if f in ("AND", "OR") and all(isinstance(x, bool) for x in args):
            return all(args) if f == "AND" else any(args)
        if f == "NOT" and len(args) == 1 and isinstance(args[0], bool):
            return not args[0]
        if f in ("ROUND", "ROUNDUP", "ROUNDDOWN") and args:
            n = int(_dec(args[1])) if len(args) > 1 else 0
            how = {"ROUND": ROUND_HALF_UP, "ROUNDUP": ROUND_UP, "ROUNDDOWN": ROUND_DOWN}[f]
            return _dec(args[0]).quantize(Decimal(1).scaleb(-n), rounding=how)
        if f == "CONTAINS" and len(args) == 2:
            return str(args[1]) in (args[0] if isinstance(args[0], list) else str(args[0]))
        if f == "DATE_FORMAT" and len(args) == 3 and args[2] in ("Etc/GMT", "Etc/UTC", "UTC"):
            d = datetime.fromtimestamp(int(_dec(args[0])), timezone.utc)
            pat = str(args[1])
            if re.sub(r"YYYY|MM|dd|[-/ .]", "", pat):
                raise Unsupported(pat)
            return pat.replace("YYYY", f"{d:%Y}").replace("MM", f"{d:%m}").replace("dd", f"{d:%d}")
        raise Unsupported(f)

    def _skip(self) -> None:
        depth = 0
        while self.peek()[0] != "end":
            k = self.peek()
            if depth == 0 and k in (("op", ","), ("op", ")")):
                return
            depth += {("op", "("): 1, ("op", ")"): -1}.get(k, 0)
            self.i += 1


def _seconds(typ: str, v: str) -> Any:
    if not v:
        return ""
    d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return Decimal(int((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()))


def _read(f: dict) -> Any:
    typ, v = f.get("type"), f.get("value")
    if isinstance(v, list):
        return [x if isinstance(x, str) else x.get("name", "") for x in v]
    if typ in DATES:
        return _seconds(typ, v or "")
    if typ in NUMERIC:
        s = str(v or "")
        if s and not re.fullmatch(r"-?\d+(\.\d+)?", s):
            return _seconds("DATE", s) if re.match(r"\d{4}-\d\d-\d\d", s) else s
        return Decimal(s) if s else ""
    return str(v or "")


def _show(v: Any, prop: dict) -> str:
    if v == "" or v is None:
        return ""
    if prop.get("type") == "SINGLE_LINE_TEXT":
        return _text(v)
    how = prop.get("format") or "NUMBER"
    if how in ("DATE", "DATETIME"):
        d = datetime.fromtimestamp(int(_dec(v)), timezone.utc)
        return f"{d:%Y-%m-%d}" if how == "DATE" else f"{d:%Y-%m-%dT%H:%M:%SZ}"
    if how not in ("NUMBER", "NUMBER_DIGIT"):
        raise Unsupported(how)
    return fmt(_dec(v))


def formulas(props: dict) -> dict[str, dict]:
    """Every field that fills itself in: code -> its form entry, tables' columns too (as "table.column")."""
    out = {}
    for c, p in props.items():
        if p.get("expression"):
            out[c] = p
        for c2, p2 in (p.get("fields") or {}).items():
            if p.get("type") == "SUBTABLE" and p2.get("expression"):
                out[f"{c}.{c2}"] = p2
    return out


def work_out(rec: dict, props: dict, off: set[str] = frozenset()) -> dict[str, Any]:
    """Answers for one record: "field" -> value, "table.column" -> a value per row. Fields it can't do are left out."""
    fs = formulas(props)
    done: dict[tuple[str, int], Any] = {}
    busy: set[tuple[str, int]] = set()
    tables = {c2: c for c, p in props.items() if p.get("type") == "SUBTABLE" for c2 in (p.get("fields") or {})}

    def rows(t: str) -> list:
        return (rec.get(t) or {}).get("value") or []

    def value(key: str, n: int) -> Any:
        """A formula's own answer, or what the record has when it isn't one Jimmy works out."""
        table, _, col = key.rpartition(".")
        cell = (rows(table)[n]["value"].get(col) if table else rec.get(col)) or {}
        if key not in fs or key in off:
            if not cell and col not in props and not table:
                raise Unsupported(col)
            return _read(cell) if cell else ""
        if (key, n) in done:
            return done[(key, n)]
        if (key, n) in busy:
            raise Unsupported("a formula that uses itself")
        busy.add((key, n))

        def look(name: str) -> Any:
            t = tables.get(name)
            if t is None:
                return value(name, 0)
            if table == t:
                return value(f"{t}.{name}", n)
            return [value(f"{t}.{name}", i) for i in range(len(rows(t)))]
        done[(key, n)] = _Eval(tokens(fs[key]["expression"]), look).run()
        busy.discard((key, n))
        return done[(key, n)]

    out: dict[str, Any] = {}
    for key, p in fs.items():
        if key in off:
            continue
        table = key.rpartition(".")[0]
        try:
            got = []
            for n in range(len(rows(table)) if table else 1):
                try:
                    got.append(_show(value(key, n), p))
                except ZeroDivisionError:
                    got.append("")
            out[key] = got if table else got[0]
        except (Unsupported, ValueError, KeyError, ArithmeticError):
            busy.clear()
    return out
