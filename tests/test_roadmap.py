"""Settings > Roadmap (jimmy/roadmap.py): docs/roadmap.md is laid out right, and the pages are drawn from it."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import dashboard, overview, roadmap, settingshome

DATE, ITEMS = roadmap.load()


@pytest.fixture
def page(make, monkeypatch):
    monkeypatch.setenv("JIMMY_OWNER_EMAILS", "marc@example.com")
    j = make()
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")

    def get(path, email="marc@example.com"):
        c.cookies.clear()
        c.cookies.set(dashboard.COOKIE, dashboard.cookie_for(j, email))
        return c.get(path, follow_redirects=False)
    return j, get


def test_the_file_is_laid_out_right():
    """A mistyped line would quietly drop off the page, so every item must have its parts."""
    assert re.fullmatch(r"[A-Z][a-z]+ \d{1,2}, \d{4}", DATE)
    assert ITEMS and len({e.slug for e in ITEMS}) == len(ITEMS)
    for e in ITEMS:
        assert e.status in roadmap.STATUSES, e.title
        assert set(e.fields) <= set(roadmap.FIELDS), e.title
        for f in ("When", "Asked by", "In short", "Who uses it"):
            assert e.fields.get(f), (e.title, f)
        assert set(e.parts) <= set(roadmap.PARTS), e.title
        assert len(e.parts[roadmap.HOW]) >= 3, e.title
        if e.status == roadmap.PLANNED:
            assert not e.links and roadmap.SO_FAR not in e.parts, e.title
        else:
            assert e.links, e.title
        if e.status == roadmap.PARTLY:
            assert e.parts[roadmap.SO_FAR], e.title


def test_see_it_links_are_real_pages():
    pages = {path for path, _, _ in dashboard.NAV}
    for e in ITEMS:
        for name, path in e.links:
            assert name and path in pages, (e.title, path)


def test_wrapped_list_lines_are_not_cut_off():
    """The page shows one line per step, so a step or question can't run onto a second line in the file."""
    part = ""
    for line in roadmap.DOC.read_text().split("\n## ", 1)[1].splitlines():
        if line.startswith(("## ", "### ")):
            part = line
        elif part != f"### {roadmap.NOTES}":
            assert not line.startswith(" "), line


def test_owner_sees_every_item(page):
    _, page = page
    r = page("/dashboard/settings/roadmap")
    assert r.status_code == 200
    t = r.text
    for e in ITEMS:
        assert roadmap.escape(e.title) in t and f"id={e.slug}" in t
        for step in e.parts[roadmap.HOW] + e.parts.get(roadmap.DECIDE, []):
            assert roadmap.escape(step) in t
    assert "PR 221" not in t and roadmap.NOTES not in t  # build notes stay in the file
    assert "/training/roadmap" in t
    assert "/dashboard/settings/roadmap" in page("/dashboard/settings").text


def test_owners_only(page):
    menu = dict(dashboard.MENU)["Settings"]
    assert ("/settings/roadmap", "Roadmap", True) in menu
    assert all(it.owner for it in settingshome.BY_KEY["roadmap"].items)
    j, get = page
    from types import SimpleNamespace as N
    mgr = dashboard.User("m@x.com", N(name="Max", role="Manager"), "Manager", True, prompt=False)
    assert "/settings/roadmap" not in settingshome.home(j, j.k.snapshot(), mgr)
    row = next(r for r in dashboard.allowed_list(j, j.k.snapshot()) if r["role"] == "Manager" and r["email"])
    assert get("/dashboard/settings/roadmap", row["email"]).status_code == 404


def test_coming_next_is_drawn_from_it_without_owner_only_plans():
    names = [t for t, _ in roadmap.coming()]
    assert "After-sale review" in names
    html = overview.public_page("team")
    for t, d in roadmap.coming():
        assert overview.escape(t) in html and overview.escape(d) in html
    assert "financials" not in html.lower()
    assert "Cost review and estimates" not in names  # built, so no longer coming
