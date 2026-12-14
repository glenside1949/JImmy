"""Screenshots of forwarded invoices (jimmy/bills.py) with sample data:
python -m jimmy.bills_mock /tmp/shots [paper.jpg]   (needs Playwright + Chromium).

The paper is the handwritten sheet Marc sent on Dec 14 (pass its path): Jimmy Shine's bill written
on a Mahorsky Group pad, read the way Claude reads it. The cars and people are the fictional sample lot."""
from __future__ import annotations

import io
import pathlib
import sys
import threading
import time
from html import escape

from . import bills, dashboard, dashboard_mock
from .brain import BillLine, BillReading
from .kintone import _car_from_fixture
from .models import Person

VENDOR = "Jimmy Shine"  # wrote the bill on a Mahorsky Group pad (Marc, Dec 14)
# what's written on the sheet, crossed-out values corrected (line 1 was 350.00, rewritten 325.00)
SHEET = [("2013", "Dodge", "Ram", "S09227", 325.0, True), ("2015", "Lincoln", "Navigator", "J05268", 350.0, False),
         ("2021", "GMC", "Sierra", "210671", 350.0, False), ("2018", "Jeep", "Cherokee", "358163", 300.0, True),
         ("2020", "Ford", "Expedition", "A70667", 375.0, False), ("2017", "Honda", "HRV", "715411", 250.0, False),
         ("2016", "GMC", "Savana", "279759", 350.0, False), ("2016", "GMC", "Acadia", "325741", 375.0, False),
         ("2017", "Chevy", "Trax", "244725", 250.0, False)]
# the lot: eight of the nine are ours; our Cherokee's VIN ends 358168, so line 4 needs a person
LOT = [(4920, "2013 Ram 1500", "1C6RR7LT5DS509227", 300), (4921, "2015 Lincoln Navigator", "5LMJJ2JT5FEJ05268", 350),
       (4922, "2021 GMC Sierra 1500", "3GTU9DED8MG210671", 350), (4923, "2018 Jeep Cherokee", "1C4PJMDX6JD358168", 300),
       (4924, "2020 Ford Expedition", "1FMJU1JT8LEA70667", 375), (4925, "2017 Honda HR-V", "3CZRU6H52HM715411", 250),
       (4926, "2016 GMC Savana 2500", "1GTW7AFF2G1279759", 350), (4927, "2016 GMC Acadia", "1GKKVRKD5GJ325741", 375),
       (4928, "2017 Chevrolet Trax", "3GNCJLSB4HL244725", 250)]


def _paper(lines: list[str], title: str) -> bytes:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (900, 1100), (250, 250, 247))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 900, 120), fill=(30, 60, 110))
    d.text((40, 45), title, fill="white", font_size=40)
    for i, t in enumerate(lines):
        d.text((50, 180 + i * 56), t, fill=(30, 30, 30), font_size=30)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=85)
    return b.getvalue()


def sample(paper_path: str | None) -> dict:
    import os
    os.environ["JIMMY_READ_ONLY"] = "0"  # the sample lot runs live, so vendor estimates go through approvals
    keep = dashboard_mock.sample()
    j, k = keep["j"], keep["k"]
    j.cfg.read_only = False
    k.vendors.append(Person(kind="vendor", id="v9", name=VENDOR, mobile="717-555-0109"))
    for stock, ymm, vin, approved in LOT:
        y, mk, md = ymm.split(" ", 2)
        k.cars.append(_car_from_fixture({
            "id": f"c{stock}", "stock": str(stock), "vin": vin, "year": y, "make": mk, "model": md,
            "status": "IN STOCK", "purchase_date": "2026-12-01", "target_sale": "2026-12-18",
            "steps": [{"id": f"s{stock}_0", "type": "PDR", "vendor": VENDOR, "owner": "Joey", "status": "Done",
                       "completed": "2026-12-12", "approved_estimate": approved, "estimate_status": "Approved"}]}))
    sheet = pathlib.Path(paper_path).read_bytes() if paper_path else _paper(
        [f"{i}. {y} {mk} {md}   {cid}   {amt:.2f}" for i, (y, mk, md, cid, amt, _) in enumerate(SHEET, 1)], "MAHORSKY")
    kinv = _paper(["Invoice K-1182      12/12/2026", "Stock 4903  2018 Ford Escape", "Rear bumper repair + paint",
                   "", "TOTAL  $720.00"], "KEYSTONE COLLISION")
    stmt = _paper(["Statement            12/14/2026", "K-1182   12/12   $720.00", "K-1190   12/13   $940.00",
                   "", "Balance due  $1,660.00"], "KEYSTONE COLLISION")
    readings = {
        sheet: BillReading("invoice", "Mahorsky Group", "", None, 2925.0,
                           [BillLine(y, mk, md, cid, amt, "", corr, "high") for y, mk, md, cid, amt, corr in SHEET],
                           notes="Line 1 was 350.00, crossed out and rewritten 325.00. 2925 at the top is the total."),
        kinv: BillReading("invoice", "Keystone Collision", "K-1182", None, 720.0,
                          [BillLine("2018", "Ford", "Escape", "4903", 720.0, "Rear bumper repair + paint")]),
        stmt: BillReading("statement", "Keystone Collision", "", None, 1660.0, [],
                          [{"number": "K-1182", "date": "2026-12-12", "amount": 720.0},
                           {"number": "K-1190", "date": "2026-12-13", "amount": 940.0}]),
    }
    real, real_kind = j.brain.read_bill, j.brain.classify_image
    j.brain.read_bill = lambda blob, ctype, hint="": readings.get(blob) or real(blob, ctype, hint)
    j.brain.classify_image = lambda blob, ctype: readings[blob].doc_type if blob in readings else real_kind(blob, ctype)
    at = keep["at"]
    at(14, 9, 12)
    j.handle_inbound("sms", "717-555-0101", "invoice for 4903", media=[(kinv, "image/jpeg")])  # Keystone itself
    at(14, 11, 5)
    keep["joey_ask"] = j.handle_inbound("sms", "717-555-0203", "Jimmy", media=[(sheet, "image/jpeg")])
    at(14, 11, 7)
    keep["joey_reply"] = j.handle_inbound("sms", "717-555-0203", "Jimmy Shine")
    at(14, 11, 40)
    keep["ben_reply"] = j.handle_inbound("sms", "717-555-0201", "fyi", media=[(sheet, "image/jpeg")])  # same photo again
    at(14, 13, 2)
    j.handle_inbound("sms", "717-555-0201", "Keystone statement", media=[(stmt, "image/jpeg")])
    j.handle_inbound("sms", "717-555-0201", "Keystone")
    at(14, 13, 20)  # Dee forwards a second sheet and hasn't said whose it is yet
    sheet2 = _paper(["1. 2019 Kia Optima   004907   150.00", "2. 2018 Hyundai Tucson   004908   150.00"], "MAHORSKY")
    readings[sheet2] = BillReading("invoice", "Mahorsky Group", "", None, 300.0,
                                   [BillLine("2019", "Kia", "Optima", "004907", 150.0),
                                    BillLine("2018", "Hyundai", "Tucson", "004908", 150.0)])
    j.handle_inbound("sms", "717-555-0205", "", media=[(sheet2, "image/jpeg")])
    at(14, 13, 30)
    keep["sheet_id"] = next(d["id"] for d in bills.docs(j) if d["vendor"] == VENDOR and d["status"] == "review")
    keep["ask_id"] = next(d["id"] for d in bills.docs(j) if d["status"] == "need_vendor")
    return keep


def chat(texts: list[tuple[str, str]], who: str) -> str:
    rows = "".join(f"<div class='b {side}'>{escape(t)}</div>" for side, t in texts)
    return ("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><style>"
            "body{font-family:system-ui;background:#f2f2f7;margin:0}h1{font-size:16px;text-align:center;padding:14px;"
            "margin:0;background:#fff;border-bottom:1px solid #ddd}.w{padding:14px;display:flex;flex-direction:column;gap:8px}"
            ".b{max-width:78%;padding:10px 13px;border-radius:18px;font-size:15px;line-height:1.35}.me{align-self:flex-end;"
            "background:#0a84ff;color:#fff}.them{align-self:flex-start;background:#e5e5ea}.b img{max-width:180px;"
            f"border-radius:12px;display:block}}</style><h1>Jimmy (717) 899-9707<br><small style='font-weight:400;"
            f"color:#777'>{escape(who)}'s phone</small></h1><div class=w>{rows}</div>")


def shoot(out_dir: str, paper: str | None = None) -> list[pathlib.Path]:
    import base64

    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import Response
    from playwright.sync_api import sync_playwright

    from . import carpage, todo
    keep = sample(paper)
    j = keep["j"]
    app = FastAPI()

    @app.get("/jimmy.jpg")
    def pic() -> Response:
        return Response((pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes(), media_type="image/jpeg")
    dashboard.register(app, j)
    bills.register_staff(app, j)

    @app.get("/t/{c}")
    def my_list(c: str) -> Response:
        snp = j.k.snapshot()
        name = todo.lookup(j.cfg, c, j.db, [p.name for p in snp.team])
        return Response(todo.render(j, snp, snp.person(name), f"/t/{c}"), media_type="text/html")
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
    did = keep["sheet_id"]
    joey = todo.code(j.cfg, "Joey", j.db)
    d = bills.doc(j, did)
    img = "data:image/jpeg;base64," + base64.b64encode(j.photo_store.get(d["storage_key"])).decode()

    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception:  # noqa: BLE001
            b = pw.chromium.launch(executable_path="/opt/pw-browsers/chromium")

        def save(pg, name: str, full: bool = False) -> None:
            f = out / f"{name}.png"
            pg.screenshot(path=str(f), full_page=full)
            files.append(f)

        phone = b.new_context(**pw.devices["iPhone 13"])
        pg = phone.new_page()
        pg.set_content(chat([("me", "<img>"), ("me", "Jimmy"), ("them", keep["joey_ask"][0]), ("me", "Jimmy Shine"),
                             ("them", keep["joey_reply"][0])], "Joey")
                       .replace("&lt;img&gt;", f"<img src='{img}'>"), wait_until="commit")
        save(pg, "01-text-the-sheet", full=True)
        pg.goto(f"{base}/t/{joey}")
        pg.wait_for_load_state("networkidle")
        pg.evaluate("[...document.querySelectorAll('.card')].find(c=>c.textContent.includes('Jimmy Shine'))"
                    ".scrollIntoView({block:'start'});window.scrollBy(0,-12)")
        save(pg, "02-joey-list-match-the-cars")
        pg.goto(f"{base}/t/{joey}/bills/{did}")
        pg.wait_for_load_state("networkidle")
        save(pg, "03-phone-match-page", full=True)
        dee = todo.code(j.cfg, "Dee Detail", j.db)
        pg.goto(f"{base}/t/{dee}")
        pg.wait_for_load_state("networkidle")
        pg.evaluate("[...document.querySelectorAll('.card')].find(c=>c.textContent.includes('Which vendor'))"
                    ".scrollIntoView({block:'start'});window.scrollBy(0,-12)")
        save(pg, "09-which-vendor-on-dee-list")
        pg.goto(f"{base}/t/{dee}/bills/{keep['ask_id']}")
        pg.wait_for_load_state("networkidle")
        save(pg, "10-which-vendor-page")
        pg = phone.new_page()
        pg.set_content(chat([("me", "<img>"), ("me", "fyi"), ("them", keep["ben_reply"][0])], "Ben")
                       .replace("&lt;img&gt;", f"<img src='{img}'>"), wait_until="commit")
        save(pg, "07-same-photo-again")

        desk = b.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        pg = desk.new_page()
        pg.goto(base + "/dashboard")
        pg.fill("input[name=email]", "marc@example.com")
        pg.click("button")
        import re
        code = re.search(r"is (\d{6})", [x for t, _, x in j.out.email.sent if t == "marc@example.com"][-1]).group(1)
        pg.fill("input[name=code]", code)
        pg.click("form button")
        pg.wait_for_load_state("networkidle")
        pg.goto(f"{base}/dashboard/bills/{did}")
        pg.wait_for_load_state("networkidle")
        save(pg, "04-desktop-paper-and-lines", full=True)
        # Joey picks our Cherokee for line 4
        line4 = next(x for x in bills.lines(j, doc_id=did) if x["status"] == "review")
        pg.click(f"form:has(input[name=line][value='{line4['id']}']) button[name=car]")
        pg.wait_for_load_state("networkidle")
        save(pg, "05-line-matched-all-sorted")
        pg.goto(base + "/dashboard/bills")
        pg.wait_for_load_state("networkidle")
        save(pg, "06-invoices-inbox", full=True)
        car = j.k.snapshot().car("c4920")
        pg.goto(base + "/dashboard" + carpage.path(j.cfg, car))
        pg.wait_for_load_state("networkidle")
        sec = pg.locator("h2:text('Invoices and bills')")
        sec.scroll_into_view_if_needed()
        pg.evaluate("window.scrollBy(0,-80)")
        save(pg, "08-car-page-invoice-with-copy")
        b.close()
    server.should_exit = True
    return files


if __name__ == "__main__":
    for f in shoot(sys.argv[1] if len(sys.argv) > 1 else "bills-shots", sys.argv[2] if len(sys.argv) > 2 else None):
        print(f)
