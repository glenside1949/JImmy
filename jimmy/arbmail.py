"""Arbitration emails -> Purchase ARB and Sales ARB (Marc, Dec 21: "emails should create arbitrations and
adjustments", and "We might receive them direct as well (not forwarded)").

The auction's arbitration department (Manheim / Cox Automotive "Arbitration Services") emails Glenside, or a teammate
forwards their email to jimmy@. Every such email reaches the Inbox first (inbox.file); this module looks at the
ones that mention an arbitration and, when Jimmy is sure, puts them on the right page itself:

* Which way it goes (side): Claude reads the email (brain.read_arbitration): a buyer arbitrating a car WE SOLD (Sales
  ARB, salearb.py) or us arbitrating a car WE BOUGHT (Purchase ARB, arbitration.py). Jimmy then checks Claude against
  what it already knows, and only goes ahead when they agree:
  - an open claim already on one page and not the other decides it;
  - otherwise sale needs the car to be gone from Kintone's open cars, or Pending/Sold there;
    purchase needs the car in Kintone's open cars (or already on Purchase ARB).
  Claude not sure, no VIN or stock, or the two disagree: it stays in the Inbox for a person, with "Put it on Sales
  ARB" / "Put it on Purchase ARB" buttons (and the reason Jimmy didn't do it alone).
* New or update: an open claim for the car (Sales ARB: Pending; Purchase ARB: To submit / Submitted) is updated;
  otherwise a new claim is made. A closed claim is never reopened or changed, it only gets a note.
* What changes:
  - Sales ARB: a new claim is Pending (on the Sale ARB person's list, no text). "Adjustment to keep it sold" ->
    Price adjustment, with the amount when the email gives one and Glenside pays it (an adjustment the auction pays
    isn't our cost: noted, not counted). Sale undone -> Buyer withdrew (car back). Denied / dropped likewise.
  - Purchase ARB: a new claim is Submitted (the auction already has it), no text. Money agreed to us -> Received with
    the amount and date. Denied -> Denied, withdrawn -> Withdrawn.
  - Every email adds a dated note ("Email from Stephen Hish, Manheim: ...") with a link back to the Inbox.
  Values typed in Jimmy are never overwritten (salearb's typed list; arbitration's closed rows).
* A person checks it off (Marc, Dec 21: "I think a human should have to check off that it was created"): the email
  stays in the Inbox (To check, on the checker's list) showing what Jimmy did, with "Checked: it's right" and, for a
  claim Jimmy made, "Wrong: remove it". Until then the claim carries a "From an email: not checked yet" tag on its page.
* The same email twice (sent to us and forwarded by Marc): applied once (kv arbmail:<sha>).

Everything is in Jimmy's own database, so it works in read-only mode; nothing is texted or written to Kintone.
Events: arbmail_applied / arbmail_unsure / arbmail_same.
"""
from __future__ import annotations

import hashlib
import re
from typing import TYPE_CHECKING, Any

from .models import PENDING as CAR_PENDING, SOLD as CAR_SOLD, Car, Person, Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

BY = "Jimmy (email)"
SEEN = "arbmail:"  # + sha of side|vin|event|amount|day: this email (or a copy of it) was already applied
WORDS = re.compile(r"arbitrat|\barbs?\b|\barb'?e?d\b|keep (?:this|it) sold|buyer bought|buyer withdrew|\bclaim\b", re.I)
MAX_IMAGES = 3
VIN_RE = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b")


def mentions(subject: str, text: str) -> bool:
    """Cheap check before asking Claude: the email talks about an arbitration or a claim."""
    return bool(WORDS.search(f"{subject}\n{text}"))


_PAPER = re.compile(r"\.(pdf|jpe?g|png|heic)$", re.I)


def images_of(j: "Jimmy", r: dict) -> list[tuple[bytes, str]]:
    """The email's or text's pictures and PDFs (a Manheim screenshot shows the VIN and "Arbitration - Buyer Withdrew")."""
    from . import imagefix
    out = []
    for f in r.get("files") or []:
        ct, name = (f.get("ctype") or "").lower(), f.get("name") or ""
        if not f.get("key") or not (ct.startswith("image/") or ct == "application/pdf" or _PAPER.search(name)) \
                or (f.get("size") or 0) > 15_000_000:
            continue
        try:
            blob, ct = imagefix.fix(j.photo_store.get(f["key"]), ct, name)  # iPhone HEIC -> JPEG, big photos shrunk
            if ct in ("application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp") and len(blob) <= 5_000_000:
                out.append((blob, ct))
        except Exception as e:  # noqa: BLE001
            j.db.log("arbmail_file_failed", key=f["key"], error=repr(e)[:200])
        if len(out) >= MAX_IMAGES:
            break
    return out


def read(j: "Jimmy", subject: str, sender: str, text: str, images: list[tuple[bytes, str]] | None = None) -> dict | None:
    fn = getattr(j.brain, "read_arbitration", None)
    if fn is None:
        return None
    try:
        d = fn(subject=subject or "", sender=sender or "", text=text or "", today=j.today(), images=images or []) or {}
    except Exception as e:  # noqa: BLE001  Claude down: a person reads it in the Inbox
        j.db.log("arbmail_read_failed", error=repr(e)[:300])
        return None
    if not d.get("is_arbitration") or d.get("event") == "not_arbitration":
        return None
    d["vin"] = re.sub(r"[^A-Z0-9]", "", str(d.get("vin") or "").upper())
    if len(d["vin"]) != 17:
        found = VIN_RE.findall(f"{subject}\n{text}".upper())
        d["vin"] = found[0] if len(set(found)) == 1 else ""
    d["stock"] = str(d.get("stock") or "").strip().upper()
    if not d.get("car"):  # "S--2013 Ram 1500 Tradesman ..., VIN# ..." -> "2013 Ram 1500 Tradesman"
        m = re.search(r"\b((?:19|20)\d\d\s+[A-Z][\w-]+(?:\s+[\w-]+){0,7}?)(?=,|\s+VIN|\s+being|\s+was|\s+is\b)",
                      f"{subject}\n{text}")
        d["car"] = m.group(1).strip() if m else ""
    d["manheim"] = bool(re.search(r"manheim|coxautoinc|cox automotive", f"{sender}\n{text}", re.I))
    return d


# ---- which car and which page --------------------------------------------------------------------
def _car(snap: Snapshot, d: dict) -> Car | None:
    if d.get("vin"):
        hit = next((c for c in snap.cars if c.vin and c.vin.strip().upper() == d["vin"]), None)
        if hit is not None:
            return hit
    if d.get("stock"):
        return next((c for c in snap.cars if c.stock and c.stock.strip().upper() == d["stock"]), None)
    return None


def _purchase_row(j: "Jimmy", car: Car | None, d: dict) -> dict | None:
    from . import arbitration
    if car is not None:
        r = arbitration.for_car(j, car.id)
        if r is not None:
            return r
    return arbitration.for_car(j, f"stock:{d['stock']}") if d.get("stock") else None


def _sale_rows(j: "Jimmy", vin: str) -> list[dict]:
    from . import salearb
    return salearb.rows(j, vin) if vin else []


def decide(j: "Jimmy", snap: Snapshot, d: dict) -> tuple[str, str]:
    """("sale" | "purchase" | "", why not). "" = a person decides in the Inbox."""
    from . import arbitration, salearb
    car = _car(snap, d)
    vin = d.get("vin") or (car.vin.strip().upper() if car is not None and car.vin else "")
    if not vin and car is None:
        return "", "no VIN or stock number Jimmy could use"
    said = d.get("side") or "unsure"
    sale_open = any(r["outcome"] == salearb.PENDING for r in _sale_rows(j, vin))
    pr = _purchase_row(j, car, d)
    purchase_open = arbitration.is_open(pr)
    if sale_open and not purchase_open:
        return ("sale", "") if said != "purchase" else ("", "it reads like our purchase claim, but the car has an open "
                                                            "Sales ARB claim")
    if purchase_open and not sale_open:
        return ("purchase", "") if said != "sale" else ("", "it reads like a buyer's claim, but the car has an open "
                                                            "Purchase ARB claim")
    if sale_open and purchase_open:
        return "", "the car has open claims on both Sales ARB and Purchase ARB"
    if not d.get("sure") or said == "unsure":
        return "", d.get("side_why") or "Jimmy couldn't tell whether we bought or sold this car"
    gone = car is None or car.status in (CAR_PENDING, CAR_SOLD) or car.sold_date is not None
    if said == "sale":
        if not vin:
            return "", "no VIN in the email for Sales ARB"
        if gone:
            return "sale", ""
        return "", "it reads like a buyer's claim, but the car is still in stock in Kintone"
    if said == "purchase":
        if (car is not None and not gone) or pr is not None:
            return "purchase", ""
        return "", "it reads like our claim as the buyer, but the car isn't in Kintone's open cars"
    return "", "Jimmy couldn't tell whether we bought or sold this car"


# ---- doing it -----------------------------------------------------------------------------------
def _m(x: Any) -> str:
    return f"${float(x):,.0f}" if x is not None else ""


def _note(d: dict, eid: int | None) -> str:
    who = d.get("original_from") or "the auction"
    when = f" ({d['original_date']})" if d.get("original_date") else ""
    tail = f" [Inbox #{eid}]" if eid else ""
    return f"Email from {who}{when}: {(d.get('summary') or '').strip()}{tail}"[:2000]


def _label(d: dict, car: Car | None) -> str:
    if car is not None:
        return f"{car.stock} {car.year} {car.make} {car.model}".strip()
    v = d.get("vin") or ""
    return f"{d.get('car') or 'car'} (VIN ending {v[-6:]})" if v else (d.get("car") or d.get("stock") or "car")


def _sale(j: "Jimmy", snap: Snapshot, d: dict, by: str, eid: int | None) -> tuple[str, int, bool]:
    from datetime import date
    from sqlalchemy import insert, update as sql_update
    import json
    from . import salearb as S
    car = _car(snap, d)
    vin = d.get("vin") or S._vin(car.vin if car else "")
    have = S.rows(j, vin)
    cur = next((r for r in reversed(have) if r["outcome"] == S.PENDING), None)
    if cur is None and d.get("event") != "new_claim":  # the decision on a claim already logged in the last 60 days
        today = j.today()
        recent = [r for r in have if (r["arb_on"] or r["sale_on"])
                  and 0 <= (today - date.fromisoformat(r["arb_on"] or r["sale_on"])).days <= 60]
        cur = recent[-1] if recent else None
    ev = d.get("event")
    outcome = {"adjustment": S.ADJUSTED, "sale_undone": S.WITHDREW, "denied": S.DENIED,
               "claim_dropped": S.DROPPED}.get(ev, S.PENDING)
    ours = d.get("paid_by") in ("glenside", "unknown")
    vals: dict[str, Any] = {"outcome": outcome, "reason": d.get("reason") or None,
                            "reason_type": S.reason_type(d.get("reason_type") or "") or None,
                            "buyer": d.get("buyer") or None, "claim_no": d.get("claim_no") or None,
                            "car_label": d.get("car") or (f"{car.year} {car.make} {car.model}".strip() if car else None),
                            "stock": (car.stock if car else d.get("stock")) or None}
    if ev == "adjustment" and d.get("amount") is not None and ours:
        vals["adjustment"] = round(float(d["amount"]), 2)
    if ev == "sale_undone":
        vals["returned_on"] = j.today().isoformat()
    vals = {k: v for k, v in vals.items() if v not in (None, "")}
    now = j.now()
    if cur is None:
        who = S.assignee(j, snap, {})
        key = f"{vin}:arb {j.today().isoformat()}"
        with j.db.engine.begin() as c:
            sid = c.execute(insert(S.sale_arbs).values(
                ts=now, key=key, vin=vin, car_id=car.id if car else "", arb_on=j.today().isoformat(),
                sale_where="Manheim" if d.get("manheim") else None,
                bought_from=car.source if car else None, purchase_price=car.purchase_price if car else None,
                origin="Email", notes="[]", typed="[]", kintone="{}", assigned_to=who.name if who else "",
                updated=now, updated_by=by, **vals)).inserted_primary_key[0]
        j.db.log("sarb_added", car_id=car.id if car else None, person=by, actor=by, sale_arbitration=sid,
                 origin="Email", vin=vin, outcome=outcome, email_id=eid)
        did = "new claim"
    else:
        sid = cur["id"]
        new = {k: v for k, v in vals.items() if k not in cur["typed"] and cur.get(k) != v
               and (k in S.FOLLOW or cur.get(k) in (None, ""))}
        if new.get("outcome") == S.PENDING and cur["outcome"] not in (None, "", S.PENDING, S.UNKNOWN):
            del new["outcome"]  # "more info" never undoes a decided outcome
        if "outcome" in cur["typed"] and "outcome" in new:
            del new["outcome"]
        if "Email" not in (cur["origin"] or ""):
            new["origin"] = f"{cur['origin'] or ''} + Email".strip(" +")[:30]
        if new:
            with j.db.engine.begin() as c:
                c.execute(sql_update(S.sale_arbs).where(S.sale_arbs.c.id == sid).values(updated=now, updated_by=by, **new))
            j.db.log("sarb_updated", car_id=cur["car_id"] or None, person=by, actor=by, sale_arbitration=sid,
                     changes={k: v for k, v in new.items() if k != "origin"}, email_id=eid)
        did = "updated"
    S.add_note(j, sid, by, _note(d, eid))
    extra = ""
    if ev == "adjustment":
        if d.get("amount") is None:
            extra = " The email gives no amount: type it on Sales ARB when you know it."
        elif not ours:
            extra = f" The {d.get('paid_by')} pays the {_m(d['amount'])}, so it isn't counted as our cost."
        if extra:
            S.add_note(j, sid, by, extra.strip())
    from . import arbintel
    if outcome == S.PENDING:
        arbintel.kick(j, sid)  # what we knew and whether it holds up, ready when someone opens the claim
    r = S.get(j, sid) or {}
    money = f", adjustment {_m(r.get('adjustment'))}" if r.get("adjustment") is not None else ""
    return (f"Sales ARB {did}: {_label(d, car)}, {r.get('outcome') or outcome}"
            f"{' (' + r['reason_type'] + ')' if r.get('reason_type') else ''}{money}.{extra}", sid, cur is None)


def _purchase(j: "Jimmy", snap: Snapshot, d: dict, by: str, eid: int | None) -> tuple[str, int, bool]:
    from . import arbitration as A
    car = _car(snap, d)
    r = _purchase_row(j, car, d)
    did = "updated"
    if r is None or (not A.is_open(r) and d.get("event") == "new_claim" and car is not None):
        if car is None:
            return "", 0, False
        aid, _ = A.flag(j, snap, car, by, d.get("reason") or "Arbitration email", "Email", tell=False)
        r = A.get(j, aid)
        did = "new claim"
    ev = d.get("event")
    if not A.is_open(r):
        A.add_note(j, r["id"], by, _note(d, eid) + f" (already {r['status']}: Jimmy didn't change it)")
        return f"Purchase ARB: {_label(d, car)} is already {r['status']}; Jimmy added the email as a note.", r["id"], False
    form = {f: "" if r[f] is None else str(r[f]) for f in ("submitted_on", "requested", "received", "received_on")}
    form.update(status=r["status"], assigned_to=r["assigned_to"] or "", reason=r["reason"] or "")
    if not form["submitted_on"]:
        form["submitted_on"] = j.today().isoformat()  # the auction has the claim
    extra = ""
    if ev in ("adjustment", "sale_undone"):
        if d.get("amount") is not None:
            form["received"] = str(d["amount"])
            form["received_on"] = j.today().isoformat()
        elif ev == "sale_undone":
            form["received_on"] = j.today().isoformat()
        else:
            extra = " The email gives no amount: type it on Purchase ARB when the money comes."
    elif ev == "denied":
        form["status"] = A.DENIED
    elif ev == "claim_dropped":
        form["status"] = A.WITHDRAWN
    A.update(j, r["id"], by, form)
    A.add_note(j, r["id"], by, _note(d, eid))
    if extra:
        A.add_note(j, r["id"], by, extra.strip())
    r = A.get(j, r["id"]) or r
    money = f", received {_m(r['received'])}" if r.get("received") is not None else ""
    back = " (we returned it to the seller)" if ev == "sale_undone" else ""
    return f"Purchase ARB {did}: {_label(d, car)}, {r['status']}{back}{money}.{extra}", r["id"], did == "new claim"


def _seen_key(side: str, d: dict, j: "Jimmy") -> str:
    raw = "|".join(str(x) for x in (side, d.get("vin") or d.get("stock"), d.get("event"), d.get("amount"),
                                    d.get("original_date") or j.today().isoformat()))
    return SEEN + hashlib.sha256(raw.encode()).hexdigest()[:24]


def apply(j: "Jimmy", snap: Snapshot, d: dict, side: str, by: str = BY, eid: int | None = None) -> dict:
    """Put one arbitration email on Sales ARB or Purchase ARB. Returns {"text", "side", "id", "new"} ("text" "" =
    couldn't; "id" 0 = an earlier copy of this email already did it)."""
    key = _seen_key(side, d, j)
    if j.db.get(key):
        j.db.log("arbmail_same", email_id=eid, side=side, vin=d.get("vin"), first=j.db.get(key))
        return {"text": f"Already on {'Sales' if side == 'sale' else 'Purchase'} ARB from an earlier copy of this email.",
                "side": side, "id": 0, "new": False}
    out, rid, new = _sale(j, snap, d, by, eid) if side == "sale" else _purchase(j, snap, d, by, eid)
    if out:
        j.db.put(key, str(eid or ""))
        j.db.log("arbmail_applied", email_id=eid, side=side, vin=d.get("vin"), stock=d.get("stock"),
                 event=d.get("event"), amount=d.get("amount"), by=by, result=out[:300], claim=rid, new=new)
    return {"text": out, "side": side, "id": rid, "new": new}


# ---- a person checks it off (Marc, Dec 21: "I think a human should have to check off that it was created") -------
UNCHECKED = "arbmail:unchecked:"  # + side + ":" + claim id -> Inbox email id, until a person checks it


def unchecked(j: "Jimmy", side: str, rid: int) -> bool:
    return bool(j.db.get(f"{UNCHECKED}{side}:{rid}"))


def tag(j: "Jimmy", side: str, rid: int) -> str:
    """The "From an email, not checked yet" tag on Sales ARB / Purchase ARB."""
    eid = j.db.get(f"{UNCHECKED}{side}:{rid}")
    return (f" <a href='/dashboard/emails#e{eid}' title='Check it in the Inbox' style='font-size:12px;"
            "background:#fff3d6;color:#7a5200;border-radius:10px;padding:1px 8px;text-decoration:none'>From an email: "
            "not checked yet</a>") if eid else ""


def page_href(side: str, rid: int) -> str:
    return f"/dashboard/salearb#s{rid}" if side == "sale" else f"/dashboard/arbitration#a{rid}"


def _can(j: "Jimmy", p: Person | None, side: str) -> bool:
    from . import arbitration, salearb
    if p is None:
        return False
    return salearb.can_edit(j, p) if side == "sale" else (arbitration.can_edit(p) or arbitration.handles(j, p))


def check(j: "Jimmy", p: Person, r: dict) -> str:
    """ "Checked: it's right": the claim loses its tag and the email is done."""
    from . import inbox, inboxchain
    done = (r["reading"] or {}).get("arb_done") or {}
    if not done:
        return "Nothing to check on this email."
    if not _can(j, p, done["side"]):
        return f"Only owners, managers and the {'Sale' if done['side'] == 'sale' else 'Purchase'} ARB role can check it."
    if done.get("id"):
        j.db.put(f"{UNCHECKED}{done['side']}:{done['id']}", "")
    rd = dict(r["reading"] or {})
    chained = r["chain"] or inboxchain.members(j, r)  # one message of several on a card: the card stays open
    waiting = inbox.waiting_on(j, r)
    if (rd.get("suggestions") and not r["done_acts"]) or chained or waiting:  # the message asked for more (a $200 charge ...): stays open
        rd["arb_done"] = {**done, "checked_by": p.name}
        inbox._upd(j, r["id"], reading=rd, result=f"Checked by {p.name}: {done['text']}")
        j.db.log("arbmail_checked", email_id=r["id"], person=p.name, actor=p.name, side=done["side"],
                 claim=done.get("id"), still_open=True)
        if chained:
            return f"Checked. {done['text']} The rest of this card is still here: press Resolved when it's all done."
        if waiting:  # someone still has work from it (Rob, Dec 27): the card stays until they're done
            return f"Checked. {done['text']} This card stays open, waiting on {', '.join(n.split()[0] for n in waiting)}. Press Resolved when nobody has anything left to do."
        return f"Checked. {done['text']} The other things it asks for are still here: tick them or press Resolved."
    inbox._upd(j, r["id"], status=inbox.DONE, handled_by=p.name, handled_ts=j.now(),
               result=f"Checked by {p.name}: {done['text']}", plan=None)
    j.db.log("arbmail_checked", email_id=r["id"], person=p.name, actor=p.name, side=done["side"], claim=done.get("id"))
    return f"Checked. {done['text']}"


def undo(j: "Jimmy", p: Person, r: dict) -> str:
    """ "Wrong: remove it": only a claim Jimmy made from this email (not an update) is taken off the page; the email
    stays in the Inbox to put on the right page."""
    from sqlalchemy import delete
    from . import arbitration, inbox, salearb
    rd = dict(r["reading"] or {})
    done = rd.get("arb_done") or {}
    if not done.get("new") or not done.get("id"):
        return "Jimmy only updated a claim that was already there: fix it on the page."
    if not _can(j, p, done["side"]):
        return "You can't change that page."
    tbl = salearb.sale_arbs if done["side"] == "sale" else arbitration.arbitrations
    with j.db.engine.begin() as c:
        c.execute(delete(tbl).where(tbl.c.id == done["id"]))
    j.db.put(f"{UNCHECKED}{done['side']}:{done['id']}", "")
    rd.pop("arb_done", None)
    rd["arb_why"] = f"{p.name} took off the claim Jimmy made"
    inbox._upd(j, r["id"], reading=rd, result=None, why="arbitration: check it")
    j.db.log("arbmail_undone", email_id=r["id"], person=p.name, actor=p.name, side=done["side"], claim=done["id"])
    return "Removed the claim Jimmy made. Put the email on the right page, or set it aside."


# ---- the Inbox hook ------------------------------------------------------------------------------
def handle(j: "Jimmy", snap: Snapshot, eid: int, only_read: bool = False) -> bool:
    """An email just filed in the Inbox: if it's an arbitration Jimmy is sure about, put it on the right page
    and list the email under Jimmy handled. True when done. Otherwise the person checking sees why, with buttons."""
    from . import inbox
    r = inbox.get(j, eid)
    summary = ((r or {}).get("reading") or {}).get("summary") or ""
    if r is None or r["status"] != inbox.NEW or not mentions(r["subject"] or "", f"{r['body'] or ''}\n{summary}\n{r['why'] or ''}"):
        return False
    d = read(j, r["subject"] or "", r["from_name"] or r["from_addr"] or "", r["body"] or "", images_of(j, r))
    if d is None:
        return False
    side, why = decide(j, snap, d)
    if only_read:  # an old email brought in later (inboximport.py): it may be handled already, so a person decides
        side, why = "", "it's an older email that was brought in later, so check it isn't on there already"
    reading = dict(r["reading"] or {})
    reading["arb"] = d
    if not side:
        reading["arb_why"] = why
        inbox._upd(j, eid, reading=reading)
        j.db.log("arbmail_unsure", email_id=eid, vin=d.get("vin"), stock=d.get("stock"), said=d.get("side"), why=why)
        return False
    got = apply(j, snap, d, side, BY, eid)
    if not got["text"]:
        reading["arb_why"] = "Jimmy couldn't find the car"
        inbox._upd(j, eid, reading=reading)
        return False
    car = _car(snap, d)
    reading["arb_done"] = got
    page = "Sales" if side == "sale" else "Purchase"
    if got["id"]:  # a person checks it off in the Inbox (Marc, Dec 21)
        j.db.put(f"{UNCHECKED}{side}:{got['id']}", str(eid))
        inbox._upd(j, eid, reading=reading, result=got["text"], why=f"arbitration: on {page} ARB, check it",
                   car_ids=[car.id] if car is not None else r["car_ids"])
    else:  # a copy of an email already on a page: nothing new to check
        inbox._upd(j, eid, reading=reading, status=inbox.AUTO, handled_by="Jimmy", handled_ts=j.now(),
                   result=got["text"], why=f"arbitration: already on {page} ARB")
    return True


def by_hand(j: "Jimmy", snap: Snapshot, p: Person, r: dict, side: str, key: str = "") -> str:
    """The Inbox buttons: a person says which page an arbitration email goes on (and which car)."""
    from . import arbitration, inbox
    if not _can(j, p, side):
        return (f"Only owners, managers and the {'Sale' if side == 'sale' else 'Purchase'} ARB role can put claims on "
                f"{'Sales' if side == 'sale' else 'Purchase'} ARB.")
    d = dict((r["reading"] or {}).get("arb") or {})
    if not d:
        d = read(j, r["subject"] or "", r["from_name"] or r["from_addr"] or "", r["body"] or "", images_of(j, r)) or {}
    if not d:
        d = {"event": "new_claim", "summary": r["subject"] or "", "original_from": r["from_name"] or r["from_addr"]}
    key = (key or "").strip().upper()
    if key:
        car = arbitration.find_car(snap, key)
        d["vin"] = car.vin.strip().upper() if car is not None and car.vin else (key if len(key) == 17 else "")
        d["stock"] = car.stock.strip().upper() if car is not None else ("" if len(key) == 17 else key)
    if side == "sale" and not d.get("vin") and _car(snap, d) is None:
        return "Type the car's VIN (or stock number, if it's still in Kintone) first."
    if side == "purchase" and _car(snap, d) is None and _purchase_row(j, None, d) is None:
        return "Purchase ARB needs a car in Kintone: type its stock number or VIN."
    got = apply(j, snap, d, side, p.name, r["id"])
    if not got["text"]:
        return "Jimmy couldn't find that car."
    from . import inboxchain
    if r["chain"] or inboxchain.members(j, r):  # one message of several on a card: the card stays open
        inbox._upd(j, r["id"], reading={**(r["reading"] or {}), "arb": d, "arb_done": {**got, "checked_by": p.name}})
        j.db.log("arbmail_checked", email_id=r["id"], person=p.name, actor=p.name, side=side, claim=got["id"], still_open=True)
        return f"{got['text']} The rest of this card is still here: press Resolved when it's all done."
    inbox._upd(j, r["id"], status=inbox.DONE, handled_by=p.name, handled_ts=j.now(), result=got["text"], plan=None)
    j.db.log("inbox_resolved", email_id=r["id"], person=p.name, actor=p.name, note=got["text"][:500])
    return got["text"]
