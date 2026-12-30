"""Small recon costs: credit card receipts and other costs entered in Jimmy (Marc, Dec 17)."""
from jimmy import carpage, costs as C, people, todo
from tests.test_dashboard import sign_in, site  # noqa: F401

JPG = b"\xff\xd8\xff\xe0receipt"


def _car(j, stock="4821"):
    return next(c for c in j.k.snapshot().cars if c.stock == stock)


def test_add_needs_type_amount_and_card_receipt(make):
    j = make()
    car = _car(j)
    f = {"kind": "Parts", "paid_by": C.CREDIT_CARD, "paid_to": "AutoZone", "amount": "$84.17", "on": "12/18/2026"}
    assert C.add(j, car, "Joey Parts", {**f, "kind": ""})[0] is None
    assert C.add(j, car, "Joey Parts", {**f, "amount": "lots"})[1].startswith("The amount must be")
    lid, msg = C.add(j, car, "Joey Parts", f)
    assert lid is None and "need the receipt" in msg
    lid, msg = C.add(j, car, "Joey Parts", f, receipt=(JPG, "image/jpeg"))
    assert lid and "Added $84.17 parts (credit card) to 4821" in msg
    x = C.get(j, lid)
    assert x["paid_on"] == "2026-12-18" and x["receipt_key"].startswith("costs/") and x["status"] == "active"
    # paid by vendor bill: no receipt needed, goes in its type's box; credit card goes in Credit Card
    C.add(j, car, "Joey Parts", {"kind": "Detail", "paid_by": C.VENDOR_BILL, "amount": "40"})
    assert C.box_totals(j, car.id) == {"Detail": 40.0, "Credit Card": 84.17}
    assert C.total(j, car.id) == 124.17
    ev = [e for e in j.db.events(car_id=car.id) if e["kind"] == "cost_added"]
    assert len(ev) == 2 and ev[0]["data"]["box"] == "Credit Card"


def test_duplicate_is_flagged_and_void_keeps_the_line(make):
    j = make()
    car = _car(j)
    f = {"kind": "Other", "paid_by": C.CASH, "paid_to": "Car wash", "amount": "15", "on": "2026-12-18"}
    a, _ = C.add(j, car, "Sam Manager", f)
    b, msg = C.add(j, car, "Sam Manager", f)
    assert f"looks like line #{a}" in msg and C.twin(j, b)["id"] == a
    assert "Say why" in C.void(j, b, "Sam Manager", " ")
    assert "Voided line" in C.void(j, b, "Sam Manager", "duplicate")
    assert C.get(j, b)["status"] == "void" and C.twin(j, a) is None
    assert C.total(j, car.id) == 15 and len(C.lines(j, car.id)) == 2
    assert "already voided" in C.void(j, b, "Sam Manager", "again")


def test_who_can_add(make):
    j = make()
    snap = j.k.snapshot()
    dan = snap.person("Dan Driver")
    assert C.can_edit_costs(j, snap.person("Sam Manager")) and not C.can_edit_costs(j, dan)
    assert C.act(j, snap, dan, {"action": "rows"}).startswith("Only Billing, managers and owners")
    people.save(j, dan, snap.person("Ben Catanese"), "", [], "", inspects=["costs"])  # ticked on Settings > People
    assert C.can_edit_costs(j, dan) and "costs" in people.INSPECTS
    people.save(j, dan, snap.person("Ben Catanese"), "", [], "", inspects=[])
    assert not C.can_edit_costs(j, dan)
    dan.role = "Office"  # or a Team tab role
    assert C.can_edit_costs(j, dan)
    assert not C.can_edit_costs(j, next(p for p in snap.vendors))


def test_quick_entry_rows_and_shared_receipt(make):
    j = make()
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    form = {"action": "rows",
            "car_0": "4821", "kind_0": "Parts", "paid_by_0": C.CREDIT_CARD, "amount_0": "30", "paid_to_0": "NAPA",
            "car_1": "4790", "kind_1": "Parts", "paid_by_1": C.CREDIT_CARD, "amount_1": "20", "same_1": "1",
            "car_2": "9999", "kind_2": "Parts", "paid_by_2": C.CASH, "amount_2": "5",
            "car_3": "4800", "kind_3": "Body", "paid_by_3": C.CREDIT_CARD, "amount_3": "12"}
    msg = C.act(j, snap, sam, form, {0: (JPG, "image/jpeg")})
    assert msg.startswith("Saved 3 cost lines.") and 'no car "9999" yet' in msg
    assert "Row 4 (4800) not saved" in msg
    a, b, nm = C.lines(j)
    assert a["receipt_key"] and a["receipt_key"] == b["receipt_key"]
    assert nm["car_id"] == "" and nm["written_car"] == "9999" and C.unmatched(j) == [nm]
    assert C.act(j, snap, sam, {"action": "rows"}).startswith("Fill in at least one row")


def test_month_csv_for_the_card_statement(make):
    j = make()
    car = _car(j)
    C.add(j, car, "Sam Manager", {"kind": "Parts", "paid_by": C.CREDIT_CARD, "amount": "10", "on": "2026-12-18"},
          receipt=(JPG, "image/jpeg"))
    C.add(j, car, "Sam Manager", {"kind": "Detail", "paid_by": C.CASH, "amount": "7", "on": "2026-12-19"})
    text = C.csv_text(j, j.k.snapshot(), "2026-12", C.CREDIT_CARD)
    assert text.count("\n") == 2 and "4821" in text and "Credit Card" in text
    assert C.csv_text(j, j.k.snapshot(), "2026-12").count("\n") == 3


def test_car_page_card_add_and_receipt(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/c.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    j = appmod.jimmy
    car = _car(j)
    path = carpage.path(j.cfg, car)
    me = todo.code(j.cfg, "Sam Manager", j.db)
    page = c.get(f"{path}?me={me}").text
    assert "id=costs" in page and "Add a cost" in page
    assert "Add a cost" not in c.get(path).text  # the Kintone link is view only
    r = c.post(f"{path}/cost", data={"me": me, "action": "add", "kind": "Parts", "paid_by": C.CREDIT_CARD,
                                     "paid_to": "AutoZone", "amount": "84.17"},
               files=[("receipt", ("r.jpg", JPG, "image/jpeg"))], follow_redirects=False)
    assert r.status_code == 303 and "Costs%3A%20Added" in r.headers["location"]
    lid = C.lines(j, car.id)[0]["id"]
    page = c.get(f"{path}?me={me}&msg=Costs:%20Added").text
    assert "AutoZone" in page and "$84.17" in page and "Credit Card" in page
    assert c.get(f"{path}/cost/{lid}?me={me}").status_code == 200
    other = carpage.path(j.cfg, _car(j, "4790"))
    assert c.get(f"{other}/cost/{lid}?me={me}").status_code == 404  # only from its own car's page
    assert c.post(f"{path}/cost", data={"me": "", "action": "add"}).status_code == 403
    # read-only mode: costs are Jimmy's own database, so they still save
    j.cfg.read_only = True
    from jimmy import readonly
    j.db.put(readonly.KEY, "1")
    r = c.post(f"{path}/cost", data={"me": me, "action": "add", "kind": "Detail", "paid_by": C.CASH, "amount": "9"},
               follow_redirects=False)
    assert r.status_code == 303 and len(C.lines(j, car.id)) == 2
    # staff page from the person's own list
    sp = c.get(f"/t/{me}/costs")
    assert sp.status_code == 200 and "Add costs" in sp.text and "4821" in sp.text
    dan = todo.code(j.cfg, "Dan Driver", j.db)
    assert c.get(f"/t/{dan}/costs").status_code == 404
    assert "/costs'><b>Costs</b>" in c.get(f"/t/{me}").text


def test_dashboard_costs_page(site):  # noqa: F811
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/costs")
    assert page.status_code == 200 and "Add costs" in page.text and "Costs from" in page.text
    j.cfg.read_only = True
    r = c.post("/dashboard/costs", data={"action": "rows", "car_0": "4821", "kind_0": "Transport",
                                         "paid_by_0": C.VENDOR_BILL, "amount_0": "85"}, follow_redirects=False)
    assert r.status_code == 303 and "Saved%201%20cost%20line" in r.headers["location"]
    assert "$85.00" in c.get("/dashboard/costs").text
    csv = c.get("/dashboard/costs.csv?month=" + j.today().strftime("%Y-%m"))
    assert csv.status_code == 200 and "4821" in csv.text


def test_find_a_sold_cars_costs_and_void_one(site):  # noqa: F811
    """Marc, Dec 30: a cost on a car sold a week before had fallen off the newest 60 and couldn't be voided anywhere."""
    from datetime import date

    from jimmy.models import SOLD
    j, c, _ = site
    car, other = _car(j), next(x for x in j.k.snapshot().cars if x.stock and x.stock != "4821")
    f = {"kind": "Service", "paid_by": C.VENDOR_BILL, "paid_to": "Sipple", "on": "2026-12-21"}
    keep, _m = C.add(j, car, "Bea", {**f, "amount": "521.25"})
    extra, _m = C.add(j, car, "Bea", {**f, "amount": "2333"})
    for i in range(65):
        C.add(j, other, "Bea", {**f, "amount": str(10 + i)})
    raw = getattr(j.k, "inner", j.k)
    sold = next(x for x in raw.cars if x.id == car.id)
    sold.status, sold.sold_date = SOLD, date(2026, 12, 22)
    sign_in(j, c, "boss@example.com")
    assert "$2,333.00" not in c.get("/dashboard/costs").text
    for key in ("4821", car.vin.lower()):
        page = c.get(f"/dashboard/costs?find={key}").text
        got = page.split("id=find>")[1].split("Add costs</h3>")[0]
        assert "$2,333.00" in got and "$521.25" in got and "$2,854.25" in got and "$10.00" not in got and got.count("Void it") == 2
    r = c.post("/dashboard/costs", data={"action": "void", "id": extra, "why": "duplicate", "find": "4821"}, follow_redirects=False)
    assert r.headers["location"].startswith("/dashboard/costs?find=4821&msg=Voided")
    page = c.get(r.headers["location"]).text
    assert "Voided by" in page and "duplicate" in page
    assert C.get(j, extra)["status"] == "void" and C.get(j, keep)["status"] == "active" and C.total(j, car.id) == 521.25
    assert "No costs in Jimmy" in c.get("/dashboard/costs?find=ZZ9999").text
    assert "<script>" not in c.get("/dashboard/costs?find=<script>").text.split("id=find>")[1].split("Add costs")[0]


def test_forwarded_receipt_becomes_a_cost_once(make):
    j = make()
    from datetime import datetime, timezone

    from sqlalchemy import insert

    from jimmy import bills
    car = _car(j)
    now = datetime(2026, 12, 18, 15, tzinfo=timezone.utc)
    with j.db.engine.begin() as cx:
        did = cx.execute(insert(bills.bill_docs).values(
            ts=now, source="sms", sender="Joey Parts", storage_key="bills/x.jpg", content_type="image/jpeg",
            doc_type="invoice", vendor="AutoZone", status="filed", doc_date="2026-12-18")).inserted_primary_key[0]
        bl = cx.execute(insert(bills.bill_lines).values(
            ts=now, doc_id=did, n=1, amount=33.5, car_id=car.id, doc_type="invoice", status="filed",
            description="bulbs")).inserted_primary_key[0]
    snap = j.k.snapshot()
    assert [x[0]["id"] for x in C.forwarded(j, snap)] == [bl]
    sam = snap.person("Sam Manager")
    msg = C.act(j, snap, sam, {"action": "from_bill", "bill_line": str(bl), "kind": "Parts", "paid_by": C.CREDIT_CARD})
    assert msg.startswith("Added $33.50 parts")
    x = C.lines(j, car.id)[0]
    assert x["paid_to"] == "AutoZone" and x["receipt_key"] == "bills/x.jpg" and x["bill_line_id"] == bl
    assert C.forwarded(j, snap) == []
    assert "already entered" in C.act(j, snap, sam, {"action": "from_bill", "bill_line": str(bl), "kind": "Parts",
                                                    "paid_by": C.CREDIT_CARD})


def test_no_match_list_rechecks_and_can_be_matched_or_marked_not_ours(make):
    j = make()
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    f = {"kind": "Parts", "paid_by": C.VENDOR_BILL, "paid_to": "NAPA", "amount": "50"}
    a, msg = C.add(j, None, "Sam Manager", {**f, "car": "5001"})
    assert a and "No match yet" in msg
    b, _ = C.add(j, None, "Sam Manager", {**f, "car": "48211", "amount": "20"})  # a typo
    c, _ = C.add(j, None, "Sam Manager", {**f, "car": "7777", "amount": "99"})
    assert C.add(j, None, "Sam Manager", {**f, "car": " "})[0] is None
    html = C.render_body(j, snap, "/p", "", "/r", lambda car: "/car", "/csv")
    assert "No match yet (3, $169.00)" in html and "Not ours" in html
    # the car shows up in Kintone: the hourly run files it
    car = next(x for x in j.k.cars if x.stock == "4821")
    car.stock = "5001"
    assert C.recheck(j, j.k.snapshot()) == 1 and C.get(j, a)["car_id"] == car.id
    assert any(e["kind"] == "cost_matched" for e in j.db.events(car_id=car.id))
    # a typo, filed by hand
    assert "either" in C.act(j, snap, sam, {"action": "match", "id": str(b), "car": "0000"})
    assert C.act(j, j.k.snapshot(), sam, {"action": "match", "id": str(b), "car": "4790"}).startswith("Filed $20.00")
    # billed for a car that isn't ours
    C.act(j, snap, sam, {"action": "void", "id": str(c), "why": "Not ours"})
    html = C.render_body(j, j.k.snapshot(), "/p", "", "/r", lambda car: "/car", "/csv")
    assert "id=nomatch" not in html and "no match, voided" in html and C.unmatched(j) == []
    assert "7777 (no match)" in C.csv_text(j, snap, j.today().strftime("%Y-%m"))


def test_type_ahead_lists(make):
    j = make()
    snap = j.k.snapshot()
    C.add(j, next(c for c in snap.cars if c.stock == "4821"), "Sam Manager",
          {"kind": "Other", "paid_by": C.CASH, "paid_to": "Prestige Car Wash", "amount": "15"})
    names = C.payees(j, snap)
    assert names[0] in {v.name for v in snap.vendors} and "Prestige Car Wash" in names
    html = C.render_body(j, snap, "/p", "", "/r", lambda car: "/car", "/csv")
    assert "<datalist id=cstcars>" in html and "value='4821'" in html and "list=cstpay" in html


def test_billing_team_can_do_all_of_costs_in_read_only_mode(tmp_path, monkeypatch):
    """Marc, Dec 17: Billing enters costs from Fri Dec 18 while Jimmy stays read-only until Monday's Go live."""
    import importlib
    from datetime import datetime, timezone

    from sqlalchemy import insert

    from jimmy import bills, readonly
    from jimmy.models import Person
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/ro.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app, base_url="https://testserver")
    j = appmod.jimmy
    k = j.k
    while hasattr(k, "inner") or hasattr(k, "k"):
        k = getattr(k, "inner", None) or getattr(k, "k")
    k.team.append(Person(id="xbev", name="Bev Billing", kind="team", mobile="+17175550241", email="bev@example.com",
                         role="Billing", tags={"Billing": ["All"]}))
    j.cfg.read_only = True
    j.db.put(readonly.KEY, "1")
    car = _car(j)
    path = carpage.path(j.cfg, car)
    me = todo.code(j.cfg, "Bev Billing", j.db)
    assert C.can_edit_costs(j, j.k.snapshot().person("Bev Billing"))
    # car page from her own list: add with a receipt, then void
    r = c.post(f"{path}/cost", data={"me": me, "action": "add", "kind": "Parts", "paid_by": C.CREDIT_CARD,
                                     "paid_to": "AutoZone", "amount": "64.63"},
               files=[("receipt", ("r.jpg", JPG, "image/jpeg"))], follow_redirects=False)
    assert r.status_code == 303 and "Added" in r.headers["location"], r.text[:300]
    # Costs page from her own list: rows (one with no match), match, Not ours, CSV
    r = c.post(f"/t/{me}/costs", data={"action": "rows", "car_0": "4790", "kind_0": "Detail", "paid_by_0": C.CASH,
                                       "amount_0": "25", "car_1": "5150", "kind_1": "Body", "paid_by_1": C.VENDOR_BILL,
                                       "amount_1": "300", "car_2": "6000", "kind_2": "Body",
                                       "paid_by_2": C.VENDOR_BILL, "amount_2": "80"}, follow_redirects=False)
    assert r.status_code == 303 and "Saved%203" in r.headers["location"]
    um = {x["written_car"]: x["id"] for x in C.unmatched(j)}
    assert c.post(f"/t/{me}/costs", data={"action": "match", "id": str(um["5150"]), "car": "4800"},
                  follow_redirects=False).status_code == 303
    assert c.post(f"/t/{me}/costs", data={"action": "void", "id": str(um["6000"]), "why": "Not ours"},
                  follow_redirects=False).status_code == 303
    assert C.unmatched(j) == [] and c.get(f"/t/{me}/costs.csv").status_code == 200
    # a receipt forwarded to Jimmy, added as a cost
    now = datetime(2026, 12, 18, 15, tzinfo=timezone.utc)
    with j.db.engine.begin() as cx:
        did = cx.execute(insert(bills.bill_docs).values(
            ts=now, source="sms", sender="Bev Billing", storage_key="bills/x.jpg", content_type="image/jpeg",
            doc_type="invoice", vendor="NAPA", status="filed", doc_date="2026-12-18")).inserted_primary_key[0]
        bl = cx.execute(insert(bills.bill_lines).values(
            ts=now, doc_id=did, n=1, amount=12.0, car_id=car.id, doc_type="invoice", status="filed")).inserted_primary_key[0]
    assert c.post(f"/t/{me}/costs", data={"action": "from_bill", "bill_line": str(bl), "kind": "Parts",
                                          "paid_by": C.CREDIT_CARD}, follow_redirects=False).status_code == 303
    assert any(x["bill_line_id"] == bl for x in C.lines(j))
    # the dashboard: Costs page and the car page's Add a cost, signed in as Billing
    from jimmy import dashboard
    c.cookies.set(dashboard.COOKIE, dashboard.cookie_for(j, "bev@example.com"))
    r = c.post("/dashboard/costs", data={"action": "rows", "car_0": "4821", "kind_0": "Transport",
                                         "paid_by_0": C.VENDOR_BILL, "amount_0": "85"}, follow_redirects=False)
    assert r.status_code == 303 and "Saved%201" in r.headers["location"], r.text[:300]
    dpath = "/dashboard" + path
    r = c.post(f"{dpath}/cost", data={"action": "add", "kind": "Other", "paid_by": C.CASH, "amount": "9"},
               follow_redirects=False)
    assert r.status_code == 303 and "Added" in r.headers["location"], r.text[:300]
    lid = max(x["id"] for x in C.lines(j, car.id))
    r = c.post(f"{dpath}/cost", data={"action": "void", "id": str(lid), "why": "typo"}, follow_redirects=False)
    assert r.status_code == 303 and C.get(j, lid)["status"] == "void"
    # nothing was blocked, nothing written to Kintone
    assert not [e for e in j.db.events() if e["kind"] == "edit_blocked"]
    assert len([x for x in C.lines(j) if x["status"] == "active"]) == 5
