"""Underwater cars (Marc, Dec 13: "I want to show which cars were underwater ...
bring in actual MMR").

A car is underwater when what it has cost us is more than it's worth at auction:

    cost so far = Purchase Price + recon + holding cost
      recon     = every recon step's approved estimate, invoice or estimate
                  (same as the owner home's recon spend)
      holding   = $27 per calendar day since purchase ($20 overhead + $7 interest,
                  both Settings tab values)
    underwater  = cost so far > MMR at purchase

Marc (Dec 13): compare against the MMR recorded when we bought the car, as is.
No depreciation or estimated "today" value.

MMR is never guessed. It comes from, newest choice first:
  1. a value an owner or manager typed or pasted on the Underwater page (kept in
     Jimmy's database with the date and who, logged as mmr_entered); or
  2. the car's MMR at purchase field in the Inventory app (picked on Settings > Owner settings, Inventory fields).
A car with no MMR or no Purchase Price is listed under "Can't tell yet" and is never
counted as above or below water.

Owners and managers only (it lives on the dashboard). Vendors and staff pages
never show it.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from .models import IN_STOCK, PENDING, Car, Snapshot
from .owner import day_cost, step_cost

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

KEY = "mmr:"  # db key prefix: mmr:<car id> -> {"value", "on", "by"}


@dataclass
class Row:
    car: Car
    price: float | None
    recon: float
    days: int
    hold: float
    mmr: float | None
    mmr_from: str  # "Inventory app" or "entered by Marc 12/13"

    @property
    def known(self) -> bool:
        return self.price is not None and self.mmr is not None

    @property
    def cost(self) -> float:
        return (self.price or 0) + self.recon + self.hold

    @property
    def gap(self) -> float:
        """MMR minus cost so far: below zero is underwater."""
        return (self.mmr or 0) - self.cost


def _m(x: float) -> str:
    return f"-${-x:,.0f}" if x < 0 else f"${x:,.0f}"


def entered(j: "Jimmy") -> dict[str, dict]:
    out = {}
    for k, v in j.db.get_prefix(KEY).items():
        try:
            d = json.loads(v)
        except ValueError:
            continue
        if d.get("value"):
            out[k[len(KEY):]] = d
    return out


def rows(j: "Jimmy", snap: Snapshot) -> list[Row]:
    today = j.today()
    per_day = day_cost(j)
    typed = entered(j)
    out = []
    for c in snap.cars:
        if c.status not in (IN_STOCK, PENDING):
            continue
        days = max((today - c.purchase_date).days, 0) if c.purchase_date else 0
        t = typed.get(c.id)
        if t:
            on = t.get("on", "")
            mmr, src = float(t["value"]), f"entered by {t.get('by') or '?'}" + (
                f" {int(on[5:7])}/{int(on[8:10])}" if len(on) >= 10 else "")
        elif c.mmr:
            mmr, src = float(c.mmr), "Inventory app"
        else:
            mmr, src = None, ""
        out.append(Row(c, c.purchase_price, sum(step_cost(s) for s in c.steps), days, days * per_day, mmr, src))
    return out


def summary(j: "Jimmy", snap: Snapshot) -> tuple[int, float, int, int]:
    """(cars underwater, total dollars under, cars with numbers, cars in stock) for the owner home tile."""
    rs = rows(j, snap)
    known = [r for r in rs if r.known]
    under = [r for r in known if r.gap < 0]
    return len(under), -sum(r.gap for r in under), len(known), len(rs)


def _find(snap: Snapshot, key: str) -> Car | None:
    k = key.strip().upper()
    if not k:
        return None
    for c in snap.cars:
        if c.status in (IN_STOCK, PENDING) and k in (c.stock.strip().upper(), c.vin.strip().upper()):
            return c
    if len(k) >= 6:  # last 6+ of the VIN
        hits = [c for c in snap.cars if c.status in (IN_STOCK, PENDING) and c.vin.upper().endswith(k)]
        if len(hits) == 1:
            return hits[0]
    return None


def save(j: "Jimmy", snap: Snapshot, by: str, text: str) -> str:
    """Save MMRs pasted as lines of "stock or VIN, MMR" (a CSV export works too).
    A blank or 0 MMR clears what was entered, so the Inventory field counts again."""
    saved, cleared, bad = 0, 0, []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        key, _, rest = line.replace("\t", ",").partition(",")
        car = _find(snap, key)
        if car is None:
            if not key.strip().lower().startswith(("stock", "vin")):  # skip a header row
                bad.append(key.strip()[:20])
            continue
        nums = re.findall(r"\d[\d,]*(?:\.\d+)?", rest)  # the last number on the line ("$14,250" works)
        if rest.strip() and not nums:
            bad.append(key.strip()[:20])
            continue
        val = float(nums[-1].replace(",", "")) if nums else 0.0
        if val <= 0:
            j.db.put(KEY + car.id, json.dumps({}))
            j.db.log("mmr_entered", car_id=car.id, person=by, actor=by, mmr=None)
            cleared += 1
            continue
        j.db.put(KEY + car.id, json.dumps({"value": round(val, 2), "on": j.today().isoformat(), "by": by}))
        j.db.log("mmr_entered", car_id=car.id, person=by, actor=by, mmr=round(val, 2))
        saved += 1
    msg = f"Saved {saved} MMR{'s' if saved != 1 else ''}." if saved else "No MMRs saved."
    if cleared:
        msg += f" Cleared {cleared}."
    if bad:
        msg += f" Couldn't match: {', '.join(bad[:8])}" + (" and more" if len(bad) > 8 else "") + "."
    return msg


def render(j: "Jimmy", snap: Snapshot, flash: str = "") -> str:
    from . import carpage
    from .dashboard import page
    rs = rows(j, snap)
    known = sorted((r for r in rs if r.known), key=lambda r: r.gap)
    under = [r for r in known if r.gap < 0]
    above = [r for r in known if r.gap >= 0]
    unknown = [r for r in rs if not r.known]
    per_day = day_cost(j)

    def link(c: Car) -> str:
        return (f"<a href='{escape(carpage.path(j.cfg, c))}'><b>{escape(c.stock or c.vin[-6:])}</b></a> "
                f"<small>{escape(f'{c.year} {c.make} {c.model}')}</small>")

    def table(group: list[Row], soon: bool = False) -> str:
        head = ("<tr><th>Car</th><th class=num>Days</th><th class=num>Purchase</th><th class=num>Recon</th>"
                f"<th class=num>Holding</th><th class=num>Cost so far</th><th class=num>MMR at purchase</th><th class=num>"
                f"{'Cushion' if soon else 'Under by'}</th>{'<th class=num>Underwater in</th>' if soon else ''}</tr>")
        body = "".join(
            f"<tr><td>{link(r.car)}</td><td class=num>{r.days}</td><td class=num>{_m(r.price or 0)}</td>"
            f"<td class=num>{_m(r.recon)}</td><td class=num>{_m(r.hold)}</td><td class=num><b>{_m(r.cost)}</b></td>"
            f"<td class=num>{_m(r.mmr or 0)}<br><small>{escape(r.mmr_from)}</small></td>"
            f"<td class=num><b style='color:{'#2e7d32' if r.gap >= 0 else '#c62828'}'>{_m(abs(r.gap))}</b></td>"
            + (f"<td class=num>{int(r.gap // per_day) if per_day else '-'} days</td>" if soon else "") + "</tr>"
            for r in group)
        return f"<div class=tw><table>{head}{body}</table></div>"

    total_under = -sum(r.gap for r in under)
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    top = (f"<div class=card><p style='margin:0'><b style='font-size:22px;color:#c62828'>{len(under)}</b> of "
           f"{len(known)} cars with an MMR at purchase are underwater, <b>{_m(total_under)}</b> in all. "
           f"{len(unknown)} more can't be checked yet.</p><p class=muted style='margin:6px 0 0'>Cost so far = Purchase "
           f"Price + recon (approved estimate, invoice or estimate) + ${per_day:g} a calendar day since purchase. "
           "Underwater = cost so far is more than the MMR at purchase.</p></div>")
    sec_under = (f"<div class=card><h3 style='margin-top:0'>Underwater ({len(under)})</h3>"
                 + (table(under) if under else "<p>No cars with an MMR at purchase are underwater.</p>") + "</div>")
    sec_above = (f"<div class=card><h3 style='margin-top:0'>Above water ({len(above)})</h3><p class=muted>Closest "
                 f"first. Underwater in = days until holding cost eats the cushion, with no more recon.</p>"
                 + table(above, soon=True) + "</div>") if above else ""
    miss = "".join(
        f"<tr><td>{link(r.car)}</td><td>{'missing' if r.price is None else _m(r.price)}</td>"
        f"<td>{'missing' if r.mmr is None else _m(r.mmr)}</td></tr>" for r in unknown)
    sec_unknown = (f"<div class=card><h3 style='margin-top:0'>Can't tell yet ({len(unknown)})</h3><p class=muted>"
                   "Jimmy needs both a Purchase Price and an MMR at purchase. It never guesses either one.</p>"
                   f"<div class=tw><table><tr><th>Car</th><th>Purchase Price</th><th>MMR at purchase</th></tr>{miss}</table></div>"
                   "</div>") if unknown else ""
    form = ("<div class=card><h3 style='margin-top:0'>Enter MMRs at purchase</h3><p class=muted>One car per line: stock number or "
            "VIN, then the MMR at purchase. Pasting columns from a spreadsheet works. What you enter here is used instead of the "
            "Inventory app's MMR at purchase field and is dated and logged. A 0 clears it.</p>"
            "<form method=post action='/dashboard/underwater'><textarea name=mmrs rows=5 style='width:100%' "
            "placeholder='G1234, 14250&#10;1FTEW1EP5JKD12345, 22100'></textarea><button>Save MMRs</button></form></div>")
    css = ("<style>.num{text-align:right;white-space:nowrap}td,th{padding:7px 8px;border-bottom:1px solid #eee;"
           "vertical-align:top}th{text-align:left;font-size:13px;color:#555}textarea{font:inherit;padding:8px;"
           "border:1px solid #ccc;border-radius:8px;box-sizing:border-box}</style>")
    used = (getattr(getattr(j, "kintone_raw", None), "used", {}) or {})
    pick = (f"<div class=card><b>Where the numbers come from:</b> MMR at purchase "
            + (f"from the <code>{escape(used['mmr'])}</code> field" if used.get("mmr") else
               "<span class='tag late'>no field found yet</span>")
            + ", Purchase Price "
            + (f"from <code>{escape(used['purchase_price'])}</code>" if used.get("purchase_price") else
               "<span class='tag late'>no field found yet</span>")
            + ". <a href='/dashboard/settings/connections#fields'>Pick the fields in Settings &gt; Kintone &amp; Jimmy Lists</a> (owners).</div>")
    body = css + fl + top + pick + sec_under + sec_above + sec_unknown + form
    return page("Underwater cars", "Glenside Auto Sales · owners and managers", body)
