"""Cars pulled from the run (Marc, Dec 21): flagged on the recon board for the sale week with the
reason, who pulled it and whether Manheim was told; starts over after each sale; every week on Reports."""
from datetime import date

from jimmy import auction, board, inspections, pulled, salecal, todo
from jimmy.models import LOC_AUCTION
from tests.conftest import texts_to

FRI = date(2026, 12, 18)  # the fixture cars' Target Run Date
BEN = "+17175550201"
SAM = "+17175550203"


def _snap(j):
    return j.k.snapshot()


def test_pull_by_hand_shows_on_board_tile_and_auction_list(make, clock):
    clock.set(2026, 12, 16, 10)  # Wednesday of the 12/18 sale week
    j = make(lean=True)
    j.run()
    snap = _snap(j)
    sam = snap.person("Sam Manager")
    car = snap.car("c1")
    assert pulled.current_sale(j) == FRI
    msg = pulled.act(j, snap, sam, {"action": "pull", "stock": car.stock, "reason": "Title or paperwork",
                                    "note": "Title not in", "new_run": "next"})
    assert "flagged as pulled" in msg and "New Target Run Date" in msg
    r = pulled.is_pulled(j, "c1", FRI)
    assert r and r["by"] == "Sam Manager" and r["reason"] == "Title or paperwork" and r["manheim"] == pulled.TOLD_NA
    snap = _snap(j)
    assert snap.car("c1").target_sale == salecal.sale_for(FRI + __import__("datetime").timedelta(days=1))
    # board: tile with the reason, the card, and the car's tile in Cars by step
    html = board.render(j, snap, me=todo.code(j.cfg, "Sam Manager", j.db))
    assert "pulled from Fri 12/18 run" in html and "1 title or paperwork" in html
    assert "Pulled from the Fri 12/18 run (1)" in html and "Title not in" in html
    assert "Pulled from Fri 12/18 run: Title or paperwork" in html
    assert "Back on this run" in html
    # the shared board link shows it but has no buttons
    assert "Back on this run" not in board.render(j, snap)
    # auction list: car moved off, listed under Pulled from this run
    a = auction.render(j, snap, FRI)
    assert "Pulled from this run (1)" in a and "Title or paperwork" in a
    # again: no second record
    assert "already pulled" in pulled.act(j, snap, sam, {"action": "pull", "stock": car.stock,
                                                         "reason": "Other", "note": "x"})
    # vendors and drivers can't
    assert "Only managers" in pulled.act(j, snap, snap.person("Dan Driver"), {"action": "pull"})


def test_failed_final_at_auction_is_pulled_and_texts_to_tell_manheim(make, clock):
    clock.set(2026, 12, 16, 10)
    j = make(lean=True)
    j.run()
    snap = _snap(j)
    car = snap.car("c5")
    j._write_car(car, {"current_location": j.cfg.auction_location, "location_type": LOC_AUCTION}, "test", "test")
    snap = _snap(j)
    car = snap.car("c5")
    sam = snap.person("Sam Manager")
    line = pulled.on_final_fail(j, snap, car, sam, ["Mechanical"])
    assert "pulled from the Fri 12/18 run" in line and "Manheim told" in line
    r = pulled.is_pulled(j, "c5", FRI)
    assert r["reason"] == pulled.AUTO_FINAL and r["manheim"] == pulled.TOLD_NO and r["at_auction"]
    assert any("PULL FROM THE RUN" in b and car.stock in b for b in texts_to(j, SAM))
    assert any("PULL FROM THE RUN" in b for b in texts_to(j, BEN))
    # the auction list says PULLED and the driver move isn't set up
    assert "PULLED: Failed final check" in auction.render(j, _snap(j), FRI)
    assert "Manheim NOT told yet" in board.render(j, _snap(j), me=todo.code(j.cfg, "Sam Manager", j.db))
    assert "was told" in pulled.set_manheim(j, FRI, "c5", pulled.TOLD_YES, "Sam Manager")
    assert pulled.get(j, FRI, "c5")["manheim_by"] == "Sam Manager"
    # put back by mistake
    assert "back on the" in pulled.undo(j, FRI, "c5", "Sam Manager")
    assert pulled.is_pulled(j, "c5", FRI) is None


def test_failed_final_early_in_week_not_at_auction_is_just_off_track(make, clock):
    clock.set(2026, 12, 15, 10)
    j = make(lean=True)
    j.run()
    snap = _snap(j)
    assert pulled.on_final_fail(j, snap, snap.car("c1"), snap.person("Sam Manager"), ["Body Damage"]) == ""
    assert pulled.is_pulled(j, "c1", FRI) is None


def test_watch_catches_run_date_moved_off_the_sale(make, clock):
    clock.set(2026, 12, 15, 10)
    j = make(lean=True)
    j.run()  # watch() remembers this sale's run list
    car = _snap(j).car("c6")
    from jimmy.search import write_car
    write_car(j, car, {"target_sale": date(2027, 1, 8)}, "Sam Manager", "test")
    clock.set(2026, 12, 15, 11)
    j.run()
    r = pulled.is_pulled(j, "c6", FRI)
    assert r and r["reason"] == pulled.AUTO_MOVED and r["by"] == "Sam Manager" and "1/8" in r["note"]


def test_cutoff_flags_cars_not_ready_and_board_starts_over_after_the_sale(make, clock):
    clock.set(2026, 12, 17, 18, 30)  # Thursday after the 6 PM cutoff
    j = make(lean=True)
    j.run()
    rows = pulled.for_sale(j, FRI)
    assert rows and all(r["by"] == "Jimmy" and r["manheim"] == pulled.TOLD_NA for r in rows)
    assert {r["reason"] for r in rows} <= {pulled.AUTO_NOT_READY, pulled.AUTO_FINAL}
    assert not any("PULL FROM THE RUN" in b for b in texts_to(j, BEN))  # no text flood at the cutoff
    clock.set(2026, 12, 19, 10)  # Saturday: next sale is Tue 12/22
    assert pulled.current_sale(j) == date(2026, 12, 22)
    snap = _snap(j)
    html = board.render(j, snap, me=todo.code(j.cfg, "Sam Manager", j.db))
    assert "Pulled from the Tue 12/22 run" in html and "(0)" in html
    assert "Pulled from Fri 12/18 run" not in html
    rep = pulled.report(j, snap, "", "2026-12-18")
    assert "Fri 12/18 2026" in rep and f"{len(rows)} pulled" in rep


def test_dashboard_report_and_board_buttons(site):  # noqa: F811
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    snap = j.k.snapshot()
    sale = pulled.current_sale(j)
    car = next(x for x in snap.cars if x.status in ("In Stock", "Pending") or x.status)
    r = c.post("/dashboard/pulled", data={"action": "pull", "stock": car.stock, "reason": "Mechanical problem",
                                          "note": "white smoke", "new_run": "later", "told": "1", "sale": sale.isoformat()},
               follow_redirects=False)
    assert r.status_code == 303 and "#pulled" in r.headers["location"]
    rec = pulled.is_pulled(j, car.id, sale)
    assert rec and rec["manheim"] == pulled.TOLD_YES and rec["note"] == "white smoke"
    page = c.get("/dashboard").text
    assert "Mechanical problem" in page and "white smoke" in page
    rep = c.get("/dashboard/pulled")
    assert rep.status_code == 200 and "Pulled from run" in rep.text and "white smoke" in rep.text
    assert "vidlink" in rep.text  # the page's own training video


from tests.test_dashboard import sign_in, site  # noqa: E402,F401
