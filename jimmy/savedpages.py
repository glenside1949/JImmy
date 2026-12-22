"""The recon board and Owner home open from a saved copy (Marc, Dec 22: "display the info from 5 minutes
ago so it doesnt calculate when opening").

Working them out takes several seconds with every car, person and to-do in it. The web service now works
them out in the background every EVERY seconds and keeps the finished page, in memory and in Jimmy's
database, so they open right away, also just after a restart. The page says when it was updated and has a
Refresh button.

A save shows right away: any save on a device leaves a short-lived cookie with its time, and that
person's next opening works the page out again when the copy is older than their save. Everyone
else gets the new copy a little later: any save also wakes the background work, at most every
minute.

A copy older than TOO_OLD is never shown (Kintone down, the background work stuck): the page is worked
out while the person waits, and shows the problem if there is one, as before."""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from html import escape
from typing import TYPE_CHECKING, Any, Callable

from . import speed
from .util import fmt_time, utcnow

if TYPE_CHECKING:
    from .engine import Jimmy

EVERY = 300.0
SOONEST = 120.0  # after someone saves: a new copy, but never more often than this
COOKIE = "jimmy_saved"  # when this device last saved something (seconds since 1970)
NOT_SAVES = ("/dashboard/login", "/dashboard/logout", "/dashboard/ask", "/dashboard/help", "/dashboard/tour", "/training",
             "/twilio", "/email", "/admin")
TOO_OLD = timedelta(minutes=20)
KEY = "savedpage:"
ME = "SAVEDPAGE-MY-CODE"  # stands in for the viewer's own list code; swapped in when the page is shown
CSS = ("<style>.upd{display:flex;gap:10px;align-items:center;font-size:14px;color:#555;margin:0 0 10px}"
       ".upd a{border:1px solid #c5cad1;border-radius:8px;padding:6px 12px;background:#fff;color:#1f2328;"
       "text-decoration:none;font-weight:600}</style>")


def _board(j: "Jimmy") -> str:
    from . import board
    return board.render(j, j.k.snapshot(), me=ME, can_move=True, quiet=True)


def _home(j: "Jimmy") -> str:
    from . import owner
    return owner.render(j, j.k.snapshot(), quiet=True)


PAGES: dict[str, Callable[["Jimmy"], str]] = {"board": _board, "home": _home}


class Saved:
    def __init__(self, j: "Jimmy"):
        self.j = j
        self.on = False  # the background work is running (web service); otherwise every page is worked out live
        self.changed = threading.Event()  # something was saved since the last round
        self._kept: dict[str, tuple[datetime, str]] = {}
        self._one = {name: threading.Lock() for name in PAGES}  # one calculation of a page at a time

    def work_out(self, name: str) -> tuple[datetime, str]:
        """Work the page out now and keep it. Someone else already at it: wait for theirs."""
        asked = utcnow()
        with self._one[name]:
            kept = self._kept.get(name)
            if kept is not None and kept[0] >= asked:  # started after this was asked for
                return kept
            started = utcnow()
            with speed.page():
                html = PAGES[name](self.j)
            self._kept[name] = (started, html)
            try:
                self.j.db.put(KEY + name, json.dumps({"at": started.isoformat(), "html": html}))
            except Exception as e:  # noqa: BLE001  (still in memory)
                self.j.db.log("saved_page_not_stored", page=name, error=repr(e)[:300])
            return started, html

    def _latest(self, name: str) -> tuple[datetime, str] | None:
        if name not in self._kept:  # just restarted
            try:
                d = json.loads(self.j.db.get(KEY + name) or "null")
                if d:
                    at = datetime.fromisoformat(d["at"])
                    self._kept.setdefault(name, (at if at.tzinfo else at.replace(tzinfo=timezone.utc), d["html"]))
            except (ValueError, KeyError, TypeError):
                pass
        return self._kept.get(name)

    def show(self, name: str, me: str = "", now: bool = False, saved: str = "") -> str:
        """The page with when it was updated. now=True: work it out first. saved = this device's COOKIE."""
        kept = self._latest(name) if self.on and not now else None
        if kept is not None and re.fullmatch(r"\d{1,12}(\.\d{1,6})?", saved or "") and kept[0].timestamp() < float(saved):
            kept = None
        if kept is None or utcnow() - kept[0] > TOO_OLD:
            kept = self.work_out(name)
        at, html = kept
        path = "/dashboard" if name == "board" else "/dashboard/home"
        bar = (f"{CSS}<div class=upd><span>Updated {escape(fmt_time(self.j.cfg, at, '%-I:%M %p'))}</span>"
               f"<a href='{path}?refresh=1' rel=nofollow onclick=\"if(this.dataset.on)return false;this.dataset.on=1;"
               "this.textContent='Refreshing...'\">Refresh</a></div>")
        return html.replace(ME, me).replace("<main>", "<main>" + bar, 1)

    def loop(self, wait: Callable[[float], bool]) -> None:
        """Background: every page, every EVERY seconds. wait(seconds) returns True to stop."""
        pause = 5.0  # let the web service finish starting first
        while not wait(pause):
            t = time.monotonic()
            self.changed.clear()
            for name in PAGES:
                try:
                    self.work_out(name)
                except Exception as e:  # noqa: BLE001  (the last copy stays, with its time; try again next round)
                    try:
                        self.j.db.log("saved_page_failed", page=name, error=repr(e)[:300])
                    except Exception:  # noqa: BLE001
                        pass
            end = t + EVERY
            pause = SOONEST
            while time.monotonic() + pause < end and not self.changed.is_set():
                if wait(min(5.0, end - time.monotonic())):  # a save cuts the wait short
                    return
                pause = max(0.0, SOONEST - (time.monotonic() - t))
            pause = max(0.0, min(pause, end - time.monotonic()))


def of(j: "Jimmy") -> Saved:
    s = getattr(j, "_saved_pages", None)
    if s is None:
        s = j._saved_pages = Saved(j)
    return s


def install(app: Any, j: "Jimmy") -> None:
    """Notice every save, for the person who made it and for the background work."""
    if getattr(app.state, "jimmy_saves_noticed", False):
        return
    app.state.jimmy_saves_noticed = True

    @app.middleware("http")
    async def notice_saves(req, call_next):  # noqa: ANN001, ANN202
        resp = await call_next(req)
        if req.method == "POST" and resp.status_code < 400:
            of(j).changed.set()  # texts and emails change cars too
            if not req.url.path.startswith(NOT_SAVES):
                resp.set_cookie(COOKIE, f"{time.time():.3f}", max_age=900, httponly=True, samesite="lax",
                                secure=j.cfg.public_base_url.startswith("https"), path="/")
        return resp


def start(j: "Jimmy") -> Callable[[], None]:
    """Start the background work (app.py, when the web service starts). Returns how to stop it."""
    stop = threading.Event()
    of(j).on = True
    threading.Thread(target=of(j).loop, args=(stop.wait,), daemon=True, name="jimmy-saved-pages").start()

    def end() -> None:
        of(j).on = False
        stop.set()
    return end
