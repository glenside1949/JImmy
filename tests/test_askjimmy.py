"""Ask Jimmy: read-only Claude prompt, Prompt Permission, scheduled reports, text and email."""
import re
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import askjimmy as A
from jimmy import dashboard


@pytest.fixture
def j(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.ask_sync = True
    j.cfg.public_base_url = "https://jimmy.example.com"
    return j


def person(j, name):
    return j.k.snapshot().person(name)


# ---- read-only SQL -----------------------------------------------------------------
@pytest.mark.parametrize("sql", [
    "SELECT stock FROM cars_current",
    "WITH x AS (SELECT car_id FROM steps_current WHERE status <> 'Done') SELECT COUNT(*) FROM x",
    "SELECT kind, COUNT(*) FROM events_team GROUP BY kind",
])
def test_allowed_selects(j, sql):
    assert A.check_sql(sql, owner=False, dialect="sqlite") is None


@pytest.mark.parametrize("sql,why", [
    ("DELETE FROM cars_current", "SELECT"),
    ("UPDATE steps_current SET status='Done'", "SELECT"),
    ("SELECT * FROM kv", "isn't available"),
    ("SELECT * FROM main.kv", "plain table name"),
    ("SELECT 1; DROP TABLE events", "exactly one"),
    ("SELECT * FROM events", "isn't available"),  # managers: no sign-in log
    ("SELECT * FROM messages", "isn't available"),
    ("SELECT * FROM sent_keys", "isn't available"),
    ("PRAGMA query_only = OFF", "SELECT"),
    ("SELECT pg_read_file('/etc/passwd')", "isn't allowed"),
])
def test_blocked_sql(j, sql, why):
    assert why in (A.check_sql(sql, owner=False, dialect="sqlite") or "")


def test_owner_reads_history_and_run_sql_returns_rows(j):
    assert A.check_sql("SELECT kind FROM events", owner=True, dialect="sqlite") is None
    from jimmy import mirror
    mirror.sync(j.db, j.k.snapshot(), j.now())
    out = A.run_sql(j, "SELECT stock FROM cars_current ORDER BY stock", owner=True)
    assert out["row_count"] > 0 and out["columns"] == ["stock"]
    assert "error" in A.run_sql(j, "SELECT * FROM kv", owner=True)
    # the connection is not left read-only
    j.db.put("x", "1")
    assert j.db.get("x") == "1"


# ---- permission --------------------------------------------------------------------
def test_permission_defaults_and_only_owners_grant(j):
    ben, sam = person(j, "Ben Catanese"), person(j, "Sam Manager")
    assert A.has_permission(j, ben) and not A.has_permission(j, sam)
    with pytest.raises(PermissionError):
        A.set_permission(j, sam, sam, True)
    A.set_permission(j, sam, ben, True)
    assert A.has_permission(j, sam)
    assert j.db.events("askjimmy_permission")[-1]["actor"] == "Ben Catanese"
    vendor = person(j, "Sample Body Shop")
    assert not A.has_permission(j, vendor)


def test_team_tab_column(j):
    dan = person(j, "Dan Driver")
    dan.prompt_permission = "Yes"
    assert A.has_permission(j, dan)
    dan.prompt_permission = ""
    assert not A.has_permission(j, dan)
    from jimmy.sheets import parse
    raw = {"Team": [["Name", "Mobile", "Email", "Role", "Prompt Permission"],
                    ["Pat Lot", "717-555-0300", "pat@example.com", "Manager", "Yes"]]}
    L, _, _ = parse(raw)
    assert L.team[0].prompt_permission == "Yes"


# ---- asking -------------------------------------------------------------------------
def test_ask_answers_logs_and_counts_spend(j):
    ans = A.ask(j, person(j, "Ben Catanese"), "Which cars are aging?")
    assert ans.status == "done" and "stock" in ans.text
    run = A.get_run(j, ans.run_id)
    assert run["cost"] > 0 and "cars_current" in run["queries"]
    assert A.spent(j) == pytest.approx(run["cost"], rel=1e-3)
    kinds = [e["kind"] for e in j.db.events()]
    assert "askjimmy_question" in kinds and "askjimmy_answer" in kinds


def test_no_permission_and_spend_cap(j):
    assert A.ask(j, person(j, "Sam Manager"), "anything").status == "refused"
    A.set_cap(j, person(j, "Ben Catanese"), "0")
    ans = A.ask(j, person(j, "Ben Catanese"), "aging cars")
    assert ans.status == "capped" and "cap" in ans.text
    assert j.db.events("askjimmy_capped")
    with pytest.raises(PermissionError):
        A.set_cap(j, person(j, "Sam Manager"), "500")


def test_markdown_is_escaped():
    html = A.render_md("Hi <script>x</script>\n\n| a | b |\n|---|---|\n| **1** | 2 |\n\n- one\n- two")
    assert "<script>" not in html and "<table>" in html and "<b>1</b>" in html and "<li>one</li>" in html


# ---- scheduling ----------------------------------------------------------------------
def test_next_run_eastern(j):
    rep = {"cadence": "weekly", "weekday": 0, "at": "08:00"}
    nxt = A.next_run(j, rep, j.now())  # clock: Monday 12/14 10 AM ET
    loc = nxt.astimezone(j.cfg.tz)
    assert (loc.weekday(), loc.hour, loc.day) == (0, 8, 21)
    loc = A.next_run(j, {"cadence": "weekdays", "at": "07:30"}, j.now()).astimezone(j.cfg.tz)
    assert (loc.day, loc.hour, loc.minute) == (15, 7, 30)


def test_scheduled_report_runs_and_emails_only_permitted_team(j, clock):
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")
    rid, msg = A.save_report(j, snap, ben, {"title": "Aging cars", "prompt": A.TEMPLATES[1]["prompt"],
                                            "cadence": "daily", "at": "11:00", "email": True, "text": True,
                                            "recipients": ["Sam Manager", "Marc Rubino", "Sample Body Shop"]})
    assert "Next run" in msg
    rep = A.report(j, rid)
    assert rep["recipients"] == ["Ben Catanese", "Marc Rubino"]  # no vendor, no one without permission
    assert A.tick(j) == 0
    clock.set(2026, 12, 14, 11, 5)
    assert A.tick(j) == 1
    assert A.tick(j) == 0  # not twice
    emails = [x for x in j.email.sent if "Jimmy report: Aging cars" in x[1]]
    assert {x[0] for x in emails} == {"ben@example.com", "marc@example.com"}
    texts = [b for _, b in j.sms.sent if "Jimmy report, Aging cars" in b]
    assert len(texts) == 2 and "/dashboard/ask/run/" in texts[0]
    assert len(A.runs(j, report_id=rid)) == 1
    assert j.db.events("askjimmy_report_sent")


def test_scheduled_text_waits_for_texting_hours(j, clock):
    snap = j.k.snapshot()
    rid, _ = A.save_report(j, snap, snap.person("Ben Catanese"), {"title": "Early", "prompt": "aging cars",
                                                                  "cadence": "daily", "at": "05:00", "text": True})
    clock.set(2026, 12, 15, 5, 1)
    sent = len(j.sms.sent)
    A.tick(j)
    assert len(j.sms.sent) == sent
    assert [m for m in j.db.queued() if m["provider_id"] == "ask_report"]


# ---- by text and email ---------------------------------------------------------------
def test_owner_asks_by_text(j):
    out = j.handle_inbound("sms", "+17175550201", "Ask which cars are aging the most?")
    assert out == []
    replies = [b for to, b in j.sms.sent if to == "+17175550201"]
    assert replies and replies[-1].startswith("Jimmy: ")
    assert "https://jimmy.example.com/dashboard/ask/run/" in replies[-1]  # long report: summary + link
    assert A.runs(j, "Ben Catanese")[0]["channel"] == "sms"


def test_schedule_by_text(j):
    j.handle_inbound("sms", "+17175550202", "Send me aging cars every Monday 8am")
    reps = A.reports(j, "Marc Rubino")
    assert len(reps) == 1 and reps[0]["cadence"] == "weekly" and reps[0]["weekday"] == 0 and reps[0]["at"] == "08:00"
    assert "Saved" in [b for to, b in j.sms.sent if to == "+17175550202"][-1]


def test_no_permission_by_text(j):
    out = j.handle_inbound("sms", "+17175550206", "Ask how many cars are off track")
    assert out and "Prompt Permission" in out[0]
    assert not A.runs(j)
    # an ordinary reply that only looks like a report word isn't hijacked
    assert A.handle_message(j, person(j, "Dan Driver"), "sms", "+17175550206", "Report: car 4904 picked up") is None


def test_ask_by_email_gets_whole_report(j):
    j.handle_inbound("email", "ben@example.com", "Ask: aging cars please")
    mail = [x for x in j.email.sent if x[0] == "ben@example.com" and x[1].startswith("Ask Jimmy")]
    assert mail and "Days" in mail[-1][2] and "/dashboard/ask/run/" in mail[-1][2]


# ---- dashboard -----------------------------------------------------------------------
@pytest.fixture
def site(j):
    for p in j.k.team:
        p.email = p.email or f"{p.name.split()[0].lower()}@example.com"
    app = FastAPI()
    dashboard.register(app, j)
    return TestClient(app, base_url="https://testserver")


def sign_in(j, c, email):
    c.post("/dashboard/login", data={"email": email})
    code = re.search(r"is (\d{6})", [b for (t, s, b) in j.email.sent if t == email][-1]).group(1)
    c.post("/dashboard/login/verify", data={"email": email, "code": code})


def test_dashboard_ask_flow(j, site):
    c = site
    sign_in(j, c, "ben@example.com")
    home = c.get("/dashboard/ask")
    assert home.status_code == 200 and "Ask Jimmy" in home.text and "Friday run readiness" in home.text
    assert "AI spend" in home.text and "class=mic" in home.text or "SpeechRecognition" in home.text
    r = c.post("/dashboard/ask", data={"prompt": A.TEMPLATES[0]["prompt"]}, follow_redirects=False)
    assert r.status_code == 303 and "/dashboard/ask/run/" in r.headers["location"]
    page = c.get(r.headers["location"])
    assert "Manheim" in page.text and "Save as a scheduled report" in page.text
    r = c.post("/dashboard/ask/report", data={"title": "Friday run", "prompt": "friday run", "cadence": "weekly",
                                              "weekday": "3", "at": "07:30", "email": "1"}, follow_redirects=False)
    rep_url = r.headers["location"].split("?")[0]
    assert "Thursdays at 7:30 AM" in c.get(rep_url).text
    r = c.post(rep_url + "/act", data={"action": "run"}, follow_redirects=False)
    assert "/dashboard/ask/run/" in r.headers["location"]
    assert "Past runs" in c.get(rep_url).text
    c.post("/dashboard/ask/settings", data={"cap": "250"})
    assert A.cap(j) == 250


def test_manager_needs_permission_and_owner_grants_on_people_page(j, site):
    c = site
    sign_in(j, c, "sam@example.com")
    assert c.get("/dashboard/ask").status_code == 404
    assert "/dashboard/ask'" not in c.get("/dashboard").text
    assert "Prompt Permission" not in c.get("/dashboard/people").text  # managers don't see the switch
    assert c.post("/dashboard/people", data={"who": "Sam Manager", "action": "prompt_perm", "on": "1"}).status_code == 404
    c.cookies.clear()
    sign_in(j, c, "ben@example.com")
    assert "Prompt Permission" in c.get("/dashboard/people").text
    c.post("/dashboard/people", data={"who": "Sam Manager", "action": "prompt_perm", "on": "1"})
    c.cookies.clear()
    sign_in(j, c, "sam@example.com")
    assert c.get("/dashboard/ask").status_code == 200
    # Sam can't open Ben's answers
    ben_run = A.ask(j, person(j, "Ben Catanese"), "aging cars").run_id
    assert c.get(f"/dashboard/ask/run/{ben_run}").status_code == 404


# ---- texting Jimmy before go-live (Marc, Dec 11: "I texted and no response") ----------
class _Twilio:
    sent: list = []

    def __init__(self, cfg, client=None):
        pass

    def send(self, to, body):
        _Twilio.sent.append((to, body))
        return "SMlive"


def test_owner_phone_bootstrap_and_live_reply_on_sample_data(j, monkeypatch):
    import jimmy.channels as ch
    monkeypatch.setattr(ch, "TwilioSms", _Twilio)
    _Twilio.sent = []
    j.cfg.twilio_account_sid, j.cfg.twilio_auth_token, j.cfg.twilio_messaging_service_sid = "AC1", "tok", "MG1"
    j.cfg.owner_phones = {"717-555-7777": "Marc Rubino"}
    j.handle_inbound("sms", "+17175557777", "Ask which cars are aging?")
    assert _Twilio.sent and _Twilio.sent[-1][0] == "+17175557777"
    assert _Twilio.sent[-1][1].startswith("Jimmy: (sample data until Jimmy goes live)")
    assert not [b for to, b in j.sms.sent if to == "+17175557777"]  # not swallowed by the fake sender
    # a stranger still gets nothing
    j.handle_inbound("sms", "+17175558888", "Ask anything")
    assert not [x for x in _Twilio.sent if x[0] == "+17175558888"]


def test_marc_asks_in_test_mode_after_a_vendor_text(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make(test_mode=True)
    j.ask_sync = True
    j.db.put("test_last_recipient", "Sample Body Shop")  # Jimmy last texted a vendor
    j.handle_inbound("sms", "+17175559999", "Ask how many cars are aging")
    assert A.runs(j)[0]["person"] == "Marc Rubino"
    assert [b for to, b in j.sms.sent if to == "+17175559999" and "Jimmy:" in b]


def test_twilio_signature_on_render_address(tmp_path, monkeypatch):
    import importlib

    from fastapi.testclient import TestClient

    from jimmy.channels import twilio_signature_ok  # noqa: F401
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/s.db")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tok")
    monkeypatch.setenv("JIMMY_PUBLIC_URL", "https://jimmy.glensideauto.com")
    import base64
    import hashlib
    import hmac as _h

    import jimmy.app as appmod
    importlib.reload(appmod)
    params = {"From": "+17175550101", "Body": "hi", "NumMedia": "0"}

    def sign(url):
        s = url + "".join(k + params[k] for k in sorted(params))
        return base64.b64encode(_h.new(b"tok", s.encode(), hashlib.sha1).digest()).decode()
    c = TestClient(appmod.app, base_url="https://jimmy-web.onrender.com")
    r = c.post("/twilio/sms", data=params, headers={"x-twilio-signature": sign("https://jimmy-web.onrender.com/twilio/sms")})
    assert r.status_code == 200
    r = c.post("/twilio/sms", data=params, headers={"x-twilio-signature": "bad"})
    assert r.status_code == 403
    assert appmod.jimmy.db.events("twilio_bad_signature")
    monkeypatch.delenv("TWILIO_AUTH_TOKEN")
    importlib.reload(appmod)


def test_ask_by_text_works_in_read_only_mode(j):
    j.cfg.read_only = True
    j.handle_inbound("sms", "+17175550201", "Ask which cars are aging?")
    assert [b for to, b in j.sms.sent if to == "+17175550201" and b.startswith("Jimmy:")]
    sent = len(j.sms.sent)
    out = j.handle_inbound("sms", "+17175550101", "4904 done")  # an ordinary vendor reply is not acted on
    assert out == [] and len(j.sms.sent) == sent and j.db.events("inbound_ignored")


def test_read_only_web_lets_ask_texts_through(tmp_path, monkeypatch):
    import importlib

    from fastapi.testclient import TestClient
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("JIMMY_READ_ONLY", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/r.db")
    monkeypatch.setenv("JIMMY_INBOUND_EMAIL_SECRET", "e")
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    import jimmy.app as appmod
    importlib.reload(appmod)
    appmod.jimmy.ask_sync = True
    c = TestClient(appmod.app)
    c.post("/twilio/sms", data={"From": "+17175550201", "Body": "Ask which cars are aging?", "NumMedia": "0"})
    assert A.runs(appmod.jimmy) and A.runs(appmod.jimmy)[0]["person"] == "Ben Catanese"
    c.post("/twilio/sms", data={"From": "+17175550201", "Body": "how many cars are aging?", "NumMedia": "0"})
    assert len(A.runs(appmod.jimmy)) == 2  # Ben has Prompt Permission: no "Ask" needed while read-only
    c.post("/twilio/sms", data={"From": "+17175550101", "Body": "4904 done", "NumMedia": "0"})
    assert appmod.jimmy.db.events("inbound_ignored")
    chk = A.texting_check(appmod.jimmy, "https://testserver")
    assert any(t["body"] == "4904 done" and "read-only" in t["then"][0] for t in chk["texts"])
    assert not chk["account_sid"] or not chk["auth_token"]
    assert "webhook is up" in c.get("/twilio/sms").text
    assert A.texting_check(appmod.jimmy, "https://testserver")["webhook_hits"]
    r = c.post("/email/inbound?token=e", json={"From": "ben@example.com", "Subject": "Ask Jimmy", "TextBody": "aging cars"})
    assert r.status_code == 200 and len(A.runs(appmod.jimmy)) == 3
    monkeypatch.setenv("JIMMY_READ_ONLY", "0")
    importlib.reload(appmod)


def test_owner_reply_skips_test_mode_reroute_with_live_twilio(make, monkeypatch):
    import jimmy.channels as ch
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(ch, "TwilioSms", _Twilio)
    _Twilio.sent = []
    j = make(test_mode=True)
    j.ask_sync = True
    j.cfg.test_phone = ""
    j.cfg.twilio_account_sid, j.cfg.twilio_auth_token, j.cfg.twilio_messaging_service_sid = "AC1", "tok", "MG1"
    j.cfg.owner_phones = {"609-313-8042": "Marc Rubino"}
    j.handle_inbound("sms", "+16093138042", "Ask which cars are aging?")
    assert [b for to, b in _Twilio.sent if to == "+16093138042" and "Jimmy:" in b]


def test_texting_check_card(j, site):
    j.cfg.owner_phones = {"609-313-8042": "Marc Rubino"}
    j.handle_inbound("sms", "+16093138042", "Ask which cars are aging?")
    chk = A.texting_check(j, "https://jimmy-web.onrender.com")
    assert ("Marc Rubino", "+16093138042") in chk["owners"]
    assert chk["texts"] and chk["texts"][0]["from"] == "+16093138042"
    assert "https://jimmy-web.onrender.com/twilio/sms" in chk["webhooks"]
    sign_in(j, site, "ben@example.com")
    assert "/dashboard/settings/reports#ask" in site.get("/dashboard/ask").text
    page = site.get("/dashboard/settings/texting")
    assert "Ask Jimmy by text: check" in page.text and "+16093138042" in page.text
    j.cfg.twilio_account_sid, j.cfg.twilio_auth_token = "", "tok"
    page = site.get("/dashboard/settings/texting").text
    assert "missing in Render: TWILIO_ACCOUNT_SID (" in page and "Integration" in page


@pytest.mark.parametrize("body", ["Ask how many cars", "ask: aging", "“Ask how many cars”", "Hey Jimmy, ask how many",
                                  "Jimmy ask aging cars", "  ASK JIMMY aging"])
def test_ask_prefix_is_forgiving(body):
    assert A.is_ask(body) and A.STRONG_RE.match(body)


def test_any_text_from_permitted_owner_in_read_only(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.ask_sync = True
    j.cfg.read_only = True
    j.cfg.owner_phones = {"609-313-8042": "Marc Rubino"}
    j.handle_inbound("sms", "+16093138042", "how many cars are aging?")
    assert A.runs(j) and A.runs(j)[0]["prompt"] == "how many cars are aging?"
    n = len(A.runs(j))
    j.handle_inbound("sms", "+17175558888", "hello")  # a stranger: still ignored
    assert len(A.runs(j)) == n and j.db.events("inbound_ignored")


def test_bare_owner_phone_texts_through_the_web_in_read_only(tmp_path, monkeypatch):
    """Render has JIMMY_OWNER_PHONES=+16093138042 (no name), and a Team row may have the same
    mobile without Prompt Permission: the owner phone still counts."""
    import importlib

    from fastapi.testclient import TestClient
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("JIMMY_READ_ONLY", "1")
    monkeypatch.setenv("JIMMY_OWNER_PHONES", "+16093138042")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/o.db")
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    import jimmy.app as appmod
    importlib.reload(appmod)
    j = appmod.jimmy
    j.ask_sync = True
    next(p for p in j.k.team if p.name == "Dan Driver").mobile = "609-313-8042"
    assert j.k.snapshot().person_by_contact("+16093138042").name == "Dan Driver"
    c = TestClient(appmod.app)
    c.post("/twilio/sms", data={"From": "+16093138042", "Body": "how many cars are aging?", "NumMedia": "0"})
    assert A.runs(j) and A.runs(j)[0]["prompt"] == "how many cars are aging?"
    assert not j.db.events("inbound_ignored")
    monkeypatch.setenv("JIMMY_READ_ONLY", "0")
    monkeypatch.delenv("JIMMY_OWNER_PHONES")
    importlib.reload(appmod)


# ---- every feature, roles and locations (Dec 17) --------------------------------------
def test_ask_knows_features_roles_and_locations(j):
    from jimmy import procloc
    calls = []
    real = A.client(j)
    orig = real.create

    def spy(**kw):
        calls.append(kw)
        return orig(**kw)
    real.beta = A._ns(messages=A._ns(create=spy))
    snap = j.k.snapshot()
    car = snap.cars[0]
    procloc.stamp(j, car, "Salem", "Ben Catanese", "checked in")
    out = A.run_sql(j, "SELECT car_id, location, set_by FROM car_locations", owner=False)
    assert "Salem" in str(out.get("rows")) and car.id in str(out.get("rows")), out
    assert not A.check_sql("SELECT sum(amount) FROM cost_lines WHERE status='active'", False, "sqlite")
    A.ask(j, person(j, "Ben Catanese"), "Who does Parts at Salem, and where do I see location stats?")
    system = calls[0]["system"][0]["text"]
    assert "<jimmy_guide>" in system and "Reports > Locations" in system and "Can / Can't" in system
    assert "car_locations(" in system and "cost_lines(" in system
    intro = calls[0]["messages"][0]["content"]
    assert "Our locations: Manheim, Wyandotte Road, Salem" in intro and "Team roles now:" in intro


def test_billing_gets_dashboard_links():
    from types import SimpleNamespace as N
    assert A.can_sign_in(N(role="Billing", email="bea@example.com"))
    assert not A.can_sign_in(N(role="Parts", email="joey@example.com"))
