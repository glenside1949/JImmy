"""Arbitration (Marc, Dec 15: "an incoming arbitration flag ... on the initial
inspection we need to add a box where we have to flag a car to be arbitrated and
why. It then goes on a list, and there are notes, dates submitted, amount
requested, amount received, date received. The goal of this is to arbitrate cars
that are not what we thought we were buying.")

How it works
* Check-in inspection: an "Arbitrate this car" box. Ticking it makes "Why" required
  (what's different from what we thought we bought: frame damage, a bad engine,
  miles or title not as announced ...). On save the car goes on the Arbitration list.
* Missed it at check-in? Owners and managers can flag a car from the list itself
  (stock number or VIN + why), and a car whose Kintone "Purchase ARB requested"
  field says yes, with nothing on the list yet, is shown there with one button to add it.
* The list (dashboard, Office > Purchase ARB, owners and managers): each car with its
  reason, status, date submitted, amount requested, amount received, date received
  and dated notes. Typing a submitted date moves it to Submitted; a received date
  moves it to Received. Denied and Withdrawn close it by hand.
* Car page: an Arbitration card for the team (never vendors) with all of the above,
  and the car's Kintone ARB fields beside it.
* Who handles it (Marc, Dec 15: "Arbitration also needs a permission or role so that we
  can assign it to somebody"): the person with the Arbitration duty, ticked on Settings >
  People (or a Team tab role of Arbitration). With nobody ticked, whoever bought the car,
  else the escalation owner. Each car's "Assigned to" can be changed on the list.
  The assignee gets one text when a car is flagged, and "Submit arbitration" sits at the
  top of their list until a date submitted is in (auction arbitration windows are short),
  then "Follow up arbitration" if nothing is received 7 days after it was submitted.

* Photos and video (Marc, Dec 17: "If you flag a car for arbitration we should be able to
  load photos or a video"): the check-in box, the car page and the list all take photos
  (HEIC fine) and a video. Photos are kept at 2048 px, sharper than the 640 px recon
  photos, because they go to the auction. Videos go from the phone straight to Cloudflare
  Stream, the same way as walkaround videos, but they are never shown on the public /v/
  page and are never deleted by the nightly job. Photos and videos show on the car page
  (team only, never vendors) and on the list, with "Download all photos (.zip)" and a
  video link to send to the auction.

Everything lives in Jimmy's own database (table `arbitrations`) and every change is
logged (events arb_flagged / arb_updated / arb_note), so it's in the nightly backup.
Nothing is written to Kintone.
"""
from __future__ import annotations

import json
import re
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select

from .db import _row, metadata
from .models import IN_STOCK, PENDING, Car, Person, Snapshot
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

TO_SUBMIT, SUBMITTED, RECEIVED, DENIED, WITHDRAWN = "To submit", "Submitted", "Received", "Denied", "Withdrawn"
STATUSES = (TO_SUBMIT, SUBMITTED, RECEIVED, DENIED, WITHDRAWN)
OPEN = (TO_SUBMIT, SUBMITTED)
TAG = {TO_SUBMIT: "late", SUBMITTED: "warn", RECEIVED: "ok", DENIED: "bad", WITHDRAWN: ""}

arbitrations = Table(
    "arbitrations",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),  # when it was flagged
    Column("car_id", String(64), index=True),
    Column("flagged_by", String(200)),
    Column("source", String(40)),  # check-in inspection / arbitration list / Kintone ARB field
    Column("inspection_id", Integer),
    Column("reason", Text),
    Column("status", String(20)),
    Column("submitted_on", String(10)),  # YYYY-MM-DD
    Column("requested", Float),
    Column("received", Float),
    Column("received_on", String(10)),
    Column("notes", Text),  # JSON list of {"on", "by", "text"}
    Column("assigned_to", String(200)),
    Column("updated", DateTime(timezone=True)),
    Column("updated_by", String(200)),
)


# evidence videos (Cloudflare Stream uid per arbitration); photos are in the photos table, phase "arb"
arb_videos = Table(
    "arbitration_videos",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("arbitration_id", Integer, index=True),  # empty while uploading
    Column("car_id", String(64), index=True),
    Column("uid", String(64)),
    Column("state", String(16)),  # uploading / attached / deleted
    Column("by", String(200)),
    Column("host", String(200)),
    Column("thumb", String(400)),
)

PHASE = "arb"  # photos.phase for arbitration evidence (the column is 8 characters)
PHOTO_FIELD, VIDEO_FIELD = "arb_photos", "arb_video_uid"
MAX_PHOTOS = 30  # per upload


# ---- storage ----------------------------------------------------------------------------
def rows(j: "Jimmy", car_id: str | None = None, ids: list[int] | None = None) -> list[dict]:
    if not car_id and not ids:
        from . import speed
        return speed.rows("arbitrations", lambda: _rows(j))
    return _rows(j, car_id, ids)


def _rows(j: "Jimmy", car_id: str | None = None, ids: list[int] | None = None) -> list[dict]:
    q = select(arbitrations).order_by(arbitrations.c.id)
    if car_id:
        q = q.where(arbitrations.c.car_id == car_id)
    if ids:
        q = q.where(arbitrations.c.id.in_(ids))
    with j.db.engine.begin() as c:
        out = [_row(r) for r in c.execute(q)]
    for r in out:
        r["notes"] = json.loads(r["notes"] or "[]")
    return out


def get(j: "Jimmy", aid: int) -> dict | None:
    return next(iter(rows(j, ids=[aid])), None)


def for_car(j: "Jimmy", car_id: str) -> dict | None:
    """The car's newest arbitration, or None."""
    rs = rows(j, car_id)
    return rs[-1] if rs else None


def is_open(r: dict | None) -> bool:
    return bool(r) and r["status"] in OPEN


def can_edit(p: Any) -> bool:
    """Owners and managers edit the list (the dashboard is theirs)."""
    return p is not None and getattr(p, "kind", "") == "team" and (p.role or "").lower() in ("owner", "manager")


FOLLOW_UP_DAYS = 7


def handles(j: "Jimmy", p: Any) -> bool:
    """Has the Arbitration duty: ticked on Settings > People, or a Team tab role of Arbitration."""
    if p is None or getattr(p, "kind", "") != "team" or p.contact_status == "Inactive":
        return False
    if getattr(p, "tags", None):  # role tags set on People (jimmy/roles.py, Dec 17)
        return "Arbitration" in p.tags
    if (p.role or "").strip().lower() in ("arbitration", "arbitrator", "arbitrations"):
        return True
    from . import people
    return "arbitration" in (people.profile(j, p).get("inspects") or [])


def handlers(j: "Jimmy", snap: Snapshot) -> list[Person]:
    return [p for p in snap.team if handles(j, p)]


def assignee(j: "Jimmy", snap: Snapshot, car: Car, r: dict | None = None) -> Person | None:
    """Who a car's arbitration is on: the row's Assigned to, else the Arbitration duty, else the buyer."""
    if r and r.get("assigned_to"):
        p = snap.person(r["assigned_to"])
        if p is not None and p.kind == "team" and p.contact_status != "Inactive":
            return p
    hs = handlers(j, snap)
    return hs[0] if hs else submitter(j, snap, car)


def kintone_says_yes(car: Car) -> bool:
    """Kintone's Purchase ARB Requested says yes: "Yes", or (as Glenside fills it) the date it was requested."""
    v = (car.purchase or {}).get("arb_requested")
    return isinstance(v, str) and bool(v.strip()) and v.strip().lower() not in ("no", "n", "false", "0", "none", "-")


IGNORE = "arbignore:"  # + car id: an owner/manager dismissed Kintone's ARB request (Marc, Dec 20)


def ignored(j: "Jimmy") -> dict[str, dict]:
    return {k[len(IGNORE):]: json.loads(v) for k, v in j.db.get_prefix(IGNORE).items() if v}


def kintone_pending(j: "Jimmy", snap: Snapshot, on_list: set[str] | None = None) -> list[Car]:
    """Cars Kintone says ARB requested for that aren't on the list and nobody ignored."""
    if on_list is None:
        on_list = {r["car_id"] for r in rows(j)}
    ign = ignored(j)
    return [c for c in snap.cars if kintone_says_yes(c) and c.id not in on_list and c.id not in ign]


def kintone_arb(car: Car) -> dict[str, Any]:
    """Kintone's three Purchase ARB fields (live, or from an imported export): requested (date if it's a
    date, else ""), notes, requested adjustment (number or None). Shown only with arbitration (Marc, Dec 17)."""
    p = car.purchase or {}
    req = str(p.get("arb_requested") or "").strip()
    try:
        on = _date(req)
    except ValueError:
        on = ""
    try:
        adj = _money(str(p.get("arb_adjust") or ""))
    except ValueError:
        adj = None
    try:
        done = _date(str(p.get("arb_done") or ""))
    except ValueError:
        done = ""
    return {"requested": req, "on": on, "notes": str(p.get("arb_notes") or "").strip(), "adjust": adj,
            "adjust_text": str(p.get("arb_adjust") or "").strip(),
            "followup": str(p.get("arb_followup") or "").strip(), "done": done}


def kintone_kv(car: Car) -> str:
    k = kintone_arb(car)
    rows = [("Purchase ARB requested", escape(_d(k["on"]) if k["on"] else k["requested"])),
            ("Purchase ARB notes", f"<span style='white-space:pre-wrap'>{escape(k['notes'])}</span>" if k["notes"] else ""),
            ("Requested adjustment", _m(k["adjust"]) if k["adjust"] is not None else escape(k["adjust_text"])),
            ("Kevin ARB notes", f"<span style='white-space:pre-wrap'>{escape(k['followup'])}</span>" if k["followup"] else ""),
            ("Purchase ARB completed", escape(_d(k["done"])) if k["done"] else "")]
    body = "".join(f"<b>{a}</b><span>{b}</span>" for a, b in rows if b)
    return (f"<div class=kv style='margin-top:6px;padding-top:6px;border-top:1px dashed #ddd'>"
            f"<b style='grid-column:1/-1;color:#555'>From Kintone</b>{body}</div>") if body else ""


# ---- flagging ---------------------------------------------------------------------------
def flag(j: "Jimmy", snap: Snapshot, car: Car, by: str, reason: str, source: str,
         inspection_id: int | None = None, photos: list[tuple[bytes, str]] | None = None,
         video_uid: str = "", tell: bool = True) -> tuple[int, bool]:
    """Put a car on the Arbitration list. Returns (id, new?). A car already open on the
    list gets the new reason added as a note instead of a second row. Photos and a video
    uploaded with the flag are kept with it."""
    reason = (reason or "").strip()[:2000]
    cur = for_car(j, car.id)
    if is_open(cur):
        add_note(j, cur["id"], by, f"Flagged again ({source}): {reason}")
        add_evidence(j, cur["id"], car, by, photos or [], video_uid)
        return cur["id"], False
    now = j.now()
    who = assignee(j, snap, car)
    with j.db.engine.begin() as c:
        aid = c.execute(insert(arbitrations).values(
            ts=now, car_id=car.id, flagged_by=by, source=source, inspection_id=inspection_id, reason=reason,
            status=TO_SUBMIT, notes="[]", assigned_to=who.name if who else "", updated=now,
            updated_by=by)).inserted_primary_key[0]
    j.db.log("arb_flagged", car_id=car.id, person=by, actor=by, arbitration=aid, reason=reason, source=source,
             inspection=inspection_id, assigned_to=who.name if who else "")
    got = add_evidence(j, aid, car, by, photos or [], video_uid)
    if tell:
        _tell(j, car, who, by, reason, got)
    return aid, True


def add_from_kintone(j: "Jimmy", snap: Snapshot, car: Car, by: str) -> bool:
    """Put a car whose Kintone Purchase ARB Requested is filled on the list, with its requested date as
    date submitted, its ARB notes as the reason, its Requested Adjustment as amount requested and Kevin's
    ARB notes as a note. No text: it was already requested. False when it was already on the list."""
    k = kintone_arb(car)
    return merge_kintone(j, snap, car, by, {
        "on": k["on"], "adjust": k["adjust"], "reason": k["notes"], "done": k["done"],
        "notes": [("Kevin ARB notes", k["followup"])]}, "Kintone ARB field") == "added"


OLD = "arbcar:"  # + car id "stock:<STOCK>": a car no longer in Kintone's open cars (sold), as the ARB report described it


def old_car(j: "Jimmy", car_id: str) -> dict | None:
    """Year/make/model/source/buyer saved for an arbitration on a car that isn't in Kintone's open cars."""
    v = j.db.get(OLD + car_id) if car_id else None
    try:
        return json.loads(v) if v else None
    except ValueError:
        return None


def car_facts(j: "Jimmy", snap: Snapshot, car_id: str) -> dict:
    c = snap.car(car_id)
    if c is not None:
        return {"stock": c.stock, "year": c.year, "make": c.make, "model": c.model, "source": c.source or "",
                "buyer": c.buyer or "", "live": True}
    return {**(old_car(j, car_id) or {"stock": car_id.removeprefix("stock:")}), "live": False}


def merge_kintone(j: "Jimmy", snap: Snapshot, car: Car | None, by: str, k: dict, source: str,
                  car_id: str = "") -> str:
    """Bring one car's Kintone Purchase ARB info onto the list without a text and without losing anything typed
    in Jimmy. k: on (requested date, ISO), adjust (amount or None), reason (ARB notes), done (completion date,
    ISO), notes [(label, text)], and for a completed claim optionally outcome (Received/Denied/Withdrawn) and
    received (amount). car None = a sold car kept by car_id ("stock:<STOCK>"). A car not on the list is added; a
    car already on it only gets blanks filled and notes it doesn't have yet; a closed one is never reopened or
    changed. Returns "added", "updated" or "same"."""
    reason = (k.get("reason") or "").strip()
    cid = car.id if car is not None else car_id
    r = for_car(j, cid)
    added = r is None
    if added:
        if car is not None:
            aid, _ = flag(j, snap, car, by, reason or "Purchase ARB requested in Kintone", source, tell=False)
        else:
            now = j.now()
            with j.db.engine.begin() as c:
                aid = c.execute(insert(arbitrations).values(
                    ts=now, car_id=cid, flagged_by=by, source=source, reason=reason or "Purchase ARB requested in Kintone",
                    status=TO_SUBMIT, notes="[]", assigned_to="", updated=now, updated_by=by)).inserted_primary_key[0]
            j.db.log("arb_flagged", car_id=cid, person=by, actor=by, arbitration=aid, reason=reason, source=source)
        r = get(j, aid)
    elif reason and reason != (r["reason"] or "").strip():
        k = {**k, "notes": [("ARB notes", reason)] + list(k.get("notes") or [])}
    have = {(n.get("text") or "").strip() for n in r["notes"]} | {(r["reason"] or "").strip()}
    have |= {t.split("(Kintone): ", 1)[1] for t in have if "(Kintone): " in t}
    lines: list[str] = []
    for label, text in k.get("notes") or []:
        text = (text or "").strip()
        if text and text not in have:  # the same text under two columns (or already a note): once
            have.add(text)
            lines.append(f"{label} (Kintone): {text}")
    done = k.get("done") or ""
    form = {f: "" if r[f] is None else str(r[f]) for f in ("submitted_on", "requested", "received", "received_on")}
    form.update(status=r["status"], assigned_to=r["assigned_to"] or "", reason=r["reason"] or "")
    if not form["submitted_on"] and k.get("on"):
        form["submitted_on"] = k["on"]
    if not form["requested"] and k.get("adjust") is not None:
        form["requested"] = str(k["adjust"])
    if done and r["status"] in OPEN:
        out = k.get("outcome") or RECEIVED
        if not form["received_on"]:
            form["received_on"] = done
        if out != RECEIVED:
            form["status"] = out
        elif k.get("received") is not None and not form["received"]:
            form["received"] = str(k["received"])
        why = f" ({k['why']})" if k.get("why") else ""
        lines.append(f"Purchase ARB completed in Kintone on {_d(done)}: {out}"
                     + (f" {_m(k['received'])}" if out == RECEIVED and k.get("received") is not None else "") + why)
    changed = update(j, r["id"], by, form) == "Saved."
    for x in lines:
        add_note(j, r["id"], by, x)
    return "added" if added else "updated" if changed or lines else "same"


def submitter(j: "Jimmy", snap: Snapshot, car: Car) -> Person | None:
    """With nobody on Arbitration: whoever bought the car (they know the seller and the auction); else the escalation owner."""
    p = snap.person(car.buyer) if car.buyer else None
    if p is None or p.kind != "team" or p.contact_status == "Inactive":
        p = snap.person(j.cfg.escalation_owner)
    return p


def _tell(j: "Jimmy", car: Car, p: Person | None, by: str, reason: str, got: str = "") -> None:
    from . import carpage
    from . import templates as T
    if p is None:
        return
    body = (f"{T.SIGN}: ARBITRATE {car.label}, flagged by {by}: {reason[:300]}. "
            + (f"{got[0].upper() + got[1:]} on the car page. " if got else "")
            + f"It's on the Arbitration list. Car page: {carpage.link(j.cfg, car)}")
    j._send(p, body, kind="arbitration", cars=[car])


# ---- photos and video (Marc, Dec 17) ------------------------------------------------------
def evidence_name(car: Car) -> str:
    """Cloudflare's name for the video, like the walkaround's, with Arbitration in it."""
    from .walkaround import video_name
    return video_name(car.vin, car.year, car.make, car.model).replace("Glenside Auto Sales", "Glenside Auto Sales - Arbitration", 1)


def video_start(j: "Jimmy", car: Car, by: str, size: int) -> dict:
    """The phone asks to send an arbitration video of `size` bytes straight to Cloudflare.
    Returns {url, uid} or {error}."""
    from . import walkaround as W
    if not W.enabled(j.cfg):
        return {"error": "Video upload isn't set up yet. Add photos instead."}
    if size <= 0 or size > W.MAX_BYTES:
        return {"error": "That video is too big (over 4 GB). Record a shorter one."}
    try:
        url, uid = W._client(j).start(size, evidence_name(car))
    except Exception as e:  # noqa: BLE001
        j.db.log("arb_video_upload_failed", car_id=car.id, person=by, error=repr(e)[:500])
        return {"error": "Cloudflare didn't take the video just now. Try again in a minute."}
    with j.db.engine.begin() as c:
        c.execute(insert(arb_videos).values(ts=j.now(), car_id=car.id, uid=uid, state="uploading", by=by))
    j.db.log("arb_video_upload_started", car_id=car.id, person=by, actor=by, uid=uid, bytes=size)
    return {"url": url, "uid": uid}


def photos_of(j: "Jimmy", r: dict) -> list[dict]:
    from . import speed
    if speed.active():  # drawing a page (the Arbitration list shows every row's photos): read them all once
        return [dict(p) for p in speed.memo("arb_photos", lambda: _by(
            j.db.photos(phase=PHASE), lambda p: (p["car_id"], p["step_id"]))).get((r["car_id"], f"arb{r['id']}"), ())]
    return [p for p in j.db.photos(car_id=r["car_id"]) if p["phase"] == PHASE and p["step_id"] == f"arb{r['id']}"]


def _by(items: list[dict], key: Any) -> dict:
    out: dict = {}
    for x in items:
        out.setdefault(key(x), []).append(x)
    return out


def videos_of(j: "Jimmy", r: dict) -> list[dict]:
    from . import speed
    if speed.active():
        return [dict(v) for v in speed.memo("arb_videos", lambda: _by(
            _videos(j), lambda v: v["arbitration_id"])).get(r["id"], ())]
    return _videos(j, r["id"])


def _videos(j: "Jimmy", rid: int | None = None) -> list[dict]:
    q = select(arb_videos).where(arb_videos.c.state == "attached").order_by(arb_videos.c.id)
    if rid is not None:
        q = q.where(arb_videos.c.arbitration_id == rid)
    with j.db.engine.begin() as c:
        return [_row(x) for x in c.execute(q)]


def _say(n: int, video: bool) -> str:
    bits = ([f"{n} photo{'s' if n != 1 else ''}"] if n else []) + (["a video"] if video else [])
    return " and ".join(bits)


def add_evidence(j: "Jimmy", aid: int, car: Car, by: str, photos: list[tuple[bytes, str]],
                 video_uid: str = "") -> str:
    """Keep photos (already made JPEG and sized by imagefix) and an uploaded video with an
    arbitration. Returns what was added, like "3 photos and a video", or ''."""
    from . import photos as P
    r = get(j, aid)
    if r is None:
        return ""
    n0, n = len(photos_of(j, r)), 0
    for blob, ctype in photos[:MAX_PHOTOS]:
        if not blob:
            continue
        n += 1
        key = P.key_for(car.stock or car.id, "Arbitration", f"arb{aid}", PHASE, n0 + n, ctype)
        j.photo_store.put(key, blob, ctype)
        j.db.add_photo(car_id=car.id, step_id=f"arb{aid}", phase=PHASE, storage_key=key, content_type=ctype,
                       size=len(blob), from_person=by)
    video = False
    uid = (video_uid or "").strip()
    if uid:
        q = select(arb_videos).where(arb_videos.c.car_id == car.id, arb_videos.c.uid == uid)
        with j.db.engine.begin() as c:
            row = next((_row(x) for x in c.execute(q)), None)
        if row is None:  # not an upload this car started
            j.db.log("arb_video_unknown", car_id=car.id, person=by, uid=uid[:64], arbitration=aid)
        elif row["state"] == "uploading":
            from . import walkaround as W
            thumb, host = "", ""
            try:
                d = W._client(j).details(uid)
                thumb = d.get("thumbnail") or ""
                m = re.match(r"^(https://[^/]+)/", d.get("preview") or "")
                host = m.group(1) if m else ""
            except Exception as e:  # noqa: BLE001  (still processing: the player works without these)
                j.db.log("arb_video_details_failed", car_id=car.id, uid=uid, error=repr(e)[:300])
            with j.db.engine.begin() as c:
                c.execute(arb_videos.update().where(arb_videos.c.id == row["id"]).values(
                    arbitration_id=aid, state="attached", thumb=thumb, host=host, by=by))
            video = True
    if n or video:
        with j.db.engine.begin() as c:
            c.execute(arbitrations.update().where(arbitrations.c.id == aid).values(updated=j.now(), updated_by=by))
        j.db.log("arb_evidence", car_id=car.id, person=by, actor=by, arbitration=aid, photos=n,
                 video=uid if video else "")
    return _say(n, video)


def watch_link(v: dict) -> str:
    """A link to the video anyone can open (the uid can't be guessed): for the auction."""
    return f"{v['host']}/{v['uid']}/watch" if v.get("host") else f"https://watch.videodelivery.net/{v['uid']}"


def cleanup(j: "Jimmy") -> int:
    """Nightly: delete video uploads that were started but never saved with a flag (after 2 days).
    Saved arbitration videos are evidence and are kept."""
    from datetime import timedelta
    from . import walkaround as W
    if not W.enabled(j.cfg):
        return 0
    now, n = j.now(), 0
    with j.db.engine.begin() as c:
        old = [_row(x) for x in c.execute(select(arb_videos).where(arb_videos.c.state == "uploading"))]
    for v in old:
        ts = v["ts"] if v["ts"].tzinfo else v["ts"].replace(tzinfo=now.tzinfo)
        if ts > now - timedelta(days=2):
            continue
        try:
            W._client(j).delete(v["uid"])
        except Exception as e:  # noqa: BLE001
            j.db.log("arb_video_delete_failed", car_id=v["car_id"], uid=v["uid"], error=repr(e)[:300])
            continue
        with j.db.engine.begin() as c:
            c.execute(arb_videos.update().where(arb_videos.c.id == v["id"]).values(state="deleted"))
        n += 1
    return n


def evidence_html(j: "Jimmy", r: dict, base: str, me: str = "") -> str:
    """Photos and videos kept with an arbitration. base = the car page path the photo routes hang off."""
    from . import walkaround as W
    ps, vs = photos_of(j, r), videos_of(j, r)
    if not ps and not vs:
        return ""
    q = f"?me={escape(me, quote=True)}" if me else ""
    h = ["<div class=arbev-show>"]
    if ps:
        h.append(f"<div class=arbpics>" + "".join(
            f"<a href='{base}/arbphoto/{p['id']}{q}' target=_blank rel=noopener><img loading=lazy "
            f"src='{base}/arbphoto/{p['id']}{q}' alt='Arbitration photo'></a>" for p in ps) + "</div>"
            f"<p style='margin:4px 0;font-size:13px'>{len(ps)} photo{'s' if len(ps) != 1 else ''} · "
            f"<a href='{base}/arbphotos/{r['id']}.zip{q}'>Download all photos (.zip)</a> to send to the auction</p>")
    for v in vs:
        h.append("<div class=arbpl>" + W.player({"source": "cloudflare", "ref": v["uid"], "host": v.get("host") or "",
                                                 "thumb": v.get("thumb") or ""}) + "</div>"
                 + f"<p style='margin:4px 0;font-size:13px'>Video by {escape(v['by'] or '?')} · "
                   f"<a href='{escape(watch_link(v), quote=True)}' target=_blank rel=noopener>Video link for the auction</a>"
                   "</p>")
    h.append("</div>")
    return "".join(h)


def upload_box(j: "Jimmy", start_url: str, note: str = "") -> str:
    """Photo box + record-or-pick video button (straight to Cloudflare), for any arbitration form.
    The form must be multipart. Needs EV_ASSETS once on the page."""
    from . import walkaround as W
    vid = (f"<label class='arbvb'>🎥 Record or pick a video<input type=file accept='video/*' class=arbvf "
           "style='display:none'></label>"
           "<div class=arbvp style='display:none'><div class=arbbar><span></span></div><div class='arbvt'></div></div>"
           if W.enabled(j.cfg) else "")
    return (f"<div class=arbev data-start='{escape(start_url, quote=True)}'>"
            f"<label class=lb>Photos{' and video' if vid else ''} (optional, as many as you need)</label>"
            f"<input type=file name={PHOTO_FIELD} accept='image/*' multiple>{vid}"
            f"<input type=hidden name={VIDEO_FIELD} class=arbvu>"
            f"<div class=note>{escape(note) if note else 'Show the damage or the problem. Photos stay sharp (2048 px) for the auction.'}"
            "</div></div>")


EV_CSS = (".arbev{margin:8px 0}.arbev .lb,.arbf .lb{display:block;font-size:13px;color:#555;margin:6px 0 2px;"
          "font-weight:600}.arbev .note{font-size:12px;color:#666}.arbev input[type=file]{display:block;margin:4px 0;font-size:14px}"
          ".arbvb{display:block;text-align:center;font-size:15px;padding:10px;border-radius:8px;cursor:pointer;margin:6px 0;"
          "background:#fff;border:1px solid #c62828;color:#c62828;font-weight:600}.arbev.done .arbvb{background:#2e7d32;"
          "border-color:#2e7d32;color:#fff}.arbbar{height:10px;background:#e5e7eb;border-radius:5px;overflow:hidden;margin:6px 0 4px}"
          ".arbbar span{display:block;height:100%;width:0;background:#2e7d32;transition:width .3s}.arbvt{font-size:12px;color:#555}"
          ".arbpics{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}.arbpics img{width:120px;height:90px;object-fit:cover;"
          "border-radius:6px;border:1px solid #ddd}.arbpl{max-width:480px;margin-top:8px}.arbvb{max-width:480px}"
          ".arbev-show .pl{position:relative;padding-top:56.25%;background:#000;border-radius:8px;overflow:hidden}"
          ".arbev-show .pl iframe{position:absolute;inset:0;width:100%;height:100%;border:0}")

# One small tus client for every .arbev box on the page (same as the walkaround's): 8 MB pieces
# straight to Cloudflare, picking up where it stopped when the signal drops.
EV_JS = """<script>(function(){if(window.__arbev)return;window.__arbev=1;var CH=8*1024*1024;
function mb(n){return (n/1048576).toFixed(0)+' MB'}
document.addEventListener('change',function(e){var f=e.target;if(!f||!f.classList||!f.classList.contains('arbvf'))return;
var file=f.files&&f.files[0];if(!file)return;var box=f.closest('.arbev'),form=f.closest('form'),
bar=box.querySelector('.arbbar span'),txt=box.querySelector('.arbvt'),uid=box.querySelector('.arbvu'),btn=box.querySelector('.arbvb'),
subs=form?form.querySelectorAll('button,input[type=submit]'):[];
function say(t){box.querySelector('.arbvp').style.display='block';txt.textContent=t}
function lock(on){subs.forEach(function(b){b.disabled=on})}
uid.value='';box.classList.remove('done');lock(true);say('Starting upload...');bar.style.width='0';
var me=(form&&form.querySelector('input[name=me]')||{}).value||'',car=(form&&(form.querySelector('[name=car_id]')||form.querySelector('[name=car]'))||{}).value||'';
fetch(box.dataset.start,{method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',
body:JSON.stringify({me:me,car:car,size:file.size,name:file.name})}).then(function(r){return r.json()}).then(function(s){
if(s.error){say(s.error);lock(false);return}send(s.url,s.uid,0,0)}).catch(function(){
say('Could not start the upload. Check the signal and pick the video again.');lock(false)});
function send(url,id,off,tries){if(off>=file.size){uid.value=id;box.classList.add('done');
btn.firstChild.textContent='\u2713 Video uploaded (tap to replace) ';bar.style.width='100%';
say('Uploaded '+mb(file.size)+'. Save to keep it with the arbitration.');lock(false);return}
var end=Math.min(off+CH,file.size),x=new XMLHttpRequest();x.open('PATCH',url);
x.setRequestHeader('Tus-Resumable','1.0.0');x.setRequestHeader('Upload-Offset',String(off));
x.setRequestHeader('Content-Type','application/offset+octet-stream');
x.upload.onprogress=function(e){var d=off+e.loaded;bar.style.width=(100*d/file.size).toFixed(1)+'%';
say('Uploading '+mb(d)+' of '+mb(file.size)+'... keep this page open')};
x.onload=function(){if(x.status>=200&&x.status<300){send(url,id,parseInt(x.getResponseHeader('Upload-Offset')||end,10),0)}else retry()};
x.onerror=retry;x.send(file.slice(off,end));
function retry(){if(tries>40){say('The upload stopped. Pick the video again to restart it.');lock(false);return}
say('Signal dropped. Trying again...');setTimeout(function(){var h=new XMLHttpRequest();h.open('HEAD',url);
h.setRequestHeader('Tus-Resumable','1.0.0');h.onload=function(){var n=parseInt(h.getResponseHeader('Upload-Offset'),10);
send(url,id,isNaN(n)?off:n,tries+1)};h.onerror=function(){send(url,id,off,tries+1)};h.send()},Math.min(15000,1000*(tries+1)))}}
},true)})();</script>"""
EV_ASSETS = f"<style>{EV_CSS}</style>{EV_JS}"


def can_flag(j: "Jimmy", p: Any) -> bool:
    """Flag from the car page: owners, managers and whoever has the Arbitration duty."""
    return can_edit(p) or handles(j, p)


def can_add(p: Any) -> bool:
    """Add photos or video to a car already on the list: anyone on the team (never vendors)."""
    return p is not None and getattr(p, "kind", "") == "team" and getattr(p, "contact_status", "") != "Inactive"


def car_post(j: "Jimmy", snap: Snapshot, car: Car, p: Any, form: dict[str, str],
             files: dict[str, list[tuple[bytes, str]]]) -> str:
    """The Arbitration card's forms on the car page: flag it, or add photos/video and a note."""
    pics, uid = files.get(PHOTO_FIELD, []), form.get(VIDEO_FIELD, "")
    if form.get("action") == "arb_flag":
        if not can_flag(j, p):
            return "Only owners, managers and whoever handles arbitration can flag a car here."
        if not form.get("reason", "").strip():
            return "Say why we're arbitrating it."
        aid, new = flag(j, snap, car, p.name, form["reason"], "car page", photos=pics, video_uid=uid)
        who = (get(j, aid) or {}).get("assigned_to") or "whoever handles arbitration"
        return f"On the Arbitration list; {who} was texted." if new else \
            "It was already on the list; your reason was added as a note."
    if not can_add(p):
        return "Only the team can add to an arbitration."
    r = for_car(j, car.id)
    if r is None:
        return "This car isn't on the Arbitration list."
    got = add_evidence(j, r["id"], car, p.name, pics, uid)
    if form.get("note", "").strip():
        add_note(j, r["id"], p.name, form["note"])
    if not got and not form.get("note", "").strip():
        return "Pick photos or a video first."
    return f"Added {got}." if got else "Note added."


def photo_bytes(j: "Jimmy", car: Car, pid: int) -> tuple[bytes, str] | None:
    row = next((x for x in j.db.photos(car_id=car.id) if x["id"] == pid and x["phase"] == PHASE), None)
    return (j.photo_store.get(row["storage_key"]), row["content_type"]) if row else None


def zip_bytes(j: "Jimmy", car: Car, aid: int) -> bytes | None:
    """All of an arbitration's photos in one .zip, named for the stock number, to attach for the auction."""
    import io
    import zipfile
    r = get(j, aid)
    if r is None or r["car_id"] != car.id:
        return None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:  # JPEGs don't shrink further
        for i, p in enumerate(photos_of(j, r), 1):
            ext = "png" if p["content_type"] == "image/png" else "jpg"
            z.writestr(f"{car.stock or car.id}-arbitration-{i:02d}.{ext}", j.photo_store.get(p["storage_key"]))
    j.db.log("arb_photos_downloaded", car_id=car.id, arbitration=aid)
    return buf.getvalue()


# ---- editing ----------------------------------------------------------------------------
def _date(s: str) -> str:
    s = (s or "").strip()
    try:
        return date.fromisoformat(s).isoformat() if s else ""
    except ValueError:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$", s)
        if not m:
            raise
        y = int(m.group(3))
        return date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2))).isoformat()


def _money(s: str) -> float | None:
    s = (s or "").replace("$", "").replace(",", "").strip()
    return round(float(s), 2) if s else None


def add_note(j: "Jimmy", aid: int, by: str, text: str) -> None:
    r = get(j, aid)
    if r is None or not text.strip():
        return
    notes = r["notes"] + [{"on": j.now().isoformat(), "by": by, "text": text.strip()[:2000]}]
    with j.db.engine.begin() as c:
        c.execute(arbitrations.update().where(arbitrations.c.id == aid).values(
            notes=json.dumps(notes), updated=j.now(), updated_by=by))
    j.db.log("arb_note", car_id=r["car_id"], person=by, actor=by, arbitration=aid, text=text.strip()[:2000])


def update(j: "Jimmy", aid: int, by: str, form: dict[str, str]) -> str:
    """Save the list's edit row. Returns a message to show."""
    r = get(j, aid)
    if r is None:
        return "That arbitration isn't on the list."
    try:
        sub, rec_on = _date(form.get("submitted_on", "")), _date(form.get("received_on", ""))
    except ValueError:
        return "Not saved: dates must look like 12/15/2026."
    try:
        req, rec = _money(form.get("requested", "")), _money(form.get("received", ""))
    except ValueError:
        return "Not saved: amounts must be numbers, like 1,500."
    status = form.get("status", "") if form.get("status", "") in STATUSES else r["status"]
    assigned = form.get("assigned_to", r["assigned_to"] or "").strip()[:200]
    # dates move the status along unless someone picked a closing status by hand
    if status == r["status"] and status in OPEN:
        if rec_on or rec:
            status = RECEIVED
        elif sub:
            status = SUBMITTED
    reason = form.get("reason", r["reason"] or "").strip()[:2000] or r["reason"]
    new = {"submitted_on": sub, "requested": req, "received": rec, "received_on": rec_on, "status": status,
           "reason": reason, "assigned_to": assigned}
    changed = {k: (r[k], v) for k, v in new.items() if (r[k] or None) != (v or None)}
    if changed:
        with j.db.engine.begin() as c:
            c.execute(arbitrations.update().where(arbitrations.c.id == aid).values(
                **new, updated=j.now(), updated_by=by))
        j.db.log("arb_updated", car_id=r["car_id"], person=by, actor=by, arbitration=aid,
                 changes={k: {"old": o, "new": n} for k, (o, n) in changed.items()})
    if form.get("note", "").strip():
        add_note(j, aid, by, form["note"])
    return "Saved." if changed or form.get("note", "").strip() else "Nothing changed."


def find_car(snap: Snapshot, key: str) -> Car | None:
    """Stock number, VIN or the last 6+ of the VIN."""
    k = (key or "").strip().upper()
    if not k:
        return None
    hit = next((c for c in snap.cars if k in (c.stock.strip().upper(), c.vin.strip().upper())), None)
    if hit is None and len(k) >= 6:
        hits = [c for c in snap.cars if c.vin.upper().endswith(k)]
        hit = hits[0] if len(hits) == 1 else None
    return hit


def act(j: "Jimmy", snap: Snapshot, u: Any, form: dict[str, str],
        files: dict[str, list[tuple[bytes, str]]] | None = None) -> str:
    """POST from the dashboard list (photos and a video can come with a flag or a save)."""
    files = files or {}
    pics, uid = files.get(PHOTO_FIELD, []), form.get(VIDEO_FIELD, "")
    if not (can_edit(u) or handles(j, u)):
        return "Only owners, managers and people with the Purchase ARB role can change the list."
    what = form.get("action", "")
    if what == "flag":
        car = find_car(snap, form.get("car", ""))
        if car is None:
            return "No car with that stock number or VIN."
        if not form.get("reason", "").strip():
            return "Say why we're arbitrating it."
        _aid, new = flag(j, snap, car, u.name, form["reason"], "arbitration list", photos=pics, video_uid=uid)
        return f"{car.stock} is on the list." if new else f"{car.stock} was already on the list; the reason was added as a note."
    if what == "kintone":
        car = snap.car(form.get("car_id", ""))
        if car is None:
            return "That car isn't in Kintone any more."
        add_from_kintone(j, snap, car, u.name)
        return f"{car.stock} added from Kintone."
    if what == "kintone_all":
        n = sum(add_from_kintone(j, snap, c, u.name) for c in kintone_pending(j, snap))
        return f"Added {n} cars from Kintone."
    if what in ("kintone_ignore", "kintone_unignore"):
        car = snap.car(form.get("car_id", ""))
        cid = form.get("car_id", "")
        if not cid:
            return "Nothing changed."
        label = car.stock if car else cid
        if what == "kintone_ignore":
            j.db.put(IGNORE + cid, json.dumps({"by": u.name, "on": j.now().isoformat()}))
            j.db.log("arb_kintone_ignored", car_id=cid, person=u.name, actor=u.name)
            return f"{label}: Kintone's ARB request ignored. It won't be suggested again (Undo under Ignored)."
        j.db.put(IGNORE + cid, "")
        j.db.log("arb_kintone_unignored", car_id=cid, person=u.name, actor=u.name)
        return f"{label} is back on the Kintone ARB list."
    if what == "save" and str(form.get("id", "")).isdigit():
        msg = update(j, int(form["id"]), u.name, form)
        r = get(j, int(form["id"]))
        car = snap.car(r["car_id"]) if r else None
        got = add_evidence(j, r["id"], car, u.name, pics, uid) if car is not None else ""
        if got:
            msg = f"Saved, with {got}." if msg != "Nothing changed." else f"Added {got}."
        return msg
    return "Nothing changed."


# ---- check-in form box -------------------------------------------------------------------
FORM_HTML = ("<div class=arbbox style='border-top:1px solid #eee;padding:10px 0'>"
             "<label class=lb style='font-size:16px;color:#222'><input type=checkbox name=arb value=1 style='width:auto'> "
             "<b>Arbitrate this car</b></label>"
             "<div class=note>Tick it when the car isn't what we thought we were buying (frame or flood damage, "
             "engine or transmission, miles, title, options or announcements that were wrong).</div>"
             "<div class=arbwhy style='display:none'><label class=lb>Why are we arbitrating it? (required)</label>"
             "<textarea name=arb_reason rows=2 placeholder='What is different from what we bought (type or tap the mic)'>"
             "</textarea><div class=note>It goes on the Arbitration list and whoever handles arbitration gets a text.</div>"
             "{UPLOAD}</div></div>")


def form_box(j: "Jimmy", car_base: str) -> str:
    """The check-in inspection's "Arbitrate this car" box, with photos and video (Dec 17).
    car_base = the car page path (/car/<code>/<vin> or /dashboard/car/...)."""
    return FORM_HTML.replace("{UPLOAD}", upload_box(j, f"{car_base}/arb/video/start")) + EV_ASSETS


# ---- page parts ----------------------------------------------------------------------------
def _m(x: float | None) -> str:
    return "" if x is None else f"${x:,.0f}" if float(x).is_integer() else f"${x:,.2f}"


def _d(s: str) -> str:
    return fmt_date(date.fromisoformat(s)) if s else ""


def _notes_html(j: "Jimmy", r: dict) -> str:
    if not r["notes"]:
        return ""
    items = []
    for n in reversed(r["notes"]):
        try:
            on = fmt_date(local(j.cfg, n["on"]).date()) if n.get("on") else ""
        except Exception:  # noqa: BLE001
            on = str(n.get("on", ""))[:10]
        items.append(f"<li><span class=muted>{escape(on)} {escape(n.get('by', ''))}:</span> {escape(n.get('text', ''))}</li>")
    return f"<ul class=arbn>{''.join(items)}</ul>"


def _badge(status: str) -> str:
    return f"<span class='tag {TAG.get(status, '')}'>{escape(status)}</span>"


def car_section(j: "Jimmy", car: Car, viewer: Any, base: str = "", me: str = "") -> str:
    """Arbitration card on the car page: team only, never vendors. With photos and video,
    a form to add more, and (owners, managers, Arbitration duty) a form to flag the car."""
    from . import purchase
    if not purchase.visible(viewer):
        return ""
    rs = rows(j, car.id)
    hid = f"<input type=hidden name=me value='{escape(me, quote=True)}'>" if me else ""
    post = f"{base}/arb"
    kk = kintone_kv(car)
    if not rs:
        if kk and kintone_says_yes(car) and car.id not in ignored(j):
            # Kintone says ARB requested, not on Jimmy's list yet: show its ARB fields (Marc, Dec 17)
            more = ("<p style='margin:8px 0 0'><a href='/dashboard/arbitration'>Add it on the Arbitration list</a></p>"
                    if can_edit(viewer) else "")
            return (f"<h2 id=arbitration>Arbitration</h2><div class=card style='border-left:4px solid #c62828'>"
                    f"<div class=t>Purchase ARB requested in Kintone</div>{kk}{more}</div>")
        if not (base and can_flag(j, viewer)) or car.status not in (IN_STOCK, PENDING):
            return ""
        return (f"<details id=arbitration style='margin:12px 0'><summary class=muted style='cursor:pointer'>"
                "Flag this car for arbitration</summary><div class=card style='border-left:4px solid #c62828'>"
                f"<form class=arbf method=post action='{escape(post, quote=True)}' enctype='multipart/form-data'>{hid}"
                "<input type=hidden name=action value=arb_flag><label class=lb>Why are we arbitrating it? (required)</label>"
                "<textarea name=reason rows=2 required style='width:100%;box-sizing:border-box' "
                "placeholder='What is different from what we bought'></textarea>"
                + upload_box(j, f"{base}/arb/video/start") + "<button>Put it on the Arbitration list</button></form>"
                + EV_ASSETS + "</div></details>")
    r = rs[-1]
    flagged = local(j.cfg, r["ts"]).date() if r["ts"] else None
    kv = [("Status", _badge(r["status"])), ("Why", escape(r["reason"] or "")),
          ("Assigned to", escape(r["assigned_to"] or "")),
          ("Flagged", f"{fmt_date(flagged) if flagged else ''} by {escape(r['flagged_by'] or '?')} ({escape(r['source'] or '')})"),
          ("Submitted", _d(r["submitted_on"])), ("Amount requested", _m(r["requested"])),
          ("Amount received", _m(r["received"])), ("Received", _d(r["received_on"]))]
    body = "".join(f"<b>{k}</b><span>{v}</span>" for k, v in kv if v)
    link = ("<p style='margin:8px 0 0'><a href='/dashboard/arbitration#a{}'>Update it on the Arbitration list</a></p>"
            .format(r["id"]) if can_edit(viewer) else "")
    older = f"<p class=muted>Arbitrated {len(rs) - 1} time(s) before.</p>" if len(rs) > 1 else ""
    ev = evidence_html(j, r, base, me) if base else ""
    add = ""
    if base and can_add(viewer):
        add = ("<details style='margin-top:8px'><summary style='cursor:pointer;color:#c62828;font-weight:600'>"
               "Add photos, video or a note</summary>"
               f"<form class=arbf method=post action='{escape(post, quote=True)}' enctype='multipart/form-data'>{hid}"
               "<input type=hidden name=action value=arb_add>" + upload_box(j, f"{base}/arb/video/start")
               + "<label class=lb>Note (optional)</label><textarea name=note rows=2 style='width:100%;box-sizing:border-box' "
               "placeholder='Called the auction, sent photos ...'></textarea><button>Save</button></form></details>"
               + EV_ASSETS)
    elif ev:
        add = f"<style>{EV_CSS}</style>"
    return (f"<h2 id=arbitration>Arbitration</h2><div class=card style='border-left:4px solid #c62828'>"
            f"<div class=kv>{body}</div>{kk}{ev}{_notes_html(j, r)}{older}{add}{link}</div>")


def tasks(j: "Jimmy", snap: Snapshot, p: Person) -> list:
    """On the assignee's list: "Submit arbitration" until a date submitted is in, then
    "Follow up arbitration" when nothing is received FOLLOW_UP_DAYS after submitting."""
    from . import carpage, todo
    out = []
    today = j.today()
    for r in rows(j):
        if r["status"] not in OPEN:
            continue
        car = snap.car(r["car_id"])
        if car is None:
            continue
        who = assignee(j, snap, car, r)
        if who is None or who.name != p.name:
            continue
        flagged = local(j.cfg, r["ts"]).date() if r["ts"] else None
        if r["status"] == TO_SUBMIT:
            group = "Submit arbitration"
            detail = (f"Flagged {fmt_date(flagged) if flagged else ''} by {r['flagged_by']}: {(r['reason'] or '').rstrip('. ')}. "
                      f"Bought from {car.source or '?'}{' by ' + car.buyer if car.buyer else ''}. Submit it, then "
                      "enter the date and amount requested on the Arbitration list.")
        else:
            sub = date.fromisoformat(r["submitted_on"]) if r["submitted_on"] else None
            if sub is None or (today - sub).days < FOLLOW_UP_DAYS or r["received"] is not None:
                continue
            group = "Follow up arbitration"
            detail = (f"Submitted {fmt_date(sub)}{', asked ' + _m(r['requested']) if r['requested'] is not None else ''}"
                      f", nothing received yet. Why: {(r['reason'] or '').rstrip('. ')}. Follow up, then add a note or the amount received.")
        href = "/dashboard/arbitration#a{}".format(r["id"]) if can_edit(p) else \
            f"{carpage.path(j.cfg, car)}?me={todo.code(j.cfg, p.name, j.db)}#arbitration"
        out.append(todo.Task(f"arb:{r['id']}", group, car.label, detail,
                             [("open", "Open the Arbitration list" if can_edit(p) else "Open the car")], href=href,
                             urgent=r["status"] == TO_SUBMIT))
    return out


CSS = (".arb td,.arb th{padding:7px 8px;border-bottom:1px solid #eee;vertical-align:top;font-size:14px}"
       ".arb th{text-align:left;font-size:13px;color:#555}.arb .num{text-align:right;white-space:nowrap}"
       ".arb input,.arb select,.arb textarea{font:inherit;padding:6px;border:1px solid #ccc;border-radius:6px;box-sizing:border-box}"
       ".arb .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:8px 0}"
       ".arb .grid label{font-size:12px;color:#555;font-weight:600;display:block}.arb .grid input,.arb .grid select{width:100%}"
       ".arbn{margin:6px 0 0;padding-left:18px;font-size:13px}.arb details{border-top:1px solid #eee;padding:8px 0}"
       ".arb summary{cursor:pointer;list-style:none}.arb summary::-webkit-details-marker{display:none}"
       ".arb .tot{display:flex;gap:18px;flex-wrap:wrap}.arb .tot b{font-size:22px;display:block}"
       ".arb .tot div{font-size:13px;color:#555;max-width:150px}.arb .tot b{color:#222}"
       ".arb .rng{display:inline-block;padding:4px 10px;border:1px solid #ccd;border-radius:14px;margin-left:4px;"
       "font-size:13px;text-decoration:none;color:#333}.arb .rng.on{background:#2b2f36;color:#fff;border-color:#2b2f36}"
       ".arb table.stat{border-collapse:collapse;margin-top:8px;width:100%}.arb .num{text-align:right}")


def totals(j: "Jimmy") -> dict[str, float]:
    rs = rows(j)
    return {"open": len([r for r in rs if r["status"] in OPEN]),
            "to_submit": len([r for r in rs if r["status"] == TO_SUBMIT]),
            "requested_open": sum(r["requested"] or 0 for r in rs if r["status"] in OPEN),
            "received": sum(r["received"] or 0 for r in rs),
            "requested_closed": sum(r["requested"] or 0 for r in rs if r["status"] == RECEIVED)}


def _closed_on(j: "Jimmy", r: dict) -> date | None:
    if r["status"] in OPEN:
        return None
    if r["received_on"]:
        return date.fromisoformat(r["received_on"])
    return local(j.cfg, r["updated"]).date() if r["updated"] else None


def _started(j: "Jimmy", r: dict) -> date | None:
    if r["submitted_on"]:
        return date.fromisoformat(r["submitted_on"])
    return local(j.cfg, r["ts"]).date() if r["ts"] else None


def stats(j: "Jimmy", snap: Snapshot, days: int | None = None) -> dict:
    """Purchase ARB numbers (Marc, Dec 21: "a way to track the stats and financial impact"). days = only
    arbitrations started (submitted, else flagged) in the last N days; None = all time.
    Win rate = Received / (Received + Denied); Withdrawn isn't a loss. Recovery = $ received / $ requested
    on closed ones that had an amount requested. Days open = submitted (else flagged) to received (else
    closed), or to today while open."""
    today = j.today()
    rs = [r for r in rows(j) if days is None or ((_started(j, r) or today) >= today.fromordinal(today.toordinal() - days))]
    def calc(rs: list[dict]) -> dict:
        won = [r for r in rs if r["status"] == RECEIVED]
        lost = [r for r in rs if r["status"] == DENIED]
        closed = [r for r in rs if r["status"] not in OPEN]
        asked = [r for r in closed if r["requested"]]
        spans = [max(0, ((_closed_on(j, r) or today) - s).days) for r in rs if (s := _started(j, r))]
        open_spans = [max(0, (today - s).days) for r in rs if r["status"] in OPEN and (s := _started(j, r))]
        return {
            "cars": len(rs), "open": sum(r["status"] in OPEN for r in rs), "won": len(won), "denied": len(lost),
            "withdrawn": sum(r["status"] == WITHDRAWN for r in rs),
            "requested": sum(r["requested"] or 0 for r in rs),
            "requested_open": sum(r["requested"] or 0 for r in rs if r["status"] in OPEN),
            "received": sum(r["received"] or 0 for r in rs),
            "win_rate": len(won) / (len(won) + len(lost)) if won or lost else None,
            "recovery": (sum(r["received"] or 0 for r in asked) / sum(r["requested"] for r in asked)) if asked else None,
            "avg_days": sum(spans) / len(spans) if spans else None,
            "oldest_open": max(open_spans) if open_spans else None,
        }

    by_src: dict[str, list[dict]] = {}
    by_buyer: dict[str, list[dict]] = {}
    for r in rs:
        f = car_facts(j, snap, r["car_id"])
        by_src.setdefault(f.get("source") or "Unknown", []).append(r)
        by_buyer.setdefault(f.get("buyer") or "Unknown", []).append(r)
    order = lambda d: sorted(((k, calc(v)) for k, v in d.items()), key=lambda x: (-x[1]["cars"], x[0]))  # noqa: E731
    return {"all": calc(rs), "by_source": order(by_src), "by_buyer": order(by_buyer), "days": days}


def _days(x: float | None) -> str:
    return "–" if x is None else f"{x:.0f}"


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{x * 100:.0f}%"


def stats_html(j: "Jimmy", snap: Snapshot, days: int | None) -> str:
    st = stats(j, snap, days)
    a = st["all"]
    tile = lambda v, lbl, color="": f"<div><b{f' style=color:{color}' if color else ''}>{v}</b>{lbl}</div>"  # noqa: E731
    tiles = (tile(a["open"], "open") + tile(_m(a["requested_open"]), "requested, still open")
             + tile(_m(a["received"]), "received", "#2e7d32")
             + tile(_pct(a["win_rate"]), f"win rate ({a['won']} won, {a['denied']} denied)")
             + tile(_pct(a["recovery"]), "of $ requested recovered")
             + tile(_days(a["avg_days"]), "avg days open")
             + tile("–" if a["oldest_open"] is None else a["oldest_open"], "days, oldest open", "#c62828"
                    if (a["oldest_open"] or 0) > 14 else ""))
    rng = "".join(f"<a href='/dashboard/arbitration{q}' class='rng{' on' if d == days else ''}'>{t}</a>"
                  for d, q, t in ((90, "?range=90", "Last 90 days"), (None, "?range=all", "All time")))

    def table(title: str, items: list) -> str:
        if not items:
            return ""
        trs = "".join(f"<tr><td>{escape(k)}</td><td class=num>{v['cars']}</td><td class=num>{v['open']}</td>"
                      f"<td class=num>{_m(v['requested'])}</td><td class=num>{_m(v['received'])}</td>"
                      f"<td class=num>{_pct(v['win_rate'])}</td><td class=num>"
                      f"{_days(v['avg_days'])}</td></tr>"
                      for k, v in items)
        return (f"<div style='overflow-x:auto'><table class='stat'><tr><th>{title}</th><th class=num>Cars</th>"
                f"<th class=num>Open</th><th class=num>Requested</th><th class=num>Received</th>"
                f"<th class=num>Win rate</th><th class=num>Avg days</th></tr>{trs}</table></div>")
    return (f"<div class=card><div style='display:flex;justify-content:space-between;align-items:center;gap:8px;"
            f"flex-wrap:wrap'><h3 style='margin:0'>Stats and dollar impact</h3><div>{rng}</div></div>"
            f"<div class=tot style='margin-top:10px'>{tiles}</div>"
            f"<details style='margin-top:10px'><summary>By auction and by buyer</summary>"
            f"{table('Auction / seller', st['by_source'])}{table('Buyer', st['by_buyer'])}</details>"
            "<p class=muted style='margin:8px 0 0;font-size:13px'>Win rate counts Received against Denied (Withdrawn "
            "isn't a loss). Recovered = $ received ÷ $ requested on closed ones with an amount. Days open run from the "
            "date submitted (else flagged) to the date received (else closed), or to today.</p></div>")


def render(j: "Jimmy", snap: Snapshot, flash: str = "", days: int | None = 90) -> str:
    from . import carpage
    from .dashboard import page
    rs = rows(j)
    cars = {c.id: c for c in snap.cars}

    def carcell(r: dict) -> str:
        c = cars.get(r["car_id"])
        if c is None:
            f = car_facts(j, snap, r["car_id"])
            return (f"<b>{escape(f.get('stock') or r['car_id'])}</b> <small>{escape(' '.join(x for x in (f.get('year'), f.get('make'), f.get('model')) if x))}"
                    f"<br>{escape(f.get('source') or '')}{' · bought by ' + escape(f['buyer']) if f.get('buyer') else ''}"
                    " · <i>sold (not in Kintone's open cars)</i></small>")
        return (f"<a href='{escape(carpage.path(j.cfg, c))}#arbitration'><b>{escape(c.stock or c.vin[-6:])}</b></a> "
                f"<small>{escape(f'{c.year} {c.make} {c.model}')}<br>{escape(c.source or '')}"
                f"{' · bought by ' + escape(c.buyer) if c.buyer else ''}</small>")

    from . import arbmail

    def item(r: dict) -> str:
        flagged = local(j.cfg, r["ts"]).date() if r["ts"] else None
        opts = "".join(f"<option{' selected' if s == r['status'] else ''}>{s}</option>" for s in STATUSES)
        summary = (f"<summary><div style='display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap'>"
                   f"<div>{carcell(r)}<div style='margin-top:4px'>{escape(r['reason'] or '')}</div></div>"
                   f"<div style='text-align:right'>{_badge(r['status'])}{arbmail.tag(j, 'purchase', r['id'])}<br><small>Flagged "
                   f"{fmt_date(flagged) if flagged else ''} by {escape(r['flagged_by'] or '?')}</small>"
                   + (f"<br><small>Assigned to <b>{escape(r['assigned_to'])}</b></small>" if r["assigned_to"] else "")
                   + (f"<br><small>📷 {_say(len(photos_of(j, r)), bool(videos_of(j, r)))}</small>"
                      if photos_of(j, r) or videos_of(j, r) else "")
                   + (f"<br><small>Submitted {_d(r['submitted_on'])}</small>" if r["submitted_on"] else "")
                   + (f"<br><small>Asked {_m(r['requested'])}</small>" if r["requested"] is not None else "")
                   + (f"<br><small>Got {_m(r['received'])}{' on ' + _d(r['received_on']) if r['received_on'] else ''}</small>"
                      if r["received"] is not None or r["received_on"] else "")
                   + "</div></div></summary>")
        team = sorted({x.name for x in snap.team if x.contact_status != "Inactive"} | ({r["assigned_to"]} - {"", None}))
        hs = {x.name for x in handlers(j, snap)}
        who_opts = "<option value=''>Not assigned</option>" + "".join(
            f"<option value='{escape(n)}'{' selected' if n == r['assigned_to'] else ''}>{escape(n)}"
            f"{' (Arbitration)' if n in hs else ''}</option>" for n in team)
        val = lambda x: "" if x is None else (f"{x:g}" if isinstance(x, float) else escape(str(x)))  # noqa: E731
        c = cars.get(r["car_id"])
        cbase = "/dashboard" + carpage.path(j.cfg, c) if c is not None else ""
        ev = evidence_html(j, r, cbase) if cbase else ""
        up = (upload_box(j, f"{cbase}/arb/video/start", "Add photos or a video (damage, the CR, the title ...). "
                         "Photos stay sharp for the auction.") if cbase else "")
        form = (f"<form method=post action='/dashboard/arbitration' enctype='multipart/form-data'>"
                f"<input type=hidden name=action value=save><input type=hidden name=car_id value='{escape(r['car_id'], quote=True)}'>"
                f"<input type=hidden name=id value={r['id']}><div class=grid>"
                f"<div><label>Status</label><select name=status>{opts}</select></div>"
                f"<div><label>Assigned to</label><select name=assigned_to>{who_opts}</select></div>"
                f"<div><label>Date submitted</label><input type=date name=submitted_on value='{val(r['submitted_on'])}'></div>"
                f"<div><label>Amount requested</label><input name=requested inputmode=decimal placeholder='$' value='{val(r['requested'])}'></div>"
                f"<div><label>Amount received</label><input name=received inputmode=decimal placeholder='$' value='{val(r['received'])}'></div>"
                f"<div><label>Date received</label><input type=date name=received_on value='{val(r['received_on'])}'></div></div>"
                f"<label style='font-size:12px;color:#555;font-weight:600'>Why</label>"
                f"<textarea name=reason rows=2 style='width:100%'>{escape(r['reason'] or '')}</textarea>"
                "<label style='font-size:12px;color:#555;font-weight:600'>Add a note</label>"
                "<textarea name=note rows=2 style='width:100%' placeholder='Called the seller, sent photos, auction said ...'>"
                f"</textarea>{up}<button>Save</button></form>")
        return (f"<details id=a{r['id']}{' open' if r['status'] == TO_SUBMIT else ''}>{summary}{ev}{form}"
                f"{_notes_html(j, r)}</details>")

    open_ = [r for r in rs if r["status"] in OPEN]
    open_.sort(key=lambda r: (STATUSES.index(r["status"]), r["id"]))
    closed = sorted((r for r in rs if r["status"] not in OPEN), key=lambda r: -r["id"])
    top = (f"<div class=card><p class=muted style='margin:0'>Cars that aren't what we thought we were buying. "
           "Flag them on the check-in inspection (or below). The person assigned gets a text and a \"Submit arbitration\" "
           "item at the top of their list until the date submitted is in. A date submitted moves it to Submitted; a date "
           "or amount received moves it to Received.</p></div>")
    hs = handlers(j, snap)
    duty = ("<p style='margin:8px 0 0;font-size:14px'><b>Purchase ARB role:</b> "
            + (escape(", ".join(x.name for x in hs)) if hs else
               "<b style='color:#c62828'>nobody yet</b>, so new cars go to whoever bought them")
            + ". <a href='/dashboard/people'>Set it on Settings &gt; People</a> (tick Purchase ARB).</p>")
    top = top[:-len("</div>")] + duty + "</div>"
    sec_open = (f"<div class=card><h3 style='margin-top:0'>Open ({len(open_)})</h3>"
                + ("".join(item(r) for r in open_) or "<p>No cars waiting on arbitration.</p>") + "</div>")
    sec_closed = (f"<div class=card><h3 style='margin-top:0'>Closed ({len(closed)})</h3>"
                  + "".join(item(r) for r in closed) + "</div>") if closed else ""
    k_yes = kintone_pending(j, snap, {r["car_id"] for r in rs})
    sec_k = ""
    ign = ignored(j)
    ign_cars = [(c, ign[c.id]) for c in snap.cars if c.id in ign and kintone_says_yes(c)]
    sec_ign = ""
    if ign_cars:
        lis = "".join(
            f"<li>{carcell({'car_id': c.id})} <span class=muted>ignored by {escape(str(d.get('by', '')))}</span> "
            f"<form method=post action='/dashboard/arbitration' style='display:inline'><input type=hidden name=action "
            f"value=kintone_unignore><input type=hidden name=car_id value='{escape(c.id)}'><button class=sec>Undo</button>"
            f"</form></li>" for c, d in ign_cars)
        sec_ign = (f"<details style='margin-top:8px'><summary>Ignored ({len(ign_cars)})</summary>"
                   f"<ul style='margin:6px 0 0;padding-left:18px'>{lis}</ul></details>")
    if k_yes:
        def krow(c: Car) -> str:
            k = kintone_arb(c)
            adj = _m(k["adjust"]) if k["adjust"] is not None else escape(k["adjust_text"])
            return (f"<tr><td>{carcell({'car_id': c.id})}</td><td>{escape(_d(k['on']) if k['on'] else k['requested'])}</td>"
                    f"<td>{escape(k['notes'])}</td><td>{adj}</td>"
                    f"<td><form method=post action='/dashboard/arbitration'><input type=hidden name=action value=kintone>"
                    f"<input type=hidden name=car_id value='{escape(c.id)}'><button>Add to the list</button></form> "
                    f"<form method=post action='/dashboard/arbitration' style='display:inline'><input type=hidden "
                    f"name=action value=kintone_ignore><input type=hidden name=car_id value='{escape(c.id)}'>"
                    f"<button class=sec>Ignore</button></form></td></tr>")
        trs = "".join(krow(c) for c in k_yes)
        sec_k = (f"<div class=card><h3 style='margin-top:0'>Kintone says ARB requested ({len(k_yes)})</h3><p class=muted>"
                 "These cars have Purchase ARB requested in Kintone (or in the imported Kintone export) but aren't on "
                 "this list yet. Adding one carries the requested date as date submitted and the requested adjustment "
                 "as amount requested; nobody gets a text. Ignore one that doesn't need arbitration (Undo under Ignored).</p>"
                 "<form method=post action='/dashboard/arbitration' style='margin:0 0 8px'><input type=hidden name=action "
                 f"value=kintone_all><button>Add all {len(k_yes)}</button></form>"
                 f"<table><tr><th>Car</th><th>Requested</th><th>ARB notes</th><th>Requested adjustment</th><th></th></tr>"
                 f"{trs}</table>{sec_ign}</div>")
    elif sec_ign:
        sec_k = f"<div class=card><h3 style='margin-top:0'>Kintone says ARB requested (0)</h3>{sec_ign}</div>"
    add = ("<div class=card><h3 style='margin-top:0'>Flag a car</h3><p class=muted>Missed it at check-in? Stock number "
           "or VIN (the last 6 works), and why.</p><form method=post action='/dashboard/arbitration' "
           "enctype='multipart/form-data'>"
           "<input type=hidden name=action value=flag><div class=grid><div><label>Stock or VIN</label>"
           "<input name=car required></div></div><textarea name=reason rows=2 style='width:100%' required "
           "placeholder='What is different from what we bought'></textarea>"
           + upload_box(j, "/dashboard/arbitration/video/start", "Type the stock number before you pick a video. "
                        "Photos stay sharp for the auction.")
           + "<button>Put it on the list</button></form></div>")
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    from . import arbimport, training
    body = (f"<style>{CSS}</style><div class=arb>{fl}{training.page_link('purchasearb')}{stats_html(j, snap, days)}{top}{sec_open}{sec_k}{add}{arbimport.card_html()}{sec_closed}</div>"
            f"{EV_ASSETS}")
    return page("Purchase ARB", "Glenside Auto Sales · arbitrations on cars we bought · owners, managers and the Purchase ARB role", body)


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Purchase ARB (owners and managers), and the car page's arbitration
    photos, video and forms under /dashboard/car/..."""
    from urllib.parse import quote

    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

    from . import carpage
    from .dashboard import adapt

    async def _multipart(req: Request) -> Any:
        from .app import _multipart as mp  # app.py imports the dashboard, so not at the top
        return await mp(req)

    def car_of(snap: Snapshot, c: str, vin: str) -> Car:
        car = carpage.find(j.cfg, snap, c, vin)
        if car is None:
            raise HTTPException(404)
        return car

    def any_car(snap: Snapshot, c: str, vin: str) -> Car:
        """A sold car too, to look at its photos (soldcar.py)."""
        from . import soldcar
        car = soldcar.get(j, snap, c, vin)
        if car is None:
            raise HTTPException(404)
        return car

    @app.get("/dashboard/arbitration", response_class=HTMLResponse)
    def arb_get(req: Request, msg: str = "", range: str = "") -> str:  # noqa: A002
        snap, u = need(req)
        if range in ("90", "all"):
            j.db.put(f"arbrange:{u.name}", range)
        r = range or j.db.get(f"arbrange:{u.name}") or "90"
        return adapt(j, render(j, snap, msg, None if r == "all" else 90), u, "/arbitration")

    @app.post("/dashboard/arbitration")
    async def arb_post(req: Request) -> Response:
        snap, u = need(req)
        form, files = await _multipart(req)
        edited(u, "arbitration", form, req)
        msg = act(j, snap, u.person, form, files)
        anchor = f"#a{form['id']}" if form.get("action") == "save" and str(form.get("id", "")).isdigit() else ""
        return go("/dashboard/arbitration" + anchor, msg)

    async def _start(req: Request, snap: Snapshot, car: Car | None, p: Any) -> Response:
        if not can_add(p):
            raise HTTPException(403)
        try:
            body = await req.json()
            size = int(body.get("size") or 0)
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(400)
        if car is None:
            car = find_car(snap, str(body.get("car", ""))) or snap.car(str(body.get("car", "")))
        if car is None:
            return JSONResponse({"error": "Type the stock number or VIN first, then pick the video."})
        return JSONResponse(video_start(j, car, p.name, size))

    @app.post("/dashboard/arbitration/video/start")
    async def arb_video_start_list(req: Request) -> Response:
        snap, u = need(req)
        return await _start(req, snap, None, u.person)

    @app.post("/dashboard/car/{c}/{vin}/arb/video/start")
    async def arb_video_start(req: Request, c: str, vin: str) -> Response:
        snap, u = need(req)
        return await _start(req, snap, car_of(snap, c, vin), u.person)

    @app.post("/dashboard/car/{c}/{vin}/arb")
    async def arb_car_post(req: Request, c: str, vin: str) -> Response:
        snap, u = need(req)
        car = car_of(snap, c, vin)
        form, files = await _multipart(req)
        edited(u, "car arbitration", form, req, car.id)
        msg = car_post(j, snap, car, u.person, form, files)
        return RedirectResponse(f"/dashboard/car/{c}/{vin}?msg={quote(msg[:300])}#arbitration", status_code=303)

    @app.get("/dashboard/car/{c}/{vin}/arbphoto/{pid}")
    def arb_photo(req: Request, c: str, vin: str, pid: int) -> Response:
        snap, u = need(req)
        got = photo_bytes(j, any_car(snap, c, vin), pid)
        if got is None:
            raise HTTPException(404)
        return Response(got[0], media_type=got[1])

    @app.get("/dashboard/car/{c}/{vin}/arbphotos/{aid}.zip")
    def arb_zip(req: Request, c: str, vin: str, aid: int) -> Response:
        snap, u = need(req)
        car = any_car(snap, c, vin)
        data = zip_bytes(j, car, aid)
        if data is None:
            raise HTTPException(404)
        return Response(data, media_type="application/zip", headers={
            "Content-Disposition": f"attachment; filename={car.stock or 'car'}-arbitration-photos.zip"})
