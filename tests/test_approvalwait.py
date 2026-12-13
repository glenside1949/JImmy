"""Approval wait: working-hours clock, reminders and escalation with approval
rounds on, wait times logged per approver, dashboard numbers."""
from datetime import datetime
from zoneinfo import ZoneInfo

from jimmy import approvalwait as W
from jimmy import owner

ET = ZoneInfo("America/New_York")
BODY, SAM, BEN = "+17175550101", "0203", "0201"


def texts_to(j, suffix):
    return [b for to, b in j.sms.sent if to.endswith(suffix)]


def estimate(j, clock, d=14, h=9, m=0):
    clock.set(2026, 12, d, h, m)
    j.handle_inbound("sms", BODY, "4821", media=[
        (b"ESTIMATE stock 4821 TOTAL $640.00 work: rear bumper", "image/jpeg"), (b"<before>", "image/jpeg")])


def test_working_hours_skip_nights_and_weekends(make):
    cfg = make().cfg
    fri_2pm = datetime(2026, 12, 18, 14, tzinfo=ET)
    mon_9am = datetime(2026, 12, 21, 9, tzinfo=ET)
    assert W.working_hours(cfg, fri_2pm, mon_9am) == 2.0  # 2-3 PM Friday + 8-9 AM Monday
    thu_5pm = datetime(2026, 12, 17, 17, tzinfo=ET)
    assert W.working_hours(cfg, thu_5pm, datetime(2026, 12, 17, 19, tzinfo=ET)) == 1.0  # Thursday ends at 6
    assert W.fmt_hours(0.5) == "30 min" and W.fmt_hours(1) == "1 hr" and W.fmt_hours(2.26) == "2.3 hrs"


def test_rounds_no_longer_reset_the_clock(make, clock):
    """Before: each approval round restarted the clock, so with rounds on an
    estimate could sit for days without a reminder or an escalation."""
    j = make(team_batching=True)
    estimate(j, clock)
    clock.set(2026, 12, 14, 10, 5)
    j.run()
    e = j.db.estimates(step_id="s1")[0]
    assert e["shown_ts"] is not None and e["ready_ts"] is not None
    clock.set(2026, 12, 14, 11, 5)
    j.run()
    assert not [b for b in texts_to(j, SAM) if "reminder" in b]  # only 1 working hour so far
    clock.set(2026, 12, 14, 12, 5)
    j.run()
    rem = [b for b in texts_to(j, SAM) if "reminder" in b]
    assert len(rem) == 1 and "waiting 2 hrs" in rem[0] and "stock 4821" in rem[0] and "/t/" in rem[0]
    clock.set(2026, 12, 14, 13, 5)
    j.run()  # 1 PM round lists it again, without restarting the clock
    assert len([b for b in texts_to(j, SAM) if "reminder" in b]) == 1
    clock.set(2026, 12, 14, 14, 5)
    j.run()
    e = j.db.estimates(step_id="s1")[0]
    assert e["approver"] == "Ben Catanese" and e["tier"] == "Owner"
    waits = j.db.events(W.WAIT_EVENT)
    assert len(waits) == 1 and waits[0]["person"] == "Sam Manager"
    assert waits[0]["data"]["outcome"] == "escalated" and waits[0]["data"]["hours"] == 4.0


def test_clock_waits_for_the_round_and_counts_working_hours_only(make, clock):
    j = make(team_batching=True)
    estimate(j, clock, d=18, h=15, m=30)  # Friday 3:30 PM, texting is over for the week
    clock.set(2026, 12, 18, 15, 35)
    j.run()
    assert W.clock_start(j.db.estimates(step_id="s1")[0]) is None  # Sam hasn't been sent it yet
    for h in (8, 9, 10, 11):
        clock.set(2026, 12, 21, h, 5)
        j.run()
    assert not [b for b in texts_to(j, SAM) if "reminder" in b]  # Monday 10 AM round started the clock
    clock.set(2026, 12, 21, 12, 5)
    j.run()
    rem = [b for b in texts_to(j, SAM) if "reminder" in b]
    assert len(rem) == 1 and "waiting 2 hrs" in rem[0]


def test_no_reminder_right_before_a_round(make, clock):
    j = make(team_batching=True)
    estimate(j, clock, d=14, h=8, m=0)
    clock.set(2026, 12, 14, 10, 5)
    j.run()
    clock.set(2026, 12, 14, 12, 50)  # 2.75 hours waited, but the 1 PM round is due at the next run
    j.run()
    clock.set(2026, 12, 14, 13, 5)
    j.run()
    sam = texts_to(j, SAM)
    assert not [b for b in sam if "reminder" in b]
    rounds = [b for b in sam if "to approve" in b]
    assert len(rounds) == 2 and "(waiting 3 hrs)" in rounds[1]


def test_quiet_mode_gets_no_reminder_but_still_escalates(make, clock):
    j = make(team_batching=True)
    j.k.snapshot().person("Sam Manager").text_mode = "Quiet"
    for p in j.k.team:
        if p.name == "Sam Manager":
            p.text_mode = "Quiet"
    estimate(j, clock)
    for h in (10, 11, 12, 13, 14):
        clock.set(2026, 12, 14, h, 5)
        j.run()
    assert not [b for b in texts_to(j, SAM) if "reminder" in b]
    assert j.db.events("approval_nudge_skipped")
    assert j.db.estimates(step_id="s1")[0]["approver"] == "Ben Catanese"


def test_answer_logs_wait_and_dashboard_numbers(make, clock):
    j = make()  # rounds off: Sam gets the text at once
    estimate(j, clock, h=10)
    clock.set(2026, 12, 14, 11, 30)
    j.handle_inbound("sms", "+17175550203", "Y")
    w = j.db.events(W.WAIT_EVENT)
    assert len(w) == 1 and w[0]["data"]["outcome"] == "approved" and w[0]["data"]["hours"] == 1.5
    assert W.step_wait_hours(j, "s1") == 1.5 and W.car_wait_hours(j, "c1") == 1.5
    rows = W.by_person(j)
    sam = next(r for r in rows if r.name == "Sam Manager")
    assert sam.answered == 1 and sam.avg == 1.5 and sam.over == 0
    assert W.overall(rows)[0] == 1.5
    html = owner.render(j, j.k.snapshot())
    assert "Approval speed" in html and "Sam Manager" in html and "1.5 hrs" in html


def test_reminder_with_rounds_off_still_texts(make, clock):
    j = make()
    estimate(j, clock, h=10)
    clock.set(2026, 12, 14, 12, 5)
    j.run()
    assert [b for b in texts_to(j, SAM) if "reminder" in b and "waiting 2.1 hrs" in b]
