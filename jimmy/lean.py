"""Lean Kintone (Marc, Dec 10): Kintone gets only the fields people act on.
Everything else Jimmy tracks (location history, off-track status, days
behind, approvals, photo counts, contact dates...) is kept in Jimmy's own
database and shown on the car's Jimmy page, linked from Kintone.

`LeanStore` wraps the Kintone store. On every write it sends Kintone only
the fields switched on in the config (JIMMY_KINTONE_CAR_FIELDS and
JIMMY_KINTONE_STEP_FIELDS) and saves the rest in Jimmy's database. On every
read it puts those saved values back on the cars and steps, so the rest of
Jimmy works the same either way.

Turning a field back on later: add it in Kintone, add its name to the list.
From then on Kintone holds it; Jimmy copies its saved value across on the
next run (`backfill`) so nothing is lost.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from .kintone import _guard
from .models import Person, Snapshot

def _enc(v: Any) -> Any:
    if isinstance(v, datetime):
        return {"$dt": v.isoformat()}
    if isinstance(v, date):
        return {"$d": v.isoformat()}
    return v


def _dec(v: Any) -> Any:
    if isinstance(v, dict) and "$dt" in v:
        return datetime.fromisoformat(v["$dt"])
    if isinstance(v, dict) and "$d" in v:
        return date.fromisoformat(v["$d"])
    return v


class LeanStore:
    def __init__(self, cfg: Any, db: Any, inner: Any, files: Any = None):
        self.cfg, self.db, self.inner, self.files = cfg, db, inner, files

    def __getattr__(self, name: str) -> Any:  # lists, locations, pending_alerts, write_vendor_stats...
        return getattr(self.inner, name)

    # ---- the switch -------------------------------------------------------------
    def in_kintone(self, record: str, name: str) -> bool:
        return name in (self.cfg.kintone_car_fields if record == "car" else self.cfg.kintone_step_fields)

    def _split(self, record: str, changes: dict[str, Any]) -> tuple[dict, dict]:
        to_k = {k: v for k, v in changes.items() if self.in_kintone(record, k)}
        return to_k, {k: v for k, v in changes.items() if k not in to_k}

    def _key(self, record: str, rid: str) -> str:
        return f"shadow:{record}:{rid}"

    def saved(self, record: str, rid: str) -> dict[str, Any]:
        raw = json.loads(self.db.get(self._key(record, rid)) or "{}")
        return {k: _dec(v) for k, v in raw.items()}

    def _save(self, record: str, rid: str, changes: dict[str, Any]) -> None:
        if not changes:
            return
        key = self._key(record, rid)
        raw = json.loads(self.db.get(key) or "{}")
        raw.update({k: _enc(v) for k, v in changes.items()})
        self.db.put(key, json.dumps(raw, default=str))

    # ---- reads ------------------------------------------------------------------
    def snapshot(self) -> Snapshot:
        snap = self.inner.snapshot()
        all_saved = self.db.get_prefix("shadow:")  # one query for every car and step
        for car in snap.cars:
            self._overlay("car", car.id, car, all_saved)
            for s in car.steps:
                self._overlay("step", s.id, s, all_saved)
        return snap

    def _overlay(self, record: str, rid: str, obj: Any, all_saved: dict[str, str]) -> None:
        raw = all_saved.get(self._key(record, rid))
        if not raw:
            return
        saved = {k: _dec(v) for k, v in json.loads(raw).items()}
        moved = {}
        for k, v in saved.items():
            if not hasattr(obj, k):
                continue
            if self.in_kintone(record, k):
                moved[k] = v  # switched on since it was saved: Kintone owns it now
                if getattr(obj, k) in (None, "", 0):
                    setattr(obj, k, v)
                continue
            setattr(obj, k, v)
        if moved:
            self.backfill(record, rid, moved)

    def backfill(self, record: str, rid: str, values: dict[str, Any]) -> None:
        """A field was turned on in Kintone: copy Jimmy's saved value across once."""
        try:
            (self.inner.update_car if record == "car" else self.inner.update_step)(rid, values)
        except Exception as e:  # noqa: BLE001  (retry next run)
            self.db.log("backfill_failed", record=record, id=rid, fields=list(values), error=repr(e))
            return
        key = self._key(record, rid)
        raw = json.loads(self.db.get(key) or "{}")
        for k in values:
            raw.pop(k, None)
        self.db.put(key, json.dumps(raw))
        self.db.log("backfilled", record=record, id=rid, fields=list(values))

    # ---- writes -----------------------------------------------------------------
    def update_car(self, car_id: str, changes: dict[str, Any]) -> None:
        _guard(changes)
        to_k, keep = self._split("car", changes)
        self._save("car", car_id, keep)
        if to_k:
            self.inner.update_car(car_id, to_k)

    def update_step(self, step_id: str, changes: dict[str, Any]) -> None:
        _guard(changes)
        to_k, keep = self._split("step", changes)
        self._save("step", step_id, keep)
        if to_k:
            self.inner.update_step(step_id, to_k)

    def update_person(self, person: Person, changes: dict[str, Any]) -> None:
        self.inner.update_person(person, changes)

    def reorder_steps(self, car_id: str, step_ids: list[str]) -> None:
        self.inner.reorder_steps(car_id, step_ids)

    # a new step's own columns: these already exist in Marc's Recon Steps table
    STEP_CORE = ("type", "owner", "vendor", "notes", "status", "due", "drop_off")

    def add_step(self, car_id: str, values: dict[str, Any]) -> str:
        _guard(values)
        to_k = {k: v for k, v in values.items() if k in self.STEP_CORE or self.in_kintone("step", k)}
        sid = self.inner.add_step(car_id, to_k)
        self._save("step", sid, {k: v for k, v in values.items() if k not in to_k})
        return sid

    def add_message_log(self, row: dict[str, Any]) -> None:
        self.inner.add_message_log(row)

    def add_date_change(self, row: dict[str, Any]) -> None:
        self.inner.add_date_change(row)

    def attach_invoice(self, step_id: str, filename: str, content: bytes, content_type: str) -> None:
        if self.in_kintone("step", "invoice_file"):
            self.inner.attach_invoice(step_id, filename, content, content_type)
            return
        key = f"invoices/{step_id.replace(':', '_')}/{filename}"
        if self.files is not None:
            self.files.put(key, content, content_type)
        self._save("step", step_id, {"has_invoice_file": True})
        self.db.log("invoice_kept_in_jimmy", step_id=step_id, filename=filename, storage_key=key)
