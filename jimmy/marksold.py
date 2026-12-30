"""One upload marks the cars sold (Marc, Dec 29: Rob typed every sale into Kintone at 2 PM on sale day and asked to skip it).

When a Manheim Sales export comes in (Office > Auction & NextGear, Deal Jacket Closing, or sent to Jimmy), each sale on it
sets the car's Kintone record to SOLD with the sale's date and price, through carstatus.set_status like the car page does.
Sold Price is the file's Sale price, before auction fees: all 61 December sales Marc's Kintone export shares with the
Manheim files had the same date and the same amount.

Which sales count
* From START on, and no older than DAYS days. Marc loads sales back to June to match payments; those never change a status.
* Only a VIN's newest sale. "Buyer withdrew", or a Sales ARB claim that says the car came back: never marked. "In progress"
  and "Buyer bought" are still sales.
* Only a car that is In stock or Pending, found by its whole VIN. One already Sold is left as a person typed it; only a blank
  date or price is filled in. A different price is reported, not changed.
* Each sale is used once (KEY). A car put back in stock afterwards stays there when the next file still lists the sale.
* A resale is its own sale, so a car that came back and sold again is marked again.
* Both a date and a price, or nothing (Marc, Dec 22).

Anything else is listed on Auction & NextGear with the reason, and "Check again" retries it. plan() is worked out live and
writes nothing, so a car someone fixes drops off by itself. Whoever may upload the file (Owners, Billing) sets this off: the
status comes from Manheim's file, not from them. Nothing is written in read-only mode, and nobody is texted.
"""
from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from . import carstatus
from .models import IN_STOCK, NO_STATUS, PENDING, SOLD, Car, Person, is_void
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Snapshot

START = date(2027, 1, 1)  # sales before this were typed into Kintone by hand
DAYS = 14
SAME = 3  # days: a sold date typed this close to Manheim's is the same sale
KEY = "marksold:"  # + VIN:sale time -> {"how": sold / filled / already, "stock", "price", "by", "at"}
GIVE_UP = 3  # refusals in a row: Kintone is down, stop asking
TITLE = "Marked sold from Manheim's file"
_lock = threading.Lock()


def since(j: "Jimmy") -> date:
    return max(START, j.today() - timedelta(days=DAYS))


def _key(s: dict) -> str:
    return f"{KEY}{s['vin']}:{s['sale_ts']}"


def _done(j: "Jimmy") -> dict[str, dict]:
    return {k: json.loads(v) for k, v in j.db.get_prefix(KEY).items()}


def _price(car: Car) -> float | None:
    from .salearb import _find, _money
    return _money(_find(car.details, "sold price", "soldprice")) or getattr(car, "sold_price", None) or None


def _newest(j: "Jimmy") -> list[dict]:
    """Each VIN's newest sale, when it's recent enough."""
    from . import statements
    out: dict[str, dict] = {}
    for s in statements.sales(j):  # newest first
        out.setdefault(s["vin"], s)
    return [s for s in out.values() if s["sale_date"] >= since(j).isoformat()]


# ---- what each sale calls for ----------------------------------------------------------------------
def _put_back(j: "Jimmy", car: Car, s: dict, events: list[dict]) -> str | None:
    """Someone put this car back in stock after this very sale: '' (the Car came back form, nothing to say) or why it
    needs a look. None: nobody did."""
    from . import cameback
    sold = date.fromisoformat(s["sale_date"])
    r = cameback.last(j, car.id)
    earlier = False
    if r is not None:
        on = date.fromisoformat(r["sold_on"]) if r["sold_on"] else None
        if (abs((on - sold).days) <= SAME) if on else r["back"] >= s["sale_date"]:
            return ""
        earlier = on is not None and on < sold  # it came back from an earlier sale, maybe recorded after this one
    e = next((e for e in reversed(events) if e["kind"] == "status"), None)
    if e is None or e["status"] != IN_STOCK or local(j.cfg, e["ts"]).replace(tzinfo=None) < datetime.fromisoformat(s["sale_ts"]):
        return None
    if earlier and local(j.cfg, datetime.fromisoformat(r["ts"])) >= local(j.cfg, e["ts"]):
        return None
    return f"{e['by']} put it back in stock {fmt_date(local(j.cfg, e['ts']).date())}, after this sale"


def _undone(j: "Jimmy", s: dict) -> bool:
    """A Sales ARB claim says this sale was undone, before Manheim's file does."""
    from . import salesreport
    return any(r["sale_ts"] == s["sale_ts"] and r["status"] == "Undone" for r in salesreport.rows(j, s["vin"]))


def plan(j: "Jimmy", snap: "Snapshot") -> list[dict]:
    """Every recent sale with what it calls for: act = mark / fill / already / hold (why says it) / back. Writes nothing."""
    from .statements import UNDONE, _d, _m, _vin
    ss = _newest(j)
    if not ss:
        return []
    k, done, events = carstatus._store(j), _done(j), carstatus.history(j)
    sold: dict[str, list[Car]] = {}
    for c in k.sold_since(date.fromisoformat(min(s["sale_date"] for s in ss)) - timedelta(days=SAME)):
        sold.setdefault(_vin(c.vin), []).append(c)
    opened: dict[str, list[Car]] = {}
    for c in snap.cars:
        if c.status in (IN_STOCK, PENDING):
            opened.setdefault(_vin(c.vin), []).append(c)

    def one(s: dict) -> tuple[str, Car | None, str]:
        on, price = date.fromisoformat(s["sale_date"]), s["sale_price"]

        def typed(c: Car) -> tuple[str, Car, str]:
            have = _price(c)
            if s["arb_status"] == UNDONE:
                return "back", c, ""
            if c.sold_date is None or have is None:
                return ("fill", c, "") if price and price > 0 and (have is None or abs(have - price) < 1) else (
                    "hold", c, "Kintone has it sold with something missing, and the file can't fill it in")
            return ("already", c, "") if not price or abs(have - price) < 1 else (
                "hold", c, f"Kintone says it sold for {_m(have)}, Manheim's file says {_m(price)}. Nothing was changed")
        hit = next((c for c in sold.get(s["vin"], []) if c.sold_date and abs((c.sold_date - on).days) <= SAME), None)
        if hit is not None:
            return typed(hit)
        if s["arb_status"] == UNDONE:
            return "back", None, ""
        cars = opened.get(s["vin"], [])
        if not cars:
            c = k.one_car(vin=s["vin"])
            if c is None:
                return "hold", None, "no car in Kintone has this VIN"
            if is_void(c.status):
                return "hold", c, "Kintone has it as Voided"
            if (c.status or "").upper() == SOLD:
                if c.sold_date is None:
                    return typed(c)
                if c.sold_date > on:
                    return "already", c, ""
                return "hold", c, (f"Kintone still has it sold {fmt_date(c.sold_date)}, an earlier sale. On its page, tap In stock and fill in "
                                   "the form, then press Check again")
            return "hold", c, "its status is blank in Kintone" if c.status in ("", NO_STATUS) else f"Kintone's status is {c.status}"
        c = cars[0]
        if len(cars) > 1:
            return "hold", c, f"{len(cars)} cars in stock have this VIN ({', '.join(x.stock for x in cars)})"
        if not price or price <= 0:
            return "hold", c, "the file has no sale price"
        if on > j.today():
            return "hold", c, "the file's sale date is in the future"
        if c.purchase_date and c.purchase_date > on:
            return "hold", c, f"we bought it {fmt_date(c.purchase_date)}, after this sale"
        why = _put_back(j, c, s, events.get(s["vin"], []))
        if why is not None:
            return ("hold" if why else "back"), c, why
        if _undone(j, s):
            return "back", c, ""
        if _key(s) in done:
            return "hold", c, f"it was Sold in Kintone, and now says {carstatus.LABELS[c.status]} again"
        return "mark", c, ""
    out = []
    for s in sorted(ss, key=lambda x: x["sale_ts"]):
        act, car, why = one(s)
        out.append({"sale": s, "act": act, "car": car, "why": why, "when": _d(s["sale_date"]),
                    "name": (car.stock if car else "") or s["vin"][-6:]})
    return out


# ---- doing it ---------------------------------------------------------------------------------------
def run(j: "Jimmy", by: str) -> str:
    """Mark what plan() says, from a fresh read of Kintone. Returns what to tell the person."""
    if not _newest(j):
        return f"No car's status changed: only sales from {fmt_date(since(j))} on do that."
    if j.cfg.read_only:
        return "No car was marked sold: Jimmy is in read-only mode."
    with _lock:
        raw = getattr(j, "kintone_raw", None)
        if hasattr(raw, "recent"):
            raw.recent.clear()  # someone may have typed a sale a minute ago
        items = plan(j, j.k.snapshot())
        k = carstatus._store(j)
        to_code = k.sold_to_code() if hasattr(k, "sold_to_code") else ""
        who = Person(id="", name=f"Jimmy (Manheim file from {by})", kind="team")
        marked, filled, failed, had, in_a_row = [], [], [], 0, 0
        for x in items:
            s, car = x["sale"], x["car"]
            how = {"mark": "sold", "fill": "filled", "already": "already"}.get(x["act"])
            if how is None:
                continue
            if how == "already":
                had += 1
            else:
                if in_a_row >= GIVE_UP:
                    failed.append(x["name"])
                    continue
                where = "" if to_code and str((car.details or {}).get(to_code) or "").strip() else (
                    "OVE" if (s["channel"] or "").upper() == "OVE" else "Manheim")
                ok, said = carstatus.set_status(
                    j, who, car_id=car.id, vin=s["vin"], stock=car.stock, ymm=" ".join(y for y in (car.year, car.make, car.model) if y),
                    old=car.status, new=SOLD, sold_date=(car.sold_date.isoformat() if how == "filled" and car.sold_date else s["sale_date"]),
                    sold_price=f"{s['sale_price']:.2f}", how="Auction", by_file=True, sold_to=where)
                if not ok:
                    in_a_row += 1
                    failed.append(x["name"])
                    j.db.log("marksold_failed", car_id=car.id, person=by, sale=s["sale_ts"], error=said[:300])
                    continue
                in_a_row = 0
                (marked if how == "sold" else filled).append(x["name"])
            if j.db.get(_key(s)) is None or how != "already":
                j.db.put(_key(s), json.dumps({"how": how, "stock": x["name"], "vin": s["vin"], "price": s["sale_price"],
                                              "date": s["sale_date"], "by": by, "at": j.now().isoformat()}))
        held = [x for x in items if x["act"] == "hold"]
    j.db.log("sales_marked", person=by, actor=by, marked=marked, filled=filled, already=had, failed=failed,
             held={x["name"]: x["why"] for x in held})
    n = len(marked)
    out = [f"{n} car{'s' if n != 1 else ''} marked Sold in Kintone with the date and price" + (f": {_few(marked)}." if n else ".")]
    if filled:
        out.append(f"Filled in the missing sold date or price on {_few(filled)}.")
    if had:
        out.append(f"{had} already Sold there.")
    if failed:
        out.append(f"Kintone didn't take {_few(failed)}: press Check again on Auction & NextGear.")
    if held:
        out.append(f"{len(held)} need{'s' if len(held) == 1 else ''} a look, listed on Auction & NextGear: {_few([x['name'] for x in held])}.")
    return " ".join(out)


def _few(xs: list[str], n: int = 12) -> str:
    return ", ".join(xs[:n]) + (f" and {len(xs) - n} more" if len(xs) > n else "")


def after_upload(j: "Jimmy", by: str) -> str:
    """The file is already filed: trouble here must not lose it."""
    try:
        return run(j, by)
    except Exception as e:  # noqa: BLE001
        j.db.log("marksold_failed", person=by, error=repr(e)[:400])
        return "The sales are saved, but Jimmy couldn't finish marking cars sold in Kintone. Press Check again on Auction & NextGear."


# ---- on Auction & NextGear ---------------------------------------------------------------------------
def section(j: "Jimmy", snap: "Snapshot", carlink: Any) -> str:
    from .statements import _d, _m
    try:
        items = plan(j, snap)
    except Exception as e:  # noqa: BLE001  (the rest of the page still works)
        j.db.log("marksold_failed", error=repr(e)[:400])
        return f"<h2 id=marksold>{TITLE}</h2><div class='card stm'><p>Kintone couldn't be read just now. Reload the page in a minute.</p></div>"
    day = since(j).isoformat()
    done = sorted((d for d in _done(j).values() if d["how"] != "already" and d["date"] >= day), key=lambda d: (d["date"], d["stock"]), reverse=True)
    look = [x for x in items if x["act"] in ("hold", "mark", "fill")]
    if not look and not done:
        return ""

    def name(x: dict) -> str:
        c, n = x["car"], f"<b>{escape(x['name'])}</b>"
        return (f"<a href='{escape(carlink(c), quote=True)}'>{n}</a>" if c is not None else n) + f"<br><small>{escape(x['sale']['ymm'] or '')}</small>"
    h = f"<h2 id=marksold>{TITLE}</h2><div class='card stm'>"
    if look:
        rows = "".join(f"<tr><td>{name(x)}</td><td>{x['when']}</td><td class=num>{_m(x['sale']['sale_price'])}</td>"
                       f"<td>{escape((x['why'] or 'Not marked sold yet')[:1].upper() + (x['why'] or 'Not marked sold yet')[1:])}.</td></tr>" for x in look)
        h += (f"<p class=warn style='margin-top:0'>{len(look)} sale{'s' if len(look) != 1 else ''} need{'s' if len(look) == 1 else ''} a look</p>"
              f"<table><tr><th>Car</th><th>Sold</th><th class=num>Sale price</th><th>Why</th></tr>{rows}</table>"
              "<form method=post action=/dashboard/statements/marksold style='margin:12px 0'><button>Check again</button></form>")
    if done:
        rows = "".join(f"<tr><td><b>{escape(d['stock'])}</b></td><td>{_d(d['date'])}</td><td class=num>{_m(d['price'])}</td>"
                       f"<td>{'Marked Sold' if d['how'] == 'sold' else 'Missing date or price filled in'}</td></tr>" for d in done)
        h += (f"<details{'' if look else ' open'}><summary>{len(done)} marked in the last {DAYS} days</summary><table><tr><th>Stock</th><th>Sold</th>"
              f"<th class=num>Sale price</th><th>In Kintone</th></tr>{rows}</table></details>")
    return h + "<p class=muted style='margin-bottom:0'>Wrong one? Change its status at the top of its car page. The next file won't mark that sale again.</p></div>"
