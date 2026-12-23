"""Made-up Carfax and condition reports for the sample site, the training video and screenshots (carreports.py)."""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from typing import Any

from . import carreports as R
from .readonly import ReadOnlyStore


class SampleDrive:
    """Two folders of made-up PDFs. The 'reading' travels in the file for the sample's stand-in reader."""

    def __init__(self) -> None:
        self.f: dict[str, list[dict]] = {k: [] for k in R.KINDS}

    def add(self, kind: str, name: str, reading: dict, when: Any) -> None:
        blob = ("%PDF sample READING" + json.dumps(reading)).encode()
        at = when.isoformat()
        self.f[kind].append({"id": f"{kind}{len(self.f[kind])}", "name": name, "mimeType": "application/pdf", "createdTime": at,
                             "modifiedTime": at, "size": str(len(blob)), "md5Checksum": hashlib.md5(blob).hexdigest(), "blob": blob})

    def folder_name(self, folder: str) -> str:
        return "folder"

    def files(self, folder: str) -> list[dict]:
        return self.f[next(k for k, v in R.FOLDER.items() if v == folder)]

    def download(self, file_id: str) -> bytes:
        return next(f["blob"] for fs in self.f.values() for f in fs if f["id"] == file_id)


def carfax(vin: str, **kw: Any) -> dict:
    return {"vin": vin, "report_date": None, "owners": 1, "use": "Personal", "damage": [], "total_loss": False,
            "structural_damage": False, "airbag_deployed": False, "odometer_problem": False, "title_brands": [],
            "open_recalls": 0, "recall_text": "", "warranty": "Basic warranty expired", "service_records": 9,
            "last_service_date": "2026-09-22", "last_service_what": "oil and filter changed", **kw}


def report(vin: str, rows: list[tuple[str, str]], **kw: Any) -> dict:
    return {"vin": vin, "has_condition": True, "expected_rows": len(rows), "grade": "4.1", "light": "green", "announcements": [],
            "serious": [], "notes": "",
            "rows": [{"description": d, "condition": c, "section": "exterior"} for d, c in rows], **kw}


ROWS = [("Windshield", "Star in Glass"), ("Front Bumper", "Chipped"), ("Front Bumper", "Prev Repair"), ("LF Fender", "Dent/No Paint Dmg"),
        ("RF Door", "Scratch Heavy"), ("L Qtr Panel", "Dent/Paint Dmg"), ("Rear Bumper Cover", "Gouged"), ("RR Wheel", "Curb Rash")]


def build(j: Any) -> list[Any]:
    """Reports for the sample's cars: most read, two that need a look, two with no car, a few cars missing one."""
    d = j.drive = SampleDrive()
    if not isinstance(j.k, ReadOnlyStore):
        j.k = ReadOnlyStore(j.cfg, j.db, j.k)
    cars = [c for c in j.k.cars if c.status == "IN STOCK" and len(c.vin) == 17]
    now = j.now()
    j.db.put(R.K_KNOWN, json.dumps({c.id: "" for c in j.k.cars}))
    for i, c in enumerate(cars):
        c.purchase_date = j.today() - timedelta(days=2 if i in (3, 4) else 12 + 2 * i)
        c.purchase = {k: v for k, v in (c.purchase or {}).items() if k not in (
            "pre_existing", "cr_report", "carfax", "carfax_notes", "last_service", "light", "cr_score", "light_notes")}
        name = f"{c.year} {c.make} {c.model}".upper()
        at = now - timedelta(hours=2 + 3 * i)
        if i % 5 != 3:
            fx = carfax(c.vin, owners=1 + i % 3, service_records=4 + i)
            if i == 1:
                fx.update(damage=[{"date": "2024-01-27", "accident": True, "severity": "moderate", "where": "left front"}], open_recalls=1,
                          recall_text="fuel pump")
            d.add("carfax", f"CARFAX Vehicle History Report for this {name}_ {c.vin}.pdf", fx, at)
        if i % 6 != 4:
            cr = report(c.vin, ROWS[i % 3:3 + i % 6 + i % 3], grade=f"{3.4 + (i % 7) / 5:.1f}")
            if i == 2:
                cr.update(serious=["Warning light on: Engine"], light="yellow")
            if i == 5:
                cr.update(expected_rows=len(cr["rows"]) + 2)
            d.add("cr", f"Condition_Report_{c.vin}.pdf", cr, at)
    d.add("cr", "Vehicle _ Detail _ America's Marketplace.pdf", report("", ROWS[:4]), now - timedelta(hours=5))
    d.add("carfax", "CARFAX Vehicle History Report for this 2021 HONDA CR-V EX_ 7FARW2H57ME000417.pdf", carfax("7FARW2H57ME000417"),
          now - timedelta(hours=8))
    R.sync(j)
    return cars
