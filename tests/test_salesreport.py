"""The Manheim post-auction Sales report, every column, on the car (Marc, Dec 22)."""
from jimmy import askjimmy, carpage, dealjacket as D, salearb, salesreport as R, statements as S
from jimmy.models import SOLD, Person
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_dealjacket import KHEAD, RHEAD, _k, _r
from tests.test_statements import HEAD, _csv, _row


def _car(j):
    return next(c for c in j.k.snapshot().cars if c.vin and c.stock and c.status != SOLD)


def _up(j, name, *rows):
    return S.upload(j, j.k.snapshot(), "Marc Rubino", name, _csv(*rows))


def test_every_column_of_the_report_is_kept():
    heads = [h.strip().lower() for h in HEAD.strip().split(",")]
    assert sorted(heads) == sorted(h.lower() for _c, h, _k2 in R.FIELDS) and len(heads) == 35
    full = ("1FTEW1E50KFA99999,2019,Ford,F-150,XLT,White,Black,50000,mi,2026/12/18 02:05:58 PM,8,5,Simulcast,Manheim "
            "Pennsylvania,Lot 4,717.665.3571,1190 Lancaster Rd,Gate 2,Manheim,PA,17545-9746,Absent,Failed,Buyer withdrew,"
            "GLENSIDE,DRIVETIME,JO REYES,11000.0,345.0,1.0,2.0,3.0,4.0,PAID,2026/12/19\n")
    [r] = R.parse(_csv(full))
    assert all(r[c] not in (None, "") for c, _h, _k2 in R.FIELDS)
    assert r["sale_ts"] == "2026-12-18 14:05:58" and r["odometer"] == 50000 and r["pickup_zip"] == "17545-9746"
    assert r["pickup_address2"] == "Gate 2" and r["sell_fee"] == 345.0


def test_sold_returned_and_sold_again(make):
    j = make()
    car = _car(j)
    _up(j, "a.csv", _row(car.vin, when="2026/12/18 02:00:00 PM", status="UNPAID"))
    assert [r["status"] for r in R.rows(j, car.vin)] == ["Sold"]
    _up(j, "b.csv", _row(car.vin, when="2026/12/18 02:00:00 PM", arb="In progress"))
    assert [r["status"] for r in R.rows(j, car.vin)] == ["Sold, in arbitration"]
    _up(j, "c.csv", _row(car.vin, when="2026/12/18 02:00:00 PM", arb="Buyer withdrew"),
        _row(car.vin, when="2026/12/29 01:00:00 PM", price="9100.0"))
    rs = R.rows(j, car.vin)
    assert [(r["sale_ts"][:10], r["status"], r["sale_price"]) for r in rs] == [
        ("2026-12-29", "Resold", 9100.0), ("2026-12-18", "Undone", 10000.0)]
    _up(j, "d.csv", _row("1FTEW1E50KFA99999"), f"{car.vin}" + "," * 30 + "50.0,50.0,50.0,,\n")
    assert [r["status"] for r in R.rows(j, car.vin)] == ["Resold", "Undone", "Charge only"]


def test_sales_arb_claim_marks_its_sale_undone(make):
    j = make()
    car = _car(j)
    _up(j, "a.csv", _row(car.vin, when="2026/12/18 02:00:00 PM"), _row(car.vin, when="2026/12/29 01:00:00 PM"))
    salearb.put(j, car.vin, {"sale_on": "2026-12-19", "outcome": salearb.WITHDREW, "reason_type": "Mechanical"}, "Jimmy")
    new, old = R.rows(j, car.vin)
    assert (new["status"], old["status"]) == ("Resold", "Undone")
    assert new["claim"] is None and old["claim"]["reason_type"] == "Mechanical"


def test_files_from_before_are_read_once(make):
    j = make()
    car = _car(j)
    _up(j, "a.csv", _row(car.vin, status="UNPAID"))
    _up(j, "b.csv", _row(car.vin, status="PAID"))
    with j.db.engine.begin() as c:
        c.execute(R.manheim_report.delete())
    j.db.put(R.KEY_BACKFILL, "")
    S.recheck(j, j.k.snapshot())
    [r] = R.rows(j, car.vin)
    assert r["invoice_status"] == "PAID" and r["exterior_color"] == "White"
    assert R.backfill(j) == 0


def test_closed_section_owners_and_billing_only(site):
    j, c, roles = site
    car = _car(j)
    _up(j, "a.csv", _row(car.vin, when="2026/12/18 02:00:00 PM", arb="Buyer withdrew"),
        _row(car.vin, when="2026/12/29 01:00:00 PM"))
    bev = Person(id="xbev", name="Bev Billing", kind="team", mobile="+17175550241", email="bev@example.com",
                 role="Billing", tags={"Billing": ["All"]})
    assert "Exterior color" in R.section(j, car.vin, bev)
    assert R.section(j, car.vin, roles["manager"]) == "" and R.section(j, car.vin, None) == ""
    sign_in(j, c, roles["manager"].email)
    assert "id=salesreport" not in c.get("/dashboard" + carpage.path(j.cfg, car)).text
    c.cookies.clear()
    sign_in(j, c, roles["owner"].email)
    page = c.get("/dashboard" + carpage.path(j.cfg, car)).text
    assert "<details id=salesreport class='card sr'>" in page  # closed, and the last thing on the page
    assert page.index("id=salesreport") > page.index("id=history")
    assert "2 sales, latest Tue 12/29/2026: Resold" in page and "1190 LANCASTER RD" in page
    # the car's deal jacket has it too: that page stays after the car leaves Kintone's open list
    D.sync_manheim(j, j.k.snapshot())
    sid = next(s["id"] for s in D.sales(j) if s["vin"] == car.vin)
    assert "id=salesreport" in c.get(f"/dashboard/dealjacket/{sid}").text


def test_owner_only_in_ask_jimmy():
    assert "manheim_report" in askjimmy.tables_for(True) and "manheim_report" not in askjimmy.tables_for(False)


# ---- Deal Jacket Closing: the undone sale and the resale never mix -----------------------------------
def test_resale_a_week_later_is_its_own_deal_jacket(make):
    """Kintone's list has the first sale; one Manheim file then shows it undone and the car sold again."""
    j = make()
    snap, car = j.k.snapshot(), _car(j)
    D.upload(j, snap, "Marc", "k.csv", (KHEAD + _k(car.stock, car.vin, "10000", "12/18/2026", "9700")).encode())
    D.upload(j, snap, "Marc", "m.csv", _csv(_row(car.vin, when="2026/12/18 02:00:00 PM", arb="Buyer withdrew"),
                                            _row(car.vin, when="2026/12/25 01:00:00 PM", price="9100.0", other="100.0")))
    got = {s["sold_date"]: (s["status"], s["owed"]) for s in D.sales(j)}
    assert got == {"2026-12-18": ("undone", 0.0), "2026-12-25": ("open", 9000.0)}


def test_kintone_list_with_the_resale_only(make):
    """Kintone already shows the resale: the undone sale on the Manheim file must not take it off the list, and a Kintone
    row for the resale is not mistaken for the undone sale."""
    j = make()
    snap, car = j.k.snapshot(), _car(j)
    man = _csv(_row(car.vin, when="2026/12/18 02:00:00 PM", arb="Buyer withdrew"),
               _row(car.vin, when="2026/12/25 01:00:00 PM", price="9100.0"))
    D.upload(j, snap, "Marc", "k.csv", (KHEAD + _k(car.stock, car.vin, "9100", "12/25/2026", "8800")).encode())
    D.upload(j, snap, "Marc", "m.csv", man)
    assert [(s["sold_date"], s["status"], s["owed"]) for s in D.sales(j)] == [("2026-12-25", "open", 8800.0)]

    j2 = make()
    snap = j2.k.snapshot()
    D.upload(j2, snap, "Marc", "m0.csv", _csv(_row(car.vin, when="2026/12/18 02:00:00 PM")))
    D.upload(j2, snap, "Marc", "m1.csv", _csv(_row(car.vin, when="2026/12/18 02:00:00 PM", arb="Buyer withdrew")))
    D.upload(j2, snap, "Marc", "k.csv", (KHEAD + _k(car.stock, car.vin, "9100", "12/25/2026", "8800")).encode())
    assert sorted((s["sold_date"], s["status"]) for s in D.sales(j2)) == [("2026-12-18", "undone"), ("2026-12-25", "open")]


def test_money_for_the_undone_sale_never_counts_on_the_resale(make):
    j = make()
    snap, car = j.k.snapshot(), _car(j)
    D.upload(j, snap, "Marc", "m.csv", _csv(_row(car.vin, when="2026/12/25 01:00:00 PM", price="9100.0", other="100.0")))
    D.upload(j, snap, "Marc", "r.csv", (RHEAD + _r(car.vin, "12/18/26", "$10,000.00", "$300.00", "$9,700.00",
                                                   arb="BUYER WITHDREW", date="12/22/26")).encode())
    [s] = D.sales(j)
    assert s["received"] == 0 and s["owed"] == 9000.0
    D.upload(j, snap, "Marc", "r2.csv", (RHEAD + _r(car.vin, "12/25/26", "$9,100.00", "$100.00", "$9,000.00",
                                                    pnum="2", inv="2", date="12/29/26")).encode())
    [s] = D.sales(j)
    assert s["received"] == 9000.0 and s["status"] == "closed"
