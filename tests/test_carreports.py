"""Carfax and condition reports from Google Drive (Marc, Dec 22). The readings are what the real reports in the
folders say: a 2024 Camry's Carfax, a Manheim report on a ProMaster City, America's on a Sequoia, Garden Spot's listing."""
import json
from dataclasses import replace
from datetime import date

import httpx
import pytest

from jimmy import brain, carpage, carreports as R, knownissues, purchase, roles, teamedits, todo
from jimmy.models import IN_STOCK, LOC_LOT, Car, Person
from jimmy.readonly import ReadOnlyStore
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inspections import _fake

CAMRY, RAM, SEQUOIA, FIAT = "4T1G11AK8RU203043", "ZFBHRFBB6L6P14214", "7SVAAABA3TX074317", "ZFBCFYCT0GP336996"
FAX = {"vin": CAMRY, "report_date": "2026-09-10", "owners": 1, "use": "Personal",
       "damage": [{"date": "2024-01-27", "accident": False, "severity": "minor", "where": "rear"}],
       "total_loss": False, "structural_damage": False, "airbag_deployed": False, "odometer_problem": False,
       "title_brands": [], "open_recalls": 0, "recall_text": "", "warranty": "Basic warranty expired",
       "service_records": 7, "last_service_date": "2026-03-05", "last_service_what": "oil and filter changed"}


def _cr(vin, rows, **kw):
    return {"vin": vin, "has_condition": True, "expected_rows": None, "grade": None, "light": "none", "announcements": [],
            "serious": [], "notes": "", "rows": [{"description": d, "condition": c, "section": "exterior"} for d, c in rows], **kw}


MANHEIM = _cr(RAM, [("Windshield", "Star in Glass"), ("Front Bumper", "Chipped"), ("RF Fender", "Scratch Heavy")], expected_rows=3,
              grade="3.5", announcements=["Return Advantage", "Silver Certified"], serious=["Warning light on: Engine"])
AMERICAS = _cr(SEQUOIA, [("LF Mirror", "Broken"), ("Hood", "Heavy Mult Scratches")], grade="4.0", light="green",
               announcements=["Green Light, 4.0 Cr Grade"])
LISTING = _cr(FIAT, [], has_condition=False)


class FakeDrive:
    def __init__(self):
        self.f, self.downloads, self.broken = {k: [] for k in R.KINDS}, [], None

    def add(self, kind, name, reading, day="2026-12-14", body="", **kw):
        blob = ("%PDF " + body + " READING" + json.dumps(reading)).encode()
        f = {"id": f"d{sum(map(len, self.f.values()))}", "name": name, "mimeType": "application/pdf", "createdTime": f"{day}T12:00:00.000Z",
             "modifiedTime": f"{day}T12:00:00.000Z", "size": str(len(blob)), "md5Checksum": str(hash(blob)), "blob": blob, **kw}
        self.f[kind].append(f)
        return f

    def folder_name(self, folder):
        if self.broken:
            raise self.broken
        return "folder"

    def files(self, folder):
        return self.f[next(k for k, v in R.FOLDER.items() if v == folder)]

    def download(self, fid):
        self.downloads.append(fid)
        return next(f["blob"] for fs in self.f.values() for f in fs if f["id"] == fid)


def _setup(j):
    j.drive = FakeDrive()
    if not isinstance(j.k, ReadOnlyStore):
        j.k = ReadOnlyStore(j.cfg, j.db, j.k)  # as the real app wires it: the reports fill the snapshot there
    for cid, vin, ymm in (("camry", CAMRY, ("2024", "Toyota", "Camry SE")), ("ram", RAM, ("2020", "Ram", "ProMaster City")),
                          ("seq", SEQUOIA, ("2026", "Toyota", "Sequoia")), ("fiat", FIAT, ("2016", "Fiat", "500X"))):
        _fake(j).cars.append(Car(id=cid, stock=vin[-6:], vin=vin, year=ymm[0], make=ymm[1], model=ymm[2], status=IN_STOCK,
                                 purchase_date=date(2026, 12, 10), location_type=LOC_LOT, current_location="Main lot"))
    return j.drive


def _car(j, cid):
    return j.k.snapshot().car(cid)


def _boss():
    return Person(id="b", name="Boss", kind="team", role="Owner")


@pytest.mark.parametrize("name,vin", [
    (f"CARFAX Vehicle History Report for this 2024 TOYOTA CAMRY SE_ {CAMRY}.pdf", CAMRY),
    ("Condition_Report-ZACCJBAW0GPD58678_compressed.pdf", "ZACCJBAW0GPD58678"),
    ("Condition_Report_Z900294_compressed.pdf", "Z900294"),
    (f"Vehicle _ Detail _ America's Marketplace_{SEQUOIA}.pdf", SEQUOIA),
    ("Vehicle _ Detail _ America's Marketplace.pdf", ""),
])
def test_vin_from_the_real_file_names(name, vin):
    assert R.name_vin(name) == vin


def test_reads_both_and_fills_the_car(make):
    j = make()
    d = _setup(j)
    d.add("carfax", f"CARFAX Vehicle History Report for this 2024 TOYOTA CAMRY SE_ {CAMRY}.pdf", FAX)
    d.add("cr", f"Vehicle _ Detail _ America's Marketplace_{SEQUOIA}.pdf", AMERICAS)
    out = R.sync(j)
    assert (out["found"], out["read"], out["failed"], out["error"]) == (2, 2, 0, None)
    p = _car(j, "camry").purchase
    assert p["carfax_notes"] == ("Damage reported 1/27/24 (minor, rear). 1 owner, personal. No title problems. No open recalls. "
                                 "Basic warranty expired. 7 service records, last serviced 3/5/26: oil and filter changed.")
    assert p["last_service"] == "2026-03-05" and set(p["from_reports"]) == {"carfax", "carfax_notes", "last_service"}
    c = _car(j, "seq")
    assert c.purchase["pre_existing"] == "LF Mirror\tBroken\nHood\tHeavy Mult Scratches"
    assert (c.purchase["light"], c.purchase["cr_score"]) == ("Green Light", "4.0")
    html = purchase.section(c, "/car/x/y")
    assert "read from the report" in html and "/kfile/cr_report/0" in html and "<b>LF Mirror</b>" in html
    assert purchase.file_for(j, c, "cr_report", 0)[0].startswith(b"%PDF")
    assert [i["text"] for i in knownissues.issues(j, c) if i["source"] == "Pre-existing (CR)"]
    assert R.needs_look(j) == []
    assert len(d.downloads) == 2
    assert R.sync(j)["read"] == 0 and len(d.downloads) == 2  # never paid for twice


def test_kintone_and_old_import_win(make):
    j = make()
    d = _setup(j)
    next(c for c in _fake(j).cars if c.id == "seq").purchase = {"pre_existing": "Typed\tBy hand", "light": "Red Light"}
    d.add("cr", f"Condition_Report_{SEQUOIA}.pdf", AMERICAS)
    R.sync(j)
    p = _car(j, "seq").purchase
    assert (p["pre_existing"], p["light"], p["cr_score"]) == ("Typed\tBy hand", "Red Light", "4.0")
    assert set(p["from_reports"]) == {"cr_report", "cr_score"}


def test_serious_items_are_flagged_and_a_person_clears_them(make):
    j = make()
    d = _setup(j)
    d.add("cr", f"Condition_Report_{RAM}.pdf", MANHEIM)
    R.sync(j)
    r = R.needs_look(j)[0]
    assert r["flags"] == ["Warning light on: Engine"]  # the prompt skips Interior rows, but this must not be missed
    assert "CR: Warning light on: Engine" in purchase.form_box(_car(j, "ram"), "/x")
    assert "Checked" not in R.act(j, j.k.snapshot(), Person(id="v", name="V", kind="vendor"), {"action": "checked", "id": str(r["id"])})
    R.act(j, j.k.snapshot(), _boss(), {"action": "checked", "id": str(r["id"])})
    assert R.needs_look(j) == [] and "Warning light on" in purchase.section(_car(j, "ram"), "/x")  # still shown on the car


def test_count_that_does_not_match(make):
    j = make()
    _setup(j).add("cr", f"Condition_Report_{RAM}.pdf", {**MANHEIM, "expected_rows": 20, "serious": []})
    R.sync(j)
    assert R.needs_look(j)[0]["flags"] == ["Jimmy read 3 items but the report says 20. Compare the list with the report."]
    snap = j.k.snapshot()
    assert "pre_existing" not in dict(R.to_write(j, snap)[0][1])  # not good enough for Kintone until someone checked
    R.act(j, snap, _boss(), {"action": "checked", "id": str(R.needs_look(j)[0]["id"])})
    assert "pre_existing" in dict(R.to_write(j, j.k.snapshot())[0][1])


def test_listing_without_a_condition_section_never_says_no_damage(make):
    j = make()
    _setup(j).add("cr", f"Condition_Report_{FIAT}.pdf", LISTING)
    R.sync(j)
    html = purchase.section(_car(j, "fiat"), "/x")
    assert "no condition section" in html and "no damage" not in html
    assert "no condition section" in R.needs_look(j)[0]["flags"][0]


def test_clean_report_says_no_damage(make):
    j = make()
    _setup(j).add("cr", f"Condition_Report_{FIAT}.pdf", _cr(FIAT, [], expected_rows=0))
    R.sync(j)
    assert "lists no damage" in purchase.section(_car(j, "fiat"), "/x") and not R.needs_look(j)


def test_wrong_vin_inside_fills_nothing_until_a_person_picks(make):
    j = make()
    _setup(j).add("carfax", f"CARFAX_{RAM}.pdf", FAX)  # saved under the Ram's VIN, but it's the Camry's
    R.sync(j)
    assert not (_car(j, "ram").purchase or {}).get("carfax")
    r = R.needs_look(j)[0]
    assert r["status"] == R.WRONG and CAMRY in r["flags"][0]
    assert "Camry" not in R.act(j, j.k.snapshot(), _boss(), {"action": "attach", "id": str(r["id"]), "stock": "nope"})
    n = len(j.drive.downloads)
    R.act(j, j.k.snapshot(), _boss(), {"action": "attach", "id": str(r["id"]), "stock": CAMRY[-6:]})
    assert _car(j, "camry").purchase["carfax_notes"] and not (_car(j, "ram").purchase or {}).get("carfax")
    assert len(j.drive.downloads) == n


def test_short_vin_waiting_and_old_files(make):
    j = make()
    d = _setup(j)
    d.add("cr", f"Condition_Report_{RAM[-7:]}_compressed.pdf", MANHEIM)
    d.add("cr", "Condition_Report_1FTFW1E50KFA00001.pdf", AMERICAS)  # a car that isn't in Kintone
    d.add("carfax", f"CARFAX_{CAMRY}.pdf", FAX, day="2026-07-01")  # from the last time we owned it
    R.sync(j)
    assert _car(j, "ram").purchase["cr_score"] == "3.5"
    assert [r["vin"] for r in R.waiting(j)] == ["1FTFW1E50KFA00001"] and len(d.downloads) == 1
    assert not (_car(j, "camry").purchase or {}).get("carfax")
    _fake(j).cars.append(Car(id="f150", stock="A00001", vin="1FTFW1E50KFA00001", purchase_date=date(2026, 12, 14)))
    d.f["cr"][1]["blob"] = b"%PDF READING" + json.dumps({**AMERICAS, "vin": "1FTFW1E50KFA00001"}).encode()
    R.sync(j)  # the car showed up in Kintone: it sorts itself out
    assert not R.waiting(j) and _car(j, "f150").purchase["pre_existing"]


def test_no_vin_in_the_name_a_person_picks_or_ignores(make):
    j = make()
    d = _setup(j)
    d.add("cr", "Vehicle _ Detail _ America's Marketplace.pdf", AMERICAS)
    d.add("cr", "scan.pdf", AMERICAS)
    R.sync(j)
    a, b = sorted(R.waiting(j), key=lambda r: r["id"])
    R.act(j, j.k.snapshot(), _boss(), {"action": "attach", "id": str(a["id"]), "stock": SEQUOIA[-6:]})
    R.act(j, j.k.snapshot(), _boss(), {"action": "ignore", "id": str(b["id"])})
    n = len(d.downloads)
    R.sync(j)
    assert _car(j, "seq").purchase["pre_existing"] and not R.waiting(j) and len(d.downloads) == n + 1


def test_vin_from_the_text_inside(make):
    from io import BytesIO

    from reportlab.pdfgen import canvas
    b = BytesIO()
    c = canvas.Canvas(b)
    c.drawString(72, 700, f"VIN: {SEQUOIA}")
    c.save()
    j = make()
    _setup(j)
    assert R.text_vin(b.getvalue(), j.k.snapshot().cars) == SEQUOIA
    assert R.text_vin(b"junk", j.k.snapshot().cars) == ""


def test_newest_file_wins_and_copies_cost_nothing(make):
    j = make()
    d = _setup(j)
    d.add("cr", f"Condition_Report_{SEQUOIA}.pdf", AMERICAS, day="2026-12-12")
    R.sync(j)
    f = d.add("cr", f"Condition_Report_{SEQUOIA} (1).pdf", AMERICAS, day="2026-12-13")
    R.sync(j)
    assert len(d.downloads) == 1 and [r["status"] for r in R.rows(j)] == [R.REPLACED, R.READ]
    d.add("cr", f"Condition_Report_{SEQUOIA}_new.pdf", {**AMERICAS, "grade": "3.1"}, day="2026-12-14")
    R.sync(j)
    assert _car(j, "seq").purchase["cr_score"] == "3.1" and f["id"] not in d.downloads
    d.f["cr"][2].update(blob=b"%PDF READING" + json.dumps({**AMERICAS, "grade": "2.9"}).encode(), md5Checksum="changed")
    R.sync(j)  # the same file replaced in Drive
    assert _car(j, "seq").purchase["cr_score"] == "2.9"


def test_unreadable_file_stops_after_three_tries(make):
    j = make()
    d = _setup(j)
    d.add("cr", f"Condition_Report_{SEQUOIA}.pdf", AMERICAS)["blob"] = b"%PDF no reading here"
    for _ in range(5):
        R.sync(j)
    assert len(d.downloads) == R.TRIES and R.needs_look(j)[0]["status"] == R.FAILED


def test_monthly_limit_and_cost(make):
    j = make()
    d = _setup(j)
    assert R.cost_of("claude-opus-5-5", {"in": 10_000, "out": 1_000}) == pytest.approx(0.06)
    j.db.put(R.KEY_CAP, "0")
    d.add("cr", f"Condition_Report_{SEQUOIA}.pdf", AMERICAS)
    assert R.sync(j)["capped"] and not d.downloads
    assert "limit in Settings" in R.render(j, j.k.snapshot(), _boss())


def test_folder_not_shared_says_what_to_do(make):
    j = make()
    d = _setup(j)
    j.cfg.google_service_account_json = json.dumps({"type": "service_account", "client_email": "jimmy@x.iam", "private_key": "k"})
    req = httpx.Request("GET", "https://www.googleapis.com/x")
    d.broken = httpx.HTTPStatusError("x", request=req, response=httpx.Response(404, request=req, text="notFound"))
    assert "Share it with jimmy@x.iam as Viewer" in R.sync(j)["error"]
    d.broken = httpx.HTTPStatusError("x", request=req, response=httpx.Response(403, request=req, text="accessNotConfigured"))
    assert "Google Drive API is turned off" in R.sync(j)["error"]
    assert R.sync(j)["busy"] if j.db.put(R.K_LOCK, j.now().isoformat()) else True


def test_no_google_key_is_not_an_error_in_the_hourly_run(make):
    j = make()
    j.cfg.google_service_account_json = ""
    assert "GOOGLE_SERVICE_ACCOUNT_JSON" in R.hourly(j)


class Raw:
    def __init__(self):
        self.purchase_codes = {"pre_existing": "Pre_Existing", "cr_score": "Incoming_CR", "carfax_notes": "Carfax_Notes"}
        self.puts = []

    def _put(self, app, rid, rec):
        self.puts.append((rid, rec))


def test_kintone_is_written_only_when_turned_on_and_only_blanks(make):
    j = make()
    d = _setup(j)
    j.kintone_raw, j.cfg.kintone_car_app, j.cfg.read_only = Raw(), "7", False
    next(c for c in _fake(j).cars if c.id == "seq").purchase = {"cr_score": "4.2"}
    d.add("cr", f"Condition_Report_{SEQUOIA}.pdf", AMERICAS)
    d.add("carfax", f"CARFAX_{CAMRY}.pdf", FAX)
    R.sync(j)
    assert not j.kintone_raw.puts  # off to start
    snap = j.k.snapshot()
    links = {f"folder_{k}": R.FOLDER_URL + v for k, v in R.FOLDER.items()}
    assert "fills the blank" in R.save_settings(j, snap, "Boss", {**links, "cap": "100", "write": "1"})
    j.cfg.read_only = True
    assert R.sync(j)["written"] == 0 and not j.kintone_raw.puts
    j.cfg.read_only = False
    assert R.sync(j)["written"] == 2
    puts = dict(j.kintone_raw.puts)
    assert puts["seq"] == {"Pre_Existing": {"value": "LF Mirror\tBroken\nHood\tHeavy Mult Scratches"}}  # the typed 4.2 stays
    assert list(puts["camry"]) == ["Carfax_Notes"]  # no Last Service field on this form: skipped


def test_settings_say_no_to_bad_values(make):
    j = make()
    snap = j.k.snapshot()
    links = {f"folder_{k}": R.FOLDER_URL + v for k, v in R.FOLDER.items()}
    assert "paste the link" in R.save_settings(j, snap, "B", {**links, "folder_cr": "hello", "cap": "1"})
    assert "same folder" in R.save_settings(j, snap, "B", {**links, "folder_cr": links["folder_carfax"], "cap": "1"})
    assert "dollars" in R.save_settings(j, snap, "B", {**links, "cap": "lots"})
    assert R.save_settings(j, snap, "B", {**links, "cap": "25"}) == "Saved." and R.cap(j) == 25 and not R.write_on(j)


def test_page_list_and_settings(site):  # noqa: F811
    j, c, _ = site
    d = _setup(j)
    d.add("cr", f"Condition_Report_{RAM}.pdf", MANHEIM)
    d.add("cr", "<b>odd</b>.pdf", AMERICAS)
    R.sync(j)
    assert c.get("/dashboard/carreports", follow_redirects=False).status_code == 303
    sign_in(j, c, "boss@example.com")
    t = c.get("/dashboard/carreports").text
    assert "Warning light on: Engine" in t and "&lt;b&gt;odd" in t and "<b>odd</b>" not in t and "/training/carreports" in t
    rid = R.needs_look(j)[0]["id"]
    f = c.get(f"/dashboard/carreports/file/{rid}")
    assert f.status_code == 200 and f.headers["content-type"] == "application/pdf"
    assert c.get("/dashboard/carreports/file/999").status_code == 404
    snap = j.k.snapshot()
    who = R.people(j, snap)[0]
    assert "carrep:look" in [x.id for x in R.tasks(j, snap, who)] and any(x.id == "carrep:look" for x in todo.tasks_for(j, snap, who))
    r = c.post("/dashboard/carreports", data={"action": "checked", "id": rid}, follow_redirects=False)
    assert r.status_code == 303 and "carrep:look" not in [x.id for x in R.tasks(j, j.k.snapshot(), who)]
    assert "carreports" in c.get("/dashboard/settings/connections").text
    car = _car(j, "ram")
    assert "From the reports" in c.get("/dashboard" + carpage.path(j.cfg, car)).text


def test_what_claude_is_asked_for():
    assert "Manheim-style reports" in brain._cr_rules()
    for s in (brain.CR_SCHEMA, brain.CARFAX_SCHEMA):
        assert s["additionalProperties"] is False and set(s["required"]) == set(s["properties"])
    assert set(brain.CARFAX_SCHEMA["properties"]) == set(FAX) and set(brain.CR_SCHEMA["properties"]) == set(MANHEIM)


# ---- cars missing a report (Marc, Dec 22) ----------------------------------------------------------
def _getter(j):
    """Someone with the Carfax & CRs role."""
    _fake(j).team.append(Person(id="g", name="Gail Getter", kind="team", role="Carfax & CRs", mobile="717-555-0288", opted_in=True))


def _texts(j, kind="car_reports"):
    return [m for m in j.db.messages() if (m.get("provider_id") or "") == kind or "Carfax or CR" in (m["body"] or "")]


def _new(j, cid, vin, day=date(2026, 12, 14)):
    _fake(j).cars.append(Car(id=cid, stock=vin[-6:], vin=vin, year="2019", make="Chevrolet", model="Colorado", status=IN_STOCK,
                             purchase_date=day, location_type=LOC_LOT, current_location="Main lot"))


def test_every_car_missing_a_report_is_one_item_new_ones_first(make):
    j = make()
    d = _setup(j)
    for c in _fake(j).cars:
        c.purchase_date = date(2026, 11, 1)
    d.add("cr", f"Condition_Report_{RAM}.pdf", MANHEIM)
    d.add("carfax", f"CARFAX_{CAMRY}.pdf", FAX)
    R.hourly(j)
    who = R.people(j, j.k.snapshot())[0]
    t = next(x for x in R.tasks(j, j.k.snapshot(), who) if x.id.startswith("carrep:m"))
    assert not t.urgent and "in stock need" in t.title
    by = {g.car.id: g for g in R.gaps(j, j.k.snapshot())}
    assert by["ram"].need == ["carfax"] and by["camry"].need == ["cr"] and by["seq"].need == ["carfax", "cr"]
    _new(j, "zr2", "1GCGTEEN9K1129066")
    gs = R.gaps(j, j.k.snapshot())
    assert gs[0].car.id == "zr2" and gs[0].new and not gs[1].new
    ts = [x for x in R.tasks(j, j.k.snapshot(), who) if x.id != "carrep:look"]
    assert [x.id for x in ts] == ["carrep:new"] and ts[0].urgent and ts[0].title == "1 new car needs a Carfax or CR"
    assert "stock 129066: needs Carfax and CR" in ts[0].detail and f"Also {len(gs) - 1} cars already in stock" in ts[0].detail


def test_a_grade_alone_is_not_a_condition_report(make):
    j = make()
    _setup(j)
    _fake(j).cars[-1].purchase = {"cr_score": "3.5", "carfax_notes": "1 owner"}
    assert next(g for g in R.gaps(j, j.k.snapshot()) if g.car.id == "fiat").need == ["cr"]


def test_backlog_is_never_texted_and_new_cars_share_one_text(make):
    j = make()
    d = _setup(j)
    _getter(j)
    R.hourly(j)
    assert _texts(j) == []
    _new(j, "a", "1GCGTEEN9K1129066")
    _new(j, "b", "1GCGTEEN9K1129067")
    _new(j, "c", "1GCGTEEN9K1129068")
    d.add("cr", "Condition_Report_1GCGTEEN9K1129068.pdf", {**MANHEIM, "vin": "1GCGTEEN9K1129068"})
    d.add("carfax", "CARFAX_1GCGTEEN9K1129068.pdf", {**FAX, "vin": "1GCGTEEN9K1129068"})
    R.hourly(j)
    got = _texts(j)
    assert len(got) == 1 and "2 new cars need a Carfax or CR" in got[0]["body"] and "129068" not in got[0]["body"]
    _new(j, "e", "1GCGTEEN9K1129069")
    R.hourly(j)
    assert len(_texts(j)) == 1  # too soon: it waits for the next text
    j.db.put(R.K_TOLD, "2026-01-01T00:00:00+00:00")
    R.hourly(j)
    assert len(_texts(j)) == 2 and "129069" in _texts(j)[-1]["body"] + _texts(j)[0]["body"]
    j.db.put(R.K_TOLD, "2026-01-01T00:00:00+00:00")
    R.hourly(j)
    assert len(_texts(j)) == 2


def test_read_only_sends_nothing(make):
    j = make()
    _setup(j)
    _getter(j)
    R.hourly(j)
    j.cfg.read_only = True
    _new(j, "a", "1GCGTEEN9K1129066")
    R.hourly(j)
    assert _texts(j) == []


def test_not_available_and_undo(make):
    j = make()
    _setup(j)
    form = {"action": "na", "car": "seq", "kind": "cr"}
    assert "marked not available" in R.act(j, j.k.snapshot(), _boss(), form)
    assert next(g for g in R.gaps(j, j.k.snapshot()) if g.car.id == "seq").need == ["carfax"]
    R.act(j, j.k.snapshot(), _boss(), {**form, "kind": "carfax"})
    assert "seq" not in [g.car.id for g in R.gaps(j, j.k.snapshot())]
    assert "back on the list" in R.act(j, j.k.snapshot(), _boss(), {**form, "action": "want"})
    assert next(g for g in R.gaps(j, j.k.snapshot()) if g.car.id == "seq").need == ["cr"]
    assert R.act(j, j.k.snapshot(), Person(id="v", name="V", kind="vendor", role=""), form).startswith("Only")


def test_the_role_gets_the_work_and_only_that_page(site):  # noqa: F811
    j, c, _ = site
    _setup(j)
    p = next(p for p in j.k.snapshot().team if p.email and not roles.can_sign_in(j, p))
    teamedits.add_tag(j.db, p, {R.ROLE: [roles.ALL]})
    snap = j.k.snapshot()
    assert [x.name for x in R.people(j, snap)] == [p.name]
    assert any(x.id == "carrep:new" for x in todo.tasks_for(j, snap, snap.person(p.name)))
    assert not R.tasks(j, snap, _boss())
    sign_in(j, c, p.email)
    t = c.get("/dashboard/carreports").text
    assert "Cars missing a report" in t and "Not available" in t and "/dashboard/costs" not in t
    assert c.get("/dashboard/costs", follow_redirects=False).headers["location"] == "/dashboard/carreports"
    r = c.post("/dashboard/carreports", data={"action": "na", "car": "seq", "kind": "cr"}, follow_redirects=False)
    assert r.status_code == 303 and R._json(j.db.get(R.NA + "seq"), {})["cr"]["by"] == p.name
    assert c.post("/dashboard/carreports/settings", data={}, follow_redirects=False).status_code == 404


def test_connor_starts_with_the_role_once(make):
    j = make()
    _setup(j)
    _fake(j).team.append(Person(id="c", name="Connor Sample", kind="team", role="Owner", email="c@example.com"))
    R.hourly(j)
    snap = j.k.snapshot()
    assert [p.name for p in R.holders(j, snap)] == ["Connor Sample"]
    p = snap.person("Connor Sample")
    assert roles.has(j, p, "Owner")
    teamedits.add_tag(j.db, p, {"Owner": [roles.ALL]})  # unticked on People: it stays off
    R.hourly(j)
    assert R.holders(j, j.k.snapshot()) == []


def test_conditions_show_on_the_car_and_the_check_in_form_with_nothing_in_kintone(site):  # noqa: F811
    """Marc, Dec 22: they don't go into Kintone at all, so Ben reads them in Jimmy."""
    j, c, _ = site
    d = _setup(j)
    _fake(j).team.append(Person(id="ben", name="Ben Checker", kind="team", role="Inspector", inspects="Check-in, Final"))
    d.add("cr", f"Condition_Report_{RAM}.pdf", MANHEIM)
    R.hourly(j)
    assert not R.write_on(j) and not next(x for x in _fake(j).cars if x.id == "ram").purchase
    car = _car(j, "ram")
    snap = j.k.snapshot()
    page = carpage.render(j, snap, car, carpage.path(j.cfg, car), snap.person("Ben Checker"), "me", "", "", "")
    sign_in(j, c, "boss@example.com")
    for t in (page, c.get("/dashboard" + carpage.path(j.cfg, car)).text):
        assert "Pre-existing conditions" in t and "Star in Glass" in t and "Scratch Heavy" in t and "Warning light on: Engine" in t
    form = page[page.index("id=inspect"):]
    assert "class=pi" in form and "Star in Glass" in form and "Warning light on: Engine" in form
