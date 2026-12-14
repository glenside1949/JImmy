"""Marc, Dec 14: no approval without the vendor's before photos, and estimate
approvals go to the car's buyer (jimmy/approvals.py)."""
from datetime import date

from jimmy import approvals as A
from jimmy import cover
from tests.conftest import texts_to
from tests.test_core import BEN, BODY, JOEY, SAM, car, has_before_photos, step

MARC = "+17175550202"


def set_buyer(j, name, cid="c1"):
    j.k.update_car(cid, {"buyer": name})


# ---- before photos -------------------------------------------------------------------
def test_estimate_without_photos_is_held_until_they_come(make):
    j = make()
    j.run()
    r = j.handle_inbound("sms", BODY, "4821 bumper $640")
    s1 = step(j, "s1")
    assert s1.estimate_status == "Waiting on before photos" and s1.waiting_on == "Vendor" and s1.estimate == 640
    assert any("BEFORE photos" in x and "can't approve" in x for x in r)
    assert j.db.estimates(step_id="s1")[0]["status"] == "needs_photos"
    assert not any("Y" in b and "4821" in b for b in texts_to(j, SAM))  # nothing to approve yet
    assert A.handle_decision(j, j.k.snapshot(), j.k.snapshot().person("Sam Manager"), "Y") is None
    # photos arrive: straight to the approver
    j.handle_inbound("sms", BODY, "4821 before", media=[(b"jpg1", "image/jpeg"), (b"jpg2", "image/jpeg")])
    s1 = step(j, "s1")
    assert s1.before_photos == 2 and s1.estimate_status == "Pending approval"
    e = j.db.estimates(step_id="s1")[0]
    assert e["status"] == "pending" and e["approver"] == "Sam Manager"
    assert any(f"Y{e['id']}" in b for b in texts_to(j, SAM))
    j.handle_inbound("sms", SAM, "Y")
    assert step(j, "s1").estimate_status == "Approved"


def test_held_estimate_over_1000_gets_its_second_quote_once_photos_are_in(make):
    j = make()
    j.run()
    j.handle_inbound("sms", BODY, "4821 front end repair $1,450")
    assert step(j, "s1").estimate_status == "Waiting on before photos"
    assert not any("quote this job" in b for b in texts_to(j, "+17175550104"))  # nothing to show them yet
    j.handle_inbound("sms", BODY, "4821 before", media=[(b"jpg1", "image/jpeg")])
    assert step(j, "s1").estimate_status == "Second quote requested"
    assert any("quote this job" in b for b in texts_to(j, "+17175550104"))


def test_approve_refused_without_photos_and_vendor_asked(make):
    j = make()
    j.run()
    has_before_photos(j)
    j.handle_inbound("sms", BODY, "4821 bumper $640")
    e = j.db.estimates(step_id="s1", status="pending")[0]
    has_before_photos(j, n=0)  # e.g. an estimate already waiting when this rule went live
    n_body = len(texts_to(j, BODY))
    out = A.handle_decision(j, j.k.snapshot(), j.k.snapshot().person("Sam Manager"), f"Y{e['id']}")
    assert out and "can't approve yet" in out[0] and "before photos" in out[0]
    assert step(j, "s1").estimate_status == "Waiting on before photos"
    assert j.db.estimates(id=e["id"])[0]["status"] == "needs_photos"
    assert any("BEFORE photos" in b for b in texts_to(j, BODY)[n_body:])
    # declining needs no photos, but there's nothing pending now
    j.handle_inbound("sms", BODY, "4821 before", media=[(b"jpg1", "image/jpeg")])
    e2 = j.db.estimates(id=e["id"])[0]
    assert e2["status"] == "pending" and e2["approver"] == "Sam Manager"
    assert any("before photos are in" in b for b in texts_to(j, SAM))


def test_todo_page_approve_button_refused_too(make):
    from jimmy import todo
    j = make()
    j.run()
    has_before_photos(j)
    j.handle_inbound("sms", BODY, "4821 bumper $640")
    e = j.db.estimates(step_id="s1", status="pending")[0]
    has_before_photos(j, n=0)
    snap = j.k.snapshot()
    msg = todo.act(j, snap.person("Sam Manager"), f"appr:{e['id']}", "y", {})
    assert "can't approve yet" in msg
    assert step(j, "s1").estimate_status == "Waiting on before photos"


def test_held_estimate_vendor_nudged_next_business_day_and_kintone_photos_release(make, clock):
    j = make()
    j.run()
    j.handle_inbound("sms", BODY, "4821 bumper $640")
    n = len(texts_to(j, BODY))
    clock.set(2026, 12, 15, 10)
    j.run()
    assert any("BEFORE photos" in b for b in texts_to(j, BODY)[n:])
    has_before_photos(j)  # photos added straight into Kintone
    clock.set(2026, 12, 15, 11)
    j.run()
    assert j.db.estimates(step_id="s1")[0]["status"] == "pending"
    assert step(j, "s1").estimate_status == "Pending approval"


def test_vendor_page_shows_before_photos_task(make):
    from jimmy import todo
    j = make()
    j.run()
    j.handle_inbound("sms", BODY, "4821 bumper $640")
    snap = j.k.snapshot()
    tasks = todo.vendor_tasks(j, snap, snap.person("Sample Body Shop"))
    t = next(t for t in tasks if t.id == "step:s1")
    assert t.group == "Before photos needed" and t.actions[0][0] == "before"


# ---- buyer approves ---------------------------------------------------------------------
def test_buyer_approves_not_step_manager(make):
    j = make()
    j.run()
    set_buyer(j, "Joey")  # Kintone often has a first name only
    has_before_photos(j)
    j.handle_inbound("sms", BODY, "4821 bumper $640")
    e = j.db.estimates(step_id="s1", status="pending")[0]
    assert e["approver"] == "Joey Parts" and e["tier"] == "Manager"
    assert any(f"Y{e['id']}" in b for b in texts_to(j, JOEY))
    assert not any(f"Y{e['id']}" in b for b in texts_to(j, SAM))
    tier = j.db.events("approval_tier")[-1]["data"]
    assert tier["approver_is"] == "buyer" and tier["buyer"] == "Joey"
    j.handle_inbound("sms", JOEY, "Y")
    assert step(j, "s1").estimate_approved_by == "Joey Parts"


def test_buyer_missing_or_unknown_falls_back_to_step_manager(make):
    for buyer in ("", "Kevin"):
        j = make()
        j.run()
        set_buyer(j, buyer)
        has_before_photos(j)
        j.handle_inbound("sms", BODY, "4821 bumper $640")
        assert j.db.estimates(step_id="s1", status="pending")[0]["approver"] == "Sam Manager"


def test_buyer_limit_then_owner(make):
    j = make()
    j.run()
    set_buyer(j, "Joey Parts")
    has_before_photos(j)
    j.k.update_step("s1", {"approved_estimate": None})
    # $1,450 with no other vendor for a second quote: over the buyer's limit -> Ben
    j.cfg.second_quote_over = 99999
    j.handle_inbound("sms", BODY, "4821 front end repair $1,450")
    e = j.db.estimates(step_id="s1", status="pending")[0]
    assert e["tier"] == "Owner" and e["approver"] == "Ben Catanese"
    assert any("over the buyer's $1,000 limit" in b for b in texts_to(j, BEN))


def test_buyer_is_ben_escalates_to_marc(make, clock):
    j = make()
    j.run()
    set_buyer(j, "Ben")
    has_before_photos(j)
    j.handle_inbound("sms", BODY, "4821 bumper $640")
    e = j.db.estimates(step_id="s1", status="pending")[0]
    assert e["approver"] == "Ben Catanese" and e["tier"] == "Manager"
    clock.set(2026, 12, 14, 14, 30)
    j.run()
    assert j.db.estimates(step_id="s1", status="pending")[0]["approver"] == "Marc Rubino"
    assert any("Ben Catanese didn't answer" in b for b in texts_to(j, MARC))


def test_buyer_out_goes_to_their_cover(make):
    j = make()
    j.run()
    set_buyer(j, "Joey")
    snap = j.k.snapshot()
    cover.set_cover(j, snap, snap.person("Ben Catanese"), "Joey Parts", "Sam Manager", date(2026, 12, 14),
                    date(2026, 12, 16), False)
    has_before_photos(j)
    j.handle_inbound("sms", BODY, "4821 bumper $640")
    e = j.db.estimates(step_id="s1", status="pending")[0]
    assert e["approver"] == "Joey Parts"  # still Joey's; Sam answers for him while he's out
    assert any(b.startswith("[For Joey Parts]") and f"Y{e['id']}" in b for b in texts_to(j, SAM))
    j.handle_inbound("sms", SAM, f"Y{e['id']}")
    assert step(j, "s1").estimate_status == "Approved"
