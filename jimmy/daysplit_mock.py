"""Screenshots of "Where the days go" with fictional sample data:
python -m jimmy.daysplit_mock /tmp/shots   (needs Playwright + Chromium)."""
from __future__ import annotations

import pathlib
import random
import sys
import threading
import time
from datetime import date, datetime, timedelta, timezone

from . import carpage, dashboard
from .dashboard_mock import _free_port, sample

BODY, MECH, DET = "Keystone Body & Paint", "Manheim Mechanical", "Dee Detail"


def _ts(d: date, h: int = 15) -> datetime:
    return datetime(d.year, d.month, d.day, h, tzinfo=timezone.utc)


def history(keep: dict) -> None:
    """Steps, estimates and moves for the sold sample cars, so each one's days split up.
    Cars sold more than 6 weeks ago get no step rows: they show as thin history."""
    from sqlalchemy import insert, select

    from .mirror import cars_current, steps_current
    j, db = keep["j"], keep["db"]
    today = j.today()
    db.log("run_start", ts=_ts(today - timedelta(days=60)))  # Jimmy's records begin
    rnd = random.Random(11)
    with db.engine.connect() as c:
        cars = [dict(r._mapping) for r in c.execute(select(cars_current).where(cars_current.c.status == "SOLD"))]
    steps = []
    for car in cars:
        b, s = car["purchase_date"], car["sold_date"]
        if (today - s).days > 42 or b < today - timedelta(days=58):
            continue
        cid, d, n = car["car_id"], b + timedelta(days=rnd.randint(1, 3)), 0

        def step(kind: str, vendor: str, days: int, est: bool = True) -> None:
            nonlocal d, n
            if d >= s - timedelta(days=days + 2):  # no room before the sale: skip it
                return
            sid = f"{cid}_{n}"
            if est:  # quote takes a day, then waits on a manager
                db.log("estimate_requested", car_id=cid, step_id=sid, ts=_ts(d, 13))
                got = d + timedelta(days=rnd.choice([0, 1, 1, 2]))
                wait = rnd.choice([0, 1, 1, 2, 2, 3, 4])
                db.add_estimate(car_id=cid, step_id=sid, vendor=vendor, amount=rnd.randrange(300, 1100, 10),
                                kind="original", status="approved", ts=_ts(got), asked_ts=_ts(got),
                                decided_ts=_ts(got + timedelta(days=wait)))
                d = got + timedelta(days=wait)
            steps.append({"step_id": sid, "car_id": cid, "type": kind, "vendor": vendor, "owner": "Joey", "drop_off": d,
                          "completed": d + timedelta(days=days), "status": "Done", "order": n, "first_seen": _ts(d)})
            d += timedelta(days=days)
            if vendor != DET:  # wait for a driver to bring it back
                back = d + timedelta(days=rnd.choice([0, 1, 1, 2, 3]))
                db.add_job(car_id=cid, step_id=sid, kind="vendor_pickup", from_loc=vendor, to_loc="Glenside lot",
                           ts=_ts(d, 14), status="delivered", picked_up_ts=_ts(back, 9), delivered_ts=_ts(back, 10))
                d = back
            n += 1

        if rnd.random() < 0.35:  # parts first
            sid = f"{cid}_{n}"
            steps.append({"step_id": sid, "car_id": cid, "type": "Parts", "vendor": "", "owner": "Joey",
                          "drop_off": None, "completed": d + timedelta(days=rnd.randint(2, 5)), "status": "Done", "order": n,
                          "first_seen": _ts(d)})
            n += 1
        step("BodyShop", BODY, rnd.randint(5, 10)) if rnd.random() < 0.7 else None
        step("Mechanical", MECH, rnd.randint(2, 6)) if rnd.random() < 0.6 else None
        step("Detail", DET, rnd.choice([1, 1, 2]), est=False)
    with db.engine.begin() as c:
        c.execute(insert(steps_current), [{**r, "in_open_list": False} for r in steps])
    # a car in stock now: waited on approval, now at the body shop
    car = j.k.snapshot().car("c4904")
    s = car.steps[0]
    db.log("estimate_requested", car_id=car.id, step_id=s.id, ts=_ts(car.purchase_date + timedelta(days=1)))
    db.add_estimate(car_id=car.id, step_id=s.id, vendor=s.vendor, amount=940, kind="original", status="approved",
                    ts=_ts(car.purchase_date + timedelta(days=1)), asked_ts=_ts(car.purchase_date + timedelta(days=1)),
                    decided_ts=_ts(car.purchase_date + timedelta(days=3)))


def shoot(out_dir: str) -> list[pathlib.Path]:
    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import Response
    from playwright.sync_api import sync_playwright

    keep = sample()
    history(keep)
    j = keep["j"]
    app = FastAPI()

    @app.get("/jimmy.jpg")
    def pic() -> Response:
        return Response((pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes(), media_type="image/jpeg")
    dashboard.register(app, j)
    port = _free_port()
    j.cfg.public_base_url = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = []

    def code_for(email: str) -> str:
        import re
        return re.search(r"is (\d{6})", [b for t, _, b in j.out.email.sent if t == email][-1]).group(1)

    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception:  # noqa: BLE001
            b = pw.chromium.launch(executable_path="/opt/pw-browsers/chromium")

        def login(ctx):
            pg = ctx.new_page()
            pg.goto(base + "/dashboard")
            pg.fill("input[name=email]", "marc@example.com")
            pg.click("button")
            pg.fill("input[name=code]", code_for("marc@example.com"))
            pg.click("form button")
            pg.wait_for_load_state("networkidle")
            return pg

        def snap(pg, path: str, name: str, full: bool = True, before=None):
            pg.goto(base + path)
            pg.wait_for_load_state("networkidle")
            if before:
                before(pg)
            f = out / f"{name}.png"
            pg.screenshot(path=str(f), full_page=full)
            files.append(f)

        car = j.k.snapshot().car("c4904")
        cp = "/dashboard" + carpage.path(j.cfg, car)
        desk = b.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        pg = login(desk)
        snap(pg, "/dashboard/days", "01-where-the-days-go")
        snap(pg, "/dashboard/days?days=90", "02-last-90-days-thin-history")

        def open_days(p):
            p.click("text=Day by day")
            p.locator("h2:has-text('Where the days went')").scroll_into_view_if_needed()

        def card(p):
            open_days(p)
            el = p.locator("h2:has-text('Where the days went')")
            box = el.bounding_box()
            p.screenshot(path=str(out / "03-car-page-days.png"),
                         clip={"x": 0, "y": box["y"] - 10, "width": 1280, "height": 720})
            files.append(out / "03-car-page-days.png")
        pg.goto(base + cp)
        pg.wait_for_load_state("networkidle")
        card(pg)
        phone = b.new_context(**pw.devices["iPhone 13"])
        pg = login(phone)
        snap(pg, "/dashboard/days", "04-phone-where-the-days-go")
        b.close()
    server.should_exit = True
    return files


if __name__ == "__main__":
    for f in shoot(sys.argv[1] if len(sys.argv) > 1 else "days-shots"):
        print(f)
