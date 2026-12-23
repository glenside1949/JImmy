"""Marc's inspector, Dec 22: find a car on your own list, start checks from the search, the run list one tap away."""
import re
from datetime import date

import pytest

from jimmy import auction, carpage, inspections, listfind, search, todo


@pytest.fixture
def client(make, monkeypatch):
    from fastapi.testclient import TestClient
    from jimmy import app as appmod
    j = make(lean=True)
    j.run()
    monkeypatch.setattr(appmod, "jimmy", j)
    return TestClient(appmod.app), j


def test_words_cover_vin_nicknames_color_and_body(make):
    j = make(lean=True)
    j.k.update_car("c3", {"color": "Grey", "make": "Chevrolet", "model": "Silverado F-150"})
    car = j.k.snapshot().car("c3")
    ws = listfind.words_for(car, "Check-in inspection").split()
    assert {car.stock.lower(), car.vin.lower(), "chevy", "gray", "truck", "f150", "150"} <= set(ws)
    car.source, car.buyer = "Secret Seller", "Ben"
    assert "secret" in listfind.words_for(car) and "secret" not in listfind.words_for(car, team=False)


def test_every_card_can_be_filtered_and_vendors_get_no_run_list(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    sam, shop = snap.person("Sam Manager"), snap.person("Sample Body Shop")
    html = todo.render(j, snap, sam, "/t/x")
    n = len(todo.tasks_for(j, snap, sam))
    assert n and len(re.findall(r"<div class='card[^>]* data-k=", html)) == n
    assert "id=lfq data-all='/t/x/search'" in html and "class=lfrun href='/t/x/auction'" in html
    assert "<button type=button data-g=" in html
    vend = todo.render(j, snap, shop, "/t/v")
    assert "lfrun" not in vend.replace(listfind.CSS, "") and "/t/v/search" not in vend


def test_start_a_check_from_the_search(client):
    c, j = client
    snap = j.k.snapshot()
    sam, dan = snap.person("Sam Manager"), snap.person("Dan Driver")
    snap.car("c1").steps.clear()
    snap.car("c1").checkin_inspection = ""
    assert inspections.start_links(j, snap.car("c1"), sam) == [("Start check-in", "inspect"), ("Skip to final check", "finalcheck")]
    assert inspections.start_links(j, snap.car("c1"), dan) == []
    dan.tags = {"Check In / Final Check": ["All"]}
    card = search.result_card(j, snap.car("c1"), "me1", False, viewer=dan)
    assert "?me=me1#inspect'>Start check-in" in card and "Tap where it is now" in card
    # every place a button points to is on that person's car page
    for car in snap.cars:
        page = carpage.render(j, snap, car, carpage.path(j.cfg, car), dan, "me1")
        for _label, where in inspections.start_links(j, car, dan):
            assert f"id={where}" in page, (car.stock, where)


def test_run_list_is_one_tap_from_every_team_page(client):
    c, j = client
    dan, shop = (todo.code(j.cfg, n, j.db) for n in ("Dan Driver", "Sample Body Shop"))
    car = carpage.path(j.cfg, j.k.snapshot().cars[0])
    link = f"<a class=run href='/t/{dan}/auction'>"
    assert link in c.get(f"{car}?me={dan}").text and link in c.get(f"/t/{dan}/search").text
    run = c.get(f"/t/{dan}/auction")
    assert run.status_code == 200 and link not in run.text and "id=lfq" in run.text and f"?me={dan}'><b>" in run.text
    assert "class=run" not in c.get(f"/t/{shop}/help").text
    assert c.get(f"/t/{shop}/auction").status_code == 404


def test_list_and_run_list_name_the_same_sale_on_sale_day(make, clock):
    clock.set(2026, 12, 18, 9)  # Friday, sale day: the link used to say next week
    j = make()
    snap = j.k.snapshot()
    assert auction.sale_for(j) == date(2026, 12, 18)
    assert "Auction list for Fri 12/18" in todo.render(j, snap, snap.person("Sam Manager"), "/t/x")
    html = auction.render(j, snap, base="/t/x", csv_base="/t/x")
    assert "/t/x/auction?sale=2026-12-22'>Next run" in html


def test_everyone_with_work_has_the_box(make):
    """Marc, Dec 22: a search at the top of everybody's list. Vendors search only their own jobs."""
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    small = 0
    for p in snap.team + snap.vendors:
        n = len(todo.tasks_for(j, snap, p))
        html = todo.render(j, snap, p, "/t/x")
        assert ("id=lfq" in html) == (p.kind == "team" or n > 0), (p.name, n)
        if p.kind == "vendor" and n:
            small += n < 4
            assert "/t/x/search" not in html and html.index("id=lfq") < html.index("data-k=")
    assert small, "the sample has a vendor with only a few jobs"
