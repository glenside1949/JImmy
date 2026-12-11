"""Automatic prioritization (Marc, Dec 11).

Every item on every list gets a dollar score: what it costs Glenside if the
item waits. The score comes from TIME, not from the size of the job. Marc:
"there is a $30 fix that needs to be done to the car to sell today. That would
be priority. Otherwise, that car would have to miss this sale and wait till
next Friday, and just that seven days cost us $210", while a $1,500 job that
isn't needed until next Friday's sale can wait.

    cost of waiting = carry + missed-sale risk
      carry            = $/day per car (Settings, $27) for each day the item
                         holds the car up (only items that hold up the car)
      missed-sale risk = chance the car misses its Friday sale if this waits
                         x days lost when a car misses a sale (Settings, 7)
                         x $/day per car

    rank by cost of waiting per hour of the person's time (a 3-minute
    approval that saves $210 beats a 2-hour detail job that saves the same),
    then by the job's dollar size, then by date.

The chance of missing the sale comes from how many working days are left
before the step has to be finished to make the car's Target Run Date (its
planned date, worked back from the Thursday 6 PM cutoff). No slack left = a
near-certain miss. A car with no run date (or one that already missed it)
counts as a coin flip, since the next sale is still on the line.

Every item gets a short "why" line, shown on the person's page and on the
recon board, e.g. "Saves $189: car runs Fri Dec 18, this is needed today".

The chance table and the time each kind of item takes are first guesses, kept
in this file so they are easy to tune once Marc sees real lists.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from .models import SOLD, Snapshot
from .util import fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy
    from .todo import Task

# chance the car misses its sale if this waits, by working days of slack left
# (0 or less = already due or behind)
MISS_CHANCE = {0: 0.9, 1: 0.6, 2: 0.4, 3: 0.25, 4: 0.15, 5: 0.1}
MISS_FAR = 0.05  # more than 5 working days of slack
MISS_NO_DATE = 0.5  # no Target Run Date, or it already passed

# minutes each kind of item takes the person (guesses; the floor below keeps a
# 1-minute tap from beating everything)
EFFORT_MIN = {
    "Approve": 3, "Pick a vendor": 3, "Parts": 10, "Detail": 120, "Moves": 45,
    "Your cars": 10, "Off track": 10, "Updates": 1,
    "Send estimate": 30, "Jobs": 240, "Completed photos needed": 5, "Waiting on Glenside": 1,
}
EFFORT_DEFAULT = 15
EFFORT_FLOOR = 15


@dataclass
class Score:
    dollars: float = 0.0  # cost of waiting
    per_hour: float = 0.0  # dollars / hours of effort: the sort key
    size: float = 0.0  # the job's own dollars (tie-break and shown in the why line)
    minutes: int = EFFORT_DEFAULT
    why: str = ""
    when: str = ""  # the why line without dollars (what vendors see)
    need_by: date | None = None


def bdays(a: date, b: date) -> int:
    """Working days from a to b (Mon-Fri). Negative when b is before a."""
    if b == a:
        return 0
    sign = 1 if b > a else -1
    lo, hi = (a, b) if b > a else (b, a)
    n, d = 0, lo
    while d < hi:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return sign * n


def miss_chance(slack: int | None) -> float:
    if slack is None:
        return MISS_NO_DATE
    return MISS_CHANCE.get(max(slack, 0), MISS_FAR)


def _m(x: float) -> str:
    return f"${x:,.0f}"


def _when(today: date, d: date) -> str:
    n = bdays(today, d)
    if d < today:
        return f"{(today - d).days}d late"
    if n == 0:
        return "needed today"
    if n == 1:
        return "needed tomorrow" if (d - today).days == 1 else f"needed {fmt_date(d)}"
    return f"needed {fmt_date(d)}"


def _ref(j: "Jimmy", snap: Snapshot, t: "Task") -> tuple[Any, Any, float, bool, date | None]:
    """The car, step, job dollars, whether the item holds up the car, and an
    explicit need-by date (driver moves) for one list item."""
    kind, _, ref = t.id.partition(":")
    car = step = None
    size, blocks, need = 0.0, True, None
    if kind == "appr":
        e = next(iter(j.db.estimates(id=[int(ref)])), None) if ref.isdigit() else None
        found = snap.step(e["step_id"]) if e else None
        if found:
            car, step = found
        if e:
            size = float(e.get("amount") or 0)
    elif kind in ("step", "own"):
        found = snap.step(ref)
        if found:
            car, step = found
    elif kind == "off":
        car = snap.car(ref)
    elif kind == "job":
        jb = next((x for x in j.db.jobs(status=None) if str(x["id"]) == ref), None)
        if jb:
            car = snap.car(jb["car_id"])
            need = date.fromisoformat(str(jb["due"])) if jb.get("due") else None
    else:  # held notices and anything new: no car, no cost of waiting
        blocks = False
    if step is not None:
        size = size or float(step.approved_estimate or step.estimate or 0)
        # finished work missing only its completed photos doesn't hold up the car
        if t.group == "Completed photos needed" or t.group == "Waiting on Glenside":
            blocks = False
    return car, step, size, blocks, need


def score(j: "Jimmy", snap: Snapshot, t: "Task") -> Score:
    cfg = j.cfg
    per_day = float(cfg.daily_car_cost)
    lost = per_day * float(cfg.missed_sale_days)
    today = j.today()
    car, step, size, blocks, need = _ref(j, snap, t)
    mins = max(EFFORT_MIN.get(t.group, EFFORT_DEFAULT), EFFORT_FLOOR)
    sc = Score(size=size, minutes=EFFORT_MIN.get(t.group, EFFORT_DEFAULT))
    if car is None or car.status == SOLD or not blocks:
        sc.why = "Doesn't hold up a car"
        if size:
            sc.why += f" ({_m(size)} job)"
        return sc
    run = car.target_sale
    cutoff = j.cutoff_for(run) if run else None
    if cutoff and today > cutoff:
        run = cutoff = None  # missed: the next sale is still on the line
    if cutoff:
        need = need or (step.planned_due if step is not None and step.planned_due else None) or cutoff
        need = min(need, cutoff)
        slack: int | None = bdays(today, need) if need >= today else -1
        # already behind: the step is late, promised after its plan, or the car is projected to miss
        if car.off_track == "Yes" or (step is not None and step.due and (
                step.due < today or (step.planned_due and step.due > step.planned_due))):
            slack = min(slack, 0)
    else:
        slack = None
    p = miss_chance(slack)
    sc.dollars = round(per_day + p * lost)
    sc.need_by = need if cutoff else None
    sc.per_hour = sc.dollars * 60.0 / mins
    if cutoff and need:
        sale = f"car runs {fmt_date(run)}, {_when(today, need)}"
        if slack is not None and slack <= 0 and need > today:
            sale = f"car runs {fmt_date(run)} and is already behind"
        if slack is not None and slack <= 0:
            sale += f": miss it and the car waits a week ({_m(lost)})"
    else:
        sale = "no Target Run Date, every day costs " + _m(per_day)
    sc.why = f"Saves {_m(sc.dollars)}: {sale}"
    sc.when = (f"Car runs {fmt_date(run)}, {_when(today, need)}" if cutoff and need else "")
    if size:
        sc.why += f". {_m(size)} job"
    return sc


def rank(j: "Jimmy", snap: Snapshot, tasks: list["Task"]) -> list["Task"]:
    """Score every item and sort the list, most money first. Sets t.score,
    t.why and t.rank on each item."""
    for t in tasks:
        s = score(j, snap, t)
        t.score, t.why, t.minutes, t.when = s.dollars, s.why, s.minutes, s.when
        # items with nothing to tap ("waiting on Glenside", FYIs) go last and get no number
        t._key = (not t.actions, -s.per_hour, -s.dollars, -s.size, s.need_by or date.max, t.id)
    tasks.sort(key=lambda t: t._key)
    for i, t in enumerate([t for t in tasks if t.actions], 1):
        t.rank = i
    return tasks


def everyone(j: "Jimmy", snap: Snapshot, limit: int = 15) -> list[tuple[str, "Task"]]:
    """The top items across every team member and vendor, for the recon board."""
    from . import todo
    rows: list[tuple[str, Task]] = []
    seen: set[str] = set()
    for p in snap.team + snap.vendors:
        for t in rank(j, snap, todo.tasks_for(j, snap, p)):
            if t.id in seen and not t.id.startswith(("appr:", "own:", "off:")):
                continue
            seen.add(t.id)
            rows.append((p.name, t))
    rows.sort(key=lambda r: r[1]._key)
    return rows[:limit]


def minutes_text(m: int) -> str:
    return f"~{m} min" if m < 60 else f"~{m / 60:g} hr"


BOARD_CSS = ".why{color:#1b5e20;font-weight:600}.zero{color:#888}"


def board_html(j: "Jimmy", snap: Snapshot, q: str = "") -> str:
    """Recon board section: the most valuable things anyone could do right now."""
    from html import escape

    from . import carpage, todo
    rows = everyone(j, snap)
    if not rows:
        return ""
    out = []
    for i, (who, t) in enumerate(rows, 1):
        car = todo._task_car(j, snap, t)
        carcell = (f"<a href='{escape(carpage.path(j.cfg, car))}{q}'><b>{escape(car.stock)}</b></a>"
                   if car is not None else "")
        out.append(f"<tr><td>{i}</td><td>{escape(who)}</td><td>{escape(t.group)}: {escape(t.title)}</td>"
                   f"<td>{carcell}</td><td class='{'why' if t.score else 'zero'}'>{_m(t.score)}</td>"
                   f"<td>{escape(t.why)}</td><td>{minutes_text(t.minutes)}</td></tr>")
    return (f"<h3>Top priorities right now</h3><p style='font-size:13px;color:#555;margin:0'>Ranked by what it costs "
            f"if it waits ({_m(j.cfg.daily_car_cost)} a day per car; a missed sale is "
            f"{j.cfg.missed_sale_days} days) for the time it takes. Each person's list is in this same order.</p>"
            f"<table><tr><th>#</th><th>Who</th><th>What</th><th>Car</th><th>If it waits</th><th>Why</th>"
            f"<th>Takes</th></tr>{''.join(out)}</table>")
