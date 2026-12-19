"""JIMMY_READ_ONLY=1 (Marc, Dec 13): import the real cars, change nothing, send nothing."""
import importlib

from sqlalchemy import select

from jimmy import mirror
from jimmy.kintone import FakeKintone
from jimmy.readonly import ReadOnlyStore
from tests.conftest import FIX


def test_hourly_run_copies_cars_but_writes_and_sends_nothing(make):
    j = make(read_only=True)
    inner = j.k
    j.k = ReadOnlyStore(j.cfg, j.db, inner)
    j.out.kintone = j.k
    r = j.run()
    assert not r.errors and r.sent == 0 and "read-only" in r.skipped
    assert inner.writes == [] and inner.message_log == []
    assert j.sms.sent == [] and j.email.sent == []
    with j.db.engine.connect() as c:
        rows = c.execute(select(mirror.cars_current)).fetchall()
    assert len(rows) == len(inner.cars) > 0
    end = j.db.events("run_end")[-1]
    assert end["data"]["read_only"] is True if "data" in end else True


def test_messages_are_held_not_sent(make):
    j = make(read_only=True)
    ok = j.out.send(person="Mike Mechanic", channel="sms", to="+17175550101", body="hi")
    assert ok is False and j.sms.sent == []
    m = j.db.messages()[-1]
    assert m["status"].startswith("held") and m["actual_to"] == ""
    # health alerts to the alert contacts (Marc) still go out in read-only mode (Dec 18 outage)
    j.alert("something broke")
    assert [to for to, _b in j.sms.sent] == [j.cfg.alert_phone]


def test_store_drops_every_write_and_falls_back_without_the_sheet(tmp_path):
    from jimmy.db import DB
    db = DB(f"sqlite:///{tmp_path}/r.db")
    db.create_all()
    k = FakeKintone.from_file(FIX)
    car = k.cars[0]

    class BrokenSheet:
        def snapshot(self):
            raise RuntimeError("Team tab is missing or empty")

    from jimmy.config import Config
    cfg = Config()
    cfg.read_only = True
    ro = ReadOnlyStore(cfg, db, BrokenSheet(), cars_only=k)
    ro.update_car(car.id, {"current_location": "Somewhere"})
    ro.update_step(car.steps[0].id, {"status": "Done"})
    assert ro.add_step(car.id, {"type": "Body"}) == ""
    ro.write_vendor_stats(None, None, None)
    assert k.writes == [] and ro.blocked == 4
    assert len(db.events("kintone_write_blocked")) == 4
    snap = ro.snapshot()
    assert len(snap.cars) == len(k.cars)
    assert db.events("sheet_skipped")
    cfg.read_only = False  # live: writes go through again
    ReadOnlyStore(cfg, db, k).update_car(car.id, {"current_location": "Shop"})
    assert len(k.writes) == 1


def test_starts_read_only_and_owner_switch_is_saved(tmp_path, monkeypatch):
    monkeypatch.delenv("JIMMY_READ_ONLY", raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/s.db")
    from jimmy import wiring
    from jimmy.readonly import switch
    j = wiring.build(fake=True)
    assert j.cfg.read_only is True  # safe by default
    switch(j.cfg, j.db, False, "Marc")
    j2 = wiring.build(fake=True)  # the hourly run / reports build their own Jimmy
    assert j2.cfg.read_only is False
    monkeypatch.setenv("JIMMY_READ_ONLY", "1")  # the saved choice beats the env
    assert wiring.build(fake=True).cfg.read_only is False


def test_build_wraps_real_kintone_without_calling_it(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/w.db")
    monkeypatch.setenv("JIMMY_READ_ONLY", "1")
    monkeypatch.setenv("KINTONE_DOMAIN", "example.invalid")
    monkeypatch.delenv("JIMMY_SHEET_ID", raising=False)
    from jimmy import wiring
    j = wiring.build(fake=False)
    assert isinstance(j.k, ReadOnlyStore) and j.cfg.read_only
    j.k.update_car("1", {"current_location": "x"})  # would raise on a network call
    assert j.k.blocked == 1


def test_web_buttons_off_but_sign_in_and_inbound_ok(tmp_path, monkeypatch):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("JIMMY_READ_ONLY", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/a.db")
    monkeypatch.setenv("JIMMY_INBOUND_EMAIL_SECRET", "e")
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    assert c.get("/health").json()["read_only"] is True
    r = c.post("/car/x/VIN/act", data={"action": "approve"})
    assert r.status_code == 403 and "Nothing was changed" in r.text
    assert c.post("/dashboard/act", data={}).status_code == 403
    r = c.post("/twilio/sms", data={"From": "+17175550101", "Body": "4821 yes", "NumMedia": "0"})
    assert r.status_code == 200 and "<Response>" in r.text
    assert appmod.jimmy.db.events("inbound_ignored")
    assert c.post("/email/inbound?token=e", json={"From": "a@b.c", "TextBody": "x"}).status_code == 200
    assert c.post("/dashboard/login", data={"email": "nobody@example.com"}).status_code == 200
    # People (add a person, phones, roles) is Jimmy's own database: not blocked before Go live
    assert c.post("/dashboard/people", data={"action": "add_person"}, follow_redirects=False).status_code != 403
    from jimmy.readonly import switch
    before = len(appmod.jimmy.db.events("inbound_ignored"))
    switch(appmod.jimmy.cfg, appmod.jimmy.db, False, "Marc")  # owner presses Go live
    assert c.get("/health").json()["read_only"] is False
    r = c.post("/twilio/sms", data={"From": "+17175550101", "Body": "4821 yes", "NumMedia": "0"})
    assert len(appmod.jimmy.db.events("inbound_ignored")) == before
    monkeypatch.setenv("JIMMY_READ_ONLY", "0")
    importlib.reload(appmod)


def test_bad_sheet_or_photo_settings_dont_stop_jimmy_starting(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/b.db")
    monkeypatch.setenv("JIMMY_SHEET_ID", "abc")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", "")  # sheet id in, key not yet
    monkeypatch.setenv("KINTONE_DOMAIN", "example.invalid")
    from jimmy import wiring
    j = wiring.build(fake=False)
    assert isinstance(j.k, ReadOnlyStore) and j.k.cars_only is None
    probs = j.db.events("startup_problem")
    assert any("sheet" in str(p) for p in probs)
    assert any("JIMMY_LINK_SECRET" in str(p) for p in probs)  # no secret set in this test


def test_backblaze_endpoint_without_https_works(monkeypatch):
    from jimmy.config import Config
    monkeypatch.setenv("BACKUP_S3_ENDPOINT", "s3.us-east-005.backblazeb2.com")
    assert Config().backup_endpoint == "https://s3.us-east-005.backblazeb2.com"
    monkeypatch.setenv("BACKUP_S3_ENDPOINT", "https://s3.us-east-005.backblazeb2.com/")
    assert Config().backup_endpoint == "https://s3.us-east-005.backblazeb2.com"
    from jimmy.photos import B2PhotoStore
    cfg = Config()
    cfg.backup_bucket = "b"
    B2PhotoStore(cfg)  # the exact build failure from Dec 13 is gone


def test_kintone_errors_say_why(monkeypatch):
    import httpx
    import pytest
    from jimmy.config import Config
    from jimmy.kintone import KintoneError, RealKintone

    def handler(req):
        assert "X-Cybozu-API-Token" in req.headers
        return httpx.Response(400, json={"code": "GAIA_IQ11", "message": "Field 'status' not found."})
    cfg = Config()
    cfg.kintone_car_app = "7"
    k = RealKintone(cfg, client=httpx.Client(base_url="https://x.invalid", transport=httpx.MockTransport(handler),
                                             headers={"X-Cybozu-API-Token": "SECRET"}))
    with pytest.raises(KintoneError) as e:
        k.snapshot()
    assert "status' not found" in str(e.value) and "SECRET" not in str(e.value)


def test_kintone_settings_pasted_as_addresses(monkeypatch):
    from jimmy.config import Config
    monkeypatch.setenv("KINTONE_DOMAIN", "https://glenside.kintone.com/k/")
    monkeypatch.setenv("KINTONE_CAR_APP_ID", "https://glenside.kintone.com/k/12/")
    c = Config()
    assert c.kintone_domain == "glenside.kintone.com" and c.kintone_car_app == "12"
    monkeypatch.setenv("KINTONE_CAR_APP_ID", " 12 ")
    assert Config().kintone_car_app == "12"


def test_color_found_under_any_field_code():
    import httpx
    from jimmy.config import Config
    from jimmy.kintone import RealKintone

    def rec(i, extra):
        return {"$id": {"value": str(i)}, "stock": {"value": f"S{i}"}, "status": {"value": "IN STOCK"}, **extra}
    recs = [rec(1, {"Interior_Color": {"value": "Black"}, "Exterior_Color": {"value": "Silver"},
                     "Mileage": {"value": "84,512"}, "Purchase_Source": {"value": "JL Freed"},
                     "Buyer_Name": {"value": [{"code": "marc", "name": "Marc"}]}})]

    def handler(req):
        return httpx.Response(200, json={"records": recs})
    cfg = Config()
    cfg.kintone_car_app = "7"
    cfg.kintone_steps_app = ""
    k = RealKintone(cfg, client=httpx.Client(base_url="https://x.invalid", transport=httpx.MockTransport(handler)))
    car = k.snapshot().cars[0]
    assert car.color == "Silver" and car.miles == 84512
    assert car.source == "JL Freed" and car.buyer == "Marc"
    recs[:] = [rec(2, {"color": {"value": "Red"}})]
    assert RealKintone(cfg, client=httpx.Client(base_url="https://x.invalid",
                                                transport=httpx.MockTransport(handler))).snapshot().cars[0].color == "Red"


def test_owner_picks_kintone_field_for_car_details(tmp_path, monkeypatch):
    import httpx
    from jimmy.config import Config
    from jimmy.db import DB
    from jimmy.kintone import RealKintone
    from jimmy.readonly import load
    recs = [{"$id": {"value": "1"}, "stock": {"value": "S1"}, "status": {"value": "IN STOCK"},
             "Odometer": {"value": "1200"}, "Paint": {"value": "Blue"}}]
    cfg = Config()
    cfg.kintone_car_app, cfg.kintone_steps_app = "7", ""
    db = DB(f"sqlite:///{tmp_path}/p.db")
    db.create_all()
    k = RealKintone(cfg, client=httpx.Client(base_url="https://x.invalid",
                                             transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"records": recs}))))
    car = k.snapshot().cars[0]
    assert car.miles == 1200 and car.color == "" and k.used["color"] == ""
    assert "Paint" in k.codes and k.sample["Paint"] == "Blue"
    db.put("setting:field:color", "Paint")
    load(cfg, db)
    assert k.snapshot().cars[0].color == "Blue" and k.used["color"] == "Paint"


def test_all_vehicle_details_folded_and_money_hidden_from_staff(make):
    from jimmy import carpage
    from jimmy.models import Person
    j = make()
    snap = j.k.snapshot()
    car = snap.cars[0]
    car.details = {"Exterior_Color": "Silver", "Purchase_Price": "8,500", "Trim": "EX-L"}
    html = carpage.vehicle_details(j, car, None)
    assert "<details" in html and "All vehicle details (3)" in html and "8,500" in html and "open" not in html.split(">")[0]
    staff = Person(id="t1", name="Dan Driver", kind="team", role="Driver")
    html = carpage.vehicle_details(j, car, staff)
    assert "8,500" not in html and "EX-L" in html
    assert carpage.vehicle_details(j, car, Person(id="v", name="Body", kind="vendor")) == ""


def test_kintone_details_kept(tmp_path):
    import httpx
    from jimmy.config import Config
    from jimmy.kintone import RealKintone
    recs = [{"$id": {"type": "__ID__", "value": "1"}, "stock": {"type": "SINGLE_LINE_TEXT", "value": "S1"},
             "Trim": {"type": "SINGLE_LINE_TEXT", "value": "EX-L"},
             "Options": {"type": "CHECK_BOX", "value": ["Sunroof", "Nav"]},
             "Photos": {"type": "FILE", "value": [{"fileKey": "x", "name": "a.jpg"}]},
             "Recon": {"type": "SUBTABLE", "value": []}, "Blank": {"type": "SINGLE_LINE_TEXT", "value": ""}}]
    cfg = Config()
    cfg.kintone_car_app, cfg.kintone_steps_app = "7", ""
    k = RealKintone(cfg, client=httpx.Client(base_url="https://x.invalid",
                                             transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"records": recs}))))
    d = k.snapshot().cars[0].details
    assert d == {"stock": "S1", "Trim": "EX-L", "Options": "Sunroof, Nav"}
