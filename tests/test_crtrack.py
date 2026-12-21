"""CR tracker: every car's CR status before the sale (Marc, Dec 21)."""
import json
from datetime import date

import pytest

from jimmy import carpage, crtrack as T, pulled, purchase
from jimmy.models import LOC_LOT, Car, Person
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inspections import _fake

SALE = date(2026, 12, 18)  # the clock is Mon Dec 14, 2026


def _car(j, cid, target=SALE, cr=None, on=None, notes=None, bought=date(2026, 10, 1), **kw):
    p = {k: v for k, v in (("run_cr", cr), ("run_cr_date", on), ("run_cr_notes", notes)) if v}
    c = Car(id=cid, stock=f"9{cid}", vin=f"1HGCM82633A0{cid}", year="2019", make="Honda", model="Accord EX",
            purchase_date=bought, target_sale=target, location_type=LOC_LOT, current_location="Main lot", purchase=p, **kw)
    _fake(j).cars.append(c)
    return c


def _row(j, c):
    return T.Tracker(j).row(j.k.snapshot().car(c.id))


def _boss(j):
    return Person(id="b", name="Boss", kind="team", role="Owner")


def test_finds_kintone_cr_fields_next_to_incoming_cr():
    f = {"A": "NUMBER", "B": "NUMBER", "C": "DATE", "D": "SINGLE_LINE_TEXT", "E": "FILE"}
    lbl = {"A": "Incoming CR", "B": "CR", "C": "CR Date", "D": "CR Notes", "E": "Incoming CR Report"}
    assert purchase.find_codes(f, lbl) == {"cr_score": "A", "run_cr": "B", "run_cr_date": "C", "run_cr_notes": "D",
                                           "cr_report": "E"}
    # only an Incoming CR in the form, whose code happens to be CR: it's not taken for the sale's CR
    assert purchase.find_codes({"CR": "NUMBER"}, {"CR": "Incoming CR"}) == {"cr_score": "CR"}


@pytest.mark.parametrize("cr,on,notes,want", [
    (None, None, None, T.NEED),
    (None, "2026-12-10", None, T.NEED),                      # dated, no number
    ("4.7", "2026-12-10", None, T.GOOD),
    ("4.7", "2026-12-10", "NEW CR 12/10 - BW-RSTK", T.GOOD),  # history, not a request
    ("3.9", "2026-12-10", "FIX-CR", T.REDO),
    ("5", "2026-12-10", "HAS 9/10 NEW CR BUT 5.0- RE-CR?", T.REDO),
    (None, "2026-12-10", "FIX - NEEDS NEW CR (OLD)", T.REDO),
    ("4.2", "2026-12-10", "NEW CR 12/10 - MILES FIXED", T.GOOD),
    ("3.6", "2026-12-10", "YELL - STRUCT - DO NOT FIX (DT)", T.GOOD),
    ("4.1", "2026-10-29", None, T.REDO),                     # 46 days old
    ("4.1", "2026-09-20", None, T.REDO),                     # before we bought it
    (None, None, "FINAL - SKIP - ROOF IS DISCOLORED", T.DECIDE),
    (None, "2026-12-10", "FINAL - CR GOOD - NO # CR - 1988 CAR", T.GOOD),
])
def test_status_on_a_run(make, cr, on, notes, want):
    j = make()
    r = _row(j, _car(j, "81", cr=cr, on=on, notes=notes))
    assert (r.status, r.run) == (want, SALE), r.why


def test_not_on_a_run_needs_no_cr(make):
    j = make()
    assert _row(j, _car(j, "81", target=None)).status == T.OFF
    c = _car(j, "82")
    pulled.pull(j, j.k.snapshot(), c, SALE, "Mechanical problem", "", "Boss", "by hand", tell=False)
    r = _row(j, c)
    assert r.status == T.OFF and r.why == "Pulled from its run"


def test_ran_and_did_not_sell_asks_a_person(make, clock):
    j = make()
    c = _car(j, "81", cr="4.6", on="2026-12-10")
    p = _car(j, "82", cr="4.6", on="2026-12-10")
    newer = _car(j, "83", cr="4.6", on="2026-12-19")
    j.db.put("runlist:2026-12-18", json.dumps([c.id, p.id, newer.id]))
    pulled.pull(j, j.k.snapshot(), p, SALE, "Mechanical problem", "", "Boss", "by hand", tell=False)
    clock.set(2026, 12, 21, 10)
    # still on last sale's date: not on a run, and it says to check the CR
    r = _row(j, c)
    assert r.status == T.OFF and "Ran Fri 12/18 and didn't sell" in r.why
    for x in (c, p, newer):
        next(k for k in _fake(j).cars if k.id == x.id).target_sale = date(2026, 12, 29)
    assert _row(j, c).status == T.DECIDE
    assert _row(j, p).status == T.GOOD and _row(j, newer).status == T.GOOD  # pulled = never ran; graded since
    snap = j.k.snapshot()
    T.act(j, snap, _boss(j), {"car": c.id, "action": "good"})
    assert _row(j, c).status == T.GOOD
    # doesn't sell again: back to a decision
    j.db.put("runlist:2026-12-29", json.dumps([c.id]))
    next(k for k in _fake(j).cars if k.id == c.id).target_sale = date(2027, 1, 8)
    clock.set(2026, 12, 30, 10)
    assert _row(j, c).status == T.DECIDE


def test_redo_clears_when_a_new_cr_comes_in(make):
    j = make()
    c = _car(j, "81", cr="4.6", on="2026-12-10", notes="FIX-CR")
    boss, snap = _boss(j), j.k.snapshot()
    T.act(j, snap, boss, {"car": c.id, "action": "redo", "why": "bumper painted"})
    r = _row(j, c)
    assert r.status == T.REDO and "bumper painted" in r.why
    assert "can't be in the future" in T.act(j, snap, boss, {"car": c.id, "action": "log", "cr": "4.8", "date": "2026-12-20"})
    T.act(j, snap, boss, {"car": c.id, "action": "log", "cr": "4.8", "date": "2026-12-14"})
    r = _row(j, c)
    assert (r.status, r.cr, r.source) == (T.GOOD, 4.8, "logged by Boss")  # the old Kintone note no longer counts
    T.act(j, snap, boss, {"car": c.id, "action": "unlog"})
    assert _row(j, c).cr == 4.6
    # Kintone's own new CR clears a redo too
    T.act(j, snap, boss, {"car": c.id, "action": "redo"})
    next(k for k in _fake(j).cars if k.id == c.id).purchase = {"run_cr": "4.9", "run_cr_date": "2026-12-14"}
    r = _row(j, c)
    assert (r.status, r.cr) == (T.GOOD, 4.9)


def test_future_date_is_flagged_and_does_not_beat_a_logged_cr(make):
    j = make()
    c = _car(j, "81", cr="4.4", on="2026-12-24")
    assert "future" in _row(j, c).warn
    T.act(j, j.k.snapshot(), _boss(j), {"car": c.id, "action": "log", "cr": "4.5", "date": ""})
    r = _row(j, c)
    assert r.cr == 4.5 and not r.warn


def test_only_the_right_people_change_it(make):
    j = make()
    c = _car(j, "81")
    staff = Person(id="s", name="Staff", kind="team", role="Staff")
    assert "Only owners" in T.act(j, j.k.snapshot(), staff, {"car": c.id, "action": "skip"})
    assert _row(j, c).status == T.NEED


def test_dashboard_drills_down(site):  # noqa: F811
    j, c, _ = site
    need, good = _car(j, "81", notes="=1+1"), _car(j, "82", cr="4.7", on="2026-12-10")
    _car(j, "83", target=None)
    sign_in(j, c, "boss@example.com")
    home = c.get("/dashboard/crs").text
    assert "CR tracker" in home and "CRs ready for the" in home and "Work these first" in home and "/training/crtracker" in home
    assert "/dashboard/crs/list?status=need&amp;run=2026-12-18" in home
    lst = c.get("/dashboard/crs/list?status=need&run=2026-12-18").text
    assert need.stock in lst and good.stock not in lst
    assert good.stock in c.get("/dashboard/crs/list?run=on&score=45").text
    assert all(s in c.get("/dashboard/crs/list").text for s in ("981", "982", "983"))
    assert c.get("/dashboard/crs/list?status=zzz&run=x&score=9&age=q").status_code == 200
    r = c.post("/dashboard/crs", data={"car": need.id, "action": "log", "cr": "4.6", "date": "2026-12-14",
                                       "back": "status=need&run=2026-12-18&next=//evil"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/dashboard/crs/list?status=need&run=2026-12-18&msg=")
    assert _row(j, need).status == T.GOOD
    csv_ = c.get("/dashboard/crs/list.csv?run=on").text
    assert "CR good" in csv_ and "'=1+1" in csv_ and "983" not in csv_
    car = j.k.snapshot().car(need.id)
    page = c.get("/dashboard" + carpage.path(j.cfg, car)).text
    assert "CR for the run" in page and "CR good" in page
    c.post("/dashboard/crs/settings", data={"max_days": "3"})
    assert _row(j, good).status == T.REDO and "crtrack" in c.get("/dashboard/settings/reports").text


def test_works_read_only(site):  # noqa: F811
    j, c, _ = site
    car = _car(j, "81")
    sign_in(j, c, "boss@example.com")
    j.cfg.read_only = True
    c.post("/dashboard/crs", data={"car": car.id, "action": "skip"})
    assert _row(j, car).status == T.SKIP


def test_rob_gets_one_item_for_the_next_run(make):
    j = make()
    team = _fake(j).team
    team += [Person(id="t20", name="Rob Owner", kind="team", mobile="717-555-0220", role="Owner"),
             Person(id="t21", name="Cory Manager", kind="team", role="Manager")]
    a, b = _car(j, "81"), _car(j, "82", cr="4.7", on="2026-12-10")
    later = _car(j, "83", target=date(2027, 1, 8))
    from jimmy import priority, todo
    snap = j.k.snapshot()
    rob, cory = snap.person("Rob Owner"), snap.person("Cory Manager")
    got = [t for t in todo.team_tasks(j, snap, rob) if t.id == "crs:next"]
    assert len(got) == 1 and a.stock in got[0].detail and b.stock not in got[0].detail and later.stock not in got[0].detail
    assert "Fri 12/18" in got[0].title and got[0].href.endswith("status=todo&run=2026-12-18")
    assert priority.score(j, snap, got[0]).dollars > 0
    assert "Open the CR tracker" in todo.render(j, snap, rob, "/t/x")
    assert not T.tasks(j, snap, cory)
    assert "Not saved" in T.save_settings(j, snap, "Boss", {"max_days": "30", "manager": "Nobody"})
    T.save_settings(j, snap, "Boss", {"max_days": "30", "manager": "Cory Manager"})
    assert T.tasks(j, snap, cory) and not T.tasks(j, snap, rob)
