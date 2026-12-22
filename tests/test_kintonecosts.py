"""Kintone Vehicle Costing boxes brought into Jimmy for active cars (Marc, Dec 21)."""
from jimmy import costs as C, kintonecosts as K
from tests.test_dashboard import sign_in, site  # noqa: F401


def _fake(j):
    k = j.k
    while not hasattr(k, "cars"):
        k = k.inner if hasattr(k, "inner") else k.k
    return k


def _boxes(j, stock, **vals):
    car = next(c for c in _fake(j).cars if c.stock == stock)
    car.details = {**(car.details or {}), **vals}
    return car


def test_import_once_update_and_void(make):
    j = make()
    _boxes(j, "4821", TRANSPORT="225", PARTS="1,180.50", Credit_Card="64.10", DETAIL="", body_style="Sedan",
           Undone_Sale_Charges="300")
    _boxes(j, "4800", SERVICE="410")
    snap = j.k.snapshot()
    codes, _ = K.field_codes(j, snap)
    assert codes["Transport"] == "TRANSPORT" and codes["Credit Card"] == "Credit_Card"
    assert codes["Body"] == "" and "Undone_Sale_Charges" not in codes.values()
    msg = K.run(j, snap, "Marc")
    assert "4 Kintone box amount(s), $1,879.60, on 2 car(s)" in msg
    car = next(c for c in snap.cars if c.stock == "4821")
    assert C.box_totals(j, car.id) == {"Transport": 225.0, "Parts": 1180.5, "Credit Card": 64.1}
    x = next(x for x in C.lines(j, car.id) if x["kind"] == "Parts")
    assert x["paid_on"] == "2026-12-17" and x["source"] == "Kintone" and x["paid_to"] == K.PAID_TO
    # pressing again adds nothing
    assert K.run(j, j.k.snapshot(), "Marc").startswith("Nothing new: all 4")
    assert len(C.lines(j, car.id)) == 3
    # Kintone changed one box and emptied another
    _boxes(j, "4821", TRANSPORT="250", PARTS="")
    msg = K.run(j, j.k.snapshot(), "Marc")
    assert "1 updated" in msg and "voided 1" in msg
    assert C.box_totals(j, car.id) == {"Transport": 250.0, "Credit Card": 64.1}
    assert len([x for x in C.lines(j, car.id) if x["status"] == "void"]) == 2


def test_only_active_cars_and_field_pick(make):
    j = make()
    car = _boxes(j, "4821", OTHER="40", misc_cost="15")
    car.status = "SOLD"
    snap = j.k.snapshot()
    assert K.plan(j, snap) == []
    car.status = "PENDING"
    snap = j.k.snapshot()
    assert [x["amount"] for r in K.plan(j, snap) for x in r["boxes"]] == [40.0]
    assert K.pick(j, snap, {"f_Other": "misc_cost"}) == "Saved 1 field pick(s)."
    assert [x["amount"] for r in K.plan(j, j.k.snapshot()) for x in r["boxes"]] == [15.0]
    K.pick(j, snap, {"f_Other": K.NONE})
    assert K.plan(j, j.k.snapshot()) == []


def test_page_owner_only(site):  # noqa: F811
    j, c, _ = site
    _boxes(j, "4821", TRANSPORT="225")
    sign_in(j, c, "boss@example.com")
    r = c.get("/dashboard/costs")
    assert "Bring over Kintone costs" in r.text
    r = c.get("/dashboard/costs/kintone")
    assert r.status_code == 200 and "Import 1 box amount(s), $225" in r.text
    r = c.post("/dashboard/costs/kintone")
    assert "Brought over 1" in r.text and "Everything is already in Jimmy" in r.text


def test_vendor_fills_paid_to(make):
    j = make()
    _boxes(j, "4821", TRANSPORT="225", Transport_Vendor="Montgomery Transport", BODY="900", Body_Shop="Rob Newton")
    snap = j.k.snapshot()
    assert K.vendor_codes(j, snap)["Transport"] == "Transport_Vendor"
    assert K.vendor_codes(j, snap)["Body"] == "Body_Shop" and K.vendor_codes(j, snap)["Parts"] == ""
    K.run(j, snap, "Marc")
    car = next(c for c in snap.cars if c.stock == "4821")
    got = {x["kind"]: x["paid_to"] for x in C.lines(j, car.id)}
    assert got == {"Transport": "Montgomery Transport", "Body": "Rob Newton"}
    _boxes(j, "4821", Transport_Vendor="Dan Driver")  # vendor changed in Kintone, same money
    assert K.run(j, j.k.snapshot(), "Marc") == "Updated the vendor on 1 line(s) to match Kintone."
    x = next(x for x in C.lines(j, car.id) if x["kind"] == "Transport")
    assert x["paid_to"] == "Dan Driver" and x["status"] == "active" and len(C.lines(j, car.id)) == 2
    assert K.pick(j, snap, {"v_Transport": K.NONE}) == "Saved 1 field pick(s)."
    assert K.vendor_codes(j, j.k.snapshot())["Transport"] == ""


def test_voided_line_stays_voided_and_card_statement_skips_kintone(make):
    """Marc, Dec 21: a Kintone line someone voids doesn't come back on Import (unless Kintone's amount changes),
    and the Kintone Credit Card box totals aren't counted when matching the card statement."""
    j = make()
    _boxes(j, "4821", PARTS="300", Credit_Card="64.10")
    K.run(j, j.k.snapshot(), "Marc")
    car = next(c for c in j.k.snapshot().cars if c.stock == "4821")
    parts = next(x for x in C.lines(j, car.id) if x["kind"] == "Parts")
    C.void(j, parts["id"], "Bea", "In Joey's parts bill already")
    assert K.run(j, j.k.snapshot(), "Marc").startswith("Nothing new")
    assert C.box_totals(j, car.id) == {"Credit Card": 64.1}
    _boxes(j, "4821", PARTS="350")  # Kintone's amount changed: the new amount comes in
    assert "Brought over 1" in K.run(j, j.k.snapshot(), "Marc")
    assert C.box_totals(j, car.id) == {"Parts": 350.0, "Credit Card": 64.1}
    assert C.month_lines(j, "2026-12", C.CREDIT_CARD) == []
    assert "64.10" not in C.csv_text(j, j.k.snapshot(), "2026-12", C.CREDIT_CARD)
    assert "64.10" in C.csv_text(j, j.k.snapshot(), "2026-12")


def test_auto_hourly_and_car_page_never_voids(make):
    j = make()
    _boxes(j, "4821", BODY="900", Body_Vendor="J&I", PDR="250", PDR_Vendor="Indentations")
    _boxes(j, "4800", TRANSPORT="125")
    snap = j.k.snapshot()
    car = next(c for c in snap.cars if c.stock == "4821")
    assert K.auto(j, snap, car).startswith("Brought over 2")  # car page: that car only
    assert C.box_totals(j, car.id) == {"Body": 900.0, "PDR": 250.0}
    assert {x["paid_to"] for x in C.lines(j, car.id)} == {"J&I", "Indentations"}
    assert K.auto(j, snap, car) == ""  # nothing new: quiet
    assert K.auto(j, snap).startswith("Brought over 1")  # hourly: the rest
    _boxes(j, "4821", PDR="")  # Kintone box emptied: automatic runs leave the line alone
    assert K.auto(j, j.k.snapshot()) == "" and C.box_totals(j, car.id)["PDR"] == 250.0
    j.db.put(K.AUTO_KEY, "0")
    _boxes(j, "4800", PARTS="60")
    assert K.auto(j, j.k.snapshot()) == ""


def test_numeric_tolerates_a_stray_note(make):
    j = make()
    _boxes(j, "4821", BODY="900")
    _boxes(j, "4800", BODY="see bill")
    for s, v in (("4810", "100"), ("4830", "50"), ("4790", "75")):
        _boxes(j, s, BODY=v)
    assert K.field_codes(j, j.k.snapshot())[0]["Body"] == "BODY"


def test_check_one_car(site):  # noqa: F811
    j, c, _ = site
    _boxes(j, "4821", BODY="900", Body_Vendor="J&I", Recon_Misc="310")
    sign_in(j, c, "boss@example.com")
    r = c.get("/dashboard/costs/kintone?stock=4821")
    assert "Check one car" in r.text and "J&amp;I" in r.text and "Recon_Misc" in r.text and "in stock or pending" in r.text
    assert "no car with that stock" in c.get("/dashboard/costs/kintone?stock=99999").text
