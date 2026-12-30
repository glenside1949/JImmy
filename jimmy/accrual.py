"""Reports > Accrual inventory: every car in stock or pending on the last day of the month, as a CSV, emailed by itself (Marc,
Dec 28: "an email with a CSV of the inventory for accrual purposes. Like the attached", with his 11/30/26 list; then
"It's just the month end accrual inventory. I will do the month end later").

* Marc's 18 columns, names and order, newest in stock first, then STATUS, then the total of PURCHASE PRICE on the first
  line, in the same column as in his file (STATUS took the empty one before it).
* Cars: Kintone Status IN STOCK or PENDING, without Annville's (source, purchase type or buyer), as his month-end close
  runbook says (Marc, Dec 28: "Match the runbook"). What was left out is counted and named, so a wrong one shows.
* Inventory at cost in the runbook is purchase price plus recon. The email and page show it next to the purchase price
  total, because the total on the CSV is purchase price only, like his file's.
* Purchase price, Cash or Floored and the dates are the Purchase and floor plan card's (carmoney.py). Total Recon is the
  Cost review's (costreview.figures): costs have gone in Jimmy, not Kintone, since Dec 18, so Kintone's own total is short.
* When: the last day of the month at 11 PM, so the day's purchases, sales and costs are in. The list is kept
  (month_lists) and never changes after that. If Jimmy was down all that hour, it's made at the first chance in the next few
  days, and the email says which day it really shows.
* A car with no purchase price isn't in the total. The email and the page name each one. When a price is filled in later,
  the kept list picks it up on the page and in the next copy; nothing else on it moves.
* Who: Owners and Billing see the page (the same people as the purchase prices). The email goes to Marc; an owner can add
  people or turn it off in Settings > Auction sheet & Ask Jimmy.

Nothing is written to Kintone.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Integer, String, Table, Text, insert, select

from .db import _row, metadata
from .models import IN_STOCK, PENDING
from .util import local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Snapshot

PATH = "/dashboard/accrual"
TITLE = "Accrual inventory"
SEND_HOUR = 23  # local time on the last day of the month
LATE_DAYS = 5  # how long into the next month a missed one is still made and sent
FIRST = date(2026, 12, 31)
KEY_ON = "setting:accrual:on"
KEY_TO = "setting:accrual:to"
KEY_SENT = "accrual:sent:"  # + YYYY-MM

# (key, Marc's heading, kind): "$" money, "n" number, "d" date, "" text
COLUMNS = [("days", "Days", "n"), ("in_stock", "IN STOCK", "d"), ("year", "YEAR", ""), ("make", "MAKE", ""),
           ("model", "MODEL & TRIM", ""), ("vin", "VIN", ""), ("stock", "STOCK", ""), ("miles", "Miles", "n"),
           ("color", "Color", ""), ("source", "Source", ""), ("ptype", "PURCHASE TYPE", ""), ("floored", "Date Floored", "d"),
           ("paid", "Date We Paid", "d"), ("checkin", "Check In Date", "d"), ("run", "RUN DATE", "d"), ("cr_date", "CR Date", "d"),
           ("price", "PURCHASE PRICE", "$"), ("recon", "Total Recon", "$"), ("status", "STATUS", "")]

month_lists = Table(
    "month_lists", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("month", String(7), index=True),  # YYYY-MM
    Column("asof", String(10)),  # the day it really shows
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("cars", Integer),
    Column("rows", Text),  # JSON: one object per car, keys as in COLUMNS, plus id
    Column("left_out", Text),  # JSON: the stock numbers of Annville cars that aren't on it
)


@dataclass
class Accrual:
    asof: date  # the day it shows
    rows: list[dict[str, Any]]
    month_end: date | None = None  # a month's kept list; None = today's inventory
    left_out: list[str] = field(default_factory=list)  # Annville cars, by stock number

    @property
    def day(self) -> date:
        return self.month_end or self.asof

    @property
    def total(self) -> float:
        return round(sum(r["price"] or 0 for r in self.rows), 2)

    @property
    def recon(self) -> float:
        return round(sum(r["recon"] or 0 for r in self.rows), 2)

    @property
    def cost(self) -> float:
        """Inventory at cost, as the month-end close counts it: purchase price plus recon."""
        return round(self.total + self.recon, 2)

    @property
    def no_price(self) -> list[dict]:
        return [r for r in self.rows if not r["price"]]

    @property
    def late(self) -> bool:
        return self.asof != self.day

    @property
    def filename(self) -> str:
        return f"{self.day:%m-%d-%y} Accrual Inventory.csv"


def month_end(d: date) -> date:
    return (d.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def annville(c: "Car") -> bool:
    """Source, purchase type or buyer is Annville: not Glenside's inventory (the runbook). Marc's Kintone has them with both
    Source and PURCHASE TYPE = ANNVILLE."""
    said = [c.source, c.buyer, (c.purchase or {}).get("purchase_kind")]
    said += [v for k, v in (c.details or {}).items() if re.search(r"source|buyer|sold_to|purchase_type", k, re.I)]
    return any("annville" in str(v or "").lower() for v in said)


# ---- the list --------------------------------------------------------------------------------------
def build(j: "Jimmy", snap: "Snapshot", end: date | None = None) -> Accrual:
    """The cars in stock and pending now. end = the month end it is for: Days count to it, and cars bought after it are left out."""
    from . import auctionsheet, carmoney, costreview, crtrack, inspections, salecal
    asof = j.today()
    to = end or asof
    cars = [c for c in snap.cars if c.status in (IN_STOCK, PENDING) and not (c.purchase_date and c.purchase_date > to)]
    left_out = sorted(c.stock or (c.vin or "")[-6:] for c in cars if annville(c))
    cars = [c for c in cars if not annville(c)]
    money, figs = carmoney.all_values(j, cars), costreview.figures(j, snap, cars)
    tracker, checks = crtrack.Tracker(j), inspections.latest(j)

    def iso(d: Any) -> str:
        d = carmoney._day(d)
        return d.isoformat() if d else ""
    rows = []
    for c in sorted(cars, key=lambda c: (c.purchase_date is None, -(c.purchase_date or to).toordinal(), c.stock or "")):
        m = {k: v[0] for k, v in money[c.id].items()}
        check = (checks.get(c.id) or {}).get(inspections.CHECKIN)
        rows.append({
            "id": c.id, "days": (to - c.purchase_date).days if c.purchase_date else None, "in_stock": iso(c.purchase_date),
            "year": str(c.year or ""), "make": auctionsheet._make(c.make), "model": (c.model or "").upper(), "vin": (c.vin or "").upper(),
            "stock": c.stock or "", "miles": c.miles, "color": (c.color or "").upper(), "source": (c.source or "").upper(),
            "ptype": {carmoney.CASH: "CASH", carmoney.FLOOR: "FLOORED"}.get(m["purchase_type"], ""),
            "floored": iso(m["date_floored"]), "paid": iso(m["date_paid"]),
            "checkin": iso((c.purchase or {}).get("checkin_date")) or (iso(local(j.cfg, check["ts"]).date()) if check else ""),
            "run": iso(salecal.effective(c.target_sale, j)), "cr_date": iso(tracker.row(c).on),
            "price": m["purchase_price"] or None, "recon": figs[c.id].cost, "status": c.status})
    return Accrual(asof, rows, end, left_out)


def kept(j: "Jimmy", snap: "Snapshot", end: date) -> Accrual | None:
    """The list saved for that month end, with purchase prices that were blank then and have been filled in since."""
    from . import carmoney
    with j.db.engine.begin() as c:
        r = c.execute(select(month_lists).where(month_lists.c.month == f"{end:%Y-%m}").order_by(month_lists.c.id).limit(1)).first()
    if r is None:
        return None
    acc = Accrual(date.fromisoformat(r.asof), json.loads(r.rows), end, json.loads(r.left_out or "[]"))
    blank = {x["id"] for x in acc.no_price}
    if blank:
        now = carmoney.all_values(j, [c for c in snap.cars if c.id in blank])
        for x in acc.no_price:
            x["price"] = (now[x["id"]]["purchase_price"][0] or None) if x["id"] in now else None
    return acc


def keep(j: "Jimmy", acc: Accrual) -> None:
    with j.db.engine.begin() as c:
        c.execute(insert(month_lists).values(month=f"{acc.day:%Y-%m}", asof=acc.asof.isoformat(), ts=j.now(), cars=len(acc.rows),
                                             rows=json.dumps(acc.rows), left_out=json.dumps(acc.left_out)))
    j.db.log("accrual_kept", month=f"{acc.day:%Y-%m}", asof=acc.asof.isoformat(), cars=len(acc.rows))


def months(j: "Jimmy") -> list[date]:
    """Month ends with a kept list, newest first."""
    with j.db.engine.begin() as c:
        ms = {_row(r)["month"] for r in c.execute(select(month_lists.c.month))}
    return [month_end(date.fromisoformat(m + "-01")) for m in sorted(ms, reverse=True)]


# ---- the CSV ------------------------------------------------------------------------------------------
def plain(x: float | None) -> str:
    """37.5, 8275, 1799.04: how his file has them, so a spreadsheet adds them up."""
    return "" if x is None else f"{x:.2f}".rstrip("0").rstrip(".")


def text(kind: str, v: Any) -> str:
    if v in (None, ""):
        return ""
    if kind == "d":
        return f"{date.fromisoformat(v):%m/%d/%Y}"
    if kind == "$":
        return plain(v)
    s = str(v)
    return "'" + s if kind == "" and s[:1] in "=+-@" else s  # never run as a formula in Excel


def to_csv(acc: Accrual) -> str:
    b = io.StringIO()
    w = csv.writer(b)
    w.writerow([label for _k, label, _t in COLUMNS])
    for i, r in enumerate(acc.rows):
        w.writerow([text(kind, r[k]) for k, _l, kind in COLUMNS] + ([f"${acc.total:,.2f}"] if i == 0 else []))
    return b.getvalue()


# ---- the email -------------------------------------------------------------------------------------------
def is_on(j: "Jimmy") -> bool:
    return j.db.get(KEY_ON) != "0"


def recipients(j: "Jimmy", snap: "Snapshot") -> list[str]:
    """Marc, unless an owner saved another list. Never every Owner by itself: it shows what we paid for every car."""
    from . import profitplan
    saved = j.db.get(KEY_TO)
    return profitplan._default_to(j, snap)[0] if saved is None else [e for e in re.split(r"[,;\s]+", saved) if e]


def _us(d: date) -> str:
    return f"{d.month}/{d.day}/{d.year}"


def facts(acc: Accrual) -> list[tuple[str, str]]:
    n = {k: [r for r in acc.rows if r["ptype"] == k] for k in ("FLOORED", "CASH", "")}
    st = {k: [r for r in acc.rows if r["status"] == k] for k in (IN_STOCK, PENDING)}

    def line(rows: list[dict]) -> str:
        return f"{len(rows)} car{'' if len(rows) == 1 else 's'}, ${sum(r['price'] or 0 for r in rows):,.2f}"
    return [("Cars", str(len(acc.rows))), ("Purchase price (the total on the CSV)", f"${acc.total:,.2f}"), ("Recon", f"${acc.recon:,.2f}"),
            ("Inventory at cost (purchase price plus recon)", f"${acc.cost:,.2f}"),
            ("In stock, purchase price", line(st[IN_STOCK])), ("Pending, purchase price", line(st[PENDING])),
            ("Floored", line(n["FLOORED"])), ("Cash", line(n["CASH"]))] + ([("Cash or floored not known", line(n[""]))] if n[""] else []) + (
                [("Annville cars left out", f"{len(acc.left_out)}: {', '.join(acc.left_out)}")] if acc.left_out else [])


def warnings(acc: Accrual) -> list[str]:
    out = []
    if acc.late:
        out.append(f"This shows the cars as they were on {_us(acc.asof)}, not {_us(acc.day)}: Jimmy couldn't make the list that night. "
                   "Cars sold and paid in between aren't on it.")
    if acc.no_price:
        n = len(acc.no_price)
        out.append(f"{n} car{' has' if n == 1 else 's have'} no purchase price, so the total leaves {'it' if n == 1 else 'them'} out: "
                   + ", ".join(f"{r['stock']} {r['year']} {r['make']} {r['model']}".strip() for r in acc.no_price) + ".")
    return out


def email(j: "Jimmy", acc: Accrual) -> tuple[str, str, str]:
    """(subject, text, html)"""
    base = (j.cfg.public_base_url or "").rstrip("/")
    link = f"{base}{PATH}" + (f"?month={acc.day:%Y-%m}" if acc.month_end else "") if base and "localhost" not in base else ""
    subject = f"Accrual inventory {_us(acc.day)}: {len(acc.rows)} cars, ${acc.total:,.2f} purchase price"
    f, w = facts(acc), warnings(acc)
    body = (f"Accrual inventory for {_us(acc.day)}. The CSV is attached.\n\n" + "\n".join(f"{a}: {b}" for a, b in f)
            + "".join(f"\n\n{x}" for x in w) + (f"\n\nOpen it in Jimmy: {link}" if link else "") + "\n\nJimmy\nGlenside Auto Sales · Since 1949!")
    html = (f"<div style='font-family:Arial,sans-serif;font-size:14px'><p><b>Accrual inventory for {_us(acc.day)}</b><br>The CSV is attached.</p>"
            "<table cellpadding=5 style='border-collapse:collapse;font-size:14px'>"
            + "".join(f"<tr><td style='border-bottom:1px solid #ddd'>{escape(a)}</td><td style='border-bottom:1px solid #ddd' align=right>"
                      f"<b>{escape(b)}</b></td></tr>" for a, b in f) + "</table>"
            + "".join(f"<p style='color:#a15c00'>{escape(x)}</p>" for x in w)
            + (f"<p><a href='{escape(link)}'>Open it in Jimmy</a></p>" if link else "")
            + "<p style='color:#666'>Jimmy<br>Glenside Auto Sales · Since 1949!</p></div>")
    return subject, body, html


def send(j: "Jimmy", acc: Accrual, to: list[str], by: str = "Jimmy") -> int:
    """Email it. Returns how many emails went out."""
    from . import auctionsheet
    if j.cfg.read_only and not auctionsheet.read_only_ok(j):
        j.db.log("accrual_skipped", day=acc.day.isoformat(), reason="read-only mode")
        return 0
    subject, body, html = email(j, acc)
    att = [{"Name": acc.filename, "Content": to_csv(acc).encode(), "ContentType": "text/csv"}]
    ob, n = auctionsheet._outbox(j), 0
    for e in to:
        try:
            n += bool(ob.send(person=e, channel="email", to=e, body=body, subject=subject, kind="accrual_inventory",
                              count_toward_cap=False, html=html, attachments=att))
        except Exception as x:  # noqa: BLE001
            j.db.log("accrual_send_failed", to=e, error=repr(x)[:300])
    j.db.log("accrual_sent", person=by, actor=by, day=acc.day.isoformat(), cars=len(acc.rows), to=to, sent=n)
    return n


def tick(j: "Jimmy") -> int:
    """Every 15 minutes (the reports cron): keep the month's list at 11 PM on its last day and email it, once."""
    now = local(j.cfg, j.now())
    today = now.date()
    end = month_end(today)
    if today != end:
        end = today.replace(day=1) - timedelta(days=1)
        if (today - end).days > LATE_DAYS:
            return 0
    elif now.hour < SEND_HOUR:
        return 0
    key = KEY_SENT + f"{end:%Y-%m}"
    if end < FIRST or j.db.get(key):
        return 0
    snap = j.k.snapshot()
    acc = kept(j, snap, end)
    if acc is None:
        acc = build(j, snap, end)
        if not acc.rows:  # Kintone gave nothing back: never keep an empty month
            return 0
        keep(j, acc)
    to = recipients(j, snap) if is_on(j) else []
    if not to:
        return 0
    j.db.put(key, j.now().isoformat())  # before sending, so an overlapping run can't send it twice
    n = send(j, acc, to)
    if not n:
        j.db.put(key, "")  # nobody got it: the next run tries again
    return n


# ---- pages ---------------------------------------------------------------------------------------------------
def can_see(j: "Jimmy", p: Any) -> bool:
    from . import carmoney
    return carmoney.can_see(j, p)


def body(j: "Jimmy", snap: "Snapshot", acc: Accrual, msg: str = "") -> str:
    from . import carpage
    end = month_end(j.today())
    q = f"?month={acc.day:%Y-%m}" if acc.month_end else ""
    to = ", ".join(recipients(j, snap)) or "nobody yet"
    when = (f"Jimmy emails this to {to} at 11 PM on the last day of each month. Next: {_us(end)}." if is_on(j)
            else "The month-end email is off. Jimmy still keeps each month's list here.")
    chips = [(PATH, "Today", not acc.month_end)] + [(f"{PATH}?month={m:%Y-%m}", _us(m), acc.month_end == m) for m in months(j)]
    out = [f"<p class=flash>{escape(msg)}</p>" if msg else "",
           f"<div class=card><p style='margin-top:0;font-size:17px'><b>{'Month end ' + _us(acc.day) if acc.month_end else 'Today, ' + _us(acc.asof)}</b></p>"
           "<table>" + "".join(f"<tr><td>{escape(a)}</td><td style='text-align:right'><b>{escape(b)}</b></td></tr>" for a, b in facts(acc)) + "</table>"
           + "".join(f"<p style='color:#a15c00'><b>{escape(x)}</b></p>" for x in warnings(acc))
           + f"<p><a class=btn href='{PATH}.csv{q}'>Download the CSV</a></p>"
           f"<form method=post action='{PATH}'><input type=hidden name=month value='{f'{acc.day:%Y-%m}' if acc.month_end else ''}'>"
           "<button name=action value=send_me>Email it to me now</button></form>"
           f"<p class=muted style='margin-bottom:0'>{escape(when)} <a href='/dashboard/settings/reports#accrual'>Settings</a></p></div>",
           "<p class=noprint>" + " · ".join(f"<b>{t}</b>" if on else f"<a href='{h}'>{t}</a>" for h, t, on in chips) + "</p>"]
    if not acc.rows:
        return "".join(out) + "<p>No cars.</p>"
    paths = {c.id: carpage.path(j.cfg, c) for c in snap.cars}

    def cell(k: str, kind: str, r: dict) -> str:
        v = escape(f"${r[k]:,.2f}" if kind == "$" and r[k] is not None else text(kind, r[k]))
        if k == "price" and not r[k]:
            v = "<b style='color:#a15c00'>No price</b>"
        if k == "stock" and r["id"] in paths:
            v = f"<a href='{escape(paths[r['id']])}'><b>{v}</b></a>"
        return f"<td{' style=text-align:right' if kind in ('$', 'n') else ''}>{v}</td>"
    head = "".join(f"<th>{escape(label)}</th>" for _k, label, _t in COLUMNS)
    rows = "".join("<tr>" + "".join(cell(k, kind, r) for k, _l, kind in COLUMNS) + "</tr>" for r in acc.rows)
    return "".join(out) + f"<div class=tw><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>"


def settings_card(j: "Jimmy", snap: "Snapshot") -> str:
    return ("<div class=card id=accrual><h3 style='margin-top:0'>Month-end accrual inventory</h3>"
            "<p class=muted>At 11 PM on the last day of each month: every car in stock or pending (not Annville) as a CSV, with what we paid and total recon. "
            f"<a href='{PATH}'>See it now</a>.</p>"
            f"<form method=post action='{PATH}'><label><input type=checkbox name=on value=1{' checked' if is_on(j) else ''}> "
            "Send it every month</label><p><b>Send to</b> (it shows purchase prices; put a comma between addresses) "
            f"<input name=to style='width:100%' value='{escape(', '.join(recipients(j, snap)), quote=True)}'></p>"
            "<button name=action value=settings>Save</button></form></div>")


def save_settings(j: "Jimmy", snap: "Snapshot", form: dict[str, str], by: str) -> str:
    from .auctionsheet import EMAIL_RE
    to = list(dict.fromkeys(e.lower() for e in re.split(r"[,;\s]+", form.get("to", "")) if e))
    bad = [e for e in to if not EMAIL_RE.match(e)]
    if bad:
        return f"Not saved: {', '.join(bad)} doesn't look like an email address."
    if j.db.get(KEY_TO) is not None or to != recipients(j, snap):  # untouched: it keeps following People
        j.db.put(KEY_TO, ", ".join(to))
    on = form.get("on") == "1"
    j.db.put(KEY_ON, "1" if on else "0")
    j.db.log("accrual_settings", person=by, actor=by, on=on, to=to)
    return f"Saved. The accrual inventory {'goes to ' + (', '.join(to) or 'nobody') if on else 'email is off'}."


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt, page

    def who(req: Request) -> tuple["Snapshot", Any]:
        snap, u = need(req)
        if not (u.owner or can_see(j, u.person)):
            raise HTTPException(404)
        return snap, u

    def pick(snap: "Snapshot", month: str) -> Accrual:
        if not month:
            return build(j, snap)
        try:
            acc = kept(j, snap, month_end(date.fromisoformat(month + "-01")))
        except ValueError:
            acc = None
        if acc is None:
            raise HTTPException(404)
        return acc

    @app.get(PATH, response_class=HTMLResponse)
    def accrual_get(req: Request, month: str = "", msg: str = "") -> str:
        snap, u = who(req)
        return adapt(j, page(TITLE, "Glenside Auto Sales · every car in stock or pending, what we paid and total recon", body(j, snap, pick(snap, month), msg)),
                     u, "/accrual")

    @app.get(PATH + ".csv")
    def accrual_csv(req: Request, month: str = "") -> Response:
        snap, u = who(req)
        acc = pick(snap, month)
        j.db.log("accrual_downloaded", person=u.name, actor=u.name, day=acc.day.isoformat(), cars=len(acc.rows))
        return Response(to_csv(acc), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{acc.filename}"'})

    @app.post(PATH)
    async def accrual_post(req: Request) -> Response:
        snap, u = who(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "accrual", form, req)
        if form.get("action") == "settings":
            if not u.owner:
                raise HTTPException(404)
            return go("/dashboard/settings/reports#accrual", save_settings(j, snap, form, u.name))
        month = form.get("month", "")
        acc, address = pick(snap, month), u.email or u.person.email
        msg = ("There's no email address for you on People." if not address else
               f"Sent to {address}." if send(j, acc, [address], u.name) else "Not sent. See the History log.")
        return go(PATH + (f"?month={month}" if month else ""), msg)
