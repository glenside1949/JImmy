"""Payments from Manheim's Payment History and NextGear's Disbursement Detail on every car (Marc, Dec 22)."""
import io
from datetime import datetime

from jimmy import dealjacket as D, paymatch as P, statements as S
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_dealjacket import RHEAD, _r
from tests.test_statements import HEAD, _xlsx

CASH, OLD, FLOOR, STILL, STOCK, BOUGHT = ("1FTMF1EF0DFD16746", "1GCZGTCF3F1281377", "1C4RJHAGXPC519774",
                                          "1C6RRFBG1MN586797", "MAJ6S3KL5LC350472", "1FTFX1E87MFB70255")


def _sale(vin, when="2026/12/18 02:44:56 PM", price="14300.0", fee="295.0", bal="0.0", status="PAID", title="Validated", arb=""):
    return (f"{vin},2013,Ford,F-150,STX,Black,Black,63009,mi,{when},8,48,Simulcast,Manheim Pennsylvania,,,1190 LANCASTER "
            f"RD,,MANHEIM,PA,17545,{title},Passed,{arb},GLENSIDE AUTO SALES COMPANY INC,SOME DEALER INC,PAT BUYER,"
            f"{price},{fee},{bal},37.5,37.5,{bal},{status},\n")


def _book(rows):
    import openpyxl
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _hist(*lines):
    """(payment #, type, invoice, invoice date, vin, charge, credit)"""
    head = ["Payment Date", "Account #", "Account Name", "Payment #", "Type of Payment", "Invoice #", "Invoice Date",
            "Location", "VIN", "Year", "Make", "Model", "Trim", "Charges", "Credits", "Title Status", None]
    return _book([["Payment History"], head] + [
        [datetime(2026, 12, 22), "5048500", "GLENSIDE", n, t, inv, d, "MANHEIM PENNSYLVANIA", vin, "2013", "Ford", "F-150",
         "STX", ch, cr, "Validated", None] for n, t, inv, d, vin, ch, cr in lines])


def _disb(*lines):
    """(name, vin, amount, voided)"""
    head = ["Dlr #", "Dealer Name", "Stock\n#", "VIN", "Vehicle Description", "1st Disb.\n(5 to 6pm)", "2nd Disb.\n(8 to 9pm)",
            "Other\nDisbursements", "Check  #", "Profile", "Pd Date", None, "Voided", "Ticket #", "Lot #"]
    return _book([["Disbursement Detail Report"], [], head] + [
        [None, n, None, v, None, a, 0.0, 0.0, None, "BRYN MAWR TRUST", datetime(2026, 12, 21, 17, 13), None, x, None, None]
        for n, v, a, x in lines] + [["", "Grand Totals", "", "", "", 1.0, 0, 0, "", "", "", None, "", "", ""]])


def _up(j, name, blob):
    return D.upload(j, j.k.snapshot(), "Bev Billing", name, blob)


def _by(j):
    return {s["vin"]: s for s in D.sales(j)}


HIST = _hist(("10549", "Check Received", "111137822", datetime(2026, 12, 21), None, 570.0, None),
             ("RCT-1", "Floor plan", "111157431", datetime(2026, 12, 21), BOUGHT, 20670.0, None),
             ("19900936", "Deposit - ACH", "3921046", datetime(2026, 12, 21), CASH, None, -200.0),
             ("19900936", "Deposit - ACH", "111119080", datetime(2026, 12, 18), CASH, None, -14005.0),
             ("19900936", "Deposit - ACH", "109914238", datetime(2026, 11, 13), OLD, None, -14740.0),
             ("19900936", "Deposit - ACH", "109000000", datetime(2026, 10, 2), STOCK, None, -5000.0))


def _loaded(j):
    _up(j, "Sales.csv", (HEAD + _sale(CASH) + _sale(OLD, "2026/11/13 02:00:00 PM", "15100.0", "310.0", "-14740.0", "UNPAID", "Absent")
                         + _sale(FLOOR, price="24000.0", fee="") + _sale(STILL, price="17400.0", fee="")).encode())


def test_payment_history_lands_on_each_sale(make):
    j = make()
    _loaded(j)
    assert _by(j)[OLD]["expected"] == 14740.0  # Manheim's own balance: price, fee and a $50 inspection
    msg = _up(j, "Payment_History.xlsx", HIST)
    assert "6 lines. 2 matched to a sale, 2 deal jackets now at $0, 1 other credits" in msg and "1 need a car" in msg, msg
    by = _by(j)
    assert by[CASH]["status"] == "closed" and by[CASH]["received"] == 14005.0  # the $200 isn't the sale's money
    assert by[OLD]["status"] == "closed"  # title held up since November
    assert [p["vin"] for p in D.unmatched(j)] == [STOCK]
    assert P.last_payment(j) == "2026-12-22"
    # an overlapping export, and the remittance report (before Manheim's deductions): nothing counted twice
    msg = _up(j, "again.xlsx", _hist(("19900936", "Deposit - ACH", "111119080", datetime(2026, 12, 18), CASH, None, -14005.0)))
    assert "0 matched to a sale, 1 already counted" in msg, msg
    msg = _up(j, "remit.csv", (RHEAD + _r(CASH, "12/18/26", "$14,300.00", "$295.00", "$14,042.50", ar="($37.50)", pay="$14,005.00",
                                          pnum="19900936", inv="111119080", date="12/22/26")).encode())
    assert "1 already counted" in msg and _by(j)[CASH]["received"] == 14042.5, msg


def test_remittance_first_then_history(make):
    j = make()
    _loaded(j)
    _up(j, "remit.csv", (RHEAD + _r(CASH, "12/18/26", "$14,300.00", "$295.00", "$14,005.00", ar="($37.50)", pay="$13,967.50",
                                    pnum="19900936", inv="111119080")).encode())
    _up(j, "h.xlsx", _hist(("19900936", "Deposit - ACH", "111119080", datetime(2026, 12, 18), CASH, None, -13967.5)))
    assert _by(j)[CASH]["received"] == 14005.0


def test_floored_cars_settle_through_nextgear(make):
    j = make()
    _loaded(j)
    _up(j, "before.xlsx", _xlsx([(FLOOR, "519774", 20060.0, "At Auction"), (STILL, "586797", 15335.0, "At Auction")],
                                run="12/17/2026 03:19 PM"))
    D.sync_manheim(j, j.k.snapshot())
    assert _by(j)[FLOOR]["status"] == "open"  # that report is from before the sale
    _up(j, "after.xlsx", _xlsx([(STILL, "586797", 15335.0, "At Auction")], run="12/21/2026 08:41 AM"))
    D.sync_manheim(j, j.k.snapshot())
    by = _by(j)
    assert by[FLOOR]["status"] == "closed" and by[FLOOR]["payments"][0]["kind"] == "NextGear"
    assert by[STILL]["status"] == "open"
    got = P.lineup(j, "2026-12-18")
    t = got["totals"]
    assert t["due"] == round(t["to_us"] + t["to_ng"] + t["kintone"] + t["owed"], 2)
    why = {r["vin"]: r["why"] for r in got["rows"]}
    assert why == {CASH: "Manheim says paid to us: upload the payment report", FLOOR: "",
                   STILL: "Manheim says paid, still on NextGear"}
    # a person says no: voided stays voided
    D.void_payment(j, by[FLOOR]["payments"][0]["id"], "Bev Billing")
    D.sync_manheim(j, j.k.snapshot())
    assert _by(j)[FLOOR]["status"] == "open"


def test_real_payment_replaces_worked_out_one(make):
    j = make()
    _loaded(j)
    _up(j, "after.xlsx", _xlsx([(STILL, "586797", 15335.0, "At Auction")], run="12/21/2026 08:41 AM"))
    D.sync_manheim(j, j.k.snapshot())
    _up(j, "h.xlsx", _hist(("RCT-2", "Floor plan", "111119999", datetime(2026, 12, 18), FLOOR, None, -23640.0)))
    s = _by(j)[FLOOR]
    assert s["received"] == 23640.0 and [p["status"] for p in s["payments"]].count("active") == 1


def test_disbursement_detail_is_not_sale_money(make):
    j = make()
    _loaded(j)
    blob = _disb(("[Paid from Unapplied Funds]", None, 73384.57, " "), ("SOME AUCTION", BOUGHT, 9000.0, " "),
                 ("SOME AUCTION", BOUGHT, 100.0, "Y"))
    msg = _up(j, "Disbursement Detail.xlsx", blob)
    assert "$73,384.57 of unapplied funds sent to our bank" in msg and "1 floor plan advances" in msg, msg
    assert all(s["received"] == 0 for s in D.sales(j)) and D.unmatched(j) == []
    assert "already uploaded" in _up(j, "Disbursement Detail.xlsx", blob)


def test_pages_and_daily_upload(site):
    j, c, roles = site
    sign_in(j, c, roles["manager"].email)
    assert c.get("/dashboard/dealjacket?sale=2026-12-18").status_code == 404
    c.cookies.clear()
    sign_in(j, c, roles["owner"].email)
    assert "Sales still open" not in c.get("/dashboard/dealjacket").text
    _loaded(j)
    assert "payments" not in S.uploaded_today(j)
    c.post("/dashboard/statements/upload", files=[("file", ("Payment_History.xlsx", HIST, P.XLSX))])  # either box takes it
    assert "payments" in S.uploaded_today(j)
    _up(j, "undone.csv", (HEAD + _sale(BOUGHT, fee="", arb="Buyer withdrew")).encode())
    page = c.get("/dashboard/dealjacket").text
    # one tile: the November sale is fully paid, and the undone sale isn't a car sold or money due
    assert "Sales still open (1)" in page and "Sale 12/18/2026" in page and "Sale 11/13/2026" not in page
    assert "<b>$0.00</b><small>owed by Manheim" in page and "$41,400.00 paid to NextGear, to confirm (2 cars)" in page and "3 cars sold" in page and "Not sale money" in page
    one = c.get("/dashboard/dealjacket?sale=2026-12-18").text
    assert "Due from 3 cars" in one and "Paid (1)" in one and "Still open (2)" in one and "Show all sales" in one
    assert OLD[-6:] not in one and FLOOR[-6:] in one
    assert "Paid to us (Manheim)" in P.car_rows(j, CASH, [_by(j)[CASH]["id"]])
    assert "when we bought it" in P.car_rows(j, BOUGHT, [])


# ---- payments waiting for a car (Marc, Dec 29: "We have 45 payments from Manheim not matched to a car") ------------
A, B, C, E, F, G, H = (f"1FTMF1EF0DFD1000{n}" for n in range(1, 8))
MAR, NOV = "2026/03/13 02:00:00 PM", "2026/11/13 02:00:00 PM"


def _dep(n, inv, vin, amt, day=datetime(2026, 3, 13)):
    return (str(n), "Deposit - ACH", str(inv), day, vin, None, -amt)


def test_a_year_of_sales_clears_waiting_payments_and_adds_no_money_due(make):
    from jimmy import titles
    j = make()
    _up(j, "h.xlsx", _hist(_dep(1, 901, A, 14005.0), _dep(2, 902, B, 13955.0), _dep(3, 903, C, 200.0), _dep(4, 904, E, 9000.0),
                           _dep(5, 905, G, 14005.0)))
    assert len(D.unmatched(j)) == 4  # $200 can't be what a car sold for: other money
    n_titles = len(titles.rows(j, j.k.snapshot())[0])
    msg = S.upload(j, j.k.snapshot(), "Bev Billing", "year.csv", (
        HEAD + _sale(A, MAR) + _sale(B, MAR) + _sale(C, MAR) + _sale(E, MAR) + _sale(F, MAR) + _sale(H, MAR, fee="")
        + _sale(OLD, NOV, "15100.0", "310.0", "-14740.0", "UNPAID", "Absent")).encode())
    assert "1 sold cars added" in msg and "4 older sales Manheim already paid aren't on it" in msg, msg
    assert "2 waiting payments sorted, 2 still need a car" in msg, msg
    by = _by(j)
    assert set(by) == {A, B, OLD}  # the two the money pays in full, and the one Manheim still owes
    assert by[A]["status"] == by[B]["status"] == "closed" and by[A]["owed"] == by[B]["owed"] == 0  # B: a $50 charge kept
    assert by[OLD]["status"] == "open" and [t["day"] for t in P.open_sales(j)] == ["2026-11-13"]
    left = D.unmatched(j)
    assert {p["vin"] for p in left} == {E, G}  # $9,000 isn't what E sold for; G's sale isn't in any file
    assert len(titles.rows(j, j.k.snapshot())[0]) == n_titles + 1  # only the unpaid one is a title to chase
    # by hand: Match finds the older sale by VIN
    pid = next(p["id"] for p in left if p["vin"] == E)
    assert "Matched" in D.match_line(j, j.k.snapshot(), pid, "Bev Billing", E) and _by(j)[E]["owed"] == 5005.0
    # nothing moves when it runs again
    was = len(D.sales(j))
    D.sync_manheim(j, j.k.snapshot())
    assert len(D.sales(j)) == was and len(D.unmatched(j)) == 1


def test_sales_first_then_the_payments(make):
    j = make()
    S.upload(j, j.k.snapshot(), "Bev Billing", "year.csv", (HEAD + _sale(A, MAR) + _sale(B, MAR)).encode())
    assert D.sales(j) == [] and P.open_sales(j) == []
    msg = _up(j, "h.xlsx", _hist(_dep(1, 901, A, 14005.0), _dep(5, 905, G, 14005.0)))
    assert "1 matched to a sale, 1 deal jackets now at $0, 1 need a car" in msg, msg
    assert set(_by(j)) == {A}


def test_retry_never_counts_money_twice(make):
    j = make()
    _up(j, "h.xlsx", _hist(_dep(1, 901, A, 14005.0)))
    k = "Stock Number,VIN,Sold Date,Sold Price,Owed\nZ1," + A + ",03/13/2026,14300,0\n"
    _up(j, "k.csv", k.encode())  # Kintone: paid before Jimmy
    D.sync_manheim(j, j.k.snapshot())
    assert len(D.unmatched(j)) == 1 and _by(j)[A]["owed"] == 0  # the same money may be counted already: a person looks


def test_recent_paid_sale_is_still_followed(make, clock):
    clock.set(2026, 12, 22, 10)
    j = make()
    S.upload(j, j.k.snapshot(), "Bev Billing", "s.csv", (HEAD + _sale(CASH)).encode())
    assert _by(j)[CASH]["status"] == "open"  # Manheim says paid; the payment report hasn't shown it yet
    clock.set(2027, 2, 1, 10)  # much later it's still there: what counts is how old it was when the file came in
    D.sync_manheim(j, j.k.snapshot())
    assert _by(j)[CASH]["status"] == "open"


def _other(j):
    from sqlalchemy import select
    with j.db.engine.begin() as c:
        return {(p.vin, p.amount): p.note for p in c.execute(select(D.dj_payments).where(D.dj_payments.c.status == "arb"))}


def test_one_car_paid_in_parts_and_a_line_that_isnt_its_price(make):
    """Marc's list, Dec 29: a Yukon paid in three lines; a Sierra paid in full by one, with another line beside it."""
    j = make()
    _up(j, "h.xlsx", _hist(_dep(1, 901, A, 5000.0), _dep(2, 901, A, 300.0), _dep(3, 901, A, 8705.0),
                           _dep(4, 902, B, 6500.0), _dep(5, 902, B, 13955.0)))
    S.upload(j, j.k.snapshot(), "Bev Billing", "s.csv", (HEAD + _sale(A, MAR) + _sale(B, MAR)).encode())
    by = _by(j)
    assert by[A]["received"] == 14005.0 and by[B]["received"] == 13955.0 and D.unmatched(j) == []
    assert _other(j) == {(B, 6500.0): P.NOT_SALE}


def test_parts_that_come_days_apart_on_a_listed_sale(make):
    j = make()
    _loaded(j)
    _up(j, "h1.xlsx", _hist(_dep(1, 901, CASH, 5000.0, datetime(2026, 12, 18))))
    assert _by(j)[CASH]["received"] == 0  # alone it doesn't look like the car's price
    _up(j, "h2.xlsx", _hist(_dep(2, 901, CASH, 9005.0, datetime(2026, 12, 18))))
    assert _by(j)[CASH]["owed"] == 0 and _by(j)[CASH]["status"] == "closed" and _other(j) == {}


def test_a_car_that_came_back_never_looks_sold_and_paid(make):
    from jimmy import salearb
    j = make()
    _up(j, "h.xlsx", _hist(*(_dep(n, 900 + n, v, 14005.0) for n, v in enumerate((A, B, C), 1))))
    salearb.put(j, C, {"outcome": salearb.WITHDREW, "sale_on": "2026-03-13"}, "Jimmy")
    S.upload(j, j.k.snapshot(), "Bev Billing", "s.csv", (
        HEAD + _sale(A, MAR, arb="Buyer withdrew") + _sale(B, MAR, arb="In progress") + _sale(C, MAR)).encode())
    assert D.sales(j) == []
    assert [p["vin"] for p in D.unmatched(j)] == [B]  # still in arbitration: waits
    assert _other(j) == {(A, 14005.0): P.UNDONE_SALE, (C, 14005.0): P.UNDONE_SALE}


def test_refunds_with_no_car_and_not_sale_money(make):
    j = make()
    ref = "INV109375935REFNO10419DATE30OCT2"
    _up(j, "h.xlsx", _hist(("7", "Deposit - ACH", "Receipt - 10419", None, ref, None, -95.0),
                           ("7", "Check Received", "", None, ref, None, -95.0), _dep(1, 901, A, 30735.0)))
    (p,) = D.unmatched(j)
    assert p["vin"] == A and _other(j) == {(ref, 95.0): P.NO_CAR}
    assert "Not sale money" in D.match_line(j, j.k.snapshot(), p["id"], "Bev Billing", "not sale money")
    D.sync_manheim(j, j.k.snapshot())
    assert D.unmatched(j) == [] and (A, 30735.0) in _other(j)


def test_what_is_left_is_grouped_and_cleared_together(site, clock):
    clock.set(2026, 3, 30, 10)
    j, client, roles = site
    away = lambda n, vin: ("Debit " + str(n), "Debit Applied", f"39{n}", datetime(2026, 3, 13), vin, None, -9000.0)  # noqa: E731
    rows = _book([["Payment History"], ["Payment Date", "Account #", "Account Name", "Payment #", "Type of Payment", "Invoice #",
                  "Invoice Date", "Location", "VIN", "Year", "Make", "Model", "Trim", "Charges", "Credits", "Title Status", None]] + [
        [datetime(2026, 3, 20), "5048500", "G", n, t, i, d, loc, v, "2013", "Ford", "F-150", "STX", c, cr, "", None]
        for (n, t, i, d, v, c, cr), loc in ((away(1, A), "MANHEIM MARYLAND"), (away(2, B), "MANHEIM PHILADELPHIA"),
                                            (_dep(3, 903, C, 14005.0), "MANHEIM PENNSYLVANIA"))])
    _up(j, "h.xlsx", rows)
    got = {g["key"]: g for g in P.groups(j, D.unmatched(j))}
    assert {k: len(g["lines"]) for k, g in got.items()} == {"load": 1, "away": 2}
    assert "from 3/6/2026 to today" in got["load"]["help"] and got["away"]["bulk"] and not got["load"]["bulk"]
    S.upload(j, j.k.snapshot(), "Bev Billing", "s.csv", (HEAD + _sale(E, MAR)).encode())  # that day's file, without C
    assert {g["key"] for g in P.groups(j, D.unmatched(j))} == {"none", "away"}
    sign_in(j, client, roles["owner"].email)
    html = client.get("/dashboard/dealjacket").text
    assert "Keep all 2 as Not sale money" in html
    ids = ",".join(str(p["id"]) for p in got["away"]["lines"])
    client.post("/dashboard/dealjacket/lines", data={"ids": ids})
    assert [p["vin"] for p in D.unmatched(j)] == [C]
    client.post(f"/dashboard/dealjacket/line/{ids.split(',')[0]}", data={"which": "put back"})
    assert {p["vin"] for p in D.unmatched(j)} == {A, C}


# ---- sales older than Manheim's export goes back, from Kintone (Marc, Dec 30) ------------------------
class _Kin:
    """Kintone's sold cars: (vin, sold date, net sold for, sold price)."""

    def __init__(self, *cars, down=False):
        self.cars, self.down, self.since = cars, down, []

    def sold_records(self, since):
        self.since.append(since)
        if self.down:
            raise RuntimeError("Kintone 503")
        return [{"car_id": str(100 + i), "stock": f"K{i}", "vin": vin, "year": "2013", "make": "Ford", "model": "F-150", "source": "ADESA",
                 "buyer": "Ben", "sold_date": day, "purchase": {"net_sold": net, "sold_price": price, "purchase_kind": "CASH"}}
                for i, (vin, day, net, price) in enumerate(self.cars) if day >= since.isoformat()]


OCT = datetime(2026, 10, 9)


def test_older_sales_come_from_kintone(make, clock):
    from jimmy import salearb, titles
    clock.set(2026, 12, 30, 10)
    j = make()
    salearb.put(j, F, {"outcome": salearb.WITHDREW, "sale_on": "2026-10-09"}, "Jimmy")
    j.kintone_raw = _Kin((A, "2026-10-09", "14005", "14300"), (B, "2026-10-09", "14005", "14300"), (C, "2026-10-09", "12000", "12300"),
                         (E, "2026-11-13", "14005", "14300"), (F, "2026-10-09", "14005", "14300"), (H, "2026-10-09", "", "14300"))
    _up(j, "h.xlsx", _hist(_dep(1, 901, A, 14005.0, OCT), _dep(2, 902, B, 9000.0, OCT), _dep(3, 902, B, 4955.0, OCT),  # B: in two parts, $50 kept
                           _dep(4, 904, C, 14005.0, OCT), _dep(5, 905, E, 14005.0, OCT), _dep(6, 906, F, 14005.0, OCT),
                           _dep(7, 907, G, 14005.0, OCT), _dep(8, 908, H, 14005.0, OCT)))
    by = _by(j)
    assert set(by) == {A, B} and {(s["status"], s["owed"], s["origin"]) for s in by.values()} == {("closed", 0, "sold")}
    assert (by[A]["stock"], by[A]["sold_date"], by[A]["sold_price"], by[A]["expected"]) == ("K0", "2026-10-09", 14300.0, 14005.0)
    assert by[B]["received"] == 13955.0 and P.open_sales(j) == []
    assert _other(j) == {(F, 14005.0): P.UNDONE_SALE}
    got = {g["key"]: g for g in P.groups(j, D.unmatched(j))}
    assert {k: {p["vin"] for p in g["lines"]} for k, g in got.items()} == {"price": {C, H}, "old": {E, G}}  # E sold on another day
    assert next(p for p in got["old"]["lines"] if p["vin"] == E)["kintone"] == "Kintone: K3 sold 11/13/2026, $14,005.00 after fees"
    # nothing moves the second time
    D.sync_manheim(j, j.k.snapshot())
    assert len(D.sales(j)) == 2 and len(D.unmatched(j)) == 4
    # by hand, with the stock number
    pid = next(p["id"] for p in D.unmatched(j) if p["vin"] == H)
    assert "Matched to K5" in D.match_line(j, j.k.snapshot(), pid, "Bev Billing", "K5") and _by(j)[H]["owed"] == 295.0
    assert "No sold car matches" in D.match_line(j, j.k.snapshot(), next(p["id"] for p in D.unmatched(j) if p["vin"] == G), "Bev", G)
    assert titles.rows(j, j.k.snapshot())[1] == ""


def test_manheims_file_later_ties_to_the_kintone_sale(make, clock):
    clock.set(2026, 12, 30, 10)
    j = make()
    j.kintone_raw = _Kin((A, "2026-12-04", "14005", "14300"))
    _up(j, "h.xlsx", _hist(_dep(1, 901, A, 14005.0, datetime(2026, 12, 4))))
    S.upload(j, j.k.snapshot(), "Bev Billing", "s.csv", (HEAD + _sale(A, "2026/12/04 02:44:56 PM")).encode())
    (s,) = D.sales(j)
    assert s["status"] == "closed" and s["manheim_ts"] and s["received"] == 14005.0 and D.unmatched(j) == []


def test_a_car_back_in_stock_or_kintone_down_waits(make, clock):
    clock.set(2026, 12, 30, 10)
    j = make()
    _up(j, "h.xlsx", _hist(_dep(1, 901, A, 14005.0, OCT)))
    j.kintone_raw = _Kin((A, "2026-10-09", "14005", "14300"))
    snap = j.k.snapshot()
    snap.cars[0].vin, snap.cars[0].status = A, "IN STOCK"  # bought back since
    D.sync_manheim(j, snap)
    assert D.sales(j) == [] and [g["key"] for g in P.groups(j, D.unmatched(j))] == ["back"]
    j.kintone_raw = _Kin(down=True)
    D.sync_manheim(j, j.k.snapshot())
    (g,) = P.groups(j, D.unmatched(j))
    assert g["key"] == "old" and "couldn't be read" in g["help"]


def test_a_returned_car_sold_again_later(make, clock):
    """Kintone keeps only the newest sale: the first one's payment is money for a sale that was undone."""
    from jimmy import salearb
    clock.set(2026, 12, 30, 10)
    j = make()
    salearb.put(j, A, {"outcome": salearb.WITHDREW, "sale_on": "2026-10-09"}, "Jimmy")
    j.kintone_raw = _Kin((A, "2026-11-13", "13000", "13300"))
    _up(j, "h.xlsx", _hist(_dep(1, 901, A, 14005.0, OCT), _dep(2, 902, A, 13000.0, datetime(2026, 11, 13))))
    (s,) = D.sales(j)
    assert s["sold_date"] == "2026-11-13" and s["received"] == 13000.0
    (g,) = P.groups(j, D.unmatched(j))
    assert g["key"] == "undone" and g["bulk"]


def test_cars_from_kintones_owed_list_clear_too(make, clock):
    """Marc, Dec 30: "This is not correct". Five floored cars from the Dec 21 Owed list stayed due after NextGear was paid."""
    clock.set(2026, 12, 21, 16)
    j = make()
    _up(j, "k.csv", ("Stock Number,VIN,Sold Date,Net Sold For,Owed\nF1," + FLOOR + ",12/18/2026,23600,23600\nS1," + STILL
                     + ",12/18/2026,17030,17030\nA1," + A + ",12/18/2026,25200,25200\nB1," + B + ",12/18/2026,9000,9000\nC1," + CASH
                     + ",12/18/2026,14005,14005\n").encode())
    S.upload(j, j.k.snapshot(), "Bev Billing", "s.csv", (HEAD + _sale(FLOOR, price="24000.0", fee="") + _sale(STILL, price="17400.0", fee="")
             + _sale(CASH, bal="-14005.0", status="UNPAID", title="Absent")).encode())
    _up(j, "ng1.xlsx", _xlsx([(STILL, "586797", 15335.0, "At Auction")], run="12/21/2026 08:41 AM"))
    D.sync_manheim(j, j.k.snapshot())
    assert _by(j)[FLOOR]["status"] == "open"  # Kintone said owed after that report ran
    why = {r["vin"]: r["why"] for r in P.lineup(j, "2026-12-18")["rows"]}
    assert "run after 12/21/2026" in why[FLOOR]
    clock.set(2026, 12, 30, 21)
    _up(j, "ng2.xlsx", _xlsx([(STILL, "586797", 15335.0, "At Auction")], run="12/30/2026 08:41 AM"))
    k = _Kin((A, "2026-12-18", "25200", "25600"), (B, "2026-12-18", "9000", "9270"), (CASH, "2026-12-18", "14005", "14300"))
    got = k.sold_records

    def paid(since):
        rows = got(since)
        rows[0]["purchase"].update(etf_check="20000", floor_payoff="5200")
        rows[1]["purchase"].update(etf_check="8000")
        rows[2]["purchase"].update(etf_check="14005")
        return rows
    k.sold_records = paid
    j.kintone_raw = k
    D.sync_manheim(j, j.k.snapshot())
    by = _by(j)
    assert {v: by[v]["status"] for v in (FLOOR, STILL, A, B, CASH)} == {
        FLOOR: "closed", STILL: "open", A: "closed", B: "open", CASH: "open"}  # CASH: Manheim says it hasn't paid
    assert by[FLOOR]["payments"][-1]["kind"] == "NextGear" and by[A]["payments"][-1]["reference"] == P.KPAID
    # the real payment replaces Kintone's word, counted once
    _up(j, "h.xlsx", _hist(_dep(1, 901, A, 25200.0, datetime(2026, 12, 18))))
    assert _by(j)[A]["received"] == 25200.0 and _by(j)[A]["owed"] == 0
    # voided by a person: it stays off
    pid = next(p["id"] for p in _by(j)[FLOOR]["payments"] if p["reference"] == P.SETTLED)
    D.void_payment(j, pid, "Bev Billing")
    D.sync_manheim(j, j.k.snapshot())
    assert _by(j)[FLOOR]["status"] == "open"


def test_what_manheim_owes_is_only_what_it_hasnt_paid(site, clock):
    """Marc, Dec 30: "when I go to Manheim online it shows they only owe us $225,000"."""
    clock.set(2026, 12, 30, 21)
    j, c, roles = site
    D18 = "2026/12/18 02:00:00 PM"
    _up(j, "k.csv", ("Stock Number,VIN,Sold Date,Net Sold For,Owed\nX1," + G + ",10/23/2026,3960,3960\n").encode())
    S.upload(j, j.k.snapshot(), "Bev Billing", "s.csv", (
        HEAD + _sale(A, D18, bal="-14005.0", status="UNPAID", title="Absent") + _sale(B, D18, price="24000.0", fee="")
        + _sale(C, D18) + _sale(E, "2026/12/29 02:00:00 PM", bal="-14005.0", status="UNPAID", title="Absent")).encode())
    D.sync_manheim(j, j.k.snapshot())
    g = P.split(j, D.sales(j))
    assert {k: (x["n"], x["amount"]) for k, x in g.items()} == {"owes": (2, 28010.0), "ng": (1, 24000.0), "us": (1, 14005.0), "file": (1, 3960.0)}
    sign_in(j, c, roles["owner"].email)
    page = c.get("/dashboard/dealjacket").text
    assert "Manheim still owes us<b>$28,010.00</b><small>2 cars, from the Sales file of 12/30/2026" in page
    assert "Of that, sold over 7 days ago<b>$14,005.00</b><small>1 car" in page
    assert "$3,960.00 not on Manheim&#x27;s file (1 car)" in page and "Open (5)" in page
