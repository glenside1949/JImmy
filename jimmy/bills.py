"""Invoices, estimates and statements forwarded to Jimmy (Marc, Dec 14: "we get people
texting us images with invoices. We get emails with invoices and statements, bill.com has
some ... it would be [filed] to the car").

How it works
  * Anyone forwards the paper: a photo or screenshot texted to Jimmy's number, an email
    with the PDF or photo attached to Jimmy's address, or an upload on the dashboard
    (Office > Invoices). Bill.com can feed the same door later: ingest(source="billcom").
  * Claude reads the whole page once (brain.read_bill): vendor, invoice number, date,
    total, and one line per car (year, make, model, the stock number or VIN characters
    written for it, amount). Crossed-out values: the rewritten value is used. A number at
    the top that equals the sum of the lines is the total, not an invoice number.
  * Each line is matched to a car (match_line): the written ID against the stock number
    and the end of the VIN, then year/make/model as a check. Handwriting slips (S/5, O/0,
    I/1, B/8...) count when year and make agree. Anything Jimmy isn't sure of goes to a
    person, never a guess (Marc: "five cars listed and only four matched ... a to-do to
    somebody, possibly whoever uploaded it. They have to figure it out").
  * Filed lines show on the car page under "Invoices and bills" with the original image.
    For an invoice whose vendor has a recon step on that car, the step gets the invoice
    amount and Bill Status "Received" (only when Jimmy is live; read-only writes nothing
    to Kintone). An amount over the step's approved estimate, or a bill with no approved
    estimate, is flagged for the step's manager. Jimmy never approves a bill.
  * Nothing is filed twice (Marc: "logic so that it did not duplicate"):
      - the same file again (same SHA-256)                   -> "already have it", nothing filed;
      - the same vendor + invoice number                      -> duplicate, nothing filed;
      - no number, but same vendor + total + the same cars    -> duplicate (a second photo of the same sheet);
      - a line for a car that already has the same vendor and amount from another paper
                                                              -> held as a possible duplicate for a person.
  * Statements (several invoices summed up) are kept and listed, with which of their
    invoices Jimmy already has; their amounts are never added again.
  * Every step is logged (bill_received, bill_read, bill_line_filed, bill_line_review,
    bill_duplicate, bill_line_resolved ...). Times show in Eastern.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import Request
from sqlalchemy import JSON, Column, DateTime, Float, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata
from . import offlist, stores
from .models import BILL_RECEIVED, SOLD, Car, Person, Snapshot
from .util import fmt_time

if TYPE_CHECKING:
    from .brain import BillLine, BillReading
    from .engine import Jimmy

BILL_KINDS = ("invoice", "estimate", "statement")
SOURCES = {"sms": "Text", "email": "Email", "upload": "Upload", "billcom": "Bill.com", "page": "Vendor's page"}

bill_docs = Table(
    "bill_docs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("source", String(16)),  # sms / email / upload / billcom
    Column("sender", String(200)),  # who forwarded it: a name, or the phone/email if unknown
    Column("sender_kind", String(16)),  # team / vendor / unknown
    Column("from_addr", String(200)),
    Column("message", Text),  # what they wrote with it
    Column("sha256", String(64), index=True),
    Column("storage_key", String(400)),
    Column("content_type", String(64)),
    Column("size", Integer),
    Column("doc_type", String(16)),  # invoice / estimate / statement / other
    Column("vendor", String(200)),
    Column("vendor_key", String(200), index=True),
    Column("doc_number", String(64), index=True),
    Column("doc_date", String(10)),
    Column("total", Float),
    Column("status", String(16), index=True),  # filed / review / duplicate / statement / not_a_bill
    Column("dup_of", Integer),
    Column("assigned_to", String(200), index=True),  # who has the to-do for lines left to match
    Column("note", Text),
    Column("reading", JSON),
    Column("car_hint", String(64)),  # sent from this car's card on the vendor's page: one-car papers go to it
)

bill_lines = Table(
    "bill_lines",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("doc_id", Integer, index=True),
    Column("n", Integer),  # line number on the paper
    Column("year", String(8)),
    Column("make", String(60)),
    Column("model", String(100)),
    Column("written_id", String(40)),  # stock or VIN characters as written
    Column("amount", Float),
    Column("description", Text),
    Column("corrected", Integer),
    Column("confidence", String(8)),
    Column("car_id", String(64), index=True),
    Column("step_id", String(64)),
    Column("vendor_key", String(200), index=True),
    Column("doc_type", String(16)),
    Column("status", String(16), index=True),  # filed / review / duplicate / ignored
    Column("how", Text),  # how it was matched, or why a person has to look
    Column("suggest", JSON),  # [car_id, ...] best guesses for the person
    Column("flags", JSON),  # ["over_estimate:25.00", "no_estimate", "no_step"]
    Column("flag_seen_by", String(200)),
    Column("resolved_by", String(200)),
    Column("resolved_ts", DateTime(timezone=True)),
)

# ---- small helpers ------------------------------------------------------------------
_ALIASES = {"chevy": "chevrolet", "vw": "volkswagen", "mercedes": "mercedesbenz", "benz": "mercedesbenz",
            "mb": "mercedesbenz", "savannah": "savana", "landrover": "landrover", "hrv": "hrv", "crv": "crv"}
_CONFUSE = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2", "G": "6"})
_VENDOR_NOISE = {"group", "inc", "llc", "co", "company", "corp", "the", "auto", "and", "services", "service"}


def _ins(j: "Jimmy", table: Table, **vals: Any) -> int:
    vals.setdefault("ts", j.now())
    with j.db.engine.begin() as c:
        return c.execute(insert(table).values(**vals)).inserted_primary_key[0]


def _upd(j: "Jimmy", table: Table, row_id: int, **vals: Any) -> None:
    with j.db.engine.begin() as c:
        c.execute(update(table).where(table.c.id == row_id).values(**vals))


def docs(j: "Jimmy", **where: Any) -> list[dict]:
    from . import speed
    if speed.active() and set(where) == {"status", "assigned_to"} and isinstance(where["status"], str):
        # each person's list asks for their own: read them once for the page (speed.py)
        every = speed.rows(("bill_docs", where["status"]), lambda: _docs(j, status=where["status"]))
        return [d for d in every if d["assigned_to"] == where["assigned_to"]]
    key = ("bill_docs", tuple(sorted((k, tuple(v) if isinstance(v, (list, tuple, set)) else v) for k, v in where.items())))
    return speed.rows(key, lambda: _docs(j, **where))


def _docs(j: "Jimmy", **where: Any) -> list[dict]:
    q = select(bill_docs).order_by(bill_docs.c.id)
    for k, v in where.items():
        col = getattr(bill_docs.c, k)
        q = q.where(col.in_(v) if isinstance(v, (list, tuple, set)) else col == v)
    with j.db.engine.connect() as c:
        return [_row(r) for r in c.execute(q)]


def lines(j: "Jimmy", **where: Any) -> list[dict]:
    q = select(bill_lines).order_by(bill_lines.c.doc_id, bill_lines.c.n, bill_lines.c.id)
    for k, v in where.items():
        col = getattr(bill_lines.c, k)
        q = q.where(col.in_(v) if isinstance(v, (list, tuple, set)) else col == v)
    with j.db.engine.connect() as c:
        return [_row(r) for r in c.execute(q)]


def doc(j: "Jimmy", doc_id: int) -> dict | None:
    return next(iter(docs(j, id=doc_id)), None)


def _words(s: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", (s or "").lower().replace("-", "")):
        out.append(_ALIASES.get(w, w))
    return out


def vendor_key(name: str) -> str:
    ws = [w for w in _words(name) if w not in _VENDOR_NOISE]
    return " ".join(ws) or (name or "").strip().lower()


def find_vendor(snap: Snapshot, name: str) -> Person | None:
    """The Vendors tab row this name means ("Mahorsky Group" -> "Mahorsky"), if any."""
    key = vendor_key(name)
    if not key:
        return None
    for v in snap.vendors:
        vk = vendor_key(v.name)
        if vk and (vk == key or vk in key.split() or key in vk.split() or
                   difflib.SequenceMatcher(None, vk, key).ratio() >= 0.85):
            return v
    return None


def vendor_names(snap: Snapshot) -> list[str]:
    """Names to pick from: the Vendors tab and the stores."""
    have = [v.name for v in snap.vendors]
    return sorted(have + [s for s in stores.NAMES if not any(stores.named(n) == s for n in have)], key=str.lower)


def _money(x: Any) -> str:
    return f"${float(x):,.2f}" if x is not None else "?"


def _ymm(year: str, make: str, model: str) -> str:
    return " ".join(x for x in (year, make, model) if x)


# ---- matching ------------------------------------------------------------------------
def _id_hit(car: Car, wid: str, fuzzy: bool = False) -> bool:
    if not wid:
        return False
    vin, stock = (car.vin or "").upper(), (car.stock or "").upper()
    if fuzzy:
        wid, vin, stock = wid.translate(_CONFUSE), vin.translate(_CONFUSE), stock.translate(_CONFUSE)
    if stock and wid == stock:
        return True
    if len(wid) >= 5 and vin.endswith(wid):
        return True
    return len(vin) >= 6 and len(wid) > 6 and wid.endswith(vin[-6:])


def _one_off(car: Car, wid: str) -> bool:
    """Exactly one character different from the last 6 of the VIN (or the stock number)."""
    vin6 = (car.vin or "").upper()[-6:]
    for target in (vin6, (car.stock or "").upper()):
        if target and len(target) == len(wid) >= 4 and sum(a != b for a, b in zip(target, wid)) == 1:
            return True
    return False


def ymm_score(car: Car, year: str, make: str, model: str) -> tuple[int, bool]:
    """(score, year_conflict). +2 same year, +1 per make/model word that agrees."""
    score, conflict = 0, False
    if year and car.year:
        if str(car.year).strip() == str(year).strip():
            score += 2
        else:
            conflict = True
    have = _words(f"{car.make} {car.model}")
    for w in _words(f"{make} {model}"):
        if w in have or any(len(w) >= 4 and difflib.SequenceMatcher(None, w, h).ratio() >= 0.8 for h in have):
            score += 1
    return score, conflict


def match_line(snap: Snapshot, ln: "BillLine") -> tuple[Car | None, str, list[str]]:
    """(car, how, suggestions). car is None when a person has to pick; how then says why."""
    cars = snap.cars
    wid = (ln.car_id or "").upper()
    desc = _ymm(ln.year, ln.make, ln.model) or "this line"

    def best(cands: list[Car]) -> list[Car]:
        return sorted(cands, key=lambda c: (-ymm_score(c, ln.year, ln.make, ln.model)[0], c.status == SOLD))

    exact = [c for c in cars if _id_hit(c, wid)]
    if len(exact) > 1:
        ranked = best(exact)
        top, second = (ymm_score(c, ln.year, ln.make, ln.model)[0] for c in ranked[:2])
        exact = ranked[:1] if top > second else []
        if not exact:
            return None, f"{wid} fits {len(ranked)} cars", [c.id for c in ranked[:3]]
    if exact:
        car = exact[0]
        sc, conflict = ymm_score(car, ln.year, ln.make, ln.model)
        if conflict:
            return None, (f"{wid} matches {car.label} but the paper says {desc}"), [car.id]
        return car, ("stock number" if (car.stock or "").upper() == wid else "VIN ending " + wid), []
    fuzzy = [c for c in cars if _id_hit(c, wid, fuzzy=True)] if wid else []
    if len(fuzzy) == 1:
        car = fuzzy[0]
        sc, conflict = ymm_score(car, ln.year, ln.make, ln.model)
        if not conflict and sc >= 3:
            return car, f"VIN ending {(car.vin or '')[-6:]} (written {wid}) and {desc}", []
        return None, f"{wid} looks like {car.label} but the year or make doesn't agree", [car.id]
    near = [c for c in cars if wid and _one_off(c, wid)]
    near = [c for c in near if ymm_score(c, ln.year, ln.make, ln.model)[0] >= 3]
    if len(near) == 1:
        return None, f"{wid} is one character off {near[0].label}", [near[0].id]
    look = [c for c in cars if not ymm_score(c, ln.year, ln.make, ln.model)[1]
            and ymm_score(c, ln.year, ln.make, ln.model)[0] >= 3]
    ranked = best(look)[:3]
    if not wid:
        why = "no stock number or VIN written for " + (desc if desc == "this line" else f"the {desc}")
    else:
        why = f"no car with stock or VIN ending {wid}"
    if len(look) == 1:
        why += f"; the only {desc} is {ranked[0].label}"
    elif look:
        why += f"; {len(look)} cars could be the {desc}"
    return None, why, [c.id for c in ranked]


_QUOTED = re.compile(r"^\W*(?:-+\s*(?:forwarded|original) message|begin forwarded|from:|on .{5,90}wrote:)", re.I | re.M)


def own_words(text: str | None) -> str:
    """What the sender wrote, without what they forwarded."""
    return _QUOTED.split(text or "", maxsplit=1)[0]


def said_cars(snap: Snapshot, text: str) -> list[Car]:
    """Cars whose stock number (or VIN ending) the sender typed in their text or email, in their own words, not in
    what they forwarded (Marc, Dec 28: "they will text or email stock numbers with receipts attached"). Only whole
    numbers that are exactly a car's: never prices, years, phone numbers or pieces of an order number."""
    own = own_words(text)
    toks = {t.upper() for t in re.findall(r"(?<![\w$.@/-])[A-Za-z0-9]{4,17}(?![\w@/-]|\.\d)", own)
            if re.search(r"\d", t) and not re.fullmatch(r"(19|20)\d\d", t)}
    return [c for c in snap.cars if any((c.stock or "").upper() == t or
                                        (len(t) >= 6 and (c.vin or "").upper().endswith(t)) for t in toks)]


def said_car(snap: Snapshot, rd: "BillReading", text: str) -> Car | None:
    """The one car the sender's message says a one-car paper is for. None when it names several, or when the paper
    plainly shows another car (a person picks)."""
    cars = said_cars(snap, text)
    if len(cars) != 1 or len(rd.lines) > 1:
        return None
    ln = rd.lines[0] if rd.lines else None
    if ln is not None and (ymm_score(cars[0], ln.year, "", "")[1] or not stores.make_fits(cars[0], ln.make)):
        return None
    return cars[0]


def _with_subject(j: "Jimmy", d: dict) -> str:
    """The message, with the email's subject for papers kept before Dec 29 (only the body was kept then). The
    subject is on the Inbox's copy of the same email."""
    msg = d["message"] or ""
    if d["source"] != "email" or d["ts"] is None:
        return msg
    from . import inbox
    subs = {r["subject"] for r in inbox.rows(j) if r["subject"] and r["ts"] is not None
            and (r["from_addr"] or "").lower() == (d["from_addr"] or "").lower()
            and abs((r["ts"].replace(tzinfo=None) - d["ts"].replace(tzinfo=None)).total_seconds()) < 180}
    return f"{subs.pop()}\n{msg}" if len(subs) == 1 else msg


def recheck(j: "Jimmy", snap: Snapshot) -> int:
    """Papers still waiting for one car whose message already says which: file them (the ones that came in before
    Jimmy read the message, or before the car was in Kintone). Returns how many."""
    from .brain import bill_from_dict
    n = 0
    for d in docs(j, status="review"):
        msg = _with_subject(j, d)
        if not msg.strip() or not said_cars(snap, msg):
            continue
        ls = lines(j, doc_id=d["id"])
        if len(ls) > 1 or (ls and (ls[0]["status"] != "review" or ls[0]["resolved_by"]
                                   or (ls[0]["how"] or "").startswith("taken off"))):
            continue  # several cars, or a person already worked on it
        rd = bill_from_dict(dict(d["reading"] or {}))
        if stores.named(d["vendor"]):
            stores.tidy(rd)
        car = said_car(snap, rd, msg)
        if car is None or (ls and ls[0]["amount"] is None) or (not ls and d["total"] is None):
            continue
        if ls and ls[0]["written_id"]:
            other = match_line(snap, rd.lines[0])[0] if rd.lines else None
            if other is not None and other.id != car.id:
                continue
        lid = ls[0]["id"] if ls else _ins(j, bill_lines, doc_id=d["id"], n=1, amount=d["total"], corrected=0,
                                          description="the whole paper", confidence="high", status="review",
                                          vendor_key=d["vendor_key"], doc_type=d["doc_type"])
        _file(j, snap, d, next(iter(lines(j, id=lid))), car, "Jimmy", "the stock number typed in the message")
        n += lines(j, id=lid)[0]["status"] == "filed"
    n += _recheck_gone(j, snap)
    from . import costs
    costs.catch_up(j, snap)
    return n


WAITED = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)  # papers from before Jimmy matched sold cars


def _recheck_gone(j: "Jimmy", snap: Snapshot) -> int:
    """Waiting papers with the number of a car that's off the stock list (sold, or no Status in Kintone): filed to it,
    and the cost added (Marc, Dec 31). One that was already waiting isn't sent to Bill.com by itself: it may have been
    paid by hand since."""
    from . import oldfiles
    from .brain import BillLine
    n = 0
    for d in docs(j, status="review"):
        ts = d["ts"] if d["ts"].tzinfo else d["ts"].replace(tzinfo=timezone.utc)
        if ts < j.now() - timedelta(days=60):
            continue
        for ln in lines(j, doc_id=d["id"], status="review"):
            if not ln["written_id"] or ln["resolved_by"] or ln["amount"] is None or ln["confidence"] == "low" \
                    or (ln["how"] or "").startswith("taken off"):
                continue
            mine = offlist.own(j, snap, texts=[ln["written_id"]])
            car, how, _ = match_line(mine, BillLine(year=ln["year"] or "", make=ln["make"] or "", model=ln["model"] or "",
                                                    car_id=ln["written_id"], amount=ln["amount"], description=ln["description"] or ""))
            said = said_cars(mine, d["message"] or "")
            if car is None or not offlist.off(car) or (said and car not in said):
                continue
            if ts < WAITED:
                oldfiles._hold(j, d)
                d = doc(j, d["id"])
            _file(j, mine, d, ln, car, "Jimmy", how)
            n += lines(j, id=ln["id"])[0]["status"] == "filed"
    return n


def _gone_words(car: Car) -> str:
    """Added to how a line was matched; costs.forwarded looks for these words."""
    return f" (off the stock list: {offlist.words(car)})" if offlist.off(car) else ""


def vendor_shown(snap: Snapshot, rd: "BillReading", message: str) -> str:
    """The vendor, when there's no need to ask (Marc, Dec 29: "I want ... the vendor selected"): the one the sender
    typed in the message, else the name on a printed receipt or invoice. "" for a handwritten bill (it may be on
    someone else's pad, Marc, Dec 14) or when no name can be read: Jimmy asks."""
    own = " " + " ".join(_words(_QUOTED.split(message or "", maxsplit=1)[0])) + " "
    typed = [v.name for v in snap.vendors if len(vendor_key(v.name)) >= 3 and f" {vendor_key(v.name)} " in own]
    if len(typed) == 1:
        return typed[0]
    if typed or rd.handwritten or rd.doc_type not in ("invoice", "estimate") or not vendor_key(rd.vendor) \
            or "glenside" in rd.vendor.lower():
        return ""
    v = find_vendor(snap, rd.vendor)
    return v.name if v else rd.vendor


# ---- intake -----------------------------------------------------------------------------
def store_key(sha: str, ctype: str, ts: Any) -> str:
    ext = {"image/png": "png", "image/heic": "heic", "image/gif": "gif", "application/pdf": "pdf",
           "image/webp": "webp"}.get(ctype, "jpg")
    return f"bills/{ts:%Y-%m}/{sha[:24]}.{ext}"


def who_fixes(j: "Jimmy", snap: Snapshot, sender: Person | None, cars: list[Car], vk: str) -> str:
    """Whoever sent it, if they're on the team; otherwise the manager of that vendor's step on
    one of the cars; otherwise the owner Jimmy escalates to."""
    if sender is not None and sender.kind == "team" and sender.contact_status != "Inactive":
        return sender.name
    for car in cars:
        for s in car.steps:
            if s.owner and s.vendor and vendor_key(s.vendor) == vk:
                return s.owner
    return j.cfg.escalation_owner


# Marc (Dec 17): "If a bill comes in text or email and doesn't have a stock or VIN we need it flagged
# for attention task for the billing girls." A paper with a line that has no stock number or VIN
# written on it (or no cars Jimmy could read at all) goes to everyone with the Billing role, any
# location, as one shared needs-attention task; the first one to sort it clears it for all. Nobody
# with Billing yet: the usual who_fixes() routing. The vendor question is unchanged (Jimmy still
# asks which vendor first; the lines are only read after that).
BILLING = "Billing team"


def billing_team(j: "Jimmy", snap: Snapshot) -> list[Person]:
    from . import roles
    return [p for p in snap.team if roles.has(j, p, "Billing")]


def is_billing(j: "Jimmy", p: Person | None) -> bool:
    from . import roles
    return roles.has(j, p, "Billing")


def no_car_id(j: "Jimmy", did: int) -> list[dict]:
    """Lines on this paper still waiting for a person that have no stock number or VIN written."""
    return [x for x in lines(j, doc_id=did) if x["status"] in ("review", "duplicate")
            and not re.sub(r"[^A-Za-z0-9]", "", x["written_id"] or "")]


def whose(assigned: str) -> str:
    """"Dan Driver's" / "the billing team's", for replies and lists."""
    return "the billing team's" if assigned == BILLING else f"{assigned}'s"


def billing_queue(j: "Jimmy") -> list[dict]:
    """Papers waiting on the billing team (newest last)."""
    return docs(j, status="review", assigned_to=BILLING)


# Paid or not (Marc, Dec 17: "Will it recognize an invoice that has been paid vs not? If it's not paid we
# can have it forward to Bill.com for payment."). Claude reads it off the paper (brain.BILL_SYSTEM): a PAID
# stamp, a $0 balance, a card/check/cash payment line or a store receipt = paid; asks for money or says
# nothing = unpaid (a normal bill); mixed signals or a part payment = unclear. Only unpaid invoices go to
# Bill.com (billcom.blocker). Paid ones become cost lines (costs.from_doc) and never go to Bill.com.
# Unclear ones wait on the billing team's list for one tap: Paid / Not paid. A person can change it on
# the paper's page any time; their answer wins over Jimmy's reading. Older papers count as unpaid.
PAID_HOW = {"card": "by card", "check": "by check", "cash": "in cash", "other": ""}


def paid_state(d: dict) -> str:
    """unpaid / paid / unclear for an invoice (other papers: unpaid)."""
    r = d.get("reading") or {}
    if d.get("doc_type") != "invoice":
        return "unpaid"
    if not r.get("paid_set") and stores.named(d.get("vendor")):
        return "paid"  # eBay, Amazon: paid at checkout (stores.py)
    return r.get("paid_set") or r.get("paid") or "unpaid"


def paid_how(d: dict) -> str:
    """card / check / cash / other, or "" when nobody knows. A store's order is on a card unless it says otherwise."""
    r = d.get("reading") or {}
    return r.get("paid_how_set") or r.get("paid_how") or ("card" if stores.named(d.get("vendor")) else "")


def paid_words(d: dict) -> str:
    """'Paid by card (Visa ending 4417), marked by Bev Billing' / 'Not paid' / 'Paid? Jimmy can't tell (...)'."""
    r = d.get("reading") or {}
    st = paid_state(d)
    why = r.get("paid_why") or (stores.WHY_PAID if stores.named(d.get("vendor")) else "")
    by = f", marked by {r['paid_set_by']}" if r.get("paid_set") and r.get("paid_set_by") else ""
    if st == "paid":
        how = PAID_HOW.get(paid_how(d), "")
        return f"Already paid{' ' + how if how else ''}" + (f" ({why})" if why and not by else "") + by
    if st == "unclear":
        return "Paid or not? Jimmy can't tell" + (f" ({why})" if why else "")
    return "Not paid yet" + by


def paid_asker(j: "Jimmy", snap: Snapshot, d: dict) -> list[str]:
    """Who answers "paid or not?": the billing team, else whoever has the paper, else the escalation owner."""
    team = [p.name for p in billing_team(j, snap)]
    return team or [d.get("assigned_to") or j.cfg.escalation_owner]


def set_paid(j: "Jimmy", snap: Snapshot, p: Person, doc_id: int, state: str, how: str = "") -> str:
    """A person says whether an invoice is paid. Paid: its lines become costs, nothing to Bill.com.
    Not paid: it goes on to Bill.com like any bill."""
    d = doc(j, doc_id)
    if d is None or d["doc_type"] != "invoice":
        return "Only invoices are paid or not."
    if state not in ("paid", "unpaid"):
        return "Pick Paid or Not paid."
    r = dict(d.get("reading") or {})
    r.update(paid_set=state, paid_set_by=p.name, paid_set_ts=j.now().isoformat(),
             paid_how_set=how if how in PAID_HOW else (r.get("paid_how") or ""))
    _upd(j, bill_docs, doc_id, reading=r)
    j.db.log("bill_paid_set", person=p.name, actor=p.name, doc_id=doc_id, paid=state, how=how or None,
             jimmy_read=(d.get("reading") or {}).get("paid"))
    d = doc(j, doc_id)
    msg = "Marked paid: it won't go to Bill.com." if state == "paid" else "Marked not paid."
    from . import billcom, costs
    costs.paid_changed(j, d, p.name)
    told = costs.from_doc(j, snap, doc_id, p.name)
    if told:
        msg += " " + told
    if state == "paid":
        if not costs.of_doc(j, doc_id) and lines(j, doc_id=doc_id, status="filed"):
            msg += " Add it as a cost on the Costs page."
    else:
        sent = billcom.maybe_forward(j, doc_id, p.name, snap)
        msg += " " + (sent or billcom.status_line(j, d)[1] + ".")
    return msg


def costs_of(j: "Jimmy", did: int) -> bool:
    from . import costs
    return any(x["status"] == "active" for x in costs.of_doc(j, did))


def reading_of(rd: "BillReading") -> dict:
    """What Claude read, as it is kept with the paper (brain.bill_from_dict reads it back)."""
    return {"doc_type": rd.doc_type, "vendor": rd.vendor, "doc_number": rd.doc_number,
            "doc_date": rd.doc_date.isoformat() if rd.doc_date else None, "total": rd.total,
            "lines": [ln.__dict__ for ln in rd.lines], "invoices": rd.invoices, "confidence": rd.confidence,
            "notes": rd.notes, "paid": rd.paid, "paid_how": rd.paid_how, "paid_why": rd.paid_why,
            "handwritten": rd.handwritten, "category": rd.category, "doubt": rd.doubt,
            "glenside_is": rd.glenside_is, "expires": rd.expires}


def ingest(j: "Jimmy", snap: Snapshot, *, source: str, blob: bytes, ctype: str, sender: Person | None = None,
           from_addr: str = "", message: str = "", by: str = "", vendor: str = "", car: Car | None = None) -> dict:
    """One forwarded document, start to finish (or up to "which vendor is it from?"). Returns
    {"doc_id", "status", "reply", "filed", "review", "assigned_to"}; reply is one short line
    for the person who sent it."""
    now = j.now()
    sha = hashlib.sha256(blob).hexdigest()
    who = sender.name if sender else (by or from_addr or "unknown")
    kind = sender.kind if sender else "unknown"
    base = dict(source=source, sender=who, sender_kind=kind, from_addr=(from_addr or "")[:200],
                message=(message or "")[:2000], sha256=sha, content_type=ctype, size=len(blob),
                car_hint=car.id if car is not None else None)
    j.db.log("bill_received", person=who, channel=source, sha256=sha, size=len(blob), content_type=ctype,
             message=(message or "")[:300])
    same = [d for d in docs(j, sha256=sha) if d["status"] != "duplicate"]
    if same:
        first = same[0]
        if first["status"] in ("not_a_bill", "review") and said_cars(snap, message):  # sent again, now with its car
            _upd(j, bill_docs, first["id"], message=(message or "")[:2000])
            if first["status"] == "not_a_bill" and (first["reading"] or {}).get("doc_type") == "check" and kind == "team":
                from . import inboxcost
                from .brain import bill_from_dict
                rd = bill_from_dict(dict(first["reading"]))
                car_ = inboxcost.one_car(snap, rd, message) if inboxcost.plain(rd) else None
                if car_ is not None and not inboxcost.on_car(j, car_, rd.total):
                    inboxcost.as_invoice(rd)
                    _upd(j, bill_docs, first["id"], doc_type="invoice", doc_number=rd.doc_number, status="need_vendor",
                         reading={**reading_of(rd), "check": True})
                    return finish(j, snap, first["id"], rd.vendor, who)
            if first["status"] == "not_a_bill":
                return {"doc_id": first["id"], "status": "not_a_bill", "filed": 0, "review": 0, "assigned_to": "",
                        "doc_type": (first["reading"] or {}).get("doc_type") or "other",
                        "reply": "I already have this one, and it isn't an invoice, estimate or statement."}
            recheck(j, snap)
            if doc(j, first["id"])["status"] == "filed":
                car = snap.car(next(x["car_id"] for x in lines(j, doc_id=first["id"], status="filed")))
                return {"doc_id": first["id"], "status": "filed", "filed": 1, "review": 0, "assigned_to": "",
                        "reply": f"thanks, {_label(first)} is on {car.label if car else 'its car'} now."
                                 + (" It's a cost on the car." if costs_of(j, first["id"]) else "")}
        did = _ins(j, bill_docs, **base, storage_key=first["storage_key"], doc_type=first["doc_type"],
                   vendor=first["vendor"], vendor_key=first["vendor_key"], doc_number=first["doc_number"],
                   total=first["total"], status="duplicate", dup_of=first["id"],
                   note=f"Same file as #{first['id']}")
        j.db.log("bill_duplicate", person=who, doc_id=did, dup_of=first["id"], why="same file")
        return {"doc_id": did, "status": "duplicate", "filed": 0, "review": 0, "assigned_to": "",
                "reply": f"already have this one ({_label(first)}, got it {fmt_time(j.cfg, first['ts'])}). "
                         "Nothing filed twice."}
    key = store_key(sha, ctype, now)
    j.photo_store.put(key, blob, ctype)
    try:
        from . import ocr
        rd = ocr.check(j, j.brain.read_bill(blob, ctype, message), blob, ctype, message)
    except Exception as e:  # noqa: BLE001  a failed read still keeps the file, for a person
        j.db.log("bill_read_failed", person=who, error=repr(e)[:300])
        from .brain import BillReading
        rd = BillReading(doc_type="invoice", confidence="low", notes=f"Jimmy couldn't read it ({e.__class__.__name__})",
                         paid="unclear", paid_why="Jimmy couldn't read it")
    check = rd.doc_type == "check"
    snap = offlist.own(j, snap, texts=[*(ln.car_id for ln in rd.lines), own_words(message)] if kind != "unknown" else ())
    if check and sender is not None and sender.kind == "team":  # a check we wrote, plainly for one car: a cost (inboxcost.py)
        from . import inboxcost
        car_ = inboxcost.one_car(snap, rd, message) if inboxcost.plain(rd) else None
        if car_ is not None and not inboxcost.on_car(j, car_, rd.total):
            inboxcost.as_invoice(rd)
    reading = {**reading_of(rd), **({"check": True} if check else {})}
    j.db.log("bill_read", person=who, sha256=sha, doc_type=rd.doc_type, vendor=rd.vendor, number=rd.doc_number,
             total=rd.total, lines=len(rd.lines), confidence=rd.confidence, notes=rd.notes, paid=rd.paid,
             paid_how=rd.paid_how or None, paid_why=rd.paid_why or None)
    if stores.named(rd.vendor):
        stores.tidy(rd)
    lines_total = round(sum(ln.amount or 0 for ln in rd.lines), 2)
    doc_vals = dict(base, storage_key=key, doc_type=rd.doc_type if rd.doc_type in BILL_KINDS else "other",
                    vendor=None, vendor_key=None, doc_number=rd.doc_number,
                    total=rd.total if rd.total is not None else (lines_total or None),
                    doc_date=rd.doc_date.isoformat() if rd.doc_date else None, reading=reading)
    notes = [rd.notes] if rd.notes else []
    if rd.total is not None and rd.lines and abs(lines_total - rd.total) > 0.5 and rd.doc_type != "statement":
        notes.append(f"Lines add up to {_money(lines_total)}, the paper says {_money(rd.total)}")

    if rd.doc_type not in BILL_KINDS:
        did = _ins(j, bill_docs, **doc_vals, status="not_a_bill", note="; ".join(notes) or None)
        j.db.log("bill_not_a_bill", person=who, doc_id=did, doc_type=rd.doc_type)
        return {"doc_id": did, "status": "not_a_bill", "filed": 0, "review": 0, "assigned_to": "",
                "doc_type": rd.doc_type,
                "reply": "that doesn't look like an invoice, estimate or statement, so I didn't file it."}

    # Who the bill is from. Marc (Dec 14): handwritten bills are often on another business's pad
    # (Jimmy Shine wrote on Mahorsky Group paper), so the letterhead is never trusted: Jimmy asks.
    # A vendor sending its own bill is the vendor; an upload or Bill.com names it.
    # An eBay or Amazon order is never someone else's pad: the store on it is the store (Marc, Dec 28).
    vname = sender.name if sender is not None and sender.kind == "vendor" else \
        ((vendor or "").strip() or (  # a stranger's paper always waits for a person to name it
            (stores.named(rd.vendor) or vendor_shown(snap, rd, message)) if kind == "team" else ""))
    did = _ins(j, bill_docs, **doc_vals, status="need_vendor", note="; ".join(notes) or None)
    if not vname:
        assigned = who_fixes(j, snap, sender, [], "")
        _upd(j, bill_docs, did, assigned_to=assigned)
        if sender is not None:
            j.db.put(ASK_KEY + sender.name.lower(), json.dumps({"doc": did, "at": now.isoformat()}))
        j.db.log("bill_vendor_asked", person=who, doc_id=did, printed=rd.vendor or None, assigned_to=assigned)
        what = f"{rd.doc_type}" + (f" ({_money(doc_vals['total'])}, {len(rd.lines)} car{'s' if len(rd.lines) != 1 else ''})"
                                   if rd.lines else "")
        guess = find_vendor(snap, rd.vendor) if rd.vendor else None
        hint = (f" The paper says {rd.vendor}, but that may be someone else's pad." if rd.vendor else "")
        hint += f" Reply with the vendor's name{' (or YES if it is ' + guess.name + ')' if guess else ''}."
        return {"doc_id": did, "status": "need_vendor", "filed": 0, "review": 0, "assigned_to": assigned,
                "reply": f"got the {what}. Which vendor is it from?{hint} Nothing is filed until I know."}
    return finish(j, snap, did, vname, who)


ASK_KEY = "bill_vendor_q:"
ASK_HOURS = 48


def amount_question(j: "Jimmy", snap: Snapshot, d: dict) -> str:
    """The car and the vendor are known but the amount can't be read: ask whoever sent it ("" = nothing to ask)."""
    if d["status"] != "review" or d["sender_kind"] != "team" or d["source"] not in ("sms", "email"):
        return ""
    ls = lines(j, doc_id=d["id"])
    car = snap.car((ls[0]["suggest"] or [""])[0]) if len(ls) == 1 and len(ls[0]["suggest"] or []) == 1 else None
    if car is None or ls[0]["status"] != "review" or ls[0]["amount"] is not None:
        return ""
    j.db.put(AMOUNT_KEY + d["sender"].lower(), json.dumps({"doc": d["id"], "car": car.id, "at": j.now().isoformat()}))
    doubt = (d["reading"] or {}).get("doubt")
    why = f"I'm not sure of the amount. It looks like {_money(doubt)}, but please check it" if doubt else "I can't read the amount"
    return (f"got the {_label(d)} for {car.label}, but {why}. Reply with it, like $84.17, and I'll "
            "add it as a cost.")


AMOUNT_KEY = "bill_amount_q:"


def answer_amount(j: "Jimmy", snap: Snapshot, p: Person, text: str) -> str | None:
    """A reply to amount_question(): only a plain amount, with a $ or cents, so a stock number is never money."""
    from datetime import datetime, timedelta
    m = re.fullmatch(r"\s*(?:it'?s\s+|total\s+)?(?:\$\s*([\d,]+(?:\.\d\d?)?)|([\d,]+\.\d\d))\W*", text or "", re.I)
    raw = j.db.get(AMOUNT_KEY + p.name.lower()) if m else None
    if not raw:
        return None
    q = json.loads(raw)
    d = doc(j, q["doc"])
    ls = [x for x in lines(j, doc_id=q["doc"]) if x["status"] == "review" and x["amount"] is None]
    if d is None or len(ls) != 1 or datetime.fromisoformat(q["at"]) < j.now() - timedelta(hours=ASK_HOURS):
        return None
    j.db.put(AMOUNT_KEY + p.name.lower(), "")
    return act(j, snap, p, d["id"], {"action": "file", "line": str(ls[0]["id"]), "car": q["car"],
                                     "amount": (m.group(1) or m.group(2)).replace(",", "")})


def pending_question(j: "Jimmy", name: str) -> int | None:
    """The paper Jimmy last asked this person "which vendor?" about, if still open (48 hours)."""
    from datetime import datetime, timedelta
    raw = j.db.get(ASK_KEY + name.lower())
    if not raw:
        return None
    q = json.loads(raw)
    d = doc(j, q["doc"])
    if d is None or d["status"] != "need_vendor" or \
            datetime.fromisoformat(q["at"]) < j.now() - timedelta(hours=ASK_HOURS):
        return None
    return d["id"]


ASKED_RE = re.compile(r"got the (\w+) \(\$([\d,]+\.\d\d), \d+ cars?\)\. Which vendor is it from\?", re.I)
# a first line that isn't a vendor's name: nothing is filed from it, a person reads the email
NOT_A_NAME = re.compile(r"\?|^\W*(hi|hey|hello|dear|thanks|thank|ok|okay|got|done|no|not|none|idk|unsure|sorry|i|we|it|this|that|"
                        r"please|see|on|from:|jimmy)\b", re.I)


def _asked(j: "Jimmy", name: str, email: str) -> list[dict] | None:
    """The papers this person sent that Jimmy's question, quoted in their email, can be about. None: no question
    with an amount is quoted."""
    m = ASKED_RE.search(re.sub(r"[>\s]+", " ", email or ""))
    if m is None:
        return None
    total = float(m.group(2).replace(",", ""))
    return [d for d in docs(j, sender=name, doc_type=m.group(1).lower())
            if d["total"] is not None and abs(d["total"] - total) < 0.005 and d["status"] != "duplicate"]


def asked_about(j: "Jimmy", name: str, email: str) -> dict | None:
    """The one paper an emailed reply is about, from Jimmy's question quoted under it."""
    ds = _asked(j, name, email) or []
    return ds[0] if len(ds) == 1 else None


def answer_vendor(j: "Jimmy", snap: Snapshot, p: Person, text: str, email: str = "") -> str | None:
    """A text or email reply to "which vendor is it from?". None when it isn't one. email: the whole email, with
    Jimmy's question quoted under the answer. That says which paper it's about, however old it is and whatever Jimmy
    asked since (Dec 24: Kevin's "eBay" for a $56.70 invoice landed in the Inbox)."""
    did = pending_question(j, p.name)
    t = (text or "").strip()
    if not t or len(t) > 80 or re.match(r"\s*ask\b", t, re.I):
        return None
    about = _asked(j, p.name, email)
    if about is not None and NOT_A_NAME.search(t):
        return None
    if about is not None and did not in [d["id"] for d in about]:  # not the last one asked: never file it on that one
        if len(about) != 1:
            return None
        d = about[0]
        if d["status"] != "need_vendor":
            v = find_vendor(snap, t)
            same = d["vendor_key"] and vendor_key(v.name if v else t) == d["vendor_key"]
            return f"{_label(d)} already has its vendor. Nothing else to do." if same else None
        did = d["id"]
    if did is None:
        return None
    d = doc(j, did)
    cars = said_cars(snap, t)
    if cars:  # "NAPA 301458", or just the stock number: kept with the paper, never read as a vendor's name
        _upd(j, bill_docs, did, message=f"{t}\n{d['message'] or ''}"[:2000])
        keys = {k.upper() for c in cars for k in (c.stock, c.vin, (c.vin or "")[-6:]) if k}
        t = " ".join(w for w in t.split() if w.strip(".,#:;()").upper() not in keys)
        t = re.sub(r"\b(stock|stk|vin|for|car)\b|[#:]", " ", t, flags=re.I).strip(" ,.-")
        if not re.search(r"[a-z]{2}", t, re.I):
            return f"got it, that's for {cars[0].label if len(cars) == 1 else f'{len(cars)} cars'}. Which vendor is the {d['doc_type']} from?"
    printed = (d.get("reading") or {}).get("vendor") or ""
    if re.fullmatch(r"(yes|y|yep|yeah|correct|right)\W*", t, re.I):
        guess = find_vendor(snap, printed) if printed else None
        if guess is None:
            return "Which vendor is it from? Reply with the name."
        name = guess.name
    else:
        v = find_vendor(snap, t)
        name = v.name if v else t
    if pending_question(j, p.name) == did:  # a later question stays open
        j.db.put(ASK_KEY + p.name.lower(), "")
    res = finish(j, snap, did, name, p.name)
    return res["reply"]


def set_vendor(j: "Jimmy", snap: Snapshot, p: Person, doc_id: int, name: str) -> str:
    """The vendor typed on the paper's page or the to-do card."""
    d = doc(j, doc_id)
    name = (name or "").strip()[:200]
    if d is None or d["status"] != "need_vendor":
        return "That paper already has its vendor."
    if not name:
        return "Type the vendor's name."
    v = find_vendor(snap, name)
    j.db.put(ASK_KEY + (d["sender"] or "").lower(), "")
    res = finish(j, snap, doc_id, v.name if v else name, p.name)
    return res["reply"][:1].upper() + res["reply"][1:]


def finish(j: "Jimmy", snap: Snapshot, did: int, vname: str, by: str) -> dict:
    """The vendor is known: duplicate checks, then statement or one line per car."""
    from .brain import bill_from_dict
    d = doc(j, did)
    rd = bill_from_dict(dict(d["reading"] or {}))
    sender = snap.person(d["sender"]) if d["sender_kind"] in ("team", "vendor") else None
    who = d["sender"]
    on_list = find_vendor(snap, vname)
    store = stores.named(vname)
    vname = on_list.name if on_list else store or vname
    snap = offlist.own(j, snap, [d["car_hint"]], [*(ln.car_id for ln in rd.lines), own_words(d["message"])])
    if store or not rd.lines or len(said_cars(snap, d["message"] or "")) == 1:  # one car: one line, at the receipt's total
        stores.tidy(rd)
    vk = vendor_key(vname)
    notes = [d["note"]] if d["note"] else []
    if not on_list and not store:
        notes.append(f"{vname} isn't on the Vendors tab")
    _upd(j, bill_docs, did, vendor=vname, vendor_key=vk)
    j.db.log("bill_vendor_set", person=by, actor=by, doc_id=did, vendor=vname,
             printed=(d["reading"] or {}).get("vendor"), on_vendors_tab=bool(on_list))
    rd.vendor = vname
    kind = d["doc_type"]

    # whole-paper duplicates: same vendor + number, or (no number) same vendor + total + cars
    dup = _paper_duplicate(j, rd, vk, skip=did)
    if dup is not None:
        _upd(j, bill_docs, did, status="duplicate", dup_of=dup["id"], note=f"Same {kind} as #{dup['id']}",
             assigned_to=None)
        j.db.log("bill_duplicate", person=who, doc_id=did, dup_of=dup["id"],
                 why="same number" if rd.doc_number else "same vendor, total and cars")
        return {"doc_id": did, "status": "duplicate", "filed": 0, "review": 0, "assigned_to": "",
                "reply": f"{_label(dup)} is already filed (got it {fmt_time(j.cfg, dup['ts'])}). Nothing filed twice."}
    if rd.doc_number and vk:
        older = [x for x in docs(j, vendor_key=vk, doc_number=rd.doc_number, doc_type=kind)
                 if x["status"] != "duplicate" and x["id"] != did]
        if older:
            notes.append(f"Same number as #{older[0]['id']} but a different total ({_money(older[0]['total'])}): "
                         "treated as a revised copy")

    if kind == "statement":
        _upd(j, bill_docs, did, status="statement", note="; ".join(notes) or None, assigned_to=None)
        have = statement_check(j, doc(j, did))
        j.db.log("bill_statement", person=who, doc_id=did, vendor=vname, invoices=len(rd.invoices),
                 have=sum(1 for x in have if x["have"]), total=rd.total)
        missing = [x for x in have if not x["have"]]
        return {"doc_id": did, "status": "statement", "filed": 0, "review": 0, "assigned_to": "",
                "reply": f"statement from {vname} kept ({len(rd.invoices)} invoices"
                         + (f", {len(missing)} I don't have yet" if missing else ", I have them all")
                         + "). Statements are never added to a car's cost."}

    _upd(j, bill_docs, did, status="review")
    filed, review, cars = 0, 0, []
    hint = snap.car(d["car_hint"]) if d.get("car_hint") else None
    said = said_cars(snap, d["message"] or "")
    from_card = hint is not None
    hint = hint or said_car(snap, rd, d["message"] or "")
    if hint is not None and len(rd.lines) <= 1:  # sent from a car's card: a one-car paper is for that car
        from .brain import BillLine
        if not rd.lines:
            rd.lines = [BillLine(year=str(hint.year or ""), make=hint.make or "", model=hint.model or "",
                                 car_id="", amount=d["total"], description="read from the total")]
        elif rd.lines[0].amount is None and d["total"] is not None:
            rd.lines[0].amount = d["total"]
    else:
        hint = None
    for n, ln in enumerate(rd.lines, 1):
        res = _file_line(j, snap, did, n, ln, vk, kind, sender, who, notes, hint=hint, from_card=from_card, said=said)
        filed += res == "filed"
        review += res in ("review", "duplicate")
        if res == "filed":
            row = lines(j, doc_id=did, n=n)
            car = snap.car(row[-1]["car_id"]) if row else None
            if car:
                cars.append(car)
    if not rd.lines:
        notes.append("No cars or amounts could be read")
    assigned = ""
    if review or not rd.lines:
        assigned = who_fixes(j, snap, sender, cars, vk)
        bare = no_car_id(j, did)
        if (bare or not rd.lines) and billing_team(j, snap):
            assigned = BILLING
            j.db.log("bill_to_billing", person=who, doc_id=did, vendor=vname, lines_without_id=len(bare),
                     no_lines=not rd.lines, billing=[p.name for p in billing_team(j, snap)])
    status = "review" if (review or not rd.lines) else "filed"
    _upd(j, bill_docs, did, status=status, assigned_to=assigned or None, note="; ".join(notes) or None)
    j.db.log("bill_doc_done" if status == "filed" else "bill_doc_needs_person", person=who, doc_id=did,
             vendor=vname, filed=filed, review=review, assigned_to=assigned or None)
    total = d["total"]
    what = f"{kind} from {vname}" + (f" #{rd.doc_number}" if rd.doc_number else "") \
        + (f" ({_money(total)}, {len(rd.lines)} car{'s' if len(rd.lines) != 1 else ''})" if rd.lines else "")
    if not rd.lines:
        reply = f"got the {what}, but I couldn't read any cars on it. It's on {whose(assigned)} Jimmy list to sort out."
    elif review:
        mine = sender is not None and (assigned == sender.name or (assigned == BILLING and is_billing(j, sender)))
        why = " (no stock number or VIN on it)" if assigned == BILLING else ""
        reply = (f"got the {what}. Filed {filed} to their cars; {review} need{'s' if review == 1 else ''} a person{why}: "
                 + ("it's at the top of your Jimmy list." if mine else f"it's on {whose(assigned)} Jimmy list."))
    else:
        reply = f"got the {what}. All {filed} filed to their cars."
    if sender is not None and sender.kind == "vendor":  # vendors: no staff names or office words (Marc, Dec 17)
        if not rd.lines:
            reply = (f"got your {kind}. Glenside will match it to the car. Next time, please put the stock "
                     f"number (last 6 of the VIN) on it.")
        elif review:
            reply = f"got your {kind}. Glenside will match it to the car{'s' if len(rd.lines) != 1 else ''}."
        else:
            reply = f"got your {kind}. It's filed to {'the car' if filed == 1 else f'{filed} cars'}."
    from . import billcom  # final invoices go on to Bill.com, once (Marc, Dec 15); only unpaid ones (Dec 17)
    sent = billcom.maybe_forward(j, did, by, snap)
    if sent and sender is not None and sender.kind == "team":
        reply += " " + sent
    asking = stores.question(j, snap, doc(j, did)) if review else ""
    if asking:
        if not store:
            asking += " It's also " + ("at the top of your Jimmy list." if mine else f"on {whose(assigned)} Jimmy list.")
        return {"doc_id": did, "status": status, "filed": filed, "review": review, "assigned_to": assigned,
                "reply": asking}
    state = paid_state(doc(j, did))
    if kind == "estimate" and sender is not None and sender.kind == "team":
        reply += _approval_words(j, snap, doc(j, did))
    if kind == "invoice":
        from . import costs
        team = sender is not None and sender.kind == "team"
        told = costs.from_doc(j, snap, did, by)
        if told and team:
            reply += " " + told
        if state == "paid" and team:
            reply += " It's marked paid, so it won't go to Bill.com."
        asking = amount_question(j, snap, doc(j, did)) if team else ""
        if asking:
            reply = asking
    if kind == "invoice" and state == "unclear":
        j.db.log("bill_paid_unclear", person=who, doc_id=did, why=rd.paid_why or None)
        if sender is not None and sender.kind == "team":
            reply += " I can't tell if it's paid, so it waits for billing before going to Bill.com."
    return {"doc_id": did, "status": status, "filed": filed, "review": review, "assigned_to": assigned,
            "reply": reply}


def _paper_duplicate(j: "Jimmy", rd: "BillReading", vk: str, skip: int = 0) -> dict | None:
    if not vk:
        return None
    kind = rd.doc_type if rd.doc_type in BILL_KINDS else "other"
    prior = [d for d in docs(j, vendor_key=vk, doc_type=kind)
             if d["status"] not in ("duplicate", "not_a_bill", "need_vendor") and d["id"] != skip]
    if rd.doc_number:
        for d in prior:
            if d["doc_number"] == rd.doc_number and (rd.total is None or d["total"] is None
                                                     or abs((d["total"] or 0) - rd.total) < 0.01):
                return d
        return None
    mine = sorted((ln.car_id, round(ln.amount or 0, 2)) for ln in rd.lines)
    total = rd.total if rd.total is not None else round(sum(ln.amount or 0 for ln in rd.lines), 2)
    for d in prior:
        if d["doc_number"] or d["total"] is None or abs(d["total"] - total) > 0.01:
            continue
        theirs = sorted((x.get("car_id") or "", round(x.get("amount") or 0, 2))
                        for x in (d["reading"] or {}).get("lines", []))
        if theirs == mine:
            return d
    return None


def d_vendor(j: "Jimmy", did: int) -> str:
    return (doc(j, did) or {}).get("vendor") or ""


def _file_line(j: "Jimmy", snap: Snapshot, did: int, n: int, ln: "BillLine", vk: str, doc_type: str,
               sender: Person | None, who: str, notes: list[str], hint: Car | None = None,
               from_card: bool = True, said: list[Car] | None = None) -> str:
    car, how, suggest = match_line(snap, ln)
    if hint is not None:  # sent from this car's card; a different car's stock or VIN written on it -> a person
        if car is not None and car.id != hint.id:
            car, how, suggest = None, (f"sent on {hint.label}'s card" if from_card else f"the message says {hint.label}") \
                + f", but the paper says {car.label}", [hint.id, car.id]
        else:
            car, how, suggest = hint, ("sent on this car's card" if from_card else "the stock number typed in the message"), []
            ln.confidence = "high"
    if car is None and not ln.car_id and stores.named(d_vendor(j, did)):
        suggest = [c.id for c in stores.suggest(snap, vars(ln))] or suggest
    if car is None and said and n == 1:  # the message names several cars, or one the paper doesn't agree with
        how += "; the message names " + " and ".join(c.label for c in said[:3])
        suggest = list(dict.fromkeys([c.id for c in said[:3]] + (suggest or [])))
    vals = dict(doc_id=did, n=n, year=ln.year, make=ln.make, model=ln.model, written_id=ln.car_id,
                amount=ln.amount, description=ln.description, corrected=int(ln.corrected),
                confidence=ln.confidence, vendor_key=vk, doc_type=doc_type)
    if car is not None and ln.confidence == "low":
        car, how, suggest = None, f"hard to read; looks like {car.label}", [car.id]
    if car is not None and ln.amount is None:
        car, how, suggest = None, f"no amount could be read for {car.label}", [car.id]
    if car is None:
        lid = _ins(j, bill_lines, **vals, status="review", how=how, suggest=suggest)
        j.db.log("bill_line_review", person=who, doc_id=did, line_id=lid, n=n, written=ln.car_id,
                 what=_ymm(ln.year, ln.make, ln.model), amount=ln.amount, why=how, suggest=suggest)
        return "review"
    twin = _line_twin(j, car.id, vk, ln.amount, did, doc_type)
    if twin is not None:
        lid = _ins(j, bill_lines, **vals, car_id=car.id, status="duplicate",
                   how=f"{car.label} already has {_money(ln.amount)} from this vendor (paper #{twin['doc_id']})",
                   suggest=[car.id])
        j.db.log("bill_line_review", car_id=car.id, person=who, doc_id=did, line_id=lid, n=n,
                 why="possible duplicate", twin=twin["id"])
        return "duplicate"
    lid = _ins(j, bill_lines, **vals, car_id=car.id, status="filed", how=how + _gone_words(car))
    _attach(j, snap, lid, car, sender, who)
    return "filed"


def _start_approval(j: "Jimmy", snap: Snapshot, d: dict, ln: dict, car: Car, s: Any) -> None:
    """A vendor's estimate the team sent in goes for approval like one the vendor sends (Marc, Dec 29: "read and
    applied"). Never twice, and never on top of an estimate that's already approved: that may be the same one."""
    from . import approvals as A
    v = snap.person(s.vendor) if s is not None else None
    if v is None or d["sender_kind"] == "vendor" or j.cfg.read_only or ln["amount"] is None or not s.is_open \
            or not A.needs_estimate(j, s) or s.approved_estimate is not None or s.estimate_status == A.EST_APPROVED:
        return
    if any(e["amount"] is not None and abs(float(e["amount"]) - ln["amount"]) < 0.01 and e["status"] != "superseded"
           for e in j.db.estimates(step_id=s.id)):
        return
    A.receive(j, snap, v, car, s, ln["amount"], ln["description"] or "", d["storage_key"])


def _approval_words(j: "Jimmy", snap: Snapshot, d: dict) -> str:
    out = []
    for ln in lines(j, doc_id=d["id"], status="filed"):
        car = snap.car(ln["car_id"] or "")
        e = next((e for e in j.db.estimates(step_id=ln["step_id"]) if e["file_key"] == d["storage_key"]), None) \
            if car is not None and ln["step_id"] else None
        if e is not None:
            out.append(f"{car.stock} needs before photos before it can be approved." if e["status"] == "needs_photos" else
                       f"{car.stock} is waiting on a second quote." if e["status"] == "second_quote" else
                       f"{car.stock} went for approval.")
    return "".join(" " + x for x in out)


def _line_twin(j: "Jimmy", car_id: str, vk: str, amount: float | None, doc_id: int, doc_type: str = "") -> dict | None:
    if not vk or amount is None:
        return None
    for x in lines(j, car_id=car_id, vendor_key=vk, status="filed"):
        if doc_type and x["doc_type"] and x["doc_type"] != doc_type:
            continue  # the invoice for an estimate at the same price isn't the same paper twice
        if x["doc_id"] != doc_id and x["amount"] is not None and abs(x["amount"] - amount) < 0.01:
            return x
    return None


def _attach(j: "Jimmy", snap: Snapshot, line_id: int, car: Car, sender: Person | None, actor: str) -> None:
    """A line is on a car: find that vendor's step, put the amount there, flag money that doesn't fit."""
    from . import approvals as A
    ln = next(iter(lines(j, id=line_id)))
    d = doc(j, ln["doc_id"])
    vk = ln["vendor_key"] or ""
    steps = [s for s in car.steps if s.vendor and vk and vendor_key(s.vendor) == vk and not offlist.off(car)]  # a sold car's steps stay
    s = (sorted(steps, key=lambda s: (s.bill_status == BILL_RECEIVED, -(s.order or 0)))[0] if steps else None)
    flags: list[str] = []
    if d["doc_type"] == "invoice":
        if s is None:
            if not stores.named(d["vendor"]) and not offlist.off(car):  # a store never has a step
                flags.append("no_step")
        else:
            if s.approved_estimate is not None and (ln["amount"] or 0) > s.approved_estimate + 0.5:
                flags.append(f"over_estimate:{(ln['amount'] or 0) - s.approved_estimate:.2f}")
            elif s.approved_estimate is None and A.needs_estimate(j, s):
                flags.append("no_estimate")
            ch: dict[str, Any] = {"bill_status": BILL_RECEIVED, "has_invoice_file": True}
            if ln["amount"] is not None:
                ch["invoice_amount"] = ln["amount"]
            j._write_step(car, s, ch, actor, f"invoice filed from paper #{d['id']}")
            try:
                blob = j.photo_store.get(d["storage_key"])
                ext = d["storage_key"].rsplit(".", 1)[-1]
                j.k.attach_invoice(s.id, f"invoice-{car.stock}-{s.type}.{ext}", blob, d["content_type"])
            except Exception as e:  # noqa: BLE001
                j.db.log("bill_attach_failed", car_id=car.id, step_id=s.id, error=repr(e)[:200])
            j.db.close_asks(sender.name if sender else actor, s.id)
    if d["doc_type"] == "estimate":
        _start_approval(j, snap, d, ln, car, s)
    _upd(j, bill_lines, line_id, step_id=s.id if s else None, flags=flags or None)
    j.db.log("bill_line_filed", car_id=car.id, step_id=s.id if s else None, person=actor, doc_id=d["id"],
             line_id=line_id, vendor=d["vendor"], amount=ln["amount"], how=ln["how"], flags=flags,
             doc_type=d["doc_type"])
    for f in flags:
        if f.startswith("over_estimate"):
            j.db.log("bill_over_estimate", car_id=car.id, step_id=s.id if s else None, doc_id=d["id"],
                     line_id=line_id, amount=ln["amount"], approved=s.approved_estimate if s else None)


def statement_check(j: "Jimmy", d: dict) -> list[dict]:
    """Each invoice a statement lists, and whether Jimmy already has it."""
    out = []
    for inv in (d.get("reading") or {}).get("invoices", []):
        num = inv.get("number") or ""
        have = [x for x in docs(j, vendor_key=d["vendor_key"], doc_type="invoice", doc_number=num)
                if x["status"] != "duplicate"] if num and d["vendor_key"] else []
        out.append({"number": num, "date": inv.get("date"), "amount": inv.get("amount"),
                    "have": have[0]["id"] if have else None})
    return out


def _label(d: dict) -> str:
    kind = d["doc_type"] if d["doc_type"] in BILL_KINDS else "paper"
    store = stores.named(d["vendor"])
    if store and kind == "invoice":
        kind = "order"
    if not d["vendor"]:
        return (f"{kind.capitalize()}, vendor not named yet" + (f" ({_money(d['total'])})" if d["total"] is not None else ""))
    return (f"{store or d['vendor']} {kind}" + (f" #{d['doc_number']}" if d["doc_number"] else "")
            + (f" ({_money(d['total'])})" if d["total"] is not None else ""))


# ---- a person resolving lines ------------------------------------------------------------
def can_see(j: "Jimmy", p: Person, d: dict, snap: Snapshot | None = None) -> bool:
    """Managers and owners; whoever sent it or has it on their list; the manager of a step it's billed to."""
    if p.kind != "team":
        return False
    if (d["reading"] or {}).get("doc_type") in ("purchase", "payment", "check"):  # what we paid or were paid for a car
        from . import carmoney
        return p.name == d["sender"] or carmoney.can_see(j, p)
    if p.role.lower() in ("owner", "manager") or p.name in (d["assigned_to"], d["sender"]) \
            or p.name == j.cfg.escalation_owner or is_billing(j, p):  # Billing works every bill (Dec 17)
        return True
    if snap is not None:
        for x in lines(j, doc_id=d["id"]):
            found = snap.step(x["step_id"]) if x["step_id"] else None
            if found and found[1].owner == p.name:
                return True
    return False


def find_car(snap: Snapshot, text: str) -> Car | None:
    t = re.sub(r"[^A-Za-z0-9]", "", text or "").upper()
    if not t:
        return None
    hits = [c for c in snap.cars if (c.stock or "").upper() == t or (len(t) >= 5 and (c.vin or "").upper().endswith(t))]
    return hits[0] if len(hits) == 1 else None


def act(j: "Jimmy", snap: Snapshot, p: Person, doc_id: int, form: dict[str, str]) -> str:
    """One button on a paper's page: file a line to a car, skip it, or take it back off a car."""
    d = doc(j, doc_id)
    if d is None or not can_see(j, p, d, snap):
        return "That paper isn't yours to sort out."
    if form.get("action") == "billcom":  # "Send to Bill.com" on the paper's page (owners and managers)
        from . import billcom
        j.db.log("bill_line_action", person=p.name, actor=p.name, doc_id=doc_id, action="billcom", fields={})
        if p.role.lower() not in ("owner", "manager"):
            return "Only an owner or manager can send a bill to Bill.com."
        if not billcom.is_on(j):
            return "Bill.com forwarding is off (Settings > Vendors > Bill.com)."
        return billcom.maybe_forward(j, doc_id, p.name, snap, force=True) or billcom.status_line(j, doc(j, doc_id))[1]
    if form.get("action") in ("paid", "unpaid"):
        j.db.log("bill_line_action", person=p.name, actor=p.name, doc_id=doc_id, action=form["action"],
                 fields={"how": form.get("how", "")[:20]})
        if not (p.role.lower() in ("owner", "manager", "admin") or is_billing(j, p)):
            return "Only billing, managers and owners mark a bill paid or not."
        return set_paid(j, snap, p, doc_id, form["action"], form.get("how", ""))
    if form.get("action") == "vendor":
        j.db.log("bill_line_action", person=p.name, actor=p.name, doc_id=doc_id, action="vendor",
                 fields={"vendor": form.get("vendor", "")[:200]})
        return set_vendor(j, snap, p, doc_id, form.get("vendor", ""))
    if form.get("action") in ("file_total", "skip_total"):  # no line could be read: the whole paper is one line
        if d["status"] != "review" or lines(j, doc_id=doc_id):
            return "That paper already has its lines."
        from .costs import _money as amount_of
        amt = amount_of(form.get("amount")) if form.get("amount") else d["total"]
        if form["action"] == "file_total":
            if offlist.find(j, snap, form.get("stock", "")) is None:
                return "No single car has that stock number or VIN ending. Nothing filed."
            if amt is None:
                return "Type the amount."
        new = _ins(j, bill_lines, doc_id=doc_id, n=1, amount=amt, description="the whole paper", corrected=0,
                   confidence="high", vendor_key=d["vendor_key"], doc_type=d["doc_type"], status="review",
                   how="no line could be read")
        form = {**form, "line": str(new), "action": form["action"].split("_")[0]}
    try:
        lid = int(form.get("line", ""))
    except ValueError:
        return "Pick a line."
    ln = next(iter(lines(j, id=lid, doc_id=doc_id)), None)
    if ln is None:
        return "That line isn't on this paper."
    action = form.get("action", "")
    j.db.log("bill_line_action", person=p.name, actor=p.name, doc_id=doc_id, line_id=lid, action=action,
             fields={k: v for k, v in form.items() if k not in ("me",)})
    j._in_reply_to = p.name
    try:
        if action == "file":
            snap = offlist.own(j, snap, [form.get("car", "")])
            car = snap.car(form.get("car", "")) if form.get("car") else None
            car = car or find_car(snap, form.get("stock", "")) or offlist.find(j, snap, form.get("stock", ""))
            if car is not None and snap.car(car.id) is None:
                snap.cars.append(car)
            if car is None:
                return "No single car has that stock number or VIN ending. Nothing filed."
            if ln["amount"] is None and d["doc_type"] == "invoice":
                from .costs import _money as amount_of
                try:
                    amt = amount_of(form.get("amount"))
                except ValueError:
                    amt = None
                if not amt or amt < 0:
                    return "Type the amount on the receipt, like 84.17. Nothing filed."
                _upd(j, bill_lines, lid, amount=amt)
                ln = {**ln, "amount": amt}
                if d["total"] is None and len(lines(j, doc_id=doc_id)) == 1:
                    _upd(j, bill_docs, doc_id, total=amt)
            return _file(j, snap, d, ln, car, p.name, f"picked by {p.name}", anyway=form.get("anyway") == "1")
        elif action == "skip":
            _upd(j, bill_lines, lid, status="ignored", how=(form.get("why") or "not one of our cars")[:300],
                 resolved_by=p.name, resolved_ts=j.now())
            j.db.log("bill_line_resolved", person=p.name, doc_id=doc_id, line_id=lid, result="ignored")
            msg = f"Line {ln['n']} left off every car."
        elif action == "unfile":
            _upd(j, bill_lines, lid, status="review", how=f"taken off {ln['car_id']} by {p.name}",
                 suggest=[ln["car_id"]] if ln["car_id"] else None, car_id=None, step_id=None, flags=None)
            if d["status"] == "filed":
                _upd(j, bill_docs, doc_id, status="review", assigned_to=d["assigned_to"] or p.name)
            from . import costs
            costs.take_off(j, lid, p.name)
            j.db.log("bill_line_unfiled", car_id=ln["car_id"], person=p.name, doc_id=doc_id, line_id=lid)
            return f"Line {ln['n']} taken off that car. Pick the right one."
        else:
            return "Unknown action."
    finally:
        j._in_reply_to = None
    return msg + _sorted(j, snap, doc_id, p.name)


def _file(j: "Jimmy", snap: Snapshot, d: dict, ln: dict, car: Car, by: str, how: str, anyway: bool = False) -> str:
    """Put a waiting line on its car, unless the car already has the same bill."""
    twin = _line_twin(j, car.id, ln["vendor_key"], ln["amount"], d["id"], d["doc_type"])
    if twin is not None and not anyway:
        _upd(j, bill_lines, ln["id"], car_id=car.id, status="duplicate", suggest=[car.id],
             how=f"{car.label} already has {_money(ln['amount'])} from this vendor (paper #{twin['doc_id']})")
        return (f"{car.label} already has {_money(ln['amount'])} from this vendor. "
                "Press File anyway if it really is a second bill.")
    _upd(j, bill_lines, ln["id"], car_id=car.id, status="filed", how=how + _gone_words(car), resolved_by=by, resolved_ts=j.now())
    _attach(j, snap, ln["id"], car, None, by)
    return f"Line {ln['n']} filed to {car.label}." + _sorted(j, snap, d["id"], by, filed=True)


def _sorted(j: "Jimmy", snap: Snapshot, doc_id: int, by: str, filed: bool = False) -> str:
    """After a line is filed or left off: is the paper finished, does it go to Bill.com, is it a cost?"""
    msg = ""
    left = [x for x in lines(j, doc_id=doc_id) if x["status"] in ("review", "duplicate")]
    if not left:
        _upd(j, bill_docs, doc_id, status="filed")
        j.db.log("bill_doc_done", person=by, doc_id=doc_id, by=by)
        msg += " Every line is sorted. Thanks!"
    from . import billcom  # a possible duplicate sorted out: the invoice may go to Bill.com now
    sent = billcom.maybe_forward(j, doc_id, by, snap)
    if filed:
        from . import costs
        told = costs.from_doc(j, snap, doc_id, by)
        msg += f" {told}" if told else ""
    return msg + (" " + sent if sent else "")


# ---- to-do list ------------------------------------------------------------------------------
def tasks(j: "Jimmy", snap: Snapshot, p: Person) -> list:
    """On a team member's list: papers with lines they have to match; bills over the estimate."""
    from . import todo
    if p.kind != "team":
        return []
    out = []
    code = todo.code(j.cfg, p.name, j.db)
    for d in docs(j, status="need_vendor", assigned_to=p.name):
        rd = d["reading"] or {}
        n = len(rd.get("lines") or [])
        img = [f"/t/{code}/bills/{d['id']}/file"] if (d["content_type"] or "").startswith("image/") else []
        out.append(todo.Task(f"bill:{d['id']}", "Invoices to file", f"Which vendor is this {d['doc_type']} from?",
                             (f"{n} car{'s' if n != 1 else ''}, {_money(d['total'])}. " if n else "")
                             + (f"The paper says {rd['vendor']}, but it may be someone else's pad. " if rd.get("vendor") else "")
                             + "Nothing is filed until the vendor is named.",
                             [("open", "Name the vendor")], href=f"/t/{code}/bills/{d['id']}", urgent=True, images=img))
    for d in docs(j, doc_type="invoice", status=["filed", "review"]):  # paid or not? (Dec 17)
        if paid_state(d) != "unclear" or p.name not in paid_asker(j, snap, d):
            continue
        img = [f"/t/{code}/bills/{d['id']}/file"] if (d["content_type"] or "").startswith("image/") else []
        why = (d.get("reading") or {}).get("paid_why") or ""
        out.append(todo.Task(f"billpaid:{d['id']}", "Invoices to file", f"Paid or not? {_label(d)}",
                             (f"The paper says \"{why}\". " if why else "") + "Jimmy can't tell if it's already paid. "
                             "Not paid: it goes to Bill.com for payment. Paid: it's added as a cost and not sent.",
                             [("unpaid", "Not paid: send to Bill.com"), ("paid", "Already paid")],
                             urgent=True, images=img))
    for d in billing_queue(j) if is_billing(j, p) else []:  # no stock # or VIN: the billing team's
        ls = lines(j, doc_id=d["id"])
        bare = no_car_id(j, d["id"])
        left = [x for x in ls if x["status"] in ("review", "duplicate")]
        title = (f"No stock # or VIN: {_label(d)}" if ls else f"No cars Jimmy could read: {_label(d)}")
        detail = ((f"{len(bare)} line{'s' if len(bare) != 1 else ''} with no stock number or VIN"
                   + (f" ({len(left)} to match in all)" if len(left) > len(bare) else "") + ": "
                   + "; ".join(f"line {x['n']}: {_ymm(x['year'], x['make'], x['model']) or '?'} {_money(x['amount'])}"
                               for x in left[:4]) + ". ") if ls else "") \
            + f"From {d['sender'] or '?'}, {fmt_time(j.cfg, d['ts'])}. Find the car, or mark it not ours."
        img = [f"/t/{code}/bills/{d['id']}/file"] if (d["content_type"] or "").startswith("image/") else []
        out.append(todo.Task(f"bill:{d['id']}", "Invoices to file", title, detail,
                             [("open", "Find the car")], href=f"/t/{code}/bills/{d['id']}", urgent=True,
                             images=img))
    for d in docs(j, status="review", assigned_to=p.name):
        ls = lines(j, doc_id=d["id"])
        left = [x for x in ls if x["status"] in ("review", "duplicate")]
        n = len(ls)
        title = (f"Match {len(left)} car{'s' if len(left) != 1 else ''} on the {_label(d)}" if ls
                 else f"Read the {_label(d)}: Jimmy couldn't")
        detail = (f"{n - len(left)} of {n} lines filed to their cars. "
                  + "; ".join(f"line {x['n']}: {_ymm(x['year'], x['make'], x['model']) or '?'} "
                              f"{x['written_id'] or ''} {_money(x['amount'])}" for x in left[:4])
                  ) if ls else "Open it, then file it or tell Jimmy it isn't ours."
        img = [f"/t/{code}/bills/{d['id']}/file"] if (d["content_type"] or "").startswith("image/") else []
        out.append(todo.Task(f"bill:{d['id']}", "Invoices to file", title, detail,
                             [("open", "Match the cars")], href=f"/t/{code}/bills/{d['id']}", urgent=True,
                             images=img))
    from . import speed
    for x in speed.rows("filed_bill_lines", lambda: lines(j, status="filed")):
        f = [f for f in (x["flags"] or []) if f.startswith(("over_estimate", "no_estimate"))]
        if not f or x["flag_seen_by"]:
            continue
        found = snap.step(x["step_id"]) if x["step_id"] else None
        if not found:
            continue
        car, s = found
        if (s.owner or j.cfg.escalation_owner) != p.name:
            continue
        if f[0].startswith("over_estimate"):
            over = float(f[0].split(":", 1)[1])
            title = f"Bill over the estimate: {car.label}"
            detail = (f"{s.vendor} billed {_money(x['amount'])} for {s.type}; approved estimate "
                      f"{_money(s.approved_estimate)} ({_money(over)} over). Jimmy didn't approve anything.")
        else:
            title = f"Bill with no approved estimate: {car.label}"
            detail = f"{s.vendor} billed {_money(x['amount'])} for {s.type}, and no estimate was approved."
        d = doc(j, x["doc_id"])
        img = [f"/t/{code}/bills/{d['id']}/file"] if (d["content_type"] or "").startswith("image/") else []
        out.append(todo.Task(f"billflag:{x['id']}", "Invoices to file", title,
                             detail + (f" Line {x['n']} on the paper." if x["n"] else ""), [("seen", "Got it")],
                             images=img))
    return out


def todo_act(j: "Jimmy", p: Person, kind: str, ref: str, action: str) -> str:
    if kind == "billpaid" and action in ("paid", "unpaid") and ref.isdigit():
        snap = j.k.snapshot()
        d = doc(j, int(ref))
        if d is None or p.name not in paid_asker(j, snap, d):
            return "That isn't on your list."
        return set_paid(j, snap, p, int(ref), action)
    if kind == "billflag" and action == "seen" and ref.isdigit():
        _upd(j, bill_lines, int(ref), flag_seen_by=p.name)
        j.db.log("bill_flag_seen", person=p.name, line_id=int(ref))
        return "Got it."
    return "Open the paper to match the cars."


# ---- pages --------------------------------------------------------------------------------
CSS = """.bl td,.bl th{vertical-align:top}.bl .st{font-size:12px;padding:2px 8px;border-radius:10px;background:#eef1f5;
white-space:nowrap}.st.filed{background:#e8f5e9;color:#1b5e20}.st.review,.st.duplicate{background:#fff3e0;color:#8a4b00}
.st.ignored{background:#eee;color:#666}.flag{color:#c62828;font-size:12px}.paper img{max-width:100%;border:1px solid #ddd;
border-radius:8px}.paper{max-width:560px;position:sticky;top:12px;align-self:start}.fix{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;align-items:center}
.fix input[type=text]{width:130px;font-size:15px;padding:8px}.fix button{font-size:13px;padding:7px 10px}
.fix button.sec{background:#fff;color:#2b2f36;border:1px solid #c9cdd3}.two{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);gap:16px}
@media(max-width:800px){.two{grid-template-columns:1fr}}"""

STATUS_WORDS = {"filed": "Filed", "review": "Needs a person", "duplicate": "Possible duplicate",
                "ignored": "Left off", "statement": "Statement", "not_a_bill": "Not a bill",
                "need_vendor": "Which vendor?", "applied": "Read and applied"}
DOC_WORDS = dict(STATUS_WORDS, duplicate="Duplicate, nothing filed")


def _flag_text(x: dict) -> str:
    out = []
    for f in x["flags"] or []:
        if f.startswith("over_estimate"):
            out.append(f"{_money(float(f.split(':', 1)[1]))} over the approved estimate")
        elif f == "no_estimate":
            out.append("no approved estimate")
        elif f == "no_step":
            out.append("no recon step for this vendor on the car")
    return "; ".join(out)


def paid_card(d: dict, post_to: str, hidden: str) -> str:
    """Paid or not, with the buttons to change it (billing, managers, owners)."""
    if d["doc_type"] != "invoice" or d["status"] in ("duplicate", "need_vendor"):
        return ""
    st = paid_state(d)
    color = {"paid": "#1b5e20", "unclear": "#8a4b00"}.get(st, "#4a4f57")

    def btn(action: str, label: str, sec: bool) -> str:
        return (f"<form method=post action='{escape(post_to)}' style='display:inline'>{hidden}"
                f"<input type=hidden name=action value={action}><button{' class=sec' if sec else ''}>{label}</button></form>")
    btns = ((btn("unpaid", "Not paid: send to Bill.com", False) + " " + btn("paid", "Already paid", True))
            if st == "unclear" else btn("unpaid", "It's not paid", True) if st == "paid"
            else btn("paid", "It's already paid", True))
    return f"<div class=fix style='margin:6px 0'><b style='color:{color}'>{escape(paid_words(d))}</b> {btns}</div>"


def doc_page_body(j: "Jimmy", snap: Snapshot, d: dict, post_to: str, file_url: str, car_href: Any,
                  flash: str = "", hidden: str = "", can_send: bool = False) -> str:
    """The paper next to what Jimmy read, with a box on every line a person has to match."""
    snap = offlist.own(j, snap, [i for x in lines(j, doc_id=d["id"]) for i in (x["car_id"], *(x["suggest"] or []))])
    h = [f"<style>{CSS}</style>"]
    if flash:
        h.append(f"<p class=flash>{escape(flash)}</p>")
    src = SOURCES.get(d["source"], d["source"] or "")
    h.append(f"<p class=muted>{escape(src)} from {escape(d['sender'] or '?')} · {fmt_time(j.cfg, d['ts'])}"
             + (f" · paper date {escape(d['doc_date'])}" if d["doc_date"] else "")
             + f" · <b>{DOC_WORDS.get(d['status'], d['status'])}</b>"
             + (f" · on {escape(whose(d['assigned_to']))} list" if d["status"] in ("review", "need_vendor") and d["assigned_to"] else "")
             + "</p>")
    if d["message"]:
        h.append(f"<p class=muted>They wrote: “{escape(d['message'][:300])}”</p>")
    if d["note"]:
        h.append(f"<p class=flag>{escape(d['note'])}</p>")
    if d["dup_of"]:
        h.append(f"<p>Duplicate of paper #{d['dup_of']}. Nothing was filed from this copy.</p>")
    from . import billcom
    h.append(paid_card(d, post_to, hidden))
    h.append(billcom.doc_card(j, d, post_to, hidden, can_send))
    printed = (d.get("reading") or {}).get("vendor") or ""
    if d["status"] == "need_vendor":
        opts = "".join(f"<option value='{escape(n)}'>" for n in vendor_names(snap))
        h.append("<div class=card style='border-left:4px solid #c62828'><b>Which vendor is this from?</b> "
                 + (f"The paper says <b>{escape(printed)}</b>, but people write on other businesses' pads, so Jimmy "
                    "doesn't go by the letterhead. " if printed else "")
                 + "Nothing is filed until it's named."
                 f"<form method=post action='{escape(post_to)}' class=fix>{hidden}<input type=hidden name=action value=vendor>"
                 "<input type=text name=vendor list=vendors required placeholder='Vendor name' style='width:220px'>"
                 f"<datalist id=vendors>{opts}</datalist><button>File it</button></form></div>")
    elif printed and d["vendor"] and vendor_key(printed) != vendor_key(d["vendor"]):
        h.append(f"<p class=muted>Printed on the paper: {escape(printed)} (not the vendor)</p>")
    img = (f"<a href='{escape(file_url)}'><img src='{escape(file_url)}' alt='the paper'></a>"
           if (d["content_type"] or "").startswith("image/") else f"<p><a href='{escape(file_url)}'>Open the PDF</a></p>")
    right = []
    if d["status"] == "statement":
        rows = statement_check(j, d)
        right.append("<p class=muted>A statement sums up invoices. Its amounts are never added to a car's cost.</p>"
                     "<table class=bl><tr><th>Invoice</th><th>Date</th><th>Amount</th><th>Jimmy has it?</th></tr>")
        for r in rows:
            right.append(f"<tr><td>{escape(r['number'] or '?')}</td><td>{escape(str(r['date'] or ''))}</td>"
                         f"<td>{_money(r['amount'])}</td><td>{'Yes, paper #' + str(r['have']) if r['have'] else '<b>Not yet</b>'}</td></tr>")
        right.append("</table>")
    else:
        ls = lines(j, doc_id=d["id"])
        if d["status"] == "need_vendor":
            rl = (d.get("reading") or {}).get("lines") or []
            right.append("<p class=muted>What Jimmy read. Each line goes to its car once the vendor is named.</p>"
                         "<table class=bl><tr><th>#</th><th>On the paper</th><th>Amount</th></tr>"
                         + "".join(f"<tr><td>{i}</td><td>{escape(_ymm(x.get('year') or '', x.get('make') or '', x.get('model') or ''))}"
                                   f"<br><small>{escape(x.get('car_id') or '')}</small></td><td>{_money(x.get('amount'))}</td></tr>"
                                   for i, x in enumerate(rl, 1)) + "</table>")
        elif not ls:
            right.append("<p>No lines read from this paper.</p>")
            if d["status"] == "review":
                right.append(f"<p>Type the car it's for and the whole amount goes on it.</p>"
                             f"<form method=post action='{escape(post_to)}' class=fix>{hidden}"
                             "<input type=hidden name=action value=file_total>"
                             "<input type=text name=stock list=cstcars required placeholder='Stock or VIN end' autocomplete=off>"
                             f"<input type=text name=amount inputmode=decimal required placeholder='Amount' "
                             f"value='{'' if d['total'] is None else format(d['total'], '.2f')}'><button>File</button></form>"
                             f"<form method=post action='{escape(post_to)}' class=fix>{hidden}"
                             "<input type=hidden name=action value=skip_total>"
                             "<button class=sec>Not our car / skip</button></form>")
        else:
            right.append("<table class=bl><tr><th>#</th><th>On the paper</th><th>Amount</th><th>Car</th></tr>")
        for x in ls:
            car = snap.car(x["car_id"]) if x["car_id"] else None
            what = escape(_ymm(x["year"], x["make"], x["model"]) or "?") + \
                (f"<br><small>{escape(x['written_id'])}</small>" if x["written_id"] else "")
            if x["description"]:
                what += f"<br><small>{escape(x['description'][:120])}</small>"
            amt = _money(x["amount"]) + ("<br><small>corrected on paper</small>" if x["corrected"] else "")
            st = f"<span class='st {x['status']}'>{STATUS_WORDS.get(x['status'], x['status'])}</span>"
            cell = [st]
            if car is not None and x["status"] == "filed":
                cell.append(f" <a href='{escape(car_href(car))}'>{escape(car.label)}</a>")
                if x["how"]:
                    how = x["how"] if x["how"].startswith("picked") else "by " + x["how"]
                    cell.append(f"<br><small>{escape(how)}</small>")
                ft = _flag_text(x)
                if ft:
                    cell.append(f"<br><span class=flag>{escape(ft)}</span>")
                cell.append(f"<form method=post action='{escape(post_to)}' class=fix>{hidden}"
                            f"<input type=hidden name=line value={x['id']}><button class=sec name=action value=unfile>"
                            "Wrong car</button></form>")
            elif x["status"] in ("review", "duplicate"):
                cell.append(f"<br><small>{escape(x['how'] or '')}</small>")
                sug = [snap.car(c) for c in (x["suggest"] or [])]
                if stores.named(d["vendor"]) and not x["written_id"]:
                    sug += [c for c in stores.suggest(snap, x) if c not in sug]
                btns = "".join(
                    f"<button name=car value='{escape(c.id)}'>{escape(c.label)}</button>" for c in sug if c)
                anyway = "<input type=hidden name=anyway value=1>" if x["status"] == "duplicate" else ""
                cell.append(f"<form method=post action='{escape(post_to)}' class=fix>{hidden}{anyway}"
                            f"<input type=hidden name=line value={x['id']}><input type=hidden name=action value=file>"
                            + (btns.replace("<button", "<button title='File to this car'") if btns else "")
                            + "<input type=text name=stock list=cstcars placeholder='Stock or VIN end' autocomplete=off>"
                            + ("<input type=text name=amount inputmode=decimal placeholder='Amount'>"
                               if x["amount"] is None and d["doc_type"] == "invoice" else "")
                            + ("<button>File anyway</button>" if x["status"] == "duplicate" else "<button>File</button>")
                            + "</form>"
                            f"<form method=post action='{escape(post_to)}' class=fix>{hidden}"
                            f"<input type=hidden name=line value={x['id']}><input type=hidden name=action value=skip>"
                            "<button class=sec>Not our car / skip</button></form>")
            elif x["status"] == "ignored":
                cell.append(f"<br><small>{escape(x['how'] or '')} ({escape(x['resolved_by'] or '')})</small>")
            right.append(f"<tr><td>{x['n']}</td><td>{what}</td><td>{amt}</td><td>{''.join(cell)}</td></tr>")
        if ls:
            tot = sum(x["amount"] or 0 for x in ls)
            right.append(f"<tr><td></td><td><b>Lines total</b></td><td><b>{_money(tot)}</b></td><td>"
                         + (f"Paper says {_money(d['total'])}" if d["total"] is not None else "") + "</td></tr></table>")
    if d["status"] == "review":  # type a model or a stock number and pick the car
        from .costs import car_list
        h.append(car_list(snap))
    h.append(f"<div class=two><div class='card paper'>{img}</div><div class=card>{''.join(right)}</div></div>")
    return "".join(h)


def inbox_body(j: "Jimmy", snap: Snapshot, flash: str = "") -> str:
    """Office > Invoices on the dashboard: upload, what needs a person, statements, everything received."""
    from . import billcom
    ds = list(reversed(docs(j)))
    need = [d for d in ds if d["status"] in ("review", "need_vendor")]
    flagged = [x for x in lines(j, status="filed") if any(f.startswith(("over_estimate", "no_estimate"))
                                                          for f in (x["flags"] or []))]
    h = [f"<style>{CSS}</style>"]
    if flash:
        h.append(f"<p class=flash>{escape(flash)}</p>")
    bc_line = (f" Final invoices then go on to Bill.com ({escape(billcom.address(j))}), once." if billcom.is_on(j) else
               " <a href='/dashboard/settings/vendors#billcom'>Bill.com forwarding</a> is off.")
    h.append("<div class=card><b>Send Jimmy a bill.</b> Text a photo to (717) 899-9707, email it to "
             f"{escape(billcom.inbox_address(j))}, "
             "or upload it here. Invoices, estimates and statements; one car or a whole sheet of cars. Jimmy always "
             "asks which vendor it's from (the paper may be someone else's pad)." + bc_line +
             "<form method=post action='/dashboard/bills' enctype='multipart/form-data' class=fix style='margin-top:8px'>"
             "<input type=file name=file accept='image/*,application/pdf' multiple required>"
             "<input type=text name=vendor list=upvendors required placeholder='Which vendor is it from?' style='width:240px'>"
             f"<datalist id=upvendors>{''.join(f'<option value={chr(39)}{escape(n)}{chr(39)}>' for n in vendor_names(snap))}</datalist>"
             "<input type=text name=note placeholder='Note (optional)' style='width:200px'>"
             "<button>Send to Jimmy</button></form></div>")

    def row(d: dict) -> str:
        ls = lines(j, doc_id=d["id"])
        filed = sum(1 for x in ls if x["status"] == "filed")
        left = sum(1 for x in ls if x["status"] in ("review", "duplicate"))
        cars = (f"{filed} of {len(ls)} filed" + (f", {left} to match" if left else "") if ls
                else f"see #{d['dup_of']}" if d["dup_of"] else "")
        return (f"<tr><td><a href='/dashboard/bills/{d['id']}'>{escape(_label(d))}</a><br><small>"
                f"{escape(SOURCES.get(d['source'], d['source'] or ''))} from {escape(d['sender'] or '?')} · "
                f"{fmt_time(j.cfg, d['ts'])}</small></td><td>{escape(cars)}</td><td><span class='st {d['status']}'>"
                f"{DOC_WORDS.get(d['status'], d['status'])}</span>"
                + (f"<br><small>on {escape(whose(d['assigned_to']))} list</small>" if d["status"] in ("review", "need_vendor") and d["assigned_to"] else "")
                + (f"<br><small>{escape(bc)}</small>" if (bc := billcom.short(j, d)) else "")
                + "</td></tr>")

    h.append(f"<h2>Needs a person ({len(need)})</h2>")
    h.append("<div class=card><table class=bl><tr><th>Paper</th><th>Cars</th><th>Status</th></tr>"
             + "".join(row(d) for d in need) + "</table></div>" if need else
             "<div class=card>Nothing waiting. Every line Jimmy read is on a car.</div>")
    if flagged:
        h.append(f"<h2>Bills that don't match the estimate ({len(flagged)})</h2><div class=card><table class=bl>"
                 "<tr><th>Car</th><th>Vendor</th><th>Billed</th><th>What's off</th></tr>")
        for x in flagged:
            car = snap.car(x["car_id"])
            d = doc(j, x["doc_id"])
            h.append(f"<tr><td>{escape(car.label if car else x['car_id'] or '?')}</td><td>{escape(d['vendor'] or '')}</td>"
                     f"<td><a href='/dashboard/bills/{d['id']}'>{_money(x['amount'])}</a></td>"
                     f"<td class=flag>{escape(_flag_text(x))}</td></tr>")
        h.append("</table><p class=muted>Jimmy never approves a bill. These go to the step's manager.</p></div>")
    st = [d for d in ds if d["status"] == "statement"]
    if st:
        h.append("<h2>Statements</h2><div class=card><table class=bl><tr><th>Statement</th><th>Invoices</th></tr>")
        for d in st:
            rows = statement_check(j, d)
            miss = [r["number"] for r in rows if not r["have"]]
            h.append(f"<tr><td><a href='/dashboard/bills/{d['id']}'>{escape(_label(d))}</a><br><small>"
                     f"{fmt_time(j.cfg, d['ts'])}</small></td><td>{len(rows) - len(miss)} of {len(rows)} on file"
                     + (f"<br><small>Missing: {escape(', '.join(miss[:8]))}</small>" if miss else "") + "</td></tr>")
        h.append("</table></div>")
    rest = [d for d in ds if d["status"] not in ("review", "need_vendor", "statement", "not_a_bill")
            and (d["reading"] or {}).get("doc_type") not in ("purchase", "payment", "check")][:60]
    h.append("<h2>Everything received</h2><div class=card>"
             + ("<table class=bl><tr><th>Paper</th><th>Cars</th><th>Status</th></tr>" + "".join(row(d) for d in rest)
                + "</table>" if rest else "Nothing yet.") + "</div>")
    return "".join(h)


def car_section(j: "Jimmy", car: Car, base: str) -> str:
    """Car page: every invoice and forwarded estimate filed to this car."""
    from . import billcom
    ls = [x for x in lines(j, car_id=car.id) if x["status"] in ("filed", "duplicate")]
    if not ls:
        return ""
    steps = {s.id: s for s in car.steps}
    h = ["<h2>Invoices and bills</h2><div class=card><table><tr><th>Copy</th><th>Received</th><th>Vendor</th>"
         "<th>Amount</th><th>Paper</th></tr>"]
    total = 0.0
    for x in ls:
        d = doc(j, x["doc_id"])
        s = steps.get(x["step_id"] or "")
        kind = {"estimate": "Estimate", "invoice": "Invoice"}.get(d["doc_type"], d["doc_type"].title())
        if x["status"] == "filed" and d["doc_type"] == "invoice":
            total += x["amount"] or 0
        ft = _flag_text(x) if x["status"] == "filed" else "possible duplicate, waiting on a person"
        thumb = (f"<a href='{base}/bill/{d['id']}'><img src='{base}/bill/{d['id']}' alt='the paper' "
                 f"style='height:72px;max-width:72px;object-fit:cover;border:1px solid #ddd;border-radius:6px'></a>"
                 if (d["content_type"] or "").startswith("image/") else f"<a href='{base}/bill/{d['id']}'>PDF</a>")
        h.append(f"<tr><td>{thumb}</td><td>{fmt_time(j.cfg, d['ts'], '%a %-m/%-d')}<br><small>{escape(SOURCES.get(d['source'], ''))} "
                 f"from {escape(d['sender'] or '?')}</small></td><td>{escape(d['vendor'] or '?')}"
                 f"{'<br><small>' + escape(s.type) + '</small>' if s else ''}</td><td>{_money(x['amount'])}</td>"
                 f"<td><a href='{base}/bill/{d['id']}'>{kind}{' #' + escape(d['doc_number']) if d['doc_number'] else ''}</a>"
                 + (f" <small>(line {x['n']} of a sheet)</small>" if len(lines(j, doc_id=d["id"])) > 1 else "")
                 + (f"<br><span class=flag style='color:#c62828;font-size:12px'>{escape(ft)}</span>" if ft else "")
                 + (f"<br><small style='color:#1b5e20'>{escape(bc)}</small>" if (bc := billcom.short(j, d)) else "")
                 + "</td></tr>")
    h.append(f"<tr><td></td><td></td><td><b>Invoiced</b></td><td><b>{_money(total)}</b></td><td></td></tr></table></div>")
    return "".join(h)


def file_for_car(j: "Jimmy", car: Car, doc_id: int) -> tuple[bytes, str] | None:
    if not any(x["car_id"] == car.id for x in lines(j, doc_id=doc_id)):
        return None
    d = doc(j, doc_id)
    return j.photo_store.get(d["storage_key"]), d["content_type"]


# ---- web routes ----------------------------------------------------------------------------
def register_staff(app: Any, j: "Jimmy") -> None:
    """/t/<code>/bills/<id>: the person a paper is assigned to matches its cars from their own list."""
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from . import carpage, todo
    from .dashboard import page

    def viewer(c: str, doc_id: int) -> tuple[Snapshot, Person, dict]:
        snap = j.k.snapshot()
        name = todo.lookup(j.cfg, c, j.db, [p.name for p in snap.team if p.contact_status != "Inactive"])
        p = snap.person(name) if name else None
        d = doc(j, doc_id)
        if p is None or d is None or not can_see(j, p, d, snap):
            raise HTTPException(404)
        return snap, p, d

    @app.get("/t/{c}/bills/{doc_id}", response_class=HTMLResponse)
    def staff_doc(c: str, doc_id: int, msg: str = "") -> str:
        snap, p, d = viewer(c, doc_id)
        j.db.log("page_opened", person=p.name, page="bill", doc_id=doc_id)
        body = doc_page_body(j, snap, d, f"/t/{c}/bills/{doc_id}", f"/t/{c}/bills/{doc_id}/file",
                             lambda car: carpage.path(j.cfg, car) + f"?me={c}", msg,
                             can_send=p.role.lower() in ("owner", "manager"))
        return page(_label(d), f"Glenside Auto Sales · <a href='/t/{c}' style='color:inherit'>back to my list</a>", body)

    @app.post("/t/{c}/bills/{doc_id}")
    async def staff_doc_act(c: str, doc_id: int, req: Request) -> Response:
        snap, p, _d = viewer(c, doc_id)
        form = {k: str(v) for k, v in (await req.form()).items()}
        msg = act(j, snap, p, doc_id, form)
        return RedirectResponse(f"/t/{c}/bills/{doc_id}?msg={quote(msg)}", status_code=303)

    @app.get("/t/{c}/bills/{doc_id}/file")
    def staff_doc_file(c: str, doc_id: int) -> Response:
        _s, _p, d = viewer(c, doc_id)
        return Response(j.photo_store.get(d["storage_key"]), media_type=d["content_type"])


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Invoices (managers and owners), and the Bill.com settings form."""
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, Response

    from . import billcom, carpage
    from .dashboard import adapt, page

    billcom.register(app, j, need, go, edited)

    def money_ok(u: Any, d: dict | None) -> bool:
        """What we paid or were paid for a car is for Owners and Billing, like the car page's card."""
        from . import carmoney
        return d is not None and ((d["reading"] or {}).get("doc_type") not in ("purchase", "payment", "check") or u.owner
                                  or u.name == d["sender"] or carmoney.can_see(j, u.person))

    @app.get("/dashboard/bills", response_class=HTMLResponse)
    def inbox(req: Request, msg: str = "") -> str:
        snap, u = need(req)
        from . import training
        n = len(docs(j, status=["review", "need_vendor"]))
        return adapt(j, page("Invoices", f"Glenside Auto Sales · forwarded bills · {n} need a person",
                             training.page_link("invoices") + inbox_body(j, snap, msg)), u, "/bills")

    @app.post("/dashboard/bills")
    async def upload(req: Request) -> Response:
        snap, u = need(req)
        data = await req.form()
        note = str(data.get("note") or "")
        vendor = str(data.get("vendor") or "").strip()
        done = []
        for v in data.getlist("file"):
            if not hasattr(v, "read"):
                continue
            from . import imagefix
            got = await imagefix.read_upload(v, "file")  # HEIC -> JPEG, kept readable
            if not got:
                continue
            b, ctype = got
            if not (ctype.startswith("image/") or ctype == "application/pdf"):
                continue
            res = ingest(j, snap, source="upload", blob=b, ctype=ctype, sender=u.person if u.on_sheet else None,
                         by=u.name, from_addr=u.email, message=note, vendor=vendor)
            from . import papers
            papers.take(j, snap, u.person if u.on_sheet else None, res, getattr(v, "filename", "") or "")
            done.append(res)
        edited(u, "bills", {"action": "upload", "files": str(len(done)), "note": note}, req)
        if not done:
            return go("/dashboard/bills", "Pick a photo or PDF.")
        if len(done) == 1:
            return go(f"/dashboard/bills/{done[0]['doc_id']}", done[0]["reply"][:1].upper() + done[0]["reply"][1:])
        return go("/dashboard/bills", " ".join(r["reply"] for r in done))

    @app.get("/dashboard/bills/{doc_id}", response_class=HTMLResponse)
    def doc_get(req: Request, doc_id: int, msg: str = "") -> str:
        snap, u = need(req)
        d = doc(j, doc_id)
        if not money_ok(u, d):
            raise HTTPException(404)
        body = doc_page_body(j, snap, d, f"/dashboard/bills/{doc_id}", f"/dashboard/bills/{doc_id}/file",
                             lambda car: carpage.path(j.cfg, car), msg, can_send=True)
        return adapt(j, page(_label(d), "Glenside Auto Sales · <a href='/dashboard/bills' style='color:inherit'>"
                             "all invoices</a>", body), u, "/bills")

    @app.post("/dashboard/bills/{doc_id}")
    async def doc_post(req: Request, doc_id: int) -> Response:
        snap, u = need(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "bills", form, req)
        p = u.person
        if not u.on_sheet or p.kind != "team" or not (p.role.lower() in ("owner", "manager") or is_billing(j, p)):
            from .models import Person as _P
            p = _P(id="", name=u.name, kind="team", role=u.role)
        return go(f"/dashboard/bills/{doc_id}", act(j, snap, p, doc_id, form))

    @app.get("/dashboard/bills/{doc_id}/file")
    def doc_file(req: Request, doc_id: int) -> Response:
        _snap, u = need(req)
        d = doc(j, doc_id)
        if not money_ok(u, d):
            raise HTTPException(404)
        return Response(j.photo_store.get(d["storage_key"]), media_type=d["content_type"])
