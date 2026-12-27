"""Automatic prioritization (Marc, Dec 11).

Every item on every list gets a dollar score: what it costs Glenside if the
item waits. The score comes from TIME, not from the size of the job. Marc:
"there is a $30 fix that needs to be done to the car to sell today. That would
be priority. Otherwise, that car would have to miss this sale and wait till
next Friday, and just that seven days cost us $210", while a $1,500 job that
isn't needed until next Friday's sale can wait.

    cost of waiting = carry + missed-sale risk
      carry            = $/day per car ($20 overhead + $7 interest = $27,
                         Settings) for each day the item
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

from . import salecal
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
    "Someone needs you": 5,  # a teammate's @ask (jimmy/teamasks.py)
    "Check-in inspection": 30, "Final inspection": 20,  # jimmy/inspections.py
    "Invoices to file": 5,  # match the cars Jimmy couldn't on a forwarded bill (jimmy/bills.py)
}
# A check-in holds up all of a car's recon, so it is needed this many days before the
# Thursday cutoff (about a week of recon), and never later than today.
CHECKIN_LEAD_DAYS = 7
ASK_GROUP = "Someone needs you"  # same as teamasks.GROUP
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
    miss: float = 0.0  # chance the car misses its sale if this waits
    no_date: bool = False  # the car has no (live) Target Run Date
    need_by: date | None = None


def day_cost(cfg: Any) -> float:
    """What one calendar day costs for any car (Marc, Dec 11: $20 overhead +
    $7 interest = $27, "Yes all cars"). Both are Settings tab values."""
    return float(cfg.daily_overhead_cost) + float(cfg.daily_interest_cost)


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


def miss_chance(slack: int | None, j: "Jimmy | None" = None) -> float:
    if slack is None:
        return MISS_NO_DATE
    left = max(slack, 0)
    if j is not None and left in MISS_CHANCE:
        from . import learn  # what really happened to cars with this much time left (off until an owner turns it on)
        return learn.value(j, f"miss:{left}", MISS_CHANCE[left])
    return MISS_CHANCE.get(left, MISS_FAR)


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
        e = j.db.estimate(int(ref)) if ref.isdigit() else None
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
    elif kind == "ask":  # a teammate's @ask: costs what its car costs, needed by the ask's due date
        from . import teamasks
        a = next((x for x in teamasks.asks(j, status="open") if str(x["id"]) == ref), None)
        if a:
            car = snap.car(a["car_id"]) if a["car_id"] else None
            need = a["due_date"]
    elif kind == "crd":  # a CR drop to fight: its size is what the lower grade costs (crdrop.py)
        from . import crdrop
        r = crdrop.get(j, int(ref)) if ref.isdigit() else None
        car = snap.car(r["car_id"]) if r else None
        size, blocks = float((r or {}).get("est_cost") or 0), False
    elif kind == "crs":  # CRs for the next run (crtrack.py): one car's cost of missing the sale, needed by its cutoff
        from . import crtrack
        sale, rs = crtrack.next_todo(j, snap)
        if rs:
            car, need = rs[0].car, j.cutoff_for(sale)
    elif kind == "insp":  # waiting inspection: check-in holds up all recon; final is the last thing before the sale
        cid, _, which = ref.rpartition(":")
        car = snap.car(cid)
        if car is not None and car.target_sale:
            cut = j.cutoff_for(car.target_sale)
            need = max(cut - timedelta(days=CHECKIN_LEAD_DAYS), j.today()) if which == "checkin" else cut
    elif kind == "inbox":  # an email to check (inbox.py): costs what its first car costs, needed today
        from . import inbox
        r = inbox.get(j, int(ref)) if ref.isdigit() else None
        ids = (r or {}).get("car_ids") or []
        car = snap.car(ids[0]) if ids else None
        blocks, need = car is not None, j.today()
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
    today = j.today()
    car, step, size, blocks, need = _ref(j, snap, t)
    per_day = day_cost(cfg)
    lost = per_day * float(cfg.missed_sale_days)  # calendar days
    mins = max(EFFORT_MIN.get(t.group, EFFORT_DEFAULT), EFFORT_FLOOR)
    sc = Score(size=size, minutes=EFFORT_MIN.get(t.group, EFFORT_DEFAULT))
    if car is None or car.status == SOLD or not blocks:
        sc.why = "Doesn't hold up a car"
        if t.group == ASK_GROUP:
            sc.why = "Not about a car"
        elif t.id.startswith("bill:"):
            sc.why = ("Nothing is filed until the vendor is named" if t.title.startswith("Which vendor")
                      else "Jimmy couldn't tell which car; only a person can")
        elif t.id.startswith("arb:"):
            sc.why = "Arbitration windows are short: submit it before the deadline"
        elif t.id == "titles:critical":  # sold, no title, 16+ days (titles.py, Marc Dec 21)
            sc.why = "The buyer can arbitrate any day now, and the sale is lost"
        elif t.id == "pendingsold:due":  # weekly, until paid and titled (carstatus.py, Marc Dec 22)
            sc.why = "Sold cars still waiting on money or a title"
        elif t.id == "auctionresults:waiting":  # auctionresults.py, Marc Dec 22
            sc.why = "The auction results email is waiting on these"
        elif t.id == "titles:presale":  # titles.py, Marc Dec 26
            sc.why = "These cars run in the next sale"
        elif t.id == "titles:chase":
            sc.why = "No title means no sale, and nobody has set a date to follow up"
        elif t.id == "titles:due":
            sc.why = "You set these dates on Titles"
        elif t.id.startswith("crd:"):  # CR drops rank by what the lower grade costs (Marc, Dec 18)
            sc.dollars = round(size)
            sc.why = f"The lower CR costs about {_m(size)} at the sale"
            return sc
        elif t.id == "carrep:new":  # new cars with no Carfax or CR (carreports.py, Marc Dec 22)
            sc.why = "Check-in needs the damage list before the car gets here"
        elif t.id == "carrep:missing":
            sc.why = "Every car needs both"
        elif t.id == "carrep:look":  # Carfax and condition reports to check (carreports.py)
            sc.why = "What the reports say is on the check-in form"
        elif t.id.startswith("costreview:"):
            sc.why = "The auction sheet goes out at 8 PM with these Floors"
        elif t.id.startswith("billflag:"):
            sc.why = "Jimmy never approves a bill; you decide"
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
    p = miss_chance(slack, j)
    sc.miss, sc.no_date = p, cutoff is None
    sc.dollars = round(per_day + p * lost)
    sc.need_by = need if cutoff else None
    sc.per_hour = sc.dollars * 60.0 / mins
    if cutoff and need:
        sale = f"car runs {salecal.short(run, j)}, {_when(today, need)}"
        if slack is not None and slack <= 0 and need > today:
            sale = f"car runs {salecal.short(run, j)} and is already behind"
        if slack is not None and slack <= 0:
            sale += f": miss it and the car waits a week ({_m(lost)})"
    else:
        sale = "no Target Run Date, every day costs " + _m(per_day)
    sc.why = f"Saves {_m(sc.dollars)}: {sale}"
    sc.when = (f"Car runs {fmt_date(run)}, {_when(today, need)}" if cutoff and need else "")
    if size:
        sc.why += f". {_m(size)} job"
    return sc


def rank(j: "Jimmy", snap: Snapshot, tasks: list["Task"], p: Any = None) -> list["Task"]:
    """Score every item and sort the list, most money first. Sets t.score,
    t.why and t.rank on each item. p = whose list it is: items matching their
    role's watch-fors (People page) move up and say "Your focus: ..."."""
    from . import blocking, people
    for t in tasks:
        s = score(j, snap, t)
        lift, focus = people.boost(j, p, t, s)
        if focus and s.dollars:
            s.why += f". Your focus: {focus.lower()}"
        t.score, t.why, t.minutes, t.when = s.dollars, s.why, s.minutes, s.when
        _, t.waiting, t.waiting_vendor = blocking.waiting(j, snap, t, p)
        # items with nothing to tap ("waiting on Glenside", FYIs) go last and get no number.
        # A teammate's ask always sits at the top (Marc, Dec 11), then anything someone else
        # is waiting on (Marc, Dec 13); both ranked by the dollars they hold up. Then the rest,
        # by dollars per hour of the person's time.
        # A forwarded bill Jimmy couldn't finish filing counts like a teammate's ask (Marc, Dec 14:
        # "a to-do to somebody ... they have to figure it out").
        tier = 0 if t.group == ASK_GROUP or t.id.startswith(("bill:", "arb:", "crd:", "titles:critical", "titles:presale", "costreview:", "carrep:new")) else 1 if t.waiting else 2
        rest = (-s.per_hour * lift, -s.dollars, -s.size, s.need_by or date.max, t.id)
        t._key = (not t.to_do, tier) + ((-s.dollars,) if tier < 2 else (0,)) + rest
        t._board_key = (not t.to_do,) + rest  # on the recon board everything competes on dollars per hour
    tasks.sort(key=lambda t: t._key)
    for i, t in enumerate([t for t in tasks if t.to_do], 1):
        t.rank = i
    return tasks


def everyone(j: "Jimmy", snap: Snapshot, limit: int = 15) -> list[tuple[str, "Task"]]:
    """The top items across every team member and vendor, for the recon board and the TV.
    Items about a pending (sold) car stay on people's own lists but not on the board (Marc, Dec 26)."""
    from . import todo
    from .models import PENDING
    rows: list[tuple[str, Task]] = []
    seen: set[str] = set()
    for p in snap.team + snap.vendors:
        for t in rank(j, snap, todo.tasks_for(j, snap, p), p):
            if t.id in seen and not t.id.startswith(("appr:", "own:", "off:")):
                continue
            seen.add(t.id)
            rows.append((p.name, t))
    rows.sort(key=lambda r: r[1]._board_key)  # on the board, asks and blockers compete on dollars alone
    out = []
    for who, t in rows:
        if len(out) >= limit:
            break
        car = todo._task_car(j, snap, t)
        if car is None or car.status != PENDING:
            out.append((who, t))
    return out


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
            f"if it waits ({_m(day_cost(j.cfg))} a day per car; a missed sale is "
            f"{j.cfg.missed_sale_days} days) for the time it takes. Each person's list is in this same order.</p>"
            f"<table><tr><th>#</th><th>Who</th><th>What</th><th>Car</th><th>If it waits</th><th>Why</th>"
            f"<th>Takes</th></tr>{''.join(out)}</table>")


# ---- "Do this next" (Marc, Dec 11: "almost make it so that it thinks for our people in their role") ----
NEXT_CSS = (".next{background:#14365d;color:#fff;border-radius:12px;padding:14px;margin:10px 0}"
            ".next .r{font-size:12px;text-transform:uppercase;letter-spacing:.05em;opacity:.8}"
            ".next .a{font-size:19px;font-weight:700;margin:4px 0}.next .w{font-size:14px;background:rgba(255,255,255,.14);"
            "border-radius:6px;padding:4px 8px;display:inline-block;margin:2px 0 6px}"
            ".next ol{margin:6px 0 0 18px;padding:0;font-size:14px}.next a{color:#fff}")


def role_of(j: "Jimmy", p: Any, top: "Task") -> str:
    """How to talk to this person about their next item: by what the item is
    (Joey both orders parts and manages cars), else by their role."""
    if p.kind == "vendor":
        return "vendor"
    if top.group == "Moves":
        return "driver"
    if top.group.lower() in ("parts", "detail"):
        return top.group.lower()
    if top.group in ("Check-in inspection", "Final inspection"):
        return "inspector"
    if top.group in ("Approve", "Pick a vendor", "Your cars", "Off track") or p.role.lower() in ("manager", "owner"):
        return "manager"
    return "staff"


ROLE_LINE = {
    "vendor": "Start here: the job Glenside needs most",
    "driver": "Your next drive",
    "parts": "Your next parts job",
    "detail": "Next car to detail",
    "inspector": "Next car to inspect",
    "manager": "Your most valuable next move",
    "staff": "Do this next",
}


def _car_words(title: str) -> str:
    """'Late: 2017 Chevrolet Malibu, stock 4904, VIN ..004904' -> '2017 Chevrolet Malibu, stock 4904'."""
    t = title.split(": ", 1)[1] if ": " in title and not title.startswith(("Estimate", "Two quotes", "Extra")) else title
    return t.split(", VIN")[0]


def action_line(t: "Task") -> str:
    """One plain sentence telling the person what to do, in their job's words."""
    if t.id.startswith("all:"):  # a pile of the same work (bundles.py)
        return t.title
    car = _car_words(t.title)
    g, title = t.group, t.title
    if g == "Approve":
        on = t.detail.split(", VIN")[0] if ", VIN" in t.detail else ""
        on = f" for the {on}" if on else ""
        if title.startswith("Two quotes"):
            return f"Pick a quote{on}: {title.split(': ', 1)[1]}"
        what, _, rest = title.partition(": ")
        return f"Approve or decline {rest}{on} ({what.lower()})" if rest else title
    if g == "Pick a vendor":
        return f"Pick a vendor for the {car}"
    if g == "Parts":
        return f"Check in the parts for the {car}" if title.startswith("Parts arriving") else f"Order the parts for the {car}"
    if g == "Moves":
        where = t.detail.split(", by")[0]
        return f"Drive the {car}: {where}"
    if g == "Off track":
        return f"Get the {car} back on track for its sale"
    if g == "Your cars":
        if title.startswith("Late"):
            return f"Call the vendor on the late {car}"
        if title.startswith("Vendor waiting"):
            return f"The vendor is waiting on us for the {car}: answer them"
        return f"Schedule the {car}"
    if g == "Send estimate":
        return f"Send the estimate and before photos for the {car}"
    if g == "Jobs":
        return f"Work on the {car}"
    if g == "Completed photos needed":
        return f"Send the completed photos for the {car}"
    if g == "Check-in inspection":
        return f"Check in the {car}: inspect it so recon can start"
    if g == "Final inspection":
        return f"Final check on the {car}, with its walkaround video"
    if g not in ("Updates",) and ": " in title:  # department jobs, e.g. "Detail: 2019 Mazda CX-5, ..."
        return f"{g} the {car}" if g.lower() == "detail" else f"{g}: {car}"
    return title


def next_html(j: "Jimmy", p: Any, tasks: list["Task"]) -> str:
    """The top of a person's page: the one thing to do next, why, then the two after it."""
    from html import escape
    todo_ = [t for t in tasks if t.actions]
    if not todo_:
        return ""
    top = todo_[0]
    then = [t for t in tasks if t.to_do and t is not top][:2]
    why = top.why if p.kind == "team" else (top.when or "")
    out = [f"<div class=next><div class=r>{escape(ROLE_LINE.get(role_of(j, p, top), ROLE_LINE['staff']))}</div>"
           f"<div class=a>{escape(action_line(top))}</div>"]
    from . import blocking
    waits = blocking.tag(top, p)
    if waits:
        out.append(f"<div class=w style='background:#ef6c00'>&#9203; {escape(waits)}</div><br>")
    if why:
        out.append(f"<div class=w>{escape(why)}</div>")
    if then:
        out.append("<div style='font-size:13px;opacity:.85'>Then:</div><ol start=2>" + "".join(
            f"<li>{escape(action_line(t))}" + (f" ({_m(t.score)})" if p.kind == "team" and t.score else "") + "</li>"
            for t in then) + "</ol>")
    out.append("<div style='font-size:12px;opacity:.75;margin-top:6px'>Details and buttons are below, in the same "
               "order, #1 first.</div></div>")
    return "".join(out)
