"""Vendor scorecard: spend, turnaround vs target, on time, cars held now,
holding cost, score, trend and the plain recommendation."""
from datetime import date, datetime, timedelta, timezone

from jimmy import assign, scorecard
from jimmy.mirror import steps_current

TODAY = date(2026, 12, 14)


def add_jobs(j, vendor, step_type, n, days, finished_ago, late=False, price=700.0, tag=""):
    """n finished jobs for a vendor, each `days` long, finishing finished_ago days back."""
    rows = []
    for i in range(n):
        done = TODAY - timedelta(days=finished_ago + i)
        drop = done - timedelta(days=days)
        due = done - timedelta(days=1) if late else done + timedelta(days=1)
        rows.append({"step_id": f"h-{vendor[:4]}-{tag}{finished_ago}-{i}", "car_id": f"old{tag}{finished_ago}{i}",
                     "type": step_type, "vendor": vendor, "status": "Done", "drop_off": drop, "completed": done,
                     "original_due": due, "due": due, "approved_estimate": price,
                     "estimate_approved_at": datetime.combine(drop, datetime.min.time(), tzinfo=timezone.utc),
                     "in_open_list": False})
    with j.db.engine.begin() as c:
        c.execute(steps_current.insert(), rows)


def setup(make):
    j = make(lean=True)
    j.run()
    # Second Body Shop: fast and on time (target 6)
    add_jobs(j, "Second Body Shop", "BodyShop", 4, 5, 10, tag="a")
    # Sample Body Shop: slow and late now (target 5), was better before
    add_jobs(j, "Sample Body Shop", "BodyShop", 4, 9, 10, late=True, price=900, tag="b")
    add_jobs(j, "Sample Body Shop", "BodyShop", 3, 5, 100, tag="c")
    # Sample Mechanic: getting faster (target 3)
    add_jobs(j, "Sample Mechanic", "Mechanical", 3, 3, 20, tag="d")
    add_jobs(j, "Sample Mechanic", "Mechanical", 3, 6, 100, late=True, tag="e")
    return j


def test_cards_measure_spend_speed_and_held_cars(make):
    j = setup(make)
    cs = scorecard.cards(j.cfg, j.db, j.k.snapshot(), TODAY, 90)
    slow, fast, mech = cs["Sample Body Shop"], cs["Second Body Shop"], cs["Sample Mechanic"]
    assert slow.group == fast.group == "Body" and mech.group == "Mechanical"
    assert cs["Sample Mobile Detail"].group == "Detail"
    assert slow.spend >= 4 * 900 and fast.spend == 4 * 700
    assert slow.avg_days == 9 and slow.avg_target == 5 and slow.on_time_pct == 0
    assert fast.avg_days == 5 and fast.on_time_pct == 100
    # 4800 has been at Sample Body Shop since 12/1: 13 days, 8 past a 5-day target
    held = {h["car"].stock: h for h in slow.held}
    assert held["4800"]["days"] == 13 and held["4800"]["over"] == 8
    assert slow.cost_over_now == slow.held_over_days * 27
    assert fast.score > slow.score
    assert fast.top_pick and not slow.top_pick
    assert slow.trend == "worsening" and mech.trend == "improving"


def test_recommendations_are_plain(make):
    j = setup(make)
    cs = scorecard.cards(j.cfg, j.db, j.k.snapshot(), TODAY, 90)
    assert cs["Second Body Shop"].advice.startswith("Top pick for body")
    a = cs["Sample Body Shop"].advice
    assert a.startswith("Holding") and "past target" in a and "send fewer body jobs here" in a
    assert "Getting faster" in cs["Sample Mechanic"].advice
    assert "too early" in cs["Sample Mobile Detail"].advice or "No finished" in cs["Sample Mobile Detail"].advice


def test_holding_cost_comes_from_settings(make):
    j = setup(make)
    assert scorecard.day_cost(j.cfg) == 27  # $20 overhead + $7 interest
    j.cfg.daily_overhead_cost = 23
    c = scorecard.cards(j.cfg, j.db, j.k.snapshot(), TODAY, 90)["Sample Body Shop"]
    assert c.cost_over_now == c.held_over_days * 30


def test_page_groups_vendors_by_type(make):
    j = setup(make)
    html = scorecard.render(j, j.k.snapshot(), 30, "/t/x/vendors")
    for t in ("Mechanical", "Body", "Detail", "Top pick", "What to do", "?days=365"):
        assert t in html
    assert html.index(">Mechanical <") < html.index(">Body <") < html.index(">Detail <")


def test_suggestions_use_the_scorecard(make):
    j = setup(make)
    snap = j.k.snapshot()
    _, s = snap.step("s1")
    picks = assign.suggest(j, snap, s)
    assert picks[0]["vendor"] == "Second Body Shop"
    assert "top pick" in picks[0]["why"]
    assert "past target now" in next(p for p in picks if p["vendor"] == "Sample Body Shop")["why"]


def test_vendor_stats_tab_gets_scorecard_columns(make):
    j = setup(make)
    cs = scorecard.cards(j.cfg, j.db, j.k.snapshot(), TODAY)
    cells = scorecard.stats_cells(cs["Sample Body Shop"])
    assert len(cells) == len(scorecard.STATS_COLUMNS)
    assert cells[0] == "Body" and cells[-1].startswith("Holding")
    assert scorecard.stats_cells(None) == [""] * len(scorecard.STATS_COLUMNS)


def test_sheet_vendor_stats_tab_has_score_and_advice(make, clock):
    from tests.test_sheets import sheet_jimmy
    j = sheet_jimmy(make, clock)
    j.run()
    stats = j.sheet.tabs["Vendor Stats"]
    head = stats[0]
    assert head[0] == "Vendor" and head[-1] == "Updated"
    assert "Score" in head and "Recommendation" in head and "Type" in head
    row = next(r for r in stats if r[0] == "Sample Body Shop")
    assert len(row) == len(head) and row[head.index("Type")] == "Body"


def test_page_is_for_managers_owners_and_the_board_link(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/v.db")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    from jimmy import board, todo
    c = TestClient(appmod.app)
    j = appmod.jimmy
    code = lambda n: todo.code(j.cfg, n, j.db)  # noqa: E731
    snap = j.k.snapshot()
    mgr = next(p for p in snap.team if p.role.lower() in ("manager", "owner"))
    staff = next((p for p in snap.team if p.role.lower() in ("staff", "driver")), None)
    assert c.get(f"/t/{code(board.BOARD)}/vendors").status_code == 200
    r = c.get(f"/t/{code(mgr.name)}/vendors?days=30")
    assert r.status_code == 200 and "Vendor scorecard" in r.text
    assert c.get(f"/t/{code('Sample Body Shop')}/vendors").status_code == 404
    if staff:
        assert c.get(f"/t/{code(staff.name)}/vendors").status_code == 404
    assert "/vendors" in c.get(f"/t/{code(board.BOARD)}").text
