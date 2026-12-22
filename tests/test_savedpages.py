"""The recon board and Owner home open from a copy worked out in the background (Marc, Dec 22)."""
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import board, dashboard, owner, savedpages
from jimmy.util import utcnow

from .test_dashboard import sign_in


@pytest.fixture
def site(make, monkeypatch):
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.cfg.owner_emails = ["boss@example.com"]
    n = []
    for mod, name in ((board, "board"), (owner, "home")):
        def counted(*a, _real=mod.render, _name=name, **kw):  # noqa: ANN002, ANN003, ANN202
            n.append(_name)
            return _real(*a, **kw)
        monkeypatch.setattr(mod, "render", counted)
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    sign_in(j, c, "boss@example.com")
    savedpages.of(j).on = True
    n.clear()
    return j, c, n


@pytest.mark.parametrize("path,name", [("/dashboard", "board"), ("/dashboard/home", "home")])
def test_opening_the_page_uses_the_saved_copy(site, path, name):
    j, c, n = site
    a, b = c.get(path), c.get(path)
    assert a.status_code == b.status_code == 200 and n == [name]
    assert "Updated " in b.text and f"{path}?refresh=1" in b.text
    assert savedpages.ME not in b.text


def test_the_board_links_are_the_viewers_own(site):
    j, c, n = site
    savedpages.of(j).work_out("board")
    r = c.get("/dashboard").text
    assert "/dashboard/car/" in r and "?me=" not in r and "SAVEDPAGE" not in r
    assert n == ["board"]


def test_refresh_and_a_change_on_the_board_work_it_out_again(site):
    j, c, n = site
    c.get("/dashboard")
    r = c.get("/dashboard?refresh=1", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/dashboard" and len(n) == 2
    r = c.get("/dashboard?msg=Pulled <4821>")
    assert len(n) == 3 and "Pulled &lt;4821&gt;" in r.text
    assert "Pulled" not in c.get("/dashboard").text.split("<h3>")[0].split("class=upd")[1].split("Pulled from")[0]


def test_one_location_is_still_worked_out_live(site):
    j, c, n = site
    c.get("/dashboard")
    assert c.get("/dashboard?loc=Not set").status_code == 200 and len(n) == 2


def test_after_a_restart_the_stored_copy_opens(site):
    j, c, n = site
    c.get("/dashboard/home")
    j._saved_pages = None
    savedpages.of(j).on = True
    assert c.get("/dashboard/home").status_code == 200 and n == ["home"]


def test_an_old_copy_is_never_shown(site):
    j, c, n = site
    c.get("/dashboard/home")
    s = savedpages.of(j)
    s._kept["home"] = (utcnow() - timedelta(hours=1), "<main>old</main>")
    assert "<main>old" not in c.get("/dashboard/home").text and len(n) == 2


def test_the_background_work_keeps_going_after_a_failure(site, monkeypatch):
    j, c, n = site
    turns = iter([False, False, True])

    def bad(_j):  # noqa: ANN001, ANN202
        raise RuntimeError("Kintone down")
    monkeypatch.setitem(savedpages.PAGES, "board", bad)
    savedpages.of(j).loop(lambda s: next(turns))
    assert n == ["home", "home"]
    assert len(j.db.events("saved_page_failed")) == 2
    assert not j.db.events("owner_home_opened") and not j.db.events("board_opened")  # nobody opened them


def test_only_owners_see_owner_home(site):
    j, c, n = site
    c.get("/dashboard/home")
    assert TestClient(c.app, base_url="https://testserver").get("/dashboard/home", follow_redirects=False).status_code == 303


def test_the_web_service_starts_it():
    import jimmy.app as web
    with TestClient(web.app) as c:
        assert savedpages.of(web.jimmy).on and c.get("/health").status_code == 200
    assert not savedpages.of(web.jimmy).on
