"""Screenshots of approval wait times (fictional sample data):
python -m jimmy.approvalwait_mock /tmp/shots   (needs Playwright + Chromium)."""
from __future__ import annotations

import pathlib
import re
import sys
import threading
import time
from html import escape

from . import dashboard, dashboard_mock

REMINDER = ("Jimmy at Glenside Auto Sales: reminder, 2 estimates still waiting on your answer:\n"
            "41) stock 4904 BodyShop at Keystone Collision, $720, waiting 2.1 hrs\n"
            "43) stock 4911 Mechanical at Manheim Auto Repair, $380, waiting 2 hrs\n"
            "Reply e.g. 41Y (Y approve, N decline, CALL, Q 2nd quote).\n"
            "Photos: https://jimmy.glensideauto.com/t/Xk29…")
ROUND = ("Jimmy at Glenside Auto Sales: 3 estimates to approve, with photos, on your list: "
         "https://jimmy.glensideauto.com/t/Xk29…\n"
         "41) stock 4904 BodyShop: Keystone Collision $720 (waiting 3.1 hrs)\n"
         "43) stock 4911 Mechanical: Manheim Auto Repair $380 (waiting 3 hrs)\n"
         "44) stock 4913 Glass: Bucks Glass Co $240\n"
         "Or reply by text, e.g. 41Y 43Y (Y approve, N decline, Q 2nd quote, A/B pick a quote).")


def _bubbles() -> str:
    def b(t: str, when: str) -> str:
        return (f"<div class=t>{when}</div><div class=b>{escape(t).replace(chr(10), '<br>')}</div>")
    return ("<!doctype html><meta name=viewport content='width=device-width'><style>body{font:16px -apple-system,Segoe UI,"
            "sans-serif;background:#fff;margin:0;padding:14px}.h{text-align:center;font-weight:600;color:#333;margin-bottom:8px}"
            ".t{text-align:center;color:#888;font-size:12px;margin:14px 0 6px}.b{background:#e9e9eb;border-radius:18px;"
            "padding:10px 14px;max-width:85%;line-height:1.35}</style><div class=h>Jimmy (717) 899-9707</div>"
            + b(REMINDER, "Mon 12:05 PM · 2 working hours since the 10 AM round")
            + b(ROUND, "Mon 1:05 PM · next round: same clock, not restarted. Unanswered at 2:05 PM goes to Ben"))


def shoot(out_dir: str) -> list[pathlib.Path]:
    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import Response
    from playwright.sync_api import sync_playwright

    keep = dashboard_mock.sample()
    j = keep["j"]
    app = FastAPI()

    @app.get("/jimmy.jpg")
    def pic() -> Response:
        return Response((pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes(), media_type="image/jpeg")
    dashboard.register(app, j)
    port = dashboard_mock._free_port()
    j.cfg.public_base_url = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files: list[pathlib.Path] = []
    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception:  # noqa: BLE001
            b = pw.chromium.launch(executable_path="/opt/pw-browsers/chromium")
        for name, view in (("desktop", {"width": 1280, "height": 900}), ("phone", {"width": 390, "height": 844})):
            ctx = b.new_context(viewport=view, device_scale_factor=2)
            pg = ctx.new_page()
            pg.goto(base + "/dashboard")
            pg.fill("input[name=email]", "marc@example.com")
            pg.click("button")
            code = re.search(r"is (\d{6})", [x for t, _, x in j.out.email.sent if t == "marc@example.com"][-1]).group(1)
            pg.fill("input[name=code]", code)
            pg.click("form button")
            pg.wait_for_load_state("networkidle")
            pg.goto(base + "/dashboard/home")
            pg.wait_for_load_state("networkidle")
            if name == "desktop":
                p = out / "01-owner-home-tiles.png"
                pg.locator(".tiles").screenshot(path=str(p))
                files.append(p)
                p = out / "02-waiting-on-approval.png"
                pg.locator(".sec", has_text="Recon spend and approvals").screenshot(path=str(p))
                files.append(p)
            p = out / ("03-approval-speed.png" if name == "desktop" else "04-phone-approval-speed.png")
            pg.locator(".sec", has_text="Approval speed, last 30 days").screenshot(path=str(p))
            files.append(p)
            ctx.close()
        ctx = b.new_context(viewport={"width": 390, "height": 760}, device_scale_factor=2)
        pg = ctx.new_page()
        pg.set_content(_bubbles())
        p = out / "05-texts-round-and-reminder.png"
        pg.screenshot(path=str(p), full_page=True)
        files.append(p)
        b.close()
    server.should_exit = True
    return files


if __name__ == "__main__":
    for f in shoot(sys.argv[1] if len(sys.argv) > 1 else "/tmp/approval-wait"):
        print(f)
