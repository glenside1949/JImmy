"""Search the history log (Marc, Dec 11: "it would be nice in the dashboard if
you can search the history log").

Used by each car page's History and by the dashboard's Activity log. One box,
plain English, with the mic: "keystone estimate last week", "texts to Joey
yesterday", "moved 4904", "who changed the run date". How it reads a search:
* a date phrase (today, yesterday, last Tuesday, this week, last week,
  3 days ago, 12/7, Dec 7) limits the dates;
* a kind word (texts, estimates, approvals, bills, moves, notes, asks, edits,
  changes, sign-ins) picks that kind of entry, unless a kind is already picked;
* every other word has to appear in the entry (who, what, vendor, stock, VIN).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from html import escape

TYPES = [("", "Everything"), ("text", "Texts and emails"), ("change", "Changes and edits"),
         ("estimate", "Estimates, approvals, bills"), ("location", "Moves and location"),
         ("note", "Notes and asks"), ("status", "On or off track"), ("signin", "Sign-ins"),
         ("ask", "Ask Jimmy questions and reports")]
TYPE_LABEL = dict(TYPES)

TYPE_WORDS = {
    "text": "text texts texted texting message messages sms email emails emailed",
    "estimate": "estimate estimates approval approvals approve approved declined quote quotes invoice invoices bill bills paid pay",
    "location": "moved move moves moving location locations gps picked delivered pickup",
    "note": "note notes ask asks asked comment comments",
    "change": "edit edits edited change changes changed",
    "signin": "signin signins sign-in sign-ins login logins logged",
    "status": "offtrack off-track ontrack",
    "ask": "askjimmy prompt prompts report reports question questions",
}
WORD_TYPE = {w: t for t, ws in TYPE_WORDS.items() for w in ws.split()}
FILLER = {"show", "me", "the", "a", "an", "all", "any", "what", "when", "who", "did", "does", "do", "was", "were",
          "for", "about", "of", "on", "in", "at", "to", "from", "by", "with", "and", "or", "that", "which", "it",
          "is", "find", "search", "history", "log", "logs", "entries", "entry", "everything", "anything", "please",
          "car", "stock", "number", "#", "i", "we", "our", "my", "has", "have", "had", "get", "got", "sent", "send"}


def category(kind: str) -> str:
    k = kind or ""
    if k.startswith("askjimmy"):
        return "ask"
    if k.startswith("dash_sign") or k.startswith("dash_code") or k in ("dash_denied",):
        return "signin"
    if any(x in k for x in ("estimate", "approval", "approve", "invoice", "second_quote", "ready_to_pay", "bill", "work_without")):
        return "estimate"
    if any(x in k for x in ("location", "gps", "transport", "move", "pickup", "picked_up", "delivered")):
        return "location"
    if any(x in k for x in ("team_ask", "comment", "note")):
        return "note"
    if k in ("off_track", "back_on_track", "missed_run"):
        return "status"
    if k.startswith("message"):
        return "text"
    return "change"


@dataclass
class Query:
    words: list[str] = field(default_factory=list)
    start: date | None = None
    end: date | None = None
    kind: str = ""
    when_label: str = ""

    @property
    def empty(self) -> bool:
        return not (self.words or self.start or self.kind)

    def understood(self) -> str:
        bits = []
        if self.kind:
            bits.append(TYPE_LABEL[self.kind].lower())
        if self.when_label:
            bits.append(self.when_label)
        if self.words:
            bits.append("with " + " + ".join(f"“{w}”" for w in self.words))
        return ", ".join(bits)


def parse(q: str, today: date, kind: str = "") -> Query:
    from .search import ALIASES, _dates
    text = (q or "").lower().strip()
    rest, rng, label = _dates(text, today)
    out = Query(kind=kind if kind in TYPE_LABEL else "")
    if rng:
        out.start, out.end, out.when_label = rng[0], rng[1], label
    for w in re.findall(r"[a-z0-9$.@'\-]+", rest.replace("sign in", "signin").replace("off track", "offtrack")):
        w = w.strip(".'-")
        if not w or w in FILLER:
            continue
        if w in WORD_TYPE and not out.kind:
            out.kind = WORD_TYPE[w]
            continue
        if w in WORD_TYPE:  # kind already chosen: the word just narrows nothing
            continue
        if w.endswith("'s"):
            w = w[:-2]
        out.words.append(ALIASES.get(w, w))
    return out


def matches(pq: Query, day: date | None, cat: str, text: str) -> bool:
    if pq.kind and cat != pq.kind:
        return False
    if pq.start and (day is None or not (pq.start <= day <= pq.end)):
        return False
    hay = text.lower()
    return all(w in hay for w in pq.words)


CSS = (".lsearch{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:0 0 10px}"
       ".lsearch input[type=search]{flex:1;min-width:200px;font-size:15px;padding:9px 12px;border:1px solid #ccd;"
       "border-radius:20px}.lsearch select,.lsearch input[type=date]{font-size:14px;padding:7px;border:1px solid #ccd;"
       "border-radius:8px;background:#fff;width:auto;margin:0}.lsearch button{width:auto;margin:0}.lsearch button{background:#14365d;color:#fff;border:0;border-radius:20px;"
       "padding:9px 16px;font-size:14px;font-weight:600;cursor:pointer}.lsearch .microw{flex:1;min-width:220px}"
       ".lnote{font-size:13px;color:#555;margin:0 0 8px}.lnote a{margin-left:6px}")


def box(action: str, q: str, kind: str, hidden: dict[str, str] | None = None, extra: str = "",
        hint: str = "Search: keystone estimate last week, texts to Joey…", anchor: str = "") -> str:
    opts = "".join(f"<option value='{v}'{' selected' if v == kind else ''}>{t}</option>" for v, t in TYPES)
    hid = "".join(f"<input type=hidden name='{escape(k)}' value='{escape(v)}'>" for k, v in (hidden or {}).items() if v)
    return (f"<form class=lsearch method=get action='{escape(action)}{anchor}' role=search>{hid}"
            f"<input type=search name=hq value='{escape(q)}' placeholder='{escape(hint)}' aria-label='Search the history'>"
            f"<select name=htype aria-label='Kind'>{opts}</select>{extra}<button>Search</button></form>")


def note(pq: Query, shown: int, total: int, clear: str) -> str:
    if pq.empty:
        return ""
    return (f"<p class=lnote>Showing {shown} of {total}: {escape(pq.understood())}."
            f"<a href='{escape(clear)}'>Clear search</a></p>")
