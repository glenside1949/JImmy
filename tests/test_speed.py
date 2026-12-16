"""Page speed (Marc, Dec 16: "The platform is slow"): recent Kintone / sheet reads kept for a
few seconds, and one database read per kind of question while a page is drawn (jimmy/speed.py)."""
import time

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event

from jimmy import dashboard, speed
from jimmy.config import Config
from jimmy.kintone import RealKintone
from jimmy.sheets import FakeSheet, ListsCache

from .test_dashboard import sign_in
from .test_sheets import tabs_from_fixture


def _kintone():
    hits = []

    def handler(req: httpx.Request) -> httpx.Response:
        hits.append((req.method, req.url.path))
        if req.method == "GET":
            return httpx.Response(200, json={"records": [{"$id": {"value": "1"}, "status": {"value": "IN STOCK"}}]})
        return httpx.Response(200, json={"id": "9", "revision": "2"})
    cfg = Config()
    cfg.kintone_car_app, cfg.kintone_steps_app = "7", ""
    k = RealKintone(cfg, client=httpx.Client(base_url="https://x.invalid", transport=httpx.MockTransport(handler)))
    return k, hits


def test_off_by_default_every_read_goes_to_kintone():
    k, hits = _kintone()
    k._get_all("7", "q")
    k._get_all("7", "q")
    assert len(hits) == 2  # the hourly run, reports and backup always read fresh


def test_fresh_read_is_reused_and_a_write_throws_it_away():
    k, hits = _kintone()
    k.recent.turn_on(fresh=60, stale=300)
    first = k._get_all("7", "q")
    first[0]["changed"] = True  # one page changing its copy never reaches the next page
    again = k._get_all("7", "q")
    assert len(hits) == 1 and "changed" not in again[0]
    k._put("7", "1", {"x": {"value": "y"}})
    k._get_all("7", "q")
    assert [m for m, _ in hits] == ["GET", "PUT", "GET"]  # Jimmy's own change shows on the next page


def test_stale_read_answers_at_once_and_reads_again_in_the_background():
    k, hits = _kintone()
    k.recent.turn_on(fresh=0.01, stale=300)
    k._get_all("7", "q")
    time.sleep(0.05)
    k._get_all("7", "q")  # old copy right away, new read started
    for _ in range(100):
        if len(hits) == 2:
            break
        time.sleep(0.01)
    assert len(hits) == 2
    k.recent.turn_on(fresh=0.01, stale=0.02)
    time.sleep(0.05)
    k._get_all("7", "q")  # too old: waits for a new read
    assert len(hits) == 3


def test_sheet_read_kept_and_cleared(make):
    j = make()
    calls = []

    class Counting(FakeSheet):
        def fetch(self):
            calls.append(1)
            return super().fetch()
    lc = ListsCache(j.cfg, j.db, Counting(tabs_from_fixture()))
    lc.load()
    lc.load()
    assert len(calls) == 2
    lc.recent.turn_on()
    lc.load()
    lc.load()
    assert len(calls) == 3
    speed.clear_all()  # (the sheet test button)
    lc.load()
    assert len(calls) == 4


def test_memo_only_while_a_page_is_drawn_and_forgets_after_a_write(make):
    j = make()
    n = []
    assert speed.memo("k", lambda: n.append(1) or len(n)) == 1
    assert speed.memo("k", lambda: n.append(1) or len(n)) == 2  # no page: reads every time
    tok = speed._page.set({})
    try:
        assert speed.memo("k", lambda: n.append(1) or len(n)) == 3
        assert speed.memo("k", lambda: n.append(1) or len(n)) == 3
        j.db.put("anything", "1")  # a write: the page reads again
        assert speed.memo("k", lambda: n.append(1) or len(n)) == 4
    finally:
        speed._page.reset(tok)


def test_board_asks_the_database_once_per_kind_not_once_per_car(make):
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.cfg.owner_emails = ["boss@example.com"]
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    sign_in(j, c, "boss@example.com")
    seen = []

    @event.listens_for(j.db.engine, "before_cursor_execute")
    def _count(conn, cur, stmt, *a):  # noqa: ANN001, ANN202
        if "sent_keys" in stmt:
            seen.append(stmt)
    for path in ("/dashboard/board", "/dashboard/home", "/dashboard/people", "/dashboard/auction", "/dashboard/settings"):
        seen.clear()
        assert c.get(path).status_code == 200, path
        assert len(seen) <= 3, (path, len(seen))  # was one per task on every person's list


def test_event_and_message_filters(make):
    j = make()
    j.db.log("dash_view", person="a")
    j.db.log("dash_signin", person="a")
    j.db.log("read_only_changed", person="a")
    j.db.log("run_start")
    got = j.db.events(kinds=["read_only_changed"], kind_prefix="dash_", not_kinds=["dash_view"])
    assert [e["kind"] for e in got] == ["dash_signin", "read_only_changed"]
    assert [e["kind"] for e in j.db.events(last=2)] == ["read_only_changed", "run_start"]
    j.db.add_message(direction="out", channel="sms", person="a", body="x", car_ids=["12", "5"], status="sent")
    j.db.add_message(direction="out", channel="sms", person="a", body="y", car_ids=["123"], status="sent")
    assert [m["body"] for m in j.db.messages(car_id="12")] == ["x"]
    assert [m["body"] for m in j.db.messages(car_id="123")] == ["y"]
