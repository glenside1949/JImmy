"""Mail Desk feature video: sample emails and the pages to film (Marc, Dec 19). Sample data only.

Run from the work folder:  PYTHONPATH=$R python $S/maildesk.py   -> html/*.html + plan.json, then  node $S/maildesk.js
Each shot is a page saved as HTML; plan.json says how to film it (desk or phone, what to scroll to, what to ring).
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

os.environ["JIMMY_READ_ONLY"] = "0"
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from jimmy import carpage, dashboard, inbox as I, todo  # noqa: E402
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
clock = [datetime(2026, 12, 21, 9, 10, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)]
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
k.team.append(Person(id="t30", name="Kim Office", kind="team", role="Billing", mobile="717-555-0230",
                     email="kim@example.com", tags={"Billing": ["All"], "Mail Desk": ["All"]}))
sms, email = FakeSms(), FakeEmail()
j = Jimmy(cfg, db, k, Outbox(cfg, db, sms, email, k), FakeBrain(), now=lambda: clock[0])
j.sms, j.email = sms, email

READS = {
    "Units not checked in - Friday sale": {
        "summary": "Manheim says 3 of Friday's cars never checked in: 4821, 4790 and 4800. They need to be on the lot by "
                   "7 AM Monday or they miss the next sale.",
        "original_from": "", "about_our_cars": True,
        "cars": [{"stock": "4821", "why": "stock number in the list"}, {"stock": "4790", "why": "VIN in the list"},
                 {"stock": "4800", "why": "white 2020 Camry, VIN ends 004800"}],
        "unmatched": ["2016 BMW X5, VIN ending 77231"], "urgent": True, "urgent_why": "they must be at Manheim by 7 AM",
        "suggestions": [
            {"label": "Ask the drivers to take 4821, 4790 and 4800 to Manheim", "to_people": [], "to_roles": ["Driver"],
             "text": "Please take 4821, 4790 and 4800 to Manheim by 7 AM Monday.", "due": "today",
             "stocks": ["4821", "4790", "4800"]},
            {"label": "Ask Sam to confirm the run list with Manheim", "to_people": ["Sam Manager"], "to_roles": [],
             "text": "Call Manheim and confirm 4821, 4790 and 4800 are on the check-in list.", "due": "today",
             "stocks": []}]},
    "Fwd: Malibu ready for pickup": {
        "summary": "Ace Transport says the 2017 Malibu (4810) is ready to be picked up at their yard after 2 PM today.",
        "original_from": "Ace Transport dispatch", "about_our_cars": True,
        "cars": [{"stock": "4810", "why": "2017 Malibu, stock 4810"}], "unmatched": [], "urgent": False,
        "urgent_why": "", "suggestions": [
            {"label": "Ask the drivers to pick up 4810 at Ace", "to_people": [], "to_roles": ["Driver"],
             "text": "Pick up 4810 at Ace Transport after 2 PM.", "due": "today", "stocks": ["4810"]}]},
    "Title - lien release needed": {
        "summary": "The title for 4830 (2021 Altima) still shows a lien. The bank needs a payoff before it sends the "
                   "release.", "original_from": "", "about_our_cars": True,
        "cars": [{"stock": "4830", "why": "stock number in the email"}], "unmatched": [], "urgent": False,
        "urgent_why": "", "suggestions": []},
    "Unit ready for pickup": {
        "summary": "Ace Transport: the car is ready for pickup at their yard.", "original_from": "", "about_our_cars": True,
        "cars": [], "unmatched": [], "urgent": False, "urgent_why": "", "suggestions": []},
}


def read_email(**kw):
    if kw["subject"].startswith("Text from"):  # a teammate's text: one suggestion per task (sample read)
        d = FakeBrain().read_email(**kw)
        d["summary"] = "Ben says the Ford Escape was arbitrated and returned; he asks for a $200 Trans Exotic charge and to take it out of inventory."
        return d
    d = json.loads(json.dumps(READS.get(kw["subject"], {"summary": kw["subject"], "cars": [], "suggestions": []})))
    if kw["subject"] == "Unit ready for pickup":  # learned: what people did with Ace's emails before
        stock = next((c["stock"] for c in kw["cars"] if c["stock"] in kw["text"]), "")
        d["cars"] = [{"stock": stock, "why": "stock number in the email"}] if stock else []
        d["summary"] = f"Ace Transport says {stock} is ready for pickup at their yard."
        if kw.get("past"):
            d["suggestions"] = [{"label": f"Same as last time: ask the drivers to pick up {stock} at Ace",
                                 "to_people": [], "to_roles": ["Driver"], "text": f"Pick up {stock} at Ace Transport.",
                                 "due": "today", "stocks": [stock]}]
    return d


j.brain.read_email = read_email
j.brain.plan_email = lambda **kw: {"actions": [
    {"kind": "ask", "to_people": [], "to_roles": ["Driver"], "text": "4810 is ready at Ace Transport. Pick it up today after 2 PM.",
     "due": "today", "stocks": []},
    {"kind": "ask", "to_people": [kw["by"]], "to_roles": [], "text": "Make sure 4810 makes Friday's run.", "due": "today",
     "stocks": []}], "question": ""}


def mail(subj, text, frm, name, mid):
    return I.from_postmark({"MessageID": mid, "From": frm, "FromFull": {"Email": frm, "Name": name}, "Subject": subj,
                            "TextBody": text})


def arrive(subj, text, frm, name, mid, minutes=0):
    from datetime import timedelta
    clock[0] = clock[0] + timedelta(minutes=minutes)
    em = mail(subj, text, frm, name, mid)
    j.handle_inbound("email", frm, text.split("\n")[0], email=em)


app = FastAPI()
dashboard.register(app, j)
c = TestClient(app, base_url="https://testserver")
os.makedirs("html", exist_ok=True)
plan = {}
snap = j.k.snapshot()
kim, sam, ben = snap.person("Kim Office"), snap.person("Sam Manager"), snap.person("Ben Catanese")


def dash(who, path="/dashboard/emails"):
    c.cookies.set(dashboard.COOKIE, cookie_for(j, who.email))
    return c.get(path).text


def save(name, html, desk=True, **how):
    open(f"html/{name}.html", "w").write(html)
    plan[name] = dict(desk=desk, **how)


def eid(subject):
    return next(r["id"] for r in I.rows(j) if r["subject"] == subject)


# --- Ace's earlier pickups, handled by people (Jimmy learns from these)
for n, st in enumerate(("4700", "4840")):
    arrive("Unit ready for pickup", f"Stock {st} is ready for pickup at our yard.", "dispatch@ace.example", "Ace Transport",
           f"ace{n}", minutes=-2000 + n)
    r = I.rows(j, status=I.NEW)[0]
    I.act(j, snap, kim, {"id": str(r["id"]), "action": "do", "s0": "1", **{f"car_{i}": "1" for i in r["car_ids"]}})
    I.act(j, snap, kim, {"id": str(r["id"]), "action": "resolve"})
from jimmy import teamasks  # noqa: E402
for a in teamasks.asks(j, to="Dan Driver", status="open"):  # Dan picked those up long ago
    teamasks.answer(j, snap, snap.person("Dan Driver"), a["id"], done=True)
clock[0] = datetime(2026, 12, 21, 8, 2, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)

# --- this morning's mail
t1 = ("Hello Glenside,\n\nThe following units were consigned for Friday's sale but never checked in:\n"
      "  4821  2019 Honda Accord  1HGCV1F30KA004821\n  4790  2018 Ford Escape  1FMCU0F79JUA04790\n"
      "  white 2020 Camry ...004800\n  2016 BMW X5 ...77231\n\nPlease have them on the lot by 7 AM Monday.\n"
      "Manheim Pennsylvania, Dealer Services")
arrive("Units not checked in - Friday sale", t1, "dealerservices@manheim.example", "Manheim Dealer Services", "m1")
t2 = ("See below\n\n---------- Forwarded message ---------\nFrom: Ace Transport <dispatch@ace.example>\nDate: Mon\n\n"
      "The 2017 Malibu is ready at our yard after 2 PM.")
arrive("Fwd: Malibu ready for pickup", t2, "sam@example.com", "Sam Manager", "m2", minutes=6)
t3 = "Good morning,\nThe title for stock 4830 still shows our lien. We need the payoff before we can send the release.\nFirst Bank"
arrive("Title - lien release needed", t3, "titles@firstbank.example", "First Bank Titles", "m3", minutes=9)
clock[0] = datetime(2026, 12, 21, 9, 10, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)

m1, m2, m3 = eid("Units not checked in - Friday sale"), eid("Fwd: Malibu ready for pickup"), eid("Title - lien release needed")
save("m_top", dash(kim), top=True, hl=[".ib .card:first-of-type", ".ib .card:nth-of-type(2) h3"])
save("m_urgent", dash(kim), at=f"#e{m1}", hl=[f"#e{m1} .sum", f"#e{m1} .cars"])
save("m_fix", dash(kim), at=f"#e{m1} .cars", hl=[f"#e{m1} .hint", f"#e{m1} input[name=add_car]"])
save("m_suggest", dash(kim), at=f"#e{m1} .sug", tick=[f"#e{m1} input[name=s0]"],
     hl=[f"#e{m1} .sug", f"#e{m1} button[value=do]"])
save("m_prompt", dash(kim), at=f"#e{m2} .cars",
     type={f"#e{m2} textarea[name=prompt]": "Send it to the drivers for today and move it up on my list"},
     hl=[f"#e{m2} textarea[name=prompt]"])
I.act(j, snap, kim, {"id": str(m1), "action": "do", "s0": "1", "car_c1": "1", "car_c2": "1", "car_c3": "1"})
I.act(j, snap, kim, {"id": str(m2), "action": "do", "car_c4": "1",
                     "prompt": "Send it to the drivers for today and move it up on my list"})
save("m_plan", dash(kim), at=f"#e{m2} .plan", hl=[f"#e{m2} .plan"])
I.act(j, snap, kim, {"id": str(m2), "action": "confirm", "p0": "1", "p1": "1", "car_c4": "1"})
dan = snap.person("Dan Driver")
save("m_driver", todo.render(j, snap, dan, "/t/x"), desk=False, hl=[".next", ".card.urgent"], pan=[0, 260])
save("m_send", dash(kim), at=f"#e{m3} .talk",
     select={f"#e{m3} select[name=to]": "Ben Catanese"},
     type={f"#e{m3} .talk input[name=note]": "Can you approve paying off the lien?"},
     hl=[f"#e{m3} .talk form:first-of-type"])
I.act(j, snap, kim, {"id": str(m3), "action": "send", "to": "Ben Catanese", "note": "Can you approve paying off the lien?"})
save("m_ben", todo.render(j, snap, ben, "/t/y"), desk=False, hl=[".next", ".card.urgent"], pan=[0, 260])
I.act(j, snap, ben, {"id": str(m3), "action": "comment", "comment": "Yes, pay it today. @Kim send the payoff to the bank"})
I.act(j, snap, kim, {"id": str(m3), "action": "comment", "comment": "Payoff sent, release on the way."})
save("m_thread", dash(kim), at=f"#e{m3}", hl=[f"#e{m3} .th", f"#e{m3} button[value=resolve]"])
I.act(j, snap, kim, {"id": str(m3), "action": "resolve"})
# learning: a third email from Ace
arrive("Unit ready for pickup", "Stock 4830 is ready for pickup at our yard.", "dispatch@ace.example", "Ace Transport", "m4")
m4 = I.rows(j, status=I.NEW)[0]["id"]
save("m_learn", dash(sam), at=f"#e{m4}", hl=[f"#e{m4} .learn", f"#e{m4} .sug"])
I.act(j, snap, sam, {"id": str(m4), "action": "trust"})
I.act(j, snap, kim, {"id": str(m4), "action": "do", "s0": "1", "car_c5": "1"})
arrive("Unit ready for pickup", "Stock 4821 is ready for pickup at our yard.", "dispatch@ace.example", "Ace Transport",
       "m5", minutes=40)
m5 = I.rows(j)[0]["id"]
save("m_alone", dash(sam), at=f"#e{m5}", hl=[f"#e{m5} .hd", f"#e{m5} .learn"])
save("m_stats", dash(sam), top=True, hl=[".ib .tot div:last-child"])
# Dec 21: an arbitration email on a car we sold: Jimmy puts it on Sales ARB and a person checks it off
arrive("S--2017 Chevrolet Silverado, VIN# 3GCUKREC5HG251990", "Good morning,\nI have a 2017 Chevrolet Silverado, VIN# "
       "3GCUKREC5HG251990 being arbitrated for transmission slipping. The vehicle is going to Manheim PA for inspection."
       "\nSample Claims, Arbitration Services", "arbitration@manheim.example", "Manheim Arbitration Services", "m7",
       minutes=3)
m7 = eid("S--2017 Chevrolet Silverado, VIN# 3GCUKREC5HG251990")
save("m_arbok", dash(kim), at=f"#e{m7}", hl=[f"#e{m7} .arbq", f"#e{m7} .arbq .btns"])
# Dec 21: an arbitration email Jimmy isn't sure about (the car is still in stock): one tap puts it on the right page
arrive("Arbitration - 2019 Honda Accord", "Good morning,\nThe 2019 Honda Accord VIN 1HGCV1F30KA004821 is being "
       "arbitrated for a check engine light. Results to follow.\nSample Claims, Arbitration Services",
       "arbitration@manheim.example", "Manheim Arbitration Services", "m6", minutes=5)
m6 = eid("Arbitration - 2019 Honda Accord")
save("m_arb", dash(kim), at=f"#e{m6}", hl=[f"#e{m6} .arbq", f"#e{m6} .arbq .btns"])
# Dec 21: a teammate texts a screenshot with two asks (Marc: Danny's EcoSport text)
import io  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
im = Image.new("RGB", (390, 520), "white")
dr = ImageDraw.Draw(im)
dr.rectangle((0, 0, 390, 60), fill=(20, 60, 130))
dr.text((14, 18), "Past purchases (sample)", fill="white", font_size=22)
dr.rectangle((14, 80, 376, 112), fill=(250, 226, 190))
dr.text((24, 86), "Arbitration - Buyer Withdrew", fill=(120, 70, 0), font_size=18)
dr.text((24, 130), "2018 Ford Escape SE", fill=(20, 60, 160), font_size=18)
dr.text((24, 160), "1FMCU0F79JUA04790", fill="black", font_size=16)
dr.text((24, 470), "SAMPLE - NOT A REAL PAGE", fill=(190, 40, 40), font_size=16)
buf = io.BytesIO()
im.save(buf, "PNG")
esc = snap.car("c2")
j.brain.read_arbitration = lambda **kw: {
    "is_arbitration": True, "side": "purchase", "side_why": "a Past purchases page", "vin": esc.vin, "stock": "",
    "car": "2018 Ford Escape", "event": "sale_undone", "reason": "", "reason_type": "", "amount": None,
    "paid_by": "unknown", "buyer": "", "claim_no": "", "location": "", "original_from": "Ben Catanese",
    "original_date": "", "summary": "We returned the Escape to the seller (buyer withdrew).", "sure": True}
j.handle_inbound("sms", ben.mobile, "This has been arbed, take it out of inventory. Please someone send a bill for "
                 "$200 for Trans Exotic. It's not a real bill.", media=[(buf.getvalue(), "image/png")])
m8 = I.rows(j)[0]["id"]
save("m_text", dash(kim), at=f"#e{m8}", hl=[f"#e{m8} .arbq", f"#e{m8} .sug"])
car = snap.car("c1")
save("m_car", dash(sam, "/dashboard" + carpage.path(cfg, car)), at="#emails", hl=["#emails", "#emails + .card"])
json.dump(plan, open("plan.json", "w"), indent=1)
print("shots:", len(plan), "emails:", len(I.rows(j)), [(r["id"], r["status"], r["subject"]) for r in I.rows(j)][:8])
