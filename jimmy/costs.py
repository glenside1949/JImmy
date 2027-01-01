"""Small recon costs (Marc, Dec 17: "Ideally everything is from a vendor and approved. That
doesn't happen on a lot of little costs. We have girls that track down credit card receipts
and other items. I need a way to add those costs and catalog them as any vendor type and then
add: credit card.")

Cutoff (Marc, Dec 17): costs through Thu Dec 17 stay in Kintone; every cost from Fri Dec 18 on
is entered here, never typed into Kintone's Vehicle Costing boxes again.

How it works
* A cost line = car, type (the vendor types: Transport, Parts, Service, Body, PDR, Detail,
  Other), paid by (Credit card, Vendor bill, Cash / check), paid to, amount, receipt date,
  note and the receipt (photo or PDF; required when paid by credit card).
* Three ways in:
    - the car page: "Add a cost" (team with the Costs duty, managers and owners);
    - Costs page (dashboard Office > Costs, or /t/<code>/costs from the person's own list):
      a quick-entry grid for a stack of receipts, one row per receipt and car; a receipt
      for several cars is attached once and "same receipt as the row above" on the rest;
    - receipts forwarded to Jimmy (text or email, bills.py) since the cutoff show on the
      Costs page with one button to turn each into a cost line.
* Kintone boxes: each line belongs to one Vehicle Costing box. Lines paid by credit card go
  in the Credit Card box (how the office does it today); the rest go in their type's box.
  The Costs page and the car page show the totals per box. Writing them to Kintone comes
  with the field codes (box_totals() is what will be written).
* No car with that stock number yet (Marc, Dec 17: "allow them to enter a cost but it stays
  on a list of no matches. That list then will keep checking for stock numbers ... that would
  show us if we're getting billed for things that are not ours"): the line is saved with the
  number as typed and sits on the Costs page's "No match yet" list. Every hourly run and every
  Costs page view checks it again (stock number, VIN, last 6 of the VIN) and files it to the
  car once it shows up. "Not ours" voids it with that reason, so it stays countable.
* Type-ahead: the car box suggests every car in Kintone (sold ones too: bills come late),
  and Paid to suggests vendors from the Vendors list and stores already used; anything typed
  is still allowed.
* Nothing is ever erased: a wrong line is voided with who, when and why, and stays listed.
  Every add and void is logged (cost_added / cost_voided), so it's in the nightly backup.
* Same car + amount + date + paid to as another live line: saved, but marked "possible
  duplicate" in red until someone voids one of them.
* Vendors never see cost lines. Everything lives in Jimmy's own database (table
  cost_lines), so it works in read-only mode too.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata
from .models import Car, Snapshot
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

TYPES = ("Transport", "Parts", "Service", "Body", "PDR", "Detail", "Other")
CREDIT_CARD, VENDOR_BILL, CASH = "Credit card", "Vendor bill", "Cash / check"
PAID_BY = (CREDIT_CARD, VENDOR_BILL, CASH)
# Kintone Vehicle Costing boxes, in the order Kintone shows them (Marc's screenshot, Dec 17)
BOXES = ("Transport", "Parts", "Service", "Body", "PDR", "Detail", "Other", "Credit Card")
START_KEY = "setting:costs_start"
DEFAULT_START = "2026-12-18"  # Marc, Dec 17: "the cutoff is tonight"
ROWS = 6  # rows on the quick-entry grid

cost_lines = Table(
    "cost_lines",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),  # when it was added
    Column("car_id", String(64), index=True),  # "" until the typed stock number matches a car
    Column("written_car", String(64)),  # the stock number or VIN as typed
    Column("kind", String(20)),  # Transport / Parts / Service / Body / PDR / Detail / Other
    Column("paid_by", String(20)),  # Credit card / Vendor bill / Cash / check
    Column("paid_to", String(200)),
    Column("amount", Float),
    Column("paid_on", String(10)),  # receipt date, YYYY-MM-DD
    Column("note", Text),
    Column("receipt_key", String(400)),
    Column("receipt_type", String(64)),
    Column("bill_line_id", Integer, index=True),  # made from a forwarded receipt (bills.py)
    Column("source", String(20)),  # car page / costs page / forwarded
    Column("added_by", String(200)),
    Column("status", String(10), index=True),  # active / void
    Column("void_by", String(200)),
    Column("void_ts", DateTime(timezone=True)),
    Column("void_why", Text),
)


# ---- storage --------------------------------------------------------------------------------
def lines(j: "Jimmy", car_id: str | None = None, ids: list[int] | None = None, live: bool = False) -> list[dict]:
    if not car_id and not ids and not live:
        from . import speed
        return speed.rows("cost_lines", lambda: _lines(j))
    out = _lines(j, car_id, ids)
    return [x for x in out if x["status"] == "active"] if live else out


def _lines(j: "Jimmy", car_id: str | None = None, ids: list[int] | None = None) -> list[dict]:
    q = select(cost_lines).order_by(cost_lines.c.id)
    if car_id:
        q = q.where(cost_lines.c.car_id == car_id)
    if ids:
        q = q.where(cost_lines.c.id.in_(ids))
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(q)]


def get(j: "Jimmy", lid: int) -> dict | None:
    return next(iter(lines(j, ids=[lid])), None)


def start(j: "Jimmy") -> date:
    """First day costs are entered in Jimmy instead of Kintone."""
    try:
        return date.fromisoformat(j.db.get(START_KEY) or DEFAULT_START)
    except ValueError:
        return date.fromisoformat(DEFAULT_START)


def box(line: dict) -> str:
    """The Kintone Vehicle Costing box a line adds to."""
    return "Credit Card" if line["paid_by"] == CREDIT_CARD else (line["kind"] if line["kind"] in TYPES else "Other")


def box_totals(j: "Jimmy", car_id: str) -> dict[str, float]:
    """Live cost lines per Kintone box for one car (only boxes with money in them)."""
    out: dict[str, float] = {}
    for x in lines(j, car_id, live=True):
        out[box(x)] = round(out.get(box(x), 0) + (x["amount"] or 0), 2)
    return {b: out[b] for b in BOXES if b in out}


def total(j: "Jimmy", car_id: str) -> float:
    return round(sum(box_totals(j, car_id).values()), 2)


# ---- who ------------------------------------------------------------------------------------
def handles(j: "Jimmy", p: Any) -> bool:
    """Has the Costs duty: ticked on Settings > People, or a Team tab role of Costs / Office."""
    if p is None or getattr(p, "kind", "") != "team" or getattr(p, "contact_status", "") == "Inactive":
        return False
    if getattr(p, "tags", None):  # role tags (jimmy/roles.py, Dec 17): Billing adds and voids costs
        return "Billing" in p.tags
    if (p.role or "").strip().lower() in ("costs", "office", "bookkeeper", "accounting", "billing"):
        return True
    from . import people
    return "costs" in (people.profile(j, p).get("inspects") or [])


def can_edit_costs(j: "Jimmy", p: Any) -> bool:
    """The one gate for adding and voiding costs (pages, car page, routes). Owners, Admins,
    Managers and people with the Costs duty today; the roles work extends it (e.g. Billing),
    so never check role strings for costs anywhere else."""
    if p is None or getattr(p, "kind", "") != "team":
        return False
    return (p.role or "").lower() in ("owner", "admin", "manager") or handles(j, p)


# ---- adding and voiding ---------------------------------------------------------------------
def _money(s: Any) -> float | None:
    s = str(s or "").replace("$", "").replace(",", "").strip()
    if not s:
        return None
    v = round(float(s), 2)
    return v


def _date(s: str, default: date) -> str:
    s = (s or "").strip()
    if not s:
        return default.isoformat()
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        m = re.match(r"^(\d{1,2})/(\d{1,2})(?:/(\d{2}|\d{4}))?$", s)
        if not m:
            raise
        y = int(m.group(3) or default.year)
        return date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2))).isoformat()


def find_car(snap: Snapshot, key: str) -> Car | None:
    from .arbitration import find_car as _f
    return _f(snap, key)


def store(j: "Jimmy", blob: bytes, ctype: str) -> str:
    sha = hashlib.sha256(blob).hexdigest()
    ext = {"image/png": "png", "image/heic": "heic", "image/gif": "gif", "application/pdf": "pdf",
           "image/webp": "webp"}.get(ctype, "jpg")
    key = f"costs/{j.now():%Y-%m}/{sha[:24]}.{ext}"
    j.photo_store.put(key, blob, ctype)
    return key


def add(j: "Jimmy", car: Car | None, by: str, fields: dict[str, str], receipt: tuple[bytes, str] | None = None,
        source: str = "car page", receipt_key: str = "", receipt_type: str = "",
        bill_line_id: int | None = None) -> tuple[int | None, str]:
    """Save one cost line. Returns (id, message); id None when it wasn't saved."""
    kind = (fields.get("kind") or "").strip()
    paid_by = (fields.get("paid_by") or "").strip()
    if kind not in TYPES:
        return None, "Pick a type (Transport, Parts, Service, Body, PDR, Detail or Other)."
    if paid_by not in PAID_BY:
        return None, "Pick how it was paid."
    try:
        amount = _money(fields.get("amount"))
    except ValueError:
        return None, "The amount must be a number, like 84.17."
    if amount is None or amount == 0:
        return None, "Enter the amount."
    if abs(amount) > 25000:
        return None, "That amount looks too big for a small cost. Check it, or enter it as a vendor estimate."
    try:
        on = _date(fields.get("on", ""), j.today())
    except ValueError:
        return None, "The date must look like 12/18/2026."
    if receipt is not None:
        receipt_key, receipt_type = store(j, *receipt), receipt[1]
    if paid_by == CREDIT_CARD and not receipt_key:
        return None, "Credit card costs need the receipt: take a photo of it."
    paid_to = (fields.get("paid_to") or "").strip()[:200]
    note = (fields.get("note") or "").strip()[:1000]
    written = (fields.get("car") or "").strip().upper()[:64] if car is None else (car.stock or car.vin)
    if car is None and not written:
        return None, "Type the stock number."
    now = j.now()
    with j.db.engine.begin() as c:
        lid = c.execute(insert(cost_lines).values(
            ts=now, car_id=car.id if car else "", written_car=written, kind=kind, paid_by=paid_by, paid_to=paid_to, amount=amount, paid_on=on, note=note,
            receipt_key=receipt_key or "", receipt_type=receipt_type or "", bill_line_id=bill_line_id,
            source=source, added_by=by, status="active")).inserted_primary_key[0]
    j.db.log("cost_added", car_id=car.id if car else None, written_car=written, person=by, actor=by, cost=lid, kind=kind, paid_by=paid_by,
             paid_to=paid_to, amount=amount, on=on, note=note, receipt=bool(receipt_key), source=source,
             box=box({"kind": kind, "paid_by": paid_by}), bill_line=bill_line_id)
    dup = twin(j, lid)
    if car is None:
        return lid, (f"Saved {_m(amount)} {kind.lower()} for \"{written}\" on the No match yet list: no car has that "
                     "stock number yet. Jimmy keeps checking and files it when the car shows up.")
    msg = f"Added {_m(amount)} {kind.lower()} ({paid_by.lower()}) to {car.stock or car.vin[-6:]}."
    if dup:
        msg += f" It looks like line #{dup['id']} (same car, amount, date and store): void one if it's the same receipt."
    return lid, msg


def twin(j: "Jimmy", lid: int) -> dict | None:
    """Another live line with the same car, amount, date and paid to."""
    from . import speed
    if speed.active():  # drawing a page: sort every line once, not two reads per line shown
        by_id, alike = speed.memo("cost_twins", lambda: _twins(lines(j)))
        x = by_id.get(lid)
        return next((dict(y) for y in alike.get(_same(x), ()) if y["id"] != lid), None) if x else None
    x = get(j, lid)
    if x is None or x["status"] != "active" or not x["car_id"]:
        return None
    return next((y for y in lines(j, x["car_id"], live=True) if y["id"] != lid and _same(y) == _same(x)), None)


def _same(x: dict) -> tuple:
    return x["car_id"], x["amount"], x["paid_on"], (x["paid_to"] or "").strip().lower()


def _twins(every: list[dict]) -> tuple[dict, dict]:
    by_id = {x["id"]: x for x in every if x["status"] == "active" and x["car_id"]}
    alike: dict[tuple, list[dict]] = {}
    for x in by_id.values():
        alike.setdefault(_same(x), []).append(x)
    return by_id, alike


def void(j: "Jimmy", lid: int, by: str, why: str) -> str:
    x = get(j, lid)
    if x is None:
        return "That cost line isn't there."
    if x["status"] != "active":
        return f"Line #{lid} was already voided."
    why = (why or "").strip()[:500]
    if not why:
        return "Say why it's being voided (duplicate, wrong car, refunded ...)."
    with j.db.engine.begin() as c:
        c.execute(cost_lines.update().where(cost_lines.c.id == lid).values(
            status="void", void_by=by, void_ts=j.now(), void_why=why))
    j.db.log("cost_voided", car_id=x["car_id"], person=by, actor=by, cost=lid, amount=x["amount"], why=why)
    return f"Voided line #{lid} ({_m(x['amount'])}). It stays listed, crossed out."


def unmatched(j: "Jimmy") -> list[dict]:
    return [x for x in lines(j) if x["status"] == "active" and not x["car_id"]]


def _file_to(j: "Jimmy", x: dict, car: Car, by: str, how: str) -> None:
    with j.db.engine.begin() as c:
        c.execute(cost_lines.update().where(cost_lines.c.id == x["id"]).values(car_id=car.id))
    j.db.log("cost_matched", car_id=car.id, person=by, actor=by, cost=x["id"], written_car=x["written_car"],
             amount=x["amount"], how=how)


K_HELD = "costs:held"  # {line id: the other line's id}: probably a double, so a person decides


def recheck(j: "Jimmy", snap: Snapshot, sold: bool = False) -> int:
    """File each No match yet line to its car once Kintone has the stock number. Returns how many. sold (the hourly run):
    look among the sold cars and the ones with a blank Status too, and add the cost there (Marc, Dec 31: "I want them added
    by jimmy"), unless that car already has the same amount from the same vendor."""
    from . import offlist
    n = 0
    held = json.loads(j.db.get(K_HELD) or "{}")
    for x in unmatched(j):
        car = find_car(snap, x["written_car"] or "")
        if car is not None:
            _file_to(j, x, car, "Jimmy", "stock number showed up in Kintone")
            n += 1
        elif sold:
            car = offlist.find(j, snap, x["written_car"] or "")
            if car is None:
                continue
            other = next((y for y in lines(j, car.id, live=True) if y["amount"] == x["amount"] and _same_store(x, y)), None)
            if other is not None:
                held[str(x["id"])] = other["id"]
                j.db.put(K_HELD, json.dumps(held))
                continue
            _file_to(j, x, car, "Jimmy", f"car is off the stock list: {offlist.words(car)}")
            n += 1
    return n


def _same_store(x: dict, y: dict) -> bool:
    a, b = (re.sub(r"[^a-z0-9]", "", (z["paid_to"] or "").lower()) for z in (x, y))
    return not a or not b or a in b or b in a


def not_ours(j: "Jimmy") -> list[dict]:
    return [x for x in lines(j) if x["status"] == "void" and not x["car_id"] and x["void_why"] == "Not ours"]


K_OURS = "costs:ours"  # {line id: car id, "" when no car has the number}: Not ours lines that were looked up


def check_not_ours(j: "Jimmy", snap: Snapshot) -> None:
    """Lines marked Not ours when Jimmy couldn't find sold cars yet: look each number up once, for a person to put back."""
    from . import offlist
    seen = json.loads(j.db.get(K_OURS) or "{}")
    for x in not_ours(j):
        if str(x["id"]) not in seen:
            car = offlist.find(j, snap, x["written_car"] or "")
            seen[str(x["id"])] = car.id if car is not None else ""
            j.db.put(K_OURS, json.dumps(seen))


def put_back(j: "Jimmy", snap: Snapshot, by: str, form: dict[str, str]) -> str:
    """A person says a Not ours line is for our car after all."""
    from . import offlist
    x = next((x for x in not_ours(j) if str(x["id"]) == str(form.get("id", ""))), None)
    cid = json.loads(j.db.get(K_OURS) or "{}").get(str(form.get("id", "")))
    car = offlist.own(j, snap, [cid]).car(cid) if x is not None and cid else None
    if car is None:
        return "That line isn't there any more."
    with j.db.engine.begin() as c:
        c.execute(cost_lines.update().where(cost_lines.c.id == x["id"]).values(status="active", void_by=None, void_ts=None, void_why=None))
    _file_to(j, x, car, by, "was marked Not ours; the car is ours")
    return f"Added {_m(x['amount'])} to {car.stock}."


def match(j: "Jimmy", snap: Snapshot, by: str, form: dict[str, str]) -> str:
    """A person files a No match yet line to a car by hand (a typo in the stock number)."""
    x = get(j, int(form["id"])) if str(form.get("id", "")).isdigit() else None
    if x is None or x["status"] != "active" or x["car_id"]:
        return "That line isn't on the No match yet list."
    from . import offlist
    car = offlist.find(j, snap, form.get("car", ""))
    if car is None:
        return f"No car with stock or VIN \"{form.get('car', '').strip()}\" either."
    _file_to(j, x, car, by, f"matched by hand (typed {x['written_car']})")
    return f"Filed {_m(x['amount'])} to {car.stock}{f' ({offlist.words(car)})' if offlist.off(car) else ''}."


def forwarded(j: "Jimmy", snap: Snapshot) -> list[tuple[dict, dict, Car]]:
    """Receipts and bills forwarded to Jimmy since the cutoff, filed to a car, with no recon
    step and no cost line made from them yet: (bill line, paper, car). Invoices already paid
    are listed even with a recon step: they don't go to Bill.com, so this is where they're costed."""
    from . import bills
    used = {x["bill_line_id"] for x in lines(j) if x["bill_line_id"] and x["void_why"] != MOVED}
    from . import offlist
    gone = offlist.known(j)
    first = start(j)
    out = []
    for ln in bills.lines(j, status="filed"):
        if ln["id"] in used or ln["doc_type"] == "statement":
            continue
        d = bills.doc(j, ln["doc_id"])
        if ln["step_id"] and (d is None or bills.paid_state(d) != "paid"):
            continue
        car = snap.car(ln["car_id"] or "") or (gone.get(ln["car_id"]) if "off the stock list" in (ln["how"] or "") else None)
        if d is None or car is None or local(j.cfg, d["ts"]).date() < first:
            continue
        out.append((ln, d, car))
    return out


def paid_by_for(d: dict) -> str:
    """How a paid invoice was paid, as a Paid by choice ("" when the paper doesn't say)."""
    from .bills import paid_how
    return {"card": CREDIT_CARD, "check": CASH, "cash": CASH}.get(paid_how(d), "")


def kind_for(snap: Snapshot, ln: dict, d: dict | None = None) -> str:
    """The cost type of a filed line: its recon step's type, else Parts for eBay and Amazon, else the one kind of work
    that vendor does, else what the receipt says it was for (d)."""
    from . import bills, stores

    def of(t: str) -> str:
        t = (t or "").strip().lower()
        t = STEP_KINDS.get(t, t)
        return next((k for k in TYPES if k.lower() == t), "")
    found = snap.step(ln["step_id"]) if ln.get("step_id") else None
    kind = of(found[1].type) if found else ""
    if kind or stores.named(ln.get("vendor_key")):
        return kind or "Parts"
    if d is None:
        return ""
    v = bills.find_vendor(snap, d.get("vendor") or "")
    does = {of(t) for t in v.step_types} if v else set()
    return (does.pop() if len(does) == 1 else "") or of((d.get("reading") or {}).get("category") or "")


# recon step types that aren't spelled like a cost type
STEP_KINDS = {"bodyshop": "body", "body shop": "body", "mechanical": "service", "transport": "transport",
              "shipping": "transport", "detailing": "detail"}


MOVED = "The receipt was taken off this car"  # voided, and may be added again on the right one
AUTO_FROM = date(2026, 12, 29)  # receipts kept from this day on are added even if they were filed before this code


def of_doc(j: "Jimmy", doc_id: int) -> list[dict]:
    """Live cost lines made from this paper."""
    from . import bills
    ids = {x["id"] for x in bills.lines(j, doc_id=doc_id)}
    return [x for x in _lines(j) if x["status"] == "active" and x["bill_line_id"] in ids]


def _pay(d: dict) -> tuple[str, str]:
    """(Paid by, note) for an invoice's cost line. Not paid, or not sure yet: a vendor bill."""
    from . import bills
    if bills.paid_state(d) != "paid":
        return VENDOR_BILL, ""
    how = paid_by_for(d)
    return (how, "") if how else (CREDIT_CARD, "receipt doesn't say how it was paid, so Jimmy put credit card")


def from_doc(j: "Jimmy", snap: Snapshot, doc_id: int, by: str) -> str:
    """Every invoice or receipt filed to a car becomes a cost on it: the amount, the vendor, the type and how it was
    paid, with the paper as the receipt (Marc, Dec 29: "I don't want Jimmy just to file it to the car. I want the
    number of the receipt added as a cost and the vendor selected"). Never twice: one cost per line, and not when the
    same amount is already typed on the car (that one waits on the Costs page). Returns what was added, in words."""
    from . import bills, stores
    d = bills.doc(j, doc_id)
    if d is None or d["doc_type"] != "invoice" or not d["vendor"] or local(j.cfg, d["ts"]).date() < start(j):
        return ""
    used = {x["bill_line_id"] for x in _lines(j) if x["bill_line_id"] and x["void_why"] != MOVED}
    added, held, one = [], [], ""
    for ln in bills.lines(j, doc_id=doc_id, status="filed"):
        car = snap.car(ln["car_id"] or "")
        kind = kind_for(snap, ln, d)
        if ln["id"] in used or car is None or not ln["amount"] or not kind:
            continue
        typed = next((x for x in lines(j, car.id, live=True) if not x["bill_line_id"]
                      and abs((x["amount"] or 0) - ln["amount"]) < 0.005), None)
        if typed is not None:
            held.append(f"{car.stock} already has a {_m(ln['amount'])} cost, so I didn't add it again. "
                        "If it's a different one, add it on the Costs page.")
            continue
        paid_by, why = _pay(d)
        vendor = stores.named(d["vendor"]) or d["vendor"]
        note = "; ".join(x for x in (ln["description"], why) if x)
        lid, _msg = add(j, car, by, {"kind": kind, "paid_by": paid_by, "paid_to": vendor, "amount": str(ln["amount"]),
                                     "on": d["doc_date"] or "", "note": note},
                        source="receipt", receipt_key=d["storage_key"], receipt_type=d["content_type"],
                        bill_line_id=ln["id"])
        if lid is not None:
            added.append(f"{_m(ln['amount'])} to {car.stock}")
            one = f"{kind if kind == 'PDR' else kind.lower()}, {vendor}, {paid_by.lower()}"
    if not added:
        return " ".join(held)
    if len(added) == 1:
        what = f"a cost: {added[0]}, {one}"
    else:
        what = f"{len(added)} costs: {', '.join(added[:6])}" + (f" and {len(added) - 6} more" if len(added) > 6 else "")
    return " ".join([f"Added {what}."] + held)


def paid_changed(j: "Jimmy", d: dict, by: str) -> None:
    """A person said whether it's paid: the cost already made from it moves to the right box."""
    want = _pay(d)[0]
    for x in of_doc(j, d["id"]):
        if x["paid_by"] != want:
            with j.db.engine.begin() as c:
                c.execute(update(cost_lines).where(cost_lines.c.id == x["id"]).values(paid_by=want))
            j.db.log("cost_paid_by_changed", car_id=x["car_id"], person=by, actor=by, cost=x["id"], old=x["paid_by"], new=want)


def take_off(j: "Jimmy", bill_line: int, by: str) -> None:
    """The receipt was on the wrong car: its cost comes off too."""
    for x in _lines(j):
        if x["bill_line_id"] == bill_line and x["status"] == "active":
            void(j, x["id"], by, MOVED)


def catch_up(j: "Jimmy", snap: Snapshot) -> None:
    """Receipts filed to a car with no cost yet (kept before this was built, or the car came later)."""
    from . import bills
    for d in bills.docs(j, doc_type="invoice", status=["filed", "review"]):
        if d["ts"] is not None and local(j.cfg, d["ts"]).date() >= AUTO_FROM:
            from_doc(j, snap, d["id"], "Jimmy")


def step_ids(j: "Jimmy") -> set[str]:
    """Recon steps whose bill is already a cost line, so the step's estimate isn't counted on top."""
    from . import bills
    used = {x["bill_line_id"] for x in lines(j) if x["status"] == "active" and x["bill_line_id"]}
    return {x["step_id"] for x in bills.lines(j, status="filed") if x["id"] in used and x["step_id"]} if used else set()


def from_bill(j: "Jimmy", snap: Snapshot, by: str, form: dict[str, str]) -> str:
    try:
        lid = int(form.get("bill_line", ""))
    except ValueError:
        return "That receipt isn't there."
    hit = next(((ln, d, car) for ln, d, car in forwarded(j, snap) if ln["id"] == lid), None)
    if hit is None:
        return "That receipt was already entered, or isn't filed to a car."
    ln, d, car = hit
    fields = dict(form)
    fields.setdefault("paid_to", d["vendor"] or "")
    fields.setdefault("amount", "" if ln["amount"] is None else str(ln["amount"]))
    fields.setdefault("on", d["doc_date"] or "")
    fields.setdefault("note", ln["description"] or "")
    _id, msg = add(j, car, by, fields, source="forwarded", receipt_key=d["storage_key"],
                   receipt_type=d["content_type"], bill_line_id=ln["id"])
    return msg


def act(j: "Jimmy", snap: Snapshot, p: Any, form: dict[str, str], files: dict[int, tuple[bytes, str]] | None = None,
        car: Car | None = None) -> str:
    """A POST from the Costs page or the car page."""
    if not can_edit_costs(j, p):
        return "Only Billing, managers and owners can add costs."
    what = form.get("action", "")
    files = files or {}
    if what == "void" and str(form.get("id", "")).isdigit():
        x = get(j, int(form["id"]))
        if car is not None and (x is None or x["car_id"] != car.id):
            return "That cost line isn't on this car."
        return void(j, int(form["id"]), p.name, form.get("why", ""))
    if what == "from_bill":
        return from_bill(j, snap, p.name, form)
    if what == "put_back":
        return put_back(j, snap, p.name, form)
    if what == "match":
        return match(j, snap, p.name, form)
    if what == "add" and car is not None:
        _id, msg = add(j, car, p.name, form, files.get(0), source="car page")
        return msg
    if what == "rows":
        return add_rows(j, snap, p.name, form, files)
    return "Nothing changed."


def add_rows(j: "Jimmy", snap: Snapshot, by: str, form: dict[str, str], files: dict[int, tuple[bytes, str]]) -> str:
    """The quick-entry grid: each filled row is one cost line."""
    from . import offlist
    said, saved = [], 0
    last_receipt: tuple[str, str] = ("", "")
    for i in range(ROWS):
        f = {k: form.get(f"{k}_{i}", "") for k in ("car", "kind", "paid_by", "paid_to", "amount", "on", "note")}
        if not (f["car"].strip() or f["amount"].strip()):
            continue
        car = offlist.find(j, snap, f["car"])
        if car is None and not f["car"].strip():
            said.append(f"Row {i + 1}: type the stock number.")
            continue
        rk, rt = "", ""
        if i in files:
            rk, rt = store(j, *files[i]), files[i][1]
        elif form.get(f"same_{i}") == "1":
            rk, rt = last_receipt
        lid, msg = add(j, car, by, f, source="costs page", receipt_key=rk, receipt_type=rt)
        if lid is None:
            said.append(f"Row {i + 1} ({car.stock if car else f['car'].strip()}) not saved: {msg}")
            continue
        saved += 1
        if car is None:
            said.append(f"Row {i + 1}: no car \"{f['car'].strip().upper()}\" yet, so it's on the No match yet list.")
        elif offlist.off(car):
            said.append(f"Row {i + 1}: {car.stock} is off the stock list ({offlist.words(car)}). The cost is on that car.")
        if rk:
            last_receipt = (rk, rt)
        if "looks like line" in msg:
            said.append(f"Row {i + 1}: {msg.split('. ', 1)[1]}")
    if not saved and not said:
        return "Fill in at least one row: car, type, paid by and amount."
    head = f"Saved {saved} cost line{'s' if saved != 1 else ''}." if saved else "Nothing saved."
    return " ".join([head] + said)


# ---- reports --------------------------------------------------------------------------------
def month_lines(j: "Jimmy", month: str, paid_by: str | None = None) -> list[dict]:
    """A month's lines. The credit card list (for matching the card statement) leaves out the Kintone Credit Card box
    totals brought over from before Jimmy (Marc, Dec 21): they're old totals, not that month's charges."""
    return [x for x in lines(j) if (x["paid_on"] or "").startswith(month) and (paid_by is None or x["paid_by"] == paid_by)
            and not (paid_by == CREDIT_CARD and x["source"] == "Kintone")]


def csv_text(j: "Jimmy", snap: Snapshot, month: str, paid_by: str | None = None) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Line", "Date", "Stock", "VIN", "Car", "Type", "Kintone box", "Paid by", "Paid to", "Amount", "Note",
                "Receipt", "Added by", "Added", "Status", "Void reason"])
    from . import offlist
    gone = offlist.known(j)
    for x in month_lines(j, month, paid_by):
        c = snap.car(x["car_id"]) or gone.get(x["car_id"])
        w.writerow([x["id"], x["paid_on"], c.stock if c else f"{x['written_car'] or ''} (no match)", c.vin if c else x["car_id"],
                    f"{c.year} {c.make} {c.model}" if c else "", x["kind"], box(x), x["paid_by"], x["paid_to"],
                    f"{x['amount']:.2f}", x["note"], "yes" if x["receipt_key"] else "no", x["added_by"],
                    local(j.cfg, x["ts"]).strftime("%Y-%m-%d %H:%M") if x["ts"] else "", x["status"], x["void_why"] or ""])
    return buf.getvalue()


# ---- page parts -----------------------------------------------------------------------------
def _m(x: float | None) -> str:
    if x is None:
        return ""
    return f"-${-x:,.2f}" if x < 0 else f"${x:,.2f}"


def _d(s: str) -> str:
    try:
        return fmt_date(date.fromisoformat(s)) if s else ""
    except ValueError:
        return s


def _opts(values: tuple[str, ...], pick: str = "", blank: str = "") -> str:
    head = f"<option value=''>{escape(blank)}</option>" if blank else ""
    return head + "".join(f"<option{' selected' if v == pick else ''}>{escape(v)}</option>" for v in values)


CSS = (".cst td,.cst th{padding:6px 8px;border-bottom:1px solid #eee;vertical-align:top;font-size:14px}"
       ".cst th{text-align:left;font-size:12px;color:#555}.cst .num{text-align:right;white-space:nowrap}"
       ".cst input,.cst select,.cst textarea{font:inherit;padding:6px;border:1px solid #ccc;border-radius:6px;"
       "box-sizing:border-box;max-width:100%}"
       ".cst .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px;margin:8px 0}"
       ".cst .grid label,.cst .lb{font-size:12px;color:#555;font-weight:600;display:block}"
       ".cst .grid input,.cst .grid select{width:100%}.cst tr.void td{color:#999;text-decoration:line-through}"
       ".cst tr.void td.why{text-decoration:none}.cst .dup{color:#c62828;font-size:12px}"
       ".cst .boxes{display:flex;gap:14px;flex-wrap:wrap;margin:6px 0}.cst .boxes div{min-width:90px}"
       ".cst .boxes b{display:block;font-size:18px}.cst .row{border-top:1px solid #eee;padding:8px 0}"
       ".cst img.rc{height:56px;max-width:56px;object-fit:cover;border:1px solid #ddd;border-radius:6px}"
       ".cst details summary{cursor:pointer}")


def _boxes_html(tot: dict[str, float]) -> str:
    if not tot:
        return "<p class=muted>No costs entered in Jimmy yet.</p>"
    return ("<div class=boxes>" + "".join(f"<div><b>{_m(v)}</b>{escape(k)}</div>" for k, v in tot.items())
            + f"<div><b>{_m(sum(tot.values()))}</b>Total</div></div>")


def _receipt(x: dict, rbase: str, suffix: str = "") -> str:
    if not x["receipt_key"]:
        return "<span class=muted>none</span>"
    url = f"{rbase}/{x['id']}{suffix}"
    if (x["receipt_type"] or "").startswith("image/"):
        return f"<a href='{escape(url)}'><img class=rc src='{escape(url)}' alt=receipt></a>"
    return f"<a href='{escape(url)}'>PDF</a>"


def _line_row(j: "Jimmy", x: dict, rbase: str, post: str, hidden: str, car_cell: str = "", suffix: str = "",
              can_void: bool = True) -> str:
    dup = twin(j, x["id"])
    voidf = ""
    if x["status"] == "active" and can_void:
        voidf = (f"<details><summary class=muted>Void</summary><form method=post action='{escape(post)}'>{hidden}"
                 f"<input type=hidden name=action value=void><input type=hidden name=id value={x['id']}>"
                 "<input name=why placeholder='Why: duplicate, wrong car, refunded' required style='width:100%'>"
                 "<button>Void it</button></form></details>")
    why = (f"<td class=why><small>Voided by {escape(x['void_by'] or '')}: {escape(x['void_why'] or '')}</small></td>"
           if x["status"] == "void" else f"<td>{voidf}</td>")
    return (f"<tr id=c{x['id']} class='{'void' if x['status'] == 'void' else ''}'>{car_cell}<td>{_d(x['paid_on'])}</td>"
            f"<td>{escape(x['kind'])}<br><small>{escape(box(x))} box</small></td>"
            f"<td>{escape(x['paid_by'])}<br><small>{escape(x['paid_to'] or '')}</small></td>"
            f"<td class=num><b>{_m(x['amount'])}</b></td><td>{escape(x['note'] or '')}"
            + (f"<div class=dup>Possible duplicate of line #{dup['id']}</div>" if dup else "")
            + f"<br><small class=muted>{escape(x['added_by'] or '')}, {escape(x['source'] or '')}</small></td>"
            f"<td>{_receipt(x, rbase, suffix)}</td>{why}</tr>")


def payees(j: "Jimmy", snap: Snapshot) -> list[str]:
    """Paid to suggestions: active vendors from the Vendors list, then stores already used."""
    from . import stores
    vs = [v.name for v in snap.vendors if v.contact_status != "Inactive" and v.name]
    shops = [s for s in stores.NAMES if s.lower() not in {v.lower() for v in vs}]
    seen = {v.lower() for v in vs + shops}
    used = []
    for x in reversed(lines(j)):
        n = (x["paid_to"] or "").strip()
        if n and n.lower() not in seen:
            seen.add(n.lower())
            used.append(n)
    return sorted(vs, key=str.lower) + shops + sorted(used, key=str.lower)


def payee_list(j: "Jimmy", snap: Snapshot) -> str:
    vendors = {v.name for v in snap.vendors}
    return ("<datalist id=cstpay>" + "".join(
        f"<option value='{escape(n)}'>{'vendor' if n in vendors else 'used before'}</option>" for n in payees(j, snap))
        + "</datalist>")


def car_list(snap: Snapshot) -> str:
    """Every car in Kintone, sold ones too (bills come late), newest stock numbers first."""
    cars = sorted((c for c in snap.cars if c.stock), key=lambda c: c.stock, reverse=True)
    return ("<datalist id=cstcars>" + "".join(
        f"<option value='{escape(c.stock)}'>{escape(f'{c.year} {c.make} {c.model}')}"
        f"{' · ' + escape(c.status.lower()) if c.status and c.status != 'IN STOCK' else ''}</option>" for c in cars)
        + "</datalist>")


def add_form(post: str, hidden: str, today: date, pay: str = "") -> str:
    """The car page's Add a cost form."""
    return (f"<details><summary><b>Add a cost</b> (credit card receipt, parts run, small bill)</summary>"
            f"<form method=post action='{escape(post)}' enctype=multipart/form-data>{hidden}"
            "<input type=hidden name=action value=add><div class=grid>"
            f"<div><label>Type</label><select name=kind required>{_opts(TYPES, blank='Pick one')}</select></div>"
            f"<div><label>Paid by</label><select name=paid_by required>{_opts(PAID_BY, CREDIT_CARD)}</select></div>"
            "<div><label>Paid to (store or vendor)</label><input name=paid_to list=cstpay autocomplete=off "
            f"placeholder='Start typing: vendor or store'>{pay}</div>"
            "<div><label>Amount</label><input name=amount inputmode=decimal placeholder='$' required></div>"
            f"<div><label>Receipt date</label><input type=date name=on value='{today.isoformat()}'></div></div>"
            "<label class=lb>What was it for</label><input name=note style='width:100%' placeholder='Wiper blades, two bulbs'>"
            "<label class=lb style='margin-top:8px'>Receipt (photo or PDF; needed for credit card)</label>"
            "<input type=file name=receipt accept='image/*,application/pdf' capture=environment>"
            "<div style='margin-top:8px'><button>Add the cost</button></div></form></details>")


def car_section(j: "Jimmy", car: Car, base: str, viewer: Any, me: str, flash: str = "") -> str:
    """Car page: costs entered in Jimmy (team only, never vendors); the add form for people who can add."""
    if viewer is not None and getattr(viewer, "kind", "") == "vendor":
        return ""
    from . import kintonecosts  # this car's Kintone boxes, brought over now if the hourly run hasn't yet
    from . import soldcar
    if not soldcar.is_sold(car):  # a sold car's page only shows what's there
        kintonecosts.auto(j, j.k.snapshot(), car)
    ls = lines(j, car.id)
    adder = can_edit_costs(j, viewer)
    if not ls and not adder:
        return ""
    suffix = f"?me={escape(me)}" if me else ""
    hidden = f"<input type=hidden name=me value='{escape(me)}'>"
    rows = "".join(_line_row(j, x, f"{base}/cost", f"{base}/cost", hidden, suffix=suffix, can_void=adder)
                   for x in reversed(ls))
    table = (f"<table><tr><th>Date</th><th>Type</th><th>Paid</th><th class=num>Amount</th><th>For</th><th>Receipt</th>"
             f"<th></th></tr>{rows}</table>") if ls else ""
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    return (f"<h2 id=costs>Costs</h2><div class='card cst'><style>{CSS}</style>{fl}"
            f"<p class=muted style='margin:0'>Costs entered in Jimmy from {fmt_date(start(j))} on, by Kintone box, plus "
            "what Kintone's boxes held before then (lines marked \"Kintone ... box, before Jimmy\"). "
            "Vendor recon with an approved estimate is shown above, not here.</p>"
            f"{_boxes_html(box_totals(j, car.id))}{table}"
            + (add_form(f"{base}/cost", hidden, j.today(), payee_list(j, j.k.snapshot())) if adder else "") + "</div>")


def grid_html(j: "Jimmy", snap: Snapshot, post: str, hidden: str, today: date) -> str:
    rows = []
    for i in range(ROWS):
        same = ("" if i == 0 else f"<label style='font-size:12px'><input type=checkbox name=same_{i} value=1 "
                "style='width:auto'> same receipt as the row above</label>")
        rows.append(
            f"<div class=row><div class=grid>"
            f"<div><label>Stock # (or last 6 of VIN)</label><input name=car_{i} list=cstcars autocomplete=off "
            "placeholder='Start typing'></div>"
            f"<div><label>Type</label><select name=kind_{i}>{_opts(TYPES, blank='Pick one')}</select></div>"
            f"<div><label>Paid by</label><select name=paid_by_{i}>{_opts(PAID_BY, CREDIT_CARD)}</select></div>"
            f"<div><label>Paid to</label><input name=paid_to_{i} list=cstpay autocomplete=off placeholder='Vendor or store'></div>"
            f"<div><label>Amount</label><input name=amount_{i} inputmode=decimal placeholder='$'></div>"
            f"<div><label>Receipt date</label><input type=date name=on_{i} value='{today.isoformat()}'></div></div>"
            f"<div class=grid><div style='grid-column:span 2'><label>What was it for</label><input name=note_{i}></div>"
            f"<div style='grid-column:span 2'><label>Receipt</label><input type=file name=receipt_{i} "
            f"accept='image/*,application/pdf'>{same}</div></div></div>")
    return (f"<form method=post action='{escape(post)}' enctype=multipart/form-data>{hidden}"
            f"<input type=hidden name=action value=rows>{car_list(snap)}{payee_list(j, snap)}{''.join(rows)}"
            "<button>Save these costs</button> <span class=muted>Empty rows are skipped. A receipt for several cars: "
            "one row per car, attach it on the first and tick \"same receipt\" on the rest. A stock number Kintone doesn't "
            "have yet is saved on the No match yet list.</span></form>")


def car_lines(j: "Jimmy", snap: Snapshot, key: str) -> list[dict]:
    """Every cost of one car by stock number or VIN, newest first, sold cars too (Marc, Dec 30: he had to void a cost on
    a car sold a week before, and the page only lists the newest 60). Lines keep the stock number they were entered under."""
    from . import soldcar
    k = (key or "").strip().upper()
    if not k:
        return []
    ls = lines(j)
    car = find_car(snap, k)
    ids = {car.id} if car else set()
    if not car and len(k) >= 6 and (sold := soldcar.lookup(j, k)):
        ids.add(sold["car_id"])
    if not ids:  # Kintone doesn't have it, or can't be read: the stock number on the lines
        ids = {x["car_id"] for x in ls if x["car_id"] and (x["written_car"] or "").upper() == k}
    return [x for x in reversed(ls) if (x["car_id"] in ids if x["car_id"] else (x["written_car"] or "").upper() == k)]


def render_body(j: "Jimmy", snap: Snapshot, post: str, hidden: str, rbase: str, carlink: Any, csv_link: str,
                flash: str = "", month: str = "", bill_file: Any = None, bill_page: Any = None, find: str = "") -> str:
    from . import offlist
    today = j.today()
    month = month if re.match(r"^\d{4}-\d{2}$", month or "") else today.strftime("%Y-%m")
    recheck(j, snap)  # a car added in Kintone since the last run picks up its costs now
    cars = {c.id: c for c in snap.cars}
    gone = offlist.known(j)

    def carcell(x: dict) -> str:
        c = cars.get(x["car_id"])
        if c is None:
            if not x["car_id"]:
                tag = "no match yet" if x["status"] == "active" else "no match, voided"
                return (f"<td><b>{escape(x['written_car'] or '?')}</b><br><small style='color:#c62828'>{tag}"
                        "</small></td>")
            s = gone.get(x["car_id"])
            if s is not None:
                return (f"<td><a href='{escape(carlink(s))}#costs'><b>{escape(s.stock or s.vin[-6:])}</b></a><br>"
                        f"<small>{escape(f'{s.year} {s.make} {s.model}')}<br>{escape(offlist.words(s))}</small></td>")
            return f"<td><b>{escape(x['written_car'] or x['car_id'])}</b><br><small>not in stock</small></td>"  # sold or voided
        return (f"<td><a href='{escape(carlink(c))}#costs'><b>{escape(c.stock or c.vin[-6:])}</b></a><br>"
                f"<small>{escape(f'{c.year} {c.make} {c.model}')}</small></td>")

    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    head = (f"<div class=card><p style='margin:0'><b>Costs from {fmt_date(start(j))} on are entered here, not in "
            "Kintone.</b> Each line goes in one Kintone Vehicle Costing box: credit card buys in Credit Card, the rest "
            "in their type's box. Receipts texted to (717) 899-9707 or emailed to jimmy@glensideauto.com with the "
            "stock number are added by Jimmy.</p></div>")
    find = (find or "").strip().upper()[:64]
    got = car_lines(j, snap, find)
    sec_find = ("<div class=card id=find><h3 style='margin-top:0'>Find a car's costs</h3>"
                f"<form method=get action='{escape(post)}#find'><input name=find value='{escape(find)}' autocomplete=off required "
                "placeholder='Stock # or VIN, sold cars too' style='width:230px;max-width:100%'> <button>Find</button></form>")
    if find and not got:
        sec_find += f"<p>No costs in Jimmy for \"{escape(find)}\".</p>"
    elif find:
        live = [x for x in got if x["status"] == "active"]
        back = hidden + f"<input type=hidden name=find value='{escape(find)}'>"
        sec_find += (f"<p><b>{_m(sum(x['amount'] or 0 for x in live))}</b> in {len(live)} line(s). To take one off, tap Void and say why.</p>"
                     "<div style='overflow-x:auto'><table><tr><th>Car</th><th>Date</th><th>Type</th><th>Paid</th><th class=num>Amount</th>"
                     "<th>For</th><th>Receipt</th><th></th></tr>"
                     + "".join(_line_row(j, x, rbase, post, back, carcell(x)).replace(f"id=c{x['id']} ", "", 1) for x in got)
                     + "</table></div>")
    sec_find += "</div>"
    entry = f"<div class=card><h3 style='margin-top:0'>Add costs</h3>{grid_html(j, snap, post, hidden, today)}</div>"
    fw = forwarded(j, snap)
    sec_fw = ""
    if fw:
        items = []
        from . import bills as _b
        for ln, d, c in fw:
            img = bill_file(d) if bill_file else ""
            ps = _b.paid_state(d)
            paid = ps == "paid"
            pb = ((paid_by_for(d) or CASH) if paid else VENDOR_BILL if d["doc_type"] == "invoice" else CREDIT_CARD)
            kd = kind_for(snap, ln, d)
            pic = (f"<a href='{escape(img)}'><img class=rc src='{escape(img)}'></a>"
                   if img and (d["content_type"] or "").startswith("image/") else (f"<a href='{escape(img)}'>PDF</a>" if img else ""))
            items.append(
                f"<div class=row><div style='display:flex;gap:10px;align-items:flex-start'>{pic}<div>"
                f"<b>{escape(c.stock)}</b> {escape(f'{c.year} {c.make} {c.model}')} · {escape(d['vendor'] or '?')} · "
                f"<b>{_m(ln['amount'])}</b>" + (f" <small style='color:{'#1b5e20' if paid else '#8a4b00'}'><b>"
                                                 f"{escape(_b.paid_words(d))}</b></small>" if ps != "unpaid" else "") + f"<br><small class=muted>from {escape(d['sender'] or '?')}"
                f"{' · ' + escape(ln['description']) if ln['description'] else ''}</small></div></div>"
                f"<form method=post action='{escape(post)}' style='margin-top:6px'>{hidden}"
                f"<input type=hidden name=action value=from_bill><input type=hidden name=bill_line value={ln['id']}>"
                f"<select name=kind required>{_opts(TYPES, kd, blank='Type')}</select> "
                f"<select name=paid_by>{_opts(PAID_BY, pb)}</select> <button>Add as a cost</button></form></div>")
        sec_fw = (f"<div class=card><h3 style='margin-top:0'>Forwarded receipts to add ({len(fw)})</h3>"
                  "<p class=muted>Sent to Jimmy since the cutoff and filed to a car: the ones Jimmy didn't add himself, "
                  "because the type isn't clear, the car already has a cost for the same amount, or they came before Dec 29.</p>"
                  + "".join(items) + "</div>")
    um = unmatched(j)
    sec_um = ""
    if um:
        items = []
        held = json.loads(j.db.get(K_HELD) or "{}")
        for x in reversed(um):
            twin_ = get(j, held[str(x["id"])]) if str(x["id"]) in held else None
            twin_ = twin_ if twin_ is not None and twin_["status"] == "active" else None
            s = gone.get(twin_["car_id"]) if twin_ is not None else None
            double = ("<br><b style='color:#8a4b00'>Probably a double:</b> " + escape((s.stock if s else x["written_car"]) + (
                f" ({offlist.words(s)})" if s else "")) + f" already has {_m(twin_['amount'])} from {escape(twin_['paid_to'] or 'an unnamed vendor')}"
                      f", {_d(twin_['paid_on'])}. A different one? Type the stock number again and press File it.") if twin_ else ""
            waited = (today - local(j.cfg, x["ts"]).date()).days if x["ts"] else 0
            items.append(
                f"<div class=row id=c{x['id']}><div style='display:flex;gap:10px;align-items:flex-start'>"
                f"{_receipt(x, rbase) if x['receipt_key'] else ''}<div><b>\"{escape(x['written_car'] or '?')}\"</b> · "
                f"{escape(x['kind'])} · {escape(x['paid_to'] or '?')} · <b>{_m(x['amount'])}</b> · {_d(x['paid_on'])}<br>"
                f"<small class=muted>{escape(x['note'] or '')} Added by {escape(x['added_by'] or '?')}, "
                f"{'today' if waited == 0 else f'{waited} day' + ('s' if waited != 1 else '') + ' ago'}.</small>{double}</div></div>"
                f"<div style='display:flex;gap:12px;flex-wrap:wrap;margin-top:6px'>"
                f"<form method=post action='{escape(post)}'>{hidden}<input type=hidden name=action value=match>"
                f"<input type=hidden name=id value={x['id']}><input name=car list=cstcars autocomplete=off "
                f"placeholder='Right stock #' required style='width:130px'> <button>File it</button></form>"
                f"<form method=post action='{escape(post)}'>{hidden}<input type=hidden name=action value=void>"
                f"<input type=hidden name=id value={x['id']}><input type=hidden name=why value='Not ours'>"
                f"<button style='background:#fff;color:#c62828;border:1px solid #c62828'>Not ours</button></form></div></div>")
        notours = not_ours(j)
        sec_um = (f"<div class=card id=nomatch><h3 style='margin-top:0'>No match yet ({len(um)}, "
                  f"{_m(sum(x['amount'] or 0 for x in um))})</h3><p class=muted>Costs typed for a stock number that "
                  "isn't in Kintone, sold cars included. Jimmy checks again every hour and files each one when the car shows up. A typo? "
                  "Type the right stock number. Billed for a car that isn't ours? Press Not ours: it stays counted"
                  + (f" ({len(notours)} so far, {_m(sum(x['amount'] or 0 for x in notours))})" if notours else "")
                  + f".</p>{''.join(items)}</div>")
    ours = json.loads(j.db.get(K_OURS) or "{}")
    back_ = [(x, gone.get(ours.get(str(x["id"]), "")) or cars.get(ours.get(str(x["id"]), ""))) for x in not_ours(j)]
    back_ = [(x, c) for x, c in back_ if c is not None]
    if back_:
        sec_um += (f"<div class=card id=ours><h3 style='margin-top:0'>Marked Not ours, but the car is ours ({len(back_)}, "
                   f"{_m(sum(x['amount'] or 0 for x, _ in back_))})</h3><p class=muted>Jimmy couldn't find sold cars before Jan 1. "
                   "These numbers do belong to a car of ours. If the cost is real, put it on the car.</p>" + "".join(
                       f"<div class=row id=c{x['id']}><b>{escape(c.stock)}</b> {escape(f'{c.year} {c.make} {c.model}')}"
                       f"{escape(f' ({offlist.words(c)})' if offlist.off(c) else '')} · {escape(x['kind'])} · {escape(x['paid_to'] or '?')} · "
                       f"<b>{_m(x['amount'])}</b> · {_d(x['paid_on'])}<br><small class=muted>{escape(x['note'] or '')}</small>"
                       f"<form method=post action='{escape(post)}' style='margin-top:6px'>{hidden}<input type=hidden name=action value=put_back>"
                       f"<input type=hidden name=id value={x['id']}><button>Put it on the car</button></form></div>" for x, c in back_) + "</div>")
    sec_um = bills_section(j, bill_page) + sec_um if bill_page else sec_um
    recent = list(reversed(lines(j)))[:60]
    rows = "".join(_line_row(j, x, rbase, post, hidden, carcell(x)) for x in recent)
    sec_recent = (f"<div class=card><h3 style='margin-top:0'>Latest costs</h3><table><tr><th>Car</th><th>Date</th>"
                  f"<th>Type</th><th>Paid</th><th class=num>Amount</th><th>For</th><th>Receipt</th><th></th></tr>{rows}"
                  "</table></div>") if recent else ""
    cc = [x for x in month_lines(j, month, CREDIT_CARD) if x["status"] == "active"]
    allm = [x for x in month_lines(j, month) if x["status"] == "active"]
    y, mo = int(month[:4]), int(month[5:])
    prev = f"{y - (mo == 1)}-{12 if mo == 1 else mo - 1:02d}"
    nxt = f"{y + (mo == 12)}-{1 if mo == 12 else mo + 1:02d}"
    sep = "&" if "?" in csv_link else "?"
    sec_month = (f"<div class=card id=month><h3 style='margin-top:0'>{date(y, mo, 1):%B %Y}</h3>"
                 f"<p><b>{_m(sum(x['amount'] for x in cc))}</b> on credit card in {len(cc)} line(s); "
                 f"<b>{_m(sum(x['amount'] for x in allm))}</b> in all {len(allm)} line(s).</p>"
                 f"<p><a href='{escape(csv_link)}{sep}month={month}&paid_by=cc'>Credit card lines (CSV)</a> for "
                 f"matching the card statement · <a href='{escape(csv_link)}{sep}month={month}'>All lines (CSV)</a></p>"
                 f"<p class=muted><a href='?month={prev}#month'>&larr; {date(int(prev[:4]), int(prev[5:]), 1):%B}</a>"
                 + (f" · <a href='?month={nxt}#month'>{date(int(nxt[:4]), int(nxt[5:]), 1):%B} &rarr;</a>"
                    if nxt <= today.strftime("%Y-%m") else "") + "</p></div>")
    return f"<style>{CSS}</style><div class=cst>{fl}{head}{sec_find}{sec_um}{entry}{sec_fw}{sec_recent}{sec_month}</div>"


def bills_section(j: "Jimmy", bill_page: Any) -> str:
    """Forwarded bills with no stock number or VIN (bills.py, Marc Dec 17), at the top of the Costs
    page so the billing team works one list: open the paper, type the stock number or mark it not ours."""
    from . import bills, stores
    q = bills.billing_queue(j)
    if not q:
        return ""
    snap = j.k.snapshot()
    today = j.today()
    items = []
    for d in reversed(q):
        bare = bills.no_car_id(j, d["id"])
        ls = bills.lines(j, doc_id=d["id"])
        href = bill_page(d)
        pic = (f"<a href='{escape(href)}'><img class=rc src='{escape(href)}/file'></a>"
               if (d["content_type"] or "").startswith("image/") else "")
        waited = (today - local(j.cfg, d["ts"]).date()).days if d["ts"] else 0
        what = (f"{len(bare)} line{'s' if len(bare) != 1 else ''} with no stock # or VIN: " + "; ".join(
            f"{escape(' '.join(v for v in (x['year'], x['make'], x['model']) if v) or '?')} {_m(x['amount'])}"
            for x in bare[:4]) if ls else "Jimmy couldn't read any cars on it")
        one = stores.waiting_line(j, d)
        fits = stores.suggest(snap, one, 4) if one is not None else []
        pick = ("<div style='margin:10px 0 0'><small class=muted>Tap the car if it's one of these:</small>"
                f"<form method=post action='{escape(href)}' style='display:flex;gap:8px;flex-wrap:wrap;margin-top:6px'>"
                f"<input type=hidden name=action value=file><input type=hidden name=line value={one['id']}>"
                + "".join(f"<button name=car value='{escape(c.id)}'>{escape(c.label)}</button>" for c in fits)
                + "</form></div>") if fits else ""
        items.append(
            f"<div class=row><div style='display:flex;gap:10px;align-items:flex-start'>{pic}<div>"
            f"<b>{escape(bills._label(d))}</b><br>{what}<br><small class=muted>From {escape(d['sender'] or '?')}, "
            f"{'today' if waited == 0 else f'{waited} day' + ('s' if waited != 1 else '') + ' ago'}.</small></div></div>"
            f"{pick}<p style='margin:12px 0 0;clear:both'><a href='{escape(href)}'><b>Find the car &rarr;</b></a></p></div>")
    return (f"<div class=card id=nostock><h3 style='margin-top:0'>Bills with no stock # or VIN ({len(q)})</h3>"
            "<p class=muted>Texted, emailed or uploaded bills where a car has no stock number or VIN written. They're "
            "on every Billing person's list until one of you sorts it: open the paper, type the stock number, or "
            "leave the line off if it isn't ours.</p>" + "".join(items) + "</div>")


# ---- routes -----------------------------------------------------------------------------------
async def _form_files(req: Request) -> tuple[dict[str, str], dict[int, tuple[bytes, str]]]:
    from . import imagefix
    data = await req.form()
    fields: dict[str, str] = {}
    files: dict[int, tuple[bytes, str]] = {}
    for k, v in data.multi_items():
        if hasattr(v, "read"):
            got = await imagefix.read_upload(v, k)
            if not got or not (got[1].startswith("image/") or got[1] == "application/pdf"):
                continue
            m = re.match(r"^receipt(?:_(\d+))?$", k)
            if m:
                files[int(m.group(1) or 0)] = got
        else:
            fields[k] = str(v)
    return fields, files


def _file_response(j: "Jimmy", x: dict | None) -> Any:
    from fastapi import HTTPException
    from fastapi.responses import Response
    if x is None or not x["receipt_key"]:
        raise HTTPException(404)
    return Response(j.photo_store.get(x["receipt_key"]), media_type=x["receipt_type"] or "image/jpeg")


def _back(form: dict[str, str]) -> str:
    """After a void from a car's search: back to the same search."""
    from urllib.parse import quote
    return f"?find={quote(form['find'].strip()[:64])}" if (form.get("find") or "").strip() else ""


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Costs (owners and managers)."""
    from fastapi.responses import HTMLResponse, Response

    from . import carpage
    from .dashboard import adapt, page

    def body(snap: Snapshot, msg: str, month: str, find: str) -> str:
        return render_body(j, snap, "/dashboard/costs", "", "/dashboard/costs/receipt",
                           lambda c: carpage.path(j.cfg, c), "/dashboard/costs.csv", msg, month,
                           lambda d: f"/dashboard/bills/{d['id']}/file", lambda d: f"/dashboard/bills/{d['id']}", find)

    @app.get("/dashboard/costs", response_class=HTMLResponse)
    def costs_get(req: Request, msg: str = "", month: str = "", find: str = "") -> str:
        snap, u = need(req)
        top = ("<div class=card><p style='margin:0'><a href='/dashboard/costs/kintone'><b>Bring over Kintone costs</b></a>"
               " · the Vehicle Costing boxes from before the cutoff, for cars in stock or pending</p></div>"
               if getattr(u, "owner", False) else "")
        from . import training
        top = training.page_link("costspage") + top
        return adapt(j, page("Costs", "Glenside Auto Sales · small recon costs and receipts", top + body(snap, msg, month, find)),
                     u, "/costs")

    @app.post("/dashboard/costs")
    async def costs_post(req: Request) -> Response:
        snap, u = need(req)
        form, files = await _form_files(req)
        edited(u, "costs", form, req)
        return go(f"/dashboard/costs{_back(form)}", act(j, snap, u.person, form, files))

    @app.get("/dashboard/costs/receipt/{lid}")
    def costs_receipt(req: Request, lid: int) -> Response:
        need(req)
        return _file_response(j, get(j, lid))

    @app.get("/dashboard/costs.csv")
    def costs_csv(req: Request, month: str = "", paid_by: str = "") -> Response:
        snap, _u = need(req)
        month = month if re.match(r"^\d{4}-\d{2}$", month or "") else j.today().strftime("%Y-%m")
        pb = CREDIT_CARD if paid_by == "cc" else None
        name = f"jimmy-{'credit-card-' if pb else ''}costs-{month}.csv"
        return Response(csv_text(j, snap, month, pb), media_type="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={name}"})


def register_staff(app: Any, j: "Jimmy") -> None:
    """/t/<code>/costs: the Costs page from the person's own list (Costs duty, managers, owners)."""
    from urllib.parse import quote

    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from . import carpage, todo
    from .dashboard import page

    def who(c: str) -> tuple[Snapshot, Any]:
        snap = j.k.snapshot()
        name = todo.lookup(j.cfg, c, j.db, [p.name for p in snap.team if p.contact_status != "Inactive"])
        p = snap.person(name) if name else None
        if p is None or not can_edit_costs(j, p):
            raise HTTPException(404)
        return snap, p

    @app.get("/t/{c}/costs", response_class=HTMLResponse)
    def staff_costs(c: str, msg: str = "", month: str = "", find: str = "") -> str:
        snap, p = who(c)
        j.db.log("page_opened", person=p.name, page="costs")
        body = render_body(j, snap, f"/t/{c}/costs", "", f"/t/{c}/costs/receipt",
                           lambda car: carpage.path(j.cfg, car) + f"?me={c}", f"/t/{c}/costs.csv", msg, month,
                           lambda d: f"/t/{c}/costs/bill/{d['id']}", lambda d: f"/t/{c}/bills/{d['id']}", find)
        return page("Costs", f"Glenside Auto Sales · <a href='/t/{c}' style='color:inherit'>back to my list</a>", body)

    @app.post("/t/{c}/costs")
    async def staff_costs_post(c: str, req: Request) -> Response:
        snap, p = who(c)
        form, files = await _form_files(req)
        j.db.log("page_action", person=p.name, page="costs", action=form.get("action", ""),
                 fields={k: v for k, v in form.items() if k != "me"})
        msg = act(j, snap, p, form, files)
        back = _back(form)
        return RedirectResponse(f"/t/{c}/costs{back or '?'}{'&' if back else ''}msg={quote(msg[:600])}", status_code=303)

    @app.get("/t/{c}/costs/receipt/{lid}")
    def staff_receipt(c: str, lid: int) -> Response:
        who(c)
        return _file_response(j, get(j, lid))

    @app.get("/t/{c}/costs/bill/{doc_id}")
    def staff_bill(c: str, doc_id: int) -> Response:
        from . import bills
        snap, _p = who(c)
        if not any(d["id"] == doc_id for _ln, d, _car in forwarded(j, snap)):
            raise HTTPException(404)
        d = bills.doc(j, doc_id)
        return Response(j.photo_store.get(d["storage_key"]), media_type=d["content_type"])

    @app.get("/t/{c}/costs.csv")
    def staff_csv(c: str, month: str = "", paid_by: str = "") -> Response:
        snap, _p = who(c)
        month = month if re.match(r"^\d{4}-\d{2}$", month or "") else j.today().strftime("%Y-%m")
        pb = CREDIT_CARD if paid_by == "cc" else None
        return Response(csv_text(j, snap, month, pb), media_type="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=jimmy-costs-{month}.csv"})


def link_line(j: "Jimmy", p: Any, base: str) -> str:
    """On a person's own list: the way to the Costs page."""
    if not can_edit_costs(j, p):
        return ""
    return (f"<p style='text-align:center'><a href='{base}/costs'><b>Costs</b>: add receipts and small recon costs</a>"
            "</p>")
