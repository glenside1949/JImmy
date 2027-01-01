"""Cars to update: what each car in stock is still missing in Jimmy, on one page (Marc, Dec 31: "By next Tuesday, I need
all of these vehicles in the correct locations with run dates so that the system is fully updated").

Cars > Cars to update (/dashboard/tofinish), and /t/<code>/tofinish from any team member's own Jimmy list. The big number is
how many cars in stock still need something. Each car shows only what it's missing, with the way to fix it right there:

* Location    nobody in Jimmy has said where it is (fixloc.doubtful), or no recon work is open on it and nobody has said
              where it is for STALE days. With no open step, no driver or vendor would tell Jimmy it moved, so an old
              "Manheim lot" can be wrong. "Yes, it's there" records who checked and when, without changing the date it
              got there. Work open on it = its steps and drivers keep the location, so it isn't asked again.
* Run date    the same rule as "Enter Target Run Dates" (todo.needs_run_date). A car flagged for arbitration may go back to the
              seller, so it isn't asked for one.
* Check-in    waiting for a check-in (inspections.needs_checkin).
* Final check waiting for a final check (inspections.needs_final). A car with no recon steps says so: if it isn't ready,
              a Fail on the final check adds the work.

Nothing is filled in by guessing and nobody is texted. Anyone on the team may say where a car is (fixloc.can_move). Managers
and owners set run dates, and so do the people with Check In / Final Check or Parts, but only on a car that needs one: a car
with a good date is still a manager's to move. Vendors never see this page.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from html import escape
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import quote, urlencode

from fastapi import Request

from . import fixloc, salecal
from .models import IN_STOCK, LOC_AUCTION
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Person, Snapshot

LOC, RUN, CHECKIN, FINAL = "loc", "run", "checkin", "final"
KINDS = [(LOC, "Location to check"), (RUN, "Run date"), (CHECKIN, "Check-in"), (FINAL, "Final check")]
STALE = 7  # days a location counts as checked when no work is open on the car
DATE_ROLES = ("Check In / Final Check", "Parts")
TITLE = "Cars to update"
SUB = "Glenside Auto Sales · what each car is still missing"


# ---- what's missing ---------------------------------------------------------------------------------------
def _checked(j: "Jimmy", car: "Car", checks: dict[str, str]) -> date | None:
    """The last day someone said the car is where Jimmy has it: it was moved there, or "Yes, it's there" since."""
    days = [local(j.cfg, car.location_since).date()] if car.location_since else []
    raw = checks.get(fixloc.CHECK + car.id)
    if raw:
        r = json.loads(raw)
        if r["loc"] == car.current_location:
            days.append(local(j.cfg, datetime.fromisoformat(r["ts"])).date())
    return max(days, default=None)


def _loc_why(j: "Jimmy", car: "Car", checks: dict[str, str]) -> str:
    """Why someone should look where this car is, or ''."""
    if fixloc.doubtful(car):
        return "nobody has confirmed it in Jimmy"
    if car.open_steps() or car.location_type == LOC_AUCTION:
        return ""
    d = _checked(j, car, checks)
    if d and (j.today() - d).days < STALE:
        return ""
    return f"last confirmed {fmt_date(d)}" if d else "nobody has confirmed it in Jimmy"


def missing(j: "Jimmy", snap: "Snapshot") -> tuple[int, list[tuple["Car", dict[str, str]]]]:
    """(cars in stock, [(car, {what's missing: a few words}) ...] in order of where they are)."""
    from . import arbitration, inspections, todo
    last = inspections.latest(j)
    checks = j.db.get_prefix(fixloc.CHECK)
    arb = {str(r["car_id"]) for r in arbitration.rows(j) if arbitration.is_open(r)}
    cars = [c for c in snap.cars if c.status == IN_STOCK]
    out = []
    for c in cars:
        need: dict[str, str] = {}
        why = _loc_why(j, c, checks)
        if why:
            need[LOC] = why
        if c.id not in arb and todo.needs_run_date(j, c):
            need[RUN] = f"was {fmt_date(c.target_sale)}" if c.target_sale else "none yet"
        seen = last.get(c.id, {})
        if inspections.needs_checkin(j, c, seen):
            need[CHECKIN] = "not checked in"
        elif inspections.needs_final(j, c, seen):
            need[FINAL] = "recon is done" if c.steps else "no recon steps. Not ready? A Fail on the final check adds the work"
        if need:
            out.append((c, need))
    return len(cars), sorted(out, key=lambda x: ((x[0].current_location or "Unknown").lower(), x[0].stock or ""))


# ---- doing it ---------------------------------------------------------------------------------------------
def can_date(j: "Jimmy", p: "Person | None", car: "Car | None" = None) -> bool:
    """Managers and owners: any car. Check In / Final Check and Parts people: only a car that needs a date."""
    from . import roles, search, todo
    if search.can_edit(j, p):
        return True
    return fixloc.can_move(p) and any(roles.has(j, p, r) for r in DATE_ROLES) and (car is None or todo.needs_run_date(j, car))


def _set_dates(j: "Jimmy", snap: "Snapshot", p: "Person", ids: list[str], day: str) -> str:
    from . import runmove, textrun
    if not can_date(j, p):
        return "Ask a manager to set run dates."
    if j.cfg.read_only:
        return "Jimmy is in read-only mode, so it can't change run dates."
    try:
        new = date.fromisoformat(day)
    except ValueError:
        return "Pick the sale first."
    if new not in runmove.sales(j):
        return "Pick one of the sales on the list."
    picked = [c for c in (snap.car(i) for i in dict.fromkeys(ids)) if c is not None]
    if not picked:
        return "Tick at least one car first."
    cars = [c for c in picked if can_date(j, p, c)]
    left = [c.stock for c in picked if c not in cars]
    msg = textrun.put_on(j, snap, cars, new, p.name, "on Cars to update")[1] if cars else ""
    if left:
        msg += f" {', '.join(left)} already had a run date, so ask a manager to change it."
    return msg.strip()


def act(j: "Jimmy", snap: "Snapshot", p: "Person", form: dict[str, str], ticked: list[str]) -> str:
    """One car's button ("one" = <car id>|<what>), or the bar at the bottom for the ticked cars ("where")."""
    how = "on Cars to update"
    if not fixloc.can_move(p):
        return "Only the Glenside team can update cars."
    one = form.get("one", "")
    if "|" in one:
        cid, what = one.split("|", 1)
        if what == "date":
            return _set_dates(j, snap, p, [cid], form.get(f"date_{cid}", ""))
        if what == "here":
            return fixloc.still_there(j, snap, p, [cid], how)
        return fixloc.move(j, snap, p, [cid], what, form.get(f"other_{cid}", ""), how)
    what = form.get("where", "")
    if what == "date":
        return _set_dates(j, snap, p, ticked, form.get("date_all", ""))
    if what == "here":
        return fixloc.still_there(j, snap, p, ticked, how)
    return fixloc.move(j, snap, p, ticked, what, form.get("other", ""), how)


# ---- the page ---------------------------------------------------------------------------------------------
CSS = """.tf .hero{display:flex;gap:18px;align-items:center;flex-wrap:wrap}.tf .hero .n{font-size:52px;font-weight:700;line-height:1}
.tf .hero .t{flex:1 1 240px;font-size:15px}.tf .hero .t b{font-size:18px}
.tf .row{border-top:1px solid #eceef1;padding:8px 0 4px;font-size:14px}.tf .row>b{margin-right:4px}.tf .row .why{color:#a15c00}
.tf select{font-size:16px;padding:8px;border:1px solid #ccc;border-radius:8px;max-width:100%}
.tf .row .mvbtns,.tf .row form{margin-top:4px}.tf a.go{display:inline-block;padding:9px 12px;border-radius:8px;background:#14365d;color:#fff;text-decoration:none}"""
# the dashboard on a phone has its tabs at the bottom of the screen: the ticked-cars bar sits above them
DASH_CSS = "<style>@media (max-width:760px){.tf .fl-bulk{bottom:calc(58px + env(safe-area-inset-bottom))}}</style>"


def _e(x: Any) -> str:
    return escape(str(x), quote=True)


def body(j: "Jimmy", snap: "Snapshot", p: "Person", action: str, show: str, msg: str,
         car_link: Callable[["Car", str], str]) -> str:
    """action = this page (the form posts here too); car_link(car, place on its page)."""
    from . import inspections, runmove, shell
    total, rows = missing(j, snap)
    names = dict(KINDS)
    show = show if show in names else ""
    n = len(rows)
    h = [f"<style>{fixloc.CSS}{CSS}</style><div class=tf>"]
    if msg:
        h.append(f"<p class=fl-flash>{escape(msg)}</p>")
    h.append(f"<div class='card hero'><div class=n>{n}</div><div class=t><b>of {total} cars in stock still need something</b><br>"
             "Each car shows only what it's missing. Fix it here and it drops off. Every change is saved with your name, and "
             "nobody is texted.</div></div>")
    if not rows:
        return "".join(h) + shell.empty("check", "Every car is up to date", "Each car in stock has a confirmed location and a run date, "
                                        "and no check is waiting.", good=True) + "</div>"
    count = {k: sum(k in need for _c, need in rows) for k in names}
    tabs = [("", "Everything", n)] + [(k, t, count[k]) for k, t in KINDS]
    h.append("<div class=fl-top><input type=search id=flq placeholder='Find: stock, last 6 of VIN, make, color, place' autocomplete=off>"
             "<div class=fl-tabs>" + "".join(
                 f"<a href='{_e(action + (f'?show={k}' if k else ''))}' class='{'on' if k == show else ''}'>{escape(t)} ({x})</a>"
                 for k, t, x in tabs)
             + "</div><div style='font-size:12px;color:#666;margin-top:4px'>Showing <span id=flcount></span>, in order of where they "
             "are</div></div>")
    sales = "".join(f"<option value='{d.isoformat()}'>{escape(salecal.label(d))}</option>" for d in runmove.sales(j))
    sales = f"<option value=''>Pick the sale</option>{sales}"
    lots = [(f"lot:{x}", fixloc.lot_label(x)) for x in fixloc.own_lots(j)] + [("auction", j.cfg.auction_location)]
    dates = can_date(j, p)
    does = {k: inspections.can_inspect(j, p, k) for k in (CHECKIN, FINAL)}
    h.append(f"<form method=post action='{_e(action)}'><input type=hidden name=show value='{show}'><datalist id=flplaces>"
             + "".join(f"<option>{escape(x)}</option>" for x in fixloc._places(j)) + "</datalist>")
    for c, need in rows:
        if show and show not in need:
            continue
        cid = _e(c.id)
        ymm = " ".join(x for x in (c.year, c.make, c.model) if x)
        now = c.current_location or "Unknown"
        key = " ".join(x for x in (c.stock, c.vin, ymm, c.color, now) if x).lower()
        bought = f" · {max((j.today() - c.purchase_date).days, 0)} days in stock" if c.purchase_date else ""
        h.append(f"<div class='fl-car tfc' id='r{cid}' data-k='{_e(key)}'><div class=h>"
                 f"<input type=checkbox name=cars value='{cid}' aria-label='Tick stock {_e(c.stock)}'>"
                 f"<div><a href='{_e(car_link(c, ''))}' style='color:inherit'><b>{escape(c.stock or '?')}</b> {escape(ymm)}"
                 f"{' · ' + escape(c.color) if c.color else ''}</a><div class=now>VIN …{escape((c.vin or '')[-6:])} · Now: "
                 f"<b>{escape(now)}</b> · Needs: {escape(', '.join(names[k].lower() for k in need))}{bought}</div></div></div>")
        # where it is: asked when it needs checking, always one tap away when it doesn't
        other = "".join(f"<button name=one value='{cid}|{_e(v)}'>{escape(t)}</button>" for v, t in lots) + (
            f"<br><input name='other_{cid}' list=flplaces placeholder='Vendor or place'><button name=one value='{cid}|other'>Save</button>")
        if LOC in need:
            known = now != "Unknown"
            h.append(f"<div class=row><b>Location:</b> <span class=why>{escape(need[LOC])}</span><div class=mvbtns>"
                     + (f"<button class=go name=one value='{cid}|here'>Yes, it's at {escape(now)}</button>" if known else "")
                     + f"</div><details{'' if known else ' open'}><summary>{'No, it is somewhere else' if known else 'Where is it?'}</summary>"
                     f"{other}</details></div>")
        else:
            h.append(f"<div class=row><details><summary>Not at {escape(now)}?</summary>{other}</details></div>")
        if RUN in need:
            h.append(f"<div class=row><b>Run date:</b> <span class=why>{escape(need[RUN])}</span> "
                     + (f"<select name='date_{cid}' aria-label='Run date for {_e(c.stock)}'>{sales}</select> "
                        f"<button class=go name=one value='{cid}|date'>Set</button>" if dates else "a manager sets it") + "</div>")
        for k, place in ((CHECKIN, "inspect"), (FINAL, "inspect")):
            if k in need:
                h.append(f"<div class=row><b>{names[k]}:</b> <span class=why>{escape(need[k])}</span> "
                         + (f"<br><a class=go style='margin-top:6px' href='{_e(car_link(c, place))}'>Start {names[k].lower()}</a>"
                            if does[k] else "") + "</div>")
        h.append("</div>")
    h.append("<div class='fl-bulk noprint' id=flbulk style='display:none'><b>The <span id=flsel>0</span> ticked cars:</b><div class=mvbtns>"
             "<button class=go name=where value=here>Are where Jimmy says</button>"
             "<details><summary>Move them</summary>"
             + "".join(f"<button name=where value='{_e(v)}'>{escape(t)}</button>" for v, t in lots)
             + "<input name=other list=flplaces placeholder='Somewhere else' style='font-size:15px;padding:7px'>"
             "<button name=where value=other>Save</button></details>"
             + (f"<select name=date_all aria-label='Run date for the ticked cars'>{sales}</select> "
                "<button class=go name=where value=date>Set run date</button>" if dates else "") + "</div></div>")
    h.append(f"</form>{fixloc.JS}{fixloc.ENTER_JS}</div>")
    return "".join(h)


def link_line(j: "Jimmy", snap: "Snapshot", p: "Person", base: str) -> str:
    """On every team member's own list, next to Fix car locations."""
    if not fixloc.can_move(p):
        return ""
    n = len(missing(j, snap)[1])
    return (f"<p style='text-align:center'><a href='{base}/tofinish'><b>Cars to update: {n}</b></a> "
            "(location, run date, check-in or final check missing)</p>") if n else ""


# ---- routes -----------------------------------------------------------------------------------------------
def _back(form: dict[str, str]) -> dict[str, str]:
    return {"show": form["show"]} if form.get("show") in dict(KINDS) else {}


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Cars > Cars to update."""
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, Response

    from . import carpage
    from .dashboard import adapt, page
    from .notthere import _posted
    here = "/dashboard/tofinish"

    @app.get(here, response_class=HTMLResponse)
    def tofinish_get(req: Request, show: str = "", msg: str = "") -> str:
        snap, u = need(req)
        b = body(j, snap, u.person, here, show, msg,
                 lambda c, at: "/dashboard" + carpage.path(j.cfg, c) + (f"#{at}" if at else ""))
        return adapt(j, page(TITLE, SUB, b + DASH_CSS), u, "/tofinish")

    @app.post(here)
    async def tofinish_post(req: Request) -> Response:
        snap, u = await run_in_threadpool(need, req)
        form, ticked = await _posted(req)
        edited(u, "cars to update", {"cars": ",".join(ticked), **{k: v for k, v in form.items() if v}}, req)
        msg = await run_in_threadpool(act, j, snap, u.person, form, ticked)
        back = _back(form)
        return go(here + (f"?{urlencode(back)}" if back else ""), msg)


def register_staff(app: Any, get_j: Any, me: Any) -> None:
    """/t/<code>/tofinish from the person's own Jimmy list (whole team, no sign-in)."""
    from fastapi import HTTPException
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from . import carpage
    from . import training
    from .dashboard import page
    from .notthere import _posted

    def who(c: str) -> tuple["Snapshot", Any]:
        snap, p = me(c)
        if not fixloc.can_move(p):
            raise HTTPException(404)
        return snap, p

    @app.get("/t/{c}/tofinish", response_class=HTMLResponse)
    def staff_tofinish(c: str, show: str = "", msg: str = "") -> str:
        snap, p = who(c)
        j = get_j()
        j.db.log("page_opened", person=p.name, page="cars to update")
        return page(TITLE, SUB, training.slim_link("tofinish", "this list") + body(j, snap, p, f"/t/{c}/tofinish", show, msg,
                                     lambda car, at: carpage.path(j.cfg, car) + f"?me={c}" + (f"#{at}" if at else "")))

    @app.post("/t/{c}/tofinish")
    async def staff_tofinish_post(c: str, req: Request) -> Response:
        snap, p = await run_in_threadpool(who, c)
        form, ticked = await _posted(req)
        j = get_j()
        j.db.log("page_action", person=p.name, page="cars to update", action=form.get("one") or form.get("where", ""),
                 fields={"cars": ticked, **{k: v for k, v in form.items() if v}})
        msg = await run_in_threadpool(act, j, snap, p, form, ticked)
        return RedirectResponse(f"/t/{c}/tofinish?{urlencode({**_back(form), 'msg': msg[:400]}, quote_via=quote)}", status_code=303)
