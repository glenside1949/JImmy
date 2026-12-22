"""Nightly backup: every Kintone app Jimmy uses, plus the new events, written
as gzip JSON files and uploaded to Backblaze B2 (S3-compatible). Turn on
Object Lock (90 days) on the bucket so backups can't be deleted or changed.
Without bucket settings, files are only written to BACKUP_LOCAL_DIR."""
from __future__ import annotations

import dataclasses
import gzip
import json
import os
from datetime import datetime
from typing import Any

from .config import Config
from .db import DB, _json_default
from .util import local, utcnow


def _dump(obj: Any) -> bytes:
    return gzip.compress(json.dumps(obj, default=_json_default, indent=None).encode())


def kintone_export(k: Any, cfg: Config) -> dict[str, Any]:
    if hasattr(k, "_get_all"):  # RealKintone: raw records of every app, all statuses
        out = {}
        for name in ("car", "steps", "vendors", "team", "settings", "message_log", "date_log"):
            app = getattr(cfg, f"kintone_{name}_app", "")
            if app:
                out[name] = k._get_all(app)
        return out
    snap = k.snapshot()
    return {"cars": [dataclasses.asdict(c) for c in snap.cars],
            "vendors": [dataclasses.asdict(p) for p in snap.vendors],
            "team": [dataclasses.asdict(p) for p in snap.team]}


# copies of Kintone (in kintone.json) and tables already written above
_SKIP_TABLES = {"events", "messages", "transport_jobs", "cars_current", "steps_current", "people_current"}


def jimmy_tables(db: DB) -> dict[str, list[dict]]:
    from sqlalchemy import select

    from .db import metadata
    out: dict[str, list[dict]] = {}
    with db.engine.connect() as c:
        for t in metadata.sorted_tables:
            if t.name in _SKIP_TABLES:
                continue
            out[t.name] = [dict(r._mapping) for r in c.execute(select(t))]
    return out


def run_backup(cfg: Config, db: DB, k: Any, now: datetime | None = None, uploader: Any = None) -> list[str]:
    now = now or utcnow()
    day = local(cfg, now).strftime("%Y-%m-%d")
    last_id = int(db.get("backup_last_event_id", "0") or 0)
    new_events = list(db.events_after_id(last_id))
    files = {
        f"{day}/kintone.json.gz": _dump(kintone_export(k, cfg)),
        f"{day}/events-{last_id + 1}-{new_events[-1]['id'] if new_events else last_id}.json.gz": _dump(new_events),
        f"{day}/messages.json.gz": _dump(db.messages()),
        f"{day}/transport_jobs.json.gz": _dump(db.jobs(status=None)),
        # everything else only Jimmy has: estimates and approvals, signed text consents and settings (kv),
        # team asks and notes, forwarded bills, inspections, photo records, Ask Jimmy reports
        f"{day}/jimmy-db.json.gz": _dump(jimmy_tables(db)),
    }
    written = []
    for name, blob in files.items():
        path = os.path.join(cfg.backup_local_dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(blob)
        written.append(path)
    up = uploader or (S3Uploader(cfg) if cfg.backup_bucket else None)
    verified = False
    if up:
        for name, blob in files.items():
            up.put(f"jimmy/{name}", blob)
        if hasattr(up, "get"):  # read every file back: a backup only counts once it can be restored
            for name, blob in files.items():
                back = up.get(f"jimmy/{name}")
                if back != blob:
                    raise RuntimeError(f"backup file jimmy/{name} reads back different from what was uploaded")
                json.loads(gzip.decompress(back))
            verified = True
    if new_events:
        db.put("backup_last_event_id", str(new_events[-1]["id"]))
    db.log("backup_done", files=list(files), events=len(new_events), uploaded=bool(up), verified=verified,
           bytes=sum(len(b) for b in files.values()))
    return written


class S3Uploader:
    def __init__(self, cfg: Config):
        import boto3

        self.bucket = cfg.backup_bucket
        self.s3 = boto3.client("s3", endpoint_url=cfg.backup_endpoint or None,
                               aws_access_key_id=cfg.backup_key_id, aws_secret_access_key=cfg.backup_key)

    def put(self, key: str, blob: bytes) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=blob, ContentType="application/gzip")

    def get(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
