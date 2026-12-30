"""Builds a Jimmy from the environment. JIMMY_FAKE=1 uses fake Kintone,
Twilio, email and reader (no accounts needed)."""
from __future__ import annotations

import os

from .brain import ClaudeBrain, FakeBrain
from .channels import FakeEmail, FakeSms, Outbox, PostmarkEmail, TwilioSms
from .config import Config
from .db import DB
from .engine import Jimmy
from .kintone import FakeKintone, RealKintone
from .lean import LeanStore
from .photos import LocalPhotoStore, make_store

FIXTURE = os.path.join(os.path.dirname(__file__), "..", "tests", "fixtures", "kintone_sample.json")


def build(cfg: Config | None = None, fake: bool | None = None) -> Jimmy:
    cfg = cfg or Config()
    fake = os.environ.get("JIMMY_FAKE") == "1" if fake is None else fake
    db = DB(cfg.database_url)
    db.create_all()
    from .readonly import ReadOnlyStore, load
    load(cfg, db)  # an owner's read-only choice on the dashboard wins over JIMMY_READ_ONLY
    from . import sheetsetup
    sheetsetup.load(cfg, db)  # a sheet link pasted in Owner settings wins over JIMMY_SHEET_ID
    raw = None
    if fake:
        k = FakeKintone.from_file(os.environ.get("JIMMY_FAKE_DATA", FIXTURE))
        sms, email, brain = FakeSms(), FakeEmail(), FakeBrain()
    else:
        from .carbook import Client
        k = RealKintone(cfg, client=Client(cfg, db))  # Kintone, or Jimmy's own car records after the switch (carbook.py)
        raw = k
        sms, email = TwilioSms(cfg), PostmarkEmail(cfg)
        try:
            brain = ClaudeBrain(cfg.anthropic_model)
        except Exception as e:  # noqa: BLE001  (no ANTHROPIC_API_KEY yet)
            print(f"JIMMY STARTUP PROBLEM: Claude (ANTHROPIC_API_KEY): {e.__class__.__name__}: {e}"[:300], flush=True)
            brain = FakeBrain()
    startup_problems: list[str] = []
    if not fake and cfg.link_secret == "dev-only":
        # without it, anyone who reads the code can make to-do, car-page and dashboard sign-in links
        startup_problems.append("JIMMY_LINK_SECRET isn't set in Render: page links and dashboard sign-ins are not safe")
    try:
        store = LocalPhotoStore(cfg) if fake else make_store(cfg)
    except Exception as e:  # noqa: BLE001  (photo storage not set up right: keep photos on the server for now)
        startup_problems.append(f"photo storage (BACKUP_* settings): {e.__class__.__name__}: {e}"[:300])
        store = LocalPhotoStore(cfg)
    if raw is not None:
        raw.http.files = store
    # Kintone gets only the fields on cfg.kintone_car_fields / kintone_step_fields;
    # the rest stays in Jimmy's database (jimmy/lean.py).
    k = LeanStore(cfg, db, k, files=store)
    cars_only = k
    if cfg.sheet_id and not fake:
        from .sheets import GoogleSheet, SheetBackedStore
        try:
            k = SheetBackedStore(cfg, db, k, GoogleSheet(cfg))
        except Exception as e:  # noqa: BLE001  (sheet not set up yet: cars from Kintone still load)
            startup_problems.append(f"Jimmy Lists sheet (Owner settings > Jimmy Lists sheet): "
                                    f"{sheetsetup.key_info(cfg)[1] or e.__class__.__name__ + ': ' + str(e)}"[:300])
    # Read-only switch (Owner settings): read Kintone, write nothing, send nothing (jimmy/readonly.py)
    k = ReadOnlyStore(cfg, db, k, cars_only=cars_only if k is not cars_only else None)
    out = Outbox(cfg, db, sms, email, k)
    j = Jimmy(cfg, db, k, out, brain, photo_store=store)
    j.kintone_raw = raw  # the Kintone client itself (Owner settings lists its field codes)
    for p in startup_problems:
        # Jimmy still starts (Marc, Dec 13: a blank sheet must never stop the cars from loading).
        print(f"JIMMY STARTUP PROBLEM: {p}", flush=True)
        db.log("startup_problem", problem=p)
    return j
