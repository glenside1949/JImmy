"""Cars > Inventory (Marc, Dec 22): every car in stock or pending, any field as a column, saved views."""
import re

import pytest

from jimmy import carmoney, inventory
from jimmy.models import PENDING, SOLD
from tests.test_dashboard import sign_in, site  # noqa: F401

P = inventory.PATH


@pytest.fixture
def cars(site):  # noqa: F811
    """Three known cars on top of the sample: prices, a pending one and a sold one."""
    j, c, roles = site
    cs = [x for x in j.k.cars if x.status == "IN STOCK"]
    for x in j.k.cars:
        x.purchase_price = None
        x.details = {"Lane_Notes": "", "Hammer_Price": "", "Odd_Number": ""}
    a, b, p, s = cs[:4]
    a.purchase_price, b.purchase_price, p.purchase_price = 9000.0, 12500.5, 10000.0
    a.details = {"Lane_Notes": "Zed", "Hammer_Price": "111", "Odd_Number": "9"}
    b.details = {"Lane_Notes": "able", "Hammer_Price": "222", "Odd_Number": "10"}
    p.status, s.status = PENDING, SOLD
    return j, c, roles, (a, b, p, s)


def stocks(html):
    return re.findall(r"<tr(?: data-p)?><td[^>]*><a [^>]*><b>([^<]+)</b>", html)


def heads(html):
    return re.findall(r"<th data-k='([^']+)'", html)


def test_in_stock_and_pending_only_oldest_first(cars):
    j, c, _, (a, b, p, s) = cars
    sign_in(j, c, "boss@example.com")
    r = c.get(P)
    assert r.status_code == 200
    assert heads(r.text) == ["stock", *inventory.START] and "location" in inventory.START
    got = stocks(r.text)
    assert p.stock in got and s.stock not in got and len(got) == sum(x.status != SOLD for x in j.k.cars)
    days = {x.stock: (j.today() - x.purchase_date).days if x.purchase_date else -1 for x in j.k.cars}
    assert [days[x] for x in got] == sorted((days[x] for x in got), reverse=True)  # no date = last
    assert r.text.count("<tr data-p>") == 1 and "1 pending" in r.text and "Hide pending" in r.text


def test_sorts_by_price_and_by_any_kintone_field_blanks_last(cars):
    j, c, _, (a, b, p, _s) = cars
    sign_in(j, c, "boss@example.com")
    assert stocks(c.get(P + "?sort=price&dir=desc").text)[:3] == [b.stock, p.stock, a.stock]
    assert stocks(c.get(P + "?sort=price&dir=asc").text)[:3] == [a.stock, p.stock, b.stock]
    q = "?c=year&c=k:Lane_Notes&c=k:Odd_Number"
    r = c.get(P + q + "&sort=k:Lane_Notes&dir=asc").text
    assert heads(r) == ["stock", "year", "k:Lane_Notes", "k:Odd_Number"] and stocks(r)[:2] == [b.stock, a.stock]
    assert stocks(c.get(P + q + "&sort=k:Odd_Number&dir=asc").text)[:2] == [a.stock, b.stock]  # 9 before 10
    assert "$12,500.50" in c.get(P).text


def test_every_field_can_be_shown(cars):
    j, c, _, _cars = cars
    sign_in(j, c, "boss@example.com")
    keys = list(inventory.fields(j, j.k.snapshot(), True))
    assert len(keys) > 40
    r = c.get(P, params={"c": keys})
    assert r.status_code == 200 and set(heads(r.text)) == {"stock", *keys}


def test_save_change_and_delete_a_view(cars):
    j, c, _, (_a, b, _p, _s) = cars
    j.cfg.read_only = True  # its own database: works in read-only mode too
    sign_in(j, c, "boss@example.com")
    form = {"action": "save", "name": "By  price", "c": ["price", "make"], "sort": "price", "dir": "desc", "hide": "1"}
    r = c.post(P, data=form)
    assert "Saved the view" in r.text and heads(r.text) == ["stock", "make", "price"]
    v, = inventory.views(j)
    assert (v.name, v.sort, v.dir, v.hide) == ("By price", "price", "desc", True)
    r = c.get(f"{P}?view={v.id}")
    assert stocks(r.text)[0] == b.stock and "id=ivh checked" in r.text
    r = c.post(P, data={**form, "name": "by PRICE", "c": ["color"]})  # no second one with that name; the ticks stay
    assert "already a view" in r.text and heads(r.text) == ["stock", "color"] and len(inventory.views(j)) == 1
    assert "give the view a name" in c.post(P, data={**form, "name": " "}).text
    c.post(P, data={"action": "update", "id": v.id, "c": ["color", "days"], "sort": "days", "dir": "asc", "hide": "0"})
    v2, = inventory.views(j)
    assert v2.cols == ("color", "days") and v2.name == "By price" and not v2.hide
    assert "Deleted" in c.post(P, data={"action": "delete", "id": v2.id}).text and not inventory.views(j)


def test_managers_never_get_money_even_from_someone_elses_view(cars):
    j, c, roles, (a, b, _p, _s) = cars
    sign_in(j, c, "boss@example.com")
    c.post(P, data={"action": "save", "name": "Money", "c": ["price", "make", "k:Hammer_Price"], "sort": "price", "dir": "desc", "hide": "0"})
    v, = inventory.views(j)
    mgr = roles["manager"]
    assert not carmoney.can_see(j, mgr)
    c.cookies.clear()
    sign_in(j, c, mgr.email)
    for q in ("", f"?view={v.id}", "?c=price&c=k:Hammer_Price&c=make&sort=price&dir=desc", f"?view={v.id}&sort=k:Hammer_Price"):
        t = c.get(P + q).text
        assert not {"price", "k:Hammer_Price"} & set(heads(t)) and "12,500" not in t and ">222<" not in t and "value='price'" not in t
        order = stocks(t)
        assert order == stocks(c.get(P + "?c=make").text) or "days" in heads(t)  # not in price order
    assert "2 fields in this view are money" in c.get(f"{P}?view={v.id}").text
    r = c.post(P, data={"action": "update", "id": v.id, "c": ["make"], "sort": "make", "dir": "asc"})
    assert "only" in r.text and inventory.views(j)[0].cols == v.cols
    c.post(P, data={"action": "delete", "id": v.id})
    assert len(inventory.views(j)) == 1
    c.post(P, data={"action": "save", "name": "Mine", "c": ["price", "make"], "sort": "price", "dir": "asc", "hide": "0"})
    mine = next(x for x in inventory.views(j) if x.name == "Mine")
    assert mine.cols == ("make",) and mine.sort != "price"


def test_cost_boxes_are_money_whatever_they_are_called(cars, monkeypatch):
    j, _c, _, _cars = cars
    monkeypatch.setattr("jimmy.kintonecosts.field_codes", lambda j, snap: ({"Body": "Lane_Notes"}, {}))
    assert "k:Lane_Notes" not in inventory.fields(j, j.k.snapshot(), False)
    assert "k:Lane_Notes" in inventory.fields(j, j.k.snapshot(), True)
    assert "k:Odd_Number" in inventory.fields(j, j.k.snapshot(), False)


def test_same_money_as_the_car_page(cars):
    j, _c, _, (a, b, p, _s) = cars
    carmoney.save(j, a, "Bea", {"purchase_price": "8,750", "date_paid": "12/1/2026"})
    all_ = carmoney.all_values(j, [a, b, p])
    assert all_ == {x.id: carmoney.values(j, x) for x in (a, b, p)} and all_[a.id]["purchase_price"][0] == 8750.0


def test_text_is_escaped(cars):
    j, c, _, (a, *_rest) = cars
    a.source = "<script>x</script>' onload='y"
    sign_in(j, c, "boss@example.com")
    r = c.post(P, data={"action": "save", "name": "<b>v</b>'\"", "c": ["source"], "sort": "source", "dir": "asc", "hide": "0"})
    assert "<script>x" not in r.text and "<b>v</b>" not in r.text and "' onload='y" not in r.text


def test_reads_do_not_grow_with_the_cars(cars):
    """docs/page-speed.md: no database read in a loop over cars."""
    from sqlalchemy import event
    j, _c, _, _cars = cars
    snap = j.k.snapshot()
    from jimmy import speed
    n = []

    def reads():
        n.clear()
        tok = speed._page.set({})  # as on a real page
        try:
            inventory.table(j, snap, v, True)
        finally:
            speed._page.reset(tok)
        return len(n)
    event.listen(j.db.engine, "before_cursor_execute", lambda *a: n.append(a[2:4]))
    v = inventory.View(cols=tuple(f.key for f in inventory.FIELDS))
    few = reads()
    import copy
    for i in range(60):
        x = copy.deepcopy(snap.cars[0])
        x.id, x.stock = f"x{i}", f"9{i:05d}"
        snap.cars.append(x)
    assert reads() <= few + 2, few


def test_computers_only(cars):
    """Marc, Dec 22: not in a phone's menus, and a phone that opens the link gets a note instead of the table."""
    j, c, _, _cars = cars
    sign_in(j, c, "boss@example.com")
    t = c.get("/dashboard/map").text
    link = f"href='{P}'"
    side, rest = t.split("<div class=dsub>")
    sub, more = rest.split("<nav class=dtabs")
    assert link in side and link not in more and "/dashboard/locations/fix'" in more
    assert re.search(rf"<a class='[^']*\bpc\b[^']*' {link}", sub) and ".dsub a.pc{display:none" in t
    t = c.get(P).text
    assert "Open this on a computer" in t and "{.iv>*{display:none!important}.iv>.pc{display:block!important}}" in t


def test_target_run_date_is_a_starting_column_and_sorts(cars):
    """Marc, Dec 22: "It should have run dates on that list as well"."""
    from datetime import date
    j, c, _, (a, b, p, _s) = cars
    for x in j.k.cars:
        x.target_sale = None
    a.target_sale, b.target_sale, p.target_sale = date(2027, 1, 15), date(2026, 12, 29), date(2027, 1, 8)
    sign_in(j, c, "boss@example.com")
    r = c.get(P + "?sort=run&dir=asc").text
    assert "run" in heads(r) and stocks(r)[:3] == [b.stock, p.stock, a.stock]


def test_kintones_own_money_names_are_money(cars):
    """Column names from Glenside's Kintone exports (Dec 2026)."""
    j, _c, _, _cars = cars
    money = ("Owed", "Unbilled_Recon", "Net_Sold_For", "ETF_or_Check", "Floorplan_Payoff", "Unapplied_Funds", "Sold_Price",
             "Net_Profit_Calculated", "Requested_Adjustment", "Arbitration_Deduction", "Date_We_Paid", "Date_Floored")
    plain = ("Allowed_Miles", "Followed_Up", "Check_In_Notes", "Title_Status", "CR_Notes", "Days_Behind")
    for x in j.k.cars:
        x.details = {k: "1" for k in (*money, *plain)}
    manager = inventory.fields(j, j.k.snapshot(), False)
    assert not {f"k:{k}" for k in money} & set(manager) and {f"k:{k}" for k in plain} <= set(manager)
