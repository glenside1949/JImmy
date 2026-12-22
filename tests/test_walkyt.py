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
    assert walkyt.title(car) == "4999- 2019 Honda Accord EX"
    assert walkyt.playlist_name(date(2026, 12, 22)) == "12-22-26 Glenside Manheim Auto Auction Run List"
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


# ---- Jimmy posts them itself ------------------------------------------------------------------
class _Raw:
    def __init__(self, b):
        self.b = b

    def read(self, *a):
        b, self.b = self.b, b""
        return b


def _auto_setup(make, monkeypatch, privacy="unlisted"):
    from jimmy import youtube

    from .test_youtube import FakeYouTube, Resp
    j, cid = _setup(make)
    car = _passed(j, cid)
    j.cfg.youtube_client_id, j.cfg.youtube_client_secret = "cid", "secret"
    j.db.put(youtube.K_TOKEN, "rt-1")
    youtube._token_cache.clear()

    class Fake(FakeYouTube):
        def __init__(self):
            super().__init__(upload_privacy=privacy)
            self.playlists, self.items = {"PLold": "12-18-26 Glenside Manheim Auto Auction Run List"}, []

        def request(self, method, url, params=None, headers=None, data=None, json=None, timeout=None):  # noqa: A002
            import json as J
            if url.endswith("/playlists") and method == "GET":
                self.calls.append((method, url, dict(params or {})))
                return Resp(200, {"items": [{"id": k, "snippet": {"title": v}} for k, v in self.playlists.items()]})
            if url.endswith("/playlists") and method == "POST":
                self.calls.append((method, url, {}))
                pid = f"PL{len(self.playlists)}"
                self.playlists[pid] = J.loads(data)["snippet"]["title"]
                return Resp(200, {"id": pid})
            if url.endswith("/playlistItems") and method == "POST":
                b = J.loads(data)["snippet"]
                self.items.append((b["playlistId"], b["resourceId"]["videoId"]))
                return Resp(200, {"id": "pi"})
            return super().request(method, url, params=params, headers=headers, data=data, json=json)

        def get(self, url, stream=False, timeout=None):
            r = Resp(200, {}, {"Content-Length": "5"})
            r.raw, r.close = _Raw(b"video"), (lambda: None)
            return r

    fake = Fake()
    monkeypatch.setattr(youtube, "requests", type("R", (), {"post": fake.post, "put": fake.put, "request": fake.request,
                                                            "get": fake.get, "RequestException": Exception}))
    monkeypatch.setattr(walkyt, "download", lambda j_, uid: {"status": "ready", "url": "https://cf.example/x.mp4", "pct": 100})
    monkeypatch.setattr(walkyt, "sale_of_car", lambda j_, c: date(2026, 12, 22))
    return j, cid, car, fake


def test_jimmy_posts_passing_walkaround_into_the_sales_playlist(make, monkeypatch):
    j, cid, car, fake = _auto_setup(make, monkeypatch)
    r = walkyt.auto(j)
    assert r["uploaded"] == ["4999"] and not r["error"]
    vid = walkyt.links(j)[cid]["video_id"]
    assert fake.videos[vid]["title"] == "4999- 2019 Honda Accord EX" and fake.videos[vid]["privacy"] == "unlisted"
    assert "12-22-26 Glenside Manheim Auto Auction Run List" in fake.playlists.values()
    pid = next(k for k, v in fake.playlists.items() if v.startswith("12-22-26"))
    assert fake.items == [(pid, vid)]
    code, html = __import__("jimmy.walkaround", fromlist=["page"]).page(j, "4999")
    assert f"youtu.be/{vid}" in html
    # next hour: nothing new
    r = walkyt.auto(j)
    assert r["uploaded"] == [] and r["playlisted"] == [] and len(fake.items) == 1
    # the car moves to the next sale: same video, added to that sale's playlist (made once)
    monkeypatch.setattr(walkyt, "sale_of_car", lambda j_, c: date(2026, 12, 29))
    r = walkyt.auto(j)
    assert r["uploaded"] == [] and r["playlisted"] == ["4999"]
    assert "12-29-26 Glenside Manheim Auto Auction Run List" in fake.playlists.values()


def test_existing_playlist_is_used_and_hand_links_are_not_uploaded_again(make, monkeypatch):
    j, cid, car, fake = _auto_setup(make, monkeypatch)
    fake.playlists["PLmarc"] = "12-22-26 Glenside Manheim Auto Auction Run List"
    walkyt.save_links(j, [car], "4999 https://youtu.be/hand12345", "Marc")
    r = walkyt.auto(j)
    assert r["uploaded"] == [] and r["playlisted"] == ["4999"]
    assert fake.items == [("PLmarc", "hand12345")] and len(fake.playlists) == 2


def test_private_until_googles_review_pauses(make, monkeypatch):
    from jimmy import youtube
    j, cid, car, fake = _auto_setup(make, monkeypatch, privacy="private")
    r = walkyt.auto(j)
    assert "review" in r["error"] and walkyt.links(j) == {} and fake.videos == {}
    assert youtube.paused(j) and walkyt.auto(j)["error"].startswith("paused")


def test_off_switch_and_not_connected(make, monkeypatch):
    j, cid, car, fake = _auto_setup(make, monkeypatch)
    j.db.put(walkyt.K_AUTO, "off")
    assert walkyt.auto(j)["error"] == "turned off" and fake.calls == []
