"""Office > Register run list (Marc, Dec 28): Rob's ten columns, for the auction."""
import io
from datetime import date, datetime

import openpyxl

from jimmy import auction, pulled, registerlist as R
from tests.test_dashboard import sign_in, site  # noqa: F401

SALE = date(2026, 12, 18)
HEADS = ["Run #", "RUN DATE", "YEAR", "MAKE", "MODEL & TRIM", "VIN", "Color", "Miles", "CR Date", "CR"]


class Raw:
    codes = ["Run_No"]

    def labels(self):
        return {"Run_No": "Run #"}


def _setup(j):
    snap = j.k.snapshot()
    j.kintone_raw = Raw()
    cars = auction.cars_for(snap, SALE)
    for i, c in enumerate(cars):
        c.details = {"Run_No": str(len(cars) - i)}  # Kintone's order is the reverse of the stock order
    c = cars[0]
    c.make, c.model, c.color, c.miles = "Chevy", "Equinox LT", "Gold", 108978
    c.purchase = {"run_cr": "4.2", "run_cr_date": "2026-12-15"}
    cars[1].purchase = {}
    j.k.snapshot = lambda: snap
    return snap, cars


def _sheet(data):
    return list(openpyxl.load_workbook(io.BytesIO(data)).active.iter_rows(values_only=True))


def test_excel_is_robs_file(make, clock):
    clock.set(2026, 12, 16, 9)
    j = make()
    snap, cars = _setup(j)
    reg = R.build(j, snap)
    assert reg.sale == SALE and reg.filename == "GS-RUN-12-18-26.xlsx"
    rows = _sheet(R.xlsx(reg))
    assert list(rows[0]) == HEADS and len(rows) == len(cars) + 1
    assert [r[0] for r in rows[1:]] == list(range(1, len(cars) + 1))  # real numbers, in Run # order
    c = cars[0]
    row = next(r for r in rows if r[5] == c.vin)
    assert row == (len(cars), datetime(2026, 12, 18), int(c.year), "CHEVROLET", "EQUINOX LT", c.vin, "GOLD", 108978,
                   datetime(2026, 12, 15), 4.2)
    none = next(r for r in rows if r[5] == cars[1].vin)
    assert none[8] is None and none[9] is None  # no CR yet: blank, never a guess


def test_pulled_cars_are_not_sent(make, clock):
    clock.set(2026, 12, 16, 9)
    j = make()
    snap, cars = _setup(j)
    pulled.pull(j, snap, cars[0], SALE, pulled.REASONS[0], "", "Marc", "test")
    reg = R.build(j, snap, SALE)
    assert cars[0].vin not in [r["vin"] for r in reg.rows] and len(reg.rows) == len(cars) - 1
    assert "Left off, pulled from this run" in R.body(j, reg) and cars[0].stock in R.body(j, reg)


def test_due_day():
    assert R.due(date(2027, 1, 8)) == date(2027, 1, 6)  # Friday sale: Wednesday
    assert R.due(date(2026, 12, 29)) == date(2026, 12, 28)  # Tuesday sale: Monday


def test_says_what_is_missing(make, clock):
    clock.set(2026, 12, 16, 9)
    j = make()
    snap, cars = _setup(j)
    cars[0].miles, cars[0].color = None, ""
    assert f"{cars[0].stock}: no color, no miles" in R.missing(R.build(j, snap))


def test_page_and_download(site):  # noqa: F811
    j, c = site[:2]
    assert c.get(R.PATH + ".xlsx", follow_redirects=False).status_code != 200  # sign-in needed
    sign_in(j, c, "boss@example.com")
    pg = c.get(R.PATH).text
    assert all(f">{h.replace('&', '&amp;')}<" in pg for h in HEADS) and "Download the Excel file" in pg
    assert "/training/registerlist" in pg and f'href=\'/dashboard/auction/register\'' in pg.replace('"', "'")
    r = c.get(R.PATH + ".xlsx?sale=2026-12-18")
    assert r.status_code == 200 and "GS-RUN-12-18-26.xlsx" in r.headers["content-disposition"]
    assert list(_sheet(r.content)[0]) == HEADS
    assert c.get(R.PATH + "?sale=nonsense").status_code == 200
    assert R.PATH in c.get("/dashboard/auction").text  # one tap from the auction list
