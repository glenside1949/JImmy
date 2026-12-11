"""Team notes on each car and asks between team members (Marc, Dec 11)."""
from datetime import date

from jimmy import board, carpage, teamasks, teamtexts, todo

from .conftest import texts_to

JOEY = "+17175550204"
SAM = "+17175550203"


def test_mentions_match_team_only(make):
    j = make(lean=True)
    snap = j.k.snapshot()
    found, bad = teamasks.mentions(snap, "@Joey can you check, and @Ben Catanese please ok")
    assert [p.name for p in found] == ["Joey Parts", "Ben Catanese"] and not bad
    found, bad = teamasks.mentions(snap, "@SamManager @dan.")
    assert [p.name for p in found] == ["Sam Manager", "Dan Driver"]
    _, bad = teamasks.mentions(snap, "@Sample is this done?")
    assert bad and "vendor" in bad[0]
    _, bad = teamasks.mentions(snap, "@Nobody")
    assert bad and "nobody" in bad[0]
    # no @ = a plain note
    assert teamasks.mentions(snap, "email me at x") == ([], [])


def test_note_with_at_name_goes_to_top_of_their_page_and_answer_comes_back(make, clock):
    j = make(lean=True, team_batching=True)
    j.run()
    snap = j.k.snapshot()
    sam, joey = snap.person("Sam Manager"), snap.person("Joey Parts")
    car = snap.car("c1")
    msg = teamasks.post(j, snap, sam, car, "@Joey is the tint film in stock? Customer wants it kept", "2026-12-16")
    assert "Sent to Joey" in msg and "Wed 12/16" in msg
    # no text flood: the ask waits on Joey's page (and his next list text)
    assert not texts_to(j, JOEY)
    tasks = todo.tasks_for(j, snap, joey)
    assert tasks[0].group == "Someone needs you" and tasks[0].title == "Sam Manager needs you"
    assert "tint film" in tasks[0].detail and car.label in tasks[0].detail
    html = todo.render(j, snap, joey, "/t/joey")
    assert "<b>#1</b> · Someone needs you" in html  # #1 on the page (always above other work)
    # dollar scoring: the ask is about a car, so it shows what waiting costs
    from jimmy import priority
    ranked = priority.rank(j, snap, todo.tasks_for(j, snap, joey), joey)
    ask = ranked[0]
    assert ask.group == "Someone needs you" and ask.rank == 1
    assert ask.score > 0 and ask.why.startswith("Saves $")
    assert "Since 1949!" in html and "/jimmy.jpg" in html
    # car page shows the note and the open ask
    page = carpage.render(j, snap, car, carpage.path(j.cfg, car))
    assert "Team notes (1, 1 open ask)" in page and "tint film" in page and "Asked Joey" in page
    assert "open this car from your Jimmy list" in page  # no viewer: can't post
    # Joey answers from his page
    out = todo.act(j, joey, tasks[0].id, "answer", {"answer": "Yes, 2 rolls on the shelf"})
    assert "Sent to Sam" in out
    assert not [t for t in todo.tasks_for(j, snap, joey) if t.group == "Someone needs you"]
    page = carpage.render(j, j.k.snapshot(), car, carpage.path(j.cfg, car), viewer=sam, me="code")
    assert "2 rolls on the shelf" in page and "Joey: answered" in page and "Add a note" in page
    # Sam sees the answer as an update on his page
    sam_tasks = todo.tasks_for(j, snap, sam)
    upd = [t for t in sam_tasks if t.group == "Updates" and "Joey Parts answered" in t.title]
    assert upd and "2 rolls" in upd[0].title
    kinds = [e["kind"] for e in j.db.events()]
    assert {"comment_posted", "team_ask_created", "team_ask_answered"} <= set(kinds)


def test_ask_from_own_page_without_a_car_and_done_button(make):
    j = make(lean=True, team_batching=True)
    snap = j.k.snapshot()
    marc, ben = snap.person("Marc Rubino"), snap.person("Ben Catanese")
    out = todo.act(j, marc, "newask", "ask", {"to": "Ben Catanese", "body": "Sign the Manheim form",
                                                "due": "2026-12-17"})
    assert "Sent to Ben" in out
    html = todo.render(j, snap, marc, "/t/m")
    assert "Waiting on others (1)" in html and "Sign the Manheim form" in html and "Ask someone" in html
    t = next(t for t in todo.tasks_for(j, snap, ben) if t.group == "Someone needs you")
    assert "Sign the Manheim form" in t.detail and todo._task_car(j, snap, t) is None
    assert "Sent to Marc" in todo.act(j, ben, t.id, "done", {})
    assert teamasks.asks(j, status="done")[0]["answer"] == "Done."
    # a stock number ties it to that car
    out = todo.act(j, marc, "newask", "ask", {"to": "Sam Manager", "body": "Why is this one late?", "stock": "4800"})
    assert "Sent to Sam" in out and teamasks.asks(j, status="open")[0]["car_id"] == "c3"
    assert "No car" in todo.act(j, marc, "newask", "ask", {"to": "Sam Manager", "body": "x", "stock": "9999"})


def test_overdue_ask_gets_one_text_counted_in_the_limit_and_shows_on_board(make, clock):
    j = make(lean=True, team_batching=True)
    j.run()
    snap = j.k.snapshot()
    teamasks.post(j, snap, snap.person("Sam Manager"), snap.car("c1"), "@Joey need the part number", "2026-12-14")
    clock.set(2026, 12, 15, 11)
    j.run()
    sent = [b for b in texts_to(j, JOEY) if "still waiting on you" in b]
    assert len(sent) == 1 and "need the part number" in sent[0] and "Mon 12/14" in sent[0]
    assert teamtexts.count_today(j, "Joey Parts") >= 1
    clock.set(2026, 12, 15, 13)
    j.run()
    assert len([b for b in texts_to(j, JOEY) if "still waiting on you" in b]) == 1  # only once
    html = board.render(j, j.k.snapshot())
    assert "Team asks overdue (1)" in html and "need the part number" in html
    assert todo.tasks_for(j, j.k.snapshot(), snap.person("Joey Parts"))[0].urgent


def test_overdue_over_the_daily_limit_waits_for_the_digest(make, clock):
    j = make(lean=True, team_batching=True)
    snap = j.k.snapshot()
    teamasks.post(j, snap, snap.person("Sam Manager"), None, "@Dan move the Camry", "2026-12-14",
                  )
    clock.set(2026, 12, 15, 11)
    j.db.put(f"texts_today:Dan Driver:{date(2026, 12, 15).isoformat()}", "99")
    from jimmy.teamasks import overdue_texts
    overdue_texts(j, j.k.snapshot())
    assert not [b for b in texts_to(j, "+17175550206") if "still waiting" in b]
    assert [m for m in j.db.held() if m["provider_id"] == "team_ask_overdue"]


def test_vendors_cannot_post_or_be_asked(make):
    j = make(lean=True, team_batching=True)
    snap = j.k.snapshot()
    vendor = snap.person("Sample Body Shop")
    assert "Only Glenside's team" in teamasks.post(j, snap, vendor, snap.car("c1"), "hi @Joey")
    assert "Not posted" in teamasks.post(j, snap, snap.person("Sam Manager"), snap.car("c1"), "@Sample done?")
    html = todo.render(j, snap, vendor, "/t/v")
    assert "Someone needs you" not in html and "Ask someone" not in html
    assert "Not posted" in teamasks.post(j, snap, snap.person("Sam Manager"), snap.car("c1"), "@Joey x", "2026-12-01")


def test_car_page_routes(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/c.db")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    j = appmod.jimmy
    snap = j.k.snapshot()
    car = snap.cars[0]
    path = carpage.path(j.cfg, car)
    sam = todo.code(j.cfg, "Sam Manager", j.db)
    joey = todo.code(j.cfg, "Joey Parts", j.db)
    vend = todo.code(j.cfg, "Sample Body Shop", j.db)
    assert c.post(f"{path}/act", data={"me": vend, "action": "comment", "body": "hi"}).status_code == 403
    r = c.post(f"{path}/act", data={"me": sam, "action": "comment", "body": "@Joey keep the tint", "due": ""},
               follow_redirects=False)
    assert r.status_code == 303 and "#notes" in r.headers["location"]
    a = teamasks.asks(j, status="open")[0]
    assert a["to_person"] == "Joey Parts" and a["due"]  # blank due = next business day
    page = c.get(f"{path}?me={joey}").text
    assert "Your answer to Sam" in page
    c.post(f"{path}/act", data={"me": joey, "action": "answer_ask", "ask": str(a["id"]), "answer": "will do",
                                "done": "0"})
    assert teamasks.asks(j, ids=[a["id"]])[0]["status"] == "done"
    assert "will do" in c.get(path).text


def test_ask_without_car_still_first_and_says_no_car(make):
    from jimmy import priority
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    sam, joey = snap.person("Sam Manager"), snap.person("Joey Parts")
    teamasks.post(j, snap, sam, None, "@Joey can you cover Saturday?", "")
    ranked = priority.rank(j, snap, todo.tasks_for(j, snap, joey), joey)
    assert ranked[0].group == "Someone needs you" and ranked[0].score == 0
    assert ranked[0].why == "Not about a car"


def test_ask_on_late_car_costs_more_than_ask_on_far_car(make):
    from jimmy import priority
    j = make(lean=True)
    j.run()
    snap = j.k.snapshot()
    sam, joey = snap.person("Sam Manager"), snap.person("Joey Parts")
    cars = [c for c in snap.cars if c.target_sale]
    today = j.today()
    teamasks.post(j, snap, sam, cars[0], "@Joey due today?", today.isoformat())
    teamasks.post(j, snap, sam, cars[0], "@Joey no rush", "2027-03-01")
    asks = [t for t in priority.rank(j, snap, todo.tasks_for(j, snap, joey), joey) if t.group == "Someone needs you"]
    assert len(asks) == 2
    assert "due today" in asks[0].detail and asks[0].score >= asks[1].score > 0
