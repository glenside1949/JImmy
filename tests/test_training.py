"""Training videos (jimmy/training.py): public pages, files, and the links in welcome, to-do pages and Help."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import help as H
from jimmy import todo, training, welcome


@pytest.fixture
def site(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    app = FastAPI()
    training.register(app, j)
    return j, TestClient(app)


def test_pages_and_files_are_public(site):
    j, c = site
    for kind in ("team", "vendors"):
        r = c.get(f"/training/{kind}")
        assert r.status_code == 200 and training.VIDEOS[kind]["title"] in r.text
        assert f"/training/{kind}.mp4" in r.text and f"/training/{kind}.vtt" in r.text
        v = c.get(f"/training/{kind}.mp4", headers={"Range": "bytes=0-99"})
        assert v.status_code == 206 and len(v.content) == 100 and v.headers["content-type"] == "video/mp4"
        assert c.get(f"/training/{kind}.vtt").text.startswith("WEBVTT")
        assert c.get(f"/training/{kind}.jpg").headers["content-type"] == "image/jpeg"
        assert "Step-by-step guide" in r.text and training.GUIDE[kind][0][0] in r.text
    assert c.get("/training/nope").status_code == 404
    assert c.get("/training/team.py").status_code == 404
    assert c.get("/training/..%2Fapp.py").status_code == 404
    both = c.get("/training")
    assert both.status_code == 200 and "Team training" in both.text and "Vendor training" in both.text
    assert "/training/team.mp4" in both.text and "/training/vendors.mp4" in both.text
    assert both.text.count("Step-by-step guide") == 2


def test_welcome_links_the_right_video(site):
    j, _ = site
    snap = j.k.snapshot()
    vendor = next(p for p in snap.vendors)
    staff = next(p for p in snap.team if (p.role or "").lower() not in ("owner", "manager"))
    _, text, html = welcome.compose(j, vendor)
    assert "https://jimmy.example.com/training/vendors" in text and "/training/vendors.jpg" in html
    _, text, html = welcome.compose(j, staff)
    assert "https://jimmy.example.com/training/team" in text and "/training/vendors" not in html


def test_to_do_pages_and_help_show_the_video(site):
    j, _ = site
    snap = j.k.snapshot()
    vendor = next(p for p in snap.vendors)
    staff = next(p for p in snap.team if (p.role or "").lower() not in ("owner", "manager"))
    page = todo.render(j, snap, vendor, "/t/x")
    assert "/training/vendors" in page and "Need help?" not in page
    page = todo.render(j, snap, staff, "/t/y")
    assert "/training/team" in page and "Watch the" in page  # the card and the line in the Help box
    dash = H.help_page_body(j, staff, "/dashboard/help", None)
    assert "Training videos" in dash and "Team training" in dash and "Vendor training" in dash and "/training/team.jpg" in dash and "/training/vendors.jpg" in dash
    mine = H.help_page_body(j, staff, "/t/y/help", None)
    assert "/training/team.jpg" in mine and "/training/vendors" not in mine
    assert "video" in H._fake_answer("is there a training video?").lower()
