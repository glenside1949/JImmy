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
    if fake:
        k = FakeKintone.from_file(os.environ.get("JIMMY_FAKE_DATA", FIXTURE))
        sms, email, brain = FakeSms(), FakeEmail(), FakeBrain()
    else:
        k = RealKintone(cfg)
        sms, email = TwilioSms(cfg), PostmarkEmail(cfg)
        brain = ClaudeBrain(cfg.anthropic_model)
    store = LocalPhotoStore(cfg) if fake else make_store(cfg)
    # Kintone gets only the fields on cfg.kintone_car_fields / kintone_step_fields;
    # the rest stays in Jimmy's database (jimmy/lean.py).
    k = LeanStore(cfg, db, k, files=store)
    cars_only = k
    if cfg.sheet_id and not fake:
        from .sheets import GoogleSheet, SheetBackedStore
        k = SheetBackedStore(cfg, db, k, GoogleSheet(cfg))
    # Read-only switch (Owner settings): read Kintone, write nothing, send nothing (jimmy/readonly.py)
    k = ReadOnlyStore(cfg, db, k, cars_only=cars_only if k is not cars_only else None)
    out = Outbox(cfg, db, sms, email, k)
    return Jimmy(cfg, db, k, out, brain, photo_store=store)
