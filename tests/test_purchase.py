"""Purchase Type fields from Kintone on the car page and inspection forms (Marc, Dec 14)."""
import json

import httpx

from jimmy import carpage, inspections as I, purchase, todo
from jimmy.config import Config
from jimmy.kintone import RealKintone
from jimmy.models import Person

# Field names as they are on Glenside's Inventory app (Marc's screenshot, Dec 14); codes are made up.
FORM = {
    "Red_Light": ("Red / Green Light", "DROP_DOWN"),
    "Red_Light_Notes": ("Red / Green Light Notes", "SINGLE_LINE_TEXT"),
    "CR_Report": ("Incoming CR Report", "FILE"),
    "CR": ("Incoming CR", "NUMBER"),
    "Carfax_File": ("Incoming Carfax", "FILE"),
    "Carfax_Notes": ("Carfax Notes", "SINGLE_LINE_TEXT"),
    "Last_Service": ("Last Service Date", "DATE"),
    "Processing": ("Est Processing Time", "SINGLE_LINE_TEXT"),
    "Check_Notes": ("Check In Notes", "MULTI_LINE_TEXT"),
    "Pre_Existing": ("Pre-Existing Conditions", "MULTI_LINE_TEXT"),
    "Check_Photos": ("Check In Photos", "FILE"),
    "ARB_Req": ("Purchase ARB Requested", "DROP_DOWN"),
    "ARB_Notes": ("Purchase ARB Notes", "MULTI_LINE_TEXT"),
    "Purchase_Price": ("Purchase Price", "NUMBER"),
    "Inspection_Photos": ("Inspection Photos", "FILE"),
}
PRE = "Windshield\tStar in Glass\nFront Bumper\tMisaligned\nBattery\tInop\n"


def _record():
    v = {"Red_Light": "Green Light", "Red_Light_Notes": "SILVER CERTIFIED", "CR": "4.2", "Carfax_Notes": "No accidents",
         "Last_Service": "2026-08-14", "Processing": "", "Check_Notes": "", "Pre_Existing": PRE, "ARB_Req": None,
         "ARB_Notes": "", "Purchase_Price": "15200"}
    rec = {"$id": {"type": "__ID__", "value": "7"}, "stock": {"type": "SINGLE_LINE_TEXT", "value": "4901"},
           "vin": {"type": "SINGLE_LINE_TEXT", "value": "JM3KFBBMXR0387647"},
           "status": {"type": "DROP_DOWN", "value": "IN STOCK"}}
    for code, (_, typ) in FORM.items():
        if typ == "FILE":
            continue
        rec[code] = {"type": typ, "value": v.get(code)}
    rec["CR_Report"] = {"type": "FILE", "value": [{"fileKey": "fk-cr", "name": "Condition_Report_JM3KFBBMXR0387647.pdf",
                                                   "contentType": "application/pdf", "size": "797696"}]}
    rec["Carfax_File"] = {"type": "FILE", "value": [{"fileKey": "fk-fax", "name": "CARFAX Report.pdf",
                                                     "contentType": "application/pdf", "size": "1048576"}]}
    rec["Check_Photos"] = {"type": "FILE", "value": []}
    rec["Inspection_Photos"] = {"type": "FILE", "value": []}
    return rec


def _kintone(downloads=None):
    rec = _record()

    def handler(req: httpx.Request):
        if req.url.path == "/k/v1/records.json":
            return httpx.Response(200, json={"records": [rec]})
        if req.url.path == "/k/v1/app/form/fields.json":
            return httpx.Response(200, json={"properties": {c: {"label": lbl, "type": t} for c, (lbl, t) in FORM.items()}})
        if req.url.path == "/k/v1/file.json":
            if downloads is not None:
                downloads.append(req.url.params["fileKey"])
            if req.url.params["fileKey"] == "fk-cr":
                return httpx.Response(200, content=b"%PDF-cr", headers={"content-type": "application/pdf"})
            return httpx.Response(404, json={"message": "gone"})
        return httpx.Response(404)

    cfg = Config()
    cfg.kintone_car_app, cfg.kintone_steps_app = "5", ""
    cfg.kintone_vendors_app = cfg.kintone_team_app = ""
    return RealKintone(cfg, client=httpx.Client(base_url="https://k.example", transport=httpx.MockTransport(handler)))


def test_finds_every_purchase_field_by_its_kintone_name():
    types = {c: t for c, (_, t) in FORM.items()}
    labels = {c: lbl for c, (lbl, _) in FORM.items()}
    got = purchase.find_codes(types, labels)
    assert got == {"light": "Red_Light", "light_notes": "Red_Light_Notes", "cr_score": "CR", "cr_report": "CR_Report",
                   "carfax": "Carfax_File", "carfax_notes": "Carfax_Notes", "last_service": "Last_Service",
                   "est_processing": "Processing", "checkin_notes": "Check_Notes", "pre_existing": "Pre_Existing",
                   "checkin_photos": "Check_Photos", "arb_requested": "ARB_Req", "arb_notes": "ARB_Notes"}
    # the owner's pick wins, and that field isn't used twice
    got = purchase.find_codes(types, labels, {"checkin_photos": "Inspection_Photos"})
    assert got["checkin_photos"] == "Inspection_Photos"
    # no form labels (token can't read the form): the codes alone still work when they say it
    codes_only = purchase.find_codes({"Incoming_CR": "NUMBER", "Incoming_CR_Report": "FILE", "Carfax": "FILE",
                                      "Pre_Existing_Conditions": "MULTI_LINE_TEXT"}, {})
    assert codes_only == {"cr_score": "Incoming_CR", "cr_report": "Incoming_CR_Report", "carfax": "Carfax",
                          "pre_existing": "Pre_Existing_Conditions"}


def test_kintone_read_fills_purchase_and_files_download_through_jimmy():
    k = _kintone(dl := [])
    car = k.snapshot().cars[0]
    p = car.purchase
    assert p["light"] == "Green Light" and p["cr_score"] == "4.2" and p["pre_existing"] == PRE
    assert p["last_service"] == "2026-08-14" and "checkin_notes" not in p and "arb_requested" not in p
    assert p["cr_report"] == [{"name": "Condition_Report_JM3KFBBMXR0387647.pdf", "size": 797696,
                               "type": "application/pdf", "key": "fk-cr"}]
    assert k.download("fk-cr") == (b"%PDF-cr", "application/pdf") and k.download("nope") is None and dl == ["fk-cr", "nope"]
    assert k.purchase_codes["carfax"] == "Carfax_File" and "Check_Photos" in k.file_codes


def test_car_page_shows_purchase_info_grouped_and_never_to_vendors(make):
    j = make()
    snap = j.k.snapshot()
    car = snap.cars[0]
    car.purchase = _kintone().snapshot().cars[0].purchase
    html = carpage.render(j, snap, car, carpage.path(j.cfg, car))
    assert "<h2 id=purchase>Purchase info</h2>" in html
    for want in ("class='lt g'>Green Light", "SILVER CERTIFIED", "<span class=cr>4.2</span>", "No accidents",
                 "Aug 14, 2026", "<b>Windshield</b> · Star in Glass", "Pre-existing conditions (3)",
                 "/kfile/cr_report/0", "Condition_Report_JM3KFBBMXR0387647.pdf", "(779 KB)", "(1.0 MB)"):
        assert want in html, want
    assert "fk-cr" not in html  # Kintone's file key never goes on a page
    vendor = Person(id="v", name="Bucks Glass Co", kind="vendor")
    assert "Purchase info" not in carpage.render(j, snap, car, carpage.path(j.cfg, car), vendor)
    car.purchase = {}
    assert "Nothing in the Purchase Type fields" in carpage.render(j, snap, car, carpage.path(j.cfg, car))


def test_inspection_form_shows_purchase_info():
    from types import SimpleNamespace as N
    car = N(purchase={"light": "Red Light", "pre_existing": PRE, "cr_score": "2.1"})
    box = purchase.form_box(car, "/car/x/VIN")
    assert "3 pre-existing conditions" in box and "class='lt r'>Red Light" in box and "<details class=pi open" in box
    assert "No purchase info" in purchase.form_box(N(purchase={}), "/car/x/VIN")


def test_file_route_proxies_kintone_and_blocks_vendors(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/p.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    monkeypatch.setenv("JIMMY_INSPECTIONS_START", "2026-12-11")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    j = appmod.jimmy
    raw = _kintone()
    j.kintone_raw = raw
    files = raw.snapshot().cars[0].purchase
    orig = j.k.snapshot

    def snap_with_purchase():
        s = orig()
        for x in s.cars:
            if x.stock == "4810":
                x.purchase = files
        return s
    monkeypatch.setattr(j.k, "snapshot", snap_with_purchase)
    car = next(x for x in j.k.snapshot().cars if x.stock == "4810")
    path = carpage.path(j.cfg, car)
    me = todo.code(j.cfg, "Sam Manager", j.db)
    page = c.get(f"{path}?me={me}").text
    assert "Purchase and check-in info: light, CR, Carfax, 3 pre-existing conditions" in page  # on the check-in form
    assert I.needs_checkin(j, car)
    r = c.get(f"{path}/kfile/cr_report/0")
    assert r.status_code == 200 and r.content == b"%PDF-cr" and r.headers["content-type"] == "application/pdf"
    assert 'filename="Condition_Report_JM3KFBBMXR0387647.pdf"' in r.headers["content-disposition"]
    assert c.get(f"{path}/kfile/carfax/0").status_code == 404  # Kintone said no
    assert c.get(f"{path}/kfile/cr_report/5").status_code == 404
    assert c.get(f"{path}/kfile/light/0").status_code == 404  # not a file item
    assert c.get(f"/car/wrongcode/{car.vin}/kfile/cr_report/0").status_code == 404
    assert any(e["kind"] == "purchase_file_opened" for e in j.db.events())
    vendor = next(p for p in j.k.snapshot().vendors)
    monkeypatch.setattr(appmod, "_viewer", lambda snap, m: vendor if m == "v" else None)
    assert c.get(f"{path}/kfile/cr_report/0?me=v").status_code == 403


def test_owner_settings_lists_and_saves_purchase_picks(make):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from jimmy import dashboard
    from tests.test_dashboard import sign_in
    j = make()
    j.cfg.owner_emails = ["boss@example.com"]
    raw = _kintone()
    raw.snapshot()
    j.kintone_raw = raw
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/owner").text
    assert "Purchase info (check-in, final inspection and car page)" in page
    assert "from <code>Incoming CR Report</code>" in page and "name='p_checkin_photos'" in page
    assert "Inspection Photos (Inspection_Photos)" in page.split("name='p_checkin_photos'")[1].split("</select>")[0]
    c.post("/dashboard/owner", data={"action": "apply_fields", "show": ["CR"], "p_checkin_photos": "Inspection_Photos",
                                     "p_light": "not_a_field"})
    assert j.cfg.purchase_picks == {"checkin_photos": "Inspection_Photos"}
    assert json.dumps("Inspection_Photos") in json.dumps([e["data"] for e in j.db.events() if e["kind"] == "dash_fields_picked"])
