"""Emails Jimmy files with no person (Marc, Dec 25: "attached are payments receipts that are going to come in daily from
nextgear and arbitration adjustments. emails are now forwarded automatically. please process without a human", then "same with these
titles ones", "daily manheim payment receipts that need to get matched" and "I would copy the email file to the car for reference").

Four emails, each the same fixed form every time, so Jimmy reads them directly (no Claude):

* payment: NextGear's "ACH Payment Confirmation", money WE paid NextGear. A receipt number, a date, and a line per car (VIN, stock,
  amount). Each line goes on its car (table ng_payments): the Purchase and floor plan card, and Office > Auction &
  NextGear. A car on the Pay off NextGear list whose payments since the last NextGear report cover its principal moves to
  "Paid, waiting to drop off NextGear", so nobody pays it twice. The principal itself is never worked out from a receipt
  (the amount includes interest and fees): the next NextGear report has it.
* refloor: NextGear's "Manheim Arbitration Adjustment". A car we sold was arbitrated, the money that paid it off went back to
  Manheim, and NextGear is putting the car back on our floor plan. The open Sales ARB claim becomes Buyer withdrew (car back), or a
  new claim is made; and the car goes on "Arbitrated, going back on NextGear" (table ng_refloors) with the date any balance is
  due, until a NextGear report shows it floored again.
* title: NextGear's "Non-Negotiable Title Alert ... Returned to Client for Correction". The filing is automatic; fixing the title
  isn't. Title Status becomes PROBLEM on Titles with a dated note, and the car goes on one card on the Titles person's list
  (table ng_titles) with the day NextGear takes the full payoff, until someone changes the Title Status.
* activity: Manheim's "Your Daily Manheim Payment Activity": mhmail.py.

Manheim's nightly email that only links to a report file is mhlink.py.

A copy of the email is on each car it's about ("NextGear and Manheim emails" on the car page, table auto_email_cars): as it
looked when it came in, else its text. Payment emails: Owners and Billing only. Notices and title alerts: also the Titles, Sale ARB
and Inbox roles and managers.

No person checks these off (that rule, Dec 21, still holds for the auction's own arbitration emails, arbmail.py). A person sees one only
when something doesn't add up, and the email says why: it isn't for our dealer number, the lines don't add up, a receipt Jimmy
already has comes again with other amounts, there's no due date, Sales ARB already says the sale stands, or the
car isn't on Titles.

The same receipt or notice twice counts once. Works in read-only mode; texts nobody and writes nothing to Kintone. Emails that were
in the Inbox before this was built, or are brought in from an old mailbox, are picked up by the hourly run (catch_up). The
history log never has the amounts.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, insert, select, update

from .db import _row, metadata
from .util import local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Person, Snapshot

BY = "Jimmy (NextGear email)"
WHY = "filed by Jimmy"  # inbox_emails.why of the ones Jimmy filed: listed on their own, Owners and Billing only
CAUGHT = "automail:caught"  # the last Inbox email id catch_up has looked at
FROM_RE = re.compile(r"@(?:[\w-]+\.)*(?:coxautoinc|nextgearcapital|manheim)\.com(?![\w-]|\.\w)", re.I)  # NextGear and Manheim (Cox Automotive)
NEED = "Needs a person: "  # + why, inbox_emails.why of the ones Jimmy couldn't do
TITLE_DAYS = 7  # NextGear takes the payoff on the 7th day after it sends a title back
TITLE_KEEP = 60
RECENT_DAYS = 60  # a Sales ARB claim this recent is the one the notice is about
KEEP_DAYS = 30  # payments and settled notices stay on the page this long

ng_payments = Table(
    "ng_payments",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),  # when the email came in
    Column("receipt", String(40), index=True),
    Column("paid_date", String(10), index=True),  # YYYY-MM-DD, "Date Initiated/Received"
    Column("paid_at", String(16)),  # YYYY-MM-DD HH:MM local, to compare with a NextGear report's Date Run
    Column("vin", String(32), index=True),
    Column("description", String(200)),  # year make model and stock, as NextGear wrote it
    Column("amount", Float),
    Column("email_id", Integer),
)

ng_refloors = Table(
    "ng_refloors",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("vin", String(32), index=True),
    Column("notice_date", String(10), index=True),
    Column("due_date", String(10)),  # any balance is an Account Level Charge by this day
    Column("claim_id", Integer),  # sale_arbitrations.id
    Column("email_id", Integer),
)

ng_titles = Table(
    "ng_titles",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("vin", String(32), index=True),
    Column("stock", String(64)),
    Column("reason", String(500)),
    Column("notice_date", String(10), index=True),
    Column("due_date", String(10)),  # NextGear takes the payoff or locks our line after this
    Column("email_id", Integer),
)

auto_email_cars = Table(
    "auto_email_cars",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("vin", String(32), index=True),
    Column("email_id", Integer, index=True),
    Column("kind", String(12)),  # payment / refloor / title / manheim
)

VIN = r"[A-HJ-NPR-Z0-9]{17}"
LINE_RE = re.compile(rf"(?<![A-Z0-9])({VIN})((?:(?!\$).){{0,200}}?)\$\s*([\d,]+\.\d\d)", re.S)
RECEIPT_RE = re.compile(r"Receipt\s+Number\s*:?\s*(\d{4,})", re.I)
PAID_RE = re.compile(r"Date\s+Initiated\s*/\s*Received\s*:?\s*([A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}/\d{1,2}/\d{4})", re.I)
SUBTOTAL_RE = re.compile(r"Subtotal\s*:?\s*\$\s*([\d,]+\.\d\d)", re.I)
DUE_RE = re.compile(r"no\s+later\s+than\s+(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})", re.I)
SENT_RE = re.compile(r"^\s*(?:date|sent)\s*:\s*(?:\w{3,9},\s*)?([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})", re.I | re.M)
DEALER_RE = re.compile(r"(?:Dealer\s+Number\s*:?\s*|Buyer\s+No\.?\s*:?\s*|\(#)(\d{4,})", re.I)


# ---- reading -----------------------------------------------------------------------------------------
def _clean(text: str) -> str:
    """Without what a mail program adds: quote marks, bold stars, odd spaces."""
    t = (text or "").replace("\xa0", " ").replace("\u200b", "").replace("*", "")
    return re.sub(r"^[ \t]*(?:>[ \t]*)+", "", t, flags=re.M)


def _day(s: str) -> str:
    s = re.sub(r"\s+", " ", (s or "").replace(",", " ").replace(".", " ")).strip()
    for fmt in ("%b %d %Y", "%B %d %Y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def _amt(s: str) -> float:
    return round(float(s.replace(",", "")), 2)


def kind_of(text: str) -> str:
    t = re.sub(r"\s+", " ", text)
    if re.search(r"payment has been initiated and/or received and applied to your NextGear", t, re.I):
        return "payment"
    if re.search(r"has been arbitrated at a Manheim", t, re.I) and re.search(r"NextGear Capital", t, re.I) \
            and re.search(r"refloor", t, re.I):
        return "refloor"
    if re.search(r"NextGear Capital is unable to ship the title", t, re.I) and re.search(r"title is being released to you", t, re.I):
        return "title"
    from . import mhmail
    if mhmail.is_activity(t):
        return "activity"
    return ""


def parse_payments(text: str) -> tuple[list[dict], str]:
    """([{receipt, paid_date, lines: [{vin, description, amount}]}], why not). A forwarded thread can hold several
    receipts. One line that can't be read means none are used."""
    starts = list(RECEIPT_RE.finditer(text))
    if not starts:
        return [], "no receipt number"
    out: list[dict] = []
    for i, m in enumerate(starts):
        block = text[m.end(): starts[i + 1].start() if i + 1 < len(starts) else len(text)]
        sub = SUBTOTAL_RE.search(block)
        when = PAID_RE.search(block)
        day = _day(when.group(1)) if when else ""
        if not sub or not day:
            return [], f"receipt {m.group(1)} has no {'subtotal' if day else 'date'} Jimmy could read"
        rows = block[: sub.start()]
        lines = [{"vin": x.group(1), "description": re.sub(r"\s+", " ", x.group(2)).strip()[:200], "amount": _amt(x.group(3))}
                 for x in LINE_RE.finditer(rows)]
        if not lines or len(lines) != rows.count("$") or any(x["description"].endswith(("-", "(")) for x in lines) \
                or len(lines) != len(re.findall(rf"(?<![A-Z0-9]){VIN}", rows)):
            return [], f"Jimmy couldn't read every car on receipt {m.group(1)}"
        if abs(sum(x["amount"] for x in lines) - _amt(sub.group(1))) > 0.005:
            return [], f"the cars on receipt {m.group(1)} don't add up to its subtotal"
        out.append({"receipt": m.group(1), "paid_date": day, "lines": lines})
    return out, ""


def parse_refloor(text: str) -> tuple[dict, str]:
    """({vins, due_date}, why not)."""
    m = re.search(r"line of credit,?\s+VINs?\s+(.*?)\(the", text, re.I | re.S)
    vins = list(dict.fromkeys(re.findall(rf"\b{VIN}\b", m.group(1)))) if m else []
    if not vins:
        return {}, "no VIN Jimmy could read"
    due = DUE_RE.search(text)
    day = _day(due.group(1)) if due else ""
    if not day:
        return {}, "no due date Jimmy could read"
    return {"vins": vins, "due_date": day}, ""


def parse_title(text: str) -> tuple[dict, str]:
    """({vin, stock, reason}, why not)."""
    vins = set(re.findall(rf"VIN\s*:?\s*({VIN})\b", text))
    if len(vins) != 1:
        return {}, "no single VIN Jimmy could read"
    stock = re.search(r"Stock\s+No\.?\s*:\s*([A-Za-z0-9-]+)", text, re.I)
    why = re.search(r"title\s+reason\s*:\s*(.+?)(?=\n\s*\n|If\s+we\s+do\s+not\s+receive)", text, re.I | re.S)
    reason = re.sub(r"\s+", " ", why.group(1)).strip() if why else ""
    if not reason:
        return {}, "no reason Jimmy could read"
    return {"vin": vins.pop(), "stock": stock.group(1) if stock else "", "reason": reason[:500]}, ""


def ours(em: dict, p: "Person | None") -> bool:
    """From NextGear or Manheim, or a teammate's forward of one of their emails."""
    if FROM_RE.search((em.get("from_addr") or "").strip() + " "):
        return True
    return p is not None and p.kind == "team" and bool(FROM_RE.search(em.get("text") or ""))


def read(j: "Jimmy", em: dict, ts: datetime) -> dict | None:
    """What the email says: {"kind", "why", ...what that kind's parser found}; None = not one of the four.
    "why" set = a person has to look."""
    from . import mhmail
    from .inbox import html_to_text
    tries = [_clean(em.get("text") or "")]
    if em.get("html"):  # the text part can lose the table: the page itself is the second try (first for Manheim's links)
        page = _clean(html_to_text(mhmail.with_ids(em["html"])))
        tries = [page, *tries] if mhmail.is_activity(page) else [*tries, page]
    first: dict | None = None
    for t in tries:
        kind = kind_of(t)
        if not kind:
            continue
        d: dict[str, Any] = {"kind": kind, "why": ""}
        sent = SENT_RE.search(t)  # a forward carries the email's own date
        d["sent"] = (_day(sent.group(1)) if sent else "") or local(j.cfg, ts).date().isoformat()
        if kind == "activity":
            d["lines"], d["why"] = mhmail.parse(t, date.fromisoformat(d["sent"]), j.cfg.manheim_account)
        elif set(DEALER_RE.findall(t)) != {j.cfg.nextgear_dealer}:
            d["why"] = f"it isn't clearly for our dealer number {j.cfg.nextgear_dealer}"
        elif kind == "payment":
            d["receipts"], d["why"] = parse_payments(t)
        else:
            got, d["why"] = (parse_refloor if kind == "refloor" else parse_title)(t)
            d.update(got)
        if not d["why"]:
            return d
        first = first or d
    return first


# ---- payments -------------------------------------------------------------------------------------------
def payments(j: "Jimmy", vin: str = "", since: str = "") -> list[dict]:
    q = select(ng_payments).order_by(ng_payments.c.paid_date.desc(), ng_payments.c.id.desc())
    if vin:
        q = q.where(ng_payments.c.vin == vin)
    if since:
        q = q.where(ng_payments.c.paid_date >= since)
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(q)]


def _receipt(j: "Jimmy", receipt: str) -> list[tuple[str, float]]:
    with j.db.engine.begin() as c:
        return sorted((r.vin, r.amount) for r in c.execute(select(ng_payments.c.vin, ng_payments.c.amount)
                                                            .where(ng_payments.c.receipt == receipt)))


def differs(j: "Jimmy", receipts: list[dict]) -> str:
    """A receipt number Jimmy already has, now with other cars or amounts: a person looks, nothing is changed."""
    for r in receipts:
        have = _receipt(j, r["receipt"])
        if have and have != sorted((x["vin"], x["amount"]) for x in r["lines"]):
            return f"receipt {r['receipt']} is already in Jimmy with other amounts"
    return ""


def save_payments(j: "Jimmy", receipts: list[dict], eid: int | None, ts: datetime) -> tuple[int, int]:
    """(new receipts, receipts already in)."""
    new = same = 0
    for r in receipts:
        if _receipt(j, r["receipt"]):
            same += 1
            continue
        at = min(f"{local(j.cfg, ts):%Y-%m-%d %H:%M}", f"{r['paid_date']} 23:59")  # forwarded days later: the day it was paid
        with j.db.engine.begin() as c:
            for x in r["lines"]:
                c.execute(insert(ng_payments).values(ts=ts, receipt=r["receipt"], paid_date=r["paid_date"],
                                                     paid_at=max(at, r["paid_date"]), email_id=eid, **x))
        for x in r["lines"]:
            on_car(j, x["vin"], eid, "payment")
        j.db.log("ng_payment", person=BY, actor=BY, receipt=r["receipt"], paid_date=r["paid_date"], email_id=eid,
                 vins=[x["vin"] for x in r["lines"]])
        new += 1
    return new, same


def covered(pays: list[dict], unit: dict) -> bool:
    """The payments since this NextGear report add up to the car's principal on it."""
    return bool(unit.get("principal")) and sum(
        x["amount"] for x in pays if x["vin"] == unit["vin"] and x["paid_at"] > unit["report_run"]) >= unit["principal"] - 0.005


# ---- arbitrated and refloored ------------------------------------------------------------------------------
def refloors(j: "Jimmy") -> list[dict]:
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(select(ng_refloors).order_by(ng_refloors.c.due_date, ng_refloors.c.id))]


def _claim(j: "Jimmy", vin: str, on: date) -> dict | None:
    from . import salearb as S
    have = S.rows(j, vin)
    cur = next((r for r in reversed(have) if r["outcome"] == S.PENDING), None)
    if cur is not None:
        return cur

    def near(r: dict) -> bool:
        d = r["returned_on"] or r["arb_on"] or r["sale_on"]
        return bool(d) and abs((on - date.fromisoformat(d)).days) <= RECENT_DAYS
    return next((r for r in reversed(have) if near(r)), None)


def _stands(j: "Jimmy", vin: str, on: date) -> bool:
    """Sales ARB says this sale stands (denied, adjusted, dropped), or a person typed another outcome."""
    from . import salearb as S
    r = _claim(j, vin, on)
    if r is None or r["outcome"] == S.WITHDREW:
        return False
    return "outcome" in r["typed"] or r["outcome"] in (S.ADJUSTED, S.DENIED, S.DROPPED)


def save_refloor(j: "Jimmy", snap: "Snapshot", vin: str, due: str, on: date, eid: int | None, ts: datetime) -> str:
    """One car on the notice: Sales ARB and the going-back-on-NextGear list. Returns what was done, in words."""
    from . import arbmail, salearb as S, statements
    with j.db.engine.begin() as c:
        if c.execute(select(ng_refloors.c.id).where(ng_refloors.c.vin == vin, ng_refloors.c.due_date == due)).first():
            return ""
    car = statements.find_car(snap, vin)
    label = car.stock if car is not None and car.stock else f"VIN ending {vin[-6:]}"
    cur = _claim(j, vin, on)
    if cur is None:
        sale = next((s for s in statements.sales(j, vin=vin) if s["sale_date"] <= on.isoformat()), None)
        S.put(j, vin, {"outcome": S.WITHDREW, "returned_on": on.isoformat(), "arb_on": on.isoformat(),
                       "sale_where": "Manheim", "stock": car.stock if car else "",
                       "car_label": f"{car.year} {car.make} {car.model}".strip() if car else (sale or {}).get("ymm"),
                       **({k: sale[k] for k in ("sale_price", "buyer")} | {"sale_on": sale["sale_date"]} if sale else {})},
              "NextGear email", BY, car.id if car else "")
        cur = _claim(j, vin, on)
        did = f"{label}: new Sales ARB claim, buyer withdrew"
    elif cur["outcome"] == S.WITHDREW:
        did = f"{label}: already Buyer withdrew on Sales ARB"
    elif _stands(j, vin, on):
        did = f"{label}: Sales ARB says {cur['outcome']}, not changed"
    else:
        vals = {"outcome": S.WITHDREW}
        if not cur["returned_on"] and "returned_on" not in cur["typed"]:
            vals["returned_on"] = on.isoformat()
        with j.db.engine.begin() as c:
            c.execute(update(S.sale_arbs).where(S.sale_arbs.c.id == cur["id"]).values(updated=j.now(), updated_by=BY, **vals))
        j.db.log("sarb_updated", car_id=cur["car_id"] or None, person=BY, actor=BY, sale_arbitration=cur["id"],
                 changes=vals, email_id=eid)
        did = f"{label}: Sales ARB changed to Buyer withdrew"
    if cur is not None:
        S.add_note(j, cur["id"], BY, "NextGear says Manheim took the sale money back after the arbitration. NextGear is putting the "
                   f"car back on our floor plan; anything it doesn't cover is due by {statements._d(due)}."
                   + (f" [Inbox #{eid}]" if eid else ""))
        j.db.put(f"{arbmail.UNCHECKED}sale:{cur['id']}", "")  # NextGear confirms it: nobody has to check it off
    with j.db.engine.begin() as c:
        c.execute(insert(ng_refloors).values(ts=ts, vin=vin, notice_date=on.isoformat(), due_date=due,
                                             claim_id=cur["id"] if cur else None, email_id=eid))
    on_car(j, vin, eid, "refloor")
    j.db.log("ng_refloor", car_id=car.id if car else None, person=BY, actor=BY, vin=vin, due_date=due, email_id=eid)
    return did


# ---- titles sent back to be fixed ------------------------------------------------------------------------
def _title_row(j: "Jimmy", snap: "Snapshot", vin: str) -> dict | None:
    from . import titles
    return next((r for r in titles.rows(j, snap)[0] if r["vin"] == vin), None)


def save_title(j: "Jimmy", snap: "Snapshot", d: dict, eid: int | None, ts: datetime) -> str:
    from . import statements, titles
    on = date.fromisoformat(d["sent"])
    due = (on + timedelta(days=TITLE_DAYS)).isoformat()
    with j.db.engine.begin() as c:
        if c.execute(select(ng_titles.c.id).where(ng_titles.c.vin == d["vin"], ng_titles.c.notice_date == d["sent"])).first():
            return "Already recorded from an earlier copy of this alert."
    r = _title_row(j, snap, d["vin"])
    if r is None:  # check() sent it to a person; the car left Titles in between
        return "That car isn't on Titles any more. Nothing was changed."
    note = (f"{on.month}/{on.day} - NEXTGEAR SENT THE TITLE BACK TO US TO FIX: {d['reason']} "
            f"NextGear takes the full payoff if it isn't fixed by {statements._d(due)}. (Jimmy, from NextGear's email)")
    changed = {"title_status": "PROBLEM", **({"sent_ng": ""} if r["vals"]["sent_ng"] else {}),  # it's back with us
               "notes_diane": titles.norm_value("notes_diane", f"{r['vals']['notes_diane']}\n{note}")}
    for k, v in changed.items():
        titles._store(j, r, k, v, BY)
    titles._tell_deal_jacket(j, r, changed)
    with j.db.engine.begin() as c:
        c.execute(insert(ng_titles).values(ts=ts, vin=d["vin"], stock=(r["stock"] or d["stock"])[:64], reason=d["reason"],
                                           notice_date=d["sent"], due_date=due, email_id=eid))
    on_car(j, d["vin"], eid, "title")
    j.db.log("title_edit", car_id=r["car_id"] or None, person=BY, actor=BY, stock=r["stock"], vin=d["vin"],
             fields=sorted(changed), title_status="PROBLEM", email_id=eid)
    return (f"{r['stock'] or d['vin'][-6:]}: Title Status is PROBLEM. NextGear sent the title back: {d['reason']} "
            f"Fix it by {statements._d(due)}.")


def titles_to_fix(j: "Jimmy", trs: list[dict]) -> list[dict]:
    """Titles NextGear sent back that still say PROBLEM, the soonest deadline first. trs = titles.rows()."""
    keep = (j.today() - timedelta(days=TITLE_KEEP)).isoformat()
    now = {r["vin"]: r for r in trs}
    with j.db.engine.begin() as c:
        ns = [_row(r) for r in c.execute(select(ng_titles).where(ng_titles.c.notice_date >= keep).order_by(ng_titles.c.id))]
    newest = {n["vin"]: n for n in ns}
    return sorted((n for v, n in newest.items() if v in now and now[v]["vals"]["title_status"] == "PROBLEM"),
                  key=lambda n: n["due_date"])


# ---- an email comes in --------------------------------------------------------------------------------------
def check(j: "Jimmy", snap: "Snapshot", d: dict) -> str:
    """Why a person has to look, or ""."""
    if d["why"]:
        return d["why"]
    if d["kind"] == "payment":
        return differs(j, d["receipts"])
    if d["kind"] == "title":
        return "" if _title_row(j, snap, d["vin"]) else f"the car (stock {d['stock'] or '?'}, VIN {d['vin']}) isn't on Titles"
    if d["kind"] == "refloor":
        n = [v for v in d["vins"] if _stands(j, v, date.fromisoformat(d["sent"]))]
        return f"Sales ARB says the sale of VIN {', '.join(v[-6:] for v in n)} stands, but NextGear says it was undone" if n else ""
    return ""


def apply(j: "Jimmy", snap: "Snapshot", d: dict, eid: int | None, ts: datetime) -> str:
    from . import mhmail, statements
    if d["kind"] == "activity":
        return mhmail.apply(j, snap, d["lines"], eid, ts)
    if d["kind"] == "title":
        return save_title(j, snap, d, eid, ts)
    if d["kind"] == "payment":
        new, _same = save_payments(j, d["receipts"], eid, ts)
        if not new:
            return "Already recorded from an earlier copy of this receipt."
        bits = []
        for r in d["receipts"]:
            for x in r["lines"]:
                car = statements.find_car(snap, x["vin"])
                bits.append(f"{statements._m(x['amount'])} on {car.stock if car and car.stock else 'VIN ending ' + x['vin'][-6:]}")
        return f"Paid NextGear {statements._d(d['receipts'][0]['paid_date'])}: {', '.join(bits)}."
    on = date.fromisoformat(d["sent"])
    did = [x for x in (save_refloor(j, snap, v, d["due_date"], on, eid, ts) for v in d["vins"]) if x]
    if not did:
        return "Already recorded from an earlier copy of this notice."
    return f"{'; '.join(did)}. Going back on NextGear, any balance due by {statements._d(d['due_date'])}."


SAYS = {"payment": "NextGear payment receipt.", "activity": "Manheim's daily payment activity.",
        "refloor": "NextGear: Manheim took the sale money back after an arbitration, and the car goes back on our floor plan.",
        "title": "NextGear sent the title back to us to be corrected."}


def take(j: "Jimmy", snap: "Snapshot", em: dict, p: "Person | None", from_addr: str) -> str | None:
    """A live email. None = not one of these, handle it as usual; otherwise it's filed and done (or in the Inbox with
    the reason), and this is what happened in words."""
    from . import inbox
    if not ours(em, p):
        return None
    from . import mhlink
    if mhlink.is_report(em):  # Manheim's nightly email with a link to the Payment History (Marc, Dec 26)
        return mhlink.take(j, snap, em, p, from_addr)
    ts = j.now()
    d = read(j, em, ts)
    if d is None:
        return None
    why = check(j, snap, d)
    if why:
        j.db.log("automail_unsure", why=why, kind_=d["kind"])
    reading: dict[str, Any] = {"summary": SAYS[d["kind"]] + (f" Jimmy recorded nothing: {why}." if why else "")}
    if em.get("html"):
        reading["copy"] = _keep(j, em["html"])
    eid = inbox.file(j, snap, email=em, from_addr=from_addr, body=em.get("text") or "", sender=p,
                     why=f"{NEED}{why}"[:200] if why else WHY, status=inbox.NEW if why else inbox.AUTO, reading=reading)
    if why:
        return f"This email is in the Inbox for a person: {why}."
    try:
        out = apply(j, snap, d, eid, ts)
    except Exception as e:  # noqa: BLE001  never lose it: a person sees it
        j.db.log("automail_failed", email_id=eid, error=repr(e)[:300])
        if eid is not None:
            inbox._upd(j, eid, status=inbox.NEW, why=f"{NEED}something went wrong while Jimmy was recording it")
        return "This email is in the Inbox for a person: Jimmy couldn't record it."
    if eid is not None:
        inbox._upd(j, eid, result=out, handled_by="Jimmy", handled_ts=ts)
    return out


def catch_up(j: "Jimmy", snap: "Snapshot") -> int:
    """Emails already in the Inbox, or brought in from an old mailbox. Payments are recorded whoever handled the email; a
    notice or title alert only when nobody has touched it, it's recent and it isn't from an old mailbox."""
    from . import arbmail, inbox, inboximport
    last = int(j.db.get(CAUGHT) or 0)
    top = inbox.top_id(j)
    if top <= last:
        return 0
    t = inbox.inbox_emails
    with j.db.engine.begin() as c:
        rs = [_row(r) for r in c.execute(select(t).where(t.c.id > last, t.c.id <= top).order_by(t.c.id))]
    n = 0
    for r in rs:
        if r["why"] == WHY or (r["why"] or "").startswith(NEED):
            continue
        try:
            p = snap.person(r["sender"]) if r["sender"] else None
            em = {"from_addr": r["from_addr"], "text": r["body"]}
            d = read(j, em, r["ts"]) if ours(em, p) else None
            if d is None:
                continue
            fresh = r["status"] == inbox.NEW and not (r["assigned"] or r["asks"] or r["done_acts"] or r["thread"])
            old = r["why"] == inboximport.WHY or (j.today() - date.fromisoformat(d["sent"])).days > 14
            if d["kind"] in ("refloor", "title") and (not fresh or old):
                continue
            why = check(j, snap, d)
            if why:
                j.db.log("automail_unsure", email_id=r["id"], why=why, kind_=d["kind"])
                continue
            out = apply(j, snap, d, r["id"], r["ts"])
            n += 1
            if fresh:
                done = (r["reading"] or {}).get("arb_done") or {}
                if done.get("id"):
                    j.db.put(f"{arbmail.UNCHECKED}{done['side']}:{done['id']}", "")
                inbox._upd(j, r["id"], status=inbox.AUTO, why=WHY, result=out, handled_by="Jimmy", handled_ts=j.now(),
                           reading={"summary": SAYS[d["kind"]]}, car_ids=[])
        except Exception as e:  # noqa: BLE001  one email never stops the rest; it's still in the Inbox
            j.db.log("automail_failed", email_id=r["id"], error=repr(e)[:300])
    j.db.put(CAUGHT, str(top))
    if n:
        j.db.log("automail_caught_up", emails=n)
    return n


# ---- the copy on the car --------------------------------------------------------------------------------------
KINDS = {"payment": "NextGear payment receipt", "refloor": "NextGear arbitration notice", "title": "NextGear title alert",
         "manheim": "Manheim daily payments"}
MONEY = ("payment", "manheim")


def _keep(j: "Jimmy", html: str) -> str:
    """The email as it looked. Kept apart from its attachments: only email_page() ever shows it, with scripts off."""
    blob = html.encode()[:3_000_000]
    key = f"inbox/{j.now().date().isoformat()}/{hashlib.sha256(blob).hexdigest()[:24]}.email"
    try:
        j.photo_store.put(key, blob, "application/octet-stream")
    except Exception as e:  # noqa: BLE001  the text is still kept
        j.db.log("automail_copy_failed", error=repr(e)[:300])
        return ""
    return key


def on_car(j: "Jimmy", vin: str, eid: int | None, kind: str) -> None:
    t = auto_email_cars
    if not vin or not eid:
        return
    with j.db.engine.begin() as c:
        if not c.execute(select(t.c.id).where(t.c.vin == vin, t.c.email_id == eid, t.c.kind == kind)).first():
            c.execute(insert(t).values(ts=j.now(), vin=vin, email_id=eid, kind=kind))


def may_open(j: "Jimmy", p: Any, kind: str) -> bool:
    from . import carmoney, inbox, salearb, titles
    if p is None or getattr(p, "kind", "") != "team":
        return False
    return carmoney.can_see(j, p) or (kind not in MONEY and (
        titles.can_see(j, p) or inbox.can_check(j, p) or salearb.can_edit(j, p)))


def emails_for(j: "Jimmy", vin: str, viewer: Any) -> list[dict]:
    from . import inbox, statements
    t, e = auto_email_cars, inbox.inbox_emails
    v = statements._vin(vin)
    if not v:
        return []
    with j.db.engine.begin() as c:
        rs = [_row(r) for r in c.execute(select(t.c.kind, e.c.id, e.c.ts, e.c.subject).join(e, e.c.id == t.c.email_id)
                                         .where(t.c.vin == v).order_by(e.c.ts.desc(), e.c.id.desc()))]
    return [r for r in rs if may_open(j, viewer, r["kind"])]


def car_section(j: "Jimmy", vin: str, viewer: Any, base: str, me: str = "") -> str:
    """Car page: a copy of every email Jimmy filed for this car."""
    from .util import fmt_time
    rs = emails_for(j, vin, viewer)
    if not rs:
        return ""
    q = f"?me={escape(me, quote=True)}" if me else ""
    li = "".join(f"<li style='margin:4px 0'><a href='{escape(base, quote=True)}/email/{r['id']}{q}' target=_blank rel=noopener>{escape(KINDS[r['kind']])}</a> "
                 f"<small class=muted>{escape(fmt_time(j.cfg, r['ts']))} · {escape(r['subject'] or '')}</small></li>" for r in rs)
    return f"<h2 id=autoemails>NextGear and Manheim emails</h2><div class=card><ul style='margin:0;padding-left:18px'>{li}</ul></div>"


def email_page(j: "Jimmy", vin: str, viewer: Any, eid: int) -> Any:
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse

    from . import inbox
    from .util import fmt_time
    r = inbox.get(j, eid) if any(x["id"] == eid for x in emails_for(j, vin, viewer)) else None
    if r is None:
        raise HTTPException(404)
    key = (r["reading"] or {}).get("copy")
    page = ""
    if key:
        try:
            page = j.photo_store.get(key).decode("utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001  fall back to the text
            j.db.log("automail_copy_failed", email_id=eid, error=repr(e)[:300])
    shown = (f"<iframe sandbox title='The email' srcdoc=\"{escape(page, quote=True)}\" style='width:100%;height:82vh;border:1px solid #ddd'></iframe>"
             if page else f"<pre style='white-space:pre-wrap;font:15px/1.45 system-ui'>{escape(r['body'] or '')}</pre>")
    return HTMLResponse(
        "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><title>Email copy</title>"
        f"<body style='font-family:system-ui;max-width:860px;margin:16px auto;padding:0 12px'><h1 style='font-size:19px;margin:0 0 6px'>"
        f"{escape(r['subject'] or '(no subject)')}</h1><p style='margin:0 0 12px;color:#555'>From {escape(r['from_name'] or '')} "
        f"&lt;{escape(r['from_addr'] or '')}&gt; · {escape(fmt_time(j.cfg, r['ts'], '%a %-m/%-d/%Y %-I:%M %p'))}</p>{shown}",
        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:", "Cache-Control": "private, no-store"})


def register(app: Any, j: "Jimmy", need: Any, any_car: Any) -> None:
    @app.get("/dashboard/car/{c}/{vin}/email/{eid}")
    def dash_email(req: Request, c: str, vin: str, eid: int) -> Any:
        snap, u = need(req)
        return email_page(j, any_car(snap, c, vin).vin, u.person, eid)


def register_staff(app: Any, j: "Jimmy", viewer_of: Any, any_car: Any) -> None:
    @app.get("/car/{c}/{vin}/email/{eid}")
    def car_email(c: str, vin: str, eid: int, me: str = "") -> Any:
        snap, car = any_car(c, vin, me)
        return email_page(j, car.vin, viewer_of(snap, me), eid)


# ---- on the pages -------------------------------------------------------------------------------------------
def car_rows(j: "Jimmy", vin: str) -> str:
    """The Purchase and floor plan card: what we paid NextGear on this car (Owners and Billing)."""
    from . import mhmail, statements as S
    v = S._vin(vin)
    if not v:
        return ""
    pays, bought = payments(j, vin=v), mhmail.car_line(j, v)
    if not pays:
        return bought
    rows = "".join(f"<tr><td style='padding:3px 14px 3px 0'>{S._d(x['paid_date'])}</td><td style='text-align:right;padding:3px 14px "
                   f"3px 0'><b>{S._m(x['amount'])}</b></td><td><small>receipt {escape(x['receipt'])}</small></td></tr>" for x in pays)
    return (f"{bought}<h3 id=ngpaid>Paid to NextGear</h3><table>{rows}</table><p class=muted style='margin:4px 0 0'>From NextGear's payment "
            "emails. Amounts include interest and fees.</p>")


def page_sections(j: "Jimmy", snap: "Snapshot", carlink: Any) -> str:
    """Office > Auction & NextGear: cars going back on the floor plan, then the last 30 days of payments."""
    from . import statements as S
    today = j.today()
    floor = {u["vin"]: u for u in S.current_units(j)}
    keep = (today - timedelta(days=KEEP_DAYS)).isoformat()
    out = ""
    rows = ""
    n = 0
    for x in refloors(j):
        u = floor.get(x["vin"])
        back = u is not None and u["report_run"][:10] > x["notice_date"]
        if x["due_date"] < keep:
            continue
        n += 1
        car = S.find_car(snap, x["vin"])
        soon = not back and x["due_date"] <= (today + timedelta(days=3)).isoformat()
        st = (f"Back on NextGear: principal {S._m(u['principal'])} <small>(report {escape(u['report_run'])})</small>" if back else
              f"<span class={'warn' if soon else 'muted'}>Not on a NextGear report since the notice</span>")
        rows += (f"<tr><td>{S._carcell(carlink, car, x['vin'])}</td><td>{S._d(x['notice_date'])}</td>"
                 f"<td{' class=warn' if soon else ''}>{S._d(x['due_date'])}</td><td>{st}</td></tr>")
    if rows:
        out += (f"<h2 id=refloor>Arbitrated, going back on NextGear ({n})</h2><div class='card stm'><p class=muted style='margin-top:0'>"
                "Manheim took the sale money back and NextGear is flooring the car again. If NextGear floors it for less than we owe, "
                f"the rest is due by the date shown. From NextGear's emails; the claims are on <a href='/dashboard/salearb'>Sales ARB</a>.</p>"
                f"<table><tr><th>Car</th><th>Notice</th><th>Any balance due by</th><th>Now</th></tr>{rows}</table></div>")
    pays = payments(j, since=keep)
    if pays:
        rows = "".join(f"<tr><td>{S._d(x['paid_date'])}<br><small>receipt {escape(x['receipt'])}</small></td>"
                       f"<td>{S._carcell(carlink, S.find_car(snap, x['vin']), x['vin'], x['description'] or '')}</td>"
                       f"<td class=num>{S._m(x['amount'])}</td></tr>" for x in pays)
        out += (f"<h2 id=ngpaid>Paid to NextGear, last {KEEP_DAYS} days ({len(pays)})</h2><div class='card stm'><p class=muted "
                "style='margin-top:0'>From NextGear's payment emails, recorded by Jimmy as they come in. Total "
                f"<b>{S._m(round(sum(x['amount'] for x in pays), 2))}</b>.</p><details{' open' if len(pays) <= 15 else ''}><summary>Show "
                f"them</summary><table><tr><th>Paid</th><th>Car</th><th class=num>Amount</th></tr>{rows}</table></details></div>")
    from . import mhmail
    return out + mhmail.section(j, snap, carlink)
