"""Walkaround videos recorded in Jimmy (Marc, Dec 16).

Before this the final inspector filmed the walkaround, uploaded it to YouTube
and pasted the link into Kintone. Now the final inspection has a "Record or
pick walkaround video" button: on a phone it opens the camera (or the photo
library), and the video goes straight from the phone to Cloudflare Stream,
in pieces, so a dropped signal picks up where it left off. Jimmy's server
never handles the video itself.

Cloudflare converts each video so it plays on any phone or computer. Buyers
at the sale get one public link per car with a player and no sign-in:
<JIMMY_PUBLIC_URL>/v/<stock>. That link goes on the car page, into Kintone's
walkaround_video field and on the auction list, and the auction list has a
"Video links (CSV)" download for the whole sale.

A YouTube link still works when Cloudflare isn't set up or as a backup; the
/v/<stock> page then shows the YouTube player.

Setup (Render, the web service and the nightly backup job):
  CF_ACCOUNT_ID      Cloudflare account id
  CF_STREAM_TOKEN    API token with "Stream: Edit" on that account
  CF_STREAM_KEEP_DAYS  optional, default 365: the nightly job deletes Cloudflare
                     videos this many days after they were recorded (0 = keep forever)
"""
from __future__ import annotations

import base64
import csv
import io
import json
import re
from datetime import timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from sqlalchemy import Column, DateTime, Integer, String, Table, select

from .db import _row, metadata
from .models import Car

if TYPE_CHECKING:
    from .engine import Jimmy

API = "https://api.cloudflare.com/client/v4/accounts/{acct}/stream"
MAX_SECONDS = 600  # 10 minutes is plenty for a walkaround
MAX_BYTES = 4 * 1024 ** 3  # 4 GB (a long 4K phone video); Cloudflare's own limit is 30 GB

videos = Table(
    "walkaround_videos",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("car_id", String(64), index=True),
    Column("stock", String(32), index=True),
    Column("title", String(200)),  # "2019 Honda Accord EX" when recorded, so the public page needs no Kintone call
    Column("vin", String(32)),
    Column("name", String(300)),  # "Glenside Auto Sales - VIN - Year - Make - Model" (Marc, Dec 16)
    Column("source", String(16)),  # cloudflare / youtube
    Column("ref", String(64)),  # Cloudflare video uid or YouTube id
    Column("state", String(16)),  # uploading / uploaded (in a form not saved yet) / attached / deleted
    Column("by", String(200)),
    Column("inspection_id", Integer),
    Column("thumb", String(400)),
    Column("host", String(200)),  # https://customer-xxxx.cloudflarestream.com
)


# ---- settings (Settings > Walkaround videos; Marc, Dec 16: "start with the recommended lowest") ----
QUALITIES = {720: ("720p HD at 30 fps", "Recommended. Clear enough to see scratches and dents, and about half the "
                   "size of 1080p, so it uploads twice as fast."),
             1080: ("1080p HD at 30 fps", "Sharper, the most buyers can see (Cloudflare plays up to 1080p). "
                    "About twice the size and upload time of 720p.")}
KEY_QUALITY, KEY_KEEP = "setting:walkaround_quality", "setting:walkaround_keep_days"
KEY_KFIELD = "setting:walkaround_kintone_field"  # "" = not saved yet (use the default), "-" = don't write it
DEFAULT_KFIELD = "final_check_video"  # Marc, Dec 16


def kintone_field(db: Any) -> str:
    """The Inventory field the car's walkaround link is written to, or '' if it's off."""
    v = db.get(KEY_KFIELD)
    if v in (None, ""):
        return DEFAULT_KFIELD
    return "" if v == "-" else v


def load(cfg: Any, db: Any) -> None:
    """Point Jimmy's walkaround_video at the chosen Kintone field, and switch the write on or off."""
    from . import kintone
    code = kintone_field(db)
    fields = [f for f in cfg.kintone_car_fields if f != "walkaround_video"]
    if code:
        kintone.CAR_OVERRIDES["walkaround_video"] = code
        fields.append("walkaround_video")
    else:
        kintone.CAR_OVERRIDES.pop("walkaround_video", None)
    cfg.kintone_car_fields = fields


def quality(j: "Jimmy") -> int:
    try:
        q = int(j.db.get(KEY_QUALITY) or 720)
    except ValueError:
        q = 720
    return q if q in QUALITIES else 720


def keep_days(j: "Jimmy") -> int:
    v = j.db.get(KEY_KEEP)
    try:
        return max(0, int(v)) if v not in (None, "") else int(j.cfg.cf_stream_keep_days)
    except ValueError:
        return int(j.cfg.cf_stream_keep_days)


def settings_card(j: "Jimmy") -> str:
    q, keep = quality(j), keep_days(j)
    radios = "".join(
        f"<label style='display:block;margin:6px 0'><input type=radio name=quality value={k}{' checked' if k == q else ''}> "
        f"<b>{escape(lbl)}</b>: {escape(why)}</label>" for k, (lbl, why) in QUALITIES.items())
    hook = ("<p class=muted>Cloudflare is connected: inspectors record the video right on the final inspection.</p>"
            if enabled(j.cfg) else
            "<p class=muted><b>Cloudflare isn't connected yet</b>, so the final inspection asks for a YouTube link. "
            "Add <code>CF_ACCOUNT_ID</code> and <code>CF_STREAM_TOKEN</code> in Render to turn on recording "
            "(steps in docs/walkaround-videos.md).</p>")
    return ("<div class=card id=videos><h3 style='margin-top:0'>Walkaround videos</h3>" + hook +
            "<form method=post action='/dashboard/owner'><input type=hidden name=action value=walkaround>"
            "<p><b>Video quality</b>. The inspection phone's camera decides the size, so Jimmy tells the inspector "
            "which camera setting to use and flags a video that's bigger.</p>" + radios +
            f"<p><b>Kintone field</b> for the link: <input name=kintone_field style='width:200px' "
            f"value='{escape(kintone_field(j.db), quote=True)}' placeholder='leave blank to not write it'> "
            "(the field code of a Link field in your Inventory app). " + _kfield_state(j) + "</p>"
            "<p><b>Keep videos for</b> <input name=keep_days type=number min=0 step=1 style='width:90px' "
            f"value='{keep}'> days after filming (0 = keep forever). The nightly job deletes older ones from "
            "Cloudflare, and their links stop playing.</p><p><button>Save</button></p></form></div>")


def _kfield_state(j: "Jimmy") -> str:
    code = kintone_field(j.db)
    if not code:
        return "<span class=muted>Off: the link stays in Jimmy only.</span>"
    known = set(json.loads(j.db.get("setting:field_codes") or "[]"))
    if known and code not in known:
        return (f"<b style='color:#b71c1c'>Jimmy hasn't seen a field called {escape(code)} in Kintone.</b> "
                "Check the field code (Kintone app settings &gt; the field &gt; Field Code).")
    return "<span class=muted>Each saved final inspection writes the link there; cars already filmed are copied over.</span>"


def save_settings(j: "Jimmy", form: dict, by: str) -> str:
    try:
        q = int(form.get("quality") or 720)
        keep = max(0, int(form.get("keep_days") or 0))
    except ValueError:
        return "Not saved: days must be a whole number."
    if q not in QUALITIES:
        return "Not saved: pick a quality."
    j.db.put(KEY_QUALITY, str(q))
    j.db.put(KEY_KEEP, str(keep))
    if "kintone_field" in form:
        code = re.sub(r"[^A-Za-z0-9_\-]", "", form.get("kintone_field", "").strip())[:64]
        j.db.put(KEY_KFIELD, code or "-")
        load(j.cfg, j.db)
    j.db.log("walkaround_settings", person=by, actor=by, quality=q, keep_days=keep, kintone_field=kintone_field(j.db))
    return (f"Saved. Inspectors are asked for {QUALITIES[q][0]}; videos are "
            + (f"kept {keep} days." if keep else "kept forever."))


def enabled(cfg: Any) -> bool:
    return bool(getattr(cfg, "cf_account_id", "") and getattr(cfg, "cf_stream_token", ""))


def public_link(cfg: Any, stock: str) -> str:
    return f"{cfg.public_base_url.rstrip('/')}/v/{stock}"


def is_link(cfg: Any, url: str) -> str:
    """The stock number if url is one of Jimmy's own /v/<stock> links, else ''."""
    m = re.match(r"^(?:https?://[^/]+)?/v/([A-Za-z0-9_-]{1,32})/?$", (url or "").strip())
    return m.group(1) if m else ""


# ---- Cloudflare ------------------------------------------------------------------------
class Cloudflare:
    """The four calls Jimmy makes. Tests swap in a fake (j.stream)."""

    def __init__(self, cfg: Any):
        self.cfg = cfg

    def _h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.cfg.cf_stream_token}"}

    def start(self, size: int, name: str) -> tuple[str, str]:
        """Start a resumable (tus) upload the phone sends straight to Cloudflare.
        Returns (one-time upload URL, video uid)."""
        import httpx
        b64 = lambda s: base64.b64encode(str(s).encode()).decode()  # noqa: E731
        r = httpx.post(API.format(acct=self.cfg.cf_account_id) + "?direct_user=true", timeout=20, headers={
            **self._h(), "Tus-Resumable": "1.0.0", "Upload-Length": str(size),
            "Upload-Metadata": f"maxDurationSeconds {b64(MAX_SECONDS)},name {b64(name[:200])}"})
        if r.status_code >= 300 or not r.headers.get("location"):
            raise RuntimeError(f"Cloudflare said {r.status_code}: {r.text[:300]}")
        url = r.headers["location"]
        uid = r.headers.get("stream-media-id") or _uid_from(url)
        return url, uid

    def details(self, uid: str) -> dict:
        import httpx
        r = httpx.get(API.format(acct=self.cfg.cf_account_id) + f"/{uid}", headers=self._h(), timeout=20)
        r.raise_for_status()
        return r.json().get("result") or {}

    def delete(self, uid: str) -> None:
        import httpx
        r = httpx.delete(API.format(acct=self.cfg.cf_account_id) + f"/{uid}", headers=self._h(), timeout=20)
        if r.status_code not in (200, 204, 404):
            r.raise_for_status()


def _uid_from(url: str) -> str:
    m = re.search(r"/([0-9a-f]{32})(?:[/?]|$)", url)
    return m.group(1) if m else ""


def _client(j: "Jimmy") -> Any:
    return getattr(j, "stream", None) or Cloudflare(j.cfg)


# ---- storage ---------------------------------------------------------------------------
def _insert(j: "Jimmy", **v: Any) -> int:
    with j.db.engine.begin() as c:
        return c.execute(videos.insert().values(ts=j.now(), **v)).inserted_primary_key[0]


def _update(j: "Jimmy", vid: int, **v: Any) -> None:
    with j.db.engine.begin() as c:
        c.execute(videos.update().where(videos.c.id == vid).values(**v))


def rows(j: "Jimmy", **where: Any) -> list[dict]:
    q = select(videos).order_by(videos.c.id)
    for k, v in where.items():
        q = q.where(getattr(videos.c, k) == v)
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(q)]


def current(j: "Jimmy", stock: str = "", car_id: str = "") -> dict | None:
    """The newest attached video for a car (by stock number or car id)."""
    got = rows(j, state="attached", **({"stock": stock} if stock else {"car_id": car_id}))
    return got[-1] if got else None


# ---- the upload ------------------------------------------------------------------------
def start(j: "Jimmy", car: Car, by: str, size: int, name: str) -> dict:
    """The phone asks to send a video of `size` bytes. Returns {url, uid} or {error}."""
    if not enabled(j.cfg):
        return {"error": "Video upload isn't set up yet. Paste a YouTube link instead."}
    if size <= 0 or size > MAX_BYTES:
        return {"error": "That video is too big (over 4 GB). Record a shorter walkaround."}
    try:
        url, uid = _client(j).start(size, name_for(car))
    except Exception as e:  # noqa: BLE001
        j.db.log("walkaround_upload_failed", car_id=car.id, person=by, error=repr(e)[:500])
        return {"error": "Cloudflare didn't take the video just now. Try again, or paste a YouTube link."}
    _insert(j, car_id=car.id, stock=car.stock, title=_title(car), vin=car.vin, name=name_for(car), source="cloudflare", ref=uid,
            state="uploading", by=by)
    j.db.log("walkaround_upload_started", car_id=car.id, person=by, actor=by, uid=uid, bytes=size)
    return {"url": url, "uid": uid}


def video_name(vin: str, year: Any, make: str, model: str) -> str:
    """Marc, Dec 16: every walkaround is named "Glenside Auto Sales - VIN - Year - Make - Model"."""
    return " - ".join(["Glenside Auto Sales"] + [str(x).strip() for x in (vin, year, make, model) if str(x or "").strip()])


def name_for(car: Car) -> str:
    return video_name(car.vin, car.year, car.make, car.model)


def _title(car: Car) -> str:
    return " ".join(x for x in (str(car.year or ""), car.make, car.model) if x)[:200]


def ok_uid(j: "Jimmy", car: Car, uid: str) -> bool:
    """A Cloudflare upload this car started (so nobody can attach someone else's video)."""
    return bool(uid) and any(r["ref"] == uid for r in rows(j, car_id=car.id, source="cloudflare"))


FAIL_CLIP = "failclip"  # filmed on a FAILED final check: kept as a record, never the car's walkaround (Marc, Dec 21)


def attach(j: "Jimmy", car: Car, by: str, inspection_id: int, uid: str = "", youtube: str = "",
           failed: bool = False) -> str:
    """Final inspection saved: this is now the car's walkaround. Returns the public link.
    failed=True: the check failed, so the clip is only kept with that inspection (state failclip): the
    buyer page, auction list, CSV and Kintone keep the last full walkaround from a passing check."""
    state = FAIL_CLIP if failed else "attached"
    if uid:
        row = next(r for r in rows(j, car_id=car.id, source="cloudflare") if r["ref"] == uid)
        thumb, host = "", ""
        try:
            d = _client(j).details(uid)
            thumb = d.get("thumbnail") or ""
            m = re.match(r"^(https://[^/]+)/", d.get("preview") or "")
            host = m.group(1) if m else ""
        except Exception as e:  # noqa: BLE001  (still processing, or a blip: the player works without these)
            j.db.log("walkaround_details_failed", car_id=car.id, uid=uid, error=repr(e)[:300])
        _update(j, row["id"], state=state, inspection_id=inspection_id, thumb=thumb, host=host,
                title=_title(car), name=name_for(car), stock=car.stock, by=by)
    else:
        _insert(j, car_id=car.id, stock=car.stock, title=_title(car), vin=car.vin, name=name_for(car), source="youtube", ref=youtube,
                state=state, by=by, inspection_id=inspection_id,
                thumb=f"https://img.youtube.com/vi/{youtube}/hqdefault.jpg")
    return "" if failed else public_link(j.cfg, car.stock)


def cleanup(j: "Jimmy") -> int:
    """Nightly: delete Cloudflare videos older than CF_STREAM_KEEP_DAYS, and uploads
    that were never attached to a final inspection after 2 days. Returns how many."""
    if not enabled(j.cfg):
        return 0
    keep = keep_days(j)
    now = j.now()
    n = 0
    for r in rows(j, source="cloudflare"):
        ts = r["ts"] if r["ts"].tzinfo else r["ts"].replace(tzinfo=now.tzinfo)
        old = (r["state"] in ("attached", FAIL_CLIP) and keep > 0 and ts < now - timedelta(days=keep)) or \
              (r["state"] in ("uploading", "uploaded") and ts < now - timedelta(days=2))
        if not old:
            continue
        try:
            _client(j).delete(r["ref"])
        except Exception as e:  # noqa: BLE001
            j.db.log("walkaround_delete_failed", car_id=r["car_id"], uid=r["ref"], error=repr(e)[:300])
            continue
        _update(j, r["id"], state="deleted")
        j.db.log("walkaround_deleted", car_id=r["car_id"], uid=r["ref"], was=r["state"])
        n += 1
    return n


# ---- the public page buyers see --------------------------------------------------------
def player(r: dict) -> str:
    if r["source"] == "youtube":
        src = f"https://www.youtube.com/embed/{r['ref']}?rel=0"
    else:
        host = r.get("host") or "https://iframe.videodelivery.net"
        src = f"{host}/{r['ref']}/iframe" if r.get("host") else f"{host}/{r['ref']}"
        if r.get("thumb"):
            from urllib.parse import quote
            src += f"?poster={quote(r['thumb'], safe='')}"
    return (f"<div class=pl><iframe src='{escape(src)}' loading=lazy allowfullscreen "
            "allow='accelerometer;gyroscope;autoplay;encrypted-media;picture-in-picture'></iframe></div>")


def page(j: "Jimmy", stock: str) -> tuple[int, str]:
    """(status, html) for <JIMMY_PUBLIC_URL>/v/<stock>: public, no sign-in."""
    from .util import FOOTER
    r = current(j, stock=stock)
    head = ("<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>")
    css = ("<style>body{margin:0;background:#1f2328;color:#fff;font-family:-apple-system,system-ui,Segoe UI,Roboto,sans-serif}"
           "header{display:flex;align-items:center;gap:10px;padding:10px 14px;background:#111}header img{width:40px;height:40px;"
           "border-radius:50%;object-fit:cover}header b{font-size:16px}main{max-width:960px;margin:auto;padding:12px}"
           "h1{font-size:20px;margin:8px 0 2px}.sub{color:#c9ccd1;font-size:14px;margin:0 0 12px}"
           ".pl{position:relative;padding-top:56.25%;background:#000;border-radius:8px;overflow:hidden}"
           ".pl iframe{position:absolute;inset:0;width:100%;height:100%;border:0}footer{color:#c9ccd1 !important}</style>")
    top = "<header><img src='/jimmy.jpg' alt=''><b>Glenside Auto Sales</b></header>"
    if r is None:
        return 404, (head + f"<title>Walkaround video</title>{css}</head><body>{top}<main><h1>No walkaround video "
                     f"for stock {escape(stock)} yet</h1><p class=sub>Check back after the car's final inspection.</p>"
                     f"</main>{FOOTER}</body></html>")
    title = r.get("name") or video_name(r.get("vin") or "", "", "", r.get("title") or "")
    og = (f"<meta property='og:title' content='{escape(title)}'><meta property='og:description' "
          f"content='Walkaround video from Glenside Auto Sales'>"
          + (f"<meta property='og:image' content='{escape(r['thumb'])}'>" if r.get("thumb") else ""))
    from .util import local
    when = local(j.cfg, r["ts"]).strftime("%m/%d/%Y") if r.get("ts") else ""
    j.db.log("walkaround_viewed", car_id=r["car_id"], stock=stock)
    return 200, (head + f"<title>{escape(title)}</title>{og}{css}</head><body>{top}<main>"
                 f"<h1>{escape(title)}</h1>"
                 f"<p class=sub>Stock {escape(r['stock'])}{' · VIN ' + escape(r['vin']) if r.get('vin') else ''}"
                 f"{' · filmed ' + when if when else ''}</p>{player(r)}{_yt_line(j, r)}</main>{FOOTER}</body></html>")


def _yt_line(j: "Jimmy", r: dict) -> str:
    """The car's YouTube copy, when one was saved (Cars > Auction list > Walkaround videos for YouTube)."""
    from . import walkyt
    y = walkyt.link_for(j, r.get("car_id") or "")
    return (f"<p class=sub style='margin-top:12px'>Also on YouTube: <a style='color:#ff8a8a' href='{escape(y)}' "
            f"target=_blank rel=noopener>{escape(y)}</a></p>" if y else "")


# ---- export (Marc: "I would just need the URLs to be able to export") ------------------
def csv_for(j: "Jimmy", cars: list[Car]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    from . import walkyt
    w.writerow(["Stock", "VIN", "Year", "Make", "Model", "Color", "Miles", "Video name", "Walkaround video", "YouTube"])
    yts = walkyt.links(j)
    for c in cars:
        link = link_for(j, c)
        y = yts.get(c.id)
        w.writerow([c.stock, c.vin, c.year, c.make, c.model, c.color, c.miles if c.miles is not None else "",
                    name_for(c) if link else "", link, f"https://youtu.be/{y['video_id']}" if y else ""])
    return out.getvalue()


def link_for(j: "Jimmy", car: Car) -> str:
    """The car's public walkaround link, or '' if it has none yet."""
    if current(j, car_id=car.id):
        return public_link(j.cfg, car.stock)
    v = car.walkaround_video or ""
    if is_link(j.cfg, v):  # Jimmy's own /v link with no passing video behind it: nothing to show
        return ""
    return v if v.startswith("http") else ""


def fix_failed_clips(j: "Jimmy") -> int:
    """Once (Dec 21): clips saved with a FAILED final check before the rule above stop counting as the
    car's walkaround."""
    flag = "fix:failclips_dec21"
    if j.db.get(flag):
        return 0
    from . import inspections as I
    failed = {r["id"] for r in I.all_rows(j) if r["kind"] == I.FINAL and r["outcome"] == "fail"}
    n = 0
    for r in rows(j, state="attached"):
        if r.get("inspection_id") in failed:
            _update(j, r["id"], state=FAIL_CLIP)
            n += 1
    j.db.log("failed_clips_fixed", count=n)
    j.db.put(flag, "1")
    return n


# ---- the button on the final inspection form -------------------------------------------
def waiting_upload(j: "Jimmy", car: Car) -> dict | None:
    """A video uploaded for this car in the last 2 days that no saved final check uses yet (the save
    was turned back, or it crashed): the form keeps it so nobody films again (Marc, Dec 21)."""
    now = j.now()
    for r in reversed(rows(j, car_id=car.id, source="cloudflare", state="uploaded")):
        ts = r["ts"] if r["ts"].tzinfo else r["ts"].replace(tzinfo=now.tzinfo)
        if ts > now - timedelta(days=2):
            return r
    return None


def mark_uploaded(j: "Jimmy", uid: str) -> None:
    """The phone sent this video with a final check that was turned back: keep it for the next try."""
    with j.db.engine.begin() as c:
        c.execute(videos.update().where(videos.c.ref == uid).where(videos.c.state == "uploading").values(state="uploaded"))


def detach(j: "Jimmy", inspection_id: int) -> None:
    """A final check save was undone: its video goes back to waiting for a save."""
    with j.db.engine.begin() as c:
        c.execute(videos.update().where(videos.c.inspection_id == inspection_id)
                  .values(state="uploaded", inspection_id=None))


def form_html(j: "Jimmy", start_url: str, car: Car | None = None) -> str:
    """Record/pick a video (sent straight to Cloudflare), with a YouTube link as the backup."""
    if not enabled(j.cfg):
        return ""
    keep = waiting_upload(j, car) if car is not None else None
    if keep:
        top = (f"<div class='wv done'><label class='go wvb'>✓ Video already uploaded (tap to replace) "
               "<input type=file accept='video/*' class=wvf style='display:none'></label>"
               f"<input type=hidden name=video_uid class=wvu value='{escape(keep['ref'])}'>"
               "<div class=note style='color:#2e7d32;font-weight:600'>Your walkaround from before is kept. "
               "No need to film it again.</div>")
    else:
        top = ("<div class=wv><label class='go wvb'>🎥 Record or pick walkaround video"
               "<input type=file accept='video/*' class=wvf style='display:none'></label>"
               "<input type=hidden name=video_uid class=wvu>")
    return ("<label class=lb>Walkaround video (required to pass; skip it if the car fails)</label>" + top +
            "<div class=wvp style='display:none'><div class=wvbar><span></span></div><div class='note wvt'></div></div>"
            "<div class='note wvq' style='display:none;color:#a15c00;font-weight:600'></div></div>"
            "<div class=note>Film the walk around the car, then tap the button and pick the video. It uploads "
            "on its own (keep this page open) and buyers get a public link to watch it at the sale. "
            f"Camera setting: <b>{QUALITIES[quality(j)][0]}</b> (iPhone: Settings &gt; Camera &gt; Record Video). "
            "Bigger than that only makes the upload slower.</div>"
            "<details class=wvy><summary class=note>Or paste a YouTube link instead</summary>"
            "<input type=url name=video inputmode=url placeholder='https://youtu.be/...'></details>"
            f"<script>window.JIMMY_VIDEO_START={_js_str(start_url)};window.JIMMY_VIDEO_Q={quality(j)}</script>")


def _js_str(s: str) -> str:
    import json
    return json.dumps(s).replace("</", "<\\/")


CSS = """.wvb{display:block;text-align:center;font-size:17px;padding:12px;border-radius:8px;cursor:pointer;margin:4px 0}
.wvbar{height:10px;background:#e5e7eb;border-radius:5px;overflow:hidden;margin:8px 0 4px}.wvbar span{display:block;height:100%;
width:0;background:#2e7d32;transition:width .3s}.wv.done .wvb{background:#2e7d32;border-color:#2e7d32}.wvy summary{cursor:pointer;margin-top:6px}"""

# A small tus client: 8 MB pieces straight to Cloudflare; if a piece fails it asks
# Cloudflare how much arrived and carries on from there (retries for ~10 minutes).
JS = """<script>(function(){var f=document.querySelector('form.insp .wvf');if(!f)return;var form=f.closest('form'),
box=form.querySelector('.wv'),bar=box.querySelector('.wvbar span'),txt=box.querySelector('.wvt'),uid=box.querySelector('.wvu'),
btn=box.querySelector('.wvb'),save=form.querySelector('button.save'),CH=8*1024*1024;
function say(t){box.querySelector('.wvp').style.display='block';txt.textContent=t}
function mb(n){return (n/1048576).toFixed(0)+' MB'}
var q=box.querySelector('.wvq');
function check(file){q.style.display='none';try{var v=document.createElement('video'),u=URL.createObjectURL(file);v.preload='metadata';
v.onloadedmetadata=function(){var s=Math.min(v.videoWidth,v.videoHeight),bps=v.duration?file.size/v.duration:0;URL.revokeObjectURL(u);
var Q=window.JIMMY_VIDEO_Q||720;if(s>Q||bps>(Q>720?4e6:2.5e6)){q.textContent='This video is '+(s>1080?'4K':s>Q?s+'p':'very high quality')+
', bigger than the '+Q+'p we use. It will still upload, just slower. Next time set the camera to '+Q+'p HD at 30 fps '+
'(iPhone: Settings > Camera > Record Video).';q.style.display='block'}};
v.onerror=function(){URL.revokeObjectURL(u)};v.src=u}catch(e){}}
f.addEventListener('change',function(){var file=f.files[0];if(!file)return;uid.value='';box.classList.remove('done');check(file);
save.disabled=true;say('Starting upload...');bar.style.width='0';
var me=(form.querySelector('input[name=me]')||{}).value||'';
fetch(window.JIMMY_VIDEO_START,{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({me:me,size:file.size,name:file.name})}).then(function(r){return r.json()}).then(function(s){
if(s.error){say(s.error);save.disabled=false;return}send(file,s.url,s.uid,0,0)}).catch(function(){
say('Could not start the upload. Check the signal and pick the video again.');save.disabled=false})});
function send(file,url,id,off,tries){if(off>=file.size){uid.value=id;box.classList.add('done');
btn.firstChild.textContent='✓ Video uploaded (tap to replace) ';bar.style.width='100%';
say('Uploaded '+mb(file.size)+'. Cloudflare is getting it ready to play. You can save the inspection now.');save.disabled=false;return}
var end=Math.min(off+CH,file.size);var x=new XMLHttpRequest();x.open('PATCH',url);
x.setRequestHeader('Tus-Resumable','1.0.0');x.setRequestHeader('Upload-Offset',String(off));
x.setRequestHeader('Content-Type','application/offset+octet-stream');
x.upload.onprogress=function(e){var d=off+e.loaded;bar.style.width=(100*d/file.size).toFixed(1)+'%';
say('Uploading '+mb(d)+' of '+mb(file.size)+'... keep this page open')};
x.onload=function(){if(x.status>=200&&x.status<300){var n=parseInt(x.getResponseHeader('Upload-Offset')||end,10);send(file,url,id,n,0)}
else retry()};x.onerror=retry;x.send(file.slice(off,end));
function retry(){if(tries>40){say('The upload stopped. Pick the video again to restart it.');save.disabled=false;return}
say('Signal dropped. Trying again...');setTimeout(function(){var h=new XMLHttpRequest();h.open('HEAD',url);
h.setRequestHeader('Tus-Resumable','1.0.0');h.onload=function(){var n=parseInt(h.getResponseHeader('Upload-Offset'),10);
send(file,url,id,isNaN(n)?off:n,tries+1)};h.onerror=function(){send(file,url,id,off,tries+1)};h.send()},
Math.min(15000,1000*(tries+1)))}}})();</script>"""
