"""Arbitration emails create and update Sales ARB / Purchase ARB claims (Marc, Dec 21: "emails should create
arbitrations and adjustments"; "We might receive them direct as well (not forwarded)")."""
import pytest

from jimmy import arbitration as A, arbmail, inbox as I, salearb as S
from tests.test_inbox import _email, _in

STEVE = "Hish, Steve (CAI - Hatfield) <Stephen.Hish@coxautoinc.com>"
RAM = ("Good morning,\n\nI have a 2013 Ram 1500 Tradesman Regular Cab Long Bed, VIN# 3C6JR7DT7DG509227 being arbitrated "
       "for structural damage, and cosmetic concerns lower bed side and lower door on the passenger side. The vehicle is "
       "going to Manheim Pittsburgh for inspection and Diana will reach out with results.\n\nThanks,\nStephen Hish\n"
       "Automotive Claims Specialist II\nArbitration Services\nMAA Hub")
TAHOE = ("Good morning,\n\nThe 2023 Chevrolet Tahoe PREMIER, VIN# 1GNSKSKD0PR537558 was being arbitrated for a cracked "
         "wheel. I am going to help out from the auction with a small adjustment to keep this sold. It will be closed "
         "out buyer bought shortly.\n\nThanks,\nStephen Hish\nArbitration Services")


def _fwd(subject, text, mid):
    body = (f"\n\n---------- Forwarded message ---------\nFrom: {STEVE}\nDate: Mon, Dec 21, 2026 at 9:38 AM\n"
            f"Subject: {subject}\nTo: ben <ben@glensideauto.com>\n\n{text}")
    return {**_email(f"Fwd: {subject}", body, sender="marc@example.com", name="Marc Rubino", mid=mid),
            "StrippedTextReply": ""}


def _direct(subject, text, mid):
    return _email(subject, text, sender="Stephen.Hish@coxautoinc.com", name="Hish, Steve (CAI - Hatfield)", mid=mid)


RAM_SUBJ = "S--2013 Ram 1500 Tradesman Regular Cab Long Bed, VIN# 3C6JR7DT7DG509227"
TAHOE_SUBJ = "S--2023 Chevrolet Tahoe PREMIER, VIN# 1GNSKSKD0PR537558"


@pytest.mark.parametrize("ro", [False, True])
def test_marcs_forward_makes_a_new_sales_arb_claim(make, ro):
    if True:
        j = make(read_only=ro)
        out = _in(j, _fwd(RAM_SUBJ, RAM, f"r{ro}"))
        rs = S.rows(j, "3C6JR7DT7DG509227")
        assert len(rs) == 1
        r = rs[0]
        assert r["outcome"] == S.PENDING and r["reason_type"] == "Structural" and "structural damage" in r["reason"]
        assert r["origin"] == "Email" and r["sale_where"] == "Manheim" and r["arb_on"] == j.today().isoformat()
        assert r["assigned_to"]  # on someone's list (Sale ARB role, else the escalation owner)
        assert any("Email from" in n["text"] and "Mail Desk #" in n["text"] for n in r["notes"])
        em = I.rows(j)[0]
        # a person checks it off (Marc, Dec 21): it stays on the Mail Desk until then, tagged on the page
        assert em["status"] == I.NEW and em["result"].startswith("Sales ARB new claim")
        assert em["why"] == "arbitration: on Sales ARB, check it"
        assert arbmail.unchecked(j, "sale", r["id"]) and "not checked yet" in arbmail.tag(j, "sale", r["id"])
        snap = j.k.snapshot()
        page = I.body(j, snap, "/x", lambda c: "/car", lambda r, i: "/f")
        assert "Checked: it&#x27;s right" in page or "Checked: it's right" in page
        assert "not checked yet" in S.render(j, snap, p=snap.person("Ben Catanese"))
        if not ro:  # live: Marc hears what Jimmy did
            assert any("Sales ARB new claim" in o and "check off" in o for o in out)
        assert not A.rows(j)  # nothing on the purchase side
        assert I.act(j, snap, snap.person("Dan Driver"), {"id": str(em["id"]), "action": "arb_ok"}).startswith("Only")
        assert I.act(j, snap, snap.person("Sam Manager"), {"id": str(em["id"]), "action": "arb_ok"}).startswith("Checked")
        assert I.get(j, em["id"])["status"] == I.DONE and not arbmail.unchecked(j, "sale", r["id"])
        assert "not checked yet" not in S.render(j, snap, p=snap.person("Ben Catanese"))


def test_wrong_claim_can_be_removed_and_put_on_the_other_page(make):
    j = make()
    _in(j, _direct(RAM_SUBJ, RAM, "w1"))
    em = I.rows(j)[0]
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    assert I.act(j, snap, sam, {"id": str(em["id"]), "action": "arb_undo"}).startswith("Removed")
    assert not S.rows(j)
    em = I.get(j, em["id"])
    assert em["status"] == I.NEW and "took off" in em["reading"]["arb_why"]
    assert "Put it on Sales ARB" in I.body(j, snap, "/x", lambda c: "/car", lambda r, i: "/f")


def test_adjustment_email_updates_the_open_claim(make):
    j = make()
    _in(j, _direct(TAHOE_SUBJ, TAHOE.replace("was being arbitrated", "is being arbitrated").split(" I am going")[0], "t0"))
    assert [r["outcome"] for r in S.rows(j, "1GNSKSKD0PR537558")] == [S.PENDING]
    _in(j, _fwd(TAHOE_SUBJ, TAHOE, "t1"))
    rs = S.rows(j, "1GNSKSKD0PR537558")
    assert len(rs) == 1 and rs[0]["outcome"] == S.ADJUSTED
    assert rs[0]["adjustment"] is None  # "a small adjustment" from the auction: no amount, not our cost
    assert any("no amount" in n["text"] for n in rs[0]["notes"])
    last = max(I.rows(j), key=lambda r: r["id"])
    assert "Price adjustment" in last["result"] and not last["reading"]["arb_done"]["new"]
    snap = j.k.snapshot()  # an update can't be removed, only fixed on the page
    assert I.act(j, snap, snap.person("Sam Manager"), {"id": str(last["id"]), "action": "arb_undo"}).startswith("Jimmy only")


def test_adjustment_with_an_amount_we_pay(make):
    j = make()
    _in(j, _direct(TAHOE_SUBJ, "The 2023 Chevrolet Tahoe VIN 1GNSKSKD0PR537558 is being arbitrated for a cracked "
                               "wheel. We settled with an adjustment of $450 to keep this sold.", "a1"))
    r = S.rows(j, "1GNSKSKD0PR537558")[0]
    assert r["outcome"] == S.ADJUSTED and r["adjustment"] == 450


def test_direct_and_forwarded_copies_count_once(make):
    j = make()
    _in(j, _direct(RAM_SUBJ, RAM, "d1"))
    _in(j, _fwd(RAM_SUBJ, RAM, "d2"))
    r = S.rows(j, "3C6JR7DT7DG509227")
    assert len(r) == 1 and len(r[0]["notes"]) == 1
    last = max(I.rows(j), key=lambda r: r["id"])
    assert last["result"].startswith("Already on Sales ARB") and last["status"] == I.AUTO


def test_typed_outcome_is_never_overwritten(make):
    j = make()
    _in(j, _direct(RAM_SUBJ, RAM, "x1"))
    r = S.rows(j, "3C6JR7DT7DG509227")[0]
    S.update(j, r["id"], "Rob", {"outcome": S.DENIED})
    _in(j, _direct(RAM_SUBJ, "The 2013 Ram VIN 3C6JR7DT7DG509227 being arbitrated: buyer bought, adjustment of $300 "
                             "to keep this sold.", "x2"))
    r = S.get(j, r["id"])
    assert r["outcome"] == S.DENIED


def test_purchase_side_claim_on_a_car_we_bought(make):
    j = make()
    _in(j, _direct("Arbitration claim stock 4821", "We received your arbitration claim on stock 4821. The seller "
                   "agreed to an adjustment of $650 to you.", "p1"))
    r = A.for_car(j, "c1")
    assert r is not None and r["status"] == A.RECEIVED and r["received"] == 650
    assert r["submitted_on"] == j.today().isoformat()
    assert I.rows(j)[0]["result"].startswith("Purchase ARB new claim")
    assert "not checked yet" in arbmail.tag(j, "purchase", r["id"])
    assert not [b for to, b in j.sms.sent if "arbitrat" in b.lower()]  # no texts


def test_unsure_stays_on_the_mail_desk_with_buttons(make):
    j = make()
    snap = j.k.snapshot()
    vin = next(c.vin for c in snap.cars if c.id == "c2")
    # reads like a buyer's claim, but the car is still in stock: a person decides
    _in(j, _direct("Arbitration", f"Your 2018 Ford VIN {vin} is being arbitrated for engine noise.", "u1"))
    em = I.rows(j)[0]
    assert em["status"] == I.NEW and "still in stock" in em["reading"]["arb_why"]
    assert not S.rows(j)
    page = I.body(j, snap, "/x", lambda c: "/car", lambda r, i: "/f")
    assert "Put it on Sales ARB" in page and "Put it on Purchase ARB" in page
    sam = snap.person("Sam Manager")
    msg = I.act(j, snap, sam, {"id": str(em["id"]), "action": "arb_sale", "arb_car": vin})
    assert msg.startswith("Sales ARB new claim")
    assert S.rows(j, vin)[0]["car_id"] == "c2"
    assert I.get(j, em["id"])["status"] == I.DONE
    # a vendor or someone without the role can't
    assert arbmail.by_hand(j, snap, snap.person("Dan Driver"), em, "sale").startswith("Only owners")


def test_other_emails_never_call_the_arbitration_reader(make):
    j = make()
    calls = []
    j.brain.read_arbitration = lambda **kw: calls.append(kw) or {}
    _in(j, _email("Cars not here", "Stock 4821 is not at the auction. Please pick up today."))
    assert calls == [] and I.rows(j)[0]["status"] == I.NEW
