"""Google Sheet "Jimmy Lists" adapter, tested with FakeSheet."""
import json

from jimmy.brain import FakeBrain
from jimmy.channels import FakeEmail, FakeSms, Outbox
from jimmy.engine import Jimmy
from jimmy.kintone import FakeKintone
from jimmy.sheets import FakeSheet, SheetBackedStore, parse
from jimmy.util import norm_phone

from .conftest import FIX


def tabs_from_fixture():
    d = json.load(open(FIX))
    vendors = [["Name", "Contact Name", "Mobile", "Email", "Step Types", "Turnaround Days", "Works On Site",
                "Text Opt-In", "Opt-In Date", "Contact Status"]]
    book = [["Service Item", "Step Type", "Vendor", "Book Price", "Unit", "Effective Date", "Set By"]]
    for v in d["vendors"]:
        types = sorted(set(v.get("turnaround_days", {})) | set(v.get("standard_price", {})))
        ta = ", ".join(f"{k}={n}" for k, n in v.get("turnaround_days", {}).items())
        vendors.append([v["name"], "", v.get("mobile", ""), v.get("email", ""), ", ".join(types), ta,
                        "Yes" if v.get("on_site") else "No", "Yes" if v.get("opted_in", True) else "No", "",
                        v.get("contact_status", "Active")])
        for t, p in v.get("standard_price", {}).items():
            book.append(["Standard", t, v["name"], f"${p:,.2f}", "each", "2026-12-10", "Marc"])
    team = [["Name", "Mobile", "Email", "Role", "Department", "Approval Limit", "Contact Status"]]
    for t in d["team"]:
        team.append([t["name"], t.get("mobile", ""), t.get("email", ""), t.get("role", "Staff"), "",
                     str(t.get("approval_limit", "")), "Active"])
    return {
        "Vendors": vendors, "Team": team, "Price Book": book,
        "Locations": [["Name", "Type", "Address", "Notes"], ["Glenside lot", "Lot", "", ""],
                      ["Manheim auction", "Auction", "", ""]],
        "Step Templates": [["Template", "Order", "Step Type", "Default Vendor"], ["Standard", "1", "Mechanical", "Sample Mechanic"]],
        "Settings": [["Setting", "Value"], ["Second quote over", "$1,000"]],
        "Goals": [["Goal", "Target", "Warning Level", "Alert", "Effective Date"], ["Days to sale", "20", "23", "Marc", ""]],
    }


def sheet_jimmy(make, clock, tabs=None, **over):
    base = make(**over)
    fake = FakeKintone.from_file(FIX)
    sheet = FakeSheet(tabs or tabs_from_fixture())
    store = SheetBackedStore(base.cfg, base.db, fake, sheet)
    sms, email = FakeSms(), FakeEmail()
    j = Jimmy(base.cfg, base.db, store, Outbox(base.cfg, base.db, sms, email, store), FakeBrain(), now=clock)
    j.sms, j.email, j.sheet, j.fake = sms, email, sheet, fake
    return j


def test_sheet_lists_match_kintone_lists(make, clock):
    j = sheet_jimmy(make, clock)
    snap = j.k.snapshot()
    ref = FakeKintone.from_file(FIX).snapshot()
    assert {v.name for v in snap.vendors} == {v.name for v in ref.vendors}
    for v in ref.vendors:
        s = snap.person(v.name)
        assert s.mobile == norm_phone(v.mobile)
        assert s.turnaround_days == v.turnaround_days
        assert s.standard_price == v.standard_price
        assert s.on_site == v.on_site
    for t in ref.team:
        assert snap.person(t.name).role == t.role


def test_same_messages_as_kintone_lists(make, clock, tmp_path):
    a = make()
    a.run()
    b = sheet_jimmy(make, clock, database_url=f"sqlite:///{tmp_path}/sheet.db")
    b.run()
    norm = lambda msgs: sorted(msgs)  # noqa: E731
    assert norm(a.sms.sent) == norm([m for m in b.sms.sent if "Jimmy Lists" not in m[1]])


def test_bad_rows_reported_once_and_skipped(make, clock):
    tabs = tabs_from_fixture()
    tabs["Vendors"].append(["Sample Body Shop", "", "717-555-0199", "", "BodyShop", "7", "No", "Yes", "", ""])
    tabs["Team"].append(["Rookie", "12345", "", "Boss", "", "", ""])
    j = sheet_jimmy(make, clock, tabs)
    j.run()
    alerts = [m for m in j.sms.sent if "Jimmy Lists" in m[1]]
    assert len(alerts) == 1
    body = alerts[0][1]
    assert "duplicate name Sample Body Shop" in body and "Rookie" in body
    j.run()
    assert len([m for m in j.sms.sent if "Jimmy Lists" in m[1]]) == 1
    assert j.k.snapshot().person("Sample Body Shop").mobile.endswith("0101")


def test_broken_sheet_uses_last_good_copy(make, clock):
    j = sheet_jimmy(make, clock)
    j.run()
    del j.sheet.tabs["Vendors"]
    snap = j.k.snapshot()
    assert snap.person("Sample Mechanic") is not None
    assert any("last good copy" in a for a in j.k.pending_alerts)


def test_versions_logged_and_settings_applied(make, clock):
    j = sheet_jimmy(make, clock)
    j.sheet.tabs["Settings"].append(["Manager approval limit", "750"])
    j.k.snapshot()
    assert j.cfg.default_manager_limit == 750
    j.k.snapshot()
    assert len(j.db.events("lists_version")) == 1
    j.sheet.tabs["Settings"].pop()
    j.k.snapshot()
    assert j.cfg.default_manager_limit == 1000
    assert len(j.db.events("lists_version")) == 2


def test_contact_fixes_written_to_sheet_and_stats_tab(make, clock):
    j = sheet_jimmy(make, clock)
    snap = j.k.snapshot()
    j.k.update_person(snap.person("Sample Mechanic"), {"email": "new@example.com", "opted_in": False})
    row = j.sheet.tabs["Vendors"][[r[0] for r in j.sheet.tabs["Vendors"]].index("Sample Mechanic")]
    assert row[3] == "new@example.com" and row[7] == "No"
    j.run()
    stats = j.sheet.tabs["Vendor Stats"]
    assert stats[0][0] == "Vendor" and len(stats) == 1 + len(snap.vendors)


def test_parse_turnaround_single_number():
    tabs = tabs_from_fixture()
    tabs["Vendors"].append(["Quick Glass", "", "717-555-0177", "", "Glass, Windshield", "2", "No", "Yes", "", ""])
    L, fatal, probs = parse(tabs)
    assert not fatal
    v = next(p for p in L.vendors if p.name == "Quick Glass")
    assert v.turnaround_days == {"Glass": 2, "Windshield": 2}


def test_google_sheet_calls():
    import httpx

    from jimmy.sheets import GoogleSheet, _col

    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, dict(req.url.params)))
        if req.url.path.endswith("/SHEET"):  # tab list first; tabs match whatever the case
            return httpx.Response(200, json={"sheets": [{"properties": {"title": t}} for t in ("price book ", "Vendors")]})
        if req.url.path.endswith("values:batchGet"):
            return httpx.Response(200, json={"valueRanges": [
                {"range": "'price book '!A1:G9", "values": [["Step Type"], ["Body"]]},
                {"range": "Vendors!A1:J9", "values": [["Name"]]}]})
        return httpx.Response(200, json={})

    from types import SimpleNamespace
    g = GoogleSheet.__new__(GoogleSheet)
    g.cfg, g._names = SimpleNamespace(sheet_id="SHEET"), {}
    g.http = httpx.Client(base_url="https://sheets.googleapis.com/v4/spreadsheets", transport=httpx.MockTransport(handler))
    g._h = lambda: {"Authorization": "Bearer x"}
    out = g.fetch()
    assert out["Price Book"] == [["Step Type"], ["Body"]] and out["Vendors"] == [["Name"]]
    assert "Team" not in str(seen[1])  # a tab the sheet doesn't have isn't asked for (that failed the whole read)
    g.update_cell("Vendors", 3, 27, "x")
    assert seen[-1][1].endswith("/values/'Vendors'!AB4")
    assert _col(0) == "A" and _col(25) == "Z" and _col(26) == "AA"


def test_setup_doc_headers_accepted():
    """The headers in the Kintone setup doc's Step 1 work too."""
    tabs = {
        "Vendors": [["Vendor Name", "Contact Name", "Mobile", "Email", "Step Types", "Text Opt-in", "Opt-in Date",
                     "Payment Terms", "Active", "Works On Site"],
                    ["Ace Body", "Al", "(717) 555-0111", "ace@example.com", "Body", "Yes", "12/1/26", "NET15", "Yes", "No"],
                    ["Old Shop", "", "717-555-0112", "", "Body", "Yes", "", "NET15", "No", "No"]],
        "Price Book": [["Vendor Name", "Step Type", "Standard Price", "Default Days"], ["Ace Body", "Body", "$900", "7"]],
        "Locations": [["Location Name", "Location Type", "Address", "Contact", "Vendor Name", "Coordinates"],
                      ["Glenside lot", "Lot", "", "", "", "40.1023, -75.1521"],
                      ["Manheim auction", "Sale auction", "", "", "", "40.0400, -75.0500"]],
        "Team": [["Name", "Mobile", "Email", "Role", "Bill Approval Limit", "Text Opt-in", "Active", "Department"],
                 ["Joey Parts", "717-555-0301", "", "Staff", "", "Yes", "Yes", "Parts"],
                 ["Sam Manager", "717-555-0302", "", "Manager", "1000", "Yes", "Yes", ""]],
        "Step Templates": [["Template Name", "Order", "Step Type", "Default Vendor"], ["Standard", "1", "Body", "Ace Body"]],
        "Settings": [["Setting", "Value", "Unit", "Notes"], ["business hours", "Mon-Fri 8:00-18:00 ET", "", ""],
                     ["estimate tolerance", "10%", "", ""], ["manager approval limit", "1000", "$", ""]],
        "Goals": [["Goal", "Target", "Warning Level", "Alert Who", "Takes Effect"], ["Cars on hand", "240", "220", "Marc", ""]],
    }
    L, fatal, probs = parse(tabs)
    assert not fatal and not probs, probs
    assert [v.name for v in L.vendors] == ["Ace Body"]
    v = L.vendors[0]
    assert v.mobile == "+17175550111" and v.standard_price == {"Body": 900} and v.turnaround_days == {"Body": 7}
    assert L.team[1].approval_limit == 1000
    assert L.locations[0]["lat"] == 40.1023 and L.locations[1]["lng"] == -75.05
    from jimmy.config import Config
    from jimmy.sheets import apply_settings
    cfg = Config()
    cfg.departments = {}
    assert apply_settings(cfg, L) == []
    assert cfg.departments == {"Parts": "Joey Parts"} and cfg.over_book_pct_owner == 10
