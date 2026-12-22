"""Not at the auction yet (Marc, Dec 21: "We also need a list that show how many cars due to the auction are
not there yet").

Office > Not at auction yet (/dashboard/auction/missing), and /t/<code>/auction/missing from anyone's own Jimmy
list or the board link. The cars are the auction list's own (auction.cars_for: Target Run Date = this sale), minus
the ones pulled from the run, minus the ones already at Manheim Auto Auction. The big number is how many are left,
and each car is in one of three groups:

* Ready, needs a ride    every recon step is done and nobody has picked it up
* On the way             a driver tapped Picked up, or its location says it's in transit to the auction
* Still being worked on  recon steps left, or not checked in yet

"There" means the car's location in Jimmy is the auction. Our own Manheim lot doesn't count, and neither does
another auction. A location that only came from Kintone's old Vehicle Location is marked "not confirmed".

"It's there" (one car, or tick several) is the same move as Fix car locations (fixloc.move): saved with the
person's name. Anyone on the team may; vendors never see this page; the shared board link only looks.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import quote

from fastapi import Request

from . import auction, fixloc, salecal
from .models import LOC_AUCTION
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Snapshot

READY, WAY, WORK = "ready", "way", "work"
GROUPS = [(READY, "Ready, needs a ride", "Recon is done. These only need a driver."),
          (WAY, "On the way", "A driver has picked these up."),
          (WORK, "Still being worked on", "Recon isn't finished, so these can't go yet.")]


def there(j: "Jimmy", c: "Car") -> bool:
    """The car is at our auction: not our Manheim lot, and not some other auction."""
    if c.location_type != LOC_AUCTION:
        return False
    loc = (c.current_location or "").strip().lower()
    return (loc in ("", "auction", j.cfg.auction_location.lower()) or "manheim auto auction" in loc
            or loc.split()[0].strip(",-:") == "maa")


def split(j: "Jimmy", snap: "Snapshot", sale: date | None = None) -> dict[str, Any]:
    """The sale's cars: due (not pulled), there, away (not there yet) and each away car's group."""
    from . import pulled
    sale = sale or auction.sale_for(j)
    pulls = pulled.by_car(j, sale)
    run = auction.cars_for(snap, sale)
    due = [c for c in run if c.id not in pulls]
    away = [c for c in due if not there(j, c)]
    riding = {str(x["car_id"]) for x in j.db.jobs(status="picked_up") if x["to_loc"] == j.cfg.auction_location}
    to = f"in transit to {j.cfg.auction_location}".lower()
    group = {c.id: WAY if str(c.id) in riding or (c.current_location or "").lower() == to
             else READY if auction.ready(c) else WORK for c in away}
    return {"sale": sale, "due": due, "there": [c for c in due if there(j, c)], "away": away, "group": group,
            "pulled": len(run) - len(due)}


def _n(n: int, word: str = "car") -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# ---- links and counts on other pages --------------------------------------------------------------
def board_tile(j: "Jimmy", snap: "Snapshot", base: str) -> str:
    """The recon board's tile. Nothing when no car is due."""
    d = split(j, snap)
    if not d["due"]:
        return ""
    n = len(d["away"])
    return (f"<div class={'warn' if n else 'ok'}><a href='{escape(base)}/auction/missing'><b>{n}</b></a>not at auction yet"
            f"<small style='display:block;color:#555;font-size:12px;margin-top:2px'>{_n(len(d['due']))} due for "
            f"{escape(salecal.label(d['sale']))}</small></div>")


def link_text(j: "Jimmy", snap: "Snapshot") -> str:
    d = split(j, snap)
    return f"Not at the auction yet: {len(d['away'])} of {len(d['due'])}" if d["due"] else ""


# ---- the page ----------------------------------------------------------------------------------------
CSS = """.nt .hero{display:flex;gap:18px;align-items:center;flex-wrap:wrap}.nt .hero .n{font-size:52px;font-weight:700;line-height:1}
.nt .hero .t{flex:1 1 240px;font-size:15px}.nt .hero .t b{font-size:18px}
.nt .tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:12px 0}
.nt .tile{background:#fff;border-radius:12px;padding:12px;text-decoration:none;color:#333;font-size:14px;
box-shadow:0 1px 2px rgba(0,0,0,.06);display:block}.nt .tile b{display:block;font-size:28px;color:#1f2328;line-height:1.15}
.nt h3{margin:0 0 2px}.nt .sub{color:#555;font-size:13.5px;margin:0 0 10px}
.nt .where{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:14px;margin:0;padding:0;list-style:none}
.nt .tag{white-space:nowrap}.nt .tag.q{background:#fff3d6;color:#7a4d00}
.nt td form,.nt td button{margin:0}.nt button.one{font-size:14px;padding:10px 12px;white-space:nowrap}
.nt input[type=checkbox]{width:22px;height:22px}.nt td label{display:inline-block;padding:6px}
.nt .bulk{position:sticky;bottom:0;background:#fff;border-top:2px solid #c62828;padding:10px 12px;z-index:5}
@media (max-width:760px){.nt .tiles{grid-template-columns:1fr 1fr}.nt .bulk{bottom:calc(58px + env(safe-area-inset-bottom))}}
@media print{.nt .noprint,.vidlink,.vidline{display:none!important}}"""

# the dashboard already turns wide tables into cards on a phone; a page opened from someone's own list needs the same
STAFF_CSS = """<style>@media (max-width:760px){.nt .bulk{bottom:0!important}
.nt table.rt,.nt .rt tbody,.nt .rt tr,.nt .rt td{display:block}.nt .rt tr{border:1px solid #e3e6ea;border-radius:12px;margin:0 0 8px;padding:6px 12px}
.nt .rt td{border:0;padding:4px 0 4px 36%;min-height:20px}.nt .rt td::before{content:attr(data-label);float:left;width:52%;margin-left:-56.25%;
color:#666;font-size:13px}.nt .rt td::after{content:"";display:table;clear:both}.nt .rt tr.rh{display:none}}</style>"""

JS = """<script>(function(){var b=document.getElementById('ntbulk');if(!b)return;
function f(){var n=document.querySelectorAll('.nt input[name=cars]:checked').length;b.style.display=n?'':'none';
document.getElementById('ntsel').textContent=n}
document.querySelectorAll('.nt input[name=cars]').forEach(function(x){x.addEventListener('change',f)});f()})();</script>"""


def _now_at(j: "Jimmy", c: "Car") -> str:
    loc = c.current_location or "Unknown"
    q = "<br><span class='tag q'>not confirmed</span>" if fixloc.doubtful(c) else ""
    since = f"<br><small>since {fmt_date(local(j.cfg, c.location_since).date())}</small>" if c.location_since and not q else ""
    return f"{escape(loc)}{q}{since}"


def _left(c: "Car") -> str:
    if not c.steps:
        return "Waiting for check-in"
    return "; ".join(f"{s.type}{' at ' + s.vendor if s.vendor else ''} ({s.status.lower()}"
                     f"{', due ' + fmt_date(s.due) if s.due else ''})" for s in c.open_steps())


def _table(j: "Jimmy", cars: list["Car"], kind: str, flags: dict, car_link: Callable[["Car"], str], edit: bool) -> str:
    rows = []
    for c in cars:
        ymm = " ".join(x for x in (c.year, c.make, c.model, c.color) if x)
        mv = auction.move(j, c)[0]
        if kind == WAY and not mv.startswith("Picked up"):  # its location says so, with no drive set up in Jimmy
            mv = "On the way"
        what = escape(_left(c) if kind == WORK else mv)
        if c.id in flags:
            what += f"<br><span class='tag late'>may need pulling: {escape(flags[c.id]['reason'])}</span>"
        rows.append(
            "<tr>" + (f"<td><label><input type=checkbox name=cars value='{escape(c.id, quote=True)}' "
                      f"aria-label='Tick stock {escape(c.stock, quote=True)}'></label></td>" if edit else "")
            + f"<td><a href='{escape(car_link(c), quote=True)}'><b>{escape(c.stock or (c.vin or '?')[-6:])}</b></a>"
            f"<br><small>{escape(ymm)}</small></td><td>{_now_at(j, c)}</td><td>{what}</td>"
            + (f"<td><button class='sec one' name=one value='{escape(c.id, quote=True)}'>It's there</button></td>" if edit else "")
            + "</tr>")
    head = "What's left" if kind == WORK else "Move to auction"
    return ("<div class=tw><table><tr>" + ("<th>Tick</th>" if edit else "") + f"<th>Car</th><th>Now at</th><th>{head}</th>"
            + ("<th>At the auction?</th>" if edit else "") + f"</tr>{''.join(rows)}</table></div>")


def body(j: "Jimmy", snap: "Snapshot", sale: date | None, action: str, list_href: str, car_link: Callable[["Car"], str],
         edit: bool, msg: str = "") -> str:
    """action = where the form posts; list_href = the full auction list; edit = show the "It's there" buttons."""
    from . import pulled, shell
    d = split(j, snap, sale)
    sale, away, due = d["sale"], d["away"], d["due"]
    lbl = escape(salecal.label(sale))
    h = [f"<style>{CSS}</style><div class=nt>"]
    if msg:
        h.append(f"<p class=flash>{escape(msg)}</p>")
    full = f"<a href='{escape(list_href, quote=True)}?sale={sale.isoformat()}'>See the full auction list</a>"
    if not due:
        h.append(shell.empty("car", f"No cars are due at the auction for {salecal.label(sale)}",
                             "A car is due when its Target Run Date is this sale.") + "</div>")
        return "".join(h)
    pulled_note = f" {_n(d['pulled'])} pulled from this run {'is' if d['pulled'] == 1 else 'are'} left out." if d["pulled"] else ""
    h.append(f"<div class='card hero'><div class=n>{len(away)}</div><div class=t><b>of {_n(len(due))} due for the {lbl} sale "
             f"{'is' if len(away) == 1 else 'are'} not at {escape(j.cfg.auction_location)} yet</b><br>"
             f"Due there by {fmt_date(j.cutoff_for(sale))} 6 PM{escape(salecal.week_note(sale))}.{pulled_note} {full}</div></div>")
    by = {k: [c for c in away if d["group"][c.id] == k] for k, _t, _s in GROUPS}
    h.append("<div class=tiles>" + "".join(f"<a class=tile href='#nt-{k}'><b>{len(by[k])}</b>{t}</a>" for k, t, _s in GROUPS)
             + f"<div class=tile><b>{len(d['there'])}</b>At the auction</div></div>")
    old = sum(fixloc.doubtful(c) for c in d["there"])
    if old:
        h.append(f"<p class=sub>{_n(old)} counted as at the auction only because Kintone's old location says so. "
                 "Nobody has confirmed it in Jimmy.</p>")
    if not away:
        h.append(shell.empty("check", "Every car is there", f"All {_n(len(due))} due for {salecal.label(sale)} "
                             f"{'is' if len(due) == 1 else 'are'} at {j.cfg.auction_location}.", good=True) + "</div>")
        return "".join(h)
    places = Counter(c.current_location or "Unknown" for c in away)
    h.append("<div class=card><h3>Where they are now</h3><ul class=where>"
             + "".join(f"<li><b>{n}</b> {escape(p)}</li>" for p, n in sorted(places.items(), key=lambda x: (-x[1], x[0])))
             + "</ul></div>")
    flags = pulled.by_car(j, sale, flags=True)
    if edit:
        h.append(f"<form method=post action='{escape(action, quote=True)}'>"
                 f"<input type=hidden name=sale value='{sale.isoformat()}'>")
    for k, title, sub in GROUPS:
        if by[k]:
            cars = sorted(by[k], key=lambda c: (c.current_location or "Unknown", c.stock or ""))  # one stop at a time
            h.append(f"<div class=card id=nt-{k}><h3>{title} ({len(cars)})</h3><p class=sub>{sub}</p>"
                     f"{_table(j, cars, k, flags, car_link, edit)}</div>")
    if edit:
        h.append("<div class='bulk noprint' id=ntbulk style='display:none'><button name=bulk value=1>The <span id=ntsel>0</span> "
                 f"ticked are at {escape(j.cfg.auction_location)}</button></div></form>{JS}")
    h.append("</div>")
    return "".join(h)


def act(j: "Jimmy", snap: "Snapshot", p: Any, form: dict[str, str], ticked: list[str]) -> str:
    ids = [form["one"]] if form.get("one") else ticked
    return fixloc.move(j, snap, p, ids, "auction", "", "on Not at auction yet")


def _day(s: str) -> date | None:
    try:
        return date.fromisoformat(s) if s else None
    except ValueError:
        return None


TITLE = "Not at auction yet"
SUB = "Glenside Auto Sales · cars due at the auction that aren't there"


async def _posted(req: Request) -> tuple[dict[str, str], list[str]]:
    raw = await req.form()
    return {k: str(v) for k, v in raw.items() if k != "cars"}, [str(x) for x in raw.getlist("cars")]


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Not at auction yet."""
    from fastapi.responses import HTMLResponse, Response

    from . import carpage
    from .dashboard import adapt, page
    here = "/dashboard/auction/missing"

    @app.get(here, response_class=HTMLResponse)
    def missing_get(req: Request, sale: str = "", msg: str = "") -> str:
        snap, u = need(req)
        b = body(j, snap, _day(sale), here, "/dashboard/auction", lambda c: "/dashboard" + carpage.path(j.cfg, c),
                 fixloc.can_move(u.person), msg)
        return adapt(j, page(TITLE, SUB, b), u, "/auction/missing")

    @app.post(here)
    async def missing_post(req: Request) -> Response:
        snap, u = need(req)
        form, ticked = await _posted(req)
        edited(u, "not at auction yet", {"cars": ",".join(ticked), **form}, req)
        day = _day(form.get("sale", ""))
        return go(here + (f"?sale={day.isoformat()}" if day else ""), act(j, snap, u.person, form, ticked))


def register_staff(app: Any, get_j: Any, who: Any) -> None:
    """/t/<code>/auction/missing: any team member's own link, or the board link (look only)."""
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from . import board, carpage, training
    from .dashboard import cardify, page

    def viewer(c: str) -> tuple["Snapshot", Any, bool]:
        snap, name = who(c)
        p = snap.person(name)
        if name != board.BOARD and not fixloc.can_move(p):
            raise HTTPException(404)
        return snap, p, name != board.BOARD

    @app.get("/t/{c}/auction/missing", response_class=HTMLResponse)
    def staff_missing(c: str, sale: str = "", msg: str = "") -> str:
        snap, p, edit = viewer(c)
        j = get_j()
        if edit:
            j.db.log("page_opened", person=p.name, page="not at auction yet")
        q = f"?me={c}" if edit else ""
        b = body(j, snap, _day(sale), f"/t/{c}/auction/missing", f"/t/{c}/auction",
                 lambda car: carpage.path(j.cfg, car) + q, edit, msg)
        return cardify(page(TITLE, SUB, training.slim_link("notthere", "this list") + STAFF_CSS + b))

    @app.post("/t/{c}/auction/missing")
    async def staff_missing_post(c: str, req: Request) -> Response:
        snap, p, edit = viewer(c)
        if not edit:
            raise HTTPException(404)
        j = get_j()
        form, ticked = await _posted(req)
        j.db.log("page_action", person=p.name, page="not at auction yet", action="at the auction",
                 fields={"cars": ticked, **form})
        day = _day(form.get("sale", ""))
        return RedirectResponse(f"/t/{c}/auction/missing?msg={quote(act(j, snap, p, form, ticked)[:400])}"
                                + (f"&sale={day.isoformat()}" if day else ""), status_code=303)
