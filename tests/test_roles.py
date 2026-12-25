"""Role tags with locations, Billing, Parts by location and processing locations (Marc, Dec 17)."""
from datetime import date
from urllib.parse import unquote

from jimmy import procloc, roles, todo
from jimmy import inspections as I
from jimmy.models import NOT_SCHEDULED, Car, Person, Step

from .test_teamedits import post, sign_in, site  # noqa: F401  (fixture)


def _jpg():
    import io

    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(b, "JPEG")
    return b.getvalue()


_JPG = _jpg()


def _fake(j):
    k = j.k
    while hasattr(k, "inner") or hasattr(k, "k"):
        k = getattr(k, "inner", None) or getattr(k, "k")
    return k


def _car(j, cid, stock, loc, parts=True):
    steps = [Step(id=f"s{cid}", car_id=cid, type="Parts", status=NOT_SCHEDULED, order=1)] if parts else []
    _fake(j).cars.append(Car(id=cid, stock=stock, vin=f"1HGCM82633A00{stock}", year="2019", make="Honda",
                             model="Accord", purchase_date=date(2026, 12, 10), current_location=loc, steps=steps))


def _team(j, name, phone, email=""):
    _fake(j).team.append(Person(id="x" + name, name=name, kind="team", mobile=phone, email=email, role="Staff"))


def _rt(c, who, phone, *tags, email=""):
    return c.post("/dashboard/people", data={"action": "contact", "who": who, "mobile": phone, "email": email,
                                             "active": "1", "rt_form": "1", "rt": list(tags)}, follow_redirects=False)


def test_owner_ticks_several_roles_with_locations_and_filters_people(site):
    j, c = site
    _team(j, "Kevin Salem", "717-555-0231")
    sign_in(j, c, "marc@example.com")
    page = c.get("/dashboard/people").text
    assert "rm'>" in page and "Parts|Manheim" in page and "Wyandotte Road" in page
    r = _rt(c, "Joey Parts", "717-555-0204", "Parts|Manheim", "Driver|Salem", "Driver|Manheim")
    assert "bad=1" not in r.headers["location"], unquote(r.headers["location"])
    _rt(c, "Kevin Salem", "717-555-0231", "Parts|Salem")
    snap = j.k.snapshot()
    joey = snap.person("Joey Parts")
    assert joey.tags == {"Parts": ["Manheim"], "Driver": ["Manheim", "Salem"]} and joey.role == "Driver"
    assert roles.label(j, joey) == "Parts · Manheim, Driver · Manheim + Salem"
    # no roles = refused (there's no Staff role any more)
    r = _rt(c, "Kevin Salem", "717-555-0231")
    assert "bad=1" in r.headers["location"] and "Tick at least one role" in unquote(r.headers["location"])
    # filters
    salem = c.get("/dashboard/people?role=Parts&loc=Salem").text
    assert "Kevin Salem" in salem and "<div class=n>Joey Parts" not in salem
    ev = [e for e in j.db.events("role_change") if e["person"] == "Joey Parts"][-1]
    assert ev["data"]["after"] == "Parts · Manheim, Driver · Manheim + Salem"


def test_parts_goes_to_the_person_at_the_cars_location(site):
    j, c = site
    _team(j, "Kevin Salem", "717-555-0231")
    sign_in(j, c, "marc@example.com")
    _rt(c, "Joey Parts", "717-555-0204", "Parts|Manheim")
    _rt(c, "Kevin Salem", "717-555-0231", "Parts|Salem")
    _car(j, "rxm1", "5001", "Manheim lot")
    _car(j, "rxs1", "5002", "Salem")
    snap = j.k.snapshot()
    joey = [t.title for t in todo.tasks_for(j, snap, snap.person("Joey Parts")) if t.group == "Parts"]
    kevin = [t.title for t in todo.tasks_for(j, snap, snap.person("Kevin Salem")) if t.group == "Parts"]
    assert any("5001" in t for t in joey) and not any("5002" in t for t in joey)
    assert any("5002" in t for t in kevin) and not any("5001" in t for t in kevin)
    # a stamped processing location wins over where the car is now
    procloc.stamp(j, snap.car("rxs1"), "Manheim", "Marc Rubino", "changed", force=True)
    snap = j.k.snapshot()
    assert roles.dept_doer(j, snap, "Parts", snap.car("rxs1")) == "Joey Parts"


def test_checkin_stamps_processing_location_and_inspectors_see_their_locations(make):
    j = make()
    _car(j, "rxc1", "5101", "Wyandotte Rd", parts=False)
    j.db.put("roles:aliases", '{"Wyandotte Road": ["Wyandotte Rd"]}')
    ivy = Person(id="t9", name="Ivy Inspector", kind="team", mobile="717-555-0209", role="Inspector",
                 tags={"Check In / Final Check": ["Salem"]})
    ben = Person(id="t10", name="Ben Darrah", kind="team", mobile="717-555-0210", role="Inspector",
                 tags={"Check In / Final Check": ["All"]})
    _fake(j).team += [ivy, ben]
    snap = j.k.snapshot()
    car = snap.car("rxc1")
    assert procloc.of(j, car) == "Wyandotte Road"  # from where it is now, not saved yet
    assert "name=checkin_loc" in I.form_html(j, snap, car, I.CHECKIN, "/x/inspect", "")
    mine = {p: [t.title for t in I.tasks(j, snap, snap.person(p))] for p in ("Ivy Inspector", "Ben Darrah")}
    assert not any("5101" in t for t in mine["Ivy Inspector"]) and any("5101" in t for t in mine["Ben Darrah"])
    form = {f"r_{k}": "pass" for k, _ in I.CATEGORIES} | {"parts": "No", "checkin_loc": "Wyandotte Road", "run_date": "2027-01-08",
                                                           "car_absent": "1"}
    ok, msg = I.save(j, snap, car, snap.person("Ben Darrah"), I.CHECKIN, form, {})
    assert ok, msg
    rec = procloc.saved(j, "rxc1")
    assert rec["loc"] == "Wyandotte Road" and rec["by"] == "Ben Darrah" and rec["how"] == "checked in"


def test_backfill_and_auction_never_counts_as_manheim(make):
    j = make()
    _car(j, "rxa1", "5201", "Manheim Auto Auction", parts=False)
    _car(j, "rxa2", "5202", "Salem lot", parts=False)
    _car(j, "rxa3", "5203", "Keystone Collision", parts=False)
    snap = j.k.snapshot()
    marc = snap.person("Marc Rubino")
    done, left = procloc.backfill(j, snap, marc, go=False)
    assert ("rxa2", "Salem") in [(c.id, loc) for c, loc in done] and {"rxa1", "rxa3"} <= {c.id for c in left}
    assert not procloc.saved(j, "rxa2")  # preview only
    procloc.backfill(j, snap, marc, go=True)
    assert procloc.saved(j, "rxa2")["loc"] == "Salem"
    rows = {r["loc"]: r for r in procloc.stats(j, snap)}
    assert rows["Salem"]["now"] == 1 and not procloc.saved(j, "rxa1")  # the auction isn't our Manheim lot


def test_billing_sees_everything_but_only_adds_costs_and_notes(site):
    j, c = site
    _team(j, "Bev Billing", "717-555-0241", email="bev@example.com")
    sign_in(j, c, "marc@example.com")
    r = _rt(c, "Bev Billing", "717-555-0241", "Billing|All", email="bev@example.com")
    assert "bad=1" not in r.headers["location"]
    c.post("/dashboard/logout")
    sign_in(j, c, "bev@example.com")
    snap = j.k.snapshot()
    car = next(x for x in snap.cars if x.status == "IN STOCK")
    from jimmy import carpage
    path = "/dashboard" + carpage.path(j.cfg, car)
    page = c.get(path).text
    assert "History" in page and "Change processing location" not in page and "Edit this car" not in page
    from jimmy.dashboard import User, visible
    menu = [p for _, items, _ in visible(User("bev@example.com", snap.person("Bev Billing"), "Billing", True))
            for p, _, _ in items]
    assert "/people" not in menu and "/cover" not in menu and "/locations" in menu and "/days" in menu
    r = c.post(path + "/act", data={"action": "edit_car", "target_sale": "2027-01-08"}, follow_redirects=False)
    assert "Billing can add costs and notes" in unquote(r.headers["location"])
    r = c.post("/dashboard/people", data={"action": "contact", "who": "Bev Billing"}, follow_redirects=False)
    assert r.status_code == 303 and "Billing can add costs" in unquote(r.headers["location"])
    r = c.post(path + "/act", data={"action": "comment", "body": "Receipt for floor mats is in the office."},
               follow_redirects=False)
    assert "Billing can" not in unquote(r.headers["location"])
    assert any("floor mats" in str(e["data"]) for e in j.db.events("page_action"))
    # costs: added from the car page on the dashboard
    from jimmy import costs as C
    r = c.post(path + "/cost", data={"action": "add", "kind": "Parts", "paid_by": C.CREDIT_CARD, "paid_to": "AutoZone",
                                     "amount": "84.17"}, files=[("receipt", ("r.jpg", _JPG, "image/jpeg"))],
               follow_redirects=False)
    assert r.status_code == 303 and "Costs: Added" in unquote(r.headers["location"]), unquote(r.headers["location"])
    assert C.lines(j, car.id)[0]["amount"] == 84.17


def test_locations_page_and_board_filter(site):
    j, c = site
    _car(j, "rxl1", "5301", "Salem", parts=False)
    sign_in(j, c, "marc@example.com")
    page = c.get("/dashboard/locations").text
    assert "Avg days purchase to sale" in page and "Salem" in page and "Wyandotte Road" in page
    board = c.get("/dashboard?loc=Salem").text
    assert "5301" in board
    assert "5301" not in c.get("/dashboard?loc=Manheim").text
    assert "<a class=on aria-current=page href='/dashboard?loc=Salem'>Salem</a>" in board  # buttons, the open one dark


def test_old_single_roles_still_work_without_tags(make):
    j = make()
    snap = j.k.snapshot()
    assert roles.tags(j, snap.person("Dan Driver")) == {"Driver": ["All"]}
    assert roles.tags(j, snap.person("Joey Parts")) == {"Manager": ["All"], "Parts": ["All"]}
    assert roles.has(j, snap.person("Marc Rubino"), "Owner")
    assert roles.match_location(j, "In transit to Salem") == ""


def test_location_stats_use_jimmys_copy_of_sold_cars(make):
    """Sold cars drop out of Kintone's open list: first-run and recon $ come from Jimmy's hourly copy."""
    import json as _json
    from datetime import timedelta
    from jimmy import mirror
    j = make()
    _car(j, "rsold", "5401", "Salem", parts=False)
    car = _fake(j).cars[-1]
    car.total_recon_cost, car.friday_slips = 900.0, 0
    mirror.sync(j.db, j.k.snapshot(), j.now())
    j.db.put(procloc.PREFIX + "rsold", _json.dumps({"loc": "Salem", "day": "2026-12-11"}))
    _fake(j).cars.remove(car)  # sold: gone from the open list
    from jimmy.mirror import cars_current
    with j.db.engine.begin() as c:
        c.execute(cars_current.update().where(cars_current.c.car_id == "rsold").values(
            in_open_list=False, status="SOLD", sold_date=j.today() - timedelta(days=1)))
    row = next(r for r in procloc.stats(j, j.k.snapshot()) if r["loc"] == "Salem")
    assert row["sold"] == 1 and row["first_run"] == 1.0 and row["avg_recon"] == 900.0


def test_any_step_can_go_to_an_in_house_person_without_new_kintone_types(make):
    """Marc (Dec 17): Internal Mechanical / Misc "don't exist in Kintone, but they need to be in here to
    assign it to that person"."""
    from jimmy import assign, carpage
    j = make()
    tom = Person(id="tm", name="Tom Mechanic", kind="team", mobile="717-555-0251", role="Mechanic",
                 tags={"Internal Mechanic": ["Salem"]})
    _fake(j).team.append(tom)
    _fake(j).cars.append(Car(id="rxih", stock="5401", vin="1HGCM82633A005401", year="2018", make="Ford",
                             model="F-150", purchase_date=date(2026, 12, 10), current_location="Salem",
                             steps=[Step(id="sih", car_id="rxih", type="Mechanical", status=NOT_SCHEDULED, order=1)]))
    snap = j.k.snapshot()
    car, s = snap.car("rxih"), snap.car("rxih").steps[0]
    sam = snap.person("Sam Manager")
    assert not j.is_dept(s)  # a Mechanical step with no vendor is still waiting for a vendor
    html = carpage.controls(j, snap, car, s, "/car/x/y", sam, "")
    assert "In-house (our people)" in html and "inhouse:Tom Mechanic" in html
    msg = assign.assign(j, snap, sam, car, s, "inhouse:Tom Mechanic")
    assert "given to Tom Mechanic (in-house)" in msg
    snap = j.k.snapshot()
    s = snap.car("rxih").steps[0]
    assert j.is_dept(s) and j.dept_doer(snap, s) == "Tom Mechanic" and s.owner == "Tom Mechanic"
    assert any("5401" in t.title for t in todo.tasks_for(j, snap, snap.person("Tom Mechanic")))
    # someone without an in-house role can't be picked
    assert "doesn't have an in-house role" in assign.assign(j, snap, sam, car, s, "inhouse:Dan Driver")
    # handing it to a vendor takes it off Tom's list
    vendor = next(v.name for v in snap.vendors if v.contact_status != "Inactive")
    assign.assign(j, snap, sam, snap.car("rxih"), s, vendor)
    snap = j.k.snapshot()
    assert not any("5401" in t.title for t in todo.tasks_for(j, snap, snap.person("Tom Mechanic")))


def test_billing_files_a_no_stock_bill_from_the_dashboard(site):
    from jimmy import bills
    from .test_bills import DAN, FIVE, fwd, sheet
    j, c = site
    _team(j, "Bev Billing", "717-555-0241", email="bev@example.com")
    sign_in(j, c, "marc@example.com")
    _rt(c, "Bev Billing", "717-555-0241", "Billing|All", email="bev@example.com")
    c.post("/dashboard/logout")
    fwd(j, DAN, sheet(total=1550.0, lines=FIVE[:4] + [("2015", "Nissan", "Altima", "", 250.0, "high")]), body="")
    d = bills.docs(j)[-1]
    assert d["assigned_to"] == bills.BILLING
    sign_in(j, c, "bev@example.com")
    assert "Bills with no stock # or VIN (1)" in c.get("/dashboard/costs").text
    left = [x for x in bills.lines(j, doc_id=d["id"]) if x["status"] == "review"][0]
    r = c.post(f"/dashboard/bills/{d['id']}", data={"line": left["id"], "action": "file", "stock": "4830"},
               follow_redirects=False)
    assert "Every line is sorted" in unquote(r.headers["location"]), unquote(r.headers["location"])


def test_glenside_lot_is_manheim_the_main_lot(make):
    """Marc (Dec 17): "Main lot is Manheim", so the old "Glenside lot" matches Manheim with no setup."""
    j = make()
    assert roles.match_location(j, "Glenside lot") == "Manheim"
    assert roles.match_location(j, j.cfg.home_location) == "Manheim"
    assert roles.match_location(j, "Manheim Auto Auction") == ""
    j.db.put("roles:aliases", '{"Salem": ["Salem Pike"]}')  # typed spellings add to the built-in ones
    assert roles.match_location(j, "Glenside lot") == "Manheim" and roles.match_location(j, "Salem Pike") == "Salem"
