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
    }
    written = []
    for name, blob in files.items():
        path = os.path.join(cfg.backup_local_dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(blob)
        written.append(path)
    up = uploader or (S3Uploader(cfg) if cfg.backup_bucket else None)
    if up:
        for name, blob in files.items():
            up.put(f"jimmy/{name}", blob)
    if new_events:
        db.put("backup_last_event_id", str(new_events[-1]["id"]))
    db.log("backup_done", files=list(files), events=len(new_events), uploaded=bool(up),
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
