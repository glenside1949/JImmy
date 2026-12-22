"""Purchase and floor plan card: price, Cash or Floorplan, dates, principal, int & fees, buyer's order, title
(Marc, Dec 21). Owners and Billing only."""
import importlib
from datetime import date

from sqlalchemy import insert

from jimmy import carmoney as M, carpage, purchase, statements, todo
from jimmy.models import Person

JPG = b"\xff\xd8\xff\xe0title"
PDF = b"%PDF-1.4 buyers order"


def _car(j, stock="4821"):
    return next(c for c in j.k.snapshot().cars if c.stock == stock)


def _bev(j):
    k = j.k
    while hasattr(k, "inner") or hasattr(k, "k"):
        k = getattr(k, "inner", None) or getattr(k, "k")
    k.team.append(Person(id="xbev", name="Bev Billing", kind="team", mobile="+17175550241", email="bev@example.com",
                         role="Billing", tags={"Billing": ["All"]}))
    return j.k.snapshot().person("Bev Billing")


def _ng(j, car, **kw):
    with j.db.engine.begin() as c:
        c.execute(insert(statements.ng_units).values(
            file_id=1, report_run="2026-12-18", current=True, vin=car.vin, stock=car.stock, car_id=car.id,
            principal=kw.get("principal", 14250.0), interest=kw.get("interest", 31.5), fee=kw.get("fee", 95.0),
            flooring_date=kw.get("flooring_date", "2026-12-02")))


def test_where_each_value_comes_from(make):
    j = make()
    car = _car(j)
    car.purchase_price = 15100.0
    car.purchase = {**(car.purchase or {}), "date_we_paid": "2026-12-03"}
    v = M.values(j, car)
    assert v["purchase_price"] == (15100.0, "Kintone")
    assert v["date_paid"] == (date(2026, 12, 3), "Kintone")
    assert v["purchase_type"] == (M.CASH, "worked out: paid, never floored")
    assert v["principal"][0] is None
    _ng(j, car)
    v = M.values(j, car)
    assert v["purchase_type"][0] == M.FLOOR and "NextGear report 2026-12-18" in v["purchase_type"][1]
    assert v["principal"] == (14250.0, "NextGear report 2026-12-18")
    assert v["int_fees"][0] == 126.5 and v["date_floored"][0] == date(2026, 12, 2)
    # a Kintone floored date beats NextGear's; a Kintone "Cash or floorplan" field beats working it out
    car.purchase["floored_date"] = "2026-12-01"
    car.purchase["purchase_kind"] = "Cash"
    v = M.values(j, car)
    assert v["date_floored"] == (date(2026, 12, 1), "Kintone") and v["purchase_type"] == (M.CASH, "Kintone")
    # typed in Jimmy wins; clearing goes back
    assert M.save(j, car, "Bev Billing", {"purchase_type": "floor plan", "principal": "$14,000", "date_paid": ""}) \
        == "Saved Purchase type, Principal."
    v = M.values(j, car)
    assert v["purchase_type"][0] == M.FLOOR and v["principal"][0] == 14000.0
    assert v["principal"][1].startswith("typed in Jimmy by Bev Billing")
    assert M.save(j, car, "Bev Billing", {"principal": "14000"}) == "Nothing changed."
    assert M.save(j, car, "Bev Billing", {"principal": ""}) == "Saved Principal (cleared)."
    assert M.values(j, car)["principal"] == (14250.0, "NextGear report 2026-12-18")
    assert M.save(j, car, "Bev Billing", {"principal": "lots", "purchase_type": "trade"}).startswith("Not saved")
    ev = [e for e in j.db.events(car_id=car.id) if e["kind"] == "purchase_money_saved"]
    assert ev[0]["data"]["fields"] == ["purchase_type", "principal"]


def test_who_sees_it(make):
    j = make()
    snap = j.k.snapshot()
    bev = _bev(j)
    assert M.can_see(j, bev) and M.can_see(j, snap.person("Ben Catanese"))
    assert not M.can_see(j, snap.person("Sam Manager")) and not M.can_see(j, snap.person("Dan Driver"))
    assert not M.can_see(j, None) and not M.can_see(j, next(p for p in snap.vendors))
    assert M.act(j, _car(j), snap.person("Sam Manager"), {"action": "save"}).startswith("Only Owners and Billing")


def test_paperwork_add_and_remove(make):
    j = make()
    car = _car(j)
    assert M.add_doc(j, car, "Bev", "title", JPG, "image/jpeg", "t.jpg") == "Added the title."
    assert "already on" in M.add_doc(j, car, "Bev", "title", JPG, "image/jpeg")
    assert M.add_doc(j, car, "Bev", "buyers_order", PDF, "application/pdf", "bo.pdf").startswith("Added")
    assert M.add_doc(j, car, "Bev", "title", b"x", "text/plain") == "Only photos and PDFs."
    t = M.docs(j, car.id, "title")[0]
    assert "Say why" in M.remove_doc(j, car, "Bev", t["id"], " ")
    assert "kept in the history" in M.remove_doc(j, car, "Bev", t["id"], "wrong car")
    assert M.docs(j, car.id, "title") == [] and len(M.docs(j, car.id, all_=True)) == 2


def test_kintone_finds_the_new_fields():
    fields = {"date_we_paid": "DATE", "floored_date": "DATE", "Buyers_Order": "FILE", "Title": "FILE",
              "Title_Status": "DROP_DOWN", "Int_Fees": "NUMBER", "Payment_Type": "DROP_DOWN"}
    labels = {"Buyers_Order": "Buyer's Order", "Int_Fees": "Int & Fees", "Title_Status": "Title Status"}
    got = purchase.find_codes(fields, labels)
    assert got["date_we_paid"] == "date_we_paid" and got["floored_date"] == "floored_date"
    assert got["buyers_order"] == "Buyers_Order" and got["title_copy"] == "Title"
    assert got["int_fees"] == "Int_Fees" and got["purchase_kind"] == "Payment_Type"
    assert M.kind_of("Floor Plan") == M.FLOOR and M.kind_of("NextGear") == M.FLOOR and M.kind_of("CASH") == M.CASH
    assert M.kind_of("Auction") == ""


def test_car_page_card_routes_and_read_only(tmp_path, monkeypatch):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/m.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient

    from jimmy import readonly
    c = TestClient(appmod.app, base_url="https://testserver")
    j = appmod.jimmy
    _bev(j)
    j.cfg.read_only = True  # Billing works while Jimmy is read-only: Jimmy's own database
    j.db.put(readonly.KEY, "1")
    car = _car(j)
    path = carpage.path(j.cfg, car)
    me = todo.code(j.cfg, "Bev Billing", j.db)
    sam = todo.code(j.cfg, "Sam Manager", j.db)
    page = c.get(f"{path}?me={me}").text
    assert "id=money" in page and "Purchase and floor plan" in page and "Fix or fill in" in page
    assert "id=money" not in c.get(f"{path}?me={sam}").text and "id=money" not in c.get(path).text
    r = c.post(f"{path}/money", data={"me": me, "action": "save", "purchase_price": "15,100", "purchase_type": "Cash",
                                      "date_paid": "2026-12-03"}, follow_redirects=False)
    assert r.status_code == 303 and "Saved" in r.headers["location"] and r.headers["location"].endswith("#money")
    r = c.post(f"{path}/money", data={"me": me, "action": "upload", "kind": "buyers_order"},
               files=[("file", ("bo.pdf", PDF, "application/pdf"))], follow_redirects=False)
    assert r.status_code == 303 and "Added" in r.headers["location"], r.text[:300]
    page = c.get(f"{path}?me={me}").text
    assert "$15,100.00" in page and "cash car" in page and "bo.pdf" in page
    did = M.docs(j, car.id)[0]["id"]
    assert c.get(f"{path}/money/doc/{did}?me={me}").content == PDF
    assert c.get(f"{path}/money/doc/{did}?me={sam}").status_code == 404
    assert c.get(f"{path}/money/doc/{did}").status_code == 404
    other = carpage.path(j.cfg, _car(j, "4790"))
    assert c.get(f"{other}/money/doc/{did}?me={me}").status_code == 404
    assert c.post(f"{path}/money", data={"me": sam, "action": "save", "principal": "1"}).status_code == 403
    # the history says what changed, never the amounts; managers' page has no money in it
    hist = c.get(f"{path}?me={sam}").text
    assert "Purchase and floor plan: Purchase price, Purchase type, Date we paid updated (Bev Billing)" in hist
    assert "Buyer&#x27;s order (invoice) uploaded (Bev Billing)" in hist and "15,100" not in hist
    # Kintone file fields with money paperwork stay with Owners and Billing
    assert c.get(f"{path}/kfile/title_copy/0?me={sam}").status_code == 403


def test_dashboard_owner(make):
    from tests.test_dashboard import sign_in
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from jimmy import dashboard
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.cfg.owner_emails = ["boss@example.com"]
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    sign_in(j, c, "boss@example.com")
    car = _car(j)
    url = "/dashboard" + carpage.path(j.cfg, car)
    assert "id=money" in c.get(url).text
    r = c.post(f"{url}/money", data={"action": "upload", "kind": "title"},
               files=[("file", ("t.jpg", JPG, "image/jpeg"))], follow_redirects=False)
    assert r.status_code == 303 and "Added%20the%20title" in r.headers["location"]
    did = M.docs(j, car.id, "title")[0]["id"]
    assert c.get(f"{url}/money/doc/{did}").status_code == 200


def test_four_digit_years_typed_with_slashes_are_read_whole():
    """12/03/2026 used to be read as 12/3/2020 (Dec 21)."""
    from datetime import date

    from jimmy.carmoney import _day
    assert _day("12/03/2026") == date(2026, 12, 3) and _day("12/3/26") == date(2026, 12, 3)
