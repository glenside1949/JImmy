"""Always-on web service (Render): receives texts and emails, health check."""
from __future__ import annotations

import base64
import hmac
from datetime import timedelta

import httpx
from fastapi import FastAPI, HTTPException, Request, Response

from .channels import twilio_signature_ok
from .util import in_business_hours, utcnow
from .wiring import build

app = FastAPI(title="Jimmy")
jimmy = build()
EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'


def _admin(req: Request) -> None:
    tok = jimmy.cfg.admin_token
    if not tok or not hmac.compare_digest(req.headers.get("x-admin-token", ""), tok):
        raise HTTPException(403)


@app.get("/health")
def health() -> dict:
    jimmy.db.ping()
    ends = jimmy.db.events("run_end")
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
            "halted": jimmy.db.get("halted") == "1", "test_mode": jimmy.cfg.test_mode}


@app.post("/twilio/sms")
async def twilio_sms(req: Request) -> Response:
    form = dict((await req.form()).items())
    params = {k: str(v) for k, v in form.items()}
    if jimmy.cfg.twilio_auth_token:
        url = jimmy.cfg.public_base_url.rstrip("/") + "/twilio/sms"
        if not twilio_signature_ok(jimmy.cfg.twilio_auth_token, url, params, req.headers.get("x-twilio-signature", "")):
            raise HTTPException(403, "bad signature")
    media = []
    n = int(params.get("NumMedia", "0") or 0)
    if n:
        with httpx.Client(auth=(jimmy.cfg.twilio_account_sid, jimmy.cfg.twilio_auth_token),
                          follow_redirects=True, timeout=30) as c:
            for i in range(n):
                r = c.get(params[f"MediaUrl{i}"])
                if r.status_code == 200:
                    media.append((r.content, params.get(f"MediaContentType{i}", "image/jpeg")))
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
    media = []
    for a in data.get("Attachments", []) or []:
        ctype = a.get("ContentType", "")
        if ctype.startswith("image/") or ctype == "application/pdf":
            media.append((base64.b64decode(a.get("Content", "")), ctype))
    jimmy.handle_inbound("email", sender, body, media)
    return {"ok": True}


@app.post("/admin/run")
def admin_run(req: Request) -> dict:
    _admin(req)
    r = jimmy.run()
    return {"sent": r.sent, "writes": r.kintone_writes, "errors": r.errors, "halted": r.halted}
