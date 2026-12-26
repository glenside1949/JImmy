"""Inbox chains: emails and texts about the same thing share one card (Marc, Dec 26: "What about multiple emails or text
for the same thing. Can it make a chain in a card").

* The oldest message is the card. Later ones JOIN it: status "joined", chain = the card's id. Everything on the card
  (cars, suggestions, asks, comments, Resolved) is on that first row, so one Resolved closes the lot.
* What counts as the same thing: a reply in the same email conversation (its headers name an email on an open card), or
  Claude says it's the same matter as an open card. The same car isn't enough: a title and a pickup are two things.
  If Claude can't be reached: the same subject from the same sender or about the same car.
* A joined message puts the card back under To check with "New message", adds its cars and only the next steps the card
  didn't have. Suggestions are only ever added at the end, so a page someone has open still ticks the right one.
* A person can split a message off (it goes back to a card of its own and isn't joined again) or combine two cards.
* A closed card is never reopened: a reply to it starts a new card that says how the last one ended.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from . import inbox as I
from .db import _row
from .models import Person, Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

LOOK = 40  # open cards Claude compares a new message with, newest first
CAUGHT = "inbox:chains:upto"  # emails up to this id were compared (the ones in the Inbox before chains existed)
PER_RUN = 25


def members(j: "Jimmy", r: dict) -> list[dict]:
    """The other messages on this card, oldest first."""
    from . import speed
    every = speed.rows(("inbox_joined",), lambda: _joined(j))
    return [m for m in every if m["chain"] == r["id"]]


def _joined(j: "Jimmy") -> list[dict]:
    t = I.inbox_emails
    with j.db.engine.connect() as c:
        return [_row(x) for x in c.execute(select(t).where(t.c.status == I.JOINED).order_by(t.c.ts, t.c.id))]


def messages(j: "Jimmy", r: dict) -> list[dict]:
    """Every message on the card, oldest first."""
    return sorted([r, *members(j, r)], key=lambda m: (m["ts"], m["id"]))


def own_summary(m: dict) -> str:
    rd = m["reading"] or {}
    return rd.get("own_summary") or rd.get("summary") or rd.get("error") or m["subject"] or ""


def is_new(j: "Jimmy", r: dict, ms: list[dict] | None = None) -> bool:
    """A message joined after someone last worked on the card."""
    ms = members(j, r) if ms is None else [m for m in ms if m["id"] != r["id"]]
    if not ms:
        return False
    did = [datetime.fromisoformat(x["on"]) for x in [*(r["thread"] or []), *(r["assigned"] or [])] if x.get("on")]
    did += [r["handled_ts"]] if r["handled_ts"] else []
    return bool(did) and max(datetime.fromisoformat(m["reading"]["joined_on"]) if (m["reading"] or {}).get("joined_on")
                             else m["ts"] for m in ms) > max(did)


def _root(j: "Jimmy", r: dict | None) -> dict | None:
    return I.get(j, r["chain"]) if r is not None and r["status"] == I.JOINED and r["chain"] else r


def _by_headers(j: "Jimmy", r: dict) -> dict | None:
    """The card this message answers, open or closed, from the email's own In-Reply-To and References."""
    hit = None
    for mid in r["refs"] or []:
        x = _root(j, I.by_message_id(j, mid))
        if x is not None and x["id"] != r["id"] and x["status"] != I.AUTO:
            if x["status"] in I.OPEN:
                return x
            hit = x
    return hit


def _subject(s: str) -> str:
    s = "" if I.JIMMYS_RE.match(s or "") else re.sub(r"^\s*((re|fwd?|fw)\s*:\s*)+", "", s or "", flags=re.I)
    return " ".join(s.lower().split())


def _facts(j: "Jimmy", snap: Snapshot, r: dict, card: bool = True) -> dict:
    ms = messages(j, r) if card else [r]
    sugs = (r["reading"] or {}).get("suggestions") or []
    out: dict[str, Any] = {
        "subject": I.headline(r), "cars": [c.stock for c in (snap.car(i) for i in r["car_ids"] or []) if c is not None],
        "messages": [{"from": m["sender"] or m["from_name"] or m["from_addr"], "on": str(m["ts"])[:16],
                      "says": own_summary(m)[:400], "text": (m["body"] or "")[:500 if card else 4000]} for m in ms[-5:]],
        "next_steps": [f"{s.get('label') or ''}: {s.get('text') or ''}" for s in sugs if not s.get("gone")]}
    if card:
        out["id"] = r["id"]
    return out


def find(j: "Jimmy", snap: Snapshot, r: dict, cards: list[dict]) -> tuple[dict | None, dict]:
    """The open card this message belongs on, and what Claude said ({"summary", "new_steps"})."""
    to = _by_headers(j, r)
    if to is not None and to["status"] not in I.OPEN:
        if to["status"] in (I.DONE, I.DISMISSED):
            r["reading"] = {**(r["reading"] or {}), "earlier": to["id"]}
            I._upd(j, r["id"], reading=r["reading"])
        to = None
    cards = [to] if to is not None else [c for c in cards if c["id"] != r["id"]][:LOOK]
    if not cards:
        return None, {}
    try:
        got = j.brain.same_thing(new=_facts(j, snap, r, card=False), cards=[_facts(j, snap, c) for c in cards],
                                 known=to is not None, today=j.today()) or {}
    except Exception as e:  # noqa: BLE001  Claude down: only what is certain
        j.db.log("inbox_chain_failed", email_id=r["id"], error=repr(e)[:300])
        sub = _subject(r["subject"])
        to = to or next((c for c in cards if sub and _subject(c["subject"]) == sub and (
            c["sender_key"] == r["sender_key"] or set(c["car_ids"] or []) & set(r["car_ids"] or []))), None)
        return to, {}
    return to or next((c for c in cards if c["id"] == got.get("same_as")), None), got


def join(j: "Jimmy", r: dict, root: dict, got: dict | None = None, by: str = "Jimmy") -> bool:
    """Put r (and anything already on its card) on root's card."""
    root, r = I.get(j, root["id"]), I.get(j, r["id"])  # someone may have closed it meanwhile
    if root is None or r is None or root["id"] == r["id"] or root["status"] not in I.OPEN or r["status"] not in I.OPEN:
        return False
    got = got or {}
    rd, mine = dict(root["reading"] or {}), dict(r["reading"] or {})
    kids = members(j, r)
    rd.setdefault("own_summary", rd.get("summary") or "")
    rd["summary"] = got.get("summary") or _said([*messages(j, root), *messages(j, r)])
    ran = {a.get("s") for a in r["done_acts"] or []}
    keep = got.get("new_steps")
    rd["suggestions"] = list(rd.get("suggestions") or []) + [
        {**s, "from": s.get("from") or r["id"]} for i, s in enumerate(mine.get("suggestions") or [])
        if i not in ran and not s.get("gone") and (keep is None or i in keep)]
    rd["unmatched"] = list(dict.fromkeys([*(rd.get("unmatched") or []), *(mine.get("unmatched") or [])]))
    if mine.get("urgent") and not rd.get("urgent"):
        rd["urgent"], rd["urgent_why"], rd["urgent_from"] = True, mine.get("urgent_why") or "", r["id"]
    cars = list(root["car_ids"] or [])
    added = [i for i in r["car_ids"] or [] if i not in cars]
    I._upd(j, root["id"], reading=rd, car_ids=cars + added, status=I.NEW, plan=None,
           car_how={**(r["car_how"] or {}), **(root["car_how"] or {})},
           thread=sorted([*(root["thread"] or []), *(r["thread"] or [])], key=lambda t: t["on"]) or None,
           assigned=[*(root["assigned"] or []), *(a for a in r["assigned"] or []
                                                  if not I.is_assigned(root, a["name"]) or not a.get("answered"))] or None,
           asks=[*(root["asks"] or []), *(r["asks"] or [])] or None, texted=max(root["texted"] or 0, r["texted"] or 0))
    mine["added_cars"] = added
    if by == "Jimmy":  # a person combining two cards has seen them both
        mine["joined_on"] = j.now().isoformat()
    I._upd(j, r["id"], status=I.JOINED, chain=root["id"], reading=mine, plan=None)
    for k in kids:
        I._upd(j, k["id"], chain=root["id"])
    j.db.log("inbox_joined", email_id=r["id"], card=root["id"], person=by, actor=by)
    return True


def _said(ms: list[dict]) -> str:
    """The card's summary without Claude: what each message said, newest first."""
    out = [own_summary(m).strip() for m in sorted(ms, key=lambda m: (m["ts"], m["id"]), reverse=True)]
    return I._short(" ".join(x if x.endswith((".", "!", "?")) else x + "." for x in dict.fromkeys(out) if x), 400)


def split(j: "Jimmy", p: Person, r: dict) -> str:
    """This message isn't about the same thing: back to a card of its own."""
    root = I.get(j, r["chain"]) if r["chain"] else None
    if r["status"] != I.JOINED or root is None:
        return "That message already has its own card."
    if root["status"] not in I.OPEN:
        return "Put the card back on the list first."
    rest = [m for m in messages(j, root) if m["id"] != r["id"]]
    rd, mine = dict(root["reading"] or {}), dict(r["reading"] or {})
    ran = {a.get("s") for a in root["done_acts"] or []}
    rd["suggestions"] = [{**s, "gone": True} if s.get("from") == r["id"] and i not in ran else s
                         for i, s in enumerate(rd.get("suggestions") or [])]
    rd["summary"] = _said(rest) if len(rest) > 1 else rd.get("own_summary") or ""
    if rd.get("urgent_from") == r["id"]:
        rd.update(urgent=False, urgent_why="", urgent_from=None)
    others = {i for m in rest if m["id"] != root["id"] for i in m["car_ids"] or []}
    off = {i for i in mine.pop("added_cars", None) or [] if i not in others}
    rd["unmatched"] = [u for u in rd.get("unmatched") or [] if u not in (mine.get("unmatched") or [])]
    did = {s.get("text") for i, s in enumerate(rd["suggestions"]) if i in ran}  # done from the card: not offered again
    mine["suggestions"] = [s for s in mine.get("suggestions") or [] if s.get("text") not in did]
    mine.pop("joined_on", None)
    mine["alone"] = True
    I._upd(j, root["id"], reading=rd, plan=None, car_ids=[i for i in root["car_ids"] or [] if i not in off])
    # what people said, asked or sent stays on the card it was split from
    I._upd(j, r["id"], status=I.NEW, chain=None, reading=mine, asks=None, assigned=None, thread=None)
    j.db.log("inbox_split", email_id=r["id"], card=root["id"], person=p.name, actor=p.name)
    return "Split off: it has its own card again."


def combine(j: "Jimmy", p: Person, r: dict, other: str) -> str:
    """A person says two cards are the same thing: the newer one goes on the older one's card."""
    x = I.get(j, int(other)) if str(other).isdigit() else None
    if x is None or x["id"] == r["id"]:
        return "Pick the card it goes with."
    a, b = sorted([r, x], key=lambda m: (m["ts"], m["id"]))
    return "Combined into one card." if join(j, b, a, by=p.name) else "One of those is closed already. Nothing changed."


def on_new(j: "Jimmy", snap: Snapshot, eid: int) -> bool:
    """A message just filed for a person: onto the open card it belongs to, if there is one."""
    r = I.get(j, eid)
    if r is None or r["status"] != I.NEW or r["chain"]:
        return False
    to, got = find(j, snap, r, I.rows(j, status=list(I.OPEN)))
    return to is not None and join(j, r, to, got)


def catch_up(j: "Jimmy", snap: Snapshot) -> int:
    """The emails that were in the Inbox before chains: compared once, oldest first, a few each hour."""
    upto = int(j.db.get(CAUGHT) or 0)
    top = j.db.get(CAUGHT + ":top")
    if top is None:
        top = str(I.top_id(j))
        j.db.put(CAUGHT + ":top", top)
    if upto >= int(top):
        return 0
    cards = sorted(I.rows(j, status=list(I.OPEN)), key=lambda x: x["id"])
    todo = [x for x in cards if upto < x["id"] <= int(top)]
    n = 0
    for r in todo[:PER_RUN]:
        touched = r["assigned"] or r["asks"] or r["done_acts"] or r["thread"] or r["plan"]
        if r["status"] == I.NEW and not touched and not (r["reading"] or {}).get("alone") and not members(j, r):
            before = [c for c in (I.get(j, c["id"]) for c in cards if c["id"] < r["id"]) if c and c["status"] in I.OPEN]
            to, got = find(j, snap, r, before[::-1])
            n += bool(to is not None and join(j, r, to, got))
        upto = r["id"]
    j.db.put(CAUGHT, str(upto if len(todo) > PER_RUN else top))
    return n
