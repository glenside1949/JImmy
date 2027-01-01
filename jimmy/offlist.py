"""Cars that aren't on the stock list any more, for costs, papers and emails (Marc, Dec 31: "add the VIN numbers of the old
cars that we sold this year so that the NO MATCH doesn't come up and it can say the date the car sold").

snapshot() only has cars that are in stock or pending. A cost for a sold car, or one with a blank Status in Kintone (cars that
came back), never found its car. Nothing has to be loaded: the car's own record is read by its number (soldcar.py).

* find()  one number a person typed, or on a cost: the whole stock number, the whole VIN, or 6 or more from the end of it.
* own()   a copy of the snapshot with the cars some papers or emails name. Always a copy: these cars must never get on the
          board, the run list or anyone's to-do list. Numbers read out of an email could be anything, so there only cars bought or
          sold in the last RECENT days count, and a number nobody has is asked about once a day.
* What was found is kept (id, stock, VIN, status, sold date), so pages show it without asking again.
Nothing here writes to Kintone.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import replace
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Iterable

from .models import NO_STATUS, Car, Snapshot, is_void

if TYPE_CHECKING:
    from .engine import Jimmy

K_CARS, K_MISSED = "offlist:cars", "offlist:missed"
RECENT = 400  # days
MOST = 12  # numbers looked up for one paper or email
NUMBER = re.compile(r"(?<![\w$.@/-])(?:[A-Za-z0-9]{6,8}|[A-Za-z0-9]{17})(?![\w@/-]|\.\d)")


def words(car: Car) -> str:
    """"sold 12/22/2026", for a page or a message."""
    if is_void(car.status):
        return "voided"
    if car.status == NO_STATUS:
        return "no Status in Kintone"
    return "sold" + (f" {car.sold_date.month}/{car.sold_date.day}/{car.sold_date.year}" if car.sold_date else "")


def off(car: Car) -> bool:
    from .soldcar import is_sold
    return is_sold(car)


def known(j: "Jimmy") -> dict[str, Car]:
    """Every car found this way before, by its id, as it was then."""
    out = {}
    for i, v in json.loads(j.db.get(K_CARS) or "{}").items():
        out[i] = Car(id=i, **{**v, "sold_date": date.fromisoformat(v["sold_date"]) if v.get("sold_date") else None})
    return out


def _keep(j: "Jimmy", car: Car) -> None:
    all_ = json.loads(j.db.get(K_CARS) or "{}")
    row = {**{k: str(getattr(car, k) or "") for k in ("stock", "vin", "year", "make", "model", "status")},
           "sold_date": car.sold_date.isoformat() if car.sold_date else ""}
    if all_.get(car.id) != row:
        all_[car.id] = row
        j.db.put(K_CARS, json.dumps(all_))


def _sold(j: "Jimmy") -> list[dict]:
    """Every car sold in the last RECENT days, to look up the end of a VIN. Kept ten minutes: one run looks up many."""
    at, rows = getattr(j, "_offlist_sold", (0.0, []))
    raw = getattr(j, "kintone_raw", None)
    if (at and time.monotonic() - at < 600) or raw is None or not hasattr(raw, "sold_records"):
        return rows
    try:
        rows = raw.sold_records(j.today() - timedelta(days=RECENT))
        j._offlist_sold = (time.monotonic(), rows)
    except Exception as e:  # noqa: BLE001  tried again on the next run
        j.db.log("sold_cars_failed", error=f"{e.__class__.__name__}: {e}"[:300])
    return rows


def find(j: "Jimmy", snap: Snapshot, number: str, recent: bool = False) -> Car | None:
    """The one car with this stock number or VIN ending: on the stock list first, else sold, voided or with no status."""
    from . import arbitration, soldcar
    n = re.sub(r"[^A-Za-z0-9]", "", number or "").upper()
    car = arbitration.find_car(snap, number) or arbitration.find_car(snap, n)
    if car is not None or len(n) < 5 or not re.search(r"\d", n):
        return car
    car = soldcar.load(j, vin=n) if len(n) == 17 else soldcar.load(j, stock=n)
    if car is None and 6 <= len(n) < 17:
        vins = {r["vin"].strip().upper() for r in _sold(j) if (r["vin"] or "").strip().upper().endswith(n)}
        car = soldcar.load(j, vin=vins.pop()) if len(vins) == 1 else None
    if car is None:
        return None
    here = next((c for c in snap.cars if c.id == car.id or (car.vin and c.vin.upper() == car.vin.upper())), None)
    if here is not None:  # bought again, or back in stock
        return here
    if recent and max(car.sold_date or date.min, car.purchase_date or date.min) < j.today() - timedelta(days=RECENT):
        return None
    if off(car):
        _keep(j, car)
    return car


def own(j: "Jimmy", snap: Snapshot, ids: Iterable[str] = (), texts: Iterable[Any] = ()) -> Snapshot:
    """A copy of the snapshot, with the kept cars of these ids and the cars these texts name."""
    out = replace(snap, cars=list(snap.cars))
    have, vins = {c.id for c in out.cars}, {c.vin.upper() for c in out.cars if c.vin}
    want = [i for i in dict.fromkeys(ids or ()) if i and i not in have]
    if want:
        cars = known(j)
        out.cars += [cars[i] for i in want if i in cars and cars[i].vin.upper() not in vins]
    nums = list(dict.fromkeys(n.upper() for t in texts if t for n in NUMBER.findall(str(t)) if re.search(r"\d", n)))
    if not nums:
        return out
    from . import arbitration
    today = j.today().isoformat()
    missed = {k: v for k, v in json.loads(j.db.get(K_MISSED) or "{}").items() if v == today}
    new = [n for n in nums if n not in missed and arbitration.find_car(out, n) is None][:MOST]
    for n in new:
        car = find(j, out, n, recent=True)
        if car is None:
            missed[n] = today
        elif all(c.id != car.id for c in out.cars):
            out.cars.append(car)
    if new:
        j.db.put(K_MISSED, json.dumps(missed))
    return out
