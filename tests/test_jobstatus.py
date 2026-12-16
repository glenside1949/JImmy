"""Vendor job statuses (Marc, Dec 16): one tap on the vendor's page or a text,
shown on the board and car page, and a vendor waiting on us gets chased."""
from datetime import date

from jimmy import board, carpage, todo
from jimmy import jobstatus as JS
from jimmy.models import AT_VENDOR, EST_APPROVED, EST_PENDING, PROBLEM, SCHEDULED

from .conftest import texts_to

SAM = "+17175550203"  # Sam Manager, the step manager in the sample data
BEN = "+17175550201"


def _approved(j, sid):
    snap = j.k.snapshot()
    car, s = snap.step(sid)
    j._write_step(car, s, {"estimate_status": EST_APPROVED, "approved_estimate": 500.0}, "test", "test")
    return j.k.snapshot()


def test_derived_statuses(make):
    j = make()
    snap = j.k.snapshot()
    car, s = snap.step("s6")  # Mechanical, scheduled, no estimate yet
    assert JS.current(j, car, s).label == JS.NEEDS_EST
    j._write_step(car, s, {"estimate_status": EST_PENDING}, "t", "t")
    assert JS.current(j, car, s).label == JS.APPROVAL
    car, s = snap.step("s3")  # done
    assert JS.current(j, car, s).label in (JS.DONE_L, JS.PICKUP)
    car, s = snap.step("s2")  # no vendor yet
    assert JS.current(j, car, s).label == JS.NOT_SET


def test_vendor_taps_status_on_page(make, clock):
    j = make()
    snap = _approved(j, "s1")
    v = snap.person("Sample Body Shop")
    msg = todo.act(j, v, "step:s1", "status=working", {})
    assert "Working on it" in msg
    car, s = j.k.snapshot().step("s1")
    assert s.job_status == JS.WORKING and JS.current(j, car, s).label == JS.WORKING
    # the card shows it, with the status buttons
    html = todo.render(j, j.k.snapshot(), v, "/t/x")
    assert "Working on it" in html and "status=parts" in html and "status=glenside" in html
    # waiting on parts with the part's date
    msg = todo.act(j, v, "step:s1", "status=parts", {"what": "left fender", "eta": "2026-12-18"})
    assert "left fender" in msg and "12/18" in msg and "New date" in msg  # after the 12/15 due date
    car, s = j.k.snapshot().step("s1")
    assert s.waiting_on == "Parts" and s.job_status_eta == date(2026, 12, 18)
    ev = j.db.events(JS.EVENT, step_id="s1")
    assert [e["data"]["status"] for e in ev] == [JS.WORKING, JS.PARTS] and ev[1]["data"]["prev"] == JS.WORKING
    # back to work clears the waiting
    todo.act(j, v, "step:s1", "status=working", {})
    car, s = j.k.snapshot().step("s1")
    assert s.waiting_on == ""


def test_no_work_before_approval(make):
    j = make()
    snap = j.k.snapshot()
    v = snap.person("Sample Mechanic")
    msg = todo.act(j, v, "step:s6", "status=working", {})
    assert "don't start" in msg
    car, s = j.k.snapshot().step("s6")
    assert s.job_status == ""
    # car's here is fine, and moves the step to At vendor
    todo.act(j, v, "step:s6", "status=here", {})
    car, s = j.k.snapshot().step("s6")
    assert s.status == AT_VENDOR and s.job_status == JS.CAR_HERE
    assert car.current_location == "Sample Mechanic"


def test_waiting_on_glenside_texts_manager_then_reminds(make, clock):
    j = make()
    snap = _approved(j, "s1")
    v = snap.person("Sample Body Shop")
    msg = todo.act(j, v, "step:s1", "status=glenside", {"what": "keys"})
    assert "told Sam" in msg
    assert any("waiting on Glenside" in b and "keys" in b for b in texts_to(j, SAM))
    n = len(texts_to(j, SAM))
    snap = j.k.snapshot()
    assert "Vendors waiting on us" in board.render(j, snap)
    clock.set(2026, 12, 14, 11, 0)  # 1 working hour: nothing yet
    JS.tick(j, snap)
    assert len(texts_to(j, SAM)) == n
    clock.set(2026, 12, 14, 12, 5)  # 2 working hours: manager reminder, once
    JS.tick(j, snap)
    JS.tick(j, snap)
    assert len(texts_to(j, SAM)) == n + 1 and "reminder" in texts_to(j, SAM)[-1]
    clock.set(2026, 12, 14, 14, 5)  # 4 working hours: the escalation owner
    JS.tick(j, snap)
    assert any("waiting on Glenside" in b for b in texts_to(j, BEN))


def test_text_replies_set_status(make):
    j = make()
    _approved(j, "s1")
    j.handle_inbound("sms", "+17175550101", "4821 in progress")
    car, s = j.k.snapshot().step("s1")
    assert s.job_status == JS.WORKING
    j.handle_inbound("sms", "+17175550101", "4821 waiting on parts, friday")
    car, s = j.k.snapshot().step("s1")
    assert s.job_status == JS.PARTS and s.job_status_eta == date(2026, 12, 18)


def test_problem_and_extra_work_from_card(make):
    j = make()
    snap = _approved(j, "s1")
    v = snap.person("Sample Body Shop")
    assert "Say what" in todo.act(j, v, "step:s1", "problem", {})
    todo.act(j, v, "step:s1", "problem", {"more_note": "frame damage"})
    car, s = j.k.snapshot().step("s1")
    assert s.status == PROBLEM and JS.current(j, car, s).note == "frame damage"
    # a tap after the problem puts it back to work
    todo.act(j, v, "step:s1", "status=working", {})
    car, s = j.k.snapshot().step("s1")
    assert s.status == AT_VENDOR
    # found more work: an extra-work estimate, so the step waits on approval
    todo.act(j, v, "step:s1", "more_work", {"more_amount": "300", "more_note": "two more panels"},
             {"more_files": [(b"\xff\xd8jpg", "image/jpeg")]})
    car, s = j.k.snapshot().step("s1")
    assert JS.current(j, car, s).label in (JS.APPROVAL, JS.NEEDS_BEFORE)


def test_board_and_car_page_show_status(make):
    j = make()
    snap = _approved(j, "s1")
    v = snap.person("Sample Body Shop")
    todo.act(j, v, "step:s1", "status=parts", {"what": "bumper cover"})
    snap = j.k.snapshot()
    html = board.render(j, snap)
    assert "Waiting on parts" in html
    car = snap.car("c1")
    page = carpage.render(j, snap, car, "/c/x")
    assert "Waiting on parts" in page and "bumper cover" in page and "Status history" in page


def test_status_ignored_after_reassign(make):
    j = make()
    snap = _approved(j, "s1")
    v = snap.person("Sample Body Shop")
    todo.act(j, v, "step:s1", "status=working", {})
    car, s = j.k.snapshot().step("s1")
    j._write_step(car, s, {"vendor": "Second Body Shop"}, "t", "t")
    assert JS.current(j, car, s).label != JS.WORKING
