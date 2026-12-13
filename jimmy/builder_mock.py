"""Screenshots of the Report builder with fictional sample data (sample answers, no API key):
python -m jimmy.builder_mock /tmp/shots   (needs Playwright + Chromium; pdftoppm for the PDF picture)."""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import timedelta

from sqlalchemy import update

from . import askjimmy as A
from . import dashboard
from . import reportbuilder as RB
from .dashboard_mock import _free_port, sample


def setup() -> dict:
    os.environ["JIMMY_ASK_FAKE"] = "1"
    keep = sample()
    j = keep["j"]
    j.ask_sync = True
    snap = j.k.snapshot()
    marc = snap.person("Marc Rubino")
    reps = []
    for text in ("Every Monday at 8am, a PDF of cars in stock over 21 days with holding cost",
                 "Every weekday at 7am, a CSV of recon steps due today and who has each one",
                 "On the 1st of each month at 9am, a PDF of last month's recon spend per car and days to sale"):
        rid, _, _ = RB.create(j, snap, marc, text)
        reps.append(rid)
        rep = A.report(j, rid)
        for back in (14, 7):
            ans = A.ask(j, marc, rep["prompt"], "schedule", rid, fmt=rep["fmt"], when=A.when_text(rep))
            with j.db.engine.begin() as c:
                c.execute(update(A.ask_runs).where(A.ask_runs.c.id == ans.run_id).values(
                    ts=rep["next_run"] - timedelta(days=back), done_ts=rep["next_run"] - timedelta(days=back, seconds=-40)))
    keep["reports"] = reps
    return keep


def shoot(out_dir: str) -> list[pathlib.Path]:
    import uvicorn
    from fastapi import FastAPI
    from playwright.sync_api import sync_playwright

    keep = setup()
    j = keep["j"]
    app = FastAPI()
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

        def shot(pg, name: str, full: bool = True, path: str = ""):
            if path:
                pg.goto(base + path)
                pg.wait_for_load_state("networkidle")
            f = out / f"{name}.png"
            pg.screenshot(path=str(f), full_page=full)
            files.append(f)

        desk = b.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        pg = login(desk, "marc@example.com")
        shot(pg, "01-report-builder", path=RB.BASE)
        pg.click("button.ex >> nth=4")  # tap a "Schedule it" example: it fills the box
        f = out / "02-tap-an-example.png"
        pg.screenshot(path=str(f), clip={"x": 0, "y": 0, "width": 1280, "height": 700})
        files.append(f)
        pg.fill("#rbtext", "Email me a CSV of every car in stock with stock number, year, make, model, days since "
                           "purchase and where it is")
        pg.click("form.rbf button[type=submit]")
        pg.wait_for_load_state("networkidle")
        shot(pg, "03-built-now-and-emailed")
        shot(pg, "04-edit-a-report", path=f"{RB.BASE}/{keep['reports'][0]}")
        phone = b.new_context(**pw.devices["iPhone 13"])
        pg2 = login(phone, "marc@example.com")
        shot(pg2, "05-phone-report-builder", full=False, path=RB.BASE)
        # the emailed files
        run = next(r for r in A.runs(j, "Marc Rubino", limit=100) if r["report_id"] == keep["reports"][0])
        pdf = out / "06-emailed-pdf.pdf"
        pdf.write_bytes(RB.make_pdf(j, run, A.report(j, keep["reports"][0])["title"]))
        if shutil.which("pdftoppm"):
            subprocess.run(["pdftoppm", "-png", "-r", "110", "-f", "1", "-l", "1", "-singlefile", str(pdf),
                            str(out / "06-emailed-pdf")], check=True)
            files.append(out / "06-emailed-pdf.png")
        csv_run = A.runs(j, "Marc Rubino", limit=1)[0]
        rows = RB.make_csv(csv_run).decode("utf-8-sig").splitlines()
        cells = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r.split(",")) + "</tr>" for r in rows[:18])
        sheet = b.new_page(viewport={"width": 1100, "height": 560}, device_scale_factor=2)
        sheet.set_content("<style>body{font:13px Calibri,Arial;margin:0}td{border:1px solid #d4d4d4;padding:3px 7px}"
                          "tr:first-child td{font-weight:bold;background:#f3f3f3}</style><table style='border-collapse:"
                          f"collapse'>{cells}</table>")
        f = out / "07-emailed-csv-in-excel.png"
        sheet.screenshot(path=str(f))
        files.append(f)
        pdf.unlink()
        b.close()
    server.should_exit = True
    return files


if __name__ == "__main__":
    for f in shoot(sys.argv[1] if len(sys.argv) > 1 else "builder-shots"):
        print(f)
