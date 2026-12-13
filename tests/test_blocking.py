"""Someone is waiting on you (Marc, Dec 13): blockers move to the top of to-do pages."""
from jimmy import priority, todo
from jimmy.todo import Task


def _ranked(j, snap, name):
    p = snap.person(name)
    return p, priority.rank(j, snap, todo.tasks_for(j, snap, p), p)


def test_parts_say_who_needs_them(make):
    j = make()
    snap = j.k.snapshot()
    _, ts = _ranked(j, snap, "Joey Parts")
    parts = next(t for t in ts if t.group == "Parts")
    assert parts.waiting == "Sample Mechanic needs these parts for the Mechanical"


def test_ask_first_then_blockers_by_dollars_then_the_rest(make):
    j = make()
    snap = j.k.snapshot()
    p = snap.person("Sam Manager")
    late = Task("own:s4", "Your cars", "Late: 4800", actions=[("seen", "Got it")])  # $122, nobody waiting
    body = Task("step:s1", "Parts", "4821 body", actions=[("done", "Done")])  # $74, Dee is next on this car
    parts = Task("step:s5", "Jobs", "4810 parts", actions=[("done", "Done")])  # $122, the mechanic needs them
    ask = Task("ask:999", "Someone needs you", "Ben needs you", actions=[("done", "Done")])
    ranked = priority.rank(j, snap, [late, body, parts, ask], p)
    assert [t.id for t in ranked] == ["ask:999", "step:s5", "step:s1", "own:s4"]
    # body is quicker (more $ per hour) but the parts hold up more dollars, so they come first
    assert body.waiting.startswith("Dee Detail is waiting on this") and not late.waiting


def test_board_still_ranks_on_dollars_per_hour(make):
    j = make()
    snap = j.k.snapshot()
    rows = priority.everyone(j, snap)
    keys = [t._board_key for _, t in rows]
    assert keys == sorted(keys)


def test_nobody_waits_on_themselves(make):
    j = make(departments={"Parts": "Joey Parts", "Detail": "Dee Detail", "Mechanical": "Joey Parts"})
    snap = j.k.snapshot()
    snap.step("s6")[1].vendor = ""  # Joey does the mechanical himself
    _, ts = _ranked(j, snap, "Joey Parts")
    assert not next(t for t in ts if t.group == "Parts").waiting


def test_vendor_page_puts_blocker_first_without_other_names(make):
    j = make()
    snap = j.k.snapshot()
    p, ts = _ranked(j, snap, "Sample Body Shop")
    first = ts[0]
    assert "4821" in first.title and first.score < ts[1].score  # fewer dollars but someone is waiting
    assert first.waiting_vendor == "Glenside's next step on this car (Detail) is waiting on you"
    html = todo.render(j, snap, p, "/t/x")
    assert "is waiting on you" in html and "Dee Detail" not in html and "card waits" in html


def test_driver_move_to_a_vendor(make):
    j = make()
    snap = j.k.snapshot()
    j.db.add_job(car_id="c4", kind="to_vendor", step_id="s6", from_loc="Glenside lot", to_loc="Sample Mechanic",
                 due=j.today().isoformat())
    snap = j.k.snapshot()
    t = Task(f"job:{j.db.jobs()[0]['id']}", "Moves", "4810", actions=[("delivered", "Delivered")])
    priority.rank(j, snap, [t], snap.person("Dan Driver"))
    assert t.waiting == "Sample Mechanic is waiting for this car"


def test_team_page_shows_the_line(make):
    j = make()
    snap = j.k.snapshot()
    p = snap.person("Joey Parts")
    html = todo.render(j, snap, p, "/t/x")
    assert "Sample Mechanic needs these parts" in html and "someone waiting on it</b>" in html
