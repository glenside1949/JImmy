"""Team notes on each car, and asks between team members (Marc, Dec 11):
"people need input of someone else on our team ... a to-do with a due date
that goes on someone else's page at the top ... or a group chat on every car
where you can tag somebody and comment. Or both."

Built as one feature, so nobody has two places to check:

* Every car page has a comment thread. Any team member who opened the car
  from their own Jimmy list can post ("customer wants the tint kept").
* Typing @name in a note makes it an ask: it goes to the top of that
  person's daily page under "Someone needs you", with a due date (blank =
  next business day). Several @names make one ask each.
* Their answer (or a plain "Done") posts back on the car's thread and goes on
  the asker's page as an update.
* Asks that aren't about a car are sent from a person's own page ("Rob, sign
  the Manheim form by Thursday"); a stock number there ties it to a car.
* An ask still open after its due date gets ONE text to the person. It counts
  toward their daily text limit (over the limit it waits for the next digest),
  and it shows on the manager dashboard (recon board) until it's answered.

Team only: vendors can't post, read, be asked or see any of it. Everything is
logged in the events table (comment_posted, team_ask_created, team_ask_answered,
team_ask_overdue_text).
"""
from __future__ import annotations

import re
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from sqlalchemy import Column, DateTime, Integer, String, Table, Text, insert, select, update

from . import templates as T
from .db import _row, metadata
from .models import Car, Person, Snapshot
from .util import add_business_days, fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy

GROUP = "Someone needs you"
WITHDRAWN = "withdrawn"
MAX_LEN = 2000
SHOW_NOTES = 3  # newest notes shown on the car page; older ones open with a tap

comments = Table(
    "comments",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("car_id", String(64), index=True),  # blank: an ask sent from someone's own page
    Column("author", String(200), nullable=False),
    Column("body", Text, nullable=False),
    Column("reply_to", Integer),  # an answer to an ask: the ask's id
)

team_asks = Table(
    "team_asks",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("comment_id", Integer, index=True),
    Column("car_id", String(64), index=True),
    Column("from_person", String(200), index=True),
    Column("to_person", String(200), index=True),
    Column("text", Text),
    Column("due", String(10)),  # YYYY-MM-DD
    Column("status", String(16), index=True),  # open / done / withdrawn (the email it came from was resolved)
    Column("answer", Text),
    Column("done_ts", DateTime(timezone=True)),
    Column("overdue_texted_ts", DateTime(timezone=True)),
)


# ---- storage --------------------------------------------------------------------
def _ins(j: "Jimmy", table: Table, **vals: Any) -> int:
    vals.setdefault("ts", j.now())
    with j.db.engine.begin() as c:
        return c.execute(insert(table).values(**vals)).inserted_primary_key[0]


def car_comments(j: "Jimmy", car_id: str) -> list[dict]:
    with j.db.engine.connect() as c:
        return [_row(r) for r in c.execute(select(comments).where(comments.c.car_id == car_id)
                                           .order_by(comments.c.id))]


def asks(j: "Jimmy", *, to: str | None = None, frm: str | None = None, car_id: str | None = None,
         status: str | None = None, comment_ids: list[int] | None = None, ids: list[int] | None = None) -> list[dict]:
    from . import speed
    if speed.active() and status and not (frm or car_id or comment_ids is not None or ids is not None):
        # a page lists asks person by person: read them once for the page (speed.py)
        every = speed.rows(("team_asks", status), lambda: _asks(j, status=status))
        return [a for a in every if not to or a["to_person"] == to]
    return _asks(j, to=to, frm=frm, car_id=car_id, status=status, comment_ids=comment_ids, ids=ids)


def _asks(j: "Jimmy", *, to: str | None = None, frm: str | None = None, car_id: str | None = None,
          status: str | None = None, comment_ids: list[int] | None = None, ids: list[int] | None = None) -> list[dict]:
    q = select(team_asks).order_by(team_asks.c.id)
    if to:
        q = q.where(team_asks.c.to_person == to)
    if frm:
        q = q.where(team_asks.c.from_person == frm)
    if car_id:
        q = q.where(team_asks.c.car_id == car_id)
    if status:
        q = q.where(team_asks.c.status == status)
    if comment_ids is not None:
        q = q.where(team_asks.c.comment_id.in_(comment_ids))
    if ids is not None:
        q = q.where(team_asks.c.id.in_(ids))
    with j.db.engine.connect() as c:
        rows = [_row(r) for r in c.execute(q)]
    for r in rows:
        r["due_date"] = date.fromisoformat(r["due"]) if r["due"] else None
    return rows


def overdue(j: "Jimmy") -> list[dict]:
    today = j.today()
    return [a for a in asks(j, status="open") if a["due_date"] and a["due_date"] < today]


# ---- @names ---------------------------------------------------------------------
def team(snap: Snapshot) -> list[Person]:
    return [p for p in snap.team if p.contact_status != "Inactive"]


def first(name: str) -> str:
    return name.split()[0] if name else name


def handle(p: Person, everyone: list[Person]) -> str:
    """What to type after @: the first name, or the full name with no spaces
    when two people share a first name."""
    f = first(p.name)
    if sum(1 for x in everyone if first(x.name).lower() == f.lower()) > 1:
        return re.sub(r"\W", "", p.name)
    return f


def mentions(snap: Snapshot, text: str) -> tuple[list[Person], list[str]]:
    """@names in a note -> (team members, problems). Matches a full name
    ("@Ben Catanese"), a full name without spaces ("@BenCatanese") or a first
    name ("@Joey"). Vendors never match."""
    people = team(snap)
    found: list[Person] = []
    problems: list[str] = []
    for m in re.finditer(r"@([A-Za-z][\w'.\-]*)", text or ""):
        after = text[m.start(1):].lower()
        word = m.group(1).rstrip(".").lower()
        hit = None
        full = sorted((p for p in people if after.startswith(p.name.lower())
                       and not after[len(p.name):len(p.name) + 1].isalnum()), key=lambda p: -len(p.name))
        if full:
            hit = full[0]
        else:
            squashed = [p for p in people if re.sub(r"\W", "", p.name).lower() == word]
            firsts = [p for p in people if first(p.name).lower() == word]
            if squashed:
                hit = squashed[0]
            elif len(firsts) == 1:
                hit = firsts[0]
            elif len(firsts) > 1:
                problems.append(f"@{m.group(1)} could be " + " or ".join(
                    "@" + re.sub(r"\W", "", p.name) for p in firsts))
            elif any(v.name.lower().startswith(word) for v in snap.vendors):
                problems.append(f"@{m.group(1)} is a vendor. Only Glenside's team can be asked here")
            else:
                problems.append(f"nobody on the team is called @{m.group(1)}")
        if hit and hit not in found:
            found.append(hit)
    return found, problems


def _due(j: "Jimmy", s: str) -> date | None:
    try:
        return date.fromisoformat((s or "").strip()) if (s or "").strip() else None
    except ValueError:
        return None


def default_due(j: "Jimmy") -> date:
    return add_business_days(j.cfg, j.today(), 1)


# ---- posting and answering ------------------------------------------------------
def post(j: "Jimmy", snap: Snapshot, author: Person, car: Car | None, body: str, due: str = "",
         to: list[Person] | None = None) -> str:
    """A note on a car (car may be None for an ask from someone's own page).
    @names in the body, plus anyone in `to`, each get an ask. Returns a short
    result line for the page."""
    if author is None or author.kind != "team":
        return "Only Glenside's team can post here."
    body = (body or "").strip()[:MAX_LEN]
    if not body:
        return "Type a note first."
    people, problems = mentions(snap, body)
    for p in to or []:
        if p not in people:
            people.append(p)
    if problems:
        return "Not posted: " + "; ".join(problems) + "."
    if car is None and not people:
        return "Pick who you need, or type @name."
    when = _due(j, due)
    if (due or "").strip() and when is None:
        return "Not posted: pick a due date."
    if people and when is None:
        when = default_due(j)
    if when is not None and when < j.today():
        return "Not posted: the due date has already passed."
    cid = _ins(j, comments, car_id=car.id if car else None, author=author.name, body=body)
    j.db.log("comment_posted", car_id=car.id if car else None, person=author.name, actor=author.name,
             comment_id=cid, body=body, mentions=[p.name for p in people])
    sent = []
    for p in people:
        if p.name == author.name:
            continue
        aid = _ins(j, team_asks, comment_id=cid, car_id=car.id if car else None, from_person=author.name,
                   to_person=p.name, text=body, due=when.isoformat(), status="open")
        j.db.log("team_ask_created", car_id=car.id if car else None, person=p.name, actor=author.name,
                 ask_id=aid, comment_id=cid, due=when.isoformat(), text=body)
        about = f" about {car.label}" if car else ""
        j._send(p, f"{T.SIGN}: {author.name} needs you{about}, due {fmt_date(when)}: \"{_short(body)}\"",
                kind="team_ask", cars=[car] if car else [])
        sent.append(first(p.name))
    if sent:
        return f"Sent to {', '.join(sent)}, due {fmt_date(when)}. It's at the top of their list."
    return "Note added."


def vendor_note(j: "Jimmy", snap: Snapshot, vendor: Person, car: Car, step: Any, body: str) -> str:
    """A vendor's "Note to Glenside" on one of their jobs (Marc, Dec 18). It goes in the car's notes (marked
    vendor) and on the car's manager's list; vendors never see the team's notes."""
    body = (body or "").strip()[:1000]
    if not body:
        return "Type your note first."
    cid = _ins(j, comments, car_id=car.id, author=vendor.name, body=body)
    j.db.log("vendor_note", car_id=car.id, step_id=step.id, person=vendor.name, actor=vendor.name, comment_id=cid,
             body=body)
    mgr = j._owner_of(snap, step)
    if mgr is not None:
        j._send(mgr, f"{T.SIGN}: note from {vendor.name} on {car.label} ({step.type}): \"{_short(body)}\"",
                kind="vendor_note", cars=[car], steps=[step])
    return "Note sent to Glenside. Thanks!"


def answer(j: "Jimmy", snap: Snapshot, p: Person, ask_id: int, text: str = "", done: bool = False) -> str:
    """The asked person answers (or taps Done). The answer posts back on the
    car's thread and goes on the asker's page."""
    a = next(iter(asks(j, ids=[ask_id])), None)
    if a is None or a["to_person"] != p.name:
        return "That ask isn't on your list."
    if a["status"] != "open":
        return "Already answered." if a["status"] == "done" else "That one is no longer needed."
    text = (text or "").strip()[:MAX_LEN]
    if not text and not done:
        return "Type your answer, or tap Done."
    reply = text or "Done."
    cid = _ins(j, comments, car_id=a["car_id"], author=p.name, body=reply, reply_to=a["id"])
    with j.db.engine.begin() as c:
        c.execute(update(team_asks).where(team_asks.c.id == a["id"])
                  .values(status="done", answer=reply, done_ts=j.now()))
    j.db.log("team_ask_answered", car_id=a["car_id"], person=p.name, actor=p.name, ask_id=a["id"],
             comment_id=cid, answer=reply, late=bool(a["due_date"] and a["due_date"] < j.today()))
    car = snap.car(a["car_id"]) if a["car_id"] else None
    asker = snap.person(a["from_person"])
    if asker is not None and asker.kind == "team" and asker.name != p.name:
        about = f" on {car.label}" if car else ""
        what = f"answered{about}: \"{_short(reply)}\"" if text else f"marked done{about}"
        j._send(asker, f"{T.SIGN}: {p.name} {what}\n(You asked: \"{_short(a['text'], 80)}\")",
                kind="team_ask_answered", cars=[car] if car else [])
    return f"Sent to {first(a['from_person'])}" + (" and posted on the car." if car else ".")


def withdraw(j: "Jimmy", ids: list[int], by: str) -> list[dict]:
    """Take asks nobody has answered off people's lists, without texting anyone. Returns the ones taken off. done_ts
    stays empty: it wasn't answered, so it doesn't count in anyone's response time."""
    off = [a for a in asks(j, ids=[int(x) for x in ids]) if a["status"] == "open"] if ids else []
    for a in off:
        with j.db.engine.begin() as c:
            c.execute(update(team_asks).where(team_asks.c.id == a["id"]).where(team_asks.c.status == "open")
                      .values(status=WITHDRAWN))
        j.db.log("team_ask_withdrawn", car_id=a["car_id"], person=a["to_person"], actor=by, ask_id=a["id"], text=a["text"])
    return off


def overdue_texts(j: "Jimmy", snap: Snapshot) -> None:
    """One text per ask, the first run in texting hours after its due date.
    Counts toward the person's daily limit (teamtexts.gate)."""
    for a in overdue(j):
        if a["overdue_texted_ts"]:
            continue
        p = snap.person(a["to_person"])
        with j.db.engine.begin() as c:
            c.execute(update(team_asks).where(team_asks.c.id == a["id"]).values(overdue_texted_ts=j.now()))
        if p is None or p.kind != "team":
            continue
        car = snap.car(a["car_id"]) if a["car_id"] else None
        about = f" about {car.label}" if car else f" about {gone}" if (gone := gone_label(j, a["car_id"])) else ""
        j.db.log("team_ask_overdue_text", car_id=a["car_id"], person=p.name, ask_id=a["id"],
                 due=a["due"], asked_by=a["from_person"])
        j._send(p, f"{T.SIGN}: {a['from_person']} is still waiting on you{about} (was due "
                   f"{fmt_date(a['due_date'])}): \"{_short(a['text'])}\"",
                kind="team_ask_overdue", cars=[car] if car else [])


def _short(s: str, n: int = 140) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


# ---- page pieces ----------------------------------------------------------------
CSS = """.thread{margin:0;padding:0;list-style:none}.thread li{padding:8px 0;border-bottom:1px solid #eee}
.thread li:last-child{border-bottom:0}.thread .who{font-weight:600}.thread small{color:#777;margin-left:6px}
.thread .body{white-space:pre-line;margin:3px 0}.thread .reply{margin:6px 0 0 14px;padding:6px 10px;
background:#f1f6fb;border-radius:8px}.at{color:#14365d;font-weight:600}
.chip{display:inline-block;font-size:12px;border-radius:12px;padding:2px 8px;margin:2px 4px 0 0;background:#eef1f5}
.chip.open{background:#fff4e5;color:#8a4b00}.chip.late{background:#fdecea;color:#c62828}.chip.done{background:#e8f5e9;color:#1b5e20}
.tags{margin:4px 0}.tags button{font-size:13px;padding:4px 8px;margin:2px 4px 2px 0}
textarea{font-size:15px;padding:7px;margin:3px 0;width:100%;box-sizing:border-box;min-height:64px;font-family:inherit}
.row2{display:flex;gap:8px;align-items:center}.row2 label{white-space:nowrap;font-size:14px}"""

TAG_JS = """<script>document.querySelectorAll('[data-tag]').forEach(function(b){b.onclick=function(){
var t=document.getElementById(b.dataset.for);var v=t.value;t.value=(v&&!/\\s$/.test(v)?v+' ':v)+'@'+b.dataset.tag+' ';t.focus()}});</script>"""


def _linkify(body: str, snap: Snapshot) -> str:
    """Highlight the @names that matched a team member (and only the name)."""
    names = set()
    for p in team(snap):
        names |= {p.name, re.sub(r"\W", "", p.name), first(p.name)}
    alts = "|".join(re.escape(escape(n)) for n in sorted(names, key=len, reverse=True))
    out = escape(body)
    if not alts:
        return out
    return re.sub(rf"@(?:{alts})(?![\w])", lambda m: f"<span class=at>{m.group(0)}</span>", out, flags=re.I)


def chip(j: "Jimmy", a: dict) -> str:
    who = escape(first(a["to_person"]))
    if a["status"] == "done":
        return f"<span class='chip done'>{who}: answered</span>"
    if a["status"] == WITHDRAWN:
        return f"<span class=chip>{who}: no longer needed</span>"
    late = a["due_date"] and a["due_date"] < j.today()
    return (f"<span class='chip {'late' if late else 'open'}'>Asked {who} · due {fmt_date(a['due_date'])}"
            f"{' · overdue' if late else ''}</span>")


def thread_html(j: "Jimmy", snap: Snapshot, car: Car, viewer: Person | None, me: str, base: str,
                when: Any) -> str:
    """The car page's notes section. `when` formats a timestamp."""
    rows = car_comments(j, car.id)
    by_ask = {a["id"]: a for a in asks(j, car_id=car.id)}
    replies: dict[int, list[dict]] = {}
    for r in rows:
        if r["reply_to"]:
            replies.setdefault(r["reply_to"], []).append(r)
    asks_by_comment: dict[int, list[dict]] = {}
    for a in by_ask.values():
        asks_by_comment.setdefault(a["comment_id"], []).append(a)
    n_open = sum(1 for a in by_ask.values() if a["status"] == "open")
    h = [f"<h2>Team notes ({len([r for r in rows if not r['reply_to']])}"
         f"{f', {n_open} open ask' + ('s' if n_open != 1 else '') if n_open else ''})</h2><div class=card>"]
    top = [r for r in rows if not r["reply_to"]]
    if top:
        # the notes sit at the top of the car page (Dec 22), so older ones fold away; an open ask never does
        shut = {r["id"] for r in top[:-SHOW_NOTES]
                if not any(a["status"] == "open" for a in asks_by_comment.get(r["id"], []))}
        if shut:
            top = [r for r in top if r["id"] in shut] + [r for r in top if r["id"] not in shut]
            h.append(f"<details><summary style='cursor:pointer;font-size:14px'>{len(shut)} older note{'s' if len(shut) != 1 else ''}"
                     "</summary>")
        h.append("<ul class=thread>")
        for i, r in enumerate(top):
            if shut and i == len(shut):
                h.append("</ul></details><ul class=thread>")
            vend = (w := snap.person(r["author"])) is not None and w.kind == "vendor"
            h.append(f"<li><span class=who>{escape(r['author'])}</span>"
                     + (" <span style='font-size:11px;background:#fff3e0;color:#8a4b00;border-radius:8px;padding:1px 6px'>"
                        "vendor note</span>" if vend else "")
                     + f"<small>{when(r['ts'])}</small>"
                     f"<div class=body>{_linkify(r['body'], snap)}</div>")
            mine = asks_by_comment.get(r["id"], [])
            if mine:
                h.append("<div>" + "".join(chip(j, a) for a in mine) + "</div>")
            for a in mine:
                for rep in replies.get(a["id"], []):
                    h.append(f"<div class=reply><span class=who>{escape(rep['author'])}</span>"
                             f"<small>{when(rep['ts'])}</small><div class=body>{escape(rep['body'])}</div></div>")
                if viewer is not None and a["status"] == "open" and a["to_person"] == viewer.name:
                    h.append(f"<form method=post action='{base}/act' class=reply>"
                             f"<input type=hidden name=me value='{escape(me)}'><input type=hidden name=action value=answer_ask>"
                             f"<input type=hidden name=ask value='{a['id']}'>"
                             f"<textarea name=answer placeholder='Your answer to {escape(first(a['from_person']))}'></textarea>"
                             f"<button class=go name=done value=0>Send answer</button><button name=done value=1>Done</button></form>")
            h.append("</li>")
        h.append("</ul>")
    else:
        h.append("<p style='margin:0;color:#666'>No notes yet.</p>")
    if viewer is not None:
        people = [p for p in team(snap) if p.name != viewer.name]
        h.append(f"<form method=post action='{base}/act' style='margin-top:10px'>"
                 f"<input type=hidden name=me value='{escape(me)}'><input type=hidden name=action value=comment>"
                 "<textarea id=note name=body placeholder='Add a note. Type @name to ask someone.'></textarea>"
                 "<div class=tags>" + "".join(
                     f"<button type=button data-tag='{escape(handle(p, team(snap)))}' data-for=note>@{escape(handle(p, team(snap)))}</button>"
                     for p in people) + "</div>"
                 f"<div class=row2><label>Due (for @asks)</label><input type=date name=due "
                 f"value='{default_due(j).isoformat()}' min='{j.today().isoformat()}'></div>"
                 "<button class=go>Post</button></form>" + TAG_JS)
    else:
        h.append("<p style='font-size:12px;color:#777;margin:8px 0 0'>Team: open this car from your Jimmy list "
                 "to add a note or ask someone.</p>")
    h.append("</div>")
    return "".join(h)


def ask_form(j: "Jimmy", snap: Snapshot, p: Person, base: str) -> str:
    """'Ask someone' on a person's own page, for asks that aren't on a car page."""
    people = [x for x in team(snap) if x.name != p.name]
    opts = "".join(f"<option>{escape(x.name)}</option>" for x in people)
    return (f"<details class=card><summary>Ask someone on the team</summary>"
            f"<form method=post action='{base}/act'><input type=hidden name=task value=newask>"
            f"<select name=to required><option value=''>Who do you need?</option>{opts}</select>"
            "<textarea name=body placeholder='What do you need? e.g. Sign the Manheim form' required></textarea>"
            "<input name=stock placeholder='Stock # (optional, puts it on that car)'>"
            f"<div class=row2><label>Due</label><input type=date name=due value='{default_due(j).isoformat()}' "
            f"min='{j.today().isoformat()}'></div><button class=go name=action value=ask>Send</button></form></details>")


def waiting_html(j: "Jimmy", snap: Snapshot, p: Person) -> str:
    """Asks this person sent that are still open (read only)."""
    mine = asks(j, frm=p.name, status="open")
    if not mine:
        return ""
    h = [f"<details class=card><summary>Waiting on others ({len(mine)})</summary><ul class=thread>"]
    for a in sorted(mine, key=lambda a: a["due"] or ""):
        car = snap.car(a["car_id"]) if a["car_id"] else None
        h.append(f"<li><span class=who>{escape(a['to_person'])}</span>{chip(j, a)}"
                 f"<div class=body>{escape(_short(a['text'], 200))}</div>"
                 + (f"<small style='margin:0'>{escape(car.label)}</small>" if car else "") + "</li>")
    h.append("</ul></details>")
    return "".join(h)


def gone_label(j: "Jimmy", car_id: str) -> str:
    """'C163919 2018 FORD ECOSPORT S' for a car that has left the stock list (sold, voided or deleted in Kintone), from
    Jimmy's own copy, so an ask about it still says which car. '' when it was never about a car."""
    if not car_id:
        return ""
    from .mirror import cars_current as t
    with j.db.engine.connect() as c:
        r = c.execute(select(t.c.stock, t.c.year, t.c.make, t.c.model).where(t.c.car_id == car_id)).first()
    return " ".join(str(x) for x in r if x) if r else ""


def gone_cell(j: "Jimmy", car_id: str) -> str:
    label = gone_label(j, car_id)
    return f"{escape(label)}<br><small>not in stock any more</small>" if label else "<small>not on a car</small>"


def board_html(j: "Jimmy", snap: Snapshot, q: str = "") -> str:
    """Manager dashboard: every ask past its due date."""
    from . import carpage
    late = sorted(overdue(j), key=lambda a: a["due"])
    if not late:
        return "<h3>Team asks overdue</h3><p>None. Every ask is answered or not due yet.</p>"
    today = j.today()
    rows = []
    for a in late:
        car = snap.car(a["car_id"]) if a["car_id"] else None
        where = (f"<a href='{escape(carpage.path(j.cfg, car))}{q}'><b>{escape(car.stock)}</b></a>"
                 f"<br><small>{escape(f'{car.year} {car.make} {car.model}')}</small>") if car else gone_cell(j, a["car_id"])
        rows.append(f"<tr><td>{escape(a['to_person'])}</td><td>{escape(a['from_person'])}</td><td>{where}</td>"
                    f"<td>{escape(_short(a['text'], 160))}</td><td>{fmt_date(a['due_date'])}</td>"
                    f"<td>{(today - a['due_date']).days}</td></tr>")
    return (f"<h3>Team asks overdue ({len(late)})</h3><table><tr><th>Waiting on</th><th>Asked by</th><th>Car</th>"
            f"<th>Ask</th><th>Due</th><th>Days over</th></tr>{''.join(rows)}</table>")
