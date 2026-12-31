"""eBay and Amazon: stores Glenside buys parts from (Marc, Dec 28: "We need to add eBay and Amazon as a parts
vendor. Kevin emailed these in and it didn't process").

Stores aren't on the Vendors tab on purpose: nobody there gets texts, a welcome email, the vendor agreement or
insurance reminders. What Jimmy knows about them:
  * The name on the order is the store (nobody writes a bill on an eBay order page), so he doesn't ask which vendor.
  * An online order is paid at checkout, by card, so it never goes to Bill.com. Once its car is known it's a
    Parts cost on that car, paid by credit card, with the order as the receipt.
  * An order never shows our stock number. The person who sent it types it in the text or email (bills.said_cars,
    any vendor's receipt). If they didn't, Jimmy asks them for it, and offers the cars it could fit on the paper's page and the Costs page. He never picks.
  * A forwarded order email with nothing attached counts too: the email itself is kept as the receipt.
"""
from __future__ import annotations

import io
import re
from datetime import timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from . import offlist
from .models import SOLD, Car, Person, Snapshot

if TYPE_CHECKING:
    from .brain import BillReading
    from .engine import Jimmy

STORES = {"eBay": r"ebay", "Amazon": r"amazon|amzn"}
NAMES = tuple(STORES)
_TAIL = r"(?:[\s.,*]*(?:com|motors|marketplace|mktp|mktplace|business|prime|us|usa|inc|llc))*\W*"
WHY_PAID = "online orders are paid at checkout"
ASK_HOURS = 48


def named(name: str | None) -> str:
    """"EBAY" / "Amazon.com" / "AMZN Mktp US" -> the store's name; "" when it isn't one of the stores."""
    n = (name or "").strip()
    return next((s for s, rx in STORES.items() if re.fullmatch(rf"(?:{rx}){_TAIL}", n, re.I)), "")


def tidy(rd: "BillReading") -> None:
    """An order for one car is one line at the order's total (parts, shipping and tax), read or not."""
    from .brain import BillLine
    if rd.doc_type != "invoice" or rd.total is None:
        return
    if not rd.lines:
        rd.lines = [BillLine(amount=rd.total, description="read from the total")]
        return
    if len({(ln.year, ln.make.lower(), ln.model.lower(), ln.car_id) for ln in rd.lines}) == 1:
        first = rd.lines[0]
        first.description = "; ".join(dict.fromkeys(ln.description for ln in rd.lines if ln.description))
        first.amount = rd.total
        rd.lines = [first]


# ---- which car -------------------------------------------------------------------------
def _years(text: str) -> set[int]:
    """Years a part fits: "2018-2022", "18-22" isn't read, "2019 2020"."""
    out: set[int] = set()
    for a, b in re.findall(r"\b((?:19|20)\d\d)(?:\s*(?:-|–|to|thru)\s*((?:19|20)?\d\d)\b)?", text or ""):
        lo = int(a)
        hi = int(b if len(b) == 4 else a[:2] + b) if b else lo
        if lo <= hi <= lo + 40:
            out |= set(range(lo, hi + 1))
    return out


def make_fits(car: Car, make: str) -> bool:
    """False only when the order names another make."""
    from .bills import _words
    want = _words(make)
    return not want or any(w in _words(f"{car.make} {car.model}") for w in want)


def suggest(snap: Snapshot, ln: dict, limit: int = 6) -> list[Car]:
    """Cars not sold yet that the part could be for: same make and model, and a year it fits. Cars with an open
    Parts step first. A person picks."""
    from .bills import _words
    make, model = _words(ln.get("make") or ""), _words(ln.get("model") or "")
    if not model:
        return []
    hits = []
    for c in snap.cars:
        have = _words(f"{c.make} {c.model}")
        if c.status != SOLD and c.stock and model[0] in have and (not make or any(w in have for w in make)):
            hits.append(c)
    years = _years(f"{ln.get('year') or ''} {ln.get('description') or ''}")
    fit = [c for c in hits if str(c.year or "").strip() in {str(y) for y in years}]
    parts = {c.id for c in hits if any(s.is_open and s.type.lower().startswith("part") for s in c.steps)}
    return sorted(fit or hits, key=lambda c: (c.id not in parts, c.stock))[:limit]


def waiting_line(j: "Jimmy", d: dict) -> dict | None:
    """The one line of a store's order, or of anyone's one-car bill with no stock number or VIN on it, that still
    needs its car."""
    from . import bills
    if d.get("status") != "review" or not d.get("vendor"):
        return None
    ls = bills.lines(j, doc_id=d["id"])
    left = [x for x in ls if x["status"] == "review"]
    if len(left) != 1:
        return None
    if not named(d["vendor"]) and (len(ls) != 1 or left[0]["written_id"] or left[0]["amount"] is None
                                   or (left[0]["how"] or "").startswith("taken off")):
        return None
    return left[0]


def question(j: "Jimmy", snap: Snapshot, d: dict) -> str:
    """What Jimmy answers the person who sent an order he has no car for ("" when there's nothing to ask)."""
    from . import bills
    ln = waiting_line(j, d)
    if ln is None or d["sender_kind"] != "team" or d["source"] not in ("sms", "email"):
        return ""
    what = bills._ymm(ln["year"], ln["make"], ln["model"])
    cars = suggest(snap, ln, 4)
    return (f"got the {bills._label(d)}{' for a ' + what if what else ''}. Which car is it for? "
            + (f"It could be {' or '.join(f'{c.stock} ({bills._ymm(str(c.year or str()), c.make, c.model)})' for c in cars)}. "
               if cars else "")
            + "Reply with the stock number and I'll " + ("add it to that car as a parts cost." if named(d["vendor"]) else
                                                          "add it to that car as a cost." if d["doc_type"] == "invoice" else
                                                          "file it to that car."))


_FILLER = {"it", "its", "it's", "is", "for", "stock", "stk", "vin", "number", "no", "the", "car", "order", "on", "goes", "to"}


def answer(j: "Jimmy", snap: Snapshot, p: Person, text: str, email: str = "") -> str | None:
    """A reply with a stock number to question(). None when it isn't one. email: the whole email, with the
    question quoted under it, which says which order it's about however old it is."""
    from . import bills
    if p.kind != "team" or len(text or "") > 80:
        return None
    words = [w for w in re.findall(r"[A-Za-z0-9'-]+", text or "") if w.lower() not in _FILLER]
    if not 1 <= len(words) <= 2 or not all(re.search(r"\d", w) and len(w) >= 4 for w in words):
        return None
    mine = [d for d in bills.docs(j, sender=p.name) if d["vendor"] and d["source"] in ("sms", "email")]
    quoted = set(re.findall(r"(?:order|invoice|estimate) #([\w-]+)", re.sub(r"[>\s]+", " ", email or "")))
    if quoted:
        about = [d for d in mine if d["doc_number"] in quoted and d["status"] != "duplicate"]
    else:
        from datetime import timezone
        since = j.now() - timedelta(hours=ASK_HOURS)
        about = [d for d in mine if (d["ts"] if d["ts"].tzinfo else d["ts"].replace(tzinfo=timezone.utc)) >= since]
    open_ = [d for d in about if waiting_line(j, d)]
    if not open_:
        return f"{bills._label(about[0])} is already sorted. Nothing else to do." if quoted and len(about) == 1 else None
    key = words[0]
    if len(words) == 2:  # "29818 301458": the end of the order number, then the stock number
        hits = [(d, words[1 - i]) for i in (0, 1) for d in open_ if (d["doc_number"] or "").endswith(words[i])]
        if len(hits) != 1:
            return None
        open_, key = [hits[0][0]], hits[0][1]
    if len(open_) > 1 and not all(d["doc_number"] for d in open_):
        return ("which one is that for? " + ", ".join(bills._label(d) for d in open_[:5])
                + ". Send its picture again with the stock number typed in, or pick the cars on your Jimmy list.")
    if len(open_) > 1:
        return (f"which {'order' if all(named(d['vendor']) for d in open_) else 'one'} is that for? "
                + ", ".join(bills._label(d) for d in open_[:5])
                + f". Reply with the last 5 of its number, then the stock number, like \"{(open_[0]['doc_number'] or '12345')[-5:]} {key}\".")
    d, ln = open_[0], waiting_line(j, open_[0])
    car = bills.find_car(snap, key) or offlist.find(j, snap, key, recent=True)
    if car is None:
        return f"no single car has stock number {key}. Check it and reply again."
    if not make_fits(car, ln["make"]):
        return (f"{key} is {car.label}, but the {bills._label(d)} is for a {bills._ymm(ln['year'], ln['make'], ln['model'])}. "
                "Nothing filed. Reply with the right stock number, or have Billing file it on the Costs page.")
    msg = bills.act(j, snap, p, d["id"], {"action": "file", "line": str(ln["id"]), "car": car.id})
    return f"{bills._label(d)}: {msg}"


# ---- an order email with nothing attached --------------------------------------------------
_DOMAINS = {"eBay": r"@(?:[\w-]+\.)*ebay\.com$", "Amazon": r"@(?:[\w-]+\.)*amazon\.com$"}
_ORDER = {"eBay": r"\b\d{2}-\d{5}-\d{5}\b", "Amazon": r"\b(?:\d{3}|D\d{2})-\d{7}-\d{7}\b"}
_NOT_ORDER = re.compile(r"\b(refund|return|cancel|declined|dispute|case|offer|bid|outbid|watch)", re.I)
_TOTAL = re.compile(r"\btotal\b[^$\n]{0,40}\n?[^$\n]{0,40}\$\s?\d", re.I)


def order_email(em: dict | None, sender: Person | None) -> bytes | None:
    """A teammate forwarded eBay's or Amazon's own order email: the email as a PDF, to read and keep like any
    receipt. None for anything else (refunds, offers, shipping notes with no total, several orders): the Inbox."""
    from . import inbox
    if not em or sender is None or sender.kind != "team":
        return None
    text, subject = em.get("text") or "", em.get("subject") or ""
    frm = inbox.sender_key(em, sender)
    store = next((s for s, rx in _DOMAINS.items() if re.search(rx, frm, re.I)), "")
    if not store or _NOT_ORDER.search(subject) or len(set(re.findall(_ORDER[store], f"{subject}\n{text}"))) != 1 \
            or not _TOTAL.search(text):
        return None
    return _pdf(subject, text)


def _pdf(subject: str, text: str) -> bytes:
    """The same email always makes the same bytes, so sending it twice is caught as the same file."""
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    st = getSampleStyleSheet()
    clean = re.sub(r"[<(\[]?https?://\S+", "", text)  # tracking links
    rows: list[Any] = [Paragraph(escape(subject), st["Heading3"])]
    rows += [Paragraph(escape(x.strip()), st["BodyText"]) for x in clean.splitlines() if x.strip()]
    b = io.BytesIO()
    SimpleDocTemplate(b, pagesize=letter, title="Order email", invariant=1).build(rows)
    return b.getvalue()
