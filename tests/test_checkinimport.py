"""Old Kintone check-ins imported from an Inventory export (Marc, Dec 17)."""
import csv
import io

from jimmy import arbitration as A, checkinimport as K, inspections as I, purchase
from jimmy.readonly import ReadOnlyStore
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inspections import _new_car

HEAD = ["New record flag", "Status", "VIN", "Stock Number", "Miles", "Color", "Check In Date", "CR Date", "CR",
        "Inventory Review Notes", "Vehicle Location", "Owner", "Type", "Vendor", "Drop Off", "Due", "Date Completed",
        "Notes", "Status", "Estimate", "Estimate Status", "Approved Estimate", "Photos Link", "Ready To Pay", "Pay By",
        "Red / Green Light", "Factory Warranty Remaining", "Red / Green Light Notes", "Check In Date",
        "Last Service Date", "Pre-Existing Conditions", "Carfax Notes", "Purchase ARB Requested", "Check In Notes",
        "Purchase ARB Notes", "Requested Adjustment"]


def _row(flag, vin, stock, car=None, step=None):
    r = dict.fromkeys(range(len(HEAD)), "")
    r[0], r[1], r[2], r[3], r[4], r[5] = flag, "IN STOCK", vin, stock, "68869", "BLUE"
    for i, v in (car or {}).items():
        r[i] = v
    for i, v in (step or {}).items():
        r[i] = v
    return [r[i] for i in range(len(HEAD))]


CAR = {7: "07/30/2026", 8: "4.6", 9: "For sale @ VW", 10: "GLENSIDE SHOP", 25: "Red Light", 27: "TA",
       28: "08/25/2026", 29: "06/17/2024", 30: " Windshield \tStar in Glass\nLF Door \tDent/Paint Dmg",
       31: "1 accident", 32: "12/14/2026", 33: "Test drive fail, engine runs rough, cel",
       34: "91902, rear diff binds", 35: "2500"}


def _csv(vin):
    rows = [HEAD,
            _row("*", vin, "4999", CAR, {11: "joey@glensideauto.com", 12: "Parts", 17: "Headlight Amazon",
                                         18: "Not scheduled"}),
            _row("", vin, "4999", CAR, {12: "Detail", 18: "Not scheduled"}),
            _row("", vin, "4999", CAR, {18: "Not scheduled"}),  # empty table row
            _row("*", "1GTW7FCG4F1144543", "144543", {6: "12/29/2025", 25: "Green Light"})]
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue().encode("utf-8-sig")


def _vin(j, cid):
    return j.k.snapshot().car(cid).vin


def test_parse_splits_car_fields_and_step_rows(make):
    j = make()
    cid = _new_car(j)
    cars = K.parse(_csv(_vin(j, cid)))
    assert len(cars) == 2
    c = cars[0]
    f = c["fields"]
    assert f["checkin_date"] == "2026-08-25" and f["cr_date"] == "2026-07-30" and f["cr_score"] == "4.6"
    assert f["review_notes"] == "For sale @ VW" and f["kintone_location"] == "GLENSIDE SHOP"
    assert f["light"] == "Red Light" and f["light_notes"] == "TA" and f["last_service"] == "2024-06-17"
    assert f["pre_existing"].startswith("Windshield") and f["arb_requested"] == "12/14/2026"
    assert f["arb_adjust"] == "2500" and f["checkin_notes"].startswith("Test drive fail")
    assert [s.get("Type") for s in c["steps"]] == ["Parts", "Detail"]  # the empty table row is dropped
    assert c["steps"][0]["Notes"] == "Headlight Amazon" and c["steps"][0]["Owner"] == "joey@glensideauto.com"
    assert cars[1]["fields"]["checkin_date"] == "2025-12-29"  # the first Check In Date column counts too


def test_import_fills_blanks_checks_in_and_keeps_arb_for_arbitration(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    assert I.needs_checkin(j, snap.car(cid))
    msg = K.upload(j, snap, "Marc", "Inventory.csv", _csv(_vin(j, cid)))
    assert "2 cars. 2 new" in msg and "2 have an old check-in" in msg and "1 have Purchase ARB" in msg
    assert "1 VINs aren't in Kintone" in msg
    next(c for c in j.k.cars if c.id == cid).purchase = {"cr_score": "3.9"}
    snap = K.apply(j.db, j.k.snapshot())
    car = snap.car(cid)
    # the import stays separate: Kintone's purchase info is untouched, the old record is "history before Jimmy"
    assert car.purchase["cr_score"] == "3.9" and "light" not in car.purchase
    # old CR and Carfax info fills the blanks (Marc, Dec 18), marked as old
    assert car.purchase["cr_date"] == "2026-07-30" and car.purchase["carfax_notes"] == "1 accident"
    assert car.purchase["last_service"] == "2024-06-17" and car.purchase["from_old"] == ["cr_date", "carfax_notes", "last_service"]
    assert not I.needs_checkin(j, car) and "Checked in before Jimmy" in car.checkin_inspection
    box = purchase.form_box(car, "/car/x/y")
    assert "For sale @ VW" not in box and "History before Jimmy" not in box
    assert "1 accident <span class=muted>(old Kintone)</span>" in box and "3.9</span><" in box
    hist = K.history_html(car)
    for s in ("History before Jimmy", "Check-in date", "Aug 25, 2026", "CR date", "For sale @ VW", "GLENSIDE SHOP",
              "Test drive fail", "Star in Glass", "Recon steps then (2)", "Headlight Amazon", "4.6"):
        assert s in hist, s
    assert "rear diff" not in hist and "2500" not in hist and "ARB" not in hist
    form = I.form_html(j, snap, car, I.CHECKIN, "/car/x/y/inspect", "")
    assert "History before Jimmy" in form
    assert "History before Jimmy" not in I.form_html(j, snap, car, I.FINAL, "/car/x/y/inspect", "")
    assert "History before Jimmy" in purchase.car_card(car, "/car/x/y", snap.person("Ben Catanese"))
    sec = I.car_section(j, snap, car, "/car/x/y", snap.person("Ben Catanese"), "", None)
    assert "Imported from the old Kintone records" in sec and "Headlight Amazon" in sec
    assert K.is_imported(car)
    # arbitration: shown there, and added with date submitted + amount requested, no text
    card = A.car_section(j, car, snap.person("Ben Catanese"), "/car/x/y")
    assert "rear diff binds" in card and "$2,500" in card
    page = A.render(j, snap)
    assert "Kintone says ARB requested (1)" in page and "$2,500" in page and "Add all 1" in page
    sent = len(j.sms.sent)
    assert A.act(j, snap, snap.person("Ben Catanese"), {"action": "kintone_all"}) == "Added 1 cars from Kintone."
    r = A.for_car(j, cid)
    assert r["status"] == A.SUBMITTED and r["submitted_on"] == "2026-12-14" and r["requested"] == 2500
    assert r["reason"] == "91902, rear diff binds" and len(j.sms.sent) == sent


def test_reupload_same_file_changes_nothing_and_readonly_store_applies_it(make):
    j = make()
    cid = _new_car(j)
    blob = _csv(_vin(j, cid))
    K.upload(j, j.k.snapshot(), "Marc", "a.csv", blob)
    assert "0 new, 0 updated, 2 unchanged" in K.upload(j, j.k.snapshot(), "Marc", "b.csv", blob)
    j.cfg.read_only = True
    snap = ReadOnlyStore(j.cfg, j.db, j.k).snapshot()
    assert snap.car(cid).purchase["history"]["fields"]["review_notes"] == "For sale @ VW"


def test_bad_file(make):
    j = make()
    assert "no VIN column" in K.upload(j, j.k.snapshot(), "Marc", "x.csv", b"a,b\n1,2\n")


def test_dashboard_page_owner_upload(site):  # noqa: F811
    j, c, _ = site
    cid = _new_car(j)
    sign_in(j, c, "boss@example.com")
    assert "Import old check-ins" in c.get("/dashboard/checkin-import").text
    assert "/dashboard/checkin-import" in c.get("/dashboard/settings").text
    r = c.post("/dashboard/checkin-import/upload", files={"file": ("Inventory.csv", _csv(_vin(j, cid)), "text/csv")},
               follow_redirects=False)
    assert r.status_code == 303
    assert "<b>2</b> cars imported" in c.get("/dashboard/checkin-import").text


def test_imported_label_on_board_and_redo_in_jimmy(make):
    from jimmy import boardcols
    from tests.test_inspections import _form
    j = make()
    cid = _new_car(j)
    K.upload(j, j.k.snapshot(), "Marc", "a.csv", _csv(_vin(j, cid)))
    snap = K.apply(j.db, j.k.snapshot())
    car = snap.car(cid)
    assert "Imported check-in" in boardcols._card(j, car, "")[0]
    ivy = snap.person("Ivy Inspector")
    sec = I.car_section(j, snap, car, "/car/x/y", ivy, "", None)
    assert "Re-do this check-in in Jimmy" in sec
    ok, _ = I.save(j, snap, car, ivy, I.CHECKIN, _form(), {})
    assert ok
    snap = K.apply(j.db, j.k.snapshot())
    car = snap.car(cid)
    assert not K.is_imported(car) and "Imported check-in" not in boardcols._card(j, car, "")[0]
    assert "Imported from the old Kintone" not in I.car_section(j, snap, car, "/car/x/y", ivy, "", str)


def test_import_works_in_read_only_mode():
    from jimmy.readonly import POST_ALLOWED
    assert "/dashboard/checkin-import/upload" in POST_ALLOWED  # Jimmy's own database only, before Go live


def test_locations_fill_only_where_jimmy_has_none(make):
    from jimmy.models import LOC_AUCTION, LOC_LOT, LOC_VENDOR, Person
    j = make()
    cid = _new_car(j)
    fk = j.k
    car0 = next(c for c in fk.cars if c.id == cid)
    car0.current_location, car0.location_source = "", ""
    car0.purchase = {"kintone_location": "Maaco Hatboro"}
    fk.vendors.append(Person(id="v77", name="Maaco Hatboro", kind="vendor", mobile="717-555-0177"))
    snap = K.apply(j.db, fk.snapshot())
    c = snap.car(cid)
    assert (c.current_location, c.location_type, c.location_source) == ("Maaco Hatboro", LOC_VENDOR, K.IMPORT_SOURCE)
    s = fk.snapshot()
    assert K.location_for(s, "MAA - At Sale to Run") == ("MAA - At Sale to Run", LOC_AUCTION)
    assert K.location_for(s, "GLENSIDE SHOP")[1] == LOC_LOT and K.location_for(s, "VW RETAIL")[1] == LOC_LOT
    assert K.location_for(s, "SOLD") is None and K.location_for(s, "UNKNOWN") is None
    assert K.location_for(s, "Other - PLEASE LIST") is None
    # a location reported in Jimmy wins
    car0.current_location, car0.location_source = "Glenside lot", "driver"
    assert K.apply(j.db, fk.snapshot()).car(cid).current_location == "Glenside lot"
    # off switch
    car0.current_location, car0.location_source = "", ""
    j.db.put(K.KEY_LOC, "0")
    assert K.apply(j.db, fk.snapshot()).car(cid).current_location == ""
    page = K.locations_card(fk.snapshot(), False)
    assert "Maaco Hatboro" in page and "Use these 1 locations" in page


def test_locations_switch_page(site):  # noqa: F811
    j, c, _ = site
    _new_car(j)
    sign_in(j, c, "boss@example.com")
    assert "Car locations from Kintone" in c.get("/dashboard/checkin-import").text
    r = c.post("/dashboard/checkin-import/locations", data={"on": "0"}, follow_redirects=False)
    assert r.status_code == 303 and j.db.get(K.KEY_LOC) == "0"


def test_checked_in_in_kintone_live_never_needs_checkin(make):
    j = make()
    cid = _new_car(j)
    car0 = next(c for c in j.k.cars if c.id == cid)
    assert I.needs_checkin(j, K.apply(j.db, j.k.snapshot()).car(cid))
    car0.purchase = {"checkin_notes": "CEL, tail light out"}  # Kintone's Check In Notes, not in any export
    snap = K.apply(j.db, j.k.snapshot())
    car = snap.car(cid)
    assert not I.needs_checkin(j, car) and K.is_imported(car)
    assert car not in I.waiting(j, snap, I.CHECKIN)
    car0.purchase = {"checkin_date": "2026-12-01"}
    assert not I.needs_checkin(j, K.apply(j.db, j.k.snapshot()).car(cid))


def test_ignore_kintone_arb_request(make):
    j = make()
    cid = _new_car(j)
    next(c for c in j.k.cars if c.id == cid).purchase = {"arb_requested": "12/14/2026", "arb_notes": "rear diff"}
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")
    assert "Kintone says ARB requested (1)" in A.render(j, snap) and "kintone_ignore" in A.render(j, snap)
    assert "Kintone's ARB request ignored" in A.act(j, snap, ben, {"action": "kintone_ignore", "car_id": cid})
    page = A.render(j, snap)
    assert "Kintone says ARB requested (0)" in page and "Ignored (1)" in page
    assert A.act(j, snap, ben, {"action": "kintone_all"}) == "Added 0 cars from Kintone."
    assert "rear diff" not in A.car_section(j, snap.car(cid), ben, "/car/x/y")
    A.act(j, snap, ben, {"action": "kintone_unignore", "car_id": cid})
    assert "Kintone says ARB requested (1)" in A.render(j, snap)
