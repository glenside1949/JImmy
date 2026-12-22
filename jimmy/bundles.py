"""One card for a pile of the same work (Marc, Dec 22: "everyones list cant be like that").

Marc's list had 192 items, an inspector's 190 and every driver's 55, because each car was its own card. When a
person has more than KEEP_APART items of the same kind, their list shows ONE card ("Check-in inspection: 86 cars")
that opens to every car in it, most money first, each with its own buttons. The page, the counts and the morning
text all count the pile as one item. Nothing is hidden for good: Find still finds every car.

Never bundled: a teammate's ask, an estimate to approve, an email sent to one person, a move that needs a second
look and urgent notices. Vendors' pages are unchanged.

Old notices also stop piling up: see note_live and tidy.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from .models import SOLD
from .todo import Task
from .util import local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Person, Snapshot

KEEP_APART = 3  # up to this many of a kind stay separate cards
PREVIEW = 3  # cars named on the closed card


@dataclass
class Bundle(Task):
    key: str = ""
    items: list[Task] = field(default_factory=list)
    clear: bool = False  # every item is a "Got it": one button clears them all


def _kind(t: Task) -> tuple[str, str, bool]:
    """(key, title with {n}, can clear all at once), or an empty key when the item always keeps its own card."""
    kind, _, ref = t.id.partition(":")
    head = t.title.partition(": ")[0]
    acts = [a for a, _ in t.actions]
    if kind == "insp":
        what = ref.rpartition(":")[2]
        return f"insp-{what}", ("Final inspection" if what == "final" else "Check-in inspection") + ": {n} cars", False
    if kind == "job" and "confirm_move" not in acts:
        to = t.detail.partition(", by ")[0].rpartition(" to ")[2]
        return f"job-{to}", "Move {n} cars to " + to, False
    if kind == "own":
        if "seen" in acts and len(acts) > 1:
            return ("own-send", "Send {n} cars to their vendors", False) if acts[0] == "start" else \
                ("own-pick", "Pick a vendor for {n} jobs", False)
        titles = {"Needs scheduling": "Needs scheduling: {n} jobs", "Late": "Late at the vendor: {n} jobs",
                  "Vendor waiting on us": "Vendors waiting on us: {n} jobs"}
        return (f"own-{head}", titles[head], False) if head in titles else ("", "", False)
    if kind == "off":
        return "off", "{n} cars behind for their sale", True
    if kind == "note" and t.group == "Updates" and not t.urgent:
        return "note", "{n} updates to read", True
    if kind == "step":
        return f"step-{head}", head + ": {n} cars", False
    if kind == "inbox" and head == "Check email":
        return "inbox", "Check {n} emails", False
    more = {"arb": "{n} cars", "sarb": "{n} cars", "crd": "{n} cars", "prun": "{n} cars"}
    if kind in more:
        return f"{kind}-{t.group}", t.group + ": " + more[kind], False
    return "", "", False


def wrap(tasks: list[Task], p: "Person") -> list[Task]:
    """The list as it's shown: ranked items with each pile folded into one card, in its best item's place."""
    if p.kind != "team":
        return tasks
    keyed = []
    for t in tasks:
        key, title, clear = _kind(t)
        keyed.append((t, f"{key}|{t.for_name}" if key and t.to_do else "", title, clear))
    sizes = Counter(k for _, k, _, _ in keyed if k)
    out: list[Task] = []
    made: dict[str, Bundle] = {}
    for t, key, title, clear in keyed:
        n = sizes.get(key, 0)
        if n <= KEEP_APART:
            out.append(t)
            continue
        b = made.get(key)
        if b is None:  # first = the most valuable one: its place, its reason
            b = made[key] = Bundle(f"all:{key}", t.group, title.format(n=n), key=key, clear=clear, for_name=t.for_name,
                                   must=True, score=t.score, why=t.why, waiting=t.waiting,
                                   waiting_vendor=t.waiting_vendor)
            out.append(b)
        b.items.append(t)
        b.urgent = b.urgent or t.urgent
    rank = 0
    for t in out:
        if t.to_do:
            rank += 1
            t.rank = rank
    for b in made.values():
        for t in b.items:
            t.rank = 0
    return out


def summary(j: "Jimmy", snap: "Snapshot", p: "Person", tasks: list[Task] | None = None) -> tuple[int, int]:
    """(items, needing attention) the way the person sees them. For the texts, People and the owner's team table."""
    from . import todo
    ts = wrap(todo.tasks_for(j, snap, p) if tasks is None else tasks, p)
    return len(ts), sum(1 for t in ts if t.urgent)


# ---- the card -------------------------------------------------------------------------------------------
CSS = """.bundle>details>summary{display:flex;align-items:center;justify-content:center;background:#14365d;color:#fff;border-radius:8px;padding:11px;
font-size:16px;margin:4px 0 2px;list-style:none}.bundle>details>summary::-webkit-details-marker{display:none}
.bundle>details[open]>summary{background:#fff;color:#14365d;border:1px solid #14365d}
.bundle .card{border:1px solid #e2e5ea;box-shadow:none}.bundle .card.urgent{border-left:4px solid #c62828}.bundle form.allseen{margin:4px 0}"""

# A tap inside an open pile comes back to it still open (once, within the hour).
JS = """<script>(function(){var K='bn:'+location.pathname,B=[].slice.call(document.querySelectorAll('.bundle>details'));if(!B.length)return;
B.forEach(function(d){d.addEventListener('click',function(e){if(d.open&&e.target.closest('.card .card a,.card .card button'))try{
sessionStorage.setItem(K,JSON.stringify([d.dataset.b,Date.now()]))}catch(x){}})});
try{var s=JSON.parse(sessionStorage.getItem(K)||'[]');sessionStorage.removeItem(K);
if(s[1]&&Date.now()-s[1]<36e5)B.forEach(function(d){if(d.dataset.b==s[0])d.open=true})}catch(e){}})();</script>"""


def _where_from(b: Bundle) -> str:
    """Moves: how many cars wait at each place."""
    c = Counter(t.detail.partition(" to ")[0] for t in b.items)
    return "From " + ", ".join(f"{k} ({n})" for k, n in c.most_common(6)) + (" and more" if len(c) > 6 else "") + "."


def card(j: "Jimmy", snap: "Snapshot", p: "Person", base: str, b: Bundle, n_tasks: int) -> list[str]:
    from . import blocking, todo
    n = len(b.items)
    out = [f"<div class='card bundle{' urgent' if b.urgent else ''}'><div class=tag><b>#{b.rank}</b> · {escape(b.group)}</div>"
           f"<div class=t>{escape(b.title)}</div>"]
    waits = blocking.tag(b, p)
    if waits:
        out.append(f"<div class=wait>&#9203; {escape(waits)}</div>")
    first = "; ".join(t.title.partition(": ")[2] if b.key.startswith(("own-", "step-", "inbox")) and ": " in t.title else t.title
                      for t in b.items[:PREVIEW])
    out.append("<div class=d>" + (escape(_where_from(b)) + "<br>" if b.key.startswith("job-") else "")
               + "Start with: " + escape(first)
               + (f"; and {n - PREVIEW} more" if n > PREVIEW else "") + "</div>")
    out.append(f"<details data-b='{escape(b.key, quote=True)}'><summary>Show all {n}</summary>")
    for t in b.items:
        out.extend(todo._card(j, snap, p, base, t, n_tasks))
    out.append("</details>")
    if b.clear:
        ids = ",".join(t.id for t in b.items)
        out.append(f"<form class=allseen method=post action='{base}/act' enctype='multipart/form-data'>"
                   f"<input type=hidden name=task value='{escape(b.id, quote=True)}'><input type=hidden name=ids value='{escape(ids, quote=True)}'>"
                   + (f"<input type=hidden name=for value='{escape(b.for_name, quote=True)}'>" if b.for_name else "")
                   + f"<button name=action value=seenall>Got it, clear all {n}</button></form>")
    out.append("</div>")
    return out


def clear_all(j: "Jimmy", snap: "Snapshot", p: "Person", ids: str, act: Any) -> str:
    """"Got it, clear all": only what was on the page when they tapped, and only their own clearable items."""
    from . import todo
    want = {x for x in (ids or "").split(",") if x}
    n = 0
    for t in todo.tasks_for(j, snap, p):
        if t.id in want and _kind(t)[2]:
            act(t.id, {"for": t.for_name})
            n += 1
    return f"Cleared {n}." if n else "Already cleared."


# ---- old notices ------------------------------------------------------------------------------------------
# The live list already has an item for these, right up to date, so the notice never becomes a second card.
LIVE_KINDS = {"off_track", "pull_flags", "cr_drop", "arbitration", "statements_nudge", "inbox_urgent",
              "pulled_from_run"}  # "tell Manheim": gone for good (Marc, Dec 22)
# A person has to look: stays until "Got it" (or the car is sold), on its own card.
MUST_SEE = {"problem", "work_without_approval", "needs_human", "major_mechanical", "waiting_on_glenside",
            "waiting_on_glenside_nudge", "waiting_on_glenside_escalated", "no_response_mgr", "alert",
            "known_issue"}  # asks whether to fix it instead
TODAY_ONLY = {"auction_missing", "auction_list"}
FYI_DAYS = 3  # everything else is news: it clears itself after this many days (History keeps it)


def note_live(j: "Jimmy", snap: "Snapshot", m: dict) -> bool:
    """Does this held notice still belong on the person's list?"""
    kinds = set((m["provider_id"] or "").split("+"))
    if kinds & MUST_SEE:
        ids = m["car_ids"] or []
        cars = [snap.car(i) for i in ids]
        return not ids or any(c is not None and c.status != SOLD for c in cars)
    if kinds and kinds <= LIVE_KINDS:
        return False
    day = local(j.cfg, m["ts"]).date()
    if kinds and kinds <= TODAY_ONLY:
        return day == j.today()
    return day > j.today() - timedelta(days=FYI_DAYS)


def tidy(j: "Jimmy", snap: "Snapshot") -> int:
    """Hourly: let go of team notices that no longer belong on a list. Sends nothing; the messages stay in History."""
    from .todo import COVERED_KINDS
    team = {p.name for p in snap.team}
    old = [m for m in j.db.held() if m["person"] in team and m["provider_id"] not in COVERED_KINDS
           and not note_live(j, snap, m)]
    if old:
        j.db.release([m["id"] for m in old])
        j.db.log("old_notices_cleared", count=len(old), by_person=dict(Counter(m["person"] for m in old)))
    return len(old)
