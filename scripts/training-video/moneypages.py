"""Feature videos for the Dec 21 money pages (Marc, Dec 21: "make videos for each of the pages"):
Cars > Purchase ARB (arbitration.py, arbimport.py), Cars > Sales ARB (salearb.py) and the car page's
"Purchase and floor plan" card (carmoney.py). Sample data only (made-up cars, people and amounts).

Run from an empty work folder for each video:
    PYTHONPATH=$R python $S/moneypages.py purchasearb && node $S/maildesk.js     # html/ -> shots/ + meta.json
    (or salesarb, carmoney)
Words in scenes.py PURCHASEARB, SALESARB, CARMONEY.
"""
import base64
import io
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

os.environ["JIMMY_READ_ONLY"] = "0"
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from jimmy import arbimport, arbitration as A, carmoney as M, dealjacket as D, carpage, dashboard, onboarding, salearb as S  # noqa: E402
from jimmy.brain import FakeBrain  # noqa: E402
from jimmy.channels import FakeEmail, FakeSms, Outbox  # noqa: E402
from jimmy.config import Config  # noqa: E402
from jimmy.dashboard import cookie_for  # noqa: E402
from jimmy.db import DB  # noqa: E402
from jimmy.engine import Jimmy  # noqa: E402
from jimmy.kintone import FakeKintone  # noqa: E402
from jimmy.models import Car, Person  # noqa: E402

WHICH = sys.argv[1] if len(sys.argv) > 1 else "purchasearb"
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
k.team += [
    Person(id="t20", name="Bea Billing", kind="team", role="Billing", mobile="717-555-0220", email="bea@example.com",
           tags={"Billing": ["All"]}),
    Person(id="t21", name="Kate Claims", kind="team", role="Staff", mobile="717-555-0221", email="kate@example.com",
           tags={"Arbitration": ["All"]}),
    Person(id="t22", name="Rick Returns", kind="team", role="Staff", mobile="717-555-0222", email="rick@example.com",
           tags={"Sale ARB": ["All"]}),
]
for c in k.cars:  # stock = last 6 of the VIN everywhere (Marc)
    if len(c.stock) == 4:
        c.stock = "25" + c.stock
        c.vin = c.vin[:-6] + c.stock
    if c.status != "SOLD":
        c.status = "IN STOCK"
SRC = {"254821": ("Manheim PA", "Ben Catanese", 16400), "254790": ("JL Freed", "Ben Catanese", 9850),
       "254800": ("Manheim PA", "Marc Rubino", 18900), "254810": ("ADESA PA", "Ben Catanese", 8200),
       "254830": ("Manheim PA", "Marc Rubino", 17350), "254840": ("JL Freed", "Ben Catanese", 6100)}
for c in k.cars:
    if c.stock in SRC:
        c.source, c.buyer, c.purchase_price = SRC[c.stock]
EXTRA = [("1C4RJFAG5KC251936", "2019", "Jeep", "Grand Cherokee", "Manheim PA", "Marc Rubino", 21400),
         ("2T1BURHE0JC251877", "2018", "Toyota", "Corolla", "ADESA PA", "Ben Catanese", 10900),
         ("1FTEW1EP6KF251702", "2019", "Ford", "F-150", "Manheim PA", "Ben Catanese", 24750),
         ("5NPE24AF4HH251655", "2017", "Hyundai", "Sonata", "JL Freed", "Marc Rubino", 7300)]
for i, (vin, y, mk, md, src, buyer, price) in enumerate(EXTRA):
    k.cars.append(Car(id=f"x{i}", stock=vin[-6:], vin=vin, year=y, make=mk, model=md, source=src, buyer=buyer,
                      purchase_price=price, purchase_date=date(2026, 11, 20 + i)))
car = {c.stock: c for c in k.cars}
sms, email = FakeSms(), FakeEmail()
j = Jimmy(cfg, db, k, Outbox(cfg, db, sms, email, k), FakeBrain(), now=lambda: clock[0])
j.sms, j.email = sms, email
for who in ("Bea Billing", "Ben Catanese", "Kate Claims", "Rick Returns"):
    for tour in ("team", "dashboard"):
        onboarding.mark_done(j, tour, who)

app = FastAPI()
dashboard.register(app, j)
c = TestClient(app, base_url="https://testserver")
os.makedirs("html", exist_ok=True)
os.makedirs("media", exist_ok=True)
plan = {}
PHONE = re.compile(r"\(?\b\d{3}\)?[ .-]\d{3}-\d{4}\b")
BEN, BEA, KATE, RICK = "ben@example.com", "bea@example.com", "kate@example.com", "rick@example.com"


def snap():
    return j.k.snapshot()


def scar(stock):
    return snap().car(car[stock].id)


def dash(who, path, inline=None):
    c.cookies.set(dashboard.COOKIE, cookie_for(j, who))
    html = c.get(path).text
    for pat, data in (inline or {}).items():
        html = re.sub(pat, data, html)
    for kind in ("purchasearb", "salesarb", "carmoney", "dealjacket"):  # the page's own video poster, when made
        f = os.path.join(R, "jimmy", "static", "training", kind + ".jpg")
        if os.path.exists(f):
            html = html.replace(f"/training/{kind}.jpg", "data:image/jpeg;base64," + base64.b64encode(open(f, "rb").read()).decode())
    return PHONE.sub("Jimmy", html)  # Marc: no phone numbers in the videos


def carp(stock):
    return "/dashboard" + carpage.path(cfg, scar(stock))


def save(name, html, **how):
    open(f"html/{name}.html", "w").write(html)
    plan[name] = dict(desk=True, **how)


def paper(lines, title, w=560, h=720, color=(30, 60, 120)):
    im = Image.new("RGB", (w, h), (252, 252, 249))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, w, 90), fill=color)
    d.text((30, 25), title, fill="white", font_size=34)
    for i, t in enumerate(lines):
        d.text((30, 130 + i * 44), t, fill=(30, 30, 30), font_size=24)
    d.text((30, h - 60), "SAMPLE - NOT A REAL DOCUMENT", fill=(190, 40, 40), font_size=22)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=85)
    return b.getvalue()


def days_ago(n):
    return date.fromordinal(j.today().toordinal() - n).isoformat()


def purchasearb():
    s = snap()
    # history: closed ones, so the stats card has something to say
    for stock, why, sub, req, got, status in (
            ("251702", "Frame damage not announced", 40, 2500, 1800, A.RECEIVED),
            ("251655", "Miles not as announced", 55, 1200, None, A.DENIED),
            ("254840", "Engine noise, announced as no issues", 30, 900, 900, A.RECEIVED)):
        keep = clock[0]
        clock[0] = datetime.combine(date.fromisoformat(days_ago(sub + 2)), datetime.min.time(), timezone.utc).replace(hour=15)
        aid, _ = A.flag(j, s, scar(stock), "Dan Driver", why, "check-in inspection", tell=False)
        clock[0] = keep
        A.update(j, aid, "Kate Claims", {"submitted_on": days_ago(sub), "requested": str(req),
                                         "received": str(got or ""), "received_on": days_ago(sub - 12) if got else "",
                                         "status": status, "note": "Auction answered."})
    # open ones
    keep = clock[0]
    clock[0] = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
    a2, _ = A.flag(j, s, scar("254810"), "Ben Catanese", "Title says flood, announced clean", "car page", tell=False)
    A.update(j, a2, "Kate Claims", {"submitted_on": days_ago(9), "requested": "3,000",
                                    "note": "Sent the title copy and photos to ADESA."})
    clock[0] = keep
    ph = [(paper(["Check-in 12/21", "Front bumper cracked", "Frame rail kinked", "(sample photo)"], "CHECK-IN PHOTO",
                 color=(120, 30, 30)), "image/jpeg")]
    a1, _ = A.flag(j, s, scar("254830"), "Dee Detail", "Frame damage at the front, CR said no frame damage",
                   "check-in inspection", photos=ph, tell=False)
    # Kintone says ARB requested on another car (not on the list yet)
    car["251936"].purchase = {**(car["251936"].purchase or {}), "arb_requested": "12/18/2026",
                              "arb_notes": "Check engine light, CR said none", "arb_adjust": "750"}
    save("pa_top", dash(BEN, "/dashboard/arbitration"), top=True,
         hl=[".arb > div.card:nth-of-type(1) .tot", ".arb > div.card:nth-of-type(1) h3"])
    save("pa_role", dash(BEN, "/dashboard/arbitration"), at=".arb > div.card:nth-of-type(2)",
         hl=[".arb > div.card:nth-of-type(2) p:last-child"])
    save("pa_new", dash(KATE, "/dashboard/arbitration"), at=f"#a{a1}",
         hl=[f"#a{a1} summary", f"#a{a1} .grid"])
    save("pa_submit", dash(KATE, "/dashboard/arbitration"), at=f"#a{a1}",
         type={f"#a{a1} input[name=submitted_on]": "2026-12-21", f"#a{a1} input[name=requested]": "2,200",
               f"#a{a1} textarea[name=note]": "Sent CR, check-in photos and frame photos to Manheim."},
         hl=[f"#a{a1} input[name=submitted_on]", f"#a{a1} input[name=requested]"])
    A.update(j, a1, "Kate Claims", {"submitted_on": "2026-12-21", "requested": "2200",
                                    "note": "Sent CR, check-in photos and frame photos to Manheim."})
    save("pa_submitted", dash(KATE, "/dashboard/arbitration"), at=f"#a{a1}",
         hl=[f"#a{a1} summary", f"#a{a1} .notes, #a{a1} ul"])
    save("pa_kintone", dash(BEN, "/dashboard/arbitration"), at="form:has(input[value=kintone_all])",
         hl=["div.card:has(input[value=kintone_all]) table tr:nth-child(2)", "form:has(input[value=kintone_all]) button"])
    csv_txt = ("Stock Number,Purchase ARB Requested,Purchase ARB Notes,Requested Adjustment,Kevin ARB Notes,"
               "Purchase ARB Completion Date\n"
               "251877,12/15/2026,Transmission slipping,1500,Auction asked for a video,\n")
    open("media/purchase-arb.csv", "w").write(csv_txt)
    save("pa_import", dash(BEN, "/dashboard/arbitration"), at="form[action='/dashboard/arbitration/import']",
         files={"form[action='/dashboard/arbitration/import'] input[type=file]": "media/purchase-arb.csv"},
         hl=["form[action='/dashboard/arbitration/import']"])
    arbimport.upload(j, snap(), "Ben Catanese", "purchase-arb.csv", csv_txt.encode())
    # received: money back
    A.update(j, a2, "Kate Claims", {"received": "2,400", "received_on": "2026-12-21",
                                    "note": "ADESA credited $2,400."})
    save("pa_received", dash(KATE, "/dashboard/arbitration"), at=f"#a{a2}", hl=[f"#a{a2} summary"])
    # Dec 21: the auction's emails about our claims update them by themselves (arbmail.py)
    from jimmy import inbox as I
    text = ("Hello Glenside,\n\nWe received your arbitration claim on stock 251877 (2018 Toyota Corolla). The seller "
            "has agreed to an adjustment of $1,200 to you. It will show on your next statement.\n\nADESA Arbitration")
    em = I.from_postmark({"MessageID": "pa-e1", "From": "arbitration@adesa.example",
                          "FromFull": {"Email": "arbitration@adesa.example", "Name": "ADESA Arbitration"},
                          "Subject": "Arbitration claim - stock 251877", "TextBody": text})
    j.handle_inbound("email", em["from_addr"], text.split("\n")[0], email=em)
    a3 = A.for_car(j, car["251877"].id)["id"]
    save("pa_email", dash(KATE, "/dashboard/arbitration"), at=f"#a{a3}", open=[f"#a{a3}"],
         hl=[f"#a{a3} summary", f"#a{a3} .notes, #a{a3} ul"])
    save("pa_stats", dash(BEN, "/dashboard/arbitration?range=all"), top=True,
         hl=[".arb > div.card:nth-of-type(1) .tot", ".arb > div.card:nth-of-type(1) details"],
         open=[".arb > div.card:nth-of-type(1) details"])
    save("pa_car", dash(BEN, carp("254830")), at="#arbitration", hl=["#arbitration + .card"])
    return {"a1": a1, "a2": a2}


def salesarb():
    s = snap()
    # the Kintone export: last months' claims
    head = ("Stock Number,VIN,Year,Make,Model Trim,Source,Purchase Price,Arbitration,Arbitration Notes,"
            "Arbitration Deduction,Undone Sale Charges,Sold Date,In Stock,Vehicle Location,Inventory Review Notes\n")
    rows = [
        ("251702", "1FTEW1EP6KF251702", "2019", "Ford", "F-150", "Manheim PA", "24750", "YES - BUYER WITHDREW",
         "=== UNDONE 1 === SALE: 10/30 Manheim PA BUYER: Sample Motors CLAIM: 55102 REASON: Transmission RESULT: "
         "Buyer withdrew BUYBACK 11/6 CHARGES: transport 175, CR 50, re-floor 85 TOTAL $310.00", "", "310",
         "10/30/2026", "09/28/2026", "Manheim PA", ""),
        ("251655", "5NPE24AF4HH251655", "2017", "Hyundai", "Sonata", "JL Freed", "7300", "YES - PRICE ADJUSTMENT",
         "Buyer said A/C blows warm. Gave $400.", "400", "", "11/13/2026", "10/20/2026", "", ""),
        ("254790", "1FMCU0GD2JU254790", "2018", "Ford", "Escape", "JL Freed", "9850", "YES - DENIED",
         "Buyer claimed frame damage. Manheim inspection found none.", "", "", "11/20/2026", "10/30/2026", "", ""),
    ]
    import csv as _csv
    b = io.StringIO()
    b.write(head)
    w = _csv.writer(b)
    for r in rows:
        w.writerow(r)
    blob = b.getvalue().encode()
    open("media/kintone-export.csv", "wb").write(blob)
    car["254790"].vin = "1FMCU0GD2JU254790"
    save("sa_empty", dash(BEN, "/dashboard/salearb"), at="form[action='/dashboard/salearb/import']",
         files={"form[action='/dashboard/salearb/import'] input[type=file]": "media/kintone-export.csv"},
         hl=["form[action='/dashboard/salearb/import']"])
    S.import_csv(j, snap(), "Ben Catanese", "kintone-export.csv", blob)
    # the F-150 came back, got fixed and resold lower
    rid = next(r["id"] for r in S.rows(j) if r["vin"].endswith("251702"))
    S.update(j, rid, "Rick Returns", {"sale_price": "27,900", "sale_where": "Manheim PA", "reason_type": "Mechanical",
                                      "returned_on": "2026-11-06", "repairs": "1,150", "resale_on": "2026-11-27",
                                      "resale_price": "26,800", "note": "Trans rebuilt by sample vendor, resold 11/27."})
    for tail, why in (("251655", "Mechanical"), ("254790", "Structural")):
        S.update(j, next(r["id"] for r in S.rows(j) if r["vin"].endswith(tail)), "Rick Returns", {"reason_type": why})
    # a new pending claim from last Friday's sale
    S.log_claim(j, snap(), snap().person("Rick Returns"),
                {"car": "254800", "sale_on": "2026-12-18", "sale_where": "Manheim PA", "sale_price": "21,300",
                 "buyer": "Sample Auto Group", "claim_no": "58841", "reason_type": "Structural",
                 "reason": "Buyer says the rear subframe is rusted through"})
    pid = next(r["id"] for r in S.rows(j) if r["outcome"] == S.PENDING)
    save("sa_top", dash(BEN, "/dashboard/salearb"), top=True, hl=[".sarb > div.card:nth-of-type(1) .tot"])
    save("sa_role", dash(BEN, "/dashboard/salearb"), top=True,
         hl=[".sarb > div.card:nth-of-type(1) p:last-child"])
    save("sa_month", dash(BEN, "/dashboard/salearb"), at=".sarb > div.card:nth-of-type(2)",
         hl=[".sarb > div.card:nth-of-type(2)", ".sarb .two"])
    save("sa_pending", dash(RICK, "/dashboard/salearb"), at=f"#s{pid}",
         hl=[f"#s{pid} summary", f"#s{pid} select[name=outcome]"])
    v = car["251702"].vin
    save("sa_car", dash(RICK, "/dashboard/salearb"), at=f"#v{v}", hl=[f"#v{v} > div:first-child", f"#s{rid} summary"])
    save("sa_edit", dash(RICK, "/dashboard/salearb"), at=f"#s{rid} .grid", open=[f"#s{rid}"],
         hl=[f"#s{rid} input[name=repairs]", f"#s{rid} input[name=resale_price]"])
    save("sa_outcome", dash(RICK, "/dashboard/salearb"), at=f"#s{pid}",
         select={f"#s{pid} select[name=outcome]": S.ADJUSTED},
         type={f"#s{pid} input[name=adjustment]": "650", f"#s{pid} textarea[name=note]": "Manheim agreed: $650 off, sale stands."},
         hl=[f"#s{pid} select[name=outcome]", f"#s{pid} input[name=adjustment]"])
    S.update(j, pid, "Rick Returns", {"outcome": S.ADJUSTED, "adjustment": "650",
                                      "note": "Manheim agreed: $650 off, sale stands."})
    save("sa_log", dash(RICK, "/dashboard/salearb"), at="form:has(input[name=action][value=add])",
         hl=["form:has(input[name=action][value=add])"])
    # Dec 21: the auction's arbitration emails make and update claims by themselves (arbmail.py)
    from jimmy import inbox as I
    vin = "3GCUKREC5HG251990"
    for mid, text in (("sa-e1", f"Good morning,\n\nI have a 2017 Chevrolet Silverado, VIN# {vin} being arbitrated for "
                                "transmission slipping. The vehicle is going to Manheim PA for inspection and we will "
                                "reach out with results.\n\nThanks,\nSample Claims\nArbitration Services"),
                      ("sa-e2", f"Good afternoon,\n\nThe 2017 Chevrolet Silverado, VIN# {vin} was being arbitrated "
                                "for transmission slipping. We agreed with the buyer on an adjustment of $500 to keep "
                                "this sold.\n\nThanks,\nSample Claims\nArbitration Services")):
        em = I.from_postmark({"MessageID": mid, "From": "arbitration@manheim.example",
                              "FromFull": {"Email": "arbitration@manheim.example", "Name": "Manheim Arbitration Services"},
                              "Subject": f"S--2017 Chevrolet Silverado, VIN# {vin}", "TextBody": text})
        j.handle_inbound("email", em["from_addr"], text.split("\n")[0], email=em)
        sid = next(r["id"] for r in S.rows(j, vin))
        save("sa_email" if mid == "sa-e1" else "sa_email_adj", dash(RICK, "/dashboard/salearb"), at=f"#s{sid}",
             open=[f"#s{sid}"], hl=[f"#s{sid} summary", f"#s{sid} ul, #s{sid} .notes"])
    save("sa_carpage", dash(BEN, carp("251702")), at="#salearb", hl=["#salearb + .card"])
    return {}


def carmoney():
    # the floored car: Kintone has the price and dates; NextGear gives principal + interest
    c1 = car["254830"]
    c1.purchase = {**(c1.purchase or {}), "floored_date": "2026-12-02"}
    c2 = car["254840"]
    c2.purchase = {**(c2.purchase or {}), "date_we_paid": "2026-12-08"}
    import openpyxl
    from jimmy import statements
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Exportable Inventory"
    for r in (["Exportable Inventory"], ["Date Run:  12/21/2026 07:40 AM            Floorplan Status - Approved  "],
              ["Disclaimer**"], [], ["000000 - Glenside Auto Sales"],
              ["Flooring Date", "Days on Floor", "Last Paid", "Floorplan Status", "Vehicle Status", "Vehicle Description",
               "Odometer", "VIN", "Stock #", "Title Status", "Due Date", "Source", "Principal + One Day Loan", "Fee",
               "Interest ", "Collateral Protection", "Other", "Total"],
              ["12/02/2026", 19, "", "Approved", "In Stock", "2021 Nissan Altima", 41200.0, c1.vin, c1.stock, "Auction",
               "02/01/2027", "Manheim Pennsylvania", 17350.0, 40.0, 112.85, 0.0, 0.0, 17502.85]):
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    print(statements.upload(j, snap(), "Ben Catanese", "Exportable Inventory.xlsx", b.getvalue()))
    bo = paper(["Manheim Pennsylvania", "Buyer: Glenside Auto Sales", "2021 Nissan Altima", f"VIN {c1.vin}",
                "Sale date 12/02/2026", "Price          $17,350.00", "Buy fee           $395.00",
                "Total          $17,745.00", "Paid by: Floor plan"], "BUYER'S ORDER")
    ti = paper(["CERTIFICATE OF TITLE", "2021 NISSAN ALTIMA", f"VIN {c1.vin}", "Owner: (sample)", "Lien: none",
                "", "(front)"], "TITLE", color=(40, 90, 60))
    open("media/buyers-order.jpg", "wb").write(bo)
    open("media/title.jpg", "wb").write(ti)
    save("cm_card", dash(BEA, carp("254830")), at="#money", hl=["#money + .card .kv"])
    save("cm_where", dash(BEA, carp("254830")), at="#money", hl=["#money + .card .kv .src"])
    save("cm_cash", dash(BEA, carp("254840")), at="#money", hl=["#money + .card .kv"])
    save("cm_fix", dash(BEA, carp("254830")), at="#money", open=["#money + .card details"],
         type={"#money + .card input[name=date_paid]": "2026-12-03"},
         hl=["#money + .card form.ed", "#money + .card input[name=date_paid]"])
    M.save(j, scar("254830"), "Bea Billing", {"date_paid": "2026-12-03"})
    save("cm_fixed", dash(BEA, carp("254830")), at="#money", hl=["#money + .card .kv"])
    save("cm_upload", dash(BEA, carp("254830")), at="#money + .card .docs",
         files={"#money + .card .doc:first-child input[type=file]": "media/buyers-order.jpg"},
         hl=["#money + .card .docs"])
    M.add_doc(j, scar("254830"), "Bea Billing", "buyers_order", bo, "image/jpeg", "buyers-order.jpg")
    M.add_doc(j, scar("254830"), "Bea Billing", "title", ti, "image/jpeg", "title-front.jpg")
    ids = {d["kind"]: d["id"] for d in M.docs(j, scar("254830").id)}
    inl = {}
    for kind, blob in (("buyers_order", bo), ("title", ti)):
        inl[rf"[^'\"]*/money/doc/{ids[kind]}[^'\"]*"] = "data:image/jpeg;base64," + base64.b64encode(blob).decode()
    save("cm_docs", dash(BEA, carp("254830"), inl), at="#money + .card .docs", hl=["#money + .card .docs"])
    save("cm_remove", dash(BEA, carp("254830"), inl), at="#money + .card .docs", open=["#money + .card .rm"],
         hl=["#money + .card .rm"])
    return {}


def dealjacket():
    sold = car["254700"]  # the sample's sold Prius
    sold.purchase_price = 5900
    kh = ('"Stock Number","YEAR","MAKE","MODEL & TRIM","PURCHASE TYPE","Source","Buyer","VIN","Sold Price","Sold Date",'
          '"Title Turned In","ETF or Check","Unapplied Funds","Owed","Deal Jacket Notes"\n')
    K = [("254700", "2010", "TOYOTA", "PRIUS", "CASH", "JL Freed", "Ben", sold.vin, "7,400", "12/11/2026", "12/14/2026", "", "", "7,025", ""),
         ("261448", "2020", "HONDA", "CR-V EX", "FLOORPLAN", "Manheim PA", "Marc", "5J6RW2H85LA261448", "22,600", "12/11/2026", "12/14/2026", "", "", "22,215", ""),
         ("263310", "2018", "CHEVROLET", "EQUINOX LT", "FLOORPLAN", "ADESA PA", "Ben", "2GNAXJEV7J6263310", "13,900", "12/11/2026", "", "", "", "13,560", "Title at NextGear"),
         ("258902", "2019", "KIA", "SORENTO LX", "CASH", "JL Freed", "Ben", "5XYPG4A33KG258902", "15,250", "12/4/2026", "12/7/2026", "", "", "14,890", ""),
         ("259117", "2017", "FORD", "FUSION SE", "FLOORPLAN", "Manheim PA", "Marc", "3FA6P0HD0HR259117", "9,800", "12/4/2026", "12/8/2026", "", "1,240.55", "9,465", "NextGear payoff 12/9"),
         ("255031", "2016", "NISSAN", "ROGUE SV", "CASH", "Manheim PA", "Ben", "KNMAT2MV5GP255031", "8,900", "11/20/2026", "11/23/2026", "8,560", "", "0", "Paid 11/27")]
    import csv as _csv
    b = io.StringIO()
    b.write(kh)
    w = _csv.writer(b)
    for r in K:
        w.writerow(r)
    kblob = b.getvalue().encode()
    open("media/kintone-owed.csv", "wb").write(kblob)
    save("dj_import", dash(BEA, "/dashboard/dealjacket"), top=True,
         files={"form[action='/dashboard/dealjacket/upload'] input[type=file]": "media/kintone-owed.csv"},
         hl=["form[action='/dashboard/dealjacket/upload']"])
    print(D.upload(j, snap(), "Bea Billing", "kintone-owed.csv", kblob))
    save("dj_top", dash(BEA, "/dashboard/dealjacket"), top=True, hl=[".dj .tiles", ".dj .tile:last-child"])
    save("dj_list", dash(BEA, "/dashboard/dealjacket"), at="h2", hl=["table tr:nth-child(2)", "table tr:nth-child(4)"])
    rh = ("Seller Payment Remittance Detail with Pricing,,,,,,,\n"
          "Payment Date,Payment #,Payment Type,Invoice #,Sold Date,Sale Location,Payment Location,VIN,Year,Make,Model,Trim,"
          "Sale #,Lane #,Run #,Purch Pr,Sale Fees,Parts,Labor,Sublet,Appear,Insp,Trans,Disc/ Promo,Other,Sub-Total,"
          "AR Deduct, Payment Amount ,Bill To Account #,Bill To Account Name,Sale Channel,Sale Type,Lease Account #,"
          "Arb Status,PSI Status,Title Status\n")

    def rl(vin, sold_on, price, fee, sub, pnum, inv, ymm, arb=""):
        y, mk, md = ymm
        return (f'12/18/26,{pnum},Deposit - ACH,{inv},{sold_on},MANHEIM PENNSYLVANIA,MANHEIM US,{vin},{y},{mk},{md},,57,8,51,'
                f'"{price}",{fee},,,,,,,,,"{sub}",$0.00,"{sub}",0000000,GLENSIDE AUTO SALES,Simulcast,Open,,{arb},Passed,SHIPPED\n')
    rblob = (rh + rl(sold.vin, "12/11/26", "$7,400.00", "$375.00", "$7,025.00", "20000101", "300000101", ("2010", "Toyota", "Prius"))
             + rl("5J6RW2H85LA261448", "12/11/26", "$22,600.00", "$385.00", "$22,215.00", "20000101", "300000102", ("2020", "Honda", "CR-V"))
             + rl("5XYPG4A33KG258902", "12/04/26", "$15,250.00", "$360.00", "$14,890.00", "20000101", "300000103", ("2019", "Kia", "Sorento"))
             + rl("1N4AL3AP8JC257744", "12/11/26", "$11,300.00", "$355.00", "$10,945.00", "20000101", "300000104", ("2018", "Nissan", "Altima"))
             ).encode()
    open("media/Manheim remittance 12-18.csv", "wb").write(rblob)
    save("dj_upload", dash(BEA, "/dashboard/dealjacket"), top=True,
         files={"form[action='/dashboard/dealjacket/upload'] input[type=file]": "media/Manheim remittance 12-18.csv"},
         hl=["form[action='/dashboard/dealjacket/upload']"])
    msg = D.upload(j, snap(), "Bea Billing", "Manheim remittance 12-18.csv", rblob)
    print(msg)
    from urllib.parse import quote
    save("dj_after", dash(BEA, "/dashboard/dealjacket?msg=" + quote(msg)), top=True, hl=[".flash", ".dj .tiles .tile:first-child"])
    save("dj_needs", dash(BEA, "/dashboard/dealjacket"), at="h2", hl=["h2 + .card table tr:nth-child(2)", "h2 + .card table tr:nth-child(2) form"])
    save("dj_owed", dash(BEA, "/dashboard/dealjacket"), at="h2:nth-of-type(2)",
         hl=["h2:nth-of-type(2) + .card table", "h2:nth-of-type(2) + .card table tr:has(td:nth-child(7):not(:empty))"])
    sid = next(x["id"] for x in D.sales(j) if x["stock"] == "263310")
    save("dj_sale", dash(BEA, f"/dashboard/dealjacket/{sid}"), top=True, hl=[".dj:nth-of-type(1)", "form[action$='/pay']"])
    save("dj_pay", dash(BEA, f"/dashboard/dealjacket/{sid}"), at="form[action$='/pay']",
         type={"form[action$='/pay'] input[name=amount]": "13,560", "form[action$='/pay'] input[name=reference]": "ETF 448120",
               "form[action$='/pay'] input[name=note]": "NextGear paid after payoff"},
         select={"form[action$='/pay'] select[name=kind]": "ETF"},
         hl=["form[action$='/pay']", "form[action$='/rest'] button"])
    D.record_payment(j, sid, "Bea Billing", "13560", "ETF", "2026-12-21", "ETF 448120", "NextGear paid after payoff")
    save("dj_closed", dash(BEA, "/dashboard/dealjacket?show=closed"), at="h2:last-of-type, h2",
         hl=["table tr:nth-child(2)", "p.tabs"])
    save("dj_car", dash(BEA, carp("254700")), at="#dealjacket", hl=["#dealjacket + .card"])
    return {"sale": sid}


print(WHICH, {"purchasearb": purchasearb, "salesarb": salesarb, "carmoney": carmoney, "dealjacket": dealjacket}[WHICH]())
json.dump(plan, open("plan.json", "w"), indent=1)
print("shots:", list(plan))
