"""Forwarded invoices, estimates and statements, split into cars and filed (jimmy/bills.py)."""
import json
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import bills, todo
from jimmy.readonly import ReadOnlyStore

DAN = "+17175550206"  # a driver (staff, not a manager)
SAM = "+17175550203"  # a manager
BODY = "+17175550101"  # Sample Body Shop


def sheet(vendor="Mahorsky Group", number=None, total=None, lines=(), doc_type="invoice", invoices=(), tag=""):
    data = {"doc_type": doc_type, "vendor": vendor, "doc_number": number, "doc_date": "2026-12-12", "total": total,
            "lines": [{"year": y, "make": mk, "model": md, "car_id": cid, "amount": amt, "description": "",
                       "corrected": False, "confidence": conf} for (y, mk, md, cid, amt, conf) in lines],
            "invoices": [{"number": n, "date": "2026-12-01", "amount": a} for n, a in invoices],
            "confidence": "high", "notes": ""}
    return (f"{tag}BILLSHEET" + json.dumps(data)).encode()


def fwd(j, frm, blob, vendor="Mahorsky Group", channel="sms", ctype="image/jpeg", body=""):
    """Forward a paper, then answer Jimmy's "which vendor is it from?"."""
    r = j.handle_inbound(channel, frm, body, media=[(blob, ctype)])
    if r and "Which vendor" in r[0]:
        return j.handle_inbound(channel, frm, vendor)
    return r


FIVE = [("2019", "Honda", "Accord", "004821", 325.0, "high"),
        ("2018", "Ford", "Escape", "A04790", 350.0, "high"),
        ("2020", "Toyota", "Camry", "OO48OO", 300.0, "high"),  # handwriting: letter O for zero
        ("2017", "Chevy", "Malibu", "004810", 375.0, "high"),
        ("2016", "GMC", "Acadia", "325741", 250.0, "high")]  # not one of our cars


def test_sheet_of_cars_filed_and_the_rest_goes_on_the_senders_list(make):
    j = make()
    r = fwd(j, DAN, sheet(total=1600.0, lines=FIVE), body="Jimmy")
    d = bills.docs(j)[-1]
    ls = bills.lines(j, doc_id=d["id"])
    assert [x["status"] for x in ls] == ["filed", "filed", "filed", "filed", "review"]
    assert [x["car_id"] for x in ls[:4]] == ["c1", "c2", "c3", "c4"]
    assert "written OO48OO" in ls[2]["how"]
    assert d["status"] == "review" and d["assigned_to"] == "Dan Driver"
    assert "Filed 4" in r[0] and "1 needs a person" in r[0] and "top of your Jimmy list" in r[0]
    # the to-do for whoever sent it, with a copy of the paper on the card
    snap = j.k.snapshot()
    t = [t for t in todo.tasks_for(j, snap, snap.person("Dan Driver")) if t.id.startswith("bill:")]
    assert len(t) == 1 and "Match 1 car" in t[0].title and "4 of 5 lines filed" in t[0].detail
    assert t[0].images and t[0].images[0].endswith(f"/bills/{d['id']}/file")
    # logged
    kinds = {e["kind"] for e in j.db.events()}
    assert {"bill_received", "bill_read", "bill_line_filed", "bill_line_review", "bill_doc_needs_person"} <= kinds


def test_never_filed_twice(make):
    j = make()
    blob = sheet(total=1600.0, lines=FIVE)
    fwd(j, DAN, blob, body="")
    n_lines = len(bills.lines(j))
    # 1. the same file again
    r = fwd(j, SAM, blob, body="")
    assert "already have this one" in r[0].lower() and len(bills.lines(j)) == n_lines
    # 2. another photo of the same sheet (no invoice number): same vendor, total and cars
    r = fwd(j, SAM, sheet(total=1600.0, lines=FIVE, tag="photo2 "), body="")
    assert "already filed" in r[0] and len(bills.lines(j)) == n_lines
    assert [d["status"] for d in bills.docs(j)].count("duplicate") == 2
    # 3. a different paper with one car + amount that's already filed: held for a person
    r = fwd(j, SAM, sheet(number="77", lines=[FIVE[0]]), body="")
    last = bills.lines(j)[-1]
    assert last["status"] == "duplicate" and last["car_id"] == "c1" and "already has $325.00" in last["how"]
    # 4. same vendor + invoice number
    r = fwd(j, "sam@example.com", sheet(number="77", lines=[FIVE[0]], tag="x"), channel="email", ctype="application/pdf", body="fwd")
    assert "already filed" in r[0]


def test_invoice_over_estimate_flagged_for_the_step_manager(make):
    j = make()
    j.k.update_step("s1", {"approved_estimate": 300.0})
    fwd(j, SAM, sheet(vendor="Sample Body Shop", number="A1", lines=[FIVE[0]]), vendor="Sample Body Shop")
    ln = bills.lines(j)[-1]
    assert ln["step_id"] == "s1" and ln["flags"] == ["over_estimate:25.00"]
    snap = j.k.snapshot()
    s1 = snap.step("s1")[1]
    assert s1.invoice_amount == 325.0 and s1.bill_status == "Received"
    t = [t for t in todo.tasks_for(j, snap, snap.person("Sam Manager")) if t.id.startswith("billflag:")]
    assert t and "over the estimate" in t[0].title and "$25.00 over" in t[0].detail
    assert todo.act(j, snap.person("Sam Manager"), t[0].id, "seen", {}) == "Got it."
    assert not [t for t in todo.tasks_for(j, j.k.snapshot(), snap.person("Sam Manager")) if t.id.startswith("billflag:")]
    assert any(e["kind"] == "bill_over_estimate" for e in j.db.events())


def test_vendor_invoice_still_lands_on_its_step(make):
    j = make()
    j.run()
    r = j.handle_inbound("sms", BODY, "", media=[(b"INVOICE stock 4800 TOTAL $1,150.00", "image/jpeg")])
    assert j.k.snapshot().step("s4")[1].invoice_amount == 1150.0
    assert "invoice $1,150.00 received" in r[0]


def test_year_that_disagrees_goes_to_a_person(make):
    j = make()
    fwd(j, SAM, sheet(lines=[("2012", "Honda", "Accord", "004821", 99.0, "high")]))
    ln = bills.lines(j)[-1]
    assert ln["status"] == "review" and ln["suggest"] == ["c1"] and "but the paper says 2012" in ln["how"]


def test_statement_kept_not_counted(make):
    j = make()
    fwd(j, SAM, sheet(number="A1", lines=[FIVE[0]]))
    r = fwd(j, "sam@example.com", sheet(doc_type="statement", total=900.0, invoices=[("A1", 325.0), ("A2", 575.0)]),
            channel="email", ctype="application/pdf")
    d = bills.docs(j)[-1]
    assert d["status"] == "statement" and "1 I don't have yet" in r[0]
    assert [x["have"] is not None for x in bills.statement_check(j, d)] == [True, False]
    assert not bills.lines(j, doc_id=d["id"])


@pytest.fixture
def web(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.k = ReadOnlyStore(j.cfg, j.db, j.k)
    app = FastAPI()
    bills.register_staff(app, j)
    from jimmy import dashboard
    dashboard.register(app, j)
    return j, TestClient(app, base_url="https://testserver")


def test_person_matches_the_leftover_line_from_their_list(web):
    j, c = web
    fwd(j, DAN, sheet(total=1600.0, lines=FIVE[:4] + [
        ("2015", "Nissan", "Altima", "", 250.0, "high")]), body="")  # no ID written
    d = bills.docs(j)[-1]
    left = [x for x in bills.lines(j, doc_id=d["id"]) if x["status"] == "review"][0]
    code = todo.code(j.cfg, "Dan Driver", j.db)
    page = c.get(f"/t/{code}/bills/{d['id']}").text
    assert "no stock number or VIN written" in page and "Stock or VIN end" in page
    assert c.get(f"/t/{todo.code(j.cfg, 'Sample Mechanic', j.db)}/bills/{d['id']}").status_code == 404
    r = c.post(f"/t/{code}/bills/{d['id']}", data={"line": left["id"], "action": "file", "stock": "4830"},
               follow_redirects=False)
    assert r.status_code == 303 and "Every line is sorted" in r.headers["location"].replace("%20", " ")
    assert bills.doc(j, d["id"])["status"] == "filed"
    snap = j.k.snapshot()
    assert not [t for t in todo.tasks_for(j, snap, snap.person("Dan Driver")) if t.id.startswith("bill:")]
    # the car page shows it with a copy of the paper
    from jimmy import carpage
    car = snap.car("c5")
    html = carpage.render(j, snap, car, "/car/x/y")
    assert "Invoices and bills" in html and f"/car/x/y/bill/{d['id']}" in html and "<img" in html


def test_read_only_keeps_bills_but_writes_nothing_to_kintone(make):
    j = make()
    j.cfg.read_only = True
    from jimmy.readonly import ReadOnlyStore as R
    j.k = R(j.cfg, j.db, j.k)
    fwd(j, SAM, sheet(vendor="Sample Body Shop", lines=[FIVE[0]]), vendor="Sample Body Shop")
    ln = bills.lines(j)[-1]
    assert ln["status"] == "filed" and ln["car_id"] == "c1"
    assert j.k.snapshot().step("s1")[1].invoice_amount is None


def test_dashboard_upload_and_inbox(web):
    j, c = web
    c.post("/dashboard/login", data={"email": "sam@example.com"})
    code = re.search(r"is (\d{6})", [b for (t, s, b) in j.email.sent if t == "sam@example.com"][-1]).group(1)
    c.post("/dashboard/login/verify", data={"email": "sam@example.com", "code": code})
    r = c.post("/dashboard/bills", files={"file": ("p.jpg", sheet(total=1600.0, lines=FIVE), "image/jpeg")},
               data={"note": "from the pad", "vendor": "Mahorsky Group"}, follow_redirects=False)
    assert r.status_code == 303 and "/dashboard/bills/" in r.headers["location"]
    inbox = c.get("/dashboard/bills").text
    assert "Needs a person (1)" in inbox and "4 of 5 filed" in inbox
    d = bills.docs(j)[-1]
    assert d["source"] == "upload" and d["sender"] == "Sam Manager"
    assert c.get(f"/dashboard/bills/{d['id']}/file").content.startswith(b"BILLSHEET")


def test_jimmy_always_asks_which_vendor_and_never_trusts_the_letterhead(make):
    """Marc (Dec 14): Jimmy Shine wrote its bill on a Mahorsky Group pad."""
    j = make()
    r = j.handle_inbound("sms", DAN, "Jimmy", media=[(sheet(total=1600.0, lines=FIVE), "image/jpeg")])
    assert "Which vendor is it from?" in r[0] and "The paper says Mahorsky Group" in r[0]
    assert "Nothing is filed until I know" in r[0]
    d = bills.docs(j)[-1]
    assert d["status"] == "need_vendor" and not bills.lines(j)
    snap = j.k.snapshot()
    t = [t for t in todo.tasks_for(j, snap, snap.person("Dan Driver")) if t.id.startswith("bill:")]
    assert t and t[0].title == "Which vendor is this invoice from?" and t[0].images
    r = j.handle_inbound("sms", DAN, "Jimmy Shine")
    assert "invoice from Jimmy Shine" in r[0] and "Filed 4" in r[0]
    d = bills.doc(j, d["id"])
    assert d["vendor"] == "Jimmy Shine" and "isn't on the Vendors tab" in d["note"]
    assert (d["reading"] or {})["vendor"] == "Mahorsky Group"  # what was printed is kept
    # the next text is an ordinary reply again
    assert bills.pending_question(j, "Dan Driver") is None


def test_yes_takes_the_printed_name_when_it_is_a_vendor(make):
    j = make()
    r = j.handle_inbound("sms", SAM, "", media=[(sheet(vendor="Sample Body Shop", lines=[FIVE[0]]), "image/jpeg")])
    assert "or YES if it is Sample Body Shop" in r[0]
    r = j.handle_inbound("sms", SAM, "yes")
    assert "invoice from Sample Body Shop" in r[0] and bills.lines(j)[-1]["step_id"] == "s1"


def test_a_vendor_sending_its_own_bill_is_not_asked(make):
    j = make()
    j.handle_inbound("sms", BODY, "", media=[(sheet(vendor="Whoever Printed It", lines=[FIVE[0]]), "image/jpeg")])
    assert bills.docs(j)[-1]["vendor"] == "Sample Body Shop"


def test_vendor_named_on_the_page(web):
    j, c = web
    j.handle_inbound("sms", DAN, "", media=[(sheet(lines=FIVE[:1]), "image/jpeg")])
    d = bills.docs(j)[-1]
    code = todo.code(j.cfg, "Dan Driver", j.db)
    page = c.get(f"/t/{code}/bills/{d['id']}").text
    assert "Which vendor is this from?" in page and "doesn't go by the letterhead" in page
    r = c.post(f"/t/{code}/bills/{d['id']}", data={"action": "vendor", "vendor": "jimmy shine"},
               follow_redirects=False)
    assert r.status_code == 303 and bills.doc(j, d["id"])["vendor"] == "jimmy shine"
    assert bills.doc(j, d["id"])["status"] == "filed"


# ---- no stock number or VIN: the billing team (Marc, Dec 17) --------------------------------------
def _billing(j, name="Bev Billing", phone="+17175550241"):
    from jimmy.models import Person
    k = j.k
    while hasattr(k, "inner") or hasattr(k, "k"):
        k = getattr(k, "inner", None) or getattr(k, "k")
    k.team.append(Person(id="x" + name, name=name, kind="team", mobile=phone, email="", role="Billing",
                         tags={"Billing": ["All"]}))


NO_ID = ("2015", "Nissan", "Altima", "", 250.0, "high")


def test_bill_with_no_stock_or_vin_goes_to_every_billing_person(make):
    j = make()
    _billing(j)
    _billing(j, "Bea Books", "+17175550242")
    r = fwd(j, DAN, sheet(total=1550.0, lines=FIVE[:4] + [NO_ID]), body="")
    d = bills.docs(j)[-1]
    assert d["status"] == "review" and d["assigned_to"] == bills.BILLING
    assert "no stock number or VIN" in r[0] and "the billing team's Jimmy list" in r[0]
    snap = j.k.snapshot()
    for who in ("Bev Billing", "Bea Books"):
        t = [t for t in todo.tasks_for(j, snap, snap.person(who)) if t.id.startswith("bill:")]
        assert len(t) == 1 and t[0].title.startswith("No stock # or VIN") and t[0].urgent
        assert "Altima" in t[0].detail and t[0].images
    assert not [t for t in todo.tasks_for(j, snap, snap.person("Dan Driver")) if t.id.startswith("bill:")]
    assert j.db.events("bill_to_billing")
    # Bev files it from her own list: it leaves both lists
    left = [x for x in bills.lines(j, doc_id=d["id"]) if x["status"] == "review"][0]
    msg = bills.act(j, snap, snap.person("Bev Billing"), d["id"], {"line": str(left["id"]), "action": "file",
                                                                    "stock": "4830"})
    assert "Every line is sorted" in msg
    for who in ("Bev Billing", "Bea Books"):
        assert not [t for t in todo.tasks_for(j, snap, snap.person(who)) if t.id.startswith("bill:")]


def test_unmatched_stock_number_still_goes_to_the_sender(make):
    j = make()
    _billing(j)
    fwd(j, DAN, sheet(total=1600.0, lines=FIVE), body="")  # 325741 is written but isn't ours
    assert bills.docs(j)[-1]["assigned_to"] == "Dan Driver"


def test_no_cars_read_goes_to_billing_and_nobody_with_billing_falls_back(make):
    j = make()
    r = fwd(j, DAN, sheet(total=90.0, lines=[NO_ID]), body="")
    assert bills.docs(j)[-1]["assigned_to"] == "Dan Driver" and "top of your Jimmy list" in r[0]
    _billing(j)
    r = fwd(j, DAN, sheet(total=95.0, lines=[]), body="")
    assert bills.docs(j)[-1]["assigned_to"] == bills.BILLING and "billing team's" in r[0]


def test_costs_page_lists_bills_with_no_stock_for_billing(web):
    j, c = web
    from jimmy import costs
    costs.register_staff(c.app, j)
    _billing(j)
    fwd(j, DAN, sheet(total=1550.0, lines=FIVE[:4] + [NO_ID]), body="")
    d = bills.docs(j)[-1]
    code = todo.code(j.cfg, "Bev Billing", j.db)
    page = c.get(f"/t/{code}/costs").text
    assert "Bills with no stock # or VIN (1)" in page and f"/t/{code}/bills/{d['id']}" in page
    assert c.get(f"/t/{code}/bills/{d['id']}").status_code == 200


def _reply(j, person, answer, asked, mid):
    """An emailed answer with Jimmy's question quoted under it, wrapped the way Gmail does."""
    from jimmy import inbox as I
    q = "\n> ".join(asked.replace("Which vendor", "Which\nvendor").split("\n"))
    text = f"{answer}\n\nKevin\n717-555-0100\n\nOn Tue, Dec 22, 2026 Glenside Auto Sales wrote:\n> {q}"
    em = I.from_postmark({"MessageID": mid, "Subject": "Re: Glenside Auto Sales", "TextBody": text,
                          "FromFull": {"Email": person.email, "Name": person.name}})
    return j.handle_inbound("email", person.email, text, [], email=em)


def test_emailed_answer_goes_to_the_paper_it_quotes(make):
    """Dec 24: Kevin's "eBay" for a $56.70 invoice landed in the Inbox, because Jimmy only knew his last question."""
    from jimmy import inbox as I
    j = make()
    next(x for x in j.k.team if x.name == "Dan Driver").email = "dan@example.com"
    p = j.k.snapshot().person("Dan Driver")
    first = j.handle_inbound("sms", DAN, "", media=[(sheet(total=56.70, lines=[(*FIVE[0][:4], 56.70, "high")]), "image/jpeg")])[0]
    second = j.handle_inbound("sms", DAN, "", media=[(sheet(total=90.0, lines=[(*FIVE[1][:4], 90.0, "high")], tag="b"), "image/jpeg")])[0]
    a, b = bills.docs(j)
    assert "$56.70" in first and "$90.00" in second and bills.pending_question(j, p.name) == b["id"]
    # not a name: nothing is filed, on either paper
    _reply(j, p, "Not sure, ask Joey?", first, "r0")
    assert {d["status"] for d in bills.docs(j)} == {"need_vendor"}
    r0 = I.rows(j, status=I.NEW)[0]
    page = I.item_html(j, j.k.snapshot(), r0, "/dashboard/emails", lambda c: "", lambda r, i: "")
    assert "Dan&#x27;s reply to Jimmy" in page and f"/dashboard/bills/{a['id']}" in page and "still waiting for its vendor" in page
    _reply(j, p, "eBay", first, "r1")
    a, b = bills.docs(j)
    assert a["vendor"] == "eBay" and b["status"] == "need_vendor"
    assert bills.pending_question(j, p.name) == b["id"]  # the later question stays open
    assert "already has its vendor" in _reply(j, p, "eBay", first, "r2")[0]
    assert len(I.rows(j, status=I.NEW)) == 1  # none of the answers is left for a person
    assert "If that's all the email says" in I.item_html(j, j.k.snapshot(), r0, "/dashboard/emails", lambda c: "", lambda r, i: "")
