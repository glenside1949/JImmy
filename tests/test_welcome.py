"""Welcome email for new people (jimmy/welcome.py)."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import dashboard, welcome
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


def add(c, who, email, role, mobile="215-784-7011"):
    return c.post("/dashboard/people", data={"action": "add_person", "who": who, "mobile": mobile, "email": email,
                                             "role": role, "active": "1"}, follow_redirects=False)


def mails_to(j, to):
    return [(s, b, x["html"]) for (t, s, b), x in zip(j.email.sent, j.email.extras) if t == to]


def test_owner_added_in_read_only_and_test_mode_gets_one_welcome_with_sign_in(site):
    j, c = site
    j.cfg.read_only, j.cfg.test_mode = True, True  # onboarding before Go live
    j.db.put("setting:read_only", "1")
    sign_in(j, c, "marc@example.com")
    r = add(c, "Connor Launch", "Connor@Example.com", "Owner")
    assert "bad=1" not in r.headers["location"]
    got = mails_to(j, "connor@example.com")
    assert len(got) == 1  # straight to him (a sign-in invite), and one email: welcome + consent link
    subject, body, html = got[0]
    assert subject == "Welcome to Jimmy, Connor: you're set up as Owner"
    assert "Marc" in body and "as an Owner" in body
    assert "https://jimmy.example.com/dashboard/login?e=connor%40example.com&next=/dashboard/settings" in body
    assert "launch checklist" in body and "People" in body and "Text consent" in body
    assert "/c/" in body and "Review and sign" in html and "Sign in to Jimmy" in html
    assert "dash_code" not in body  # no sign-in code or one-tap sign-in in a welcome
    ev = j.db.events("welcome_sent")[-1]
    assert ev["person"] == "Connor Launch" and ev["data"]["consent_link"] is True and ev["data"]["read_only"] is True
    cr = j.db.events("consent_request_sent")[-1]
    assert cr["person"] == "Connor Launch" and cr["data"]["via"] == "welcome"
    # History log line, People card line
    assert "Welcome email to Connor Launch (Owner) at connor@example.com, with their text consent link" in \
        c.get("/dashboard/activity").text
    people = c.get("/dashboard/people").text
    assert "Welcome emailed" in people and "Resend welcome" in people
    # the sign-in link fills in the email
    c2 = TestClient(c.app, base_url="https://testserver")
    assert "value='connor@example.com'" in c2.get("/dashboard/login?e=connor%40example.com").text


def test_resend_for_someone_who_never_got_one_reuses_the_open_consent_link(site, clock):
    j, c = site
    sign_in(j, c, "marc@example.com")
    c.post("/dashboard/consent", data={"action": "send", "who": "Sam Manager", "channel": "email"})
    tok = re.search(r"/c/([A-Za-z0-9_-]+)", j.email.sent[-1][2]).group(1)
    assert "Send welcome" in c.get("/dashboard/people").text
    r = c.post("/dashboard/people", data={"action": "welcome", "who": "Sam Manager"}, follow_redirects=False)
    assert "bad=1" not in r.headers["location"]
    subject, body, _ = mails_to(j, "sam@example.com")[-1]
    assert "set up as Manager" in subject and f"/c/{tok}" in body and "Recon board" in body
    assert "next=/dashboard\n" in body and "You are set up in Jimmy as a Manager" in body
    assert len(j.db.events("consent_request_sent")) == 1  # reused, not a second link
    # a double tap sends one
    c.post("/dashboard/people", data={"action": "welcome", "who": "Sam Manager"})
    assert len(mails_to(j, "sam@example.com")) == 2  # consent email + one welcome
    clock.dt = clock.dt.replace(minute=clock.dt.minute + 5)
    c.post("/dashboard/people", data={"action": "welcome", "who": "Sam Manager"})
    assert len(mails_to(j, "sam@example.com")) == 3


def test_signed_person_gets_no_consent_link(site):
    j, c = site
    from jimmy import consent
    consent._add(j.db, "Sam Manager", {"type": "signed", "at": "2026-12-14T15:00:00+00:00"})
    sign_in(j, c, "marc@example.com")
    c.post("/dashboard/people", data={"action": "welcome", "who": "Sam Manager"})
    _s, body, html = mails_to(j, "sam@example.com")[-1]
    assert "/c/" not in body and "Text consent" not in html


def test_staff_gets_their_to_do_page_and_follows_test_mode(site, clock):
    j, c = site
    from jimmy.todo import page_link
    sign_in(j, c, "marc@example.com")
    add(c, "Dana Driver", "dana@example.com", "Driver")
    subject, body, _ = mails_to(j, "dana@example.com")[-1]
    assert "Marc Rubino added you to Jimmy as a Driver" in body
    assert subject == "Welcome to Jimmy, Dana"
    assert page_link(j.cfg, "Dana Driver", j.db) in body and "/dashboard/login" not in body
    assert "As a Driver" in body and "Sign our text consent" in body
    assert "How Jimmy changes your work" in body and "What's in it for you" not in body
    j.cfg.test_mode = True
    j._ask_outbox = None  # the staff outbox copies the settings when first made
    clock.dt = clock.dt.replace(minute=clock.dt.minute + 5)
    c.post("/dashboard/people", data={"action": "welcome", "who": "Dana Driver"})
    to, subject, _ = j.email.sent[-1]
    assert to == "marc-test@example.com" and subject.startswith("[TEST to Dana Driver")
    assert "(test mode)" in c.get("/dashboard/people").text


def test_new_vendor_on_sheet_gets_one_welcome_with_consent(site):
    j, c = site
    from jimmy.models import Person
    j.cfg.read_only = True
    j.db.put("setting:read_only", "1")
    j.run()  # baseline
    j.k.inner.vendors.append(Person(id="v:glass", name="New Glass Co", kind="vendor", mobile="717-555-0177",
                                    email="glass@example.com"))
    j.run()
    got = mails_to(j, "glass@example.com")
    assert len(got) == 1
    subject, body, _ = got[0]
    assert subject == "Welcome to Jimmy, New Glass Co" and "/t/" in body and "/c/" in body
    assert "before photos" in body and "NET 15" in body
    assert "What's in it for you" in body and "More work from Glenside" in body and "How Jimmy changes" not in body
    assert j.db.events("welcome_sent")[-1]["data"]["auto"] is True
    j.run()
    assert len(mails_to(j, "glass@example.com")) == 1


def test_no_email_no_welcome_and_owners_only(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    r = c.post("/dashboard/people", data={"action": "welcome", "who": "Dan Driver"}, follow_redirects=False)
    assert "bad=1" in r.headers["location"]
    assert "add an email to send one" in c.get("/dashboard/people").text
    c2 = TestClient(c.app, base_url="https://testserver")
    sign_in(j, c2, "sam@example.com")  # a manager
    assert c2.post("/dashboard/people", data={"action": "welcome", "who": "Ben Catanese"}).status_code == 404


def test_compose_admin_role(site, monkeypatch):
    j, _c = site
    from jimmy import teamedits
    monkeypatch.setattr(teamedits, "is_admin", lambda db, p: True, raising=False)
    p = j.k.snapshot().person("Ben Catanese")
    subject, body, _ = welcome.compose(j, p, "Marc")
    assert "set up as Admin" in subject and "launch checklist" in body


def test_staff_welcome_in_test_mode_with_no_test_email_says_why(site, clock):
    """Dec 16: Carlos's welcome was blocked with "no address" though his email was saved: test mode sends
    staff emails to the test email, and none was set. The banner said "not on the pilot list"."""
    j, c = site
    j.cfg.read_only, j.cfg.test_mode = True, True
    j.cfg.test_email = j.cfg.alert_email = ""
    sign_in(j, c, "marc@example.com")
    add(c, "Carlos Detail", "carlos@example.com", "Staff")
    assert not mails_to(j, "carlos@example.com")
    ev = j.db.events("welcome_blocked")[-1]["data"]
    assert ev["to"] == "carlos@example.com" and ev["reason"] == "test mode: no test email"
    blocked = j.db.events("message_blocked")[-1]["data"]
    assert blocked["reason"] == "test mode: no test email" and blocked["to"] == "carlos@example.com"
    clock.dt = clock.dt.replace(minute=clock.dt.minute + 5)
    page = c.post("/dashboard/people", data={"action": "welcome", "who": "Carlos Detail"}).text
    assert "no test email is set" in page and "Test mode and pilot list" in page
    from jimmy import settingshome
    rows = settingshome.checklist(j, j.k.snapshot())
    assert any(w == "Test mode has a test phone and email" and not done for done, w, _, _ in rows)


def test_staff_welcome_not_on_pilot_list_says_so(site, clock):
    j, c = site
    j.cfg.read_only, j.cfg.test_mode = True, False
    j.cfg.allow_list = ["marc@example.com"]
    sign_in(j, c, "marc@example.com")
    add(c, "Carlos Detail", "carlos@example.com", "Staff")
    assert j.db.events("welcome_blocked")[-1]["data"]["reason"] == "not on pilot list"
    clock.dt = clock.dt.replace(minute=clock.dt.minute + 5)
    page = c.post("/dashboard/people", data={"action": "welcome", "who": "Carlos Detail"}).text
    assert "on the pilot list" in page and "Test mode and pilot list" in page
    j.cfg.allow_list.append("carlos@example.com")
    j._ask_outbox = None
    clock.dt = clock.dt.replace(minute=clock.dt.minute + 5)
    c.post("/dashboard/people", data={"action": "welcome", "who": "Carlos Detail"})
    assert mails_to(j, "carlos@example.com")


def test_owner_sets_test_mode_and_pilot_list_in_jimmy_without_render(site, clock):
    """Dec 16: Marc had no Render access; Connor turns test mode off and picks the pilot people in Jimmy."""
    j, c = site
    j.cfg.read_only, j.cfg.test_mode = True, True
    j.cfg.test_email = j.cfg.alert_email = ""
    j.db.put("setting:read_only", "1")
    sign_in(j, c, "marc@example.com")
    add(c, "Carlos Detail", "carlos@example.com", "Staff", mobile="215-784-7099")
    add(c, "Other Person", "other@example.com", "Staff", mobile="215-784-7098")
    assert not mails_to(j, "carlos@example.com")
    page = c.get("/dashboard/settings/texting").text
    assert "id=pilot" in page and "No test email is set" in page
    r = c.post("/dashboard/pilot", data={"test_email": "", "test_phone": "",
                                         "pilot": ["Carlos Detail"]}, headers={"referer": "https://testserver/dashboard/settings/texting"})
    assert "only Carlos Detail gets messages" in r.text and "id=pilot" in r.text
    assert j.cfg.test_mode is False and "carlos@example.com" in j.cfg.allow_list and "+12157847099" in j.cfg.allow_list
    assert j.db.events("pilot_settings")[-1]["data"]["after"]["pilot"] == ["Carlos Detail"]
    clock.dt = clock.dt.replace(minute=clock.dt.minute + 5)
    c.post("/dashboard/people", data={"action": "welcome", "who": "Carlos Detail"})
    assert mails_to(j, "carlos@example.com")  # the real Carlos, in read-only mode
    c.post("/dashboard/people", data={"action": "welcome", "who": "Other Person"})
    assert not mails_to(j, "other@example.com")  # not on the pilot list
    assert j.db.events("welcome_blocked")[-1]["data"]["reason"] == "not on pilot list"
    # back to test mode with a test email: goes there, labeled
    c.post("/dashboard/pilot", data={"test_mode": "on", "test_email": "boss@example.com",
                                     "test_phone": "215-784-7052", "pilot": ["Carlos Detail"]})
    assert j.cfg.test_mode and j.cfg.test_email == "boss@example.com"
    clock.dt = clock.dt.replace(minute=clock.dt.minute + 5)
    c.post("/dashboard/people", data={"action": "welcome", "who": "Other Person"})
    assert j.email.sent[-1][0] == "boss@example.com" and "Other Person" in j.email.sent[-1][1]
    bad = c.post("/dashboard/pilot", data={"test_phone": "nope"}).text
    assert "isn&#x27;t a phone number" in bad or "isn't a phone number" in bad


def test_managers_can_set_test_mode_and_pilot_list(site):
    """Marc, Dec 16: give managers access too."""
    j, c = site
    j.cfg.read_only = True
    j.db.put("setting:read_only", "1")
    sign_in(j, c, "sam@example.com")  # a manager
    assert "id=pilot" in c.get("/dashboard/pilot").text
    assert "/dashboard/pilot" in c.get("/dashboard/settings").text
    r = c.post("/dashboard/pilot", data={"test_mode": "on", "test_email": "sam@example.com"})
    assert r.status_code == 200 and "Test mode is on" in r.text
    assert j.cfg.test_email == "sam@example.com"
    assert j.db.events("pilot_settings")
    c2 = TestClient(c.app, base_url="https://testserver")
    assert c2.post("/dashboard/pilot", data={}, follow_redirects=False).status_code == 303  # signed out: to sign-in


def test_postmark_refusal_is_shown_in_plain_words(site, clock):
    """Dec 16: Carlos's welcome email failed with a bare "422 Unprocessable Entity". Show Postmark's reason."""
    import httpx

    from jimmy.channels import PostmarkEmail, PostmarkError
    from jimmy.config import Config
    answer = {"ErrorCode": 412, "Message": "While your account is pending approval, all recipient addresses must "
                                          "share the same domain as the 'From' address."}
    pm = PostmarkEmail(Config(), client=httpx.Client(base_url="https://api.postmarkapp.com", transport=httpx.MockTransport(
        lambda r: httpx.Response(422, json=answer))))
    try:
        pm.send("carlos@gmail.com", "Hi", "Hi")
        raise AssertionError("should have raised")
    except PostmarkError as e:
        assert e.code == 412 and not e.recipient and "pending approval" in str(e) and "ErrorCode 412" in str(e)
    j, c = site
    j.cfg.read_only, j.cfg.test_mode, j.cfg.allow_list = True, False, []
    sign_in(j, c, "marc@example.com")
    sent_before = len(j.email.sent)

    def refuse(*a, **k):
        pm.send("carlos@gmail.com", "Hi", "Hi")
    j.email.send = refuse
    j._ask_outbox = None
    add(c, "Carlos Detail", "carlos@gmail.com", "Staff")
    clock.dt = clock.dt.replace(minute=clock.dt.minute + 5)
    page = c.post("/dashboard/people", data={"action": "welcome", "who": "Carlos Detail"}).text
    assert "pending approval" in page and "Request approval" in page
    assert "pending approval" in j.db.events("welcome_failed")[-1]["data"]["error"]
    assert len(j.email.sent) == sent_before
