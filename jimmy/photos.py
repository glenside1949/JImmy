"""Proof-of-repair photos. Stored in Backblaze B2 (same bucket as backups,
under photos/, so Object Lock protects them too), or a local folder without
a bucket. Kintone gets the counts and a private link to Jimmy's photo page
for the car; photos are not stored in Kintone (keeps its storage small)."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
from typing import Any, Protocol

from .config import Config


class PhotoStore(Protocol):
    def put(self, key: str, blob: bytes, content_type: str) -> None: ...
    def url(self, key: str) -> str: ...
    def get(self, key: str) -> bytes: ...


class LocalPhotoStore:
    def __init__(self, cfg: Config):
        self.root = cfg.photo_local_dir

    def put(self, key: str, blob: bytes, content_type: str) -> None:
        path = os.path.join(self.root, key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(blob)

    def get(self, key: str) -> bytes:
        with open(os.path.join(self.root, key), "rb") as f:
            return f.read()

    def url(self, key: str) -> str:
        return ""  # served through the web app


class B2PhotoStore:
    def __init__(self, cfg: Config):
        import boto3

        self.bucket = cfg.backup_bucket
        self.s3 = boto3.client("s3", endpoint_url=cfg.backup_endpoint or None,
                               aws_access_key_id=cfg.backup_key_id, aws_secret_access_key=cfg.backup_key)

    def put(self, key: str, blob: bytes, content_type: str) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=blob, ContentType=content_type)

    def get(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def url(self, key: str) -> str:
        return self.s3.generate_presigned_url("get_object", Params={"Bucket": self.bucket, "Key": key},
                                              ExpiresIn=3600)


def make_store(cfg: Config) -> Any:
    return B2PhotoStore(cfg) if cfg.backup_bucket else LocalPhotoStore(cfg)


def sign(cfg: Config, car_id: str) -> str:
    return hmac.new(cfg.link_secret.encode(), f"photos:{car_id}".encode(), hashlib.sha256).hexdigest()[:32]


def page_link(cfg: Config, car_id: str) -> str:
    return f"{cfg.public_base_url.rstrip('/')}/photos/{car_id}?sig={sign(cfg, car_id)}"


def key_for(stock: str, step_type: str, step_id: str, phase: str, n: int, content_type: str) -> str:
    ext = {"image/png": "png", "image/heic": "heic", "image/gif": "gif"}.get(content_type, "jpg")
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", f"{step_type}-{step_id}")
    return f"photos/{stock}/{safe}/{phase}/{n:03d}.{ext}"
