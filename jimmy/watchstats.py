"""Training video watch stats (Marc, Dec 21: "can we keep watch stats on the ones we host?" ... "in reports").

Every training video Jimmy hosts plays on a /training page (each video's own page, and /training with all of them).
The cards on dashboard pages, to-do pages, Help and the welcome email all open those pages, so one small script
there covers them all. No third-party trackers: the browser sends Jimmy a tiny note, Jimmy keeps it in its own
database.

What's kept:
* training_opens: a /training page was opened (which video, or "all"), by whom, phone or computer.
* training_watches: one row per play of one video on one page load: seconds actually watched (seeking ahead
  doesn't count), the furthest point reached, the video's length, and whether it was watched to the end
  (90% or more, or played to the end).

Who watched, when Jimmy can tell:
* signed in to the dashboard on that device (the dashboard cookie): that person;
* else opened their own Jimmy list (/t/<code>) on that device, or came from their welcome email link
  (?w=<code>): that person. Jimmy keeps the list code in a cookie (jw) for a year, only to name the viewer;
* else "Someone not known" (a link forwarded to a new vendor, say).

The report is Reports > Training video views (/dashboard/videos), owners only: per video, per person, who
hasn't watched their own video yet (vendors: the vendor video; team: the team video), and the latest plays.
"""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from datetime import timedelta
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import Request, Response
from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Table, insert, select

from .db import _row, metadata
from .util import fmt_time

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Snapshot

COOKIE = "jw"  # the viewer's Jimmy list code, so a training page knows whose phone it is
COOKIE_DAYS = 365
DONE = 0.9  # watched 90% of a video = finished
PERIODS = (7, 30, 90, 0)  # 0 = all time

training_opens = Table(
    "training_opens",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("video", String(40), index=True),  # a training.VIDEOS kind, or "all" (/training)
    Column("viewer", String(200), index=True),  # person's name, "" = not known
    Column("how", String(20)),  # dashboard / list / "" (how Jimmy knew who it was)
    Column("device", String(20)),  # phone / computer
)

training_watches = Table(
    "training_watches",
    metadata,
    Column("id", String(80), primary_key=True),  # <video>:<play id from the browser>
    Column("video", String(40), index=True),
    Column("viewer", String(200), index=True),
    Column("how", String(20)),
    Column("device", String(20)),
    Column("started", DateTime(timezone=True), nullable=False, index=True),
    Column("last_seen", DateTime(timezone=True)),
    Column("seconds", Float),  # actually played (not skipped)
    Column("furthest", Float),  # furthest point reached, seconds
    Column("duration", Float),
    Column("finished", Boolean),
)

# ---- the browser side --------------------------------------------------------------------------------------
# On play: one note. While playing: every 15 seconds. On pause, end, or leaving the page: one more.
SCRIPT = """<script>(function(){
var U='/training/watch',P=(location.pathname.split('/')[2]||'all').split('.')[0],F=[];
function send(o){var b=JSON.stringify(o);try{if(navigator.sendBeacon&&navigator.sendBeacon(U,new Blob([b],{type:'text/plain'})))return}catch(e){}
try{fetch(U,{method:'POST',body:b,keepalive:true,credentials:'same-origin'})}catch(e){}}
send({e:'open',v:P});
document.querySelectorAll('video').forEach(function(el){var s=el.querySelector('source'),m=((s&&s.getAttribute('src'))||el.getAttribute('src')||'').match(/\\/training\\/([a-z0-9_-]+)\\.mp4/);
if(!m)return;var v=m[1],id=null,w=0,far=0,last=null,at=0,done=0;
function flush(force){if(!id)return;var n=Date.now();if(!force&&n-at<15000)return;at=n;
send({e:'watch',v:v,s:id,t:Math.round(w),f:Math.round(far),d:Math.round(el.duration||0),x:done})}
F.push(flush);
el.addEventListener('play',function(){if(!id){id=Math.random().toString(36).slice(2,10)+Date.now().toString(36);at=Date.now();
send({e:'play',v:v,s:id,d:Math.round(el.duration||0)})}last=el.currentTime});
el.addEventListener('timeupdate',function(){var c=el.currentTime;if(el.paused||el.seeking||last===null){last=c;return}
var dt=c-last;if(dt>0&&dt<2)w+=dt;last=c;if(c>far)far=c;if(el.duration&&w>=el.duration*0.9)done=1;flush(false)});
el.addEventListener('seeking',function(){last=null});
el.addEventListener('pause',function(){flush(true)});
el.addEventListener('ended',function(){done=1;flush(true)});});
addEventListener('pagehide',function(){F.forEach(function(f){f(true)})});
document.addEventListener('visibilitychange',function(){if(document.visibilityState==='hidden')F.forEach(function(f){f(true)})});
})();</script>"""

_TRAINING_PAGE = re.compile(r"^/training(/[a-z0-9_-]+)?/?$")  # the pages, not their .mp4/.vtt/.jpg files
_LIST = re.compile(r"^/t/([A-Za-z0-9_-]{10,40})(/|$)")
_CODE = re.compile(r"^[A-Za-z0-9_-]{10,40}$")
_PLAY_ID = re.compile(r"^[a-z0-9]{6,30}$")


def add_script(html: str) -> str:
    if "/training/watch" in html:
        return html
    return html.replace("</body>", SCRIPT + "</body>", 1) if "</body>" in html else html + SCRIPT


def device(ua: str) -> str:
    return "phone" if re.search(r"iPhone|iPad|Android|Mobile", ua or "") else "computer"


def viewer(j: "Jimmy", cookies: dict[str, str]) -> tuple[str, str, str]:
    """(name, how, kind) of whoever is watching on this device; ("", "", "") when Jimmy can't tell."""
    snap = j.k.snapshot()
    from . import dashboard
    try:
        u = dashboard.user_from_cookie(j, snap, cookies.get(dashboard.COOKIE, ""))
    except Exception:  # noqa: BLE001
        u = None
    if u is not None:
        return u.name, "dashboard", getattr(u.person, "kind", "team") or "team"
    c = cookies.get(COOKIE, "")
    if c and _CODE.match(c):
        from . import todo
        people = [p for p in snap.team + snap.vendors]
        name = todo.lookup(j.cfg, c, j.db, [p.name for p in people])
        if name:
            p = snap.person(name)
            return name, "list", (p.kind if p else "") or ""
    return "", "", ""


# a public note box: keep a stranger from filling the database
_HITS: dict[str, list[float]] = defaultdict(list)
PER_MINUTE = 120


def _too_many(ip: str) -> bool:
    now = time.monotonic()
    h = [t for t in _HITS[ip] if now - t < 60]
    h.append(now)
    _HITS[ip] = h
    if len(_HITS) > 5000:
        _HITS.clear()
    return len(h) > PER_MINUTE


def record(j: "Jimmy", note: dict[str, Any], cookies: dict[str, str], ua: str) -> bool:
    """Keep one note from a training page. Returns False for anything that isn't a real note."""
    from . import training
    e, v = str(note.get("e", "")), str(note.get("v", ""))
    if e == "open":
        if v != "all" and v not in training.VIDEOS:
            return False
        name, how, _ = viewer(j, cookies)
        with j.db.engine.begin() as c:
            c.execute(insert(training_opens).values(ts=j.now(), video=v, viewer=name, how=how, device=device(ua)))
        return True
    if e not in ("play", "watch") or v not in training.VIDEOS or not _PLAY_ID.match(str(note.get("s", ""))):
        return False

    def num(k: str) -> float:
        try:
            return max(0.0, min(float(note.get(k) or 0), 4 * 3600.0))
        except (TypeError, ValueError):
            return 0.0

    rid = f"{v}:{note['s']}"
    dur, secs, far = num("d"), num("t"), num("f")
    with j.db.engine.begin() as c:
        old = c.execute(select(training_watches).where(training_watches.c.id == rid)).first()
        if old is None:
            name, how, _ = viewer(j, cookies)
            c.execute(insert(training_watches).values(
                id=rid, video=v, viewer=name, how=how, device=device(ua), started=j.now(), last_seen=j.now(),
                seconds=secs, furthest=far, duration=dur, finished=bool(note.get("x")) or bool(dur and secs >= DONE * dur)))
        else:
            o = _row(old)
            dur = dur or (o["duration"] or 0)
            secs = max(secs, o["seconds"] or 0)
            far = max(far, o["furthest"] or 0)
            done = bool(o["finished"]) or bool(note.get("x")) or bool(dur and secs >= DONE * dur)
            c.execute(training_watches.update().where(training_watches.c.id == rid).values(
                last_seen=j.now(), seconds=secs, furthest=far, duration=dur, finished=done))
    return True


def register(app: Any, j: "Jimmy") -> None:
    """POST /training/watch (the notes), and the middleware that adds the script to /training pages and
    remembers whose Jimmy list was opened on this device."""
    @app.post("/training/watch", include_in_schema=False)
    async def training_watch(req: Request) -> Response:
        ip = (req.headers.get("x-forwarded-for", "").split(",")[0].strip() or (req.client.host if req.client else ""))
        raw = await req.body()
        if len(raw) > 2000 or _too_many(ip):
            return Response(status_code=204)
        try:
            note = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(note, dict):
                record(j, note, dict(req.cookies), req.headers.get("user-agent", ""))
        except Exception as e:  # noqa: BLE001  (a bad note never breaks anything)
            j.db.log("training_watch_failed", error=repr(e)[:300])
        return Response(status_code=204)

    @app.middleware("http")
    async def training_watch_helper(req: Request, call_next):  # noqa: ANN001, ANN201
        resp = await call_next(req)
        if req.method != "GET":
            return resp
        path = req.url.path
        m = _LIST.match(path)
        code = m.group(1) if m else req.query_params.get("w", "") if _TRAINING_PAGE.match(path) else ""
        if code and _CODE.match(code) and req.cookies.get(COOKIE) != code and resp.status_code < 400:
            resp.set_cookie(COOKIE, code, max_age=COOKIE_DAYS * 86400, httponly=True, samesite="lax",
                            secure=req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https", path="/")
        if not _TRAINING_PAGE.match(path) or resp.status_code != 200 \
                or not resp.headers.get("content-type", "").startswith("text/html"):
            return resp
        body = b"".join([chunk async for chunk in resp.body_iterator])
        data = add_script(body.decode("utf-8", "replace")).encode("utf-8")
        fixed = Response(data, status_code=resp.status_code, background=resp.background)
        fixed.raw_headers = [(k, v) for k, v in resp.raw_headers if k.lower() != b"content-length"] + [
            (b"content-length", str(len(data)).encode())]  # (raw headers keep every Set-Cookie)
        return fixed


def welcome_link(j: "Jimmy", url: str, name: str) -> str:
    """The welcome email's video link, with the person's list code so the stats know who watched."""
    from . import todo
    return f"{url}?w={quote(todo.code(j.cfg, name, j.db))}" if url else url


# ---- the report: Reports > Training video views (owners) ------------------------------------------------------
def _rows(j: "Jimmy", table: Table, col: Any, days: int) -> list[dict[str, Any]]:
    q = select(table)
    if days:
        q = q.where(col >= j.now() - timedelta(days=days))
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(q.order_by(col.desc()))]


def pct(r: dict[str, Any]) -> int:
    d = r.get("duration") or 0
    return 100 if r.get("finished") else (min(99, int(100 * (r.get("seconds") or 0) / d)) if d else 0)


def _mins(s: float) -> str:
    s = int(s or 0)
    return f"{s // 60}:{s % 60:02d}"


def _total(s: float) -> str:
    m = int(round((s or 0) / 60))
    return f"{m} min" if m < 120 else f"{m // 60} h {m % 60} min"


def summary(j: "Jimmy", days: int = 30) -> dict[str, Any]:
    """Numbers for the report (and tests)."""
    from . import training
    w = _rows(j, training_watches, training_watches.c.started, days)
    o = _rows(j, training_opens, training_opens.c.ts, days)
    per: dict[str, dict[str, Any]] = {}
    for k in training.VIDEOS:
        ws = [r for r in w if r["video"] == k]
        per[k] = {"opens": sum(1 for r in o if r["video"] == k), "plays": len(ws),
                  "people": len({r["viewer"] for r in ws if r["viewer"]}),
                  "unknown": sum(1 for r in ws if not r["viewer"]),
                  "finished": sum(1 for r in ws if r["finished"]),
                  "avg": int(sum(pct(r) for r in ws) / len(ws)) if ws else None,
                  "seconds": sum(r["seconds"] or 0 for r in ws),
                  "last": max((r["last_seen"] or r["started"] for r in ws), default=None)}
    people: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)  # name -> video -> best play
    for r in w:
        if not r["viewer"]:
            continue
        b = people[r["viewer"]].get(r["video"])
        if b is None or pct(r) > pct(b):
            people[r["viewer"]][r["video"]] = {**r, "plays": (b or {}).get("plays", 0) + 1}
        else:
            b["plays"] = b.get("plays", 1) + 1
            b["last_seen"] = max(b["last_seen"] or b["started"], r["last_seen"] or r["started"])
    return {"watches": w, "opens": o, "per": per, "people": dict(people),
            "all_opens": sum(1 for r in o if r["video"] == "all")}


def page(j: "Jimmy", snap: "Snapshot", days: int = 30, who: str = "", video: str = "") -> str:
    from . import training
    days = days if days in PERIODS else 30
    s = summary(j, days)
    V = training.VIDEOS
    base = "/dashboard/videos"

    def link(**kw: Any) -> str:
        q = {"days": days, "who": who, "v": video, **kw}
        return base + "?" + "&amp;".join(f"{k}={quote(str(x))}" for k, x in q.items() if x not in ("", None))

    def title(k: str) -> str:
        return V[k]["title"] if k in V else k

    span = "all time" if not days else f"the last {days} days"
    per_chip = " ".join(f"<a class=tag style='{'background:#2b2f36;color:#fff' if d == days else ''}' "
                        f"href='{link(days=d)}'>{'All time' if not d else f'{d} days'}</a>" for d in PERIODS)
    w = s["watches"]
    named = {r["viewer"] for r in w if r["viewer"]}
    tiles = (f"<div class=vtiles style='display:flex;flex-wrap:wrap;gap:10px;margin:12px 0 4px'>"
             + "".join(f"<div style='flex:1 1 150px;border:1px solid #e1e4e8;border-radius:10px;padding:10px 14px;"
                       f"background:#fff'><div class=sm>{escape(a)}</div>"
                       f"<div style='font-size:26px;font-weight:700'>{escape(b)}</div></div>" for a, b in (
                           ("Plays", str(len(w))), ("People who watched", str(len(named))),
                           ("Watched to the end", f"{int(100 * sum(1 for r in w if r['finished']) / len(w))}%" if w else "–"),
                           ("Time watched", _total(sum(r["seconds"] or 0 for r in w))),
                           ("Page opens", str(len(s["opens"])))))
             + "</div>")

    # who hasn't watched their own video yet
    def own(p: Any) -> str:
        return training.kind_for(p)
    active = [p for p in snap.team + snap.vendors if getattr(p, "contact_status", "") != "Inactive"]
    allw = s if not days else summary(j, 0)  # "hasn't watched" looks at all time
    not_yet = [p for p in active if not any(r.get("finished") or pct(r) >= 50
                                            for r in [allw["people"].get(p.name, {}).get(own(p), {})] if r)]
    vend = sorted((p for p in not_yet if own(p) == "vendors"), key=lambda p: p.name.lower())
    team = sorted((p for p in not_yet if own(p) == "team"), key=lambda p: p.name.lower())

    def names(ps: list[Any]) -> str:
        return ", ".join(f"<a href='{link(who=p.name, v='')}'>{escape(p.name)}</a>" for p in ps) or "Everyone has."
    todo_box = (f"<div class=card><h3 style='margin:0 0 6px'>Haven't watched their video yet</h3>"
                f"<p class=sm>Less than half of their own video, any time since stats began: vendors the vendor video, "
                f"the team the team video. Only people Jimmy could recognize count (see the note at the bottom).</p>"
                f"<p><b>Vendors ({len(vend)}):</b> {names(vend)}</p><p><b>Team ({len(team)}):</b> {names(team)}</p></div>")

    rows = "".join(
        f"<tr><td><a href='{link(v=k, who='')}'><b>{escape(V[k]['label'])}</b></a><br><span class=sm>{escape(V[k]['for'])}</span></td>"
        f"<td class=num>{r['opens']}</td><td class=num>{r['plays']}</td><td class=num>{r['people']}</td>"
        f"<td class=num>{r['unknown']}</td><td class=num>{r['finished']}</td>"
        f"<td class=num>{'' if r['avg'] is None else str(r['avg']) + '%'}</td><td class=num>{_mins(r['seconds'])}</td>"
        f"<td>{escape(fmt_time(j.cfg, r['last'])) if r['last'] else ''}</td></tr>"
        for k, r in sorted(s["per"].items(), key=lambda kv: (-kv[1]["plays"], -kv[1]["opens"], V[kv[0]]["label"]))
        if r["plays"] or r["opens"])
    idle = sorted(V[k]["label"] for k, r in s["per"].items() if not (r["plays"] or r["opens"]))
    by_video = (f"<div class=card><h3 style='margin:0 0 6px'>By video</h3><div class=tw><table><tr><th>Video</th>"
                f"<th>Page opens</th><th>Plays</th><th>People</th><th>Not known</th><th>To the end</th>"
                f"<th>Avg watched</th><th>Time watched</th><th>Last watched</th></tr>{rows}</table></div>"
                + (f"<p class=sm><b>Not opened in {escape(span)}:</b> {escape(', '.join(idle))}.</p>" if idle else "")
                + f"<p class=sm>The page with every video (/training) was opened {s['all_opens']} times. "
                f"Tap a video to see who watched it.</p></div>")

    kinds = {p.name: p.kind for p in snap.team + snap.vendors}
    prow = []
    for name, vids in sorted(s["people"].items(), key=lambda kv: kv[0].lower()):
        bits = ", ".join(f"{escape(V[k]['label'] if k in V else k)} {pct(r)}%" for k, r in
                         sorted(vids.items(), key=lambda kv: -pct(kv[1])))
        last = max((r["last_seen"] or r["started"] for r in vids.values()), default=None)
        prow.append(f"<tr><td><a href='{link(who=name, v='')}'><b>{escape(name)}</b></a></td>"
                    f"<td>{'Vendor' if kinds.get(name) == 'vendor' else 'Team' if name in kinds else ''}</td>"
                    f"<td class=num>{len(vids)}</td><td>{bits}</td><td>{escape(fmt_time(j.cfg, last)) if last else ''}</td></tr>")
    unknown = sum(1 for r in w if not r["viewer"])
    by_person = (f"<div class=card><h3 style='margin:0 0 6px'>By person</h3><div class=tw><table><tr><th>Person</th>"
                 f"<th></th><th>Videos</th><th>How much of each (best play)</th><th>Last watched</th></tr>{''.join(prow)}"
                 f"</table></div><p class=sm>{unknown} plays by someone Jimmy couldn't recognize in {escape(span)}.</p></div>"
                 if prow or unknown else
                 f"<div class=card><h3 style='margin:0 0 6px'>By person</h3><p class=sm>No plays in {escape(span)} yet.</p></div>")

    # the latest plays, or one person's / one video's
    pick = [r for r in w if (not who or r["viewer"] == who) and (not video or r["video"] == video)]
    head = ("Latest plays" if not (who or video) else
            f"{escape(who or 'Everyone')} · {escape(title(video)) if video else 'every video'}")
    clear = f" <a class=sm href='{link(who='', v='')}'>Show everyone</a>" if who or video else ""
    lrows = "".join(
        f"<tr><td>{escape(fmt_time(j.cfg, r['started']))}</td><td>{escape(r['viewer'] or 'Someone not known')}</td>"
        f"<td>{escape(title(r['video']))}</td><td class=num>{pct(r)}%{' ✓' if r['finished'] else ''}</td>"
        f"<td class=num>{_mins(r['seconds'])} of {_mins(r['duration'])}</td><td>{escape(r['device'] or '')}</td>"
        f"<td class=sm>{'signed in' if r['how'] == 'dashboard' else 'their list' if r['how'] == 'list' else ''}</td></tr>"
        for r in pick[:100])
    extra = ""
    if who and not any(r["viewer"] == who for r in w):
        extra = f"<p>{escape(who)} hasn't played a video in {escape(span)}.</p>"
    latest = (f"<div class=card id=plays><h3 style='margin:0 0 6px'>{head}{clear}</h3>{extra}<div class=tw><table><tr><th>When</th>"
              f"<th>Who</th><th>Video</th><th>Watched</th><th>Time</th><th>Device</th><th>Known by</th></tr>{lrows}"
              f"</table></div></div>")

    note = ("<p class=sm>How Jimmy knows who watched: someone signed in to the dashboard on that phone or computer, "
            "or who opened their own Jimmy list or their welcome email's video link on it. Anyone else (a link "
            "forwarded to a new vendor, say) shows as not known. Watched = time actually played; skipping ahead "
            "doesn't count. To the end = 90% or more. No outside trackers: only Jimmy keeps these.</p>")
    return (f"<div class=card><p class=sm>Plays of the training videos Jimmy hosts (the /training pages, opened from "
            f"every page's video card, the to-do pages, Help and the welcome email), in {escape(span)}.</p>"
            f"<div class=chips>{per_chip}</div>{tiles}</div>" + todo_box + by_video + by_person + latest + note)
