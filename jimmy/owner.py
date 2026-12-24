"""Owner home (Marc, Dec 11: "include everything that an owner would want to
see"). The first page owners see on the dashboard, /dashboard/home.

* Days from purchase to sale: the average for cars that left the open list
  in the last 30 days, against the goal (Goals tab, else 12 days), with a
  weekly trend for the last 8 weeks.
* Cars in recon by stage, and how many are off track.
* This week's Friday run: ready versus not, and Friday slips.
* Holding cost to date: ($20 overhead + $7 interest) per car per calendar day
  since purchase, total and per car, and the most expensive cars.
* Recon spend per car (baseline $1,220) and estimates waiting on approval.
* Second-quote compliance: repairs approved over $1,000 that had a second quote.
* Vendor spend and scorecard highlights (30 days).
* The team's open and overdue items by person.
* The Goals tab from the Jimmy Lists sheet, with today's number beside each goal
  Jimmy can measure.
* Weekly partner scorecard: this week against last week.
* V2 placeholder for title and money (Jan 15).

Sold cars drop out of Kintone's open-car query, so finished cars come from the
analysis copy (cars_current, jimmy/mirror.py): a car's sale date is its Sold
Date, else the day it left the open list.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import TYPE_CHECKING, Any

from .models import IN_STOCK, PENDING, Car, Snapshot

if TYPE_CHECKING:
    from .engine import Jimmy

GOAL_DAYS = 12  # Marc: from ~26-28 days toward ~12
BASELINE_RECON = 1220.0  # Marc, Dec 10: recon spend per car today
NAVY, RED, GREEN, GRAY = "#14365d", "#c62828", "#1b5e20", "#888"


def _money(x: float | None) -> str:
    if x is None:
        return "-"
    return f"${x:,.0f}"


def _d(x: Any) -> date | None:
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    try:
        return date.fromisoformat(str(x)[:10]) if x else None
    except ValueError:
        return None


# ---- the numbers ---------------------------------------------------------------------
@dataclass
class Gone:
    """A car that left the open list (sold or sent to auction and gone)."""
    car_id: str
    stock: str
    label: str
    bought: date
    sold: date

    @property
    def days(self) -> int:
        return (self.sold - self.bought).days


def gone_cars(j: "Jimmy", snap: Snapshot) -> list[Gone]:
    live = {c.id for c in snap.cars if c.status in (IN_STOCK, PENDING)}
    from . import carstatus
    void = {r["car_id"] for r in carstatus.voided(j).values()}  # our purchase was undone: never a sale
    out: dict[str, Gone] = {}
    try:
        from sqlalchemy import select

        from .mirror import cars_current
        with j.db.engine.connect() as c:
            rows = [dict(r._mapping) for r in c.execute(select(cars_current))]
    except Exception:  # noqa: BLE001  (no analysis copy yet)
        rows = []
    for r in rows:
        cid = r.get("car_id")
        if not cid or cid in live or cid in void:
            continue
        if r.get("in_open_list") and str(r.get("status", "")).upper() != "SOLD":
            continue
        bought = _d(r.get("purchase_date"))
        sold = _d(r.get("sold_date")) or _d(r.get("last_seen"))
        if bought and sold and sold >= bought:
            out[cid] = Gone(cid, str(r.get("stock") or ""), " ".join(str(r.get(k) or "") for k in ("year", "make", "model")).strip(),
                            bought, sold)
    for c in snap.cars:  # sold cars still in the snapshot
        if c.status == "SOLD" and c.purchase_date and c.sold_date:
            out[c.id] = Gone(c.id, c.stock, f"{c.year} {c.make} {c.model}", c.purchase_date, c.sold_date)
    return sorted(out.values(), key=lambda g: g.sold)


def avg(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def days_to_sale(gone: list[Gone], start: date, end: date) -> float | None:
    return avg([g.days for g in gone if start <= g.sold <= end])


def weekly_trend(gone: list[Gone], today: date, weeks: int = 8) -> list[tuple[date, float | None, int]]:
    ws = week_start(today)
    out = []
    for i in range(weeks - 1, -1, -1):
        a = ws - timedelta(days=7 * i)
        b = a + timedelta(days=6)
        sel = [g.days for g in gone if a <= g.sold <= b]
        out.append((a, avg(sel), len(sel)))
    return out


def stage(c: Car) -> str:
    st = c.open_steps()
    if not c.steps:
        return "No steps yet"
    if not st:
        return "Ready for sale"
    s = st[0]
    if s.status == "At vendor" and s.vendor:
        return f"{s.type} (at vendor)"
    return s.type


def day_cost(j: "Jimmy") -> float:
    return j.cfg.daily_overhead_cost + j.cfg.daily_interest_cost


def holding(j: "Jimmy", cars: list[Car]) -> list[tuple[Car, int, float]]:
    today = j.today()
    out = [(c, (today - c.purchase_date).days, (today - c.purchase_date).days * day_cost(j))
           for c in cars if c.purchase_date and c.purchase_date <= today]
    return sorted(out, key=lambda x: -x[2])


def step_cost(s: Any) -> float:
    for v in (s.approved_estimate, s.invoice_amount, s.estimate):
        if v:
            return float(v)
    return 0.0


def recon_spend(cars: list[Car]) -> float | None:
    """Average approved recon per car, over cars with any approved work."""
    per = [sum(step_cost(s) for s in c.steps) for c in cars]
    per = [x for x in per if x > 0]
    return avg(per)


def second_quotes(j: "Jimmy", snap: Snapshot, days: int = 90) -> tuple[int, int, list[dict]]:
    """Repairs approved over the limit (Parts excluded): how many had a second quote."""
    from . import scorecard
    since = j.today() - timedelta(days=days)
    over = j.cfg.second_quote_over
    est = j.db.estimates()
    second = {e["step_id"] for e in est if e.get("kind") == "second_quote" or e.get("second_quote_of")}
    skipped = {e["step_id"] for e in j.db.events("second_quote_skipped") if e.get("step_id")}
    rows = []
    for s in scorecard.history(j.db, snap):
        amt = s.approved_estimate or 0
        if s.type == "Parts" or amt <= over:
            continue
        when = _d(s.estimate_approved_at) or s.drop_off or s.completed
        if when and when < since:
            continue
        found = snap.step(s.id)
        rows.append({"step": s, "car": found[0] if found else None, "amount": amt,
                     "ok": s.id in second, "skipped": s.id in skipped})
    ok = sum(1 for r in rows if r["ok"])
    return ok, len(rows), rows


def team_load(j: "Jimmy", snap: Snapshot) -> list[dict]:
    from . import teamasks, todo
    today = j.today()
    out = []
    for p in sorted((x for x in snap.team if x.contact_status != "Inactive"), key=lambda x: x.name.lower()):
        try:
            n, urgent = todo.summary(j, snap, p)  # piles count once, like on their list
        except Exception:  # noqa: BLE001  a bad row never breaks the page
            n = urgent = 0
        open_asks = teamasks.asks(j, to=p.name, status="open")
        late_asks = [a for a in open_asks if a["due_date"] and a["due_date"] < today]
        out.append({"name": p.name, "role": p.role, "tasks": n, "urgent": urgent,
                    "asks": len(open_asks), "late_asks": len(late_asks)})
    return out


def goals(j: "Jimmy") -> list[dict]:
    L = getattr(j.k, "lists", None)
    return list(getattr(L, "goals", []) or []) if L is not None else []


def _g(r: dict, *keys: str) -> str:
    for k in keys:
        if r.get(k) not in (None, ""):
            return str(r[k])
    return ""


@dataclass
class Week:
    start: date
    bought: int = 0
    sold: int = 0
    days_to_sale: float | None = None
    approved: float = 0.0
    approvals: int = 0
    steps_done: int = 0
    on_time: int = 0
    texts: int = 0
    slips: int = 0
    extra: dict = field(default_factory=dict)


def week_numbers(j: "Jimmy", snap: Snapshot, gone: list[Gone], start: date) -> Week:
    from . import scorecard
    end = start + timedelta(days=6)
    w = Week(start)
    every = {c.id: c for c in snap.cars}
    w.bought = sum(1 for c in every.values() if c.purchase_date and start <= c.purchase_date <= end) + \
        sum(1 for g in gone if start <= g.bought <= end and g.car_id not in every)
    sold = [g for g in gone if start <= g.sold <= end]
    w.sold = len(sold)
    w.days_to_sale = avg([g.days for g in sold])
    for e in j.db.estimates():
        d = _d(e.get("decided_ts"))
        if e.get("status") == "approved" and d and start <= d <= end:
            w.approved += float(e.get("amount") or 0)
            w.approvals += 1
    for s in scorecard.history(j.db, snap):
        if s.completed and start <= s.completed <= end:
            w.steps_done += 1
            due = s.original_due or s.due
            if due is None or s.completed <= due:
                w.on_time += 1
    from_start = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)  # the UTC day _d() reads from ts
    for m in j.db.messages("out", since=from_start):
        d = _d(m.get("ts"))
        if d and start <= d <= end:
            w.texts += 1
    w.slips = sum(1 for e in j.db.events("missed_run", since=from_start) if (d := _d(e["ts"])) and start <= d <= end)
    return w


# ---- the page ------------------------------------------------------------------------
CSS = """
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:10px;margin:10px 0}
.tile{background:#fff;border-radius:12px;padding:12px 14px;box-shadow:0 1px 2px rgba(0,0,0,.06)}
.tile .n{font-size:28px;font-weight:700;color:#1d1d1f;line-height:1.15}.tile .l{font-size:13px;color:#555}
.tile .s{font-size:12px;color:#666;margin-top:4px}.st{font-weight:700}.st.bad{color:#c62828}.st.good{color:#1b5e20}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}@media(max-width:820px){.grid2{grid-template-columns:1fr}}
.sec{background:#fff;border-radius:12px;padding:14px 16px;margin:12px 0;box-shadow:0 1px 2px rgba(0,0,0,.06)}
.sec h3{margin:0 0 8px;font-size:17px}.sec h3 a{font-size:13px;font-weight:600;margin-left:8px}
.bar{display:grid;grid-template-columns:150px 1fr 34px;align-items:center;gap:8px;font-size:14px;margin:5px 0}
.bar .t,.bar .f{display:block}.bar .t{height:14px;background:#eef1f5;border-radius:4px;overflow:hidden}.bar .f{height:100%;background:#14365d;border-radius:0 4px 4px 0}
.bar .f.off{background:#c62828}.bar .v{text-align:right;font-variant-numeric:tabular-nums}
.sec table{font-size:14px}.sec td,.sec th{padding:6px 8px}.num{text-align:right;font-variant-numeric:tabular-nums}
.v2{background:repeating-linear-gradient(135deg,#fafafa,#fafafa 10px,#f1f1f1 10px,#f1f1f1 20px);border:1px dashed #bbb}
.spark{width:100%;height:auto;max-height:200px}.spark text{font-size:11px;fill:#666}
"""


def _under_tile(j: "Jimmy", snap: Snapshot) -> str:
    from . import underwater
    n, dollars, known, total = underwater.summary(j, snap)
    if not known:
        return tile("-", "cars underwater", f"<a href='/dashboard/underwater'>no purchase MMRs yet</a> · {total} cars in stock")
    return tile(str(n), "cars underwater", f"<a href='/dashboard/underwater'>{_money(dollars)} under</a> · "
                f"{known} of {total} cars have an MMR at purchase")


def _bad(x: Any) -> str:
    return f"<span class='st bad'>{x}</span>"


def _now_cell(r: Any, line: float) -> str:
    if not r.waiting_now:
        return ""
    if r.not_shown == r.waiting_now:
        return f"{r.waiting_now} <small>(next round)</small>"
    return f"{r.waiting_now}, oldest {_wait(r.oldest_now, line)}"


def _wait(h: float, line: float) -> str:
    from .approvalwait import fmt_hours
    return f"<span class='st bad'>{fmt_hours(h)}</span>" if h >= line else fmt_hours(h)


def tile(n: str, label: str, sub: str = "") -> str:
    return f"<div class=tile><div class=n>{n}</div><div class=l>{label}</div>" + (f"<div class=s>{sub}</div>" if sub else "") + "</div>"


def spark(points: list[tuple[date, float | None, int]], goal: float) -> str:
    """Average days to sale by week, one line, the goal as a dashed rule. Hover a point for the week."""
    W, H, pl, pr, pt, pb = 640, 120, 30, 10, 10, 22
    vals = [v for _, v, _ in points if v is not None]
    top = max(vals + [goal]) * 1.15 if vals else goal * 2
    n = len(points)

    def x(i: int) -> float:
        return pl + (W - pl - pr) * (i / max(n - 1, 1))

    def y(v: float) -> float:
        return pt + (H - pt - pb) * (1 - v / top)
    gy = y(goal)
    out = [f"<svg class=spark viewBox='0 0 {W} {H}' role=img aria-label='Average days from purchase to sale by week'>",
           f"<line x1={pl} x2={W - pr} y1={H - pb} y2={H - pb} stroke='#ddd'/>",
           f"<line x1={pl} x2={W - pr} y1={gy:.1f} y2={gy:.1f} stroke='{GREEN}' stroke-dasharray='4 4'/>",
           f"<text x={W - pr} y={gy - 4:.1f} text-anchor=end>goal {goal:g} days</text>"]
    path, pts = [], []
    for i, (wk, v, cnt) in enumerate(points):
        out.append(f"<text x={x(i):.1f} y={H - 6} text-anchor=middle>{wk.month}/{wk.day}</text>")
        if v is None:
            continue
        path.append(f"{'M' if not path else 'L'}{x(i):.1f},{y(v):.1f}")
        pts.append(f"<g><circle cx={x(i):.1f} cy={y(v):.1f} r=4 fill='{NAVY}' stroke='#fff' stroke-width=2/>"
                   f"<circle cx={x(i):.1f} cy={y(v):.1f} r=12 fill=transparent><title>Week of {wk.month}/{wk.day}: "
                   f"{v:.1f} days average, {cnt} car{'s' if cnt != 1 else ''}</title></circle></g>")
    if path:
        out.append(f"<path d='{' '.join(path)}' fill=none stroke='{NAVY}' stroke-width=2/>")
    if vals:
        i_last = max(i for i, (_, v, _) in enumerate(points) if v is not None)
        out.append(f"<text x={x(i_last) - 6:.1f} y={y(points[i_last][1]) - 8:.1f} text-anchor=end "
                   f"style='fill:#1d1d1f;font-weight:700'>{points[i_last][1]:.1f}</text>")
    out += pts
    out.append("</svg>")
    return "".join(out)


def bars(rows: list[tuple[str, int, bool]]) -> str:
    top = max([n for _, n, _ in rows] + [1])
    return "".join(f"<div class=bar><span>{escape(label)}</span><span class=t><span class='f{' off' if off else ''}' "
                   f"style='width:{100 * n / top:.0f}%'></span></span><span class=v>{n}</span></div>"
                   for label, n, off in rows)


def _arrow(now: float | None, before: float | None, lower_is_better: bool = True, money: bool = False) -> str:
    if now is None or before is None or abs(now - before) < 0.05:
        return ""
    better = (now < before) == lower_is_better
    return f" <span class='st {'good' if better else 'bad'}'>{'▼' if now < before else '▲'} {_money(abs(now - before)) if money else f'{abs(now - before):.1f}'}</span>"


def render(j: "Jimmy", snap: Snapshot, quiet: bool = False) -> str:
    from . import approvalwait as W
    from . import auction, carpage, scorecard
    from .dashboard import page
    today = j.today()
    if not quiet:  # (the background copy: nobody opened it)
        j.db.log("owner_home_opened")
    gone = gone_cars(j, snap)
    goal = GOAL_DAYS
    for r in goals(j):
        g = _g(r, "goal").lower()
        if "sale" in g and "day" in g:
            try:
                goal = float(str(_g(r, "target")).split()[0])
            except ValueError:
                pass
    d30 = days_to_sale(gone, today - timedelta(days=30), today)
    d_prev = days_to_sale(gone, today - timedelta(days=60), today - timedelta(days=31))
    trend = weekly_trend(gone, today)
    live = [c for c in snap.cars if c.status in (IN_STOCK, PENDING)]
    in_recon = [c for c in live if c.status == IN_STOCK]
    off = [c for c in in_recon if c.off_track == "Yes"]
    age_now = avg([(today - c.purchase_date).days for c in live if c.purchase_date])
    sale = auction.sale_for(j)
    run = auction.cars_for(snap, sale)
    n_ready = sum(1 for c in run if auction.ready(c))
    slips_cars = [c for c in live if c.friday_slips]
    hold = holding(j, live)
    hold_total = sum(x[2] for x in hold)
    spend_now = recon_spend(live)
    pending = [e for e in j.db.estimates(status="pending")]
    pending_amt = sum(float(e.get("amount") or 0) for e in pending)
    sq_ok, sq_n, sq_rows = second_quotes(j, snap)
    waits = W.by_person(j, 30)
    w_avg, w_n, w_over = W.overall(waits)
    wait_now = {e["id"]: W.waiting_hours(j, e) for e in pending}
    oldest = max(wait_now.values(), default=0.0)
    line = j.cfg.manager_nudge_hours

    def car_link(c: Car | None, text: str = "") -> str:
        if c is None:
            return escape(text or "?")
        return f"<a href='{escape(carpage.path(j.cfg, c))}'><b>{escape(c.stock)}</b></a> <small>{escape(f'{c.year} {c.make} {c.model}')}</small>"

    tiles = "".join([
        tile(f"{d30:.1f}" if d30 is not None else "-", f"days purchase to sale (30 days)",
             f"goal {goal:g}" + _arrow(d30, d_prev) + (" vs prior 30" if d30 is not None and d_prev is not None else "")
             + ("" if d30 is not None else " · no sales in Jimmy's history yet")),
        tile(str(len(in_recon)), "cars in recon", f"<span class='st{' bad' if off else ' good'}'>{len(off)} off track</span>"
             + (f" · {len(live) - len(in_recon)} pending sale" if len(live) > len(in_recon) else "")
             + (f" · avg age {age_now:.0f} days" if age_now is not None else "")),
        tile(f"{n_ready}/{len(run)}", f"ready for Fri {sale.month}/{sale.day}",
             f"{len(run) - n_ready} not ready · {sum(c.friday_slips for c in live)} Friday slips on cars in stock"),
        tile(_money(hold_total), "holding cost to date", f"{_money(hold_total / len(hold)) if hold else '-'} per car · "
             f"${day_cost(j):g}/car/day"),
        _under_tile(j, snap),
        tile(_money(spend_now), "recon spend per car", f"baseline {_money(BASELINE_RECON)}" + _arrow(spend_now, BASELINE_RECON, money=True)),
        tile(W.fmt_hours(w_avg) if w_avg is not None else "-", "avg approval wait",
             "working hours, 30 days · "
             f"{len(pending)} waiting now ({_money(pending_amt)})"
             + (f", oldest {W.fmt_hours(oldest)}" if pending else "")
             + (f" · <span class='st {'bad' if w_over else 'good'}'>{w_over}% over {line:g} hrs</span>" if w_n else "")),
        tile(f"{sq_ok}/{sq_n}" if sq_n else "-", f"second quotes on repairs over {_money(j.cfg.second_quote_over)}",
             "last 90 days" + (f" · <span class='st {'good' if sq_ok == sq_n else 'bad'}'>{round(100 * sq_ok / sq_n)}%</span>" if sq_n else "")),
    ])

    # recon by stage
    by: dict[str, list[Car]] = {}
    for c in in_recon:
        by.setdefault(stage(c), []).append(c)
    stage_rows = sorted(((k, len(v), False) for k, v in by.items()), key=lambda r: -r[1])
    off_rows = sorted(((k, sum(1 for c in v if c.off_track == "Yes"), True) for k, v in by.items()), key=lambda r: -r[1])
    off_rows = [r for r in off_rows if r[1]]
    stage_html = (f"<div class=sec><h3>Cars in recon by stage <a href='/dashboard'>recon board</a></h3>"
                  f"{bars(stage_rows) or '<p>No cars in recon.</p>'}"
                  + (f"<h4 style='margin:12px 0 4px'>Off track, by stage</h4>{bars(off_rows)}" if off_rows else "")
                  + "</div>")

    # Friday run
    not_ready = [c for c in run if not auction.ready(c)]
    nr = "".join(f"<tr><td>{car_link(c)}</td><td>{escape(stage(c))}</td><td>{escape(c.off_track_reason or '')}</td></tr>"
                 for c in not_ready[:10])
    sl = "".join(f"<tr><td>{car_link(c)}</td><td class=num>{c.friday_slips}</td><td>"
                 f"{f'{c.target_sale.month}/{c.target_sale.day}' if c.target_sale else 'none'}</td></tr>"
                 for c in sorted(slips_cars, key=lambda c: -c.friday_slips)[:8])
    from . import notthere, salecal
    cut = j.cutoff_for(sale)
    run_html = (f"<div class=sec><h3>Next sale: {salecal.label(sale)}{escape(salecal.week_note(sale))} "
                f"<a href='/dashboard/auction'>auction list</a></h3>"
                f"<p><b>{n_ready}</b> ready, <b>{len(run) - n_ready}</b> not ready. Cars must be done by "
                f"{salecal.label(cut)} 6 PM.</p>"
                + (f"<p><a href='/dashboard/auction/missing'>{escape(away)}</a></p>" if (away := notthere.link_text(j, snap)) else "")
                + (f"<table><tr><th>Not ready</th><th>Stage</th><th>Why</th></tr>{nr}</table>" if nr else "")
                + (f"<h4 style='margin:12px 0 4px'>Missed sales</h4><table><tr><th>Car</th><th class=num>Slips</th><th>Now running</th></tr>{sl}</table>"
                   if sl else "<p class=muted>No car in stock has missed a sale.</p>") + "</div>")

    # holding cost
    hc = "".join(f"<tr><td>{car_link(c)}</td><td class=num>{d}</td><td class=num>{_money(m)}</td></tr>" for c, d, m in hold[:8])
    hold_html = (f"<div class=sec><h3>Holding cost to date</h3><p><b>{_money(hold_total)}</b> on {len(hold)} cars, "
                 f"<b>{_money(hold_total / len(hold)) if hold else '-'}</b> per car. ${j.cfg.daily_overhead_cost:g} overhead + "
                 f"${j.cfg.daily_interest_cost:g} interest per car per calendar day since purchase.</p>"
                 + (f"<table><tr><th>Most expensive</th><th class=num>Days</th><th class=num>Cost</th></tr>{hc}</table>" if hc else "")
                 + "</div>")

    # recon spend + approvals + second quotes
    pend = "".join(f"<tr><td>{car_link(snap.car(e['car_id']), e['car_id'])}</td><td>{escape(e.get('vendor') or '')}</td>"
                   f"<td class=num>{_money(float(e.get('amount') or 0))}</td><td>{escape(e.get('approver') or '')}</td>"
                   f"<td class=num>{_wait(wait_now[e['id']], line) if W.clock_start(e) else '<small>next round</small>'}</td></tr>"
                   for e in sorted(pending, key=lambda e: -wait_now[e['id']])[:10])
    sqr = "".join(f"<tr><td>{car_link(r['car'], r['step'].car_id)}</td><td>{escape(r['step'].type)} · {escape(r['step'].vendor)}</td>"
                  f"<td class=num>{_money(r['amount'])}</td><td><span class='st {'good' if r['ok'] else 'bad'}'>"
                  f"{'Yes' if r['ok'] else ('Skipped' if r['skipped'] else 'No')}</span></td></tr>" for r in sq_rows[-10:])
    money_html = (f"<div class=sec><h3>Recon spend and approvals</h3><p>Average approved recon per car in stock: "
                  f"<b>{_money(spend_now)}</b> (baseline {_money(BASELINE_RECON)}).</p>"
                  + (f"<h4 style='margin:12px 0 4px'>Waiting on approval ({len(pending)}, {_money(pending_amt)})</h4>"
                     f"<table><tr><th>Car</th><th>Vendor</th><th class=num>Amount</th><th>Approver</th><th class=num>Waiting</th></tr>{pend}</table>"
                     if pend else "<p class=muted>No estimates waiting on approval.</p>")
                  + (f"<h4 style='margin:12px 0 4px'>Repairs over {_money(j.cfg.second_quote_over)}: second quote?</h4>"
                     f"<table><tr><th>Car</th><th>Work</th><th class=num>Approved</th><th>2nd quote</th></tr>{sqr}</table>" if sqr else "")
                  + "</div>")

    # approval speed (Marc, Dec 13): working hours each approver kept estimates waiting
    wr = "".join(
        f"<tr><td>{escape(r.name)}<br><small>{escape(', '.join(sorted(r.tiers or [])) or '')}</small></td>"
        f"<td class=num>{r.answered}</td><td class=num>{W.fmt_hours(r.avg) if r.count else '-'}</td>"
        f"<td class=num>{W.fmt_hours(r.longest) if r.count else '-'}</td>"
        f"<td class=num>{(f'{r.over} ({r.pct_over}%)' if r.over else '0') if r.count else '-'}</td>"
        f"<td class=num>{_bad(r.escalated) if r.escalated else ''}</td>"
        f"<td class=num>{_now_cell(r, line)}</td></tr>"
        for r in waits)
    appr_html = (f"<div class=sec><h3>Approval speed, last 30 days</h3>"
                 f"<p>Estimates waited <b>{W.fmt_hours(w_avg)}</b> on average for an answer"
                 f" ({w_n} decision{'s' if w_n != 1 else ''}, {w_over}% over {line:g} hours). Working hours only: "
                 f"{j.cfg.hours_start} AM to closing, Monday to Friday. The clock starts when the approver gets the estimate; "
                 f"Jimmy reminds them at {line:g} hours and hands it to {escape(j.cfg.escalation_owner.split()[0])} at "
                 f"{j.cfg.manager_escalate_hours:g}.</p>" if w_n else
                 "<div class=sec><h3>Approval speed, last 30 days</h3><p class=muted>No approval decisions yet.</p>") + (
        f"<table><tr><th>Approver</th><th class=num>Answered</th><th class=num>Avg wait</th><th class=num>Longest</th>"
        f"<th class=num>Over {line:g} hrs</th><th class=num>Passed up</th><th class=num>Waiting now</th></tr>{wr}</table>"
        if wr else "") + "</div>"

    # vendors
    try:
        cards = list(scorecard.cached(j, snap, 30).values())
    except Exception:  # noqa: BLE001
        cards = []
    vspend = sum(c.spend for c in cards)
    top = [c for c in cards if c.top_pick]
    watch = sorted([c for c in cards if c.trend == "worsening" or c.flag != "No" or c.held_over_days],
                   key=lambda c: c.score)[:5]
    vt = "".join(f"<tr><td>{escape(c.vendor)}</td><td>{escape(c.group)}</td><td class=num>{_money(c.spend)}</td>"
                 f"<td class=num>{c.score}</td><td><small>{escape(c.advice or c.trend)}</small></td></tr>"
                 for c in sorted(cards, key=lambda c: -c.spend)[:6])
    vend_html = (f"<div class=sec><h3>Vendors, last 30 days <a href='/dashboard/vendors'>full scorecard</a></h3>"
                 f"<p>Spend <b>{_money(vspend)}</b> across {len([c for c in cards if c.spend])} vendors.</p>"
                 + (f"<p>Top picks: {', '.join(escape(f'{c.vendor} ({c.group})') for c in top)}</p>" if top else "")
                 + (f"<p>Watch: {', '.join(escape(c.vendor) for c in watch)}</p>" if watch else "")
                 + (f"<table><tr><th>Vendor</th><th>Type</th><th class=num>Spend</th><th class=num>Score</th><th>Note</th></tr>{vt}</table>"
                    if vt else "<p class=muted>No vendor history yet.</p>") + "</div>")

    # team
    tl = team_load(j, snap)

    def late(n: int) -> str:
        return f"<span class='st bad'>{n}</span>" if n else ""
    tr = "".join(f"<tr><td>{escape(r['name'])}<br><small>{escape(r['role'])}</small></td><td class=num>{r['tasks']}</td>"
                 f"<td class=num>{r['urgent'] or ''}</td><td class=num>{r['asks'] or ''}</td>"
                 f"<td class=num>{late(r['late_asks'])}</td></tr>"
                 for r in tl)
    team_html = (f"<div class=sec><h3>Team: open items by person <a href='/dashboard/asks'>team asks</a></h3>"
                 f"<table><tr><th>Person</th><th class=num>On list</th><th class=num>Urgent</th><th class=num>Asks open</th>"
                 f"<th class=num>Asks overdue</th></tr>{tr}</table></div>")

    # goals
    gl = goals(j)
    now_for = {"sale": f"{d30:.1f} days" if d30 is not None else "-", "recon": _money(spend_now),
               "off track": str(len(off)), "second": f"{sq_ok}/{sq_n}" if sq_n else "-",
               "holding": _money(hold_total / len(hold)) if hold else "-"}

    def now_of(name: str) -> str:
        n = name.lower()
        if "sale" in n and "day" in n:
            return now_for["sale"]
        for k in ("off track", "second", "holding", "recon"):
            if k in n:
                return now_for[k]
        return "-"
    grows = "".join(f"<tr><td>{escape(_g(r, 'goal'))}</td><td>{escape(_g(r, 'target'))}</td><td><b>{now_of(_g(r, 'goal'))}</b></td>"
                    f"<td>{escape(_g(r, 'warning_level', 'warning'))}</td><td>{escape(_g(r, 'alert'))}</td>"
                    f"<td>{escape(_g(r, 'effective_date'))}</td></tr>" for r in gl)
    goals_html = (f"<div class=sec><h3>Goals</h3>" + (
        f"<table><tr><th>Goal</th><th>Target</th><th>Now</th><th>Warning</th><th>Alert</th><th>Since</th></tr>{grows}</table>"
        if grows else f"<p class=muted>The Goals tab of the Jimmy Lists sheet is empty. Until it's filled in, Jimmy uses "
                      f"{GOAL_DAYS} days purchase to sale and {_money(BASELINE_RECON)} recon per car as the yardsticks.</p>") + "</div>")

    # weekly partner scorecard
    ws = week_start(today)
    this, last = week_numbers(j, snap, gone, ws), week_numbers(j, snap, gone, ws - timedelta(days=7))

    def pct(w: Week) -> str:
        return f"{round(100 * w.on_time / w.steps_done)}%" if w.steps_done else "-"

    def dts(w: Week) -> str:
        return f"{w.days_to_sale:.1f}" if w.days_to_sale is not None else "-"
    wrows = [("Cars bought", str(last.bought), str(this.bought)), ("Cars sold or gone", str(last.sold), str(this.sold)),
             ("Days purchase to sale", dts(last), dts(this)),
             ("Recon approved", f"{_money(last.approved)} ({last.approvals})", f"{_money(this.approved)} ({this.approvals})"),
             ("Recon steps finished", str(last.steps_done), str(this.steps_done)),
             ("Finished on time", pct(last), pct(this)), ("Friday runs missed", str(last.slips), str(this.slips)),
             ("Texts and emails Jimmy sent", str(last.texts), str(this.texts))]
    wk = "".join(f"<tr><td>{a}</td><td class=num>{b}</td><td class=num><b>{c}</b></td></tr>" for a, b, c in wrows)
    week_html = (f"<div class=sec><h3>Weekly partner scorecard</h3><table><tr><th></th><th class=num>Last week "
                 f"({(ws - timedelta(days=7)).month}/{(ws - timedelta(days=7)).day})</th><th class=num>This week so far "
                 f"({ws.month}/{ws.day})</th></tr>{wk}</table></div>")

    v2_html = ("<div class='sec v2'><h3>Money and title (V2, coming Jan 15)</h3><p>Title Clerk queue (titles to the sale or "
               "NextGear, money received), NextGear payoffs and the weekly Grok audit, cash cars with a pay-seller-by date "
               "and who owns it, and purchase and sale verification. It lands here when V2 ships.</p></div>")

    body = (f"<div class=tiles>{tiles}</div>"
            f"<div class=sec><h3>Days from purchase to sale, by week</h3>{spark(trend, goal)}"
            f"<p class=muted style='margin:4px 0 0'>Cars that left the open list each week. Tap or hover a point for the count.</p></div>"
            f"<div class=grid2>{stage_html}{run_html}</div><div class=grid2>{hold_html}{money_html}</div>{appr_html}"
            f"<div class=grid2>{vend_html}{team_html}</div><div class=grid2>{week_html}{goals_html}</div>{v2_html}")
    return page("Owner home", f"Glenside Auto Sales · {today.strftime('%a')} {today.month}/{today.day}",
                f"<style>{CSS}</style>{body}")


# ---- activity and audit log -----------------------------------------------------------
EDIT_KINDS = {"page_action", "field_change", "profile_edit", "cover_set", "cover_ended", "cover_page_action",
              "estimate_decision", "vendor_assigned", "steps_reordered", "date_change", "move_override",
              "team_ask_created", "team_ask_answered", "team_ask_withdrawn", "comment_posted", "link_rotated", "dash_edit",
              "dash_link_rotated", "person_update", "contact_update", "opt_out", "opt_in",
              "role_change", "team_contact_edit", "person_deleted", "person_restored", "askjimmy_permission",
              "consent_request_sent", "consent_signed", "consent_withdrawn", "consent_required_changed",
              "welcome_sent"}
SIGNIN_KINDS = {"dash_signin", "dash_signout", "dash_signout_all", "dash_code_sent", "dash_code_rejected",
                "dash_denied", "dash_code_limited", "dash_code_failed"}


NOISE = {"dash_view", "run_start", "run_end", "kintone_read", "mirror_sync", "link_opened", "page_opened",
         "board_opened", "map_opened", "car_page_opened", "cover_page_opened", "auction_list_opened",
         "vendor_scorecard_opened", "owner_home_opened", "history_search", "activity_search", "car_search",
         "lists_version", "backup_done", "estimate_file"}
OLD_SHOW = {"texts": "text", "edits": "change", "signins": "signin", "all": ""}


def activity(j: "Jimmy", snap: Snapshot, show: str = "", who: str = "", days: int = 7, hq: str = "",
             start: str = "", end: str = "", actor: str = "", limit: int = 150, query: str = "") -> str:
    """The whole history log, searchable (Marc, Dec 11). hq is plain English
    (see logsearch); start/end are YYYY-MM-DD and win over days."""
    from datetime import timezone

    from . import logsearch
    from .dashboard import _what, page
    from .util import local
    kind = OLD_SHOW.get(show, show)
    pq = logsearch.parse(hq, j.today(), kind)
    days = days if days in (1, 7, 30, 90, 365) else 7

    def _date(x: str) -> date | None:
        try:
            return date.fromisoformat(x) if x else None
        except ValueError:
            return None
    d0, d1 = _date(start), _date(end)
    if pq.start:  # a date in the words wins
        d0, d1 = pq.start, pq.end
    lo = d0 or (j.today() - timedelta(days=days))
    since = datetime.combine(lo, datetime.min.time(), j.cfg.tz)
    w = (who or actor).strip().lower()
    cars = {c.id: c for c in snap.cars}

    def car_txt(ids: str) -> str:
        out = []
        for cid in [x for x in ids.split(",") if x]:
            c = cars.get(cid)
            out.append(f"{c.stock} {c.vin} {c.year} {c.make} {c.model}" if c else cid)
        return " ".join(out)

    def utc(ts: datetime) -> datetime:
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    rows: list[tuple[datetime, str, str, str, str]] = []  # ts, category, who, what, car ids
    for m in j.db.messages():
        ts = utc(m["ts"])
        if ts < since or m["direction"] == "queued":
            continue
        arrow = {"out": "Jimmy to", "in": "From", "held": "Held for"}.get(m["direction"], m["direction"])
        status = "" if m["direction"] == "held" or m.get("status") in (None, "sent", "received") else f" [{m['status']}]"
        rows.append((ts, "text", f"{arrow} {m.get('person') or m.get('from_addr') or '?'}",
                     (m.get("body") or "")[:400] + status, ",".join(m.get("car_ids") or [])))
    for e in j.db.events(since=since, not_kinds=NOISE):  # (page views etc. left out in the database)
        k = e["kind"]
        if k in NOISE:
            continue
        actor_ = e.get("actor") if e.get("actor") not in (None, "", "jimmy", "dashboard") else \
            (e.get("person") or (e.get("data") or {}).get("email") or "Jimmy")
        d = e.get("data") or {}
        if k.startswith("dash_"):
            what = _what(e)
        elif k == "field_change":
            what = f"{d.get('field', '')}: {d.get('old', d.get('before', ''))} → {d.get('new', d.get('after', ''))}"
        elif k == "role_change":
            what = (f"{e.get('person') or ''}'s role: {d.get('before', '')} → {d.get('after', '')}"
                    + ("" if d.get("active", True) else " (turned off)") + (f" ({d['why']})" if d.get("why") else ""))
        elif k == "person_deleted":
            what = f"deleted {e.get('person') or ''} ({d.get('role', '')})"
        elif k == "person_restored":
            what = f"restored {e.get('person') or ''} ({d.get('role', '')})"
        elif k == "askjimmy_permission":
            what = f"{e.get('person') or ''}'s Prompt Permission: {'on' if d.get('after') else 'off'}"
        elif k == "welcome_sent":
            what = (f"Welcome email to {e.get('person') or ''} ({d.get('role', '')}) at {d.get('to', '')}"
                    + (", with their text consent link" if d.get("consent_link") else "")
                    + (" (test mode)" if d.get("test_mode") else ""))
        elif k == "page_action":
            what = f"{d.get('page', '')} page: {d.get('action', '')}"
        else:
            bits = ", ".join(f"{a}={b}" for a, b in d.items() if a not in ("fields", "ua", "ip", "body") and b not in (None, "", []))
            what = k.replace("_", " ") + (f": {bits}" if bits else "")
            if d.get("body") and not k.startswith("message"):
                what += f": {d['body']}"
        if k.startswith("message_") and k != "message_blocked":
            continue  # already listed from the messages table
        person = e.get("person") or ""
        rows.append((utc(e["ts"]), logsearch.category(k), str(actor_) + (f" → {person}" if person and person != actor_ else ""),
                     what[:400], e.get("car_id") or ""))
    total = len(rows)
    keep = []
    for r in rows:
        day = local(j.cfg, r[0]).date()
        if d1 and day > d1:
            continue
        if w and w not in r[2].lower():
            continue
        if not logsearch.matches(pq, day, r[1], f"{r[2]} {r[3]} {car_txt(r[4])}"):
            continue
        keep.append(r)
    keep.sort(key=lambda r: r[0], reverse=True)
    if not pq.empty or w or start or end:
        j.db.log("activity_search", q=hq, kind=pq.kind, who=w, start=str(d0 or ""), end=str(d1 or ""), found=len(keep))
    limit = max(50, min(limit, 2000))
    shown = keep[:limit]

    def car_cell(ids: str) -> str:
        from . import carpage
        out = []
        for cid in [x for x in ids.split(",") if x]:
            c = cars.get(cid)
            out.append(f"<a href='{escape(carpage.path(j.cfg, c))}#history'>{escape(c.stock)}</a>" if c else escape(cid))
        return ", ".join(out)
    tr = "".join(f"<tr><td style='white-space:nowrap'><small>{local(j.cfg, ts).strftime('%a %-m/%-d %-I:%M %p')}</small></td>"
                 f"<td><span class=tag>{escape(logsearch.TYPE_LABEL.get(cat, cat).split(',')[0].split(' and ')[0])}</span></td>"
                 f"<td>{escape(who_)}</td><td>{escape(what)}</td><td>{car_cell(car)}</td></tr>"
                 for ts, cat, who_, what, car in shown)
    dopt = "".join(f"<option value={v}{' selected' if v == days else ''}>Last {v} day{'s' if v > 1 else ''}</option>"
                   for v in (1, 7, 30, 90, 365))
    extra = (f"<select name=days aria-label='Period'>{dopt}</select>"
             f"<label class=muted style='font-size:13px'>from <input type=date name=start value='{escape(start)}'></label>"
             f"<label class=muted style='font-size:13px'>to <input type=date name=end value='{escape(end)}'></label>"
             f"<input type=text name=who value='{escape(who)}' placeholder='Person or vendor' "
             f"style='font-size:14px;padding:8px;border:1px solid #ccd;border-radius:8px;max-width:180px'>")
    head = (f"<div class=card><style>{logsearch.CSS}</style>"
            + logsearch.box("/dashboard/activity", hq, pq.kind, extra=extra,
                            hint="Search: keystone estimate last week, texts to Joey yesterday, 4904…")
            + "<p class=lnote style='margin:0'>Type or tap the mic and say it. Dates like yesterday, last Tuesday, "
              "this week or 12/7 narrow the days; words like texts, estimates, moves, notes, edits or sign-ins pick "
              "the kind; every other word must appear (person, vendor, stock, VIN, what happened).</p></div>")
    note = logsearch.note(pq, len(keep), total, "/dashboard/activity") if not pq.empty else (
        f"<p class=lnote>{len(keep)} entries, newest first.</p>")
    from .util import SPEECH_JS
    rest = re.sub(r"(^|&)limit=\d+", "", query).strip("&")
    more = (rest + "&" if rest else "") + f"limit={limit + 150}"
    body = (f"{head}{note}<div class=tw><table><tr><th>When</th><th></th><th>Who</th><th>What</th><th>Car</th></tr>"
            f"{tr or '<tr><td colspan=5>Nothing matches. Try fewer words or a longer period.</td></tr>'}</table></div>"
            + (f"<p class=muted>Showing the newest {limit} of {len(keep)}. <a href='/dashboard/activity?{escape(more)}'>"
               f"Show 150 more</a> or narrow the search.</p>" if len(keep) > limit else "")
            + SPEECH_JS)
    return page("History log", "Glenside Auto Sales · every text, change, move, estimate and sign-in", body)
