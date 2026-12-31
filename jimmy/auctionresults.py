"""The auction results email (Marc, Dec 22: "After the sale we want an email sent like this once all the data is in",
with his Kintone export of the 12 cars sold on 12/22).

One table of the cars that sold, laid out like Marc's spreadsheet: averages (Days, Total Recon, Estimates) and totals
(Estimated Profit, PAAR) on top, then his 24 columns in his order, by Run #. The same table goes out as an Excel file.

Where the numbers come from
* Purchase price, Total Recon, Estimates and Floor are the Cost review's (costreview.figures), the same as the auction
  sheet printed before the sale. Costs entered in Jimmy since Dec 18 aren't in Kintone, so Kintone's own Floor can be too
  low; when the two differ, the email names the car and both numbers.
* Estimated Profit = Sold Price - Floor.
* PAAR is Kintone's own field, never worked out here. (On Marc's 12 cars it is Sold Price - Purchase Price - $1,382.)
* Everything else is the Inventory field with the column's name.

When it goes out
* Every car that was on the run needs a result: sold (with a sold date, sold price and purchase price), pending, no-sale
  (Kintone's N/S date, or marked here), pulled, or moved to another sale. The 15-minute reports cron checks from noon on
  sale day and sends the moment nothing is missing.
* Cars nobody updates can't hold it forever: at 10 AM the day after the sale it goes out anyway, naming the cars still
  missing. If the rest comes in within a week, one last complete copy follows. Never more than those two.
* From 3 PM on sale day the missing cars are one item on the list of the owner who follows up pending and sold cars
  (carstatus.followers). No texts. The page has a No-sale button per car and one for all the rest; it is Jimmy's own
  mark and doesn't change Kintone.

It shows profit, so it's owners only: every owner on the People page (Marc, Dec 22), from the Tue 12/29 sale on. Owners can
change the list or turn it off in Settings > Auction sheet & Ask Jimmy.
Nothing here writes to Kintone.
"""
from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import select

from . import auction, auctionsheet, carstatus, salecal
from .auctionsheet import _cr, _date, _num, _words
from .models import IN_STOCK, PENDING, SOLD, Car, Snapshot
from .util import local

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person

TITLE = "Auction results"
PATH = "/dashboard/auction-results"
CHECK_HOUR = 12  # sale day: from noon, send once every car has a result
TASK_HOUR = 15  # sale day: from 3 PM, the missing cars are on the follow-up owner's list
LAST_HOUR = 10  # the day after: send with what's there
FINAL_DAYS = 7  # a complete copy may still follow an incomplete one this long after the sale
KEY_ON = "setting:auction_results:on"
FIRST_SALE = date(2026, 12, 29)  # no sale before this is ever emailed by itself
KEY_TO = "setting:auction_results:to"
KEY_RUN = "auction_results:run:"  # + sale: the car ids on the run, kept because a moved car leaves it
KEY_NS = "auction_results:nosale:"  # + sale: {car id: who marked it no-sale}
KEY_SENT = "auction_results:sent:"  # + sale: "partial" or "final"

# (key, heading in Marc's sheet, kind): "$" money, "n" number, "d" date, "" text
COLUMNS = [("days", "Days", "n"), ("vin", "VIN", ""), ("ptype", "PURCHASE TYPE", ""), ("date_paid", "Date We Paid", "d"),
           ("run_date", "RUN DATE", "d"), ("run", "Run #", "n"), ("source", "Source", ""), ("buyer", "Buyer", ""),
           ("model", "MODEL & TRIM", ""), ("stock", "Stock Number", ""), ("miles", "Miles", "n"),
           ("paid", "PURCHASE PRICE", "$"), ("recon", "Total Recon", "$"), ("estimates", "Estimates", "$"),
           ("principal", "Principal", "$"), ("floor", "Floor", "$"), ("sold_on", "Sold Date", "d"),
           ("sold", "Sold Price", "$"), ("sold_to", "Sold To", ""), ("cr", "CR", "n"), ("mmr", "MMR", "$"),
           ("ns", "N/S", "d"), ("profit", "Estimated Profit", "$"), ("paar", "PAAR", "$")]
AVERAGE = ("days", "recon", "estimates")
TOTAL = ("profit", "paar")
# read straight from the Inventory field with exactly this name
BY_LABEL = {"days": "Days", "ptype": "PURCHASE TYPE", "run_date": "RUN DATE", "sold": "Sold Price", "sold_to": "Sold To",
            "mmr": "MMR", "ns": "N/S", "paar": "PAAR", "kfloor": "Floor"}


def money(x: float | None) -> str:
    """Whole dollars, 50 cents rounding up the way Excel shows it, so the email and the file read the same."""
    if x is None:
        return ""
    n = int(abs(round(x, 2)) + 0.5)
    return f"-${n:,}" if x < 0 and n else f"${n:,}"


@dataclass
class Results:
    sale: date
    sold: list[dict[str, Any]]  # the table, values by column key
    pending: list[dict] = field(default_factory=list)  # {id, stock, car, why}
    unsold: list[dict] = field(default_factory=list)
    waiting: list[dict] = field(default_factory=list)
    floors: list[dict] = field(default_factory=list)  # Kintone's Floor is a different number
    not_found: list[str] = field(default_factory=list)  # columns with no Inventory field

    @property
    def on_run(self) -> int:
        return len(self.sold) + len(self.pending) + len(self.unsold) + sum(1 for w in self.waiting if not w["sold"])

    @property
    def complete(self) -> bool:
        return self.on_run > 0 and not self.waiting

    @property
    def title(self) -> str:
        return f"Auction results for {self.sale:%a %m/%d/%Y}"

    @property
    def filename(self) -> str:
        return f"{self.sale:%m-%d-%y} Auction Results.xlsx"

    def top(self, k: str) -> float | None:
        """The number above a column: an average or a total of the cars that have one."""
        vals = [r[k] for r in self.sold if r[k] is not None]
        if not vals:
            return None
        return round(sum(vals) / len(vals), 2) if k in AVERAGE else round(sum(vals), 2)


# ---- reading ---------------------------------------------------------------------------------
def last_sale(j: "Jimmy", today: date | None = None) -> date:
    """Today's sale on sale day, else the one before."""
    d = today or j.today()
    while not salecal.is_sale_day(d, j):
        d -= timedelta(days=1)
    return d


def _label_codes(j: "Jimmy", snap: Snapshot) -> dict[str, str]:
    codes, names = auctionsheet.all_codes(j, snap)
    out = {}
    for k, label in BY_LABEL.items():
        want = _words(label)
        out[k] = next((c for c in codes if _words(names.get(c, "")) == want), "") or \
            next((c for c in codes if _words(c) == want), "")
    return out


def _saved(j: "Jimmy", key: str) -> Any:
    try:
        return json.loads(j.db.get(key) or "null")
    except ValueError:
        return None


def keep_run(j: "Jimmy", snap: Snapshot, sale: date) -> None:
    """Remember who is on the run: a car moved to the next sale right after this one would vanish from it."""
    had = _saved(j, KEY_RUN + sale.isoformat()) or []
    ids = sorted(set(had) | {c.id for c in auction.cars_for(snap, sale)})
    if ids != had:
        j.db.put(KEY_RUN + sale.isoformat(), json.dumps(ids))


def _store(j: "Jimmy") -> Any:
    """The Kintone client under Jimmy's wrappers (see carstatus._store)."""
    k = j.k
    while k is not None and not hasattr(type(k), "sale_cars"):
        k = vars(k).get("inner") or vars(k).get("cars")
    return k


def _cars(j: "Jimmy", snap: Snapshot, sale: date) -> list[Car]:
    """Every car of this sale. Open cars come from the snapshot (it has dates kept only in Jimmy, and the steps)."""
    ids = _saved(j, KEY_RUN + sale.isoformat()) or []
    days = [sale] + [f for f, moved in salecal.moves(j).items() if moved == sale]
    live = {c.id: c for c in snap.cars}
    out = {c.id: live.get(c.id, c) for c in _store(j).sale_cars(days, sale, ids)}
    for c in auction.cars_for(snap, sale):
        out.setdefault(c.id, c)
    return list(out.values())


def _manheim(j: "Jimmy", sale: date) -> dict[str, float]:
    """VIN -> sale price in Manheim's Sales file for this day, to say what a car still missing went for."""
    from .salesreport import manheim_report as m
    with j.db.engine.begin() as c:
        return {r.vin: r.sale_price for r in c.execute(
            select(m.c.vin, m.c.sale_price).where(m.c.sale_ts.startswith(sale.isoformat()))) if r.sale_price}


def build(j: "Jimmy", snap: Snapshot, sale: date) -> Results:
    from . import costreview, pulled, titles
    cars = _cars(j, snap, sale)
    codes, by = auctionsheet.field_codes(j, snap), _label_codes(j, snap)
    # a sold car's costs work the same as an open one's: the Cost review only reads Kintone's boxes on open cars
    open_ = [replace(c, status=IN_STOCK) for c in cars]
    figs = costreview.figures(j, replace(snap, cars=open_), open_, codes)
    pulls, marks, manheim = pulled.by_car(j, sale), _saved(j, KEY_NS + sale.isoformat()) or {}, _manheim(j, sale)
    kept = set(_saved(j, KEY_RUN + sale.isoformat()) or [])
    following = next(d for i in range(1, 60) if salecal.is_sale_day(d := sale + timedelta(days=i), j))
    res = Results(sale, [], not_found=[BY_LABEL[k] for k in BY_LABEL if not by[k]])
    for c in cars:
        d, f = c.details or {}, figs[c.id]

        def val(k: str) -> str:
            code = by.get(k) or codes.get(k) or ""
            return str(d.get(code, "") or "").strip() if code else ""
        status = (c.status or IN_STOCK).strip().upper()
        price, ns, goes = _num(val("sold")), _date(val("ns")), salecal.effective(c.target_sale, j)
        ymm = " ".join(x for x in (c.year, c.make, c.model) if x)
        line = {"id": c.id, "stock": c.stock, "car": ymm, "vin": c.vin, "sold": status == SOLD, "why": ""}
        if status == SOLD and sale not in (goes, salecal.effective(_date(val("run_date")), j)) and c.id not in kept:
            continue  # sold that day some other way, never on this run
        if status in ("VOID", "VOIDED"):  # our purchase was undone: not ours, never a sale
            res.unsold.append({**line, "why": "Voided, our purchase was undone"})
        elif status == SOLD and c.sold_date and c.sold_date >= following:  # it didn't sell here: it's in that sale's results
            res.unsold.append({**line, "why": f"No-sale, sold {salecal.label(c.sold_date)}"})
        elif status == SOLD and c.sold_date and c.sold_date < sale:
            res.unsold.append({**line, "why": f"Sold {salecal.label(c.sold_date)}, before the sale"})
        elif status == SOLD:
            missing = [n for n, ok in (("sold date", c.sold_date), ("sold price", price), ("purchase price", f.paid)) if not ok]
            if missing:
                res.waiting.append({**line, "why": "Sold, missing the " + " and ".join(missing)})
            res.sold.append({
                "id": c.id, "days": _num(val("days")) if _num(val("days")) is not None else
                ((c.sold_date or sale) - c.purchase_date).days if c.purchase_date else None,
                "vin": c.vin, "ptype": val("ptype"), "date_paid": _date(val("date_paid")),
                "run_date": salecal.effective(_date(val("run_date")), j) or goes, "run": val("run"),
                "source": (c.source or "").upper(), "buyer": c.buyer or "", "model": (c.model or "").upper(), "stock": c.stock,
                "miles": c.miles, "paid": f.paid, "recon": f.cost, "estimates": f.est, "principal": _num(val("principal")),
                "floor": f.floor, "sold_on": c.sold_date, "sold": price, "sold_to": val("sold_to"), "cr": val("cr"),
                "mmr": _num(val("mmr")), "ns": ns,
                "profit": round(price - f.floor, 2) if price and f.floor is not None else None, "paar": _num(val("paar"))})
            k = _num(val("kfloor"))
            if k is not None and f.floor is not None and abs(k - f.floor) >= 1:
                res.floors.append({**line, "ours": f.floor, "kintone": k})
        elif status == PENDING:
            res.pending.append({**line, "why": f"Pending{f' at {money(price)}' if price else ''}"})
        elif ns and sale <= ns < sale + timedelta(days=6):
            res.unsold.append({**line, "why": "No-sale"})
        elif c.id in pulls:
            res.unsold.append({**line, "why": f"Pulled before the sale: {pulls[c.id]['reason']}"})
        elif goes != sale:
            res.unsold.append({**line, "why": f"No-sale, moved to {salecal.label(goes)}" if goes and goes > sale else "No longer on this run"})
        elif c.id in marks:
            res.unsold.append({**line, "why": f"No-sale (marked by {marks[c.id]})", "marked": True})
        else:
            said = manheim.get(titles._vin(c.vin))
            res.waiting.append({**line, "why": f"Manheim's file says it sold for {money(said)}. Kintone still says {status.title()}"
                                if said else f"Still {status.title()} in Kintone"})
    num = lambda r: (int(m.group()) if (m := re.match(r"\d+", str(r["run"]))) else -1, r["stock"])  # noqa: E731
    res.sold.sort(key=num)  # a car sold without a Run # is first, as in Marc's sheet
    for rows in (res.pending, res.unsold, res.waiting):
        rows.sort(key=lambda r: r["stock"])
    return res


# ---- the table, the email and the Excel file ---------------------------------------------------
def _cell(k: str, kind: str, v: Any) -> str:
    if v in (None, ""):
        return ""
    if kind == "$":
        return money(v)
    if kind == "d":
        return f"{v:%m/%d/%Y}"
    if k == "cr":
        return _cr(v)
    if k == "miles":
        return f"{v:,}"
    return f"{v:,.0f}" if isinstance(v, float) else str(v)


def summary(res: Results) -> str:
    n, days = len(res.sold), res.top("days")
    out = [f"{n} car{'s' if n != 1 else ''} sold"]
    if n:
        out += [f"Estimated Profit {money(res.top('profit')) or 'not in yet'}", f"PAAR {money(res.top('paar')) or 'not in yet'}"]
        if days is not None:
            out.append(f"{days:.0f} days on average")
    if res.pending:
        out.append(f"{len(res.pending)} pending")
    if res.unsold:
        out.append(f"{len(res.unsold)} not sold")
    if res.waiting:
        out.append(f"{len(res.waiting)} still missing a result")
    return " · ".join(out)


def html_table(res: Results) -> str:
    """Inline styles only, so it looks the same in every email app."""
    base = "border:1px solid #ccc;padding:3px 5px;font-size:11px;white-space:nowrap;text-align:"
    al = {k: "left" if kind in ("", "d") else "right" for k, _l, kind in COLUMNS}
    tops = []
    for k, _lbl, kind in COLUMNS:
        t = res.top(k) if k in AVERAGE + TOTAL else None
        text = "" if t is None else f"{t:.0f}" if kind != "$" else money(t)
        small = f"<br><span style='font-weight:400;color:#666'>{'average' if k in AVERAGE else 'total'}</span>" if text else ""
        tops.append(f"<td style='{base}{al[k]};background:#f6f8fa;font-weight:700'>{text}{small}</td>")
    out = [f"<tr>{''.join(tops)}</tr><tr>" + "".join(
        f"<th style='{base}{al[k]};background:#eef1f5'>{escape(lbl)}</th>" for k, lbl, _ in COLUMNS) + "</tr>"]
    for r in res.sold:
        tds = []
        for k, _lbl, kind in COLUMNS:
            red = ";color:#c62828" if k in TOTAL and (r[k] or 0) < 0 else ""
            tds.append(f"<td style='{base}{al[k]}{red}'>{escape(_cell(k, kind, r[k]))}</td>")
        out.append(f"<tr>{''.join(tds)}</tr>")
    return f"<table style='border-collapse:collapse;font-family:Arial,sans-serif'>{''.join(out)}</table>"


def _list(title: str, rows: list[dict], color: str = "#111") -> str:
    if not rows:
        return ""
    li = "".join(f"<li style='margin:2px 0'><b>{escape(r['stock'])}</b> {escape(r['car'])}: {escape(r['why'])}</li>" for r in rows)
    return (f"<p style='margin:14px 0 2px;font-size:14px'><b style='color:{color}'>{escape(title)} ({len(rows)})</b></p>"
            f"<ul style='margin:0;padding-left:20px;font-size:13px'>{li}</ul>")


def notes_html(res: Results, waiting: bool = True) -> str:
    diff = [{**r, "why": f"Floor {money(r['ours'])} here, {money(r['kintone'])} in Kintone"} for r in res.floors]
    return ((_list("Still missing a result", res.waiting, "#c62828") if waiting else "") + _list("Pending", res.pending)
            + _list("Not sold", res.unsold) + _list("Costs in Jimmy don't match Kintone", diff))


def xlsx(res: Results) -> bytes:
    """Marc's spreadsheet: averages and totals in row 1 (formulas, with their values saved so phones show them),
    headings in row 2, one car a row from row 3. The cars that didn't sell are on a second tab."""
    import xlsxwriter
    from xlsxwriter.utility import xl_col_to_name
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
    ws = wb.add_worksheet(f"{res.sale:%m-%d-%y} Results")
    usd = {"num_format": '"$"#,##0;[Red]-"$"#,##0'}
    fmt = {"$": wb.add_format(usd), "d": wb.add_format({"num_format": "mm/dd/yyyy", "align": "left", "indent": 1}), "n": wb.add_format({}),
           "": wb.add_format({"indent": 1})}
    top = {"$": wb.add_format({**usd, "bold": True}), "n": wb.add_format({"num_format": "0", "bold": True})}
    head = wb.add_format({"bold": True, "bg_color": "#EEF1F5", "bottom": 1})
    head_r = wb.add_format({"bold": True, "bg_color": "#EEF1F5", "bottom": 1, "align": "right"})
    last = len(res.sold) + 2
    for i, (k, lbl, kind) in enumerate(COLUMNS):
        ws.write_string(1, i, lbl, head if kind in ("", "d") else head_r)
        wide = len(lbl)
        for n, r in enumerate(res.sold, 2):
            v = r[k]
            if v in (None, ""):
                continue
            wide = max(wide, len(_cell(k, kind, v)))
            x = _num(v) if kind in ("$", "n") else None
            if kind == "d":
                ws.write_datetime(n, i, datetime(v.year, v.month, v.day), fmt["d"])
            elif x is not None:
                ws.write_number(n, i, x, fmt[kind])
            else:
                ws.write_string(n, i, str(v), fmt[""])
        t = res.top(k) if k in AVERAGE + TOTAL else None
        if t is not None:
            col = xl_col_to_name(i)
            ws.write_formula(0, i, f"={'AVERAGE' if k in AVERAGE else 'SUM'}({col}3:{col}{last})", top[kind], t)
        ws.set_column(i, i, min(wide + 3, 34))
    ws.freeze_panes(2, 0)
    if last > 2:
        ws.autofilter(1, 0, last - 1, len(COLUMNS) - 1)
    ws.ignore_errors({"number_stored_as_text": "A1:X500"})
    ws.set_landscape()
    ws.fit_to_pages(1, 0)
    rest = [("Missing a result", r) for r in res.waiting] + [("Pending", r) for r in res.pending] + [("Not sold", r) for r in res.unsold]
    if rest:
        w2 = wb.add_worksheet("Other cars")
        for i, (h, w) in enumerate((("Result", 18), ("Stock Number", 14), ("Car", 44), ("VIN", 21), ("Details", 60))):
            w2.write_string(0, i, h, head)
            w2.set_column(i, i, w)
        for n, (what, r) in enumerate(rest, 1):
            for i, v in enumerate((what, r["stock"], r["car"], r["vin"], r["why"])):
                w2.write_string(n, i, v or "")
        w2.ignore_errors({"number_stored_as_text": "A1:E500"})
    wb.close()
    return buf.getvalue()


# ---- who gets it, and sending --------------------------------------------------------------------
def is_on(j: "Jimmy") -> bool:
    return (j.db.get(KEY_ON) or "1") == "1"


def _too_old(j: "Jimmy", sale: date) -> bool:
    """A sale from before the email started, or before it was turned back on."""
    return sale.isoformat() < max(FIRST_SALE.isoformat(), j.db.get(KEY_ON + ":from") or "")


def _owners(j: "Jimmy", snap: Snapshot) -> list[str]:
    """Every owner on the People page with an email address (the owner emails in Render only when there is none)."""
    from . import roles
    got = [p.email for p in snap.team if p.email and p.contact_status != "Inactive"
           and (roles.has(j, p, "Owner") or (p.role or "").lower() == "owner")] or list(j.cfg.owner_emails or [])
    return list(dict.fromkeys(e.strip().lower() for e in got if e and e.strip()))


def recipients(j: "Jimmy", snap: Snapshot) -> list[str]:
    """Every owner (Marc, Dec 22), unless an owner saved another list."""
    saved = j.db.get(KEY_TO)
    return _owners(j, snap) if saved is None else [e for e in re.split(r"[,;\s]+", saved) if e]


def email(j: "Jimmy", res: Results) -> tuple[str, str, str]:
    """(subject, text, html)"""
    base = (j.cfg.public_base_url or "").rstrip("/")
    link = f"{base}{PATH}?sale={res.sale.isoformat()}" if base and "localhost" not in base else ""
    n = len(res.sold)
    subject = f"{res.title} ({n} sold" + (f", {len(res.waiting)} missing a result" if res.waiting else "") + ")"
    text = f"{res.title}\n\n{summary(res)}\n\nThe Excel file is attached.\n" + "".join(
        f"\n{r['stock']} {r['model']}: sold {money(r['sold'])}, floor {money(r['floor'])}, estimated profit {money(r['profit'])}"
        for r in res.sold) + (f"\n\nOpen it in Jimmy: {link}" if link else "") + "\n\nJimmy\nGlenside Auto Sales · Since 1949!"
    html = (f"<div style='font-family:Arial,sans-serif;font-size:14px'><p><b>{escape(res.title)}</b><br>{escape(summary(res))}</p>"
            "<p>The Excel file is attached" + (f", or <a href='{escape(link)}'>open it in Jimmy</a>" if link else "") + ".</p>"
            f"{html_table(res) if res.sold else ''}{notes_html(res)}"
            "<p style='color:#666'>Jimmy<br>Glenside Auto Sales · Since 1949!</p></div>")
    return subject, text, html


def send(j: "Jimmy", res: Results, to: list[str], by: str = "Jimmy") -> int:
    """Email it. Returns how many emails went out."""
    if j.cfg.read_only and not auctionsheet.read_only_ok(j):
        j.db.log("auction_results_skipped", sale=res.sale.isoformat(), reason="read-only mode")
        return 0
    subject, text, html = email(j, res)
    att = [{"Name": res.filename, "Content": xlsx(res),
            "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}]
    ob, n = auctionsheet._outbox(j), 0
    for e in to:
        try:
            if ob.send(person=e, channel="email", to=e, body=text, subject=subject, car_ids=[r["id"] for r in res.sold],
                       kind="auction_results", count_toward_cap=False, html=html, attachments=att):
                n += 1
        except Exception as x:  # noqa: BLE001
            j.db.log("auction_results_send_failed", to=e, error=repr(x)[:300])
    j.db.log("auction_results_sent", person=by, actor=by, sale=res.sale.isoformat(), sold=len(res.sold),
             waiting=len(res.waiting), to=to, sent=n)
    return n


def tick(j: "Jimmy") -> int:
    """Every 15 minutes (the reports cron) and after each hourly run."""
    if not is_on(j):
        return 0
    now = local(j.cfg, j.now())
    today = now.date()
    coming = auction.sale_for(j, today)
    if today in (coming, j.cutoff_for(coming)):
        keep_run(j, j.k.snapshot(), coming)
    sale = last_sale(j, today)
    if (today == sale and now.hour < CHECK_HOUR) or (today - sale).days > FINAL_DAYS:
        return 0
    key = KEY_SENT + sale.isoformat()
    was = j.db.get(key) or ""
    late = today > sale + timedelta(days=1) or (today > sale and now.hour >= LAST_HOUR)
    if was == "final" or _too_old(j, sale):
        return 0
    snap = j.k.snapshot()
    to = recipients(j, snap)
    if not to:
        return 0
    res = build(j, snap, sale)
    if not res.on_run or not (res.complete or (late and not was)):
        return 0
    j.db.put(key, "final" if res.complete else "partial")  # before sending, so an overlapping run can't send it twice
    n = send(j, res, to)
    if not n:
        j.db.put(key, was)  # nobody got it: the next run tries again
    return n


# ---- the follow-up owner's list ---------------------------------------------------------------------
def tasks(j: "Jimmy", snap: Snapshot, p: "Person") -> list:
    """One item while cars from the last sale have no result."""
    from . import roles, todo
    if not is_on(j) or not (roles.has(j, p, "Owner") or (p.role or "").lower() == "owner"):
        return []
    if p.name not in {x.name for x in carstatus.followers(j, snap)}:
        return []
    now = local(j.cfg, j.now())
    sale = last_sale(j, now.date())
    if (now.date() == sale and now.hour < TASK_HOUR) or (now.date() - sale).days > FINAL_DAYS \
            or j.db.get(KEY_SENT + sale.isoformat()) == "final" or _too_old(j, sale):
        return []
    try:
        n = len(build(j, snap, sale).waiting)
    except Exception as e:  # noqa: BLE001  (Kintone couldn't be read: the rest of the list still shows)
        j.db.log("auction_results_task_failed", error=repr(e)[:300])
        return []
    if not n:
        return []
    return [todo.Task("auctionresults:waiting", TITLE, f"{n} car{'s' if n != 1 else ''} from the {salecal.label(sale)} sale "
                      f"need{'s' if n == 1 else ''} a result", "Mark each one Sold, Pending or No-sale. The results email goes out "
                      "as soon as they're all in.", [("open", "Open the list")], href=f"{PATH}?sale={sale.isoformat()}")]


# ---- the page ------------------------------------------------------------------------------------------
def page_body(j: "Jimmy", snap: Snapshot, res: Results) -> str:
    q = f"?sale={res.sale.isoformat()}"
    was = j.db.get(KEY_SENT + res.sale.isoformat())
    to = ", ".join(recipients(j, snap)) or "nobody yet"
    state = ("The complete email went out." if was == "final" else
             "The email went out with cars missing. A complete copy follows once they're all in." if was else
             f"The automatic email starts with the {salecal.label(FIRST_SALE)} sale." if is_on(j) and res.sale < FIRST_SALE else
             f"Jimmy emails this to {to} once every car has a result, or at 10 AM the day after the sale with what's in." if is_on(j)
             else "The automatic email is off. Turn it on in Settings.")
    hid = f"<input type=hidden name=sale value='{res.sale.isoformat()}'>"
    before = last_sale(j, res.sale - timedelta(days=1))
    out = [f"<div class=card><p style='margin-top:0'><b>{escape(summary(res))}</b></p><p>{escape(state)} "
           "<a href='/dashboard/settings/reports#results'>Settings</a></p>"
           f"<p><a class=btn href='{PATH}.xlsx{q}'>Download the Excel file</a> &nbsp;<a href='{PATH}?sale={before.isoformat()}'>"
           f"Sale before: {salecal.label(before)}</a></p>"
           f"<form method=post action='{PATH}'>{hid}<button name=action value=send_me>Email this to me now</button></form></div>"]
    if res.waiting:
        rows = []
        for w in res.waiting:
            btn = "" if w["sold"] else (f"<form method=post action='{PATH}' style='margin:0'>{hid}<input type=hidden name=car value='{escape(w['id'])}'>"
                                        "<button name=action value=nosale>No-sale</button></form>")
            rows.append(f"<tr><td><b>{escape(w['stock'])}</b></td><td>{escape(w['car'])}</td><td>{escape(w['why'])}</td><td>{btn}</td></tr>")
        n = sum(1 for w in res.waiting if not w["sold"] and not w["why"].startswith("Manheim"))
        out.append(f"<div class=card><h3 style='margin-top:0'>Still missing a result ({len(res.waiting)})</h3>"
                   "<p class=muted>Sold or pending: set the Status on the car's page or in Kintone. Didn't sell: tap No-sale here. "
                   "That mark stays in Jimmy and doesn't change Kintone. Or <a href='/dashboard/auction/nosale?sale="
                   f"{res.sale.isoformat()}'>move them to the next sale</a>, which counts as a No-sale here too.</p>"
                   + (f"<form method=post action='{PATH}'>{hid}<button name=action value=nosale_rest>None of these {n} sold</button></form>" if n > 1 else "")
                   + f"<div class=tw><table><tr><th>Stock</th><th>Car</th><th>What's missing</th><th></th></tr>{''.join(rows)}</table></div></div>")
    out.append(f"<div class=tw style='overflow-x:auto'>{html_table(res)}</div>" if res.sold else "<p>No cars from this sale are marked sold yet.</p>")
    out.append(notes_html(res, waiting=False))
    if any(r.get("marked") for r in res.unsold):
        out.append(f"<form method=post action='{PATH}'>{hid}<button name=action value=undo>Undo the No-sale marks made here</button></form>")
    if res.not_found:
        out.append(f"<p class=muted>Not found in Kintone, so left blank: {escape(', '.join(res.not_found))}.</p>")
    return "".join(out)


def settings_card(j: "Jimmy", snap: Snapshot) -> str:
    return ("<div class=card id=results><h3 style='margin-top:0'>Auction results email</h3>"
            f"<p class=muted>After each sale: the cars that sold, with Floor, profit and PAAR, and the same table in Excel. "
            f"It goes out once every car on the run has a result, or at 10 AM the next day with what's in. <a href='{PATH}'>See the last sale</a>.</p>"
            f"<form method=post action='{PATH}'><label><input type=checkbox name=on value=1{' checked' if is_on(j) else ''}> "
            "Send it after each sale</label><p><b>Send to</b> (it shows profit) "
            f"<input name=to style='width:100%' value='{escape(', '.join(recipients(j, snap)), quote=True)}'></p>"
            "<button name=action value=settings>Save</button></form></div>")


def act(j: "Jimmy", snap: Snapshot, sale: date, form: dict[str, str], name: str, address: str) -> str:
    a = form.get("action", "")
    if a == "settings":
        emails = [e.lower() for e in re.split(r"[,;\s]+", form.get("to", "")) if e]
        bad = [e for e in emails if not auctionsheet.EMAIL_RE.match(e)]
        if bad:
            return f"Not saved: {', '.join(bad)} doesn't look like an email address."
        on = form.get("on") == "1"
        if on and not is_on(j):  # never email a sale from before it was turned on
            j.db.put(KEY_ON + ":from", j.today().isoformat())
        if j.db.get(KEY_TO) is not None or set(emails) != set(_owners(j, snap)):  # untouched: new owners join by themselves
            j.db.put(KEY_TO, ", ".join(dict.fromkeys(emails)))
        j.db.put(KEY_ON, "1" if on else "0")
        j.db.log("auction_results_settings", person=name, actor=name, on=on, to=emails)
        return f"Saved. The auction results email {'goes to ' + (', '.join(emails) or 'nobody') if on else 'is off'}."
    if a == "send_me":
        if not address:
            return "There's no email address for you on the Team tab."
        return f"Sent to {address}." if send(j, build(j, snap, sale), [address], name) else "Not sent. See the History log."
    key = KEY_NS + sale.isoformat()
    marks = _saved(j, key) or {}
    if a in ("nosale", "nosale_rest"):
        new = [w for w in build(j, snap, sale).waiting if not w["sold"] and
               (w["id"] == form.get("car") if a == "nosale" else not w["why"].startswith("Manheim"))]
        j.db.put(key, json.dumps({**marks, **{w["id"]: name for w in new}}))
        for w in new:
            j.db.log("auction_no_sale", car_id=w["id"], person=name, actor=name, sale=sale.isoformat())
        return f"Marked {len(new)} car{'s' if len(new) != 1 else ''} No-sale."
    if a == "undo":
        j.db.put(key, "{}")
        j.db.log("auction_no_sale_undone", person=name, actor=name, sale=sale.isoformat(), cars=sorted(marks))
        return "The No-sale marks are gone."
    return ""


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Reports > Auction results (Owners only: profit)."""
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt, page

    def day(s: str) -> date:
        try:
            return date.fromisoformat(s)
        except ValueError:
            return last_sale(j)

    @app.get(PATH, response_class=HTMLResponse)
    def ar_get(req: Request, sale: str = "", msg: str = "") -> str:
        snap, u = need(req, owner=True)
        try:
            res = build(j, snap, day(sale))
            body, title = page_body(j, snap, res), res.title
        except Exception as e:  # noqa: BLE001  (Kintone's own words, not a 500)
            j.db.log("auction_results_failed", error=repr(e)[:400])
            body, title = f"<p class=flash>Couldn't read the sold cars from Kintone: {escape(str(e)[:200])}</p>", TITLE
        flash = f"<p class=flash>{escape(msg)}</p>" if msg else ""
        return adapt(j, page(title, "Glenside Auto Sales · every car that sold, its Floor and its profit", flash + body), u,
                     "/auction-results")

    @app.get(PATH + ".xlsx")
    def ar_xlsx(req: Request, sale: str = "") -> Response:
        snap, _u = need(req, owner=True)
        res = build(j, snap, day(sale))
        return Response(xlsx(res), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{res.filename}"'})

    @app.post(PATH)
    async def ar_post(req: Request) -> Response:
        snap, u = need(req, owner=True)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "auction-results", form, req)
        sale = day(form.get("sale", ""))
        msg = act(j, snap, sale, form, u.name, u.email or u.person.email)
        return go("/dashboard/settings/reports" if form.get("action") == "settings" else f"{PATH}?sale={sale.isoformat()}", msg)
