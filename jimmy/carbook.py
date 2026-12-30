"""Jimmy keeps the car records himself (Marc, Dec 30: "I also want to get rid of Kintone next week").

Everything Jimmy knows about a car record goes through RealKintone (kintone.py), which asks Kintone a handful of questions
over the web. `Client` below answers those same questions from Jimmy's own database, in Kintone's own words: same record
numbers, same field codes, same tables. So nothing else in Jimmy changes when Kintone goes away, and everything saved by
record number (photos, inspections, costs, notes, history) still belongs to its car.

Which one answers is one setting (KEY), read on every call: "kintone" (the start) or "jimmy". carcopy.py fills the tables
from Kintone, checks them and flips the setting. Nothing here ever writes to Kintone once it's "jimmy".

* inv_records  one row per car, sold ones too: the whole record as Kintone gave it. A car added in Jimmy after the switch
               gets a number from FIRST_ID up, so it can never clash with one typed into Kintone later.
* inv_values   the fields searches use (Status, VIN, Sold Date...), filled in the first time one is searched.
* inv_files    every attached file. The record holds Jimmy's own key for it; the file is in Jimmy's photo storage once
               copied, and is read from Kintone until then.
* inv_changes  what changed in a record after the switch: field, before and after.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

import httpx
from sqlalchemy import Boolean, Column, DateTime, Index, Integer, String, Table, Text, and_, delete, func, insert, not_, or_, select, update

from . import calcfields
from .db import metadata

KEY = "setting:car_records"
JIMMY, KINTONE = "jimmy", "kintone"
FORM = "inv:form"  # the Inventory app's fields, as Kintone describes them
LAYOUT = "inv:layout"  # their order and groups on the form
CALC_OFF = "inv:calc_off"  # formulas Jimmy got wrong in the check: those fields keep their value
INDEXED = "inv:indexed"
FIRST_ID = 1_000_001
CHUNK = 500

inv_records = Table(
    "inv_records", metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("revision", Integer, nullable=False, default=1),
    Column("record", Text, nullable=False),
    Column("source", String(10)),  # kintone / jimmy
    Column("updated", DateTime(timezone=True)),
    Column("gone", Boolean, default=False),  # deleted in Kintone: kept here, on no list
    Column("comments", Text),  # Kintone's record comments, JSON (None = not asked yet)
)
inv_values = Table(
    "inv_values", metadata,
    Column("rec_id", Integer, primary_key=True, autoincrement=False),
    Column("code", String(128), primary_key=True),
    Column("value", String(200)),  # upper case, so searches don't care how it was typed
    Index("ix_inv_values_code_value", "code", "value"),
)
inv_files = Table(
    "inv_files", metadata,
    Column("key", String(64), primary_key=True),  # what the record holds
    Column("rec_id", Integer, index=True),
    Column("kintone_key", Text),
    Column("storage_key", String(400)),
    Column("name", String(400)),
    Column("content_type", String(128)),
    Column("size", Integer),
    Column("copied_at", DateTime(timezone=True)),
    Column("tries", Integer, default=0),
    Column("error", String(300)),
)
inv_changes = Table(
    "inv_changes", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), index=True),
    Column("rec_id", Integer, index=True),
    Column("code", String(128)),
    Column("old", Text),
    Column("new", Text),
)

LISTS = {"CHECK_BOX", "MULTI_SELECT", "USER_SELECT", "ORGANIZATION_SELECT", "GROUP_SELECT", "FILE", "SUBTABLE"}
NOT_VALUES = {"GROUP", "LABEL", "SPACER", "HR", "REFERENCE_TABLE", "CATEGORY", "STATUS", "STATUS_ASSIGNEE"}
_write = threading.RLock()


def mode(db: Any) -> str:
    return JIMMY if db.get(KEY) == JIMMY else KINTONE


def in_jimmy(db: Any) -> bool:
    return mode(db) == JIMMY


def form(db: Any) -> dict[str, dict]:
    return json.loads(db.get(FORM) or "{}")


# ---- records ------------------------------------------------------------------------------------------
def _plain(f: Any) -> str:
    v = (f or {}).get("value")
    if isinstance(v, list):
        return ""
    return str(v if v is not None else "").strip().upper()[:200]


def _row_id(r: dict) -> int:
    return int(r["$id"]["value"])


def _files(rec: dict) -> Iterable[tuple[str, dict]]:
    """(where, file) for every attached file, in its tables too."""
    for code, f in rec.items():
        if not isinstance(f, dict):
            continue
        if f.get("type") == "FILE":
            for x in f.get("value") or []:
                yield code, x
        elif f.get("type") == "SUBTABLE":
            for row in f.get("value") or []:
                for c2, g in (row.get("value") or {}).items():
                    if g.get("type") == "FILE":
                        for x in g.get("value") or []:
                            yield f"{code}.{row.get('id')}.{c2}", x


def own_keys(rec: dict) -> list[dict]:
    """Swap Kintone's file keys for Jimmy's own (the same file keeps the same one when the record is copied again)."""
    out, seen = [], {}
    for where, x in _files(rec):
        base = f"{rec['$id']['value']}|{where}|{x.get('name')}|{x.get('size')}"
        seen[base] = seen.get(base, 0) + 1
        key = "jf-" + hashlib.sha256(f"{base}|{seen[base]}".encode()).hexdigest()[:40]
        out.append({"key": key, "rec_id": _row_id(rec), "kintone_key": x.get("fileKey", ""), "name": str(x.get("name") or "file")[:400],
                    "content_type": str(x.get("contentType") or "")[:128], "size": int(x.get("size") or 0)})
        x["fileKey"] = key
    return out


def store_copies(db: Any, recs: list[dict]) -> int:
    """Records as Kintone gave them, over whatever copy was here. One transaction. Once Jimmy keeps the records, a car
    he already has is never written over: only ones he doesn't have are added."""
    if recs and in_jimmy(db):
        with db.engine.connect() as c:
            mine = {i for (i,) in c.execute(select(inv_records.c.id).where(inv_records.c.id.in_([_row_id(r) for r in recs])))}
        recs = [r for r in recs if _row_id(r) not in mine]
    if not recs:
        return 0
    files = [f for r in recs for f in own_keys(r)]
    ids = [_row_id(r) for r in recs]
    codes = _indexed(db)
    now = datetime.now(timezone.utc)
    with db.engine.begin() as c:
        have = {i for (i,) in c.execute(select(inv_records.c.id).where(inv_records.c.id.in_(ids)))}
        for r in recs:
            vals = {"revision": int(r["$revision"]["value"]), "record": json.dumps(r, separators=(",", ":")), "source": KINTONE,
                    "updated": now, "gone": False}
            if _row_id(r) in have:
                c.execute(update(inv_records).where(inv_records.c.id == _row_id(r)).values(**vals))
            else:
                c.execute(insert(inv_records).values(id=_row_id(r), **vals))
        _index(c, recs, codes)
        if files:
            keys = [f["key"] for f in files]
            old = {k: v for i in range(0, len(keys), CHUNK) for k, v in c.execute(
                select(inv_files.c.key, inv_files.c.kintone_key).where(inv_files.c.key.in_(keys[i:i + CHUNK])))}
            new = [{**f, "tries": 0} for f in files if f["key"] not in old]
            if new:
                c.execute(insert(inv_files), new)
            for f in files:
                if f["key"] in old and old[f["key"]] != f["kintone_key"]:
                    c.execute(update(inv_files).where(inv_files.c.key == f["key"]).values(kintone_key=f["kintone_key"]))
    return len(recs)


def fresh_keys(db: Any, rec: dict) -> None:
    """Kintone's current keys for one record's files, and nothing else of the record."""
    with db.engine.begin() as c:
        for f in own_keys(rec):
            c.execute(update(inv_files).where(inv_files.c.key == f["key"]).values(kintone_key=f["kintone_key"]))


def _indexed(db: Any) -> list[str]:
    return json.loads(db.get(INDEXED) or "[]")


def _index(c: Any, recs: list[dict], codes: Iterable[str], only: bool = False) -> None:
    codes = list(codes)
    if not codes or not recs:
        return
    ids = [_row_id(r) for r in recs]
    q = delete(inv_values).where(inv_values.c.rec_id.in_(ids))
    c.execute(q.where(inv_values.c.code.in_(codes)) if only else q)
    rows = [{"rec_id": _row_id(r), "code": k, "value": v} for r in recs for k in codes if (v := _plain(r.get(k)))]
    if rows:
        c.execute(insert(inv_values), rows)


def ensure_indexed(db: Any, codes: Iterable[str]) -> None:
    """The first search on a field reads every record once."""
    missing = [x for x in dict.fromkeys(codes) if x not in _indexed(db)]
    if not missing:
        return
    with _write:
        missing = [x for x in missing if x not in _indexed(db)]
        if not missing:
            return
        for recs in all_records(db, gone=True):
            with db.engine.begin() as c:
                _index(c, recs, missing, only=True)
        db.put(INDEXED, json.dumps(_indexed(db) + missing))


def all_records(db: Any, gone: bool = False) -> Iterable[list[dict]]:
    """Every record, CHUNK at a time, so 26,000 cars never sit in memory together."""
    last = 0
    while True:
        q = select(inv_records.c.id, inv_records.c.record).where(inv_records.c.id > last).order_by(inv_records.c.id).limit(CHUNK)
        if not gone:
            q = q.where(not_(inv_records.c.gone))
        with db.engine.connect() as c:
            rows = c.execute(q).all()
        if not rows:
            return
        last = rows[-1][0]
        yield [json.loads(r[1]) for r in rows]


def get_record(db: Any, rec_id: Any) -> dict | None:
    with db.engine.connect() as c:
        r = c.execute(select(inv_records.c.record).where(inv_records.c.id == int(rec_id), not_(inv_records.c.gone))).first()
    return json.loads(r[0]) if r else None


# ---- Kintone's search language -------------------------------------------------------------------------
class BadQuery(ValueError):
    pass


_Q = re.compile(r'\s*(?:("(?:[^"\\]|\\.)*")|(!=|>=|<=|[=<>(),])|([^\s"=<>(),!]+))')
_TAIL = re.compile(r"\s*(?:order by \$id (asc|desc))?\s*(?:limit (\d+))?\s*(?:offset (\d+))?\s*$")


def _split(query: str) -> tuple[str, str, int, int]:
    m = _TAIL.search(query)
    return query[:m.start()].strip(), m.group(1) or "desc", int(m.group(2) or 100), int(m.group(3) or 0)


def _where(text: str) -> tuple[Any, list[str]]:
    """A search as a database condition on inv_records, and the fields it needs indexed."""
    toks, i = [], 0
    while i < len(text.rstrip()):
        m = _Q.match(text, i)
        if not m:
            raise BadQuery(text)
        toks.append(m.group(m.lastindex))
        i = m.end()
    pos, used = 0, []

    def peek() -> str:
        return toks[pos] if pos < len(toks) else ""

    def take() -> str:
        nonlocal pos
        if pos >= len(toks):
            raise BadQuery(text)
        pos += 1
        return toks[pos - 1]

    def text_of(t: str) -> str:
        return re.sub(r"\\(.)", r"\1", t[1:-1]) if t.startswith('"') else t

    def either() -> Any:
        a = [both()]
        while peek().lower() == "or":
            take()
            a.append(both())
        return or_(*a) if len(a) > 1 else a[0]

    def both() -> Any:
        a = [one()]
        while peek().lower() == "and":
            take()
            a.append(one())
        return and_(*a) if len(a) > 1 else a[0]

    def one() -> Any:
        if peek() == "(":
            take()
            x = either()
            if take() != ")":
                raise BadQuery(text)
            return x
        code, op = take(), take().lower()
        if op == "not" and peek().lower() == "in":
            take()
            op = "not in"
        if op in ("in", "not in"):
            if take() != "(":
                raise BadQuery(text)
            vals = []
            while peek() != ")":
                t = take()
                if t != ",":
                    vals.append(text_of(t))
            take()
        elif op in ("=", "!=", ">=", "<=", ">", "<"):
            vals = [text_of(take())]
        else:
            raise BadQuery(text)
        if code == "$id":
            nums = [int(v) for v in vals]
            col = inv_records.c.id
            return {"in": col.in_(nums), "not in": not_(col.in_(nums))}.get(op) if "in" in op else \
                {"=": col == nums[0], "!=": col != nums[0], ">": col > nums[0], "<": col < nums[0], ">=": col >= nums[0],
                 "<=": col <= nums[0]}[op]
        used.append(code)
        vals = [v.strip().upper() for v in vals]
        mine = select(inv_values.c.rec_id).where(inv_values.c.code == code)
        no, op = op in ("not in", "!="), {"not in": "in", "!=": "in", "=": "in"}.get(op, op)
        if op != "in":
            v = inv_values.c.value
            return inv_records.c.id.in_(mine.where({">": v > vals[0], "<": v < vals[0], ">=": v >= vals[0], "<=": v <= vals[0]}[op]))
        full = [v for v in vals if v]
        hit = [inv_records.c.id.in_(mine.where(inv_values.c.value.in_(full)))] if full else []
        if "" in vals:  # blank: no value kept for it
            hit.append(not_(inv_records.c.id.in_(mine)))
        cond = or_(*hit)
        return not_(cond) if no else cond
    if not toks:
        return None, []
    cond = either()
    if pos != len(toks):
        raise BadQuery(text)
    return cond, used


def search(db: Any, query: str, fields: list[str] | None = None) -> list[dict]:
    text, order, limit, offset = _split(query or "")
    cond, used = _where(text)
    ensure_indexed(db, used)
    q = select(inv_records.c.record).where(not_(inv_records.c.gone))
    if cond is not None:
        q = q.where(cond)
    q = q.order_by(inv_records.c.id.desc() if order == "desc" else inv_records.c.id).limit(limit).offset(offset)
    with db.engine.connect() as c:
        out = [json.loads(r[0]) for r in c.execute(q)]
    return [{k: r[k] for k in fields if k in r} for r in out] if fields else out


def count(db: Any) -> int:
    with db.engine.connect() as c:
        return c.execute(select(func.count()).select_from(inv_records).where(not_(inv_records.c.gone))).scalar_one()


# ---- saving ------------------------------------------------------------------------------------------------
class Refused(ValueError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def _blank(prop: dict) -> dict:
    t = prop.get("type", "SINGLE_LINE_TEXT")
    if t in LISTS:
        d = prop.get("defaultValue")
        return {"type": t, "value": list(d) if t in ("CHECK_BOX", "MULTI_SELECT") and isinstance(d, list) else []}
    d = prop.get("defaultValue")
    return {"type": t, "value": d if isinstance(d, str) else ""}


def _set(db: Any, rec: dict, changes: dict[str, Any], props: dict[str, dict]) -> None:
    def cell(old: dict | None, prop: dict | None, new: Any) -> dict:
        t = (old or {}).get("type") or (prop or {}).get("type") or "SINGLE_LINE_TEXT"
        v = new.get("value") if isinstance(new, dict) else new
        if t == "FILE":
            v = [_file(db, rec, x) for x in v or []]
        elif t in LISTS and t != "SUBTABLE":
            v = list(v or [])
        elif t != "SUBTABLE":
            v = "" if v is None else str(v)
        return {"type": t, "value": v}
    for code, new in changes.items():
        if code not in rec and code not in props:
            raise Refused(400, "GAIA_IQ11", f"the car record has no field '{code}'")
        old, prop = rec.get(code), props.get(code) or {}
        t = (old or {}).get("type") or prop.get("type")
        if t == "CALC" or prop.get("expression"):
            raise Refused(400, "CB_VA01", f"'{code}' fills itself in from a formula")
        if t != "SUBTABLE":
            rec[code] = cell(old, prop, new)
            continue
        cols = prop.get("fields") or {}
        was = {str(x["id"]): x for x in (old or {}).get("value") or []}
        rows, nxt = [], max([int(i) for i in was if i.isdigit()] + [_max_row(db)]) + 1
        first = nxt
        for x in (new or {}).get("value") or []:
            o = was.get(str(x.get("id") or ""))
            if o is None:
                o, nxt = {"id": str(nxt), "value": {c: _blank(p) for c, p in cols.items()}}, nxt + 1
            vals = dict(o["value"])
            for c2, v2 in (x.get("value") or {}).items():
                if (cols.get(c2) or {}).get("expression") or (vals.get(c2) or {}).get("type") == "CALC":
                    continue
                vals[c2] = cell(vals.get(c2), cols.get(c2), v2)
            rows.append({"id": o["id"], "value": vals})
        rec[code] = {"type": "SUBTABLE", "value": rows}
        if nxt > first:
            db.put(ROWS, str(nxt))


ROWS = "inv:max_row"  # table row numbers are never used twice: Jimmy saves things about a step by its row number


def _max_row(db: Any) -> int:
    return int(db.get(ROWS) or FIRST_ID)


def _file(db: Any, rec: dict, x: dict) -> dict:
    key = x.get("fileKey", "")
    with db.engine.connect() as c:
        f = c.execute(select(inv_files).where(inv_files.c.key == key)).first()
    if f is None:
        raise Refused(400, "GAIA_BL01", "that file isn't in Jimmy's storage")
    return {"fileKey": key, "name": f.name, "contentType": f.content_type, "size": str(f.size or 0)}


def _work_out(db: Any, rec: dict, props: dict[str, dict]) -> None:
    if not calcfields.formulas(props):
        return
    off = set(json.loads(db.get(CALC_OFF) or "[]"))
    for key, got in calcfields.work_out(rec, props, off).items():
        table, _, col = key.rpartition(".")
        if table:
            for row, v in zip((rec.get(table) or {}).get("value") or [], got):
                row["value"][col] = {"type": props[table]["fields"][col]["type"], "value": v}
        else:
            rec[key] = {"type": props[key]["type"], "value": got}


def _stamp(rec: dict, props: dict, revision: int, now: datetime, new: bool = False) -> None:
    rec["$revision"] = {"type": "__REVISION__", "value": str(revision)}
    for code, p in {**{c: p for c, p in props.items()}, **{c: f for c, f in rec.items() if isinstance(f, dict)}}.items():
        if p.get("type") == "UPDATED_TIME" or (new and p.get("type") == "CREATED_TIME"):
            rec[code] = {"type": p["type"], "value": f"{now:%Y-%m-%dT%H:%M:%SZ}"}


def save(db: Any, changes: dict[int, dict], revisions: dict[int, str] | None = None) -> dict[int, int]:
    """Change records: all of them or none. Returns their new revisions."""
    props, now, out = form(db), datetime.now(timezone.utc), {}
    codes = _indexed(db)
    with _write:
        ready = []
        with db.engine.connect() as c:
            rows = {r.id: r for r in c.execute(select(inv_records).where(inv_records.c.id.in_(list(changes)), not_(inv_records.c.gone)))}
        for i, ch in changes.items():
            if i not in rows:
                raise Refused(404, "GAIA_RE01", f"there is no car record {i}")
            want = (revisions or {}).get(i)
            if want not in (None, "", "-1") and int(want) != rows[i].revision:
                raise Refused(409, "GAIA_CO02", "someone else changed this car a moment ago")
            old = json.loads(rows[i].record)
            rec = json.loads(rows[i].record)
            _set(db, rec, ch, props)
            _work_out(db, rec, props)
            _stamp(rec, props, rows[i].revision + 1, now)
            ready.append((i, rows[i].revision, old, rec))
        with db.engine.begin() as c:
            for i, rev, old, rec in ready:
                # (the revision again: the hourly run may have saved this car since it was read above)
                n = c.execute(update(inv_records).where(inv_records.c.id == i, inv_records.c.revision == rev).values(
                    revision=rev + 1, record=json.dumps(rec, separators=(",", ":")), updated=now)).rowcount
                if n != 1:
                    raise Refused(409, "GAIA_CO02", "someone else changed this car a moment ago")
                rows2 = [{"ts": now, "rec_id": i, "code": k[:128], "old": json.dumps((old.get(k) or {}).get("value")),
                          "new": json.dumps(v.get("value"))} for k, v in rec.items()
                         if not k.startswith("$") and v.get("type") != "UPDATED_TIME" and v.get("value") != (old.get(k) or {}).get("value")]
                if rows2:
                    c.execute(insert(inv_changes), rows2)
                out[i] = rev + 1
            _index(c, [r for *_, r in ready], codes)
    return out


def add(db: Any, values: dict[str, Any]) -> int:
    """A new car record. Every field on the form is there, blank unless given, like a record made in Kintone."""
    props, now = form(db), datetime.now(timezone.utc)
    codes = _indexed(db)
    with _write:
        with db.engine.connect() as c:
            top = c.execute(select(func.max(inv_records.c.id))).scalar() or 0
        i = max(int(top) + 1, FIRST_ID)
        rec: dict[str, Any] = {k: _blank(p) for k, p in props.items() if p.get("type") not in NOT_VALUES}
        rec["$id"] = {"type": "__ID__", "value": str(i)}
        for k, p in props.items():
            if p.get("type") == "RECORD_NUMBER":
                rec[k] = {"type": "RECORD_NUMBER", "value": str(i)}
        _set(db, rec, values, props)
        _work_out(db, rec, props)
        _stamp(rec, props, 1, now, new=True)
        with db.engine.begin() as c:
            c.execute(insert(inv_records).values(id=i, revision=1, record=json.dumps(rec, separators=(",", ":")), source=JIMMY,
                                                 updated=now, gone=False))
            c.execute(insert(inv_changes).values(ts=now, rec_id=i, code="$id", old="null", new=json.dumps(str(i))))
            _index(c, [rec], codes)
    return i


# ---- the client RealKintone talks to -------------------------------------------------------------------------
class Client:
    """Stands in for httpx.Client: Jimmy's own records once the switch is made, Kintone itself until then."""

    def __init__(self, cfg: Any, db: Any, files: Any = None, web: Callable[[], httpx.Client] | None = None):
        self.cfg, self.db, self.files = cfg, db, files
        self._make_web, self._web = web, None

    @property
    def web(self) -> httpx.Client:
        """Kintone itself, whatever the setting says (carcopy.py copies from it)."""
        if self._web is None:
            self._web = self._make_web() if self._make_web else httpx.Client(
                base_url=f"https://{self.cfg.kintone_domain}", headers={"X-Cybozu-API-Token": self.cfg.kintone_token}, timeout=30)
        return self._web

    def get(self, path: str, params: dict | None = None) -> httpx.Response:
        if not in_jimmy(self.db):
            return self.web.get(path, params=params)
        return self._answer("GET", path, lambda: self._get(path, params or {}))

    def put(self, path: str, json: dict) -> httpx.Response:  # noqa: A002  (httpx's own name)
        if not in_jimmy(self.db):
            return self.web.put(path, json=json)
        return self._answer("PUT", path, lambda: self._put(path, json))

    def post(self, path: str, json: dict | None = None, files: dict | None = None) -> httpx.Response:  # noqa: A002
        if not in_jimmy(self.db):
            return self.web.post(path, files=files) if files else self.web.post(path, json=json)
        return self._answer("POST", path, lambda: self._post(path, json or {}, files or {}))

    def _answer(self, method: str, path: str, do: Callable[[], Any]) -> httpx.Response:
        req = httpx.Request(method, f"https://jimmy.invalid{path}")
        try:
            got = do()
        except Refused as e:
            return httpx.Response(e.status, json={"code": e.code, "message": str(e)}, request=req)
        except BadQuery as e:
            return httpx.Response(400, json={"code": "CB_VA01", "message": f"Jimmy can't search for: {e}"}, request=req)
        return got if isinstance(got, httpx.Response) else httpx.Response(200, json=got, request=req)

    def _app(self, app: Any) -> None:
        if str(app) != str(self.cfg.kintone_car_app):
            raise Refused(404, "GAIA_AP01", f"Jimmy only keeps the Inventory records, not app {app}")

    def _get(self, path: str, p: dict) -> Any:
        if path == "/k/v1/file.json":
            return self._file(str(p.get("fileKey", "")))
        self._app(p.get("app"))
        if path == "/k/v1/records.json":
            return {"records": search(self.db, str(p.get("query", "")), [v for k, v in p.items() if k.startswith("fields[")] or None)}
        if path == "/k/v1/record.json":
            rec = get_record(self.db, p.get("id"))
            if rec is None:
                raise Refused(404, "GAIA_RE01", f"there is no car record {p.get('id')}")
            return {"record": rec}
        if path == "/k/v1/app/form/layout.json":
            return {"layout": json.loads(self.db.get(LAYOUT) or "[]")}
        if path == "/k/v1/app/form/fields.json":
            return {"properties": form(self.db)}
        raise Refused(404, "GAIA_NO01", path)

    def _put(self, path: str, body: dict) -> Any:
        self._app(body.get("app"))
        if path == "/k/v1/record.json":
            i = int(body["id"])
            return {"revision": str(save(self.db, {i: body["record"]}, {i: body.get("revision")})[i])}
        if path == "/k/v1/records.json":
            got = save(self.db, {int(x["id"]): x["record"] for x in body["records"]})
            return {"records": [{"id": str(i), "revision": str(r)} for i, r in got.items()]}
        raise Refused(404, "GAIA_NO01", path)

    def _post(self, path: str, body: dict, files: dict) -> Any:
        if path == "/k/v1/file.json":
            name, blob, ctype = files["file"]
            key = "jf-" + hashlib.sha256(f"{name}|{datetime.now(timezone.utc).isoformat()}".encode() + blob).hexdigest()[:40]
            put_file(self.db, self.files, {"key": key, "rec_id": None, "kintone_key": "", "name": name, "content_type": ctype,
                                           "size": len(blob)}, blob, new=True)
            return {"fileKey": key}
        self._app(body.get("app"))
        if path == "/k/v1/record.json":
            return {"id": str(add(self.db, body["record"])), "revision": "1"}
        raise Refused(404, "GAIA_NO01", path)

    def _file(self, key: str) -> httpx.Response:
        with self.db.engine.connect() as c:
            f = c.execute(select(inv_files).where(inv_files.c.key == key)).first()
        if f is None:
            raise Refused(404, "GAIA_BL01", "no such file")
        if f.storage_key:
            return httpx.Response(200, content=self.files.get(f.storage_key),
                                  headers={"content-type": f.content_type or "application/octet-stream"})
        return self.web.get("/k/v1/file.json", params={"fileKey": f.kintone_key})  # not copied yet


def storage_key(f: dict) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", f["name"])[-80:] or "file"
    return f"kintone-files/{f['rec_id'] or 'new'}/{f['key'][3:15]}-{safe}"


def put_file(db: Any, files: Any, f: dict, blob: bytes, new: bool = False) -> None:
    where = storage_key(f)
    files.put(where, blob, f["content_type"] or "application/octet-stream")
    vals = {"storage_key": where, "copied_at": datetime.now(timezone.utc), "error": None}
    with db.engine.begin() as c:
        c.execute(insert(inv_files).values(**f, tries=0, **vals) if new else update(inv_files).where(inv_files.c.key == f["key"]).values(**vals))
