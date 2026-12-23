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

Jimmy's own changes always show on the next page. Dec 22 (vendors and the whole team on Jimmy, "very
slow to open each screen"): each save used to throw the whole copy away, so after every tap everyone's
next page read all the open cars from Kintone again. Now the save marks that one car, and the next page
reads just that car again (Recent.touch). Pages opened at the same moment share one read. A sheet
write still throws the sheet's copy away. Only the web service turns this on (app.py); the hourly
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
MAX_PATCH = 20  # more written records than this: read everything again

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
        self._dirty: dict[Any, set[str]] = {}  # key -> record ids written since the copy was read
        self._loading: dict[Any, threading.Lock] = {}  # one read at a time per key; the others wait and share it
        self.reads = 0  # trips actually made (for the tests and the speed check)
        _all.add(self)

    def turn_on(self, fresh: float = FRESH, stale: float = STALE) -> None:
        self.on, self.fresh, self.stale = True, fresh, max(stale, fresh)

    def clear(self) -> None:
        with self._lock:
            self._gen += 1
            self._kept.clear()
            self._dirty.clear()

    def touch(self, key: Any, rec_id: str) -> None:
        """Record rec_id of this copy was written: read just that one again. Every other copy is dropped."""
        with self._lock:
            self._gen += 1
            self._kept = {k: v for k, v in self._kept.items() if k == key}
            self._dirty = {k: v for k, v in self._dirty.items() if k == key}
            if key in self._kept:
                self._dirty.setdefault(key, set()).add(str(rec_id))

    def _read(self, key: Any, load: Callable[[], Any]) -> str:
        with self._lock:
            gen = self._gen
        self.reads += 1
        text = json.dumps(load())
        with self._lock:
            if gen == self._gen:  # nothing was written meanwhile
                self._kept[key] = (time.monotonic(), text)
                self._dirty.pop(key, None)
        return text

    def _patched(self, key: Any, patch: Callable[[Any, set[str]], Any]) -> str | None:
        """The kept copy with only the written records read again. None = read everything."""
        with self._lock:
            gen, kept, ids = self._gen, self._kept.get(key), set(self._dirty.get(key, ()))
        if kept is None or not ids or len(ids) > MAX_PATCH:
            return None
        try:
            text = json.dumps(patch(json.loads(kept[1]), ids))
        except Exception:  # noqa: BLE001  (read everything instead; that shows the problem if there is one)
            return None
        with self._lock:
            if gen == self._gen:  # keeps its age: the other records are as old as they were
                self._kept[key] = (kept[0], text)
                self._dirty.pop(key, None)
        return text

    def _ready(self, key: Any) -> tuple[float, str] | None:
        """The kept copy, when a page may use it as it is."""
        with self._lock:
            kept = self._kept.get(key)
            if kept is None or self._dirty.get(key) or time.monotonic() - kept[0] >= self.stale:
                return None
            return kept

    def _again(self, key: Any, load: Callable[[], Any]) -> None:
        try:
            self._read(key, load)
        except Exception:  # noqa: BLE001  (the next page that needs it will read it and show the problem)
            pass
        finally:
            with self._lock:
                self._busy.discard(key)

    def get(self, key: Any, load: Callable[[], Any], patch: Callable[[Any, set[str]], Any] | None = None) -> Any:
        if not self.on:
            return load()
        kept = self._ready(key)
        if kept is None:
            with self._lock:
                one = self._loading.setdefault(key, threading.Lock())
            with one:
                kept = self._ready(key)  # someone else read it while this page waited
                if kept is None:
                    with self._lock:
                        have = self._kept.get(key)
                    text = None
                    if patch is not None and have is not None and time.monotonic() - have[0] < self.stale:
                        text = self._patched(key, patch)
                    return json.loads(text if text is not None else self._read(key, load))
        if time.monotonic() - kept[0] >= self.fresh:
            with self._lock:
                start = key not in self._busy
                self._busy.add(key)
            if start:
                threading.Thread(target=self._again, args=(key, load), daemon=True,
                                 name=f"jimmy-{self.name}-refresh").start()
        return json.loads(kept[1])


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
from contextlib import contextmanager  # noqa: E402
from contextvars import ContextVar  # noqa: E402

_page: ContextVar[dict | None] = ContextVar("jimmy_page_memo", default=None)


@contextmanager
def page():  # noqa: ANN201
    """Work a page out outside a request (savedpages.py) with the same one read per kind of question."""
    tok = _page.set({})
    try:
        yield
    finally:
        _page.reset(tok)


_db_time: ContextVar[list | None] = ContextVar("jimmy_page_db_time", default=None)


def watch_db(engine: Any) -> None:
    """Add up each page's database time, for the Server-Timing header (browser tools > Network > Timing)."""
    from sqlalchemy import event

    @event.listens_for(engine, "before_cursor_execute")
    def _start(conn, *a):  # noqa: ANN001, ANN002, ANN202
        conn.info["jimmy_t"] = time.perf_counter()

    @event.listens_for(engine, "after_cursor_execute")
    def _end(conn, *a):  # noqa: ANN001, ANN002, ANN202
        t = _db_time.get()
        if t is not None:
            t[0] += time.perf_counter() - conn.info.get("jimmy_t", time.perf_counter())
            t[1] += 1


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
    deep = copy.deepcopy  # text, numbers and dates can't change, so only lists and dicts inside a row need copying
    return [{k: deep(v) if isinstance(v, (dict, list, set)) else v for k, v in x.items()} if type(x) is dict
            else deep(x) for x in memo(key, load)]


def install(app: Any) -> None:
    """While a GET page is drawn, memo() keeps its reads for that page only."""
    if getattr(app.state, "jimmy_page_memo", False):
        return
    app.state.jimmy_page_memo = True

    @app.middleware("http")
    async def one_read_per_page(req, call_next):  # noqa: ANN001, ANN202
        if req.method not in ("GET", "HEAD"):
            return await call_next(req)
        tok, spent, t = _page.set({}), [0.0, 0], time.perf_counter()
        tok2 = _db_time.set(spent)
        try:
            res = await call_next(req)
            res.headers["Server-Timing"] = (f'total;dur={(time.perf_counter() - t) * 1000:.0f}, '
                                            f'db;dur={spent[0] * 1000:.0f};desc="{spent[1]} trips"')
            return res
        finally:
            _db_time.reset(tok2)
            _page.reset(tok)
