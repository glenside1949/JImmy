"""Vendor agreement signed on the consent link, owner-approved versions, insurance certificates (jimmy/agreement.py)."""
import json
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import agreement, consent, dashboard, todo
from jimmy.readonly import ReadOnlyStore

PDF = b"%PDF-1.4 fake certificate"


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


def post(c, **data):
    return c.post("/dashboard/agreement", data=data, follow_redirects=False)


def token_from(body):
    return re.search(r"/c/([A-Za-z0-9_-]+)", body).group(1)


def approve(c):
    r = post(c, action="approve")
    assert "bad=1" not in r.headers["location"]


def test_draft_is_never_sent_until_an_owner_approves(site):
    j, c = site
    sign_in(j, c, "sam@example.com")  # manager
    assert "Not approved yet" in c.get("/dashboard/agreement").text
    r = post(c, action="send", who="Sample Mechanic", channel="sms")
    assert "bad=1" in r.headers["location"] and not j.sms.sent
    assert post(c, action="approve").status_code == 404  # owners only
    assert c.get("/dashboard/agreement/edit").status_code == 404
    # a consent link to a vendor stays consent-only while the agreement is a draft
    c.post("/dashboard/consent", data={"action": "send", "who": "Sample Mechanic", "channel": "sms"})
    assert "vendor agreement" not in j.sms.sent[-1][1]


def test_vendor_signs_agreement_consent_optional_and_uploads_insurance(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    assert "draft, not approved" in c.get("/dashboard/agreement/edit").text
    approve(c)
    r = post(c, action="send", who="Sample Mechanic", channel="sms")
    assert "bad=1" not in r.headers["location"]
    body = j.sms.sent[-1][1]
    assert "vendor agreement and our text consent" in body and "STOP" in body and len(body) < 320
    tok = token_from(body)
    page = c.get(f"/c/{tok}").text
    assert "Vendor agreement" in page and "Care, custody and insurance" in page and "Text messages from" in page
    assert "Glenside Auto Sales Company INC" in page and "only while working on it" in page and "not let it sit idle" in page
    assert "name=agree_agreement" in page and "(optional" in page and "name=coi" in page
    # the agreement box is required
    bad = c.post(f"/c/{tok}", data={"name": "Mike Mechanic", "agree": "1"})
    assert bad.status_code == 400 and "vendor agreement" in bad.text
    # a certificate needs its expiry date
    bad = c.post(f"/c/{tok}", data={"name": "Mike Mechanic", "agree_agreement": "1"},
                 files={"coi": ("coi.pdf", PDF, "application/pdf")})
    assert bad.status_code == 400 and "expires" in bad.text
    ok = c.post(f"/c/{tok}", data={"name": "Mike Mechanic", "title": "Owner", "agree_agreement": "1",
                                   "coi_expires": "2027-06-30"},
                files={"coi": ("coi.pdf", PDF, "application/pdf")},
                headers={"x-forwarded-for": "203.0.113.9", "user-agent": "TestPhone"})
    assert ok.status_code == 200 and "You signed the vendor agreement" in ok.text
    assert "didn't sign up for texts" in ok.text
    rec = agreement.last_signed(j.db, "Sample Mechanic")
    d = agreement.doc(j.db)
    assert rec["version"] == d["version"] and rec["sha256"] == agreement.sha(rec["text"]) == d["sha256"]
    assert rec["typed_name"] == "Mike Mechanic" and rec["title"] == "Owner" and rec["ip"] == "203.0.113.9"
    assert rec["request"]["sent_by"] == "Marc Rubino"
    assert not consent.signed(j.db, "Sample Mechanic")  # texts stay optional
    certs = agreement.cois(j.db, "Sample Mechanic")
    assert certs[0]["expires"] == "2027-06-30" and j.photo_store.get(certs[0]["storage_key"]) == PDF
    assert agreement.status(j, "Sample Mechanic")[1] == "green"
    assert agreement.coi_status(j, "Sample Mechanic") == ("Insurance on file, expires 6/30/2027", "green")
    # the signed copy and the record page
    assert "Care, custody" in c.get(f"/c/{tok}/agreement").text
    v = c.get("/dashboard/agreement/view?who=Sample%20Mechanic").text
    assert "Signed vendor agreement" in v and "203.0.113.9" in v and "6/30/2027" in v
    assert c.get("/dashboard/agreement/coi?who=Sample%20Mechanic&n=0").content == PDF
    assert "Mike Mechanic" in c.get("/dashboard/agreement.csv").text
    # the badges show next to consent on the list pages and the scorecard
    assert "✓ Agreement signed" in c.get("/dashboard/consent").text
    assert "Insurance on file, expires 6/30/2027" in c.get("/dashboard/agreement").text
    assert "✓ Insurance" in c.get("/dashboard/vendors").text
    kinds = [e["kind"] for e in j.db.events()]
    assert "agreement_approved" in kinds and "agreement_signed" in kinds and "coi_added" in kinds
    # the link is used up
    assert c.post(f"/c/{tok}", data={"name": "X Y Z", "agree_agreement": "1"}).status_code == 400


def test_consent_already_signed_gets_agreement_only(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    c.post("/dashboard/consent", data={"action": "send", "who": "Sample Body Shop", "channel": "sms"})
    tok = token_from(j.sms.sent[-1][1])
    c.post(f"/c/{tok}", data={"name": "Bo Body", "agree": "1"})
    approve(c)
    post(c, action="send", who="Sample Body Shop", channel="email")
    to, subject, body = j.email.sent[-1]
    assert to == "body@example.com" and subject.endswith("vendor agreement")
    tok = token_from(body)
    page = c.get(f"/c/{tok}").text
    assert "agree_agreement" in page and "Text messages from" not in page
    assert c.post(f"/c/{tok}", data={"name": "Bo Body", "agree_agreement": "1"}).status_code == 200
    assert agreement.signed_current(j.db, "Sample Body Shop") and consent.signed(j.db, "Sample Body Shop")


def test_new_version_is_a_draft_then_signers_get_a_link_to_sign_again(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    approve(c)
    v1 = agreement.doc(j.db)["version"]
    post(c, action="send", who="Sample Mechanic", channel="email")
    tok = token_from(j.email.sent[-1][2])
    c.post(f"/c/{tok}", data={"name": "Mike Mechanic", "agree_agreement": "1"})
    snap = j.k.snapshot()
    assert agreement.auto_send(j, snap) == 0  # baseline: listed vendors get theirs from the owner button
    text = agreement.doc(j.db)["text"] + "\n\n## Extra\n\nVendor keeps the shop clean."
    r = c.post("/dashboard/agreement", data={"action": "save_text", "text": text}, follow_redirects=False)
    assert "bad=1" not in r.headers["location"]
    d = agreement.doc(j.db)
    assert d["version"] != v1 and not d.get("approved_at")
    assert agreement.last_approved(j.db)["version"] == v1  # vendors keep signing v1 until approval
    assert agreement.signed_current(j.db, "Sample Mechanic")
    assert agreement.auto_send(j, snap) == 0
    approve(c)
    assert not agreement.signed_current(j.db, "Sample Mechanic")
    assert "Signed older version" in agreement.status(j, "Sample Mechanic")[0]
    n = len(j.email.sent)
    assert agreement.auto_send(j, snap) == 1  # only the vendor who signed v1
    assert j.email.sent[-1][0] == "mech@example.com" and len(j.email.sent) == n + 1
    assert agreement.auto_send(j, snap) == 0  # one automatic link per version
    # owner button: everyone else who hasn't signed
    r = post(c, action="send_all")
    assert "Jimmy sent 3 agreement links" in r.headers["location"].replace("%20", " ")


def test_new_vendor_gets_agreement_with_their_consent_link(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    approve(c)
    snap = j.k.snapshot()
    consent.baseline(j, snap)
    agreement.auto_send(j, snap)
    j.db.put(consent.SEEN, json.dumps(["sample body shop", "sample mechanic", "second body shop"]))  # Mobile Detail is "new"
    j.db.put(agreement.SEEN, json.dumps(["sample body shop", "sample mechanic", "second body shop"]))
    assert consent.auto_send(j, snap) >= 1
    to, body = [(t, b) for t, b in j.sms.sent if t == "+17175550103"][-1]
    assert "vendor agreement and our text consent" in body
    assert agreement.auto_send(j, j.k.snapshot()) == 0  # the consent link already carries it


def test_insurance_due_30_days_after_signing_with_reminders(site, clock):
    j, c = site
    sign_in(j, c, "marc@example.com")
    approve(c)
    post(c, action="send", who="Sample Mechanic", channel="email")
    tok = token_from(j.email.sent[-1][2])
    c.post(f"/c/{tok}", data={"name": "Mike Mechanic", "agree_agreement": "1"})  # Mon Dec 14, no certificate
    p = j.k.snapshot().person("Sample Mechanic")
    assert agreement.coi_status(j, p.name) == ("Insurance due by 1/13/2027", "amber")
    assert "Insurance due by 1/13/2027" in todo.render(j, j.k.snapshot(), p, "/t/x")
    assert agreement.coi_reminders(j, j.k.snapshot()) == 0  # nothing before day 7
    clock.set(2026, 12, 21, 10)
    assert agreement.coi_reminders(j, j.k.snapshot()) == 1
    to, subject, body = j.email.sent[-1]
    assert to == "mech@example.com" and "insurance" in subject and "1/13/2027" in body and "/t/" in body
    assert agreement.coi_reminders(j, j.k.snapshot()) == 0  # once per reminder
    clock.set(2027, 1, 14, 10)
    assert agreement.coi_status(j, p.name)[1] == "red" and "overdue" in agreement.coi_status(j, p.name)[0]
    assert agreement.coi_reminders(j, j.k.snapshot()) == 1 and "still need" in j.email.sent[-1][2]
    # uploaded from the vendor's to-do page (the form posts to /t/<code>/insurance)
    ok, _ = agreement.add_coi(j, p.name, PDF, "application/pdf", "coi.pdf", "2/10/2027", "Sample Mechanic (to-do page)")
    assert ok and agreement.coi_status(j, p.name) == ("Insurance expires 2/10/2027", "amber")  # within 30 days
    assert agreement.coi_reminders(j, j.k.snapshot()) == 1 and "expires 2/10/2027" in j.email.sent[-1][2]
    clock.set(2027, 2, 11, 10)
    assert agreement.coi_status(j, p.name)[1] == "red"
    assert agreement.coi_reminders(j, j.k.snapshot()) == 1 and "expired" in j.email.sent[-1][2]
    # read-only mode holds reminders
    j.cfg.read_only = True
    clock.set(2027, 2, 20, 10)
    assert agreement.coi_reminders(j, j.k.snapshot()) == 0
    assert [e["data"]["kind"] for e in j.db.events("coi_reminder_sent")] == ["due7", "overdue", "expiring:2027-02-10",
                                                                             "expired:2027-02-10"]


def test_manager_adds_a_certificate_and_settings_checklist(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    s = c.get("/dashboard/settings").text
    assert "Vendor agreement wording approved" in s and "insurance certificates current" in s
    r = c.post("/dashboard/agreement", data={"action": "coi", "who": "Second Body Shop", "coi_expires": "2027-12-31",
                                             "back": "/dashboard/agreement/view?who=Second%20Body%20Shop"},
               files={"coi": ("c.pdf", PDF, "application/pdf")}, follow_redirects=False)
    assert "bad=1" not in r.headers["location"]
    assert agreement.coi_status(j, "Second Body Shop")[1] == "green"
    r = c.post("/dashboard/agreement", data={"action": "coi", "who": "Second Body Shop", "coi_expires": "soon"},
               files={"coi": ("c.txt", b"hi", "text/plain")}, follow_redirects=False)
    assert "bad=1" in r.headers["location"]


def test_vendor_uploads_insurance_from_their_page_in_read_only_mode(tmp_path, monkeypatch):
    import importlib

    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("JIMMY_READ_ONLY", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/c.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    j = appmod.jimmy
    code = todo.code(j.cfg, "Sample Mechanic", j.db)
    c = TestClient(appmod.app)
    r = c.post(f"/t/{code}/insurance", data={"coi_expires": "2027-05-01"},
               files={"coi": ("coi.pdf", PDF, "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303 and "saved" in r.headers["location"]
    assert agreement.coi_status(j, "Sample Mechanic")[0] == "Insurance on file, expires 5/1/2027"
    assert c.post(f"/t/{todo.code(j.cfg, 'Joey Parts', j.db)}/insurance", data={},
                  follow_redirects=False).status_code == 404  # vendors only


def test_welcome_email_carries_the_agreement_link_so_vendors_get_one_email(site):
    from jimmy import welcome
    j, c = site
    sign_in(j, c, "marc@example.com")
    approve(c)
    snap = j.k.snapshot()
    p = snap.person("Sample Mechanic")
    ok, msg = welcome.send(j, snap, p, "Marc Rubino")
    assert ok
    to, subject, body = j.email.sent[-1]
    assert to == "mech@example.com" and "Vendor agreement:" in body
    tok = token_from(body)
    assert "agree_agreement" in c.get(f"/c/{tok}").text
    agreement.auto_send(j, snap)  # baseline
    j.db.put(agreement.SEEN, json.dumps([]))  # even as a "new" vendor, no second agreement email
    n = len(j.email.sent)
    assert agreement.auto_send(j, snap) <= 3 and not [e for e in j.email.sent[n:] if e[0] == "mech@example.com"]


def test_settings_vendors_card_holds_everything_vendor(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    home = c.get("/dashboard/settings").text
    assert "/dashboard/settings/vendors" in home and "Agreement not approved yet" in home
    pg = c.get("/dashboard/settings/vendors").text
    assert "Approve this version" in pg and "Read or edit the wording" in pg and "Vendors' private page links" in pg
    assert "Sample Mechanic" in pg and "Ben Catanese" not in pg.split("Vendors' private page links")[1]
    approve(c)
    assert "0 of 4 signed" in c.get("/dashboard/settings").text


def test_vendor_already_listed_gets_welcome_from_vendor_agreement_page(site):
    """Dec 17: Connor invites existing vendors one by one: Send welcome on the Vendor agreement page sends the
    welcome with the work page, the vendor training video and the agreement + consent link."""
    j, c = site
    sign_in(j, c, "marc@example.com")
    page = c.get("/dashboard/agreement").text
    assert "Send welcome" in page and "isn't approved yet, so the welcome carries the text consent link only" in page
    approve(c)
    r = post(c, action="welcome", who="Sample Mechanic", channel="email")
    assert "bad=1" not in r.headers["location"]
    to, subject, body = j.email.sent[-1]
    assert to == "mech@example.com" and "Vendor agreement:" in body and "/training/vendors" in body
    assert "/t/" in body  # their work page
    page = c.get("/dashboard/agreement").text
    assert "Resend welcome" in page and "Sent " in page
    # managers can invite too; staff names are refused here
    c2 = TestClient(c.app, base_url="https://testserver")
    sign_in(j, c2, "sam@example.com")
    assert "Send welcome" in c2.get("/dashboard/agreement").text
    assert post(c2, action="welcome", who="Sam Manager", channel="email").status_code == 404
