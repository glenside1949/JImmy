"""Training videos published to Glenside's YouTube channel on their own (Marc, Dec 21:
"After this I want them to publish direct").

Jimmy's own pages (/training/...) keep playing Jimmy's own copies. On top of that, every training
video in jimmy/static/training/ has an unlisted copy on Glenside's YouTube channel, and when a video
is remade (a new <kind>.mp4 lands in the repo and goes out with the nightly deploy) Jimmy:

  1. uploads the new file as Unlisted, with the title and words from training.VIDEOS, our captions
     (<kind>.vtt) and our poster (<kind>.jpg) as the thumbnail when YouTube allows it,
  2. checks that YouTube really made it Unlisted (Google keeps API uploads Private until the
     project passes its API audit; then Jimmy deletes the private copy, keeps the old link and
     stops until an owner presses "Try again"),
  3. retires the old copy: Private by default (the link stops playing, its watch stats stay),
     or deleted, or left Unlisted (Settings > Videos),
  4. keeps the list of links: Settings > Videos > Training videos on YouTube, and a CSV.

It runs in the nightly job (after the 2:30 AM backup, so after the 11:30 PM deploy) and when an
owner presses "Publish now". Nothing about a car or a person ever goes to YouTube: only the
training videos, which are made from sample data.

Setup (once):
  YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET  a Google Cloud OAuth client (Web application) with
      the redirect URI <JIMMY_PUBLIC_URL>/dashboard/youtube/callback, YouTube Data API v3 and
      YouTube Analytics API turned on. In Render, on the web service and the nightly job.
  Then an owner presses "Connect YouTube" in Settings > Videos and signs in as the channel.
  Jimmy keeps the refresh token in its database (YOUTUBE_REFRESH_TOKEN in Render wins if set).
  Steps for Marc: docs/youtube.md.

Quota: uploads have their own 100 a day; everything else shares 10,000 units a day (reset
midnight Pacific). What doesn't fit waits for the next run, most-watched videos first (ORDER).
1,000 units a day are left for the watch stats import (spend()). Car walkaround videos use the
same connection and limits (jimmy/walkyt.py, the hourly run).

For the watch stats import: access_token(j) and current(j) -> {kind: YouTube video id}.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import secrets
import threading
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests
from sqlalchemy import Column, DateTime, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata

if TYPE_CHECKING:
    from .engine import Jimmy

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
# force-ssl: upload, captions, change and delete our videos. yt-analytics: the watch stats import.
SCOPES = "https://www.googleapis.com/auth/youtube.force-ssl https://www.googleapis.com/auth/yt-analytics.readonly"
CALLBACK = "/dashboard/youtube/callback"
TAG = "jimmy-training"  # on every video Jimmy uploads, with "jimmy:<kind>", so Jimmy can find its own videos again

DAILY_UNITS = 10_000
STATS_RESERVE = 1_000  # left each day for the watch stats import
# Since 2026 an upload (videos.insert) has its own bucket, 100 a day, and costs 1 unit; everything else
# shares the 10,000 units (developers.google.com/youtube/v3/determine_quota_cost)
UPLOADS_PER_DAY = 100
COST = {"insert": 1, "captions": 400, "thumb": 50, "update": 50, "delete": 50, "list": 1, "playlist_add": 50,
        "playlist_new": 50}
PER_VIDEO = COST["captions"] + COST["thumb"] + COST["update"] + COST["list"]  # units besides the upload itself
# Upload order when there's more to do than one day's quota: the videos most people watch first
ORDER = ("team", "drivers", "vendors", "process", "billing", "costs", "mylist", "carpage", "board", "fixloc", "maildesk")
# Other names a hand upload may carry (the project's file names for the first videos)
ALIASES = {"team": ("Jimmy for the Glenside team",), "vendors": ("Jimmy for vendors",),
           "costs": ("Billing - costs now that Kintone's are in Jimmy",), "maildesk": ("Mail Desk", "Inbox")}
RETIRE = {"private": "Make the old copy Private (its link stops playing; watch stats are kept)",
          "delete": "Delete the old copy from YouTube",
          "keep": "Leave the old copy Unlisted (both links keep playing)"}

K_TOKEN, K_CHANNEL, K_STATE = "youtube:refresh_token", "youtube:channel", "youtube:oauth_state"
K_RETIRE, K_PAUSED, K_LAST, K_ON = "youtube:retire", "youtube:paused", "youtube:last_run", "youtube:on"

yt_videos = Table(
    "youtube_videos",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String(40), index=True),  # training.VIDEOS key
    Column("video_id", String(32), index=True),
    Column("sha256", String(64)),  # of the .mp4 this copy was made from
    Column("title", String(200)),
    Column("state", String(16), index=True),  # live / retired / deleted
    Column("source", String(16)),  # jimmy (uploaded by Jimmy) / adopted (uploaded by hand, matched or pasted)
    Column("ts", DateTime(timezone=True)),  # when it became live
    Column("retired_ts", DateTime(timezone=True)),
    Column("note", Text),
)


class Problem(Exception):
    pass


# ---- connection -----------------------------------------------------------------------------
def configured(j: "Jimmy") -> bool:
    return bool(j.cfg.youtube_client_id and j.cfg.youtube_client_secret)


def refresh_token(j: "Jimmy") -> str:
    return j.cfg.youtube_refresh_token or j.db.get(K_TOKEN) or ""


def connected(j: "Jimmy") -> bool:
    return configured(j) and bool(refresh_token(j))


def redirect_uri(j: "Jimmy") -> str:
    return (j.cfg.public_base_url or "").rstrip("/") + CALLBACK


def connect_url(j: "Jimmy", who: str) -> str:
    """Google's sign-in page. The state is one-time and lasts 15 minutes."""
    state = secrets.token_urlsafe(24)
    j.db.put(K_STATE, json.dumps({"s": state, "by": who, "at": j.now().isoformat()}))
    return AUTH + "?" + urlencode({
        "client_id": j.cfg.youtube_client_id, "redirect_uri": redirect_uri(j), "response_type": "code",
        "scope": SCOPES, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
        "state": state})


def finish_connect(j: "Jimmy", code: str, state: str, who: str) -> str:
    """Google sent the owner back: swap the code for a refresh token. Returns the words to show."""
    try:
        saved = json.loads(j.db.get(K_STATE) or "{}")
    except ValueError:
        saved = {}
    j.db.put(K_STATE, "{}")
    fresh = saved.get("at") and j.now() - datetime.fromisoformat(saved["at"]) < timedelta(minutes=15)
    if not state or not saved.get("s") or not secrets.compare_digest(state, saved["s"]) or not fresh:
        return "That sign-in link expired. Press Connect YouTube again."
    r = requests.post(TOKEN, data={"code": code, "client_id": j.cfg.youtube_client_id,
                                   "client_secret": j.cfg.youtube_client_secret, "redirect_uri": redirect_uri(j),
                                   "grant_type": "authorization_code"}, timeout=30)
    if r.status_code != 200:
        j.db.log("youtube_connect_failed", actor=who, status=r.status_code, error=r.text[:300])
        return f"Google said no ({r.status_code}). Check the client id, secret and redirect URI, then try again."
    body = r.json()
    if not body.get("refresh_token"):
        return "Google didn't give Jimmy a lasting sign-in. Press Connect YouTube again."
    j.db.put(K_TOKEN, body["refresh_token"])
    _token_cache.clear()
    try:
        ch = _call(j, "GET", "/channels", params={"part": "snippet", "mine": "true"}, units=COST["list"])
        items = ch.get("items") or []
        name = items[0]["snippet"]["title"] if items else ""
        j.db.put(K_CHANNEL, json.dumps({"id": items[0]["id"] if items else "", "title": name}))
    except Problem as e:
        name = ""
        j.db.log("youtube_channel_read_failed", error=str(e)[:300])
    j.db.log("youtube_connected", actor=who, person=who, channel=name)
    if not name:
        return ("Connected, but that Google account has no YouTube channel. Press Connect YouTube again and pick "
                "Glenside's channel when Google asks.")
    return f"Connected to the YouTube channel {name}."


def disconnect(j: "Jimmy", who: str) -> str:
    tok = j.db.get(K_TOKEN) or ""
    if tok:
        try:
            requests.post("https://oauth2.googleapis.com/revoke", params={"token": tok}, timeout=15)
        except requests.RequestException:
            pass
    j.db.put(K_TOKEN, "")
    j.db.put(K_CHANNEL, "{}")
    _token_cache.clear()
    j.db.log("youtube_disconnected", actor=who, person=who)
    return "Disconnected. Jimmy won't publish to YouTube until an owner connects it again."


def channel(j: "Jimmy") -> dict:
    try:
        return json.loads(j.db.get(K_CHANNEL) or "{}")
    except ValueError:
        return {}


_token_cache: dict[str, tuple[str, datetime]] = {}


def access_token(j: "Jimmy") -> str:
    """A fresh access token, or "" when YouTube isn't connected."""
    if not connected(j):
        return ""
    rt = refresh_token(j)
    hit = _token_cache.get(rt)
    if hit and hit[1] > datetime.now(timezone.utc) + timedelta(minutes=2):
        return hit[0]
    r = requests.post(TOKEN, data={"client_id": j.cfg.youtube_client_id, "client_secret": j.cfg.youtube_client_secret,
                                   "refresh_token": rt, "grant_type": "refresh_token"}, timeout=30)
    if r.status_code != 200:
        raise Problem(f"YouTube sign-in no longer works ({r.status_code}: {r.text[:150]}). "
                      "An owner needs to press Connect YouTube again.")
    b = r.json()
    _token_cache[rt] = (b["access_token"], datetime.now(timezone.utc) + timedelta(seconds=int(b.get("expires_in", 3600))))
    return b["access_token"]


# ---- quota ----------------------------------------------------------------------------------
def _quota_key(j: "Jimmy") -> str:
    return "youtube:quota:" + j.now().astimezone(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")


def used_today(j: "Jimmy") -> int:
    try:
        return int(j.db.get(_quota_key(j)) or 0)
    except ValueError:
        return 0


def spend(j: "Jimmy", units: int) -> None:
    """Count YouTube API units used today (the watch stats import adds its own here too)."""
    j.db.put(_quota_key(j), str(used_today(j) + int(units)))


def room(j: "Jimmy") -> int:
    return DAILY_UNITS - STATS_RESERVE - used_today(j)


def _uploads_key(j: "Jimmy") -> str:
    return "youtube:uploads:" + j.now().astimezone(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")


def uploads_today(j: "Jimmy") -> int:
    try:
        return int(j.db.get(_uploads_key(j)) or 0)
    except ValueError:
        return 0


def upload_slots(j: "Jimmy") -> int:
    return UPLOADS_PER_DAY - uploads_today(j)


def _count_upload(j: "Jimmy") -> None:
    j.db.put(_uploads_key(j), str(uploads_today(j) + 1))
    spend(j, COST["insert"])


def _call(j: "Jimmy", method: str, path: str, units: int, base: str = API, **kw: Any) -> dict:
    headers = {"Authorization": f"Bearer {access_token(j)}", **kw.pop("headers", {})}
    spend(j, units)
    r = requests.request(method, base + path, headers=headers, timeout=kw.pop("timeout", 60), **kw)
    if r.status_code >= 300:
        raise Problem(f"YouTube {method} {path} {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else {}


# ---- the files ------------------------------------------------------------------------------
def training_dir() -> Path:
    from . import training
    return training.DIR


def sha256(f: Path) -> str:
    h = hashlib.sha256()
    with f.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def files(j: "Jimmy") -> list[tuple[str, Path, str]]:
    """[(kind, mp4 path, sha256)] for every training video Jimmy serves, in upload order."""
    from . import training
    d = training_dir()
    kinds = [k for k in training.VIDEOS if (d / f"{k}.mp4").is_file()]
    kinds.sort(key=lambda k: (ORDER.index(k) if k in ORDER else len(ORDER), list(training.VIDEOS).index(k)))
    return [(k, d / f"{k}.mp4", sha256(d / f"{k}.mp4")) for k in kinds]


def title_for(kind: str) -> str:
    from . import training
    return f"Jimmy: {training.VIDEOS[kind]['title']}"[:100]


def description_for(j: "Jimmy", kind: str) -> str:
    from . import training
    v = training.VIDEOS[kind]
    steps = "\n".join(f"{i}. {t}. {c}" for i, (t, c) in enumerate(training.GUIDE.get(kind, []), 1))
    return (f"{v['title']} ({v['for']}, {v['length']}).\n\n{v['covers']}\n\n"
            + (f"Step by step:\n{steps}\n\n" if steps else "")
            + f"{v['ask']}\n\nAll Jimmy training videos: {(j.cfg.public_base_url or '').rstrip('/')}/training\n"
            "Glenside Auto Sales · Since 1949!")[:4900]


# ---- the list of links ----------------------------------------------------------------------
def rows(j: "Jimmy", state: str | None = None) -> list[dict]:
    with j.db.engine.connect() as c:
        q = select(yt_videos).order_by(yt_videos.c.kind, yt_videos.c.id.desc())
        if state:
            q = q.where(yt_videos.c.state == state)
        return [_row(r) for r in c.execute(q)]


def live(j: "Jimmy") -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows(j, "live"):
        out.setdefault(r["kind"], r)
    return out


def current(j: "Jimmy") -> dict[str, str]:
    """{kind: YouTube video id} of the copy that's live now (for the watch stats import)."""
    return {k: r["video_id"] for k, r in live(j).items()}


def link(video_id: str) -> str:
    return f"https://youtu.be/{video_id}"


def _add(j: "Jimmy", **vals: Any) -> None:
    with j.db.engine.begin() as c:
        c.execute(insert(yt_videos).values(**vals))


def _set(j: "Jimmy", row_id: int, **vals: Any) -> None:
    with j.db.engine.begin() as c:
        c.execute(update(yt_videos).where(yt_videos.c.id == row_id).values(**vals))


def csv_text(j: "Jimmy") -> str:
    from . import training
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Video", "Jimmy page", "YouTube link", "State", "Since", "Retired"])
    for r in rows(j):
        w.writerow([training.VIDEOS.get(r["kind"], {}).get("title", r["kind"]), training.url(j, r["kind"]),
                    link(r["video_id"]), r["state"], (r["ts"] or "") and str(r["ts"])[:16],
                    (r["retired_ts"] or "") and str(r["retired_ts"])[:16]])
    return out.getvalue()


def adopt(j: "Jimmy", kind: str, video_id: str, who: str, note: str = "") -> None:
    """Record a video that's already on YouTube as the live copy of the file Jimmy has now
    (today's hand uploads), so Jimmy doesn't upload it a second time."""
    from . import training
    f = training_dir() / f"{kind}.mp4"
    for r in rows(j, "live"):
        if r["kind"] == kind:
            _set(j, r["id"], state="retired", retired_ts=j.now(), note="replaced by a pasted link")
    _add(j, kind=kind, video_id=video_id, sha256=sha256(f) if f.is_file() else "", title=training.VIDEOS[kind]["title"],
         state="live", source="adopted", ts=j.now(), note=note or f"added by {who}")
    j.db.log("youtube_adopted", actor=who, video=kind, video_id=video_id)


def parse_id(s: str) -> str:
    s = s.strip()
    for pre in ("https://youtu.be/", "http://youtu.be/", "youtu.be/"):
        if s.startswith(pre):
            return s[len(pre):].split("?")[0].split("/")[0]
    if "v=" in s:
        return s.split("v=", 1)[1].split("&")[0]
    if "/shorts/" in s or "/live/" in s or "/embed/" in s:
        return s.rstrip("/").rsplit("/", 1)[1].split("?")[0]
    return s if 6 <= len(s) <= 20 and all(ch.isalnum() or ch in "-_" for ch in s) else ""


def paste_links(j: "Jimmy", text: str, who: str) -> str:
    """Lines like "team https://youtu.be/abc" or "How Jimmy works for vendors, https://youtu.be/xyz"."""
    from . import training
    names = {k: k for k in training.VIDEOS}
    for k, v in training.VIDEOS.items():
        for n in (v["title"], v["label"], title_for(k), *ALIASES.get(k, ())):
            names.setdefault(_norm(n), k)
    done, bad = [], []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        head, _, tail = line.rpartition(" ")
        vid = parse_id(tail)
        kind = names.get(head.strip(" ,:-\t")) or names.get(_norm(head))
        if vid and kind:
            adopt(j, kind, vid, who)
            done.append(kind)
        else:
            bad.append(line[:60])
    msg = f"Saved {len(done)} link{'s' if len(done) != 1 else ''}."
    return msg + (" Couldn't read: " + "; ".join(bad) + "." if bad else "")


def _norm(s: str) -> str:
    s = s.lower().replace("(training video)", "").replace("(process video)", "").replace("(feature video)", "")
    s = s.replace("jimmy:", "").replace(".mp4", "")
    return " ".join("".join(ch if ch.isalnum() else " " for ch in s).split())


def match_channel(j: "Jimmy") -> list[str]:
    """Videos without a live copy in Jimmy's list: look for them on the channel (Jimmy's own uploads by
    tag, hand uploads by title) and adopt the ones found. Costs a few units."""
    from . import training
    missing = [k for k, _f, _s in files(j) if k not in live(j)]
    if not missing:
        return []
    ch = _call(j, "GET", "/channels", params={"part": "contentDetails", "mine": "true"}, units=COST["list"])
    items = ch.get("items") or []
    if not items:
        raise Problem("That Google account has no YouTube channel.")
    uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids: list[str] = []
    page = ""
    for _ in range(20):  # 1,000 videos is plenty
        b = _call(j, "GET", "/playlistItems", units=COST["list"], params={
            "part": "contentDetails", "playlistId": uploads, "maxResults": 50, **({"pageToken": page} if page else {})})
        ids += [it["contentDetails"]["videoId"] for it in b.get("items", [])]
        page = b.get("nextPageToken", "")
        if not page:
            break
    want = {}
    for k in missing:
        v = training.VIDEOS[k]
        for n in (v["title"], v["label"], title_for(k), k, *ALIASES.get(k, ())):
            want.setdefault(_norm(n), k)
    found: dict[str, str] = {}
    for i in range(0, len(ids), 50):
        b = _call(j, "GET", "/videos", units=COST["list"], params={"part": "snippet,status", "id": ",".join(ids[i:i + 50])})
        for it in b.get("items", []):  # newest first, so the first match is the newest copy
            if it.get("status", {}).get("privacyStatus") not in ("unlisted", "public"):
                continue
            tags = it.get("snippet", {}).get("tags") or []
            kind = next((t.split(":", 1)[1] for t in tags if t.startswith("jimmy:") and t.split(":", 1)[1] in missing), "")
            kind = kind or want.get(_norm(it["snippet"].get("title", "")), "")
            if kind and kind not in found:
                found[kind] = it["id"]
    for k, vid in found.items():
        adopt(j, k, vid, "jimmy", note="found on the channel")
    return list(found)


# ---- publishing -----------------------------------------------------------------------------
def retire_mode(j: "Jimmy") -> str:
    m = j.db.get(K_RETIRE) or "private"
    return m if m in RETIRE else "private"


def is_on(j: "Jimmy") -> bool:
    return (j.db.get(K_ON) or "on") == "on"


def paused(j: "Jimmy") -> str:
    return j.db.get(K_PAUSED) or ""


def todo(j: "Jimmy") -> list[tuple[str, Path, str]]:
    """Videos whose file isn't on YouTube yet (new, or remade since the live copy)."""
    have = live(j)
    return [(k, f, s) for k, f, s in files(j) if k not in have or have[k]["sha256"] != s]


def _upload(j: "Jimmy", kind: str, f: Path) -> dict:
    meta = {"snippet": {"title": title_for(kind), "description": description_for(j, kind), "categoryId": "27",
                        "tags": [TAG, f"jimmy:{kind}", "Glenside Auto Sales", "Jimmy"], "defaultLanguage": "en"},
            "status": {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False, "embeddable": True}}
    size = f.stat().st_size
    _count_upload(j)
    r = requests.post(UPLOAD + "/videos", params={"uploadType": "resumable", "part": "snippet,status"},
                      headers={"Authorization": f"Bearer {access_token(j)}", "Content-Type": "application/json; charset=UTF-8",
                               "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
                      data=json.dumps(meta), timeout=60)
    if r.status_code >= 300 or not r.headers.get("Location"):
        raise Problem(f"YouTube upload start {r.status_code}: {r.text[:300]}")
    with f.open("rb") as fh:
        put = requests.put(r.headers["Location"], data=fh, timeout=1800,
                           headers={"Content-Type": "video/mp4", "Content-Length": str(size)})
    if put.status_code >= 300:
        raise Problem(f"YouTube upload {put.status_code}: {put.text[:300]}")
    return put.json()


def _captions(j: "Jimmy", video_id: str, vtt: Path) -> None:
    boundary = "jimmy" + secrets.token_hex(8)
    meta = json.dumps({"snippet": {"videoId": video_id, "language": "en", "name": "English", "isDraft": False}})
    body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
            f"--{boundary}\r\nContent-Type: text/vtt\r\n\r\n").encode() + vtt.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    _call(j, "POST", "/captions", units=COST["captions"], base=UPLOAD, params={"uploadType": "multipart", "part": "snippet"},
          headers={"Content-Type": f"multipart/related; boundary={boundary}"}, data=body)


def _thumbnail(j: "Jimmy", video_id: str, jpg: Path) -> None:
    _call(j, "POST", "/thumbnails/set", units=COST["thumb"], base=UPLOAD, params={"videoId": video_id, "uploadType": "media"},
          headers={"Content-Type": "image/jpeg"}, data=jpg.read_bytes())


def _privacy(j: "Jimmy", video_id: str) -> str:
    b = _call(j, "GET", "/videos", units=COST["list"], params={"part": "status", "id": video_id})
    items = b.get("items") or []
    return items[0]["status"].get("privacyStatus", "") if items else ""


def _retire(j: "Jimmy", row: dict, mode: str) -> None:
    if mode == "keep":
        _set(j, row["id"], state="retired", retired_ts=j.now(), note="left unlisted")
        return
    try:
        if mode == "delete":
            _call(j, "DELETE", "/videos", units=COST["delete"], params={"id": row["video_id"]})
        else:
            _call(j, "PUT", "/videos", units=COST["update"], params={"part": "status"}, json={
                "id": row["video_id"], "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
                                                  "embeddable": True}})
    except Problem as e:
        if " 404" not in str(e):  # already gone from YouTube: fine
            raise
    _set(j, row["id"], state="deleted" if mode == "delete" else "retired", retired_ts=j.now(),
         note="deleted" if mode == "delete" else "made private")


def publish(j: "Jimmy", limit: int = 0, who: str = "jimmy") -> dict:
    """Upload every new or remade training video (as many as today's quota allows). Returns what it did."""
    out: dict[str, Any] = {"uploaded": [], "matched": [], "waiting": [], "error": ""}
    if not connected(j) or not is_on(j):
        out["error"] = "not connected" if not connected(j) else "turned off"
        return out
    if paused(j):
        out["error"] = "paused: " + paused(j)
        return out
    try:
        out["matched"] = match_channel(j)
        mode = retire_mode(j)
        for kind, f, sha in todo(j):
            if room(j) < PER_VIDEO or upload_slots(j) < 1 or (limit and len(out["uploaded"]) >= limit):
                out["waiting"].append(kind)
                continue
            old = live(j).get(kind)
            res = _upload(j, kind, f)
            vid = res["id"]
            state = (res.get("status") or {}).get("privacyStatus") or _privacy(j, vid)
            if state != "unlisted":
                # Google keeps API uploads Private until the project passes its audit. Don't swap a working link
                # for a private one: delete this copy, keep the old link, and stop until an owner says try again.
                try:
                    _call(j, "DELETE", "/videos", units=COST["delete"], params={"id": vid})
                except Problem:
                    pass
                why = (f"YouTube made the upload {state or 'private'} instead of Unlisted. Google does this until the "
                       "Google Cloud project passes YouTube's API audit (docs/youtube.md, step 6).")
                j.db.put(K_PAUSED, why)
                j.db.log("youtube_locked_private", video=kind, state=state)
                j.alert("YouTube publishing paused: " + why[:200], halt=False)
                out["error"] = why
                return out
            for name, fn in (("captions", lambda: _captions(j, vid, f.with_suffix(".vtt"))),
                             ("thumbnail", lambda: _thumbnail(j, vid, f.with_suffix(".jpg")))):
                if f.with_suffix(".vtt" if name == "captions" else ".jpg").is_file():
                    try:
                        fn()
                    except Problem as e:  # a thumbnail needs a verified channel: the video is fine without it
                        j.db.log(f"youtube_{name}_failed", video=kind, video_id=vid, error=str(e)[:300])
            _add(j, kind=kind, video_id=vid, sha256=sha, title=title_for(kind), state="live", source="jimmy",
                 ts=j.now(), note="")
            if old:
                _retire(j, old, mode)
            j.db.log("youtube_uploaded", actor=who, video=kind, video_id=vid, old=old["video_id"] if old else "",
                     retired=mode if old else "")
            out["uploaded"].append(kind)
    except (Problem, requests.RequestException) as e:
        out["error"] = str(e)[:400]
        j.db.log("youtube_publish_failed", error=out["error"])
    finally:
        j.db.put(K_LAST, json.dumps({"at": j.now().isoformat(), "by": who, **out}))
    return out


def nightly(j: "Jimmy") -> str:
    """From the nightly job (python -m jimmy.cli backup). Alerts once a day on a failure."""
    if not connected(j):
        return "youtube: not connected"
    r = publish(j)
    if r["error"] and not r["error"].startswith(("paused", "turned off")) and "YouTube made the upload" not in r["error"]:
        j.alert(f"YouTube publishing failed: {r['error']}"[:300], halt=False)
    return (f"youtube uploaded={len(r['uploaded'])} matched={len(r['matched'])} waiting={len(r['waiting'])}"
            + (f" error={r['error'][:200]}" if r["error"] else ""))


_running = threading.Lock()


def publish_now(j: "Jimmy", who: str) -> str:
    """The owner's "Publish now" button: runs in the background so the page answers right away."""
    if not connected(j):
        return "Connect YouTube first."
    j.db.put(K_PAUSED, "")
    if not _running.acquire(blocking=False):
        return "Jimmy is already publishing. Reload in a few minutes."

    def run() -> None:
        try:
            publish(j, who=who)
        finally:
            _running.release()

    threading.Thread(target=run, daemon=True).start()
    n = len(todo(j))
    return (f"Publishing {n} video{'s' if n != 1 else ''} to YouTube now. Reload this page in a few minutes."
            if n else "Checking the channel. Every video is already on YouTube.")


# ---- Settings > Videos ----------------------------------------------------------------------
def settings_card(j: "Jimmy") -> str:
    from . import training
    btn = ("<form method=post action='/dashboard/owner' style='display:inline-block;margin:4px 8px 4px 0'>"
           "<input type=hidden name=action value={a}><button class='{c}'>{t}</button></form>")
    head = "<div class=card id=youtube><h3 style='margin-top:0'>YouTube: car walkarounds and training videos</h3>"
    if not configured(j):
        return (head + "<p>Jimmy can put every training video on Glenside's YouTube channel as Unlisted, and publish "
                "each remade video there on its own. <b>Not set up yet:</b> add <code>YOUTUBE_CLIENT_ID</code> and "
                "<code>YOUTUBE_CLIENT_SECRET</code> in Render (steps in docs/youtube.md), then come back here and "
                f"press Connect YouTube.</p><p class=muted>Redirect URI to give Google: <code>{escape(redirect_uri(j))}"
                "</code></p></div>")
    if not connected(j):
        return (head + "<p>Ready to connect. Press the button and sign in with the Google account that owns "
                "Glenside's YouTube channel. If Google asks which channel, pick Glenside's.</p>"
                "<p><a class=btn href='/dashboard/youtube/connect' style='text-decoration:none;display:inline-block'>"
                "Connect YouTube</a></p></div>")
    ch = channel(j).get("title") or "(channel name not read yet)"
    have, waiting = live(j), {k for k, _f, _s in todo(j)}
    try:
        last = json.loads(j.db.get(K_LAST) or "{}")
    except ValueError:
        last = {}
    status = []
    if paused(j):
        status.append(f"<p style='color:#b71c1c'><b>Paused.</b> {escape(paused(j))} Press Try again once Google "
                      "approves the audit.</p>")
    elif not is_on(j):
        status.append("<p style='color:#a15c00'><b>Turned off.</b> Remade videos stay on Jimmy's pages only.</p>")
    if last.get("at"):
        bits = [f"{len(last.get('uploaded', []))} uploaded"]
        if last.get("waiting"):
            bits.append(f"{len(last['waiting'])} waiting for tomorrow's YouTube quota")
        status.append(f"<p class=muted>Last run {escape(str(last['at'])[:16].replace('T', ' '))} UTC: "
                      + escape(", ".join(bits)) + (f". Problem: {escape(str(last['error'])[:200])}" if last.get("error") else ".")
                      + "</p>")
    trs = ""
    for k, _f, _s in files(j):
        r = have.get(k)
        cell = (f"<a href='{escape(link(r['video_id']))}' target=_blank rel=noopener>{escape(link(r['video_id']))}</a>"
                if r else "<span class=muted>not on YouTube yet</span>")
        note = "remade: goes up tonight" if (r and k in waiting) else ("goes up tonight" if k in waiting else "up to date")
        trs += (f"<tr><td><a href='{training.path(k)}' target=_blank rel=noopener>{escape(training.VIDEOS[k]['title'])}</a>"
                f"</td><td>{cell}</td><td class=muted>{escape(note)}</td></tr>")
    radios = "".join(f"<label style='display:block;margin:4px 0'><input type=radio name=retire value={m}"
                     f"{' checked' if m == retire_mode(j) else ''}> {escape(w)}</label>" for m, w in RETIRE.items())
    return (head + f"<p>Connected to <b>{escape(ch)}</b>.</p>" + "".join(status) + _walk_lines(j)
            + "<h4 style='margin:14px 0 4px'>Training videos</h4><p>Every training video goes up as <b>Unlisted</b>; "
            "when one is remade, the nightly job uploads the new one and retires the old copy. Jimmy's own pages keep "
            "playing Jimmy's copies.</p>"
            + f"<p class=muted>YouTube today: {uploads_today(j)} of {UPLOADS_PER_DAY} uploads, {used_today(j):,} of "
              f"{DAILY_UNITS:,} other units.</p>"
            "<div style='overflow-x:auto'><table><tr><th>Video</th><th>YouTube link</th><th></th></tr>" + trs + "</table></div>"
            "<p><a href='/dashboard/youtube.csv'>Download the links (CSV)</a></p>"
            + btn.format(a="youtube_publish", c="", t="Try again" if paused(j) else "Publish now")
            + btn.format(a="youtube_on" if not is_on(j) else "youtube_off", c="secondary",
                         t="Turn on" if not is_on(j) else "Turn off")
            + "<form method=post action='/dashboard/owner' style='margin-top:12px'><input type=hidden name=action "
            "value=youtube_retire><p><b>When a video is remade</b></p>" + radios + "<p><button>Save</button></p></form>"
            "<details style='margin-top:10px'><summary>Already uploaded by hand? Paste the links</summary>"
            "<form method=post action='/dashboard/owner'><input type=hidden name=action value=youtube_links>"
            "<p class=muted>One per line: the video's name (as on the Jimmy page) and its YouTube link, like "
            "<code>How Jimmy works for vendors https://youtu.be/abc123</code>. Jimmy also finds hand uploads on the "
            "channel by title on its own.</p><textarea name=links rows=5 style='width:100%'></textarea>"
            "<p><button>Save links</button></p></form></details>"
            + btn.format(a="youtube_disconnect", c="secondary", t="Disconnect YouTube") + "</div>")


def _walk_lines(j: "Jimmy") -> str:
    from . import walkyt
    return walkyt.settings_lines(j)


def save(j: "Jimmy", action: str, form: dict, who: str) -> str:
    if action == "youtube_publish":
        return publish_now(j, who)
    if action in ("youtube_on", "youtube_off"):
        j.db.put(K_ON, "on" if action == "youtube_on" else "off")
        j.db.log("youtube_switched", actor=who, person=who, on=action == "youtube_on")
        return "YouTube publishing is on." if action == "youtube_on" else "YouTube publishing is off."
    if action == "youtube_retire":
        m = form.get("retire", "")
        if m not in RETIRE:
            return "Pick one."
        j.db.put(K_RETIRE, m)
        j.db.log("youtube_retire_set", actor=who, person=who, mode=m)
        return "Saved: " + RETIRE[m] + "."
    if action == "youtube_links":
        return paste_links(j, form.get("links", ""), who)
    if action == "youtube_disconnect":
        return disconnect(j, who)
    return ""
