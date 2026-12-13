"""The Inventory app's field list, shared by every field picker (Owner settings > Inventory
fields and the auction sheet's columns). Marc, Dec 13: fields must always be pickable."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from .models import Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy


def field_list(j: "Jimmy", snap: Snapshot) -> list[str]:
    """Every Inventory field an owner can pick or hide. It never goes empty once Jimmy has seen
    the fields (Marc, Dec 13): the app's form, codes on records read, codes on cars in the
    snapshot, and the last list saved in Jimmy's database."""
    raw = getattr(j, "kintone_raw", None)
    if raw is not None:
        try:
            raw.labels()
        except Exception:  # noqa: BLE001
            pass
    saved = json.loads(j.db.get("setting:field_codes") or "[]")
    codes = set(saved) | set(getattr(raw, "form_codes", []) or []) | set(getattr(raw, "codes", []) or [])
    for c in snap.cars:
        codes |= set((c.details or {}).keys())
    codes = {c for c in codes if c and not c.startswith("$")}
    if not codes and raw is not None and hasattr(raw, "probe_fields"):
        codes = set(raw.probe_fields())  # last resort: one record's field codes
    out = sorted(codes)
    if out != sorted(saved):
        j.db.put("setting:field_codes", json.dumps(out))
    return out
