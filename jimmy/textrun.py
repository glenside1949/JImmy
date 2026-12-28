"""Run dates by text: "Please add stock 301458 to 12.29 run list" (Connor, Dec 28).

Why: Jimmy read Kevin's text correctly but had no way to change a Target Run Date from a text, so it went to the
Inbox, where the only suggestion was to ask Kevin to do it himself.

Now a manager or owner (the people who can change the date on the car page) texts it and it's done, the same way as
"Change date" on the run list (runmove.py). It acts only on a text that says this and nothing else: every word has to
be one this file knows, or part of that car's own description. "Don't add ...", "add it if the title came in" and a
text with a second request are left for the normal reading and the Inbox. Emails never change a car by themselves
(Marc, Dec 22); there the Inbox suggests it and a person ticks it (inboxdo.py).
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import TYPE_CHECKING

from . import runmove, salecal
from .models import IN_STOCK

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Person, Snapshot

MAX_CARS = 20
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_NUMERIC = re.compile(r"(?<![\w./-])(\d{1,2})([./-])(\d{1,2})(?:\2(\d{4}|\d{2}))?(?![\w/-]|\.\d)")
_NAMED = re.compile(r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
                    r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(20\d\d)\b)?", re.I)
_DAY = re.compile(r"\b(?:this\s+)?(mon|tue|wed|thu|fri|sat|sun)(?:s|nes|rs|urs|ur|r|ur)?(?:day)?(?:'s)?\b", re.I)
_TOMORROW = re.compile(r"\btomorrow(?:'s)?\b", re.I)
_D = r"§\d+§"
_LIST = r"(?:run\s*list|run\s+date|run|(?:auction|sale)\s+(?:list|date)|auction|sale)"
_FROM = re.compile(rf"\b(?:from|off)\s+(?:of\s+)?(?:the\s+)?(?:{_D}\s*(?:{_LIST}\b)?|{_LIST}\b(?:\s+(?:on|for)\s+{_D})?)", re.I)
_ABOUT = re.compile(rf"\brun\s*list\b|\brun\b|\b(?:auction|sale)\s+(?:list|date)\b|{_D}\s+(?:auction|sale)\b", re.I)
_DO = {"add", "put", "set", "move", "change", "switch", "schedule", "assign", "place", "go", "update", "make"}
_DONE = {"added", "put", "set", "moved", "changed", "switched", "scheduled", "assigned", "placed", "updated"}
_TAKE = {"remove", "take", "pull", "drop"}
_FILLER = set("please pls plz jimmy hey hi hello good morning afternoon thanks thank thx you can could would help me asap "
              "now the a an it its to on onto in into for of and with stock stk number num no vin car cars vehicle unit "
              "run runlist list date target auction sale is as at need needs be new".split())
_CAR = re.compile(r"\b(?=[a-z0-9]*\d)[a-z0-9]{4,17}\b", re.I)


def about_run(text: str) -> bool:
    """'12/29 run list' is a sale, not a place a car can be moved to (fixloc.text_move)."""
    return re.search(r"\brun\s*list\b|\brun(?:\s+date)?\s*$", text or "", re.I) is not None


# ---- reading it --------------------------------------------------------------------------------------------
def _year(today: date, m: int, d: int, y: str | None) -> date | None:
    """12/29 is the nearest one: 1/8 texted in December is next year's."""
    try:
        if y:
            return date(int(y) + (2000 if len(y) == 2 else 0), m, d)
        got = date(today.year, m, d)
        return date(today.year + 1, m, d) if got < today - timedelta(days=180) else got
    except ValueError:
        return None


def _dates(text: str, today: date) -> tuple[str, list[date]] | None:
    """The text with each date swapped for a mark, and the dates. None when one can't be right."""
    found: list[date] = []
    bad = False

    def keep(d: date | None) -> str:
        nonlocal bad
        if d is None:
            bad = True
            return " "
        found.append(d)
        return f" §{len(found) - 1}§ "
    text = _NUMERIC.sub(lambda m: keep(_year(today, int(m[1]), int(m[3]), m[4])), text)
    text = _NAMED.sub(lambda m: keep(_year(today, _MONTHS.index(m[1][:3].lower()) + 1, int(m[2]), m[3])), text)
    text = _TOMORROW.sub(lambda m: keep(today + timedelta(days=1)), text)

    def day(m: re.Match) -> str:
        nonlocal bad
        n = _WEEKDAYS.index(m[1].lower())
        if not found:
            return keep(today + timedelta(days=(n - today.weekday()) % 7))
        if all(d.weekday() != n for d in found):  # "Friday 12/29" when 12/29 is a Tuesday
            bad = True
        return " "
    text = _DAY.sub(day, text)
    return None if bad else (text, found)


def _own_words(car: "Car") -> set[str]:
    return set(re.findall(r"[a-z0-9]+", " ".join(str(x or "") for x in (car.year, car.make, car.model, car.color)).lower()))


def text_run_date(j: "Jimmy", snap: "Snapshot", p: "Person | None", body: str) -> str | None:
    """A manager or owner texting which run a car goes on. The reply, or None when it isn't (only) that."""
    from .costs import find_car
    from .search import can_edit
    if not body or len(body) > 400 or "§" in body or j.cfg.read_only or not can_edit(j, p):
        return None
    got = _dates(body, j.today())
    if got is None:
        return None
    text, dates = got
    if not _ABOUT.search(text):
        return None
    left = _FROM.sub(" ", text)
    came_off = left != text
    marks = {int(x) for x in re.findall(r"§(\d+)§", left)}
    days = {dates[i] for i in marks}
    left = re.sub(_D, " ", left)

    cars: list["Car"] = []
    unknown: list[str] = []
    for tok in _CAR.findall(left):
        car = find_car(snap, tok)
        if car is None:
            unknown.append(tok)
        elif car not in cars:
            cars.append(car)
    own = set().union(*(_own_words(c) for c in cars)) if cars else set()
    unknown = [t for t in unknown if t.lower() not in own]
    words = re.findall(r"[a-z0-9]+", _CAR.sub(" ", left).lower())
    verbs = {w for w in words if w in _DO} | ({w for w in words if w in _DONE} if {"need", "needs"} & set(words) else set())
    takes = came_off and any(w in _TAKE for w in words)
    known = _FILLER | verbs | own | (_TAKE if came_off else set())
    if "go" in verbs and not {"run", "runlist"} & set(words + re.findall(r"[a-z]+", body.lower())):
        return None  # "4821 needs to go to the 12/29 auction" may be a ride there
    if [w for w in words if w not in known] or not (verbs or takes) or not (cars or unknown) or len(days) > 1:
        return None
    if "?" in body and not {"you", "please", "pls", "plz"} & set(words):  # "can 4821 go on the 12/29 run?" is a question
        return None
    if unknown:
        return (f"I couldn't find {', '.join(unknown)} in our cars, so nothing was changed. Check the stock number or send "
                "the last 6 of the VIN.")
    stocks = " and ".join(c.stock for c in cars)
    if not days:
        nxt = [d for d in runmove.sales(j) if d >= j.today()][:3]
        eg = f"\"Move {stocks} to the {nxt[-1].month}/{nxt[-1].day} run list\""
        if takes and not verbs:
            return (f"Which sale should {stocks} go to instead? Text it like {eg}. To take a car off the run with no new "
                    "date, use \"Pull a car from this run\" on the recon board. Nothing was changed.")
        return f"Which sale? The next ones are {', '.join(salecal.label(d) for d in nxt)}. Text it like {eg}. Nothing was changed."
    if len(cars) > MAX_CARS:
        return None
    return put_on(j, snap, cars, days.pop(), p.name, f"by text: \"{' '.join(body.split())[:300]}\"")[1]


# ---- doing it ----------------------------------------------------------------------------------------------
def put_on(j: "Jimmy", snap: "Snapshot", cars: list["Car"], new: date, by: str, note: str) -> tuple[bool, str]:
    """Put cars on a sale's run. (every car is on it now?, what to tell the person)"""
    if new < j.today():
        return False, f"The {salecal.label(new)} sale is over. Nothing was changed."
    why = salecal.bad_target(new, j)
    if why:
        return False, f"{why} Nothing was changed."
    moved, already, more, ok = [], [], [], True
    for car in cars:
        if car.status != IN_STOCK:
            from . import carstatus
            ok = False
            more.append(f"{car.stock} is marked {carstatus.LABELS.get(car.status, car.status)}, so its run date was left alone.")
        elif salecal.effective(car.target_sale, j) == new:
            already.append(car.stock)
        else:
            r = runmove.put_on(j, snap, car, new, by, note)
            if r["ok"]:
                moved.append(car.stock)
                more += [x if len(cars) == 1 else f"{car.stock}: {x}" for x in r["lines"]]
            else:
                ok = False
                more.append(f"{car.stock} wasn't changed. {r['msg']}")
    out = []
    if moved:
        out.append(f"{', '.join(moved)} {'is' if len(moved) == 1 else 'are'} on the {salecal.label(new)} run now.")
    if already:
        out.append(f"{', '.join(already)} {'was' if len(already) == 1 else 'were'} already on the {salecal.label(new)} run.")
    return ok, " ".join(out + more)
