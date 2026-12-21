"""Where the days go (Marc, Dec 13): split each car's days from purchase to sale
into what the car was waiting on, so we know which step to fix first on the way
from ~27 days to 12.

Every calendar day from the purchase date up to the sold date (or today, for a car
still in stock) gets exactly one bucket. When two things overlap on a day, the one
higher on this list wins, because it is what the car was really stuck on:

  Waiting on approval   an estimate sat with a manager or owner (estimates table:
                        asked -> decided)
  Waiting on estimate   Jimmy asked a vendor for a quote and none had come in yet
                        (estimate_requested event -> first estimate)
  Waiting on parts      a Parts step was open (step first seen -> completed)
  Waiting on driver     a move was waiting or on the road (transport jobs, and
                        Transport steps drop-off -> completed)
  At body shop / At mechanic / At other vendors
                        a vendor step from drop-off to completed
  Detail                a Detail step: drop-off (or the day it became next up,
                        after the steps before it finished) -> completed
  Waiting on final check
                        recon all done, final inspection not passed yet (only once
                        a car has had a final inspection, or is waiting for one)
  Ready, waiting for sale
                        nothing left to do: last step done -> sold
  Before recon started  purchase -> the first thing that happened
  Idle                  steps still open, but nothing above was happening
  No record             a day Jimmy can't explain and that falls before Jimmy's own
                        records start (his first logged event). Never guessed.

Sources: the live Kintone snapshot for cars in stock, the steps_current analysis
copy (mirror.py) for sold cars, and Jimmy's own estimates, transport_jobs,
inspections and events tables. Approval, estimate and driver waits only exist from
the day Jimmy started logging, so older cars show more No record; the page says so.

Owners and managers see the averages under Reports > Where the days go; every car
page shows that car's own split.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any, Iterable

from .models import DONE, IN_STOCK, PENDING, Car, Snapshot, Step
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

# (key, label, colour, priority). Hues: the dataviz default categorical palette in fixed
# order; the four "nobody working on it" buckets are greys so the waits that need a person stand out.
BUCKETS = [
    ("approval", "Waiting on approval", "#00b894", 90),
    ("estimate", "Waiting on estimate", "#ec4647", 85),
    ("parts", "Waiting on parts", "#f2a600", 80),
    ("driver", "Waiting on driver", "#ee7fac", 70),
    ("body", "At body shop", "#257de0", 60),
    ("mech", "At mechanic", "#f47230", 60),
    ("vendor", "At other vendors", "#6a4ce2", 60),
    ("detail", "Detail", "#008a17", 50),
    ("final", "Waiting on final check", "#6f6f6f", 40),
    ("ready", "Ready, waiting for sale", "#9e9e9e", 30),
    ("before", "Before recon started", "#c4c4c4", 20),
    ("idle", "Idle, steps open", "#dcdcdc", 10),
    ("norecord", "No record", "#f0f0f0", 0),
]
LABEL = {k: lab for k, lab, _, _ in BUCKETS}
COLOR = {k: col for k, _, col, _ in BUCKETS}
PRIO = {k: p for k, _, _, p in BUCKETS}
ORDER = [k for k, *_ in BUCKETS]
NOT_ACTIONABLE = {"norecord"}
PERIODS = (30, 60, 90, 180)
DEFAULT_DAYS = 60
THIN = 0.5  # a car with more than half its days in No record counts as thin history


@dataclass
class Seg:
    bucket: str
    start: date
    end: date  # exclusive
    what: str = ""


@dataclass
class Split:
    car_id: str
    stock: str
    label: str
    bought: date
    end: date
    sold: bool
    days: dict[str, int] = field(default_factory=dict)
    runs: list[Seg] = field(default_factory=list)  # consecutive days merged, in date order

    @property
    def total(self) -> int:
        return (self.end - self.bought).days

    @property
    def unknown(self) -> int:
        return self.days.get("norecord", 0)

    @property
    def thin(self) -> bool:
        return self.total > 0 and self.unknown / self.total > THIN

    @property
    def now(self) -> str:
        return self.runs[-1].bucket if self.runs else "before"


# ---- reading the data ---------------------------------------------------------------
def _d(j: "Jimmy", x: Any) -> date | None:
    if x is None or x == "":
        return None
    if isinstance(x, datetime):
        return local(j.cfg, x).date()
    if isinstance(x, date):
        return x
    try:
        return date.fromisoformat(str(x)[:10])
    except ValueError:
        return None


@dataclass
class Sources:
    since: date | None  # first day of Jimmy's own records
    steps: dict[str, list[Step]]
    first_seen: dict[str, date]
    estimates: dict[str, list[dict]]
    requested: dict[str, date]  # step id -> first estimate_requested
    jobs: dict[str, list[dict]]
    finals: dict[str, list[dict]]


def sources(j: "Jimmy", snap: Snapshot) -> Sources:
    from . import scorecard
    steps: dict[str, list[Step]] = defaultdict(list)
    for s in scorecard.history(j.db, snap):
        steps[s.car_id].append(s)
    first_seen: dict[str, date] = {}
    try:
        from sqlalchemy import select

        from .mirror import steps_current
        with j.db.engine.connect() as c:
            for r in c.execute(select(steps_current.c.step_id, steps_current.c.first_seen)):
                if r.first_seen:
                    first_seen[r.step_id] = _d(j, r.first_seen)
    except Exception:  # noqa: BLE001  (no analysis copy yet)
        pass
    since = None
    try:
        from sqlalchemy import func, select

        from .db import events
        with j.db.engine.connect() as c:
            since = _d(j, c.execute(select(func.min(events.c.ts)).where(
                events.c.kind.notin_(("dash_view", "dash_signin", "dash_code_sent")))).scalar())
    except Exception:  # noqa: BLE001
        pass
    ests: dict[str, list[dict]] = defaultdict(list)
    for e in j.db.estimates():
        ests[e["car_id"]].append(e)
    requested: dict[str, date] = {}
    for e in j.db.events("estimate_requested"):
        if e.get("step_id"):
            requested.setdefault(e["step_id"], _d(j, e["ts"]))
    jobs: dict[str, list[dict]] = defaultdict(list)
    for jb in j.db.jobs(status=None):
        if jb.get("status") != "cancelled":
            jobs[jb["car_id"]].append(jb)
    finals: dict[str, list[dict]] = defaultdict(list)
    try:
        from . import inspections
        for r in inspections.all_rows(j):
            if r["kind"] == inspections.FINAL:
                finals[r["car_id"]].append(r)
    except Exception:  # noqa: BLE001
        pass
    return Sources(since, steps, first_seen, ests, requested, jobs, finals)


# ---- the split ----------------------------------------------------------------------
def _group(step_type: str) -> str:
    t = (step_type or "").strip().lower().replace(" ", "")
    if t.startswith("body"):
        return "body"
    if t.startswith("mech"):
        return "mech"
    if t.startswith("part"):
        return "parts"
    if t.startswith("detail"):
        return "detail"
    if t.startswith("transport"):
        return "driver"
    return "vendor"


def segments(j: "Jimmy", src: Sources, car_id: str, bought: date, end: date,
             steps: list[Step] | None = None) -> list[Seg]:
    """Everything that was going on with one car, as dated pieces that may overlap."""
    steps = sorted(steps if steps is not None else src.steps.get(car_id, []), key=lambda s: s.order)
    segs: list[Seg] = []

    def add(b: str, a: date | None, z: date | None, what: str = "") -> None:
        if a is None:
            return
        a, z = max(a, bought), min(z or end, end)
        if z > a:
            segs.append(Seg(b, a, z, what))

    for e in src.estimates.get(car_id, []):
        asked = _d(j, e.get("asked_ts"))
        if asked:
            add("approval", asked, _d(j, e.get("decided_ts")), f"{e.get('vendor') or 'Estimate'} ${float(e.get('amount') or 0):,.0f}")
    got: dict[str, date] = {}
    for e in src.estimates.get(car_id, []):
        t = _d(j, e.get("ts"))
        if e.get("step_id") and t and (e["step_id"] not in got or t < got[e["step_id"]]):
            got[e["step_id"]] = t
    for s in steps:
        if s.id in src.requested:
            add("estimate", src.requested[s.id], got.get(s.id) or (s.completed if s.status == DONE else None),
                f"{s.type} quote from {s.vendor or 'vendor'}")
    for jb in src.jobs.get(car_id, []):
        add("driver", _d(j, jb.get("ts")), _d(j, jb.get("delivered_ts")),
            f"{jb.get('from_loc') or '?'} to {jb.get('to_loc') or '?'}")

    def seen(s: Step) -> date | None:
        f = src.first_seen.get(s.id)
        # a step already there on Jimmy's first day was made earlier: its first-seen date isn't its start
        return f if f and (src.since is None or f > src.since) else None

    done_dates: list[date] = []
    for s in steps:
        g = _group(s.type)
        stop = s.completed if s.completed else (None if s.status != DONE else bought)
        if g == "parts":
            add("parts", seen(s) or s.drop_off, stop, f"Parts{': ' + s.notes if s.notes else ''}")
        elif g == "detail":
            start = s.drop_off or (max(done_dates) if done_dates else None) or seen(s)
            add("detail", start, stop, "Detail" + (f" at {s.vendor}" if s.vendor else ""))
        else:
            add(g, s.drop_off, stop, f"{s.type}{' at ' + s.vendor if s.vendor else ''}")
        if s.completed:
            done_dates.append(s.completed)

    if steps and all(s.status == DONE for s in steps):
        last = max((s.completed for s in steps if s.completed), default=None)
        if last:
            passes = sorted(d for d in (_d(j, r["ts"]) for r in src.finals.get(car_id, []) if r["outcome"] == "pass")
                            if d and d >= last)
            if passes or src.finals.get(car_id):
                add("final", last, passes[0] if passes else None, "Final inspection")
                add("ready", passes[0] if passes else None, None, "Ready")
            else:
                add("ready", last, None, "Ready")
    return segs


def split(j: "Jimmy", src: Sources, car_id: str, stock: str, label: str, bought: date, end: date, sold: bool,
          steps: list[Step] | None = None) -> Split:
    segs = segments(j, src, car_id, bought, end, steps)
    first = min((s.start for s in segs), default=None)
    has_steps = bool(steps if steps is not None else src.steps.get(car_id))
    out = Split(car_id, stock, label, bought, end, sold)
    runs: list[Seg] = []
    d = bought
    while d < end:
        best = max((s for s in segs if s.start <= d < s.end), key=lambda s: PRIO[s.bucket], default=None)
        if best:
            b, what = best.bucket, best.what
        elif src.since is None or d < src.since or (sold and first is None and not has_steps):
            # before Jimmy's records, or a sold car with no recon rows at all: nothing to go on
            b, what = "norecord", ""
        elif first is None or d < first:
            b, what = ("before", "") if has_steps or first is not None else ("before", "Waiting for check-in")
        else:
            b, what = "idle", ""
        out.days[b] = out.days.get(b, 0) + 1
        if runs and runs[-1].bucket == b and runs[-1].what == what and runs[-1].end == d:
            runs[-1].end = d + timedelta(days=1)
        else:
            runs.append(Seg(b, d, d + timedelta(days=1), what))
        d += timedelta(days=1)
    out.runs = runs
    return out


def for_car(j: "Jimmy", car: Car, src: Sources | None = None, snap: Snapshot | None = None) -> Split | None:
    if not car.purchase_date:
        return None
    src = src or sources(j, snap or j.k.snapshot())
    sold = car.status not in (IN_STOCK, PENDING) and bool(car.sold_date)
    end = car.sold_date if sold else j.today()
    return split(j, src, car.id, car.stock, f"{car.year} {car.make} {car.model}".strip(), car.purchase_date,
                 max(end, car.purchase_date), sold, car.steps)


def sold_splits(j: "Jimmy", snap: Snapshot, src: Sources, days: int) -> list[Split]:
    from .owner import gone_cars
    start = j.today() - timedelta(days=days)
    return [split(j, src, g.car_id, g.stock, g.label, g.bought, g.sold, True)
            for g in gone_cars(j, snap) if g.sold >= start]


def stock_splits(j: "Jimmy", snap: Snapshot, src: Sources) -> list[Split]:
    out = []
    for c in snap.cars:
        if c.status in (IN_STOCK, PENDING):
            s = for_car(j, c, src)
            if s:
                out.append(s)
    return out


def averages(splits: Iterable[Split]) -> dict[str, float]:
    sp = list(splits)
    if not sp:
        return {}
    tot: dict[str, int] = defaultdict(int)
    for s in sp:
        for b, n in s.days.items():
            tot[b] += n
    return {b: tot[b] / len(sp) for b in ORDER if tot.get(b)}


def bottleneck(avg: dict[str, float]) -> str | None:
    cands = {b: v for b, v in avg.items() if b not in NOT_ACTIONABLE}
    return max(cands, key=cands.get) if cands else None


# ---- drawing --------------------------------------------------------------------------
CSS = """<style>
.dsbar{display:flex;gap:2px;height:22px;border-radius:4px;overflow:hidden;background:#fff}
.dsbar span{display:block;min-width:3px}.dsbar span:first-child{border-radius:4px 0 0 4px}
.dsbar span:last-child{border-radius:0 4px 4px 0}.dsbar span.norecord{background-image:repeating-linear-gradient(45deg,
#e2e2e2 0 2px,transparent 2px 6px)}.dsbar span:hover{outline:2px solid #191919;outline-offset:-2px}
.dsbar.sm{height:14px}.dskey{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:6px;
vertical-align:-1px}.num{text-align:right;white-space:nowrap}.dsbig{font-size:22px;font-weight:700}
.dsnote{background:#fff4e5;border-radius:8px;padding:10px 12px;font-size:14px}
</style>"""


def _days(n: float) -> str:
    return f"{n:.1f} day{'' if round(n, 1) == 1 else 's'}" if n != int(n) else f"{int(n)} day{'' if n == 1 else 's'}"


def bar(parts: dict[str, float], small: bool = False, title: str = "") -> str:
    tot = sum(parts.values()) or 1
    cells = "".join(
        f"<span class={b} style='flex:{v / tot:.4f} 1 0;background-color:{COLOR[b]}' "
        f"title='{escape(LABEL[b])}: {_days(round(v, 1))}{escape(title)}'></span>"
        for b in ORDER if (v := parts.get(b)))
    return f"<div class='dsbar{' sm' if small else ''}' role=img aria-label='{escape(_alt(parts))}'>{cells}</div>"


def _alt(parts: dict[str, float]) -> str:
    return ", ".join(f"{LABEL[b]} {_days(round(v, 1))}" for b in ORDER if (v := parts.get(b)))


def legend_table(parts: dict[str, float], per: str = "") -> str:
    tot = sum(parts.values()) or 1
    rows = "".join(
        f"<tr><td><span class=dskey style='background:{COLOR[b]}'></span>{escape(LABEL[b])}</td>"
        f"<td class=num>{_days(round(v, 1))}{per}</td><td class=num>{v / tot:.0%}</td></tr>"
        for b in ORDER if (v := parts.get(b)))
    return f"<div class=tw><table><tr><th>What the car was waiting on</th><th class=num>Days</th><th class=num>Share</th></tr>{rows}</table></div>"


def car_section(j: "Jimmy", car: Car, snap: Snapshot | None = None) -> str:
    """The car page's "Where the days went" card."""
    s = for_car(j, car, snap=snap)
    if s is None:
        return ("<h2>Where the days went</h2><div class=card><p class=muted>No purchase date on this car yet, "
                "so Jimmy can't count its days.</p></div>")
    if s.total == 0:
        return ("<h2>Where the days went</h2><div class=card><p class=muted>Bought today. Nothing to split yet.</p></div>")
    runs = "".join(
        f"<tr><td><span class=dskey style='background:{COLOR[r.bucket]}'></span>{escape(LABEL[r.bucket])}"
        f"{'<br><small>' + escape(r.what) + '</small>' if r.what else ''}</td>"
        f"<td>{fmt_date(r.start)}{' – ' + fmt_date(r.end - timedelta(days=1)) if (r.end - r.start).days > 1 else ''}</td>"
        f"<td class=num>{(r.end - r.start).days}</td></tr>" for r in s.runs)
    worst = bottleneck({b: float(v) for b, v in s.days.items()})
    head = (f"<p style='margin:0 0 8px'><b>{s.total} days</b> {'from purchase to sale' if s.sold else 'in stock so far'}"
            + (f". Most of it: <b>{escape(LABEL[worst])}</b> ({_days(s.days[worst])})." if worst else ".") + "</p>")
    note = ""
    if s.unknown:
        note = (f"<p class=dsnote>{_days(s.unknown)} fall before Jimmy's records start and can't be explained "
                "from the Recon Steps dates, so they show as No record. Jimmy doesn't guess them.</p>")
    return (f"<h2>Where the days went</h2>{CSS}<div class=card>{head}{bar(s.days)}{note}"
            f"<details style='margin-top:10px'><summary>Day by day</summary><div class=tw><table>"
            f"<tr><th>Waiting on</th><th>When</th><th class=num>Days</th></tr>{runs}</table></div></details></div>")


def render(j: "Jimmy", snap: Snapshot, days: int = DEFAULT_DAYS) -> str:
    from . import carpage
    from .dashboard import page
    days = days if days in PERIODS else DEFAULT_DAYS
    src = sources(j, snap)
    sold = sorted(sold_splits(j, snap, src, days), key=lambda s: s.end, reverse=True)
    stock = sorted(stock_splits(j, snap, src), key=lambda s: s.total, reverse=True)
    good = [s for s in sold if not s.thin]
    avg_all = averages(sold)
    avg = averages(good)
    worst = bottleneck(avg)
    by_car = {c.id: c for c in snap.cars}

    pick = " ".join(
        f"<a class=tag style='{'background:#14365d;color:#fff' if d == days else ''}' href='/dashboard/days?days={d}'>"
        f"Last {d} days</a>" for d in PERIODS)
    since = (f"Jimmy's own records start {fmt_date(src.since)} {src.since.year}." if src.since
             else "Jimmy has no records of his own yet.")
    cards = [f"<div class=card><p style='margin:0 0 6px'>{pick}</p><p class=muted style='margin:0'>Every calendar day "
             "from purchase to sale goes in one bucket: what the car was waiting on that day. When two things overlap, "
             "the one that holds the car up most wins (approval, then estimate, parts, driver, vendor, detail).</p></div>"]

    if not sold:
        cards.append(f"<div class=card><p>No cars sold in the last {days} days that Jimmy knows about.</p></div>")
    else:
        tot = sum(avg.values())
        if worst:
            half = tot - avg[worst] / 2
            cards.append(
                f"<div class=card><p style='margin:0'><span class=dsbig>{escape(LABEL[worst])}</span><br>is the biggest "
                f"piece: <b>{_days(round(avg[worst], 1))}</b> of the average <b>{_days(round(tot, 1))}</b> from purchase to "
                f"sale ({avg[worst] / tot:.0%}). Cutting it in half would bring the average to about "
                f"<b>{_days(round(half, 1))}</b>. Goal: 12.</p></div>")
        thin = len(sold) - len(good)
        note = ""
        if not good:
            note = (f"<p class=dsnote>All {len(sold)} cars sold in this period are mostly No record: they were bought "
                    f"before Jimmy started logging, and their Recon Steps rows have few dates. {escape(since)} "
                    "The split will fill in as cars bought from now on sell.</p>")
        elif thin:
            note = (f"<p class=dsnote>{thin} of {len(sold)} sold cars are left out of the average because more than half "
                    f"their days have no record (bought before Jimmy started logging). {escape(since)} "
                    f"Averages use the other {len(good)}.</p>")
        use = avg if good else avg_all
        cards.append(
            f"<div class=card><h3 style='margin-top:0'>Average sold car, last {days} days "
            f"<small class=muted>({len(good) if good else len(sold)} car{'s' if (len(good) if good else len(sold)) != 1 else ''})"
            f"</small></h3>{note}{bar(use)}<div style='margin-top:10px'>{legend_table(use, ' per car')}</div></div>")

        def link(sp: Split) -> str:
            c = by_car.get(sp.car_id)
            name = f"<b>{escape(sp.stock or sp.car_id)}</b> <small>{escape(sp.label)}</small>"
            return f"<a href='/dashboard{escape(carpage.path(j.cfg, c))}'>{name}</a>" if c else name

        rows = "".join(
            f"<tr><td>{link(sp)}{' <span class=tag>thin history</span>' if sp.thin else ''}</td>"
            f"<td>{fmt_date(sp.end)}</td><td class=num>{sp.total}</td><td style='min-width:220px'>"
            f"{bar(sp.days, small=True)}</td><td>{escape(LABEL[b]) if (b := bottleneck({k: float(v) for k, v in sp.days.items()})) else '-'}"
            f"</td></tr>" for sp in sold)
        cards.append(f"<div class=card><h3 style='margin-top:0'>Each sold car ({len(sold)})</h3><div class=tw><table>"
                     "<tr><th>Car</th><th>Sold</th><th class=num>Days</th><th>Split</th><th>Most days</th></tr>"
                     f"{rows}</table></div></div>")

    if stock:
        now: dict[str, int] = defaultdict(int)
        for s in stock:
            now[s.now] += 1
        chips = " ".join(f"<span class=tag><span class=dskey style='background:{COLOR[b]}'></span>{escape(LABEL[b])}: "
                         f"<b>{now[b]}</b></span>" for b in ORDER if now.get(b))
        rows = "".join(
            f"<tr><td>{link_stock(j, by_car.get(s.car_id), s)}</td><td class=num>{s.total}</td>"
            f"<td style='min-width:220px'>{bar(s.days, small=True)}</td><td>{escape(LABEL[s.now])}</td></tr>"
            for s in stock)
        cards.append(f"<div class=card><h3 style='margin-top:0'>In stock now ({len(stock)})</h3><p>Today: {chips}</p>"
                     "<div class=tw><table><tr><th>Car</th><th class=num>Days</th><th>So far</th><th>Waiting on today</th></tr>"
                     f"{rows}</table></div></div>")
    cards.append(f"<p class=muted>{escape(since)} Approval, estimate and driver waits only exist from then on. Older "
                 "days come only from the drop-off and completed dates on the Recon Steps table; a day nothing explains "
                 "shows as No record and is never guessed.</p>")
    return page("Where the days go", "Glenside Auto Sales · owners and managers", CSS + "".join(cards))


def link_stock(j: "Jimmy", c: Car | None, s: Split) -> str:
    from . import carpage
    name = f"<b>{escape(s.stock)}</b> <small>{escape(s.label)}</small>"
    return f"<a href='/dashboard{escape(carpage.path(j.cfg, c))}'>{name}</a>" if c else name
