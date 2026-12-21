"""Car walkaround videos onto YouTube by hand (jimmy/walkyt.py, Marc Dec 21): only the full video of a
passing final check, MP4 download named for YouTube, links pasted back onto the car."""
import csv
import io
from datetime import date

from jimmy import auction, inspections as I, walkaround as W, walkyt

from .test_inspections import _form, _ok
from .test_walkaround import UID, _setup


def _passed(j, cid):
    snap = j.k.snapshot()
    car, fran = snap.car(cid), snap.person("Fran Final")
    W.start(j, car, fran.name, 10_000_000, "walk.mov")
    ok, _ = I.save(j, snap, car, fran, I.FINAL, _form(**_ok(j, cid), video_uid=UID), {})
    assert ok
    return j.k.snapshot().car(cid)


def test_only_a_passing_final_checks_full_video(make):
    j, cid = _setup(make)
    car = j.k.snapshot().car(cid)
    assert walkyt.check(j, car) == (None, "No walkaround video in Jimmy yet")
    car = _passed(j, cid)
    r, why = walkyt.check(j, car)
    assert r["ref"] == UID and why == ""
    assert walkyt.title(car) == "2019 Honda Accord EX - Stock 4999 - Glenside Auto Sales"
    # a later failed final check (the smoke clip kind of day): skipped
    snap = j.k.snapshot()
    ok, msg = I.save(j, snap, snap.car(cid), snap.person("Fran Final"), I.FINAL, _form(["mechanical"], **_ok(j, cid)),
                     {"p_mechanical": [(b"\xff\xd8 jpg", "image/jpeg")]})
    assert ok, msg
    assert walkyt.check(j, j.k.snapshot().car(cid)) == (None, "Its last final check failed")


def test_youtube_link_already_is_skipped(make):
    j, cid = _setup(make)
    snap = j.k.snapshot()
    I.save(j, snap, snap.car(cid), snap.person("Fran Final"), I.FINAL, _form(**_ok(j, cid), video="https://youtu.be/dQw4w9WgXcQ"), {})
    assert walkyt.check(j, j.k.snapshot().car(cid))[1] == "Its walkaround is a YouTube link already"


def test_paste_links_puts_them_on_the_buyer_page_and_csv(make):
    j, cid = _setup(make)
    car = _passed(j, cid)
    msg = walkyt.save_links(j, [car], "2019 Honda Accord EX - Stock 4999 - Glenside Auto Sales https://youtu.be/Abc123_-x\n"
                                      "junk line", "Marc")
    assert msg.startswith("Saved 1 YouTube link (4999)") and "junk line" in msg
    assert walkyt.link_for(j, cid) == "https://youtu.be/Abc123_-x"
    code, html = W.page(j, "4999")
    assert code == 200 and "Also on YouTube" in html and "youtu.be/Abc123_-x" in html
    rows = list(csv.reader(io.StringIO(W.csv_for(j, [car]))))
    assert rows[1][-1] == "https://youtu.be/Abc123_-x"
    page = walkyt.body(j, [car], date(2026, 12, 22))
    assert "Download MP4" in page and "youtu.be/Abc123_-x" in page and "1</b> on YouTube" in page
    assert walkyt.parse_id("https://www.youtube.com/watch?v=Zz9abcdef&t=3") == "Zz9abcdef"
    assert walkyt.parse_id("https://studio.youtube.com/video/Qq1234567/edit") == "Qq1234567"


def test_mp4_route_owner_only_and_waits_for_cloudflare(make, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from jimmy import dashboard

    from .test_dashboard import sign_in
    j, cid = _setup(make)
    _passed(j, cid)
    j.cfg.owner_emails = ["boss@example.com"]
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    assert c.get(f"/dashboard/walkaround/{cid}/mp4", follow_redirects=False).status_code == 303  # sign in first
    sign_in(j, c, "boss@example.com")
    monkeypatch.setattr(walkyt, "download", lambda j_, uid: {"status": "inprogress", "url": "", "pct": 40})
    r = c.get(f"/dashboard/walkaround/{cid}/mp4")
    assert r.status_code == 200 and "40% done" in r.text and "refresh" in r.text
    page = c.get("/dashboard/auction/youtube?sale=2026-12-22").text
    assert "Walkaround videos for YouTube" in page
    r = c.post("/dashboard/auction/youtube?sale=2026-12-22", data={"action": "links", "links": "4999 https://youtu.be/xyz12345"},
               follow_redirects=False)
    assert r.status_code == 303
