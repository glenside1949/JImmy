"""Cars > Inventory: every car in stock or pending, one row each, sorted by any column (Marc, Dec 22: "an inventory
page where we can sort by days in stock, price, or any of the other fields that we want to add").

* Cars: Kintone Status IN STOCK and PENDING, nothing else. "Hide pending" leaves only the cars in stock.
* It opens on "All cars": year, make, model, buyer, source, location, Target Run Date (Marc, Dec 22), days in stock and purchase
  price (START), oldest first.
* Choose fields: any field Jimmy has (FIELDS below) and any field on the car's Kintone Inventory record. A new
  Kintone field shows up there by itself. To add one of Jimmy's own, add one line to FIELDS.
* Save view: the fields, the sort and Hide pending under a name. Everyone who signs in sees every saved view. Only the person who
  made it, or an owner, can change or delete it. Nothing is lost: a changed or deleted view keeps its old row.
* Money: Owners, Admins and Billing only (carmoney.can_see), the same rule as the Purchase and floor plan card. For everyone
  else a money field isn't offered, isn't shown in someone else's view (the page says how many were left out) and
  can't be sorted by, since the order alone would give the prices away.

* On a phone each car is a card (Marc, Dec 23: "we need that on phones too", after computers only on Dec 22).
* A click anywhere on a car's row opens its page (Marc, Dec 22). Back returns to the same view, sort and Hide pending.

Sorting happens in the browser, so it's instant; the address follows along, so Back and Refresh keep it. Views are in
Jimmy's own database (table inventory_views). Nothing here is written to Kintone, and it works in read-only mode.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from html import escape
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlencode

from fastapi import Request
from sqlalchemy import Column, DateTime, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata
from .models import IN_STOCK, PENDING, Car
from .util import local

if TYPE_CHECKING:  # pragma: no cover
    from .dashboard import User
    from .engine import Jimmy
    from .models import Snapshot

PATH = "/dashboard/inventory"
START = ["year", "make", "model", "buyer", "source", "location", "run", "days", "price"]
SORT, DIR = "days", "desc"
K = "k:"  # a Kintone field's key is k:<field code>
MAX_NAME = 60
TITLE = ("stock", "year", "make", "model")  # the top line of a car's card on a phone

views_t = Table(
    "inventory_views", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("name", String(80)),
    Column("cols", Text),  # JSON list of field keys
    Column("sort", String(200)),
    Column("dir", String(4)),
    Column("hide_pending", Integer, default=0),
    Column("by", String(200)),  # who made it
    Column("status", String(10), index=True),  # active / replaced / deleted
    Column("end_by", String(200)),
    Column("end_ts", DateTime(timezone=True)),
)


# ---- every field ---------------------------------------------------------------------------------------
class Ctx:
    """What the fields need, read once for the whole list and only when a chosen field asks for it."""

    def __init__(self, j: "Jimmy", snap: "Snapshot", cars: list[Car]):
        self.j, self.snap, self.cars, self._kept = j, snap, cars, {}

    def _once(self, key: str, load: Callable[[], Any]) -> Any:
        if key not in self._kept:
            self._kept[key] = load()
        return self._kept[key]

    def money(self, c: Car, key: str) -> Any:
        from . import carmoney
        return self._once("money", lambda: carmoney.all_values(self.j, self.cars))[c.id][key][0]

    def fig(self, c: Car) -> Any:
        from . import costreview
        return self._once("figs", lambda: costreview.figures(self.j, self.snap, self.cars))[c.id]

    def water(self, c: Car) -> Any:
        from . import underwater
        return self._once("water", lambda: {r.car.id: r for r in underwater.rows(self.j, self.snap)}).get(c.id)

    def cr(self, c: Car) -> Any:
        from . import crtrack
        return self._once(f"cr:{c.id}", lambda: self._once("crs", lambda: crtrack.Tracker(self.j)).row(c))

    def step(self, c: Car) -> Any:
        return next(iter(c.open_steps()), None)


@dataclass
class Field:
    key: str
    label: str
    group: str
    kind: str  # text / num / big (with commas) / money / date
    get: Callable[[Ctx, Car], Any]
    secret: bool = False  # money: Owners, Admins and Billing only


def _status(x: Ctx, c: Car) -> str:
    return "Pending" if c.status == PENDING else "In stock"


def _now(x: Ctx, c: Car) -> str:
    """Where it is in the work, in the recon board's own column names (pending cars aren't on the board)."""
    from . import boardcols as B
    if c.status == PENDING:
        return "Pending sale"
    s = x.step(c)
    return B.NAMES.get(s.type, s.type) if s else (B.READY if c.steps else B.NO_STEPS)


def _track(x: Ctx, c: Car) -> str:
    from . import boardcols as B
    if c.status == PENDING:
        return ""
    lvl, why = B.status(x.j, c)
    return B.WORDS[lvl] + (f": {why}" if why else "")


def _job(x: Ctx, c: Car) -> str:
    from . import jobstatus
    s = x.step(c)
    return jobstatus.current(x.j, c, s).label if s else ""


def _days(x: Ctx, c: Car) -> int | None:
    from .boardcols import days_in_stock
    return days_in_stock(x.j, c)


def _in_step(x: Ctx, c: Car) -> int | None:
    from .boardcols import days_in_step
    return days_in_step(x.j, c)


def _step_due(x: Ctx, c: Car) -> date | None:
    from .boardcols import step_due
    return step_due(x.step(c))


def _loc_days(x: Ctx, c: Car) -> int | None:
    return max((x.j.today() - local(x.j.cfg, c.location_since).date()).days, 0) if c.location_since else None


def _cr(x: Ctx, c: Car) -> str:
    from . import crtrack
    return crtrack.LABEL[x.cr(c).status]


CAR, WORK, MONEY, KINTONE = "The car", "Location and recon", "Money", "Every Kintone field"
GROUPS = (CAR, WORK, MONEY, KINTONE)
FIELDS: list[Field] = [
    Field("year", "Year", CAR, "num", lambda x, c: c.year),
    Field("make", "Make", CAR, "text", lambda x, c: c.make),
    Field("model", "Model", CAR, "text", lambda x, c: c.model),
    Field("status", "Status", CAR, "text", _status),
    Field("buyer", "Buyer", CAR, "text", lambda x, c: c.buyer),
    Field("source", "Source", CAR, "text", lambda x, c: c.source),
    Field("vin", "VIN", CAR, "text", lambda x, c: c.vin),
    Field("color", "Color", CAR, "text", lambda x, c: c.color),
    Field("miles", "Miles", CAR, "big", lambda x, c: c.miles),
    Field("body", "Body style", CAR, "text", lambda x, c: c.body),
    Field("location", "Location", WORK, "text", lambda x, c: c.current_location),
    Field("loc_days", "Days at location", WORK, "num", _loc_days),
    Field("days", "Days in stock", CAR, "num", _days),
    Field("bought", "In stock since", CAR, "date", lambda x, c: c.purchase_date),
    Field("run", "Target Run Date", WORK, "date", lambda x, c: c.target_sale),
    Field("step", "Step it's on", WORK, "text", _now),
    Field("who", "Who has the step", WORK, "text", lambda x, c: (s.vendor or s.owner) if (s := x.step(c)) else ""),
    Field("job", "Job status", WORK, "text", _job),
    Field("step_due", "Step due", WORK, "date", _step_due),
    Field("step_days", "Days in step", WORK, "num", _in_step),
    Field("left", "Steps left", WORK, "num", lambda x, c: len(c.open_steps()) if c.steps else None),
    Field("track", "On track?", WORK, "text", _track),
    Field("ready", "Estimated ready date", WORK, "date", lambda x, c: c.est_ready_date),
    Field("slips", "Sales missed", WORK, "num", lambda x, c: c.friday_slips),
    Field("checkin", "Check-in result", WORK, "text", lambda x, c: c.checkin_inspection),
    Field("final", "Final check result", WORK, "text", lambda x, c: c.final_inspection),
    Field("video", "Walkaround video", WORK, "text", lambda x, c: "Yes" if c.walkaround_video else "No"),
    Field("cr_status", "CR for the sale", WORK, "text", _cr),
    Field("cr", "CR grade", WORK, "num", lambda x, c: x.cr(c).cr),
    Field("cr_date", "CR date", WORK, "date", lambda x, c: x.cr(c).on),
    Field("price", "Purchase price", MONEY, "money", lambda x, c: x.money(c, "purchase_price"), True),
    Field("ptype", "Cash or floorplan", MONEY, "text", lambda x, c: x.money(c, "purchase_type"), True),
    Field("paid_on", "Date we paid", MONEY, "date", lambda x, c: x.money(c, "date_paid"), True),
    Field("floored_on", "Date floored", MONEY, "date", lambda x, c: x.money(c, "date_floored"), True),
    Field("principal", "Principal", MONEY, "money", lambda x, c: x.money(c, "principal"), True),
    Field("int_fees", "Int & Fees", MONEY, "money", lambda x, c: x.money(c, "int_fees"), True),
    Field("costs", "Costs so far", MONEY, "money", lambda x, c: x.fig(c).cost, True),
    Field("ests", "Estimates", MONEY, "money", lambda x, c: x.fig(c).est, True),
    Field("floor", "Floor", MONEY, "money", lambda x, c: x.fig(c).floor, True),
    Field("holding", "Holding cost", MONEY, "money", lambda x, c: r.hold if c.purchase_date and (r := x.water(c)) else None, True),
    Field("mmr", "MMR at purchase", MONEY, "money", lambda x, c: r.mmr if (r := x.water(c)) else None, True),
]

# A Kintone field with one of these in its name is money too (added to carpage.MONEY, the car page's own list).
MORE_MONEY = ("principal", "interest", "charge", "deduction", "adjustment", "credit", "net sold", "sold for", "funds",
              "estimate", "total", "balance", "check", "expense", "budget", "margin", "cash", "payment", "acquisition",
              "spend", "recon $", "unbilled")
OWED = re.compile(r"(?<![a-z])ow(?:ed|es|ing)(?![a-z])")  # Kintone's "Owed", but not "allowed" or "followed"
NOT_MONEY = ("check in", "checkin", "check-in", "check_in", "final check", "total loss", "total days")


def _kintone_secret(j: "Jimmy", snap: "Snapshot") -> set[str]:
    """Kintone fields Jimmy already treats as money, whatever they're called: the cost boxes ("Body", "Parts"), the
    auction sheet's money columns, and the Purchase and floor plan card's fields."""
    from . import auctionsheet, kintonecosts, purchase
    out = set(kintonecosts.field_codes(j, snap)[0].values())
    sheet = auctionsheet.field_codes(j, snap)
    out |= {sheet.get(k, "") for k in ("paid", "arb", "recon", "estimates", "principal", "floor")}
    raw = getattr(j, "kintone_raw", None)
    items = getattr(raw, "purchase_codes", {}) or {}
    out |= {items.get(k, "") for k in (*purchase.MONEY_KEYS, "net_sold", "etf_check", "floor_payoff", "unapplied",
                                      "arb_adjust", "sale_arb_deduction")}
    used = getattr(raw, "used", {}) or {}
    out |= {used.get(k, "") for k in ("purchase_price", "mmr")}
    return out - {""}


def money_test(j: "Jimmy", snap: "Snapshot") -> Callable[[str, str], bool]:
    """(field code, its name) -> is it money, which only Owners and Billing see?"""
    from .carpage import MONEY as WORDS
    known = _kintone_secret(j, snap)

    def is_money(code: str, label: str) -> bool:
        plain = f"{code} {label}".lower()
        for w in NOT_MONEY:
            plain = plain.replace(w, "")
        return code in known or any(w in plain for w in (*WORDS, *MORE_MONEY)) or bool(OWED.search(plain))
    return is_money


def fields(j: "Jimmy", snap: "Snapshot", secret: bool) -> dict[str, Field]:
    """key -> field, in the order they show. secret=False leaves the money out."""
    from .auctionsheet import all_codes
    out = {f.key: f for f in FIELDS}
    codes, names = all_codes(j, snap)
    hidden = getattr(j.cfg, "hidden_fields", set()) or set()  # an owner hid it in Settings
    is_money = money_test(j, snap)
    used = getattr(getattr(j, "kintone_raw", None), "used", {}) or {}
    twice = {used.get(k) for k in ("stock", "vin", "year", "make", "model", "color", "miles", "source", "buyer")}  # in FIELDS
    extra = []
    for code in codes:
        if code in hidden or code in twice:
            continue
        label = str(names.get(code) or code.replace("_", " ").strip().capitalize())
        money = is_money(code, label)
        extra.append(Field(K + code, label, KINTONE, "auto", lambda x, c, code=code: (c.details or {}).get(code), money))
    out.update({f.key: f for f in sorted(extra, key=lambda f: f.label.lower())})
    return {k: f for k, f in out.items() if secret or not f.secret}


# ---- one cell --------------------------------------------------------------------------------------------
_NUM = re.compile(r"-?\$?-?[\d,]*\.?\d+")
_ISO = re.compile(r"\d{4}-\d\d-\d\d")


def _number(v: Any) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v if v is not None else "").strip()
    return float(re.sub(r"[$,]", "", s)) if _NUM.fullmatch(s) else None


def _day(v: Any) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)) if _ISO.fullmatch(str(v)) else None
    except ValueError:
        return None


def kind_of(values: list[Any]) -> str:
    """A Kintone field's kind, from what's in it: every value a number, every value a date, else text."""
    vals = [v for v in values if v not in (None, "")]
    if vals and all(_number(v) is not None for v in vals):
        return "num"
    return "date" if vals and all(_day(v) for v in vals) else "text"


def cell(kind: str, v: Any) -> tuple[float | str | None, str]:
    """(what it sorts by, what it shows). None sorts last, whichever way the column is sorted."""
    if v in (None, ""):
        return None, ""
    if kind in ("num", "big", "money"):
        n = _number(v)
        if n is None:  # a year like "2019/20"
            return None, str(v)
        if kind == "money":
            return n, ("-" if n < 0 else "") + (f"${abs(n):,.0f}" if n == int(n) else f"${abs(n):,.2f}")
        return n, f"{n:,.0f}" if kind == "big" else str(v)
    if kind == "date":
        d = _day(v)
        return (d.toordinal(), f"{d.month}/{d.day}/{d.year}") if d else (None, str(v))
    s = str(v).strip()
    return s.lower() or None, s


# ---- saved views --------------------------------------------------------------------------------------------
@dataclass
class View:
    id: int = 0  # 0 = not saved
    name: str = "All cars"
    cols: tuple = tuple(START)
    sort: str = SORT
    dir: str = DIR
    hide: bool = False
    by: str = ""


def views(j: "Jimmy") -> list[View]:
    with j.db.engine.begin() as c:
        rs = [_row(r) for r in c.execute(select(views_t).where(views_t.c.status == "active"))]
    return sorted((View(r["id"], r["name"], tuple(json.loads(r["cols"])), r["sort"], r["dir"], bool(r["hide_pending"]), r["by"])
                   for r in rs), key=lambda v: v.name.lower())


def may_change(u: "User", v: View) -> bool:
    return bool(v.id) and (u.owner or v.by == u.name)


def save(j: "Jimmy", snap: "Snapshot", u: "User", form: dict[str, str], cols: list[str], secret: bool) -> tuple[int, str]:
    """Save a new view, or save over one ("id"). Returns (view id to open, message)."""
    name = " ".join((form.get("name") or "").split())[:MAX_NAME]
    allowed = fields(j, snap, secret)
    cols = [k for k in allowed if k in set(cols)]
    all_ = views(j)
    old = next((v for v in all_ if str(v.id) == form.get("id", "")), None)
    if form.get("action") == "delete":
        if old is None:
            return 0, "That view is already gone."
        if not may_change(u, old):
            return old.id, f"Only {old.by} or an owner can delete “{old.name}”."
        _end(j, old, u.name, "deleted")
        return 0, f"Deleted the view “{old.name}”."
    over = old if form.get("action") == "update" else None
    stay = old.id if old else 0
    if form.get("action") == "update":
        if over is None:
            return 0, "Not saved: that view is gone. Save it under a new name."
        if not may_change(u, over):
            return over.id, f"Not saved: only {over.by} or an owner can change “{over.name}”. Save yours under a new name."
        name = over.name
        # fields this person can't see stay in the view for the people who can
        kept = [k for k in over.cols if k not in allowed and k in fields(j, snap, True)]
        cols += kept
    if not name:
        return stay, "Not saved: give the view a name first."
    if not cols:
        return stay, "Not saved: tick at least one field."
    same = next((v for v in all_ if v.name.lower() == name.lower()), None)
    if over is None and (same or name.lower() == "all cars"):
        return stay, f"Not saved: there's already a view called “{name}”. Pick another name."
    sort = form.get("sort", "")
    sort = sort if sort == "stock" or sort in cols else ("stock" if SORT not in cols else SORT)
    if over:
        _end(j, over, u.name, "replaced")
    with j.db.engine.begin() as c:
        vid = c.execute(insert(views_t).values(
            ts=j.now(), name=name, cols=json.dumps(cols), sort=sort, dir="asc" if form.get("dir") == "asc" else "desc",
            hide_pending=int(form.get("hide") == "1"), by=over.by if over else u.name, status="active")).inserted_primary_key[0]
    j.db.log("inventory_view_saved", person=u.name, actor=u.name, view=name, fields=len(cols))
    return vid, f"Saved the view “{name}”."


def _end(j: "Jimmy", v: View, by: str, status: str) -> None:
    with j.db.engine.begin() as c:
        c.execute(update(views_t).where(views_t.c.id == v.id).values(status=status, end_by=by, end_ts=j.now()))
    if status == "deleted":
        j.db.log("inventory_view_deleted", person=by, actor=by, view=v.name)


# ---- the page -----------------------------------------------------------------------------------------------
CSS = """.iv .views{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}
.iv .views a{display:inline-flex;align-items:center;min-height:40px;padding:0 14px;border-radius:20px;background:#fff;
border:1px solid #c9cdd3;color:#2b2f36;text-decoration:none;font-weight:600;font-size:14px}
.iv .views a.on{background:#33373d;border-color:#33373d;color:#fff}
.iv .bar{display:flex;gap:10px 18px;align-items:center;flex-wrap:wrap;margin:12px 0}.iv .bar b{font-size:18px}
.iv .bar label,.iv .pick label{display:inline-flex;align-items:center;gap:8px;font-size:15px;cursor:pointer}
.iv input[type=checkbox]{width:20px;height:20px;flex:none;margin:0}
.iv select{font-size:16px;padding:9px;border:1px solid #c9cdd3;border-radius:8px;background:#fff;max-width:60vw}
.iv .bar button.sec{font-size:14px;padding:10px 12px}
.iv summary{cursor:pointer;font-weight:700;font-size:16px;min-height:28px}
.iv .pick fieldset{border:0;padding:0;margin:14px 0 0}.iv .pick legend{font-weight:700;padding:0;margin:0 0 6px}
.iv .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:2px 14px}
.iv .pick label{min-height:36px;overflow-wrap:anywhere}.iv .pick label[hidden],.iv .pick fieldset[hidden]{display:none}
.iv .do{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:14px;padding-top:12px;border-top:1px solid #e3e6ea;
position:sticky;bottom:0;background:#fff;z-index:3}
.iv .do input[type=text]{width:220px;font-size:16px;padding:11px}.iv .do button{font-size:15px;padding:11px 14px}
.iv .tw{max-height:78vh;overflow:auto}.iv th{position:sticky;top:0;z-index:2;padding:0;vertical-align:bottom}
.iv th button{all:unset;box-sizing:border-box;cursor:pointer;display:block;width:100%;padding:11px 10px;font-weight:700;font-size:13.5px;color:#1f2328}
.iv th button:hover{background:#e3e6ea}.iv th button:focus-visible{outline:2px solid #c62828;outline-offset:-2px}
.iv th button::after{content:"\\2195";color:#9aa1ab;margin-left:6px}
.iv th[aria-sort] button::after{content:"\\25B2";color:#c62828}.iv th[aria-sort=descending] button::after{content:"\\25BC"}
.iv td{padding:10px}.iv .n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}.iv table th,.iv table th.n{white-space:normal}
.iv .tag{margin-left:6px;background:#fff3d6;color:#7a4d00}.iv tr.gone{display:none!important}
.iv tbody tr{cursor:pointer}.iv tbody tr:hover td{background:#f1f2f4}
@media screen and (max-width:760px){.iv .tw{max-height:none;overflow:visible}.iv .do{position:static}.iv .do input[type=text]{width:100%}
.iv .grid{grid-template-columns:1fr 1fr}
.iv table.rt tr{display:flex;flex-wrap:wrap;gap:2px 0;padding:10px 12px}.iv table.rt tr::before{content:"";flex:0 0 100%;order:1}
.iv table.rt td{order:2;flex:0 0 33.33%;padding:3px 8px 3px 0 !important;text-align:left;white-space:normal;overflow-wrap:anywhere}
.iv table.rt td[data-label]::before{float:none;display:block;width:auto;margin:0;padding:0;font-size:11.5px}
.iv table.rt td.h{order:0;flex:0 1 auto;font-weight:700;font-size:16px}.iv table.rt td.h::before{display:none}}
@media print{.iv .noprint,.vidlink{display:none!important}.iv .tw{max-height:none;overflow:visible}}"""

JS = """<script>(function(){var t=document.getElementById('ivt'),f=document.getElementById('ivf'),s=document.getElementById('ivs'),
d=document.getElementById('ivd'),h=document.getElementById('ivh');if(!t)return;
var ths=[].slice.call(t.querySelectorAll('th')),b=t.tBodies[0],key=f.elements.sort.value,dir=f.elements.dir.value;
function val(r,i){var c=r.cells[i],v=c.getAttribute('data-v');return v===null?null:ths[i].dataset.t==='n'?+v:v}
function url(){try{var u=new URL(location);u.searchParams.delete('msg');u.searchParams.set('sort',key);u.searchParams.set('dir',dir);
u.searchParams.set('hide',h.checked?1:0);history.replaceState(null,'',u)}catch(e){}}
function marks(){ths.forEach(function(x){if(x.dataset.k===key)x.setAttribute('aria-sort',dir==='asc'?'ascending':'descending');
else x.removeAttribute('aria-sort')});s.value=key;f.elements.sort.value=key;f.elements.dir.value=dir;
var n=(ths.filter(function(x){return x.dataset.k===key})[0]||{dataset:{}}).dataset.t==='n';
d.textContent=dir==='asc'?(n?'Lowest first':'A to Z'):(n?'Highest first':'Z to A')}
function sort(){var i=ths.findIndex(function(x){return x.dataset.k===key});if(i<0)return;var m=dir==='asc'?1:-1;
[].slice.call(b.rows).map(function(r,n){return[val(r,i),n,r]}).sort(function(x,y){
if(x[0]===null||y[0]===null)return(x[0]===null)-(y[0]===null)||x[1]-y[1];
return x[0]<y[0]?-m:x[0]>y[0]?m:x[1]-y[1]}).forEach(function(x){b.appendChild(x[2])});marks();url()}
function pick(k){if(k===key)dir=dir==='asc'?'desc':'asc';else{key=k;
dir=ths.filter(function(x){return x.dataset.k===k})[0].dataset.t==='n'?'desc':'asc'}sort()}
ths.forEach(function(x){x.querySelector('button').onclick=function(){pick(x.dataset.k)}});
s.onchange=function(){if(s.value!==key)pick(s.value)};d.onclick=function(){pick(key)};
function hide(){[].forEach.call(b.rows,function(r){r.classList.toggle('gone',h.checked&&r.hasAttribute('data-p'))});
f.elements.hide.value=h.checked?1:0;document.getElementById('ivn').textContent=h.checked?h.dataset.stock:h.dataset.all}
h.onchange=function(){hide();url()};hide();marks();
b.onclick=function(e){if(e.target.closest('a')||String(getSelection()))return;var r=e.target.closest('tr'),a=r&&r.querySelector('a');
if(!a)return;if(e.ctrlKey||e.metaKey)window.open(a.href);else location.href=a.href};
var q=document.getElementById('ivq');q.oninput=function(){var w=q.value.trim().toLowerCase();
f.querySelectorAll('fieldset').forEach(function(g){var any=false;g.querySelectorAll('label').forEach(function(l){
l.hidden=l.textContent.toLowerCase().indexOf(w)<0;any=any||!l.hidden});g.hidden=!any})};
q.onkeydown=function(e){if(e.key==='Enter')e.preventDefault()}})();</script>"""


def _n(n: int, word: str = "car") -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def asked(j: "Jimmy", q: Any) -> View:
    """The view in the address: a saved one, or the fields ticked with Show (c=...), plus any sort and hide chosen since."""
    v = next((x for x in views(j) if str(x.id) == q.get("view", "")), None) or View()
    if q.getlist("c"):
        v.cols = tuple(q.getlist("c"))
    v.sort = q.get("sort") or v.sort
    v.dir = q.get("dir") if q.get("dir") in ("asc", "desc") else v.dir
    v.hide = q.get("hide") == "1" if "hide" in q else v.hide
    return v


def table(j: "Jimmy", snap: "Snapshot", v: View, secret: bool) -> tuple[list[tuple[str, str, str]], list[tuple[Car, list]], int]:
    """(columns as key, label, kind; rows as car, cells; how many of the view's fields this person may not see).
    Changes v.sort when the view is sorted by something that isn't shown."""
    every = fields(j, snap, True)
    ok = [every[k] for k in v.cols if k in every and (secret or not every[k].secret)]
    left_out = sum(1 for k in v.cols if k in every and every[k].secret and not secret)
    if v.sort != "stock" and v.sort not in {f.key for f in ok}:
        v.sort, v.dir = (SORT, DIR) if SORT in {f.key for f in ok} else ("stock", "asc")
    cars = sorted((c for c in snap.cars if c.status in (IN_STOCK, PENDING)), key=lambda c: (c.stock or "", c.id))
    x = Ctx(j, snap, cars)
    cols, data = [("stock", "Stock", "text")], [[cell("text", c.stock or (c.vin or "?")[-6:]) for c in cars]]
    for f in ok:
        vals = [f.get(x, c) for c in cars]
        kind = kind_of(vals) if f.kind == "auto" else f.kind
        cols.append((f.key, f.label, kind))
        data.append([cell(kind, val) for val in vals])
    rows = [(c, [col[i] for col in data]) for i, c in enumerate(cars)]
    i = next(n for n, c in enumerate(cols) if c[0] == v.sort)
    have = sorted((r for r in rows if r[1][i][0] is not None), key=lambda r: r[1][i][0], reverse=v.dir == "desc")
    return cols, have + [r for r in rows if r[1][i][0] is None], left_out


def _picker(j: "Jimmy", snap: "Snapshot", u: "User", v: View, secret: bool, is_open: bool) -> str:
    can = fields(j, snap, secret)
    on = set(v.cols)
    out = []
    for g in GROUPS:
        fs = [f for f in can.values() if f.group == g]
        if fs:
            out.append(f"<fieldset><legend>{escape(g)}</legend><div class=grid>" + "".join(
                f"<label><input type=checkbox name=c value='{escape(f.key, quote=True)}'{' checked' if f.key in on else ''}>"
                f"{escape(f.label)}</label>" for f in fs) + "</div></fieldset>")
    mine = may_change(u, v)
    post = f"formmethod=post formaction='{PATH}' name=action"
    keep = f"<input type=hidden name=id value='{v.id}'><input type=hidden name=view value='{v.id}'>" if v.id else ""
    return (f"<details class='card pick noprint' id=fields{' open' if is_open else ''}><summary>Choose fields and save a view</summary>"
            f"<form id=ivf method=get action='{PATH}'>{keep}<input type=hidden name=sort value='{escape(v.sort, quote=True)}'>"
            f"<input type=hidden name=dir value='{v.dir}'><input type=hidden name=hide value='{int(v.hide)}'>"
            "<p style='margin:12px 0 0'><input type=text id=ivq placeholder='Find a field' aria-label='Find a field' autocomplete=off></p>"
            f"{''.join(out)}<div class=do><button>Show these fields</button>"
            + (f"<button class=sec {post} value=update>Save changes to “{escape(v.name)}”</button>"
               f"<button class=sec {post} value=delete>Delete “{escape(v.name)}”</button>" if mine else "")
            + f"<input type=text name=name maxlength={MAX_NAME} placeholder='New view name' aria-label='New view name' autocomplete=off>"
            f"<button class=sec {post} value=save>Save as a new view</button></div>"
            "<p class=muted style='margin:10px 0 0;font-size:13.5px'>A view keeps its fields, the sort and Hide pending. Everyone who signs in can open it; "
            "only the person who made it, or an owner, can change it.</p></form></details>")


def body(j: "Jimmy", snap: "Snapshot", u: "User", v: View, msg: str = "", picking: bool = False) -> str:
    from . import carmoney, carpage, shell
    secret = carmoney.can_see(j, u.person)
    cols, rows, left_out = table(j, snap, v, secret)
    n_all, n_pend = len(rows), sum(c.status == PENDING for c, _ in rows)
    h = [f"<style>{CSS}</style><div class=iv>"]
    if msg:
        h.append(f"<p class='flash{' err' if msg.startswith(('Not saved', 'Only')) else ''}'>{escape(msg)}</p>")
    from . import addcar
    if addcar.may_add(j, u.person):
        h.append(f"<p class=noprint><a class=btn href='{addcar.PATH}' style='display:inline-block;padding:9px 16px;border-radius:8px;"
                 "background:#c62828;color:#fff;text-decoration:none;font-weight:600'>Add a car</a></p>")
    chips = [View()] + views(j)
    h.append("<nav class='views noprint' aria-label='Views'>" + "".join(
        f"<a href='{PATH}{f'?view={x.id}' if x.id else ''}'{' class=on aria-current=page' if x.id == v.id else ''}"
        f"{f' title={chr(34)}Made by {escape(x.by, quote=True)}{chr(34)}' if x.id else ''}>{escape(x.name)}</a>" for x in chips) + "</nav>")
    h.append(_picker(j, snap, u, v, secret, picking))
    if not rows:
        return "".join(h) + shell.empty("car", "No cars in stock", "Cars show here when their Status in Kintone is In stock or Pending.") + "</div>"
    if left_out:
        h.append(f"<p class=muted>{_n(left_out, 'field')} in this view {'is' if left_out == 1 else 'are'} money, which only Owners and "
                 "Billing see.</p>")
    all_txt = _n(n_all) + (f": {n_all - n_pend} in stock, {n_pend} pending" if n_pend else " in stock")
    opts = "".join(f"<option value='{escape(k, quote=True)}'{' selected' if k == v.sort else ''}>{escape(lbl)}</option>" for k, lbl, _ in cols)
    h.append(f"<div class=bar><b id=ivn role=status>{all_txt}</b><label class=noprint>Sort by <select id=ivs autocomplete=off>{opts}</select></label>"
             f"<button type=button class='sec noprint' id=ivd>Change order</button><label class=noprint><input type=checkbox id=ivh{' checked' if v.hide else ''} autocomplete=off "
             f"data-all='{all_txt}' data-stock='{_n(n_all - n_pend)} in stock'>Hide pending</label></div>")
    head = "".join(f"<th data-k='{escape(k, quote=True)}' data-t={'t' if kind == 'text' else 'n'}{'' if kind == 'text' else ' class=n'}>"
                   f"<button type=button>{escape(lbl)}</button></th>" for k, lbl, kind in cols)
    trs = []
    for c, cells in rows:
        tds = []
        for i, ((k, _lbl, kind), (key, text)) in enumerate(zip(cols, cells)):
            show = escape(text)
            if i == 0:
                show = (f"<a href='{escape('/dashboard' + carpage.path(j.cfg, c), quote=True)}'><b>{show}</b></a>"
                        + ("<span class=tag>Pending</span>" if c.status == PENDING else ""))
            sv = "" if key is None else f" data-v='{escape(f'{key:g}' if isinstance(key, int) else str(key), quote=True)}'"
            cls = " ".join(["n"] * (kind != "text") + ["h"] * (k in TITLE))
            tds.append(f"<td{sv}{f' class={chr(39)}{cls}{chr(39)}' if cls else ''}>{show}</td>")
        trs.append(f"<tr{' data-p' if c.status == PENDING else ''}>{''.join(tds)}</tr>")
    h.append(f"<div class=tw><table id=ivt><thead><tr>{head}</tr></thead><tbody>{''.join(trs)}</tbody></table></div>{JS}</div>")
    return "".join(h)


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Cars > Inventory."""
    from fastapi.responses import HTMLResponse, Response

    from . import carmoney
    from .dashboard import adapt, page

    @app.get(PATH, response_class=HTMLResponse)
    def inventory_get(req: Request, msg: str = "") -> str:
        snap, u = need(req)
        q = req.query_params
        return adapt(j, page("Inventory", "Glenside Auto Sales · every car in stock or pending",
                             body(j, snap, u, asked(j, q), msg, picking=msg.startswith("Not saved"))), u, "/inventory")

    @app.post(PATH)
    async def inventory_post(req: Request) -> Response:
        snap, u = need(req)
        raw = await req.form()
        form = {k: str(x) for k, x in raw.items() if k != "c"}
        cols = [str(x) for x in raw.getlist("c")]
        edited(u, "inventory", form, req)
        vid, msg = save(j, snap, u, form, cols, carmoney.can_see(j, u.person))
        if msg.startswith("Not saved"):  # keep what they ticked
            q = {"c": cols, **{k: form[k] for k in ("sort", "dir", "hide") if form.get(k)}, **({"view": vid} if vid else {})}
            return go(f"{PATH}?{urlencode(q, doseq=True)}", msg)
        return go(PATH + (f"?view={vid}" if vid else ""), msg)
