"""Builds realistic sample to-do pages and the recon board (fictional cars,
vendors and people) for screenshots: python -m jimmy.mockup /tmp/mock"""
from __future__ import annotations

import base64
import io
import pathlib
import re
import sys
import tempfile
from datetime import datetime, timezone

from . import board, todo
from .brain import FakeBrain
from .channels import FakeEmail, FakeSms, Outbox
from .config import Config
from .db import DB
from .engine import Jimmy
from .kintone import FakeKintone

V_BODY, V_BODY2, V_MECH, V_DET = "Keystone Collision", "Route 309 Body Works", "Hatboro Auto Repair", "Shine Mobile Detail"
TEAM = [
    {"id": "t1", "name": "Ben Catanese", "mobile": "717-555-0201", "role": "Owner"},
    {"id": "t2", "name": "Marc Rubino", "mobile": "717-555-0202", "role": "Owner"},
    {"id": "t3", "name": "Sam Manager", "mobile": "717-555-0203", "role": "Manager", "approval_limit": 1000},
    {"id": "t4", "name": "Joey Parts", "mobile": "717-555-0204", "role": "Manager"},
    {"id": "t5", "name": "Dee Detail", "mobile": "717-555-0205", "role": "Manager"},
    {"id": "t6", "name": "Dan Driver", "mobile": "717-555-0206", "role": "Driver"},
]
VENDORS = [
    {"id": "v1", "name": V_BODY, "mobile": "717-555-0101", "turnaround_days": {"BodyShop": 7}, "standard_price": {"BodyShop": 850}},
    {"id": "v2", "name": V_BODY2, "mobile": "717-555-0104", "turnaround_days": {"BodyShop": 7}, "standard_price": {"BodyShop": 900}},
    {"id": "v3", "name": V_MECH, "mobile": "717-555-0102", "turnaround_days": {"Mechanical": 5}, "standard_price": {"Mechanical": 450}},
    {"id": "v4", "name": V_DET, "mobile": "717-555-0103", "on_site": True, "turnaround_days": {"Detail": 1}},
]


def _car(n, ymm, run, steps, bought="2026-12-08"):
    y, mk, md = ymm.split(" ", 2)
    out = {"id": f"c{n}", "stock": str(n), "vin": f"1XXXX00000A00{n}", "year": y, "make": mk, "model": md,
           "status": "IN STOCK", "purchase_date": bought, "target_sale": run, "steps": []}
    for i, st in enumerate(steps):
        st = dict(st)
        st.setdefault("owner", "Sam Manager")
        st["id"] = f"s{n}_{i}"
        out["steps"].append(st)
    return out


LOCATIONS = [  # fictional coordinates around Glenside, PA
    {"name": "Glenside lot", "type": "Lot", "address": "Main lot", "lat": 40.1023, "lng": -75.1521},
    {"name": "Overflow lot", "type": "Lot", "address": "Overflow", "lat": 40.0951, "lng": -75.1385},
    {"name": "Manheim auction", "type": "Sale auction", "address": "Auction", "lat": 40.1704, "lng": -75.0402},
    {"name": V_BODY, "type": "Vendor", "vendor": V_BODY, "lat": 40.1289, "lng": -75.1180},
    {"name": V_BODY2, "type": "Vendor", "vendor": V_BODY2, "lat": 40.1617, "lng": -75.1873},
    {"name": V_MECH, "type": "Vendor", "vendor": V_MECH, "lat": 40.1751, "lng": -75.1063},
    {"name": "Bucks Glass Co", "type": "Vendor", "vendor": "Bucks Glass Co", "lat": 40.0789, "lng": -75.0912},
]
APPROVED = {"estimate_status": "Approved", "before_photos": 3}
CARS = [
    _car(4901, "2019 Honda Accord", "2026-12-18", [
        {"type": "BodyShop", "vendor": V_BODY, "drop_off": "2026-12-14", "status": "At vendor"},
        {"type": "Detail", "status": "Not scheduled"}]),
    _car(4902, "2020 Toyota Camry", "2026-12-18", [
        {"type": "BodyShop", "vendor": V_BODY, "drop_off": "2026-12-13", "status": "At vendor"}]),
    _car(4903, "2018 Ford Escape", "2026-12-18", [
        {"type": "BodyShop", "vendor": V_BODY, "drop_off": "2026-12-09", "due": "2026-12-16", "status": "At vendor",
         "approved_estimate": 720, **APPROVED}]),
    _car(4904, "2017 Chevrolet Malibu", "2026-12-18", [
        {"type": "BodyShop", "vendor": V_BODY, "drop_off": "2026-12-04", "due": "2026-12-11", "status": "At vendor",
         "approved_estimate": 940, **APPROVED},
        {"type": "Detail", "status": "Not scheduled"}], bought="2026-12-02"),
    _car(4905, "2021 Nissan Altima", "2026-12-18", [
        {"type": "BodyShop", "vendor": V_BODY, "drop_off": "2026-12-07", "due": "2026-12-14", "status": "At vendor",
         "approved_estimate": 610, "done_reported": "2026-12-12", **APPROVED}], bought="2026-12-03"),
    _car(4906, "2016 Jeep Cherokee", "2027-01-08", [
        {"type": "BodyShop", "vendor": V_BODY, "drop_off": "2026-12-15", "status": "Scheduled"}], bought="2026-12-11"),
    _car(4907, "2019 Kia Optima", "2026-12-18", [
        {"type": "Mechanical", "vendor": V_MECH, "drop_off": "2026-12-12", "status": "At vendor"}]),
    _car(4908, "2018 Hyundai Tucson", "2026-12-18", [
        {"type": "Mechanical", "vendor": V_MECH, "drop_off": "2026-12-13", "status": "At vendor"}]),
    _car(4909, "2020 Subaru Outback", "2027-01-08", [
        {"type": "BodyShop", "vendor": V_BODY2, "drop_off": "2026-12-13", "status": "At vendor"}]),
    _car(4910, "2015 Honda CR-V", "2027-01-08", [
        {"type": "Parts", "owner": "Joey Parts", "status": "Not scheduled", "notes": "front struts x2"},
        {"type": "Mechanical", "vendor": V_MECH, "status": "Not scheduled"}], bought="2026-12-11"),
    _car(4911, "2017 Ford Fusion", "2026-12-18", [
        {"type": "Parts", "owner": "Joey Parts", "status": "Scheduled", "due": "2026-12-15", "notes": "bumper cover"}]),
    _car(4912, "2019 Mazda CX-5", "2026-12-18", [
        {"type": "Detail", "owner": "Dee Detail", "status": "Scheduled", "due": "2026-12-15"}]),
    _car(4913, "2016 Toyota RAV4", "2026-12-18", [
        {"type": "Mechanical", "vendor": V_MECH, "drop_off": "2026-12-03", "due": "2026-12-10", "status": "At vendor",
         "approved_estimate": 480, **APPROVED}], bought="2026-12-01"),
    _car(4914, "2020 Volkswagen Jetta", None, [
        {"type": "BodyShop", "status": "Not scheduled"}], bought="2026-12-14"),
]


def build(out_dir: str) -> list[pathlib.Path]:
    from PIL import Image, ImageDraw

    cfg = Config()
    cfg.test_mode = False
    cfg.team_batching = True
    cfg.departments = {"Parts": "Joey Parts", "Detail": "Dee Detail"}
    cfg.database_url = f"sqlite:///{tempfile.mkdtemp()}/m.db"
    cfg.photo_local_dir = tempfile.mkdtemp()
    cfg.public_base_url = "https://jimmy.glensideauto.com"
    db = DB(cfg.database_url)
    db.create_all()
    k = FakeKintone({"vendors": VENDORS, "team": TEAM, "cars": CARS, "locations": LOCATIONS})
    clock = {"t": None}
    j = Jimmy(cfg, db, k, Outbox(cfg, db, FakeSms(), FakeEmail(), k), FakeBrain(), now=lambda: clock["t"])

    def at(d, h, m=0):
        clock["t"] = datetime(2026, 12, d, h, m, tzinfo=cfg.tz).astimezone(timezone.utc)

    colors = [(120, 60, 50), (70, 70, 90), (60, 90, 70), (110, 100, 60)]

    def img(label, i):
        im = Image.new("RGB", (200, 150), colors[i % 4])
        ImageDraw.Draw(im).text((10, 65), label, fill="white")
        b = io.BytesIO()
        im.save(b, "JPEG")
        return b.getvalue()

    at(14, 8, 5)
    j.run()
    at(14, 9)
    for phone, stock, amt, work in (("+17175550101", "4902", "780.00", "rear bumper and quarter panel"),
                                     ("+17175550102", "4907", "395.00", "front brakes and rotors"),
                                     ("+17175550102", "4908", "640.00", "timing cover leak"),
                                     ("+17175550104", "4909", "960.00", "hood and fender repaint")):
        j.handle_inbound("sms", phone, stock, media=[
            (f"ESTIMATE stock {stock} TOTAL ${amt} work: {work}".encode(), "image/jpeg"),
            (img(f"before {stock}: 1", 0), "image/jpeg"), (img(f"before {stock}: 2", 1), "image/jpeg")])
    at(14, 10, 5)
    j.run()
    # a driver has 4910 on the road (phone GPS from the Picked up tap)
    snap = k.snapshot()
    c = snap.car("c4910")
    k.update_car(c.id, {"current_location": "In transit to Hatboro Auto Repair", "location_type": "In transit",
                        "location_since": j.now(), "gps_lat": 40.1402, "gps_lng": -75.1290, "gps_at": j.now(),
                        "gps_by": "Dan Driver (picked up)"})
    for cid, loc in (("c4911", "Overflow lot"), ("c4912", "Glenside lot"), ("c4914", "Glenside lot")):
        k.update_car(cid, {"current_location": loc, "location_type": "Lot"})
    snap = k.snapshot()
    pics = {ph["id"]: "data:image/jpeg;base64," + base64.b64encode(j.photo_store.get(ph["storage_key"])).decode()
            for ph in db.photos()}
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for name, fname in (("Sam Manager", "staff-manager-page"), (V_BODY, "vendor-page"),
                        ("Joey Parts", "staff-parts-page"), ("Dan Driver", "staff-driver-page")):
        key = todo.person_key(name)
        sig = todo.sign(cfg, name, db)
        html = todo.render(j, snap, snap.person(name), key, sig)
        html = re.sub(rf"/me/{re.escape(key)}/photo/(\d+)\?sig={sig}", lambda m: pics[int(m.group(1))], html)
        f = out / f"{fname}.html"
        f.write_text(html)
        files.append(f)
    from . import carmap
    f = out / "inventory-map.html"
    f.write_text(carmap.render(j, snap))
    files.append(f)
    f = out / "recon-board.html"
    f.write_text(board.render(j, snap))
    files.append(f)
    return files


if __name__ == "__main__":
    for f in build(sys.argv[1] if len(sys.argv) > 1 else "mockups"):
        print(f)
