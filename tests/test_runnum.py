"""Marc, Dec 22: the run list and auction sheet show Kintone's Run #, not Jimmy's own row count."""
import re
from datetime import date

import pytest

from jimmy import auction, auctionsheet, costreview, runnum

SALE = date(2026, 12, 18)


class Raw:
    """Kintone's form: the field's code needn't look like its name."""
    form_codes: list = []
    codes: list = []

    def __init__(self, names):
        self.names, self.form_codes = names, list(names)

    def labels(self):
        return self.names


@pytest.fixture
def jim(make, clock):
    clock.set(2026, 12, 16, 9)
    j = make()
    j.run()
    j.kintone_raw = Raw({"Number_7": "Run #", "target_run_date": "Target Run Date", "rr": "Red Run Exhaust", "rd": "RUN DATE"})
    return j


def number(snap, nums, field="Number_7"):
    cars = auctionsheet.cars_for(snap, SALE)
    for c, n in zip(cars, nums):
        c.details = {**(c.details or {}), "target_run_date": "2026-12-18", "rd": "12/18/2026", "rr": "5"} | ({field: n} if n else {})
    return cars


def test_kintones_number_everywhere_in_number_order_and_blank_last(jim):
    snap = jim.k.snapshot()
    cars = number(snap, ["10", "2", "", "9"])
    assert len(cars) >= 4
    assert auctionsheet.field_codes(jim, snap)["run"] == "Number_7"
    want = [("2", cars[1].stock), ("9", cars[3].stock), ("10", cars[0].stock)]
    sheet = auctionsheet.build(jim, snap, SALE)
    assert [(r["run"], r["stock"]) for r in sheet.rows][:3] == want and all(r["run"] == "" for r in sheet.rows[3:])
    html = auction.render(jim, snap, SALE)
    assert re.findall(r"<td[^>]*>(\d*)</td><td>(?:<a [^>]*>)?<b>([^<]+)</b>", html)[:3] == want
    assert "No run number: " in html and cars[2].stock in html.split("No run number: ")[1].split("<")[0]
    assert auctionsheet.pdf(sheet)
    crv = costreview.render_body(jim, snap, SALE)
    assert re.findall(r"<tr class='car[^>]*><td>(\d*)</td>", crv)[:3] == ["2", "9", "10"]


def test_a_change_in_kintone_shows_on_the_next_read(jim):
    snap = jim.k.snapshot()
    cars = number(snap, ["1", "2", "3", "4"])
    assert auctionsheet.build(jim, snap, SALE).rows[0]["stock"] == cars[0].stock
    cars[0].details["Number_7"], cars[3].details["Number_7"] = "4", "1"
    assert auctionsheet.build(jim, snap, SALE).rows[0]["stock"] == cars[3].stock


def test_same_number_twice_is_pointed_out(jim):
    snap = jim.k.snapshot()
    number(snap, ["1", "1", "2", "3"])
    assert "Run 1 is on 2 cars" in auction.render(jim, snap, SALE)


def test_no_numbers_at_all_says_so_instead_of_counting(jim):
    snap = jim.k.snapshot()
    html = auction.render(jim, snap, SALE)
    assert "No run numbers." in html and "<td>1</td>" not in html


def test_field_still_known_when_kintones_names_cant_be_read_and_owner_pick_wins(jim):
    snap = jim.k.snapshot()
    cars = number(snap, ["3", "2", "1", "4"])
    assert runnum.code(jim, snap) == "Number_7"
    jim.kintone_raw = Raw({})
    assert auctionsheet.build(jim, snap, SALE).rows[0]["stock"] == cars[2].stock
    jim.db.put(auctionsheet.KEY_FIELD + "run", "other")
    for c, n in zip(cars, "4321"):
        c.details["other"] = n
    assert auctionsheet.build(jim, snap, SALE).rows[0]["stock"] == cars[3].stock


def test_run_numbers_written_oddly():
    from types import SimpleNamespace as C
    assert [runnum.number(C(details={"r": v}), "r") for v in ("12.0", " 7 ", "#5", "12a", "")] == ["12", "7", "5", "12A", ""]
