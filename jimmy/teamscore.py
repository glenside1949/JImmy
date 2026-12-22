"""Team scorecard (Marc, Dec 22: "an internal team scorecard. Internal details this week and by day, check ins
this week and by day, final checks this week and by day. Drivers: activity daily and weekly by driver. Average
response time by team member").

Reports > Team scorecard (/dashboard/team-scorecard), owners only: it puts names next to numbers. One week at a
time, Monday to Sunday, a column per day, with last week's total beside it. Nothing here is typed in: it is all
counted from what people already do in Jimmy.

* Internal details: Detail steps finished by our own people (no vendor on the step), on the day they were marked
  done. Credit goes to the person the step was given to, else the Internal Detail person who marked it done, else
  that location's detailer. Details finished by outside vendors are only mentioned in a line below.
* Check-ins and final checks: the saved inspections, by inspector and day. Failed final checks are counted too.
* Drivers: cars moved = moves delivered on Jimmy's move list + cars whose location the driver changed (page tap or
  text). The same car to the same place on the same day counts once. Everyone with the Driver role is listed, at
  zero too, plus anyone else who picked up or delivered a move.
* Response time: from when a task was theirs to do until they did it, in working hours (approvalwait.py: Jimmy's
  texting hours, no nights or weekends). What counts, and when the clock starts:
    Team asks    @ask sent -> answered
    Estimates    shown to the approver -> answered or passed on (the approval_wait events)
    Moves        move set up (not before the day it's due) -> picked up, or delivered when nobody tapped Picked up;
                 for the driver who did it
    Details      the car's previous step done (or the step added, if later; not before the day before it's due) -> done
    Parts        Parts step added -> marked ordered
    Final checks last step done (or the car's last reported move after it) -> final check saved
  The clock never starts before Jimmy went live (read-only turned off). Check-ins are left out: Jimmy doesn't know
  when a bought car physically arrives, so the wait would blame the inspector for the truck.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from html import escape
from typing import TYPE_CHECKING, Any, Iterable

from fastapi import Request
from sqlalchemy import func, or_, select

from .approvalwait import WAIT_EVENT, clock_start, fmt_hours, waiting_hours, working_hours
from .db import _row, events, transport_jobs
from .models import DONE
from .util import fmt_date, fmt_time, local

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot, Step

RESPONSE_DAYS = 30
THIN_DAYS = 14  # less history than this: the page says so
KINDS = ("Team asks", "Estimates", "Moves", "Details", "Parts", "Final checks")
CSS = """.ts table{font-variant-numeric:tabular-nums}.ts td.n,.ts th.n{text-align:right}.ts td.n{white-space:nowrap}.ts .today{background:#fff4f4}
.ts th.today{background:#f6dcdc}.ts td.wk{font-weight:700;border-left:2px solid #e1e4e8}.ts th.wk{border-left:2px solid #d5d9de}
.ts tr.tot td{font-weight:700;border-top:2px solid #cfd3d8}.ts td.z{color:#a3a8ae}.ts h3{margin:0 0 6px}
.ts .tiles{display:flex;flex-wrap:wrap;gap:10px;margin:12px 0 4px}.ts .tile{flex:1 1 130px;border:1px solid #e1e4e8;
border-radius:10px;padding:10px 14px;background:#fff}.ts .tile b{display:block;font-size:26px}.ts .sm{font-size:13px;color:#666}
.ts summary{cursor:pointer;font-size:14px;margin-top:8px}.ts .wkbar a{margin-right:14px}"""


@dataclass
class Item:
    """One thing somebody finished."""
    who: str
    ts: datetime
    day: date
    car_id: str = ""
    note: str = ""
    sort: str = ""  # drivers: delivered / picked / moved
    bad: bool = False  # a failed inspection


@dataclass
class Resp:
    who: str
    kind: str
    ts: datetime  # when it was done
    hours: float


@dataclass
class Data:
    monday: date
    today: date
    days: list[date]
    details: list[Item] = field(default_factory=list)
    checkins: list[Item] = field(default_factory=list)
    finals: list[Item] = field(default_factory=list)
    drives: list[Item] = field(default_factory=list)
    vendor_details: int = 0
    drivers: list[str] = field(default_factory=list)
    moves_open: int = 0
    resp: list[Resp] = field(default_factory=list)
    open_now: dict[str, list[float]] = field(default_factory=dict)  # asks and estimates waiting on them, hours each
    first: date | None = None  # Jimmy's first record of any of this
    until: datetime | None = None  # end of the response-time window

    def week(self, items: Iterable[Item], back: int = 0) -> list[Item]:
        a = self.monday - timedelta(days=7 * back)
        return [x for x in items if a <= x.day < a + timedelta(days=7)]


def _noon(j: "Jimmy", d: date) -> datetime:
    return datetime.combine(d, time(12), tzinfo=j.cfg.tz).astimezone(timezone.utc)


def _midnight(j: "Jimmy", d: date) -> datetime:
    return datetime.combine(d, time(0), tzinfo=j.cfg.tz).astimezone(timezone.utc)


def _is_detail(j: "Jimmy", step_type: str) -> bool:
    from . import roles
    t = (step_type or "").strip().lower()
    mine = (roles.dept_types(j).get("Internal Detail") or "Detail").lower()
    return bool(t) and (t == mine or t.startswith("detail"))


def _steps(j: "Jimmy", snap: "Snapshot", ids: set[str], since: date) -> tuple[dict[str, Any], dict[str, datetime]]:
    """The recon steps named in ids, plus every Detail step completed since `since` (cars that sold are only in the
    analysis copy). Also when Jimmy first saw each."""
    from .mirror import steps_current as t
    found: dict[str, Any] = {}
    seen: dict[str, datetime] = {}
    cols = (t.c.step_id, t.c.car_id, t.c.type, t.c.vendor, t.c.owner, t.c.status, t.c.completed, t.c.due, t.c.first_seen)
    want = sorted(ids)
    with j.db.engine.connect() as c:
        conds = [(t.c.completed >= since) & func.lower(t.c.type).like("detail%")]
        conds += [t.c.step_id.in_(want[i:i + 500]) for i in range(0, len(want), 500)]
        for r in c.execute(select(*cols).where(or_(*conds))):
            d = _row(r)
            found[d["step_id"]] = _Step(**{k: d[k] for k in ("car_id", "type", "vendor", "owner", "status", "completed", "due")})
            if d["first_seen"]:
                seen[d["step_id"]] = d["first_seen"]
    for car in snap.cars:  # the live copy wins
        for s in car.steps:
            if s.id in ids or s.id in found or (s.completed and s.completed >= since and _is_detail(j, s.type)):
                found[s.id] = _Step(car.id, s.type, s.vendor, s.owner, s.status, s.completed, s.due)
    return found, seen


@dataclass
class _Step:
    car_id: str
    type: str
    vendor: str | None
    owner: str | None
    status: str | None
    completed: date | None
    due: date | None


def _live_since(j: "Jimmy") -> datetime | None:
    """When Jimmy last went live: nobody was asked to use it before that."""
    ev = [e for e in j.db.events("read_only_changed") if (e.get("data") or {}).get("read_only") is False]
    return ev[-1]["ts"] if ev else None


def collect(j: "Jimmy", snap: "Snapshot", week: str = "") -> Data:
    from . import inspections, roles, transport
    from .teamasks import team_asks
    today = j.today()
    try:
        day = min(date.fromisoformat(week), today) if week else today
    except ValueError:
        day = today
    monday = day - timedelta(days=day.weekday())
    out = Data(monday, today, [monday + timedelta(days=i) for i in range(7)])
    end = min(j.now(), _midnight(j, monday + timedelta(days=7)))
    out.until = end
    resp_from = end - timedelta(days=RESPONSE_DAYS)
    start = min(_midnight(j, monday - timedelta(days=7)), resp_from)
    looks_back = start - timedelta(days=30)  # when tasks finished in the window were handed out
    team = {p.name: p for p in snap.team}
    live = _live_since(j)

    def d_of(ts: datetime) -> date:
        return local(j.cfg, ts).date()

    def waited(who: str, kind: str, a: datetime | None, z: datetime) -> None:
        if a is None or who not in team or not resp_from <= z < end + timedelta(seconds=1):
            return
        if live and a < live < z:
            a = live
        out.resp.append(Resp(who, kind, z, working_hours(j.cfg, a, z)))

    evs = j.db.events(since=looks_back, kinds=("step_event", "step_added", "inhouse_assigned", WAIT_EVENT, "transport_delivered",
                                               "transport_picked_up", "location_change"))
    done: dict[str, dict] = {}  # step -> its last "done"
    given: dict[str, datetime] = {}
    arrived: dict[str, list[datetime]] = defaultdict(list)
    drive_seen: set[tuple] = set()
    drivers = {p.name for p in transport.drivers(snap)}
    not_driven: set[int] = set()  # moves closed because someone in the office said the car is already there
    for e in evs:
        d, ts = e.get("data") or {}, e["ts"]
        kind = e["kind"]
        if kind == "step_event":
            if d.get("event") == "done" and e.get("step_id"):
                done[e["step_id"]] = e
        elif kind in ("step_added", "inhouse_assigned"):
            if e.get("step_id"):
                given[e["step_id"]] = max(ts, given.get(e["step_id"], ts))
        elif kind == WAIT_EVENT:
            if e.get("person") in team and resp_from <= ts <= end:
                out.resp.append(Resp(e["person"], "Estimates", ts, float(d.get("hours") or 0)))
        elif kind == "transport_picked_up":
            if d.get("driver") in team and start <= ts <= end:
                out.drives.append(Item(d["driver"], ts, d_of(ts), e.get("car_id") or "", f"picked up at {d.get('from_loc') or '?'}",
                                       "picked"))
        else:  # a car got somewhere: a delivered move, or someone said where it is
            place = str(d.get("to_loc") or d.get("new") or "")
            if place.startswith("In transit"):
                continue
            arrived[e.get("car_id") or ""].append(ts)
            who = d.get("driver") if kind == "transport_delivered" else e.get("actor")
            if kind == "transport_delivered" and e.get("actor") == who and who not in drivers:
                not_driven.add(d.get("job_id"))
                continue
            if who not in team or not start <= ts <= end:
                continue
            key = (who, e.get("car_id"), d_of(ts), place.lower())
            if key in drive_seen:
                continue  # delivering a move also reports the car's location
            drive_seen.add(key)
            out.drives.append(Item(who, ts, d_of(ts), e.get("car_id") or "", f"to {place or '?'}",
                                   "delivered" if kind == "transport_delivered" else "moved"))

    # ---- internal details
    steps, first_seen = _steps(j, snap, set(done), d_of(start))
    vendors = {v.name for v in snap.vendors}
    done_by_car: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
    for sid, e in done.items():
        done_by_car[e.get("car_id") or ""].append((e["ts"], sid))
    for sid, s in steps.items():
        if not _is_detail(j, s.type) or s.status != DONE:  # reopened since: not finished
            continue
        e = done.get(sid)
        ts = e["ts"] if e else _noon(j, s.completed) if s.completed else None
        if ts is None or not start <= ts <= end:
            continue
        by = (e.get("data") or {}).get("by") if e else ""
        if s.vendor and s.vendor not in team:
            out.vendor_details += monday <= d_of(ts) < monday + timedelta(days=7)
            continue
        if by in vendors:
            continue
        car = snap.car(s.car_id)
        who = (roles.inhouse_of(j, sid) or (s.vendor or "") or (by if roles.has(j, team.get(by), "Internal Detail") else "")
               or roles.dept_doer(j, snap, s.type, car) or s.owner or by or "Not known")
        out.details.append(Item(who, ts, d_of(ts), s.car_id, "" if e else "from the completed date"))
        if e:
            before = [t for t, other in done_by_car[s.car_id] if other != sid and t < ts]
            known = [t for t in (given.get(sid) or first_seen.get(sid), max(before, default=None)) if t]
            a = max(known) if known else None
            if a and s.due:  # it goes on their list the day before it's due
                a = max(a, _midnight(j, s.due - timedelta(days=1)))
            waited(who, "Details", a, ts)

    # ---- check-ins and final checks
    t = inspections.inspections
    with j.db.engine.connect() as c:
        rows = [_row(r) for r in c.execute(select(t.c.id, t.c.ts, t.c.car_id, t.c.kind, t.c.inspector, t.c.outcome)
                                           .where(t.c.ts >= looks_back, t.c.ts <= end).order_by(t.c.id))]
    last_final: dict[str, datetime] = {}
    for r in rows:
        ts, cid = r["ts"], str(r["car_id"] or "")
        bad = r["outcome"] == "fail"
        if start <= ts:
            it = Item(r["inspector"] or "Not known", ts, d_of(ts), cid, "failed" if bad else "passed", bad=bad)
            (out.checkins if r["kind"] == inspections.CHECKIN else out.finals).append(it)
        if r["kind"] == inspections.FINAL:
            work = [x for x, _ in done_by_car.get(cid, []) if x < ts and x > last_final.get(cid, looks_back)]
            if work:  # nothing finished since the last final check: there was nothing to respond to
                a = max(work)
                waited(r["inspector"], "Final checks", max([a] + [x for x in arrived.get(cid, []) if a < x < ts]), ts)
            last_final[cid] = ts

    # ---- moves: from when the move was set up to the driver's first tap
    tj = transport_jobs
    with j.db.engine.connect() as c:
        jobs = [_row(r) for r in c.execute(select(tj).where(or_(tj.c.picked_up_ts >= resp_from, tj.c.delivered_ts >= resp_from)))]
        out.moves_open = c.execute(select(func.count()).select_from(tj).where(tj.c.status == "open")).scalar() or 0
    for jb in jobs:
        if jb["id"] in not_driven:
            continue
        z = jb["picked_up_ts"] or jb["delivered_ts"]
        a = jb["ts"]
        try:
            a = max(a, _midnight(j, date.fromisoformat(jb["due"])))
        except (TypeError, ValueError):
            pass
        waited(jb["driver"] or "", "Moves", a, z)

    # ---- parts ordered
    with j.db.engine.connect() as c:
        ordered = [_row(r) for r in c.execute(
            select(events).where(events.c.kind == "field_change", events.c.ts >= resp_from, events.c.ts <= end,
                                 events.c.data["reason"].as_string().like("parts ordered%")).order_by(events.c.id))]
    seen_parts: set[str] = set()
    for e in ordered:
        if e["step_id"] in seen_parts:
            continue  # one order changes several boxes
        seen_parts.add(e["step_id"])
        waited(e["actor"], "Parts", given.get(e["step_id"]), e["ts"])

    # ---- team asks, answered in the window or still open
    with j.db.engine.connect() as c:
        asks = [_row(r) for r in c.execute(select(team_asks.c.ts, team_asks.c.done_ts, team_asks.c.to_person, team_asks.c.status)
                                           .where(or_(team_asks.c.done_ts >= resp_from, team_asks.c.status == "open")))]
    open_now: dict[str, list[float]] = defaultdict(list)
    for a in asks:
        if a["status"] == "open":
            open_now[a["to_person"]].append(working_hours(j.cfg, a["ts"], j.now()))
        elif a["done_ts"]:
            waited(a["to_person"], "Team asks", a["ts"], a["done_ts"])
    for e in j.db.estimates(status="pending"):
        if e.get("approver") and clock_start(e) and not (e.get("kind") == "second_quote" and e.get("second_quote_of")):
            open_now[e["approver"]].append(waiting_hours(j, e))
    out.open_now = dict(open_now)

    out.drivers = [p.name for p in transport.drivers(snap) if p.contact_status != "Inactive"]
    out.first = _first_record(j)
    return out


def _first_record(j: "Jimmy") -> date | None:
    """The first day Jimmy has any of these records."""
    from .inspections import inspections as t
    with j.db.engine.connect() as c:
        got = [c.execute(select(t.c.ts).order_by(t.c.ts).limit(1)).first(),
               c.execute(select(events.c.ts).where(events.c.kind.in_(("step_event", "transport_delivered", "team_ask_answered")))
                         .order_by(events.c.ts).limit(1)).first()]
    ts = [_row(r)["ts"] for r in got if r]
    return local(j.cfg, min(ts)).date() if ts else None


# ---- the page --------------------------------------------------------------------------------
def _by_day(d: Data, items: list[Item], names: Iterable[str] = (), who: str = "Person") -> str:
    """One row per person, one column per day, this week and last week."""
    wk, last = d.week(items), d.week(items, 1)
    people = list(dict.fromkeys([*names, *(x.who for x in wk), *(x.who for x in last)]))
    people.sort(key=lambda n: (-sum(x.who == n for x in wk), n.lower()))
    cur = "This week" if d.days[0] <= d.today <= d.days[6] else "Week"

    def cls(x: date) -> str:
        return " today" if x == d.today else ""

    def row(name: str, a: list[Item], b: list[Item], tot: str = "") -> str:
        cells = ""
        for x in d.days:
            n = sum(i.day == x for i in a)
            cells += f"<td class='n{cls(x)}{'' if n else ' z'}'>{'' if x > d.today else n}</td>"
        return f"<tr{tot}><td>{name}</td>{cells}<td class='n wk'>{len(a)}</td><td class=n>{len(b)}</td></tr>"
    head = "".join(f"<th class='n{cls(x)}'>{'Today' if x == d.today else x.strftime('%a')} {x.month}/{x.day}</th>" for x in d.days)
    body = "".join(row(escape(n), [x for x in wk if x.who == n], [x for x in last if x.who == n]) for n in people)
    if len(people) != 1:
        body += row("Everyone", wk, last, " class=tot")
    return (f"<div class=tw><table><tr><th>{who}</th>{head}<th class='n wk'>{cur}</th><th class=n>Week before</th></tr>"
            f"{body}</table></div>")


def _cars(j: "Jimmy", snap: "Snapshot", d: Data, items: list[Item], names: dict[str, str]) -> str:
    """Which cars are behind the numbers (this week, newest first), folded away."""
    from . import carpage
    wk = sorted(d.week(items), key=lambda x: x.ts, reverse=True)
    if not wk:
        return ""
    rows = ""
    for x in wk[:200]:
        car = snap.car(x.car_id)
        what = (f"<a href='{escape(carpage.path(j.cfg, car))}'>{escape(car.label)}</a>" if car
                else escape(names.get(x.car_id, "a car no longer in stock")))
        when = fmt_date(x.day) if x.note == "from the completed date" else fmt_time(j.cfg, x.ts)
        rows += (f"<tr><td>{escape(when)}</td><td>{escape(x.who)}</td><td>{what}</td>"
                 f"<td>{escape(x.note)}</td></tr>")
    return (f"<details><summary>See the {len(wk)} behind this week's numbers</summary><div class=tw><table><tr><th>When</th><th>Who</th>"
            f"<th>Car</th><th></th></tr>{rows}</table></div></details>")


def _sold_names(j: "Jimmy", snap: "Snapshot", ids: set[str]) -> dict[str, str]:
    from .mirror import cars_current as t
    want = sorted(i for i in ids if i and snap.car(i) is None)
    if not want:
        return {}
    with j.db.engine.connect() as c:
        return {r.car_id: " ".join(str(x) for x in (r.year, r.make, r.model) if x) + f", stock {r.stock}"
                for i in range(0, len(want), 500)
                for r in c.execute(select(t.c.car_id, t.c.year, t.c.make, t.c.model, t.c.stock).where(t.c.car_id.in_(want[i:i + 500])))}


def _avg(xs: list[Resp]) -> float | None:
    return sum(x.hours for x in xs) / len(xs) if xs else None


def _response(j: "Jimmy", snap: "Snapshot", d: Data) -> str:
    wk0, wk1 = d.monday, d.monday + timedelta(days=7)
    by: dict[str, list[Resp]] = defaultdict(list)
    for r in d.resp:
        by[r.who].append(r)
    on = {p.name for p in snap.team if p.contact_status != "Inactive"}
    who = [n for n in set(by) | set(d.open_now) if n in on]
    who.sort(key=lambda n: (-(_avg(by[n]) or 0), n.lower()))
    now_week = wk0 <= d.today < wk1
    rows = ""

    def line(name: str, rs: list[Resp], waits: list[float], tot: str = "") -> str:
        week = [r for r in rs if wk0 <= local(j.cfg, r.ts).date() < wk1]
        day = [r for r in rs if local(j.cfg, r.ts).date() == d.today]
        parts = "; ".join(f"{k} {fmt_hours(_avg(ks))} ({len(ks)})" for k in KINDS if (ks := [r for r in rs if r.kind == k]))
        o = f"{len(waits)}, oldest {fmt_hours(max(waits))}" if waits else "0"
        return (f"<tr{tot}><td>{name}</td>" + (f"<td class=n>{fmt_hours(_avg(day))}</td>" if now_week else "")
                + f"<td class='n wk'>{fmt_hours(_avg(week))}</td><td class=n>{len(week)}</td>"
                f"<td class=n>{fmt_hours(_avg(rs))}</td><td class=n>{len(rs)}</td>"
                f"<td class=n>{fmt_hours(max((r.hours for r in rs), default=None))}</td><td>{escape(parts)}</td>"
                + (f"<td>{o}</td>" if now_week else "") + "</tr>")
    for n in who:
        rows += line(escape(n), by[n], d.open_now.get(n, []))
    mine = [r for r in d.resp if r.who in on]
    if len(who) > 1:
        rows += line("Everyone", mine, [h for n in who for h in d.open_now.get(n, [])], " class=tot")
    none = sorted(n for n in on if n not in who)
    head = ("<tr><th>Person</th>" + ("<th class=n>Today</th>" if now_week else "")
            + f"<th class='n wk'>{'This week' if now_week else 'Week'}</th><th class=n>Tasks</th>"
            f"<th class=n>{RESPONSE_DAYS} days</th><th class=n>Tasks in {RESPONSE_DAYS} days</th><th class=n>Slowest</th>"
            "<th>What's in the average</th>" + ("<th>Waiting on them now</th>" if now_week else "") + "</tr>")
    table = (f"<div class=tw><table>{head}{rows}</table></div>" if who else
             "<p>Nobody has finished a timed task yet.</p>")
    return (f"<div class=card id=response><h3>Average response time</h3><p class=sm>How long a task sits with someone before "
            f"they do it, in working hours (nights and weekends don't count). Slowest first.</p>{table}"
            + (f"<p class=sm><b>Nothing timed yet:</b> {escape(', '.join(none))}.</p>" if none else "")
            + "<details><summary>When the clock starts and stops</summary><ul class=sm>"
            "<li><b>Team asks:</b> sent, until answered or marked done.</li>"
            "<li><b>Estimates:</b> shown to the approver, until they answer or it's passed to someone else.</li>"
            "<li><b>Moves:</b> set up on the move list (or the morning it's due), until the driver taps Picked up. "
            "Counted for the driver who took it.</li>"
            "<li><b>Details:</b> the step before it is done (or the day before it's due), until the detail is marked done.</li>"
            "<li><b>Parts:</b> added to the list, until marked ordered.</li>"
            "<li><b>Final checks:</b> the last recon step is done and the car's last move is in, until the check is saved.</li>"
            "<li><b>Not counted:</b> check-ins, because Jimmy doesn't know when a bought car really arrives. Nothing "
            "counts from before Jimmy went live.</li></ul></details></div>")


def page(j: "Jimmy", snap: "Snapshot", week: str = "") -> str:
    from . import inspections
    d = collect(j, snap, week)
    names = _sold_names(j, snap, {x.car_id for xs in (d.details, d.checkins, d.finals, d.drives) for x in d.week(xs)})
    this = d.days[0] <= d.today <= d.days[6]
    base = "/dashboard/team-scorecard"
    prev, nxt = d.monday - timedelta(days=7), d.monday + timedelta(days=7)
    bar = (f"<p class=wkbar><a href='{base}?week={prev}'>&lsaquo; Week before</a><b>{fmt_date(d.days[0])} to {fmt_date(d.days[6])}</b>"
           + (" (this week)" if this else f" <a href='{base}?week={nxt}' style='margin-left:14px'>Week after &rsaquo;</a>"
              f"<a href='{base}'>This week</a>") + "</p>")
    thin = ""
    if d.first is None:
        thin = "<p class=sm><b>No records yet.</b> Numbers show up as people check cars in, finish work and move cars in Jimmy.</p>"
    elif (d.today - d.first).days < THIN_DAYS:
        thin = (f"<p class=sm><b>Little history so far.</b> Jimmy's first records are from {fmt_date(d.first)}, so read the averages and "
                "the week before with care. Work done outside Jimmy isn't in here.</p>")
    cars = [x for x in d.drives if x.sort != "picked"]
    tiles = ""
    for label, items in (("Internal details", d.details), ("Check-ins", d.checkins), ("Final checks", d.finals), ("Cars moved by drivers",
                         [x for x in cars if x.who in d.drivers or x.sort == "delivered"])):
        wk = d.week(items)
        t = sum(x.day == d.today for x in wk)
        tiles += (f"<div class=tile><span class=sm>{label}</span><b>{len(wk)}</b><span class=sm>"
                  + (f"{t} today · " if this else "") + f"{len(d.week(items, 1))} the week before</span></div>")
    h = [f"<style>{CSS}</style><div class=ts><div class=card>{bar}<div class=tiles>{tiles}</div>{thin}</div>"]
    if this:
        from . import notusing  # who isn't using Jimmy (Marc, Dec 22)
        h.append(notusing.card(j, snap, "team"))

    h.append(f"<div class=card id=details><h3>Internal details</h3><p class=sm>Details finished by our own people, on the day they were "
             f"marked done.</p>{_by_day(d, d.details, _role(j, snap, 'Internal Detail'))}"
             + (f"<p class=sm>Outside vendors finished {d.vendor_details} more this week (not counted here).</p>" if d.vendor_details else "")
             + _cars(j, snap, d, d.details, names) + "</div>")

    def checkers(kind: str) -> list[str]:  # listed at zero too
        return [p.name for p in inspections.inspectors(j, snap, kind)]
    h.append(f"<div class=card id=checkins><h3>Check-ins</h3>{_by_day(d, d.checkins, checkers(inspections.CHECKIN))}{_cars(j, snap, d, d.checkins, names)}</div>")
    bad = [x for x in d.week(d.finals) if x.bad]
    h.append(f"<div class=card id=finals><h3>Final checks</h3>{_by_day(d, d.finals, checkers(inspections.FINAL))}"
             + (f"<p class=sm>{len(d.week(d.finals)) - len(bad)} passed, {len(bad)} failed.</p>" if d.week(d.finals) else "")
             + _cars(j, snap, d, d.finals, names) + "</div>")

    # drivers: cars moved by day, then what kind of activity
    tappers = {x.who for x in d.drives if x.sort != "moved"} | set(d.drivers)
    mine = [x for x in d.drives if x.who in tappers]
    if tappers:
        wk = d.week(mine)
        kinds = ""
        for n in sorted(tappers, key=str.lower):
            last = max((x.ts for x in mine if x.who == n), default=None)
            counts = [sum(x.who == n and x.sort == s for x in wk) for s in ("picked", "delivered", "moved")]
            kinds += (f"<tr><td>{escape(n)}</td>" + "".join(f"<td class='n{'' if k else ' z'}'>{k}</td>" for k in counts)
                      + f"<td>{escape(fmt_time(j.cfg, last)) if last else f'Nothing in the last {RESPONSE_DAYS} days'}</td></tr>")
        body = (_by_day(d, [x for x in mine if x.sort != "picked"], sorted(tappers), "Driver")
                + "<div class=tw style='margin-top:12px'><table><tr><th>What they tapped this week</th><th class=n>Picked up</th>"
                f"<th class=n>Delivered</th><th class=n>Location updates</th><th>Last activity</th></tr>{kinds}</table></div>"
                + _cars(j, snap, d, mine, names))
    else:
        body = "<p>Nobody has the Driver role yet. Add it on <a href='/dashboard/people'>People</a>.</p>"
    h.append("<div class=card id=drivers><h3>Drivers</h3><p class=sm>Cars moved each day: moves delivered on the move list, plus cars whose "
             "location the driver updated. Moves nobody reported to Jimmy aren't here."
             + (f" <b>{d.moves_open} move{'s' if d.moves_open != 1 else ''} waiting for a driver right now.</b>" if this and d.moves_open else "")
             + f"</p>{body}</div>")
    h.append(_response(j, snap, d))
    return "".join(h) + "</div>"


def _role(j: "Jimmy", snap: "Snapshot", role: str) -> list[str]:
    from . import roles
    return [p.name for p in snap.team if roles.has(j, p, role)]


def register(app: Any, j: "Jimmy", need: Any) -> None:
    from fastapi.responses import HTMLResponse

    from . import dashboard

    @app.get("/dashboard/team-scorecard", response_class=HTMLResponse)
    def team_scorecard(req: Request, week: str = "") -> str:
        snap, u = need(req, owner=True)
        return dashboard.adapt(j, dashboard.page("Team scorecard", "Glenside Auto Sales · our own team's work, by day and week",
                                                 page(j, snap, week)), u, "/team-scorecard")
