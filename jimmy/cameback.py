"""Car came back: one form for an undone sale (Marc, Dec 27, from Rob's question "do I need to do more?").

A buyer returns a car we sold. The arbitration email makes the Sales ARB claim and asks people to act, but the car
stayed Sold in Kintone, so it never got back on the board. This is the one step that brings it back.

* Where: the Status box of a sold car's page ("In stock"). Its Inbox card, its Sales ARB claim and Pending & sold link
  there. Owners and Managers, the same people who change a status (carstatus.can_set). Vendors never see it.
* One record per car (Marc's SOP): the same Kintone record goes back to IN STOCK. No A/B record is made. Purchase
  price, in-stock date and stock number are never touched. If another record with this VIN is already in stock or
  pending, nothing is changed.
* The old sale: Sold Date and Sold Price are cleared in Kintone in the same write, after being kept on the car's Sales
  ARB claim. If Kintone won't clear them, the status alone is changed and the message says so.
* Sales ARB: the claim for that sale becomes "Buyer withdrew (car back)" with the return date, or one is added.
* Then what the form says: where the car is, its next Target Run Date (none = it goes on the "Enter Target Run Dates"
  item) and the repair it needs, as a normal recon step.
* Checks made before it came back no longer count: it waits for a new check-in, and its old final check can't show it as
  ready (inspections.py asks since()). The old checks stay on its page.
* Nobody is texted. Money owed on the undone sale is left to Deal Jacket Closing, which follows Manheim's file.

The status is written first. If a later part fails the car is still back in stock, and the message names what's left.
"Marked sold by mistake" is a plain status change, with none of this.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from html import escape
from typing import TYPE_CHECKING, Any, Callable

from . import carstatus, salecal
from .models import IN_STOCK, NO_STATUS, PENDING, SOLD, Car
from .util import fmt_date

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Person, Snapshot

KEY = "cameback:"  # cameback:<car id> -> the car's latest return
LATER = "later"
MAX_NOTE = 1000


# ---- the last return ------------------------------------------------------------------------------
def last(j: "Jimmy", car_id: str) -> dict | None:
    raw = j.db.get_prefix(KEY).get(f"{KEY}{car_id}")
    return json.loads(raw) if raw else None


def since(j: "Jimmy", car_id: str) -> datetime | None:
    """When the car last came back. Inspections before this don't count any more."""
    r = last(j, car_id)
    return datetime.fromisoformat(r["ts"]) if r else None


def still_counts(j: "Jimmy", rows: list[dict]) -> list[dict]:
    """Inspection rows without the ones made before their car came back."""
    from .util import local
    back = {k.removeprefix(KEY): datetime.fromisoformat(json.loads(v)["ts"]) for k, v in j.db.get_prefix(KEY).items()}
    if not back:
        return rows
    return [r for r in rows if str(r["car_id"]) not in back or local(j.cfg, r["ts"]) >= local(j.cfg, back[str(r["car_id"])])]


def claim(j: "Jimmy", car: Car) -> dict | None:
    """The Sales ARB claim this return belongs to."""
    from . import salearb
    if not car.vin:
        return None
    return salearb._match(salearb.rows(j, car.vin), {"sale_on": car.sold_date.isoformat()} if car.sold_date else {})


# ---- saving it --------------------------------------------------------------------------------------
def _check(j: "Jimmy", snap: "Snapshot", car: Car, form: dict[str, str]) -> tuple[str, dict[str, Any]]:
    """(what's wrong or '', the form read). Everything is checked before anything is saved."""
    from . import boardmove, fixloc, runmove, salearb
    f: dict[str, Any] = {"note": (form.get("note") or "").strip()[:MAX_NOTE], "reason": (form.get("reason_type") or "").strip()}
    if car.status not in (SOLD, NO_STATUS):  # no status: blanked in Kintone, so it is on no list (Rob, Dec 28)
        return f"stock {car.stock} isn't marked Sold any more", f
    if not car.vin:
        return "the car has no VIN in Kintone", f
    twin = next((c for c in snap.cars if c.id != car.id and c.vin and c.vin.strip().upper() == car.vin.strip().upper()
                 and c.status in (IN_STOCK, PENDING)), None)
    if twin is not None:
        return f"stock {twin.stock} has the same VIN and is already {carstatus.LABELS[twin.status].lower()}. One record per car", f
    where, other = form.get("where", ""), form.get("other", "")
    f["place"] = fixloc.resolve(j, where, other)
    if f["place"] is None:
        return "say where the car is now", f
    if where == "other" and carstatus.looks_like_status(f["place"][0]) and f["place"][0] not in fixloc._places(j):
        return "say where the car is now, not its status", f
    run = form.get("run", "")
    if run == LATER:
        f["run"] = None
    else:
        try:
            f["run"] = date.fromisoformat(run)
        except ValueError:
            return "pick its next Target Run Date, or \"Don't know yet\"", f
        if f["run"] not in runmove.sales(j):
            return salecal.bad_target(f["run"], j) or "that sale is over", f
    f["step"], f["work"] = form.get("step", ""), (form.get("work") or "").strip()[:MAX_NOTE]
    if f["step"] and f["step"] not in boardmove.add_types(j, snap):
        return "pick the repair from the list", f
    if f["work"] and not f["step"]:
        return "pick what kind of repair it is", f
    if f["reason"] and f["reason"] not in salearb.REASONS:
        return "pick why it came back from the list", f
    try:
        f["back"] = date.fromisoformat(form.get("back", ""))
    except ValueError:
        return "enter the date it came back to us", f
    if f["back"] > j.today():
        return "the date it came back can't be in the future", f
    if car.sold_date and f["back"] < car.sold_date:
        return f"it was sold {fmt_date(car.sold_date)}, so it can't have come back before that", f
    charges = (form.get("charges") or "").strip()
    f["charges"] = salearb._money(charges) if charges else None
    if charges and (f["charges"] is None or f["charges"] < 0):
        return "the charges should be dollars, like 650", f
    return "", f


def act(j: "Jimmy", snap: "Snapshot", car: Car, p: "Person", form: dict[str, str]) -> str:
    if not carstatus.can_set(j, p):
        return "Only owners and managers can put a car back in stock."
    wrong, f = _check(j, snap, car, form)
    if wrong:
        return f"Not saved: {wrong}."
    from .salearb import _find, _money
    sold_on, price = car.sold_date, _money(_find(car.details, "sold price", "soldprice"))
    ymm = " ".join(x for x in (car.year, car.make, car.model) if x)
    ok, msg = carstatus.set_status(j, p, car_id=car.id, vin=car.vin, stock=car.stock, ymm=ymm, old=car.status, new=IN_STOCK,
                                   note=f["note"], came_back=True)
    if not ok:
        return msg
    # from here on the car is back: each part is tried, and what didn't work is named
    j.db.put(f"{KEY}{car.id}", json.dumps({"ts": j.now().isoformat(), "by": p.name, "back": f["back"].isoformat(),
                                           "sold_on": sold_on.isoformat() if sold_on else "", "sold_price": price}))
    raw = getattr(j, "kintone_raw", None)
    if hasattr(raw, "recent"):
        raw.recent.clear()  # Kintone's answer from before the change
    done, left = [], []

    def part(what: str, by_hand: str, fn: Callable[[], str]) -> None:
        try:
            said = fn()
            if said:
                done.append(said)
        except Exception as e:  # noqa: BLE001
            j.db.log("came_back_failed", car_id=car.id, actor=p.name, person=p.name, part=what, error=repr(e)[:400])
            left.append(by_hand)
    part("claim", "update its Sales ARB claim", lambda: _claim(j, car, p, f, sold_on, price))
    try:
        fresh = j.k.snapshot()
        now = fresh.car(car.id)
    except Exception as e:  # noqa: BLE001
        j.db.log("came_back_failed", car_id=car.id, actor=p.name, person=p.name, part="read", error=repr(e)[:400])
        now = None
    if now is None:
        left.append("set where it is, its Target Run Date and its repair")
    else:
        part("location", "set where it is", lambda: _place(j, now, p, f))
        if f["step"]:
            part("step", "add its repair", lambda: _step(j, fresh, now, p, f))
        part("run date", "set its Target Run Date", lambda: _run(j, now, p, f))
    j.db.log("car_came_back", car_id=car.id, actor=p.name, person=p.name, stock=car.stock, sold_on=sold_on.isoformat() if sold_on else "",
             sold_price=price, back=f["back"].isoformat(), where=f["place"][0], step=f["step"], left=left,
             run=f["run"].isoformat() if f["run"] else "")
    if left:  # first, because the page shows the start of a long message
        msg += f" These didn't save, so do them by hand: {'; '.join(left)}."
    return f"{msg} {' '.join(done)}"


def _claim(j: "Jimmy", car: Car, p: "Person", f: dict, sold_on: date | None, price: float | None) -> str:
    from . import salearb as S
    cur = claim(j, car)
    vals = {"sale_on": sold_on.isoformat() if sold_on else "", "sale_price": price, "outcome": S.WITHDREW,
            "returned_on": f["back"].isoformat(), "stock": car.stock, "bought_from": car.source,
            "purchase_price": car.purchase_price, "car_label": f"{car.year} {car.make} {car.model}".strip()}
    if not vals["sale_on"] and cur is None:
        vals["arb_on"] = f["back"].isoformat()  # no sale date anywhere: dated by the return, so it has a month
    vin = S._vin(car.vin)
    had = {r["id"] for r in S.rows(j, vin)}
    S.put(j, vin, vals, "Jimmy", p.name, car.id)
    sid = cur["id"] if cur is not None else next(r["id"] for r in S.rows(j, vin) if r["id"] not in had)
    typed = {"outcome": S.WITHDREW, "returned_on": f["back"].isoformat(), "note": f["note"]}  # a person said so
    if f["reason"]:
        typed["reason_type"] = f["reason"]
    if f["charges"] is not None:
        typed["charges"] = f"{f['charges']:.2f}"
    said = S.update(j, sid, p.name, typed)
    if said.startswith("Not saved"):
        raise ValueError(said)
    return "Its Sales ARB claim is updated." if cur is not None else "It's on Sales ARB."


def _place(j: "Jimmy", car: Car, p: "Person", f: dict) -> str:
    from . import fixloc
    loc, ltype = f["place"]
    fixloc.set_location(j, car, loc, ltype, p.name, "when it came back")
    return f"It's at {loc}."


def _step(j: "Jimmy", snap: "Snapshot", car: Car, p: "Person", f: dict) -> str:
    from . import boardmove
    _, s = boardmove._add(j, snap, p, car, f["step"])
    work = f"Came back {fmt_date(f['back'])}" + (f" ({f['reason']})" if f["reason"] else "") + (f": {f['work']}" if f["work"] else "")
    j._write_step(car, s, {"notes": f"{work} ({p.name})"}, p.name, "came back")
    return f"{boardmove.name(f['step'])} added to its steps."


def _run(j: "Jimmy", car: Car, p: "Person", f: dict) -> str:
    from . import runmove
    snap = j.k.snapshot()  # with the new step, so it's planned back from the date too
    lines = runmove.redate(j, snap, snap.car(car.id) or car, f["run"], p.name, "came back after a sale", tell=False)
    return " ".join([f"Next run {salecal.label(f['run'])}." if f["run"] else "It still needs a Target Run Date.", *lines])


# ---- the form, in the Status box ----------------------------------------------------------------------
def form_html(j: "Jimmy", car: Car, base: str, me: str) -> str:
    from . import boardmove, fixloc, roles, runmove, salearb
    r = claim(j, car) or {}
    esc = lambda x: escape(str(x), quote=True)  # noqa: E731
    places = "".join(f"<option value='lot:{esc(x)}'>{escape(fixloc.lot_label(x))}</option>" for x in roles.locations(j))
    runs = "".join(f"<option value='{d.isoformat()}'>{escape(salecal.label(d))}</option>" for d in runmove.sales(j))
    kinds = "".join(f"<option value='{esc(t)}'>{escape(boardmove.name(t))}</option>" for t in boardmove.add_types(j, j.k.snapshot()))
    why = "".join(f"<option{' selected' if x == r.get('reason_type') else ''}>{x}</option>" for x in salearb.REASONS)
    known = r.get("reason_type") or ""
    work = " ".join((r.get("reason") or "").split())[:300]
    back = r.get("returned_on") if r.get("outcome") == salearb.WITHDREW else ""
    hid = f"<input type=hidden name=me value='{esc(me)}'>"
    return (
        f"<div class=backf id=cameback><form method=post action='{base}/act'>{hid}<input type=hidden name=action value=came_back>"
        "<h3>The car came back to us</h3>"
        "<label>Where is it now?</label><select name=where required><option value=''>Pick a place</option>"
        f"{places}<option value=auction>{escape(j.cfg.auction_location)}</option><option value=other>Somewhere else (type it below)</option></select>"
        "<input name=other list=cbplaces maxlength=120 aria-label='Somewhere else' placeholder='Somewhere else: another auction, a vendor'>"
        f"<datalist id=cbplaces>{fixloc.places_list(j)}</datalist>"
        f"<label>Next Target Run Date</label><select name=run required><option value=''>Pick a sale</option>{runs}"
        f"<option value={LATER}>Don't know yet</option></select>"
        f"<label>What does it need?</label><select name=step><option value=''>Nothing yet, check it first</option>{kinds}</select>"
        f"<input name=work maxlength={MAX_NOTE} aria-label='What to fix' placeholder='{esc(('Buyer said: ' + work) if work else 'What to fix')}'>"
        f"<label>Date it came back</label><input type=date name=back required max='{j.today().isoformat()}' value='{esc(back or j.today().isoformat())}'>"
        f"<label>Why it came back</label><select name=reason_type><option value=''>{'Not sure' if not known else 'Leave as it is'}</option>{why}</select>"
        "<label>Undone sale charges (optional)</label><input name=charges inputmode=decimal autocomplete=off placeholder='$ fees and transport for the undone sale'>"
        "<label>Note (optional)</label><input name=note maxlength=500>"
        "<button class=go>Put it back in stock</button>"
        "<p class=hint>This same record goes back to In stock here and in Kintone, and its old sold date and price are cleared. "
        "Don't make an A or B record. It needs a new check-in and final check. Nobody is texted.</p></form>"
        f"<form method=post action='{base}/act'>{hid}<input type=hidden name=action value=car_status>"
        f"<p class=hint>Marked sold by mistake? <button class=lnk name=status value='{IN_STOCK}'>Just put it back in stock</button></p></form></div>")


def line(j: "Jimmy", car: Car) -> str:
    """'Came back 12/24 from the 12/11 sale' in the Status box while the car is in stock again."""
    r = last(j, car.id) if car.status == IN_STOCK else None
    if r is None:
        return ""
    sold = f" from the {salecal.label(date.fromisoformat(r['sold_on']))} sale" if r["sold_on"] else ""
    return f"<p class=hint><b>Came back {fmt_date(date.fromisoformat(r['back']))}{escape(sold)}.</b> Put back in stock by {escape(r['by'])}.</p>"


def link(snap: "Snapshot", vin: str, stock: str, href: Callable[[Car], str]) -> str:
    """For a claim where the car is ours again: the way to the form, or that it's back."""
    vin = (vin or "").strip().upper()
    if not vin:
        return ""
    car = next((c for c in snap.cars if c.vin and c.vin.strip().upper() == vin and c.status in (IN_STOCK, PENDING)), None)
    if car is not None:
        return f"<p class=cb style='margin:6px 0'><a href='{escape(href(car), quote=True)}'>Stock {escape(car.stock)}</a> is {carstatus.LABELS[car.status].lower()}.</p>"
    to = href(Car(id="", stock=stock or "", vin=vin))
    return (f"<p class=cb style='margin:6px 0'><b>Not in stock.</b> <a href='{escape(to, quote=True)}#cameback'>"
            "Did the car come back? Put it in stock &rsaquo;</a></p>")
