"""Sale arbitrations (Marc, Dec 21: "We have our purchase ARBitration setup for cars when we buy. I need an
additional dashboard setup for cars that are arbitrated when we sell ... the goal is to be able to track them
with financial impact to the cars").

The purchase side (jimmy/arbitration.py) is us arbitrating against the seller. This is the other way round: a
buyer arbitrates a car we sold, and either the sale is undone (the buyer withdrew and the car comes back to us),
we give a price adjustment and the sale stands, or the claim is denied.

Where the claims come from
* Kintone, live: the Inventory app's "Arbitration" field (e.g. "YES - BUYER WITHDREW"), "Arbitration Notes",
  "ARB Status" (Mechanical / Structural / CR / Title / Dealer Goodwill / Problem / In Transit), "Arbitration
  Deduction", "ARB Location Notes" and "Inventory Review Notes" (found by name, like purchase.py's items).
* An Inventory export from Kintone (CSV), uploaded on the page. That keeps cars that have since sold and left
  Kintone's open list.
* Typed in Jimmy ("Log a sale arbitration").

Arbitration Notes are read the way the office writes them: "BW-RSTK-26-12" (restocked Dec 2026), "B/W 11/27"
(bought back from the 11/27 sale) and the SOP's "=== UNDONE 1 === SALE: ... BUYER: ... CLAIM: ... REASON: ...
RESULT: ... BUYBACK 12/9 ... CHARGES: ... TOTAL $732.50" blocks. One row per claim (a car undone twice has two).
A value typed in Jimmy is never overwritten by Kintone or a later import.

Financial impact, per claim (the car's total is the sum):
* Undone sale charges: the block's TOTAL (transport, CR, re-floor fees ...), else Kintone's Undone Sale Charges
  box, else typed.
* Price adjustment given (sale stands): Arbitration Deduction, else typed.
* Repairs after it came back: typed, else Jimmy cost lines on the car dated from the return to the resale.
* Lower resale price: the sale price minus what it sold for next time.
* Holding cost while back: days from the buyback to the resale (or today, if the car is still in stock) x the
  daily cost per car (config: $20 overhead + $7 interest).

Page: Office > Sales ARB (Marc, Dec 21: "labelled Purchase ARB & Sales ARB") (/dashboard/salearb), owners and managers (Billing can look). Owners, managers
and the Sale ARB role (People) edit; Sale ARB people can sign in to this page only. Car page: a "Sales ARB" card for the team, never vendors. A Pending claim
sits on the assignee's list (Sale ARB role, else the escalation owner) ("Sale arbitration"); nobody gets a text.
Each claim shows Jimmy ARB Intel: the car's records and whether the claim holds up under the policy (arbintel.py). Everything is in Jimmy's own database
(table sale_arbitrations, events sarb_*), so it works in read-only mode and is in the nightly backup. Nothing is
written to Kintone.
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select, update as sql_update

from .db import _row, metadata
from .models import Car, Person, Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

PENDING, WITHDREW, ADJUSTED, DENIED, DROPPED, UNKNOWN = ("Pending", "Buyer withdrew (car back)",
                                                         "Price adjustment (sale stands)", "Denied (sale stands)",
                                                         "Buyer dropped the claim", "Outcome not recorded")
OUTCOMES = (PENDING, WITHDREW, ADJUSTED, DENIED, DROPPED, UNKNOWN)
TAG = {PENDING: "late", WITHDREW: "bad", ADJUSTED: "warn", DENIED: "ok", DROPPED: "ok", UNKNOWN: ""}
REASONS = ("Mechanical", "Structural", "CR", "Title", "Condition", "Dealer Goodwill", "Problem", "In Transit", "Other")

sale_arbs = Table(
    "sale_arbitrations",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("key", String(80), index=True),  # VIN + sale date: one row per claim
    Column("vin", String(32), index=True),
    Column("car_id", String(64), index=True),  # Kintone record id when the car is in Kintone's open list
    Column("stock", String(40)),
    Column("car_label", String(200)),  # year make model
    Column("bought_from", String(200)),
    Column("purchase_price", Float),
    Column("sale_on", String(10)),  # YYYY-MM-DD, the sale that was arbitrated
    Column("sale_where", String(200)),
    Column("sale_price", Float),
    Column("buyer", String(200)),
    Column("claim_no", String(60)),
    Column("reason_type", String(120)),
    Column("reason", Text),
    Column("outcome", String(40)),
    Column("returned_on", String(10)),  # buyback date
    Column("arb_on", String(10)),  # when the buyer arbitrated it (claim log), for claims with no sale date
    Column("charges", Float),
    Column("adjustment", Float),
    Column("repairs", Float),  # typed; blank = Jimmy cost lines after the return
    Column("resale_on", String(10)),
    Column("resale_price", Float),
    Column("origin", String(30)),  # Kintone / Kintone export / Jimmy
    Column("assigned_to", String(200)),
    Column("notes", Text),  # JSON list of {"on", "by", "text"}
    Column("kintone", Text),  # JSON: the car's Kintone ARB fields as last read
    Column("typed", Text),  # JSON list of fields changed in Jimmy (Kintone never overwrites them)
    Column("updated", DateTime(timezone=True)),
    Column("updated_by", String(200)),
)

FIELDS = ("stock", "car_label", "bought_from", "purchase_price", "sale_on", "sale_where", "sale_price", "buyer",
          "claim_no", "reason_type", "reason", "outcome", "returned_on", "charges", "adjustment", "resale_on",
          "resale_price", "arb_on")
# from Kintone or a file, these follow the newest source (unless typed in Jimmy); the rest only fill blanks
FOLLOW = ("outcome", "returned_on", "charges", "adjustment", "resale_on", "resale_price", "purchase_price")
MONEY = ("purchase_price", "sale_price", "charges", "adjustment", "repairs", "resale_price")
DATES = ("sale_on", "returned_on", "resale_on", "arb_on")
EDITABLE = ("sale_on", "arb_on", "sale_where", "sale_price", "buyer", "claim_no", "reason_type", "reason", "outcome",
            "returned_on", "charges", "adjustment", "repairs", "resale_on", "resale_price", "assigned_to")


BACK_DAYS = 180  # an older undone sale doesn't ask whether the car came back


# ---- storage ----------------------------------------------------------------------------------
def rows(j: "Jimmy", vin: str | None = None, ids: list[int] | None = None) -> list[dict]:
    if not vin and not ids:
        from . import speed
        return speed.rows("sale_arbitrations", lambda: _rows(j))
    return _rows(j, vin, ids)


def _rows(j: "Jimmy", vin: str | None = None, ids: list[int] | None = None) -> list[dict]:
    q = select(sale_arbs).order_by(sale_arbs.c.id)
    if vin:
        q = q.where(sale_arbs.c.vin == _vin(vin))
    if ids:
        q = q.where(sale_arbs.c.id.in_(ids))
    with j.db.engine.begin() as c:
        out = [_row(r) for r in c.execute(q)]
    for r in out:
        r["notes"] = json.loads(r["notes"] or "[]")
        r["kintone"] = json.loads(r["kintone"] or "{}")
        r["typed"] = json.loads(r["typed"] or "[]")
    return out


def get(j: "Jimmy", sid: int) -> dict | None:
    return next(iter(rows(j, ids=[sid])), None)


def _vin(s: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


def handles(j: "Jimmy", p: Any) -> bool:
    """Has the Sale ARB role on Settings > People."""
    from . import roles
    return roles.has(j, p, "Sale ARB")


def handlers(j: "Jimmy", snap: Snapshot) -> list[Person]:
    return [p for p in snap.team if handles(j, p)]


def can_edit(j: "Jimmy", p: Any) -> bool:
    from . import arbitration
    return arbitration.can_edit(p) or handles(j, p)


def can_import(p: Any) -> bool:
    from . import arbitration
    return arbitration.can_edit(p)


# ---- reading Kintone's notes -------------------------------------------------------------------
def _money(s: Any) -> float | None:
    s = str(s or "").replace("$", "").replace(",", "").strip()
    try:
        return round(float(s), 2) if s else None
    except ValueError:
        return None


def _iso(s: Any) -> str:
    """'11/23/2026', '11/23/26', '2026-11-23' -> '2026-11-23'; '01/01/1900' and junk -> ''."""
    s = str(s or "").strip()[:10]
    try:
        d = date.fromisoformat(s)
    except ValueError:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$", s)
        if not m:
            return ""
        y = int(m.group(3))
        try:
            d = date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return ""
    return d.isoformat() if d.year > 1990 else ""


def _md(s: str, year: int, before: tuple[int, int] | None, today: date) -> str:
    """'11/27' with no year: the restock code's year, a year earlier if that lands more than two months after the
    restock month or after today."""
    if s.count("/") == 2:
        return _iso(s)
    try:
        m, d = (int(x) for x in s.split("/"))
        out = date(year, m, d)
    except ValueError:
        return ""
    if (before and m - before[0] > 2) or out > today:
        try:
            out = date(year - 1, m, d)
        except ValueError:
            return ""
    return out.isoformat()


def _after(start: str, md: str) -> str:
    """A month/day with no year that comes on or after start (a buyback after the sale)."""
    if not start or not md:
        return ""
    s = date.fromisoformat(start)
    try:
        m, d = (int(x) for x in md.split("/")[:2])
        out = date(s.year, m, d)
        if out < s:
            out = date(s.year + 1, m, d)
    except ValueError:
        return ""
    return out.isoformat()


def reason_type(text: str) -> str:
    t = (text or "").strip().lower()
    for r in REASONS:
        if t.startswith(r.lower()):
            return r
    return "Other" if t else ""


def outcome_of(text: str) -> str:
    """Kintone's Arbitration value or a RESULT line -> one of OUTCOMES ('' = no arbitration)."""
    t = (text or "").strip().lower()
    if not t or t in ("no", "n", "none", "-", "false", "0"):
        return ""
    if "withdr" in t or "buyback" in t or "buy back" in t or "b/w" in t or "undone" in t or "unwound" in t:
        return WITHDREW
    if "adjust" in t or "deduct" in t or "credit" in t:
        return ADJUSTED
    if "deni" in t or "stand" in t or "lost" in t:
        return DENIED
    if "drop" in t or "cancel" in t:
        return DROPPED
    return PENDING


def parse_notes(notes: str, today: date) -> list[dict]:
    """The claims in one car's Arbitration Notes, oldest first."""
    notes = notes or ""
    code = re.search(r"RSTK-(\d{2})-(\d{2})", notes)
    year = 2000 + int(code.group(1)) if code else today.year
    before = (int(code.group(2)), 31) if code else None  # restock month
    claims: list[dict] = []
    for block in re.split(r"===\s*UNDONE\s*\d+\s*===", notes)[1:]:
        block = block.split("===")[0]
        c: dict[str, Any] = {}
        m = re.search(r"SALE:\s*(\d{1,2}/\d{1,2}(?:/\d{2,4})?)\s*(.*?)\s*-\s*\$([\d,\.]+)", block)
        if m:
            c["sale_on"] = _md(m.group(1), year, before, today)
            c["sale_where"] = m.group(2).strip()[:200]
            c["sale_price"] = _money(m.group(3))
        for key, pat in (("buyer", r"BUYER:\s*(.*?)\s*(?:CLAIM:|REASON:|RESULT:|$)"),
                         ("claim_no", r"CLAIM:\s*(\S+)"),
                         ("reason", r"REASON:\s*(.*?)\s*(?:RESULT:|$)"),
                         ("result", r"RESULT:\s*(.*?)\s*(?:TAKEN BACK:|REVERSED|PENDING \(|CHARGES:|$)")):
            got = re.search(pat, block, re.S)
            if got:
                c[key] = got.group(1).strip()[:2000]
        if c.get("reason"):
            c["reason_type"] = reason_type(c["reason"])
        c["outcome"] = outcome_of(c.pop("result", "")) or WITHDREW
        bb = re.search(r"BUYBACK\s+(\d{1,2}/\d{1,2}(?:/\d{2,4})?)", block)
        if bb:
            c["returned_on"] = _iso(bb.group(1)) if bb.group(1).count("/") == 2 else _after(c.get("sale_on", ""), bb.group(1))
        ch = re.search(r"CHARGES:.*?TOTAL\s*\$([\d,\.]+)", block, re.S)
        if ch:
            c["charges"] = _money(ch.group(1))
        if c.get("sale_on"):
            claims.append(c)
    have = {c["sale_on"][5:] for c in claims}  # month-day
    for s in re.findall(r"\bB/W\s+(\d{1,2}/\d{1,2}(?:/\d{2,4})?)", notes):
        on = _md(s, year, before, today)
        if on and on[5:] not in have:
            have.add(on[5:])
            claims.append({"sale_on": on, "outcome": WITHDREW})
    claims.sort(key=lambda c: c["sale_on"])
    for a, b in zip(claims, claims[1:]):  # the next sale is the resale of the one before it
        a.setdefault("resale_on", b["sale_on"])
        if b.get("sale_price") is not None:
            a.setdefault("resale_price", b["sale_price"])
    for c in claims:
        if c["outcome"] == WITHDREW and not c.get("returned_on"):
            c["returned_on"] = c["sale_on"]
    return claims


def claims_for(rec: dict, today: date) -> list[dict]:
    """A car's Kintone fields (live or from the export) -> its claims, newest last, with the car's fields on
    each and the car-level Kintone fields (status boxes, deduction, review notes) on the newest."""
    kind = outcome_of(rec.get("arbitration", ""))
    claims = parse_notes(rec.get("notes", ""), today)
    if not claims and not kind:
        return []
    if not claims:
        claims = [{"sale_on": rec.get("sold_on") or "", "outcome": kind}]
    last = claims[-1]
    if kind and kind != WITHDREW or not last.get("outcome"):
        last["outcome"] = kind or last.get("outcome") or PENDING
    if rec.get("statuses") and not last.get("reason_type"):
        last["reason_type"] = ", ".join(rec["statuses"])[:120]
    if rec.get("review_notes") and not last.get("reason"):
        last["reason"] = rec["review_notes"][:2000]
    if rec.get("deduction") is not None and last.get("adjustment") is None:
        last["adjustment"] = rec["deduction"]
    if rec.get("undone_charges") is not None and not any(c.get("charges") is not None for c in claims):
        last["charges"] = rec["undone_charges"]
    sold = rec.get("sold_on") or ""
    if last["outcome"] == WITHDREW and sold and sold > (last.get("returned_on") or last["sale_on"] or "9"):
        last.setdefault("resale_on", sold)
    car_fields = {k: rec[k] for k in ("stock", "car_label", "bought_from", "purchase_price") if rec.get(k) not in (None, "")}
    for c in claims:
        for k, v in car_fields.items():
            c.setdefault(k, v)
    return claims


# ---- Kintone, live -------------------------------------------------------------------------------
def _find(details: dict, *names: str, avoid: tuple[str, ...] = ()) -> str:
    from .purchase import norm
    by = {norm(k): v for k, v in (details or {}).items()}
    for n in names:
        if n in by and not any(a in n for a in avoid):
            return str(by[n])
    return ""


def live_record(car: Car) -> dict:
    """The car's sale-arbitration fields from Kintone (purchase items, else the record's details)."""
    p, d = car.purchase or {}, car.details or {}
    statuses = p.get("sale_arb_status") or _find(d, "arb status", "arbitration status")
    return {"vin": car.vin, "stock": car.stock, "car_label": f"{car.year} {car.make} {car.model}".strip(),
            "bought_from": car.source, "purchase_price": car.purchase_price,
            "arbitration": str(p.get("sale_arb") or _find(d, "arbitration", "sale arbitration")),
            "notes": str(p.get("sale_arb_notes") or _find(d, "arbitration notes", "sale arbitration notes")),
            "statuses": [s.strip() for s in str(statuses).split(",") if s.strip()],
            "deduction": _money(p.get("sale_arb_deduction") or _find(d, "arbitration deduction", "arb deduction")),
            "review_notes": _find(d, "inventory review notes"),
            "arb_location": str(p.get("sale_arb_location") or _find(d, "arb location notes")),
            "location": str(p.get("kintone_location") or _find(d, "vehicle location")),
            "undone_charges": _money(_find(d, "undone sale charges", "undone sale charge", "undone charges")),
            "sold_on": car.sold_date.isoformat() if car.sold_date else ""}


def _kintone_view(rec: dict) -> dict:
    return {k: rec.get(k) for k in ("arbitration", "notes", "statuses", "review_notes", "arb_location", "location",
                                    "deduction") if rec.get(k) not in (None, "", [])}


def _when(r: dict) -> str:
    """The claim's date for counting: the sale it came from, else when it was arbitrated."""
    return r.get("sale_on") or r.get("arb_on") or ""


def _match(have: list[dict], c: dict) -> dict | None:
    """The row this claim already is: same sale date; or, for a claim with only an arbitration date (claim log),
    the row whose sale was up to 45 days before it (or whose arbitration date is the same)."""
    if c.get("sale_on"):
        hit = next((r for r in have if r["sale_on"] == c["sale_on"]), None)
        if hit is not None:
            return hit
        undated = [r for r in have if not r["sale_on"] and r["arb_on"]
                   and 0 <= (date.fromisoformat(r["arb_on"]) - date.fromisoformat(c["sale_on"])).days <= 45]
        return undated[0] if undated else next((r for r in have if not r["sale_on"] and not r["arb_on"]), None)
    if c.get("arb_on"):
        a = date.fromisoformat(c["arb_on"])
        for r in have:
            if r["arb_on"] == c["arb_on"]:
                return r
        near = [r for r in have if r["sale_on"] and 0 <= (a - date.fromisoformat(r["sale_on"])).days <= 45]
        if near:
            return max(near, key=lambda r: r["sale_on"])
    return next((r for r in have if not r["sale_on"] and not r["arb_on"]), None)


def put(j: "Jimmy", vin: str, c: dict, origin: str, by: str = "Jimmy", car_id: str = "",
        kintone: str | None = None) -> tuple[int, int]:
    """One claim from Kintone or a file into the table: a new row, or the row it already is. Returns (added, changed).
    Fields typed in Jimmy stay; FOLLOW fields take the newest source; the rest only fill blanks."""
    have = rows(j, vin)
    cur = _match(have, c)
    vals = {k: c.get(k) for k in FIELDS if c.get(k) not in (None, "")}
    now = j.now()
    if cur is None:
        key = f"{vin}:{c.get('sale_on') or ('arb ' + c['arb_on'] if c.get('arb_on') else '?')}"
        with j.db.engine.begin() as cx:
            sid = cx.execute(insert(sale_arbs).values(
                ts=now, key=key, vin=vin, car_id=car_id, origin=origin, notes="[]", typed="[]",
                kintone=kintone or "{}", updated=now, updated_by=by, **vals)).inserted_primary_key[0]
        j.db.log("sarb_added", car_id=car_id or None, person=by, actor=by, sale_arbitration=sid, origin=origin,
                 vin=vin, sale_on=vals.get("sale_on", ""), outcome=vals.get("outcome", ""))
        return 1, 0
    new = {k: v for k, v in vals.items() if k not in cur["typed"] and cur.get(k) != v
           and (k in FOLLOW or cur.get(k) in (None, ""))}
    if new.get("outcome") in (PENDING, UNKNOWN) and cur.get("outcome") not in (None, "", PENDING, UNKNOWN):
        del new["outcome"]  # an undecided source never undoes a decided outcome
    if car_id and cur.get("car_id") != car_id:
        new["car_id"] = car_id
    if c.get("sale_on") and not cur["sale_on"]:
        new["key"] = f"{vin}:{c['sale_on']}"
    if kintone is not None and json.loads(kintone) != cur["kintone"]:
        new["kintone"] = kintone
    if origin not in (cur["origin"] or "") and origin != "Kintone":
        new["origin"] = f"{cur['origin']} + {origin}"[:30]
    if not new:
        return 0, 0
    with j.db.engine.begin() as cx:
        cx.execute(sql_update(sale_arbs).where(sale_arbs.c.id == cur["id"]).values(updated=now, **new))
    return 0, 1


def upsert(j: "Jimmy", rec: dict, origin: str, by: str = "Jimmy", car_id: str = "") -> tuple[int, int]:
    """Kintone's claims for one car into the table. Returns (added, changed). Fields typed in Jimmy stay."""
    vin = _vin(rec.get("vin"))
    if not vin:
        return 0, 0
    claims = claims_for(rec, j.today())
    added = changed = 0
    kin = json.dumps(_kintone_view(rec))
    for i, c in enumerate(claims):
        a, ch = put(j, vin, c, origin, by, car_id, kin if i == len(claims) - 1 else None)
        added, changed = added + a, changed + ch
    return added, changed


def sync(j: "Jimmy", snap: Snapshot) -> int:
    """Kintone's open cars with a sale arbitration -> the table (on page view). Returns rows added."""
    n = 0
    for car in snap.cars:
        rec = live_record(car)
        if rec["arbitration"] or "B/W" in rec["notes"] or "UNDONE" in rec["notes"]:
            n += upsert(j, rec, "Kintone", car_id=car.id)[0]
    return n


# ---- the Kintone export (CSV) ---------------------------------------------------------------------
def _text(blob: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return blob.decode(enc)
        except UnicodeDecodeError:
            continue
    return blob.decode("utf-8", errors="replace")


def parse_csv(blob: bytes) -> list[dict]:
    """Kintone Inventory export rows -> one record per VIN. A "Consolidated into #..." twin (A/B stock
    numbers, 01/01/1900 dates) gives way to the car's real row."""
    from .purchase import norm
    rd = csv.reader(io.StringIO(_text(blob)))
    head = next(rd, [])
    cols = [norm(h) for h in head]
    out: dict[str, dict] = {}

    def col(row: list[str], *names: str) -> str:
        for n in names:
            if n in cols:
                i = cols.index(n)
                if i < len(row) and row[i].strip():
                    return row[i].strip()
        return ""

    for row in rd:
        vin = _vin(col(row, "vin"))
        if not vin:
            continue
        statuses = [h[h.index("[") + 1:h.index("]")] for h, v in zip(head, row)
                    if "[" in h and "]" in h and norm(h).startswith(("arb status", "arbitration status")) and v.strip()]
        rec = {"vin": vin, "stock": col(row, "stock number", "stock"),
               "car_label": " ".join(x for x in (col(row, "year"), col(row, "make"), col(row, "model trim", "model")) if x),
               "bought_from": col(row, "source"), "purchase_price": _money(col(row, "purchase price")),
               "arbitration": col(row, "arbitration", "sale arbitration"), "notes": col(row, "arbitration notes"),
               "statuses": statuses, "deduction": _money(col(row, "arbitration deduction")),
               "review_notes": col(row, "inventory review notes"), "arb_location": col(row, "arb location notes"),
               "location": col(row, "vehicle location"),
               "undone_charges": _money(col(row, "undone sale charges")),
               "sold_on": _iso(col(row, "sold date")), "in_stock": _iso(col(row, "in stock"))}
        if rec["purchase_price"] == 0:
            rec["purchase_price"] = None
        twin = "consolidated into" in (col(row, "inventory update") + " " + rec["review_notes"]).lower() \
            or not rec["in_stock"]
        old = out.get(vin)
        if old is None or (old.get("_twin") and not twin):
            rec["_twin"] = twin
            out[vin] = rec
    return list(out.values())


def _maa_outcome(notes: str, arb_on: str, today: date) -> tuple[str, float | None]:
    """The auction's latest note (before "(EARLIER: ...") -> outcome, and the adjustment if one is named."""
    t = (notes or "").upper().split("(EARLIER")[0]
    amt = re.search(r"(?:ADJUSTMENT|GOODWILL)[^$]{0,40}\$\s*([\d,]+(?:\.\d+)?)", t)
    kept = "BUYER BOUGHT" in t or "CLOSED OUT" in t or "CLOSING" in t
    if amt and kept:
        return ADJUSTED, _money(amt.group(1))
    if re.search(r"NOT FALL (?:BACK )?ON YOU|DOES NOT FALL ON|FALLS ON THE AUCTION|ON THE AUCTION", t):
        return DENIED, None
    if re.search(r"WITHDR|UNWIND|UNWOUND|BUYBACK|BUY BACK|BACK IN YOUR DEALER|STOCKED (?:IN |BACK )?(?:UNDER |TO )?YOU"
                 r"|RESTOCKED|STAYS WITH GLENSIDE|BACK TO YOU|STOCKED IN (?:UNDER|AT)|AGREED TO TAKE BACK|MAKING THIS A BW"
                 r"|(?:VEHICLE|TITLE)(?: AND TITLE)? (?:IS )?BACK AT|VEHICLE AT MANHEIM", t):
        return WITHDREW, None
    if "INVALID" in t or "BUYER BOUGHT" in t or "DENIED" in t:
        return DENIED, None
    if "DROPP" in t or "CANCEL" in t:
        return DROPPED, None
    recent = arb_on and (today - date.fromisoformat(arb_on)).days <= 21
    return (PENDING if recent else UNKNOWN), None


def parse_claim_log(blob: bytes, today: date) -> list[dict]:
    """Manheim's arbitration claim log (xlsx, one sheet per rep, one row per claim): Email Sent, Year, Make, Model,
    VIN, [Stock, Sale Date, Arbitration Date, Buyer Name,] B/W Reason, MAA Notes, Fee Date/Note/Amount 1 and 2."""
    import openpyxl
    from datetime import datetime
    from .purchase import norm
    wb = openpyxl.load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
    out = []

    def iso(v: Any) -> str:
        if isinstance(v, datetime):
            return v.date().isoformat()
        if isinstance(v, date):
            return v.isoformat()
        return _iso(v)

    for ws in wb.worksheets:
        it = ws.iter_rows(values_only=True)
        head = [norm(str(h or "")) for h in next(it, [])]
        if "vin" not in head or "maa notes" not in head:
            continue
        for row in it:
            d = {h: v for h, v in zip(head, row) if h}
            vin = _vin(d.get("vin"))
            if len(vin) < 11:
                continue
            arb_on = iso(d.get("arbitration date")) or iso(d.get("email sent et")) or iso(d.get("email sent"))
            notes = str(d.get("maa notes") or "").strip()
            outcome, adj = _maa_outcome(notes, arb_on, today)
            fees, fee_txt = [], []
            for n in ("1", "2", "3"):
                a = d.get(f"fee amount {n}")
                if isinstance(a, (int, float)):
                    fees.append(float(a))
                    fee_txt.append(f"{str(d.get(f'fee note {n}') or 'Fee').strip()} ${a:,.2f}")
            if outcome in (UNKNOWN, PENDING) and any("TRANSPORT" in x.upper() for x in fee_txt):
                outcome = WITHDREW  # we paid to bring it back
            stock = d.get("stock")
            stock = (str(int(stock)) if isinstance(stock, float) else str(stock or "")).strip()
            label = " ".join(str(int(x) if isinstance(x, float) else x).title() for x in
                             (d.get("year"), d.get("make"), d.get("model")) if x)
            why = str(d.get("b w reason") or d.get("bw reason") or "").strip()
            out.append({"vin": vin, "stock": stock, "car_label": label, "sale_on": iso(d.get("sale date")),
                        "arb_on": arb_on, "buyer": str(d.get("buyer name") or "").strip()[:200],
                        "reason": (why + ("\n\nManheim: " + notes if notes else "")
                                   + ("\n\nFees: " + "; ".join(fee_txt) if fee_txt else ""))[:2000],
                        "reason_type": reason_type(why) if reason_type(why) != "Other" else _guess_type(why + " " + notes),
                        "outcome": outcome, "adjustment": adj,
                        "charges": round(sum(fees), 2) if fees else None, "sale_where": "Manheim"})
    return out


def _guess_type(text: str) -> str:
    t = text.upper()
    for words, r in ((("FRAME", "STRUCTURAL", "RAIL", "UNIBODY", "ROCKER", "CROSSMEMBER"), "Structural"),
                     (("TITLE",), "Title"), (("CR ", "CONDITION REPORT", "NOT AS CR", "NOT ANNOUNCED"), "CR"),
                     (("TRANS", "ENGINE", "MOTOR", "CODE", "NOISE", "LEAK", "DIFFERENTIAL", "STEERING", "ABS", "BRAKE",
                       "TURBO", "TIMING", "SHUDDER", "CEL", "OIL", "COOLANT", "SUSPENSION", "4WD", "AWD", "TRANSFER"),
                      "Mechanical"),
                     (("PAINT", "DENT", "SCRATCH", "SEAT", "INTERIOR", "STAIN", "TIRE", "GLASS", "WINDSHIELD"),
                      "Condition")):
        if any(w in t for w in words):
            return r
    return "Other"


def import_claim_log(j: "Jimmy", snap: Snapshot, by: str, filename: str, blob: bytes) -> str:
    try:
        claims = parse_claim_log(blob, j.today())
    except Exception as e:  # noqa: BLE001  (a bad workbook must not take the page down)
        return f"Couldn't read that workbook: {str(e)[:200]}"
    if not claims:
        return "No claims with a VIN and MAA Notes in that workbook."
    cars = {_vin(c.vin): c for c in snap.cars}
    added = changed = 0
    for c in claims:
        car = cars.get(c["vin"])
        if car is not None:
            c.update({k: v for k, v in (("stock", car.stock), ("bought_from", car.source),
                                         ("purchase_price", car.purchase_price)) if v})
        a, ch = put(j, c.pop("vin"), c, "Claim log", by, car.id if car else "")
        added, changed = added + a, changed + ch
    j.db.put(LAST, json.dumps({"file": filename[:120], "by": by, "on": j.now().isoformat(), "cars": len(claims),
                               "added": added, "changed": changed}))
    j.db.log("sarb_import", person=by, actor=by, file=filename[:120], claims=len(claims), added=added, changed=changed)
    return f"Read {len(claims)} claims from the claim log: {added} new, {changed} matched to claims already here."


LAST = "salearb_import:last"


def import_csv(j: "Jimmy", snap: Snapshot, by: str, filename: str, blob: bytes) -> str:
    try:
        recs = parse_csv(blob)
    except (csv.Error, ValueError) as e:
        return f"Couldn't read that file: {e}"
    if not recs:
        return "No cars with a VIN in that file."
    cars = {_vin(c.vin): c for c in snap.cars}
    added = changed = cars_with = 0
    for rec in recs:
        car = cars.get(rec["vin"])
        a, c = upsert(j, rec, "Kintone export", by, car.id if car else "")
        added, changed = added + a, changed + c
        cars_with += 1 if claims_for(rec, j.today()) else 0
    j.db.put(LAST, json.dumps({"file": filename[:120], "by": by, "on": j.now().isoformat(), "cars": cars_with,
                               "added": added, "changed": changed}))
    j.db.log("sarb_import", person=by, actor=by, file=filename[:120], cars=cars_with, added=added, changed=changed)
    return f"Imported {cars_with} cars: {added} new claims, {changed} updated."


# ---- money ------------------------------------------------------------------------------------------
def daily_cost(j: "Jimmy") -> float:
    return j.cfg.daily_overhead_cost + j.cfg.daily_interest_cost


def _d(s: str | None) -> date | None:
    try:
        return date.fromisoformat(s) if s else None
    except ValueError:
        return None


def impact(j: "Jimmy", r: dict, car: Car | None, cost_lines: list[dict] | None = None) -> dict[str, Any]:
    """What one claim cost: charges, adjustment, repairs, lower resale, holding days x daily cost."""
    back = r["outcome"] == WITHDREW
    ret, resold = _d(r["returned_on"] or r["sale_on"] or r["arb_on"]), _d(r["resale_on"])
    repairs, repairs_from = r["repairs"], "typed"
    if repairs is None and back and ret and car is not None:
        from . import costs
        ls = cost_lines if cost_lines is not None else costs.lines(j, car.id)
        got = [x["amount"] or 0 for x in ls if x.get("status") != "void" and x.get("paid_on")
               and ret <= (_d(x["paid_on"]) or ret) and (resold is None or (_d(x["paid_on"]) or ret) <= resold)
               and x.get("kind") != "Undone"]
        repairs, repairs_from = (round(sum(got), 2), "cost lines") if got else (None, "")
    drop = None
    if back and r["sale_price"] is not None and r["resale_price"] is not None:
        drop = max(0.0, round(r["sale_price"] - r["resale_price"], 2))
    days = None
    if back and ret:
        end = resold or (j.today() if car is not None else None)
        days = max(0, (end - ret).days) if end else None
    hold = round(days * daily_cost(j), 2) if days is not None else None
    parts = {"charges": r["charges"], "adjustment": r["adjustment"] if r["outcome"] != DENIED else None,
             "repairs": repairs, "drop": drop, "hold": hold}
    return {**parts, "days": days, "repairs_from": repairs_from, "still_back": back and resold is None and car is not None,
            "total": round(sum(v or 0 for v in parts.values()), 2)}


# ---- editing ---------------------------------------------------------------------------------------
def add_note(j: "Jimmy", sid: int, by: str, text: str) -> None:
    r = get(j, sid)
    text = (text or "").strip()[:2000]
    if r is None or not text:
        return
    notes = r["notes"] + [{"on": j.now().isoformat(), "by": by, "text": text}]
    with j.db.engine.begin() as c:
        c.execute(sql_update(sale_arbs).where(sale_arbs.c.id == sid).values(notes=json.dumps(notes), updated=j.now(),
                                                                            updated_by=by))
    j.db.log("sarb_note", car_id=r["car_id"] or None, person=by, actor=by, sale_arbitration=sid, text=text)


def _clean(k: str, v: str) -> Any:
    v = (v or "").strip()
    if k in MONEY:
        if v and _money(v) is None:
            raise ValueError(f"{k.replace('_', ' ')} should be dollars, like 650")
        return _money(v)
    if k in DATES:
        out = _iso(v)
        if v and not out:
            raise ValueError(f"{k.replace('_', ' ')} should be a date")
        return out
    if k == "outcome" and v not in OUTCOMES:
        raise ValueError("pick an outcome from the list")
    return v[:2000]


def update(j: "Jimmy", sid: int, by: str, form: dict[str, str]) -> str:
    r = get(j, sid)
    if r is None:
        return "That claim is gone."
    new: dict[str, Any] = {}
    try:
        for k in EDITABLE:
            if k in form:
                v = _clean(k, form[k])
                if v != (r.get(k) if r.get(k) is not None else ("" if k not in MONEY else None)):
                    new[k] = v
    except ValueError as e:
        return f"Not saved: {e}."
    if new:
        typed = sorted(set(r["typed"]) | (set(new) - {"assigned_to"}))
        with j.db.engine.begin() as c:
            c.execute(sql_update(sale_arbs).where(sale_arbs.c.id == sid).values(
                updated=j.now(), updated_by=by, typed=json.dumps(typed), **new))
        j.db.log("sarb_updated", car_id=r["car_id"] or None, person=by, actor=by, sale_arbitration=sid,
                 changes={k: v for k, v in new.items()})
    add_note(j, sid, by, form.get("note", ""))
    return "Saved." if new or form.get("note", "").strip() else "Nothing changed."


def assignee(j: "Jimmy", snap: Snapshot, r: dict) -> Person | None:
    """The row's Assigned to, else whoever has the Sale ARB role, else the escalation owner."""
    if r.get("assigned_to"):
        p = snap.person(r["assigned_to"])
        if p is not None and p.kind == "team" and p.contact_status != "Inactive":
            return p
    hs = handlers(j, snap)
    return hs[0] if hs else snap.person(j.cfg.escalation_owner)


def log_claim(j: "Jimmy", snap: Snapshot, p: Any, form: dict[str, str]) -> str:
    from .arbitration import find_car
    car = find_car(snap, form.get("car", ""))
    if car is None:
        return "No car in Kintone with that stock number or VIN."
    try:
        sale_on = _clean("sale_on", form.get("sale_on", "")) or j.today().isoformat()
    except ValueError as e:
        return f"Not saved: {e}."
    key = f"{_vin(car.vin)}:{sale_on}"
    if any(r["key"] == key for r in rows(j, car.vin)):
        return f"{car.stock} already has a claim from the {sale_on} sale. Change it below."
    now = j.now()
    who = assignee(j, snap, {})
    with j.db.engine.begin() as c:
        sid = c.execute(insert(sale_arbs).values(
            ts=now, key=key, vin=_vin(car.vin), car_id=car.id, stock=car.stock,
            car_label=f"{car.year} {car.make} {car.model}".strip(), bought_from=car.source,
            purchase_price=car.purchase_price, sale_on=sale_on, outcome=PENDING, origin="Jimmy", notes="[]",
            typed="[]", kintone="{}", assigned_to=who.name if who else "", updated=now,
            updated_by=p.name)).inserted_primary_key[0]
    j.db.log("sarb_added", car_id=car.id, person=p.name, actor=p.name, sale_arbitration=sid, origin="Jimmy",
             vin=_vin(car.vin), sale_on=sale_on)
    rest = {k: v for k, v in form.items() if k in EDITABLE and k != "sale_on" and v.strip()}
    msg = update(j, sid, p.name, {**rest, "outcome": form.get("outcome") or PENDING, "note": form.get("note", "")})
    from . import arbintel
    arbintel.kick(j, sid)
    return f"{car.stock} is on the list." + ("" if msg in ("Saved.", "Nothing changed.") else f" {msg}")


def act(j: "Jimmy", snap: Snapshot, p: Any, form: dict[str, str]) -> str:
    if not can_edit(j, p):
        return "Only owners, managers and whoever has the Sale ARB role can change Sales ARB."
    what = form.get("action", "")
    if what == "add":
        return log_claim(j, snap, p, form)
    if what == "save" and str(form.get("id", "")).isdigit():
        return update(j, int(form["id"]), p.name, form)
    return "Nothing changed."


# ---- the list on a person's page ---------------------------------------------------------------------
def tasks(j: "Jimmy", snap: Snapshot, p: Person) -> list:
    """A Pending claim sits on the assignee's list until it has an outcome."""
    from . import arbintel, todo
    out = []
    mine = [r for r in rows(j) if r["outcome"] == PENDING and (who := assignee(j, snap, r)) is not None and who.name == p.name]
    intel = arbintel.latest(j, [r["id"] for r in mine])
    for r in mine:
        label = f"{r['stock'] or r['vin'][-6:]} {r['car_label'] or ''}".strip()
        detail = (f"A buyer arbitrated it{' from the ' + _date_txt(r['sale_on']) + ' sale' if r['sale_on'] else ''}"
                  f"{' (' + r['reason_type'] + ')' if r['reason_type'] else ''}"
                  f"{': ' + (r['reason'] or '')[:140] if r['reason'] else ''}. Answer the claim, then set the outcome "
                  "on Sales ARB.")
        if says := arbintel.line(intel.get(r["id"])):
            detail = f"{says} {detail}"
        out.append(todo.Task(f"sarb:{r['id']}", "Sale arbitration", label, detail,
                             [("open", "Open Sales ARB")], href=f"/dashboard/salearb#s{r['id']}", urgent=True))
    return out


# ---- showing it ---------------------------------------------------------------------------------------
def _m(x: float | None) -> str:
    return "" if x is None else (f"${x:,.0f}" if abs(x - round(x)) < 0.005 else f"${x:,.2f}")


def _m0(x: float | None) -> str:
    """Whole dollars, for totals."""
    return "" if x is None else f"${x:,.0f}"


def _date_txt(s: str | None) -> str:
    d = _d(s)
    return f"{d.month}/{d.day}/{d.year % 100:02d}" if d else ""


def _badge(outcome: str) -> str:
    return f"<span class='tag {TAG.get(outcome, '')}'>{escape(outcome or '?')}</span>"


CSS = (".sarb td,.sarb th{padding:6px 8px;border-bottom:1px solid #eee;vertical-align:top;font-size:14px}"
       ".sarb th{text-align:left;font-size:12px;color:#555}.sarb .num{text-align:right;white-space:nowrap}"
       ".sarb table{border-collapse:collapse;width:100%}.sarb .scroll{overflow-x:auto}"
       ".sarb input,.sarb select,.sarb textarea{font:inherit;padding:6px;border:1px solid #ccc;border-radius:6px;box-sizing:border-box}"
       ".sarb .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:8px 0}"
       ".sarb .grid label{font-size:12px;color:#555;font-weight:600;display:block}.sarb .grid input,.sarb .grid select{width:100%}"
       ".sarb .tot{display:flex;gap:22px;flex-wrap:wrap}.sarb .tot b{font-size:22px;display:block}"
       ".sarb details.claim{border-top:1px solid #eee;padding:6px 0}.sarb summary{cursor:pointer}"
       ".sarb .bar{background:#e9ecef;border-radius:4px;height:14px;min-width:2px}"
       ".sarb .bar i{display:block;height:14px;border-radius:4px;background:#c62828}"
       ".sarb .two{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}"
       ".sarb .pre{white-space:pre-wrap;font-size:13px;color:#444}.sarbn{margin:6px 0 0;padding-left:18px;font-size:13px}")


def _notes_html(r: dict) -> str:
    if not r["notes"]:
        return ""
    lis = "".join(f"<li><b>{escape(n.get('by', ''))}</b> {escape(str(n.get('on', ''))[:10])}: {escape(n.get('text', ''))}</li>"
                  for n in reversed(r["notes"]))
    return f"<ul class=sarbn>{lis}</ul>"


def _impact_line(im: dict) -> str:
    bits = [(im["charges"], "undone charges"), (im["adjustment"], "adjustment"), (im["repairs"], "repairs after"),
            (im["drop"], "lower resale"), (im["hold"], f"holding ({im['days']} days back)" if im["days"] is not None else "")]
    return " + ".join(f"{_m(v)} {t}" for v, t in bits if v) or "No costs recorded yet"


def _claims(j: "Jimmy", snap: Snapshot) -> tuple[list[tuple[dict, Car | None, dict]], dict[str, Car]]:
    from . import costs
    cars = {_vin(c.vin): c for c in snap.cars}
    out = []
    lines_by: dict[str, list[dict]] = {}
    for x in costs.lines(j):
        lines_by.setdefault(x.get("car_id") or "", []).append(x)
    for r in rows(j):
        car = cars.get(r["vin"])
        out.append((r, car, impact(j, r, car, lines_by.get(car.id, []) if car else [])))
    return out, cars


def car_section(j: "Jimmy", car: Car, viewer: Any, base: str = "", me: str = "") -> str:
    """Car page: the car's sale arbitrations and what they cost. Team only, never vendors."""
    from . import purchase
    if not purchase.visible(viewer):
        return ""
    rs = rows(j, car.vin)
    if not rs:
        return ""
    ims = [(r, impact(j, r, car)) for r in rs]
    trs = "".join(
        f"<tr><td>{escape(_date_txt(r['sale_on']) or ('ARB ' + _date_txt(r['arb_on']) if r['arb_on'] else '?'))}</td><td>{_badge(r['outcome'])}</td>"
        f"<td>{escape(r['reason_type'] or '')}</td><td class=num><b>{_m(im['total'])}</b><br><small>"
        f"{escape(_impact_line(im))}</small></td></tr>" for r, im in ims)
    total = sum(im["total"] for _, im in ims)
    from . import arbintel
    link = ("<p style='margin:8px 0 0'><a href='/dashboard/salearb#v" + escape(_vin(car.vin)) + "'>Open Sales ARB</a></p>"
            if viewer is not None and getattr(viewer, "kind", "") == "team" and ((viewer.role or "").lower() in
            ("owner", "manager", "billing") or handles(j, viewer)) else "")
    return (f"<h2 id=salearb>Sales ARB</h2><div class='card sarb' style='border-left:4px solid #c62828'>"
            f"<style>{CSS}</style><p style='margin-top:0'>Arbitrated <b>{len(rs)}</b> time{'s' if len(rs) != 1 else ''} "
            f"after we sold it. Cost so far: <b>{_m(total)}</b>.</p><div class=scroll><table><tr><th>Sale</th>"
            f"<th>Outcome</th><th>Why</th><th class=num>Cost</th></tr>{trs}</table></div>{arbintel.car_card(j, rs)}{link}</div>")


def _month_key(s: str) -> str:
    return s[:7] if s else ""


def render(j: "Jimmy", snap: Snapshot, flash: str = "", p: Any = None, show: str = "", q: str = "") -> str:
    from . import carpage
    from .dashboard import page
    try:
        sync(j, snap)
    except Exception as e:  # noqa: BLE001  (a Kintone oddity must never take the page down)
        j.db.log("sarb_sync_error", error=str(e)[:300])
    claims, _cars = _claims(j, snap)
    from . import arbintel
    intel = arbintel.latest(j, [r["id"] for r, _c, _im in claims])
    today = j.today()
    edit = p is None or can_edit(j, p)
    year_ago = (today - timedelta(days=365)).isoformat()
    last12 = [(r, c, im) for r, c, im in claims if _when(r) >= year_ago]
    this_month = [x for x in claims if _month_key(_when(x[0])) == today.isoformat()[:7]]
    pending = [x for x in claims if x[0]["outcome"] == PENDING]
    back_now = {}
    for r, c, im in claims:
        if im["still_back"]:
            back_now[r["vin"]] = (r, c)
    tied = sum((c.purchase_price or r["purchase_price"] or 0) for r, c in back_now.values())
    imp12 = sum(im["total"] for _, _, im in last12)
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    top = (f"<div class=card><div class=tot>"
           f"<div><b>{len(last12)}</b>claims, last 12 months</div><div><b>{len(this_month)}</b>this month</div>"
           f"<div><b style='color:#c62828'>{_m0(imp12)}</b>cost, last 12 months</div>"
           f"<div><b>{_m0(imp12 / len(last12)) if last12 else '-'}</b>per claim</div>"
           f"<div><b>{len(back_now)}</b>cars back in stock<br><small>{_m0(tied)} bought for · "
           f"{_m(len(back_now) * daily_cost(j))} a day to hold</small></div>"
           f"<div><b style='color:{'#c62828' if pending else 'inherit'}'>{len(pending)}</b>pending</div></div>"
           "<p class=muted style='margin:8px 0 0'>Cars a buyer arbitrated after we sold them. Cost = undone sale charges + "
           "any price adjustment + repairs after it came back + a lower resale price + holding cost while it's back "
           f"(${daily_cost(j):g} a day per car). Read from Kintone's Arbitration fields, the Kintone export below, or "
           "typed here; anything typed here wins.</p>"
           "<p style='margin:8px 0 0;font-size:14px'><b>Sale ARB role:</b> "
           + (escape(", ".join(x.name for x in handlers(j, snap))) or
              "<b style='color:#c62828'>nobody yet</b>, so pending claims go to the escalation owner")
           + ". <a href='/dashboard/people'>Set it on Settings &gt; People</a> (tick Sale ARB). They can sign in to this "
           "page only.</p></div>")

    # by month, last 12
    months = []
    d = today.replace(day=1)
    for _ in range(12):
        months.append(d.isoformat()[:7])
        d = (d - timedelta(days=1)).replace(day=1)
    months.reverse()
    by_m = {m: [0, 0.0] for m in months}
    for r, _c, im in claims:
        k = _month_key(_when(r))
        if k in by_m:
            by_m[k][0] += 1
            by_m[k][1] += im["total"]
    peak = max((v[1] for v in by_m.values()), default=0) or 1
    mrows = "".join(
        f"<tr><td>{date.fromisoformat(m + '-01').strftime('%b %Y')}</td><td class=num>{v[0]}</td>"
        f"<td style='width:50%'><div class=bar><i style='width:{100 * v[1] / peak:.1f}%'></i></div></td>"
        f"<td class=num>{_m0(v[1])}</td></tr>" for m, v in by_m.items())
    by_y: dict[str, list] = {}
    for r, _c, im in claims:
        y = _when(r)[:4] or "No date"
        by_y.setdefault(y, [0, 0.0, 0])
        by_y[y][0] += 1
        by_y[y][1] += im["total"]
        by_y[y][2] += r["outcome"] == WITHDREW
    yrows = "".join(f"<tr><td>{escape(y)}</td><td class=num>{v[0]}</td><td class=num>{v[2]}</td><td class=num>{_m0(v[1])}</td>"
                    f"<td class=num>{_m0(v[1] / v[0]) if v[0] else ''}</td></tr>"
                    for y, v in sorted(by_y.items(), reverse=True))
    year_card = (f"<div class=card><h3 style='margin-top:0'>By year (all {len(claims)} claims, "
                 f"{_m0(sum(im['total'] for _, _, im in claims))})</h3><table><tr><th>Year</th><th class=num>Claims</th>"
                 f"<th class=num>Cars back</th><th class=num>Cost</th><th class=num>Per claim</th></tr>{yrows}</table></div>"
                 ) if by_y else ""
    month_card = year_card + (f"<div class=card><h3 style='margin-top:0'>By month, last 12 (month of the sale, else of the claim)</h3><table><tr><th>Month</th>"
                  f"<th class=num>Claims</th><th>Cost</th><th></th></tr>{mrows}</table></div>")

    def group(title: str, keyf: Any) -> str:
        g: dict[str, list] = {}
        for r, c, im in claims:
            for k in keyf(r, c):
                g.setdefault(k or "Not recorded", [0, 0.0])
                g[k or "Not recorded"][0] += 1
                g[k or "Not recorded"][1] += im["total"]
        trs = "".join(f"<tr><td>{escape(k)}</td><td class=num>{v[0]}</td><td class=num>{_m0(v[1])}</td></tr>"
                      for k, v in sorted(g.items(), key=lambda kv: (-kv[1][1], -kv[1][0])))
        return (f"<div class=card><h3 style='margin-top:0'>{title}</h3><table><tr><th></th><th class=num>Claims</th>"
                f"<th class=num>Cost</th></tr>{trs or '<tr><td colspan=3>None yet</td></tr>'}</table></div>")
    why = group("Why", lambda r, c: [s.strip() for s in (r["reason_type"] or "").split(",")] or [""])
    src = group("Where we bought it", lambda r, c: [((c.source if c else "") or r["bought_from"] or "Not known (older claims)").strip().title()])
    outc = group("Outcome", lambda r, c: [r["outcome"] or ""])
    breakdown = f"<div class=two>{why}{src}{outc}</div>"

    # cars, costliest first (pending on top)
    team = sorted({x.name for x in snap.team if x.contact_status != "Inactive"})
    by_car: dict[str, list] = {}
    for x in claims:
        by_car.setdefault(x[0]["vin"], []).append(x)

    from . import cameback
    recent = (j.today() - timedelta(days=BACK_DAYS)).isoformat()
    newest = [max((x[0] for x in xs), key=lambda r: (_when(r), r["id"])) for xs in by_car.values()]
    returned = {r["id"] for r in newest if r["outcome"] == WITHDREW and not r["resale_on"] and (r["returned_on"] or _when(r)) >= recent}

    def claim_html(r: dict, c: Car | None, im: dict) -> str:
        val = lambda k: "" if r.get(k) is None else (f"{r[k]:g}" if isinstance(r[k], float) else escape(str(r[k]), quote=True))  # noqa: E731
        opts = "".join(f"<option{' selected' if o == r['outcome'] else ''}>{o}</option>" for o in OUTCOMES)
        names = sorted(set(team) | ({r["assigned_to"]} - {"", None}))
        who = "<option value=''>Not assigned</option>" + "".join(
            f"<option value='{escape(n, quote=True)}'{' selected' if n == r['assigned_to'] else ''}>{escape(n)}</option>"
            for n in names)
        rep_hint = f" (blank = cost lines: {_m(im['repairs'])})" if im["repairs_from"] == "cost lines" else ""
        form = (f"<form method=post action='/dashboard/salearb'><input type=hidden name=action value=save>"
                f"<input type=hidden name=id value={r['id']}><div class=grid>"
                f"<div><label>Outcome</label><select name=outcome>{opts}</select></div>"
                f"<div><label>Assigned to</label><select name=assigned_to>{who}</select></div>"
                f"<div><label>Sale date</label><input type=date name=sale_on value='{val('sale_on')}'></div>"
                f"<div><label>Sold at</label><input name=sale_where value='{val('sale_where')}'></div>"
                f"<div><label>Sale price</label><input name=sale_price inputmode=decimal value='{val('sale_price')}'></div>"
                f"<div><label>Buyer</label><input name=buyer value='{val('buyer')}'></div>"
                f"<div><label>Claim #</label><input name=claim_no value='{val('claim_no')}'></div>"
                f"<div><label>Why (type)</label><input name=reason_type list=sarbreasons value='{val('reason_type')}'></div>"
                f"<div><label>Bought back on</label><input type=date name=returned_on value='{val('returned_on')}'></div>"
                f"<div><label>Undone sale charges</label><input name=charges inputmode=decimal value='{val('charges')}'></div>"
                f"<div><label>Adjustment given</label><input name=adjustment inputmode=decimal value='{val('adjustment')}'></div>"
                f"<div><label>Repairs after{rep_hint}</label><input name=repairs inputmode=decimal value='{val('repairs')}'></div>"
                f"<div><label>Resold on</label><input type=date name=resale_on value='{val('resale_on')}'></div>"
                f"<div><label>Resale price</label><input name=resale_price inputmode=decimal value='{val('resale_price')}'></div>"
                f"</div><label style='font-size:12px;color:#555;font-weight:600'>What the buyer said</label>"
                f"<textarea name=reason rows=2 style='width:100%'>{escape(r['reason'] or '')}</textarea>"
                "<label style='font-size:12px;color:#555;font-weight:600'>Add a note</label>"
                "<textarea name=note rows=2 style='width:100%'></textarea><button>Save</button></form>") if edit else ""
        from . import arbmail
        head = (f"<summary><b>{escape(_date_txt(r['sale_on']) or ('ARB ' + _date_txt(r['arb_on']) if r['arb_on'] else 'No date'))}</b> {escape(r['sale_where'] or '')}"
                f"{' ' + _m(r['sale_price']) if r['sale_price'] is not None else ''} {_badge(r['outcome'])} "
                f"{escape(r['reason_type'] or '')} · <b>{_m(im['total'])}</b> <small class=muted>{escape(_impact_line(im))}"
                f"</small>{' · ' + escape(r['assigned_to']) if r['outcome'] == PENDING and r['assigned_to'] else ''}"
                f"{arbmail.tag(j, 'sale', r['id'])}</summary>")
        extra = ""
        if r["buyer"] or r["claim_no"]:
            extra += f"<p class=muted style='margin:4px 0'>Buyer {escape(r['buyer'] or '?')} · claim {escape(r['claim_no'] or '?')}</p>"
        if r["reason"]:
            extra += f"<p class=pre style='margin:4px 0'>{escape(r['reason'][:600])}</p>"
        if r["id"] in returned:  # the sale was undone lately: the way to put the car back in stock (cameback.py)
            extra += cameback.link(snap, r["vin"], r["stock"] or "", lambda x: "/dashboard" + carpage.path(j.cfg, x))
        extra += arbintel.box(j, r, intel.get(r["id"]), edit, car_link=True)
        return (f"<details class=claim id=s{r['id']}{' open' if r['outcome'] == PENDING else ''}>{head}{extra}{form}"
                f"{_notes_html(r)}</details>")

    def car_html(vin: str, xs: list) -> str:
        r0, c, _ = xs[-1]
        total = sum(im["total"] for _, _, im in xs)
        name = (f"<a href='/dashboard{escape(carpage.path(j.cfg, c))}#salearb'><b>{escape(c.stock or vin[-6:])}</b></a>"
                if c else f"<b>{escape(r0['stock'] or vin[-6:])}</b>")
        label = (f"{c.year} {c.make} {c.model}" if c else r0["car_label"]) or ""
        k = next((x[0]["kintone"] for x in reversed(xs) if x[0]["kintone"]), {})
        where = k.get("location") or ""
        status = ("<span class='tag warn'>back in stock</span>" if any(im["still_back"] for _, _, im in xs) else
                  "" if c else "<span class=muted>not in Kintone's open cars</span>")
        bought = (c.source if c else r0["bought_from"]) or "?"
        price = (c.purchase_price if c else None) or r0["purchase_price"]
        kin = ""
        if k:
            kin = ("<details style='margin-top:4px'><summary class=muted>Kintone's arbitration fields</summary><div class=pre>"
                   + escape("\n".join(f"{a}: {', '.join(v) if isinstance(v, list) else v}" for a, v in (
                       ("Arbitration", k.get("arbitration")), ("ARB status", k.get("statuses")),
                       ("Arbitration deduction", k.get("deduction")), ("ARB location notes", k.get("arb_location")),
                       ("Inventory review notes", k.get("review_notes")), ("Arbitration notes", k.get("notes"))) if v))
                   + "</div></details>")
        return (f"<div class=card id=v{escape(vin)}><div style='display:flex;justify-content:space-between;gap:10px;"
                f"flex-wrap:wrap'><div>{name} <small>{escape(label)}<br>Bought from {escape(bought)}"
                f"{' for ' + _m(price) if price else ''}{' · now: ' + escape(where) if where else ''}</small> {status}</div>"
                f"<div style='text-align:right'><b style='font-size:20px;color:#c62828'>{_m0(total)}</b><br><small>"
                f"{len(xs)} claim{'s' if len(xs) != 1 else ''}</small></div></div>"
                + "".join(claim_html(*x) for x in xs) + kin + "</div>")

    order = sorted(by_car.items(), key=lambda kv: (not any(x[0]["outcome"] == PENDING for x in kv[1]),
                                                   -sum(x[2]["total"] for x in kv[1])))
    TOP = 40  # the page stays quick with years of claims: pending, cars back in stock, then the costliest
    ql = (q or "").strip().upper()
    if ql:
        pick = [(v, xs) for v, xs in order if ql in v or any(
            ql in " ".join(str(x[0].get(k) or "") for k in ("stock", "car_label", "buyer", "reason")).upper() for x in xs)]
        what = f"matching \"{escape(q)}\" ({len(pick)})"
    elif show == "all":
        pick, what = order, f"all {len(order)}"
    else:
        pick = [kv for i, kv in enumerate(order) if i < TOP or any(x[0]["outcome"] == PENDING or x[2]["still_back"]
                                                                  for x in kv[1])]
        what = f"{len(pick)} of {len(order)}: pending, back in stock, then costliest"
    finder = ("<form method=get action='/dashboard/salearb' style='display:flex;gap:8px;flex-wrap:wrap;margin:8px 0'>"
              f"<input name=q value='{escape(q or '', quote=True)}' placeholder='Stock, VIN, model or buyer' style='flex:1;min-width:200px'>"
              "<button>Find</button>"
              + ("<a href='/dashboard/salearb' style='align-self:center'>Back to the top cars</a>" if ql or show == "all" else
                 f"<a href='/dashboard/salearb?show=all#cars' style='align-self:center'>Show all {len(order)}</a>")
              + "</form>")
    cars_sec = (f"<h3 id=cars>Cars, costliest first ({what})</h3>{finder}" + "".join(car_html(v, xs) for v, xs in pick)
                if by_car else "<div class=card><p>No sale arbitrations yet. Upload Kintone's export below, or log one.</p></div>")
    dl = "<datalist id=sarbreasons>" + "".join(f"<option>{r}</option>" for r in REASONS) + "</datalist>"
    add = ("<div class=card><h3 style='margin-top:0'>Log a sale arbitration</h3><p class=muted>A buyer arbitrated a car "
           "we sold. It goes on the list as Pending and on the assignee's list until it has an outcome (no texts).</p>"
           "<form method=post action='/dashboard/salearb'><input type=hidden name=action value=add><div class=grid>"
           "<div><label>Stock or VIN</label><input name=car required></div>"
           "<div><label>Sale date</label><input type=date name=sale_on></div>"
           "<div><label>Sold at</label><input name=sale_where placeholder='Manheim PA 8-57'></div>"
           "<div><label>Sale price</label><input name=sale_price inputmode=decimal></div>"
           "<div><label>Buyer</label><input name=buyer></div><div><label>Claim #</label><input name=claim_no></div>"
           "<div><label>Why (type)</label><input name=reason_type list=sarbreasons></div></div>"
           "<textarea name=reason rows=2 style='width:100%' placeholder='What the buyer says is wrong'></textarea>"
           "<button>Put it on the list</button></form></div>") if edit else ""
    last = json.loads(j.db.get(LAST) or "{}")
    imp = ("<div class=card><h3 style='margin-top:0'>Import from Kintone or the claim log</h3><p class=muted>Upload an "
           "Inventory export (CSV) with Arbitration, Arbitration Notes, ARB Status and the car columns, or the auction's "
           "ARB claim log (.xlsx: VIN, B/W Reason, MAA Notes, fees). A claim already here is matched, not added twice. Cars that have sold since stay on "
           "this page. Uploading again updates those cars; nothing typed here is overwritten and nothing is written to "
           "Kintone.</p><form method=post action='/dashboard/salearb/import' enctype='multipart/form-data'>"
           "<input type=file name=file accept='.csv,text/csv,.xlsx' required> <button>Import</button></form>"
           + (f"<p class=muted>Last upload: {escape(last.get('file', ''))} by {escape(last.get('by', ''))} on "
              f"{escape(str(last.get('on', ''))[:10])}: {last.get('cars', 0)} cars, {last.get('added', 0)} new claims, "
              f"{last.get('changed', 0)} updated.</p>" if last else "") + "</div>") if p is None or can_import(p) else ""
    from . import training
    body = (f"<style>{CSS}{arbintel.CSS}</style><div class=sarb>{fl}{training.page_link('salesarb')}{top}{month_card}{breakdown}{cars_sec}{add}{imp}{dl}</div>")
    return page("Sales ARB", "Glenside Auto Sales · cars a buyer arbitrated after we sold them, and what they cost", body)


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Sales ARB, and its Kintone export upload."""
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt

    @app.get("/dashboard/salearb", response_class=HTMLResponse)
    def sarb_get(req: Request, msg: str = "", show: str = "", q: str = "") -> str:
        snap, u = need(req)
        return adapt(j, render(j, snap, msg, u.person, show, q), u, "/salearb")

    @app.post("/dashboard/salearb")
    async def sarb_post(req: Request) -> Response:
        snap, u = need(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "salearb", form, req)
        msg = act(j, snap, u.person, form)
        anchor = f"#s{form['id']}" if form.get("action") == "save" and str(form.get("id", "")).isdigit() else ""
        return go("/dashboard/salearb" + anchor, msg)

    @app.post("/dashboard/salearb/import")
    async def sarb_import(req: Request) -> Response:
        snap, u = need(req)
        if not can_import(u.person):
            return go("/dashboard/salearb", "Only owners and managers can import.")
        form = await req.form()
        f = form.get("file")
        if f is None or not hasattr(f, "read"):
            return go("/dashboard/salearb", "Pick the CSV file first.")
        blob = await f.read()
        if len(blob) > 20 * 1024 * 1024:
            return go("/dashboard/salearb", "That file is over 20 MB.")
        name = getattr(f, "filename", "") or "export.csv"
        edited(u, "salearb", {"action": "import", "file": name}, req)
        if blob[:2] == b"PK":  # an .xlsx workbook: the auction's arbitration claim log
            return go("/dashboard/salearb", import_claim_log(j, snap, u.name, name, blob))
        return go("/dashboard/salearb", import_csv(j, snap, u.name, name, blob))
