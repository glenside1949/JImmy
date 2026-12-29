"""In stock, Pending, Sold: the car's Kintone Status, set in Jimmy, and the weekly follow-up on every pending or sold
car (Marc, Dec 22).

Why: Kintone has the three statuses, but Jimmy only read them. Ben couldn't find how to mark a car sold, so he typed
"SOLD ReTail" as its location and the car stayed in stock. Marc: "It should be at the top of the car page with notes
below it" and "anything flagged as pending [or] sold should be on a list and be followed up on weekly" (by Rob).

The status box (top of the car page)
* Everyone on the team sees it. Owners and Managers change it (Marc's answer on Dec 22); vendors never see it.
* It is Kintone's own Status: Jimmy writes it straight to the car's record, before anything else, so the two can't
  disagree. If Kintone refuses, nothing changes and the message says so. Nothing is written in read-only mode.
* Sold needs a sold date and a sold amount, for everyone, owners included; without both the car can only be Pending
  (Marc, Dec 22). A pop-up says which one is missing and offers Pending; set_status refuses it too. Neither is ever
  filled in for the person. Status, Sold Date and Sold Price (the price before auction fees; Net Sold For is worked out
  by Kintone) go to Kintone in one write. The Titles page finds sold cars by the date. It also asks how it was sold. A sold car leaves Kintone's open list, so it also leaves the board, the run list
  and vendors' lists; its open driver moves are cancelled. It stays on the Pending & sold list, which can put it back.
* "Sold", "pending" or "voided" typed as a location is refused and points here (fixloc.py).

Voided (Marc, Dec 22: "This means ... our purchase was undone")
* The fourth status. The car leaves the same places a sold one does, but it is never a sale: it isn't in the sold
  numbers, on Titles, or due on the weekly list. Its page stays, view only, and says Voided (soldcar.py). Search finds
  it, and the Pending & sold page has a Voided view.
* It is a Kintone Status choice too, so nothing is deleted there. Deleting the record loses it for good.
* stop_work() drops what was still waiting about the car: driver moves, held notices, texts waiting for the morning and
  unanswered step questions. Nothing is sent. Teammates' own asks stay open, since they are often about the undone
  purchase itself. A car voided in Kintone gets the same on the next hourly run (sweep).
* A floor plan still on the NextGear report stays on its pay-off list, marked voided, until NextGear drops it.

The Pending & sold list (Office > Pending & sold)
* On it: every PENDING car, and every sold car that still has money owed or no title. The cars, money and titles come
  from the Titles page's rows (titles.rows), which already joins Kintone and Deal Jacket Closing: nobody types
  anything twice. A sold car comes off by itself once it's owed $0 and we have its title. A car marked sold in Jimmy
  whose money Jimmy can't see (a retail sale) stays until someone closes it by hand.
* Jimmy can't stop someone setting SOLD in Kintone itself without a date or amount. Since RULE_FROM those cars are on
  the list too, due right away, tagged with what's missing.
* Each car is due 7 days after its last follow-up; before the first one, 7 days after it was marked or sold. A car
  with no date is due now.
* A follow-up is a short note. It's saved in the car's Team notes too. Several cars can be ticked at once.
* The cars due are ONE item on the list of whoever has the "Pending & Sold" role on People; with nobody in that role,
  an Owner named Rob, else the escalation owner (the same rule as pulled.py). No texts of its own.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select

from .db import _row, metadata
from .models import IN_STOCK, LOC_AUCTION, NO_STATUS, PENDING, SOLD, VOIDED, Car, is_void
from .util import fmt_date, local

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot

TITLE = "Pending & sold"
PATH = "/dashboard/pendingsold"
ROLE = "Pending & Sold"
EVERY_DAYS = 7
RULE_FROM = date(2026, 12, 22)  # Marc's rule: Sold needs a date and an amount. Older sales aren't chased for them.
MAX_NOTE = 1000
MAX_BULK = 300
LABELS = {IN_STOCK: "In stock", PENDING: "Pending", SOLD: "Sold", VOIDED: "Voided"}
HOW = ("Auction", "Retail", "Other")

log = Table(
    "sold_followups",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("vin", String(32), index=True),
    Column("car_id", String(64), index=True),
    Column("stock", String(64)),
    Column("ymm", String(200)),
    Column("kind", String(12)),  # status / note / closed / reopened
    Column("status", String(20)),  # the Kintone Status set (kind = status)
    Column("sold_date", String(10)),
    Column("sold_price", Float),
    Column("how", String(20)),  # Auction / Retail / Other
    Column("note", Text),
    Column("by", String(200)),
)


# ---- who ---------------------------------------------------------------------------------------
def can_set(j: "Jimmy", p: Any) -> bool:
    """Owners and Managers (and whoever covers for one) change a car's status."""
    from . import search
    return p is not None and getattr(p, "kind", "") == "team" and search.can_edit(j, p)


def handles(j: "Jimmy", p: Any) -> bool:
    from . import roles
    return roles.has(j, p, ROLE)


def can_see(j: "Jimmy", p: Any) -> bool:
    from . import roles
    return p is not None and (handles(j, p) or can_set(j, p) or roles.has(j, p, "Billing"))


def followers(j: "Jimmy", snap: "Snapshot") -> list["Person"]:
    """Who follows up each week: the role on People, else an Owner named Rob, else the escalation owner."""
    from . import pulled
    out = [p for p in snap.team if handles(j, p)]
    if out:
        return out
    p = pulled.decider(j, snap)
    return [p] if p is not None else []


# ---- setting the status --------------------------------------------------------------------------
def _store(j: "Jimmy") -> Any:
    """The Kintone client under Jimmy's wrappers. The status is Kintone's own field, so it must never be kept
    only in Jimmy, which is what lean.py does with fields that aren't switched on."""
    k = j.k
    while k is not None and not hasattr(type(k), "set_status"):
        k = vars(k).get("inner") or vars(k).get("cars")
    return k


def looks_like_status(text: str) -> bool:
    """'SOLD ReTail', 'pending' ... typed where a place belongs."""
    return re.search(r"\b(sold|pending|sale pending|void|voided)\b", text or "", re.I) is not None


NOT_A_PLACE = ("That's a status, not a place, so the location wasn't changed. To mark the car Pending, Sold or Voided, use "
               "Status at the top of the car page (owners and managers).")


def _add(j: "Jimmy", kind: str, by: str, *, vin: str, car_id: str = "", stock: str = "", ymm: str = "", **more: Any) -> None:
    with j.db.engine.begin() as c:
        c.execute(insert(log).values(ts=j.now(), kind=kind, by=by, vin=vin, car_id=car_id, stock=stock, ymm=ymm, **more))


def _amount(text: str) -> float | None:
    """'$12,500' -> 12500.0; None when it isn't an amount over zero."""
    t = re.sub(r"[$,\s]", "", text or "")
    return (float(t) or None) if re.fullmatch(r"\d{1,7}(\.\d{1,2})?", t) else None


def set_status(j: "Jimmy", p: "Person", *, car_id: str, vin: str, stock: str, ymm: str, old: str, new: str,
               sold_date: str = "", sold_price: str = "", how: str = "", note: str = "", came_back: bool = False,
               by_file: bool = False, sold_to: str = "") -> tuple[bool, str]:
    """Write the status to Kintone, then log it. Returns (saved?, message). came_back: an undone sale (cameback.py),
    so the old sold date and price are cleared whoever put them there. by_file: Manheim's Sales file says so (marksold.py),
    not a person; it may also fill in what's missing on a car that is already Sold."""
    from .titles import _vin
    if not by_file and not can_set(j, p):
        return False, "Only owners and managers can change a car's status."
    if new not in LABELS:
        return False, "Pick In stock, Pending, Sold or Voided."
    if new == old and not by_file:
        return False, f"Stock {stock} is already {LABELS[new]}."
    if j.cfg.read_only:
        return False, "Not saved: Jimmy is in read-only mode, so it can't change Kintone."
    if not car_id:
        return False, "Not saved: Jimmy can't tell which Kintone record this is. Change it in Kintone."
    when: date | None = None
    price: float | None = None
    if new == SOLD:
        try:
            when = date.fromisoformat((sold_date or "").strip())
        except ValueError:
            when = None
        price = _amount(sold_price)
        missing = " and ".join(x for x, ok in (("the sold date", when), ("the sold amount", price)) if not ok)
        if when is None or price is None:
            return False, (f"Not marked sold: it's missing {missing}. " + (
                "It stays" if old == PENDING else "You have to put it as") + " Pending until you get the sold date and amount.")
        if when > j.today():
            return False, "Not saved: the date sold can't be in the future."
        if how not in HOW:
            return False, "Not saved: pick how it was sold."
    note = (note or "").strip()[:MAX_NOTE]
    # not sold after all: clear the date and price only when Jimmy put them there (Kintone keeps old ones on purpose)
    mine = next((r for r in reversed(history(j).get(_vin(vin), [])) if r["kind"] == "status"), None)
    clear = came_back or (old == SOLD and mine is not None and mine["status"] == SOLD)
    kept = ""
    try:
        try:
            _store(j).set_status(car_id, new, when, price, clear_sale=clear, **({"sold_to": sold_to} if sold_to else {}))
        except Exception as e:  # noqa: BLE001  (the car is back either way: the status alone, and say what's left)
            if not came_back:
                raise
            _store(j).set_status(car_id, new)
            kept = " Kintone wouldn't clear its old sold date and price, so clear those there by hand."
            j.db.log("car_sale_not_cleared", car_id=car_id, actor=p.name, person=p.name, error=str(e)[:300])
    except Exception as e:  # noqa: BLE001  (Kintone's own words; nothing was changed)
        j.db.log("car_status_failed", car_id=car_id, actor=p.name, person=p.name, new=new, error=str(e)[:300])
        return False, f"Not saved, Kintone refused it: {str(e)[:160]}"
    j.db.log("field_change", car_id=car_id, actor=p.name, record="car", field="status", old=old, new=new,
             reason="status box", how=how, sold_date=when.isoformat() if when else "", note=note)
    _add(j, "status", p.name, vin=_vin(vin), car_id=car_id, stock=stock, ymm=ymm, status=new, how=how if new == SOLD else "",
         sold_date=when.isoformat() if when else "", sold_price=price, note=note)
    if note:
        _team_note(j, car_id, p.name, f"{LABELS[new]}: {note}")
    if new == VOIDED:
        stop_work(j, car_id)
    for x in j.db.jobs(car_id=car_id) if new in (PENDING, SOLD) else []:
        if new == SOLD or x["kind"] == "auction_run":
            j.db.update_job(x["id"], status="cancelled")
            j.db.log("transport_job_cancelled", car_id=car_id, job_id=x["id"], reason=f"car {LABELS[new].lower()}")
    said = {IN_STOCK: "It's back in stock, in Jimmy and Kintone.",
            PENDING: "Kintone is updated. It left the recon board and is on the Pending & sold list for the weekly follow-up.",
            SOLD: "Kintone is updated. It left the board and stays on the Pending & sold list until it's paid and the title is in.",
            VOIDED: "Kintone is updated. It left the board, the run list and everyone's lists, and it doesn't count as sold. "
                    "If it was floored, check that NextGear voided it too."}
    if came_back:
        return True, f"Stock {stock} is back in stock, here and in Kintone.{kept}"
    return True, f"Stock {stock} is now {LABELS[new]}. {said[new]}{kept}"


def stop_work(j: "Jimmy", car_id: str) -> int:
    """Drop what Jimmy still had waiting about a voided car, without telling anyone. A message about other cars too
    is left alone. Returns how many things were dropped."""
    n = 0
    for x in j.db.jobs(car_id=car_id):
        j.db.update_job(x["id"], status="cancelled")
        j.db.log("transport_job_cancelled", car_id=car_id, job_id=x["id"], reason="car voided")
        n += 1
    held = [m["id"] for m in j.db.held() if (m["car_ids"] or []) == [car_id]]
    j.db.release(held)
    queued = [m["id"] for m in j.db.queued() if (m["car_ids"] or []) == [car_id]]
    j.db.release(queued)
    n += len(held) + len(queued)
    for a in j.db.open_asks():
        if a["car_id"] == car_id and a["step_id"]:
            j.db.close_asks(a["person"], a["step_id"], status="car voided")
            n += 1
    if n:
        j.db.log("car_voided_work_stopped", car_id=car_id, dropped=n)
    return n


def voided(j: "Jimmy") -> dict[str, dict]:
    """VIN -> every car whose purchase was undone: Kintone's list, and the ones voided here when it can't be read."""
    from .speed import memo
    from .titles import _vin
    raw = getattr(j, "kintone_raw", None)

    def read() -> dict[str, dict]:
        out: dict[str, dict] = {}
        try:
            for r in raw.voided_records() if hasattr(raw, "voided_records") else []:
                out[_vin(r["vin"]) or r["car_id"]] = {**r, "ymm": " ".join(x for x in (r["year"], r["make"], r["model"]) if x)}
        except Exception as e:  # noqa: BLE001  (the pages still work from Jimmy's own log)
            j.db.log("voided_read_failed", error=f"{e.__class__.__name__}: {e}"[:300])
        for vin, evs in history(j).items():
            last = next((e for e in reversed(evs) if e["kind"] == "status"), None)
            if last is not None and last["status"] == VOIDED:
                out.setdefault(vin, {"vin": vin, "car_id": last["car_id"], "stock": last["stock"], "ymm": last["ymm"]})
                out[vin]["marked"] = last
        return out
    return memo("voided_cars", read)


def sweep(j: "Jimmy", snap: "Snapshot") -> None:
    """Hourly: cars voided in Kintone itself stop too (engine.run, before anything is sent)."""
    void = {r["car_id"] for r in voided(j).values()} - {c.id for c in snap.cars}
    if void:
        waiting = {x["car_id"] for x in j.db.jobs()} | {a["car_id"] for a in j.db.open_asks()}
        waiting |= {i for m in j.db.held() + j.db.queued() for i in m["car_ids"] or []}
        for car_id in sorted(void & waiting):
            stop_work(j, car_id)


def _team_note(j: "Jimmy", car_id: str, by: str, text: str) -> None:
    from . import teamasks
    if car_id:
        cid = teamasks._ins(j, teamasks.comments, car_id=car_id, author=by, body=text)
        j.db.log("comment_posted", car_id=car_id, person=by, actor=by, comment_id=cid, body=text, mentions=[])


def car_act(j: "Jimmy", car: Car, p: "Person", form: dict[str, str]) -> str:
    """The status box on the car page."""
    new = form.get("status", "")
    ok, msg = set_status(j, p, car_id=car.id, vin=car.vin, stock=car.stock,
                         ymm=" ".join(x for x in (car.year, car.make, car.model) if x), old=car.status, new=new,
                         sold_date=form.get("sold_date", ""), sold_price=form.get("sold_price", ""), how=form.get("how", ""), note=form.get("note", ""))
    if ok:
        n = len(car.open_steps())
        if new in (SOLD, VOIDED) and n:
            msg += f" It still had {n} open recon step{'s' if n != 1 else ''}: tell the vendor if one has the car."
        car.status = new
    return msg


# ---- the box on the car page ---------------------------------------------------------------------
CSS = """.stbox .seg{display:flex;gap:8px;flex-wrap:wrap}.stbox .seg>*{flex:1 1 96px;text-align:center;box-sizing:border-box;margin:0}
.stbox .seg span,.stbox .seg button,.stbox .seg label{display:block;font-size:16px;font-weight:700;padding:11px 8px;border-radius:8px;
border:1.5px solid #c9cdd3;background:#fff;color:#33373d;cursor:pointer}.stbox .seg button{width:100%}
.stbox .seg span{cursor:default}.stbox .seg span.off{color:#80868e;font-weight:500}
.stbox .on-in{background:#2e7d32!important;border-color:#2e7d32!important;color:#fff!important}
.stbox .on-pe{background:#a15c00!important;border-color:#a15c00!important;color:#fff!important}
.stbox .on-so{background:#33373d!important;border-color:#33373d!important;color:#fff!important}
.stbox .on-vo{background:#6b7280!important;border-color:#6b7280!important;color:#fff!important}
.stbox{position:relative}.stbox #stback,.stbox #stsold,.stbox #stvoid{position:absolute;width:1px;height:1px;min-height:0;margin:0;padding:0;opacity:0;pointer-events:none}.stbox .soldf,.stbox .voidf,.stbox .backf{display:none;margin-top:12px;border-top:1px solid #e3e6ea;padding-top:10px}
.stbox #stsold:checked~.soldf,.stbox:has(#stvoid:checked) .voidf,.stbox:has(#stback:checked) .backf,.stbox .backf:target{display:block}
.stbox #stback:checked~.seg label[for=stback]{outline:3px solid #2e7d32}.stbox #stback:focus-visible~.seg label[for=stback]{outline:3px solid #1a73e8}
.stbox .backf h3{margin:0 0 4px;font-size:17px}.stbox .backf .lnk{background:none;border:0;padding:0;margin:0;width:auto;color:#1a4fb5;text-decoration:underline;font:inherit;cursor:pointer}
.stbox #stsold:checked~.seg label[for=stsold],.stbox #stvoid:checked~.seg label[for=stvoid]{outline:3px solid #33373d}
.stbox #stsold:focus-visible~.seg label[for=stsold],.stbox #stvoid:focus-visible~.seg label[for=stvoid]{outline:3px solid #1a73e8}
.stbox .hint{font-size:13px;color:#555;margin:8px 0 0}"""
_ON = {IN_STOCK: "on-in", PENDING: "on-pe", SOLD: "on-so", VOIDED: "on-vo"}


POPUP = """<dialog id=soldno aria-labelledby=soldnot style="max-width:340px;border:0;border-radius:14px;padding:18px;box-shadow:0 8px 40px rgba(0,0,0,.35)">
<h3 id=soldnot style="margin:0 0 6px">Not marked sold</h3><p style="margin:0 0 8px">You have to put it as Pending until you get the
sold date and amount.</p><p style="margin:0 0 12px">Still missing: <b class=what></b></p><button type=button class=pend style="width:100%;margin:0 0 8px">Mark it Pending instead</button>
<button type=button class=back style="width:100%;margin:0;background:#fff;color:#33373d;border:1.5px solid #c9cdd3">Go back and fill it in</button></dialog>
<script>(function(){var d=document.getElementById('soldno'),f=null,first=null;
document.addEventListener('click',function(e){var b=e.target.closest&&e.target.closest('.marksold');if(!b)return;
f=b.form;var m=[],a=f.elements.sold_price;first=null;
if(!f.elements.sold_date.value){m.push('the sold date');first=f.elements.sold_date}
if(!(parseFloat(a.value.replace(/[$,\\s]/g,''))>0)){m.push('the sold amount');first=first||a}
if(!m.length)return;e.preventDefault();var p=f.querySelector('button[value=PENDING]');
d.querySelector('.what').textContent=m.join(' and ');d.querySelector('.pend').hidden=!p;
d.showModal()});
d.querySelector('.pend').onclick=function(){d.close();f.querySelector('button[value=PENDING]').click()};
d.querySelector('.back').onclick=function(){d.close();if(first)first.focus()}})()</script>"""
# first submit button in the form, so Enter in a box means Sold (and its checks), never the Pending button
ENTER = f"<button class=marksold name=status value='{SOLD}' style='display:none' tabindex=-1 aria-hidden=true></button>"


def _sold_fields(j: "Jimmy") -> str:
    today = j.today().isoformat()
    opts = "".join(f"<option>{h}</option>" for h in HOW)
    return (f"<label>Sold date</label><input type=date name=sold_date max='{today}'>"
            "<label>Sold amount</label><input type=text name=sold_price inputmode=decimal autocomplete=off placeholder='$ before auction fees'>"
            f"<label>How was it sold?</label><select name=how required><option value=''>Pick one</option>{opts}</select>"
            "<label>Note (optional)</label><input name=note maxlength=500 placeholder='Buyer, paperwork still needed'>")


def car_box(j: "Jimmy", car: Car, base: str, viewer: Any, me: str) -> str:
    """Status, first thing on the car page. Vendors never see it."""
    if viewer is not None and getattr(viewer, "kind", "") == "vendor":
        return ""
    cur = VOIDED if is_void(car.status) else (car.status or IN_STOCK).upper()
    edit = can_set(j, viewer) and bool(me)
    seg = []
    for s in (IN_STOCK, PENDING, SOLD, VOIDED):
        if s == cur:
            seg.append(f"<span class={_ON[s]} aria-current=true>{LABELS[s]}</span>")
        elif not edit:
            seg.append(f"<span class=off>{LABELS[s]}</span>")
        elif s == IN_STOCK and cur in (SOLD, NO_STATUS):  # an undone sale: one form does the rest (cameback.py)
            seg.append(f"<label for=stback>{LABELS[s]}</label>")
        elif s == SOLD:
            seg.append(f"<label for=stsold>{LABELS[s]}</label>")
        elif s == VOIDED:
            seg.append(f"<label for=stvoid>{LABELS[s]}</label>")
        else:
            seg.append(f"<button name=status value='{s}' formnovalidate>{LABELS[s]}</button>")
    hint = ("Tap to change it. Kintone changes too." if edit else
            "Only owners and managers can change it." if viewer is not None else
            "Owners and managers: open this car from your Jimmy list to change it.")
    if cur == PENDING:
        hint = f"Pending = sold, waiting on payment. {hint}"
    if cur == VOIDED:
        hint = f"Voided = our purchase was undone, so it isn't ours and isn't a sale. {hint}"
    if cur == NO_STATUS:
        hint = ("<b>Status is blank in Kintone</b>, so this car isn't in stock and isn't on the board, the run list or anyone's list. " + (
            "Did it come back to us? Tap In stock and fill in the form." if edit else hint))
    sold = ("<div class=soldf>" + _sold_fields(j) + f"<button class='go marksold' name=status value='{SOLD}'>Mark it sold</button>"
            "<p class=hint>No sold date or amount yet? Mark it Pending. A sold car leaves the board, the run list and vendors' lists. It stays on Pending &amp; sold "
            "until it's paid and the title is in.</p></div>") if edit and cur != SOLD else ""
    # its own form, so Enter in the note never runs the Sold check
    void = (f"<form method=post action='{base}/act' class=voidf><input type=hidden name=me value='{escape(me)}'>"
            f"<input type=hidden name=action value=car_status><input type=hidden name=status value='{VOIDED}'>"
            "<label>What happened? (optional)</label><input name=note maxlength=500 placeholder='Arbitrated back to the seller, void on NextGear'>"
            "<button class=go>Mark it voided</button><p class=hint>Voided means our purchase was undone. The car leaves the board, "
            "the run list and everyone's lists, and doesn't count as sold. Its page and history stay, and you can put it back.</p></form>"
            ) if edit and cur != VOIDED else ""
    from . import cameback
    back = cameback.form_html(j, car, base, me) if edit and cur in (SOLD, NO_STATUS) else ""
    one = "onchange=\"var o=document.getElementById('{}');if(this.checked&&o)o.checked=false\""
    form = (f"<form method=post action='{base}/act'><input type=hidden name=me value='{escape(me)}'>"
            f"<input type=hidden name=action value=car_status>{ENTER if sold else ''}"
            f"{f"<input type=checkbox id=stsold aria-label=Sold {one.format('stvoid')}>" if sold else ''}"
            f"{f"<input type=checkbox id=stvoid aria-label=Voided {one.format('stback' if back else 'stsold')}>" if void else ''}"
            f"{f"<input type=checkbox id=stback aria-label='Came back' {one.format('stvoid')}>" if back else ''}<div class=seg>{''.join(seg)}</div>{sold}</form>{void}{back}"
            if edit else f"<div class=seg>{''.join(seg)}</div>")
    return f"<style>{CSS}</style><h2 id=status>Status</h2><div class='card stbox'>{form}<p class=hint>{hint}</p>{cameback.line(j, car) if cur == IN_STOCK else ''}</div>{POPUP if sold else ''}"


# ---- the list --------------------------------------------------------------------------------------
def history(j: "Jimmy") -> dict[str, list[dict]]:
    """VIN -> everything logged about it here, oldest first."""
    out: dict[str, list[dict]] = {}
    with j.db.engine.connect() as c:
        for r in c.execute(select(log).order_by(log.c.id)):
            out.setdefault(r.vin, []).append(_row(r))
    return out


def rows(j: "Jimmy", snap: "Snapshot") -> tuple[list[dict], str]:
    """Every pending or sold car that isn't finished, plus the ones closed by hand (open=False). Second value: why
    sold cars couldn't be read from Kintone, or ''."""
    from .speed import memo
    return memo(("pendingsold", id(snap)), lambda: (_rows(j, snap), snap))[0]


def _rows(j: "Jimmy", snap: "Snapshot") -> tuple[list[dict], str]:
    from . import titles
    base, problem = titles.rows(j, snap)
    undated, trouble = _undated(j)
    problem = problem or trouble
    hist, today, out, seen = history(j), j.today(), [], set()
    for t in base:
        seen.add(t["vin"])
        status = PENDING if t["kstatus"] == PENDING else SOLD if t["sold"] else ""
        if not status:
            continue
        day = titles.carmoney._day(t["vals"].get("sold_date"))
        no_amount = t["deal"] is None and not float(t["vals"].get("net_sold") or 0) and day is not None and day >= RULE_FROM
        out.append(_one(j, hist.get(t["vin"], []), today, vin=t["vin"], car_id=t["car_id"], stock=t["stock"], status=status,
                        ymm=" ".join(x for x in (t["year"], t["make"], t["vals"].get("model")) if x), sold_on=day,
                        owed=t["owed"], has=t["has"], car=t["car"], in_kintone=t["kstatus"], no_date=False, no_amount=no_amount))
    for u in undated:
        vin = titles._vin(u["vin"])
        if vin and vin not in seen:
            seen.add(vin)
            out.append(_one(j, hist.get(vin, []), today, vin=vin, car_id=u["car_id"], stock=u["stock"], status=SOLD,
                            ymm=" ".join(x for x in (u["year"], u["make"], u["model"]) if x), sold_on=None, owed=None,
                            has=False, car=None, in_kintone=SOLD, no_date=True, no_amount=False))
    for vin, evs in hist.items():  # marked sold in Jimmy, but Kintone's sold list didn't have it (or couldn't be read)
        last = next((e for e in reversed(evs) if e["kind"] == "status"), None)
        if vin in seen or last is None or last["status"] != SOLD:
            continue
        out.append(_one(j, evs, today, vin=vin, car_id=last["car_id"], stock=last["stock"], status=SOLD, ymm=last["ymm"],
                        sold_on=titles.carmoney._day(last["sold_date"]), owed=None, has=False, car=None, in_kintone=SOLD,
                        no_date=False, no_amount=False))
    out = [r for r in out if r["open"] or r["closed"]]
    out.sort(key=lambda r: (not r["due"], r["due_on"] or date.min, r["stock"]))
    return out, problem


def _undated(j: "Jimmy") -> tuple[list[dict], str]:
    """(cars set to SOLD in Kintone with no Sold Date, why they couldn't be read)."""
    from . import titles
    raw = getattr(j, "kintone_raw", None)
    if raw is None or not hasattr(raw, "sold_undated"):
        return [], ""
    try:
        return raw.sold_undated(max(RULE_FROM, j.today() - timedelta(days=titles.SOLD_DAYS))), ""
    except Exception as e:  # noqa: BLE001  (the rest of the list still works)
        return [], f"{e.__class__.__name__}: {e}"[:300]


def _one(j: "Jimmy", evs: list[dict], today: date, **r: Any) -> dict:
    marked = next((e for e in reversed(evs) if e["kind"] == "status"), None)
    if marked is not None and marked["status"] != r["status"]:
        marked = None  # changed in Kintone since
    touched = next((e for e in reversed(evs) if e["kind"] in ("note", "reopened")), None)
    ended = next((e for e in reversed(evs) if e["kind"] in ("closed", "reopened", "status")), None)
    if marked is not None and marked["sold_price"]:
        r["no_amount"] = False
    waits = [w for w, no in (("sold date", r["no_date"]), ("sold amount", r["no_amount"])) if no and r["status"] == SOLD]
    missing = bool(waits)
    if r["status"] == PENDING:
        waits.append("payment")
    elif r["owed"] is None:
        if marked is not None:
            waits.append("proof it's paid")
    elif r["owed"] > 0.004:
        waits.append("money owed")
    if not r["has"]:
        waits.append("title")
    closed = r["status"] == SOLD and ended is not None and ended["kind"] == "closed"
    start = max([local(j.cfg, e["ts"]).date() for e in (marked, touched) if e is not None], default=None if missing else r["sold_on"])
    due_on = start + timedelta(days=EVERY_DAYS) if start else None
    is_open = bool(waits) and not closed
    return {**r, "waits": waits, "closed": ended if closed and waits else None, "open": is_open, "due_on": due_on,
            "due": is_open and (due_on is None or due_on <= today), "last": touched, "marked": marked}


def follow_up(j: "Jimmy", snap: "Snapshot", p: "Person", vins: list[str], note: str) -> str:
    if not can_see(j, p):
        return "Only owners, managers, Billing and the Pending & Sold role can do this."
    note = (note or "").strip()[:MAX_NOTE]
    if not note:
        return "Not saved: type what you found out."
    by = {r["vin"]: r for r in rows(j, snap)[0] if r["open"]}
    picked = [by[v] for v in dict.fromkeys(vins[:MAX_BULK]) if v in by]
    if not picked:
        return "Tick at least one car first."
    for r in picked:
        _add(j, "note", p.name, vin=r["vin"], car_id=r["car_id"], stock=r["stock"], ymm=r["ymm"], status=r["status"], note=note)
        _team_note(j, r["car_id"], p.name, f"{LABELS[r['status']]} follow-up: {note}")
    j.db.log("pendingsold_followed", person=p.name, actor=p.name, cars=[r["stock"] for r in picked], note=note)
    who = f"stock {picked[0]['stock']}" if len(picked) == 1 else f"{len(picked)} cars"
    return f"Saved for {who}. Next follow-up {fmt_date(j.today() + timedelta(days=EVERY_DAYS))}."


def close(j: "Jimmy", snap: "Snapshot", p: "Person", vin: str, note: str, reopen: bool = False) -> str:
    if not can_see(j, p):
        return "Only owners, managers, Billing and the Pending & Sold role can do this."
    r = next((r for r in rows(j, snap)[0] if r["vin"] == vin), None)
    if r is None:
        return "That car isn't on this list any more."
    note = (note or "").strip()[:MAX_NOTE]
    if r["status"] == PENDING:
        return "A pending car comes off when it's marked Sold or In stock."
    if not reopen and not note:
        return "Not saved: say why it's finished (paid by, where the paperwork is)."
    _add(j, "reopened" if reopen else "closed", p.name, vin=vin, car_id=r["car_id"], stock=r["stock"], ymm=r["ymm"],
         status=SOLD, note=note)
    j.db.log("pendingsold_reopened" if reopen else "pendingsold_closed", car_id=r["car_id"] or None, person=p.name,
             actor=p.name, stock=r["stock"], note=note)
    if not reopen:
        _team_note(j, r["car_id"], p.name, f"Sale finished: {note}")
    return f"Stock {r['stock']} is back on the list." if reopen else f"Stock {r['stock']} is finished and off the list."


def tasks(j: "Jimmy", snap: "Snapshot", p: "Person") -> list:
    """One item for all the cars due this week."""
    if p.name not in {x.name for x in followers(j, snap)}:
        return []
    from . import todo
    due = [r for r in rows(j, snap)[0] if r["due"]]
    if not due:
        return []
    n = len(due)
    few = ", ".join(r["stock"] for r in due[:5]) + (f" and {n - 5} more" if n > 5 else "")
    return [todo.Task("pendingsold:due", TITLE, f"Follow up on {n} pending or sold car{'s' if n != 1 else ''}",
                      f"{few}. Find out what each one is waiting on and add a note. Each car comes back in a week until "
                      "it's paid and the title is in.", [("open", "Open the list")], href=PATH)]


# ---- the page --------------------------------------------------------------------------------------
PAGE_CSS = """.ps .bk{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0}
.ps .bk a{background:#fff;border:1.5px solid #dfe2e6;border-radius:12px;padding:12px 14px;text-decoration:none;color:#1f2328}
.ps .bk a b{display:block;font-size:28px;line-height:1.1}.ps .bk a.on{box-shadow:0 0 0 2px #33373d}.ps .bk a.r b{color:#c62828}
.ps .pc{background:#fff;border:1px solid #e1e4e8;border-radius:10px;padding:12px 14px;margin:8px 0;overflow-wrap:anywhere}
.ps .pc .h{display:flex;gap:10px;align-items:flex-start}.ps .pc .h input{width:22px;height:22px;flex:none;margin:2px 0 0}
.ps .tag{display:inline-block;border-radius:12px;padding:2px 9px;font-size:12px;font-weight:700;background:#eef0f2;color:#33373d;margin:0 4px 2px 0}
.ps .tag.w{background:#fff4e5;color:#8a5a00}.ps .tag.r{background:#fdecea;color:#b3261e}
.ps .pc .m{font-size:14px;color:#555;margin-top:4px}.ps details{margin-top:8px}.ps summary{cursor:pointer;font-size:14px;color:#33373d;font-weight:600}
.ps details input,.ps details select{font-size:16px;padding:8px;width:100%;box-sizing:border-box}
.ps .bulk{position:sticky;bottom:0;background:#fff;border:1px solid #c9cdd3;border-radius:10px;padding:10px 12px;margin-top:12px;display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.ps .bulk input[name=note]{flex:1 1 220px;font-size:16px;padding:9px}"""
VIEWS = (("due", "Due now"), ("all", "All not finished"), ("pending", "Pending"), ("sold", "Sold"), ("closed", "Closed by hand"),
         ("voided", "Voided"))


def _in(r: dict, show: str) -> bool:
    return {"due": r["due"], "all": r["open"], "pending": r["open"] and r["status"] == PENDING,
            "sold": r["open"] and r["status"] == SOLD, "closed": r["closed"] is not None}[show]


def _void_card(j: "Jimmy", r: dict) -> str:
    from . import soldcar
    m = r.get("marked")
    said = (f"Marked by {escape(m['by'])} {fmt_date(local(j.cfg, m['ts']).date())}" + (f": {escape(m['note'])}" if m["note"] else "")
            if m else "Marked in Kintone")
    return (f"<div class=pc><a href='/dashboard{escape(soldcar.path(j.cfg, r['vin'], r['stock']), quote=True)}'><b>{escape(r['stock'] or r['vin'][-6:])}</b> "
            f"{escape(r['ymm'])}</a><div style='margin-top:4px'><span class=tag>Voided</span></div><div class=m>{said}</div></div>")


def _card(j: "Jimmy", r: dict, show: str, money: bool, edit: bool) -> str:
    from . import carpage, soldcar
    e = r["last"] or None
    name = f"<b>{escape(r['stock'] or r['vin'][-6:])}</b> {escape(r['ymm'])}"
    if r["car"] is not None:
        name = f"<a href='/dashboard{escape(carpage.path(j.cfg, r['car']), quote=True)}'>{name}</a>"
    elif r["vin"]:  # sold: its page is still there (soldcar.py)
        name = f"<a href='/dashboard{escape(soldcar.path(j.cfg, r['vin'], r['stock']), quote=True)}'>{name}</a>"
    tags = f"<span class='tag'>{LABELS[r['status']]}</span>"
    for w in r["waits"]:
        text = {"title": "No title", "sold date": "Missing sold date", "sold amount": "Missing sold amount", "payment": "Waiting on payment", "proof it's paid": "No proof it's paid",
                "money owed": f"Owed ${r['owed']:,.2f}" if money and r["owed"] else "Money owed"}[w]
        tags += f"<span class='tag {'r' if w in ('sold date', 'sold amount') else 'w'}'>{escape(text)}</span>"
    if r["status"] == SOLD and r["in_kintone"] == IN_STOCK:
        tags += "<span class='tag r'>Kintone still says In stock</span>"
    bits = []
    if r["sold_on"]:
        bits.append(f"Sold {fmt_date(r['sold_on'])}, {(j.today() - r['sold_on']).days} days ago")
    gaps = [w for w in r["waits"] if w in ("sold date", "sold amount")]
    if gaps:
        bits.append(f"Marked Sold in Kintone without the {' or the '.join(gaps)}: fill it in on the car's Kintone record")
    m = r["marked"]
    if m:
        amt = f" for ${m['sold_price']:,.2f}" if money and m["sold_price"] else ""
        bits.append(f"{('Sold ' + m['how'].lower() + amt + ', marked') if m['how'] else 'Marked ' + LABELS[m['status']].lower()} "
                    f"by {escape(m['by'])} {fmt_date(local(j.cfg, m['ts']).date())}" + (f": {escape(m['note'])}" if m["note"] else ""))
    if e:
        bits.append(f"Last follow-up {fmt_date(local(j.cfg, e['ts']).date())}, {escape(e['by'])}"
                    + (f": {escape(e['note'])}" if e["note"] else ""))
    elif r["open"]:
        bits.append("No follow-up yet")
    if r["open"] and not r["due"]:
        bits.append(f"Next follow-up {fmt_date(r['due_on'])}")
    if r["closed"]:
        c = r["closed"]
        bits.append(f"Closed by {escape(c['by'])} {fmt_date(local(j.cfg, c['ts']).date())}: {escape(c['note'] or '')}")
    hid = f"<input type=hidden name=vin value='{escape(r['vin'], quote=True)}'><input type=hidden name=show value={show}>"

    def form(inner: str) -> str:
        return f"<form method=post action='{PATH}'>{hid}{inner}</form>"
    more = ""
    if r["closed"]:
        more = form("<button name=action value=reopen>Put back on the list</button>")
    elif r["status"] == SOLD:
        more = ("<details><summary>Finished? Take it off the list</summary>" + form(
            "<label>Why it's finished</label><input name=note placeholder='Paid by check 12/28, bill of sale in the deal jacket'>"
            "<button name=action value=close>Take it off</button>") + "</details>")
    if edit and r["car_id"] and not r["closed"]:
        if r["status"] == PENDING:
            more += "<details><summary>Mark it sold</summary>" + form(
                f"<input type=hidden name=status value='{SOLD}'>" + _sold_fields(j)
                + "<button class=marksold name=action value=status>Mark it sold</button>") + "</details>"
        if r["in_kintone"] == SOLD and r["vin"]:
            more += (f"<p style='margin:8px 0 0;font-size:14px'><a href='/dashboard{escape(soldcar.path(j.cfg, r['vin'], r['stock']), quote=True)}"
                     "#cameback'>The car came back? Put it back in stock &rsaquo;</a></p>")
        elif r["in_kintone"] in (PENDING, SOLD):
            more += "<details><summary>Sale fell through? Put it back in stock</summary>" + form(
                f"<input type=hidden name=status value='{IN_STOCK}'><label>Note (optional)</label><input name=note>"
                "<button name=action value=status>Put it back in stock</button>") + "</details>"
    tick = (f"<input type=checkbox name=vins form=bulk value='{escape(r['vin'], quote=True)}' "
            f"aria-label='Tick stock {escape(r['stock'], quote=True)}'>" if r["open"] else "")
    return (f"<div class=pc><div class=h>{tick}<div>{name}<div style='margin-top:4px'>{tags}</div>"
            f"<div class=m>{'<br>'.join(bits)}</div></div></div>{more}</div>")


def render(j: "Jimmy", snap: "Snapshot", viewer: Any, flash: str = "", show: str = "due") -> str:
    from . import dealjacket, training
    from .dashboard import page
    show = show if show in dict(VIEWS) else "due"
    rs, problem = rows(j, snap)
    here = {c.id for c in snap.cars}
    gone = sorted((r for r in voided(j).values() if r["car_id"] not in here), key=lambda r: -int(r["car_id"]) if r["car_id"].isdigit() else 0)
    tiles = "".join(f"<a href='{PATH}?show={k}' class='{'on' if k == show else ''}{' r' if k == 'due' else ''}'>"
                    f"<b>{len(gone) if k == 'voided' else sum(1 for r in rs if _in(r, k))}</b>{name}</a>" for k, name in VIEWS)
    pick = [r for r in rs if show != "voided" and _in(r, show)]
    money, edit = dealjacket.can_see(j, viewer) or handles(j, viewer), can_set(j, viewer)
    cards = "".join(_void_card(j, r) for r in gone[:MAX_BULK]) if show == "voided" else "".join(_card(j, r, show, money, edit) for r in pick)
    cards = cards or (
        "<div class=pc>Nothing is due. Every pending and sold car was followed up on in the last week.</div>" if show == "due"
        else "<div class=pc>No cars here.</div>")
    bulk = (f"<form id=bulk class=bulk method=post action='{PATH}'><input type=hidden name=show value={show}>"
            "<input name=note maxlength=1000 required aria-label='What you found out' placeholder='What did you find out about the ticked cars?'>"
            "<button name=action value=followup>Save follow-up</button></form>") if any(r["open"] for r in pick) else ""
    who = ", ".join(p.name for p in followers(j, snap)) or "nobody yet"
    warn = (f"<p class='flash err'>Sold cars couldn't be read from Kintone just now, so some may be missing. "
            f"<small>{escape(problem)}</small></p>") if problem else ""
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    video = training.page_link("pendingsold")
    body = (f"<style>{PAGE_CSS}</style><div class=ps>{fl}{video}{warn}<div class=bk>{tiles}</div>"
            f"<p style='margin:4px 0;color:#555;font-size:14px'>Every pending car, and every sold car still waiting on money or a "
            f"title. <b>{escape(who)}</b> follows up on each one every week. A sold car comes off by itself when it's owed $0 "
            "and the title is in. Voided cars (our purchase was undone) are kept under Voided, with nothing to follow up.</p>"
            f"{cards}{bulk}</div>{POPUP if 'class=marksold' in cards else ''}")
    return page(TITLE, "Glenside Auto Sales · followed up every week until paid and titled", body)


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Pending & sold."""
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt

    def gate(req: Request) -> tuple:
        snap, u = need(req)
        if not (u.owner or can_see(j, u.person)):
            raise HTTPException(404)
        return snap, u

    @app.get(PATH, response_class=HTMLResponse)
    def ps_get(req: Request, msg: str = "", show: str = "due") -> str:
        snap, u = gate(req)
        return adapt(j, render(j, snap, u.person, msg, show), u, "/pendingsold")

    @app.post(PATH)
    async def ps_post(req: Request) -> Response:
        snap, u = gate(req)
        raw = await req.form()
        form = {k: str(v) for k, v in raw.items()}
        vins = [str(v) for v in raw.getlist("vins")]
        action, vin = form.get("action", ""), form.get("vin", "")
        edited(u, "pending and sold", {**form, "vins": ",".join(vins)}, req)
        if action == "followup":
            msg = follow_up(j, snap, u.person, vins, form.get("note", ""))
        elif action in ("close", "reopen"):
            msg = close(j, snap, u.person, vin, form.get("note", ""), action == "reopen")
        elif action == "status":
            r = next((r for r in rows(j, snap)[0] if r["vin"] == vin), None)
            msg = "That car isn't on this list any more." if r is None else set_status(
                j, u.person, car_id=r["car_id"], vin=vin, stock=r["stock"], ymm=r["ymm"], old=r["in_kintone"],
                new=form.get("status", ""), sold_date=form.get("sold_date", ""), sold_price=form.get("sold_price", ""), how=form.get("how", ""),
                note=form.get("note", ""))[1]
        else:
            msg = "Unknown action."
        show = form.get("show", "due")
        return go(f"{PATH}?show={quote(show if show in dict(VIEWS) else 'due')}", msg)
