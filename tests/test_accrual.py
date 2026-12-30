"""The month-end accrual inventory (Marc, Dec 28), checked against the layout of his 11/30/26 file."""
import base64
import csv
import io
from datetime import date

import pytest

from jimmy import accrual as A
from jimmy.models import IN_STOCK, PENDING, SOLD, Car
from tests.test_dashboard import sign_in, site  # noqa: F401

HEAD = ["Days", "IN STOCK", "YEAR", "MAKE", "MODEL & TRIM", "VIN", "STOCK", "Miles", "Color", "Source", "PURCHASE TYPE", "Date Floored",
        "Date We Paid", "Check In Date", "RUN DATE", "CR Date", "PURCHASE PRICE", "Total Recon", "STATUS"]


def store(j):
    return getattr(j.k, "inner", j.k)


def car(i, **kw):
    return Car(**{"id": f"a{i}", "stock": f"00{i}999", "vin": f"1FMCU0F77GUB8{i:04d}", "year": "2016", "make": "Ford", "model": "Escape S",
                  "status": IN_STOCK, "miles": 92425, "color": "Gray", "source": "Garden Spot", "purchase_date": date(2026, 12, 24),
                  "purchase_price": 4770.0, "total_recon_cost": 387.5, "target_sale": date(2027, 1, 1),
                  "purchase": {"floored_date": "2026-12-24", "run_cr_date": "2026-12-25", "checkin_date": "2026-12-26"}, **kw})


@pytest.fixture
def j(make):
    j = make()
    marc = store(j).team[0]
    marc.name, marc.email = "Marc Rubino", "marc@example.com"
    store(j).cars = [
        car(1), car(2, purchase_date=date(2026, 12, 30), purchase_price=None, purchase={"purchase_kind": "CASH"}),
        car(3, status=PENDING), car(4, status=SOLD), car(5, purchase_date=date(2026, 11, 30), purchase_price=1000.25, model="=1+1",
                                                          purchase={"date_we_paid": "2026-12-01"}),
        car(7, source="ANNVILLE"), car(8, status=PENDING, purchase={"purchase_kind": "Annville"}), car(9, buyer="Annville Auto")]
    return j


def mails(j):
    return [e for e in j.db.events("accrual_sent")]


def rows(text):
    return list(csv.reader(io.StringIO(text)))


def test_csv_is_laid_out_like_marcs_file(j, clock):
    clock.set(2026, 12, 31, 23)
    acc = A.build(j, j.k.snapshot(), date(2026, 12, 31))
    got = rows(A.to_csv(acc))
    assert acc.filename == "12-31-26 Accrual Inventory.csv" and got[0] == HEAD
    assert [r[6] for r in got[1:]] == ["002999", "001999", "003999", "005999"]  # in stock and pending, newest first, no Annville
    assert got[2] == ["7", "12/24/2026", "2016", "FORD", "ESCAPE S", "1FMCU0F77GUB80001", "001999", "92425", "GRAY", "GARDEN SPOT", "FLOORED",
                      "12/24/2026", "", "12/26/2026", "12/29/2026", "12/25/2026", "4770", "387.5", "IN STOCK"]
    assert got[1][10] == "CASH" and got[1][16:] == ["", "387.5", "IN STOCK", "$10,540.25"]  # his total, in the column his file has it
    assert got[3][18] == "PENDING"
    assert got[4][4] == "'=1+1" and got[4][16] == "1000.25" and len(got[4]) == 19
    assert acc.left_out == ["007999", "008999", "009999"]
    said = dict(A.facts(acc))
    assert said["Inventory at cost (purchase price plus recon)"] == "$12,090.25" and said["Purchase price (the total on the CSV)"] == "$10,540.25"
    assert said["Pending, purchase price"] == "1 car, $4,770.00" and said["Annville cars left out"] == "3: 007999, 008999, 009999"
    assert "1 car has no purchase price" in A.warnings(acc)[0] and "002999" in A.warnings(acc)[0]


def test_sent_once_at_11_pm_eastern_on_the_last_day(j, clock):
    for at in ((2026, 12, 30, 23, 30), (2026, 12, 31, 10), (2026, 12, 31, 22, 59)):
        clock.set(*at)
        assert A.tick(j) == 0
    clock.set(2026, 12, 31, 23)
    assert A.tick(j) == 1
    clock.set(2026, 12, 31, 23, 15)
    assert A.tick(j) == 0
    clock.set(2027, 1, 1, 0, 5)
    assert A.tick(j) == 0 and len(mails(j)) == 1
    to, subject, *_ = j.email.sent[-1]
    assert to == "marc@example.com" and subject == "Accrual inventory 12/31/2026: 4 cars, $10,540.25 purchase price"
    clock.set(2027, 1, 31, 23)  # a Sunday
    assert A.tick(j) == 1


def test_the_attachment_is_the_csv(j, clock, monkeypatch):
    seen = []
    monkeypatch.setattr(j.out.email, "send", lambda to, subject, body, html="", attachments=None: seen.append(attachments) or "id")
    clock.set(2026, 12, 31, 23)
    assert A.tick(j) == 1
    (a,), = seen
    raw = a["Content"] if isinstance(a["Content"], bytes) else base64.b64decode(a["Content"])
    assert a["Name"].endswith(".csv") and a["ContentType"] == "text/csv" and rows(raw.decode())[0] == HEAD


def test_a_failed_email_is_tried_again_with_the_same_list(j, clock, monkeypatch):
    clock.set(2026, 12, 31, 23)
    ok = j.out.email.send

    def broken(*a, **k):
        raise OSError("mail is down")
    monkeypatch.setattr(j.out.email, "send", broken)
    assert A.tick(j) == 0
    monkeypatch.setattr(j.out.email, "send", ok)
    store(j).cars[0].status = SOLD
    clock.set(2027, 1, 1, 0, 15)
    assert A.tick(j) == 1
    acc = A.kept(j, j.k.snapshot(), date(2026, 12, 31))
    assert len(acc.rows) == 4 and not acc.late and len(acc.left_out) == 3


def test_missed_night_says_what_day_it_shows(j, clock):
    store(j).cars.append(car(6, purchase_date=date(2027, 1, 2)))
    clock.set(2027, 1, 2, 9)
    assert A.tick(j) == 1
    acc = A.kept(j, j.k.snapshot(), date(2026, 12, 31))
    assert acc.late and len(acc.rows) == 4 and acc.filename.startswith("12-31-26")  # the car bought 1/2 isn't December's
    assert "as they were on 1/2/2027, not 12/31/2026" in A.warnings(acc)[0]


def test_nothing_for_a_month_from_before_or_long_after(j, clock):
    clock.set(2026, 11, 30, 23)
    assert A.tick(j) == 0
    clock.set(2027, 1, 20, 9)
    assert A.tick(j) == 0 and not A.months(j)


def test_price_filled_in_later_counts_and_nothing_else_moves(j, clock):
    clock.set(2026, 12, 31, 23)
    A.tick(j)
    store(j).cars[1].purchase_price, store(j).cars[0].purchase_price = 2000.0, 9999.0
    acc = A.kept(j, j.k.snapshot(), date(2026, 12, 31))
    assert acc.total == 12540.25 and not acc.no_price


def test_empty_kintone_keeps_nothing(j, clock):
    cars, store(j).cars = store(j).cars, []
    clock.set(2026, 12, 31, 23)
    assert A.tick(j) == 0 and not A.months(j)
    store(j).cars = cars
    assert A.tick(j) == 1


def test_off_still_keeps_the_list(j, clock):
    j.db.put(A.KEY_ON, "0")
    clock.set(2026, 12, 31, 23)
    assert A.tick(j) == 0 and A.months(j) == [date(2026, 12, 31)]


def test_pages(site):  # noqa: F811
    j, c, roles = site
    assert c.get(A.PATH, follow_redirects=False).status_code == 303
    sign_in(j, c, "boss@example.com")
    pg = c.get(A.PATH).text
    assert "Inventory at cost" in pg and "/training/accrual" in pg and "Accrual inventory" in c.get("/dashboard").text
    r = c.get(A.PATH + ".csv")
    assert rows(r.text)[0] == HEAD and "Accrual Inventory.csv" in r.headers["content-disposition"]
    assert c.get(A.PATH + "?month=2020-01").status_code == 404 and c.get(A.PATH + "?month=zz").status_code == 404
    assert "Sent to boss@example.com" in c.post(A.PATH, data={"action": "send_me"}).text
    assert "id=accrual" in c.get("/dashboard/settings/reports").text
    assert "look like an email" in c.post(A.PATH, data={"action": "settings", "to": "nope", "on": "1"}).text
    c.post(A.PATH, data={"action": "settings", "to": "books@example.com", "on": "1"})
    assert A.recipients(j, j.k.snapshot()) == ["books@example.com"] and A.is_on(j)


def test_it_is_under_reports_for_owners_and_billing():
    from types import SimpleNamespace as NS

    from jimmy.dashboard import visible
    for owner, billing in ((True, False), (False, True), (False, False)):
        u = NS(owner=owner, billing=billing, arb_only=False, on_sheet=True, titles=False, prompt=False)
        where = [name for name, items, _one in visible(u) if any(p == "/accrual" for p, _l, _o in items)]
        assert where == (["Reports"] if owner or billing else [])


def test_managers_never_see_it(site):  # noqa: F811
    j, c, roles = site
    mgr = roles.get("manager")
    if mgr is None:
        pytest.skip("fixture has no manager")
    sign_in(j, c, mgr.email)
    assert c.get(A.PATH).status_code == 404 and c.get(A.PATH + ".csv").status_code == 404
    assert A.PATH not in c.get("/dashboard").text
