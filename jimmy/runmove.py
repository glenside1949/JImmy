"""Move a car to another auction date from the run list (Marc, Dec 22: "on the run list ... if they're going to change
the date. It should go to another auction date and have a note, and then reset all the steps to that due date").

"Change date" on a car's row: pick one of the next sales and say why. Then:
  * the Target Run Date changes in Kintone, so the car leaves this run list and shows on the new one;
  * every unfinished step is planned back from the new date right away (redate below). Finished steps stay;
  * its Run # is cleared, because that number belonged to the old sale;
  * a car taken off this week's run is also saved as pulled (pulled.py), with the note, so the recon board and
    Reports > Pulled from run have it and Jimmy doesn't flag it a second time as "May need pulling".
Nobody is texted per car. If Manheim still has to be told, the hourly run sends one text for all of them.

redate() is the one way Jimmy changes a Target Run Date: the car page and "Pull a car" use it too. (A date typed in
Kintone itself is picked up by the hourly run, which moves each step's "Needed by".)
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request

from . import runnum, salecal
from .models import IN_STOCK
from .util import fmt_date

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Snapshot

KEY = "runmove:"  # runmove:<car id>: the car's last move, for the note on its new run list
AHEAD = 6  # how many sales the picker offers


# ---- changing the date ------------------------------------------------------------------------------------
def redate(j: "Jimmy", snap: "Snapshot", car: "Car", new: date | None, by: str, why: str, tell: bool = True,
           clear: bool = True) -> list[str]:
    """Change the Target Run Date, plan the unfinished steps back from it, and clear the old sale's Run #.
    Returns lines for the person who did it. tell=False: no off-track text; they see it on the screen.
    clear=False: the caller clears the Run # (nosale.py does a whole group in one go)."""
    from .search import write_car
    old = salecal.effective(car.target_sale, j)
    write_car(j, car, {"target_sale": new}, by, why)
    out: list[str] = []
    try:
        n = _reset_steps(j, snap, car, new, by, why) if new else 0
        if car.status == IN_STOCK:
            j._friday_target(car, snap, tell=tell)
        if n:
            out.append(f"{n} unfinished step{'s' if n != 1 else ''} planned back from the new date.")
        if new and car.status == IN_STOCK and car.off_track == "Yes":
            out.append(f"Heads up, it's off track for that sale: {car.off_track_reason}.")
    except Exception as e:  # noqa: BLE001  (the date is saved; the hourly run plans the steps again)
        j.db.log("redate_steps_failed", car_id=car.id, actor=by, error=repr(e)[:500])
        out.append("Its steps couldn't be planned again just now; Jimmy retries within the hour.")
    if clear and old is not None and old != salecal.effective(new, j):
        try:
            field = runnum.code(j, snap)
            num = runnum.number(car, field)
            if num:
                j.k.set_run_numbers(field, {car.id: ""})
                car.details = {k: v for k, v in (car.details or {}).items() if k != field}
                j.db.log("run_number_cleared", car_id=car.id, actor=by, sale=old.isoformat(), was=num)
                out.append(f"Its old Run # ({num}) was cleared.")
        except Exception as e:  # noqa: BLE001
            j.db.log("run_order_failed", person=by, actor=by, car_id=car.id, error=f"{e}"[:400])
            out.append("Kintone didn't clear its old Run #, so clear that by hand.")
    return out


def _reset_steps(j: "Jimmy", snap: "Snapshot", car: "Car", new: date, by: str, why: str) -> int:
    """Each unfinished step's due date moves to the latest day that still makes the sale. Kept as they are: finished
    steps, the day ordered parts arrive, a step with no due date yet (it gets its "Needed by"), and a due date when the
    new plan is already in the past."""
    today, plan = j.today(), j.plan_steps(car, snap, new)
    for s in car.open_steps():
        d = plan[s.id]
        ch: dict[str, Any] = {"planned_due": d}
        if s.due and s.type.lower() != "parts" and d >= today and d != s.due:
            ch["due"] = d
            if s.due < today:  # already late when the date moved: the scorecard still says so
                ch["original_due"] = s.original_due or s.due
            elif d > (s.original_due or s.due):  # we gave them longer, so on time means the new day
                ch["original_due"] = d
        j._write_step(car, s, ch, by, why)
    return len(plan)


def sales(j: "Jimmy", but: date | None = None) -> list[date]:
    """The next sales a car can move to."""
    from . import auction
    out, d = [], auction.sale_for(j)
    while len(out) < AHEAD:
        if d != but:
            out.append(d)
        d = salecal.sale_for(d + timedelta(days=1), j.cfg.sale_cutoff_weekday, j)
    return out


def move(j: "Jimmy", snap: "Snapshot", form: dict[str, str], by: str) -> dict[str, Any]:
    """"Change date" on the run list."""
    from . import pulled, runorder

    def no(msg: str) -> dict[str, Any]:
        return {"ok": False, "msg": msg}
    sale, new = runorder._day(form.get("sale", "")), runorder._day(form.get("to", ""))
    note = " ".join((form.get("note") or "").split())[:500]
    if sale is None:
        return no("Reload the page and try again.")
    if new is None:
        return no("Pick the new auction date.")
    if not note:
        return no("Say why it's moving.")
    if new < j.today() or salecal.bad_target(new, j):
        return no(salecal.bad_target(new, j) or "That sale is over. Pick a later one.")
    if new == sale:
        return no("It's already on that run.")
    if j.cfg.read_only:
        return no("Jimmy is in read-only mode, so it can't change dates in Kintone.")
    with runorder._lock:
        raw = getattr(j, "kintone_raw", None)
        if hasattr(raw, "recent"):  # someone may have just moved it in Kintone: read it now
            raw.recent.clear()
            snap = j.k.snapshot()
        car = snap.car(form.get("car", ""))
        if car is None or salecal.effective(car.target_sale, j) != sale:
            at = salecal.effective(car.target_sale, j) if car is not None else None
            return no("That car isn't on this run any more" + (f": it's set for {salecal.label(at)}." if at else "."))
        why = f"moved from the {salecal.label(sale)} run: {note}"
        try:
            lines = redate(j, snap, car, new, by, why, tell=False)
        except Exception as e:  # noqa: BLE001
            j.db.log("run_move_failed", person=by, actor=by, car_id=car.id, sale=sale.isoformat(), error=f"{e}"[:400])
            return no(f"Kintone didn't save it: {e}"[:300])
        j.db.put(f"{KEY}{car.id}", json.dumps({"from": sale.isoformat(), "to": new.isoformat(), "note": note, "by": by}))
        j.db.log("run_date_moved", car_id=car.id, person=by, actor=by, old=sale.isoformat(), new=new.isoformat(), note=note)
        if sale == pulled.current_sale(j) and j.today() >= pulled._week_start(j, sale):
            pulled.pull(j, snap, car, sale, form.get("reason") or pulled.AUTO_MOVED, note, by, "moved on the run list",
                               manheim=pulled.TOLD_YES if form.get("told") == "1" else "", new_run=new)
        _back_on(j, new, car.id, by)
    return {"ok": True, "to": new.isoformat(), "label": salecal.label(new), "lines": lines,
            "msg": " ".join([f"Stock {car.stock} moved to the {salecal.label(new)} run.", *lines])}


def _back_on(j: "Jimmy", new: date, car_id: str, by: str) -> None:
    """It was pulled from (or flagged on) the run it now goes back to."""
    from . import pulled
    back = pulled.get(j, new, car_id)
    if back and not back.get("undone"):
        (pulled.keep if pulled.is_flag(back) else pulled.undo)(j, new, car_id, by)


def put_on(j: "Jimmy", snap: "Snapshot", car: "Car", new: date, by: str, note: str) -> dict[str, Any]:
    """Put one car on a sale's run, from a text or the Inbox (textrun.py): move() when it's on another run, else its
    first Target Run Date. The caller checked the date and who's asking."""
    from . import runorder
    old = salecal.effective(car.target_sale, j)
    if old is not None:
        return move(j, snap, {"sale": old.isoformat(), "to": new.isoformat(), "car": car.id, "note": note}, by)
    with runorder._lock:
        raw = getattr(j, "kintone_raw", None)
        if hasattr(raw, "recent"):
            raw.recent.clear()
            snap = j.k.snapshot()
        now = snap.car(car.id)
        if now is None or now.target_sale is not None:
            return {"ok": False, "msg": "Someone just changed that car. Check its page."}
        try:
            lines = redate(j, snap, now, new, by, note, tell=False)
        except Exception as e:  # noqa: BLE001
            j.db.log("run_move_failed", person=by, actor=by, car_id=car.id, error=f"{e}"[:400])
            return {"ok": False, "msg": f"Kintone didn't save it: {e}"[:300]}
        _back_on(j, new, car.id, by)
    return {"ok": True, "msg": "", "lines": lines}


# ---- on the run list --------------------------------------------------------------------------------------
def notes(j: "Jimmy", sale: date) -> dict[str, str]:
    """car id -> 'Moved here from 12/22: ...' for the cars last moved onto this sale."""
    out = {}
    for k, v in j.db.get_prefix(KEY).items():
        r = json.loads(v)
        if r.get("to") == sale.isoformat():
            out[k.removeprefix(KEY)] = f"Moved here from {salecal.short(date.fromisoformat(r['from']), j)}: {r['note']} ({r['by']})"
    return out


CSS = """<style>.rmb{display:block;margin:5px 0 0;padding:3px 9px;font-size:12px;font-weight:600;border-radius:12px;border:1px solid #b8c2cf;
background:#fff;color:#333;cursor:pointer;white-space:nowrap}.rmnote{display:block;color:#a15c00;margin-top:3px}
.rmd{border:0;border-radius:14px;padding:18px;width:min(440px,92vw);box-sizing:border-box;box-shadow:0 12px 40px rgba(0,0,0,.35);color:#111;background:#fff}
.rmd::backdrop{background:rgba(0,0,0,.45)}.rmd h3{margin:0 0 4px;font-size:18px}.rmd p{margin:0 0 10px;font-size:14px;color:#444}
.rmd label{display:block;font-size:14px;font-weight:600;margin:10px 0 4px}.rmd label.ck{font-weight:400}
.rmd select,.rmd textarea{width:100%;box-sizing:border-box;font:inherit;font-size:16px;padding:9px;border:1px solid #b8c2cf;border-radius:8px;background:#fff;color:#111}
.rmd .err{color:#b3261e;font-weight:600;min-height:1.2em;margin:8px 0}.rmd button{font-size:16px;font-weight:600;padding:10px 16px;border-radius:10px;border:1px solid #b8c2cf;background:#fff;color:#333}
.rmd button.go{background:#c62828;border-color:#c62828;color:#fff;margin-right:8px}.rmd button:disabled{opacity:.6}
@media (max-width:760px){.rmb{margin:0 0 0 auto;padding:7px 12px;font-size:14px}}@media print{.rmb,.rmd{display:none !important}}</style>"""

JS = """<script>(function(){var d=document.querySelector('.rmd');if(!d)return;var f=d.querySelector('form'),err=d.querySelector('.err'),
go=d.querySelector('.go'),msg=document.querySelector('.romsg'),car='',K='jimmy-runmove';
try{var m=JSON.parse(sessionStorage.getItem(K)||'null');sessionStorage.removeItem(K);if(m&&msg){msg.textContent=m.msg+' ';
var a=document.createElement('a');a.href='?sale='+m.to;a.style.color='#fff';a.textContent='See the '+m.label+' run';msg.appendChild(a);
msg.hidden=false;setTimeout(function(){msg.hidden=true},20000)}}catch(e){}
document.addEventListener('click',function(e){var b=e.target.closest&&e.target.closest('.rmb');if(!b)return;var r=b.closest('tr');car=r.dataset.ro;
f.reset();err.textContent='';d.querySelector('h3').textContent='Change the auction date: '+b.dataset.car;d.showModal()});
d.querySelector('.no').onclick=function(){d.close()};
f.addEventListener('submit',function(e){e.preventDefault();if(go.disabled)return;var b=new URLSearchParams(new FormData(f));b.set('car',car);
go.disabled=true;go.textContent='Moving...';err.textContent='';
fetch(d.dataset.url,{method:'POST',body:b,credentials:'same-origin',headers:{Accept:'application/json'}}).then(function(r){
if(!r.ok||(r.headers.get('content-type')||'').indexOf('json')<0)throw 0;return r.json()}).then(function(x){
if(!x.ok){err.textContent=x.msg;return}try{sessionStorage.setItem(K,JSON.stringify(x))}catch(e){}location.reload()}).catch(function(){
err.textContent='Not saved. Check your connection and try again.'}).then(function(){go.disabled=false;go.textContent='Move it'})});
})();</script>"""


def button(c: "Car") -> str:
    name = " ".join(x for x in (c.stock, c.year, c.make, c.model) if x)
    return f"<button type=button class='rmb noprint' data-car='{escape(name, quote=True)}'>Change date</button>"


def dialog(j: "Jimmy", sale: date, url: str) -> str:
    from . import pulled
    opts = "".join(f"<option value='{d.isoformat()}'>{escape(salecal.label(d))} (done by {fmt_date(j.cutoff_for(d))} 6 PM)</option>"
                   for d in sales(j, sale))
    pull = ""
    if sale == pulled.current_sale(j):
        why = "".join(f"<option{' selected' if r == pulled.AUTO_MOVED else ''}>{escape(r)}</option>" for r in pulled.REASONS)
        pull = (f"<label>Reason<select name=reason>{why}</select></label>"
                f"<label class=ck><input type=checkbox name=told value=1> {escape(j.cfg.auction_location)} already knows</label>")
    return (f"{CSS}<dialog class='rmd noprint' data-url='{escape(url, quote=True)}'><form><h3></h3>"
            "<p>The car goes to that date's run list, and its unfinished steps get new due dates.</p>"
            f"<input type=hidden name=sale value='{sale.isoformat()}'>"
            f"<label>New auction date<select name=to required><option value=''>Pick a sale</option>{opts}</select></label>"
            "<label>Why is it moving?<textarea name=note rows=2 maxlength=500 required placeholder='Waiting on the title, parts are late...'></textarea></label>"
            f"{pull}<div class=err role=alert></div><button class=go>Move it</button><button type=button class=no>Cancel</button></form></dialog>")


# ---- routes -----------------------------------------------------------------------------------------------
def register(app: Any, j: "Jimmy", need: Any) -> None:
    from fastapi.concurrency import run_in_threadpool

    @app.post("/dashboard/auction/date")
    async def date_post(req: Request) -> dict[str, Any]:
        snap, u = need(req)
        if u.role not in ("Owner", "Manager"):
            return {"ok": False, "msg": "Only owners and managers can change the auction date."}
        form = {k: str(v) for k, v in (await req.form()).items()}
        return await run_in_threadpool(move, j, snap, form, u.name)


def register_staff(app: Any, get_j: Any, me: Any) -> None:
    from fastapi import HTTPException
    from fastapi.concurrency import run_in_threadpool

    from .runorder import can_edit

    @app.post("/t/{c}/auction/date")
    async def staff_date_post(c: str, req: Request) -> dict[str, Any]:
        snap, p = await run_in_threadpool(me, c)
        if not can_edit(get_j(), p):
            raise HTTPException(404)
        form = {k: str(v) for k, v in (await req.form()).items()}
        return await run_in_threadpool(move, get_j(), snap, form, p.name)
