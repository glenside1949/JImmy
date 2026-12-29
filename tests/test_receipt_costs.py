"""Every receipt with a stock number becomes a cost, with the vendor picked (Marc, Dec 29: "I don't want Jimmy just to
file it to the car. I want the number of the receipt added as a cost and the vendor selected")."""
import json

import pytest

from jimmy import billcom, bills, costreview, costs

from .test_bills import DAN, _billing, sheet


def receipt(vendor="NAPA", total=84.17, lines=None, tag="", handwritten=False, category="Parts", paid="paid", how="card",
            number=None, amount=None):
    ls = [("", "", "", "", total if amount is None else amount, "high")] if lines is None else lines
    d = json.loads(sheet(vendor=vendor, number=number, total=total, lines=ls).split(b"BILLSHEET")[1])
    d.update(handwritten=handwritten, category=category, paid=paid, paid_how=how)
    return (tag + "BILLSHEET" + json.dumps(d)).encode()


def text(j, body, *blobs):
    return j.handle_inbound("sms", DAN, body, media=[(b, "image/jpeg") for b in blobs])[0]


@pytest.fixture
def j(make):
    j = make()
    j.db.put(costs.START_KEY, "2026-12-01")
    j.db.put(billcom.KEY_ON, "1")
    _billing(j)
    return j


def live(j, car="c2"):
    return [x for x in costs.lines(j, car_id=car) if x["status"] == "active"]


def test_printed_receipt(j):
    r = text(j, "4790", receipt(amount=79.41))  # the line without tax: the receipt's total is the cost
    (x,) = live(j)
    assert (x["amount"], x["paid_to"], x["kind"], x["paid_by"]) == (84.17, "NAPA", "Parts", costs.CREDIT_CARD)
    assert x["receipt_key"] and "Which vendor" not in r
    assert "Added a cost: $84.17 to 4790, parts, NAPA, credit card" in r


def test_vendor_on_the_list_and_typed_in_the_message(j):
    text(j, "4790", receipt(vendor="SAMPLE MECHANIC LLC", category="Service"))
    text(j, "4790 from Sample Mechanic", receipt(vendor="Some Pad", handwritten=True, total=20.0, category="Service"))
    assert [x["paid_to"] for x in live(j)] == ["Sample Mechanic", "Sample Mechanic"]


def test_handwritten_or_no_name_still_asks_then_adds_the_cost(j):
    for n, kw in enumerate(({"handwritten": True}, {"vendor": ""}, {"vendor": "Glenside Auto Sales"})):
        r = text(j, "4790", receipt(total=10.0 + n, tag=str(n), **kw))
        assert "Which vendor" in r and len(live(j)) == n
        assert "Added a cost" in text(j, "Mahorsky")
    assert {x["paid_to"] for x in live(j)} == {"Mahorsky"}


def test_unpaid_bill_is_a_vendor_bill_cost_and_goes_to_billcom_once(j):
    text(j, "4790", receipt(paid="unpaid", how="", category="Service"))
    (x,) = live(j)
    assert x["paid_by"] == costs.VENDOR_BILL and len(billcom.sends(j)) == 1
    d, snap = bills.docs(j)[-1], j.k.snapshot()
    bills.set_paid(j, snap, snap.person("Bev Billing"), d["id"], "paid", "check")
    (x,) = live(j)
    assert x["paid_by"] == costs.CASH


def test_amount_that_cant_be_read_is_asked_for(j):
    blob = receipt(total=None, lines=[("", "", "", "", None, "low")])
    r = text(j, "4790", blob)
    assert "can't read the amount" in r and not live(j)
    text(j, "4800")  # not an amount
    assert not live(j)
    assert "Added a cost: $84.17" in text(j, "$84.17")
    assert live(j)[0]["paid_to"] == "NAPA"
    assert bills.answer_amount(j, j.k.snapshot(), j.k.snapshot().person("Dan Driver"), "$84.17") is None


def test_unreadable_amount_can_be_typed_on_the_page(j):
    text(j, "4790", receipt(total=None, lines=[("", "", "", "", None, "high")]))
    snap, d, ln = j.k.snapshot(), bills.docs(j)[-1], bills.lines(j)[-1]
    assert "name=amount" in bills.doc_page_body(j, snap, d, "/p", "/f", lambda c: "")
    p = snap.person("Bev Billing")
    f = {"action": "file", "line": str(ln["id"]), "stock": "4790"}
    assert "Type the amount" in bills.act(j, snap, p, d["id"], f)
    bills.act(j, snap, p, d["id"], {**f, "amount": "12.50"})
    assert live(j)[0]["amount"] == 12.5


def test_wrong_car_moves_the_cost(j):
    text(j, "4790", receipt())
    snap, d, ln = j.k.snapshot(), bills.docs(j)[-1], bills.lines(j)[-1]
    p = snap.person("Bev Billing")
    bills.act(j, snap, p, d["id"], {"action": "unfile", "line": str(ln["id"])})
    assert not live(j)
    bills.act(j, snap, p, d["id"], {"action": "file", "line": str(ln["id"]), "stock": "4800"})
    assert not live(j) and live(j, "c3")[0]["amount"] == 84.17


def test_never_twice(j):
    snap = j.k.snapshot()
    costs.add(j, snap.car("c2"), "Bev", {"kind": "Parts", "paid_by": costs.CASH, "amount": "84.17", "paid_to": "napa"})
    r = text(j, "4790", receipt())
    assert "already has a $84.17 cost" in r and len(live(j)) == 1
    text(j, "4800", receipt(total=5.0))
    costs.catch_up(j, snap)
    bills.recheck(j, snap)
    assert len(live(j, "c3")) == 1
    x = live(j, "c3")[0]
    costs.void(j, x["id"], "Bev", "typo")  # a person took it off: Jimmy doesn't put it back
    costs.catch_up(j, snap)
    assert not live(j, "c3")


def test_estimates_and_statements_are_never_costs(j):
    d = json.loads(receipt().split(b"BILLSHEET")[1])
    for t in ("estimate", "statement"):
        text(j, "4790", ("BILLSHEET" + json.dumps({**d, "doc_type": t})).encode())
    assert not live(j)


def test_step_estimate_isnt_counted_on_top_of_its_bill(j):
    snap = j.k.snapshot()
    car, s = next((c, s) for c in snap.cars for s in c.steps if s.vendor == "Sample Body Shop" and s.is_open)
    s.approved_estimate = 325.0
    assert [w for w in costreview._step_work(j, car, {}) if w["key"] == f"step:{s.id}"]
    text(j, car.stock, receipt(vendor="Sample Body Shop", total=325.0, paid="unpaid", how="", category="Body"))
    assert s.id in costs.step_ids(j)
    assert not [w for w in costreview._step_work(j, car, {}, costs.step_ids(j)) if w["key"] == f"step:{s.id}"]


def test_receipts_from_this_morning_catch_up(j, clock):
    clock.set(2026, 12, 29, 6)
    text(j, "4790", receipt())
    with j.db.engine.begin() as c:
        c.execute(costs.cost_lines.delete())
    bills.recheck(j, j.k.snapshot())
    assert live(j)[0]["amount"] == 84.17


def test_a_strangers_receipt_waits_for_a_person(j):
    j.handle_inbound("sms", "+12155550000", "4790", media=[(receipt(paid="unpaid", how=""), "image/jpeg")])
    j.handle_inbound("sms", "+12155550000", "4790", media=[(receipt(vendor="eBay", total=9.0), "image/jpeg")])
    assert {d["status"] for d in bills.docs(j)} == {"need_vendor"} and not live(j) and not billcom.sends(j)
