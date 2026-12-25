"""Drag a car across the recon board on a computer (Marc, Dec 22: "on the recon board on a desktop you
should be able to drag a car though the process").

The board's columns are the step each car is on now (boardcols.py), so dropping a card on another column
changes the car's recon steps. Nothing is saved on the drop: a box says what will happen and offers the
choices that fit, and only its button saves.

* A step the car still has ahead: mark the steps before it done, or do it first and keep the others after it.
* A step the car doesn't have: add it, with the step it is on now marked done or kept for after.
* Ready for sale: every open step marked done. The final check is still a separate form.
* Pending sale and Waiting for check-in come from Kintone and the check-in, so a card can't be dropped there.

A drop never gets around the other rules. A vendor's step can't be marked done without an approved estimate
and completed photos; an inspection step is finished by its form; a car on the road with a driver waits until
it's delivered. Managers, owners and whoever covers for them can move cars, the same people who can edit a car.
Every move is logged with the person's name.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from . import approvals as A
from . import assign, boardcols
from .models import (
    AT_VENDOR, EST_APPROVED, IN_STOCK, LOC_LOT, LOC_UNKNOWN, NOT_SCHEDULED, PENDING, SCHEDULED, Car, Person,
    Snapshot, Step,
)
from .util import fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy

INSPECTION = {"Check-in", "Inspection", "Final", "Final inspection"}  # finished with their own forms
NO_ADD = INSPECTION | {"Transport"}  # driver moves are set up by Jimmy (transport.py)

HINT = "Drag a car to the step it goes to next"
DONE_BEFORE, FIRST, ADD_DONE, ADD_FIRST = "done", "first", "add_done", "add_first"


@dataclass
class Choice:
    key: str
    label: str
    detail: str = ""
    blocked: list[str] = field(default_factory=list)  # why it can't be picked


@dataclass
class Plan:
    title: str
    choices: list[Choice] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    refuse: str = ""  # this drop isn't possible at all, and why


def name(t: str) -> str:
    return boardcols.NAMES.get(t, t)


def _names(steps: list[Step]) -> str:
    n = [name(s.type) for s in steps]
    return n[0] if len(n) == 1 else ", ".join(n[:-1]) + " and " + n[-1]


def add_types(j: "Jimmy", snap: Snapshot) -> list[str]:
    """Kinds of work a car can be given on the board: the ones check-in can make, Parts, and any in use."""
    used = {s.type for c in snap.cars for s in c.steps if s.type}
    kinds = used | set(j.cfg.inspection_step_types.values()) | {"Parts"}
    if "BodyShop" in used and "Body" not in used:
        kinds.discard("Body")  # the same work under its other name
    return sorted((t for t in kinds if t not in NO_ADD), key=boardcols._rank)


def version(car: Car) -> str:
    """The car's open steps when the box was opened: a save is refused if they changed since."""
    return "|".join(f"{s.id}:{s.type}" for s in car.open_steps()) or "none"


def cant_finish(j: "Jimmy", s: Step) -> str:
    """Why this step can't be marked done from the board, or ''. Same proof a vendor's own "done" needs."""
    if s.type in INSPECTION:
        return f"{name(s.type)} is finished with its form on the car's page."
    if A.needs_estimate(j, s) and s.estimate_status != EST_APPROVED:
        return f"{s.vendor}'s {name(s.type)} estimate isn't approved yet."
    if j.needs_photos(s) and not s.after_photos:
        return (f"{s.vendor} hasn't sent completed photos of the {name(s.type)} yet. "
                "The step closes by itself when they come in.")
    return ""


def _on_road(j: "Jimmy", car: Car) -> str:
    jb = next((x for x in j.db.jobs(car_id=car.id) if x["status"] == "picked_up"), None)
    return f"A driver has this car now, on the way to {jb['to_loc']}. Move it once it's delivered." if jb else ""


def plan(j: "Jimmy", snap: Snapshot, car: Car, to: str) -> Plan:
    opened = car.open_steps()
    p = Plan(f"Move to {name(to)}?")
    if car.status == PENDING:
        p.refuse = "This car is sold and waiting on payment. That status comes from Kintone, so it stays in Pending sale."
    elif car.status != IN_STOCK:
        p.refuse = "This car isn't in stock any more."
    elif to == boardcols.PENDING_COL:
        p.refuse = "A car goes to Pending sale when its status is changed to PENDING in Kintone."
    elif to == boardcols.NO_STEPS:
        p.refuse = "Only cars with no check-in and no recon steps wait here."
    elif opened and opened[0].type == to:
        p.refuse = f"The car is already on {name(to)}."
    else:
        p.refuse = _on_road(j, car)
    if p.refuse:
        return p
    blocked = lambda steps: [w for w in (cant_finish(j, s) for s in steps) if w]  # noqa: E731
    if to == boardcols.READY:
        if not opened:
            p.refuse = "This car hasn't been checked in and has no recon steps. Do the check-in or the final check on its page."
            return p
        p.choices = [Choice(DONE_BEFORE, f"Mark {_names(opened)} done", "Every recon step is then finished.", blocked(opened))]
        p.notes.append("The final check is still needed after this.")
        return p
    target = next((s for s in opened if s.type == to), None)
    if target is not None:
        before = opened[:opened.index(target)]
        p.choices = [
            Choice(DONE_BEFORE, f"Mark {_names(before)} done", f"{name(to)} is next.", blocked(before)),
            Choice(FIRST, f"Do {name(to)} first", f"{_names(before)} stay{'s' if len(before) == 1 else ''} on the car's list, after it.")]
        now = target
    else:
        if to not in add_types(j, snap):
            p.refuse = (f"{name(to)} is done with its form on the car's page." if to in INSPECTION else
                        "Jimmy sets up driver moves by himself." if to == "Transport" else f"{name(to)} isn't a recon step.")
            return p
        now = None
        again = "again " if any(s.type == to and not s.is_open for s in car.steps) else ""
        if opened:
            cur = opened[0]
            p.choices = [
                Choice(ADD_DONE, f"Mark {name(cur.type)} done and add {name(to)}",
                       f"This car has no open {name(to)} step, so one is added {again}as its next step.", blocked([cur])),
                Choice(ADD_FIRST, f"Add {name(to)} and do it first",
                       f"{_names(opened)} stay{'s' if len(opened) == 1 else ''} on the car's list, after it.")]
        else:
            p.choices = [Choice(ADD_FIRST, f"Add {name(to)} {again}as the car's next step")]
            from . import inspections
            if inspections.needs_checkin(j, car, inspections.latest(j).get(car.id, {})):
                p.notes.append("This car hasn't been checked in. The check-in is where damage and photos get recorded, and "
                               "adding a step here can take the car off the waiting for check-in list.")
    _where_notes(j, snap, car, to, opened, now, p)
    return p


def _where_notes(j: "Jimmy", snap: Snapshot, car: Car, to: str, opened: list[Step], now: Step | None, p: Plan) -> None:
    """What the move means for the vendor and the drivers."""
    from .transport import off_site
    cur = opened[0] if opened else None
    if cur is not None and cur.vendor and cur.status == AT_VENDOR and off_site(snap, cur.vendor):
        p.notes.append(f"The car is at {cur.vendor} for {name(cur.type)}. If that step isn't done, Jimmy won't send a "
                       "driver for the car by himself.")
    from . import roles
    if now is None and roles.is_dept_type(j, snap, to):
        who = roles.dept_doer(j, snap, to, car)
        p.notes.append(f"{name(to)} is in-house work, so it goes on {who + chr(8217) + 's' if who else 'their'} list.")
    elif now is None or not (now.vendor or j.is_dept(now)):
        p.notes.append(f"No vendor is picked for {name(to)} yet. Pick one on the car's page. No vendor is told until then.")
    elif now.vendor and now.status == SCHEDULED and off_site(snap, now.vendor) and car.location_type in (LOC_LOT, LOC_UNKNOWN, ""):
        p.notes.append(f"Jimmy will ask a driver to take the car to {now.vendor}.")


def can_tell(snap: Snapshot, car: Car, to: str) -> Step | None:
    """The step being moved to, when its vendor is picked but was never told (assign.start)."""
    s = next((x for x in car.open_steps() if x.type == to), None)
    v = snap.person(s.vendor) if s is not None and s.vendor else None
    return s if s is not None and v is not None and v.kind == "vendor" and s.status == NOT_SCHEDULED else None


def box(j: "Jimmy", snap: Snapshot, car: Car, to: str, action: str, car_href: str) -> str:
    """The confirm box shown after a drop."""
    p = plan(j, snap, car, to)
    opened = car.open_steps()
    frm = (name(opened[0].type) if opened else boardcols.READY if car.steps else boardcols.NO_STEPS)
    head = (f"<h3>{escape(p.title if not p.refuse else 'This car can’t go there')}</h3>"
            f"<p class=mv-car><b>STK {escape(car.stock)}</b> {escape(' '.join(x for x in (car.year, car.make, car.model) if x))}"
            f"<br><span>{escape(frm)} &rarr; {escape(name(to))}</span></p>")
    page = f"<a class=mv-page href='{escape(car_href, quote=True)}'>Open the car's page</a>"
    close = "<button type=button class=mv-no data-close>Cancel</button>"
    if p.refuse:
        return f"{head}<p>{escape(p.refuse)}</p><div class=mv-b>{page}<button type=button class=mv-no data-close>OK</button></div>"
    first = next((c.key for c in p.choices if not c.blocked), "")
    rows = "".join(
        f"<label class='mv-c{' off' if c.blocked else ''}'><input type=radio name=how value={c.key} required"
        f"{' disabled' if c.blocked else ' checked' if c.key == first else ''}><span><b>{escape(c.label)}</b>"
        + "".join(f"<small class=bad>{escape(w)}</small>" for w in c.blocked)
        + (f"<small>{escape(c.detail)}</small>" if c.detail and not c.blocked else "") + "</span></label>"
        for c in p.choices)
    tell = can_tell(snap, car, to)
    tick = (f"<label class=mv-c><input type=checkbox name=tell value=1><span><b>Tell {escape(tell.vendor)} now</b>"
            f"<small>They're picked for {escape(name(to))} but haven't been told yet. This texts or emails them that the "
            "car is theirs.</small></span></label>") if tell is not None and first else ""
    notes = "".join(f"<li>{escape(n)}</li>" for n in p.notes)
    go = "<button class=mv-go>Move the car</button>" if first else ""
    return (f"{head}<form method=post action='{escape(action, quote=True)}'><input type=hidden name=car value='{escape(car.id, quote=True)}'>"
            f"<input type=hidden name=to value='{escape(to, quote=True)}'><input type=hidden name=was value='{escape(version(car), quote=True)}'>"
            f"<input type=hidden name=loc value=''>{rows}{tick}" + (f"<ul>{notes}</ul>" if notes else "")
            + f"<div class=mv-b>{page}{close}{go}</div></form>")


def _set_order(j: "Jimmy", p: Person, car: Car, nxt: Step) -> None:
    """Finished steps, then nxt, then the other open steps in the order they had."""
    steps = sorted(car.steps, key=lambda s: s.order)
    want = [s for s in steps if not s.is_open] + [nxt] + [s for s in steps if s.is_open and s.id != nxt.id]
    if [s.id for s in want] == [s.id for s in steps]:
        return
    j.k.reorder_steps(car.id, [s.id for s in want])
    for n, s in enumerate(want):
        s.order = n
    j.db.log("steps_reordered", car_id=car.id, step_id=nxt.id, actor=p.name, order=[s.type for s in want], source="board")
    j.writes += 1


def _fix_moves(j: "Jimmy", snap: Snapshot, car: Car) -> None:
    """Driver moves nobody has started that now go to the wrong stop: dropped, and the next run plans them again."""
    from .transport import _next_stop
    stop = _next_stop(j, snap, car, None)
    for jb in j.db.jobs(car_id=car.id):
        if jb["status"] == "open" and jb["kind"] in ("to_vendor", "vendor_pickup") and jb["to_loc"] != stop:
            j.db.update_job(jb["id"], status="cancelled")
            j.db.log("transport_job_cancelled", car_id=car.id, job_id=jb["id"], reason="car moved on the recon board")


def act(j: "Jimmy", snap: Snapshot, p: Person, form: dict[str, str]) -> str:
    """The box's Move the car button. Returns the line shown on the board."""
    car, to, how = snap.car(form.get("car", "")), form.get("to", ""), form.get("how", "")
    if car is None:
        return "That car isn't on the board any more."
    if not assign.can_manage(j, p):
        return "Only a manager or owner can move a car on the board."
    if form.get("was", "") != version(car):
        return f"{car.label}: its steps changed since you dragged it, so nothing was moved. Try again."
    pl = plan(j, snap, car, to)
    choice = next((c for c in pl.choices if c.key == how), None)
    if pl.refuse or choice is None or choice.blocked:
        return f"{car.label}: not moved. " + (pl.refuse or (" ".join(choice.blocked) if choice else "Pick what should happen."))
    opened = car.open_steps()
    frm = opened[0].type if opened else ""
    finish: list[Step] = []
    if how == DONE_BEFORE:
        finish = opened if to == boardcols.READY else opened[:next(i for i, s in enumerate(opened) if s.type == to)]
    elif how == ADD_DONE:
        finish = opened[:1]
    j.db.log("board_move", car_id=car.id, actor=p.name, person=p.name, old=frm, new=to, how=how,
             done=[s.type for s in finish])
    if how in (ADD_DONE, ADD_FIRST):
        car, _ = _add(j, snap, p, car, to)
        finish = [s for s in car.steps if s.id in {x.id for x in finish}]
    for s in finish:
        j._mark_done(car, s, p.name, j.today())
    target = next((s for s in car.open_steps() if s.type == to), None)
    if target is not None:
        _set_order(j, p, car, target)
    _fix_moves(j, snap, car)
    msg = f"{car.label}: now on {name(to)}." if target is not None else f"{car.label}: recon is done. It still needs its final check."
    if finish:
        msg += f" {_names(finish)} marked done."
    if target is not None and form.get("tell") == "1" and target.status == NOT_SCHEDULED and target.vendor:
        msg += " " + assign.start(j, snap, p, car, target, "sent from the recon board").removeprefix(f"{car.label}: ")
    elif target is not None and not target.vendor and not j.is_dept(target):
        msg += " Pick a vendor on the car's page."
    return msg


def _add(j: "Jimmy", snap: Snapshot, p: Person, car: Car, to: str) -> tuple[Car, Step]:
    """A new step of this kind at the end of the car's list, given to whoever runs that work (like a check-in Fail)."""
    from . import inspections, roles
    dept = roles.dept_doer(j, snap, to, car) if roles.is_dept_type(j, snap, to) else ""
    owner = dept or inspections._recon_manager(j, snap, p)
    vals: dict[str, Any] = {"type": to, "vendor": "", "owner": owner, "status": NOT_SCHEDULED,
                            "notes": f"Added on the recon board {fmt_date(j.today())} ({p.name})"}
    sid = j.k.add_step(car.id, vals)
    j.db.log("step_added", car_id=car.id, step_id=sid, actor=p.name, type=to, vendor="", owner=owner, source="board")
    fresh = j.k.snapshot().car(car.id) or car
    return fresh, next(s for s in fresh.steps if s.id == sid)


CSS = """
.cols-h .mouse{display:none}
@media (hover:hover) and (pointer:fine) and (min-width:761px){
 .cols-h .touch{display:none}.cols-h .mouse{display:flex;align-items:center}
 .cols-h .arr{display:inline-flex;gap:6px;margin-left:12px}
 .cols-h .arr button{width:36px;height:36px;padding:0;margin:0;border:1px solid #d5d9e0;border-radius:8px;background:#fff;color:#33373d;font-size:20px;line-height:1;cursor:pointer}
 .cols{cursor:grab;scroll-snap-type:none}.cols.pan{cursor:grabbing;user-select:none}
 .cols[data-move] a.ccard{cursor:grab}
}
.col.empty{display:none}
@media (hover:hover) and (pointer:fine) and (min-width:761px){.col.empty{display:block;flex:0 0 130px}.col.empty .col-h b{font-size:14px}}
.cols.drag .col{outline:2px dashed #cfd4db;outline-offset:3px;border-radius:12px}
.cols.drag .col.nodrop{outline:0;opacity:.45}
.cols.drag .col.over{outline:2px solid #2e7d32;background:#eef7f0}
a.ccard.lift{opacity:.4}
dialog.mv{border:0;border-radius:14px;padding:20px 22px;width:min(480px,92vw);box-sizing:border-box;color:#1f2328;box-shadow:0 20px 60px rgba(16,24,40,.35)}
dialog.mv::backdrop{background:rgba(16,24,40,.45)}
.mv h3{margin:0 0 8px;font-size:20px}.mv p{margin:0 0 12px;line-height:1.45}.mv-car span{color:#6b7280}
.mv ul{margin:12px 0;padding:10px 12px 10px 28px;background:#f5f6f8;border-radius:10px;font-size:14px;line-height:1.45}
.mv label.mv-c{display:flex;gap:10px;align-items:flex-start;border:1px solid #d5d9e0;border-radius:10px;padding:11px 12px;margin:0 0 8px;cursor:pointer;font-weight:400}
.mv label.mv-c:has(input:checked){border-color:#33373d;background:#f5f6f8}.mv label.off{cursor:default;color:#6b7280}
.mv .mv-c input{width:18px;height:18px;margin:2px 0 0;flex:none}.mv .mv-c b{display:block}.mv .mv-c small{display:block;color:#6b7280;font-size:13.5px;margin-top:2px;line-height:1.4}
.mv .mv-c small.bad{color:#b3261e}
.mv-b{display:flex;gap:10px;align-items:center;justify-content:flex-end;margin-top:14px}.mv-b .mv-page{margin-right:auto;font-size:14px}
.mv-b button{min-height:44px;padding:0 18px;margin:0;border-radius:10px;font-size:15px;font-weight:700;cursor:pointer;width:auto}
.mv-b .mv-no{background:#fff;color:#33373d;border:1px solid #d5d9e0}.mv-b .mv-go{background:#33373d;color:#fff;border:0}
"""

# Mouse only: a phone keeps swiping between the columns. A drop asks the server what it would do and shows that box.
JS = """<dialog class=mv aria-label='Move this car'></dialog><script>(function(){
var c=document.querySelector('.cols');if(!c||!window.matchMedia('(hover:hover) and (pointer:fine) and (min-width:761px)').matches)return;
var url=c.dataset.move,d=document.querySelector('dialog.mv'),K='jimmy-board-at';
document.querySelectorAll('.cols-h .arr button').forEach(function(b){b.addEventListener('click',function(){
 c.scrollBy({left:(b.dataset.dir==='left'?-1:1)*c.clientWidth*.8,behavior:'smooth'})})});
var pan=null;c.addEventListener('mousedown',function(e){if(e.button||e.target.closest('a,button'))return;
 if(e.clientY>c.getBoundingClientRect().top+c.clientHeight)return;pan={x:e.clientX,l:c.scrollLeft};c.classList.add('pan');e.preventDefault()});
addEventListener('mousemove',function(e){if(pan)c.scrollLeft=pan.l-(e.clientX-pan.x)});
addEventListener('mouseup',function(){pan=null;c.classList.remove('pan')});
if(!url||!d||!d.showModal)return;
try{var at=JSON.parse(sessionStorage.getItem(K)||'null');sessionStorage.removeItem(K);if(at){c.scrollLeft=at.x;scrollTo(0,at.y)}}catch(e){}
var card=null,from=null,x=0,tick=0;
function edge(){if(!card)return;var r=c.getBoundingClientRect();
 if(x){if(x<r.left+90)c.scrollLeft-=14;else if(x>r.right-90)c.scrollLeft+=14}tick=requestAnimationFrame(edge)}
function over(col){c.querySelectorAll('.col.over').forEach(function(o){if(o!==col)o.classList.remove('over')});if(col)col.classList.add('over')}
function end(){if(card)card.classList.remove('lift');card=from=null;x=0;cancelAnimationFrame(tick);c.classList.remove('drag');over(null)}
c.querySelectorAll('a.ccard[data-car]').forEach(function(a){a.draggable=true});
c.addEventListener('dragstart',function(e){var a=e.target.closest&&e.target.closest('a.ccard[data-car]');if(!a)return;
 card=a;from=a.closest('.col');e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',a.dataset.car);
 setTimeout(function(){if(card){card.classList.add('lift');c.classList.add('drag')}},0);tick=requestAnimationFrame(edge)});
c.addEventListener('dragend',end);
document.addEventListener('dragover',function(e){if(card)x=e.clientX});
c.addEventListener('dragover',function(e){if(!card)return;var col=e.target.closest('.col');
 if(!col&&c.querySelector('.col.over'))e.preventDefault(); // the gap between two columns: keep the one just left
 if(!col)return;if(col===from||col.classList.contains('nodrop')){over(null);return}e.preventDefault();e.dataTransfer.dropEffect='move';over(col)});
c.addEventListener('drop',function(e){if(!card)return;e.preventDefault();var col=c.querySelector('.col.over'),id=card.dataset.car;end();
 if(!col)return;ask(id,col.dataset.to)});
function text(t){d.textContent='';var p=document.createElement('p'),b=document.createElement('div'),k=document.createElement('button');
 p.textContent=t;b.className='mv-b';k.className='mv-no';k.type='button';k.dataset.close='';k.textContent='Close';b.appendChild(k);d.appendChild(p);d.appendChild(b)}
function ask(id,to){text('Checking what this move does...');d.showModal();
 fetch(url+'?car='+encodeURIComponent(id)+'&to='+encodeURIComponent(to),{credentials:'same-origin'}).then(function(r){
  if(!r.ok||r.redirected)throw 0;return r.text()}).then(function(h){d.innerHTML=h;
  var l=d.querySelector('input[name=loc]');if(l)l.value=new URLSearchParams(location.search).get('loc')||'';
  var g=d.querySelector('.mv-go');if(g)g.focus()}).catch(function(){text('Jimmy could not check this move, so nothing was changed. Reload the page and try again.')})}
d.addEventListener('click',function(e){if(e.target===d||e.target.closest('[data-close]'))d.close()});
d.addEventListener('submit',function(){try{sessionStorage.setItem(K,JSON.stringify({x:c.scrollLeft,y:scrollY}))}catch(e){}
 var g=d.querySelector('.mv-go');if(g){g.disabled=true;g.textContent='Moving...'}});
})();</script>"""


def view_only(html: str) -> str:
    """The board for someone who can't move cars: no dragging and no empty columns to drop on."""
    html = re.sub(r"(<div class=cols) data-move='[^']*'", r"\1", html, count=1)
    return re.sub(r"<section class='col empty'.*?</section>", "", html, flags=re.S).replace(HINT, "", 1)


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: /dashboard/move (GET = the box, POST = its button)."""
    from . import carpage

    @app.get("/dashboard/move", response_class=HTMLResponse)
    def dash_move_box(req: Request, car: str = "", to: str = "") -> str:
        snap, u = need(req)
        c = snap.car(car)
        if c is None or not assign.can_manage(j, u.person):
            raise HTTPException(404)
        return box(j, snap, c, to, "/dashboard/move", "/dashboard" + carpage.path(j.cfg, c))

    @app.post("/dashboard/move")
    async def dash_move(req: Request) -> Response:
        snap, u = need(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "recon board", form, req, form.get("car") or None)
        loc = form.get("loc", "")
        return go("/dashboard" + (f"?loc={quote(loc)}" if loc else ""), act(j, snap, u.person, form))


def register_staff(app: Any, get_j: Any, me_of: Any) -> None:
    """/t/<code>/move: the board opened from a manager's own list."""
    from . import carpage

    @app.get("/t/{c}/move", response_class=HTMLResponse)
    def staff_move_box(c: str, car: str = "", to: str = "") -> str:
        snap, p = me_of(c)
        j = get_j()
        x = snap.car(car)
        if x is None or not assign.can_manage(j, p):
            raise HTTPException(404)
        return box(j, snap, x, to, f"/t/{c}/move", f"{carpage.path(j.cfg, x)}?me={c}")

    @app.post("/t/{c}/move")
    async def staff_move(c: str, req: Request) -> Response:
        snap, p = me_of(c)
        j = get_j()
        if not assign.can_manage(j, p):
            raise HTTPException(404)
        form = {k: str(v) for k, v in (await req.form()).items()}
        j.db.log("page_action", person=p.name, page="recon board", car_id=form.get("car") or None, action="move", fields=form)
        return RedirectResponse(f"/t/{c}/board?msg={quote(act(j, snap, p, form)[:400])}", status_code=303)
