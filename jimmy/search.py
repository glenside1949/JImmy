"""Find any car (Marc, Dec 11): one search box on the recon board and on
every team member's daily page.

Search by stock number, last 6 of the VIN (any part works), year, make,
Model & Trim, vendor or location: "4471", "silverado 4471", "camry keystone",
"overflow". Every word has to match. The box has the mic, so someone on the
lot can say "Silverado 4471".

Who sees what:
* Managers and owners (Team tab role Manager or Owner): every car, each with
  a link to its car page where they can edit it. Every edit is logged with
  who changed what and when.
* Other staff (drivers, detail, parts, buyers, inspectors): every car, view
  only: where it is, the step it's on, its next stop and the auction run.
  No prices. They still check off only their own tasks.
* Vendors: no search. They see only the cars assigned to them, as before.
* The shared recon board link: the same results as a manager, but its car
  pages open view only, since the board link isn't one person. Managers who
  want to edit use the board link on their own list (/t/<code>/board).

Every search is logged (who, what they typed, how many cars matched).
"""
from __future__ import annotations

import re
from html import escape
from typing import TYPE_CHECKING, Any

from . import assign, carpage
from .models import AT_VENDOR, DONE, IN_STOCK, SOLD, Car, Person, Snapshot
from .todo import CSS as TODO_CSS
from .util import AVATAR, FOOTER, SPEECH_JS, fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy

# What people say vs. what Kintone has.
ALIASES = {"chevy": "chevrolet", "vw": "volkswagen", "merc": "mercedes", "benz": "mercedes",
           "caddy": "cadillac", "olds": "oldsmobile", "lexis": "lexus", "hyundia": "hyundai"}
# Words that speech or habit adds and that mean nothing to the search.
FILLER = {"stock", "number", "no", "vin", "the", "a", "car", "#", "find", "show", "me", "at", "in", "is", "where"}
SPOKEN = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
          "six": "6", "seven": "7", "eight": "8", "nine": "9"}


def can_search(p: Person | None) -> bool:
    return p is not None and p.kind == "team"


def can_edit(j: "Jimmy", p: Person | None) -> bool:
    return assign.can_manage(j, p)


def words(q: str) -> list[str]:
    q = (q or "").lower().replace("#", " ")
    q = re.sub(r"[^\w\s\-./]", " ", q)
    out: list[str] = []
    digits = ""
    for w in q.split():
        w = w.strip(".-/")
        if w in SPOKEN:  # "four four seven one" -> 4471
            digits += SPOKEN[w]
            continue
        if digits:
            out.append(digits)
            digits = ""
        if not w or w in FILLER:
            continue
        out.append(ALIASES.get(w, w))
    if digits:
        out.append(digits)
    return out


def _vendors(car: Car) -> list[str]:
    return [s.vendor for s in car.steps if s.vendor]


def _hay(car: Car) -> str:
    return " ".join([car.year, car.make, car.model, car.current_location, car.next_destination,
                     car.status] + _vendors(car) + [s.type for s in car.open_steps()]).lower()


def _score(car: Car, ws: list[str]) -> int:
    """0 = no match. Higher = better."""
    if not ws:
        return 0
    stock, vin, hay = car.stock.lower(), (car.vin or "").lower(), _hay(car)
    total = 0
    for w in ws:
        if w == stock:
            total += 100
        elif w.isdigit() and stock.startswith(w):
            total += 40
        elif len(w) >= 4 and vin.endswith(w):
            total += 80
        elif len(w) >= 5 and w in vin:
            total += 30
        elif w.isdigit() and len(w) == 4 and w == car.year:
            total += 10
        elif w in hay:
            total += 10 if re.search(rf"\b{re.escape(w)}", hay) else 4
        elif w.isdigit() and w in stock:
            total += 5
        else:
            return 0  # every word has to match
    if car.status == IN_STOCK:
        total += 3
    return total


def find(snap: Snapshot, q: str, limit: int = 40) -> list[Car]:
    ws = words(q)
    scored = [(s, c) for c in snap.cars if (s := _score(c, ws))]
    scored.sort(key=lambda x: (-x[0], x[1].status == SOLD, x[1].stock))
    return [c for _, c in scored[:limit]]


# ---- the box -------------------------------------------------------------------------
BOX_CSS = (".srch{display:flex;gap:6px;align-items:center;margin:10px 0 4px}.srch .microw{flex:1}"
           ".srch input{flex:1;font-size:16px;padding:10px 12px;border-radius:22px;border:1px solid #b8c2cf;margin:0}"
           ".srch button{border-radius:22px;margin:0;padding:10px 16px;font-size:15px;border:0;background:#14365d;color:#fff}")


def box(action: str, q: str = "", hint: str = "Find a car: stock, VIN, model…") -> str:
    """The search form. SPEECH_JS (already on every page) puts the mic beside it."""
    return (f"<form class=srch method=get action='{escape(action)}' role=search>"
            f"<input type=search name=q value='{escape(q)}' placeholder='{escape(hint)}' aria-label='Find a car' "
            "autocomplete=off enterkeyhint=search><button>Find</button></form>")


# ---- results -------------------------------------------------------------------------
def current_step(car: Car) -> str:
    open_ = car.open_steps()
    if not open_:
        return "Recon done" if car.steps else "No recon steps yet"
    s = next((x for x in open_ if x.status == AT_VENDOR), open_[0])
    out = f"{s.type}{' at ' + s.vendor if s.vendor else ''} · {s.status}"
    if s.due:
        out += f", due {fmt_date(s.due)}"
    return out


def _badge(car: Car) -> str:
    if car.status == SOLD:
        return "<span class='badge'>Sold</span>"
    if car.status != IN_STOCK:
        return f"<span class='badge'>{escape(car.status.title())}</span>"
    if car.off_track == "Yes":
        return "<span class='badge bad'>Off track</span>"
    if not car.target_sale:
        return "<span class='badge warn'>No run date</span>"
    return "<span class='badge ok'>On track</span>"


def result_card(j: "Jimmy", car: Car, me: str, manager: bool) -> str:
    from .transport import last_stop
    ymm = " ".join(x for x in (car.year, car.make, car.model) if x)
    rows = [("Where", escape(car.current_location or "Unknown")
             + (f" <small>({escape(car.location_type)})</small>" if car.location_type else "")),
            ("Step", escape(current_step(car)))]
    if car.next_destination and car.open_steps():
        rows.append(("Next stop", escape(car.next_destination)))
    if car.status == IN_STOCK:
        ls = last_stop(j, car)
        rows.append(("Auction", f"{fmt_date(car.target_sale)} sale · {escape(ls['state'])}" if car.target_sale
                     else "no Target Run Date"))
    pos = carpage.position(j, car)
    maps = (f" · <a href='https://www.google.com/maps?q={pos['lat']},{pos['lng']}'>map</a>" if pos else "")
    href = carpage.path(j.cfg, car) + (f"?me={escape(me)}" if me else "")
    if manager:
        label = "Open car page and edit ›" if me else "Open car page ›"
        link = f"<a class=open href='{escape(href)}'>{label}</a>"
    else:
        link = ""
    return (f"<div class=card><div class=t>{_badge(car)} Stock {escape(car.stock)} · {escape(ymm)}</div>"
            f"<div class=vin>VIN ..{escape((car.vin or '?')[-6:])}{maps}</div>"
            "<div class=kv>" + "".join(f"<b>{k}</b><span>{v}</span>" for k, v in rows) + "</div>"
            + link + "</div>")


CSS = TODO_CSS + BOX_CSS + """
.kv{display:grid;grid-template-columns:auto 1fr;gap:3px 10px;font-size:14px;margin-top:6px}.kv b{color:#555;font-weight:600}
.badge{display:inline-block;border-radius:12px;padding:2px 9px;font-size:12px;font-weight:600;background:#eef1f5;color:#333;margin-right:4px}
.ok{background:#e8f5e9;color:#2e7d32}.bad{background:#fdecea;color:#c62828}.warn{background:#fff4e5;color:#a15c00}
.vin{font-size:13px;color:#666;margin-top:2px}.open{display:inline-block;margin-top:8px;font-weight:600;color:#14365d}
.note{font-size:13px;color:#555;margin:6px 4px}header a{color:#fff}"""


def render(j: "Jimmy", snap: Snapshot, viewer: Person | None, q: str, action: str, back: str,
           me: str = "", who: str = "") -> str:
    """viewer None = the shared recon board link (manager view, no editing).
    me = the viewer's own list code, carried to the car page so their edits
    are theirs."""
    manager = viewer is None or can_edit(j, viewer)
    cars = find(snap, q) if q.strip() else []
    j.db.log("car_search", person=who or (viewer.name if viewer else "recon board"), query=q[:200],
             results=len(cars), manager=manager)
    h = [f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
         f"<title>Jimmy: find a car</title><style>{CSS}</style></head><body><header>{AVATAR}<h1>Find a car</h1>"
         f"<p>Glenside Auto Sales · {fmt_date(j.today())} · <a href='{escape(back)}'>back</a></p></header><main>",
         box(action, q)]
    if not q.strip():
        h.append("<p class=note>Type or tap the mic and say a stock number, the last 6 of the VIN, a model, "
                 "a vendor or a location. Every word has to match.</p>")
    elif not cars:
        h.append(f"<p class=empty>No car matches “{escape(q)}”.</p>")
    else:
        h.append(f"<p class=note>{len(cars)} car{'s' if len(cars) != 1 else ''}"
                 f"{' (first 40)' if len(cars) == 40 else ''}"
                 + ("" if manager else ". View only: you can check off only your own tasks on your list.")
                 + ("" if not manager or me else ". To edit, open the board from your own Jimmy list.")
                 + "</p>")
        h += [result_card(j, c, me, manager) for c in cars]
    h.append(f"</main>{FOOTER}{SPEECH_JS}</body></html>")
    return "".join(h)


# ---- manager edits on the car page ----------------------------------------------------
# Target Run Date is entered by people in Kintone, so a change goes straight to
# Kintone (never into Jimmy's lean shadow copy, which would hide later Kintone edits).
PEOPLE_FIELDS = {"target_sale"}


def write_car(j: "Jimmy", car: Car, changes: dict[str, Any], actor: str, why: str) -> None:
    direct = {k: v for k, v in changes.items() if k in PEOPLE_FIELDS and getattr(car, k) != v}
    rest = {k: v for k, v in changes.items() if k not in PEOPLE_FIELDS}
    if direct:
        for k, v in direct.items():
            j.db.log("field_change", car_id=car.id, actor=actor, record="car", field=k,
                     old=getattr(car, k), new=v, reason=why)
        store = getattr(j.k, "inner", j.k)
        store.update_car(car.id, direct)
        for k, v in direct.items():
            setattr(car, k, v)
        j.writes += 1
    j._write_car(car, rest, actor, why)


def _date(s: str):
    from datetime import date
    try:
        return date.fromisoformat((s or "").strip()) if (s or "").strip() else None
    except ValueError:
        return False


LOC_TYPES = {"lot": "Lot", "vendor": "At vendor", "sale auction": "Auction", "auction": "Auction"}


def edit_car(j: "Jimmy", snap: Snapshot, p: Person, car: Car, form: dict[str, str]) -> str:
    """Managers and owners: Target Run Date and where the car is."""
    from . import carmap
    if not can_edit(j, p):
        return "Only managers and owners can edit a car."
    why = f"edited on car page by {p.name}"
    done: list[str] = []
    if "target_sale" in form:
        d = _date(form["target_sale"])
        if d is False:
            return "That Target Run Date isn't a date."
        if d is not None and d.weekday() != 4:
            return "Target Run Date has to be a Friday (sale day)."
        if d != car.target_sale:
            write_car(j, car, {"target_sale": d}, p.name, why)
            done.append(f"Target Run Date {fmt_date(d) if d else 'cleared'}")
    loc = (form.get("location_other") or "").strip() or (form.get("location") or "").strip()
    if loc and loc != car.current_location:
        place = carmap._match(carmap.locations(j), loc)
        ltype = LOC_TYPES.get(str((place or {}).get("type", "")).lower(), "")
        if loc == j.cfg.auction_location:
            ltype = "Auction"
        ch = {"current_location": loc, "location_since": j.now(), "location_source": f"set by {p.name} on car page"}
        if ltype:
            ch["location_type"] = ltype
        j.db.log("location_change", car_id=car.id, old=car.current_location, new=loc, source=ch["location_source"])
        write_car(j, car, ch, p.name, why)
        done.append(f"location {loc}")
    return ("Saved: " + ", ".join(done) + ". Logged with your name.") if done else "Nothing changed."


def edit_step(j: "Jimmy", snap: Snapshot, p: Person, car: Car, s: Any, form: dict[str, str]) -> str:
    """Managers, owners and the step's own manager: due date and notes."""
    if not assign.can_manage(j, p, s):
        return "Only managers, owners and this step's manager can edit it."
    if s.status == DONE:
        return "That step is done."
    ch: dict[str, Any] = {}
    if "due" in form:
        d = _date(form["due"])
        if d is False:
            return "That due date isn't a date."
        if d != s.due:
            ch["due"] = d
    if "notes" in form and form["notes"].strip() != (s.notes or ""):
        ch["notes"] = form["notes"].strip()[:500]
    if not ch:
        return "Nothing changed."
    j._write_step(car, s, ch, p.name, f"edited on car page by {p.name}")
    bits = [f"due {fmt_date(ch['due']) if ch['due'] else 'cleared'}" if "due" in ch else "",
            "notes" if "notes" in ch else ""]
    return f"Saved {s.type}: " + ", ".join(b for b in bits if b) + ". Logged with your name."
