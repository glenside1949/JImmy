"""Recon dashboard: every car against its Target Run Date (Marc, Dec 10:
"Any car off track will be tracked in the dashboard"). Private link for the
partners and managers: /t/<board code> (same kind of link as the to-do pages)."""
from __future__ import annotations

from collections import Counter
from html import escape
from typing import TYPE_CHECKING

from . import boardcols, carpage, priority, shell, todo
from .models import IN_STOCK, PENDING, Snapshot
from .util import AVATAR, FOOTER, SPEECH_JS, fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy

BOARD = "__board__"


def link(j: "Jimmy") -> str:
    return todo.page_link(j.cfg, BOARD, j.db)


def render(j: "Jimmy", snap: Snapshot, me: str = "", msg: str = "", can_move: bool = False, quiet: bool = False) -> str:
    """me = a manager's own list code when they open the board from their list:
    the search box and car links then open car pages they can edit. can_move: they are a manager
    or owner, so they can drag cars between the steps (boardmove.py)."""
    from . import crtrack, inspections, notthere, pulled, salecal, search, teamasks
    base = f"/t/{me}" if me else link(j)
    q = f"?me={escape(me)}" if me else ""
    cars = [c for c in snap.cars if c.status == IN_STOCK]
    n_pending = sum(1 for c in snap.cars if c.status == PENDING)  # sold, not paid yet: shown, not in recon
    off = sorted([c for c in cars if c.off_track == "Yes"], key=lambda c: (-c.days_behind, c.stock))
    no_date = [c for c in cars if not c.target_sale]
    by_run = Counter(salecal.effective(c.target_sale, j) for c in cars if c.target_sale)
    on = len(cars) - len(off)
    n_in = len(inspections.waiting(j, snap, inspections.CHECKIN))
    n_fin = len(inspections.waiting(j, snap, inspections.FINAL))
    from . import jobstatus
    n_wait = len(jobstatus.waiting_on_us(j, snap))
    rows = []
    for c in off:
        late_steps = [s for s in c.open_steps() if s.planned_due and (s.due or s.planned_due) >= s.planned_due]
        owner = next((s.owner for s in c.open_steps() if s.owner), "")
        rows.append(f"<tr><td><a href='{escape(carpage.path(j.cfg, c))}{q}'><b>{escape(c.stock)}</b></a><br><small>{escape(f'{c.year} {c.make} {c.model}' + (f' · {c.color}' if c.color else ''))}</small></td>"
                    f"<td>{salecal.short(c.target_sale, j) if c.target_sale else '<b>none</b>'}</td>"
                    f"<td>{fmt_date(c.est_ready_date)}</td><td>{c.days_behind or ''}</td>"
                    f"<td>{escape(c.off_track_reason)}</td><td>{escape(owner)}</td></tr>")
    runs = "".join(f"<li>{salecal.short(d, j)}: {n} car{'s' if n != 1 else ''}, driven to {escape(j.cfg.auction_location)} "
                   f"by {fmt_date(j.cutoff_for(d))}</li>" for d, n in sorted(by_run.items()) if d >= j.today())
    css = ("body{font-family:-apple-system,system-ui,sans-serif;margin:0;background:#f4f5f7}"
           "header{background:#14365d;color:#fff;padding:14px 16px}h1{margin:0;font-size:20px}"
           "main{padding:12px;max-width:1100px;margin:auto}.k{display:flex;gap:10px;flex-wrap:wrap}"
           ".k div{background:#fff;border-radius:10px;padding:12px 16px;min-width:130px}"
           ".k b{display:block;font-size:26px}.bad b{color:#c62828}.warn b{color:#a15c00}.k a{text-decoration:none}table{border-collapse:collapse;width:100%;"
           "background:#fff;border-radius:10px;overflow:hidden;margin-top:12px;font-size:14px}"
           + priority.BOARD_CSS + "td,th{padding:8px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}th{background:#eef1f5}"
           + search.BOX_CSS)
    if not quiet:  # (the background copy: nobody opened it)
        j.db.log("board_opened")
    return (f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Jimmy: recon board</title><style>{css}</style></head><body><header>{AVATAR}<h1>Recon vs Target Run "
            f"Date</h1><div>Glenside Auto Sales · {fmt_date(j.today())} · "
            f"<a style='color:#fff' href='{escape(base)}/vendors'>vendor scorecard</a> · "
            f"<a style='color:#fff' href='{escape(link(j))}/map'>inventory map</a> · "
            f"<a style='color:#fff' href='{escape(link(j))}/auction'>auction list</a> · "
            f"<a style='color:#fff' href='{escape(base)}/people'>people and roles</a></div></header><main>{search.box(base + '/search')}"
            f"<div class=k><div><b>{len(cars)}</b>cars in recon</div>"
            + (f"<div><b>{n_pending}</b>pending sale</div>" if n_pending else "") + f"<div><b>{on}</b>on track</div>"
            f"<div class=bad><b>{len(off)}</b>off track</div><div class=bad><b>{len(no_date)}</b>no run date</div>"
            f"<div class=warn><a href='#waiting'><b>{n_in}</b></a>waiting for check-in</div>"
            f"<div class=warn><a href='#waiting'><b>{n_fin}</b></a>waiting for final check</div>"
            + (f"<div class=bad><a href='#waitingonus'><b>{n_wait}</b></a>vendors waiting on us</div>" if n_wait else "")
            + pulled.board_tile(j, snap)  # pulled from this week's run, with the reasons (Marc, Dec 21)
            + notthere.board_tile(j, snap, base)  # cars due at the auction that aren't there (Marc, Dec 21)
            + crtrack.board_tile(j, snap, bool(me))  # cars on this sale's run that need a CR (Marc, Dec 22)
            + "</div>"
            + (f"<p style='background:#e8f5e9;color:#1b5e20;padding:10px;border-radius:8px'>{escape(msg)}</p>" if msg else "")
            + pulled.board_card(j, snap, q, base, me)
            + f"{boardcols.html(j, snap, q, f'/t/{me}/move' if me and can_move else '')}{jobstatus.board_html(j, snap, q)}"
            f"{priority.board_html(j, snap, q)}<h3>Off track</h3>"
            + (f"<table><tr><th>Car</th><th>Target run</th><th>Projected ready</th><th>Days behind</th>"
               f"<th>Why</th><th>Manager</th></tr>{''.join(rows)}</table>" if rows else
               shell.empty("check", "Every car is on track", "No car is behind its Target Run Date right now.", good=True))
            + f"<div id=waiting>{inspections.board_html(j, snap, q)}</div>"
            + teamasks.board_html(j, snap, q)
            + _out_today(j, me)
            + f"<h3>Cars by run date</h3><ul>{runs or '<li>None scheduled</li>'}</ul></main>{FOOTER}{SPEECH_JS}"
            + shell.staff_extras() + "</body></html>")


def _out_today(j: "Jimmy", me: str) -> str:
    """Who is out and who covers them (managers set it up from their list)."""
    from . import cover
    rows = cover.active(j)
    if not rows and not me:
        return ""
    items = "".join(f"<li>{escape(r['absent'])}: covered by <b>{escape(r['cover'])}</b> {cover.until_text(r)}</li>"
                    for r in rows if not r["permanent"])
    perm = [r for r in rows if r["permanent"]]
    if perm:
        items += "".join(f"<li>{escape(r['absent'])}: handed to <b>{escape(r['cover'])}</b> for good</li>"
                         for r in perm[-3:])
    link = f" <a href='/t/{escape(me)}/cover'>Set up or change</a>" if me else ""
    return f"<h3>Who's covering</h3><ul>{items or '<li>Nobody is out today.</li>'}</ul>{link}"
