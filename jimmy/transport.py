"""Driver moves and the Friday auction run.

Glenside's own drivers move cars:
  * vendor pickup: a step is done at an off-site vendor, so the car must be
    picked up and taken to its next stop (next vendor, or back to the lot);
  * to vendor: the next step is at an off-site vendor and the car is at the lot;
  * auction run: every car aimed at this week's sale (Friday, or the day a
    holiday moved it to) and finished must be at the auction by the sale.
Vendors that work at Glenside's building (on_site) need no move.

Jobs live in Jimmy's database (transport_jobs) and every change is logged.
Car location in Kintone is updated when a driver reports pickup and delivery.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import TYPE_CHECKING

from . import templates as T
from .models import (
    AT_VENDOR, DONE, IN_STOCK, LOC_AUCTION, LOC_LOT, LOC_TRANSIT, LOC_UNKNOWN, LOC_VENDOR, SCHEDULED, SOLD,
    Car, Person, Snapshot, Step,
)
from .util import fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy


def drivers(snap: Snapshot) -> list[Person]:
    from .roles import tagged  # Driver role tag (jimmy/roles.py) or the old Team tab role
    return [p for p in snap.team if tagged(p, "Driver")]


def dispatch_targets(j: "Jimmy", snap: Snapshot) -> list[Person]:
    d = snap.person(j.cfg.dispatcher) if j.cfg.dispatcher else None
    return [d] if d else drivers(snap) or [p for p in [snap.person(j.cfg.escalation_owner)] if p]


def off_site(snap: Snapshot, vendor_name: str) -> bool:
    v = snap.person(vendor_name) if vendor_name else None
    return bool(vendor_name) and not (v and v.on_site)


def home(j: "Jimmy", car: Car | None = None) -> str:
    """The lot this car comes back to: its processing location (where it was checked in, so its in-house work,
    its people and its final check are there), else the main lot. Named like the move buttons ("Salem lot")."""
    from . import procloc, roles
    from .fixloc import lot_label
    loc = (procloc.saved(j, car.id).get("loc") if car is not None else "") or roles.match_location(j, j.cfg.home_location)
    return lot_label(loc) if loc else j.cfg.home_location


def _next_stop(j: "Jimmy", snap: Snapshot, car: Car, after: Step | None) -> str:
    for s in car.open_steps():
        if after is not None and s.order <= after.order:
            continue
        if s.vendor and off_site(snap, s.vendor):
            return s.vendor
        return home(j, car)  # next work is in-house or on site
    # recon finished: the last stop is always the auction (Marc, Dec 10). Straight
    # there if its sale is this week and the auction run is due; otherwise the lot.
    run = auction_run_date(j, car)
    if run and j.today() >= run:
        return j.cfg.auction_location
    return home(j, car)


def _pulled(j: "Jimmy", car: Car, sale: date) -> bool:
    """Pulled from this sale's run (pulled.py): no drive to the auction."""
    from . import pulled
    return pulled.is_pulled(j, car.id, sale) is not None


def _run_over(j: "Jimmy", car: Car, today: date) -> bool:
    """The drive to the auction isn't needed now: it's there, has no run date, its sale is over, or it moved to a
    later sale (that sale's cutoff day makes a new move)."""
    from . import salecal
    if car.location_type == LOC_AUCTION or not car.target_sale:
        return True
    return salecal.effective(car.target_sale, j) < today or j.cutoff_for(car.target_sale) > today


def auction_run_date(j: "Jimmy", car: Car) -> date | None:
    """The day the car is driven to the auction: the sale cutoff day (Thursday)
    before its Target Run Date."""
    return j.cutoff_for(car.target_sale) if car.target_sale else None


def last_stop(j: "Jimmy", car: Car) -> dict:
    """Every car's final stop (Marc, Dec 10): the drive to the auction, planned
    back from the Target Run Date. For the car page, board and map."""
    run = auction_run_date(j, car)
    jobs = [x for x in j.db.jobs(car_id=car.id) if x["kind"] == "auction_run" or x["to_loc"] == j.cfg.auction_location]
    if car.location_type == LOC_AUCTION:
        state = "At the auction"
    elif any(x["status"] == "picked_up" for x in jobs):
        state = "On the way"
    elif jobs:
        state = "Driver move set up"
    elif car.open_steps():
        state = "After recon"
    elif not car.steps:
        state = "Waiting for check-in"
    else:
        state = "Recon done, waiting for the run"
    return {"to": j.cfg.auction_location, "by": run, "sale": car.target_sale, "state": state}


def plan(j: "Jimmy", snap: Snapshot) -> None:
    from . import salecal
    today = j.today()
    sale = j.friday_for(today)  # the next sale whose cutoff is today or later...
    if salecal.is_sale_day(today, j):
        sale = today  # ...except on sale morning, when it's today's
    # Auction-run moves start on the cutoff day. A late start (Jimmy down, or the
    # sale day just moved) still makes them up to the sale morning.
    run_day = j.cutoff_for(sale) <= today <= sale
    new: list[tuple[Car, dict]] = []
    for car in snap.cars:
        open_jobs = j.db.jobs(car_id=car.id)
        if car.status == SOLD:
            for job in open_jobs:
                j.db.update_job(job["id"], status="cancelled")
                j.db.log("transport_job_cancelled", car_id=car.id, job_id=job["id"], reason="car sold")
            continue
        stale = [x for x in open_jobs if x["kind"] == "auction_run" and x["status"] == "open" and _run_over(j, car, today)]
        for x in stale:  # the ride to a sale that's over, or not this car's any more, leaves every driver's list
            j.db.update_job(x["id"], status="cancelled")
            j.db.log("transport_job_cancelled", car_id=car.id, job_id=x["id"], reason="not on this sale's run any more")
        if len(open_jobs) > len(stale):
            continue
        job = None
        # (a) finished at an off-site vendor and still sitting there
        done_here = [s for s in car.steps if s.status == DONE and s.vendor == car.current_location
                     and car.location_type == LOC_VENDOR and off_site(snap, s.vendor)]
        if done_here:
            s = max(done_here, key=lambda x: x.order)
            if not any(o.status == AT_VENDOR and o.vendor == s.vendor for o in car.steps):
                job = dict(kind="vendor_pickup", step_id=s.id, from_loc=s.vendor,
                           to_loc=_next_stop(j, snap, car, s), due=today.isoformat())
        # (a2) at an off-site vendor that has no work left on it (the step was
        # moved to another vendor): take it to its next stop
        here = car.current_location
        if (job is None and not done_here and car.location_type == LOC_VENDOR and off_site(snap, here)
                and not any(s.vendor == here and s.status != DONE for s in car.steps)):
            job = dict(kind="vendor_pickup", step_id=None, from_loc=here, to_loc=_next_stop(j, snap, car, None),
                       due=today.isoformat())
        # (b) next step is off site and the car is at the lot
        if job is None and car.location_type in (LOC_LOT, LOC_UNKNOWN, ""):
            nxt = next((s for s in car.open_steps() if s.vendor), None)
            if (nxt and nxt.status == SCHEDULED and off_site(snap, nxt.vendor)
                    and (nxt.drop_off is None or nxt.drop_off <= today + timedelta(days=1))):
                job = dict(kind="to_vendor", step_id=nxt.id, from_loc=car.current_location or home(j, car),
                           to_loc=nxt.vendor, due=(nxt.drop_off or today).isoformat())
        # (c) auction run: from the cutoff day (the day before the sale) until the sale
        fri = sale
        if (job is None and run_day and car.status == IN_STOCK
                and salecal.effective(car.target_sale) == fri and car.steps and not car.open_steps()
                and car.location_type != LOC_AUCTION and not _pulled(j, car, fri)):
            job = dict(kind="auction_run", step_id=None, from_loc=car.current_location or home(j, car),
                       to_loc=j.cfg.auction_location, due=max(j.cutoff_for(fri), today).isoformat())
        if job:
            jid = j.db.add_job(car_id=car.id, **job)
            j.db.log("transport_job_created", car_id=car.id, job_id=jid, **job)
            new.append((car, {**job, "id": jid}))

    if new:
        auction = [(c, jb) for c, jb in new if jb["kind"] == "auction_run"]
        other = [(c, jb) for c, jb in new if jb["kind"] != "auction_run"]
        for p in dispatch_targets(j, snap):
            if other:
                j._send(p, T.new_moves(other), kind="dispatch", cars=[c for c, _ in other])
            if auction:
                j._send(p, T.auction_run(sale, auction), kind="auction_run",
                        cars=[c for c, _ in auction])

    # Sale morning: anything for today's sale still not at the auction
    if salecal.is_sale_day(today, j):
        k = f"auction_missing:{today}"
        missing = [jb for jb in j.db.jobs() if jb["kind"] == "auction_run"]
        if missing and not j.db.already_sent(k):
            cars = [snap.car(jb["car_id"]) for jb in missing]
            lines = [f"{c.label} at {c.current_location}" for c in cars if c]
            for p in dispatch_targets(j, snap) + [snap.person(j.cfg.escalation_owner)]:
                j._send(p, f"{T.SIGN}: not yet at the auction for today's sale:\n" + "\n".join(f"- {x}" for x in lines),
                        kind="auction_missing", cars=[c for c in cars if c])
            j.db.mark_sent(k)


def morning_moves(j: "Jimmy", snap: Snapshot) -> dict[str, list[str]]:
    """Open moves, by person who should see them on the morning list."""
    out: dict[str, list[str]] = defaultdict(list)
    jobs = j.db.jobs()
    if not jobs:
        return out
    for p in dispatch_targets(j, snap):
        for jb in jobs:
            c = snap.car(jb["car_id"])
            if c:
                state = "picked up" if jb["status"] == "picked_up" else f"by {fmt_date(date.fromisoformat(jb['due']))}"
                out[p.name].append(f"{c.label}: {jb['from_loc']} to {jb['to_loc']} ({state})")
    return out


def items_for_driver(j: "Jimmy", snap: Snapshot) -> list[dict]:
    items = []
    for jb in j.db.jobs():
        c = snap.car(jb["car_id"])
        if c:
            items.append({"step_id": f"job:{jb['id']}", "car": c.label, "stock": c.stock, "vin_last6": c.vin[-6:],
                          "step": f"move from {jb['from_loc']} to {jb['to_loc']}", "status": jb["status"],
                          "due": jb["due"], "vendor": "", "bill_status": ""})
    return items


def apply_job(j: "Jimmy", snap: Snapshot, who: Person, job_id: int, action: str, where: str | None) -> list[str]:
    jobs = [x for x in j.db.jobs() if x["id"] == job_id]
    if not jobs:
        return []
    jb = jobs[0]
    car = snap.car(jb["car_id"])
    if car is None:
        return []
    now = j.now()
    if action == "picked_up":
        j.db.update_job(job_id, status="picked_up", driver=who.name, picked_up_ts=now)
        j.db.log("transport_picked_up", car_id=car.id, job_id=job_id, driver=who.name, from_loc=jb["from_loc"])
        j._write_car(car, {"location_type": LOC_TRANSIT, "current_location": f"In transit to {jb['to_loc']}",
                           "location_since": now, "location_source": f"driver {who.name}"}, who.name, "picked up")
        j.db.log("location_change", car_id=car.id, new=f"In transit to {jb['to_loc']}", source=f"driver {who.name}")
        return [f"{car.label}: picked up, headed to {jb['to_loc']}"]
    if action in ("dropped_off", "location", "done"):
        from . import roles
        dest = where or jb["to_loc"]
        j.db.update_job(job_id, status="delivered", driver=jb["driver"] or who.name, delivered_ts=now)
        j.db.log("transport_delivered", car_id=car.id, job_id=job_id, driver=who.name, to_loc=dest)
        if dest == j.cfg.auction_location:
            ltype = LOC_AUCTION
        elif dest == j.cfg.home_location or dest.lower() in ("lot", "our lot", "glenside") \
                or roles.match_location(j, dest):
            ltype = LOC_LOT
        else:
            ltype = LOC_VENDOR
        j._write_car(car, {"location_type": ltype, "current_location": dest, "location_since": now,
                           "location_source": f"driver {who.name}"}, who.name, "delivered")
        j.db.log("location_change", car_id=car.id, new=dest, source=f"driver {who.name}")
        if ltype == LOC_VENDOR:
            for s in car.open_steps():
                if s.vendor == dest and s.status == SCHEDULED:
                    j._write_step(car, s, {"status": AT_VENDOR, "drop_off": j.today()}, who.name, "delivered to vendor")
                    break
        return [f"{car.label}: delivered to {dest}"]
    return []
