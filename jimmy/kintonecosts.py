"""Bring the Kintone Vehicle Costing boxes over for the active cars (Marc, Dec 21: "We need to
bring over all the recon costs in Kintone for the active cars").

Costs through Thu Dec 17 were typed into Kintone's boxes; from Fri Dec 18 they're entered in
Jimmy (costs.py). Without this, a car bought before the cutoff shows only its Jimmy costs.

How it works
* Active cars = IN STOCK and PENDING (the cars Jimmy reads from Kintone).
* Each box with money in it (TRANSPORT, PARTS, SERVICE, BODY, PDR, DETAIL, OTHER, Credit Card)
  becomes ONE cost line on the car: type = the box (Credit Card -> type Other, paid by credit
  card, so it lands in the Credit Card box again), dated the day before the cutoff, paid to
  "Kintone (before Jimmy)", source "Kintone", no receipt (the paper is wherever it was filed).
* The vendor (Marc, Dec 21: "the costs labels that pick the vendor"): each box's vendor field
  next to it in Kintone (e.g. "Transport Vendor") fills the line's Paid to; blank -> "Kintone
  (before Jimmy)". A vendor changed in Kintone later updates Paid to in place on the next Import.
* Which Inventory field is which box (and its vendor) is found by name; an owner can pick the field per box on
  the page (saved in Jimmy's DB). Undone Sale Charges is not recon: left out on purpose.
* Never twice: a car + box that already has a live Kintone line is skipped when the amount is
  the same. When Kintone's box now says something else, the page lists it and Import voids
  the old line ("Kintone box changed") and adds the new amount, so the history stays.
  NOTE for the write-back to Kintone (not built): once Jimmy writes box totals into Kintone,
  this page must stop reading those boxes, or it would bring Jimmy's own lines back.
* Automatic (Dec 21, after stock 067520 showed no costs while waiting for someone to press Import):
  the hourly run brings every active car's boxes over, and opening a car's page brings that car's
  over first. Automatic runs only add and update; voiding a line because Kintone's box went empty
  is left to the Import button (a Kintone hiccup must never wipe lines). "Check one car" on the
  page lists what Jimmy reads for a stock number, to see why a box was missed.
* Preview first, then one Import button (owners). Nothing is written to Kintone, so it works
  in read-only mode. Every line is logged (cost_added, source Kintone) plus one
  kintone_costs_imported event.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import insert

from . import costs as C
from .models import IN_STOCK, PENDING, Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

SOURCE = "Kintone"
PAID_TO = "Kintone (before Jimmy)"
KEY_FIELD = "setting:kintone_cost_field:"
LAST = "kintone_costs:last"
NONE = "-"  # an owner's pick for "this box isn't in Kintone"
AUTO_KEY = "setting:kintone_costs_auto"  # "0" = only by the Import button

# box -> (phrases that name it, best first; words that rule a field out)
FIELDS: dict[str, tuple[tuple[tuple[str, ...], ...], tuple[str, ...]]] = {
    "Transport": ((("transport",), ("transportation",)), ("date", "status", "notes", "driver", "vendor", "type")),
    "Parts": ((("parts",), ("part",)), ("date", "status", "notes", "ordered", "vendor", "type", "number")),
    "Service": ((("service",), ("mechanical",)), ("date", "status", "notes", "last", "vendor", "type", "history")),
    "Body": ((("body",), ("body", "shop")), ("style", "type", "status", "notes", "date", "vendor", "class")),
    "PDR": ((("pdr",), ("paintless",)), ("date", "status", "notes", "vendor")),
    "Detail": ((("detail",), ("detailing",)), ("date", "status", "notes", "vendor", "details")),
    "Other": ((("other",), ("misc",), ("miscellaneous",)), ("date", "status", "notes", "description", "location")),
    "Credit Card": ((("credit", "card"), ("cc",)), ("date", "status", "notes", "fee", "number")),
}


def _num(v: Any) -> float | None:
    from .auctionsheet import _num as n
    return n(v)


def _vendor_phrases(b: str) -> tuple[tuple[str, ...], ...]:
    w = FIELDS[b][0][0]
    return tuple(w + x for x in (("vendor",), ("company",), ("paid", "to"), ("shop",), ("payee",), ("who",)))


def _numeric(snap: Snapshot, code: str) -> bool:
    """A cost box holds numbers: most cars with something in it have a number (a stray note
    like "see bill" on one car mustn't hide the whole box)."""
    vals = [v for c in snap.cars if (v := (c.details or {}).get(code)) not in (None, "")]
    return not vals or sum(_num(v) is not None for v in vals) >= 0.8 * len(vals)


def field_codes(j: "Jimmy", snap: Snapshot) -> tuple[dict[str, str], dict[str, str]]:
    """Box -> Inventory field code ('' when not found), and code -> its name in Kintone.
    Worked out once per page (it looks at every field of every car)."""
    from . import speed
    boxes, names = speed.memo(("cost_box_codes", id(snap)), lambda: (*_field_codes(j, snap), snap))[:2]
    return dict(boxes), dict(names)


def _field_codes(j: "Jimmy", snap: Snapshot) -> tuple[dict[str, str], dict[str, str]]:
    from .auctionsheet import _score, all_codes
    codes, names = all_codes(j, snap)
    out: dict[str, str] = {}
    taken: set[str] = set()
    for b, (phrases, avoid) in FIELDS.items():
        picked = j.db.get(KEY_FIELD + b) or ""
        if picked:
            out[b] = "" if picked == NONE else picked
            taken.add(picked)
    for b, (phrases, avoid) in FIELDS.items():
        if b in out:
            continue
        scored = [(s, c) for c in codes if c not in taken
                  and (s := _score(c, names.get(c, ""), phrases, avoid)) and _numeric(snap, c)]
        out[b] = min(scored)[1] if scored else ""
        if out[b]:
            taken.add(out[b])
    return {b: out[b] for b in FIELDS}, names


def vendor_codes(j: "Jimmy", snap: Snapshot) -> dict[str, str]:
    """Box -> the Inventory field naming its vendor ('' when there is none)."""
    from .auctionsheet import _score, all_codes
    codes, names = all_codes(j, snap)
    boxes, _ = field_codes(j, snap)
    taken = {c for c in boxes.values() if c}
    out: dict[str, str] = {}
    for b in FIELDS:
        picked = j.db.get(KEY_FIELD + "vendor:" + b) or ""
        if picked:
            out[b] = "" if picked == NONE else picked
            continue
        scored = [(s, c) for c in codes if c not in taken
                  and (s := _score(c, names.get(c, ""), _vendor_phrases(b), ("date", "status", "notes")))]
        out[b] = min(scored)[1] if scored else ""
        if out[b]:
            taken.add(out[b])
    return out


def _note(b: str) -> str:
    return f"Kintone {b} box"


def _imported(j: "Jimmy") -> dict[tuple[str, str], dict]:
    """(car id, box) -> the live Kintone line for it."""
    out: dict[tuple[str, str], dict] = {}
    for x in C.lines(j):
        if x["status"] == "active" and x["source"] == SOURCE and x["car_id"]:
            for b in FIELDS:
                if (x["note"] or "").startswith(_note(b)):
                    out[(x["car_id"], b)] = x
    return out


def _voided(j: "Jimmy") -> dict[tuple[str, str], dict]:
    """(car id, box) -> the latest Kintone line a person voided (not Import's own swap). Marc, Dec 21: a voided
    Kintone line must not come back on the next Import; it only comes back if Kintone's amount changes."""
    out: dict[tuple[str, str], dict] = {}
    for x in C.lines(j):
        if x["status"] == "void" and x["source"] == SOURCE and x["car_id"] \
                and not (x["void_why"] or "").startswith("Kintone box"):
            for b in FIELDS:
                if (x["note"] or "").startswith(_note(b)):
                    out[(x["car_id"], b)] = x
    return out


def active(snap: Snapshot) -> list:
    return [c for c in snap.cars if (c.status or "").upper() in (IN_STOCK, PENDING)]


def plan(j: "Jimmy", snap: Snapshot, car_id: str | None = None) -> list[dict]:
    """One row per active car with money in a box: what Import would do for each box."""
    codes, _names = field_codes(j, snap)
    vcodes = vendor_codes(j, snap)
    have = _imported(j)
    voided = _voided(j)
    rows = []
    for c in sorted(active(snap), key=lambda c: (c.stock or "")):
        if car_id and c.id != car_id:
            continue
        boxes = []
        for b, code in codes.items():
            amt = _num((c.details or {}).get(code)) if code else None
            amt = round(amt, 2) if amt else None
            vendor = str((c.details or {}).get(vcodes.get(b) or "", "") or "").strip()[:200] or PAID_TO
            old = have.get((c.id, b))
            if amt is None and old is None:
                continue
            if old is None and (vx := voided.get((c.id, b))) and amt is not None and round(vx["amount"] or 0, 2) == amt:
                what = "voided"  # a person voided it in Jimmy: Import leaves it voided
            elif old is None and amt is None:
                continue
            elif old is None:
                what = "new"
            elif amt is None:
                what = "gone"
            elif round(old["amount"] or 0, 2) == amt:
                what = "same" if (old["paid_to"] or "") == vendor else "vendor"
            else:
                what = "changed"
            boxes.append({"box": b, "amount": amt, "old": old, "what": what, "vendor": vendor})
        if boxes:
            rows.append({"car": c, "boxes": boxes})
    return rows


def _add(j: "Jimmy", car: Any, b: str, amount: float, by: str, on: str, paid_to: str = PAID_TO) -> int:
    kind, paid_by = ("Other", C.CREDIT_CARD) if b == "Credit Card" else (b, C.VENDOR_BILL)
    note = f"{_note(b)}, before Jimmy (brought over {j.today():%m/%d})"
    with j.db.engine.begin() as cx:
        lid = cx.execute(insert(C.cost_lines).values(
            ts=j.now(), car_id=car.id, written_car=car.stock or car.vin, kind=kind, paid_by=paid_by, paid_to=paid_to,
            amount=amount, paid_on=on, note=note, receipt_key="", receipt_type="", bill_line_id=None, source=SOURCE,
            added_by=by, status="active")).inserted_primary_key[0]
    j.db.log("cost_added", car_id=car.id, written_car=car.stock or car.vin, person=by, actor=by, cost=lid, kind=kind,
             paid_by=paid_by, paid_to=paid_to, amount=amount, on=on, note=note, receipt=False, source=SOURCE, box=b,
             bill_line=None)
    return lid


def run(j: "Jimmy", snap: Snapshot, by: str, car_id: str | None = None, quiet: bool = False) -> str:
    """Import: add new boxes, update changed ones, void ones Kintone emptied. Safe to press again.
    quiet = an automatic run (hourly, car page): never voids an emptied box, no record when nothing changed."""
    on = (C.start(j) - timedelta(days=1)).isoformat()
    added = changed = gone = same = vend = 0
    money = 0.0
    cars: set[str] = set()
    for r in plan(j, snap, car_id):
        car = r["car"]
        for x in r["boxes"]:
            if x["what"] in ("same", "voided") or (quiet and x["what"] == "gone"):
                same += 1
                continue
            if x["what"] == "vendor":  # same money, Kintone now names another vendor: fix Paid to in place
                with j.db.engine.begin() as cx:
                    cx.execute(C.cost_lines.update().where(C.cost_lines.c.id == x["old"]["id"]).values(paid_to=x["vendor"]))
                j.db.log("cost_paid_to", car_id=car.id, person=by, actor=by, cost=x["old"]["id"],
                         was=x["old"]["paid_to"], now=x["vendor"], source=SOURCE)
                vend += 1
                continue
            if x["old"] is not None:
                why = ("Kintone box now empty" if x["what"] == "gone" else
                       f"Kintone box changed to {C._m(x['amount'])}")
                C.void(j, x["old"]["id"], by, why)
            if x["what"] == "gone":
                gone += 1
                continue
            _add(j, car, x["box"], x["amount"], by, on, x["vendor"])
            money += x["amount"]
            cars.add(car.id)
            added += x["what"] == "new"
            changed += x["what"] == "changed"
    if quiet and not (added or changed or gone or vend):
        return ""
    j.db.put(LAST, json.dumps({"by": by, "on": j.now().isoformat(), "added": added, "changed": changed,
                               "gone": gone, "same": same, "vendors": vend, "cars": len(cars), "money": round(money, 2)}))
    j.db.log("kintone_costs_imported", person=by, actor=by, added=added, changed=changed, gone=gone, same=same, vendors=vend,
             cars=len(cars), amount=round(money, 2))
    if not (added or changed or gone or vend):
        return f"Nothing new: all {same} Kintone box amounts are already in Jimmy."
    if not (added or changed or gone):
        return f"Updated the vendor on {vend} line(s) to match Kintone."
    msg = f"Brought over {added + changed} Kintone box amount(s), {C._m(money)}, on {len(cars)} car(s)"
    if changed:
        msg += f" ({changed} updated because Kintone changed)"
    if gone:
        msg += f"; voided {gone} that Kintone now has empty"
    if vend:
        msg += f"; updated the vendor on {vend}"
    return msg + ". They show on each car's Costs card and the Costs page."


def pick(j: "Jimmy", snap: Snapshot, form: dict[str, str]) -> str:
    codes, _ = field_codes(j, snap)
    from .auctionsheet import all_codes
    known = set(all_codes(j, snap)[0])
    vcodes = vendor_codes(j, snap)
    n = 0
    for b in FIELDS:
        v = (form.get("f_" + b) or "").strip()
        if v and (v == NONE or v in known) and v != codes.get(b):
            j.db.put(KEY_FIELD + b, v)
            n += 1
        v = (form.get("v_" + b) or "").strip()
        if v and (v == NONE or v in known) and v != (vcodes.get(b) or NONE):
            j.db.put(KEY_FIELD + "vendor:" + b, v)
            n += 1
    return f"Saved {n} field pick(s)." if n else "No field changed."


def auto(j: "Jimmy", snap: Snapshot, car: Any = None) -> str:
    """Hourly run (every active car) or a car page view (that car). Never raises."""
    if (j.db.get(AUTO_KEY) or "1") == "0":
        return ""
    try:
        if not any(field_codes(j, snap)[0].values()):
            return ""  # Kintone's fields didn't load this time: try again next run
        return run(j, snap, "Jimmy", car.id if car is not None else None, quiet=True)
    except Exception as e:  # noqa: BLE001
        j.db.log("kintone_costs_failed", error=repr(e)[:500])
        return ""


SKIP_OTHER = re.compile(r"(year|mile|odometer|vin|stock|zip|phone|mmr|grade|days|count|run|lane|score|\bcr\b)")


def check_car(j: "Jimmy", snap: Snapshot, key: str) -> str:
    """What Jimmy reads in Kintone for one stock number: each box, its vendor, and every other
    field holding a money-looking number (to spot a box Jimmy didn't recognize)."""
    key = (key or "").strip()
    if not key:
        return ""
    car = C.find_car(snap, key)
    if car is None:
        return (f"<div class=card id=check><p><b>{escape(key)}</b>: no car with that stock number or VIN in Kintone "
                "right now.</p></div>")
    codes, names = field_codes(j, snap)
    vcodes = vendor_codes(j, snap)
    d = car.details or {}
    used = {c for c in list(codes.values()) + list(vcodes.values()) if c}
    trs = "".join(f"<tr><td><b>{escape(b)}</b></td><td>{escape(names.get(codes[b]) or codes[b] or '(not found)')}</td>"
                  f"<td>{escape(d.get(codes[b], '') if codes[b] else '')}</td>"
                  f"<td>{escape(d.get(vcodes[b], '') if vcodes[b] else '')}</td></tr>" for b in FIELDS)
    other = [(c, v) for c, v in sorted(d.items()) if c not in used and _num(v) not in (None, 0)
             and not SKIP_OTHER.search((names.get(c, "") + " " + c).lower())]
    ot = "".join(f"<tr><td>{escape(names.get(c, c))}</td><td>{escape(c)}</td><td>{escape(v)}</td></tr>" for c, v in other)
    st = "in stock or pending" if car in active(snap) else f"not counted: status {escape(car.status or '?')}"
    live = [x for x in C.lines(j, car.id) if x["status"] == "active"]
    return (f"<div class=card id=check><h3 style='margin-top:0'>{escape(car.stock)} "
            f"{escape(' '.join(x for x in (car.year, car.make, car.model) if x))} · {st}</h3>"
            f"<p class=muted>{len(live)} live cost line(s) in Jimmy, {C._m(sum(x['amount'] or 0 for x in live))}.</p>"
            f"<table><tr><th>Box</th><th>Kintone field</th><th>Amount in Kintone</th><th>Vendor</th></tr>{trs}</table>"
            + (f"<p style='margin-bottom:4px'><b>Other number fields on this car</b> (if one is a cost box, pick it under "
               f"\"Which Kintone field is which box\")</p><table>{ot}</table>" if ot else "") + "</div>")


# ---- page -----------------------------------------------------------------------------------
CSS = (".kco td,.kco th{padding:5px 8px;border-bottom:1px solid #eee;text-align:left;font-size:14px;vertical-align:top}"
       ".kco .num{text-align:right}.kco .new{color:#1b5e20}.kco .chg{color:#8a4b00}.kco .gone{color:#c62828}"
       ".kco .same{color:#888}.kco select{max-width:260px}")


def render_body(j: "Jimmy", snap: Snapshot, flash: str, carlink: Any, stock: str = "") -> str:
    codes, names = field_codes(j, snap)
    vcodes = vendor_codes(j, snap)
    rows = plan(j, snap)
    from .auctionsheet import all_codes
    allc = all_codes(j, snap)[0]
    h = [f"<style>{C.CSS}{CSS}</style><div class='kco cst'>"]
    if flash:
        h.append(f"<p class=flash>{escape(flash)}</p>")
    cutoff = C.start(j) - timedelta(days=1)
    h.append("<div class=card><p style='margin-top:0'><b>Bring the Kintone Vehicle Costing boxes into Jimmy</b> for every "
             f"car in stock or pending. Costs through {cutoff:%m/%d/%Y} were typed into Kintone; from "
             f"{C.start(j):%m/%d/%Y} on they're entered in Jimmy. Each box with money in it becomes one cost line on the "
             f"car, dated {cutoff:%m/%d/%Y}, in the same box, paid to the vendor Kintone names for that box "
             f"(or \"{PAID_TO}\" when it names none).</p>"
             "<p class=muted>Jimmy also brings new and changed boxes over by itself every hour, and for one car whenever its "
             "page is opened. Safe to press again: a box already brought over is skipped, and a Kintone line someone voided in Jimmy stays voided. If Kintone's amount changed, "
             "the old line is voided (it stays listed) and the new amount added. Undone Sale Charges isn't recon and is "
             "left out. Nothing is written to Kintone.</p></div>")
    # which field is which box
    opts_for = lambda b, cur=None: "".join(  # noqa: E731
        f"<option value='{escape(c)}'{' selected' if c == (codes[b] if cur is None else cur) else ''}>{escape(names.get(c) or c)}"
        f"{' (' + escape(c) + ')' if names.get(c) and names.get(c) != c else ''}</option>" for c in allc)
    fr = "".join(f"<tr><td><b>{escape(b)}</b></td><td><select name='f_{escape(b)}'>"
                 f"<option value='{NONE}'{'' if codes[b] else ' selected'}>Not in Kintone</option>{opts_for(b)}</select></td>"
                 f"<td><select name='v_{escape(b)}'><option value='{NONE}'{'' if vcodes[b] else ' selected'}>No vendor field"
                 f"</option>{opts_for(b, vcodes[b])}</select></td></tr>"
                 for b in FIELDS)
    h.append("<details class=card><summary><b>Which Kintone field is which box</b> "
             f"<span class=muted>({sum(1 for v in codes.values() if v)} of {len(FIELDS)} boxes, "
             f"{sum(1 for v in vcodes.values() if v)} vendor fields found)</span></summary>"
             "<form method=post action='/dashboard/costs/kintone/fields'><table><tr><th>Box</th><th>Amount field</th>"
             "<th>Vendor field (Paid to)</th></tr>" + fr
             + "</table><button>Save fields</button></form></details>")
    h.append("<div class=card><form method=get action='/dashboard/costs/kintone#check'><b>Check one car</b> "
             f"<input name=stock value='{escape(stock)}' placeholder='Stock # or VIN' style='width:150px'> "
             "<button>Check</button></form></div>" + check_car(j, snap, stock))
    todo = [(r, x) for r in rows for x in r["boxes"] if x["what"] not in ("same", "voided")]
    total_new = sum(x["amount"] or 0 for _r, x in todo if x["what"] != "gone")
    in_all = sum(x["amount"] or 0 for r in rows for x in r["boxes"] if x["what"] not in ("gone", "voided"))
    last = json.loads(j.db.get(LAST) or "{}")
    lastp = (f"<p class=muted>Last import by {escape(last.get('by', ''))} on {escape(str(last.get('on', ''))[:10])}: "
             f"{last.get('added', 0)} added, {last.get('changed', 0)} updated, {last.get('gone', 0)} voided.</p>") if last else ""
    btn = (f"<form method=post action='/dashboard/costs/kintone'><button>Import {len(todo)} box amount(s), "
           f"{C._m(total_new)}</button></form>") if todo else "<p><b>Everything is already in Jimmy.</b></p>"
    h.append(f"<div class=card><h3 style='margin-top:0'>{len(rows)} active car(s) with Kintone costs, "
             f"{C._m(in_all)} in all</h3>{lastp}{btn}</div>")
    tag = {"new": ("new", "to add"), "changed": ("chg", "changed"), "gone": ("gone", "now empty"), "same": ("same", "in Jimmy"),
           "vendor": ("chg", "vendor changed"), "voided": ("gone", "voided in Jimmy")}
    trs = []
    for r in rows:
        c = r["car"]
        cells = "".join(
            f"<td class=num>" + (f"<b>{C._m(x['amount'])}</b>" if x["amount"] is not None else "")
            + (f"<br><small>was {C._m(x['old']['amount'])}</small>" if x["what"] in ("changed", "gone") else "")
            + (f"<br><small>{escape(x['vendor'])}</small>" if x["vendor"] != PAID_TO and x["what"] not in ("gone", "voided") else "")
            + f"<br><small class={tag[x['what']][0]}>{tag[x['what']][1]}</small></td>"
            if x else "<td></td>"
            for x in (next((y for y in r["boxes"] if y["box"] == b), None) for b in FIELDS))
        trs.append(f"<tr><td><a href='{escape(carlink(c))}#costs'><b>{escape(c.stock or c.vin[-6:])}</b></a><br>"
                   f"<small>{escape(' '.join(x for x in (c.year, c.make, c.model) if x))}</small></td>{cells}"
                   f"<td class=num><b>{C._m(sum(x['amount'] or 0 for x in r['boxes'] if x['what'] != 'voided'))}</b></td></tr>")
    if trs:
        h.append("<div class=card style='overflow-x:auto'><table><tr><th>Car</th>"
                 + "".join(f"<th class=num>{escape(b)}</th>" for b in FIELDS) + "<th class=num>Total</th></tr>"
                 + "".join(trs) + "</table></div>")
    elif not any(codes.values()):
        h.append("<div class=card><p>Jimmy didn't find the cost box fields in Kintone. Pick them above.</p></div>")
    h.append("</div>")
    return "".join(h)


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Office > Costs > Bring over Kintone costs (owners)."""
    from fastapi.responses import HTMLResponse, Response

    from . import carpage
    from .dashboard import adapt, page

    @app.get("/dashboard/costs/kintone", response_class=HTMLResponse)
    def kco_get(req: Request, msg: str = "", stock: str = "") -> str:
        snap, u = need(req, owner=True)
        return adapt(j, page("Kintone costs", "Glenside Auto Sales · bring the Vehicle Costing boxes into Jimmy",
                             render_body(j, snap, msg, lambda c: carpage.path(j.cfg, c), stock)), u, "/costs")

    @app.post("/dashboard/costs/kintone")
    async def kco_run(req: Request) -> Response:
        snap, u = need(req, owner=True)
        edited(u, "kintone_costs", {"import": "1"}, req)
        return go("/dashboard/costs/kintone", run(j, snap, u.name))

    @app.post("/dashboard/costs/kintone/fields")
    async def kco_fields(req: Request) -> Response:
        snap, u = need(req, owner=True)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "kintone_costs", form, req)
        return go("/dashboard/costs/kintone", pick(j, snap, form))
