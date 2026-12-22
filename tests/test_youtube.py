"""Training videos published to Glenside's YouTube channel on their own (jimmy/youtube.py, Marc Dec 21)."""
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import dashboard, training, youtube

from .test_dashboard import sign_in


class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}
        self.content = b"" if body is None else json.dumps(body).encode()
        self.text = self.content.decode()

    def json(self):
        return self._body


class FakeYouTube:
    """Just enough of Google's OAuth + YouTube Data API for Jimmy's calls."""

    def __init__(self, upload_privacy="unlisted"):
        self.videos = {}  # id -> {"title", "privacy", "tags"}
        self.calls = []
        self.n = 0
        self.upload_privacy = upload_privacy
        self.pending = None

    def post(self, url, data=None, params=None, headers=None, json=None, timeout=None):  # noqa: A002
        return self.request("POST", url, data=data, params=params, headers=headers, json=json)

    def put(self, url, data=None, headers=None, timeout=None):
        return self.request("PUT", url, data=data, headers=headers)

    def request(self, method, url, params=None, headers=None, data=None, json=None, timeout=None):  # noqa: A002
        params = params or {}
        self.calls.append((method, url.split("?")[0], dict(params)))
        if url == youtube.TOKEN:
            if data.get("grant_type") == "authorization_code":
                return Resp(200, {"access_token": "at", "refresh_token": "rt-1", "expires_in": 3600})
            return Resp(200, {"access_token": "at", "expires_in": 3600})
        if url.endswith("/channels"):
            return Resp(200, {"items": [{"id": "UC1", "snippet": {"title": "Glenside Auto Sales"},
                                         "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]})
        if url.endswith("/playlistItems"):
            return Resp(200, {"items": [{"contentDetails": {"videoId": v}} for v in reversed(list(self.videos))]})
        if url == youtube.API + "/videos" and method == "GET":
            ids = params["id"].split(",")
            return Resp(200, {"items": [{"id": i, "snippet": {"title": self.videos[i]["title"], "tags": self.videos[i]["tags"]},
                                         "status": {"privacyStatus": self.videos[i]["privacy"]}} for i in ids if i in self.videos]})
        if url == youtube.API + "/videos" and method == "PUT":
            self.videos[json["id"]]["privacy"] = json["status"]["privacyStatus"]
            return Resp(200, {"id": json["id"]})
        if url == youtube.API + "/videos" and method == "DELETE":
            self.videos.pop(params["id"], None)
            return Resp(204)
        if url == youtube.UPLOAD + "/videos" and method == "POST":
            import json as J
            self.pending = J.loads(data)
            return Resp(200, {}, {"Location": "https://upload.example/session"})
        if url == "https://upload.example/session":
            self.n += 1
            vid = f"vid{self.n}"
            self.videos[vid] = {"title": self.pending["snippet"]["title"], "tags": self.pending["snippet"]["tags"],
                                "privacy": self.upload_privacy}
            return Resp(200, {"id": vid, "status": {"privacyStatus": self.upload_privacy}})
        if url.endswith("/captions") or url.endswith("/thumbnails/set"):
            return Resp(200, {"id": "x"})
        raise AssertionError(f"unexpected call {method} {url}")


@pytest.fixture
def yt(make, tmp_path, monkeypatch):
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.cfg.owner_emails = ["boss@example.com"]
    j.cfg.youtube_client_id, j.cfg.youtube_client_secret = "cid", "secret"
    d = tmp_path / "training"
    d.mkdir()
    for k in ("team", "vendors", "process"):
        (d / f"{k}.mp4").write_bytes(f"video {k}".encode())
        (d / f"{k}.vtt").write_text("WEBVTT\n")
        (d / f"{k}.jpg").write_bytes(b"jpg")
    monkeypatch.setattr(youtube, "training_dir", lambda: d)
    fake = FakeYouTube()
    monkeypatch.setattr(youtube, "requests", type("R", (), {"post": fake.post, "put": fake.put, "request": fake.request,
                                                            "RequestException": Exception}))
    youtube._token_cache.clear()
    return j, d, fake


def connect(j):
    j.db.put(youtube.K_TOKEN, "rt-1")


def test_nothing_happens_until_connected(yt):
    j, _d, fake = yt
    assert youtube.publish(j)["error"] == "not connected"
    assert fake.calls == []


def test_uploads_every_video_unlisted_with_captions_then_nothing_until_remade(yt):
    j, d, fake = yt
    connect(j)
    r = youtube.publish(j)
    assert r["uploaded"] == ["team", "vendors", "process"] and not r["error"]
    assert all(v["privacy"] == "unlisted" for v in fake.videos.values())
    assert fake.videos["vid1"]["title"] == "Jimmy: " + training.VIDEOS["team"]["title"]
    assert "jimmy:team" in fake.videos["vid1"]["tags"]
    assert sum(1 for c in fake.calls if c[1].endswith("/captions")) == 3
    assert youtube.current(j) == {"team": "vid1", "vendors": "vid2", "process": "vid3"}
    # nothing changed: no uploads the next night
    assert youtube.publish(j)["uploaded"] == []
    # the vendor video is remade: new copy up, the old one goes private
    (d / "vendors.mp4").write_bytes(b"remade vendor video")
    r = youtube.publish(j)
    assert r["uploaded"] == ["vendors"]
    assert youtube.current(j)["vendors"] == "vid4"
    assert fake.videos["vid2"]["privacy"] == "private" and fake.videos["vid4"]["privacy"] == "unlisted"
    assert any(x["video_id"] == "vid2" and x["state"] == "retired" for x in youtube.rows(j))
    assert "vid4" in youtube.csv_text(j) and "vid2" in youtube.csv_text(j)


def test_hand_uploads_are_found_by_title_and_not_uploaded_again(yt):
    j, _d, fake = yt
    connect(j)
    fake.videos["hand1"] = {"title": training.VIDEOS["team"]["title"], "tags": [], "privacy": "unlisted"}
    fake.videos["hand2"] = {"title": "Jimmy for vendors (training video)", "tags": [], "privacy": "unlisted"}
    fake.videos["hand3"] = {"title": "Something else", "tags": [], "privacy": "unlisted"}
    r = youtube.publish(j)
    assert set(r["matched"]) == {"team", "vendors"}
    assert youtube.current(j)["team"] == "hand1" and youtube.current(j)["vendors"] == "hand2"
    assert r["uploaded"] == ["process"]


def test_pasted_links(yt):
    j, _d, _fake = yt
    msg = youtube.paste_links(j, f"{training.VIDEOS['vendors']['title']} https://youtu.be/AbC123xyz_-\nteam, "
                                 "https://www.youtube.com/watch?v=Zz9\nnonsense", "Marc")
    assert msg.startswith("Saved 2 links") and "nonsense" in msg
    assert youtube.current(j) == {"vendors": "AbC123xyz_-", "team": "Zz9"}
    assert youtube.parse_id("https://youtu.be/abc123?si=x") == "abc123"


def test_private_lock_pauses_and_keeps_old_link(yt):
    j, d, fake = yt
    connect(j)
    youtube.adopt(j, "team", "old1", "Marc")
    fake.videos["old1"] = {"title": "x", "tags": [], "privacy": "unlisted"}
    (d / "team.mp4").write_bytes(b"remade")
    fake.upload_privacy = "private"
    r = youtube.publish(j)
    assert "audit" in r["error"] and r["uploaded"] == []
    assert youtube.current(j)["team"] == "old1" and fake.videos["old1"]["privacy"] == "unlisted"
    assert list(fake.videos) == ["old1"]  # the private copy was deleted
    assert youtube.paused(j)
    assert youtube.publish(j)["error"].startswith("paused")


def test_quota_carries_the_rest_to_tomorrow(yt):
    j, _d, _fake = yt
    connect(j)
    youtube.spend(j, youtube.DAILY_UNITS - youtube.STATS_RESERVE - youtube.PER_VIDEO - 100)
    r = youtube.publish(j)
    assert r["uploaded"] == ["team"] and r["waiting"] == ["vendors", "process"]


def test_settings_connect_flow(yt):
    j, _d, fake = yt
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/settings/videos").text
    assert "YouTube: car walkarounds and training videos" in page and "Connect YouTube" in page
    r = c.get("/dashboard/youtube/connect", follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["redirect_uri"] == ["https://jimmy.example.com/dashboard/youtube/callback"]
    assert "yt-analytics.readonly" in q["scope"][0] and q["access_type"] == ["offline"]
    bad = c.get("/dashboard/youtube/callback?code=x&state=wrong", follow_redirects=False)
    assert "expired" in bad.headers["location"] and not youtube.connected(j)
    r = c.get("/dashboard/youtube/connect", follow_redirects=False)
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    ok = c.get(f"/dashboard/youtube/callback?code=x&state={state}", follow_redirects=False)
    assert "Connected" in ok.headers["location"] and youtube.connected(j)
    assert youtube.channel(j)["title"] == "Glenside Auto Sales"
    page = c.get("/dashboard/settings/videos").text
    assert "Glenside Auto Sales" in page and "Publish now" in page and "rt-1" not in page
    c.post("/dashboard/owner", data={"action": "youtube_retire", "retire": "delete"})
    assert youtube.retire_mode(j) == "delete"
    assert c.get("/dashboard/youtube.csv").status_code == 200


def test_not_for_non_owners(yt):
    j, _d, _fake = yt
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    assert c.get("/dashboard/youtube/connect", follow_redirects=False).status_code == 303  # to sign-in
    assert c.get("/dashboard/youtube.csv", follow_redirects=False).status_code == 303
