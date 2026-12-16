"""Phones, emails and roles set on Settings > People (jimmy/teamedits.py)."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import dashboard, teamedits
from jimmy.readonly import ReadOnlyStore


@pytest.fixture
def site(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.ask_sync = True
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.k = ReadOnlyStore(j.cfg, j.db, j.k)  # the same wrapper wiring.build uses: it lays edits over the team
    app = FastAPI()
    dashboard.register(app, j)
    return j, TestClient(app, base_url="https://testserver")


def sign_in(j, c, email):
    c.post("/dashboard/login", data={"email": email})
    code = re.search(r"is (\d{6})", [b for (t, s, b) in j.email.sent if t == email][-1]).group(1)
    c.post("/dashboard/login/verify", data={"email": email, "code": code}, follow_redirects=False)


def post(c, **form):
    return c.post("/dashboard/people", data=form, follow_redirects=False)


def test_owner_changes_bens_phone_and_ben_can_ask_by_text(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    page = c.get("/dashboard/people").text
    assert "+ Add a person" in page and "Edit Ben's phone, email and role" in page and "(717) 555-0201" in page
    r = post(c, action="contact", who="Ben Catanese", mobile="(215) 784-7099", email="ben@example.com",
             role="Owner", active="1")
    assert r.status_code == 303 and "bad=1" not in r.headers["location"]
    ben = j.k.snapshot().person("Ben Catanese")
    assert ben.mobile == "+12157847099"
    ev = [e for e in j.db.events("team_contact_edit")][-1]
    assert ev["actor"] == "Marc Rubino" and ev["data"]["after"]["mobile"] == "+12157847099"
    assert ev["data"]["before"]["mobile"] == "717-555-0201"
    assert "set on the dashboard" in c.get("/dashboard/people").text
    # the new number is Ben's for Ask Jimmy by text
    j.handle_inbound("sms", "+12157847099", "Ask which cars are aging the most?")
    assert [b for to, b in j.sms.sent if to == "+12157847099"][-1].startswith("Jimmy: ")
    # and the Team tab value comes back on reset
    post(c, action="contact_reset", who="Ben Catanese")
    assert j.k.snapshot().person("Ben Catanese").mobile == "717-555-0201"


def test_add_a_person_who_is_not_on_the_sheet(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    r = post(c, action="add_person", who="Pat Partner", mobile="215-784-7011", email="pat@example.com",
             role="Owner", active="1")
    assert "Added Pat Partner" in r.headers["location"].replace("%20", " ")
    pat = j.k.snapshot().person("Pat Partner")
    assert pat.kind == "team" and pat.role == "Owner" and pat.mobile == "+12157847011"
    j.handle_inbound("sms", "+12157847011", "Ask how many cars are off track")
    assert [b for to, b in j.sms.sent if to == "+12157847011"]
    # their email signs in to the dashboard as an Owner
    sign_in(j, c, "pat@example.com")
    assert c.get("/dashboard/owner").status_code == 200
    # remove: gone again
    sign_in(j, c, "marc@example.com")
    post(c, action="contact_reset", who="Pat Partner")
    assert j.k.snapshot().person("Pat Partner") is None


@pytest.mark.parametrize("mobile,why", [("12345", "a US mobile number"), ("011-555-1212", "a US mobile number"),
                                        ("717-555-0203", "Sam Manager already has")])
def test_bad_phones_are_refused(site, mobile, why):
    j, c = site
    sign_in(j, c, "marc@example.com")
    r = post(c, action="contact", who="Ben Catanese", mobile=mobile, email="", role="Owner", active="1")
    assert "bad=1" in r.headers["location"]
    assert why in c.get(r.headers["location"]).text
    assert j.k.snapshot().person("Ben Catanese").mobile == "717-555-0201"


def test_turn_off_and_back_on(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    post(c, action="contact", who="Dan Driver", mobile="717-555-0206", email="", role="Driver")  # no active=1
    assert j.k.snapshot().person("Dan Driver").contact_status == "Inactive"
    assert "turned off on the dashboard" in c.get("/dashboard/people").text
    post(c, action="contact", who="Dan Driver", mobile="717-555-0206", email="", role="Driver", active="1")
    assert j.k.snapshot().person("Dan Driver").contact_status == "Active"


def test_managers_cannot_edit_phones(site):
    j, c = site
    sign_in(j, c, "sam@example.com")
    assert "phone, email and role" not in c.get("/dashboard/people").text
    r = post(c, action="contact", who="Ben Catanese", mobile="215-784-7099", email="", role="Owner", active="1")
    assert r.status_code == 404
    assert post(c, action="add_person", who="X Y", mobile="215-784-7012", role="Owner").status_code == 404
    with pytest.raises(PermissionError):
        teamedits.save(j.db, j.k.snapshot(), j.k.snapshot().person("Sam Manager"), "Sam Manager", "", "", "Owner")


def test_us_mobile():
    assert teamedits.us_mobile("1 (215) 784-7052") == "+12157847052"
    assert teamedits.us_mobile("115-784-7052") == ""
    assert teamedits.us_mobile("+44 20 7946 0958") == ""


# ---- roles and permissions live in Jimmy (Marc, Dec 15) -------------------------------------
def test_owners_see_roles_card_managers_do_not(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    page = c.get("/dashboard/people").text
    assert "Roles and permissions" in page and "Owners who can sign in:</b> Ben Catanese, Marc Rubino" in page
    sign_in(j, c, "sam@example.com")
    assert "Roles and permissions" not in c.get("/dashboard/people").text


def test_role_change_is_logged_and_shows_in_history(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    post(c, action="contact", who="Sam Manager", mobile="717-555-0203", email="sam@example.com", role="Owner", active="1")
    ev = list(j.db.events("role_change"))[-1]
    assert ev["actor"] == "Marc Rubino" and ev["person"] == "Sam Manager"
    assert ev["data"]["before"] == "Manager" and ev["data"]["after"] == "Owner"
    sign_in(j, c, "sam@example.com")
    assert c.get("/dashboard/owner").status_code == 200  # Sam is an Owner now
    hist = c.get("/dashboard/activity").text
    assert "Sam Manager&#x27;s role: Manager → Owner" in hist


def test_last_owner_cannot_be_demoted_turned_off_or_lose_email(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    # Ben stops being an owner: fine, Marc is still one
    r = post(c, action="contact", who="Ben Catanese", mobile="717-555-0201", email="ben@example.com", role="Buyer",
             active="1")
    assert "bad=1" not in r.headers["location"]
    for form in ({"role": "Manager", "active": "1", "email": "marc@example.com"},
                 {"role": "Owner", "email": "marc@example.com"},  # turned off
                 {"role": "Owner", "active": "1", "email": ""}):  # no email = can't sign in
        r = post(c, action="contact", who="Marc Rubino", mobile="717-555-0202", **form)
        assert "bad=1" in r.headers["location"], form
        assert "last Owner who can sign in" in c.get(r.headers["location"]).text
    assert j.k.snapshot().person("Marc Rubino").role == "Owner"
    assert c.get("/dashboard/owner").status_code == 200


def test_render_list_does_not_beat_a_role_set_in_jimmy(site):
    j, c = site
    j.cfg.owner_emails = ["sam@example.com"]
    j.db.put("roles:env_adopted", "1")  # already moved in
    j.db.put(teamedits._key("Marc Rubino"), '{"name": "Marc Rubino", "admin": true}')  # Marc is the Admin
    sign_in(j, c, "marc@example.com")
    post(c, action="contact", who="Sam Manager", mobile="717-555-0203", email="sam@example.com", role="Staff", active="1")
    c.cookies.clear()
    c.post("/dashboard/login", data={"email": "sam@example.com"})
    assert not [t for (t, s, b) in j.email.sent if t == "sam@example.com"]  # Staff can't sign in, Render or not


def test_break_glass_when_nobody_on_people_is_an_owner(site):
    j, c = site
    j.cfg.owner_emails = ["marc@example.com"]
    j.db.put("roles:env_adopted", "1")
    # both owners lose their emails on the sheet side (simulated): nobody on People can sign in as Owner
    for name in ("Ben Catanese", "Marc Rubino"):
        j.db.put(teamedits._key(name), '{"role": "Staff"}')
    snap = j.k.snapshot()
    assert not teamedits.owners(snap) and dashboard.break_glass(j, snap)
    sign_in(j, c, "marc@example.com")
    # no Admin either, so Jimmy saves Marc as Admin (and Owner) on People: the Render list is back on standby
    assert c.get("/dashboard/owner").status_code == 200
    marc = j.k.snapshot().person("Marc Rubino")
    assert marc.role == "Owner" and teamedits.is_admin(j.db, marc)
    assert not dashboard.break_glass(j, j.k.snapshot())
    ev = list(j.db.events("role_change"))[-1]
    assert ev["actor"] == "Jimmy" and ev["data"]["after"] == "Admin" and "JIMMY_OWNER_EMAILS" in ev["data"]["why"]


def test_people_edits_work_in_read_only_mode(site):
    """Marc (Dec 15) couldn't add Connor before Go live: People only writes to Jimmy's own database."""
    from jimmy.readonly import POST_ALLOWED
    assert "/dashboard/people" in POST_ALLOWED
    j, c = site
    j.cfg.read_only = True
    sign_in(j, c, "marc@example.com")
    r = post(c, action="add_person", who="Connor Launch", mobile="215-784-7013", email="connor@example.com",
             role="Manager", active="1")
    assert "Added Connor Launch" in r.headers["location"].replace("%20", " ")
    assert j.k.snapshot().person("Connor Launch").role == "Manager"


# ---- Admin above Owner, and Delete person (Marc, Dec 15) -------------------------------------
def _make_marc_admin(j, c):
    sign_in(j, c, "marc@example.com")
    r = post(c, action="contact", who="Marc Rubino", mobile="717-555-0202", email="marc@example.com", role="Admin",
             active="1")
    assert "bad=1" not in r.headers["location"]
    assert teamedits.is_admin(j.db, j.k.snapshot().person("Marc Rubino"))


def test_only_admin_changes_owners(site):
    j, c = site
    _make_marc_admin(j, c)  # no Admin yet, so an Owner can make the first one
    ev = list(j.db.events("role_change"))[-1]
    assert ev["data"]["before"] == "Owner" and ev["data"]["after"] == "Admin"
    sign_in(j, c, "ben@example.com")  # Ben: Owner, not Admin
    page = c.get("/dashboard/people").text
    assert "Only an Admin can change, turn off or delete an Owner or Admin" in page
    assert "<b>Admin:</b> Marc Rubino" in page
    for who, mob, em, role in (("Marc Rubino", "717-555-0202", "marc@example.com", "Manager"),
                               ("Sam Manager", "717-555-0203", "sam@example.com", "Owner")):
        r = post(c, action="contact", who=who, mobile=mob, email=em, role=role, active="1")
        assert "bad=1" in r.headers["location"], who
    assert j.k.snapshot().person("Marc Rubino").role == "Owner"
    assert j.k.snapshot().person("Sam Manager").role == "Manager"
    # Owners still manage Managers and staff
    r = post(c, action="contact", who="Sam Manager", mobile="717-555-0203", email="sam@example.com", role="Staff",
             active="1")
    assert "bad=1" not in r.headers["location"]
    # Marc (Admin) makes Ben's role Manager
    sign_in(j, c, "marc@example.com")
    post(c, action="contact", who="Ben Catanese", mobile="717-555-0201", email="ben@example.com", role="Manager",
         active="1")
    assert j.k.snapshot().person("Ben Catanese").role == "Manager"


def test_never_zero_admins(site):
    j, c = site
    _make_marc_admin(j, c)
    r = post(c, action="contact", who="Marc Rubino", mobile="717-555-0202", email="marc@example.com", role="Owner",
             active="1")
    assert "bad=1" in r.headers["location"] and "last Admin" in c.get(r.headers["location"]).text
    r = post(c, action="delete_person", who="Marc Rubino", confirm="Marc Rubino")
    assert "bad=1" in r.headers["location"]
    # with a second Admin, Marc may step down
    post(c, action="contact", who="Ben Catanese", mobile="717-555-0201", email="ben@example.com", role="Admin",
         active="1")
    r = post(c, action="contact", who="Marc Rubino", mobile="717-555-0202", email="marc@example.com", role="Owner",
             active="1")
    assert "bad=1" not in r.headers["location"]


def test_admin_deletes_connor_with_confirm_and_can_restore(site):
    j, c = site
    j.cfg.owner_emails = ["connor@example.com"]  # even on the Render list, a deleted person stays out
    j.db.put("roles:env_adopted", "1")
    _make_marc_admin(j, c)
    post(c, action="add_person", who="Connor Launch", mobile="215-784-7013", email="connor@example.com",
         role="Owner", active="1")
    page = c.get("/dashboard/people").text
    assert "Delete Connor" in page and "Type <b>Connor Launch</b> to confirm" in page
    r = post(c, action="delete_person", who="Connor Launch", confirm="connor")
    assert "bad=1" in r.headers["location"]
    assert j.k.snapshot().person("Connor Launch") is not None
    r = post(c, action="delete_person", who="Connor Launch", confirm="Connor Launch")
    assert "Deleted Connor Launch" in r.headers["location"].replace("%20", " ")
    assert j.k.snapshot().person("Connor Launch") is None
    ev = list(j.db.events("person_deleted"))[-1]
    assert ev["actor"] == "Marc Rubino" and ev["data"]["role"] == "Owner"
    assert "deleted Connor Launch (Owner)" in c.get("/dashboard/activity").text
    assert "Deleted people (1)" in c.get("/dashboard/people").text
    c2 = type(c)(c.app, base_url="https://testserver")
    c2.post("/dashboard/login", data={"email": "connor@example.com"})
    assert not [t for (t, s, b) in j.email.sent if t == "connor@example.com" and "sign-in code" in s]  # can't sign in
    r = post(c, action="restore", who="Connor Launch")
    assert "Restored Connor Launch" in r.headers["location"].replace("%20", " ")
    assert j.k.snapshot().person("Connor Launch").role == "Owner"


def test_owner_deletes_staff_but_not_admin(site):
    j, c = site
    _make_marc_admin(j, c)
    sign_in(j, c, "ben@example.com")
    r = post(c, action="delete_person", who="Marc Rubino", confirm="Marc Rubino")
    assert "bad=1" in r.headers["location"] and "Only an Admin" in c.get(r.headers["location"]).text
    r = post(c, action="delete_person", who="Dan Driver", confirm="Dan Driver")
    assert "bad=1" not in r.headers["location"] and j.k.snapshot().person("Dan Driver") is None
