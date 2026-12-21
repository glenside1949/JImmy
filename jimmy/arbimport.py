"""Bring a Kintone "Purchase ARB" report onto the Arbitration list (Marc, Dec 21: "I also have cars that we
already have a purchase arb in kintone. We need to bring in this data").

Cars > Purchase ARB > "Bring in a Kintone ARB report" (owners, managers and the Purchase ARB role). Upload the CSV Kintone exports
from the Inventory app's Purchase ARB view: one row per car, found by VIN if the file has one, else by stock
number (leading zeros don't matter). For each car:

* Not on the list yet: it's added without a text (it was already requested). Purchase ARB Requested becomes
  date submitted (so it shows as Submitted), Purchase ARB Notes the reason, Requested Adjustment the amount
  requested.
* Every other notes column in the file (Kevin ARB Notes, Inventory Review Notes ...) is added as a note,
  "Kevin ARB Notes (Kintone): ...". A note the car already has isn't added twice, so the same report can be
  uploaded again each week: only new or changed notes come in.
* Purchase ARB Completion Date, when filled, becomes date received (so it moves to Received; switch it to
  Denied on the list if nothing came back), with a note.
* Already on the list: only blanks are filled and new notes added. Nothing typed in Jimmy is overwritten,
  and a closed arbitration is not reopened.
* A car someone ignored on the Kintone ARB list is skipped (Undo under Ignored to bring it back).

Nothing is written to Kintone. Works in read-only mode. The original file is kept with the photos and each
upload is logged (event arb_import).
"""
from __future__ import annotations

import csv
import io
import re
from typing import TYPE_CHECKING, Any

from fastapi import Request

from .models import Car, Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

MAX_BYTES = 5 * 1024 * 1024
SOURCE = "Kintone ARB report"

COLS = {
    "vin": ("vin",),
    "stock": ("stock number", "stock", "stock no", "stock"),
    "on": ("purchase arb requested", "arb requested", "arbitration requested"),
    "reason": ("purchase arb notes", "arb notes", "arbitration notes"),
    "adjust": ("requested adjustment", "arb adjustment"),
    "done": ("purchase arb completion date", "arb completion date", "arb completed", "arb complete date"),
}


def _norm(s: str) -> str:
    from .purchase import norm
    return norm(s)


def _text(blob: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return blob.decode(enc)
        except UnicodeDecodeError:
            continue
    return blob.decode("utf-8", errors="replace")


def parse(blob: bytes) -> list[dict]:
    """[{vin, stock, on, reason, adjust, done, notes: [(column, text)], row}] from the report."""
    rows = list(csv.reader(io.StringIO(_text(blob))))
    if not rows:
        return []
    head = [h.strip() for h in rows[0]]
    names = [_norm(h) for h in head]
    at: dict[str, int] = {}
    for key, phrases in COLS.items():
        for ph in phrases:
            if ph in names:
                at[key] = names.index(ph)
                break
    if "vin" not in at and "stock" not in at:
        raise ValueError("there's no Stock Number or VIN column")
    if "on" not in at and "reason" not in at:
        raise ValueError("there's no Purchase ARB Requested or Purchase ARB Notes column")
    used = set(at.values())
    note_cols = [i for i, n in enumerate(names) if i not in used and re.search(r"\bnotes?\b", n)]
    out = []
    for n, r in enumerate(rows[1:], start=2):
        r = r + [""] * (len(head) - len(r))
        get = lambda k: r[at[k]].strip() if k in at else ""  # noqa: E731
        car = {k: get(k) for k in COLS}
        car["vin"] = re.sub(r"[^A-Za-z0-9]", "", car["vin"]).upper()
        if not (car["vin"] or car["stock"]):
            continue
        car["notes"] = [(head[i], r[i].strip()[:2000]) for i in note_cols if r[i].strip()]
        car["row"] = n
        if car["on"] or car["reason"] or car["adjust"] or car["done"] or car["notes"]:
            out.append(car)
    return out


def find(snap: Snapshot, vin: str, stock: str) -> Car | None:
    if vin:
        hit = next((c for c in snap.cars if re.sub(r"[^A-Za-z0-9]", "", c.vin or "").upper() == vin), None)
        if hit is not None:
            return hit
    s = (stock or "").strip().upper()
    if not s:
        return None
    hit = next((c for c in snap.cars if (c.stock or "").strip().upper() == s), None)
    if hit is None and s.lstrip("0"):
        hits = [c for c in snap.cars if (c.stock or "").strip().upper().lstrip("0") == s.lstrip("0")]
        hit = hits[0] if len(hits) == 1 else None
    return hit


def upload(j: "Jimmy", snap: Snapshot, by: str, filename: str, blob: bytes) -> str:
    from . import arbitration as A
    name = (filename or "file").strip()[:200]
    if not blob:
        return f"{name}: the file was empty."
    if len(blob) > MAX_BYTES:
        return f"{name}: too big (over 5 MB)."
    try:
        rows = parse(blob)
    except Exception as e:  # noqa: BLE001
        j.db.log("arb_import_failed", person=by, filename=name, error=repr(e)[:300])
        return (f"{name}: Jimmy couldn't read it ({str(e)[:120]}). It needs the Kintone Purchase ARB report (CSV) "
                "with Stock Number and Purchase ARB columns.")
    if not rows:
        return f"{name}: no cars with Purchase ARB info in it. Nothing changed."
    try:
        j.photo_store.put(f"arb-import/{j.now():%Y-%m-%d-%H%M%S}.csv", blob, "text/csv")  # the original, kept
    except Exception:  # noqa: BLE001  (keeping the original is a nice-to-have)
        pass
    ign = A.ignored(j)
    got = {"added": [], "updated": [], "same": []}
    missing: list[str] = []
    skipped: list[str] = []
    for r in rows:
        car = find(snap, r["vin"], r["stock"])
        label = r["stock"] or r["vin"]
        if car is None:
            missing.append(label)
            continue
        if car.id in ign:
            skipped.append(car.stock or label)
            continue
        try:
            on = A._date(r["on"])
        except ValueError:
            on = ""
        try:
            done = A._date(r["done"])
        except ValueError:
            done = ""
        try:
            adj = A._money(r["adjust"])
        except ValueError:
            adj = None
        notes = list(r["notes"])
        if r["on"] and not on:
            notes.insert(0, ("Purchase ARB Requested", r["on"]))
        if r["adjust"] and adj is None:
            notes.insert(0, ("Requested Adjustment", r["adjust"]))
        what = A.merge_kintone(j, snap, car, by, {"on": on, "adjust": adj, "reason": r["reason"], "done": done,
                                                  "notes": notes}, SOURCE)
        got[what].append(car.stock or label)
    j.db.log("arb_import", person=by, actor=by, filename=name, rows=len(rows), added=got["added"],
             updated=got["updated"], unchanged=len(got["same"]), not_found=missing, ignored=skipped)
    msg = (f"{name}: {len(rows)} cars. {len(got['added'])} added to the list"
           + (f" ({', '.join(got['added'][:20])})" if got["added"] else "")
           + f", {len(got['updated'])} already on it got new info, {len(got['same'])} unchanged.")
    if skipped:
        msg += f" Skipped {len(skipped)} you ignored ({', '.join(skipped[:10])})."
    if missing:
        msg += f" Not found in Kintone's cars: {', '.join(missing[:20])}."
    return msg + " Nobody was texted."


def card_html() -> str:
    return ("<div class=card><h3 style='margin-top:0'>Bring in a Kintone ARB report</h3><p class=muted>"
            "Export the Purchase ARB view from Kintone's Inventory app as a CSV and upload it here. Each car goes on "
            "the list with its requested date (as date submitted), ARB notes, requested adjustment, and Kevin's and "
            "review notes as notes. Cars already on the list only get blanks filled and new notes. Nobody gets a "
            "text. Upload it again any time; nothing comes in twice.</p>"
            "<form method=post action='/dashboard/arbitration/import' enctype='multipart/form-data'>"
            "<input type=file name=file accept='.csv,text/csv' required> <button>Bring it in</button></form></div>")


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    from fastapi import HTTPException
    from fastapi.responses import Response

    from . import arbitration as A

    @app.post("/dashboard/arbitration/import")
    async def arb_import(req: Request) -> Response:
        snap, u = need(req)
        if not (A.can_edit(u.person) or A.handles(j, u.person)):
            raise HTTPException(403)
        data = await req.form()
        msgs = []
        for k, v in data.multi_items():
            if k == "file" and hasattr(v, "read"):
                blob = await v.read()
                if blob:
                    msgs.append(upload(j, snap, u.name, v.filename or "file", blob))
        edited(u, "arbitration_import", {"files": str(len(msgs))}, req)
        return go("/dashboard/arbitration", " ".join(msgs) or "Pick a file first.")
