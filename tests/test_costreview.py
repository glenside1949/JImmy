"""Office > Cost review: every car on the next sale, costs + estimates = the auction sheet's Floor (Marc, Dec 21)."""
import re
from datetime import date

from jimmy import auctionsheet, costreview as R, costs as C, kintonecosts, priority, todo
from jimmy.dashboard import COOKIE, cookie_for
from jimmy.models import DONE, Car, Person, Snapshot, Step
from tests.test_dashboard import sign_in, site  # noqa: F401

SALE = date(2026, 12, 18)
FIELDS = {"PURCHASE_PRICE": "", "TRANSPORT": "", "PARTS": "", "SERVICE": "", "BODY": "", "PDR": "", "DETAIL": "", "OTHER": "",
          "Credit_Card": "", "Undone_Sale_Charges": "", "Estimates": "", "Floor": "", "Title_Status": "YES",
          "Purchase_ARB_Notes": "", "Arbitration_Deduction": ""}


def _cars(j, *rows):
    """Cars on the sale with these Kintone fields, in place of the sample's."""
    team = j.k.snapshot().team
    cars = [Car(id=f"k{i}", stock=f"30000{i}", vin=f"VIN0000000030000{i}", year="2019", make="FORD", model=f"M{i}",
                target_sale=SALE, details={**FIELDS, **r}) for i, r in enumerate(rows)]
    snap = Snapshot(cars=cars, vendors=[], team=team)
    j.k.snapshot = lambda *a, **k: snap
    return snap


def _bev(snap):
    p = Person(id="t99", name="Bev Billing", kind="team", role="Billing", email="bev@example.com", tags={"Billing": ["All"]})
    snap.team.append(p)
    return p


def _fig(j, snap, i=0):
    return R.figures(j, snap, snap.cars)[snap.cars[i].id]


def _do(j, snap, p, a, i=0, **form):
    return R.act(j, snap, p, SALE, {"car": snap.cars[i].id, "action": a, **form})


def test_floor_adds_up_like_kintone(make):
    """The four shapes in Marc's Dec 21 export: plain, credit card and estimate, a returned car, an ARB credit."""
    j = make()
    snap = _cars(j,
                 {"PURCHASE_PRICE": "6500", "TRANSPORT": "150", "Floor": "6650"},
                 {"PURCHASE_PRICE": "32,550", "TRANSPORT": "150", "PARTS": "402", "SERVICE": "45", "OTHER": "37.5",
                  "Credit_Card": "23.6", "Estimates": "355", "Floor": "33563.1"},
                 {"PURCHASE_PRICE": "4620", "TRANSPORT": "85", "SERVICE": "535", "DETAIL": "275", "OTHER": "37.5",
                  "Undone_Sale_Charges": "1077.5", "Estimates": "0", "Floor": "6630"},
                 {"PURCHASE_PRICE": "27250", "TRANSPORT": "306.75", "PARTS": "17.16", "BODY": "325", "Credit_Card": "1641.83",
                  "Purchase_ARB_Notes": "overheating", "Arbitration_Deduction": "650", "Floor": "28890.74"})
    figs = R.figures(j, snap, snap.cars)
    assert [f.floor for f in figs.values()] == [f.kintone_floor for f in figs.values()] == [6650, 33563.1, 6630, 28890.74]
    # bringing the boxes over changes nothing: no box is counted twice
    kintonecosts.run(j, snap, "Marc")
    assert [f.floor for f in R.figures(j, snap, snap.cars).values()] == [6650, 33563.1, 6630, 28890.74]
    # a box changed in Kintone after that counts at its new amount
    snap.cars[0].details["TRANSPORT"] = "200"
    assert _fig(j, snap).floor == 6700
    # a cost entered in Jimmy counts too
    C.add(j, snap.cars[0], "Bev", {"kind": "Parts", "paid_by": "Vendor bill", "amount": "40"})
    assert _fig(j, snap).floor == 6740 and _fig(j, snap).boxes == {"Transport": 200, "Parts": 40}


def test_no_purchase_price_means_no_floor(make):
    j = make()
    snap = _cars(j, {"OTHER": "37.5"}, {"PURCHASE_PRICE": "0", "PARTS": "10"})
    bev = _bev(snap)
    assert _fig(j, snap).floor is None and _fig(j, snap, 1).floor is None
    assert "no purchase price" in _do(j, snap, bev, "review")
    sh = auctionsheet.build(j, snap, SALE)
    assert sh.rows[0]["floor"] == "NO PRICE" and sh.totals["floor"] == 0
    _do(j, snap, bev, "price", purchase_price="41,000")
    f = _fig(j, snap)
    assert f.floor == 41037.5 and "Bev Billing" in f.paid_from
    r = next(r for r in auctionsheet.build(j, snap, SALE).rows if r["_car"] == "k0")
    assert r["paid"] == "$41,000" and r["floor"] == "$41,038"


def test_estimates_add_edit_remove_and_the_bill(make, clock):
    j = make()
    snap = _cars(j, {"PURCHASE_PRICE": "1000", "Estimates": "355"})
    bev = _bev(snap)
    for bad in ("", "abc", "-5", "0", "nan", "99999"):
        assert _do(j, snap, bev, "add", amount=bad, kind="Body").startswith("Not saved")
    assert _do(j, snap, bev, "add", amount="50", kind="Nope").startswith("Not saved")
    assert "Added a $200.00 Body estimate" in _do(j, snap, bev, "add", amount="$200", kind="Body", note="Bumper")
    f = _fig(j, snap)
    assert f.est == 555 and f.floor == 1555
    # Kintone's number: edited here, it is replaced, not added to
    _do(j, snap, bev, "edit", key="kintone", amount="400", kind="Other", note="Sale fees")
    assert _fig(j, snap).est == 600
    snap.cars[0].details["Estimates"] = "500"  # typed again in Kintone: it counts, and it is there to see
    assert _fig(j, snap).est == 1100
    _do(j, snap, bev, "remove", key="kintone")
    assert _fig(j, snap).est == 600
    # the body bill comes in: Jimmy asks, a person drops the estimate
    clock.set(2026, 12, 14, 11)
    C.add(j, snap.cars[0], "Bev", {"kind": "Body", "paid_by": "Vendor bill", "amount": "210", "paid_to": "Shine"})
    e = next(e for e in _fig(j, snap).ests if e["kind"] == "Body")
    assert e["billed"]["amount"] == 210 and _fig(j, snap).floor == 1810
    _do(j, snap, bev, "billed", key=e["key"])
    assert _fig(j, snap).floor == 1610
    assert "Nothing changed" in _do(j, snap, bev, "remove", key=e["key"])  # an old page, pressed twice
    rows = R._rows(j, R.select(R.cost_estimates))
    assert sorted(r["status"] for r in rows) == ["active", "billed", "removed", "removed"]  # nothing erased


def test_vendor_work_not_billed_yet(make):
    j = make()
    snap = _cars(j, {"PURCHASE_PRICE": "1000"}, {"PURCHASE_PRICE": "1000", "Estimates": "355"},
                 {"PURCHASE_PRICE": "1000", "DETAIL": "230"})
    bev = _bev(snap)
    snap.cars[0].steps = [Step(id="s1", car_id="k0", type="Body shop", vendor="Shine", approved_estimate=300),
                          Step(id="s2", car_id="k0", type="Detail", status=DONE, completed=date(2026, 12, 18), approved_estimate=90),
                          Step(id="s3", car_id="k0", type="PDR", status=DONE, completed=date(2026, 12, 1), approved_estimate=75)]
    snap.cars[1].steps = [Step(id="s4", car_id="k1", type="Body shop", approved_estimate=300)]
    snap.cars[2].steps = [Step(id="s5", car_id="k2", type="Detail", status=DONE, completed=date(2026, 12, 18), approved_estimate=230)]
    f = _fig(j, snap)
    assert f.est == 390 and [w["key"] for w in f.offers] == ["step:s3"]  # done before costs moved here: only offered
    assert _fig(j, snap, 1).est == 355 and [w["key"] for w in _fig(j, snap, 1).offers] == ["step:s4"]  # Kintone's number stands
    assert _fig(j, snap, 2).est == 0  # its bill is already in the Detail box
    _do(j, snap, bev, "remove", key="step:s1")
    f = _fig(j, snap)
    assert f.est == 90 and "step:s1" in [w["key"] for w in f.offers]
    _do(j, snap, bev, "use", key="step:s1")
    assert _fig(j, snap).est == 390
    key = next(e["key"] for e in _fig(j, snap).ests if e["kind"] == "Body")
    _do(j, snap, bev, "edit", key=key, amount="350", kind="Body", note="Shine")
    assert _fig(j, snap).est == 440 and not any(w["key"] == "step:s1" for w in _fig(j, snap).offers)
    _do(j, snap, bev, "edit", key="step:s2", amount="100", kind="Detail")
    assert _fig(j, snap).est == 450


def test_reviewed_tick_goes_stale_when_the_floor_moves(make):
    j = make()
    snap = _cars(j, {"PURCHASE_PRICE": "1000"}, {"PURCHASE_PRICE": "2000"})
    bev = _bev(snap)
    def prog():
        return R.progress(j, SALE, R.figures(j, snap, snap.cars))
    assert "just changed" in _do(j, snap, bev, "review", floor="900.00") and prog() == (0, 2)
    assert _do(j, snap, bev, "review", floor="1000.00") == "" and prog() == (1, 2)
    assert "cost review 1 of 2 cars done" in auctionsheet.summary(auctionsheet.build(j, snap, SALE))
    _do(j, snap, bev, "add", amount="50", kind="Parts")
    assert prog() == (0, 2) and "Floor was $1,000.00 when Bev Billing ticked it" in R.render_body(j, snap, SALE)
    _do(j, snap, bev, "review", floor="1050.00")
    _do(j, snap, bev, "unreview")
    assert prog() == (0, 2)
    assert R.ticks(j, date(2026, 12, 25)) == {}  # each sale has its own ticks
    assert not any("floor" in str(e.get("data", e)) for e in j.db.events("cost_reviewed"))  # not in the history


def test_billing_list_item_the_day_before(make, clock):
    j = make()
    snap = _cars(j, {"PURCHASE_PRICE": "1000"})
    bev = _bev(snap)
    clock.set(2026, 12, 16, 9)
    assert R.tasks(j, snap, bev) == []
    clock.set(2026, 12, 17, 9)
    t = R.tasks(j, snap, bev)
    assert len(t) == 1 and "1 of 1 cars left" in t[0].detail and t[0].href == R.PATH
    ranked = priority.rank(j, snap, todo.tasks_for(j, snap, bev), bev)
    assert ranked[0].id == t[0].id and ranked[0].rank == 1  # at the top, not under For your info
    assert R.tasks(j, snap, next(p for p in snap.team if p.role == "Manager")) == []
    _do(j, snap, bev, "review", floor="1000.00")
    assert R.tasks(j, snap, bev) == []


def test_page_owners_and_billing_only(site):  # noqa: F811
    j, c, roles = site
    snap = _cars(j, {"PURCHASE_PRICE": "1000", "TRANSPORT": "85", "Title_Status": "NO"}, {"PARTS": "5"})
    bev = _bev(snap)
    j.cfg.read_only = True  # its own database: works before Go live
    sign_in(j, c, roles["manager"].email)
    assert c.get(R.PATH).status_code == 404 and "/costreview" not in c.get("/dashboard").text
    assert c.post(R.PATH, data={"car": "k0", "action": "add", "amount": "5", "kind": "Body"}).status_code == 404
    c.cookies.clear()
    c.cookies.set(COOKIE, cookie_for(j, bev.email))
    page = c.get(R.PATH).text
    assert "300000" in page and "300001" in page and "$1,085.00" in page and "Needs price" in page
    assert "Watch how this page works" in page and "Cost review" in page
    r = c.post(R.PATH, data={"car": "k0", "sale": "2026-12-18", "show": "todo", "action": "add", "amount": "15",
                             "kind": "Body", "note": "<b>x"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"{R.PATH}?sale=2026-12-18&show=todo&msg=")
    assert r.headers["location"].endswith("#rk0")
    page = c.get(R.PATH).text
    assert "$1,100.00" in page and "<b>x" not in page
    c.post(R.PATH, data={"car": "k1", "action": "price", "purchase_price": "777"})
    assert not re.search(r"777", str(j.db.events("dash_edit")))  # amounts stay out of the history
    only = c.get(R.PATH + "?show=title").text
    assert "id='rk0'" in only and "id='rk1'" not in only
    assert c.get(R.PATH + "?sale=junk&show=junk").status_code == 200
