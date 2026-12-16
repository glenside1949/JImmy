"""First-time walkthrough (jimmy/onboarding.py): opens once per person, by role, reopens from #tour."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import dashboard, onboarding, todo
from jimmy import help as H


@pytest.fixture
def j(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    return j


def _people(j):
    snap = j.k.snapshot()
    vendor = next(p for p in snap.vendors)
    staff = next(p for p in snap.team if (p.role or "").lower() not in ("owner", "manager"))
    return snap, vendor, staff


def test_to_do_page_tour_by_role_opens_until_done(j):
    snap, vendor, staff = _people(j)
    page = todo.render(j, snap, staff, "/t/y")
    assert "id=tour" in page and "data-auto=1" in page and "This page is your list" in page
    assert "href='#tour'" in page and "/training/team" in page and "data-done='/t/y/tour'" in page
    v = todo.render(j, snap, vendor, "/t/x")
    assert "Estimate and before photos first" in v and "/about/vendors" in v and "data-auto=1" in v
    # shown once: the next page view doesn't pop it up again, even without tapping Skip (Marc, Dec 16)
    page = todo.render(j, snap, staff, "/t/y")
    assert "id=tour" in page and "data-auto=1" not in page  # still there for Show me around, but doesn't pop up
    assert "data-auto=1" not in todo.render(j, snap, vendor, "/t/x")


def test_wording_rules():
    """Marc: VIN (never V-I-N), no phone numbers; vendors see no dollars or pay talk."""
    for kind, steps in onboarding.STEPS.items():
        t = " ".join(a + " " + b for a, b in steps)
        assert "V-I-N" not in t and not re.search(r"\d{3}[ .-]\d{3}[ .-]\d{4}", t)
        assert "Texting is essential" in t or kind == "dashboard"
    v = " ".join(a + " " + b for a, b in onboarding.STEPS["vendors"]).lower()
    assert "$" not in v and "pay" not in v.replace("paper", "")


def test_staff_link_marks_it_done(j):
    snap, _, staff = _people(j)
    code = todo.code(j.cfg, staff.name, j.db)
    app = FastAPI()
    onboarding.register(app, j, lambda c: snap.person(todo.lookup(j.cfg, c, j.db, [p.name for p in snap.team])))
    c = TestClient(app)
    assert c.post(f"/t/{code}/tour").status_code == 204
    assert onboarding.done(j, "team", staff.name)


def test_dashboard_tour_and_help(j):
    for p in j.k.team:
        p.email = p.email or f"{p.name.split()[0].lower()}@example.com"
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    mgr = next(p for p in j.k.team if p.role == "Manager")
    c.post("/dashboard/login", data={"email": mgr.email})
    code = re.search(r"\b(\d{6})\b", j.email.sent[-1][2]).group(1)
    page = c.post("/dashboard/login/verify", data={"email": mgr.email, "code": code}).text  # lands on the dashboard
    assert page.count("id=tour") == 1 and "Welcome to the Jimmy dashboard" in page and "data-auto=1" in page
    my = c.get("/dashboard/my").text  # the to-do page inside the dashboard shows only the dashboard tour
    assert my.count("id=tour") == 1 and "Welcome to the Jimmy dashboard" in my
    assert "data-auto=1" not in my  # only the first page pops it up, never every screen
    for path in ("/dashboard", "/dashboard/help", "/dashboard/map", "/dashboard/about"):
        assert "data-auto=1" not in c.get(path).text, path
    assert "href='#tour'" in c.get("/dashboard/help").text
    assert c.post("/dashboard/tour").status_code == 204


def test_staff_help_page_links_back_to_the_tour(j):
    _, _, staff = _people(j)
    assert "href='/t/y#tour'" in H.help_page_body(j, staff, "/t/y/help", None)
