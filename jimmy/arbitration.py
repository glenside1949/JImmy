"""Arbitration (Marc, Dec 15: "an incoming arbitration flag ... on the initial
inspection we need to add a box where we have to flag a car to be arbitrated and
why. It then goes on a list, and there are notes, dates submitted, amount
requested, amount received, date received. The goal of this is to arbitrate cars
that are not what we thought we were buying.")

How it works
* Check-in inspection: an "Arbitrate this car" box. Ticking it makes "Why" required
  (what's different from what we thought we bought: frame damage, a bad engine,
  miles or title not as announced ...). On save the car goes on the Arbitration list.
* Missed it at check-in? Owners and managers can flag a car from the list itself
  (stock number or VIN + why), and a car whose Kintone "Purchase ARB requested"
  field says yes, with nothing on the list yet, is shown there with one button to add it.
* The list (dashboard, Cars > Arbitration, owners and managers): each car with its
  reason, status, date submitted, amount requested, amount received, date received
  and dated notes. Typing a submitted date moves it to Submitted; a received date
  moves it to Received. Denied and Withdrawn close it by hand.
* Car page: an Arbitration card for the team (never vendors) with all of the above,
  and the car's Kintone ARB fields beside it.
* Who handles it (Marc, Dec 15: "Arbitration also needs a permission or role so that we
  can assign it to somebody"): the person with the Arbitration duty, ticked on Settings >
  People (or a Team tab role of Arbitration). With nobody ticked, whoever bought the car,
  else the escalation owner. Each car's "Assigned to" can be changed on the list.
  The assignee gets one text when a car is flagged, and "Submit arbitration" sits at the
  top of their list until a date submitted is in (auction arbitration windows are short),
  then "Follow up arbitration" if nothing is received 7 days after it was submitted.

Everything lives in Jimmy's own database (table `arbitrations`) and every change is
logged (events arb_flagged / arb_updated / arb_note), so it's in the nightly backup.
Nothing is written to Kintone.
"""
from __future__ import annotations

import json
import re
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select

from .db import _row, metadata
from .models import Car, Person, Snapshot
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

TO_SUBMIT, SUBMITTED, RECEIVED, DENIED, WITHDRAWN = "To submit", "Submitted", "Received", "Denied", "Withdrawn"
STATUSES = (TO_SUBMIT, SUBMITTED, RECEIVED, DENIED, WITHDRAWN)
OPEN = (TO_SUBMIT, SUBMITTED)
TAG = {TO_SUBMIT: "late", SUBMITTED: "warn", RECEIVED: "ok", DENIED: "bad", WITHDRAWN: ""}

arbitrations = Table(
    "arbitrations",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),  # when it was flagged
    Column("car_id", String(64), index=True),
    Column("flagged_by", String(200)),
    Column("source", String(40)),  # check-in inspection / arbitration list / Kintone ARB field
    Column("inspection_id", Integer),
    Column("reason", Text),
    Column("status", String(20)),
    Column("submitted_on", String(10)),  # YYYY-MM-DD
    Column("requested", Float),
    Column("received", Float),
    Column("received_on", String(10)),
    Column("notes", Text),  # JSON list of {"on", "by", "text"}
    Column("assigned_to", String(200)),
    Column("updated", DateTime(timezone=True)),
    Column("updated_by", String(200)),
)


# ---- storage ----------------------------------------------------------------------------
def rows(j: "Jimmy", car_id: str | None = None, ids: list[int] | None = None) -> list[dict]:
    if not car_id and not ids:
        from . import speed
        return speed.rows("arbitrations", lambda: _rows(j))
    return _rows(j, car_id, ids)


def _rows(j: "Jimmy", car_id: str | None = None, ids: list[int] | None = None) -> list[dict]:
    q = select(arbitrations).order_by(arbitrations.c.id)
    if car_id:
        q = q.where(arbitrations.c.car_id == car_id)
    if ids:
        q = q.where(arbitrations.c.id.in_(ids))
    with j.db.engine.begin() as c:
        out = [_row(r) for r in c.execute(q)]
    for r in out:
        r["notes"] = json.loads(r["notes"] or "[]")
    return out


def get(j: "Jimmy", aid: int) -> dict | None:
    return next(iter(rows(j, ids=[aid])), None)


def for_car(j: "Jimmy", car_id: str) -> dict | None:
    """The car's newest arbitration, or None."""
    rs = rows(j, car_id)
    return rs[-1] if rs else None


def is_open(r: dict | None) -> bool:
    return bool(r) and r["status"] in OPEN


def can_edit(p: Any) -> bool:
    """Owners and managers edit the list (the dashboard is theirs)."""
    return p is not None and getattr(p, "kind", "") == "team" and (p.role or "").lower() in ("owner", "manager")


FOLLOW_UP_DAYS = 7


def handles(j: "Jimmy", p: Any) -> bool:
    """Has the Arbitration duty: ticked on Settings > People, or a Team tab role of Arbitration."""
    if p is None or getattr(p, "kind", "") != "team" or p.contact_status == "Inactive":
        return False
    if getattr(p, "tags", None):  # role tags set on People (jimmy/roles.py, Dec 17)
        return "Arbitration" in p.tags
    if (p.role or "").strip().lower() in ("arbitration", "arbitrator", "arbitrations"):
        return True
    from . import people
    return "arbitration" in (people.profile(j, p).get("inspects") or [])


def handlers(j: "Jimmy", snap: Snapshot) -> list[Person]:
    return [p for p in snap.team if handles(j, p)]


def assignee(j: "Jimmy", snap: Snapshot, car: Car, r: dict | None = None) -> Person | None:
    """Who a car's arbitration is on: the row's Assigned to, else the Arbitration duty, else the buyer."""
    if r and r.get("assigned_to"):
        p = snap.person(r["assigned_to"])
        if p is not None and p.kind == "team" and p.contact_status != "Inactive":
            return p
    hs = handlers(j, snap)
    return hs[0] if hs else submitter(j, snap, car)


def kintone_says_yes(car: Car) -> bool:
    v = (car.purchase or {}).get("arb_requested")
    return isinstance(v, str) and v.strip().lower() in ("yes", "y", "true", "1", "requested")


# ---- flagging ---------------------------------------------------------------------------
def flag(j: "Jimmy", snap: Snapshot, car: Car, by: str, reason: str, source: str,
         inspection_id: int | None = None) -> tuple[int, bool]:
    """Put a car on the Arbitration list. Returns (id, new?). A car already open on the
    list gets the new reason added as a note instead of a second row."""
    reason = (reason or "").strip()[:2000]
    cur = for_car(j, car.id)
    if is_open(cur):
        add_note(j, cur["id"], by, f"Flagged again ({source}): {reason}")
        return cur["id"], False
    now = j.now()
    who = assignee(j, snap, car)
    with j.db.engine.begin() as c:
        aid = c.execute(insert(arbitrations).values(
            ts=now, car_id=car.id, flagged_by=by, source=source, inspection_id=inspection_id, reason=reason,
            status=TO_SUBMIT, notes="[]", assigned_to=who.name if who else "", updated=now,
            updated_by=by)).inserted_primary_key[0]
    j.db.log("arb_flagged", car_id=car.id, person=by, actor=by, arbitration=aid, reason=reason, source=source,
             inspection=inspection_id, assigned_to=who.name if who else "")
    _tell(j, car, who, by, reason)
    return aid, True


def submitter(j: "Jimmy", snap: Snapshot, car: Car) -> Person | None:
    """With nobody on Arbitration: whoever bought the car (they know the seller and the auction); else the escalation owner."""
    p = snap.person(car.buyer) if car.buyer else None
    if p is None or p.kind != "team" or p.contact_status == "Inactive":
        p = snap.person(j.cfg.escalation_owner)
    return p


def _tell(j: "Jimmy", car: Car, p: Person | None, by: str, reason: str) -> None:
    from . import carpage
    from . import templates as T
    if p is None:
        return
    body = (f"{T.SIGN}: ARBITRATE {car.label}, flagged by {by}: {reason[:300]}. "
            f"It's on the Arbitration list. Car page: {carpage.link(j.cfg, car)}")
    j._send(p, body, kind="arbitration", cars=[car])


# ---- editing ----------------------------------------------------------------------------
def _date(s: str) -> str:
    s = (s or "").strip()
    try:
        return date.fromisoformat(s).isoformat() if s else ""
    except ValueError:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$", s)
        if not m:
            raise
        y = int(m.group(3))
        return date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2))).isoformat()


def _money(s: str) -> float | None:
    s = (s or "").replace("$", "").replace(",", "").strip()
    return round(float(s), 2) if s else None


def add_note(j: "Jimmy", aid: int, by: str, text: str) -> None:
    r = get(j, aid)
    if r is None or not text.strip():
        return
    notes = r["notes"] + [{"on": j.now().isoformat(), "by": by, "text": text.strip()[:2000]}]
    with j.db.engine.begin() as c:
        c.execute(arbitrations.update().where(arbitrations.c.id == aid).values(
            notes=json.dumps(notes), updated=j.now(), updated_by=by))
    j.db.log("arb_note", car_id=r["car_id"], person=by, actor=by, arbitration=aid, text=text.strip()[:2000])


def update(j: "Jimmy", aid: int, by: str, form: dict[str, str]) -> str:
    """Save the list's edit row. Returns a message to show."""
    r = get(j, aid)
    if r is None:
        return "That arbitration isn't on the list."
    try:
        sub, rec_on = _date(form.get("submitted_on", "")), _date(form.get("received_on", ""))
    except ValueError:
        return "Not saved: dates must look like 12/15/2026."
    try:
        req, rec = _money(form.get("requested", "")), _money(form.get("received", ""))
    except ValueError:
        return "Not saved: amounts must be numbers, like 1,500."
    status = form.get("status", "") if form.get("status", "") in STATUSES else r["status"]
    assigned = form.get("assigned_to", r["assigned_to"] or "").strip()[:200]
    # dates move the status along unless someone picked a closing status by hand
    if status == r["status"] and status in OPEN:
        if rec_on or rec:
            status = RECEIVED
        elif sub:
            status = SUBMITTED
    reason = form.get("reason", r["reason"] or "").strip()[:2000] or r["reason"]
    new = {"submitted_on": sub, "requested": req, "received": rec, "received_on": rec_on, "status": status,
           "reason": reason, "assigned_to": assigned}
    changed = {k: (r[k], v) for k, v in new.items() if (r[k] or None) != (v or None)}
    if changed:
        with j.db.engine.begin() as c:
            c.execute(arbitrations.update().where(arbitrations.c.id == aid).values(
                **new, updated=j.now(), updated_by=by))
        j.db.log("arb_updated", car_id=r["car_id"], person=by, actor=by, arbitration=aid,
                 changes={k: {"old": o, "new": n} for k, (o, n) in changed.items()})
    if form.get("note", "").strip():
        add_note(j, aid, by, form["note"])
    return "Saved." if changed or form.get("note", "").strip() else "Nothing changed."


def find_car(snap: Snapshot, key: str) -> Car | None:
    """Stock number, VIN or the last 6+ of the VIN."""
    k = (key or "").strip().upper()
    if not k:
        return None
    hit = next((c for c in snap.cars if k in (c.stock.strip().upper(), c.vin.strip().upper())), None)
    if hit is None and len(k) >= 6:
        hits = [c for c in snap.cars if c.vin.upper().endswith(k)]
        hit = hits[0] if len(hits) == 1 else None
    return hit


def act(j: "Jimmy", snap: Snapshot, u: Any, form: dict[str, str]) -> str:
    """POST from the dashboard list."""
    if not can_edit(u):
        return "Only owners and managers can change the Arbitration list."
    what = form.get("action", "")
    if what == "flag":
        car = find_car(snap, form.get("car", ""))
        if car is None:
            return "No car with that stock number or VIN."
        if not form.get("reason", "").strip():
            return "Say why we're arbitrating it."
        _aid, new = flag(j, snap, car, u.name, form["reason"], "arbitration list")
        return f"{car.stock} is on the list." if new else f"{car.stock} was already on the list; the reason was added as a note."
    if what == "kintone":
        car = snap.car(form.get("car_id", ""))
        if car is None:
            return "That car isn't in Kintone any more."
        reason = (car.purchase or {}).get("arb_notes") or "Purchase ARB requested in Kintone"
        flag(j, snap, car, u.name, str(reason), "Kintone ARB field")
        return f"{car.stock} added from Kintone."
    if what == "save" and str(form.get("id", "")).isdigit():
        return update(j, int(form["id"]), u.name, form)
    return "Nothing changed."


# ---- check-in form box -------------------------------------------------------------------
FORM_HTML = ("<div class=arbbox style='border-top:1px solid #eee;padding:10px 0'>"
             "<label class=lb style='font-size:16px;color:#222'><input type=checkbox name=arb value=1 style='width:auto'> "
             "<b>Arbitrate this car</b></label>"
             "<div class=note>Tick it when the car isn't what we thought we were buying (frame or flood damage, "
             "engine or transmission, miles, title, options or announcements that were wrong).</div>"
             "<div class=arbwhy style='display:none'><label class=lb>Why are we arbitrating it? (required)</label>"
             "<textarea name=arb_reason rows=2 placeholder='What is different from what we bought (type or tap the mic)'>"
             "</textarea><div class=note>It goes on the Arbitration list and whoever handles arbitration gets a text.</div></div></div>")


# ---- page parts ----------------------------------------------------------------------------
def _m(x: float | None) -> str:
    return "" if x is None else f"${x:,.0f}" if float(x).is_integer() else f"${x:,.2f}"


def _d(s: str) -> str:
    return fmt_date(date.fromisoformat(s)) if s else ""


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
    return f"<ul class=arbn>{''.join(items)}</ul>"


def _badge(status: str) -> str:
    return f"<span class='tag {TAG.get(status, '')}'>{escape(status)}</span>"


def car_section(j: "Jimmy", car: Car, viewer: Any) -> str:
    """Arbitration card on the car page: team only, never vendors."""
    from . import purchase
    if not purchase.visible(viewer):
        return ""
    rs = rows(j, car.id)
    if not rs:
        return ""
    r = rs[-1]
    flagged = local(j.cfg, r["ts"]).date() if r["ts"] else None
    kv = [("Status", _badge(r["status"])), ("Why", escape(r["reason"] or "")),
          ("Assigned to", escape(r["assigned_to"] or "")),
          ("Flagged", f"{fmt_date(flagged) if flagged else ''} by {escape(r['flagged_by'] or '?')} ({escape(r['source'] or '')})"),
          ("Submitted", _d(r["submitted_on"])), ("Amount requested", _m(r["requested"])),
          ("Amount received", _m(r["received"])), ("Received", _d(r["received_on"]))]
    body = "".join(f"<b>{k}</b><span>{v}</span>" for k, v in kv if v)
    link = ("<p style='margin:8px 0 0'><a href='/dashboard/arbitration#a{}'>Update it on the Arbitration list</a></p>"
            .format(r["id"]) if can_edit(viewer) else "")
    older = f"<p class=muted>Arbitrated {len(rs) - 1} time(s) before.</p>" if len(rs) > 1 else ""
    return (f"<h2 id=arbitration>Arbitration</h2><div class=card style='border-left:4px solid #c62828'>"
            f"<div class=kv>{body}</div>{_notes_html(j, r)}{older}{link}</div>")


def tasks(j: "Jimmy", snap: Snapshot, p: Person) -> list:
    """On the assignee's list: "Submit arbitration" until a date submitted is in, then
    "Follow up arbitration" when nothing is received FOLLOW_UP_DAYS after submitting."""
    from . import carpage, todo
    out = []
    today = j.today()
    for r in rows(j):
        if r["status"] not in OPEN:
            continue
        car = snap.car(r["car_id"])
        if car is None:
            continue
        who = assignee(j, snap, car, r)
        if who is None or who.name != p.name:
            continue
        flagged = local(j.cfg, r["ts"]).date() if r["ts"] else None
        if r["status"] == TO_SUBMIT:
            group = "Submit arbitration"
            detail = (f"Flagged {fmt_date(flagged) if flagged else ''} by {r['flagged_by']}: {(r['reason'] or '').rstrip('. ')}. "
                      f"Bought from {car.source or '?'}{' by ' + car.buyer if car.buyer else ''}. Submit it, then "
                      "enter the date and amount requested on the Arbitration list.")
        else:
            sub = date.fromisoformat(r["submitted_on"]) if r["submitted_on"] else None
            if sub is None or (today - sub).days < FOLLOW_UP_DAYS or r["received"] is not None:
                continue
            group = "Follow up arbitration"
            detail = (f"Submitted {fmt_date(sub)}{', asked ' + _m(r['requested']) if r['requested'] is not None else ''}"
                      f", nothing received yet. Why: {(r['reason'] or '').rstrip('. ')}. Follow up, then add a note or the amount received.")
        href = "/dashboard/arbitration#a{}".format(r["id"]) if can_edit(p) else \
            f"{carpage.path(j.cfg, car)}?me={todo.code(j.cfg, p.name, j.db)}#arbitration"
        out.append(todo.Task(f"arb:{r['id']}", group, car.label, detail,
                             [("open", "Open the Arbitration list" if can_edit(p) else "Open the car")], href=href,
                             urgent=r["status"] == TO_SUBMIT))
    return out


CSS = (".arb td,.arb th{padding:7px 8px;border-bottom:1px solid #eee;vertical-align:top;font-size:14px}"
       ".arb th{text-align:left;font-size:13px;color:#555}.arb .num{text-align:right;white-space:nowrap}"
       ".arb input,.arb select,.arb textarea{font:inherit;padding:6px;border:1px solid #ccc;border-radius:6px;box-sizing:border-box}"
       ".arb .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:8px 0}"
       ".arb .grid label{font-size:12px;color:#555;font-weight:600;display:block}.arb .grid input,.arb .grid select{width:100%}"
       ".arbn{margin:6px 0 0;padding-left:18px;font-size:13px}.arb details{border-top:1px solid #eee;padding:8px 0}"
       ".arb summary{cursor:pointer;list-style:none}.arb summary::-webkit-details-marker{display:none}"
       ".arb .tot{display:flex;gap:18px;flex-wrap:wrap}.arb .tot b{font-size:22px;display:block}")


def totals(j: "Jimmy") -> dict[str, float]:
    rs = rows(j)
    return {"open": len([r for r in rs if r["status"] in OPEN]),
            "to_submit": len([r for r in rs if r["status"] == TO_SUBMIT]),
            "requested_open": sum(r["requested"] or 0 for r in rs if r["status"] in OPEN),
            "received": sum(r["received"] or 0 for r in rs),
            "requested_closed": sum(r["requested"] or 0 for r in rs if r["status"] == RECEIVED)}


def render(j: "Jimmy", snap: Snapshot, flash: str = "") -> str:
    from . import carpage
    from .dashboard import page
    rs = rows(j)
    cars = {c.id: c for c in snap.cars}

    def carcell(r: dict) -> str:
        c = cars.get(r["car_id"])
        if c is None:
            return f"<b>{escape(r['car_id'])}</b> <small>(not in Kintone)</small>"
        return (f"<a href='{escape(carpage.path(j.cfg, c))}#arbitration'><b>{escape(c.stock or c.vin[-6:])}</b></a> "
                f"<small>{escape(f'{c.year} {c.make} {c.model}')}<br>{escape(c.source or '')}"
                f"{' · bought by ' + escape(c.buyer) if c.buyer else ''}</small>")

    def item(r: dict) -> str:
        flagged = local(j.cfg, r["ts"]).date() if r["ts"] else None
        opts = "".join(f"<option{' selected' if s == r['status'] else ''}>{s}</option>" for s in STATUSES)
        summary = (f"<summary><div style='display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap'>"
                   f"<div>{carcell(r)}<div style='margin-top:4px'>{escape(r['reason'] or '')}</div></div>"
                   f"<div style='text-align:right'>{_badge(r['status'])}<br><small>Flagged "
                   f"{fmt_date(flagged) if flagged else ''} by {escape(r['flagged_by'] or '?')}</small>"
                   + (f"<br><small>Assigned to <b>{escape(r['assigned_to'])}</b></small>" if r["assigned_to"] else "")
                   + (f"<br><small>Submitted {_d(r['submitted_on'])}</small>" if r["submitted_on"] else "")
                   + (f"<br><small>Asked {_m(r['requested'])}</small>" if r["requested"] is not None else "")
                   + (f"<br><small>Got {_m(r['received'])}{' on ' + _d(r['received_on']) if r['received_on'] else ''}</small>"
                      if r["received"] is not None or r["received_on"] else "")
                   + "</div></div></summary>")
        team = sorted({x.name for x in snap.team if x.contact_status != "Inactive"} | ({r["assigned_to"]} - {"", None}))
        hs = {x.name for x in handlers(j, snap)}
        who_opts = "<option value=''>Not assigned</option>" + "".join(
            f"<option value='{escape(n)}'{' selected' if n == r['assigned_to'] else ''}>{escape(n)}"
            f"{' (Arbitration)' if n in hs else ''}</option>" for n in team)
        val = lambda x: "" if x is None else (f"{x:g}" if isinstance(x, float) else escape(str(x)))  # noqa: E731
        form = (f"<form method=post action='/dashboard/arbitration'><input type=hidden name=action value=save>"
                f"<input type=hidden name=id value={r['id']}><div class=grid>"
                f"<div><label>Status</label><select name=status>{opts}</select></div>"
                f"<div><label>Assigned to</label><select name=assigned_to>{who_opts}</select></div>"
                f"<div><label>Date submitted</label><input type=date name=submitted_on value='{val(r['submitted_on'])}'></div>"
                f"<div><label>Amount requested</label><input name=requested inputmode=decimal placeholder='$' value='{val(r['requested'])}'></div>"
                f"<div><label>Amount received</label><input name=received inputmode=decimal placeholder='$' value='{val(r['received'])}'></div>"
                f"<div><label>Date received</label><input type=date name=received_on value='{val(r['received_on'])}'></div></div>"
                f"<label style='font-size:12px;color:#555;font-weight:600'>Why</label>"
                f"<textarea name=reason rows=2 style='width:100%'>{escape(r['reason'] or '')}</textarea>"
                "<label style='font-size:12px;color:#555;font-weight:600'>Add a note</label>"
                "<textarea name=note rows=2 style='width:100%' placeholder='Called the seller, sent photos, auction said ...'>"
                "</textarea><button>Save</button></form>")
        return f"<details id=a{r['id']}{' open' if r['status'] == TO_SUBMIT else ''}>{summary}{form}{_notes_html(j, r)}</details>"

    open_ = [r for r in rs if r["status"] in OPEN]
    open_.sort(key=lambda r: (STATUSES.index(r["status"]), r["id"]))
    closed = sorted((r for r in rs if r["status"] not in OPEN), key=lambda r: -r["id"])
    t = totals(j)
    top = (f"<div class=card><div class=tot><div><b>{int(t['open'])}</b>open</div>"
           f"<div><b style='color:#c62828'>{int(t['to_submit'])}</b>to submit</div>"
           f"<div><b>{_m(t['requested_open'])}</b>requested, still open</div>"
           f"<div><b style='color:#2e7d32'>{_m(t['received'])}</b>received so far</div></div>"
           "<p class=muted style='margin:8px 0 0'>Cars that aren't what we thought we were buying. Flag them on the "
           "check-in inspection (or below). The person assigned gets a text and a \"Submit arbitration\" item at the top "
           "of their list until the date submitted is in. A date submitted moves it to Submitted; a date or amount "
           "received moves it to Received.</p></div>")
    hs = handlers(j, snap)
    duty = ("<p style='margin:8px 0 0;font-size:14px'><b>Arbitration duty:</b> "
            + (escape(", ".join(x.name for x in hs)) if hs else
               "<b style='color:#c62828'>nobody yet</b>, so new cars go to whoever bought them")
            + ". <a href='/dashboard/people'>Set it on Settings &gt; People</a> (tick Arbitration).</p>")
    top = top[:-len("</div>")] + duty + "</div>"
    sec_open = (f"<div class=card><h3 style='margin-top:0'>Open ({len(open_)})</h3>"
                + ("".join(item(r) for r in open_) or "<p>No cars waiting on arbitration.</p>") + "</div>")
    sec_closed = (f"<div class=card><h3 style='margin-top:0'>Closed ({len(closed)})</h3>"
                  + "".join(item(r) for r in closed) + "</div>") if closed else ""
    k_yes = [c for c in snap.cars if kintone_says_yes(c) and c.id not in {r["car_id"] for r in rs}]
    sec_k = ""
    if k_yes:
        trs = "".join(
            f"<tr><td>{carcell({'car_id': c.id})}</td><td>{escape(str((c.purchase or {}).get('arb_notes') or ''))}</td>"
            f"<td><form method=post action='/dashboard/arbitration'><input type=hidden name=action value=kintone>"
            f"<input type=hidden name=car_id value='{escape(c.id)}'><button>Add to the list</button></form></td></tr>"
            for c in k_yes)
        sec_k = (f"<div class=card><h3 style='margin-top:0'>Kintone says ARB requested ({len(k_yes)})</h3><p class=muted>"
                 "These cars have Purchase ARB requested in Kintone but aren't on this list yet.</p>"
                 f"<table><tr><th>Car</th><th>ARB notes</th><th></th></tr>{trs}</table></div>")
    add = ("<div class=card><h3 style='margin-top:0'>Flag a car</h3><p class=muted>Missed it at check-in? Stock number "
           "or VIN (the last 6 works), and why.</p><form method=post action='/dashboard/arbitration'>"
           "<input type=hidden name=action value=flag><div class=grid><div><label>Stock or VIN</label>"
           "<input name=car required></div></div><textarea name=reason rows=2 style='width:100%' required "
           "placeholder='What is different from what we bought'></textarea><button>Put it on the list</button></form></div>")
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    body = f"<style>{CSS}</style><div class=arb>{fl}{top}{sec_open}{sec_k}{add}{sec_closed}</div>"
    return page("Arbitration", "Glenside Auto Sales · owners and managers", body)


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Cars > Arbitration (owners and managers)."""
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt

    @app.get("/dashboard/arbitration", response_class=HTMLResponse)
    def arb_get(req: Request, msg: str = "") -> str:
        snap, u = need(req)
        return adapt(j, render(j, snap, msg), u, "/arbitration")

    @app.post("/dashboard/arbitration")
    async def arb_post(req: Request) -> Response:
        snap, u = need(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "arbitration", form, req)
        msg = act(j, snap, u.person, form)
        anchor = f"#a{form['id']}" if form.get("action") == "save" and str(form.get("id", "")).isdigit() else ""
        return go("/dashboard/arbitration" + anchor, msg)
