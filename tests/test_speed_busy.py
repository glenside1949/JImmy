"""Many people on Jimmy at once (Marc, Dec 22: "very slow today to open each screen"): settings kept in
memory (db.py), only the written car read again (speed.py), and saves off the main thread (offloop.py)."""
import asyncio
import threading
import time

import httpx
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import event

from jimmy import offloop, purchase, readonly
from jimmy.config import Config
from jimmy.kintone import RealKintone
from jimmy.speed import Recent


def _count(j):
    seen = []

    @event.listens_for(j.db.engine, "before_cursor_execute")
    def _c(conn, cur, stmt, *a):  # noqa: ANN001, ANN202
        seen.append(stmt)
    return seen


def test_settings_are_one_read_for_every_request(make):
    j = make()
    j.db.keep_settings(60)
    seen = _count(j)
    readonly.load(j.cfg, j.db)
    assert len(seen) == 1  # was one per setting, about 60
    assert j.db.settings_kept()
    readonly.load(j.cfg, j.db)
    assert len(seen) == 1


def test_a_saved_setting_shows_at_once(make):
    j = make()
    j.db.keep_settings(60)
    readonly.load(j.cfg, j.db)
    assert j.cfg.read_only is False
    j.db.put(readonly.KEY, "1")
    assert readonly.load(j.cfg, j.db) is True and j.cfg.read_only is True
    k = purchase.KEYS[0]
    j.db.put(f"setting:pfield:{k}", "My_Field")
    readonly.load(j.cfg, j.db)
    assert j.cfg.purchase_picks == {k: "My_Field"}
    assert j.db.get("setting:nothing", "x") == "x"


def test_settings_are_always_read_in_the_hourly_run(make):
    j = make()
    seen = _count(j)
    j.db.get("setting:read_only")
    j.db.get("setting:read_only")
    assert len(seen) == 2 and not j.db.settings_kept()


def _cars():
    """A pretend Kintone with three open cars; writes really change it."""
    cars = {str(i): {"$id": {"value": str(i)}, "status": {"value": "IN STOCK"}, "color": {"value": "Blue"}} for i in (1, 2, 3)}
    reads = []

    def handler(req: httpx.Request) -> httpx.Response:
        import json
        import re
        if req.method == "PUT":
            b = json.loads(req.content)
            cars[b["id"]] = {**cars[b["id"]], **b["record"]}
            return httpx.Response(200, json={"revision": "2"})
        q = req.url.params["query"]
        ids = re.findall(r'\$id = "(\d+)"', q)
        reads.append(ids or "all")
        return httpx.Response(200, json={"records": [c for i, c in cars.items() if (not ids or i in ids)
                                                     and c["status"]["value"] in ("IN STOCK", "PENDING")]})
    cfg = Config()
    cfg.kintone_car_app, cfg.kintone_steps_app = "7", ""
    k = RealKintone(cfg, client=httpx.Client(base_url="https://x.invalid", transport=httpx.MockTransport(handler)))
    k.recent.turn_on(fresh=60, stale=300)
    return k, reads


def _open(k):
    return {r["$id"]["value"]: r["color"]["value"] for r in k._get_all("7", k.OPEN_CAR_QUERY)}


def test_after_a_save_only_that_car_is_read_again():
    k, reads = _cars()
    assert _open(k) == {"1": "Blue", "2": "Blue", "3": "Blue"}
    k._put("7", "2", {"color": {"value": "Red"}})
    assert _open(k) == {"1": "Blue", "2": "Red", "3": "Blue"}
    assert reads == ["all", ["2"]]
    _open(k)
    assert len(reads) == 2
    k._put("7", "3", {"status": {"value": "SOLD"}})  # sold: it leaves the open cars
    assert list(_open(k)) == ["1", "2"]


def test_a_car_that_cannot_be_read_alone_means_a_full_read():
    r = Recent("t")
    r.turn_on(60, 300)
    assert r.get("k", lambda: [1]) == [1]
    r.touch("k", "5")

    def broken(old, ids):  # noqa: ANN001, ANN202
        raise RuntimeError("no")
    assert r.get("k", lambda: [2], broken) == [2]
    assert r.get("k", lambda: [3], broken) == [2]


def test_pages_opened_together_share_one_read():
    r = Recent("t")
    r.turn_on(60, 300)
    n = []

    def slow():  # noqa: ANN202
        n.append(1)
        time.sleep(0.1)
        return ["cars"]
    ts = [threading.Thread(target=lambda: r.get("k", slow)) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(n) == 1


def _app(seen):
    app = FastAPI()
    app.router.route_class = offloop.OffLoopRoute

    @app.post("/save/{c}")
    async def save(c: str, req: Request) -> dict:
        form = await req.form()
        seen.append(("in", c))
        time.sleep(0.3)  # Kintone or Claude being slow
        seen.append(("out", c))
        up = form.get("photo")
        return {"c": c, "name": form.get("name"), "size": len(await up.read()) if up else 0,
                "main": threading.current_thread().name}

    @app.post("/json")
    async def js(req: Request) -> dict:
        return await req.json()

    @app.get("/page")
    async def page_() -> dict:
        return {}
    return app


def test_a_slow_save_does_not_hold_up_a_page_and_saves_take_turns():
    seen = []
    app = _app(seen)

    async def go():  # noqa: ANN202
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            saves = [asyncio.create_task(c.post(f"/save/{i}", data={"name": "x"})) for i in range(2)]
            await asyncio.sleep(0.05)
            t = time.perf_counter()
            await c.get("/page")
            took = time.perf_counter() - t
            return took, [(await s).status_code for s in saves]
    took, codes = asyncio.run(go())
    assert took < 0.2 and codes == [200, 200]
    assert [x for x, _ in seen] == ["in", "out", "in", "out"]  # one at a time, as before


def test_forms_photos_and_json_still_arrive():
    c = TestClient(_app([]))
    r = c.post("/save/7", data={"name": "Dee"}, files={"photo": ("a.jpg", b"x" * 2_000_000, "image/jpeg")}).json()
    assert (r["c"], r["name"], r["size"]) == ("7", "Dee", 2_000_000)
    assert c.post("/json", json={"a": 1}).json() == {"a": 1}


def test_signing_in_never_waits_behind_a_save():
    assert offloop.lane("/dashboard/login") == offloop.lane("/dashboard/login/verify") == "signin"
    assert offloop.lane("/twilio/sms") == offloop.lane("/email/inbound") == offloop.lane("/t/{c}/act") == "main"
    assert offloop.lane("/dashboard/ask") == offloop.lane("/t/{c}/help") == ""


def test_the_live_app_uses_all_of_it():
    import jimmy.app as web
    from fastapi.routing import APIRoute
    assert web.jimmy.db.settings_seconds > 0
    posts = [r for r in web.app.routes if isinstance(r, APIRoute) and "POST" in r.methods]
    assert posts and all(isinstance(r, offloop.OffLoopRoute) for r in posts)


def test_sign_in_button_works_once_per_press():
    from jimmy.dashboard import login_page
    for step in ("email", "code"):
        assert "One moment..." in login_page(step, "a@example.com")
