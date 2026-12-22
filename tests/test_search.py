"""Find any car: managers edit, other staff view only, vendors can't search."""
from datetime import date

import pytest

from jimmy import carpage, search, todo


def stocks(cars):
    return [c.stock for c in cars]


def test_words_handle_speech_and_habits():
    assert search.words("Stock # 4471") == ["4471"]
    assert search.words("Silverado four four seven one") == ["silverado", "4471"]
    assert search.words("chevy malibu") == ["chevrolet", "malibu"]


def test_find_by_stock_vin_model_vendor_location(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    assert stocks(search.find(snap, "4821"))[0] == "4821"
    assert stocks(search.find(snap, "004810")) == ["4810"]  # last 6 of the VIN
    assert stocks(search.find(snap, "camry")) == ["4800"]
    assert stocks(search.find(snap, "2019 honda accord")) == ["4821"]
    assert stocks(search.find(snap, "chevy")) == ["4810"]
    assert set(stocks(search.find(snap, "sample body shop"))) == {"4821", "4800"}
    assert stocks(search.find(snap, "toyota 4800")) == ["4800"]  # every word must match
    assert search.find(snap, "toyota 4821") == []
    assert "4700" in stocks(search.find(snap, "prius"))  # sold cars still found
    j.k.update_car("c6", {"current_location": "Overflow lot"})
    assert stocks(search.find(j.k.snapshot(), "overflow")) == ["4840"]


def test_who_sees_what(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    sam, dan, vendor = snap.person("Sam Manager"), snap.person("Dan Driver"), snap.person("Sample Body Shop")
    assert search.can_search(sam) and search.can_search(dan) and not search.can_search(vendor)
    assert search.can_edit(j, sam) and not search.can_edit(j, dan)
    mine = search.render(j, snap, sam, "accord", "/t/x/search", "/t/x", me="x")
    assert "Open car page and edit" in mine and "?me=x" in mine
    staff = search.render(j, snap, dan, "accord", "/t/y/search", "/t/y", me="y")
    assert "edit" not in staff.split("<main>")[1].split("</main>")[0] and "Tap where it is now" in staff and "Where" in staff and "BodyShop" in staff
    board = search.render(j, snap, None, "accord", "/t/b/search", "/t/b")
    assert "Open car page ›" in board and "?me=" not in board
    for html in (mine, staff, board):
        assert "Since 1949!" in html and "/jimmy.jpg" in html and "SpeechRecognition" in html
    assert [e for e in j.db.events("car_search") if (e["data"] or {}).get("query") == "accord"]


def test_daily_pages_have_the_box_only_for_team(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    assert "role=search" in todo.render(j, snap, snap.person("Dan Driver"), "/t/d")
    assert "role=search" not in todo.render(j, snap, snap.person("Sample Body Shop"), "/t/v")
    from jimmy import board
    assert "role=search" in board.render(j, snap)
    assert "?me=abc" in board.render(j, snap, me="abc") or "/t/abc/search" in board.render(j, snap, me="abc")


def test_manager_edits_are_logged_with_who(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    car, sam, dan = snap.car("c1"), snap.person("Sam Manager"), snap.person("Dan Driver")
    assert "Only managers" in search.edit_car(j, snap, dan, car, {"target_sale": "2026-12-25"})
    assert "Friday" in search.edit_car(j, snap, sam, car, {"target_sale": "2026-12-23"})
    msg = search.edit_car(j, snap, sam, car, {"target_sale": "2027-01-08", "location": "Overflow lot"})
    assert "Saved" in msg
    snap = j.k.snapshot()
    car = snap.car("c1")
    assert car.target_sale == date(2027, 1, 8) and car.current_location == "Overflow lot"
    changes = [e for e in j.db.events("field_change", car_id="c1") if e["actor"] == "Sam Manager"]
    assert {(e["data"] or {}).get("field") for e in changes} >= {"target_sale", "current_location"}
    # Target Run Date went to Kintone itself, not Jimmy's shadow copy
    assert "target_sale" not in j.k.saved("car", "c1")
    s = car.steps[0]
    assert "Saved" in search.edit_step(j, snap, sam, car, s, {"due": "2026-12-16", "notes": "rear bumper only"})
    s2 = j.k.snapshot().step(s.id)[1]
    assert s2.due == date(2026, 12, 16) and s2.notes == "rear bumper only"
    assert "Only managers" in search.edit_step(j, snap, dan, car, s, {"notes": "x"})
    html = carpage.render(j, j.k.snapshot(), j.k.snapshot().car("c1"), "/car/a/b", sam, "x")
    assert "Edit this car" in html and "(Sam Manager)" in html
    assert "Edit this car" not in carpage.render(j, j.k.snapshot(), j.k.snapshot().car("c1"), "/car/a/b", dan, "y")


@pytest.fixture
def client(make, monkeypatch):
    from fastapi.testclient import TestClient
    from jimmy import app as appmod
    j = make(lean=True)
    j.run()
    monkeypatch.setattr(appmod, "jimmy", j)
    return TestClient(appmod.app), j


def test_routes(client):
    c, j = client
    sam, dan, v = (todo.code(j.cfg, n, j.db) for n in ("Sam Manager", "Dan Driver", "Sample Body Shop"))
    assert c.get(f"/t/{sam}/search", params={"q": "4821"}).status_code == 200
    assert "Tap where it is now" in c.get(f"/t/{dan}/search", params={"q": "4821"}).text
    # a driver moves any car right from the search, and lands back on it (Marc, Dec 22)
    any_car = j.k.snapshot().car("c3")
    r = c.post(carpage.path(j.cfg, any_car) + "/act", data={"me": dan, "action": "move_car", "where": "lot:Manheim",
                                                            "q": any_car.stock})
    assert r.status_code == 200 and "to Manheim lot" in r.text and "/search?q=" in str(r.url)
    assert j.k.snapshot().car("c3").current_location == "Manheim lot"
    j.k.update_car("c3", {"color": "Blue", "make": "Jeep", "model": "Cherokee"})
    assert "Jeep Cherokee" in c.get(f"/t/{dan}/search", params={"q": "blue jeep"}).text
    assert c.get(f"/t/{v}/search", params={"q": "4821"}).status_code == 404
    assert c.get(f"/t/{sam}/board").status_code == 200
    assert c.get(f"/t/{dan}/board").status_code == 404
    car = j.k.snapshot().car("c3")
    path = carpage.path(j.cfg, car)
    r = c.post(path + "/act", data={"me": sam, "action": "edit_car", "location": "Overflow lot"},
               follow_redirects=False)
    assert r.status_code == 303 and "Saved" in r.headers["location"].replace("%20", " ")
    r = c.post(path + "/act", data={"me": dan, "action": "edit_car", "location": "Lot"}, follow_redirects=False)
    assert "Only%20managers" in r.headers["location"]


# ---- plain-language search and the AI fallback (Marc, Dec 11) ------------------------
def _add_trucks(j):
    from jimmy.kintone import _car_from_fixture
    for n, color, src, bought in (("5001", "Blue", "JL Freed", "2026-12-08"),
                                  ("5002", "Red", "JL Freed", "2026-12-08"),
                                  ("5003", "Dark Blue Metallic", "Manheim", "2026-12-08"),
                                  ("5004", "Blue", "JL Freed", "2026-11-20")):
        j.k.cars.append(_car_from_fixture({"id": f"t{n}", "stock": n, "vin": f"1GCUYDED0LZ00{n}", "year": "2020",
                                           "make": "Chevrolet", "model": "Silverado 1500 LT", "color": color,
                                           "source": src, "purchase_date": bought, "steps": []}))


def test_parse_plain_language():
    pq = search.parse("Blue Chevy truck that I bought at JL Freed last Tuesday", date(2026, 12, 14))
    assert pq.colors == {"blue"} and pq.bodies == {"truck"} and pq.words == ["chevrolet"]
    assert pq.source == "jl freed" and pq.bought[0] <= date(2026, 12, 8) <= pq.bought[1]
    assert search.parse("silver suv bought 12/3", date(2026, 12, 14)).bought == (date(2026, 12, 3),) * 2
    assert search.parse("camry from yesterday", date(2026, 12, 14)).bought == (date(2026, 12, 13),) * 2


def test_blue_chevy_truck_from_jl_freed_last_tuesday(make):
    j = make(lean=True)
    _add_trucks(j)
    snap = j.k.snapshot()
    today = date(2026, 12, 14)
    assert stocks(search.find(snap, "blue Chevy truck I bought at JL Freed last Tuesday", today=today)) == ["5001"]
    assert set(stocks(search.find(snap, "blue chevy truck", today=today))) == {"5001", "5003", "5004"}
    assert "4810" not in stocks(search.find(snap, "chevy truck", today=today))  # a Malibu is a sedan
    assert "4810" in stocks(search.find(snap, "chevy sedan", today=today))
    # Kintone has no color for the fixture cars: unknown doesn't rule a car out
    assert "4800" in stocks(search.find(snap, "white camry", today=today))
    html = search.render(j, snap, snap.person("Sam Manager"), "blue chevy truck from JL Freed last tuesday",
                         "/t/x/search", "/t/x", me="x")
    assert "Stock 5001" in html and "Stock 5002" not in html and "Looking for:" in html


def test_ai_fallback_when_nothing_matches(make):
    j = make(lean=True)
    j.run()
    seen = {}

    def fake(query, cars, today):
        seen["n"] = len(cars)
        return [{"stock": "4821", "why": "Accord with body work at Sample Body Shop"}, {"stock": "9999", "why": "x"}]
    j.brain.find_cars = fake
    snap = j.k.snapshot()
    html = search.render(j, snap, snap.person("Sam Manager"), "the honda thats getting its bumper done",
                         "/t/x/search", "/t/x", me="x")
    assert "Jimmy's guess: Accord with body work" in html and "Stock 4821" in html and "9999" not in html
    assert seen["n"] >= 6 and j.db.events("car_search_ai")

    def broken(*a):
        raise RuntimeError("api down")
    j.brain.find_cars = broken
    html = search.render(j, snap, snap.person("Sam Manager"), "zzz qqq", "/t/x/search", "/t/x", me="x")
    assert "couldn't guess" in html and j.db.events("car_search_ai_failed")
