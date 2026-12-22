"""Picking, changing and ordering vendors on recon steps (Marc, Dec 10).

* Suggest: for a step, Jimmy ranks the vendors who do that kind of work by
  turnaround, how many open cars they have now, and their on-time record.
  A manager confirms with one tap. Jimmy never assigns a vendor by himself.
* Reassign: move a step to another vendor. The old vendor is told to stop,
  the new vendor is told the car is theirs, and the step's estimate, approval
  and photo state start fresh. Everything about the old vendor's part stays
  in the event log. If the car is sitting at the old vendor, the next run
  sets up a driver move.
* Reorder: move a step up or down. Kintone's Recon Steps rows are reordered,
  and Jimmy plans the steps in the new order on the next run.

Who can: team members with role Manager or Owner, and the step's own manager
(the Owner column) for their steps.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from . import templates as T
from .models import AT_VENDOR, DONE, LOC_VENDOR, NOT_SCHEDULED, SCHEDULED, Car, Person, Snapshot, Step
from .util import fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy

# What a reassignment wipes so the new vendor starts clean.
FRESH = {"estimate": None, "estimate_status": "", "approved_estimate": None, "approval_tier": "",
         "estimate_approved_by": "", "estimate_approved_at": None, "before_photos": 0, "after_photos": 0,
         "done_reported": None, "ready_to_pay": None, "pay_by": None, "due": None, "original_due": None,
         "drop_off": None, "invoice_amount": None, "waiting_on": "", "slip_reason": "", "date_changes": 0,
         "last_contact": None}
OPEN_EST = ("received", "second_quote", "pending", "call", "no_answer")


def can_manage(j: "Jimmy", p: Person | None, s: Step | None = None) -> bool:
    if p is None or p.kind != "team":
        return False
    if p.role.lower() in ("manager", "owner"):
        return True
    from . import cover  # covering for a manager or owner: their role too
    if any(x.role.lower() in ("manager", "owner") for x in j.k.snapshot().team
           if x.name in cover.covering(j, p.name)):
        return True
    return s is not None and s.owner == p.name


# ---- suggestions --------------------------------------------------------------------
def does(v: Person, step_type: str) -> bool:
    return (step_type in v.turnaround_days or step_type in v.standard_price
            or step_type.lower() in [t.lower() for t in v.step_types])


def record(j: "Jimmy", snap: Snapshot, v: Person, today: date) -> dict[str, Any]:
    """This vendor's load and on-time record. The recon board asks for every vendor once per step with
    no vendor, so a page works each vendor out once (speed.memo)."""
    from .speed import memo
    return dict(memo(("vendor_record", id(snap), v.name, today), lambda: (_record(j, snap, v, today), snap))[0])


def _record(j: "Jimmy", snap: Snapshot, v: Person, today: date) -> dict[str, Any]:
    open_steps = [(c, s) for c in snap.cars for s in c.steps if s.vendor == v.name and s.is_open]
    finished = [s for c in snap.cars for s in c.steps
                if s.vendor == v.name and s.status == DONE and s.completed and (s.original_due or s.due)]
    on_time = sum(1 for s in finished if s.completed <= (s.original_due or s.due))
    from .speed import memo
    changes = [e for e in memo("date_changes_30d", lambda: j.db.events("date_change", since=j.now() - timedelta(days=30)))
               if (e["data"] or {}).get("vendor") == v.name]
    return {"open_cars": len({c.id for c, _ in open_steps}),
            "late_now": sum(1 for _, s in open_steps if s.due and s.due < today),
            "done": len(finished), "on_time": on_time,
            "on_time_pct": round(100 * on_time / len(finished)) if finished else None,
            "date_changes_30d": len(changes)}


def suggest(j: "Jimmy", snap: Snapshot, s: Step, limit: int = 3) -> list[dict[str, Any]]:
    """Vendors who do this kind of work, best first. Lower score is better:
    turnaround days + 1 per open car + 2 per late car + 1 per date change in
    30 days + up to 3 for a poor on-time record + up to 5 for a weak vendor
    scorecard (scorecard.py, last 90 days, once they have 3+ finished jobs).
    Flagged vendors go last."""
    from . import scorecard
    today = j.today()
    try:
        cards = scorecard.cached(j, snap)
    except Exception:  # noqa: BLE001  (suggestions still work without history)
        cards = {}
    out = []
    for v in snap.vendors:
        if v.contact_status == "Inactive" or not does(v, s.type):
            continue
        r = record(j, snap, v, today)
        days = v.turnaround_days.get(s.type, j.cfg.default_turnaround.get(s.type, j.cfg.fallback_turnaround_days))
        late_rate = 1 - (r["on_time_pct"] / 100) if r["on_time_pct"] is not None else 0.25
        score = days + r["open_cars"] + 2 * r["late_now"] + r["date_changes_30d"] + 3 * late_rate
        card = cards.get(v.name)
        if card and not card.early:
            score += (100 - card.score) / 20
        if v.flag == "Flagged":
            score += 100
        elif v.flag == "Watch":
            score += 3
        why = [f"{days} day{'s' if days != 1 else ''}", f"{r['open_cars']} open car{'s' if r['open_cars'] != 1 else ''}"]
        if r["on_time_pct"] is not None:
            why.append(f"{r['on_time_pct']}% on time")
        if r["late_now"]:
            why.append(f"{r['late_now']} late now")
        if v.flag in ("Watch", "Flagged"):
            why.append(v.flag.lower())
        if card and not card.early:
            why.append(f"score {card.score}" + (" (top pick)" if card.top_pick else ""))
        if card and card.held_over_days:
            why.append(f"{card.held_over_days} days past target now")
        price = v.standard_price.get(s.type)
        if price:
            why.append(f"book ${price:,.0f}")
        out.append({"vendor": v.name, "score": round(score, 2), "days": days, "why": ", ".join(why), **r})
    out.sort(key=lambda x: (x["score"], x["vendor"]))
    return out[:limit] if limit else out


# ---- reassign -----------------------------------------------------------------------
def assign(j: "Jimmy", snap: Snapshot, p: Person, car: Car, s: Step, new_vendor: str, why: str = "") -> str:
    """Give a step to a vendor (first pick, or a change). Returns a line for the page."""
    if not can_manage(j, p, s):
        return "Only a manager or this step's manager can change the vendor."
    if s.status == DONE:
        return f"{car.label}: {s.type} is already done."
    from . import roles
    if new_vendor.startswith(roles.INHOUSE):
        return assign_inhouse(j, snap, p, car, s, new_vendor[len(roles.INHOUSE):], why)
    v = snap.person(new_vendor)
    if v is None or v.kind != "vendor":
        return f"{new_vendor} isn't on the Vendors list."
    old = s.vendor
    if old == v.name:
        if s.status == NOT_SCHEDULED:
            return start(j, snap, p, car, s)
        return f"{car.label}: {s.type} is already with {v.name}."
    j.db.log("vendor_assigned" if not old else "vendor_reassigned", car_id=car.id, step_id=s.id, actor=p.name,
             old=old, new=v.name, reason=why,
             # the old vendor's part, kept for the record
             before={k: getattr(s, k) for k in FRESH} | {"status": s.status, "vendor": old})
    ch: dict[str, Any] = {"vendor": v.name}
    prev = roles.inhouse_prev_owner(j, s.id)
    if prev is not None:  # was with one of our in-house people: the step manager goes back
        ch["owner"] = prev
    if old:
        ch.update(FRESH)
        ch["status"] = SCHEDULED  # a fresh start with the new shop, whatever state the old one left it in
        for e in j.db.estimates(step_id=s.id):
            if e["status"] in OPEN_EST:
                j.db.update_estimate(e["id"], status="superseded", decided_by=p.name, decided_ts=j.now())
        j.db.close_asks(old, step_id=s.id, status="closed")
        _retarget_moves(j, snap, car, old, v)
        oldp = snap.person(old)
        at_old = car.location_type == LOC_VENDOR and car.current_location == old
        j._send(oldp, f"{T.SIGN}: {car.label} ({s.type}) has been moved to another shop. Please don't start "
                f"or continue work on it." + (" Our driver will pick the car up." if at_old else "")
                + f" Thanks. {T.STOP}", kind="vendor_removed", cars=[car], steps=[s])
    elif s.status == NOT_SCHEDULED:
        ch["status"] = SCHEDULED
    j._write_step(car, s, ch, p.name, f"vendor {'changed' if old else 'picked'}" + (f": {why}" if why else ""))
    roles.clear_inhouse(j, s.id)  # it's a vendor's job now
    _tell_vendor(j, v, car, s)
    if old:
        return f"{car.label}: {s.type} moved from {old} to {v.name}. Both vendors have been told."
    return f"{car.label}: {s.type} given to {v.name}. They've been told."


def _tell_vendor(j: "Jimmy", v: Person, car: Car, s: Step) -> None:
    from . import approvals as A
    ask = ("Before starting, please send your ESTIMATE and a few BEFORE photos. No work until we text the "
           "approval." if A.needs_estimate(j, s) else "")
    from .transport import off_site
    bring = "Our driver will bring it to you." if off_site(j.k.snapshot(), v.name) and car.current_location != v.name else ""
    by = f"Please have it done by {fmt_date(s.due)}." if s.due else ""
    j._send(v, " ".join(f"{T.SIGN}: {car.label} ({s.type}) is assigned to you. {by} {bring} {ask} {T.STOP}".split()),
            kind="vendor_assigned", cars=[car], steps=[s])


def start(j: "Jimmy", snap: Snapshot, p: Person, car: Car, s: Step, how: str = "sent from the to-do list") -> str:
    """A step whose vendor is picked but was never sent (Not scheduled): tell the vendor and let the driver move
    be set up. An inspection does this when it's saved; the step's manager can do it with one tap."""
    v = snap.person(s.vendor) if s.vendor else None
    if v is None or v.kind != "vendor":
        return f"{car.label}: {s.type} has no vendor yet. Pick one first."
    if s.status != NOT_SCHEDULED:
        return f"{car.label}: {v.name} already has the {s.type}."
    j.db.log("vendor_assigned", car_id=car.id, step_id=s.id, actor=p.name, old="", new=v.name, reason=how)
    j._write_step(car, s, {"status": SCHEDULED}, p.name, f"sent to {v.name}: {how}")
    _tell_vendor(j, v, car, s)
    return f"{car.label}: {s.type} sent to {v.name}. They've been told."


def assign_inhouse(j: "Jimmy", snap: Snapshot, p: Person, car: Car, s: Step, who: str, why: str = "") -> str:
    """Give a step to one of our in-house people (Internal Mechanic, Wheel, Wash, Misc, Detail), whatever
    its step type (Marc, Dec 17: no new Kintone step types needed). It goes on their daily list; Kintone's
    step keeps its type with no vendor and the person as its step manager."""
    from . import roles
    person = snap.person(who)
    if person is None or person.kind != "team" or not any(roles.has(j, person, r) for r in roles.INTERNAL):
        return f"{who} doesn't have an in-house role on People."
    if roles.inhouse_of(j, s.id) == person.name and not s.vendor:
        return f"{car.label}: {s.type} is already with {person.name}."
    old = s.vendor
    if old:  # moving from a vendor: same clean-up as a vendor change
        for e in j.db.estimates(step_id=s.id):
            if e["status"] in OPEN_EST:
                j.db.update_estimate(e["id"], status="superseded", decided_by=p.name, decided_ts=j.now())
        j.db.close_asks(old, step_id=s.id, status="closed")
        j._send(snap.person(old), f"{T.SIGN}: {car.label} ({s.type}) is being done in-house instead. Please don't "
                f"start or continue work on it. Thanks. {T.STOP}", kind="vendor_removed", cars=[car], steps=[s])
    ch: dict[str, Any] = {"vendor": "", "owner": person.name}
    if old:
        ch.update(FRESH)
    if s.status == NOT_SCHEDULED or old:
        ch["status"] = SCHEDULED
    roles.mark_inhouse(j, s.id, person.name, p.name, prev_owner=s.owner)
    j._write_step(car, s, ch, p.name, f"in-house: {person.name}" + (f": {why}" if why else ""))
    j.db.log("inhouse_assigned", car_id=car.id, step_id=s.id, actor=p.name, person=person.name, old=old, reason=why)
    j._send(person, f"{T.SIGN}: {car.label} ({s.type}) is on your list.{' ' + s.notes if s.notes else ''} {T.STOP}",
            kind="inhouse_assigned", cars=[car], steps=[s])
    return (f"{car.label}: {s.type} moved from {old} to {person.name} (in-house). {old} has been told." if old
            else f"{car.label}: {s.type} given to {person.name} (in-house). It's on their list.")


def _retarget_moves(j: "Jimmy", snap: Snapshot, car: Car, old: str, new: Person) -> None:
    from .transport import dispatch_targets, home, off_site
    for jb in j.db.jobs(car_id=car.id):
        if jb["to_loc"] != old:
            continue
        if jb["status"] == "open":
            j.db.update_job(jb["id"], status="cancelled")
            j.db.log("transport_job_cancelled", car_id=car.id, job_id=jb["id"], reason=f"step moved from {old}")
        else:  # already on the road: send it to the new vendor (or home)
            dest = new.name if off_site(snap, new.name) else home(j, car)
            j.db.update_job(jb["id"], to_loc=dest)
            j.db.log("transport_job_retargeted", car_id=car.id, job_id=jb["id"], old=old, new=dest)
            for d in dispatch_targets(j, snap):
                j._send(d, f"{T.SIGN}: change of plan for {car.label}: take it to {dest}, not {old}.",
                        kind="dispatch", cars=[car])


# ---- reorder ------------------------------------------------------------------------
def move(j: "Jimmy", snap: Snapshot, p: Person, car: Car, s: Step, direction: str) -> str:
    if not can_manage(j, p, s):
        return "Only a manager or this step's manager can change the order."
    steps = sorted(car.steps, key=lambda x: x.order)
    i = steps.index(next(x for x in steps if x.id == s.id))
    k = i - 1 if direction == "up" else i + 1
    if k < 0 or k >= len(steps):
        return "It's already at the " + ("top." if direction == "up" else "bottom.")
    steps[i], steps[k] = steps[k], steps[i]
    ids = [x.id for x in steps]
    j.k.reorder_steps(car.id, ids)
    for n, x in enumerate(steps):
        x.order = n
    j.db.log("steps_reordered", car_id=car.id, step_id=s.id, actor=p.name, order=[f"{x.type}" for x in steps])
    j.writes += 1
    return f"{car.label}: order is now " + " → ".join(x.type for x in steps) + "."
