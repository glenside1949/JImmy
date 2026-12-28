"""A sold car keeps its page (Marc, Dec 22: "The car page should never go away", "along with the audit history").

Jimmy's working screens only read the cars that are IN STOCK or PENDING, so a car marked SOLD used to lose its page,
although everything about it was still stored: Kintone keeps the record, and Jimmy's own photos, inspections, costs,
notes, estimates, moves and history are kept by the car's Kintone record number and are never removed at the sale.

* get() is carpage.find() plus one read of that single record in Kintone when the car isn't in stock. Sold cars are
  never added to snapshot(): every page copies that, and they would show up on the board, run list and vendor lists.
* The page is the car's normal page, marked Sold, and view only: the only things that still work are team notes and
  asks, and the Status box (owners and managers put a car back in stock). Every other form is left out, and every
  other save is refused because those handlers only find cars in stock. Opening it writes nothing to Kintone or to
  the car's records, and sends nothing. The one thing logged is that the page was opened, as for any car.
* Who sees what is the same as for a car in stock. What it sold for is only for Owners and Billing (carmoney.can_see).
  Vendors don't get a sold car's page.
* A VIN with more than one record (bought twice, or an empty copy) shows the one with the latest sale.
"""
from __future__ import annotations

import hmac
import re
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from .models import IN_STOCK, NO_STATUS, PENDING, Car, Snapshot, is_void
from .util import fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy

ACTIONS = {"comment", "answer_ask", "car_status", "came_back"}  # what a sold car's page can still do
VIEW_ONLY = "This car is sold, so its page is view only. You can still add a note."
VOID_ONLY = "Our purchase of this car was undone, so its page is view only. You can still add a note."
BLANK_ONLY = ("Status is blank in Kintone, so this car isn't in stock and isn't on the board, the run list or anyone's list. "
              "Its page is view only until its status is set. You can still add a note.")
# sale money among Kintone's own fields: the car had none of these while it was in stock
SALE_MONEY = ("sold for", "sold price", "sold amount", "sale price", "net sold", "payoff", "unapplied", "etf", "title note", "profit",
              "gross")


def is_sold(car: Car) -> bool:
    return (car.status or IN_STOCK).upper() not in (IN_STOCK, PENDING)


def view_note(car: Car) -> str:
    return VOID_ONLY if is_void(car.status) else BLANK_ONLY if car.status == NO_STATUS else VIEW_ONLY


def _store(j: "Jimmy") -> Any:
    """The part of the store that reads one car: Jimmy's saved values over Kintone's record (lean.py)."""
    k = j.k
    while k is not None and not hasattr(type(k), "one_car"):
        k = vars(k).get("inner") or vars(k).get("cars")
    return k


def load(j: "Jimmy", *, vin: str = "", stock: str = "") -> Car | None:
    """The car that has left the stock list, by its whole VIN or stock number, or None."""
    k = _store(j)
    if k is None:
        return None
    car, err = None, ""
    try:
        car = k.one_car(vin=vin, stock=stock)
    except Exception as e:  # noqa: BLE001  (try the sold list, which finds the record number)
        err = f"{e.__class__.__name__}: {e}"[:300]
    if car is None:  # typed another way in Kintone (spaces, small letters): the sold list has its record number
        from . import titles
        want = (vin or stock).strip().upper()
        rows, err2 = titles._sold_live(j)
        hit = next((r for r in reversed(rows) if r["vin" if vin else "stock"].strip().upper() == want), None)
        err = err or err2
        try:
            car = k.one_car(car_id=hit["car_id"]) if hit else None
        except Exception as e:  # noqa: BLE001
            err = f"{e.__class__.__name__}: {e}"[:300]
    if car is None:
        if err:
            j.db.log("sold_car_failed", query=vin or stock, error=err)
        return None
    from . import carreports, checkinimport  # the same fill-ins snapshot() gets (readonly.py)
    one = Snapshot(cars=[car], vendors=[], team=[])
    checkinimport.apply(j.db, one)
    carreports.apply(j.db, one)
    return car


def get(j: "Jimmy", snap: Snapshot, c: str, k: str) -> Car | None:
    """carpage.find(), and a car that has left the stock list too. For pages and files, never for saving."""
    from . import carpage
    car = carpage.find(j.cfg, snap, c, k)
    if car is not None or not hmac.compare_digest(carpage.code(j.cfg, k), c or ""):
        return car
    k = k.strip().upper()
    car = load(j, stock=k.removeprefix("STOCK-")) if k.startswith("STOCK-") else load(j, vin=k)
    if car is not None:
        snap.cars.append(car)  # this request's own copy: notes and history look the car up in it
    return car


def path(cfg: Any, vin: str, stock: str) -> str:
    """The car page's address, from what the sold list has."""
    from . import carpage
    k = ((vin or "").strip() or f"stock-{stock}").upper()
    return f"/car/{carpage.code(cfg, k)}/{k}"


def lookup(j: "Jimmy", number: str) -> dict | None:
    """A whole stock number or VIN sold too long ago for the sold list, as one of its rows (search.py)."""
    k = _store(j)
    if k is None:
        return None
    try:
        car = k.one_car(**({"vin": number.upper()} if len(number) == 17 else {"stock": number.upper()}))
    except Exception as e:  # noqa: BLE001  (search still answers)
        j.db.log("sold_car_failed", query=number, error=f"{e.__class__.__name__}: {e}"[:300])
        return None
    if car is None or not is_sold(car):
        return None
    return {"car_id": car.id, "stock": car.stock, "vin": car.vin, "year": car.year, "make": car.make, "model": car.model,
            "sold_date": car.sold_date.isoformat() if car.sold_date else "", "source": car.source, "purchase": {}, "voided": is_void(car.status)}


# ---- the page ------------------------------------------------------------------------------
def badge(car: Car) -> str:
    if is_void(car.status):
        return "<span class=badge style='background:#6b7280;color:#fff'>Voided</span>"
    if car.status == NO_STATUS:
        return "<span class='badge warn'>No status in Kintone</span>"
    return f"<span class=badge style='background:#33373d;color:#fff'>Sold{' ' + fmt_date(car.sold_date) if car.sold_date else ''}</span>"


def in_stock_line(car: Car) -> str:
    out = fmt_date(car.purchase_date)
    if car.sold_date:
        out += f" to {fmt_date(car.sold_date)} ({(car.sold_date - car.purchase_date) // timedelta(days=1)} days)"
    return out


_FORM = re.compile(r"<form\b[^>]*\bmethod=['\"]?post\b.*?</form>", re.S | re.I)
_EMPTY = re.compile(r"<details\b[^>]*>\s*<summary\b[^>]*>(?:(?!</summary>).)*</summary>(?:\s|<div\b[^>]*>\s*</div>)*</details>",
                    re.S | re.I)


def view_only(html: str) -> str:
    """The page's sections without their forms, and without the fold-outs that only held one."""
    html = _FORM.sub("", html)
    while (less := _EMPTY.sub("", html)) != html:
        html = less
    return html
