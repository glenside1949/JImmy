"""Automatic prioritization (Marc, Dec 11): rank by what it costs if it waits."""
from datetime import date

from jimmy import board, priority, todo
from jimmy.sheets import Lists, apply_settings
from jimmy.todo import Task


def _setup(j):
    snap = j.k.snapshot()
    small = snap.step("s2")[1]  # car 4821 runs Fri Dec 18: a $30 fix needed today to make it
    small.estimate, small.planned_due = 30, date(2026, 12, 14)
    car6, big = snap.step("s8")  # car 4840: a $1,500 job for NEXT Friday's sale
    car6.target_sale, big.estimate, big.planned_due = date(2026, 12, 25), 1500, date(2026, 12, 22)
    return snap


def test_marcs_example_30_dollar_fix_for_todays_sale_beats_1500_job_for_next_week(make):
    j = make()
    snap = _setup(j)
    small = Task("step:s2", "Detail", "Detail: 4821", actions=[("done", "Done")])
    big = Task("step:s8", "Detail", "Detail: 4840", actions=[("done", "Done")])
    ranked = priority.rank(j, snap, [big, small])
    assert [t.id for t in ranked] == ["step:s2", "step:s8"]
    # $27 a day + 90% chance of a missed sale x 7 days x $27
    assert small.score == round(27 + 0.9 * 7 * 27) and big.score < 60
    assert "Saves $197" in small.why and "needed today" in small.why and "$189" in small.why
    assert "$1,500 job" in big.why and small.rank == 1 and big.rank == 2


def test_quick_tap_beats_long_job_worth_the_same(make):
    j = make()
    snap = _setup(j)
    detail = Task("step:s2", "Detail", "Detail job", actions=[("done", "Done")])  # ~2 hours
    pick = Task("own:s2", "Pick a vendor", "Pick a vendor", actions=[("seen", "Later")])  # ~3 minutes, same car, same deadline
    priority.rank(j, snap, [detail, pick])
    assert pick.rank == 1 and pick.score == detail.score


def test_no_car_or_finished_work_costs_nothing(make):
    j = make()
    snap = _setup(j)
    note = Task("note:1", "Updates", "FYI", actions=[("seen", "Got it")])
    sold = Task("off:c7", "Off track", "sold car")
    photos = Task("step:s1", "Completed photos needed", "photos")
    for t in priority.rank(j, snap, [note, sold, photos]):
        assert t.score == 0 and "Doesn't hold up a car" in t.why


def test_no_run_date_is_still_money(make):
    j = make()
    snap = j.k.snapshot()
    t = priority.rank(j, snap, [Task("step:s5", "Parts", "Order parts")])[0]  # car 4810 has no run date
    assert t.score == round(27 + 0.5 * 7 * 27) and "no Target Run Date" in t.why


def test_cost_per_day_is_a_setting(make):
    j = make()
    assert priority.day_cost(j.cfg) == 27  # $20 overhead + $7 interest, every car
    apply_settings(j.cfg, Lists(settings={"Overhead per car per day": "$23", "Interest per car per day": "$7",
                                          "Days lost when a car misses its sale": "7"}))
    assert j.cfg.daily_overhead_cost == 23.0 and priority.day_cost(j.cfg) == 30
    snap = _setup(j)
    t = priority.rank(j, snap, [Task("step:s2", "Detail", "x")])[0]
    assert t.score == round(30 + 0.9 * 210) and "$210" in t.why


def test_working_days():
    assert priority.bdays(date(2026, 12, 18), date(2026, 12, 21)) == 1  # Fri -> Mon
    assert priority.bdays(date(2026, 12, 14), date(2026, 12, 14)) == 0
    assert priority.bdays(date(2026, 12, 15), date(2026, 12, 14)) == -1


def test_pages_and_board_show_the_order_and_why(make):
    j = make()
    j.run()
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    html = todo.render(j, snap, sam, "/t/x")
    assert "Do these in order, top first" in html and "always #1 at the top" in html and "<b>#1</b>" in html and "class='why" in html and "Saves $" in html
    vend = todo.render(j, snap, snap.person("Sample Body Shop"), "/t/v")
    assert "Saves $" not in vend and "costs us" not in vend  # vendors never see Glenside's dollars
    b = board.render(j, snap)
    assert "Top priorities right now" in b and "If it waits" in b


def test_do_this_next_speaks_each_role(make):
    from jimmy.models import Person
    j = make()
    snap = _setup(j)
    p_drv = Person("d", "Dan Driver", "team", role="Driver")
    mv = Task("job:1", "Moves", "2016 Jeep Cherokee, stock 4906, VIN ..004906", "Glenside lot to Keystone Collision, by Tue 12/15",
              [("picked_up", "Picked up")])
    html = priority.next_html(j, p_drv, [mv])
    assert "Your next drive" in html and "Drive the 2016 Jeep Cherokee, stock 4906: Glenside lot to Keystone" in html
    sam = snap.person("Sam Manager")
    a = Task("step:s2", "Detail", "Detail: 2019 Honda Accord, stock 4821, VIN ..004821", actions=[("done", "Done")])
    b = Task("step:s8", "Detail", "Detail: 2020 Kia, stock 4840, VIN ..004840", actions=[("done", "Done")])
    html = priority.next_html(j, sam, priority.rank(j, snap, [b, a]))
    assert "Next car to detail" in html and "Detail the 2019 Honda Accord, stock 4821" in html and "Saves $197" in html
    assert "Then:" in html and "stock 4840" in html
    v = snap.person("Sample Body Shop")
    job = Task("step:s2", "Jobs", "2019 Honda Accord, stock 4821, VIN ..004821, Detail", actions=[("done", "Done")])
    html = priority.next_html(j, v, priority.rank(j, snap, [job]))
    assert "Start here" in html and "Work on the 2019 Honda Accord, stock 4821" in html and "$" not in html
    assert priority.next_html(j, sam, []) == ""


def test_role_focus_moves_items_up_for_that_person_only(make):
    from jimmy import people
    j = make()
    snap = _setup(j)
    sam, ben = snap.person("Sam Manager"), snap.person("Ben Catanese")
    # same car, same deadline, same effort: by default the approval and the parts item tie on money
    parts = Task("step:s2", "Parts", "Order parts: x", actions=[("ordered", "Ordered")])
    late = Task("own:s2", "Your cars", "Late: x", actions=[("seen", "Got it")])
    people.save(j, sam, ben, "Recon manager", ["parts"], "")
    ranked = priority.rank(j, snap, [late, parts], sam)
    assert ranked[0] is parts and "Your focus: parts" in parts.why and "Your focus" not in late.why
    assert parts.score == late.score  # the dollars shown don't change, only the order
    people.save(j, sam, ben, "Recon manager", ["late_vendors"], "")
    ranked = priority.rank(j, snap, [Task("step:s2", "Parts", "Order parts: x", actions=[("o", "O")]),
                                     Task("own:s2", "Your cars", "Late: x", actions=[("s", "S")])], sam)
    assert ranked[0].group == "Your cars" and "Your focus: late vendors" in ranked[0].why
    ev = j.db.events("profile_edit")
    assert len(ev) == 2 and ev[-1]["actor"] == "Ben Catanese" and ev[-1]["data"]["after"]["focus"] == ["late_vendors"]


def test_role_defaults_and_people_page(make):
    from jimmy import people
    j = make()
    j.run()
    snap = j.k.snapshot()
    assert people.profile(j, snap.person("Joey Parts"))["focus"][0] == "parts"
    assert people.profile(j, snap.person("Dan Driver"))["focus"][0] == "moves"
    assert people.profile(j, snap.person("Dee Detail"))["focus"][0] == "detail"
    view = people.render(j, snap, None, "/t/b")
    assert "get every car to the sale as fast" in view and "Joey Parts" in view and "<form" not in view
    edit = people.render(j, snap, snap.person("Ben Catanese"), "/t/m")
    assert "Edit Joey's focus" in edit and "name=focus value='parts' checked" in edit
    page = todo.render(j, snap, snap.person("Joey Parts"), "/t/x")
    assert "Your role: <b>Parts" in page and "board" in board.render(j, snap) and "people and roles" in board.render(j, snap)


def test_people_endpoints(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/p.db")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    j = appmod.jimmy
    snap = j.k.snapshot()
    staff = next((p for p in snap.team if p.role.lower() not in ("manager", "owner")), None)
    mgr = next(p for p in snap.team if p.role.lower() in ("manager", "owner"))
    mc = todo.code(j.cfg, mgr.name, j.db)
    assert c.get(f"/t/{board.link(j).split('/t/')[1]}/people").status_code == 200
    if staff:
        assert c.get(f"/t/{todo.code(j.cfg, staff.name, j.db)}/people").status_code == 404
    target = snap.team[0].name
    r = c.post(f"/t/{mc}/people", data={"who": target, "title": "Buyer", "focus": ["no_date", "bogus"], "notes": "n"},
               follow_redirects=False)
    assert r.status_code == 303
    from jimmy import people
    pr = people.profile(j, j.k.snapshot().person(target))
    assert pr["title"] == "Buyer" and pr["focus"] == ["no_date"]


def test_page_shows_top_five_rest_behind_one_button(make, monkeypatch):
    j = make()
    j.run()
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    assert j.cfg.page_top_tasks == 10  # Marc: "Ok maybe 10"
    j.cfg.page_top_tasks = 5
    many = [Task(f"note:{i}", "Your cars", f"Task {i}", actions=[("seen", "Got it")]) for i in range(8)]
    many.append(Task("note:99", "Updates", "FYI only"))
    monkeypatch.setattr(todo, "tasks_for", lambda *a: list(many))
    html = todo.render(j, snap, sam, "/t/x")
    top, _, rest = html.partition("<details class=more>")
    assert rest, "rest of the list is behind the button"
    assert "Show 3 more tasks and 1 for your info" in rest
    assert top.count("<b>#") == 5 and "<b>#6</b>" in rest and "FYI only" in rest
    assert "Showing your top 5" in top and "Find a car" in rest
    j.cfg.page_top_tasks = 10  # Settings tab: "Tasks shown at a time"
    assert "<details class=more>" not in todo.render(j, snap, sam, "/t/x")
    few = many[:3]
    monkeypatch.setattr(todo, "tasks_for", lambda *a: list(few))
    j.cfg.page_top_tasks = 5
    assert "<details class=more>" not in todo.render(j, snap, sam, "/t/x")
