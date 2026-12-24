"""A sold car keeps its page (Marc, Dec 22): everything on it, the audit history included, marked Sold and view only."""
import importlib
import re
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from jimmy import carmoney, carpage, search, soldcar, teamasks, todo, walkaround
from jimmy.db import metadata
from jimmy.kintone import RealKintone
from jimmy.lean import LeanStore
from jimmy.models import IN_STOCK, PENDING, SOLD, Person
from tests.test_dashboard import sign_in, site  # noqa: F401

JPG = b"\xff\xd8\xff\xe0photo"


def like_kintone(monkeypatch):
    """The sample store lists sold cars too; the real one only ever lists cars in stock and pending."""
    from jimmy.kintone import FakeKintone
    whole = FakeKintone.snapshot

    def snapshot(self):
        s = whole(self)
        s.cars = [c for c in s.cars if c.status in (IN_STOCK, PENDING)]
        return s
    monkeypatch.setattr(FakeKintone, "snapshot", snapshot)


def fill(j, stock="4821"):
    """A worked car: photo, estimate, note, cost, check-in, money, a change someone made. Then it sells."""
    snap = j.k.snapshot()
    car = next(c for c in snap.cars if c.stock == stock)
    sam, s = snap.person("Sam Manager"), car.steps[0]
    j.photo_store.put(f"{car.id}/p1.jpg", JPG, "image/jpeg")
    j.db.add_photo(car_id=car.id, step_id=s.id, phase="before", storage_key=f"{car.id}/p1.jpg", content_type="image/jpeg")
    walkaround.attach(j, car, "Sam Manager", 1, youtube="abcdefghijk")
    teamasks.post(j, snap, sam, car, "Left mirror was replaced", "")
    search.edit_car(j, snap, sam, car, {"target_sale": "2027-01-08", "location": "Overflow lot"})
    carmoney.save(j, car, "Ben Catanese", {"purchase_price": "15100"})
    raw = soldcar._store(j)
    base = getattr(raw, "inner", raw)
    c = next(c for c in base.cars if c.id == car.id)
    c.status, c.sold_date = SOLD, date(2026, 12, 11)
    c.details = {"Net_Sold_For": "17,250", "Floorplan_Payoff": "9,999", "Keys": "2"}
    return car


def main_of(html):
    return html.split("<main>")[1].split("</main>")[0]


def rows(j):
    """Everything in Jimmy's database except the log of what was opened."""
    with j.db.engine.connect() as c:
        return {t.name: [tuple(r) for r in c.execute(select(t))] for t in metadata.sorted_tables if t.name != "events"}


def test_sold_car_opens_from_search_with_everything_on_it(site, monkeypatch):  # noqa: F811
    j, c, _ = site
    like_kintone(monkeypatch)
    car = fill(j)
    assert j.k.snapshot().car(car.id) is None  # it left the stock list
    j.kintone_raw = type("K", (), {"sold_records": lambda self, since: [{
        "car_id": car.id, "stock": car.stock, "vin": car.vin, "year": car.year, "make": car.make, "model": car.model,
        "source": "", "sold_date": "2026-12-11", "purchase": {}}]})()
    sign_in(j, c, "boss@example.com")
    found = c.get(f"/dashboard/search?q={car.vin}").text
    href = re.search(r"href='(/dashboard/car/[^']+)'>Open car page", found).group(1)
    page = main_of(c.get(href).text)
    assert "Sold Fri 12/11" in page and soldcar.VIEW_ONLY in page
    for there in (car.vin, "Left mirror was replaced", "Overflow lot", car.steps[0].type, "$15,100", "Net sold for", "id=history",
                  "Target run", "Last known location"):
        assert there in page, there
    hist = page.split("id=history")[1]
    assert "Sam Manager" in hist  # who changed what
    photo = re.search(r"img src='([^']+/photo/\d+)'", page).group(1)
    assert c.get(photo).content == JPG
    assert "youtube.com/watch?v=abcdefghijk" in page  # its walkaround video stays (Marc, Dec 22)
    for gone in ("Edit this car", "name=action value=move_car", "value=edit_step", "value=assign", "/inspect'", "/cost'", "/money'",
                 "/arb'", "Waiting for check-in",
                 "Flag this car for arbitration"):
        assert gone not in page, gone
    assert "Projected ready" not in page.split("id=history")[0]  # only as something that changed once


def test_opening_it_writes_and_sends_nothing(site, monkeypatch):  # noqa: F811
    j, c, _ = site
    like_kintone(monkeypatch)
    car = fill(j)
    sign_in(j, c, "boss@example.com")
    path = "/dashboard" + soldcar.path(j.cfg, car.vin, car.stock)
    c.get(path)
    base = soldcar._store(j)
    base = getattr(base, "inner", base)
    before, sent, writes = rows(j), (len(j.sms.sent), len(j.email.sent)), len(base.writes)
    assert c.get(path).status_code == 200
    assert rows(j) == before and (len(j.sms.sent), len(j.email.sent)) == sent and len(base.writes) == writes


def test_only_notes_and_the_status_box_save(site, monkeypatch):  # noqa: F811
    j, c, _ = site
    like_kintone(monkeypatch)
    car = fill(j)
    s = car.steps[0]
    sign_in(j, c, "boss@example.com")
    path = "/dashboard" + soldcar.path(j.cfg, car.vin, car.stock)
    before = rows(j)
    for form in ({"action": "move_car", "where": "auction"}, {"action": "edit_car", "target_sale": "2027-01-15"},
                 {"action": "edit_step", "step": s.id, "notes": "x"}, {"action": "assign", "step": s.id, "vendor": "Sample Body Shop"},
                 {"action": "up", "step": s.id}, {"action": "procloc", "loc": "Salem"}):
        r = c.post(path + "/act", data=form, follow_redirects=False)
        assert r.status_code == 303 and "view%20only" in r.headers["location"], form
    for sub in ("/cost", "/money", "/inspect", "/arb", "/video/start", "/arb/video/start", "/crdrop"):
        assert c.post(path + sub, data={"action": "x"}).status_code == 404, sub
    assert rows(j) == before
    c.post(path + "/act", data={"action": "comment", "body": "Buyer called about the keys"})
    assert "Buyer called about the keys" in c.get(path).text
    r = c.post(path + "/act", data={"action": "car_status", "status": IN_STOCK}, follow_redirects=False)
    assert r.status_code == 303 and j.k.snapshot().car(car.id).status == IN_STOCK
    assert "Edit this car" in c.get(path).text  # back in stock: the normal page again


def test_marking_it_sold_keeps_you_on_its_page(site, monkeypatch):  # noqa: F811
    j, c, _ = site
    like_kintone(monkeypatch)
    car = j.k.snapshot().cars[0]
    sign_in(j, c, "boss@example.com")
    path = "/dashboard" + carpage.path(j.cfg, car)
    page = c.post(path + "/act", data={"action": "car_status", "status": SOLD, "how": "Auction", "sold_date": "2026-12-11",
                                       "sold_price": "9500"}).text
    assert "now Sold" in page and "Sold Fri 12/11" in page


def test_who_sees_what(make, monkeypatch):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    web = importlib.import_module("jimmy.app")
    like_kintone(monkeypatch)
    j = make(lean=True)
    monkeypatch.setattr(web, "jimmy", j)
    from fastapi.testclient import TestClient
    c = TestClient(web.app)
    car = fill(j)
    snap = j.k.snapshot()
    path = soldcar.path(j.cfg, car.vin, car.stock)

    def as_(name):
        return c.get(f"{path}?me={todo.code(j.cfg, name, j.db)}")
    owner, manager, driver = (main_of(as_(n).text) for n in ("Ben Catanese", "Sam Manager", "Dan Driver"))
    assert "Net sold for" in owner and "$15,100" in owner
    for page in (manager, driver, main_of(c.get(path).text)):
        assert "Net sold for" not in page and "17,250" not in page and "9,999" not in page and "$15,100" not in page
        assert "Keys" in page and "id=history" in page
    assert as_("Sample Body Shop").status_code == 404  # vendors never get a sold car's page
    assert c.get(path.replace("/car/", "/car/x")).status_code == 404  # the code in the link still has to be right
    assert snap.person("Sample Body Shop").kind == "vendor"


REC = {"$id": {"type": "__ID__", "value": "77"}, "$revision": {"type": "__REVISION__", "value": "3"}}


def test_real_kintone_reads_that_one_record_only(make):
    j = make()
    vin = "1GNKVFED4GJ229396"
    f = lambda v, t="SINGLE_LINE_TEXT": {"type": t, "value": v}  # noqa: E731
    from jimmy.kintone import CAR_OVERRIDES
    asked, wrote = [], []

    def handler(req):
        if req.method != "GET":
            wrote.append(req.url.path)
            return httpx.Response(200, json={})
        if req.url.path.endswith("fields.json"):
            return httpx.Response(200, json={"properties": {}})
        q = req.url.params.get("query", "")
        asked.append(q)
        if f'"{vin}"' in q or q.startswith('$id = "77"'):
            rec = {**REC, cf["stock"]: f("229396"), cf["vin"]: f(vin), cf["year"]: f("2016"), cf["make"]: f("CHEVROLET"),
                   cf["model"]: f("TRAVERSE LS"), cf["status"]: f("SOLD", "DROP_DOWN"), cf["sold_date"]: f("2026-12-22", "DATE")}
            return httpx.Response(200, json={"records": [rec]})
        return httpx.Response(200, json={"records": []})
    k = RealKintone(j.cfg, httpx.Client(base_url="https://x", transport=httpx.MockTransport(handler)))
    cf = {**k.fm["car"], **CAR_OVERRIDES}
    j.k = LeanStore(j.cfg, j.db, k)
    j.k._save("car", "77", {"current_location": "Manheim Auto Auction", "location_type": "Auction"})
    snap = j.k.snapshot()
    asked.clear()
    c, key = soldcar.path(j.cfg, vin, "229396").split("/")[2:]
    car = soldcar.get(j, snap, c, key)
    assert (car.stock, car.model, car.status, car.sold_date) == ("229396", "TRAVERSE LS", SOLD, date(2026, 12, 22))
    assert car.current_location == "Manheim Auto Auction"  # Jimmy's own saved values are back on it
    assert len(asked) == 1 and asked[0].startswith(f'{cf["vin"]} = "{vin}"') and not wrote
    assert j.k.snapshot().cars == []  # never in the list every screen reads
    assert k.one_car(vin='x" or $id > "0') is None  # nothing but a VIN goes in the question
    # sold longer ago than the sold list goes back: search asks for that one car
    j.kintone_raw = k
    html = search.render(j, j.k.snapshot(), j.k.snapshot().person("Sam Manager"), vin, "/t/x/search", "/t/x", me="x")
    assert "Stock 229396" in html and "Open car page" in html


def test_a_vin_with_an_empty_copy_opens_the_real_sale(make):
    """Dec 23: A98079 has a second, newer Kintone record (A98079A) dated 1900. Its page opened instead of the car's."""
    j = make()
    vin = "1FMCU0GDXJUA98079"
    from jimmy.kintone import CAR_OVERRIDES
    recs = []

    def handler(req):
        return httpx.Response(200, json={"properties": {}} if req.url.path.endswith("fields.json") else {"records": recs})
    k = RealKintone(j.cfg, httpx.Client(base_url="https://x", transport=httpx.MockTransport(handler)))
    cf = {**k.fm["car"], **CAR_OVERRIDES}
    for i, stock, sold in (("80", "A98079", "2026-12-22"), ("91", "A98079A", "1900-01-01"), ("92", "A98079B", None)):
        recs.append({"$id": {"type": "__ID__", "value": i}, "$revision": {"type": "__REVISION__", "value": "1"},
                     **{cf[n]: {"type": "SINGLE_LINE_TEXT", "value": v} for n, v in
                        (("stock", stock), ("vin", vin), ("status", "SOLD"), ("sold_date", sold))}})
    car = k.one_car(vin=vin)
    assert (car.id, car.stock, car.sold_date) == ("80", "A98079", date(2026, 12, 22))


def test_view_only_drops_forms_and_empty_foldouts():
    html = ("<div>keep<details><summary>Add</summary><div class=card><form class=a method=post action='x'><input></form></div>"
            "</details><details><summary>Costs</summary><p>$5</p><form method='post'>x</form></details>"
            "<form method=get>find</form></div>")
    assert soldcar.view_only(html) == "<div>keep<details><summary>Costs</summary><p>$5</p></details><form method=get>find</form></div>"
