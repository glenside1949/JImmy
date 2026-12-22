"""Cars pulled from the run (Marc, Dec 21: "anything pulled from the run list needs to be flagged on
a dashboard for the week ... and tracked by the week. why it was pulled ... it should be on the recon
dashboard ... reset after each sale but is always accessible in reports ... put the reason on the tile").

Why: an inspector found stock 113575 at Manheim, set to run, blowing white smoke. The failed final
check made the car off track and "Not ready" on the auction list, but nothing told anyone that
Manheim had to pull it from the run.

A "pull" is one car taken off one sale's run, kept in Jimmy's own database (kv pulled:<sale>:<car id>):
the reason, who pulled it and when, how it was found, where the car was, and whether Manheim was told.

Only a person pulls a car (Marc, Dec 21: "I dont want them pulled automatically. I want them flagged ...
Rob can decide"):
  * by hand: "Pull a car from this run" on the recon board (managers and owners), with a reason, a
    note, "Manheim already told", and the car's new run date (next sale, or decide later);
  * "Pull it" on a flag.
Jimmy only FLAGS a car as "May need pulling" (state "flag"), and the decider (an Owner named Rob, else
the escalation owner; any owner or manager can act too) taps Pull it or Keep it on the run:
  * a failed final check on a car set for this week's sale that is already at the auction, or failed
    on or after the cutoff day (inspections.py calls on_final_fail);
  * watch() on every run: a car on this sale's list whose Target Run Date moved off it during the sale
    week (by anyone, in Jimmy or in Kintone), and at the 6 PM cutoff every car on the list that isn't
    ready (recon open, no check-in, or its last final check failed).
New flags reach the decider as one text per run (not one per car) and a "Pull from the run?" item per car
on their list. A flag never stops the drive to the auction; only a pull does.

Where it shows:
  * Recon board: a "Pulled from <sale>'s run" tile and card for the current sale only; it starts
    over the day after each sale. Each pulled car's tile in "Cars by step" says why it was pulled.
  * Reports > Pulled from run: every week, counts by reason, each car with who / when / Manheim told.
  * Auction list: the car's row says PULLED and why; the driver move to the auction is not set up
    (transport.py) and an open one is cancelled.

When a pulled car still needs Manheim told (it's at the auction, or the run list was already sent at
the cutoff), Jimmy texts the person who pulled it and the escalation owner once, with the board link.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import Request

from . import salecal
from .models import IN_STOCK, LOC_AUCTION, PENDING
from .util import fmt_date, local

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Car, Person, Snapshot

KEY = "pulled:"
LIST_KEY = "runlist:"
CUTOFF_HOUR = 18
REASONS = ["Failed final check", "Mechanical problem", "Body or cosmetic", "Title or paperwork",
           "Recon not done by cutoff", "Sold before the sale", "Held for a later sale", "Other"]
AUTO_MOVED = "Held for a later sale"
AUTO_NOT_READY = "Recon not done by cutoff"
AUTO_FINAL = "Failed final check"
TOLD_YES, TOLD_NO, TOLD_NA = "yes", "no", "not needed"


# ---- which sale ------------------------------------------------------------------------------
def current_sale(j: "Jimmy", today: date | None = None) -> date:
    """The sale the board shows: today's on sale day, else the next one. The day after a sale this
    moves on, so the board's pulled list starts over (it stays on Reports > Pulled from run)."""
    today = today or j.today()
    if salecal.is_sale_day(today, j):
        return today
    return j.friday_for(today)


def _week_start(j: "Jimmy", sale: date) -> date:
    """The day after the sale before this one: a Target Run Date moved off this sale from then on is a pull."""
    return sale - timedelta(days=6)


def _after_cutoff(j: "Jimmy", sale: date) -> bool:
    cut = j.cutoff_for(sale)
    now = local(j.cfg, j.now())
    return now.date() > cut or (now.date() == cut and now.hour >= CUTOFF_HOUR)


# ---- records ---------------------------------------------------------------------------------
def _key(sale: date, car_id: str) -> str:
    return f"{KEY}{sale.isoformat()}:{car_id}"


def get(j: "Jimmy", sale: date, car_id: str) -> dict | None:
    raw = j.db.get(_key(sale, car_id))
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def _put(j: "Jimmy", r: dict) -> None:
    j.db.put(_key(date.fromisoformat(r["sale"]), r["car_id"]), json.dumps(r))


FLAG, PULLED = "flag", "pulled"


def is_flag(r: dict | None) -> bool:
    return bool(r) and r.get("state") == FLAG


def all_pulls(j: "Jimmy", include_undone: bool = False, flags: bool = False) -> list[dict]:
    """Pulled cars (flags=True: the open flags instead)."""
    out = []
    for v in j.db.get_prefix(KEY).values():
        try:
            r = json.loads(v)
        except ValueError:
            continue
        if (include_undone or not r.get("undone")) and is_flag(r) == flags:
            out.append(r)
    return sorted(out, key=lambda r: (r["sale"], r.get("ts", "")), reverse=True)


def for_sale(j: "Jimmy", sale: date, flags: bool = False) -> list[dict]:
    """This sale's pulled cars (flags=True: its open "May need pulling" flags)."""
    pre = f"{KEY}{sale.isoformat()}:"
    out = []
    for v in j.db.get_prefix(pre).values():
        try:
            r = json.loads(v)
        except ValueError:
            continue
        if not r.get("undone") and is_flag(r) == flags:
            out.append(r)
    return sorted(out, key=lambda r: r.get("ts", ""))


def is_pulled(j: "Jimmy", car_id: str, sale: date | None) -> dict | None:
    if sale is None:
        return None
    r = get(j, sale, car_id)
    return r if r and not r.get("undone") and not is_flag(r) else None


def by_car(j: "Jimmy", sale: date, flags: bool = False) -> dict[str, dict]:
    """car id -> pulled record; flags=True adds the open flags too (a pull wins)."""
    out = {r["car_id"]: r for r in for_sale(j, sale, flags=True)} if flags else {}
    out.update({r["car_id"]: r for r in for_sale(j, sale)})
    return out


def decider(j: "Jimmy", snap: "Snapshot") -> "Person | None":
    """Who decides on flagged cars (Marc, Dec 21: "Rob can decide"): an active Owner named Rob, else the
    escalation owner."""
    from . import roles
    rob = next((p for p in snap.team if p.kind == "team" and p.contact_status != "Inactive"
                and (p.name.split() or [""])[0].lower() in ("rob", "robert", "robby")
                and (roles.has(j, p, "Owner") or (p.role or "").lower() == "owner")), None)
    if rob is not None:
        return rob
    p = snap.person(j.cfg.escalation_owner)
    return p if p is not None and p.kind == "team" else None


def needs_manheim(r: dict) -> bool:
    return r.get("manheim") == TOLD_NO


def flag(j: "Jimmy", snap: "Snapshot", car: "Car", sale: date, reason: str, note: str, by: str,
         how: str) -> tuple[dict | None, bool]:
    """Jimmy's own finding: "May need pulling", for a person to decide. Never twice for one car and sale
    (a flag someone kept on the run, or a car already pulled, stays as it is)."""
    if get(j, sale, car.id) is not None:
        return get(j, sale, car.id), False
    reason = reason if reason in REASONS else "Other"
    r = {"car_id": car.id, "stock": car.stock, "vin": car.vin,
         "car": " ".join(x for x in (car.year, car.make, car.model) if x),
         "sale": sale.isoformat(), "reason": reason, "note": (note or "").strip()[:1000], "by": by, "how": how,
         "ts": j.now().isoformat(), "where": car.current_location or "", "at_auction": car.location_type == LOC_AUCTION,
         "manheim": TOLD_NA, "manheim_by": "", "manheim_ts": "", "new_run": "", "state": FLAG}
    _put(j, r)
    j.db.log("car_flagged_for_pull", car_id=car.id, actor=by, person=by, sale=sale.isoformat(), reason=reason,
             note=r["note"], how=how, at_auction=r["at_auction"])
    return r, True


def keep(j: "Jimmy", sale: date, car_id: str, by: str) -> str:
    """Keep it on the run: the flag closes and doesn't come back for this sale."""
    r = get(j, sale, car_id)
    if not is_flag(r) or r.get("undone"):
        return "That car isn't flagged."
    r.update(undone=True, undone_by=by, undone_ts=j.now().isoformat(), kept=True)
    _put(j, r)
    j.db.log("pull_flag_kept", car_id=car_id, actor=by, person=by, sale=r["sale"])
    return f"Stock {r['stock']} stays on the {salecal.label(sale)} run. Saved with your name."


def pull(j: "Jimmy", snap: "Snapshot", car: "Car", sale: date, reason: str, note: str, by: str, how: str,
         manheim: str = "", new_run: date | None = None, tell: bool = True) -> tuple[dict, bool]:
    """A person pulls the car (once per car per sale; a flag becomes the pull). Returns (record, new?)."""
    old = get(j, sale, car.id)
    if is_flag(old):  # "Pull it" on a flag: keep what Jimmy found, unless the person says otherwise
        flagged = old
        reason = reason or flagged["reason"]
        note = note or flagged.get("note", "")
        old = None
        how = f"{how} (flagged: {flagged.get('how', '')})"
    if old and not old.get("undone"):
        if note and note not in (old.get("note") or ""):
            old["note"] = ((old.get("note") or "") + " / " + note).strip(" /")[:1000]
            _put(j, old)
        return old, False
    reason = reason if reason in REASONS else "Other"
    at_auction = car.location_type == LOC_AUCTION
    if manheim not in (TOLD_YES, TOLD_NO, TOLD_NA):
        # Manheim has the car on its run once it's there, or once the list went over at the cutoff
        manheim = TOLD_NO if (at_auction or _after_cutoff(j, sale)) else TOLD_NA
    r = {"car_id": car.id, "stock": car.stock, "vin": car.vin,
         "car": " ".join(x for x in (car.year, car.make, car.model) if x),
         "sale": sale.isoformat(), "reason": reason, "note": (note or "").strip()[:1000], "by": by, "how": how,
         "ts": j.now().isoformat(), "where": car.current_location or "", "at_auction": at_auction,
         "manheim": manheim, "manheim_by": by if manheim == TOLD_YES else "",
         "manheim_ts": j.now().isoformat() if manheim == TOLD_YES else "",
         "new_run": new_run.isoformat() if new_run else "", "state": PULLED}
    _put(j, r)
    j.db.log("car_pulled_from_run", car_id=car.id, actor=by, person=by, sale=sale.isoformat(), reason=reason,
             note=r["note"], how=how, at_auction=at_auction, manheim=manheim)
    for job in j.db.jobs(car_id=car.id):  # no drive to the auction for a pulled car
        if job["kind"] == "auction_run" and job["status"] == "open":
            j.db.update_job(job["id"], status="cancelled")
            j.db.log("transport_job_cancelled", car_id=car.id, job_id=job["id"], reason="pulled from the run")
    if needs_manheim(r):
        if tell:
            _tell(j, snap, car, r)
        else:  # moved on the run list, maybe one of many: one text for all of them (tell_waiting)
            r["tell_later"] = True
            _put(j, r)
    return r, True


def _tell(j: "Jimmy", snap: "Snapshot", car: "Car", r: dict) -> None:
    """One text: Manheim has this car on its run and must pull it."""
    if j.cfg.read_only:
        return
    k = f"pulled_tell:{r['sale']}:{car.id}"
    if j.db.already_sent(k):
        return
    j.db.mark_sent(k)
    from . import templates as T, todo
    sale = date.fromisoformat(r["sale"])
    names = [r["by"], j.cfg.escalation_owner]
    for n in dict.fromkeys(names):
        p = snap.person(n) if n else None
        if p is None or p.kind != "team":
            continue
        link = todo.page_link(j.cfg, p.name, j.db) + "/board#pulled"
        body = (f"{T.SIGN}: PULL FROM THE RUN. Stock {car.stock} {r['car']} is off the {salecal.label(sale)} sale "
                f"({r['reason']}{': ' + r['note'][:80] if r['note'] else ''}). Tell {j.cfg.auction_location} to pull it, "
                f"then tap Manheim told on the recon board: {link}")
        j._send(p, body, kind="pulled_from_run", cars=[car])


def tell_waiting(j: "Jimmy", snap: "Snapshot", sale: date) -> None:
    """One text for every car moved off this run on the run list that Manheim still has to be told about."""
    if j.cfg.read_only:
        return
    rows = [r for r in for_sale(j, sale) if r.get("tell_later") and needs_manheim(r)
            and not j.db.already_sent(f"pulled_tell:{r['sale']}:{r['car_id']}")]
    if not rows:
        return
    from . import templates as T, todo
    for r in rows:
        j.db.mark_sent(f"pulled_tell:{r['sale']}:{r['car_id']}")
    lines = "\n".join(f"- {r['stock']} {r['car']}: {r['note'][:60] or r['reason']}" for r in rows[:10])
    more = f"\n...and {len(rows) - 10} more" if len(rows) > 10 else ""
    cars = [c for c in (snap.car(r["car_id"]) for r in rows) if c is not None]
    for n in dict.fromkeys([*(r["by"] for r in rows), j.cfg.escalation_owner]):
        p = snap.person(n) if n else None
        if p is None or p.kind != "team":
            continue
        link = todo.page_link(j.cfg, p.name, j.db) + "/board#pulled"
        j._send(p, f"{T.SIGN}: {len(rows)} car{'s' if len(rows) != 1 else ''} moved off the {salecal.label(sale)} run. "
                   f"Tell {j.cfg.auction_location} to pull {'them' if len(rows) != 1 else 'it'}, then tap Manheim told: {link}\n"
                   + lines + more, kind="pulled_from_run", cars=cars)


def tell_flags(j: "Jimmy", snap: "Snapshot", rows: list[dict]) -> None:
    """One text to the decider for this run's new flags (never one per car). Not in read-only mode."""
    rows = [r for r in rows if is_flag(r)]
    if not rows or j.cfg.read_only:
        return
    p = decider(j, snap)
    if p is None:
        return
    from . import templates as T, todo
    sale = date.fromisoformat(rows[0]["sale"])
    lines = [f"- {r['stock']} {r['car']}: {r['reason']}" + (f" ({r['note'][:60]})" if r.get("note") else "")
             for r in rows[:8]]
    more = f"\n...and {len(rows) - 8} more" if len(rows) > 8 else ""
    link = todo.page_link(j.cfg, p.name, j.db) + "/board#pulled"
    body = (f"{T.SIGN}: {len(rows)} car{'s' if len(rows) != 1 else ''} may need pulling from the "
            f"{salecal.label(sale)} run. Pull it or keep it on the run: {link}\n" + "\n".join(lines) + more)
    cars = [c for c in (snap.car(r["car_id"]) for r in rows) if c is not None]
    j._send(p, body, kind="pull_flags", cars=cars)


def set_manheim(j: "Jimmy", sale: date, car_id: str, value: str, by: str) -> str:
    r = get(j, sale, car_id)
    if not r or r.get("undone"):
        return "That car isn't on the pulled list."
    if value not in (TOLD_YES, TOLD_NO, TOLD_NA):
        return "Pick Told or Not needed."
    r.update(manheim=value, manheim_by=by, manheim_ts=j.now().isoformat())
    _put(j, r)
    j.db.log("pulled_manheim_told", car_id=car_id, actor=by, person=by, sale=r["sale"], manheim=value)
    return {TOLD_YES: f"Saved: {j.cfg.auction_location} was told to pull stock {r['stock']}.",
            TOLD_NA: f"Saved: stock {r['stock']} wasn't on {j.cfg.auction_location}'s run, nothing to tell.",
            TOLD_NO: f"Saved: {j.cfg.auction_location} still needs to be told about stock {r['stock']}."}[value]


def undo(j: "Jimmy", sale: date, car_id: str, by: str) -> str:
    r = get(j, sale, car_id)
    if not r or r.get("undone"):
        return "That car isn't on the pulled list."
    r.update(undone=True, undone_by=by, undone_ts=j.now().isoformat())
    _put(j, r)
    j.db.log("pulled_undone", car_id=car_id, actor=by, person=by, sale=r["sale"])
    return f"Stock {r['stock']} is back on the {salecal.label(sale)} run. Its Target Run Date wasn't changed."


# ---- found by Jimmy --------------------------------------------------------------------------
def on_final_fail(j: "Jimmy", snap: "Snapshot", car: "Car", p: "Person", fails: list[str]) -> str:
    """A failed final check on a car in this week's run that is at the auction already, or after the
    cutoff (when it can't be redone in time). Returns a line for the inspector's message, or ''."""
    sale = current_sale(j)
    if salecal.effective(car.target_sale, j) != sale or car.status not in (IN_STOCK, PENDING):
        return ""
    if car.location_type != LOC_AUCTION and j.today() < j.cutoff_for(sale):
        return ""
    r, new = flag(j, snap, car, sale, AUTO_FINAL, "Failed: " + ", ".join(fails), p.name, "failed final check")
    if not new:
        return ""
    tell_flags(j, snap, [r])
    who = decider(j, snap)
    return (f" It's flagged on the recon board as may need pulling from the {salecal.label(sale)} run"
            + (f"; {who.name.split()[0]} decides." if who else "."))


def _who_moved(j: "Jimmy", car: "Car", since: datetime | None) -> str:
    evs = [e for e in j.db.events("field_change", car_id=car.id, since=since)
           if (e.get("data") or {}).get("field") == "target_sale"]
    return evs[-1]["actor"] if evs else "Kintone"


def _ready(j: "Jimmy", car: "Car", last: dict) -> bool:
    from . import auction, inspections
    fin = last.get(inspections.FINAL)
    return auction.ready(car) and not (fin and fin.get("outcome") == "fail")


def watch(j: "Jimmy", snap: "Snapshot") -> list[dict]:
    """Every run: catch cars that left this sale's run list, and (after the cutoff) cars on it that
    aren't ready. Writes only Jimmy's own database, so it runs in read-only mode too (no texts then)."""
    sale = current_sale(j)
    on = {c.id for c in snap.cars if c.status in (IN_STOCK, PENDING) and salecal.effective(c.target_sale, j) == sale}
    lk = f"{LIST_KEY}{sale.isoformat()}"
    raw = j.db.get(lk)
    try:
        seen: set[str] = set(json.loads(raw)) if raw else set()
    except ValueError:
        seen = set()
    made: list[dict] = []
    from . import nosale
    if raw is not None and j.today() >= _week_start(j, sale):
        for cid in sorted(seen - on):
            car = snap.car(cid)
            if car is None or car.status not in (IN_STOCK, PENDING) or is_pulled(j, cid, sale) \
                    or nosale.left_run(j, cid, sale):
                continue
            new_run = salecal.effective(car.target_sale, j)
            who = _who_moved(j, car, j.now() - timedelta(days=8))
            note = (f"Target Run Date moved to {fmt_date(new_run)}" if new_run else "Target Run Date cleared")
            r, new = flag(j, snap, car, sale, AUTO_MOVED, note, who, "run date moved")
            if new:
                made.append(r)
    if _after_cutoff(j, sale) and j.today() <= sale:
        from . import inspections
        latest = inspections.latest(j)
        for cid in sorted(on):
            car = snap.car(cid)
            if car is None or car.location_type == LOC_AUCTION or is_pulled(j, cid, sale):
                continue
            if not _ready(j, car, latest.get(cid, {})):
                fin = latest.get(cid, {}).get(inspections.FINAL)
                failed = bool(fin and fin.get("outcome") == "fail")
                left = ", ".join(s.type for s in car.open_steps()) or ("no check-in" if not car.steps else "")
                note = ("Last final check failed" if failed else f"Not done at the cutoff: {left}") if (failed or left) else ""
                r, new = flag(j, snap, car, sale, AUTO_FINAL if failed else AUTO_NOT_READY, note, "Jimmy",
                              "not ready at the cutoff")
                if new:
                    made.append(r)
    j.db.put(lk, json.dumps(sorted(seen | on)))
    tell_flags(j, snap, made)
    tell_waiting(j, snap, sale)
    return made


# ---- by hand -----------------------------------------------------------------------------------
def can_pull(j: "Jimmy", p: "Person | None") -> bool:
    from . import search
    return search.can_edit(j, p)


def act(j: "Jimmy", snap: "Snapshot", p: "Person", form: dict[str, str]) -> str:
    """The board's buttons: pull, manheim, undo."""
    if not can_pull(j, p):
        return "Only managers and owners can pull a car from the run."
    action = form.get("action", "")
    try:
        sale = date.fromisoformat(form.get("sale", "")) if form.get("sale") else current_sale(j)
    except ValueError:
        sale = current_sale(j)
    if action == "manheim":
        return set_manheim(j, sale, form.get("car", ""), form.get("value", ""), p.name)
    if action == "undo":
        return undo(j, sale, form.get("car", ""), p.name)
    if action == "keep":
        return keep(j, sale, form.get("car", ""), p.name)
    if action == "pull_flag":
        car = snap.car(form.get("car", ""))
        r0 = get(j, sale, form.get("car", ""))
        if car is None or not is_flag(r0) or r0.get("undone"):
            return "That car isn't flagged any more."
        r, _ = pull(j, snap, car, sale, "", "", p.name, "by hand")
        msg = f"Stock {car.stock} is pulled from the {salecal.label(sale)} run ({r['reason']}). Saved with your name."
        if needs_manheim(r):
            msg += f" Tell {j.cfg.auction_location} to pull it, then tap Manheim told."
        return msg
    if action != "pull":
        return ""
    from .costs import find_car
    car = find_car(snap, (form.get("stock") or "").strip())
    if car is None:
        return "Couldn't find that car. Type the stock number or the last 6 of the VIN."
    reason = form.get("reason", "")
    if reason not in REASONS:
        return "Pick why it's being pulled."
    note = (form.get("note") or "").strip()
    if reason == "Other" and not note:
        return "Say why in the note when the reason is Other."
    when = form.get("new_run", "next")
    new_run = None
    if when == "next":
        new_run = salecal.sale_for(sale + timedelta(days=1), j.cfg.sale_cutoff_weekday, j)
    elif when not in ("", "later"):
        try:
            new_run = date.fromisoformat(when)
        except ValueError:
            new_run = None
    told = TOLD_YES if form.get("told") == "1" else ""
    r, new = pull(j, snap, car, sale, reason, note, p.name, "by hand", manheim=told, new_run=new_run)
    if not new:
        return f"Stock {car.stock} was already pulled from the {salecal.label(sale)} run ({r['reason']})."
    then: list[str] = []
    if new_run and salecal.effective(car.target_sale, j) == sale:
        from . import runmove
        then = runmove.redate(j, snap, car, new_run, p.name, f"pulled from the {sale.isoformat()} run")
    msg = f"Stock {car.stock} is flagged as pulled from the {salecal.label(sale)} run ({reason})."
    if new_run:
        msg += " ".join([f" New Target Run Date {fmt_date(new_run)}.", *then])
    if needs_manheim(r):
        msg += f" Tell {j.cfg.auction_location} to pull it, then tap Manheim told."
    return msg


def tasks(j: "Jimmy", snap: "Snapshot", p: "Person") -> list:
    """"Pull from the run?" on the decider's list, one per flagged car of this sale."""
    who = decider(j, snap)
    if who is None or who.name != p.name:
        return []
    from . import todo
    sale = current_sale(j)
    out = []
    for r in for_sale(j, sale, flags=True):
        car = snap.car(r["car_id"])
        if car is None:
            continue
        detail = (f"Jimmy flagged it for the {salecal.label(sale)} run: {r['reason']}"
                  + (f" ({r['note']})" if r.get("note") else "") + ". Pull it, or keep it on the run.")
        out.append(todo.Task(f"prun:{sale.isoformat()}:{car.id}", "Pull from the run?", car.label, detail,
                             [("open", "Decide on the recon board")],
                             href=f"{todo.page_link(j.cfg, p.name, j.db)}/board#pulled", urgent=True))
    return out


# ---- what it looks like ------------------------------------------------------------------------
CSS = """
.pr-card{background:#fff;border:1.5px solid #e2a19b;border-left:5px solid #c62828;border-radius:12px;padding:12px 14px;
 margin:14px 0}.pr-card h3{margin:0 0 4px}.pr-card .sub{color:#555;font-size:13.5px;margin:0 0 8px}
.pr-row{border-top:1px solid #f0f1f3;padding:9px 0;display:flex;flex-wrap:wrap;gap:6px 14px;align-items:flex-start}
.pr-row .c{flex:1 1 230px}.pr-row .c b{font-size:15px}.pr-row .why{color:#b3261e;font-weight:700}
.pr-row .meta{color:#555;font-size:13px}.pr-row form{display:inline}.pr-row button{font-size:13px;padding:6px 10px;
 border-radius:8px;border:1px solid #33373d;background:#fff;cursor:pointer;margin:2px 4px 2px 0}
.pr-row button.go{background:#c62828;border-color:#c62828;color:#fff}
.pr-told{font-size:13px;font-weight:700;border-radius:999px;padding:3px 10px;display:inline-block}
.pr-told.no{background:#fdecea;color:#b3261e}.pr-told.yes{background:#e7f5ec;color:#1e6b3a}
.pr-told.na{background:#f0f1f3;color:#555}
.pr-flags{background:#fff8e1;border:1px solid #f1e2a8;border-radius:10px;padding:8px 12px;margin:6px 0 10px}
.pr-flags h4{margin:0 0 2px;color:#6d4c00}.pr-flag .fwhy{color:#8a5a00;font-weight:700}
.pr-add summary{cursor:pointer;font-weight:600;margin-top:8px}.pr-add input,.pr-add select{font-size:15px;padding:7px;
 border:1px solid #ccc;border-radius:6px;margin:4px 6px 4px 0}.pr-add .note{width:100%;box-sizing:border-box}
"""


def told_html(j: "Jimmy", r: dict) -> str:
    m = r.get("manheim")
    if m == TOLD_YES:
        when = ""
        if r.get("manheim_ts"):
            when = f" {local(j.cfg, datetime.fromisoformat(r['manheim_ts'])):%a %m/%d %I:%M %p}"
        return f"<span class='pr-told yes'>Manheim told</span> <span class=meta>by {escape(r.get('manheim_by') or '?')}{when}</span>"
    if m == TOLD_NA:
        return "<span class='pr-told na'>Not on Manheim's run</span>"
    return "<span class='pr-told no'>Manheim NOT told yet</span>"


def _when(j: "Jimmy", ts: str) -> str:
    try:
        return f"{local(j.cfg, datetime.fromisoformat(ts)):%a %m/%d %I:%M %p}"
    except (ValueError, TypeError):
        return ""


def _car_href(j: "Jimmy", snap: "Snapshot", r: dict, q: str) -> str:
    from . import carpage
    car = snap.car(r["car_id"])
    return f"{carpage.path(j.cfg, car)}{q}" if car is not None else ""


def flag_row_html(j: "Jimmy", snap: "Snapshot", r: dict, q: str, action: str, me: str, buttons: bool) -> str:
    """A "May need pulling" flag: what Jimmy found, and Pull it / Keep it on the run."""
    href = _car_href(j, snap, r, q)
    title = f"<b>STK {escape(r['stock'])}</b> {escape(r.get('car', ''))}"
    title = f"<a href='{escape(href)}' style='color:inherit'>{title}</a>" if href else title
    car = snap.car(r["car_id"])
    now = (car.current_location if car is not None else "") or r.get("where") or "Unknown"
    who = r.get("by") or "Jimmy"
    meta = (f"Flagged {_when(j, r.get('ts', ''))} · {escape(r.get('how') or '')}"
            + (f" ({escape(who)})" if who != "Jimmy" else "") + f" · now at {escape(now)}")
    btns = ""
    if buttons:
        hid = (f"<input type=hidden name=sale value='{escape(r['sale'])}'><input type=hidden name=car value='{escape(r['car_id'])}'>"
               + (f"<input type=hidden name=me value='{escape(me)}'>" if me else ""))
        btns = (f"<form method=post action='{escape(action)}'>{hid}<input type=hidden name=action value=pull_flag>"
                "<button class=go>Pull it</button></form>"
                f"<form method=post action='{escape(action)}'>{hid}<input type=hidden name=action value=keep>"
                "<button>Keep it on the run</button></form>")
    return (f"<div class='pr-row pr-flag'><div class=c>{title}<div><span class=fwhy>May need pulling: "
            f"{escape(r['reason'])}</span>" + (f" ({escape(r['note'])})" if r.get("note") else "")
            + f"</div><div class=meta>{meta}</div></div><div>{btns}</div></div>")


def row_html(j: "Jimmy", snap: "Snapshot", r: dict, q: str, action: str, me: str, buttons: bool) -> str:
    href = _car_href(j, snap, r, q)
    title = f"<b>STK {escape(r['stock'])}</b> {escape(r.get('car', ''))}"
    title = f"<a href='{escape(href)}' style='color:inherit'>{title}</a>" if href else title
    car = snap.car(r["car_id"])
    now = (car.current_location if car is not None else "") or r.get("where") or "Unknown"
    run = car.target_sale if car is not None else None
    meta = (f"Pulled by <b>{escape(r.get('by') or '?')}</b> {_when(j, r.get('ts', ''))}"
            + (f" · {escape(r['how'])}" if r.get("how") and r.get("how") != "by hand" else "")
            + f" · now at {escape(now)}"
            + (f" · new run {fmt_date(run)}" if run and run.isoformat() != r["sale"] else " · no new run date yet"))
    btns = ""
    if buttons:
        hid = (f"<input type=hidden name=sale value='{escape(r['sale'])}'><input type=hidden name=car value='{escape(r['car_id'])}'>"
               + (f"<input type=hidden name=me value='{escape(me)}'>" if me else ""))
        if r.get("manheim") == TOLD_NO:
            btns += (f"<form method=post action='{escape(action)}'>{hid}<input type=hidden name=action value=manheim>"
                     f"<button class=go name=value value='{TOLD_YES}'>Manheim told</button>"
                     f"<button name=value value='{TOLD_NA}'>Wasn't on their run</button></form>")
        btns += (f"<form method=post action='{escape(action)}'>{hid}<input type=hidden name=action value=undo>"
                 "<button title='Pulled by mistake: put it back on this run'>Back on this run</button></form>")
    return (f"<div class=pr-row><div class=c>{title}<div><span class=why>{escape(r['reason'])}</span>"
            + (f": {escape(r['note'])}" if r.get("note") else "") + f"</div><div class=meta>{meta}</div></div>"
            f"<div>{told_html(j, r)}<div>{btns}</div></div></div>")


def board_tile(j: "Jimmy", snap: "Snapshot") -> str:
    """The KPI tile on the board: count + the reasons."""
    sale = current_sale(j)
    rows = for_sale(j, sale)
    flags = for_sale(j, sale, flags=True)
    ftile = ""
    if flags:
        fwhy = "<br>".join(f"{n} {escape(k.lower())}" for k, n in Counter(r["reason"] for r in flags).most_common(3))
        ftile = (f"<div class='warn pr-ftile'><a href='#pulled'><b>{len(flags)}</b></a>may need pulling from "
                 f"{salecal.short(sale, j)} run<small style='display:block;color:#8a5a00;font-size:12px;"
                 f"margin-top:2px'>{fwhy}</small></div>")
    if not rows:
        return ftile
    why = Counter(r["reason"] for r in rows)
    n_tell = sum(1 for r in rows if needs_manheim(r))
    reasons = "<br>".join(f"{n} {escape(k.lower())}" for k, n in why.most_common(3))
    return (f"<div class='bad pr-tile'><a href='#pulled'><b>{len(rows)}</b></a>pulled from {salecal.short(sale, j)} run"
            f"<small style='display:block;color:#b3261e;font-size:12px;margin-top:2px'>{reasons}"
            + (f"<br><b style='font-size:12px;display:inline'>{n_tell} Manheim not told</b>" if n_tell else "")
            + "</small></div>" + ftile)


def board_card(j: "Jimmy", snap: "Snapshot", q: str, base: str, me: str) -> str:
    """The recon board's "Pulled from this week's run" card (current sale only). Buttons only when a
    manager opened the board from their own list or the dashboard (me), never on the shared board link."""
    sale = current_sale(j)
    rows = for_sale(j, sale)
    action = f"{base}/pulled"
    edit = bool(me)
    h = [f"<style>{CSS}</style><div class=pr-card id=pulled><h3>Pulled from the {salecal.short(sale, j)} run"
         f" ({len(rows)})</h3>"
         f"<p class=sub>Every car taken off this sale's run, why, who pulled it, and whether "
         f"{escape(j.cfg.auction_location)} was told. Starts over the day after the sale; every week stays on "
         + (f"<a href='{escape(base)}/pulled'>Reports, then Pulled from run</a>.</p>" if me else
            "Reports, then Pulled from run.</p>")]
    flags = for_sale(j, sale, flags=True)
    if flags:
        who = decider(j, snap)
        h.append(f"<div class=pr-flags><h4>May need pulling ({len(flags)})</h4><p class=meta style='margin:0'>"
                 "Jimmy found these. They're still on the run until someone taps Pull it"
                 + (f"; {escape(who.name)} decides" if who else "") + ".</p>")
        for r in flags:
            h.append(flag_row_html(j, snap, r, q, action, me, edit))
        h.append("</div>")
    if not rows:
        h.append("<p class=meta style='margin:0'>Nothing pulled from this run.</p>")
    for r in sorted(rows, key=lambda r: (not needs_manheim(r), r.get("ts", ""))):
        h.append(row_html(j, snap, r, q, action, me, edit))
    if edit:
        opts = "".join(f"<option>{escape(x)}</option>" for x in REASONS)
        nxt = salecal.sale_for(sale + timedelta(days=1), j.cfg.sale_cutoff_weekday, j)
        h.append(f"<details class=pr-add><summary>Pull a car from this run</summary>"
                 f"<form method=post action='{escape(action)}'><input type=hidden name=action value=pull>"
                 f"<input type=hidden name=sale value='{sale.isoformat()}'>"
                 + (f"<input type=hidden name=me value='{escape(me)}'>" if me else "")
                 + "<input name=stock placeholder='Stock or last 6 of VIN' required>"
                 f"<select name=reason required><option value=''>Why?</option>{opts}</select>"
                 f"<select name=new_run><option value=next>New run date: {salecal.short(nxt, j)}</option>"
                 "<option value=later>Decide the run date later</option></select><br>"
                 "<input class=note name=note placeholder='What happened (white smoke, title not in, ...)'><br>"
                 f"<label style='font-size:14px'><input type=checkbox name=told value=1> {escape(j.cfg.auction_location)} "
                 "already told</label><br><button class=go style='font-size:15px;padding:8px 14px;border-radius:8px;"
                 "border:0;background:#c62828;color:#fff;margin-top:6px'>Pull it</button></form></details>")
    h.append("</div>")
    return "".join(h)


def tile_tag(r: dict | None) -> str:
    """The red tag on the car's tile in Cars by step."""
    if not r:
        return ""
    sale = date.fromisoformat(r["sale"])
    if is_flag(r):
        return (f"<span class='tg yel pulltag' title='Flagged by Jimmy: still on the run until someone pulls it'>"
                f"May need pulling: {escape(r['reason'])}</span>")
    return (f"<span class='tg red pulltag' title='Pulled by {escape(r.get('by') or '?', quote=True)}'>Pulled from "
            f"{salecal.short(sale)} run: {escape(r['reason'])}</span>")


def report(j: "Jimmy", snap: "Snapshot", q: str = "", week: str = "") -> str:
    """Reports > Pulled from run: every week, by reason."""
    rows = all_pulls(j)
    by_sale: dict[str, list[dict]] = {}
    for r in rows:
        by_sale.setdefault(r["sale"], []).append(r)
    cur = current_sale(j).isoformat()
    by_sale.setdefault(cur, [])
    nflag = Counter(r["sale"] for r in all_pulls(j, include_undone=True, flags=True))
    for w in nflag:
        by_sale.setdefault(w, [])
    h = [f"<style>{CSS}</style>"]
    h.append("<p>Every car taken off a sale's run, by week: why, who pulled it and whether "
             f"{escape(j.cfg.auction_location)} was told. The recon board shows only this week's.</p>")
    if rows:
        tot = Counter(r["reason"] for r in rows)
        h.append("<div class=card><h3 style='margin-top:0'>Why cars get pulled (all weeks)</h3><table>"
                 "<tr><th>Reason</th><th>Cars</th></tr>"
                 + "".join(f"<tr><td>{escape(k)}</td><td>{n}</td></tr>" for k, n in tot.most_common())
                 + f"<tr><td><b>Total</b></td><td><b>{len(rows)}</b></td></tr></table></div>")
    weeks = sorted(by_sale, reverse=True)
    h.append("<div class=card><h3 style='margin-top:0'>By week</h3><table><tr><th>Sale</th><th>Pulled</th>"
             "<th>Reasons</th><th>Manheim not told</th><th>Flagged by Jimmy, not pulled</th></tr>")

    for w in weeks:
        rs = by_sale[w]
        d = date.fromisoformat(w)
        why = ", ".join(f"{n} {k.lower()}" for k, n in Counter(r["reason"] for r in rs).most_common())
        nt = sum(1 for r in rs if needs_manheim(r))
        h.append(f"<tr><td><a href='?week={w}#w{w}'>{escape(salecal.label(d))} {d.year}</a>"
                 f"{' (this week)' if w == cur else ''}</td><td>{len(rs)}</td><td>{escape(why)}</td>"
                 f"<td>{'<b style=color:#c62828>' + str(nt) + '</b>' if nt else '0'}</td><td>{nflag.get(w, 0)}</td></tr>")
    h.append("</table></div>")
    show = week if week in by_sale else cur
    rs = by_sale.get(show, [])
    d = date.fromisoformat(show)
    h.append(f"<div class=pr-card id='w{show}'><h3>{escape(salecal.label(d))} {d.year} sale: {len(rs)} pulled</h3>")
    if not rs:
        h.append("<p class=meta>Nothing pulled from this run.</p>")
    for r in rs:
        h.append(row_html(j, snap, r, q, "", "", False))
    h.append("</div>")
    return "".join(h)


# ---- routes ----------------------------------------------------------------------------------
def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: the board card's buttons post here; Reports > Pulled from run."""
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt, page

    @app.get("/dashboard/pulled", response_class=HTMLResponse)
    def dash_pulled(req: Request, week: str = "") -> str:
        snap, u = need(req)
        return adapt(j, page("Pulled from run", "Glenside Auto Sales · cars taken off a sale's run, by week",
                             report(j, snap, "", week)), u, "/pulled")

    @app.post("/dashboard/pulled")
    async def dash_pulled_post(req: Request) -> Response:
        snap, u = need(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "pulled from run", form, req)
        return go("/dashboard#pulled", act(j, snap, u.person, form))


def register_staff(app: Any, get_j: Any, me_of: Any) -> None:
    """/t/<code>/pulled: the board opened from a manager's own list posts here."""
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from .dashboard import page

    @app.get("/t/{c}/pulled", response_class=HTMLResponse)
    def staff_pulled(c: str, week: str = "") -> str:
        snap, p = me_of(c)
        j = get_j()
        if not can_pull(j, p):
            raise HTTPException(404)
        return page("Pulled from run", f"Glenside Auto Sales · <a href='/t/{c}/board' style='color:inherit'>back to the board</a>",
                    report(j, snap, f"?me={c}", week))

    @app.post("/t/{c}/pulled")
    async def staff_pulled_post(c: str, req: Request) -> Response:
        snap, p = me_of(c)
        j = get_j()
        form = {k: str(v) for k, v in (await req.form()).items()}
        j.db.log("page_action", person=p.name if p else "", page="pulled from run", action=form.get("action", ""),
                 fields={k: v for k, v in form.items() if k != "me"})
        msg = act(j, snap, p, form)
        return RedirectResponse(f"/t/{c}/board?msg={quote(msg[:400])}#pulled", status_code=303)
