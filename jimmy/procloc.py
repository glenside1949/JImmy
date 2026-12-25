"""Processing location per car, and stats by location (Marc, Dec 17: "We should have a
processing track with each of our locations. If a car has not been checked in and it's
checked in at our Manheim location then it will be recorded that way. I want to keep
stats on which location performs the best.").

* The check-in inspection stamps where the car was checked in (the form has a "Checked in
  at" box, filled from where the car is). The car keeps that location for good, even while
  it's at a vendor: it's the location that processes it.
* Managers can change it on the car page (logged, with before and after).
* Cars already in stock get theirs once, from their current Kintone location, with the
  "Set from where cars are now" button (Marc, Dec 17: after Friday's sale).
* Until a car has one, in-house work goes by where the car is now (roles.match_location),
  else to whoever has the role for All locations.

Saved in Jimmy's database (procloc:<car id>), never guessed. Everything is logged.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from html import escape
from urllib.parse import quote
from typing import TYPE_CHECKING, Any

from .models import IN_STOCK, PENDING

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Car, Person, Snapshot

PREFIX = "procloc:"
PERIODS = (30, 60, 90, 180)


def _all(j: "Jimmy") -> dict[str, dict[str, Any]]:
    from .speed import active, memo
    raw = memo("procloc", lambda: j.db.get_prefix(PREFIX)) if active() else j.db.get_prefix(PREFIX)
    out = {}
    for k, v in raw.items():
        try:
            rec = json.loads(v or "{}")
        except ValueError:
            continue
        if rec.get("loc"):
            out[k[len(PREFIX):]] = rec
    return out


def saved(j: "Jimmy", car_id: str) -> dict[str, Any]:
    try:
        return json.loads(j.db.get(PREFIX + car_id) or "{}")
    except ValueError:
        return {}


def of(j: "Jimmy", car: "Car | None") -> str:
    """The car's processing location, else where it is now if that's one of ours, else ''."""
    if car is None:
        return ""
    rec = _all(j).get(car.id) or {}
    if rec.get("loc"):
        return rec["loc"]
    from . import roles
    return roles.match_location(j, car.current_location)


def stamp(j: "Jimmy", car: "Car", loc: str, by: str, how: str, force: bool = False) -> bool:
    """Record the processing location. Check-in only sets it the first time; a manager's
    change (force) replaces it. Returns True when something was saved."""
    from . import roles
    loc = next((x for x in roles.locations(j) if x.lower() == (loc or "").strip().lower()), "")
    if not loc:
        return False
    cur = saved(j, car.id)
    if cur.get("loc") and not force:
        return False
    if cur.get("loc") == loc:
        return False
    rec = {"loc": loc, "by": by, "how": how, "at": j.now().isoformat(),
           "day": j.today().isoformat()}
    if cur.get("day"):
        rec["day"] = cur["day"]  # the check-in day stays
    j.db.put(PREFIX + car.id, json.dumps(rec))
    j.db.log("processing_location", car_id=car.id, actor=by, before=cur.get("loc") or "", after=loc, how=how)
    return True


def checkin_default(j: "Jimmy", car: "Car", p: "Person | None") -> str:
    """What the check-in form's location box starts on: where the car is, else the inspector's
    only location, else blank (they pick)."""
    from . import roles
    got = of(j, car)
    if got:
        return got
    if p is not None:
        locs = roles.tags(j, p).get("Check In / Final Check") or []
        mine = [x for x in locs if x != roles.ALL]
        if len(mine) == 1:
            return mine[0]
    return ""


def select(j: "Jimmy", name: str, cur: str, blank: str = "Pick a location") -> str:
    from . import roles
    opts = f"<option value=''>{escape(blank)}</option>" + "".join(
        f"<option{' selected' if x == cur else ''}>{escape(x)}</option>" for x in roles.locations(j))
    return f"<select name={name}>{opts}</select>"


def backfill(j: "Jimmy", snap: "Snapshot", editor: "Person | None", go: bool) -> tuple[list[tuple[Any, str]], list[Any]]:
    """Cars in stock with no processing location: set it from where Kintone says the car is
    now, when that's one of our locations. go=False only previews. Returns (set, left)."""
    from . import roles
    have = _all(j)
    done, left = [], []
    for c in snap.cars:
        if c.status not in (IN_STOCK, PENDING) or c.id in have:
            continue
        loc = roles.match_location(j, c.current_location)
        if loc:
            done.append((c, loc))
            if go and editor is not None:
                stamp(j, c, loc, editor.name, "set from Kintone location")
        else:
            left.append(c)
    if go and editor is not None:
        j.db.log("processing_location_backfill", actor=editor.name, set=len(done), left=len(left))
    return done, left


# ---- stats by location -----------------------------------------------------------------------
def _avg(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _recon(c: "Car") -> float | None:
    if c.total_recon_cost:
        return c.total_recon_cost
    tot = sum((s.invoice_amount or s.approved_estimate or 0) for s in c.steps)
    return tot or None


def _mirror_rows(j: "Jimmy", ids: set[str]) -> dict[str, dict[str, Any]]:
    """Jimmy's hourly copy (cars_current) of cars no longer in Kintone's open list."""
    if not ids:
        return {}
    try:
        from sqlalchemy import select

        from .mirror import cars_current
        with j.db.engine.connect() as c:
            rows = c.execute(select(cars_current.c.car_id, cars_current.c.friday_slips, cars_current.c.total_recon_cost)
                             .where(cars_current.c.car_id.in_(list(ids))))
            return {r.car_id: dict(r._mapping) for r in rows}
    except Exception:  # noqa: BLE001  (no copy yet)
        return {}


def stats(j: "Jimmy", snap: "Snapshot", days: int = 90) -> list[dict[str, Any]]:
    """One row per location (plus 'Not set'): cars in process now and sold cars in the period."""
    from . import roles
    from .boardcols import OFF, RISK, status
    from .owner import gone_cars
    have = _all(j)
    locs = roles.locations(j) + ["Not set"]
    rows = {x: {"loc": x, "now": 0, "off": 0, "risk": 0, "stock_days": [], "checkin_days": [], "sold": 0,
                "sale_days": [], "first_run": 0, "recon": []} for x in locs}
    start = j.today() - timedelta(days=days)
    by_id = {c.id: c for c in snap.cars}
    for c in snap.cars:
        if c.status not in (IN_STOCK, PENDING):
            continue
        r = rows.get((have.get(c.id) or {}).get("loc") or "Not set", rows["Not set"])
        r["now"] += 1
        tone, _ = status(j, c)
        r["off"] += tone == OFF
        r["risk"] += tone == RISK
        if c.purchase_date:
            r["stock_days"].append((j.today() - c.purchase_date).days)
    gone = [g for g in gone_cars(j, snap) if g.sold >= start]
    mirror_rows = _mirror_rows(j, {g.car_id for g in gone if g.car_id not in by_id})
    for g in gone:
        if g.sold < start:
            continue
        rec = have.get(g.car_id) or {}
        r = rows.get(rec.get("loc") or "Not set", rows["Not set"])
        r["sold"] += 1
        r["sale_days"].append(g.days)
        c = by_id.get(g.car_id)
        if c is not None:
            r["first_run"] += c.friday_slips == 0
            if _recon(c):
                r["recon"].append(_recon(c))
        else:  # sold and gone from Kintone's open list: use Jimmy's last copy of it
            m = mirror_rows.get(g.car_id) or {}
            r["first_run"] += not (m.get("friday_slips") or 0)
            if m.get("total_recon_cost"):
                r["recon"].append(float(m["total_recon_cost"]))
        if rec.get("day"):
            try:
                r["checkin_days"].append(max(0, (date.fromisoformat(rec["day"]) - g.bought).days))
            except ValueError:
                pass
    out = []
    for x in locs:
        r = rows[x]
        if x == "Not set" and not r["now"] and not r["sold"]:
            continue
        out.append({"loc": x, "now": r["now"], "off": r["off"], "risk": r["risk"],
                    "avg_stock": _avg(r["stock_days"]), "sold": r["sold"], "avg_sale": _avg(r["sale_days"]),
                    "avg_checkin": _avg(r["checkin_days"]), "avg_recon": _avg(r["recon"]),
                    "first_run": (r["first_run"] / r["sold"]) if r["sold"] else None})
    return out


def _f(x: float | None, kind: str = "d") -> str:
    if x is None:
        return "–"
    if kind == "$":
        return f"${x:,.0f}"
    if kind == "%":
        return f"{x * 100:.0f}%"
    return f"{x:.1f}"


def best(rows: list[dict[str, Any]]) -> dict[str, str]:
    """Which real location leads each column (needs 2+ locations with numbers)."""
    real = [r for r in rows if r["loc"] != "Not set"]
    out = {}
    for k, low in (("avg_sale", True), ("avg_checkin", True), ("avg_recon", True), ("first_run", False),
                   ("avg_stock", True)):
        vals = [r for r in real if r[k] is not None]
        if len(vals) >= 2 and len({round(r[k], 3) for r in vals}) > 1:  # a tie has no winner
            out[k] = (min if low else max)(vals, key=lambda r: r[k])["loc"]
    return out


def page(j: "Jimmy", snap: "Snapshot", days: int = 90) -> str:
    """Cars > Locations: the three locations side by side."""
    days = days if days in PERIODS else 90
    rows = stats(j, snap, days)
    top = best(rows)
    from . import roles
    per = " ".join(f"<a class=tag style='{'background:#14365d;color:#fff' if d == days else ''}' "
                   f"href='/dashboard/locations?days={d}'>{d} days</a>" for d in PERIODS)

    def cell(r: dict, k: str, kind: str = "d") -> str:
        star = " ★" if top.get(k) == r["loc"] else ""
        return f"<td class=num{' style=font-weight:700' if star else ''}>{_f(r[k], kind)}{star}</td>"

    body = "".join(
        f"<tr><td><a href='/dashboard?loc={quote(r['loc'])}'><b>{escape(r['loc'])}</b></a></td>"
        f"<td class=num>{r['now']}</td><td class=num>{r['off']}</td><td class=num>{r['risk']}</td>"
        + cell(r, "avg_stock") + f"<td class=num>{r['sold']}</td>" + cell(r, "avg_sale") + cell(r, "avg_checkin")
        + cell(r, "avg_recon", "$") + cell(r, "first_run", "%") + "</tr>" for r in rows)
    unset = next((r for r in rows if r["loc"] == "Not set"), None)
    note = ""
    if unset and unset["now"]:
        note = (f"<p class=sm>{unset['now']} cars in stock have no processing location yet. New cars get one at "
                f"check-in. Owners can set the rest once from where they are now: Settings &gt; People &gt; "
                f"Roles and permissions &gt; <b>Set from where cars are now</b>.</p>")
    return (f"<div class=card><p class=sm>Each car belongs to the location that checked it in "
            f"({escape(', '.join(roles.locations(j)))}). ★ = best of our locations for that column. "
            f"Sold = sold or gone in the last {days} days.</p><div class=chips>{per}</div>"
            f"<div class=tw><table><tr><th>Location</th><th>In stock now</th>"
            f"<th>Off track</th><th>At risk</th><th>Avg days in stock</th><th>Sold</th>"
            f"<th>Avg days purchase to sale</th><th>Avg days purchase to check-in</th><th>Avg recon $ per car</th>"
            f"<th>Sold on first run date</th></tr>{body}</table></div>{note}"
            f"<p class=sm>Tap a location to see its cars on the recon board.</p></div>")


def board_filter(j: "Jimmy", snap: "Snapshot", loc: str) -> tuple["Snapshot", str]:
    """The recon board for one location ('Not set' = cars with none yet), and the chips to switch."""
    from . import roles
    from .models import Snapshot
    locs = roles.locations(j)
    loc = loc if loc in locs + ["Not set"] else ""
    view = snap
    if loc:
        view = Snapshot(cars=[c for c in snap.cars if (of(j, c) or "Not set") == loc], vendors=snap.vendors, team=snap.team)
    chips = "".join(
        f"<a{' class=on aria-current=page' if (x == loc or (not x and not loc)) else ''} "
        f"href='/dashboard{'?loc=' + quote(x) if x else ''}'>{escape(x or 'All locations')}</a>"
        for x in [""] + locs + ["Not set"])
    return view, f"<style>{CHIPS_CSS}</style><div class=locf>{chips}</div>"


# buttons, not plain links (Dec 25); "main" in front so the dashboard's own link look doesn't win
CHIPS_CSS = ("main .locf{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 10px}"
             "main div.locf a{display:inline-flex;align-items:center;min-height:38px;padding:0 16px;border-radius:999px;box-sizing:border-box;"
             "border:1px solid #c9cdd3;background:#fff;color:#33373d;font-size:14px;font-weight:600;text-decoration:none}"
             "main div.locf a:hover{background:#f1f2f4}main div.locf a.on{background:#33373d;border-color:#33373d;color:#fff}"
             "@media screen and (max-width:760px){main div.locf a{min-height:44px}}")


def car_box(j: "Jimmy", car: "Car", base: str, viewer: Any, me: str) -> str:
    """Processing location line on the car page, with a change box for managers."""
    from . import search
    rec = saved(j, car.id)
    loc = rec.get("loc") or ""
    now = of(j, car) if not loc else ""
    line = (f"<b>Processing location:</b> {escape(loc)} <span class=sm>({escape(rec.get('how') or '')}"
            f"{', ' + escape(rec.get('by')) if rec.get('by') else ''})</span>" if loc else
            f"<b>Processing location:</b> not set yet <span class=sm>(set at check-in"
            f"{'; work goes by where it is now: ' + escape(now) if now else ''})</span>")
    form = ""
    if search.can_edit(j, viewer):
        form = (f"<details style='margin-top:4px'><summary>Change processing location</summary>"
                f"<form method=post action='{base}/act'><input type=hidden name=me value='{escape(me)}'>"
                f"<input type=hidden name=action value=procloc>{select(j, 'loc', loc)} <button>Save</button>"
                f"<div class=sm>Logged with your name. Stats move with it.</div></form></details>")
    return f"<div class=card id=procloc>{line}{form}</div>"


def act(j: "Jimmy", car: "Car", p: "Person", form: dict[str, str]) -> str:
    from . import search
    if not search.can_edit(j, p):
        return "Only managers and owners can change a car's processing location."
    loc = form.get("loc", "")
    if stamp(j, car, loc, p.name, "changed", force=True):
        return f"Processing location set to {loc}."
    return "Pick one of our locations." if not loc else f"It's already {loc}."
