"""Every car ends at the auction; Thursday auction list page and texts."""
from datetime import date

from jimmy import auction, carpage, transport
from tests.conftest import texts_to

DAN, SAM, BEN = "+17175550206", "+17175550203", "+17175550201"


def test_auction_list_page(make, clock):
    clock.set(2026, 12, 17, 9)  # Thursday
    j = make()
    j.run()
    snap = j.k.snapshot()
    html = auction.render(j, snap)
    assert "Manheim Auto Auction" in html and "Fri 12/18" in html
    for stock in ("4821", "4790", "4830", "4840"):
        assert stock in html
    assert "4800" not in html  # its sale was last week
    assert "Not ready" in html and "Ready" in html and "window.print()" in html


def test_thursday_texts_preview_then_final_once_each(make, clock):
    clock.set(2026, 12, 17, 9)
    j = make()
    j.run()
    assert not any("auction list" in b for b in texts_to(j, DAN))
    clock.set(2026, 12, 17, 12, 5)
    j.run()
    j.run()
    pre = [b for b in texts_to(j, DAN) if "auction list" in b]
    assert len(pre) == 1 and "/auction" in pre[0] and "NOT ready" in pre[0]
    assert any("auction list" in b for b in texts_to(j, SAM)) and any("auction list" in b for b in texts_to(j, BEN))
    clock.set(2026, 12, 17, 17, 5)
    j.run()
    assert len([b for b in texts_to(j, DAN) if "final auction list" in b]) == 1


def test_no_auction_texts_on_other_days(make, clock):
    clock.set(2026, 12, 16, 13)  # Wednesday
    j = make()
    j.run()
    assert not any("auction list" in b for b in texts_to(j, DAN))


def test_car_page_shows_the_auction_as_last_stop(make):
    j = make()
    j.run()
    snap = j.k.snapshot()
    car = snap.car("c1")
    ls = transport.last_stop(j, car)
    assert ls["to"] == "Manheim Auto Auction" and ls["by"] == date(2026, 12, 17) and ls["state"] == "After recon"
    html = carpage.render(j, snap, car, carpage.path(j.cfg, car))
    assert "Last stop: Manheim Auto Auction" in html and "Thu 12/17" in html


def test_auction_route(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/e.db")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    from jimmy import todo
    c = TestClient(appmod.app)
    J = appmod.jimmy
    assert c.get(f"/t/{todo.code(J.cfg, 'Dan Driver', J.db)}/auction").status_code == 200
    assert c.get(f"/t/{todo.code(J.cfg, 'Sample Body Shop', J.db)}/auction").status_code == 404  # vendors can't
    assert c.get("/t/nope/auction").status_code == 404


def test_auction_list_tracks_the_driver_move(make, clock):
    clock.set(2026, 12, 17, 9)  # Thursday: auction run moves are set up
    j = make()
    j.run()
    snap = j.k.snapshot()
    c5 = snap.car("c5")
    assert auction.move(j, c5)[0].startswith("Move set up")
    j.handle_inbound("sms", DAN, "4830 picked up")
    assert auction.move(j, j.k.snapshot().car("c5"))[0].startswith("Picked up")
    j.handle_inbound("sms", DAN, "4830 delivered")
    c5 = j.k.snapshot().car("c5")
    assert c5.current_location == "Manheim Auto Auction" and auction.move(j, c5)[0].startswith("Delivered")
    html = auction.render(j, j.k.snapshot(), base="/t/x")
    assert "1</b> at the auction" in html and "Move to auction" in html and "your Jimmy list" in html


def test_car_with_no_recon_steps_is_not_ready(make, clock):
    """Marc, Dec 18: every Kintone car with no Recon Steps rows showed as Ready for sale."""
    from jimmy import boardcols
    clock.set(2026, 12, 17, 9)
    j = make()
    snap = j.k.snapshot()
    car = next(c for c in snap.cars if c.status == boardcols.IN_STOCK)
    car.steps = []
    assert not auction.ready(car)
    cols = boardcols.columns(snap)
    assert cols[0][0] == boardcols.NO_STEPS and car in cols[0][1]
    assert all(car not in cars for n, cars in cols if n == boardcols.READY)
    done = next(c for c in snap.cars if c.steps and not c.open_steps())
    assert auction.ready(done)
