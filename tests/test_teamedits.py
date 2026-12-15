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
    page = c.get("/dashboard/people").text
    assert c.get("/dashboard/owner").status_code == 200 and "break-glass" in page
    # fix it in Jimmy: Marc makes himself Owner again, and the Render list goes back to standby
    post(c, action="contact", who="Marc Rubino", mobile="717-555-0202", email="marc@example.com", role="Owner",
         active="1")
    assert not dashboard.break_glass(j, j.k.snapshot())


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
