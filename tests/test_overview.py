"""What Jimmy does (jimmy/overview.py): public team and vendor versions, the dashboard page, and the links to it."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import help as H
from jimmy import overview, todo, welcome


@pytest.fixture
def site(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    app = FastAPI()
    overview.register(app, j)
    return j, TestClient(app)


def _text(html: str) -> str:
    return re.sub(r"<[^>]+>", " ", re.sub(r"<(style|script)>.*?</\1>", "", html, flags=re.S))


def test_public_pages(site):
    j, c = site
    team = c.get("/about")
    assert team.status_code == 200 and "What Jimmy does" in team.text
    for name, _, _, _ in [f for _, _, _, items in overview.SECTIONS for f in items]:
        assert overview.escape(name) in team.text
    for must in ("Arbitration", "walkaround video", "Test mode and pilot list", "Vendor job status", "HEIC",
                 "Texting is essential", "Coming next", "Settings"):
        assert must in team.text
    assert "/dashboard/" not in team.text  # staff don't sign in
    vend = c.get("/about/vendors")
    assert vend.status_code == 200 and "for vendors" in vend.text
    assert "/training/vendors" in vend.text


def test_wording_rules(site):
    """Marc: say VIN (never V-I-N), no phone numbers, and the vendor version has no dollars or pay pitch."""
    _, c = site
    for path in ("/about", "/about/vendors"):
        t = _text(c.get(path).text)
        assert "V-I-N" not in t
        assert not re.search(r"\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}", t), path
    v = _text(c.get("/about/vendors").text)
    assert "$" not in v
    for word in ("NET15", "Ready to Pay", "paid", "faster pay", "Pay By", "price book", "other vendors' names"):
        assert word.lower() not in v.lower(), word
    assert "Owner home" not in v and "Underwater" not in v and "Arbitration" not in v


def test_dashboard_page_links_and_menu(make):
    from jimmy import dashboard
    assert ("/about", "What Jimmy does", False) in dict(dashboard.MENU)["Help"]
    b = overview.body("team", dash=True)
    assert "href='/dashboard/arbitration'" in b and "href='/dashboard/pilot'" in b


def test_linked_from_lists_help_training_and_welcome(site):
    j, c = site
    snap = j.k.snapshot()
    vendor = next(p for p in snap.vendors)
    staff = next(p for p in snap.team if (p.role or "").lower() not in ("owner", "manager"))
    assert "/about/vendors" in todo.render(j, snap, vendor, "/t/x")
    page = todo.render(j, snap, staff, "/t/y")
    assert "href='/about'" in page and "/about/vendors" not in page
    assert "/dashboard/about" in H.help_page_body(j, staff, "/dashboard/help", None)
    assert "href='/about'" in H.help_page_body(j, staff, "/t/y/help", None)
    _, text, html = welcome.compose(j, vendor)
    assert "https://jimmy.example.com/about/vendors" in text and "/about/vendors" in html
    _, text, _ = welcome.compose(j, staff)
    assert "https://jimmy.example.com/about\n" in text
    from jimmy import training
    app = FastAPI()
    training.register(app, j)
    tc = TestClient(app)
    assert "href='/about'" in tc.get("/training").text
    assert "/about/vendors" in tc.get("/training/vendors").text


def test_dashboard_page_for_a_manager(make, monkeypatch):
    from jimmy import dashboard
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    for p in j.k.team:
        p.email = p.email or f"{p.name.split()[0].lower()}@example.com"
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    assert c.get("/dashboard/about", follow_redirects=False).status_code == 303  # sign in first
    mgr = next(p for p in j.k.team if p.role == "Manager")
    c.post("/dashboard/login", data={"email": mgr.email})
    code = re.search(r"\b(\d{6})\b", j.email.sent[-1][2]).group(1)
    c.post("/dashboard/login/verify", data={"email": mgr.email, "code": code})
    page = c.get("/dashboard/about").text
    assert "What Jimmy does" in page and "href='/dashboard/arbitration'" in page and "href='/about/vendors'" in page
    assert "href='/dashboard/about'" in c.get("/dashboard/help").text


def test_videos_link_at_the_top(site, make):
    """Marc, Dec 16: the videos should be a link at the top, opening the training page."""
    j, c = site
    team = c.get("/about").text
    top = team[:team.index("class=lead")]
    assert "href='/training'" in top
    vend = c.get("/about/vendors").text
    top = vend[:vend.index("class=lead")]
    assert "href='/training/vendors'" in top and "href='/training'" not in top and "/training/team" not in top
    snap = j.k.snapshot()
    vendor = next(p for p in snap.vendors)
    staff = next(p for p in snap.team if (p.role or "").lower() not in ("owner", "manager"))
    page = todo.render(j, snap, staff, "/t/y")
    assert "class=vtop" in page and page.index("class=vtop") < page.index("Show me around")
    assert re.search(r"class=vtop[^>]*><a href='/training'", page)
    v = todo.render(j, snap, vendor, "/t/x")
    assert re.search(r"class=vtop[^>]*><a href='/training/vendors'", v) and v.index("class=vtop") < v.index("Show me around")
