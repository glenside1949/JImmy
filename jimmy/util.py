from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from .config import Config


def norm_phone(p: str | None) -> str:
    """Return +1XXXXXXXXXX for US numbers, '' if not a phone."""
    if not p:
        return ""
    digits = re.sub(r"\D", "", p)
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return ""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def local(cfg: Config, ts: datetime) -> datetime:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(cfg.tz)


def in_business_hours(cfg: Config, ts: datetime) -> bool:
    lt = local(cfg, ts)
    return lt.weekday() in cfg.work_days and cfg.hours_start <= lt.hour < cfg.hours_end(lt.weekday())


def is_business_day(cfg: Config, d: date) -> bool:
    return d.weekday() in cfg.work_days


def add_business_days(cfg: Config, d: date, n: int) -> date:
    step = 1 if n >= 0 else -1
    left = abs(n)
    while left:
        d = d + timedelta(days=step)
        if is_business_day(cfg, d):
            left -= 1
    return d


def business_days_between(cfg: Config, a: date, b: date) -> int:
    """Business days after a up to and including b (b > a). Negative if b < a."""
    if b == a:
        return 0
    sign = 1 if b > a else -1
    lo, hi = (a, b) if b > a else (b, a)
    n = 0
    d = lo
    while d < hi:
        d += timedelta(days=1)
        if is_business_day(cfg, d):
            n += 1
    return sign * n


def business_hours_between(cfg: Config, start: datetime, end: datetime) -> float:
    """Hours inside business hours between two instants (so a Friday evening
    text doesn't count over the weekend)."""
    if end <= start:
        return 0.0
    s, e = local(cfg, start), local(cfg, end)
    total = 0.0
    day = s.date()
    while day <= e.date():
        if is_business_day(cfg, day):
            open_ = datetime(day.year, day.month, day.day, cfg.hours_start, tzinfo=cfg.tz)
            close = datetime(day.year, day.month, day.day, cfg.hours_end(day.weekday()), tzinfo=cfg.tz)
            lo, hi = max(open_, s), min(close, e)
            if hi > lo:
                total += (hi - lo).total_seconds() / 3600
        day += timedelta(days=1)
    return total


def fmt_date(d: date | None) -> str:
    if not d:
        return "?"
    return f"{d.strftime('%a')} {d.month}/{d.day}"


def next_friday_on_or_after(d: date) -> date:
    return d + timedelta(days=(4 - d.weekday()) % 7)


# Jimmy's picture on every page header. One file, easy to swap: replace
# jimmy/static/jimmy.jpg (square works best) and redeploy.
AVATAR_PATH = "/jimmy.jpg"
AVATAR = (f"<img src='{AVATAR_PATH}' alt='Jimmy' style='width:42px;height:42px;border-radius:50%;object-fit:cover;"
          "float:left;margin:0 10px 0 0;border:2px solid #fff'>")
