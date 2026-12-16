"""Page speed (Marc, Dec 16: "The platform is slow ... clicking Settings takes a while").

Every dashboard page used to read the whole Kintone Inventory app (about 190 open cars with
their recon steps) and the whole Jimmy Lists sheet (two Google calls) before it could draw
anything: three trips to other companies' servers on every click.

Recent reads now stay in memory for a short time:

* Fresh (FRESH seconds, 20 by default): the page uses the copy in memory, no trip at all.
* Older but under STALE seconds (5 minutes): the page still uses the copy in memory right
  away, and Jimmy reads Kintone / the sheet again in the background, so the next click has
  the new copy. A change made straight in Kintone shows up within a click or two.
* Older than STALE: the page waits for a new read, as before.

Anything Jimmy writes to Kintone or the sheet throws the copy away at once, so Jimmy's own
changes always show on the next page. Only the web service turns this on (app.py); the hourly
run, reports and backup always read Kintone fresh.

Copies are kept as the raw text Kintone / Google sent, and turned back into new objects on
every read, so one page can never change what another page sees."""
from __future__ import annotations

import json
import threading
import time
import weakref
from typing import Any, Callable

FRESH = 20.0
STALE = 300.0

_all: "weakref.WeakSet[Recent]" = weakref.WeakSet()


class Recent:
    """A few recent reads, by key. Off (every get reads) until turned on."""

    def __init__(self, name: str):
        self.name = name
        self.on = False
        self.fresh, self.stale = FRESH, STALE
        self._lock = threading.Lock()
        self._kept: dict[Any, tuple[float, str]] = {}  # key -> (when read, raw JSON text)
        self._gen = 0  # goes up on every clear, so a read started before a write is not kept
        self._busy: set = set()  # keys being read again in the background
        self.reads = 0  # trips actually made (for the tests and the speed check)
        _all.add(self)

    def turn_on(self, fresh: float = FRESH, stale: float = STALE) -> None:
        self.on, self.fresh, self.stale = True, fresh, max(stale, fresh)

    def clear(self) -> None:
        with self._lock:
            self._gen += 1
            self._kept.clear()

    def _read(self, key: Any, load: Callable[[], Any]) -> str:
        with self._lock:
            gen = self._gen
        self.reads += 1
        text = json.dumps(load())
        with self._lock:
            if gen == self._gen:  # nothing was written meanwhile
                self._kept[key] = (time.monotonic(), text)
        return text

    def _again(self, key: Any, load: Callable[[], Any]) -> None:
        try:
            self._read(key, load)
        except Exception:  # noqa: BLE001  (the next page that needs it will read it and show the problem)
            pass
        finally:
            with self._lock:
                self._busy.discard(key)

    def get(self, key: Any, load: Callable[[], Any]) -> Any:
        if not self.on:
            return load()
        with self._lock:
            kept = self._kept.get(key)
        if kept is not None:
            age = time.monotonic() - kept[0]
            if age < self.fresh:
                return json.loads(kept[1])
            if age < self.stale:
                with self._lock:
                    start = key not in self._busy
                    self._busy.add(key)
                if start:
                    threading.Thread(target=self._again, args=(key, load), daemon=True,
                                     name=f"jimmy-{self.name}-refresh").start()
                return json.loads(kept[1])
        return json.loads(self._read(key, load))


def clear_all() -> None:
    """Forget every kept read (a sheet test, new Kintone settings)."""
    for r in list(_all):
        r.clear()


def turn_on(fresh: float = FRESH, stale: float = STALE) -> None:
    """The web service keeps recent Kintone and sheet reads (app.py). Its one Jimmy is
    built before this is called, so every Recent in this process is Jimmy's."""
    for r in list(_all):
        r.turn_on(fresh, stale)


# ---- one page, one read ---------------------------------------------------------------
# A page used to ask the database the same kind of question once per car or once per task
# (about 500 small questions for the recon board). While a page is being drawn (GET only),
# memo() reads each kind once and every car or task looks its answer up in that one read.
# Outside a page (the hourly run, a form being saved) memo() just reads, as before.
from contextvars import ContextVar  # noqa: E402

_page: ContextVar[dict | None] = ContextVar("jimmy_page_memo", default=None)


def active() -> bool:
    """A GET page is being drawn (memo() keeps reads)."""
    return _page.get() is not None


def memo(key: Any, load: Callable[[], Any]) -> Any:
    m = _page.get()
    if m is None:
        return load()
    if key not in m:
        m[key] = load()
    return m[key]


def forget() -> None:
    """Something was written: this page reads again from here on (db.py calls this on every write)."""
    m = _page.get()
    if m:
        m.clear()


def rows(key: Any, load: Callable[[], list]) -> list:
    """memo() for a list of database rows: each caller gets its own copy to change freely."""
    import copy
    if not active():
        return load()
    return copy.deepcopy(memo(key, load))


def install(app: Any) -> None:
    """While a GET page is drawn, memo() keeps its reads for that page only."""
    if getattr(app.state, "jimmy_page_memo", False):
        return
    app.state.jimmy_page_memo = True

    @app.middleware("http")
    async def one_read_per_page(req, call_next):  # noqa: ANN001, ANN202
        if req.method not in ("GET", "HEAD"):
            return await call_next(req)
        tok = _page.set({})
        try:
            return await call_next(req)
        finally:
            _page.reset(tok)
