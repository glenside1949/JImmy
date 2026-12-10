"""Analysis copy of Kintone in Jimmy's Postgres (Marc, Dec 10: "a backup
database ... easier to pull from than Kintone").

Every hourly run writes the current state of each car, recon step and person
into plain tables: cars_current, steps_current, people_current. Only rows that
changed are written. Sold cars drop out of Kintone's open-car query, so rows
are never deleted: in_open_list turns false and last_seen stops moving.

Together with Jimmy's own tables (events = full history of every change and
message, messages, estimates, photos, transport_jobs) this is what reports and
dashboards should read. Connect Metabase or Looker Studio with a read-only
database user (see docs/analytics.md). The nightly offsite backup stays as the
disaster-recovery copy.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import typing
from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Column, Date, DateTime, Float, Integer, String, Table, Text, select, update

from .db import metadata
from .models import Car, Person, Snapshot, Step

_TYPES = {date: Date, datetime: DateTime(timezone=True), float: Float, int: Integer, bool: Boolean, str: Text}
_SKIP = {"steps"}


def _coltype(tp: Any) -> Any:
    args = [a for a in typing.get_args(tp) if a is not type(None)] or [tp]
    base = args[0]
    return _TYPES.get(base, Text)


def _fields(cls: type) -> list[tuple[str, Any]]:
    hints = typing.get_type_hints(cls)
    return [(f.name, hints[f.name]) for f in dataclasses.fields(cls) if f.name not in _SKIP]


def _table(name: str, cls: type, key: str) -> Table:
    cols = [Column(key, String(120), primary_key=True)]
    for fname, tp in _fields(cls):
        if fname == "id":
            continue
        t = _coltype(tp)
        if typing.get_origin(tp) in (dict, list) or typing.get_origin(_strip_opt(tp)) in (dict, list):
            t = Text  # stored as JSON text
        cols.append(Column(fname, t))
    cols += [Column("in_open_list", Boolean), Column("first_seen", DateTime(timezone=True)),
             Column("last_seen", DateTime(timezone=True)), Column("row_hash", String(32))]
    return Table(name, metadata, *cols)


def _strip_opt(tp: Any) -> Any:
    args = [a for a in typing.get_args(tp) if a is not type(None)]
    return args[0] if len(args) == 1 else tp


cars_current = _table("cars_current", Car, "car_id")
steps_current = _table("steps_current", Step, "step_id")
people_current = _table("people_current", Person, "person_id")


def _row(obj: Any, key: str) -> dict:
    out = {}
    for fname, _ in _fields(type(obj)):
        v = getattr(obj, fname)
        if isinstance(v, (dict, list)):
            v = json.dumps(v, sort_keys=True)
        out[key if fname == "id" else fname] = v
    return out


def _hash(r: dict) -> str:
    return hashlib.sha256(json.dumps(r, sort_keys=True, default=str).encode()).hexdigest()[:32]


def sync(db: Any, snap: Snapshot, now: datetime) -> dict[str, int]:
    """Write what changed since the last run. Returns rows written per table."""
    out = {}
    people = [p for p in snap.vendors + snap.team]
    for table, key, objs in ((cars_current, "car_id", snap.cars),
                             (steps_current, "step_id", [s for c in snap.cars for s in c.steps]),
                             (people_current, "person_id", people)):
        kc = table.c[key]
        with db.engine.begin() as c:
            have = {r[0]: (r[1], r[2]) for r in c.execute(select(kc, table.c.row_hash, table.c.in_open_list))}
            seen, n = set(), 0
            for o in objs:
                r = _row(o, key)
                if table is people_current:
                    r[key] = f"{o.kind}:{o.name}"
                h = _hash(r)
                seen.add(r[key])
                if r[key] in have:
                    if have[r[key]] != (h, True):
                        c.execute(update(table).where(kc == r[key]).values(**r, row_hash=h, in_open_list=True,
                                                                             last_seen=now))
                        n += 1
                    else:
                        c.execute(update(table).where(kc == r[key]).values(last_seen=now))
                else:
                    c.execute(table.insert().values(**r, row_hash=h, in_open_list=True, first_seen=now, last_seen=now))
                    n += 1
            gone = [k for k, (_, open_) in have.items() if k not in seen and open_]
            if gone:
                c.execute(update(table).where(kc.in_(gone)).values(in_open_list=False))
            out[table.name] = n + len(gone)
    return out
