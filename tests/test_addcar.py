"""Cars > Add a car, and Edit vehicle fields on the car's page (Marc, Dec 30)."""
import json
import re

import pytest

from jimmy import addcar, carbook, carcopy, carpage, dashboard
from tests.test_carbook import VINS, Kintone, wire
from tests.test_dashboard import sign_in, site  # noqa: F401

NEW = "1FTFW1ET9DFC10312"


def boxes(html):
    return set(re.findall(r"name='f:([^']+)'", html))


def main_of(html):
    return html.split("<main>")[1].split("</main>")[0]


def test_vin_check():
    assert addcar.vin_problem(NEW) == "" and all(addcar.vin_problem(v) == "" for v in VINS[:2])
    assert "17" in addcar.vin_problem(NEW[:-1])
    assert "I, O or Q" in addcar.vin_problem("O" + NEW[1:])
    assert "looks wrong" in addcar.vin_problem(NEW[:-1] + "3")


def test_adding_a_car(site):  # noqa: F811
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    page = c.get(addcar.PATH).text
    assert {"vin", "stock_number", "year", "make", "model", "in_stock", "purchase_price"} <= boxes(page) and "status" not in boxes(page)
    form = {"f:vin": NEW.lower(), "f:year": "2013", "f:make": "Ford", "f:model": "F-150", "f:miles": "81,200", "f:purchase_price": "$14,500",
            "f:in_stock": "2026-12-14", "location": "", "target_sale": "2026-12-18"}
    r = c.post(addcar.PATH, data=form, follow_redirects=False)
    assert r.status_code == 303 and "/dashboard/car/" in r.headers["location"], r.text[:300]
    car = next(x for x in j.k.snapshot().cars if x.vin == NEW)
    assert (car.stock, car.status, car.miles, car.purchase_price, str(car.target_sale)) == ("C10312", "IN STOCK", 81200, 14500.0, "2026-12-18")
    assert "Stock C10312 is added" in c.get(r.headers["location"]).text
    assert "C10312" in c.get("/dashboard").text  # on the recon board
    again = c.post(addcar.PATH, data=form)
    assert again.status_code == 422 and "already here as stock C10312" in again.text and "value='2013'" in again.text
    assert j.db.events("car_added", last=1)[-1]["person"] == "Boss" or j.db.events("car_added")


def test_what_is_refused(site):  # noqa: F811
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    n = len(j.k.snapshot().cars)
    typo = NEW[:-1] + "3"
    r = c.post(addcar.PATH, data={"f:vin": typo})
    assert "looks wrong" in r.text and "The VIN is right" in r.text
    taken = j.k.snapshot().cars[0].stock
    assert "already used" in c.post(addcar.PATH, data={"f:vin": NEW, "f:stock_number": taken}).text
    assert "has to be a number" in c.post(addcar.PATH, data={"f:vin": NEW, "f:miles": "lots"}).text
    assert "Type the VIN" in c.post(addcar.PATH, data={}).text
    j.cfg.read_only = True
    assert "read-only" in c.post(addcar.PATH, data={"f:vin": NEW}).text
    j.cfg.read_only = False
    assert len(j.k.snapshot().cars) == n
    assert c.post(addcar.PATH, data={"f:vin": typo, "vin_ok": "1"}, follow_redirects=False).status_code == 303
    assert len(j.k.snapshot().cars) == n + 1


def fields_form(html):
    """The page's own form as a browser sends it."""
    out = {}
    html = main_of(html)
    for n, v in re.findall(r"<input type=(?:text|date|time|datetime-local|hidden) name='([^']+)' value='([^']*)'", html):
        out[n] = v.replace("&quot;", '"').replace("&#x27;", "'").replace("&amp;", "&")
    for n, v in re.findall(r"<textarea name='([^']+)'[^>]*>([^<]*)<", html):
        out[n] = v
    return out


def test_editing_fields_saves_only_what_changed(site):  # noqa: F811
    j, c, roles = site
    sign_in(j, c, "boss@example.com")
    car = next(x for x in j.k.snapshot().cars if x.stock == "4821")
    base = "/dashboard" + carpage.path(j.cfg, car)
    assert "Edit vehicle fields" in c.get(base).text or not car.details
    form = fields_form(c.get(base + "/fields").text)
    other = dict(form)
    form.update({"f:color": "Blue", "f:Notes": "Two keys", "f:purchase_price": "15000"})
    r = c.post(base + "/fields", data=form, follow_redirects=False)
    assert r.status_code == 303
    now = j.k.snapshot().car(car.id)
    assert (now.color, now.details["Notes"], now.purchase_price, now.make) == ("Blue", "Two keys", 15000.0, car.make)
    store = addcar._store(j)
    assert store.writes[-1] == ("car", car.id, {"color": "Blue", "Notes": "Two keys", "purchase_price": "15000"})
    log = [e["data"] for e in j.db.events("field_change")]
    assert not any("15000" in json.dumps(e) for e in log) and any(e.get("new") == "Blue" for e in log)
    other["f:color"] = "Red"  # a second person, on the old page
    r = c.post(base + "/fields", data=other)
    assert r.status_code == 422 and "someone changed Color" in r.text
    assert "Nothing was changed" in c.get(c.post(base + "/fields", data=fields_form(c.get(base + "/fields").text), follow_redirects=False).headers["location"]).text


def test_who_may(site):  # noqa: F811
    j, c, roles = site
    car = j.k.snapshot().cars[0]
    base = "/dashboard" + carpage.path(j.cfg, car)
    assert c.get(addcar.PATH, follow_redirects=False).status_code == 303  # signed out
    mgr = roles["manager"]
    sign_in(j, c, mgr.email)
    assert "purchase_price" not in boxes(c.get(addcar.PATH).text)  # money is for Owners and Billing
    page = c.get(base + "/fields").text
    assert "color" in boxes(page) and "purchase_price" not in boxes(page)
    c.post(addcar.PATH, data={"f:vin": NEW, "f:purchase_price": "9"})
    assert next(x for x in j.k.snapshot().cars if x.vin == NEW).purchase_price is None


@pytest.mark.parametrize("switched", [False, True])
def test_on_real_records_before_and_after_the_switch(site, switched):  # noqa: F811
    j, c, _ = site
    k = Kintone()
    people = j.k.snapshot()
    raw = wire(j, k)
    lean = j.k
    whole = type(lean).snapshot

    class WithTeam(type(lean)):
        def snapshot(self):
            s = whole(self)
            s.team, s.vendors = people.team, people.vendors
            return s
    lean.__class__ = WithTeam
    if switched:
        j.db.put(carcopy.ON, "1")
        carcopy.tick(j)
        ok, said = carcopy.switch(j, "Marc")
        assert ok, said
    sign_in(j, c, "boss@example.com")
    assert "belongs" not in c.get(addcar.PATH).text
    asked = c.get(addcar.PATH + f"/vin?vin={VINS[0]}").json()
    assert "already here as stock 004352" in asked["say"]
    data = {"f:vin": NEW, "f:year": "2013", "f:Fees": "100", "f:purchase_price": "500", "f:Tags": ["Clean", "Hail"]}
    r = c.post(addcar.PATH, data=data, follow_redirects=False)
    assert r.status_code == 303, r.text[:500]
    if not switched:
        path, body = k.writes[-1]
        assert path == "/k/v1/record.json" and body["record"]["Tags"]["value"] == ["Clean", "Hail"]
        assert body["record"]["status"]["value"] == "IN STOCK"
        return
    assert not k.writes
    rec = carbook.search(j.db, f'vin = "{NEW}"')[0]
    assert rec["All_in"]["value"] == "600" and int(rec["$id"]["value"]) >= carbook.FIRST_ID
    car = raw.one_car(vin=NEW)
    base = "/dashboard" + carpage.path(j.cfg, car)
    form = fields_form(c.get(base + "/fields").text)
    form.update({"f:vin": VINS[1]})
    assert "belongs to stock 042788" in c.post(base + "/fields", data={**form, "f:Tags": ["Clean", "Hail"]}).text
    form.update({"f:vin": NEW[:-1] + "3"})
    r = c.post(base + "/fields", data={**form, "f:Tags": ["Hail"]}, follow_redirects=False)
    assert (NEW[:-1] + "3") in r.headers["location"]
    rec = carbook.get_record(j.db, car.id)
    assert rec["Tags"]["value"] == ["Hail"] and rec["vin"]["value"].endswith("3") and rec["Fees"]["value"] == "100"
    sold = raw.one_car(vin=VINS[2])  # a sold car's fields can be fixed too
    page = c.get("/dashboard" + carpage.path(j.cfg, sold) + "/fields")
    assert page.status_code == 200 and "Sold_Price" in boxes(page.text)


def test_the_menu_has_it():
    assert any(p == "/inventory/add" for p, _, _ in dashboard.NAV)
