"""Training videos (Marc, Dec 15: "generic vendor training videos ... part of the welcome and help. Same for
employees").

Two short videos with a voiceover and captions, made from Jimmy's real pages with made-up sample data:
* /training/team     How Jimmy works for the Glenside team (morning link, the to-do list in order, checking
                     items off, @asks, the Help box and "Help" texts). About 1.5 minutes.
* /training/vendors  How Jimmy works for vendors (welcome email, signing the agreement and text consent,
                     insurance, their page, estimate + before photos then wait for approval, changes need
                     approval, completed photos, final invoice, replying to texts). About 2.5 minutes.

The pages are public (no names, no data) so a link can be texted or emailed to anyone. Files live in
jimmy/static/training/ (<kind>.mp4, .vtt captions, .jpg poster). To remake them after the pages change, see
scripts/training-video/README.md.

Where they're linked: the welcome email (welcome.py), every to-do page (todo.py), the Help box and the
dashboard Help page (help.py), and Help's common questions."""
from __future__ import annotations

from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person

DIR = Path(__file__).resolve().parent / "static" / "training"

VIDEOS: dict[str, dict[str, str]] = {
    "team": {"label": "Team training", "for": "For Glenside employees", "title": "How Jimmy works for the Glenside team", "short": "How Jimmy works", "length": "1¾ min",
             "who": "Glenside employees", "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
             "covers": "The morning link, your list in order, checking items off, asking a teammate, and Help."},
    "vendors": {"label": "Vendor training", "for": "For vendors", "title": "How Jimmy works for vendors", "short": "How Jimmy works", "length": "2½ min",
                "who": "Glenside vendors", "ask": "Questions? Ask your Glenside contact.",
                "covers": "Signing up, your page, estimates and approvals, completed photos, final invoices, "
                          "and replying to Jimmy's texts."},
}
TYPES = {"mp4": "video/mp4", "vtt": "text/vtt; charset=utf-8", "jpg": "image/jpeg"}


def kind_for(p: "Person") -> str:
    return "vendors" if getattr(p, "kind", "") == "vendor" else "team"


def path(kind: str) -> str:
    return f"/training/{kind}"


def url(j: "Jimmy", kind: str) -> str:
    """Full link (for emails and texts)."""
    return (j.cfg.public_base_url or "").rstrip("/") + path(kind)


def link_card(p: "Person") -> str:
    """The small "watch the video" card on a to-do page."""
    k = kind_for(p)
    v = VIDEOS[k]
    return (f"<a class=card href='{path(k)}' target=_blank rel=noopener style='display:flex;gap:12px;align-items:center;"
            f"text-decoration:none;color:inherit'><span style='flex:none;width:44px;height:44px;border-radius:50%;"
            f"background:#c62828;color:#fff;font-size:20px;line-height:44px;text-align:center'>&#9654;</span>"
            f"<span><b>{escape(v['short'])}</b> <span style='color:#666'>({escape(v['length'])} video)</span><br>"
            f"<span style='font-size:13px;color:#555'>{escape(v['covers'])}</span></span></a>")


def help_line(p: "Person") -> str:
    """One line for the Help box and the Help page."""
    k = kind_for(p)
    return (f"<p style='font-size:14px;margin:10px 0 0'>New to Jimmy? <a href='{path(k)}' target=_blank rel=noopener>"
            f"Watch the {escape(VIDEOS[k]['length'])} video</a>.</p>")


def section(p: "Person", both: bool = False) -> str:
    """The "Training videos" box at the top of the Help page: poster cards that open the video.
    both=True (dashboard: owners and managers) also shows the vendor video, to send to new vendors."""
    kinds = ["team", "vendors"] if both else [kind_for(p)]
    cards = "".join(
        f"<a href='{path(k)}' target=_blank rel=noopener style='flex:1 1 240px;max-width:420px;display:block;"
        f"text-decoration:none;color:inherit;border:1px solid #e1e4e8;border-radius:10px;overflow:hidden;background:#fff'>"
        f"<span style='display:flex;justify-content:space-between;align-items:center;background:#1f2328;color:#fff;"
        f"padding:8px 12px;font-size:15px'><b>{escape(VIDEOS[k]['label'])}</b><span style='font-size:12px;"
        f"color:#cfd3da'>{escape(VIDEOS[k]['for'])}</span></span>"
        f"<img src='{path(k)}.jpg' alt='' style='display:block;width:100%;height:auto'><span style='display:block;"
        f"padding:10px 12px;font-size:14px'><b style='color:#c62828'>&#9654; {escape(VIDEOS[k]['title'])}</b> "
        f"<span style='color:#666'>({escape(VIDEOS[k]['length'])})</span><br><span style='color:#555'>"
        f"{escape(VIDEOS[k]['covers'])}</span></span></a>" for k in kinds)
    note = (" No sign-in needed: send anyone the page with both videos," if both else "")
    return (f"<div class=card id=videos><h3 style='margin:0 0 4px'>Training videos</h3><p style='font-size:13px;"
            f"color:#666;margin:0 0 10px'>Short walk-throughs with captions.{escape(note)}"
            + (" <a href='/training' target=_blank rel=noopener>jimmy.glensideauto.com/training</a>." if both else "")
            + "</p>"
            f"<div style='display:flex;flex-wrap:wrap;gap:12px'>{cards}</div></div>")


CSS = """body{margin:0;background:#1f2328;color:#fff;font-family:-apple-system,system-ui,Segoe UI,Roboto,sans-serif}
header{display:flex;align-items:center;gap:12px;padding:14px 18px;background:#33373d;border-bottom:3px solid #c62828}
header img{width:42px;height:42px;border-radius:50%;border:2px solid #fff}header b{font-size:19px}
header span{display:block;font-size:13px;color:#cfd3da}main{max-width:960px;margin:0 auto;padding:18px}
video{width:100%;border-radius:10px;background:#000;display:block}h1{font-size:24px;margin:18px 0 6px}
p{color:#d8dadf;line-height:1.5}a{color:#ff8a8a}.other{font-size:14px;margin-top:18px}
footer{text-align:center;color:#9aa1ab;font-size:13px;padding:24px 0 30px}"""


def page(j: "Jimmy", kind: str) -> str:
    v = VIDEOS[kind]
    other = "vendors" if kind == "team" else "team"
    return ("<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,"
            f"initial-scale=1'><title>{escape(v['title'])} · Jimmy</title><meta property='og:title' "
            f"content='{escape(v['title'])}'><meta property='og:image' content='{escape(url(j, kind))}.jpg'>"
            f"<link rel=icon href='/jimmy.jpg'><style>{CSS}</style></head><body><header><img src='/jimmy.jpg' alt=''>"
            f"<div><b>Jimmy</b><span>Glenside Auto Sales · training</span></div></header><main>"
            f"<video controls playsinline preload=metadata poster='{path(kind)}.jpg'>"
            f"<source src='{path(kind)}.mp4' type='video/mp4'>"
            f"<track kind=captions src='{path(kind)}.vtt' srclang=en label=English></video>"
            f"<h1>{escape(v['title'])}</h1><p>{escape(v['covers'])} About {escape(v['length'])}, with captions.</p>"
            f"<p>{escape(v['ask'])}</p>"
            f"<p class=other>Looking for the other one? <a href='{path(other)}'>{escape(VIDEOS[other]['title'])}</a> · <a href='/training'>Both videos</a></p>"
            "</main><footer>Glenside Auto Sales · Since 1949!</footer></body></html>")


def index_page(j: "Jimmy") -> str:
    """/training: both videos on one public page, labelled, to send to anyone for a preview."""
    blocks = "".join(
        f"<section style='margin:0 0 34px'><div style='display:flex;justify-content:space-between;align-items:baseline;"
        f"gap:10px;flex-wrap:wrap;border-left:4px solid #c62828;padding-left:10px;margin:0 0 10px'><h2 style='margin:0;"
        f"font-size:22px'>{escape(v['label'])}</h2><span style='color:#cfd3da;font-size:14px'>{escape(v['for'])} · "
        f"{escape(v['length'])}</span></div><video controls playsinline preload=metadata poster='{path(k)}.jpg'>"
        f"<source src='{path(k)}.mp4' type='video/mp4'><track kind=captions src='{path(k)}.vtt' srclang=en "
        f"label=English></video><p><b style='color:#fff'>{escape(v['title'])}.</b> {escape(v['covers'])}</p>"
        f"<p style='font-size:13px'>Own link: <a href='{path(k)}'>{escape(url(j, k) or path(k))}</a></p></section>"
        for k, v in VIDEOS.items())
    return ("<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,"
            "initial-scale=1'><title>Jimmy training videos · Glenside Auto Sales</title><meta property='og:title' "
            f"content='Jimmy training videos'><meta property='og:image' content='{escape(url(j, 'team'))}.jpg'>"
            f"<link rel=icon href='/jimmy.jpg'><style>{CSS}</style></head><body><header><img src='/jimmy.jpg' alt=''>"
            "<div><b>Jimmy training videos</b><span>Glenside Auto Sales</span></div></header><main>"
            "<p style='margin-top:4px'>Two short walk-throughs with captions: one for the Glenside team, one for "
            "vendors. No sign-in needed.</p>" + blocks
            + "</main><footer>Glenside Auto Sales · Since 1949!</footer></body></html>")


def register(app: Any, j: "Jimmy") -> None:
    """Public pages and files: /training/team, /training/vendors, and their .mp4/.vtt/.jpg."""
    from fastapi import HTTPException
    from fastapi.responses import FileResponse, HTMLResponse

    @app.get("/training", include_in_schema=False)
    def training_index() -> HTMLResponse:
        j.db.log("training_opened", video="all")
        return HTMLResponse(index_page(j))

    @app.get("/training/{name}")
    def training(name: str):
        kind, _, ext = name.partition(".")
        if kind not in VIDEOS:
            raise HTTPException(404)
        if not ext:
            j.db.log("training_opened", video=kind)
            return HTMLResponse(page(j, kind))
        f = DIR / f"{kind}.{ext}"
        if ext not in TYPES or not f.is_file():
            raise HTTPException(404)
        # FileResponse answers Range requests, which phones need to play and seek a video
        return FileResponse(f, media_type=TYPES[ext], headers={"Cache-Control": "public, max-age=86400"})
