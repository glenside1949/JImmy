"""Marc, Dec 22: reorder the run list / auction sheet by dragging a car or typing its number. The order is Kintone's Run #."""
from datetime import date

import pytest

from jimmy import auction, auctionsheet, runorder, todo
from tests.test_runnum import Raw

SALE = date(2026, 12, 18)
F = "Number_7"


@pytest.fixture
def jim(make, clock):
    clock.set(2026, 12, 16, 9)
    j = make(lean=True)
    j.run()
    j.kintone_raw = Raw({F: "Run #"})
    return j


def show(j):
    cars, nums = runorder.cars(j, j.k.snapshot(), SALE)
    return [(nums[c.id], c.id) for c in cars]


def number(j, *nums):
    ids = [c.id for c in auctionsheet.cars_for(j.k.snapshot(), SALE)]
    j.k.set_run_numbers(F, dict(zip(ids, nums)))
    return ids


def move(j, **form):
    return runorder.act(j, j.k.snapshot(), SALE, {k: str(v) for k, v in form.items()}, "Ben")


def test_drag_and_type_change_kintone_and_the_cars_between_shift(jim):
    a, b, c, d = number(jim, "1", "2", "3", "4")
    jim.k.inner.writes.clear()
    r = move(jim, car=d, after=a)  # dropped under the first car
    assert r["ok"] and show(jim) == [("1", a), ("2", d), ("3", b), ("4", c)] and r["order"] == [a, d, b, c]
    assert r["nums"] == {a: "1", d: "2", b: "3", c: "4"} and "is now run 2" in r["msg"]
    assert {w[1] for w in jim.k.inner.writes} == {d, b, c}  # the first car wasn't touched
    move(jim, car=c, after="")
    assert show(jim) == [("1", c), ("2", a), ("3", d), ("4", b)]
    move(jim, car=c, pos=3)
    assert show(jim) == [("1", a), ("2", d), ("3", c), ("4", b)]
    before = show(jim)
    for bad in ({"car": a, "pos": "abc"}, {"car": a, "pos": "0"}, {"car": "nope", "pos": 1}, {"car": a, "after": "gone"}):
        assert not move(jim, **bad)["ok"]
    assert show(jim) == before


def test_gaps_stay_and_a_free_number_moves_only_that_car(jim):
    a, b, c, d = number(jim, "10", "12", "20", "21")
    move(jim, car=d, pos=12)
    assert show(jim) == [("10", a), ("12", d), ("20", b), ("21", c)]
    move(jim, car=a, pos=30)
    assert show(jim) == [("12", d), ("20", b), ("21", c), ("30", a)]


def test_same_number_twice_and_cars_without_one(jim):
    a, b, c, d = number(jim, "1", "1", "2", "")
    move(jim, car=c, pos=1)
    assert [n for n, _ in show(jim)] == ["1", "2", "3", ""] and show(jim)[0][1] == c
    move(jim, car=d, pos=2)
    assert [n for n, _ in show(jim)] == ["1", "2", "3", "4"] and show(jim)[1][1] == d


def test_no_numbers_yet_first_move_numbers_all_and_fill_and_renumber(jim):
    a, b, c, d = number(jim, "", "", "", "")
    move(jim, car=d, after="")
    assert show(jim) == [("1", d), ("2", a), ("3", b), ("4", c)]
    move(jim, action="reset")
    assert show(jim) == [("1", a), ("2", b), ("3", c), ("4", d)]
    number(jim, "", "7", "", "3")
    assert move(jim, action="fill")["blank"] == 0
    assert show(jim) == [("3", d), ("7", b), ("8", a), ("9", c)]


def test_undo_only_when_nothing_changed_since(jim):
    a, b, c, d = number(jim, "1", "2", "3", "")
    before = show(jim)
    r = move(jim, car=d, pos=1)
    assert move(jim, action="undo", rev=r["rev"])["ok"] and show(jim) == before
    r = move(jim, car=c, pos=1)
    jim.k.set_run_numbers(F, {c: "50"})  # someone in Kintone
    now = show(jim)
    assert not move(jim, action="undo", rev=r["rev"])["ok"] and show(jim) == now


def test_kintone_says_no_past_sale_and_late_change(jim, clock, monkeypatch):
    a, b, c, d = number(jim, "1", "2", "3", "4")
    jim.db.mark_sent(f"auction_sheet:{SALE}")
    assert "already went out" in move(jim, car=b, pos=1)["msg"]
    before = show(jim)

    def no(*_a):
        raise RuntimeError("Kintone 403")
    with monkeypatch.context() as m:
        m.setattr(jim.k.inner, "set_run_numbers", no)
        r = move(jim, car=a, pos=1)
        assert not r["ok"] and "Kintone 403" in r["msg"] and [x for _, x in before] == r["order"]
    clock.set(2026, 12, 19, 9)
    assert not move(jim, car=b, pos=2)["ok"] and show(jim) == before
    assert "class='robar" not in auction.render(jim, jim.k.snapshot(), SALE, csv_base="/dashboard", edit=True)


def test_who_can_change_it(jim, monkeypatch):
    from fastapi.testclient import TestClient
    from jimmy import app as appmod
    a = number(jim, "1", "2", "3", "4")
    monkeypatch.setattr(appmod, "jimmy", jim)
    c = TestClient(appmod.app)

    def link(n):
        return f"/t/{todo.code(jim.cfg, n, jim.db)}/auction"
    q = {"sale": SALE.isoformat(), "car": a[2], "pos": "1"}
    assert "class='robar" not in c.get(link("Dan Driver")).text
    assert c.post(link("Dan Driver") + "/order", data=q).status_code == 404
    assert c.post(link("Sample Body Shop") + "/order", data=q).status_code == 404
    page = c.get(link("Sam Manager")).text
    assert f"data-url='{link('Sam Manager')}/order'" in page and page.count("data-ro=") == 4
    assert c.post(link("Sam Manager") + "/order", data=q).json()["order"][0] == a[2]
    jim.db.put("setting:read_only", "1")
    before = show(jim)
    assert c.post(link("Sam Manager") + "/order", data=q | {"car": a[0]}).status_code == 403 and show(jim) == before


def test_email_has_no_boxes_and_real_kintone_saves_in_one_batch(jim):
    import json

    import httpx

    from jimmy.config import Config
    from jimmy.kintone import RealKintone
    number(jim, "1", "2", "3", "4")
    sheet = auctionsheet.build(jim, jim.k.snapshot(), SALE)
    assert "<input" not in auctionsheet.html_table(sheet, "https://x") and "<input" in auctionsheet.html_table(sheet, "", True)
    sent = []

    def answer(req):
        sent.append((req.method, req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"records": []})
    cfg = Config()
    cfg.kintone_car_app = "9"
    k = RealKintone(cfg, httpx.Client(transport=httpx.MockTransport(answer), base_url="https://k"))
    k.set_run_numbers("Run", {"5": "1", "6": ""})
    assert sent == [("PUT", "/k/v1/records.json", {"app": "9", "records": [
        {"id": "5", "record": {"Run": {"value": "1"}}}, {"id": "6", "record": {"Run": {"value": ""}}}]})]
