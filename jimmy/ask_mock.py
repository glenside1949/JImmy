"""Screenshots of Ask Jimmy with fictional sample data (sample answers, no API key):
python -m jimmy.ask_mock /tmp/shots   (needs Playwright + Chromium)."""
from __future__ import annotations

import os
import pathlib
import re
import sys
import threading
import time
from datetime import timedelta
from html import escape

from sqlalchemy import update

from . import askjimmy as A
from . import dashboard
from .dashboard_mock import _free_port, sample


def setup() -> dict:
    os.environ["JIMMY_ASK_FAKE"] = "1"
    keep = sample()
    j = keep["j"]
    j.ask_sync = True
    snap = j.k.snapshot()
    marc, ben, joey = snap.person("Marc Rubino"), snap.person("Ben Catanese"), snap.person("Joey")
    A.set_permission(j, joey, ben, True)  # an owner gives Joey Prompt Permission
    A.set_cap(j, marc, "100")
    # scheduled reports with a few past runs
    reps = []
    for t, who, extra in ((A.TEMPLATES[3], marc, {"email": True, "text": True, "recipients": ["Ben Catanese", "Rob Florig"]}),
                          (A.TEMPLATES[0], marc, {"email": True, "text": True, "recipients": ["Joey"]}),
                          (A.TEMPLATES[2], joey, {"email": True, "text": False})):
        rid, _ = A.save_report(j, snap, who, {**{k: t[k] for k in ("title", "prompt", "cadence", "weekday", "at")}, **extra})
        reps.append(rid)
        first = A.report(j, rid)["next_run"]
        for back in (21, 14, 7):
            ans = A.ask(j, who, t["prompt"], "schedule", rid)
            with j.db.engine.begin() as c:
                c.execute(update(A.ask_runs).where(A.ask_runs.c.id == ans.run_id).values(
                    ts=first - timedelta(days=back), done_ts=first - timedelta(days=back, seconds=-40)))
    # questions asked on the dashboard and by text
    for q in ("Which cars are the oldest in stock right now?", "How are the vendors doing this month?"):
        A.ask(j, marc, q, "web")
    j.cfg.public_base_url = "https://jimmy.glensideauto.com"
    j.handle_inbound("sms", "+17175550202", "Ask which cars could miss Friday?")
    j.handle_inbound("sms", "+17175550202", "Send me the vendor slowdowns every Monday 8am")
    j.handle_inbound("sms", "+17175550206", "Ask how many cars are off track")  # Dan: no permission
    keep["reports"] = reps
    return keep


def phone_html(j, lines: list[tuple[str, str]], title: str) -> str:
    css = ("body{margin:0;background:#e9e9ee;font-family:-apple-system,system-ui,sans-serif}"
           ".top{background:#f7f7f7;border-bottom:1px solid #ddd;padding:14px;text-align:center;font-weight:600}"
           ".top small{display:block;color:#888;font-weight:400;font-size:12px}.c{padding:12px;display:flex;flex-direction:column;gap:8px}"
           ".b{max-width:78%;padding:9px 13px;border-radius:18px;font-size:15px;line-height:1.35;white-space:pre-wrap;word-break:break-word}"
           ".me{align-self:flex-end;background:#0b84ff;color:#fff}.them{align-self:flex-start;background:#fff;color:#111}"
           ".them a{color:#0b5cd5}")
    def link(t: str) -> str:
        return re.sub(r"(https?://[^ <]+)", lambda m: f"<a>{m.group(1)}</a>", escape(t))
    bubbles = "".join(f"<div class='b {who}'>{link(t)}</div>" for who, t in lines)
    return (f"<!doctype html><html><head><meta name=viewport content='width=device-width'><style>{css}</style></head>"
            f"<body><div class=top>Jimmy<small>{escape(title)}</small></div><div class=c>{bubbles}</div></body></html>")


def shoot(out_dir: str) -> list[pathlib.Path]:
    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse, Response
    from playwright.sync_api import sync_playwright

    keep = setup()
    j = keep["j"]
    # the text conversations, as they'd look on Marc's and Dan's phones
    convo: dict[str, list[tuple[str, str]]] = {"marc": [], "dan": []}
    for m in sorted(j.db.messages(), key=lambda m: m["id"]):
        if m["channel"] != "sms":
            continue
        frm = (m.get("from_addr") or "")
        to = m.get("intended_to") or ""
        body = re.sub(r"^\[TEST to [^\]]+\] ", "", m.get("body") or "")
        for key, ph in (("marc", "+17175550202"), ("dan", "+17175550206")):
            if m["direction"] == "in" and frm == ph:
                convo[key].append(("me", body))
            elif m["direction"] == "out" and to == ph and "Jimmy:" in body:
                convo[key].append(("them", body))
    app = FastAPI()

    @app.get("/jimmy.jpg")
    def pic() -> Response:
        return Response((pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes(), media_type="image/jpeg")

    @app.get("/phone/{who}", response_class=HTMLResponse)
    def phone(who: str) -> str:
        return phone_html(j, convo.get(who, []), "Text message · (717) 899-9707")
    dashboard.register(app, j)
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

        def snap(pg, path: str, name: str, full: bool = True):
            pg.goto(base + path)
            pg.wait_for_load_state("networkidle")
            f = out / f"{name}.png"
            pg.screenshot(path=str(f), full_page=full)
            files.append(f)

        desk = b.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        pg = login(desk, "marc@example.com")
        snap(pg, "/dashboard/ask", "01-ask-jimmy-home")
        # ask the Friday question live
        pg.goto(base + "/dashboard/ask")
        pg.fill("textarea[name=prompt]", "Which cars could miss Friday's sale, and what do we do today to save them?")
        f = out / "02-typing-a-question.png"
        pg.screenshot(path=str(f), clip={"x": 0, "y": 0, "width": 1280, "height": 420})
        files.append(f)
        pg.click("form.askf button[type=submit]")
        pg.wait_for_load_state("networkidle")
        f = out / "03-answer.png"
        pg.screenshot(path=str(f), full_page=True)
        files.append(f)
        partners = next(r for r in A.runs(j, "Marc Rubino", limit=100) if "partners" in (r["prompt"] or ""))
        snap(pg, f"/dashboard/ask/run/{partners['id']}", "04-weekly-partner-numbers")
        snap(pg, "/dashboard/ask/new?t=aging", "05-schedule-a-report")
        snap(pg, f"/dashboard/ask/report/{keep['reports'][1]}", "06-scheduled-report-past-runs")
        snap(pg, "/dashboard/people", "07-people-prompt-permission")
        phone = b.new_context(**pw.devices["iPhone 13"])
        pg2 = login(phone, "marc@example.com")
        snap(pg2, "/dashboard/ask", "08-phone-ask-jimmy", full=False)
        snap(pg2, "/phone/marc", "09-text-ask-and-schedule", full=False)
        snap(pg2, "/phone/dan", "10-text-no-permission", full=False)
        mgr = b.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        pg3 = login(mgr, "joey@example.com")
        snap(pg3, "/dashboard/ask", "11-manager-with-permission", full=False)
        b.close()
    server.should_exit = True
    return files


if __name__ == "__main__":
    for f in shoot(sys.argv[1] if len(sys.argv) > 1 else "ask-shots"):
        print(f)
