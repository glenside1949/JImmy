"""Training video watch stats (Marc, Dec 21): plays, how far, who; Reports > Training video views (owners)."""
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import dashboard, todo, training, watchstats as W, welcome
from tests.test_dashboard import sign_in, site  # noqa: F401


def _app(j):
    app = FastAPI()
    dashboard.register(app, j)
    training.register(app, j)
    W.register(app, j)

    @app.get("/t/{c}")
    def my_list(c: str) -> str:  # stands in for the to-do page (app.py)
        return "list"
    return app, TestClient(app, base_url="https://testserver")


def _send(c, **note):
    return c.post("/training/watch", content=json.dumps(note), headers={"content-type": "text/plain"})


def test_pages_get_the_script_and_files_do_not(site):
    j, _, _ = site
    _, c = _app(j)
    for p in ("/training", "/training/vendors"):
        assert "/training/watch" in c.get(p).text
    assert "/training/watch" not in c.get("/training/vendors.vtt").text


def test_anonymous_play_is_counted_without_a_name(site):
    j, _, _ = site
    _, c = _app(j)
    c.get("/training/vendors")
    assert _send(c, e="open", v="vendors").status_code == 204
    _send(c, e="play", v="vendors", s="abc12345", d=200)
    _send(c, e="watch", v="vendors", s="abc12345", t=60, f=150, d=200, x=0)
    _send(c, e="watch", v="vendors", s="abc12345", t=40, f=10, d=200, x=0)  # never goes backwards
    s = W.summary(j, 30)
    (r,) = s["watches"]
    assert r["viewer"] == "" and r["seconds"] == 60 and r["furthest"] == 150 and W.pct(r) == 30 and not r["finished"]
    assert s["per"]["vendors"]["opens"] == 1 and s["per"]["vendors"]["unknown"] == 1
    _send(c, e="watch", v="vendors", s="abc12345", t=185, f=200, d=200, x=0)  # 90%+ = to the end
    assert W.summary(j, 30)["watches"][0]["finished"]


def test_bad_notes_are_ignored(site):
    j, _, _ = site
    _, c = _app(j)
    _send(c, e="play", v="nope", s="abc12345")
    _send(c, e="play", v="team", s="x")
    _send(c, e="open", v="../etc")
    c.post("/training/watch", content="not json")
    c.post("/training/watch", content="x" * 5000)
    assert W.summary(j, 0)["watches"] == [] and W.summary(j, 0)["opens"] == []


def test_list_cookie_names_a_vendor(site):
    j, _, _ = site
    _, c = _app(j)
    v = j.k.snapshot().vendors[0]
    code = todo.code(j.cfg, v.name, j.db)
    c.get(f"/t/{code}")  # opened their Jimmy list on this phone
    assert c.cookies.get(W.COOKIE) == code
    _send(c, e="play", v="vendors", s="vend00001", d=100)
    _send(c, e="watch", v="vendors", s="vend00001", t=100, f=100, d=100, x=1)
    r = W.summary(j, 30)["watches"][0]
    assert r["viewer"] == v.name and r["how"] == "list" and r["finished"]


def test_welcome_link_names_the_person(site):
    j, _, _ = site
    _, c = _app(j)
    staff = j.k.snapshot().team[0]
    _, text, html = welcome.compose(j, staff)
    code = todo.code(j.cfg, staff.name, j.db)
    assert f"/training/team?w={code}" in text and "/training/team.jpg" in html
    c.get(f"/training/team?w={code}")
    _send(c, e="play", v="team", s="team00001", d=100)
    assert W.summary(j, 30)["watches"][0]["viewer"] == staff.name


def test_signed_in_owner_is_named_and_sees_the_report(site):
    j, _, _ = site
    _, c = _app(j)
    sign_in(j, c, "boss@example.com")
    _send(c, e="play", v="process", s="boss00001", d=500)
    _send(c, e="watch", v="process", s="boss00001", t=250, f=250, d=500)
    r = W.summary(j, 30)["watches"][0]
    assert r["how"] == "dashboard" and r["viewer"]
    page = c.get("/dashboard/videos")
    assert page.status_code == 200
    t = page.text
    assert "Training video views" in t and "Haven't watched their video yet" in t and "By video" in t
    assert "50%" in t and r["viewer"] in t
    assert c.get(f"/dashboard/videos?who={r['viewer']}&days=7").status_code == 200
    assert c.get("/dashboard/videos?v=process&days=0").status_code == 200
    assert "href='/dashboard/videos'" in t  # on the Reports menu


def test_managers_cannot_open_the_report(site):
    j, _, roles = site
    _, c = _app(j)
    m = roles.get("manager")
    if m is None:
        return
    sign_in(j, c, m.email)
    assert c.get("/dashboard/videos", follow_redirects=False).status_code == 404


def test_not_yet_lists_vendors_until_they_watch(site):
    j, _, _ = site
    snap = j.k.snapshot()
    v = next(p for p in snap.vendors if p.contact_status != "Inactive")
    assert v.name in W.page(j, snap).split("Vendors (")[1].split("</p>")[0]
    from jimmy.watchstats import insert, training_watches
    with j.db.engine.begin() as c:
        c.execute(insert(training_watches).values(id="vendors:zz", video="vendors", viewer=v.name, how="list",
                                                  device="phone", started=j.now(), last_seen=j.now(), seconds=90,
                                                  furthest=90, duration=100, finished=True))
    assert v.name not in W.page(j, snap).split("Vendors (")[1].split("</p>")[0]


# ---- YouTube's numbers (Marc, Dec 21: "we also might want to import youtube watch stats") -----------------------
def test_youtube_numbers_come_in_and_show_on_the_page(site, monkeypatch):
    from jimmy import youtube
    from tests.test_youtube import FakeYouTube, Resp
    j, _, _ = site
    j.cfg.youtube_client_id, j.cfg.youtube_client_secret = "cid", "secret"
    fake = FakeYouTube()
    asked = []

    def request(method, url, params=None, headers=None, **kw):
        if url == W.YT_REPORTS:
            asked.append(params)
            vid = params["filters"].split("==")[1]
            rows = {"yt-team": [["2026-12-18", 5, 12.0, 144, 80.0], ["2026-12-19", 3, 6.0, 120, 66.0]],
                    "yt-old": [["2026-12-10", 2, 3.0, 90, 50.0]]}.get(vid, [])
            return Resp(200, {"columnHeaders": [{"name": n} for n in ("day", "views", "estimatedMinutesWatched",
                                                                      "averageViewDuration", "averageViewPercentage")],
                              "rows": rows})
        return fake.request(method, url, params=params, headers=headers, **kw)
    monkeypatch.setattr(youtube, "requests", type("R", (), {"post": fake.post, "put": fake.put, "request": request,
                                                            "RequestException": Exception}))
    youtube._token_cache.clear()
    assert W.youtube_import(j) == "youtube stats: not connected"
    j.db.put(youtube.K_TOKEN, "rt-1")
    assert "no videos" in W.youtube_import(j)
    youtube.adopt(j, "team", "yt-old", "boss")
    youtube.adopt(j, "team", "yt-team", "boss")  # the old copy is retired, its numbers still count
    out = W.youtube_import(j)
    assert "videos=2" in out and "days=3" in out
    assert all(p["ids"] == "channel==MINE" and p["dimensions"] == "day" for p in asked)
    W.youtube_import(j)  # again: same days are updated, not doubled
    n = W.youtube_numbers(j, 0)["team"]
    assert n["views"] == 10 and n["minutes"] == 21.0 and 60 < n["avg_pct"] < 80
    _, c = _app(j)
    sign_in(j, c, "boss@example.com")
    t = c.get("/dashboard/videos?days=0").text
    assert "YouTube views" in t and "Bring in YouTube numbers now" in t
    r = c.post("/dashboard/videos/youtube", follow_redirects=False)
    assert r.status_code == 303


def test_page_says_youtube_is_not_connected(site):
    j, _, _ = site
    assert "YouTube: not connected" in W.page(j, j.k.snapshot())


def test_renamed_links_count_for_their_video(site):
    j, _, _ = site
    _, c = _app(j)
    _send(c, e="open", v="inbox")  # /training/inbox is the Mail Desk video, now called Inbox
    _send(c, e="play", v="inbox", s="inbox0001", d=100)
    s = W.summary(j, 30)
    assert s["per"]["maildesk"]["opens"] == 1 and s["watches"][0]["video"] == "maildesk"
