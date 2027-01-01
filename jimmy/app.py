"""Always-on web service (Render): receives texts and emails, health check."""
from __future__ import annotations

import base64
import hmac
import os
import re
from contextlib import asynccontextmanager
from datetime import timedelta

import httpx
from html import escape

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from . import imagefix
from . import photos as P
from . import board, carmap, carpage, listout, shell, todo

from .channels import twilio_signature_ok
from .util import in_business_hours, utcnow
from .wiring import build

from . import offloop, speed  # noqa: E402


@asynccontextmanager
async def _running(_app: FastAPI):  # noqa: ANN202
    """While the web service runs, the recon board and Owner home are kept ready (savedpages.py)."""
    from . import savedpages
    stop = savedpages.start(jimmy)
    yield
    stop()


app = FastAPI(title="Jimmy", lifespan=_running)
app.router.route_class = offloop.OffLoopRoute  # saving a form or answering a text never freezes other people's pages
jimmy = build()
jimmy.db.keep_settings()  # owner settings: one read every few seconds, not 60 per click (db.py)

speed.turn_on()  # pages reuse a Kintone / sheet read from the last few seconds (speed.py)
jimmy.arbintel_background = os.environ.get("JIMMY_FAKE") != "1"  # a new sale arbitration is checked right away (arbintel.py)
speed.install(app)  # and ask the database each kind of question once per page
speed.watch_db(jimmy.db.engine)  # how long each page waited on the database (Server-Timing header)
EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'


from .kintone import KintoneError  # noqa: E402


@app.exception_handler(KintoneError)
async def kintone_problem(req: Request, e: KintoneError) -> HTMLResponse:
    """Show Kintone's own reason instead of "Internal Server Error" (Dec 13)."""
    jimmy.db.log("kintone_error", where=req.url.path[:200], error=str(e)[:800])
    from html import escape as _e

    from .shell import error_page
    detail = (f"<div class=d>{_e(str(e))}</div><p style='font-size:14px;text-align:left'>Check KINTONE_DOMAIN (like "
              "glenside.kintone.com), KINTONE_CAR_APP_ID (the number in the Inventory app's address) and "
              "KINTONE_API_TOKEN (the Jimmy token, with View records permission) in Render.</p>")
    return HTMLResponse(error_page("Jimmy can't read Kintone right now",
                                   "The car list comes from Kintone, and Kintone didn't answer the way Jimmy expected.",
                                   detail, home=_home(req), status=503), status_code=503)


from .shell import home_for as _home, install_error_pages  # noqa: E402

from . import icons as _icons  # noqa: E402

_icons.install(app)  # G49 logo as browser tab / home-screen icon on every page (jimmy/icons.py)


def _page_error_alert(path: str, error: str) -> None:
    """Dec 18: people saw 500s for a while before anyone knew. Now the first page error in any
    15 minutes texts/emails the alert contacts (JIMMY_ALERT_PHONE / JIMMY_ALERT_EMAIL) right away."""
    now = utcnow()
    key = f"page_error_alert:{now:%Y-%m-%d %H}:{now.minute // 15}"
    if jimmy.db.already_sent(key):
        return
    jimmy.db.mark_sent(key)
    jimmy.alert(f"a page failed to open ({path}): {error}. Fix, or roll back the last update (docs/safe-deploys.md)."[:300])


install_error_pages(app, jimmy.db.log, _page_error_alert)  # friendly 404 / 403 / 500 pages for people; JSON for API calls

try:  # once: remove the final checks half saved by the Dec 21 'recon_steps' crash
    from . import inspections as _insp
    _insp.undo_half_saved(jimmy)
    from . import walkaround as _wk
    _wk.fix_failed_clips(jimmy)
except Exception as _e:  # noqa: BLE001
    jimmy.db.log("half_saved_cleanup_failed", error=repr(_e)[:300])


@app.middleware("http")
async def photo_upload_helper(req: Request, call_next):  # noqa: ANN001, ANN201
    """Every page with a photo box gets the small script that turns iPhone HEIC photos into
    JPEGs and shrinks big photos on the phone before they are sent (jimmy/imagefix.py)."""
    resp = await call_next(req)
    if req.method != "GET" or not resp.headers.get("content-type", "").startswith("text/html"):
        return resp
    body = b"".join([chunk async for chunk in resp.body_iterator])
    html = body.decode("utf-8", "replace")
    out = imagefix.add_client_js(html)
    if req.url.path.startswith(("/dashboard", "/t/", "/car/")):  # carries on sending videos this phone still holds
        from . import walkaround
        out = walkaround.add_queue(out)
    data = out.encode("utf-8") if out is not html else body
    fixed = Response(data, status_code=resp.status_code, background=resp.background)
    fixed.raw_headers = [(k, v) for k, v in resp.raw_headers if k.lower() != b"content-length"] + [
        (b"content-length", str(len(data)).encode())]  # (raw headers keep every Set-Cookie)
    return fixed


_TEAM_CODES: dict[str, bool] = {}  # /t/<code> -> a team member's (or the board's), so the pinned bar never reads anything
_SUBPAGE = re.compile(r"^/t/([^/]+)/(?!car/)[^.]+$")  # /t/<code>/<page>, not files or the one-car view


@app.middleware("http")
async def back_to_my_list(req: Request, call_next):  # noqa: ANN001, ANN201
    """Dec 21 (Marc's inspector): every page opened from someone's Jimmy list (search, board,
    auction list, Fix locations, Help, Costs, ...) gets a bar pinned at the top back to that list.
    The car page adds its own (jimmy/carpage.py); the one-car view already has its button."""
    resp = await call_next(req)
    m = _SUBPAGE.match(req.url.path)
    if (not m or req.method != "GET" or resp.status_code != 200
            or not resp.headers.get("content-type", "").startswith("text/html")):
        return resp
    body = b"".join([chunk async for chunk in resp.body_iterator])
    html = body.decode("utf-8", "replace")
    label = "Back to my list"
    try:
        if hmac.compare_digest(await run_in_threadpool(todo.code, jimmy.cfg, board.BOARD, jimmy.db), m.group(1)):
            label = "Back to the board"
    except Exception:  # noqa: BLE001  (the page itself already decided who may see it)
        pass
    out = shell.add_back_bar(html, f"/t/{m.group(1)}", label,
                             run=_TEAM_CODES.get(m.group(1), False) and not req.url.path.endswith("/auction"))
    if m.group(1) not in _TEAM_CODES:  # the first page since a restart: Fix locations looks people up by itself
        try:
            await run_in_threadpool(_who, m.group(1))
        except Exception:  # noqa: BLE001  (the page itself already decided who may see it)
            pass
    if _TEAM_CODES.get(m.group(1), False):
        out = listout.add(out)  # Export CSV and Print on every list (Marc, Dec 23); vendors don't get them
    data = out.encode("utf-8") if out is not html else body
    fixed = Response(data, status_code=resp.status_code, background=resp.background)
    fixed.raw_headers = [(k, v) for k, v in resp.raw_headers if k.lower() != b"content-length"] + [
        (b"content-length", str(len(data)).encode())]
    return fixed


@app.middleware("http")
async def read_only_guard(req: Request, call_next):  # noqa: ANN001, ANN201
    """Read-only mode (Owner settings switch): every button that would change something is off
    (jimmy/readonly.py). Sign-in, sign-out and asking Jimmy a question still work.
    Texts and emails that come in are kept in the History log, not acted on."""
    from .readonly import BILL_PAGE, NOTICE, POST_ALLOWED, POST_ALLOWED_PREFIXES, load
    if jimmy.db.settings_kept():
        load(jimmy.cfg, jimmy.db)  # from memory
    else:
        await run_in_threadpool(load, jimmy.cfg, jimmy.db)  # the Owner settings switch, saved in Jimmy's database
    if not jimmy.cfg.read_only or req.method != "POST":
        return await call_next(req)
    path = req.url.path.rstrip("/") or "/"
    if path in POST_ALLOWED or path.startswith(POST_ALLOWED_PREFIXES) or re.match(BILL_PAGE, path):
        return await call_next(req)
    if path == "/twilio/sms":
        from urllib.parse import parse_qs

        from . import askjimmy
        raw = await req.body()  # (body(), not form(): Starlette replays it for the endpoint)
        form = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True).items()}
        # Ask Jimmy only reads, so it works in read-only mode: texts that start with "Ask", and any
        # text from someone with Prompt Permission
        if askjimmy.is_ask(str(form.get("Body", ""))) or askjimmy.read_only_asker(jimmy, str(form.get("From", ""))):
            return await call_next(req)
        from . import help as _h
        if _h.question_in(str(form.get("Body", ""))) is not None:  # "Help how do I ..." (help.py): reads nothing, changes nothing
            return await call_next(req)
        if str(form.get("NumMedia", "0")).strip() not in ("", "0"):  # a forwarded invoice photo: kept in Jimmy's DB
            return await call_next(req)
        jimmy.db.log("inbound_ignored", channel="sms", from_addr=str(form.get("From", ""))[:40],
                     body=str(form.get("Body", ""))[:1600],
                     reason="read-only mode, and the sender isn't a team member with Prompt Permission")
        return Response(EMPTY_TWIML, media_type="application/xml")
    if path == "/email/inbound":
        # Every email goes on to Jimmy in read-only mode too: Ask Jimmy and forwarded invoices are answered
        # or kept in Jimmy's DB, and anything else lands on Office > Inbox for a person (inbox.py,
        # Marc Dec 19). The engine itself sends nothing and writes nothing to Kintone in read-only mode.
        return await call_next(req)
    jimmy.db.log("edit_blocked", path=path[:200], reason="read-only mode")
    from html import escape as _e
    from urllib.parse import urlsplit
    ref = urlsplit(req.headers.get("referer", ""))
    back = _e((ref.path or "/dashboard") + (f"?{ref.query}" if ref.query else ""), quote=True)
    return HTMLResponse(f"<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
                        f"<title>Jimmy: read-only</title><body style='font-family:system-ui;max-width:520px;"
                        f"margin:40px auto;padding:0 16px'><h2>Nothing was changed</h2><p>{_e(NOTICE)}</p>"
                        f"<p><a href=\"{back}\">Go back</a></p></body>", status_code=403)


def _admin(req: Request) -> None:
    tok = jimmy.cfg.admin_token
    if not tok or not hmac.compare_digest(req.headers.get("x-admin-token", ""), tok):
        raise HTTPException(403)


@app.get("/jimmy.jpg")
def jimmy_picture() -> Response:
    """Jimmy's picture for page headers. To change it, replace jimmy/static/jimmy.jpg."""
    import os
    with open(os.path.join(os.path.dirname(__file__), "static", "jimmy.jpg"), "rb") as f:
        return Response(f.read(), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/health/deep")
def health_deep(req: Request) -> Response:
    """For the nightly deploy check (scripts/render_deploy.py): every table exists, the database answers,
    last backup, page errors in the last hour. 503 when something is wrong. Needs the x-admin-token header."""
    _admin(req)
    import json as _json
    from . import safety
    out = safety.deep(jimmy)
    return Response(_json.dumps(out, default=str), status_code=200 if out["ok"] else 503,
                    media_type="application/json")


@app.get("/health")
def health() -> dict:
    jimmy.db.ping()
    ends = jimmy.db.events("run_end", last=1)  # newest only: Render calls /health every few seconds
    last = ends[-1]["ts"] if ends else None
    stale = False
    now = utcnow()
    if last is not None and last.tzinfo is None:
        from datetime import timezone
        last = last.replace(tzinfo=timezone.utc)
    if in_business_hours(jimmy.cfg, now) and (last is None or now - last > timedelta(minutes=90)):
        stale = True
        k = f"stale_alert:{now.date()}"
        if not jimmy.db.already_sent(k):
            jimmy.db.mark_sent(k)
            jimmy.alert("no hourly run has finished in the last 90 minutes")
    return {"ok": True, "last_run": last.isoformat() if last else None, "stale": stale,
            "halted": jimmy.db.get("halted") == "1", "test_mode": jimmy.cfg.test_mode,
            "read_only": jimmy.cfg.read_only,
            "link_secret_set": jimmy.cfg.link_secret != "dev-only",
            "sample_data": _fake(), "texts_sent_for_real": not _fake(),
            "ask_jimmy_replies_live": _ask_live()}


def _fake() -> bool:
    from .channels import FakeSms
    return isinstance(jimmy.out.sms, FakeSms)


def _ask_live() -> bool:
    from . import askjimmy
    return not _fake() or askjimmy.live_outbox(jimmy) is not jimmy.out


@app.get("/twilio/sms", response_class=HTMLResponse)
def twilio_sms_test() -> str:
    """Open this address in a browser to see that Twilio's webhook address reaches Jimmy."""
    jimmy.db.log("twilio_webhook_test")
    return ("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><body style='font-family:"
            "system-ui;max-width:520px;margin:40px auto;padding:0 16px'><h2>✓ Jimmy's Twilio webhook is up</h2><p>Twilio "
            "should POST incoming texts to this same address. Texts that start with “Ask” get an Ask Jimmy answer.</p>")


@app.post("/twilio/sms")
async def twilio_sms(req: Request) -> Response:
    form = dict((await req.form()).items())
    params = {k: str(v) for k, v in form.items()}
    if jimmy.cfg.twilio_auth_token:
        # Twilio signs the exact URL it called: JIMMY_PUBLIC_URL, or the Render address
        # (https://...onrender.com) before the custom domain's DNS is in.
        sig = req.headers.get("x-twilio-signature", "")
        proto = req.headers.get("x-forwarded-proto", req.url.scheme).split(",")[0].strip()
        host = req.headers.get("x-forwarded-host") or req.headers.get("host") or req.url.netloc
        called = f"{proto}://{host}{req.url.path}" + (f"?{req.url.query}" if req.url.query else "")
        urls = [jimmy.cfg.public_base_url.rstrip("/") + "/twilio/sms", called]
        if not any(twilio_signature_ok(jimmy.cfg.twilio_auth_token, u, params, sig) for u in urls):
            jimmy.db.log("twilio_bad_signature", urls=urls, from_addr=params.get("From", ""))
            raise HTTPException(403, "bad signature")
    media = []
    try:
        n = int(params.get("NumMedia", "0") or 0)
    except ValueError:
        n = 0
    if n:
        # a photo that can't be fetched must not lose the text that came with it
        with httpx.Client(auth=(jimmy.cfg.twilio_account_sid, jimmy.cfg.twilio_auth_token),
                          follow_redirects=True, timeout=30) as c:
            for i in range(n):
                url = params.get(f"MediaUrl{i}", "")
                try:
                    r = c.get(url) if url.startswith("https://") else None
                except httpx.HTTPError as e:
                    r = None
                    jimmy.db.log("twilio_media_failed", from_addr=params.get("From", ""), url=url[:300], error=repr(e)[:300])
                if r is not None and r.status_code == 200:
                    media.append((r.content, params.get(f"MediaContentType{i}", "image/jpeg")))
                elif r is not None:
                    jimmy.db.log("twilio_media_failed", from_addr=params.get("From", ""), url=url[:300], status=r.status_code)
    jimmy.handle_inbound("sms", params.get("From", ""), params.get("Body", ""), media)
    return Response(EMPTY_TWIML, media_type="application/xml")


@app.post("/email/inbound")
async def email_inbound(req: Request, token: str = "") -> dict:
    """Postmark inbound webhook. Set the webhook URL to
    https://<jimmy>/email/inbound?token=<JIMMY_INBOUND_EMAIL_SECRET>."""
    if not jimmy.cfg.inbound_email_secret or not hmac.compare_digest(token, jimmy.cfg.inbound_email_secret):
        raise HTTPException(403)
    data = await req.json()
    sender = (data.get("FromFull") or {}).get("Email") or data.get("From", "")
    body = data.get("StrippedTextReply") or data.get("TextBody") or ""
    if re.match(r"\s*(re:\s*)*ask\b", data.get("Subject") or "", re.I) and not re.match(r"\s*ask\b", body, re.I):
        body = "Ask " + body  # Ask Jimmy by email: a subject starting with "Ask" counts too
    media = []
    for a in data.get("Attachments", []) or []:
        ctype = a.get("ContentType", "")
        blob = base64.b64decode(a.get("Content", ""))
        if imagefix.accepted(blob, ctype, a.get("Name", "")):  # iPhone HEIC can come as application/octet-stream
            media.append(imagefix.fix(blob, ctype, a.get("Name", "")))
    from . import inbox  # the whole email, for Office > Inbox (non-invoice emails, Marc Dec 19)
    em = inbox.from_postmark(data)
    if inbox.by_message_id(jimmy, em["message_id"]) is not None or inbox.seen(jimmy, em["message_id"]):  # Postmark retried: already handled
        jimmy.db.log("email_retry_ignored", message_id=em["message_id"], from_addr=sender[:200])
        return {"ok": True}
    jimmy.handle_inbound("email", sender, body, media, email=em)
    inbox.mark_seen(jimmy, em["message_id"])
    return {"ok": True}


def _check_sig(car_id: str, sig: str) -> None:
    if not hmac.compare_digest(P.sign(jimmy.cfg, car_id), sig or ""):
        raise HTTPException(403)


@app.get("/photos/{car_id}", response_class=HTMLResponse)
def photo_page(car_id: str, sig: str = "") -> str:
    """Private page (linked from Kintone) with a car's before/after photos."""
    _check_sig(car_id, sig)
    jimmy.db.log("link_opened", car_id=car_id, page="photos")
    rows = jimmy.db.photos(car_id=car_id)
    snap = jimmy.k.snapshot()
    car = snap.car(car_id)
    title = escape(car.label if car else f"Car {car_id}")
    html = [f"<html><head><meta name=viewport content='width=device-width'><title>{title}</title></head>"
            f"<body style='font-family:sans-serif'><h2>{title}</h2>"]
    by_step: dict[str, list[dict]] = {}
    for r in rows:
        by_step.setdefault(r["step_id"], []).append(r)
    for sid, pics in by_step.items():
        found = snap.step(sid)
        name = f"{found[1].type} at {found[1].vendor}" if found else sid
        html.append(f"<h3>{escape(name)}</h3>")
        for phase in ("before", "after"):
            ps = [x for x in pics if x["phase"] == phase]
            html.append(f"<h4>{phase.title()} ({len(ps)})</h4><div>")
            for x in ps:
                src = jimmy.photo_store.url(x["storage_key"]) or f"/photos/{car_id}/file/{x['id']}?sig={sig}"
                html.append(f"<a href='{escape(src)}'><img src='{escape(src)}' style='height:160px;margin:4px'></a>")
            html.append("</div>")
    if not rows:
        html.append("<p>No photos yet.</p>")
    return "".join(html) + "</body></html>"


@app.get("/photos/{car_id}/file/{photo_id}")
def photo_file(car_id: str, photo_id: int, sig: str = "") -> Response:
    _check_sig(car_id, sig)
    row = next((x for x in jimmy.db.photos(car_id=car_id) if x["id"] == photo_id), None)
    if not row:
        raise HTTPException(404)
    return Response(jimmy.photo_store.get(row["storage_key"]), media_type=row["content_type"])


# ---- per-car Jimmy page (linked from Kintone): https://<jimmy>/car/<code>/<VIN> -------------
def _car(c: str, vin: str):
    """A car in stock or pending: everything that saves uses this, so a sold car's page can't be changed."""
    snap = jimmy.k.snapshot()
    car = carpage.find(jimmy.cfg, snap, c, vin)
    if not car:
        raise HTTPException(404)
    return snap, car


def _any_car(c: str, vin: str, me: str = ""):
    """The same, and a sold car too (soldcar.py): its page and its files. Vendors don't get a sold car's page."""
    from . import soldcar
    snap = jimmy.k.snapshot()
    car = soldcar.get(jimmy, snap, c, vin)
    if not car or (soldcar.is_sold(car) and me and todo.lookup(jimmy.cfg, me, jimmy.db, [v.name for v in snap.vendors])):
        raise HTTPException(404)
    return snap, car


def _viewer(snap, me: str):
    """The team member who opened the car page from their own Jimmy list."""
    if not me:
        return None
    name = todo.lookup(jimmy.cfg, me, jimmy.db, [p.name for p in snap.team if p.contact_status != "Inactive"])
    return snap.person(name) if name else None


@app.get("/car/{c}/{vin}", response_class=HTMLResponse)
def car_page(c: str, vin: str, me: str = "", msg: str = "", hq: str = "", htype: str = "") -> str:
    snap, car = _any_car(c, vin, me)
    viewer = _viewer(snap, me)
    return carpage.render(jimmy, snap, car, f"/car/{c}/{vin}", viewer, me if viewer else "", msg, hq, htype)


@app.post("/car/{c}/{vin}/act")
async def car_action(c: str, vin: str, req: Request) -> Response:
    from urllib.parse import quote
    from . import soldcar
    form = {k: str(v) for k, v in (await req.form()).items()}
    me = form.get("me", "")
    snap, car = _any_car(c, vin, me)
    p = _viewer(snap, me)
    if p is None:
        raise HTTPException(403)
    if soldcar.is_sold(car) and form.get("action", "") not in soldcar.ACTIONS:
        return RedirectResponse(f"/car/{c}/{vin}?me={quote(me)}&msg={quote(soldcar.view_note(car))}", status_code=303)
    msg, anchor = carpage.act(jimmy, snap, car, p, form)
    if form.get("action") == "move_car" and form.get("q"):  # tapped on a Find a car result: back to that search
        return RedirectResponse(f"/t/{quote(me, safe='')}/search?q={quote(form['q'][:200])}&msg={quote(msg[:300])}", status_code=303)
    return RedirectResponse(f"/car/{c}/{vin}?me={quote(me)}&msg={quote(msg[:300])}{anchor}", status_code=303)


async def _multipart(req: Request) -> tuple[dict[str, str], dict[str, list[tuple[bytes, str]]]]:
    form = await req.form()
    fields: dict[str, str] = {}
    files_by: dict[str, list[tuple[bytes, str]]] = {}
    for k, v in form.multi_items():
        if hasattr(v, "read"):
            got = await imagefix.read_upload(v, k)  # HEIC -> JPEG, photos shrunk (paper kept readable)
            if got:
                files_by.setdefault(k, []).append(got)
        else:
            fields[k] = str(v)
    return fields, files_by


@app.post("/car/{c}/{vin}/inspect")
async def car_inspect(c: str, vin: str, req: Request) -> Response:
    """Check-in or final inspection from the car page (jimmy/inspections.py)."""
    from urllib.parse import quote
    from . import inspections
    snap, car = _car(c, vin)
    form, files = await _multipart(req)
    me = form.get("me", "")
    p = _viewer(snap, me)
    if p is None:
        raise HTTPException(403)
    _, msg = inspections.save(jimmy, snap, car, p, form.get("kind", ""), form, files)
    return RedirectResponse(f"/car/{c}/{vin}?me={quote(me)}&msg={quote(msg[:600])}#iflash", status_code=303)


@app.post("/car/{c}/{vin}/video/start")
async def car_video_start(c: str, vin: str, req: Request) -> Response:
    """Final inspection: the phone asks for a one-time Cloudflare upload link, then sends
    the walkaround straight there (jimmy/walkaround.py). Inspectors and managers only."""
    from fastapi.responses import JSONResponse
    from . import inspections, walkaround
    snap, car = _car(c, vin)
    try:
        body = await req.json()
    except ValueError:
        raise HTTPException(400)
    p = _viewer(snap, str(body.get("me", "")))
    if p is None or not inspections.can_inspect(jimmy, p, inspections.FINAL):
        raise HTTPException(403)
    try:
        size = int(body.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return JSONResponse(await run_in_threadpool(
        walkaround.start, jimmy, car, p.name, size, str(body.get("name", ""))[:200],
        str(body.get("replaces") or "")[:64], body.get("about")))


@app.post("/video/status")
async def video_status(req: Request) -> Response:
    """A phone asks about the walkarounds it sent: {uids: [...]} -> {uid: {state, saved}}. No sign-in: it
    only answers for upload ids that phone was given, and says nothing else about the car."""
    from fastapi.responses import JSONResponse
    from . import walkaround
    try:
        uids = (await req.json()).get("uids")
    except (ValueError, AttributeError):
        raise HTTPException(400)
    return JSONResponse(await run_in_threadpool(walkaround.status, jimmy, uids if isinstance(uids, list) else []))


@app.get("/videoqueue.js")
def video_queue_js() -> Response:
    """Keeps walkaround videos on the phone and sends them (jimmy/static/videoqueue.js)."""
    from . import walkaround
    return Response(walkaround.JS, media_type="text/javascript", headers={"Cache-Control": "public, max-age=31536000, immutable"})


# ---- arbitration photos and video from the car page (jimmy/arbitration.py, Dec 17); team only
@app.post("/car/{c}/{vin}/arb/video/start")
async def car_arb_video_start(c: str, vin: str, req: Request) -> Response:
    from fastapi.responses import JSONResponse
    from . import arbitration
    snap, car = _car(c, vin)
    try:
        body = await req.json()
        size = int(body.get("size") or 0)
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(400)
    p = _viewer(snap, str(body.get("me", "")))
    if not arbitration.can_add(p):
        raise HTTPException(403)
    return JSONResponse(arbitration.video_start(jimmy, car, p.name, size))


@app.post("/car/{c}/{vin}/arb")
async def car_arb(c: str, vin: str, req: Request) -> Response:
    from urllib.parse import quote
    from . import arbitration
    snap, car = _car(c, vin)
    form, files = await _multipart(req)
    me = form.get("me", "")
    p = _viewer(snap, me)
    if p is None:
        raise HTTPException(403)
    msg = arbitration.car_post(jimmy, snap, car, p, form, files)
    return RedirectResponse(f"/car/{c}/{vin}?me={quote(me)}&msg={quote(msg[:300])}#arbitration", status_code=303)


@app.get("/car/{c}/{vin}/arbphoto/{photo_id}")
def car_arb_photo(c: str, vin: str, photo_id: int, me: str = "") -> Response:
    from . import arbitration, purchase
    snap, car = _any_car(c, vin, me)
    if not purchase.visible(_viewer(snap, me)):
        raise HTTPException(403)
    got = arbitration.photo_bytes(jimmy, car, photo_id)
    if got is None:
        raise HTTPException(404)
    return Response(got[0], media_type=got[1])


@app.get("/car/{c}/{vin}/arbphotos/{aid}.zip")
def car_arb_zip(c: str, vin: str, aid: int, me: str = "") -> Response:
    from . import arbitration, purchase
    snap, car = _any_car(c, vin, me)
    if not purchase.visible(_viewer(snap, me)):
        raise HTTPException(403)
    data = arbitration.zip_bytes(jimmy, car, aid)
    if data is None:
        raise HTTPException(404)
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename={car.stock or 'car'}-arbitration-photos.zip"})


@app.get("/v/{stock}", response_class=HTMLResponse)
def walkaround_video(stock: str) -> Response:
    """Public walkaround page for buyers at the sale: player, no sign-in (Marc, Dec 16)."""
    from . import walkaround
    code, html = walkaround.page(jimmy, stock[:32])
    return HTMLResponse(html, status_code=code)


@app.get("/car/{c}/{vin}/photo/{photo_id}")
def car_photo(c: str, vin: str, photo_id: int) -> Response:
    _, car = _any_car(c, vin)
    row = next((x for x in jimmy.db.photos(car_id=car.id) if x["id"] == photo_id), None)
    if not row or row["phase"] == "arb":  # arbitration photos: /arbphoto/, never vendors
        raise HTTPException(404)
    return Response(jimmy.photo_store.get(row["storage_key"]), media_type=row["content_type"])


@app.get("/car/{c}/{vin}/kfile/{item}/{idx}")
def car_purchase_file(c: str, vin: str, item: str, idx: int, me: str = "") -> Response:
    """CR report, Carfax or a check-in photo, downloaded from Kintone with Jimmy's token (purchase.py).
    Same rule as the car page's purchase info: vendors can't open them."""
    from . import purchase
    from . import carmoney
    snap, car = _any_car(c, vin, me)
    v = _viewer(snap, me)
    if not purchase.visible(v) or (item in purchase.MONEY_KEYS and not carmoney.can_see(jimmy, v)):
        raise HTTPException(403)
    return purchase.response(purchase.file_for(jimmy, car, item, idx))


@app.get("/car/{c}/{vin}/est/{est_id}")
def car_estimate_file(c: str, vin: str, est_id: int) -> Response:
    _, car = _any_car(c, vin)
    est = next(iter(jimmy.db.estimates(id=[est_id])), None)
    if not est or est["car_id"] != car.id or not est["file_key"]:
        raise HTTPException(404)
    ctype = "application/pdf" if est["file_key"].endswith(".pdf") else "image/jpeg"
    return Response(jimmy.photo_store.get(est["file_key"]), media_type=ctype)


@app.get("/car/{c}/{vin}/bill/{doc_id}")
def car_bill_file(c: str, vin: str, doc_id: int) -> Response:
    """A forwarded invoice filed to this car (jimmy/bills.py)."""
    from . import bills
    _, car = _any_car(c, vin)
    got = bills.file_for_car(jimmy, car, doc_id)
    if got is None:
        raise HTTPException(404)
    return Response(got[0], media_type=got[1])


@app.post("/car/{c}/{vin}/cost")
async def car_cost(c: str, vin: str, req: Request) -> Response:
    """Add or void a small recon cost from the car page (jimmy/costs.py)."""
    from urllib.parse import quote
    from . import costs
    snap, car = _car(c, vin)
    form, files = await costs._form_files(req)
    me = form.get("me", "")
    p = _viewer(snap, me)
    if p is None:
        raise HTTPException(403)
    jimmy.db.log("page_action", person=p.name, page="car", car_id=car.id, action="cost_" + form.get("action", ""),
                 fields={k: v for k, v in form.items() if k != "me"})
    msg = costs.act(jimmy, snap, p, form, files, car=car)
    return RedirectResponse(f"/car/{c}/{vin}?me={quote(me)}&msg={quote(('Costs: ' + msg)[:600])}#costs", status_code=303)


@app.get("/car/{c}/{vin}/cost/{lid}")
def car_cost_receipt(c: str, vin: str, lid: int, me: str = "") -> Response:
    """A cost line's receipt: team only (never vendors), and only for this car."""
    from . import costs
    snap, car = _any_car(c, vin, me)
    p = _viewer(snap, me)
    x = costs.get(jimmy, lid)
    if (p is not None and p.kind == "vendor") or x is None or x["car_id"] != car.id:
        raise HTTPException(404)
    return costs._file_response(jimmy, x)


from . import bills as _bills  # noqa: E402
_bills.register_staff(app, jimmy)
from . import inbox as _inbox  # noqa: E402  /t/<code>/emails: incoming emails from the checker's own list
_inbox.register_staff(app, jimmy)
from . import costs as _costs  # noqa: E402
_costs.register_staff(app, jimmy)
from . import carmoney as _carmoney  # noqa: E402  purchase and floor plan card (Owners and Billing)
_carmoney.register_staff(app, jimmy, _car, _viewer, _any_car)
from . import automail as _automail  # noqa: E402  the copy of a NextGear or Manheim email on its car
_automail.register_staff(app, jimmy, _viewer, _any_car)
from . import fixloc as _fixloc  # noqa: E402  /t/<code>/locations: fix car locations (whole team)
_fixloc.register_staff(app, lambda: jimmy)
from . import tofinish as _tofinish  # noqa: E402  /t/<code>/tofinish: what each car is still missing (whole team)
_tofinish.register_staff(app, lambda: jimmy, lambda c: _me(c))
from . import runorder as _runorder  # noqa: E402  /t/<code>/auction/order: drag or number the run list
_runorder.register_staff(app, lambda: jimmy, lambda c: _me(c))
from . import runmove as _runmove  # noqa: E402  /t/<code>/auction/date: move a car to another sale
_runmove.register_staff(app, lambda: jimmy, lambda c: _me(c))
from . import nosale as _nosale  # noqa: E402  /t/<code>/auction/nosale: move the no-sales to the next sale
_nosale.register_staff(app, lambda: jimmy, lambda c: _me(c))
from . import notthere as _notthere  # noqa: E402  /t/<code>/auction/missing: due at the auction, not there yet
_notthere.register_staff(app, lambda: jimmy, lambda c: _who(c))
from . import pulled as _pulled  # noqa: E402  /t/<code>/pulled: the board's Pulled from run card (managers)
_pulled.register_staff(app, lambda: jimmy, lambda c: _me(c))
from . import boardmove as _boardmove  # noqa: E402  /t/<code>/move: drag a car on the board (managers)
_boardmove.register_staff(app, lambda: jimmy, lambda c: _me(c))
from . import help as _help  # noqa: E402

_help.register_staff(app, jimmy)


# ---- personal to-do pages, recon board and map: https://<jimmy>/t/<code> ----------------
def _who(c: str):
    snap = jimmy.k.snapshot()
    names = [p.name for p in snap.team + snap.vendors if p.contact_status != "Inactive"] + [board.BOARD]
    name = todo.lookup(jimmy.cfg, c, jimmy.db, names)
    if not name:
        raise HTTPException(404)
    if len(_TEAM_CODES) > 1000:  # (rotated links pile up only until the next restart)
        _TEAM_CODES.clear()
    _TEAM_CODES[c] = name == board.BOARD or snap.person(name).kind == "team"
    return snap, name


def _me(c: str):
    snap, name = _who(c)
    if name == board.BOARD:
        raise HTTPException(404)
    return snap, snap.person(name)


from . import onboarding  # noqa: E402  POST /t/<code>/tour: first-time walkthrough finished or skipped

onboarding.register(app, jimmy, lambda c: _me(c)[1])


@app.get("/t/{c}/exported")
def list_exported(c: str, how: str = "", name: str = "", rows: int = 0) -> Response:
    """A team member exported or printed a list on one of their pages: one line in the History log (listout.py)."""
    _snap, who = _who(c)
    if _TEAM_CODES.get(c) and name:
        listout.note(jimmy, who, how, name, rows)
    return Response(status_code=204)


@app.get("/t/{c}", response_class=HTMLResponse)
def my_page(c: str, msg: str = "") -> str:
    snap, name = _who(c)
    if name == board.BOARD:
        return board.render(jimmy, snap)
    return todo.render(jimmy, snap, snap.person(name), f"/t/{c}", msg)


@app.get("/t/{c}/car/{key}", response_class=HTMLResponse)
def my_car(c: str, key: str, msg: str = "") -> Response:
    """One car from a text (Marc, Dec 15): just this person's items on it; once none are left, their list."""
    from urllib.parse import quote
    snap, p = _me(c)
    car = todo.find_car(snap, key)
    tasks = todo.car_tasks(jimmy, snap, p, car) if car is not None else []
    if not tasks and car is not None and p.kind == "team" and not msg:
        # nothing for them to tap on it: staff get the car's own page (vendors never do)
        return RedirectResponse(f"{carpage.path(jimmy.cfg, car)}?me={quote(c)}", status_code=303)
    if not tasks:
        done = "Nothing else needs you on that car. Here's your list." if car is not None else \
            "That car isn't on your list. Here's your list."
        return RedirectResponse(f"/t/{c}?msg={quote((msg + ' ' if msg else '') + done)[:600]}", status_code=303)
    return HTMLResponse(todo.render_car(jimmy, snap, p, f"/t/{c}", car, tasks, msg))


@app.get("/t/{c}/search", response_class=HTMLResponse)
def car_search(c: str, q: str = "", msg: str = "") -> str:
    """Find any car. Team members only (vendors: 404). Managers and owners get
    links to edit; other staff see where each car is and its step. Anyone can tap where a car is now."""
    from . import search
    snap, name = _who(c)
    if name == board.BOARD:
        return search.render(jimmy, snap, None, q, f"/t/{c}/search", f"/t/{c}")
    p = snap.person(name)
    if not search.can_search(p):
        raise HTTPException(404)
    return search.render(jimmy, snap, p, q, f"/t/{c}/search", f"/t/{c}", me=c, msg=msg)


@app.get("/t/{c}/board", response_class=HTMLResponse)
def my_board(c: str, msg: str = "") -> str:
    """The recon board opened from a manager's own list: its search box opens
    car pages they can edit, with their name on every change."""
    from . import search
    snap, p = _me(c)
    if not search.can_edit(jimmy, p):
        raise HTTPException(404)
    return board.render(jimmy, snap, me=c, msg=msg, can_move=True)


@app.get("/t/{c}/cover", response_class=HTMLResponse)
def cover_page(c: str, msg: str = "") -> str:
    """Who's covering: managers and owners set up a cover (sick day, vacation)
    or a permanent handoff, and end one early."""
    from . import cover
    snap, p = _me(c)
    if not cover.can_set(jimmy, p):
        raise HTTPException(404)
    return cover.render(jimmy, snap, p, f"/t/{c}", msg)


@app.post("/t/{c}/cover")
async def cover_action(c: str, req: Request) -> Response:
    from urllib.parse import quote
    from . import cover
    _, p = _me(c)
    if not cover.can_set(jimmy, p):
        raise HTTPException(404)
    form = {k: str(v) for k, v in (await req.form()).items()}
    msg = cover.act(jimmy, p, form)
    return RedirectResponse(f"/t/{c}/cover?msg={quote(msg[:400])}", status_code=303)


@app.get("/t/{c}/people", response_class=HTMLResponse)
def people_page(c: str, msg: str = "", role: str = "", loc: str = "") -> str:
    """People and their role profiles (Marc, Dec 11). The board link views;
    a manager's or owner's own code edits."""
    from . import people, search
    snap, name = _who(c)
    if name == board.BOARD:
        return people.render(jimmy, snap, None, f"/t/{c}", role_f=role, loc_f=loc)
    p = snap.person(name)
    if not search.can_edit(jimmy, p):
        raise HTTPException(404)
    return people.render(jimmy, snap, p, f"/t/{c}", msg, role_f=role, loc_f=loc)


@app.post("/t/{c}/people")
async def people_save(c: str, req: Request) -> Response:
    from urllib.parse import quote
    from . import people, search
    snap, p = _me(c)
    if not search.can_edit(jimmy, p):
        raise HTTPException(404)
    form = await req.form()
    who = snap.person(str(form.get("who", "")))
    if who is None or who.kind != "team":
        raise HTTPException(404)
    if form.get("action") == "morning_time":  # managers and owners (Marc, Dec 21)
        from . import teamtexts
        msg = teamtexts.set_morning(jimmy, who, p, str(form.get("hour", "")))
        return RedirectResponse(f"/t/{c}/people?msg={quote(msg)}", status_code=303)
    if form.get("action") == "prompt_perm":  # Ask Jimmy: owners only
        from . import askjimmy
        try:
            msg = askjimmy.set_permission(jimmy, who, p, str(form.get("on")) == "1")
        except PermissionError:
            raise HTTPException(404)
        return RedirectResponse(f"/t/{c}/people?msg={quote(msg)}", status_code=303)
    msg = people.save(jimmy, who, p, str(form.get("title", "")), [str(x) for x in form.getlist("focus")],
                      str(form.get("notes", "")),
                      [str(x) for x in form.getlist("inspects")] if form.get("inspects_form") else None)
    return RedirectResponse(f"/t/{c}/people?msg={quote(msg)}", status_code=303)


@app.get("/t/{c}/auction", response_class=HTMLResponse)
def auction_list(c: str, sale: str = "") -> str:
    """Printable list of cars going to the auction (any team member or the board link)."""
    from datetime import date as _date
    from . import auction
    snap, name = _who(c)
    p = snap.person(name)
    if name != board.BOARD and (p is None or p.kind != "team"):
        raise HTTPException(404)
    try:
        day = _date.fromisoformat(sale) if sale else None
    except ValueError:
        day = None
    from . import training
    page_ = auction.render(jimmy, snap, day, f"/t/{c}" if name != board.BOARD else "", csv_base=f"/t/{c}",
                           edit=name != board.BOARD and _runorder.can_edit(jimmy, p))
    page_ = dashboard.cardify(page_).replace("</style>", auction.PHONE_CSS + "</style>", 1)  # phones: one card per car
    return page_.replace("<main>", "<main><div class=noprint>" + training.slim_link("auction", "the auction list") + "</div>", 1)


@app.get("/t/{c}/auction/videos.csv")
def auction_videos_csv(c: str, sale: str = "") -> Response:
    """Every car on the sale with its public walkaround link (Marc: export the URLs)."""
    from datetime import date as _date
    from . import auction, walkaround
    snap, name = _who(c)
    p = snap.person(name)
    if name != board.BOARD and (p is None or p.kind != "team"):
        raise HTTPException(404)
    try:
        day = _date.fromisoformat(sale) if sale else auction.sale_for(jimmy)
    except ValueError:
        day = auction.sale_for(jimmy)
    return Response(walkaround.csv_for(jimmy, _runorder.cars(jimmy, snap, day)[0]), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="walkaround-videos-{day:%Y-%m-%d}.csv"'})


@app.get("/t/{c}/vendors", response_class=HTMLResponse)
def vendor_scorecard(c: str, days: int = 90) -> str:
    """Vendor scorecard: board link (partners) or a manager's/owner's own link."""
    from . import scorecard, search
    snap, name = _who(c)
    if name == board.BOARD:
        return scorecard.render(jimmy, snap, days, f"/t/{c}/vendors")
    p = snap.person(name)
    if not search.can_edit(jimmy, p):
        raise HTTPException(404)
    return scorecard.render(jimmy, snap, days, f"/t/{c}/vendors", me=c)


@app.get("/t/{c}/map", response_class=HTMLResponse)
def inventory_map(c: str) -> str:
    snap, name = _who(c)
    if name != board.BOARD:
        raise HTTPException(404)
    return carmap.render(jimmy, snap)




@app.post("/t/{c}/act")
async def my_action(c: str, req: Request) -> Response:
    _, p = _me(c)
    fields, files_by = await _multipart(req)
    msg = todo.act(jimmy, p, fields.get("task", ""), fields.get("action", ""), fields, files_by)
    from urllib.parse import quote
    if fields.get("car"):  # tapped on the one-car view: back there (which returns to the list once it's empty)
        return RedirectResponse(f"/t/{c}/car/{quote(fields['car'], safe='')}?msg={quote(msg[:300])}", status_code=303)
    return RedirectResponse(f"/t/{c}?msg={quote(msg[:300])}", status_code=303)


@app.post("/t/{c}/insurance")
async def my_insurance(c: str, req: Request) -> Response:
    """A vendor uploads their certificate of insurance from their to-do page (agreement.py)."""
    from . import agreement
    _, p = _me(c)
    if p is None or p.kind != "vendor":
        raise HTTPException(404)
    form = await req.form()
    f = form.get("coi")
    blob = await f.read() if hasattr(f, "read") else b""
    ok, msg = agreement.add_coi(jimmy, p.name, blob, getattr(f, "content_type", "") or "",
                                getattr(f, "filename", "") or "", str(form.get("coi_expires", "")), f"{p.name} (to-do page)")
    from urllib.parse import quote
    return RedirectResponse(f"/t/{c}?msg={quote(msg[:300])}", status_code=303)


@app.get("/t/{c}/photo/{photo_id}")
def my_photo(c: str, photo_id: int) -> Response:
    snap, p = _me(c)
    row = next((x for x in jimmy.db.photos() if x["id"] == photo_id), None)
    found = snap.step(row["step_id"]) if row else None
    if not row or (p.kind == "vendor" and (not found or found[1].vendor != p.name)):
        raise HTTPException(404)
    return Response(jimmy.photo_store.get(row["storage_key"]), media_type=row["content_type"])


@app.get("/t/{c}/file/est:{est_id}")
def my_estimate_file(c: str, est_id: int) -> Response:
    _, p = _me(c)
    est = next(iter(jimmy.db.estimates(id=[est_id])), None)
    if not est or not est["file_key"] or (p.kind == "vendor" and est["vendor"] != p.name):
        raise HTTPException(404)
    ctype = "application/pdf" if est["file_key"].endswith(".pdf") else "image/jpeg"
    return Response(jimmy.photo_store.get(est["file_key"]), media_type=ctype)


from . import dashboard  # noqa: E402  owner and manager dashboard: /dashboard (sign in by emailed code)

dashboard.register(app, jimmy)

from . import training  # noqa: E402  public training videos: /training/team, /training/vendors

training.register(app, jimmy)

from . import watchstats  # noqa: E402  watch stats on those videos: POST /training/watch (Reports > Training video views)

watchstats.register(app, jimmy)

from . import overview  # noqa: E402  public "What Jimmy does": /about (team) and /about/vendors

overview.register(app, jimmy)


@app.post("/admin/rotate-link")
async def admin_rotate_link(req: Request) -> dict:
    """If someone's page link leaks: gives them a new one; the old one stops working."""
    _admin(req)
    name = (await req.json()).get("name", "")
    if name == "board":
        todo.rotate(jimmy.db, board.BOARD)
        return {"name": name, "link": board.link(jimmy)}
    if not jimmy.k.snapshot().person(name):
        raise HTTPException(404)
    todo.rotate(jimmy.db, name)
    return {"name": name, "link": todo.page_link(jimmy.cfg, name, jimmy.db)}


@app.post("/admin/deploy-report")
async def deploy_report(req: Request) -> dict:
    """The nightly deploy (scripts/render_deploy.py) reports here: kept in the History log, and a
    text/email alert to the alert contacts when an update failed or was rolled back."""
    _admin(req)
    data = await req.json()
    ok, text = bool(data.get("ok")), str(data.get("text") or "")[:600]
    jimmy.db.log("deploy_report", ok=ok, text=text)
    if not ok:
        jimmy.alert(f"update problem: {text}"[:300])
    return {"ok": True}


@app.post("/admin/roadmap")
async def admin_roadmap(req: Request) -> dict:
    """GitHub sends docs/roadmap.md here when a change to it is merged, so the page needs no release (roadmap.py)."""
    _admin(req)
    from . import roadmap
    data = await req.json()
    changed, wrong = roadmap.publish(jimmy, str(data.get("text") or ""), str(data.get("sha") or ""))
    if wrong:
        raise HTTPException(422, "; ".join(wrong[:5]))
    return {"ok": True, "changed": changed}


@app.get("/admin/links")
def admin_links(req: Request) -> dict:
    """Everyone's permanent page link, plus the recon board link (admin only)."""
    _admin(req)
    snap = jimmy.k.snapshot()
    out = {p.name: todo.page_link(jimmy.cfg, p.name, jimmy.db) for p in snap.team + snap.vendors}
    out["(recon board)"] = board.link(jimmy)
    out["(inventory map)"] = carmap.link(jimmy)
    return out


@app.post("/admin/run")
def admin_run(req: Request) -> dict:
    _admin(req)
    r = jimmy.run()
    return {"sent": r.sent, "writes": r.kintone_writes, "errors": r.errors, "halted": r.halted}
