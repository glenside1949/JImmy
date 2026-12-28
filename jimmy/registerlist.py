"""Office > Register run list: the list that tells the auction which cars we're going to run (Marc, Dec 28, with the
file Rob sent for the 12/29 sale: "This is Register Run List ... We need these columns on a new list to send to the
auction").

* Same cars and order as the auction list (auction.cars_for, Kintone's Run #), less the cars pulled from the run: the
  auction shouldn't be told a pulled car is coming. The page names the ones left off.
* Rob's ten columns, names and order, and his file name (GS-RUN-12-29-26.xlsx). No prices, costs or stock numbers: it
  leaves the building.
* CR and CR Date are the CR the car is sold on, the same one the CR tracker shows (crtrack.py). No CR yet = blank, as in
  Rob's file.
* It normally goes to the auction on Wednesday for a Friday sale (Marc, Dec 28); a sale moved to a Tuesday goes Monday.

Jimmy doesn't send it: someone downloads the Excel file and emails it to the auction. It only reads.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request

from . import auction, auctionsheet, salecal
from .util import fmt_date

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Snapshot

PATH = "/dashboard/auction/register"
TITLE = "Register run list"
SUB = "Tells the auction which cars we're going to run"

# (key, Rob's heading, kind, Excel width): "n" number, "d" date, "" text
COLUMNS = [("run", "Run #", "n", 7), ("run_date", "RUN DATE", "d", 11), ("year", "YEAR", "n", 7), ("make", "MAKE", "", 16),
           ("model", "MODEL & TRIM", "", 30), ("vin", "VIN", "", 21), ("color", "Color", "", 10), ("miles", "Miles", "n", 9),
           ("cr_date", "CR Date", "d", 11), ("cr", "CR", "n", 6)]
NEEDED = [("run", "Run #"), ("vin", "VIN"), ("year", "year"), ("make", "make"), ("model", "model"), ("color", "color"),
          ("miles", "miles")]  # what the auction can't do without; a blank CR is normal


@dataclass
class RegisterList:
    sale: date
    rows: list[dict[str, Any]]
    pulled: list[dict] = field(default_factory=list)  # left off: pulled from this run
    note: str = ""  # run numbers missing or used twice

    @property
    def filename(self) -> str:
        return f"GS-RUN-{self.sale:%m-%d-%y}.xlsx"

    @property
    def no_cr(self) -> int:
        return sum(1 for r in self.rows if r["cr"] is None)


def due(sale: date) -> date:
    """The day it goes to the auction: two days before the sale (Wednesday for a Friday), never on a weekend."""
    d = sale - timedelta(days=2)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return min(d, sale)


def build(j: "Jimmy", snap: "Snapshot", sale: date | None = None) -> RegisterList:
    from . import crtrack, pulled, runnum
    sale = sale or auction.sale_for(j)
    pulls = pulled.by_car(j, sale)
    going = [c for c in auctionsheet.cars_for(snap, sale) if c.id not in pulls]
    cars, nums = runnum.in_order(j, snap, going)
    tracker = crtrack.Tracker(j)
    rows = []
    for c in cars:
        cr = tracker.row(c)
        rows.append({"id": c.id, "stock": c.stock, "run": nums[c.id], "run_date": sale, "year": c.year or "",
                     "make": auctionsheet._make(c.make), "model": (c.model or "").upper(), "vin": (c.vin or "").upper(),
                     "color": (c.color or "").upper(), "miles": c.miles, "cr_date": cr.on, "cr": cr.cr})
    return RegisterList(sale, rows, sorted(pulls.values(), key=lambda r: r["stock"]), runnum.note(j, cars, nums))


def text(kind: str, v: Any) -> str:
    if v in (None, ""):
        return ""
    if kind == "d":
        return f"{v.month}/{v.day}/{v:%y}"
    return f"{v:g}" if isinstance(v, float) else str(v)


def xlsx(reg: RegisterList) -> bytes:
    import xlsxwriter
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
    ws = wb.add_worksheet(f"GS RUN {reg.sale:%m-%d-%y}")
    head, plain = wb.add_format({"bold": True, "bottom": 1}), wb.add_format({})
    day = wb.add_format({"num_format": "m/d/yy", "align": "right"})
    for i, (k, label, kind, width) in enumerate(COLUMNS):
        ws.write_string(0, i, label, head)
        ws.set_column(i, i, width)
        for n, r in enumerate(reg.rows, 1):
            v = r[k]
            if v in (None, ""):
                continue
            x = auctionsheet._num(v) if kind == "n" else None
            if kind == "d":
                ws.write_datetime(n, i, datetime(v.year, v.month, v.day), day)
            elif x is not None:
                ws.write_number(n, i, x, plain)
            else:
                ws.write_string(n, i, str(v), plain)
    ws.freeze_panes(1, 0)
    ws.set_landscape()
    ws.fit_to_pages(1, 0)
    ws.repeat_rows(0)
    wb.close()
    return buf.getvalue()


def missing(reg: RegisterList) -> list[str]:
    """'301458: no color, no miles' for each car short of something the auction needs."""
    out = []
    for r in reg.rows:
        gaps = [f"no {label}" for k, label in NEEDED if r[k] in (None, "") and k != "run"]  # Run # has its own note
        if gaps:
            out.append(f"{r['stock']}: {', '.join(gaps)}")
    return out


def body(j: "Jimmy", reg: RegisterList) -> str:
    n, q = len(reg.rows), f"?sale={reg.sale.isoformat()}"
    this = auction.sale_for(j)
    nxt = j.friday_for(reg.sale + timedelta(days=1))
    other = [f"<a href='{PATH}?sale={d.isoformat()}'>{label}: {salecal.label(d)}</a>"
             for label, d in ([("This sale", this)] if reg.sale != this else []) + [("Next sale", nxt)]]
    facts = [f"<b>{n} car{'s' if n != 1 else ''}</b> for {escape(salecal.label(reg.sale))}"]
    if n and reg.no_cr:
        facts.append(f"<a href='/dashboard/crs'>{reg.no_cr} with no CR yet</a>")
    out = [f"<div class=card><p style='margin-top:0;font-size:17px'>{' · '.join(facts)}</p>"
           f"<p>Send it to the auction by <b>{escape(salecal.label(due(reg.sale)))}</b>.</p>"
           + (f"<p><a class=btn href='{PATH}.xlsx{q}'>Download the Excel file</a></p>" if n else "")
           + f"<p class=muted style='margin-bottom:0'>Same cars and order as the <a href='/dashboard/auction{q}'>auction list</a>. "
           f"Change a Run # or a sale date there. {' · '.join(other)}</p></div>"]
    if reg.pulled:
        out.append("<div class=card><b>Left off, pulled from this run</b><ul style='margin:6px 0 0;padding-left:20px'>"
                   + "".join(f"<li><b>{escape(r['stock'])}</b> {escape(r.get('car', ''))}: {escape(r['reason'])}</li>"
                             for r in reg.pulled) + "</ul></div>")
    out.append(reg.note)
    gaps = missing(reg)
    if gaps:
        out.append("<p class=noprint style='font-size:14px;color:#a15c00'><b>Fill these in before you send it.</b> "
                   f"{escape('. '.join(gaps))}.</p>")
    if not n:
        return "".join(out) + "<p>No cars have this sale as their Target Run Date.</p>"
    head = "".join(f"<th>{escape(label)}</th>" for _k, label, _kind, _w in COLUMNS)
    rows = "".join("<tr>" + "".join(f"<td>{escape(text(kind, r[k]))}</td>" for k, _l, kind, _w in COLUMNS) + "</tr>"
                   for r in reg.rows)
    return "".join(out) + f"<div class=tw><table><tr>{head}</tr>{rows}</table></div>"


def _day(s: str) -> date | None:
    try:
        return date.fromisoformat(s) if s else None
    except ValueError:
        return None


def register(app: Any, j: "Jimmy", need: Any) -> None:
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt, page

    @app.get(PATH, response_class=HTMLResponse)
    def register_get(req: Request, sale: str = "") -> str:
        snap, u = need(req)
        reg = build(j, snap, _day(sale))
        return adapt(j, page(f"{TITLE} {fmt_date(reg.sale)}", SUB, body(j, reg)), u, "/auction/register")

    @app.get(PATH + ".xlsx")
    def register_xlsx(req: Request, sale: str = "") -> Response:
        snap, u = need(req)
        reg = build(j, snap, _day(sale))
        j.db.log("register_list_downloaded", person=u.name, actor=u.name, sale=reg.sale.isoformat(), cars=len(reg.rows))
        return Response(xlsx(reg), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{reg.filename}"'})
