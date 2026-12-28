"""Car came back: one form puts a car whose sale was undone back in stock (Marc, Dec 27)."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from jimmy import arbmail, cameback as B, carpage, carstatus as CS, inbox as I, inspections, roles, runmove, salearb as S, soldcar, teamasks
from jimmy.models import DONE, IN_STOCK, NO_STATUS, PENDING, SOLD
from tests.test_arbmail import _direct
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inbox import _in
from tests.test_soldcar import like_kintone

SALE = date(2026, 12, 4)


def _raw(j):
    raw = soldcar._store(j)
    return getattr(raw, "inner", raw)


def _sold(j, stock="4821", price=True):
    c = next(c for c in _raw(j).cars if c.stock == stock)
    c.status, c.sold_date = SOLD, SALE
    c.details = {"Sold Price": "17250"} if price else {}
    return soldcar.load(j, vin=c.vin)


def _form(j, **kw):
    return {"where": "auction", "other": "", "run": runmove.sales(j)[1].isoformat(), "step": "Mechanical", "work": "Head gasket",
            "back": (SALE + timedelta(days=6)).isoformat(), "reason_type": "Mechanical", "charges": "429.50", "note": "Buyer withdrew", **kw}


def _act(j, car, who="Sam Manager", **kw):
    snap = j.k.snapshot()
    return B.act(j, snap, car, snap.person(who), _form(j, **kw))


def test_one_form_does_the_whole_return(make, monkeypatch):
    j = make()
    like_kintone(monkeypatch)
    car = _sold(j)
    before = len(car.steps)
    bought, stocked = car.purchase_price, car.purchase_date
    texts = len(j.db.queued()) + len(j.db.held())
    msg = _act(j, car)
    assert "back in stock" in msg and "by hand" not in msg, msg
    now = j.k.snapshot().car(car.id)
    raw = next(c for c in _raw(j).cars if c.id == car.id)
    assert raw.status == IN_STOCK and raw.sold_date is None and raw.sold_price is None
    assert (now.stock, now.purchase_price, now.purchase_date) == (car.stock, bought, stocked)
    assert now.current_location == j.cfg.auction_location and now.target_sale == runmove.sales(j)[1]
    assert len(now.steps) == before + 1 and now.steps[-1].type == "Mechanical" and "Head gasket" in now.steps[-1].notes
    r, = S.rows(j, car.vin)
    assert (r["sale_on"], r["sale_price"], r["outcome"], r["reason_type"], r["charges"]) == (
        SALE.isoformat(), 17250, S.WITHDREW, "Mechanical", 429.5)
    assert r["returned_on"] == "2026-12-10"
    assert len(j.db.queued()) + len(j.db.held()) == texts  # nobody is texted
    assert "isn't marked Sold any more" in _act(j, now)  # pressed twice


def test_the_emails_claim_is_updated_not_added(make, monkeypatch):
    j = make()
    like_kintone(monkeypatch)
    car = _sold(j)
    d = {"vin": car.vin, "event": "sale_undone", "side": "sale", "sure": True, "summary": "x", "paid_by": "unknown", "reason": "Engine noise"}
    arbmail.apply(j, j.k.snapshot(), d, "sale")
    _act(j, car, reason_type="")
    r, = S.rows(j, car.vin)
    assert r["sale_on"] == SALE.isoformat() and r["returned_on"] == "2026-12-10" and r["reason"] == "Engine noise"


@pytest.mark.parametrize("bad, says", [
    ({"where": ""}, "where the car is"), ({"where": "other", "other": "sold retail"}, "not its status"), ({"run": ""}, "Target Run Date"),
    ({"run": "2026-12-04"}, "sale"), ({"back": ""}, "date it came back"), ({"back": "2027-06-01"}, "future"),
    ({"back": "2026-12-01"}, "before that"), ({"charges": "lots"}, "dollars"), ({"step": "Magic"}, "repair"), ({"step": ""}, "what kind"),
    ({"reason_type": "Because"}, "why it came back")])
def test_nothing_is_saved_when_something_is_wrong(make, monkeypatch, bad, says):
    j = make()
    like_kintone(monkeypatch)
    car = _sold(j)
    msg = _act(j, car, **bad)
    assert msg.startswith("Not saved") and says in msg, msg
    assert next(c for c in _raw(j).cars if c.id == car.id).status == SOLD and not S.rows(j, car.vin) and not B.last(j, car.id)


def test_who_can_and_one_record_per_car(make, monkeypatch):
    import copy
    j = make()
    like_kintone(monkeypatch)
    car = _sold(j)
    assert _act(j, car, who="Dan Driver").startswith("Only owners")
    twin = copy.deepcopy(next(c for c in _raw(j).cars if c.id == car.id))
    twin.id, twin.stock, twin.status = "99901", "4821A", PENDING
    _raw(j).cars.append(twin)
    assert "same VIN" in _act(j, car)
    ro = make(read_only=True)
    assert "read-only" in _act(ro, _sold(ro))


def test_kintone_wont_clear_the_sale_or_save_a_part(make, monkeypatch):
    j = make()
    like_kintone(monkeypatch)
    car = _sold(j)
    real = type(_raw(j)).set_status

    def picky(self, car_id, status, sold_date=None, sold_price=None, clear_sale=False):
        if clear_sale:
            raise RuntimeError("no Sold Price field")
        return real(self, car_id, status, sold_date, sold_price)
    monkeypatch.setattr(type(_raw(j)), "set_status", picky)

    def broken(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr("jimmy.runmove.redate", broken)
    msg = _act(j, car)
    assert "clear those there by hand" in msg and "do them by hand: set its Target Run Date" in msg, msg
    now = j.k.snapshot().car(car.id)
    assert now.status == IN_STOCK and now.current_location == j.cfg.auction_location and now.steps[-1].type == "Mechanical"


def test_old_checks_dont_count(make, monkeypatch, clock):
    from sqlalchemy import insert
    j = make()
    like_kintone(monkeypatch)
    car = _sold(j)
    raw = next(c for c in _raw(j).cars if c.id == car.id)
    for s in raw.steps:
        s.status, s.completed = DONE, date(2026, 11, 1)

    def check(kind):
        with j.db.engine.begin() as c:
            c.execute(insert(inspections.inspections).values(ts=j.now(), car_id=car.id, kind=kind, outcome="pass",
                                                             results="{}", inspector="Ina"))
    check("checkin")
    check("final")
    clock.set(2026, 12, 14, 11)
    _act(j, soldcar.load(j, vin=car.vin), where="lot:" + roles.locations(j)[0], step="", work="", run=B.LATER)
    now = j.k.snapshot().car(car.id)
    assert now.target_sale is None and not now.open_steps()
    last = inspections.latest(j).get(car.id, {})
    assert not last and inspections.needs_checkin(j, now, last) and "Passed" not in inspections.auction_cell(j, now)[0]
    assert len(inspections.all_rows(j, car.id)) == 2  # still on its page


def test_the_form_on_the_page_and_the_ways_to_it(site, monkeypatch):  # noqa: F811
    j, c, _ = site
    like_kintone(monkeypatch)
    car = _sold(j)
    d = {"vin": car.vin, "event": "sale_undone", "side": "sale", "sure": True, "summary": "x", "paid_by": "unknown",
         "reason_type": "Mechanical", "reason": "Engine <noise>"}
    arbmail.apply(j, j.k.snapshot(), d, "sale")
    sign_in(j, c, "boss@example.com")
    path = "/dashboard" + soldcar.path(j.cfg, car.vin, car.stock)
    assert f"{path}#cameback" in c.get("/dashboard/salearb").text
    t = c.get(path).text
    assert "id=cameback" in t and "Engine &lt;noise&gt;" in t and "<option selected>Mechanical</option>" in t
    r = c.post(path + "/act", data={**_form(j), "action": "came_back"}, follow_redirects=False)
    assert r.status_code == 303 and "back%20in%20stock" in r.headers["location"]
    t = c.get(path).text
    assert "Came back 12/10" in t.replace("Thu ", "") and "id=cameback" not in t and "Edit this car" in t
    assert "is in stock" in c.get("/dashboard/salearb").text


def test_sold_by_mistake_is_a_plain_change(make, monkeypatch):
    j = make()
    like_kintone(monkeypatch)
    car = _sold(j)
    CS.car_act(j, car, j.k.snapshot().person("Sam Manager"), {"status": IN_STOCK})
    assert j.k.snapshot().car(car.id).status == IN_STOCK and not S.rows(j, car.vin) and not B.last(j, car.id)


def test_checked_keeps_the_card_while_someone_has_work(make, monkeypatch):
    """Rob checked nine claims off; the card used to close with Ben's work still open."""
    j = make()
    like_kintone(monkeypatch)
    car = _sold(j)
    _in(j, _direct(f"S--{car.year} {car.make} {car.model}, VIN# {car.vin}", f"The {car.year} {car.make} {car.model} VIN# {car.vin} was "
                   "arbitrated and unwound. The buyer withdrew.", "cb1"))
    snap = j.k.snapshot()
    sam, r = snap.person("Sam Manager"), I.rows(j)[0]
    I.run(j, snap, sam, r, [], [{"kind": "ask", "to": ["Dan Driver"], "text": "Pick it up", "due": j.today().isoformat(), "stocks": []}])
    said = I.act(j, snap, sam, {"id": str(r["id"]), "action": "arb_ok"})
    r = I.get(j, r["id"])
    assert "waiting on Dan" in said and r["status"] == I.WAITING and not arbmail.unchecked(j, "sale", S.rows(j, car.vin)[0]["id"])
    page = I.body(j, snap, "/x", lambda c: carpage.path(j.cfg, c), lambda r, i: "/f")
    assert "Checked by Sam Manager" in page and "#cameback" in page
    assert I.act(j, snap, sam, {"id": str(r["id"]), "action": "resolve"}).startswith("Marked resolved. Taken off Dan")
    assert teamasks.asks(j, ids=r["asks"])[0]["status"] == "withdrawn"


def test_a_blank_status_is_not_in_stock(make, monkeypatch):
    """Rob (Dec 28): two returned cars' pages said In stock, but Kintone's Status was blank, so they were on no list
    and the form was hidden."""
    import httpx

    from jimmy.kintone import CAR_OVERRIDES, RealKintone
    j = make()
    recs = []
    k = RealKintone(j.cfg, httpx.Client(base_url="https://x", transport=httpx.MockTransport(lambda req: httpx.Response(
        200, json={"properties": {}} if req.url.path.endswith("fields.json") else {"records": recs}))))
    cf = {**k.fm["car"], **CAR_OVERRIDES}
    recs.append({"$id": {"type": "__ID__", "value": "80"}, "$revision": {"type": "__REVISION__", "value": "1"},
                 **{cf[n]: {"type": "SINGLE_LINE_TEXT", "value": v} for n, v in
                    (("stock", "167021"), ("vin", "1G6KB5RS4GU167021"), ("status", ""), ("sold_date", "2026-12-04"))}})
    assert k.one_car(vin="1G6KB5RS4GU167021").status == NO_STATUS

    like_kintone(monkeypatch)
    car = _sold(j)
    car.status = NO_STATUS
    html = CS.car_box(j, car, "/x", j.k.snapshot().person("Sam Manager"), "sam")
    assert "Status is blank in Kintone" in html and "id=cameback" in html and "aria-current" not in html
    assert soldcar.is_sold(car) and "No status" in soldcar.badge(car) and "blank" in soldcar.view_note(car)
    assert "back in stock" in _act(j, car)
    raw = next(c for c in _raw(j).cars if c.id == car.id)
    assert raw.status == IN_STOCK and raw.sold_date is None
