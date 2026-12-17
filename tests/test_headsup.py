"""One-time "Jimmy starts Monday" heads-up email (jimmy/headsup.py)."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import dashboard, headsup, welcome
from jimmy.readonly import ReadOnlyStore


@pytest.fixture
def site(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.k = ReadOnlyStore(j.cfg, j.db, j.k)
    app = FastAPI()
    dashboard.register(app, j)
    return j, TestClient(app, base_url="https://testserver")


def sign_in(j, c, email):
    c.post("/dashboard/login", data={"email": email})
    code = re.search(r"is (\d{6})", [b for (t, s, b) in j.email.sent if t == email][-1]).group(1)
    c.post("/dashboard/login/verify", data={"email": email, "code": code}, follow_redirects=False)


def mails(j, subject_has):
    return [(t, s, b, x["html"]) for (t, s, b), x in zip(j.email.sent, j.email.extras) if subject_has in s]


def test_vendor_and_staff_versions_have_their_videos_and_rules(site):
    j, c = site
    snap = j.k.snapshot()
    v = snap.person("Sample Body Shop")
    s, body, html = headsup.compose(j, v)
    assert s == "Starting Monday: Glenside's recon work runs through Jimmy"
    assert "Monday, December 21" in body
    assert "https://jimmy.example.com/training/vendors" in body and "/training/process" not in body
    assert "https://jimmy.example.com/about/vendors" in body
    assert "info@glensideauto.com" in body
    assert "essential" in body and "optional" not in body.lower()
    assert "faster pay" not in body.lower() and "paid faster" not in body.lower()
    assert "215-784" not in body and "(717)" not in body  # no phone numbers
    assert "welcome email" in body and "vendor agreement" in body
    assert "/training/vendors.jpg" in html
    t = snap.person("Sam Manager")
    s, body, html = headsup.compose(j, t)
    assert s == "Starting Monday: Jimmy goes live at Glenside"
    assert body.index("/training/process") < body.index("/training/team")  # full overview first
    assert "every feature in plain words: https://jimmy.example.com/about\n" in body
    assert "info@glensideauto.com" not in body and "ask your manager" in body.lower()


def test_every_non_vendor_role_gets_the_whole_overview(site):
    j, c = site
    snap = j.k.snapshot()
    for n in ("Dan Driver", "Ben Catanese", "Sam Manager"):
        assert headsup.videos_for(j, snap.person(n)) == ["process", "team"]
        assert "/training/billing" not in headsup.compose(j, snap.person(n))[1]


def test_page_preview_send_once_and_log(site):
    j, c = site
    j.cfg.read_only = True  # onboarding before Go live: it still sends
    j.db.put("setting:read_only", "1")
    sign_in(j, c, "marc@example.com")
    page = c.get("/dashboard/headsup").text
    assert "Heads-up: Jimmy starts Monday, December 21" in page and "Vendor version" in page
    assert "Staff version" in page and "Sample Mobile Detail" in page  # no email listed
    pv = c.get("/dashboard/headsup/preview?kind=vendor").text
    assert "How Jimmy works for vendors" in pv
    # must tick the confirm box
    r = c.post("/dashboard/headsup", data={"action": "send", "who": "vendors"}, follow_redirects=False)
    assert not mails(j, "Starting Monday")
    r = c.post("/dashboard/headsup", data={"action": "send", "who": "vendors", "confirm": "on",
                                          "skip_welcomed": "on"}, follow_redirects=False)
    got = mails(j, "Starting Monday")
    assert sorted(t for t, *_ in got) == ["body2@example.com", "body@example.com", "mech@example.com"]
    assert len(j.db.events("headsup_sent")) == 3
    assert "Sample Mobile Detail" in j.db.events("headsup_run")[-1]["data"]["no_email"]
    # once per person
    c.post("/dashboard/headsup", data={"action": "send", "who": "vendors", "confirm": "on"})
    assert len(mails(j, "Starting Monday")) == 3
    assert "Sample Body Shop" in c.get("/dashboard/headsup").text


def test_skips_people_already_welcomed_unless_unticked(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    welcome._add(j.db, "Sample Body Shop", {"sent_at": j.now().isoformat()})
    c.post("/dashboard/headsup", data={"action": "send", "who": "vendors", "confirm": "on", "skip_welcomed": "on"})
    assert "body@example.com" not in [t for t, *_ in mails(j, "Starting Monday")]
    c.post("/dashboard/headsup", data={"action": "send", "who": "vendors", "confirm": "on"})
    got = [(t, b) for t, s, b, h in mails(j, "Starting Monday") if t == "body@example.com"]
    assert len(got) == 1 and "You already have your welcome email" in got[0][1]


def test_pilot_list_holds_back_and_leaves_unsent(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    j.cfg.allow_list = ["body@example.com"]
    c.post("/dashboard/headsup", data={"action": "send", "who": "vendors", "confirm": "on"})
    assert [t for t, *_ in mails(j, "Starting Monday")] == ["body@example.com"]
    assert headsup.sent(j.db, "Sample Body Shop") and not headsup.sent(j.db, "Sample Mechanic")
    j.cfg.allow_list = []
    c.post("/dashboard/headsup", data={"action": "send", "who": "vendors", "confirm": "on"})
    assert len(mails(j, "Starting Monday")) == 3


def test_test_mode_goes_to_test_email_and_preview_goes_to_me(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    j.cfg.test_mode = True
    c.post("/dashboard/headsup", data={"action": "me"})
    pre = mails(j, "[Preview")
    assert len(pre) == 2 and all(t == "marc@example.com" for t, *_ in pre)  # straight to me, not the test email
    assert not headsup.sent(j.db, "Sample Body Shop")
    c.post("/dashboard/headsup", data={"action": "send", "who": "staff", "confirm": "on"})
    staff = [x for x in mails(j, "Jimmy goes live") if "[Preview" not in x[1]]
    assert staff and all(t == "marc-test@example.com" for t, *_ in staff)


def test_start_day_saved_and_managers_yes_vendors_none(site):
    j, c = site
    sign_in(j, c, "sam@example.com")  # a manager
    assert c.get("/dashboard/headsup").status_code == 200
    c.post("/dashboard/headsup", data={"action": "start", "start": "Tuesday, December 22"})
    assert "Starting Tuesday" in headsup.compose(j, j.k.snapshot().person("Sample Body Shop"))[0]
    c2 = TestClient(c.app, base_url="https://testserver")
    assert c2.get("/dashboard/headsup", follow_redirects=False).status_code == 303  # signed out
