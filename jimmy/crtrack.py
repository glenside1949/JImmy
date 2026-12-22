"""CR tracker (Marc, Dec 21: "Cars need a CR once they're on the runlist but I want a page that can show a list of
all cars and their CR status as sometimes they don't sell and we need to redo them. The CR is a critical step
before the sale ... reimagine it so it's more of a dashboard that can be drilled down to lists").

Office > CR tracker (/dashboard/crs) is the dashboard; every number on it opens the matching cars on
/dashboard/crs/list. "CR" here is the condition report the car is SOLD on, not the one we bought it on (that is
"Incoming CR", see crdrop.py).

Where a car's CR comes from, newest date wins (a tie goes to Jimmy):
* Kintone's CR, CR Date and CR Notes fields (purchase.py items run_cr / run_cr_date / run_cr_notes), read live;
  the last uploaded Inventory export (checkinimport.py) stands in when the live record has none of the three;
* a CR logged here ("New CR": number + date), or a sale CR typed for CR drops when it differs from Kintone's.

Statuses, for a car on an upcoming run (Target Run Date today or later, not pulled from that run):
* Needs CR    no CR, or a CR date with no number
* Redo CR     someone tapped Redo, the Kintone note says so (FIX-CR, NEEDS NEW CR, RE-CR), the CR is older than
              the limit (Settings, 30 days to start), or it's dated before we bought the car
* Decide      the car ran since its CR and didn't sell, or the Kintone note says SKIP though it's on a run: a
              person taps "CR still good" or "Redo CR"
* CR good     none of the above
* No CR needed   marked by hand here
Everything else is "Not on a run": a car needs no CR until it's on a run list.

Which sales a car ran in comes from the run lists Jimmy keeps for each sale (pulled.py, kv runlist:<sale>, from
Dec 21 on) and from a Target Run Date that has passed; pulled cars don't count as having run.

Who gets them done (Marc, Dec 21: "rob manages it for now"): the person picked in Settings, else an active Owner named
Rob, else the escalation owner. They get ONE item on their daily list, "CRs for the <sale> run", with every car on the
next run that still needs one. It has no button to clear it: it goes away when the cars have good CRs.

Kept in Jimmy's own database (kv "crt:<car id>"), logged (event cr_tracker), nothing is written to Kintone, no texts.
Works in read-only mode. Owners, managers and CR Disputes change things; Billing looks; vendors never see it.
"""
from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode

from fastapi import Request

from . import salecal
from .models import IN_STOCK, PENDING
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Snapshot

KEY = "crt:"  # + car id -> {"logs": [{"cr","date","by","on"}], "mark": {"kind","sig","why","by","on"}}
KEY_DAYS = "setting:crtrack:max_days"
DEFAULT_DAYS = 30
KEY_WHO = "setting:crtrack:manager"  # name; blank = Rob (see manager())

NEED, REDO, DECIDE, GOOD, SKIP, OFF = "need", "redo", "decide", "good", "skip", "off"
STATUSES = (NEED, REDO, DECIDE, GOOD, SKIP, OFF)
TODO = (NEED, REDO, DECIDE)
LABEL = {NEED: "Needs CR", REDO: "Redo CR", DECIDE: "Decide", GOOD: "CR good", SKIP: "No CR needed", OFF: "Not on a run"}
SUB = {NEED: "on a run, no CR yet", REDO: "old, or needs fixing", DECIDE: "didn't sell: still good?",
       GOOD: "ready for the sale", SKIP: "marked by hand", OFF: "no CR needed until it is"}
FILL = {NEED: "#c62828", REDO: "#b45309", DECIDE: "#f2c14e", GOOD: "#2e7d32", SKIP: "#8a919c", OFF: "#c9cdd3"}
INK = {NEED: "#fff", REDO: "#fff", DECIDE: "#3d2f00", GOOD: "#fff", SKIP: "#fff", OFF: "#1f2328"}

SCORES = [("45", "4.5 to 5.0", 4.5, 5.0), ("40", "4.0 to 4.4", 4.0, 4.4), ("35", "3.5 to 3.9", 3.5, 3.9),
          ("0", "Under 3.5", 0.0, 3.4)]
AGES = [("7", "0 to 7 days", 0, 7), ("14", "8 to 14 days", 8, 14), ("30", "15 to 30 days", 15, 30),
        ("31", "Over 30 days", 31, 10 ** 6)]

_FIX = re.compile(r"(?<!NOT )\bFIX\b(?!ED)|\bNEEDS? (?:A )?NEW CR\b|\bRE-?CR\b")
_SKIP = re.compile(r"\bSKIP\b|\bNO RUN\b")
_NO_NUMBER = re.compile(r"\bNO # ?CR\b")


# ---- one car's CR ------------------------------------------------------------------------------
@dataclass
class Row:
    car: "Car"
    status: str = OFF
    why: str = ""
    cr: float | None = None
    on: date | None = None  # CR date
    source: str = ""
    notes: str = ""
    warn: str = ""
    run: date | None = None  # the upcoming run it's on
    ran: list[date] = field(default_factory=list)  # sales it ran in since this CR
    mark: dict = field(default_factory=dict)
    logs: list[dict] = field(default_factory=list)
    days: int | None = None  # CR age


def _d(v: Any) -> date | None:
    s = str(v or "").strip()
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$", s)
        try:
            return date(int(m[3]) + (2000 if len(m[3]) == 2 else 0), int(m[1]), int(m[2])) if m else None
        except ValueError:
            return None


def max_days(j: "Jimmy") -> int:
    try:
        return int(j.db.get(KEY_DAYS) or DEFAULT_DAYS)
    except ValueError:
        return DEFAULT_DAYS


def _load(raw: str | None) -> dict:
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def _sig(r: Row, notes: bool) -> list:
    """What a mark was made against: a new CR (or a changed note) ends it by itself."""
    return [r.cr, r.on.isoformat() if r.on else ""] + ([r.notes] if notes else [])


class Tracker:
    """Everything the page needs, read once: marks, typed sale CRs, past run lists and pulled cars."""

    def __init__(self, j: "Jimmy") -> None:
        from . import crdrop, pulled
        self.j, self.today, self.limit = j, j.today(), max_days(j)
        self.moves = salecal.moves(j)
        n = len(KEY)
        self.saved = {k[n:]: _load(v) for k, v in j.db.get_prefix(KEY).items()}
        n2 = len(crdrop.KEY_SALE)
        self.typed = {k[n2:]: _load(v) for k, v in j.db.get_prefix(crdrop.KEY_SALE).items()}
        self.lists: list[tuple[date, set[str]]] = []
        for k, v in j.db.get_prefix(pulled.LIST_KEY).items():
            d = _d(k[len(pulled.LIST_KEY):])
            try:
                ids = {str(x) for x in json.loads(v)}
            except (ValueError, TypeError):
                continue
            if d and d < self.today:
                self.lists.append((d, ids))
        self.pulled = {(r["sale"], r["car_id"]) for r in pulled.all_pulls(j)}
        # flagged because its run date moved off the sale beforehand: it didn't run either
        self.moved = {(r["sale"], r["car_id"]) for r in pulled.all_pulls(j, flags=True)
                      if r.get("reason") == pulled.AUTO_MOVED}

    def _run(self, car: "Car") -> date | None:
        return self.moves.get(car.target_sale, car.target_sale) if car.target_sale else None

    def _newest(self, r: Row, saved: dict) -> None:
        """Fill in the current CR: the newest of Kintone's, the ones logged here and a typed sale CR."""
        from .crdrop import parse_cr
        p = r.car.purchase or {}
        cr, on, notes, src = parse_cr(p.get("run_cr")), _d(p.get("run_cr_date")), p.get("run_cr_notes"), "Kintone"
        if cr is None and on is None and not notes:
            old = (p.get("history") or {}).get("fields") or {}
            cr, on, src = parse_cr(old.get("cr_score")), _d(old.get("cr_date")), "last Kintone export"
        r.notes = notes.strip() if isinstance(notes, str) else ""
        picks: list[tuple[date, int, float | None, date | None, str]] = []
        if cr is not None or on is not None:
            picks.append((min(on, self.today) if on else date.min, 0, cr, on, src))
        t = self.typed.get(r.car.id) or {}
        tcr, ton = parse_cr(t.get("cr")), _d(t.get("on"))
        if tcr is not None and ton and tcr != cr:
            picks.append((ton, 1, tcr, ton, f"typed by {t.get('by') or '?'}"))
        for i, x in enumerate(r.logs):
            xd = _d(x.get("date"))
            if xd:
                picks.append((xd, 2 + i, parse_cr(x.get("cr")), xd, f"logged by {x.get('by') or '?'}"))
        if picks:
            _, _, r.cr, r.on, r.source = max(picks, key=lambda x: x[:2])
        if r.on:
            r.days = max((self.today - r.on).days, 0)
            if r.on > self.today:
                r.warn = "CR date is in the future: check it"

    def row(self, car: "Car") -> Row:
        saved = self.saved.get(car.id, {})
        r = Row(car, mark=saved.get("mark") or {}, logs=saved.get("logs") or [])
        self._newest(r, saved)
        run = self._run(car)
        if run and run >= self.today and (run.isoformat(), car.id) not in self.pulled:
            r.run = run
        kind = r.mark.get("kind", "")
        if kind in (REDO, GOOD) and r.mark.get("sig") != _sig(r, kind == GOOD):
            r.mark, kind = {}, ""  # there's a newer CR (or note) since it was tapped
        ok_on = _d(r.mark.get("on")) if kind == GOOD else None
        since = ok_on or (min(r.on, self.today) if r.on else None)
        if since:
            sales = {d for d, ids in self.lists if car.id in ids}
            if run and run < self.today:
                sales.add(run)
            r.ran = sorted(d for d in sales if d >= since and (d.isoformat(), car.id) not in self.pulled
                           and (d.isoformat(), car.id) not in self.moved)
        r.status, r.why = self._judge(r, kind, ok_on)
        return r

    def _judge(self, r: Row, kind: str, ok_on: date | None) -> tuple[str, str]:
        by = r.mark.get("by") or "?"
        why = f": {r.mark['why']}" if r.mark.get("why") else ""
        if kind == SKIP:
            return SKIP, f"Marked by {by}{why}"
        if kind == REDO:
            return REDO, f"{by} asked for a new one{why}"
        ran = f"Ran {', '.join(salecal.label(d) for d in r.ran[-3:])} and didn't sell" if r.ran else ""
        if r.run is None:
            if ran:
                return OFF, f"{ran}. Check the CR when it gets a new run date"
            pulled = r.car.target_sale and (self._run(r.car).isoformat(), r.car.id) in self.pulled
            return OFF, "Pulled from its run" if pulled else ""
        # the Kintone note is about Kintone's CR: a newer one logged in Jimmy, or "CR still good", settles it
        note = r.notes.upper() if ok_on is None and not r.source.startswith(("logged", "typed")) else ""
        skip = bool(_SKIP.search(note))
        if r.on is None and r.cr is None:
            return (DECIDE, "The Kintone note says skip, but it's on a run") if skip else (NEED, "No CR yet")
        if _FIX.search(note):
            return REDO, "The Kintone note says it needs a new or fixed CR"
        if r.cr is None and ok_on is None and not _NO_NUMBER.search(note):
            return NEED, f"CR dated {fmt_date(r.on)}, but no number" if r.on else "No CR yet"
        if r.on and r.car.purchase_date and r.on < r.car.purchase_date and ok_on is None:
            return REDO, f"The CR is from before we bought it ({fmt_date(r.car.purchase_date)})"
        start = ok_on or r.on
        if start and (self.today - start).days > self.limit:
            return REDO, f"The CR is {(self.today - r.on).days if r.on else '?'} days old (limit {self.limit})"
        if ran:
            return DECIDE, ran
        if skip:
            return DECIDE, "The Kintone note says skip, but it's on a run"
        if ok_on:
            return GOOD, f"{by} said it's still good {fmt_date(ok_on)}{why}"
        return GOOD, ""

    def rows(self, snap: "Snapshot") -> list[Row]:
        """Every car in stock, and sold-awaiting-payment cars only while they're still on a run."""
        rs = [self.row(c) for c in snap.cars if c.status in (IN_STOCK, PENDING)]
        rs = [r for r in rs if r.car.status == IN_STOCK or r.run is not None]
        far = date.max
        return sorted(rs, key=lambda r: (r.run or far, STATUSES.index(r.status), r.car.stock))


# ---- changing it -------------------------------------------------------------------------------
def can_edit(j: "Jimmy", p: Any) -> bool:
    from . import crdrop
    return crdrop.can_edit(j, p)


def act(j: "Jimmy", snap: "Snapshot", p: Any, form: dict[str, str]) -> str:
    from .crdrop import parse_cr
    if not can_edit(j, p):
        return "Only owners, managers and whoever has CR Disputes can change the CR tracker."
    car = snap.car(form.get("car", ""))
    if car is None:
        return "That car isn't in stock any more."
    act_, why = form.get("action", ""), (form.get("why") or "").strip()[:300]
    r = Tracker(j).row(car)
    saved = _load(j.db.get(KEY + car.id))
    logs = saved.get("logs") or []
    now = j.now().isoformat()
    mark = {"why": why, "by": p.name, "on": j.today().isoformat(), "ts": now}
    if act_ == "log":
        cr, on = parse_cr(form.get("cr")), _d(form.get("date")) or (j.today() if not form.get("date") else None)
        if cr is None:
            return "Not saved: a CR looks like 4.7."
        if on is None or on > j.today():
            return "Not saved: the CR date can't be in the future."
        logs.append({"cr": cr, "date": on.isoformat(), "by": p.name, "on": now})
        saved.update(logs=logs, mark={})
        msg = f"Stock {car.stock}: CR {cr:g} dated {fmt_date(on)} saved."
        if r.on and on < min(r.on, j.today()):
            msg += f" It already has a newer one ({fmt_date(r.on)}), so that one still counts."
    elif act_ == REDO:
        saved["mark"] = {"kind": REDO, "sig": _sig(r, False), **mark}
        msg = f"Stock {car.stock} is marked Redo CR. It clears when a new CR comes in."
    elif act_ == GOOD:
        if r.cr is None and r.on is None:
            return "There's no CR on that car yet."
        saved["mark"] = {"kind": GOOD, "sig": _sig(r, True), **mark}
        msg = f"Stock {car.stock}: CR still good, saved with your name."
    elif act_ == SKIP:
        saved["mark"] = {"kind": SKIP, **mark}
        msg = f"Stock {car.stock} is marked No CR needed."
    elif act_ == "clear":
        saved["mark"] = {}
        msg = f"Stock {car.stock}: mark removed."
    elif act_ == "unlog" and logs:
        x = logs.pop()
        saved["logs"] = logs
        msg = f"Stock {car.stock}: CR {x.get('cr')} dated {fmt_date(_d(x.get('date')))} removed."
    else:
        return "Nothing changed."
    j.db.put(KEY + car.id, json.dumps(saved))
    j.db.log("cr_tracker", car_id=car.id, person=p.name, actor=p.name, action=act_, why=why, cr=form.get("cr", ""),
             cr_date=form.get("date", ""))
    return msg


# ---- the daily list ------------------------------------------------------------------------------
def manager(j: "Jimmy", snap: "Snapshot") -> Any:
    from . import pulled
    p = snap.person(j.db.get(KEY_WHO) or "")
    if p is not None and p.kind == "team" and p.contact_status != "Inactive" and can_edit(j, p):
        return p
    return pulled.decider(j, snap)


def next_todo(j: "Jimmy", snap: "Snapshot") -> tuple[date | None, list[Row]]:
    """The next run and its cars without a good CR."""
    on = [r for r in Tracker(j).rows(snap) if r.run]
    sale = min((r.run for r in on), default=None)
    return sale, [r for r in on if r.run == sale and r.status in TODO]


def for_sale(j: "Jimmy", snap: "Snapshot", sale: date) -> dict[str, Any]:
    """Cars on this sale's run that still need a CR (the tracker's own to-do), for the recon board and the TV:
    on = cars on the run, todo = how many need one, why = "3 no CR, 1 redo"."""
    on = [r for r in Tracker(j).rows(snap) if r.run == sale]
    n = Counter(r.status for r in on)
    words = {NEED: "no CR", REDO: "redo", DECIDE: "to decide"}
    return {"on": len(on), "todo": sum(n[s] for s in TODO), "why": ", ".join(f"{n[s]} {w}" for s, w in words.items() if n[s])}


def board_tile(j: "Jimmy", snap: "Snapshot", signed_in: bool) -> str:
    """The recon board's tile (Marc, Dec 22: "the number of cars needing a CR for this weeks auction"). The CR
    tracker needs a sign-in, so the shared board link shows the number without a link."""
    from . import auction
    sale = auction.sale_for(j)
    d = for_sale(j, snap, sale)
    if not d["on"]:
        return ""
    num = f"<b>{d['todo']}</b>"
    if signed_in:
        num = f"<a href='{_href(status='todo', run=sale.isoformat())}'>{num}</a>"
    return (f"<div class={'warn' if d['todo'] else 'ok'}>{num}need a CR"
            f"<small style='display:block;color:#555;font-size:12px;margin-top:2px'>for {escape(salecal.label(sale))}"
            f"{': ' + d['why'] if d['why'] else ''}</small></div>")


def tasks(j: "Jimmy", snap: "Snapshot", p: Any, show: int = 40) -> list:
    who = manager(j, snap)
    if who is None or who.name != p.name:
        return []
    from . import todo
    sale, rs = next_todo(j, snap)
    if not rs:
        return []
    lines = [f"{r.car.label}: {LABEL[r.status]} ({r.why})" for r in rs[:show]]
    more = f"\n...and {len(rs) - show} more" if len(rs) > show else ""
    n = len(rs)
    return [todo.Task("crs:next", "CRs to get done",
                      f"CRs for the {salecal.label(sale)} run: {n} car{'s' if n != 1 else ''}",
                      "Each car drops off once it has a good CR.\n" + "\n".join(lines) + more,
                      [("open", "Open the CR tracker")], href=url(status="todo", run=sale.isoformat()), urgent=True)]


# ---- drilling down -----------------------------------------------------------------------------
FILTERS = ("status", "run", "score", "age", "q")


def _band(bands: list, key: str, x: float | None) -> bool:
    return any(k == key and x is not None and lo <= x <= hi for k, _l, lo, hi in bands)


def pick(rows: list[Row], f: dict[str, str]) -> list[Row]:
    st, run, score, age, q = (f.get(k, "") for k in FILTERS)
    out = rows
    if st == "todo":
        out = [r for r in out if r.status in TODO]
    elif st:
        out = [r for r in out if r.status == st]
    if run == "on":
        out = [r for r in out if r.run]
    elif run:
        out = [r for r in out if r.run and r.run.isoformat() == run]
    if score:
        out = [r for r in out if _band(SCORES, score, r.cr)]
    if age:
        out = [r for r in out if _band(AGES, age, r.days)]
    for w in q.lower().split():
        out = [r for r in out if w in " ".join((r.car.stock, r.car.vin, r.car.year, r.car.make, r.car.model, r.notes, r.why,
                                                r.car.source, r.car.current_location or "")).lower()]
    return out


def url(f: dict[str, str] | None = None, path: str = "/dashboard/crs/list", **kw: str) -> str:
    d = {k: v for k, v in {**(f or {}), **kw}.items() if v and k in FILTERS}
    return path + (f"?{urlencode(d)}" if d else "")


def _href(*a: Any, **kw: Any) -> str:
    return escape(url(*a, **kw), quote=True)


# ---- the pages -----------------------------------------------------------------------------------
CSS = """.crt a{color:inherit}.crt .hero{display:flex;gap:18px;align-items:center;flex-wrap:wrap}
.crt .hero .n{font-size:40px;font-weight:700;line-height:1}.crt .hero .t{flex:1 1 260px;font-size:15px}
.crt .hero .t b{font-size:18px}.crt h3{margin:0 0 4px}.crt .sub{color:#555;font-size:13.5px;margin:0 0 10px}
.crt .tiles{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin:12px 0}
.crt .tile{background:#fff;border-radius:12px;padding:12px;text-decoration:none;border-top:5px solid;
box-shadow:0 1px 2px rgba(0,0,0,.06);font-size:12.5px;color:#555;display:block}
.crt .tile b{display:block;font-size:28px;color:#1f2328;line-height:1.15}.crt .tile strong{display:block;color:#1f2328;font-size:14px}
.crt .run{display:grid;grid-template-columns:150px 1fr;gap:6px 14px;align-items:center;padding:9px 0;border-top:1px solid #eee}
.crt .run small{display:block}.crt .bar{display:flex;gap:2px;height:30px}
.crt .bar a{display:flex;align-items:center;justify-content:center;font-weight:700;font-size:13px;text-decoration:none;min-width:22px}
.crt .bar a:first-child{border-radius:4px 0 0 4px}.crt .bar a:last-child{border-radius:0 4px 4px 0}
.crt .bar a:only-child{border-radius:4px}.crt .bar a:hover,.crt .hb:hover .f{filter:brightness(1.12)}
.crt .leg{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12.5px;color:#444;margin-top:8px}
.crt .leg i{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:5px;vertical-align:-1px}
.crt .two{display:grid;grid-template-columns:1fr 1fr;gap:12px}.crt .two .card{margin:0}
.crt .hb{display:grid;grid-template-columns:96px 1fr 34px;gap:8px;align-items:center;text-decoration:none;font-size:13.5px;min-height:32px}
.crt .hb .f{height:16px;background:#56606e;border-radius:0 4px 4px 0;display:block}.crt .hb b{text-align:right}
.crt .st{display:inline-block;border-radius:999px;padding:3px 10px;font-size:12.5px;font-weight:700;white-space:nowrap}
.crt .num{font-size:19px;font-weight:700}.crt .warn{color:#8a5a00;font-size:13px;font-weight:600}
.crt .chips{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 8px}.crt .chips a{border:1px solid #c9cdd3;border-radius:999px;
padding:6px 12px;font-size:13.5px;text-decoration:none;background:#fff}.crt .chips a.on{background:#33373d;color:#fff;border-color:#33373d}
.crt .find{display:flex;gap:8px;margin:0 0 4px}.crt .find input{flex:1;min-width:0;font:inherit;padding:9px;border:1px solid #c9cdd3;border-radius:8px}
.crt .find button{padding:9px 16px;font-size:15px}
.crt summary{cursor:pointer;font-size:13.5px;font-weight:600}.crt .ed{margin-top:8px;display:grid;gap:8px;max-width:330px}
.crt .ed form{min-width:0;display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.crt .ed input:not([type=hidden]){font-size:15px;padding:7px;border:1px solid #c9cdd3;border-radius:7px;width:auto;box-sizing:border-box}
.crt .ed input[name=cr]{width:64px}.crt .ed input[name=why]{flex:1 1 100%;min-width:0;max-width:100%}.crt .ed button{font-size:13px;padding:8px 11px}
.crt .more{display:inline-block;margin-top:8px;font-weight:600}
@media (max-width:760px){.crt .tiles{grid-template-columns:1fr 1fr}.crt .two{grid-template-columns:1fr}
.crt .run{grid-template-columns:1fr}.crt .bar a{min-height:44px}.crt .bar{height:44px}.crt .chips a{padding:11px 14px}
.crt .hb{min-height:44px}.crt .ed{max-width:none;grid-template-columns:minmax(0,1fr)}}"""


def _st(s: str) -> str:
    return f"<span class=st style='background:{FILL[s]};color:{INK[s]}'>{LABEL[s]}</span>"


def _cr_cell(r: Row) -> str:
    if r.cr is None and r.on is None:
        return "<span class=muted>none</span>"
    n = f"<span class=num>{r.cr:.1f}</span>" if r.cr is not None else "<span class=muted>no number</span>"
    age = "" if r.days is None else "today" if r.days == 0 else f"{r.days} day{'s' if r.days != 1 else ''} old"
    return (n + (f"<br><small>{fmt_date(r.on)}{' · ' + age if age and not r.warn else ''}</small>" if r.on else "")
            + (f"<br><span class=warn>{escape(r.warn)}</span>" if r.warn else ""))


def _editor(j: "Jimmy", r: Row, back: str) -> str:
    hid = (f"<input type=hidden name=car value='{escape(r.car.id, quote=True)}'>"
           f"<input type=hidden name=back value='{escape(back, quote=True)}'>")
    today = j.today().isoformat()

    def btn(a: str, label: str) -> str:
        return f"<button class=sec name=action value={a}>{label}</button>"
    marks = ""
    if r.mark.get("kind") != REDO:
        marks += btn(REDO, "Redo CR")
    if r.cr is not None or r.on is not None:
        if r.status in (REDO, DECIDE):
            marks += btn(GOOD, "CR still good")
    if r.mark.get("kind") != SKIP:
        marks += btn(SKIP, "No CR needed")
    if r.mark.get("kind"):
        marks += btn("clear", f"Undo &ldquo;{LABEL[r.mark['kind']]}&rdquo;")
    if r.logs:
        marks += btn("unlog", f"Remove logged CR {escape(str(r.logs[-1].get('cr')))}")
    return (f"<details><summary>Update</summary><div class=ed><form method=post action='/dashboard/crs'>{hid}"
            f"<input name=cr inputmode=decimal placeholder='4.7' aria-label='New CR' required>"
            f"<input type=date name=date value='{today}' max='{today}' aria-label='CR date'>"
            "<button name=action value=log>Save new CR</button></form>"
            f"<form method=post action='/dashboard/crs'>{hid}<input name=why placeholder='Why (optional)' maxlength=300 "
            f"aria-label='Why'>{marks}</form></div></details>")


def table(j: "Jimmy", rows: list[Row], back: str, edit: bool) -> str:
    from . import carpage
    out = []
    for r in rows:
        c = r.car
        ymm = " ".join(x for x in (c.year, c.make, c.model) if x)
        note = f"<br><small>Kintone note: {escape(r.notes)}</small>" if r.notes else ""
        out.append(f"<tr><td><a href='/dashboard{escape(carpage.path(j.cfg, c), quote=True)}'><b>{escape(c.stock or c.vin[-6:])}</b></a>"
                   f"<br><small>{escape(ymm)}</small></td>"
                   f"<td>{escape(salecal.label(r.run)) if r.run else '<span class=muted>none</span>'}</td>"
                   f"<td>{_st(r.status)}" + (f"<br><small>{escape(r.why)}</small>" if r.why else "") + f"{note}</td>"
                   f"<td>{_cr_cell(r)}</td><td>{escape(c.current_location or 'Unknown')}</td>"
                   + (f"<td>{_editor(j, r, back)}</td>" if edit else "") + "</tr>")
    return ("<div class=tw><table><tr><th>Car</th><th>Run</th><th>CR status</th><th>CR</th><th>Now at</th>"
            + ("<th>Change</th>" if edit else "") + f"</tr>{''.join(out)}</table></div>")


def _bar(rows: list[Row], run: str) -> str:
    n = Counter(r.status for r in rows)
    return "<div class=bar>" + "".join(
        f"<a href='{_href(status=s, run=run)}' style='flex:{n[s]};background:{FILL[s]};color:{INK[s]}' "
        f"title='{LABEL[s]}: {n[s]} of {len(rows)}' aria-label='{LABEL[s]}: {n[s]}'>{n[s]}</a>"
        for s in STATUSES if n[s]) + "</div>"


def _hbars(rows: list[Row], bands: list, name: str, val: Any) -> str:
    ns = [(k, lbl, sum(_band(bands, k, val(r)) for r in rows)) for k, lbl, _lo, _hi in bands]
    top = max((n for *_x, n in ns), default=0) or 1
    return "".join(f"<a class=hb href='{_href(run='on', **{name: k})}' title='{lbl}: {n} cars'><span>{lbl}</span>"
                   f"<span><span class=f style='width:{100 * n / top:.0f}%'></span></span><b>{n}</b></a>" for k, lbl, n in ns)


def render(j: "Jimmy", snap: "Snapshot", viewer: Any = None, flash: str = "") -> str:
    from . import shell
    from .dashboard import page
    rows = Tracker(j).rows(snap)
    edit = can_edit(j, viewer)
    on = [r for r in rows if r.run]
    n = Counter(r.status for r in rows)
    runs: dict[date, list[Row]] = {}
    for r in on:
        runs.setdefault(r.run, []).append(r)
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    first = ""
    if runs:
        sale = min(runs)
        rs = runs[sale]
        ok = sum(r.status in (GOOD, SKIP) for r in rs)
        left = [r for r in rs if r.status in TODO]
        cut = f"Cars are due at the auction by 6 PM {fmt_date(j.cutoff_for(sale))}."
        hero = (f"<div class='card hero'><div class=n>{ok}<small style='font-size:20px'> of {len(rs)}</small></div>"
                f"<div class=t><b>CRs ready for the {escape(salecal.label(sale))} sale</b><br>"
                + (f"<a href='{_href(status='todo', run=sale.isoformat())}'>{len(left)} still need{'s' if len(left) == 1 else ''} "
                   f"attention</a>. " if left else "Every car on this run has a good CR. ") + f"{escape(cut)}</div></div>")
        if left:
            first = (f"<div class=card><h3>Work these first</h3><p class=sub>On the {escape(salecal.label(sale))} run without a "
                     f"good CR.</p>{table(j, left[:10], 'home', edit)}"
                     + (f"<a class=more href='{_href(status='todo', run=sale.isoformat())}'>See all {len(left)}</a>"
                        if len(left) > 10 else "") + "</div>")
    else:
        hero = shell.empty("car", "No cars are on a run yet",
                           "Set a Target Run Date on a car and it shows here with its CR status.")
    tiles = "".join(f"<a class=tile style='border-top-color:{FILL[s]}' href='{_href(status=s)}'><b>{n[s]}</b>"
                    f"<strong>{LABEL[s]}</strong>{SUB[s]}</a>" for s in STATUSES)
    leg = "".join(f"<span><i style='background:{FILL[s]}'></i>{LABEL[s]}</span>" for s in STATUSES
                  if any(r.status == s for r in on))
    by_run = "".join(
        f"<div class=run><div><a href='{_href(run=d.isoformat())}'><b>{escape(salecal.label(d))}</b></a>"
        f"<small>{len(rs)} car{'s' if len(rs) != 1 else ''}, {sum(r.status in TODO for r in rs)} to do</small></div>"
        f"{_bar(rs, d.isoformat())}</div>" for d, rs in sorted(runs.items()))
    charts = (f"<div class=card><h3>By run</h3><p class=sub>Tap a color to see those cars.</p>{by_run}"
              f"<div class=leg>{leg}</div></div>"
              "<div class=two><div class=card><h3>CR numbers</h3><p class=sub>Cars on a run, by their current CR.</p>"
              f"{_hbars(on, SCORES, 'score', lambda r: r.cr)}</div>"
              "<div class=card><h3>How old the CRs are</h3><p class=sub>Cars on a run, by days since the CR.</p>"
              f"{_hbars(on, AGES, 'age', lambda r: r.days)}</div></div>") if runs else ""
    allcars = (f"<p><a class=btn style='display:inline-block;color:#fff;text-decoration:none' href='{_href()}'>"
               f"See all {len(rows)} cars</a></p>")
    body = f"<style>{CSS}</style><div class=crt>{fl}{hero}<div class=tiles>{tiles}</div>{first}{charts}{allcars}</div>"
    return page("CR tracker", "Glenside Auto Sales · every car's condition report before the sale", body)


def render_list(j: "Jimmy", snap: "Snapshot", viewer: Any, f: dict[str, str], flash: str = "") -> str:
    from . import shell
    from .dashboard import page
    rows = Tracker(j).rows(snap)
    got = pick(rows, f)
    st, run = f.get("status", ""), f.get("run", "")

    def chips(key: str, opts: list[tuple[str, str]]) -> str:
        out = []
        for v, lbl in opts:
            n = len(pick(rows, {**f, key: v}))
            on = f.get(key, "") == v
            if n or on or not v:
                out.append(f"<a class='{'on' if on else ''}' href='{_href({k: x for k, x in f.items() if k != key}, **{key: v})}'"
                           f"{' aria-current=true' if on else ''}>{escape(lbl)} {n}</a>")
        return f"<div class=chips>{''.join(out)}</div>"
    runs = sorted({r.run for r in rows if r.run})
    top = (chips("status", [("", "All"), ("todo", "To do"), *((s, LABEL[s]) for s in STATUSES)])
           + chips("run", [("", "Any run"), ("on", "On a run"), *((d.isoformat(), salecal.label(d)) for d in runs)]))
    if f.get("score") or f.get("age"):  # came from a chart: say so, and let them drop it
        top += "<div class=chips>" + "".join(
            f"<a class=on href='{_href({k: x for k, x in f.items() if k != key})}'>{escape(lbl)} &times;</a>"
            for key, bands in (("score", SCORES), ("age", AGES)) for k0, lbl, *_ in bands if f.get(key) == k0) + "</div>"
    hid = "".join(f"<input type=hidden name={k} value='{escape(f[k], quote=True)}'>" for k in FILTERS if k != "q" and f.get(k))
    find = (f"<form class=find action='/dashboard/crs/list'>{hid}<input type=search name=q value='{escape(f.get('q', ''), quote=True)}' "
            "placeholder='Stock, VIN, model, note or location' aria-label='Search these cars'><button>Search</button></form>")
    title = LABEL.get(st, "CRs to do" if st == "todo" else "All cars")
    if run in {d.isoformat() for d in runs}:
        title += f", {salecal.label(date.fromisoformat(run))} run"
    n = len(got)
    csvl = f"<a href='{_href(f, path='/dashboard/crs/list.csv')}'>Download CSV</a>" if n else ""
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    body = (f"<style>{CSS}</style><div class=crt>{fl}<p><a href='/dashboard/crs'>&larr; CR tracker</a></p><div class=card>{top}{find}</div>"
            f"<div class=card><h3>{escape(title)}</h3><p class=sub>{n} car{'s' if n != 1 else ''}. {csvl}</p>"
            + (table(j, got, urlencode({k: v for k, v in f.items() if v}), can_edit(j, viewer)) if got else
               shell.empty("check", "No cars here", "Nothing matches these filters.", ("Show all cars", "/dashboard/crs/list")))
            + "</div></div>")
    return page("CR tracker", "Glenside Auto Sales · every car's condition report before the sale", body)


def to_csv(j: "Jimmy", rows: list[Row]) -> str:
    def safe(v: Any) -> str:  # a note starting with = or + must not run as a formula in Excel
        s = "" if v is None else str(v)
        return "'" + s if s[:1] in "=+-@" else s
    b = io.StringIO()
    w = csv.writer(b)
    w.writerow(["Stock Number", "VIN", "Year", "Make", "Model & Trim", "Miles", "Color", "Source", "In Stock", "Run Date", "CR Status",
                "Why", "CR", "CR Date", "CR Days Old", "CR From", "CR Notes", "Now At"])
    for r in rows:
        c = r.car
        w.writerow([safe(x) for x in (
            c.stock, c.vin, c.year, c.make, c.model, c.miles, c.color, c.source, fmt_date(c.purchase_date) if c.purchase_date else "",
            fmt_date(r.run) if r.run else "", LABEL[r.status], r.why, "" if r.cr is None else f"{r.cr:.1f}",
            fmt_date(r.on) if r.on else "", r.days, r.source, r.notes, c.current_location)])
    return b.getvalue()


def car_line(j: "Jimmy", car: "Car") -> str:
    """The tracker's status on the car page's Condition report card."""
    if car.status not in (IN_STOCK, PENDING):
        return ""
    r = Tracker(j).row(car)
    if r.status == OFF and r.cr is None and r.on is None:
        return ""
    cr = f" <b>{r.cr:g}</b>" if r.cr is not None else ""
    return (f"{_st_inline(r.status)}{cr}" + (f" <small class=muted>dated {fmt_date(r.on)}</small>" if r.on else "")
            + (f"<br><small class=muted>{escape(r.why)}</small>" if r.why else ""))


def _st_inline(s: str) -> str:
    return (f"<span style='display:inline-block;border-radius:999px;padding:3px 10px;font-size:12.5px;font-weight:700;"
            f"background:{FILL[s]};color:{INK[s]}'>{LABEL[s]}</span>")


# ---- settings and routes -------------------------------------------------------------------------
def settings_card(j: "Jimmy", snap: "Snapshot") -> str:
    cur, now = j.db.get(KEY_WHO) or "", manager(j, snap)
    opts = "".join(f"<option{' selected' if p.name == cur else ''}>{escape(p.name)}</option>"
                   for p in sorted(snap.team, key=lambda p: p.name) if p.contact_status != "Inactive" and can_edit(j, p))
    return ("<div class=card id=crtrack><h3 style='margin-top:0'>CR tracker</h3>"
            "<p>A car on a run whose CR is older than this shows as Redo CR on Office &gt; CR tracker.</p>"
            "<form method=post action='/dashboard/crs/settings'><label>Redo a CR after this many days<br>"
            f"<input name=max_days inputmode=numeric value='{max_days(j)}' style='width:90px'></label>"
            "<p><label>Who gets the CRs done (cars that need one are on their daily list)<br><select name=manager>"
            f"<option value=''>Automatic{' (' + escape(now.name) + ')' if now and not cur else ''}</option>{opts}</select></label></p>"
            "<p><button>Save</button></p></form><p><a href='/dashboard/crs'>Open CR tracker</a></p></div>")


def save_settings(j: "Jimmy", snap: "Snapshot", by: str, form: dict[str, str]) -> str:
    v = str(form.get("max_days", "")).strip()
    if not v.isdigit() or not 1 <= int(v) <= 365:
        return "Not saved: type a number of days from 1 to 365."
    who = str(form.get("manager", "")).strip()
    p = snap.person(who) if who else None
    if who and (p is None or not can_edit(j, p)):
        return "Not saved: pick an owner, a manager or someone with CR Disputes."
    j.db.put(KEY_DAYS, v)
    j.db.put(KEY_WHO, who)
    j.db.log("cr_tracker_settings", person=by, actor=by, max_days=int(v), manager=who)
    return "Saved CR tracker settings."


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > CR tracker, its drill-down list and CSV, and its setting."""
    from urllib.parse import quote

    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from .dashboard import _vid, adapt

    def filters(req: Request) -> dict[str, str]:
        return {k: req.query_params.get(k, "")[:100] for k in FILTERS}

    @app.get("/dashboard/crs", response_class=HTMLResponse)
    def crt_get(req: Request, msg: str = "") -> str:
        snap, u = need(req)
        return adapt(j, _vid(render(j, snap, u.person, msg), "crtracker"), u, "/crs")

    @app.get("/dashboard/crs/list", response_class=HTMLResponse)
    def crt_list(req: Request, msg: str = "") -> str:
        snap, u = need(req)
        return adapt(j, render_list(j, snap, u.person, filters(req), msg), u, "/crs")

    @app.get("/dashboard/crs/list.csv")
    def crt_csv(req: Request) -> Response:
        snap, u = need(req)
        name = f"cr-tracker-{local(j.cfg, j.now()):%Y-%m-%d}.csv"
        return Response(to_csv(j, pick(Tracker(j).rows(snap), filters(req))), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/dashboard/crs")
    async def crt_post(req: Request) -> Response:
        snap, u = need(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "cr tracker", form, req, form.get("car", ""))
        msg = act(j, snap, u.person, form)
        back = form.get("back", "home")
        if back == "home":
            return RedirectResponse(f"/dashboard/crs?msg={quote(msg)}", status_code=303)
        dest = url(dict(parse_qsl(back)))  # only the known filters come back
        return RedirectResponse(f"{dest}{'&' if '?' in dest else '?'}msg={quote(msg)}", status_code=303)

    @app.post("/dashboard/crs/settings")
    async def crt_settings(req: Request) -> Response:
        snap, u = need(req, owner=True)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "cr tracker", {"action": "settings", **form}, req)
        return RedirectResponse(f"/dashboard/settings/reports?msg={quote(save_settings(j, snap, u.name, form))}#crtrack", status_code=303)
