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
    assert "pulled from 12/18 run" in html and "1 title or paperwork" in html
    assert "Pulled from the 12/18 run (1)" in html and "Title not in" in html
    assert "Pulled from 12/18 run: Title or paperwork" in html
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


ROB = "+17175550209"


def _rob(j):
    """Rob Florig, an owner: decides on flagged cars (Marc, Dec 21: "Rob can decide")."""
    from jimmy.models import Person
    j.k.team.append(Person(id="t-rob", name="Rob Florig", kind="team", role="Owner", mobile="717-555-0209", opted_in=True))


def test_failed_final_at_auction_is_only_flagged_rob_decides(make, clock):
    clock.set(2026, 12, 16, 10)
    j = make(lean=True)
    _rob(j)
    j.run()
    snap = _snap(j)
    car = snap.car("c5")
    j._write_car(car, {"current_location": j.cfg.auction_location, "location_type": LOC_AUCTION}, "test", "test")
    snap = _snap(j)
    car = snap.car("c5")
    sam = snap.person("Sam Manager")
    line = pulled.on_final_fail(j, snap, car, sam, ["Mechanical"])
    assert "may need pulling" in line and "Rob decides" in line
    assert pulled.is_pulled(j, "c5", FRI) is None  # never pulled by Jimmy itself
    f = pulled.for_sale(j, FRI, flags=True)
    assert [x["car_id"] for x in f] == ["c5"] and f[0]["reason"] == pulled.AUTO_FINAL
    assert any("may need pulling" in b and car.stock in b for b in texts_to(j, ROB))  # one text, to Rob
    assert not any("PULL FROM THE RUN" in b for b in texts_to(j, BEN))
    snap = _snap(j)
    rob = snap.person("Rob Florig")
    assert [t.group for t in pulled.tasks(j, snap, rob)] == ["Pull from the run?"]
    assert pulled.tasks(j, snap, sam) == []
    html = board.render(j, snap, me=todo.code(j.cfg, "Rob Florig", j.db))
    assert "May need pulling (1)" in html and "may need pulling from 12/18 run" in html
    assert "May need pulling: Failed final check" in html and ">Pull it<" in html
    assert "FLAGGED, may need pulling" in auction.render(j, snap, FRI)
    # Rob pulls it: now it's a pull, Manheim must be told
    msg = pulled.act(j, snap, rob, {"action": "pull_flag", "car": "c5", "sale": FRI.isoformat()})
    assert "is pulled" in msg and "Tell" not in msg
    r = pulled.is_pulled(j, "c5", FRI)
    assert r["by"] == "Rob Florig" and r["reason"] == pulled.AUTO_FINAL and r["manheim"] == pulled.TOLD_NO
    assert pulled.for_sale(j, FRI, flags=True) == []
    j.run()
    assert not any("PULL FROM THE RUN" in b or "Tell Manheim" in b for _, b in j.sms.sent)  # Marc, Dec 22
    assert not any("PULL FROM" in (m["body"] or "") for m in j.db.held())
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
    assert pulled.is_pulled(j, "c6", FRI) is None
    r = pulled.get(j, FRI, "c6")
    assert pulled.is_flag(r) and r["reason"] == pulled.AUTO_MOVED and r["by"] == "Sam Manager" and "1/8" in r["note"]
    # kept on the run: the flag closes and doesn't come back
    assert "stays on" in pulled.keep(j, FRI, "c6", "Sam Manager")
    clock.set(2026, 12, 15, 12)
    j.run()
    assert pulled.for_sale(j, FRI, flags=True) == []


def test_cutoff_flags_cars_not_ready_and_board_starts_over_after_the_sale(make, clock):
    clock.set(2026, 12, 17, 18, 30)  # Thursday after the 6 PM cutoff
    j = make(lean=True)
    j.run()
    assert pulled.for_sale(j, FRI) == []  # flagged, never pulled
    rows = pulled.for_sale(j, FRI, flags=True)
    assert len(rows) > 1 and all(r["by"] == "Jimmy" for r in rows)
    assert {r["reason"] for r in rows} <= {pulled.AUTO_NOT_READY, pulled.AUTO_FINAL}
    # one text for all of them (Ben = escalation owner, no Rob in the fixture); after hours, so it waits in the queue
    flags_texts = [m["body"] for m in j.db.queued() if "may need pulling" in (m.get("body") or "")]
    flags_texts += [b for b in texts_to(j, BEN) if "may need pulling" in b]
    assert len(flags_texts) == 1
    clock.set(2026, 12, 19, 10)  # Saturday: next sale is Tue 12/22
    assert pulled.current_sale(j) == date(2026, 12, 22)
    snap = _snap(j)
    html = board.render(j, snap, me=todo.code(j.cfg, "Sam Manager", j.db))
    assert "Pulled from the 12/22 run" in html and "(0)" in html
    assert "Pulled from 12/18 run" not in html
    rep = pulled.report(j, snap, "", "2026-12-18")
    assert "Fri 12/18 2026" in rep and "0 pulled" in rep and f"<td>{len(rows)}</td></tr>" in rep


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
