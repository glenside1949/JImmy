"""Marc, Dec 22: from the run list, move a car to another auction date with a note, and its unfinished steps get new due dates."""
from datetime import date, timedelta

import pytest

from jimmy import auction, board, carpage, pulled, runmove, runorder, search, todo
from jimmy.models import DONE
from tests.conftest import texts_to
from tests.test_runnum import Raw

SALE, NEXT, LATER = date(2026, 12, 18), date(2026, 12, 29), date(2027, 1, 8)
F = "Number_7"
BEN, SAM = "+17175550201", "+17175550203"


@pytest.fixture
def jim(make, clock):
    clock.set(2026, 12, 16, 9)
    j = make(lean=True)
    j.run()
    j.kintone_raw = Raw({F: "Run #"})
    return j


def go(j, car, to=LATER, note="Waiting on the title", sale=SALE, **form):
    return runmove.move(j, j.k.snapshot(), {"sale": sale.isoformat(), "to": to.isoformat(), "car": car, "note": note, **form}, "Sam Manager")


def ids(j, sale):
    return [c.id for c in runorder.cars(j, j.k.snapshot(), sale)[0]]


def with_steps(j):
    return next(c for c in j.k.snapshot().cars if c.id in ids(j, SALE) and any(s.due for s in c.open_steps()))


def test_moves_the_car_resets_steps_and_clears_the_number(jim):
    car = with_steps(jim)
    jim.k.set_run_numbers(F, {car.id: "7"})
    done = {s.id: (s.due, s.planned_due) for s in car.steps if s.status == DONE}
    sent = len(jim.sms.sent) + len(jim.email.sent)
    r = go(jim, car.id)
    assert r["ok"] and "moved to the Fri 1/8 run" in r["msg"] and "planned back" in r["msg"] and "Run # (7) was cleared" in r["msg"]
    assert car.id not in ids(jim, SALE) and car.id in ids(jim, LATER)
    snap = jim.k.snapshot()
    now = snap.car(car.id)
    assert now.target_sale == LATER and not (now.details or {}).get(F)
    plan = jim.plan_steps(now, snap, LATER)
    assert plan and max(plan.values()) == jim.cutoff_for(LATER)
    for s in now.open_steps():
        assert s.planned_due == plan[s.id]
        before = next(x for x in car.steps if x.id == s.id).due
        assert s.due == (plan[s.id] if before and s.type != "Parts" else before)
    assert {s.id: (s.due, s.planned_due) for s in now.steps if s.status == DONE} == done
    assert len(jim.sms.sent) + len(jim.email.sent) == sent  # nobody is texted
    # the note shows on the new list and in the car's history; the old run has it as pulled
    assert "Moved here from 12/18: Waiting on the title (Sam Manager)" in auction.render(jim, snap, LATER, csv_base="/dashboard")
    assert any("Waiting on the title" in t for _, t, _ in carpage.history(jim, snap, now))
    p = pulled.is_pulled(jim, car.id, SALE)
    assert p["note"] == "Waiting on the title" and p["reason"] == pulled.AUTO_MOVED and p["new_run"] == LATER.isoformat()
    jim.run()
    assert not [f for f in pulled.for_sale(jim, SALE, flags=True) if f["car_id"] == car.id]  # not flagged a second time
    assert "Waiting on the title" in board.render(jim, jim.k.snapshot(), me="x")


def test_due_dates_that_stay_and_what_the_scorecard_sees(jim, clock):
    car = with_steps(jim)
    s = next(x for x in car.open_steps() if x.due)
    jim.k.update_step(s.id, {"due": date(2026, 12, 14), "original_due": date(2026, 12, 14)})  # already late
    go(jim, car.id)
    now = next(x for x in jim.k.snapshot().car(car.id).steps if x.id == s.id)
    assert now.due > date(2026, 12, 14) and now.original_due == date(2026, 12, 14)
    jim.k.update_step(s.id, {"due": date(2026, 12, 21), "original_due": date(2026, 12, 21)})  # on time: judged on the new day
    go(jim, car.id, date(2027, 1, 15), sale=LATER)
    now = next(x for x in jim.k.snapshot().car(car.id).steps if x.id == s.id)
    assert now.due == now.original_due == now.planned_due
    jim.k.update_step(s.id, {"type": "Parts", "due": date(2026, 12, 20)})  # the day ordered parts arrive is a fact
    go(jim, car.id, LATER, sale=date(2027, 1, 15))
    assert next(x for x in jim.k.snapshot().car(car.id).steps if x.id == s.id).due == date(2026, 12, 20)


def test_what_it_refuses(jim, clock, monkeypatch):
    a = ids(jim, SALE)[0]
    assert "Say why" in go(jim, a, note="  ")["msg"]
    assert not go(jim, a, date(2026, 12, 30))["ok"] and not go(jim, a, date(2026, 12, 11))["ok"] and not go(jim, a, SALE)["ok"]
    assert "12/29" in go(jim, a, date(2027, 1, 1))["msg"]  # the moved holiday Friday
    assert "isn't on this run" in go(jim, a, sale=NEXT)["msg"]
    assert a in ids(jim, SALE)
    with monkeypatch.context() as m:
        def boom(*_a):
            raise RuntimeError("Kintone 403")
        m.setattr(jim.k.inner, "update_car", boom)
        r = go(jim, a)
        assert not r["ok"] and "Kintone 403" in r["msg"] and not pulled.is_pulled(jim, a, SALE)
    jim.k.set_run_numbers(F, {a: "3"})
    with monkeypatch.context() as m:
        m.setattr(jim.k.inner, "set_run_numbers", boom)
        r = go(jim, a)  # the date still moves; the number is named
        assert r["ok"] and "by hand" in r["msg"] and a in ids(jim, LATER)


def test_nobody_is_told_to_call_manheim_and_moving_back_undoes_the_pull(jim, clock):
    """Marc, Dec 22: "Remove all tell manheim the cars are off the run updates from everyone"."""
    cars = ids(jim, SALE)[:3]
    clock.set(2026, 12, 17, 18, 30)  # after the cutoff: Manheim has the list
    jim.sms.sent.clear()
    for c in cars:
        assert "Tell" not in go(jim, c)["msg"]
        assert pulled.is_pulled(jim, c, SALE)["manheim"] == pulled.TOLD_NO  # still recorded on the board
    clock.set(2026, 12, 18, 8)
    jim.run()
    jim.run()
    assert not any("moved off" in t or "Tell Manheim" in t for _, t in jim.sms.sent)
    assert not any("moved off" in (m["body"] or "") for m in jim.db.held())
    assert go(jim, cars[0], SALE, "Title came in", sale=LATER)["ok"]
    assert not pulled.is_pulled(jim, cars[0], SALE) and cars[0] in ids(jim, SALE)


def test_already_told_later_runs_and_other_ways_to_change_the_date(jim):
    a, b, c = ids(jim, SALE)[:3]
    go(jim, a, told="1", reason="Mechanical problem")
    r = pulled.is_pulled(jim, a, SALE)
    assert r["manheim"] == pulled.TOLD_YES and r["reason"] == "Mechanical problem"
    go(jim, a, date(2027, 1, 15), sale=LATER)  # not this week's run: a move, not a pull
    assert not pulled.is_pulled(jim, a, LATER)
    # the car page and "Pull a car" reset the steps and clear the number the same way
    snap = jim.k.snapshot()
    sam = snap.person("Sam Manager")
    jim.k.set_run_numbers(F, {b: "4", c: "5"})
    snap = jim.k.snapshot()
    search.edit_car(jim, snap, sam, snap.car(b), {"target_sale": LATER.isoformat()})
    pulled.act(jim, snap, sam, {"action": "pull", "stock": snap.car(c).stock, "reason": "Body or cosmetic", "new_run": "next"})
    snap = jim.k.snapshot()
    for x in (b, c):
        car = snap.car(x)
        assert car.target_sale > SALE and not (car.details or {}).get(F)
        assert {s.id: s.planned_due for s in car.open_steps()} == jim.plan_steps(car, snap, car.target_sale)


def test_who_can_and_what_the_page_offers(jim, monkeypatch):
    from fastapi.testclient import TestClient

    from jimmy import app as appmod
    a = ids(jim, SALE)[0]
    monkeypatch.setattr(appmod, "jimmy", jim)
    c = TestClient(appmod.app)

    def link(n):
        return f"/t/{todo.code(jim.cfg, n, jim.db)}/auction"
    q = {"sale": SALE.isoformat(), "to": LATER.isoformat(), "car": a, "note": "Title"}
    for who in ("Dan Driver", "Sample Body Shop"):
        assert c.post(link(who) + "/date", data=q).status_code == 404
    assert "class='rmb" not in c.get(link("Dan Driver")).text
    page = c.get(link("Sam Manager")).text
    assert page.count("class='rmb") == len(ids(jim, SALE)) and "value='2026-12-29'" in page and "value='2026-12-18'>Fri" not in page
    assert c.post(link("Sam Manager") + "/date", data=q).json()["ok"] and a in ids(jim, LATER)
    assert runmove.sales(jim)[0] == SALE and all(y - x >= timedelta(days=4) for x, y in zip(runmove.sales(jim), runmove.sales(jim)[1:]))
