"""How long estimates wait on an approver, in working hours (Marc, Dec 13).

Working hours are Jimmy's texting hours (Config: 8 AM to 5 PM Mon-Wed, 6 PM
Thu, 3 PM Fri, ET, no weekends), so an estimate sent at 4:30 PM Friday and
answered at 8:30 AM Monday waited 1 hour, not 64.

Two clocks per estimate (both on the estimates table):

  * ready_ts: first put up for approval. Never reset. The car's total
    approval wait ("where the days go") runs from here to the decision.
  * shown_ts: when the current approver first got it (their approval round
    text, or the text itself when rounds are off). The 2-hour nudge and the
    4-hour escalation count from here, so the 10 AM / 1 PM / end-of-day
    rounds no longer restart the clock.

Each time an estimate leaves an approver (answered, or escalated because
they didn't answer) one "approval_wait" event is logged with the working
hours it sat with them. The dashboard's per-approver numbers come from those.

Reusable pieces for other reports:
  working_hours(cfg, start, end)   hours inside working hours
  step_wait_hours(j, step_id)      total approval wait on one recon step
  car_wait_hours(j, car_id)        same, all steps on a car
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from .util import business_hours_between

if TYPE_CHECKING:
    from .config import Config
    from .engine import Jimmy

WAIT_EVENT = "approval_wait"


def working_hours(cfg: "Config", start: datetime | None, end: datetime | None) -> float:
    """Hours between two instants that fall inside Jimmy's working hours."""
    if not start or not end:
        return 0.0
    return business_hours_between(cfg, start, end)


def fmt_hours(h: float | None) -> str:
    """0.4 -> '24 min', 2.25 -> '2.3 hrs', 1 -> '1 hr'."""
    if h is None:
        return "-"
    if h < 1:
        return f"{max(0, round(h * 60))} min"
    r = round(h, 1)
    return f"{r:g} hr" if r == 1 else f"{r:g} hrs"


def clock_start(e: dict) -> datetime | None:
    """When the current approver's clock started. None = not shown to them yet
    (waiting for their next approval round). Rows from before this change have
    no ready_ts: their asked_ts is the best guess."""
    if e.get("shown_ts"):
        return e["shown_ts"]
    return None if e.get("ready_ts") else e.get("asked_ts")


def waiting_hours(j: "Jimmy", e: dict) -> float:
    """Working hours the estimate has sat with its current approver."""
    return working_hours(j.cfg, clock_start(e), j.now())


def log_wait(j: "Jimmy", e: dict, outcome: str, by: str | None = None) -> None:
    """Record the wait when an estimate leaves its approver."""
    now = j.now()
    j.db.log(WAIT_EVENT, car_id=e.get("car_id"), step_id=e.get("step_id"), person=e.get("approver"),
             estimate_id=e["id"], tier=e.get("tier"), amount=e.get("amount"), outcome=outcome, by=by,
             hours=round(waiting_hours(j, e), 2),
             total_hours=round(working_hours(j.cfg, e.get("ready_ts") or e.get("asked_ts"), now), 2),
             nudged=bool(e.get("nudged_ts")))


# ---------------------------------------------------------------------------
def _intervals(j: "Jimmy", ests: list[dict]) -> float:
    spans: list[tuple[datetime, datetime]] = []
    now = j.now()
    for e in ests:
        start = e.get("ready_ts") or e.get("asked_ts")
        if not start:
            continue
        end = e.get("decided_ts") or (now if e.get("status") == "pending" else None)
        if end is None or end <= start:
            continue
        spans.append((start, end))
    spans.sort()
    total, cur = 0.0, None
    for s, e in spans:  # overlapping quotes on the same step count once
        if cur and s <= cur[1]:
            cur = (cur[0], max(cur[1], e))
            continue
        if cur:
            total += working_hours(j.cfg, *cur)
        cur = (s, e)
    if cur:
        total += working_hours(j.cfg, *cur)
    return total


def step_wait_hours(j: "Jimmy", step_id: str) -> float:
    """Working hours a recon step spent waiting on an approval decision
    (all its estimates and supplements; open ones count up to now)."""
    return _intervals(j, j.db.estimates(step_id=step_id))


def car_wait_hours(j: "Jimmy", car_id: str) -> float:
    by_step: dict[str, list[dict]] = {}
    for e in j.db.estimates(car_id=car_id):
        by_step.setdefault(e.get("step_id") or "", []).append(e)
    return sum(_intervals(j, v) for v in by_step.values())


# ---------------------------------------------------------------------------
@dataclass
class PersonWait:
    name: str
    answered: int = 0
    escalated: int = 0
    total_hours: float = 0.0
    longest: float = 0.0
    over: int = 0  # waits past the nudge line
    waiting_now: int = 0
    oldest_now: float = 0.0
    not_shown: int = 0  # waiting for the approver's next round
    tiers: set | None = None

    @property
    def count(self) -> int:
        return self.answered + self.escalated

    @property
    def avg(self) -> float | None:
        return self.total_hours / self.count if self.count else None

    @property
    def pct_over(self) -> int | None:
        return round(100 * self.over / self.count) if self.count else None


def by_person(j: "Jimmy", days: int = 30) -> list[PersonWait]:
    """Per approver: answered / escalated in the last `days`, average and
    longest wait, how many went past the nudge line, and what's waiting now.
    Slowest average first."""
    since = j.now() - timedelta(days=days)
    line = j.cfg.manager_nudge_hours
    out: dict[str, PersonWait] = {}

    def get(name: str) -> PersonWait:
        if name not in out:
            out[name] = PersonWait(name, tiers=set())
        return out[name]

    for ev in j.db.events(WAIT_EVENT, since=since):
        d: dict[str, Any] = ev.get("data") or {}
        if not ev.get("person"):
            continue
        w = get(ev["person"])
        h = float(d.get("hours") or 0)
        if d.get("outcome") == "escalated":
            w.escalated += 1
        else:
            w.answered += 1
        w.total_hours += h
        w.longest = max(w.longest, h)
        w.over += h >= line
        if d.get("tier"):
            w.tiers.add(d["tier"])
    for e in j.db.estimates(status="pending"):
        if not e.get("approver") or (e.get("kind") == "second_quote" and e.get("second_quote_of")):
            continue
        w = get(e["approver"])
        w.waiting_now += 1
        w.not_shown += clock_start(e) is None
        w.oldest_now = max(w.oldest_now, waiting_hours(j, e))
        if e.get("tier"):
            w.tiers.add(e["tier"])
    return sorted(out.values(), key=lambda w: (-(w.avg or 0), w.name))


def overall(rows: list[PersonWait]) -> tuple[float | None, int, int | None]:
    """(average working hours, number of waits, % past the nudge line)."""
    n = sum(r.count for r in rows)
    if not n:
        return None, 0, None
    return (sum(r.total_hours for r in rows) / n, n, round(100 * sum(r.over for r in rows) / n))
