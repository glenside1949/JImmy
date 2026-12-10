"""A simulated week on the sample data, printing every message Jimmy sends.
Run: python -m jimmy.cli demo"""
from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone

from .brain import FakeBrain
from .channels import FakeEmail, FakeSms, Outbox
from .config import Config
from .db import DB
from .engine import Jimmy
from .kintone import FakeKintone
from .util import local
from .wiring import FIXTURE


def main() -> None:
    cfg = Config()
    cfg.test_mode = False
    cfg.departments = cfg.departments or {"Parts": "Joey Parts", "Detail": "Dee Detail"}
    cfg.database_url = f"sqlite:///{tempfile.mkdtemp()}/demo.db"
    db = DB(cfg.database_url)
    db.create_all()
    k = FakeKintone.from_file(os.environ.get("JIMMY_FAKE_DATA", FIXTURE))
    sms, email = FakeSms(), FakeEmail()
    clock = {"t": None}
    j = Jimmy(cfg, db, k, Outbox(cfg, db, sms, email, k), FakeBrain(), now=lambda: clock["t"])

    def at(d: int, h: int) -> None:
        clock["t"] = datetime(2026, 12, d, h, tzinfo=cfg.tz).astimezone(timezone.utc)

    def show(title: str) -> None:
        print(f"\n===== {title} =====")
        for to, body in sms.sent:
            print(f"--- text to {to}\n{body}")
        for to, subj, body in email.sent:
            print(f"--- email to {to}: {subj}\n{body}")
        sms.sent.clear()
        email.sent.clear()

    def hours(d: int, start: int, end: int) -> None:
        for h in range(start, end):
            at(d, h); j.run()

    at(14, 8); j.run(); show("Mon 12/14 8 AM run")
    at(14, 9)
    j.handle_inbound("sms", "+17175550101", "4821", media=[
        (b"ESTIMATE stock 4821 TOTAL $640.00 work: rear bumper repaint", "image/jpeg"),
        (b"<before photo 1>", "image/jpeg"), (b"<before photo 2>", "image/jpeg")])
    show("Body shop texts the estimate and 2 before photos for 4821")
    j.handle_inbound("sms", "+17175550203", "Y"); show("Sam (manager) replies Y")
    j.handle_inbound("sms", "+17175550101", "4800 waiting on parts, 12/17"); show("Body shop gives a new date on 4800")
    j.handle_inbound("sms", "+17175550101", "4821 found a cracked bracket, another $45")
    show("Body shop finds extra work: needs approval before doing it")
    j.handle_inbound("sms", "+17175550203", "Y"); show("Sam approves the extra work")
    j.handle_inbound("sms", "+17175550206", "picked up 4790"); show("Driver picks up 4790")
    j.handle_inbound("sms", "+17175550206", "dropped 4790"); show("Driver drops 4790 at the lot")
    hours(14, 10, 17); show("Mon 12/14 10 AM to 4 PM runs")
    at(15, 8); j.run(); show("Tue 12/15 8 AM run")
    at(15, 13); j.handle_inbound("sms", "+17175550101", "4821 done"); show("Body shop says 4821 is done")
    j.handle_inbound("sms", "+17175550101", "4821 after", media=[(b"<after photo>", "image/jpeg")])
    show("Body shop sends completed photos: step closed, Ready to Pay stamped")
    hours(15, 14, 17); hours(16, 8, 17); show("Tue afternoon and Wed runs")
    at(17, 8); j.run(); show("Thu 12/17 8 AM run")
    hours(17, 9, 18); hours(18, 8, 15); show("Rest of Thu and Fri runs")
    print(f"\n{len(db.events())} events logged.")
    print("\nTexts per person per day (Mon-Fri):")
    from collections import Counter
    per: Counter = Counter()
    for e in db.events("message_sent"):
        d = e["data"] or {}
        if e["channel"] == "sms":
            tag = "reply" if d.get("kind") == "reply" else "sent"
            per[(e["person"], local(cfg, e["ts"]).strftime("%a"), tag)] += 1
    days = ["Mon", "Tue", "Wed", "Thu", "Fri"]
    snap = k.snapshot()
    print("Each cell: texts Jimmy started (+ answers to texts the person sent first)")
    print(f"{'':32}" + "".join(f"{d:>8}" for d in days))
    for p in snap.team + snap.vendors:
        cells = []
        for d in days:
            a, b = per.get((p.name, d, "sent"), 0), per.get((p.name, d, "reply"), 0)
            cells.append(f"{a}" + (f"+{b}" if b else ""))
        if any(c != "0" for c in cells):
            print(f"{p.name + (' (vendor)' if p.kind == 'vendor' else ''):32}" + "".join(f"{c:>8}" for c in cells))
