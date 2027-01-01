"""The four things a vendor has to do on every job (Marc, Dec 31: "It doesn't [take] a lot of effort from a vendor other
than texting they have the car, an estimate, when it's done, and then an invoice. If they can't do that we won't use them").

Shown per vendor in the Not using Jimmy card on Reports > Vendor scorecard (notusing.py). For each vendor, over the last
DAYS days: how many jobs each thing was due on, how many the vendor did through Jimmy, and the cars where they didn't.

  Has the car   due a working day after drop-off. Any word from them about the job since then counts, an estimate too.
                Not asked of vendors who work at our shop (on site): the car is already there.
  Estimate      due a working day after drop-off, for work that needs one.
  Done          due once the job is marked done. If our team marked it, the vendor didn't tell Jimmy.
  Invoice       due INVOICE_DAYS working days after done, when one is expected.

Any way of telling Jimmy counts: their page, a text or an email. When the estimate or invoice came in but our team put it
in, it isn't counted as the vendor's, and the car says "our team". Nothing counts against a vendor from before Jimmy was
live and had sent them a first message. Jimmy doesn't see Bill.com payments, so what a vendor is still owed isn't here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, or_, select

from .db import _row, events, messages
from .models import AT_VENDOR, DONE, PROBLEM, VOIDED
from .util import add_business_days, local

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot

DAYS = 30
INVOICE_DAYS = 2  # working days after done
HERE, ESTIMATE, FINISHED, INVOICE = "Has the car", "Estimate", "Done", "Invoice"
THINGS = (HERE, ESTIMATE, FINISHED, INVOICE)


@dataclass
class Thing:
    due: int = 0
    did: int = 0
    missed: list[tuple[str, bool]] = field(default_factory=list)  # (stock number, our team put it in)


def missed(t: dict[str, Thing] | None) -> int:
    return sum(len(x.missed) for x in (t or {}).values())


def _start(j: "Jimmy", names: list[str]) -> dict[str, date]:
    """Vendor -> the day Jimmy was live and had really sent them something. Nobody here = never messaged."""
    m = messages.c
    live = next((e["ts"] for e in reversed(j.db.events("read_only_changed")) if not e["data"].get("read_only")), None)
    q = select(m.person, func.min(m.ts).label("ts")).where(
        m.person.in_(names), m.direction == "out", m.status == "sent", or_(m.actual_to == m.intended_to, m.intended_to.is_(None)))
    with j.db.engine.connect() as c:
        first = {r["person"]: r["ts"] for r in map(_row, c.execute(q.group_by(m.person)))}
    return {n: local(j.cfg, max(ts, live) if live else ts).date() for n, ts in first.items()}


def _said(j: "Jimmy", step_ids: list[str], names: list[str]) -> dict[tuple[str, str], list[dict]]:
    """(step, vendor) -> everything in the log that vendor did on that job."""
    e = events.c
    out: dict[tuple[str, str], list[dict]] = {}
    with j.db.engine.connect() as c:
        for i in range(0, len(step_ids), 500):
            for r in map(_row, c.execute(select(e.step_id, e.kind, e.ts, e.person, e.actor, e.data).where(
                    e.step_id.in_(step_ids[i:i + 500]), or_(e.actor.in_(names), e.person.in_(names))))):
                for who in {r["actor"], r["person"]} & set(names):
                    out.setdefault((r["step_id"], who), []).append(r)
    return out


def collect(j: "Jimmy", snap: "Snapshot", vendors: list["Person"]) -> dict[str, dict[str, Thing]]:
    """Vendor name -> the four things, for vendors with a job in the period where at least one was due."""
    from . import approvals, bills, scorecard
    from .mirror import cars_current
    by = {v.name.strip().lower(): v for v in vendors}
    start = _start(j, [v.name for v in vendors])
    if not start:
        return {}
    today = j.today()
    floor = today - timedelta(days=DAYS)
    live = {s.id for c in snap.cars for s in c.steps}
    cars = {c.id: c for c in snap.cars}
    jobs: list[tuple[Any, "Person", date]] = []
    for s in scorecard.history(j.db, snap):
        v = by.get((s.vendor or "").strip().lower())
        if not v or v.name not in start or (s.id not in live and s.car_id in cars):  # a step taken off the car
            continue
        since = max(floor, start[v.name])
        if (s.car_id not in cars or cars[s.car_id].status != VOIDED) and (
                (s.drop_off and s.drop_off >= since) or (s.completed and s.completed >= since)):
            jobs.append((s, v, since))
    if not jobs:
        return {}
    stock = {c.id: c.stock for c in snap.cars}
    gone = {s.car_id for s, _, _ in jobs} - set(stock)
    if gone:
        with j.db.engine.connect() as c:
            stock.update({r[0]: r[1] for r in c.execute(select(cars_current.c.car_id, cars_current.c.stock).where(
                cars_current.c.car_id.in_(gone)))})
    said = _said(j, [s.id for s, _, _ in jobs], sorted({v.name for _, v, _ in jobs}))
    # an estimate or invoice our team forwarded is filed under the vendor's name, so look at who sent the paper
    d = bills.bill_docs.c
    with j.db.engine.connect() as c:
        team_docs = {r[0]: r[1] for r in c.execute(select(d.id, d.storage_key, d.sender_kind)) if r[2] != "vendor"}
    team_files = set(team_docs.values())
    ests: dict[str, list[dict]] = {}
    for e in j.db.estimates(step_id=[s.id for s, _, _ in jobs]):
        ests.setdefault(e["step_id"], []).append(e)
    invs: dict[tuple[str, str], list[bool]] = {}  # (car, vendor) -> did the vendor send it
    for ln in bills.lines(j, doc_type="invoice", status=["filed", "review", "duplicate"]):
        for cid in [ln["car_id"]] if ln["car_id"] else ln["suggest"] or []:  # waiting for a person to match: they did send it
            invs.setdefault((str(cid), ln["vendor_key"]), []).append(ln["doc_id"] not in team_docs)

    out: dict[str, dict[str, Thing]] = {}

    def put(v: "Person", s: Any, what: str, did: bool, ours: bool = False) -> None:
        t = out.setdefault(v.name, {k: Thing() for k in THINGS})[what]
        t.due += 1
        if did:
            t.did += 1
        else:
            t.missed.append((stock.get(s.car_id) or "?", ours))

    def wrote(evs: list[dict], who: str, *fields: str) -> bool:
        return any(e["kind"] == "field_change" and e["actor"] == who and e["data"].get("field") in fields for e in evs)

    for s, v, since in jobs:
        mine = [e for e in ests.get(s.id, []) if e["vendor"] == v.name]
        sent_est = any(not e["file_key"] or e["file_key"] not in team_files for e in mine)
        evs = [e for e in said.get((s.id, v.name), []) if e["kind"] != "estimate_received" or sent_est]
        if (s.drop_off and s.drop_off >= since and s.status in (AT_VENDOR, DONE, PROBLEM)
                and today > add_business_days(j.cfg, s.drop_off, 1)):
            if not v.on_site:
                put(v, s, HERE, any(local(j.cfg, e["ts"]).date() >= s.drop_off for e in evs))
            if approvals.needs_estimate(j, s):
                put(v, s, ESTIMATE, sent_est, bool(mine) or s.approved_estimate is not None)
        if s.status == DONE and s.completed and s.completed >= since:
            put(v, s, FINISHED, wrote(evs, v.name, "done_reported", "completed"))
            if s.invoice_expected and today > add_business_days(j.cfg, s.completed, INVOICE_DAYS):
                got = invs.get((str(s.car_id), bills.vendor_key(v.name)), [])
                did = any(got) or wrote(evs, v.name, "has_invoice_file", "invoice_amount")
                put(v, s, INVOICE, did, bool(got) or s.has_invoice_file or s.invoice_amount is not None)
    return out


def failed(j: "Jimmy", names: list[str]) -> dict[str, tuple[datetime, str]]:
    """Person -> (when, text or email) of the last message that didn't go through."""
    m = messages.c
    with j.db.engine.connect() as c:
        return {r["person"]: (r["ts"], "email" if r["channel"] == "email" else "text") for r in map(_row, c.execute(
            select(m.person, m.ts, m.channel).where(m.person.in_(names), m.direction == "out", m.status == "failed").order_by(m.ts)))}
