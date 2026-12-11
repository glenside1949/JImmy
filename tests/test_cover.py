"""Covering for someone who is out, and permanent handoffs (Marc, Dec 11)."""
from datetime import date

from jimmy import approvals as A
from jimmy import assign, cover, todo
from tests.conftest import texts_to

SAM, JOEY, DAN, BODY = "+17175550203", "+17175550204", "+17175550206", "+17175550101"


def _people(j):
    snap = j.k.snapshot()
    return snap, snap.person("Ben Catanese"), snap.person("Sam Manager"), snap.person("Dan Driver")


def _estimate(j):
    j.handle_inbound("sms", BODY, "4821", media=[
        (b"ESTIMATE stock 4821 TOTAL $640.00 work: rear bumper", "image/jpeg"), (b"<before>", "image/jpeg")])


def test_only_managers_and_owners_set_covers(make):
    j = make()
    snap, ben, sam, dan = _people(j)
    msg = cover.set_cover(j, snap, dan, "Sam Manager", "Joey Parts", date(2026, 12, 14), date(2026, 12, 16), False)
    assert "Only managers" in msg and not cover.active(j)
    assert "different" in cover.set_cover(j, snap, ben, "Sam Manager", "Sam Manager", date(2026, 12, 14),
                                           date(2026, 12, 15), False)
    assert "before the first" in cover.set_cover(j, snap, ben, "Sam Manager", "Joey Parts", date(2026, 12, 16),
                                                 date(2026, 12, 14), False)


def test_temporary_cover_routes_page_texts_and_approvals_then_reverts(make, clock):
    j = make()
    j.run()
    snap, ben, sam, dan = _people(j)
    msg = cover.set_cover(j, snap, ben, "Sam Manager", "Dan Driver", date(2026, 12, 14), date(2026, 12, 15), False,
                          "vacation")
    assert "Dan Driver is covering for Sam Manager" in msg
    assert any("Sam Manager is out through" in b for b in texts_to(j, DAN))
    assert cover.stand_in(j, "Sam Manager") == "Dan Driver" and cover.covering(j, "Dan Driver") == ["Sam Manager"]
    # Dan now has a manager's role: board, car edits, covers
    assert assign.can_manage(j, dan)
    # Sam's estimate goes to Dan, marked for Sam; nothing goes to Sam
    before_sam = len(texts_to(j, SAM))
    _estimate(j)
    est = j.db.estimates(step_id="s1")[0]
    assert est["approver"] == "Sam Manager"  # Kintone and the log still say it's Sam's to approve
    assert len(texts_to(j, SAM)) == before_sam
    assert any(b.startswith("[For Sam Manager]") and f"Y{est['id']}" in b for b in texts_to(j, DAN))
    # Dan's page shows Sam's items, labeled
    snap = j.k.snapshot()
    dan = snap.person("Dan Driver")
    tasks = todo.tasks_for(j, snap, dan)
    appr = [t for t in tasks if t.id.startswith("appr:")]
    assert appr and appr[0].group == "Covering for Sam Manager" and appr[0].for_name == "Sam Manager"
    html = todo.render(j, snap, dan, "/t/x")
    assert "You're covering for Sam Manager" in html and "name=for value='Sam Manager'" in html
    assert "Covering for Sam Manager" in html
    # Dan approves by text, with Sam's limit; it's recorded as Dan's decision
    j.handle_inbound("sms", DAN, f"Y{est['id']}")
    s1 = j.k.snapshot().step("s1")[1]
    assert s1.estimate_status == "Approved" and s1.estimate_approved_by == "Dan Driver"
    assert s1.owner == "Sam Manager"  # never changed in Kintone
    assert j.db.events("message_rerouted") and j.db.events("cover_set")
    # Sam's page while out says who covers
    assert "Dan Driver is covering for you" in todo.render(j, snap, snap.person("Sam Manager"), "/t/y")
    # the day after the last day: back to Sam by itself
    clock.set(2026, 12, 16, 10)
    j.run()
    assert cover.stand_in(j, "Sam Manager") == "Sam Manager" and not cover.covering(j, "Dan Driver")
    assert j.db.events("cover_ended")
    assert any("Sam Manager is back today" in b for b in texts_to(j, DAN))
    snap = j.k.snapshot()
    assert not [t for t in todo.tasks_for(j, snap, snap.person("Dan Driver")) if t.for_name]
    assert not assign.can_manage(j, snap.person("Dan Driver"))


def test_cover_page_clear_marks_absent_persons_item(make):
    j = make()
    j.run()
    snap, ben, sam, dan = _people(j)
    cover.set_cover(j, snap, ben, "Sam Manager", "Joey Parts", date(2026, 12, 14), date(2026, 12, 14), False)
    snap = j.k.snapshot()
    joey = snap.person("Joey Parts")
    mine = [t for t in todo.tasks_for(j, snap, joey) if t.for_name and ("seen", "Got it") in t.actions]
    assert mine
    t = mine[0]
    assert todo.act(j, joey, t.id, "seen", {"for": "Sam Manager"}) == "Cleared."
    snap = j.k.snapshot()
    assert t.id not in {x.id for x in todo.tasks_for(j, snap, snap.person("Joey Parts"))}
    assert j.db.events("covered_task_cleared")


def test_future_cover_starts_on_its_day_and_can_be_cancelled(make, clock):
    j = make()
    snap, ben, sam, dan = _people(j)
    cover.set_cover(j, snap, ben, "Sam Manager", "Joey Parts", date(2026, 12, 16), date(2026, 12, 18), False)
    assert cover.stand_in(j, "Sam Manager") == "Sam Manager" and len(cover.upcoming(j)) == 1
    clock.set(2026, 12, 16, 9)
    j.run()
    assert cover.stand_in(j, "Sam Manager") == "Joey Parts"
    rid = cover.active(j)[0]["id"]
    assert "back" in cover.end_cover(j, ben, rid)
    assert cover.stand_in(j, "Sam Manager") == "Sam Manager"


def test_chain_and_no_loops(make):
    j = make()
    snap, ben, sam, dan = _people(j)
    d = date(2026, 12, 14)
    cover.set_cover(j, snap, ben, "Sam Manager", "Joey Parts", d, d, False)
    cover.set_cover(j, snap, ben, "Joey Parts", "Dee Detail", d, d, False)
    assert cover.stand_in(j, "Sam Manager") == "Dee Detail"
    assert set(cover.covering(j, "Dee Detail")) == {"Sam Manager", "Joey Parts"}
    assert "Pick someone else" in cover.set_cover(j, snap, ben, "Dee Detail", "Sam Manager", d, d, False)


def test_permanent_handoff_moves_open_work_and_keeps_history(make):
    j = make()
    j.run()
    _estimate(j)
    snap, ben, sam, dan = _people(j)
    open_before = [s.id for c in snap.cars for s in c.open_steps() if s.owner == "Sam Manager"]
    done_before = [s.id for c in snap.cars for s in c.steps if s.owner == "Sam Manager" and not s.is_open]
    msg = cover.set_cover(j, snap, ben, "Sam Manager", "Joey Parts", None, None, True)
    assert f"Moved {len(open_before)} open steps" in msg and "1 estimate" in msg
    snap = j.k.snapshot()
    assert all(snap.step(sid)[1].owner == "Joey Parts" for sid in open_before)
    assert all(snap.step(sid)[1].owner == "Sam Manager" for sid in done_before)  # history keeps the name
    assert A.pending_for(j, "Joey Parts", covered=False)
    assert len(j.db.events("handoff_step")) == len(open_before) and j.db.events("handoff")
    # anything still naming Sam keeps going to Joey, with no end date
    assert cover.stand_in(j, "Sam Manager") == "Joey Parts"
    assert cover.active(j)[0]["end"] is None


def test_cover_page_render_and_form(make):
    j = make()
    snap, ben, sam, dan = _people(j)
    html = cover.render(j, snap, ben, "/t/ben")
    assert "Who is out" in html and "Permanent" in html and "Sam Manager" in html
    msg = cover.act(j, ben, {"absent": "Sam Manager", "cover": "Joey Parts", "kind": "temp",
                             "start": "2026-12-14", "end": "2026-12-18", "note": "vacation"})
    assert "covering" in msg
    html = cover.render(j, j.k.snapshot(), ben, "/t/ben", msg)
    assert "Sam Manager &rarr; Joey Parts" in html and "Back early" in html
    assert j.db.events("cover_page_action")


def test_cover_routes(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/p.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    j = appmod.jimmy
    team = j.k.snapshot().team
    boss = next(p for p in team if p.role.lower() in ("owner", "manager"))
    staff = next((p for p in team if p.role.lower() not in ("owner", "manager")), None)
    other = next(p for p in team if p.name != boss.name)
    path = "/t/" + todo.page_link(j.cfg, boss.name, j.db).split("/t/")[1]
    assert "Who's covering" in c.get(path).text
    assert "Who is out" in c.get(path + "/cover").text
    r = c.post(path + "/cover", data={"absent": other.name, "cover": boss.name, "kind": "temp",
                                      "start": j.today().isoformat(), "end": j.today().isoformat()})
    assert r.status_code == 200 and "covering for" in r.text
    if staff is not None and not cover.covering(j, staff.name):
        spath = "/t/" + todo.page_link(j.cfg, staff.name, j.db).split("/t/")[1]
        assert c.get(spath + "/cover").status_code == 404
