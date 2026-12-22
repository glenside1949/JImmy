"""Not at auction yet (Marc, Dec 21): how many cars due at the auction aren't there."""
import importlib
from datetime import date

from jimmy import auction, fixloc, notthere, pulled, todo
from tests.test_dashboard import sign_in, site  # noqa: F401

SALE = date(2026, 12, 18)


def _run(j):
    return auction.cars_for(j.k.snapshot(), SALE)


def _place(j, car, loc, ltype):
    j.k.update_car(car.id, {"current_location": loc, "location_type": ltype, "location_source": "set by Dan"})


def test_counts_only_cars_due_and_not_there(make):
    j = make()
    run = _run(j)
    d = notthere.split(j, j.k.snapshot())
    assert d["sale"] == SALE and len(d["due"]) == len(run) == len(d["away"]) and len(run) >= 4
    _place(j, run[0], "Manheim Auto Auction", "Auction")
    _place(j, run[1], "Manheim lot", "Lot")        # our lot is not the auction
    _place(j, run[2], "Harrisburg Auction", "Auction")  # neither is somebody else's
    pulled.pull(j, j.k.snapshot(), run[3], SALE, "Mechanical problem", "", "Boss", "by hand", tell=False)
    d = notthere.split(j, j.k.snapshot())
    away = {c.id for c in d["away"]}
    assert run[0].id not in away and {run[1].id, run[2].id} <= away and run[3].id not in away
    assert [c.id for c in d["there"]] == [run[0].id] and d["pulled"] == 1
    assert len(d["away"]) + len(d["there"]) == len(run) - 1
    _place(j, run[1], "MAA - Lot B", "Auction")  # Kintone's name for it
    assert run[1].id not in {c.id for c in notthere.split(j, j.k.snapshot())["away"]}


def test_groups_follow_the_drive(make, clock):
    clock.set(2026, 12, 17, 9)  # the cutoff day: drives are set up
    j = make()
    j.run()
    grp = lambda: notthere.split(j, j.k.snapshot())["group"]  # noqa: E731
    assert grp()["c5"] == notthere.READY and notthere.WORK in grp().values()
    j.handle_inbound("sms", "+17175550206", "4830 picked up")
    assert grp()["c5"] == notthere.WAY
    j.handle_inbound("sms", "+17175550206", "4830 delivered")
    assert "c5" not in grp()


def test_its_there_finishes_the_drive(make, clock):
    clock.set(2026, 12, 17, 9)
    j = make()
    j.run()
    assert any(x["to_loc"] == j.cfg.auction_location for x in j.db.jobs(car_id="c5"))
    snap = j.k.snapshot()
    msg = notthere.act(j, snap, snap.person("Dan Driver"), {"one": "c5"}, [])
    assert "Manheim Auto Auction" in msg
    assert "c5" not in notthere.split(j, j.k.snapshot())["group"]
    assert not j.db.jobs(car_id="c5")  # off the driver's list, and out of the sale-morning "not yet there" text
    # brought back later: the old drive doesn't make it look delivered
    fixloc.move(j, j.k.snapshot(), snap.person("Dan Driver"), ["c5"], "lot:Manheim", "", "test")
    car = j.k.snapshot().car("c5")
    assert not auction.move(j, car)[0].startswith("Delivered")
    assert notthere.split(j, j.k.snapshot())["group"]["c5"] == notthere.READY


def test_dashboard_page_and_links(site):
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    n = len(notthere.split(j, j.k.snapshot())["away"])
    r = c.get("/dashboard/auction/missing")
    assert r.status_code == 200 and f"<div class=n>{n}</div>" in r.text and "Still being worked on" in r.text
    for p in ("/dashboard", "/dashboard/home", "/dashboard/auction"):
        assert "/dashboard/auction/missing" in c.get(p).text.split("</nav>")[-1], p
    ids = [x.id for x in _run(j)]
    r = c.post("/dashboard/auction/missing", data={"cars": ids, "bulk": "1", "sale": "2026-12-18"})
    assert r.status_code == 200 and "Every car is there" in r.text and f"Moved {len(ids)} cars" in r.text
    assert "No cars are due" in c.get("/dashboard/auction/missing?sale=2027-03-05").text


def test_team_and_board_links_vendors_never(tmp_path, monkeypatch):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/n.db")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient

    from jimmy import board
    c, j = TestClient(appmod.app), appmod.jimmy
    j.cfg.read_only = False
    link = lambda name: f"/t/{todo.code(j.cfg, name, j.db)}/auction/missing"  # noqa: E731
    r = c.get(link("Dan Driver"))
    assert r.status_code == 200 and "Back to my list" in r.text
    if notthere.split(j, j.k.snapshot())["away"]:
        assert "It's there" in r.text and "Not at the auction yet" in c.get(link("Dan Driver")[:-len("/auction/missing")]).text
    b = c.get(link(board.BOARD))
    assert b.status_code == 200 and "It's there" not in b.text and "name=cars" not in b.text
    assert c.post(link(board.BOARD), data={"one": "c5"}).status_code == 404
    assert c.get(link("Sample Body Shop")).status_code == 404
    assert c.post(link("Sample Body Shop"), data={"one": "c5"}).status_code == 404
