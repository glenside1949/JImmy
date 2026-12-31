"""Where the money for each sale went (Marc, Dec 22: "here are the two financial reports we can pull from manheim and
Nextgear ... Ideally between these two reports they equal the money due from the sale import. These payments might
also be from previous sales where the title was held up so they should be put on all cars.").

Part of Deal Jacket Closing (dealjacket.py): the same upload box, the same dj_sales / dj_payments tables. A tile per sale
that still has money due sits at the top of that page; pressing one filters the list on the same page to that sale (Marc,
Dec 22: "just add it to the deal jacket closing"): due = paid to us + paid to NextGear + still due.

Manheim "Payment History" (Excel, or CSV from Manheim's nightly email, mhlink.py), one line per payment:
* Credits are money to us. A credit with a VIN goes on that car's sale, whatever the sale date (the invoice date is the
  sale's date, so a car whose title was held up lands on its old sale). Its payment # and invoice # are the same as on
  the "Seller Payment Remittance" report, so uploading both never counts a payment twice.
* A credit that isn't a sale's money (a $200 adjustment on a car we still have) is kept on the car as other money and
  never lowers what a sale owes.
* Charges are money WE paid Manheim: "Check Received" is Manheim receiving our check, "Floor plan" is NextGear paying
  Manheim for a car we BOUGHT. Kept for the record (on the car when there's a VIN), never counted as sale money.

NextGear "Disbursement Detail" (Excel): money NextGear sent out. "[Paid from Unapplied Funds]" is one bank transfer for
many cars, with no VINs, so it can't be split by car; it's kept as a withdrawal. A line with a VIN is a floor plan
advance on that car (a loan, not sale money).

Floored cars: Manheim pays NextGear, not us, and neither report lists those cars. Jimmy knows them from the files
already uploaded: on the Manheim Sales export a floored car has no Sell fee (checked against Kintone's purchase type on
the December files: every floored car, no cash car), and it leaves the NextGear inventory once it's paid off. So a car
added from the Sales export is settled as "paid to NextGear" when Manheim shows the sale PAID with no sell fee and a
NextGear report run after the sale day no longer has it. A car that came from Kintone's Owed list needs a NextGear report run
after that list came in too: Kintone still said owed that day (Marc, Dec 30: five of these showed as due for good). Those cars
also close when Kintone itself says $0 (paid_in_kintone).
"""
from __future__ import annotations

import io
import re
import threading
from datetime import datetime, timedelta
from html import escape
from itertools import combinations
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update

from .db import _row
from .models import SOLD, Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SETTLED = "Manheim paid the floor plan"  # reference of the payment Jimmy works out for a floored car
KPAID = "Kintone owes $0"  # reference of the payment that stands for Kintone's own numbers; a real one replaces it too
SMALL = 100.0  # an auction charge (inspection $50 ...) the Sales export doesn't show separately
# dj_payments.status for money that isn't a sale's: arb = other money to us, out = we paid Manheim,
# advance = NextGear loan on a car, withdrawal = unapplied funds sent to our bank
OTHER = {"arb": "Other money from Manheim", "out": "Paid to Manheim", "advance": "NextGear floor plan advance",
         "withdrawal": "NextGear unapplied funds to our bank"}


# ---- reading the two reports ----------------------------------------------------------------------
def _sheet(blob: bytes) -> list[list]:
    if blob[:2] != b"PK":
        return _csv(blob)
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(blob), read_only=True, data_only=True).worksheets[0]
    ws.reset_dimensions()  # Manheim's file says it is one cell big; read what's there
    return [["" if v is None else v for v in r] for r in ws.iter_rows(values_only=True)]


def _csv(blob: bytes) -> list[list]:
    if b"\0" in blob[:4000]:  # a photo or a PDF
        return []
    import csv

    from .dealjacket import _text
    return [list(r) for r in csv.reader(io.StringIO(_text(blob)))]


# Manheim's new Payment History names -> the ones it has had (its Payment_History_ColumnMap.pdf, Sept 2026), after _norm
RENAMED = {"date paid": "payment date", "payment type": "type of payment", "date invoiced": "invoice date",
           "account payer": "account", "account name payer": "account name"}


def _head(rows: list[list], *need: str) -> tuple[int, list[str]] | None:
    from .dealjacket import _norm
    for i, r in enumerate(rows[:30]):
        names = [RENAMED.get(n, n) for n in (_norm(str(x)) for x in r)]
        if all(n in names for n in need):
            return i, names
    return None


def kind_of(blob: bytes) -> str:
    """'history' (Manheim Payment History), 'disbursement' (NextGear Disbursement Detail) or ''."""
    try:
        rows = _sheet(blob)
    except Exception:  # noqa: BLE001
        return ""
    if _head(rows, "payment date", "type of payment", "vin", "charges", "credits"):
        return "history"
    if blob[:2] == b"PK" and _head(rows, "vin", "pd date", "voided") and any("disbursement detail" in str(r[0]).lower() for r in rows[:5] if r):
        return "disbursement"
    return ""


def _money(v: Any) -> float:
    from .dealjacket import _num
    s = str(v).strip()
    n = _num(s.strip("()"))
    return 0.0 if n is None else (-n if s.startswith("(") else n)


def parse_history(blob: bytes) -> list[dict]:
    from .dealjacket import _iso, _vin
    rows = _sheet(blob)
    hit = _head(rows, "payment date", "type of payment", "vin", "charges", "credits")
    if hit is None:
        return []
    at, names = hit
    out = []
    for r in rows[at + 1:]:
        g = {n: r[i] for i, n in enumerate(names) if n and i < len(r)}
        charge, credit = _money(g.get("charges", "")), _money(g.get("credits", ""))
        if not _iso(g.get("payment date")) or not (charge or credit):
            continue
        out.append({
            "paid_date": _iso(g["payment date"]), "number": str(g.get("payment", "")).strip(),
            "type": str(g.get("type of payment", "")).strip(), "invoice": str(g.get("invoice", "")).strip(),
            "invoice_date": _iso(g.get("invoice date")), "location": str(g.get("location", "")).strip().title(),
            "vin": _vin(g.get("vin")),
            "ymm": " ".join(str(g[k]) for k in ("year", "make", "model", "trim") if g.get(k) not in ("", None)),
            "title_status": str(g.get("title status", "")).strip(), "charge": charge, "credit": credit})
    return out


def looks_like_history(blob: bytes) -> bool:
    """Titled Payment History, whatever its columns."""
    try:
        return any(str(x).strip().lower() == "payment history" for r in _sheet(blob)[:5] for x in r)
    except Exception:  # noqa: BLE001
        return False


def first_row(blob: bytes) -> str:
    """A file's column names, to say what came when the layout isn't one Jimmy knows."""
    try:
        rows = _sheet(blob)[:30]
    except Exception:  # noqa: BLE001
        return ""
    top = max(rows, key=lambda r: sum(1 for x in r if str(x).strip()), default=[])
    return ", ".join(str(x).strip() for x in top if str(x).strip())[:300]


def unsure(blob: bytes, account: str) -> str:
    """Why a Payment History that came by itself can't be filed with nobody looking, or ''. Manheim is changing this report's
    layout: a line that quietly reads wrong would put money on the wrong car, or drop it."""
    from .dealjacket import _iso, _vin
    rows = _sheet(blob)
    hit = _head(rows, "payment date", "type of payment", "vin", "charges", "credits")
    if hit is None:
        return "it isn't a Payment History Jimmy can read"
    at, names = hit
    gone = [w for n, w in (("payment", "Payment #"), ("invoice", "Invoice #"), ("invoice date", "Invoice Date"), ("account", "Account #"))
            if n not in names]
    if gone:
        return f"the report no longer has {' or '.join(gone)}, so Manheim may have changed its layout"
    deposits = []
    for r in rows[at + 1:]:
        g = {n: r[i] for i, n in enumerate(names) if n and i < len(r)}
        charge, credit = _money(g.get("charges", "")), _money(g.get("credits", ""))
        number, vin = str(g.get("payment", "")).strip(), _vin(g.get("vin"))
        for col in ("charges", "credits"):
            if str(g.get(col, "")).strip(" $-") and not re.search(r"\d", str(g[col])) or (
                    re.search(r"[1-9]", str(g.get(col, ""))) and not _money(g[col])):
                return "an amount Jimmy couldn't read"
        total = any(re.match(r"\s*(sub|grand)?[ -]*total", str(x), re.I) for x in r)
        if total or not (charge or credit) or not (number or vin or _iso(g.get("payment date"))):
            continue
        if not _iso(g.get("payment date")) or not number:
            return "a payment line has no date or payment number Jimmy could read"
        if str(g.get("account", "")).strip().removesuffix(".0") != account:
            return f"it isn't only for our Manheim account {account}"
        if credit and re.match(r"deposit", str(g.get("type of payment", "")).strip(), re.I):
            deposits.append(credit)
    if deposits and min(deposits) > 0:
        return "deposits to us no longer show as minus amounts, so Manheim may have changed its layout"
    return ""


def parse_disbursement(blob: bytes) -> list[dict]:
    """One dict per line NextGear sent, voided lines and the Grand Totals left out."""
    from .dealjacket import _vin
    rows = _sheet(blob)
    hit = _head(rows, "vin", "pd date", "voided")
    if hit is None:
        return []
    at, names = hit
    disb = [i for i, n in enumerate(names) if "disb" in n]
    out = []
    for r in rows[at + 1:]:
        g = {n: r[i] for i, n in enumerate(names) if n and i < len(r)}
        when = g.get("pd date")
        amt = round(sum(_money(r[i]) for i in disb if i < len(r)), 2)
        if not isinstance(when, (datetime, str)) or not when or not amt or str(g.get("voided", "")).strip():
            continue
        out.append({"when": when if isinstance(when, str) else f"{when:%Y-%m-%d %H:%M}", "amount": amt,
                    "vin": _vin(g.get("vin")), "stock": str(g.get("stock", "")).strip(),
                    "name": str(g.get("dealer name", "")).strip(" []"), "ymm": str(g.get("vehicle description", "")).strip(),
                    "bank": str(g.get("profile", "")).strip().title(), "check": str(g.get("check", "")).strip()})
    return out


# ---- filing them ----------------------------------------------------------------------------------
def _in_already(j: "Jimmy", ref: str, vin: str, fid: int) -> bool:
    """That payment # + invoice # for that car came in on another file (the remittance report shows the amount before
    Manheim's deductions, so the amounts may differ)."""
    from .dealjacket import dj_payments as t
    with j.db.engine.begin() as c:
        return c.execute(select(t.c.id).where(t.c.reference == ref[:120], t.c.vin == vin[:32], t.c.status != "void",
                                              t.c.file_id != fid)).first() is not None


def _sale_for(j: "Jimmy", ln: dict) -> tuple[dict | None, bool]:
    """(the sale this credit pays, is the car on our sold list at all)."""
    from . import dealjacket as D
    mine = [s for s in D.sales(j) if s["vin"] == ln["vin"] and s["status"] != "void"]
    if not mine:
        return None, False
    amt, inv = ln["credit_amount"], D._date(ln["invoice_date"])
    near = [s for s in mine if inv and D._date(s["sold_date"] or "") and abs((D._date(s["sold_date"]) - inv).days) <= 3]
    if near:
        s = min(near, key=lambda s: abs((D._date(s["sold_date"]) - inv).days))
        return (s, True) if amt >= (s["expected"] or 0) / 2 else (None, True)
    # the invoice date isn't a sale's date: only a payment for just about what a sale still owes is that sale's money
    owing = [s for s in mine if s["status"] == "open" and abs(s["owed"] - amt) <= SMALL]
    return (owing[0] if len(owing) == 1 else None), True


_RETRY = threading.Lock()
NOT_A_PRICE = 1000.0  # we never sell a car for this little: a credit this small is an adjustment
NOT_SALE = "Not a sale payment (adjustment or arbitration)"
UNDONE_SALE = "The sale was undone: not sale money, Manheim takes it back"
NO_CAR = "A refund or correction on an old invoice, no car on it"


def _fit(ps: list[dict], due: float) -> list[dict]:
    """The lines that add up to what a sale was due, within SMALL: Manheim can pay one car in several lines (part of it
    "Debit Applied" to something else), and can also show a line there that has nothing to do with the price. [] if none."""
    best: tuple[float, int, list[dict]] | None = None
    ps = sorted(ps, key=lambda p: -p["amount"])[:12]
    for n in range(1, len(ps) + 1):
        for some in combinations(ps, n):
            off = round(abs(due - sum(p["amount"] for p in some)), 2)
            if off <= SMALL and (best is None or (off, n) < best[:2]):
                best = (off, n, list(some))
    return best[2] if best else []


def _came_back(j: "Jimmy", vin: str, sold: str) -> bool:
    """Sales ARB says the buyer gave this car back after that sale."""
    from . import dealjacket as D
    from . import salearb
    day = D._date(sold)
    return any(r["outcome"] == salearb.WITHDREW and (d := D._date(r["sale_on"] or r["arb_on"] or r["returned_on"] or ""))
               and day and -3 <= (d - day).days <= 45 for r in salearb.rows(j, vin))


def kintone_sold(j: "Jimmy", days: list[str]) -> tuple[dict[str, list[dict]], str]:
    """(VIN -> its sales in Kintone since the earliest of these days, why Kintone couldn't be read). Manheim's Sales export only
    goes back about a month (Marc, Dec 30: "Ok only goes back to 12/1 in the Manheim portal"), and Kintone has every sale typed in:
    Net Sold For is the price less the auction's fees, what Manheim pays. Read only. A car that came back in stock isn't here,
    and one sold twice has only its newest sale."""
    from . import dealjacket as D
    from .titles import SOLD_DAYS
    raw = getattr(j, "kintone_raw", None)
    if raw is None or not hasattr(raw, "sold_records"):
        return {}, ""
    first = min((d for x in days if (d := D._date(x))), default=j.today())
    since = min(j.today() - timedelta(days=SOLD_DAYS), first - timedelta(days=7))  # mostly the Titles page's own read, kept for minutes
    try:
        recs = raw.sold_records(since)
    except Exception as e:  # noqa: BLE001  (Kintone down: the payments wait, the page still works)
        return {}, f"{e.__class__.__name__}: {e}"[:300]
    out: dict[str, list[dict]] = {}
    for r in recs:
        vin, p = D._vin(r["vin"]), r["purchase"]
        if len(vin) < 11 or not D._date(r["sold_date"] or ""):
            continue
        out.setdefault(vin, []).append({
            "vin": vin, "car_id": r["car_id"], "stock": r["stock"], "sold_date": r["sold_date"],
            "ymm": " ".join(x for x in (r["year"], r["make"], r["model"]) if x), "source": r.get("source") or "",
            "buyer": r.get("buyer") or "", "purchase_type": str(p.get("purchase_kind") or ""),
            "price": D._num(p.get("sold_price")), "due": D._num(p.get("net_sold")),
            "paid": round(sum(D._num(p.get(x)) or 0 for x in ("etf_check", "floor_payoff", "unapplied")), 2)})
    return out, ""


def _day_of(p: dict) -> str:
    return p.get("invoice_date") or p["paid_date"] or ""


def _near(a: str | None, b: str | None, days: int = 6) -> bool:
    from .dealjacket import _date
    x, y = _date(a or ""), _date(b or "")
    return bool(x and y) and abs((x - y).days) <= days


def retry(j: "Jimmy", snap: Snapshot, by: str = "Jimmy", filed: set[str] | None = None) -> list[dict]:
    """Payments still waiting for a car, tried again now that more sales may be in (Marc, Dec 29: "We have 45 payments
    from Manheim not matched to a car. How can we clear them?"). Runs whenever sales are synced.
    * An older sale Manheim had already paid (dealjacket.paid_before) goes on the list only when the waiting money pays
      it in full, so it comes in closed, never as money due.
    * A sale on no Manheim file is looked up in Kintone's sold cars: same VIN, invoiced around the day it sold, and the money
      is its Net Sold For.
    * A sale the buyer undid is never made to look sold and paid: its payment is kept as other money. While its
      arbitration is open, or Kintone has the car in stock, the payment waits for a person.
    * A credit too small to be a car's price, and a refund that names an old invoice and no car, are other money.
    * Manheim can pay one invoice in parts, days apart. A part kept as other money is taken back when it completes a sale;
      filed = the VINs on a report that just came in, to look for those parts too.
    Anything else keeps waiting. Returns the payments that were sorted."""
    from . import dealjacket as D
    from . import statements
    t = D.dj_payments

    def waiting() -> list[dict]:
        return [p for p in D.unmatched(j) if (p["amount"] or 0) > 0
                and (p["reference"] or "").startswith("Manheim payment ")]
    if not waiting() and not filed:
        return []
    done: list[dict] = []
    first = waiting()
    dates(j, first)
    kin = kintone_sold(j, [_day_of(p) for p in first])[0] if first else {}  # read before the lock: it can take seconds
    with _RETRY:  # two pages opened at once must not both add the same sale
        wait = waiting()
        vins = ({p["vin"] for p in wait} | (filed or set())) - {""}
        with j.db.engine.begin() as c:
            # kept as other money by Jimmy, not by a person
            wait += [{**_row(r), "kept": True} for r in c.execute(select(t).where(
                t.c.vin.in_(vins), t.c.status == "arb", t.c.sale_id.is_(None), t.c.voided_by.is_(None), t.c.note == NOT_SALE))]

        dates(j, wait)

        def put(p: dict, s: dict) -> None:
            drop_worked_out(j, s["id"])
            with j.db.engine.begin() as c:
                c.execute(update(t).where(t.c.id == p["id"], t.c.sale_id.is_(None)).values(
                    sale_id=s["id"], status="active", **({"note": ""} if p.get("kept") else {})))
            j.db.log("deal_jacket_matched", actor=by, person=by, payment=p["id"], sale=s["id"], car_id=s["car_id"] or None)
            p["sorted"] = True
            done.append(p)

        def finish(ps: list[dict], sid: int) -> None:
            small_charge(j, sid)
            if D._refresh(j, sid, by) == "closed":
                ps[-1]["closed"] = True

        def other(p: dict, note: str) -> None:
            with j.db.engine.begin() as c:
                c.execute(update(t).where(t.c.id == p["id"], t.c.sale_id.is_(None)).values(status="arb", note=note))
            j.db.log("deal_jacket_other_money", actor=by, person=by, payment=p["id"], vin=p["vin"], why=note)
            p["sorted"] = p["other"] = True
            done.append(p)

        cars: dict[str, list[dict]] = {}
        for p in wait:
            if re.match(r"INV\d+REFNO", p["vin"] or "") or (not p["vin"] and p["amount"] <= NOT_A_PRICE):
                other(p, NO_CAR)
            elif len(p["vin"] or "") >= 11:
                cars.setdefault(p["vin"], []).append(p)
        if not cars:
            return done
        listed: dict[str, list[dict]] = {}
        for s in D.sales(j):
            if s["vin"] in cars and s["status"] != "void":
                listed.setdefault(s["vin"], []).append(s)
        off: dict[str, list[dict]] = {}
        with j.db.engine.begin() as c:
            have = {(r.vin, r.manheim_ts) for r in c.execute(select(D.dj_sales.c.vin, D.dj_sales.c.manheim_ts)
                                                             .where(D.dj_sales.c.vin.in_(set(cars))))}
        for m in statements.sales(j):
            if m["vin"] in cars and (m["vin"], m["sale_ts"]) not in have:
                off.setdefault(m["vin"], []).append(m)

        for vin, ps in cars.items():
            def usable(p: dict, sold: str | None, paid: set[str]) -> bool:  # kept money only with the rest of its invoice
                return not p.get("sorted") and _after(p, sold) and (not p.get("kept") or bool(p["invoice"]) and (
                    p["invoice"] in paid or any(not x.get("kept") and x["invoice"] == p["invoice"] for x in ps)))

            for s in listed.get(vin, []):
                # one that's already paid (Kintone's "paid before Jimmy", say) would count the same money twice
                worked_out = any(x["reference"] in (SETTLED, KPAID) and x["status"] == "active" for x in s["payments"])
                if s["status"] == "open" or worked_out:
                    paid = {x["reference"].rpartition(" / invoice ")[2] for x in s["payments"] if x["status"] == "active" and x["reference"]}
                    got = _fit([p for p in ps if usable(p, s["sold_date"], paid)], s["expected"] or 0 if worked_out else s["owed"])
                    for p in got:
                        put(p, s)
                    if got:
                        finish(got, s["id"])
                elif s["status"] == "undone":
                    for p in _fit([p for p in ps if usable(p, s["sold_date"], set())], s["expected"] or 0):
                        other(p, UNDONE_SALE)
            car = next((c for c in snap.cars if D._vin(c.vin) == vin), None)
            for m in off.get(vin, []):
                got = _fit([p for p in ps if usable(p, m["sale_date"], set())], _price_due(m))
                if not got:
                    continue
                if m["arb_status"] == statements.UNDONE or _came_back(j, vin, m["sale_date"]):
                    for p in got:
                        other(p, UNDONE_SALE)
                elif "progress" not in (m["arb_status"] or "").lower() and (car is None or car.status == SOLD):
                    s = D.sale(j, D.add_manheim(j, car, m))
                    for p in got:
                        put(p, s)
                    finish(got, s["id"])
            on_file = [m["sale_date"] for m in off.get(vin, [])] + [s["sold_date"] for s in listed.get(vin, [])]
            typed = [k for k in kin.get(vin, []) if k["due"] and not any(_near(k["sold_date"], d) for d in on_file)]
            for k in typed:
                got = _fit([p for p in ps if usable(p, k["sold_date"], set())], k["due"])
                if not got:
                    continue
                if _came_back(j, vin, k["sold_date"]):
                    for p in got:
                        other(p, UNDONE_SALE)
                elif car is None or car.status == SOLD:
                    s = D.sale(j, D.add_sold(j, car, k))
                    for p in got:
                        put(p, s)
                    finish(got, s["id"])
            prices = [_price_due(m) for m in off.get(vin, [])] + [s["expected"] or 0 for s in listed.get(vin, [])] + [k["due"] for k in typed]
            rest = [p for p in ps if not p.get("sorted")]
            for p in rest:
                if not prices and p["invoice"] and sum(x["amount"] for x in rest if x["invoice"] == p["invoice"]) > NOT_A_PRICE:
                    continue  # a small part of one bigger payment: it waits with the rest
                if not p.get("kept") and (p["amount"] <= NOT_A_PRICE or (prices and p["amount"] < min(prices) / 2)):
                    other(p, NOT_SALE)
    return done


def dates(j: "Jimmy", ps: list[dict]) -> None:
    """Puts invoice and invoice_date (from the Payment History lines, "" if not there) on each payment."""
    from .mhsheet import mh_lines as t
    vins = {p["vin"] for p in ps if p["vin"]}
    with j.db.engine.begin() as c:
        inv = {(r.number, r.invoice, r.vin): r.invoice_date for r in c.execute(select(
            t.c.number, t.c.invoice, t.c.vin, t.c.invoice_date).where(t.c.vin.in_(vins)))} if vins else {}
    for p in ps:
        m = re.match(r"Manheim payment (.*?) / invoice (.*)$", p["reference"] or "")
        key = tuple(x.strip().removesuffix(".0") for x in m.groups()) if m else ("", "")
        p["invoice"], p["invoice_date"] = key[1], inv.get((*key, p["vin"])) or ""


PORTAL_DAYS = 28  # how far back Manheim's Sales export goes (on Dec 30 it started at Dec 1)
OUR_SALES = "Manheim Pennsylvania"  # where all our cars are sold (every sale on the December files)


def groups(j: "Jimmy", un: list[dict]) -> list[dict]:
    """The payments still under "Needs a car", by why they wait and what clears them: key, title, help, lines, bulk (a
    whole group can be kept as Not sale money with one button)."""
    from . import dealjacket as D
    from . import statements
    dates(j, un)
    sold: dict[str, list[dict]] = {}
    days: set = set()
    if un:
        for m in statements.sales(j):
            sold.setdefault(m["vin"], []).append(m)
            days.add(D._date(m["sale_date"]))
    look = [p for p in un if (p["reference"] or "").startswith("Manheim payment ") and p["vin"]]
    kin, down = kintone_sold(j, [_day_of(p) for p in look]) if look else ({}, "")
    out: dict[str, list[dict]] = {k: [] for k in ("away", "undone", "none", "back", "price", "other", "load", "old")}  # the long one last
    for p in un:
        inv = D._date(p["invoice_date"])
        mine = [m for m in sold.get(p["vin"] or "-", []) if not p["paid_date"] or m["sale_date"] <= p["paid_date"]]
        typed = sorted(kin.get(p["vin"] or "-", []), key=lambda k: k["sold_date"], reverse=True)
        there = next((k for k in typed if _near(k["sold_date"], _day_of(p) if inv else "")), None)
        shown = there or next(iter(typed), None)
        if shown and not mine:
            amt = f"{D._m(shown['due'])} after fees" if shown["due"] else D._m(shown["price"]) if shown["price"] else "no price"
            p["kintone"] = f"Kintone: {shown['stock']} sold {D._d(D._date(shown['sold_date']))}, {amt}"
        place = re.search(r"Manheim [A-Z][\w ]+$", p["description"] or "")
        if not (p["reference"] or "").startswith("Manheim payment ") or not p["vin"]:
            k = "other"
        elif mine:
            m = mine[0]  # newest first
            k = "back" if "progress" in (m["arb_status"] or "").lower() or _fit([p], _price_due(m)) else "price"
        elif place and place.group() != OUR_SALES:
            k = "away"
        elif there:
            k = "back" if there["due"] and _fit([p], there["due"]) else "price"
        elif inv and _came_back(j, p["vin"], p["invoice_date"]):
            k = "undone"
        elif inv and any(abs((d - inv).days) <= 3 for d in days if d):
            k = "none"
        elif (D._date(_day_of(p)) or j.today()) >= j.today() - timedelta(days=PORTAL_DAYS):
            k = "load"
        else:
            k = "old"
        out[k].append(p)
    inv = min((p["invoice_date"] for p in out["load"] if p["invoice_date"]), default="")
    start = f" from {D._d(D._date(inv) - timedelta(days=7))} to today" if inv else ""
    text = {
        "load": ("Sale not in Jimmy yet", f"Upload the Manheim Sales export{start} and Jimmy matches these. Old sales Manheim "
                 "already paid don't come in as money due."),
        "back": ("Car came back, or its arbitration is open", "These wait so the car doesn't look sold and paid. Upload a new "
                 "Sales export once the arbitration is decided."),
        "price": ("The car's sale is in Jimmy or Kintone, but the amount is different", "Look at each one: type its stock number and "
                  "press Match if it's for that sale."),
        "undone": ("The car came back after that sale", "Sales ARB says the buyer gave it back, so this isn't money for a sale that stands."),
        "old": ("Older sale Jimmy can't find", "Manheim's Sales export only goes back about a month, so Jimmy looks for these in "
                + ("Kintone. Kintone couldn't be read just now: open this page again later." if down else
                   "Kintone's sold cars. None was sold around the day on Manheim's invoice. Check the car's Sold Date in Kintone, "
                   "or type its stock number and press Match.")),
        "away": ("Probably refunds on cars we bought", f"Paid through another Manheim location. Our cars are sold at {OUR_SALES}."),
        "none": ("No sale of this car on the Sales files", "The files cover those days and the car isn't on them, so this is "
                 "probably not sale money."),
        "other": ("Other papers", "Type the stock number or VIN."),
    }
    return [{"key": k, "title": text[k][0], "help": text[k][1], "lines": ps, "bulk": k in ("away", "none", "undone")} for k, ps in out.items() if ps]


def _price_due(m: dict) -> float:
    from .dealjacket import _due
    return _due(m) or round(m["sale_price"] or 0, 2)


def _after(p: dict, sold: str | None) -> bool:
    """Paid for a sale of that day: not paid before it, and the invoice (when we know its date) isn't another sale's."""
    from .dealjacket import _date
    day, inv = _date(sold or ""), _date(p["invoice_date"])
    if day is None:
        return True
    paid = _date(p["paid_date"] or "")
    return not (paid and paid < day) and not (inv and abs((inv - day).days) > 6)


def drop_worked_out(j: "Jimmy", sale_id: int) -> None:
    """A real payment line for the car came in: it replaces the one Jimmy worked out."""
    from .dealjacket import dj_payments as t
    with j.db.engine.begin() as c:
        c.execute(update(t).where(t.c.sale_id == sale_id, t.c.reference.in_((SETTLED, KPAID)), t.c.status == "active").values(
            status="void", voided_by="Jimmy", voided_at=j.now(), note="Replaced by the payment on Manheim's report"))


def small_charge(j: "Jimmy", sale_id: int) -> None:
    """Manheim paid the sale less a small charge its Sales export doesn't list: what it paid is what was due."""
    from . import dealjacket as D
    s = D.sale(j, sale_id)
    if s is None or s["origin"] not in ("manheim", "sold") or not 0.004 < s["owed"] <= SMALL or s["received"] < 0.9 * (s["expected"] or 0):
        return
    note = f"Manheim kept {D._m(s['owed'])} more in charges; expected {D._m(s['expected'])} -> {D._m(s['received'])}"
    with j.db.engine.begin() as c:
        c.execute(update(D.dj_sales).where(D.dj_sales.c.id == sale_id).values(
            expected=s["received"], updated=j.now(), notes=((s["notes"] or "") + "\n" + note).strip()[:4000]))
    j.db.log("deal_jacket_expected", car_id=s["car_id"] or None, person="Jimmy", sale=sale_id, stock=s["stock"], why=note)


def upload(j: "Jimmy", snap: Snapshot, by: str, filename: str, blob: bytes, kind: str) -> str:
    import hashlib

    from sqlalchemy import insert

    from . import dealjacket as D
    if kind == "history" and blob[:2] != b"PK":
        why = unsure(blob, j.cfg.manheim_account)
        if why:
            return f"{filename}: {why}. Nothing changed."
    lines = parse_history(blob) if kind == "history" else parse_disbursement(blob)
    what = "Manheim payment history" if kind == "history" else "NextGear disbursements"
    if not lines:  # an empty report is still today's report: nothing was paid
        j.db.put(KEY_IN + f"{kind}:{j.today().isoformat()}", by)
        return f"{what} {filename}: no payments in it. Nothing changed; it counts as today's file."
    sha = hashlib.sha256(blob).hexdigest()
    with j.db.engine.begin() as c:
        old = c.execute(select(D.dj_files).where(D.dj_files.c.sha == sha)).first()
    if old:
        if kind == "history":  # the same report again (no payments since) is still today's report
            j.db.put(KEY_IN + f"{kind}:{j.today().isoformat()}", by)
        return f"{filename}: already uploaded {D._d(old.ts.date())} by {old.by}. Nothing changed."
    D.sync_manheim(j, snap)  # sales uploaded on the other page are on the list before their payments look for them
    ctype, ext = (XLSX, "xlsx") if blob[:2] == b"PK" else (D.HISTORY_CSV, "csv")
    key = f"dealjacket/{j.now():%Y-%m}/{sha[:24]}.{ext}"
    j.photo_store.put(key, blob, ctype)
    with j.db.engine.begin() as c:
        fid = c.execute(insert(D.dj_files).values(
            ts=j.now(), filename=filename[:300], sha=sha, file_key=key, ctype=ctype, reference="",
            source="manheim" if kind == "history" else "nextgear", lines=len(lines), by=by)).inserted_primary_key[0]
    if kind == "history":
        from . import mhsheet  # every line, with or without a car: Office > Manheim payments (Marc, Dec 26)
        mhsheet.load(j, fid, lines)
    from . import mhmail  # what Manheim's daily email put on a car by amount gives way to the report
    numbers = {ln["number"] for ln in lines} if kind == "history" else set()
    mhmail.replace(j, numbers, by)
    n = (_file_history if kind == "history" else _file_disbursement)(j, snap, by, fid, lines)
    mhmail.after_report(j, numbers)
    j.db.put(KEY_IN + f"{kind}:{j.today().isoformat()}", by)
    with j.db.engine.begin() as c:
        c.execute(update(D.dj_files).where(D.dj_files.c.id == fid).values(matched=n["matched"]))
    j.db.log("deal_jacket_receipt", person=by, actor=by, file_id=fid, filename=filename, source=kind, lines=len(lines),
             **{k: v for k, v in n.items() if k != "say"})
    return f"{what} {filename}: {n['say']}"


def _file_history(j: "Jimmy", snap: Snapshot, by: str, fid: int, lines: list[dict]) -> dict:
    from . import dealjacket as D
    n = {"matched": 0, "closed": 0, "other": 0, "waiting": 0, "out": 0, "duplicates": 0}
    for ln in lines:
        ref = f"Manheim payment {ln['number']} / invoice {ln['invoice']}".strip()
        floor = bool(re.search(r"floor|nextgear", ln["type"], re.I))
        base = {"by": by, "paid_date": ln["paid_date"], "reference": ref, "vin": ln["vin"], "file_id": fid,
                "kind": "NextGear" if floor else "Manheim",
                "description": " · ".join(x for x in (ln["ymm"], ln["type"], ln["location"]) if x)}
        if D._same_ref(j, ref, ln["vin"], abs(ln["charge"] or ln["credit"])) or (
                ln["vin"] and ln["invoice"] and _in_already(j, ref, ln["vin"], fid)):
            n["duplicates"] += 1
            continue
        if ln["credit"] >= 0:  # a charge, or a credit Manheim took back
            note = "Manheim took back a credit" if ln["credit"] > 0 else (
                "NextGear paid Manheim for this car when we bought it" if floor and ln["vin"] else "We paid Manheim")
            D._add_payment(j, None, amount=abs(ln["charge"] or ln["credit"]), status="out", note=note, **base)
            n["out"] += 1
            continue
        amt = ln["credit_amount"] = -ln["credit"]
        s, sold = _sale_for(j, ln)
        if s is None:
            stocked = any(D._vin(c.vin) == ln["vin"] and c.status != SOLD for c in snap.cars)
            other = bool(ln["vin"]) and (sold or stocked)
            D._add_payment(j, None, amount=amt, status="arb" if other else "active",
                           note="Not a sale payment (adjustment or arbitration)" if other else "", **base)
            n["other" if other else "waiting"] += 1
            continue
        drop_worked_out(j, s["id"])
        D._add_payment(j, s["id"], amount=amt, **base)
        small_charge(j, s["id"])
        n["matched"] += 1
        n["closed"] += D._refresh(j, s["id"], by) == "closed"
    for p in retry(j, snap, by, {ln["vin"] for ln in lines if ln["vin"]}):  # older sales come on the list only when their money does
        if p["file_id"] == fid:
            n["other" if p.get("kept") else "waiting"] -= 1
            n["other" if p.get("other") else "matched"] += 1
            n["closed"] += bool(p.get("closed"))
    n["say"] = f"{len(lines)} lines. {n['matched']} matched to a sale" + "".join(
        f", {n[k]} {t}" for k, t in (("closed", "deal jackets now at $0"), ("other", "other credits kept on the car"),
                                     ("out", "we paid Manheim (not sale money)"), ("duplicates", "already counted"),
                                     ("waiting", "need a car (below)")) if n[k]) + "."
    return n


def _file_disbursement(j: "Jimmy", snap: Snapshot, by: str, fid: int, lines: list[dict]) -> dict:
    from . import dealjacket as D
    n = {"matched": 0, "duplicates": 0}
    bank = 0.0
    for ln in lines:
        ref = " ".join(x for x in ("NextGear disbursement", ln["when"], ln["check"]) if x)
        if D._same_ref(j, ref, ln["vin"], ln["amount"]):
            n["duplicates"] += 1
            continue
        note = "Loan on the car, not sale money" if ln["vin"] else f"{ln['name']}, to {ln['bank'] or 'our bank'}"
        D._add_payment(j, None, amount=ln["amount"], kind="NextGear", by=by, paid_date=D._iso(ln["when"]), reference=ref,
                       vin=ln["vin"], stock=ln["stock"], description=ln["ymm"] or ln["name"], file_id=fid, note=note,
                       status="advance" if ln["vin"] else "withdrawal")
        n["matched"] += bool(ln["vin"])
        bank += 0 if ln["vin"] else ln["amount"]
    n["say"] = "; ".join(x for x in (
        f"{D._m(bank)} of unapplied funds sent to our bank (NextGear doesn't say for which cars)" if bank else "",
        f"{n['matched']} floor plan advances kept on their cars" if n["matched"] else "",
        f"{n['duplicates']} already in" if n["duplicates"] else "") if x) + "."
    return n


KEY_IN = "paymatch:in:"  # + kind:YYYY-MM-DD: that report came in that day, even with nothing (new) in it


def in_today(j: "Jimmy", kind: str) -> bool:
    return bool(j.db.get(KEY_IN + f"{kind}:{j.today().isoformat()}"))


def last_disbursement(j: "Jimmy") -> str:
    """Newest day NextGear sent money, from its Disbursement Detail."""
    from .dealjacket import dj_payments as t
    with j.db.engine.begin() as c:
        r = c.execute(select(t.c.paid_date).where(t.c.reference.like("NextGear disbursement %"), t.c.paid_date != "")
                      .order_by(t.c.paid_date.desc()).limit(1)).first()
    return r[0] if r else ""


def paid_file_days(j: "Jimmy") -> set:
    """Days (local) a Manheim payment report came in, for the daily upload to-do."""
    from .dealjacket import dj_files as f
    from .util import local
    with j.db.engine.begin() as c:
        rows = c.execute(select(f.c.ts).where(f.c.source == "manheim").order_by(f.c.id.desc()).limit(20)).all()
    return {local(j.cfg, r.ts).date() for r in rows}


def last_payment(j: "Jimmy") -> str:
    """Newest payment date from a Manheim report: the next export starts there (overlap is harmless)."""
    from .dealjacket import dj_payments as t
    with j.db.engine.begin() as c:
        r = c.execute(select(t.c.paid_date).where(t.c.reference.like("Manheim payment %"), t.c.paid_date != "")
                      .order_by(t.c.paid_date.desc()).limit(1)).first()
    return r[0] if r else ""


# ---- floored cars: Manheim pays NextGear -------------------------------------------------------------
def through_floor_plan(m: dict) -> bool:
    """Manheim's Sales export: settled, and no Sell fee on the line = the money went to the floor plan."""
    return m["invoice_status"] == "PAID" and m["sell_fee"] is None and abs(m["sale_invoice_balance"] or 0) < 0.005


def paid_in_kintone(j: "Jimmy") -> int:
    """Cars from Kintone's Owed list that Kintone now shows as paid (Net Sold For less check, payoff and unapplied funds is $0),
    the same as uploading a fresh Owed list. Manheim's file saying UNPAID wins."""
    from . import dealjacket as D
    from . import statements as S
    owing = [s for s in D.sales(j, status="open") if s["origin"] == "kintone" and s["owed"] > 0.004 and D._date(s["sold_date"] or "")
             and not any(p["reference"] == KPAID for p in s["payments"])]  # a person voided it: leave it alone
    if not owing:
        return 0
    unpaid = {(m["vin"], m["sale_ts"]) for m in S.sales(j) if m["invoice_status"] == "UNPAID"}
    kin, _ = kintone_sold(j, [s["sold_date"] for s in owing])
    by_stock = {D._stock(k["stock"]): k for ks in kin.values() for k in ks if k["stock"]}
    n = 0
    for s in owing:
        if (s["vin"], s["manheim_ts"]) in unpaid:
            continue
        ks = kin.get(s["vin"], []) if s["vin"] else [k for k in (by_stock.get(D._stock(s["stock"] or "-")),) if k]
        k = next((k for k in ks if _near(k["sold_date"], s["sold_date"], 3)), None)
        if k is None or not k["due"] or not k["paid"] or k["due"] - k["paid"] > 0.004:
            continue
        D._add_payment(j, s["id"], amount=s["owed"], kind="Kintone", by="Jimmy", paid_date=j.today().isoformat(), reference=KPAID,
                       vin=s["vin"] or "", stock=s["stock"] or "", note="Paid in Kintone: check, payoff and unapplied funds cover it")
        D._refresh(j, s["id"], "Jimmy")
        n += 1
    return n


def _run_day(j: "Jimmy", s: dict) -> str:
    """The day a NextGear report has to be newer than to show this car's floor plan was paid."""
    from .util import local
    seen = local(j.cfg, s["created"]).date().isoformat() if s["origin"] == "kintone" and s["created"] else ""
    return max(s["sold_date"] or "", seen)


def settle_floored(j: "Jimmy") -> int:
    from . import dealjacket as D
    from . import statements as S
    run = S.last_run(j)
    if not run:
        return 0
    ms = {(m["vin"], m["sale_ts"]): m for m in S.sales(j)}
    current = {u["vin"] for u in S.current_units(j)}
    n = 0
    for s in D.sales(j, status="open"):
        m = ms.get((s["vin"], s["manheim_ts"]))
        if (m is None or s["origin"] not in ("manheim", "kintone") or s["owed"] <= 0.004 or not through_floor_plan(m)
                or run[:10] <= max(m["sale_date"], _run_day(j, s)) or s["vin"] in current
                or any(p["reference"] == SETTLED for p in s["payments"])):  # a person voided it: leave it alone
            continue
        D._add_payment(j, s["id"], amount=s["owed"], kind="NextGear", by="Jimmy", paid_date=run[:10], reference=SETTLED,
                       vin=s["vin"], stock=s["stock"] or "",
                       note=f"Worked out: Manheim shows it paid with no sell fee, and it's off NextGear's {D._d(run)} report")
        D._refresh(j, s["id"], "Jimmy")
        n += 1
    return n


def _payoffs(j: "Jimmy") -> dict[str, tuple[str, float]]:
    """VIN -> (report run, total) from the newest NextGear report the car was on."""
    from . import statements as S
    with j.db.engine.begin() as c:
        rows = c.execute(select(S.ng_units.c.vin, S.ng_units.c.report_run, S.ng_units.c.total)
                         .order_by(S.ng_units.c.report_run))
        return {r.vin: (r.report_run, r.total or 0.0) for r in rows}


def _fee(ms: list[dict], m: dict | None) -> float:
    """A floored car's auction fee isn't on Manheim's file; the fee goes by price, so take it from the closest-priced
    sale that shows one (OVE has its own, lower fees)."""
    if m is None:
        return 0.0
    if m["sell_fee"] is not None:
        return m["sell_fee"]
    known = [x for x in ms if x["sell_fee"] is not None and x["sale_price"] and (x["channel"] == "OVE") == (m["channel"] == "OVE")]
    return min(known, key=lambda x: abs(x["sale_price"] - (m["sale_price"] or 0)))["sell_fee"] if known else 0.0


# ---- on Deal Jacket Closing -------------------------------------------------------------------------------------
def lineup(j: "Jimmy", day: str) -> dict:
    """One sale day: every sale with where its money is. due = us + nextgear + kintone + waiting, always."""
    from . import dealjacket as D
    from . import statements as S
    every = S.sales(j)
    ms = {(m["vin"], m["sale_ts"]): m for m in every}
    current, run, off = {u["vin"] for u in S.current_units(j)}, S.last_run(j), _payoffs(j)
    rows = []
    for s in D.sales(j):
        if (s["sold_date"] or "") != day or s["status"] in ("undone", "void"):
            continue
        live = [p for p in s["payments"] if p["status"] == "active" and p["amount"]]
        ng = round(sum(p["amount"] for p in live if p["kind"] == "NextGear"), 2)
        kin = round(sum(p["amount"] for p in live if p["kind"] == "Kintone"), 2)
        r = {**s, "to_ng": ng, "kintone": kin, "to_us": round(s["received"] - ng - kin, 2),
             "due": round(s["expected"] or 0, 2), "payoff": None, "left": None}
        if ng and s["vin"] in off and off[s["vin"]][1]:
            r["payoff"] = off[s["vin"]][1]
            m = ms.get((s["vin"], s["manheim_ts"]))
            worked_out = any(p["reference"] == SETTLED for p in live)
            r["left"] = round(ng - r["payoff"] - (_fee(every, m) if worked_out and m and _gross(s, m) else 0), 2)
        r["why"] = _why(r, ms.get((s["vin"], s["manheim_ts"])), current, run, _run_day(j, s)) if s["owed"] > 0.004 else ""
        rows.append(r)
    t = {k: round(sum(r[k] or 0 for r in rows), 2) for k in ("due", "to_us", "to_ng", "kintone", "owed", "payoff", "left")}
    return {"rows": rows, "totals": t}


def _gross(s: dict, m: dict) -> bool:
    """What we expect still has the auction fee in it (a floored car straight off the Sales export)."""
    return abs((s["expected"] or 0) - (m["sale_price"] or 0)) < 0.005


def _why(s: dict, m: dict | None, current: set[str], run: str, after: str) -> str:
    if m is None:
        return "Not on a Manheim Sales file yet"
    if m["invoice_status"] != "PAID":
        absent = (m["title_status"] or "").lower() in ("absent", "exception")
        return "Manheim hasn't paid: title " + m["title_status"].lower() if absent else "Manheim hasn't paid yet"
    if not through_floor_plan(m):
        return "Manheim says paid to us: upload the payment report"
    if run[:10] <= max(m["sale_date"], after):
        return "Manheim paid NextGear: upload a NextGear inventory run after " + _day(max(m["sale_date"], after))
    return "Manheim says paid, still on NextGear" if s["vin"] in current else "Manheim paid, off NextGear: check"


def _day(iso: str) -> str:
    from . import dealjacket as D
    return D._d(D._date(iso))


def split(j: "Jimmy", rows: list[dict]) -> dict[str, dict]:
    """The cars still open, by who has the money (Marc, Dec 30: Jimmy said $971,275, "when I go to Manheim online it shows they only
    owe us $225,000"): owes = Manheim's newest file says UNPAID, the only money Manheim owes; ng / us = it says PAID, and Jimmy hasn't
    seen NextGear's payoff / our payment yet; file = on no Manheim Sales file, so nobody knows. n, amount and rows of each."""
    from . import statements as S
    ms = {(m["vin"], m["sale_ts"]): m for m in S.sales(j)}
    out: dict[str, dict] = {k: {"n": 0, "amount": 0.0, "rows": []} for k in ("owes", "ng", "us", "file")}
    for s in rows:
        if s["status"] != "open" or s["owed"] <= 0.004:
            continue
        m = ms.get((s["vin"], s["manheim_ts"]))
        g = out["file" if m is None else "owes" if m["invoice_status"] != "PAID" else "ng" if through_floor_plan(m) else "us"]
        g["n"] += 1
        g["amount"] = round(g["amount"] + s["owed"], 2)
        g["rows"].append(s)
    return out


def sales_file_day(j: "Jimmy") -> str:
    """The day the newest Manheim Sales export came in: what Manheim owes is as of then."""
    from . import dealjacket as D
    from . import statements as S
    from .util import local
    with j.db.engine.begin() as c:
        r = c.execute(select(S.stmt_files.c.ts).where(S.stmt_files.c.source == "manheim").order_by(S.stmt_files.c.ts.desc()).limit(1)).first()
    return D._d(local(j.cfg, r.ts).date()) if r else ""


def cars(n: int) -> str:
    return f"{n} car{'' if n == 1 else 's'}"


def rest(g: dict[str, dict]) -> list[str]:
    """What is still open and isn't money Manheim owes, in words."""
    from .dealjacket import _m
    words = {"ng": "paid to NextGear, to confirm", "us": "paid to us, to confirm", "file": "not on Manheim's file"}
    return [f"{_m(g[k]['amount'])} {w} ({cars(g[k]['n'])})" for k, w in words.items() if g[k]["n"]]


def headline(j: "Jimmy", every: list[dict], late: Any) -> str:
    """The tiles over the list: what Manheim owes by itself, then what it says it paid."""
    from .dealjacket import _m
    g = split(j, every)
    old = [s for s in g["owes"]["rows"] if late(s)]
    day = sales_file_day(j)

    def tile(name: str, x: dict, small: str) -> str:
        return f"<div class=tile>{name}<b>{_m(x['amount']) or '$0.00'}</b><small>{cars(x['n'])}{small}</small></div>"
    out = tile("Manheim still owes us", g["owes"], f", from the Sales file of {day}" if day else "")
    if old:
        out += tile("Of that, sold over 7 days ago", {"n": len(old), "amount": round(sum(s["owed"] for s in old), 2)}, "")
    if g["ng"]["n"]:
        out += tile("Manheim paid NextGear, to confirm", g["ng"], ". A newer NextGear inventory clears them")
    if g["us"]["n"]:
        out += tile("Manheim says it paid us, to confirm", g["us"], ". The Payment History clears them")
    if g["file"]["n"]:
        out += tile("Not on Manheim's Sales file", g["file"], ", from Kintone")
    return out


def open_sales(j: "Jimmy") -> list[dict]:
    """One entry per sale day that still has money due, newest first (Marc, Dec 22: "a tile of each sale that has an
    open amount due. It would show sale date, cars sold, amount due from sale"). Undone sales don't count."""
    from . import dealjacket as D
    by: dict[str, dict] = {}
    opened: dict[str, list[dict]] = {}
    for s in D.sales(j):
        if s["status"] in ("undone", "void"):
            continue
        if s["status"] == "open":
            opened.setdefault(s["sold_date"] or "", []).append(s)
        t = by.setdefault(s["sold_date"] or "", {"day": s["sold_date"] or "", "sold": 0, "owing": 0, "owed": 0.0, "full": False})
        t["sold"] += 1
        t["full"] = t["full"] or bool(s["manheim_ts"])  # else only the cars on Kintone's Owed list are here
        if s["status"] == "open" and s["owed"] > 0.004:
            t["owing"] += 1
            t["owed"] = round(t["owed"] + s["owed"], 2)
    for m in D.off_list(j):  # paid before Jimmy had the file: sold that day, nothing due
        if m["sale_date"] in by:
            by[m["sale_date"]]["sold"] += 1
    for day, t in by.items():
        g = split(j, opened.get(day, [])) if t["owing"] else {}
        t["unpaid"], t["unpaid_n"], t["rest"] = (g["owes"]["amount"], g["owes"]["n"], rest(g)) if g else (0.0, 0, [])
    return sorted((t for t in by.values() if t["owing"]), key=lambda t: t["day"], reverse=True)


CSS = (".sales{display:grid;grid-template-columns:repeat(auto-fill,minmax(165px,1fr));gap:10px;margin:0 0 14px}"
       ".sales a{display:block;background:#fff;border:1px solid #ddd;border-top:4px solid #c62828;border-radius:10px;"
       "padding:10px 14px;color:inherit;text-decoration:none!important}.sales a.on{background:#2f3237;color:#fff}"
       ".sales a *{text-decoration:none!important}.sales b{display:block;font-size:20px;margin:2px 0}.sales small{display:block}.sales .rest{color:#666;margin-top:4px}.sales a.paid{border-top-color:#9aa0a6}.sales a.on small{color:#ddd}")


def tiles(j: "Jimmy", day: str) -> str:
    """Top of Deal Jacket Closing. Pressing a tile filters the list below to that sale; pressing it again shows all."""
    from . import dealjacket as D
    ts = open_sales(j)
    if not ts:
        return ""
    return f"<style>{CSS}</style><h2>Sales still open ({len(ts)})</h2><div class=sales>" + "".join(
        f"<a href='/dashboard/dealjacket{'' if t['day'] == day else '?sale=' + (t['day'] or 'none')}#list'"
        f"{' class=on' if t['day'] == day else '' if t['unpaid_n'] else ' class=paid'}><small>Sale {D._d(t['day']) or 'date missing'}</small>"
        f"<small>{t['sold']} car{'' if t['sold'] == 1 else 's'} {'sold' if t['full'] else 'on file'}</small>"
        f"<b>{D._m(t['unpaid']) or '$0.00'}</b><small>{'Manheim owes on ' + cars(t['unpaid_n']) if t['unpaid_n'] else 'owed by Manheim'}</small>"
        + "".join(f"<small class=rest>{escape(x)}</small>" for x in t["rest"]) + "</a>" for t in ts) + "</div>"


def sale_list(j: "Jimmy", snap: Snapshot, day: str) -> str:
    """The list for one sale: where its money is, the cars still waiting and why, then the paid ones."""
    from . import dealjacket as D
    got = lineup(j, day)
    rows, t = got["rows"], got["totals"]
    m = D._m
    g = split(j, rows)
    head = "<div class=tiles>" + "".join(
        f"<div class=tile>{a}<b>{m(v) or '$0.00'}</b><small>{b}</small></div>" for a, v, b in (
            (f"Due from {len(rows)} cars", t["due"], "floored cars: before the auction fee"),
            ("Paid to us", round(t["to_us"] + t["kintone"], 2),
             f"{m(t['kintone'])} of it before Jimmy (Kintone)" if t["kintone"] else ""),
            ("Paid to NextGear", t["to_ng"], f"about {m(t['left'])} left over for us" if t["left"] else ""),
            ("Manheim still owes", g["owes"]["amount"], cars(g["owes"]["n"])),
            ("Not confirmed yet", round(t["owed"] - g["owes"]["amount"], 2), "; ".join(rest(g))))) + "</div>"

    def table(rs: list[dict], last: str, cell: Any) -> str:
        return (f"<table><tr><th>Car</th><th class=num>Due</th><th class=num>Paid to us</th><th class=num>Paid to NextGear"
                f"</th><th>{last}</th></tr>" + "".join(
                    f"<tr><td>{D._carcell(j, snap, r)}</td><td class=num>{m(r['due'])}</td><td class=num>"
                    f"{m(r['to_us'] + r['kintone']) if r['to_us'] + r['kintone'] else ''}</td><td class=num>"
                    f"{m(r['to_ng']) if r['to_ng'] else ''}</td><td>{cell(r)}</td></tr>" for r in rs) + "</table>")

    wait = sorted((r for r in rows if r["owed"] > 0.004), key=lambda r: (r["why"], -r["owed"]))
    paid = sorted((r for r in rows if r["owed"] <= 0.004), key=lambda r: -r["due"])
    out = (f"<h2 id=list>Sale {D._d(day) or 'date missing'}</h2><p><a href='/dashboard/dealjacket'>Show all sales</a></p>"
           f"{head}")
    off = sum(1 for x in D.off_list(j) if x["sale_date"] == day)
    if off:
        out += (f"<p class=muted>{off} more car{'' if off == 1 else 's'} sold that day {'is' if off == 1 else 'are'}n't in these totals: "
                "Manheim had already paid before the Sales file was uploaded here.</p>")
    if wait:
        out += f"<h3>Still open ({len(wait)})</h3><div class='card dj'>" + table(
            wait, "Open", lambda r: f"<b>{m(r['owed'])}</b><br><small>{escape(r['why'])}</small>") + "</div>"
    if paid:
        out += (f"<h3>Paid ({len(paid)})</h3><div class='card dj'><p class=muted style='margin-top:0'>Left over is the "
                "sale money minus the payoff on the car's last NextGear report. It's an estimate: NextGear adds interest "
                "up to the day it's paid, and for floored cars Jimmy goes by the auction fee of a car sold at about the same "
                "price.</p>"
                + table(paid, "Left over (about)", lambda r: m(r["left"]) if r["left"] is not None else "") + "</div>")
    return out


def other_section(j: "Jimmy") -> str:
    """Money on the two reports that isn't a sale's, newest first."""
    from . import dealjacket as D
    with j.db.engine.begin() as c:
        ps = [_row(r) for r in c.execute(select(D.dj_payments).where(D.dj_payments.c.status.in_(OTHER))
                                         .order_by(D.dj_payments.c.paid_date.desc(), D.dj_payments.c.id).limit(500))]
    if not ps:
        return ""
    return (f"<h2>Not sale money</h2><details class='card dj'><summary>{len(ps)} lines</summary><p class=muted style='margin-top:0'>On Manheim's or "
            "NextGear's report, but not a payment for a car we sold. For the record; nothing to do.</p>"
            + other_table(ps, True) + "</details>")


def other_table(ps: list[dict], car: bool) -> str:
    from . import dealjacket as D
    return ("<table><tr><th>Date</th>" + ("<th>Car</th>" if car else "") + "<th>What</th><th class=num>Amount</th></tr>"
            + "".join(f"<tr><td>{D._d(p['paid_date'])}</td>"
                      + (f"<td>{'..' + escape(p['vin'][-8:]) if p['vin'] else ''}</td>" if car else "")
                      + f"<td>{escape(OTHER.get(p['status'], p['kind']))}<br><small>{escape(p['note'] or '')}"
                        f"{' · ' if p['note'] and p['description'] else ''}{escape(p['description'] or '')}<br>"
                        f"{escape(p['reference'] or '')}</small>"
                      + (f"<form method=post action=/dashboard/dealjacket/line/{p['id']} style='margin:4px 0 0'><button name=which "
                         "value='put back'>Put back</button></form>" if car and p["status"] == "arb" and p["voided_by"] else "")
                      + f"</td><td class=num>{D._m(p['amount'])}</td></tr>" for p in ps)
            + "</table>")


def car_rows(j: "Jimmy", vin: str, sale_ids: list[int]) -> str:
    """Car page: every payment for the car, whichever sale it belongs to, and its other auction money."""
    from . import dealjacket as D
    t = D.dj_payments
    vin = D._vin(vin)
    with j.db.engine.begin() as c:
        ps = [_row(r) for r in c.execute(select(t).where(t.c.status.in_(("active", *OTHER)))
                                         .where(t.c.sale_id.in_(sale_ids) | ((t.c.vin == vin) & (t.c.vin != "")))
                                         .order_by(t.c.paid_date.desc(), t.c.id.desc()))]
    if not ps:
        return ""
    for p in ps:
        if p["status"] == "active":
            p["kind"] = "Paid to NextGear" if p["kind"] == "NextGear" else f"Paid to us ({p['kind']})"
    return "<h3>Payments</h3>" + other_table(ps, False)
