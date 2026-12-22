"""Vendor scorecard (Marc, Dec 11): every vendor grouped by type, what we spend
with them, how fast they turn cars against the target, how many of our cars
they're sitting on right now and what that costs, a 0-100 score, a trend, and
one plain sentence on what to do.

Page: /t/<board code>/vendors (partners) or /t/<manager's code>/vendors
(managers and owners only). Period picker: last 30, 90, 180 or 365 days.

Where the numbers come from
* History: the steps_current analysis table (mirror.py) keeps every recon step
  Jimmy has ever seen, including cars that are sold and gone from Kintone.
  The live Kintone snapshot overrides it for cars still in stock.
* Spend: approved estimates, dated by when the estimate was approved (or the
  finish date, then drop-off). Steps that never need an estimate (Transport,
  in-house) count their invoice amount or book price instead.
* Turnaround: drop-off to finished, in calendar days (the same days Jimmy
  plans with). Target: the vendor's own Turnaround Days for that step type,
  otherwise the default (Mechanical 5, Body 7).
* On time: finished on or before the step's original due date (or within the
  target when there was no due date).
* Holding cost: Settings "overhead per car per day" ($20) + "interest per car
  per day" ($7) = $27 for every car, calendar days (Marc, Dec 11). "Past target" cost is
  only the days a car sat beyond its target, which is the cost the vendor added.

Score (0-100): speed 40 (full marks at or under target, 0 at twice the
target), on time 40, cars held past target now 20 (minus 2 per car-day past
target). Watch flag -5, Flagged -20. Under 3 finished jobs in the period the
speed and on-time parts use a neutral 70% and the score is marked "early".
Trend compares speed + on time in this period with the period before it.

The same score also nudges Jimmy's vendor suggestions on recon steps
(assign.suggest) and is written to the Vendor Stats tab of the Jimmy Lists sheet.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any, Iterable

from .models import AT_VENDOR, DONE, IN_STOCK, Person, Snapshot, Step
from .util import AVATAR, FOOTER, fmt_date

if TYPE_CHECKING:
    from .config import Config
    from .engine import Jimmy

PERIODS = (30, 90, 180, 365)
DEFAULT_DAYS = 90
MIN_JOBS = 3  # fewer finished jobs than this: too early to judge
TYPE_ORDER = ["Mechanical", "Body", "Detail", "Glass", "Paint", "Transport"]
ALIASES = {"bodyshop": "Body", "body shop": "Body", "body": "Body", "mech": "Mechanical", "mechanical": "Mechanical",
           "detail": "Detail", "transport": "Transport", "glass": "Glass"}


def day_cost(cfg: "Config") -> float:
    """What one car costs us per day sitting: overhead + interest on the money in the car, ours or the bank's (every car)."""
    return float(cfg.daily_overhead_cost) + float(cfg.daily_interest_cost)


def group_name(step_type: str) -> str:
    t = (step_type or "").strip()
    return ALIASES.get(t.lower(), t or "Other")


@dataclass
class Card:
    vendor: str
    group: str
    also: list[str] = field(default_factory=list)  # other kinds of work they do
    flag: str = "No"
    spend: float = 0.0
    spend_jobs: int = 0
    jobs: int = 0  # finished in the period
    avg_days: float | None = None
    avg_target: float | None = None
    on_time: int = 0
    on_time_pct: int | None = None
    over_days_period: int = 0  # car-days past target on jobs finished in the period
    held: list[dict[str, Any]] = field(default_factory=list)  # cars there now
    prev_jobs: int = 0
    prev_avg_days: float | None = None
    perf: float | None = None  # speed + on time, 0-80, this period
    prev_perf: float | None = None
    score: int = 0
    early: bool = False
    trend: str = "new"  # improving, worsening, steady, new
    top_pick: bool = False
    advice: str = ""
    cost_per_day: float = 27.0

    @property
    def held_days(self) -> int:
        return sum(h["days"] for h in self.held)

    @property
    def held_over_days(self) -> int:
        return sum(h["over"] for h in self.held)

    @property
    def cost_now(self) -> float:
        return self.held_days * self.cost_per_day

    @property
    def cost_over_now(self) -> float:
        return self.held_over_days * self.cost_per_day

    @property
    def cost_over_period(self) -> float:
        return self.over_days_period * self.cost_per_day

    @property
    def grade(self) -> str:
        return "Great" if self.score >= 85 else "Good" if self.score >= 70 else "Watch" if self.score >= 50 else "Poor"


# ---- data ---------------------------------------------------------------------------
_STEP_FIELDS = {f.name for f in dataclasses.fields(Step)}


def history(db: Any, snap: Snapshot) -> list[Step]:
    """Every recon step: the analysis copy, with live Kintone rows on top."""
    live = {s.id: s for c in snap.cars for s in c.steps}
    out: list[Step] = []
    try:
        from sqlalchemy import select

        from .mirror import steps_current
        with db.engine.connect() as c:
            rows = [dict(r._mapping) for r in c.execute(select(steps_current))]
    except Exception:  # noqa: BLE001  (no analysis table yet: live data only)
        rows = []
    for r in rows:
        sid = r.get("step_id")
        if not sid or sid in live:
            continue
        vals = {k: v for k, v in r.items() if k in _STEP_FIELDS and v is not None}
        vals = {k: (v.date() if isinstance(v, datetime) and k in ("drop_off", "due", "original_due", "completed")
                    else v) for k, v in vals.items()}
        try:
            out.append(Step(id=sid, **{k: v for k, v in vals.items() if k != "id"}))
        except TypeError:
            continue
    return out + list(live.values())


def target_days(cfg: "Config", v: Person | None, step_type: str) -> int:
    if v and step_type in v.turnaround_days:
        return v.turnaround_days[step_type]
    return cfg.default_turnaround.get(step_type, cfg.fallback_turnaround_days)


def _d(x: Any) -> date | None:
    if isinstance(x, datetime):
        return x.date()
    return x


def _spend(cfg: "Config", v: Person | None, s: Step) -> tuple[float, date | None]:
    when = _d(s.estimate_approved_at) or s.completed or s.drop_off
    if s.approved_estimate:
        return float(s.approved_estimate), when
    if s.type in cfg.no_estimate_types and (s.status == DONE or s.status == AT_VENDOR):
        amt = s.invoice_amount or (v.standard_price.get(s.type) if v else None) or 0.0
        return float(amt), when
    return 0.0, when


def _perf(rows: list[tuple[int, int, bool]]) -> float | None:
    """rows: (days, target, on_time). Speed 40 + on time 40."""
    if not rows:
        return None
    avg_days = sum(r[0] for r in rows) / len(rows)
    avg_t = sum(r[1] for r in rows) / len(rows)
    ratio = avg_days / avg_t if avg_t else 1.0
    speed = 40.0 if ratio <= 1 else max(0.0, 40.0 - 40.0 * (ratio - 1))
    return speed + 40.0 * sum(1 for r in rows if r[2]) / len(rows)


def _finished(cfg: "Config", v: Person | None, steps: Iterable[Step], start: date, end: date
              ) -> list[tuple[int, int, bool]]:
    out = []
    for s in steps:
        if s.status != DONE or not s.completed or not s.drop_off or not (start <= s.completed <= end):
            continue
        days = max(0, (s.completed - s.drop_off).days)
        t = target_days(cfg, v, s.type)
        due = s.original_due or s.due
        on = s.completed <= due if due else days <= t
        out.append((days, t, on))
    return out


def cards(cfg: "Config", db: Any, snap: Snapshot, today: date, days: int = DEFAULT_DAYS) -> dict[str, Card]:
    """Scorecards for every active vendor, by vendor name."""
    days = days if days > 0 else DEFAULT_DAYS
    start, prev_start = today - timedelta(days=days), today - timedelta(days=2 * days)
    cost = day_cost(cfg)
    steps = history(db, snap)
    by_vendor: dict[str, list[Step]] = {}
    for s in steps:
        if s.vendor:
            by_vendor.setdefault(s.vendor.strip().lower(), []).append(s)
    cars = {c.id: c for c in snap.cars}
    out: dict[str, Card] = {}
    for v in snap.vendors:
        if v.contact_status == "Inactive":
            continue
        mine = by_vendor.get(v.name.strip().lower(), [])
        kinds: dict[str, int] = {}
        for t in list(v.turnaround_days) + list(v.standard_price):
            kinds.setdefault(group_name(t), 0)
        for s in mine:
            g = group_name(s.type)
            kinds[g] = kinds.get(g, 0) + 1
        order = sorted(kinds, key=lambda g: (-kinds[g], TYPE_ORDER.index(g) if g in TYPE_ORDER else 99, g))
        c = Card(vendor=v.name, group=order[0] if order else "Other", also=order[1:], flag=v.flag, cost_per_day=cost)
        for s in mine:
            amt, when = _spend(cfg, v, s)
            if amt and when and start < when <= today:
                c.spend += amt
                c.spend_jobs += 1
        now_rows = _finished(cfg, v, mine, start + timedelta(days=1), today)
        prev_rows = _finished(cfg, v, mine, prev_start + timedelta(days=1), start)
        c.jobs, c.prev_jobs = len(now_rows), len(prev_rows)
        if now_rows:
            c.avg_days = round(sum(r[0] for r in now_rows) / len(now_rows), 1)
            c.avg_target = round(sum(r[1] for r in now_rows) / len(now_rows), 1)
            c.on_time = sum(1 for r in now_rows if r[2])
            c.on_time_pct = round(100 * c.on_time / len(now_rows))
            c.over_days_period = sum(max(0, r[0] - r[1]) for r in now_rows)
        if prev_rows:
            c.prev_avg_days = round(sum(r[0] for r in prev_rows) / len(prev_rows), 1)
        c.perf, c.prev_perf = _perf(now_rows), _perf(prev_rows)
        for s in mine:
            car = cars.get(s.car_id)
            if s.status != AT_VENDOR or car is None or car.status != IN_STOCK:
                continue
            since = s.drop_off or _d(car.location_since)
            held = max(0, (today - since).days) if since else 0
            t = target_days(cfg, v, s.type)
            c.held.append({"car": car, "step": s, "days": held, "target": t, "over": max(0, held - t)})
        c.held.sort(key=lambda h: -h["over"])
        # score
        c.early = c.jobs < MIN_JOBS
        base = c.perf if (c.perf is not None and not c.early) else (
            0.7 * 80 if c.perf is None else (c.perf * c.jobs + 0.7 * 80 * (MIN_JOBS - c.jobs)) / MIN_JOBS)
        hold = max(0.0, 20.0 - 2.0 * c.held_over_days)
        flag = 20 if v.flag == "Flagged" else 5 if v.flag == "Watch" else 0
        c.score = int(round(max(0.0, min(100.0, base + hold - flag))))
        if c.jobs >= 2 and c.prev_jobs >= 2 and c.perf is not None and c.prev_perf is not None:
            d = c.perf - c.prev_perf
            c.trend = "improving" if d >= 5 else "worsening" if d <= -5 else "steady"
        out[v.name] = c
    # one top pick per kind of work
    groups: dict[str, list[Card]] = {}
    for c in out.values():
        groups.setdefault(c.group, []).append(c)
    for g, cs in groups.items():
        ok = [c for c in cs if not c.early and c.flag != "Flagged" and c.score >= 70 and c.held_over_days <= 2]
        if len(cs) > 1 and ok:
            max(ok, key=lambda c: (c.score, -(c.avg_days or 99))).top_pick = True
    for c in out.values():
        c.advice = advise(c)
    return out


def _n(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def advise(c: Card) -> str:
    """One plain sentence: what should we do with this vendor?"""
    kind = c.group.lower() if c.group != "Other" else "these"
    slow = (c.avg_days is not None and c.avg_target is not None and not c.early and c.avg_days >= c.avg_target + 1)
    if c.flag == "Flagged":
        return "Flagged in the Vendors list. Don't send new work until a manager clears it."
    if c.held_over_days:
        over = [h for h in c.held if h["over"]]
        s = (f"Holding {_n(len(over), 'car')} {_n(c.held_over_days, 'day')} past target "
             f"(${c.cost_over_now:,.0f} so far). Call them today")
        if slow or c.trend == "worsening" or c.score < 70:
            s += f"; send fewer {kind} jobs here until they catch up"
        return s + "."
    if c.jobs == 0 and not c.held:
        return "No finished jobs in this period."
    if c.early:
        return f"Only {_n(c.jobs, 'finished job')} in this period: too early to judge."
    if c.top_pick:
        return f"Top pick for {kind}: {c.avg_days:g} days on average, {c.on_time_pct}% on time."
    if slow:
        s = f"Averages {c.avg_days:g} days against a {c.avg_target:g}-day target"
        if c.trend == "worsening":
            s += " and getting slower"
        return s + f"; send fewer {kind} jobs here."
    if c.on_time_pct is not None and c.on_time_pct < 70:
        return (f"Late on {c.jobs - c.on_time} of {c.jobs} jobs. Ask for a firm finish date at drop-off "
                f"and hold them to it.")
    faster = c.prev_avg_days is not None and c.avg_days is not None and c.avg_days < c.prev_avg_days
    if c.trend == "worsening":
        if not faster and c.prev_avg_days != c.avg_days:
            return f"Slipping: {c.prev_avg_days:g} days last period, {c.avg_days:g} now. Keep an eye on them."
        return f"Late more often than before ({c.on_time_pct}% on time now). Keep an eye on them."
    if c.trend == "improving":
        if faster:
            return f"Getting faster ({c.prev_avg_days:g} days, now {c.avg_days:g}). Keep sending work."
        return f"On time more often than before ({c.on_time_pct}% now). Keep sending work."
    return "On target. Keep sending work."


_cache: dict[str, Any] = {}


def cached(j: "Jimmy", snap: Snapshot, days: int = DEFAULT_DAYS) -> dict[str, Card]:
    """Same snapshot, same answer: vendor suggestions ask once per page."""
    key = (j.today(), days)
    if _cache.get("snap") is snap and _cache.get("key") == key and _cache.get("db") is j.db:
        return _cache["val"]
    val = cards(j.cfg, j.db, snap, j.today(), days)
    _cache.update(snap=snap, key=key, db=j.db, val=val)
    return val


# ---- page ---------------------------------------------------------------------------
TREND = {"improving": ("▲ improving", "#2e7d32"), "worsening": ("▼ worsening", "#c62828"),
         "steady": ("● steady", "#5f6b7a"), "new": ("not enough history", "#8a94a3")}
GRADE_COLOR = {"Great": "#2e7d32", "Good": "#558b2f", "Watch": "#ef6c00", "Poor": "#c62828"}

CSS = ("body{font-family:-apple-system,system-ui,sans-serif;margin:0;background:#f4f5f7;color:#1d2733}"
       "header{background:#14365d;color:#fff;padding:14px 16px}h1{margin:0;font-size:20px}header a{color:#fff}"
       "main{padding:12px;max-width:1200px;margin:auto}.k{display:flex;gap:10px;flex-wrap:wrap;margin:8px 0}"
       ".k div{background:#fff;border-radius:10px;padding:12px 16px;min-width:150px}.k b{display:block;font-size:24px}"
       ".bad b{color:#c62828}.per a{display:inline-block;padding:6px 12px;border-radius:16px;background:#fff;"
       "color:#14365d;text-decoration:none;margin-right:6px;border:1px solid #b8c2cf}.per a.on{background:#14365d;color:#fff}"
       "h2{margin:22px 0 6px;font-size:18px}h2 small{font-weight:400;color:#5f6b7a;font-size:14px}"
       "table{border-collapse:collapse;width:100%;background:#fff;border-radius:10px;overflow:hidden;font-size:14px}"
       "td,th{padding:8px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}th{background:#eef1f5;font-size:13px}"
       ".sc{display:inline-block;min-width:34px;text-align:center;font-weight:700;color:#fff;border-radius:8px;padding:4px 6px}"
       ".tp{background:#e8f5e9;color:#2e7d32;border-radius:8px;padding:1px 6px;font-size:12px;font-weight:600;margin-left:4px}"
       ".red{color:#c62828;font-weight:600}.mut{color:#6b7684;font-size:12px}.adv{font-weight:600}"
       ".bar{height:6px;background:#eef1f5;border-radius:3px;margin-top:4px;width:110px}"
       ".bar i{display:block;height:6px;border-radius:3px}"
       "@media(max-width:760px){.hide{display:none}table tr:first-child{display:none}"
       "tr{display:grid;grid-template-columns:1fr 1fr;border-bottom:8px solid #f4f5f7}td{border:0;padding:6px 10px}"
       "td.v,td.adv{grid-column:1/-1}td.adv{background:#f8fafc}"
       "td[data-l]:before{content:attr(data-l);display:block;font-size:11px;color:#6b7684;text-transform:uppercase}}")


def _money(x: float) -> str:
    return f"${x:,.0f}"


def _row(j: "Jimmy", c: Card, me: str) -> str:
    from . import carpage
    col = GRADE_COLOR[c.grade]
    tr, tcol = TREND[c.trend]
    q = f"?me={escape(me)}" if me else ""
    if c.avg_days is not None:
        pct = min(100, round(100 * c.avg_days / (2 * c.avg_target))) if c.avg_target else 50
        bcol = "#2e7d32" if c.avg_days <= c.avg_target else "#ef6c00" if c.avg_days < c.avg_target + 2 else "#c62828"
        speed = (f"<b>{c.avg_days:g}</b> day{'' if c.avg_days == 1 else 's'} <span class=mut>target {c.avg_target:g}</span>"
                 f"<div class=bar><i style='width:{pct}%;background:{bcol}'></i></div>"
                 + (f"<span class=mut>was {c.prev_avg_days:g} before</span>" if c.prev_avg_days is not None else ""))
    else:
        speed = "<span class=mut>no finished jobs</span>"
    ot = (f"<b>{c.on_time_pct}%</b><br><span class=mut>{c.on_time} of {c.jobs}</span>"
          if c.on_time_pct is not None else "<span class=mut>-</span>")
    held = []
    for h in c.held:
        car = h["car"]
        cls = " class=red" if h["over"] else ""
        held.append(f"<a{cls} href='{escape(carpage.path(j.cfg, car))}{q}'>{escape(car.stock)}</a>"
                    f"<span{cls}> {h['days']}d</span>" + (f"<span class=red> (+{h['over']})</span>" if h["over"] else ""))
    held_html = (f"<b>{len(c.held)}</b> · " + ", ".join(held)) if held else "<span class=mut>none</span>"
    cost = (f"<span class=red>{_money(c.cost_over_now)}</span> now<br>" if c.cost_over_now else "") + (
        f"{_money(c.cost_over_period)} <span class=mut>this period</span>" if c.over_days_period
        else ("" if c.cost_over_now else "<span class=mut>$0</span>"))
    also = f"<br><span class=mut>also {escape(', '.join(c.also))}</span>" if c.also else ""
    flag = f" <span class=red>({escape(c.flag.lower())})</span>" if c.flag in ("Watch", "Flagged") else ""
    from . import consent
    from . import agreement
    cb = (" " + consent.badge(j, c.vendor, short=True) + " " + agreement.badge(j, c.vendor, short=True)
          + " " + agreement.coi_badge(j, c.vendor, short=True))
    return (f"<tr><td class=v><b>{escape(c.vendor)}</b>{flag}{cb}{'<span class=tp>Top pick</span>' if c.top_pick else ''}{also}</td>"
            f"<td data-l=Score><span class=sc style='background:{col}'>{c.score}</span> <span class=mut>{c.grade}"
            f"{' · early' if c.early else ''}</span><br><span style='color:{tcol};font-size:12px'>{tr}</span></td>"
            f"<td data-l=Spend>{_money(c.spend)}<br><span class=mut>{_n(c.spend_jobs, 'job')}</span></td>"
            f"<td data-l=Turnaround>{speed}</td><td data-l='On time'>{ot}</td><td data-l='Cars there now'>{held_html}</td>"
            f"<td data-l='Past-target cost'>{cost}</td>"
            f"<td class=adv data-l='What to do'>{escape(c.advice)}</td></tr>")


def render(j: "Jimmy", snap: Snapshot, days: int = DEFAULT_DAYS, base: str = "", me: str = "") -> str:
    """base: the page's own path (for the period links); me: a manager's list
    code, so car links open pages they can edit."""
    days = days if days in PERIODS else DEFAULT_DAYS
    cs = cards(j.cfg, j.db, snap, j.today(), days)
    groups: dict[str, list[Card]] = {}
    for c in cs.values():
        groups.setdefault(c.group, []).append(c)
    order = sorted(groups, key=lambda g: (TYPE_ORDER.index(g) if g in TYPE_ORDER else 50, g))
    spend = sum(c.spend for c in cs.values())
    held = sum(len(c.held) for c in cs.values())
    over_cars = sum(1 for c in cs.values() for h in c.held if h["over"])
    over_now = sum(c.cost_over_now for c in cs.values())
    over_period = sum(c.cost_over_period for c in cs.values())
    cost = day_cost(j.cfg)
    per = "".join(f"<a class='{'on' if d == days else ''}' href='{escape(base)}?days={d}'>{d} days</a>" for d in PERIODS)
    secs = []
    for g in order:
        rows = sorted(groups[g], key=lambda c: (-c.top_pick, -c.score, c.vendor))
        gs = sum(c.spend for c in rows)
        gh = sum(len(c.held) for c in rows)
        secs.append(f"<h2>{escape(g)} <small>{_n(len(rows), 'vendor')} · {_money(gs)} spent · "
                    f"{_n(gh, 'car')} there now</small></h2><table><tr><th>Vendor</th><th>Score</th>"
                    f"<th>Spend</th><th>Turnaround</th><th>On time</th><th>Cars there now (days, +past target)</th>"
                    f"<th>Holding cost past target</th><th>What to do</th></tr>"
                    + "".join(_row(j, c, me) for c in rows) + "</table>")
    from . import notusing
    j.db.log("vendor_scorecard_opened", days=days)
    back = escape(base.rsplit("/vendors", 1)[0]) if base else ""
    return (f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Jimmy: vendor scorecard</title><style>{CSS}</style></head><body><header>{AVATAR}"
            f"<h1>Vendor scorecard</h1><div>Glenside Auto Sales · {fmt_date(j.today())}"
            + (f" · <a href='{back}'>back</a>" if back else "") + "</div></header><main>"
            f"<div class=per>Period: {per}</div>"
            f"<div class=k><div><b>{_money(spend)}</b>spent with vendors, last {days} days</div>"
            f"<div><b>{held}</b>cars at vendors now</div>"
            f"<div class=bad><b>{over_cars}</b>past their target now</div>"
            f"<div class=bad><b>{_money(over_now)}</b>holding cost past target, now</div>"
            f"<div><b>{_money(over_period)}</b>past-target cost, last {days} days</div></div>"
            + notusing.card(j, snap, "vendor")  # vendors with work who aren't using Jimmy (Marc, Dec 22)
            + "".join(secs)
            + f"<p class=mut>Spend = approved estimates (Transport and in-house: invoice or book price). Turnaround = "
            f"drop-off to finished, calendar days, against each vendor's own target (default Mechanical 5, Body 7). "
            f"Holding cost = {_money(cost)} per car per day: {_money(j.cfg.daily_overhead_cost)} overhead + "
            f"{_money(j.cfg.daily_interest_cost)} interest (Settings tab). Score out of 100: "
            f"speed 40, on time 40, cars held past target 20. Under {MIN_JOBS} finished jobs is marked early. "
            f"Trend compares with the {days} days before.</p></main>{FOOTER}</body></html>")


# ---- Vendor Stats tab ---------------------------------------------------------------
STATS_COLUMNS = ["Type", "Spend 90d", "Jobs 90d", "Avg Days", "Target Days", "On Time %", "Cars There Now",
                 "Days Past Target Now", "Holding Cost Past Target", "Score", "Trend", "Recommendation"]


def stats_cells(c: Card | None) -> list[Any]:
    if c is None:
        return [""] * len(STATS_COLUMNS)
    return [c.group, round(c.spend, 2), c.jobs, "" if c.avg_days is None else c.avg_days,
            "" if c.avg_target is None else c.avg_target, "" if c.on_time_pct is None else c.on_time_pct,
            len(c.held), c.held_over_days, round(c.cost_over_now, 2), c.score, c.trend, c.advice]
