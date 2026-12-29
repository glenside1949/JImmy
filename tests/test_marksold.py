"""One upload of Manheim's Sales file marks the cars sold in Kintone (Marc, Dec 29)."""
from __future__ import annotations

import json
from datetime import date, timedelta

import httpx
import pytest

from jimmy import cameback, carstatus as CS, marksold as M, runmove, salearb, soldcar, statements as S
from jimmy.kintone import RealKintone
from jimmy.models import IN_STOCK, PENDING, SOLD, VOIDED
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_statements import _csv, _row

SALE = date(2027, 1, 8)
WHEN = "2027/01/08 02:40:40 PM"


@pytest.fixture
def j(make, clock):
    clock.set(2027, 1, 8, 17)
    return make()


def _raw(j):
    return CS._store(j)


def _cars(j, n=3):
    cs = [c for c in _raw(j).cars if c.vin and c.stock and c.status == IN_STOCK][:n]
    for c in cs:
        c.purchase_date = date(2026, 12, 20)
    return cs


def _up(j, *rows, by="Rob Florig"):
    return S.upload(j, j.k.snapshot(), by, "Sales_1.csv", _csv(*rows))


def _state(c):
    return c.status, c.sold_date, getattr(c, "sold_price", None)


def test_one_upload_marks_them_sold(j):
    a, b, c = _cars(j)
    b.status = PENDING
    j.db.add_job(car_id=a.id, kind="auction_run", from_loc="x", to_loc="y", due="2027-01-07", step_id=None)
    texts = len(j.db.queued()) + len(j.db.held())
    msg = _up(j, _row(a.vin, when=WHEN, price="12100.0", status="UNPAID"), _row(b.vin, when=WHEN, price="9000.0", arb="In progress"))
    assert "2 cars marked Sold in Kintone with the date and price" in msg, msg
    assert _state(a) == (SOLD, SALE, 12100.0) and _state(b) == (SOLD, SALE, 9000.0) and c.status == IN_STOCK
    assert a.sold_to == "Manheim" and not j.db.jobs(car_id=a.id)
    assert len(j.db.queued()) + len(j.db.held()) == texts
    ev = CS.history(j)[a.vin][-1]
    assert ev["by"] == "Jimmy (Manheim file from Rob Florig)" and ev["how"] == "Auction"
    writes = len(_raw(j).writes)
    assert "2 already Sold there" in M.run(j, "Rob Florig") and len(_raw(j).writes) == writes


def test_old_files_change_nothing(j, clock):
    a, b, _ = _cars(j)
    msg = _up(j, _row(a.vin, when="2026/06/12 02:40:40 PM"), _row(b.vin, when="2026/12/29 02:40:40 PM"))
    assert "No car's status changed" in msg and a.status == b.status == IN_STOCK
    clock.set(2027, 2, 12, 17)  # later on, only the last 14 days count
    assert M.since(j) == date(2027, 1, 29)
    _up(j, _row(a.vin, when=WHEN), _row(b.vin, when="2027/02/12 02:00:00 PM"))
    assert a.status == IN_STOCK and b.status == SOLD


def test_what_a_person_typed_wins(j):
    a, b, c = _cars(j)
    for x, price in ((a, 12100.0), (b, 9500.0), (c, None)):
        x.status, x.sold_date = SOLD, SALE
        x.details = {"SoldPrice": str(price)} if price else {}
    msg = _up(j, _row(a.vin, when=WHEN, price="12100.0"), _row(b.vin, when=WHEN, price="9000.0"), _row(c.vin, when=WHEN, price="7000.0"))
    assert "0 cars marked Sold" in msg and "Filled in the missing sold date or price on " + c.stock in msg and "1 need" in msg, msg
    assert not [w for w in _raw(j).writes if w[1] in (a.id, b.id)]
    assert _state(c) == (SOLD, SALE, 7000.0)
    html = M.section(j, j.k.snapshot(), lambda c: "/car/x")
    assert "Kintone says it sold for $9,500.00, Manheim&#x27;s file says $9,000.00" in html


def test_undone_sales_and_cars_put_back(j, clock):
    a, b, c = _cars(j)
    assert "0 cars marked" in _up(j, _row(a.vin, when=WHEN, arb="Buyer withdrew"))
    salearb.put(j, b.vin, {"sale_on": SALE.isoformat(), "outcome": salearb.WITHDREW}, "Jimmy", "Rob", b.id)
    _up(j, _row(b.vin, when=WHEN), _row(c.vin, when=WHEN))
    assert a.status == b.status == IN_STOCK and c.status == SOLD
    # put back in stock on its page: the next file still has the sale, and it stays back
    clock.set(2027, 1, 11, 9)
    snap = j.k.snapshot()
    ok, msg = CS.set_status(j, snap.person("Ben Catanese"), car_id=c.id, vin=c.vin, stock=c.stock, ymm="", old=SOLD, new=IN_STOCK)
    assert ok, msg
    msg = _up(j, _row(c.vin, when=WHEN, other="50"))
    assert "0 cars marked" in msg and "1 needs a look" in msg and c.status == IN_STOCK
    assert "Ben Catanese put it back in stock" in M.section(j, j.k.snapshot(), lambda c: "/car/x")
    # and it sells again: that's its own sale
    clock.set(2027, 1, 15, 17)
    assert "1 car marked Sold" in _up(j, _row(c.vin, when="2027/01/15 02:00:00 PM", price="8800.0"))
    assert _state(c) == (SOLD, date(2027, 1, 15), 8800.0)


def test_changed_back_in_kintone_itself_stays(j):
    a = _cars(j)[0]
    _up(j, _row(a.vin, when=WHEN))
    a.status, a.sold_date = IN_STOCK, None
    assert "0 cars marked" in M.run(j, "Rob") and a.status == IN_STOCK
    assert "and now says In stock again" in M.section(j, j.k.snapshot(), lambda c: "/car/x")


def test_came_back_form_then_the_resale(j, clock):
    a = _cars(j)[0]
    a.status, a.sold_date, a.details = SOLD, date(2026, 12, 18), {"Sold Price": "9000"}
    # sold again before anyone recorded that it came back
    msg = _up(j, _row(a.vin, when=WHEN, price="9900.0"))
    assert "0 cars marked" in msg and "1 needs a look" in msg and a.sold_date == date(2026, 12, 18)
    assert "earlier sale" in M.section(j, j.k.snapshot(), lambda c: "/car/x")
    snap = j.k.snapshot()
    said = cameback.act(j, snap, soldcar.load(j, vin=a.vin), snap.person("Ben Catanese"), {
        "where": "auction", "run": runmove.sales(j)[1].isoformat(), "back": SALE.isoformat()})
    assert "back in stock" in said, said
    a.details = {}
    clock.set(2027, 1, 8, 18)
    assert "1 car marked Sold" in M.run(j, "Rob")
    # the form for THIS sale: nothing to do, nothing to nag about
    a.details = {"Sold Price": "9900"}
    clock.set(2027, 1, 12, 9)
    snap = j.k.snapshot()
    cameback.act(j, snap, soldcar.load(j, vin=a.vin), snap.person("Ben Catanese"), {"where": "auction", "run": "later", "back": "2027-01-12"})
    assert "0 cars marked" in M.run(j, "Rob") and a.status == IN_STOCK
    assert [x["act"] for x in M.plan(j, j.k.snapshot())] == ["back"]


def test_what_it_wont_guess(j):
    a, b, c = _cars(j)
    b.vin, c.status = a.vin, VOIDED
    msg = _up(j, _row(a.vin, when=WHEN), _row(c.vin, when=WHEN), _row("1FTEW1E50KFA99999", when=WHEN))
    assert "0 cars marked" in msg and "3 need a look" in msg, msg
    html = M.section(j, j.k.snapshot(), lambda c: "/car/x")
    assert "2 cars in stock have this VIN" in html and "Voided" in html and "No car in Kintone has this VIN" in html
    b.vin, a.purchase_date = "X" * 17, date(2027, 1, 10)
    assert "after this sale" in M.section(j, j.k.snapshot(), lambda c: "/car/x")
    a.purchase_date = None
    j2 = [x for x in M.plan(j, j.k.snapshot()) if x["car"] is not None and x["car"].id == a.id]
    assert j2[0]["act"] == "mark"
    with j.db.engine.begin() as cn:
        cn.execute(S.manheim_sales.update().values(sale_price=None))
    assert "no sale price" in M.section(j, j.k.snapshot(), lambda c: "/car/x")


def test_read_only_and_kintone_down(j, monkeypatch):
    cs = _cars(j, 6)
    j.cfg.read_only = True
    assert "read-only" in _up(j, *[_row(c.vin, when=WHEN) for c in cs]) and cs[0].status == IN_STOCK
    j.cfg.read_only = False
    asked = []

    def no(*a, **k):
        asked.append(a)
        raise RuntimeError("Kintone is down")
    with monkeypatch.context() as m:
        m.setattr(_raw(j), "set_status", no)
        assert "Kintone didn't take" in M.run(j, "Rob") and len(asked) == M.GIVE_UP
        m.setattr(_raw(j), "sold_since", no)
        assert "Press Check again" in M.after_upload(j, "Rob")
        assert "couldn't be read" in M.section(j, j.k.snapshot(), lambda c: "/car/x")
    assert f"{len(cs)} cars marked Sold" in M.run(j, "Rob")


def test_on_the_page(site, clock):  # noqa: F811
    j, c, who = site
    clock.set(2027, 1, 8, 17)
    sign_in(j, c, who["owner"].email)
    car = _cars(j)[0]
    r = c.post("/dashboard/statements/upload", files={"file": ("Sales_1.csv", _csv(_row(car.vin, when=WHEN), _row("1FTEW1E50KFA99999", when=WHEN)))},
               follow_redirects=False)
    html = c.get(r.headers["location"]).text
    assert "1 car marked Sold in Kintone" in html and M.TITLE in html
    assert "Check again" in html and car.stock in html
    r = c.post("/dashboard/statements/marksold", follow_redirects=False)
    assert "already%20Sold" in r.headers["location"]


def test_real_kintone_sold_to(make):
    j, sent = make(), []
    props = {"SoldPrice": {"type": "NUMBER", "label": "Sold Price"}, "sold_date": {"type": "DATE", "label": "Sold Date"},
             "Sold_To": {"type": "DROP_DOWN", "label": "Sold To", "options": {"MANHEIM": {}, "Retail": {}}}}

    def handler(req):
        if req.url.path.endswith("fields.json"):
            return httpx.Response(200, json={"properties": props})
        sent.append(json.loads(req.content)["record"])
        return httpx.Response(200, json={"revision": "2"})
    j.cfg.kintone_car_app = "7"
    k = RealKintone(j.cfg, httpx.Client(base_url="https://x.example.com", transport=httpx.MockTransport(handler)))
    k.set_status("12", SOLD, SALE, 9000.0, sold_to="Manheim")
    k.set_status("12", SOLD, SALE + timedelta(days=1), 9000.0, sold_to="OVE")  # not one of its choices: left out
    assert sent[0]["Sold_To"] == {"value": "MANHEIM"} and "Sold_To" not in sent[1]
    assert sent[1] == {"status": {"value": SOLD}, "sold_date": {"value": "2027-01-09"}, "SoldPrice": {"value": "9000.00"}}
