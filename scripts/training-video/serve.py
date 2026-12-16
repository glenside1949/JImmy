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
    def details(self, uid): return {}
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
for name, email in (("Keystone Collision", "office@keystone.example.com"), ("Dee Detail", "dee@example.com")):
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
