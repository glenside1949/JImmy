"""Drag a car across the recon board on a computer (Marc, Dec 22)."""
import importlib
import re

from jimmy import board, boardcols, todo
from jimmy import boardmove as M
from jimmy.models import DONE, NOT_SCHEDULED, SCHEDULED
from tests.conftest import texts_to

BODY = "+17175550101"


def _setup(make, **over):
    j = make(lean=True, **over)
    j.run()
    return j, j.k.snapshot()


def _go(j, snap, to, how, car="c1", who="Sam Manager", **extra):
    c = snap.car(car)
    return M.act(j, snap, snap.person(who), {"car": car, "to": to, "how": how, "was": M.version(c), **extra})


def test_vendor_step_needs_its_photos_and_estimate_to_be_marked_done(make):
    j, snap = _setup(make)  # c1: BodyShop (vendor), then Detail (in-house)
    p = M.plan(j, snap, snap.car("c1"), "Detail")
    done, first = p.choices
    assert done.blocked and not first.blocked
    out = _go(j, snap, "Detail", M.DONE_BEFORE)
    assert "not moved" in out
    assert [s.type for s in j.k.snapshot().car("c1").open_steps()] == ["BodyShop", "Detail"]
    j.k.update_step("s1", {"estimate_status": "Approved"})
    assert "completed photos" in M.plan(j, j.k.snapshot(), j.k.snapshot().car("c1"), "Detail").choices[0].blocked[0]
    j.k.update_step("s1", {"after_photos": 2})
    snap = j.k.snapshot()
    assert "BodyShop" not in _go(j, snap, "Detail", M.DONE_BEFORE)
    car = j.k.snapshot().car("c1")
    assert [s.type for s in car.open_steps()] == ["Detail"]
    assert next(s for s in car.steps if s.id == "s1").status == DONE
    assert j.db.events("board_move")[-1]["actor"] == "Sam Manager"


def test_do_it_first_keeps_the_other_step(make):
    j, snap = _setup(make)
    out = _go(j, snap, "Detail", M.FIRST)
    assert "now on Detail" in out
    car = j.k.snapshot().car("c1")
    assert [s.type for s in car.open_steps()] == ["Detail", "BodyShop"]
    assert dict((n, [c.id for c in cs]) for n, cs in boardcols.columns(j.k.snapshot()))["Detail"].count("c1") == 1


def test_drop_on_work_the_car_does_not_have_adds_a_step(make):
    j, snap = _setup(make)
    sent = len(j.sms.sent)
    out = _go(j, snap, "Glass", M.ADD_FIRST)
    assert "now on Glass" in out and "Pick a vendor" in out
    car = j.k.snapshot().car("c1")
    assert [s.type for s in car.open_steps()] == ["Glass", "BodyShop", "Detail"]
    new = car.open_steps()[0]
    assert new.status == NOT_SCHEDULED and not new.vendor and new.owner and "Sam Manager" in new.notes
    assert len(j.sms.sent) == sent  # a move by itself texts nobody
    # made up kinds of work and form steps can't be added
    snap = j.k.snapshot()
    for to in ("Nonsense", "Final inspection", "Transport", boardcols.PENDING_COL, boardcols.NO_STEPS):
        assert M.plan(j, snap, snap.car("c1"), to).refuse, to


def test_same_drop_twice_or_a_changed_car_moves_nothing(make):
    j, snap = _setup(make)
    was = M.version(snap.car("c1"))
    form = {"car": "c1", "to": "Glass", "how": M.ADD_FIRST, "was": was}
    sam = snap.person("Sam Manager")
    assert "now on Glass" in M.act(j, snap, sam, form)
    assert "nothing was moved" in M.act(j, j.k.snapshot(), sam, form)
    assert [s.type for s in j.k.snapshot().car("c1").open_steps()].count("Glass") == 1


def test_only_managers_and_not_while_on_the_road(make):
    j, snap = _setup(make)
    assert "Only a manager" in _go(j, snap, "Detail", M.FIRST, who="Dan Driver")
    for jb in j.db.jobs(car_id="c1"):
        j.db.update_job(jb["id"], status="cancelled")
    jid = j.db.add_job(car_id="c1", kind="to_vendor", step_id="s1", from_loc="Lot", to_loc="Sample Body Shop",
                       due=j.today().isoformat())
    j.db.update_job(jid, status="picked_up")
    assert "A driver has this car now" in M.plan(j, snap, snap.car("c1"), "Detail").refuse
    assert "not moved" in _go(j, snap, "Detail", M.FIRST)


def test_a_waiting_driver_move_to_the_wrong_stop_is_dropped(make):
    j, snap = _setup(make)
    for jb in j.db.jobs(car_id="c1"):
        j.db.update_job(jb["id"], status="cancelled")
    j.db.add_job(car_id="c1", kind="to_vendor", step_id="s1", from_loc="Lot", to_loc="Sample Body Shop",
                 due=j.today().isoformat())
    _go(j, snap, "Detail", M.FIRST)
    assert not j.db.jobs(car_id="c1")


def test_tell_the_vendor_only_when_ticked(make):
    for tick in (False, True):
        j = make(lean=True)
        j.k.inner.cars[0].steps.sort(key=lambda s: s.id != "s2")  # Detail first, then BodyShop
        for i, s in enumerate(j.k.inner.cars[0].steps):
            s.order = i
        j.k.inner._step("s1").status = NOT_SCHEDULED
        snap = j.k.snapshot()
        assert M.can_tell(snap, snap.car("c1"), "BodyShop")
        n = len(texts_to(j, BODY))
        out = _go(j, snap, "BodyShop", M.DONE_BEFORE, **({"tell": "1"} if tick else {}))
        assert "Detail marked done" in out
        assert (len(texts_to(j, BODY)) > n) == tick
        assert j.k.snapshot().step("s1")[1].status == (SCHEDULED if tick else NOT_SCHEDULED)


def test_ready_for_sale_and_cars_with_no_steps(make):
    j, snap = _setup(make)
    for s in ("s1", "s2"):
        j.k.update_step(s, {"estimate_status": "Approved", "after_photos": 1})
    snap = j.k.snapshot()
    out = _go(j, snap, boardcols.READY, M.DONE_BEFORE)
    assert "final check" in out and not j.k.snapshot().car("c1").open_steps()
    j.k.inner.cars[1].steps.clear()
    j.k.inner.cars[1].status = "IN STOCK"
    snap = j.k.snapshot()
    c = snap.cars[1]
    assert M.plan(j, snap, c, boardcols.READY).refuse
    assert any("hasn't been checked in" in n for n in M.plan(j, snap, c, "Mechanical").notes)


def test_order_is_kept_in_jimmy_when_kintone_has_no_steps_table(make, monkeypatch):
    """Dec 21: the live Inventory records have no Recon Steps table. Reordering crashed on it."""
    from jimmy.kintone import NoStepsTable
    j = make(lean=True)

    def no_table(*a):
        raise NoStepsTable("no table")
    monkeypatch.setattr(j.k.inner, "add_step", no_table)
    monkeypatch.setattr(j.k.inner, "reorder_steps", no_table)
    j.k.inner.cars[0].steps.clear()
    snap = j.k.snapshot()
    _go(j, snap, "Mechanical", M.ADD_FIRST)
    _go(j, j.k.snapshot(), "Glass", M.ADD_FIRST)
    assert [s.type for s in j.k.snapshot().car("c1").open_steps()] == ["Glass", "Mechanical"]
    _go(j, j.k.snapshot(), "Mechanical", M.FIRST)
    assert [s.type for s in j.k.snapshot().car("c1").open_steps()] == ["Mechanical", "Glass"]


def test_board_marks_cards_only_for_people_who_can_move(make):
    j, snap = _setup(make)
    assert "data-move=" not in board.render(j, snap)
    assert "data-move=" not in board.render(j, snap, me="x")
    html = board.render(j, snap, me="x", can_move=True)
    assert "data-move='/t/x/move'" in html and "data-car='c1'" in html
    assert "col empty' data-to='Glass'" in html
    plain = M.view_only(html)  # the dashboard's saved copy, shown to Billing
    assert "data-move=" not in plain and "<section class='col empty'" not in plain and M.HINT not in plain
    assert "data-to='BodyShop'" in plain and "data-to='Ready for sale'" in plain


def test_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/p.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    j = appmod.jimmy
    code = {n: todo.code(j.cfg, n, j.db) for n in ("Sam Manager", "Dan Driver")}
    r = c.get(f"/t/{code['Sam Manager']}/move", params={"car": "c1", "to": "Glass"})
    assert r.status_code == 200 and "Move the car" in r.text
    assert c.get(f"/t/{code['Dan Driver']}/move", params={"car": "c1", "to": "Glass"}).status_code == 404
    assert c.get("/dashboard/move", params={"car": "c1", "to": "Glass"}, follow_redirects=False).status_code == 303
    was = re.search(r"name=was value='([^']*)'", r.text).group(1)
    r = c.post(f"/t/{code['Sam Manager']}/move", data={"car": "c1", "to": "Glass", "how": "add_first", "was": was},
               follow_redirects=False)
    assert r.status_code == 303 and "now%20on%20Glass" in r.headers["location"]
    assert j.k.snapshot().car("c1").open_steps()[0].type == "Glass"


def test_board_uses_the_whole_screen_on_a_computer():
    """Marc, Dec 25: the recon board should be wider to show more columns. Phones keep one column per swipe."""
    from jimmy import boardcols
    desk, phone = boardcols.CSS.split("@media screen and (min-width:761px){")[1].split("@media screen and (max-width:760px){")
    assert "main:has(.cols){max-width:none" in desk and ".col{flex:1 0 230px" in desk
    assert ".col{flex-basis:84vw}" in phone
