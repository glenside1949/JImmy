"""Every file sent to Jimmy is read and applied (Marc, Dec 29), and only when it's clear."""
import base64
import io
import json
import zipfile

import pytest

from jimmy import agreement, billcom, bills, brain, carmoney, carreports, costs, dealjacket, imagefix, papers
from jimmy import inbox as I

from .test_bills import BODY, DAN, _billing, sheet

ACCORD = [("2019", "Honda", "Accord", "4821", None, "high")]


@pytest.fixture
def j(make):
    j = make()
    j.db.put(costs.START_KEY, "2026-12-01")
    j.db.put(billcom.KEY_ON, "1")
    _billing(j)
    return j


def paper(kind, lines=ACCORD, tag="", **kw):
    d = json.loads(sheet(vendor="", lines=lines, doc_type=kind).split(b"BILLSHEET")[1])
    d.update(kw)
    return (tag + "BILLSHEET" + json.dumps(d)).encode()


def text(j, body, *blobs, frm=DAN, ctype="image/jpeg"):
    return j.handle_inbound("sms", frm, body, media=[(b, ctype) for b in blobs])


def mail(j, files, body="See attached", subject="FYI", mid="p1", who="dan@example.com"):
    next(x for x in j.k.team if x.name == "Dan Driver").email = "dan@example.com"
    em = I.from_postmark({"MessageID": mid, "Subject": subject, "TextBody": body, "FromFull": {"Email": who, "Name": "Dan"},
                          "Attachments": [{"Name": n, "ContentType": c, "Content": base64.b64encode(b).decode()} for n, c, b in files]})
    media = [imagefix.fix(f["blob"], f["ctype"], f["name"]) for f in em["files"] if imagefix.accepted(f["blob"], f["ctype"], f["name"])]
    return j.handle_inbound("email", who, body, media, email=em)


def test_title_goes_on_its_car(j):
    r = text(j, "", paper("title"))
    assert "Put the title on 4821" in r[0]
    assert [d["kind"] for d in carmoney.docs(j, "c1")] == ["title"]
    assert not I.rows(j) and bills.docs(j)[-1]["status"] == "applied"


def test_buyers_order_is_never_a_cost_or_a_bill(j):
    car = j.k.snapshot().car("c1")
    had = carmoney.values(j, car)["purchase_price"][0]
    text(j, "", paper("purchase", [(*ACCORD[0][:4], 14250.0, "high")], glenside_is="buyer", vendor="Manheim"))
    assert [d["kind"] for d in carmoney.docs(j, "c1")] == ["buyers_order"]
    assert carmoney.values(j, j.k.snapshot().car("c1"))["purchase_price"][0] == (14250.0 if had is None else had)
    assert not costs.lines(j, car_id="c1") and not billcom.sends(j)


def test_buyers_order_leaves_a_known_price_and_hides_it_from_staff(j):
    car = j.k.snapshot().car("c1")
    carmoney.save(j, car, "Marc", {"purchase_price": "13000"})
    r = text(j, "", paper("purchase", [(*ACCORD[0][:4], 14250.0, "high")], glenside_is="buyer"))
    assert carmoney.values(j, car)["purchase_price"][0] == 13000.0 and "$" not in r[0] and "left that alone" in r[0]
    d, snap = bills.docs(j)[-1], j.k.snapshot()
    assert not bills.can_see(j, snap.person("Sam Manager"), d) and bills.can_see(j, snap.person("Bev Billing"), d)


def test_our_own_sale_paper_waits_for_a_person(j):
    text(j, "", paper("purchase", glenside_is="seller"))
    assert not carmoney.docs(j, "c1") and I.rows(j)[0]["status"] == I.NEW


def test_no_car_is_asked_for_and_the_answer_clears_the_inbox(j):
    r = text(j, "", paper("title", []))
    assert "Which car is it for" in r[0] and "Inbox" not in r[0] and I.rows(j)[0]["status"] == I.NEW
    assert "no single car" in text(j, "999999")[0]
    assert "Put the title on 4790" in text(j, "4790")[0]
    assert carmoney.docs(j, "c2") and I.rows(j)[0]["status"] == I.AUTO


def test_front_and_back_sent_together_take_one_answer(j):
    text(j, "", paper("title", []), paper("title", [], tag="back"))
    text(j, "4790")
    assert len(carmoney.docs(j, "c2", "title")) == 2


def test_another_cars_vin_is_never_put_on_the_car_in_the_message(j):
    other = [("", "", "", "1HGCM82633A004821", None, "high")]  # ends like ours, but it's a different VIN
    assert "Which car" in text(j, "4821", paper("title", other))[0]
    assert "isn't" in text(j, "4821")[0]
    assert "Which car" in text(j, "4790", paper("title", tag="x"))[0]  # the paper says 4821
    assert not carmoney.docs(j, "c1") and not carmoney.docs(j, "c2")


def test_same_file_sent_again_with_its_stock_number(j):
    blob = paper("title", [])
    text(j, "", blob)
    assert "Put the title on 4790" in text(j, "4790", blob)[0]


def test_strangers_papers_are_never_applied(j):
    j.handle_inbound("sms", "+17175550999", "4821", media=[(paper("title"), "image/jpeg")])
    assert not carmoney.docs(j, "c1")


def test_reports_are_read_into_the_car(j):
    from .test_carreports import CAMRY, FAX, RAM, MANHEIM, _car, _setup
    _setup(j)
    fax = b"%PDF " + paper("carfax", [("2024", "Toyota", "Camry", CAMRY, None, "high")])
    j.brain.read_carfax = lambda b, t, u: FAX
    j.brain.read_condition_report = lambda b, t, u: MANHEIM
    r = text(j, "", fax, ctype="application/pdf")
    assert "Read the Carfax" in r[0] and _car(j, "camry").purchase["last_service"] == "2026-03-05"
    cr = [("2020", "Ram", "ProMaster City", RAM, None, "high")]
    text(j, "", b"%PDF " + paper("condition_report", cr), ctype="application/pdf")
    assert "Star in Glass" in _car(j, "ram").purchase["pre_existing"]
    text(j, "", b"%PDF 2" + paper("condition_report", cr), ctype="application/pdf")  # a second one: maybe our sale's
    assert len(carreports.rows(j)) == 2 and I.rows(j)[-1]["status"] == I.NEW


def test_vendor_sends_its_insurance(j):
    ok = paper("insurance", [], vendor="Sample Body Shop", expires="2027-06-30")
    text(j, "", ok, frm=BODY)
    assert agreement.current_coi(j, "Sample Body Shop")["expires"] == "2027-06-30"
    text(j, "", paper("insurance", [], vendor="Sample Mechanic", expires="2027-06-30"), frm=BODY)  # someone else's
    text(j, "", paper("insurance", [], vendor="Sample Body Shop", expires="2025-06-30"), frm=BODY)  # expired
    assert len(agreement.cois(j.db, "Sample Body Shop")) == 1 and not agreement.cois(j.db, "Sample Mechanic")


def test_payment_paper_only_from_people_who_may_upload_it(j, monkeypatch):
    seen = []
    monkeypatch.setattr(dealjacket, "read_receipt", lambda j, s, by, n, b: seen.append(by) or "Manheim x: 1 car payments. 1 matched.")
    text(j, "", paper("payment"))
    assert not seen and "payment paper" in I.rows(j)[-1]["why"]
    text(j, "", paper("payment", tag="b"), frm="+17175550241")
    assert seen == ["Bev Billing"]


def test_team_estimate_goes_for_approval_once_and_its_invoice_is_no_duplicate(j):
    snap = j.k.snapshot()
    car, s = next((c, s) for c in snap.cars for s in c.steps if s.vendor == "Sample Mechanic" and s.is_open and s.approved_estimate is None)
    line = [("", "", "", car.stock, 410.0, "high")]
    before = len(j.db.estimates(step_id=s.id))
    r = text(j, f"Sample Mechanic {car.stock}", sheet(vendor="Sample Mechanic", total=410.0, lines=line, doc_type="estimate"))
    es = j.db.estimates(step_id=s.id)
    assert len(es) == before + 1 and es[-1]["amount"] == 410.0 and es[-1]["vendor"] == "Sample Mechanic"
    assert "approv" in r[0] or "second quote" in r[0]
    assert not costs.lines(j, car_id=car.id)
    text(j, f"Sample Mechanic {car.stock}", sheet(vendor="Sample Mechanic", total=410.0, lines=line, doc_type="estimate", tag="b"))
    assert len(j.db.estimates(step_id=s.id)) == before + 1
    text(j, f"Sample Mechanic {car.stock}", sheet(vendor="Sample Mechanic", total=410.0, lines=line))
    assert [x["amount"] for x in costs.lines(j, car_id=car.id)] == [410.0]


def test_plain_receipt_without_a_car_is_asked_for(j):
    blob = sheet(vendor="NAPA", total=84.17, lines=[("", "", "", "", 84.17, "high")])
    d = json.loads(blob.split(b"BILLSHEET")[1])
    d.update(handwritten=False, category="Parts", paid="paid", paid_how="card")
    assert "Which car is it for" in text(j, "", b"BILLSHEET" + json.dumps(d).encode())[0]
    text(j, "4790")
    assert [(x["amount"], x["paid_to"]) for x in costs.lines(j, car_id="c2")] == [(84.17, "NAPA")]


def _docx(words):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", "<w:document>" + "".join(f"<w:p><w:r><w:t>{w}</w:t></w:r></w:p>" for w in words) + "</w:document>")
    return b.getvalue()


def test_word_invoice_is_opened_and_read(j, monkeypatch):
    got = []
    monkeypatch.setattr(j.brain, "read_bill", lambda b, t, hint="", ocr="": got.append((b[:4], t)) or brain.bill_from_dict(
        json.loads(sheet(vendor="NAPA", total=20.0, lines=[("", "", "", "4790", 20.0, "high")]).split(b"BILLSHEET")[1]) | {"handwritten": False, "category": "Parts"}))
    assert papers._docx(_docx(["Invoice &amp; more", "Total $20.00"])) == "Invoice & more\nTotal $20.00"
    mail(j, [("inv.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", _docx(["Invoice", "$20.00"]))])
    assert got[0] == (b"%PDF", "application/pdf") and [x["amount"] for x in costs.lines(j, car_id="c2")] == [20.0]


def test_manheim_report_by_email(j):
    from .test_statements import _csv, _row
    f = [("sales.csv", "text/csv", _csv(_row("1HGCV1F34KA004821")))]
    mail(j, f)  # Dan can't upload it, so a person does
    from jimmy import statements
    assert not statements.sales(j) and I.rows(j)[-1]["status"] == I.NEW
    next(x for x in j.k.team if x.name == "Bev Billing").email = "bev@example.com"
    r = mail(j, f, mid="p2", who="bev@example.com")
    assert "1 sales" in r[0] and len(statements.sales(j)) == 1 and I.rows(j)[0]["status"] == I.AUTO


def test_email_attached_to_an_email(j):
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["Subject"] = "a@b.example", "Title for the Accord"
    m.set_content("Title attached")
    m.add_attachment(paper("title"), maintype="image", subtype="jpeg", filename="t.jpg")
    r = mail(j, [("fw.eml", "message/rfc822", m.as_bytes())])
    assert "Put the title on 4821" in r[0] and carmoney.docs(j, "c1")


def test_signature_logo_next_to_a_title_leaves_nothing_for_a_person(j):
    r = mail(j, [("t.jpg", "image/jpeg", paper("title")), ("logo.png", "image/png", paper("logo", []))])
    assert "Put the title on 4821" in r[0] and "doesn't look like" not in r[0]
    assert [x["status"] for x in I.rows(j)] == [I.AUTO]


def test_inbox_reads_the_files_too(j, monkeypatch):
    seen = {}
    real = j.brain.read_email
    monkeypatch.setattr(j.brain, "read_email", lambda **k: seen.update(k) or real(**{**k, "images": None}))
    text(j, "", paper("other", []))
    assert len(seen["images"]) == 1


def test_a_failure_still_reaches_a_person(j, monkeypatch):
    monkeypatch.setattr(carmoney, "add_doc", lambda *a, **k: 1 / 0)
    assert "Inbox" in text(j, "", paper("title"))[0]
    assert I.rows(j)[-1]["status"] == I.NEW


def test_schema_and_reader_know_the_same_papers():
    kinds = set(brain.BILL_SCHEMA["properties"]["doc_type"]["enum"])
    assert set(papers.WHY) <= kinds and set(brain.BILL_SCHEMA["required"]) == set(brain.BILL_SCHEMA["properties"])
