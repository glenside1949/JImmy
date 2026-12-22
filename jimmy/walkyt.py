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

Once YouTube is connected, Jimmy also posts them itself every hour (auto() below, Marc: "about 80 to 100
a week", not from anyone's computer), into each sale's run list playlist. Until Google's API review passes,
YouTube makes API uploads private, and Jimmy pauses instead.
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
    """YouTube title, the way Glenside's channel names them (Marc, Dec 21): stock first, then year make model,
    like "147549- 2017 Chevrolet Silverado 1500 LT". Studio takes it from the file name. No phone numbers."""
    what = " ".join(str(x).strip() for x in (car.year, car.make, car.model) if str(x or "").strip())
    name = f"{car.stock}- {what}" if what else str(car.stock)
    return re.sub(r"[^\w .,&()+-]", "", name)[:100]


def playlist_name(sale: date) -> str:
    """One playlist per sale (Marc, Dec 21: "Follow that naming convention each week"):
    "12-22-26 Glenside Manheim Auto Auction Run List"."""
    return f"{sale:%m-%d-%y} Glenside Manheim Auto Auction Run List"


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
            "<li><b>Download MP4</b> for each car (the file is named stock first, then year, make and model: YouTube Studio "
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
            "'254901 https://youtu.be/abc123&#10;254902- 2019 Honda Accord EX https://youtu.be/xyz789'>"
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


# ---- Jimmy posts them itself (Marc, Dec 21: "about 80 to 100 a week"; not from anyone's computer) ---------
# Once YouTube is connected (Settings > Videos, jimmy/youtube.py), the hourly run uploads each car's full walkaround
# from a passing final check: Unlisted, stock-first title, into that sale's playlist (made if missing). A car
# re-filmed later gets the new video and the old copy is retired. Nothing to download or upload by hand.
K_AUTO = "youtube:walk_on"
PER_RUN = 25  # uploads per hourly run (each one streams the MP4 from Cloudflare to YouTube)


def auto_on(j: "Jimmy") -> bool:
    return (j.db.get(K_AUTO) or "on") == "on"


def sale_of_car(j: "Jimmy", car: "Car") -> date:
    from . import auction, salecal
    return salecal.effective(car.target_sale, j) or auction.sale_for(j)


def playlist_id(j: "Jimmy", sale: date) -> str:
    """The sale's playlist on the channel: found by its name, or made (Unlisted, like the videos)."""
    import json as _json

    from . import youtube as Y
    key = f"youtube:playlist:{sale.isoformat()}"
    if j.db.get(key):
        return j.db.get(key) or ""
    name = playlist_name(sale)
    page = ""
    for _ in range(20):
        b = Y._call(j, "GET", "/playlists", units=Y.COST["list"], params={
            "part": "snippet", "mine": "true", "maxResults": 50, **({"pageToken": page} if page else {})})
        for it in b.get("items", []):
            if (it.get("snippet") or {}).get("title", "").strip().lower() == name.lower():
                j.db.put(key, it["id"])
                return it["id"]
        page = b.get("nextPageToken", "")
        if not page:
            break
    b = Y._call(j, "POST", "/playlists", units=Y.COST["playlist_new"], params={"part": "snippet,status"},
                headers={"Content-Type": "application/json"}, data=_json.dumps({
                    "snippet": {"title": name, "description": name},
                    "status": {"privacyStatus": "unlisted"}}))
    j.db.put(key, b["id"])
    j.db.log("youtube_playlist_made", sale=sale.isoformat(), playlist=b["id"], name=name)
    return b["id"]


def add_to_playlist(j: "Jimmy", sale: date, car: "Car", video_id: str) -> None:
    import json as _json

    from . import youtube as Y
    key = f"youtube:inpl:{sale.isoformat()}:{car.id}"
    if j.db.get(key) == video_id:
        return
    pid = playlist_id(j, sale)
    Y._call(j, "POST", "/playlistItems", units=Y.COST["playlist_add"], params={"part": "snippet"},
            headers={"Content-Type": "application/json"}, data=_json.dumps({
                "snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}))
    j.db.put(key, video_id)


def description(j: "Jimmy", car: "Car") -> str:
    from . import walkaround as W
    bits = [f"Stock {car.stock}"] + ([f"VIN {car.vin}"] if car.vin else []) + \
           ([f"{car.miles:,} miles"] if isinstance(car.miles, int) else [])
    return (f"{title(car)}\n{' · '.join(bits)}\n\nWalkaround video from Glenside Auto Sales, for the Manheim Auto Auction."
            f"\nAlso at {W.public_link(j.cfg, car.stock)}\n\nGlenside Auto Sales · Since 1949!")[:4900]


def _stream_upload(j: "Jimmy", car: "Car", mp4_url: str) -> dict:
    import json as _json

    from . import youtube as Y
    src = Y.requests.get(mp4_url, stream=True, timeout=(30, 600))
    if src.status_code >= 300:
        raise Y.Problem(f"Cloudflare MP4 {src.status_code}")
    size = int(src.headers.get("Content-Length") or 0)
    meta = {"snippet": {"title": title(car), "description": description(j, car), "categoryId": "2",
                        "tags": [Y.TAG, "jimmy-walkaround", f"stock:{car.stock}", "Glenside Auto Sales"]},
            "status": {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False, "embeddable": True}}
    Y._count_upload(j)
    r = Y.requests.post(Y.UPLOAD + "/videos", params={"uploadType": "resumable", "part": "snippet,status"},
                        headers={"Authorization": f"Bearer {Y.access_token(j)}", "Content-Type": "application/json; charset=UTF-8",
                                 "X-Upload-Content-Type": "video/mp4", **({"X-Upload-Content-Length": str(size)} if size else {})},
                        data=_json.dumps(meta), timeout=60)
    if r.status_code >= 300 or not r.headers.get("Location"):
        src.close()
        raise Y.Problem(f"YouTube upload start {r.status_code}: {r.text[:300]}")
    try:
        put = Y.requests.put(r.headers["Location"], data=src.raw, timeout=3600,
                             headers={"Content-Type": "video/mp4", **({"Content-Length": str(size)} if size else {})})
    finally:
        src.close()
    if put.status_code >= 300:
        raise Y.Problem(f"YouTube upload {put.status_code}: {put.text[:300]}")
    return put.json()


def auto(j: "Jimmy", snap: Any = None) -> dict:
    """The hourly run: post every passing walkaround that isn't on YouTube yet. Returns what it did."""
    from . import youtube as Y
    out: dict[str, Any] = {"uploaded": [], "playlisted": [], "waiting": [], "error": ""}
    if not Y.connected(j) or not auto_on(j):
        out["error"] = "not connected" if not Y.connected(j) else "turned off"
        return out
    if Y.paused(j):
        out["error"] = "paused: " + Y.paused(j)
        return out
    from .models import IN_STOCK, PENDING
    snap = snap or j.k.snapshot()
    have = links(j)
    try:
        for car in sorted((c for c in snap.cars if c.status in (IN_STOCK, PENDING)), key=lambda c: c.stock):
            r, _why = check(j, car)
            if r is None:
                continue
            sale = sale_of_car(j, car)
            mine = have.get(car.id)
            if mine and mine.get("cf_uid") == r["ref"]:  # already up: just make sure it's in this sale's playlist
                if j.db.get(f"youtube:inpl:{sale.isoformat()}:{car.id}") != mine["video_id"]:
                    if Y.room(j) < Y.COST["playlist_add"] + 60:
                        break
                    add_to_playlist(j, sale, car, mine["video_id"])
                    out["playlisted"].append(car.stock)
                continue
            if Y.upload_slots(j) < 1 or Y.room(j) < 300 or len(out["uploaded"]) >= PER_RUN:
                out["waiting"].append(car.stock)
                continue
            d = download(j, r["ref"])
            if d.get("status") != "ready" or not d.get("url"):
                out["waiting"].append(car.stock)  # Cloudflare is making the MP4: next hour
                continue
            res = _stream_upload(j, car, d["url"])
            vid = res["id"]
            state = (res.get("status") or {}).get("privacyStatus") or Y._privacy(j, vid)
            if state != "unlisted":
                try:
                    Y._call(j, "DELETE", "/videos", units=Y.COST["delete"], params={"id": vid})
                except Y.Problem:
                    pass
                why = (f"YouTube made the upload {state or 'private'} instead of Unlisted. Google does this until the "
                       "Google Cloud project passes YouTube's API review (docs/youtube.md, step 6).")
                j.db.put(Y.K_PAUSED, why)
                j.db.log("youtube_locked_private", car_id=car.id, stock=car.stock, state=state)
                j.alert("YouTube posting paused: " + why[:200], halt=False)
                out["error"] = why
                return out
            with j.db.engine.begin() as c:
                c.execute(insert(yt).values(ts=j.now(), car_id=car.id, stock=car.stock, cf_uid=r["ref"], video_id=vid,
                                            by="jimmy"))
            if mine and Y.retire_mode(j) != "keep":  # re-filmed: retire the old copy
                try:
                    if Y.retire_mode(j) == "delete":
                        Y._call(j, "DELETE", "/videos", units=Y.COST["delete"], params={"id": mine["video_id"]})
                    else:
                        Y._call(j, "PUT", "/videos", units=Y.COST["update"], params={"part": "status"}, json={
                            "id": mine["video_id"], "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False}})
                except Y.Problem as e:
                    j.db.log("youtube_retire_failed", car_id=car.id, error=str(e)[:300])
            add_to_playlist(j, sale, car, vid)
            j.db.log("walkaround_youtube_posted", car_id=car.id, stock=car.stock, video_id=vid, sale=sale.isoformat(),
                     old=mine["video_id"] if mine else "")
            out["uploaded"].append(car.stock)
    except (Y.Problem, Y.requests.RequestException) as e:
        out["error"] = str(e)[:400]
        j.db.log("walkaround_youtube_failed", error=out["error"])
    finally:
        import json as _json
        j.db.put("youtube:walk_last", _json.dumps({"at": j.now().isoformat(), **out}))
    return out


def hourly(j: "Jimmy") -> str:
    from . import youtube as Y
    if not Y.connected(j):
        return "walkarounds to youtube: not connected"
    r = auto(j)
    return (f"walkarounds to youtube uploaded={len(r['uploaded'])} playlisted={len(r['playlisted'])} "
            f"waiting={len(r['waiting'])}" + (f" error={r['error'][:200]}" if r["error"] else ""))


def settings_lines(j: "Jimmy") -> str:
    """The car walkaround part of Settings > Videos > YouTube."""
    import json as _json
    try:
        last = _json.loads(j.db.get("youtube:walk_last") or "{}")
    except ValueError:
        last = {}
    on = auto_on(j)
    form = ("<form method=post action='/dashboard/owner' style='display:inline-block;margin:4px 8px 4px 0'>"
            f"<input type=hidden name=action value={'walkyt_off' if on else 'walkyt_on'}><button class=secondary>"
            f"{'Stop posting car videos' if on else 'Post car videos again'}</button></form>")
    status = ""
    if last.get("at"):
        status = (f"<p class=muted>Last hourly run {escape(str(last['at'])[:16].replace('T', ' '))} UTC: "
                  f"{len(last.get('uploaded', []))} posted, {len(last.get('waiting', []))} waiting"
                  + (f". Problem: {escape(str(last['error'])[:200])}" if last.get("error") else ".") + "</p>")
    return ("<h4 style='margin:14px 0 4px'>Car walkaround videos</h4><p>"
            + ("<b>On.</b> Every hour Jimmy posts each car's full walkaround from a passing final check as Unlisted, "
               "titled like <i>147549- 2017 Chevrolet Silverado 1500 LT</i>, into that sale's playlist "
               "(<i>12-22-26 Glenside Manheim Auto Auction Run List</i>, made if it isn't there). The link shows on the "
               "car's buyer page and in the auction list's video links CSV." if on else
               "<b>Off.</b> Car walkaround videos aren't posted to YouTube.")
            + "</p>" + status + form)
