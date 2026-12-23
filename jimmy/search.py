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
* Other staff (drivers, detail, parts, buyers, inspectors): every car,
  assigned to them or not: where it is, the step it's on, its next stop and
  the auction run. No prices. They can say where a car is now with one tap
  (Marc, Dec 22), and still check off only their own tasks.
* Vendors: no search. They see only the cars assigned to them, as before.
* The shared recon board link: the same results as a manager, but its car
  pages open view only, since the board link isn't one person. Managers who
  want to edit use the board link on their own list (/t/<code>/board).

Sold cars (Marc, Dec 22: "This car sold at auction today and is not coming up"): a stock number, the last 6
of a VIN or a full VIN also finds cars sold in the last titles.SOLD_DAYS days, read from Kintone. They show as
Sold with the date and open their car page, which is view only (soldcar.py). A number that
isn't one of ours gets "no match", never a lookalike (a search for a sold car once offered a different one).
Words ("2016 traverse", "sold silverado") find those sold cars too.

Order (Marc, Dec 22: "always start with in stock cars first then the newest sold cars"): in stock, then pending,
then sold with the newest sale on top. Within in stock and pending, the closest match comes first.

Every search is logged (who, what they typed, how many cars matched).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from . import assign, carpage, shell
from .models import AT_VENDOR, DONE, IN_STOCK, PENDING, SOLD, Car, Person, Snapshot
from .todo import CSS as TODO_CSS
from .util import AVATAR, FOOTER, SPEECH_JS, fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy

# What people say vs. what Kintone has.
ALIASES = {"chevy": "chevrolet", "vw": "volkswagen", "merc": "mercedes", "benz": "mercedes",
           "caddy": "cadillac", "olds": "oldsmobile", "lexis": "lexus", "hyundia": "hyundai"}
# Words that speech or habit adds and that mean nothing to the search.
FILLER = {"stock", "number", "no", "vin", "the", "a", "an", "car", "#", "find", "show", "me", "at", "in", "is",
          "where", "that", "which", "i", "we", "it", "bought", "purchased", "got", "from", "on", "with", "one",
          "of", "our", "my", "and", "was", "were", "looking", "for", "need", "vehicle"}
SPOKEN = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
          "six": "6", "seven": "7", "eight": "8", "nine": "9"}
COLORS = {"white": "white", "black": "black", "silver": "silver", "gray": "gray", "grey": "gray",
          "charcoal": "gray", "blue": "blue", "navy": "blue", "red": "red", "maroon": "red", "burgundy": "red",
          "green": "green", "brown": "brown", "tan": "tan", "beige": "tan", "gold": "gold", "orange": "orange",
          "yellow": "yellow", "purple": "purple", "pearl": "white"}
COLOR_FAMILY = {"gray": {"gray", "grey", "charcoal", "graphite", "gunmetal"}, "blue": {"blue", "navy"},
                "red": {"red", "maroon", "burgundy"}, "white": {"white", "pearl"},
                "tan": {"tan", "beige", "champagne"}}
BODIES = {"truck": "truck", "trucks": "truck", "pickup": "truck", "suv": "suv", "crossover": "suv",
          "van": "van", "minivan": "van", "sedan": "sedan", "coupe": "coupe", "wagon": "wagon",
          "hatchback": "hatchback", "hatch": "hatchback", "convertible": "convertible"}
# Body style from the model name when Kintone has none (lower case, matched as words).
MODEL_BODY = {
    "truck": "silverado sierra f-150 f150 f-250 f250 ram 1500 2500 tacoma tundra colorado canyon frontier titan "
             "ridgeline ranger gladiator maverick santa cruz",
    "suv": "equinox traverse tahoe suburban trailblazer blazer escape explorer edge expedition bronco "
           "cr-v crv pilot hr-v hrv passport rav4 highlander 4runner sequoia rogue pathfinder murano kicks "
           "tucson santa fe kona palisade sorento sportage telluride soul cx-5 cx5 cx-9 cx-30 outback forester "
           "crosstrek ascent cherokee wrangler compass renegade durango journey terrain acadia yukon enclave "
           "encore envision tiguan atlas q5 x3 x5 rdx mdx rx nx gx",
    "van": "odyssey sienna pacifica caravan carnival sedona transit express promaster",
    "sedan": "accord civic camry corolla altima sentra maxima malibu impala cruze fusion taurus sonata elantra "
             "optima k5 forte mazda3 mazda6 legacy jetta passat charger 300 avalon",
}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def can_search(p: Person | None) -> bool:
    return p is not None and p.kind == "team"


def can_edit(j: "Jimmy", p: Person | None) -> bool:
    return assign.can_manage(j, p)


def words(q: str) -> list[str]:
    q = (q or "").lower().replace("#", " ")
    q = re.sub(r"[^\w\s\-./]", " ", q)
    out: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if len(run) >= 2:  # "four four seven one" -> 4471; a lone "one" is just a word
            out.append("".join(SPOKEN[x] for x in run))
        else:
            out.extend(x for x in run if x not in FILLER)
        run.clear()

    for w in q.split():
        w = w.strip(".-/")
        if w in SPOKEN:
            run.append(w)
            continue
        flush()
        if not w or w in FILLER:
            continue
        out.append(ALIASES.get(w, w))
    flush()
    return out


# ---- plain-language search: "blue Chevy truck I bought at JL Freed last Tuesday" ------
@dataclass
class Query:
    words: list[str]
    colors: set[str] = field(default_factory=set)
    bodies: set[str] = field(default_factory=set)
    source: str = ""
    bought: tuple[date, date] | None = None
    bought_label: str = ""


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _dates(q: str, today: date) -> tuple[str, tuple[date, date] | None, str]:
    """Pull a purchase-date phrase out of the query. Returns (rest, range, label)."""
    pats: list[tuple[str, Any]] = []
    for i, d in enumerate(WEEKDAYS):
        def wd(m, i=i, d=d):
            back = (today.weekday() - i) % 7 or 7  # the most recent one before today
            day = today - timedelta(days=back)
            return (day - timedelta(days=1), day + timedelta(days=1)), f"{d.title()} {day.month}/{day.day}"
        pats.append((rf"\b(?:last|this|on|past)?\s*{d}s?\b", wd))
    pats += [
        (r"\byesterday\b", lambda m: ((today - timedelta(days=1),) * 2, "yesterday")),
        (r"\btoday\b", lambda m: ((today, today), "today")),
        (r"\blast week\b", lambda m: ((today - timedelta(days=today.weekday() + 7),
                                       today - timedelta(days=today.weekday() + 1)), "last week")),
        (r"\bthis week\b", lambda m: ((today - timedelta(days=today.weekday()), today), "this week")),
        (r"\blast month\b", lambda m: ((today - timedelta(days=45), today - timedelta(days=15)), "last month")),
        (r"\b(\d+) days? ago\b", lambda m: ((today - timedelta(days=int(m.group(1)) + 1),
                                             today - timedelta(days=max(int(m.group(1)) - 1, 0))),
                                            f"{m.group(1)} days ago")),
        (r"\b(\d{1,2})/(\d{1,2})(?:/\d{2,4})?\b", lambda m: _md(today, int(m.group(1)), int(m.group(2)))),
        (r"\b(" + "|".join(MONTHS) + r")[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b",
         lambda m: _md(today, MONTHS.index(m.group(1)) + 1, int(m.group(2)))),
    ]
    for pat, fn in pats:
        m = re.search(pat, q)
        if m:
            got = fn(m)
            if got:
                rng, label = got
                return (q[:m.start()] + " " + q[m.end():]), rng, label
    return q, None, ""


def _md(today: date, mo: int, d: int):
    try:
        day = date(today.year, mo, d)
    except ValueError:
        return None
    if day > today:
        day = date(today.year - 1, mo, d)
    return (day, day), f"{day.month}/{day.day}"


SOURCE_RX = re.compile(r"\b(?:bought|purchased|got|picked up|bid on)\s+(?:it\s+|them\s+)?(?:at|from)\s+(.+)$"
                       r"|\b(?:from|at)\s+(.+?)\s+(?:auction|sale)\b")


def parse(q: str, today: date) -> Query:
    text = (q or "").lower()
    text, rng, label = _dates(text, today)
    source = ""
    m = SOURCE_RX.search(text)
    if m:
        source = (m.group(1) or m.group(2) or "").strip()
        text = text[:m.start()]
    ws = words(text)
    out = Query(words=[], bought=rng, bought_label=label)
    if source:
        out.source = " ".join(words(source))
    for w in ws:
        if w in COLORS:
            out.colors.add(COLORS[w])
        elif w in BODIES:
            out.bodies.add(BODIES[w])
        else:
            out.words.append(w)
    return out


def body_of(car: Car) -> str:
    if car.body:
        b = car.body.lower()
        for k, v in BODIES.items():
            if k in b:
                return v
        return "suv" if "sport utility" in b else b
    model = f" {car.model.lower()} "
    for kind, names in MODEL_BODY.items():
        if any(f" {n} " in model or model.strip().startswith(n + " ") or model.strip() == n
               for n in names.split()):
            return kind
    return ""


def _color_ok(car: Car, want: set[str]) -> bool | None:
    """True/False, or None when Kintone has no color for the car."""
    if not car.color:
        return None
    have = set(re.findall(r"[a-z]+", car.color.lower()))
    return any(have & COLOR_FAMILY.get(c, {c}) for c in want)


def _vendors(car: Car) -> list[str]:
    return [s.vendor for s in car.steps if s.vendor]


HIDDEN: set = set()  # fields an owner hid in Owner settings, Car details (readonly.load keeps it current)


def _hay(car: Car) -> str:
    return " ".join([car.year, car.make, car.model, car.current_location, car.next_destination,
                     car.status, car.color, car.body, car.source, car.buyer,
                     str(car.miles) if car.miles is not None else ""]
                    + [v for k, v in (car.details or {}).items() if k not in HIDDEN]
                    + _vendors(car) + [s.type for s in car.open_steps()]).lower()


def _score(car: Car, ws: list[str]) -> int:
    """0 = no match. Higher = better. No words = everything matches a little."""
    stock, vin, hay = car.stock.lower(), (car.vin or "").lower(), _hay(car)
    total = 1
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


def score(car: Car, pq: Query) -> int:
    """Words must all match. Color, body, seller and purchase date rule a car
    out only when Kintone has that detail and it disagrees."""
    s = _score(car, pq.words)
    if not s:
        return 0
    if pq.colors:
        ok = _color_ok(car, pq.colors)
        if ok is False:
            return 0
        s += 15 if ok else 0
    if pq.bodies:
        b = body_of(car)
        if b and b not in pq.bodies:
            return 0
        s += 15 if b else 0
    if pq.source:
        src = _squash(car.source)
        want = _squash(pq.source)
        if src:
            if want not in src and src not in want:
                return 0
            s += 25
    if pq.bought:
        lo, hi = pq.bought
        if car.purchase_date:
            if not (lo <= car.purchase_date <= hi):
                return 0
            s += 20
    return max(s, 1)


def _strict(pq: Query) -> bool:
    return bool(pq.words or pq.colors or pq.bodies or pq.source or pq.bought)


def find(snap: Snapshot, q: str, limit: int = 40, today: date | None = None) -> list[Car]:
    pq = parse(q, today or date.today())
    if not _strict(pq):
        return []
    scored = [(s, c) for c in snap.cars if (s := score(c, pq))]
    # nothing but soft details (color, body, seller, date) and Kintone knows none of them: no real match
    if not pq.words and scored and all(s <= 4 for s, _ in scored):
        return []
    scored.sort(key=lambda x: (_rank(x[1]), -x[0], x[1].stock))
    return [c for _, c in scored[:limit]]


def _rank(car: Car) -> tuple[int, int]:
    """Marc, Dec 22: "always start with in stock cars first then the newest sold cars". Pending sits between them."""
    if car.status in (IN_STOCK, PENDING):
        return (0 if car.status == IN_STOCK else 1), 0
    return 2, -(car.sold_date.toordinal() if car.sold_date else 0)


def understood(pq: Query) -> str:
    bits = sorted(pq.colors) + sorted(pq.bodies) + pq.words
    if pq.source:
        bits.append(f"bought from {pq.source}")
    if pq.bought_label:
        bits.append(f"bought {pq.bought_label}")
    return ", ".join(bits)


def ai_find(j: "Jimmy", snap: Snapshot, q: str) -> list[tuple[Car, str]]:
    """When the plain search finds nothing, Claude reads the description
    against the inventory and names the likely cars (never invents one)."""
    today = j.today()
    pool = [c for c in snap.cars if c.status != SOLD or (c.sold_date and (today - c.sold_date).days <= 60)][:400]
    rows = [{"stock": c.stock, "vin_end": (c.vin or "")[-6:], "year": c.year, "make": c.make, "model": c.model,
             "color": c.color, "body": c.body or body_of(c), "bought_from": c.source, "buyer": c.buyer, "miles": c.miles,
             "in_stock": c.purchase_date, "status": c.status, "where": c.current_location,
             "vendors": sorted(set(_vendors(c)))} for c in pool]
    try:
        found = j.brain.find_cars(q, rows, today)
    except Exception as e:  # noqa: BLE001  (search still answers: "no match")
        j.db.log("car_search_ai_failed", query=q[:200], error=repr(e)[:300])
        return []
    by = {c.stock: c for c in pool}
    out = [(by[str(m["stock"])], str(m.get("why", ""))[:120]) for m in found if str(m.get("stock")) in by]
    j.db.log("car_search_ai", query=q[:200], results=[c.stock for c, _ in out])
    return out


# ---- sold cars (they've left the snapshot) ---------------------------------------------
CAR_NUMBER = re.compile(r"[a-z]{0,2}\d{4,8}[a-z]?")  # a stock number: 318251, D04279, 011261A


def _ends(stock: str, vin: str, w: str) -> bool:
    return stock.lower().endswith(w) or (vin or "").lower().endswith(w)


def _exact(stock: str, vin: str, w: str) -> bool:
    """w is this car's stock number, or 6 or more characters from the end of its VIN."""
    return w == stock.lower() or (len(w) >= 6 and (vin or "").lower().endswith(w))


def car_numbers(ws: list[str]) -> list[str]:
    """The words that can only be a whole stock number or VIN."""
    return [w for w in ws if len(w) >= 6 and (CAR_NUMBER.fullmatch(w)
                                              or (len(w) == 17 and w.isalnum() and re.search(r"\d", w)))]


def find_sold(j: "Jimmy", snap: Snapshot, ws: list[str], cars: list[Car]) -> tuple[list[dict], bool, str]:
    """(sold cars these words name, newest sale first; True if one is an exact match; why Kintone couldn't be
    read). Kintone is only asked when a number isn't a car in stock."""
    nums = car_numbers(ws)
    if not cars:  # nothing in stock: the last 4 or 5 of a number may be a sold car
        nums += [w for w in ws if w not in nums and re.fullmatch(r"\d{4,5}", w)]
    nums = [w for w in nums if not any(_exact(c.stock, c.vin, w) for c in snap.cars)]
    if not nums:
        return [], False, ""
    from . import titles
    rows, err = titles._sold_live(j)
    here = {(c.vin or "").upper() for c in snap.cars if c.vin}
    rows = [r for r in rows + _voided(j) if r["vin"].upper() not in here]  # bought back or returned: it's in stock again
    exact = [r for r in rows if any(_exact(r["stock"], r["vin"], w) for w in nums)]
    from . import soldcar  # sold longer ago than the list goes back: ask Kintone for that one car
    older = [w for w in nums if len(w) >= 6 and not any(_exact(r["stock"], r["vin"], w) for r in exact)][:3]
    exact += [r for w in older if (r := soldcar.lookup(j, w)) is not None]
    hits = exact or [r for r in rows if any(_ends(r["stock"], r["vin"], w) for w in nums)]
    return sorted(hits, key=lambda r: r["sold_date"], reverse=True)[:20], bool(exact), err


SOLD_SHOWN = 20
SOLD_KEPT = 300  # seconds a word search may reuse the sold list; a stock number or VIN always asks Kintone


def _voided(j: "Jimmy") -> list[dict]:
    """Cars whose purchase was undone, as sold list rows: they've left the stock list the same way (carstatus.py)."""
    from . import carstatus
    return [{"car_id": r["car_id"], "stock": r["stock"], "vin": r["vin"], "year": r.get("year", ""), "make": r.get("make", ""),
             "model": r.get("model") or ("" if r.get("make") else r["ymm"]), "source": "", "sold_date": "", "purchase": {}, "voided": True}
            for r in carstatus.voided(j).values()]


def _sold_list(j: "Jimmy") -> tuple[list[dict], str]:
    from . import titles
    at, rows = getattr(j, "_sold_words", (0.0, []))
    if at and time.monotonic() - at < SOLD_KEPT:
        return rows, ""
    rows, err = titles._sold_live(j)
    if not err:
        j._sold_words = (time.monotonic(), rows)
    return rows, err


def sold_by_words(j: "Jimmy", snap: Snapshot, pq: Query) -> tuple[list[dict], str]:
    """(every sold car the words describe, newest sale first; why Kintone couldn't be read). Same matching as cars
    in stock, except that a color or purchase date Kintone didn't give rules a sold car out: there are too many."""
    if pq.bought or not (pq.words or pq.colors or pq.bodies or pq.source) or car_numbers(pq.words):
        return [], ""
    digits = [w for w in pq.words if re.fullmatch(r"\d{4,}", w)]
    if any(_exact(c.stock, c.vin, w) for c in snap.cars for w in digits):
        return [], ""  # that's a car we have
    rows, err = _sold_list(j)
    rows = rows + _voided(j)
    here = {(c.vin or "").upper() for c in snap.cars if c.vin}
    out = []
    for r in rows:
        car = Car(id=r["car_id"], stock=r["stock"], vin=r["vin"], year=r["year"], make=r["make"], model=r["model"], status=SOLD,
                  color=r.get("color", ""), source=r["source"])
        if (car.vin or "").upper() in here or (pq.colors and not car.color) or (pq.bodies and not body_of(car)) \
                or (pq.source and not car.source):
            continue
        about = f"{car.year} {car.model}".lower()
        if all(w in about or _ends(car.stock, car.vin, w) for w in digits) and score(car, pq):
            out.append(r)
    return sorted(out, key=lambda r: r["sold_date"], reverse=True), err


def sold_card(j: "Jimmy", r: dict, me: str = "") -> str:
    from . import soldcar
    ymm = " ".join(x for x in (r["year"], r["make"], r["model"]) if x)
    void = r.get("voided")
    try:
        when = f"{date.fromisoformat(r['sold_date']):%b %-d, %Y}"
    except ValueError:
        when = "no date in Kintone"
    return (f"<div class=card><div class=t><span class='badge'>{'Voided' if void else 'Sold'}</span> Stock {escape(r['stock'])} · {escape(ymm)}</div>"
            f"<div class=vin>VIN {escape(r['vin'] or '?')}</div>"
            f"<div class=kv><b>{'Voided' if void else 'Sold'}</b><span>{'Our purchase was undone' if void else escape(when)}</span></div>"
            f"<a class=open href='{escape(soldcar.path(j.cfg, r['vin'], r['stock']) + (f'?me={me}' if me else ''))}'>Open car page ›</a></div>")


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
        return "Recon done" if car.steps else "Waiting for check-in"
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


def _start_buttons(j: "Jimmy", car: Car, viewer: Person | None, me: str) -> str:
    """Start a check-in or final check right from the result, for whoever does them (Marc's inspector, Dec 22)."""
    if not me:
        return ""
    from . import inspections
    href = f"{carpage.path(j.cfg, car)}?me={escape(me)}"
    return "".join(f"<a class='btn{' go' if i == 0 else ' alt'}' href='{escape(href)}#{where}'>{escape(label)} ›</a>"
                   for i, (label, where) in enumerate(inspections.start_links(j, car, viewer)))


def result_card(j: "Jimmy", car: Car, me: str, manager: bool, why: str = "", viewer: Person | None = None,
                q: str = "") -> str:
    from . import fixloc
    from .transport import last_stop
    ymm = " ".join(x for x in (car.year, car.make, car.model) if x)
    about = " · ".join(x for x in (car.color, car.body or body_of(car).title(),
                                   f"in stock {fmt_date(car.purchase_date)}" if car.purchase_date else "") if x)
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
            f"<div class=vin>VIN ..{escape((car.vin or '?')[-6:])}{' · ' + escape(about) if about else ''}{maps}</div>"
            + (f"<div class=why>Jimmy's guess: {escape(why)}</div>" if why else "")
            + "<div class=kv>" + "".join(f"<b>{k}</b><span>{v}</span>" for k, v in rows) + "</div>"
            + _start_buttons(j, car, viewer, me) + fixloc.search_box(j, car, viewer, me, q) + link + "</div>")


CSS = TODO_CSS + BOX_CSS + """
.kv{display:grid;grid-template-columns:auto 1fr;gap:3px 10px;font-size:14px;margin-top:6px}.kv b{color:#555;font-weight:600}
.badge{display:inline-block;border-radius:12px;padding:2px 9px;font-size:12px;font-weight:600;background:#eef1f5;color:#333;margin-right:4px}
.ok{background:#e8f5e9;color:#2e7d32}.bad{background:#fdecea;color:#c62828}.warn{background:#fff4e5;color:#a15c00}
.vin{font-size:13px;color:#666;margin-top:2px}.why{font-size:13px;background:#eef4ff;color:#14365d;border-radius:6px;padding:4px 8px;margin-top:6px}.open{display:inline-block;margin-top:8px;font-weight:600;color:#14365d}
a.btn.alt{background:#fff;border:1px solid #14365d;color:#14365d}
.note{font-size:13px;color:#555;margin:6px 4px}header a{color:#fff}"""


def render(j: "Jimmy", snap: Snapshot, viewer: Person | None, q: str, action: str, back: str,
           me: str = "", who: str = "", msg: str = "") -> str:
    """viewer None = the shared recon board link (manager view, no editing).
    me = the viewer's own list code, carried to the car page so their edits
    are theirs."""
    manager = viewer is None or can_edit(j, viewer)
    pq = parse(q, j.today())
    cars = find(snap, q, today=j.today()) if q.strip() else []
    sold, exact, sold_err = find_sold(j, snap, pq.words, cars)
    if exact:  # the number is a sold car: no in-stock car that only looks like it
        nums = car_numbers(pq.words)
        cars = [c for c in cars if any(_exact(c.stock, c.vin, w) for w in nums)]
    a_number = bool(car_numbers(pq.words))
    total = len(sold)
    if not sold and not a_number and q.strip():
        sold, err = sold_by_words(j, snap, pq)
        total, sold_err = len(sold), sold_err or err
        sold = sold[:SOLD_SHOWN]
    guesses: list[tuple[Car, str]] = ai_find(j, snap, q) if q.strip() and not (cars or sold or a_number) else []
    j.db.log("car_search", person=who or (viewer.name if viewer else "recon board"), query=q[:200],
             results=len(cars), sold_results=total, ai_results=len(guesses), manager=manager)
    if sold_err:
        j.db.log("car_search_sold_failed", query=q[:200], error=sold_err)
    h = [f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
         f"<title>Jimmy: find a car</title><style>{CSS}</style></head><body><header>{AVATAR}<h1>Find a car</h1>"
         f"<p>Glenside Auto Sales · {fmt_date(j.today())} · <a href='{escape(back)}'>back</a></p></header><main>",
         box(action, q)]
    if msg:
        h.append(f"<p class=flash>{escape(msg)}</p>")
    if not q.strip():
        h.append("<p class=note>Type or tap the mic and say what you know: a stock number, the last 6 of the VIN, "
                 "a color, make, model or body (truck, SUV), where it was bought, when, a vendor or a location. "
                 "For example “blue Chevy truck from JL Freed last Tuesday”.</p>")
    elif a_number and not cars and not sold:
        h.append(shell.empty("search", f"No car matches “{q}”",
                             "It isn't in stock, and Jimmy couldn't check the sold cars in Kintone just now. Try again "
                             "in a minute." if sold_err else
                             "It isn't in stock, and it isn't a sold car Jimmy can find. Check the number, or "
                             "search by year, make and model."))
    elif not cars and not guesses and not sold:
        h.append(shell.empty("search", f"No car matches “{q}”",
                             "Jimmy couldn't guess one. Try fewer words, the last 6 of the VIN, or the stock "
                             "number. Sold cars older than 180 days come up only by stock number or VIN."))
    elif guesses:
        h.append(f"<p class=note>No exact match for “{escape(q)}”. Jimmy's best guesses from the inventory:</p>")
        h += [result_card(j, c, me, manager, why or "close match", viewer, q) for c, why in guesses]
    elif cars:
        if understood(pq) and (pq.colors or pq.bodies or pq.source or pq.bought):
            h.append(f"<p class=note>Looking for: {escape(understood(pq))}</p>")
        h.append(f"<p class=note>{len(cars)} car{'s' if len(cars) != 1 else ''}"
                 f"{' (first 40)' if len(cars) == 40 else ''}"
                 + ("" if manager else ". If one isn't where Jimmy says, tap where it is now.")
                 + ("" if not manager or me else ". To edit, open the board from your own Jimmy list.")
                 + "</p>")
        h += [result_card(j, c, me, manager, "", viewer, q) for c in cars]
    if sold:
        h.append(f"<p class=note>{total} {"voided" if all(r.get("voided") for r in sold) else "sold or voided" if any(r.get("voided") for r in sold) else "sold"} car{'s' if total != 1 else ''}"
                 f"{f', newest {len(sold)} shown' if total > len(sold) else ', newest first' if total > 1 else ''}</p>")
        h += [sold_card(j, r, me) for r in sold]
    elif sold_err and cars:
        h.append("<p class=note>Jimmy couldn't check the sold cars in Kintone just now.</p>")
    if (cars or guesses) and viewer is not None and me:
        from . import fixloc
        h.append(fixloc.places_list(j))
    h.append(f"</main>{FOOTER}{SPEECH_JS}{shell.staff_extras()}</body></html>")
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
    then: list[str] = []
    if "target_sale" in form:
        d = _date(form["target_sale"])
        if d is False:
            return "That Target Run Date isn't a date."
        from . import salecal
        if d is not None and salecal.bad_target(d, j):
            return salecal.bad_target(d, j)
        if d != car.target_sale:
            from . import runmove
            then = runmove.redate(j, snap, car, d, p.name, why)  # the unfinished steps move with the date
            done.append(f"Target Run Date {fmt_date(d) if d else 'cleared'}")
    loc = (form.get("location_other") or "").strip() or (form.get("location") or "").strip()
    if loc and loc != car.current_location:
        place = carmap._match(carmap.locations(j), loc)
        from . import carstatus
        if place is None and carstatus.looks_like_status(loc):
            return ("Saved: " + ", ".join(done) + ". " if done else "") + carstatus.NOT_A_PLACE
        ltype = LOC_TYPES.get(str((place or {}).get("type", "")).lower(), "")
        if loc == j.cfg.auction_location:
            ltype = "Auction"
        from . import fixloc
        fixloc.set_location(j, car, loc, ltype, p.name, "on car page")
        done.append(f"location {loc}")
    return " ".join(["Saved: " + ", ".join(done) + ".", *then, "Logged with your name."]) if done else "Nothing changed."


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
