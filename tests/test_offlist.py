"""Costs, papers and emails about a car that's sold, or has no Status in Kintone (Marc, Dec 31: the No match yet list)."""
from datetime import date

import pytest

from jimmy import bills, carmoney, costs, offlist, soldcar
from jimmy import inbox as I
from jimmy.models import NO_STATUS, SOLD

from .test_bills import _billing
from .test_dashboard import sign_in, site  # noqa: F401
from .test_inboxcost import act, boss, check, jpg
from .test_papers import mail, paper, text
from .test_soldcar import like_kintone

ROW = {"kind": "Parts", "paid_by": costs.VENDOR_BILL, "paid_to": "CHAPMAN CHRYSLER", "amount": "477.42", "on": "12/12/2026"}


def leave(j, stock="238308", cid="c1", status=SOLD, sold=date(2026, 12, 11)):
    """Car c1 gets a real-looking number and leaves the stock list."""
    raw = soldcar._store(j)
    c = next(c for c in getattr(raw, "inner", raw).cars if c.id == cid)
    c.stock, c.vin, c.status, c.sold_date = stock, c.vin[:11] + stock[-6:], status, sold
    return c


@pytest.fixture
def j(make, monkeypatch):
    like_kintone(monkeypatch)
    j = make()
    j.db.put(costs.START_KEY, "2026-12-01")
    _billing(j)
    leave(j)
    assert j.k.snapshot().car("c1") is None
    return j


def waiting(j, number="238308", **kw):
    return costs.add(j, None, "Eleanor", {**ROW, "car": number, **kw})[0]


def test_eleanors_costs_go_on_the_sold_car_by_themselves(j):
    a, b, c = waiting(j), waiting(j, amount="560.87"), waiting(j, "999999")
    j.sync() if hasattr(j, "sync") else costs.recheck(j, j.k.snapshot(), sold=True)
    costs.recheck(j, j.k.snapshot(), sold=True)
    assert [costs.get(j, i)["car_id"] for i in (a, b, c)] == ["c1", "c1", ""]
    page = costs.render_body(j, j.k.snapshot(), "/x", "", "/r", lambda c: "/car/" + c.id, "/csv")
    assert "No match yet (1," in page and "sold 12/11/2026" in page and "/car/c1#costs" in page
    assert j.k.snapshot().car("c1") is None  # still on no list


def test_no_status_and_the_end_of_a_vin(j):
    leave(j, "739715", status=NO_STATUS, sold=None)
    assert offlist.words(offlist.find(j, j.k.snapshot(), "739715")) == "no Status in Kintone"
    c = leave(j, "K05958")
    c.stock = "A1"
    j.kintone_raw = type("K", (), {"sold_records": lambda self, since: [{"car_id": "c1", "stock": "A1", "vin": c.vin, "sold_date": "2026-12-11"}]})()
    assert offlist.find(j, j.k.snapshot(), "K05958").id == "c1"
    assert offlist.find(j, j.k.snapshot(), "05958") is None


def test_a_probable_double_waits_and_a_person_can_still_file_it(j):
    car = offlist.find(j, j.k.snapshot(), "238308")
    costs.add(j, car, "Kevin", {**ROW, "paid_to": "Chapman Chrysler", "on": "12/10/2026"})
    x = waiting(j)
    costs.recheck(j, j.k.snapshot(), sold=True)
    assert not costs.get(j, x)["car_id"]
    page = costs.render_body(j, j.k.snapshot(), "/x", "", "/r", lambda c: "/car/" + c.id, "/csv")
    assert "Probably a double" in page and "already has $477.42" in page
    assert "sold 12/11/2026" in costs.match(j, j.k.snapshot(), "Eleanor", {"id": str(x), "car": "238308"})
    assert costs.get(j, x)["car_id"] == "c1"


def test_not_ours_lines_for_our_own_cars_are_offered_back(j):
    a, b = waiting(j), waiting(j, "888888")
    for x in (a, b):
        costs.void(j, x, "Eleanor", "Not ours")
    costs.check_not_ours(j, j.k.snapshot())
    page = costs.render_body(j, j.k.snapshot(), "/x", "", "/r", lambda c: "/car/" + c.id, "/csv")
    assert "Marked Not ours, but the car is ours (1, $477.42)" in page and costs.get(j, a)["status"] == "void"
    assert "Added $477.42" in costs.act(j, j.k.snapshot(), boss(j), {"action": "put_back", "id": str(a)})
    assert costs.get(j, a)["status"] == "active" and costs.get(j, a)["car_id"] == "c1"
    assert "isn't there" in costs.act(j, j.k.snapshot(), boss(j), {"action": "put_back", "id": str(b)})


def test_typed_on_the_costs_page(j):
    said = costs.add_rows(j, j.k.snapshot(), "Eleanor", {f"{k}_0": v for k, v in {**ROW, "car": "238308"}.items()}, {})
    assert "sold 12/11/2026" in said and costs.lines(j, "c1")


def receipt(tag="", number="238308"):
    return paper("invoice", tag=tag, vendor="Chapman Chrysler", total=80.0, handwritten=False, paid="paid", paid_how="card", category="Parts",
                 lines=[("", "", "", number, 80.0, "high")])


def test_a_receipt_for_a_sold_car_is_filed_and_costed(j, monkeypatch):
    wrote = []
    monkeypatch.setattr(j, "_write_step", lambda *a, **k: wrote.append(a))
    said = text(j, "Chapman Chrysler", receipt())
    ln = bills.lines(j, car_id="c1")[0]
    assert ln["status"] == "filed" and "sold 12/11/2026" in ln["how"] and not wrote, said
    assert [x["amount"] for x in costs.lines(j, "c1")] == [80.0]


def test_a_receipt_that_was_waiting_is_filed_and_held_from_billcom(j):
    c = leave(j)
    c.stock, vin = "", c.vin
    c.vin = "X" * 17
    text(j, "Chapman Chrysler", receipt())
    assert bills.docs(j)[0]["status"] == "review"
    c.stock, c.vin = "238308", vin
    j.db.put(offlist.K_MISSED, "{}")  # the next day
    assert bills.recheck(j, j.k.snapshot()) == 1
    d = bills.docs(j)[0]
    assert d["status"] == "filed" and d["reading"]["old_file"] and len(costs.lines(j, "c1")) == 1
    assert bills.recheck(j, j.k.snapshot()) == 0


def test_an_old_sale_is_never_guessed_from_a_number_in_a_message(j):
    leave(j, sold=date(2024, 3, 1)).purchase_date = date(2024, 1, 1)
    assert offlist.own(j, j.k.snapshot(), texts=["order 238308"]).car("c1") is None
    assert offlist.find(j, j.k.snapshot(), "238308").id == "c1"  # typed as the car's number


def test_title_for_a_sold_car(j):
    assert "sold 12/11/2026" in text(j, "238308", paper("title", lines=[]))[0]
    assert len(carmoney.docs(j, "c1")) == 1


def test_kevins_check_counts_the_car_with_no_status(j, monkeypatch):
    leave(j, "739715", status=NO_STATUS, sold=None)
    other = j.k.snapshot().cars[0].stock
    seen = []

    def read(**k):
        ours = {c["stock"] for c in k["cars"]}
        seen.append(ours)
        on = [s for s in ("739715", other) if s in ours]
        return {"summary": "Transport", "cars": [{"stock": s, "why": "on the list"} for s in on],
                "unmatched": [s + " Patriot" for s in ("739715", "555555") if s not in ours],
                "suggestions": [{"kind": "cost", "cost_type": "Transport", "paid_by": "check", "paid_to": "GB Cargo INC", "amount": 600,
                                 "on": "2026-12-13", "file": "a.jpeg", "stocks": on}]}
    monkeypatch.setattr(j.brain, "read_email", read)
    mail(j, [jpg("a.jpeg", check(vendor="GB Cargo INC", total=600.0)), jpg("list.jpeg", paper("other", lines=[]))], subject="Transport", body="")
    r = I.rows(j)[0]
    assert len(seen) == 2 and "739715" in seen[1] and "c1" in r["car_ids"]
    a = next(s for s in r["reading"]["suggestions"] if s["kind"] == "cost")
    assert "2 cars ($300.00 each)" in a["label"] and a["left_out"] == ["555555 Patriot"]
    page = I.body(j, j.k.snapshot(), "/x", lambda c: "/car/" + c.id, lambda r, i: "", viewer=boss(j))
    assert "no Status in Kintone" in page and "Not in the split: 555555 Patriot" in page
    i = r["reading"]["suggestions"].index(a)
    said = act(j, action="do", **{f"s{i}": "1"}, **{f"car_{c}": "1" for c in r["car_ids"]})
    assert "dded the transport cost" in said and [x["amount"] for x in costs.lines(j, "c1")] == [300.0]


def test_an_email_never_changes_a_sold_cars_status(j, monkeypatch):
    monkeypatch.setattr(j.brain, "plan_email", lambda **k: {"actions": [{"kind": "status", "status": "PENDING", "text": "x", "stocks": ["238308"]}],
                                                            "question": ""})
    mail(j, [], subject="Car 238308 is back", body="stock 238308")
    r = I.rows(j)[0]
    assert r["car_ids"] == ["c1"]
    act(j, action="do", prompt="mark it pending", car_c1="1")
    assert all(a["kind"] != "status" for a in I.rows(j)[0]["plan"] or [])


def test_costs_page_opens(site, monkeypatch):  # noqa: F811
    j, c, _ = site
    like_kintone(monkeypatch)
    leave(j)
    waiting(j)
    costs.recheck(j, j.k.snapshot(), sold=True)
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/costs").text
    assert "sold 12/11/2026" in page
    assert "238308" in costs.csv_text(j, j.k.snapshot(), "2026-12")
