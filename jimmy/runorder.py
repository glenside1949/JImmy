"""Moving cars on the run list and the auction sheet (Marc, Dec 22: "we need a way to reorder them. Ideally, it would
be like changing the numbers or drag and drop").

The order is Kintone's Run # (runnum.py), so a move changes that number in Kintone, and only there: there is one order,
the same in Jimmy and Kintone.

  * Drag a car by its handle, or type its new number. It takes that number and the cars between shift by one.
    Numbers nobody has to give up stay as they are; a number used twice is sorted out by the next move.
  * A sale with no numbers yet: the first move numbers every car, 1 to N. "Number the cars without one" gives those
    cars the next numbers. "Renumber by make" starts over, 1 to N, grouped by make.
  * Undo takes back the last change, unless someone changed one of those numbers since.
  * Owners and Managers move cars. Everyone else sees the order.

Each move is sent as "this car, after that car" (or "to number 5") and worked out on numbers read fresh from Kintone,
so two people sorting at once don't wipe out each other's moves. Off in read-only mode, like every Kintone write.
"""
from __future__ import annotations

import json
import threading
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request

from . import runnum

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Person, Snapshot

_lock = threading.Lock()


def _undo_key(sale: date) -> str:
    return f"runorder:{sale.isoformat()}"


def cars(j: "Jimmy", snap: "Snapshot", sale: date) -> tuple[list["Car"], dict[str, str]]:
    """The cars on this sale's run in run number order (cars without one last, by make), and their numbers."""
    from . import auctionsheet
    return runnum.in_order(j, snap, auctionsheet.cars_for(snap, sale))


def can_edit(j: "Jimmy", p: "Person | None") -> bool:
    from . import roles
    return any(roles.has(j, p, r) for r in ("Owner", "Admin", "Manager"))


def _slots(nums: list[str]) -> list[int]:
    """The run numbers in use, each once: 1, 1, 2 becomes 1, 2, 3."""
    out: list[int] = []
    for n in sorted(x for x in (runnum.whole(v) for v in nums) if x is not None):
        out.append(n if not out or n > out[-1] else out[-1] + 1)
    return out


def plan(order: list[str], nums: dict[str, str], form: dict[str, str]) -> dict[str, str] | str:
    """New numbers for the cars that change, or a line saying why not. order = cars as shown now."""
    a, car = form.get("action", "move"), form.get("car", "")
    have = [x for x in order if runnum.whole(nums[x]) is not None]
    if a == "fill":
        n = max(_slots([nums[x] for x in have]) or [0])
        return {x: str(n + i) for i, x in enumerate((x for x in order if x not in have), 1)}
    if car not in order:
        return "That car isn't on this run any more."
    if not have:  # nobody has a number yet: this move numbers them all
        have, slots = list(order), list(range(1, len(order) + 1))
    else:
        slots = _slots([nums[x] for x in have])
        if car not in have:
            slots.append(slots[-1] + 1)
    rest = [x for x in have if x != car]
    if "after" in form:
        after = form["after"]
        if after and after not in order:
            return "The list changed. Try that move again."
        i = rest.index(after) + 1 if after in rest else len(rest) if after else 0
    else:
        n = runnum.whole(form.get("pos", ""))
        if not n or n > 999:
            return "Type a number, like 5."
        if n not in slots:  # nobody has it: only this car changes
            return {car: str(n)}
        i = slots.index(n)
    rest.insert(i, car)
    return {x: str(n) for x, n in zip(rest, slots)}


def act(j: "Jimmy", snap: "Snapshot", sale: date, form: dict[str, str], by: str) -> dict[str, Any]:
    """One change, saved in Kintone. Returns what the page needs to redraw, and one line on what happened."""
    a = form.get("action", "move")
    if sale < j.today():
        return {"ok": False, "msg": "That sale is over, so its run numbers can't change here."}
    if j.cfg.read_only:
        return {"ok": False, "msg": "Jimmy is in read-only mode, so it can't change run numbers in Kintone."}
    with _lock:
        raw = getattr(j, "kintone_raw", None)
        if hasattr(raw, "recent"):  # someone may have just changed a number in Kintone: read it now
            raw.recent.clear()
            snap = j.k.snapshot()
        field = runnum.code(j, snap)
        if not field:
            return {"ok": False, "msg": "Jimmy can't find the Run # field in Kintone. An owner can pick it in "
                                        "Settings > Auction sheet & Ask Jimmy."}
        shown, nums = cars(j, snap, sale)
        order = [c.id for c in shown]
        last = json.loads(j.db.get(_undo_key(sale)) or "{}")
        new: dict[str, str] | str
        if a == "undo":
            if str(last.get("rev", "")) != form.get("rev") or not last.get("was"):
                return _out(shown, nums, last, "Someone changed the order after you, so there's nothing to undo.", ok=False)
            if any(nums.get(x) != n for x, n in last["now"].items()):
                return _out(shown, nums, last, "Those run numbers have changed since, so Undo would mix them up. Nothing changed.",
                            ok=False)
            new = dict(last["was"])
        elif a == "reset":
            from . import auctionsheet
            new = {c.id: str(i) for i, c in enumerate(auctionsheet.cars_for(snap, sale), 1)}
        else:
            new = plan(order, nums, form)
        if isinstance(new, str):
            return _out(shown, nums, last, new, ok=False)
        new = {x: n for x, n in new.items() if nums.get(x) != n}
        if not new:
            return _out(shown, nums, last, "")
        try:
            j.k.set_run_numbers(field, new)
        except Exception as e:  # noqa: BLE001  (Kintone keeps the old numbers; the page puts them back)
            j.db.log("run_order_failed", person=by, actor=by, sale=sale.isoformat(), error=f"{e}"[:400])
            return _out(shown, nums, last, f"Kintone didn't save it: {e}"[:300], ok=False)
        was = {x: nums.get(x, "") for x in new}
        by_id = {c.id: c for c in shown}
        for x, n in new.items():  # this answer shows the new numbers without reading Kintone again
            by_id[x].details = {k: v for k, v in (by_id[x].details or {}).items() if k != field} | ({field: n} if n else {})
        shown, nums = cars(j, snap, sale)
        last = {"rev": (last.get("rev") or 0) + 1, "was": {} if a == "undo" else was, "now": new}
        j.db.put(_undo_key(sale), json.dumps(last))
        car = by_id.get(form.get("car", ""))
        msg = {"undo": "Undone.", "reset": f"Renumbered 1 to {len(shown)}, by make.",
               "fill": f"{len(new)} car{'s' if len(new) != 1 else ''} numbered."}.get(a) or (
            f"Stock {car.stock} is now run {nums[car.id]}." if car else "Saved.")
        j.db.log("run_order_changed", person=by, actor=by, car_id=car.id if car else None, sale=sale.isoformat(),
                 action=a, note=msg, was=was, now=new)
        if j.db.already_sent(f"auction_sheet:{sale.isoformat()}"):
            msg += " The auction sheet email already went out with the earlier numbers."
        return _out(shown, nums, last, msg, undo=a != "undo")


def _out(shown: list["Car"], nums: dict[str, str], last: dict, msg: str, ok: bool = True, undo: bool = False) -> dict[str, Any]:
    return {"ok": ok, "msg": msg, "order": [c.id for c in shown], "nums": nums, "rev": last.get("rev", 0), "undo": undo,
            "blank": sum(1 for c in shown if not nums[c.id])}


# ---- on the page ------------------------------------------------------------------------------------------
CSS = """<style>
.ron{white-space:nowrap}.rog{display:inline-block;touch-action:none;cursor:grab;user-select:none;-webkit-user-select:none;
-webkit-touch-callout:none;padding:4px 7px;margin:-4px 2px -4px -4px;color:#777;font-size:17px;line-height:1}
.ron input{width:3.1em;box-sizing:border-box;font-size:14px;padding:4px;text-align:center;border:1px solid #b8c2cf;border-radius:6px;background:#fff;color:#111}
.rop,.robar button[hidden]{display:none}tr.rodrag{opacity:.45}tr.roat>td{background:#fff3d6 !important}
tr.roup>td{box-shadow:inset 0 3px 0 #c62828}tr.rodn>td{box-shadow:inset 0 -3px 0 #c62828}
.rotip{position:fixed;z-index:3000;pointer-events:none;background:#1f2328;color:#fff;border-radius:8px;padding:6px 10px;font-size:14px;font-weight:600}
.robar{font-size:14px;margin:0 0 10px;color:#444}.robar button{margin:4px 6px 0 0;padding:4px 10px;font-size:13px;font-weight:600;border-radius:14px;border:1px solid #b8c2cf;background:#fff;color:#333}
.romsg{position:fixed;z-index:2900;left:50%;bottom:calc(76px + env(safe-area-inset-bottom));transform:translateX(-50%);width:max-content;max-width:92vw;box-sizing:border-box;
background:#1f2328;color:#fff;border-radius:10px;padding:10px 14px;font-size:15px}.romsg.bad{background:#b3261e}.romsg[hidden]{display:none}
.romsg button{margin:0 0 0 10px;padding:4px 12px;border-radius:14px;border:1px solid #fff;background:none;color:#fff;font-size:14px;font-weight:600}
@media (max-width:760px){.ron input{font-size:16px;padding:7px 4px}.rog{padding:9px 14px;margin:-6px 4px -6px -8px;font-size:22px}
table.rt tr.roup{box-shadow:0 -4px 0 #c62828}table.rt tr.rodn{box-shadow:0 4px 0 #c62828}table.rt tr>td{box-shadow:none !important}}
@media print{.rog,.ron input,.robar,.romsg{display:none !important}.rop{display:inline}}
</style>"""

# Rows stay where they are during a drag (moving them would cut off a phone's touch): a red line shows the landing spot.
JS = """<script>(function(){var bar=document.querySelector('.robar');if(!bar)return;var url=bar.dataset.url,sale=bar.dataset.sale,rev='',
msg=document.querySelector('.romsg'),fill=bar.querySelector('[data-do=fill]'),T=0,chain=Promise.resolve();
function rows(){return [].slice.call(document.querySelectorAll('tr[data-ro]'))}
function row(id){return rows().filter(function(r){return r.dataset.ro==id})[0]}
function num(r){return r.querySelector('.ron input')}
function say(t,bad,undo){clearTimeout(T);msg.hidden=!t;msg.className='romsg noprint'+(bad?' bad':'');msg.textContent=t||'';if(!t)return;
if(undo){var b=document.createElement('button');b.type='button';b.textContent='Undo';b.onclick=function(){send({action:'undo',rev:rev})};msg.appendChild(b)}
T=setTimeout(function(){msg.hidden=true},undo?12000:7000)}
function reset(){rows().forEach(function(r){var n=num(r);if(n!==document.activeElement)n.value=n.dataset.was})}
function draw(d,moved){var act=document.activeElement,by={};rows().forEach(function(r){by[r.dataset.ro]=r});
var last=null;d.order.forEach(function(id){var no=d.nums[id];var r=by[id];if(!r)return;
var p=r.parentNode,next=last?last.nextSibling:rows()[0];if(next!==r)p.insertBefore(r,next);last=r;
var n=num(r),mine=n===act&&n.value!=n.dataset.was&&id!=moved;n.dataset.was=no;if(!mine)n.value=no;r.querySelector('.rop').textContent=no});
if(act&&act!==document.activeElement&&act.focus)act.focus({preventScroll:true});
fill.hidden=!d.blank;rev=d.rev;
var note=document.querySelector('.runnote');if(note)note.hidden=true;
var m=moved&&by[moved];if(m){m.classList.add('roat');setTimeout(function(){m.classList.remove('roat')},2500);
var b=m.getBoundingClientRect();if(b.top<110||b.bottom>innerHeight-110)m.scrollIntoView({block:'center',behavior:'smooth'})}}
function send(f){chain=chain.then(function(){var b=new URLSearchParams(f);b.set('sale',sale);
return fetch(url,{method:'POST',body:b,credentials:'same-origin',headers:{Accept:'application/json'}}).then(function(r){
if(!r.ok||(r.headers.get('content-type')||'').indexOf('json')<0)throw 0;return r.json()}).then(function(d){
if(d.order)draw(d,d.ok?f.car:'');if(!d.ok)reset();say(d.msg,!d.ok,d.undo)}).catch(function(){reset();
say('Not saved. Check your connection, then reload the page.',true)})})}
[].forEach.call(bar.querySelectorAll('button'),function(b){b.onclick=function(){send({action:b.dataset.do})}});
document.addEventListener('change',function(e){var n=e.target;if(!n.matches||!n.matches('.ron input')||n.value==n.dataset.was)return;
send({car:n.closest('tr').dataset.ro,pos:n.value})});
document.addEventListener('focusin',function(e){if(e.target.matches&&e.target.matches('.ron input'))e.target.select()});
document.addEventListener('keydown',function(e){if(e.target.matches&&e.target.matches('.ron input')){
if(e.key=='Enter'){e.preventDefault();e.target.blur()}if(e.key=='Escape'){e.target.value=e.target.dataset.was;e.target.blur()}}
else if(e.key=='Escape'&&D)stop()});
var D=null;
function clear(){rows().forEach(function(r){r.classList.remove('roup','rodn')})}
function stop(){if(!D)return;clear();D.r.classList.remove('rodrag');D.tip.remove();cancelAnimationFrame(D.f);D=null}
function aim(){var seen=rows().filter(function(r){return !r.hidden&&r!==D.r}),y=D.y,to=null,below=false;
for(var i=0;i<seen.length;i++){var b=seen[i].getBoundingClientRect();if(y<b.top+b.height/2){to=seen[i];break}}
if(!to){to=seen[seen.length-1];below=true}clear();if(!to)return;to.classList.add(below?'rodn':'roup');
var all=rows().filter(function(r){return r!==D.r}),i=all.indexOf(to)+(below?1:0);D.after=i?all[i-1].dataset.ro:'';
var home=rows().indexOf(D.r),t=all[i>home?i-1:i];D.same=i==home;var no=D.same?num(D.r).dataset.was:t?num(t).dataset.was:'';
D.tip.textContent='Stock '+D.name+(no?' to run '+no:'');D.tip.style.left=Math.min(D.x+16,innerWidth-D.tip.offsetWidth-8)+'px';D.tip.style.top=(y-46)+'px'}
function tick(){if(!D)return;var edge=90,v=D.y<edge+40?-(edge+40-D.y)/6:D.y>innerHeight-edge?(D.y-innerHeight+edge)/6:0;
if(v){scrollBy(0,v);aim()}D.f=requestAnimationFrame(tick)}
document.addEventListener('pointerdown',function(e){var h=e.target.closest&&e.target.closest('.rog');if(!h||e.button||D)return;e.preventDefault();
if(document.activeElement&&document.activeElement.blur)document.activeElement.blur();
var r=h.closest('tr'),tip=document.createElement('div');tip.className='rotip';document.body.appendChild(tip);
D={r:r,id:e.pointerId,x:e.clientX,y:e.clientY,y0:e.clientY,go:false,tip:tip,name:r.dataset.ron,after:null};tip.hidden=true;r.classList.add('rodrag')});
document.addEventListener('pointermove',function(e){if(!D||e.pointerId!=D.id)return;D.x=e.clientX;D.y=e.clientY;
if(!D.go&&Math.abs(D.y-D.y0)<5)return;if(!D.go){D.go=true;D.tip.hidden=false;D.f=requestAnimationFrame(tick)}aim()});
document.addEventListener('pointerup',function(e){if(!D||e.pointerId!=D.id)return;var go=D.go&&D.after!==null,id=D.r.dataset.ro,after=D.after,same=D.same;stop();if(go&&!same)send({car:id,after:after})});
document.addEventListener('pointercancel',function(e){if(D&&e.pointerId==D.id)stop()});
})();</script>"""


def bar(sale: date, url: str, blank: int) -> str:
    """The line above the list that says how. Pages without it can't reorder."""
    return (f"{CSS}<p class='robar noprint' data-url='{escape(url, quote=True)}' data-sale='{sale.isoformat()}'>"
            "<b>Change the order:</b> drag a car by <span aria-hidden=true>&#8801;</span>, or type its new Run #. "
            "It changes in Kintone too.<br>"
            f"<button type=button data-do=fill{'' if blank else ' hidden'}>Number the cars without one</button>"
            "<button type=button data-do=reset>Renumber by make</button></p>"
            "<div class='romsg noprint' role=status aria-live=polite hidden></div>")


def row_attrs(car_id: str, stock: str) -> str:
    return f" data-ro='{escape(car_id, quote=True)}' data-ron='{escape(stock, quote=True)}'"


def cell(n: str, stock: str) -> str:
    """What goes in the Run # cell (class ron) for someone who can move cars."""
    v = escape(n, quote=True)
    return (f"<span class=rog title='Drag to move' aria-hidden=true>&#8801;</span><input inputmode=numeric autocomplete=off "
            f"value='{v}' data-was='{v}' aria-label='Run number for stock {escape(stock, quote=True)}'><span class=rop>{v}</span>")


# ---- routes -----------------------------------------------------------------------------------------------
def _day(s: str) -> date | None:
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _save(j: "Jimmy", snap: "Snapshot", form: dict[str, str], by: str) -> dict[str, Any]:
    day = _day(form.get("sale", ""))
    return act(j, snap, day, form, by) if day else {"ok": False, "msg": "Reload the page and try again."}


def register(app: Any, j: "Jimmy", need: Any) -> None:
    """Dashboard: the run list and the auction sheet page both post here."""
    from fastapi.concurrency import run_in_threadpool

    @app.post("/dashboard/auction/order")
    async def order_post(req: Request) -> dict[str, Any]:
        snap, u = need(req)
        if u.role not in ("Owner", "Manager"):
            return {"ok": False, "msg": "Only owners and managers can change the order."}
        form = {k: str(v) for k, v in (await req.form()).items()}
        return await run_in_threadpool(_save, j, snap, form, u.name)


def register_staff(app: Any, get_j: Any, me: Any) -> None:
    """/t/<code>/auction/order: an owner's or manager's own link."""
    from fastapi import HTTPException
    from fastapi.concurrency import run_in_threadpool

    @app.post("/t/{c}/auction/order")
    async def staff_order_post(c: str, req: Request) -> dict[str, Any]:
        snap, p = await run_in_threadpool(me, c)
        if not can_edit(get_j(), p):
            raise HTTPException(404)
        form = {k: str(v) for k, v in (await req.form()).items()}
        return await run_in_threadpool(_save, get_j(), snap, form, p.name)
