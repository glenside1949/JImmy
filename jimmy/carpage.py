"""One Jimmy page per car (Marc, Dec 10): Kintone stays lean and links here
for the detail. Shows where the car is (with a map pin), its recon steps,
estimates and approvals, photos, moves, whether it's on track for its Target
Run Date, and everything that happened to it.

Link: https://<jimmy>/car/<code>/<VIN>. The URL ends with the VIN (Marc); the
code before it is signed with Jimmy's secret, so knowing a VIN isn't enough
to open the page. Jimmy writes the link into the car's "Jimmy Page" field.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from html import escape
from typing import TYPE_CHECKING, Any

from . import carmap, shell
from .models import DONE, Car, Snapshot
from .todo import CSS as TODO_CSS
from .util import AVATAR, FOOTER, SPEECH_JS, fmt_date, local

if TYPE_CHECKING:
    from .engine import Jimmy


def key(car: Car) -> str:
    """What the URL ends with: the VIN, or the stock number if there's no VIN yet."""
    return (car.vin or f"stock-{car.stock}").strip().upper()


def code(cfg: Any, k: str) -> str:
    raw = hmac.new(cfg.link_secret.encode(), f"car:{k.upper()}".encode(), hashlib.sha256).digest()[:9]
    return base64.urlsafe_b64encode(raw).decode()


def path(cfg: Any, car: Car) -> str:
    k = key(car)
    return f"/car/{code(cfg, k)}/{k}"


def link(cfg: Any, car: Car) -> str:
    return cfg.public_base_url.rstrip("/") + path(cfg, car)


def find(cfg: Any, snap: Snapshot, c: str, k: str) -> Car | None:
    if not hmac.compare_digest(code(cfg, k), c or ""):
        return None
    k = k.upper()
    return next((car for car in snap.cars if key(car) == k), None)


# ---- what goes on the page --------------------------------------------------------
def position(j: "Jimmy", car: Car) -> dict | None:
    """Map pin: fresh phone GPS, else the coordinates of its current place."""
    fresh = car.gps_lat is not None and car.gps_at and (not car.location_since or car.gps_at > car.location_since)
    if fresh:
        return {"lat": car.gps_lat, "lng": car.gps_lng, "label": f"Phone GPS ({car.gps_by})" if car.gps_by else "Phone GPS"}
    place = carmap.place_for(j, carmap.locations(j), car.current_location)
    if place and place.get("lat") is not None:
        return {"lat": place["lat"], "lng": place["lng"], "label": place["name"]}
    if car.gps_lat is not None:
        return {"lat": car.gps_lat, "lng": car.gps_lng, "label": "Last phone GPS"}
    return None


def _when(j: "Jimmy", ts: Any) -> str:
    if not ts:
        return ""
    t = local(j.cfg, ts)
    return f"{fmt_date(t.date())} {t:%I:%M %p}".replace(" 0", " ")


def _m(x: Any) -> str:
    return f"${float(x):,.0f}" if x not in (None, "") else ""


FIELD_NAMES = {
    "status": "Status", "due": "Due", "original_due": "Original due", "planned_due": "Needed by", "drop_off": "Drop off",
    "completed": "Completed", "estimate": "Estimate", "estimate_status": "Estimate", "approved_estimate": "Approved",
    "ready_to_pay": "Ready to pay", "pay_by": "Pay by", "current_location": "Location", "location_type": "Location type",
    "next_destination": "Next stop", "off_track": "Off track", "days_behind": "Days behind", "waiting_on": "Waiting on",
    "done_reported": "Vendor said done", "est_ready_date": "Projected ready", "friday_slips": "Missed sales",
}
SKIP_FIELDS = {"vendor", "current_location", "location_type", "last_contact", "job_status_at", "job_status_note", "job_status_eta", "job_status_by", "location_since", "location_source", "gps_lat", "gps_lng", "gps_at", "gps_by",
               "photos_link", "jimmy_page", "off_track_reason", "before_photos", "after_photos", "approval_tier",
               "estimate_approved_at", "date_changes", "total_recon_cost", "unbilled_recon",
               "invoice_expected", "bill_status", "checkin_inspection", "final_inspection", "walkaround_video"}
MONEY_FIELDS = {"estimate", "approved_estimate", "invoice_amount"}
SKIP_EVENTS = {"bill_received", "bill_read", "bill_line_action", "mmr_entered", "inspection_rejected", "history_search", "comment_posted", "team_ask_created", "team_ask_answered", "team_ask_withdrawn", "estimate_file", "page_action", "page_opened", "link_opened", "car_page_opened", "kintone_read", "run_start", "run_end", "mirror_sync"}


def _fmt_val(v: Any) -> str:
    if v in (None, ""):
        return "blank"
    s = str(v)
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        from datetime import date
        try:
            return fmt_date(date.fromisoformat(s[:10]))
        except ValueError:
            pass
    return s


def history(j: "Jimmy", snap: Snapshot, car: Car, limit: int = 80) -> list[tuple[Any, str, str]]:
    """(when, text, kind) newest first; kind is a logsearch category."""
    from .logsearch import category
    steps = {s.id: s for s in car.steps}
    out: list[tuple[Any, str, str]] = []
    for e in j.db.events(car_id=car.id):
        kind, d = e["kind"], e["data"] or {}
        if kind in SKIP_EVENTS:
            continue
        s = steps.get(e["step_id"] or "")
        where = f"{s.type}{' at ' + s.vendor if s.vendor else ''}: " if s else ""
        who = e["actor"] or e["person"] or ""
        if kind == "field_change":
            f = d.get("field", "")
            if f in SKIP_FIELDS:
                continue
            fv = (lambda v: _m(v) if v not in (None, "") else "blank") if f in MONEY_FIELDS else _fmt_val
            text = f"{where}{FIELD_NAMES.get(f, f.replace('_', ' ').capitalize())} {fv(d.get('old'))} → {fv(d.get('new'))}"
            if who and who != "jimmy":
                text += f" ({who})"
        elif kind == "location_change":
            text = f"Moved to {d.get('to') or d.get('location') or d.get('new') or '?'}" + (
                f" ({d.get('source')})" if d.get("source") else "")
        elif kind == "location_checked":
            text = f"Still at {d.get('loc')}, checked by {who}"
        elif kind == "off_track":
            text = "Off track: " + "; ".join(d.get("reasons") or []) if d.get("reasons") else "Off track"
        elif kind in ("vendor_reassigned", "vendor_assigned"):
            text = (f"{s.type if s else 'Step'}: vendor changed from {d.get('old')} to {d.get('new')}" if d.get("old")
                    else f"{s.type if s else 'Step'}: given to {d.get('new')}") + (f" by {who}" if who else "") \
                + (f": {d.get('reason')}" if d.get("reason") else "")
        elif kind == "steps_reordered":
            text = "Step order changed to " + " → ".join(d.get("order") or []) + (f" by {who}" if who else "")
        elif kind == "run_date_moved":
            text = f"Moved from the {_fmt_val(d.get('old'))} run to {_fmt_val(d.get('new'))} by {who}: {d.get('note')}"
        elif kind == "back_on_track":
            text = "Back on track"
        elif kind == "inspection_saved":
            name = "Check-in inspection" if d.get("kind") == "checkin" else "Final inspection"
            text = (f"{name} {'passed' if d.get('outcome') == 'pass' else 'saved, waiting for its walkaround video' if d.get('outcome') == 'sending' else 'failed: ' + ', '.join(d.get('fails') or [])}"
                    f" ({who})" + (f", {len(d.get('steps_added') or [])} step(s) added" if d.get("steps_added") else "")
                    + (", walkaround video added" if d.get("video") else ""))
        elif kind == "final_video_arrived":
            text = f"Walkaround video arrived: final inspection passed ({who})"
        elif kind == "step_added":
            text = f"Step added: {d.get('type')}" + (f" for {d.get('vendor')}" if d.get("vendor") else "") \
                + (f" ({who}, from the {str(d.get('source', '')).replace('_', ' ')})" if d.get("source") else "")
        elif kind == "arb_flagged":
            text = f"Flagged for arbitration by {who} ({d.get('source', '')}): {str(d.get('reason', ''))[:120]}"
        elif kind == "arb_updated":
            ch = d.get("changes") or {}
            text = "Arbitration: " + "; ".join(
                f"{k.replace('_on', ' date').replace('_', ' ')} {_fmt_val(v.get('old')) if v.get('old') not in (None, '') else 'blank'}"
                f" → {_fmt_val(v.get('new')) if v.get('new') not in (None, '') else 'blank'}" for k, v in ch.items()) + f" ({who})"
        elif kind == "arb_evidence":
            from .arbitration import _say
            text = f"Arbitration: {_say(int(d.get('photos') or 0), bool(d.get('video')))} added ({who})"
        elif kind == "arb_note":
            text = f"Arbitration note ({who}): {str(d.get('text', ''))[:120]}"
        elif kind == "purchase_money_saved":
            from .carmoney import LABEL as _ML
            text = "Purchase and floor plan: " + ", ".join(_ML.get(f, f) for f in d.get("fields") or []) + f" updated ({who})"
        elif kind in ("purchase_doc_added", "purchase_doc_removed"):
            from .carmoney import DOC_LABEL as _DL
            text = (f"{_DL.get(d.get('doc', ''), 'Paperwork')} {'uploaded' if kind.endswith('added') else 'removed'} "
                    f"({who})")
        elif kind == "purchase_doc_opened":
            continue
        elif kind == "major_mechanical":
            text = f"Major mechanical issue sent to {e['person'] or 'the buyer'}: {d.get('details', '')[:120]}"
        else:
            text = kind.replace("_", " ").capitalize() + (f" ({who})" if who and who != "jimmy" else "")
        out.append((e["ts"], text, category(kind)))
    for m in j.db.messages(car_id=car.id):
        if car.id in (m.get("car_ids") or []):
            who = m["person"] or m["from_addr"] or "?"
            body = (m["body"] or "").replace("Jimmy at Glenside Auto Sales: ", "")
            body = body[:160] + ("…" if len(body) > 160 else "")
            arrow = {"out": f"Text to {who}", "in": f"Reply from {who}"}.get(m["direction"], f"On {who}'s list")
            out.append((m["ts"], f"{arrow}: {body}", "text" if m["direction"] in ("out", "in") else "note"))
    out.sort(key=lambda x: x[0] or 0, reverse=True)
    return out[:limit]


def controls(j: "Jimmy", snap: Snapshot, car: Car, s: Any, base: str, viewer: Any, me: str) -> str:
    from . import assign
    if s.status == DONE or not assign.can_manage(j, viewer, s):
        return ""
    form = (f"<form method=post action='{base}/act' style='margin-top:8px'>"
            f"<input type=hidden name=me value='{escape(me)}'><input type=hidden name=step value='{escape(s.id)}'>")
    out = [form + "<button name=action value=up title='Move up'>▲ Earlier</button>"
           "<button name=action value=down title='Move down'>▼ Later</button></form>",
           "<details><summary>Edit due date or notes</summary>"
           + form.replace("style='margin-top:8px'>", "style='margin-top:4px'>")
           + f"<label>Due</label><input type=date name=due value='{s.due.isoformat() if s.due else ''}'>"
           f"<label>Notes</label><textarea name=notes rows=2 style='width:100%;box-sizing:border-box;font-size:15px'>"
           f"{escape(s.notes or '')}</textarea>"
           "<button class=go name=action value=edit_step>Save</button></form></details>"]
    from . import roles
    given = roles.inhouse_of(j, s.id)
    if j.is_dept(s) and not given and not any(assign.does(v, s.type) for v in snap.vendors):
        return "".join(out)  # in-house work (Parts, Detail): order only
    picks = assign.suggest(j, snap, s, limit=0)
    others = sorted(v.name for v in snap.vendors if v.contact_status != "Inactive" and v.name not in
                    {x["vendor"] for x in picks})
    # in-house people (Internal Mechanic, Wheel, Wash, Misc, Detail) at this car's location (Marc, Dec 17)
    inh = [(v, lbl) for v, lbl in roles.inhouse_options(j, snap, car) if v != roles.INHOUSE + given] \
        if s.type.lower() != "parts" else []
    if given:
        out.append(f"<div class=d style='margin:6px 0 2px'>In-house: <b>{escape(given)}</b> does this step.</div>")
    if not picks and not others and not inh:
        return "".join(out)
    top = next((x for x in picks if x["vendor"] != s.vendor), None)
    if top and not s.vendor:
        out.append(form + f"<div class=d style='margin:6px 0 2px'>Jimmy suggests <b>{escape(top['vendor'])}</b>: "
                   f"{escape(top['why'])}</div><input type=hidden name=vendor value='{escape(top['vendor'])}'>"
                   f"<button class=go name=action value=assign>Use {escape(top['vendor'])}</button></form>")
    opts = "<option value='' disabled selected>Pick a vendor</option>" + "".join(f"<option value='{escape(x['vendor'])}'>{escape(x['vendor'])} ({escape(x['why'])})</option>"
                   for x in picks if x["vendor"] != s.vendor)
    if others:
        opts += "<optgroup label='Other vendors'>" + "".join(
            f"<option>{escape(n)}</option>" for n in others if n != s.vendor) + "</optgroup>"
    if inh:
        opts += "<optgroup label='In-house (our people)'>" + "".join(
            f"<option value='{escape(v)}'>{escape(lbl)}</option>" for v, lbl in inh) + "</optgroup>"
    confirm = (" onsubmit=\"return confirm('Move this step to the vendor you picked? Both vendors get a text and "
               "the estimate starts over.')\"") if s.vendor else ""
    out.append(f"<details><summary>{'Change vendor' if s.vendor or given else 'Pick a vendor or in-house person'}</summary>"
               + form.replace("style='margin-top:8px'>", f"style='margin-top:4px'{confirm}>")
               + f"<select name=vendor required>{opts}</select><input name=why placeholder='Why (optional)'>"
               f"<button class=go name=action value=assign>{'Reassign' if s.vendor else 'Assign'}</button>"
               "</form></details>")
    return "".join(out)


MONEY = ("price", "cost", "acv", "mmr", "payoff", "profit", "bid", "amount", "floor", "invoice", "gross", "$", "value",
         "paid", "fee", "nextgear", "loan")


def vehicle_details(j: "Jimmy", car: Car, viewer: Any) -> str:
    """Every field on the car's Inventory record, closed until tapped (Marc, Dec 13).
    Vendors don't get it; staff who aren't managers don't see money fields."""
    if not car.details or (viewer is not None and getattr(viewer, "kind", "") == "vendor"):
        return ""
    from . import search
    manager = viewer is None or search.can_edit(j, viewer)
    raw = getattr(j, "kintone_raw", None)
    try:
        names = raw.labels() if raw is not None else {}
    except Exception:  # noqa: BLE001
        names = {}
    rows = []
    from . import carmoney, soldcar
    no_sale_money = soldcar.is_sold(car) and not carmoney.can_see(j, viewer)
    hidden = getattr(j.cfg, "hidden_fields", set())
    for code, v in car.details.items():
        if code in hidden:
            continue
        label = names.get(code) or code.replace("_", " ").strip().capitalize()
        if not manager and any(m in f"{code} {label}".lower() for m in MONEY):
            continue
        if no_sale_money and any(m in f"{code} {label}".lower().replace("_", " ") for m in soldcar.SALE_MONEY):
            continue
        rows.append((label, v))
    rows.sort(key=lambda x: x[0].lower())
    kv = "".join(f"<b>{escape(k)}</b><span>{escape(v)}</span>" for k, v in rows)
    from . import addcar  # change any field on the record (Marc, Dec 30: no more Kintone)
    edit = ""
    if viewer is not None and addcar.may_edit(j, viewer):
        edit = f"<p><a href='/dashboard{escape(path(j.cfg, car), quote=True)}/fields'>Edit vehicle fields</a></p>"
    return (f"<details class=card><summary style='cursor:pointer;font-weight:600'>All vehicle details ({len(rows)})"
            f"</summary>{edit}<div class=kv style='margin-top:10px'>{kv}</div></details>")


def edit_box(j: "Jimmy", car: Car, base: str, viewer: Any, me: str) -> str:
    """Managers and owners who opened the car from their own Jimmy list (or
    found it with the search box) can fix the Target Run Date and where the
    car is. Every change is logged with their name."""
    from . import search
    if not search.can_edit(j, viewer):
        return ""
    names = [x["name"] for x in carmap.locations(j) if x.get("name")]
    if j.cfg.auction_location not in names:
        names.append(j.cfg.auction_location)
    cur = car.current_location or ""
    opts = "".join(f"<option{' selected' if n == cur else ''}>{escape(n)}</option>" for n in names)
    if cur and cur not in names:
        opts = f"<option selected>{escape(cur)}</option>" + opts
    return (f"<details style='margin-top:10px'><summary>Edit this car</summary>"
            f"<form method=post action='{base}/act'><input type=hidden name=me value='{escape(me)}'>"
            f"<label>Target Run Date (sale day: Friday, or a moved holiday sale)</label><input type=date name=target_sale "
            f"value='{car.target_sale.isoformat() if car.target_sale else ''}'>"
            f"<label>Where it is</label><select name=location>{opts}</select>"
            "<input name=location_other placeholder='Somewhere else (type or say it)'>"
            "<button class=go name=action value=edit_car>Save</button>"
            f"<div class=d style='font-size:12px'>Saved with your name ({escape(viewer.name)}) and the time, "
            "in the history below.</div></form></details>")


from .inspections import CSS as INSPECT_CSS  # noqa: E402
from .teamasks import CSS as TEAMASK_CSS  # noqa: E402
from .purchase import CSS as PURCHASE_CSS  # noqa: E402

CSS = TODO_CSS + """
main{max-width:760px}.kv{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;font-size:14px}
.kv b{color:#555;font-weight:600}.badge{display:inline-block;border-radius:12px;padding:3px 10px;font-size:13px;font-weight:600}
.ok{background:#e8f5e9;color:#2e7d32}.bad{background:#fdecea;color:#c62828}.warn{background:#fff4e5;color:#a15c00}
#map{height:220px;border-radius:8px;margin-top:8px;background:#e8ecef}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{padding:6px 5px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
th{color:#555;font-weight:600}.step{border-left:4px solid #14365d}.step.done{border-left-color:#2e7d32;opacity:.75}
.step.late{border-left-color:#c62828}.hist li{margin:4px 0;font-size:13px}.hist small{color:#777;margin-right:6px}
.pics img{height:90px}""" + TEAMASK_CSS + INSPECT_CSS + PURCHASE_CSS


def render(j: "Jimmy", snap: Snapshot, car: Car, base: str, viewer: Any = None, me: str = "",
           flash: str = "", hq: str = "", htype: str = "") -> str:
    """base is this page's own path; photos are served under it. viewer is the
    team member who opened it from their Jimmy list (me = their list code):
    managers and step managers get the vendor and order controls."""
    from . import soldcar  # a sold car keeps its page, view only (Marc, Dec 22)
    sold = soldcar.is_sold(car)
    j.db.log("car_page_opened", car_id=car.id)
    today = j.today()
    ymm = escape(" ".join(x for x in (car.year, car.make, car.model) if x))
    if sold:
        badge = soldcar.badge(car)
    elif car.off_track == "Yes":
        badge = f"<span class='badge bad'>Off track{f', {car.days_behind} day' + ('s' if car.days_behind != 1 else '') + ' behind' if car.days_behind else ''}</span>"
    elif not car.target_sale:
        badge = "<span class='badge warn'>No Target Run Date</span>"
    else:
        badge = "<span class='badge ok'>On track</span>"
    h = [f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
         f"<title>Jimmy: {ymm} #{escape(car.stock)}</title>"
         "<link rel=stylesheet href='https://unpkg.com/leaflet@1.9.4/dist/leaflet.css'>"
         "<script src='https://unpkg.com/leaflet@1.9.4/dist/leaflet.js'></script>"
         f"<style>{CSS}</style></head><body><header>{AVATAR}<h1>{ymm}"
         f"{''.join(f' <small style=font-weight:400>· {escape(x)}</small>' for x in (car.color,) if x)}</h1>"
         f"<p>Stock {escape(car.stock)} · VIN {escape(car.vin or '?')} · {escape(car.status)}"
         f"</p></header><main>"]
    if getattr(viewer, "kind", "") != "vendor":  # the page's own video (Marc, Dec 21: "all pages should have a video")
        from . import training
        h.append(training.slim_link("carpage", "the car page"))

    # ---- In stock / Pending / Sold, then the team's notes (Marc, Dec 22: "at the top of the car page with notes below it")
    money_flash = flash[len("Purchase: "):] if flash.startswith("Purchase: ") else ""  # shown in that card
    cost_flash = flash[len("Costs: "):] if flash.startswith("Costs: ") else ""  # shown in the Costs card
    check_flash = flash if flash.startswith(("Not saved yet", "Check-in saved", "Final check")) else ""  # by the inspection
    h.append("<a id=notes></a>")
    if flash and not (money_flash or cost_flash or check_flash):
        h.append(f"<p class=flash>{escape(flash)}</p>")
    from . import carstatus, teamasks
    h.append(carstatus.car_box(j, car, base, viewer, me))
    h.append(teamasks.thread_html(j, snap, car, viewer, me, base, lambda ts: _when(j, ts)))

    if sold:
        h.append(f"<p class=note style='font-size:13px;color:#555;margin:6px 4px'>{soldcar.view_note(car)}</p>")
    top = len(h)  # from here down a sold car's page has no forms
    # ---- the car's details and whether it's on track
    h.append(f"<h2>Details</h2><div class=card>{badge}<div class=kv style='margin-top:10px'>"
             f"<b>Target run</b><span>{fmt_date(car.target_sale) if car.target_sale else 'not set'}</span>"
             + ("" if sold else
                f"<b>Projected ready</b><span>{fmt_date(car.est_ready_date) if car.est_ready_date else '?'}</span>"))
    # vehicle details (Marc, Dec 13: color on cards; miles, source and buyer here and in search)
    for k, v in (("Stock #", car.stock), ("VIN", car.vin), ("Color", car.color),
                 ("Miles", f"{car.miles:,}" if car.miles is not None else ""),
                 ("Bought from", car.source), ("Buyer", car.buyer)):
        h.append(f"<b>{k}</b><span>{escape(str(v)) if v else '—'}</span>")
    if car.off_track == "Yes" and car.off_track_reason and not sold:
        h.append(f"<b>Why</b><span>{escape(car.off_track_reason)}</span>")
    if car.friday_slips:
        h.append(f"<b>Missed sales</b><span>{car.friday_slips}</span>")
    if car.purchase_date:
        h.append(f"<b>In stock</b><span>{soldcar.in_stock_line(car) if sold else f'{fmt_date(car.purchase_date)} ({(today - car.purchase_date).days} days ago)'}</span>")
    total = sum((s.approved_estimate or 0) for s in car.steps)
    if total:
        h.append(f"<b>Approved recon</b><span>{_m(total)}</span>")
    h.append("</div>")
    h.append(vehicle_details(j, car, viewer))
    if not sold:
        h.append(edit_box(j, car, base, viewer, me))
    h.append("</div>")
    from . import knownissues  # known issues not fixed at the final check: disclose at the sale (Marc, Dec 17)
    h.append(knownissues.car_card(j, car, viewer))
    if viewer is None or getattr(viewer, "kind", "") != "vendor":  # processing location (jimmy/procloc.py, Dec 17)
        from . import procloc
        h.append(procloc.car_box(j, car, base, viewer, me))
    # ---- purchase info from Kintone's Purchase Type section (Marc, Dec 14); never for vendors
    from . import purchase
    h.append(purchase.car_card(car, base, viewer))
    # ---- purchase and floor plan money + buyer's order and title (Marc, Dec 21): Owners and Billing only
    from . import carmoney
    h.append(carmoney.car_section(j, car, base, viewer, me, money_flash))
    if check_flash:
        h.append(f"<p class=flash id=iflash>{escape(check_flash)}</p>")

    # ---- check-in and final inspections (Marc, Dec 11)
    from . import inspections
    h.append(inspections.car_section(j, snap, car, base, viewer, me, lambda ts: _when(j, ts)))

    # ---- arbitration: the car isn't what we thought we bought (Marc, Dec 15); team only
    from . import arbitration
    h.append(arbitration.car_section(j, car, viewer, base, me))
    # ---- sale arbitrations: a buyer arbitrated it after we sold it, and what that cost (Dec 21); team only
    from . import salearb
    h.append(salearb.car_section(j, car, viewer, base, me))

    # ---- CR: the grade we bought it on vs the grade it's selling with (Marc, Dec 18); team only
    from . import crdrop
    h.append(crdrop.car_section(j, car, viewer, base, me))

    # ---- emails about this car that aren't invoices (Marc, Dec 19); team only
    from . import inbox
    h.append(inbox.car_section(j, car, viewer, base))
    from . import automail  # copies of the NextGear and Manheim emails Jimmy filed (Marc, Dec 25)
    h.append(automail.car_section(j, car.vin or "", viewer, base, me))

    # ---- where the days went (Marc, Dec 13)
    from . import daysplit
    h.append(daysplit.car_section(j, car, snap))

    # ---- location
    pos = position(j, car)
    h.append(f"<h2>{'Last known location' if sold else 'Where it is'}</h2><div class=card><div class=kv>"
             f"<b>Location</b><span>{escape(car.current_location or 'Unknown')}"
             f"{' (' + escape(car.location_type) + ')' if car.location_type else ''}</span>")
    if car.location_since:
        h.append(f"<b>Since</b><span>{_when(j, car.location_since)}"
                 f"{' · ' + escape(car.location_source) if car.location_source else ''}</span>")
    if car.next_destination and not sold:
        h.append(f"<b>Next stop</b><span>{escape(car.next_destination)}</span>")
    if car.gps_at:
        h.append(f"<b>Last GPS</b><span>{_when(j, car.gps_at)}{' · ' + escape(car.gps_by) if car.gps_by else ''}</span>")
    h.append("</div>")
    from . import fixloc  # anyone on the team can move the car in one tap (Marc, Dec 21)
    if not sold:
        h.append(fixloc.car_box(j, car, base, viewer, me))
    if pos:
        h.append(f"<div id=map></div><script>var P={json.dumps(pos).replace('</', '<\\/')};"
                 "window.addEventListener('load',function(){var m=document.getElementById('map');"
                 "if(!window.L){m.innerHTML='<p style=\"padding:12px\">Map unavailable. '+P.label+' ('+P.lat+', '+P.lng+')</p>';return}"
                 "var map=L.map('map').setView([P.lat,P.lng],14);L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',"
                 "{maxZoom:19,attribution:'&copy; OpenStreetMap contributors'}).addTo(map);"
                 "L.marker([P.lat,P.lng]).addTo(map).bindPopup(P.label).openPopup()});</script>"
                 f"<p style='font-size:13px;margin:6px 0 0'><a href='https://www.google.com/maps?q={pos['lat']},{pos['lng']}'>"
                 "Open in Google Maps</a></p>")
    moves = j.db.jobs(status=None, car_id=car.id)
    if moves:
        h.append("<table style='margin-top:8px'><tr><th>Move</th><th>By</th><th>Status</th></tr>")
        for mv in moves[-6:]:
            h.append(f"<tr><td>{escape(mv['from_loc'] or '?')} → {escape(mv['to_loc'] or '?')}</td>"
                     f"<td>{escape(mv['driver'] or '')}</td><td>{escape(mv['status'] or '')}"
                     f"{' ' + _when(j, mv['delivered_ts']) if mv['delivered_ts'] else ''}</td></tr>")
        h.append("</table>")
    h.append("</div>")

    # ---- recon steps
    h.append(f"<h2>Recon steps ({len([s for s in car.steps if s.status != DONE])} open)</h2>")
    if not car.steps:
        h.append(f"<div class=card>{'No recon steps on record.' if sold else 'Waiting for check-in.'}</div>")
    for s in sorted(car.steps, key=lambda s: s.order):
        late = s.status != DONE and ((s.due and s.due < today) or (s.planned_due and s.due and s.due > s.planned_due))
        cls = "done" if s.status == DONE else ("late" if late else "")
        from . import jobstatus
        st = jobstatus.current(j, car, s)
        rows = [("Status", jobstatus.tag(j, st, with_age=False) + " "
                 + escape(jobstatus.line(j, st).removeprefix(st.label).strip(" ·")))]
        hist = jobstatus.history_html(j, s.id)
        if hist:
            rows.append(("Status history", hist))
        if s.owner:
            rows.append(("Manager", escape(s.owner)))
        if s.drop_off:
            rows.append(("Drop off", fmt_date(s.drop_off)))
        if s.completed:
            rows.append(("Completed", fmt_date(s.completed)))
        elif s.due or s.planned_due:
            due = fmt_date(s.due) if s.due else "not set"
            if s.original_due and s.due and s.original_due != s.due:
                due += f" (was {fmt_date(s.original_due)}{', moved ' + str(s.date_changes) + 'x' if s.date_changes else ''})"
            rows.append(("Due", due))
            if s.planned_due:
                rows.append(("Needed by", fmt_date(s.planned_due) + " to make the run date"))
        if s.estimate is not None or s.estimate_status:
            est = _m(s.estimate) if s.estimate is not None else ""
            st = escape(s.estimate_status or "")
            rows.append(("Estimate", " · ".join(x for x in (est, st) if x)))
        if s.approved_estimate is not None:
            by = f" by {escape(s.estimate_approved_by)}" if s.estimate_approved_by else ""
            at = f" {_when(j, s.estimate_approved_at)}" if s.estimate_approved_at else ""
            rows.append(("Approved", f"{_m(s.approved_estimate)}{by}{at}"))
        if s.before_photos or s.after_photos:
            rows.append(("Photos", f"{s.before_photos} before, {s.after_photos} completed"))
        if s.done_reported and s.status != DONE:
            rows.append(("Vendor said done", fmt_date(s.done_reported) + ", waiting for completed photos"))
        if s.ready_to_pay:
            rows.append(("Ready to pay", f"{fmt_date(s.ready_to_pay)} · pay by {fmt_date(s.pay_by)}"))
        if s.slip_reason:
            rows.append(("Slip reason", escape(s.slip_reason)))
        if s.notes:
            rows.append(("Notes", escape(s.notes)))
        title = escape(s.type) + (f" at {escape(s.vendor)}" if s.vendor else "")
        h.append(f"<div class='card step {cls}' id='step-{escape(s.id)}'><div class=t>{title}</div><div class=kv style='margin-top:6px'>"
                 + "".join(f"<b>{k}</b><span>{v}</span>" for k, v in rows) + "</div>"
                 + ("" if sold else controls(j, snap, car, s, base, viewer, me)) + "</div>")
    if car.steps and viewer is None and not sold:
        h.append("<p style='font-size:12px;color:#777;margin:4px'>Managers: open this car from your Jimmy list "
                 "(or find it with the search box there) to edit it, change a vendor or the step order.</p>")

    # ---- last stop: every car ends at the auction (Marc, Dec 10)
    from .transport import last_stop
    ls = last_stop(j, car)
    done = ls["state"] == "At the auction"
    if sold:  # nothing left to drive
        rows, done = [("Status", "Sold" + (f" {fmt_date(car.sold_date)}" if car.sold_date else ""))], True
    else:
        rows = [("Status", escape(ls["state"]))]
    if sold:
        pass
    elif ls["by"]:
        rows.append(("Drive by", f"{fmt_date(ls['by'])} (sale {fmt_date(ls['sale'])})"))
    else:
        rows.append(("Drive by", "set once the Target Run Date is entered"))
    h.append(f"<div class='card step{' done' if done else ''}' style='border-left-color:#2e7d32'><div class=t>"
             f"Last stop: {escape(ls['to'])}</div><div class=kv style='margin-top:6px'>"
             + "".join(f"<b>{k}</b><span>{v}</span>" for k, v in rows) + "</div></div>")

    # ---- estimates
    ests = j.db.estimates(car_id=car.id)
    if ests:
        steps = {s.id: s for s in car.steps}
        h.append("<h2>Estimates and approvals</h2><div class=card><table><tr><th>Step</th><th>Vendor</th>"
                 "<th>Amount</th><th>Status</th><th>Decided</th></tr>")
        for e in sorted(ests, key=lambda e: e["id"]):
            s = steps.get(e["step_id"])
            kind = {"supplement": " (change)", "second_quote": " (2nd quote)"}.get(e["kind"] or "", "")
            dec = f"{escape(e['decided_by'] or '')} {_when(j, e['decided_ts'])}".strip()
            f = f" <a href='{base}/est/{e['id']}'>file</a>" if e["file_key"] else ""
            h.append(f"<tr><td>{escape(s.type if s else '')}{kind}</td><td>{escape(e['vendor'] or '')}</td>"
                     f"<td>{_m(e['amount'])}{f}</td><td>{escape(e['status'] or '')}</td><td>{dec}</td></tr>")
            if e["description"]:
                h.append(f"<tr><td></td><td colspan=4 style='color:#555'>{escape(e['description'][:300])}</td></tr>")
        h.append("</table></div>")

    # ---- forwarded invoices and bills (Marc, Dec 14), each with a copy of the paper
    from . import bills
    h.append(bills.car_section(j, car, base))

    # ---- small recon costs: credit card receipts and other costs (Marc, Dec 17)
    from . import costs
    h.append(costs.car_section(j, car, base, viewer, me, cost_flash))

    # ---- Manheim and NextGear money from uploaded statements (Marc, Dec 17): Owners only
    from . import statements
    h.append(statements.car_section(j, car, viewer))
    from . import dealjacket  # Deal Jacket Closing: money owed on this car's sale (Owners and Billing, Dec 21)
    h.append(dealjacket.car_section(j, car, viewer))

    # ---- photos
    pics = [p for p in j.db.photos(car_id=car.id) if p["phase"] not in ("checkin", "final", "arb")]  # those show under Inspections / Arbitration
    if pics:
        steps = {s.id: s for s in car.steps}
        h.append("<h2>Photos</h2>")
        by: dict[tuple[str, str], list[dict]] = {}
        for p in pics:
            by.setdefault((p["step_id"], p["phase"]), []).append(p)
        for (sid, phase), ps in by.items():
            s = steps.get(sid)
            name = f"{s.type}{' at ' + s.vendor if s.vendor else ''}" if s else "Other"
            h.append(f"<div class=card><div class=t>{escape(name)}: {'completed' if phase == 'after' else 'before'} "
                     f"({len(ps)})</div><div class=pics>"
                     + "".join(f"<a href='{base}/photo/{p['id']}'><img src='{base}/photo/{p['id']}'></a>" for p in ps)
                     + "</div></div>")

    if sold:
        h[top:] = [soldcar.view_only("".join(h[top:]))]
    # ---- history
    from . import logsearch
    pq = logsearch.parse(hq, j.today(), htype)
    hist = history(j, snap, car, limit=80 if pq.empty and not sold else 1000)
    total = len(hist)
    if not pq.empty:
        hist = [x for x in hist if logsearch.matches(pq, local(j.cfg, x[0]).date() if x[0] else None, x[2], x[1])]
        j.db.log("history_search", car_id=car.id, person=viewer.name if viewer else None, q=hq, kind=htype,
                 found=len(hist))
    h.append(f"<h2 id=history>History</h2><div class=card><style>{logsearch.CSS}</style>"
             + logsearch.box(base, hq, pq.kind or htype, {"me": me}, anchor="#history",
                             hint="Search this car: estimate, Keystone, texts to Joey, last week…")
             + logsearch.note(pq, len(hist), total, f"{base}{'?me=' + escape(me) if me else ''}#history"))
    if hist:
        h.append("<ul class=hist style='padding-left:18px;margin:0'>"
                 + "".join(f"<li><small>{_when(j, ts)}</small>{escape(t)}</li>" for ts, t, _ in hist) + "</ul>")
    else:
        h.append("Nothing matches." if not pq.empty else "Nothing yet.")
    h.append("</div>")

    # ---- the Manheim post-auction sales report, every field, closed until tapped (Marc, Dec 22): Owners and Billing
    from . import salesreport
    h.append(salesreport.section(j, car.vin, viewer))
    from .inspections import JS as INSPECT_JS, OPEN_JS as INSPECT_OPEN_JS
    h.append(f"</div></main>{FOOTER}{SPEECH_JS}{INSPECT_JS}{INSPECT_OPEN_JS}{shell.staff_extras()}</body></html>")
    page = "".join(h)
    if viewer is not None and me:  # opened from their own Jimmy list: a pinned way back (Dec 21)
        page = shell.add_back_bar(page, f"/t/{me}", run=getattr(viewer, "kind", "") == "team")
    return page


def act(j: "Jimmy", snap: Snapshot, car: Car, p: Any, form: dict[str, str]) -> tuple[str, str]:
    """One button or form on a car page (from someone's list or the dashboard).
    Logged with who did it. Returns (message to show, page anchor)."""
    from . import assign
    s = next((x for x in car.steps if x.id == form.get("step")), None)
    action = form.get("action", "")
    j.db.log("page_action", person=p.name, page="car", car_id=car.id, step_id=s.id if s else None,
             action=action, fields={k: v for k, v in form.items() if k != "me"})
    from . import search, teamasks
    if action == "comment":
        msg = teamasks.post(j, snap, p, car, form.get("body", ""), form.get("due", ""))
    elif action == "answer_ask":
        try:
            ask_id = int(form.get("ask", ""))
        except ValueError:
            ask_id = 0
        msg = teamasks.answer(j, snap, p, ask_id, form.get("answer", ""), done=form.get("done") == "1")
    elif action == "edit_car":
        msg = search.edit_car(j, snap, p, car, form)
    elif action == "move_car":
        from . import fixloc
        msg = fixloc.car_act(j, snap, car, p, form)
    elif action == "car_status":
        from . import carstatus
        msg = carstatus.car_act(j, car, p, form)
    elif action == "came_back":
        from . import cameback
        msg = cameback.act(j, snap, car, p, form)
    elif action == "procloc":
        from . import procloc
        msg = procloc.act(j, car, p, form)
    elif s is None:
        msg = "That step isn't on this car any more."
    elif action in ("up", "down"):
        msg = assign.move(j, snap, p, car, s, action)
    elif action == "assign":
        j._in_reply_to = p.name
        try:
            msg = assign.assign(j, snap, p, car, s, form.get("vendor", ""), form.get("why", ""))
        finally:
            j._in_reply_to = None
    elif action == "edit_step":
        msg = search.edit_step(j, snap, p, car, s, form)
    else:
        msg = "Unknown action."
    # the message shows at the top of the page, right above Status and the notes
    return msg, "#notes" if action in ("comment", "answer_ask") else ""
