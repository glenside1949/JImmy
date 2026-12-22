"""Help: how-to answers for the whole team (dashboard, to-do pages, "Help ..." texts)."""
import re
from types import SimpleNamespace as N

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import askjimmy as A
from jimmy import dashboard, todo
from jimmy import help as H


@pytest.fixture
def j(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.ask_sync = True
    j.cfg.public_base_url = "https://jimmy.example.com"
    return j


def person(j, name):
    return j.k.snapshot().person(name)


def texts_to(j, phone):
    return [b for to, b in j.sms.sent if to == phone]


class Stub:
    """Stands in for the Anthropic client and records what Help sent."""

    def __init__(self, text="Tap Approve on your list."):
        self.calls = []
        self.text = text
        self.beta = N(messages=N(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        return N(stop_reason="end_turn", content=[N(type="text", text=self.text)],
                 usage=N(input_tokens=200, output_tokens=80, cache_creation_input_tokens=0,
                         cache_read_input_tokens=9000))


# ---- recognising a help question --------------------------------------------------------
@pytest.mark.parametrize("body,q", [
    ("Help how do I approve an estimate?", "how do I approve an estimate?"),
    ("help: where do I upload a bill", "where do I upload a bill"),
    ("Jimmy, help me find a car", "find a car"),
    ("Hey Jimmy help? what does off track mean", "what does off track mean"),
    ("HELP", None),  # the carrier keyword, answered with the required message
    ("help.", None),
    ("helper on 4904 today", None),
    ("4904 done", None),
])
def test_question_in(body, q):
    assert H.question_in(body) == q


# ---- by text -----------------------------------------------------------------------------
def test_staff_member_asks_by_text(j):
    dan = "+17175550206"  # Driver, no Prompt Permission: Help is for everyone on the team
    assert not A.has_permission(j, person(j, "Dan Driver"))
    out = j.handle_inbound("sms", dan, "Help how do I approve an estimate?")
    assert out == []
    reply = texts_to(j, dan)[-1]
    assert reply.startswith("Jimmy: ") and "Y12" in reply and "**" not in reply
    run = H.runs(j, "Dan Driver")[0]
    assert run["channel"] == "sms" and run["status"] == "done" and run["role"] == "staff"
    assert j.db.events("help_question") and j.db.events("help_answer")
    assert not A.runs(j)  # not an Ask Jimmy question


def test_bare_help_keeps_the_carrier_reply_and_adds_a_hint_for_team(j):
    j.handle_inbound("sms", "+17175550206", "HELP")
    reply = texts_to(j, "+17175550206")[-1]
    assert "Reply STOP to opt out" in reply and "text Help and your question" in reply
    j.handle_inbound("sms", "+17175550101", "help")  # a vendor
    vreply = texts_to(j, "+17175550101")[-1]
    assert "Reply STOP to opt out" in vreply and "Help and your question" not in vreply
    assert not H.runs(j)


def test_vendors_dont_get_help(j):
    assert H.handle_message(j, person(j, "Sample Body Shop"), "sms", "+17175550101", "Help how do I get paid") is None
    assert not H.runs(j)


def test_help_works_in_read_only_mode_and_beats_ask_jimmy(j):
    j.cfg.read_only = True
    j.handle_inbound("sms", "+17175550206", "help where do I upload a bill")
    assert "Office > Invoices" in texts_to(j, "+17175550206")[-1] or "Text" in texts_to(j, "+17175550206")[-1]
    # Ben has Prompt Permission, so in read-only any text of his is an Ask, except a Help question
    j.handle_inbound("sms", "+17175550201", "Help how do I cover for someone on vacation?")
    assert H.runs(j, "Ben Catanese") and not A.runs(j, "Ben Catanese")


def test_help_by_email(j):
    p = person(j, "Ben Catanese")
    H.handle_message(j, p, "email", "ben@example.com", "Help: how do I find a car?")
    mail = [x for x in j.email.sent if x[0] == "ben@example.com" and x[1].startswith("Jimmy help")]
    assert mail and "search" in mail[-1][2]


# ---- limits ------------------------------------------------------------------------------
def test_counts_against_the_ai_cap(j):
    j.db.put("ask_cap", "1")
    j.db.put(f"ask_spend:{A._month(j)}", "1.5")
    ans = H.ask(j, person(j, "Dan Driver"), "how do I approve?", "web")
    assert ans.status == "capped" and "paused" in ans.text


def test_daily_limit(j, monkeypatch):
    monkeypatch.setattr(H, "HELP_DAILY", 2)
    dan = person(j, "Dan Driver")
    assert [H.ask(j, dan, "how do I find a car", "web").status for _ in range(3)] == ["done", "done", "limit"]


def test_claude_gets_docs_role_and_no_tools(j):
    stub = Stub()
    j._ask_client = stub
    before = A.spent(j)
    ans = H.ask(j, person(j, "Dan Driver"), "how do I approve an estimate?", "sms")
    assert ans.status == "done" and ans.text == "Tap Approve on your list."
    kw = stub.calls[0]
    assert "tools" not in kw  # no data access at all
    system = kw["system"][0]["text"]
    assert "<docs>" in system and "Second quotes" in system
    assert 'name="render-setup"' not in system  # setup docs are for owners only
    intro = kw["messages"][0]["content"]
    assert "role: Driver" in intro and "staff: no dashboard sign-in" in intro and "no Prompt Permission" in intro
    assert "at most 3 short sentences" in intro  # a text gets a short answer
    assert A.spent(j) > before  # shared AI budget
    H.ask(j, person(j, "Ben Catanese"), "how do I set the Twilio webhook?", "web")
    assert 'name="render-setup"' in stub.calls[1]["system"][0]["text"]


# ---- pages ----------------------------------------------------------------------------------
@pytest.fixture
def site(j):
    for p in j.k.team:
        p.email = p.email or f"{p.name.split()[0].lower()}@example.com"
    app = FastAPI()
    dashboard.register(app, j)
    H.register_staff(app, j)
    return TestClient(app, base_url="https://testserver")


def sign_in(j, c, email):
    c.post("/dashboard/login", data={"email": email})
    code = re.search(r"\b(\d{6})\b", j.email.sent[-1][2]).group(1)
    c.post("/dashboard/login/verify", data={"email": email, "code": code})


def test_dashboard_help_for_a_manager_without_prompt_permission(j, site):
    mgr = next(p for p in j.k.team if p.role == "Manager")
    assert not A.has_permission(j, mgr)
    sign_in(j, site, mgr.email)
    page = site.get("/dashboard/help").text
    assert "Ask how to do something in Jimmy" in page and "How do I approve an estimate?" in page
    assert "href='/dashboard/help'" in site.get("/dashboard").text  # in the menu for everyone
    r = site.post("/dashboard/help", data={"q": "How do I approve an estimate?"}, follow_redirects=False)
    assert r.status_code == 303 and "/dashboard/help?run=" in r.headers["location"]
    page = site.get(r.headers["location"]).text
    assert "class=hans" in page and "Y12" in page and "Your recent questions" not in page
    rid = int(re.search(r"run=(\d+)", r.headers["location"]).group(1))
    site.post("/dashboard/logout")
    site.cookies.clear()
    sign_in(j, site, "ben@example.com")
    assert "Y12" not in site.get(f"/dashboard/help?run={rid}").text  # only your own answers


def test_staff_todo_page_has_help_box_and_answers(j, site):
    dan = person(j, "Dan Driver")
    c = todo.code(j.cfg, dan.name, j.db)
    page = todo.render(j, j.k.snapshot(), dan, f"/t/{c}")
    assert "Need help? Ask how to use Jimmy" in page and f"action='/t/{c}/help'" in page
    vendor = person(j, "Sample Body Shop")
    vpage = todo.render(j, j.k.snapshot(), vendor, "/t/x")  # vendors get it too since Dec 17, with vendor questions
    assert "Need help?" in vpage and "How do I send an estimate?" in vpage and "approve an estimate" not in vpage
    r = site.post(f"/t/{c}/help", data={"q": "how do I ask a teammate for something"}, follow_redirects=False)
    assert r.status_code == 303
    page = site.get(r.headers["location"]).text
    assert "Ask someone on the team" in page and "back to my list" in page
    assert H.runs(j, "Dan Driver")[0]["channel"] == "page"
    vc = todo.code(j.cfg, vendor.name, j.db)
    assert site.get(f"/t/{vc}/help").status_code == 200  # vendors' Help page (Dec 17)
    r = site.post(f"/t/{vc}/help", data={"q": "how do I send my final invoice"}, follow_redirects=False)
    vans = site.get(r.headers["location"]).text
    assert "Send final invoice" in vans and "/about/vendors" in vans
    assert H.runs(j, vendor.name)[0]["role"] == "vendor"
    assert "$" not in H.vendor_docs() and "Ben" not in H.vendor_docs()


def test_read_only_lets_help_posts_through():
    from jimmy.readonly import BILL_PAGE, POST_ALLOWED
    assert "/dashboard/help" in POST_ALLOWED
    assert re.match(BILL_PAGE, "/t/abc123/help") and re.match(BILL_PAGE, "/t/abc/bills/4")
    assert not re.match(BILL_PAGE, "/t/abc/act")


# ---- roles, locations, costs (Dec 17) -------------------------------------------------
def test_help_knows_roles_billing_and_locations(j):
    from jimmy.models import Person
    bea = Person(id="b1", name="Bea Billing", kind="team", role="Billing", tags={"Billing": ["All"]})
    kevin = Person(id="k1", name="Kevin Parts", kind="team", role="Parts", tags={"Parts": ["Salem"]})
    assert H.role_of(bea) == "billing" and H.role_of(kevin) == "staff"
    assert H.role_of(Person(id="a1", name="Al Admin", kind="team", role="Admin")) == "owner"
    t = H.role_text(j, bea)
    assert "Billing: signs in to the dashboard" in t and "role tags: Billing" in t and "add and void costs" in t
    assert "role tags: Parts · Salem" in H.role_text(j, kevin)
    assert "How do I add a small cost or a receipt?" in H.suggestions(bea)
    assert "Who can do what, and how do I give someone a role?" in H.suggestions(person(j, "Ben Catanese"))
    assert "Checked in at" in H._fake_answer("what is a processing location?")
    docs = H.docs_text(False)
    assert "Roles, locations and who does what" in docs and "Reports > Locations" in docs
