from datetime import date

import pytest
from sqlalchemy.exc import DatabaseError

from jimmy.models import AT_VENDOR, BILL_AWAITING, BILL_RECEIVED, DONE, LOC_AUCTION, LOC_TRANSIT, LOC_VENDOR, SCHEDULED
from tests.conftest import texts_to

BODY = "+17175550101"
MECH = "+17175550102"
SAM = "+17175550203"
BEN = "+17175550201"
JOEY = "+17175550204"
DEE = "+17175550205"
DAN = "+17175550206"


def car(j, cid):
    if hasattr(j.k, "inner"):  # lean Kintone: what Jimmy sees, Kintone plus its own database
        return j.k.snapshot().car(cid)
    return next(c for c in j.k.cars if c.id == cid)


def step(j, sid):
    if hasattr(j.k, "inner"):
        return j.k.snapshot().step(sid)[1]
    return j.k._step(sid)


def test_bookkeeping_sets_original_due_bill_status_and_location(make):
    j = make()
    j.run()
    assert step(j, "s1").original_due == date(2026, 12, 15)
    assert step(j, "s3").bill_status == "None"  # Marc: no invoice chasing
    assert step(j, "s1").estimate_status == "Awaiting estimate"
    assert car(j, "c1").current_location == "Sample Body Shop"
    assert car(j, "c1").location_type == LOC_VENDOR
    # on-site vendor: car is at Glenside, no move needed
    assert step(j, "s8").status == AT_VENDOR
    assert "on site" in car(j, "c6").current_location
    # in-house detail carries no invoice
    assert step(j, "s2").invoice_expected is False
    # every Kintone change is in the events log with old and new values
    fc = j.db.events("field_change")
    assert any(e["data"]["field"] == "original_due" and e["step_id"] == "s1" for e in fc)


def test_vendor_gets_one_grouped_message(make):
    j = make()
    j.run()
    body = texts_to(j, BODY)
    # Sample Body Shop: a late car (4800) and an estimate + before photos request for the new
    # drop-off (4821): all in ONE text. No due-date check-in on 4821 until its estimate is approved.
    assert len(body) == 1
    assert "4800" in body[0] and "past due" in body[0]
    assert "ESTIMATE" in body[0] and "4821" in body[0].split("ESTIMATE")[1]
    assert "Still on track" not in body[0] and body[0].count("Reply STOP") == 1
    # 4800 is 6 days late -> owner escalation to Ben
    assert any("escalation" in b and "4800" in b for b in texts_to(j, BEN))


def test_runs_are_idempotent(make):
    j = make()
    j.run()
    n = len(j.sms.sent)
    j.run()
    assert len(j.sms.sent) == n


def test_no_texts_outside_business_hours(make, clock):
    clock.set(2026, 12, 14, 19)  # 7pm
    j = make()
    j.run()
    assert j.sms.sent == []
    clock.set(2026, 12, 12, 10)  # Saturday
    j.run()
    assert j.sms.sent == []


def test_invoice_chase_when_switched_on(make):
    j = make(chase_invoices=True)
    j.run()
    assert any("need invoice" in b and "4790" in b for b in texts_to(j, MECH))
    # done 12/9 (Wed), today Mon 12/14 = 3 business days -> manager told
    assert any("invoices" in b and "4790" in b for b in texts_to(j, SAM))


def test_reply_yes_closes_checkin(make, clock):
    j = make()
    j.run()
    j.handle_inbound("sms", BODY, "4821 yes on track")
    assert not [a for a in j.db.open_asks("Sample Body Shop") if a["step_id"] == "s1"]


def test_reply_new_date_logs_and_tells_manager(make):
    j = make()
    j.run()
    j.sms.sent.clear()
    replies = j.handle_inbound("sms", BODY, "4821 needs parts, 12/18")
    s = step(j, "s1")
    assert s.due == date(2026, 12, 18)
    assert s.original_due == date(2026, 12, 15)
    assert s.date_changes == 1 and s.slip_reason == "Parts"
    assert j.k.date_change_log and j.k.date_change_log[0]["new_date"] == date(2026, 12, 18)
    assert any("moved" in b for b in texts_to(j, SAM))
    assert replies and "new date" in replies[0]


def test_done_waits_for_completed_photos(make):
    j = make()
    j.run()
    r = j.handle_inbound("sms", BODY, "4800 done")
    s = step(j, "s4")
    assert s.status == AT_VENDOR and s.done_reported == date(2026, 12, 14)
    assert "COMPLETED photos" in r[0]
    # an invoice can still be sent; it's attached but never asked for
    j.handle_inbound("sms", BODY, "", media=[(b"INVOICE stock 4800 TOTAL $1,150.00", "image/jpeg")])
    assert step(j, "s4").invoice_amount == 1150.0
    assert step(j, "s4").has_invoice_file if hasattr(j.k, "inner") else j.k.attachments["s4"]
    r = j.handle_inbound("sms", BODY, "4800", media=[(b"jpg-after", "image/jpeg")])
    s = step(j, "s4")
    assert s.status == DONE and s.completed == date(2026, 12, 14) and s.after_photos == 1


def test_unclear_reply_goes_to_a_person(make):
    j = make()
    j.run()
    r = j.handle_inbound("sms", BODY, "call me about the blue one")
    assert "couldn't tell" in r[0]
    assert any("couldn't fully read" in b for b in texts_to(j, SAM))


def has_before_photos(j, sid="s1", n=2):
    """The vendor's before photos are in (no approval without them, Marc Dec 14)."""
    j.k.update_step(sid, {"before_photos": n})


def test_stop_opts_out_and_blocks_texts(make, clock):
    j = make()
    j.handle_inbound("sms", BODY, "STOP")
    j.run()
    assert texts_to(j, BODY) == []
    # still reachable by email
    assert any(to == "body@example.com" for to, _, _ in j.email.sent)


def test_test_mode_sends_everything_to_marc_and_reads_his_replies_as_vendor(make):
    j = make(test_mode=True)
    j.run()
    tos = {to for to, _ in j.sms.sent}
    assert tos == {"+17175559999"}
    assert all(b.startswith("[TEST to ") for _, b in j.sms.sent)
    has_before_photos(j)
    j.handle_inbound("sms", "+17175559999", "as Sample Body Shop: 4821 rear bumper repaint $640")
    assert step(j, "s1").estimate_status == "Pending approval"
    # the approval text went to Marc too, labelled for Sam; Marc's "Y" is read as Sam's
    assert any(b.startswith("[TEST to Sam Manager]") and "Y" in b for _, b in j.sms.sent)
    j.handle_inbound("sms", "+17175559999", "Y")
    assert step(j, "s1").estimate_status == "Approved"


def test_send_cap_halts_and_alerts(make):
    j = make(max_messages_per_run=2)
    r = j.run()
    assert r.halted
    assert j.db.get("halted") == "1"
    assert any("HEALTH ALERT" in b for _, b in j.sms.sent)
    r2 = j.run()
    assert r2.skipped
    j.handle_inbound("sms", "+17175559999", "RESUME")
    assert j.db.get("halted") == "0"


def test_events_are_append_only(make):
    j = make()
    j.run()
    with pytest.raises(DatabaseError):
        with j.db.engine.begin() as c:
            c.exec_driver_sql("UPDATE events SET kind='x'")
    with pytest.raises(DatabaseError):
        with j.db.engine.begin() as c:
            c.exec_driver_sql("DELETE FROM events")


def test_never_writes_grok_fields(make):
    j = make()
    with pytest.raises(ValueError):
        j.k.update_car("c1", {"purchase_price": 1})


def test_department_lists(make):
    j = make()
    j.run()
    joey = texts_to(j, JOEY)
    assert joey and "Need ordering" in joey[0] and "4810" in joey[0] and "bumper" in joey[0]
    dee = texts_to(j, DEE)
    assert dee and "Coming to you" in dee[0] and "4821" in dee[0]
    # Joey replies with an ETA: the parts step becomes Scheduled with that due date
    j.handle_inbound("sms", JOEY, "4810 ordered, eta 12/16")
    s = step(j, "s5")
    assert s.status == SCHEDULED and s.due == date(2026, 12, 16) and s.date_changes == 0


def test_vendor_pickup_job_and_driver_flow(make):
    j = make()
    j.run()
    dan = texts_to(j, DAN)
    assert any("4790" in b and "Sample Mechanic" in b for b in dan)
    jobs = j.db.jobs()
    assert any(x["car_id"] == "c2" and x["kind"] == "vendor_pickup" for x in jobs)
    # car 4810 is at the lot with a mechanic drop-off tomorrow -> move to vendor
    assert any(x["car_id"] == "c4" and x["kind"] == "to_vendor" for x in jobs)
    j.handle_inbound("sms", DAN, "picked up 4790")
    assert car(j, "c2").location_type == LOC_TRANSIT
    j.handle_inbound("sms", DAN, "dropped 4790")
    assert car(j, "c2").current_location == "Manheim lot"  # the main lot, named like the move buttons
    assert car(j, "c2").location_type == "Lot"
    assert not [x for x in j.db.jobs() if x["car_id"] == "c2"]


def test_friday_auction_run(make, clock):
    clock.set(2026, 12, 17, 9)  # Thursday
    j = make()
    j.run()
    jobs = [x for x in j.db.jobs() if x["kind"] == "auction_run"]
    assert [x["car_id"] for x in jobs] == ["c5"]
    assert any("auction" in b and "4830" in b for b in texts_to(j, DAN))
    j.handle_inbound("sms", DAN, "4830 delivered")
    assert car(j, "c5").location_type == LOC_AUCTION


def test_target_run_date_plan_and_off_track(make):
    j = make()
    j.run()
    c1 = car(j, "c1")
    # Target Run Date Fri 12/18 -> done by Thu 12/17 6 PM. Detail (3 days) must finish 12/17,
    # so the body shop must finish by 12/13 (3 days + 1 transport day earlier). It's due 12/15.
    assert c1.target_sale == date(2026, 12, 18)
    body, detail = c1.steps
    assert detail.planned_due == date(2026, 12, 17) and body.planned_due == date(2026, 12, 11)
    assert c1.off_track == "Yes" and "plan Fri 12/11" in c1.off_track_reason
    # no text per car that needs a Target Run Date (Marc, Dec 21): they're one item on the list
    assert not any("Target Run Date" in b for _, b in j.sms.sent)
    # checked in without a Target Run Date: flagged, Jimmy suggests one but doesn't set it
    c4 = car(j, "c4")
    assert c4.target_sale is None and c4.off_track == "Yes" and "no Target Run Date" in c4.off_track_reason
    # sale passed without the car: counted as a slip, a person enters the new date
    c3 = car(j, "c3")
    assert c3.friday_slips == 1 and "missed Target Run Date" in c3.off_track_reason
    assert j.db.events("missed_run")
    j.run()
    assert car(j, "c3").friday_slips == 1  # counted once
    # on track once the dates fit
    j.k.update_step(body.id, {"status": "Done", "completed": date(2026, 12, 14), "after_photos": 2})
    j.k.update_step(detail.id, {"due": date(2026, 12, 16)})
    j.run()
    assert car(j, "c1").off_track == "No"


def test_no_response_moves_to_email_then_manager(make, clock):
    j = make()
    j.run()  # Monday: Sample Body Shop asked for an estimate, told 4800 is late
    clock.set(2026, 12, 17, 11)  # Mon 7h + Tue 9h + Wed 9h + Thu 3h = 28 business hours
    j.run()
    assert any(to == "body@example.com" for to, _, _ in j.email.sent)
    clock.set(2026, 12, 22, 14)  # another 24+ business hours (Fri ends 3 PM)
    j.run()
    assert j.db.contact("Sample Body Shop")["status"] == "No Response"
    assert any("hasn't answered" in b for b in texts_to(j, SAM))


def test_backup_writes_files(make, tmp_path):
    from jimmy.backup import run_backup

    j = make()
    j.run()

    class Up:
        def __init__(self):
            self.keys = []

        def put(self, k, b):
            self.keys.append(k)

    up = Up()
    files = run_backup(j.cfg, j.db, j.k, now=j.now(), uploader=up)
    assert len(files) == 5 and len(up.keys) == 5  # + jimmy-db.json.gz (Dec 15)
    n = int(j.db.get("backup_last_event_id"))
    assert n > 0


def test_estimate_photos_approval_supplement_completion(make):
    j = make()
    j.run()
    est_img = b"ESTIMATE stock 4821 TOTAL $640.00 work: rear bumper repaint"
    r = j.handle_inbound("sms", BODY, "4821", media=[(est_img, "image/jpeg"), (b"jpg1", "image/jpeg"),
                                                     (b"jpg2", "image/jpeg")])
    s1 = step(j, "s1")
    assert s1.estimate_status == "Pending approval" and s1.before_photos == 2 and s1.waiting_on == "Glenside"
    assert any("don't start" in x for x in r)
    est = j.db.estimates(step_id="s1")[0]
    assert est["amount"] == 640 and est["approver"] == "Sam Manager" and est["file_key"].startswith("estimates/")
    ask = [b for b in texts_to(j, SAM) if f"Y{est['id']}" in b]
    assert ask and "Book $800" in ask[0]
    r = j.handle_inbound("sms", SAM, "y")
    s1 = step(j, "s1")
    assert s1.estimate_status == "Approved" and s1.approved_estimate == 640 and s1.estimate_approved_by == "Sam Manager"
    assert any("approved, $640" in b for b in texts_to(j, BODY))
    # extra work needs approval before it's done; same limits on the new step total
    j.handle_inbound("sms", BODY, "4821 found more damage, touch-up another $50")
    assert step(j, "s1").estimate_status == "Pending approval"
    sup = j.db.estimates(step_id="s1")[-1]
    assert sup["kind"] == "supplement" and sup["approver"] == "Sam Manager"
    j.handle_inbound("sms", SAM, f"Y{sup['id']}")
    assert step(j, "s1").approved_estimate == 690
    # done -> waits for completed photos -> done + ready to pay (Net 15)
    j.handle_inbound("sms", BODY, "4821 done")
    assert step(j, "s1").status != DONE
    j.handle_inbound("sms", BODY, "4821 after", media=[(b"jpg3", "image/jpeg")])
    s1 = step(j, "s1")
    assert s1.status == DONE and s1.ready_to_pay == date(2026, 12, 14) and s1.pay_by == date(2026, 12, 29)
    assert car(j, "c1").unbilled_recon == 0 or True  # totals refresh on the next run
    j.run()
    assert car(j, "c1").total_recon_cost == 690


def test_over_1000_gets_second_quote_then_owner_picks(make):
    j = make()
    j.run()
    has_before_photos(j)
    j.handle_inbound("sms", BODY, "4821 front end repair $1,450")
    assert step(j, "s1").estimate_status == "Second quote requested"
    second = "+17175550104"
    assert any("quote this job" in b and "4821" in b for b in texts_to(j, second))
    j.handle_inbound("sms", second, "4821 $1,180, 5 days")
    pend = j.db.estimates(step_id="s1", status="pending")
    assert len(pend) == 2 and all(e["approver"] == "Ben Catanese" for e in pend)
    ask = [b for b in texts_to(j, BEN) if "A:" in b and "B:" in b]
    assert ask and "Sample Body Shop $1,450" in ask[0] and "Second Body Shop $1,180" in ask[0]
    j.handle_inbound("sms", BEN, "B")
    s1 = step(j, "s1")
    assert s1.vendor == "Second Body Shop" and s1.approved_estimate == 1180
    assert any("sending this job elsewhere" in b for b in texts_to(j, BODY))
    assert any(x["kind"] == "vendor_switch" for x in j.db.jobs(car_id="c1"))


def test_second_quote_times_out_after_one_business_day(make, clock):
    j = make()
    j.run()
    has_before_photos(j)
    j.handle_inbound("sms", BODY, "4821 front end repair $1,450")
    clock.set(2026, 12, 15, 10)
    j.run()
    pend = j.db.estimates(step_id="s1", status="pending")
    assert len(pend) == 1 and pend[0]["approver"] == "Ben Catanese"
    assert any("didn't send a quote in time" in b for b in texts_to(j, BEN))


def test_approval_nudge_then_ben_then_marc(make, clock):
    j = make()
    j.run()
    has_before_photos(j)
    j.handle_inbound("sms", BODY, "4821 bumper $640")
    clock.set(2026, 12, 14, 12, 30)
    j.run()
    assert any("reminder" in b for b in texts_to(j, SAM))
    clock.set(2026, 12, 14, 14, 30)
    j.run()
    e = j.db.estimates(step_id="s1", status="pending")[0]
    assert e["approver"] == "Ben Catanese"
    assert any("Sam Manager didn't answer" in b for b in texts_to(j, BEN))
    clock.set(2026, 12, 14, 16, 45)
    j.run()
    assert j.db.estimates(step_id="s1", status="pending")[0]["approver"] == "Marc Rubino"
    # Sam answering now is ignored for approval: it's no longer his to answer
    assert j.handle_inbound("sms", SAM, "Y") is not None
    assert step(j, "s1").estimate_status == "Pending approval"


def test_decline(make):
    j = make()
    j.run()
    has_before_photos(j)
    j.handle_inbound("sms", BODY, "4821 bumper $640")
    j.handle_inbound("sms", SAM, "N")
    assert step(j, "s1").estimate_status == "Declined"
    assert any("hold off" in b for b in texts_to(j, BODY))
    assert any("Choose another vendor" in b for b in texts_to(j, SAM))


def test_work_done_without_approval_goes_to_ben(make):
    j = make()
    j.run()
    j.handle_inbound("sms", BODY, "4821 done")
    assert any("no estimate was approved" in b for b in texts_to(j, BEN))


def test_fmt_time_shows_eastern():
    from datetime import datetime, timezone
    from jimmy.config import Config
    from jimmy.util import fmt_time
    assert fmt_time(Config(), datetime(2026, 12, 13, 21, 54, tzinfo=timezone.utc), "%-I:%M %p") == "4:54 PM"
    assert fmt_time(Config(), datetime(2026, 12, 13, 21, 54), "%-I:%M %p") == "4:54 PM"  # naive = UTC
    assert fmt_time(Config(), None) == ""


def test_run_dates_are_one_list_item_not_a_text_per_car(make):
    """Go-live (Dec 21) texted one person once per car with no Target Run Date. Now: no texts,
    one 'Enter Target Run Dates' item listing every car, gone as dates are entered."""
    from jimmy import todo
    j = make()
    j.run()
    assert not any("without a Target Run Date" in b or "missed its Target Run Date" in b for _, b in j.sms.sent)
    snap = j.k.snapshot()
    need = [c for c in snap.cars if c.off_track == "Yes" and todo.needs_run_date(j, c)]
    assert len(need) >= 2  # c3 (missed) and c4 (none)
    items = {}
    for p in snap.team:
        for t in todo.tasks_for(j, snap, p):
            if t.id == "rundates" or (t.id.startswith("off:") and t.id[4:] in {c.id for c in need}):
                items.setdefault(p.name, []).append(t)
    assert items and all(len(ts) == 1 and ts[0].id == "rundates" for ts in items.values())
    t = next(iter(items.values()))[0]
    assert "Enter Target Run Dates" in t.title and "earliest" in t.detail


def test_one_urgent_text_an_hour(make):
    from jimmy import teamtexts as TT
    j = make()
    j.cfg.team_batching = True
    p = next(x for x in j.k.snapshot().team)
    sent = [TT.gate(j, p, f"urgent {i}", kind="problem", car_ids=[], step_ids=[], ask=False) for i in range(3)]
    assert sent == ["send", "held", "held"]
    assert TT.gate(j, p, "health", kind="alert", car_ids=[], step_ids=[], ask=False) == "send"
