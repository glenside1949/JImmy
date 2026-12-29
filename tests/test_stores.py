"""Stock numbers typed with a receipt, and eBay / Amazon as parts stores (Marc, Dec 28)."""
import json

import pytest

from jimmy import billcom, bills, costs, stores
from jimmy import inbox as I
from jimmy.brain import BillLine, bill_from_dict

from .test_bills import DAN, _billing, sheet



def order(number="04-15631-29818", total=54.80, make="Ford", model="Escape", vendor="EBAY", lines=None, tag=""):
    ls = [("", make, model, "", total, "high")] if lines is None else lines
    return sheet(vendor=vendor, number=number, total=total, lines=ls, tag=tag)


def dan(j):
    next(x for x in j.k.team if x.name == "Dan Driver").email = "dan@example.com"
    return j.k.snapshot().person("Dan Driver")


def mail(j, subject, text, media=(), mid="m1", frm="dan@example.com"):
    em = I.from_postmark({"MessageID": mid, "Subject": subject, "TextBody": text, "FromFull": {"Email": frm}})
    return j.handle_inbound("email", frm, text, list(media), email=em)


@pytest.fixture
def j(make):
    j = make()
    j.db.put(costs.START_KEY, "2026-12-01")
    j.db.put(billcom.KEY_ON, "1")
    _billing(j)
    dan(j)
    return j


def the_cost(j, car="c2"):
    (x,) = costs.lines(j, car_id=car)
    return x


def test_names():
    for n in ("EBAY", "eBay", "ebay.com", "eBay Motors"):
        assert stores.named(n) == "eBay"
    for n in ("Amazon.com", "AMZN Mktp US", "Amazon Business", "amazon.com, Inc."):
        assert stores.named(n) == "Amazon"
    for n in ("", None, "Amazon Auto Glass", "Bayside", "Mahorsky"):
        assert stores.named(n) == ""


def test_text_with_the_stock_number(j):
    r = j.handle_inbound("sms", DAN, "4790 tail light", media=[(order(), "image/jpeg")])
    d = bills.docs(j)[-1]
    assert d["status"] == "filed" and d["vendor"] == "eBay", r
    x = the_cost(j)
    assert (x["kind"], x["paid_by"], x["paid_to"], x["amount"]) == ("Parts", costs.CREDIT_CARD, "eBay", 54.80)
    assert x["receipt_key"] == d["storage_key"]
    assert not billcom.sends(j) and "paid" in billcom.blocker(j, d).lower()
    assert "Which" not in r[0]


@pytest.mark.parametrize("subject,text", [("4790", ""), ("Fwd: Order confirmed", "Stock #4790\n\nKevin\n717-555-0100"),
                                          ("receipt for 4790", "see attached")])
def test_email_subject_or_body(j, subject, text):
    mail(j, subject, text, [(order(vendor="Amazon.com", number="112-1234567-1234567"), "image/png")])
    assert bills.docs(j)[-1]["status"] == "filed"
    assert the_cost(j)["paid_to"] == "Amazon"
    assert not I.rows(j, status=I.NEW)


def test_any_vendor_receipt(j):
    r = j.handle_inbound("sms", DAN, "4790", media=[(order(vendor="NAPA"), "image/jpeg")])
    assert "Which vendor" in r[0]
    j.handle_inbound("sms", DAN, "NAPA")
    d = bills.docs(j)[-1]
    assert d["status"] == "filed" and d["vendor"] == "NAPA" and bills.lines(j)[-1]["car_id"] == "c2"


def test_stock_number_in_the_vendor_answer(j):
    for tag, said in (("a", ["NAPA 4790"]), ("b", ["4790", "NAPA"])):
        j.handle_inbound("sms", DAN, "", media=[(order(vendor="NAPA", tag=tag, number=tag, total=len(said)), "image/jpeg")])
        for s in said:
            r = j.handle_inbound("sms", DAN, s)
        d = bills.docs(j)[-1]
        assert d["vendor"] == "NAPA" and d["status"] == "filed", r


def test_only_the_senders_own_words_and_whole_numbers(j):
    snap = j.k.snapshot()
    assert not bills.said_cars(snap, "$4790 paid, 4790.00, order 04-4790-1, x@4790.com")
    assert not bills.said_cars(snap, "fyi\n---------- Forwarded message ---------\nitem 4790")
    assert [c.id for c in bills.said_cars(snap, "for #4790, thanks")] == ["c2"]


def test_paper_for_another_make_or_two_cars_goes_to_a_person(j):
    j.handle_inbound("sms", DAN, "4790", media=[(order(make="Honda", model="Accord"), "image/jpeg")])
    j.handle_inbound("sms", DAN, "4790 and 4800", media=[(order(number="n2", total=9.0), "image/jpeg")])
    a, b = bills.lines(j)
    assert a["status"] == b["status"] == "review"
    assert "c2" in a["suggest"] and set(b["suggest"]) >= {"c2", "c3"}
    assert not costs.lines(j)


def test_asks_for_the_stock_number_and_takes_the_answer(j):
    r = j.handle_inbound("sms", DAN, "", media=[(order(), "image/jpeg")])
    assert "Which car" in r[0] and "4790" in r[0] and "eBay order #04-15631-29818" in r[0]
    assert "4800 is" in j.handle_inbound("sms", DAN, "4800")[0]  # a Camry: not filed
    assert not costs.lines(j)
    j.handle_inbound("sms", DAN, "4790")
    assert the_cost(j)["amount"] == 54.80


def test_two_open_orders(j):
    for n, t in (("04-15631-29818", 54.80), ("20-15587-08338", 64.65)):
        j.handle_inbound("sms", DAN, "", media=[(order(number=n, total=t), "image/jpeg")])
    assert "which order" in j.handle_inbound("sms", DAN, "4790")[0]
    j.handle_inbound("sms", DAN, "08338 4790")
    assert the_cost(j)["amount"] == 64.65


def test_emailed_answer_quotes_the_order(j):
    q = mail(j, "Order", "", [(order(), "image/png")])[0]
    mail(j, "Re: Glenside Auto Sales", f"4790\n\nKevin\n\nOn Mon, Dec 28, 2026 Glenside wrote:\n> {q}", mid="m2")
    assert the_cost(j)["amount"] == 54.80


def test_stuck_receipts_file_themselves(j):
    """The four on the Costs page Dec 28, kept before Jimmy read the message: no line read, or no car."""
    base = dict(source="email", sender="Dan Driver", sender_kind="team", from_addr="dan@example.com", vendor="EBAY",
                vendor_key="ebay", doc_type="invoice", status="review", assigned_to=bills.BILLING, content_type="image/png",
                storage_key="k")
    def rd(lines):
        return {"doc_type": "invoice", "vendor": "EBAY", "total": 70.14, "lines": lines, "invoices": [], "paid": "unpaid"}
    ln = {"year": "", "make": "Ford", "model": "Escape", "car_id": "", "amount": 70.14, "description": ""}
    one = bills._ins(j, bills.bill_docs, **base, total=70.14, doc_number="1", message="4790", reading=rd([]))
    two = bills._ins(j, bills.bill_docs, **base, total=60.0, doc_number="2", message="4790", reading=rd([ln]))
    bills._ins(j, bills.bill_lines, doc_id=two, n=1, make="Ford", model="Escape", amount=60.0, status="review",
               vendor_key="ebay", doc_type="invoice", written_id="")
    three = bills._ins(j, bills.bill_docs, **base, total=50.0, doc_number="3", message="", reading=rd([]))
    I._ins(j, ts=j.now(), from_addr="dan@example.com", subject="4790", body="", status="auto")
    none = bills._ins(j, bills.bill_docs, **{**base, "from_addr": "x@example.com"}, total=40.0, doc_number="4", message="",
                      reading=rd([]))
    snap = j.k.snapshot()
    assert bills.recheck(j, snap) == 3 and bills.recheck(j, snap) == 0
    assert {bills.doc(j, i)["status"] for i in (one, two, three)} == {"filed"}
    assert bills.doc(j, none)["status"] == "review"
    assert sorted(x["amount"] for x in costs.lines(j, car_id="c2")) == [50.0, 60.0, 70.14]
    # the one with nothing to go on can be filed by hand now (its page used to have no box at all)
    p = snap.person("Bev Billing")
    d = bills.doc(j, none)
    assert "file_total" in bills.doc_page_body(j, snap, d, "/x", "/f", lambda c: "")
    assert "No single car" in bills.act(j, snap, p, none, {"action": "file_total", "stock": "zzz9"})
    assert not bills.lines(j, doc_id=none)
    assert "Added a cost: $40.00" in bills.act(j, snap, p, none, {"action": "file_total", "stock": "4790"})


def test_wrong_car_is_not_put_back(j):
    j.handle_inbound("sms", DAN, "4790", media=[(order(vendor="NAPA"), "image/jpeg")])
    j.handle_inbound("sms", DAN, "NAPA")
    snap = j.k.snapshot()
    d, ln = bills.docs(j)[-1], bills.lines(j)[-1]
    bills.act(j, snap, snap.person("Bev Billing"), d["id"], {"action": "unfile", "line": str(ln["id"])})
    assert bills.recheck(j, snap) == 0


def test_costs_page_offers_the_cars(j):
    j.handle_inbound("sms", DAN, "", media=[(order(), "image/jpeg")])
    h = costs.bills_section(j, lambda d: f"/dashboard/bills/{d['id']}")
    assert "name=car value='c2'" in h and "eBay order" in h
    assert "eBay" in costs.payees(j, j.k.snapshot()) and "Amazon" in bills.vendor_names(j.k.snapshot())


def test_one_line_at_the_order_total():
    rd = bill_from_dict(json.loads(order(total=60.0).split(b"BILLSHEET")[1]))
    rd.lines = [BillLine(make="Ford", model="Ranger", amount=25.0, description="lamp"),
                BillLine(make="Ford", model="Ranger", amount=30.0, description="bulb")]
    stores.tidy(rd)
    assert [(x.amount, x.description) for x in rd.lines] == [(60.0, "lamp; bulb")]


def test_years_a_part_fits():
    assert stores._years("Tail light 2018-2022 Ford") == set(range(2018, 2023))
    assert stores._years("2019-21 Ranger") == {2019, 2020, 2021}


FWD = """4790

---------- Forwarded message ---------
From: eBay <ebay@ebay.com>
Subject: Order confirmed

Order number: 04-15631-29818
Tail light 2018-2022 Ford Escape
Order total: $54.80
"""


def test_forwarded_order_email_with_no_attachment(j):
    seen = []
    def read(blob, ctype, hint=""):
        seen.append((blob, ctype))
        return bill_from_dict(json.loads(order().split(b"BILLSHEET")[1]))
    j.brain.read_bill = read
    mail(j, "Fwd: Order confirmed", FWD, [(b"logo", "image/png")])
    assert len(seen) == 1 and seen[0][1] == "application/pdf" and seen[0][0].startswith(b"%PDF")
    assert the_cost(j)["amount"] == 54.80
    mail(j, "Fwd: Order confirmed", FWD, mid="m2")  # sent twice
    assert len(costs.lines(j)) == 1 and len(seen) == 1


def test_not_an_order_email(j):
    p = dan(j)
    def em(**k):
        return stores.order_email({"subject": "Fwd: Order confirmed", "text": FWD, "from_addr": "dan@example.com", **k}, p)
    assert em()
    assert em(subject="Fwd: Your refund") is None
    assert em(text=FWD.replace("ebay@ebay.com", "x@notebay.com")) is None
    assert em(text=FWD.replace("total: $54.80", "shipped")) is None
    assert em(text=FWD + "\n04-15631-29819") is None
