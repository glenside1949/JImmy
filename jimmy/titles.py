"""Titles: every car in stock or sold, whether we have its title, and the ones about to cost us the sale (Marc,
Dec 21: "we also need a Titles Page that shows cars in stock and then sold and the title status ... editable in
list view ... buckets that show in stock with title, in stock without title, running (have a run date) with and
without title, then sold without title. Then 16 days after the sale is a critical alert bucket for cars without a
title because we will lose the sale due to arbitration in a few days. This permission is for our title girl").

Dashboard Office > Titles (/dashboard/titles). Owners, Admins and the Titles role (Settings > People). Someone with
only the Titles role signs in to this page and nothing else.

Buckets (a car is in exactly one):
  critical    sold, no title, CRITICAL_DAYS or more days since the sale
  sold_no     sold, no title, not critical yet (the row counts down to the day it turns critical)
  run_no / run_yes      not sold, has a Target Run Date
  stock_no / stock_yes  not sold, no run date
  sold_yes    sold, title in; kept RECENT_DAYS after the sale so a wrong tap can be put right
"With title" = Title Status YES or VALIDATED (or a Title Turned In date when the status is blank). NO, PROBLEM, BANK,
blank and anything else = without.

Where each value comes from, first one that has it:
  1. typed in Jimmy (title_edits, newest row per car and field). Purchase type, date floored and date we paid are
     shared with the car page's Purchase and floor plan card (car_money), so the two never disagree;
  2. Kintone, live: open cars from the snapshot, cars sold in the last SOLD_DAYS from RealKintone.sold_records;
  3. the Kintone title list uploaded here (title_cars), for cars Kintone can't give us live;
  4. Deal Jacket Closing's sales (dj_sales).
Edits live in Jimmy ONLY and are never written to Kintone, like every other money page; so it works in read-only
mode. When Kintone later changes a value someone typed over, the cell says what Kintone has now, with "use it".

Following each title (Marc, Dec 26, "Build it, 7 days"): Title Received -> Sent to NextGear and/or Title Turned In (= at
the auction, Kintone's own box). "Where it is" says the next stop and has a one-tap button that puts today's date in
(track()). Three views on top of the buckets, each one card on the Titles people's own lists:
  chase    no title, chase_days() (7) days after we bought the car, and nobody has set a Title Follow Up date. A follow up
           date takes it off until that day, when it's in "due"
  due      no title, and its Title Follow Up date is here
  presale  running in the next sale, and the title isn't at the auction. On the list presale_days() (2) working days before
Both numbers are on Settings > Auction sheet & Ask Jimmy. Any column sorts (Marc, Dec 26: "click on the column and sort by
days, source, purchase type, buyer").

Owed isn't typed: it's Deal Jacket Closing's number when the car is there, else Net Sold For - ETF or Check -
Floorplan Payoff - Unapplied Funds (the same sum as Kintone's Owed).
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, timedelta
from html import escape
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Integer, String, Table, Text, insert, select, update

from . import carmoney
from .db import _row, metadata
from .models import IN_STOCK

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Person, Snapshot

CRITICAL_DAYS = 16  # Marc, Dec 21
WARN_DAYS = 10  # amber countdown from here
SOLD_DAYS = 180  # how far back sold cars are read live from Kintone
RECENT_DAYS = 45  # sold cars with a title stay visible this long
MAX_NOTE = 8000
MAX_BYTES = 20 * 1024 * 1024
LAST = "titles_import:last"
KEY_CHASE, CHASE_DAYS = "setting:titles:chase_days", 7  # Marc, Dec 26
KEY_PRESALE, PRESALE_DAYS = "setting:titles:presale_days", 2  # working days before the sale
STATUSES = ["NO", "YES", "VALIDATED", "PROBLEM", "BANK"]
WITH = {"YES", "VALIDATED"}

title_edits = Table(
    "title_edits", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("vin", String(32), index=True),
    Column("field", String(32)),
    Column("value", Text),
    Column("base", Text),  # what Kintone had when it was typed, to notice when Kintone changes later
    Column("status", String(12)),  # active / reverted ("use Kintone's")
    Column("by", String(120)),
    Column("ts", DateTime(timezone=True)),
)

title_cars = Table(
    "title_cars", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("vin", String(32), unique=True, index=True),
    Column("stock", String(64)),
    Column("data", Text),  # JSON: field -> value, from the uploaded Kintone list
    Column("file", String(300)),
    Column("by", String(120)),
    Column("ts", DateTime(timezone=True)),
)

# key, label, kind (status / type / date / money / text / note), Kintone item (purchase.ITEMS), columns in the export
FIELDS: list[tuple[str, str, str, str, tuple[str, ...]]] = [
    ("title_status", "Title Status", "status", "title_status", ("title status",)),
    ("follow_up", "Title Follow Up", "date", "title_follow_up", ("title follow up",)),
    ("notes_bobbi", "Title Notes (Bobbi)", "note", "title_notes_bobbi", ("title notes bobbi", "title notes")),
    ("notes_diane", "Sold/Title Notes (Diane)", "note", "title_notes_diane", ("sold title notes diane", "sold title notes")),
    ("pa_number", "PA Title Number", "text", "pa_title_number", ("pa title number",)),
    ("received", "Title Received", "date", "", ("title received",)),
    ("sent_ng", "Sent to NextGear", "date", "", ()),
    ("turned_in", "Title Turned In", "date", "title_turned_in", ("title turned in",)),  # = it's at the auction
    ("sold_date", "Sold Date", "date", "sold_on", ("sold date", "sale date")),
    ("source", "Source", "text", "", ("source",)),
    ("buyer", "Buyer", "text", "", ("buyer",)),
    ("purchase_type", "Purchase Type", "type", "purchase_kind", ("purchase type",)),
    ("date_floored", "Date Floored", "date", "floored_date", ("date floored", "floored date")),
    ("date_paid", "Date We Paid", "date", "date_we_paid", ("date we paid",)),
    ("net_sold", "Net Sold For", "money", "net_sold", ("net sold for",)),
    ("etf", "ETF or Check", "money", "etf_check", ("etf or check",)),
    ("payoff", "Floorplan Payoff", "money", "floor_payoff", ("floorplan payoff", "floor plan payoff")),
    ("unapplied", "Unapplied Funds", "money", "unapplied", ("unapplied funds",)),
    ("model", "Model & Trim", "text", "", ("model trim", "model")),
]
KIND = {k: t for k, _, t, *_ in FIELDS}
LABEL = {k: lbl for k, lbl, *_ in FIELDS}
SHARED = ("purchase_type", "date_floored", "date_paid")  # the same boxes as the car page's card (carmoney.py)
MONEY = [k for k, t in KIND.items() if t == "money"]
OTHER_COLS = {"vin": ("vin",), "stock": ("stock number", "stock"), "year": ("year",), "make": ("make",)}

BUCKETS: list[tuple[str, str, str]] = [
    ("critical", "CRITICAL: sold, no title", f"{CRITICAL_DAYS}+ days since the sale. We can lose the sale to arbitration"),
    ("sold_no", "Sold without title", f"Under {CRITICAL_DAYS} days since the sale"),
    ("run_no", "Running without title", "Has a run date"),
    ("stock_no", "In stock without title", "No run date yet"),
    ("run_yes", "Running with title", "Has a run date"),
    ("stock_yes", "In stock with title", "No run date yet"),
    ("sold_yes", "Sold with title", f"Sold in the last {RECENT_DAYS} days"),
]
BNAME = {k: n for k, n, _ in BUCKETS}
DUE, CHASE, PRESALE = "due", "chase", "presale"  # not buckets: what to work today (these cars are in a bucket too)
VNAME = {PRESALE: "Next sale: title not at the auction", CHASE: "No title yet: chase it", DUE: "Title follow ups due"}
STAMPS = ("received", "sent_ng", "turned_in")  # any of these dates means we have (or had) the title


# ---- who -------------------------------------------------------------------------------------------
def handles(j: "Jimmy", p: Any) -> bool:
    from . import roles
    return roles.has(j, p, "Titles")


def can_see(j: "Jimmy", p: Any) -> bool:
    from . import roles
    return p is not None and any(roles.has(j, p, r) for r in ("Titles", "Owner", "Admin"))


can_edit = can_see


def handlers(j: "Jimmy", snap: "Snapshot") -> list["Person"]:
    return [p for p in snap.team if handles(j, p)]


# ---- days ------------------------------------------------------------------------------------------------
def _setting(j: "Jimmy", key: str, default: int) -> int:
    v = str(j.db.get(key) or "")
    return int(v) if v.isdigit() else default


def chase_days(j: "Jimmy") -> int:
    return _setting(j, KEY_CHASE, CHASE_DAYS)


def presale_days(j: "Jimmy") -> int:
    return _setting(j, KEY_PRESALE, PRESALE_DAYS)


def next_sale(j: "Jimmy") -> date:
    """Today on a sale day, else the next one, holiday moves included."""
    from . import salecal
    d = j.today()
    while not salecal.is_sale_day(d, j):
        d += timedelta(days=1)
    return d


def presale_from(j: "Jimmy", sale: date) -> date:
    """The first day the pre-sale card shows: working days before the sale, so a Tuesday sale starts on Friday."""
    d, left = sale, presale_days(j)
    while left:
        d -= timedelta(days=1)
        left -= d.weekday() < 5
    return d


# ---- values ------------------------------------------------------------------------------------------
def _vin(s: Any) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(s or "")).upper()


def tidy(s: Any) -> str:
    """Kintone's notes run together with spaces ("...TITLE.      12/2 - EMAILED"): one dated entry per line."""
    s = str(s or "").replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]{2,}(?=\d{1,2}/\d{1,2}\b)", "\n", s)
    return "\n".join(x.rstrip() for x in s.split("\n")).strip()


def norm_value(k: str, v: Any) -> str:
    """One text form per value, so the same thing typed two ways is the same: dates ISO, money 1234.50."""
    if v is None or v == "":
        return ""
    kind = KIND[k]
    if kind == "date":
        d = carmoney._day(v)
        return d.isoformat() if d else ""
    if kind == "money":
        x = carmoney._num(v)
        return "" if x is None else f"{x:.2f}"
    if kind == "status":
        return " ".join(str(v).split()).upper()[:60]
    if kind == "type":
        return carmoney.kind_of(v) or " ".join(str(v).split())[:40]
    if kind == "note":
        return tidy(v)[:MAX_NOTE]
    return " ".join(str(v).split())[:200]


def clean(k: str, raw: str) -> str:
    """What someone typed, checked. Raises ValueError with what to fix."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    if KIND[k] == "note" and len(raw) > MAX_NOTE:
        raise ValueError(f"That note is over {MAX_NOTE:,} characters. Shorten it first")
    v = norm_value(k, raw)
    if KIND[k] == "date" and not v:
        raise ValueError(f"{LABEL[k]} must be a date, like 12/18/2026")
    if KIND[k] == "money" and not v:
        raise ValueError(f"{LABEL[k]} must be a dollar amount, like 5160 or 5,160.00")
    if KIND[k] == "type" and v not in (carmoney.CASH, carmoney.FLOOR):
        raise ValueError("Purchase Type must be Cash or Floorplan")
    return v


def with_title(status: str, turned_in: str) -> bool:
    return status in WITH or (not status and bool(turned_in))


# ---- reading --------------------------------------------------------------------------------------------
def edits(j: "Jimmy") -> dict[tuple[str, str], dict]:
    with j.db.engine.begin() as c:
        rows = [_row(r) for r in c.execute(select(title_edits).order_by(title_edits.c.id))]
    out = {(r["vin"], r["field"]): r for r in rows}
    return {k: r for k, r in out.items() if r["status"] == "active"}


def typed_status(j: "Jimmy") -> dict[str, str]:
    """VIN -> the Title Status typed here. The auction sheet and Cost review show it in place of Kintone's."""
    return {vin: r["value"] or "" for (vin, k), r in edits(j).items() if k == "title_status"}


def _shared(j: "Jimmy") -> dict[tuple[str, str], dict]:
    """The Purchase and floor plan card's typed values, all cars at once: (car id, field) -> newest row."""
    t = carmoney.car_money
    with j.db.engine.begin() as c:
        rows = [_row(r) for r in c.execute(select(t).where(t.c.field.in_(SHARED)).order_by(t.c.id))]
    out = {(r["car_id"], r["field"]): r for r in rows}
    return {k: r for k, r in out.items() if r["value"]}


def _imported(j: "Jimmy") -> dict[str, dict]:
    with j.db.engine.begin() as c:
        return {r.vin: json.loads(r.data or "{}") for r in c.execute(select(title_cars))}


def _sold_live(j: "Jimmy") -> tuple[list[dict], str]:
    """(cars sold lately, from Kintone; why it couldn't be read)."""
    raw = getattr(j, "kintone_raw", None)
    if raw is None or not hasattr(raw, "sold_records"):
        return [], ""
    try:
        return raw.sold_records(j.today() - timedelta(days=SOLD_DAYS)), ""
    except Exception as e:  # noqa: BLE001  (Kintone down or a field renamed: the rest of the page still works)
        return [], f"{e.__class__.__name__}: {e}"[:300]


def _from_purchase(p: dict) -> dict[str, str]:
    return {k: norm_value(k, p.get(item)) for k, _, _, item, _ in FIELDS if item and p.get(item)}


def _dj(j: "Jimmy") -> dict[str, dict]:
    """VIN -> its newest sale on Deal Jacket Closing that still stands."""
    from . import dealjacket
    out: dict[str, dict] = {}
    for s in sorted(dealjacket.sales(j), key=lambda s: s["sold_date"] or ""):
        if s["status"] in ("open", "closed") and _vin(s["vin"]):
            out[_vin(s["vin"])] = s
    return out


def rows(j: "Jimmy", snap: "Snapshot") -> tuple[list[dict], str]:
    """Every car with its values, bucket and days since the sale. Second value: why sold cars couldn't be read
    from Kintone, or ''."""
    from . import pulled, salecal, statements
    base: dict[str, dict] = {}
    today = j.today()

    def car(vin: str) -> dict:
        return base.setdefault(vin, {"vin": vin, "car_id": "", "stock": "", "year": "", "make": "", "kstatus": "",
                                     "run": None, "car": None, "purchase_date": None, "base": {}})

    def fill(r: dict, vals: dict[str, str], **ident: Any) -> None:
        for k, v in vals.items():
            if v and not r["base"].get(k):
                r["base"][k] = v
        for k, v in ident.items():
            if v and not r[k]:
                r[k] = v

    sale, now_sale = next_sale(j), pulled.current_sale(j)
    pulls = {**(pulled.by_car(j, sale) if sale != now_sale else {}), **pulled.by_car(j, now_sale)}
    chase_after = chase_days(j)
    for c in snap.cars:
        vin = _vin(c.vin)
        if not vin:
            continue
        r = car(vin)
        run = salecal.effective(c.target_sale, j)
        if c.id in pulls and run and run.isoformat() == pulls[c.id]["sale"]:
            run = None  # taken off that run, no new date yet
        vals = {**_from_purchase(c.purchase or {}), "model": norm_value("model", c.model),
                "source": norm_value("source", c.source), "buyer": norm_value("buyer", c.buyer)}
        if c.sold_date:
            vals["sold_date"] = c.sold_date.isoformat()
        fill(r, vals, car_id=c.id, stock=c.stock, year=c.year, make=c.make, kstatus=c.status or IN_STOCK, run=run, car=c,
             purchase_date=c.purchase_date)
    live, problem = _sold_live(j)
    for s in sorted(live, key=lambda s: s["sold_date"], reverse=True):  # sold twice: its newest sale
        vin = _vin(s["vin"])
        if not vin or vin in base:
            continue  # bought again and open: the open record is the car now
        fill(car(vin), {**_from_purchase(s["purchase"]), "sold_date": s["sold_date"], "model": norm_value("model", s["model"]),
                        "source": norm_value("source", s["source"]), "buyer": norm_value("buyer", s.get("buyer"))},
             car_id=s["car_id"], stock=s["stock"], year=s["year"], make=s["make"], kstatus="SOLD")
    imp = _imported(j)
    for vin, d in imp.items():
        r = car(vin)
        fill(r, {k: d.get(k, "") for k in KIND}, stock=d.get("stock"), year=d.get("year"), make=d.get("make"))
    deals = _dj(j)
    for vin, s in deals.items():
        if (vin not in base and s["status"] == "closed" and s["origin"] in ("manheim", "sold")
                and (s["sold_date"] or "9") < (today - timedelta(days=RECENT_DAYS)).isoformat()):
            continue  # an old sale Manheim paid in full, not in Kintone's cars or lists: no title to chase
        r = car(vin)
        if r["kstatus"] == IN_STOCK:
            continue  # Kintone has it back in stock (or not marked sold yet): Kintone decides
        fill(r, {"sold_date": norm_value("sold_date", s["sold_date"]), "turned_in": norm_value("turned_in", s["title_in"]),
                 "title_status": norm_value("title_status", s.get("title_status")), "source": norm_value("source", s["source"]),
                 "buyer": norm_value("buyer", s["buyer"]), "purchase_type": norm_value("purchase_type", s["purchase_type"]), "notes_diane": norm_value("notes_diane", s["notes"]),
                 "net_sold": norm_value("net_sold", s["expected"]), "unapplied": norm_value("unapplied", s["unapplied"])},
             car_id=s["car_id"], stock=s["stock"])
        if not r["base"].get("model"):
            r["base"]["model"] = norm_value("model", s["ymm"])
    from . import carstatus
    for vin in carstatus.voided(j):  # our purchase was undone: no title to chase, and never a sale
        if vin in base and base[vin]["car"] is None:
            del base[vin]
    ng = {_vin(u["vin"]): u for u in statements.current_units(j)}
    mine, shared = edits(j), _shared(j)
    out = []
    for vin, r in base.items():
        b = r["base"]
        if vin in ng:
            b.setdefault("date_floored", norm_value("date_floored", ng[vin].get("flooring_date")))
            b.setdefault("purchase_type", carmoney.FLOOR)
        vals, who, kin = {}, {}, {}
        for k in KIND:
            v = b.get(k, "")
            if k in SHARED and r["car_id"]:
                e = shared.get((r["car_id"], k))
                if e:
                    v, who[k] = norm_value(k, e["value"]), e
            if k not in who and (vin, k) in mine:
                e = mine[(vin, k)]
                v, who[k] = e["value"] or "", e
                if b.get(k, "") != (e["base"] or "") and b.get(k, "") != v:
                    kin[k] = b.get(k, "")
            vals[k] = v
        # In Kintone's open cars as IN STOCK: an old Sold Date there is from a sale that was undone. A Sold Date typed
        # here still counts, for a car Kintone hasn't been told about yet.
        if r["kstatus"] == IN_STOCK and "sold_date" not in who:
            vals["sold_date"] = ""
        sold_on = carmoney._day(vals["sold_date"])
        r["sold"] = bool(sold_on) or r["kstatus"] not in ("", IN_STOCK) or (not r["kstatus"])
        r["days"] = (today - sold_on).days if sold_on else None
        r["has"] = with_title(vals["title_status"], vals["turned_in"])
        r["vals"], r["who"], r["kin"] = vals, who, kin
        deal = deals.get(vin) if r["sold"] else None
        r["deal"] = deal
        r["owed"] = deal["owed"] if deal else _owed(vals)
        r["bucket"] = _bucket(r)
        follow = carmoney._day(vals["follow_up"])
        r["due"] = bool(follow and follow <= today and not r["has"])
        paid = [d for d in (carmoney._day(vals[k]) for k in ("date_paid", "date_floored")) if d]
        bought = r["purchase_date"] or (min(paid) if paid else None)
        r["owned"] = (today - bought).days if bought else None
        # no purchase date = we can't count, so it shows rather than being missed
        r["chase"] = (not r["has"] and not follow and r["bucket"] != "critical"
                      and (r["sold"] or r["owned"] is None or r["owned"] >= chase_after))
        r["presale"] = not r["sold"] and r["run"] == sale and not (r["has"] and vals["turned_in"])
        out.append(r)
    from . import automail
    fixing = {x["vin"] for x in automail.titles_to_fix(j, out)}  # they have their own card, with NextGear's deadline
    for r in out:
        r["chase"] = r["chase"] and r["vin"] not in fixing
    return out, problem


def _owed(v: dict[str, str]) -> float | None:
    if not v["net_sold"]:
        return None
    return round(float(v["net_sold"]) - sum(float(v[k] or 0) for k in ("etf", "payoff", "unapplied")), 2)


def _bucket(r: dict) -> str:
    if r["sold"]:
        if r["has"]:
            return "sold_yes" if r["days"] is None or r["days"] <= RECENT_DAYS else ""
        return "critical" if r["days"] is not None and r["days"] >= CRITICAL_DAYS else "sold_no"
    return ("run" if r["run"] else "stock") + ("_yes" if r["has"] else "_no")


def counts(rs: list[dict]) -> dict[str, int]:
    out = {k: 0 for k in BNAME}
    for r in rs:
        if r["bucket"]:
            out[r["bucket"]] += 1
    for v in VNAME:
        out[v] = sum(1 for r in rs if r[v])
    return out


def track(r: dict) -> tuple[str, list[tuple[str, str]]]:
    """Where the title is and what's next, and the one-tap buttons: (date box to fill with today, button)."""
    v = r["vals"]
    there = ("turned_in", "At the auction")
    if not r["has"]:
        if v["title_status"] == "PROBLEM":
            return "Problem with the title: fix it", []
        return ("At the bank" if v["title_status"] == "BANK" else "We don't have it"), [("received", "Got it")]
    if v["turned_in"]:
        return f"At the auction since {_d(v['turned_in'])}", []
    if v["sent_ng"]:
        return f"At NextGear since {_d(v['sent_ng'])}", [there]
    if v["purchase_type"] == carmoney.FLOOR and not r["sold"]:
        return "We have it. Next: NextGear", [("sent_ng", "Sent to NextGear"), there]
    return "We have it. Next: the auction", [there]


def _order(r: dict) -> tuple:
    if r["sold"]:  # oldest sale first; no sale date on top, it can't count down
        return (0, -(r["days"] if r["days"] is not None else 10 ** 6), r["stock"])
    return (1, r["run"] or r["purchase_date"] or date.max, r["stock"])


# ---- saving ----------------------------------------------------------------------------------------------
def save_cell(j: "Jimmy", snap: "Snapshot", p: Any, form: dict[str, str]) -> dict:
    """One cell from the list: {ok, msg, ...the row's new cells}. `was` is what the person saw; if someone else
    changed it since, nothing is saved over them."""
    vin, k = _vin(form.get("vin")), form.get("field", "")
    if not can_edit(j, p):
        return {"ok": False, "msg": "Only owners and the Titles role can change titles."}
    if k not in KIND:
        return {"ok": False, "msg": "That box can't be changed here."}
    rs, _ = rows(j, snap)
    r = next((x for x in rs if x["vin"] == vin), None)
    if r is None:
        return {"ok": False, "msg": "That car isn't on Titles any more. Reload the page."}
    cur = r["vals"][k]
    revert = form.get("action") == "kintone"
    if not revert:
        try:
            v = clean(k, form.get("value", ""))
        except ValueError as e:
            return {"ok": False, "msg": f"Not saved: {e}."}
        if norm_value(k, form.get("was", "")) != cur:
            by = (r["who"].get(k) or {}).get("by") or "Kintone"
            return {"ok": False, "msg": f"Not saved: {by} changed this while you had it open. It now says: "
                                        f"{_plain(k, cur) or 'blank'}. Copy what you typed, then reload the page."}
        if k in STAMPS and v > j.today().isoformat():
            return {"ok": False, "msg": f"Not saved: {LABEL[k]} can't be a day that hasn't come yet."}
        if v == cur:
            return {"ok": True, "msg": "Nothing changed.", **_answer(j, r, rs)}
    was = r["bucket"]
    changed: dict[str, str | None] = {k: None if revert else v}
    if not revert and k in STAMPS and v and r["vals"]["title_status"] in ("", "NO", "BANK"):
        changed["title_status"] = "YES"  # it can't be here, sent or turned in if we don't have it
    if not revert and k == "title_status" and v in WITH and not r["has"] and not any(r["vals"][x] for x in STAMPS):
        changed["received"] = j.today().isoformat()
    for f, val in changed.items():
        _store(j, r, f, val, p.name)
    _tell_deal_jacket(j, r, changed)
    j.db.log("title_edit", car_id=r["car_id"] or None, person=p.name, actor=p.name, stock=r["stock"], vin=vin,
             fields=sorted(changed), back_to_kintone=revert,
             **({"title_status": changed["title_status"]} if changed.get("title_status") is not None else {}))
    rs, _ = rows(j, snap)
    r = next(x for x in rs if x["vin"] == vin)
    msg = "Back to Kintone's." if revert else "Saved."
    if k in STAMPS and len(changed) > 1:
        msg = "Saved. Title Status is now YES too."
    elif len(changed) > 1:
        msg = "Saved. Title Received is today; change it if the title came earlier."
    elif k in STAMPS and changed[k] and not r["has"]:
        msg = f"Saved. Title Status still says {r['vals']['title_status']}; change it when that's settled."
    if r["bucket"] != was:
        msg += f" Moved to {BNAME.get(r['bucket'], 'done (sold a while ago, title in)')}."
    return {"ok": True, "msg": msg, "moved": r["bucket"] != was, **_answer(j, r, rs)}


def _store(j: "Jimmy", r: dict, k: str, v: str | None, by: str) -> None:
    if k in SHARED and r["car_id"]:
        carmoney.save(j, SimpleNamespace(id=r["car_id"]), by, {k: v or ""})
        return
    with j.db.engine.begin() as c:
        c.execute(insert(title_edits).values(vin=r["vin"], field=k, value=v or "", base=r["base"].get(k, ""),
                                             status="reverted" if v is None else "active", by=by, ts=j.now()))


def _tell_deal_jacket(j: "Jimmy", r: dict, changed: dict[str, str | None]) -> None:
    """Deal Jacket Closing shows the title too: keep its copy the same."""
    from .dealjacket import dj_sales
    if not r["deal"]:
        return
    vals = {}
    if changed.get("turned_in") is not None:
        vals["title_in"] = changed["turned_in"]
    if changed.get("title_status") is not None and "title_status" in dj_sales.c:
        vals["title_status"] = changed["title_status"]
    if vals:
        with j.db.engine.begin() as c:
            c.execute(update(dj_sales).where(dj_sales.c.id == r["deal"]["id"]).values(**vals, updated=j.now()))


# ---- the Kintone list -------------------------------------------------------------------------------------
def import_csv(j: "Jimmy", by: str, filename: str, blob: bytes) -> str:
    """Kintone's Inventory export with the title columns. Uploading again updates those cars; nothing typed here is
    overwritten."""
    from .dealjacket import _norm, _text
    data = list(csv.reader(io.StringIO(_text(blob))))
    names = [_norm(h) for h in data[0]] if data else []
    cols = {k: next((names.index(o) for o in opts if o in names), None)
            for k, opts in [*((f[0], f[4]) for f in FIELDS), *OTHER_COLS.items()]}
    if cols["vin"] is None or cols["title_status"] is None:
        return f"{filename}: this needs Kintone's VIN and Title Status columns. Nothing was changed."
    seen: dict[str, dict] = {}
    skipped = 0
    for line in data[1:]:
        got = {k: (line[i].strip() if i is not None and i < len(line) else "") for k, i in cols.items()}
        vin = _vin(got["vin"])
        if len(vin) < 11:
            skipped += any(x.strip() for x in line)
            continue
        seen[vin] = {**{k: norm_value(k, got[k]) for k in KIND}, "stock": got["stock"][:64], "year": got["year"][:8],
                     "make": got["make"][:60]}
    now, added = j.now(), 0
    with j.db.engine.begin() as c:
        have = {v for (v,) in c.execute(select(title_cars.c.vin))}
        for vin, d in seen.items():
            vals = {"stock": d["stock"], "data": json.dumps(d), "file": filename[:300], "by": by, "ts": now}
            if vin in have:
                c.execute(update(title_cars).where(title_cars.c.vin == vin).values(**vals))
            else:
                c.execute(insert(title_cars).values(vin=vin, **vals))
                added += 1
    j.db.put(LAST, json.dumps({"file": filename, "by": by, "on": now.isoformat(), "cars": len(seen)}))
    j.db.log("titles_import", person=by, actor=by, filename=filename, cars=len(seen), added=added, skipped=skipped)
    return (f"{filename}: {len(seen)} cars read, {added} new to Titles."
            + (f" {skipped} rows had no VIN and were skipped." if skipped else ""))


# ---- the list on a person's page ----------------------------------------------------------------------------
def tasks(j: "Jimmy", snap: "Snapshot", p: "Person") -> list:
    """One card per kind of work, never one per car: sold cars gone critical, titles NextGear sent back, the next sale's
    titles that aren't at the auction, cars still without a title, and Title Follow Up dates that are here. On the Titles
    people's lists; with nobody in that role all but the follow ups go to the escalation owner."""
    hs = handlers(j, snap)
    mine = p.name in {x.name for x in hs}
    if not mine and (hs or p.name != j.cfg.escalation_owner):
        return []
    from . import todo
    rs = sorted(rows(j, snap)[0], key=_order)

    def few(xs: list[str]) -> str:
        return ", ".join(xs[:5]) + (f" and {len(xs) - 5} more" if len(xs) > 5 else "")
    out = []
    crit = [r for r in rs if r["bucket"] == "critical"]
    if crit:
        n = len(crit)
        out.append(todo.Task("titles:critical", "Titles", f"{n} sold car{'s' if n != 1 else ''} still without a title",
                             f"{CRITICAL_DAYS}+ days since the sale: the buyer can arbitrate and we lose the sale. "
                             + few([f"{r['stock']} ({r['days']} days)" for r in crit]) + ".",
                             [("open", "Open Titles")], href="/dashboard/titles?b=critical", urgent=True))
    from . import automail
    fix = automail.titles_to_fix(j, rs)  # NextGear sent them back (Marc, Dec 25)
    if fix:
        n = len(fix)
        out.append(todo.Task("titles:nextgear", "Titles", f"Fix {n} title{'s' if n != 1 else ''} NextGear sent back",
                             "NextGear takes the full payoff if it isn't fixed in time. "
                             + few([f"{x['stock']} by {carmoney._day(x['due_date']):%-m/%-d}: {x['reason'][:140]}" for x in fix])
                             + " When it's fixed, change its Title Status.",
                             [("open", "Open Titles")], href="/dashboard/titles?q=" + fix[0]["stock"] if n == 1 else "/dashboard/titles",
                             urgent=fix[0]["due_date"] <= (j.today() + timedelta(days=3)).isoformat()))
    sale = next_sale(j)
    pre = [r for r in rs if r[PRESALE]] if j.today() >= presale_from(j, sale) else []
    ours = [r for r in pre if not (r["has"] and r["vals"]["sent_ng"])]  # NextGear has the others: nothing for us to carry in
    if ours:
        from . import salecal
        n, ng = len(ours), len(pre) - len(ours)
        none = [r for r in ours if not r["has"]]
        have = [r for r in ours if r["has"]]
        out.append(todo.Task("titles:presale", "Titles", f"{n} title{'s' if n != 1 else ''} not at the auction for {salecal.label(sale)}",
                             " ".join(x for x in (
                                 f"We don't have: {few([r['stock'] for r in none])}." if none else "",
                                 f"We have, take in: {few([r['stock'] for r in have])}." if have else "",
                                 f"{ng} more {'is' if ng == 1 else 'are'} at NextGear." if ng else "") if x),
                             [("open", "Open the list")], href="/dashboard/titles?b=presale",
                             urgent=sale <= j.today() + timedelta(days=1)))
    chase = [r for r in rs if r[CHASE]]
    if chase:
        n = len(chase)
        out.append(todo.Task("titles:chase", "Titles", f"{n} car{'s' if n != 1 else ''} without a title: chase {'them' if n != 1 else 'it'}",
                             f"Bought {chase_days(j)} or more days ago, or already sold. "
                             + few([r["stock"] + (f" ({r['owned']} days)" if r["owned"] is not None else "") for r in chase])
                             + ". Call the seller, add a note, then set a Title Follow Up date: the car comes back that day.",
                             [("open", "Open the list")], href="/dashboard/titles?b=chase"))
    due = [r for r in rs if r["due"]] if mine else []
    if due:
        n = len(due)
        out.append(todo.Task("titles:due", "Titles", f"{n} title follow up{'s' if n != 1 else ''} due",
                             few([r["stock"] for r in due]) + ". Follow up, add a note, then set the next Title Follow Up date.",
                             [("open", "Open Titles")], href="/dashboard/titles?b=due"))
    return out


# ---- showing it ------------------------------------------------------------------------------------------------
CSS = """main:has(.ttl){max-width:none}
.ttl .bk{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:10px;margin:12px 0}
.ttl .bk a{background:#fff;border:1.5px solid #dfe2e6;border-radius:12px;padding:12px 14px;text-decoration:none;color:#1f2328}
.ttl .bk a b{display:block;font-size:28px;line-height:1.1}.ttl .bk a span{display:block;font-weight:700;font-size:14px;margin-top:2px}
.ttl .bk a small{font-size:12px}.ttl .bk a.no b{color:#a15c00}.ttl .bk a.yes b{color:#2e7d32}
.ttl .bk a.critical{border-color:#c62828;background:#fff5f4}.ttl .bk a.critical b,.ttl .bk a.critical span{color:#c62828}
.ttl .bk a.on{box-shadow:0 0 0 2px #33373d}
.ttl .sec-h{margin:14px 0 0;font-size:15px;color:#4a4f57}.ttl td.where{min-width:170px}.ttl td.where b{display:block;font-size:13.5px}
.ttl td.where button{font-size:13px;padding:7px 11px;margin:5px 5px 0 0;background:#fff;color:#1f2328;border:1px solid #9aa1ab}
.ttl th{padding:0;vertical-align:bottom}.ttl th button{all:unset;box-sizing:border-box;cursor:pointer;display:block;width:100%;padding:9px 10px;font-weight:700;font-size:12px;white-space:nowrap}
.ttl th button:hover{background:#e3e6ea}.ttl th button:focus-visible{outline:2px solid #c62828;outline-offset:-2px}
.ttl th button::after{content:"\\2195";color:#9aa1ab;margin-left:5px}.ttl th[aria-sort] button::after{content:"\\25B2";color:#c62828}
.ttl th[aria-sort=descending] button::after{content:"\\25BC"}
.ttl .sortp{display:none;gap:8px;margin:0 0 10px}.ttl .sortp select{font-size:16px;padding:9px;flex:1}.ttl .sortp button{background:#fff;color:#1f2328;border:1px solid #9aa1ab}
.ttl .find{display:flex;gap:8px;margin:0 0 10px;max-width:520px}.ttl .find input{font-size:16px;padding:9px 11px}
.ttl .tw{overflow:auto;max-height:78vh;border:1px solid #e3e6ea}
.ttl table{border-collapse:separate;border-spacing:0;font-size:13.5px;width:max-content;min-width:100%}
.ttl th{position:sticky;top:0;z-index:2;font-size:12px;white-space:nowrap}
.ttl td{background:#fff}.ttl td.car,.ttl th.car{position:sticky;left:0;z-index:1;min-width:190px;max-width:220px;border-right:1px solid #dfe2e6}
.ttl th.car{z-index:3}.ttl td.car b{font-size:15px}.ttl td.car small{display:block;overflow-wrap:anywhere}
.ttl td[data-f]{cursor:pointer;min-width:84px}.ttl td[data-f]:hover,.ttl td[data-f]:focus{background:#f5f6f8;outline:2px solid #c9cdd3;outline-offset:-2px}
.ttl td[data-k=note]{min-width:280px;max-width:340px}.ttl .nt{white-space:pre-wrap;max-height:6.6em;overflow:auto;overflow-wrap:anywhere}
.ttl td[data-k=money],.ttl td.owed{text-align:right;white-space:nowrap}.ttl .add{color:#6b7280}
.ttl .st{display:inline-block;border-radius:12px;padding:3px 10px;font-weight:700;background:#fdecea;color:#b3261e}
.ttl .st.y{background:#e8f5e9;color:#2e7d32}.ttl .st.b{background:#fff4e5;color:#8a5a00}
.ttl .dy{font-weight:700;white-space:nowrap}.ttl .dy.r{color:#c62828}.ttl .dy.a{color:#8a5a00}
.ttl .kin{display:block;font-size:12px;color:#8a5a00;margin-top:3px}.ttl .kin button{font-size:12px;padding:2px 8px;background:#fff;color:#33373d;border:1px solid #c9cdd3}
.ttl td input,.ttl td select,.ttl td textarea{font:inherit;font-size:16px;padding:7px;border:2px solid #33373d;border-radius:6px;width:100%;min-width:130px;box-sizing:border-box}
.ttl td textarea{min-height:170px;min-width:280px}.ttl .eb{margin-top:5px;display:flex;gap:6px}.ttl .eb button{font-size:13px;padding:6px 12px}
.ttl .er{color:#b3261e;font-size:13px;font-weight:600;white-space:normal;text-align:left}.ttl tr.moved td{background:#f1f8f2}
#tmsg{position:fixed;left:50%;bottom:76px;transform:translateX(-50%);background:#1f2328;color:#fff;border-radius:10px;padding:10px 16px;z-index:50;max-width:90vw}
#tmsg:empty{display:none}
@media(max-width:760px){.ttl .sortp{display:flex}.ttl td.where{min-width:0}.ttl tr.rh{display:none}.ttl .tw{max-height:none;border:0}.ttl table{width:100%}.ttl td.car{position:static;max-width:none;border-right:0}
.ttl td[data-k=note],.ttl td[data-f]{min-width:0;max-width:none}.ttl td[data-k=money],.ttl td.owed{text-align:left}.ttl td[data-f]:empty{display:block!important}}"""

JS = r"""<script>(function(){
var T=document.querySelector('.ttl');if(!T)return;var msg=document.getElementById('tmsg'),timer;
function say(t){msg.textContent=t;clearTimeout(timer);timer=setTimeout(function(){msg.textContent=''},6000)}
function send(td,data,ok,bad){data.vin=td.parentNode.dataset.vin;data.field=td.dataset.f;
 fetch('/dashboard/titles/cell',{method:'POST',headers:{'Accept':'application/json'},body:new URLSearchParams(data)})
 .then(function(r){if(r.redirected||!r.ok)throw 0;return r.json()})
 .then(function(a){if(!a.ok){bad(a.msg);return}ok();put(td.parentNode,a);say(a.msg)})
 .catch(function(){bad('Not saved: no answer from Jimmy. Check your connection (or sign in again) and tap Save.')})}
function put(tr,a){Object.keys(a.cells||{}).forEach(function(k){var c=tr.querySelector('[data-f="'+k+'"]');
  if(c&&!c.dataset.open){c.innerHTML=a.cells[k].html;c.dataset.v=a.cells[k].v}});
 ['days','owed','where'].forEach(function(k){var c=tr.querySelector('td.'+k);if(c&&a[k]!==undefined){c.innerHTML=a[k];c.dataset.v=a.sort[k]}});
 var w=T.dataset.b;if(a.views)tr.classList.toggle('moved',w in a.views?!a.views[w]:a.bucket!==tr.dataset.b);
 Object.keys(a.counts||{}).forEach(function(k){var n=document.querySelector('.bk a[data-b="'+k+'"] b');if(n)n.textContent=a.counts[k]})}
function open(td){if(td.dataset.open)return;td.dataset.open='1';var k=td.dataset.k,v=td.dataset.v,old=td.innerHTML,el,pre='',busy=false,done=false;
 td.innerHTML='';
 if(k==='status'||k==='type'){el=document.createElement('select');
  var o=(k==='status'?['','NO','YES','VALIDATED','PROBLEM','BANK']:['','Cash','Floorplan']);if(o.indexOf(v)<0)o.push(v);
  o.forEach(function(x){var p=document.createElement('option');p.value=x;p.textContent=x||'(blank)';el.appendChild(p)});el.value=v}
 else if(k==='note'){el=document.createElement('textarea');var d=new Date();pre=(d.getMonth()+1)+'/'+d.getDate()+' - ';el.value=pre+(v?'\n'+v:'')}
 else{el=document.createElement('input');if(k==='date')el.type='date';else el.type='text';if(k==='money')el.inputMode='decimal';el.value=v}
 el.setAttribute('aria-label',td.dataset.l);
 var er=document.createElement('div'),eb=document.createElement('div');er.className='er';er.setAttribute('role','alert');eb.className='eb';
 eb.innerHTML='<button type=button>Save</button><button type=button class=sec>Cancel</button>';
 td.appendChild(el);td.appendChild(eb);td.appendChild(er);el.focus();if(k==='note')el.setSelectionRange(pre.length,pre.length);
 function shut(html){done=true;delete td.dataset.open;if(html!==undefined)td.innerHTML=html}
 function val(){var x=el.value;if(k==='note'&&x.indexOf(pre.trim())===0){var l=x.split('\n');if(l[0].trim()===pre.trim()){l.shift();x=l.join('\n')}}return x}
 function save(){if(busy||done)return;var x=val();if(x.trim()===v.trim()){shut(old);return}busy=true;er.textContent='Saving...';
  send(td,{value:x,was:v},function(){shut()},function(m){busy=false;er.textContent=m})}
 eb.children[0].onclick=function(e){e.stopPropagation();save()};
 eb.children[1].onclick=function(e){e.stopPropagation();shut(old);td.focus()};
 el.onkeydown=function(e){if(e.key==='Escape'){e.stopPropagation();shut(old);td.focus()}
  else if(e.key==='Enter'&&(k!=='note'||e.ctrlKey||e.metaKey)){e.preventDefault();save()}};
 if(k==='status'||k==='type')el.onchange=save;
 td.addEventListener('focusout',function f(e){if(done){td.removeEventListener('focusout',f);return}
  if(!td.contains(e.relatedTarget)&&!er.textContent)save()})}
T.addEventListener('click',function(e){var td=e.target.closest('td[data-f]');if(!td)return;
 if(e.target.closest('[data-kin]')){send(td,{action:'kintone'},function(){},say);return}open(td)});
T.addEventListener('keydown',function(e){if(e.key==='Enter'&&e.target.matches('td[data-f]')){e.preventDefault();open(e.target)}});
window.addEventListener('beforeunload',function(e){if(T.querySelector('td[data-open]')){e.preventDefault();e.returnValue=''}});
var tb=[].slice.call(T.querySelectorAll('.tw table')),sel=T.querySelector('.sortp select'),sd=T.querySelector('.sortp button'),
 u=new URL(location),key=u.searchParams.get('sort')||'',dir=u.searchParams.get('dir')==='desc'?'desc':'asc';
function ths(t){return [].slice.call(t.rows[0].cells)}
function has(k){return tb.some(function(t){return ths(t).some(function(h){return h.dataset.s===k})})}
function num(k){return tb.some(function(t){return ths(t).some(function(h){return h.dataset.s===k&&h.dataset.t==='n'})})}
function sort(){if(!key||!has(key))return;var m=dir==='asc'?1:-1,n=num(key);
 tb.forEach(function(t){var i=ths(t).findIndex(function(h){return h.dataset.s===key});
  ths(t).forEach(function(h){if(h.dataset.s===key)h.setAttribute('aria-sort',dir==='asc'?'ascending':'descending');else h.removeAttribute('aria-sort')});
  if(i<0)return;var b=t.tBodies[0];
  [].slice.call(b.rows,1).map(function(r,o){var v=(r.cells[i].dataset.v||'').toLowerCase();return[v===''?null:n?+v:v,o,r]}).sort(function(x,y){
   if(x[0]===null||y[0]===null)return(x[0]===null)-(y[0]===null)||x[1]-y[1];
   return x[0]<y[0]?-m:x[0]>y[0]?m:x[1]-y[1]}).forEach(function(x){b.appendChild(x[2])})});
 sel.value=key;sd.textContent=dir==='asc'?(n?'Lowest first':'A to Z'):(n?'Highest first':'Z to A');
 u.searchParams.set('sort',key);u.searchParams.set('dir',dir);u.searchParams.delete('msg');try{history.replaceState(null,'',u)}catch(e){}
 T.querySelectorAll('.bk a').forEach(function(a){try{var x=new URL(a.href);x.searchParams.set('sort',key);x.searchParams.set('dir',dir);a.href=x}catch(e){}})}
function pick(k){if(k===key)dir=dir==='asc'?'desc':'asc';else{key=k;dir=num(k)?'desc':'asc'}sort()}
T.addEventListener('click',function(e){var h=e.target.closest('th[data-s]');if(h){pick(h.dataset.s);return}
 var d=e.target.closest('button[data-do]');if(!d)return;var tr=d.closest('tr'),c=tr.querySelector('td[data-f="'+d.dataset.do+'"]');
 if(c.dataset.open)return;tr.querySelectorAll('button[data-do]').forEach(function(b){b.disabled=true});
 send(c,{value:T.dataset.today,was:c.dataset.v},function(){},function(m){tr.querySelectorAll('button[data-do]').forEach(function(b){b.disabled=false});say(m)})});
if(sel){sel.onchange=function(){if(sel.value&&sel.value!==key)pick(sel.value)};sd.onclick=function(){if(key)pick(key)}}
sort();
})();</script>"""


def _d(s: str) -> str:
    d = carmoney._day(s)
    return f"{d.month}/{d.day}/{d.year % 100:02d}" if d else ""


def _plain(k: str, v: str) -> str:
    if not v:
        return ""
    return _d(v) if KIND[k] == "date" else f"${float(v):,.2f}" if KIND[k] == "money" else v


def _status_html(v: str) -> str:
    return f"<span class='st{' y' if v in WITH else ' b' if v == 'BANK' else ''}'>{escape(v)}</span>"


def cell_html(r: dict, k: str) -> str:
    v = r["vals"][k]
    if not v:
        h = "<span class=add>+ add</span>"
    elif KIND[k] == "status":
        h = _status_html(v)
    elif k == "follow_up" and r["due"]:
        h = f"<span class='dy r'>{_d(v)}</span>"
    elif KIND[k] == "note":
        h = f"<div class=nt>{escape(v)}</div>"
    else:
        h = escape(_plain(k, v))
    e = r["who"].get(k)
    if e and e["ts"]:
        h = f"<span title='Typed in Jimmy by {escape(e['by'] or '?', quote=True)}, {e['ts'].month}/{e['ts'].day}'>{h}</span>" \
            if KIND[k] != "note" else h
    if k in r["kin"]:
        now = _plain(k, r["kin"][k]) or "blank"
        h += (f"<span class=kin>Kintone now says: {escape(now[:80])}{'...' if len(now) > 80 else ''} "
              "<button type=button data-kin=1>Use it</button></span>")
    return h


def run_html(r: dict) -> str:
    return f"{r['run'].month}/{r['run'].day}/{r['run'].year % 100:02d}" if r["run"] else "<span class=muted>none</span>"


def days_html(r: dict) -> str:
    if not r["sold"]:
        n = r["owned"]
        return "<span class=muted>no date</span>" if n is None else f"{n} day{'s' if n != 1 else ''}"
    if r["days"] is None:
        return "<span class='dy r'>No sale date</span>"
    n = r["days"]
    t = f"{n} day{'s' if n != 1 else ''}"
    if r["has"]:
        return t
    if n >= CRITICAL_DAYS:
        return f"<span class='dy r'>{t}</span>"
    left = CRITICAL_DAYS - n
    return f"<span class='dy{' a' if n >= WARN_DAYS else ''}'>{t}</span><br><small>critical in {left}</small>"


def where_html(r: dict) -> str:
    text, buttons = track(r)
    return f"<b>{escape(text)}</b>" + "".join(f"<button type=button data-do={k}>{escape(b)}</button>" for k, b in buttons)


def _sort_vals(r: dict) -> dict[str, str]:
    """What the columns that aren't boxes sort by; blank always goes last."""
    days = r["days"] if r["sold"] else r["owned"]
    return {"days": "" if days is None else str(days), "owed": "" if r["owed"] is None else f"{r['owed']:.2f}", "where": track(r)[0]}


def owed_html(r: dict) -> str:
    x = r["owed"]
    if x is None:
        return ""
    t = f"-${-x:,.2f}" if x < -0.004 else f"${abs(x):,.2f}"
    return f"<b>{t}</b>" + ("<br><small>Deal Jacket</small>" if r["deal"] else "")


def _answer(j: "Jimmy", r: dict, rs: list[dict]) -> dict:
    return {"cells": {k: {"html": cell_html(r, k), "v": r["vals"][k]} for k in KIND}, "days": days_html(r),
            "owed": owed_html(r), "where": where_html(r), "sort": _sort_vals(r), "views": {v: r[v] for v in VNAME}, "bucket": r["bucket"], "counts": counts(rs)}


def _table(j: "Jimmy", rs: list[dict], sold: bool) -> str:
    from . import carpage, soldcar
    def th(key: str, label: str, kind: str = "", cls: str = "") -> str:
        return f"<th data-s={key} data-t={kind or 't'}{cls}><button type=button>{escape(label)}</button></th>"
    head = (th("car", "Car", cls=" class=car") + ("" if sold else th("run", "Run date"))
            + th("days", "Days since sale" if sold else "Days since bought", "n") + th("where", "Where it is")
            + "".join(th(k, lbl, "n" if t == "money" else "") for k, lbl, t, *_ in FIELDS) + th("owed", "Owed", "n"))
    trs = []
    for r in sorted(rs, key=_order):
        name = f"<b>{escape(r['stock'] or r['vin'][-6:])}</b>"
        if r["car"] is not None:
            name = f"<a href='{escape(carpage.path(j.cfg, r['car']), quote=True)}'>{name}</a>"
        elif r["vin"]:  # sold: its page is still there (soldcar.py)
            name = f"<a href='{escape(soldcar.path(j.cfg, r['vin'], r['stock']), quote=True)}'>{name}</a>"
        ymm = " ".join(x for x in (r["year"], r["make"], r["vals"]["model"]) if x)
        tds = "".join(f"<td data-f={k} data-k={KIND[k]} data-l='{escape(LABEL[k], quote=True)}' tabindex=0 "
                      f"data-v='{escape(r['vals'][k], quote=True)}'>{cell_html(r, k)}</td>" for k in KIND)
        sv = _sort_vals(r)
        trs.append(f"<tr data-vin='{r['vin']}' data-b='{r['bucket']}'><td class=car data-v='{escape(r['stock'] or r['vin'][-6:], quote=True)}'>{name}<small>{escape(ymm)}</small>"
                   f"<small class=muted>{r['vin']}</small></td>"
                   + ("" if sold else f"<td data-v='{r['run'].isoformat() if r['run'] else ''}'>{run_html(r)}</td>")
                   + f"<td class=days data-v='{sv['days']}'>{days_html(r)}</td><td class=where data-v='{escape(sv['where'], quote=True)}'>"
                   f"{where_html(r)}</td>{tds}<td class=owed data-v='{sv['owed']}'>{owed_html(r)}</td></tr>")
    return f"<div class=tw><table><tr>{head}</tr>{''.join(trs)}</table></div>"


def render(j: "Jimmy", snap: "Snapshot", flash: str = "", b: str = "", q: str = "") -> str:
    from . import training
    from .dashboard import page
    rs, problem = rows(j, snap)
    n = counts(rs)
    ql = " ".join((q or "").lower().split())
    if ql:
        pick = [r for r in rs if all(w in " ".join([r["stock"], r["vin"], r["year"], r["make"], *r["vals"].values()]).lower()
                                     for w in ql.split())]
        title, b = f"{len(pick)} matching \"{escape(q)}\"", ""
    else:
        if b not in BNAME and b not in VNAME:
            soon = (PRESALE,) if j.today() >= presale_from(j, next_sale(j)) else ()
            b = next((k for k in ("critical", *soon, CHASE, DUE, "sold_no", "run_no", "stock_no") if n[k]), "critical")
        pick = [r for r in rs if (r[b] if b in VNAME else r["bucket"] == b)]
        title = f"{escape(VNAME.get(b) or BNAME[b])} ({len(pick)})"
    from . import salecal
    sale = next_sale(j)

    def tiles(ks: list[tuple[str, str, str]]) -> str:
        return "<div class=bk>" + "".join(f"<a href='/dashboard/titles?b={k}' data-b={k} class='{k} {'yes' if k.endswith('_yes') else 'no'}"
                    f"{' on' if k == b else ''}'><b>{n[k]}</b><span>{escape(name)}</span><small>{escape(sub)}</small></a>"
                    for k, name, sub in ks) + "</div>"
    work = tiles([BUCKETS[0], (PRESALE, VNAME[PRESALE], f"Running {salecal.label(sale)}"),
                  (CHASE, VNAME[CHASE], f"Bought {chase_days(j)}+ days ago or sold, no follow up date set"),
                  (DUE, "Follow ups due", "Title Follow Up is today or past")])
    every = tiles(BUCKETS[1:])
    sortp = ("<div class=sortp><select aria-label='Sort by'><option value=''>Sort by...</option><option value=car>Stock</option>"
             "<option value=run>Run date</option><option value=days>Days</option><option value=where>Where it is</option>"
             + "".join(f"<option value={k}>{escape(lbl)}</option>" for k, lbl, *_ in FIELDS)
             + "<option value=owed>Owed</option></select><button type=button>A to Z</button></div>")
    find = (f"<form class=find method=get action='/dashboard/titles'><input type=text name=q value='{escape(q or '', quote=True)}' "
            "placeholder='Stock, VIN, model, source or words in a note' aria-label='Find on Titles'><button>Find</button></form>")
    tables = ""
    for sold in (True, False):  # a search can find both kinds; their second column differs
        part = [r for r in pick if r["sold"] == sold]
        if part:
            tables += _table(j, part, sold)
    if not tables:
        tables = "<div class=card><p style='margin:0'>No cars here.</p></div>"
    warn = (f"<p class='flash err'>Cars already sold couldn't be read from Kintone just now, so sold cars here may be "
            f"missing. Upload Kintone's title list below, or try again shortly. <small>{escape(problem)}</small></p>") if problem else ""
    last = json.loads(j.db.get(LAST) or "{}")
    imp = ("<div class=card id=import><h3 style='margin-top:0'>Bring in Kintone's title list</h3><p class=muted>An Inventory "
           "export (CSV) with VIN and Title Status, and any of the other columns. Jimmy reads cars sold in the last "
           f"{SOLD_DAYS} days from Kintone by himself; use this for older ones. Uploading again updates those cars. Nothing "
           "typed here is overwritten.</p><form method=post action='/dashboard/titles/import' enctype='multipart/form-data'>"
           "<input type=file name=file accept='.csv,text/csv' required> <button>Import</button></form>"
           + (f"<p class=muted>Last upload: {escape(last['file'])} by {escape(last['by'])} on {_d(last['on'])}, "
              f"{last['cars']} cars.</p>" if last else "") + "</div>")
    who = ", ".join(p.name for p in handlers(j, snap))
    how = ("<div class=card><p class=muted style='margin:0'>With title = Title Status YES or VALIDATED. Changes are saved "
           "in Jimmy, not in Kintone. Title Turned In means the title is at the auction. Owed comes from Deal Jacket Closing when the car is there; otherwise it's Net Sold For "
           "minus ETF or Check, Floorplan Payoff and Unapplied Funds.<br><b>Titles role:</b> "
           + (escape(who) if who else "nobody yet, so the reminders go to the escalation owner")
           + ". An owner sets it on Settings &gt; People.</p></div>")
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    body = (f"<style>{CSS}</style><div class=ttl data-b='{b}' data-today='{j.today().isoformat()}'>{fl}{training.page_link('titles')}{warn}"
            f"<h2 class=sec-h>Work these</h2>{work}<h2 class=sec-h>Every car</h2>{every}{find}"
            f"<h2 id=list style='margin:14px 0 4px'>{title}</h2><p class=muted style='margin:0 0 8px'>Tap any box to change it. "
            f"It saves when you leave the box. Tap a column's name to sort by it.</p>{sortp}{tables}{how}{imp}</div><div id=tmsg role=status></div>{JS}")
    return page("Titles", "Glenside Auto Sales · do we have the title, for every car in stock and sold", body)


# ---- Settings > Auction sheet & Ask Jimmy ------------------------------------------------------------------
def settings_card(j: "Jimmy") -> str:
    return ("<div class=card id=titles><h3 style='margin-top:0'>Titles</h3>"
            "<p>When Jimmy puts a title on the list of whoever has the Titles role.</p>"
            "<form method=post action='/dashboard/titles/settings'><p><label>Days after we buy a car, if there's still no title<br>"
            f"<input name=chase_days inputmode=numeric value='{chase_days(j)}' style='width:90px'></label></p>"
            "<p><label>Working days before each sale, for running cars whose title isn't at the auction<br>"
            f"<input name=presale_days inputmode=numeric value='{presale_days(j)}' style='width:90px'></label></p>"
            "<p><button>Save</button></p></form><p><a href='/dashboard/titles'>Open Titles</a></p></div>")


def save_settings(j: "Jimmy", by: str, form: dict[str, str]) -> str:
    c, p = (str(form.get(k, "")).strip() for k in ("chase_days", "presale_days"))
    if not c.isdigit() or int(c) > 90:
        return "Not saved: days after we buy a car must be a number from 0 to 90."
    if not p.isdigit() or int(p) > 10:
        return "Not saved: working days before the sale must be a number from 0 to 10."
    j.db.put(KEY_CHASE, str(int(c)))
    j.db.put(KEY_PRESALE, str(int(p)))
    j.db.log("titles_settings", person=by, actor=by, chase_days=int(c), presale_days=int(p))
    return "Saved Titles settings."


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Titles, its cells and its upload."""
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt

    def gate(req: Request) -> tuple:
        snap, u = need(req)
        if not can_see(j, u.person):
            raise HTTPException(404)
        return snap, u

    @app.get("/dashboard/titles", response_class=HTMLResponse)
    def titles_get(req: Request, msg: str = "", b: str = "", q: str = "") -> str:
        snap, u = gate(req)
        return adapt(j, render(j, snap, msg, b, q), u, "/titles")

    @app.post("/dashboard/titles/cell")
    async def titles_cell(req: Request) -> dict:
        snap, u = gate(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "titles", {"action": form.get("action") or "edit", "field": form.get("field", ""),
                             "vin": form.get("vin", "")}, req)  # which box, never the amounts
        return save_cell(j, snap, u.person, form)

    @app.post("/dashboard/titles/import")
    async def titles_import(req: Request) -> Response:
        snap, u = gate(req)
        f = (await req.form()).get("file")
        if f is None or not hasattr(f, "read"):
            return go("/dashboard/titles#import", "Pick the CSV file first.")
        blob = await f.read()
        if len(blob) > MAX_BYTES:
            return go("/dashboard/titles#import", "That file is over 20 MB.")
        name = getattr(f, "filename", "") or "export.csv"
        edited(u, "titles", {"action": "import", "file": name}, req)
        return go("/dashboard/titles", import_csv(j, u.name, name, blob))

    @app.post("/dashboard/titles/settings")
    async def titles_settings(req: Request) -> Response:
        snap, u = need(req, owner=True)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "titles", {"action": "settings", **form}, req)
        return go("/dashboard/settings/reports#titles", save_settings(j, u.name, form))
