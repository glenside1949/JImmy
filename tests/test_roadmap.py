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
    assert roadmap.problems(roadmap.DOC.read_text()) == []


def test_layout_mistakes_are_named():
    ok = roadmap.DOC.read_text()
    first = ITEMS[0].title
    for old, new, says in [
        ("- Status: ", "- Status: Soon ", "Status is"), ("- When: ", "- Whenever: ", "unknown line"),
        ("\n### How it works", "\n### How it wokrs", "unknown heading"), ("Updated: ", "Updated ", "Updated date"),
        (f"## {first}", f"## {ITEMS[1].title}", "same title"), ("\n1. ", "\n1. One\n  more ", "second line"),
    ]:
        assert any(says in p for p in roadmap.problems(ok.replace(old, new, 1))), says
    assert roadmap.problems("") and roadmap.problems("# nothing here")


def test_see_it_links_are_real_pages():
    pages = {path for path, _, _ in dashboard.NAV}
    for e in ITEMS:
        for name, path in e.links:
            assert name and path in pages, (e.title, path)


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


def test_a_merged_change_shows_without_a_release(page, tmp_path, monkeypatch):
    j, get = page
    shipped = roadmap.DOC.read_text()
    new = shipped.replace(f"## {ITEMS[0].title}", "## A brand new idea", 1).replace(
        "- In short: ", "- In short: Fresh <b>words</b>. ", 1)
    assert roadmap.publish(j, new, "abc123") == (True, [])
    t = get("/dashboard/settings/roadmap").text
    assert "A brand new idea" in t and "Fresh &lt;b&gt;words&lt;/b&gt;" in t
    assert roadmap.publish(j, new) == (False, [])  # the nightly send of the same text changes nothing
    from jimmy import help as help_
    assert "A brand new idea" in help_.docs_text(True) and "A brand new idea" not in help_.docs_text(False)
    # a mistyped file is refused and the page stays as it was
    changed, wrong = roadmap.publish(j, new.replace("- Status: ", "- Status: Soon ", 1))
    assert not changed and wrong
    assert "A brand new idea" in get("/dashboard/settings/roadmap").text
    # nothing readable saved, or no database: the copy that shipped
    j.db.put(roadmap.KEY, "garbage")
    assert roadmap.text() == shipped
    monkeypatch.setattr(roadmap, "_db", None)
    assert roadmap.text() == shipped
    help_.forget_docs()


def test_no_link_to_a_page_this_version_does_not_have(page):
    j, get = page
    e = next(e for e in ITEMS if e.links)
    name, path = e.links[0]
    assert roadmap.publish(j, roadmap.DOC.read_text().replace(f"= {path}", "= /not-here-yet", 1))[0]
    r = get("/dashboard/settings/roadmap")
    assert r.status_code == 200 and "not-here-yet" not in r.text


def test_github_sends_it_with_the_admin_token(tmp_path, monkeypatch):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/r.db")
    monkeypatch.setenv("JIMMY_ADMIN_TOKEN", "secret")
    import importlib
    import jimmy.app as appmod
    importlib.reload(appmod)
    c, h = TestClient(appmod.app), {"x-admin-token": "secret"}
    new = roadmap.DOC.read_text().replace(f"## {ITEMS[0].title}", "## A brand new idea", 1)
    from jimmy import readonly
    assert "/admin/roadmap" in readonly.POST_ALLOWED  # it only changes Jimmy's own database
    assert c.post("/admin/roadmap", json={"text": new}).status_code == 403
    assert c.post("/admin/roadmap", json={"text": "junk"}, headers=h).status_code == 422
    assert c.post("/admin/roadmap", json={"text": new}, headers=h).json() == {"ok": True, "changed": True}
    assert "A brand new idea" in c.get("/about").text or not ITEMS[0].fields.get("Public line")


def test_the_sender_retries_and_waits_for_the_first_release(monkeypatch):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("pubroad", Path(roadmap.DOC).parent.parent / "scripts" / "publish_roadmap.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    for answers, want, calls in [([(200, "ok")], 0, 1), ([(502, ""), (0, ""), (200, "ok")], 0, 3), ([(404, "")], 0, 1),
                                 ([(422, "bad")], 1, 1), ([(403, "")], 1, 1), ([(500, "")] * 4, 1, 4)]:
        left = list(answers)
        monkeypatch.setattr(m, "send", lambda: left.pop(0))
        assert m.main() == want and len(answers) - len(left) == calls
