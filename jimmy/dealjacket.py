"""Deal Jacket Closing: the money we're owed on cars we sold, until it's $0 (Marc, Dec 21: "we also need a way to
track the money we're paid when we sell a car. Attached is the list in kintone. We will be uploading the manheim
payment receipts and the nextgear statements. [A car] would remain on this list until the owed is $0." Then: "that
should be called Deal Jacket Closing").

Dashboard Office > Deal Jacket Closing (/dashboard/dealjacket). Owners and Billing (the same people as Auction &
NextGear). Everything lives in Jimmy's own database (tables dj_sales, dj_payments, dj_files); nothing is written to
Kintone, so it works in read-only mode.

One row per sale (a car re-run after an undone sale has two):
* expected = what we should be paid: sold price minus the auction's fees.
* received = the payments recorded for it (receipts, statements, typed by hand).
* owed = expected - received. NextGear unapplied funds are NOT owed (Marc, Dec 21); they're shown beside the car
  and totalled, the way Kintone does. The car is on the list while owed is over $0; at $0 its deal jacket is closed
  (dated, logged). A payment voided later reopens it.

Where the sales come from:
* The Kintone sold-cars export (the "Owed" list Marc attached): Stock Number, VIN, Sold Price, Sold Date, Owed,
  ETF or Check, Unapplied Funds, Title Turned In, Deal Jacket Notes ... Owed > 0: expected = Owed (fees = Sold Price
  - Owed). Owed = 0: the car comes in closed ("Paid before Jimmy"). The same export can be uploaded again: rows
  already in Jimmy only get blanks filled and new notes; a car Kintone now shows at $0 that Jimmy still shows owing
  gets a "Marked paid in Kintone" payment for the rest.
* The Manheim Sales export already uploaded on Auction & NextGear (statements.py): a sale not on the list yet is
  added with expected = Manheim's balance while unpaid, else sale price - sell fee (_due). "Buyer withdrew" (undone sale) takes that sale off
  the list with no money owed.

Where the money comes from:
* Manheim's "Seller Payment Remittance Detail with Pricing" CSV is read directly (no Claude): one line per car,
  Sub-Total = what the car paid (an AR Deduct is Manheim keeping money for something else, noted on the payment),
  matched by VIN and sold date. Payment # + invoice # make a line unique, so overlapping reports never double count.
  Arbitration rows (Buyer bought / Buyer withdrew) are money for that VIN like any other line.
* Manheim's Payment History and NextGear's Disbursement Detail (Excel) are read by paymatch.py, which also settles the
  floored cars (Manheim pays NextGear) and has the page that lines up a sale day.
* The NextGear Exportable Inventory is handed to Auction & NextGear (statements.py); it shows which sold cars are
  still floored ("still on NextGear") or have dropped off (paid off). It has no unapplied funds.
* Other payment papers (PDF, photo, CSV or Excel), dropped on the page: Claude reads each
  car's line (VIN or stock, amount, date, check/ETF number, NextGear unapplied funds); Jimmy matches the car by
  VIN (full or last 6/8), else stock number. A line for a car not on the list waits under "Needs a car" to be matched
  by hand or marked "Not ours". The same file twice is refused; the same amount for the same car within 7 days
  (say the Manheim receipt and then the NextGear statement for one floored car) is counted once.
* Record a payment by hand on the car's row (check, ETF, other), or change what we expect (a price adjustment).

Unapplied funds (NextGear's leftover after it pays itself off) are shown beside each car and totalled, but are not
part of "owed" (Marc, Dec 21: "unapplied funds are not owed").

Hints on each row: the Manheim invoice status (did the buyer pay Manheim), and for floored cars whether the car is
still on the newest NextGear report or has dropped off it (paid off).
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import date, datetime
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata
from .models import Car, Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

TITLE = "Deal Jacket Closing"
MAX_BYTES = 25 * 1024 * 1024
SAME_PAYMENT_DAYS = 7
SAME_SALE_DAYS = 10  # a Manheim sale within 10 days of a sale already on the list (same VIN) is that sale
OLD_DAYS = 14  # a sale that was already paid and this old when its file came in isn't money to follow (Marc, Dec 29)
TWIN = "the same sale is already on the list from Manheim's file:"
RESALE_DAYS = 3  # after an undone sale, a sale more than 3 days later is the car sold again (weekly sales)
KINDS = ("ETF", "Check", "Manheim", "NextGear", "Other")

dj_sales = Table(
    "dj_sales",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("vin", String(32), index=True),
    Column("stock", String(64), index=True),
    Column("car_id", String(64), index=True),  # "" when the car isn't in Kintone's list
    Column("ymm", String(200)),
    Column("purchase_type", String(40)),
    Column("source", String(160)),  # where we bought it
    Column("buyer", String(80)),  # our buyer
    Column("sold_date", String(10), index=True),
    Column("sold_price", Float),
    Column("expected", Float),  # what we should be paid (sold price - fees)
    Column("unapplied", Float),  # NextGear unapplied funds left for us
    Column("title_in", String(10)),  # Title Turned In
    Column("title_status", String(60)),  # Kintone Title Status (VALIDATED, NO, PROBLEM ...)
    Column("notes", Text),
    Column("origin", String(20)),  # kintone (its Owed list) / manheim / sold (Kintone's sold cars, add_sold)
    Column("manheim_ts", String(19)),  # the Manheim sale it came from / was matched to
    Column("status", String(20), index=True),  # open / closed / undone / void
    Column("closed_at", DateTime(timezone=True)),
    Column("created", DateTime(timezone=True)),
    Column("updated", DateTime(timezone=True)),
)

dj_payments = Table(
    "dj_payments",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("sale_id", Integer, index=True),  # NULL = a receipt line that still needs a car
    Column("ts", DateTime(timezone=True)),
    Column("paid_date", String(10)),
    Column("amount", Float),
    Column("unapplied", Float),
    Column("kind", String(20)),  # ETF / Check / Manheim / NextGear / Other / Kintone
    Column("reference", String(120)),
    Column("vin", String(32)), Column("stock", String(64)),  # as written on the paper
    Column("description", String(300)),
    Column("file_id", Integer, index=True),
    Column("by", String(200)),
    Column("note", String(500)),
    Column("status", String(20), index=True),  # active / void / notours
    Column("voided_by", String(200)),
    Column("voided_at", DateTime(timezone=True)),
)

dj_files = Table(
    "dj_files",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True)),
    Column("filename", String(300)),
    Column("sha", String(64), index=True),
    Column("file_key", String(400)),
    Column("ctype", String(100)),
    Column("source", String(20)),  # manheim / nextgear / bank / other / kintone
    Column("reference", String(120)),
    Column("lines", Integer),
    Column("matched", Integer),
    Column("by", String(200)),
    Column("note", String(500)),
)


# ---- who ------------------------------------------------------------------------------------------
def can_see(j: "Jimmy", p: Any) -> bool:
    from . import statements
    return p is not None and statements.can_upload(j, p)


# ---- small helpers --------------------------------------------------------------------------------
def _vin(s: Any) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(s or "")).upper()


def _stock(s: Any) -> str:
    return _vin(s).lstrip("0")


def _num(v: Any) -> float | None:
    if v in (None, ""):
        return None
    try:
        return round(float(str(v).replace("$", "").replace(",", "").strip()), 2)
    except ValueError:
        return None


def _iso(v: Any) -> str:
    """'12/18/2026', '2026-12-18' or a date -> '2026-12-18'; '' if it isn't a date."""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = str(v or "").strip()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})", s)
    if m:
        y = int(m.group(3))
        y = y + 2000 if y < 100 else y
        try:
            return date(y, int(m.group(1)), int(m.group(2))).isoformat()
        except ValueError:
            return ""
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    return m.group(0) if m else ""


def _date(s: str) -> date | None:
    try:
        return date.fromisoformat(s[:10]) if s else None
    except ValueError:
        return None


def _d(s: Any) -> str:
    d = s if isinstance(s, date) else _date(str(s or ""))
    if isinstance(d, datetime):
        d = d.date()
    return f"{d.month}/{d.day}/{d.year}" if d else ""


def _m(x: float | None) -> str:
    return "" if x is None else (f"-${abs(x):,.2f}" if x < -0.004 else f"${abs(x):,.2f}")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


# ---- reading the tables -------------------------------------------------------------------------
def sales(j: "Jimmy", status: str | None = None, sale_id: int | None = None, car_id: str | None = None) -> list[dict]:
    """Sales with their payments, received and owed."""
    q = select(dj_sales)
    if status:
        q = q.where(dj_sales.c.status == status)
    if sale_id is not None:
        q = q.where(dj_sales.c.id == sale_id)
    if car_id:
        q = q.where(dj_sales.c.car_id == car_id)
    with j.db.engine.begin() as c:
        rows = [_row(r) for r in c.execute(q)]
        ids = [r["id"] for r in rows]
        pays: dict[int, list[dict]] = {}
        if ids:
            for p in c.execute(select(dj_payments).where(dj_payments.c.sale_id.in_(ids))
                               .order_by(dj_payments.c.paid_date, dj_payments.c.id)):
                pays.setdefault(p.sale_id, []).append(_row(p))
    for r in rows:
        r["payments"] = pays.get(r["id"], [])
        live = [p for p in r["payments"] if p["status"] == "active"]
        r["received"] = round(sum(p["amount"] or 0 for p in live), 2)
        r["fees"] = None if r["sold_price"] is None or r["expected"] is None else round(r["sold_price"] - r["expected"], 2)
        # NextGear unapplied funds: shown and totalled, NOT owed (Marc, Dec 21: "unapplied funds are not owed")
        r["unapplied_total"] = round(max(0.0, (r["unapplied"] or 0) + sum(p["unapplied"] or 0 for p in live)), 2)
        r["owed"] = 0.0 if r["status"] in ("undone", "void") else round((r["expected"] or 0) - r["received"], 2)
    return rows


def sale(j: "Jimmy", sale_id: int) -> dict | None:
    return next(iter(sales(j, sale_id=sale_id)), None)


def unmatched(j: "Jimmy") -> list[dict]:
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(select(dj_payments).where(dj_payments.c.sale_id.is_(None),
                                                                     dj_payments.c.status == "active")
                                           .order_by(dj_payments.c.id))]


def _refresh(j: "Jimmy", sale_id: int, by: str) -> str:
    """Close a sale whose owed reached $0, reopen one that owes again. Returns the new status."""
    s = sale(j, sale_id)
    if s is None or s["status"] in ("undone", "void"):
        return s["status"] if s else ""
    want = "closed" if s["owed"] <= 0.004 else "open"
    if want != s["status"]:
        with j.db.engine.begin() as c:
            c.execute(update(dj_sales).where(dj_sales.c.id == sale_id).values(
                status=want, closed_at=j.now() if want == "closed" else None, updated=j.now()))
        j.db.log("deal_jacket_closed" if want == "closed" else "deal_jacket_reopened", car_id=s["car_id"] or None,
                 actor=by, person=by, sale=sale_id, stock=s["stock"], received=s["received"], owed=s["owed"])
    return want


def find_car(snap: Snapshot, vin: str, stock: str) -> Car | None:
    v, st = _vin(vin), _stock(stock)
    if len(v) >= 11:
        hit = next((c for c in snap.cars if _vin(c.vin) == v), None)
        if hit:
            return hit
    return next((c for c in snap.cars if st and _stock(c.stock) == st), None) if st else None


# ---- the Kintone sold-cars export ----------------------------------------------------------------
KCOLS = {
    "stock": ("stock number", "stock", "stock no", "stock #"),
    "vin": ("vin",),
    "year": ("year",), "make": ("make",), "model": ("model trim", "model"),
    "ptype": ("purchase type",), "source": ("source",), "buyer": ("buyer",),
    "sold_price": ("sold price", "sale price"), "sold_date": ("sold date", "sale date"),
    "title_in": ("title turned in",), "etf": ("etf or check",), "unapplied": ("unapplied funds",),
    "owed": ("owed",), "got_paid": ("date we got paid",), "notes": ("deal jacket notes", "sold title notes diane"),
    "net": ("net sold for",), "payoff": ("floorplan payoff",), "title_status": ("title status",),
}


def _text(blob: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return blob.decode(enc)
        except UnicodeDecodeError:
            continue
    return blob.decode("utf-8", errors="replace")


def is_kintone_list(blob: bytes) -> bool:
    head = _norm(_text(blob[:3000]).splitlines()[0] if blob else "")
    return "owed" in head.split() and ("sold price" in head or "net sold for" in head) and (
        "stock number" in head or "vin" in head.split())


def parse_kintone(blob: bytes) -> list[dict]:
    rows = list(csv.reader(io.StringIO(_text(blob))))
    if not rows:
        return []
    names = [_norm(h) for h in rows[0]]
    idx: dict[str, int] = {}
    for f, opts in KCOLS.items():
        for o in opts:
            if o in names:
                idx[f] = names.index(o)
                break
    out = []
    for r in rows[1:]:
        g = {f: (r[i].strip() if i < len(r) else "") for f, i in idx.items()}
        if not (g.get("vin") or g.get("stock")):
            continue
        out.append({
            "vin": _vin(g.get("vin")), "stock": (g.get("stock") or "").strip()[:64],
            "ymm": " ".join(x for x in (g.get("year"), g.get("make"), g.get("model")) if x)[:200],
            "purchase_type": (g.get("ptype") or "")[:40], "source": (g.get("source") or "")[:160],
            "buyer": (g.get("buyer") or "")[:80], "sold_price": _num(g.get("sold_price")),
            "sold_date": _iso(g.get("sold_date")), "title_in": _iso(g.get("title_in")),
            "etf": _num(g.get("etf")), "unapplied": _num(g.get("unapplied")), "owed": _num(g.get("owed")),
            "got_paid": _iso(g.get("got_paid")), "notes": (g.get("notes") or "").strip()[:2000],
            "net": _num(g.get("net")), "payoff": _num(g.get("payoff")),
            "title_status": (g.get("title_status") or "").strip()[:60],
        })
    return out


def _same_sale(rows: list[dict], vin: str, stock: str, sold: str, days: int = SAME_SALE_DAYS) -> dict | None:
    d = _date(sold)
    for r in rows:
        both = bool(vin) and len(vin) >= 11 and len(r.get("vin") or "") >= 11
        same = r["vin"] == vin if both else bool(stock) and _stock(r.get("stock") or "") == _stock(stock)
        if same:
            rd = _date(r["sold_date"] or "")
            if d is None or rd is None or abs((rd - d).days) <= days:
                return r
    return None


def _add_payment(j: "Jimmy", sale_id: int | None, *, amount: float | None, kind: str, by: str, paid_date: str = "",
                 unapplied: float | None = None, reference: str = "", vin: str = "", stock: str = "",
                 description: str = "", file_id: int | None = None, note: str = "", status: str = "active") -> int:
    with j.db.engine.begin() as c:
        return c.execute(insert(dj_payments).values(
            sale_id=sale_id, ts=j.now(), paid_date=paid_date[:10], amount=amount, unapplied=unapplied, kind=kind[:20],
            reference=(reference or "")[:120], vin=vin[:32], stock=stock[:64], description=(description or "")[:300],
            file_id=file_id, by=by[:200], note=(note or "")[:500], status=status)).inserted_primary_key[0]


def import_kintone(j: "Jimmy", snap: Snapshot, by: str, filename: str, blob: bytes) -> str:
    rows = parse_kintone(blob)
    if not rows:
        return f"{filename}: no cars found. It needs the Kintone columns Stock Number or VIN, Sold Price and Owed."
    sha = hashlib.sha256(blob).hexdigest()
    with j.db.engine.begin() as c:
        if c.execute(select(dj_files.c.id).where(dj_files.c.sha == sha)).first():
            return f"{filename}: already brought in. Nothing changed."
        fid = c.execute(insert(dj_files).values(ts=j.now(), filename=filename[:300], sha=sha, file_key="",
                                                ctype="text/csv", source="kintone", lines=len(rows), by=by)
                        ).inserted_primary_key[0]
        have = [_row(r) for r in c.execute(select(dj_sales))]
    added = closed = filled = paid = 0
    for r in rows:
        car = find_car(snap, r["vin"], r["stock"])
        # a sale that was undone, then the car sold again days later: Kintone's row is the resale, not the undone sale
        old = _same_sale([h for h in have if h.get("status") != "undone"], r["vin"], r["stock"], r["sold_date"]) \
            or _same_sale([h for h in have if h.get("status") == "undone"], r["vin"], r["stock"], r["sold_date"],
                          days=RESALE_DAYS)
        if old is None:
            owed = r["owed"]
            # The "Owed" export with Net Sold For (Dec 21): we expect the net; what Kintone already shows as paid
            # (floor plan payoff, ETF/check) comes in as one "Paid before Jimmy" payment so owed matches Kintone.
            before = round(r["net"] - owed, 2) if r["net"] is not None and owed is not None else 0.0
            if r["net"] is not None:
                expected = r["net"]
            else:
                expected = owed if owed and owed > 0 else (r["etf"] or r["sold_price"] or 0.0)
            with j.db.engine.begin() as c:
                sid = c.execute(insert(dj_sales).values(
                    vin=r["vin"], stock=r["stock"], car_id=car.id if car else "", ymm=r["ymm"],
                    purchase_type=r["purchase_type"], source=r["source"], buyer=r["buyer"], sold_date=r["sold_date"],
                    sold_price=r["sold_price"] if r["sold_price"] is not None else r["net"], expected=expected,
                    unapplied=r["unapplied"] or None, title_in=r["title_in"], title_status=r["title_status"],
                    notes=r["notes"], origin="kintone", status="open", created=j.now(), updated=j.now(),
                )).inserted_primary_key[0]
            have.append({"id": sid, "vin": r["vin"], "stock": r["stock"], "sold_date": r["sold_date"]})
            if r["net"] is not None and before > 0.004:
                how = "; ".join(x for x in (f"floor plan payoff {_m(r['payoff'])}" if r["payoff"] else "",
                                            f"ETF/check {_m(r['etf'])}" if r["etf"] else "") if x)
                _add_payment(j, sid, amount=before, kind="Kintone", by=by, paid_date=r["got_paid"], file_id=fid,
                             note="Paid before Jimmy (Kintone)" + (f": {how}" if how else ""))
                closed += 1 if not (owed and owed > 0) else 0
            elif not (owed and owed > 0):
                _add_payment(j, sid, amount=expected, kind="Kintone", by=by, paid_date=r["got_paid"], file_id=fid,
                             note="Paid before Jimmy (Kintone shows Owed $0)")
                closed += 1
            added += 1
            _refresh(j, sid, by)
            continue
        cur = sale(j, old["id"])
        if cur is None:
            continue
        fill = {k: r[k] for k in ("title_in", "purchase_type", "source", "buyer", "ymm") if r[k] and not cur[k]}
        if r["title_status"] and r["title_status"] != (cur["title_status"] or ""):
            fill["title_status"] = r["title_status"]
        if r["unapplied"] and cur["unapplied"] is None:
            fill["unapplied"] = r["unapplied"]
        elif not r["unapplied"] and cur["unapplied"] and cur["unapplied_total"] > 0:
            unapplied_received(j, cur["id"], by, r["got_paid"])  # Kintone no longer shows unapplied funds
            paid += 1
        if r["notes"] and r["notes"] not in (cur["notes"] or ""):
            fill["notes"] = ((cur["notes"] or "") + "\n" + r["notes"]).strip()[:4000]
        if car and not cur["car_id"]:
            fill["car_id"] = car.id
        if r["vin"] and not cur["vin"]:
            fill["vin"] = r["vin"]
        if fill:
            with j.db.engine.begin() as c:
                c.execute(update(dj_sales).where(dj_sales.c.id == cur["id"]).values(**fill, updated=j.now()))
            filled += 1
        if r["owed"] is not None and r["owed"] <= 0 and cur["status"] == "open" and cur["owed"] > 0:
            _add_payment(j, cur["id"], amount=cur["owed"], kind="Kintone", by=by, paid_date=r["got_paid"], file_id=fid,
                         note="Marked paid in Kintone (Owed $0)")
            paid += 1
            _refresh(j, cur["id"], by)
    with j.db.engine.begin() as c:
        c.execute(update(dj_files).where(dj_files.c.id == fid).values(matched=added))
    j.db.log("deal_jacket_kintone_import", person=by, actor=by, filename=filename, rows=len(rows), added=added,
             came_in_closed=closed, filled=filled, paid_in_kintone=paid)
    now = {x["id"]: x for x in sales(j)}
    still = sum(1 for x in now.values() if x["status"] == "open")
    msg = f"Kintone {filename}: {len(rows)} cars. {added} added. {still} cars on the list still owe money."
    if filled or paid:
        msg += f" {filled} already here got new details" + (f"; {paid} now paid in Kintone were closed" if paid else "") + "."
    return msg


# ---- Manheim sales (uploaded on Auction & NextGear) -------------------------------------------------
def _nearer(r: dict, m: dict, ms: list[dict]) -> bool:
    """A car sold, returned and sold again: another Manheim sale of this VIN is closer to this row's sold date."""
    rd, md = _date(r["sold_date"] or ""), _date(m["sale_date"])
    if rd is None or md is None:
        return False
    return any(x["vin"] == m["vin"] and x["sale_ts"] != m["sale_ts"]
               and abs((_date(x["sale_date"]) - rd).days) < abs((md - rd).days) for x in ms)


def _due(m: dict) -> float | None:
    """What Manheim owes us for a sale: its own balance while unpaid (it includes charges like a $50 inspection), else
    price minus sell fee. Other charges ($37.50 ...) are billed apart and don't come off the car's payment (Kintone's
    Net Sold For and the remittance report agree). None: a floored car, whose fee isn't on the file."""
    bal = m["sale_invoice_balance"] or 0
    if m["invoice_status"] == "UNPAID" and bal < 0:
        return round(-bal, 2)
    return None if m["sell_fee"] is None else round((m["sale_price"] or 0) - m["sell_fee"], 2)


def paid_before(m: dict) -> bool:
    """Manheim had already paid this sale, more than OLD_DAYS after it ran, when its Sales file first came in: a year of
    old sales must not turn into money due. It's put on the list only when a payment is waiting for it (paymatch.retry).
    An old sale Manheim still shows UNPAID (title held up) is real money due and is always added."""
    seen = m.get("first_seen")
    sold = _date(m["sale_date"])
    return bool(seen and sold) and m["invoice_status"] == "PAID" and (seen.date() - sold).days > OLD_DAYS


def add_manheim(j: "Jimmy", car: Car | None, m: dict) -> int:
    expected = _due(m) or round(m["sale_price"] or 0, 2)
    with j.db.engine.begin() as c:
        sid = c.execute(insert(dj_sales).values(
            vin=m["vin"], stock=car.stock if car else "", car_id=car.id if car else "", ymm=m["ymm"],
            purchase_type="", source=car.source if car else "", buyer=car.buyer if car else "",
            sold_date=m["sale_date"], sold_price=m["sale_price"], expected=expected, origin="manheim",
            manheim_ts=m["sale_ts"], status="open", created=j.now(), updated=j.now())).inserted_primary_key[0]
    j.db.log("deal_jacket_added", car_id=car.id if car else None, sale=sid, vin=m["vin"], sale_date=m["sale_date"],
             expected=expected, origin="manheim")
    return sid


def add_sold(j: "Jimmy", car: Car | None, k: dict) -> int:
    """A sale only Kintone knows (paymatch.kintone_sold): Manheim's Sales export goes back about a month (Marc, Dec 30). If a
    Manheim file with it does come in, sync_manheim ties the two together."""
    with j.db.engine.begin() as c:
        sid = c.execute(insert(dj_sales).values(
            vin=k["vin"], stock=k["stock"], car_id=k["car_id"], ymm=k["ymm"], purchase_type=k["purchase_type"],
            source=k["source"], buyer=k["buyer"], sold_date=k["sold_date"], sold_price=k["price"], expected=k["due"] or k["price"] or 0,
            origin="sold", status="open", created=j.now(), updated=j.now())).inserted_primary_key[0]
    j.db.log("deal_jacket_added", car_id=k["car_id"] or None, sale=sid, vin=k["vin"], sale_date=k["sold_date"],
             expected=k["due"] or k["price"], origin="sold")
    return sid


def off_list(j: "Jimmy") -> list[dict]:
    """Manheim sales that stand but aren't on this list: Manheim had paid them before their file came in."""
    from . import statements
    with j.db.engine.begin() as c:
        have = {(r.vin, r.manheim_ts) for r in c.execute(select(dj_sales.c.vin, dj_sales.c.manheim_ts))}
    return [m for m in statements.sales(j) if m["arb_status"] != statements.UNDONE and (m["vin"], m["sale_ts"]) not in have]


def tie_stock_only(j: "Jimmy", ms: list[dict]) -> int:
    """Kintone's Owed list can come with stock numbers and no VINs, and a sold car has left the cars in stock, so nothing ties
    the row to its Manheim sale and the car is on the list twice (live Dec 31: 11 cars from the 12/22 sale, $132,790). A stock
    number is the end of the VIN: the one Manheim car sold within RESALE_DAYS whose VIN ends that way is this car. A second copy
    comes off the list (Removed, where Put back undoes it); an only copy gets its VIN."""
    every = sales(j)
    loose = [s for s in every if s["origin"] == "kintone" and s["status"] == "open" and not s["vin"] and not s["manheim_ts"]
             and TWIN not in (s["notes"] or "")]  # put back by a person: it stays
    if not loose:
        return 0
    known = {(s["vin"], s["manheim_ts"]): s for s in every if s["manheim_ts"]}
    n = 0
    for s in loose:
        st, sd = _stock(s["stock"]), _date(s["sold_date"] or "")
        if len(st) < 6 or sd is None:
            continue
        hits = [m for m in ms if (m["vin"].endswith(st) or m["vin"].endswith(st[-6:])) and _date(m["sale_date"])
                and abs((_date(m["sale_date"]) - sd).days) <= RESALE_DAYS]
        if len({m["vin"] for m in hits}) != 1:
            continue
        m = min(hits, key=lambda x: abs((_date(x["sale_date"]) - sd).days))
        twin = known.get((m["vin"], m["sale_ts"]))
        if twin is None:
            with j.db.engine.begin() as c:
                c.execute(update(dj_sales).where(dj_sales.c.id == s["id"]).values(vin=m["vin"], updated=j.now()))
        elif any(p["status"] == "active" for p in s["payments"]):
            continue  # money was put on this copy: a person decides
        else:
            fill = {k: s[k] for k in ("stock", "purchase_type", "source", "buyer", "title_in", "title_status", "unapplied") if s[k] and not twin[k]}
            if fill:
                with j.db.engine.begin() as c:
                    c.execute(update(dj_sales).where(dj_sales.c.id == twin["id"]).values(**fill, updated=j.now()))
            remove(j, s["id"], "Jimmy", f"{TWIN} {m['vin']}")
        n += 1
    return n


def sync_manheim(j: "Jimmy", snap: Snapshot) -> int:
    """Add Manheim sales that aren't on the list; an undone sale ("Buyer withdrew") leaves the list owing nothing. Then
    payments still waiting for a car are tried again."""
    from . import statements
    try:
        ms = statements.sales(j)
    except Exception:  # noqa: BLE001  (table not there yet)
        return 0
    tie_stock_only(j, ms)
    with j.db.engine.begin() as c:
        have = [_row(r) for r in c.execute(select(dj_sales))]
    n = 0
    cars: dict[str, Car] = {}
    for x in snap.cars:
        cars.setdefault(_vin(x.vin), x)
    known = {(r["vin"], r["manheim_ts"]): r for r in reversed(have) if r["manheim_ts"]}
    loose = [r for r in have if not r["manheim_ts"]]  # from Kintone's list, not paired with a Manheim sale yet
    for m in sorted(ms, key=lambda x: x["sale_ts"]):
        car = cars.get(m["vin"])
        old = known.get((m["vin"], m["sale_ts"]))
        if old is None:
            st = _stock(car.stock) if car else ""
            old = _same_sale([r for r in loose if not r["manheim_ts"] and (r["vin"] == m["vin"] or (st and _stock(r["stock"]) == st))
                              and not _nearer(r, m, ms)], m["vin"], car.stock if car else "", m["sale_date"])
        if m["arb_status"] == statements.UNDONE:
            if old and old["status"] != "undone":
                with j.db.engine.begin() as c:
                    c.execute(update(dj_sales).where(dj_sales.c.id == old["id"]).values(
                        status="undone", manheim_ts=m["sale_ts"], closed_at=j.now(), updated=j.now()))
                j.db.log("deal_jacket_undone", car_id=old["car_id"] or None, sale=old["id"], stock=old["stock"],
                         sale_date=m["sale_date"])
                old["status"], old["manheim_ts"] = "undone", m["sale_ts"]
            continue
        if old:
            if not old["manheim_ts"]:
                with j.db.engine.begin() as c:
                    c.execute(update(dj_sales).where(dj_sales.c.id == old["id"]).values(
                        manheim_ts=m["sale_ts"], vin=old.get("vin") or m["vin"]))
                old["manheim_ts"] = m["sale_ts"]
            due = _due(m)
            if (old.get("origin") == "manheim" and old.get("status") == "open" and due is not None
                    and abs((old.get("expected") or 0) - due) > 0.004 and m["invoice_status"] == "UNPAID"
                    and not old.get("notes")):  # notes: someone changed what we expect
                with j.db.engine.begin() as c:
                    c.execute(update(dj_sales).where(dj_sales.c.id == old["id"]).values(expected=due, updated=j.now()))
            continue
        if paid_before(m):
            continue
        add_manheim(j, car, m)
        n += 1
    from . import paymatch
    paymatch.retry(j, snap)
    paymatch.paid_in_kintone(j)
    paymatch.settle_floored(j)  # Manheim paid NextGear for the floored ones (Marc, Dec 22)
    return n


# ---- payment receipts and NextGear statements ---------------------------------------------------
def _match(j: "Jimmy", vin: str, stock: str, when: str, sold: str = "") -> dict | None:
    """The sale a payment is for: by VIN (full, or last 6-8 if only one car has it), else stock number. A car sold
    twice: the sale with the same sold date, else the open one sold last before the payment."""
    v, st = _vin(vin), _stock(stock)
    if not v and not st:
        return None
    every = sales(j)
    hits: list[dict] = []
    if len(v) >= 11:
        hits = [s for s in every if s["vin"] == v]
    elif len(v) >= 6:
        hits = [s for s in every if s["vin"].endswith(v)]
        if len({s["vin"] for s in hits}) > 1:
            hits = []
    if not hits and st:
        hits = [s for s in every if _stock(s["stock"]) == st]
    if not hits:
        return None
    sd = _date(sold)
    if sd:
        near = [s for s in hits if _date(s["sold_date"] or "") and abs((_date(s["sold_date"]) - sd).days) <= 3]
        if near:
            return min(near, key=lambda s: abs((_date(s["sold_date"]) - sd).days))
        # money for an earlier sale (undone, not on this list) never counts toward the resale
        hits = [s for s in hits if not (s["manheim_ts"] and (_date(s["manheim_ts"]) - sd).days > RESALE_DAYS)]
        if not hits:
            return None
    live = [s for s in hits if s["status"] in ("open", "closed")] or hits
    pool = [s for s in live if s["status"] == "open"] or live
    if when:
        pool = [s for s in pool if s["sold_date"] and s["sold_date"] <= when] or pool
    return max(pool, key=lambda s: s["sold_date"] or "")


def _counted(s: dict, amount: float, when: str) -> dict | None:
    d = _date(when)
    for p in s["payments"]:
        if p["status"] != "active" or p["amount"] is None or abs(p["amount"] - amount) > 0.005:
            continue
        pd = _date(p["paid_date"] or "")
        if d is None or pd is None or abs((pd - d).days) <= SAME_PAYMENT_DAYS:
            return p
    return None


def _as_text(filename: str, blob: bytes) -> tuple[bytes, str] | None:
    """A spreadsheet or CSV as plain text for Claude; None for a PDF or picture."""
    low = filename.lower()
    if blob[:2] == b"PK" or low.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
        buf = io.StringIO()
        w = csv.writer(buf)
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                if any(v not in (None, "") for v in row):
                    w.writerow(["" if v is None else v for v in row])
        return buf.getvalue().encode(), "text/csv"
    if low.endswith((".csv", ".txt")) or not (blob[:4] == b"%PDF" or blob[:3] == b"\xff\xd8\xff" or blob[:4] == b"\x89PNG"
                                              or low.endswith((".pdf", ".jpg", ".jpeg", ".png", ".heic", ".webp"))):
        return _text(blob).encode(), "text/plain"
    return None


def _media(filename: str, blob: bytes) -> str:
    low = filename.lower()
    if blob[:4] == b"%PDF" or low.endswith(".pdf"):
        return "application/pdf"
    if blob[:4] == b"\x89PNG" or low.endswith(".png"):
        return "image/png"
    if low.endswith(".webp"):
        return "image/webp"
    return "image/jpeg"


def _same_ref(j: "Jimmy", reference: str, vin: str, amount: float) -> bool:
    """The same Manheim payment line (payment # / invoice #) already in, from an overlapping report."""
    if not reference:
        return False
    with j.db.engine.begin() as c:
        rows = c.execute(select(dj_payments.c.amount).where(dj_payments.c.reference == reference[:120],
                                                            dj_payments.c.vin == vin[:32],
                                                            dj_payments.c.status != "void")).all()
    return any(abs((r.amount or 0) - amount) < 0.005 for r in rows)


HISTORY_CSV = "application/csv"  # a Payment History that came as CSV; the remittance report is kept as text/csv


def _fuller(j: "Jimmy", ref: str, vin: str, amount: float, note: str, by: str) -> bool:
    """A remittance line for a payment already in from the Payment History, which shows it after Manheim's deductions:
    the same payment, so it takes the remittance's amount instead of being added again."""
    with j.db.engine.begin() as c:
        p = c.execute(select(dj_payments).join(dj_files, dj_files.c.id == dj_payments.c.file_id).where(
            dj_payments.c.reference == ref[:120], dj_payments.c.vin == vin[:32], dj_payments.c.status == "active",
            dj_files.c.ctype.like("%spreadsheet%") | (dj_files.c.ctype == HISTORY_CSV))).first()
        if p is None:
            return False
        c.execute(update(dj_payments).where(dj_payments.c.id == p.id).values(amount=amount, note=note[:500]))
    if p.sale_id:
        _refresh(j, p.sale_id, by)
    return True


def load_lines(j: "Jimmy", by: str, filename: str, blob: bytes, ctype: str, ext: str, source: str, reference: str,
               lines: list[dict], note: str = "") -> str:
    """Keep the paper, then take each car's payment off what it owes. A line: vin, stock, amount, paid_date,
    sold_date, unapplied, reference, description, kind (Manheim / NextGear / Other)."""
    sha = hashlib.sha256(blob).hexdigest()
    key = f"dealjacket/{j.now():%Y-%m}/{sha[:24]}.{ext}"
    j.photo_store.put(key, blob, ctype)
    with j.db.engine.begin() as c:
        fid = c.execute(insert(dj_files).values(
            ts=j.now(), filename=filename[:300], sha=sha, file_key=key, ctype=ctype, source=source,
            reference=reference[:120], lines=len(lines), by=by, note=note[:500])).inserted_primary_key[0]
    from . import mhmail, paymatch
    numbers = {m.group(1) for ln in lines if (m := re.match(r"Manheim payment (\S+) / ", str(ln.get("reference") or "")))}
    mhmail.replace(j, numbers, by)
    matched = waiting = dup = closed = arbs = 0
    for ln in lines:
        amt, vin, stock = ln["amount"], _vin(ln.get("vin")), str(ln.get("stock") or "").strip()
        ref = str(ln.get("reference") or reference or "")
        if _same_ref(j, ref, vin, amt) or (ln.get("arb") is not None and _fuller(j, ref, vin, amt, ln.get("note") or "", by)):
            dup += 1
            continue
        s = _match(j, vin, stock, ln.get("paid_date") or "", ln.get("sold_date") or "")
        if s is not None and not ln.get("reference") and _counted(s, amt, ln.get("paid_date") or ""):
            dup += 1
            continue
        # arbitration money for a car that isn't a sale on this list (Buyer withdrew / Buyer bought on a re-run):
        # kept and shown under "Arbitration money from Manheim", not asked about
        if s is not None and ln.get("arb") and amt < (s["expected"] or 0) / 2:
            s = None  # an adjustment near the sale's date isn't the sale's money
        arb_only = s is None and bool(ln.get("arb"))
        if s is not None:
            paymatch.drop_worked_out(j, s["id"])
        _add_payment(j, s["id"] if s else None, amount=amt, kind=ln.get("kind") or "Other", by=by,
                     paid_date=ln.get("paid_date") or "", unapplied=ln.get("unapplied"), reference=ref, vin=vin,
                     stock=stock, description=str(ln.get("description") or ""), file_id=fid, note=ln.get("note") or "",
                     status="arb" if arb_only else "active")
        if arb_only:
            arbs += 1
            continue
        if s is None:
            waiting += 1
            continue
        matched += 1
        if source == "manheim":
            paymatch.small_charge(j, s["id"])
        if _refresh(j, s["id"], by) == "closed":
            closed += 1
    mhmail.after_report(j, numbers)
    with j.db.engine.begin() as c:
        c.execute(update(dj_files).where(dj_files.c.id == fid).values(matched=matched))
    j.db.log("deal_jacket_receipt", person=by, actor=by, file_id=fid, filename=filename, source=source,
             lines=len(lines), matched=matched, waiting=waiting, duplicates=dup, closed=closed, arbitration=arbs)
    msg = f"{filename}: {len(lines)} car payments. {matched} matched"
    msg += f", {closed} deal jackets now at $0" if closed else ""
    msg += f", {dup} already counted" if dup else ""
    msg += f", {arbs} arbitration payments for cars not on the list" if arbs else ""
    msg += f", {waiting} need a car (below)" if waiting else ""
    return msg + "."


# ---- Manheim "Seller Payment Remittance Detail with Pricing" (CSV) -----------------------------------
def is_remittance(blob: bytes) -> bool:
    head = _norm(_text(blob[:4000]))
    return "payment amount" in head and "payment" in head and "vin" in head.split() and "sub total" in head


def parse_remittance(blob: bytes) -> list[dict]:
    """One line per car payment. Sub-Total is what the car paid us; AR Deduct is Manheim keeping money we owe it for
    something else, so the car still counts as paid the Sub-Total (the deduction goes in the note). Total rows
    are skipped. Rows with an Arb Status (Buyer bought / Buyer withdrew) are arbitration money for that VIN."""
    rows = list(csv.reader(io.StringIO(_text(blob))))
    hi = next((i for i, r in enumerate(rows) if "vin" in [_norm(x) for x in r]
               and any(_norm(x) == "payment amount" for x in r)), None)
    if hi is None:
        return []
    names = [_norm(x) for x in rows[hi]]

    def col(r: list[str], *opts: str) -> str:
        for o in opts:
            if o in names and names.index(o) < len(r):
                return r[names.index(o)].strip()
        return ""

    out = []
    for r in rows[hi + 1:]:
        vin = _vin(col(r, "vin"))
        if len(vin) < 11:
            continue
        sub, pay, ar = _num(col(r, "sub total").replace("(", "-").replace(")", "")), \
            _num(col(r, "payment amount").replace("(", "-").replace(")", "")), \
            _num(col(r, "ar deduct").replace("(", "-").replace(")", ""))
        amt = sub if sub is not None else pay
        if amt is None:
            continue
        arb = col(r, "arb status")
        ptype = col(r, "payment type")
        note = []
        if ar:
            note.append(f"Manheim kept {_m(abs(ar))} (AR deduct) from this payment")
        if arb:
            note.append(f"Arbitration: {arb.title()}")
        ymm = " ".join(x for x in (col(r, "year"), col(r, "make"), col(r, "model"), col(r, "trim")) if x)
        out.append({
            "vin": vin, "stock": "", "amount": amt, "paid_date": _iso(col(r, "payment date")),
            "sold_date": _iso(col(r, "sold date")), "unapplied": None,
            "reference": f"Manheim payment {col(r, 'payment')} / invoice {col(r, 'invoice')}".strip(),
            "description": f"{ymm} · {ptype} · {col(r, 'sale location').title()}".strip(" ·")[:300],
            "kind": "NextGear" if re.search(r"floor|nextgear|ngc|payoff", ptype, re.I) else "Manheim",
            "note": "; ".join(note), "arb": arb,
        })
    return out


def read_receipt(j: "Jimmy", snap: Snapshot, by: str, filename: str, blob: bytes) -> str:
    sha = hashlib.sha256(blob).hexdigest()
    with j.db.engine.begin() as c:
        old = c.execute(select(dj_files).where(dj_files.c.sha == sha)).first()
    if old:
        return f"{filename}: already uploaded {_d(_row(old)['ts'].date())} by {_row(old)['by']}. Nothing changed."
    if blob[:2] != b"PK" and is_remittance(blob):
        lines = parse_remittance(blob)
        if not lines:
            return f"{filename}: no car payments found on it. Nothing changed."
        return "Manheim " + load_lines(j, by, filename, blob, "text/csv", "csv", "manheim", "", lines)
    try:
        conv = _as_text(filename, blob)
        if conv is None:
            from . import imagefix
            send, ctype = imagefix.fix(blob, _media(filename, blob), filename)  # iPhone HEIC -> JPEG, paper size
        else:
            send, ctype = conv
        reading = j.brain.read_payments(send, ctype)
    except Exception as e:  # noqa: BLE001
        j.db.log("deal_jacket_read_failed", person=by, filename=filename, error=repr(e)[:500])
        return f"{filename}: Jimmy couldn't read it ({str(e)[:120]}). Nothing changed."
    src = reading.get("source") or "other"
    kind = {"manheim": "Manheim", "nextgear": "NextGear"}.get(src, "Other")
    lines = []
    for ln in reading.get("lines") or []:
        amt = _num(ln.get("amount"))
        if ln.get("kind") != "payment" or not amt:
            continue
        lines.append({"vin": ln.get("vin") or "", "stock": ln.get("stock") or "", "amount": amt,
                      "paid_date": _iso(ln.get("paid_date")) or _iso(reading.get("doc_date")), "sold_date": "",
                      "unapplied": _num(ln.get("unapplied_funds")), "reference": str(ln.get("reference") or ""),
                      "description": str(ln.get("description") or ""), "kind": kind})
    if not lines:
        j.db.log("deal_jacket_receipt_empty", person=by, filename=filename, notes=reading.get("notes", ""))
        return f"{filename}: no car payments found on it. Nothing changed." + (
            f" ({reading['notes'][:150]})" if reading.get("notes") else "")
    ext = "xlsx" if blob[:2] == b"PK" else "csv" if conv is not None else \
        {"application/pdf": "pdf", "image/png": "png"}.get(_media(filename, blob), "jpg")
    ctype0 = {"pdf": "application/pdf", "png": "image/png", "csv": "text/csv", "jpg": "image/jpeg",
              "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}[ext]
    return f"{kind} " + load_lines(j, by, filename, blob, ctype0, ext, src, str(reading.get("reference") or ""),
                                   lines, str(reading.get("notes") or ""))


def upload(j: "Jimmy", snap: Snapshot, by: str, filename: str, blob: bytes) -> str:
    """Any file dropped on the page: the Kintone list, a Manheim Sales export or NextGear Exportable Inventory
    (handed to Auction & NextGear), or a payment receipt / statement (read by Claude)."""
    from . import statements
    name = (filename or "file").strip()[:300]
    if not blob:
        return f"{name}: the file was empty."
    if len(blob) > MAX_BYTES:
        return f"{name}: too big (over 25 MB)."
    if blob[:2] != b"PK" and is_kintone_list(blob):
        return import_kintone(j, snap, by, name, blob)
    from . import paymatch
    pk = paymatch.kind_of(blob)
    if pk:
        return paymatch.upload(j, snap, by, name, blob, pk)
    if paymatch.looks_like_history(blob):  # never read by Claude: its lines wouldn't be known as ones already in
        return (f"{name}: this is a Manheim Payment History, but its columns aren't ones Jimmy knows, so Manheim may have changed the report. "
                "Nothing changed.")
    kind = statements.kind_of(name, blob)
    if kind == "manheim":
        return statements.upload(j, snap, by, name, blob)
    if kind == "nextgear":
        try:
            _run, units = statements.parse_nextgear(blob)
        except Exception:  # noqa: BLE001
            units = []
        if units:
            return statements.upload(j, snap, by, name, blob)
    return read_receipt(j, snap, by, name, blob)


# ---- by hand -------------------------------------------------------------------------------------
def record_payment(j: "Jimmy", sale_id: int, by: str, amount: str, kind: str, paid_date: str, reference: str,
                   note: str) -> str:
    s = sale(j, sale_id)
    amt = _num(amount)
    if s is None:
        return "That sale isn't on the list."
    if amt is None or abs(amt) < 0.005:
        return "Type the amount we were paid."
    when = _iso(paid_date) or j.today().isoformat()
    _add_payment(j, sale_id, amount=amt, kind=kind if kind in KINDS else "Other", by=by, paid_date=when,
                 reference=reference, note=note)
    j.db.log("deal_jacket_payment", car_id=s["car_id"] or None, actor=by, person=by, sale=sale_id, stock=s["stock"],
             kind=kind, paid_date=when)
    st = _refresh(j, sale_id, by)
    left = sale(j, sale_id)["owed"]
    return f"{_m(amt)} recorded for {s['stock'] or s['vin'][-6:]}." + (
        " Owed is $0: deal jacket closed." if st == "closed" else f" Still owed {_m(left)}.")


def pay_rest(j: "Jimmy", sale_id: int, by: str, kind: str, paid_date: str, reference: str) -> str:
    s = sale(j, sale_id)
    rest = 0.0 if s is None else s["owed"]
    if s is None or rest <= 0:
        return "Nothing owed on that one."
    return record_payment(j, sale_id, by, str(rest), kind, paid_date, reference, "Paid in full")


def unapplied_received(j: "Jimmy", sale_id: int, by: str, paid_date: str) -> str:
    """NextGear's unapplied funds for this car were used or withdrawn: the car stops showing them (never owed)."""
    s = sale(j, sale_id)
    if s is None or s["unapplied_total"] <= 0:
        return "No unapplied funds on that one."
    when = _iso(paid_date) or j.today().isoformat()
    _add_payment(j, sale_id, amount=0.0, unapplied=-s["unapplied_total"], kind="NextGear", by=by, paid_date=when,
                 note=f"Unapplied funds {_m(s['unapplied_total'])} received from NextGear")
    j.db.log("deal_jacket_unapplied_received", car_id=s["car_id"] or None, actor=by, person=by, sale=sale_id,
             stock=s["stock"])
    st = _refresh(j, sale_id, by)
    return f"Unapplied funds {_m(s['unapplied_total'])} marked used or withdrawn for {s['stock'] or s['vin'][-6:]}." + (
        " Owed is $0: deal jacket closed." if st == "closed" else "")


def set_expected(j: "Jimmy", sale_id: int, by: str, amount: str, why: str) -> str:
    s = sale(j, sale_id)
    amt = _num(amount)
    if s is None or amt is None:
        return "Type what we should be paid in total for this car."
    with j.db.engine.begin() as c:
        c.execute(update(dj_sales).where(dj_sales.c.id == sale_id).values(
            expected=amt, updated=j.now(),
            notes=((s["notes"] or "") + f"\n{j.today():%m/%d/%Y} {by}: expected {_m(s['expected'])} -> {_m(amt)}"
                   + (f" ({why.strip()[:200]})" if why.strip() else "")).strip()[:4000]))
    j.db.log("deal_jacket_expected", car_id=s["car_id"] or None, actor=by, person=by, sale=sale_id, stock=s["stock"],
             why=why[:200])
    _refresh(j, sale_id, by)
    return f"{s['stock'] or s['vin'][-6:]}: we now expect {_m(amt)} in total."


def remove(j: "Jimmy", sale_id: int, by: str, why: str) -> str:
    """Take a car off the list (Marc, Dec 21: "i have to remove one after i uploaded it"). It stays off: uploading
    the Kintone list or a Manheim file again matches the removed sale and never re-adds or reopens it. Put back
    undoes it."""
    s = sale(j, sale_id)
    if s is None:
        return "That sale isn't on the list."
    if not why.strip():
        return "Say why it comes off the list (wrong car, not ours, paid outside Jimmy ...)."
    if s["status"] == "void":
        return "Already removed."
    with j.db.engine.begin() as c:
        c.execute(update(dj_sales).where(dj_sales.c.id == sale_id).values(
            status="void", closed_at=j.now(), updated=j.now(),
            notes=((s["notes"] or "") + f"\n{j.today():%m/%d/%Y} {by}: removed from the list ({why.strip()[:300]})"
                   ).strip()[:4000]))
    j.db.log("deal_jacket_removed", car_id=s["car_id"] or None, actor=by, person=by, sale=sale_id, stock=s["stock"],
             owed=s["owed"], why=why.strip()[:300])
    return f"{s['stock'] or s['vin'][-6:]} removed from Deal Jacket Closing. It won't come back if the file is uploaded again."


def put_back(j: "Jimmy", sale_id: int, by: str) -> str:
    s = sale(j, sale_id)
    if s is None or s["status"] != "void":
        return "That car isn't removed."
    with j.db.engine.begin() as c:
        c.execute(update(dj_sales).where(dj_sales.c.id == sale_id).values(
            status="open", closed_at=None, updated=j.now(),
            notes=((s["notes"] or "") + f"\n{j.today():%m/%d/%Y} {by}: put back on the list").strip()[:4000]))
    j.db.log("deal_jacket_put_back", car_id=s["car_id"] or None, actor=by, person=by, sale=sale_id, stock=s["stock"])
    _refresh(j, sale_id, by)
    return f"{s['stock'] or s['vin'][-6:]} is back on the list."


def add_note(j: "Jimmy", sale_id: int, by: str, note: str) -> str:
    s = sale(j, sale_id)
    if s is None or not note.strip():
        return "Type a note first."
    with j.db.engine.begin() as c:
        c.execute(update(dj_sales).where(dj_sales.c.id == sale_id).values(
            notes=((s["notes"] or "") + f"\n{j.today():%m/%d/%Y} {by}: {note.strip()[:500]}").strip()[:4000],
            updated=j.now()))
    j.db.log("deal_jacket_note", car_id=s["car_id"] or None, actor=by, person=by, sale=sale_id)
    return "Note saved."


def void_payment(j: "Jimmy", pay_id: int, by: str) -> str:
    with j.db.engine.begin() as c:
        p = c.execute(select(dj_payments).where(dj_payments.c.id == pay_id)).first()
        if p is None or p.status != "active":
            return "That payment is already voided."
        c.execute(update(dj_payments).where(dj_payments.c.id == pay_id).values(
            status="void", voided_by=by, voided_at=j.now()))
    j.db.log("deal_jacket_payment_void", actor=by, person=by, payment=pay_id, sale=p.sale_id)
    if p.sale_id:
        _refresh(j, p.sale_id, by)
    return "Payment voided."


def match_line(j: "Jimmy", snap: Snapshot, pay_id: int, by: str, which: str) -> str:
    """A receipt line that needed a car: match it (stock or VIN), or mark it Not ours."""
    with j.db.engine.begin() as c:
        p = c.execute(select(dj_payments).where(dj_payments.c.id == pay_id)).first()
    if (p is not None and p.sale_id is None and p.status == "arb" and p.voided_by and which.strip().lower() == "put back"):
        with j.db.engine.begin() as c:
            c.execute(update(dj_payments).where(dj_payments.c.id == pay_id).values(
                status="active", note="", voided_by=None, voided_at=None))
        j.db.log("deal_jacket_put_back_line", actor=by, person=by, payment=pay_id, vin=p.vin)
        return "Put back under Needs a car."
    if p is None or p.sale_id is not None or p.status != "active":
        return "That line is already sorted."
    if which.strip().lower() in ("not ours", "notours"):
        with j.db.engine.begin() as c:
            c.execute(update(dj_payments).where(dj_payments.c.id == pay_id).values(
                status="notours", voided_by=by, voided_at=j.now()))
        j.db.log("deal_jacket_not_ours", actor=by, person=by, payment=pay_id)
        return "Marked Not ours."
    if which.strip().lower() == "not sale money":  # ours, but not what a car sold for: a refund on a car we bought, say
        with j.db.engine.begin() as c:
            c.execute(update(dj_payments).where(dj_payments.c.id == pay_id).values(
                status="arb", note="Not sale money", voided_by=by, voided_at=j.now()))
        j.db.log("deal_jacket_other_money", actor=by, person=by, payment=pay_id, vin=p.vin, why="Not sale money")
        return "Kept under Not sale money."
    s = _match(j, which, which, p.paid_date or "")
    if s is None:  # an older sale Manheim had already paid isn't on the list until a payment needs it
        v = _vin(which)
        old = [m for m in off_list(j) if len(v) >= 6 and m["vin"].endswith(v) and m["sale_date"] <= (p.paid_date or "9")]
        if len({m["vin"] for m in old}) == 1:
            m = max(old, key=lambda m: m["sale_ts"])
            s = sale(j, add_manheim(j, find_car(snap, m["vin"], ""), m))
    if s is None:  # older than Manheim's Sales files go back: Kintone has the sale
        from . import paymatch
        v, st, day = _vin(which), _stock(which), p.paid_date or "9"
        found, _ = paymatch.kintone_sold(j, [day])
        old = [k for ks in found.values() for k in ks if (k["due"] or k["price"]) and k["sold_date"] <= day
               and (len(v) >= 6 and k["vin"].endswith(v) or st and _stock(k["stock"]) == st)]
        if len({k["vin"] for k in old}) == 1:
            s = sale(j, add_sold(j, None, max(old, key=lambda k: k["sold_date"])))
    if s is None:
        return f"No sold car matches {which!r} on the list, on the Manheim Sales files or in Kintone."
    with j.db.engine.begin() as c:
        c.execute(update(dj_payments).where(dj_payments.c.id == pay_id).values(sale_id=s["id"]))
    j.db.log("deal_jacket_matched", actor=by, person=by, payment=pay_id, sale=s["id"], car_id=s["car_id"] or None)
    st = _refresh(j, s["id"], by)
    return f"Matched to {s['stock'] or s['vin'][-6:]}." + (" Owed is $0: deal jacket closed." if st == "closed" else "")


# ---- hints from Manheim and NextGear ---------------------------------------------------------------
def _hints(j: "Jimmy") -> tuple[dict[str, dict], set[str], set[str]]:
    """(latest Manheim sale per VIN, VINs on the current NextGear report, VINs ever on a NextGear report)."""
    from . import statements
    try:
        ms: dict[str, dict] = {}
        for m in statements.sales(j):
            if m["vin"] not in ms or m["sale_ts"] > ms[m["vin"]]["sale_ts"]:
                ms[m["vin"]] = m
        with j.db.engine.begin() as c:
            cur = {r.vin for r in c.execute(select(statements.ng_units.c.vin).where(statements.ng_units.c.current))}
            ever = {r.vin for r in c.execute(select(statements.ng_units.c.vin))}
        return ms, cur, ever
    except Exception:  # noqa: BLE001
        return {}, set(), set()


def _hint(s: dict, ms: dict, cur: set, ever: set) -> str:
    out = []
    m = ms.get(s["vin"])
    if m:
        out.append(f"Manheim invoice {escape(m['invoice_status'] or '?')}"
                   + (f" {escape(m['paid_date'][:10])}" if m["invoice_status"] == "PAID" and m["paid_date"] else ""))
    if s["vin"] in cur:
        out.append("<span class=warn>still on NextGear</span>")
    elif s["vin"] in ever:
        out.append("off NextGear (paid off)")
    return "<br>".join(f"<small>{x}</small>" for x in out)


# ---- pages ------------------------------------------------------------------------------------------
CSS = (".dj td,.dj th{padding:6px 8px;border-bottom:1px solid #eee;vertical-align:top;font-size:14px;text-align:left}"
       ".dj .num{text-align:right;white-space:nowrap}.dj .warn{color:#c62828;font-weight:600}.dj small{color:#666}"
       ".dj .tiles{display:flex;gap:10px;flex-wrap:wrap;margin:0 0 12px}.dj .tile{background:#f5f6f8;border-radius:10px;"
       "padding:10px 14px;min-width:150px}.dj .tile b{display:block;font-size:22px}.dj input[type=text],.dj input[type=date],"
       ".dj select{padding:6px 8px;font-size:15px;width:auto;display:inline-block;margin:2px 0}"
       ".dj form button{margin:2px 0}.dj details{margin:6px 0}.dj .tabs a{margin-right:14px}")


def _carcell(j: "Jimmy", snap: Snapshot, s: dict) -> str:
    from . import carpage
    car = next((c for c in snap.cars if c.id == s["car_id"]), None) if s["car_id"] else None
    label = escape(s["stock"] or s["vin"][-6:] or "?")
    link = f"/dashboard/dealjacket/{s['id']}"
    sub = escape(s["ymm"] or (f"{car.year} {car.make} {car.model}" if car else ""))
    vin = f" · ..{escape(s['vin'][-6:])}" if s["vin"] else ""
    carl = f" · <a href='{escape(carpage.path(j.cfg, car))}'>car page</a>" if car else ""
    return f"<a href='{link}'><b>{label}</b></a><br><small>{sub}{vin}{carl}</small>"


def _title(s: dict) -> str:
    """Title column: turned-in date, else Kintone's Title Status (red when not validated), else 'no title'."""
    st = (s.get("title_status") or "").strip()
    d = _d(s["title_in"])
    if st:
        bad = st.upper() not in ("VALIDATED", "YES")
        tag = f"<small class='{'warn' if bad and s['status'] == 'open' else ''}'>{escape(st.title())}</small>"
        return f"{d}<br>{tag}" if d else tag
    return d or ("<small class=warn>no title</small>" if s["status"] == "open" else "")


def _days(j: "Jimmy", s: dict) -> int | None:
    d = _date(s["sold_date"] or "")
    return (j.today() - d).days if d else None


def render_body(j: "Jimmy", snap: Snapshot, flash: str, show: str = "open", q: str = "",
                day: str = "") -> str:
    from . import paymatch
    sync_manheim(j, snap)
    every = sales(j)
    ms, cur, ever = _hints(j)
    opn = [s for s in every if s["status"] == "open"]
    unap = sum(s["unapplied_total"] for s in every if s["status"] in ("open", "closed"))
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    tiles = ("<div class=tiles>" + paymatch.headline(j, opn, lambda s: (_days(j, s) or 0) > 7) +
             f"<div class=tile>Unapplied funds at NextGear<b>{_m(unap)}</b><small>not counted in owed</small></div></div>")
    up = ("<div class='card dj'><form method=post action=/dashboard/dealjacket/upload enctype=multipart/form-data>"
          "<p style='margin-top:0'><b>Upload Manheim's Payment History and NextGear's Disbursement Detail</b>, or any "
          "payment receipt (Excel, CSV, PDF or photo, several at once).</p><p><input type=file name=file multiple "
          "accept='.pdf,.csv,.xlsx,.jpg,.jpeg,.png,.heic,image/*'> <button>Upload</button></p>"
          "<p class=muted style='margin:0'>Jimmy reads each car's payment and takes it off what's owed. A car stays here "
          "until it's owed $0. The same file twice is refused, and the same payment for a car on two papers is "
          "counted once. Also takes the Kintone sold-cars list (CSV) and the Manheim Sales export.</p></form></div>")
    sec_un = ""
    un = unmatched(j)
    if un:
        gs = paymatch.groups(j, un)

        def lines(ps: list[dict]) -> str:
            return "".join(
                f"<tr><td>{escape(p['stock'] or '')}{' · ' if p['stock'] and p['vin'] else ''}{escape(p['vin'] or '')}"
                f"<br><small>{escape(p['description'] or '')}{'<br>' + escape(p['kintone']) if p.get('kintone') else ''}</small></td><td>{_d(p['paid_date'])}<br><small>"
                f"{escape(p['kind'])} {escape(p['reference'] or '')}</small></td><td class=num>{_m(p['amount'])}</td>"
                f"<td><form method=post action=/dashboard/dealjacket/line/{p['id']} style='margin:0'>"
                f"<input type=text name=which placeholder='stock or VIN' size=12> <button>Match</button> "
                f"<button name=which value='not sale money'>Not sale money</button> "
                f"<button name=which value='not ours'>Not ours</button></form></td></tr>" for p in ps)

        def band(g: dict) -> str:
            n = len(g["lines"])
            every = (f"<form method=post action=/dashboard/dealjacket/lines style='margin:6px 0 0'><input type=hidden name=ids value='"
                     f"{','.join(str(p['id']) for p in g['lines'])}'><button>Keep all {n} as Not sale money</button></form>"
                     if g["bulk"] and n > 1 else "")
            return (f"<tr style='background:#eef0f3'><th colspan=4>{escape(g['title'])} ({n}, {_m(sum(p['amount'] or 0 for p in g['lines']))})"
                    f"<br><small>{escape(g['help'])}</small>{every}</th></tr>")
        rows = "".join(band(g) + lines(g["lines"]) for g in gs)
        load = next((g for g in gs if g["key"] == "load"), None)
        first = f"<p><b>{len(load['lines'])} are for sales not in Jimmy yet.</b> {escape(load['help'])}</p>" if load else ""
        sec_un = (f"<h2>Needs a car ({len(un)})</h2><div class='card dj'><p class=muted style='margin-top:0'>Payment lines "
                  "Jimmy couldn't match to a sold car, grouped by what clears them. Not sale money = ours, but not what a car sold for (a refund on a car we bought).</p>" + first + "<table><tr><th>On the "
                  f"paper</th><th>Paid</th><th class=num>Amount</th><th></th></tr>{rows}</table></div>")
    qq = _norm(q)
    pool = {"open": opn, "closed": [s for s in every if s["status"] == "closed"],
            "undone": [s for s in every if s["status"] == "undone"],
            "removed": [s for s in every if s["status"] == "void"]}.get(show, opn)
    if qq:
        pool = [s for s in every if qq.replace(" ", "") in _vin(s["stock"]).lower() or qq.replace(" ", "") in s["vin"].lower()
                or qq in _norm(s["ymm"] or "")]
    if show == "closed" and not qq:
        pool = sorted(pool, key=lambda s: s["closed_at"] or datetime.min, reverse=True)[:100]
    else:
        pool = sorted(pool, key=lambda s: (s["sold_date"] or "9999", s["stock"] or ""))
    tabs = (f"<p class=tabs><a href='?show=open'>{'<b>' if show == 'open' else ''}Open ({len(opn)})"
            f"{'</b>' if show == 'open' else ''}</a><a href='?show=closed'>{'<b>' if show == 'closed' else ''}Closed"
            f"{'</b>' if show == 'closed' else ''}</a><a href='?show=undone'>{'<b>' if show == 'undone' else ''}Undone sales"
            f"{'</b>' if show == 'undone' else ''}</a><a href='?show=removed'>{'<b>' if show == 'removed' else ''}Removed"
            f"{'</b>' if show == 'removed' else ''}</a></p><form method=get style='margin:0 0 8px'><input type=hidden "
            f"name=show value='{escape(show)}'><input type=text name=q value='{escape(q)}' placeholder='stock, VIN or car'> "
            "<button>Find</button></form>")
    rows = []
    for s in pool:
        dd = _days(j, s)
        age = f"<br><small class='{'warn' if (dd or 0) > 7 and s['status'] == 'open' else ''}'>{dd} days</small>" \
            if dd is not None and s["status"] == "open" else ""
        state = {"closed": f"Closed {_d(s['closed_at'].date()) if s['closed_at'] else ''}", "undone": "Undone sale",
                 "void": "Removed"}.get(s["status"], "")
        rows.append(
            f"<tr><td>{_carcell(j, snap, s)}</td><td>{_d(s['sold_date'])}{age}</td>"
            f"<td>{escape(s['purchase_type'] or '')}<br><small>{escape(s['source'] or '')}</small></td>"
            f"<td class=num>{_m(s['sold_price'])}<br><small>fees {_m(s['fees'])}</small></td>"
            f"<td class=num>{_m(s['received'])}</td>"
            f"<td class=num><b>{_m(s['owed'])}</b>{'<br><small>' + state + '</small>' if state else ''}</td>"
            f"<td class=num>{_m(s['unapplied_total']) if s['unapplied_total'] else ''}</td>"
            f"<td>{_title(s)}</td>"
            f"<td>{_hint(s, ms, cur, ever)}</td></tr>")
    table = (f"<h2 id=list>Sold cars</h2><div class='card dj'>{tabs}<table><tr><th>Car</th><th>Sold</th><th>Bought</th>"
             "<th class=num>Sold for</th><th class=num>Received</th><th class=num>Owed</th><th class=num>Unapplied"
             f"</th><th>Title</th><th>Manheim / NextGear</th></tr>{''.join(rows) or '<tr><td colspan=9>Nothing here.</td></tr>'}"
             "</table></div>")
    with j.db.engine.begin() as c:
        fs = [_row(r) for r in c.execute(select(dj_files).order_by(dj_files.c.id.desc()).limit(15))]
    files = "".join(
        f"<tr><td>{_d(f['ts'].date())}</td><td>"
        + (f"<a href='/dashboard/dealjacket/file/{f['id']}'>{escape(f['filename'])}</a>" if f["file_key"] else escape(f["filename"]))
        + f"</td><td>{escape(f['source'] or '')}</td><td class=num>{f['lines'] or 0}</td><td class=num>{f['matched'] or 0}</td>"
        f"<td>{escape(f['by'] or '')}</td></tr>" for f in fs)
    sec_f = (f"<h2>Recent uploads</h2><div class='card dj'><table><tr><th>When</th><th>File</th><th>From</th>"
             f"<th class=num>Lines</th><th class=num>Matched</th><th>By</th></tr>{files}</table></div>") if fs else ""
    from . import training
    top = paymatch.tiles(j, "" if day == "none" else day or "all")
    if day:
        table = f"<div class=dj>{paymatch.sale_list(j, snap, '' if day == 'none' else day)}</div>"
    return (f"<style>{CSS}</style>{fl}{training.page_link('dealjacket')}{top}<div class=dj>{'' if day else tiles}</div>"
            f"{'' if day else up}{'' if day else sec_un}{table}{'' if day else paymatch.other_section(j) + sec_f}")


def render_sale(j: "Jimmy", snap: Snapshot, s: dict, flash: str, viewer: Any = None) -> str:
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    from . import salesreport
    ms, cur, ever = _hints(j)
    status = {"open": "<span class=warn>Owed</span>", "closed": "Closed (owed $0)", "undone": "Undone sale",
              "void": "Removed"}[s["status"]]
    head = (f"<div class='card dj'><p style='margin-top:0'>{_carcell(j, snap, s)}</p>"
            f"<p>Sold {_d(s['sold_date'])} for <b>{_m(s['sold_price'])}</b>. Fees {_m(s['fees'])}. "
            f"We should be paid <b>{_m(s['expected'])}</b>. Received <b>{_m(s['received'])}</b>. "
            f"Owed <b>{_m(s['owed'])}</b>. {status}.</p>"
            f"<p>Bought: {escape(s['purchase_type'] or '?')} from {escape(s['source'] or '?')} ({escape(s['buyer'] or '?')}). "
            f"Title turned in: {_d(s['title_in']) or 'not yet'}"
            f"{(', Kintone title status ' + escape(s['title_status'])) if s.get('title_status') else ''}. Unapplied funds at NextGear: {_m(s['unapplied_total']) or '$0.00'}."
            f"</p>{_hint(s, ms, cur, ever)}</div>")
    pays = "".join(
        f"<tr style='{'text-decoration:line-through;color:#999' if p['status'] != 'active' else ''}'>"
        f"<td>{_d(p['paid_date'])}</td><td>{escape(p['kind'])}<br><small>{escape(p['reference'] or '')}</small></td>"
        f"<td class=num>{_m(p['amount'])}</td><td class=num>{_m(p['unapplied']) if p['unapplied'] else ''}</td>"
        f"<td><small>{escape(p['note'] or p['description'] or '')}"
        + (f" · <a href='/dashboard/dealjacket/file/{p['file_id']}'>paper</a>" if p["file_id"] else "")
        + f" · {escape(p['by'] or '')}</small></td><td>"
        + (f"<form method=post action=/dashboard/dealjacket/pay/{p['id']}/void style='margin:0'><button>Void</button>"
           "</form>" if p["status"] == "active" else "")
        + "</td></tr>" for p in s["payments"])
    sec_p = (f"<h2>Payments</h2><div class='card dj'><table><tr><th>Paid</th><th>How</th><th class=num>Amount</th>"
             f"<th class=num>Unapplied</th><th>Note</th><th></th></tr>{pays or '<tr><td colspan=6>None yet.</td></tr>'}"
             "</table></div>")
    opts = "".join(f"<option>{k}</option>" for k in KINDS)
    base = f"/dashboard/dealjacket/{s['id']}"
    forms = (f"<h2>Record a payment</h2><div class='card dj'><form method=post action={base}/pay>"
             f"<p><input type=text name=amount placeholder='amount' size=10> <select name=kind>{opts}</select> "
             f"<input type=date name=paid_date value='{j.today().isoformat()}'> <input type=text name=reference "
             "placeholder='check / ETF #' size=12> <input type=text name=note placeholder='note' size=20> "
             "<button>Save</button></p></form>"
             + (f"<form method=post action={base}/rest><p style='margin:0'><input type=hidden name=kind value=Other>"
                f"<button>Paid in full ({_m(s['owed'])})</button></p></form>" if s["owed"] > 0.004 else "")
             + (f"<form method=post action={base}/unapplied><p style='margin:6px 0 0'><button>Unapplied funds used or "
                f"withdrawn at NextGear ({_m(s['unapplied_total'])})</button></p></form>" if s["unapplied_total"] > 0 else "")
             + f"</div><h2>Change what we expect</h2><div class='card dj'><form method=post action={base}/expected><p>"
             f"<input type=text name=amount value='{'' if s['expected'] is None else f"{s['expected']:.2f}"}' size=10> <input type=text name=why "
             "placeholder='why (price adjustment, fee ...)' size=30> <button>Save</button></p></form></div>"
             f"<h2>Notes</h2><div class='card dj'><p style='white-space:pre-wrap'>{escape(s['notes'] or 'None.')}</p>"
             f"<form method=post action={base}/note><p><input type=text name=note size=50> <button>Add note</button></p>"
             "</form></div>"
             + (f"<h2>Put back on the list</h2><div class='card dj'><form method=post action={base}/putback><p>"
                "<button>Put back</button></p></form></div>" if s["status"] == "void" else
                f"<h2>Remove from the list</h2><div class='card dj'><form method=post action={base}/remove><p class=muted "
                "style='margin-top:0'>For a car that shouldn't be here (wrong car, not ours, settled outside Jimmy). It "
                "stays off even if the Kintone file is uploaded again; Put back undoes it.</p><p><input type=text "
                "name=why placeholder='why' size=40> <button>Remove</button></p></form></div>"))
    back = "<p><a href='/dashboard/dealjacket'>Back to Deal Jacket Closing</a></p>"
    car = next((c for c in snap.cars if s["car_id"] and c.id == s["car_id"]), None)
    report = salesreport.section(j, s["vin"] or (car.vin if car else ""), viewer)  # every sale of this car (Marc, Dec 22)
    return f"<style>{CSS}</style>{fl}{back}{head}{sec_p}{forms}{report}"


def car_section(j: "Jimmy", car: Car, viewer: Any) -> str:
    """Car page: what we're owed for this car's sale. Owners and Billing."""
    if not can_see(j, viewer):
        return ""
    from . import paymatch
    ss = [s for s in sales(j) if s["car_id"] == car.id or (car.vin and s["vin"] == _vin(car.vin))]
    pays = paymatch.car_rows(j, car.vin or "", [s["id"] for s in ss])
    if not ss:
        return f"<h2 id=dealjacket>Auction money</h2><div class='card dj'><style>{CSS}</style>{pays}</div>" if pays else ""
    rows = "".join(
        f"<tr><td><a href='/dashboard/dealjacket/{s['id']}'>{_d(s['sold_date'])}</a></td><td class=num>{_m(s['sold_price'])}</td>"
        f"<td class=num>{_m(s['received'])}</td><td class=num><b>{_m(s['owed'])}</b></td><td>"
        f"{ {'open': 'Owed', 'closed': 'Closed', 'undone': 'Undone sale', 'void': 'Removed'}[s['status']] }</td></tr>"
        for s in sorted(ss, key=lambda x: x["sold_date"] or "", reverse=True))
    return (f"<h2 id=dealjacket>{TITLE}</h2><div class='card dj'><style>{CSS}</style><p class=muted style='margin:0 0 6px'>"
            "Money we're owed for this car's sale. Owners and Billing.</p><table><tr><th>Sold</th><th class=num>Sold for"
            f"</th><th class=num>Received</th><th class=num>Owed</th><th></th></tr>{rows}</table>{pays}</div>")


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Deal Jacket Closing (Owners and Billing)."""
    from fastapi import HTTPException
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt, page

    def who(req: Request) -> tuple[Snapshot, Any]:
        snap, u = need(req)
        if not (u.owner or can_see(j, u.person)):
            raise HTTPException(404)
        return snap, u

    def sub() -> str:
        return "Glenside Auto Sales · money owed on sold cars, until it's $0"

    @app.get("/dashboard/dealjacket", response_class=HTMLResponse)
    def dj_get(req: Request, msg: str = "", show: str = "open", q: str = "", sale: str = "") -> str:
        snap, u = who(req)
        return adapt(j, page(TITLE, sub(), render_body(j, snap, msg, show, q, sale)), u, "/dealjacket")

    @app.post("/dashboard/dealjacket/upload")
    async def dj_upload(req: Request) -> Response:
        snap, u = who(req)
        data = await req.form()
        msgs = []
        for k, v in data.multi_items():
            if k == "file" and hasattr(v, "read"):
                blob = await v.read()
                if blob:
                    msgs.append(await run_in_threadpool(upload, j, snap, u.name, v.filename or "file", blob))
        edited(u, "dealjacket", {"action": "upload", "files": str(len(msgs))}, req)
        return go("/dashboard/dealjacket", " ".join(msgs) or "Pick a file first.")

    @app.post("/dashboard/dealjacket/lines")
    async def dj_lines(req: Request) -> Response:
        """A whole group under Needs a car kept as Not sale money. Each can be put back from that list."""
        snap, u = who(req)
        ids = [int(x) for x in str((await req.form()).get("ids", "")).split(",") if x.strip().isdigit()]
        edited(u, "dealjacket", {"action": "not sale money", "lines": str(len(ids))}, req)
        n = sum(match_line(j, snap, i, u.name, "not sale money").startswith("Kept") for i in ids)
        return go("/dashboard/dealjacket", f"{n} payment{'s' if n != 1 else ''} kept under Not sale money.")

    @app.post("/dashboard/dealjacket/line/{pid}")
    async def dj_line(req: Request, pid: int) -> Response:
        snap, u = who(req)
        f = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "dealjacket", {"action": "match", **f}, req)
        return go("/dashboard/dealjacket", match_line(j, snap, pid, u.name, f.get("which", "")))

    @app.post("/dashboard/dealjacket/pay/{pid}/void")
    def dj_void(req: Request, pid: int) -> Response:
        _snap, u = who(req)
        with j.db.engine.begin() as c:
            p = c.execute(select(dj_payments.c.sale_id).where(dj_payments.c.id == pid)).first()
        edited(u, "dealjacket", {"action": "void", "payment": str(pid)}, req)
        msg = void_payment(j, pid, u.name)
        return go(f"/dashboard/dealjacket/{p.sale_id}" if p and p.sale_id else "/dashboard/dealjacket", msg)

    @app.get("/dashboard/dealjacket/file/{fid}")
    def dj_file(req: Request, fid: int) -> Response:
        who(req)
        with j.db.engine.begin() as c:
            r = c.execute(select(dj_files).where(dj_files.c.id == fid)).first()
        if r is None or not r.file_key:
            raise HTTPException(404)
        safe = re.sub(r"[^A-Za-z0-9._ -]", "", r.filename or "file")
        return Response(j.photo_store.get(r.file_key), media_type=r.ctype,
                        headers={"Content-Disposition": f"inline; filename=\"{safe}\""})

    @app.get("/dashboard/dealjacket/{sid}", response_class=HTMLResponse)
    def dj_sale(req: Request, sid: int, msg: str = "") -> str:
        snap, u = who(req)
        s = sale(j, sid)
        if s is None:
            raise HTTPException(404)
        title = f"{TITLE}: {s['stock'] or s['vin'][-6:]}"
        return adapt(j, page(title, sub(), render_sale(j, snap, s, msg, u.person)), u, "/dealjacket")

    @app.post("/dashboard/dealjacket/{sid}/{what}")
    async def dj_act(req: Request, sid: int, what: str) -> Response:
        _snap, u = who(req)
        f = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "dealjacket", {"action": what, "sale": str(sid), **{k: v for k, v in f.items() if k != "amount"}}, req)
        if what == "pay":
            msg = record_payment(j, sid, u.name, f.get("amount", ""), f.get("kind", ""), f.get("paid_date", ""),
                                 f.get("reference", ""), f.get("note", ""))
        elif what == "rest":
            msg = pay_rest(j, sid, u.name, f.get("kind", "Other"), f.get("paid_date", ""), f.get("reference", ""))
        elif what == "unapplied":
            msg = unapplied_received(j, sid, u.name, f.get("paid_date", ""))
        elif what == "expected":
            msg = set_expected(j, sid, u.name, f.get("amount", ""), f.get("why", ""))
        elif what == "remove":
            msg = remove(j, sid, u.name, f.get("why", ""))
            if msg.endswith("uploaded again."):
                return go("/dashboard/dealjacket", msg)
        elif what == "putback":
            msg = put_back(j, sid, u.name)
        elif what == "note":
            msg = add_note(j, sid, u.name, f.get("note", ""))
        else:
            raise HTTPException(404)
        return go(f"/dashboard/dealjacket/{sid}", msg)
