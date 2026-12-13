"""Screenshots of the owner and manager dashboard with fictional sample data:
python -m jimmy.dashboard_mock /tmp/shots   (needs Playwright + Chromium).
--phone: every page at phone size. --mobile: the mobile-first look (sidebar, tab bar, swipe columns, states)."""
from __future__ import annotations

import pathlib
import random
import socket
import sys
import tempfile
import threading
import time
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from . import dashboard, mockup

EMAILS = {"Marc Rubino": "marc@example.com", "Ben Catanese": "ben@example.com", "Rob Florig": "rob@example.com",
          "Joey": "joey@example.com", "Dee Detail": "dee@example.com"}
GOALS = [
    {"goal": "Days from purchase to sale", "target": "12", "warning_level": "16", "alert": "20", "effective_date": "2026-12-01"},
    {"goal": "Recon spend per car", "target": "$950", "warning_level": "$1,100", "alert": "$1,300", "effective_date": "2026-12-01"},
    {"goal": "Cars off track", "target": "0", "warning_level": "3", "alert": "5", "effective_date": "2026-12-01"},
    {"goal": "Second quote on repairs over $1,000", "target": "100%", "warning_level": "", "alert": "any miss", "effective_date": "2026-12-01"},
]


def sample() -> dict:
    keep: dict = {}
    mockup.build(tempfile.mkdtemp(), keep)
    j, k, db = keep["j"], keep["k"], keep["db"]
    for p in k.team:
        p.email = EMAILS.get(p.name, "")
    k.lists = SimpleNamespace(goals=GOALS, locations=getattr(k, "locations", []))
    keep["at"](14, 10, 30)
    today = j.today()
    # history: cars that sold over the last 8 weeks, days to sale coming down from ~27 toward the goal
    from sqlalchemy import insert

    from .mirror import cars_current
    rnd = random.Random(7)
    models = ["2017 Honda Civic", "2018 Ford F-150", "2016 Toyota Camry", "2019 Nissan Rogue", "2015 Jeep Wrangler",
              "2018 Chevrolet Equinox", "2017 Hyundai Elantra", "2019 Subaru Forester"]
    rows = []
    for w in range(8):
        week = today - timedelta(days=today.weekday()) - timedelta(days=7 * (7 - w))
        target = 27 - w * 1.35
        for i in range(rnd.randint(5, 8)):
            sold = week + timedelta(days=4)  # Friday sale
            if sold > today:
                continue
            days = max(8, round(rnd.gauss(target, 3)))
            y, mk, md = rnd.choice(models).split(" ", 2)
            n = 4700 + w * 10 + i
            rows.append({"car_id": f"h{n}", "stock": str(n), "vin": f"HIST{n}", "year": y, "make": mk, "model": md,
                         "status": "SOLD", "purchase_date": sold - timedelta(days=days), "sold_date": sold,
                         "in_open_list": False, "first_seen": datetime.combine(sold - timedelta(days=days), datetime.min.time(), timezone.utc),
                         "last_seen": datetime.combine(sold, datetime.min.time(), timezone.utc)})
    with db.engine.begin() as c:
        c.execute(insert(cars_current), rows)
    # a repair over $1,000 approved with a second quote, and one without
    snap = k.snapshot()
    for cid, amt, second in (("c4904", 1180.0, True), ("c4913", 1240.0, False)):
        s = snap.car(cid).steps[0]
        k.update_step(s.id, {"approved_estimate": amt, "estimate_approved_at": j.now() - timedelta(days=3)})
        first = db.add_estimate(car_id=cid, step_id=s.id, vendor=s.vendor, amount=amt, kind="original", status="approved") \
            if hasattr(db, "add_estimate") else None
        if second and first is not None:
            db.add_estimate(car_id=cid, step_id=s.id, vendor="Route 309 Body Works", amount=amt + 160,
                            kind="second_quote", second_quote_of=first, status="declined")
    _approval_waits(j, db, snap)
    for p in k.team:  # two dashboard sign-ins in the log
        if p.name in ("Ben Catanese", "Joey"):
            db.log("dash_signin", person=p.name, actor=p.name, email=p.email, role=p.role, ip="73.12.40.8",
                   ts=j.now() - timedelta(hours=2 if p.name == "Joey" else 20))
    keep["j"] = j
    return keep


def _approval_waits(j, db, snap) -> None:
    """30 days of approval answers (working hours each one waited) and two
    estimates waiting now, for the owner home's approval speed numbers."""
    from .approvalwait import WAIT_EVENT
    rnd = random.Random(13)
    who = [("Joey", "Manager", 1.1, 14), ("Dee Detail", "Manager", 2.4, 9), ("Ben Catanese", "Owner", 0.9, 8),
           ("Marc Rubino", "Owner", 0.6, 2)]
    for name, tier, avg, n in who:
        for i in range(n):
            h = round(max(0.1, rnd.gauss(avg, avg * 0.5)), 2)
            esc = tier == "Manager" and h >= 4
            db.log(WAIT_EVENT, person=name, ts=j.now() - timedelta(days=rnd.randint(1, 29), hours=rnd.randint(0, 5)),
                   estimate_id=900 + i, tier=tier, amount=rnd.choice([380, 640, 820, 1240, 1650]),
                   outcome="escalated" if esc else "approved", hours=min(h, 4.0) if esc else h, nudged=h >= 2)
    cars = [c for c in snap.cars if c.steps]
    for car, person, shown_hrs, amt in ((cars[1], "Joey", 2.6, 720.0), (cars[2], "Dee Detail", None, 450.0)):
        s = car.steps[0]
        now = j.now()
        db.add_estimate(ts=now - timedelta(hours=3), car_id=car.id, step_id=s.id, vendor=s.vendor, amount=amt,
                        kind="original", status="pending", tier="Manager", approver=person,
                        asked_ts=now - timedelta(hours=shown_hrs or 0.3), ready_ts=now - timedelta(hours=3),
                        shown_ts=now - timedelta(hours=shown_hrs) if shown_hrs else None)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def shoot(out_dir: str, phone_only: bool = False, menu_only: bool = False) -> list[pathlib.Path]:
    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import Response
    from playwright.sync_api import sync_playwright

    keep = sample()
    j = keep["j"]
    app = FastAPI()

    @app.get("/jimmy.jpg")
    def pic() -> Response:
        return Response((pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes(), media_type="image/jpeg")
    dashboard.register(app, j)
    from .shell import install_error_pages
    install_error_pages(app, j.db.log)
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
        except Exception:  # noqa: BLE001  (sandbox: the preinstalled Chromium)
            b = pw.chromium.launch(executable_path="/opt/pw-browsers/chromium")

        def login(ctx, email: str, shots: bool = False):
            pg = ctx.new_page()
            pg.goto(base + "/dashboard")
            pg.fill("input[name=email]", email)
            if shots:
                pg.screenshot(path=str(out / "01-sign-in.png"))
                files.append(out / "01-sign-in.png")
            pg.click("button")
            pg.fill("input[name=code]", code_for(email))
            if shots:
                pg.screenshot(path=str(out / "02-enter-code.png"))
                files.append(out / "02-enter-code.png")
            pg.click("form button")
            pg.wait_for_load_state("networkidle")
            return pg

        def snap(pg, path: str, name: str, full: bool = True, wait: int = 0):
            pg.goto(base + path)
            pg.wait_for_load_state("networkidle")
            if wait:
                pg.wait_for_timeout(wait)
            f = out / f"{name}.png"
            pg.screenshot(path=str(f), full_page=full)
            files.append(f)

        if menu_only:  # mobile-first look (Marc, Dec 13): sidebar, tab bar, swipe columns, cards, skeleton, empty, error
            from . import carpage, todo
            car = j.k.snapshot().car("c4904")
            desk = b.new_context(viewport={"width": 1280, "height": 860}, device_scale_factor=2)
            pg = login(desk, "marc@example.com")
            snap(pg, "/dashboard/home", "desktop-1-owner-home", full=False)
            pg.click(".dnav .dcolt")  # minimized menu: icon rail, kept on reload
            pg.reload()
            pg.wait_for_load_state("networkidle")
            pg.hover(".dnav .g:has(.s[data-tip]) .s")
            pg.wait_for_timeout(200)
            f = out / "desktop-1b-menu-minimized.png"
            pg.screenshot(path=str(f))
            files.append(f)
            pg.click(".dnav .dcolt")
            snap(pg, "/dashboard", "desktop-2-recon-board-columns", full=False)
            pg.evaluate("document.querySelector('.cols-h').scrollIntoView()")
            pg.evaluate("window.scrollBy(0,-70)")
            f = out / "desktop-3-board-columns.png"
            pg.screenshot(path=str(f))
            files.append(f)
            pg.goto(base + "/dashboard/home")
            pg.hover(".dnav .g:not(.on):has(.pg) > a")
            pg.wait_for_timeout(200)
            f = out / "desktop-4-sidebar-popout.png"
            pg.screenshot(path=str(f), clip={"x": 0, "y": 0, "width": 760, "height": 520})
            files.append(f)
            tab = b.new_context(viewport={"width": 900, "height": 900}, device_scale_factor=2)
            pg = login(tab, "marc@example.com")
            snap(pg, "/dashboard/auction", "tablet-1-icon-rail", full=False)
            phone = b.new_context(**pw.devices["iPhone 13"])
            pg = login(phone, "marc@example.com")
            snap(pg, "/dashboard/home", "phone-1-home-tab-bar", full=False)
            pg.goto(base + "/dashboard")
            pg.wait_for_load_state("networkidle")
            pg.evaluate("document.querySelector('.cols-h').scrollIntoView()")
            pg.evaluate("window.scrollBy(0,-56)")
            f = out / "phone-2-board-columns.png"
            pg.screenshot(path=str(f))
            files.append(f)
            pg.evaluate("var c=document.querySelector('.cols');c.scrollTo({left:c.firstElementChild.offsetWidth+10})")
            pg.wait_for_timeout(500)
            f = out / "phone-3-board-swiped.png"
            pg.screenshot(path=str(f))
            files.append(f)
            snap(pg, "/dashboard/auction", "phone-4-table-as-cards", full=False)
            snap(pg, "/dashboard/people", "phone-5-settings-chips", full=False)
            snap(pg, "/dashboard/home#more", "phone-5b-more-sheet", full=False)
            pg.goto(base + "/dashboard")
            pg.wait_for_load_state("networkidle")
            pg.evaluate("document.querySelector('.empty-st').scrollIntoView({block:'center'})")
            f = out / "phone-6-empty-state.png"
            pg.screenshot(path=str(f))
            files.append(f)
            snap(pg, "/dashboard/car/nope/NOPE", "phone-7-error-page", full=False)
            pg.goto(base + "/dashboard/home")
            pg.wait_for_load_state("networkidle")
            pg.evaluate("document.body.style.setProperty('--skel-top',document.querySelector('header')"
                        ".getBoundingClientRect().bottom+'px');document.body.classList.add('loading')")
            f = out / "phone-8-skeleton-loading.png"
            pg.screenshot(path=str(f))
            files.append(f)
            snp = j.k.snapshot()
            for who, name in (("Joey", "phone-9-staff-list"), ("Sample Body Shop", "phone-10-vendor-list")):
                p_ = snp.person(who) or next(v for v in snp.vendors)
                pg.goto(base + "/dashboard/home")
                pg.set_content(todo.render(j, snp, p_, "/t/x").replace("src='/jimmy.jpg'", f"src='{base}/jimmy.jpg'"))
                pg.wait_for_timeout(300)
                f = out / f"{name}.png"
                pg.screenshot(path=str(f))
                files.append(f)
            b.close()
            server.should_exit = True
            return files
        from . import carpage
        if phone_only:  # every dashboard page at phone size, full length
            phone = b.new_context(**pw.devices["iPhone 13"])
            pg = login(phone, "marc@example.com")
            car = j.k.snapshot().car("c4904")
            for path, name in (("/dashboard/home", "home"), ("/dashboard/ask", "ask"), ("/dashboard", "board"),
                               ("/dashboard/search?q=body", "search"), ("/dashboard" + carpage.path(j.cfg, car), "car"),
                               ("/dashboard/map", "map"), ("/dashboard/vendors", "vendors"), ("/dashboard/people", "people"),
                               ("/dashboard/cover", "cover"), ("/dashboard/auction", "auction"), ("/dashboard/asks", "asks"),
                               ("/dashboard/my", "my"), ("/dashboard/activity", "history"), ("/dashboard/owner", "owner")):
                snap(pg, path, f"phone-{name}", wait=1500 if name == "map" else 0)
            b.close()
            server.should_exit = True
            return files
        desk = b.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        pg = login(desk, "marc@example.com", shots=True)
        snap(pg, "/dashboard/home", "03-owner-home")
        snap(pg, "/dashboard", "04-recon-board")
        snap(pg, "/dashboard/search?q=body", "05-find-a-car")
        from . import carpage
        car = j.k.snapshot().car("c4904")
        snap(pg, "/dashboard" + carpage.path(j.cfg, car), "06-car-page")
        snap(pg, "/dashboard/map", "07-map", full=False, wait=2500)
        snap(pg, "/dashboard/vendors", "08-vendors")
        snap(pg, "/dashboard/asks", "09-team-asks")
        snap(pg, "/dashboard/activity?days=7", "10-activity-log", full=False)
        from urllib.parse import quote as _q
        snap(pg, "/dashboard/activity?hq=" + _q("keystone estimates this week"), "15-history-search", full=False)
        snap(pg, "/dashboard/activity?hq=" + _q("texts to Joey") + "&days=30", "16-history-search-texts", full=False)
        snap(pg, "/dashboard" + carpage.path(j.cfg, car) + "?hq=" + _q("texts") + "#history", "17-car-history-search",
             full=False)
        snap(pg, "/dashboard/owner", "11-owner-settings", full=False)
        phone = b.new_context(**pw.devices["iPhone 13"])
        pg = login(phone, "marc@example.com")
        snap(pg, "/dashboard/home", "12-phone-owner-home", full=False)
        snap(pg, "/dashboard", "13-phone-recon-board", full=False)
        mgr = b.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        pg = login(mgr, "joey@example.com")
        snap(pg, "/dashboard", "14-manager-view", full=False)
        b.close()
    server.should_exit = True
    return files


if __name__ == "__main__":
    for f in shoot(sys.argv[1] if len(sys.argv) > 1 else "dashboard-shots", phone_only="--phone" in sys.argv,
                   menu_only="--mobile" in sys.argv):
        print(f)
