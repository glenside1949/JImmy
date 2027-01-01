"""A cost from the Inbox, and a photo of a check (Connor, Dec 30: Kevin's $250 transport check, "Transport X1")."""
import pytest

from jimmy import billcom, bills, costs, inboxcost, oldfiles
from jimmy import inbox as I

from .test_bills import _billing
from .test_oldfiles import mail as old_mail
from .test_dashboard import sign_in, site  # noqa: F401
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


def kevin(j, **kw):
    """The check for several cars, and a photo of the list (Marc, Dec 31)."""
    mail(j, [jpg("IMG_1994.jpeg", check(vendor="GB Cargo INC", total=1000.0)), jpg("list.jpeg", paper("other", lines=[]))],
         subject="3 vehicles transport from Pittsburgh", body="")
    r = I.rows(j)[0]
    return r, len(r["reading"]["suggestions"]) - 1


def test_one_check_for_several_cars_is_split_after_it_is_shown(j):
    r, i = kevin(j)
    ids = [c.stock for c in j.k.snapshot().cars][:3]
    said = act(j, action="do", add_car=" ".join(ids), **{f"s{i}": "1"})
    assert "Check how the amount is split" in said and not costs.lines(j)
    r = I.rows(j)[0]
    assert "split across 3 cars ($333.33 each)" in r["plan"][0]["label"] and len(r["car_ids"]) == 3
    act(j, action="confirm", p0="1", **{f"car_{c}": "1" for c in r["car_ids"]})
    got = costs.lines(j)
    assert sorted(x["amount"] for x in got) == [333.33, 333.33, 333.34] and len({x["car_id"] for x in got}) == 3
    assert len({x["receipt_key"] for x in got}) == 1 and "its share of $1,000.00 for 3 cars" in got[0]["note"]
    assert I.rows(j)[0]["status"] == I.DONE


def test_unticking_a_car_shows_the_new_split_first(j):
    r, i = kevin(j)
    act(j, action="do", add_car=" ".join(c.stock for c in j.k.snapshot().cars[:3]), **{f"s{i}": "1"})
    r = I.rows(j)[0]
    two = {f"car_{c}": "1" for c in r["car_ids"][:2]}
    assert "Check how the amount is split" in act(j, action="confirm", p0="1", **two) and not costs.lines(j)
    assert "$500.00 each" in I.rows(j)[0]["plan"][0]["label"]
    act(j, action="confirm", p0="1", **two)
    assert [x["amount"] for x in costs.lines(j)] == [500.0, 500.0]


def test_cars_read_off_the_list_photo(j, monkeypatch):
    kevin(j)
    cars = j.k.snapshot().cars[:3]
    seen = {}

    def plan(**k):
        seen.update(k)
        return {"actions": [{"kind": "cost", "cost_type": "Transport", "paid_by": "Cash / check", "paid_to": "GB Cargo INC", "amount": 900, "on": "2026-12-12",
                             "file": "IMG_1994.jpeg", "text": "", "stocks": [c.stock for c in cars]}], "question": ""}
    monkeypatch.setattr(j.brain, "plan_email", plan)
    act(j, action="do", prompt="split the check across the cars on the list")
    assert len(seen["images"]) == 2 and len(seen["every"]) >= 3 and seen["cars"] == []
    r = I.rows(j)[0]
    assert set(r["car_ids"]) == {c.id for c in cars}
    act(j, action="confirm", p0="1", **{f"car_{c.id}": "1" for c in cars})
    assert [x["amount"] for x in costs.lines(j)] == [300.0] * 3


def test_read_it_again_finds_the_cars_and_fills_in_the_split(j, monkeypatch):
    r, _ = kevin(j)
    cars = j.k.snapshot().cars[:2]
    monkeypatch.setattr(j.brain, "read_email", lambda **k: {"summary": "x", "cars": [{"stock": c.stock, "why": "on the list"} for c in cars], "suggestions": []})
    assert "read it again" in act(j, action="reread")
    s = I.rows(j)[0]["reading"]["suggestions"][-1]
    assert s["stocks"] == [c.stock for c in cars] and "$500.00 each" in s["label"]
    act(j, action="do", s0="1", **{f"car_{c.id}": "1" for c in cars})
    assert len(costs.lines(j)) == 2


def test_a_share_already_there_stops_all_of_it(j):
    r, i = kevin(j)
    cars = j.k.snapshot().cars[:2]
    costs.add(j, cars[1], "Bev", {"kind": "Transport", "paid_by": "Cash / check", "paid_to": "GB", "amount": "500", "on": ""})
    said = act(j, action="do", add_car=" ".join(c.stock for c in cars), **{f"s{i}": "1"})
    assert f"{cars[1].stock} already has a $500.00 cost" in said and len(costs.lines(j)) == 1


def test_the_answer_is_on_the_card_and_the_words_stay_in_the_box(site):  # noqa: F811
    j, c, _ = site
    kevin(j)
    mail(j, [], subject="Another one", body="hello", mid="p9")
    eid = next(r["id"] for r in I.rows(j) if "Pittsburgh" in r["subject"])
    sign_in(j, c, "boss@example.com")
    r = c.post("/dashboard/emails", data={"id": str(eid), "action": "do", "prompt": "zzz sort this out"}, follow_redirects=False)
    assert f"at={eid}" in r.headers["location"] and r.headers["location"].endswith(f"#e{eid}")
    page = c.get(r.headers["location"]).text
    assert f"id=e{eid}><p class=flash>" in page and page.count("class=flash>") == 1 and ">zzz sort this out</textarea>" in page
    I.reread_failed(j, eid, "RuntimeError('<overloaded>')")
    page = c.get("/dashboard/emails").text
    assert "Jimmy tried to read this again" in page and "&lt;overloaded&gt;" in page
    r = c.post("/dashboard/emails", data={"id": str(eid), "action": "resolve"}, follow_redirects=False)
    assert "#e" not in r.headers["location"] and "at=" not in r.headers["location"]


def test_open_cards_from_before_are_read_again_once_and_nothing_is_added(j, clock, monkeypatch):
    ready(j, clock)
    r, _ = kevin(j)
    I._upd(j, r["id"], reading={"suggestions": [], "summary": "old", "earlier": 7}, car_ids=[])  # as the old version left it
    mail(j, [jpg("b.jpeg", check(tag="b"))], subject="Handled by hand", body="", mid="p5")
    worked = I.rows(j)[0]
    I._upd(j, worked["id"], done_acts=[{"kind": "note", "text": "x"}], reading={"suggestions": []})
    cars = j.k.snapshot().cars[:2]
    calls = []

    def read(**k):
        calls.append(k["subject"])
        return {"summary": "new", "cars": [{"stock": c.stock, "why": "on the list"} for c in cars], "suggestions": []}
    monkeypatch.setattr(j.brain, "read_email", read)
    was = len(j.sms.sent), len(j.email.sent)
    oldfiles.hourly(j)
    oldfiles.hourly(j)
    assert calls == ["3 vehicles transport from Pittsburgh"]
    got = I.get(j, r["id"])
    assert got["reading"]["earlier"] == 7 and got["reading"]["summary"] == "new" and got["status"] == I.NEW
    assert "$500.00 each" in got["reading"]["suggestions"][-1]["label"] and len(got["car_ids"]) == 2
    assert not costs.lines(j) and (len(j.sms.sent), len(j.email.sent)) == was


def test_reading_again_never_undoes_what_someone_just_did(j, monkeypatch):
    r, _ = kevin(j)

    def read(**k):
        I._upd(j, r["id"], status=I.DONE)
        return {"summary": "new", "cars": [], "suggestions": []}
    monkeypatch.setattr(j.brain, "read_email", read)
    assert "already worked" in I.reread(j, j.k.snapshot(), r["id"]) and I.get(j, r["id"])["reading"]["summary"] != "new"


def test_a_failed_second_read_says_so_and_is_tried_again_the_next_hour(j, clock, monkeypatch):
    """Marc, Jan 1: "Im still seeing this in the inbox" - the card kept its old read and nothing said why."""
    ready(j, clock)
    r, _ = kevin(j)
    I._upd(j, r["id"], reading={"suggestions": [], "summary": "old"}, car_ids=[])
    cars = j.k.snapshot().cars[:2]
    how = {"mode": "down"}

    def read(**k):
        if how["mode"] == "down" or how["mode"] == "pictures" and k.get("images"):
            raise RuntimeError("overloaded")
        return {"summary": "new", "cars": [{"stock": c.stock, "why": "on the list"} for c in cars], "suggestions": []}
    monkeypatch.setattr(j.brain, "read_email", read)
    monkeypatch.setattr(oldfiles, "find", lambda *a: 1 / 0)  # trouble with the old files doesn't hold the cards up
    for how["mode"] in ("down", "down", "pictures"):
        with pytest.raises(ZeroDivisionError):
            oldfiles.hourly(j)
        got = I.get(j, r["id"])["reading"]
        assert got["summary"] == "old" and "overloaded" in got["reread_failed"]["why"]
    assert "couldn't open the pictures" in act(j, action="reread")
    how["mode"] = "up"
    with pytest.raises(ZeroDivisionError):
        oldfiles.hourly(j)
    got = I.get(j, r["id"])
    assert got["reading"]["summary"] == "new" and not got["reading"]["reread_failed"] and len(got["car_ids"]) == 2
