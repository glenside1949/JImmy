"""Cars to update (Marc, Dec 31): what each car in stock is still missing, fixed on one page."""
import importlib
from datetime import timedelta

from jimmy import fixloc, runmove, salecal, tofinish as TF
from jimmy.models import IN_STOCK
from tests.test_dashboard import sign_in, site  # noqa: F401


def need(j, cid):
    return dict((c.id, n) for c, n in TF.missing(j, j.k.snapshot())[1]).get(cid, {})


def idle_car(j, **more):
    """In stock, checked in through Kintone, no recon steps: like the 15 on Connor's list."""
    car = next(c for c in j.k.snapshot().cars if c.status == IN_STOCK)
    raw = next(c for c in j.k.cars if c.id == car.id)
    raw.steps = []
    vals = {"current_location": "Manheim lot", "location_type": "Lot", "location_source": "set by Dan",
            "location_since": j.now() - timedelta(days=20), "checkin_inspection": "Done", "target_sale": None, **more}
    for k, v in vals.items():
        setattr(raw, k, v)
    return car.id


def test_a_car_shows_only_what_it_is_missing(make):
    j = make()
    cid = idle_car(j)
    n = need(j, cid)
    assert set(n) == {TF.LOC, TF.RUN, TF.FINAL} and "no recon steps" in n[TF.FINAL] and "last confirmed" in n[TF.LOC]
    raw = next(c for c in j.k.cars if c.id == cid)
    raw.checkin_inspection = ""
    assert TF.CHECKIN in need(j, cid) and TF.FINAL not in need(j, cid)


def test_yes_its_there_keeps_the_day_it_got_there_and_asks_again_later(make, clock):
    j = make()
    cid = idle_car(j)
    snap = j.k.snapshot()
    since = snap.car(cid).location_since
    msg = TF.act(j, snap, snap.person("Dan Driver"), {"one": f"{cid}|here"}, [])
    assert "confirmed at Manheim lot" in msg and TF.LOC not in need(j, cid)
    assert j.k.snapshot().car(cid).location_since == since
    assert j.db.events("location_checked", car_id=cid)[-1]["actor"] == "Dan Driver"
    clock.dt += timedelta(days=TF.STALE)
    assert TF.LOC in need(j, cid)


def test_kintones_old_location_is_saved_when_confirmed_and_unknown_is_not(make):
    j = make()
    cid = idle_car(j, location_source="Kintone import")
    assert "nobody has confirmed" in need(j, cid)[TF.LOC]
    snap = j.k.snapshot()
    fixloc.still_there(j, snap, snap.person("Dan Driver"), [cid], "x")
    assert "Dan Driver" in j.k.snapshot().car(cid).location_source and TF.LOC not in need(j, cid)
    cid = idle_car(j, current_location="Unknown", location_source="no report yet")
    snap = j.k.snapshot()
    assert "say where" in fixloc.still_there(j, snap, snap.person("Dan Driver"), [cid], "x")
    assert TF.LOC in need(j, cid)


def test_moving_it_counts_as_checked_and_vendors_cannot(make):
    j = make()
    cid = idle_car(j)
    snap = j.k.snapshot()
    assert "Only the Glenside team" in TF.act(j, snap, snap.person("Sample Body Shop"), {"one": f"{cid}|auction"}, [])
    assert "Only the Glenside team" in fixloc.still_there(j, snap, snap.person("Sample Body Shop"), [cid], "x")
    TF.act(j, snap, snap.person("Dan Driver"), {"one": f"{cid}|other", f"other_{cid}": "Sample Body Shop"}, [])
    assert j.k.snapshot().car(cid).current_location == "Sample Body Shop" and TF.LOC not in need(j, cid)


def test_who_sets_run_dates(make):
    j = make()
    cid = idle_car(j)
    first, second = runmove.sales(j)[:2]
    dan, joey = (next(p for p in j.k.team if p.name == n) for n in ("Dan Driver", "Joey Parts"))
    dan.role, joey.role = "Driver", "Parts"
    dan.tags, joey.tags = {"Driver": ["All"]}, {"Parts": ["All"]}
    snap = j.k.snapshot()
    go = lambda p, d: TF.act(j, j.k.snapshot(), snap.person(p), {"where": "date", "date_all": d.isoformat()}, [cid])  # noqa: E731
    assert "Ask a manager" in go("Dan Driver", first)
    assert j.k.snapshot().car(cid).target_sale is None
    go("Joey Parts", first)  # it had no date
    assert salecal.effective(j.k.snapshot().car(cid).target_sale, j) == first and TF.RUN not in need(j, cid)
    assert "already had a run date" in go("Joey Parts", second)  # now a manager's to move
    assert salecal.effective(j.k.snapshot().car(cid).target_sale, j) == first
    j.cfg.read_only = True
    assert "read-only" in go("Joey Parts", second)


def test_arbitrated_car_is_not_asked_for_a_date(make):
    from jimmy import arbitration
    j = make()
    cid = idle_car(j)
    snap = j.k.snapshot()
    arbitration.flag(j, snap, snap.car(cid), "Boss", "frame damage", "check-in")
    assert TF.RUN not in need(j, cid)


def test_dashboard_page_counts_and_acts(site):
    j, c, _ = site
    cid = idle_car(j)
    sign_in(j, c, "boss@example.com")
    total, rows = TF.missing(j, j.k.snapshot())
    r = c.get("/dashboard/tofinish")
    assert r.status_code == 200 and f"<div class=n>{len(rows)}</div>" in r.text and f"of {total} cars in stock" in r.text
    day = runmove.sales(j)[0].isoformat()
    r = c.post("/dashboard/tofinish", data={"one": f"{cid}|date", f"date_{cid}": day, "show": "run"}, follow_redirects=False)
    assert r.status_code == 303 and "show=run" in r.headers["location"]
    assert f"r{cid}'" not in c.get("/dashboard/tofinish?show=run").text
    assert "Start final check" in c.get("/dashboard/tofinish?show=final").text


def test_staff_link_and_vendor_404(monkeypatch, tmp_path):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/a.db")
    from fastapi.testclient import TestClient

    import jimmy.app as app_mod
    from jimmy import todo
    app_mod = importlib.reload(app_mod)
    c, j = TestClient(app_mod.app), app_mod.jimmy
    dan, vendor = todo.code(j.cfg, "Dan Driver", j.db), todo.code(j.cfg, "Sample Body Shop", j.db)
    assert f"/t/{dan}/tofinish" in c.get(f"/t/{dan}").text
    r = c.get(f"/t/{dan}/tofinish")
    assert r.status_code == 200 and "still need something" in r.text
    assert c.get(f"/t/{vendor}/tofinish").status_code == 404 and "tofinish" not in c.get(f"/t/{vendor}").text
