"""Final invoices emailed on to Bill.com, once (jimmy/billcom.py)."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import billcom, bills, todo
from jimmy.readonly import ReadOnlyStore

from .test_bills import BODY, DAN, FIVE, SAM, fwd, sheet


def to_billcom(j, addr="glenside@bill.com"):
    return [(i, s, b) for i, (t, s, b) in enumerate(j.email.sent) if t == addr]


def turn_on(j, addr="glenside@bill.com"):
    return billcom.save_settings(j, {"address": addr, "on": "1"}, "Marc Owner")


def test_off_by_default_then_owner_turns_it_on_and_waiting_invoices_go_once(make):
    j = make()
    blob = sheet(number="A1", total=650.0, lines=FIVE[:2])
    fwd(j, SAM, blob)
    d = bills.docs(j)[-1]
    assert not to_billcom(j)
    assert billcom.status_line(j, d)[0] == "waiting" and "forwarding is off" in billcom.status_line(j, d)[1]
    assert [x["id"] for x in billcom.waiting(j)] == [d["id"]]
    msg = turn_on(j)
    assert "1 invoice is waiting" in msg
    assert billcom.send_waiting(j, "Marc Owner") == "Sent 1 of 1 waiting invoice to Bill.com."
    sent = to_billcom(j)
    assert len(sent) == 1
    i, subj, body = sent[0]
    assert subj == "Invoice: Mahorsky Group #A1 ($650.00)" and "Invoice number: A1" in body and "Cars:" in body
    att = j.email.extras[i]["attachments"][0]
    assert att["Content"] == blob and att["Name"] == "Mahorsky-Group-invoice-A1.jpg"
    assert billcom.send_waiting(j, "Marc Owner") == "Sent 0 of 0 waiting invoices to Bill.com."
    assert len(to_billcom(j)) == 1
    ev = [e for e in j.db.events() if e["kind"] == "billcom_sent"]
    assert len(ev) == 1 and billcom.short(j, bills.doc(j, d["id"])).startswith("Sent to Bill.com")


def test_never_reaches_billcom_twice(make):
    j = make()
    turn_on(j)
    blob = sheet(number="77", total=325.0, lines=[FIVE[0]])
    r = fwd(j, DAN, blob)
    assert "Sent to Bill.com (glenside@bill.com)" in r[0]  # the team member who forwarded it is told
    assert len(to_billcom(j)) == 1
    fwd(j, SAM, blob)  # the same file, by someone else
    fwd(j, "sam@example.com", sheet(number="77", total=325.0, lines=[FIVE[0]], tag="scan2 "),
        channel="email", ctype="application/pdf")  # another copy of the same invoice
    fwd(j, SAM, sheet(total=1275.0, lines=FIVE[1:]))  # no number: sent once ...
    fwd(j, SAM, sheet(total=1275.0, lines=FIVE[1:], tag="photo2 "))  # ... a second photo of it is a duplicate
    assert len(to_billcom(j)) == 2
    # same vendor + number but a different total: held for a person, who can send it anyway
    fwd(j, SAM, sheet(number="77", total=400.0, lines=[("2018", "Ford", "Escape", "A04790", 400.0, "high")]))
    assert bills.docs(j)[-1]["status"] == "filed"
    d = bills.docs(j)[-1]
    state, words = billcom.status_line(j, d)
    assert state == "held" and "different total" in words and len(to_billcom(j)) == 2
    snap = j.k.snapshot()
    msg = bills.act(j, snap, snap.person("Sam Manager"), d["id"], {"action": "billcom"})
    assert msg.startswith("Sent to Bill.com") and len(to_billcom(j)) == 3
    assert bills.act(j, snap, snap.person("Sam Manager"), d["id"], {"action": "billcom"}).startswith("Sent to Bill.com ")
    assert len(to_billcom(j)) == 3  # pressing it again sends nothing new
    # staff can't press it
    first = bills.docs(j)[0]  # Dan forwarded this one, so he may open it
    assert "Only an owner or manager" in bills.act(j, snap, snap.person("Dan Driver"), first["id"], {"action": "billcom"})


def test_estimates_statements_and_unnamed_vendors_never_go(make):
    j = make()
    turn_on(j)
    fwd(j, SAM, sheet(doc_type="estimate", number="E1", lines=[FIVE[0]]))
    fwd(j, SAM, sheet(doc_type="statement", total=900.0, invoices=[("A1", 325.0)]))
    assert not to_billcom(j)
    assert billcom.status_line(j, bills.docs(j)[-1])[1] == "Statements don't go to Bill.com."
    # waits for "which vendor?"
    r = j.handle_inbound("sms", DAN, "", media=[(sheet(number="9", lines=[FIVE[0]]), "image/jpeg")])
    assert "Which vendor" in r[0] and not to_billcom(j)
    j.handle_inbound("sms", DAN, "Jimmy Shine")
    sent = to_billcom(j)
    assert len(sent) == 1 and "Jimmy Shine" in sent[0][1]


def test_possible_duplicate_line_waits_for_a_person(make):
    j = make()
    turn_on(j)
    fwd(j, SAM, sheet(number="1", lines=[FIVE[0]]))
    fwd(j, SAM, sheet(number="2", lines=[FIVE[0]]))  # same car + amount on another paper
    d = bills.docs(j)[-1]
    assert len(to_billcom(j)) == 1 and "possible duplicate" in billcom.status_line(j, d)[1]
    ln = bills.lines(j, doc_id=d["id"])[0]
    snap = j.k.snapshot()
    msg = bills.act(j, snap, snap.person("Sam Manager"), d["id"],
                    {"action": "file", "line": str(ln["id"]), "car": "c1", "anyway": "1"})
    assert "Every line is sorted" in msg and "Sent to Bill.com" in msg and len(to_billcom(j)) == 2


def test_sends_in_read_only_and_test_mode_to_the_address_the_owner_set(make):
    j = make(test_mode=True)
    j.cfg.read_only = True
    j.k = ReadOnlyStore(j.cfg, j.db, j.k)
    assert "doesn't look like an email" in billcom.save_settings(j, {"address": "nope", "on": "1"}, "Marc")
    turn_on(j, "ap@example.com")
    fwd(j, SAM, sheet(number="A1", lines=[FIVE[0]]))
    assert len(to_billcom(j, "ap@example.com")) == 1
    assert not [s for (t, s, b) in j.email.sent if "Invoice:" in s and t != "ap@example.com"]


def test_a_failed_send_alerts_and_is_tried_again(make):
    j = make()
    turn_on(j)
    real = j.email.send

    def boom(*a, **k):
        raise RuntimeError("Postmark is down")
    j.email.send = boom
    fwd(j, SAM, sheet(number="A1", lines=[FIVE[0]]))
    j.email.send = real
    d = bills.docs(j)[-1]
    assert billcom.status_line(j, d)[0] == "failed"
    assert any(e["kind"] == "billcom_failed" for e in j.db.events())
    assert any(e["kind"] == "health_alert" and "Bill.com" in e["data"].get("reason", "")
               for e in j.db.events()) or any("Bill.com" in str(e) for e in j.db.events() if e["kind"] == "health_alert")
    assert billcom.send_waiting(j, "Marc") == "Sent 1 of 1 waiting invoice to Bill.com."
    assert len(to_billcom(j)) == 1 and billcom.sends(j)[0]["status"] == "sent"


def test_vendor_texting_its_own_invoice_goes_on_to_billcom(make):
    j = make()
    turn_on(j)
    j.run()
    j.handle_inbound("sms", BODY, "", media=[(sheet(vendor="x", number="B7", lines=[FIVE[0]]), "image/jpeg")])
    sent = to_billcom(j)
    assert len(sent) == 1 and "Sample Body Shop #B7" in sent[0][1]


@pytest.fixture
def owner_web(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.cfg.owner_emails = ["boss@example.com"]
    j.cfg.read_only = True
    j.k = ReadOnlyStore(j.cfg, j.db, j.k)
    app = FastAPI()
    bills.register_staff(app, j)
    from jimmy import dashboard
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    c.post("/dashboard/login", data={"email": "boss@example.com"})
    code = re.search(r"is (\d{6})", [b for (t, s, b) in j.email.sent if t == "boss@example.com"][-1]).group(1)
    c.post("/dashboard/login/verify", data={"email": "boss@example.com", "code": code})
    return j, c


def test_settings_card_and_pages_show_it(owner_web):
    j, c = owner_web
    page = c.get("/dashboard/settings/vendors").text
    assert "Bill.com" in page and "glenside@bill.com" in page and "Off." in page
    fwd(j, SAM, sheet(number="A1", lines=[FIVE[0]]))
    d = bills.docs(j)[-1]
    assert "forwarding is off" in c.get(f"/dashboard/bills/{d['id']}").text
    r = c.post("/dashboard/billcom", data={"action": "save", "address": "glenside@bill.com", "on": "1"},
               follow_redirects=False)  # works while Jimmy is read-only
    assert r.status_code == 303 and "/dashboard/settings/vendors" in r.headers["location"]
    assert billcom.is_on(j) and "Send them now" in c.get("/dashboard/settings/vendors").text
    c.post("/dashboard/billcom", data={"action": "send_waiting"})
    assert len(to_billcom(j)) == 1
    assert "Sent to Bill.com" in c.get(f"/dashboard/bills/{d['id']}").text
    assert "Sent to Bill.com" in c.get("/dashboard/bills").text
    from jimmy import carpage
    snap = j.k.snapshot()
    assert "Sent to Bill.com" in carpage.render(j, snap, snap.car("c1"), "/car/x/y")
    assert "Bill.com" in c.get("/dashboard/settings?q=bill").text


def test_vendors_are_told_to_send_final_invoices_to_jimmy(make):
    j = make()
    snap = j.k.snapshot()
    v = snap.person("Sample Body Shop")
    from jimmy import welcome
    _s, text, _h = welcome.compose(j, v)
    assert "email it to jimmy@glensideauto.com" in text and "info@glensideauto.com" not in text
    html = todo.render(j, snap, v, "/t/x")  # Dec 17: the address is on each Final invoice card, not a block on top
    assert "Final invoices:" not in html and "info@glensideauto.com" not in html


def _vendor_tasks(j, name):
    snap = j.k.snapshot()
    return snap, snap.person(name), {t.id: t for t in todo.tasks_for(j, snap, snap.person(name))}


def test_vendor_uploads_final_invoice_on_the_cars_card(make):
    """Marc (Dec 15): "Can the vendor upload it to the cars card as well or text it in?" """
    j = make()
    turn_on(j)
    snap, mech, ts = _vendor_tasks(j, "Sample Mechanic")
    t = ts["step:s3"]  # c2's mechanical work is done: the card asks for the final invoice
    assert t.group == "Final invoices" and ("invoice", "Send final invoice") in t.actions
    html = todo.render(j, snap, mech, "/t/x")
    assert "name=invoice_file" in html and "Send final invoice" in html
    assert "Add a photo or PDF" in todo.act(j, mech, "step:s3", "invoice", {}, {})
    # no stock number written and no vendor question: it's tied to this car and this vendor
    paper = sheet(vendor="Some Pad Co", number="M-12", total=480.0,
                  lines=[("", "", "", "", None, "high")])
    msg = todo.act(j, mech, "step:s3", "invoice", {}, {"invoice_file": [(paper, "application/pdf")]})
    assert "Which vendor" not in msg and "filed" in msg
    d = bills.docs(j)[-1]
    assert d["vendor"] == "Sample Mechanic" and d["source"] == "page" and d["status"] == "filed"
    ln = bills.lines(j, doc_id=d["id"])[0]
    assert ln["car_id"] == "c2" and ln["amount"] == 480.0 and ln["how"] == "sent on this car's card"
    sent = to_billcom(j)
    assert len(sent) == 1 and "Sample Mechanic #M-12" in sent[0][1]
    # the card is gone, and the same file again never reaches Bill.com twice
    assert "step:s3" not in _vendor_tasks(j, "Sample Mechanic")[2]
    todo.act(j, mech, "step:s3", "invoice", {}, {"invoice_file": [(paper, "application/pdf")]})
    assert len(to_billcom(j)) == 1


def test_invoice_for_another_car_on_the_card_goes_to_a_person(make):
    j = make()
    turn_on(j)
    snap, mech, _ = _vendor_tasks(j, "Sample Mechanic")
    paper = sheet(vendor="Sample Mechanic", number="M-13", lines=[FIVE[0]])  # written for c1
    todo.act(j, mech, "step:s3", "invoice", {}, {"invoice_file": [(paper, "image/jpeg")]})
    ln = bills.lines(j)[-1]
    assert ln["status"] == "review" and ln["suggest"] == ["c2", "c1"] and "the paper says" in ln["how"]
    assert len(to_billcom(j)) == 1  # still that vendor's invoice: Bill.com gets it; a person picks the car


def test_invoice_with_completed_photos_on_the_jobs_card(make):
    j = make()
    turn_on(j)
    j.k.update_step("s1", {"estimate_status": "Approved", "approved_estimate": 325.0})
    snap, body, ts = _vendor_tasks(j, "Sample Body Shop")
    jobs = [t for t in ts.values() if ("invoice", "Send final invoice") in t.actions]
    assert jobs  # the open job cards offer it too
    paper = sheet(vendor="x", number="B9", total=325.0, lines=[("", "", "", "", 325.0, "high")])
    msg = todo.act(j, body, jobs[0].id, "invoice", {}, {"invoice_file": [(paper, "image/jpeg")]})
    assert "filed" in msg and len(to_billcom(j)) == 1
