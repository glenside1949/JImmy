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
    assert "Sales with money due" not in c.get("/dashboard/dealjacket").text
    _loaded(j)
    assert "payments" not in S.uploaded_today(j)
    c.post("/dashboard/statements/upload", files=[("file", ("Payment_History.xlsx", HIST, P.XLSX))])  # either box takes it
    assert "payments" in S.uploaded_today(j)
    _up(j, "undone.csv", (HEAD + _sale(BOUGHT, fee="", arb="Buyer withdrew")).encode())
    page = c.get("/dashboard/dealjacket").text
    # one tile: the November sale is fully paid, and the undone sale isn't a car sold or money due
    assert "Sales with money due (1)" in page and "Sale 12/18/2026" in page and "Sale 11/13/2026" not in page
    assert "<b>$41,400.00</b><small>due on 2 cars" in page and "3 cars sold" in page and "Not sale money" in page
    one = c.get("/dashboard/dealjacket?sale=2026-12-18").text
    assert "Due from 3 cars" in one and "Paid (1)" in one and "Not paid yet (2)" in one and "Show all sales" in one
    assert OLD[-6:] not in one and FLOOR[-6:] in one
    assert "Paid to us (Manheim)" in P.car_rows(j, CASH, [_by(j)[CASH]["id"]])
    assert "when we bought it" in P.car_rows(j, BOUGHT, [])
