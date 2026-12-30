"""Kintone -> Jimmy: copy every car record, check the copy, switch over (Marc, Dec 30: "get rid of Kintone next week").

Settings > Kintone & Jimmy Lists > Move off Kintone (owners). In order:
1. Start copying. The 15-minute run (cli.py reports) then copies the form, every car record of any status (sold ones too),
   the attached files (cars in stock first, then the newest), and the comments on each record. Afterwards it keeps up:
   whatever changed in Kintone since the last look, and files that are new. Kintone is only read, never changed.
   Kintone allows 10,000 questions a day per app, and Jimmy's normal work needs some, so the copy stops at DAY_LIMIT.
2. The check: the same car read both ways, from Kintone and from the copy, through the code every screen uses. Cars in
   stock and pending are compared field by field, the number of records must agree, and every formula is worked out and
   compared with Kintone's answer.
3. Switch: catch up, check again, and only if every car matches flip carbook.KEY. Kintone isn't touched and can be gone
   back to; what was changed in Jimmy meanwhile isn't in Kintone, and the page says which cars.
4. After the switch: the page lists cars someone still changed or added in Kintone, and says when nothing is left there
   that Jimmy doesn't have, so the Kintone account can be cancelled.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from html import escape
from typing import TYPE_CHECKING, Any

import httpx
from fastapi import Request
from sqlalchemy import func, not_, select, update

from . import calcfields, carbook as B

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

ON = "setting:car_copy"  # "1" once an owner pressed Start copying
STATE = "carcopy:state"
CHECK = "carcopy:check"
SWITCHED = "carcopy:switched"
LOCK = "carcopy:lock"
DAY_LIMIT = 6000
RUN_SECONDS = 480
FILE_TRIES = 3
CHECK_HOURS = 6
PATH = "/dashboard/settings/kintone-move"


class Stop(Exception):
    """Out of time or out of today's questions: carry on next run."""


class Trouble(RuntimeError):
    pass


def state(j: "Jimmy") -> dict[str, Any]:
    return json.loads(j.db.get(STATE) or "{}")


def _keep(j: "Jimmy", **ch: Any) -> dict[str, Any]:
    s = {**state(j), **ch}
    j.db.put(STATE, json.dumps(s))
    return s


def client(j: "Jimmy") -> B.Client | None:
    c = getattr(getattr(j, "kintone_raw", None), "http", None)
    return c if isinstance(c, B.Client) else None


class _Asker:
    """Reads Kintone, counting questions for the day."""

    def __init__(self, j: "Jimmy", seconds: float):
        self.j, self.web, self.app = j, client(j).web, j.cfg.kintone_car_app
        self.until = time.monotonic() + seconds
        s = state(j)
        self.day = datetime.now(timezone.utc).date().isoformat()
        self.n = s.get("asked", 0) if s.get("asked_day") == self.day else 0

    def save(self) -> None:
        _keep(self.j, asked=self.n, asked_day=self.day)

    def get(self, path: str, params: dict[str, Any], limit: bool = True) -> httpx.Response:
        if limit and (self.n >= DAY_LIMIT or time.monotonic() > self.until):
            raise Stop
        self.n += 1
        try:
            return self.web.get(path, params=params)
        except httpx.HTTPError as e:
            raise Trouble(f"couldn't reach Kintone: {e.__class__.__name__}") from e

    def json(self, path: str, params: dict[str, Any], limit: bool = True) -> dict:
        from .kintone import KintoneError, _check
        r = self.get(path, params, limit)
        try:
            _check(r, "copying")
        except KintoneError as e:
            raise Trouble(str(e)) from e
        return r.json()

    def records(self, query: str, fields: list[str] | None = None, limit: bool = True) -> list[dict]:
        p = {"app": self.app, "query": query, **{f"fields[{i}]": c for i, c in enumerate(fields or [])}}
        return self.json("/k/v1/records.json", p, limit)["records"]


# ---- the copy ---------------------------------------------------------------------------------------------------
def copy_form(j: "Jimmy", a: _Asker) -> dict[str, dict]:
    props = a.json("/k/v1/app/form/fields.json", {"app": a.app}, limit=False).get("properties") or {}
    if not props:
        raise Trouble("Kintone gave no list of fields")
    status = {**j.kintone_raw.fm["car"]}["status"]
    opts = (props.get(status) or {}).get("options")
    if isinstance(opts, dict) and not any(o.strip().upper() in ("VOID", "VOIDED") for o in opts):
        opts["VOIDED"] = {"label": "VOIDED", "index": str(len(opts))}  # Jimmy uses it for an undone purchase
    j.db.put(B.FORM, json.dumps(props))
    r = a.get("/k/v1/app/form/layout.json", {"app": a.app}, limit=False)  # only for the order of fields on Edit all fields
    if r.status_code < 400:
        j.db.put(B.LAYOUT, json.dumps(r.json().get("layout") or []))
    return props


def _time_code(j: "Jimmy") -> str:
    """Kintone's own Updated datetime field."""
    with j.db.engine.connect() as c:
        r = c.execute(select(B.inv_records.c.record).where(B.inv_records.c.source == B.KINTONE).limit(1)).first()
    rec = json.loads(r[0]) if r else {}
    return next((k for k, f in rec.items() if isinstance(f, dict) and f.get("type") == "UPDATED_TIME"), "")


def _all(j: "Jimmy", a: _Asker) -> int:
    """Every record, by record number, carrying on from where the last run stopped."""
    n = 0
    while True:
        last = state(j).get("last_id", 0)
        recs = a.records(f"$id > {last} order by $id asc limit 500")
        if not recs:
            return n
        n += B.store_copies(j.db, recs)
        _keep(j, last_id=B._row_id(recs[-1]))


def catch_up(j: "Jimmy", a: _Asker, limit: bool = True) -> int:
    """What changed in Kintone since the last look (a few minutes' overlap, Kintone's clock is to the minute)."""
    s, code = state(j), _time_code(j)
    began = datetime.now(timezone.utc)
    since = datetime.fromisoformat(s["looked"]) - timedelta(minutes=5)
    n, last = 0, 0
    q = f'{code} >= "{since:%Y-%m-%dT%H:%M:00Z}" and ' if code else ""  # without that field: everything again
    while recs := a.records(f"{q}$id > {last} order by $id asc limit 500", limit=limit):
        n += B.store_copies(j.db, recs)
        last = B._row_id(recs[-1])
    _keep(j, looked=began.isoformat())
    return n


def find_deleted(j: "Jimmy", a: _Asker, limit: bool = True) -> int:
    """Records deleted in Kintone: kept here, on no list."""
    last, there = 0, set()
    while recs := a.records(f"$id > {last} order by $id asc limit 500", ["$id"], limit=limit):
        there |= {B._row_id(r) for r in recs}
        last = B._row_id(recs[-1])
    t = B.inv_records
    with j.db.engine.begin() as c:
        have = [i for (i,) in c.execute(select(t.c.id).where(t.c.source == B.KINTONE, not_(t.c.gone)))]
        gone = [i for i in have if i not in there]
        for n in range(0, len(gone), 500):
            c.execute(update(t).where(t.c.id.in_(gone[n:n + 500])).values(gone=True))
    _keep(j, deleted_day=a.day)
    return len(gone)


def _open_ids(j: "Jimmy") -> list[int]:
    return [B._row_id(r) for r in B.search(j.db, 'status in ("IN STOCK", "PENDING") order by $id asc limit 5000')]


def _kept_safe(j: "Jimmy") -> bool:
    """Files only count as copied in the online storage: the server's own disk is wiped at every update."""
    from .photos import LocalPhotoStore
    return not isinstance(j.photo_store, LocalPhotoStore)


def _file(a: _Asker, key: str) -> httpx.Response:
    r = a.get("/k/v1/file.json", {"fileKey": key})
    if r.status_code in (429, 500, 502, 503, 504):  # Kintone is busy, not this file: stop and try again next run
        raise Trouble(f"Kintone said {r.status_code} for a file")
    return r


def copy_files(j: "Jimmy", a: _Asker) -> int:
    t, n, first = B.inv_files, 0, _open_ids(j)
    while True:
        q = select(t).where(t.c.storage_key.is_(None), t.c.tries < FILE_TRIES)
        with j.db.engine.connect() as c:
            rows = c.execute(q.where(t.c.rec_id.in_(first)).limit(50)).all() or c.execute(q.order_by(t.c.rec_id.desc()).limit(50)).all()
        if not rows:
            return n
        for f in rows:
            r = _file(a, f.kintone_key)
            if r.status_code >= 400 and f.rec_id:  # the key may have changed since: read the record again, once
                for rec in a.records(f"$id = {f.rec_id} order by $id asc limit 1"):
                    B.fresh_keys(j.db, rec)
                with j.db.engine.connect() as c:
                    key = c.execute(select(t.c.kintone_key).where(t.c.key == f.key)).scalar()
                if key != f.kintone_key:
                    r = _file(a, key)
            size_ok = not f.size or len(r.content) == f.size
            if r.status_code < 400 and size_ok:
                B.put_file(j.db, j.photo_store, dict(f._mapping), r.content)
                n += 1
                continue
            why = f"Kintone said {r.status_code}" if r.status_code >= 400 else f"{len(r.content)} bytes came, {f.size} expected"
            with j.db.engine.begin() as c:
                c.execute(update(t).where(t.c.key == f.key).values(tries=f.tries + 1, error=why))


def copy_comments(j: "Jimmy", a: _Asker) -> int:
    t, n = B.inv_records, 0
    while True:
        with j.db.engine.connect() as c:
            ids = [i for (i,) in c.execute(select(t.c.id).where(t.c.source == B.KINTONE, t.c.comments.is_(None), not_(t.c.gone))
                                           .order_by(t.c.id.desc()).limit(100))]
        if not ids:
            return n
        for i in ids:
            got: list[dict] = []
            while True:
                r = a.get("/k/v1/record/comments.json", {"app": a.app, "record": i, "order": "asc", "offset": len(got), "limit": 10})
                if r.status_code >= 400:  # comments are off in this app, or the token may not read them
                    _keep(j, comments_error=f"Kintone said {r.status_code}: {r.text[:160]}")
                    return n
                page = r.json().get("comments") or []
                got += page
                if not r.json().get("newer") or not page:
                    break
            with j.db.engine.begin() as c:
                c.execute(update(t).where(t.c.id == i).values(comments=json.dumps(got)))
            n += 1


def tick(j: "Jimmy", seconds: float = RUN_SECONDS) -> str:
    """The 15-minute run's share of the copy. Before the switch it copies and keeps up; after it, only files and comments."""
    if j.db.get(ON) != "1" or client(j) is None:
        return "off"
    now = datetime.now(timezone.utc)
    lock = j.db.get(LOCK) or ""
    if lock and datetime.fromisoformat(lock) > now:
        return "already running"
    j.db.put(LOCK, (now + timedelta(seconds=seconds * 2)).isoformat())
    a, did = _Asker(j, seconds), {}
    try:
        if not B.in_jimmy(j.db):
            if not state(j).get("records_done"):
                if not state(j).get("looked"):
                    _keep(j, looked=now.isoformat())  # changes made while the first copy runs are caught up below
                copy_form(j, a)
                did["records"] = _all(j, a)
                _keep(j, records_done=now.isoformat())
            else:
                copy_form(j, a)
            did["changed"] = catch_up(j, a)
            if state(j).get("deleted_day") != a.day:
                did["deleted"] = find_deleted(j, a)
            r = json.loads(j.db.get(CHECK) or "{}")
            if not r or now - datetime.fromisoformat(r["at"]) > timedelta(hours=CHECK_HOURS):
                check(j, a)
        if _kept_safe(j):
            did["files"] = copy_files(j, a)
        did["comments"] = copy_comments(j, a)
        _keep(j, error="")
    except Stop:
        _keep(j, error="")
    except Exception as e:  # noqa: BLE001  (tried again next run; the page shows why)
        _keep(j, error=f"{e}"[:400], error_at=now.isoformat())
        j.db.log("car_copy_failed", error=repr(e)[:400])
    finally:
        a.save()
        j.db.put(LOCK, "")
    if any(did.values()):
        j.db.log("car_copy", **{k: v for k, v in did.items() if v})
    return ", ".join(f"{k} {v}" for k, v in did.items()) or "carrying on next time"


# ---- where it stands ------------------------------------------------------------------------------------------------
def progress(j: "Jimmy") -> dict[str, int]:
    r, f = B.inv_records, B.inv_files
    with j.db.engine.connect() as c:
        def n(q: Any) -> int:
            return c.execute(q).scalar_one()
        rec = select(func.count()).select_from(r).where(not_(r.c.gone))
        fil = select(func.count()).select_from(f)
        return {"records": n(rec), "files": n(fil), "copied": n(fil.where(f.c.storage_key.isnot(None))),
                "bytes": n(select(func.coalesce(func.sum(f.c.size), 0))),
                "failed": n(fil.where(f.c.storage_key.is_(None), f.c.tries >= FILE_TRIES)),
                "comments": n(rec.where(r.c.source == B.KINTONE, r.c.comments.isnot(None))),
                "from_kintone": n(rec.where(r.c.source == B.KINTONE)), "added": n(rec.where(r.c.source == B.JIMMY))}


# ---- the check ---------------------------------------------------------------------------------------------------------
class _Copy(B.Client):
    """The copy, whatever the setting says."""

    def get(self, path: str, params: dict | None = None) -> httpx.Response:
        return self._answer("GET", path, lambda: self._get(path, params or {}))


def _both(j: "Jimmy") -> tuple[Any, Any]:
    from .kintone import RealKintone
    c = client(j)
    return RealKintone(j.cfg, c.web), RealKintone(j.cfg, _Copy(j.cfg, j.db, c.files))


def _strip(v: Any) -> Any:
    """Leave out file keys: the copy has its own."""
    if isinstance(v, dict):
        return {k: _strip(x) for k, x in v.items() if k != "key"}
    return [_strip(x) for x in v] if isinstance(v, list) else v


def _differs(a: Any, b: Any) -> list[str]:
    import dataclasses
    x, y = _strip(dataclasses.asdict(a)), _strip(dataclasses.asdict(b))
    out = [k for k in x if k not in ("details", "steps", "purchase") and x[k] != y[k]]
    out += [k for k in {**x["details"], **y["details"]} if x["details"].get(k) != y["details"].get(k)]
    out += [k for k in {**x["purchase"], **y["purchase"]} if x["purchase"].get(k) != y["purchase"].get(k)]
    return out + (["recon steps"] if x["steps"] != y["steps"] else [])


def check_formulas(j: "Jimmy", recs: list[dict]) -> tuple[int, dict[str, str]]:
    """(formulas on the form, the ones Jimmy can't be trusted with -> why). A formula is only trusted when it gave Kintone's
    own answer on every car it was tried on, and at least one of those answers wasn't blank or 0."""
    props = B.form(j.db)
    fs = calcfields.formulas(props)
    bad: dict[str, str] = {}
    seen: set[str] = set()

    def same(a: str, b: str) -> bool:
        if a == b:
            return True
        try:
            return abs(float(a) - float(b)) < 0.005
        except ValueError:
            return False
    for rec in recs:
        got = calcfields.work_out(rec, props)
        for key in fs:
            table, _, col = key.rpartition(".")
            want = [(row["value"].get(col) or {}).get("value") for row in (rec.get(table) or {}).get("value") or []] if table else [
                (rec.get(key) or {}).get("value")]
            if key not in got:
                bad.setdefault(key, "a formula Jimmy doesn't know how to work out")
                continue
            ans = got[key] if table else [got[key]]
            if any(not same(str(w or ""), str(x or "")) for w, x in zip(want, ans)):
                bad.setdefault(key, f"Jimmy got {', '.join(map(str, ans))}, Kintone has {', '.join(str(w or 'blank') for w in want)}")
            elif any(str(w or "0") not in ("0", "") for w in want):
                seen.add(key)
    for key in fs:
        if key not in seen:
            bad.setdefault(key, "no car in stock has it filled in, so it couldn't be checked")
    return len(fs), bad


def check(j: "Jimmy", a: _Asker | None = None) -> dict[str, Any]:
    """Kintone against the copy, right now."""
    mine, a = a is None, a or _Asker(j, 120)
    props = copy_form(j, a)
    catch_up(j, a, limit=False)
    total = int(a.json("/k/v1/records.json", {"app": a.app, "query": "limit 1", "totalCount": "true"}, limit=False).get("totalCount") or 0)
    here = progress(j)["from_kintone"]
    if here != total:  # someone deleted a record since the daily look
        find_deleted(j, a, limit=False)
        here = progress(j)["from_kintone"]
    if mine:
        a.save()
    live, copy = _both(j)
    x, y = {c.id: c for c in live.snapshot().cars}, {c.id: c for c in copy.snapshot().cars}
    y = {i: c for i, c in y.items() if i in x or int(i) < B.FIRST_ID}  # (cars added in Jimmy before going back to Kintone)
    bad = {(x.get(i) or y.get(i)).stock or i: (["not in the copy"] if i not in y else ["not in Kintone's stock list"]
           if i not in x else _differs(x[i], y[i])) for i in {**x, **y} if i not in x or i not in y or _differs(x[i], y[i])}
    since = j.today() - timedelta(days=60)  # sold cars, asked the way the sold pages ask (this also gets those searches ready)

    def sold(k: Any) -> dict[str, tuple]:
        return {r["car_id"]: (r["stock"], r["vin"], r["sold_date"]) for r in k.sold_records(since)}
    s1, s2 = sold(live), sold(copy)
    for i in {**s1, **s2}:
        if s1.get(i) != s2.get(i):
            bad.setdefault((s1.get(i) or s2.get(i))[0] or i, ["sold list"])
    c0 = next(iter(x.values()), None)
    if c0 is not None:
        copy.one_car(vin=c0.vin), copy.one_car(stock=c0.stock)
        copy.sale_cars([j.today()], j.today(), [])
        copy.sold_undated(since)
    n_f, off = check_formulas(j, [r for i in x if (r := B.get_record(j.db, i))])
    j.db.put(B.CALC_OFF, json.dumps(sorted(off)))
    other = [n for n in ("steps", "vendors", "team", "settings", "message_log", "date_log") if getattr(j.cfg, f"kintone_{n}_app", "")]
    out = {"at": datetime.now(timezone.utc).isoformat(), "kintone": total, "copy": here, "open": len(x), "sold": len(s1),
           "bad": {k: v[:8] for k, v in sorted(bad.items())}, "formulas": n_f,
           "off": {(props.get(k) or {}).get("label") or k: w for k, w in off.items()}, "other": other,
           "ok": bool(x) and not bad and here == total and not other}
    j.db.put(CHECK, json.dumps(out))
    j.db.log("car_copy_check", **{k: out[k] for k in ("kintone", "copy", "open", "sold", "ok")}, different=list(bad)[:50])
    return out


# ---- the switch ----------------------------------------------------------------------------------------------------------
def switch(j: "Jimmy", by: str) -> tuple[bool, str]:
    if B.in_jimmy(j.db):
        return True, "Jimmy already keeps the car records."
    if not state(j).get("records_done"):
        return False, "Not switched: every car has to be copied first."
    if j.cfg.read_only:
        return False, "Not switched: Jimmy is in read-only mode, so nobody could add or change a car anywhere. Turn that off first."
    r = check(j)
    if not r["ok"]:
        return False, "Not switched: the copy doesn't match Kintone yet. See the check below."
    j.db.put(SWITCHED, json.dumps({"at": datetime.now(timezone.utc).isoformat(), "by": by, "cars": r["kintone"]}))
    j.db.put(B.KEY, B.JIMMY)
    _fresh(j)
    j.db.log("car_records_switched", person=by, actor=by, to=B.JIMMY, records=r["kintone"], open=r["open"])
    return True, f"Done. Jimmy keeps the car records now: {r['kintone']:,} cars, {r['open']} of them in stock or pending."


def go_back(j: "Jimmy", by: str) -> str:
    if not B.in_jimmy(j.db):
        return "Jimmy already reads Kintone."
    cars = changed_here(j)
    n, added = len(cars), sum(i >= B.FIRST_ID for i in cars)
    j.db.put(B.KEY, B.KINTONE)
    _keep(j, records_done=None, last_id=0, looked=None)  # the copy is read again from the start before another switch
    _fresh(j)
    j.db.log("car_records_switched", person=by, actor=by, to=B.KINTONE, changed_in_jimmy=n, cars=sorted(cars)[:200])
    return (f"Jimmy reads and writes Kintone again. {n} car{'s' if n != 1 else ''} changed in Jimmy meanwhile"
            + (f", {added} of them added there" if added else "") + ": type those into Kintone.")


def _fresh(j: "Jimmy") -> None:
    j.kintone_raw.recent.clear()
    j.kintone_raw.refresh_fields()


def switched(j: "Jimmy") -> dict[str, Any]:
    return json.loads(j.db.get(SWITCHED) or "{}")


def changed_here(j: "Jimmy") -> dict[int, int]:
    """Record -> how many fields changed in Jimmy since the switch."""
    at = switched(j).get("at")
    if not at:
        return {}
    t = B.inv_changes
    with j.db.engine.connect() as c:
        return {i: n for i, n in c.execute(select(t.c.rec_id, func.count()).where(t.c.ts >= datetime.fromisoformat(at)).group_by(t.c.rec_id))}


def changed_there(j: "Jimmy") -> list[dict]:
    """Cars typed into Kintone after the switch: Jimmy no longer reads those, so someone has to know."""
    at, code = switched(j).get("at"), _time_code(j)
    if not at or not code:
        return []
    a = _Asker(j, 60)
    when = datetime.fromisoformat(at) + timedelta(minutes=1)
    recs = a.records(f'{code} >= "{when:%Y-%m-%dT%H:%M:00Z}" order by $id asc limit 500', limit=False)
    a.save()
    cf = j.kintone_raw.fm["car"]

    def v(r: dict, k: str) -> str:
        return str((r.get(cf[k]) or {}).get("value") or "")
    out = []
    for r in recs:
        mine = B.get_record(j.db, B._row_id(r))
        out.append({"id": B._row_id(r), "stock": v(r, "stock"), "ymm": " ".join(x for x in (v(r, "year"), v(r, "make"), v(r, "model")) if x),
                    "new": mine is None, "record": r})
    return out


def bring_in(j: "Jimmy", by: str) -> str:
    """Cars ADDED in Kintone after the switch. Changes to cars Jimmy has are never copied over his: a person decides."""
    new = [x for x in changed_there(j) if x["new"]]
    if not new:
        return "No new car in Kintone."
    B.store_copies(j.db, [x["record"] for x in new])
    _fresh(j)
    j.db.log("cars_brought_from_kintone", person=by, actor=by, cars=[x["stock"] for x in new])
    return f"Brought in {', '.join(x['stock'] or str(x['id']) for x in new)}."


def _backed_up(j: "Jimmy") -> bool:
    ev = j.db.events("backup_done", last=1)
    d = (ev[-1].get("data") or {}) if ev else {}
    at = switched(j).get("at")
    if not ev or not at or not d.get("verified"):
        return False
    ts = ev[-1]["ts"]
    return (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)) > datetime.fromisoformat(at)


def before_cancelling(j: "Jimmy") -> list[tuple[bool, str]]:
    """What has to be true before the Kintone account can go."""
    p, s = progress(j), state(j)
    left = p["files"] - p["copied"]
    comments = p["comments"] >= p["from_kintone"]
    return [
        (B.in_jimmy(j.db), "Jimmy keeps the car records"),
        (p["files"] > 0 and left == 0, f"{p['copied']:,} of {p['files']:,} attached files copied"
         + (f" ({p['failed']:,} couldn't be read)" if p["failed"] else "")),
        (comments, f"Comments read on {p['comments']:,} of {p['from_kintone']:,} records"
         + (f" ({s['comments_error']})" if s.get("comments_error") and not comments else "")),
        (_backed_up(j), "A night's backup with all of it, read back and checked"),
    ]


# ---- the page --------------------------------------------------------------------------------------------------------------
CSS = """<style>.mv{max-width:860px;margin:auto}.mv ol,.mv ul{padding-left:20px}.mv li{margin:6px 0}.mv .big{font-size:22px;font-weight:700}
.mv table{border-collapse:collapse;width:100%}.mv td,.mv th{text-align:left;padding:6px 8px;border-bottom:1px solid #eee;vertical-align:top;font-size:14px}
.mv ul.todo{list-style:none;padding-left:0}.mv .yes{color:#1b5e20}.mv .no{color:#a15c00}</style>"""


def _when(j: "Jimmy", iso: str) -> str:
    from .util import fmt_time
    return fmt_time(j.cfg, datetime.fromisoformat(iso))


def _button(action: str, text: str, ask: str = "", cls: str = "") -> str:
    q = f" onsubmit=\"return confirm('{escape(ask, quote=True)}')\"" if ask else ""
    return (f"<form method=post action='{PATH}' style='margin:10px 0'{q}><input type=hidden name=action value={action}>"
            f"<button{f' class={cls}' if cls else ''}>{escape(text)}</button></form>")


def body(j: "Jimmy", msg: str = "") -> str:
    from . import shell
    h = [CSS, "<div class=mv>", "<p><a href='/dashboard/settings/connections'>&larr; Kintone &amp; Jimmy Lists</a></p>"]
    if msg:
        h.append(f"<p class='flash{' err' if msg.startswith('Not') else ''}'>{escape(msg)}</p>")
    if client(j) is None:
        return "".join(h) + shell.empty("car", "Practice mode", "Jimmy is showing sample cars, so there is no Kintone to move from.") + "</div>"
    s, p, on, mine = state(j), progress(j), j.db.get(ON) == "1", B.in_jimmy(j.db)
    now = "Jimmy keeps the car records" if mine else "Kintone keeps the car records"
    h.append(f"<div class=card><div class=big>{now}</div>")
    if mine:
        w = switched(j)
        h.append(f"<p>Switched {_when(j, w['at'])} by {escape(w['by'])}. Add new cars in Jimmy: <a href='/dashboard/inventory/add'>Add a car</a>. "
                 "Anything typed into Kintone now doesn't reach Jimmy.</p>")
    else:
        h.append("<p>Jimmy copies every car out of Kintone, sold ones too, with every field, attached file and comment. Once the copy matches, "
                 "you switch, and Jimmy stops using Kintone. Copying changes nothing in Kintone and nothing for the team.</p>")
        if not on:
            h.append(_button("start", "Start copying"))
    h.append("</div>")
    if s.get("error"):
        h.append(f"<div class='card'><b class=no>The last run stopped:</b> {escape(s['error'])}<br><small>Jimmy tries again every 15 minutes.</small></div>")
    if on or p["records"]:
        done = s.get("records_done")
        h.append("<h2>The copy</h2><div class=card><table>"
                 f"<tr><td>Car records</td><td><b>{p['from_kintone']:,}</b>{'' if done else ' so far, still copying'}</td></tr>"
                 f"<tr><td>Attached files</td><td><b>{p['copied']:,}</b> of {p['files']:,}, {p['bytes'] / 1e9:,.1f} GB in all"
                 + ("" if _kept_safe(j) else " · <b class=no>photo storage isn't set up in Render (BACKUP settings), so none are copied</b>")
                 + (f" · {p['failed']:,} couldn't be read" if p["failed"] else "") + "</td></tr>"
                 f"<tr><td>Comments on records</td><td>read on {p['comments']:,} of {p['from_kintone']:,} records</td></tr>"
                 + (f"<tr><td>Cars added in Jimmy</td><td>{p['added']:,}</td></tr>" if p["added"] else "")
                 + (f"<tr><td>Up to date as of</td><td>{_when(j, s['looked'])}</td></tr>" if done and not mine else "")
                 + "</table><p class=muted>Runs every 15 minutes. " + _days_left(j, p)
                 + "A file that isn't copied yet still opens, straight from Kintone.</p>"
                 + (_button("retry", "Try the unread files again", cls="sec") if p["failed"] else "") + "</div>")
        if done and not mine:
            h.append(_check_card(j))
    if mine:
        h.append(_after_card(j))
    if on or p["records"]:
        items = before_cancelling(j)
        ready = all(ok for ok, _ in items)
        h.append("<h2>Before you cancel Kintone</h2><div class=card>" + (
            "<b class=yes>Everything Jimmy can copy from the Inventory app is out of Kintone.</b>" if ready else "<b class=no>Not yet. Don't cancel Kintone.</b>")
            + "<ul class=todo>" + "".join(f"<li class={'yes' if ok else 'no'}>{'&#10003;' if ok else '&#9675;'} {escape(t)}</li>" for ok, t in items) + "</ul>"
            "<p class=muted>Not copied: other Kintone apps, and Kintone's own history of who changed what in each record.</p></div>")
    if mine:
        h.append("<h2>If something is wrong</h2><div class=card><p>You can put Jimmy back on Kintone. Changes made in Jimmy since the switch stay in "
                 "Jimmy's copy only, so someone would have to type them into Kintone.</p>"
                 + _button("back", "Go back to Kintone", "Put Jimmy back on Kintone? Changes made in Jimmy since the switch are not in Kintone.", "sec") + "</div>")
    return "".join(h) + "</div>"


def _days_left(j: "Jimmy", p: dict[str, int]) -> str:
    left = p["files"] - p["copied"] - p["failed"] + p["from_kintone"] - p["comments"]  # one question each
    if left <= 0 or not state(j).get("records_done"):
        return ""
    n = -(-left // DAY_LIMIT)
    return (f"About {n} more day{'s' if n != 1 else ''} for the rest of the files and comments: Kintone limits how much can be read in a day, "
            "and Jimmy's own work needs part of that. ")


def _check_card(j: "Jimmy") -> str:
    r = json.loads(j.db.get(CHECK) or "{}")
    h = ["<h2>Does the copy match?</h2><div class=card>"]
    if r:
        h.append(f"<p><b class={'yes' if r['ok'] else 'no'}>{'Yes, every car matches.' if r['ok'] else 'Not yet.'}</b> Checked {_when(j, r['at'])}: "
                 f"{r['copy']:,} of {r['kintone']:,} records, {r['open']} cars in stock or pending compared field by field, and the "
                 f"{r['sold']} sold in the last 60 days.</p>")
        if r["bad"]:
            h.append("<table><tr><th>Stock</th><th>What's different</th></tr>" + "".join(
                f"<tr><td>{escape(k)}</td><td>{escape(', '.join(v))}</td></tr>" for k, v in list(r["bad"].items())[:60]) + "</table>")
        if r["other"]:
            h.append(f"<p class=no>Jimmy also reads other Kintone apps ({escape(', '.join(r['other']))}). Those aren't copied.</p>")
        if r["formulas"]:
            h.append(f"<p>{r['formulas'] - len(r['off'])} of {r['formulas']} fields that Kintone works out by itself will keep working in Jimmy.</p>")
        if r["off"]:
            h.append("<details><summary>" + f"{len(r['off'])} will keep the value they have on switch day and stop updating</summary><ul>"
                     + "".join(f"<li><b>{escape(k)}</b>: {escape(w)}</li>" for k, w in r["off"].items()) + "</ul></details>")
    h.append(_button("check", "Check it now", cls="sec"))
    if r.get("ok"):
        h.append("<p>Tell everyone to stop typing in Kintone first. Jimmy checks once more and only switches if every car still matches.</p>"
                 + _button("switch", "Switch to Jimmy", "Switch now? From here on cars are added and changed in Jimmy, not Kintone."))
    return "".join(h) + "</div>"


def _after_card(j: "Jimmy") -> str:
    try:
        rows = changed_there(j)
    except Exception as e:  # noqa: BLE001  (Kintone may be gone by now, and that's the point)
        return f"<h2>Still typed into Kintone</h2><div class=card><p class=muted>Kintone didn't answer: {escape(str(e)[:200])}</p></div>"
    if not rows:
        return "<h2>Still typed into Kintone</h2><div class=card><p class=yes>Nothing has changed in Kintone since the switch.</p></div>"
    new = any(x["new"] for x in rows)
    return ("<h2>Still typed into Kintone</h2><div class=card><p>These changed in Kintone after the switch. Jimmy doesn't have the changes.</p><table>"
            + "".join(f"<tr><td><b>{escape(x['stock'] or str(x['id']))}</b> {escape(x['ymm'])}</td><td>"
                      f"{'New car, not in Jimmy' if x['new'] else 'Changed: make the same change in Jimmy'}</td></tr>" for x in rows) + "</table>"
            + (_button("bring", "Bring the new cars into Jimmy") if new else "") + "</div>")


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt, page

    @app.get(PATH, response_class=HTMLResponse)
    def move_get(req: Request, msg: str = "") -> str:
        _snap, u = need(req, owner=True)
        return adapt(j, page("Move off Kintone", "Glenside Auto Sales · owners only", body(j, msg)), u, "/settings")

    @app.post(PATH)
    async def move_post(req: Request) -> Response:
        _snap, u = need(req, owner=True)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "move off Kintone", form, req)
        if client(j) is None:
            return go(PATH, "Not in practice mode.")
        what = form.get("action")
        try:
            if what == "start":
                j.db.put(ON, "1")
                return go(PATH, "Copying starts within 15 minutes. You can close this page.")
            if what == "check":
                return go(PATH, "Every car matches." if check(j)["ok"] else "Not a match yet. See below.")
            if what == "switch":
                return go(PATH, switch(j, u.name)[1])
            if what == "back":
                return go(PATH, go_back(j, u.name))
            if what == "bring":
                return go(PATH, bring_in(j, u.name))
            if what == "retry":
                with j.db.engine.begin() as c:
                    c.execute(update(B.inv_files).where(B.inv_files.c.storage_key.is_(None)).values(tries=0))
                return go(PATH, "Jimmy tries those files again on the next run.")
        except Trouble as e:
            return go(PATH, f"Not done: {e}"[:400])
        return go(PATH)
