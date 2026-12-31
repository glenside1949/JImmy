"""Inbox suggestions: what Jimmy does himself, and who he asks for the rest (Marc, Dec 22: "I just want it removed as
I OK'd it").

Why: Marc ticked "Remove 020702 from inventory as sold retail" and pressed Do it. Jimmy asked four people to do it
instead, and the second press asked all four again.

* A car's status is something Jimmy can change, so when someone who may change it (carstatus.can_set: Owners and
  Managers) presses Do it, Jimmy changes it, through carstatus.set_status and its rules. Sold needs the sold date, the
  amount and how it was sold: the boxes are right there, never filled in for the person except how, and Pending is
  offered. If anything is missing nothing at all runs. Voided is offered once carstatus knows it.
* For anyone else that suggestion is an ask to one owner or manager.
* An ask goes to one person: the one the suggestion names, else whoever holds the role with the fewest open asks (an
  owner last). The person can pick someone else, or everyone in the group, before pressing Do it.
* The suggestion says which it is: "Jimmy will do this" or "Jimmy will ask Eleanor".
* A suggestion runs once per email. Pressing it again says it's done.
"""
from __future__ import annotations

import re
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from . import carstatus, offlist, salecal
from .models import PENDING, SOLD, Car, Person, Snapshot
from .util import fmt_date

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

ALL = "*"  # the "all of them" choice
SOLD_RE = re.compile(r"\b(?:mark|remove|take|pull|set|change|move)\b.*\bsold\b", re.I | re.S)


def statuses() -> list[str]:
    return [s for s in (SOLD, PENDING, "VOIDED") if s in carstatus.LABELS]


def status_of(a: dict) -> str:
    """The car status a suggestion or plan step is about, or ''. Emails read before Dec 23 have no kind: 'Remove
    020702 from inventory as sold retail' still counts."""
    if a.get("kind") == "status":
        s = str(a.get("status") or "").strip().upper()
        return s if s in statuses() else ""
    if a.get("kind"):
        return ""
    return SOLD if SOLD_RE.search(str(a.get("label") or "")) else ""


def run_of(j: "Jimmy", a: dict) -> date | None:
    """The sale a "put it on this run list" step is about (textrun.py), when that's a day Jimmy can set."""
    d = _day(str(a.get("run_date") or "")) if a.get("kind") == "run_date" else None
    return d if d is not None and d >= j.today() and not salecal.bad_target(d, j) else None


def run_text(stocks: list[str], d: date) -> str:
    return f"Put {', '.join(stocks)} on the {salecal.label(d)} run list"


def cars_of(snap: Snapshot, a: dict, cars: list[Car]) -> list[Car]:
    """The cars it names, of the ones the email is about; all of them when it names none. Not cars that are off the stock
    list: Jimmy never changes their status or run date from an email."""
    named = {str(s).strip().upper() for s in a.get("stocks") or []}
    return [c for c in cars if (not named or (c.stock or "").upper() in named) and not offlist.off(c)]


# ---- who gets an ask -----------------------------------------------------------------------------
def setters(j: "Jimmy", snap: Snapshot) -> list[Person]:
    return [p for p in snap.team if p.contact_status != "Inactive" and carstatus.can_set(j, p)]


def ranked(j: "Jimmy", people: list[Person], role: str = "", me: str = "") -> list[Person]:
    """Best one first: not the person asking, not an owner, the role is their main one, fewest open asks."""
    from . import teamasks
    n: dict[str, int] = {}
    for a in teamasks.asks(j, status="open"):
        n[a["to_person"]] = n.get(a["to_person"], 0) + 1
    return sorted(people, key=lambda p: (p.name == me, p.role.lower() == "owner", p.role.lower() != role.lower(),
                                         n.get(p.name, 0), p.name))


def choices(j: "Jimmy", snap: Snapshot, a: dict, me: str = "") -> list[Person]:
    """Who a suggestion could go to, the default first."""
    from . import inbox
    if status_of(a) or a.get("kind") in ("status", "run_date"):  # "": a status Jimmy can't set yet
        return ranked(j, setters(j, snap), "Manager", me)
    out = inbox.people_for(j, snap, a.get("to_people") or [], [])
    for role in a.get("to_roles") or []:
        out += [p for p in ranked(j, inbox.people_for(j, snap, [], [role]), str(role), me) if p not in out]
    return out


# ---- changing the status ---------------------------------------------------------------------------
def from_form(form: dict[str, str], pre: str, want: str, cars: list[Car]) -> dict:
    """The status step a person confirmed, with what they typed for each car."""
    rows = []
    for c in cars:
        g = lambda k: (form.get(f"{pre}_{k}_{c.id}") or "").strip()  # noqa: E731,B023
        rows.append({"car_id": c.id, "stock": c.stock, "status": g("st") or want, "sold_date": g("date"),
                     "sold_price": g("amt"), "how": g("how")})
    return {"kind": "status", "status": want, "cars": rows, "stocks": [c.stock for c in cars],
            "text": f"Mark {', '.join(c.stock for c in cars)} {carstatus.LABELS[want]}"}


def missing(a: dict) -> str:
    """What still has to be filled in, or ''. Checked before anything runs."""
    for c in a["cars"]:
        if c["status"] not in statuses():
            return f"Nothing done yet. Pick a status for {c['stock']}."
        if c["status"] != SOLD:
            continue
        need = [w for w, ok in (("the sold date", _day(c["sold_date"])), ("the sold amount", carstatus._amount(c["sold_price"])),
                                ("how it was sold", c["how"] in carstatus.HOW)) if not ok]
        if need:
            what = ", ".join(need[:-1]) + " and " + need[-1] if len(need) > 1 else need[0]
            return f"Nothing done yet. To mark {c['stock']} Sold, fill in {what}, or pick Pending until you have them."
    return ""


def _day(s: str) -> date | None:
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def apply(j: "Jimmy", snap: Snapshot, p: Person, a: dict) -> tuple[bool, str]:
    """Change each car's status in Kintone. (all of them saved?, what happened)"""
    said, ok_all = [], True
    for c in a["cars"]:
        car = snap.car(c["car_id"])
        if car is None or car.status == c["status"]:  # done already (a second press)
            said.append(f"{c['stock']} is already {carstatus.LABELS[c['status']] if car else 'out of inventory'}")
            continue
        sold = c["status"] == SOLD
        ok, msg = carstatus.set_status(
            j, p, car_id=car.id, vin=car.vin, stock=car.stock,
            ymm=" ".join(x for x in (car.year, car.make, car.model) if x), old=car.status, new=c["status"],
            sold_date=c["sold_date"] if sold else "", sold_price=c["sold_price"] if sold else "",
            how=c["how"] if sold else "")
        if not ok:
            ok_all = False
            said.append(f"{c['stock']}: {msg}")
            continue
        car.status = c["status"]
        # not the amount: people who can't see money open emails too
        more = f" ({c['how']}, {fmt_date(date.fromisoformat(c['sold_date']))})" if sold else ""
        said.append(f"marked {c['stock']} {carstatus.LABELS[c['status']]}{more} in Jimmy and Kintone")
    return ok_all, "; ".join(said)


# ---- on the page -------------------------------------------------------------------------------------
CSS = (".ib .sg{margin:8px 0;padding:8px 10px;border:1px solid #e3e6ea;border-radius:8px}.ib .sug .sg label{margin:0}"
       ".ib .sg .who{font-size:13px;color:#555;margin:4px 0 0 24px}.ib .sg .who.me{color:#1b5e20;font-weight:600}"
       ".ib .sg select,.ib .sg input[type=date],.ib .sg input[type=text]{font:inherit;font-size:14px;padding:6px;"
       "border:1px solid #c9cdd3;border-radius:6px;max-width:100%}"
       ".ib .stc{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:8px 0 0 24px;font-size:14px}"
       ".ib .stc .need{display:flex;flex-wrap:wrap;gap:6px;align-items:center}"
       ".ib .stc .need input[type=text]{width:130px}.ib .ask4{margin:8px 0 0 24px;color:#c62828;font-size:14px}"
       "@supports selector(:has(*)){.ib .sg:not(:has(input[type=checkbox]:checked)) .stc{display:none}"
       ".ib .stc:has(select.st option:not([value=SOLD]):checked) .need{display:none}}")

# Do it with Sold picked and a box empty: say what's missing there, with Pending one tap away (the server refuses it too)
JS = """<script>(function(){document.addEventListener('click',function(e){
var b=e.target.closest&&e.target.closest('.ib button[name=action]');if(!b||(b.value!='do'&&b.value!='confirm'))return;
var old=b.form.querySelector('.ask4');if(old)old.remove();
var gs=b.form.querySelectorAll('.sg');for(var i=0;i<gs.length;i++){var g=gs[i];
if(!g.querySelector('input[type=checkbox]').checked)continue;
var cs=g.querySelectorAll('.stc');for(var k=0;k<cs.length;k++){(function(c){
var s=c.querySelector('select.st');if(s.value!='SOLD'||e.defaultPrevented)return;
var tick=b.form.elements['car_'+c.dataset.car];if(tick&&!tick.checked)return;
var m=[],f=null;function no(el,w){m.push(w);f=f||el}
var d=c.querySelector('input[type=date]'),a=c.querySelector('input[type=text]'),h=c.querySelector('select.how');
if(!d.value)no(d,'the sold date');if(!(parseFloat(a.value.replace(/[$,\\s]/g,''))>0))no(a,'the sold amount');
if(!h.value)no(h,'how it was sold');if(!m.length)return;e.preventDefault();
var p=document.createElement('p');p.className='ask4';p.setAttribute('role','alert');
p.textContent='Nothing done yet. Still missing: '+m.join(', ')+'. ';
var q=document.createElement('button');q.type='button';q.className='sec';q.textContent='Mark it Pending instead';
q.onclick=function(){s.value='PENDING';p.remove();b.click()};p.appendChild(q);c.after(p);f.focus()})(cs[k])}}})})()</script>"""


def status_html(j: "Jimmy", pre: str, want: str, cars: list[Car], text: str,
                typed: list[dict] | None = None) -> str:
    """Status, sold date, amount and how, for each car. typed: what the person already filled in."""
    had = {x["car_id"]: x for x in typed or []}
    out = []
    for c in cars:
        t = had.get(c.id, {})
        n = lambda k: f"{pre}_{k}_{escape(c.id, quote=True)}"  # noqa: E731,B023
        opts = "".join(f"<option value={s}{' selected' if s == (t.get('status') or want) else ''}>{carstatus.LABELS[s]}</option>" for s in statuses())
        guess = t.get("how") or next((h for h in carstatus.HOW if h != "Other" and re.search(rf"\b{h}\b", text, re.I)), "")
        how = "".join(f"<option{' selected' if h == guess else ''}>{h}</option>" for h in carstatus.HOW)
        stock = escape(c.stock, quote=True)
        out.append(f"<div class=stc data-car='{escape(c.id, quote=True)}'><b>{stock}</b>"
                   f"<select class=st name='{n('st')}' aria-label='Status for {stock}'>{opts}</select><span class=need>"
                   f"<input type=date name='{n('date')}' value='{escape(t.get('sold_date', ''), quote=True)}' max='{j.today().isoformat()}' aria-label='Sold date for {stock}'>"
                   f"<input type=text name='{n('amt')}' value='{escape(t.get('sold_price', ''), quote=True)}' inputmode=decimal autocomplete=off placeholder='Sold amount $' "
                   f"aria-label='Sold amount for {stock}'>"
                   f"<select class=how name='{n('how')}' aria-label='How {stock} was sold'><option value=''>How was it sold?</option>"
                   f"{how}</select></span></div>")
    return "".join(out)


def suggestion_html(j: "Jimmy", snap: Snapshot, i: int, sg: dict, cars: list[Car], viewer: Person | None,
                    due: str, names: list[str] | None = None) -> str:
    """One suggestion: the box to tick, and whether Jimmy does it or who he asks."""
    if sg.get("kind") == "cost":
        from . import costs, inboxcost
        if costs.can_edit_costs(j, viewer):
            return inboxcost.suggestion_html(i, sg, names or [])
        sg = {**inboxcost.as_ask(sg), "label": sg.get("label")}
    label = escape(sg.get("label") or sg.get("text") or "")
    box = f"<label><input type=checkbox name=s{i} value=1> {label}</label>"
    want, mine = status_of(sg), cars_of(snap, sg, cars)
    if want and mine and carstatus.can_set(j, viewer):
        text = f"{sg.get('label') or ''} {sg.get('text') or ''}"
        return (f"<div class=sg>{box}<div class='who me'>Jimmy will do this himself, in Kintone too. Nobody is asked.</div>"
                f"{status_html(j, f's{i}', want, mine, text)}</div>")
    run = run_of(j, sg)
    if run and mine and carstatus.can_set(j, viewer):
        return (f"<div class=sg>{box}<div class='who me'>Jimmy will do this himself: Target Run Date {escape(salecal.label(run))} for "
                f"{escape(', '.join(c.stock for c in mine))}, in Kintone too. Nobody is asked.</div></div>")
    ps = choices(j, snap, sg, viewer.name if viewer is not None else "")
    if not ps:
        who = "Jimmy doesn't know who to ask. Type it below instead."
    elif len(ps) == 1:
        who = f"Jimmy will ask <b>{escape(ps[0].name)}</b>, due {escape(due)}"
    else:
        opts = "".join(f"<option value='{escape(p.name, quote=True)}'>{escape(p.name)}</option>" for p in ps)
        who = (f"Jimmy will ask <select name=s{i}_to aria-label='Who to ask'>{opts}<option value='{ALL}'>all {len(ps)} of them"
               f"</option></select>, due {escape(due)}")
    return f"<div class=sg>{box}<div class=who>{who}</div></div>"


def picked(j: "Jimmy", snap: Snapshot, p: Person, r: dict, form: dict[str, str], cars: list[Car]) -> tuple[list[dict], str, bool]:
    """The ticked suggestions as actions. Second value: why nothing may run yet. Third: every ticked one ran before."""
    from . import inbox
    ran = {a.get("s") for a in r.get("done_acts") or [] if a.get("s") is not None}
    out, again, any_new = [], False, False
    for i, sg in enumerate((r["reading"] or {}).get("suggestions") or []):
        if not form.get(f"s{i}") or sg.get("gone"):  # gone: its message was split off this card
            continue
        if i in ran:
            again = True
            continue
        any_new = True
        if sg.get("kind") == "cost":
            from . import costs, inboxcost
            if costs.can_edit_costs(j, p):
                a = inboxcost.from_form(form, f"s{i}", sg, cars, r["car_ids"] or [])
                why = inboxcost.missing(j, snap, r, a)
                if why:
                    return [], why, False
                out.append({**a, "s": i})
                continue
            sg = inboxcost.as_ask(sg)
        want = status_of(sg)
        if want and carstatus.can_set(j, p) and cars_of(snap, sg, [c for c in (snap.car(x) for x in r["car_ids"] or []) if c]):
            mine = cars_of(snap, sg, cars)
            if not mine:
                return [], ("Nothing done yet. Tick the car to change. For a car that isn't listed, use Status at the top "
                            "of its page."), False
            a = from_form(form, f"s{i}", want, mine)
            why = missing(a)
            if why:
                return [], why, False
            out.append({**a, "s": i})
            continue
        run = run_of(j, sg)
        if run and carstatus.can_set(j, p) and cars_of(snap, sg, [c for c in (snap.car(x) for x in r["car_ids"] or []) if c]):
            stocks = [c.stock for c in cars_of(snap, sg, cars)]
            if not stocks:
                return [], "Nothing done yet. Tick the car to change.", False
            out.append({"kind": "run_date", "run_date": run.isoformat(), "stocks": stocks, "text": run_text(stocks, run), "s": i})
            continue
        ps = choices(j, snap, sg, p.name)
        to = form.get(f"s{i}_to", "")
        if to != ALL:
            ps = [x for x in ps if x.name == to] or ps[:1]
        text = sg.get("text") or sg.get("label")
        if want or sg.get("kind") == "status":
            text = f"{text} Use Status at the top of the car's page."
        if sg.get("kind") == "run_date":
            text = f"{text} Change Target Run Date on the car's page."
        got = inbox.clean_actions(j, snap, [{**sg, "kind": "ask", "text": text, "to_people": [x.name for x in ps],
                                             "to_roles": []}], cars, by=p)
        if not got:
            return [], "Nothing done yet. Jimmy doesn't know who to ask for that. Type who in the box.", False
        out += [{**a, "s": i} for a in got]
    return out, "", again and not any_new
