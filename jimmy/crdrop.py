"""CR drops (Marc, Dec 18: "We buy a car and it came in with a 4.9 CR. We spent $3500 on it and the new CR
we're selling it with is a 4.7. The 0.2 downgrade will probably cost us $500. These need to be flagged as a
To-do for ROB as we have to fight these").

How it works
* Incoming CR: the CR we bought the car on (Kintone "Incoming CR", purchase.py; for older cars the imported
  Kintone export's CR).
* Sale CR: the CR the car is being sold with. Typed on the car page or on Office > CR drops (owners, managers
  and whoever has the CR Disputes role), or read from a Kintone Inventory field named like "Sale CR"
  (purchase.py item "cr_sale", re-pickable on Settings > Inventory fields > Purchase info). A typed CR wins.
* When the sale CR is lower than the incoming CR (by at least the minimum, 0.1 to start), the car goes on the
  CR drops list with an estimated cost (Marc: 0.2 = about $500, so $250 per 0.1 to start; both editable on
  Settings > Auction sheet & Ask Jimmy > CR drops). The person who fights it gets one text and a
  "Fight CR drop" item at the top of their list until it's marked Disputed; "Follow up CR dispute" when there's
  no answer FOLLOW_UP_DAYS later.
* Who fights it: the row's Assigned to, else everyone with the CR Disputes role (Settings > People), else an
  Owner named Rob (Marc asked for Rob), else whoever handles arbitration, else the escalation owner.
* Outcome: Raised (the auction moved the CR back up; type the new CR), Lost, or Let it go. A sale CR typed
  back up to the incoming CR closes it as Raised by itself.

Everything lives in Jimmy's own database (table `cr_drops`, kv "crsale:<car id>"), every change is logged
(events crdrop_flagged / crdrop_updated / crdrop_note / cr_sale_typed), and nothing is written to Kintone.
Works in read-only mode (no text is sent then). Vendors never see any of it.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select

from .db import _row, metadata
from .models import SOLD, Car, Person, Snapshot
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

TO_FIGHT, DISPUTED, RAISED, LOST, LET_GO = "To dispute", "Disputed", "Raised", "Lost", "Let it go"
STATUSES = (TO_FIGHT, DISPUTED, RAISED, LOST, LET_GO)
OPEN = (TO_FIGHT, DISPUTED)
TAG = {TO_FIGHT: "late", DISPUTED: "warn", RAISED: "ok", LOST: "bad", LET_GO: ""}
ROLE = "CR Disputes"
FOLLOW_UP_DAYS = 2
SOLD_WINDOW_DAYS = 30  # sold cars are still checked this long after the sale (the fight can run after it)

KEY_SALE = "crsale:"  # + car id -> {"cr", "by", "on"}
KEY_PER_TENTH = "setting:crdrop:per_tenth"
KEY_MIN = "setting:crdrop:min_drop"
DEFAULT_PER_TENTH = 250.0  # Marc: 0.2 lower = about $500
DEFAULT_MIN = 0.1

cr_drops = Table(
    "cr_drops",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("car_id", String(64), index=True),
    Column("incoming", Float),
    Column("sale", Float),
    Column("sale_source", String(200)),
    Column("est_cost", Float),
    Column("status", String(20)),
    Column("assigned_to", String(200)),
    Column("disputed_on", String(10)),  # YYYY-MM-DD
    Column("result_cr", Float),  # the CR after the dispute
    Column("notes", Text),  # JSON list of {"on", "by", "text"}
    Column("updated", DateTime(timezone=True)),
    Column("updated_by", String(200)),
)


# ---- CR values ------------------------------------------------------------------------------------
def parse_cr(v: Any) -> float | None:
    """'4.9', '4.9 Clean', ' 3,5 ' -> 4.9 / 3.5. Manheim's 0-50 style ('49') -> 4.9. Anything else -> None."""
    if v is None or isinstance(v, (list, dict)):
        return None
    m = re.search(r"\d+(?:[.,]\d+)?", str(v))
    if not m:
        return None
    x = float(m.group(0).replace(",", "."))
    if 5 < x <= 50:
        x = x / 10
    return round(x, 1) if 0 < x <= 5 else None


def incoming_cr(car: Car) -> float | None:
    p = car.purchase or {}
    x = parse_cr(p.get("cr_score"))
    if x is None:
        x = parse_cr(((p.get("history") or {}).get("fields") or {}).get("cr_score"))
    return x


def typed_sale(j: "Jimmy", car: Car) -> dict | None:
    raw = j.db.get(KEY_SALE + car.id)
    try:
        d = json.loads(raw) if raw else None
    except ValueError:
        return None
    return d if isinstance(d, dict) and parse_cr(d.get("cr")) is not None else None


def sale_cr(j: "Jimmy", car: Car) -> tuple[float | None, str]:
    """(sale CR, where it came from). A CR typed in Jimmy wins over Kintone's field."""
    t = typed_sale(j, car)
    if t:
        return parse_cr(t["cr"]), f"typed by {t.get('by') or '?'}"
    x = parse_cr((car.purchase or {}).get("cr_sale"))
    return (x, "Kintone") if x is not None else (None, "")


def per_tenth(j: "Jimmy") -> float:
    try:
        return float(j.db.get(KEY_PER_TENTH) or DEFAULT_PER_TENTH)
    except ValueError:
        return DEFAULT_PER_TENTH


def min_drop(j: "Jimmy") -> float:
    try:
        return float(j.db.get(KEY_MIN) or DEFAULT_MIN)
    except ValueError:
        return DEFAULT_MIN


def est_cost(j: "Jimmy", drop: float) -> float:
    return round(max(drop, 0) * 10 * per_tenth(j), 2)


def recon_spent(car: Car) -> float | None:
    if car.total_recon_cost:
        return car.total_recon_cost
    tot = sum(float(s.approved_estimate or 0) for s in car.steps)
    return tot or None


# ---- storage --------------------------------------------------------------------------------------
def rows(j: "Jimmy", car_id: str | None = None, ids: list[int] | None = None) -> list[dict]:
    from . import speed
    if car_id is None and ids is None:  # every person's list asks: read once per page
        return speed.rows("cr_drops", lambda: _rows(j))
    return _rows(j, car_id, ids)


def _rows(j: "Jimmy", car_id: str | None = None, ids: list[int] | None = None) -> list[dict]:
    q = select(cr_drops).order_by(cr_drops.c.id)
    if car_id:
        q = q.where(cr_drops.c.car_id == car_id)
    if ids:
        q = q.where(cr_drops.c.id.in_(ids))
    with j.db.engine.begin() as c:
        out = [_row(r) for r in c.execute(q)]
    for r in out:
        r["notes"] = json.loads(r["notes"] or "[]")
    return out


def get(j: "Jimmy", did: int) -> dict | None:
    return next(iter(rows(j, ids=[did])), None)


def for_car(j: "Jimmy", car_id: str) -> dict | None:
    rs = rows(j, car_id)
    return rs[-1] if rs else None


# ---- who ------------------------------------------------------------------------------------------
def can_edit(j: "Jimmy", p: Any) -> bool:
    """Owners, managers and the CR Disputes role change the list and type sale CRs."""
    if p is None or getattr(p, "kind", "") != "team":
        return False
    from . import roles
    return (p.role or "").lower() in ("owner", "manager") or any(roles.has(j, p, r) for r in ("Owner", "Manager", ROLE))


def handlers(j: "Jimmy", snap: Snapshot) -> list[Person]:
    from . import roles
    return [p for p in snap.team if roles.has(j, p, ROLE)]


def _active(p: Person | None) -> bool:
    return p is not None and p.kind == "team" and p.contact_status != "Inactive"


def default_fighter(j: "Jimmy", snap: Snapshot) -> Person | None:
    hs = handlers(j, snap)
    if hs:
        return hs[0]
    from . import roles
    rob = next((p for p in snap.team if _active(p) and (p.name.split() or [""])[0].lower() in ("rob", "robert", "robby")
                and (roles.has(j, p, "Owner") or (p.role or "").lower() == "owner")), None)
    if rob is not None:
        return rob
    from . import arbitration
    arb = arbitration.handlers(j, snap)
    if arb:
        return arb[0]
    p = snap.person(j.cfg.escalation_owner)
    return p if _active(p) else None


def assignee(j: "Jimmy", snap: Snapshot, r: dict | None = None) -> Person | None:
    if r and r.get("assigned_to"):
        p = snap.person(r["assigned_to"])
        if _active(p):
            return p
    return default_fighter(j, snap)


# ---- notes and updates ----------------------------------------------------------------------------
def add_note(j: "Jimmy", did: int, by: str, text: str) -> None:
    r = get(j, did)
    if r is None or not text.strip():
        return
    notes = r["notes"] + [{"on": j.now().isoformat(), "by": by, "text": text.strip()[:2000]}]
    with j.db.engine.begin() as c:
        c.execute(cr_drops.update().where(cr_drops.c.id == did).values(notes=json.dumps(notes), updated=j.now(),
                                                                        updated_by=by))
    j.db.log("crdrop_note", car_id=r["car_id"], person=by, actor=by, crdrop=did, text=text.strip()[:2000])


def _set(j: "Jimmy", r: dict, by: str, new: dict) -> bool:
    changed = {k: (r[k], v) for k, v in new.items() if (r[k] or None) != (v or None)}
    if not changed:
        return False
    with j.db.engine.begin() as c:
        c.execute(cr_drops.update().where(cr_drops.c.id == r["id"]).values(**new, updated=j.now(), updated_by=by))
    j.db.log("crdrop_updated", car_id=r["car_id"], person=by, actor=by, crdrop=r["id"],
             changes={k: {"old": o, "new": n} for k, (o, n) in changed.items()})
    return True


def _date(s: str) -> str:
    s = (s or "").strip()
    if not s:
        return ""
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$", s)
        if not m:
            raise
        y = int(m.group(3))
        return date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2))).isoformat()


def update(j: "Jimmy", did: int, by: str, form: dict[str, str]) -> str:
    r = get(j, did)
    if r is None:
        return "That CR drop isn't on the list."
    try:
        disputed = _date(form.get("disputed_on", r["disputed_on"] or ""))
    except ValueError:
        return "Not saved: dates must look like 12/18/2026."
    res_txt = form.get("result_cr", "" if r["result_cr"] is None else f"{r['result_cr']:g}").strip()
    result = parse_cr(res_txt) if res_txt else None
    if res_txt and result is None:
        return "Not saved: the new CR must look like 4.8."
    status = form.get("status", "") if form.get("status", "") in STATUSES else r["status"]
    if status == r["status"] and status in OPEN:  # dates and results move it along
        if result is not None:
            status = RAISED if result > (r["sale"] or 0) else LOST
        elif disputed:
            status = DISPUTED
    if status == DISPUTED and not disputed:
        disputed = j.today().isoformat()
    new = {"status": status, "disputed_on": disputed, "result_cr": result,
           "assigned_to": form.get("assigned_to", r["assigned_to"] or "").strip()[:200]}
    changed = _set(j, r, by, new)
    if form.get("note", "").strip():
        add_note(j, did, by, form["note"])
    return "Saved." if changed or form.get("note", "").strip() else "Nothing changed."


# ---- finding drops --------------------------------------------------------------------------------
def check(j: "Jimmy", snap: Snapshot, car: Car, by: str = "Jimmy", tell: bool = True) -> str:
    """Compare the car's incoming and sale CRs and keep the list in step. Returns what happened:
    'flagged', 'updated', 'raised' or ''."""
    inc = incoming_cr(car)
    sale, src = sale_cr(j, car)
    if inc is None or sale is None:
        return ""
    drop = round(inc - sale, 1)
    cur = for_car(j, car.id)
    open_ = cur is not None and cur["status"] in OPEN
    if drop + 1e-9 < min_drop(j):
        if open_ and sale >= (cur["incoming"] or inc):  # typed back up: the dispute worked
            _set(j, cur, by, {"status": RAISED, "result_cr": sale})
            add_note(j, cur["id"], by, f"Sale CR is now {sale:g} ({src}).")
            return "raised"
        return ""
    cost = est_cost(j, drop)
    if open_:
        if cur["sale"] == sale and cur["incoming"] == inc:
            return ""
        _set(j, cur, by, {"incoming": inc, "sale": sale, "sale_source": src, "est_cost": cost})
        add_note(j, cur["id"], by, f"CR now {inc:g} in, {sale:g} for sale ({src}).")
        return "updated"
    if cur is not None and cur["sale"] == sale and cur["incoming"] == inc:
        return ""  # already fought (or let go) at these numbers
    now = j.now()
    who = default_fighter(j, snap)
    with j.db.engine.begin() as c:
        did = c.execute(insert(cr_drops).values(
            ts=now, car_id=car.id, incoming=inc, sale=sale, sale_source=src, est_cost=cost, status=TO_FIGHT,
            assigned_to=who.name if who else "", notes="[]", updated=now, updated_by=by)).inserted_primary_key[0]
    j.db.log("crdrop_flagged", car_id=car.id, person=by, actor=by, crdrop=did, incoming=inc, sale=sale, source=src,
             est_cost=cost, assigned_to=who.name if who else "")
    if tell and who is not None and not j.cfg.read_only:
        _tell(j, car, who, inc, sale, cost)
    return "flagged"


def _tell(j: "Jimmy", car: Car, p: Person, inc: float, sale: float, cost: float) -> None:
    from . import carpage
    from . import templates as T
    spent = recon_spent(car)
    body = (f"{T.SIGN}: CR DROP on {car.label}: bought at {inc:g}, selling at {sale:g} (down {inc - sale:.1f})"
            + (f" after {_m(spent)} recon" if spent else "")
            + f". About {_m(cost)} off the sale price. Please fight it. Car page: {carpage.link(j.cfg, car)}")
    try:
        j._send(p, body, kind="cr_drop", cars=[car])
    except Exception as e:  # noqa: BLE001  (a text failing must not stop the list)
        j.db.log("crdrop_text_failed", car_id=car.id, error=repr(e)[:300])


def sync(j: "Jimmy", snap: Snapshot) -> int:
    """Hourly: every car with both CRs (sold cars for SOLD_WINDOW_DAYS after the sale). Returns new flags."""
    today = j.today()
    n = 0
    for car in snap.cars:
        if car.status == SOLD and (car.sold_date is None or today - car.sold_date > timedelta(days=SOLD_WINDOW_DAYS)):
            continue
        try:
            n += check(j, snap, car) == "flagged"
        except Exception as e:  # noqa: BLE001
            j.db.log("crdrop_check_failed", car_id=car.id, error=repr(e)[:300])
    return n


def type_sale(j: "Jimmy", snap: Snapshot, car: Car, p: Any, value: str) -> str:
    """Someone typed the CR the car is being sold with (blank clears it)."""
    if not can_edit(j, p):
        return "Only owners, managers and whoever has CR Disputes can type a sale CR."
    value = (value or "").strip()
    if not value:
        j.db.put(KEY_SALE + car.id, "")
        j.db.log("cr_sale_typed", car_id=car.id, person=p.name, actor=p.name, cr="")
        return "Sale CR cleared."
    x = parse_cr(value)
    if x is None:
        return "Not saved: a CR looks like 4.7."
    j.db.put(KEY_SALE + car.id, json.dumps({"cr": x, "by": p.name, "on": j.now().isoformat()}))
    j.db.log("cr_sale_typed", car_id=car.id, person=p.name, actor=p.name, cr=x)
    inc = incoming_cr(car)
    what = check(j, snap, car, by=p.name)
    if inc is None:
        return f"Sale CR {x:g} saved. There's no incoming CR on this car to compare it with."
    if what == "flagged":
        r = for_car(j, car.id)
        who = (r or {}).get("assigned_to") or "nobody yet"
        return f"Sale CR {x:g} saved. That's {inc - x:.1f} under the {inc:g} we bought it at: on the CR drops list for {who}."
    if what == "raised":
        return f"Sale CR {x:g} saved: back up to the {inc:g} we bought it at, marked Raised."
    return f"Sale CR {x:g} saved."


# ---- to-do items ----------------------------------------------------------------------------------
def tasks(j: "Jimmy", snap: Snapshot, p: Person) -> list:
    """"Fight CR drop" until it's disputed, then "Follow up CR dispute" FOLLOW_UP_DAYS later with no answer."""
    from . import carpage, todo
    out = []
    today = j.today()
    for r in rows(j):
        if r["status"] not in OPEN:
            continue
        car = snap.car(r["car_id"])
        if car is None:
            continue
        who = assignee(j, snap, r)
        if who is None or who.name != p.name:
            continue
        spent = recon_spent(car)
        nums = (f"Bought at {r['incoming']:g}, selling at {r['sale']:g} (down {r['incoming'] - r['sale']:.1f})"
                + (f" after {_m(spent)} recon" if spent else "") + f". About {_m(r['est_cost'])} off the sale price.")
        if r["status"] == TO_FIGHT:
            group, urgent = "Fight CR drop", True
            detail = nums + " Dispute the new CR with the auction, then mark it Disputed on the CR drops list."
        else:
            on = date.fromisoformat(r["disputed_on"]) if r["disputed_on"] else None
            if on is None or (today - on).days < FOLLOW_UP_DAYS:
                continue
            group, urgent = "Follow up CR dispute", False
            detail = f"Disputed {fmt_date(on)}, no answer yet. " + nums + " Type the new CR when the auction answers."
        href = f"/dashboard/crdrops#d{r['id']}" if can_edit(j, p) else \
            f"{carpage.path(j.cfg, car)}?me={todo.code(j.cfg, p.name, j.db)}#crdrop"
        out.append(todo.Task(f"crd:{r['id']}", group, car.label, detail,
                             [("open", "Open CR drops" if can_edit(j, p) else "Open the car")], href=href,
                             urgent=urgent))
    return out


# ---- page parts -----------------------------------------------------------------------------------
def _m(x: float | None) -> str:
    return "" if x is None else f"${x:,.0f}" if float(x).is_integer() else f"${x:,.2f}"


def _d(s: str) -> str:
    return fmt_date(date.fromisoformat(s)) if s else ""


def _badge(status: str) -> str:
    return f"<span class='tag {TAG.get(status, '')}'>{escape(status)}</span>"


def _notes_html(j: "Jimmy", r: dict) -> str:
    if not r["notes"]:
        return ""
    items = []
    for n in reversed(r["notes"]):
        try:
            on = fmt_date(local(j.cfg, n["on"]).date()) if n.get("on") else ""
        except Exception:  # noqa: BLE001
            on = str(n.get("on", ""))[:10]
        items.append(f"<li><span class=muted>{escape(on)} {escape(n.get('by', ''))}:</span> {escape(n.get('text', ''))}</li>")
    return f"<ul class=crn>{''.join(items)}</ul>"


def car_section(j: "Jimmy", car: Car, viewer: Any, base: str = "", me: str = "") -> str:
    """CR card on the car page: incoming vs sale CR, the drop and its fight. Team only, never vendors."""
    from . import purchase
    if not purchase.visible(viewer):
        return ""
    inc = incoming_cr(car)
    sale, src = sale_cr(j, car)
    r = for_car(j, car.id)
    edit = base.startswith("/dashboard") and can_edit(j, viewer)
    from . import crtrack
    track = crtrack.car_line(j, car)  # is its CR ready for the run? (Office > CR tracker)
    if inc is None and sale is None and r is None and not edit and not track:
        return ""
    drop = round(inc - sale, 1) if inc is not None and sale is not None else None
    kv = [("Incoming CR", f"<b style='font-size:18px'>{inc:g}</b>" if inc is not None else "<span class=muted>none</span>"),
          ("Sale CR", (f"<b style='font-size:18px'>{sale:g}</b> <small class=muted>({escape(src)})</small>"
                       if sale is not None else "<span class=muted>not in yet</span>"))]
    if drop is not None and drop > 0:
        kv.append(("Drop", f"<b style='color:#c62828'>down {drop:.1f}</b> · about {_m(est_cost(j, drop))}"))
    if track:
        kv.insert(0, ("CR for the run", track))
    if r is not None:
        kv += [("Fight", _badge(r["status"])), ("Assigned to", escape(r["assigned_to"] or "")),
               ("Disputed", _d(r["disputed_on"])),
               ("CR after dispute", f"{r['result_cr']:g}" if r["result_cr"] is not None else "")]
    body = "".join(f"<b>{k}</b><span>{v}</span>" for k, v in kv if v)
    form = ""
    if edit:
        hid = f"<input type=hidden name=me value='{escape(me, quote=True)}'>" if me else ""
        t = typed_sale(j, car)
        val = f"{parse_cr(t['cr']):g}" if t else ""
        form = (f"<form method=post action='{escape(base, quote=True)}/crdrop' style='margin-top:8px;display:flex;gap:6px;"
                f"align-items:end;flex-wrap:wrap'>{hid}<label style='font-size:13px;color:#555'>Sale CR (what the auction "
                f"graded it for this sale)<br><input name=sale_cr inputmode=decimal placeholder='4.7' value='{val}' "
                "style='width:90px'></label><button>Save</button></form>")
    link = (f"<p style='margin:8px 0 0'><a href='/dashboard/crdrops#d{r['id']}'>Update it on the CR drops list</a></p>"
            if r is not None and can_edit(j, viewer) else "")
    color = "#c62828" if r is not None and r["status"] in OPEN else "#8a96a3"
    return (f"<h2 id=crdrop>Condition report (CR)</h2><div class=card style='border-left:4px solid {color}'>"
            f"<div class=kv>{body}</div>{_notes_html(j, r) if r else ''}{form}{link}</div>")


def find_car(snap: Snapshot, key: str) -> Car | None:
    from .arbitration import find_car as fc
    return fc(snap, key)


def act(j: "Jimmy", snap: Snapshot, p: Any, form: dict[str, str]) -> str:
    if not can_edit(j, p):
        return "Only owners, managers and whoever has CR Disputes can change the CR drops list."
    what = form.get("action", "")
    if what == "sale":
        car = find_car(snap, form.get("car", ""))
        if car is None:
            return "No car with that stock number or VIN."
        return f"{car.stock}: " + type_sale(j, snap, car, p, form.get("sale_cr", ""))
    if what == "save" and str(form.get("id", "")).isdigit():
        return update(j, int(form["id"]), p.name, form)
    return "Nothing changed."


CSS = (".crd details{border-top:1px solid #eee;padding:8px 0}.crd summary{cursor:pointer;list-style:none}"
       ".crd summary::-webkit-details-marker{display:none}"
       ".crd input,.crd select,.crd textarea{font:inherit;padding:6px;border:1px solid #ccc;border-radius:6px;box-sizing:border-box}"
       ".crd .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:8px 0}"
       ".crd .grid label{font-size:12px;color:#555;font-weight:600;display:block}.crd .grid input,.crd .grid select{width:100%}"
       ".crn{margin:6px 0 0;padding-left:18px;font-size:13px}.crd .tot{display:flex;gap:18px;flex-wrap:wrap}"
       ".crd .tot b{font-size:22px;display:block}.crd .big{font-size:20px;font-weight:700}")


def render(j: "Jimmy", snap: Snapshot, flash: str = "") -> str:
    from . import carpage
    from .dashboard import page
    rs = rows(j)
    cars = {c.id: c for c in snap.cars}

    def carcell(r: dict) -> str:
        c = cars.get(r["car_id"])
        if c is None:
            return f"<b>{escape(r['car_id'])}</b> <small>(not in Kintone)</small>"
        return (f"<a href='/dashboard{escape(carpage.path(j.cfg, c))}#crdrop'><b>{escape(c.stock or c.vin[-6:])}</b></a> "
                f"<small>{escape(f'{c.year} {c.make} {c.model}')}<br>{escape(c.source or '')}"
                f"{' · bought by ' + escape(c.buyer) if c.buyer else ''}</small>")

    team = sorted({x.name for x in snap.team if _active(x)})
    hs = {x.name for x in handlers(j, snap)}

    def item(r: dict) -> str:
        c = cars.get(r["car_id"])
        spent = recon_spent(c) if c is not None else None
        summary = (f"<summary><div style='display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap'>"
                   f"<div>{carcell(r)}<div style='margin-top:4px'><span class=big>{r['incoming']:g} → {r['sale']:g}</span>"
                   f" <b style='color:#c62828'>down {r['incoming'] - r['sale']:.1f}</b> · about {_m(r['est_cost'])}"
                   + (f" · {_m(spent)} recon" if spent else "") + "</div></div>"
                   f"<div style='text-align:right'>{_badge(r['status'])}"
                   + (f"<br><small>Assigned to <b>{escape(r['assigned_to'])}</b></small>" if r["assigned_to"] else "")
                   + (f"<br><small>Disputed {_d(r['disputed_on'])}</small>" if r["disputed_on"] else "")
                   + (f"<br><small>CR after: {r['result_cr']:g}</small>" if r["result_cr"] is not None else "")
                   + "</div></div></summary>")
        opts = "".join(f"<option{' selected' if s == r['status'] else ''}>{s}</option>" for s in STATUSES)
        names = sorted(set(team) | ({r["assigned_to"]} - {"", None}))
        who = "<option value=''>Not assigned</option>" + "".join(
            f"<option value='{escape(n, quote=True)}'{' selected' if n == r['assigned_to'] else ''}>{escape(n)}"
            f"{' (CR Disputes)' if n in hs else ''}</option>" for n in names)
        res = "" if r["result_cr"] is None else f"{r['result_cr']:g}"
        form = (f"<form method=post action='/dashboard/crdrops'><input type=hidden name=action value=save>"
                f"<input type=hidden name=id value={r['id']}><div class=grid>"
                f"<div><label>Status</label><select name=status>{opts}</select></div>"
                f"<div><label>Assigned to</label><select name=assigned_to>{who}</select></div>"
                f"<div><label>Date disputed</label><input type=date name=disputed_on value='{escape(r['disputed_on'] or '')}'></div>"
                f"<div><label>CR after the dispute</label><input name=result_cr inputmode=decimal placeholder='4.9' value='{res}'></div>"
                "</div><label style='font-size:12px;color:#555;font-weight:600'>Add a note</label>"
                "<textarea name=note rows=2 style='width:100%' placeholder='Called the auction, sent before photos ...'>"
                "</textarea><button>Save</button></form>")
        src = f"<p class=muted style='margin:6px 0 0'>Sale CR {escape(r['sale_source'] or '')}.</p>"
        return f"<details id=d{r['id']}{' open' if r['status'] == TO_FIGHT else ''}>{summary}{src}{form}{_notes_html(j, r)}</details>"

    open_ = sorted((r for r in rs if r["status"] in OPEN), key=lambda r: (STATUSES.index(r["status"]), -(r["est_cost"] or 0)))
    closed = sorted((r for r in rs if r["status"] not in OPEN), key=lambda r: -r["id"])
    at_stake = sum(r["est_cost"] or 0 for r in open_)
    won = [r for r in closed if r["status"] == RAISED]
    saved = sum(est_cost(j, (r["result_cr"] or r["incoming"]) - r["sale"]) for r in won)
    fighter = default_fighter(j, snap)
    who_line = (escape(", ".join(sorted(hs))) if hs else
                f"nobody has CR Disputes, so new drops go to <b>{escape(fighter.name)}</b>" if fighter else
                "<b style='color:#c62828'>nobody yet</b>")
    top = (f"<div class=card><div class=tot><div><b>{len(open_)}</b>open</div>"
           f"<div><b style='color:#c62828'>{sum(r['status'] == TO_FIGHT for r in open_)}</b>to dispute</div>"
           f"<div><b>{_m(at_stake)}</b>at stake</div><div><b style='color:#2e7d32'>{_m(saved)}</b>won back</div></div>"
           "<p class=muted style='margin:8px 0 0'>Cars the auction graded lower for the sale than the CR we bought "
           f"them on. Each 0.1 lower is about {_m(per_tenth(j))}. Whoever fights them gets one text and a \"Fight CR "
           "drop\" item at the top of their list until it's Disputed. Type the CR after the dispute and it closes as "
           "Raised or Lost.</p><p style='margin:8px 0 0;font-size:14px'><b>Who fights them:</b> "
           f"{who_line}. <a href='/dashboard/people'>Set it on Settings &gt; People</a> (role CR Disputes) · "
           "<a href='/dashboard/settings/reports#crdrops'>dollars per 0.1</a></p></div>")
    add = ("<div class=card><h3 style='margin-top:0'>Type a sale CR</h3><p class=muted>Stock number or VIN (the last 6 "
           "works) and the CR the auction gave it for this sale. If it's lower than the incoming CR, it goes on the "
           "list.</p><form method=post action='/dashboard/crdrops'><input type=hidden name=action value=sale>"
           "<div class=grid><div><label>Stock or VIN</label><input name=car required></div>"
           "<div><label>Sale CR</label><input name=sale_cr inputmode=decimal placeholder='4.7' required></div></div>"
           "<button>Save</button></form></div>")
    sec_open = (f"<div class=card><h3 style='margin-top:0'>Open ({len(open_)})</h3>"
                + ("".join(item(r) for r in open_) or "<p>No CR drops to fight.</p>") + "</div>")
    sec_closed = (f"<div class=card><h3 style='margin-top:0'>Closed ({len(closed)})</h3>"
                  + "".join(item(r) for r in closed) + "</div>") if closed else ""
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    body = f"<style>{CSS}</style><div class=crd>{fl}{top}{sec_open}{add}{sec_closed}</div>"
    return page("CR drops", "Glenside Auto Sales · cars graded lower for the sale than when we bought them", body)


def settings_card(j: "Jimmy") -> str:
    return ("<div class=card id=crdrops><h3 style='margin-top:0'>CR drops</h3>"
            "<p>A car whose sale CR is lower than the CR we bought it on goes on Office &gt; CR drops for whoever has the "
            "CR Disputes role (Settings &gt; People). The dollars put it in order on their list.</p>"
            "<form method=post action='/dashboard/crdrops/settings'><div style='display:flex;gap:12px;flex-wrap:wrap'>"
            f"<label>Dollars per 0.1 lower<br><input name=per_tenth inputmode=decimal value='{per_tenth(j):g}' "
            "style='width:110px'></label>"
            f"<label>Flag drops of at least<br><input name=min_drop inputmode=decimal value='{min_drop(j):g}' "
            "style='width:80px'></label></div><p><button>Save</button></p></form>"
            "<p><a href='/dashboard/crdrops'>Open CR drops</a></p></div>")


def save_settings(j: "Jimmy", by: str, form: dict[str, str]) -> str:
    try:
        pt = float(str(form.get("per_tenth", "")).replace("$", "").replace(",", "").strip())
        md = float(str(form.get("min_drop", "")).strip())
    except ValueError:
        return "Not saved: use numbers, like 250 and 0.1."
    if pt < 0 or not 0 < md <= 5:
        return "Not saved: dollars can't be negative and the minimum drop is between 0.1 and 5."
    j.db.put(KEY_PER_TENTH, f"{pt:g}")
    j.db.put(KEY_MIN, f"{md:g}")
    j.db.log("crdrop_settings", person=by, actor=by, per_tenth=pt, min_drop=md)
    return "Saved CR drop settings."


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > CR drops, its settings, and the car page's Sale CR box."""
    from urllib.parse import quote

    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from . import carpage
    from .dashboard import adapt

    @app.get("/dashboard/crdrops", response_class=HTMLResponse)
    def crd_get(req: Request, msg: str = "") -> str:
        snap, u = need(req)
        from .dashboard import _vid
        return adapt(j, _vid(render(j, snap, msg), "crdrops"), u, "/crdrops")

    @app.post("/dashboard/crdrops")
    async def crd_post(req: Request) -> Response:
        snap, u = need(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "crdrops", form, req)
        msg = act(j, snap, u.person, form)
        anchor = f"#d{form['id']}" if form.get("action") == "save" and str(form.get("id", "")).isdigit() else ""
        return go("/dashboard/crdrops" + anchor, msg)

    @app.post("/dashboard/crdrops/settings")
    async def crd_settings(req: Request) -> Response:
        _snap, u = need(req, owner=True)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "crdrops", {"action": "settings", **form}, req)
        msg = save_settings(j, u.name, form)
        return RedirectResponse(f"/dashboard/settings/reports?msg={quote(msg)}#crdrops", status_code=303)

    @app.post("/dashboard/car/{c}/{vin}/crdrop")
    async def crd_car(req: Request, c: str, vin: str) -> Response:
        snap, u = need(req)
        car = carpage.find(j.cfg, snap, c, vin)
        if car is None:
            raise HTTPException(404)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "car sale CR", form, req, car.id)
        msg = type_sale(j, snap, car, u.person, form.get("sale_cr", ""))
        return RedirectResponse(f"/dashboard/car/{c}/{vin}?msg={quote(msg[:300])}#crdrop", status_code=303)
