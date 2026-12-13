"""Report builder (Marc, Dec 13): plain-words reports emailed as PDF or CSV, once or on a schedule."""
import pytest

from jimmy import askjimmy as A
from jimmy import reportbuilder as RB
from tests.test_askjimmy import j, sign_in, site  # noqa: F401  (fixtures)

BASE = RB.BASE


def ben(j):
    return j.k.snapshot().person("Ben Catanese")


@pytest.mark.parametrize("text,want", [
    ("Email me a CSV of every car in stock with days since purchase", {"fmt": "csv", "cadence": "now"}),
    ("Every Monday at 8am, a PDF of cars in stock over 21 days", {"fmt": "pdf", "cadence": "weekly", "weekday": 0,
                                                                 "time": "08:00"}),
    ("Every weekday at 7:30am, a spreadsheet of steps due today", {"fmt": "csv", "cadence": "weekdays", "time": "07:30"}),
    ("On the 1st of each month at 9am, recon spend per car", {"cadence": "monthly", "monthday": 1, "time": "09:00"}),
    ("Thursdays at 2pm the Friday run", {"cadence": "weekly", "weekday": 3, "time": "14:00"}),
    ("Tomorrow at 6am aging cars as a PDF", {"cadence": "once", "run_on": "2026-12-15", "time": "06:00"}),
    ("Daily at 5pm open approvals", {"cadence": "daily", "time": "17:00"}),
])
def test_plain_words(j, text, want):  # noqa: F811
    got = RB.parse(j, text)
    assert {k: got[k] for k in want} == want
    assert got["title"]


def test_build_now_emails_a_csv_to_me_only(j, site):  # noqa: F811
    c = site
    sign_in(j, c, "ben@example.com")
    home = c.get(BASE)
    assert home.status_code == 200 and "Get one now" in home.text and "Schedule it" in home.text
    assert "Report builder" in c.get("/dashboard").text  # in the Reports menu
    r = c.post(BASE, data={"text": "Email me a CSV of every car in stock with days since purchase"},
               follow_redirects=False)
    assert r.status_code == 303
    i = max(n for n, x in enumerate(j.email.sent) if x[0] == "ben@example.com" and "Jimmy report" in x[1])
    att = j.email.extras[i]["attachments"]
    assert att and att[0]["Name"].endswith(".csv") and att[0]["ContentType"] == "text/csv"
    head = att[0]["Content"].decode("utf-8-sig").splitlines()[0]
    assert "stock" in head and "purchase_date" in head
    page = c.get(BASE).text
    assert "Edit" in page and "Delete" in page and "Sent to you" in page
    run = A.runs(j, "Ben Catanese")[0]
    f = c.get(f"{BASE}/file/{run['id']}.pdf")
    assert f.status_code == 200 and f.content.startswith(b"%PDF")
    assert c.get(f"{BASE}/file/{run['id']}.csv").text.lstrip("﻿").startswith("stock")
    assert j.db.events("askjimmy_builder_sent")
    # not on the Ask Jimmy page's scheduled list
    assert "Email me a CSV" not in c.get("/dashboard/ask").text.split("Recent questions")[0]


def test_scheduled_pdf_edit_and_delete(j, site, clock):  # noqa: F811
    c = site
    sign_in(j, c, "ben@example.com")
    c.post(BASE, data={"text": "Every Monday at 11am, a PDF of cars in stock over 21 days with holding cost"})
    rep = A.reports(j, "Ben Catanese", kind="builder")[0]
    assert (rep["cadence"], rep["weekday"], rep["at"], rep["fmt"]) == ("weekly", 0, "11:00", "pdf")
    before = len(j.email.sent)
    assert A.tick(j) == 0
    clock.set(2026, 12, 14, 11, 5)
    assert A.tick(j) == 1
    new = [(n, x) for n, x in enumerate(j.email.sent) if n >= before]
    assert [x[0] for _, x in new] == ["ben@example.com"]
    assert j.email.extras[new[0][0]]["attachments"][0]["Content"].startswith(b"%PDF")
    # edit: CSV, every day at 7
    assert c.get(f"{BASE}/{rep['id']}").status_code == 200
    c.post(f"{BASE}/{rep['id']}", data={"title": "Aging", "prompt": rep["prompt"], "fmt": "csv", "cadence": "daily",
                                        "at": "07:00", "weekday": "0", "monthday": "1", "run_on": ""})
    rep2 = A.report(j, rep["id"])
    assert (rep2["title"], rep2["fmt"], rep2["cadence"], rep2["at"]) == ("Aging", "csv", "daily", "07:00")
    c.post(f"{BASE}/{rep['id']}/act", data={"action": "delete"})
    assert A.report(j, rep["id"]) is None
    assert j.db.events("askjimmy_report_deleted")


def test_only_my_reports_and_permission(j, site):  # noqa: F811
    c = site
    rid, _, _ = RB.create(j, j.k.snapshot(), ben(j), "Every Friday at 7am, a PDF of the auction run")
    sign_in(j, c, "sam@example.com")  # manager, no Prompt Permission
    assert c.get(BASE).status_code == 404
    assert "/dashboard/reports/builder" not in c.get("/dashboard").text
    A.set_permission(j, j.k.snapshot().person("Sam Manager"), ben(j), True)
    assert c.get(BASE).status_code == 200
    assert "auction run" not in c.get(BASE).text  # Ben's report isn't Sam's
    assert c.get(f"{BASE}/{rid}").status_code == 404
    assert c.post(f"{BASE}/{rid}/act", data={"action": "delete"}).status_code == 404
    assert A.report(j, rid) is not None


def test_sends_in_read_only_mode(j, site):  # noqa: F811
    j.cfg.read_only = True
    rid, msg, now_ = RB.create(j, j.k.snapshot(), ben(j), "PDF of cars that could miss Friday")
    assert now_ and "Building" in msg
    RB.start_now(j, ben(j), rid)
    sent = [n for n, x in enumerate(j.email.sent) if x[0] == "ben@example.com" and "Jimmy report" in x[1]]
    assert sent and j.email.extras[sent[-1]]["attachments"][0]["Name"].endswith(".pdf")
    assert A.tick(j) == 0  # a "now" report isn't run again by the scheduler
