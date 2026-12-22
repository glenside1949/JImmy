"""Run numbers come from Kintone (Marc, Dec 22: "the run numbers are wrong in Jimmy ... I need the Kintone run
numbers pulled in for today's sale").

Until then the run list, the auction sheet and the Cost review only counted their own rows. Now all three show the
Inventory field "Run #" and sort by it. A car with no number in Kintone goes last with a blank, never a made-up
number. Moving a car in Jimmy changes the number in Kintone (runorder.py). It's found by its name; an owner can pick another one in
Settings > Auction sheet & Ask Jimmy, like the sheet's other columns.
"""
from __future__ import annotations

import re
from html import escape
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Snapshot

KEY_FOUND = "setting:auction_sheet:found_run"  # the code found last, for when Kintone's field names can't be read
_NUM = re.compile(r"^\s*#?\s*(\d+)(?:\.0+)?\s*([A-Za-z]?)\s*$")


def code(j: "Jimmy", snap: "Snapshot", codes: dict[str, str] | None = None) -> str:
    """The Inventory field that holds the run number, '' when there is none."""
    from . import auctionsheet
    found = (codes or auctionsheet.field_codes(j, snap)).get("run", "")
    kept = j.db.get(KEY_FOUND) or ""
    if found and found != kept:
        j.db.put(KEY_FOUND, found)
    return found or kept


def number(c: "Car", field: str) -> str:
    v = str((c.details or {}).get(field, "") if field else "").strip()
    m = _NUM.match(v)
    return f"{int(m[1])}{m[2].upper()}" if m else v


def whole(n: str) -> int | None:
    """12A -> 12; None when it isn't a run number."""
    m = _NUM.match(n or "")
    return int(m[1]) if m else None


def _key(n: str) -> tuple:
    m = _NUM.match(n)
    return (0, int(m[1]), m[2]) if m else (1, 0, n) if n else (2, 0, "")


def in_order(j: "Jimmy", snap: "Snapshot", cars: list["Car"], codes: dict[str, str] | None = None
             ) -> tuple[list["Car"], dict[str, str]]:
    """(cars by run number, car id -> its number). Cars with none keep the order they came in, at the end."""
    f = code(j, snap, codes)
    nums = {c.id: number(c, f) for c in cars}
    return sorted(cars, key=lambda c: _key(nums[c.id])), nums


def note(j: "Jimmy", cars: list["Car"], nums: dict[str, str]) -> str:
    """One line when the numbers need a look in Kintone: missing or used twice."""
    if not cars:
        return ""
    blank = [c.stock for c in cars if not nums.get(c.id)]
    if len(blank) == len(cars):
        return ("<p class='no noprint runnote' style='font-size:14px;color:#c62828'><b>No run numbers.</b> None of these cars has a Run # in "
                "Kintone, or Jimmy can't find the field. An owner can pick it in Settings &gt; Auction sheet &amp; Ask Jimmy.</p>")
    seen: dict[str, list[str]] = {}
    for c in cars:
        if nums[c.id]:
            seen.setdefault(nums[c.id], []).append(c.stock)
    bits = [f"Run {n} is on {len(s)} cars ({', '.join(s)})" for n, s in seen.items() if len(s) > 1]
    if blank:
        bits.append(f"No run number: {', '.join(blank)}")
    return ("<p class='noprint runnote' style='font-size:14px;color:#a15c00'><b>Check these run numbers.</b> " + escape(". ".join(bits)) + ".</p>"
            if bits else "")
