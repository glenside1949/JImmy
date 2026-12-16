"""iPhone HEIC photos and big phone photos (Marc, Dec 16): turned into small JPEGs.
Recon photos about 640 x 480; photos of paper kept readable at 1600 px."""
import io

import pytest
from PIL import Image

from jimmy import imagefix as F

pillow_heif = pytest.importorskip("pillow_heif")


def _photo(w=4032, h=3024, fmt="JPEG"):
    im = Image.new("RGB", (w, h))
    px = im.load()
    for x in range(0, w, 7):  # some detail so it doesn't compress to nothing
        for y in range(0, h, 7):
            px[x, y] = ((x * 3) % 256, (y * 5) % 256, (x + y) % 256)
    out = io.BytesIO()
    if fmt == "HEIC":
        pillow_heif.from_pillow(im).save(out, quality=90)
    else:
        im.save(out, fmt, quality=95)
    return out.getvalue()


def _size(blob):
    return Image.open(io.BytesIO(blob)).size


def test_heic_becomes_a_small_jpeg_photo():
    heic = _photo(fmt="HEIC")
    assert F.sniff(heic) == "image/heic"
    blob, ctype = F.fix(heic, "image/heic", "IMG_0001.HEIC", doc=False)
    assert ctype == "image/jpeg" and blob[:3] == b"\xff\xd8\xff"
    assert max(_size(blob)) == 640 and len(blob) < 150_000


def test_heic_sent_as_octet_stream_is_still_found():
    heic = _photo(800, 600, fmt="HEIC")
    assert F.accepted(heic, "application/octet-stream", "IMG_0002.heic")
    blob, ctype = F.fix(heic, "application/octet-stream", "IMG_0002.heic")
    assert ctype == "image/jpeg"


def test_big_jpeg_shrunk_paper_kept_readable():
    big = _photo()
    photo, _ = F.fix(big, "image/jpeg", doc=False)
    paper, _ = F.fix(big, "image/jpeg", doc=True)
    assert max(_size(photo)) == 640 and max(_size(paper)) == 1600
    assert len(photo) < len(paper) < len(big)


def test_small_jpeg_and_pdf_left_alone():
    small = _photo(320, 240)
    assert F.fix(small, "image/jpeg", doc=False) == (small, "image/jpeg")
    pdf = b"%PDF-1.4 invoice"
    assert F.fix(pdf, "application/octet-stream") == (pdf, "application/pdf")


def test_unreadable_file_is_kept_as_it_came():
    assert F.fix(b"not really a photo", "image/jpeg") == (b"not really a photo", "image/jpeg")


def test_script_only_on_pages_with_a_file_box():
    page = "<html><body><form><input type=file name=files></form></body></html>"
    out = F.add_client_js(page)
    assert "shrink phone photos" in out and out.endswith("</script></body></html>")
    assert F.add_client_js(out) == out  # only once
    assert F.add_client_js("<html><body>hi</body></html>") == "<html><body>hi</body></html>"


def test_heic_from_the_to_do_page_is_stored_as_a_small_jpeg(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/h.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    from jimmy import todo
    c = TestClient(appmod.app)
    j = appmod.jimmy
    vendor = next(v.name for v in j.k.snapshot().vendors
                  if any(t.form in ("before", "photos", "done", "job") for t in todo.tasks_for(j, j.k.snapshot(), v)))
    base = "/t/" + todo.page_link(j.cfg, vendor, j.db).split("/t/")[1]
    page = c.get(base)
    assert page.status_code == 200 and "shrink phone photos" in page.text
    snap = j.k.snapshot()
    t = next(t for t in todo.tasks_for(j, snap, snap.person(vendor)) if t.form in ("before", "photos", "done", "job"))
    action = "before" if t.form == "before" else "after"
    before = len(j.db.photos())
    c.post(f"{base}/act", data={"task": t.id, "action": action},
           files={"files": ("IMG_0003.HEIC", _photo(fmt="HEIC"), "image/heic")})
    rows = j.db.photos()
    assert len(rows) == before + 1
    row = rows[-1]
    assert row["content_type"] == "image/jpeg" and row["storage_key"].endswith(".jpg")
    assert max(_size(j.photo_store.get(row["storage_key"]))) == 640
