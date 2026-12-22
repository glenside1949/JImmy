"""Marc, Dec 22: after a sale, move the cars that didn't sell to the next sale in one step."""
from datetime import date

import pytest

from jimmy import auction, carpage, nosale, pulled, runmove, runnum, runorder, todo
from jimmy.models import IN_STOCK, PENDING, SOLD
from tests.test_runnum import Raw

SALE, NEXT, LATER = date(2026, 12, 18), date(2026, 12, 29), date(2027, 1, 8)
F = "Number_7"


@pytest.fixture
def jim(make, clock):
    clock.set(2026, 12, 17, 9)
    j = make(lean=True)
    j.run()
    j.kintone_raw = Raw({F: "Run #"})
    ids = [c.id for c in auction.cars_for(j.k.snapshot(), SALE)]
    j.k.set_run_numbers(F, {x: str(i) for i, x in enumerate(ids, 1)})
    clock.set(2026, 12, 18, 17)  # sale day, after the sale
    return j


def left(j, sale=SALE):
    return [c.id for c in nosale.cars_for(j, j.k.snapshot(), sale)]


def go(j, ids, to=NEXT, **kw):
    return nosale.move(j, j.k.snapshot(), SALE, to, ids, kw.get("note", ""), "Sam Manager")


def page(j):
    return nosale.body(j, j.k.snapshot(), None, "/x", "/run", lambda c: "/car")


def raw_status(j, car_id, status):
    next(c for c in j.k.inner.cars if c.id == car_id).status = status


def state(j, ids):
    snap = j.k.snapshot()
    return {x: (snap.car(x).target_sale, runnum.number(snap.car(x), F),
                [(s.id, s.due, s.original_due, s.planned_due) for s in snap.car(x).steps]) for x in ids}


def test_moves_the_group_plans_the_steps_and_texts_nobody(jim):
    ids = left(jim)
    assert len(ids) >= 3
    assert page(jim).count("type=checkbox name=cars") == len(ids) and state(jim, ids) == state(jim, ids)  # looking changes nothing
    sent = len(jim.sms.sent) + len(jim.email.sent)
    assert go(jim, ids) == ""
    assert not left(jim) and set(left(jim, NEXT)) == set(ids)
    snap = jim.k.snapshot()
    for x in ids:
        car = snap.car(x)
        assert car.target_sale == NEXT and runnum.number(car, F) == ""
        assert {s.id: s.planned_due for s in car.open_steps()} == jim.plan_steps(car, snap, NEXT)
        assert not pulled.is_pulled(jim, x, SALE)
    assert any("No-sale 12/18" in t for _, t, _ in carpage.history(jim, snap, snap.car(ids[0])))
    assert runmove.notes(jim, NEXT)[ids[0]].startswith("Moved here from 12/18: No-sale 12/18")
    assert len(jim.sms.sent) + len(jim.email.sent) == sent
    jim.run()  # still sale day: they didn't leave the run early, so no flags and no "may need pulling" text
    assert not [r for r in pulled.for_sale(jim, SALE, flags=True) if r["car_id"] in ids]
    assert not [b for _, b in jim.sms.sent if "may need pulling" in b]


def test_pending_and_sold_never_move_and_pressing_twice_does_nothing(jim):
    a, b, c, *rest = left(jim)
    raw_status(jim, a, PENDING)
    assert a not in left(jim) and f"value='{a}'" not in page(jim)
    raw_status(jim, b, SOLD)  # sold while the page was open
    jim.k.inner.writes.clear()
    assert go(jim, [a, b]).startswith("Nothing moved")
    assert not jim.k.inner.writes
    assert go(jim, [a, b, c, c]) == ""
    got = {x.id: x for x in jim.k.inner.cars}
    assert got[a].target_sale == got[b].target_sale == SALE and got[c].target_sale == NEXT
    assert {w[1] for w in jim.k.inner.writes if w[0] == "car"} == {c}
    jim.k.inner.writes.clear()
    before = jim.db.get(nosale.KEY + SALE.isoformat())
    assert go(jim, [a, b, c]).startswith("Nothing moved") and not jim.k.inner.writes
    assert jim.db.get(nosale.KEY + SALE.isoformat()) == before  # Undo still knows the first press
    assert all(got[x].target_sale == SALE and got[x].status == IN_STOCK for x in rest)


def test_undo_puts_everything_back_but_not_what_changed_since(jim):
    ids = left(jim)
    before = state(jim, ids)
    go(jim, ids)
    rev = str(nosale._last(jim, SALE)["rev"])
    assert "nothing to undo" in nosale.undo(jim, jim.k.snapshot(), SALE, "99", "Sam Manager")
    assert f"{len(ids)} cars back" in nosale.undo(jim, jim.k.snapshot(), SALE, rev, "Sam Manager")
    assert state(jim, ids) == before and set(left(jim)) == set(ids)
    assert not runmove.notes(jim, NEXT) and not nosale.left_run(jim, ids[0], SALE)
    assert "nothing to undo" in nosale.undo(jim, jim.k.snapshot(), SALE, rev, "Sam Manager")
    go(jim, ids)
    rev = str(nosale._last(jim, SALE)["rev"])
    jim.k.inner.update_car(ids[0], {"target_sale": LATER})  # someone moved it on
    raw_status(jim, ids[1], PENDING)
    msg = nosale.undo(jim, jim.k.snapshot(), SALE, rev, "Sam Manager")
    assert f"{len(ids) - 2} car" in msg and "Left alone" in msg
    got = {x.id: x for x in jim.k.inner.cars}
    assert got[ids[0]].target_sale == LATER and got[ids[1]].target_sale == NEXT


def test_kintone_refuses_some_and_names_them(jim, monkeypatch):
    a, b, *_ = left(jim)
    real = jim.k.inner.update_car

    def some(car_id, ch):
        if car_id == a and "target_sale" in ch:
            raise RuntimeError("Kintone 403")
        return real(car_id, ch)
    monkeypatch.setattr(jim.k.inner, "update_car", some)
    assert go(jim, [a, b]) == ""
    stock = jim.k.snapshot().car(a).stock
    html = page(jim)
    assert "Kintone refused these" in html and f"{stock} (Kintone 403)" in html and "1 car moved to Tue 12/29" in html
    assert a in left(jim) and b not in left(jim) and runnum.number(jim.k.snapshot().car(a), F) != ""
    assert not nosale.left_run(jim, a, SALE)
    assert " checked" not in html  # the cars left after a first move start unticked

    def boom(*_a):
        raise RuntimeError("no permission")
    monkeypatch.setattr(jim.k.inner, "set_run_numbers", boom)
    c = left(jim)[1]
    assert go(jim, [c]) == "" and "Kintone kept their old run numbers" in page(jim)


def test_what_starts_unticked_and_when_it_shows(jim, clock):
    from jimmy import statements
    from tests.test_statements import _csv, _row
    a, b, c, *_ = left(jim)
    snap = jim.k.snapshot()
    statements.upload(jim, snap, "Marc Rubino", "s.csv", _csv(_row(snap.car(a).vin, when="2026/12/18 02:00:00 PM")))
    pulled.pull(jim, snap, snap.car(b), SALE, "Title or paperwork", "", "Sam Manager", "by hand", tell=False)
    html = page(jim)
    assert "says it sold for $10,000" in html and "Pulled from that run" in html
    assert f"value='{a}' aria" in html and f"value='{b}' aria" in html and f"value='{c}' checked" in html
    assert not go(jim, [c], to=date(2026, 12, 30)) == "" and not go(jim, [c], to=SALE) == "" and go(jim, []).startswith("Tick")

    def bar():
        return "from the Fri 12/18 sale still say" in auction.render(jim, jim.k.snapshot(), csv_base="/dashboard", edit=True)
    assert bar() and "still say" not in auction.render(jim, jim.k.snapshot(), csv_base="/dashboard")
    clock.set(2026, 12, 18, 9)  # sale morning: the cars are about to run
    assert not bar() and "hasn't run" in go(jim, [c])
    clock.set(2026, 12, 21, 9)  # days later, on the next run's list
    assert bar()


def test_holiday_sale_and_who_can(jim, clock, monkeypatch):
    from fastapi.testclient import TestClient

    from jimmy import app as appmod
    ids = left(jim)
    for x in ids:  # set to the Friday that moved to Tuesday 12/22
        jim.k.inner.update_car(x, {"target_sale": date(2026, 12, 25)})
    clock.set(2026, 12, 23, 8)
    assert nosale.last_sale(jim) == date(2026, 12, 22) and set(left(jim, date(2026, 12, 22))) == set(ids)
    monkeypatch.setattr(appmod, "jimmy", jim)
    c = TestClient(appmod.app)

    def link(n):
        return f"/t/{todo.code(jim.cfg, n, jim.db)}/auction/nosale"
    q = {"sale": "2026-12-22", "to": "2026-12-29", "action": "move", "cars": ids, "note": "No-sale 12/22"}
    for who in ("Dan Driver", "Sample Body Shop"):
        assert c.get(link(who)).status_code == 404 and c.post(link(who), data=q).status_code == 404
    html = c.get(link("Sam Manager")).text
    assert "No-sale 12/22" in html and html.count("type=checkbox name=cars") == len(ids)
    r = c.post(link("Sam Manager"), data=q)
    assert r.status_code == 200 and "moved to Tue 12/29" in r.text and "Undo" in r.text and set(left(jim, NEXT)) == set(ids)
    assert set(x.id for x in runorder.cars(jim, jim.k.snapshot(), NEXT)[0]) >= set(ids)
    jim.db.put("setting:read_only", "1")
    rev = nosale._last(jim, date(2026, 12, 22))["rev"]
    assert c.post(link("Sam Manager"), data={"sale": "2026-12-22", "action": "undo", "rev": rev}).status_code == 403
    assert set(left(jim, NEXT)) == set(ids)
