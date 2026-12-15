"""Glenside's G49 logo as the browser icon (favicon), phone home-screen icon and web app icon.

Every web page Jimmy serves (dashboard, staff and vendor to-do pages, car pages, consent and
signing pages, error pages) gets the icon tags added to its <head> by IconMiddleware, so no page
has to remember them. The image files live in jimmy/static/; to change the logo, replace them.

  favicon.ico            16, 32 and 48 px. The 16 px one uses a bolder version of the logo, without
                         the outer ring, on a white rounded square so it reads on light and dark tabs.
  favicon-32.png         the same 32 px icon as a PNG, for browsers that prefer one
  apple-touch-icon.png   180 px, full logo on white, for "Add to Home Screen" on iPhone
  icon-192.png, icon-512.png, icon-maskable-512.png   web app manifest icons (Android home screen)
"""
from __future__ import annotations

import json
import os

STATIC = os.path.join(os.path.dirname(__file__), "static")

FILES = {
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/favicon-32.png": ("favicon-32.png", "image/png"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
    "/apple-touch-icon-precomposed.png": ("apple-touch-icon.png", "image/png"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/icon-maskable-512.png": ("icon-maskable-512.png", "image/png"),
}

MANIFEST = {
    "name": "Jimmy · Glenside Auto Sales",
    "short_name": "Jimmy",
    "start_url": "/dashboard",
    "scope": "/",
    "display": "standalone",
    "background_color": "#ffffff",
    "theme_color": "#33373d",
    "icons": [
        {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
        {"src": "/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ],
}

TAGS = ('<link rel="icon" href="/favicon.ico" sizes="any">'
        '<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png">'
        '<link rel="apple-touch-icon" href="/apple-touch-icon.png">'
        '<link rel="manifest" href="/site.webmanifest">'
        '<meta name="apple-mobile-web-app-title" content="Jimmy">')

_CACHE: dict[str, bytes] = {}


def read(name: str) -> bytes:
    if name not in _CACHE:
        with open(os.path.join(STATIC, name), "rb") as f:
            _CACHE[name] = f.read()
    return _CACHE[name]


def add_tags(html: str) -> str:
    """Put the icon tags at the top of <head> (or right after <!doctype html> on pages with no
    <head> tag). Pages that already have a rel=icon link are left alone."""
    low = html[:4000].lower()
    if 'rel="icon"' in low or "rel=icon" in low or "rel='icon'" in low:
        return html
    for marker in ("<head>", "<!doctype html>"):
        i = low.find(marker)
        if i != -1:
            j = i + len(marker)
            return html[:j] + TAGS + html[j:]
    return html


class IconMiddleware:
    """Plain ASGI middleware: adds TAGS to every text/html response (streamed or not)."""

    def __init__(self, app) -> None:  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start: dict | None = None
        chunks: list[bytes] = []

        async def wrapped(msg) -> None:  # noqa: ANN001
            nonlocal start
            if msg["type"] == "http.response.start":
                ctype = dict(msg.get("headers") or []).get(b"content-type", b"")
                if ctype.startswith(b"text/html"):
                    start = msg  # hold it until the whole page is in
                    return
                await send(msg)
                return
            if msg["type"] == "http.response.body" and start is not None:
                chunks.append(msg.get("body", b""))
                if msg.get("more_body"):
                    return
                body = b"".join(chunks)
                try:
                    body = add_tags(body.decode("utf-8")).encode("utf-8")
                except UnicodeDecodeError:
                    pass
                headers = [(k, v) for k, v in start.get("headers") or [] if k.lower() != b"content-length"]
                headers.append((b"content-length", str(len(body)).encode()))
                await send({**start, "headers": headers})
                await send({"type": "http.response.body", "body": body, "more_body": False})
                return
            await send(msg)

        await self.app(scope, receive, wrapped)


def install(app) -> None:  # noqa: ANN001
    """Serve the icon files + manifest and add the tags to every page."""
    from fastapi.responses import Response

    cache = {"Cache-Control": "public, max-age=86400"}

    def file_route(name: str, media: str):  # noqa: ANN202
        def serve() -> Response:
            return Response(read(name), media_type=media, headers=cache)
        return serve

    for path, (name, media) in FILES.items():
        app.add_api_route(path, file_route(name, media), methods=["GET", "HEAD"], include_in_schema=False)

    def manifest() -> Response:
        return Response(json.dumps(MANIFEST), media_type="application/manifest+json", headers=cache)

    app.add_api_route("/site.webmanifest", manifest, methods=["GET"], include_in_schema=False)
    app.add_middleware(IconMiddleware)
