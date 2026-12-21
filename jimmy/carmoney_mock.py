"""Mock screenshots of the Purchase and floor plan card (fictional cars and people):
python -m jimmy.carmoney_mock /tmp/shots   (needs Playwright + Chromium and Pillow)."""
from __future__ import annotations

import base64
import pathlib
import re
import sys
import tempfile
from datetime import date

from sqlalchemy import insert

from . import carmoney, carpage, mockup, statements, todo
from .inspection_mock import _img, shoot
from .models import Car, Person


def build(out_dir: str) -> dict:
    keep: dict = {}
    mockup.build(tempfile.mkdtemp(), keep)
    j, k, cfg, db, at = keep["j"], keep["k"], keep["cfg"], keep["db"], keep["at"]
    k.team.append(Person(id="t30", name="Diane Title", kind="team", mobile="717-555-0230", role="Billing",
                         tags={"Billing": ["All"]}))
    fl = Car(id="c4951", stock="4951", vin="1C4RJFAG5KC551951", year="2019", make="Jeep", model="Grand Cherokee Limited",
             color="Granite", miles=58210, purchase_date=date(2026, 12, 2), target_sale=date(2027, 1, 8),
             current_location="Glenside lot", location_type="Lot", buyer="Ben Catanese", source="Manheim Pennsylvania",
             purchase_price=21350.0)
    fl.purchase = {"floored_date": "2026-12-03"}
    cash = Car(id="c4952", stock="4952", vin="3N1AB8CV4LY252952", year="2020", make="Nissan", model="Sentra SV",
               color="Gun Metallic", miles=44120, purchase_date=date(2026, 12, 9), target_sale=date(2027, 1, 8),
               current_location="Glenside lot", location_type="Lot", buyer="Ben Catanese", source="JL Freed",
               purchase_price=11200.0)
    cash.purchase = {"date_we_paid": "2026-12-10"}
    k.cars += [fl, cash]
    at(21, 10, 5)
    with db.engine.begin() as c:
        c.execute(insert(statements.ng_units).values(
            file_id=1, report_run="2026-12-18", current=True, vin=fl.vin, stock=fl.stock, car_id=fl.id,
            principal=21350.0, interest=48.12, fee=95.0, flooring_date="2026-12-03"))
    title = _img("TITLE  Commonwealth of PA", (225, 220, 200), (320, 200))
    order = _img("BUYER'S ORDER  Manheim", (235, 235, 240), (320, 200))
    carmoney.add_doc(j, fl, "Diane Title", "title", title, "image/jpeg", "title-front.jpg")
    carmoney.add_doc(j, fl, "Diane Title", "buyers_order", order, "image/jpeg", "buyers-order.jpg")
    carmoney.add_doc(j, cash, "Diane Title", "buyers_order", b"%PDF-1.4 mock", "application/pdf",
                     "JL Freed invoice 88214.pdf")
    carmoney.save(j, cash, "Diane Title", {"purchase_type": "Cash"})
    snap = k.snapshot()
    data = {d["id"]: "data:image/jpeg;base64," + base64.b64encode(j.photo_store.get(d["storage_key"])).decode()
            for car in (fl, cash) for d in carmoney.docs(j, car.id) if d["content_type"].startswith("image/")}
    avatar = "data:image/jpeg;base64," + base64.b64encode(
        (pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes()).decode()

    def finish(html: str, open_form: bool = False) -> str:
        html = html.replace("src='/jimmy.jpg'", f"src='{avatar}'")
        html = re.sub(r"src='[^']*/money/doc/(\d+)[^']*'", lambda m: f"src='{data.get(int(m.group(1)), '')}'", html)
        if open_form:
            html = html.replace("<details style='margin-top:8px'><summary><b>Fix or fill in",
                                "<details open style='margin-top:8px'><summary><b>Fix or fill in", 1)
        return html

    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pages: dict = {}

    def cp(cid: str, who: Person) -> str:
        c = snap.car(cid)
        return carpage.render(j, snap, c, carpage.path(cfg, c), who, todo.code(cfg, who.name, db))

    def write(name: str, html: str, **how) -> None:
        f = out / f"{name}.html"
        f.write_text(html)
        pages[name] = (f, how)

    write("01-floorplan-car-phone", finish(cp("c4951", snap.person("Diane Title"))), phone=True, anchor="money",
          full=True, h=820)
    write("02-cash-car-fill-in", finish(cp("c4952", snap.person("Ben Catanese")), open_form=True), anchor="money")
    return pages


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else "carmoney-shots"
    for p in shoot(build(tempfile.mkdtemp()), d):
        print(p)
