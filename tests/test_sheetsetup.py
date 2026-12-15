"""Connecting the Jimmy Lists sheet from Owner settings: paste the link, share with
Jimmy's email, Test connection says plainly what's wrong (jimmy/sheetsetup.py)."""
import json

import httpx
import pytest

from jimmy import sheetsetup
from jimmy.config import sheet_id_from
from tests.test_dashboard import sign_in, site  # noqa: F401  (fixture)
from tests.test_sheets import tabs_from_fixture

SID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-"
BOT = "jimmy@jimmy-123.iam.gserviceaccount.com"
KEYJSON = json.dumps({"type": "service_account", "client_email": BOT, "private_key": "-----BEGIN PRIVATE KEY-----x"})


def test_link_or_id_both_work():
    assert sheet_id_from(f"https://docs.google.com/spreadsheets/d/{SID}/edit?gid=0#gid=0") == SID
    assert sheet_id_from(f"  \"https://docs.google.com/spreadsheets/u/1/d/{SID}/edit\" ") == SID
    assert sheet_id_from(SID) == SID and sheet_id_from("") == ""
    assert sheet_id_from(f"https://drive.google.com/open?id={SID}") == SID


def test_link_in_render_env_works(monkeypatch):
    from jimmy.config import Config
    monkeypatch.setenv("JIMMY_SHEET_ID", f"https://docs.google.com/spreadsheets/d/{SID}/edit#gid=0")
    assert Config().sheet_id == SID


@pytest.mark.parametrize("raw,says", [
    ("", "blank in Render"),
    ("{\"type\": \"service_account\", ", "isn't the whole key file"),
    (json.dumps({"installed": {"client_id": "x"}}), "OAuth client"),
    (json.dumps({"type": "service_account", "client_email": BOT}), "missing parts"),
])
def test_key_problems_in_plain_words(raw, says):
    from types import SimpleNamespace
    email, problem = sheetsetup.key_info(SimpleNamespace(google_service_account_json=raw))
    assert says in problem


def _sheet(handler):
    from types import SimpleNamespace
    return SimpleNamespace(http=httpx.Client(base_url="https://sheets.googleapis.com/v4/spreadsheets",
                                             transport=httpx.MockTransport(handler)),
                           _h=lambda: {"Authorization": "Bearer x"}, fetch=lambda: tabs_from_fixture())


def _google(meta=None, err=None, edit=200, tabs=None):
    tabs = tabs if tabs is not None else list(tabs_from_fixture())

    def handler(req):
        if req.url.path.endswith(":batchUpdate"):
            return httpx.Response(edit, json={} if edit == 200 else {"error": {"message": "The caller does not have permission"}})
        if err:
            return httpx.Response(err[0], json={"error": {"code": err[0], "message": err[1]}})
        return httpx.Response(200, json=meta or {"properties": {"title": "Jimmy Lists"},
                                                  "sheets": [{"properties": {"title": t}} for t in tabs]})
    return handler


@pytest.fixture
def ready(make):
    j = make()
    j.cfg.sheet_id, j.cfg.google_service_account_json = SID, KEYJSON
    return j


def test_good_sheet_all_green(ready):
    lines = sheetsetup.check(ready, _sheet(_google(tabs=["vendors", *list(tabs_from_fixture())[1:], "Notes"])))
    assert not any(lvl == "bad" for lvl, _ in lines), lines  # the sample has rows without map pins (warn)
    text = " ".join(t for _, t in lines)
    assert "\"Jimmy Lists\"" in text and "All the tabs are there" in text and "can edit" in text
    assert "'vendors' (read as Vendors)" in text and "Other tabs Jimmy ignores: Notes" in text
    assert ready.db.get(sheetsetup.LAST)


@pytest.mark.parametrize("err,says", [
    ((404, "Requested entity was not found."), "no sheet at that link"),
    ((403, "The caller does not have permission"), f"add {BOT}"),
    ((403, "Google Sheets API has not been used in project 123 before or it is disabled. Enable it by visiting "
           "https://console.developers.google.com/apis/api/sheets.googleapis.com/overview?project=123 then retry."),
     "project=123"),
    ((400, "This operation is not supported for this document"), "Save as Google Sheets"),
])
def test_google_errors_say_what_to_do(ready, err, says):
    lines = sheetsetup.check(ready, _sheet(_google(err=err)))
    assert lines[-1][0] == "bad" and says in lines[-1][1], lines


def test_viewer_only_and_missing_tab(ready):
    tabs = [t for t in tabs_from_fixture() if t != "Team"]
    lines = sheetsetup.check(ready, _sheet(_google(edit=403, tabs=tabs)))
    bad = [t for lvl, t in lines if lvl == "bad"]
    assert any("No tab named Team" in t for t in bad) and any("from Viewer to Editor" in t for t in bad)


def test_no_link_or_no_key(make):
    j = make()
    j.cfg.sheet_id, j.cfg.google_service_account_json = "", ""
    text = " ".join(t for _, t in sheetsetup.check(j))
    assert "No sheet link yet" in text and "GOOGLE_SERVICE_ACCOUNT_JSON is blank" in text


def test_pasted_link_wins_over_render_and_rewires_without_restart(make):
    from jimmy.readonly import ReadOnlyStore
    from jimmy.sheets import FakeSheet, SheetBackedStore
    j = make()
    base = j.k
    j.k = ReadOnlyStore(j.cfg, j.db, base)
    j.kintone_raw = object()  # a real (not practice) Jimmy
    j.cfg.sheet_id = "FROM_RENDER"
    sheetsetup.load(j.cfg, j.db)
    assert j.cfg.sheet_id == "FROM_RENDER"
    j.db.put(sheetsetup.KEY, SID)
    sheetsetup.load(j.cfg, j.db)
    assert j.cfg.sheet_id == SID
    tabs = tabs_from_fixture()
    tabs["Vendors"].append(["Sheet Only Glass", "", "717-555-0177", "", "Glass", "2", "No", "Yes", "", ""])
    assert sheetsetup.connect(j, FakeSheet(tabs)) == ""
    assert isinstance(j.k.inner, SheetBackedStore) and j.k.cars_only is base
    assert j.k.snapshot().person("Sheet Only Glass")
    j.db.put(sheetsetup.KEY, "")  # cleared: back to Render's, which is blank here
    j.cfg.sheet_id_env = ""
    sheetsetup.load(j.cfg, j.db)
    sheetsetup.connect(j)
    assert j.k.inner is base and j.k.cars_only is None


def test_owner_settings_card_save_and_test(site, monkeypatch):  # noqa: F811
    j, c, _ = site
    j.cfg.google_service_account_json = KEYJSON
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/owner").text
    assert "Jimmy Lists sheet" in page and BOT in page and "href='#sheet'" in page
    monkeypatch.setattr(sheetsetup, "check", lambda j, sheet=None: [("ok", "Jimmy can open the sheet \"Jimmy Lists\".")])
    r = c.post("/dashboard/owner", data={"action": "sheet_save", "link": "not a link"}, follow_redirects=False)
    assert "msg=" in r.headers["location"] and r.headers["location"].endswith("#sheet")
    assert "doesn" in c.get(r.headers["location"]).text and not j.db.get(sheetsetup.KEY)
    r = c.post("/dashboard/owner", data={"action": "sheet_save",
                                         "link": f"https://docs.google.com/spreadsheets/d/{SID}/edit#gid=0"})
    assert j.db.get(sheetsetup.KEY) == SID and j.cfg.sheet_id == SID
    assert "The sheet is connected" in r.text
    assert any(e["kind"] == "dash_sheet_link" for e in j.db.events())


def test_no_key_shows_how_to_make_one(site):  # noqa: F811
    j, c, _ = site
    j.cfg.google_service_account_json = ""
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/owner").text
    assert "How to make Jimmy's Google key" in page and "<details open" in page
