"""Sale days (Marc, Dec 21: "Due to the holidays we are running the auction this
tues and next tuesday instead of fridays").

Glenside's cars normally run at Manheim on Fridays. For a holiday week the
sale moves to another day: Fri 12/25/2026 -> Tue 12/22 and Fri 1/1/2027 ->
Tue 12/29. Owners keep the list on Settings > Auction sheet & Ask Jimmy
("Moved sale days"); until someone saves it, the two holiday weeks above are used.

Everything that used to say "this Friday" asks here instead:
  * sale_for(ready)   the first sale whose cutoff is on or after a date;
  * cutoff_for(sale)  6 PM the working day before the sale (Thursday for a
                      Friday, Monday for a Tuesday);
  * effective(d)      a Target Run Date still set to a moved Friday counts
                      as that week's moved sale (12/25 -> 12/22).
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .engine import Jimmy

SALE_WEEKDAY = 4  # Friday
KEY = "setting:sale_moves"
DEFAULT_MOVES: dict[date, date] = {
    date(2026, 12, 25): date(2026, 12, 22),
    date(2027, 1, 1): date(2026, 12, 29),
}
_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_cache: dict[date, date] = dict(DEFAULT_MOVES)
_read: dict[int, float] = {}  # id(db) -> when it was last read
TTL = 60.0


def moves(j: "Jimmy | None" = None) -> dict[date, date]:
    """Regular Friday -> the day that week's sale actually runs. Read from the
    database at most once a minute (it's asked for every car on every page)."""
    global _cache
    if j is not None and time.monotonic() - _read.get(id(j.db), -1e9) > TTL:
        _read.clear()
        _read[id(j.db)] = time.monotonic()
        raw = j.db.get(KEY)
        if raw is not None:
            try:
                _cache = {date.fromisoformat(k): date.fromisoformat(v) for k, v in json.loads(raw).items()}
            except (ValueError, AttributeError, TypeError):
                _cache = dict(DEFAULT_MOVES)
        else:
            _cache = dict(DEFAULT_MOVES)
    return _cache


def save(j: "Jimmy", mv: dict[date, date], by: str) -> None:
    j.db.put(KEY, json.dumps({k.isoformat(): v.isoformat() for k, v in sorted(mv.items())}))
    j.db.log("sale_moves_saved", person=by, actor=by, moves={k.isoformat(): v.isoformat() for k, v in mv.items()})
    _read.clear()
    moves(j)


def effective(d: date | None, j: "Jimmy | None" = None) -> date | None:
    """The day a Target Run Date really runs: a moved Friday becomes its moved day."""
    if d is None:
        return None
    return moves(j).get(d, d)


def is_sale_day(d: date, j: "Jimmy | None" = None) -> bool:
    mv = moves(j)
    return d in mv.values() or (d.weekday() == SALE_WEEKDAY and d not in mv)


def cutoff_for(sale: date, cutoff_weekday: int = 3, j: "Jimmy | None" = None) -> date:
    """6 PM the working day before the sale. For a regular Friday that's the
    configured cutoff weekday (Thursday)."""
    sale = effective(sale, j) or sale
    if sale.weekday() == SALE_WEEKDAY:
        return sale - timedelta(days=(SALE_WEEKDAY - cutoff_weekday))
    c = sale - timedelta(days=1)
    while c.weekday() >= 5:
        c -= timedelta(days=1)
    return c


def sale_for(ready: date, cutoff_weekday: int = 3, j: "Jimmy | None" = None) -> date:
    """The first sale whose cutoff is on or after the ready date."""
    mv = moves(j)
    f = ready + timedelta(days=(SALE_WEEKDAY - ready.weekday()) % 7)
    # a moved sale can run before its Friday, so start a week back
    f -= timedelta(days=7)
    for _ in range(60):
        s = mv.get(f, f)
        if cutoff_for(s, cutoff_weekday) >= ready:
            return s
        f += timedelta(days=7)
    return f


def day_name(d: date) -> str:
    return _DAYS[d.weekday()]


def label(d: date) -> str:
    """'Tue 12/22' style."""
    return f"{day_name(d)} {d.month}/{d.day}"


def short(d: date, j: "Jimmy | None" = None) -> str:
    """'12/22': the boards show a sale by its date only (Marc, Dec 22). A moved Friday shows its real day."""
    d = effective(d, j) or d
    return f"{d.month}/{d.day}"


def week_note(sale: date, j: "Jimmy | None" = None) -> str:
    """' (moved from Fri 12/25 for the holiday)' when the sale isn't on its Friday."""
    for f, s in moves(j).items():
        if s == sale and f != s:
            return f" (moved from {label(f)})"
    return ""


def bad_target(d: date, j: "Jimmy | None" = None) -> str:
    """Why a typed Target Run Date isn't a sale day, or ''."""
    mv = moves(j)
    if d in mv and mv[d] != d:
        return f"There's no sale on {label(d)}. That week's auction is {label(mv[d])}."
    if not is_sale_day(d, j):
        return "Target Run Date has to be a sale day (a Friday, or a moved holiday sale)."
    return ""


# ---- Settings > Auction sheet & Ask Jimmy: "Moved sale days" -------------------------------------
def parse(text: str) -> tuple[dict[date, date], str]:
    """Lines like '12/25/2026 = 12/22/2026' or '2026-12-25 = 2026-12-22'."""
    out: dict[date, date] = {}
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.replace("->", "=").split("=")]
        if len(parts) != 2:
            return {}, f"Line {n}: write it as Friday = new day, like 12/25/2026 = 12/22/2026."
        try:
            a, b = (_d(p) for p in parts)
        except ValueError:
            return {}, f"Line {n}: '{line}' isn't two dates."
        if a.weekday() != SALE_WEEKDAY:
            return {}, f"Line {n}: {a:%m/%d/%Y} isn't a Friday. The left side is the Friday the sale would normally run."
        if b.weekday() >= 5:
            return {}, f"Line {n}: {b:%m/%d/%Y} is a weekend day."
        out[a] = b
    return out, ""


def _d(s: str) -> date:
    s = s.strip()
    if "/" in s:
        m, d, y = s.split("/")
        y = int(y)
        return date(y + 2000 if y < 100 else y, int(m), int(d))
    return date.fromisoformat(s)


def settings_card(j: "Jimmy") -> str:
    from html import escape
    mv = moves(j)
    today = j.today()
    lines = "\n".join(f"{f:%m/%d/%Y} = {s:%m/%d/%Y}" for f, s in sorted(mv.items()))
    up = [f"<li>{label(f)} sale runs <b>{label(s)}</b>, cars done by {label(cutoff_for(s))} 6 PM</li>"
          for f, s in sorted(mv.items()) if s >= today - timedelta(days=1)]
    return ("<div class=card id=sale-days><h3 style='margin-top:0'>Moved sale days</h3>"
            "<p class=muted>Cars normally run at Manheim on Fridays. When a holiday moves the sale, add a line: "
            "the Friday, then the day it runs. Jimmy moves the cutoff (6 PM the working day before), the auction list, "
            "the drivers' moves, the cutoff-day texts and the auction sheet email with it. Cars still set to the Friday "
            "count toward the moved sale.</p>"
            + (f"<ul>{''.join(up)}</ul>" if up else "")
            + "<form method=post action='/dashboard/auction-sheet'><input type=hidden name=action value=sale_moves>"
            "<input type=hidden name=back value=owner>"
            f"<textarea name=sale_moves rows=4 style='width:100%' placeholder='12/25/2026 = 12/22/2026'>{escape(lines)}</textarea>"
            "<p><button>Save</button></p></form></div>")


def act(j: "Jimmy", form: dict, by: str) -> str:
    mv, err = parse(form.get("sale_moves", ""))
    if err:
        return "Not saved. " + err
    save(j, mv, by)
    return "Saved. " + ("; ".join(f"{label(f)} sale runs {label(s)}" for f, s in sorted(mv.items()))
                        or "Every sale runs on its Friday.")
