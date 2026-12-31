"""A cost from the Inbox (Connor, Dec 30, sent on by Marc). Kevin emailed a photo of a $250 transport check with only
"Transport X1" in the subject. Connor typed "Create a new cost for stock Y23254. Type = Transport, Paid By = check, Paid
to = Dokagc LLC, Amount = $250, Receipt date = 12/29. Attach IMG_1995.jpeg", and Jimmy only offered a note on the car.

* A typed instruction, or a suggestion, can now be a cost (kind "cost"): type, how it was paid, who to, amount, date and
  the picture, all in boxes a person can fix before pressing Do it. It's a real line on the Costs page (costs.add).
* A photo of a check Glenside wrote is read (brain.BILL_SYSTEM, doc_type "check"). With the stock number typed on it and
  everything clear it goes straight on the car, like any receipt (as_invoice, Marc's rule of Dec 29). When anything is
  missing, the car most of all, the Inbox card has the cost filled in, ready to check (offers).
* One check for several cars (Marc, Dec 31: "two attachments a check and then the list of cars it applies to for
  transport"): the amount is always the whole amount paid, and it's split evenly across the ticked cars, with the picture on
  each. When the ticked cars aren't the ones Jimmy had, he shows the new split first.
* Never twice: not when the car already has a cost for that amount, or that picture is already on a cost.
* Only people who may add costs (costs.can_edit_costs). For anyone else it's an ask to Billing."""
from __future__ import annotations

import hashlib
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from . import costs
from .models import Car, Person, Snapshot
from .util import fmt_date

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

PAID_BY = {"credit card": costs.CREDIT_CARD, "card": costs.CREDIT_CARD, "vendor bill": costs.VENDOR_BILL, "bill": costs.VENDOR_BILL,
           "check": costs.CASH, "cash": costs.CASH, "cash / check": costs.CASH}


# ---- reading a check ---------------------------------------------------------------------------------
def plain(rd: Any) -> bool:
    """A check with who, how much and what for all clear."""
    return bool(rd.doc_type == "check" and rd.vendor and "glenside" not in rd.vendor.lower() and rd.total and rd.total > 0
                and rd.confidence != "low" and rd.category in costs.TYPES and rd.category != "Other")


def as_invoice(rd: Any) -> None:
    """From here on it's a bill that was paid by check. The payee is the vendor: nobody else's pad."""
    if rd.doc_number and not rd.doc_number.lower().startswith("check"):
        rd.doc_number = f"Check {rd.doc_number}"
    rd.doc_type, rd.paid, rd.paid_how, rd.handwritten = "invoice", "paid", "check", False
    rd.paid_why = rd.paid_why or "a photo of the check"


def one_car(snap: Snapshot, rd: Any, message: str) -> Car | None:
    """The one car a check is plainly for: the stock number typed with it, or the one written on it."""
    from . import bills
    on = [bills.match_line(snap, ln)[0] for ln in rd.lines if ln.car_id and ln.confidence != "low"]
    if len(rd.lines) > 1 or (on and on[0] is None):
        return None
    said = bills.said_car(snap, rd, message)
    if on and said is not None and said.id != on[0].id:
        return None
    return said or (on[0] if on else None)


# ---- the step ------------------------------------------------------------------------------------------
def on_car(j: "Jimmy", car: Car, amount: float) -> bool:
    return any(abs((x["amount"] or 0) - amount) < 0.005 for x in costs.lines(j, car.id, live=True))


def _amount(s: Any) -> float | None:
    try:
        return costs._money(s)
    except ValueError:
        return None


def files(j: "Jimmy", r: dict) -> list[dict]:
    from . import inbox, inboxchain
    return [f for m in inboxchain.messages(j, r) for f in inbox._papers(m)]


def tidy(j: "Jimmy", snap: Snapshot, a: dict, stocks: list[str], names: list[str]) -> dict:
    """What Claude made of it, in the Costs page's own words. What's missing stays blank for the person."""
    from . import bills
    amount = _amount(a.get("amount"))
    to = str(a.get("paid_to") or "").strip()[:200]
    v = bills.find_vendor(snap, to) if to else None
    kind = next((t for t in costs.TYPES if t.lower() == str(a.get("cost_type") or "").strip().lower()), "")
    how = str(a.get("paid_by") or "").strip()
    try:
        on = costs._date(str(a.get("on") or ""), j.today()) if a.get("on") else ""
    except ValueError:
        on = ""
    want = str(a.get("file") or "").strip().lower()
    file = next((n for n in names if n.lower() == want), names[0] if len(names) == 1 else "")
    out = {"kind": "cost", "cost_type": kind, "paid_by": how if how in costs.PAID_BY else PAID_BY.get(how.lower(), ""),
           "paid_to": v.name if v else to, "amount": f"{amount:.2f}" if amount else "", "on": on, "file": file, "stocks": stocks}
    return {**out, "label": label(out), "text": label(out)}


def label(a: dict) -> str:
    bits = [f"${_amount(a['amount']):,.2f}" if _amount(a["amount"]) else "", a["cost_type"].lower() if a["cost_type"] != "PDR" else "PDR", "cost"]
    n = len(a["stocks"])
    each = f", split across {n} cars{split_words(a)}:" if n > 1 else " to" if n else ""
    return ("Add a " + " ".join(b for b in bits if b) + (f"{each} {', '.join(a['stocks'])}" if n else "")
            + (f", paid to {a['paid_to']}" if a["paid_to"] else ""))


def shares(total: float, n: int) -> list[float]:
    """The amount split evenly, to the cent: odd cents go on the first cars."""
    cents = round(total * 100)
    return [(cents // n + (i < cents % n)) / 100 for i in range(n)]


def split_words(a: dict) -> str:
    total = _amount(a["amount"])
    return f" (${shares(total, len(a['stocks']))[-1]:,.2f} each)" if total and total > 0 else ""


def as_ask(a: dict) -> dict:
    """For someone who can't add costs."""
    on = f", dated {a['on']}" if a.get("on") else ""
    return {"kind": "ask", "to_people": [], "to_roles": ["Billing"], "text": f"{label(a)}{on}.", "due": "today", "stocks": a["stocks"]}


def from_form(form: dict[str, str], pre: str, a: dict, cars: list[Car], known: list[str]) -> dict:
    """The step as the person left it. cars: the ticked ones, and any typed in "Add a car" (not in known, the card's cars).
    "resplit": it's for several cars, and not the ones Jimmy had, so the person sees the new split before it runs."""
    g = lambda k: (form[f"{pre}_{k}"] if f"{pre}_{k}" in form else a.get(k) or "").strip()  # noqa: E731
    named = [c for c in cars if c.stock in a["stocks"] or c.id not in known] or cars
    out = {**a, **{k: g(k) for k in ("cost_type", "paid_by", "paid_to", "amount", "on", "file")}, "stocks": [c.stock for c in named]}
    out["left_out"] = [x for x in a.get("left_out") or [] if not any(c.stock and c.stock.upper() in x.upper() for c in named)]
    out["resplit"] = len(named) > 1 and set(out["stocks"]) != set(a["stocks"])
    return {**out, "label": label(out), "text": label(out)}


def missing(j: "Jimmy", snap: Snapshot, r: dict, a: dict, picture: bool = True) -> str:
    """Why it can't be added yet, or ''. Checked before anything runs."""
    no = "Nothing done yet. "
    if not a["stocks"]:
        return no + "Tick or type the car the cost is for. For several cars, type all their stock numbers in Add a car."
    cars = [next((c for c in snap.cars if c.stock == s), None) for s in a["stocks"]]
    amount = _amount(a["amount"])
    need = [w for w, ok in (("the amount", amount), ("the type", a["cost_type"] in costs.TYPES), ("how it was paid", a["paid_by"] in costs.PAID_BY),
                            ("who it was paid to", a["paid_to"])) if not ok]
    if None in cars or need:
        return no + f"For the cost, fill in {', '.join(need) or 'the car'}."
    if amount > 25000 or amount < 0:
        return no + "That amount doesn't look right for a cost."
    if a["paid_by"] == costs.CREDIT_CARD and not a["file"]:
        return no + "A credit card cost needs the receipt: pick the picture."
    try:
        costs._date(a["on"], j.today())
    except ValueError:
        return no + "The date must look like 12/29/2026."
    had = [(c.stock, x) for c, x in zip(cars, shares(amount, len(cars))) if on_car(j, c, x)]
    if had:
        return no + (f"{', '.join(s for s, _ in had)} already {'has' if len(had) == 1 else 'have'} a ${had[0][1]:,.2f} cost. "
                     f"If this is a different one, add it on the car's page.")
    blob = _picture(j, r, a["file"]) if picture else None
    if blob is not None and used(j, blob[0]):
        return no + "That picture is already on a cost."
    return ""


def _picture(j: "Jimmy", r: dict, name: str) -> tuple[bytes, str] | None:
    from . import imagefix
    f = next((f for f in files(j, r) if name and f.get("name") == name), None)
    if f is None:
        return None
    ctype = "application/pdf" if name.lower().endswith(".pdf") else f.get("ctype") or ""
    return imagefix.fix(j.photo_store.get(f["key"]), ctype, name)


def used(j: "Jimmy", blob: bytes) -> bool:
    """That picture is the receipt of a cost already (costs.store and bills.store_key name files by their content)."""
    sha = hashlib.sha256(blob).hexdigest()
    return any(sha[:24] in (x["receipt_key"] or "") for x in costs.lines(j, live=True))


def apply(j: "Jimmy", snap: Snapshot, p: Person, r: dict, a: dict) -> tuple[bool, str]:
    why = missing(j, snap, r, a, picture=False)  # checked before the first step ran: one picture may be for several steps
    if why:
        return False, why
    pic, total, n = _picture(j, r, a["file"]), _amount(a["amount"]), len(a["stocks"])
    lid, said = None, ""
    for stock, share in zip(a["stocks"], shares(total, n)):
        car = next(c for c in snap.cars if c.stock == stock)
        lid, said = costs.add(j, car, p.name, {"kind": a["cost_type"], "paid_by": a["paid_by"], "paid_to": a["paid_to"], "amount": f"{share:.2f}",
                                               "on": a["on"], "note": f"From the Inbox, card {r['id']}"
                                               + (f": its share of ${total:,.2f} for {n} cars" if n > 1 else "")}, receipt=pic, source="inbox")
        if lid is None:
            break
    # no amount in these words: people who can't see money open emails too
    return (True, f"added the {a['cost_type'] if a['cost_type'] == 'PDR' else a['cost_type'].lower()} cost to {', '.join(a['stocks'])}"
            + (" with its picture" if a["file"] else "")) if lid is not None else (False, f"Nothing done yet. {said}")


# ---- a suggestion from a check or paid receipt Jimmy read ---------------------------------------------------
def offer(j: "Jimmy", snap: Snapshot, rd: Any, name: str, cars: list[Car]) -> dict | None:
    """The cost a check or a paid receipt says, for a person to check. None when it's there already."""
    if not rd.total or not (rd.doc_type == "check" or (rd.doc_type == "invoice" and rd.paid == "paid")) \
            or any(on_car(j, c, x) for c, x in zip(cars, shares(rd.total, len(cars) or 1))):
        return None
    how = "check" if rd.doc_type == "check" else rd.paid_how or "card"
    a = tidy(j, snap, {"cost_type": rd.category, "paid_by": how, "paid_to": rd.vendor, "amount": rd.total,
                       "on": rd.doc_date.isoformat() if rd.doc_date else "", "file": name}, [c.stock for c in cars], [name])
    if rd.category == "Other":  # Claude couldn't tell what it was for
        a["cost_type"] = ""
        a["label"] = a["text"] = label(a)
    return a


def with_offer(sugs: list[dict], a: dict | None) -> list[dict]:
    """Last on the card, once: the other steps keep their places."""
    if a is None or any(s.get("kind") == "cost" and _amount(s.get("amount")) == _amount(a["amount"]) for s in sugs):
        return sugs
    return [*sugs, a]


def offers(j: "Jimmy", snap: Snapshot, r: dict, sugs: list[dict], car_ids: list[str]) -> list[dict]:
    """The Inbox card's suggestions: Claude's costs in our words, and one for each check on it."""
    from . import bills, imagefix, inbox
    from .brain import bill_from_dict
    papers_ = inbox._papers(r)
    names = [f.get("name") or "" for f in papers_]
    cars = [c for c in (snap.car(i) for i in car_ids) if c is not None]
    ours = {c.stock.upper(): c for c in snap.cars if c.stock}
    out = []
    for s in sugs:
        if s.get("kind") == "cost":
            stocks = [ours[x].stock for x in (str(x).upper() for x in s.get("stocks") or []) if x in ours] or [c.stock for c in cars]
            s = tidy(j, snap, s, stocks, names)
            if not s["amount"] or any(on_car(j, ours[x.upper()], y) for x, y in zip(stocks, shares(_amount(s["amount"]), len(stocks) or 1))):
                continue
        out.append(s)
    for f in papers_:
        try:
            raw = j.photo_store.get(f["key"])
            shas = {hashlib.sha256(b).hexdigest() for b in (raw, imagefix.fix(raw, f.get("ctype") or "", f.get("name") or "")[0])}
        except Exception as e:  # noqa: BLE001  the card still opens without it
            j.db.log("inbox_check_unread", email_id=r["id"], error=repr(e)[:200])
            continue
        d = next((d for d in bills.docs(j, sha256=list(shas)) if (d["reading"] or {}).get("doc_type") == "check"), None)
        if d is not None:
            rd = bill_from_dict(dict(d["reading"]))
            car = one_car(snap, rd, d["message"] or "")
            out = with_offer(out, offer(j, snap, rd, f.get("name") or "", [car] if car is not None else cars))
    return out


# ---- on the card -----------------------------------------------------------------------------------------------
def html(pre: str, a: dict, names: list[str]) -> str:
    def sel(k: str, opts: Any, blank: str) -> str:
        return (f"<select name={pre}_{k} aria-label='{blank}'><option value=''>{blank}</option>"
                + "".join(f"<option value='{escape(o, quote=True)}'{' selected' if o == a.get(k) else ''}>{escape(o)}</option>" for o in opts) + "</select>")

    def box(k: str, hint: str, extra: str = "type=text") -> str:
        return (f"<input {extra} name={pre}_{k} value='{escape(str(a.get(k) or ''), quote=True)}' placeholder='{hint}' aria-label='{hint}' "
                "autocomplete=off>")
    n = len(a.get("stocks") or [])
    note = (f"The whole amount, split evenly across the {n} ticked cars{split_words(a)}." if n > 1 else
            "" if n else "For several cars, type all their stock numbers in Add a car. The amount is split evenly.")
    lost = a.get("left_out") or []
    note = escape(note) + (f"<br><b style='color:#c62828'>Not in the split: {escape('; '.join(lost))}.</b> Jimmy can't find "
                           f"{'it' if len(lost) == 1 else 'them'}. Type the right stock number in Add a car before you press Do it." if lost else "")
    return ((f"<div class=who>{note}</div>" if note else "") + "<div class=stc>" + box("amount", "Amount $", "type=text inputmode=decimal style='width:110px'") + sel("cost_type", costs.TYPES, "Type of cost")
            + sel("paid_by", costs.PAID_BY, "How it was paid") + box("paid_to", "Paid to") + box("on", "Receipt date", "type=date")
            + (sel("file", list(dict.fromkeys(names)), "No picture") if names else "") + "</div>")


def suggestion_html(i: int, sg: dict, names: list[str]) -> str:
    return (f"<div class=sg><label><input type=checkbox name=s{i} value=1> {escape(sg.get('label') or 'Add a cost')}</label>"
            "<div class='who me'>Jimmy will add this to the Costs page himself. Check it first.</div>" + html(f"s{i}", sg, names) + "</div>")


def words(a: dict) -> str:
    on = f", {fmt_date(date.fromisoformat(a['on']))}" if a.get("on") else ""
    return f"{label(a)}{on}" + (f", with {a['file']}" if a.get("file") else "")
