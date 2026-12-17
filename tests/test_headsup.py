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
    assert "Staff version" in page and "Vendor text, not signed yet" in page
    pv = c.get("/dashboard/headsup/preview?kind=vendor").text
    assert "How Jimmy works for vendors" in pv
    # must tick the confirm box
    r = c.post("/dashboard/headsup", data={"action": "send", "who": "vendors"}, follow_redirects=False)
    assert not mails(j, "Starting Monday")
    r = c.post("/dashboard/headsup", data={"action": "send", "who": "vendors", "confirm": "on",
                                          "skip_welcomed": "on"}, follow_redirects=False)
    got = mails(j, "Starting Monday")
    assert sorted(t for t, *_ in got) == ["body2@example.com", "body@example.com", "mech@example.com"]
    assert len([e for e in j.db.events("headsup_sent") if e["channel"] == "email"]) == 3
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


def texts_to(j, phone):
    return [b for (t, b) in j.sms.sent if t == phone]


def test_unsigned_staff_get_sign_up_link_in_email_and_text_signed_get_plain_text(site):
    from jimmy import consent
    from jimmy.util import norm_phone
    j, c = site
    sign_in(j, c, "marc@example.com")
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    consent._add(j.db, "Ben Catanese", {"type": "signed", "at": j.now().isoformat()})
    c.post("/dashboard/headsup", data={"action": "send", "who": "staff", "confirm": "on", "text": "on"})
    body = [b for t, s, b, h in mails(j, "Jimmy goes live") if t == "sam@example.com"][0]
    tok = re.search(r"/c/([A-Za-z0-9_-]+)", body).group(1)
    sms = texts_to(j, norm_phone(sam.mobile))
    assert len(sms) == 1 and f"/c/{tok}" in sms[0]  # same link in the email and the text
    assert "One-time request" in sms[0] and "STOP" in sms[0] and "HELP" in sms[0] and "/training/process" in sms[0]
    assert len([e for e in j.db.events("consent_request_sent") if e["person"] == "Sam Manager"]) == 1
    # Dan Driver has no email: text only, with his own link
    dan = texts_to(j, norm_phone(snap.person("Dan Driver").mobile))
    assert len(dan) == 1 and "/c/" in dan[0]
    assert consent.signed(j.db, "Ben Catanese")
    ben = texts_to(j, norm_phone(snap.person("Ben Catanese").mobile))
    assert len(ben) == 1 and "/c/" not in ben[0] and "STOP" in ben[0] and "One-time" not in ben[0]
    # Monday's welcome reuses the open link, no second one
    welcome.send(j, snap, sam, "Marc Rubino", added=False)
    assert f"/c/{tok}" in [b for t, s, b, h in mails(j, "Welcome to Jimmy") if t == "sam@example.com"][-1]
    # once per channel
    n = len(j.sms.sent)
    c.post("/dashboard/headsup", data={"action": "send", "who": "staff", "confirm": "on", "text": "on"})
    assert len(j.sms.sent) == n


def test_texts_skip_stop_and_wait_for_texting_hours(site, clock):
    from jimmy.util import norm_phone
    j, c = site
    sign_in(j, c, "marc@example.com")
    snap = j.k.snapshot()
    j.db.set_contact("Dan Driver", opted_out=1)
    clock.set(2026, 12, 17, 21)  # 9 PM: emails go, texts wait
    c.post("/dashboard/headsup", data={"action": "send", "who": "staff", "confirm": "on", "text": "on"})
    assert not j.sms.sent and mails(j, "Jimmy goes live")
    assert "Dan Driver" not in [p.name for p in headsup.plan(j, snap, "staff")["send"]]  # STOP: nothing to send
    clock.set(2026, 12, 18, 9)
    c.post("/dashboard/headsup", data={"action": "send", "who": "staff", "confirm": "on", "text": "on"})
    assert texts_to(j, norm_phone(snap.person("Sam Manager").mobile))
    assert not texts_to(j, norm_phone(snap.person("Dan Driver").mobile))
