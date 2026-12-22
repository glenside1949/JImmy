import os, sys, re
os.environ["JIMMY_ASK_FAKE"]="1"
os.environ.pop("ANTHROPIC_API_KEY", None)
from jimmy import mockup, cover
for t in mockup.TEAM:
    if t["name"] == "Dee Detail": t["role"] = "Staff"
cover.set_cover = lambda *a, **k: None
# Glenside's stock number is always the last 6 of the VIN (Marc, Dec 15): make the sample match
for c in mockup.CARS:
    c["stock"] = str(250000 + int(c["stock"]))
    c["vin"] = "1HGCV1F3" + "0KA" + c["stock"]
# EMAIL_VENDOR=1: the sample vendor works by email, no mobile (the email-only vendor video, Marc Dec 18).
# Dealerships use a generic service email.
EMAIL_VENDOR = os.environ.get("EMAIL_VENDOR") == "1"
if EMAIL_VENDOR:
    for v in mockup.VENDORS:
        if v["name"] == "Keystone Collision":
            v["mobile"], v["email"] = "", "service@keystone.example.com"
from jimmy.dashboard_mock import sample
keep = sample()
j = keep["j"]; j.ask_sync = True
import jimmy.wiring as w
w.build = lambda *a, **k: j
import jimmy.app as A
from jimmy import todo, consent, agreement, welcome
from jimmy.ask_mock import phone_html
from fastapi.responses import HTMLResponse
import uvicorn, json
port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
base = "https://jimmy.glensideauto.com"
j.cfg.public_base_url = base
snap = j.k.snapshot()
marc = snap.person("Marc Rubino")
j.cfg.read_only = False
# Walkaround videos: a stand-in Cloudflare so the final inspection shows the record button (nothing leaves this machine;
# capture_process.js answers the phone's upload itself)
class FakeStream:
    n = 0
    def start(self, size, name):
        FakeStream.n += 1; uid = f"{FakeStream.n:032x}"
        return f"https://upload.videodelivery.net/tus/{uid}", uid
    def details(self, uid): return {"readyToStream": True}
    def delete(self, uid): pass
j.stream = FakeStream()
j.cfg.cf_account_id, j.cfg.cf_stream_token = "sample", "sample"
agreement.approve(j, marc)
for p in snap.team: 
    if p.name == "Dee Detail": p.email = "dee@example.com"
codes = {}
for p in list(snap.team) + list(snap.vendors):
    codes[p.name] = todo.code(j.cfg, p.name, j.db)
mails = {}
for name, email in (("Keystone Collision", "service@keystone.example.com" if EMAIL_VENDOR else "office@keystone.example.com"),
                    ("Dee Detail", "dee@example.com")):
    p = snap.person(name)
    r = consent.new_request(j, p, "email", email, "Marc Rubino", via="welcome", parts=agreement.parts_for(j, p, True))
    r["status"] = "sent"
    consent._save_request(j.db, r)
    url = consent.link(j, r["token"])
    s, t, h = welcome.compose(j, p, "Marc Rubino", url, agreement="agreement" in r["parts"])
    mails[name] = (s, h, url)
    codes[name + " consent"] = r["token"]
json.dump(codes, open("codes.json", "w"), indent=1)
# the first-time tour (onboarding.py) would pop over every first page: mark it seen; capture.js films it with #tour
from jimmy import onboarding
for p in list(snap.team) + list(snap.vendors) + [type("P", (), {"name": n})() for n in ("Nick Inspector", "Ray Final", "Bucks Glass Co")]:
    for kind in ("team", "vendors", "dashboard"):
        onboarding.mark_done(j, kind, p.name)

@A.app.get("/preview/mail/{name}", response_class=HTMLResponse)
def mail(name: str):
    s, h, _ = mails[name]
    h = h.replace(base + "/training/", "/training/")  # the video poster, from this sample server
    return ("<!doctype html><meta name=viewport content='width=device-width'><body style='margin:0;font-family:system-ui;background:#fff'>"
            "<div style='padding:12px 14px;border-bottom:1px solid #ddd;background:#f6f6f6;font-size:14px'>"
            f"<div style='color:#666'>From: Jimmy at Glenside Auto</div><b style='font-size:16px'>{s}</b></div>{h}</body>")

CONVOS = {}
MAILBOX = {}
@A.app.get("/preview/inbox/{key}", response_class=HTMLResponse)
def inbox(key: str):
    """An email thread as it looks in a phone's mail app (the email-only vendor video)."""
    from html import escape as e
    msgs = MAILBOX.get(key, {"subject": "", "msgs": []})
    css = ("body{margin:0;background:#fff;font-family:-apple-system,system-ui,sans-serif;color:#111}"
           ".top{display:flex;justify-content:space-between;padding:14px 16px;color:#0b5cd5;font-size:16px;border-bottom:1px solid #e5e5e5}"
           "h1{font-size:21px;margin:14px 16px 6px;line-height:1.25}.m{border-top:1px solid #eee;padding:12px 16px}"
           ".h{display:flex;gap:10px;align-items:center;margin-bottom:8px}.av{width:38px;height:38px;border-radius:50%;flex:none;"
           "display:flex;align-items:center;justify-content:center;font-weight:700;color:#fff}.j{background:#c62828}.me{background:#5b6b7f}"
           ".n{font-weight:600;font-size:15px}.t{font-size:13px;color:#888}.b{font-size:15.5px;line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere}"
           ".b a{color:#0b5cd5}.att{display:inline-block;margin-top:8px;padding:6px 10px;border:1px solid #ddd;border-radius:8px;font-size:13px;color:#444}")
    def link(t):
        return re.sub(r"(https?://[^ <\n]+)", lambda m: f"<a>{m.group(1)}</a>", e(t))
    body = "".join(
        f"<div class=m><div class=h><span class='av {'me' if who == 'me' else 'j'}'>{'K' if who == 'me' else 'J'}</span>"
        f"<div><div class=n>{'Keystone Collision' if who == 'me' else 'Jimmy at Glenside Auto'}</div><div class=t>"
        f"{'to Jimmy' if who == 'me' else 'to service@keystone.example.com'} · {e(when)}</div></div></div>"
        f"<div class=b>{link(text)}</div>" + "".join(f"<span class=att>&#128206; {e(a)}</span> " for a in att) + "</div>"
        for who, when, text, *rest in msgs["msgs"] for att in [rest[0] if rest else []])
    return (f"<!doctype html><meta name=viewport content='width=device-width'><style>{css}</style>"
            f"<div class=top><span>&lsaquo; Inbox</span><span>Reply</span></div><h1>{e(msgs['subject'])}</h1>{body}")

@A.app.post("/preview/inbox/{key}")
async def setinbox(key: str, req: A.Request):
    MAILBOX[key] = json.loads(await req.body())
    return {"ok": True}

@A.app.get("/preview/phone/{key}", response_class=HTMLResponse)
def phone(key: str):
    return phone_html(j, CONVOS.get(key, []), "Text message")

@A.app.post("/preview/phone/{key}")
async def setphone(key: str, req: A.Request):
    CONVOS[key] = [tuple(x) for x in json.loads(await req.body())]
    return {"ok": True}

@A.app.post("/preview/run")
async def run(req: A.Request):
    code = (await req.body()).decode()
    ns = {"j": j, "snap": j.k.snapshot(), "keep": keep}
    exec(code, ns)
    return {"out": str(ns.get("out", ""))}

print("READY", flush=True)
uvicorn.run(A.app, host="127.0.0.1", port=port, log_level="warning")
