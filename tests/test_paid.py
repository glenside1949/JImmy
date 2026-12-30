"""Paid vs not paid invoices (Marc, Dec 17): only unpaid ones go to Bill.com; paid ones become costs;
unclear ones wait for billing."""
import json

from jimmy import billcom, bills, costs, todo

from .test_bills import FIVE, SAM, fwd, sheet
from .test_billcom import to_billcom, turn_on


def paid_sheet(paid, how="", why="", **kw):
    blob = sheet(**kw)
    head, data = blob.decode().split("BILLSHEET", 1)
    d = json.loads(data)
    d.update(paid=paid, paid_how=how, paid_why=why)
    return (head + "BILLSHEET" + json.dumps(d)).encode()


def _bev(j):
    from .test_bills import _billing
    _billing(j)


def test_paid_by_card_is_not_sent_and_becomes_a_credit_card_cost(make):
    j = make()
    turn_on(j)
    j.db.put(costs.START_KEY, "2026-01-01")
    r = fwd(j, SAM, paid_sheet("paid", "card", "Visa ending 4417", vendor="Sample Body Shop", number="P1",
                               total=325.0, lines=[FIVE[0]]), vendor="Sample Body Shop")
    d = bills.docs(j)[-1]
    assert bills.paid_state(d) == "paid" and not to_billcom(j)
    assert "won't go to Bill.com" in r[0]
    assert billcom.status_line(j, d) == ("no", "Already paid, so it doesn't go to Bill.com.")
    assert billcom.waiting(j) == []
    snap = j.k.snapshot()
    kind = costs.kind_for(snap, bills.lines(j, doc_id=d["id"])[0])
    cl = costs.lines(j, "c1")
    assert kind == "Body"  # step type BodyShop
    if kind:  # the recon step's type is a cost type: added straight away, the invoice as the receipt
        assert cl and cl[0]["paid_by"] == costs.CREDIT_CARD and cl[0]["amount"] == 325.0 and cl[0]["receipt_key"]
        assert "Added a cost: $325.00 to 4821, body, Sample Body Shop, credit card" in r[0]
    else:  # otherwise it waits on the Costs page with Credit card picked
        fw = costs.forwarded(j, snap)
        assert [ln["doc_id"] for ln, _d, _c in fw] == [d["id"]]


def test_paid_unknown_type_waits_on_costs_page_with_paid_by_picked(make):
    j = make()
    turn_on(j)
    j.db.put(costs.START_KEY, "2026-01-01")
    fwd(j, SAM, paid_sheet("paid", "check", "Check #2210", number="P2", total=325.0, lines=[FIVE[0]]))
    d = bills.docs(j)[-1]
    assert not to_billcom(j) and not costs.lines(j, "c1")
    snap = j.k.snapshot()
    html = costs.render_body(j, snap, "/x", "", "/r", lambda c: "/car", "/csv", bill_file=lambda d: "/f")
    assert "Already paid by check" in html and "<option selected>Cash / check</option>" in html
    assert costs.from_bill(j, snap, "Bev", {"bill_line": str(bills.lines(j, doc_id=d["id"])[0]["id"]),
                                            "kind": "Body", "paid_by": costs.CASH}).startswith("Added $325.00")


def test_unpaid_still_goes_to_billcom(make):
    j = make()
    turn_on(j)
    fwd(j, SAM, paid_sheet("unpaid", number="U1", total=325.0, lines=[FIVE[0]]))
    assert len(to_billcom(j)) == 1


def test_unclear_waits_for_billing_then_goes_when_marked_not_paid(make):
    j = make()
    turn_on(j)
    _bev(j)
    r = fwd(j, SAM, paid_sheet("unclear", why="PAID stamp but balance due $100", number="Q1", total=325.0,
                               lines=[FIVE[0]]))
    d = bills.docs(j)[-1]
    assert not to_billcom(j) and "waits for billing" in r[0]
    assert "can't tell if it's paid" in billcom.status_line(j, d)[1]
    snap = j.k.snapshot()
    bev = snap.person("Bev Billing")
    t = [t for t in todo.tasks_for(j, snap, bev) if t.id.startswith("billpaid:")]
    assert len(t) == 1 and t[0].title.startswith("Paid or not?") and "balance due $100" in t[0].detail
    assert not [t for t in todo.tasks_for(j, snap, snap.person("Dan Driver")) if t.id.startswith("billpaid:")]
    msg = todo.act(j, bev, t[0].id, "unpaid", {})
    assert msg.startswith("Marked not paid") and len(to_billcom(j)) == 1
    assert not [t for t in todo.tasks_for(j, j.k.snapshot(), bev) if t.id.startswith("billpaid:")]
    assert any(e["kind"] == "bill_paid_set" for e in j.db.events())


def test_person_can_change_paid_on_the_paper_page(make):
    j = make()
    turn_on(j)
    fwd(j, SAM, paid_sheet("paid", "card", number="C1", total=325.0, lines=[FIVE[0]]))
    d = bills.docs(j)[-1]
    snap = j.k.snapshot()
    html = bills.doc_page_body(j, snap, d, "/p", "/f", lambda c: "/car")
    assert "Already paid by card" in html and "It&#x27;s not paid" in html or "It's not paid" in html
    assert "Marked" not in bills.act(j, snap, snap.person("Dan Driver"), d["id"], {"action": "unpaid"})
    msg = bills.act(j, snap, snap.person("Sam Manager"), d["id"], {"action": "unpaid"})
    assert "Marked not paid" in msg and len(to_billcom(j)) == 1
