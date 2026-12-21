"""Fix car locations (Marc, Dec 21): the whole team moves cars in one tap, Manheim lot vs the auction."""
from jimmy import carpage, fixloc, todo


def _snap(j):
    return j.k.snapshot()


def test_anyone_on_team_moves_a_car_vendors_cannot(make):
    j = make(lean=True)
    j.run()
    snap = _snap(j)
    dan, vendor = snap.person("Dan Driver"), snap.person("Sample Body Shop")
    car = next(c for c in snap.cars if c.status in ("In Stock", "Pending") or True)
    assert "Only the Glenside team" in fixloc.move(j, snap, vendor, [car.id], "lot:Manheim", "", "test")
    msg = fixloc.move(j, snap, dan, [car.id], "lot:Manheim", "", "on Fix car locations")
    assert "Manheim lot" in msg
    c2 = _snap(j).car(car.id)
    assert c2.current_location == "Manheim lot" and c2.location_type == "Lot"
    assert "Dan Driver" in c2.location_source
    ev = [e for e in j.db.events("location_change", car_id=car.id) if e["actor"] == "Dan Driver"]
    assert ev and ev[-1]["data"]["new"] == "Manheim lot"


def test_auction_is_not_our_manheim_lot(make):
    j = make(lean=True)
    j.run()
    snap = _snap(j)
    dan = snap.person("Dan Driver")
    car = snap.cars[0]
    fixloc.move(j, snap, dan, [car.id], "auction", "", "test")
    c2 = _snap(j).car(car.id)
    assert c2.current_location == j.cfg.auction_location and c2.location_type == "Auction"
    assert fixloc.resolve(j, "other", "Glenside lot") == ("Manheim lot", "Lot")
    assert fixloc.resolve(j, "other", "Manheim Auto Auction")[1] == "Auction"
    assert fixloc.resolve(j, "other", "") is None
    assert fixloc.resolve(j, "other", "Sample Body Shop") == ("Sample Body Shop", "At vendor")


def test_bulk_move_and_check_list(make):
    j = make(lean=True)
    j.run()
    snap = _snap(j)
    dan = snap.person("Dan Driver")
    ids = [c.id for c in snap.cars[:3]]
    for c in snap.cars[:3]:  # pretend they came over from Kintone's Vehicle Location
        c.current_location, c.location_source = "Glenside lot", "Kintone import"
        assert fixloc.doubtful(c)
    msg = fixloc.move(j, snap, dan, ids, "lot:Manheim", "", "on Fix car locations")
    assert "Saved with your name" in msg
    snap = _snap(j)
    for i in ids:
        c = snap.car(i)
        assert c.current_location == "Manheim lot" and not fixloc.doubtful(c)
    assert j.db.events("location_bulk_move")
    assert "Tick at least one car" in fixloc.move(j, snap, dan, [], "lot:Manheim", "", "x")


def test_pages_and_car_page_buttons(make, monkeypatch):
    from fastapi.testclient import TestClient
    from jimmy import app as appmod
    j = make(lean=True)
    j.run()
    monkeypatch.setattr(appmod, "jimmy", j)
    c = TestClient(appmod.app)
    dan, v = todo.code(j.cfg, "Dan Driver", j.db), todo.code(j.cfg, "Sample Body Shop", j.db)
    assert "Fix car locations" in c.get(f"/t/{dan}").text
    assert c.get(f"/t/{v}/locations").status_code == 404
    r = c.get(f"/t/{dan}/locations", params={"show": "all"})
    assert r.status_code == 200 and "Manheim lot" in r.text and j.cfg.auction_location in r.text
    car = _snap(j).cars[0]
    r = c.post(f"/t/{dan}/locations", data={"one": f"{car.id}|lot:Manheim", "show": "all"}, follow_redirects=False)
    assert r.status_code == 303 and "Moved" in r.headers["location"]
    assert _snap(j).car(car.id).current_location == "Manheim lot"
    r = c.post(f"/t/{dan}/locations", data={"cars": [x.id for x in _snap(j).cars[:2]], "where": "auction"},
               follow_redirects=False)
    assert "Moved 2 cars" in r.headers["location"].replace("%20", " ") or "Moved" in r.headers["location"]
    # car page: the driver (not a manager) gets the one-tap buttons and can move it
    path = carpage.path(j.cfg, car)
    html = c.get(path, params={"me": dan}).text
    assert "Tap where it really is" in html
    r = c.post(path + "/act", data={"me": dan, "action": "move_car", "where": "other", "other": "Sample Body Shop"},
               follow_redirects=False)
    assert r.status_code == 303 and "#move" in r.headers["location"]
    assert _snap(j).car(car.id).current_location == "Sample Body Shop"


from tests.test_dashboard import sign_in, site  # noqa: E402,F401


def test_dashboard_fix_locations(site):  # noqa: F811
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    r = c.get("/dashboard/locations/fix?show=all")
    assert r.status_code == 200 and "Fix car locations" in r.text and "Manheim lot" in r.text
    car = j.k.snapshot().cars[0]
    r = c.post("/dashboard/locations/fix", data={"cars": [car.id], "where": "lot:Manheim"}, follow_redirects=False)
    assert r.status_code == 303 and "Moved" in r.headers["location"]
    assert j.k.snapshot().car(car.id).current_location == "Manheim lot"
