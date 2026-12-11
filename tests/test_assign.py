"""Vendor suggestions, reassigning a step, and reordering steps."""
import importlib

from jimmy import assign, carpage, todo
from jimmy.models import LOC_VENDOR, SCHEDULED
from tests.conftest import texts_to

BODY, BODY2, SAM = "+17175550101", "+17175550104", "+17175550203"


def test_suggest_ranks_vendors_for_the_step_type(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    _, s = snap.step("s1")  # BodyShop
    picks = assign.suggest(j, snap, s)
    names = [x["vendor"] for x in picks]
    assert set(names) == {"Sample Body Shop", "Second Body Shop"}  # only body shops
    assert "open car" in picks[0]["why"] and "day" in picks[0]["why"]


def test_nobody_but_managers_can_change_vendors(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    car, s = snap.step("s1")
    out = assign.assign(j, snap, snap.person("Dan Driver"), car, s, "Second Body Shop")
    assert "Only a manager" in out and j.k.snapshot().step("s1")[1].vendor == "Sample Body Shop"


def test_reassign_tells_both_vendors_and_starts_fresh(make):
    j = make(lean=True)
    j.run()
    j.handle_inbound("sms", BODY, "4821 estimate $900 bumper")
    snap = j.k.snapshot()
    car, s = snap.step("s1")
    j.k.update_car(car.id, {"current_location": "Sample Body Shop", "location_type": LOC_VENDOR})
    snap = j.k.snapshot()
    car, s = snap.step("s1")
    before_old = len(texts_to(j, BODY))
    out = assign.assign(j, snap, snap.person("Sam Manager"), car, s, "Second Body Shop", "too slow")
    assert "moved from Sample Body Shop to Second Body Shop" in out
    assert any("moved to another shop" in b and "pick the car up" in b for b in texts_to(j, BODY)[before_old:])
    assert any("assigned to you" in b and "ESTIMATE" in b for b in texts_to(j, BODY2))
    s = j.k.snapshot().step("s1")[1]
    assert s.vendor == "Second Body Shop" and s.status == SCHEDULED
    assert s.estimate is None and s.estimate_status == "" and s.approved_estimate is None and s.before_photos == 0
    assert j.k.inner._step("s1").vendor == "Second Body Shop"  # written to Kintone
    ests = j.db.estimates(step_id="s1")
    assert ests and all(e["status"] not in assign.OPEN_EST for e in ests)
    ev = j.db.events("vendor_reassigned")[-1]
    assert ev["data"]["old"] == "Sample Body Shop" and ev["data"]["reason"] == "too slow"
    # the car is at the old shop: the next run sets up a driver move to the new one
    j.run()
    jobs = j.db.jobs(car_id=car.id)
    assert jobs and jobs[-1]["from_loc"] == "Sample Body Shop" and jobs[-1]["to_loc"] == "Second Body Shop"


def test_reorder_moves_kintone_rows(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    car, s = snap.step("s2")
    out = assign.move(j, snap, snap.person("Sam Manager"), car, s, "up")
    assert "Detail → BodyShop" in out
    assert [x.id for x in j.k.inner.cars[0].steps] == ["s2", "s1"]
    assert [x.id for x in j.k.snapshot().car("c1").open_steps()] == ["s2", "s1"]
    assert "already at the top" in assign.move(j, j.k.snapshot(), snap.person("Sam Manager"),
                                               j.k.snapshot().car("c1"), j.k.snapshot().step("s2")[1], "up")


def test_one_tap_pick_from_the_list(make):
    j = make(lean=True)
    j.k.inner._step("s1").vendor = ""
    j.k.inner._step("s1").status = "Not scheduled"
    j.run()
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    t = next(t for t in todo.tasks_for(j, snap, sam) if t.id == "own:s1")
    assert t.group == "Pick a vendor" and t.actions[0][0].startswith("pick=")
    vendor = t.actions[0][0].removeprefix("pick=")
    out = todo.act(j, sam, "own:s1", t.actions[0][0], {})
    assert vendor in out and j.k.snapshot().step("s1")[1].vendor == vendor


def test_car_page_controls_only_for_managers(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    car = snap.car("c1")
    path = carpage.path(j.cfg, car)
    assert "Change vendor" not in carpage.render(j, snap, car, path)
    html = carpage.render(j, snap, car, path, snap.person("Sam Manager"), "x")
    assert "Change vendor" in html and "Earlier" in html
    assert "Change vendor" not in carpage.render(j, snap, car, path, snap.person("Dan Driver"), "x")


def test_car_page_actions_web(tmp_path, monkeypatch):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/d.db")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    J = appmod.jimmy
    car = J.k.snapshot().car("c1")
    path = carpage.path(J.cfg, car)
    me = todo.code(J.cfg, "Sam Manager", J.db)
    assert c.post(f"{path}/act", data={"me": "bad", "step": "s1", "action": "up"}).status_code == 403
    r = c.post(f"{path}/act", data={"me": me, "step": "s2", "action": "up"}, follow_redirects=False)
    assert r.status_code == 303
    page = c.get(r.headers["location"])
    assert "order is now" in page.text and "Change vendor" in page.text
