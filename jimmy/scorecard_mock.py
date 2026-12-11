"""Sample vendor scorecard (fictional vendors, cars and history) for review
screenshots: python -m jimmy.scorecard_mock /tmp/mock  (writes HTML files)."""
from __future__ import annotations

import base64
import pathlib
import random
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

from . import board, scorecard
from .brain import FakeBrain
from .channels import FakeEmail, FakeSms, Outbox
from .config import Config
from .db import DB
from .engine import Jimmy
from .kintone import FakeKintone
from .mockup import CARS, LOCATIONS, TEAM, V_BODY, V_BODY2, V_DET, V_MECH

V_MECH2, V_GLASS, V_TRANS, V_BODY3 = "Lititz Motor Works", "Bucks Glass Co", "Penn Car Carriers", "Elm Street Collision"
VENDORS = [
    {"id": "v1", "name": V_BODY, "mobile": "717-555-0101", "turnaround_days": {"BodyShop": 7}, "standard_price": {"BodyShop": 850}},
    {"id": "v2", "name": V_BODY2, "mobile": "717-555-0104", "turnaround_days": {"BodyShop": 7}, "standard_price": {"BodyShop": 900}},
    {"id": "v5", "name": V_BODY3, "mobile": "717-555-0107", "turnaround_days": {"BodyShop": 7}, "standard_price": {"BodyShop": 800}},
    {"id": "v3", "name": V_MECH, "mobile": "717-555-0102", "turnaround_days": {"Mechanical": 5}, "standard_price": {"Mechanical": 450}},
    {"id": "v6", "name": V_MECH2, "mobile": "717-555-0108", "turnaround_days": {"Mechanical": 5}, "standard_price": {"Mechanical": 500}},
    {"id": "v4", "name": V_DET, "mobile": "717-555-0103", "on_site": True, "turnaround_days": {"Detail": 1}},
    {"id": "v7", "name": V_GLASS, "mobile": "717-555-0109", "turnaround_days": {"Glass": 2}, "standard_price": {"Glass": 240}},
    {"id": "v8", "name": V_TRANS, "mobile": "717-555-0110", "turnaround_days": {"Transport": 1}, "standard_price": {"Transport": 85}},
]
# (vendor, step type, jobs per 30 days, avg days now, avg days before, late share now, avg price)
PROFILE = [
    (V_BODY, "BodyShop", 6, 10.5, 8.0, 0.6, 880),    # slow and getting slower, holding cars
    (V_BODY2, "BodyShop", 4, 6.2, 6.8, 0.1, 920),    # top pick
    (V_BODY3, "BodyShop", 2, 7.4, 7.6, 0.3, 790),
    (V_MECH, "Mechanical", 7, 5.6, 4.6, 0.35, 470),  # slipping
    (V_MECH2, "Mechanical", 4, 4.1, 5.9, 0.05, 520),  # improving, top pick
    (V_GLASS, "Glass", 3, 1.6, 1.8, 0.0, 240),
    (V_TRANS, "Transport", 10, 1.0, 1.2, 0.05, 85),
]


def _history(db: DB, today: date) -> None:
    from .mirror import steps_current
    rnd = random.Random(1949)
    rows = []
    for vendor, typ, per30, now_d, before_d, late, price in PROFILE:
        for back in range(1, 181):
            if rnd.random() > per30 / 30:
                continue
            done = today - timedelta(days=back)
            avg = now_d if back <= 90 else before_d
            days = max(1, round(rnd.gauss(avg, 1.0 if avg > 3 else 0.3)))
            drop = done - timedelta(days=days)
            target = next(v for v in VENDORS if v["name"] == vendor)["turnaround_days"][typ]
            is_late = rnd.random() < (late if back <= 90 else late * 0.6)
            due = drop + timedelta(days=min(days - 1, target) if is_late else max(days, target))
            est = None if typ == "Transport" else round(rnd.gauss(price, price * 0.2) / 5) * 5
            rows.append({"step_id": f"hist-{len(rows)}", "car_id": f"old{len(rows)}", "type": typ, "vendor": vendor,
                         "status": "Done", "drop_off": drop, "completed": done, "due": due, "original_due": due,
                         "approved_estimate": est, "invoice_amount": price if typ == "Transport" else None,
                         "estimate_approved_at": datetime.combine(drop, datetime.min.time(), tzinfo=timezone.utc),
                         "in_open_list": False})
    with db.engine.begin() as c:
        c.execute(steps_current.insert(), rows)


def build(out_dir: str) -> list[pathlib.Path]:
    cfg = Config()
    cfg.test_mode = False
    cfg.departments = {"Parts": "Joey", "Detail": "Dee Detail"}
    cfg.database_url = f"sqlite:///{tempfile.mkdtemp()}/s.db"
    cfg.photo_local_dir = tempfile.mkdtemp()
    cfg.public_base_url = "https://jimmy.glensideauto.com"
    db = DB(cfg.database_url)
    db.create_all()
    cars = [dict(c, steps=[dict(s) for s in c["steps"]]) for c in CARS]
    cars.append({"id": "c4915", "stock": "4915", "vin": "1XXXX00000A004915", "year": "2018", "make": "GMC",
                 "model": "Terrain", "status": "IN STOCK", "purchase_date": "2026-12-01", "target_sale": "2026-12-18",
                 "steps": [{"id": "s4915_0", "type": "BodyShop", "vendor": V_BODY, "owner": "Joey",
                            "drop_off": "2026-12-02", "due": "2026-12-09", "status": "At vendor",
                            "approved_estimate": 1180, "estimate_status": "Approved", "before_photos": 3}]})
    cars.append({"id": "c4916", "stock": "4916", "vin": "1XXXX00000A004916", "year": "2019", "make": "Dodge",
                 "model": "Charger", "status": "IN STOCK", "purchase_date": "2026-12-08", "target_sale": "2026-12-18",
                 "steps": [{"id": "s4916_0", "type": "Mechanical", "vendor": V_MECH2, "owner": "Joey",
                            "drop_off": "2026-12-11", "due": "2026-12-16", "status": "At vendor",
                            "approved_estimate": 560, "estimate_status": "Approved", "before_photos": 3}]})
    k = FakeKintone({"vendors": VENDORS, "team": TEAM, "cars": cars, "locations": LOCATIONS})
    t = datetime(2026, 12, 14, 9, 0, tzinfo=cfg.tz).astimezone(timezone.utc)
    j = Jimmy(cfg, db, k, Outbox(cfg, db, FakeSms(), FakeEmail(), k), FakeBrain(), now=lambda: t)
    j.run()
    _history(db, j.today())
    snap = k.snapshot()
    avatar = "data:image/jpeg;base64," + base64.b64encode(
        (pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes()).decode()
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for days in (90, 30):
        f = out / f"vendor-scorecard-{days}d.html"
        f.write_text(scorecard.render(j, snap, days, "/t/board/vendors").replace("src='/jimmy.jpg'", f"src='{avatar}'"))
        files.append(f)
    f = out / "recon-board-link.html"
    f.write_text(board.render(j, snap).replace("src='/jimmy.jpg'", f"src='{avatar}'"))
    files.append(f)
    from . import assign
    car, s = snap.step("s4914_0")
    picks = assign.suggest(j, snap, s)
    (out / "body-suggestions.txt").write_text("\n".join(f"{p['vendor']}: {p['why']}" for p in picks))
    return files


if __name__ == "__main__":
    for p in build(sys.argv[1] if len(sys.argv) > 1 else "/tmp/scorecard-mock"):
        print(p)
