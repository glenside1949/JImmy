"""Checks that keep Jimmy up after an update (Dec 18 outage: a new table was never created on Render).

  deep(j)        what /health/deep answers: every table exists, database answers, last backup, page errors.
                 The nightly deploy (scripts/render_deploy.py) checks it after each update and rolls back
                 when it isn't ok.
  hourly(j)      called by the hourly run: alerts once a day when the nightly backup is late.

See docs/safe-deploys.md.
"""
from __future__ import annotations

import importlib
import pkgutil
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from .util import utcnow

if TYPE_CHECKING:
    from .engine import Jimmy

BACKUP_LATE_HOURS = 26  # backup runs 2:30 AM every night


def _aware(ts: Any) -> datetime | None:
    if ts is None:
        return None
    if isinstance(ts, str):
        ts = datetime.fromisoformat(ts)
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def missing_tables(db: Any) -> list[str]:
    """Tables some module defines that the live database doesn't have."""
    from sqlalchemy import inspect

    import jimmy

    from .db import metadata
    for m in pkgutil.iter_modules(jimmy.__path__):
        if m.name in ("app", "smoke", "cli", "demo", "mockup") or m.name.endswith("_mock"):
            continue  # app is what's running; the rest are tools, not tables
        try:
            importlib.import_module(f"jimmy.{m.name}")
        except Exception:  # noqa: BLE001  (a module that can't load here has no table we can check)
            pass
    have = set(inspect(db.engine).get_table_names())
    return sorted(t.name for t in metadata.sorted_tables if t.name not in have)


def last_backup(db: Any, now: datetime | None = None) -> dict:
    ev = db.events("backup_done", last=1)
    if not ev:
        return {"at": None, "hours_ago": None, "uploaded": False, "verified": False}
    at = _aware(ev[-1]["ts"])
    data = ev[-1].get("data") or {}
    return {"at": at.isoformat(), "hours_ago": round(((now or utcnow()) - at).total_seconds() / 3600, 1),
            "uploaded": bool(data.get("uploaded")), "verified": bool(data.get("verified"))}


def deep(j: "Jimmy") -> dict:
    problems: list[str] = []
    try:
        j.db.ping()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "problems": [f"database: {e.__class__.__name__}: {e}"[:300]]}
    gone = missing_tables(j.db)
    if gone:
        problems.append("tables missing from the database: " + ", ".join(gone))
    since = j.now() - timedelta(hours=1)
    errors = j.db.events("page_error", since=since)
    backup = last_backup(j.db, j.now())
    return {"ok": not problems, "problems": problems, "page_errors_last_hour": len(errors),
            "last_page_error": (errors[-1].get("data") or {}) if errors else None,
            "last_backup": backup, "halted": j.db.get("halted") == "1"}


def hourly(j: "Jimmy") -> None:
    """Alert once a day when no backup has finished in BACKUP_LATE_HOURS hours."""
    import os
    if os.environ.get("JIMMY_FAKE") == "1":
        return
    b = last_backup(j.db, j.now())
    if b["at"] is not None and b["hours_ago"] < BACKUP_LATE_HOURS:
        return
    key = f"backup_late_alert:{j.now().date()}"
    if j.db.already_sent(key):
        return
    j.db.mark_sent(key)
    when = f"{b['hours_ago']:.0f} hours ago" if b["at"] else "never"
    j.alert(f"the nightly backup is late (last one finished {when}). Check the jimmy-nightly-backup job in Render.")
