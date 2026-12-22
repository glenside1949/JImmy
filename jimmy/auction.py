"""The auction list (Marc, Dec 10): every car's last stop is the Manheim Auto
Auction, and on Thursday the team needs the list of cars going to Friday's
sale. A printable page at <their own Jimmy link>/auction, for any team member
(and the recon board link). On the sale-cutoff day (Thursday) Jimmy texts
drivers, managers and owners the link twice: a preview at noon and the final
list at 5 PM, before the 6 PM cutoff.
"""
from __future__ import annotations

from datetime import date, datetime
from html import escape
from typing import TYPE_CHECKING

from . import salecal, todo
from .models import IN_STOCK, LOC_AUCTION, PENDING, Car, Snapshot
from .util import AVATAR, FOOTER, fmt_date, local

if TYPE_CHECKING:
    from .engine import Jimmy

PREVIEW_HOUR, FINAL_HOUR = 12, 17


def sale_for(j: "Jimmy", today: date | None = None) -> date:
    """The next sale on or after today: today's own list stays up all through sale day."""
    today = today or j.today()
    return today if salecal.is_sale_day(today, j) else j.friday_for(today)


def cars_for(snap: Snapshot, sale: date) -> list[Car]:
    """The cars on this sale's run: the one rule for the auction list, the auction sheet, Owner home and the TV."""
    return sorted([c for c in snap.cars if c.status in (IN_STOCK, PENDING) and salecal.effective(c.target_sale) == sale],
                  key=lambda c: (not ready(c), c.stock))


def ready(c: Car) -> bool:
    """Every recon step done. A car with no steps at all isn't ready: nothing has been checked or planned."""
    return bool(c.steps) and not c.open_steps()


def _jobs_by_car(j: "Jimmy") -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for x in j.db.jobs(status=None):
        out.setdefault(str(x["car_id"]), []).append(x)
    return out


def move(j: "Jimmy", c: Car) -> tuple[str, str]:
    """The car's driver move to the auction, tracked like every other move
    (Picked up / Delivered taps on the driver's page, GPS checked). Returns
    (text, css class)."""
    to = j.cfg.auction_location
    from .speed import active, memo
    mine = memo("jobs_by_car", lambda: _jobs_by_car(j)).get(str(c.id), []) if active() \
        else j.db.jobs(status=None, car_id=c.id)
    jobs = [x for x in mine if x["to_loc"] == to and x["status"] != "cancelled"]
    jb = jobs[-1] if jobs else None
    if jb and jb["status"] == "delivered" and c.location_type != LOC_AUCTION and c.current_location:
        jb = None  # it was taken there before (an earlier sale), and has moved since: it needs a new drive
    if c.location_type == LOC_AUCTION or jb and jb["status"] == "delivered":
        when = f" {local(j.cfg, jb['delivered_ts']):%a %I:%M %p}" if jb and jb["delivered_ts"] else ""
        return f"Delivered{when}" + (f" by {jb['driver']}" if jb and jb["driver"] else ""), "yes"
    if jb and jb["status"] == "picked_up":
        when = f" {local(j.cfg, jb['picked_up_ts']):%I:%M %p}" if jb["picked_up_ts"] else ""
        return f"Picked up{when} by {jb['driver'] or '?'}, from {jb['from_loc']}", "warn"
    if jb:
        return f"Move set up: from {jb['from_loc']}, waiting for pickup", "warn"
    if not ready(c):
        return "Move is set up once recon is done", "no"
    return "Move is set up on the auction-run day", ""


CSS = """body{font-family:-apple-system,system-ui,sans-serif;margin:0;background:#fff;color:#111}
header{background:#14365d;color:#fff;padding:12px 16px}h1{margin:0;font-size:20px}header p{margin:4px 0 0;font-size:13px}
main{padding:12px;max-width:1100px;margin:auto}table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border:1px solid #ccc;padding:6px;text-align:left;vertical-align:top}th{background:#eef1f5}
.no{color:#c62828;font-weight:600}.warn{color:#a15c00;font-weight:600}.yes{color:#2e7d32;font-weight:600}.sum{margin:8px 0 12px;font-size:15px}
.print{float:right;font-size:14px;padding:6px 12px;border:1px solid #fff;border-radius:6px;background:none;color:#fff}
@media print{header{background:none;color:#000;border-bottom:2px solid #000}.print,footer,.noprint{display:none}
header img{display:none}body{font-size:11px}td,th{padding:4px}}
@media (max-width:600px){.wide{display:none}}"""

# on someone's own link (/t/<code>/auction) a phone shows each car as a card, like the dashboard does (dashboard.cardify)
PHONE_CSS = """
@media screen and (max-width:760px){table.rt,table.rt tbody,table.rt tr{display:block}table.rt tr.rh{display:none}
table.rt tr{border:1px solid #d5d9e0;border-radius:10px;margin:0 0 8px;padding:8px 12px}table.rt td{display:flex;gap:10px;border:0;padding:2px 0;font-size:14px}
table.rt td.wide,table.rt td:empty{display:none}
table.rt td[data-label]::before{content:attr(data-label);flex:0 0 34%;color:#666;font-size:12.5px;font-weight:600}}"""


def render(j: "Jimmy", snap: Snapshot, sale: date | None = None, base: str = "", csv_base: str = "",
           edit: bool = False) -> str:
    """base is the viewer's own list (/t/<code>), where drivers tap Picked up / Delivered.
    csv_base is where the video-links CSV lives (/t/<code> or /dashboard).
    edit: this viewer may move cars (runorder.py)."""
    from . import runmove, runnum, runorder
    sale = sale or sale_for(j)
    cars, nums = runorder.cars(j, snap, sale)  # Kintone's Run # (Marc, Dec 22)
    from . import nosale
    unsold = nosale.banner(j, snap, csv_base) if edit and csv_base else ""
    edit = edit and bool(csv_base) and bool(cars) and sale >= j.today()
    n_ready = sum(1 for c in cars if ready(c))
    moves = {c.id: move(j, c) for c in cars}
    from . import notthere
    n_there = sum(1 for c in cars if notthere.there(j, c))
    cut = j.cutoff_for(sale)
    from . import inspections
    last = inspections.latest(j)
    from . import pulled
    pulls = pulled.by_car(j, sale)
    flags = {k: v for k, v in pulled.by_car(j, sale, flags=True).items() if k not in pulls}
    n_ready = sum(1 for c in cars if ready(c) and c.id not in pulls)
    n_pulled = sum(1 for c in cars if c.id in pulls)
    from . import carpage, listfind
    code = csv_base.removeprefix("/t/") if base else ""  # the viewer's own link: checks can be done from the car page
    me = f"?me={code}" if code and "/" not in code else ""
    nxt = j.friday_for(sale)
    other = "".join(f"<a href='{escape(csv_base)}/auction{q}'>{label}: {fmt_date(d)}</a> " for q, label, d in (
        [("", "This run", sale_for(j))] if sale != sale_for(j) else []) + [(f"?sale={nxt.isoformat()}", "Next run", nxt)]) if csv_base else ""
    moved = runmove.notes(j, sale)
    rows = []
    for c in cars:
        pr = pulls.get(c.id)
        left = "; ".join(f"{s.type}{' at ' + s.vendor if s.vendor else ''} ({s.status.lower()}"
                         f"{', due ' + fmt_date(s.due) if s.due else ''})" for s in c.open_steps()) or ("" if c.steps else "Waiting for check-in")
        there = c.location_type == LOC_AUCTION
        fin = inspections.auction_cell(j, c, last.get(c.id, {}))  # final check + walkaround video link
        rows.append(f"<tr{listfind.attrs(c, left)}{runorder.row_attrs(c.id, c.stock) if edit else ''}>"
                    f"<td class=ron>{runorder.cell(nums[c.id], c.stock) if edit else escape(nums[c.id])}</td><td><a href='{escape(carpage.path(j.cfg, c) + me)}'><b>{escape(c.stock)}</b></a>{runmove.button(c) if edit else ''}</td><td class=wide>{escape(c.vin)}</td>"
                    f"<td>{escape(c.year)}</td><td>{escape(c.make)}</td><td>{escape(c.model)}</td><td>{escape(c.color)}</td>"
                    f"<td>{escape(c.current_location or 'Unknown')}{' ✓' if there else ''}</td>"
                    + (f"<td class=no>PULLED: {escape(pr['reason'])}</td>" if pr else
                       f"<td class=warn>{'Ready' if ready(c) else 'Not ready'}. FLAGGED, may need pulling: "
                       f"{escape(flags[c.id]['reason'])}</td>" if c.id in flags else
                       f"<td class={'yes' if ready(c) else 'no'}>{'Ready' if ready(c) else 'Not ready'}</td>") +
                    f"<td>{escape(left)}{f'<small class=rmnote>{escape(moved[c.id])}</small>' if c.id in moved else ''}</td><td class={fin[1]}>{fin[0]}</td>"
                    f"<td class={moves[c.id][1]}>{escape(moves[c.id][0])}</td>"
                    f"<td class=wide></td></tr>")
    j.db.log("auction_list_opened", sale=sale.isoformat(), cars=len(cars))
    return ("<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Auction list {sale:%m/%d/%Y}</title><style>{CSS}</style></head><body><header>"
            "<button class=print onclick='window.print()'>Print</button>"
            f"{AVATAR}<h1>Run list, {escape(j.cfg.auction_location)}: sale {fmt_date(sale)}{escape(salecal.week_note(sale))}</h1>"
            f"<p>Glenside Auto Sales · cars due there by {fmt_date(cut)} 6 PM · "
            f"as of {local(j.cfg, j.now()):%a %m/%d %I:%M %p}</p></header><main>{unsold}"
            f"<div class=sum><b>{len(cars)}</b> car{'s' if len(cars) != 1 else ''} · "
            f"<span class=yes>{n_ready} ready</span> · <span class=no>{len(cars) - n_ready - n_pulled} not ready</span> · "
            + (f"<span class=no>{n_pulled} PULLED from this run</span> · " if n_pulled else "") +
            f"<b>{n_there}</b> at the auction</div>"
            + (f"<p class=noprint style='font-size:14px'><a href='{escape(csv_base)}/auction/missing?sale={sale.isoformat()}'>"
               f"<b>Not at the auction yet: {len(notthere.split(j, snap, sale)['away'])}</b></a>: where each one is and what's "
               "holding it up.</p>" if cars and csv_base else "")
            + (f"<p class=noprint style='font-size:14px'><a href='{escape(csv_base)}/auction/videos.csv?sale={sale.isoformat()}'>"
               "⬇ Download walkaround video links (CSV)</a>: stock, VIN, car and its public video link, "
               "for the auction listing.</p>" if cars and csv_base else "")
            + (f"<p class=noprint style='font-size:14px'>Drivers: tap <b>Picked up</b> and <b>Delivered</b> on "
               f"<a href='{escape(base)}'>your Jimmy list</a> at the car, same as every other move.</p>" if base else "")
            + runnum.note(j, cars, nums)
            + (f"<p class=noprint style='font-size:14px'>{other}</p>" if other else "")
            + (listfind.table_box() if cars else "")
            + (runorder.bar(sale, f"{csv_base}/auction/order", sum(not n for n in nums.values()))
               + runmove.dialog(j, sale, f"{csv_base}/auction/date") if edit else runmove.CSS if moved else "")
            + ("<div class=lflist><table><tr><th>Run #</th><th>Stock</th><th class=wide>VIN</th><th>Year</th><th>Make</th>"
               "<th>Model &amp; Trim</th><th>Color</th><th>Now at</th><th>Ready?</th><th>Still to do</th><th>Final check / walkaround video</th>"
               "<th>Move to auction</th>"
               f"<th class=wide>Driver / notes</th></tr>{''.join(rows)}</table></div>"
               if cars else "<p>No cars have this sale as their Target Run Date.</p>")
            + pulled_list(j, sale, pulls, {c.id for c in cars})
            + f"</main>{FOOTER}{listfind.JS}{runorder.JS + runmove.JS if edit else ''}</body></html>")


def pulled_list(j: "Jimmy", sale: date, pulls: dict, shown: set) -> str:
    """Cars pulled from this run whose Target Run Date already moved (so they're not in the table)."""
    from . import pulled
    rows = [r for cid, r in pulls.items() if cid not in shown]
    if not rows:
        return ""
    items = "".join(f"<li><b>{escape(r['stock'])}</b> {escape(r.get('car', ''))}: <span class=no>{escape(r['reason'])}</span>"
                    + (f" ({escape(r['note'])})" if r.get("note") else "")
                    + f", pulled by {escape(r.get('by') or '?')} · {pulled.told_html(j, r)}</li>" for r in rows)
    return f"<h3>Pulled from this run ({len(rows)})</h3><ul style='font-size:14px'>{items}</ul>"


def notify(j: "Jimmy", snap: Snapshot) -> None:
    """Thursday texts with each person's own link to the list."""
    today = j.today()
    sale = sale_for(j, today)
    if today != j.cutoff_for(sale):
        return
    hour = local(j.cfg, j.now()).hour
    which = "final" if hour >= FINAL_HOUR else "preview" if hour >= PREVIEW_HOUR else None
    if which is None:
        return
    key = f"auction_list:{which}:{sale}"
    if j.db.already_sent(key):
        return
    j.db.mark_sent(key)
    from .roles import tagged as _tagged
    cars = cars_for(snap, sale)
    not_ready = [c for c in cars if not ready(c)]
    people = [p for p in snap.team if p.contact_status != "Inactive"
              and (p.role.lower() in ("driver", "manager", "owner") or _tagged(p, "Driver"))]
    for p in people:
        link = todo.page_link(j.cfg, p.name, j.db) + "/auction"
        body = (f"Jimmy at Glenside Auto Sales: {'final ' if which == 'final' else ''}auction list for "
                f"{fmt_date(sale)} at {j.cfg.auction_location}: {len(cars)} car{'s' if len(cars) != 1 else ''}, "
                f"{len(cars) - len(not_ready)} ready" + (f", {len(not_ready)} NOT ready" if not_ready else "")
                + f". {link}")
        j._send(p, body, kind="auction_list", cars=cars)
    j.db.log("auction_list_sent", which=which, sale=sale.isoformat(), cars=len(cars), not_ready=len(not_ready),
             to=[p.name for p in people])
