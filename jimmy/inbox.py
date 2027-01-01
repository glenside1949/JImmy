"""Inbox: incoming emails (Marc, Dec 19: "We get a lot of other emails about cars that are not invoices, like ... the
car has to be picked up somewhere or ... it's Friday after the auction and these five cars are not here. When an
email comes in that's not an invoice, we need it to go to an incoming email dashboard and ideally it would apply it
to the car. At first we want a human to check it and also have a prompt under it so that it could be checked off
and then Kevin or one of my staff could say, 'OK, these cars are not at the auctions. Send an alert to the
drivers. Move it up on our to-do list'." Then: "Could be any form of emails regarding our cars that are not
invoices.")

What lands here
* Every email to Jimmy that Jimmy doesn't fully handle by itself and that isn't a bill: from senders not on our
  lists (the auction, a transporter, another dealer), anything forwarded by the team (Fwd:), a vendor email Jimmy
  couldn't read, attachments that aren't an invoice, estimate or statement, and every email while Jimmy is in
  read-only mode. Invoices, estimates and statements keep going to Office > Invoices (bills.py) as before.
* Emails Jimmy did handle itself (a vendor's "4821 done Thursday") are listed too, under "Jimmy handled", so
  nothing that came in is invisible.
* Postmark can send the same email twice (a retry): one row per Message-ID.

What Jimmy does with it (nothing without a person, to start)
* Claude reads it once: a one-line summary, who it's really from (a forward), which of OUR cars it's about (stock,
  VIN or description, only cars on our list; a VIN or stock number in the text is matched without Claude), cars
  it mentions that aren't ours, whether it's urgent, and suggested next steps ("Ask the drivers to pick up 4821
  and 4790 at Manheim, due today").
* A person checks it on Office > Inbox (owners, managers, Billing) or from their own list (whoever has
  the Inbox role on Settings > People; nobody -> the escalation owner). They untick wrong cars, add
  missed ones, tick suggestions, or type what they want in the prompt box. A typed instruction is turned into a
  plan first ("Jimmy will: ask Dan Driver, due today ...") and only runs after they press Do it.
* What can run: an ask to people or to everyone with a role (Drivers, Parts ...) at the top of their list (a
  team ask, due today unless they say otherwise, with one text), and a note on each car's thread. Filing an
  email always puts a note on each ticked car ("apply it to the car"), with a link back to the email.
* Urgent emails (Claude's call) also text whoever checks emails once.
* Hand-offs (Marc, Dec 19: "Maybe he also can send it to someone as a to do to approve or assign or comment, or
  get their feedback like tagging them ... it doesn't go away until it's totally resolved"): "Send it to" a person
  with what's needed, or @name them in a comment (or type "send it to Rob to approve" in the prompt). It goes on
  their list until they answer (a comment), and the sender hears the answer. Every email stays open (To check, then
  In progress while anyone it was sent to or asked hasn't answered) until someone presses Resolved; the checker's
  item stays on their list the whole time.
* Learning (Marc, Dec 19: "the system will learn what emails look like and the content coming in over time so it
  needs less and less human[s] to process them"): every email is keyed by who really wrote it (sender_key). When a
  new one comes in, Claude is shown how people handled that sender's last emails (what they typed, what ran) and
  suggests the same. Once a sender's emails have been handled TRUST_AFTER times, an owner or manager can press "Let
  Jimmy handle these on its own": from then on Jimmy runs its first suggestion itself when it's sure (every car
  found, nothing unmatched) and lists it under Jimmy handled; anything else still comes to a person. The page shows
  the share handled by Jimmy alone, which should grow.

Everything is in Jimmy's own database (table inbox_emails, files in the photo store under inbox/), so it works
in read-only mode; texts follow the normal rules (held in read-only). Every step is logged: inbox_filed,
inbox_read, inbox_planned, inbox_done, inbox_dismissed. Vendors never see this page.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import JSON, Column, DateTime, Integer, String, Table, Text, insert, select, update

from . import carstatus, costs, inboxdo, offlist
from . import templates as T
from .db import _row, metadata
from .models import Car, Person, Snapshot
from .util import fmt_date, fmt_time

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

NAME = "Inbox"  # the feature's name on the menu, lists and videos (Marc, Dec 19: "give it an appropriate name")
ROLE = "Mail Desk"  # the stored role key on People (shown as "Inbox", roles.LABEL)
GROUP = "Inbox"
NEW, WAITING, DONE, DISMISSED, AUTO = "new", "waiting", "done", "dismissed", "auto"
JOINED = "joined"  # part of another email's card (chain = that email's id, inboxchain.py)
OPEN = (NEW, WAITING)
MAX_TEXT = 20000
MAX_FILE = 15 * 1024 * 1024
DUE_WORDS = {"today": 0, "tomorrow": 1}

inbox_emails = Table(
    "inbox_emails",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("message_id", String(300), index=True),  # Postmark MessageID: a retry isn't filed twice
    Column("from_addr", String(300)),
    Column("from_name", String(200)),
    Column("sender", String(200)),  # our person's name, if on our lists
    Column("sender_kind", String(16)),  # team / vendor / unknown
    Column("subject", String(500)),
    Column("body", Text),  # the whole text, forwarded part included
    Column("files", JSON),  # [{"name", "ctype", "key", "size", "bill"}]
    Column("why", String(200)),  # why it's here: "unknown sender", "forwarded", "read-only", ...
    Column("status", String(16), index=True),  # new / done / dismissed / auto
    Column("reading", JSON),  # Claude's read: summary, original_from, urgent, cars, unmatched, suggestions
    Column("car_ids", JSON),  # the cars it's about (Jimmy's guess until a person checks it)
    Column("car_how", JSON),  # car id -> how it was matched
    Column("plan", JSON),  # a typed instruction turned into actions, waiting for "Do it"
    Column("prompt", Text),  # what the person typed
    Column("handled_by", String(200)),
    Column("handled_ts", DateTime(timezone=True)),
    Column("result", Text),  # what was done, in words
    Column("texted", Integer),  # urgent text sent to the checkers
    # hand-offs (Marc, Dec 19: "send it to someone as a to do to approve or assign or comment, or get their
    # feedback like tagging them ... it doesn't go away until it's totally resolved")
    Column("assigned", JSON),  # [{"name", "by", "on", "note", "answered"}]: people it was sent to
    Column("thread", JSON),  # [{"on", "by", "text"}]: comments on the email
    Column("asks", JSON),  # team ask ids made from it (Do it): it stays open while any is open
    # learning (Marc, Dec 19: "the system will learn what emails look like ... so it needs less and less human[s]
    # to process them")
    Column("sender_key", String(300), index=True),  # who really wrote it (a forward's original address)
    Column("done_acts", JSON),  # the actions people ran on it: next time Jimmy suggests the same
    # several messages about one thing share a card (Marc, Dec 26; inboxchain.py)
    Column("chain", Integer, index=True),  # the email whose card this one is on
    Column("refs", JSON),  # Message-IDs this email answers (In-Reply-To, References)
)
AUTO_KEY = "inbox:auto:"  # + sender key -> {"by", "on"}: Jimmy handles this sender's emails on its own
TRUST_AFTER = 2  # handled the same way this many times before "Let Jimmy handle these" is offered


# ---- storage ---------------------------------------------------------------------------------------
def _ins(j: "Jimmy", **vals: Any) -> int:
    vals.setdefault("ts", j.now())
    with j.db.engine.begin() as c:
        return c.execute(insert(inbox_emails).values(**vals)).inserted_primary_key[0]


def _upd(j: "Jimmy", eid: int, **vals: Any) -> None:
    with j.db.engine.begin() as c:
        c.execute(update(inbox_emails).where(inbox_emails.c.id == eid).values(**vals))


def rows(j: "Jimmy", status: str | list[str] | None = None, car_id: str | None = None, limit: int = 0) -> list[dict]:
    from . import speed
    key = ("inbox", status if isinstance(status, str) or status is None else tuple(status), car_id, limit)
    return speed.rows(key, lambda: _rows(j, status, car_id, limit))  # every person's list asks: once per page


def _rows(j: "Jimmy", status: str | list[str] | None = None, car_id: str | None = None, limit: int = 0) -> list[dict]:
    q = select(inbox_emails).order_by(inbox_emails.c.id.desc())
    if status:
        q = q.where(inbox_emails.c.status.in_([status] if isinstance(status, str) else status))
    if limit:
        q = q.limit(limit)
    with j.db.engine.connect() as c:
        out = [_row(r) for r in c.execute(q)]
    if car_id:
        out = [r for r in out if car_id in (r["car_ids"] or [])]
    return out


def get(j: "Jimmy", eid: int) -> dict | None:
    with j.db.engine.connect() as c:
        r = c.execute(select(inbox_emails).where(inbox_emails.c.id == eid)).first()
    return _row(r) if r else None


def by_message_id(j: "Jimmy", mid: str) -> dict | None:
    if not mid:
        return None
    with j.db.engine.connect() as c:
        r = c.execute(select(inbox_emails).where(inbox_emails.c.message_id == mid[:300])).first()
    return _row(r) if r else None


# ---- the email as it came in ------------------------------------------------------------------------
def from_postmark(data: dict) -> dict:
    """What we keep from Postmark's inbound JSON: the whole text (a forward's quoted part is the point,
    so not StrippedTextReply), the subject, who sent it and every attachment."""
    import base64
    text = data.get("TextBody") or ""
    if not text.strip() and data.get("HtmlBody"):
        text = html_to_text(data["HtmlBody"])
    files = []
    for a in data.get("Attachments", []) or []:
        try:
            blob = base64.b64decode(a.get("Content", "") or "")
        except Exception:  # noqa: BLE001
            continue
        files.append({"name": (a.get("Name") or "file")[:200], "ctype": (a.get("ContentType") or "")[:100],
                      "blob": blob})
    full = data.get("FromFull") or {}
    head = next((h.get("Value") for h in data.get("Headers") or [] if str(h.get("Name", "")).lower() == "message-id"), "")
    heads = {str(h.get("Name", "")).lower(): h.get("Value") for h in data.get("Headers") or []}
    return {"message_id": clean_id(str(head or data.get("MessageID") or "")),
            "from_addr": (full.get("Email") or data.get("From") or "")[:300],
            "from_name": (full.get("Name") or "")[:200],
            "subject": (data.get("Subject") or "")[:500], "text": text[:MAX_TEXT], "files": files,
            "html": data.get("HtmlBody") or "", "refs": refs_of(heads.get("in-reply-to"), heads.get("references"))}


def refs_of(*heads: Any) -> list[str]:
    """The Message-IDs in In-Reply-To and References, the nearest one first."""
    out: list[str] = []
    for h in heads:
        out += reversed([clean_id(x) for x in re.findall(r"<[^<>\s]+>", str(h or ""))])
    return list(dict.fromkeys(out))[:20]


def clean_id(mid: str) -> str:
    """The email's own Message-ID header: the same whether it came in live or from an old mailbox file."""
    return mid.strip().strip("<>").strip()[:300]


SEEN = "email:seen:"  # + a hash of the Message-ID: Jimmy got this email, whatever he did with it


def _seen_key(mid: str) -> str:
    return SEEN + hashlib.sha256(mid.encode()).hexdigest()[:40]


def seen(j: "Jimmy", mid: str) -> bool:
    return bool(mid) and bool(j.db.get(_seen_key(mid)))


def mark_seen(j: "Jimmy", mid: str) -> None:
    if mid:
        j.db.put(_seen_key(mid), j.now().isoformat())


def top_id(j: "Jimmy") -> int:
    with j.db.engine.connect() as c:
        return c.execute(select(inbox_emails.c.id).order_by(inbox_emails.c.id.desc()).limit(1)).scalar() or 0


RE_RE = re.compile(r"^\s*re\s*:", re.I)


def is_reply(subject: str) -> bool:
    return bool(RE_RE.match(subject or ""))


JIMMYS_RE = re.compile(r"^\s*(re\s*:\s*)+Glenside Auto Sales\s*$", re.I)  # every email Jimmy sends has this subject


def headline(r: dict) -> str:
    """The subject, unless it says nothing: a reply to one of Jimmy's own emails."""
    if JIMMYS_RE.match(r["subject"] or ""):
        who = (r["sender"] or r["from_name"] or r["from_addr"] or "").strip()
        return f"{who.split()[0]}'s reply to Jimmy" if who else "A reply to Jimmy"
    return r["subject"] or "(no subject)"


def first_line(text: str) -> str:
    return next((x.strip() for x in (text or "").splitlines() if x.strip()), "")


def html_to_text(h: str) -> str:
    h = re.sub(r"(?is)<(script|style).*?</\1>", "", h or "")
    h = re.sub(r"(?i)</t[dh]>", " ", h)  # table cells stay apart
    h = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", h)
    h = re.sub(r"<[^>]+>", "", h)
    from html import unescape
    return re.sub(r"\n{3,}", "\n\n", unescape(h)).strip()


FWD_RE = re.compile(r"^\s*(fwd?|fw)\s*:", re.I)


def looks_forwarded(subject: str, text: str) -> bool:
    """A team member forwarding someone else's email (the auction, a transporter ...)."""
    return bool(FWD_RE.match(subject or "") or re.search(
        r"-{2,}\s*forwarded message|begin forwarded message|^\s*from:.*\n(.*\n){0,3}\s*(sent|date):", text or "",
        re.I | re.M))


# ---- which cars ------------------------------------------------------------------------------------
VIN_RE = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b")


def match_cars(snap: Snapshot, text: str) -> dict[str, str]:
    """Cars named by VIN (full, or the last 6+ after "VIN"), or by stock number after "stock"/"stk"/"#".
    car id -> how. No guessing: a bare number could be a price or a zip code."""
    t = (text or "").upper()
    out: dict[str, str] = {}
    by_vin = {c.vin.strip().upper(): c for c in snap.cars if c.vin}
    for v in VIN_RE.findall(t):
        if v in by_vin:
            out.setdefault(by_vin[v].id, f"VIN {v} in the email")
    for m in re.finditer(r"\bVIN\W{0,3}([A-HJ-NPR-Z0-9]{6,8})\b", t):
        hits = [c for c in snap.cars if c.vin.upper().endswith(m.group(1))]
        if len(hits) == 1:
            out.setdefault(hits[0].id, f"VIN ending {m.group(1)} in the email")
    stocks = {c.stock.strip().upper(): c for c in snap.cars if c.stock}
    for m in re.finditer(r"(?:\bSTOCK|\bSTK|\bUNIT|#)\s*(?:NO\.?|NUMBER|#)?\s*:?\s*([A-Z0-9-]{3,12})\b", t):
        c = stocks.get(m.group(1))
        if c is not None:
            out.setdefault(c.id, f"stock {c.stock} in the email")
    # "20 Fusion 183567" (Kevin, Dec 22): a bare number counts only next to that car's own model
    tails: dict[str, list[Car]] = {}
    for c in snap.cars:
        for k in {c.stock.strip().upper(), c.vin.strip().upper()[-6:]}:
            if len(k) >= 5:
                tails.setdefault(k, []).append(c)
    for line in t.splitlines():
        for tok in re.findall(r"\b[A-Z0-9]{5,8}\b", line):
            hits = [c for c in tails.get(tok, []) if c.model.split()
                    and re.search(rf"\b{re.escape(c.model.split()[0].upper())}\b", line)]
            if len(hits) == 1:
                out.setdefault(hits[0].id, f"{hits[0].model} {tok} in the email")
    return out


def car_rows(snap: Snapshot) -> list[dict]:
    """Our cars, small, for Claude to match descriptions against."""
    return [{"stock": c.stock, "vin": c.vin[-8:], "car": " ".join(x for x in (c.year, c.make, c.model) if x),
             "color": c.color, "status": c.status, "at": c.current_location} for c in snap.cars if c.stock]


def team_rows(j: "Jimmy", snap: Snapshot) -> list[dict]:
    from . import roles
    return [{"name": p.name, "roles": sorted(roles.tags(j, p))} for p in snap.team if p.contact_status != "Inactive"]


# ---- learning ---------------------------------------------------------------------------------------
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def sender_key(email: dict, sender: Person | None) -> str:
    """Who really wrote it: for a teammate's forward, the first address in the quoted "From:" line;
    otherwise the sender's address."""
    text = email.get("text") or ""
    if sender is not None and sender.kind == "team":
        m = re.search(r"^\s*\**from:?\**\s*(.+)$", text, re.I | re.M)
        a = EMAIL_RE.search(m.group(1)) if m else None
        if a:
            return a.group(0).lower()[:300]
    return (email.get("from_addr") or "").strip().lower()[:300]


def history(j: "Jimmy", key: str, skip: int = 0, n: int = 5) -> list[dict]:
    """How people handled this sender's earlier emails, newest first."""
    if not key:
        return []
    with j.db.engine.connect() as c:
        rs = [_row(x) for x in c.execute(select(inbox_emails).where(inbox_emails.c.sender_key == key)
                                         .where(inbox_emails.c.status.in_([DONE, WAITING, DISMISSED]))
                                         .where(inbox_emails.c.id != skip).order_by(inbox_emails.c.id.desc()).limit(n))]
    return rs


def lessons(j: "Jimmy", rs: list[dict]) -> list[dict]:
    """Past emails as examples for Claude: what it said, and what the person did."""
    out = []
    for r in rs:
        out.append({"subject": r["subject"], "summary": (r["reading"] or {}).get("summary") or "",
                    "what_people_did": "set aside: not about our cars" if r["status"] == DISMISSED else (r["result"] or ""),
                    "their_instruction": r["prompt"] or "",
                    "actions": [{k: a.get(k) for k in ("kind", "to", "roles", "text", "due")} for a in r["done_acts"] or []]})
    return out


def rule(j: "Jimmy", key: str) -> dict | None:
    raw = j.db.get(AUTO_KEY + key) if key else None
    try:
        d = json.loads(raw) if raw else None
    except ValueError:
        return None
    return d if isinstance(d, dict) and d.get("on") else None


def can_trust(j: "Jimmy", p: Person | None) -> bool:
    """Owners and managers decide which senders Jimmy may handle on its own."""
    from . import roles
    return p is not None and p.kind == "team" and (p.role.lower() in ("owner", "manager", "admin")
                                                   or roles.has(j, p, "Manager") or roles.has(j, p, "Owner"))


def set_rule(j: "Jimmy", p: Person, key: str, on: bool) -> str:
    if not can_trust(j, p):
        return "Only owners and managers can let Jimmy handle emails on its own."
    if not key:
        return "Jimmy can't tell who this email is really from."
    j.db.put(AUTO_KEY + key, json.dumps({"on": on, "by": p.name, "at": j.now().isoformat()}))
    j.db.log("inbox_rule", person=p.name, actor=p.name, sender=key, on=on)
    return (f"From now on Jimmy handles emails from {key} on its own, the way you did, and lists them under "
            "Jimmy handled. Anything it isn't sure about still comes to a person." if on
            else f"Emails from {key} come to a person again.")


def auto_handle(j: "Jimmy", snap: Snapshot, eid: int) -> bool:
    """A sender an owner or manager trusted: Jimmy does what it suggests by itself, when it's sure (every car
    found, nothing unmatched, a suggestion to run). Otherwise a person checks it as usual."""
    r = get(j, eid)
    if r is None or r["status"] != NEW:
        return False
    ru = rule(j, r["sender_key"] or "")
    rd = r["reading"] or {}
    if ru is None or not rd.get("suggestions") or not r["car_ids"] or rd.get("unmatched") or rd.get("error"):
        return False
    who = snap.person(ru.get("by", ""))
    if who is None:
        return False
    cars = [c for c in (snap.car(i) for i in r["car_ids"]) if c is not None]
    if len(cars) != len(r["car_ids"]):  # a sold one: a person looks
        return False
    if inboxdo.status_of(rd["suggestions"][0]) or rd["suggestions"][0].get("kind") in ("run_date", "cost"):  # a car's status or run date, and money, are always a person's call
        return False
    acts = clean_actions(j, snap, rd["suggestions"][:1], cars)
    if not acts:
        return False
    run(j, snap, who, r, cars, acts, by_jimmy=True)
    _upd(j, eid, why=f"handled by Jimmy on its own ({ru.get('by')} let it)")
    j.db.log("inbox_auto", email_id=eid, sender=r["sender_key"], rule_by=ru.get("by"), actions=acts)
    return True


# ---- filing ----------------------------------------------------------------------------------------
def file(j: "Jimmy", snap: Snapshot, *, email: dict | None, from_addr: str, body: str, sender: Person | None,
         why: str, status: str = NEW, result: str = "", archive: bool = False,
         reading: dict | None = None, car_ids: list[str] | None = None) -> int | None:
    """Keep one incoming email (email = from_postmark(...); None when only the body is known). Returns its id,
    or None if this Message-ID is already here. archive: from an old mailbox file (inboximport.py): kept with its
    own date for a person, read later, and nothing is done or sent. reading: Jimmy already knows what it says
    (automail.py), so Claude isn't asked and nothing else is done with it."""
    email = email or {"message_id": "", "from_addr": from_addr, "from_name": "", "subject": "", "text": body,
                      "files": []}
    old = by_message_id(j, email.get("message_id", ""))
    if old is not None:
        if status == AUTO or old["status"] != AUTO:
            return None
        _upd(j, old["id"], status=NEW, why=why)  # Jimmy handled part of it but a person has to look
        return old["id"]
    now = j.now()
    files = []
    for f in email.get("files") or []:
        blob = f.get("blob") or b""
        if not blob or len(blob) > MAX_FILE:
            files.append({"name": f.get("name"), "ctype": f.get("ctype"), "key": "", "size": len(blob)})
            continue
        sha = hashlib.sha256(blob).hexdigest()
        ext = re.sub(r"[^a-z0-9]", "", (f.get("name") or "").rpartition(".")[2].lower())[:6] or "bin"
        key = f"inbox/{now.date().isoformat()}/{sha[:24]}.{ext}"
        try:
            j.photo_store.put(key, blob, f.get("ctype") or "application/octet-stream")
        except Exception as e:  # noqa: BLE001
            j.db.log("inbox_file_store_failed", error=repr(e)[:300], name=f.get("name"))
            key = ""
        files.append({"name": f.get("name"), "ctype": f.get("ctype"), "key": key, "size": len(blob)})
    text = (email.get("text") or body or "")[:MAX_TEXT]
    eid = _ins(j, ts=(email.get("ts") or now) if archive else now, message_id=email.get("message_id") or None,
               from_addr=(email.get("from_addr") or from_addr)[:300],
               from_name=email.get("from_name") or "", sender=sender.name if sender else None,
               sender_kind=sender.kind if sender else "unknown", subject=email.get("subject") or "", body=text,
               files=files, why=why, status=status, result=result or None, reading=reading,
               car_ids=car_ids or [], car_how={}, texted=0, refs=email.get("refs") or None,
               sender_key=sender_key(email, sender))
    j.db.log("inbox_filed", email_id=eid, from_addr=(email.get("from_addr") or from_addr)[:200],
             person=sender.name if sender else None, subject=(email.get("subject") or "")[:300], why=why,
             status=status, files=len(files))
    if archive or reading is not None:
        return eid
    read(j, snap, eid)
    if status == NEW:
        from . import arbmail  # an arbitration email Jimmy is sure about goes on Sales ARB / Purchase ARB itself
        try:
            done = arbmail.handle(j, snap, eid)
        except Exception as e:  # noqa: BLE001  never lose the email over it: a person still sees it
            j.db.log("arbmail_failed", email_id=eid, error=repr(e)[:300])
            done = False
        if done or not auto_handle(j, snap, eid):
            from . import inboxchain  # the same thing as an open card: on that card, not one of its own
            told = 0
            try:
                if inboxchain.on_new(j, snap, eid):
                    told = (get(j, get(j, eid)["chain"]) or {}).get("texted") or 0
            except Exception as e:  # noqa: BLE001  it keeps its own card
                j.db.log("inbox_chain_failed", email_id=eid, error=repr(e)[:300])
            if not done and not told:
                urgent_text(j, snap, eid)
    return eid


def read(j: "Jimmy", snap: Snapshot, eid: int) -> dict:
    """Claude's read (once), kept on the card."""
    r = get(j, eid)
    if r is None:
        return {}
    reading, ids, how = _read(j, snap, r)
    _upd(j, eid, reading=reading, car_ids=ids, car_how=how)
    j.db.log("inbox_read", email_id=eid, summary=(reading.get("summary") or "")[:300], cars=ids,
             urgent=bool(reading.get("urgent")), suggestions=len(reading["suggestions"]))
    return reading


def untouched(j: "Jimmy", r: dict | None) -> bool:
    """An open card nobody has worked on yet, with one message."""
    from . import inboxchain
    return r is not None and r["status"] == NEW and not r["done_acts"] and not r["plan"] and len(inboxchain.messages(j, r)) == 1


def reread(j: "Jimmy", snap: Snapshot, eid: int) -> str:
    """Read an open card and its pictures again (Marc, Dec 31). Only what Jimmy suggests changes: nothing is done or
    sent, and what else is known about the card stays. Returns what went wrong, or ""."""
    r = get(j, eid)
    if not untouched(j, r):
        return "Someone already worked on this one."
    reading, ids, how = _read(j, snap, r)
    now = get(j, eid)
    if not untouched(j, now):  # someone pressed something while Jimmy was reading
        return "Someone already worked on this one."
    if reading.get("error"):
        reread_failed(j, eid, str(reading.get("error_why") or ""))
        return "Jimmy couldn't read it again just now, so nothing changed. Try once more in a few minutes."
    if reading.get("files_unread"):  # only the words again: no better than what's there
        reread_failed(j, eid, reading["files_unread"])
        return "Jimmy couldn't open the pictures just now, so nothing changed. Try once more in a few minutes."
    if not any(x.get("kind") == "cost" for x in reading["suggestions"]):  # a cost the old-file scan filled in stays
        reading["suggestions"] += [x for x in (now["reading"] or {}).get("suggestions") or [] if x.get("kind") == "cost"]
    _upd(j, eid, reading={**(now["reading"] or {}), **reading, "error": None, "error_why": None, "reread_failed": None, "reread": True},
         car_ids=list(dict.fromkeys([*(now["car_ids"] or []), *ids])), car_how={**how, **(now["car_how"] or {})})
    j.db.log("inbox_reread", email_id=eid, cars=ids, suggestions=len(reading["suggestions"]))
    return ""


def reread_failed(j: "Jimmy", eid: int, why: str) -> None:
    """The card says so, instead of quietly showing the old read (Marc, Jan 1: "Im still seeing this in the inbox")."""
    r = get(j, eid)
    if r is not None:
        _upd(j, eid, reading={**(r["reading"] or {}), "reread_failed": {"on": j.now().isoformat(), "why": why[:300]}})


def _read(j: "Jimmy", snap: Snapshot, r: dict) -> tuple[dict, list[str], dict[str, str]]:
    """(the reading, car ids, how each was matched): Claude's read plus VIN/stock matches found without Claude."""
    eid = r["id"]
    hay = f"{r['subject']}\n{r['body']}"
    snap = offlist.own(j, snap, r["car_ids"] or [], [hay])  # sold cars and ones with no Status too (Marc, Dec 31)
    how = match_cars(snap, hay)
    reading: dict = {}
    fn = getattr(j.brain, "read_email", None)
    if fn is not None:
        from . import arbmail
        pics = arbmail.images_of(j, r)  # what the pictures and PDFs say, not only their names (Marc, Dec 29)

        def ask(**more: Any) -> dict:
            return fn(subject=r["subject"] or "", sender=r["from_name"] or r["from_addr"] or "",
                      sender_is=(f"{r['sender']} ({r['sender_kind']} on our lists)" if r["sender"] else
                                 "not on our lists"),
                      text=r["body"] or "", files=[f["name"] for f in r["files"] or []], cars=car_rows(snap),
                      team=team_rows(j, snap), today=j.today(),
                      past=lessons(j, history(j, r["sender_key"] or "", skip=eid)), **more) or {}
        try:
            try:
                reading = ask(images=pics) if pics else ask()
            except Exception as e:  # noqa: BLE001  a file Claude can't open: the words still count
                if not pics:
                    raise
                j.db.log("inbox_files_unread", email_id=eid, error=repr(e)[:300])
                reading = {**ask(), "files_unread": repr(e)[:300]}
        except Exception as e:  # noqa: BLE001  Claude down: a person reads it anyway
            j.db.log("inbox_read_failed", email_id=eid, error=repr(e)[:300])
            reading = {"summary": "", "error": "Jimmy couldn't read this one. Read it below.", "error_why": repr(e)[:300]}
        more = offlist.own(j, snap, texts=[*(reading.get("unmatched") or []), *(x for s in reading.get("suggestions") or []
                                                                               if isinstance(s, dict) for x in s.get("stocks") or [])])
        if len(more.cars) > len(snap.cars):  # numbers on a picture that are cars we sold: read once more, with them on the list
            snap = more
            how = match_cars(snap, hay)
            try:
                reading = ask(images=pics) if pics else ask()
            except Exception as e:  # noqa: BLE001  the first reading still counts
                j.db.log("inbox_read_failed", email_id=eid, error=repr(e)[:300])
    stocks = {c.stock.strip().upper(): c for c in snap.cars if c.stock}
    for m in reading.get("cars") or []:
        c = stocks.get(str(m.get("stock", "")).strip().upper())
        if c is not None:
            how.setdefault(c.id, (m.get("why") or "Jimmy's read")[:200])
    reading["suggestions"] = [s for s in (reading.get("suggestions") or []) if isinstance(s, dict)][:4]
    ids = [c.id for c in snap.cars if c.id in how]
    from . import inboxcost
    reading["suggestions"] = inboxcost.offers(j, snap, r, reading["suggestions"], ids)  # a check becomes a cost to confirm
    lost = [str(u) for u in reading.get("unmatched") or [] if offlist.NUMBER.search(str(u))]
    for s in reading["suggestions"]:
        if s.get("kind") == "cost" and lost:
            s["left_out"] = lost[:8]
    for i in _with_costs(snap, ids, reading["suggestions"]):
        if i not in ids:
            ids.append(i)
            how[i] = "on the cost Jimmy suggests"
    return reading, ids, how


def checkers(j: "Jimmy", snap: Snapshot) -> list[Person]:
    """Whoever has the Inbox role (Settings > People), else the escalation owner."""
    from . import roles
    ps = [p for p in snap.team if p.contact_status != "Inactive" and roles.has(j, p, ROLE)]
    if ps:
        return ps
    p = snap.person(j.cfg.escalation_owner) if j.cfg.escalation_owner else None
    return [p] if p is not None and p.kind == "team" else []


def urgent_text(j: "Jimmy", snap: Snapshot, eid: int) -> None:
    r = get(j, eid)
    if r is None or r["texted"] or not (r["reading"] or {}).get("urgent"):
        return
    rd = r["reading"]
    cars = [c for c in (snap.car(i) for i in r["car_ids"] or []) if c is not None]
    who = rd.get("original_from") or r["from_name"] or r["from_addr"]
    for p in checkers(j, snap):
        j._send(p, f"{T.SIGN}: URGENT email from {who}: {_short(rd.get('summary') or r['subject'], 160)} "
                   f"Check it on your list.", kind="inbox_urgent", cars=cars[:1])
    _upd(j, eid, texted=1)


# ---- checking it -----------------------------------------------------------------------------------
def _short(s: str, n: int = 140) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _say(j: "Jimmy", eid: int, by: str, text: str) -> None:
    r = get(j, eid)
    th = list((r or {}).get("thread") or [])
    th.append({"on": j.now().isoformat(), "by": by, "text": text[:2000]})
    _upd(j, eid, thread=th)


def assignees(r: dict, open_only: bool = False) -> list[dict]:
    return [a for a in (r.get("assigned") or []) if not open_only or not a.get("answered")]


def is_assigned(r: dict, name: str) -> bool:
    return any(a["name"] == name for a in r.get("assigned") or [])


def send_to(j: "Jimmy", snap: Snapshot, p: Person, r: dict, people: list[Person], note: str,
            say: bool = True) -> str:
    """Hand the email to people for a decision, approval or feedback. On their list until they answer;
    the email itself stays open until someone marks it resolved."""
    people = [x for x in people if x.name != p.name]
    if not people:
        return "Pick who to send it to (or type @name)."
    cur = list(r.get("assigned") or [])
    names = []
    for x in people:
        cur = [a for a in cur if a["name"] != x.name]
        cur.append({"name": x.name, "by": p.name, "on": j.now().isoformat(), "note": note[:1000], "answered": False})
        names.append(x.name)
        rd = r.get("reading") or {}
        j._send(x, f"{T.SIGN}: {p.name} needs you on an email ({_short(r['subject'] or 'no subject', 60)}): "
                   + (f"\"{_short(note, 160)}\" " if note else "") + _short(rd.get("summary") or "", 140)
                   + " It's on your list.", kind="inbox_sent",
                cars=[c for c in (snap.car(i) for i in r.get("car_ids") or []) if c is not None][:1])
    _upd(j, r["id"], assigned=cur, status=NEW if r["status"] not in OPEN else r["status"])
    if say:
        _say(j, r["id"], p.name, f"Sent to {', '.join(names)}" + (f": {note}" if note else ""))
    j.db.log("inbox_sent", email_id=r["id"], person=p.name, actor=p.name, to=names, note=note[:500])
    return f"Sent to {', '.join(n.split()[0] for n in names)}. It's on their list until they answer."


def comment(j: "Jimmy", snap: Snapshot, p: Person, r: dict, text: str) -> str:
    """A comment on the email. @names in it send it to them too (tagging). The person it was sent to
    answering clears it off their list."""
    from . import teamasks
    text = (text or "").strip()[:2000]
    if not text:
        return "Type a comment first."
    tagged, problems = teamasks.mentions(snap, text)
    if problems:
        return "Not posted: " + "; ".join(problems) + "."
    _say(j, r["id"], p.name, text)
    cur = list(r.get("assigned") or [])
    for a in cur:
        if a["name"] == p.name:
            a["answered"] = True
    _upd(j, r["id"], assigned=cur)
    j.db.log("inbox_comment", email_id=r["id"], person=p.name, actor=p.name, text=text[:500],
             tagged=[x.name for x in tagged])
    for a in cur:  # whoever sent it to this person hears the answer
        if a["name"] == p.name and a.get("by") and a["by"] != p.name:
            j._send(snap.person(a["by"]), f"{T.SIGN}: {p.name} answered on the email "
                    f"({_short(r['subject'] or 'no subject', 60)}): \"{_short(text, 200)}\"", kind="inbox_answer")
    if tagged:
        return send_to(j, snap, p, get(j, r["id"]), tagged, text, say=False)
    return "Comment added."


def open_asks(j: "Jimmy", r: dict) -> list[dict]:
    from . import teamasks
    ids = [int(x) for x in r.get("asks") or []]
    return teamasks.asks(j, ids=ids) if ids else []


def can_check(j: "Jimmy", p: Person | None) -> bool:
    from . import roles
    return p is not None and p.kind == "team" and (
        p.role.lower() in ("owner", "manager", "admin", "billing") or roles.has(j, p, "Billing")
        or roles.has(j, p, "Manager") or roles.has(j, p, ROLE))


def find_car(snap: Snapshot, key: str) -> Car | None:
    from .arbitration import find_car as fc
    return fc(snap, key)


def _cars_from_form(j: "Jimmy", snap: Snapshot, r: dict, form: dict[str, str]) -> tuple[list[Car], list[str]]:
    """The ticked cars plus any typed in "Add a car"; and what couldn't be found."""
    picked = [c for c in (snap.car(i) for i in r["car_ids"] or []) if c is not None and form.get(f"car_{c.id}")]
    missing = []
    for k in re.split(r"[\s,;]+", form.get("add_car", "") or ""):
        if not k:
            continue
        c = offlist.find(j, snap, k)
        if c is not None and snap.car(c.id) is None:
            snap.cars.append(c)  # act()'s own copy
        if c is None:
            missing.append(k)
        elif c not in picked:
            picked.append(c)
    return picked, missing


def _due(j: "Jimmy", s: Any) -> date:
    s = str(s or "").strip().lower()
    if s in DUE_WORDS:
        return j.today() + timedelta(days=DUE_WORDS[s])
    try:
        d = date.fromisoformat(s)
        return d if d >= j.today() else j.today()
    except ValueError:
        return j.today()


def _due_words(j: "Jimmy", s: Any) -> str:
    d = _due(j, s)
    return "today" if d == j.today() else fmt_date(d)


def people_for(j: "Jimmy", snap: Snapshot, names: list[str], role_names: list[str]) -> list[Person]:
    """Team members by name (first name works) and everyone with each role."""
    from . import roles
    team = [p for p in snap.team if p.contact_status != "Inactive"]
    out: list[Person] = []
    for n in names or []:
        n = str(n).strip().lower()
        hit = [p for p in team if p.name.lower() == n] or [p for p in team if p.name.lower().split()[0] == n]
        if len(hit) == 1 and hit[0] not in out:
            out.append(hit[0])
    for rn in role_names or []:
        rn = str(rn).strip()
        canon = next((r for r in roles.NAMES if r.lower() == rn.lower()),
                     roles.LEGACY.get(rn.lower().rstrip("s"), roles.LEGACY.get(rn.lower(), rn)))
        for p in team:
            if (roles.has(j, p, canon) or (canon == "Driver" and roles.tagged(p, "Driver"))) and p not in out:
                out.append(p)
    return out


def clean_actions(j: "Jimmy", snap: Snapshot, acts: list[dict], cars: list[Car], by: Person | None = None) -> list[dict]:
    """Only what Jimmy can do, with real people and our cars: [{"kind": "ask", "to": [names], "text", "due",
    "stocks"}] or [{"kind": "note", "text", "stocks"}] or [{"kind": "status", "status", "text", "stocks"}]. An ask to
    a role goes to one person who has it, unless it says "everyone" (a person typed "ask the drivers")."""
    out = []
    ours = {c.stock.upper(): c for c in snap.cars if c.stock}
    for a in acts or []:
        if not isinstance(a, dict):
            continue
        kind = a.get("kind") or "ask"
        stocks = [str(s).upper() for s in (a.get("stocks") or []) if str(s).upper() in ours] or [c.stock for c in cars]
        if kind == "cost":
            from . import inboxcost
            lost = [str(s) for s in a.get("stocks") or [] if str(s).upper() not in ours]
            a = {**inboxcost.tidy(j, snap, a, stocks, a.get("files") or []), **({"left_out": lost[:8]} if lost else {})}
            if by is not None and costs.can_edit_costs(j, by):
                out.append(a)
                continue
            a = inboxcost.as_ask(a)
            kind = "ask"
        if kind == "invoice":
            if by is not None and can_check(j, by):
                out.append({"kind": "invoice", "text": "Put it on Invoices", "stocks": stocks})
            continue
        text = _short(str(a.get("text") or ""), 600)
        if not text:
            continue
        if kind == "note":
            out.append({"kind": "note", "text": text, "stocks": stocks})
            continue
        want = inboxdo.status_of(a) if kind == "status" else ""
        if want and by is not None and carstatus.can_set(j, by):  # Jimmy does it himself
            stocks = [s for s in stocks if s in {c.stock.upper() for c in cars if not offlist.off(c)}]  # only cars the person ticked
            if stocks:
                out.append({"kind": "status", "status": want, "stocks": stocks,
                            "text": f"Mark {', '.join(stocks)} {carstatus.LABELS[want]}"})
            continue
        run = inboxdo.run_of(j, a)
        if run and by is not None and carstatus.can_set(j, by):  # Jimmy does it himself
            stocks = [s for s in stocks if s in {c.stock.upper() for c in cars if not offlist.off(c)}]
            if stocks:
                out.append({"kind": "run_date", "run_date": run.isoformat(), "stocks": stocks, "text": inboxdo.run_text(stocks, run)})
            continue
        if kind == "run_date":
            kind = "ask"
            ps = inboxdo.ranked(j, inboxdo.setters(j, snap), "Manager", by.name if by else "")[:1]
            text += " Change Target Run Date on the car's page."
        elif kind == "status":
            kind, a = "ask", {**a, "to_people": [], "to_roles": []}
            ps = inboxdo.ranked(j, inboxdo.setters(j, snap), "Manager", by.name if by else "")[:1]
            text += " Use Status at the top of the car's page."
        else:
            me = by.name if by is not None else ""
            ps = people_for(j, snap, a.get("to_people") or a.get("to") or [], [])
            if a.get("everyone"):
                ps += [x for x in people_for(j, snap, [], a.get("to_roles") or []) if x not in ps]
            elif by is None:  # Jimmy on his own (auto_handle): one person
                ps = inboxdo.choices(j, snap, a)[:1]
            else:
                for rn in a.get("to_roles") or []:
                    ps += [x for x in inboxdo.ranked(j, people_for(j, snap, [], [rn]), str(rn), me)[:1] if x not in ps]
        if not ps:
            continue
        if kind == "assign":  # hand the email itself to them: approve, decide, give feedback
            out.append({"kind": "assign", "to": [p.name for p in ps], "text": text, "stocks": stocks})
            continue
        out.append({"kind": "ask", "to": [p.name for p in ps], "text": text,
                    "due": _due(j, a.get("due") or "today").isoformat(), "stocks": stocks,
                    "roles": [str(x) for x in a.get("to_roles") or []]})
    return out


def describe(j: "Jimmy", a: dict) -> str:
    cars = f" ({', '.join(a['stocks'])})" if a.get("stocks") else ""
    if a["kind"] == "note":
        return f"Note on the car{'s' if len(a.get('stocks') or []) != 1 else ''}{cars}: \"{a['text']}\""
    if a["kind"] == "invoice":
        return "Put the attached papers on Office > Invoices"
    if a["kind"] == "cost":
        from . import inboxcost
        return inboxcost.words(a)
    if a["kind"] in ("status", "run_date"):
        return f"Jimmy does this himself: {a['text'][:1].lower() + a['text'][1:]}, in Jimmy and Kintone"
    if a["kind"] == "assign":
        return f"Send this email to {', '.join(a['to'])}: \"{a['text']}\" (on their list until they answer)"
    due = date.fromisoformat(a["due"])
    when = "today" if due == j.today() else fmt_date(due)
    return f"Ask {', '.join(a['to'])}, due {when}{cars}: \"{a['text']}\" (top of their list, one text)"


def plan(j: "Jimmy", snap: Snapshot, p: Person, r: dict, prompt: str, cars: list[Car]) -> tuple[list[dict], str]:
    """A typed instruction -> the actions Jimmy would take, for a person to confirm."""
    fn = getattr(j.brain, "plan_email", None)
    if fn is None:
        return [], "Jimmy can't read instructions right now."
    try:
        from . import inboxchain
        ms = inboxchain.messages(j, r)[-6:]  # every message on the card, the newest ones when it's long
        text = r["body"] or "" if len(ms) == 1 else "\n\n".join(
            f"--- {m['sender'] or m['from_name'] or m['from_addr']}: {m['subject'] or ''}\n{(m['body'] or '')[:950]}" for m in ms)
        from . import inboxcost
        names = [f.get("name") or "" for f in inboxcost.files(j, r)]
        from . import arbmail
        pics = [x for m in ms for x in arbmail.images_of(j, m)][:4]  # the cars may only be on a photo of a list (Marc, Dec 31)
        got = fn(files=names, images=pics, every=car_rows(snap), instruction=prompt, by=p.name, subject=r["subject"] or "", text=text,
                 summary=(r["reading"] or {}).get("summary") or "",
                 cars=[{"stock": c.stock, "car": c.label} for c in cars], team=team_rows(j, snap),
                 today=j.today()) or {}
    except Exception as e:  # noqa: BLE001
        j.db.log("inbox_plan_failed", email_id=r["id"], error=repr(e)[:300])
        return [], "Jimmy couldn't read that just now. Try again, or tick a suggestion."
    snap.cars = offlist.own(j, snap, texts=[s for a in got.get("actions") or [] if isinstance(a, dict) for s in a.get("stocks") or []]).cars
    acts = clean_actions(j, snap, [{**a, "files": names} for a in got.get("actions") or [] if isinstance(a, dict)], cars, by=p)
    return acts, str(got.get("question") or "")


def _note(j: "Jimmy", author: Person, car: Car, text: str) -> None:
    from . import teamasks
    cid = teamasks._ins(j, teamasks.comments, car_id=car.id, author=author.name, body=text[:teamasks.MAX_LEN])
    j.db.log("comment_posted", car_id=car.id, person=author.name, actor=author.name, comment_id=cid, body=text,
             mentions=[], source="inbox")


def _ask_text(cars: list[Car], text: str) -> str:
    return text + (f" Cars: {', '.join(c.stock for c in cars)}." if len(cars) > 1 else "")


def _ask(j: "Jimmy", snap: Snapshot, author: Person, to: Person, cars: list[Car], text: str, due: date) -> int:
    """A team ask (teamasks.py): top of their list under "Someone needs you", one text."""
    from . import teamasks
    car = cars[0] if len(cars) == 1 else None
    body = _ask_text(cars, text)
    cid = teamasks._ins(j, teamasks.comments, car_id=car.id if car else None, author=author.name, body=body)
    aid = teamasks._ins(j, teamasks.team_asks, comment_id=cid, car_id=car.id if car else None,
                        from_person=author.name, to_person=to.name, text=body, due=due.isoformat(), status="open")
    j.db.log("team_ask_created", car_id=car.id if car else None, person=to.name, actor=author.name, ask_id=aid,
             comment_id=cid, due=due.isoformat(), text=body, source="inbox")
    about = f" about {car.label}" if car else (f" about {len(cars)} cars" if cars else "")
    when = "today" if due == j.today() else fmt_date(due)
    j._send(to, f"{T.SIGN}: {author.name} needs you{about}, due {when}: \"{_short(body)}\"", kind="team_ask",
            cars=cars[:1])
    return aid


def run(j: "Jimmy", snap: Snapshot, p: Person, r: dict, cars: list[Car], acts: list[dict], by_jimmy: bool = False) -> str:
    """File the email to its cars (a note on each) and do the actions. Done, or In progress (WAITING) while
    an ask from it or a person it was sent to hasn't answered: it stays until someone marks it resolved."""
    rd = r["reading"] or {}
    who = rd.get("original_from") or r["from_name"] or r["from_addr"] or "?"
    gist = _short(rd.get("summary") or r["subject"] or r["body"] or "", 220)
    for c in cars:
        _note(j, p, c, f"Email from {who.replace('@', ' at ')}" + (f" ({_short(r['subject'], 80)})" if r["subject"] else "")
              + f": {gist.replace('@', ' at ')} [{NAME} #{r['id']}]")
    done = []
    ask_ids = list(r.get("asks") or [])
    ours = {c.stock.upper(): c for c in snap.cars if c.stock}
    for a in acts:
        acars = [ours[s] for s in a.get("stocks") or [] if s in ours]
        if a["kind"] in ("status", "run_date", "cost", "invoice"):  # done already, before anything else ran (do)
            done.append(a["done"])
            continue
        if a["kind"] == "assign":
            ps = [x for x in (snap.person(n) for n in a["to"]) if x is not None]
            send_to(j, snap, p, get(j, r["id"]), ps, a["text"])
            done.append(f"sent to {', '.join(x.name.split()[0] for x in ps if x.name != p.name)}")
            continue
        if a["kind"] == "note":
            for c in acars:
                _note(j, p, c, a["text"].replace("@", " at "))
            done.append(f"note on {len(acars)} car{'s' if len(acars) != 1 else ''}")
            continue
        due = date.fromisoformat(a["due"])
        sent = []
        waiting_for = {x["to_person"] for x in open_asks(j, {"asks": ask_ids}) if x["status"] == "open"
                       and x["text"] in (a["text"], _ask_text(acars, a["text"]))}
        for n in a["to"]:
            to = snap.person(n)
            if to is None or to.name in waiting_for:  # never asked the same thing twice
                continue
            if to.name == p.name:  # "put it on our list": on your own list too
                from . import teamasks
                ask_ids.append(teamasks._ins(j, teamasks.team_asks, comment_id=None,
                                             car_id=acars[0].id if len(acars) == 1 else None, from_person=p.name,
                                             to_person=p.name, text=a["text"], due=due.isoformat(), status="open"))
                sent.append(p.name.split()[0])
                continue
            ask_ids.append(_ask(j, snap, p, to, acars, a["text"], due))
            sent.append(to.name.split()[0])
        if sent:
            done.append(f"asked {', '.join(sent)}")
        elif waiting_for:
            done.append(f"already asked {', '.join(sorted(n.split()[0] for n in waiting_for))}")
    words = (f"Filed to {', '.join(c.stock for c in cars)}" if cars else "Checked (no car)") + \
        (". " + "; ".join(done)[:1].upper() + "; ".join(done)[1:] if done else "") + "."
    now = get(j, r["id"])
    waiting = bool(ask_ids) or bool(assignees(now, open_only=True))
    _upd(j, r["id"], status=(AUTO if by_jimmy and not waiting else WAITING if waiting else DONE),
         handled_by="Jimmy" if by_jimmy else p.name, handled_ts=j.now(), result=words, plan=None,
         car_ids=[c.id for c in cars], asks=ask_ids, done_acts=list(r.get("done_acts") or []) + acts)
    _say(j, r["id"], "Jimmy" if by_jimmy else p.name, words)
    j.db.log("inbox_done", email_id=r["id"], person=p.name, actor=p.name, cars=[c.id for c in cars],
             actions=acts, result=words, waiting=waiting)
    return words + (" It stays open until everyone answers and someone marks it resolved." if waiting else "")


def do(j: "Jimmy", snap: Snapshot, p: Person, r: dict, cars: list[Car], acts: list[dict]) -> str:
    """What a person confirmed: car statuses and run dates first (inboxdo.py, textrun.py). If one can't be saved nothing else runs, so pressing
    Do it again is safe."""
    for a in acts:
        if a["kind"] == "status":
            ok, a["done"] = inboxdo.apply(j, snap, p, a)
            if not ok:
                return a["done"][:1].upper() + a["done"][1:]
            a.pop("cars")  # what was typed (the amount) is on the car now, not on the email
        elif a["kind"] == "run_date":
            from . import textrun
            mine = [c for c in snap.cars if (c.stock or "").upper() in {s.upper() for s in a["stocks"]}]
            ok, said = textrun.put_on(j, snap, mine, date.fromisoformat(a["run_date"]), p.name,
                                      f"from the {NAME}, card {r['id']}")
            if not ok:
                return said
            a["done"] = said.rstrip(".")
        elif a["kind"] == "invoice":
            a["done"] = to_bills(j, snap, p, r).split(" See Office")[0].rstrip(".")
        elif a["kind"] == "cost":
            from . import inboxcost
            ok, a["done"] = inboxcost.apply(j, snap, p, r, a)
            if not ok:
                return a["done"]
            for k in ("amount", "label"):  # it's on the Costs page now, not on the email
                a.pop(k, None)
            a["text"] = a["done"]
    return run(j, snap, p, r, cars, acts)


def act(j: "Jimmy", snap: Snapshot, p: Person, form: dict[str, str]) -> str:
    eid = int(form["id"]) if str(form.get("id", "")).isdigit() else 0
    r = get(j, eid)
    if r is None or p is None or not (can_check(j, p) or is_assigned(r, p.name)):
        return f"Only owners, managers, Billing, whoever has the {NAME} role and people it was sent to can work on emails."
    from . import inboxchain, teamasks
    snap = offlist.own(j, snap, r["car_ids"] or [], [form.get("prompt", "")])
    what = form.get("action", "")
    if what == "split":
        return inboxchain.split(j, p, r) if can_check(j, p) else "Only the people who check the Inbox can split a card."
    if r["status"] == JOINED and not what.startswith("arb_"):  # a page opened before it was joined
        return "Nothing done yet. This message is on another card now: work on it there."
    if what == "reopen":
        _upd(j, eid, status=NEW, plan=None,  # its suggestions can be used again
             done_acts=[{k: v for k, v in a.items() if k != "s"} for a in r["done_acts"] or []])
        j.db.log("inbox_reopened", email_id=eid, person=p.name, actor=p.name)
        return "Back on the list."
    if what in ("trust", "untrust"):
        return set_rule(j, p, r["sender_key"] or "", what == "trust")
    if what in ("arb_ok", "arb_undo"):  # Jimmy put it on Sales ARB / Purchase ARB: a person checks it (arbmail.py)
        if r["status"] in (DONE, DISMISSED):
            return f"Already {'done' if r['status'] == DONE else 'set aside'} by {r['handled_by'] or '?'}."
        from . import arbmail
        if ((r["reading"] or {}).get("arb_done") or {}).get("checked_by"):
            return "Already checked."
        return arbmail.check(j, p, r) if what == "arb_ok" else arbmail.undo(j, p, r)
    if what in ("arb_sale", "arb_purchase"):  # "Put it on Sales ARB / Purchase ARB" (arbmail.py)
        if r["status"] in (DONE, DISMISSED):
            return f"Already {'done' if r['status'] == DONE else 'set aside'} by {r['handled_by'] or '?'}."
        from . import arbmail
        return arbmail.by_hand(j, snap, p, r, "sale" if what == "arb_sale" else "purchase", form.get("arb_car", ""))
    if r["status"] in (DONE, DISMISSED):
        return f"Already {'done' if r['status'] == DONE else 'set aside'} by {r['handled_by'] or '?'}."
    if what == "comment":
        return comment(j, snap, p, r, form.get("comment", ""))
    if what == "combine":
        return (inboxchain.combine(j, p, r, form.get("with", "")) if can_check(j, p) else
                "Only the people who check the Inbox can combine cards.")
    if what == "send":
        who = snap.person(form.get("to", "")) if form.get("to") else None
        tagged, problems = teamasks.mentions(snap, form.get("note", ""))
        if problems:
            return "Not sent: " + "; ".join(problems) + "."
        return send_to(j, snap, p, r, ([who] if who is not None and who.kind == "team" else []) + tagged,
                       (form.get("note") or "").strip())
    if what == "resolve":
        note = (form.get("note") or "").strip()
        if note:
            _say(j, eid, p.name, note)
        _upd(j, eid, status=DONE, handled_by=p.name, handled_ts=j.now(),
             result=((r["result"] or "") + " " if r["result"] and r["status"] == WAITING else "") + "Resolved."
             + (f" {note}" if note else ""), plan=None)
        off = teamasks.withdraw(j, r.get("asks") or [], p.name)
        j.db.log("inbox_resolved", email_id=eid, person=p.name, actor=p.name, note=note[:500], withdrawn=len(off))
        who = list(dict.fromkeys(teamasks.first(a["to_person"]) for a in off))
        return "Marked resolved." + (f" Taken off {', '.join(who)}'s list{'s' if len(who) > 1 else ''}, no text sent." if off else "")
    if what == "dismiss":
        _upd(j, eid, status=DISMISSED, handled_by=p.name, handled_ts=j.now(), result="Not about our cars.", plan=None)
        j.db.log("inbox_dismissed", email_id=eid, person=p.name, actor=p.name)
        return "Set aside: not about our cars."
    if what == "bill":
        return to_bills(j, snap, p, r)
    cars, missing = _cars_from_form(j, snap, r, form)
    if missing:
        return f"No car with stock or VIN {', '.join(missing)}. Nothing done."
    if what == "cancel":
        _upd(j, eid, plan=None)
        return "Plan cleared."
    if what == "confirm":
        if not r["plan"]:
            return "Already done."  # pressed twice
        acts = []
        for i, a in enumerate(r["plan"]):
            if not form.get(f"p{i}"):
                continue
            if a["kind"] == "status":
                mine = inboxdo.cars_of(snap, a, cars)
                if not mine or not carstatus.can_set(j, p):
                    return "Nothing done yet. " + ("Only owners and managers can change a car's status." if mine else
                                                   "Tick the car to change.")
                a = {**inboxdo.from_form(form, f"p{i}", a["status"], mine), **({"s": a["s"]} if "s" in a else {})}
                why = inboxdo.missing(a)
                if why:
                    return why
            if a["kind"] == "cost":
                from . import inboxcost
                if not costs.can_edit_costs(j, p):
                    return "Nothing done yet. Only owners, managers and Billing can add a cost."
                a = inboxcost.from_form(form, f"p{i}", a, cars, r["car_ids"] or [])
                why = inboxcost.missing(j, snap, r, a)
                if why:
                    return why
            if a["kind"] == "run_date":
                mine = [c.stock for c in inboxdo.cars_of(snap, a, cars)]
                if not mine or not carstatus.can_set(j, p):
                    return "Nothing done yet. " + ("Only owners and managers can change a car's run date." if mine else
                                                   "Tick the car to change.")
                a = {**a, "stocks": mine}
            acts.append(a)
        if any(a.get("resplit") for a in acts):
            return _resplit(j, eid, acts, cars)
        return do(j, snap, p, r, cars, acts)
    if what == "file":
        return run(j, snap, p, r, cars, [])
    if what == "do":
        prompt = (form.get("prompt") or "").strip()[:2000]
        ticked, why, again = inboxdo.picked(j, snap, p, r, form, cars)
        if why:
            if prompt:
                _upd(j, eid, prompt=prompt)  # still in the box
            return why
        if prompt:
            acts, question = plan(j, snap, p, r, prompt, cars)
            if ticked:  # they go in the plan too, where a status is filled in again
                acts = ticked + acts
            _upd(j, eid, plan=acts, prompt=prompt, car_ids=_with_costs(snap, [c.id for c in cars] or r["car_ids"] or [], acts))
            j.db.log("inbox_planned", email_id=eid, person=p.name, actor=p.name, prompt=prompt, actions=acts,
                     question=question or None)
            if not acts:
                return question or "Jimmy didn't find anything to do in that. Say who to ask, like \"ask the drivers\"."
            return "Check what Jimmy will do, then press Do it." + (f" {question}" if question else "")
        if again:
            return "Already done: " + (r["result"] or "that suggestion ran before.")
        if not ticked:
            return "Tick a suggestion or type what Jimmy should do (or press Just file it)."
        if any(a.get("resplit") for a in ticked):
            return _resplit(j, eid, ticked, cars)
        return do(j, snap, p, r, cars, ticked)
    if what == "reread":
        return reread(j, snap, eid) or "Jimmy read it again, the pictures too."
    return "Nothing changed."


def _with_costs(snap: Snapshot, ids: list[str], acts: list[dict]) -> list[str]:
    """The card's cars, with the ones a cost names (read off a picture): a cost only goes on cars a person can see ticked."""
    ours = {c.stock: c.id for c in snap.cars if c.stock}
    return list(dict.fromkeys([*ids, *(ours[s] for a in acts if a.get("kind") == "cost" for s in a.get("stocks") or [] if s in ours)]))


def _resplit(j: "Jimmy", eid: int, acts: list[dict], cars: list[Car]) -> str:
    """The ticked cars aren't the ones Jimmy had: the new split is shown first."""
    _upd(j, eid, plan=[{k: v for k, v in a.items() if k != "resplit"} for a in acts], car_ids=[c.id for c in cars])
    return "Nothing done yet. Check how the amount is split across the cars, then press Do it."


def _papers(r: dict) -> list[dict]:
    return [f for f in r["files"] or [] if f.get("key") and
            ((f.get("ctype") or "").startswith("image/") or f.get("ctype") == "application/pdf"
             or re.search(r"\.(pdf|jpe?g|png|heic)$", f.get("name") or "", re.I))]


def to_bills(j: "Jimmy", snap: Snapshot, p: Person, r: dict) -> str:
    """A person says the attachment is a bill: on to Office > Invoices, which never files a paper twice."""
    from . import bills, imagefix
    said = []
    from . import inboxchain
    for f in [f for m in inboxchain.messages(j, r) for f in _papers(m)]:
        blob, ctype = imagefix.fix(j.photo_store.get(f["key"]), f.get("ctype") or "", f.get("name") or "")
        if re.search(r"\.pdf$", f.get("name") or "", re.I):
            ctype = "application/pdf"  # some mail programs send a PDF as application/octet-stream
        res = bills.ingest(j, snap, source="email", blob=blob, ctype=ctype, sender=snap.person(p.name), by=p.name,
                           from_addr=r["from_addr"] or "", message=f"{r['subject'] or ''}\n{r['body'] or ''}"[:2000])
        said.append(res["reply"][:1].upper() + res["reply"][1:])
    if not said:
        return "There's no photo or PDF on this one."
    _say(j, r["id"], p.name, "Sent the attachment to Invoices.")
    j.db.log("inbox_to_bills", email_id=r["id"], person=p.name, actor=p.name, papers=len(said))
    return " ".join(said) + " See Office > Invoices. Press Resolved here when the email is done."


# ---- to-do items -----------------------------------------------------------------------------------
def waiting_on(j: "Jimmy", r: dict) -> list[str]:
    """Who still has to answer: people it was sent to, and open asks made from it."""
    names = [a["name"] for a in assignees(r, open_only=True)]
    names += [a["to_person"] for a in open_asks(j, r) if a["status"] == "open"]
    return list(dict.fromkeys(names))


def tasks(j: "Jimmy", snap: Snapshot, p: Person) -> list:
    """Whoever checks emails: one item per open email until it's resolved (urgent while new, or once everyone
    has answered). Someone it was sent to: an item until they answer."""
    from . import inboxchain, todo
    if p.kind != "team":
        return []
    checker = p.name in {x.name for x in checkers(j, snap)}
    code = todo.code(j.cfg, p.name, j.db)
    out = []
    for r in rows(j, status=list(OPEN)):
        rd = r["reading"] or {}
        cars = [c for c in (snap.car(i) for i in r["car_ids"] or []) if c is not None]
        who = rd.get("original_from") or r["from_name"] or r["from_addr"] or "?"
        about = (f" Cars: {', '.join(c.stock for c in cars)}." if cars else " Jimmy didn't find one of our cars in it.")
        mine = next((a for a in assignees(r, open_only=True) if a["name"] == p.name), None)
        href = f"/t/{code}/emails#e{r['id']}"
        if mine is not None:  # sent to this person: approve, decide or give feedback
            out.append(todo.Task(f"inbox:{r['id']}", GROUP, f"{mine['by']} needs you on an email: "
                                 + _short(headline(r), 60),
                                 (f"\"{_short(mine['note'], 200)}\" " if mine.get("note") else "")
                                 + (rd.get("summary") or "") + about, [("open", "Open it and answer")], href=href,
                                 urgent=True))
            continue
        if not checker:
            continue
        wait = waiting_on(j, r)
        ms = inboxchain.messages(j, r)
        if inboxchain.is_new(j, r, ms):
            last = ms[-1]
            title, urgent = "New message on: " + _short(headline(r), 70), True
            detail = (f"From {last['sender'] or last['from_name'] or last['from_addr'] or '?'}, {fmt_time(j.cfg, last['ts'])}. "
                      + inboxchain.own_summary(last) + about + (f" Still waiting on {', '.join(n.split()[0] for n in wait)}." if wait else ""))
        elif r["status"] == NEW and not wait:
            title, urgent = "Check email: " + _short(headline(r), 80), bool(rd.get("urgent"))
            detail = (f"{len(ms)} messages. " if len(ms) > 1 else f"From {who}, {fmt_time(j.cfg, r['ts'])}. ") + (rd.get("summary") or r["subject"] or "") + about
        elif wait:
            title, urgent = "Waiting on " + ", ".join(n.split()[0] for n in wait) + ": " + _short(headline(r), 60), False
            detail = (rd.get("summary") or r["subject"] or "") + about + " Mark it resolved once it's sorted."
        else:
            title, urgent = "Everyone answered: resolve email " + _short(headline(r), 60), True
            detail = (r["result"] or "") + " Read the answers and mark it resolved (or send it on)."
        out.append(todo.Task(f"inbox:{r['id']}", GROUP, title, detail, [("open", "Open it")], href=href,
                             urgent=urgent))
    return out


# ---- pages -----------------------------------------------------------------------------------------
CSS = (".ib .arbq{background:#fff7e6;border:1px solid #f0d9a8;border-radius:6px;padding:8px 10px;margin:6px 0;"
       "font-size:14px}.ib .arbq.done{background:#eef7ee;border-color:#bfdcbf}"
       # one card per email, a gray header on each and the page showing between them (Rob, Dec 26: "I'm having a hard
       # time deciphering where one card starts and where a card ends")
       ".ib .em{background:#fff;border:1px solid #d5d9e0;border-radius:14px;overflow:hidden;margin:0 0 28px;"
       "box-shadow:0 1px 3px rgba(16,24,40,.08);scroll-margin-top:64px}.ib .em .bd{padding:12px 16px 16px}"
       ".ib .em .hd{padding:12px 16px;background:#e9ecf0;border-bottom:1px solid #d5d9e0}"
       ".ib .sech{margin:26px 0 4px;font-size:19px}.ib .secp{margin:0 0 12px;font-size:14px}.ib details>.em:first-of-type{margin-top:14px}"
       ".ib .old:has(>details[open]){background:#f3f4f6}"
       ".ib .hd{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}.ib .sub{font-weight:700;font-size:17px}"
       ".ib .hd .cs{font-size:14px;font-weight:600;margin-top:4px}"
       ".ib .ch{list-style:none;margin:10px 0;padding:0 0 0 14px;border-left:3px solid #d5d9e0}.ib .ch>li{margin:0 0 12px;scroll-margin-top:64px}"
       ".ib .ch .n{font-size:14px;font-weight:700}.ib .ch .n small{font-weight:400}.ib .ch .s{margin:2px 0 4px;font-size:15px}"
       ".ib .ch details summary{font-size:14px}.ib .old1{margin:0 0 12px}.ib .cmb{margin-top:8px;font-size:14px}"
       ".ib .turn{margin:0 0 8px;padding:8px 10px;border-radius:8px;background:#f3f5f8;font-size:14px}"
       ".ib .turn.me{background:#fff3e0;border:1px solid #f0c98d}"
       ".ib .sum{margin:6px 0;font-size:15px}.ib .cars label{display:inline-flex;gap:4px;align-items:center;margin:2px 10px 2px 0;"
       "background:#f3f5f8;border-radius:14px;padding:3px 10px;font-size:14px}.ib .cars small{color:#666}"
       ".ib textarea,.ib input[type=text]{font:inherit;padding:8px;border:1px solid #ccc;border-radius:6px;box-sizing:border-box}"
       ".ib textarea{width:100%}.ib .sug label{display:block;margin:4px 0;font-size:14px}"
       ".ib pre{white-space:pre-wrap;font:13px/1.4 inherit;background:#fafafa;border:1px solid #eee;border-radius:6px;padding:8px;"
       "max-height:420px;overflow:auto}.ib .btns{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}"
       ".ib button.sec{background:#fff;color:#2b2f36;border:1px solid #c9cdd3}.ib .plan{background:#fff8e1;border:1px solid #f3d27a;"
       "border-radius:8px;padding:8px 10px;margin:8px 0}.ib .res{color:#1b5e20}.ib .tot{display:flex;gap:18px;flex-wrap:wrap}"
       ".ib .tot b{font-size:22px;display:block}.ib .th{margin:6px 0;padding-left:18px;font-size:14px}"
       ".ib .wt{margin:4px 0;color:#8a4b00}.ib .hint{font-size:13px;color:#555;margin:6px 0;background:#f3f5f8;border-radius:6px;padding:6px 8px}"
       ".ib .talk{border-top:1px dashed #ddd;margin-top:10px;padding-top:8px}.ib .row{display:flex;gap:6px;flex-wrap:wrap;margin:4px 0}"
       ".ib .row input[type=text]{flex:1;min-width:200px}.ib .row select{font:inherit;padding:7px;border:1px solid #ccc;border-radius:6px}"
       ".ib button.ok{border-color:#2e7d32;color:#1b5e20}.ib .learn{font-size:13px;background:#e8f5e9;border-radius:6px;"
       "padding:6px 8px;margin:6px 0}")


def _file_links(r: dict, file_url: Any) -> str:
    fs = r["files"] or []
    if not fs:
        return ""
    out = []
    for i, f in enumerate(fs):
        nm = escape(f.get("name") or "file")
        out.append(f"<a href='{escape(file_url(r, i), quote=True)}' target=_blank>{nm}</a>" if f.get("key")
                   else f"{nm} <small class=muted>(too big to keep)</small>")
    return "<p style='margin:6px 0;font-size:14px'>Attached: " + " · ".join(out) + "</p>"


def _thread_html(j: "Jimmy", r: dict) -> str:
    from . import teamasks
    items = []
    for t in r.get("thread") or []:
        try:
            on = fmt_time(j.cfg, datetime.fromisoformat(t["on"]))
        except Exception:  # noqa: BLE001
            on = ""
        items.append(f"<li><span class=muted>{escape(on)} <b>{escape(t.get('by', ''))}</b>:</span> {escape(t.get('text', ''))}</li>")
    for a in open_asks(j, r):
        st = (f"<span class='tag ok'>answered</span> \"{escape(_short(a['answer'] or 'Done.', 200))}\"" if a["status"] == "done"
              else "<span class=tag>cancelled</span>" if a["status"] == teamasks.WITHDRAWN
              else f"<span class='tag warn'>waiting</span> due {escape(fmt_date(a['due_date']) if a.get('due_date') else '')}")
        items.append(f"<li><b>{escape(a['to_person'])}</b> was asked: \"{escape(_short(a['text'], 160))}\" {st}</li>")
    return f"<ul class=th>{''.join(items)}</ul>" if items else ""


def learned_html(j: "Jimmy", r: dict, post_to: str, hidden: str, viewer: Person | None) -> str:
    """What Jimmy learned from this sender's earlier emails, and the switch to let it handle them alone."""
    key = r["sender_key"] or ""
    past = history(j, key, skip=r["id"])
    ru = rule(j, key)
    if not past and ru is None:
        return ""
    last = past[0] if past else None
    txt = (f"Jimmy has learned from <b>{len(past)}</b> earlier email{'s' if len(past) != 1 else ''} from "
           f"{escape(key)}." + (f" Last time: {escape(_short(last['result'] or 'set aside', 160))}" if last else ""))
    btn = ""
    idf = f"{hidden}<input type=hidden name=id value={r['id']}>"
    if ru is not None:
        txt += f" <b>Jimmy handles these on its own</b> (turned on by {escape(ru.get('by', '?'))})."
        if can_trust(j, viewer):
            btn = (f"<form method=post action='{post_to}' style='display:inline'>{idf}"
                   "<button class=sec name=action value=untrust>Send them to a person again</button></form>")
    elif can_trust(j, viewer) and sum(1 for x in past if x["done_acts"]) >= TRUST_AFTER:
        btn = (f"<form method=post action='{post_to}' style='display:inline'>{idf}"
               "<button class=sec name=action value=trust>Let Jimmy handle these on its own</button></form>")
    return f"<div class=learn>{txt} {btn}</div>"


def _names(ps: list[str]) -> str:
    ps = [x.split()[0] for x in ps]
    return ps[0] if len(ps) == 1 else ", ".join(ps[:-1]) + " or " + ps[-1] if ps else "Nobody"


def turn_html(j: "Jimmy", r: dict, viewer: Person | None, checks: list[str], post_to: str,
              ms: list[dict] | None = None) -> str:
    """Whose job this email is, for the person looking (Rob, Dec 26: "what action am I supposed to take ... I don't
    wanna close it out for the team"), and what's left when it answers Jimmy's question about a paper."""
    out = ""
    mine = next((a for a in assignees(r, open_only=True) if viewer is not None and a["name"] == viewer.name), None)
    if mine is not None:
        note = f": \"{escape(_short(mine['note'], 300))}\"" if mine.get("note") else "."
        out = (f"<p class='turn me'><b>{escape(mine['by'])} needs you on this</b>{note} "
               "Answer in the comment box at the bottom.</p>")
    elif viewer is not None and viewer.name in checks:
        others = [n for n in checks if n != viewer.name]
        out = ("<p class='turn me'><b>Yours to check.</b>"
               + (f" {escape(_names(others))} can too, so only one of you has to." if others else "") + "</p>")
    elif viewer is not None and checks:
        out = (f"<p class=turn><b>{escape(_names(checks))} checks this one.</b> You don't have to do anything. "
               "You can still help with it.</p>")
    from . import bills
    ds = [bills.asked_about(j, m["sender"], m["body"] or "") for m in ms or [r] if m["sender"]]
    for d in {d["id"]: d for d in ds if d is not None}.values():
        what = f"{escape(d['doc_type'])} ({bills._money(d['total'])})"
        if post_to.startswith("/dashboard"):
            what = f"<a href='/dashboard/bills/{d['id']}'>{what}</a>"
        out += "<p class=turn>" + (
            f"<b>What's left:</b> the {what} is still waiting for its vendor's name. Name it there, then press Resolved here."
            if d["status"] == "need_vendor" else
            f"<b>Already sorted:</b> the {what} already has its vendor, {escape(d['vendor'] or '?')}. "
            "If that's all the email says, it's safe to press Resolved.") + "</p>"
    return out


def item_html(j: "Jimmy", snap: Snapshot, r: dict, post_to: str, car_href: Any, file_url: Any, hidden: str = "",
              viewer: Person | None = None, checks: list[str] | None = None,
              others: list[dict] | None = None) -> str:
    from . import inboxchain
    ms = inboxchain.messages(j, r)
    many = len(ms) > 1
    rd = r["reading"] or {}
    who = r["from_name"] or r["from_addr"] or "?"
    if r["sender"]:
        who = f"{r['sender']} ({'team' if r['sender_kind'] == 'team' else 'vendor'})"
    orig = rd.get("original_from")
    wait = waiting_on(j, r) if r["status"] in OPEN else []
    cars = [c for c in (snap.car(i) for i in r["car_ids"] or []) if c is not None]
    about = " · ".join(" ".join(x for x in (c.stock, c.year, c.make, c.model) if x) for c in cars[:3]) \
        + (f" and {len(cars) - 3} more" if len(cars) > 3 else "")
    head = (f"<div class=hd><div><span class=sub>{escape(headline(r))}</span>"
            + (" <span class='tag late'>Urgent</span>" if rd.get("urgent") and r["status"] == NEW else "")
            + (" <span class='tag warn'>In progress</span>" if r["status"] == WAITING else "")
            + (f" <span class=tag>{len(ms)} messages</span>" if many else "")
            + (" <span class='tag late'>New message</span>" if r["status"] in OPEN and inboxchain.is_new(j, r, ms) else "")
            + (f"<br><small class=muted>From {escape(', '.join(dict.fromkeys(_who(m) for m in ms)))} · "
               f"latest {escape(fmt_time(j.cfg, ms[-1]['ts']))}</small>" if many else
               f"<br><small class=muted>From {escape(who)}" + (f", forwarding {escape(orig)}" if orig and r["sender"] else "")
               + f" · {escape(fmt_time(j.cfg, r['ts']))} · {escape(r['why'] or '')}</small>")
            + (f"<div class=cs>{escape(about)}</div>" if about else "") + "</div>"
            + (f"<div><small>{escape(r['result'] or '')}<br>{escape(r['handled_by'] or '')} "
               f"{escape(fmt_time(j.cfg, r['handled_ts']))}</small></div>" if r["status"] in (DONE, DISMISSED) else "")
            + "</div>")
    summ = rd.get("summary") or rd.get("error") or ""
    turn = turn_html(j, r, viewer, checks or [], post_to, ms) if r["status"] in OPEN else ""
    before = get(j, rd["earlier"]) if rd.get("earlier") else None
    if before is not None:
        turn += (f"<p class=turn><b>Follows an email that was closed</b> by {escape(before['handled_by'] or '?')}, "
                 f"{escape(fmt_time(j.cfg, before['handled_ts']))}: {escape(_short(before['result'] or headline(before), 200))}</p>")
    summ_html = f"<p class=sum><b>Jimmy's read:</b> {escape(summ)}</p>" if summ else ""
    if rd.get("urgent_why") and rd.get("urgent") and r["status"] == NEW:
        summ_html += f"<p class=muted style='margin:0'>Urgent because {escape(rd['urgent_why'])}</p>"
    bad = rd.get("reread_failed")
    if bad and r["status"] == NEW:
        from .statements import is_owner
        summ_html += (f"<p class=muted style='margin:4px 0 0'>Jimmy tried to read this again {escape(fmt_time(j.cfg, datetime.fromisoformat(bad['on'])))} "
                      "and couldn't. This is his earlier read."
                      + (f" <small>({escape(bad['why'])})</small>" if bad.get("why") and viewer is not None and is_owner(j, viewer) else "") + "</p>")
    if wait:
        summ_html += f"<p class=wt>Waiting on <b>{escape(', '.join(wait))}</b></p>"
    if r["status"] in OPEN:
        summ_html += learned_html(j, r, post_to, hidden, viewer)
    full = (f"<details><summary class=muted style='cursor:pointer'>Show the email</summary><pre>{escape(r['body'] or '')}</pre>"
            f"</details>{_file_links(r, file_url)}")
    if many:
        full = _chain_html(j, snap, r, ms, post_to, hidden, file_url, viewer, car_href)
    th = _thread_html(j, r)
    how = r["car_how"] or {}
    idf = f"{hidden}<input type=hidden name=id value={r['id']}>"
    if r["status"] not in OPEN:
        chips = " ".join(f"<a href='{escape(car_href(c), quote=True)}'><b>{escape(c.stock)}</b></a>" for c in cars)
        extra = f"<p style='margin:6px 0'>Cars: {chips}</p>" if chips else ""
        res = f"<p class=res style='margin:4px 0'>{escape(r['result'])}</p>" if r["status"] == AUTO and r["result"] else ""
        reopen = (f"<form method=post action='{post_to}' style='display:inline'>{idf}"
                  "<button class=sec name=action value=reopen>Put back on the list</button></form>")
        return f"<div class=em id=e{r['id']}>{head}<div class=bd>{summ_html}{res}{extra}{th}{full}{reopen}</div></div>"
    chips = "".join(
        f"<label><input type=checkbox name=car_{escape(c.id, quote=True)} value=1 checked>"
        f"<a href='{escape(car_href(c), quote=True)}' target=_blank><b>{escape(c.stock)}</b></a> "
        f"{escape(' '.join(x for x in (c.year, c.make, c.model) if x))} <small>{escape(offlist.words(c) + (', ' if how.get(c.id) else '') if offlist.off(c) else '')}{escape(how.get(c.id, ''))}</small></label>"
        for c in cars)
    unmatched = [str(x) for x in rd.get("unmatched") or [] if x]
    um = (f"<p class=muted style='margin:4px 0;font-size:13px'>Mentioned but not found in our cars: "
          f"{escape('; '.join(unmatched[:6]))}</p>") if unmatched else ""
    cars_html = (f"<div class=cars><b>About:</b> {chips or '<span class=muted>no car found</span>'}</div>{um}"
                 "<p style='margin:6px 0'><input type=text name=add_car placeholder='Add a car: stock or VIN' "
                 "style='width:240px'></p>")
    sugs = rd.get("suggestions") or [] if r["status"] == NEW else []
    sug_html = ""
    if sugs:
        ran = {a.get("s") for a in r["done_acts"] or []}
        from . import inboxcost
        names = [f.get("name") or "" for f in inboxcost.files(j, r)] if any(s.get("kind") == "cost" for s in sugs) else []
        items = [inboxdo.suggestion_html(j, snap, i, sg, cars, viewer, _due_words(j, sg.get("due")), names)
                 for i, sg in enumerate(sugs) if i not in ran and not sg.get("gone")]
        sug_html = f"<div class=sug><b>Jimmy suggests</b> (tick to do it):{''.join(items)}</div>" if items else ""
    asked = list(dict.fromkeys(a["to_person"].split()[0] for a in open_asks(j, r) if a["status"] == "open"))
    if r["plan"]:
        from . import inboxcost
        names = [f.get("name") or "" for f in inboxcost.files(j, r)]
        lis = "".join(f"<div class=sg><label><input type=checkbox name=p{i} value=1 checked> {escape(describe(j, a))}</label>"
                      + (inboxdo.status_html(j, f"p{i}", a["status"], inboxdo.cars_of(snap, a, cars),
                                             f"{r['prompt'] or ''} {r['subject'] or ''} {r['body'] or ''}", a.get("cars"))
                         if a["kind"] == "status" and carstatus.can_set(j, viewer) else
                         inboxcost.html(f"p{i}", a, names) if a["kind"] == "cost" else "") + "</div>" for i, a in enumerate(r["plan"]))
        main = ("<div class=plan><b>Jimmy will:</b>" + (f" <small class=muted>(you typed: \"{escape(r['prompt'])}\")</small>" if r["prompt"] else "") +
                f"{lis}<p class=muted style='margin:4px 0 0;font-size:13px'>Plus a note on each ticked car.</p>"
                "<div class=btns><button name=action value=confirm>Do it</button>"
                "<button class=sec name=action value=cancel>Cancel</button></div></div>")
    else:
        main = (f"{sug_html}<p style='margin:8px 0 4px'><b>Tell Jimmy what to do</b></p><textarea name=prompt rows=2 "
                "placeholder=\"These cars aren't at the auction. Send an alert to the drivers and move it to the top of "
                "our list. Or: add a $250 transport cost, paid by check to ABC Towing. Or: send it to Rob to approve.\">"
                + (escape(r["prompt"] or "") if r["status"] == NEW and not r["done_acts"] else "") + "</textarea>"
                "<div class=btns><button name=action value=do>Do it</button>"
                + ("<button class=sec name=action value=file>Just file it to the cars</button>"
                   + ("" if r["done_acts"] else "<button class=sec name=action value=dismiss>Not about our cars</button>")
                   if r["status"] == NEW else "")
                + ("<button class=sec name=action value=bill>It's a bill: put it on Invoices</button>" if any(_papers(m) for m in ms) else "")
                + ("<button class=sec name=action value=reread>Read it again</button>" if r["status"] == NEW and not many
                   and not r["done_acts"] and _papers(r) and can_check(j, viewer) else "")
                + "<button class='sec ok' name=action value=resolve>Resolved</button></div>"
                + "<p class=muted style='margin:6px 0 0;font-size:13px'>Resolved closes it for the whole team, so press it "
                "only when nothing is left to do."
                + (f" Resolved also takes it off {escape(', '.join(asked))}'s list{'s' if len(asked) > 1 else ''}. No text is sent."
                   if asked else "") + "</p>")
    arb_html = arb_box(rd, post_to, idf, _back(j, snap, rd, car_href)) if r["status"] in OPEN and not many else ""  # in the chain, with its message
    hint = ("<p class=hint>Not right? Untick the wrong car and add the right one, type what Jimmy should do instead, "
            "or send it to someone who knows.</p>")
    form = f"<form method=post action='{post_to}'>{idf}{cars_html}{hint}{main}</form>"
    rest = [o for o in others or [] if o["id"] != r["id"]] if can_check(j, viewer) else []
    team = sorted((x for x in snap.team if x.contact_status != "Inactive"
                   and (viewer is None or x.name != viewer.name)), key=lambda x: x.name)
    opts = "<option value=''>Send it to...</option>" + "".join(
        f"<option value='{escape(x.name, quote=True)}'>{escape(x.name)}</option>" for x in team)
    talk = (f"<div class=talk><form method=post action='{post_to}' class=row>{idf}<select name=to>{opts}</select>"
            "<input type=text name=note placeholder='What do you need? Approve, decide, your feedback ...'>"
            "<button class=sec name=action value=send>Send</button></form>"
            f"<form method=post action='{post_to}' class=row>{idf}<input type=text name=comment "
            "placeholder='Comment. Type @name to tag someone.'><button class=sec name=action value=comment>Comment</button>"
            "</form>"
            + ((f"<details class=cmb><summary class=muted style='cursor:pointer'>Same thing as another card?</summary>"
                f"<form method=post action='{post_to}' class=row>{idf}<select name=with aria-label='The other card'>"
                "<option value=''>Pick the card...</option>"
                + "".join(f"<option value={o['id']}>{escape(_short(headline(o) + ': ' + inboxchain.own_summary(o), 90))}</option>"
                          for o in rest)
                + "</select><button class=sec name=action value=combine>Combine</button></form></details>") if rest else "")
            + "</div>")
    return f"<div class=em id=e{r['id']}>{head}<div class=bd>{turn}{summ_html}{arb_html}{th}{full}{form}{talk}</div></div>"


def _who(m: dict) -> str:
    return (m["sender"] or (m["reading"] or {}).get("original_from") or m["from_name"] or m["from_addr"] or "?")


def _chain_html(j: "Jimmy", snap: Snapshot, r: dict, ms: list[dict], post_to: str, hidden: str, file_url: Any,
                viewer: Person | None, car_href: Any = None) -> str:
    """The messages on one card, oldest first; the older ones of a long chain are folded away."""
    from . import inboxchain
    lis = []
    for m in ms:
        idf = f"{hidden}<input type=hidden name=id value={m['id']}>"
        text = (m["subject"] or "").startswith("Text from ")
        orig = (m["reading"] or {}).get("original_from")
        off = (f"<form method=post action='{post_to}'>{idf}<button class=sec name=action value=split>Not the same thing: "
               "split it off</button></form>" if m["id"] != r["id"] and r["status"] in OPEN and can_check(j, viewer) else "")
        lis.append((f"<li id=e{m['id']}>" if m["id"] != r["id"] else "<li>")
                   + f"<div class=n>{escape(_who(m))} <small class=muted>"
                   + (f"forwarding {escape(orig)} · " if orig and m["sender"] else "")
                   + f"{'text' if text else 'email'} · {escape(fmt_time(j.cfg, m['ts']))}"
                   + ("" if text else f" · {escape(_short(m['subject'] or '(no subject)', 80))}") + "</small></div>"
                   f"<div class=s>{escape(inboxchain.own_summary(m))}</div>"
                   + (arb_box(m["reading"] or {}, post_to, idf, _back(j, snap, m["reading"] or {}, car_href)) if r["status"] in OPEN else "")
                   + f"<details><summary class=muted style='cursor:pointer'>Show the {'text' if text else 'email'}</summary>"
                   f"<pre>{escape(m['body'] or '')}</pre>{off}</details>{_file_links(m, file_url)}</li>")
    n = len(lis) - 3
    asks = any((m["reading"] or {}).get("arb") and not ((m["reading"] or {}).get("arb_done") or {}).get("checked_by")
               for m in ms[:max(n, 0)])  # something to check among the older ones: not folded
    older = (f"<details class=old1><summary class=muted style='cursor:pointer'>Show {n} earlier messages</summary>"
             f"<ul class=ch>{''.join(lis[:n])}</ul></details>") if n > 1 and not asks else ""
    return f"{older}<ul class=ch>{''.join(lis[n:] if older else lis)}</ul>"


NOT_SURE = "it wasn't sure"


def _back(j: "Jimmy", snap: Snapshot, rd: dict, car_href: Any) -> str:
    """An undone sale: the way to put the car back in stock (cameback.py), until it is."""
    from . import cameback, salearb
    done = rd.get("arb_done") or {}
    if done.get("side") != "sale" or not done.get("id"):
        return ""
    r = salearb.get(j, done["id"])
    if r is None or r["outcome"] != salearb.WITHDREW or r["resale_on"]:
        return ""
    return cameback.link(snap, r["vin"], r["stock"] or "", car_href)


def arb_box(rd: dict, post_to: str, idf: str, back: str = "") -> str:
    """An arbitration email Jimmy wasn't sure about (arbmail.py): one tap puts it on the right page."""
    d = rd.get("arb") or {}
    if not d:
        return ""
    done = rd.get("arb_done") or {}
    if done:
        from . import arbmail
        href = arbmail.page_href(done["side"], done["id"]) if done.get("id") else ""
        if done.get("checked_by"):
            return (f"<p class='arbq done'><b>Checked by {escape(done['checked_by'])}:</b> {escape(done.get('text') or '')}"
                    + (f" <a href='{escape(href, quote=True)}' target=_blank>Open it</a>" if href else "") + f"</p>{back}")
        return (f"<form method=post action='{post_to}' class='arbq done'>{idf}<b>Jimmy did this. Check it:</b> "
                f"{escape(done.get('text') or '')}"
                + (f" <a href='{escape(href, quote=True)}' target=_blank>Open it</a>" if href else "")
                + "<div class=btns><button class='sec ok' name=action value=arb_ok>Checked: it's right</button>"
                + ("<button class=sec name=action value=arb_undo>Wrong: remove it</button>" if done.get("new") else "")
                + f"</div></form>{back}")
    car = d.get("vin") or d.get("stock") or ""
    side = {"sale": "a buyer's claim on a car we sold", "purchase": "our claim on a car we bought"}.get(d.get("side"), "")
    return (f"<form method=post action='{post_to}' class=arbq>{idf}<b>Arbitration?</b> "
            + (f"Jimmy thinks it's {escape(side)}, but " if side else "")
            + f"Jimmy didn't put it on a page by itself: {escape(rd.get('arb_why') or NOT_SURE)}. "
            f"<span style='white-space:nowrap'>Car: <input type=text name=arb_car value='{escape(car, quote=True)}' "
            "placeholder='VIN or stock' style='width:190px'></span>"
            "<div class=btns><button class=sec name=action value=arb_sale>Put it on Sales ARB</button>"
            "<button class=sec name=action value=arb_purchase>Put it on Purchase ARB</button></div></form>")


def body(j: "Jimmy", snap: Snapshot, post_to: str, car_href: Any, file_url: Any, flash: str = "",
         hidden: str = "", show_all: bool = True, viewer: Person | None = None, at: int = 0) -> str:
    from . import roles
    only_mine = viewer is not None and not can_check(j, viewer)
    def mine(rs: list[dict]) -> list[dict]:
        return [r for r in rs if is_assigned(r, viewer.name)] if only_mine else rs
    new = sorted(mine(rows(j, status=NEW)), key=lambda r: (not (r["reading"] or {}).get("urgent"), r["id"]))
    prog = mine(rows(j, status=WAITING))
    from . import automail, statements  # these have our payments on them: Owners and Billing only
    handled = rows(j, status=AUTO, limit=300) if show_all else []
    auto = [r for r in handled if r["why"] != automail.WHY][:30]
    ng = [r for r in handled if r["why"] == automail.WHY][:30] if viewer is None or statements.can_upload(j, viewer) else []
    closed = rows(j, status=[DONE, DISMISSED], limit=40) if show_all else []
    snap = offlist.own(j, snap, [i for r in [*new, *prog, *auto, *ng, *closed] for i in r["car_ids"] or []])
    ch = checkers(j, snap)
    who = ", ".join(p.name for p in ch) or "nobody"
    by_role = any(roles.has(j, p, ROLE) for p in ch)
    checks = [p.name for p in ch]
    every_new, n_new, n_prog, cards = new, len(new), len(prog), new + prog
    # an owner or manager who isn't the one checking: what was sent to them first, the rest is someone else's
    theirs = viewer is not None and show_all and bool(checks) and viewer.name not in checks
    to_me = [r for r in new + prog if any(a["name"] == viewer.name for a in assignees(r, open_only=True))] if theirs else []
    new, prog = [r for r in new if r not in to_me], [r for r in prog if r not in to_me]
    job = ((f"<p style='margin:10px 0 0'><b>{len(to_me) or 'Nothing'} here need{'' if len(to_me) > 1 else 's'} you.</b> "
            f"{escape(_names(checks))} checks these emails, so you can leave the rest alone. They stay open until someone "
            "presses Resolved, and that closes them for the whole team.</p>") if theirs else "")
    top = (f"<div class=card><div class=tot><div><b>{n_new}</b>to check</div>"
           f"<div><b style='color:#c62828'>{sum(1 for r in every_new if (r['reading'] or {}).get('urgent'))}</b>urgent</div>"
           f"<div><b>{n_prog}</b>in progress</div><div><b>{len(closed)}</b>done lately</div>"
           f"<div><b style='color:#2e7d32'>{auto_share(j)}</b>handled by Jimmy alone (30 days)</div></div>{job}"
           "<p class=muted style='margin:8px 0 0'>Emails about our cars that aren't invoices: the auction, transporters, "
           "other dealers, anything forwarded to Jimmy. Jimmy reads each one and guesses the cars; you check it, then "
           "tick a suggestion, tell Jimmy what to do (alert the drivers, put it at the top of someone's list), or send it "
           "to someone to approve or answer. It stays here until someone presses Resolved. Filing puts a note on each "
           "car. Invoices still go to Office &gt; Invoices.</p>"
           f"<p style='margin:8px 0 0;font-size:14px'><b>Who checks them:</b> {escape(who)}"
           + (f" (nobody has the {NAME} role, so the escalation owner)" if ch and not by_role else "")
           + f". Set it on Settings &gt; People (role {NAME}).</p></div>") if show_all else ""
    def items(rs: list[dict]) -> str:
        return "".join(item_html(j, snap, r, post_to, car_href, file_url, hidden, viewer, checks, cards) for r in rs)
    sec_me = f"<h3 class=sech>Needs you ({len(to_me)})</h3>{items(to_me)}" if to_me else ""
    sec = (f"<h3 class=sech>{'For ' + escape(_names(checks)) + ' to check' if theirs else 'To check'} ({len(new)})</h3>"
           + (items(new) or "<div class=card><p style='margin:0'>Nothing to check.</p></div>"))
    sec_prog = (f"<h3 class=sech>In progress ({len(prog)})</h3>"
                "<p class='muted secp'>Waiting on someone's answer, or not marked resolved yet.</p>"
                + items(prog)) if prog else ""
    sec_auto = (f"<div class='card old'><details><summary style='cursor:pointer'><b>Jimmy handled ({len(auto)})</b> "
                "<span class=muted>vendor and team emails Jimmy understood and acted on</span></summary>"
                + items(auto) + "</details></div>") if auto else ""
    if ng:
        sec_auto += (f"<div class='card old'><details><summary style='cursor:pointer'><b>NextGear and Manheim emails ({len(ng)})</b> "
                     "<span class=muted>recorded by Jimmy, nothing to do. Owners and Billing only</span></summary><p "
                     "style='margin:6px 0'>A copy is on each car's page. The payments are on <a href='/dashboard/statements#ngpaid'>Auction &amp; NextGear</a>.</p>"
                     + items(ng) + "</details></div>")
    sec_closed = (f"<div class='card old'><details><summary style='cursor:pointer'><b>Done lately ({len(closed)})</b></summary>"
                  + items(closed) + "</details></div>") if closed else ""
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    here = f"<div class=em id=e{at}>"
    if flash and at and any(r["id"] == at for r in cards):  # on the card itself: the page opens there, not at the top
        sec_me, sec, sec_prog = (x.replace(here, here + fl, 1) for x in (sec_me, sec, sec_prog))
        fl = ""
    fl += ("<p style='margin:0 0 10px;font-size:14px'>New to the Inbox? <a href='/training/inbox' target=_blank "
           "rel=noopener>&#9654; Watch the 3-minute how-to</a> (step-by-step guide under the video).</p>")
    return (f"<style>{CSS}{inboxdo.CSS}</style><div class=ib>{fl}{top}{sec_me}{sec}{sec_prog}{sec_auto}{sec_closed}</div>{inboxdo.JS}")


def car_section(j: "Jimmy", car: Car, viewer: Any, base: str = "") -> str:
    """Emails about this car on the car page (team only)."""
    if viewer is not None and getattr(viewer, "kind", "") == "vendor":
        return ""
    rs = [r for r in rows(j, car_id=car.id) if r["status"] in (NEW, WAITING, DONE, AUTO)][:10]
    if not rs:
        return ""
    link = "/dashboard/emails" if base.startswith("/dashboard") else ""
    items = []
    for r in rs:
        rd = r["reading"] or {}
        st = ("<span class='tag warn'>to check</span> " if r["status"] == NEW else
              "<span class='tag warn'>in progress</span> " if r["status"] == WAITING else "")
        sub = escape(r["subject"] or "(no subject)")
        sub = f"<a href='{link}#e{r['id']}'>{sub}</a>" if link else sub
        items.append(f"<li>{st}{sub} <small class=muted>{escape(fmt_time(j.cfg, r['ts']))} · "
                     f"{escape(rd.get('original_from') or r['from_name'] or r['from_addr'] or '')}</small><br>"
                     f"<small>{escape(_short(rd.get('summary') or '', 200))}</small></li>")
    return f"<h2 id=emails>Emails about this car <small class=muted>(Inbox)</small></h2><div class=card><ul style='margin:0;padding-left:18px'>{''.join(items)}</ul></div>"


def auto_share(j: "Jimmy") -> str:
    """Share of the last 30 days' emails Jimmy handled with no person: should grow as it learns."""
    since = j.now() - timedelta(days=30)
    rs = [r for r in rows(j, limit=2000) if r["ts"] >= since]
    if not rs:
        return "0%"
    rs = [r for r in rs if r["status"] != JOINED] or rs  # a card counts once
    return f"{round(100 * sum(1 for r in rs if r['status'] == AUTO or r['handled_by'] == 'Jimmy') / len(rs))}%"


def count_new(j: "Jimmy") -> int:
    return len(rows(j, status=NEW))


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Inbox."""
    from fastapi.responses import HTMLResponse, Response

    from . import carpage
    from .dashboard import adapt, page

    def furl(r: dict, i: int) -> str:
        return f"/dashboard/emails/{r['id']}/file/{i}"

    @app.get("/dashboard/emails", response_class=HTMLResponse)
    def ib_get(req: Request, msg: str = "", at: int = 0) -> str:
        snap, u = need(req)
        b = body(j, snap, "/dashboard/emails", lambda c: "/dashboard" + carpage.path(j.cfg, c), furl, msg,
                 viewer=u.person if u.person.kind == "team" else None, at=at)
        if u.owner:
            from . import inboximport
            from . import oldfiles
            b += oldfiles.card(j) + inboximport.card()
        return adapt(j, page(NAME, f"Glenside Auto Sales · emails and texts about our cars · {count_new(j)} to check", b),
                     u, "/emails")

    @app.post("/dashboard/emails")
    async def ib_post(req: Request) -> Response:
        snap, u = need(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "emails", form, req)
        p = u.person
        if p.kind != "team" or not can_check(j, p):
            p = Person(id="", name=u.name, kind="team", role=u.role)
        msg = act(j, snap, p, form)
        return go("/dashboard/emails" + _at(j, form), msg)

    from . import inboximport  # an owner brings in old emails from a mailbox file
    inboximport.register(app, j, need, go, edited)
    from . import oldfiles  # files from before Dec 30, read again
    oldfiles.register(app, j, need, go, edited)

    @app.get("/dashboard/emails/{eid}/file/{i}")
    def ib_file(req: Request, eid: int, i: int) -> Response:
        need(req)
        return _file(j, eid, i)


def _at(j: "Jimmy", form: dict[str, str]) -> str:
    """Back to the card while it's open. Once it's closed it's off the list, so the message is at the top of the page."""
    r = get(j, int(form["id"])) if str(form.get("id", "")).isdigit() else None
    return f"?at={r['id']}#e{r['id']}" if r is not None and r["status"] in OPEN else ""


def _file(j: "Jimmy", eid: int, i: int) -> Any:
    from fastapi import HTTPException
    from fastapi.responses import Response
    r = get(j, eid)
    fs = (r or {}).get("files") or []
    if r is None or not 0 <= i < len(fs) or not fs[i].get("key"):
        raise HTTPException(404)
    f = fs[i]
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", f.get("name") or "file")
    return Response(j.photo_store.get(f["key"]), media_type=f.get("ctype") or "application/octet-stream",
                    headers={"Content-Disposition": f"inline; filename=\"{safe}\""})


def register_staff(app: Any, j: "Jimmy") -> None:
    """/t/<code>/emails: whoever has the Inbox role checks them from their own list."""
    from urllib.parse import quote

    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from . import carpage
    from .dashboard import page

    def viewer(c: str) -> tuple[Snapshot, Person]:
        from . import todo
        snap = j.k.snapshot()
        name = todo.lookup(j.cfg, c, j.db, [p.name for p in snap.team if p.contact_status != "Inactive"])
        p = snap.person(name) if name else None
        if p is None or not (can_check(j, p) or any(is_assigned(r, p.name) for r in rows(j, status=list(OPEN)))):
            raise HTTPException(404)
        return snap, p

    @app.get("/t/{c}/emails", response_class=HTMLResponse)
    def st_get(c: str, msg: str = "", at: int = 0) -> str:
        snap, p = viewer(c)
        j.db.log("page_opened", person=p.name, page="emails")
        b = body(j, snap, f"/t/{c}/emails", lambda car: carpage.path(j.cfg, car) + f"?me={c}",
                 lambda r, i: f"/t/{c}/emails/{r['id']}/file/{i}", msg, show_all=False, viewer=p, at=at)
        return page(NAME, f"Glenside Auto Sales · <a href='/t/{c}' style='color:inherit'>back to my list</a>", b)

    @app.post("/t/{c}/emails")
    async def st_post(c: str, req: Request) -> Response:
        snap, p = viewer(c)
        form = {k: str(v) for k, v in (await req.form()).items()}
        msg = act(j, snap, p, form)
        at, _, anchor = _at(j, form).partition("#")
        return RedirectResponse(f"/t/{c}/emails{at or '?'}{'&' if at else ''}msg={quote(msg[:300])}{'#' + anchor if anchor else ''}", status_code=303)

    @app.get("/t/{c}/emails/{eid}/file/{i}")
    def st_file(c: str, eid: int, i: int) -> Response:
        viewer(c)
        return _file(j, eid, i)
