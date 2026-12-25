"""Manheim's "Your Daily Manheim Payment Activity" email (Marc, Dec 25: "here are daily manheim payment receipts that need to
get matched. They have links but ideally the payments are matched").

The email has a date, a description and an amount per line. It has no VINs: those are behind the links, which need a Manheim
sign-in, so Jimmy can't open them. What he can do with no person is match by amount:

* "Deposit - ACH - #19915649" ($3,875.00): Manheim paid US. If a payment report with that number is already in, it's
  matched. Otherwise, when exactly one car we sold is still owed exactly that amount, the money goes on that car on Deal
  Jacket Closing (its reference says it came from the email). One deposit often pays for several cars at once; then no
  single car fits, and the line waits for the Payment History or Remittance report. The report always wins:
  when it comes in with the same payment number, what the email put on a car is taken off first (replace), so nothing
  counts twice and a wrong guess never lasts.
* "Floor plan - NEXT GEAR CAPITAL" $4,865.00: NextGear paid Manheim for a car we BOUGHT. NextGear floors a Manheim car for exactly its
  purchase price (checked Dec 25 on every such car on the Dec 21 report), so it goes on the one car bought in the last
  BOUGHT_DAYS with that price. A note on the car, never sale money.
* "NextGear Seller Arb I/C": Manheim taking back what it paid NextGear for an arbitrated car. Kept as a line; NextGear's
  arbitration notice (automail.py) names the cars.
* "Check Received", "Credit Applied": kept for the record.

Lines that found no car are tried again every hour for RETRY_DAYS (a car or a sales file may come in later). Two days' emails overlap:
a line is known by the receipt number in its link, else by its date, words, amount and how many like it that day.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from sqlalchemy import Column, DateTime, Float, Integer, String, Table, insert, select, update

from .db import _row, metadata
from .util import local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Snapshot

BY = "Jimmy (Manheim email)"
BOUGHT_DAYS = 14
RETRY_DAYS = 21
KEEP_DAYS = 30
CENT = 0.005

mh_activity = Table(
    "mh_activity",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("line_id", String(40), index=True),  # Manheim's receiptId / paymentId from the link, "" when there's none
    Column("section", String(12)),  # ours / nextgear (NextGear's seller side, on our behalf)
    Column("day", String(10), index=True),
    Column("description", String(200)),
    Column("kind", String(12), index=True),  # deposit / floor / arb / check / other
    Column("number", String(40), index=True),  # the # in the description: a deposit's payment number on Manheim's reports
    Column("amount", Float),  # as Manheim shows it: credits to us are negative
    Column("vin", String(32), index=True),  # the car it was matched to, "" while it isn't
    Column("payment_id", Integer),  # dj_payments.id Jimmy added for it
    Column("how", String(20)),  # amount / report / "" (not matched)
    Column("email_id", Integer),
)

MON = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
LINE_RE = re.compile(rf"\b({'|'.join(MON)})\s+(\d{{1,2}})\b(?!\s*,)\s+((?:(?!\$).){{3,200}}?)\s*(\(\s*)?\$\s*([\d,]+\.\d\d)", re.S)
HEAD_RE = re.compile(r"(NEXT\s*GEAR\s+CAPITAL\s*-\s*SELLER\s+SIDE\s+ON\s+BEHALF\s+OF\s*:?\s*)?GLENSIDE\s+AUTO\s+SALES\s+COMPANY\s+INC\s+(\d{6,8})", re.I)
LINK_RE = re.compile(r"""<a\b[^>]*?href\s*=\s*["'][^"']*?payment_detail[^"']*?(?:receiptId|paymentId)=(\d+)[^"']*["'][^>]*>""", re.I)


def is_activity(text: str) -> bool:
    return bool(re.search(r"Your\s+Daily\s+Manheim\s+Payment\s+Activity", text, re.I))


def with_ids(html: str) -> str:
    """The page with each payment link's number written in front of its words, before the tags are taken out."""
    return LINK_RE.sub(lambda m: f" [[{m.group(1)}]] ", html or "")


def _kind(desc: str) -> str:
    for k, pat in (("deposit", r"^deposit"), ("arb", r"\barb\b"), ("floor", r"^floor\s*plan"), ("check", r"^check")):
        if re.search(pat, desc, re.I):
            return k
    return "other"


def parse(text: str, got: date, account: str) -> tuple[list[dict], str]:
    """(lines, why not). got = the day the email was sent: its dates have no year."""
    heads = list(HEAD_RE.finditer(text))
    if not heads or {h.group(2) for h in heads} != {account}:
        return [], f"it isn't clearly for our Manheim account {account}"
    out = []
    body = text[heads[0].end():]
    for m in LINE_RE.finditer(text, heads[0].end()):
        desc = re.sub(r"\s+", " ", m.group(3)).strip()
        lid = re.search(r"\[\[(\d+)\]\]", desc)
        desc = re.sub(r"\s*\[\[\d+\]\]\s*", " ", desc).strip()
        try:
            day = date(got.year, MON.index(m.group(1).title()) + 1, int(m.group(2)))
            if day > got + timedelta(days=7):  # December's lines in a January email
                day = day.replace(year=day.year - 1)
        except ValueError:
            return [], "a date Jimmy couldn't read"
        amt = round(float(m.group(5).replace(",", "")), 2)
        head = [h for h in heads if h.end() <= m.start()][-1]
        num = re.search(r"#\s*([A-Za-z0-9-]+)", desc)
        out.append({"line_id": lid.group(1) if lid else "", "section": "nextgear" if head.group(1) else "ours",
                    "day": day.isoformat(), "description": desc[:200], "kind": _kind(desc),
                    "number": num.group(1)[:40] if num else "", "amount": -amt if m.group(4) else amt})
    if len(out) != body.count("$"):
        return [], "Jimmy couldn't read every line of Manheim's payment activity"
    return out, ""


# ---- keeping the lines --------------------------------------------------------------------------------------
def _key(x: dict) -> tuple:
    return x["section"], x["day"], x["description"], x["amount"]


def rows(j: "Jimmy", since: str = "") -> list[dict]:
    q = select(mh_activity).order_by(mh_activity.c.day.desc(), mh_activity.c.id)
    if since:
        q = q.where(mh_activity.c.day >= since)
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(q)]


def save(j: "Jimmy", lines: list[dict], eid: int | None, ts: datetime) -> list[int]:
    """The ids of the lines that are new."""
    if not lines:
        return []
    have = rows(j, min(x["day"] for x in lines))
    ids = {r["line_id"] for r in have if r["line_id"]}
    blank = [r for r in have if not r["line_id"]]
    count = Counter(_key(r) for r in have)
    seen: Counter = Counter()
    new = []
    with j.db.engine.begin() as c:
        for x in lines:
            k = _key(x)
            seen[k] += 1
            if x["line_id"]:
                if x["line_id"] in ids:
                    continue
                ids.add(x["line_id"])
                old = next((r for r in blank if _key(r) == k), None)
                if old is not None:  # the same line from a copy of the email without its links
                    blank.remove(old)
                    c.execute(update(mh_activity).where(mh_activity.c.id == old["id"]).values(line_id=x["line_id"]))
                    continue
            elif seen[k] <= count[k]:
                continue
            new.append(c.execute(insert(mh_activity).values(ts=ts, email_id=eid, vin="", how="", **x)).inserted_primary_key[0])
    return new


# ---- matching -----------------------------------------------------------------------------------------------
def _on_report(j: "Jimmy", number: str) -> list[dict]:
    """Payments with this number from a Manheim report someone uploaded."""
    from .dealjacket import dj_payments as t
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(select(t).where(t.c.reference.like(f"Manheim payment {number} / %"), t.c.status != "void"))]


def _deposit(j: "Jimmy", r: dict) -> dict | None:
    from . import dealjacket as D, statements
    paid = -r["amount"]
    if paid <= 0 or not r["number"]:
        return None
    rep = _on_report(j, r["number"])
    if rep:
        vins = {p["vin"] for p in rep if p["vin"]}
        return {"how": "report", "vin": vins.pop() if len(vins) == 1 else ""}
    if r["payment_id"]:  # Jimmy put it on a car and a person voided it: leave it alone
        return None
    floored = {u["vin"] for u in statements.current_units(j)}
    fits = [s for s in D.sales(j, status="open") if abs(s["owed"] - paid) < CENT and s["vin"] and s["vin"] not in floored
            and (s["sold_date"] or "9") <= r["day"]]
    if len(fits) != 1:
        return None
    s = fits[0]
    pid = D._add_payment(j, s["id"], amount=paid, kind="Manheim", by=BY, paid_date=r["day"], vin=s["vin"], stock=s["stock"] or "",
                         reference=f"Manheim email, payment {r['number']}", description=r["description"],
                         note="Matched by amount from Manheim's daily email. The payment report replaces it.")
    D._refresh(j, s["id"], BY)
    return {"how": "amount", "vin": s["vin"], "payment_id": pid}


def _bought(j: "Jimmy", snap: "Snapshot", r: dict, taken: set[str]) -> dict | None:
    """The one car bought lately for exactly this price. Two cars at the same price: neither."""
    from . import statements as S
    day = date.fromisoformat(r["day"])

    def near(d: Any) -> bool:
        d = date.fromisoformat(d) if isinstance(d, str) and d else d
        return bool(d) and abs((day - d).days) <= BOUGHT_DAYS
    fits = {S._vin(c.vin) for c in snap.cars if c.vin and c.purchase_price is not None
            and abs(c.purchase_price - r["amount"]) < CENT and near(c.purchase_date)}
    fits |= {u["vin"] for u in S.current_units(j) if u["principal"] is not None and abs(u["principal"] - r["amount"]) < CENT
             and near(u["flooring_date"])}
    fits -= taken
    return {"how": "amount", "vin": fits.pop()} if len(fits) == 1 else None


def match(j: "Jimmy", snap: "Snapshot", ids: list[int] | None = None) -> list[dict]:
    """Try the lines with no car yet. Returns the ones matched now."""
    from . import automail, dealjacket as D
    since = (j.today() - timedelta(days=RETRY_DAYS)).isoformat()
    every = rows(j)
    todo = [r for r in every if not r["how"] and r["kind"] in ("deposit", "floor") and r["section"] == "ours"
            and (r["id"] in ids if ids is not None else r["day"] >= since)]
    if not todo:
        return []
    if any(r["kind"] == "deposit" for r in todo):
        D.sync_manheim(j, snap)  # sales uploaded since are on the list before their money looks for them
    taken = {r["vin"] for r in every if r["kind"] == "floor" and r["vin"]}
    same = Counter((r["amount"]) for r in todo if r["kind"] == "floor")
    out = []
    for r in todo:
        if r["kind"] == "deposit":
            hit = _deposit(j, r)
        else:
            hit = _bought(j, snap, r, taken) if same[r["amount"]] == 1 else None
        if hit is None:
            continue
        if r["kind"] == "floor":
            taken.add(hit["vin"])
        with j.db.engine.begin() as c:
            c.execute(update(mh_activity).where(mh_activity.c.id == r["id"]).values(**hit))
        if hit["vin"]:
            automail.on_car(j, hit["vin"], r["email_id"], "manheim")
        j.db.log("mh_payment_matched", person=BY, actor=BY, line=r["id"], kind_=r["kind"], how=hit["how"], vin=hit["vin"])
        out.append({**r, **hit})
    return out


def replace(j: "Jimmy", numbers: set[str], by: str) -> int:
    """A payment report came in with these payment numbers: what the email put on a car by amount comes off, and the
    report's own lines go on (dealjacket.load_lines, paymatch._file_history)."""
    from . import dealjacket as D
    t = D.dj_payments
    numbers = {n for n in numbers if n}
    if not numbers:
        return 0
    n = 0
    for r in rows(j):
        if r["kind"] != "deposit" or r["number"] not in numbers:
            continue
        with j.db.engine.begin() as c:
            p = c.execute(select(t).where(t.c.id == r["payment_id"], t.c.status == "active")).first() if r["payment_id"] else None
            if p is not None:
                c.execute(update(t).where(t.c.id == p.id).values(status="void", voided_by="Jimmy", voided_at=j.now(),
                                                                 note="Replaced by the payment on Manheim's report"))
                n += 1
            c.execute(update(mh_activity).where(mh_activity.c.id == r["id"]).values(how="", vin=""))
        if p is not None and p.sale_id:
            D._refresh(j, p.sale_id, by)
    return n


def after_report(j: "Jimmy", numbers: set[str]) -> None:
    """The report's lines are in: the email's deposits point at them."""
    from . import automail
    for r in rows(j):
        if r["kind"] == "deposit" and r["number"] in numbers and not r["how"]:
            rep = _on_report(j, r["number"])
            vins = sorted({p["vin"] for p in rep if p["vin"]})
            if not rep:
                continue
            with j.db.engine.begin() as c:
                c.execute(update(mh_activity).where(mh_activity.c.id == r["id"]).values(
                    how="report", vin=vins[0] if len(vins) == 1 else ""))
            for v in vins:
                automail.on_car(j, v, r["email_id"], "manheim")


# ---- an email came in ---------------------------------------------------------------------------------------
def apply(j: "Jimmy", snap: "Snapshot", lines: list[dict], eid: int | None, ts: datetime) -> str:
    ids = save(j, lines, eid, ts)
    if not ids:
        return "Every line was already recorded from an earlier email."
    match(j, snap, ids)
    got = [r for r in rows(j) if r["id"] in set(ids)]
    dep, flo = [r for r in got if r["kind"] == "deposit"], [r for r in got if r["kind"] == "floor"]

    def part(rs: list[dict], what: str) -> str:
        return f"{sum(1 for r in rs if r['how'])} of {len(rs)} {what} matched" if rs else ""
    return "; ".join(x for x in (f"{len(got)} payment lines recorded", part(dep, "deposits to us"), part(flo, "floor plan payments"))
                     if x) + "."


def car_line(j: "Jimmy", vin: str) -> str:
    """Purchase and floor plan card: NextGear paid Manheim for this car."""
    from . import statements as S
    return "".join(f"<p style='margin:8px 0 0'>NextGear paid Manheim <b>{S._m(r['amount'])}</b> for this car on {S._d(r['day'])} "
                   "<small class=muted>(Manheim's daily email, matched by purchase price)</small></p>"
                   for r in rows(j) if r["kind"] == "floor" and r["vin"] and r["vin"] == vin)


def section(j: "Jimmy", snap: "Snapshot", carlink: Any) -> str:
    """Office > Auction & NextGear: the last 30 days of Manheim's daily payment lines."""
    from . import statements as S
    rs = [r for r in rows(j, (j.today() - timedelta(days=KEEP_DAYS)).isoformat()) if r["amount"]]
    if not rs:
        return ""
    wait = [r for r in rs if r["kind"] == "deposit" and not r["how"]]

    def cell(r: dict) -> str:
        if r["vin"]:
            return S._carcell(carlink, S.find_car(snap, r["vin"]), r["vin"]) + (
                "<br><small>matched by amount</small>" if r["how"] == "amount" else "<br><small>on the payment report</small>")
        if r["how"] == "report":
            return "Several cars: <a href='/dashboard/dealjacket'>on the payment report</a>"
        if r["kind"] == "deposit":
            return "<span class=warn>Waiting for the Payment History</span>"
        return {"floor": "<span class=muted>No one car with that price yet</span>", "arb": "Sale money taken back (arbitration)",
                "check": "We paid Manheim"}.get(r["kind"], "")
    body = "".join(f"<tr><td>{S._d(r['day'])}</td><td>{escape(r['description'])}</td><td>{cell(r)}</td>"
                   f"<td class=num>{S._m(r['amount'])}</td></tr>" for r in rs)
    need = (f"<p class=warn style='margin:0 0 6px'>{len(wait)} deposit{'s' if len(wait) != 1 else ''} to us "
            f"({S._m(-sum(r['amount'] for r in wait))}) with no car yet. Manheim's email doesn't name the cars; upload the Payment History "
            "and Jimmy puts the money on each one.</p>") if wait else ""
    return (f"<h2 id=mhpaid>Manheim daily payments, last {KEEP_DAYS} days ({len(rs)})</h2><div class='card stm'>{need}<p class=muted "
            "style='margin-top:0'>From Manheim's daily email. Minus = paid to us. A deposit is matched when exactly one sold car is owed "
            f"that amount; the payment report replaces the match when it's uploaded.</p><details{' open' if len(rs) <= 15 else ''}><summary>Show them"
            f"</summary><table><tr><th>Date</th><th>What</th><th>Car</th><th class=num>Amount</th></tr>{body}</table></details></div>")
