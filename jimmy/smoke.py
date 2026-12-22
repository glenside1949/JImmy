"""Page check before any deploy: start the real web app on sample data, sign in as an Owner and open
every page reachable from the dashboard. Any 500 fails the check.

Dec 18: a new table (cr_drops) wasn't created on Render's Postgres, so every dashboard page answered 500.
The unit tests didn't see it. This check runs the app the way Render does (tables made by
`python -m jimmy.cli init-db` in a separate process, then the app imported fresh), on Postgres in CI.

  python -m jimmy.smoke            exit 0 = every page opened, 1 = some page failed (list printed)

Needs JIMMY_FAKE=1 (sample cars, fake texts/emails). DATABASE_URL may be Postgres or SQLite.
"""
from __future__ import annotations

import os
import re
import sys
from urllib.parse import urldefrag, urlsplit

OWNER = "smoke-owner@example.com"
# GET links that change something or leave the site are not followed
SKIP = re.compile(r"logout|sign-?out|signout|/download|\.pdf|\.csv|\.xlsx|\.zip|/export|/photo|/video|/media"
                  r"|/file/|/files/|/tel:|mailto:|/stream", re.I)
MAX_PAGES = int(os.environ.get("SMOKE_MAX_PAGES", "2000"))


def _env() -> None:
    if os.environ.get("JIMMY_FAKE") != "1":
        raise SystemExit("smoke check only runs on sample data: set JIMMY_FAKE=1")
    os.environ.setdefault("JIMMY_OWNER_EMAILS", OWNER)
    os.environ.setdefault("JIMMY_PUBLIC_URL", "https://testserver")
    os.environ.setdefault("JIMMY_TEST_MODE", "false")
    os.environ.setdefault("JIMMY_READ_ONLY", "0")


def _links(html: str) -> list[str]:
    out = []
    for h in re.findall(r"""href=["']([^"'#][^"']*)["']""", html):
        h = urldefrag(h.replace("&amp;", "&"))[0]
        parts = urlsplit(h)
        if parts.scheme and parts.netloc not in ("testserver",):
            continue
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        if path.startswith(("/dashboard", "/car/", "/t/", "/me/", "/v/", "/about", "/training", "/tv")) \
                and not SKIP.search(path):
            out.append(path)
    return out


def run(verbose: bool = False) -> list[tuple[str, int, str]]:
    _env()
    from fastapi.testclient import TestClient

    import jimmy.app as web

    c = TestClient(web.app, base_url="https://testserver", raise_server_exceptions=False)
    bad: list[tuple[str, int, str]] = []

    def get(path: str):  # noqa: ANN202
        r = c.get(path, follow_redirects=True)
        if r.status_code >= 500:
            ev = web.jimmy.db.events("page_error", last=1)  # the real error, not the friendly page
            why = (ev[-1].get("data") or {}).get("error", "") if ev else ""
            bad.append((path, r.status_code, why or r.text[:300]))
        return r

    for p in ("/health", "/about", "/dashboard/login"):
        get(p)
    c.post("/dashboard/login", data={"email": OWNER})
    sent = [b for (t, _s, b) in web.jimmy.out.email.sent if t.lower() == OWNER]
    m = re.search(r"is (\d{6})", sent[-1]) if sent else None
    if not m:
        return bad + [("/dashboard/login", 0, "no sign-in code was emailed to the smoke Owner")]
    c.post("/dashboard/login/verify", data={"email": OWNER, "code": m.group(1)})

    seen: set[str] = set()
    variants: dict[str, int] = {}
    todo = ["/dashboard"]
    # every person's to-do page (team and vendors) and every car's page, as their texts link to them
    from . import carpage
    from . import todo as todo_pages
    j = web.jimmy
    snap = j.k.snapshot()
    for p in list(snap.team) + list(snap.vendors):
        u = urlsplit(todo_pages.page_link(j.cfg, p.name, j.db))
        todo.append(u.path + (f"?{u.query}" if u.query else ""))
    for car in snap.cars:
        todo.append(carpage.path(j.cfg, car))
    # every plain GET page the app has, even if no link points to it
    for r in web.app.routes:
        path = getattr(r, "path", "")
        if "GET" in (getattr(r, "methods", None) or set()) and "{" not in path and path.startswith("/dashboard") \
                and not SKIP.search(path):
            todo.append(path)
    while todo and len(seen) < MAX_PAGES:
        p = todo.pop(0)
        base = p.split("?")[0]
        if p in seen or variants.get(base, 0) >= 3:  # ?sale=next-week links go on forever: 3 of each is enough
            continue
        seen.add(p)
        variants[base] = variants.get(base, 0) + 1
        r = get(p)
        if verbose:
            print(r.status_code, p, flush=True)
        if r.status_code < 400 and "text/html" in r.headers.get("content-type", ""):
            todo.extend(x for x in _links(r.text) if x not in todo)
    print(f"smoke: opened {len(seen)} pages, {len(bad)} failed", flush=True)
    return bad


def main() -> int:
    bad = run(verbose="-v" in sys.argv)
    for path, code, text in bad:
        print(f"FAILED {code} {path}\n    {text}", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
