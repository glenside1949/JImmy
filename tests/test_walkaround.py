"""Walkaround videos recorded in Jimmy and sent to Cloudflare Stream (jimmy/walkaround.py, Dec 16)."""
import csv
import io
from datetime import date, timedelta

from jimmy import auction, carpage, inspections as I, walkaround as W
from jimmy.models import DONE

from .test_inspections import _fake, _form, _new_car, _ok

UID = "0123456789abcdef0123456789abcdef"


class FakeStream:
    def __init__(self):
        self.started, self.deleted = [], []

    def start(self, size, name):
        self.started.append((size, name))
        uid = f"{len(self.started):032x}" if len(self.started) > 1 else UID
        return f"https://upload.videodelivery.net/tus/{uid}?tusv2=true", uid

    def details(self, uid):
        return {"uid": uid, "thumbnail": f"https://customer-abc.cloudflarestream.com/{uid}/thumbnails/thumbnail.jpg",
                "preview": f"https://customer-abc.cloudflarestream.com/{uid}/watch", "readyToStream": True}

    def delete(self, uid):
        self.deleted.append(uid)


def _setup(make, **kw):
    j = make(**kw)
    j.cfg.cf_account_id, j.cfg.cf_stream_token = "acct", "tok"
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.stream = FakeStream()
    cid = _new_car(j)
    snap = j.k.snapshot()
    I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN, _form(["pdr"], v_pdr="__manager__"),
           {"p_pdr": [(b"\xff\xd8 jpg", "image/jpeg")]})
    pdr = j.k.snapshot().car(cid).open_steps()[0]
    _fake(j).update_step(pdr.id, {"status": DONE, "completed": date(2026, 12, 13)})
    return j, cid


def test_final_form_has_record_button_and_upload_attaches_public_link(make):
    j, cid = _setup(make)
    snap = j.k.snapshot()
    car, fran = snap.car(cid), snap.person("Fran Final")
    html = I.form_html(j, snap, car, I.FINAL, "/car/x/y/inspect", "me")
    assert "Record or pick walkaround video" in html and "accept='video/*'" in html
    assert '"/car/x/y/video/start"' in html and "paste a YouTube link instead" in html
    # nothing uploaded, no link: not saved
    ok, msg = I.save(j, snap, car, fran, I.FINAL, _form(), {})
    assert not ok and "record or pick the video" in msg
    # a made-up upload id isn't accepted
    ok, msg = I.save(j, snap, car, fran, I.FINAL, _form(**_ok(j, cid), video_uid="f" * 32), {})
    assert not ok and "wasn't found" in msg
    got = W.start(j, car, fran.name, 250_000_000, "IMG_0001.MOV")
    assert got == {"url": f"https://upload.videodelivery.net/tus/{UID}?tusv2=true", "uid": UID}
    assert j.stream.started == [(250_000_000, "Glenside Auto Sales - 1HGCM82633A004999 - 2019 - Honda - Accord EX")]
    ok, msg = I.save(j, snap, car, fran, I.FINAL, _form(**_ok(j, cid), video_uid=UID), {})
    assert ok and "Ready for the Manheim run" in msg
    car = j.k.snapshot().car(cid)
    assert car.walkaround_video == "https://jimmy.example.com/v/4999"  # goes to Kintone's walkaround_video field
    r = W.current(j, stock="4999")
    assert r["ref"] == UID and r["host"] == "https://customer-abc.cloudflarestream.com" and r["thumb"].endswith(".jpg")
    page = carpage.render(j, j.k.snapshot(), car, "/car/x/y")
    assert "jimmy.example.com/v/4999" in page and "thumbnails/thumbnail.jpg" in page
    al = auction.render(j, j.k.snapshot(), date(2026, 12, 18), csv_base="/t/abc")
    assert "jimmy.example.com/v/4999" in al and "/t/abc/auction/videos.csv?sale=2026-12-18" in al


def test_public_page_plays_without_sign_in_and_csv_export(make):
    j, cid = _setup(make)
    snap = j.k.snapshot()
    car, fran = snap.car(cid), snap.person("Fran Final")
    code, html = W.page(j, "4999")
    assert code == 404 and "No walkaround video" in html
    W.start(j, car, fran.name, 10_000_000, "a.mov")
    I.save(j, snap, car, fran, I.FINAL, _form(**_ok(j, cid), video_uid=UID), {})
    code, html = W.page(j, "4999")
    assert code == 200 and f"https://customer-abc.cloudflarestream.com/{UID}/iframe" in html
    assert "<title>Glenside Auto Sales - 1HGCM82633A004999 - 2019 - Honda - Accord EX</title>" in html
    assert "Stock 4999" in html and "og:image" in html
    rows = list(csv.reader(io.StringIO(W.csv_for(j, auction.cars_for(j.k.snapshot(), date(2026, 12, 18))))))
    assert rows[0][-2:] == ["Walkaround video", "YouTube"]
    mine = next(r for r in rows if r[0] == "4999")
    assert mine[-2] == "https://jimmy.example.com/v/4999" and mine[1].endswith("4999") and mine[-1] == ""
    assert mine[-3] == "Glenside Auto Sales - 1HGCM82633A004999 - 2019 - Honda - Accord EX"


def test_youtube_link_still_works_and_page_shows_youtube_player(make):
    j, cid = _setup(make)
    snap = j.k.snapshot()
    ok, _ = I.save(j, snap, snap.car(cid), snap.person("Fran Final"), I.FINAL,
                   _form(**_ok(j, cid), video="https://youtu.be/dQw4w9WgXcQ"), {})
    assert ok
    code, html = W.page(j, "4999")
    assert code == 200 and "youtube.com/embed/dQw4w9WgXcQ" in html
    assert j.k.snapshot().car(cid).walkaround_video == "https://jimmy.example.com/v/4999"


def test_not_set_up_means_youtube_only(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    assert "Record or pick" not in I.form_html(j, snap, snap.car(cid), I.FINAL, "/car/x/y/inspect", "me")
    assert "error" in W.start(j, snap.car(cid), "Fran Final", 100, "a.mov")


def test_nightly_cleanup_deletes_old_and_abandoned_uploads(make, clock):
    j, cid = _setup(make)
    snap = j.k.snapshot()
    car, fran = snap.car(cid), snap.person("Fran Final")
    W.start(j, car, fran.name, 10, "a.mov")
    I.save(j, snap, car, fran, I.FINAL, _form(**_ok(j, cid), video_uid=UID), {})
    W.start(j, car, fran.name, 10, "b.mov")  # never attached
    assert W.cleanup(j) == 0
    clock.dt = clock.dt + timedelta(days=3)
    assert W.cleanup(j) == 1 and len(j.stream.deleted) == 1 and j.stream.deleted[0] != UID
    clock.dt = clock.dt + timedelta(days=365)
    assert W.cleanup(j) == 1 and j.stream.deleted[-1] == UID
    assert W.current(j, stock="4999") is None


def test_web_routes(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/v.db")
    monkeypatch.setenv("CF_ACCOUNT_ID", "acct")
    monkeypatch.setenv("CF_STREAM_TOKEN", "tok")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    from jimmy import todo
    j = appmod.jimmy
    j.stream = FakeStream()
    c = TestClient(appmod.app)
    snap = j.k.snapshot()
    car = snap.cars[0]
    path = carpage.path(j.cfg, car)
    mgr = next(p for p in snap.team if (p.role or "").lower() in ("manager", "owner"))
    me = todo.code(j.cfg, mgr.name, j.db)
    assert c.post(f"{path}/video/start", json={"me": "nobody", "size": 5}).status_code == 403
    r = c.post(f"{path}/video/start", json={"me": me, "size": 5_000_000, "name": "walk.mov"})
    assert r.status_code == 200 and r.json()["uid"] == UID
    assert c.get(f"/v/{car.stock}").status_code == 404  # not attached to a final inspection yet
    W.attach(j, car, mgr.name, 1, uid=UID)
    r = c.get(f"/v/{car.stock}")
    assert r.status_code == 200 and f"{UID}/iframe" in r.text
    board_code = todo.code(j.cfg, mgr.name, j.db)
    r = c.get(f"/t/{board_code}/auction/videos.csv")
    assert r.status_code == 200 and r.text.startswith("Stock,VIN")


def test_quality_setting_starts_at_720_and_can_change(make, clock):
    j, cid = _setup(make)
    snap = j.k.snapshot()
    assert W.quality(j) == 720 and W.keep_days(j) == 365
    html = I.form_html(j, snap, snap.car(cid), I.FINAL, "/car/x/y/inspect", "me")
    assert "720p HD at 30 fps" in html and "JIMMY_VIDEO_Q=720" in html
    card = W.settings_card(j)
    assert "value=720 checked" in card and "Recommended" in card
    assert W.save_settings(j, {"quality": "1080", "keep_days": "90"}, "Marc").startswith("Saved")
    assert W.quality(j) == 1080 and W.keep_days(j) == 90
    assert "1080p HD at 30 fps" in I.form_html(j, snap, snap.car(cid), I.FINAL, "/car/x/y/inspect", "me")
    assert W.save_settings(j, {"quality": "4000", "keep_days": "1"}, "Marc").startswith("Not saved")
    # the keep-days setting drives the nightly cleanup
    W.start(j, snap.car(cid), "Fran Final", 10, "a.mov")
    I.save(j, snap, snap.car(cid), snap.person("Fran Final"), I.FINAL, _form(**_ok(j, cid), video_uid=UID), {})
    clock.dt = clock.dt + timedelta(days=91)
    assert W.cleanup(j) == 1 and j.stream.deleted == [UID]


def test_link_is_written_to_kintone_final_check_video(make):
    from jimmy import kintone
    from jimmy.readonly import load
    j, cid = _setup(make, lean=True)  # lean Kintone: only the listed fields reach Kintone
    load(j.cfg, j.db)  # done at startup and each hourly run
    assert "walkaround_video" in j.cfg.kintone_car_fields
    assert kintone.CAR_OVERRIDES["walkaround_video"] == "final_check_video"
    snap = j.k.snapshot()
    W.start(j, snap.car(cid), "Fran Final", 10, "a.mov")
    I.save(j, snap, snap.car(cid), snap.person("Fran Final"), I.FINAL, _form(**_ok(j, cid), video_uid=UID), {})
    assert j.k.inner.snapshot().car(cid).walkaround_video == "https://jimmy.example.com/v/4999"  # reached Kintone
    # the real Kintone store sends it under the field code
    enc = object.__new__(kintone.RealKintone)
    enc.fm, enc.cfg = kintone.load_field_map(), j.cfg
    assert "final_check_video" in enc._encode("car", {"walkaround_video": "https://x/v/1"})
    # change the code, or switch it off, on Settings > Walkaround videos
    W.save_settings(j, {"quality": "720", "keep_days": "365", "kintone_field": "walk_link"}, "Marc")
    assert "walk_link" in enc._encode("car", {"walkaround_video": "u"})
    W.save_settings(j, {"quality": "720", "keep_days": "365", "kintone_field": ""}, "Marc")
    assert "walkaround_video" not in j.cfg.kintone_car_fields
    load(j.cfg, j.db)
    assert "walkaround_video" not in j.cfg.kintone_car_fields

