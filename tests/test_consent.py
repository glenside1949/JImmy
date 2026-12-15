"""Signed text consent: link by text or email, hosted signing page, record on the profile (jimmy/consent.py)."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import consent, dashboard
from jimmy.readonly import ReadOnlyStore

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="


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


def send(c, who, channel="sms"):
    return c.post("/dashboard/consent", data={"action": "send", "who": who, "channel": channel}, follow_redirects=False)


def token_from(body):
    return re.search(r"/c/([A-Za-z0-9_-]+)", body).group(1)


def test_text_link_sign_and_record_on_profile(site):
    j, c = site
    sign_in(j, c, "sam@example.com")  # a manager can send
    r = send(c, "Sample Mechanic")
    assert r.status_code == 303 and "bad=1" not in r.headers["location"]
    to, body = j.sms.sent[-1]
    assert to == "+17175550102"
    assert body.startswith("Glenside Auto Sales: Hi Sample Mechanic, one-time request:") and "STOP" in body and "HELP" in body
    assert "https://jimmy.example.com/c/" in body and len(body) < 320
    tok = token_from(body)
    # the hosted page
    page = c.get(f"/c/{tok}").text
    assert "Text messages from Glenside Auto Sales" in page and "(•••) •••-0102" in page
    assert consent.CONSENT_VERSION in page and "I agree and sign" in page
    # missing agree box
    bad = c.post(f"/c/{tok}", data={"name": "Mike Mechanic"})
    assert bad.status_code == 400 and "I agree" in bad.text
    ok = c.post(f"/c/{tok}", data={"name": "Mike  Mechanic", "agree": "1", "sig": PNG},
                headers={"x-forwarded-for": "203.0.113.7", "user-agent": "TestPhone"})
    assert ok.status_code == 200 and "You're signed up" in ok.text
    rec = consent.current(j.db, "Sample Mechanic")
    assert rec["type"] == "signed" and rec["typed_name"] == "Mike Mechanic" and rec["ip"] == "203.0.113.7"
    assert rec["user_agent"] == "TestPhone" and rec["signature_png"] == PNG and rec["version"] == consent.CONSENT_VERSION
    assert rec["wording_sha256"] == consent.wording_hash(rec["wording"]) and rec["phone"] == "+17175550102"
    assert rec["request"]["sent_by"] == "Sam Manager" and rec["request"]["channel"] == "sms"
    # the link is single use
    again = c.get(f"/c/{tok}").text
    assert "already signed" in again
    assert c.post(f"/c/{tok}", data={"name": "X Y Z", "agree": "1"}).status_code == 400
    # record visible on the dashboard and Text Opt-in = Yes
    v = c.get("/dashboard/consent/view?who=Sample%20Mechanic").text
    assert "Signed consent" in v and "203.0.113.7" in v and "Mike Mechanic" in v and "<img class=sigimg" in v
    assert j.k.snapshot().person("Sample Mechanic").opted_in is True
    kinds = [e["kind"] for e in j.db.events() if e["kind"].startswith("consent_")]
    assert kinds[0] == "consent_request_sent" and "consent_page_viewed" in kinds and "consent_signed" in kinds
    lst = c.get("/dashboard/consent").text
    assert "1 of" in lst and "Signed" in lst


def test_email_link_and_people_page_line(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    r = send(c, "Ben Catanese", "email")
    assert "bad=1" not in r.headers["location"]
    to, subject, body = j.email.sent[-1]
    assert to == "ben@example.com" and "text-message consent" in subject and "/c/" in body
    people = c.get("/dashboard/people").text
    assert "Text consent: Link emailed" in people


def test_read_only_still_sends_and_signs(site):
    j, c = site
    j.cfg.read_only = True
    j.db.put("setting:read_only", "1")
    sign_in(j, c, "marc@example.com")
    send(c, "Sample Body Shop")
    body = [b for to, b in j.sms.sent if to == "+17175550101"][-1]
    tok = token_from(body)
    assert c.post(f"/c/{tok}", data={"name": "Bo Body", "agree": "1"}).status_code == 200
    # sheet write is dropped and logged, but Text Opt-in shows Yes from the signed record
    assert any(e["data"]["write"] == "update_person" for e in j.db.events("kintone_write_blocked"))
    assert j.k.snapshot().person("Sample Body Shop").opted_in is True


def test_text_rules(site, clock):
    j, c = site
    sign_in(j, c, "marc@example.com")
    clock.set(2026, 12, 14, 21)  # 9 PM
    r = send(c, "Dan Driver")
    assert "bad=1" in r.headers["location"] and not j.sms.sent
    clock.set(2026, 12, 13, 10)  # Sunday
    assert "bad=1" in send(c, "Dan Driver").headers["location"]
    clock.set(2026, 12, 14, 10)
    assert "bad=1" not in send(c, "Dan Driver").headers["location"]
    clock.set(2026, 12, 14, 15)  # same day: one text a day
    assert "bad=1" in send(c, "Dan Driver").headers["location"]
    clock.set(2026, 12, 15, 15)
    assert "bad=1" not in send(c, "Dan Driver").headers["location"]
    clock.set(2026, 12, 16, 15)
    assert "bad=1" not in send(c, "Dan Driver").headers["location"]
    clock.set(2026, 12, 17, 15)  # 3 unsigned texts in 30 days: no more
    assert "bad=1" in send(c, "Dan Driver").headers["location"]
    assert len([1 for to, _ in j.sms.sent if to == "+17175550206"]) == 3
    # STOP: never texted, email suggested
    j.db.set_contact("Joey Parts", opted_out=1)
    r = send(c, "Joey Parts")
    assert "bad=1" in r.headers["location"]


def test_link_expires_after_14_days(site, clock):
    j, c = site
    sign_in(j, c, "marc@example.com")
    send(c, "Sample Mechanic")
    tok = token_from(j.sms.sent[-1][1])
    clock.set(2026, 12, 29, 10)  # 15 days later
    assert "expired" in c.get(f"/c/{tok}").text
    assert c.get("/c/not-a-real-token-xyz").text.count("isn't valid") == 1


def test_withdraw_and_only_signed_switch(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    send(c, "Sample Mechanic")
    tok = token_from(j.sms.sent[-1][1])
    c.post(f"/c/{tok}", data={"name": "Mike Mechanic", "agree": "1"})
    r = c.post("/dashboard/consent", data={"action": "withdraw", "who": "Sample Mechanic",
                                           "reason": "called Connor 12/14"}, follow_redirects=False)
    assert "bad=1" not in r.headers["location"]
    assert j.k.snapshot().person("Sample Mechanic").opted_in is False
    assert len(consent.history(j.db, "Sample Mechanic")) == 2  # nothing overwritten
    # Only text people who signed
    assert j.k.snapshot().person("Sample Body Shop").opted_in is True
    assert "Only text people who signed" in c.get("/dashboard/owner").text
    c.post("/dashboard/consent", data={"action": "required", "on": "1", "back": "/dashboard/owner"})
    assert j.k.snapshot().person("Sample Body Shop").opted_in is False
    c.post("/dashboard/consent", data={"action": "required", "on": "0"})
    assert j.k.snapshot().person("Sample Body Shop").opted_in is True
    csv = c.get("/dashboard/consent.csv").text
    assert "Mike Mechanic" in csv and "withdrawn" in csv


def test_read_only_guard_lets_consent_posts_through():
    from jimmy.readonly import POST_ALLOWED, POST_ALLOWED_PREFIXES
    assert "/dashboard/consent" in POST_ALLOWED and "/c/abc".startswith(POST_ALLOWED_PREFIXES)


# ---- automatic links (Marc, Dec 15) ------------------------------------------------------
def _add_vendor(j, name, mobile, email=""):
    from jimmy.models import Person
    inner = j.k.inner
    inner.vendors.append(Person(id=f"v:{name}", name=name, kind="vendor", mobile=mobile, email=email))


def test_auto_link_for_new_vendor_not_for_people_already_listed(site):
    j, c = site
    j.cfg.read_only = True  # consents are collected before go-live
    j.db.put("setting:read_only", "1")
    j.run()  # first run: baseline, nobody already on the lists gets an automatic link
    assert not [m for m in j.db.events("consent_request_sent")]
    _add_vendor(j, "New Glass Co", "717-555-0177", "glass@example.com")
    _add_vendor(j, "New Tire Guy", "717-555-0178")
    j.run()
    sent = {e["person"]: e for e in j.db.events("consent_request_sent")}
    assert sent["New Glass Co"]["channel"] == "email" and sent["New Glass Co"]["data"]["auto"] is True
    assert sent["New Tire Guy"]["channel"] == "sms"
    assert [b for to, b in j.sms.sent if to == "+17175550178"][-1].startswith(
        "Glenside Auto Sales: Hi New Tire Guy, one-time request:")
    j.run()  # once per person
    assert len(j.db.events("consent_request_sent")) == 2
    sign_in(j, c, "marc@example.com")
    page = c.get("/dashboard/consent").text
    assert "Not signed yet" in page and "Resend by text" in page and "Send to everyone not asked yet" in page
    assert "Link texted automatically" in page


def test_auto_waits_for_texting_hours_and_holds_in_test_mode(site, clock):
    j, c = site
    j.run()
    clock.set(2026, 12, 14, 21)
    _add_vendor(j, "Late Night Body", "717-555-0179")
    j.run()
    assert not j.db.events("consent_request_sent")
    j.cfg.test_mode = True
    clock.set(2026, 12, 15, 9)
    j.run()
    assert not j.db.events("consent_request_sent") and j.db.events("consent_auto_held")
    j.cfg.test_mode = False
    j.run()
    assert [e["person"] for e in j.db.events("consent_request_sent")] == ["Late Night Body"]


def test_added_on_people_page_gets_link_right_away(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    r = c.post("/dashboard/people", data={"action": "add_person", "who": "Connor New", "mobile": "215-784-7011",
                                          "email": "connor@example.com", "role": "Manager", "active": "1"},
               follow_redirects=False)
    assert "welcome with their text consent link" in r.headers["location"].replace("%20", " ")
    assert j.email.sent[-1][0] == "connor@example.com" and "/c/" in j.email.sent[-1][2]
    assert len([t for t, _s, _b in j.email.sent if t == "connor@example.com"]) == 1  # one email, not two
    assert [e["person"] for e in j.db.events("consent_request_sent")] == ["Connor New"]


def test_send_all_and_badges(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    r = c.post("/dashboard/consent", data={"action": "send_all"}, follow_redirects=False)
    assert "bad=1" not in r.headers["location"]
    n = len(j.db.events("consent_request_sent"))
    assert n >= 9
    tok = token_from([b for to, _s, b in j.email.sent if to == "mech@example.com"][-1])
    c.post(f"/c/{tok}", data={"name": "Mike Mechanic", "agree": "1"})
    j.db.set_contact("Dan Driver", opted_out=1)
    assert "c-green" in consent.badge(j, "Sample Mechanic") and "c-amber" in consent.badge(j, "Sample Body Shop")
    assert "c-red" in consent.badge(j, "Dan Driver")
    assert "c-gray" in consent.badge(j, "Nobody Yet")
    sc = c.get("/dashboard/vendors").text
    assert "✓ Consent signed" in sc and "Consent link sent" in sc
    assert "c-amber" in c.get("/dashboard/people").text
