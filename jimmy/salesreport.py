"""The whole Manheim post-auction Sales report on the car (Marc, Dec 22: "At the end of the auction the attached report
is what we receive ... we need all of the rest of the fields added on the car record in a section at the bottom that is
minimized unless you click it ... after the auction we would import this file." Then: "How should we handle if a car
sells, then gets arbitrated, we get it back, then we sell it again. I would like the section to be like a table that
shows multiple sales").

The file is the Manheim Sales export already uploaded on Office > Auction & NextGear or Deal Jacket Closing
(statements.py keeps the money columns it works with in manheim_sales). This module keeps EVERY column of it:

* Table manheim_report: one row per VIN + sale date and time. The same sale on a later file updates its row; a resale has
  its own date and time, so it's a new row and the undone sale stays as it was.
* A line with no sale date (only a charge, no buyer) is kept too, one per VIN (sale_ts ""): shown as "Charge only".
* Found by VIN, not by Kintone record, so a car that comes back under a new record keeps its earlier sales.

Shown closed until tapped at the bottom of the car page and of the car's Deal Jacket Closing page (a sold car leaves
Kintone's open list, and its car page with it; the deal jacket stays). Newest sale first. Status per sale: Undone
(Manheim's "Buyer withdrew", or a Sales ARB claim for that sale with the car back), Buyer kept it, In arbitration, Sold,
Resold (a sale after an undone one). Owners and Billing only, like the other sale money. Files uploaded before this
existed are read once from the kept originals (backfill). Nothing is written to Kintone.
"""
from __future__ import annotations

import csv
import io
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from sqlalchemy import Column, DateTime, Float, Integer, String, Table, insert, select, update

from .db import _row, metadata

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

# (section, [(column, the report's own heading, kind)]); kind: "" text, "$" money, "n" whole number
GROUPS: list[tuple[str, list[tuple[str, str, str]]]] = [
    ("Sale", [("sale_ts", "Sale date", "ts"), ("lane", "Lane", ""), ("run", "Run", ""), ("channel", "Channel", ""),
              ("facilitating_location", "Facilitating location", ""), ("seller", "Seller name", ""),
              ("buyer", "Buyer dealership", ""), ("buyer_contact", "Buyer contact name", "")]),
    ("Money", [("sale_price", "Sale price", "$"), ("sell_fee", "Sell fee", "$"),
               ("sale_invoice_balance", "Sale invoice balance", "$"), ("other_charges", "Other charges", "$"),
               ("other_charges_balance", "Other charges balance", "$"),
               ("total_balance", "Total vehicle balance", "$"), ("invoice_status", "Sale invoice status", ""),
               ("paid_date", "Sale invoice paid date", "")]),
    ("Status", [("title_status", "Title status", ""), ("psi_status", "PSI status", ""),
                ("arb_status", "Arbitration status", "")]),
    ("Vehicle", [("vin", "Vin", ""), ("year", "Year", ""), ("make", "Make", ""), ("model", "Model", ""),
                 ("trim", "Trim", ""), ("exterior_color", "Exterior color", ""), ("interior_color", "Interior color", ""),
                 ("odometer", "Odometer", "n"), ("odometer_unit", "Odometer Unit", "")]),
    ("Pickup", [("vehicle_location", "Vehicle location", ""), ("pickup_phone", "Pickup location Phone Number", ""),
                ("pickup_address1", "Pickup location address1", ""), ("pickup_address2", "Pickup location address2", ""),
                ("pickup_city", "Pickup location city", ""), ("pickup_state", "Pickup location state", ""),
                ("pickup_zip", "Pickup location zip code", "")]),
]
FIELDS = [f for _g, fs in GROUPS for f in fs]
CHARGES = ("other_charges", "other_charges_balance", "total_balance")

manheim_report = Table(
    "manheim_report",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("vin", String(32), index=True),
    Column("sale_ts", String(19), index=True),  # YYYY-MM-DD HH:MM:SS; "" = a charge-only line, no sale
    *(Column(code, Float if kind in ("$", "n") else String(200)) for code, _h, kind in FIELDS
      if code not in ("vin", "sale_ts")),
    Column("file_id", Integer),  # the newest file that had it (stmt_files)
    Column("first_seen", DateTime(timezone=True)), Column("updated", DateTime(timezone=True)),
)
KEY_BACKFILL = "salesreport:backfilled"
CLAIM_DAYS = 3  # a Sales ARB claim's sale date is typed by hand: the sale nearest it, within 3 days


# ---- reading the file -------------------------------------------------------------------------------
def parse(blob: bytes) -> list[dict]:
    """Every line with a VIN, every column. A VIN's charge-only lines are added together."""
    from .statements import _num, _sale_ts, _vin
    out: list[dict] = []
    charge: dict[str, dict] = {}
    for raw in csv.DictReader(io.StringIO(blob.decode("utf-8-sig", errors="replace"))):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items() if isinstance(v, str) or v is None}
        vin = _vin(r.get("vin"))
        if not vin:
            continue
        rec: dict[str, Any] = {}
        for code, head, kind in FIELDS:
            v = r.get(head.lower(), "")
            rec[code] = _num(v) if kind in ("$", "n") else v[:200]
        rec["vin"], rec["sale_ts"] = vin[:32], _sale_ts(r.get("sale date", ""))
        if rec["sale_ts"]:
            out.append(rec)
        elif vin in charge:
            for k in CHARGES:
                charge[vin][k] = round((charge[vin][k] or 0) + (rec[k] or 0), 2)
        else:
            charge[vin] = rec
    return out + list(charge.values())


def load(j: "Jimmy", fid: int, blob: bytes) -> int:
    """Add or update every line of one file. Returns how many are new."""
    added = 0
    with j.db.engine.begin() as c:
        for rec in parse(blob):
            old = c.execute(select(manheim_report.c.id).where(
                manheim_report.c.vin == rec["vin"], manheim_report.c.sale_ts == rec["sale_ts"])).first()
            if old:
                c.execute(update(manheim_report).where(manheim_report.c.id == old.id).values(
                    **rec, file_id=fid, updated=j.now()))
            else:
                c.execute(insert(manheim_report).values(**rec, file_id=fid, first_seen=j.now(), updated=j.now()))
                added += 1
    return added


def backfill(j: "Jimmy") -> int:
    """Once: read the Manheim files uploaded before this table existed, from the kept originals, oldest first (so the
    newest values win). If storage can't hand one over, all of them are tried again next hour, up to 5 times."""
    from .statements import stmt_files
    state = j.db.get(KEY_BACKFILL) or ""
    if state == "done":
        return 0
    with j.db.engine.begin() as c:
        fs = list(c.execute(select(stmt_files.c.id, stmt_files.c.file_key).where(stmt_files.c.source == "manheim")
                            .order_by(stmt_files.c.id)))
    n = failed = 0
    for f in fs:
        try:
            load(j, f.id, j.photo_store.get(f.file_key))
            n += 1
        except Exception as e:  # noqa: BLE001  (one unreadable original must not stop the rest)
            failed += 1
            j.db.log("sales_report_backfill_failed", file_id=f.id, error=repr(e)[:300])
    tries = int(state or 0) + 1
    j.db.put(KEY_BACKFILL, str(tries) if failed and tries < 5 else "done")
    if n:
        j.db.log("sales_report_backfilled", files=n, failed=failed)
    return n


# ---- one car's sales ------------------------------------------------------------------------------
def _date(s: str | None) -> date | None:
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def rows(j: "Jimmy", vin: str) -> list[dict]:
    """This VIN's report lines, newest sale first (a charge-only line last), each with its status and any Sales ARB claim."""
    from . import salearb
    from .statements import KEPT, UNDONE, _vin
    v = _vin(vin)
    if not v:
        return []
    with j.db.engine.begin() as c:
        rs = [_row(r) for r in c.execute(select(manheim_report).where(manheim_report.c.vin == v)
                                         .order_by(manheim_report.c.sale_ts))]
    for r in rs:
        r["claim"] = None
    dated = [r for r in rs if r["sale_ts"]]
    for cl in salearb.rows(j, v) if dated else []:
        on = _date(cl["sale_on"])
        if on is None:
            continue
        near = min(dated, key=lambda r: abs((_date(r["sale_ts"]) - on).days))
        if abs((_date(near["sale_ts"]) - on).days) <= CLAIM_DAYS:
            near["claim"] = cl
    back = False  # an earlier sale was undone, so this one is the resale
    for r in rs:
        cl = r["claim"]["outcome"] if r["claim"] else ""
        if not r["sale_ts"]:
            r["status"] = "Charge only"
        elif r["arb_status"] == UNDONE or (cl == salearb.WITHDREW and r["arb_status"] != KEPT):
            r["status"], back = "Undone", True
        else:
            r["status"] = "Resold" if back else "Sold"
            if r["arb_status"] == KEPT or cl == salearb.ADJUSTED:
                r["status"] += ", buyer kept it"
            elif r["arb_status"] or cl == salearb.PENDING:
                r["status"] += ", in arbitration"
            back = False
    return sorted(rs, key=lambda r: r["sale_ts"], reverse=True)


CSS = (".sr summary{cursor:pointer;font-weight:600}.sr .scroll{overflow-x:auto;margin-top:10px}"
       ".sr table{border-collapse:collapse}.sr td,.sr th{padding:6px 8px;border-bottom:1px solid #eee;text-align:left;"
       "vertical-align:top;font-size:14px}.sr .num,.sr .f,.sr th{white-space:nowrap}.sr .num{text-align:right}"
       ".sr td{min-width:70px;max-width:220px}.sr .bad{color:#c62828;"
       "font-weight:600}.sr .grp td{background:#f6f8fa;font-weight:700}.sr h3{margin:16px 0 0;font-size:15px}"
       ".sr .f{color:#666;position:sticky;left:0;background:#fff}"
       "@media(max-width:640px){.sr .f{white-space:normal;max-width:120px}}")


def _show(r: dict, code: str, kind: str) -> str:
    from .statements import _d, _m
    v = r[code]
    if v in (None, ""):
        return ""
    if kind == "ts":
        h, m = int(v[11:13]), v[14:16]
        return f"{_d(v)} {h % 12 or 12}:{m} {'PM' if h >= 12 else 'AM'}"
    if kind == "$":
        return _m(v)
    if kind == "n":
        return f"{v:,.0f}"
    return escape(str(v))


def _day(r: dict) -> str:
    from .statements import _d
    return _d(r["sale_ts"]) if r["sale_ts"] else ""


def section(j: "Jimmy", vin: str, viewer: Any, claim_link: bool = True) -> str:
    """Closed until tapped: one line per sale, then every column of the report, one column per sale."""
    from .statements import can_upload
    if viewer is None or not can_upload(j, viewer):
        return ""
    rs = rows(j, vin)
    if not rs:
        return ""
    n = sum(1 for r in rs if r["sale_ts"])
    top = rs[0]
    label = (f"{n} sale{'s' if n != 1 else ''}, latest {_day(top)}: {top['status']}"
             if n else "charge only, no sale")
    trs = []
    for r in rs:
        cl = r["claim"]
        why = ""
        if cl:
            text = " · ".join(x for x in ("Sales ARB claim", cl["reason_type"] or "") if x)
            why = "<br><small>" + (f"<a href='/dashboard/salearb#v{escape(r['vin'])}'>{escape(text)}</a>" if claim_link
                                   else escape(text)) + "</small>"
        trs.append(
            f"<tr><td class=f>{_day(r) or 'No sale date'}</td>"
            f"<td class='{'bad' if r['status'] == 'Undone' else ''}'>{escape(r['status'])}{why}</td>"
            f"<td>{_show(r, 'buyer', '')}</td><td class=num>{_show(r, 'sale_price', '$')}</td>"
            f"<td class=num>{_show(r, 'total_balance', '$')}</td><td>{_show(r, 'invoice_status', '')}</td></tr>")
    heads = "".join(f"<th>{_day(r) or 'Charge only'}</th>" for r in rs)
    every = []
    for g, fs in GROUPS:
        every.append(f"<tr class=grp><td colspan={len(rs) + 1}>{g}</td></tr>")
        every += [f"<tr><td class=f>{escape(h)}</td>" + "".join(f"<td>{_show(r, code, kind)}</td>" for r in rs) + "</tr>"
                  for code, h, kind in fs]
    return (f"<details id=salesreport class='card sr'><summary>Manheim sales report ({label})</summary><style>{CSS}</style>"
            "<p class=muted style='margin:8px 0 0'>From the Manheim Sales file uploaded after each auction. Newest sale first; "
            "an undone sale stays here and the resale gets its own line. Owners and Billing only.</p>"
            "<div class=scroll><table><tr><th>Sold</th><th>Status</th><th>Buyer</th><th class=num>Sale price</th>"
            "<th class=num>Balance</th><th>Invoice</th></tr>"
            f"{''.join(trs)}</table></div><h3>Every field on the report</h3>"
            f"<div class=scroll><table><tr><th class=f>Field</th>{heads}</tr>{''.join(every)}</table></div></details>")
