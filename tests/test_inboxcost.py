"""A cost from the Inbox, and a photo of a check (Connor, Dec 30: Kevin's $250 transport check, "Transport X1")."""
import pytest

from jimmy import billcom, bills, costs, inboxcost, oldfiles
from jimmy import inbox as I

from .test_bills import _billing
from .test_oldfiles import mail as old_mail
from .test_oldfiles import ready
from .test_papers import mail, paper

TYPED = ("Create a new cost for stock 4821. Type = Transport, Paid By = check, Paid to = Dokagc LLC, Amount = $250, "
         "Receipt date = 12/13. Attach IMG_1995.jpeg to this cost record.")


def check(tag="", lines=(), **kw):
    return paper("check", lines=list(lines), tag=tag, **{"vendor": "Dokagc LLC", "total": 250.0, "category": "Transport", "doc_number": "1187",
                                                         "doc_date": "2026-12-13", **kw})


def jpg(name, blob):
    return name, "image/jpeg", blob


@pytest.fixture
def j(make):
    j = make()
    j.db.put(costs.START_KEY, "2026-12-01")
    j.db.put(billcom.KEY_ON, "1")
    _billing(j)
    return j


def boss(j):
    return next(p for p in j.k.snapshot().team if p.role.lower() in ("owner", "manager"))


def act(j, p=None, **form):
    r = I.rows(j)[0]
    return I.act(j, j.k.snapshot(), p or boss(j), {"id": str(r["id"]), **form})


def test_connors_typed_cost_is_a_real_cost_with_its_picture(j):
    mail(j, [jpg("Image_1.jpeg", paper("vehicle_photo", lines=[], tag="v")), jpg("IMG_1995.jpeg", paper("other", lines=[]))], subject="Transport X1", body="")
    said = act(j, action="do", prompt=TYPED, add_car="4821")
    assert "Check what Jimmy will do" in said and not costs.lines(j)
    a = I.rows(j)[0]["plan"][0]
    assert I.describe(j, a) == "Add a $250.00 transport cost to 4821, paid to Dokagc LLC, Sun 12/13, with IMG_1995.jpeg"
    html = I.item_html(j, j.k.snapshot(), I.rows(j)[0], "/x", lambda c: "", lambda r, i: "", viewer=boss(j))
    assert "name=p0_amount value='250.00'" in html and "value='IMG_1995.jpeg' selected" in html
    assert "dded the transport cost to 4821" in act(j, action="confirm", p0="1", car_c1="1")
    c = costs.lines(j, "c1")
    assert [(x["amount"], x["kind"], x["paid_by"], x["paid_to"], x["paid_on"], x["added_by"]) for x in c] == \
        [(250.0, "Transport", "Cash / check", "Dokagc LLC", "2026-12-13", boss(j).name)]
    assert b'"other"' in j.photo_store.get(c[0]["receipt_key"])
    r = I.rows(j)[0]
    assert r["status"] == I.DONE and "250" not in r["result"]
    act(j, action="confirm", p0="1", car_c1="1")
    assert len(costs.lines(j)) == 1


def test_a_check_with_no_stock_number_is_offered_on_the_card(j):
    mail(j, [jpg("IMG_1995.jpeg", check())], subject="Transport X1", body="")
    r = I.rows(j)[0]
    assert r["why"] == "a photo of a check is attached" and not costs.lines(j)
    s = r["reading"]["suggestions"][-1]
    i = len(r["reading"]["suggestions"]) - 1
    assert (s["kind"], s["amount"], s["paid_to"], s["cost_type"], s["file"]) == ("cost", "250.00", "Dokagc LLC", "Transport", "IMG_1995.jpeg")
    assert "Tick or type the car" in act(j, action="do", **{f"s{i}": "1"})
    assert "fill in the amount" in act(j, action="do", add_car="4821", **{f"s{i}": "1", f"s{i}_amount": ""})
    assert "dded the transport cost" in act(j, action="do", add_car="4821", **{f"s{i}": "1"})
    assert [x["amount"] for x in costs.lines(j, "c1")] == [250.0]
    assert not billcom.sends(j)


def test_a_check_with_the_stock_number_goes_straight_on_the_car(j):
    r = mail(j, [jpg("a.jpeg", check())], subject="4821 transport", body="")
    assert "Added a cost: $250.00 to 4821, transport, Dokagc LLC, cash / check" in r[0]
    assert bills.docs(j)[0]["doc_number"] == "Check 1187" and not billcom.sends(j)
    assert not [x for x in I.rows(j) if x["status"] in I.OPEN]


def test_the_same_check_sent_again_with_its_stock_number(j):
    mail(j, [jpg("a.jpeg", check())], subject="Transport", body="")
    mail(j, [jpg("a.jpeg", check())], subject="4821", body="", mid="p2")
    mail(j, [jpg("a.jpeg", check())], subject="4821", body="", mid="p3")
    assert [x["amount"] for x in costs.lines(j, "c1")] == [250.0]


@pytest.mark.parametrize("kw", [{"category": "Other"}, {"confidence": "low"}, {"total": None}, {"vendor": ""}])
def test_a_check_that_isnt_plain_waits_for_a_person(j, kw):
    mail(j, [jpg("a.jpeg", check(**kw))], subject="4821", body="")
    assert not costs.lines(j) and [x for x in I.rows(j) if x["status"] == I.NEW]


def test_never_a_second_time(j):
    costs.add(j, j.k.snapshot().car("c1"), "Bev", {"kind": "Transport", "paid_by": "Cash / check", "paid_to": "Dokagc", "amount": "250", "on": ""})
    mail(j, [jpg("a.jpeg", check())], subject="4821", body="")
    assert not [s for s in I.rows(j)[0]["reading"]["suggestions"] if s.get("kind") == "cost"]
    act(j, action="do", prompt=TYPED, add_car="4821")
    assert "already has a $250.00 cost" in act(j, action="confirm", p0="1", car_c1="1")
    assert len(costs.lines(j)) == 1


def test_someone_who_cant_add_costs_asks_billing(j):
    dan = j.k.snapshot().person("Dan Driver")
    acts = I.clean_actions(j, j.k.snapshot(), [{"kind": "cost", "cost_type": "Transport", "paid_by": "check", "paid_to": "Dokagc LLC",
                                                "amount": 250, "on": "", "file": ""}], [j.k.snapshot().car("c1")], by=dan)
    assert [a["kind"] for a in acts] == ["ask"] and "$250.00 transport cost to 4821" in acts[0]["text"]


def test_jimmy_never_adds_a_suggested_cost_on_his_own(j):
    mail(j, [jpg("a.jpeg", check())], subject="Transport", body="")
    r = I.rows(j)[0]
    I._upd(j, r["id"], car_ids=["c1"], reading={**r["reading"], "suggestions": r["reading"]["suggestions"][-1:]})
    I.set_rule(j, boss(j), r["sender_key"], True)
    assert not I.auto_handle(j, j.k.snapshot(), r["id"]) and not costs.lines(j)


def test_typed_put_it_on_invoices(j, monkeypatch):
    mail(j, [jpg("a.jpeg", paper("vehicle_photo", lines=[]))], subject="FYI", body="")
    monkeypatch.setattr(j.brain, "plan_email", lambda **k: {"actions": [{"kind": "invoice", "text": "", "stocks": []}], "question": ""})
    act(j, action="do", prompt="put this on invoices")
    called = []
    monkeypatch.setattr(I, "to_bills", lambda *a: called.append(1) or "Got the invoice. See Office > Invoices.")
    act(j, action="confirm", p0="1")
    assert called and "Got the invoice" in I.rows(j)[0]["result"]


def test_the_old_file_scan_never_adds_kevins_check_but_fills_in_the_card(make, clock):
    j = make()
    ready(j, clock)
    blob = b"." * oldfiles.SMALL + check(doc_date="2026-12-20")
    eid = old_mail(j, jpg("IMG_1995.jpeg", blob), subject="Transport X1")
    I._upd(j, eid, car_ids=["c1"], reading={"suggestions": []})
    oldfiles.hourly(j)
    f = oldfiles.rows(j)[0]
    assert f["status"] == oldfiles.PERSON and "Inbox card" in f["what"] and not costs.lines(j)
    assert "dded the transport cost" in act(j, action="do", s0="1", car_c1="1")
    assert len(costs.lines(j, "c1")) == 1
    assert oldfiles.judge(j, j.k.snapshot(), oldfiles.rows(j)[0])[0] == oldfiles.DUP
    assert inboxcost.used(j, blob)
