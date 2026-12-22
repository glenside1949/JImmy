"""In stock / Pending / Sold on the car page, and the weekly follow-up list (Marc, Dec 22)."""
from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from jimmy import carpage, carstatus as CS, fixloc, priority, roles, todo
from jimmy.kintone import RealKintone
from jimmy.models import IN_STOCK, PENDING, SOLD, Person
from tests.test_dashboard import sign_in, site  # noqa: F401


def _raw(j):
    return CS._store(j)


def _car(j, cid):
    return j.k.snapshot().car(cid)


def _path(j, car):
    return "/dashboard" + carpage.path(j.cfg, car)


def _set(j, who, car, new, **f):
    return CS.car_act(j, car, j.k.snapshot().person(who), {"status": new, **f})


def test_status_goes_to_kintone_not_jimmys_own_copy(make):
    j = make(lean=True)
    j.run()
    car = next(c for c in j.k.snapshot().cars if c.status == IN_STOCK)
    j.db.add_job(car_id=car.id, kind="auction_run", from_loc="x", to_loc="y", due="2026-12-17", step_id=None)
    assert "Kintone is updated" in _set(j, "Ben Catanese", car, PENDING)
    assert ("car", car.id, {"status": PENDING}) in _raw(j).writes and _car(j, car.id).status == PENDING
    assert "status" not in j.k.saved("car", car.id)
    assert not [x for x in j.db.jobs(car_id=car.id) if x["kind"] == "auction_run"]
    car = _car(j, car.id)
    # Marc: nobody marks it sold without a sold date and an amount
    assert "missing the sold date and the sold amount. It stays Pending" in _set(j, "Ben Catanese", car, SOLD, how="Retail")
    assert "missing the sold amount." in _set(j, "Ben Catanese", car, SOLD, how="Retail", sold_date="2026-12-14")
    for bad in ("0", "$0.00", "abc", "-500", "nan", "1e5", ""):
        assert "missing the sold amount." in _set(j, "Ben Catanese", car, SOLD, how="Retail", sold_date="2026-12-14", sold_price=bad)
    assert "missing the sold date." in _set(j, "Ben Catanese", car, SOLD, how="Retail", sold_price="9500")
    assert "future" in _set(j, "Ben Catanese", car, SOLD, how="Retail", sold_date="2026-12-30", sold_price="9500")
    assert "how it was sold" in _set(j, "Ben Catanese", car, SOLD, sold_date="2026-12-14", sold_price="9500")
    assert _car(j, car.id).status == PENDING
    assert "now Sold" in _set(j, "Ben Catanese", car, SOLD, how="Retail", sold_date="2026-12-14", sold_price="$9,500", note="Paid cash")
    now = _car(j, car.id)
    assert (now.status, now.sold_date, now.sold_price) == (SOLD, date(2026, 12, 14), 9500.0) and not j.db.jobs(car_id=car.id)
    texts = [t for _, t, _ in carpage.history(j, j.k.snapshot(), now)]
    assert any("Status PENDING → SOLD (Ben Catanese)" in t for t in texts)
    # the sale fell through: Jimmy's own Sold Date goes too
    assert "back in stock" in _set(j, "Ben Catanese", now, IN_STOCK)
    assert (_car(j, car.id).status, _car(j, car.id).sold_date) == (IN_STOCK, None)
    assert _car(j, car.id).sold_price is None


def test_who_can_and_when_kintone_says_no(make):
    j = make(lean=True)
    j.run()
    car = next(c for c in j.k.snapshot().cars if c.status == IN_STOCK)
    assert "Only owners and managers" in _set(j, "Dan Driver", car, PENDING)
    vendor = j.k.snapshot().vendors[0]
    assert "Only owners" in CS.car_act(j, car, vendor, {"status": PENDING})
    assert CS.car_box(j, car, "/car/x", vendor, "code") == ""
    staff = CS.car_box(j, car, "/car/x", j.k.snapshot().person("Dan Driver"), "code")
    assert "<form" not in staff and "Only owners and managers can change it" in staff
    j.cfg.read_only = True
    assert "read-only" in _set(j, "Ben Catanese", car, PENDING)
    j.cfg.read_only = False

    def no(*a, **k):
        raise RuntimeError("SOLD is not one of the choices")
    _raw(j).set_status = no
    assert "Kintone refused it: SOLD is not" in _set(j, "Ben Catanese", car, PENDING)
    assert car.status == IN_STOCK and not CS.history(j)


def test_real_kintone_writes_status_and_the_sold_date_field_titles_reads(make):
    j = make()
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200, json={"revision": "2"})
    j.cfg.kintone_car_app = "7"
    k = RealKintone(j.cfg, httpx.Client(base_url="https://x.example.com", transport=httpx.MockTransport(handler)))
    k.set_status("12", PENDING, None)
    k.purchase_codes = {"sold_on": "Sold_Date_1", "sold_price": "SoldPrice"}
    k.set_status("12", SOLD, date(2026, 12, 21), 12500.0)
    k.set_status("12", IN_STOCK, clear_sale=True)
    assert [s["record"] for s in sent] == [
        {"status": {"value": PENDING}}, {"status": {"value": SOLD}, "Sold_Date_1": {"value": "2026-12-21"},
                                          "SoldPrice": {"value": "12500.00"}},
        {"status": {"value": IN_STOCK}, "Sold_Date_1": {"value": ""}, "SoldPrice": {"value": ""}}]
    assert all(s["app"] == "7" and s["id"] == "12" for s in sent)
    # no field to put the amount in: nothing at all is written
    k.form_types = {"SoldPrice": "CALC"}
    with pytest.raises(Exception, match="Sold Price"):
        k.set_status("12", SOLD, date(2026, 12, 21), 12500.0)
    k.purchase_codes = {"sold_on": "Sold_Date_1"}
    with pytest.raises(Exception, match="Sold Price"):
        k.set_status("12", SOLD, date(2026, 12, 21), 12500.0)
    assert len(sent) == 3


def test_finds_cars_marked_sold_in_kintone_without_a_date(make):
    """Marc's Tiguan, Dec 22: set to SOLD in Kintone itself, so there's no Sold Date to find it by."""
    j = make()
    asked = []
    props = {c: {"type": t, "label": lb} for c, t, lb in (
        ("sold_date", "DATE", "Sold Date"), ("SoldPrice", "NUMBER", "Sold Price"), ("NetSoldFor", "CALC", "Net Sold For"),
        ("status", "DROP_DOWN", "Status"), ("Updated_datetime", "UPDATED_TIME", "Updated datetime"))}

    def rec(i, status):
        return {"$id": {"value": i}, "status": {"value": status}, "vin": {"value": f"VIN{i}"}, "stock_number": {"value": f"S{i}"}}

    def handler(req):
        if req.url.path.endswith("fields.json"):
            return httpx.Response(200, json={"properties": props})
        asked.append(req.url.params["query"])
        return httpx.Response(200, json={"records": [rec("5", "SOLD"), rec("6", "TRADED BACK")]})
    j.cfg.kintone_car_app = "7"
    k = RealKintone(j.cfg, httpx.Client(base_url="https://x.example.com", transport=httpx.MockTransport(handler)))
    assert k._items()["sold_price"] == "SoldPrice" and k._items()["net_sold"] == "NetSoldFor"
    assert [r["vin"] for r in k.sold_undated(date(2026, 12, 22))] == ["VIN5"]
    assert asked[0].startswith('sold_date = "" and status not in ("IN STOCK", "PENDING") and '
                               'Updated_datetime >= "2026-12-22T00:00:00Z"')
    k.form_types.pop("Updated_datetime")
    assert k.sold_undated(date(2026, 12, 22)) == []


def test_sold_in_kintone_with_something_missing_is_due_now(make, clock, monkeypatch):
    j = make()
    clock.set(2026, 12, 28, 10)

    class Raw:
        def sold_records(self, since):
            return [{"car_id": str(i), "vin": f"1HGCM82633A0000{i}", "stock": f"K{i}", "year": "2018", "make": "VW", "model": "Tiguan",
                     "source": "", "sold_date": day, "purchase": {"net_sold": net, "title_status": "YES"}}
                    for i, day, net in ((41, "2026-12-27", "0"), (42, "2026-12-27", "9000"), (43, "2026-12-01", "0"))]

        def sold_undated(self, since):
            assert since == CS.RULE_FROM
            return [{"car_id": "40", "vin": "1HGCM82633A000040", "stock": "020700", "year": "2018", "make": "VW", "model": "Tiguan"}]
    j.kintone_raw = Raw()
    rs = {r["stock"]: r for r in CS.rows(j, j.k.snapshot())[0]}
    assert rs["020700"]["due"] and rs["020700"]["waits"] == ["sold date", "title"]
    assert rs["K41"]["due"] and rs["K41"]["waits"] == ["sold amount"]
    assert rs["K42"]["waits"] == ["money owed"] and not rs["K42"]["due"]
    assert "K43" not in rs  # sold before the rule
    page = CS.render(j, j.k.snapshot(), j.k.snapshot().person("Ben Catanese"))
    assert "Missing sold date" in page and "Missing sold amount" in page
    CS.follow_up(j, j.k.snapshot(), j.k.snapshot().person("Ben Catanese"), ["1HGCM82633A000040"], "Asked Ben for the bill of sale")
    assert not next(r for r in CS.rows(j, j.k.snapshot())[0] if r["stock"] == "020700")["due"]



def test_car_page_has_status_first_then_notes(site):  # noqa: F811
    j, c, who = site
    sign_in(j, c, who["owner"].email)
    car = next(x for x in j.k.snapshot().cars if x.status == IN_STOCK)
    html = c.get(_path(j, car)).text
    main = html[html.index("<h2 id=status>"):]
    assert main.index("Status</h2>") < main.index("Team notes") < main.index("Target run") < main.index("Where it is</h2>")
    assert html.count("Team notes (") == 1 and "Mark it sold" in main
    assert "<dialog id=soldno" in main and "name=sold_date value" not in main  # today is never filled in for them
    r = c.post(_path(j, car) + "/act", data={"action": "car_status", "status": PENDING}, follow_redirects=False)
    assert r.headers["location"].startswith(_path(j, car))
    assert "is now Pending" in c.get(r.headers["location"]).text
    r = c.post(_path(j, car) + "/act", data={"action": "car_status", "status": SOLD, "how": "Retail"}, follow_redirects=False)
    assert "Pending until you get the sold date and amount" in c.get(r.headers["location"]).text  # refused by the server too
    r = c.post(_path(j, car) + "/act", data={"action": "car_status", "status": SOLD, "how": "Retail", "sold_price": "12500",
                                               "sold_date": j.today().isoformat()}, follow_redirects=False)
    assert r.headers["location"].startswith(_path(j, car))  # its page stays (soldcar.py)
    assert "is now Sold" in c.get(r.headers["location"]).text
    page = c.get("/dashboard/pendingsold?show=sold").text
    assert car.stock in page and "Sold retail for $12,500.00" in page
    assert not any("sold_price" in str(e) for e in j.db.events(kinds=["dash_edit"]))  # never the amount in the edit log


def test_older_notes_fold_away_but_open_asks_stay(make):
    from jimmy import teamasks
    j = make()
    snap = j.k.snapshot()
    car, ben = snap.cars[0], snap.person("Ben Catanese")
    teamasks.post(j, snap, ben, car, "@Dan where are the keys")
    for i in range(5):
        teamasks.post(j, snap, ben, car, f"note number {i}")
    html = teamasks.thread_html(j, snap, car, ben, "x", "/car", lambda ts: "")
    fold = html[html.index("<details>"):html.index("</details>")]
    assert "2 older notes" in fold and "note number 0" in fold and "note number 1" in fold
    assert "keys" not in fold and "note number 4" not in fold
    assert html.count("<ul") == html.count("</ul>")


def test_sold_is_not_a_place(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    ben, car = snap.person("Ben Catanese"), snap.cars[0]
    was = car.current_location
    assert "status, not a place" in fixloc.move(j, snap, ben, [car.id], "other", "SOLD ReTail", "on car page")
    from jimmy import search
    assert "status, not a place" in search.edit_car(j, snap, ben, car, {"location_other": "sold retail"})
    assert "status, not a place" in fixloc.text_move(j, snap, ben, f"Move stock {car.stock} to sold")
    assert _car(j, car.id).current_location == was


def test_weekly_follow_up_list(site, clock):  # noqa: F811
    j, c, who = site
    raw = _raw(j)
    pend, sold = [x for x in raw.cars if x.status == IN_STOCK][:2]
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")
    fol = CS.followers(j, snap)
    assert len(fol) == 1
    pend.status = PENDING  # someone changed it in Kintone: due now, nobody has followed up
    _set(j, ben.name, _car(j, sold.id), SOLD, how="Retail", sold_date=j.today().isoformat(), sold_price="9,500")
    snap = j.k.snapshot()
    rs = {r["stock"]: r for r in CS.rows(j, snap)[0]}
    assert rs[pend.stock]["due"] and "payment" in rs[pend.stock]["waits"]
    assert not rs[sold.stock]["due"] and "proof it's paid" in rs[sold.stock]["waits"]
    t = [t for t in todo.tasks_for(j, snap, fol[0]) if t.id == "pendingsold:due"]
    assert len(t) == 1 and pend.stock in t[0].detail and t[0].href == "/dashboard/pendingsold"
    assert "money or a title" in priority.score(j, snap, t[0]).why
    assert not [p.name for p in snap.team if p.name != fol[0].name and CS.tasks(j, snap, p)]
    sign_in(j, c, who["owner"].email)
    r = c.post("/dashboard/pendingsold", data={"action": "followup", "vins": [pend.vin], "note": "Check mailed Friday", "show": "due"})
    assert "Next follow-up" in r.text
    assert "Pending follow-up: Check mailed Friday" in c.get(_path(j, _car(j, pend.id))).text
    assert not next(r for r in CS.rows(j, j.k.snapshot())[0] if r["stock"] == pend.stock)["due"]
    clock.set(2026, 12, 21, 10)
    due = {r["stock"] for r in CS.rows(j, j.k.snapshot())[0] if r["due"]}
    assert {pend.stock, sold.stock} <= due
    # finished by hand needs a reason, and can come back
    assert "say why" in CS.close(j, j.k.snapshot(), ben, CS.rows(j, snap)[0] and sold.vin, "")
    assert "off the list" in CS.close(j, j.k.snapshot(), ben, sold.vin, "Paid, bill of sale in jacket")
    r = next(r for r in CS.rows(j, j.k.snapshot())[0] if r["vin"] == sold.vin)
    assert not r["open"] and r["closed"]["note"].startswith("Paid")
    CS.close(j, j.k.snapshot(), ben, sold.vin, "", reopen=True)
    assert next(r for r in CS.rows(j, j.k.snapshot())[0] if r["vin"] == sold.vin)["open"]
    assert "comes off when" in CS.close(j, j.k.snapshot(), ben, pend.vin, "x")


def test_sold_car_comes_off_when_paid_and_titled(site):  # noqa: F811
    from jimmy import dealjacket, titles
    j, _, _ = site
    raw = _raw(j)
    car = next(x for x in raw.cars if x.status == IN_STOCK)
    _set(j, "Ben Catanese", _car(j, car.id), SOLD, how="Auction", sold_date=j.today().isoformat(), sold_price="9,500")
    csv = f"Stock Number,VIN,Sold Price,Sold Date,Owed\n{car.stock},{car.vin},9000,{j.today():%m/%d/%Y},8700\n".encode()
    dealjacket.import_kintone(j, j.k.snapshot(), "Ben Catanese", "owed.csv", csv)

    def mine():
        return next((r for r in CS.rows(j, j.k.snapshot())[0] if r["vin"] == car.vin), None)
    assert mine()["waits"] == ["money owed", "title"]
    s = dealjacket.sales(j)[0]
    dealjacket.pay_rest(j, s["id"], "Bea", "Check", j.today().isoformat(), "")
    assert mine()["waits"] == ["title"]
    ben = j.k.snapshot().person("Ben Catanese")
    titles.save_cell(j, j.k.snapshot(), ben, {"vin": car.vin, "field": "title_status", "value": "YES", "was": ""})
    assert mine() is None


def test_marked_sold_stays_listed_when_kintone_doesnt_return_it(make):
    """The real Kintone drops sold cars from the open list."""
    j = make(lean=True)
    raw = _raw(j)
    car = next(x for x in raw.cars if x.status == IN_STOCK)
    _set(j, "Ben Catanese", _car(j, car.id), SOLD, how="Retail", sold_date=j.today().isoformat(), sold_price="9,500")
    raw.cars = [x for x in raw.cars if x.id != car.id]
    r = next(r for r in CS.rows(j, j.k.snapshot())[0] if r["vin"] == car.vin)
    assert r["open"] and r["car_id"] == car.id and car.stock in CS.render(j, j.k.snapshot(), None, show="sold")


def test_role_opens_only_this_page_and_takes_over_the_list(site):  # noqa: F811
    j, c, _ = site
    raw = _raw(j)
    p = Person(id="t77", name="Fay Follow", kind="team", mobile="717-555-0277", email="fay@example.com")
    p.tags = {"Pending & Sold": [roles.ALL]}
    raw.team.append(p)
    next(x for x in raw.cars if x.status == IN_STOCK).status = PENDING
    snap = j.k.snapshot()
    assert [x.name for x in CS.followers(j, snap)] == ["Fay Follow"]
    assert CS.tasks(j, snap, snap.person("Fay Follow"))
    sign_in(j, c, "fay@example.com")
    page = c.get("/dashboard/pendingsold").text
    assert "Fay Follow" in page and "Mark it sold" not in page and "/dashboard/costs" not in page
    for path in ("/dashboard", "/dashboard/titles"):
        assert c.get(path, follow_redirects=False).headers["location"] == "/dashboard/pendingsold"


@pytest.mark.parametrize("text,hit", [("SOLD ReTail", True), ("Sale pending", True), ("Solder Bros Auto", False), ("Keystone", False)])
def test_looks_like_status(text, hit):
    assert CS.looks_like_status(text) is hit
