"""Lean Kintone (only the needed fields go to Kintone) and the per-car Jimmy page."""
import base64
import importlib
from datetime import date

import pytest

from jimmy import carpage


def kintone_fields(j, record):
    return {k for kind, _, ch in j.k.inner.writes if kind == record for k in ch}


def test_kintone_gets_only_the_needed_fields(make):
    j = make(lean=True)
    j.run()
    j.handle_inbound("sms", "+17175550101", "4800 done")
    car_fields = kintone_fields(j, "car")
    step_fields = kintone_fields(j, "step")
    assert car_fields and car_fields <= set(j.cfg.kintone_car_fields)
    assert step_fields and step_fields <= set(j.cfg.kintone_step_fields)
    assert "jimmy_page" in car_fields
    # the rest is still known to Jimmy, from its own database
    s = j.k.snapshot().step("s1")[1]
    assert s.original_due == date(2026, 12, 15)
    assert j.k.inner._step("s1").original_due is None  # never sent to Kintone
    assert j.k.snapshot().step("s4")[1].done_reported == date(2026, 12, 14)


def test_jimmy_page_link_is_written_and_ends_with_vin(make):
    j = make(lean=True)
    j.run()
    c1 = j.k.inner.cars[0]
    assert c1.jimmy_page.endswith("/1HGCV1F30KA004821")
    assert c1.jimmy_page == carpage.link(j.cfg, c1)


def test_turning_a_field_on_later_copies_the_saved_value(make):
    j = make(lean=True)
    j.run()
    assert j.k.inner._step("s1").original_due is None
    j.cfg.kintone_step_fields = j.cfg.kintone_step_fields + ["original_due"]
    snap = j.k.snapshot()
    assert snap.step("s1")[1].original_due == date(2026, 12, 15)
    assert j.k.inner._step("s1").original_due == date(2026, 12, 15)
    assert j.db.events("backfilled")
    j.k.update_step("s1", {"original_due": date(2026, 12, 20)})  # now goes straight to Kintone
    assert j.k.inner._step("s1").original_due == date(2026, 12, 20)


def test_lean_store_never_writes_grok_fields(make):
    j = make(lean=True)
    with pytest.raises(ValueError):
        j.k.update_car("c1", {"purchase_price": 1})


def test_car_page_needs_the_signed_code(make):
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    car = snap.car("c1")
    path = carpage.path(j.cfg, car)
    _, _, c, vin = path.split("/")
    assert vin == car.vin
    assert carpage.find(j.cfg, snap, c, vin.lower()) is car
    assert carpage.find(j.cfg, snap, "guessed", vin) is None
    assert carpage.find(j.cfg, snap, c, snap.car("c2").vin) is None  # code only opens its own car
    html = carpage.render(j, snap, car, path)
    for part in ("Where it is", "Recon steps", "History", "Since 1949!", car.stock, car.vin):
        assert part in html


def test_car_page_web_route(tmp_path, monkeypatch):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/c.db")
    monkeypatch.setenv("JIMMY_INBOUND_EMAIL_SECRET", "e")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    att = [{"Name": "a.jpg", "ContentType": "image/jpeg", "Content": base64.b64encode(b"jpgbytes").decode()}]
    c.post("/email/inbound?token=e", json={"From": "body@example.com", "TextBody": "before 4821", "Attachments": att})
    car = appmod.jimmy.k.snapshot().car("c1")
    path = carpage.path(appmod.jimmy.cfg, car)
    assert c.get(f"/car/wrongcode/{car.vin}").status_code == 404
    page = c.get(path)
    assert page.status_code == 200 and "Photos" in page.text and "2019" in page.text
    pid = appmod.jimmy.db.photos(car_id="c1")[0]["id"]
    assert c.get(f"{path}/photo/{pid}").content == b"jpgbytes"


def test_pages_have_speech_to_text_on_text_fields_only(make):
    from jimmy import todo
    from jimmy.util import SPEECH_JS
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    html = todo.render(j, snap, snap.person("Sample Body Shop"), "/t/x")
    assert SPEECH_JS in html
    assert "querySelectorAll('input,textarea')" in SPEECH_JS and "select" not in SPEECH_JS.split("scan()")[0].split("function add")[1].split("var num")[0]
