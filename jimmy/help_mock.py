"""Screenshots of Help with fictional sample data (sample answers, no API key):
python -m jimmy.help_mock /tmp/shots   (needs Playwright + Chromium)."""
from __future__ import annotations

import os
import pathlib
import re
import sys
import threading
import time

from . import dashboard, todo
from . import help as H
from .ask_mock import phone_html
from .dashboard_mock import _free_port, sample


def setup() -> dict:
    os.environ["JIMMY_ASK_FAKE"] = "1"
    keep = sample()
    j = keep["j"]
    j.ask_sync = True
    snap = j.k.snapshot()
    dee = snap.person("Dee Detail")
    for q in ("Where do I upload a bill or invoice?", "What does \"off track\" mean?"):
        H.ask(j, dee, q, "web")
    j.handle_inbound("sms", "+17175550206", "Help how do I find a car?")
    j.handle_inbound("sms", "+17175550206", "help what do I do if I'm out sick tomorrow")
    return keep


def shoot(out_dir: str) -> list[pathlib.Path]:
    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse, Response
    from playwright.sync_api import sync_playwright

    keep = setup()
    j = keep["j"]
    convo: list[tuple[str, str]] = []
    for m in sorted(j.db.messages(), key=lambda m: m["id"]):
        if m["channel"] != "sms":
            continue
        body = re.sub(r"^\[TEST to [^\]]+\] ", "", m.get("body") or "")
        if m["direction"] == "in" and (m.get("from_addr") or "") == "+17175550206":
            convo.append(("me", body))
        elif m["direction"] == "out" and (m.get("intended_to") or "") == "+17175550206" and "Jimmy:" in body:
            convo.append(("them", body))
    app = FastAPI()

    @app.get("/jimmy.jpg")
    def pic() -> Response:
        return Response((pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes(), media_type="image/jpeg")

    @app.get("/phone", response_class=HTMLResponse)
    def phone() -> str:
        return phone_html(j, convo, "Text message · (717) 899-9707")

    @app.get("/t/{c}", response_class=HTMLResponse)
    def my_page(c: str) -> str:
        snap = j.k.snapshot()
        return todo.render(j, snap, snap.person("Dan Driver"), f"/t/{c}")
    dashboard.register(app, j)
    H.register_staff(app, j)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    j.cfg.public_base_url = base
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files: list[pathlib.Path] = []
    dan = todo.code(j.cfg, "Dan Driver", j.db)

    def code_for(email: str) -> str:
        return re.search(r"is (\d{6})", [b for t, _, b in j.out.email.sent if t == email][-1]).group(1)

    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception:  # noqa: BLE001
            b = pw.chromium.launch(executable_path="/opt/pw-browsers/chromium")

        def login(ctx, email: str):
            pg = ctx.new_page()
            pg.goto(base + "/dashboard/login")
            pg.fill("input[name=email]", email)
            pg.click("button")
            pg.fill("input[name=code]", code_for(email))
            pg.click("form button")
            pg.wait_for_load_state("networkidle")
            return pg

        def shot(pg, name: str, full: bool = True):
            pg.wait_for_load_state("networkidle")
            f = out / f"{name}.png"
            pg.screenshot(path=str(f), full_page=full)
            files.append(f)

        desk = b.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        pg = login(desk, "dee@example.com")  # a manager without Prompt Permission
        pg.goto(base + "/dashboard/help")
        shot(pg, "01-dashboard-help-manager")
        pg.fill("textarea[name=q]", "How do I approve an estimate?")
        pg.click("form.helpf button[type=submit]")
        shot(pg, "02-dashboard-answer")
        phone = b.new_context(**pw.devices["iPhone 13"])
        pg2 = login(phone, "joey@example.com")
        pg2.goto(base + "/dashboard/help")
        shot(pg2, "03-phone-dashboard-help", full=False)
        staff = phone.new_page()
        staff.goto(f"{base}/t/{dan}")
        staff.click("#help summary")
        staff.locator("#help").scroll_into_view_if_needed()
        staff.evaluate("window.scrollBy(0, 220)")
        shot(staff, "04-staff-list-help-box", full=False)
        staff.fill("#help textarea[name=q]", "How do I ask a teammate for something?")
        staff.click("#help button[type=submit]")
        shot(staff, "05-staff-answer", full=False)
        staff.goto(base + "/phone")
        shot(staff, "06-help-by-text", full=False)
        b.close()
    server.should_exit = True
    return files


if __name__ == "__main__":
    for f in shoot(sys.argv[1] if len(sys.argv) > 1 else "help-shots"):
        print(f)
