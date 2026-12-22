"""Dragging a car on the recon board with the saved copy on (savedpages.py): it stays where it was dropped."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import boardcols, dashboard, savedpages
from tests.test_dashboard import sign_in

M = pytest.importorskip("jimmy.boardmove")


def _column(html, title):
    """The cars drawn in one column."""
    sec = next((x for x in re.findall(r"<section class='col.*?</section>", html, re.S)
                if f"data-to='{title}'" in x), "")
    return re.findall(r"data-car=['\"]([^'\"]+)", sec)


def test_a_dragged_car_stays_put_for_everyone(make):
    j = make(lean=True)
    j.run()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.cfg.owner_emails = ["boss@example.com", "other@example.com"]
    app = FastAPI()
    dashboard.register(app, j)
    a, b = (TestClient(app, base_url="https://testserver") for _ in range(2))
    sign_in(j, a, "boss@example.com")
    sign_in(j, b, "other@example.com")
    savedpages.of(j).on = True
    before = a.get("/dashboard").text
    car = j.k.snapshot().car("c1")
    assert "c1" in _column(before, "BodyShop") and "c1" not in _column(before, "Detail")
    r = a.post("/dashboard/move", data={"car": "c1", "to": "Detail", "how": M.FIRST, "was": M.version(car)})
    assert r.status_code == 200 and "now on Detail" in r.text  # followed back to the board
    for html in (r.text, a.get("/dashboard").text, b.get("/dashboard").text):
        assert "c1" in _column(html, "Detail") and "c1" not in _column(html, "BodyShop")
    assert dict((n, [c.id for c in cs]) for n, cs in boardcols.columns(j.k.snapshot()))["Detail"].count("c1") == 1
