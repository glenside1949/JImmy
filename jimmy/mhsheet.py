"""Office > Manheim payments: a running spreadsheet of every Manheim payment and charge, by day (Marc, Dec 26: "I would
like to keep a running spreadsheet style of all of the manheim payments and charges by day in the platform", "I also
want that file to be searchable").

* Table mh_lines: every line of every Manheim Payment History, exactly as Manheim has it: payments to us, money we paid
  Manheim, and floor plan payments, with or without a car. Deal Jacket Closing (paymatch.py) keeps its own copy of the
  lines it matches to sales; this sheet doesn't depend on that matching, so a line is never missing because no car fit.
* Files overlap (each nightly email covers several days), and one check can have two equal charges with no invoice. So a
  line isn't skipped just because an equal one is in: a file that has it twice makes sure it's in twice, and loading the
  same days again adds nothing. The order the files come in doesn't matter.
* The report can list what a payment is made of (Item, Item Amount): the same payment is then on one line per item (price, sell
  fee ...), each with the payment's full amount. One payment number + invoice + car + amount is one payment, kept once.
* Filled by every upload of a Payment History (either upload page, this page, or the nightly email, mhlink.py), and once
  from the originals Jimmy kept before this page existed (backfill).
* Search looks at everything on a line: VIN, stock number, car, payment #, invoice #, type, location, title status, date
  (12/21) and amount. Several words must all match.

Manheim's sign: a credit is negative when it's money to us. Here money to us is a plain number, and a payment Manheim
took back is negative. "Floor plan" charges were paid by NextGear, not by us, so they have their own total.

Manheim's sale fees aren't lines on this report: the payment for a car already has them taken out.

Owners and Billing only (dealjacket.can_see). Nothing is written to Kintone. Works in read-only mode.
"""
from __future__ import annotations

import re
import threading
from collections import Counter
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, delete, insert, select, text

from .db import _row, metadata

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Snapshot

PATH = "/dashboard/manheim"
TITLE = "Manheim payments"
KEY_FILE = "mhsheet:file:"  # + dj_files id: "done", or how many times its original couldn't be read
KEY_ONCE = "mhsheet:once"  # payments kept once per item before Dec 31 have been cleaned up
TRIES = 5
MAX_LINES = 1000  # on the page at once, newest first, whole days; "Show all" has the rest
TEXT = {"number": 60, "type": 80, "invoice": 60, "invoice_date": 10, "location": 120, "vin": 32, "ymm": 200, "title_status": 60}
SAME = ("paid_date", "number", "invoice", "vin", "charge", "credit")  # what makes two lines the same one
_LOCK = threading.Lock()

mh_lines = Table(
    "mh_lines",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("paid_date", String(10), index=True),
    *(Column(k, String(n), index=k in ("number", "vin")) for k, n in TEXT.items()),
    Column("charge", Float),  # as on the report
    Column("credit", Float),  # as on the report: negative = paid to us
    Column("file_id", Integer),  # dj_files: the first file that had it
    Column("first_seen", DateTime(timezone=True)),
)


# ---- filling it ------------------------------------------------------------------------------------
def _rec(ln: dict) -> dict:
    # Excel can hand a number over as 111137822.0 where the CSV says 111137822
    return {"paid_date": ln["paid_date"], **{k: re.sub(r"^(\d+)\.0$", r"\1", str(ln.get(k) or ""))[:n] for k, n in TEXT.items()},
            "charge": round(ln["charge"] or 0, 2), "credit": round(ln["credit"] or 0, 2)}


def _same(r: dict) -> tuple:
    return tuple(r[k] for k in SAME)


def _one(r: dict) -> bool:
    """A line that can only be one payment: its number and invoice are on it. (A check's equal charges with no invoice are real.)"""
    return bool(r["number"] and r["invoice"])


def once(j: "Jimmy") -> int:
    """Takes out the extra copies of a payment that came in once per item (live Dec 31: $9.4 million "paid to us"). Runs once;
    the original files are kept."""
    if j.db.get(KEY_ONCE):
        return 0
    with _LOCK, j.db.engine.begin() as c:
        seen, extra = set(), []
        for r in c.execute(select(mh_lines).order_by(mh_lines.c.id)):
            d = _row(r)
            if _one(d) and _same(d) in seen:
                extra.append(d["id"])
            seen.add(_same(d))
        for i in range(0, len(extra), 500):
            c.execute(delete(mh_lines).where(mh_lines.c.id.in_(extra[i:i + 500])))
    j.db.put(KEY_ONCE, "done")
    if extra:
        j.db.log("manheim_sheet_copies_removed", lines=len(extra))
    return len(extra)


def load(j: "Jimmy", fid: int, lines: list[dict]) -> int:
    """Add the lines of one file (paymatch.parse_history) that aren't in yet. Returns how many were new."""
    recs = [_rec(ln) for ln in lines]
    if not recs:
        j.db.put(f"{KEY_FILE}{fid}", "done")
        return 0
    days = {r["paid_date"] for r in recs}
    with _LOCK, j.db.engine.begin() as c:  # one file at a time, here and in the hourly job: two at once would both add a line
        if j.db.engine.dialect.name == "postgresql":
            c.execute(text("LOCK TABLE mh_lines IN SHARE ROW EXCLUSIVE MODE"))
        have = Counter(_same(_row(r)) for r in c.execute(
            select(mh_lines).where(mh_lines.c.paid_date >= min(days), mh_lines.c.paid_date <= max(days))))
        new, seen = [], set()
        for r in recs:
            if _one(r) and _same(r) in seen:
                continue  # the same payment again, for its next item
            seen.add(_same(r))
            if have[_same(r)] > 0:
                have[_same(r)] -= 1  # this one is in; a second equal line on the file needs a second one in the table
            else:
                new.append({**r, "file_id": fid, "first_seen": j.now()})
        if new:
            c.execute(insert(mh_lines), new)
    j.db.put(f"{KEY_FILE}{fid}", "done")
    return len(new)


def backfill(j: "Jimmy") -> int:
    """Payment History files that came in before this page existed, or whose load was cut short, from the kept originals."""
    from . import paymatch
    from .dealjacket import dj_files as f
    once(j)
    with j.db.engine.begin() as c:
        fs = list(c.execute(select(f.c.id, f.c.file_key).where(f.c.source == "manheim").order_by(f.c.id)))
    state, n = j.db.get_prefix(KEY_FILE), 0
    for r in fs:
        was = state.get(f"{KEY_FILE}{r.id}") or "0"
        if was == "done" or int(was) >= TRIES:
            continue
        try:
            blob = j.photo_store.get(r.file_key)
            n += load(j, r.id, paymatch.parse_history(blob) if paymatch.kind_of(blob) == "history" else [])
        except Exception as e:  # noqa: BLE001  (one unreadable original must not stop the rest)
            j.db.put(f"{KEY_FILE}{r.id}", str(int(was) + 1))
            j.db.log("manheim_sheet_backfill_failed", file_id=r.id, error=repr(e)[:300])
    if n:
        j.db.log("manheim_sheet_backfilled", lines=n)
    return n


# ---- reading it ------------------------------------------------------------------------------------
def rows(j: "Jimmy", start: str = "", end: str = "") -> list[dict]:
    """Newest day first; inside a day, Manheim's own order."""
    q = select(mh_lines)
    if start:
        q = q.where(mh_lines.c.paid_date >= start)
    if end:
        q = q.where(mh_lines.c.paid_date <= end)
    with j.db.engine.begin() as c:
        out = [_row(r) for r in c.execute(q.order_by(mh_lines.c.paid_date.desc(), mh_lines.c.id))]
    for r in out:
        r["paid"] = round(-r["credit"], 2) + 0.0
        r["floor"] = bool(r["charge"]) and bool(re.search(r"floor|nextgear", r["type"] or "", re.I))
    return out


def totals(rs: list[dict]) -> dict:
    return {"lines": len(rs), "paid": round(sum(r["paid"] for r in rs), 2),
            "ours": round(sum(r["charge"] for r in rs if not r["floor"]), 2),
            "floor": round(sum(r["charge"] for r in rs if r["floor"]), 2)}


def _us(iso: str) -> str:
    try:
        d = date.fromisoformat(iso or "")
    except ValueError:
        return ""
    return f"{d.month}/{d.day}/{d.year}"


_DATE = re.compile(r"(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2}|\d{4}))?")
_AMOUNT = re.compile(r"-?\$?-?(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?")


def _hit(word: str, r: dict, line: str) -> bool:
    m = _DATE.fullmatch(word)
    if m:  # 12/2 is the 2nd, not the 21st too
        md = f"{int(m[1]):02d}-{int(m[2]):02d}"
        year = f"20{m[3][-2:]}-" if m[3] else ""
        return any((d or "").endswith(md) and (d or "").startswith(year) for d in (r["paid_date"], r["invoice_date"]))
    m = _AMOUNT.fullmatch(word)
    if m and any(ch in word for ch in "$,."):  # clearly money: that amount, to the cent if cents were typed
        want = float(m[1].replace(",", "") + (m[2] or ""))
        amts = [abs(x) for x in (r["charge"], r["credit"]) if x]
        return any(abs(a - want) < 0.005 or (not m[2] and int(a) == want) for a in amts)
    return word in line


def search(rs: list[dict], q: str, stocks: dict[str, str]) -> list[dict]:
    words = q.lower().split()
    if not words:
        return rs
    out = []
    for r in rs:
        line = " ".join(str(x) for x in (
            r["vin"], stocks.get(r["vin"], ""), r["ymm"], r["number"], r["invoice"], r["type"], r["location"], r["title_status"],
            r["paid_date"], *(f"{abs(x):.2f}" for x in (r["charge"], r["credit"]) if x))).lower()
        if all(_hit(w, r, line) for w in words):
            out.append(r)
    return out


# ---- the page --------------------------------------------------------------------------------------
CSS = """.mh .tiles{display:flex;gap:10px;flex-wrap:wrap;margin:12px 0}.mh .tile{background:#fff;border:1px solid #ddd;border-radius:10px;padding:10px 14px;min-width:150px}
.mh .tile b{display:block;font-size:22px;font-variant-numeric:tabular-nums}.mh .tile small{color:#5b626c}
.mh .find{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end}.mh .find label{display:grid;gap:4px;font-size:13px;font-weight:600;color:#3d434b}
.mh .find input,.mh .find select{font-size:16px;padding:9px;border:1px solid #c9cdd3;border-radius:8px;background:#fff;margin:0;width:auto;max-width:100%}
.mh .find .q{flex:1 1 280px}.mh .find .q input{width:100%;box-sizing:border-box}.mh .find button{margin:0}
.mh .quick{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0 0}.mh .quick a{display:inline-flex;align-items:center;min-height:38px;padding:0 14px;border-radius:20px;
background:#fff;border:1px solid #c9cdd3;color:#2b2f36;text-decoration:none;font-weight:600;font-size:14px}.mh .quick a.on{background:#33373d;border-color:#33373d;color:#fff}
.mh .tw{max-height:78vh;overflow:auto;border:1px solid #d5d9de;border-radius:8px;background:#fff}
.mh table{border-collapse:separate;border-spacing:0;width:100%;font-size:14px;margin:0}
.mh td,.mh th{padding:7px 9px;border-bottom:1px solid #e3e6ea;border-right:1px solid #eceef1;text-align:left;vertical-align:top;white-space:nowrap}
.mh thead th{position:sticky;top:0;z-index:2}
.mh table tbody tr.day th{position:static;background:#e6e9ed !important;color:#1f2328;font-size:14px;font-weight:700;text-transform:none;letter-spacing:0}.mh .num{text-align:right;font-variant-numeric:tabular-nums}
.mh td.car{white-space:normal;min-width:170px}.mh td.neg{color:#b3261e}.mh .fp{color:#5b626c}
.mh details{margin:14px 0}.mh summary{cursor:pointer;font-weight:700;min-height:28px}"""


def _money(x: float) -> str:
    from .dealjacket import _m
    return _m(x) or "$0.00"


def _span(j: "Jimmy") -> list[tuple[str, str, str]]:
    """(label, from, to) shortcuts."""
    t = j.today()
    mon, first = t - timedelta(days=t.weekday()), t.replace(day=1)
    last = first - timedelta(days=1)
    return [("Everything", "", ""), ("This week", mon.isoformat(), ""),
            ("Last week", (mon - timedelta(days=7)).isoformat(), (mon - timedelta(days=1)).isoformat()),
            ("This month", first.isoformat(), ""), ("Last month", last.replace(day=1).isoformat(), last.isoformat())]


def _iso(s: str) -> str:
    try:
        return date.fromisoformat(s).isoformat()
    except (ValueError, TypeError):
        return ""


def _cars(j: "Jimmy", snap: "Snapshot") -> tuple[dict[str, str], dict[str, str]]:
    """VIN -> stock number, VIN -> where its link goes (the car page, else its deal jacket)."""
    from . import carpage
    from . import dealjacket as D
    stock, link = {}, {}
    with j.db.engine.begin() as c:
        for r in c.execute(select(D.dj_sales.c.id, D.dj_sales.c.vin, D.dj_sales.c.stock).where(D.dj_sales.c.vin != "")
                           .order_by(D.dj_sales.c.id)):
            stock[r.vin], link[r.vin] = r.stock or "", f"/dashboard/dealjacket/{r.id}"
    for car in snap.cars:
        if v := D._vin(car.vin):
            stock[v], link[v] = car.stock or stock.get(v, ""), carpage.path(j.cfg, car)
    return stock, link


def _line_table(groups: list[tuple[str, list[dict]]], stock: dict[str, str], link: dict[str, str]) -> str:
    # a day's row is all <th>, so Export CSV leaves it out and the columns add up in Excel (listout.py)
    out = ("<div class=tw tabindex=0 role=region aria-label='Every line'><table><thead><tr><th>Date</th><th>Type</th><th>Stock</th><th>Vehicle</th><th>VIN</th>"
           "<th class=num>Paid to us</th><th class=num>Charges</th><th>Payment #</th><th>Invoice #</th><th>Invoice date</th>"
           "<th>Location</th><th>Title</th></tr></thead><tbody>")
    for day, rs in groups:
        t = totals(rs)
        try:
            name = f"{date.fromisoformat(day):%A} {_us(day)}"
        except ValueError:
            name = day
        out += (f"<tr class=day><th colspan=5>{name} · {len(rs)} line{'' if len(rs) == 1 else 's'}</th><th class=num>{_money(t['paid'])}</th>"
                f"<th class=num>{_money(round(t['ours'] + t['floor'], 2))}</th><th colspan=5>"
                + (f"{_money(t['floor'])} of the charges paid by NextGear" if t["floor"] else "") + "</th></tr>")
        for r in rs:
            v = r["vin"] or ""
            label = escape(stock.get(v) or v[-6:])
            car = f"<a href='{escape(link[v])}'><b>{label}</b></a>" if v in link else f"<b>{label}</b>"
            out += (f"<tr><td>{_us(day)}</td><td>{escape(r['type'] or '')}</td><td>{car if v else ''}</td>"
                    f"<td class=car>{escape(r['ymm'] or '')}</td><td>{escape(v)}</td>"
                    f"<td class='num{' neg' if r['paid'] < 0 else ''}'>{_money(r['paid']) if r['credit'] else ''}</td>"
                    f"<td class='num{' fp' if r['floor'] else ''}'>{_money(r['charge']) if r['charge'] else ''}</td>"
                    f"<td>{escape(r['number'] or '')}</td><td>{escape(r['invoice'] or '')}</td><td>{_us(r['invoice_date'])}</td>"
                    f"<td>{escape(r['location'] or '')}</td><td>{escape(r['title_status'] or '')}</td></tr>")
    return out + "</tbody></table></div>"


def _day_table(groups: list[tuple[str, list[dict]]], url: Any) -> str:
    out = ("<div class=tw tabindex=0 role=region aria-label='Day totals'><table><thead><tr><th>Date</th><th>Day</th><th class=num>Lines</th><th class=num>Paid to us</th>"
           "<th class=num>We paid Manheim</th><th class=num>NextGear paid Manheim</th></tr></thead><tbody>")
    for day, rs in groups:
        t = totals(rs)
        try:
            name = f"{date.fromisoformat(day):%A}"
        except ValueError:
            name = ""
        out += (f"<tr><td><a href='{url(view='', start=day, end=day)}'>{_us(day)}</a></td><td>{name}</td><td class=num>{t['lines']}</td>"
                + "".join(f"<td class=num>{_money(t[k]) if t[k] else ''}</td>" for k in ("paid", "ours", "floor")) + "</tr>")
    return out + "</tbody></table></div>"


def _files(j: "Jimmy") -> str:
    from .dealjacket import dj_files as f
    from .util import local
    with j.db.engine.begin() as c:
        fs = list(c.execute(select(f.c.id, f.c.ts, f.c.filename, f.c.lines, f.c.by).where(f.c.source == "manheim")
                            .where(f.c.id.in_(select(mh_lines.c.file_id))).order_by(f.c.id.desc()).limit(60)))
    if not fs:
        return ""
    return ("<details><summary>Files loaded</summary><p class=muted>Files whose lines are all on an earlier file aren't listed.</p><table><tr><th>Loaded</th><th>File</th>"
            "<th class=num>Lines</th><th>By</th></tr>" + "".join(
                f"<tr><td>{_us(local(j.cfg, r.ts).date().isoformat())}</td><td><a href='/dashboard/dealjacket/file/{r.id}'>"
                f"{escape(r.filename or 'file')}</a></td><td class=num>{r.lines or 0}</td><td>{escape(r.by or '')}</td></tr>" for r in fs)
            + "</table></details>")


def render_body(j: "Jimmy", snap: "Snapshot", flash: str = "", q: str = "", start: str = "", end: str = "", what: str = "",
                view: str = "", every: bool = False) -> str:
    backfill(j)
    q, start, end = " ".join(q.split())[:200], _iso(start), _iso(end)
    what, view = what if what in ("paid", "charges", "floor") else "", "days" if view == "days" else ""
    stock, link = _cars(j, snap)
    found = search(rows(j, start, end), q, stock)
    if what:
        found = [r for r in found if (r["credit"] if what == "paid" else r["floor"] if what == "floor" else r["charge"] and not r["floor"])]

    def url(**kw: str) -> str:
        now = {"q": q, "start": start, "end": end, "what": what, "view": view, **kw}
        return escape(PATH + ("?" + urlencode(x) if (x := {k: v for k, v in now.items() if v}) else ""))

    t = totals(found)
    by: dict[str, list[dict]] = {}
    for r in found:
        by.setdefault(r["paid_date"], []).append(r)
    groups = list(by.items())
    shown, n = [], 0
    for g in groups:  # whole days, so a day's total always matches its lines
        if not every and view != "days" and n and n + len(g[1]) > MAX_LINES:
            break
        shown.append(g)
        n += len(g[1])
    out = f"<style>{CSS}</style><div class=mh>" + (f"<p class=flash>{escape(flash)}</p>" if flash else "")
    out += ("<div class=card><form class=find method=get action=" + PATH + ">"
            f"<label class=q>Search<input type=search name=q value='{escape(q)}' placeholder='VIN, stock number, car, payment or invoice number, amount, 12/21'></label>"
            f"<label>From<input type=date name=start value='{start}'></label><label>To<input type=date name=end value='{end}'></label>"
            "<label>Show<select name=what>" + "".join(
                f"<option value='{k}'{' selected' if k == what else ''}>{v}</option>" for k, v in (
                    ("", "Payments and charges"), ("paid", "Paid to us"), ("charges", "We paid Manheim"), ("floor", "NextGear paid Manheim")))
            + f"</select></label>{'<input type=hidden name=view value=days>' if view else ''}<button>Search</button></form><div class=quick>"
            + "".join(f"<a href='{url(start=a, end=b)}'{' class=on aria-current=true' if (a, b) == (start, end) else ''}>{lab}</a>" for lab, a, b in _span(j))
            + (f"<a href='{PATH}'>Clear search</a>" if q or what else "") + "</div></div>")
    out += "<div class=tiles>" + "".join(f"<div class=tile>{a}<b>{b}</b><small>{c}</small></div>" for a, b, c in (
        ("Paid to us", _money(t["paid"]), "sale fees already taken out"),
        ("We paid Manheim", _money(t["ours"]), "checks and other charges"),
        ("NextGear paid Manheim", _money(t["floor"]), "floor plan, for cars we bought"),
        ("Lines", f"{t['lines']:,}", f"{len(groups)} day{'' if len(groups) == 1 else 's'}"
         + (f", {_us(groups[-1][0])} to {_us(groups[0][0])}" if groups else "")))) + "</div>"
    out += (f"<div class=quick style='margin:0 0 12px'><a href='{url(view='')}'{'' if view else ' class=on aria-current=true'}>Every line</a>"
            f"<a href='{url(view='days')}'{' class=on aria-current=true' if view else ''}>Day totals</a></div>")
    if not found:
        out += ("<div class=card><p>" + ("Nothing matches. Try fewer words or a wider range of dates." if q or start or end or what else
                                       "No Payment History is in yet. Upload one below; the nightly email from Manheim fills this in by itself.") + "</p></div>")
    else:
        out += _day_table(shown, url) if view else _line_table(shown, stock, link)
        if len(shown) < len(groups):
            more = url() + ("&amp;" if "?" in url() else "?") + "every=1"
            out += (f"<p><b>Showing the newest {n:,} of {t['lines']:,} lines.</b> <a href='{more}'>Show all</a> before you export or print, "
                    "or pick dates.</p>")
    out += ("<h2 id=add>Add files</h2><div class=card><form method=post action=" + PATH + "/upload enctype=multipart/form-data>"
            "<p><input type=file name=file multiple accept='.csv,.xlsx' aria-label='Payment History files'> <button>Upload</button></p>"
            "<p class=muted style='margin:0'>Manheim's Payment History, CSV or Excel, several at once, in any order. Days that overlap are only "
            "counted once. The payments also go to <a href='/dashboard/dealjacket'>Deal Jacket Closing</a>.</p></form>" + _files(j) + "</div>")
    return out + "</div>"


def upload(j: "Jimmy", snap: "Snapshot", by: str, files: list[tuple[str, bytes]]) -> str:
    """Payment History files dropped on this page. One short message, however many there are."""
    from . import dealjacket, paymatch
    backfill(j)
    before, good, again, bad, no = _count(j), 0, 0, [], []
    for name, blob in files:
        if len(blob) > dealjacket.MAX_BYTES or paymatch.kind_of(blob) != "history":
            bad.append(name)
            continue
        msg = paymatch.upload(j, snap, by, name, blob, "history")
        if "already uploaded" in msg:
            again += 1
        elif msg.endswith("Nothing changed."):  # paymatch.unsure: another account, or a layout Jimmy doesn't know
            no.append(re.sub(r"^.*?: ", "", msg)[:160] if len(files) == 1 else msg[:160])
        else:
            good += 1
    new = _count(j) - before
    out = [f"{good} file{'' if good == 1 else 's'} loaded, {new:,} new line{'' if new == 1 else 's'}."] if good else []
    if again:
        out.append(f"{again} already loaded, nothing counted twice.")
    if no:
        out.append(f"{len(no)} not loaded. {no[0]}")
    if bad:
        out.append(f"Not a Manheim Payment History, so not loaded: {', '.join(x[:40] for x in bad[:4])}"
                   + (f" and {len(bad) - 4} more" if len(bad) > 4 else "") + ".")
    return " ".join(out) or "Pick a file first."


def _count(j: "Jimmy") -> int:
    from sqlalchemy import func
    with j.db.engine.begin() as c:
        return c.execute(select(func.count()).select_from(mh_lines)).scalar() or 0


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, Response

    from . import dealjacket, training
    from .dashboard import adapt, page

    def who(req: Request) -> tuple["Snapshot", Any]:
        snap, u = need(req)
        if not (u.owner or dealjacket.can_see(j, u.person)):
            raise HTTPException(404)
        return snap, u

    @app.get(PATH, response_class=HTMLResponse)
    def mh_get(req: Request, msg: str = "", q: str = "", start: str = "", end: str = "", what: str = "", view: str = "",
               every: str = "") -> str:
        snap, u = who(req)
        return adapt(j, page(TITLE, "Glenside Auto Sales · every Manheim payment and charge, by day",
                             training.page_link("manheim") + render_body(j, snap, msg, q, start, end, what, view, bool(every))), u, "/manheim")

    @app.post(PATH + "/upload")
    async def mh_upload(req: Request) -> Response:
        snap, u = who(req)
        files = []
        for k, v in (await req.form()).multi_items():
            if k == "file" and hasattr(v, "read"):
                blob = await v.read()
                if blob:
                    files.append((v.filename or "file", blob))
        msg = upload(j, snap, u.name, files)
        edited(u, "manheim", {"action": "upload", "files": str(len(files))}, req)
        return go(PATH, msg)
