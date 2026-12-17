"""Photos and video on arbitration flags (Marc, Dec 17: "If you flag a car for arbitration
we should be able to load photos or a video")."""
import io
import zipfile
from datetime import timedelta

from PIL import Image

from jimmy import arbitration as A, carpage, imagefix, inspections as I
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inspections import _form, _new_car
from tests.test_walkaround import UID, FakeStream


def _jpeg(w=4032, h=3024):
    out = io.BytesIO()
    Image.new("RGB", (w, h), (180, 40, 40)).save(out, "JPEG", quality=95)
    return out.getvalue()


def _cf(j):
    j.cfg.cf_account_id, j.cfg.cf_stream_token = "acct", "tok"
    j.stream = FakeStream()


def _checkin(j, cid, files=None, **extra):
    snap = j.k.snapshot()
    return I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN, _form(**extra), files or {})


def test_evidence_photos_stay_sharp_for_the_auction():
    big = _jpeg()
    ev, ctype = imagefix.fix(big, "image/jpeg", "IMG_1.jpg", evidence=True)
    recon, _ = imagefix.fix(big, "image/jpeg", "IMG_1.jpg", doc=False)
    assert ctype == "image/jpeg"
    assert max(Image.open(io.BytesIO(ev)).size) == 2048 and max(Image.open(io.BytesIO(recon)).size) == 640
    assert "arb_photos" in imagefix.EVIDENCE_FIELDS and "EVID=/^arb_photos$/" in imagefix.CLIENT_JS


def test_checkin_flag_keeps_photos_and_video_and_tells_the_assignee(make):
    j = make()
    _cf(j)
    cid = _new_car(j)
    snap = j.k.snapshot()
    html = I.form_html(j, snap, snap.car(cid), I.CHECKIN, "/car/x/y/inspect", "me")
    assert "name=arb_photos" in html and "Record or pick a video" in html and "data-start='/car/x/y/arb/video/start'" in html
    got = A.video_start(j, snap.car(cid), "Ivy Inspector", 50_000_000)
    assert got["uid"] == UID
    assert j.stream.started[-1][1] == "Glenside Auto Sales - Arbitration - 1HGCM82633A004999 - 2019 - Honda - Accord EX"
    pics = [(b"\xff\xd8 one", "image/jpeg"), (b"\xff\xd8 two", "image/jpeg")]
    ok, msg = _checkin(j, cid, {"arb_photos": pics}, arb="1", arb_reason="Frame damage", arb_video_uid=UID)
    assert ok and "Arbitration list" in msg
    r = A.for_car(j, cid)
    ps, vs = A.photos_of(j, r), A.videos_of(j, r)
    assert len(ps) == 2 and all(p["phase"] == "arb" and p["from_person"] == "Ivy Inspector" for p in ps)
    assert len(vs) == 1 and vs[0]["uid"] == UID and vs[0]["host"] == "https://customer-abc.cloudflarestream.com"
    text = [m for m in j.db.messages() if "ARBITRATE" in (m["body"] or "")][-1]["body"]
    assert "2 photos and a video on the car page" in text
    # arbitration photos are not recon photos: not in the car's Photos section, not under Inspections
    page = carpage.render(j, j.k.snapshot(), j.k.snapshot().car(cid), "/car/x/y", viewer=snap.person("Ben Catanese"), me="bc")
    assert page.count("/arbphoto/") == 4 and "/photo/" not in page.split("id=arbitration")[1].split("<h2")[0]
    assert "Download all photos (.zip)" in page and "Video link for the auction" in page
    assert f"https://customer-abc.cloudflarestream.com/{UID}/watch" in page
    assert "2 photos and a video added" in page  # history
    # vendors never see it
    vend = carpage.render(j, j.k.snapshot(), j.k.snapshot().car(cid), "/car/x/y", viewer=snap.person("Sample Mechanic"))
    assert "/arbphoto/" not in vend and "id=arbitration" not in vend


def test_unknown_video_is_ignored_and_no_box_no_evidence(make):
    j = make()
    _cf(j)
    cid = _new_car(j)
    ok, _ = _checkin(j, cid, arb="1", arb_reason="Miles", arb_video_uid="f" * 32)
    assert ok and not A.videos_of(j, A.for_car(j, cid))
    assert any(e["kind"] == "arb_video_unknown" for e in j.db.events())


def test_car_page_flag_and_add_and_who_can(make):
    j = make()
    _cf(j)
    cid = _new_car(j)
    snap = j.k.snapshot()
    car, ben, dan = snap.car(cid), snap.person("Ben Catanese"), snap.person("Dan Driver")
    # managers see a "Flag this car" form on a car that isn't on the list
    page = carpage.render(j, snap, car, "/car/x/y", viewer=ben, me="bc")
    assert "Flag this car for arbitration" in page and "value=arb_flag" in page
    assert "Flag this car for arbitration" not in carpage.render(j, snap, car, "/car/x/y", viewer=dan, me="dd")
    assert "Only owners" in A.car_post(j, snap, car, dan, {"action": "arb_flag", "reason": "x"}, {})
    assert "Say why" in A.car_post(j, snap, car, ben, {"action": "arb_flag", "reason": " "}, {})
    msg = A.car_post(j, snap, car, ben, {"action": "arb_flag", "reason": "Flood car"},
                     {"arb_photos": [(b"\xff\xd8 a", "image/jpeg")]})
    assert "On the Arbitration list" in msg
    r = A.for_car(j, cid)
    assert r["source"] == "car page" and len(A.photos_of(j, r)) == 1
    # anyone on the team can add photos, a video and a note; vendors can't
    page = carpage.render(j, j.k.snapshot(), car, "/car/x/y", viewer=dan, me="dd")
    assert "Add photos, video or a note" in page and "value=arb_add" in page
    assert "Pick photos" in A.car_post(j, snap, car, dan, {"action": "arb_add"}, {})
    A.video_start(j, car, dan.name, 1000)
    msg = A.car_post(j, snap, car, dan, {"action": "arb_add", "arb_video_uid": UID, "note": "Water line on the seats"},
                     {"arb_photos": [(b"\xff\xd8 b", "image/jpeg"), (b"\xff\xd8 c", "image/jpeg")]})
    assert msg == "Added 2 photos and a video."
    r = A.for_car(j, cid)
    assert len(A.photos_of(j, r)) == 3 and len(A.videos_of(j, r)) == 1 and r["notes"][-1]["text"] == "Water line on the seats"
    keys = [p["storage_key"] for p in A.photos_of(j, r)]
    assert len(set(keys)) == 3  # numbered on, never overwritten
    assert "Only the team" in A.car_post(j, snap, car, snap.person("Sample Mechanic"), {"action": "arb_add"}, {})


def test_list_flag_and_save_take_photos_and_zip(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")
    msg = A.act(j, snap, ben, {"action": "flag", "car": "4999", "reason": "Bad engine"},
                {"arb_photos": [(b"\xff\xd8 1", "image/jpeg")]})
    assert "on the list" in msg
    aid = A.for_car(j, cid)["id"]
    msg = A.act(j, snap, ben, {"action": "save", "id": str(aid), "status": A.TO_SUBMIT},
                {"arb_photos": [(b"\xff\xd8 2", "image/jpeg")]})
    assert msg == "Added 1 photo."
    html = A.render(j, j.k.snapshot())
    assert "enctype='multipart/form-data'" in html and "name=arb_photos" in html and "📷 2 photos" in html
    assert html.count("/arbphoto/") == 4 and "/dashboard/car/" in html
    # no Cloudflare: photos only, no video button
    assert "Record or pick a video" not in html
    data = A.zip_bytes(j, snap.car(cid), aid)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.namelist() == ["4999-arbitration-01.jpg", "4999-arbitration-02.jpg"]
        assert z.read("4999-arbitration-02.jpg") == b"\xff\xd8 2"
    assert A.zip_bytes(j, snap.car(cid), aid + 50) is None


def test_cleanup_deletes_only_unsaved_uploads(make):
    j = make()
    _cf(j)
    cid = _new_car(j)
    car = j.k.snapshot().car(cid)
    saved = A.video_start(j, car, "Ben Catanese", 10)["uid"]
    A.flag(j, j.k.snapshot(), car, "Ben Catanese", "Title brand", "car page", video_uid=saved)
    lost = A.video_start(j, car, "Ben Catanese", 10)["uid"]
    assert A.cleanup(j) == 0  # too new
    j.now = (lambda real: (lambda: real() + timedelta(days=3)))(j.now)
    assert A.cleanup(j) == 1 and j.stream.deleted == [lost]


def test_dashboard_routes(site):  # noqa: F811
    j, c, _ = site
    _cf(j)
    cid = _new_car(j)
    sign_in(j, c, "boss@example.com")
    car = j.k.snapshot().car(cid)
    base = "/dashboard" + carpage.path(j.cfg, car)
    r = c.post("/dashboard/arbitration/video/start", json={"car": "4999", "size": 100})
    assert r.json()["uid"] == UID
    assert "Type the stock" in c.post("/dashboard/arbitration/video/start", json={"car": "", "size": 1}).json()["error"]
    r = c.post("/dashboard/arbitration", data={"action": "flag", "car": "4999", "reason": "Frame", "arb_video_uid": UID},
               files={"arb_photos": ("IMG_1.jpg", _jpeg(), "image/jpeg")}, follow_redirects=False)
    assert r.status_code == 303
    ar = A.for_car(j, cid)
    p = A.photos_of(j, ar)[0]
    assert len(A.videos_of(j, ar)) == 1
    img = c.get(f"{base}/arbphoto/{p['id']}")
    assert img.status_code == 200 and max(Image.open(io.BytesIO(img.content)).size) == 2048
    assert c.get(f"{base}/arbphotos/{ar['id']}.zip").headers["content-type"] == "application/zip"
    r = c.post(f"{base}/arb", data={"action": "arb_add", "note": "Auction asked for more"},
               files={"arb_photos": ("b.jpg", _jpeg(800, 600), "image/jpeg")}, follow_redirects=False)
    assert r.status_code == 303 and "#arbitration" in r.headers["location"] and len(A.photos_of(j, ar)) == 2
    page = c.get(base).text
    assert "Add photos, video or a note" in page and f"{base}/arb/video/start" in page
