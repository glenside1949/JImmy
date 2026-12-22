"""TV recon board (Marc, Dec 16): a public full-screen board for the owners' TV, by secret link, in Settings."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import dashboard, tv

from .test_dashboard import sign_in


@pytest.fixture
def site(make):
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.cfg.owner_emails = ["boss@example.com"]
    app = FastAPI()
    dashboard.register(app, j)
    return j, TestClient(app, base_url="https://testserver")


def _path(j):
    return "/tv/" + tv.token(j)


def test_off_until_an_owner_turns_it_on(site):
    j, c = site
    assert not tv.is_on(j) and tv.link(j) == ""
    assert c.get("/tv/").status_code == 404
    assert c.get("/tv/anything").status_code == 404
    assert c.get("/tv/x?part=1").status_code == 404


def test_owner_turns_on_new_link_and_off_in_settings(site):
    j, c = site
    sign_in(j, c, "boss@example.com")
    home = c.get("/dashboard/settings").text
    assert "TV recon board" in home and "/dashboard/settings/tv" in home
    page = c.get("/dashboard/settings/tv").text
    assert "Turn on and make a link" in page
    ref = {"referer": "https://testserver/dashboard/settings/tv"}
    r = c.post("/dashboard/owner", data={"action": "tv_on"}, headers=ref, follow_redirects=False)
    assert r.headers["location"].startswith("/dashboard/settings/tv?msg=") and r.headers["location"].endswith("#tv")
    first = tv.token(j)
    assert len(first) >= 20
    page = c.get("/dashboard/settings/tv").text
    assert "New link" in page and "Turn off" in page and first in page
    c2 = TestClient(c.app, base_url="https://testserver")  # the TV: no cookie, no sign-in
    r = c2.get("/tv/" + first)
    assert r.status_code == 200 and "Recon board" in r.text
    assert r.headers["cache-control"] == "no-store" and "noindex" in r.headers["x-robots-tag"]
    c.post("/dashboard/owner", data={"action": "tv_new"}, headers=ref)
    assert tv.token(j) != first and c2.get("/tv/" + first).status_code == 404  # old link dead at once
    assert c2.get(_path(j)).status_code == 200
    c.post("/dashboard/owner", data={"action": "tv_off"}, headers=ref)
    assert not tv.is_on(j) and c2.get("/tv/" + first).status_code == 404
    kinds = [e["kind"] for e in j.db.events()]
    assert {"tv_link_on", "tv_link_new", "tv_link_off", "tv_board_opened"} <= set(kinds)


def test_managers_and_strangers_cannot_change_it(site, make):
    j, c = site
    r = c.post("/dashboard/owner", data={"action": "tv_on"}, follow_redirects=False)
    assert r.status_code == 303 and "/dashboard/login" in r.headers["location"]
    assert not tv.is_on(j)


def test_board_content_and_no_sensitive_data(site):
    j, c = site
    tv.new_link(j, "Marc")
    snap = j.k.snapshot()
    r = c.get(_path(j))
    html = r.text
    for words in ("cars in recon", "off track", "ready 12/18", "not at auction yet", "waiting on us", "days in stock",
                  "days to sale", "Off track", "auction", "Vendors waiting on us", "Top priorities right now"):
        assert words in html, words
    assert "$" not in re.sub(r"<script.*?</script>", "", html, flags=re.S)  # no dollars by default
    for car in snap.cars:
        assert car.vin not in html or car.vin == car.stock
    for p in snap.team + snap.vendors:
        if p.mobile:
            assert p.mobile not in html
        if p.email:
            assert p.email not in html
    assert "<a " not in html and "<form" not in html  # nothing to click or change
    part = c.get(_path(j) + "?part=1").text
    assert "class='tiles" in part and "<html" not in part


def test_dollar_totals_only_when_owner_turns_them_on(site):
    j, c = site
    sign_in(j, c, "boss@example.com")
    c.post("/dashboard/owner", data={"action": "tv_on"})
    c.post("/dashboard/owner", data={"action": "tv_money", "on": "1"})
    assert tv.money_on(j)
    html = c.get(_path(j)).text
    assert "cost per day" in html and "$" in html
    c.post("/dashboard/owner", data={"action": "tv_money"})
    assert not tv.money_on(j) and "cost per day" not in c.get(_path(j)).text


def test_no_money_strips_amounts():
    assert tv._no_money("Approve $1,240 estimate") == "Approve estimate"
    assert tv._no_money("Body ($480)") == "Body"


def test_works_in_read_only_mode(site):
    j, c = site
    j.cfg.read_only = True
    tv.new_link(j, "Marc")
    assert c.get(_path(j)).status_code == 200


def test_priority_titles_drop_vin_and_repeat_car():
    from types import SimpleNamespace
    car = SimpleNamespace(stock="4913", year="2016", make="Toyota", model="RAV4")
    assert tv._plain("Late: 2016 Toyota RAV4, stock 4913, VIN ..004913", car) == "Late: Toyota RAV4"
    assert "VIN" not in tv._plain("Body estimate for VIN ..ABC123", None)


def test_not_at_auction_tile_matches_the_recon_board(site):
    """Marc, Dec 22: the TV shows the recon board's "not at auction yet" tile. No link: the TV isn't signed in."""
    from jimmy import notthere
    j, _ = site
    snap = j.k.snapshot()
    d = notthere.split(j, snap)
    html = tv.body(j, snap)
    assert f"<b>{len(d['away'])}</b><span>not at auction yet</span><small>{len(d['due'])} due for 12/18" in html
    assert "auction/missing" not in html
    for c in d["due"]:
        j.k.update_car(c.id, {"current_location": j.cfg.auction_location, "location_type": "Auction"})
    assert "<div class='tile good'><b>0</b><span>not at auction yet" in tv.body(j, j.k.snapshot())


def test_boards_show_the_sale_by_date_only(site, clock):
    """Marc, Dec 22: "the sale it today and the board say Friday. It should just have the date"."""
    from datetime import date

    from jimmy import board
    j, _ = site
    clock.set(2026, 12, 22, 8)  # the sale moved from Fri 12/25
    j.k.update_car(j.k.snapshot().cars[0].id, {"target_sale": date(2026, 12, 25)})
    snap = j.k.snapshot()
    html = tv.body(j, snap)
    for words in ("ready 12/22", "due for 12/22", "12/22 auction", "done by Mon 6 PM"):
        assert words in html, words
    page = board.render(j, snap, me="x")
    for words in ("Pulled from the 12/22 run", "due for 12/22", "12/22: 1 car"):
        assert words in page, words
    for h in (html, page):
        assert not re.findall(r"[^<>]{0,40}Fri 12/2[^<>]{0,20}", h) and "12/25" not in h


def test_need_a_cr_matches_the_cr_tracker(site):
    """Marc, Dec 22: cars needing a CR for this week's auction, on the recon board and the TV."""
    from jimmy import board, crtrack, pulled
    j, c = site
    snap = j.k.snapshot()
    sale, todo = crtrack.next_todo(j, snap)
    d = crtrack.for_sale(j, snap, pulled.current_sale(j))
    assert d["todo"] == len(todo) > 0 and "no CR" in d["why"]
    assert f"<b>{d['todo']}</b><span>need a CR</span><small>for 12/18" in tv.body(j, snap)
    shared = board.render(j, snap)
    assert f"<b>{d['todo']}</b>need a CR" in shared and "/dashboard/crs" not in shared  # no sign-in: no link
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard").text
    assert f"/dashboard/crs/list?status=todo&amp;run={sale.isoformat()}'><b>{d['todo']}</b>" in page
    row = next(r for r in todo)
    j.db.put(crtrack.KEY + row.car.id, '{"mark": {"kind": "skip", "by": "Marc"}}')
    assert crtrack.for_sale(j, snap, sale)["todo"] == d["todo"] - 1
