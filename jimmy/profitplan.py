"""Profit recommendations (Marc, Dec 25: Jimmy should "make suggestions and recommendations for us to reach our goals:
The most profit in the least amount of time"; he picked a weekly report that also follows up on earlier recommendations).

Once a week Jimmy goes over what sold, what it cost, how long it took, the vendors and the cars that came back, and sends
an owner at most five recommendations. Each one says what to do, what it could be worth and the numbers behind it.

How he decides
* Plain arithmetic on Jimmy's own records. No AI writes the numbers or the words, so a report costs nothing and can be checked.
* Profit = sold price - Floor, the same Estimated Profit as the auction results email. It leaves out Manheim's fees and
  the $27 a day.
* "Buy more here" or "watch this buyer" needs at least MIN_CARS cars on both sides and a gap clearly bigger than the
  normal ups and downs between cars (STRONG standard errors). Smaller gaps are listed as "nothing to act on yet".
* Where records are missing he says so and recommends nothing from them.
* "Worth" is always a month, and the report says how it was worked out. The amounts overlap, so they are never added up.

Following up: an owner taps "We're doing it" or "Not now". From then on Jimmy measures the same number again every week,
only on what happened after that day, and says better, worse or about the same. "Not now" keeps it away for HIDE_DAYS.
He can't prove the change was the reason, and the report says that too. After FOLLOW_DAYS the answer is final.

Learning from it: every recommendation is kept with what it was expected to be worth, the owners' yes or no, and what the
number did afterwards (table profit_recs). Once TRACK of one kind have been measured, that kind's next estimates are scaled by
how the earlier ones turned out, and a kind the owners keep turning down goes to the bottom. The report shows the record.
Changes Jimmy may make to his own working rules are in learn.py and are a part of the same report.

Page: Reports > Profit recommendations, owners only (it shows profit). The Monday 7 AM email is on and goes to Marc alone
(Marc, Dec 25: he adds Ben and Rob later) in Settings > Auction sheet & Ask Jimmy. Nothing is written to Kintone and nobody is texted.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata
from .models import AT_VENDOR, DONE, IN_STOCK, Snapshot
from .util import local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

TITLE = "Profit recommendations"
PATH = "/dashboard/profit"
KEY_ON, KEY_TO, KEY_SENT = "setting:profitplan:on", "setting:profitplan:to", "profitplan:sent"
SEND_WEEKDAY, SEND_HOUR = 0, 7  # Monday 7 AM Eastern
LOOK_BACK = 90  # days of sales, vendor jobs and claims behind a report
MOST = 5  # recommendations in one report
MIN_CARS = 8  # fewer than this on either side: too few to judge
STRONG = 2.5  # how many standard errors apart two averages must be
MIN_GAP = 200  # dollars a car; a smaller gap isn't worth acting on
OLD = 45  # days in stock
STALE = 365  # older than this is treated as a record to check, not a car to sell
PICK = 10  # cars named in one recommendation
HIDE_DAYS = 60
MONTH = 30.0
RECON_GOAL = 1220.0
FOLLOW_DAYS = 56  # how long a "doing it" is followed before the answer is final
TRACK = 3  # measured recommendations of a kind before they change that kind's estimates
SEND_TO = ("Marc Rubino",)  # Marc, Dec 25: "Turn on the report for me only now. I will add them later" (Ben Catanese and Rob Florig)

NEW, DOING, NOT_NOW, STOPPED, FINISHED = "new", "doing", "not now", "stopped", "finished"

profit_reports = Table(
    "profit_reports", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("week", String(10), index=True),  # the Monday; the newest row of a week counts
    Column("made_by", String(200)),
    Column("data", Text),  # JSON: the report as it was sent
)

profit_recs = Table(
    "profit_recs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("key", String(200), index=True),  # what it's about, like "source:JL FREED HONDA"
    Column("title", Text),
    Column("first_week", String(10)),
    Column("last_week", String(10)),
    Column("weeks", Integer),
    Column("status", String(12), index=True),
    Column("measure", Text),  # what is counted, in words
    Column("unit", String(10)),  # "$", "days" or ""
    Column("lower", Integer),  # 1 = lower is better
    Column("value", Float),  # as last measured while it was new; the starting point once someone says "doing it"
    Column("per_unit", Float),  # dollars a month for each 1 the measure moves; blank = not worked out
    Column("decided_on", String(10)),
    Column("decided_by", String(200)),
    Column("worth", Float),  # dollars a month it was expected to be worth, before scaling by the track record
    Column("outcome", String(20)),  # Better, Worse, About the same, or blank while it's too soon
    Column("actual", Float),  # dollars a month the measure really moved (minus = worse); blank = can't be put in dollars
    Column("measured", Float),  # the measure when last checked
    Column("measured_on", String(10)),
)


# ---- what a report is worked out from -----------------------------------------------------------------
@dataclass
class SoldCar:
    stock: str
    name: str
    buyer: str
    source: str
    bought: date | None
    on: date
    days: int
    recon: float | None
    profit: float


@dataclass
class StockCar:
    stock: str
    name: str
    source: str
    bought: date | None
    days: int
    has_run: bool
    ready: bool | None  # recon all done; None = no recon steps on record, so nobody knows
    link: str = ""


@dataclass
class Job:
    vendor: str
    kind: str
    on: date
    days: int
    target: int


@dataclass
class Claim:
    on: date
    reason: str
    cost: float


@dataclass
class Facts:
    today: date
    day_cost: float
    sold: list[SoldCar] = field(default_factory=list)
    stock: list[StockCar] = field(default_factory=list)
    no_profit: int = 0  # sold, but the price or the purchase price is missing
    splits: list[tuple[date, dict[str, int]]] = field(default_factory=list)  # sold cars whose days are explained
    thin: int = 0  # sold cars whose days mostly aren't
    jobs: list[Job] = field(default_factory=list)
    held: dict[str, list[int]] = field(default_factory=dict)  # vendor -> days past target of cars there now
    claims: list[Claim] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)  # records that couldn't be read
    basis: str = ""  # where the numbers come from, when it isn't Jimmy's own records


@dataclass
class Rec:
    key: str
    title: str
    do: str
    why: list[str]
    worth: float  # dollars a month
    how: str  # how worth was worked out
    measure: str
    value: float
    unit: str = ""
    lower: bool = True
    per_unit: float | None = None
    strength: str = "Strong"  # or "Early sign"
    cars: list[dict] = field(default_factory=list)
    expected: float = 0.0  # worth before scaling by the track record


def money(x: float | None) -> str:
    if x is None:
        return "-"
    n = int(abs(x) + 0.5)
    return f"-${n:,}" if x < 0 and n else f"${n:,}"


def about(x: float) -> str:
    """A worth is an estimate, so it's rounded: $5,013 -> $5,000."""
    step = 1000 if x >= 20000 else 100 if x >= 1000 else 10
    return money(round(x / step) * step)


def _s(n: float, word: str) -> str:
    return f"{n:g} {word}{'' if n == 1 else 's'}"


def mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def _spread(xs: list[float]) -> float:
    """Squared standard error of the average."""
    m = mean(xs)
    return sum((x - m) ** 2 for x in xs) / (len(xs) - 1) / len(xs)


def clear_gap(a: list[float], b: list[float]) -> bool:
    """Are these two averages apart by more than cars normally vary?"""
    if min(len(a), len(b)) < MIN_CARS:
        return False
    gap = abs(mean(a) - mean(b))
    return gap >= MIN_GAP and gap >= STRONG * math.sqrt(_spread(a) + _spread(b))


def _name(s: str) -> str:
    """JL FREED HONDA -> JL Freed Honda; short names like ACV and VW stay as they are."""
    return " ".join(w if len(w) <= 3 or not w.isupper() else w.capitalize() for w in s.split())


# ---- the checks: each returns recommendations, or a note on why there is none ---------------------------------
def _aging(f: Facts, notes: list[str]) -> list[Rec]:
    old = sorted((c for c in f.stock if OLD < c.days <= STALE), key=lambda c: -c.days)
    if not old:
        return []
    late, fast = [c.profit for c in f.sold if c.days > OLD], [c.profit for c in f.sold if c.days <= OLD]
    pick, sure = old[:PICK], clear_gap(late, fast) and mean(late) < mean(fast)
    why = [f"{_s(len(old), 'car')} in stock {'has' if len(old) == 1 else 'have'} been here more than {OLD} days."]
    if sure:
        lost = sum(p < 0 for p in late)
        why.append(f"Cars that took more than {OLD} days to sell averaged {money(mean(late))} each, and {lost} of {len(late)} lost money. "
                   f"Cars that sold sooner averaged {money(mean(fast))}.")
        why.append("Some old cars were trouble from the start, so selling faster won't fix every one of them.")
    elif len(late) < MIN_CARS:
        why.append(f"{f"Only {_s(len(late), 'car')}" if len(late) else 'No cars'} that old sold in the last {LOOK_BACK} days, too few to say what waiting does to profit.")
    n = len(pick)
    return [Rec("aging", f"Set a sale date this week for your {n} oldest cars" if n > 1 else "Set a sale date this week for your oldest car",
                "Go through them one at a time and pick one: run it at the next sale, or sell it as it sits.",
                why, n * f.day_cost * MONTH, f"{_s(n, 'car')} x {money(f.day_cost)} a day x 30 days of waiting",
                f"cars in stock more than {OLD} days", len(old), "", True, f.day_cost * MONTH,
                "Strong" if sure else "Early sign", [{"stock": c.stock, "name": c.name, "note": _s(c.days, "day"), "link": c.link} for c in pick])]


def _finished(f: Facts, notes: list[str]) -> list[Rec]:
    got = sorted((c for c in f.stock if c.ready and not c.has_run and c.days <= STALE), key=lambda c: -c.days)
    if not got:
        return []
    n = len(got)
    return [Rec("norun", f"Put {_s(n, 'finished car')} on a sale", "Their recon is done but they have no run date. Give each one a date.",
                [f"Every sale a finished car misses costs about {money(f.day_cost * 7)}."],
                n * f.day_cost * MONTH, f"{_s(n, 'car')} x {money(f.day_cost)} a day x 30 days of waiting",
                "finished cars with no run date", n, "", True, f.day_cost * MONTH, "Strong",
                [{"stock": c.stock, "name": c.name, "note": _s(c.days, "day"), "link": c.link} for c in got[:PICK]])]


WAIT_DO = {
    "approval": "Answer estimates the same day, or raise the amount a manager can approve alone.",
    "estimate": "Ask for estimates the day the car is dropped off, and move the job if there's none in a day.",
    "parts": "Order parts at check-in, before the car goes to a vendor.",
    "driver": "Set a daily pickup time for finished cars, so they don't wait for a ride.",
    "body": "Ask the body shops for a finish date at drop-off, and send the next car to the fastest one.",
    "mech": "Ask the mechanics for a finish date at drop-off, and send the next car to the fastest one.",
    "vendor": "Ask these vendors for a finish date at drop-off.",
    "detail": "Look at the detail line: more hands before the cutoff, or send some out.",
    "final": "Do the final check the same day the last job is done.",
    "ready": "Put cars on the next sale as soon as they're ready.",
    "before": "Check cars in and assign the first step the day they arrive.",
    "idle": "Give every car its next step the day the last one is done.",
}


def _waits(f: Facts, notes: list[str]) -> list[Rec]:
    from .daysplit import LABEL
    n = len(f.splits)
    if n < MIN_CARS:
        notes.append(f"Which step holds cars up the longest: {f"only {_s(n, 'sold car')} {'has' if n == 1 else 'have'}" if n else 'no sold cars have'} enough dates on record.")
        return []
    tot: Counter = Counter()
    for _on, days in f.splits:
        tot.update({b: d for b, d in days.items() if b in WAIT_DO})
    if not tot:
        return []
    b, d = max(tot.items(), key=lambda t: t[1])
    avg, a_month = d / n, len(f.splits) * MONTH / LOOK_BACK
    if avg < 1:
        return []
    return [Rec(f"wait:{b}", f"Cut the time cars spend in \"{LABEL[b]}\"", WAIT_DO[b],
                [f"It's the biggest piece: {avg:.1f} days a car, on average, over the {n} sold cars with full dates.",
                 f"Cutting it in half takes about {avg / 2:.1f} days off every car. The goal is 12 days."],
                avg / 2 * a_month * f.day_cost, f"{avg / 2:.1f} days x {a_month:.0f} cars a month x {money(f.day_cost)} a day",
                f"days a sold car spends in \"{LABEL[b]}\"", round(avg, 2), "days", True, a_month * f.day_cost,
                "Strong" if n >= 3 * MIN_CARS else "Early sign")]


def _vendors(f: Facts, notes: list[str]) -> list[Rec]:
    by: dict[str, list[Job]] = defaultdict(list)
    for x in f.jobs:
        if (f.today - x.on).days <= LOOK_BACK:
            by[x.vendor].append(x)
    best = None
    for v, jobs in by.items():
        late = sum(max(0, x.days - x.target) for x in jobs)
        if len(jobs) >= 3 and late / len(jobs) >= 1 and (best is None or late > best[1]):
            best = (v, late, jobs)
    if best is None:
        if max((len(x) for x in by.values()), default=0) < 3:
            notes.append("Which vendors are slow: no vendor has 3 finished jobs with dates yet.")
        return []
    v, late, jobs = best
    kind = Counter(x.kind for x in jobs).most_common(1)[0][0]
    avg, tgt, per = mean([x.days for x in jobs]), mean([x.target for x in jobs]), len(jobs) * MONTH / LOOK_BACK
    others = {o: mean([x.days for x in js if x.kind == kind]) for o, js in by.items()
              if o != v and sum(x.kind == kind for x in js) >= 3}
    quick = min(others, key=others.get) if others else ""
    why = [f"{_s(len(jobs), 'job')} in {LOOK_BACK} days took {avg:.1f} days on average. The target is {tgt:.0f}."]
    if quick and others[quick] < avg - 1:
        why.append(f"{quick} averages {others[quick]:.1f} days on the same kind of work.")
    else:
        quick = ""
    held = [d for d in f.held.get(v, []) if d > 0]
    if held:
        why.append(f"{v} has {_s(len(held), 'car')} past target right now.")
    return [Rec(f"vendor:{v}", f"Get {v} back to its target, or move some work",
                f"Call and agree on finish dates. {f'Send the next few {kind.lower()} jobs to {quick}.' if quick else 'If it keeps up, try another shop.'}",
                why, late * MONTH / LOOK_BACK * f.day_cost, f"{_s(late, 'day')} past target in {LOOK_BACK} days x {money(f.day_cost)} a day, per month",
                f"days past target on a {v} job", round(late / len(jobs), 2), "days", True, per * f.day_cost,
                "Strong" if len(jobs) >= MIN_CARS else "Early sign")]


def _bought_rate(f: Facts, source: str, since: date) -> float:
    n = sum(1 for c in [*f.sold, *f.stock] if c.source == source and c.bought and c.bought >= since)
    return round(n * MONTH / max((f.today - since).days, 1), 1)


def _groups(f: Facts, by: str) -> dict[str, list[SoldCar]]:
    out: dict[str, list[SoldCar]] = defaultdict(list)
    for c in f.sold:
        if getattr(c, by):
            out[getattr(c, by)].append(c)
    return out


def _sources(f: Facts, notes: list[str]) -> list[Rec]:
    out, close, few = [], [], 0
    for src, cars in sorted(_groups(f, "source").items(), key=lambda t: -len(t[1])):
        if len(cars) < MIN_CARS:
            few += 1
            continue
        a, b = [c.profit for c in cars], [c.profit for c in f.sold if c.source != src]
        if not clear_gap(a, b):
            close.append(f"{_name(src)} ({money(mean(a))} a car)")
            continue
        gap, who = mean(a) - mean(b), _name(src)
        why = [f"{len(a)} cars from {who} averaged {money(mean(a))} profit and {mean([c.days for c in cars]):.0f} days. "
               f"Everything else averaged {money(mean(b))} and {mean([c.days for c in f.sold if c.source != src]):.0f} days."]
        rate = _bought_rate(f, src, f.today - timedelta(days=LOOK_BACK))
        if gap > 0:
            out.append(Rec(f"source:{src}", f"Buy more from {who}", "Try for one more car a week from there in place of an average one.",
                           why, gap * MONTH / 7, f"{money(gap)} more a car x one extra car a week", f"cars bought from {who} a month",
                           rate, "", False, gap))
        elif mean(a) < 0:
            out.append(Rec(f"source:{src}", f"Bid lower at {who}, or skip it", f"To match your other cars, pay about {about(-gap)} less a car there. "
                           f"{about(-mean(a))[:1].upper()}{about(-mean(a))[1:]} less only breaks even.",
                           why, -gap * len(a) * MONTH / LOOK_BACK, f"{money(-gap)} less a car x {len(a) * MONTH / LOOK_BACK:.0f} cars a month",
                           f"cars bought from {who} a month", rate, "", True, -gap))
    if close:
        notes.append(f"Where you buy: no clear difference yet at {', '.join(close[:4])}.")
    if few:
        notes.append(f"{_s(few, 'other place')} sold fewer than {MIN_CARS} of our cars each, too few to judge.")
    return out


def _buyers(f: Facts, notes: list[str]) -> list[Rec]:
    out, close = [], []
    for who, cars in _groups(f, "buyer").items():
        if len(cars) < MIN_CARS:
            continue
        a, b = [c.profit for c in cars], [c.profit for c in f.sold if c.buyer != who]
        if clear_gap(a, b) and mean(a) < mean(b):
            gap = mean(b) - mean(a)
            out.append(Rec(f"buyer:{who}", f"Go over {who}'s recent buys together",
                           "Look at the ones that lost money: what was paid, what repairs came up, how long they sat.",
                           [f"{len(a)} cars averaged {money(mean(a))} profit. Everyone else's averaged {money(mean(b))}.",
                            "Buyers don't get the same kinds of cars, so take this as a question to ask."],
                           gap * len(a) * MONTH / LOOK_BACK, f"{money(gap)} a car x {len(a) * MONTH / LOOK_BACK:.0f} cars a month",
                           f"profit a car on {who}'s buys", round(mean(a)), "$", False, len(a) * MONTH / LOOK_BACK))
        else:
            close.append(f"{who} {money(mean(a))}")
    if len(close) > 1:
        notes.append(f"Buyers: the difference is no bigger than normal ups and downs ({', '.join(sorted(close))} a car).")
    return out


def _recon(f: Facts, notes: list[str]) -> list[Rec]:
    known = [c for c in f.sold if c.recon is not None]
    hi, lo = [c for c in known if c.recon > RECON_GOAL], [c for c in known if c.recon <= RECON_GOAL]
    a, b = [c.profit for c in hi], [c.profit for c in lo]
    if not clear_gap(a, b) or mean(a) > mean(b):
        return []
    over = mean([c.recon - RECON_GOAL for c in hi])
    per = len(hi) * MONTH / LOOK_BACK
    return [Rec("recon", f"Stop and decide when repairs reach {money(RECON_GOAL)}",
                "Before approving more, compare finishing the car with selling it as it sits.",
                [f"{len(hi)} sold cars went over {money(RECON_GOAL)} in recon and averaged {money(mean(a))} profit. The other {len(lo)} averaged {money(mean(b))}."],
                over * per, f"{money(over)} over the goal a car x {per:.0f} cars a month", "recon spent on a sold car",
                round(mean([c.recon for c in known])), "$", True, len(known) * MONTH / LOOK_BACK)]


def _comebacks(f: Facts, notes: list[str]) -> list[Rec]:
    got = [c for c in f.claims if 0 <= (f.today - c.on).days <= LOOK_BACK]
    if len(got) < 5:
        return []
    by: dict[str, list[Claim]] = defaultdict(list)
    for c in got:
        by[c.reason or "Not recorded"].append(c)
    known = {k: v for k, v in by.items() if k not in ("Not recorded", "Other")}
    if not known:
        notes.append(f"Why cars come back: none of the last {len(got)} claims has a reason on record.")
        return []
    why_, cs = max(known.items(), key=lambda t: (sum(c.cost for c in t[1]), len(t[1])))
    cost, rate = sum(c.cost for c in cs), len(cs) * MONTH / LOOK_BACK
    if len(cs) < 3 or not cost:
        return []
    low = why_.lower()
    return [Rec(f"claims:{why_}", f"Catch {low} problems before the sale",
                "Test drive and scan every car at the final check, and announce what isn't fixed." if low in ("mechanical", "engine", "transmission")
                else f"Add {low} to what the final check looks for, and announce what isn't fixed.",
                [f"Buyers made {len(got)} claims on our sales in {LOOK_BACK} days. {len(cs)} were {low}, and those cost {money(cost)} on record."],
                cost * MONTH / LOOK_BACK / 2, f"half of the {money(cost * MONTH / LOOK_BACK)} a month these cost", f"{low} claims a month",
                round(rate, 1), "", True, cost / len(cs), "Strong" if len(cs) >= MIN_CARS else "Early sign")]


CHECKS = (_aging, _finished, _waits, _vendors, _sources, _buyers, _recon, _comebacks)


def recommend(f: Facts) -> tuple[list[Rec], list[str]]:
    """Every recommendation the records support, most valuable first, and the notes on what they don't."""
    notes: list[str] = []
    out = [r for check in CHECKS for r in check(f, notes)]
    return sorted(out, key=lambda r: (r.strength != "Strong", -r.worth)), notes


def missing(f: Facts) -> list[str]:
    """What the records can't show yet, in plain words."""
    out = []
    norun = sum(not c.has_run for c in f.stock if c.days <= STALE)
    if norun:
        out.append(f"{_s(norun, 'car')} in stock {'has' if norun == 1 else 'have'} no run date.")
    unknown = sum(c.ready is None for c in f.stock if c.days <= STALE)
    if unknown:
        out.append(f"{_s(unknown, 'car')} {'has' if unknown == 1 else 'have'} no recon steps, so Jimmy can't tell what they're waiting on.")
    if f.no_profit:
        out.append(f"{_s(f.no_profit, 'sold car')} left out: no sold price, purchase price or purchase date.")
    if f.thin:
        out.append(f"{_s(f.thin, 'sold car')} left out of the step times: more than half of the days aren't on record.")
    stale = sum(c.days > STALE for c in f.stock)
    if stale:
        out.append(f"{_s(stale, 'car')} left out: in stock over a year on paper. Check that they're still here.")
    out += [f"Couldn't read {x} this time." for x in f.failed]
    return out


# ---- did it work? ---------------------------------------------------------------------------------------
def remeasure(f: Facts, key: str, since: date) -> tuple[float | None, str]:
    """The same number, counted only on what happened since that day. (None, why) when it's too soon."""
    kind, _, what = key.partition(":")
    days = (f.today - since).days
    if kind in ("aging", "norun"):
        if days < 7:
            return None, "Too soon: it was only just started."
        if kind == "aging":
            return sum(OLD < c.days <= STALE for c in f.stock), ""
        return sum(bool(c.ready) and not c.has_run and c.days <= STALE for c in f.stock), ""
    if kind in ("source", "claims"):
        if days < 28:
            return None, f"Too soon: Jimmy needs 4 weeks and has {_s(days // 7, 'week')}."
        if kind == "source":
            return _bought_rate(f, what, since), ""
        return round(sum(c.on >= since and c.reason == what for c in f.claims) * MONTH / days, 1), ""
    if kind == "vendor":
        xs, need, word = [max(0, x.days - x.target) for x in f.jobs if x.vendor == what and x.on >= since], 3, "finished job"
    elif kind == "wait":
        xs, need, word = [d.get(what, 0) for on, d in f.splits if on >= since], MIN_CARS, "sold car"
    elif kind == "buyer":
        xs, need, word = [c.profit for c in f.sold if c.buyer == what and c.bought and c.bought >= since], MIN_CARS, "car bought and sold"
    elif kind == "recon":
        xs, need, word = [c.recon for c in f.sold if c.recon is not None and c.on >= since], MIN_CARS, "sold car"
    else:
        return None, "Jimmy no longer checks this one."
    if len(xs) < need:
        plural = word.replace("car bought", "cars bought") if len(xs) != 1 and "bought" in word else word + ("" if len(xs) == 1 or "bought" in word else "s")
        return None, f"Too soon: Jimmy needs {need} and has {len(xs)} {plural} since then."
    return round(mean(xs), 2), ""


def show(x: float, unit: str) -> str:
    return money(x) if unit == "$" else f"{x:.1f} days" if unit == "days" else f"{x:g}"


def follow(f: Facts, r: dict) -> dict:
    """One "We're doing it" recommendation, measured again."""
    since = date.fromisoformat(r["decided_on"])
    now, why = remeasure(f, r["key"], since)
    out = {"id": r["id"], "title": r["title"], "since": r["decided_on"], "by": r["decided_by"], "measure": r["measure"],
           "before": show(r["value"], r["unit"])}
    if now is None:
        return {**out, "verdict": "Too soon", "text": why, "actual": None, "now": None}
    gain = (r["value"] - now) if r["lower"] else (now - r["value"])
    share = abs(gain) / abs(r["value"]) if r["value"] else float(bool(gain))
    verdict = "About the same" if share < 0.1 else "Better" if gain > 0 else "Worse"
    text = f"{r['measure'][:1].upper()}{r['measure'][1:]}: {out['before']} then, {show(now, r['unit'])} now."
    if verdict != "About the same" and r["per_unit"]:
        text += f" That's about {about(abs(gain) * r['per_unit'])} a month {'better' if gain > 0 else 'worse'}."
    if r["key"].startswith("source:"):
        p = [c.profit for c in f.sold if c.source == r["key"][7:] and c.bought and c.bought >= since]
        if len(p) >= 5:
            text += f" The {len(p)} bought and sold since then averaged {money(mean(p))} profit."
    if r["worth"] and r["per_unit"]:
        text += f" He expected about {about(r['worth'])} a month."
    done = (f.today - since).days >= FOLLOW_DAYS
    return {**out, "verdict": verdict, "text": text, "now": now, "final": done,
            "actual": round(gain * r["per_unit"], 2) if r["per_unit"] else None}


def kind_of(key: str) -> str:
    return key.partition(":")[0]


def track(rows: list[dict]) -> dict:
    """What the owners said and how it turned out, over every recommendation ever made."""
    judged = [r for r in rows if r["outcome"]]
    scale: dict[str, float] = {}
    for k in {kind_of(r["key"]) for r in judged}:
        xs = [r for r in judged if kind_of(r["key"]) == k and r["actual"] is not None and r["worth"]]
        if len(xs) >= TRACK:  # what they really brought in, out of what he expected; one odd month can't zero it out
            scale[k] = round(min(max(sum(r["actual"] for r in xs) / sum(r["worth"] for r in xs), 0.25), 1.25), 2)
    turned_down = [k for k in {kind_of(r["key"]) for r in rows} if sum(kind_of(r["key"]) == k and r["status"] == NOT_NOW for r in rows) >= TRACK
                   and not any(kind_of(r["key"]) == k and r["status"] in (DOING, FINISHED) for r in rows)]
    return {"made": len(rows), "yes": sum(r["status"] in (DOING, FINISHED) for r in rows), "no": sum(r["status"] == NOT_NOW for r in rows),
            "better": sum(r["outcome"] == "Better" for r in judged), "same": sum(r["outcome"] == "About the same" for r in judged),
            "worse": sum(r["outcome"] == "Worse" for r in judged), "scale": scale, "turned_down": sorted(turned_down)}


# ---- reading Jimmy's records ------------------------------------------------------------------------------
def gather(j: "Jimmy", snap: Snapshot) -> Facts:
    from . import carpage, owner
    f = Facts(j.today(), owner.day_cost(j))
    since = f.today - timedelta(days=LOOK_BACK)

    def part(what: str, fn: Any) -> None:
        try:
            fn()
        except Exception as e:  # noqa: BLE001  (one unreadable record type never stops the report; it says so)
            f.failed.append(what)
            j.db.log("profitplan_part_failed", part=what, error=repr(e)[:300])

    def stock() -> None:
        for c in snap.cars:
            if (c.status or IN_STOCK).strip().upper() != IN_STOCK or not c.purchase_date or c.purchase_date > f.today:
                continue
            f.stock.append(StockCar(c.stock, _car(c), (c.source or "").strip().upper(), c.purchase_date, (f.today - c.purchase_date).days,
                                    bool(c.target_sale and c.target_sale >= f.today), not c.open_steps() if c.steps else None,
                                    "/dashboard" + carpage.path(j.cfg, c)))

    def sold() -> None:
        from . import auctionresults, auctionsheet, costreview
        cars = [c for c in auctionresults._store(j).sold_since(since) if c.sold_date and since <= c.sold_date <= f.today]
        codes, by = auctionsheet.field_codes(j, snap), auctionresults._label_codes(j, snap)
        open_ = [replace(c, status=IN_STOCK) for c in cars]  # the Cost review only reads Kintone's cost boxes on open cars
        figs = costreview.figures(j, replace(snap, cars=open_), open_, codes)
        for c in cars:
            fig = figs[c.id]
            price = auctionsheet._num((c.details or {}).get(by["sold"])) if by["sold"] else None
            if not price or fig.floor is None or not c.purchase_date or c.purchase_date > c.sold_date:
                f.no_profit += 1
                continue
            f.sold.append(SoldCar(c.stock, _car(c), (c.buyer or "").strip(), (c.source or "").strip().upper(), c.purchase_date, c.sold_date,
                                  (c.sold_date - c.purchase_date).days, fig.cost, round(price - fig.floor, 2)))

    def waits() -> None:
        from . import daysplit
        for s in daysplit.sold_splits(j, snap, daysplit.sources(j, snap), LOOK_BACK):
            if s.thin or not s.total:
                f.thin += 1
            else:
                f.splits.append((s.end, dict(s.days)))

    def vendors() -> None:
        from . import scorecard
        people = {v.name: v for v in snap.vendors if v.contact_status != "Inactive"}
        live = {c.id for c in snap.cars if c.status == IN_STOCK}
        for s in scorecard.history(j.db, snap):
            v = people.get(s.vendor)
            if v is None or not s.drop_off:
                continue
            target = scorecard.target_days(j.cfg, v, s.type)
            if s.status == DONE and s.completed and since <= s.completed <= f.today:
                f.jobs.append(Job(v.name, scorecard.group_name(s.type), s.completed, max(0, (s.completed - s.drop_off).days), target))
            elif s.status == AT_VENDOR and s.car_id in live:
                f.held.setdefault(v.name, []).append((f.today - s.drop_off).days - target)

    def claims() -> None:
        from . import salearb
        for r in salearb.rows(j):
            on = salearb._d(r["arb_on"] or r["sale_on"])
            if on and r["outcome"] not in (salearb.DENIED, salearb.DROPPED):
                cost = salearb.impact(j, r, snap.car(r["car_id"] or ""))["total"]
                f.claims.append(Claim(on, re.split(r"[,;/]", r["reason_type"] or "")[0].strip(), cost))

    for what, fn in (("the cars in stock", stock), ("the sold cars", sold), ("the step times", waits), ("the vendor jobs", vendors),
                     ("the sale arbitrations", claims)):
        part(what, fn)
    return f


def _car(c: Any) -> str:
    return " ".join(x for x in (c.year, c.make, c.model) if x)


# ---- the report -------------------------------------------------------------------------------------------
def week_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def results(f: Facts) -> list[dict]:
    """The scoreboard: the last 30 days beside the 30 before."""
    a = [c for c in f.sold if (f.today - c.on).days < 30]
    b = [c for c in f.sold if 30 <= (f.today - c.on).days < 60]
    if not a:
        return []
    lost = [c.profit for c in a if c.profit < 0]
    was = (lambda x: x if len(b) >= MIN_CARS else "")
    return [{"label": "Cars sold", "now": str(len(a)), "was": was(str(len(b)))},
            {"label": "Profit a car", "now": money(mean([c.profit for c in a])), "was": was(money(mean([c.profit for c in b])) if b else "")},
            {"label": "Days to sell", "now": f"{mean([c.days for c in a]):.0f}", "was": was(f"{mean([c.days for c in b]):.0f}" if b else "")},
            {"label": "Sold at a loss", "now": f"{len(lost)} cars, {money(sum(lost))}" if lost else "None", "was": ""}]


def compose(f: Facts, rows: list[dict] | None = None, learning: dict | None = None) -> dict:
    """The whole report as plain data. rows = every profit_recs row, oldest first; learning = learn.study()."""
    latest = {r["key"]: r for r in rows or []}
    record = track(rows or [])
    recs, notes = recommend(f)
    for r in recs:
        r.expected = r.worth
        s = record["scale"].get(kind_of(r.key), 1.0)
        if abs(s - 1) >= 0.05:
            r.worth *= s
            r.how += f", then x {s:.0%} because that's how earlier ones like this turned out"
    recs.sort(key=lambda r: (kind_of(r.key) in record["turned_down"], r.strength != "Strong", -r.worth))
    keep = []
    for r in recs:
        old = latest.get(r.key)
        if old and (old["status"] == DOING or (old["status"] == NOT_NOW and
                                              (f.today - date.fromisoformat(old["decided_on"])).days < HIDE_DAYS)):
            continue
        keep.append(r)
    return {"week": week_of(f.today).isoformat(), "made": f.today.isoformat(), "basis": f.basis, "results": results(f),
            "recs": [asdict(r) for r in keep[:MOST]], "more": len(keep) - len(keep[:MOST]),
            "following": [follow(f, r) for r in latest.values() if r["status"] == DOING], "notes": notes, "missing": missing(f),
            "track": record, "learning": learning}


def saved_recs(j: "Jimmy") -> list[dict]:
    """Everything Jimmy ever recommended, oldest first. The newest row of a key is the one in play."""
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(select(profit_recs).order_by(profit_recs.c.id))]


def make(j: "Jimmy", by: str = "Jimmy") -> dict:
    """Work out this week's report and keep it."""
    from . import learn
    snap = j.k.snapshot()
    f, rows = gather(j, snap), saved_recs(j)
    try:
        learning = learn.study(j, snap)
    except Exception as e:  # noqa: BLE001  (the recommendations still go out)
        learning = None
        j.db.log("learn_failed", error=repr(e)[:300])
    had = {r["key"]: r for r in rows}
    data = compose(f, rows, learning)
    with j.db.engine.begin() as c:
        for x in data["following"]:  # what really happened, beside what was expected
            if x["now"] is not None:
                c.execute(update(profit_recs).where(profit_recs.c.id == x["id"]).values(
                    outcome=x["verdict"], actual=x["actual"], measured=x["now"], measured_on=f.today.isoformat(),
                    **({"status": FINISHED} if x["final"] else {})))
        for r in data["recs"]:
            old = had.get(r["key"])
            vals = {"title": r["title"], "last_week": data["week"], "measure": r["measure"], "unit": r["unit"], "lower": int(r["lower"]),
                    "value": r["value"], "per_unit": r["per_unit"], "worth": r["expected"]}
            if old and old["status"] == NEW:
                n = old["weeks"] + (old["last_week"] != data["week"])
                c.execute(update(profit_recs).where(profit_recs.c.id == old["id"]).values(**vals, weeks=n))
                r["id"], r["weeks"] = old["id"], n
            else:
                got = c.execute(insert(profit_recs).values(key=r["key"], first_week=data["week"], weeks=1, status=NEW, **vals))
                r["id"], r["weeks"] = got.inserted_primary_key[0], 1
        c.execute(insert(profit_reports).values(ts=j.now(), week=data["week"], made_by=by, data=json.dumps(data)))
    j.db.log("profitplan_made", person=by, actor=by, week=data["week"], recs=[r["key"] for r in data["recs"]],
             following=[[x["title"], x["verdict"]] for x in data["following"]], failed=f.failed)
    return data


def weeks(j: "Jimmy") -> list[str]:
    with j.db.engine.begin() as c:
        return sorted({r.week for r in c.execute(select(profit_reports.c.week))}, reverse=True)


def load(j: "Jimmy", week: str = "") -> dict | None:
    q = select(profit_reports.c.data).order_by(profit_reports.c.id.desc()).limit(1)
    with j.db.engine.begin() as c:
        r = c.execute(q.where(profit_reports.c.week == week) if week else q).first()
    return json.loads(r.data) if r else None


def decide(j: "Jimmy", rid: int, status: str, by: str) -> str:
    with j.db.engine.begin() as c:
        r = c.execute(select(profit_recs).where(profit_recs.c.id == rid)).first()
        if r is None or status not in (DOING, NOT_NOW, STOPPED, NEW):
            return "That recommendation isn't there any more."
        c.execute(update(profit_recs).where(profit_recs.c.id == rid).values(status=status, decided_on=j.today().isoformat(), decided_by=by))
    j.db.log("profitplan_decided", person=by, actor=by, key=r.key, status=status, value=r.value)
    return {DOING: "Got it. Jimmy will measure it again every week and tell you if it's working.",
            NOT_NOW: f"Got it. Jimmy won't bring it up for {HIDE_DAYS} days.",
            STOPPED: "Jimmy stopped following it.", NEW: "It's back on the list."}[status]


# ---- how it looks: the same report in the email and on the page -----------------------------------------------
COLOR = {"Better": "#1b5e20", "Worse": "#c62828"}
BOX = "border:1px solid #ddd;border-radius:8px;padding:14px 16px;margin:0 0 12px;background:#fff"


def _bullets(xs: list[str]) -> str:
    return "<ul style='margin:6px 0 0;padding-left:20px'>" + "".join(f"<li style='margin:3px 0'>{escape(x)}</li>" for x in xs) + "</ul>"


def _head(text: str) -> str:
    return f"<h3 style='margin:20px 0 8px;font-size:17px'>{escape(text)}</h3>"


def html(data: dict, status: dict[int, dict] | None = None) -> str:
    """Inline styles only, so email apps show it the same way. status (the page) adds the buttons."""
    out = []
    if data["basis"]:
        out.append(f"<p style='background:#fff4e5;border-radius:8px;padding:10px 12px'>{escape(data['basis'])}</p>")
    if data["results"]:
        cells = "".join(f"<td style='padding:6px 18px 6px 0;vertical-align:top'><span style='color:#555;font-size:13px'>{escape(x['label'])}</span><br>"
                        f"<b style='font-size:18px'>{escape(x['now'])}</b>"
                        + (f"<br><span style='color:#555;font-size:12px'>{escape(x['was'])} the 30 days before</span>" if x["was"] else "") + "</td>"
                        for x in data["results"])
        out.append(_head("The last 30 days") + f"<table style='border-collapse:collapse;font-size:14px'><tr>{cells}</tr></table>")
    if data["following"]:
        out.append(_head("Is it working?"))
        for x in data["following"]:
            btn = _buttons(x["id"], [(STOPPED, "Stop following")]) if status is not None and \
                (status.get(x["id"]) or {}).get("status") == DOING else ""
            out.append(f"<div style='{BOX}'><b style='color:{COLOR.get(x['verdict'], '#333')}'>{escape(x['verdict'])}</b> · <b>{escape(x['title'])}</b>"
                       f"<div style='margin-top:4px'>{escape(x['text'])}</div>"
                       f"<div style='color:#555;font-size:13px;margin-top:4px'>Doing it since {_day(x['since'])} ({escape(x['by'] or '')})."
                       f"{' This is the final answer; Jimmy stops following it now.' if x.get('final') else ''}</div>{btn}</div>")
        out.append("<p style='color:#555;font-size:13px'>Jimmy can see that a number moved, not why. A busy week or different cars can move it too.</p>")
    out.append(_head("What to do next"))
    if not data["recs"]:
        out.append("<p>Nothing new stands out clearly enough this week to recommend.</p>")
    for i, r in enumerate(data["recs"], 1):
        again = f" · {_nth(r['weeks'])} week on the list" if r.get("weeks", 1) > 1 else ""
        cars = ""
        if r["cars"]:
            def stock(c: dict) -> str:
                return f"<a href='{escape(c['link'], quote=True)}'>{escape(c['stock'])}</a>" if status is not None and c["link"] else f"<b>{escape(c['stock'])}</b>"
            cars = ("<table style='border-collapse:collapse;font-size:13px;margin-top:8px'>" + "".join(
                f"<tr><td style='padding:2px 14px 2px 0'>{stock(c)}</td><td style='padding:2px 14px 2px 0'>{escape(c['name'])}</td>"
                f"<td style='padding:2px 0;text-align:right'>{escape(c['note'])}</td></tr>" for c in r["cars"]) + "</table>")
        act = ""
        if status is not None and r.get("id"):
            st = (status.get(r["id"]) or {}).get("status", NEW)
            act = (_buttons(r["id"], [(DOING, "We're doing it"), (NOT_NOW, "Not now")]) if st == NEW else
                   f"<p style='margin:10px 0 0'><b>{'You are doing this one' if st == DOING else 'Not now' if st == NOT_NOW else 'Stopped'}.</b></p>"
                   + _buttons(r["id"], [(NEW, "Undo")]))
        out.append(f"<div style='{BOX}'><div style='font-size:16px'><b>{i}. {escape(r['title'])}</b></div>"
                   f"<div style='margin-top:6px'>{escape(r['do'])}</div>"
                   f"<div style='margin-top:8px'><b>Worth about {about(r['worth'])} a month</b> "
                   f"<span style='color:#555;font-size:13px'>({escape(r['how'])}) · {escape(r['strength'])}{again}</span></div>"
                   f"{_bullets(r['why'])}{cars}{act}</div>")
    if data["recs"]:
        out.append("<p style='color:#555;font-size:13px'>These overlap, so don't add the amounts together. \"Early sign\" means there isn't much "
                   "on record yet.</p>")
    if data["more"] > 0:
        out.append(f"<p>{_s(data['more'], 'smaller one')} left out this week.</p>")
    if data.get("learning"):
        from . import learn
        out.append(_head("What Jimmy changed in his own rules" if data["learning"]["on"] else "What Jimmy would change in his own rules")
                   + learn.html(data["learning"], status is not None, BOX, PATH))
    t = data.get("track") or {}
    if t.get("yes") or t.get("no"):
        out.append(_head("His track record") + f"<p>{_s(t['made'], 'recommendation')} so far. You said yes to {t['yes']} and not now to {t['no']}. "
                   f"Of the ones measured: {t['better']} better, {t['same']} about the same, {t['worse']} worse.</p>")
    if data["notes"]:
        out.append(_head("Checked, but nothing to act on yet") + _bullets(data["notes"]))
    if data["missing"]:
        out.append(_head("What Jimmy can't see yet") + _bullets(data["missing"]))
    out.append(f"<p style='color:#555;font-size:13px;margin-top:16px'>Profit is sold price minus Floor. It doesn't take out auction fees or the daily "
               f"cost of holding a car. Sales, vendor jobs and claims are from the last {LOOK_BACK} days.</p>")
    return "".join(out)


def _nth(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _day(s: str) -> str:
    d = date.fromisoformat(s)
    return f"{d:%b} {d.day}"


def _buttons(rid: int, which: list[tuple[str, str]]) -> str:
    return (f"<form method=post action='{PATH}' style='margin:10px 0 0'><input type=hidden name=id value='{rid}'>"
            + " ".join(f"<button name=action value='{escape(a)}'>{escape(lbl)}</button>" for a, lbl in which) + "</form>")


def email(j: "Jimmy", data: dict) -> tuple[str, str, str]:
    """(subject, text, html)"""
    base = (j.cfg.public_base_url or "").rstrip("/")
    link = base + PATH if base and "localhost" not in base else ""
    n = len(data["recs"])
    subject = f"More profit, less time: {_s(n, 'recommendation')} for the week of {_day(data['week'])}"
    lines = [f"{i}. {r['title']}. {r['do']} Worth about {about(r['worth'])} a month." for i, r in enumerate(data["recs"], 1)]
    lines += [f"{x['verdict']}: {x['title']}. {x['text']}" for x in data["following"]]
    text = f"{subject}\n\n" + "\n\n".join(lines) + (f"\n\nAnswer them here: {link}" if link else "") + "\n\nJimmy\nGlenside Auto Sales · Since 1949!"
    top = (f"<p>Open <a href='{escape(link)}'>{TITLE}</a> to tell Jimmy which ones you're doing. He'll check on those every week.</p>" if link else "")
    return subject, text, (f"<div style='font-family:Arial,sans-serif;font-size:14px;max-width:720px;color:#1d1d1f'>{top}{html(data)}"
                           "<p style='color:#555'>Jimmy<br>Glenside Auto Sales · Since 1949!</p></div>")


# ---- sending ---------------------------------------------------------------------------------------------
def is_on(j: "Jimmy") -> bool:
    return j.db.get(KEY_ON) != "0"  # on unless an owner turned it off


def _default_to(j: "Jimmy", snap: Snapshot | None = None) -> tuple[list[str], list[str]]:
    """(emails of the SEND_TO people, the names with no email on People). Never every Owner: others hold that role."""
    team = [p for p in (snap or j.k.snapshot()).team if p.contact_status != "Inactive"]
    emails, none = [], []
    for name in SEND_TO:
        p = next((p for p in team if p.name.strip().lower() == name.lower()), None)
        if p is not None and p.email:
            emails.append(p.email.strip().lower())
        else:
            none.append(name)
    return emails, none


def recipients(j: "Jimmy", snap: Snapshot | None = None) -> list[str]:
    saved = j.db.get(KEY_TO)
    return _default_to(j, snap)[0] if saved is None else [e for e in re.split(r"[,;\s]+", saved) if e]


def send(j: "Jimmy", data: dict, to: list[str], by: str = "Jimmy") -> int:
    from . import auctionsheet
    if j.cfg.read_only and not auctionsheet.read_only_ok(j):
        j.db.log("profitplan_skipped", week=data["week"], reason="read-only mode")
        return 0
    subject, text, body = email(j, data)
    ob, n = auctionsheet._outbox(j), 0
    for e in to:
        try:
            n += bool(ob.send(person=e, channel="email", to=e, body=text, subject=subject, kind="profit_plan", count_toward_cap=False, html=body))
        except Exception as x:  # noqa: BLE001
            j.db.log("profitplan_send_failed", to=e, error=repr(x)[:300])
    j.db.log("profitplan_sent", person=by, actor=by, week=data["week"], to=to, sent=n)
    return n


def tick(j: "Jimmy") -> int:
    """The 15-minute reports cron. Monday from 7 AM; Tuesday only if Monday's never went out."""
    now = local(j.cfg, j.now())
    week = week_of(now.date()).isoformat()
    if not is_on(j) or now.weekday() not in (SEND_WEEKDAY, SEND_WEEKDAY + 1) or now.hour < SEND_HOUR or (j.db.get(KEY_SENT) or "") >= week:
        return 0
    to = recipients(j)
    if not to:
        return 0
    was = j.db.get(KEY_SENT) or ""
    j.db.put(KEY_SENT, week)  # before sending, so an overlapping run can't send it twice
    try:
        n = send(j, make(j), to)
    except Exception:
        j.db.put(KEY_SENT, was)
        raise
    if not n:
        j.db.put(KEY_SENT, was)
    return n


# ---- the page and its settings -----------------------------------------------------------------------------
def page_body(j: "Jimmy", data: dict | None) -> str:
    state = (f"Jimmy emails this every Monday at 7 AM to {', '.join(recipients(j)) or 'nobody yet'}." if is_on(j) else "The Monday email is off.")
    top = (f"<div class=card><p style='margin-top:0'>{escape(state)} <a href='/dashboard/settings/reports#profit'>Settings</a></p>"
           f"<form method=post action='{PATH}'><button name=action value=make>Work it out again now</button> "
           + ("<button name=action value=send_me>Email this to me</button>" if data else "") + "</form></div>")
    if data is None:
        return top + "<p>No report yet. Tap the button above to make the first one.</p>"
    old = [w for w in weeks(j) if w != data["week"]][:12]
    past = ("<p>Earlier weeks: " + " · ".join(f"<a href='{PATH}?week={w}'>{_day(w)}</a>" for w in old) + "</p>") if old else ""
    return (top + f"<p><b>Week of {_day(data['week'])}</b>, worked out {_day(data['made'])}</p>"
            + html(data, {r["id"]: r for r in saved_recs(j)}) + past)


def settings_card(j: "Jimmy", snap: Snapshot) -> str:
    from . import learn
    none = _default_to(j, snap)[1] if j.db.get(KEY_TO) is None else []
    return (f"<div class=card id=profit><h3 style='margin-top:0'>{TITLE}</h3>"
            f"<p class=muted>Every Monday at 7 AM: up to {MOST} things that would make more profit or save time, with the numbers, and whether "
            f"the ones you said yes to are working. It shows profit. <a href='{PATH}'>See the latest</a>.</p>"
            f"<form method=post action='{PATH}'><label><input type=checkbox name=on value=1{' checked' if is_on(j) else ''}> "
            "Send it every Monday</label><p><b>Send to</b> (to add someone, put a comma and their email address) "
            f"<input name=to style='width:100%' value='{escape(', '.join(recipients(j, snap)), quote=True)}'></p>"
            + (f"<p class=late>No email address on People for {escape(', '.join(none))}.</p>" if none else "") + learn.settings_html(j, snap) +
            "<button name=action value=settings>Save</button></form></div>")


def act(j: "Jimmy", form: dict[str, str], name: str, address: str) -> str:
    from . import learn
    from .auctionsheet import EMAIL_RE
    a = form.get("action", "")
    if a == "settings":
        on = form.get("on") == "1"
        to = [e.lower() for e in re.split(r"[,;\s]+", form.get("to", "")) if e]
        bad = [e for e in to if not EMAIL_RE.match(e)]
        if bad:
            return f"Not saved: {', '.join(bad)} doesn't look like an email address."
        if j.db.get(KEY_TO) is not None or set(to) != set(recipients(j)):  # untouched: it keeps following People
            j.db.put(KEY_TO, ", ".join(dict.fromkeys(to)))
        learn.switch(j, form.get("learn") == "1", name)
        j.db.put(KEY_ON, "1" if on else "0")
        j.db.log("profitplan_settings", person=name, actor=name, on=on, to=to)
        return f"Saved. The Monday recommendations {'go to ' + (', '.join(to) or 'nobody') if on else 'are off'}."
    if a == "make":
        make(j, name)
        return "Done. This is worked out from today's records."
    if a == "send_me":
        data = load(j)
        if not address or data is None:
            return "There's no email address for you on the Team tab." if data else "Make a report first."
        return f"Sent to {address}." if send(j, data, [address], name) else "Not sent. See the History log."
    if a == "undo_rule" and form.get("id", "").isdigit():
        return learn.undo(j, int(form["id"]), name)
    return decide(j, int(form["id"]), a, name) if form.get("id", "").isdigit() else ""


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Reports > Profit recommendations (Owners only)."""
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt, page

    @app.get(PATH, response_class=HTMLResponse)
    def pp_get(req: Request, week: str = "", msg: str = "") -> str:
        _snap, u = need(req, owner=True)
        flash = f"<p class=flash>{escape(msg)}</p>" if msg else ""
        return adapt(j, page(TITLE, "Glenside Auto Sales · the most profit in the least time", flash + page_body(j, load(j, week))), u, "/profit")

    @app.post(PATH)
    async def pp_post(req: Request) -> Response:
        _snap, u = need(req, owner=True)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "profit", form, req)
        msg = act(j, form, u.name, u.email or u.person.email)
        return go("/dashboard/settings/reports" if form.get("action") == "settings" else PATH, msg)
