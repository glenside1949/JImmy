"""Connor, Dec 28: Kevin texted "Please add stock 301458 to 12.29 run list" and it went to the Inbox instead of being done."""
from datetime import date

import pytest

from jimmy import inbox as I, pulled, salecal, teamasks
from jimmy.models import PENDING, Person
from tests.test_carstatus import _raw
from tests.test_inbox import _email, _in

SAM, BEN = "+17175550203", "+17175550201"
TUE, JAN8 = date(2026, 12, 29), date(2027, 1, 8)


@pytest.fixture
def jim(make, clock):
    clock.set(2026, 12, 28, 10, 12)
    return make(lean=True)


def say(j, text, who=SAM):
    return " ".join(j.handle_inbound("sms", who, text))


def run_of(j, stock="4821"):
    return salecal.effective(next(c for c in j.k.snapshot().cars if c.stock == stock).target_sale, j)


@pytest.mark.parametrize("text", [
    "Please add stock 4821 to 12.29 run list", "add 4821 to the 12/29 run list", "Put 4821 on tomorrow's run list please",
    "Hey Jimmy, can you move 4821 to the Tuesday run?", "move 4821 to the 12/29/26 run list", "4821 needs to be added to the Dec 29th run",
    "Change target run date for stock #4821 to Tues 12-29", "Add the 2019 Honda Accord 4821 to the 12/29 sale",
    "Move 4821 from the 12/18 run list to 12/29", "add 004821 to the run list for 12/29. Thanks!"])
def test_a_clear_text_is_done(jim, text):
    got = say(jim, text)
    assert "4821 is on the Tue 12/29 run now." in got
    assert run_of(jim) == TUE and not I.rows(jim)
    assert "by text" in str(jim.db.events("field_change", car_id="c1"))
    assert "already on the Tue 12/29 run" in say(jim, text)


def test_two_cars_and_a_car_with_no_date(jim):
    jim.k.inner.update_car("c2", {"target_sale": None})
    got = say(jim, "Add 4821 and 4790 to the 1/8 run list")
    assert "4821, 4790 are on the Fri 1/8 run now." in got
    assert run_of(jim) == run_of(jim, "4790") == JAN8


@pytest.mark.parametrize("text", [
    "Don't add 4821 to the 12/29 run list", "Add 4821 to the 12/29 run list if the title came in", "Is 4821 on the 12/29 run list?",
    "Can 4821 go on the 12/29 run list?", "I added 4821 to the 12/29 run list", "4821 added to the 12/29 run list",
    "Add 4821 to the 12/29 run list and tell Dan to pick it up", "Rob said to put 4821 on the 12/29 run list",
    "add 4821 to 12/29 run list and 4790 to the 1/8 run list", "Add the Ford 4821 to the 12/29 run list",
    "Add 4821 to the Friday 12/29 run list", "Add 4821 to the 13/45 run list", "move 4821 to next Friday's run list",
    "Get 4821 to the 12/29 auction", "4821 needs to go to the 12/29 auction", "Pull 4821 for the 12/29 run list"])
def test_anything_else_is_left_for_a_person(jim, text):
    was = run_of(jim)
    say(jim, text)
    assert run_of(jim) == was
    assert not jim.db.events("run_date_text")


@pytest.mark.parametrize("text,said", [
    ("Add 4821 to the run list", "Which sale?"), ("Take 4821 off the 12/29 run list", "Which sale should 4821 go to instead?"),
    ("Add 999999 to the 12/29 run list", "I couldn't find 999999"), ("Add 4821 and 999999 to the 12/29 run list", "nothing was changed"),
    ("Add 4821 to the 1/1 run list", "That week's auction is Tue 12/29"), ("Add 4821 to the 12/30 run list", "has to be a sale day"),
    ("Add 4821 to the 12/22 run list", "is over")])
def test_what_it_cant_do_gets_a_real_answer(jim, text, said):
    was = run_of(jim)
    got = say(jim, text)
    assert said in got and "othing was changed" in got
    assert run_of(jim) == was and not I.rows(jim)


def test_pending_cars_kintone_errors_and_places(jim, monkeypatch):
    _raw(jim).cars[1].status = PENDING
    assert "4790 is marked Pending" in say(jim, "add 4790 to the 12/29 run list")
    monkeypatch.setattr(jim.k.inner, "update_car", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no permission")))
    got = say(jim, "add 4821 to the 12/29 run list")
    assert "4821 wasn't changed. Kintone didn't save it: no permission" in got and "run now" not in got


def test_a_place_is_still_a_move(jim):
    was = run_of(jim)
    say(jim, "Move 4821 to Manheim lot for the 12/29 run list")
    assert run_of(jim) == was and jim.k.snapshot().car("c1").current_location == "Manheim lot"


def test_leaving_this_weeks_run_counts_as_pulled(jim):
    say(jim, "add 4821 to the 12/29 run list")
    say(jim, "move 4821 to the 1/8 run list")
    assert run_of(jim) == JAN8 and pulled.is_pulled(jim, "c1", TUE)
    say(jim, "move 4821 to the 12/29 run list")
    assert run_of(jim) == TUE and not pulled.is_pulled(jim, "c1", TUE)


def _driver(j):
    _raw(j).team.append(Person(id="t9", name="Dan Driver", kind="team", mobile="+17175550209", role="Driver", opted_in=True))


@pytest.mark.parametrize("text", ["Add 4821 to the 12/29 run list", "Move 4821 to the 12/29 run list"])
def test_someone_who_cant_change_dates_goes_to_the_inbox(jim, text):
    if jim.k.snapshot().person("Dan Driver") is None:
        _driver(jim)
    was = run_of(jim)
    dan = jim.k.snapshot().person("Dan Driver")
    jim.handle_inbound("sms", dan.mobile, text)
    assert run_of(jim) == was and I.rows(jim)[0]["why"] == "Jimmy couldn't do all of this himself"


SUG = {"kind": "run_date", "status": "", "run_date": "2026-12-29", "label": "Put 4821 on the 12/29 run list", "to_people": [],
       "to_roles": [], "text": "Put 4821 on the 12/29 run list", "due": "today", "stocks": ["4821"]}


def _card(j, sg=SUG):
    _in(j, _email("Run list", "Please add stock 4821 to 12.29 run list"))
    r = I.rows(j)[0]
    I._upd(j, r["id"], reading={**r["reading"], "suggestions": [sg]}, car_ids=["c1"], status=I.NEW)
    return I.get(j, r["id"])


def _do(j, who, r, **f):
    snap = j.k.snapshot()
    return I.act(j, snap, snap.person(who), {"id": str(r["id"]), "action": "do", "car_c1": "1", **f})


def test_inbox_suggestion_changes_the_date_itself(jim):
    r = _card(jim)
    snap = jim.k.snapshot()
    html = I.item_html(jim, snap, r, "/x", lambda c: "/c", lambda r, i: "/f", viewer=snap.person("Ben Catanese"))
    assert "Jimmy will do this himself: Target Run Date Tue 12/29 for 4821" in html and "Jimmy will ask" not in html
    assert "4821 is on the Tue 12/29 run now" in _do(jim, "Ben Catanese", r, s0="1")
    assert run_of(jim) == TUE and I.get(jim, r["id"])["status"] == I.DONE and not teamasks.asks(jim)
    assert _do(jim, "Ben Catanese", r, s0="1").startswith("Already done")


def test_inbox_day_with_no_sale_is_asked_not_done(jim):
    was = run_of(jim)
    r = _card(jim, {**SUG, "run_date": "2026-12-30"})
    _do(jim, "Ben Catanese", r, s0="1")
    asks = teamasks.asks(jim, status="open")
    assert run_of(jim) == was and len(asks) == 1 and "Change Target Run Date on the car's page" in asks[0]["text"]


def test_typed_instruction_plans_it_first(jim, monkeypatch):
    monkeypatch.setattr(jim.brain, "plan_email", lambda **k: {"actions": [SUG], "question": ""})
    r, was = _card(jim, {**SUG, "kind": "ask", "to_roles": ["Manager"]}), run_of(jim)
    assert "Check what Jimmy will do" in _do(jim, "Ben Catanese", r, prompt="put it on the 12/29 run")
    assert run_of(jim) == was and "Jimmy does this himself: put 4821" in I.describe(jim, I.get(jim, r["id"])["plan"][0])
    _do(jim, "Ben Catanese", r, action="confirm", p0="1")
    assert run_of(jim) == TUE
