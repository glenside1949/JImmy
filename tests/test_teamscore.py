"""Team scorecard (Marc, Dec 22): internal details, check-ins, final checks and driver moves by day and week, and
average response time per person."""
from datetime import date, timedelta

from sqlalchemy import insert

from jimmy import fixloc, teamasks, teamscore as TS
from jimmy.inspections import inspections
from tests.test_dashboard import sign_in, site  # noqa: F401


def _inspect(j, kind, who, car="c1", outcome="pass"):
    with j.db.engine.begin() as c:
        c.execute(insert(inspections).values(ts=j.now(), car_id=car, kind=kind, inspector=who, outcome=outcome, results="{}"))


def _get(j, week=""):
    return TS.collect(j, j.k.snapshot(), week)


def _step(j, car, typ, **kw):
    sid = j.k.add_step(car, {"type": typ, "vendor": "", "owner": "", "notes": "", "status": "Not scheduled", **kw})
    j.db.log("step_added", car_id=car, step_id=sid, type=typ)
    return sid


def _done(j, sid, who):
    car, s = j.k.snapshot().step(sid)
    j._mark_done(car, s, who, j.today())


def _resp(d, kind):
    return [(r.who, round(r.hours, 2)) for r in d.resp if r.kind == kind]


def test_checks_by_day_and_week(make, clock):
    j = make()
    clock.set(2026, 12, 11, 10)  # Friday, the week before
    _inspect(j, "checkin", "Dan Driver")
    clock.set(2026, 12, 14, 23, 30)  # late Monday in Pennsylvania, already Tuesday in UTC
    _inspect(j, "checkin", "Dan Driver", "c2")
    clock.set(2026, 12, 16, 10)
    _inspect(j, "checkin", "Dee Detail", "c3")
    _inspect(j, "final", "Dee Detail", "c3", "fail")
    d = _get(j)
    assert d.monday == date(2026, 12, 14)
    assert [(x.who, x.day.day) for x in d.week(d.checkins)] == [("Dan Driver", 14), ("Dee Detail", 16)]
    assert len(d.week(d.checkins, 1)) == 1 and [x.bad for x in d.week(d.finals)] == [True]
    old = _get(j, "2026-12-09")
    assert old.monday == date(2026, 12, 7) and len(old.week(old.checkins)) == 1
    assert _get(j, "2027-06-01").monday == d.monday and _get(j, "junk").monday == d.monday


def test_internal_details_leave_vendors_out_and_credit_the_detailer(make, clock):
    j = make()
    clock.set(2026, 12, 14, 9)
    mine, theirs = _step(j, "c5", "Detail"), _step(j, "c5", "Detail", vendor=j.k.snapshot().vendors[0].name)
    clock.set(2026, 12, 14, 12)
    _done(j, mine, "Sam Manager")  # the manager ticked it off: still Dee's work
    _done(j, theirs, "Sam Manager")
    d = _get(j)
    assert [x.who for x in d.week(d.details)] == ["Dee Detail"] and d.vendor_details == 1
    assert _resp(d, "Details") == [("Dee Detail", 3.0)]
    car, s = j.k.snapshot().step(mine)
    j._write_step(car, s, {"status": "Scheduled"}, "Sam Manager", "reopened")
    d = _get(j)
    assert not d.week(d.details)


def test_driver_moves_count_once_and_response_is_to_the_first_tap(make, clock):
    clock.set(2026, 12, 17, 9)
    j = make()
    j.run()  # sets up the auction drives
    clock.set(2026, 12, 17, 11)
    j.handle_inbound("sms", "+17175550206", "4830 picked up")
    clock.set(2026, 12, 17, 12)
    j.handle_inbound("sms", "+17175550206", "4830 delivered")
    snap = j.k.snapshot()
    fixloc.move(j, snap, snap.person("Dan Driver"), ["c1"], "lot:Manheim", "", "on car page")
    fixloc.move(j, j.k.snapshot(), snap.person("Sam Manager"), ["c2"], "lot:Manheim", "", "on car page")
    d = _get(j)
    assert sorted((x.who, x.sort) for x in d.week(d.drives) if x.who == "Dan Driver") == [
        ("Dan Driver", "delivered"), ("Dan Driver", "moved"), ("Dan Driver", "picked")]
    assert _resp(d, "Moves") == [("Dan Driver", 2.0)]
    html = TS.page(j, j.k.snapshot())
    drivers = html.split("id=drivers")[1].split("id=response")[0]
    assert "Dan Driver" in drivers and "Sam Manager" not in drivers  # the office fixing a location isn't driving


def test_office_marking_a_car_there_is_not_a_drive(make, clock):
    clock.set(2026, 12, 17, 9)
    j = make()
    j.run()
    snap = j.k.snapshot()
    fixloc.move(j, snap, snap.person("Sam Manager"), ["c5"], "auction", "", "on car page")
    d = _get(j)
    assert not [x for x in d.drives if x.sort == "delivered"] and not _resp(d, "Moves")


def test_response_time_is_working_hours_from_go_live(make, clock):
    j = make()
    snap = j.k.snapshot()
    boss, dee = snap.person("Sam Manager"), snap.person("Dee Detail")
    clock.set(2026, 12, 11, 14)  # Friday 2 PM; texting hours end at 3
    teamasks.post(j, snap, boss, None, "keys?", to=[dee])
    clock.set(2026, 12, 14, 9)  # Monday 9 AM: 1 hour Friday + 1 hour Monday
    a = teamasks.asks(j, to="Dee Detail")[0]
    teamasks.answer(j, snap, dee, a["id"], "in the box")
    assert _resp(_get(j), "Team asks") == [("Dee Detail", 2.0)]
    j.db.log("read_only_changed", read_only=False, ts=j.now() - timedelta(minutes=30))
    assert _resp(_get(j), "Team asks") == [("Dee Detail", 0.5)]
    teamasks.post(j, snap, boss, None, "title?", to=[dee])
    clock.set(2026, 12, 14, 12)
    assert _get(j).open_now["Dee Detail"] == [3.0]
    clock.set(2027, 2, 1, 9)
    assert not _resp(_get(j), "Team asks")  # out of the last 30 days


def test_final_check_waits_from_the_last_step(make, clock):
    j = make()
    clock.set(2026, 12, 14, 9)
    sid = _step(j, "c5", "Detail")
    _inspect(j, "final", "Sam Manager", "c5")  # nothing finished before it: no wait to measure
    clock.set(2026, 12, 14, 10)
    _done(j, sid, "Dee Detail")
    clock.set(2026, 12, 14, 14)
    _inspect(j, "final", "Sam Manager", "c5")
    assert _resp(_get(j), "Final checks") == [("Sam Manager", 4.0)]


def test_page_owners_only(site):
    j, c, _ = site
    _inspect(j, "checkin", "Dan <b>Driver")
    sign_in(j, c, "boss@example.com")
    r = c.get("/dashboard/team-scorecard")
    assert r.status_code == 200 and "Little history so far" in r.text and "Dan &lt;b&gt;Driver" in r.text
    for x in ("Internal details", "Check-ins", "Final checks", "Drivers", "Average response time"):
        assert f"<h3>{x}" in r.text
    assert "href='/dashboard/team-scorecard'" in r.text
    assert c.get("/dashboard/team-scorecard?week=2026-11-02").status_code == 200
    c.cookies.clear()
    assert c.get("/dashboard/team-scorecard", follow_redirects=False).status_code != 200
