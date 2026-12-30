"""Daily Manheim sales reports and NextGear inventory files (Marc, Dec 17: "I want to upload daily manheim
remittence statements and nextgear files starting 1/1" ... "I want this as a task daily Monday - Friday").

Upload page: dashboard Office > Auction & NextGear (/dashboard/statements). Owners and Billing upload; Jimmy knows
which file is which from its columns.

Manheim: the Sales export (CSV, "Sales_<account>_<from>_<to>.csv")
* One row per sale (VIN + sale date/time), plus rows with no sale date that only carry extra charges for a VIN
  (they're added to that VIN's latest sale on the same file).
* The same car can be sold more than once (a re-run after "Buyer withdrew"): each sale is its own row.
* The export covers a date range, so files overlap: a sale already in Jimmy is UPDATED with the newest values
  (invoice PAID/UNPAID, balances, arbitration status, title status), never added twice. Every change is logged.
* Marc: "We would need it to show the last date in the system": the page (and the daily to-do) show the latest
  sale date Jimmy has, so the next export starts there (overlap is harmless).
* Arbitration status: "Buyer withdrew" = undone sale (event statement_undone_sale), "Buyer bought" = the buyer kept
  it, usually with a price adjustment (event statement_arbitration), "In progress" shown on the car. Those events
  are for the undone-sale flow.

NextGear: the "Exportable Inventory" export (Excel)
* A snapshot of every floored car on the report's "Date Run": principal, fees, interest, due date, NextGear's
  vehicle and title status. Each report is kept (history); the newest one is "current".
* Marc: "I would then use this nextgear report to update PRINCIPAL on the car": Jimmy writes the principal into the
  Kintone Inventory field picked for Principal (the auction sheet's pick, Settings > Auction sheet), where it
  differs. Read-only mode writes nothing; the first hourly run after Go live catches up.
* "It would then flag any car not in inventory to be paid off": a car on the current NextGear report whose car in
  Kintone is sold (or isn't in Kintone at all) is on the "Pay off NextGear" list, with its Manheim sale and whether
  Manheim has paid us.

Cars marked Sold: the same upload sets each sold car's Status, Sold Date and Sold Price in Kintone (marksold.py).

Daily task: Monday to Friday, "Upload today's Manheim and NextGear files" is on the uploader's list (Settings >
Auction sheet & Ask Jimmy > Daily upload; default: everyone with the Billing role) until the Manheim sales, Manheim
Payment History (Marc, Dec 22: "a process, not a one time thing"; paymatch.py) and NextGear inventory are in or
someone taps "No files today". Not done by 11 AM: urgent, and one text (not in read-only mode).

Who: Owners and Billing see the upload page; only Owners see the money on the car page, and only Owners can Ask
Jimmy about it (tables stmt_files, manheim_sales, ng_units are owner-only in askjimmy.py). The same file twice is
refused. Original files are kept. Works in read-only mode (Jimmy's own database).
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
from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata
from .models import SOLD, Car, Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

MAX_BYTES = 25 * 1024 * 1024
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
UNDONE, KEPT = "Buyer withdrew", "Buyer bought"

stmt_files = Table(
    "stmt_files",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),  # uploaded
    Column("source", String(20), index=True),  # manheim / nextgear
    Column("filename", String(300)),
    Column("sha", String(64), index=True),
    Column("file_key", String(400)),
    Column("ctype", String(100)),
    Column("report_date", String(19)),  # Manheim: newest sale date on it; NextGear: Date Run (YYYY-MM-DD HH:MM)
    Column("rows", Integer),
    Column("added", Integer),  # new sales / cars
    Column("changed", Integer),  # sales updated
    Column("uploaded_by", String(200)),
)

manheim_sales = Table(
    "manheim_sales",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("vin", String(32), index=True),
    Column("sale_ts", String(19), index=True),  # YYYY-MM-DD HH:MM:SS, as Manheim prints it (local time)
    Column("sale_date", String(10), index=True),
    Column("car_id", String(64), index=True),  # "" when the VIN isn't in Kintone (yet)
    Column("ymm", String(160)),
    Column("lane", String(10)), Column("run", String(10)), Column("channel", String(40)),
    Column("title_status", String(60)), Column("psi_status", String(80)), Column("arb_status", String(60)),
    Column("buyer", String(200)), Column("buyer_contact", String(200)),
    Column("sale_price", Float), Column("sell_fee", Float), Column("sale_invoice_balance", Float),
    Column("other_charges", Float), Column("other_charges_balance", Float),
    Column("extra_charges", Float),  # the VIN's charge-only rows on the newest file
    Column("total_balance", Float),
    Column("invoice_status", String(20)), Column("paid_date", String(20)),
    Column("first_file", Integer), Column("last_file", Integer),
    Column("first_seen", DateTime(timezone=True)), Column("updated", DateTime(timezone=True)),
)
SALE_FIELDS = ("ymm", "lane", "run", "channel", "title_status", "psi_status", "arb_status", "buyer", "buyer_contact",
               "sale_price", "sell_fee", "sale_invoice_balance", "other_charges", "other_charges_balance",
               "extra_charges", "total_balance", "invoice_status", "paid_date")

ng_units = Table(
    "ng_units",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("file_id", Integer, index=True),
    Column("report_run", String(16), index=True),  # Date Run, YYYY-MM-DD HH:MM
    Column("current", Boolean, index=True),  # on the newest report
    Column("vin", String(32), index=True),
    Column("stock", String(64)),
    Column("car_id", String(64), index=True),
    Column("description", String(160)),
    Column("flooring_date", String(10)), Column("days_on_floor", Integer), Column("last_paid", String(10)),
    Column("floorplan_status", String(60)), Column("vehicle_status", String(60)), Column("title_status", String(60)),
    Column("due_date", String(10)), Column("source", String(160)),
    Column("principal", Float), Column("fee", Float), Column("interest", Float), Column("collateral", Float),
    Column("other", Float), Column("total", Float),
    Column("note", Text),
)


# ---- who ------------------------------------------------------------------------------------------
def is_owner(j: "Jimmy", p: Any) -> bool:
    from . import roles
    return roles.has(j, p, "Owner") or roles.has(j, p, "Admin")


def can_upload(j: "Jimmy", p: Any) -> bool:
    from . import roles
    return is_owner(j, p) or roles.has(j, p, "Billing")


# ---- small helpers --------------------------------------------------------------------------------
def _vin(s: Any) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(s or "")).upper()


def _num(v: Any) -> float | None:
    if v in (None, ""):
        return None
    try:
        return round(float(str(v).replace("$", "").replace(",", "")), 2)
    except ValueError:
        return None


def _mdy(v: Any) -> str:
    """'05/19/2026' or a date -> '2026-05-19'."""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    m = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})", str(v or ""))
    return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else ""


def _sale_ts(s: str) -> str:
    """'2026/12/14 06:42:48 PM' -> '2026-12-14 18:42:48'."""
    s = (s or "").strip()
    for fmt in ("%Y/%m/%d %I:%M:%S %p", "%Y-%m-%d %H:%M:%S", "%m/%d/%Y %I:%M:%S %p", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return ""


def _d(v: Any) -> str:
    """'2027-01-04', a date or a datetime -> 'Mon 1/4/2027'."""
    if isinstance(v, str):
        try:
            v = date.fromisoformat(v[:10])
        except ValueError:
            return v or "?"
    return f"{v:%a} {v.month}/{v.day}/{v.year}" if v else "?"


def _m(x: float | None) -> str:
    return "" if x is None else (f"-${abs(x):,.2f}" if x < 0 else f"${x:,.2f}")


def find_car(snap: Snapshot, vin: str, stock: str = "") -> Car | None:
    """By VIN; by stock number only when there's no VIN."""
    v = _vin(vin)
    if v:
        return next((c for c in snap.cars if _vin(c.vin) == v), None)
    s = _vin(stock)
    return next((c for c in snap.cars if _vin(c.stock) == s), None) if s else None


# ---- which file is it ----------------------------------------------------------------------------
def kind_of(filename: str, blob: bytes) -> str:
    if blob[:2] == b"PK" or (filename or "").lower().endswith(".xlsx"):
        return "nextgear"
    head = blob[:2000].decode("utf-8-sig", errors="replace").lower()
    if "vin" in head and "sale price" in head and "arbitration status" in head:
        return "manheim"
    return ""


# ---- Manheim Sales CSV ------------------------------------------------------------------------------
def parse_manheim(blob: bytes) -> list[dict]:
    """Sale rows, with each VIN's charge-only rows folded into its latest sale on this file."""
    rows = list(csv.DictReader(io.StringIO(blob.decode("utf-8-sig", errors="replace"))))
    rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items() if isinstance(v, str) or v is None}
            for r in rows]
    out: list[dict] = []
    extras: dict[str, float] = {}
    for r in rows:
        vin = _vin(r.get("vin"))
        if not vin:
            continue
        ts = _sale_ts(r.get("sale date", ""))
        if not ts:
            extras[vin] = round(extras.get(vin, 0) + (_num(r.get("other charges")) or 0), 2)
            continue
        out.append({
            "vin": vin, "sale_ts": ts, "sale_date": ts[:10],
            "ymm": " ".join(x for x in (r.get("year"), r.get("make"), r.get("model"), r.get("trim")) if x)[:160],
            "lane": r.get("lane", "")[:10], "run": r.get("run", "")[:10], "channel": r.get("channel", "")[:40],
            "title_status": r.get("title status", "")[:60], "psi_status": r.get("psi status", "")[:80],
            "arb_status": r.get("arbitration status", "")[:60], "buyer": r.get("buyer dealership", "")[:200],
            "buyer_contact": r.get("buyer contact name", "")[:200],
            "sale_price": _num(r.get("sale price")), "sell_fee": _num(r.get("sell fee")),
            "sale_invoice_balance": _num(r.get("sale invoice balance")), "other_charges": _num(r.get("other charges")),
            "other_charges_balance": _num(r.get("other charges balance")), "extra_charges": None,
            "total_balance": _num(r.get("total vehicle balance")),
            "invoice_status": r.get("sale invoice status", "")[:20], "paid_date": r.get("sale invoice paid date", "")[:20],
        })
    for vin, amt in extras.items():
        mine = [s for s in out if s["vin"] == vin]
        if mine:
            max(mine, key=lambda s: s["sale_ts"])["extra_charges"] = amt
    return out


def _sale(j: "Jimmy", vin: str, ts: str) -> dict | None:
    with j.db.engine.begin() as c:
        r = c.execute(select(manheim_sales).where(manheim_sales.c.vin == vin, manheim_sales.c.sale_ts == ts)).first()
    return _row(r) if r else None


def load_manheim(j: "Jimmy", snap: Snapshot, fid: int, by: str, parsed: list[dict]) -> tuple[int, int, list[str]]:
    added = changed = 0
    notes: list[str] = []
    for s in parsed:
        car = find_car(snap, s["vin"])
        old = _sale(j, s["vin"], s["sale_ts"])
        if old is None:
            with j.db.engine.begin() as c:
                c.execute(insert(manheim_sales).values(**s, car_id=car.id if car else "", first_file=fid, last_file=fid,
                                                       first_seen=j.now(), updated=j.now()))
            added += 1
            diff = {"arb_status": (None, s["arb_status"])} if s["arb_status"] else {}
        else:
            diff = {k: (old[k], s[k]) for k in SALE_FIELDS
                    if old[k] != s[k] and not (k == "extra_charges" and s[k] is None)}
            vals: dict[str, Any] = {k: v for k, (_o, v) in diff.items()}
            if car and not old["car_id"]:
                vals["car_id"] = car.id
            if diff:
                vals["updated"] = j.now()
            with j.db.engine.begin() as c:
                c.execute(update(manheim_sales).where(manheim_sales.c.id == old["id"]).values(**vals, last_file=fid))
            if diff:
                changed += 1
                j.db.log("manheim_sale_changed", car_id=car.id if car else None, person=by, vin=s["vin"],
                         sale=s["sale_ts"], file_id=fid, changes={k: [str(a), str(b)] for k, (a, b) in diff.items()})
        if "arb_status" in diff and s["arb_status"] in (UNDONE, KEPT):
            kind = "statement_undone_sale" if s["arb_status"] == UNDONE else "statement_arbitration"
            j.db.log(kind, car_id=car.id if car else None, person=by, vin=s["vin"], sale=s["sale_ts"],
                     sale_price=s["sale_price"], other_charges=s["other_charges"], buyer=s["buyer"], file_id=fid)
            what = "undone (buyer withdrew)" if s["arb_status"] == UNDONE else "arbitrated, buyer kept it"
            notes.append(f"{(car.stock if car else '') or s['vin'][-6:]} {what}")
    return added, changed, notes


def last_sale_date(j: "Jimmy") -> str:
    with j.db.engine.begin() as c:
        r = c.execute(select(manheim_sales.c.sale_date).order_by(manheim_sales.c.sale_date.desc()).limit(1)).first()
    return r[0] if r else ""


def sales(j: "Jimmy", car_id: str | None = None, vin: str | None = None) -> list[dict]:
    q = select(manheim_sales).order_by(manheim_sales.c.sale_ts.desc())
    if car_id:
        q = q.where(manheim_sales.c.car_id == car_id)
    if vin:
        q = q.where(manheim_sales.c.vin == vin)
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(q)]


# ---- NextGear Exportable Inventory --------------------------------------------------------------------
NG_COLS = {"flooring date": "flooring_date", "days on floor": "days_on_floor", "last paid": "last_paid",
           "floorplan status": "floorplan_status", "vehicle status": "vehicle_status",
           "vehicle description": "description", "vin": "vin", "stock #": "stock", "title status": "title_status",
           "due date": "due_date", "source": "source", "principal + one day loan": "principal", "principal": "principal",
           "fee": "fee", "interest": "interest", "collateral protection": "collateral", "other": "other",
           "total": "total"}


def parse_nextgear(blob: bytes) -> tuple[str, list[dict]]:
    """(Date Run 'YYYY-MM-DD HH:MM', one dict per floored car)."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
    run, cols, out = "", None, []
    for row in wb.worksheets[0].iter_rows(values_only=True):
        cells = ["" if v is None else v for v in row]
        first = str(cells[0]) if cells else ""
        m = re.search(r"Date Run:\s*(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})\s*(AM|PM)?", first, re.I)
        if m and not run:
            h = int(m.group(4)) % 12 + (12 if (m.group(6) or "").upper() == "PM" else 0)
            run = f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d} {h:02d}:{m.group(5)}"
        if cols is None:
            names = [str(x).strip().lower() for x in cells]
            if "vin" in names and any(n.startswith("principal") for n in names):
                cols = {i: NG_COLS[n] for i, n in enumerate(names) if n in NG_COLS}
            continue
        rec: dict[str, Any] = {f: cells[i] if i < len(cells) else "" for i, f in cols.items()}
        vin = _vin(rec.get("vin"))
        if len(vin) < 11:
            continue
        rec["vin"] = vin
        rec["stock"] = str(rec.get("stock") or "").strip()[:64]
        for f in ("flooring_date", "last_paid", "due_date"):
            rec[f] = _mdy(rec.get(f))
        for f in ("principal", "fee", "interest", "collateral", "other", "total"):
            rec[f] = _num(rec.get(f))
        try:
            rec["days_on_floor"] = int(rec.get("days_on_floor") or 0)
        except (TypeError, ValueError):
            rec["days_on_floor"] = None
        for f in ("floorplan_status", "vehicle_status", "description", "title_status", "source"):
            rec[f] = str(rec.get(f) or "").strip()[:160]
        out.append(rec)
    return run, out


def current_units(j: "Jimmy", car_id: str | None = None) -> list[dict]:
    q = select(ng_units).where(ng_units.c.current.is_(True)).order_by(ng_units.c.vin)
    if car_id:
        q = q.where(ng_units.c.car_id == car_id)
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(q)]


def last_run(j: "Jimmy") -> str:
    with j.db.engine.begin() as c:
        r = c.execute(select(ng_units.c.report_run).order_by(ng_units.c.report_run.desc()).limit(1)).first()
    return r[0] if r else ""


def load_nextgear(j: "Jimmy", snap: Snapshot, fid: int, run: str, units: list[dict]) -> tuple[int, bool]:
    """Keep the report; it becomes current unless its Date Run is older than the one already in."""
    newest = last_run(j)
    is_current = not newest or run >= newest
    with j.db.engine.begin() as c:
        if is_current:
            c.execute(update(ng_units).where(ng_units.c.current.is_(True)).values(current=False))
        for u in units:
            car = find_car(snap, u["vin"], u["stock"])
            c.execute(insert(ng_units).values(**u, file_id=fid, report_run=run, current=is_current,
                                              car_id=car.id if car else ""))
    return len(units), is_current


def recheck(j: "Jimmy", snap: Snapshot) -> int:
    """Sales and floored cars whose VIN wasn't in Kintone yet: link them once the car shows up; then the
    principal catch-up (outside read-only mode)."""
    n = 0
    with j.db.engine.begin() as c:
        for tbl in (manheim_sales, ng_units):
            for rid, vin in list(c.execute(select(tbl.c.id, tbl.c.vin).where(tbl.c.car_id == ""))):
                car = find_car(snap, vin)
                if car:
                    c.execute(update(tbl).where(tbl.c.id == rid).values(car_id=car.id))
                    n += 1
    sync_principal(j, snap)
    from . import salesreport
    salesreport.backfill(j)
    return n


# ---- Principal into Kintone ---------------------------------------------------------------------
def principal_code(j: "Jimmy", snap: Snapshot) -> str:
    from . import auctionsheet
    return auctionsheet.field_codes(j, snap).get("principal", "")


def sync_principal(j: "Jimmy", snap: Snapshot) -> tuple[int, str]:
    """Write NextGear's principal into the car's Principal field where it differs. (written, why none)"""
    if j.cfg.read_only:
        return 0, "read-only mode: Principal goes into Kintone after Go live"
    code = principal_code(j, snap)
    if not code:
        return 0, "no Principal field found: pick it under Settings > Auction sheet"
    cars = {c.id: c for c in snap.cars}
    raw = getattr(j, "kintone_raw", None)
    n = 0
    for u in current_units(j):
        car = cars.get(u["car_id"])
        if car is None or u["principal"] is None or car.status == SOLD:
            continue
        have = _num((car.details or {}).get(code))
        if have is not None and abs(have - u["principal"]) < 0.005:
            continue
        try:
            if raw is not None and hasattr(raw, "_put") and j.cfg.kintone_car_app:
                raw._put(j.cfg.kintone_car_app, car.id, {code: {"value": f"{u['principal']:.2f}"}})
            car.details = {**(car.details or {}), code: u["principal"]}
        except Exception as e:  # noqa: BLE001
            j.db.log("ng_principal_failed", car_id=car.id, error=repr(e)[:300])
            continue
        j.db.log("ng_principal_written", car_id=car.id, field=code, before=have, after=u["principal"],
                 report=u["report_run"])
        n += 1
    return n, ""


# ---- Pay off NextGear --------------------------------------------------------------------------
def payoff_list(j: "Jimmy", snap: Snapshot) -> list[dict]:
    """Cars on the current NextGear report that aren't in our inventory: sold in Kintone, or not in Kintone."""
    from . import carstatus, automail
    pays = automail.payments(j)
    cars = {c.id: c for c in snap.cars}
    void = {k for v, r in carstatus.voided(j).items() for k in (v, r["car_id"]) if k}
    out = []
    for u in current_units(j):
        car = cars.get(u["car_id"])
        if car is not None and car.status != SOLD:
            continue
        last = next(iter(sales(j, vin=u["vin"])), None)
        why = (f"sold {_d(car.sold_date)}" if car.sold_date else "sold") if car else "not in Kintone"
        if car is None and (u["car_id"] in void or _vin(u["vin"]) in void):
            why = "purchase voided: ask NextGear to void it too"
        out.append({**u, "car": car, "why": why, "sale": last, "paid": automail.covered(pays, u)})
    return sorted(out, key=lambda x: (x["sale"] is None or x["sale"]["invoice_status"] != "PAID", x["due_date"] or ""))


# ---- upload -----------------------------------------------------------------------------------
def upload(j: "Jimmy", snap: Snapshot, by: str, filename: str, blob: bytes) -> str:
    name = (filename or "file").strip()[:300]
    if not blob:
        return f"{name}: the file was empty."
    if len(blob) > MAX_BYTES:
        return f"{name}: too big (over 25 MB)."
    from . import paymatch
    if paymatch.kind_of(blob):  # Payment History / Disbursement Detail dropped here: same filing as Deal Jacket Closing
        return paymatch.upload(j, snap, by, name, blob, paymatch.kind_of(blob))
    from . import dealjacket
    if blob[:2] != b"PK" and dealjacket.is_remittance(blob):
        return dealjacket.read_receipt(j, snap, by, name, blob)
    kind = kind_of(name, blob)
    if not kind:
        return (f"{name}: Jimmy reads the Manheim Sales export (CSV) and Payment History (Excel or CSV), and the NextGear Exportable "
                "Inventory and Disbursement Detail (Excel). "
                "This doesn't look like any of them.")
    sha = hashlib.sha256(blob).hexdigest()
    with j.db.engine.begin() as c:
        old = c.execute(select(stmt_files).where(stmt_files.c.sha == sha)).first()
    if old:
        o = _row(old)
        return f"{name}: already uploaded {_d(o['ts'])} by {o['uploaded_by']}. Nothing changed."
    try:
        parsed, (run, units) = (parse_manheim(blob), ("", [])) if kind == "manheim" else ([], parse_nextgear(blob))
    except Exception as e:  # noqa: BLE001
        j.db.log("statement_read_failed", person=by, filename=name, error=repr(e)[:500])
        return f"{name}: Jimmy couldn't read it ({str(e)[:120]}). Nothing changed."
    if kind == "manheim" and not parsed:
        return f"{name}: no sales found in it. Nothing changed."
    if kind == "nextgear" and not units:
        return f"{name}: no cars found in it (is it the Exportable Inventory?). Nothing changed."
    if kind == "nextgear" and run and run == last_run(j):
        return f"{name}: the NextGear report run {run} is already in. Nothing changed."
    ctype = "text/csv" if kind == "manheim" else XLSX
    key = f"statements/{j.now():%Y-%m}/{sha[:24]}.{'csv' if kind == 'manheim' else 'xlsx'}"
    j.photo_store.put(key, blob, ctype)
    with j.db.engine.begin() as c:
        fid = c.execute(insert(stmt_files).values(
            ts=j.now(), source=kind, filename=name, sha=sha, file_key=key, ctype=ctype,
            report_date=max(s["sale_date"] for s in parsed) if parsed else run, rows=len(parsed or units),
            uploaded_by=by)).inserted_primary_key[0]
    if kind == "manheim":
        from . import salesreport
        added, changed, notes = load_manheim(j, snap, fid, by, parsed)
        salesreport.backfill(j)  # files from before that table existed go in first
        salesreport.load(j, fid, blob)  # every column, for the car page's sales report section (Marc, Dec 22)
        with j.db.engine.begin() as c:
            c.execute(update(stmt_files).where(stmt_files.c.id == fid).values(added=added, changed=changed))
        j.db.log("statement_uploaded", person=by, actor=by, file_id=fid, source=kind, filename=name,
                 sales=len(parsed), added=added, changed=changed)
        dates = sorted(s["sale_date"] for s in parsed)
        msg = (f"Manheim {name}: {len(parsed)} sales from {_d(dates[0])} to {_d(dates[-1])}. "
               f"{added} new, {changed} updated, {len(parsed) - added - changed} unchanged.")
        from . import marksold
        msg += " " + marksold.after_upload(j, by)  # early on: the page shows the start of a long message
        msg += " Arbitration: " + "; ".join(notes) + "." if notes else ""
        before = len(dealjacket.unmatched(j))
        n = dealjacket.sync_manheim(j, snap)
        msg += f" {n} sold cars added to {dealjacket.TITLE}." if n else ""
        here = {(s["vin"], s["sale_ts"]) for s in parsed}
        off = sum(1 for m in dealjacket.off_list(j) if (m["vin"], m["sale_ts"]) in here)
        msg += f" {off} older sales Manheim already paid aren't on it, so they don't show as money due." if off else ""
        after = len(dealjacket.unmatched(j))
        if before > after:
            msg += f" {before - after} waiting payment{'s' if before - after != 1 else ''} sorted, {after} still need a car."
        return msg
    n, current = load_nextgear(j, snap, fid, run, units)
    with j.db.engine.begin() as c:
        c.execute(update(stmt_files).where(stmt_files.c.id == fid).values(added=n))
    written, why = sync_principal(j, snap) if current else (0, "")
    pay = payoff_list(j, snap) if current else []
    j.db.log("statement_uploaded", person=by, actor=by, file_id=fid, source=kind, filename=name, cars=n,
             report_run=run, current=current, principal_written=written, payoff=len(pay))
    msg = f"NextGear {name}: {n} floored cars, report run {run or 'unknown'}."
    if not current:
        return msg + " Kept for history; a newer report is already current."
    msg += f" Principal updated on {written} cars" + (f" ({why})" if why else "") + "."
    return msg + (f" {len(pay)} to pay off (not in inventory)." if pay else " Nothing to pay off.")


# ---- pages ------------------------------------------------------------------------------------------
CSS = (".stm td,.stm th{padding:6px 8px;border-bottom:1px solid #eee;vertical-align:top;font-size:14px;text-align:left}"
       ".stm .num{text-align:right;white-space:nowrap}.stm .warn{color:#c62828;font-weight:600}.stm small{color:#666}"
       ".stm .big{font-size:18px}")


def _carcell(carlink: Any, car: Car | None, vin: str, ymm: str = "") -> str:
    if car:
        return (f"<a href='{escape(carlink(car))}#auctionmoney'><b>{escape(car.stock or car.vin[-6:])}</b></a>"
                f"<br><small>{escape(f'{car.year} {car.make} {car.model}')}</small>")
    return f"<b>{escape(vin[-8:])}</b><br><small>{escape(ymm)} · not in Kintone</small>"


def render_body(j: "Jimmy", snap: Snapshot, flash: str, carlink: Any, owner: bool = False) -> str:
    from . import marksold
    recheck(j, snap)
    cars = {c.id: c for c in snap.cars}
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    lsd, lr = last_sale_date(j), last_run(j)
    since = (f"<p class=big style='margin:0 0 6px'>Latest Manheim sale date in Jimmy: <b>{_d(lsd)}</b>. "
             "Export Sales from that date on (overlap is fine).</p>" if lsd else
             "<p class=big style='margin:0 0 6px'>No Manheim sales in Jimmy yet.</p>")
    since += f"<p style='margin:0 0 10px'>Latest NextGear report: run <b>{escape(lr)}</b>.</p>" if lr else ""
    lpd = last_payment(j)
    since += f"<p style='margin:0 0 10px'>Latest Manheim payment: <b>{_d(lpd)}</b>. Export Payment History from that date on.</p>" if lpd else ""
    ldd = last_disbursement(j)
    since += f"<p style='margin:0 0 10px'>Latest NextGear disbursement: <b>{_d(ldd)}</b>. Export Disbursement Detail from that date on.</p>" if ldd else ""
    left = due_today(j)
    since += (f"<p class=warn style='margin:0 0 10px'>Still needed today: {escape(_and(left))}.</p>" if left else "")
    up = (f"<div class='card stm'>{since}<form method=post action=/dashboard/statements/upload "
          "enctype=multipart/form-data><p><input type=file name=file multiple accept='.csv,.xlsx'> "
          "<button>Upload</button></p><p class=muted style='margin:0'>Manheim: the Sales export (CSV). It also marks the cars on it Sold in "
          f"Kintone, with the date and price (sales from the last {marksold.DAYS} days). NextGear: the "
          "Exportable Inventory (Excel). Payments: Manheim's Payment History (Excel or CSV) and NextGear's Disbursement Detail (Excel) go to "
          "<a href='/dashboard/dealjacket'>Deal Jacket Closing</a>, each on its car, and every Manheim line to <a href='/dashboard/manheim'>Manheim payments</a>. Several at once is fine; Jimmy tells them apart. The same file twice is refused, "
          "and a sale already in Jimmy is updated, never added twice.</p></form></div>")
    every_pay = payoff_list(j, snap)
    pay, sent = [x for x in every_pay if not x["paid"]], [x for x in every_pay if x["paid"]]
    sec_pay = ""
    if pay:
        def sale_cell(s: dict | None) -> str:
            if not s:
                return ""
            arb = f"<br><small>{escape(s['arb_status'])}</small>" if s["arb_status"] else ""
            return f"{_d(s['sale_date'])} · {escape(s['invoice_status'] or '?')}{arb}"
        rows = "".join(
            f"<tr><td>{_carcell(carlink, x['car'], x['vin'], x['description'])}</td><td>{escape(x['why'])}</td>"
            f"<td>{escape(x['vehicle_status'])}<br><small>due {_d(x['due_date']) if x['due_date'] else '?'}</small></td>"
            f"<td>{sale_cell(x['sale'])}</td>"
            f"<td class=num>{_m(x['principal'])}<br><small>total {_m(x['total'])}</small></td></tr>" for x in pay)
        sec_pay = (f"<h2>Pay off NextGear ({len(pay)})</h2><div class='card stm'><p class=muted style='margin-top:0'>"
                   "Still floored on the latest NextGear report but not in our inventory. Manheim PAID cars first.</p>"
                   f"<table><tr><th>Car</th><th>Why</th><th>NextGear status</th><th>Manheim sale</th>"
                   f"<th class=num>Principal</th></tr>{rows}</table></div>")
    if sent:  # our payment is on a receipt from NextGear (automail.py): the next report proves it
        rows = "".join(f"<tr><td>{_carcell(carlink, x['car'], x['vin'], x['description'])}</td>"
                       f"<td class=num>{_m(x['principal'])}</td></tr>" for x in sent)
        sec_pay += (f"<h2>Paid, waiting to drop off NextGear ({len(sent)})</h2><div class='card stm'><p class=muted "
                    "style='margin-top:0'>NextGear's receipts since its last report cover these. Don't pay them again: the next "
                    f"report should no longer list them.</p><table><tr><th>Car</th><th class=num>Principal on the last report</th></tr>{rows}</table></div>")
    from . import automail, mhlink
    up += mhlink.section(j, owner)
    sec_pay += automail.page_sections(j, snap, carlink)
    every = sales(j)
    unpaid = [s for s in every if s["invoice_status"] == "UNPAID"][:60]
    sec_unpaid = ""
    if unpaid:
        rows = "".join(
            f"<tr><td>{_carcell(carlink, cars.get(s['car_id']), s['vin'], s['ymm'])}</td><td>{_d(s['sale_date'])}"
            f"<br><small>{escape(s['buyer'])}</small></td><td class=num>{_m(s['sale_price'])}</td>"
            f"<td class=num>{_m(s['total_balance'])}</td></tr>" for s in unpaid)
        sec_unpaid = (f"<h2>Manheim unpaid ({len(unpaid)})</h2><div class='card stm'><table><tr><th>Car</th><th>Sold</th>"
                      f"<th class=num>Sale price</th><th class=num>Balance</th></tr>{rows}</table></div>")
    arb = [s for s in every if s["arb_status"]][:60]
    sec_arb = ""
    if arb:
        rows = "".join(
            f"<tr><td>{_carcell(carlink, cars.get(s['car_id']), s['vin'], s['ymm'])}</td><td>{_d(s['sale_date'])}</td>"
            f"<td class='{'warn' if s['arb_status'] == UNDONE else ''}'>{escape(s['arb_status'])}</td>"
            f"<td class=num>{_m(s['sale_price'])}</td><td class=num>{_m(s['other_charges'])}</td></tr>" for s in arb)
        sec_arb = (f"<h2>Manheim arbitrations ({len(arb)})</h2><div class='card stm'><p class=muted style='margin-top:0'>"
                   f"{UNDONE} = undone sale. {KEPT} = the buyer kept it (look for a price adjustment in other charges).</p>"
                   f"<table><tr><th>Car</th><th>Sold</th><th>Status</th><th class=num>Sale price</th>"
                   f"<th class=num>Other charges</th></tr>{rows}</table></div>")
    with j.db.engine.begin() as c:
        fs = [_row(r) for r in c.execute(select(stmt_files).order_by(stmt_files.c.id.desc()).limit(30))]
    rows = "".join(
        f"<tr><td>{_d(f['ts'])}<br><small>{escape(f['uploaded_by'] or '')}</small></td>"
        f"<td>{'Manheim' if f['source'] == 'manheim' else 'NextGear'}</td>"
        f"<td><a href='/dashboard/statements/{f['id']}/file'>{escape(f['filename'] or '')}</a></td>"
        f"<td class=num>{f['rows'] or 0}</td><td>{f['added'] or 0} new"
        f"{', ' + str(f['changed']) + ' updated' if f['changed'] else ''}</td></tr>" for f in fs)
    sec_fs = (f"<h2>Uploaded files</h2><div class='card stm'><table><tr><th>When</th><th>From</th><th>File</th>"
              f"<th class=num>Rows</th><th>Result</th></tr>{rows}</table></div>" if fs else "")
    return f"<style>{CSS}</style>{fl}{up}{marksold.section(j, snap, carlink)}{sec_pay}{sec_unpaid}{sec_arb}{sec_fs}"


def car_section(j: "Jimmy", car: Car, viewer: Any) -> str:
    """Car page: Manheim sales and NextGear floor plan for this car. Owners only."""
    if viewer is None or not is_owner(j, viewer):
        return ""
    ss, us = sales(j, car_id=car.id), current_units(j, car_id=car.id)
    if not ss and not us:
        return ""
    h = [f"<h2 id=auctionmoney>Manheim and NextGear</h2><div class='card stm'><style>{CSS}</style>"
         "<p class=muted style='margin:0 0 6px'>From the uploaded Manheim and NextGear files. Owners only.</p>"]
    for u in us:
        flag = " <span class=warn>Pay off: not in inventory</span>" if car.status == SOLD else ""
        h.append(f"<p style='margin:0 0 8px'><b>NextGear</b> (report {escape(u['report_run'])}): principal "
                 f"<b>{_m(u['principal'])}</b>, interest {_m(u['interest'])}, fees {_m(u['fee'])}, total {_m(u['total'])}"
                 f"; due {_d(u['due_date']) if u['due_date'] else '?'}; {escape(u['vehicle_status'])}, title "
                 f"{escape(u['title_status'])}; floored {_d(u['flooring_date']) if u['flooring_date'] else '?'}"
                 f"{flag}</p>")
    if ss:
        h.append("<table><tr><th>Sold</th><th>Buyer</th><th class=num>Sale price</th><th class=num>Sell fee</th>"
                 "<th class=num>Other charges</th><th>Invoice</th><th>Arbitration</th></tr>")
        for s in ss:
            other = (s["other_charges"] or 0) + (s["extra_charges"] or 0)
            h.append(f"<tr><td>{_d(s['sale_date'])}<br><small>{escape(s['channel'])} L{escape(s['lane'])} "
                     f"R{escape(s['run'])}</small></td><td>{escape(s['buyer'])}</td><td class=num>{_m(s['sale_price'])}</td>"
                     f"<td class=num>{_m(s['sell_fee'])}</td><td class=num>{_m(other)}</td>"
                     f"<td>{escape(s['invoice_status'])}<br><small>balance {_m(s['total_balance'])}</small></td>"
                     f"<td class='{'warn' if s['arb_status'] == UNDONE else ''}'>{escape(s['arb_status'])}</td></tr>")
        h.append("</table>")
    h.append("</div>")
    return "".join(h)


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Auction & NextGear (Owners and Billing)."""
    from fastapi import HTTPException
    from fastapi.concurrency import run_in_threadpool  # marking a big sale takes a while: the site keeps answering
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from . import carpage
    from .dashboard import adapt, page

    def who(req: Request) -> tuple[Snapshot, Any]:
        snap, u = need(req)
        if not (u.owner or can_upload(j, u.person)):
            raise HTTPException(404)
        return snap, u

    @app.get("/dashboard/statements", response_class=HTMLResponse)
    def st_get(req: Request, msg: str = "") -> str:
        from . import training
        snap, u = who(req)
        return adapt(j, page("Auction & NextGear", "Glenside Auto Sales · daily Manheim sales and NextGear files",
                             training.page_link("statements")
                             + render_body(j, snap, msg, lambda c: carpage.path(j.cfg, c), u.owner)), u, "/statements")

    @app.post("/dashboard/statements/upload")
    async def st_upload(req: Request) -> Response:
        snap, u = who(req)
        data = await req.form()
        msgs = []
        for k, v in data.multi_items():
            if k == "file" and hasattr(v, "read"):
                blob = await v.read()
                if blob:
                    msgs.append(await run_in_threadpool(upload, j, snap, u.name, v.filename or "file", blob))
        edited(u, "statements", {"action": "upload", "files": str(len(msgs))}, req)
        return go("/dashboard/statements", " ".join(msgs) or "Pick a file first.")

    @app.post("/dashboard/statements/marksold")
    def st_marksold(req: Request) -> Response:
        from . import marksold
        _snap, u = who(req)
        msg = marksold.after_upload(j, u.name)
        edited(u, "statements", {"action": "check sold again"}, req)
        return go("/dashboard/statements", msg)

    @app.post("/dashboard/statements/allow")
    async def st_allow(req: Request) -> Response:
        from . import mhlink
        snap, u = need(req, owner=True)
        where = str((await req.form()).get("host") or "")
        msg = mhlink.allow(j, snap, u.name, where)
        edited(u, "statements", {"action": "allow address", "host": where}, req)
        return go("/dashboard/statements", msg)

    @app.post("/dashboard/statements/settings")
    async def st_settings(req: Request) -> Response:
        _snap, u = need(req, owner=True)
        data = await req.form()
        names = [str(v) for k, v in data.multi_items() if k == "who"]
        edited(u, "statements", {"action": "who", "who": ", ".join(names)}, req)
        from urllib.parse import quote
        msg = save_settings(j, u.name, names)
        return RedirectResponse(f"/dashboard/settings/reports?msg={quote(msg)}#statements", status_code=303)

    @app.get("/dashboard/statements/{fid}/file")
    def st_original(req: Request, fid: int) -> Response:
        who(req)
        with j.db.engine.begin() as c:
            r = c.execute(select(stmt_files).where(stmt_files.c.id == fid)).first()
        if r is None:
            raise HTTPException(404)
        f = _row(r)
        safe = re.sub(r"[^A-Za-z0-9._ -]", "", f["filename"] or "file")
        return Response(j.photo_store.get(f["file_key"]), media_type=f["ctype"],
                        headers={"Content-Disposition": f"attachment; filename=\"{safe}\""})


# ---- the daily upload task (Marc, Dec 17: "I want this as a task daily Monday - Friday") ----------
KEY_WHO = "setting:statements:who"  # JSON list of names; empty = everyone with the Billing role
KEY_SKIP = "statements:skip:"  # + YYYY-MM-DD: someone said there are no files today
KEY_NUDGED = "statements:nudged:"  # + YYYY-MM-DD
NUDGE_HOUR = 11  # local time: still not done by 11 AM = urgent on the list + one text


def assignees(j: "Jimmy", snap: Snapshot) -> list:
    import json
    from . import roles
    try:
        names = json.loads(j.db.get(KEY_WHO) or "[]")
    except ValueError:
        names = []
    picked = [p for p in (snap.person(n) for n in names) if p is not None and p.contact_status != "Inactive"]
    return picked or roles.doers(j, snap, "Billing")


def last_payment(j: "Jimmy") -> str:
    from .paymatch import last_payment as f
    return f(j)


def last_disbursement(j: "Jimmy") -> str:
    from .paymatch import last_disbursement as f
    return f(j)


def uploaded_today(j: "Jimmy") -> set[str]:
    from .util import local
    today = j.today()
    with j.db.engine.begin() as c:
        rs = list(c.execute(select(stmt_files.c.source, stmt_files.c.ts).order_by(stmt_files.c.id.desc()).limit(50)))
    have = {src for src, ts in rs if local(j.cfg, ts).date() == today}
    from .paymatch import in_today, paid_file_days
    have |= {"payments"} if today in paid_file_days(j) or in_today(j, "history") else set()
    return have | ({"disbursement"} if in_today(j, "disbursement") else set())


def _and(xs: list[str]) -> str:
    return " and ".join([", ".join(xs[:-1]), xs[-1]]) if len(xs) > 1 else "".join(xs)


def due_today(j: "Jimmy") -> list[str]:
    """What's still missing today ([] on weekends, when done, or when someone said there are no files)."""
    today = j.today()
    if today.weekday() > 4 or j.db.get(KEY_SKIP + today.isoformat()):
        return []
    have = uploaded_today(j)
    return [n for k, n in (("manheim", "Manheim sales"), ("payments", "Manheim Payment History"),
                              ("nextgear", "NextGear inventory"),
                              ("disbursement", "NextGear Disbursement Detail")) if k not in have]


def tasks(j: "Jimmy", snap: Snapshot, p: Any) -> list:
    from . import todo
    from .util import local
    if getattr(p, "kind", "") != "team" or p.name not in {x.name for x in assignees(j, snap)}:
        return []
    left = due_today(j)
    if not left:
        return []
    late = local(j.cfg, j.now()).hour >= NUDGE_HOUR
    lsd = last_sale_date(j)
    return [todo.Task(f"stmt:{j.today().isoformat()}", "Daily", "Upload today's Manheim and NextGear files",
                      f"Still needed: {_and(left)}. "
                      + (f"Manheim: export Sales from {_d(lsd)} on (the latest sale date in Jimmy). " if lsd else "")
                      + (f"Payment History: from {_d(lpd)} on. " if (lpd := last_payment(j)) else "")
                      + "NextGear: the Exportable Inventory, and the Disbursement Detail"
                      + (f" from {_d(ldd)} on" if (ldd := last_disbursement(j)) else "")
                      + " (Excel; upload it even if it's empty).",
                      [("skip", "No files today")], href="/dashboard/statements", urgent=late)]


def todo_act(j: "Jimmy", p: Any, ref: str, action: str) -> str:
    if action == "skip" and ref == j.today().isoformat():
        j.db.put(KEY_SKIP + ref, p.name)
        j.db.log("statements_skipped", person=p.name, day=ref)
        return "OK, no upload today."
    return "Upload them on the Auction & NextGear page."


def nudge(j: "Jimmy", snap: Snapshot) -> int:
    """Hourly: one text a weekday to whoever uploads, when the files still aren't in by 11 AM."""
    from .util import local
    day = j.today().isoformat()
    if j.cfg.read_only or local(j.cfg, j.now()).hour < NUDGE_HOUR or j.db.get(KEY_NUDGED + day):
        return 0
    left = due_today(j)
    if not left:
        return 0
    from . import todo
    n = 0
    for p in assignees(j, snap):
        body = (f"Jimmy: today's {_and(left)} file{'s' if len(left) > 1 else ''} aren't uploaded yet. "
                f"{todo.page_link(j.cfg, p.name, j.db)}")
        try:
            n += bool(j._send(p, body, kind="statements_nudge"))
        except Exception as e:  # noqa: BLE001
            j.db.log("statements_nudge_failed", person=p.name, error=str(e)[:300])
    j.db.put(KEY_NUDGED + day, str(n))
    return n


def settings_card(j: "Jimmy", snap: Snapshot) -> str:
    import json
    from . import roles
    try:
        saved = set(json.loads(j.db.get(KEY_WHO) or "[]"))
    except ValueError:
        saved = set()
    who = assignees(j, snap)
    team = sorted((p for p in snap.team if p.contact_status != "Inactive" and roles.can_sign_in(j, p)),
                  key=lambda p: p.name.lower())
    boxes = "".join(f"<label style='display:block'><input type=checkbox name=who value='{escape(p.name, quote=True)}'"
                    f"{' checked' if p.name in saved else ''}> {escape(p.name)} <small class=muted>"
                    f"{escape(roles.label(j, p))}</small></label>" for p in team)
    now = ", ".join(p.name for p in who) or "nobody (no one has the Billing role)"
    return ("<div class=card id=statements><h3 style='margin-top:0'>Daily Manheim and NextGear upload</h3>"
            f"<p>Every weekday it's a to-do on <b>{escape(now)}</b>'s list until the files are uploaded (or someone "
            f"taps No files today). Not done by {NUDGE_HOUR} AM: urgent, plus one text.</p>"
            "<form method=post action='/dashboard/statements/settings'>" + boxes
            + "<p class=muted>Tick nobody to give it to everyone with the Billing role.</p><button>Save</button></form>"
            "<p><a href='/dashboard/statements'>Open Auction &amp; NextGear</a></p></div>")


def save_settings(j: "Jimmy", by: str, names: list[str]) -> str:
    import json
    j.db.put(KEY_WHO, json.dumps(sorted(set(n for n in names if n))))
    j.db.log("statements_who_set", person=by, actor=by, names=names)
    return "Saved who uploads the daily files."
