"""Office > Cost review (Marc, Dec 21: "my billing team would normally do a cost review the day before [the sale].
They would look at all of the costs and put estimates on cars ... add everything up in the system on costs plus the
estimates and create the FLOOR on the auction sheet. We want to see the entire list of cars running the next day").

The page lists every car on the next sale's run (auction.cars_for, in the auction sheet's order). For each car:

  Floor = purchase price - ARB credit + costs + estimates

Checked against Kintone's own Floor on Marc's Dec 21 export: purchase + the 8 cost boxes + Estimates is Kintone's
Floor on 46 of 50 cars. Two of the other four are cars a buyer returned (Undone Sale Charges, a box the export
didn't have) and one had a purchase arbitration credit, so both are part of the sum here.

* Purchase price: typed in Jimmy (carmoney.py), else the Inventory field picked for the sheet's PAID, else Purchase
  Price. A car without one has NO floor (never a floor of just its costs).
* ARB: the Inventory field picked for the sheet's ARB column.
* Costs: Jimmy's cost lines by Kintone box (costs.py). A Kintone box amount that Import hasn't brought over yet
  (new or changed) is counted too, so the Floor doesn't wait on someone pressing Import. Undone Sale Charges is
  read from Kintone.
* Estimates, for costs with no bill yet:
    - typed here by Billing or an owner (table cost_estimates): type, amount, what for. Editing or removing one
      keeps the old row. When a cost of the same type is added later, the page asks "is this the bill?" and one tap
      drops the estimate; Jimmy never drops one by itself.
    - the number in Kintone's Estimates field, until someone removes or edits it here (it comes back only if
      Kintone's number changes);
    - when Kintone's Estimates is blank: vendor work Jimmy knows about that isn't billed. Open steps count at their
      approved estimate (else the vendor's estimate); steps finished since costs moved to Jimmy count when their
      cost box is still empty. In every other case they are only offered, with an Add button.
* Reviewed: one tick per car per sale (table cost_reviews), saved with the Floor it was ticked at. If the Floor
  moves afterwards the car needs another look, and the page says what it was.

The auction sheet uses figures() for PAID, Total Recon, Estimates and Floor, so the two always agree.
Owners, Admins and Billing only (carmoney.can_see). Everything is in Jimmy's own database: nothing is written to
Kintone, and it works in read-only mode. On the day before the sale, Billing gets one item on their list until every
car is ticked (no texts).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select, update

from . import costs as C
from .db import _row, metadata
from .models import DONE, Car, Snapshot
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

TITLE = "Cost review"
PATH = "/dashboard/costreview"
UNDONE, LUMP = "Undone sale", "Recon"  # LUMP: Kintone's Total Recon, only when none of its cost boxes can be read
KINTONE = "kintone"
MAX = 25000

cost_estimates = Table(
    "cost_estimates", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("car_id", String(64), index=True),
    Column("ref", String(80), default=""),  # "" typed here; "kintone" = Kintone's Estimates; "step:<id>" = a recon step
    Column("kind", String(20)),  # costs.TYPES
    Column("amount", Float),
    Column("note", Text),
    Column("added_by", String(200)),
    Column("status", String(10), index=True),  # active / removed / billed
    Column("end_by", String(200)),
    Column("end_ts", DateTime(timezone=True)),
    Column("end_why", String(200)),
)

cost_reviews = Table(
    "cost_reviews", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("car_id", String(64), index=True),
    Column("sale", String(10), index=True),  # YYYY-MM-DD
    Column("reviewed", Integer),  # 1 ticked, 0 un-ticked; the newest row per car and sale counts
    Column("floor", Float),
    Column("by", String(200)),
)


def can_see(j: "Jimmy", p: Any) -> bool:
    from . import carmoney
    return carmoney.can_see(j, p)


# ---- the numbers ------------------------------------------------------------------------------
@dataclass
class Fig:
    car: Car
    paid: float | None = None
    paid_from: str = ""
    arb: float | None = None
    boxes: dict[str, float] = field(default_factory=dict)  # costs.BOXES, plus UNDONE / LUMP
    lines: list[dict] = field(default_factory=list)  # what is behind the boxes: box, amount, who, note
    ests: list[dict] = field(default_factory=list)  # counted: key, kind, amount, note, by, id, billed
    offers: list[dict] = field(default_factory=list)  # vendor work not counted: key, kind, amount, note
    kintone_floor: float | None = None
    title: str = ""

    @property
    def cost(self) -> float:
        return round(sum(self.boxes.values()), 2)

    @property
    def est(self) -> float:
        return round(sum(e["amount"] for e in self.ests), 2)

    @property
    def floor(self) -> float | None:
        """None without a purchase price: costs alone are not a floor."""
        return None if self.paid is None else round(self.paid - (self.arb or 0) + self.cost + self.est, 2)


def _by_car(rows: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(str(r["car_id"]), []).append(r)
    return out


def _rows(j: "Jimmy", q: Any) -> list[dict]:
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(q)]


def _typed_prices(j: "Jimmy") -> dict[str, dict]:
    from .carmoney import car_money as m
    out = {r["car_id"]: r for r in _rows(j, select(m).where(m.c.field == "purchase_price").order_by(m.c.id))}
    return {k: r for k, r in out.items() if r["value"]}


def _number_field(j: "Jimmy", snap: Snapshot, phrases: tuple, avoid: tuple) -> str:
    """The Inventory number field with this name ('' when there is none)."""
    from .auctionsheet import _score, all_codes
    from .kintonecosts import _numeric
    codes, names = all_codes(j, snap)
    hits = [(s, c) for c in codes if (s := _score(c, names.get(c, ""), phrases, avoid)) and _numeric(snap, c)]
    return min(hits)[1] if hits else ""


def _step_kind(t: str) -> str:
    t = (t or "").strip().lower()
    t = C.STEP_KINDS.get(t, t)
    return next((k for k in C.TYPES if k.lower() == t), "Other")


def _step_work(j: "Jimmy", car: Car, boxes: dict[str, float], billed: set[str] = frozenset()) -> list[dict]:
    """Vendor work on the car's recon steps with a price. "due" = no bill for it is in the costs as far as Jimmy knows."""
    out = []
    first = C.start(j)
    for s in car.steps:
        if s.is_open:
            amt = s.approved_estimate if s.approved_estimate is not None else s.estimate
        elif s.status == DONE:
            amt = s.approved_estimate if s.approved_estimate is not None else s.invoice_amount
        else:
            continue
        if not amt or s.id in billed:  # its bill is a cost line already (costs.from_doc)
            continue
        kind = _step_kind(s.type)
        due = s.is_open or (s.completed is not None and s.completed >= first and not boxes.get(kind))
        what = "approved" if s.approved_estimate is not None else "estimate" if s.is_open else "bill"
        out.append({"key": f"step:{s.id}", "kind": kind, "amount": round(float(amt), 2), "due": due, "by": "Jimmy",
                    "note": f"{s.type}{' at ' + s.vendor if s.vendor else ''}, {what}{'' if s.is_open else ', work done'}"})
    return out


def _billed(e: dict, lines: list[dict]) -> dict | None:
    """A cost of the same type added after this estimate: probably its bill."""
    return next((x for x in lines if x.get("ts") and e.get("ts") and x["source"] != "Kintone" and x["kind"] == e["kind"]
                 and x["ts"] > e["ts"]), None)


def figures(j: "Jimmy", snap: Snapshot, cars: list[Car], codes: dict[str, str] | None = None) -> dict[str, Fig]:
    """car id -> its numbers. codes = auctionsheet.field_codes (worked out when not given)."""
    from . import auctionsheet, kintonecosts, titles
    num = auctionsheet._num
    codes = codes if codes is not None else auctionsheet.field_codes(j, snap)
    undone_code = _number_field(j, snap, (("undone", "sale", "charges"), ("undone", "sale"), ("undone",)),
                                ("date", "notes", "status", "count", "reason"))
    floor_code = _number_field(j, snap, (("floor",), ("floor", "price")), ("date", "plan", "balance", "days"))
    any_box = any(kintonecosts.field_codes(j, snap)[0].values())
    prices, typed = _typed_prices(j), titles.typed_status(j)
    live = _by_car([x for x in C.lines(j) if x["status"] == "active" and x["car_id"]])
    pending = {r["car"].id: [x for x in r["boxes"] if x["what"] in ("new", "changed")] for r in kintonecosts.plan(j, snap)}
    saved = _by_car(_rows(j, select(cost_estimates).order_by(cost_estimates.c.id)))
    billed = C.step_ids(j)
    out: dict[str, Fig] = {}
    for car in cars:
        d = car.details or {}

        def val(name: str) -> Any:
            return d.get(codes.get(name) or "", "")
        f = Fig(car, arb=num(val("arb")), title=str(typed.get(titles._vin(car.vin), val("title")) or "").strip().upper(),
                kintone_floor=num(d.get(floor_code)) if floor_code else None)
        if car.id in prices:
            f.paid, f.paid_from = num(prices[car.id]["value"]), f"typed in Jimmy by {prices[car.id]['by']}"
        else:
            f.paid = num(val("paid"))
            f.paid = f.paid if f.paid is not None else car.purchase_price
            f.paid_from = "Kintone"
        if not f.paid:  # blank or $0
            f.paid, f.paid_from = None, ""

        # costs, by box
        swap = {x["old"]["id"]: x for x in pending.get(car.id, []) if x["old"]}
        mine = live.get(car.id, [])
        for x in mine:
            if x["id"] in swap:
                continue  # Kintone changed this box since Import: its new amount is below
            f.lines.append({"box": C.box(x), "amount": x["amount"] or 0, "who": x["paid_to"] or "", "note": x["note"] or ""})
        for x in pending.get(car.id, []):
            f.lines.append({"box": x["box"], "amount": x["amount"], "note": "in Kintone, not brought over yet",
                            "who": "" if x["vendor"] == kintonecosts.PAID_TO else x["vendor"]})
        if undone_code and (u := num(d.get(undone_code))):
            f.lines.append({"box": UNDONE, "amount": u, "who": "", "note": "Undone Sale Charges in Kintone"})
        if not any_box:
            t = num(val("recon"))
            t = t if t is not None else car.total_recon_cost
            if t:
                f.lines.append({"box": LUMP, "amount": t, "who": "", "note": "Total Recon in Kintone"})
        for x in f.lines:
            f.boxes[x["box"]] = round(f.boxes.get(x["box"], 0) + x["amount"], 2)

        # estimates
        rows = saved.get(car.id, [])
        last = {r["ref"]: r for r in rows if r["ref"]}
        for r in rows:
            if r["status"] == "active":
                f.ests.append({"key": f"est:{r['id']}", "kind": r["kind"], "amount": r["amount"], "note": r["note"] or "",
                               "by": r["added_by"], "billed": _billed(r, mine)})
        k = num(val("estimates"))
        off = last.get(KINTONE)
        if k and not (off and round(off["amount"] or 0, 2) == round(k, 2)):
            f.ests.append({"key": KINTONE, "kind": "Other", "amount": round(k, 2), "note": "Estimates in Kintone",
                           "by": "Kintone", "billed": None})
        for w in _step_work(j, car, f.boxes, billed):
            r = last.get(w["key"])
            if r and r["status"] in ("active", "billed"):
                continue  # already counted above, or its bill is in
            if w["due"] and k is None and r is None:
                f.ests.append({**w, "billed": None})
            else:
                f.offers.append(w)
        out[car.id] = f
    return out


# ---- the reviewed tick ----------------------------------------------------------------------------
def ticks(j: "Jimmy", sale: date) -> dict[str, dict]:
    """car id -> the newest tick for this sale (only cars ticked now)."""
    out = {r["car_id"]: r for r in _rows(j, select(cost_reviews).where(cost_reviews.c.sale == sale.isoformat())
                                         .order_by(cost_reviews.c.id))}
    return {k: r for k, r in out.items() if r["reviewed"]}


def is_reviewed(f: Fig, tick: dict | None) -> bool:
    """Ticked, and the Floor is still what it was then."""
    return bool(tick) and f.floor is not None and abs(f.floor - (tick["floor"] or 0)) < 0.005


def progress(j: "Jimmy", sale: date, figs: dict[str, Fig], pulls: dict | None = None) -> tuple[int, int]:
    """(reviewed, cars). Cars pulled from the run don't need a review."""
    if pulls is None:
        from . import pulled
        pulls = pulled.by_car(j, sale)
    t = ticks(j, sale)
    need = [f for cid, f in figs.items() if cid not in pulls]
    return sum(is_reviewed(f, t.get(f.car.id)) for f in need), len(need)


# ---- changes ----------------------------------------------------------------------------------------
def _log(j: "Jimmy", event: str, car: Car, by: str, **data: Any) -> None:
    j.db.log(event, car_id=car.id, person=by, actor=by, **data)


def _insert(j: "Jimmy", car: Car, by: str, kind: str, amount: float, note: str, ref: str = "", status: str = "active",
            why: str = "") -> int:
    now = j.now()
    ended = {} if status == "active" else {"end_by": by, "end_ts": now, "end_why": why}
    with j.db.engine.begin() as c:
        return c.execute(insert(cost_estimates).values(ts=now, car_id=car.id, ref=ref, kind=kind, amount=amount, note=note,
                                                       added_by=by, status=status, **ended)).inserted_primary_key[0]


def _read(form: dict[str, str]) -> tuple[str, float, str, str]:
    """(type, amount, what for, error)."""
    kind = (form.get("kind") or "").strip()
    note = (form.get("note") or "").strip()[:300]
    if kind not in C.TYPES:
        return "", 0, "", "Pick a type for the estimate."
    try:
        amount = C._money(form.get("amount"))
    except ValueError:
        amount = None
    if amount is None or not 0 < amount <= MAX:  # also refuses "nan"
        return "", 0, "", f"The estimate must be an amount from $0.01 to ${MAX:,}, like 355."
    return kind, amount, note, ""


def add(j: "Jimmy", car: Car, by: str, form: dict[str, str]) -> str:
    kind, amount, note, err = _read(form)
    if err:
        return "Not saved: " + err
    eid = _insert(j, car, by, kind, amount, note)
    _log(j, "cost_estimate_added", car, by, estimate=eid, kind=kind, amount=amount, note=note)
    return f"Added a {C._m(amount)} {kind} estimate to {car.stock}."


def _end(j: "Jimmy", car: Car, by: str, e: dict, status: str, why: str) -> None:
    """Stop counting an estimate, whichever kind it is. The row stays."""
    if e["key"].startswith("est:"):
        with j.db.engine.begin() as c:
            c.execute(update(cost_estimates).where(cost_estimates.c.id == int(e["key"][4:]))
                      .values(status=status, end_by=by, end_ts=j.now(), end_why=why))
    else:  # Kintone's number or a recon step: remember that it no longer counts
        _insert(j, car, by, e["kind"], e["amount"], e["note"], ref=e["key"], status=status, why=why)
    _log(j, "cost_estimate_" + status, car, by, estimate=e["key"], kind=e["kind"], amount=e["amount"], note=e["note"], why=why)


def act(j: "Jimmy", snap: Snapshot, p: Any, sale: date, form: dict[str, str]) -> str:
    """One change on one car."""
    if not can_see(j, p):
        return "Only Owners and Billing can do the cost review."
    from . import auction
    car = snap.car(form.get("car", ""))
    if car is None or car.id not in {c.id for c in auction.cars_for(snap, sale)}:
        return "That car isn't on this sale any more. Nothing changed."
    a = form.get("action", "")
    f = figures(j, snap, [car])[car.id]
    if a == "add":
        return add(j, car, p.name, form)
    if a == "price":
        from . import carmoney
        if not (form.get("purchase_price") or "").strip():
            return "Type the purchase price first."
        msg = carmoney.save(j, car, p.name, {"purchase_price": form["purchase_price"]})
        return msg if msg.startswith("Not saved") else f"{car.stock}: {msg}"
    if a in ("review", "unreview"):
        on = a == "review"
        if on and f.floor is None:
            return f"{car.stock} has no purchase price, so it has no Floor yet. Type the price first."
        if on and form.get("floor", "") != f"{f.floor:.2f}":  # someone else changed it while this page was open
            return f"{car.stock}'s Floor just changed to {C._m(f.floor)}. Check it, then tick it."
        with j.db.engine.begin() as c:
            c.execute(insert(cost_reviews).values(ts=j.now(), car_id=car.id, sale=sale.isoformat(), reviewed=int(on),
                                                  floor=f.floor, by=p.name))
        # the Floor stays out of the history (it gives away the purchase price, which only Owners and Billing see)
        _log(j, "cost_reviewed" if on else "cost_unreviewed", car, p.name, sale=sale.isoformat())
        return "" if on else f"{car.stock} is back on the list to review."
    key = form.get("key", "")
    if a == "use":
        w = next((w for w in f.offers if w["key"] == key), None)
        if w is None:
            return "That estimate is already counted, or the work changed. Nothing changed."
        eid = _insert(j, car, p.name, w["kind"], w["amount"], w["note"], ref=key)
        _log(j, "cost_estimate_added", car, p.name, estimate=eid, kind=w["kind"], amount=w["amount"], note=w["note"])
        return f"Added the {C._m(w['amount'])} {w['kind']} estimate to {car.stock}."
    e = next((e for e in f.ests if e["key"] == key), None)
    if e is None:
        return "That estimate changed or was already removed. Nothing changed."
    if a == "remove":
        _end(j, car, p.name, e, "removed", "removed on the cost review")
        return f"Removed the {C._m(e['amount'])} estimate from {car.stock}."
    if a == "billed":
        _end(j, car, p.name, e, "billed", "the bill is in")
        return f"Dropped the {C._m(e['amount'])} estimate from {car.stock}: its bill is in the costs."
    if a == "edit":
        kind, amount, note, err = _read(form)
        if err:
            return "Not saved: " + err
        ref = next((r["ref"] for r in _rows(j, select(cost_estimates).where(cost_estimates.c.car_id == car.id))
                    if key == f"est:{r['id']}"), "" if key == KINTONE else key)  # a step's estimate stays tied to its step
        _end(j, car, p.name, e, "removed", "changed")
        eid = _insert(j, car, p.name, kind, amount, note, ref=ref)
        _log(j, "cost_estimate_added", car, p.name, estimate=eid, kind=kind, amount=amount, note=note, was=e["amount"])
        return f"Changed the estimate on {car.stock} from {C._m(e['amount'])} to {C._m(amount)}."
    return "Nothing changed."


# ---- the page -----------------------------------------------------------------------------------------
CSS = """main{max-width:1500px}.crv td,.crv th{padding:7px 5px;font-size:12.5px;vertical-align:top}
.crv th{font-size:10px !important;letter-spacing:0 !important;color:#555}.crv .num{text-align:right;white-space:nowrap}.crv .z{color:#bbb}
.crv tr.car td{border-bottom:0}.crv tr.more td{padding-top:0;border-bottom:2px solid #d9dde2}
.crv tr.done td{background:#f4faf5}.crv tr[id]{scroll-margin-top:110px}.crv .fl{font-size:14px;font-weight:700}
.crv .bad{color:#c62828;font-weight:700}.crv .warn{color:#8a4b00;font-weight:600}.crv .ok{color:#2e7d32;font-weight:700}
.crv form{display:inline-flex;gap:5px;flex-wrap:wrap;align-items:center;margin:0}
.crv input,.crv select{font:inherit;font-size:14px;padding:6px 8px;border:1px solid #c9cdd3;border-radius:6px;width:auto;box-sizing:border-box}
.crv input[name=amount],.crv input[name=purchase_price]{width:92px}.crv input[name=note]{width:190px}
.crv button{font-size:13px;padding:7px 11px}.crv button.sec{padding:6px 9px}.crv button.lk{background:none;color:#a00;border:0;
padding:2px 4px;font-weight:600;text-decoration:underline}.crv .es{display:flex;gap:6px;flex-wrap:wrap;align-items:flex-start;margin:4px 0}
.crv .e{border:1px solid #d9dde2;border-radius:8px;padding:5px 8px;background:#fff}.crv .e.offer{border-style:dashed;background:#fafafa}
.crv .e.bill{border-color:#e0a800;background:#fffaf0}.crv details summary{cursor:pointer;color:#555;font-size:13px}
.crv .ln{display:grid;grid-template-columns:110px 90px 1fr;gap:2px 10px;font-size:13px;margin:6px 0;max-width:760px}
.crst{display:flex;gap:18px;flex-wrap:wrap}.crst div b{display:block;font-size:21px}.crst div{font-size:13px;color:#555}
.crch{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0}.crch a{border:1px solid #c9cdd3;border-radius:16px;padding:6px 12px;
font-size:13px;text-decoration:none;color:#2b2f36;background:#fff}.crch a.on{background:#2b2f36;color:#fff}
@media(max-width:760px){.crv input[name=note]{width:100%}.crv .ln{grid-template-columns:90px 80px 1fr}}"""

SHOWS = [("all", "All cars"), ("todo", "To review"), ("noprice", "No purchase price"), ("noest", "No estimate"),
         ("title", "Title not in"), ("bill", "Bill came in"), ("diff", "Differs from Kintone")]


def _title_in(f: Fig) -> bool:
    return f.title in ("YES", "VALIDATED", "Y", "IN", "IN HAND", "RECEIVED")


def _differs(f: Fig) -> bool:
    return f.floor is not None and f.kintone_floor is not None and abs(f.floor - f.kintone_floor) >= 0.01


def _in_show(show: str, f: Fig, done: bool, pulled_: bool) -> bool:
    return {"todo": not done and not pulled_, "noprice": f.paid is None, "noest": not f.ests, "title": not _title_in(f),
            "bill": any(e["billed"] for e in f.ests), "diff": _differs(f)}.get(show, True)


def _short(x: float) -> str:
    """Whole dollars without the cents, so every box fits across the page."""
    return C._m(x).removesuffix(".00")


def _amt(x: float | None) -> str:
    return _short(x) if x else "<span class=z>-</span>"


def _est_form(hidden: str, action: str, button: str, e: dict | None = None) -> str:
    e = e or {"kind": "", "amount": None, "note": ""}
    amount = f"{e['amount']:.2f}" if e["amount"] else ""
    return (f"<form method=post action='{PATH}'>{hidden}<input type=hidden name=action value={action}>"
            + (f"<input type=hidden name=key value='{escape(e['key'], quote=True)}'>" if e.get("key") else "")
            + f"<input name=amount inputmode=decimal placeholder='$ estimate' aria-label='Estimate amount' required value='{amount}'>"
            f"<select name=kind aria-label='Type' required>{C._opts(C.TYPES, e['kind'], blank='Type')}</select>"
            f"<input name=note aria-label='What for' placeholder='What for' value='{escape(e['note'], quote=True)}'>"
            f"<button class=sec>{button}</button></form>")


def _btn(hidden: str, action: str, label: str, cls: str = "lk", key: str = "", extra: str = "") -> str:
    return (f"<form method=post action='{PATH}'>{hidden}<input type=hidden name=action value={action}>"
            + (f"<input type=hidden name=key value='{escape(key, quote=True)}'>" if key else "") + extra
            + f"<button class='{cls}'>{label}</button></form>")


def _est_html(e: dict, hidden: str) -> str:
    who = "" if e["by"] == "Kintone" else " <span class=muted>· " + (
        "vendor work, not billed yet" if e["key"].startswith("step:") else escape(e["by"] or "")) + "</span>"
    note = escape(e["note"] or "")
    kind = "" if e["key"] == KINTONE else escape(e["kind"]) + (": " if note else "")
    b = e["billed"]
    bill = (f"<div class=warn>{C._m(b['amount'])} {escape(b['kind'])} cost added since"
            f"{' (' + escape(b['paid_to']) + ')' if b['paid_to'] else ''}. Is this the bill? "
            + _btn(hidden, "billed", "Yes, drop the estimate", "sec", e["key"]) + "</div>") if b else ""
    return (f"<div class='e{' bill' if b else ''}'><b>{C._m(e['amount'])}</b> {kind}{note}{who} "
            + _btn(hidden, "remove", "Remove", key=e["key"]) + bill
            + f"<details><summary>Edit</summary>{_est_form(hidden, 'edit', 'Save', e)}</details></div>")


def _car_rows(j: "Jimmy", n: str, f: Fig, tick: dict | None, pull: dict | None, cols: list[str], arb: bool, sale: date,
              show: str, waiting: list[str]) -> str:
    from . import carpage
    c = f.car
    hidden = (f"<input type=hidden name=sale value='{sale.isoformat()}'><input type=hidden name=show value='{show}'>"
              f"<input type=hidden name=car value='{escape(c.id, quote=True)}'>")
    done = is_reviewed(f, tick)
    ymm = " ".join(x for x in (c.year, c.make, c.model) if x)
    if f.paid is None:
        paid = ("<div class=bad>No price</div>" + f"<form method=post action='{PATH}'>{hidden}<input type=hidden name=action value=price>"
                "<input name=purchase_price inputmode=decimal placeholder='$ price' aria-label='Purchase price' required>"
                "<button class=sec>Save</button></form>")
    else:
        paid = _short(f.paid) + ("" if f.paid_from == "Kintone" else f"<br><small class=muted>{escape(f.paid_from)}</small>")
    floor = f"<span class=fl>{_short(f.floor)}</span>" if f.floor is not None else "<span class=bad>Needs price</span>"
    if _differs(f):
        floor += f"<br><small class=warn>Kintone says {C._m(f.kintone_floor)}</small>"
    if pull:
        rev = f"<span class=bad>PULLED</span><br><small>{escape(pull['reason'])}</small>"
    elif done:
        rev = (f"<span class=ok>&#10003; Reviewed</span><br><small>{escape(tick['by'] or '')}, "
               f"{local(j.cfg, tick['ts']):%a %-I:%M %p}</small> " + _btn(hidden, "unreview", "Undo"))
    elif f.floor is None:
        rev = "<span class=muted>Needs price</span>"
    else:
        rev = ((f"<small class=warn>Floor was {C._m(tick['floor'])} when {escape(tick['by'] or '')} ticked it</small><br>" if tick else "")
               + _btn(hidden, "review", "Mark reviewed", "", extra=f"<input type=hidden name=floor value='{f.floor:.2f}'>"))
    tcls = "ok" if _title_in(f) else "bad"
    row = (f"<tr class='car{' done' if done else ''}' id='r{escape(c.id, quote=True)}'><td>{escape(n)}</td>"
           f"<td><a href='{escape(carpage.path(j.cfg, c))}#costs'><b>{escape(c.stock or c.vin[-6:])}</b></a><br><small>{escape(ymm)}</small></td>"
           f"<td class=num>{paid}</td>" + (f"<td class=num>{'-' + _short(f.arb) if f.arb else '<span class=z>-</span>'}</td>" if arb else "")
           + "".join(f"<td class=num>{_amt(f.boxes.get(b))}</td>" for b in cols)
           + f"<td class=num><b>{_amt(f.cost)}</b></td><td class=num><b>{_amt(f.est)}</b></td><td class=num>{floor}</td>"
           f"<td class={tcls}>{escape(f.title) or 'Blank'}</td><td>{rev}</td></tr>")
    ests = "".join(_est_html(e, hidden) for e in f.ests)
    ests += "".join(f"<div class='e offer'>Not counted: {C._m(w['amount'])} {escape(w['kind'])}, {escape(w['note'])} "
                    + _btn(hidden, "use", "Add as an estimate", "sec", w["key"]) + "</div>" for w in f.offers)
    lines = "".join(f"<span>{escape(x['box'])}</span><b>{C._m(x['amount'])}</b><span>{escape(' · '.join(v for v in (x['who'], x['note']) if v))}</span>"
                    for x in sorted(f.lines, key=lambda x: x["box"]))
    lines = (f"<details><summary>{len(f.lines)} cost line{'s' if len(f.lines) != 1 else ''}</summary><div class=ln>{lines}</div></details>"
             if f.lines else "<small class=warn>No costs on this car</small>")
    wait = "".join(f"<div class=warn>{escape(w)} is waiting on the <a href='/dashboard/costs'>Costs page</a>, not counted here yet.</div>"
                   for w in waiting)
    span = 8 + len(cols) + arb
    more = (f"<tr class='more{' done' if done else ''}'><td colspan={span}><div class=es>{ests}"
            f"<div class=e>{_est_form(hidden, 'add', 'Add estimate')}</div></div>{wait}{lines}</td></tr>")
    return row + more


def render_body(j: "Jimmy", snap: Snapshot, sale: date, show: str = "all", flash: str = "", owner: bool = False) -> str:
    from . import auction, auctionsheet, pulled, salecal
    show = show if show in dict(SHOWS) else "all"
    from . import runnum
    cars, nums = runnum.in_order(j, snap, auctionsheet.cars_for(snap, sale))
    figs = figures(j, snap, cars)
    pulls, t = pulled.by_car(j, sale), ticks(j, sale)
    done, need = progress(j, sale, figs, pulls)
    waiting: dict[str, list[str]] = {}
    for ln, d, c in C.forwarded(j, snap):
        waiting.setdefault(c.id, []).append(f"{C._m(ln['amount']) or 'A bill'} from {d['vendor'] or 'a vendor'}")
    ok = {cid: is_reviewed(f, t.get(cid)) for cid, f in figs.items()}
    counts = Counter(k for cid, f in figs.items() for k, _l in SHOWS if _in_show(k, f, ok[cid], cid in pulls))
    prev, nxt = auction.sale_for(j), j.friday_for(sale + timedelta(days=1))
    tot = lambda g: C._m(round(sum(g(f) or 0 for f in figs.values()), 2)) or "$0.00"  # noqa: E731
    out = [f"<style>{CSS}</style>"]
    if flash:
        bad = flash.startswith("Not saved")
        out.append(f"<p class='flash{' err' if bad else ''}'>{escape(flash)}</p>")
    out.append(
        f"<div class=card><h2 style='margin:0 0 8px'>{len(cars)} car{'s' if len(cars) != 1 else ''} running {fmt_date(sale)}"
        f"{escape(salecal.week_note(sale))}</h2><div class=crst><div><b>{done} of {need}</b>reviewed</div>"
        f"<div><b>{tot(lambda f: f.paid)}</b>purchase</div><div><b>{tot(lambda f: f.cost)}</b>costs</div>"
        f"<div><b>{tot(lambda f: f.est)}</b>estimates</div><div><b>{tot(lambda f: f.floor)}</b>Floor</div></div>"
        "<p class=muted>Floor = purchase price - ARB credit + costs + estimates. Check each car, add an estimate for anything "
        f"not billed yet, then tap Mark reviewed. These Floors go on the auction sheet, emailed {j.cutoff_for(sale):%A} at 8 PM.</p>"
        "<p style='margin-bottom:0'>" + (f"<a href='/dashboard/auction-sheet?sale={sale.isoformat()}'>Open the auction sheet</a> · " if owner else "")
        + (f"<a href='{PATH}'>This sale ({fmt_date(prev)})</a>" if sale != prev else f"<a href='{PATH}?sale={nxt.isoformat()}'>Next sale ({fmt_date(nxt)})</a>")
        + "</p></div>")
    out.append("<div class=crch>" + "".join(
        f"<a class='{'on' if k == show else ''}' href='{PATH}?sale={sale.isoformat()}&show={k}'>{lbl} ({counts[k]})</a>"
        for k, lbl in SHOWS if counts[k] or k in ("all", "todo", show)) + "</div>")
    if not cars:
        out.append("<div class=card>No cars have this sale as their Target Run Date.</div>")
        return "".join(out)
    cols = [b for b in C.BOXES] + [b for b in (UNDONE, LUMP) if any(b in f.boxes for f in figs.values())]
    arb = any(f.arb for f in figs.values())
    head = ["Run #", "Car", "Purchase"] + (["ARB"] if arb else []) + ["Card" if b == "Credit Card" else b for b in cols] + [
        "Costs", "Estimates", "Floor", "Title", "Reviewed"]
    left = {"Run #", "Car", "Title", "Reviewed"}
    rows = [_car_rows(j, nums[c.id], figs[c.id], t.get(c.id), pulls.get(c.id), cols, arb, sale, show, waiting.get(c.id, []))
            for c in cars if _in_show(show, figs[c.id], ok[c.id], c.id in pulls)]
    out.append("<div class=tw><table class='crv'><tr>" + "".join(f"<th{'' if h in left else ' class=num'}>{h}</th>" for h in head)
               + "</tr>" + "".join(rows) + "</table></div>" if rows else
               "<div class=card><b>No cars here.</b>" + (" Every car is reviewed." if show == "todo" else "") + "</div>")
    return "".join(out)


# ---- Billing's list the day before the sale ---------------------------------------------------------------
def tasks(j: "Jimmy", snap: Snapshot, p: Any) -> list:
    from . import auction, roles, todo
    sale = auction.sale_for(j)
    if j.today() != j.cutoff_for(sale) or not roles.has(j, p, "Billing"):
        return []
    figs = figures(j, snap, auction.cars_for(snap, sale))
    done, need = progress(j, sale, figs)
    if done >= need:
        return []
    return [todo.Task(f"costreview:{sale.isoformat()}", "Daily", f"Cost review for the {fmt_date(sale)} sale",
                      f"{need - done} of {need} cars left. Check each car's costs, add estimates for what isn't billed yet, "
                      "and tick it. The Floors go on tonight's auction sheet at 8 PM.", href=PATH, urgent=True, must=True)]


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Cost review (Owners and Billing)."""
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, Response

    from . import auction
    from .dashboard import adapt, page

    def who(req: Request) -> tuple[Snapshot, Any]:
        snap, u = need(req)
        if not (u.owner or can_see(j, u.person)):
            raise HTTPException(404)
        return snap, u

    def day(s: str) -> date:
        try:
            return date.fromisoformat(s)
        except ValueError:
            return auction.sale_for(j)

    @app.get(PATH, response_class=HTMLResponse)
    def crv_get(req: Request, sale: str = "", show: str = "all", msg: str = "") -> str:
        snap, u = who(req)
        return adapt(j, page(TITLE, "Glenside Auto Sales · every car running the next sale, its costs and its Floor",
                             render_body(j, snap, day(sale), show, msg, u.owner)), u, "/costreview")

    @app.post(PATH)
    async def crv_post(req: Request) -> Response:
        snap, u = who(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        sale = day(form.get("sale", ""))
        show = form.get("show", "") if form.get("show") in dict(SHOWS) else "all"
        edited(u, "costreview", {k: v for k, v in form.items() if k not in ("purchase_price", "floor")}, req, form.get("car") or None)
        msg = act(j, snap, u.person, sale, form)
        return go(f"{PATH}?sale={sale.isoformat()}&show={show}#r{quote(form.get('car', ''))}", msg)
