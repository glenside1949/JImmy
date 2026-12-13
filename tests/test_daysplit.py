"""Where the days go: every day from purchase to sale in one bucket (Marc, Dec 13)."""
from datetime import date, datetime, timedelta, timezone

from jimmy import daysplit
from jimmy.models import DONE, Step
from tests.test_dashboard import sign_in, site  # noqa: F401


def _ts(d: date, h: int = 15) -> datetime:
    return datetime(d.year, d.month, d.day, h, tzinfo=timezone.utc)


def _car(j):
    snap = j.k.snapshot()
    car = next(c for c in snap.cars if c.status == "IN STOCK")
    return snap, car


def test_buckets_and_priority(make):
    j = make()
    today = j.today()  # Mon Dec 14
    snap, car = _car(j)
    b = today - timedelta(days=12)  # Dec 2
    j.db.log("run_start", ts=_ts(b - timedelta(days=30)))  # Jimmy's records go back far enough
    car.purchase_date = b
    car.steps = [
        Step("x1", car.id, "BodyShop", vendor="Keystone Body", drop_off=b + timedelta(days=2),
             completed=b + timedelta(days=8), status=DONE, order=0),
        Step("x2", car.id, "Detail", status="Not scheduled", order=1),
    ]
    # estimate sat with a manager two days while the car was at the body shop: approval wins those days
    j.db.add_estimate(car_id=car.id, step_id="x1", vendor="Keystone Body", amount=900, kind="original",
                      status="approved", ts=_ts(b + timedelta(days=2)), asked_ts=_ts(b + timedelta(days=3)),
                      decided_ts=_ts(b + timedelta(days=5)))
    # pickup waited two days for a driver
    j.db.add_job(car_id=car.id, step_id="x1", kind="vendor_pickup", from_loc="Keystone Body", to_loc="Glenside lot",
                 ts=_ts(b + timedelta(days=8)), status="delivered", delivered_ts=_ts(b + timedelta(days=10)))
    s = daysplit.for_car(j, car, snap=snap)
    assert s.total == 12 and sum(s.days.values()) == 12
    assert s.days == {"before": 2, "body": 4, "approval": 2, "driver": 2, "detail": 2}
    assert s.now == "detail"
    html = daysplit.car_section(j, car, snap)
    assert "Where the days went" in html and "12 days" in html and "Waiting on approval" in html


def test_no_record_before_jimmy_never_guessed(make):
    j = make()
    today = j.today()
    snap, car = _car(j)
    car.purchase_date = today - timedelta(days=10)
    car.steps = []
    j.db.log("run_start", ts=_ts(today - timedelta(days=4)))
    s = daysplit.for_car(j, car, snap=snap)
    assert s.days == {"norecord": 6, "before": 4} and s.thin
    assert "No record" in daysplit.car_section(j, car, snap)


def test_page_averages_skip_thin_cars(site):  # noqa: F811
    j, c, _ = site
    from sqlalchemy import insert

    from jimmy.mirror import cars_current, steps_current
    today = j.today()
    j.db.log("run_start", ts=_ts(today - timedelta(days=40)))
    rows, srows = [], []
    for n, (bought, sold, mech) in enumerate([(20, 5, (2, 8)), (18, 4, (2, 12)), (60, 50, None)]):
        b, s_ = today - timedelta(days=bought), today - timedelta(days=sold)
        rows.append({"car_id": f"h{n}", "stock": f"90{n}", "vin": f"V{n}", "year": "2018", "make": "Ford",
                     "model": "Escape", "status": "SOLD", "purchase_date": b, "sold_date": s_, "in_open_list": False})
        if mech:
            srows.append({"step_id": f"hs{n}", "car_id": f"h{n}", "type": "Mechanical", "vendor": "Mech",
                          "drop_off": b + timedelta(days=mech[0]), "completed": b + timedelta(days=mech[1]),
                          "status": DONE, "order": 0})
    with j.db.engine.begin() as cx:
        cx.execute(insert(cars_current), rows)
        cx.execute(insert(steps_current), srows)
    snap = j.k.snapshot()
    src = daysplit.sources(j, snap)
    sold = {s.car_id: s for s in daysplit.sold_splits(j, snap, src, 90)}
    assert sold["h0"].days["mech"] == 6 and sold["h0"].days == {"before": 2, "mech": 6, "ready": 7}
    assert sold["h2"].thin  # bought before Jimmy's records: left out of the average
    avg = daysplit.averages([sold["h0"], sold["h1"]])
    assert daysplit.bottleneck(avg) == "mech" and avg["mech"] == 8
    sign_in(j, c, "boss@example.com")
    r = c.get("/dashboard/days?days=90")
    assert r.status_code == 200 and "Where the days go" in r.text
    assert "left out of the average" in r.text and "In stock now" in r.text and "is the biggest" in r.text
    assert "Where the days go" in c.get("/dashboard/home").text  # in the menu
