"""One card per pile of the same work, and old notices that clear themselves (Marc, Dec 22: bundles.py)."""
from datetime import date, timedelta

from jimmy import bundles as B, todo, transport
from jimmy.models import IN_STOCK, LOC_AUCTION, PENDING
from jimmy.todo import Task


def _insp(n, start=0):
    return [Task(f"insp:c{i}:checkin", "Check-in inspection", f"Car {i}, stock 10{i}", "Stocked.",
                 [("open", "Start check-in inspection")], href="/x") for i in range(start, start + n)]


def _show(monkeypatch, tasks):
    monkeypatch.setattr(todo, "tasks_for", lambda *a: list(tasks))


def test_pile_is_one_card_and_counts_once(make, monkeypatch):
    j = make()
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    ask = Task("ask:1", todo.ASK_GROUP, "Kevin needs you", actions=[("done", "Done")], urgent=True)
    _show(monkeypatch, _insp(86) + [ask])
    assert todo.summary(j, snap, sam) == (2, 1)
    html = todo.render(j, snap, sam, "/t/x")
    assert "2 items" in html and "Check-in inspection: 86 cars" in html and "Show all 86" in html
    assert "<b>#1</b>" in html and "<b>#2</b>" in html and "<b>#3</b>" not in html and "<b>#0</b>" not in html
    assert html.count("Start check-in inspection ›") == 86  # every car still has its own button
    assert "Then:" in html


def test_small_groups_and_personal_items_stay_apart(make, monkeypatch):
    j = make()
    sam = j.k.snapshot().person("Sam Manager")
    asks = [Task(f"ask:{i}", todo.ASK_GROUP, "x needs you", actions=[("done", "Done")]) for i in range(6)]
    appr = [Task(f"appr:{i}", "Approve", "Estimate", actions=[("y", "Approve")]) for i in range(6)]
    assert len(B.wrap(_insp(3) + asks + appr, sam)) == 15
    vendor = next(p for p in j.k.snapshot().vendors)
    assert len(B.wrap(_insp(9), vendor)) == 9  # vendors' pages are unchanged


def test_moves_fold_by_where_they_go(make):
    sam = make().k.snapshot().person("Sam Manager")
    mv = [Task(f"job:{i}", "Moves", f"Car {i}", f"{'Salem lot' if i < 2 else 'Main lot'} to Manheim Auto Auction, by Mon 12/21",
               [("picked_up", "Picked up"), ("delivered", "Delivered")]) for i in range(5)]
    mv.append(Task("job:9", "Moves", "Check: Car 9", "Move not saved", [("picked_up", "Try again"), ("confirm_move", "I'm at the car")]))
    got = B.wrap(mv, sam)
    assert [t.title for t in got] == ["Move 5 cars to Manheim Auto Auction", "Check: Car 9"]
    assert B._where_from(got[0]) == "From Main lot (3), Salem lot (2)."


def _hold(j, who, kind, body="News about a car", **kw):
    j.db.add_message(direction="held", channel="sms", person=who, body=body, status="held", provider_id=kind,
                     car_ids=kw.pop("cars", []), step_ids=[], **kw)


def test_clear_all_updates(make):
    j = make()
    for i in range(5):
        _hold(j, "Sam Manager", "team_ask_answered", f"Update {i}")
    _hold(j, "Dan Driver", "team_ask_answered", "not Sam's")
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    notes = [t.id for t in todo.tasks_for(j, snap, sam) if t.id.startswith("note:")]
    assert len(notes) == 5
    other = next(m["id"] for m in j.db.held() if m["person"] == "Dan Driver")
    html = todo.render(j, snap, sam, "/t/x")
    assert "5 updates to read" in html and "Got it, clear all 5" in html
    out = todo.act(j, sam, "all:note", "seenall", {"ids": ",".join(notes[:4] + [f"note:{other}"])})
    assert out == "Cleared 4."  # only what was on the page, and only their own
    assert sorted(m["person"] for m in j.db.held()) == ["Dan Driver", "Sam Manager"]


def test_old_notices_clear_themselves(make, clock):
    j = make()
    _hold(j, "Sam Manager", "off_track", "2016 Nissan was checked in without a Target Run Date.")
    _hold(j, "Sam Manager", "team_ask_answered", "FYI")
    _hold(j, "Sam Manager", "problem", "Vendor found a cracked block")
    _hold(j, "Sam Manager", "approval", "handled by the approval round")
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    def titles():
        return [t.title for t in todo.tasks_for(j, snap, sam) if t.id.startswith("note:")]
    assert not any("without a Target Run Date" in t for t in titles()) and len(titles()) == 2
    n = len(j.sms.sent)
    assert B.tidy(j, snap) == 1
    clock.dt += timedelta(days=4)
    assert len(titles()) == 1  # the FYI aged out, the problem stays until someone taps Got it
    assert B.tidy(j, snap) == 1 and B.tidy(j, snap) == 0
    assert {m["provider_id"] for m in j.db.held()} == {"problem", "approval"} and len(j.sms.sent) == n


def _finished(j, sale):
    car = next(c for c in j.k.snapshot().cars if c.status == IN_STOCK and c.steps)
    c = next(x for x in j.k.cars if x.id == car.id) if hasattr(j.k, "cars") else car
    c.target_sale = sale
    for s in c.steps:
        s.status = "Done"
        s.completed = date(2026, 12, 15)
    return c.id


def test_finished_car_is_not_off_track_on_sale_day_then_needs_a_date(make, clock):
    j = make()
    cid = _finished(j, date(2026, 12, 18))
    clock.set(2026, 12, 18, 10)  # sale day, the cutoff was last night
    j.run()
    car = j.k.snapshot().car(cid)
    assert not car.open_steps() and car.off_track != "Yes"
    clock.set(2026, 12, 21, 10)
    n = len(j.sms.sent)
    j._friday_target(j.k.snapshot().car(cid), j.k.snapshot())
    car = j.k.snapshot().car(cid)
    assert car.off_track == "Yes" and "sale is over" in car.off_track_reason and todo.needs_run_date(j, car)
    assert len(j.sms.sent) == n and car.friday_slips == 0
    car.status = PENDING
    assert not todo.sale_passed(j, car)  # sold, waiting for payment


def test_drive_to_a_sale_that_is_over_leaves_the_list(make, clock):
    j = make()
    cid = _finished(j, date(2026, 12, 18))
    clock.set(2026, 12, 17, 10)
    transport.plan(j, j.k.snapshot())
    assert [x["kind"] for x in j.db.jobs(car_id=cid)] == ["auction_run"]
    transport.plan(j, j.k.snapshot())
    assert j.db.jobs(car_id=cid)  # still wanted
    clock.set(2026, 12, 19, 10)
    transport.plan(j, j.k.snapshot())
    assert not [x for x in j.db.jobs(car_id=cid) if x["kind"] == "auction_run"]
    assert transport._run_over(j, type("C", (), {"location_type": LOC_AUCTION, "target_sale": None})(), date(2026, 12, 19))
