"""Fix car locations fast (Marc, Dec 21: "a lot of the locations are not accurate, so we need
people to be able to move them and put them at Manheim").

Many locations came over from Kintone's Vehicle Location (checkinimport.py) and are wrong. So:

* Anyone on the team (never vendors) can move a car: no manager needed, no dashboard sign-in. From
  their own Jimmy list (to-do page link "Fix car locations") or the dashboard (Cars > Fix locations),
  and from the "Where it is" box on every car page.
* One tap per car: each of our own lots (Manheim first), Manheim Auto Auction, or "Somewhere else"
  (a vendor or place from the Jimmy Lists sheet, or typed). Tick several cars and move them all at
  once ("these 12 are all on the Manheim lot").
* "Check these first" lists the cars whose location nobody in Jimmy has confirmed: blank, Unknown, or
  only Kintone's old Vehicle Location. Moving a car takes it off that list.
* Our Manheim lot and Manheim Auto Auction are different places, and the buttons say so.
* Every move is logged with the person's name, before and after (History log, car history). A move
  in Jimmy always wins over Kintone's old Vehicle Location. A step marked At vendor still puts the car
  at that vendor (engine._location), so the message says when that will happen.
"""
from __future__ import annotations

import json
import re

from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import Request

from . import carmap
from .models import AT_VENDOR, IN_STOCK, LOC_AUCTION, LOC_LOT, LOC_VENDOR, PENDING

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Car, Person, Snapshot

DOUBT_SOURCES = ("", "no report yet", "Kintone import")
MAX_BULK = 200
CHECK = "loccheck:"  # loccheck:<car id>: who last said the car is where Jimmy has it, and when (tofinish.py)


def can_move(p: "Person | None") -> bool:
    """Everyone on the team; never vendors."""
    return p is not None and getattr(p, "kind", "") == "team"


def lot_label(loc: str) -> str:
    """'Manheim' -> 'Manheim lot' (so it never reads like Manheim Auto Auction)."""
    return loc if "lot" in loc.lower() else f"{loc} lot"


def own_lots(j: "Jimmy") -> list[str]:
    """Our own locations, Manheim (the main lot) first."""
    from . import roles
    locs = roles.locations(j)
    return sorted(locs, key=lambda x: (x.lower() != "manheim", locs.index(x)))


def doubtful(car: "Car") -> bool:
    """Nobody in Jimmy has said where this car is yet."""
    loc = (car.current_location or "").strip()
    return loc in ("", "Unknown") or (car.location_source or "") in DOUBT_SOURCES


def cars(snap: "Snapshot", show: str = "check") -> list["Car"]:
    out = [c for c in snap.cars if c.status in (IN_STOCK, PENDING)]
    if show != "all":
        out = [c for c in out if doubtful(c)]
    return sorted(out, key=lambda c: (c.stock or "", c.id))


def _places(j: "Jimmy") -> list[str]:
    """'Somewhere else' choices: Jimmy Lists locations and vendors that aren't our lots or the auction."""
    from . import roles
    names: list[str] = []
    for x in carmap.locations(j):
        n = (x.get("name") or "").strip()
        if n and not roles.match_location(j, n) and n != j.cfg.auction_location:
            names.append(n)
    snap = j.k.snapshot()
    names += [v.name for v in snap.vendors if v.contact_status != "Inactive"]
    return sorted(dict.fromkeys(names), key=str.lower)


def resolve(j: "Jimmy", where: str, other: str = "") -> tuple[str, str] | None:
    """A button's value -> (location to save, location type), or None when nothing usable was given.
    lot:<our location>, auction, or other (the picked or typed place)."""
    from . import roles
    where = (where or "").strip()
    if where.startswith("lot:"):
        loc = next((x for x in roles.locations(j) if x.lower() == where[4:].strip().lower()), "")
        return (lot_label(loc), LOC_LOT) if loc else None
    if where == "auction":
        return j.cfg.auction_location, LOC_AUCTION
    text = (other or "").strip()[:120]
    if not text:
        return None
    own = roles.match_location(j, text)
    if own:
        return lot_label(own), LOC_LOT
    if text.lower() == j.cfg.auction_location.lower() or "auction" in text.lower():
        return (j.cfg.auction_location if "manheim" in text.lower() or text.lower() == "auction" else text), LOC_AUCTION
    place = carmap._match(carmap.locations(j), text)
    from .search import LOC_TYPES
    ltype = LOC_TYPES.get(str((place or {}).get("type", "")).lower(), "")
    snap = j.k.snapshot()
    v = next((v for v in snap.vendors if v.name.lower() == text.lower()), None)
    if v is not None:
        return v.name, LOC_VENDOR
    return (place["name"] if place else text), ltype


def _finish_drive(j: "Jimmy", car: "Car", who: str) -> None:
    """Someone said the car is at the auction: its open drive there is done, so the driver's list and the
    sale-morning "not yet at the auction" text drop it."""
    for x in j.db.jobs(car_id=car.id):
        if x["to_loc"] == j.cfg.auction_location:
            j.db.update_job(x["id"], status="delivered", driver=x["driver"] or who, delivered_ts=j.now())
            j.db.log("transport_delivered", car_id=car.id, job_id=x["id"], driver=x["driver"] or who, to_loc=x["to_loc"],
                     actor=who)


def set_location(j: "Jimmy", car: "Car", loc: str, ltype: str, who: str, how: str) -> bool:
    """Save where the car is, logged with who and how. Returns True when it changed."""
    from .search import write_car
    if ltype == LOC_AUCTION and loc == j.cfg.auction_location:
        _finish_drive(j, car, who)
    if (car.location_source or "") == "Kintone import":
        # that location was only read from Kintone, never saved in Jimmy: save the whole move
        car.current_location, car.location_type = "", ""
    if loc == car.current_location and (not ltype or ltype == car.location_type) \
            and (car.location_source or "") not in DOUBT_SOURCES:
        return False
    source = f"set by {who} {how}"
    ch: dict[str, Any] = {"current_location": loc, "location_since": j.now(), "location_source": source}
    if ltype:
        ch["location_type"] = ltype
    j.db.log("location_change", car_id=car.id, actor=who, old=car.current_location, new=loc, source=source)
    write_car(j, car, ch, who, f"location {how}")
    return True


def _mark_checked(j: "Jimmy", car: "Car", who: str) -> None:
    j.db.put(CHECK + car.id, json.dumps({"loc": car.current_location, "by": who, "ts": j.now().isoformat()}))


def still_there(j: "Jimmy", snap: "Snapshot", p: "Person", car_ids: list[str], how: str) -> str:
    """"Yes, it's there": the car is where Jimmy has it. Saves who checked and when; the day it got there stays."""
    if not can_move(p):
        return "Only the Glenside team can move cars."
    picked = [c for c in (snap.car(i) for i in dict.fromkeys(car_ids[:MAX_BULK])) if c is not None]
    if not picked:
        return "Tick at least one car first."
    unknown = [c.stock for c in picked if (c.current_location or "Unknown") == "Unknown"]
    ok = [c for c in picked if (c.current_location or "Unknown") != "Unknown"]
    notes = []
    for c in ok:
        if doubtful(c):  # only Kintone said so until now: save it in Jimmy as a move
            msg = move(j, snap, p, [c.id], "other", c.current_location, how)
            if doubtful(c):  # not saved (Kintone's text was a status, not a place)
                notes.append(f"{c.stock}: {msg}")
                continue
        _mark_checked(j, c, p.name)
        j.db.log("location_checked", car_id=c.id, actor=p.name, person=p.name, loc=c.current_location, how=how)
    n = len(ok) - len(notes)
    out = [f"Stock {ok[0].stock} confirmed at {ok[0].current_location}." if n == 1 and len(ok) == 1 else f"{n} cars confirmed."] if n else []
    if unknown:
        out.append(f"Jimmy doesn't know where {', '.join(unknown)} {'is' if len(unknown) == 1 else 'are'}, so say where.")
    return " ".join(out + notes) + (" Saved with your name." if n else "")


def _vendor_note(car: "Car", loc: str) -> str:
    s = next((s for s in car.steps if s.status == AT_VENDOR and s.vendor), None)
    if s is None or s.vendor.lower() in loc.lower():
        return ""
    return (f" Note: stock {car.stock}'s {s.type} step still says it's at {s.vendor}, so Jimmy will keep showing it "
            f"there until that step is marked picked up or done.")


def move(j: "Jimmy", snap: "Snapshot", p: "Person", car_ids: list[str], where: str, other: str, how: str) -> str:
    if not can_move(p):
        return "Only the Glenside team can move cars."
    got = resolve(j, where, other)
    if got is None:
        return "Pick a place, or type where the car is."
    loc, ltype = got
    from . import carstatus  # "SOLD ReTail" typed as a place (Ben, Dec 22)
    if where == "other" and carstatus.looks_like_status(loc) and loc not in _places(j):
        return carstatus.NOT_A_PLACE
    picked = [c for c in (snap.car(i) for i in dict.fromkeys(car_ids[:MAX_BULK])) if c is not None]
    if not picked:
        return "Tick at least one car first."
    moved, notes = [], []
    for c in picked:
        if set_location(j, c, loc, ltype, p.name, how):
            moved.append(c)
        _mark_checked(j, c, p.name)
        n = _vendor_note(c, loc)
        if n:
            notes.append(n)
    if len(picked) > 1:
        j.db.log("location_bulk_move", actor=p.name, person=p.name, to=loc, cars=[c.id for c in moved], how=how)
    if not moved:
        msg = f"Already at {loc}. Marked as checked by you." if len(picked) == 1 else f"All {len(picked)} were already at {loc}."
    elif len(moved) == 1:
        msg = f"Moved stock {moved[0].stock} to {loc}. Saved with your name."
    else:
        msg = f"Moved {len(moved)} cars to {loc}. Saved with your name."
    return msg + "".join(notes[:3])


# ---- the car page's "Where it is" box --------------------------------------------------
def car_box(j: "Jimmy", car: "Car", base: str, viewer: Any, me: str) -> str:
    """One-tap move buttons for any team member who opened the car from their own list."""
    if not can_move(viewer) or not me:
        return ""
    btns = "".join(f"<button class=go name=where value='lot:{escape(x)}'>{escape(lot_label(x))}</button> "
                   for x in own_lots(j))
    btns += f"<button name=where value=auction>{escape(j.cfg.auction_location)}</button>"
    opts = "".join(f"<option>{escape(n)}</option>" for n in _places(j))
    return (f"<form method=post action='{base}/act' id=move style='margin-top:10px'>"
            f"<input type=hidden name=me value='{escape(me)}'><input type=hidden name=action value=move_car>"
            "<div style='font-weight:600;margin-bottom:6px'>Is it somewhere else? Tap where it really is:</div>"
            f"<div class=mvbtns>{btns}</div>"
            "<details style='margin-top:6px'><summary>Somewhere else (vendor, other place)</summary>"
            f"<input name=other list=mvplaces placeholder='Type or pick a vendor or place'>"
            f"<datalist id=mvplaces>{opts}</datalist>"
            "<button name=where value=other>Save</button></details>"
            f"<div class=d style='font-size:12px'>Saved with your name ({escape(viewer.name)}) and the time.</div></form>"
            + ENTER_JS)


def search_box(j: "Jimmy", car: "Car", viewer: Any, me: str, q: str) -> str:
    """The same one-tap buttons on a Find a car result (Marc, Dec 22: drivers look up any car, assigned to them or
    not, and say where it is). Comes back to the same search. The page needs places_list() once."""
    from . import carpage
    if not can_move(viewer) or not me or car.status not in (IN_STOCK, PENDING):
        return ""
    btns = "".join(f"<button class=go name=where value='lot:{escape(x)}'>{escape(lot_label(x))}</button> "
                   for x in own_lots(j))
    btns += f"<button name=where value=auction>{escape(j.cfg.auction_location)}</button>"
    return (f"<form method=post action='{escape(carpage.path(j.cfg, car))}/act' class=mvhere style='margin-top:10px'>"
            f"<input type=hidden name=me value='{escape(me)}'><input type=hidden name=action value=move_car>"
            f"<input type=hidden name=q value='{escape(q)}'>"
            "<div style='font-weight:600;margin-bottom:6px'>Is it somewhere else? Tap where it is now:</div>"
            f"<div class=mvbtns>{btns}</div>"
            "<details style='margin-top:6px'><summary>Somewhere else (vendor, other place)</summary>"
            "<input name=other list=mvplaces placeholder='Type or pick a vendor or place'>"
            "<button name=where value=other>Save</button></details></form>")


def places_list(j: "Jimmy") -> str:
    """The vendor and place suggestions for search_box, once per page."""
    return "<datalist id=mvplaces>" + "".join(f"<option>{escape(n)}</option>" for n in _places(j)) + "</datalist>" + ENTER_JS


def car_act(j: "Jimmy", snap: "Snapshot", car: "Car", p: "Person", form: dict[str, str]) -> str:
    return move(j, snap, p, [car.id], form.get("where", ""), form.get("other", ""), "on car page")


# ---- the Fix car locations page ---------------------------------------------------------
CSS = """
.fl-top{position:sticky;top:0;background:#f4f5f7;padding:8px 0;z-index:5}
.fl-top input[type=search]{width:100%;box-sizing:border-box;font-size:16px;padding:10px;border:1px solid #ccc;border-radius:8px}
.fl-tabs a{display:inline-block;margin:8px 8px 0 0;padding:6px 12px;border-radius:16px;background:#e8ecef;color:#222;
text-decoration:none;font-size:14px}.fl-tabs a.on{background:#14365d;color:#fff}
.fl-car{background:#fff;border:1px solid #e2e5ea;border-radius:10px;padding:10px 12px;margin:8px 0}
.fl-car .h{display:flex;gap:8px;align-items:flex-start}.fl-car .h input{width:22px;height:22px;margin-top:2px}
.fl-car .now{font-size:13px;color:#555;margin:2px 0 8px}.fl-car .now b{color:#a15c00}
.mvbtns button,.fl-car button{font-size:14px;padding:8px 10px;margin:3px 4px 3px 0;border-radius:8px;border:1px solid #14365d;
background:#fff;color:#14365d;cursor:pointer}.mvbtns button.go,.fl-car button.go{background:#14365d;color:#fff}
.fl-car details input{font-size:15px;padding:7px;border:1px solid #ccc;border-radius:6px;width:60%}
.fl-bulk{position:sticky;bottom:0;background:#fff;border-top:2px solid #14365d;padding:10px;margin:12px -4px 0;
box-shadow:0 -2px 6px rgba(0,0,0,.08)}.fl-bulk b{display:block;margin-bottom:4px}
.fl-flash{background:#e8f5e9;color:#1b5e20;padding:10px;border-radius:8px;margin:8px 0}"""

# Enter in a "Somewhere else" box presses that box's own Save, never the form's first button (Manheim lot)
ENTER_JS = """<script>document.querySelectorAll('input[list]').forEach(function(x){x.addEventListener('keydown',
function(e){if(e.key!=='Enter')return;e.preventDefault();var b=x.parentNode.querySelector('button[value$=other]');
if(b&&x.value.trim())b.click()})});</script>"""

JS = """<script>
(function(){var box=document.getElementById('flq');if(!box)return;
function f(){var q=box.value.toLowerCase().split(/\\s+/).filter(Boolean),n=0;document.querySelectorAll('.fl-car').forEach(function(el){
 var k=el.getAttribute('data-k'),hit=q.every(function(w){return k.indexOf(w)>=0});el.style.display=hit?'':'none';if(hit)n++});
 var c=document.getElementById('flcount');if(c)c.textContent=n}
box.addEventListener('input',f);f();
function cnt(){var n=document.querySelectorAll('.fl-car input[name=cars]:checked').length;
 document.getElementById('flbulk').style.display=n?'':'none';document.getElementById('flsel').textContent=n}
document.querySelectorAll('.fl-car input[name=cars]').forEach(function(x){x.addEventListener('change',cnt)});cnt();
})();</script>"""


def body(j: "Jimmy", snap: "Snapshot", p: "Person", action: str, here: str, show: str = "check",
         msg: str = "", car_link: Any = None) -> str:
    """The page's body. action = where the form posts; here = this page (for the tabs)."""
    show = "all" if show == "all" else "check"
    rows = cars(snap, show)
    n_check = len(cars(snap, "check"))
    n_all = len(cars(snap, "all"))
    lots = own_lots(j)
    places = _places(j)
    h = [f"<style>{CSS}</style>"]
    if msg:
        h.append(f"<p class=fl-flash>{escape(msg)}</p>")
    h.append("<p style='margin:4px 0'>Tap where each car <b>really</b> is right now. Your Manheim lot and "
             f"{escape(j.cfg.auction_location)} are different buttons. To move several at once, tick them and "
             "use the bar at the bottom. Every move is saved with your name.</p>")
    from . import training
    h.append(training.page_link("fixloc"))
    sep = "&" if "?" in here else "?"
    h.append("<div class=fl-top><input type=search id=flq placeholder='Find: stock, last 6 of VIN, make, color, place' "
             "autocomplete=off><div class=fl-tabs>"
             f"<a href='{escape(here)}' class='{'on' if show == 'check' else ''}'>Check these first ({n_check})</a>"
             f"<a href='{escape(here + sep)}show=all' class='{'on' if show == 'all' else ''}'>All cars in stock ({n_all})</a>"
             "</div><div style='font-size:12px;color:#666;margin-top:4px'>Showing <span id=flcount></span>"
             f"{' · “Check these first” = no one in Jimmy has confirmed where it is (blank, Unknown, or only Kintone' + chr(39) + 's old Vehicle Location)' if show == 'check' else ''}"
             "</div></div>")
    if not rows:
        h.append("<p class=fl-flash>Every car in stock has a location someone confirmed in Jimmy. "
                 f"<a href='{escape(here + sep)}show=all'>See all cars</a> to fix one that's wrong.</p>")
    h.append(f"<form method=post action='{escape(action)}'><input type=hidden name=show value='{show}'>")
    dl = "".join(f"<option>{escape(n)}</option>" for n in places)
    h.append(f"<datalist id=flplaces>{dl}</datalist>")
    for c in rows:
        ymm = " ".join(x for x in (c.year, c.make, c.model) if x)
        key = " ".join(x for x in (c.stock, c.vin, ymm, c.color, c.current_location) if x).lower()
        now = escape(c.current_location or "Unknown")
        src = c.location_source or "nobody yet"
        src = "Kintone's old Vehicle Location" if src == "Kintone import" else src
        link = car_link(c) if car_link else ""
        title = f"<b>{escape(c.stock or '?')}</b> {escape(ymm)}{' · ' + escape(c.color) if c.color else ''}"
        title = f"<a href='{escape(link)}' style='color:inherit'>{title}</a>" if link else title
        btns = "".join(f"<button class=go name=one value='{escape(c.id)}|lot:{escape(x)}'>{escape(lot_label(x))}</button>"
                       for x in lots)
        btns += f"<button name=one value='{escape(c.id)}|auction'>{escape(j.cfg.auction_location)}</button>"
        h.append(f"<div class=fl-car id='r{escape(c.id)}' data-k='{escape(key)}'><div class=h>"
                 f"<input type=checkbox name=cars value='{escape(c.id)}' aria-label='Tick stock {escape(c.stock)}'>"
                 f"<div>{title}<div class=now>VIN …{escape((c.vin or '')[-6:])} · Now: <b>{now}</b>"
                 f" · {escape(src)}</div></div></div>{btns}"
                 "<details><summary style='font-size:13px'>Somewhere else</summary>"
                 f"<input name='other_{escape(c.id)}' list=flplaces placeholder='Vendor or place'>"
                 f"<button name=one value='{escape(c.id)}|other'>Save</button></details></div>")
    bulk = "".join(f"<button class=go name=where value='lot:{escape(x)}'>{escape(lot_label(x))}</button>" for x in lots)
    bulk += f"<button name=where value=auction>{escape(j.cfg.auction_location)}</button>"
    h.append(f"<div class=fl-bulk id=flbulk style='display:none'><b>Move the <span id=flsel>0</span> ticked cars to:</b>"
             f"<div class=mvbtns>{bulk}<input name=other list=flplaces placeholder='Somewhere else' "
             "style='font-size:15px;padding:7px'><button name=where value=other>Save</button></div></div>")
    h.append(f"</form>{JS}{ENTER_JS}")
    return "".join(h)


def post(j: "Jimmy", snap: "Snapshot", p: "Person", form: dict[str, str], cars_ticked: list[str]) -> tuple[str, str]:
    """Returns (message, anchor of the next car to look at)."""
    one = form.get("one", "")
    if one and "|" in one:
        cid, where = one.split("|", 1)
        msg = move(j, snap, p, [cid], where, form.get(f"other_{cid}", ""), "on Fix car locations")
        return msg, ""
    return move(j, snap, p, cars_ticked, form.get("where", ""), form.get("other", ""), "on Fix car locations"), ""


def link_line(p: "Person", base: str) -> str:
    """On every team member's own list."""
    if not can_move(p):
        return ""
    return (f"<p style='text-align:center'><a href='{base}/locations'><b>Fix car locations</b></a>: "
            "a car isn't where Jimmy says? Move it in one tap</p>")


def register_staff(app: Any, get_j: Any) -> None:
    """/t/<code>/locations from the person's own Jimmy list (whole team, no sign-in). get_j() gives the
    running Jimmy (read on every request, like app.py's own routes)."""
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from . import carpage, todo
    from .dashboard import page

    def who(c: str) -> tuple["Snapshot", Any]:
        j = get_j()
        snap = j.k.snapshot()
        name = todo.lookup(j.cfg, c, j.db, [p.name for p in snap.team if p.contact_status != "Inactive"])
        p = snap.person(name) if name else None
        if not can_move(p):
            raise HTTPException(404)
        return snap, p

    @app.get("/t/{c}/locations", response_class=HTMLResponse)
    def staff_fixloc(c: str, show: str = "", msg: str = "") -> str:
        snap, p = who(c)
        j = get_j()
        j.db.log("page_opened", person=p.name, page="fix locations")
        b = body(j, snap, p, f"/t/{c}/locations", f"/t/{c}/locations", show, msg,
                 lambda car: carpage.path(j.cfg, car) + f"?me={c}")
        return page("Fix car locations", f"Glenside Auto Sales · <a href='/t/{c}' style='color:inherit'>back to my list</a>", b)

    @app.post("/t/{c}/locations")
    async def staff_fixloc_post(c: str, req: Request) -> Response:
        snap, p = who(c)
        j = get_j()
        raw = await req.form()
        form = {k: str(v) for k, v in raw.items()}
        ticked = [str(x) for x in raw.getlist("cars")]
        j.db.log("page_action", person=p.name, page="fix locations", action=form.get("one") or form.get("where", ""),
                 fields={"cars": ticked, **{k: v for k, v in form.items() if k != "me"}})
        msg, _ = post(j, snap, p, form, ticked)
        show = "&show=all" if form.get("show") == "all" else ""
        return RedirectResponse(f"/t/{c}/locations?msg={quote(msg[:400])}{show}", status_code=303)


def register(app: Any, j: "Jimmy", need: Any, edited: Any) -> None:
    """Dashboard: Cars > Fix locations."""
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from . import carpage
    from .dashboard import adapt, page

    @app.get("/dashboard/locations/fix", response_class=HTMLResponse)
    def dash_fixloc(req: Request, show: str = "", msg: str = "") -> str:
        snap, u = need(req)
        b = body(j, snap, u.person, "/dashboard/locations/fix", "/dashboard/locations/fix", show, msg,
                 lambda car: "/dashboard" + carpage.path(j.cfg, car))
        return adapt(j, page("Fix car locations", "Glenside Auto Sales · tap where each car really is", b), u,
                     "/locations/fix")

    @app.post("/dashboard/locations/fix")
    async def dash_fixloc_post(req: Request) -> Response:
        snap, u = need(req)
        raw = await req.form()
        form = {k: str(v) for k, v in raw.items()}
        ticked = [str(x) for x in raw.getlist("cars")]
        edited(u, "fix locations", {"cars": ",".join(ticked), **form}, req)
        msg, _ = post(j, snap, u.person, form, ticked)
        show = "&show=all" if form.get("show") == "all" else ""
        return RedirectResponse(f"/dashboard/locations/fix?msg={quote(msg[:400])}{show}", status_code=303)


# ---- by text: "Update the location of stock B96936 to C&H Quality Car Care" ----------------
# (Connor, Dec 21: his text got "Help can't change cars", then "couldn't tell which car". Any team member
# can move a car on the page, so they can by text too. Vendors never.)
_INTENT = re.compile(r"\b(locat\w*|move|moved|moving|put|park(ed)?|relocate\w*)\b", re.I)
_TO = re.compile(r"\b(?:to|at|is in|is now at|now at)\b\s*[:\-]?\s*", re.I)
_LEAD = re.compile(r"^[\s\"'“”*>]*((hey|hi)[\s,]+)?(jimmy[\s,:.!-]+)?(help(\s+me)?[\s:,.!-]+)?", re.I)
_TAIL = re.compile(r"\s*(\b(for|please|pls|thanks|thank you|thx|asap|now|today)\b.*)?[\s.!?,;:]*$", re.I | re.S)
_TOKEN = re.compile(r"(?:\bstock\s*(?:no\.?|number|num|#)?\s*|#\s*|\bvin\s*(?:#|ending(?: in)?)?\s*)?\b([A-Z0-9]{4,17})\b", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower().replace("&", "and"))


def _known_place(j: "Jimmy", snap: "Snapshot", text: str) -> tuple[str, str] | None:
    """A place we know (our lots, the auction, a vendor, a Jimmy Lists location), or None.
    By text Jimmy never saves a place it doesn't know: a typo would become a new 'place'."""
    from . import roles
    t = text.strip()
    if not t:
        return None
    if roles.match_location(j, t) or "auction" in t.lower() or t.lower() in ("lot", "our lot", "the lot"):
        if t.lower() in ("lot", "our lot", "the lot"):
            t = own_lots(j)[0] if own_lots(j) else t
        return resolve(j, "other", t)
    n = _norm(t)
    if len(n) < 3:
        return None
    vendors = [v for v in snap.vendors if v.contact_status != "Inactive"]
    places = [x for x in carmap.locations(j) if (x.get("name") or "").strip()]
    for v in vendors:
        if _norm(v.name) == n:
            return v.name, LOC_VENDOR
    for x in places:
        if _norm(x["name"]) == n:
            return resolve(j, "other", x["name"])
    # "C&H" for "C&H Quality Car Care", or "C&H Quality Car Care Inc" for "C&H Quality Car Care": only when one fits
    near = [(v.name, LOC_VENDOR) for v in vendors if len(n) >= 4 and (n in _norm(v.name) or _norm(v.name) in n)]
    near += [r for x in places if len(n) >= 4 and (n in _norm(x["name"]) or _norm(x["name"]) in n)
             for r in [resolve(j, "other", x["name"])] if r]
    near = list(dict.fromkeys(near))
    return near[0] if len(near) == 1 else None


def text_move(j: "Jimmy", snap: "Snapshot", p: "Person | None", body: str) -> str | None:
    """A team member texting where a car is. Returns the reply, or None when the text isn't one."""
    if not can_move(p) or not body:
        return None
    text = _LEAD.sub("", body.strip(), count=1)
    if not _INTENT.search(text):
        return None
    from .costs import find_car
    car, tok_span = None, None
    for m in _TOKEN.finditer(text):
        if not re.search(r"\d", m.group(1)):
            continue
        hit = find_car(snap, m.group(1))
        if hit is not None:
            car, tok_span = hit, m.span()
            break
    rest = text if tok_span is None else text[:tok_span[0]] + " " + text[tok_span[1]:]
    intent = _INTENT.search(rest)
    to = _TO.search(rest, intent.end()) if intent else None
    if to is None:
        return None  # "the location is wrong on 1234": not a move; let the normal reading handle it
    dest = rest[to.end():].strip().splitlines()[0] if rest[to.end():].strip() else ""
    dest = _TAIL.sub("", dest).strip(" \"'.,")
    dest = re.sub(r"^(the|a)\s+", "", dest, flags=re.I)
    from . import textrun
    if textrun.about_run(dest):  # "move 4821 to the 12/29 run list": a sale, not a place
        return None
    if car is None:
        return ("I couldn't find that car. Text the stock number or last 6 of the VIN and where it is, like "
                "\"Move stock B96936 to Manheim lot\".")
    got = _known_place(j, snap, dest)
    if got is None:
        from . import carstatus
        if carstatus.looks_like_status(dest):
            return carstatus.NOT_A_PLACE
        lots = ", ".join(lot_label(x) for x in own_lots(j)[:3])
        return (f"I don't know a place called \"{dest[:60]}\". Text the vendor's name as it is on Jimmy's list, "
                f"one of our lots ({lots}) or {j.cfg.auction_location}. Or use Fix car locations on your Jimmy list.")
    loc, ltype = got
    msg = move(j, snap, p, [car.id], "other", loc, "by text")
    j.db.log("location_text_move", person=p.name, car_id=car.id, to=loc, body=body[:300])
    return msg
