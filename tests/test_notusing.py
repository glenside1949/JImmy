"""Who isn't using Jimmy, on the team and vendor scorecards (Marc, Dec 22)."""
from jimmy import notusing as N, scorecard, teamasks, teamscore, todo
from tests.test_dashboard import sign_in, site  # noqa: F401


def _rows(j, kind):
    return {r.person.name: r for r in N.collect(j, j.k.snapshot(), kind)[0]}


def _ask(j, who):
    snap = j.k.snapshot()
    teamasks.post(j, snap, snap.person("Sam Manager"), None, "keys?", to=[snap.person(who)])


def test_never_then_using_then_not_lately(make, clock):
    j = make()
    _ask(j, "Dee Detail")
    r = _rows(j, "team")["Dee Detail"]
    assert r.group == N.NEVER and r.tasks and r.messaged  # Jimmy texting them isn't them using it
    assert "Sam Manager" not in _rows(j, "team")  # just wrote a note
    todo.render(j, j.k.snapshot(), j.k.snapshot().person("Dee Detail"), "/t/x", preview=True)
    assert _rows(j, "team")["Dee Detail"].group == N.NEVER  # someone else looking at it
    todo.render(j, j.k.snapshot(), j.k.snapshot().person("Dee Detail"), "/t/x")
    assert "Dee Detail" not in _rows(j, "team")
    clock.set(2026, 12, 16, 10)  # Wednesday: 2 working days later still counts
    assert "Dee Detail" not in _rows(j, "team")
    clock.set(2026, 12, 17, 10)
    assert _rows(j, "team")["Dee Detail"].group == N.STALE


def test_nothing_to_do_is_not_a_problem(make):
    j = make()
    vendor = next(v for v in j.k.snapshot().vendors if not todo.tasks_for(j, j.k.snapshot(), v))
    assert _rows(j, "vendor")[vendor.name].group == N.IDLE
    html = N.card(j, j.k.snapshot(), "vendor")
    assert vendor.name in html.split("<details")[1] and vendor.name not in html.split("<details")[0]


def _text(j, p, status="sent"):
    j.db.add_message(direction="out", channel="sms", person=p.name, intended_to=p.mobile, actual_to=p.mobile, body="hi", status=status)


def test_cant_reach_says_why(make):
    j = make()
    p = next(v for v in j.k.vendors if todo.tasks_for(j, j.k.snapshot(), v))
    assert _rows(j, "vendor")[p.name].why == "Jimmy hasn't sent them anything yet"  # not the vendor's fault
    _text(j, p)
    assert _rows(j, "vendor")[p.name].group == N.NEVER
    p.email, p.opted_in = "", False
    r = _rows(j, "vendor")[p.name]
    assert r.group == N.CANT and "text consent" in r.why
    p.opted_in = True
    j.db.set_contact(p.name, opted_out=1)
    assert "STOP" in _rows(j, "vendor")[p.name].why
    p.mobile = ""
    assert _rows(j, "vendor")[p.name].why == "No mobile or email on file"
    p.email = "v@example.com"
    assert _rows(j, "vendor")[p.name].group == N.NEVER
    j.cfg.allow_list = ["other@example.com"]
    assert _rows(j, "vendor")[p.name].why == "Not on the pilot list"


def test_signing_up_is_not_using_but_a_text_back_is(make):
    j = make()
    p = next(v for v in j.k.vendors if todo.tasks_for(j, j.k.snapshot(), v))
    _text(j, p)
    j.db.log("consent_signed", person=p.name, actor=p.name)
    r = _rows(j, "vendor")[p.name]
    assert r.group == N.NEVER and r.signed_up
    j.handle_inbound("sms", p.mobile, "ok")
    assert p.name not in _rows(j, "vendor")


def test_on_both_pages(site):
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    for p in ("/dashboard/team-scorecard", "/dashboard/vendors"):
        assert "Not using Jimmy" in c.get(p).text
    assert "Not using Jimmy" not in c.get("/dashboard/team-scorecard?week=2026-11-02").text  # it's about now
