"""Files that reached Jimmy before he could read every kind of file (Marc, Dec 30: "can you scan the inbox with the new
read feature?" ... "And old texts"). The new reading (papers.py, stores.py, ocr.py) went live Dec 30, 6:25 AM ET.

1. Jimmy finds the files: photos and PDFs on Inbox emails (old emails brought in from a mailbox file too), papers
   people texted or emailed that weren't bills, bills still waiting for a vendor's name, and invoices filed to a car
   since the cost start day with no cost. The same file is looked at once.
2. He reads them a few at a time, each hour, newest first, and says what he would do. Nothing changes yet.
3. An owner sees the list (Office > Inbox > Old files) and presses one button. The ticked ones are applied the way new
   ones are.

Old papers are riskier than new ones, so only what's plain is ready, and everything else stays where it was:
  - a cost only when the paper's own date is on or after the day costs moved to Jimmy (costs.start): earlier costs came
    from Kintone's boxes. Never when that amount, that paper or that step's bill is already there
  - never to Bill.com by itself: it may be paid already. A person can press Send (billcom.blocker)
  - no texts, no questions, no to-do cards, no approvals from old estimates, no money put on a sale, no car moves
  - papers from people who aren't on our lists wait for a person, unread"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import JSON, Column, DateTime, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata
from .util import fmt_date, fmt_time, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Person, Snapshot

BEFORE = datetime(2026, 12, 30, 11, 25, tzinfo=timezone.utc)  # when the new reading went live
FOUND, READY, BUSY, APPLIED, DUP, PERSON, NOTHING = "found", "ready", "applying", "applied", "duplicate", "person", "nothing"
K_MAIL, K_DOCS, K_LOCK = "oldfiles:inbox_id", "oldfiles:doc_id", "oldfiles:lock"
LOCK_MIN = 45
PER_RUN = 60  # read in one hourly run
LIMIT = 400  # read without an owner asking for more: each one costs a few cents
SMALL = 15_000  # bytes: a picture under this is a signature's logo, not a photo of a paper
TRIES = 2
CARDS_BEFORE = datetime(2027, 1, 2, 6, 0, tzinfo=timezone.utc)  # open Inbox cards from before the Jan 1 night update
CARD_TRIES = 5  # one try an hour, so an hour when Claude is down doesn't use them up
K_CARDS = "oldfiles:cards2"  # the cards read again, or tried: {id: tries}. "2": the Dec 31 night try left cards unread
OTHER_FILES = re.compile(r"\.(xlsx?|csv|docx?|eml)$", re.I)

old_files = Table(
    "old_files",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), index=True),  # when the file reached us
    Column("sha256", String(64), unique=True),
    Column("name", String(300)),
    Column("storage_key", String(400)),
    Column("content_type", String(100)),
    Column("source", String(16)),  # sms / email / upload
    Column("sender", String(200)),
    Column("from_addr", String(200)),
    Column("message", Text),
    Column("doc_id", Integer),  # its row on Office > Invoices (bills.py), when it has one
    Column("inbox_ids", JSON),  # the Inbox emails it's on
    Column("status", String(16), index=True),
    Column("doc_type", String(30)),
    Column("reading", JSON),
    Column("what", Text),  # what Jimmy would do, or did, or why a person has to
    Column("tries", Integer),
    Column("read_ts", DateTime(timezone=True)),
    Column("done_ts", DateTime(timezone=True)),
    Column("done_by", String(200)),
)


# ---- storage -----------------------------------------------------------------------------------------
def rows(j: "Jimmy", *where: Any) -> list[dict]:
    with j.db.engine.connect() as c:
        return [_row(r) for r in c.execute(select(old_files).where(*where).order_by(old_files.c.ts.desc(), old_files.c.id.desc()))]


def get(j: "Jimmy", rid: int) -> dict | None:
    return next(iter(rows(j, old_files.c.id == rid)), None)


def _set(j: "Jimmy", rid: int, **vals: Any) -> None:
    with j.db.engine.begin() as c:
        c.execute(update(old_files).where(old_files.c.id == rid).values(**vals))


def _add(j: "Jimmy", **vals: Any) -> None:
    with j.db.engine.begin() as c:
        c.execute(insert(old_files).values(tries=0, **vals))


def _utc(t: Any) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def blob_of(j: "Jimmy", r: dict) -> tuple[bytes, str]:
    from . import imagefix
    ctype = "application/pdf" if (r["name"] or "").lower().endswith(".pdf") else r["content_type"] or ""
    blob = j.photo_store.get(r["storage_key"])
    return (blob, ctype) if r["doc_id"] else imagefix.fix(blob, ctype, r["name"] or "")


# ---- 1. finding them -----------------------------------------------------------------------------------
def find(j: "Jimmy", snap: "Snapshot") -> int:
    """Every old file not on the list yet. Picks up where it stopped, so a big mailbox isn't gone through twice."""
    from . import bills, costs, imagefix, inbox
    n = 0
    have = {r["sha256"]: r for r in rows(j)}
    mark = int(j.db.get(K_DOCS) or 0)
    no_cost = {d["id"] for _, d, _ in costs.forwarded(j, snap) if d["doc_type"] == "invoice"}
    every = bills.docs(j)
    known = {d["sha256"]: d for d in every if d["status"] != "duplicate"}
    for d in every:
        if d["id"] <= mark or _utc(d["ts"]) >= BEFORE:
            continue
        if d["sha256"] not in have and (d["status"] == "not_a_bill" or d["id"] in no_cost
                                        or (d["status"] == "need_vendor" and d["doc_type"] == "invoice")):
            _add(j, ts=d["ts"], sha256=d["sha256"], name="", storage_key=d["storage_key"], content_type=d["content_type"],
                 source=d["source"], sender=d["sender"], from_addr=d["from_addr"], message=bills._with_subject(j, d),
                 doc_id=d["id"], inbox_ids=[], status=FOUND)
            have[d["sha256"]] = {}
            n += 1
        j.db.put(K_DOCS, str(d["id"]))
    mark = int(j.db.get(K_MAIL) or 0)
    for e in reversed(inbox.rows(j)):
        if e["id"] <= mark or _utc(e["ts"]) >= BEFORE:
            continue
        for f in e["files"] or []:
            name, ctype = f.get("name") or "file", (f.get("ctype") or "").lower()
            other = bool(OTHER_FILES.search(name))
            if not f.get("key") or not (other or ctype.startswith("image/") or ctype == "application/pdf"
                                        or re.search(r"\.(pdf|jpe?g|png|heic|webp)$", name, re.I)):
                continue
            if not other and (f.get("size") or 0) < SMALL and not (ctype == "application/pdf" or name.lower().endswith(".pdf")):
                continue
            try:
                blob = j.photo_store.get(f["key"])
                if not other:
                    blob, ctype = imagefix.fix(blob, "application/pdf" if name.lower().endswith(".pdf") else ctype, name)
            except Exception as err:  # noqa: BLE001  one file that's gone mustn't stop the rest
                j.db.log("old_file_missing", email_id=e["id"], name=name[:200], error=repr(err)[:200])
                continue
            sha = hashlib.sha256(blob).hexdigest()
            if sha in have:
                r = next(iter(rows(j, old_files.c.sha256 == sha)), None)
                if r is not None and e["id"] not in (r["inbox_ids"] or []):
                    _set(j, r["id"], inbox_ids=[*(r["inbox_ids"] or []), e["id"]], name=r["name"] or name[:300])
                continue
            d = known.get(sha)  # already on Invoices or on its car: nothing to read again
            _add(j, ts=e["ts"], sha256=sha, name=name[:300], storage_key=d["storage_key"] if d else f["key"],
                 content_type=d["content_type"] if d else ctype,
                 source="email", sender=e["sender"] or e["from_name"] or e["from_addr"], from_addr=(e["from_addr"] or "")[:200],
                 message=f"{e['subject'] or ''}\n{e['body'] or ''}"[:4000], doc_id=d["id"] if d else None, inbox_ids=[e["id"]],
                 status=DUP if d else PERSON if other else FOUND, doc_type=d["doc_type"] if d else None,
                 what=f"Jimmy already has it: paper #{d['id']} on Office > Invoices." if d else
                 "A spreadsheet, Word file or attached email. Jimmy doesn't go back over these." if other else None)
            have[sha] = {}
            n += 1
        j.db.put(K_MAIL, str(e["id"]))
    if n:
        j.db.log("old_files_found", count=n)
    return n


# ---- 2. reading them, and saying what he would do ---------------------------------------------------------
def _person(snap: "Snapshot", r: dict) -> "Person | None":
    p = snap.person(r["sender"] or "")
    return p if p is not None and p.kind in ("team", "vendor") else None


def read_some(j: "Jimmy", most: int) -> int:
    """Read the next files. Changes nothing but this list."""
    from . import bills, inboxcost, ocr
    snap = j.k.snapshot()
    todo: list[dict] = []
    for r in rows(j, old_files.c.status == FOUND):
        d = bills.doc(j, r["doc_id"]) if r["doc_id"] else None
        if d is not None and d["status"] in ("filed", "review"):  # read before: only its cost is missing
            _judge_and_set(j, snap, r)
        elif d is not None and d["status"] not in ("not_a_bill", "need_vendor"):
            _set(j, r["id"], status=DUP, what=f"It was sorted since: paper #{d['id']} on Office > Invoices.")
        elif _person(snap, r) is None:
            _set(j, r["id"], status=PERSON, what="It came from someone who isn't on our lists, so Jimmy didn't read it.")
        else:
            todo.append(r)
    todo = todo[:max(0, most)]

    def one(r: dict) -> Any:
        try:
            blob, ctype = blob_of(j, r)
            return ocr.check(j, j.brain.read_bill(blob, ctype, r["message"] or ""), blob, ctype, r["message"] or "")
        except Exception as e:  # noqa: BLE001
            return e
    with ThreadPoolExecutor(2) as pool:
        for r, rd in zip(todo, pool.map(one, todo)):
            tries = (r["tries"] or 0) + 1
            if isinstance(rd, Exception):
                j.db.log("old_file_read_failed", old_file=r["id"], error=repr(rd)[:300])
                _set(j, r["id"], tries=tries, **({"status": PERSON, "read_ts": j.now(), "what": "Jimmy couldn't read it."}
                                                 if tries >= TRIES else {}))
                continue
            check = {"check": True} if rd.doc_type == "check" else {}
            if check and inboxcost.plain(rd):  # a check we wrote for work on a car is a bill that's paid
                inboxcost.as_invoice(rd)
            _set(j, r["id"], tries=tries, read_ts=j.now(), reading={**bills.reading_of(rd), **check}, doc_type=rd.doc_type)
            _judge_and_set(j, snap, get(j, r["id"]))
    return len(todo)


def _judge_and_set(j: "Jimmy", snap: "Snapshot", r: dict) -> None:
    try:
        status, what = judge(j, snap, r)
    except Exception as e:  # noqa: BLE001
        j.db.log("old_file_judge_failed", old_file=r["id"], error=repr(e)[:300])
        status, what = PERSON, "Jimmy wasn't sure what to do with it."
    if status == PERSON and _suggest(j, snap, r):
        what += " The cost is filled in on its Inbox card, ready to check."
    _set(j, r["id"], status=status, what=what)


def _suggest(j: "Jimmy", snap: "Snapshot", r: dict) -> bool:
    """A check or paid receipt that needs a person: the cost, filled in on its open Inbox card (inboxcost.py)."""
    from . import inbox, inboxcost
    from .brain import bill_from_dict
    rd = bill_from_dict(dict(r["reading"] or {}))
    if rd.doc_type not in ("invoice", "check") or r["doc_id"] and not (r["reading"] or {}).get("check") or _dated(j, rd.doc_date, r["ts"]):
        return False
    done = False
    for eid in r["inbox_ids"] or []:
        e = inbox.get(j, eid)
        if e is not None and e["status"] == inbox.JOINED and e["chain"]:
            e = inbox.get(j, e["chain"])
        if e is None or e["status"] != inbox.NEW or e["done_acts"]:
            continue
        cars = [c for c in (snap.car(i) for i in e["car_ids"] or []) if c is not None]
        a = inboxcost.offer(j, snap, rd, r["name"] or "", cars)
        had = (e["reading"] or {}).get("suggestions") or []
        new = inboxcost.with_offer(had, a)
        if a is not None:
            done = True
        if new is not had:
            inbox._upd(j, e["id"], reading={**(e["reading"] or {}), "suggestions": new})
    return done


def judge(j: "Jimmy", snap: "Snapshot", r: dict) -> tuple[str, str]:
    """(status, in words). Only looks: nothing is written."""
    from . import agreement, bills, carmoney, carreports, costs, papers
    from .brain import bill_from_dict
    d = bills.doc(j, r["doc_id"]) if r["doc_id"] else None
    if d is not None and d["status"] in ("filed", "review"):
        return _cost_only(j, snap, d)
    if d is not None and d["status"] not in ("not_a_bill", "need_vendor"):
        return DUP, f"It was sorted since: paper #{d['id']} on Office > Invoices."
    p = _person(snap, r)
    if p is None:
        return PERSON, "It came from someone who isn't on our lists."
    if any(r["sha256"][:24] in (x["receipt_key"] or "") for x in costs.lines(j, live=True)):  # added from the Inbox or by hand
        return DUP, "That picture is already on a cost."
    rd = bill_from_dict(dict(r["reading"] or {}))
    kind = rd.doc_type
    if kind == "invoice":
        plan, status, why = _bill(j, snap, r, rd, p)
        if plan is None:
            return status, why
        return READY, "Add " + ", ".join(f"${ln.amount:,.2f} to {c.stock or c.label} ({k})" for c, _, ln, k in plan["lines"]) \
            + f", {plan['vendor']}, dated {fmt_date(rd.doc_date)}, {'already paid' if plan['paid'] else 'not paid'}."
    if kind == "estimate":
        return PERSON, "An estimate. Old ones don't go for approval by themselves."
    if kind == "statement":
        return PERSON, "A vendor's statement. Statements never become costs."
    if kind == "payment":
        return PERSON, "A payment paper. Jimmy doesn't put old payments on a sale: the daily Manheim and NextGear files may already have it."
    if kind == "check":
        return PERSON, "A check, but who it's to, how much or what it was for isn't clear."
    if kind == "arbitration":
        return PERSON, "An arbitration paper."
    if kind == "insurance":
        v = p if p.kind == "vendor" else bills.find_vendor(snap, rd.vendor) if rd.vendor else None
        until = agreement.parse_expiry(rd.expires)
        if v is None or v.kind != "vendor" or not until or rd.confidence == "low":
            return PERSON, "An insurance certificate, but the vendor or the date isn't clear."
        if until < j.today().isoformat():
            return PERSON, f"{v.name}'s insurance certificate, but it has expired."
        if any((c.get("expires") or "") >= until for c in agreement.cois(j.db, v.name)):
            return DUP, f"{v.name} already has a certificate on file that's as new."
        return READY, f"Save {v.name}'s insurance certificate (good until {until})."
    if kind not in papers.FOR_A_CAR:
        return NOTHING, {"vehicle_photo": "A photo of a car.", "logo": "A logo."}.get(kind, "Nothing on it to add to a car.")
    label = papers.FOR_A_CAR[kind]
    if p.kind != "team" or rd.confidence == "low":
        return PERSON, f"A {label}, but it's hard to read." if p.kind == "team" else f"A {label} from a vendor."
    if kind == "purchase" and rd.glenside_is != "buyer":
        return PERSON, "A purchase or sale paper where Glenside isn't plainly the buyer."
    if kind in ("condition_report", "carfax") and r["content_type"] != "application/pdf":
        return PERSON, f"A picture of a {label}: Jimmy needs the PDF."
    cars, why = papers.cars_for(snap, rd, r["message"] or "")
    if not cars:
        return PERSON, f"A {label}, but no car: {why or 'no stock number on it or in the message'}."
    if kind in ("condition_report", "carfax"):
        rk = carreports.CR if kind == "condition_report" else carreports.CARFAX
        if any(carreports.has(c, rk) or carreports.rows(j, carreports.car_reports.c.car_id == c.id, carreports.car_reports.c.kind == rk,
                                                        carreports.car_reports.c.status == carreports.READ) for c, _ in cars):
            return DUP, f"{cars[0][0].stock} already has a {label}."
        if any(carreports.find_car(carreports._active(snap), c.vin) is None for c, _ in cars):
            return PERSON, f"A {label} for {cars[0][0].stock}, which isn't in stock."
    elif any(x["status"] == "active" for c, _ in cars for x in carmoney.docs(j, c.id, "title" if kind == "title" else "buyers_order")):
        return DUP, f"{cars[0][0].stock} already has a {label}."
    return READY, f"Put the {label} on {', '.join(c.stock or c.label for c, _ in cars)}."


def _dated(j: "Jimmy", when: date | None, got: Any) -> str:
    """Why this paper's date keeps it off the costs, or ""."""
    from . import costs
    first = costs.start(j)
    if local(j.cfg, _utc(got)).date() < first or (when is not None and when < first):
        return f"It's from before {fmt_date(first)}, when costs were still kept in Kintone, so it may already be counted there."
    if when is None:
        return "There's no date on it, so it may already be counted in Kintone."
    if when > local(j.cfg, _utc(got)).date() + timedelta(days=1):
        return "Its date is after the day it was sent, so Jimmy may have read it wrong."
    return ""


def _same_amount(j: "Jimmy", car: "Car", amount: float) -> bool:
    from . import costs
    return any(abs((x["amount"] or 0) - amount) < 0.005 for x in costs.lines(j, car.id, live=True))


def _cost_only(j: "Jimmy", snap: "Snapshot", d: dict) -> tuple[str, str]:
    """An invoice already filed to its car, from before receipts became costs."""
    from . import bills, costs
    ls = [ln for ln, x, _ in costs.forwarded(j, snap) if x["id"] == d["id"]]
    if not ls:
        return DUP, f"Its cost was added since: paper #{d['id']} on Office > Invoices."
    try:
        when = date.fromisoformat(d["doc_date"] or "")
    except ValueError:
        when = None
    why = _dated(j, when, d["ts"])
    if why:
        return PERSON, why
    if bills.paid_state(d) == "unclear":
        return PERSON, "Jimmy can't tell if it's paid. It's waiting for billing on Office > Invoices."
    if d["status"] == "review" or any(ln["status"] != "filed" for ln in bills.lines(j, doc_id=d["id"])):
        return PERSON, f"Part of it still needs a car: paper #{d['id']} on Office > Invoices."
    ready = []
    for ln in ls:
        car, kind = snap.car(ln["car_id"]), costs.kind_for(snap, ln, d)
        if not d["vendor"] or not ln["amount"] or not kind or abs(ln["amount"]) > 25000:
            return PERSON, "The vendor, the amount or the type of cost isn't clear."
        if _same_amount(j, car, ln["amount"]):
            return DUP, f"{car.stock} already has a ${ln['amount']:,.2f} cost."
        ready.append(f"${ln['amount']:,.2f} to {car.stock} ({kind})")
    return READY, f"Add {', '.join(ready)}, {d['vendor']}, dated {fmt_date(when)}. It's already filed to the car, but it has no cost."


def _bill(j: "Jimmy", snap: "Snapshot", r: dict, rd: Any, p: "Person") -> tuple[dict | None, str, str]:
    """(the plan, "", ""), or (None, status, why)."""
    from . import bills, costs, stores
    from .brain import BillLine
    from .models import BILL_RECEIVED

    def no(why: str, status: str = PERSON) -> tuple[None, str, str]:
        return None, status, why
    msg = r["message"] or ""
    vname = p.name if p.kind == "vendor" else stores.named(rd.vendor) or bills.vendor_shown(snap, rd, msg)
    if not vname:
        return no("An invoice, but the vendor isn't clear" + (f" (the paper says {rd.vendor})." if rd.vendor else "."))
    if rd.confidence == "low" or rd.doubt or (rd.total is None and not any(ln.amount for ln in rd.lines)):
        return no(f"An invoice from {vname}, but the amount isn't clear.")
    why = _dated(j, rd.doc_date, r["ts"])
    if why:
        return no(f"An invoice from {vname}. {why}")
    on_list = bills.find_vendor(snap, vname)
    vname = on_list.name if on_list else stores.named(vname) or vname
    vk = bills.vendor_key(vname)
    said = bills.said_cars(snap, msg)
    if stores.named(vname) or not rd.lines or len(said) == 1:
        stores.tidy(rd)
    rd.vendor = vname
    as_doc = {"doc_type": "invoice", "vendor": vname, "reading": bills.reading_of(rd)}
    paid = bills.paid_state(as_doc)
    if paid == "unclear":
        return no(f"An invoice from {vname}, but Jimmy can't tell if it's paid.")
    twin = bills._paper_duplicate(j, rd, vk, skip=r["doc_id"] or 0)
    if twin is not None:
        return no(f"The same invoice is already on Office > Invoices: paper #{twin['id']}.", DUP)
    hint = bills.said_car(snap, rd, msg)
    if hint is not None and not rd.lines:
        rd.lines = [BillLine(amount=rd.total, description="read from the total")]
    if not rd.lines:
        return no(f"An invoice from {vname}, but no car on it or in the message.")
    if rd.total is not None and abs(sum(ln.amount or 0 for ln in rd.lines) - rd.total) > 0.5:
        return no(f"An invoice from {vname}, but its lines don't add up to its total.")
    out = []
    for ln in rd.lines:
        car, how, _ = bills.match_line(snap, ln)
        if hint is not None and len(rd.lines) == 1:
            if car is not None and car.id != hint.id:
                return no(f"The message says {hint.label}, but the paper says {car.label}.")
            car, how = hint, "the stock number typed in the message"
        elif car is not None and ln.confidence == "low":
            return no(f"An invoice from {vname}. It's hard to read, but it may be {car.label}.")
        if car is None:
            return no(f"An invoice from {vname}: {how}.")
        if not ln.amount or abs(ln.amount) > 25000 or ln.amount < 0:
            return no(f"An invoice from {vname}, but the amount for {car.label} needs a look.")
        if bills._line_twin(j, car.id, vk, ln.amount, r["doc_id"] or 0, "invoice") or _same_amount(j, car, ln.amount):
            return no(f"{car.stock} already has a ${ln.amount:,.2f} cost or bill.", DUP)
        steps = [s for s in car.steps if s.vendor and bills.vendor_key(s.vendor) == vk]
        s = sorted(steps, key=lambda s: (s.bill_status == BILL_RECEIVED, -(s.order or 0)))[0] if steps else None
        if s is not None and s.bill_status == BILL_RECEIVED:
            return no(f"{car.stock}'s {s.type} step already has {vname}'s bill, so this may be the same one.")
        kind = costs.kind_for(snap, {"step_id": s.id if s else None, "vendor_key": vk}, as_doc)
        if not kind:
            return no(f"${ln.amount:,.2f} from {vname} for {car.stock}, but Jimmy can't tell what type of cost it is.")
        if any(c.id == car.id for c, *_ in out):
            return no(f"An invoice from {vname} with {car.stock} on it twice.")
        out.append((car, how, ln, kind))
    return {"vendor": vname, "vk": vk, "lines": out, "paid": paid == "paid", "rd": rd}, "", ""


# ---- 3. applying the ones an owner ticked ----------------------------------------------------------------------
def apply(j: "Jimmy", ids: list[int], by: str) -> dict[str, int]:
    """Each one is checked again first: a car, a cost or a copy may have come in since."""
    got = {APPLIED: 0, DUP: 0, PERSON: 0}
    for rid in ids:
        with j.db.engine.begin() as c:  # claimed, so a second press can't add it twice
            if c.execute(update(old_files).where(old_files.c.id == rid, old_files.c.status == READY)
                         .values(status=BUSY)).rowcount != 1:
                continue
        r = get(j, rid)
        try:
            snap = j.k.snapshot()
            status, what = judge(j, snap, r)
            if status == READY:
                status, what = _do(j, snap, r, by)
        except Exception as e:  # noqa: BLE001
            j.db.log("old_file_failed", old_file=rid, error=repr(e)[:400])
            status, what = PERSON, "Something went wrong while adding it. Check the car before adding it by hand."
        _set(j, rid, status=status, what=what, done_ts=j.now(), done_by=by)
        got[status] = got.get(status, 0) + 1
        j.db.log("old_file_applied" if status == APPLIED else "old_file_not_applied", person=by, actor=by, old_file=rid,
                 doc_id=get(j, rid)["doc_id"], paper=r["doc_type"], result=what[:300])
        if status == APPLIED:
            from . import inbox
            for eid in r["inbox_ids"] or []:
                if inbox.get(j, eid) is not None:
                    inbox._say(j, eid, "Jimmy", f"Read {r['name'] or 'the file'} on this email. {what}")
    return got


def _do(j: "Jimmy", snap: "Snapshot", r: dict, by: str) -> tuple[str, str]:
    from . import bills, costs, papers
    from .brain import bill_from_dict
    d = bills.doc(j, r["doc_id"]) if r["doc_id"] else None
    if d is not None and d["status"] == "filed":
        _hold(j, d)
        said = costs.from_doc(j, snap, d["id"], by)
        return (APPLIED, said) if said.startswith("Added") else (PERSON, said or "Jimmy couldn't add its cost.")
    p, rd = _person(snap, r), bill_from_dict(dict(r["reading"] or {}))
    bill = rd.doc_type == "invoice"
    plan = _bill(j, snap, r, rd, p)[0] if bill else None
    vals = dict(doc_type="invoice" if bill else "other", doc_number=rd.doc_number, doc_date=rd.doc_date.isoformat() if rd.doc_date else None,
                total=rd.total if rd.total is not None else round(sum(ln.amount or 0 for ln in rd.lines), 2) or None,
                reading={**(r["reading"] or {}), "old_file": True})
    if d is None:
        blob, ctype = blob_of(j, r)
        key = bills.store_key(r["sha256"], ctype, j.now())
        j.photo_store.put(key, blob, ctype)
        did = bills._ins(j, bills.bill_docs, ts=r["ts"], source=r["source"], sender=p.name, sender_kind=p.kind, from_addr=r["from_addr"],
                         message=(r["message"] or "")[:2000], sha256=r["sha256"], storage_key=key, content_type=ctype,
                         size=len(blob), status="not_a_bill", **vals)
        _set(j, r["id"], doc_id=did, storage_key=key, content_type=ctype)
    else:
        did = d["id"]
        bills._upd(j, bills.bill_docs, did, **vals)
    if not bill:
        done, said = papers.apply(j, snap, p, did, r["name"] or "")
        return (APPLIED, said) if done else (PERSON, said or "Jimmy couldn't put it on the car.")
    bills._upd(j, bills.bill_docs, did, vendor=plan["vendor"], vendor_key=plan["vk"], status="filed", assigned_to=None,
               note="An older file, read again")
    for n, (car, how, ln, _) in enumerate(plan["lines"], 1):
        lid = bills._ins(j, bills.bill_lines, doc_id=did, n=n, year=ln.year, make=ln.make, model=ln.model, written_id=ln.car_id,
                         amount=ln.amount, description=ln.description, corrected=int(ln.corrected), confidence="high",
                         vendor_key=plan["vk"], doc_type="invoice", car_id=car.id, status="filed", how=how)
        bills._attach(j, snap, lid, car, p, by)
        bills._upd(j, bills.bill_lines, lid, flag_seen_by=by)  # an old bill makes no new to-do card
    said = costs.from_doc(j, snap, did, by)
    return (APPLIED, said) if said.startswith("Added") else (PERSON, f"Filed to the car, but no cost was added. {said}".strip())


def _hold(j: "Jimmy", d: dict) -> None:
    """An old unpaid bill waits for a person before Bill.com, unless it already went."""
    from . import bills
    bills._upd(j, bills.bill_docs, d["id"], reading={**(d["reading"] or {}), "old_file": True})


# ---- running it ----------------------------------------------------------------------------------------------
def _claim(j: "Jimmy") -> bool:
    if busy(j):
        return False
    j.db.put(K_LOCK, j.now().isoformat())
    return True


def busy(j: "Jimmy") -> bool:
    at = j.db.get(K_LOCK)
    return bool(at) and j.now() - _utc(datetime.fromisoformat(at)) < timedelta(minutes=LOCK_MIN)


def hourly(j: "Jimmy", most: int = PER_RUN, limit: int = LIMIT) -> str:
    if not _claim(j):
        return "old files: already working"
    try:
        for r in rows(j, old_files.c.status == BUSY):  # Jimmy was restarted in the middle of it
            _set(j, r["id"], status=PERSON, what="Jimmy was interrupted while adding this one. Check the car first.")
        try:  # first: people are looking at these, and trouble with an old file mustn't keep them waiting
            cards = read_cards(j, min(most, PER_RUN))
        except Exception as e:  # noqa: BLE001
            cards = 0
            j.db.log("inbox_reread_stopped", error=repr(e)[:300])
        found = find(j, j.k.snapshot())
        used = len(rows(j, old_files.c.read_ts.is_not(None)))
        n = read_some(j, min(most, limit - used))
    finally:
        j.db.put(K_LOCK, "")
    return f"old files found={found} read={n} cards={cards}"


def read_cards(j: "Jimmy", most: int) -> int:
    """The cards still open in the Inbox, read again once with the pictures (Marc, Dec 31: "Is it possible that the fix
    looks at the old items in the inbox"). They get new suggestions for a person to tick; nothing is added by itself, as
    some were already entered by hand. Not emails from before costs moved to Jimmy, or cards someone worked on."""
    from . import costs, inbox
    did = json.loads(j.db.get(K_CARDS) or "{}")
    first, n = costs.start(j), 0
    for r in inbox.rows(j, status=inbox.NEW):  # newest first
        k = str(r["id"])
        if n >= most:
            break
        if did.get(k, 0) >= CARD_TRIES or (r["reading"] or {}).get("reread") or _utc(r["ts"]) >= CARDS_BEFORE \
                or local(j.cfg, _utc(r["ts"])).date() < first or not inbox._papers(r) or not inbox.untouched(j, r):
            continue
        n += 1
        did[k] = did.get(k, 0) + 1
        j.db.put(K_CARDS, json.dumps(did))
        try:
            inbox.reread(j, j.k.snapshot(), r["id"])
        except Exception as e:  # noqa: BLE001  the next card still gets its turn
            inbox.reread_failed(j, r["id"], repr(e))
            j.db.log("inbox_reread_failed", email_id=r["id"], error=repr(e)[:300])
    if n:
        j.db.log("inbox_cards_reread", count=n)
    return n


def _behind(j: "Jimmy", work: Any) -> bool:
    """In the background, so the page answers right away."""
    if not _claim(j):
        return False

    def run() -> None:
        try:
            work()
        except Exception as e:  # noqa: BLE001
            j.db.log("old_files_failed", error=repr(e)[:400])
        finally:
            j.db.put(K_LOCK, "")
    threading.Thread(target=run, daemon=True).start()
    return True


def counts(j: "Jimmy") -> dict[str, int]:
    from sqlalchemy import func
    with j.db.engine.connect() as c:
        return {s: n for s, n in c.execute(select(old_files.c.status, func.count()).group_by(old_files.c.status))}


# ---- the page --------------------------------------------------------------------------------------------------
PATH = "/dashboard/emails/oldfiles"
GROUPS = ((READY, "Ready to add", "Untick any you don't want. Nothing is added until you press the button."),
          (PERSON, "Left for a person", "Nothing was changed. Each one is still where it was."),
          (APPLIED, "Added", ""), (DUP, "Already in Jimmy", "Skipped, so nothing counts twice."),
          (NOTHING, "Nothing to add", "Photos of cars, logos and letters."))


def card(j: "Jimmy") -> str:
    n = counts(j)
    if not n:
        return ""
    return (f"<div class=card><b>Old files</b><p class=muted style='margin:8px 0'>{_line(n)}</p>"
            f"<a class=btn href='{PATH}'>See the old files</a></div>")


def _line(n: dict[str, int]) -> str:
    left = n.get(FOUND, 0)
    return (f"{sum(n.values())} found: {n.get(READY, 0) + n.get(BUSY, 0)} ready to add, {n.get(APPLIED, 0)} added, {n.get(DUP, 0)} already in Jimmy, "
            f"{n.get(PERSON, 0)} left for a person, {n.get(NOTHING, 0)} with nothing to add"
            + (f", {left} not read yet." if left else "."))


def body(j: "Jimmy", msg: str = "") -> str:
    n = counts(j)
    b = f"<div class=card><b>{escape(msg)}</b></div>" if msg else ""
    b += ("<div class=card><p style='margin-top:0'>Files people texted or emailed before Dec 30, when Jimmy learned to read "
          f"every kind of file.</p><p><b>{_line(n)}</b></p><p class=muted>Old files never text anyone, move a car or go to "
          "Bill.com by themselves. A cost is only ready when the paper is dated on or after the day costs moved to Jimmy and "
          "that amount isn't on the car yet.</p>")
    if busy(j):
        b += "<p><b>Jimmy is working on these now. Reload in a few minutes.</b></p>"
    elif n.get(FOUND):
        b += (f"<form method=post action='{PATH}'><input type=hidden name=action value=read><button>Read the ones left now</button></form>")
    b += "</div>"
    every: dict[str, list[dict]] = {}
    for r in rows(j):
        every.setdefault(READY if r["status"] == BUSY else r["status"], []).append(r)
    for status, title, sub in GROUPS:
        rs = every.get(status) or []
        if not rs:
            continue
        inner = "".join(_item(j, r) for r in rs)
        if status == READY:
            inner = (f"<form method=post action='{PATH}'><input type=hidden name=action value=apply>{inner}"
                     "<button style='margin-top:10px'>Add the ticked ones</button></form>")
        b += (f"<div class=card><details{' open' if status in (READY, PERSON) else ''}><summary style='cursor:pointer'><b>{title} "
              f"({len(rs)})</b></summary>" + (f"<p class=muted style='margin:8px 0'>{sub}</p>" if sub else "") + inner + "</details></div>")
    return b


def _item(j: "Jimmy", r: dict) -> str:
    tick = f"<input type=checkbox name=id value={r['id']} checked> " if r["status"] == READY else ""
    links = [f"<a href='{PATH}/{r['id']}/file' target=_blank>Open the file</a>"]
    links += [f"<a href='/dashboard/emails#e{e}'>Inbox email</a>" for e in (r["inbox_ids"] or [])[:1]]
    links += [f"<a href='/dashboard/bills/{r['doc_id']}'>Paper #{r['doc_id']}</a>"] if r["doc_id"] else []
    how = "Text" if r["source"] == "sms" else "Email" if r["source"] == "email" else "Upload"
    return (f"<div style='border-top:1px solid #e3e6ea;padding:8px 0'><label>{tick}{escape(r['what'] or '')}</label>"
            f"<div class=muted style='font-size:13px'>{how} from {escape(r['sender'] or '?')}, {fmt_time(j.cfg, _utc(r['ts']))}"
            + (f", {escape(r['name'])}" if r["name"] else "") + f" · {' · '.join(links)}</div></div>")


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt, page

    @app.get(PATH, response_class=HTMLResponse)
    def of_get(req: Request, msg: str = "") -> str:
        _, u = need(req, owner=True)
        return adapt(j, page("Old files", "Glenside Auto Sales · <a href='/dashboard/emails' style='color:inherit'>back to the Inbox</a>",
                             body(j, msg)), u, "/emails")

    @app.post(PATH)
    async def of_post(req: Request) -> Any:
        _, u = need(req, owner=True)
        form = await req.form()
        action = str(form.get("action", ""))
        ids = [int(str(x)) for x in form.getlist("id") if str(x).isdigit()]
        edited(u, "oldfiles", {"action": action, "files": str(len(ids))}, req)
        if action == "apply" and not ids:
            return go(PATH, "Tick at least one file first.")
        work = (lambda: apply(j, ids, u.name)) if action == "apply" else (lambda: read_some(j, LIMIT))
        if not _behind(j, work):
            return go(PATH, "Jimmy is still working on these. Reload in a few minutes.")
        return go(PATH, f"Adding {len(ids)} file{'s' if len(ids) != 1 else ''} now. Reload in a minute to see how each one went."
                  if action == "apply" else "Reading them now. Reload in a few minutes.")

    @app.get(PATH + "/{rid}/file")
    def of_file(req: Request, rid: int) -> Any:
        need(req, owner=True)
        r = get(j, rid)
        if r is None:
            raise HTTPException(404)
        blob, ctype = blob_of(j, r)
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", r["name"] or "file")
        kind = "inline" if ctype.startswith("image/") or ctype == "application/pdf" else "attachment"
        return Response(blob, media_type=ctype or "application/octet-stream", headers={"Content-Disposition": f"{kind}; filename=\"{safe}\""})
