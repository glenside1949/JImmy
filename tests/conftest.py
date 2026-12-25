import os
from datetime import datetime, timezone

import pytest

from jimmy.brain import FakeBrain
from jimmy.channels import FakeEmail, FakeSms, Outbox
from jimmy.config import Config
from jimmy.db import DB
from jimmy.engine import Jimmy
from jimmy.kintone import FakeKintone

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "kintone_sample.json")


class Clock:
    def __init__(self, dt):
        self.dt = dt

    def __call__(self):
        return self.dt

    def set(self, y, m, d, h, mi=0):
        """Set local Eastern time."""
        from zoneinfo import ZoneInfo
        self.dt = datetime(y, m, d, h, mi, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)


@pytest.fixture(autouse=True)
def _live_by_default(monkeypatch):
    # Jimmy starts read-only (jimmy/readonly.py); most tests check live behaviour.
    monkeypatch.setenv("JIMMY_READ_ONLY", "0")
    from jimmy import arbpages

    def offline(url):
        raise OSError("tests never read Manheim's site")
    monkeypatch.setattr(arbpages, "_get", offline)


@pytest.fixture
def clock():
    c = Clock(None)
    c.set(2026, 12, 14, 10)  # Monday 10am ET
    return c


@pytest.fixture
def make(tmp_path, clock):
    def _make(test_mode=False, lean=False, **over):
        cfg = Config()
        cfg.test_mode = test_mode
        cfg.read_only = False
        cfg.test_phone = "+17175559999"
        cfg.test_email = "marc-test@example.com"
        cfg.alert_phone = "+17175559999"
        cfg.alert_email = "marc-test@example.com"
        cfg.allow_list = []
        cfg.departments = {"Parts": "Joey Parts", "Detail": "Dee Detail"}
        cfg.dispatcher = ""
        cfg.team_batching = False
        cfg.database_url = f"sqlite:///{tmp_path}/j.db"
        cfg.backup_local_dir = str(tmp_path / "backups")
        cfg.backup_bucket = ""
        cfg.cf_account_id = cfg.cf_stream_token = ""
        cfg.photo_local_dir = str(tmp_path / "photos")
        for k, v in over.items():
            setattr(cfg, k, v)
        db = DB(cfg.database_url)
        db.create_all()
        k = FakeKintone.from_file(FIX)
        if lean or os.environ.get("JIMMY_TEST_LEAN") == "1":
            from jimmy.lean import LeanStore
            k = LeanStore(cfg, db, k)
        sms, email = FakeSms(), FakeEmail()
        j = Jimmy(cfg, db, k, Outbox(cfg, db, sms, email, k), FakeBrain(), now=clock)
        j.sms, j.email = sms, email
        return j
    return _make


def texts_to(j, phone):
    return [b for to, b in j.sms.sent if to == phone]
