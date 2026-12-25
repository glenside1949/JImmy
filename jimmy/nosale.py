"""Move the cars that didn't sell to the next sale, all at once (Marc, Dec 22: his team asked if they must "go through each
one and enter a new target run date"; "Add that for tonight").

From noon on sale day until every car is dealt with, the run list tells owners and managers how many of the last sale's
cars still say In stock. The page lists them first; nothing moves until someone looks it over and taps Move:
  * Only IN STOCK cars whose Target Run Date is that sale. Pending and sold cars are never on it, and each car is
    checked again in Kintone as it's moved.
  * A car Manheim's Sales file says sold (Kintone not updated yet) and a car pulled from the run start unticked, and so does every car left on the list after a first move.
  * One date and one reason ("No-sale 12/22") for the group. Each car changes the same way as with Change date
    (runmove.redate): unfinished steps planned back from the new date, old Run # cleared.
  * A no-sale isn't a pull: it's not on the pulled list and isn't flagged "May need pulling".
  * No texts. Cars Kintone refuses stay on the list, named. Undo puts the group back, except cars changed since.
Pressing twice does nothing twice: a car that already left that sale is skipped.

The Auction results email (auctionresults.py) counts a car moved to a later sale as a no-sale, so nothing is marked twice.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any, Callable

from fastapi import Request
from sqlalchemy import select

from . import carpage, notthere, runmove, runnum, runorder, salecal
from .models import IN_STOCK, PENDING
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Snapshot

KEY = "nosale:last:"  # + sale: the last group moved, for the result and Undo
FROM_HOUR = 12  # sale day: from noon
TITLE = "Cars that didn't sell"
SUB = "Glenside Auto Sales · move them to the next sale"


def last_sale(j: "Jimmy") -> date:
    """Today's sale from noon on sale day, else the one before."""
    d = j.today()
    if local(j.cfg, j.now()).hour < FROM_HOUR:
        d -= timedelta(days=1)
    while not salecal.is_sale_day(d, j):
        d -= timedelta(days=1)
    return d


def cars_for(j: "Jimmy", snap: "Snapshot", sale: date) -> list["Car"]:
    """Still In stock and still set for that sale, by run number."""
    left = [c for c in snap.cars if c.status == IN_STOCK and salecal.effective(c.target_sale, j) == sale]
    return runnum.in_order(j, snap, sorted(left, key=lambda c: c.stock))[0]


def _manheim(j: "Jimmy", sale: date) -> dict[str, float]:
    """VIN -> price in Manheim's Sales file for that day."""
    from .salesreport import manheim_report as m
    with j.db.engine.connect() as c:
        return {r.vin: r.sale_price for r in c.execute(
            select(m.c.vin, m.c.sale_price).where(m.c.sale_ts.startswith(sale.isoformat()))) if r.sale_price}


def doubts(j: "Jimmy", cars: list["Car"], sale: date) -> dict[str, str]:
    """car id -> why it starts unticked."""
    from . import pulled
    from .statements import _vin
    sold, pulls = _manheim(j, sale), pulled.by_car(j, sale)
    out = {c.id: f"Pulled from that run: {pulls[c.id]['reason']}" for c in cars if c.id in pulls}
    out.update({c.id: f"Manheim's file says it sold for ${sold[_vin(c.vin)]:,.0f}. Mark it Sold on its car page."
                for c in cars if _vin(c.vin) in sold})
    return out


def _last(j: "Jimmy", sale: date) -> dict[str, Any]:
    return json.loads(j.db.get(KEY + sale.isoformat()) or "{}")


def _fresh(j: "Jimmy", snap: "Snapshot") -> "Snapshot":
    raw = getattr(j, "kintone_raw", None)
    if hasattr(raw, "recent"):
        raw.recent.clear()
        return j.k.snapshot()
    return snap


# ---- moving them ------------------------------------------------------------------------------------------
def move(j: "Jimmy", snap: "Snapshot", sale: date, to: date | None, ids: list[str], note: str, by: str) -> str:
    """Move the ticked cars. '' when it ran (the page shows the result), else why nothing moved."""
    from . import pulled
    note = " ".join(note.split())[:500] or f"No-sale {salecal.short(sale, j)}"
    if j.cfg.read_only:
        return "Jimmy is in read-only mode, so it can't change dates in Kintone."
    if sale > last_sale(j):
        return "That sale hasn't run yet."
    if to is None or to <= sale or to < j.today() or salecal.bad_target(to, j):
        return "Pick one of the next sales."
    if not ids:
        return "Tick the cars to move."
    with runorder._lock:
        snap = _fresh(j, snap)
        field = runnum.code(j, snap)
        why = f"didn't sell {salecal.label(sale)}: {note}"
        done: dict[str, dict] = {}
        refused, skipped, late = [], [], []
        for cid in dict.fromkeys(ids):
            car = snap.car(cid)
            if car is None or car.status != IN_STOCK or salecal.effective(car.target_sale, j) != sale:
                if car is not None:
                    skipped.append(car.stock)
                continue
            was = {"stock": car.stock, "target": car.target_sale.isoformat(), "num": runnum.number(car, field),
                   "note": j.db.get(runmove.KEY + cid) or "",
                   "steps": {s.id: [_iso(s.due), _iso(s.original_due), _iso(s.planned_due)] for s in car.open_steps()}}
            # before the date changes, so the hourly run never takes the car for one that left the run early
            j.db.put(runmove.KEY + cid, json.dumps({"from": sale.isoformat(), "to": to.isoformat(), "note": note, "by": by,
                                                    "nosale": True}))
            try:
                runmove.redate(j, snap, car, to, by, why, tell=False, clear=False)
            except Exception as e:  # noqa: BLE001  (this car stays where it was; the others go on)
                j.db.put(runmove.KEY + cid, was["note"] or "{}")
                j.db.log("run_move_failed", person=by, actor=by, car_id=cid, sale=sale.isoformat(), error=f"{e}"[:400])
                refused.append(f"{car.stock} ({f'{e}'[:120]})")
                continue
            was["now"] = {s.id: [_iso(s.due), _iso(s.original_due), _iso(s.planned_due)] for s in car.open_steps()}
            done[cid] = was
            if car.off_track == "Yes":
                late.append(car.stock)
            j.db.log("run_date_moved", car_id=cid, person=by, actor=by, old=sale.isoformat(), new=to.isoformat(), note=note,
                     nosale=True)
            back = pulled.get(j, to, cid)
            if back and not back.get("undone"):
                (pulled.keep if pulled.is_flag(back) else pulled.undo)(j, to, cid, by)
        numbered = {x: "" for x, w in done.items() if w["num"]}
        kept_numbers = False
        if numbered:
            try:
                j.k.set_run_numbers(field, numbered)
            except Exception as e:  # noqa: BLE001
                kept_numbers = True
                j.db.log("run_order_failed", person=by, actor=by, sale=sale.isoformat(), error=f"{e}"[:400])
        if not done and not refused:
            return "Nothing moved: those cars already left that sale, or aren't In stock any more."
        old = _last(j, sale)
        j.db.put(KEY + sale.isoformat(), json.dumps({
            "rev": old.get("rev", 0) + 1, "to": to.isoformat(), "by": by, "ts": j.now().isoformat(), "cars": done,
            "refused": refused, "skipped": skipped, "late": late, "kept_numbers": kept_numbers}))
        j.db.log("no_sales_moved", person=by, actor=by, sale=sale.isoformat(), to=to.isoformat(), note=note,
                 cars=[w["stock"] for w in done.values()], refused=refused, skipped=skipped)
    return ""


def undo(j: "Jimmy", snap: "Snapshot", sale: date, rev: str, by: str) -> str:
    """Put the last group back as it was. Cars changed since are left alone and named."""
    from .search import write_car
    if j.cfg.read_only:
        return "Jimmy is in read-only mode, so it can't change dates in Kintone."
    with runorder._lock:
        last = _last(j, sale)
        if not last.get("cars") or str(last["rev"]) != rev:
            return "Someone moved cars after you, so there's nothing to undo here."
        snap, to = _fresh(j, snap), date.fromisoformat(last["to"])
        field = runnum.code(j, snap)
        back: dict[str, str] = {}
        n, kept = 0, {}
        for cid, was in last["cars"].items():
            car = snap.car(cid)
            if car is None or car.status != IN_STOCK or car.target_sale != to:
                kept[cid] = was
                continue
            try:
                write_car(j, car, {"target_sale": date.fromisoformat(was["target"])}, by, "undo: didn't sell")
                for s in car.open_steps():
                    now = [_iso(s.due), _iso(s.original_due), _iso(s.planned_due)]
                    if s.id in was["steps"] and now == was["now"].get(s.id):
                        j._write_step(car, s, dict(zip(("due", "original_due", "planned_due"),
                                                       (_date(x) for x in was["steps"][s.id]))), by, "undo: didn't sell")
            except Exception as e:  # noqa: BLE001
                kept[cid] = was
                j.db.log("run_move_failed", person=by, actor=by, car_id=cid, sale=sale.isoformat(), error=f"{e}"[:400])
                continue
            j.db.put(runmove.KEY + cid, was["note"] or "{}")
            n += 1
            if was["num"] and not runnum.number(car, field):
                back[cid] = was["num"]
        msg = f"Undone: {n} car{'s' if n != 1 else ''} back on the {salecal.label(sale)} sale."
        if back:
            try:
                j.k.set_run_numbers(field, back)
            except Exception as e:  # noqa: BLE001
                j.db.log("run_order_failed", person=by, actor=by, sale=sale.isoformat(), error=f"{e}"[:400])
                msg += " Kintone didn't take their old run numbers back."
        if kept:
            msg += " Left alone, because they changed since or Kintone refused: " + ", ".join(w["stock"] for w in kept.values()) + "."
        j.db.put(KEY + sale.isoformat(), json.dumps({"rev": last["rev"] + 1}))
        j.db.log("no_sales_undone", person=by, actor=by, sale=sale.isoformat(), cars=n)
    return msg


def _iso(d: date | None) -> str:
    return d.isoformat() if d else ""


def _date(s: str) -> date | None:
    return date.fromisoformat(s) if s else None


def left_run(j: "Jimmy", car_id: str, sale: date) -> bool:
    """Moved off this sale because it didn't sell, so it isn't one that needs pulling (pulled.watch)."""
    r = json.loads(j.db.get(runmove.KEY + car_id) or "{}")
    return bool(r.get("nosale")) and r["from"] == sale.isoformat()


# ---- on the page ------------------------------------------------------------------------------------------
def banner(j: "Jimmy", snap: "Snapshot", base: str) -> str:
    """The line at the top of the run list, for owners and managers."""
    sale = last_sale(j)
    n = len(cars_for(j, snap, sale))
    if not n:
        return ""
    return (f"<p class=noprint style='background:#fff3d6;border-radius:10px;padding:10px 12px;font-size:15px'><b>{n} "
            f"car{'s' if n != 1 else ''} from the {escape(salecal.label(sale))} sale still say{'s' if n == 1 else ''} In stock.</b> "
            f"<a href='{escape(base, quote=True)}/auction/nosale'><b>Move the ones that didn't sell to the next sale</b></a></p>")


JS = """<script>(function(){var f=document.getElementById('nsf');if(!f)return;var b=f.querySelector('.go'),to=f.querySelector('[name=to]'),
c=[].slice.call(f.querySelectorAll('input[name=cars]'));
function n(){var k=c.filter(function(x){return x.checked}).length;b.textContent='Move '+k+' car'+(k==1?'':'s')+' to '+to.selectedOptions[0].dataset.day;b.disabled=!k}
f.addEventListener('change',n);[].forEach.call(f.querySelectorAll('[data-all]'),function(a){a.onclick=function(){c.forEach(function(x){x.checked=a.dataset.all=='1'});n()}});
f.addEventListener('submit',function(e){if(b.dataset.busy){e.preventDefault();return}b.dataset.busy=1;b.textContent='Moving, this can take a minute...'});
addEventListener('pageshow',function(){delete b.dataset.busy;n()});n()})();</script>"""


def _result(j: "Jimmy", sale: date, action: str, list_href: str) -> str:
    r = _last(j, sale)
    if not r.get("cars") and not r.get("refused"):
        return ""
    to = date.fromisoformat(r["to"])
    n = len(r["cars"])
    when = f"{local(j.cfg, datetime.fromisoformat(r['ts'])):%a %m/%d %I:%M %p}"
    h = (f"<div class=card><h3>{n} car{'s' if n != 1 else ''} moved to {escape(salecal.label(to))}</h3>"
         f"<p class=sub>By {escape(r['by'])}, {when}. <a href='{escape(list_href, quote=True)}?sale={to.isoformat()}'>See that run list</a></p>")
    if n:
        h += f"<p>{escape(', '.join(w['stock'] for w in r['cars'].values()))}</p>"
    for k, text in (("refused", "Kintone refused these, so they haven't moved"), ("skipped", "Not moved, because they changed since the list was opened"),
                    ("late", "Off track for the new sale: they still have work that may not be done in time")):
        if r[k]:
            h += f"<p class=no style='color:#a15c00'><b>{text}:</b> {escape(', '.join(r[k]))}</p>"
    if r["kept_numbers"]:
        h += "<p style='color:#a15c00'><b>Kintone kept their old run numbers.</b> Clear them there, or renumber the new run list.</p>"
    if n and to >= j.today():
        h += (f"<form method=post action='{escape(action, quote=True)}'><input type=hidden name=sale value='{sale.isoformat()}'>"
              f"<input type=hidden name=rev value='{r['rev']}'><button class=sec name=action value=undo>Undo</button></form>")
    return h + "</div>"


def body(j: "Jimmy", snap: "Snapshot", sale: date | None, action: str, list_href: str, car_link: Callable[["Car"], str],
         msg: str = "") -> str:
    from . import shell, training
    last = last_sale(j)
    sale = sale if sale and sale <= last and salecal.is_sale_day(sale, j) else last
    lbl = salecal.label(sale)
    cars = cars_for(j, snap, sale)
    pend = sorted(c.stock for c in snap.cars if c.status == PENDING and salecal.effective(c.target_sale, j) == sale)
    h = [training.slim_link("auction", "this") + f"<style>{notthere.CSS}</style><div class=nt>"]
    if msg:
        h.append(f"<p class=flash>{escape(msg)}</p>")
    h.append(_result(j, sale, action, list_href))
    if not cars:
        h.append(shell.empty("check", f"No cars left from the {lbl} sale", "None of its cars still say In stock.", good=True) + "</div>")
        return "".join(h)
    why = doubts(j, cars, sale)
    again = bool(_last(j, sale).get("cars"))  # someone went through the list and left these: start unticked
    opts = "".join(f"<option value='{d.isoformat()}' data-day='{escape(salecal.label(d), quote=True)}'>{escape(salecal.label(d))} "
                   f"(done by {fmt_date(j.cutoff_for(d))} 6 PM)</option>" for d in runmove.sales(j, sale))
    rows = "".join(
        f"<tr><td><label><input type=checkbox name=cars value='{escape(c.id, quote=True)}'{'' if again or c.id in why else ' checked'} "
        f"aria-label='Tick stock {escape(c.stock, quote=True)}'></label></td>"
        f"<td><a href='{escape(car_link(c), quote=True)}'><b>{escape(c.stock)}</b></a><br><small>"
        f"{escape(' '.join(x for x in (c.year, c.make, c.model, c.color) if x))}</small></td>"
        f"<td>{escape(c.current_location or 'Unknown')}</td><td>{escape(notthere._left(c)) or 'Nothing'}</td>"
        + (f"<td>{f'<b style=color:#a15c00>{escape(why[c.id])}</b>' if c.id in why else ''}</td>" if why else "") + "</tr>" for c in cars)
    h.append(
        f"<div class=card><h3>{len(cars)} car{'s' if len(cars) != 1 else ''} from the {escape(lbl)} sale still In stock</h3>"
        "<p class=sub><b>Check the list first.</b> Untick any car that sold, and mark it Sold or Pending on its car page. Untick any "
        "car that shouldn't run again yet. Nothing changes until you tap Move."
        + (f" Pending cars aren't listed and stay as they are: {escape(', '.join(pend))}." if pend else "") + "</p>"
        f"<form method=post id=nsf action='{escape(action, quote=True)}'><input type=hidden name=sale value='{sale.isoformat()}'>"
        "<p><button type=button class=sec data-all=1>Tick all</button> <button type=button class=sec data-all=0>Untick all</button></p>"
        f"<div class=tw><table><tr><th>Move</th><th>Car</th><th>Now at</th><th>Still to do</th>{'<th>Check</th>' if why else ''}</tr>{rows}</table></div>"
        f"<p><label>Move to <select name=to style='font-size:16px;padding:8px'>{opts}</select></label></p>"
        f"<p><label>Reason <input name=note maxlength=500 style='font-size:16px;padding:8px;max-width:100%' "
        f"value='No-sale {escape(salecal.short(sale, j))}'></label></p>"
        "<p class=sub>Each car goes on that run list with no run number yet, and its unfinished steps get new due dates. "
        "Nobody is texted.</p>"
        f"<button class=go name=action value=move>Move the ticked cars</button></form></div>{JS}</div>")
    return "".join(h)


def act(j: "Jimmy", snap: "Snapshot", form: dict[str, str], ticked: list[str], by: str) -> str:
    sale = notthere._day(form.get("sale", ""))
    if sale is None:
        return "Reload the page and try again."
    if form.get("action") == "undo":
        return undo(j, snap, sale, form.get("rev", ""), by)
    return move(j, snap, sale, notthere._day(form.get("to", "")), ticked, form.get("note", ""), by)


# ---- routes -----------------------------------------------------------------------------------------------
def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    from fastapi import HTTPException
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt, page
    here = "/dashboard/auction/nosale"

    def gate(req: Request) -> tuple:
        snap, u = need(req)
        if u.role not in ("Owner", "Manager"):
            raise HTTPException(403, "Only owners and managers can move cars to another sale.")
        return snap, u

    @app.get(here, response_class=HTMLResponse)
    def nosale_get(req: Request, sale: str = "", msg: str = "") -> str:
        snap, u = gate(req)
        b = body(j, snap, notthere._day(sale), here, "/dashboard/auction", lambda c: "/dashboard" + carpage.path(j.cfg, c), msg)
        return adapt(j, page(TITLE, SUB, b), u, "/auction")

    @app.post(here)
    async def nosale_post(req: Request) -> Response:
        snap, u = await run_in_threadpool(gate, req)
        form, ticked = await notthere._posted(req)
        edited(u, "no-sales to next sale", {"cars": ",".join(ticked), **form}, req)
        msg = await run_in_threadpool(act, j, snap, form, ticked, u.name)
        day = notthere._day(form.get("sale", ""))
        return go(here + (f"?sale={day.isoformat()}" if day else ""), msg)


def register_staff(app: Any, get_j: Any, me: Any) -> None:
    """/t/<code>/auction/nosale: an owner's or manager's own link."""
    from urllib.parse import quote

    from fastapi import HTTPException
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from .dashboard import cardify, page

    def gate(c: str) -> tuple:
        snap, p = me(c)
        if not runorder.can_edit(get_j(), p):
            raise HTTPException(404)
        return snap, p

    @app.get("/t/{c}/auction/nosale", response_class=HTMLResponse)
    def staff_nosale(c: str, sale: str = "", msg: str = "") -> str:
        snap, p = gate(c)
        j = get_j()
        b = body(j, snap, notthere._day(sale), f"/t/{c}/auction/nosale", f"/t/{c}/auction",
                 lambda car: carpage.path(j.cfg, car) + f"?me={c}", msg)
        return cardify(page(TITLE, SUB, notthere.STAFF_CSS + b))

    @app.post("/t/{c}/auction/nosale")
    async def staff_nosale_post(c: str, req: Request) -> Response:
        snap, p = await run_in_threadpool(gate, c)
        form, ticked = await notthere._posted(req)
        j = get_j()
        j.db.log("page_action", person=p.name, page="no-sales to next sale", action=form.get("action", ""),
                 fields={"cars": ticked, **form})
        msg = await run_in_threadpool(act, j, snap, form, ticked, p.name)
        day = notthere._day(form.get("sale", ""))
        return RedirectResponse(f"/t/{c}/auction/nosale?msg={quote(msg[:400])}" + (f"&sale={day.isoformat()}" if day else ""),
                                status_code=303)
