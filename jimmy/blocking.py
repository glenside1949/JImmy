"""Someone is waiting on you (Marc, Dec 13).

"When something is assigned to somebody that they're waiting on, should that be
moved up to the top of their to-do page?" Yes: an item that holds up another
person's step moves to the top of the list, right under teammates' @asks
(which stay #1, Marc Dec 11). Among those, the one holding up the most dollars
comes first ($27 a day per car, a missed Friday sale is a week). Each one gets
a short line saying who is waiting, e.g. "Dee Detail is waiting on this:
Detail is next on this car".

Who counts as waiting (only a real, named person or vendor; never yourself):
  * an estimate to approve: the vendor can't start until it's approved
  * "vendor waiting on us": that vendor
  * parts to order or check in: whoever does the next step on the car
  * a department job, a vendor job or an estimate to send, when it is the
    car's current step (nothing open before it): whoever does the next step
  * a driver move: the vendor it's going to, or whoever does the car's next step
  * a check-in inspection: whoever does the car's first step (recon can't start)

Vendors never see other vendors' names or Glenside's dollars: their line says
which step is waiting ("The Detail on this car is waiting on you").
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .models import SOLD, Snapshot

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Car, Person, Step
    from .todo import Task

# lists with nothing for the person to do don't hold anyone up
NOT_BLOCKING_GROUPS = {"Completed photos needed", "Waiting on Glenside", "Updates", "Off track", "Pick a vendor"}


def doer(j: "Jimmy", s: "Step") -> str:
    """Who does a step: its vendor, else the department's manager, else the step manager."""
    if s.vendor:
        return s.vendor
    if j.is_dept(s):
        return j.cfg.departments.get(s.type, "") or s.owner
    return s.owner


def _next_after(j: "Jimmy", car: "Car", s: "Step | None", me: str) -> "Step | None":
    """The next open step on the car after s (by order) done by someone other than me."""
    for o in car.open_steps():
        if s is not None and (o.id == s.id or o.order < s.order):
            continue
        if s is not None and o.order == s.order and car.steps.index(o) < car.steps.index(s):
            continue
        who = doer(j, o)
        if who and who != me:
            return o
    return None


def _is_current(car: "Car", s: "Step") -> bool:
    opens = car.open_steps()
    return bool(opens) and opens[0].id == s.id


def waiting(j: "Jimmy", snap: Snapshot, t: "Task", p: "Person | None") -> tuple[str, str, str]:
    """(who is waiting, line for the team, line for vendors), or blanks."""
    if not t.actions or t.group in NOT_BLOCKING_GROUPS:
        return "", "", ""
    me = t.for_name or (p.name if p is not None else "")
    kind, _, ref = t.id.partition(":")
    car = step = None
    who, team, vend = "", "", ""
    if kind == "appr":
        e = next(iter(j.db.estimates(id=[int(ref)])), None) if ref.isdigit() else None
        found = snap.step(e["step_id"]) if e else None
        if found:
            car, step = found
            who = e["vendor"] or step.vendor
            team = f"{who} is waiting on your OK to start the {step.type}"
    elif kind in ("step", "own"):
        found = snap.step(ref)
        if found:
            car, step = found
            if kind == "own":
                if t.title.startswith("Vendor waiting on us") and step.vendor:
                    who = step.vendor
                    team = f"{who} is waiting on you for the {step.type}"
            elif step.type.lower() == "parts" and not step.vendor:
                nxt = _next_after(j, car, step, me)
                if nxt:
                    who = doer(j, nxt)
                    team = f"{who} needs these parts for the {nxt.type}"
                    vend = f"The {nxt.type} on this car is waiting on these parts"
            elif _is_current(car, step):
                nxt = _next_after(j, car, step, me)
                if nxt:
                    who = doer(j, nxt)
                    team = f"{who} is waiting on this: {nxt.type} is next on this car"
                    vend = f"Glenside's next step on this car ({nxt.type}) is waiting on you"
    elif kind == "job":
        jb = next((x for x in j.db.jobs(status=None) if str(x["id"]) == ref), None)
        if jb:
            car = snap.car(jb["car_id"])
            dest = snap.person(jb["to_loc"] or "")
            if dest is not None and dest.name != me:
                who = dest.name
                team = f"{who} is waiting for this car"
            elif car is not None:
                nxt = _next_after(j, car, None, me)
                if nxt:
                    who = doer(j, nxt)
                    team = f"{who} is waiting for this car: {nxt.type} is next"
    elif kind == "insp":
        cid, _, which = ref.rpartition(":")
        car = snap.car(cid)
        if car is not None and which == "checkin":
            nxt = _next_after(j, car, None, me)
            if nxt:
                who = doer(j, nxt)
                team = f"{who} can't start the {nxt.type} until it's checked in"
    if not who or who == me or (car is not None and car.status == SOLD):
        return "", "", ""
    return who, team, vend or team


def tag(t: "Task", p: Any) -> str:
    """The line shown on a card, or ''."""
    return (t.waiting if p is None or p.kind == "team" else t.waiting_vendor) or ""
