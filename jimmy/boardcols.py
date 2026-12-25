"""Recon board columns: every car in recon, one column per step it is on now
(Marc, Dec 13: "mobile-first ... swipeable board columns", like his other app).

On a computer the columns sit side by side and scroll sideways. On a phone each
column is most of the screen wide and snaps into place when swiped, with the
next column peeking in from the right so it is clear there is more.

Each column shows how many cars, the open work in dollars (approved estimate,
else the estimate) and a bar for how many of them are on track. Each card shows
stock, the car, who has it, a status mark (red "!" off track, amber "!" at risk,
green check on track; see status()), and tags: days behind, no run date, days in
step (amber due today or tomorrow, red past due), days in stock (amber at 12, red
at 20) and its run date. Each column header says how many need attention, with a
green/amber/red bar.

A manager on a computer can drag a card to another column (jimmy/boardmove.py): a box says what the
move does before anything is saved, and kinds of work with no cars show as narrow empty columns.

PENDING cars (Kintone Status PENDING = someone says the car is sold, not paid
yet) sit in a last "Pending sale" column so the board adds up to Kintone's
count. They are not in recon, so they never count as on or off track."""
from __future__ import annotations

from datetime import date
from html import escape
from typing import TYPE_CHECKING

from . import salecal, shell
from .models import IN_STOCK, PENDING, Car, Snapshot

if TYPE_CHECKING:
    from .engine import Jimmy

READY = "Ready for sale"
# A car with no recon steps at all (Kintone has none and Jimmy added none) is NOT ready: nobody has
# checked it in or planned its work yet (Marc, Dec 18: "It's showing all of my cars are ready for the sale").
NO_STEPS = "Waiting for check-in"
PENDING_COL = "Pending sale"
# Usual order of the work; any other step type goes after these, A to Z.
ORDER = ["Check-in", "Inspection", "Transport", "Mechanical", "Parts", "BodyShop", "Body", "PDR", "Glass", "Wheels",
         "Interior", "Upholstery", "Detail", "Photos", "Final", "Final inspection"]
NAMES = {"BodyShop": "Body shop"}

CSS = """
.cols-h{display:flex;align-items:baseline;justify-content:space-between;gap:10px;margin:18px 2px 8px}
.cols-h h3{margin:0}.cols-h small{color:#6b7280;font-size:13px}
.cols{display:flex;gap:14px;overflow-x:auto;scroll-snap-type:x mandatory;-webkit-overflow-scrolling:touch;
 padding:2px 2px 14px;margin:0 -2px;overscroll-behavior-x:contain;scrollbar-width:thin}
.col{flex:0 0 290px;scroll-snap-align:start;min-width:0}
.col-h{display:flex;align-items:center;gap:8px;padding:4px 2px 0}
.col-h b{font-size:16px;flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#1f2328}
.col-h .n{background:#e6e8ec;color:#33373d;border-radius:999px;padding:3px 10px;font-size:13px;font-weight:700}
.col-m{color:#6b7280;font-size:14px;margin:2px 2px 6px}
.col-m.att{color:#c62828;font-weight:700}.col-m.ok{color:#1e6b3a;font-weight:600}
.col-h{border-left:4px solid #9aa1ab;padding-left:8px}.col.g .col-h{border-left-color:#2e7d32}
.col.y .col-h{border-left-color:#e0a000}.col.r .col-h{border-left-color:#c62828}
.col-bar{height:6px;background:#e6e8ec;border-radius:3px;margin:2px 2px 10px;overflow:hidden;display:flex;gap:2px}
.col-bar i{display:block;height:100%}.col-bar i.g{background:#2e7d32}.col-bar i.y{background:#e0a000}.col-bar i.r{background:#c62828}
a.ccard{display:block;position:relative;background:#fff;border:1px solid #e6e8ec;border-radius:12px;
 padding:12px 14px 10px;margin:0 0 10px;color:#1f2328;text-decoration:none;min-height:44px;
 box-shadow:0 1px 2px rgba(16,24,40,.05)}
a.ccard:hover{box-shadow:0 4px 14px rgba(16,24,40,.10)}
a.ccard.off{border:1.5px solid #e2a19b;border-left:4px solid #c62828;padding-left:11px}
a.ccard.risk{border-left:4px solid #e0a000;padding-left:11px}
.ccard .hd{display:flex;align-items:center;gap:8px;padding:0 42px 6px 0;margin:0 0 6px;border-bottom:1px solid #f0f1f3}
.ccard .stk{font-weight:800;font-size:13.5px;letter-spacing:.03em;color:#33373d}
.ccard .mk{width:22px;height:22px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;
 font-size:13px;font-weight:800;color:#fff;flex:none}.ccard .mk.off{background:#c62828}.ccard .mk.risk{background:#e0a000}
.ccard .mk.on{background:#e7f5ec;color:#1e6b3a}.ccard .why{color:#b3261e;font-weight:600}.ccard.risk .why{color:#8a5a00}
.ccard .t{font-weight:700;font-size:15.5px;line-height:1.3;padding-right:42px}
.ccard .s{color:#6b7280;font-size:13.5px;margin-top:2px;padding-right:42px}
.ccard .who{position:absolute;right:12px;top:12px;width:32px;height:32px;border-radius:50%;background:#33373d;
 color:#fff;font-size:12px;font-weight:700;display:flex;align-items:center;justify-content:center}
.ccard .amt{font-weight:700;font-size:15px;margin-top:6px}
.ccard .tags{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.ccard .tg{font-size:12.5px;font-weight:600;border-radius:999px;padding:3px 9px;border:1px solid #e3e6ea;
 background:#f5f6f8;color:#33373d}
.ccard .tg.red{background:#fdecea;border-color:#f6c9c4;color:#b3261e}
.ccard .tg.yel{background:#fff8e1;border-color:#f1e2a8;color:#6d4c00}
.ccard .tg.blu{background:#e8f0fe;border-color:#c6d8fb;color:#1a4fb5}
.ccard .tg.grn{background:#e7f5ec;border-color:#bfe3cb;color:#1e6b3a}
.col .none{border:1px dashed #d5d9e0;border-radius:12px;padding:18px 12px;text-align:center;color:#6b7280;font-size:14px}
.cols-dots{display:none}
/* computers: the board uses the whole screen, and narrower columns fit more steps on it (Marc, Dec 25) */
@media screen and (min-width:761px){
 main:has(.cols){max-width:none;padding-left:20px;padding-right:20px}
 .col{flex:1 0 230px;max-width:340px}
}
@media screen and (max-width:760px){
 .col{flex-basis:84vw}
 .cols{gap:10px;scroll-padding-left:2px}
 .cols-dots{display:flex;justify-content:center;gap:6px;margin:-4px 0 10px}
 .cols-dots i{width:7px;height:7px;border-radius:50%;background:#d5d9e0}
 .cols-dots i.on{background:#33373d;width:18px;border-radius:4px}
}
"""

# keeps the dots under the columns in step with the swipe
JS = """<script>(function(){document.querySelectorAll('.cols').forEach(function(c){
var d=c.nextElementSibling;if(!d||!d.classList.contains('cols-dots'))return;var dots=d.querySelectorAll('i');
function upd(){var f=c.querySelector('.col:not(.empty)'),w=f?f.getBoundingClientRect().width+10:1;
var k=Math.round(c.scrollLeft/w);dots.forEach(function(x,i){x.classList.toggle('on',i===k)})}
c.addEventListener('scroll',upd,{passive:true});upd();})})();</script>"""


def _rank(t: str) -> tuple[int, str]:
    return (ORDER.index(t), "") if t in ORDER else (len(ORDER), t.lower())


def _initials(name: str) -> str:
    parts = [p for p in name.replace("-", " ").split() if p[:1].isalnum()]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


def _money(x: float) -> str:
    return f"${x:,.0f}"


# ---- on track, at risk or off track, and days sitting (Marc, Dec 16: "should our tiles have something like
# this. Like if it's on track or days sitting") ---------------------------------------------------------------
ON, RISK, OFF = "on", "risk", "off"
WORDS = {ON: "On track", RISK: "At risk", OFF: "Off track"}
STOCK_WARN, STOCK_BAD = 12, 20  # days in stock: amber at the 12-day goal, red at 20 (Marc's goal: 26-28 down to 12)


def step_now(c: Car):
    st = c.open_steps()
    return st[0] if st else None


def step_due(s) -> date | None:
    """When this step has to be done: its due date, else the date planned back from the Target Run Date."""
    return (s.due or s.planned_due) if s is not None else None


def status(j: "Jimmy", c: Car) -> tuple[str, str]:
    """(on / risk / off, why). Off = Jimmy already has the car off track (behind its Target Run Date).
    At risk = not off yet, but its step is past due, due today or due tomorrow. A car with no Target Run Date keeps its own
    yellow "No run date" tag and doesn't count here (Marc's Kintone has many such cars today: they'd swamp it)."""
    if c.status == PENDING:
        return ON, ""
    if c.off_track == "Yes":
        return OFF, (f"{c.days_behind} days behind" if c.days_behind else "Behind its Target Run Date")
    s, today = step_now(c), j.today()
    due = step_due(s)
    if due is not None and due <= today:
        # the car itself isn't behind its Target Run Date yet (that's Jimmy's off track), so: at risk
        return RISK, ("Step past due" if due < today else "Step due today")
    if due is not None and (due - today).days <= 1:
        return RISK, "Step due tomorrow"
    return ON, ""


def days_in_step(j: "Jimmy", c: Car) -> int | None:
    s = step_now(c)
    if s is None or not s.drop_off or s.drop_off > j.today():
        return None
    return (j.today() - s.drop_off).days


def days_in_stock(j: "Jimmy", c: Car) -> int | None:
    if not c.purchase_date or c.purchase_date > j.today():
        return None
    return (j.today() - c.purchase_date).days


def step_tone(j: "Jimmy", c: Car) -> str:
    due, today = step_due(step_now(c)), j.today()
    if due is None:
        return ""
    return "red" if due < today else ("yel" if (due - today).days <= 1 else "")


def stock_tone(n: int | None) -> str:
    return "" if n is None else ("red" if n >= STOCK_BAD else ("yel" if n >= STOCK_WARN else ""))


def columns(snap: Snapshot) -> list[tuple[str, list[Car]]]:
    """(column name, its cars). A car sits under the first step still open; every step done = ready;
    no steps at all = "Waiting for check-in" (first column), never ready."""
    cols: dict[str, list[Car]] = {}
    for c in snap.cars:
        if c.status == PENDING:
            cols.setdefault(PENDING_COL, []).append(c)
            continue
        if c.status != IN_STOCK:
            continue
        st = c.open_steps()
        cols.setdefault(st[0].type if st else (READY if c.steps else NO_STEPS), []).append(c)
    first = [NO_STEPS] if NO_STEPS in cols else []
    last = [n for n in (READY, PENDING_COL) if n in cols]
    names = first + sorted((n for n in cols if n not in last and n not in first), key=_rank) + last
    # off-track cars first (most days behind first), then the soonest run date
    return [(n, sorted(cols[n], key=lambda c: (c.off_track != "Yes", -c.days_behind, c.target_sale or date.max,
                                               c.stock))) for n in names]


def _card(j: "Jimmy", c: Car, q: str, pulls: dict | None = None) -> tuple[str, float]:
    from . import carpage
    st = c.open_steps()
    s = st[0] if st else None
    who = (s.vendor or s.owner) if s else ""
    amt = 0.0
    if s is not None:
        amt = float(s.approved_estimate if s.approved_estimate is not None else (s.estimate or 0) or 0)
    sub = []
    if s is not None:
        sub.append(s.vendor or (f"{s.owner}" if s.owner else "Not assigned"))
    elif c.current_location:
        sub.append(c.current_location)
    tags = []
    if s is not None:  # the vendor's job status, coloured (jimmy/jobstatus.py)
        from . import jobstatus
        tags.append(jobstatus.tag(j, jobstatus.current(j, c, s)))
    pending = c.status == PENDING
    lvl, why = status(j, c)
    if pulls and c.id in pulls:  # pulled from this week's run: the reason on the tile (Marc, Dec 21)
        from . import pulled
        tags.insert(0, pulled.tile_tag(pulls[c.id]))
    if pending:
        tags.append("<span class=tg>Pending</span>")
    elif c.off_track == "Yes" and c.days_behind:
        tags.append(f"<span class='tg red'>{c.days_behind}d behind</span>")
    if not c.target_sale and not pending:
        tags.append("<span class='tg yel'>No run date</span>")
    from . import knownissues  # known issues left not fixed at the final check (Marc, Dec 17)
    dis = knownissues.board_tag(j, c)
    if dis:
        tags.append(dis)
    dstep, dstock = days_in_step(j, c), days_in_stock(j, c)
    if dstep is not None:
        tone = step_tone(j, c)
        tags.append(f"<span class='tg{' ' + tone if tone else ''}' title='Days on this step'>{dstep}d in step</span>")
    if dstock is not None and not pending:
        tone = stock_tone(dstock)
        tags.append(f"<span class='tg{' ' + tone if tone else ''}' title='Days since purchase'>{dstock}d in stock</span>")
    if c.target_sale:
        tags.append(f"<span class=tg>Run {salecal.short(c.target_sale)}</span>")
    from . import checkinimport
    if checkinimport.is_imported(c):  # old Kintone check-in vs Jimmy's check-in (Marc, Dec 17)
        tags.append(checkinimport.TAG)
    ymm = " ".join(x for x in (c.year, c.make, c.model) if x)
    mark = "" if pending else (f"<span class='mk {lvl}' title='{escape(WORDS[lvl] + (': ' + why if why else ''), quote=True)}' "
                               f"aria-label='{escape(WORDS[lvl], quote=True)}'>{'!' if lvl != ON else '&#10003;'}</span>")
    car_attr = "" if pending else f" data-car='{escape(c.id, quote=True)}'"
    html = (f"<a class='ccard {lvl}'{car_attr} href='{escape(carpage.path(j.cfg, c))}{q}'>"
            f"<div class=hd><span class=stk>STK {escape(c.stock)}</span>{mark}</div>"
            f"<div class=t>{escape(ymm or c.vin[-6:])}</div>"
            f"<div class=s>{escape(' · '.join(sub))}"
            + (f" <span class=why>· {escape(why)}</span>" if why and lvl == RISK else "") + "</div>"
            + (f"<span class=who title='{escape(who)}'>{escape(_initials(who))}</span>" if who else "")
            + (f"<div class=amt>{_money(amt)}</div>" if amt else "")
            + (f"<div class=tags>{''.join(tags)}</div>" if tags else "") + "</a>")
    return html, amt


def html(j: "Jimmy", snap: Snapshot, q: str = "", move: str = "") -> str:
    """move = where a dragged card posts to ("" = this viewer can't move cars)."""
    from . import boardmove
    cols = columns(snap)
    head = ("<div class=cols-h><h3>Cars by step</h3><small class=touch>Swipe for the next step &rsaquo;</small>"
            f"<small class=mouse>{boardmove.HINT if move else ''}<span class=arr>"
            "<button type=button data-dir=left aria-label='Steps to the left'>&lsaquo;</button>"
            "<button type=button data-dir=right aria-label='Steps to the right'>&rsaquo;</button></span></small></div>")
    if not cols:
        return f"<style>{CSS}</style>{head}" + shell.empty(
            "car", "No cars in recon", "When a car is bought and its recon steps are added in Kintone, it shows up "
            "here under the step it is on.")
    out = []
    from . import pulled
    pulls = pulled.by_car(j, pulled.current_sale(j), flags=True)
    if move:  # places to drop a car on work no car is on now (computer only, hidden on a phone)
        have = {n for n, _ in cols}
        middle = [(n, cs) for n, cs in cols if n not in (NO_STEPS, READY, PENDING_COL)]
        middle += [(t, []) for t in boardmove.add_types(j, snap) if t not in have]
        cols = ([x for x in cols if x[0] == NO_STEPS] + sorted(middle, key=lambda x: _rank(x[0]))
                + ([x for x in cols if x[0] == READY] or [(READY, [])]) + [x for x in cols if x[0] == PENDING_COL])
    for name, cars in cols:
        if not cars:
            out.append(f"<section class='col empty' data-to='{escape(name, quote=True)}' aria-label='{escape(NAMES.get(name, name), quote=True)}'>"
                       f"<div class=col-h><b>{escape(NAMES.get(name, name))}</b><span class=n>0</span></div>"
                       "<div class=none>No cars</div></section>")
            continue
        cards, total = [], 0.0
        for c in cars:
            h, a = _card(j, c, q, pulls)
            cards.append(h)
            total += a
        lv = [status(j, c)[0] for c in cars]
        n_on, n_risk, n_off = lv.count(ON), lv.count(RISK), lv.count(OFF)
        need = n_risk + n_off

        def seg(n: int, cls: str) -> str:
            return f"<i class={cls} style='width:{100 * n / len(cars):.1f}%'></i>" if n else ""
        meta = ("<div class=col-m>Sold, waiting on payment</div>" if name == PENDING_COL else
                "<div class='col-m att'>No check-in or recon steps yet</div>" if name == NO_STEPS else
                ("<div class='col-m att'>&#9888; " + f"{need} need{'s' if need == 1 else ''} attention</div>" if need else
                 "<div class='col-m ok'>All on track</div>")
                + (f"<div class=col-m>{_money(total)} open work</div>" if total else "")
                + f"<div class=col-bar title='{n_on} on track, {n_risk} at risk, {n_off} off track'>"
                  f"{seg(n_on, 'g')}{seg(n_risk, 'y')}{seg(n_off, 'r')}</div>")
        tone = "" if name in (READY, PENDING_COL, NO_STEPS) else (" r" if n_off else (" y" if n_risk else " g"))
        out.append(f"<section class='col{tone}{' nodrop' if name in (NO_STEPS, PENDING_COL) else ''}' data-to='{escape(name, quote=True)}' aria-label='{escape(NAMES.get(name, name))}'><div class=col-h>"
                   f"<b>{escape(NAMES.get(name, name))}</b><span class=n>{len(cars)}</span></div>{meta}"
                   f"{''.join(cards) or '<div class=none>No cars on this step</div>'}</section>")
    dots = "".join(f"<i{' class=on' if i == 0 else ''}></i>" for i in range(sum(1 for _, cs in cols if cs)))
    attr = f" data-move='{escape(move, quote=True)}'" if move else ""
    return (f"<style>{CSS}{boardmove.CSS}</style>{head}<div class=cols{attr}>{''.join(out)}</div><div class=cols-dots>{dots}</div>{JS}"
            f"{boardmove.JS}")
