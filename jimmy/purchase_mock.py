"""Mock screenshots of the Purchase Type info on the car page, the inspection forms and Owner
settings (fictional cars and people): python -m jimmy.purchase_mock /tmp/shots
(needs Playwright + Chromium and Pillow)."""
from __future__ import annotations

import base64
import pathlib
import re
import sys
import tempfile
from datetime import date
from types import SimpleNamespace as N

from . import carpage, dashboard, mockup, purchase, todo
from .inspection_mock import _img, shoot
from .models import DONE, Car, Person, Step

PRE = ("Windshield\tStar in Glass\nFront Bumper\tMisaligned\nFront Bumper\tMult Dents/Paint Dmg\n"
       "Front Bumper\tScratch Heavy\nLF Fender\tDent/No Paint Dmg\nLF Wheel Opening Mldg\tMult Dents/No Paint Dmg\n"
       "LR Wheel Opening Mldg\tDent/No Paint Dmg\nLR Door Molding\tScratch Heavy\nRear Bumper\tDent/No Paint Dmg\n"
       "Rear Bumper\tHeavy Mult Scratches\nRear Bumper\tPrev Repair\nRR Door\tDent/No Paint Dmg\nBattery\tInop")


def _f(name: str, size: int, typ: str = "application/pdf") -> dict:
    return {"name": name, "size": size, "type": typ, "key": "x"}


def build(out_dir: str) -> dict:
    keep: dict = {}
    mockup.build(tempfile.mkdtemp(), keep)
    j, k, cfg, db, at = keep["j"], keep["k"], keep["cfg"], keep["db"], keep["at"]
    k.team += [Person(id="t8", name="Nick Inspector", kind="team", mobile="717-555-0208", role="Check-in Inspector"),
               Person(id="t9", name="Ray Final", kind="team", mobile="717-555-0209", role="Final Inspector")]
    vin = "JM3KFBBMXR0387647"
    cx5 = Car(id="c4941", stock="4941", vin=vin, year="2024", make="Mazda", model="CX-5 2.5 S Select",
              color="Soul Red", miles=21480, purchase_date=date(2026, 12, 14), target_sale=date(2027, 1, 8),
              current_location="Glenside lot", location_type="Lot", buyer="Ben Catanese", source="Manheim Pennsylvania")
    cx5.purchase = {
        "light": "Green Light", "light_notes": "SILVER CERTIFIED", "cr_score": "4.2",
        "cr_report": [_f(f"Condition_Report_{vin}.pdf", 797696)],
        "carfax": [_f(f"CARFAX Vehicle History Report for this 2024 MAZDA CX-5 2.5 S SELECT_ {vin}.pdf", 1048576)],
        "carfax_notes": "No accidents", "last_service": "2026-08-14", "est_processing": "5 days",
        "checkin_notes": "Two keys, both work. Floor mats missing.", "pre_existing": PRE,
        "checkin_photos": [_f(f"checkin{i}.jpg", 240000, "image/jpeg") for i in range(4)],
        "arb_requested": "No"}
    eq = Car(id="c4942", stock="4942", vin="2GNAXUEV1K6100942", year="2019", make="Chevrolet", model="Equinox LT",
             purchase_date=date(2026, 12, 4), target_sale=date(2026, 12, 18), current_location="Glenside lot",
             location_type="Lot", buyer="Ben Catanese", source="JL Freed")
    eq.steps.append(Step(id="s4942", car_id=eq.id, type="BodyShop", vendor=mockup.V_BODY, status=DONE,
                         completed=date(2026, 12, 11), approved_estimate=640, owner="Joey"))
    eq.purchase = {"light": "Red Light", "light_notes": "Frame damage announced", "cr_score": "2.1",
                   "cr_report": [_f("Condition_Report_2GNAXUEV1K6100942.pdf", 655360)], "carfax_notes": "1 accident, 2 owners",
                   "pre_existing": "Rear Bumper\tCracked\nRF Door\tDent/Paint Dmg\nCheck Engine Light\tOn",
                   "arb_requested": "Yes", "arb_notes": "Frame damage not announced at sale. Filed with Manheim 12/5, "
                                                        "denied 12/8."}
    k.cars += [cx5, eq]
    at(14, 10, 5)
    snap = k.snapshot()

    photo = ["data:image/jpeg;base64," + base64.b64encode(_img(f"check-in photo {i + 1}", c, (240, 180))).decode()
             for i, c in enumerate([(120, 60, 50), (70, 70, 90), (60, 90, 70), (110, 100, 60)])]
    avatar = "data:image/jpeg;base64," + base64.b64encode(
        (pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes()).decode()

    def finish(html: str) -> str:
        html = html.replace("src='/jimmy.jpg'", f"src='{avatar}'")
        return re.sub(r"src='[^']*/kfile/checkin_photos/(\d+)'", lambda m: f"src='{photo[int(m.group(1))]}'", html)

    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pages: dict = {}

    def write(name: str, html: str, **how) -> None:
        f = out / f"{name}.html"
        f.write_text(finish(html))
        pages[name] = (f, how)

    def cp(cid: str, who: Person | None) -> str:
        c = snap.car(cid)
        return carpage.render(j, snap, c, carpage.path(cfg, c), who, todo.code(cfg, who.name, db) if who else "")

    write("01-car-page-purchase-info", cp("c4941", snap.person("Joey")), phone=True, anchor="purchase", full=True, h=1500)
    write("02-checkin-form", cp("c4941", snap.person("Nick Inspector")), phone=True, anchor="inspect", full=True, h=1700)
    write("03-final-form-red-light", cp("c4942", snap.person("Ray Final")), phone=True, anchor="inspect", full=True, h=1250)
    write("04-car-page-desktop", cp("c4942", None), anchor="purchase")

    labels = {"Red_Light": "Red / Green Light", "Red_Light_Notes": "Red / Green Light Notes", "CR": "Incoming CR",
              "CR_Report": "Incoming CR Report", "Carfax": "Incoming Carfax", "Carfax_Notes": "Carfax Notes",
              "Last_Service": "Last Service Date", "Processing": "Est Processing Time", "Check_Notes": "Check In Notes",
              "Pre_Existing": "Pre-Existing Conditions", "Check_Photos": "Check In Photos",
              "ARB_Req": "Purchase ARB Requested", "ARB_Notes": "Purchase ARB Notes", "MMR": "MMR at Purchase",
              "Purchase_Price": "Purchase Price", "Stock": "Stock #", "VIN": "VIN"}
    files = ["CR_Report", "Carfax", "Check_Photos"]
    types = {c: ("FILE" if c in files else "SINGLE_LINE_TEXT") for c in labels}
    codes = purchase.find_codes(types, labels)
    j.kintone_raw = N(labels=lambda: labels, codes=[c for c in labels if c not in files],
                      form_codes=[c for c in labels if c not in files], used={"mmr": "MMR", "purchase_price": "Purchase_Price",
                                                                              "stock": "Stock", "vin": "VIN"},
                      sample={}, purchase_codes=codes, file_codes=files, form_error="")
    db.put("setting:field_codes", "[]")
    for c in snap.cars:
        c.details = {}
    card = dashboard._fields_card(j, snap).replace("<details class=card id=fields", "<details class=card id=fields open", 1)
    write("05-owner-settings-purchase-fields", dashboard.page("Owner settings", "Glenside Auto Sales · owners only", card),
          anchor="purchase-fields")
    return pages


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else "purchase-shots"
    for p in shoot(build(tempfile.mkdtemp()), d):
        print(p)
