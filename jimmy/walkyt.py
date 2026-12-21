"""Car walkaround videos on Glenside's YouTube channel (Marc, Dec 21: "No its the car videos that we
want on youtube", "make sure that the videos are the full videos and not the short one that failed").

Walkarounds are recorded in Jimmy and kept on Cloudflare Stream (jimmy/walkaround.py); buyers watch them
on <JIMMY_PUBLIC_URL>/v/<stock>. This page, Cars > Auction list > Walkaround videos for YouTube
(/dashboard/auction/youtube, owners), gets them onto YouTube by hand in YouTube Studio:

  1. it lists the sale's cars whose walkaround is the full video from a PASSING final check, and the
     cars it skips and why (no video yet, the final check failed, the video is a YouTube link already);
  2. Download MP4 gives each car's full Cloudflare video, named "<year make model> - Stock <stock> -
     Glenside Auto Sales.mp4", which YouTube Studio uses as the title (no phone numbers);
  3. after uploading them in Studio as Unlisted, paste the links back (any line with a stock number and a
     YouTube link). Each car then shows its YouTube link on the buyer page /v/<stock>, the auction list's
     video links CSV and this page.

Uploading through YouTube's API needs Google's API audit first (until then YouTube makes API uploads
private), so the by-hand route is the one that works today.
"""
from __future__ import annotations

import re
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse
from sqlalchemy import Column, DateTime, Integer, String, Table, insert, select, update

from .db import _row, metadata

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Car

yt = Table(
    "walkaround_youtube",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("car_id", String(64), index=True),
    Column("stock", String(32), index=True),
    Column("cf_uid", String(64)),  # the Cloudflare video it's a copy of
    Column("video_id", String(32)),
    Column("by", String(200)),
)

DL = "https://api.cloudflare.com/client/v4/accounts/{acct}/stream/{uid}/downloads"


# ---- which cars ------------------------------------------------------------------------------
def check(j: "Jimmy", car: "Car") -> tuple[dict | None, str]:
    """(the Cloudflare video row, '') when the car's walkaround is the full video of a passing final
    check, else (None, why not)."""
    from . import inspections as I
    from . import walkaround as W
    r = W.current(j, car_id=car.id)
    if r is None:
        return None, "No walkaround video in Jimmy yet"
    if r["source"] != "cloudflare":
        return None, "Its walkaround is a YouTube link already"
    finals = [x for x in I.all_rows(j, car.id) if x["kind"] == I.FINAL]
    if not finals:
        return None, "No final check yet"
    last = finals[-1]
    if last["outcome"] != "pass":
        return None, "Its last final check failed"
    mine = next((x for x in finals if x["id"] == r.get("inspection_id")), None)
    if mine is None or mine["outcome"] != "pass":
        return None, "The video isn't from a passing final check"
    return r, ""


def title(car: "Car") -> str:
    """YouTube title (Studio takes it from the file name): year make model, stock, Glenside. No phone numbers."""
    what = " ".join(x for x in (str(car.year or ""), car.make, car.model) if str(x or "").strip())
    name = f"{what} - Stock {car.stock} - Glenside Auto Sales" if what else f"Stock {car.stock} - Glenside Auto Sales"
    return re.sub(r"[^\w .,&()+-]", "", name)[:100]


# ---- the links -------------------------------------------------------------------------------
def links(j: "Jimmy") -> dict[str, dict]:
    """{car_id: newest row}"""
    out: dict[str, dict] = {}
    with j.db.engine.begin() as c:
        for r in c.execute(select(yt).order_by(yt.c.id)):
            out[r.car_id] = _row(r)
    return out


def link_for(j: "Jimmy", car_id: str) -> str:
    r = links(j).get(car_id)
    return f"https://youtu.be/{r['video_id']}" if r else ""


def parse_id(s: str) -> str:
    m = re.search(r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/|video/))([A-Za-z0-9_-]{6,20})", s)
    return m.group(1) if m else ""


def save_links(j: "Jimmy", cars: list["Car"], text: str, who: str) -> str:
    """Lines with a stock number and a YouTube link, in any order and with anything else around them
    (a copied YouTube Studio title works: "2019 Honda Accord - Stock 254901 - ... https://youtu.be/abc")."""
    by_stock = {c.stock.upper(): c for c in cars if c.stock}
    done, bad = [], []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        vid = parse_id(line)
        rest = re.sub(r"https?://\S+", " ", line)
        car = next((by_stock[t.upper()] for t in re.findall(r"[A-Za-z0-9]{4,10}", rest) if t.upper() in by_stock), None)
        if not vid or car is None:
            bad.append(line.strip()[:70])
            continue
        r, _why = check(j, car)
        with j.db.engine.begin() as c:
            c.execute(insert(yt).values(ts=j.now(), car_id=car.id, stock=car.stock, cf_uid=(r or {}).get("ref", ""),
                                        video_id=vid, by=who))
        j.db.log("walkaround_youtube_saved", car_id=car.id, person=who, actor=who, video_id=vid)
        done.append(car.stock)
    msg = f"Saved {len(done)} YouTube link{'s' if len(done) != 1 else ''}" + (f" ({', '.join(done)})." if done else ".")
    if bad:
        msg += " Couldn't match (needs a stock number on this sale and a YouTube link): " + "; ".join(bad[:5])
    return msg


def remove(j: "Jimmy", car_id: str, who: str) -> None:
    with j.db.engine.begin() as c:
        c.execute(update(yt).where(yt.c.car_id == car_id).values(car_id=f"x:{car_id}"[:64]))
    j.db.log("walkaround_youtube_removed", car_id=car_id, person=who, actor=who)


# ---- Cloudflare downloads ---------------------------------------------------------------------
def download(j: "Jimmy", uid: str) -> dict:
    """Ask Cloudflare for the video's MP4 (it makes one the first time). {status, url, pct} or {error}."""
    import httpx
    from . import walkaround as W
    if not W.enabled(j.cfg):
        return {"error": "Cloudflare isn't connected."}
    url = DL.format(acct=j.cfg.cf_account_id, uid=uid)
    h = {"Authorization": f"Bearer {j.cfg.cf_stream_token}"}
    try:
        r = httpx.get(url, headers=h, timeout=20)
        d = ((r.json() or {}).get("result") or {}).get("default") if r.status_code == 200 else None
        if not d:
            r = httpx.post(url, headers=h, timeout=20)
            if r.status_code >= 300:
                return {"error": f"Cloudflare said {r.status_code}: {r.text[:200]}"}
            d = ((r.json() or {}).get("result") or {}).get("default") or {}
    except (httpx.HTTPError, ValueError) as e:
        return {"error": f"Cloudflare didn't answer ({e.__class__.__name__})."}
    return {"status": d.get("status", ""), "url": d.get("url", ""), "pct": d.get("percentComplete") or 0}


# ---- the page --------------------------------------------------------------------------------
def body(j: "Jimmy", cars: list["Car"], sale: date, flash: str = "") -> str:
    from .util import fmt_date
    have = links(j)
    ok_rows, skip_rows = [], []
    for c in cars:
        r, why = check(j, c)
        what = escape(" ".join(x for x in (str(c.year or ""), c.make, c.model) if x))
        mine = have.get(c.id)
        ylink = f"https://youtu.be/{mine['video_id']}" if mine else ""
        if r is None:
            skip_rows.append(f"<tr><td><b>{escape(c.stock)}</b></td><td>{what}</td><td>{escape(why)}</td>"
                             + (f"<td><a href='{escape(ylink)}' target=_blank rel=noopener>{escape(ylink)}</a></td>" if ylink
                                else "<td></td>") + "</tr>")
            continue
        yt_cell = (f"<a href='{escape(ylink)}' target=_blank rel=noopener>{escape(ylink)}</a> "
                   f"<form method=post style='display:inline'><input type=hidden name=action value=remove>"
                   f"<input type=hidden name=car value='{escape(c.id, quote=True)}'><button class=secondary "
                   "style='padding:2px 8px;font-size:12px'>Remove</button></form>"
                   + ("" if not mine.get("cf_uid") or mine["cf_uid"] == r["ref"] else
                      " <b style='color:#b71c1c'>Re-filmed since: upload the new video</b>")
                   if ylink else "<span class=muted>not on YouTube yet</span>")
        ok_rows.append(f"<tr><td><b>{escape(c.stock)}</b></td><td>{what}<br><span class=muted style='font-size:12px'>"
                       f"{escape(title(c))}</span></td><td><a class=btn href='/dashboard/walkaround/{escape(c.id)}/mp4' "
                       f"style='text-decoration:none;display:inline-block;padding:4px 10px'>Download MP4</a></td>"
                       f"<td>{yt_cell}</td></tr>")
    f = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    n_ok, n_up = len(ok_rows), sum(1 for c in cars if c.id in have and check(j, c)[0])
    return (f"{f}<p><a href='/dashboard/auction?sale={sale.isoformat()}'>&larr; Auction list</a></p>"
            f"<div class=card><p><b>{n_ok}</b> car{'s' if n_ok != 1 else ''} on the {fmt_date(sale)} sale {'has' if n_ok == 1 else 'have'} the full "
            f"walkaround from a passing final check · <b>{n_up}</b> on YouTube.</p><ol style='line-height:1.6'>"
            "<li><b>Download MP4</b> for each car (the file is named with year, make, model and stock: YouTube Studio "
            "uses it as the title).</li><li>In YouTube Studio, signed in to Glenside's channel: Create &gt; Upload videos, "
            "pick the files, set each to <b>Unlisted</b> and Publish.</li><li>Copy each video's link (Studio shows it "
            "as youtu.be/...) and paste them below, one per line with the stock number or the title. Jimmy puts each "
            "link on the car's buyer page and in the auction list's video links CSV.</li></ol></div>"
            "<div class=card><h3 style='margin-top:0'>Ready for YouTube</h3>"
            + ("<div style='overflow-x:auto'><table><tr><th>Stock</th><th>Car / YouTube title</th><th>Video</th>"
               f"<th>YouTube</th></tr>{''.join(ok_rows)}</table></div>" if ok_rows else
               "<p>No car on this sale has a passing final check with a walkaround video yet.</p>")
            + "</div><div class=card><h3 style='margin-top:0'>Paste YouTube links</h3><form method=post>"
            "<input type=hidden name=action value=links><textarea name=links rows=6 style='width:100%' placeholder="
            "'254901 https://youtu.be/abc123&#10;2019 Honda Accord EX - Stock 254902 - Glenside Auto Sales https://youtu.be/xyz789'>"
            "</textarea><p><button>Save links</button></p></form></div>"
            + (("<div class=card><h3 style='margin-top:0'>Skipped</h3><p class=muted>Only the full walkaround from a "
                "passing final check goes to YouTube, never a clip from a failed check.</p><div style='overflow-x:auto'>"
                "<table><tr><th>Stock</th><th>Car</th><th>Why</th><th>YouTube</th></tr>" + "".join(skip_rows)
                + "</table></div></div>") if skip_rows else ""))


def register(app: Any, j: "Jimmy", need: Any, adapt: Any, go: Any) -> None:
    from . import auction
    from .dashboard import page

    def sale_of(s: str) -> date:
        try:
            return date.fromisoformat(s) if s else auction.sale_for(j)
        except ValueError:
            return auction.sale_for(j)

    @app.get("/dashboard/auction/youtube", response_class=HTMLResponse)
    def walk_yt(req: Request, sale: str = "", msg: str = "") -> str:
        snap, u = need(req, owner=True)
        day = sale_of(sale)
        html = page("Walkaround videos for YouTube", f"Sale {day:%a %m/%d} · owners",
                    body(j, auction.cars_for(snap, day), day, msg))
        return adapt(j, html, u, "/auction")

    @app.post("/dashboard/auction/youtube")
    async def walk_yt_post(req: Request, sale: str = "") -> Response:
        snap, u = need(req, owner=True)
        day = sale_of(sale)
        form = {k: str(v) for k, v in (await req.form()).items()}
        here = f"/dashboard/auction/youtube?sale={day.isoformat()}"
        if form.get("action") == "links":
            return go(here, save_links(j, auction.cars_for(snap, day), form.get("links", ""), u.name))
        if form.get("action") == "remove" and form.get("car"):
            remove(j, form["car"], u.name)
            return go(here, "Removed that YouTube link.")
        return go(here)

    @app.get("/dashboard/walkaround/{car_id}/mp4")
    def walk_mp4(req: Request, car_id: str) -> Response:
        snap, u = need(req, owner=True)
        car = next((c for c in snap.cars if c.id == car_id), None)
        if car is None:
            raise HTTPException(404)
        r, why = check(j, car)
        if r is None:
            return HTMLResponse(page("Walkaround video", car.stock, f"<p>{escape(why)}: nothing to download.</p>"), 404)
        d = download(j, r["ref"])
        if d.get("error") or d.get("status") != "ready" or not d.get("url"):
            pct = int(float(d.get("pct") or 0))
            words = (escape(d["error"]) if d.get("error") else
                     f"Cloudflare is making the MP4 ({pct}% done). This page reloads every 10 seconds and the download "
                     "starts by itself.")
            return HTMLResponse(page("Getting the video ready", f"Stock {car.stock}",
                                     f"<meta http-equiv=refresh content=10><p>{words}</p>"
                                     f"<p><a href='/dashboard/auction/youtube'>&larr; Back</a></p>"))
        j.db.log("walkaround_mp4_downloaded", car_id=car.id, person=u.name, actor=u.name, uid=r["ref"])
        import httpx
        client = httpx.Client(timeout=httpx.Timeout(60, read=300), follow_redirects=True)
        resp = client.send(client.build_request("GET", d["url"]), stream=True)
        if resp.status_code >= 300:
            resp.close()
            client.close()
            return RedirectResponse(d["url"], status_code=303)

        def chunks():  # noqa: ANN202
            try:
                yield from resp.iter_bytes(1 << 20)
            finally:
                resp.close()
                client.close()

        name = title(car) + ".mp4"
        hdr = {"Content-Disposition": f'attachment; filename="{name}"'}
        if resp.headers.get("content-length"):
            hdr["Content-Length"] = resp.headers["content-length"]
        return StreamingResponse(chunks(), media_type="video/mp4", headers=hdr)
