"""Texts about one car link straight to that car on the person's page, and the
page goes back to their list once nothing is left there (Marc, Dec 15)."""
from jimmy import teamtexts as TT
from jimmy import todo


def test_text_about_one_car_links_to_that_car(make, clock):
    j = make(team_batching=True)
    snap = j.k.snapshot()
    v = snap.person("Sample Body Shop")
    car = snap.car("c1")
    body = TT.with_link(j, v, "Jimmy: please send the estimate for 4821. Reply STOP to opt out.", [car])
    assert f"This car: {todo.page_link(j.cfg, v.name, j.db)}/car/4821" in body
    assert body.endswith("Reply STOP to opt out.")
    # several cars, or none: the whole list
    two = TT.with_link(j, v, "Jimmy: two cars.", [car, snap.car("c3")])
    assert "Your list: " in two and "/car/" not in two
    # a vendor with no step on that car never gets a car link
    assert "/car/" not in TT.with_link(j, v, "Jimmy: hi.", [snap.car("c4")])


def test_car_view_shows_only_their_items_then_returns_to_list(make, clock):
    j = make(team_batching=True)
    clock.set(2026, 12, 14, 8, 5)
    j.run()
    snap = j.k.snapshot()
    v = snap.person("Sample Body Shop")
    car = todo.find_car(snap, "4821")
    assert car is not None and todo.find_car(snap, "#4821") is car
    tasks = todo.car_tasks(j, snap, v, car)
    assert tasks and all(todo._task_car(j, snap, t).id == car.id for t in tasks)
    html = todo.render_car(j, snap, v, "/t/x", car, tasks)
    assert "Back to my list" in html and "name=car value='4821'" in html
    assert "4800" not in html  # the vendor's other car isn't on this view
    assert "Sample Mechanic" not in html  # never other vendors' names
    # a car they have nothing on: no items
    assert todo.car_tasks(j, snap, v, todo.find_car(snap, "4810")) == []


def test_car_route_redirects_to_list_when_done(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/p.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    j = appmod.jimmy
    base = "/t/" + todo.page_link(j.cfg, "Sample Body Shop", j.db).split("/t/")[1]
    snap = j.k.snapshot()
    v = snap.person("Sample Body Shop")
    stock = next(car.stock for car in snap.cars if todo.car_tasks(j, snap, v, car))
    r = c.get(f"{base}/car/{stock}")
    assert r.status_code == 200 and "Back to my list" in r.text
    # a car not on their list goes straight to the list
    r = c.get(f"{base}/car/999999", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(base + "?msg=")
    # a tap from the car view comes back to the car view...
    t = todo.car_tasks(j, snap, v, todo.find_car(snap, stock))[0]
    r = c.post(f"{base}/act", data={"task": t.id, "action": "newdate", "date": "2026-12-30", "car": stock},
               follow_redirects=False)
    assert r.headers["location"].startswith(f"{base}/car/{stock}?msg=")
    # ...which sends them back to the list once nothing needs them on that car
    monkeypatch.setattr(todo, "car_tasks", lambda *a, **k: [])
    r = c.get(r.headers["location"], follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(base + "?msg=")
    assert "list" in c.get(r.headers["location"]).text


def test_staff_with_nothing_on_the_car_get_the_car_page(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/p.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    from jimmy import carpage
    c = TestClient(appmod.app)
    j = appmod.jimmy
    base = "/t/" + todo.page_link(j.cfg, "Ben Catanese", j.db).split("/t/")[1]
    car = j.k.snapshot().car("c2")
    monkeypatch.setattr(todo, "car_tasks", lambda *a, **k: [])
    r = c.get(f"{base}/car/{car.stock}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(carpage.path(j.cfg, car))
    # after a tap (a message comes back) it's their list, not the car page
    r = c.get(f"{base}/car/{car.stock}?msg=Done.", follow_redirects=False)
    assert r.headers["location"].startswith(base + "?msg=")
