"""Recon board columns: every car in recon, one column per step it is on now
(Marc, Dec 13: "mobile-first ... swipeable board columns", like his other app).

On a computer the columns sit side by side and scroll sideways. On a phone each
column is most of the screen wide and snaps into place when swiped, with the
next column peeking in from the right so it is clear there is more.

Each column shows how many cars, the open work in dollars (approved estimate,
else the estimate) and a bar for how many of them are on track. Each card shows
the car, who has it, and tags: days behind (red), no run date (yellow), days on
this step (red once past due), and its run date.

PENDING cars (Kintone Status PENDING = someone says the car is sold, not paid
yet) sit in a last "Pending sale" column so the board adds up to Kintone's
count. They are not in recon, so they never count as on or off track."""
from __future__ import annotations

from datetime import date
from html import escape
from typing import TYPE_CHECKING

from . import shell
from .models import IN_STOCK, PENDING, Car, Snapshot
from .util import fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy

READY = "Ready for sale"
PENDING_COL = "Pending sale"
# Usual order of the work; any other step type goes after these, A to Z.
ORDER = ["Check-in", "Inspection", "Transport", "Mechanical", "Parts", "BodyShop", "Body", "Glass", "Wheels",
         "Interior", "Detail", "Photos", "Final", "Final inspection"]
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
.col-bar{height:5px;background:#e6e8ec;border-radius:3px;margin:0 2px 10px;overflow:hidden}
.col-bar i{display:block;height:100%;background:#33373d;border-radius:3px}
a.ccard{display:block;position:relative;background:#fff;border:1px solid #e6e8ec;border-radius:12px;
 padding:12px 14px 10px;margin:0 0 10px;color:#1f2328;text-decoration:none;min-height:44px;
 box-shadow:0 1px 2px rgba(16,24,40,.05)}
a.ccard:hover{box-shadow:0 4px 14px rgba(16,24,40,.10)}
a.ccard.off{border-left:4px solid #c62828;padding-left:11px}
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
function upd(){var w=c.firstElementChild?c.firstElementChild.getBoundingClientRect().width+10:1;
var k=Math.round(c.scrollLeft/w);dots.forEach(function(x,i){x.classList.toggle('on',i===k)})}
c.addEventListener('scroll',upd,{passive:true});upd();})})();</script>"""


def _rank(t: str) -> tuple[int, str]:
    return (ORDER.index(t), "") if t in ORDER else (len(ORDER), t.lower())


def _initials(name: str) -> str:
    parts = [p for p in name.replace("-", " ").split() if p[:1].isalnum()]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


def _money(x: float) -> str:
    return f"${x:,.0f}"


def columns(snap: Snapshot) -> list[tuple[str, list[Car]]]:
    """(column name, its cars). A car sits under the first step still open; no open step = ready."""
    cols: dict[str, list[Car]] = {}
    for c in snap.cars:
        if c.status == PENDING:
            cols.setdefault(PENDING_COL, []).append(c)
            continue
        if c.status != IN_STOCK:
            continue
        st = c.open_steps()
        cols.setdefault(st[0].type if st else READY, []).append(c)
    last = [n for n in (READY, PENDING_COL) if n in cols]
    names = sorted((n for n in cols if n not in last), key=_rank) + last
    # off-track cars first (most days behind first), then the soonest run date
    return [(n, sorted(cols[n], key=lambda c: (c.off_track != "Yes", -c.days_behind, c.target_sale or date.max,
                                               c.stock))) for n in names]


def _card(j: "Jimmy", c: Car, q: str) -> tuple[str, float]:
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
    if pending:
        tags.append("<span class=tg>Pending</span>")
    elif c.off_track == "Yes" and c.days_behind:
        tags.append(f"<span class='tg red'>{c.days_behind}d behind</span>")
    elif c.off_track == "Yes":
        tags.append("<span class='tg red'>Off track</span>")
    if not c.target_sale and not pending:
        tags.append("<span class='tg yel'>No run date</span>")
    if s is not None and s.drop_off and s.drop_off <= j.today():
        days = (j.today() - s.drop_off).days
        late = bool(s.due and j.today() > s.due)
        tags.append(f"<span class='tg{' red' if late else ''}'>{days}d on this step</span>")
    if c.target_sale:
        tags.append(f"<span class=tg>Run {fmt_date(c.target_sale)}</span>")
    ymm = " ".join(x for x in (c.year, c.make, c.model) if x)
    html = (f"<a class='ccard{' off' if c.off_track == 'Yes' else ''}' href='{escape(carpage.path(j.cfg, c))}{q}'>"
            f"<div class=t>{escape(c.stock)} · {escape(ymm or c.vin[-6:])}</div>"
            f"<div class=s>{escape(' · '.join(sub))}</div>"
            + (f"<span class=who title='{escape(who)}'>{escape(_initials(who))}</span>" if who else "")
            + (f"<div class=amt>{_money(amt)}</div>" if amt else "")
            + (f"<div class=tags>{''.join(tags)}</div>" if tags else "") + "</a>")
    return html, amt


def html(j: "Jimmy", snap: Snapshot, q: str = "") -> str:
    cols = columns(snap)
    head = ("<div class=cols-h><h3>Cars by step</h3><small>Swipe for the next step &rsaquo;</small></div>")
    if not cols:
        return f"<style>{CSS}</style>{head}" + shell.empty(
            "car", "No cars in recon", "When a car is bought and its recon steps are added in Kintone, it shows up "
            "here under the step it is on.")
    out = []
    for name, cars in cols:
        cards, total = [], 0.0
        for c in cars:
            h, a = _card(j, c, q)
            cards.append(h)
            total += a
        on = sum(1 for c in cars if c.off_track != "Yes")
        pct = round(100 * on / len(cars)) if cars else 0
        meta = (f"<div class=col-m>Sold, waiting on payment</div>" if name == PENDING_COL else
                f"<div class=col-m>{_money(total) + ' open work · ' if total else ''}{on} of {len(cars)} on track</div>"
                f"<div class=col-bar title='{pct}% on track'><i style='width:{pct}%'></i></div>")
        out.append(f"<section class=col aria-label='{escape(NAMES.get(name, name))}'><div class=col-h>"
                   f"<b>{escape(NAMES.get(name, name))}</b><span class=n>{len(cars)}</span></div>{meta}"
                   f"{''.join(cards) or '<div class=none>No cars on this step</div>'}</section>")
    dots = "".join(f"<i{' class=on' if i == 0 else ''}></i>" for i in range(len(cols)))
    return f"<style>{CSS}</style>{head}<div class=cols>{''.join(out)}</div><div class=cols-dots>{dots}</div>{JS}"
