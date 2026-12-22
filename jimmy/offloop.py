"""Saves and incoming texts never freeze everyone else (Marc, Dec 22: "very slow to open each screen").

Jimmy's web service has one main thread that hands out every page. The handlers that save a form or
take in a text or email are "async", so they used to run ON that thread: while one text waited for
Claude to read an invoice photo, or one save waited for Kintone, nobody else's page could even start.

OffLoopRoute (the route class of the app, app.py) reads the form on the main thread, then runs the
handler itself on a worker thread, as plain page handlers already do.

They still take turns. These handlers have always run one at a time, and the engine relies on it
(it remembers the text it is answering), so each lane has a lock: saves, texts and emails share one;
signing in and video watch notes have their own, so they never wait behind an invoice.
Ask Jimmy, Help and the report builder already ran side by side, so they have no lock.
"""
from __future__ import annotations

import asyncio
import functools
import inspect
import re
import threading
from contextlib import nullcontext
from typing import Any

from fastapi import Request
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool

_LANES = [(re.compile(r"^/dashboard/login"), "signin"),
          (re.compile(r"^/training"), "watch"),
          (re.compile(r"^/dashboard/(ask|reports/builder)\b|/help$"), "")]  # "" = no turn to wait for
_LOCKS: dict[str, Any] = {"main": threading.Lock(), "signin": threading.Lock(), "watch": threading.Lock()}


def lane(path: str) -> str:
    return next((name for rx, name in _LANES if rx.search(path)), "main")


def wrap(path: str, endpoint: Any, turns: bool = True) -> Any:
    lock = (_LOCKS.get(lane(path)) if turns else None) or nullcontext()

    @functools.wraps(endpoint)
    async def off_loop(**kw: Any) -> Any:
        req = next((v for v in kw.values() if isinstance(v, Request)), None)
        if req is not None:  # read what was sent here; the handler's own form() / json() then find it ready
            if req.headers.get("content-type", "").lower().startswith("multipart/form-data"):
                await req.form()  # big photos go to a temporary file, not memory
            else:
                await req.body()

        def work() -> Any:
            with lock:
                return asyncio.run(endpoint(**kw))
        return await run_in_threadpool(work)
    return off_loop


class OffLoopRoute(APIRoute):
    def __init__(self, path: str, endpoint: Any, **kw: Any) -> None:
        if inspect.iscoroutinefunction(endpoint):
            only_reads = set(kw.get("methods") or {"GET"}) <= {"GET", "HEAD"}
            endpoint = wrap(path, endpoint, turns=not only_reads)  # opening a page never waits for a save
        super().__init__(path, endpoint, **kw)
