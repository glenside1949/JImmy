"""Personal to-do pages and the few-texts-a-day rules."""
from collections import Counter

from jimmy import todo
from jimmy.teamtexts import parse_hours


def texts_to(j, number_suffix):
    return [b for to, b in j.sms.sent if to.endswith(number_suffix)]


def test_parse_hours():
    assert parse_hours("8, 1pm, 3:30 pm, end, junk") == [8, 13, 15, "end"]
    assert parse_hours("10, 1, 4") == [10, 13, 16]


def test_links_are_private(make):
    j = make(team_batching=True)
    link = todo.page_link(j.cfg, "Sam Manager")
    c = link.split("/t/")[1]
    names = ["Ben Catanese", "Sam Manager"]
    assert len(c) == 20 and todo.lookup(j.cfg, c, None, names) == "Sam Manager"
    assert todo.lookup(j.cfg, "A" * 20, None, names) is None


def test_estimate_waits_for_round_then_page_approval(make, clock):
    j = make(team_batching=True)
    clock.set(2026, 12, 14, 9)
    j.handle_inbound("sms", "+17175550101", "4821", media=[
        (b"ESTIMATE stock 4821 TOTAL $640.00 work: rear bumper", "image/jpeg"), (b"<before>", "image/jpeg")])
    assert texts_to(j, "0203") == []  # Sam isn't texted at 9
    clock.set(2026, 12, 14, 10)
    j.run()
    sam = [b for b in texts_to(j, "0203") if "OFF TRACK" not in b and "Target Run Date" not in b]
    assert len(sam) == 1 and "/t/" in sam[0] and "1 estimate to approve" in sam[0]
    snap = j.k.snapshot()
    p = snap.person("Sam Manager")
    tasks = [t for t in todo.team_tasks(j, snap, p) if t.group == "Approve"]
    assert len(tasks) == 1 and tasks[0].photos and tasks[0].files
    html = todo.render(j, snap, p, "/t/x")
    assert "Approve" in html and "$640" in html
    msg = todo.act(j, p, tasks[0].id, "y", {}, {})
    assert "approved" in msg.lower()
    snap = j.k.snapshot()
    assert not [t for t in todo.team_tasks(j, snap, p) if t.group == "Approve"]
    assert len([b for b in texts_to(j, "0203") if "estimate" in b]) == 1  # the page answer wasn't texted


def test_reply_codes_for_several_estimates(make, clock):
    from jimmy import approvals as A
    assert A.multi_decisions("12Y 13n") == [("y", "12"), ("n", "13")]
    assert A.multi_decisions("Y12, N13.") == [("y", "12"), ("n", "13")]
    assert A.multi_decisions("yes please") == []


def test_team_texts_per_day_stay_low(make, clock):
    j = make(team_batching=True)
    for day in (14, 15, 16, 17, 18):
        for h in range(8, 18):
            clock.set(2026, 12, day, h, 5)
            j.run()
    per = Counter()
    for m in j.db.messages("out"):
        if m["channel"] == "sms":
            per[(m["person"], m["ts"].date())] += 1
    team = {p.name for p in j.k.snapshot().team}
    worst = max((n for (who, _), n in per.items() if who in team), default=0)
    assert worst <= j.cfg.team_daily_limit, per


def test_vendor_page_estimate_upload(make, clock):
    j = make(team_batching=True)
    clock.set(2026, 12, 14, 8, 5)
    j.run()
    snap = j.k.snapshot()
    v = snap.person("Sample Body Shop")
    tasks = todo.vendor_tasks(j, snap, v)
    est = [t for t in tasks if t.group == "Send estimate"]
    assert est, [t.title for t in tasks]
    msg = todo.act(j, v, est[0].id, "estimate", {"amount": "$640", "note": "bumper"},
                   {"estimate_file": [(b"%PDF estimate", "application/pdf")],
                    "files": [(b"<before 1>", "image/jpeg"), (b"<before 2>", "image/jpeg")]})
    assert "2 before photo" in msg
    snap = j.k.snapshot()
    sid = est[0].id.split(":", 1)[1]
    _, s = snap.step(sid)
    assert s.before_photos == 2 and s.estimate_status in ("Pending approval", "Second quote requested", "Approved")
    assert j.db.estimates(step_id=sid)[0]["file_key"].endswith(".pdf")
    # morning vendor text is just the link
    assert all("/t/" in b or "late" in b.lower() for b in texts_to(j, "0101"))


def test_parts_ordered_from_page(make, clock):
    j = make(team_batching=True)
    snap = j.k.snapshot()
    joey = snap.person("Joey Parts")
    tasks = [t for t in todo.team_tasks(j, snap, joey) if t.group == "Parts"]
    if not tasks:
        return
    order = next((t for t in tasks if t.actions[0][0] == "ordered"), None)
    if order:
        out = todo.act(j, joey, order.id, "ordered", {"date": "2026-12-16"}, {})
        assert "ordered" in out
        snap = j.k.snapshot()
        assert not any(t.id == order.id and t.actions[0][0] == "ordered"
                       for t in todo.team_tasks(j, snap, joey))


def test_link_is_stable_until_rotated(make, clock):
    j = make(team_batching=True)
    a = todo.page_link(j.cfg, "Sam Manager", j.db)
    clock.set(2026, 12, 18, 10)
    assert todo.page_link(j.cfg, "Sam Manager", j.db) == a  # same link every day
    todo.rotate(j.db, "Sam Manager")
    b = todo.page_link(j.cfg, "Sam Manager", j.db)
    assert b != a
    assert todo.lookup(j.cfg, a.split("/t/")[1], j.db, ["Sam Manager"]) is None
    assert todo.lookup(j.cfg, b.split("/t/")[1], j.db, ["Sam Manager"]) == "Sam Manager"


def test_page_routes(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/p.db")
    monkeypatch.setenv("JIMMY_ADMIN_TOKEN", "secret")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    link = todo.page_link(appmod.jimmy.cfg, "Sample Body Shop", appmod.jimmy.db)
    path = "/t/" + link.split("/t/")[1]
    r = c.get(path)
    assert r.status_code == 200 and "today's list" in r.text
    r = c.get("/t/AAAAAAAAAAAAAAAAAAAA")
    assert r.status_code == 404 and "Try again" in r.text and "Go to my home page" in r.text  # friendly error page
    assert c.post("/admin/run").headers["content-type"].startswith("application/json")  # API calls keep JSON
    from jimmy import board
    bpath = "/t/" + board.link(appmod.jimmy).split("/t/")[1]
    assert "Recon vs Target Run Date" in c.get(bpath).text and "Inventory map" in c.get(bpath + "/map").text
    assert c.get(path + "/map").status_code == 404
    r = c.post("/admin/rotate-link", json={"name": "Sample Body Shop"}, headers={"x-admin-token": "secret"})
    assert r.status_code == 200
    assert c.get(path).status_code == 404


def test_analysis_tables_follow_kintone(make, clock):
    from sqlalchemy import select
    from jimmy import mirror
    j = make()
    j.run()
    with j.db.engine.connect() as c:
        cars = c.execute(select(mirror.cars_current)).mappings().all()
        steps = c.execute(select(mirror.steps_current)).mappings().all()
        people = c.execute(select(mirror.people_current)).mappings().all()
    snap = j.k.snapshot()
    assert len(cars) == len(snap.cars) and len(steps) == sum(len(x.steps) for x in snap.cars) and people
    mirror.sync(j.db, snap, j.now())  # picks up what this run wrote to Kintone
    first = mirror.sync(j.db, snap, j.now())
    assert first == {"cars_current": 0, "steps_current": 0, "people_current": 0}  # nothing changed
    gone = snap.cars.pop()
    assert mirror.sync(j.db, snap, j.now())["cars_current"] == 1
    with j.db.engine.connect() as c:
        r = c.execute(select(mirror.cars_current).where(mirror.cars_current.c.car_id == gone.id)).mappings().one()
    assert r["in_open_list"] is False and r["stock"] == gone.stock


def test_recon_board(make, clock):
    from jimmy import board
    j = make()
    j.run()
    html = board.render(j, j.k.snapshot())
    assert "off track" in html and "4821" in html and "no run date" in html
    assert "/t/" in board.link(j)


def test_gps_on_tap_and_map(make, clock):
    from jimmy import carmap
    j = make(team_batching=True)
    j.k.locations = [
        {"name": "Glenside lot", "type": "Lot", "lat": 40.10, "lng": -75.15},
        {"name": "Sample Mechanic", "type": "Vendor", "vendor": "Sample Mechanic", "lat": 40.17, "lng": -75.10},
        {"name": "Empty Glass Shop", "type": "Vendor", "vendor": "Empty Glass Shop", "lat": 40.08, "lng": -75.09},
    ]
    j.run()
    snap = j.k.snapshot()
    dan = snap.person("Dan Driver")
    jobs = [t for t in todo.team_tasks(j, snap, dan) if t.id.startswith("job:")]
    assert jobs
    html = todo.render(j, snap, dan, "/t/x")
    assert "data-gps=1" in html and "geolocation" in html
    job = next(t for t in jobs if "Sample Mechanic to" in t.detail)
    # staff taps (here Dee marking a detail done from the main shop) log GPS but never move a car
    dee = snap.person("Dee Detail")
    det = next(t for t in todo.team_tasks(j, snap, dee) if t.id.startswith("step:"))
    todo.act(j, dee, det.id, "done", {"lat": "40.10", "lng": "-75.15", "acc": "5"}, {})
    ev = j.db.events("gps")[-1]
    assert ev["data"]["moves_car"] is False and j.k.snapshot().car(ev["car_id"]).gps_lat is None
    # driver taps Picked up from the main lot, miles from the mechanic: not saved, flagged
    msg = todo.act(j, dan, job.id, "picked_up", {"lat": "40.10", "lng": "-75.15", "acc": "10"}, {})
    assert msg.startswith("Not saved") and j.db.events("move_flagged")
    car_id = j.db.events("move_flagged")[-1]["car_id"]
    assert j.k.snapshot().car(car_id).gps_lat is None
    snap = j.k.snapshot()
    check = next(t for t in todo.team_tasks(j, snap, dan) if t.id == job.id)
    assert check.title.startswith("Check:") and ("confirm_move", "I'm at the car") in check.actions
    # at the mechanic: saved
    msg = todo.act(j, dan, job.id, "picked_up", {"lat": "40.1702", "lng": "-75.1003", "acc": "12"}, {})
    c = j.k.snapshot().car(car_id)
    assert c.gps_lat == 40.1702 and "Dan Driver" in c.gps_by and "picked up" in msg
    d = carmap.data(j, j.k.snapshot())
    assert any(x["stock"] == c.stock for x in d["gps"])  # on the road: placed by phone GPS
    empty = next(p for p in d["places"] if p["name"] == "Empty Glass Shop")
    assert empty["vendor"] and empty["cars"] == [] and empty["active"]  # only drawn with "Show all vendors"
    assert "Sample Mechanic" not in d["no_pin"] and d["no_pin"]  # vendors we have no address for are named
    page = carmap.render(j, j.k.snapshot())
    assert "Inventory map" in page and "Show all vendors" in page


def test_map_places_our_lots_and_the_auction(make, clock):
    """Marc, Dec 22: "our Salem location isnt showing on the map"."""
    from jimmy import carmap
    j = make()
    auction = j.cfg.auction_location
    locs = j.k.locations = [
        {"name": "Glenside lot", "type": "Lot", "lat": 40.16, "lng": -76.38},
        {"name": "Wyandotte Storage", "type": "Lot", "lat": 40.15, "lng": -75.12},
        {"name": "Wyandotte Tires", "type": "Vendor", "vendor": "Wyandotte Tires", "lat": 40.15, "lng": -75.12},
        {"name": auction, "type": "Auction", "lat": 40.14, "lng": -76.38},
    ]
    def at(name):
        return (carmap.place_for(j, locs, name) or {}).get("name")
    assert at("Manheim lot") == "Glenside lot" and at("Wyandotte Road lot") == "Wyandotte Storage"
    assert at("MAA - At Sale to Run") == auction and at("Salem lot") is None
    assert carmap.data(j, j.k.snapshot())["no_lot"] == ["Salem"]
    shops = ["Southampton Collision", "O'Neil Nissan", "O'Neil Buick GMC", "Kelly Nissan", "Maaco Hatboro", "Jimmy Shine"]
    assert carmap.close_name("South Hampton Collision", shops) == "Southampton Collision"
    assert carmap.close_name("ONiel Nissan", shops) == "O'Neil Nissan"
    assert carmap.close_name("ONiel Buick GMC", shops) == "O'Neil Buick GMC"
    assert not carmap.close_name("Maaco Philly", shops) and not carmap.close_name("Jimmy Dent", shops)
    locs.append({"name": "Salem", "type": "Lot", "lat": 40.0, "lng": -76.0})
    assert at("Salem lot") == "Salem" and carmap.data(j, j.k.snapshot())["no_lot"] == []
