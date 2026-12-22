"""One car through the whole process on the real pages, one tap at a time (Marc, Dec 22: "make sure this system
works 100%"): check-in, parts, driver moves, estimate, approval, completed photos, final check, auction. Each
person must find the next thing to do on their own list, or the car sits."""
import importlib
import re
from datetime import date
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

from jimmy import todo
from jimmy import inspections as I
from jimmy import transport
from jimmy.models import DONE, LOC_AUCTION, LOC_LOT, NOT_SCHEDULED, SCHEDULED, Car, Person, Step

STOCK, BODY = "254931", "Sample Body Shop"
PASS = {f"r_{k}": "pass" for k, _ in I.CATEGORIES}
JPG = ("p.jpg", b"\xff\xd8\xff\xe0sample", "image/jpeg")


class Forms(HTMLParser):
    """The page's forms: hidden fields and buttons, enough to tap a button the way a phone does."""

    def __init__(self, html):
        super().__init__()
        self.forms, self.cur = [], None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.cur = SimpleNamespace(action=a.get("action", ""), hidden={}, buttons=[], names=set())
            self.forms.append(self.cur)
        elif self.cur is not None:
            if tag == "input" and a.get("type") == "hidden":
                self.cur.hidden[a.get("name")] = a.get("value") or ""
            if tag == "button":
                self.cur.buttons.append(a.get("value") or "")
            if a.get("name"):
                self.cur.names.add(a["name"])

    def handle_endtag(self, tag):
        if tag == "form":
            self.cur = None


@pytest.fixture
def shop(make, clock, monkeypatch):
    j = make(photo_step_types=[])
    j.k.team += [
        Person(id="t81", name="Nick Inspector", kind="team", mobile="717-555-0281", role="Inspector",
               tags={"Check In / Final Check": ["All"]}),
        Person(id="t82", name="Kevin Parts", kind="team", mobile="717-555-0282", role="Parts", tags={"Parts": ["Salem"]})]
    j.k.cars.append(Car(id="c931", stock=STOCK, vin="5TDJZRFH0JS254931", year="2018", make="Toyota", model="Highlander",
                        purchase_date=date(2026, 12, 14), target_sale=date(2027, 1, 15), current_location="Salem",
                        location_type=LOC_LOT, buyer="Ben Catanese"))
    j.cfg.inspection_step_types = {**j.cfg.inspection_step_types, "Body Damage": "BodyShop"}
    import jimmy.app as appmod
    monkeypatch.setenv("JIMMY_FAKE", "1")
    import jimmy.wiring as w
    monkeypatch.setattr(w, "build", lambda *a, **k: j)
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)

    def car():
        return next(x for x in j.k.snapshot().cars if x.stock == STOCK)

    def step(typ):
        return [s for s in car().steps if s.type == typ][-1]

    def cards(who):
        snap = j.k.snapshot()
        return [t for t in todo.tasks_for(j, snap, snap.person(who)) if STOCK in t.title + t.detail]

    def tap(who, action, fields=None, files=None):
        url = "/t/" + todo.code(j.cfg, who, j.db)
        page = c.get(url)
        assert page.status_code == 200
        ids = {t.id for t in cards(who)}
        f = next((f for f in Forms(page.text).forms if f.hidden.get("task") in ids and action in f.buttons), None)
        assert f, f"{who} has no '{action}' button for the car: {[(t.title, t.actions) for t in cards(who)]}"
        assert not set(fields or {}) - f.names and not set(files or {}) - f.names
        r = c.post(f.action, data={**f.hidden, **(fields or {}), "action": action},
                   files=[(k, JPG) for k in files] if files else None, follow_redirects=False)
        assert r.status_code == 303
        return r.headers["location"]

    def inspect(who, kind, fields, files=()):
        t = next(t for t in cards(who) if t.id.startswith("insp:"))
        page = c.get(t.href)
        f = next(f for f in Forms(page.text).forms if f.hidden.get("kind") == kind)
        r = c.post(f.action, data={**f.hidden, **PASS, "parts": "No", **fields}, files=[(k, JPG) for k in files] or None,
                   follow_redirects=False)
        assert r.status_code == 303
        return r.headers["location"]

    return SimpleNamespace(j=j, c=c, car=car, step=step, cards=cards, tap=tap, inspect=inspect, clock=clock)


def texts(j, suffix):
    return [b for to, b in j.sms.sent if to.endswith(suffix)]


def test_one_car_from_check_in_to_the_auction(shop):
    s, j = shop, shop.j
    # check-in: a body Fail with the vendor picked on the form, and a part to order
    s.inspect("Nick Inspector", I.CHECKIN, {"r_body": "fail", "d_body": "Bumper scuffed", "v_body": BODY, "parts": "Yes",
                                            "parts_notes": "Second key", "checkin_loc": "Salem"}, ["p_body"])
    assert s.step("BodyShop").vendor == BODY and s.step("BodyShop").status == SCHEDULED
    told = [b for b in texts(j, "5550101") if STOCK in b]
    assert len(told) == 1 and "assigned to you" in told[0] and "Our driver will bring it" in told[0]
    assert not s.cards("Sam Manager")  # nothing for the manager to chase: the job is on its way
    # parts, by the car's location
    s.tap("Kevin Parts", "ordered", {"date": "2026-12-15"})
    s.tap("Kevin Parts", "arrived")
    # the driver takes it there
    s.clock.set(2026, 12, 14, 11)
    j.run()
    s.tap("Dan Driver", "picked_up")
    s.tap("Dan Driver", "delivered")
    assert s.car().current_location == BODY
    # estimate and before photos, approval by the buyer, work, completed photos
    s.tap(BODY, "estimate", {"amount": "640", "note": "Bumper"}, ["files"])
    s.tap("Ben Catanese", "y")
    assert any("approved, $640" in b for b in texts(j, "5550101"))
    s.tap(BODY, "status=working")
    s.tap(BODY, "done", files=["files"])
    assert s.step("BodyShop").status == DONE and s.step("BodyShop").ready_to_pay
    # back to the lot it was checked in at, not always the main lot
    s.clock.set(2026, 12, 15, 9)
    j.run()
    s.tap("Dan Driver", "picked_up")
    s.tap("Dan Driver", "delivered")
    assert s.car().current_location == "Salem lot" and s.car().location_type == LOC_LOT
    # final check: every known issue marked, then the auction run on the cutoff day
    page = s.c.get(next(t for t in s.cards("Nick Inspector")).href).text
    marks = {n: "fixed" for n in re.findall(r"name='?(ki_[^' >]+)", page)}
    assert marks
    no = s.inspect("Nick Inspector", I.FINAL, {"video": "https://youtu.be/abcdefghijk"})
    assert "Not%20saved" in no
    yes = s.inspect("Nick Inspector", I.FINAL, {"video": "https://youtu.be/abcdefghijk", **marks})
    assert "Final%20check%20passed" in yes
    s.clock.set(2027, 1, 14, 9)
    j.run()
    s.tap("Dan Driver", "picked_up")
    s.tap("Dan Driver", "delivered")
    assert s.car().location_type == LOC_AUCTION and s.car().current_location == j.cfg.auction_location


def test_a_car_that_may_go_back_waits_for_the_manager(shop):
    s, j = shop, shop.j
    s.inspect("Nick Inspector", I.CHECKIN, {"r_body": "fail", "d_body": "Frame bent", "v_body": BODY, "arb": "1",
                                            "arb_reason": "Frame damage"}, ["p_body"])
    assert s.step("BodyShop").status == NOT_SCHEDULED and not [b for b in texts(j, "5550101") if STOCK in b]
    s.tap(s.step("BodyShop").owner, "start")  # one tap on the manager's list sends it
    assert s.step("BodyShop").status == SCHEDULED and [b for b in texts(j, "5550101") if STOCK in b]
    assert "start" not in [a for t in s.cards(s.step("BodyShop").owner) for a, _ in t.actions]


def test_a_failed_final_check_sends_the_redo_to_the_vendor(shop):
    s, j = shop, shop.j
    raw = next(x for x in j.k.cars if x.stock == STOCK)
    raw.steps.append(Step(id="s931", car_id="c931", type="BodyShop", vendor=BODY, status=DONE, order=1,
                          completed=date(2026, 12, 14), after_photos=1, owner="Sam Manager"))
    raw.checkin_inspection = "done"
    s.inspect("Nick Inspector", I.FINAL, {"r_body": "fail", "d_body": "Paint run", "v_body": BODY}, ["p_body"])
    assert s.step("BodyShop").id != "s931" and s.step("BodyShop").status == SCHEDULED
    s.clock.set(2026, 12, 14, 11)
    j.run()
    s.tap("Dan Driver", "picked_up")


def test_home_is_the_cars_own_lot(shop):
    from jimmy import procloc
    j, car = shop.j, shop.car()
    assert transport.home(j, car) == "Manheim lot"  # not checked in yet: the main lot
    procloc.stamp(j, car, "Salem", "Nick Inspector", "checked in")
    assert transport.home(j, car) == "Salem lot"
