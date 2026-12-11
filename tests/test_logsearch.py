"""Searching the history log: car page History and the dashboard's History log."""
from datetime import date

from jimmy import logsearch

MON = date(2026, 12, 14)


def test_parse_plain_english():
    q = logsearch.parse("show me Keystone estimates last week", MON)
    assert q.kind == "estimate" and q.words == ["keystone"]
    assert q.start == date(2026, 12, 7) and q.end == date(2026, 12, 13)
    q = logsearch.parse("texts to Joey yesterday", MON)
    assert q.kind == "text" and q.words == ["joey"] and q.start == q.end == date(2026, 12, 13)
    q = logsearch.parse("estimate", MON, kind="text")  # kind picked in the menu wins
    assert q.kind == "text" and q.words == []
    assert logsearch.parse("", MON).empty


def test_matches():
    q = logsearch.parse("keystone 4904", MON)
    assert logsearch.matches(q, MON, "change", "BodyShop at Keystone Collision, stock 4904")
    assert not logsearch.matches(q, MON, "change", "BodyShop at Keystone Collision, stock 4905")
    q = logsearch.parse("moves this week", MON)
    assert logsearch.matches(q, MON, "location", "Moved to Glenside lot")
    assert not logsearch.matches(q, MON, "text", "Moved to Glenside lot")
    assert not logsearch.matches(q, date(2026, 12, 1), "location", "Moved")


def test_category():
    assert logsearch.category("estimate_decision") == "estimate"
    assert logsearch.category("location_change") == "location"
    assert logsearch.category("team_ask_created") == "note"
    assert logsearch.category("dash_signin") == "signin"
    assert logsearch.category("field_change") == "change"


def test_car_page_history_search(make):
    from jimmy import carpage
    j = make()
    snap = j.k.snapshot()
    car = snap.cars[0]
    j.db.log("field_change", car_id=car.id, actor="Ben Catanese", field="target_sale", old="2026-12-11", new="2026-12-18")
    j.db.log("location_change", car_id=car.id, to="Keystone Collision", source="driver")
    base = carpage.path(j.cfg, car)
    full = carpage.render(j, snap, car, base)
    assert "Moved to Keystone Collision" in full and "Ben Catanese" in full
    only = carpage.render(j, snap, car, base, hq="moves")
    assert "Moved to Keystone Collision" in only and "(Ben Catanese)" not in only and "Showing 1 of" in only
    none = carpage.render(j, snap, car, base, hq="zzzz")
    assert "Nothing matches" in none
    assert j.db.events("history_search")


def test_dashboard_history_log_search(make):
    import re
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from jimmy import dashboard
    j = make()
    j.cfg.owner_emails = ["boss@example.com"]
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app)
    c.post("/dashboard/login", data={"email": "boss@example.com"})
    code = re.search(r"is (\d{6})", j.email.sent[-1][2]).group(1)
    c.post("/dashboard/login/verify", data={"email": "boss@example.com", "code": code})
    car = j.k.snapshot().cars[0]
    j.db.log("location_change", car_id=car.id, to="Hatboro Auto Repair", source="driver")
    j.db.log("estimate_decision", car_id=car.id, actor="Joey Parts", decision="approved", amount=640)
    r = c.get("/dashboard/activity", params={"hq": f"estimate {car.stock} today"})
    assert r.status_code == 200 and "estimate decision" in r.text and "Hatboro" not in r.text
    r = c.get("/dashboard/activity", params={"htype": "location", "days": 30})
    assert "Hatboro Auto Repair" in r.text and "estimate decision" not in r.text
    r = c.get("/dashboard/activity", params={"who": "joey parts"})
    assert "estimate decision" in r.text
    assert c.get("/dashboard/activity?show=texts").status_code == 200  # old links still work
    page = c.get("/dashboard" + __import__("jimmy.carpage", fromlist=["x"]).path(j.cfg, car), params={"hq": "hatboro"})
    assert "Showing 1 of" in page.text and "action='/dashboard/car/" in page.text
