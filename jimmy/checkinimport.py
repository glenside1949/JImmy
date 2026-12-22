"""Old Kintone check-ins, imported from an Inventory export (Marc, Dec 17: "If I give you a list like
this can you import all of the check in notes along with all these fields? ... All should be on the
check in inspection. These should only be on the Arbitration task: Purchase ARB Notes, Requested
Adjustment, Purchase ARB Requested").

Page: Settings > Kintone & Jimmy Lists > "Import old check-ins" (/dashboard/checkin-import), owners.
Upload the Inventory CSV that Kintone exports (one row per recon step row, "New record flag" = * on
a car's first row). Jimmy keeps, per VIN:

* every car field in the file (Check In Date, CR Date, CR, Inventory Review Notes, Vehicle Location,
  Red / Green Light + notes, Factory Warranty Remaining, Last Service Date, Pre-Existing Conditions,
  Carfax Notes, Check In Notes, Purchase ARB Requested, Purchase ARB Notes, Requested Adjustment,
  and any other column the export has),
* the car's recon step rows as they were (Owner, Type, Vendor, Drop Off, Due, Date Completed, Notes,
  Status, Estimate ... Pay By), for the record. They are NOT added as new steps: those rows are the
  same Recon Steps table Jimmy already reads live.

Where it shows (Marc, Dec 17: "I don't think all fields should be on the check-in. It should show the
history before. Then the arb fields are on the arb task list view"):
* "History before Jimmy", read only and kept apart from today's Kintone purchase info: on the check-in
  inspection form, on the car's Inspections block ("Check-in inspection: Imported", with "Re-do this
  check-in in Jimmy" for inspectors) and at the bottom of the car page's Purchase info card.
* The three ARB fields show only with arbitration: the car's Arbitration card and the "Kintone says
  ARB requested" list on Office > Purchase ARB, where "Add to the list" carries the requested date (as
  date submitted), the notes and the requested adjustment (as amount requested).
* Board cards say "Imported check-in" until a check-in is done in Jimmy.

Rules:
* The import never changes today's purchase info; only the ARB fields fill in where Kintone's are blank.
* A car with a Check In Date or Check In Notes counts as checked in ("checked in before Jimmy"), so
  it is not "waiting for check-in inspection".
* Uploading a newer export replaces that VIN's saved copy; VINs not in the new file are kept.
* Nothing is written to Kintone. Works in read-only mode. Saved in Jimmy's database (kv "kci:<VIN>"),
  so it's in the nightly backup; each upload is logged (event checkin_import).
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request

from .models import Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

PREFIX = "kci:"
LAST = "checkin_import:last"
MAX_BYTES = 20 * 1024 * 1024

# export column (normalized, see purchase.norm) -> the purchase item it fills
MAP = {
    "red green light": "light", "red light": "light", "green light": "light",
    "red green light notes": "light_notes", "light notes": "light_notes",
    "cr": "cr_score", "incoming cr": "cr_score", "cr score": "cr_score",
    "cr date": "cr_date",
    "carfax notes": "carfax_notes",
    "last service date": "last_service", "last service": "last_service",
    "est processing time": "est_processing",
    "checkin notes": "checkin_notes",
    "preexisting conditions": "pre_existing",
    "purchase arb requested": "arb_requested", "arb requested": "arb_requested",
    "purchase arb notes": "arb_notes", "arb notes": "arb_notes",
    "requested adjustment": "arb_adjust",
    "checkin date": "checkin_date",
    "inventory review notes": "review_notes",
    "vehicle location": "kintone_location",
    "factory warranty remaining": "warranty",
}
DATES = ("cr_date", "checkin_date", "last_service")
ARB_KEYS = ("arb_requested", "arb_notes", "arb_adjust")
# old CR and Carfax info used as the car's purchase info where Kintone's is blank (Marc, Dec 18: "There are
# Carfax, CR and we want to use the old info if we can"), marked "old Kintone" where shown
USE_KEYS = ("cr_score", "cr_date", "carfax_notes", "last_service")
# columns that only identify the car
IDS = {"new record flag", "record number", "status", "vin", "stock number", "stock", "miles", "color", "colour",
       "year", "make", "model", "model trim"}
# the Recon Steps table's columns
STEP_COLS = {"owner", "type", "vendor", "drop off", "due", "date completed", "notes", "status", "estimate",
             "estimate status", "approved estimate", "photos link", "ready to pay", "pay by"}
STEP_SHOW = ("Type", "Vendor", "Owner", "Status", "Drop Off", "Due", "Date Completed", "Estimate", "Approved Estimate",
             "Ready To Pay", "Pay By", "Notes")


def _norm(s: str) -> str:
    from .purchase import norm
    return norm(s)


def _vin(s: Any) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(s or "")).upper()


def _iso(v: str) -> str:
    """'08/25/2026' -> '2026-08-25'; anything else unchanged."""
    v = (v or "").strip()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$", v)
    if not m:
        return v
    y = int(m.group(3))
    try:
        return date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return v


# ---- reading the export -----------------------------------------------------------------------
def _text(blob: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return blob.decode(enc)
        except UnicodeDecodeError:
            continue
    return blob.decode("utf-8", errors="replace")


def _step_block(head: list[str]) -> set[int]:
    """Indexes of the Recon Steps table's columns: the run of step-like headers around Vendor."""
    names = [_norm(h) for h in head]
    if "vendor" not in names:
        return set()
    i = names.index("vendor")
    lo = hi = i
    while lo - 1 >= 0 and names[lo - 1] in STEP_COLS:
        lo -= 1
    while hi + 1 < len(names) and names[hi + 1] in STEP_COLS:
        hi += 1
    return set(range(lo, hi + 1))


def parse(blob: bytes) -> list[dict]:
    """The cars in a Kintone Inventory export: [{vin, stock, fields, extra, steps}]."""
    rows = list(csv.reader(io.StringIO(_text(blob))))
    if not rows:
        return []
    head = [h.strip() for h in rows[0]]
    names = [_norm(h) for h in head]
    if "vin" not in names:
        raise ValueError("there's no VIN column")
    iv = names.index("vin")
    istock = names.index("stock number") if "stock number" in names else names.index("stock") if "stock" in names else -1
    iflag = names.index("new record flag") if "new record flag" in names else -1
    steps_at = _step_block(head)
    cars: list[dict] = []
    cur: dict | None = None
    for r in rows[1:]:
        r = r + [""] * (len(head) - len(r))
        if not any(x.strip() for x in r):
            continue
        vin = _vin(r[iv])
        new = (r[iflag].strip() == "*") if iflag >= 0 else (cur is None or vin != cur["vin"])
        if new or cur is None:
            if not vin:
                cur = None
                continue
            cur = {"vin": vin, "stock": r[istock].strip() if istock >= 0 else "", "fields": {}, "extra": {}, "steps": []}
            cars.append(cur)
            for i, (h, n) in enumerate(zip(head, names)):
                if i in steps_at or n in IDS or not h:
                    continue
                v = r[i].strip("\r\n ") if n == "preexisting conditions" else r[i].strip()
                if not v:
                    continue
                key = MAP.get(n)
                if key:
                    cur["fields"].setdefault(key, _iso(v) if key in DATES else v[:4000])
                else:
                    cur["extra"].setdefault(h, v[:2000])
        if steps_at:
            st = {head[i]: r[i].strip()[:1000] for i in sorted(steps_at) if r[i].strip()}
            if any(k.lower() != "status" for k in st):  # a row with only "Not scheduled" is an empty table row
                cur["steps"].append(st)
    return cars


# ---- saving -----------------------------------------------------------------------------------
def saved(j: "Jimmy") -> dict[str, dict]:
    return {k[len(PREFIX):]: json.loads(v) for k, v in j.db.get_prefix(PREFIX).items() if v}


def upload(j: "Jimmy", snap: Snapshot, by: str, filename: str, blob: bytes) -> str:
    name = (filename or "file").strip()[:200]
    if not blob:
        return f"{name}: the file was empty."
    if len(blob) > MAX_BYTES:
        return f"{name}: too big (over 20 MB)."
    try:
        cars = parse(blob)
    except Exception as e:  # noqa: BLE001
        j.db.log("checkin_import_failed", person=by, filename=name, error=repr(e)[:300])
        return f"{name}: Jimmy couldn't read it ({str(e)[:120]}). It needs the Kintone Inventory export (CSV) with a VIN column."
    if not cars:
        return f"{name}: no cars found in it. Nothing changed."
    try:
        j.photo_store.put(f"checkin-import/{j.now():%Y-%m-%d-%H%M%S}.csv", blob, "text/csv")  # the original, kept
    except Exception:  # noqa: BLE001  (keeping the original is a nice-to-have)
        pass
    have = saved(j)
    known = {_vin(c.vin): c for c in snap.cars}
    on, added, changed, same = j.now().isoformat(), 0, 0, 0
    for c in cars:
        rec = {k: c[k] for k in ("vin", "stock", "fields", "extra", "steps")}
        old = have.get(c["vin"])
        if old and {k: old.get(k) for k in rec} == rec:
            same += 1
            continue
        added, changed = (added + 1, changed) if old is None else (added, changed + 1)
        j.db.put(PREFIX + c["vin"], json.dumps({**rec, "file": name, "on": on, "by": by}))
    checked = sum(1 for c in cars if c["fields"].get("checkin_date") or c["fields"].get("checkin_notes"))
    arb = sum(1 for c in cars if c["fields"].get("arb_requested"))
    missing = [c["stock"] or c["vin"] for c in cars if c["vin"] not in known]
    summary = {"file": name, "on": on, "by": by, "cars": len(cars), "added": added, "changed": changed,
               "same": same, "checked_in": checked, "arb": arb, "not_in_kintone": missing[:200]}
    j.db.put(LAST, json.dumps(summary))
    j.db.log("checkin_import", person=by, actor=by, filename=name, cars=len(cars), added=added, changed=changed,
             unchanged=same, checked_in=checked, arb=arb, not_in_kintone=len(missing))
    msg = (f"{name}: {len(cars)} cars. {added} new, {changed} updated, {same} unchanged. "
           f"{checked} have an old check-in; {arb} have Purchase ARB requested.")
    return msg + (f" {len(missing)} VINs aren't in Kintone now (kept anyway)." if missing else "")


# ---- putting it on the cars (every read) ------------------------------------------------------------
def apply(db: Any, snap: Snapshot) -> Snapshot:
    """Keep each car's imported copy as its "history before Jimmy" (car.purchase["history"]), fill only the
    three Purchase ARB fields where Kintone's are blank (they show with arbitration), and count a car with an
    old check-in as checked in. One query. (Marc, Dec 17: "I don't think all fields should be on the check-in.
    It should show the history before. Then the arb fields are on the arb task list view.")"""
    raw = db.get_prefix(PREFIX)
    if not raw:
        live_locations(db, snap)
        return snap
    for car in snap.cars:
        v = raw.get(PREFIX + _vin(car.vin))
        if not v:
            continue
        try:
            rec = json.loads(v)
        except ValueError:
            continue
        p = dict(car.purchase or {})
        for k in ARB_KEYS:
            val = (rec.get("fields") or {}).get(k)
            if val and not p.get(k):
                p[k] = val
        used = [k for k in USE_KEYS if (rec.get("fields") or {}).get(k) and not p.get(k)]
        for k in used:
            p[k] = rec["fields"][k]
        if used:
            p["from_old"] = used
        p["history"] = {"fields": {k: x for k, x in (rec.get("fields") or {}).items() if k not in ARB_KEYS},
                        "extra": rec.get("extra") or {}, "steps": rec.get("steps") or [],
                        "on": str(rec.get("on", ""))[:10]}
        car.purchase = p
        f = rec.get("fields") or {}
        if not car.checkin_inspection and (f.get("checkin_date") or f.get("checkin_notes")):
            when = _fmt(f.get("checkin_date", ""))
            car.checkin_inspection = f"{IMPORTED} (Kintone{', ' + when if when else ''})"
    live_locations(db, snap)
    return snap


KEY_LOC = "setting:kintone_locations"  # "0" = an owner turned off using Kintone's Vehicle Location


def locations_on(db: Any) -> bool:
    """On unless an owner turned it off (Marc, Dec 20: "Just push it through")."""
    return db.get(KEY_LOC) != "0"


def kintone_location(car: Any) -> str:
    """Kintone's Vehicle Location now (read through the API), else the imported export's."""
    p = car.purchase or {}
    return str(p.get("kintone_location") or ((p.get("history") or {}).get("fields") or {}).get("kintone_location") or "")


def live_locations(db: Any, snap: Snapshot) -> None:
    """Every car, every read: Kintone's Vehicle Location where Jimmy has none (if on), and a car checked in
    in Kintone (Check In Date, Check In Notes or Check In Photos filled there now) counts as checked in, so
    it never shows as needing a check-in in Jimmy (Marc, Dec 20)."""
    loc = locations_on(db)
    for car in snap.cars:
        if loc:
            _location(snap, car, kintone_location(car))
        p = car.purchase or {}
        if not car.checkin_inspection and (p.get("checkin_date") or p.get("checkin_notes") or p.get("checkin_photos")):
            when = _fmt(str(p.get("checkin_date") or ""))
            car.checkin_inspection = f"{IMPORTED} (Kintone{', ' + when if when else ''})"


def location_preview(snap: Snapshot) -> list[tuple[Any, str, tuple[str, str] | None]]:
    """(car, Kintone's Vehicle Location, what Jimmy would use or None) for every car Jimmy has no real
    location for: what turning it on would do."""
    from .models import SOLD
    out = []
    for car in snap.cars:
        if car.status == SOLD:
            continue
        if (car.current_location or "") not in ("", "Unknown") and car.location_source != IMPORT_SOURCE:
            continue
        if (car.location_source or "") not in ("", "no report yet", IMPORT_SOURCE):
            continue
        t = kintone_location(car)
        if t:
            out.append((car, t, location_for(snap, t)))
    return out


SKIP_LOC = {"sold", "unknown", "other please list", "other", "dispatched", "none", "n a"}
LOT_WORDS = ("glenside", "vw ", "storage", "lot")
IMPORT_SOURCE = "Kintone import"


def location_for(snap: Snapshot, text: str) -> tuple[str, str] | None:
    """Kintone's Vehicle Location -> (Jimmy location, location type), or None to skip it (Marc, Dec 20:
    "I want to import the locations"). A vendor in the Jimmy Lists sheet = At vendor; MAA = Auction;
    Glenside / VW / storage = Lot; any other named place = At vendor (they're body shops and mechanics)."""
    from .models import LOC_AUCTION, LOC_LOT, LOC_TRANSIT, LOC_VENDOR
    t = (text or "").strip()
    n = _norm(t)
    if not n or n in SKIP_LOC:
        return None
    if n.split()[0] == "maa" or "manheim auto auction" in n:
        return t, LOC_AUCTION
    if "transit" in n:
        return "In transit", LOC_TRANSIT
    for v in snap.vendors:
        vn = _norm(v.name)
        if vn and (vn == n or vn in n or n in vn):
            return v.name, LOC_VENDOR
    from .carmap import close_name
    near = close_name(t, [v.name for v in snap.vendors])  # "South Hampton Collision" = Southampton Collision
    if near:
        return near, LOC_VENDOR
    if any(w in n + " " for w in LOT_WORDS):
        return t, LOC_LOT
    return t, LOC_VENDOR


def _location(snap: Snapshot, car: Any, text: str) -> None:
    """Use the imported location only where Jimmy has no real one: blank, or the "Unknown" Jimmy sets when
    nobody has reported one. A move reported in Jimmy (or a step At vendor) always wins. Read only:
    nothing is written, so it works in read-only mode."""
    from .models import SOLD
    if car.status == SOLD or (car.current_location or "") not in ("", "Unknown"):
        return
    if (car.location_source or "") not in ("", "no report yet", IMPORT_SOURCE):
        return
    got = location_for(snap, text)
    if got:
        car.current_location, car.location_type = got
        car.location_source = IMPORT_SOURCE


def _fmt(v: str) -> str:
    try:
        d = date.fromisoformat((v or "")[:10])
    except ValueError:
        return v or ""
    return f"{d.month}/{d.day}/{d.year}"


IMPORTED = "Checked in before Jimmy"


def is_imported(car: Any) -> bool:
    """Checked in only by the imported Kintone export, not yet through Jimmy's check-in (Marc, Dec 17:
    "label that card as imported vs the new process"). A Jimmy check-in replaces the text, so the label goes."""
    return (car.checkin_inspection or "").startswith(IMPORTED)


TAG = "<span class='tg blu' title='Check-in imported from the old Kintone records, not done in Jimmy'>Imported check-in</span>"


def old_checkin(car: Any) -> bool:
    f = ((car.purchase or {}).get("history") or {}).get("fields") or {}
    return bool(f.get("checkin_date") or f.get("checkin_notes")) or is_imported(car)


# ---- showing the old steps and extra fields (used by purchase.section) ----------------------------
def steps_html(steps: list[dict]) -> str:
    if not steps:
        return ""
    cols = [c for c in STEP_SHOW if any(s.get(c) for s in steps)]
    cols += sorted({k for s in steps for k in s} - set(cols))
    th = "".join(f"<th>{escape(c)}</th>" for c in cols)
    trs = "".join("<tr>" + "".join(f"<td>{escape(s.get(c, ''))}</td>" for c in cols) + "</tr>" for s in steps)
    return (f"<div style='overflow-x:auto'><table class=oldsteps><tr>{th}</tr>{trs}</table></div>")


LABELS = [("checkin_date", "Check-in date"), ("checkin_notes", "Check-in notes"), ("review_notes", "Inventory review notes"),
          ("kintone_location", "Vehicle location"), ("light", "Red / Green Light"), ("light_notes", "Light notes"),
          ("cr_score", "CR"), ("cr_date", "CR date"), ("pre_existing", "Pre-existing conditions"),
          ("carfax_notes", "Carfax notes"), ("last_service", "Last service"), ("warranty", "Factory warranty remaining"),
          ("est_processing", "Est processing time")]


def history_html(car: Any, open_: bool = False) -> str:
    """The car's history before Jimmy, read only, from the imported Kintone export (no ARB fields)."""
    from .purchase import _date, light_badge, pre_list
    h = (car.purchase or {}).get("history")
    if not h:
        return ""
    f = h.get("fields") or {}
    rows = []
    for k, lbl in LABELS:
        v = f.get(k)
        if not v:
            continue
        if k in DATES:
            v = escape(_date(v))
        elif k == "light":
            v = light_badge(v)
        elif k == "pre_existing":
            v = pre_list(v) or escape(v)
        else:
            v = f"<span style='white-space:pre-wrap'>{escape(v)}</span>"
        rows.append((lbl, v))
    rows += [(k, f"<span style='white-space:pre-wrap'>{escape(str(v))}</span>") for k, v in (h.get("extra") or {}).items()]
    kv = "".join(f"<b>{escape(a)}</b><span>{b}</span>" for a, b in rows)
    steps = h.get("steps") or []
    st = (f"<div style='margin-top:8px'><b style='font-size:14px;color:#555'>Recon steps then ({len(steps)})</b>"
          f"{steps_html(steps)}</div>") if steps else ""
    when = f" (imported {escape(_date(h['on']))})" if h.get("on") else ""
    return (f"<details class=pi{' open' if open_ else ''} style='background:#f3f6fb;border-radius:8px;padding:8px;"
            f"margin:6px 0 10px'><summary style='cursor:pointer;font-weight:600'>History before Jimmy{when}</summary>"
            f"<div class=muted style='margin:4px 0'>From the old Kintone records, as they were. Read only.</div>"
            f"<div class=kv>{kv}</div>{st}</details>")


# ---- page -------------------------------------------------------------------------------------------
CSS = (".kci td,.kci th{padding:6px 8px;border-bottom:1px solid #eee;text-align:left;font-size:14px;vertical-align:top}"
       ".kci .muted{color:#666}")


def render_body(j: "Jimmy", snap: Snapshot, flash: str) -> str:
    last = json.loads(j.db.get(LAST) or "{}")
    have = saved(j)
    cars_by_vin = {_vin(c.vin): c for c in snap.cars}
    on_cars = [cars_by_vin[v] for v in have if v in cars_by_vin]
    checked = sum(1 for c in on_cars if old_checkin(c))
    h = [f"<style>{CSS}</style><div class=kci>"]
    if flash:
        h.append(f"<p class=flash>{escape(flash)}</p>")
    h.append("<div class=card><p style='margin-top:0'>Upload the <b>Inventory export from Kintone</b> (CSV). Jimmy keeps "
             "each car's check-in fields (Check In Date, CR Date and CR, Inventory Review Notes, Vehicle Location, "
             "Red / Green Light and notes, Factory Warranty Remaining, Last Service Date, Pre-Existing Conditions, "
             "Carfax Notes, Check In Notes) and its recon step rows, and shows them as a read-only <b>History before Jimmy</b> on the check-in "
             "inspection and the car page. "
             "Purchase ARB Requested, Purchase ARB Notes and Requested Adjustment show only with arbitration "
             "(the car's Arbitration card and Office &gt; Purchase ARB).</p>"
             "<p class=muted>The history stays after Kintone is cleaned up. A car with a check-in date or notes counts as "
             "checked in and is marked \"Imported check-in\" until someone re-does its check-in in Jimmy. "
             "Nothing is written to Kintone. Uploading a newer export updates those cars.</p>"
             "<form method=post action='/dashboard/checkin-import/upload' enctype='multipart/form-data'>"
             "<input type=file name=file accept='.csv,text/csv' required> <button>Import</button></form></div>")
    h.append(f"<div class=card><h3 style='margin-top:0'>Saved now</h3><p><b>{len(have)}</b> cars imported; "
             f"<b>{len(on_cars)}</b> of them are in Kintone today, <b>{checked}</b> checked in before Jimmy.</p>")
    if last:
        miss = last.get("not_in_kintone") or []
        h.append(f"<p class=muted>Last upload: {escape(last.get('file', ''))} by {escape(last.get('by', ''))} on "
                 f"{escape(_fmt(str(last.get('on', ''))[:10]))}: {last.get('cars', 0)} cars, {last.get('added', 0)} new, "
                 f"{last.get('changed', 0)} updated, {last.get('same', 0)} unchanged.</p>")
        if miss:
            h.append(f"<details><summary>{len(miss)} in that file aren't in Kintone now</summary><p class=muted>"
                     f"{escape(', '.join(miss))}</p></details>")
    h.append("</div>")
    h.append(locations_card(snap, locations_on(j.db)))
    h.append("</div>")
    return "".join(h)


def locations_card(snap: Snapshot, on: bool) -> str:
    rows = location_preview(snap)
    use = [(c, t, g) for c, t, g in rows if g]
    skip = [(c, t) for c, t, g in rows if not g]
    trs = "".join(f"<tr><td>{escape(c.stock)}</td><td>{escape(' '.join(x for x in (c.year, c.make, c.model) if x))}</td>"
                  f"<td>{escape(t)}</td><td>{escape(g[0])}</td><td>{escape(g[1])}</td></tr>" for c, t, g in use)
    sk = (f"<p class=muted>Skipped ({len(skip)}): " + escape(", ".join(f"{c.stock} ({t})" for c, t in skip))
          + "</p>") if skip else ""
    btn = ("<input type=hidden name=on value=0><button class=sec>Stop using Kintone locations</button>" if on else
           f"<input type=hidden name=on value=1><button>Use these {len(use)} locations</button>")
    return (f"<div class=card id=locations><h3 style='margin-top:0'>Car locations from Kintone: "
            f"{'<span class=tag>On</span>' if on else 'not used yet'}</h3>"
            "<p class=muted>Jimmy reads each car's Vehicle Location from Kintone (and, for older cars, from the imported "
            "export). These cars have no location in Jimmy yet. Once you turn it on, Jimmy shows these locations on the "
            "board, map and car pages. A move someone reports in Jimmy, or a step at a vendor, always wins. Nothing is "
            "written to Kintone, and it works in read-only mode. SOLD, UNKNOWN and \"Other\" are skipped.</p>"
            + (f"<div style='overflow-x:auto'><table><tr><th>Stock</th><th>Car</th><th>Kintone says</th><th>Jimmy shows</th>"
               f"<th>Type</th></tr>{trs}</table></div>" if trs else "<p>No cars to fill in.</p>") + sk
            + f"<form method=post action='/dashboard/checkin-import/locations'>{btn}</form></div>")


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Settings > Kintone & Jimmy Lists > Import old check-ins (owners)."""
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import adapt, page

    @app.get("/dashboard/checkin-import", response_class=HTMLResponse)
    def kci_get(req: Request, msg: str = "") -> str:
        snap, u = need(req, owner=True)
        return adapt(j, page("Import old check-ins", "Glenside Auto Sales · from a Kintone Inventory export",
                             render_body(j, snap, msg)), u, "/settings")

    @app.post("/dashboard/checkin-import/upload")
    async def kci_upload(req: Request) -> Response:
        snap, u = need(req, owner=True)
        data = await req.form()
        msgs = []
        for k, v in data.multi_items():
            if k == "file" and hasattr(v, "read"):
                blob = await v.read()
                if blob:
                    msgs.append(upload(j, snap, u.name, v.filename or "file", blob))
        edited(u, "checkin_import", {"files": str(len(msgs))}, req)
        return go("/dashboard/checkin-import", " ".join(msgs) or "Pick a file first.")

    @app.post("/dashboard/checkin-import/locations")
    async def kci_locations(req: Request) -> Response:
        snap, u = need(req, owner=True)
        on = (await req.form()).get("on") == "1"
        n = len([1 for _c, _t, g in location_preview(snap) if g])
        j.db.put(KEY_LOC, "1" if on else "0")
        j.db.log("kintone_locations", person=u.name, actor=u.name, on=on, cars=n)
        edited(u, "checkin_import", {"locations": "on" if on else "off"}, req)
        return go("/dashboard/checkin-import", f"Using Kintone's Vehicle Location for {n} cars." if on
                  else "Stopped using Kintone locations.")
