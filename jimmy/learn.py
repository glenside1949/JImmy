"""Jimmy adjusts a few of his own working rules from what really happened (Marc, Dec 25: he wants it to be true that Jimmy
"studies his own results" and "changes his own rules based on what worked").

OFF until an owner turns it on (Settings > Auction sheet & Ask Jimmy). While it's off he still studies, and the weekly
report says what he would have changed.

What he may change is only what is in rules() below:
  days:<kind>    how many days he plans for a kind of work when nobody typed a number for that vendor
  remind         how many days before a due date he asks a vendor for an update
  nudge          how many working hours an estimate waits before he reminds the approver
  miss:<days>    how likely a car is to miss its sale with that many working days left (this orders everyone's list)

Guard rails
* Every rule has a lowest and highest value, and moves one small step at a time.
* A change needs NEED results behind it. At most PER_WEEK rules change in a week, so it's clear which one did what.
* A changed rule is left alone for JUDGE_DAYS, then checked: worse than before = put back and frozen for FREEZE_DAYS.
* Anyone reading the weekly report can undo a change with one tap; that freezes the rule too.
* A number a person sets wins: change the rule's setting in the Jimmy Lists sheet and the learned value is dropped.
* Every change is kept with its reason (table rule_changes, events learn_*).
Never changed here, because it isn't in the list: prices, approval limits, who approves, vendor terms and targets, which
vendor gets work, who gets which job, sale dates, texting hours, and anything in Kintone. Those are recommendations a person
decides on (profitplan.py). The vendor scorecard keeps using the agreed targets, never the learned days.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any, Callable

from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata
from .models import DONE, IN_STOCK, Snapshot
from .util import local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

KEY_ON, KEY_VALUES, KEY_WATCH = "setting:learn:on", "learn:values", "learn:watched"
LOOK_BACK = 90
NEED = 20  # results behind a change
JUDGE_NEED = 10  # results since the change before it's judged
JUDGE_DAYS, FREEZE_DAYS = 28, 60
PER_WEEK = 2
WORSE = 0.05  # this much worse than before = put it back
FAR = 6  # more than 5 working days left
ON_TIME_LOW, ON_TIME_HIGH = 0.75, 0.95
TTL = 60.0

ACTIVE, KEPT, REVERSED, UNDONE = "watching", "kept", "put back", "undone"

rule_changes = Table(
    "rule_changes", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("day", String(10), index=True),
    Column("key", String(80), index=True),
    Column("label", Text),
    Column("base", Float),  # the setting a person chose (or the starting guess) when this was learned
    Column("old", Float),
    Column("new", Float),
    Column("unit", String(20)),
    Column("reason", Text),
    Column("n", Integer),  # results behind it
    Column("result", Text),  # what is compared, in words
    Column("before", Float),
    Column("after", Float),
    Column("status", String(12), index=True),
    Column("ended_on", String(10)),
    Column("ended_by", String(200)),
)

learn_slack = Table(
    "learn_slack", metadata,  # "this car had N working days left before this sale": did it make it?
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("day", String(10), index=True),
    Column("car_id", String(64), index=True),
    Column("sale", String(10), index=True),
    Column("slack", Integer),
    Column("missed", Integer),  # blank until the cutoff has passed
)


# ---- the value in use ---------------------------------------------------------------------------------
_cache: dict[int, tuple[float, dict]] = {}


def is_on(j: "Jimmy") -> bool:
    return j.db.get(KEY_ON) == "1"


def _values(j: "Jimmy") -> dict[str, dict]:
    """Read at most once a minute: the lists ask for every task."""
    at, got = _cache.get(id(j.db), (-1e9, {}))
    if time.monotonic() - at > TTL:
        try:
            got = json.loads(j.db.get(KEY_VALUES) or "{}") if is_on(j) else {}
        except ValueError:
            got = {}
        _cache.clear()
        _cache[id(j.db)] = (time.monotonic(), got)
    return got


def value(j: "Jimmy", key: str, base: float) -> float:
    """The learned value for this rule, or base. A setting changed by a person since then wins."""
    v = _values(j).get(key)
    return v["value"] if v and v["base"] == base else base


def _put(j: "Jimmy", key: str, base: float, new: float | None) -> None:
    try:
        vals = json.loads(j.db.get(KEY_VALUES) or "{}")
    except ValueError:
        vals = {}
    vals.pop(key, None)
    if new is not None and new != base:
        vals[key] = {"base": base, "value": new}
    j.db.put(KEY_VALUES, json.dumps(vals))
    _cache.clear()


# ---- the rules, their limits and what they learn from ------------------------------------------------------
@dataclass
class Rule:
    key: str
    label: str
    base: float
    low: float
    high: float
    step: float
    unit: str
    need: int
    result: str  # what gets better or worse, in words
    lower: bool  # lower result = better
    ideal: Callable[[], tuple[float, int, str] | None]  # (where the records point, how many, why)
    measure: Callable[[date, date, float], tuple[float, int] | None]  # result between two days, with this value in use


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def _jobs(j: "Jimmy", snap: Snapshot) -> list[Any]:
    from . import scorecard
    return [s for s in scorecard.history(j.db, snap) if s.status == DONE and s.vendor and s.drop_off and s.completed
            and s.completed >= s.drop_off]


def rules(j: "Jimmy", snap: Snapshot) -> list[Rule]:
    from . import approvalwait, priority
    today, cfg = j.today(), j.cfg
    since = today - timedelta(days=LOOK_BACK)
    jobs, people = _jobs(j, snap), {v.name: v for v in snap.vendors}
    out: list[Rule] = []

    # days to plan for each kind of work, from the jobs that use the general number
    kinds = sorted({s.type for s in jobs} | set(cfg.default_turnaround))
    for kind in kinds:
        base = float(cfg.default_turnaround.get(kind, cfg.fallback_turnaround_days))
        mine = [((s.completed - s.drop_off).days, s.completed) for s in jobs if s.type == kind
                and not (s.vendor in people and kind in people[s.vendor].turnaround_days)]

        def ideal(mine: list = mine, kind: str = kind) -> tuple[float, int, str] | None:
            xs = sorted(d for d, on in mine if since <= on <= today)
            if not xs:
                return None
            seven = float(max(1, xs[min(len(xs) - 1, int(len(xs) * 0.7))]))  # 7 out of 10 are done by then
            return seven, len(xs), f"7 out of 10 {kind} jobs are done in {seven:g} day{'' if seven == 1 else 's'}"

        def measure(a: date, b: date, v: float, mine: list = mine) -> tuple[float, int] | None:
            xs = [abs(d - v) for d, on in mine if a <= on <= b]
            return (_mean(xs), len(xs)) if xs else None
        out.append(Rule(f"days:{kind}", f"Days Jimmy plans for {kind} work", base, max(1.0, base - 3), base + 2, 1, "days", NEED,
                        "days his plan was off", True, ideal, measure))

    # how early to ask a vendor for an update
    timed = [(s.completed <= (s.original_due or s.due), s.completed) for s in jobs if s.original_due or s.due]
    now_remind = value(j, "remind", float(cfg.remind_days_before_due))

    def on_time(a: date, b: date, _v: float = 0) -> tuple[float, int] | None:
        xs = [float(ok) for ok, on in timed if a <= on <= b]
        return (_mean(xs), len(xs)) if xs else None

    def ideal_remind() -> tuple[float, int, str] | None:
        got = on_time(since, today)
        if got is None:
            return None
        share, n = got
        want = now_remind + 1 if share < ON_TIME_LOW else now_remind - 1 if share > ON_TIME_HIGH else now_remind
        return want, n, f"{share:.0%} of vendor jobs finish on time"
    base = float(cfg.remind_days_before_due)
    out.append(Rule("remind", "Days before a due date that Jimmy asks the vendor for an update", base, 1, 4, 1, "days", NEED,
                    "share of vendor jobs done on time", False, ideal_remind, on_time))

    # when to remind an approver
    waits = [(float((e.get("data") or {}).get("hours") or 0), local(cfg, e["ts"]).date())
             for e in j.db.events(approvalwait.WAIT_EVENT, since=j.now() - timedelta(days=2 * LOOK_BACK))]
    now_nudge = value(j, "nudge", float(cfg.manager_nudge_hours))

    def waited(a: date, b: date, _v: float = 0) -> tuple[float, int] | None:
        xs = [h for h, on in waits if a <= on <= b]
        return (_mean(xs), len(xs)) if xs else None

    def ideal_nudge() -> tuple[float, int, str] | None:
        got = waited(since, today)
        if got is None:
            return None
        h, n = got
        want = now_nudge - 0.5 if h > now_nudge else now_nudge + 0.5 if h < now_nudge / 2 else now_nudge
        return want, n, f"estimates wait {h:.1f} working hours on average"
    base = float(cfg.manager_nudge_hours)
    out.append(Rule("nudge", "Working hours before Jimmy reminds someone about an estimate", base, 1, 3, 0.5, "hours", NEED,
                    "working hours an estimate waits", True, ideal_nudge, waited))

    # how likely a car is to miss its sale: what orders the lists
    with j.db.engine.begin() as c:
        seen = [_row(r) for r in c.execute(select(learn_slack).where(learn_slack.c.missed.is_not(None)))]
    for left, base in priority.MISS_CHANCE.items():
        rows = [(float(r["missed"]), date.fromisoformat(r["sale"])) for r in seen if r["slack"] == left]
        # the order can't flip: less time left is never treated as safer
        above = value(j, f"miss:{left - 1}", priority.MISS_CHANCE[left - 1]) if left else 0.95
        below = value(j, f"miss:{left + 1}", priority.MISS_CHANCE[left + 1]) if left + 1 in priority.MISS_CHANCE else priority.MISS_FAR
        when = f"{left} working day{'' if left == 1 else 's'} left" if left else "no time left"

        def ideal_miss(rows: list = rows, when: str = when) -> tuple[float, int, str] | None:
            xs = [m for m, on in rows if since <= on <= today]
            return (round(_mean(xs), 2), len(xs), f"{_mean(xs):.0%} of cars with {when} missed their sale") if xs else None

        def off(a: date, b: date, v: float, rows: list = rows) -> tuple[float, int] | None:
            xs = [m for m, on in rows if a <= on <= b]
            return (abs(_mean(xs) - v), len(xs)) if xs else None
        out.append(Rule(f"miss:{left}", f"Chance a car misses its sale with {when}", base, max(below, round(base - 0.2, 2)),
                        min(above, round(base + 0.2, 2)), 0.05, "%", NEED, "gap between his guess and what happened", True, ideal_miss, off))
    return out


def show(x: float, unit: str) -> str:
    return f"{x:.0%}" if unit == "%" else f"{x:g} {unit[:-1] if x == 1 else unit}"


# ---- once a week, with the report --------------------------------------------------------------------------
def changes(j: "Jimmy") -> list[dict]:
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(select(rule_changes).order_by(rule_changes.c.id))]


def _end(j: "Jimmy", r: dict, status: str, by: str, after: float | None = None) -> None:
    with j.db.engine.begin() as c:
        c.execute(update(rule_changes).where(rule_changes.c.id == r["id"]).values(
            status=status, ended_on=j.today().isoformat(), ended_by=by, after=after if after is not None else r["after"]))
    if status in (REVERSED, UNDONE):
        _put(j, r["key"], r["base"], r["old"])
    j.db.log("learn_" + status.replace(" ", "_"), person=by, actor=by, rule=r["key"], old=r["old"], new=r["new"], before=r["before"], after=after)


def judge(j: "Jimmy", every: list[Rule]) -> None:
    """Did the changes made at least JUDGE_DAYS ago help? Worse = put back."""
    today, by_key = j.today(), {r.key: r for r in every}
    for r in changes(j):
        made = date.fromisoformat(r["day"])
        rule = by_key.get(r["key"])
        if r["status"] != ACTIVE or rule is None or (today - made).days < JUDGE_DAYS:
            continue
        got = rule.measure(made + timedelta(days=1), today, r["new"])
        if got is None or got[1] < JUDGE_NEED or r["before"] is None:
            continue  # not enough has happened yet: keep watching
        worse = got[0] - r["before"] if rule.lower else r["before"] - got[0]
        # a small absolute slack too, so a rule that was nearly perfect isn't put back over noise
        _end(j, r, REVERSED if worse > max(WORSE * abs(r["before"]), 0.02) else KEPT, "Jimmy", got[0])


def ideas(j: "Jimmy", every: list[Rule]) -> list[dict]:
    """The next small steps the records support, biggest first. Changes nothing."""
    today, past = j.today(), changes(j)
    out = []
    for r in every:
        mine = [x for x in past if x["key"] == r.key]
        if any(x["status"] == ACTIVE for x in mine) or any(
                x["status"] in (REVERSED, UNDONE) and (today - date.fromisoformat(x["ended_on"])).days < FREEZE_DAYS for x in mine):
            continue
        got = r.ideal()
        if got is None or got[1] < r.need:
            continue
        now = value(j, r.key, r.base)
        want = min(max(got[0], r.low), r.high)
        if abs(want - now) < r.step - 1e-9:
            continue
        new = round(now + (r.step if want > now else -r.step), 2)
        before = r.measure(today - timedelta(days=LOOK_BACK), today, now)
        out.append({"key": r.key, "label": r.label, "base": r.base, "old": now, "new": new, "unit": r.unit, "n": got[1],
                    "reason": f"{got[2]} ({got[1]} on record)", "result": r.result, "before": before[0] if before else None,
                    "_size": abs(want - now) / r.step})
    return sorted(out, key=lambda x: -x.pop("_size"))


def study(j: "Jimmy", snap: Snapshot) -> dict:
    """The weekly look: judge earlier changes, then (when on) make the next ones. Returns what the report shows."""
    every, on, week = rules(j, snap), is_on(j), j.today() - timedelta(days=j.today().weekday())
    if on:
        judge(j, every)
    recent = sum(date.fromisoformat(r["day"]) >= week for r in changes(j))
    found = ideas(j, every)
    made = []
    for x in found[:max(0, PER_WEEK - recent)] if on else []:
        with j.db.engine.begin() as c:
            c.execute(insert(rule_changes).values(ts=j.now(), day=j.today().isoformat(), status=ACTIVE, **x))
        _put(j, x["key"], x["base"], x["new"])
        j.db.log("learn_changed", actor="jimmy", rule=x["key"], old=x["old"], new=x["new"], reason=x["reason"])
        made.append(x)
    cut = (j.today() - timedelta(days=JUDGE_DAYS)).isoformat()
    shown = [r for r in changes(j) if r["status"] == ACTIVE or (r["ended_on"] or "") >= cut]
    return {"on": on, "would": [] if on else found[:PER_WEEK],
            "changes": [{k: r[k] for k in ("id", "day", "label", "old", "new", "unit", "reason", "result", "before", "after", "status", "ended_by")}
                        for r in shown]}


def undo(j: "Jimmy", cid: int, by: str) -> str:
    rows = changes(j)
    r = next((x for x in rows if x["id"] == cid), None)
    if r is None or r["status"] not in (ACTIVE, KEPT):
        return "That change is already undone."
    if any(x["key"] == r["key"] and x["id"] > cid and x["status"] in (ACTIVE, KEPT) for x in rows):
        return "Jimmy changed that rule again since then. Undo the newer change first."
    _end(j, r, UNDONE, by)
    return f"Undone. It's back to {show(r['old'], r['unit'])}, and Jimmy will leave it alone for {FREEZE_DAYS} days."


# ---- did the cars with little time left make their sale? Once a day, from the hourly run ------------------------
def watch(j: "Jimmy", snap: Snapshot | None = None) -> int:
    """Note how much time each car has before its sale, and settle the ones whose cutoff has passed. Returns rows added."""
    from . import priority, salecal
    today = j.today()
    if j.db.get(KEY_WATCH) == today.isoformat():
        return 0
    snap = snap or j.k.snapshot()
    with j.db.engine.begin() as c:
        waiting = [_row(r) for r in c.execute(select(learn_slack).where(learn_slack.c.missed.is_(None)))]
    have = {(r["car_id"], r["sale"], r["slack"]) for r in waiting}
    over = [r for r in waiting if today > salecal.cutoff_for(date.fromisoformat(r["sale"]), j.cfg.sale_cutoff_weekday, j)]
    if over:
        # missed = its cutoff passed with work still open, or someone had already moved it to a later sale
        missed = {(e.get("car_id"), str((e.get("data") or {}).get("old"))[:10])
                  for e in j.db.events("missed_run", since=j.now() - timedelta(days=30))}
        for r in over:
            car = snap.car(r["car_id"])
            goes = salecal.effective(car.target_sale, j) if car is not None else None
            bad = (r["car_id"], r["sale"]) in missed or bool(goes and goes > date.fromisoformat(r["sale"]))
            with j.db.engine.begin() as c:
                c.execute(update(learn_slack).where(learn_slack.c.id == r["id"]).values(missed=int(bad)))
    add = []
    for car in snap.cars:
        due = [s.planned_due for s in car.open_steps() if s.planned_due]
        run = salecal.effective(car.target_sale, j)
        if car.status != IN_STOCK or not run or not due or today > salecal.cutoff_for(run, j.cfg.sale_cutoff_weekday, j):
            continue
        k = (car.id, run.isoformat(), min(max(priority.bdays(today, min(due)), 0), FAR))
        if k not in have:
            add.append({"day": today.isoformat(), "car_id": k[0], "sale": k[1], "slack": k[2]})
    if add:
        with j.db.engine.begin() as c:
            c.execute(insert(learn_slack), add)
    j.db.put(KEY_WATCH, today.isoformat())
    return len(add)


# ---- how it looks --------------------------------------------------------------------------------------------
NEVER = ("Prices, vendor terms, approval limits, who approves, which vendor gets work, who does which job, sale dates and texting "
         "hours. For those he only recommends, and a person decides.")


def _res(r: dict, k: str) -> str:
    x = r[k]
    return "" if x is None else f"{x:.0%}" if r["unit"] == "%" or r["result"].startswith("share") else f"{x:.1f}"


def html(d: dict, buttons: bool = False, box: str = "", action: str = "") -> str:
    """The report's "What Jimmy changed" part."""
    out = []
    for r in d["changes"]:
        state = {ACTIVE: "Jimmy is watching whether it helps.", KEPT: "It helped or held steady, so he kept it.",
                 REVERSED: "It made things worse, so he put it back.", UNDONE: f"Undone by {r['ended_by']}."}[r["status"]]
        moved = f" {r['result'][:1].upper()}{r['result'][1:]}: {_res(r, 'before')} before, {_res(r, 'after')} since." if r["after"] is not None else ""
        btn = (f"<form method=post action='{action}' style='margin:8px 0 0'><input type=hidden name=id value='{r['id']}'>"
               "<button name=action value=undo_rule>Undo</button></form>") if buttons and r["status"] in (ACTIVE, KEPT) else ""
        out.append(f"<div style='{box}'><b>{escape(r['label'])}: {show(r['old'], r['unit'])} to {show(r['new'], r['unit'])}</b>"
                   f"<div style='margin-top:4px'>Why: {escape(r['reason'])}. {escape(state + moved)}</div>{btn}</div>")
    for x in d["would"]:
        out.append(f"<div style='{box}'><b>Would change: {escape(x['label'])}, {show(x['old'], x['unit'])} to {show(x['new'], x['unit'])}</b>"
                   f"<div style='margin-top:4px'>Why: {escape(x['reason'])}.</div></div>")
    if not out:
        out.append("<p>Nothing this week. No rule has enough results behind it yet, or they're already right.</p>")
    if not d["on"]:
        out.append("<p style='color:#555;font-size:13px'>Changing his own rules is switched off, so nothing was changed.</p>")
    return "".join(out)


def table(j: "Jimmy", snap: Snapshot) -> str:
    """Settings: every rule he may change, its limits and the value now."""
    rows = "".join(f"<tr><td>{escape(r.label)}</td><td>{show(value(j, r.key, r.base), r.unit)}</td><td>{show(r.base, r.unit)}</td>"
                   f"<td>{show(r.low, r.unit)} to {show(r.high, r.unit)}</td><td>{show(r.step, r.unit)}</td></tr>" for r in rules(j, snap))
    return ("<div class=tw><table><tr><th>Rule</th><th>Now</th><th>Set by you</th><th>He may go from</th><th>At a time</th></tr>"
            f"{rows}</table></div>")


def settings_html(j: "Jimmy", snap: Snapshot) -> str:
    return (f"<p><label><input type=checkbox name=learn value=1{' checked' if is_on(j) else ''}> Let Jimmy adjust his own working rules</label></p>"
            f"<p class=muted>Once a week, at most {PER_WEEK} small changes, each with at least {NEED} results behind it. After {JUDGE_DAYS} days he "
            f"checks: if things got worse he puts it back. Every change is in the Monday report with an Undo button. "
            f"<b>He never changes:</b> {escape(NEVER[:1].lower() + NEVER[1:])}</p>"
            f"<details><summary>The rules he may change, and how far</summary>{table(j, snap)}</details>")


def switch(j: "Jimmy", on: bool, by: str) -> None:
    if on != is_on(j):
        j.db.put(KEY_ON, "1" if on else "0")
        _cache.clear()
        j.db.log("learn_switched", person=by, actor=by, on=on)
