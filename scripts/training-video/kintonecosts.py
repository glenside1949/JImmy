"""Billing video "Entering costs now that Kintone's are in Jimmy" (Marc, Dec 21: "a new billing video on how to
enter the costs now that we brought the old ones in from Kintone"). Sample data only.

Run from the work folder:  PYTHONPATH=$R python $S/kintonecosts.py   -> html/*.html + plan.json, then  node $S/maildesk.js
(maildesk.js films any html/ + plan.json). Words in scenes.py KINTONECOSTS.
"""
import base64
import io
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

os.environ["JIMMY_READ_ONLY"] = "0"
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from jimmy import carpage, costs as C, dashboard, kintonecosts as K, onboarding  # noqa: E402
from jimmy.brain import FakeBrain  # noqa: E402
from jimmy.channels import FakeEmail, FakeSms, Outbox  # noqa: E402
from jimmy.config import Config  # noqa: E402
from jimmy.dashboard import cookie_for  # noqa: E402
from jimmy.db import DB  # noqa: E402
from jimmy.engine import Jimmy  # noqa: E402
from jimmy.kintone import FakeKintone  # noqa: E402
from jimmy.models import Person  # noqa: E402

R = os.environ.get("R") or os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
tmp = tempfile.mkdtemp()
clock = [datetime(2026, 12, 21, 10, 5, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)]
cfg = Config()
cfg.read_only = False
cfg.database_url = f"sqlite:///{tmp}/j.db"
cfg.photo_local_dir = tmp + "/ph"
cfg.public_base_url = "https://jimmy.example.com"
cfg.owner_emails = []
cfg.dispatcher = ""
cfg.backup_local_dir = tmp + "/b"
cfg.backup_bucket = ""
cfg.test_mode = False
cfg.allow_list = []
cfg.team_batching = False
db = DB(cfg.database_url)
db.create_all()
k = FakeKintone.from_file(os.path.join(R, "tests", "fixtures", "kintone_sample.json"))
for i, p in enumerate(k.team):
    p.email = p.email or f"person{i}@example.com"
k.team.append(Person(id="t20", name="Bea Billing", kind="team", role="Billing", mobile="717-555-0220",
                     email="bea@example.com", tags={"Billing": ["All"]}))
for c in k.cars:  # stock = last 6 of the VIN everywhere (Marc)
    if len(c.stock) == 4:
        c.stock = "25" + c.stock
        c.vin = c.vin[:-6] + c.stock
    if c.status != "SOLD":
        c.status = "IN STOCK"
car = {c.stock: c for c in k.cars}
# What Kintone's Vehicle Costing boxes held at the cutoff (Thu 12/17), with the vendor fields next to them
car["254821"].details = {**(car["254821"].details or {}), "TRANSPORT": "225", "Transport_Vendor": "Ace Transport",
                         "PARTS": "1,180.50", "Parts_Vendor": "Keystone Parts", "DETAIL": "150", "Credit_Card": "64.10"}
car["254800"].details = {**(car["254800"].details or {}), "SERVICE": "410", "Service_Vendor": "Main Street Auto",
                         "TRANSPORT": "175", "Transport_Vendor": "Ace Transport"}
car["254790"].details = {**(car["254790"].details or {}), "BODY": "900", "Body_Vendor": "Keystone Collision",
                         "PDR": "125"}
sms, email = FakeSms(), FakeEmail()
j = Jimmy(cfg, db, k, Outbox(cfg, db, sms, email, k), FakeBrain(), now=lambda: clock[0])
j.sms, j.email = sms, email
for who in ("Bea Billing", "Ben Catanese"):
    for tour in ("team", "dashboard"):
        onboarding.mark_done(j, tour, who)


def paper(lines, title, w=560, h=640):
    im = Image.new("RGB", (w, h), (252, 252, 249))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, w, 90), fill=(200, 70, 20))
    d.text((30, 25), title, fill="white", font_size=36)
    for i, t in enumerate(lines):
        d.text((30, 130 + i * 44), t, fill=(30, 30, 30), font_size=26)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=85)
    return b.getvalue()


os.makedirs("media", exist_ok=True)
rec = paper(["Store 4412   12/21/2026", "Wiper blades 22in   2 x 21.99", "Headlight bulb H11        24.99", "",
             "TOTAL              68.97", "VISA ....1842"], "AUTO PARTS PLUS")
open("media/receipt.jpg", "wb").write(rec)
DATA = "data:image/jpeg;base64," + base64.b64encode(rec).decode()

app = FastAPI()
dashboard.register(app, j)
c = TestClient(app, base_url="https://testserver")
os.makedirs("html", exist_ok=True)
plan = {}
PHONE = re.compile(r"\(?\b\d{3}\)?[ .-]\d{3}-\d{4}\b")


def dash(who, path):
    c.cookies.set(dashboard.COOKIE, cookie_for(j, who))
    html = c.get(path).text
    html = re.sub(r"/dashboard/(costs/receipt|car/[^']+/cost)/\d+", DATA, html)  # the receipt photo shows when filmed from a file
    return PHONE.sub("Jimmy", html)  # Marc: no phone numbers in the videos


def carp(stock):
    return "/dashboard" + carpage.path(cfg, j.k.snapshot().car(car[stock].id))


def save(name, html, **how):
    open(f"html/{name}.html", "w").write(html)
    plan[name] = dict(desk=True, **how)


def ids(stock, **match):
    return [x["id"] for x in C.lines(j, car[stock].id) if all(x[k] == v for k, v in match.items())]


BEA, BEN = "bea@example.com", "ben@example.com"
# 1. The owner's page before the import, and after
save("kc_owner", dash(BEN, "/dashboard/costs/kintone"), top=True,
     hl=[".kco > div.card:nth-of-type(2)", ".kco > div.card:last-child table tr:last-child"])
K.run(j, j.k.snapshot(), "Ben Catanese")
# 2. On the car: one line per box, paid to Kintone's vendor
kin = ids("254821", source="Kintone")
save("kc_car", dash(BEA, carp("254821")), at="#costs",
     hl=["#costs + .cst .boxes", "#costs + .cst table"])
save("kc_total", dash(BEA, carp("254821")), at="#costs",
     hl=[f"#c{kin[1]} td:nth-child(3)", f"#c{kin[1]} td:nth-child(6)"])
save("kc_list", dash(BEA, "/dashboard/costs"), at=".cst table",
     hl=[".cst table tr:nth-child(2)", ".cst table tr:nth-child(2) td:nth-child(6)"])
# 3. A new receipt from today: Costs page rows
save("kc_rows", dash(BEA, "/dashboard/costs"), at="form .row",
     select={"select[name=kind_0]": "Parts", "select[name=paid_by_0]": C.CREDIT_CARD},
     type={"input[name=car_0]": "254821", "input[name=paid_to_0]": "Auto Parts Plus", "input[name=amount_0]": "68.97",
           "input[name=note_0]": "Wiper blades, headlight bulb"},
     files={"input[name=receipt_0]": "media/receipt.jpg"},
     hl=["form .row:first-of-type", "form .row:first-of-type input[name=on_0]"])
C.add(j, j.k.snapshot().car(car["254821"].id), "Bea Billing",
      {"kind": "Parts", "paid_by": C.CREDIT_CARD, "paid_to": "Auto Parts Plus", "amount": "68.97", "on": "2026-12-21",
       "note": "Wiper blades, headlight bulb"}, receipt=(rec, "image/jpeg"), source="costs page")
new = ids("254821", paid_to="Auto Parts Plus")[0]
save("kc_after", dash(BEA, carp("254821")), at="#costs", hl=["#costs + .cst .boxes", f"#c{new}"])
# 4. A late bill for work before the cutoff that never made it into Kintone
save("kc_late", dash(BEA, "/dashboard/costs"), at="form .row",
     select={"select[name=kind_0]": "Service", "select[name=paid_by_0]": C.VENDOR_BILL},
     type={"input[name=car_0]": "254800", "input[name=paid_to_0]": "Main Street Auto", "input[name=amount_0]": "95.00",
           "input[name=on_0]": "2026-12-15", "input[name=note_0]": "Battery test and terminals, 12/15"},
     hl=["form .row:first-of-type input[name=on_0]", "form .row:first-of-type"])
svc = ids("254800", source="Kintone", kind="Service")[0]
save("kc_check", dash(BEA, carp("254800")), at="#costs", hl=[f"#c{svc}", "#costs + .cst .boxes"])
C.add(j, j.k.snapshot().car(car["254800"].id), "Bea Billing",
      {"kind": "Service", "paid_by": C.VENDOR_BILL, "paid_to": "Main Street Auto", "amount": "95", "on": "2026-12-15",
       "note": "Battery test and terminals, 12/15"}, source="costs page")
late = ids("254800", paid_to="Main Street Auto", source="costs page")[0]
save("kc_late_saved", dash(BEA, carp("254800")), at="#costs", hl=[f"#c{late}", "#costs + .cst .boxes"])
# 5. A Kintone amount that's wrong: an owner fixes the box in Kintone and presses Import again
car["254821"].details["PARTS"] = "1,080.50"
save("kc_fix", dash(BEN, "/dashboard/costs/kintone"), top=True,
     hl=[".kco > div.card:nth-of-type(2) button", ".kco small.chg"])
K.run(j, j.k.snapshot(), "Ben Catanese")
old = next(x["id"] for x in C.lines(j, car["254821"].id) if x["status"] == "void")
save("kc_swapped", dash(BEA, carp("254821")), at="#costs", hl=[f"#c{old}", "#costs + .cst .boxes"])
json.dump(plan, open("plan.json", "w"), indent=1)
print("shots:", len(plan), [(x["id"], x["kind"], x["amount"], x["status"]) for x in C.lines(j)])
