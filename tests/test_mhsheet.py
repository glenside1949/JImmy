"""Office > Manheim payments: every payment and charge by day, searchable (Marc, Dec 26)."""
import csv
import io
from datetime import datetime

import pytest

from jimmy import dealjacket as D, mhsheet as M, paymatch as P
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_paymatch import BOUGHT, CASH, HIST, OLD, _book

HEAD = ["Payment Date", "Account #", "Account Name", "Payment #", "Type of Payment", "Invoice #", "Invoice Date", "Location",
        "VIN", "Year", "Make", "Model", "Trim", "Charges", "Credits", "Title Status"]


def _file(*lines):
    """CSV. (day, payment #, type, invoice, vin, charge, credit)"""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Payment History"])
    w.writerow(HEAD)
    for day, n, t, inv, vin, ch, cr in lines:
        car = ["2013", "Ford", "F-150", "STX"] if vin else [""] * 4
        w.writerow([day, "5048500", "GLENSIDE", n, t, inv, day if inv else "", "MANHEIM PENNSYLVANIA", vin, *car, ch, cr, "Validated" if vin else ""])
    return out.getvalue().encode()


CHECK = ("12/21/2026", "10549", "Check Received", "", "", "95.00", "")
MON = [("12/21/2026", "10549", "Check Received", "111137822", "", "570.00", ""), CHECK, CHECK]
TUE = [("12/22/2026", "19900936", "Deposit - ACH", "111119080", CASH, "", "-14,005.00"),
       ("12/22/2026", "RCT-1", "Floor plan", "111157431", BOUGHT, "20,670.00", "")]
WED = [("12/23/2026", "19900999", "Deposit - ACH", "109914238", OLD, "", "-14,740.00"),
       ("12/23/2026", "19900999", "Deposit - ACH", "109914238", OLD, "", "250.00")]


def _up(j, *files):
    return M.upload(j, j.k.snapshot(), "Bev Billing", [(f"Payment_History ({i}).csv", b) for i, b in enumerate(files)])


def _keys(j):
    return sorted(M._same(r) for r in M.rows(j))


@pytest.mark.parametrize("order", [(0, 1, 2, 3), (3, 2, 1, 0), (1, 2, 0)])
def test_overlapping_files_in_any_order_count_once_and_equal_charges_stay(make, order):
    want = sorted(M._same(M._rec(x)) for x in P.parse_history(_file(*MON, *TUE, *WED)))
    assert len(want) == 7  # the two equal $95 charges are both there
    files = [_file(*MON, *TUE), _file(*TUE, *WED), _file(*MON), _file(*MON, *TUE, *WED)]
    j = make()
    assert _up(j, *(files[i] for i in order)) == f"{len(order)} files loaded, 7 new lines."
    assert _keys(j) == want
    assert _up(j, files[0]) == "1 already loaded, nothing counted twice."
    assert _keys(j) == want


def test_a_refused_file_says_so(make):
    j = make()
    other = _file(*MON).replace(b"5048500", b"1234567")
    msg = _up(j, other, _file(*TUE))
    assert msg.startswith("1 file loaded, 2 new lines. 1 not loaded. ") and "5048500" in msg
    assert len(M.rows(j)) == 2


def test_excel_and_csv_of_the_same_days_are_the_same_lines(make):
    j = make()
    rows = [[datetime.strptime(d, "%m/%d/%Y"), "5048500", "GLENSIDE", n, t, float(inv) if inv else "", None, "MANHEIM PENNSYLVANIA", vin, 2013, "Ford",
             "F-150", "STX", float(ch.replace(",", "")) if ch else None, float(cr.replace(",", "")) if cr else None, "Validated"]
            for d, n, t, inv, vin, ch, cr in [*MON, *TUE]]
    _up(j, _book([["Payment History"], HEAD, *rows]))
    assert _up(j, _file(*MON, *TUE)) == "1 file loaded, 0 new lines."
    assert len(M.rows(j)) == 5


def test_totals_keep_the_three_kinds_of_money_apart(make):
    j = make()
    _up(j, _file(*MON, *TUE, *WED))
    assert M.totals(M.rows(j)) == {"lines": 7, "paid": 28495.0, "ours": 760.0, "floor": 20670.0}  # 250 taken back comes off


def test_search_finds_a_line_by_anything_on_it(make):
    j = make()
    _up(j, _file(*MON, *TUE, *WED))
    rs = M.rows(j)

    def n(q):
        return len(M.search(rs, q, {CASH: "K9-77"}))
    assert n(CASH[-6:]) == 1 and n("k9-77") == 1 and n("f-150") == 4 and n("19900936") == 1
    assert n("$14,005") == 1 and n("14005.00") == 1 and n("14005") == 1 and n("$95") == 2 and n("$14,005.50") == 0
    assert n("12/21") == 3 and n("12/2") == 0 and n("12/22/2026") == 2 and n("12/22/25") == 0
    assert n("check 570") == 1 and n("floor deposit") == 0 and n("") == 7


def test_files_from_before_the_page_are_read_from_the_originals(make, monkeypatch):
    j = make()
    with monkeypatch.context() as m:
        m.setattr(M, "load", lambda *a: 0)
        D.upload(j, j.k.snapshot(), "Bev Billing", "Payment_History.xlsx", HIST)
    assert not M.rows(j)
    real = j.photo_store.get
    monkeypatch.setattr(j.photo_store, "get", lambda k: (_ for _ in ()).throw(OSError("storage down")))
    assert M.backfill(j) == 0
    monkeypatch.setattr(j.photo_store, "get", real)
    assert M.backfill(j) == 6 and M.backfill(j) == 0
    assert len(M.rows(j)) == 6


def test_page_and_who_sees_it(site):  # noqa: F811
    j, c, roles = site
    sign_in(j, c, roles["owner"].email)
    r = c.post("/dashboard/manheim/upload", files=[("file", ("a.csv", _file(*MON, *TUE, *WED), "text/csv")),
                                                   ("file", ("cat.csv", b"a,b\n1,2\n", "text/csv"))], follow_redirects=True)
    assert "1 file loaded, 7 new lines. Not a Manheim Payment History, so not loaded: cat.csv." in r.text
    assert "Monday 12/21/2026 · 3 lines" in r.text and "$20,670.00 of the charges paid by NextGear" in r.text
    assert "$28,495.00" in r.text and "a.csv" in r.text
    t = c.get("/dashboard/manheim", params={"q": CASH}).text
    assert "$14,005.00" in t and "$570.00" not in t
    t = c.get("/dashboard/manheim", params={"view": "days"}).text
    assert "start=2026-12-22&amp;end=2026-12-22" in t and "$760.00" in t
    t = c.get("/dashboard/manheim", params={"start": "2026-12-22", "end": "2026-12-22", "what": "floor"}).text
    assert "RCT-1" in t and "19900936" not in t
    assert "Nothing matches" in c.get("/dashboard/manheim", params={"q": "'><script>x"}).text
    assert "'><script>x" not in c.get("/dashboard/manheim", params={"q": "'><script>x"}).text


def test_a_long_sheet_shows_whole_days(make, monkeypatch):
    j = make()
    _up(j, _file(*MON, *TUE, *WED))
    monkeypatch.setattr(M, "MAX_LINES", 4)
    t = M.render_body(j, j.k.snapshot())
    assert "Showing the newest 4 of 7 lines" in t and "Monday 12/21/2026" not in t
    assert "Monday 12/21/2026" in M.render_body(j, j.k.snapshot(), every=True)


def test_managers_do_not_see_it(site):  # noqa: F811
    j, c, roles = site
    sign_in(j, c, roles["manager"].email)
    assert c.get("/dashboard/manheim").status_code == 404
    assert "/dashboard/manheim" not in c.get("/dashboard").text


def test_a_payment_listed_once_per_item_counts_once(make):
    """Live Dec 31: the report with items has the payment's full amount on the price, the sell fee and each other item."""
    from sqlalchemy import insert
    j = make()
    _up(j, _file(*TUE, TUE[0], TUE[0], *WED, CHECK, CHECK))
    assert len(M.rows(j)) == 6 and M.totals(M.rows(j))["paid"] == 14005 + 14740 - 250
    row = {k: v for k, v in M.rows(j)[0].items() if k not in ("id", "paid", "floor")}
    copy = next(r for r in M.rows(j) if r["vin"] == CASH)
    with j.db.engine.begin() as c:  # as they came in before
        c.execute(insert(M.mh_lines), [{k: copy[k] for k in row}] * 2)
    j.db.put(M.KEY_ONCE, "")
    assert len(M.rows(j)) == 8
    assert M.once(j) == 2 and M.once(j) == 0
    assert len(M.rows(j)) == 6 and copy["id"] in {r["id"] for r in M.rows(j)}
