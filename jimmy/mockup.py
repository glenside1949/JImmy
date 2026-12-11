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
    {"id": "t7", "name": "Rob Florig", "mobile": "717-555-0207", "role": "Owner"},
    {"id": "t3", "name": "Joey", "mobile": "717-555-0203", "role": "Manager", "approval_limit": 1000},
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
        st.setdefault("owner", "Joey")
        st["id"] = f"s{n}_{i}"
        out["steps"].append(st)
    return out


LOCATIONS = [  # fictional spots around Manheim, PA
    {"name": "Glenside lot", "type": "Lot", "address": "Main lot", "lat": 40.1634, "lng": -76.3950},
    {"name": "Overflow lot", "type": "Lot", "address": "Overflow", "lat": 40.1571, "lng": -76.3822},
    {"name": "Manheim Auto Auction", "type": "Sale auction", "address": "1190 Lancaster Rd, Manheim, PA", "lat": 40.1487, "lng": -76.3655},
    {"name": V_BODY, "type": "Vendor", "vendor": V_BODY, "lat": 40.1898, "lng": -76.4104},
    {"name": V_BODY2, "type": "Vendor", "vendor": V_BODY2, "lat": 40.1352, "lng": -76.4431},
    {"name": V_MECH, "type": "Vendor", "vendor": V_MECH, "lat": 40.1795, "lng": -76.3507},
    {"name": "Bucks Glass Co", "type": "Vendor", "vendor": "Bucks Glass Co", "lat": 40.1213, "lng": -76.3768},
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
        {"type": "Parts", "owner": "Joey", "status": "Not scheduled", "notes": "front struts x2"},
        {"type": "Mechanical", "vendor": V_MECH, "status": "Not scheduled"}], bought="2026-12-11"),
    _car(4911, "2017 Ford Fusion", "2026-12-18", [
        {"type": "Parts", "owner": "Joey", "status": "Scheduled", "due": "2026-12-15", "notes": "bumper cover"}]),
    _car(4912, "2019 Mazda CX-5", "2026-12-18", [
        {"type": "Detail", "owner": "Dee Detail", "status": "Scheduled", "due": "2026-12-15"}]),
    _car(4913, "2016 Toyota RAV4", "2026-12-18", [
        {"type": "Mechanical", "vendor": V_MECH, "drop_off": "2026-12-03", "due": "2026-12-10", "status": "At vendor",
         "approved_estimate": 480, **APPROVED}], bought="2026-12-01"),
    _car(4914, "2020 Volkswagen Jetta", None, [
        {"type": "BodyShop", "status": "Not scheduled"}], bought="2026-12-14"),
]


def build(out_dir: str, keep: dict | None = None) -> list[pathlib.Path]:
    """keep: filled with the sample Jimmy (j, k, cfg, db, at, pics) for other mockups."""
    from PIL import Image, ImageDraw

    cfg = Config()
    cfg.test_mode = False
    cfg.team_batching = True
    cfg.departments = {"Parts": "Joey", "Detail": "Dee Detail"}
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

    # team notes and asks (Marc, Dec 11), posted Friday and Monday morning
    from . import teamasks
    snap = k.snapshot()
    who = snap.person
    at(11, 15, 10)
    teamasks.post(j, snap, who("Dan Driver"), snap.car("c4901"), "Front left tire was low, aired it up on the way back.")
    teamasks.post(j, snap, who("Ben Catanese"), snap.car("c4904"),
                  "@Joey did the bumper cover get ordered? Keystone says they're waiting on it.", "2026-12-11")
    at(14, 7, 40)
    teamasks.post(j, snap, who("Marc Rubino"), None, "@Rob please sign the Manheim dealer form, it's on my desk.",
                  "2026-12-16")
    teamasks.post(j, snap, who("Ben Catanese"), snap.car("c4911"),
                  "@Dan can you take this one to Manheim Thursday morning with the others?", "2026-12-17")
    at(14, 8, 5)
    j.run()
    at(14, 9, 0)
    snap = k.snapshot()
    teamasks.post(j, snap, who("Joey"), snap.car("c4901"),
                  "@Ben Keystone says the rear parking sensor is cracked too, about $140 extra. OK to add it?",
                  "2026-12-14")
    at(14, 9, 20)
    a = teamasks.asks(j, to="Ben Catanese", status="open")[0]
    teamasks.answer(j, snap, who("Ben Catanese"), a["id"], "Yes, add it. Keep the car under $1,000 total.")
    at(14, 9, 35)
    teamasks.post(j, snap, who("Marc Rubino"), snap.car("c4901"),
                  "Customer wants the window tint kept. @Dee please don't strip it during detail.", "2026-12-15")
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
                        "location_since": j.now(), "gps_lat": 40.1712, "gps_lng": -76.3729, "gps_at": j.now(),
                        "gps_by": "Dan Driver (picked up)"})
    for cid, loc in (("c4911", "Overflow lot"), ("c4912", "Glenside lot"), ("c4914", "Glenside lot")):
        k.update_car(cid, {"current_location": loc, "location_type": "Lot"})
    snap = k.snapshot()
    pics = {ph["id"]: "data:image/jpeg;base64," + base64.b64encode(j.photo_store.get(ph["storage_key"])).decode()
            for ph in db.photos()}
    avatar = "data:image/jpeg;base64," + base64.b64encode(
        (pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes()).decode()

    def finish(html: str) -> str:
        return html.replace("src='/jimmy.jpg'", f"src='{avatar}'")

    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for name, fname in (("Joey", "staff-manager-page"), (V_BODY, "vendor-page"),
                        ("Dan Driver", "staff-driver-page")):
        base = f"/t/{todo.code(cfg, name, db)}"
        html = todo.render(j, snap, snap.person(name), base)
        html = re.sub(rf"{re.escape(base)}/photo/(\d+)", lambda m: pics[int(m.group(1))], html)
        f = out / f"{fname}.html"
        f.write_text(finish(html))
        files.append(f)
    # automatic prioritization: the detail department's page too
    f = out / "detail-page.html"
    f.write_text(finish(todo.render(j, snap, snap.person("Dee Detail"), f"/t/{todo.code(cfg, 'Dee Detail', db)}")))
    files.append(f)
    # people and roles (Marc, Dec 11): the People page, as an owner sees it, one edit form open
    from . import people
    owner = next(p for p in snap.team if p.role.lower() == "owner")
    html = people.render(j, snap, owner, f"/t/{todo.code(cfg, owner.name, db)}")
    f = out / "people-page.html"
    f.write_text(finish(html.replace("<details>", "<details open>", 1)))
    files.append(f)
    from . import carmap
    f = out / "inventory-map.html"
    f.write_text(finish(carmap.render(j, snap)))
    files.append(f)
    f = out / "recon-board.html"
    f.write_text(finish(board.render(j, snap)))
    files.append(f)
    from . import auction, carpage
    # sample auction-run moves so the list shows each state (real ones start Thursday)
    for cid, st in (("c4911", "picked_up"), ("c4912", "open")):
        for s in snap.car(cid).steps:
            k.update_step(s.id, {"status": "Done", "completed": j.today()})
        jid = db.add_job(car_id=cid, kind="auction_run", step_id=None, from_loc="Glenside lot",
                         to_loc=cfg.auction_location, due="2026-12-17", status="open")
        if st == "picked_up":
            db.update_job(jid, status="picked_up", driver="Dan Driver", picked_up_ts=j.now())
    f = out / "auction-list.html"
    f.write_text(finish(auction.render(j, k.snapshot(), base="/t/sample")))
    files.append(f)
    joey = snap.person("Joey")
    for cid, fname, viewer in (("c4902", "car-page", None), ("c4904", "car-page-off-track", None),
                               ("c4910", "car-page-manager", joey)):
        car = snap.car(cid)
        base = carpage.path(cfg, car)
        html = carpage.render(j, snap, car, base, viewer, "code" if viewer else "")
        html = re.sub(rf"{re.escape(base)}/photo/(\d+)", lambda m: pics[int(m.group(1))], html)
        f = out / f"{fname}.html"
        f.write_text(finish(html))
        files.append(f)
    # find any car (Marc, Dec 11): manager results, driver (view only) results, manager board
    from . import search
    from .kintone import _car_from_fixture
    for cid, color, src in (("c4901", "Gray", "Manheim"), ("c4902", "White", "JL Freed"), ("c4904", "Blue", "JL Freed"),
                            ("c4910", "Black", "ADESA"), ("c4914", "Silver", "JL Freed")):
        k.update_car(cid, {"color": color, "source": src})
    for n, model, color, src, bought, loc in (
            ("4915", "Silverado 1500 LT", "Blue", "JL Freed", "2026-12-08", "Overflow lot"),
            ("4916", "Colorado Z71", "Red", "JL Freed", "2026-12-08", "Glenside lot"),
            ("4917", "Silverado 1500 RST", "Blue", "Manheim", "2026-11-24", "Glenside lot")):
        k.cars.append(_car_from_fixture({
            "id": f"c{n}", "stock": n, "vin": f"1GCUYDED0LZ0{n}", "year": "2020", "make": "Chevrolet", "model": model,
            "color": color, "source": src, "purchase_date": bought, "target_sale": "2026-12-18", "status": "IN STOCK",
            "current_location": loc, "location_type": "Lot",
            "steps": [{"id": f"s{n}_0", "type": "Detail", "owner": "Dee Detail", "status": "Scheduled", "due": "2026-12-16"}]}))
    snap = k.snapshot()
    j.brain.find_cars = lambda q, cars, today: [
        {"stock": "4904", "why": "Blue Malibu from JL Freed, the only blue car at Keystone Collision"},
        {"stock": "4915", "why": "Blue car at the Overflow lot, but it's a truck"}]
    for name, q, fname in (("Joey", "blue Chevy truck I bought at JL Freed last Tuesday", "search-plain-language"),
                           ("Joey", "the blue chevy thats at the body shop for the dent", "search-ai-guess")):
        c = todo.code(cfg, name, db)
        html = search.render(j, snap, snap.person(name), q, f"/t/{c}/search", f"/t/{c}", me=c)
        f = out / f"{fname}.html"
        f.write_text(finish(html))
        files.append(f)
    for name, q, fname in (("Joey", "body", "search-manager"), ("Dan Driver", "accord", "search-driver"),
                           ("Joey", "", "search-empty")):
        c = todo.code(cfg, name, db)
        html = search.render(j, snap, snap.person(name), q, f"/t/{c}/search", f"/t/{c}", me=c)
        f = out / f"{fname}.html"
        f.write_text(finish(html))
        files.append(f)
    # team notes and asks (Marc, Dec 11)
    snap = k.snapshot()
    car = snap.car("c4901")
    base = carpage.path(cfg, car)
    f = out / "team-asks-car-page.html"
    f.write_text(finish(carpage.render(j, snap, car, base, snap.person("Marc Rubino"), "code")))
    files.append(f)
    for name, fname in (("Joey", "team-asks-joey-page"), ("Dee Detail", "team-asks-dee-page"),
                        ("Marc Rubino", "team-asks-marc-page")):
        html = todo.render(j, snap, snap.person(name), f"/t/{todo.code(cfg, name, db)}")
        if name == "Marc Rubino":
            html = html.replace("<details class=card><summary>Ask someone", "<details class=card open><summary>Ask someone")
            html = html.replace("<details class=card><summary>Waiting on", "<details class=card open><summary>Waiting on")
        f = out / f"{fname}.html"
        f.write_text(finish(html))
        files.append(f)
    f = out / "team-asks-board.html"
    f.write_text(finish(board.render(j, snap)))
    files.append(f)
    f = out / "recon-board-manager.html"
    f.write_text(finish(board.render(j, snap, me=todo.code(cfg, "Joey", db))))
    files.append(f)
    # someone is out (Marc, Dec 11): Joey on vacation, Dee covers; Marc off next week, Ben covers
    from datetime import date
    from . import cover
    snap = k.snapshot()
    ben = snap.person("Ben Catanese")
    cover.set_cover(j, snap, ben, "Joey", "Dee Detail", date(2026, 12, 14), date(2026, 12, 18), False,
                    "Vacation. Call his cell only for emergencies.")
    cover.set_cover(j, snap, ben, "Marc Rubino", "Ben Catanese", date(2026, 12, 21), date(2026, 12, 23), False)
    snap = k.snapshot()
    bc = f"/t/{todo.code(cfg, 'Ben Catanese', db)}"
    for fname, html in (
            ("cover-page", cover.render(j, snap, ben, bc, "Dee Detail is covering for Joey Mon 12/14 through Fri 12/18.")),
            ("covering-dee-page", todo.render(j, snap, snap.person("Dee Detail"),
                                              f"/t/{todo.code(cfg, 'Dee Detail', db)}")),
            ("recon-board-covering", board.render(j, snap, me=todo.code(cfg, "Ben Catanese", db)))):
        html = re.sub(r"/t/\w+/photo/(\d+)", lambda m: pics[int(m.group(1))], html)
        f = out / f"{fname}.html"
        f.write_text(finish(html))
        files.append(f)
    if keep is not None:
        keep.update(j=j, k=k, cfg=cfg, db=db, at=at, pics=pics)
    return files


if __name__ == "__main__":
    for f in build(sys.argv[1] if len(sys.argv) > 1 else "mockups"):
        print(f)
