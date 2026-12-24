"""Do it in the Inbox does it (Marc, Dec 22: "I just want it removed as I OK'd it")."""
from jimmy import carstatus as CS, inbox as I, inboxdo as D, teamasks
from jimmy.models import IN_STOCK, PENDING, SOLD, Person
from tests.test_carstatus import _raw
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inbox import MISSING, _email, _in

BEN = "Ben Catanese"  # owner
SOLD_MSG = "4821 is sold retail and should be removed from Inventory."


def _billing(j, *names):
    for n in names:
        _raw(j).team.append(Person(id="x" + n, name=f"{n} Billing", kind="team", mobile=f"+1717555{len(n)}{ord(n[0])}", role="Billing",
                                   tags={"Billing": ["All"]}, opted_in=True))


def _item(j, sugs, text=SOLD_MSG):
    """An email read by Claude with these suggestions."""
    _in(j, _email("Text from Ben", text))
    r = I.rows(j)[0]
    I._upd(j, r["id"], reading={**r["reading"], "suggestions": sugs}, car_ids=["c1"], status=I.NEW)
    return I.get(j, r["id"])


def _do(j, who, r, **f):
    snap = j.k.snapshot()
    return I.act(j, snap, snap.person(who), {"id": str(r["id"]), "action": "do", "car_c1": "1", **f})


# what Claude wrote on Dec 22, before suggestions had a kind
OLD = {"label": "Remove 4821 from inventory as sold retail", "to_people": [], "to_roles": ["Billing"],
       "text": "4821 is sold retail. Please remove it from Inventory.", "due": "today", "stocks": ["4821"]}
FULL = {"s0": "1", "s0_st_c1": SOLD, "s0_date_c1": "2026-12-14", "s0_amt_c1": "$9,500", "s0_how_c1": "Retail"}


def test_owner_marks_it_sold_and_nobody_is_asked(make):
    j = make()
    _billing(j, "Eleanor", "Diane")
    r = _item(j, [OLD])
    n = len(j.sms.sent)
    html = I.item_html(j, j.k.snapshot(), r, "/x", lambda c: "/c", lambda r, i: "/f", viewer=j.k.snapshot().person(BEN))
    assert "Jimmy will do this himself" in html and "Jimmy will ask" not in html
    assert "<option selected>Retail</option>" in html and "value='' max='2026-12-14'" in html  # the date is never filled in
    # nothing runs while something is missing
    msg = _do(j, BEN, r, s0="1", s0_st_c1=SOLD, s0_how_c1="Retail")
    assert "fill in the sold date and the sold amount, or pick Pending" in msg
    assert I.get(j, r["id"])["status"] == I.NEW and j.k.snapshot().car("c1").status == IN_STOCK
    assert not teamasks.car_comments(j, "c1")
    msg = _do(j, BEN, r, **FULL)
    assert "Marked 4821 Sold (Retail" in msg and "9,500" not in msg
    car = j.k.snapshot().car("c1")
    assert (car.status, car.sold_price) == (SOLD, 9500.0)
    now = I.get(j, r["id"])
    assert now["status"] == I.DONE and "9,500" not in str(now) and "9500" not in str(now)
    assert not teamasks.asks(j) and len(j.sms.sent) == n
    assert _do(j, BEN, r, **FULL).startswith("Already done")
    assert len([x for x in CS.history(j)[CS.history(j).copy().popitem()[0]] if x["kind"] == "status"]) == 1


def test_pending_needs_nothing_and_kintone_refusing_changes_nothing(make, monkeypatch):
    j = make()
    r = _item(j, [OLD])
    real = _raw(j).set_status
    monkeypatch.setattr(_raw(j), "set_status", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no permission")))
    assert "Kintone refused it: no permission" in _do(j, BEN, r, s0="1", s0_st_c1=PENDING)
    assert I.get(j, r["id"])["status"] == I.NEW and not teamasks.car_comments(j, "c1")
    monkeypatch.setattr(_raw(j), "set_status", real)
    assert "Marked 4821 Pending in Jimmy and Kintone" in _do(j, BEN, r, s0="1", s0_st_c1=PENDING)
    assert j.k.snapshot().car("c1").status == PENDING


def test_someone_who_cant_change_it_asks_one_who_can(make):
    j = make()
    _billing(j, "Eleanor")
    r = _item(j, [{**OLD, "kind": "status", "status": "SOLD"}])
    msg = _do(j, "Eleanor Billing", r, **FULL)
    asks = teamasks.asks(j, status="open")
    assert len(asks) == 1 and "Status at the top of the car's page" in asks[0]["text"] and "Asked" in msg
    assert CS.can_set(j, j.k.snapshot().person(asks[0]["to_person"]))
    assert j.k.snapshot().car("c1").status == IN_STOCK


def test_a_role_ask_goes_to_one_person_once(make):
    j = make()
    _billing(j, "Eleanor", "Diane", "Kevin")
    sg = {"label": "Bill the transporter $200", "to_people": [], "to_roles": ["Billing"], "text": "Send a $200 bill.",
          "due": "today", "stocks": ["4821"]}
    r = _item(j, [sg, {**sg, "label": "Second", "text": "Another"}])
    html = I.item_html(j, j.k.snapshot(), r, "/x", lambda c: "/c", lambda r, i: "/f", viewer=j.k.snapshot().person(BEN))
    assert "Jimmy will ask <select" in html and "all 3 of them" in html
    _do(j, BEN, r, s0="1", s0_to="Kevin Billing")
    assert [a["to_person"] for a in teamasks.asks(j)] == ["Kevin Billing"]
    # the second press, from the same page
    assert _do(j, BEN, r, s0="1", s0_to="Kevin Billing").startswith("Already done: ")
    assert _do(j, BEN, r, s0="1").startswith("Already done: ")
    assert len(teamasks.asks(j)) == 1
    _do(j, BEN, r, s1="1", s1_to="*")
    assert len(teamasks.asks(j)) == 4
    # nothing picked: the one with the fewest open asks
    assert D.choices(j, j.k.snapshot(), sg, BEN)[0].name == "Diane Billing"


def test_typed_mark_it_sold(make):
    j = make()
    r = _item(j, [])
    assert _do(j, BEN, r, prompt="mark it sold").startswith("Check what Jimmy will do")
    r = I.get(j, r["id"])
    snap = j.k.snapshot()
    assert r["plan"][0]["kind"] == "status" and "Jimmy does this himself: mark 4821 Sold" in I.describe(j, r["plan"][0])
    assert "p0_date_c1" in I.item_html(j, snap, r, "/x", lambda c: "/c", lambda r, i: "/f", viewer=snap.person(BEN))
    f = {"id": str(r["id"]), "action": "confirm", "car_c1": "1", "p0": "1", "p0_st_c1": SOLD}
    assert "fill in the sold date" in I.act(j, snap, snap.person(BEN), f)
    f |= {"p0_date_c1": "2026-12-14", "p0_amt_c1": "9500", "p0_how_c1": "Retail"}
    assert "Marked 4821 Sold" in I.act(j, snap, snap.person(BEN), f)


def test_unticked_car_is_never_changed(make):
    j = make()
    r = _item(j, [OLD])
    assert "Tick the car to change" in _do(j, BEN, r, **{**FULL, "car_c1": ""})
    assert j.k.snapshot().car("c1").status == IN_STOCK


def test_resolved_takes_its_asks_off_lists_without_a_text(make, clock):
    j = make()
    _in(j, _email("Cars not here", MISSING))
    r = I.rows(j)[0]
    snap = j.k.snapshot()
    ben, dan = snap.person(BEN), snap.person("Dan Driver")
    I.act(j, snap, ben, {"id": str(r["id"]), "action": "do", "s0": "1", "car_c1": "1", "car_c2": "1"})
    other = teamasks._ins(j, teamasks.team_asks, from_person=BEN, to_person=dan.name, text="Other", due="2026-12-14", status="open")
    n, a = len(j.sms.sent), teamasks.asks(j, to=dan.name)[0]
    r = I.get(j, r["id"])
    assert "Resolved also takes it off Dan's list" in I.item_html(j, snap, r, "/x", lambda c: "/c", lambda r, i: "/f", viewer=ben)
    msg = I.act(j, snap, ben, {"id": str(r["id"]), "action": "resolve"})
    assert msg == "Marked resolved. Taken off Dan's list, no text sent." and len(j.sms.sent) == n
    assert [x["id"] for x in teamasks.asks(j, to=dan.name, status="open")] == [other]
    assert teamasks.answer(j, snap, dan, a["id"], "ok") == "That one is no longer needed."
    clock.set(2026, 12, 15, 10)
    teamasks.overdue_texts(j, snap)
    late = [b for _, b in j.sms.sent[n:] if "still waiting on you" in b]
    assert len(late) == 1 and "Other" in late[0]
    # put back: the suggestion can be used again
    I.act(j, snap, ben, {"id": str(r["id"]), "action": "reopen"})
    I.act(j, snap, ben, {"id": str(r["id"]), "action": "do", "s0": "1", "car_c1": "1", "car_c2": "1"})
    assert len(teamasks.asks(j, to=dan.name, status="open")) == 2


def test_jimmy_never_marks_a_car_sold_on_his_own(make):
    j = make()
    r = _item(j, [OLD])
    snap = j.k.snapshot()
    I.set_rule(j, snap.person(BEN), r["sender_key"], True)
    assert not I.auto_handle(j, snap, r["id"]) and j.k.snapshot().car("c1").status == IN_STOCK
