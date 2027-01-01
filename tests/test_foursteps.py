"""The four things a vendor does on every job: has the car, estimate, done, invoice (Marc, Dec 31)."""
from datetime import date

from jimmy import approvals, bills, foursteps as F, jobstatus, mirror, notusing as N
from jimmy.models import AT_VENDOR, DONE

M = "Sample Mechanic"


def _text(j, name=M, status="sent", to=None):
    p = j.k.snapshot().person(name)
    j.db.add_message(direction="out", channel="sms", person=name, intended_to=p.mobile, actual_to=p.mobile if to is None else to,
                     body="hi", status=status)


def _job(j, clock):
    """Jimmy has texted the mechanic, then stock 4810 was dropped off Mon 12/14. It's now Wed 12/16."""
    _text(j)
    j.k.update_step("s6", {"status": AT_VENDOR, "drop_off": date(2026, 12, 14)})
    clock.set(2026, 12, 16, 10)


def _four(j, name=M):
    snap = j.k.snapshot()
    return F.collect(j, snap, snap.vendors).get(name)


def _n(t):
    return [(t[k].did, t[k].due) for k in F.THINGS]


def _row(j, name=M):
    return {r.person.name: r for r in N.collect(j, j.k.snapshot(), "vendor")[0]}.get(name)


def test_silent_vendor_missed_the_car_and_the_estimate(make, clock):
    j = make()
    _job(j, clock)
    t = _four(j)
    assert _n(t) == [(0, 1), (0, 1), (0, 0), (0, 0)]
    assert t[F.HERE].missed == [("4810", False)]
    assert _row(j).group == N.NEVER
    html = N.card(j, j.k.snapshot(), "vendor")
    assert "Missing: 4810" in html and "<th>Invoice</th>" in html
    assert "<th>Invoice</th>" not in N.card(j, j.k.snapshot(), "team")


def test_not_due_until_a_working_day_has_passed(make, clock):
    j = make()
    _job(j, clock)
    clock.set(2026, 12, 15, 16)
    assert _four(j) is None


def test_nothing_counts_from_before_jimmy_reached_them(make, clock):
    j = make()
    assert _four(j) is None
    _text(j, status="held (read-only)", to="")
    _text(j, to="+17175559999")  # test mode: went to Marc
    assert _four(j) is None
    _text(j)  # s3 was dropped off and finished before this
    clock.set(2026, 12, 16, 10)
    assert _four(j) is None


def test_go_live_later_than_the_first_message_wins(make, clock):
    j = make()
    _job(j, clock)
    j.db.log("read_only_changed", person="Marc", actor="Marc", read_only=False)
    assert _four(j) is None


def test_car_here_by_vendor_counts_by_our_team_does_not(make, clock):
    j = make()
    _job(j, clock)
    snap = j.k.snapshot()
    car, s = snap.step("s6")
    j._write_step(car, s, {"last_contact": j.now()}, "Dee Detail", "someone here")
    assert _n(_four(j))[0] == (0, 1)
    jobstatus.set_status(j, snap, snap.person(M), car, s, jobstatus.CAR_HERE)
    assert _n(_four(j))[:2] == [(1, 1), (0, 1)]
    r = _row(j)
    assert r.group == N.SKIP  # uses Jimmy, but still no estimate
    assert "Skipping steps: 1" in N.card(j, snap, "vendor")


def test_vendor_estimate_covers_both_and_a_forwarded_one_neither(make, clock):
    j = make()
    _job(j, clock)
    snap = j.k.snapshot()
    with j.db.engine.begin() as c:
        c.execute(bills.bill_docs.insert().values(ts=j.now(), sender="Dee Detail", sender_kind="team", storage_key="bills/x.pdf", status="filed"))
    car, s = snap.step("s6")
    approvals.receive(j, snap, snap.person(M), car, s, 300.0, "brakes", "bills/x.pdf")
    t = _four(j)
    assert _n(t)[:2] == [(0, 1), (0, 1)] and t[F.ESTIMATE].missed == [("4810", True)]
    assert "4810 (our team)" in N.card(j, j.k.snapshot(), "vendor")
    snap = j.k.snapshot()
    car, s = snap.step("s6")
    approvals.receive(j, snap, snap.person(M), car, s, 310.0, "brakes")
    assert _n(_four(j))[:2] == [(1, 1), (1, 1)]


def _invoice(j, kind, status="filed", car="c4", suggest=None):
    with j.db.engine.begin() as c:
        d = c.execute(bills.bill_docs.insert().values(ts=j.now(), sender=M, sender_kind=kind, storage_key=f"bills/{kind}", status=status)).inserted_primary_key[0]
        c.execute(bills.bill_lines.insert().values(ts=j.now(), doc_id=d, n=1, car_id=car, vendor_key=bills.vendor_key(M), doc_type="invoice",
                                                   status=status, suggest=suggest))


def test_done_and_invoice(make, clock):
    j = make()
    _job(j, clock)
    snap = j.k.snapshot()
    car, s = snap.step("s6")
    j._write_step(car, s, {"status": DONE, "completed": date(2026, 12, 16)}, "Dee Detail", "marked done here")
    assert _n(_four(j))[2:] == [(0, 1), (0, 0)]  # the invoice isn't due yet
    clock.set(2026, 12, 21, 10)
    assert _n(_four(j))[2:] == [(0, 1), (0, 1)]
    _invoice(j, "team")
    assert _four(j)[F.INVOICE].missed == [("4810", True)]
    _invoice(j, "vendor", "review", None, ["c4"])  # they sent it; a person still has to match it
    assert _n(_four(j))[3] == (1, 1)
    j._write_step(car, s, {"done_reported": date(2026, 12, 16)}, M, "done reported (page)")
    assert _n(_four(j))[2] == (1, 1)


def test_sold_and_gone_cars_still_count(make, clock):
    j = make()
    _job(j, clock)
    snap = j.k.snapshot()
    car, s = snap.step("s6")
    j._write_step(car, s, {"status": DONE, "completed": date(2026, 12, 16)}, "Dee Detail", "done")
    mirror.sync(j.db, j.k.snapshot(), j.now())
    snap = j.k.snapshot()
    snap.cars = [c for c in snap.cars if c.id != "c4"]
    t = F.collect(j, snap, snap.vendors)[M]
    assert t[F.FINISHED].missed == [("4810", False)]
    # a step taken off a car we still have isn't a job any more
    snap = j.k.snapshot()
    snap.car("c4").steps = [x for x in snap.car("c4").steps if x.id != "s6"]
    assert M not in F.collect(j, snap, snap.vendors)


def test_on_site_vendor_is_not_asked_if_the_car_is_here(make, clock):
    j = make()
    _text(j, "Sample Mobile Detail")
    j.k.update_step("s8", {"status": AT_VENDOR, "drop_off": date(2026, 12, 14)})
    clock.set(2026, 12, 16, 10)
    assert _four(j, "Sample Mobile Detail") is None or _four(j, "Sample Mobile Detail")[F.HERE].due == 0


def test_last_text_failed_is_not_ignoring_jimmy(make, clock):
    j = make()
    _job(j, clock)
    _text(j, status="failed")
    r = _row(j)
    assert r.group == N.CANT and r.why == "The last text to them didn't go through"
