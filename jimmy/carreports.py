"""Carfax and condition reports from Google Drive (Marc, Dec 22: "We need to automatically bring in the carfax and
condition reports from our google drive then digest them").

Every hour (python -m jimmy.cli run, or "Check now" on the page) Jimmy lists the two Drive folders, matches each new
PDF to a car by the VIN in its name, has Claude read it, and fills in the car page and the check-in form:

* Condition report: the damage rows ("Part<tab>Problem"), by the rules in docs/condition-report-prompt.md (Marc's
  prompt), the grade, the light, announcements, and anything serious. The number of rows is checked against the counts
  printed on the report when it has them.
* Carfax: a short note (damage, owners, title, recalls, warranty, service) and the last service date.

Rules
* Kintone always wins. A report only fills what's blank on the car (after the old Kintone import, checkinimport.py),
  and the page says it came from the report. The overlay is kv "carrep:<car id>", applied to every snapshot (apply()).
* Only cars in stock are read, newest file per car and kind, and the same file is never paid for twice (md5). A
  file dated long before we bought the car belongs to an earlier time we owned it, and is left alone.
* A file with no car waits, checked again free each hour; a person can type the stock number instead.
* The VIN inside the report must match the car's, else nothing is filled in and a person is asked.
* A report with no condition section (Garden Spot's sale listing) says so. It never reads as "no damage".
* Office > Carfax & CRs shows what needs a look, as one item on the daily list of whoever has the Carfax & CRs role.
* Every car in stock with no Carfax or no condition report is on that same list (Marc, Dec 22: "When a car comes in it
  immediately needs a carfax and CR. These should be assigned a permission ... Any car without the carfax and cr should be
  on that list"). One item covers them all, newly bought cars first. It clears itself as the reports arrive, or a person
  marks a report not available. New cars also send one text for all of them, at most every TELL_HOURS; the cars that were
  already here when this started never do.
* Writing into Kintone is a switch in Settings, OFF until an owner turns it on: blank fields only, and never a condition
  report whose row count didn't check out unless a person has looked at it.

Setup: share both folders with Jimmy's Google address (sheetsetup.key_info) as Viewer, and turn on the Google Drive API
in the same Google project as the Sheets key. Jimmy only ever reads Drive.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select, update

from .db import metadata
from .models import IN_STOCK, PENDING
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Snapshot

CR, CARFAX = "cr", "carfax"
KINDS = (CARFAX, CR)
NAME = {CR: "Condition report", CARFAX: "Carfax"}
FOLDER = {CARFAX: "1BdIOMzzj9C8fs7di9BHu9kmBAe7vp_ge", CR: "1VH141JYQlyZvgjPOVUXrqRJEti6pzrr9"}  # Marc, Dec 22
FOLDER_URL = "https://drive.google.com/drive/folders/"

PREFIX = "carrep:"  # + car id -> what the car's newest reports say, ready for apply()
K_STATE = "carreports:state"  # the last check: {"at", "error", "ok_at", "read", ...}
K_LOCK = "carreports:lock"
KEY_FOLDER = "setting:carreports:folder:"  # + kind
ROLE = "Carfax & CRs"  # Settings > People: who gets the cars missing a report (roles.py)
NA = "carna:"  # + car id -> {"carfax": {"by", "at"}, "cr": ...}: a person said that report isn't available
K_KNOWN = "carreports:known"  # {car id: the day Jimmy first saw it in stock, "" = here before this started}
K_UNTOLD = "carreports:untold"  # new cars not in a text yet
K_TOLD = "carreports:told_at"
KEY_WRITE = "setting:carreports:kintone"  # "1" = write into blank Kintone fields
KEY_CAP = "setting:carreports:cap"
DEFAULT_CAP = 100  # dollars a month on reading reports

PER_RUN = 40  # reports read in one check; the rest wait for the next hour
MAX_BYTES = 20 * 1024 * 1024
BEFORE_DAYS = 45  # a report can be this much older than the purchase and still be for it
RECENT_DAYS = 45  # an unmatched file older than this isn't shown as waiting
TRIES = 3
LOCK_MIN = 45
NEW_DAYS = 7  # a car is marked New this long after it was bought or first showed up
TELL_HOURS = 2  # at most one "new cars" text in this many hours
PRICE = {"opus": (4.0, 20.0), "sonnet": (2.0, 10.0), "haiku": (0.5, 2.5)}  # dollars per million tokens in / out

# new -> (waiting for a car | old, from before we bought it | read | replaced by a newer file | wrong car | failed | ignored)
NEW, WAITING, OLD, READ, REPLACED, WRONG, FAILED, IGNORED = (
    "new", "waiting", "old", "read", "replaced", "wrong", "failed", "ignored")

car_reports = Table(
    "car_reports", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True)),
    Column("kind", String(12)),
    Column("drive_id", String(120), unique=True, index=True),
    Column("name", String(400)),
    Column("modified", DateTime(timezone=True)),  # when it was put in the folder, or last changed there
    Column("size", Integer),
    Column("md5", String(64)),
    Column("status", String(12), index=True),
    Column("vin", String(32)),  # from the file name, or from the text inside it
    Column("car_id", String(64), index=True),
    Column("by_hand", String(120)),  # who picked the car, when a person did
    Column("storage_key", String(200)),
    Column("reading", Text),  # JSON, as read
    Column("flags", Text),  # JSON list of things to look at
    Column("checked_by", String(120)),
    Column("checked_at", DateTime(timezone=True)),
    Column("tries", Integer),
    Column("error", String(400)),
    Column("read_at", DateTime(timezone=True)),
    Column("cost", Float),  # dollars, from the tokens used
)

VIN_RE = re.compile(r"(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])")
PART_RE = re.compile(r"(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{2,12}\d{4}(?![A-Z0-9])")


# ---- Google Drive ------------------------------------------------------------------------------
class DriveProblem(Exception):
    """Something a person has to fix; the text says what, in plain words."""


class Drive:
    """Drive API v3, read only, with the service account Jimmy already uses for the Jimmy Lists sheet."""

    def __init__(self, cfg: Any, client: Any = None):
        import httpx
        from google.auth.transport.requests import Request as GRequest
        from google.oauth2 import service_account
        self._creds = service_account.Credentials.from_service_account_info(
            json.loads(cfg.google_service_account_json), scopes=["https://www.googleapis.com/auth/drive.readonly"])
        self._Request, self._lock = GRequest, threading.Lock()
        self.http = client or httpx.Client(base_url="https://www.googleapis.com/drive/v3", timeout=60)

    def _get(self, path: str, **params: Any) -> Any:
        with self._lock:
            if not self._creds.valid:
                self._creds.refresh(self._Request())
        r = self.http.get(path, params={"supportsAllDrives": "true", **params},
                          headers={"Authorization": f"Bearer {self._creds.token}"})
        r.raise_for_status()
        return r

    def folder_name(self, folder: str) -> str:
        return str(self._get(f"/files/{folder}", fields="id,name,mimeType").json().get("name", ""))

    def files(self, folder: str) -> list[dict]:
        out: list[dict] = []
        token = None
        while True:
            d = self._get("/files", q=f"'{folder}' in parents and trashed = false", pageSize=1000,
                          includeItemsFromAllDrives="true",
                          fields="nextPageToken,files(id,name,mimeType,createdTime,modifiedTime,size,md5Checksum)",
                          **({"pageToken": token} if token else {})).json()
            out += d.get("files", [])
            token = d.get("nextPageToken")
            if not token:
                return out

    def download(self, file_id: str) -> bytes:
        return self._get(f"/files/{file_id}", alt="media").content


def _drive(j: "Jimmy") -> Any:
    from .sheetsetup import key_info
    d = getattr(j, "drive", None)  # tests and the sample site put their own here
    if d is not None:
        return d
    _email, bad = key_info(j.cfg)
    if bad:
        raise DriveProblem(bad)
    return Drive(j.cfg)


def _google_says(j: "Jimmy", e: Exception, kind: str) -> str:
    import httpx

    from .sheetsetup import key_info
    email = key_info(j.cfg)[0] or "Jimmy's Google address"
    if isinstance(e, httpx.HTTPStatusError):
        body, code = e.response.text[:2000], e.response.status_code
        if code == 403 and re.search(r"accessNotConfigured|SERVICE_DISABLED|has not been used in project", body):
            return ("The Google Drive API is turned off in Jimmy's Google project. Open "
                    "console.cloud.google.com/apis/library/drive.googleapis.com, pick that project and press Enable.")
        if code in (403, 404):
            return f"Jimmy can't open the {NAME[kind]} folder. Share it with {email} as Viewer."
        return f"Google answered {code} for the {NAME[kind]} folder. Jimmy tries again next hour."
    if "RefreshError" in e.__class__.__name__:
        return "Google turned down Jimmy's key. See Settings > Kintone & Jimmy Lists > Jimmy Lists sheet."
    return f"Jimmy couldn't reach Google just now ({e.__class__.__name__}). It tries again next hour."


def folder_id(j: "Jimmy", kind: str) -> str:
    return j.db.get(KEY_FOLDER + kind) or FOLDER[kind]


# ---- matching a file to its car -------------------------------------------------------------------
def name_vin(name: str) -> str:
    """The VIN in a file name, or the last characters of one ('Condition_Report_Z900294.pdf' -> 'Z900294')."""
    up = re.sub(r"_COMPRESSED|\.PDF$", " ", name.upper())
    m = [v for v in VIN_RE.findall(up) if re.search(r"\d", v)]
    if m:
        return m[-1]
    m = PART_RE.findall(up)
    return m[-1] if m else ""


def text_vin(blob: bytes, cars: list["Car"]) -> str:
    """The VIN printed inside a PDF, read here for free. Only one of our own cars' VINs counts."""
    try:
        from pypdf import PdfReader
        pages = PdfReader(io.BytesIO(blob)).pages
        text = " ".join((pages[i].extract_text() or "") for i in range(min(4, len(pages)))).upper()
    except Exception:  # noqa: BLE001  (a scan or a broken PDF: a person picks the car)
        return ""
    ours = {c.vin.upper() for c in cars if len(c.vin or "") == 17}
    hits = {v for v in VIN_RE.findall(text) if v in ours}
    return hits.pop() if len(hits) == 1 else ""


def _active(snap: "Snapshot") -> list["Car"]:
    return [c for c in snap.cars if c.status in (IN_STOCK, PENDING) and c.vin]


def find_car(cars: list["Car"], vin: str) -> "Car | None":
    vin = (vin or "").upper()
    if len(vin) < 6:
        return None
    hits = [c for c in cars if c.vin.upper() == vin] if len(vin) == 17 else [c for c in cars if c.vin.upper().endswith(vin)]
    if len(vin) < 17 and len({c.vin for c in hits}) > 1:
        return None
    return max(hits, key=lambda c: c.purchase_date or date.min) if hits else None


def _utc(v: Any) -> datetime | None:
    if isinstance(v, str):
        try:
            v = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    if v is None:
        return None
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


# ---- the table ------------------------------------------------------------------------------------
def rows(j: "Jimmy", *where: Any) -> list[dict]:
    with j.db.engine.begin() as c:
        out = [dict(r._mapping) for r in c.execute(select(car_reports).where(*where).order_by(car_reports.c.id))]
    for r in out:
        r["modified"], r["read_at"] = _utc(r["modified"]), _utc(r["read_at"])
        r["reading"] = _json(r["reading"], {})
        r["flags"] = _json(r["flags"], [])
    return out


def get(j: "Jimmy", rid: Any) -> dict | None:
    return next(iter(rows(j, car_reports.c.id == int(rid))), None) if str(rid).isdigit() else None


def _set(j: "Jimmy", rid: int, **kw: Any) -> None:
    for k in ("reading", "flags"):
        if k in kw:
            kw[k] = json.dumps(kw[k])
    with j.db.engine.begin() as c:
        c.execute(update(car_reports).where(car_reports.c.id == rid).values(**kw))


def _json(raw: Any, default: Any) -> Any:
    try:
        v = json.loads(raw) if raw else default
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


# ---- what a reading means ---------------------------------------------------------------------------
def _short(v: Any) -> str:
    try:
        d = date.fromisoformat(str(v)[:10])
    except ValueError:
        return ""
    return f"{d.month}/{d.day}/{d:%y}"


def _clean(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def pre_text(reading: dict) -> str:
    """The rows as Kintone's Pre-Existing Conditions field holds them: one per line, Part<tab>Problem."""
    return "\n".join(f"{_clean(x.get('description'))}\t{_clean(x.get('condition'))}"
                     for x in reading.get("rows") or [] if _clean(x.get("description")))


def count_ok(reading: dict) -> bool | None:
    """Rows read against the count printed on the report. None = this kind of report prints no count."""
    want = reading.get("expected_rows")
    return None if want is None else int(want) == len(reading.get("rows") or [])


def light_text(reading: dict) -> str:
    v = _clean(reading.get("light")).capitalize()
    return f"{v} Light" if v in ("Green", "Yellow", "Red", "Blue") else ""


def carfax_note(r: dict) -> str:
    """'Damage reported 1/27/24 (minor, rear). 1 owner, personal. No title problems. ...'"""
    out = []
    bad = [w for k, w in (("total_loss", "TOTAL LOSS reported"), ("structural_damage", "STRUCTURAL DAMAGE reported"),
                          ("airbag_deployed", "Airbags deployed"), ("odometer_problem", "ODOMETER problem reported")) if r.get(k)]
    out += bad
    for d in (r.get("damage") or [])[:6]:
        sev = d.get("severity") if d.get("severity") not in (None, "", "unknown") else ""
        about = ", ".join(x for x in (sev, _clean(d.get("where"))) if x)
        out.append(f"{'Accident' if d.get('accident') else 'Damage'} reported"
                   + (f" {_short(d.get('date'))}" if _short(d.get("date")) else "") + (f" ({about})" if about else ""))
    if not r.get("damage") and not bad:
        out.append("No accidents or damage reported")
    if r.get("owners") is not None:
        use = _clean(r.get("use")).lower()
        out.append(f"{r['owners']} owner{'s' if r['owners'] != 1 else ''}" + (f", {use}" if use else ""))
    brands = [_clean(b) for b in r.get("title_brands") or [] if _clean(b)]
    out.append("TITLE BRAND: " + ", ".join(brands) if brands else "No title problems")
    if r.get("open_recalls") is not None:
        n = int(r["open_recalls"])
        what = _clean(r.get("recall_text"))
        out.append(f"{n} OPEN RECALL{'S' if n != 1 else ''}" + (f": {what}" if what else "") if n else "No open recalls")
    if _clean(r.get("warranty")):
        out.append(_clean(r["warranty"]))
    if r.get("service_records"):
        last = f", last serviced {_short(r.get('last_service_date'))}" if _short(r.get("last_service_date")) else ""
        what = _clean(r.get("last_service_what"))
        out.append(f"{r['service_records']} service records{last}" + (f": {what}" if last and what else ""))
    return " ".join(x.rstrip(".") + "." for x in out)[:1500]


def warnings(kind: str, r: dict) -> list[str]:
    """What the person checking the car in must not miss, for the car page."""
    if kind == CR:
        s = [f"Structure: {_clean(x.get('description'))}, {_clean(x.get('condition'))}" for x in r.get("rows") or []
             if x.get("section") == "structure"]
        return list(dict.fromkeys(s + [_clean(x) for x in r.get("serious") or [] if _clean(x)]))[:12]
    out = [w for k, w in (("total_loss", "Total loss reported"), ("structural_damage", "Structural damage reported"),
                          ("airbag_deployed", "Airbags deployed"), ("odometer_problem", "Odometer problem reported")) if r.get(k)]
    out += [f"Title brand: {_clean(b)}" for b in r.get("title_brands") or [] if _clean(b)]
    out += [f"{d['severity'].capitalize()} damage reported {_short(d.get('date'))}".strip() for d in r.get("damage") or []
            if d.get("severity") in ("moderate", "severe")]
    if r.get("open_recalls"):
        out.append(f"{r['open_recalls']} open recall{'s' if r['open_recalls'] != 1 else ''}")
    return out


def flags_for(kind: str, r: dict) -> list[str]:
    """Why a person should look at this report. A recall alone doesn't put it on the list: it shows on the car."""
    out = []
    if kind == CR:
        if not r.get("has_condition"):
            out.append("This file has no condition section. Is there another report for the car?")
        elif count_ok(r) is False:
            out.append(f"Jimmy read {len(r.get('rows') or [])} items but the report says {r['expected_rows']}. "
                       "Compare the list with the report.")
    return out + [w for w in warnings(kind, r) if "open recall" not in w]


# ---- filling in the cars ------------------------------------------------------------------------------
def _rebuild(j: "Jimmy", car_id: str) -> None:
    """The car's overlay from its newest read report of each kind."""
    if not car_id:
        return
    out: dict[str, dict] = {}
    for r in rows(j, car_reports.c.car_id == car_id, car_reports.c.status == READ):
        have = out.get(r["kind"])
        if have and have["_m"] > (r["modified"] or r["read_at"]):
            continue
        d, k = r["reading"], r["kind"]
        x: dict[str, Any] = {"_m": r["modified"] or r["read_at"], "id": r["id"], "name": r["name"], "size": r["size"] or 0,
                             "warn": warnings(k, d)}
        if k == CR:
            x.update(pre=pre_text(d), score=_clean(d.get("grade")), light=light_text(d), has=bool(d.get("has_condition")),
                     announce=[_clean(a) for a in d.get("announcements") or [] if _clean(a)][:10],
                     ok=count_ok(d) is not False or bool(r["checked_by"]))
        else:
            x.update(notes=carfax_note(d), service=str(d.get("last_service_date") or "")[:10])
        out[k] = x
    for x in out.values():
        x.pop("_m")
    j.db.put(PREFIX + car_id, json.dumps(out) if out else "")


def apply(db: Any, snap: "Snapshot") -> "Snapshot":
    """Fill each car's blank purchase fields from its reports. One query; Kintone's own values are never touched."""
    raw = db.get_prefix(PREFIX)
    for car in snap.cars if raw else []:
        d = _json(raw.get(PREFIX + car.id), {})
        if not d:
            continue
        p = dict(car.purchase or {})
        used: list[str] = []

        def fill(key: str, v: Any) -> None:
            if v and not p.get(key):
                p[key] = v
                used.append(key)
        warn: list[str] = []
        for kind, key in ((CR, "cr_report"), (CARFAX, "carfax")):
            x = d.get(kind)
            if not x:
                continue
            fill(key, [{"name": x["name"], "size": x["size"], "type": "application/pdf", "key": f"report:{x['id']}"}])
            warn += [f"{'CR' if kind == CR else 'Carfax'}: {w}" for w in x.get("warn") or []]
        c, f = d.get(CR) or {}, d.get(CARFAX) or {}
        fill("pre_existing", c.get("pre"))
        fill("cr_score", c.get("score"))
        fill("light", c.get("light"))
        fill("carfax_notes", f.get("notes"))
        fill("last_service", f.get("service"))
        p["reports"] = {"warn": warn, "announce": c.get("announce") or [], "clean": bool(c.get("has")) and not p.get("pre_existing"),
                        "no_condition": bool(c) and not c.get("has") and not p.get("pre_existing"), "ok": c.get("ok", True)}
        if used:
            p["from_reports"] = used
        car.purchase = p
    return snap


def box(car: "Car") -> str:
    """The top of the car's Purchase info and of the check-in form: what the reports warn about."""
    r = (car.purchase or {}).get("reports") or {}
    out = ""
    if r.get("warn"):
        out += ("<div style='background:#fdecea;color:#8e1b1b;border-radius:8px;padding:8px 12px;margin:0 0 8px;font-size:14px'>"
                f"<b>From the reports</b><ul style='margin:4px 0 0;padding-left:18px'>"
                f"{''.join(f'<li>{escape(w)}</li>' for w in r['warn'])}</ul></div>")
    if r.get("no_condition"):
        out += ("<p class=muted style='margin:0 0 8px'>The condition report file has no condition section, so check this "
                "car as if there is no report.</p>")
    if r.get("clean"):
        out += "<p class=muted style='margin:0 0 8px'>The condition report lists no damage.</p>"
    return out


def file_bytes(j: "Jimmy", key: str) -> tuple[bytes, str] | None:
    """The PDF behind a 'report:<id>' file on a car (purchase.file_for)."""
    r = get(j, key.partition(":")[2])
    if r is None or not r["storage_key"]:
        return None
    return j.photo_store.get(r["storage_key"]), "application/pdf"


# ---- the hourly check ------------------------------------------------------------------------------------
def state(j: "Jimmy") -> dict:
    return _json(j.db.get(K_STATE), {})


def cap(j: "Jimmy") -> float:
    try:
        return float(j.db.get(KEY_CAP) or DEFAULT_CAP)
    except ValueError:
        return float(DEFAULT_CAP)


def spent(j: "Jimmy") -> float:
    """Dollars spent reading reports this calendar month."""
    first = local(j.cfg, j.now()).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    from sqlalchemy import func
    with j.db.engine.begin() as c:
        return float(c.execute(select(func.sum(car_reports.c.cost)).where(car_reports.c.read_at >= first)).scalar() or 0)


def cost_of(model: str, usage: dict) -> float:
    a, b = next((v for k, v in PRICE.items() if k in (model or "")), PRICE["opus"])
    return (usage.get("in", 0) * a + usage.get("out", 0) * b) / 1e6


def _claim(j: "Jimmy") -> bool:
    """One check at a time, across the website and the hourly job."""
    at = _utc(j.db.get(K_LOCK) or "")
    if at and j.now() - at < timedelta(minutes=LOCK_MIN):
        return False
    j.db.put(K_LOCK, j.now().isoformat())
    return True


def sync(j: "Jimmy", by: str = "hourly") -> dict:
    if not _claim(j):
        return {"busy": True}
    try:
        out = _sync(j)
        out["written"] = write_kintone(j)[0]
    except DriveProblem as e:
        out = {"error": str(e)}
    finally:
        j.db.put(K_LOCK, "")
    was = state(j)
    out.update(at=j.now().isoformat(), by=by, ok_at=was.get("ok_at") if out.get("error") else j.now().isoformat())
    j.db.put(K_STATE, json.dumps(out))
    if out.get("error") != was.get("error") or any(out.get(k) for k in ("found", "read", "failed", "written")):
        j.db.log("car_reports_checked", **{k: v for k, v in out.items() if k != "at"})
    return out


def _list(j: "Jimmy", drive: Any) -> tuple[int, list[str]]:
    """Every PDF in both folders into the table. (new files, problems)"""
    have = {r["drive_id"]: r for r in rows(j)}
    n, problems = 0, []
    for kind in KINDS:
        fid = folder_id(j, kind)
        try:
            drive.folder_name(fid)  # listing a folder that isn't shared answers "no files", not an error
            files = drive.files(fid)
        except Exception as e:  # noqa: BLE001
            problems.append(_google_says(j, e, kind))
            continue
        for f in files:
            name = str(f.get("name") or "")
            if f.get("mimeType") != "application/pdf" and not name.lower().endswith(".pdf"):
                continue
            when = max((x for x in (_utc(f.get("createdTime")), _utc(f.get("modifiedTime"))) if x), default=j.now())
            row = have.get(f["id"])
            vals = {"name": name[:400], "modified": when, "size": int(f.get("size") or 0), "md5": str(f.get("md5Checksum") or "")}
            if row is None:
                with j.db.engine.begin() as c:
                    c.execute(insert(car_reports).values(ts=j.now(), kind=kind, drive_id=f["id"], status=NEW, tries=0,
                                                         vin=name_vin(name), **vals))
                n += 1
            elif row["md5"] != vals["md5"]:  # replaced in the folder: read it again
                _set(j, row["id"], status=NEW, tries=0, vin=name_vin(name) or row["vin"], checked_by=None, **vals)
            elif row["name"] != vals["name"]:  # renamed: maybe the VIN was added
                again = {"status": NEW, "vin": name_vin(name) or row["vin"]} if row["status"] in (WAITING, WRONG) else {}
                _set(j, row["id"], name=vals["name"], **again)
    return n, problems


def _sync(j: "Jimmy") -> dict:
    drive = _drive(j)
    found, problems = _list(j, drive)
    cars = _active(j.k.snapshot())
    by_id = {c.id: c for c in cars}
    recent = j.now() - timedelta(days=RECENT_DAYS)
    touched: set[str] = set()
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in rows(j, car_reports.c.status != IGNORED):
        if r["status"] in (NEW, WAITING, OLD) or (r["status"] == FAILED and (r["tries"] or 0) < TRIES):
            car = by_id.get(r["car_id"] or "") if r["by_hand"] else find_car(cars, r["vin"])
            if car is None and not r["vin"] and not r["by_hand"] and r["status"] == NEW and r["modified"] > recent:
                try:  # no VIN in the name: look inside, for free
                    blob = drive.download(r["drive_id"]) if (r["size"] or 0) <= MAX_BYTES else b""
                    r["vin"] = text_vin(blob, cars)
                except Exception:  # noqa: BLE001
                    r["vin"] = ""
                car = find_car(cars, r["vin"])
            if car is None:
                if r["status"] != WAITING:
                    _set(j, r["id"], status=WAITING, vin=r["vin"])
                continue
            if not r["by_hand"] and car.purchase_date and \
                    local(j.cfg, r["modified"]).date() < car.purchase_date - timedelta(days=BEFORE_DAYS):
                if r["status"] != OLD:
                    _set(j, r["id"], status=OLD, car_id=car.id)
                continue
            r["car_id"], r["todo"] = car.id, True
        elif r["status"] not in (READ, REPLACED):
            continue
        groups.setdefault((r["car_id"], r["kind"]), []).append(r)

    todo: list[dict] = []
    for rs in groups.values():  # only the newest file of each kind counts for a car
        rs.sort(key=lambda r: (r["modified"], r["id"]))
        for r in rs[:-1]:
            if r.get("todo"):
                _set(j, r["id"], status=REPLACED, car_id=r["car_id"])
        new = rs[-1]
        if not new.get("todo"):
            continue
        same = next((r for r in rs[:-1] if r["md5"] and r["md5"] == new["md5"] and r["reading"] and r["status"] in (READ, REPLACED)
                     and not r.get("todo")), None)
        if same:  # the same report saved twice: nothing to read again
            _set(j, new["id"], status=READ, car_id=new["car_id"], reading=same["reading"], flags=same["flags"], cost=0.0,
                 storage_key=same["storage_key"], checked_by=same["checked_by"], read_at=j.now(), error=None)
            touched.add(new["car_id"])
        else:
            todo.append(new)
    todo.sort(key=lambda r: r["modified"], reverse=True)

    left = cap(j) - spent(j)
    batch = todo[:PER_RUN] if left > 0 else []
    done = failed = 0
    with ThreadPoolExecutor(4) as pool:
        for r, got in zip(batch, pool.map(lambda r: _read(j, drive, r), batch)):
            ok = _keep(j, by_id[r["car_id"]], r, got)
            done, failed = done + ok, failed + (not ok)
            touched.add(r["car_id"])
    for (cid, _kind), rs in groups.items():  # an older reading gives way once the newer file is read
        now = [x for x in rows(j, car_reports.c.car_id == cid, car_reports.c.kind == _kind, car_reports.c.status == READ)] \
            if cid in touched else []
        for x in sorted(now, key=lambda x: (x["modified"], x["id"]))[:-1]:
            _set(j, x["id"], status=REPLACED)
    for cid in touched:
        _rebuild(j, cid)
    return {"found": found, "read": done, "failed": failed, "left": len(todo) - len(batch),
            "capped": left <= 0 and bool(todo), "error": " ".join(dict.fromkeys(problems)) or None}


def _read(j: "Jimmy", drive: Any, r: dict) -> dict:
    """Download and read one report (runs in a worker thread, so it touches no database)."""
    try:
        if (r["size"] or 0) > MAX_BYTES:
            return {"error": f"The file is too big to read ({r['size'] / 1048576:.0f} MB). Save a smaller PDF.", "final": True}
        blob = j.photo_store.get(r["storage_key"]) if r["drive_id"].startswith(SENT) else drive.download(r["drive_id"])
        if b"%PDF" not in blob[:1024]:
            return {"error": "This isn't a PDF Jimmy can open.", "final": True}
        key = f"car-reports/{hashlib.sha256(blob).hexdigest()[:32]}.pdf"
        j.photo_store.put(key, blob, "application/pdf")
        usage: dict = {}
        fn = j.brain.read_condition_report if r["kind"] == CR else j.brain.read_carfax
        return {"reading": fn(blob, "application/pdf", usage), "key": key, "usage": usage}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{e.__class__.__name__}: {e}"[:380]}


SENT = "sent:"  # + sha: a report someone texted or emailed (papers.py), not a file in Drive


def take(j: "Jimmy", snap: "Snapshot", car: "Car", kind: str, blob: bytes, name: str) -> tuple[bool, str]:
    """A report someone sent Jimmy, read and applied the same way as one in the Drive folder. (done, in words);
    not done = a person has to look, and why."""
    if find_car(_active(snap), car.vin) is None:
        return False, f"{car.stock} isn't in stock"
    what = "Carfax" if kind == CARFAX else "condition report"
    md5, sha = hashlib.md5(blob, usedforsecurity=False).hexdigest(), hashlib.sha256(blob).hexdigest()
    mine = rows(j, car_reports.c.car_id == car.id, car_reports.c.kind == kind)
    if any(r["md5"] == md5 and r["status"] in (READ, REPLACED) for r in mine):
        return True, f"{car.stock} already has this {what}."
    if kind == CR and has(car, CR):  # it may be the one for our sale: never swapped for the one we bought it on
        return False, f"{car.stock} already has a condition report"
    key, did = f"car-reports/{sha[:32]}.pdf", f"{SENT}{sha}"
    j.photo_store.put(key, blob, "application/pdf")
    old = rows(j, car_reports.c.drive_id == did)
    vals = dict(kind=kind, name=name[:400], modified=j.now(), size=len(blob), md5=md5, status=NEW, tries=0, vin=car.vin.upper(),
                car_id=car.id, storage_key=key)
    if old:
        _set(j, old[0]["id"], **vals)
    else:
        with j.db.engine.begin() as c:
            c.execute(insert(car_reports).values(ts=j.now(), drive_id=did, **vals))
    r = rows(j, car_reports.c.drive_id == did)[0]
    if spent(j) >= cap(j):
        return True, f"Kept the {what} for {car.stock}. This month's reading limit is used up, so Jimmy reads it later."
    if not _keep(j, car, r, _read(j, None, r)):
        return False, f"Jimmy couldn't read the {what} for {car.stock}"
    if get(j, r["id"])["status"] == WRONG:
        return True, f"The {what} is for a different VIN than {car.stock}, so nothing was filled in. It's on Carfax & CRs to check."
    for x in mine:
        if x["status"] == READ and x["id"] != r["id"]:
            _set(j, x["id"], status=REPLACED)
    _rebuild(j, car.id)
    return True, f"Read the {what} and put it on {car.stock}."


def _keep(j: "Jimmy", car: "Car", r: dict, got: dict) -> bool:
    tries = (r["tries"] or 0) + 1
    if "reading" not in got:
        _set(j, r["id"], status=FAILED, car_id=car.id, tries=TRIES if got.get("final") else tries, error=got["error"])
        j.db.log("car_report_failed", car_id=car.id, name=r["name"], error=got["error"])
        return False
    d = got["reading"]
    inside = re.sub(r"[^A-Z0-9]", "", str(d.get("vin") or "").upper())
    wrong = len(inside) == 17 and inside != car.vin.upper() and not r["by_hand"]
    flags = ([f"The report inside is for VIN {inside}, not this car. Nothing was filled in."] if wrong
             else flags_for(r["kind"], d))
    dollars = cost_of(getattr(j.cfg, "anthropic_model", ""), got["usage"])
    _set(j, r["id"], status=WRONG if wrong else READ, car_id=car.id, vin=inside or r["vin"], storage_key=got["key"],
         reading=d, flags=flags, checked_by=None, checked_at=None, tries=tries, error=None, read_at=j.now(), cost=dollars)
    j.db.log("car_report_read", car_id=car.id, report=r["kind"], name=r["name"], items=len(d.get("rows") or []),
             flags=flags, wrong_car=wrong, cost=round(dollars, 4))
    return True


def hourly(j: "Jimmy") -> str:
    r = sync(j)
    try:  # after the check, so a car whose reports were already in the folder is never announced
        new_cars(j, j.k.snapshot())
    except Exception as e:  # noqa: BLE001  (a text failing must not hide what the check did)
        j.db.log("car_reports_new_failed", error=repr(e)[:400])
    return ("car reports: already checking" if r.get("busy") else f"car reports: {r['error']}" if r.get("error") else
            f"car reports found={r['found']} read={r['read']} failed={r['failed']} left={r['left']}")


def check_now(j: "Jimmy", by: str) -> str:
    """The button: in the background, so the page answers right away."""
    at = _utc(j.db.get(K_LOCK) or "")
    if at and j.now() - at < timedelta(minutes=LOCK_MIN):
        return "Jimmy is already checking the folders. Reload in a few minutes."

    def run() -> None:
        try:
            sync(j, by)
        except Exception as e:  # noqa: BLE001
            j.db.log("car_reports_failed", error=repr(e)[:400])
    threading.Thread(target=run, daemon=True).start()
    return "Checking the folders now. Reload in a few minutes."


# ---- into Kintone (off until an owner turns it on) ----------------------------------------------------------
WRITABLE = (("pre_existing", "Pre-Existing Conditions"), ("cr_score", "Incoming CR"), ("carfax_notes", "Carfax Notes"),
            ("last_service", "Last Service Date"))


def write_on(j: "Jimmy") -> bool:
    return j.db.get(KEY_WRITE) == "1"


def to_write(j: "Jimmy", snap: "Snapshot") -> list[tuple["Car", dict[str, str]]]:
    """Cars with blank Kintone fields a report can fill, and what would go in each."""
    out = []
    for c in _active(snap):
        p = c.purchase or {}
        used, ok = p.get("from_reports") or [], (p.get("reports") or {}).get("ok", True)
        vals = {k: str(p[k]) for k, _l in WRITABLE if k in used and (ok or k != "pre_existing")}
        if vals:
            out.append((c, vals))
    return out


def write_kintone(j: "Jimmy") -> tuple[int, str]:
    """(cars written, why none). Only fields Kintone had blank a moment ago; never the light, a file, or a value over
    another."""
    if not write_on(j):
        return 0, "off"
    if j.cfg.read_only:
        return 0, "read-only mode"
    raw = getattr(j, "kintone_raw", None)
    if raw is None or not hasattr(raw, "_put") or not j.cfg.kintone_car_app:
        return 0, "no Kintone"
    snap = j.k.snapshot()  # read again: someone may have typed it while Jimmy was reading PDFs
    codes = getattr(raw, "purchase_codes", {}) or {}
    n = 0
    for car, vals in to_write(j, snap):
        rec = {codes[k]: {"value": v} for k, v in vals.items() if codes.get(k)}
        if not rec:
            continue
        try:
            raw._put(j.cfg.kintone_car_app, car.id, rec)
        except Exception as e:  # noqa: BLE001
            j.db.log("car_report_kintone_failed", car_id=car.id, fields=sorted(rec), error=repr(e)[:300])
            continue
        j.db.log("car_report_kintone_written", car_id=car.id, values={c: x["value"] for c, x in rec.items()})
        n += 1
    return n, ""


# ---- who gets them -----------------------------------------------------------------------------------------
def can_edit(j: "Jimmy", p: Any) -> bool:
    from . import crtrack, roles
    return p is not None and (roles.has(j, p, ROLE) or crtrack.can_edit(j, p))


def holders(j: "Jimmy", snap: "Snapshot") -> list[Any]:
    from . import roles
    return roles.doers(j, snap, ROLE)


def people(j: "Jimmy", snap: "Snapshot") -> list[Any]:
    """Everyone with the Carfax & CRs role; while nobody has it, whoever manages the CRs."""
    from . import crtrack
    return holders(j, snap) or [p for p in [crtrack.manager(j, snap)] if p is not None]


def first_holder(j: "Jimmy", snap: "Snapshot") -> str:
    """Once, when this starts: Connor, who saves these files, gets the role on People. From then on only People decides.
    He's an owner already, so it changes his list and nothing he can open."""
    from . import roles, teamedits
    if holders(j, snap):
        return ""
    p = next((p for p in snap.team if roles.has(j, p, "Owner") and p.name.lower().startswith("connor")), None)
    if p is None:
        return ""
    before = roles.tags(j, p)
    teamedits.add_tag(j.db, p, {**before, ROLE: [roles.ALL]})
    j.db.log("role_change", person=p.name, actor="Jimmy", before=roles.label_tags(before),
             after=roles.label_tags({**before, ROLE: [roles.ALL]}), why="saves the Carfax and condition reports (Marc, Dec 22)")
    return p.name


# ---- cars missing a report -----------------------------------------------------------------------------------
HAVE = {CR: ("cr_report", "pre_existing"), CARFAX: ("carfax", "carfax_notes")}  # any of these filled = we have it


@dataclass
class Gap:
    car: Any
    need: list[str]  # the kinds missing, CARFAX first
    na: dict[str, dict]  # kinds a person marked not available
    new: bool = False

    @property
    def words(self) -> str:
        return " and ".join("Carfax" if k == CARFAX else "CR" for k in self.need)


def has(car: "Car", kind: str) -> bool:
    return any((car.purchase or {}).get(k) for k in HAVE[kind])


def _known(j: "Jimmy") -> dict[str, str] | None:
    """None until the first hourly check has noted the cars already here."""
    raw = j.db.get(K_KNOWN)
    return _json(raw, {}) if raw else None


def gaps(j: "Jimmy", snap: "Snapshot", with_na: bool = False) -> list[Gap]:
    """Cars in stock with no Carfax or no condition report, in Kintone or the folders: new ones first, then newest bought.
    with_na adds the cars where all that's missing was marked not available."""
    marks = j.db.get_prefix(NA)
    known = _known(j)
    since = j.today() - timedelta(days=NEW_DAYS)

    def is_new(c: "Car") -> bool:
        if c.purchase_date and c.purchase_date >= since:
            return True
        day = "" if known is None else known.get(c.id, "9999")  # not in the last hourly check yet: it just came in
        return bool(day) and day >= since.isoformat()
    out = []
    for c in snap.cars:
        if c.status != IN_STOCK:
            continue
        none = [k for k in KINDS if not has(c, k)]
        na = {k: v for k, v in _json(marks.get(NA + c.id), {}).items() if k in none}
        need = [k for k in none if k not in na]
        if need or (with_na and na):
            out.append(Gap(c, need, na, is_new(c)))
    return sorted(out, key=lambda g: (g.new, g.car.purchase_date or date.min), reverse=True)


def new_cars(j: "Jimmy", snap: "Snapshot") -> int:
    """Hourly: notice cars that just came into stock, and send one text for all of them still missing a report."""
    known = _known(j)
    here = [c.id for c in snap.cars if c.status == IN_STOCK]
    if known is None:  # the first time: what's here now is the backlog, on the list but never texted
        if here:
            first_holder(j, snap)
            j.db.put(K_KNOWN, json.dumps({cid: "" for cid in here}))
        return 0
    fresh = [cid for cid in here if cid not in known]
    untold = [x for x in _json(j.db.get(K_UNTOLD), []) if x not in fresh] + fresh
    if fresh:
        known.update({cid: j.today().isoformat() for cid in fresh})
        j.db.put(K_KNOWN, json.dumps(known))
        j.db.put(K_UNTOLD, json.dumps(untold))
    last = _utc(j.db.get(K_TOLD) or "")
    if not untold or j.cfg.read_only or not j.open_hours() or (last and j.now() - last < timedelta(hours=TELL_HOURS)):
        return 0
    want = set(untold)
    gs = [g for g in gaps(j, snap) if g.car.id in want]
    j.db.put(K_UNTOLD, "[]")  # before sending: a text that fails is still on the list, never sent twice
    if not gs:
        return 0
    from . import templates as T
    j.db.put(K_TOLD, j.now().isoformat())
    n = len(gs)
    more = f", and {n - 6} more" if n > 6 else ""
    body = (f"{T.SIGN}: {n} new car{'s need' if n != 1 else ' needs'} a Carfax or CR: "
            + ", ".join(f"{g.car.label} ({g.words})" for g in gs[:6]) + more + ". They're on your list.")
    for p in people(j, snap):
        j._send(p, body, kind="car_reports", cars=[g.car for g in gs])
    j.db.log("car_reports_new", cars=[g.car.id for g in gs], people=[p.name for p in people(j, snap)])
    return n


def mark_na(j: "Jimmy", snap: "Snapshot", p: Any, form: dict[str, str]) -> str:
    """A report we can't get for this car: off the list, with who said so. Undo puts it back."""
    car, kind = snap.car(form.get("car", "")), form.get("kind", "")
    if car is None or kind not in KINDS:
        return "That car isn't in stock any more."
    d = _json(j.db.get(NA + car.id), {})
    off = form.get("action") == "na"
    if off:
        d[kind] = {"by": p.name, "at": j.now().isoformat()}
    else:
        d.pop(kind, None)
    j.db.put(NA + car.id, json.dumps(d))
    j.db.log("car_report_not_available" if off else "car_report_wanted_again", car_id=car.id, person=p.name, actor=p.name, report=kind)
    return f"{NAME[kind]} for stock {car.stock}: " + ("marked not available." if off else "back on the list.")


def needs_look(j: "Jimmy") -> list[dict]:
    rs = rows(j, car_reports.c.status.in_((READ, WRONG, FAILED)), car_reports.c.checked_by.is_(None))
    return [r for r in rs if (r["flags"] if r["status"] != FAILED else (r["tries"] or 0) >= TRIES)]


def waiting(j: "Jimmy") -> list[dict]:
    recent = j.now() - timedelta(days=RECENT_DAYS)
    return sorted((r for r in rows(j, car_reports.c.status == WAITING) if r["modified"] > recent),
                  key=lambda r: r["modified"], reverse=True)


def _look(j: "Jimmy", snap: "Snapshot") -> list[dict]:
    ids = {c.id for c in _active(snap)}  # a sold car's report doesn't need anyone any more
    return sorted((r for r in needs_look(j) if r["car_id"] in ids), key=lambda r: (r["status"] != WRONG, -r["id"]))


def tasks(j: "Jimmy", snap: "Snapshot", p: Any) -> list:
    """Two items at most: the cars missing a report, and the reports to look at."""
    if p.name not in {x.name for x in people(j, snap)}:
        return []
    from . import todo
    out = []
    gs = gaps(j, snap)
    if gs:
        new = [g for g in gs if g.new]
        old = gs[len(new):]
        n, m = len(new), len(old)
        count = ", ".join(f"{sum(k in g.need for g in old)} {w}" for k, w in ((CARFAX, "with no Carfax"), (CR, "with no CR"))
                          if any(k in g.need for g in old))
        if new:
            title = f"{n} new car{'s need' if n != 1 else ' needs'} a Carfax or CR"
            lines = [f"NEW {g.car.label}: needs {g.words}" for g in new[:15]] + ([f"...and {n - 15} more new ones"] if n > 15 else [])
            lines += [f"Also {m} car{'s' if m != 1 else ''} already in stock: {count}."] if old else []
        else:
            title = f"{m} car{'s' if m != 1 else ''} in stock need{'s' if m == 1 else ''} a Carfax or CR"
            lines = [count[0].upper() + count[1:] + ".", *(f"{g.car.label}: needs {g.words}" for g in old[:3])]
        out.append(todo.Task("carrep:new" if new else "carrep:missing", "Carfax & CRs", title, "\n".join(lines),
                             [("open", "Open the list")], href="/dashboard/carreports#missing", urgent=bool(new)))
    look = _look(j, snap)
    st = state(j)
    broke = st.get("error") if st.get("ok_at") else None  # it worked before and stopped
    if look or broke:
        cars = {c.id: c for c in snap.cars}
        lines = ([broke] if broke else []) + [f"{cars[r['car_id']].label}: {NAME[r['kind']]}. {(r['flags'] or [r['error']])[0]}"
                                              for r in look[:20]]
        n = len(look)
        title = f"Carfax and condition reports: {n} need{'s' if n == 1 else ''} a look" if n else "Jimmy can't open the report folders"
        out.append(todo.Task("carrep:look", "Carfax & CRs", title,
                             "\n".join(str(x) for x in lines) + (f"\n...and {n - 20} more" if n > 20 else ""),
                             [("open", "Open Carfax & CRs")], href="/dashboard/carreports"))
    return out


def act(j: "Jimmy", snap: "Snapshot", p: Any, form: dict[str, str]) -> str:
    if not can_edit(j, p):
        return "Only owners, managers and whoever has Carfax & CRs or CR Disputes can change this."
    a = form.get("action", "")
    if a == "check":
        return check_now(j, p.name)
    if a in ("na", "want"):
        return mark_na(j, snap, p, form)
    r = get(j, form.get("id", ""))
    if r is None:
        return "That report isn't here any more."
    if a == "checked":
        _set(j, r["id"], checked_by=p.name, checked_at=j.now())
        msg = "Marked as checked, with your name."
    elif a == "again":
        _set(j, r["id"], status=NEW, tries=0, checked_by=None, error=None, md5=r["md5"])
        msg = "Jimmy reads it again at the next check. Press Check now to do it sooner."
    elif a == "ignore":
        _set(j, r["id"], status=IGNORED, checked_by=p.name, checked_at=j.now())
        msg = f"{r['name']} is off the list. The file is still in Google Drive."
    elif a == "attach":
        q = re.sub(r"[^A-Z0-9]", "", form.get("stock", "").upper())
        hits = [c for c in _active(snap) if q and (c.stock.upper() == q or (len(q) >= 6 and c.vin.upper().endswith(q)))]
        if len(hits) != 1:
            return f"No single car in stock matches \"{form.get('stock', '')[:20]}\". Type its stock number."
        old, car = r["car_id"], hits[0]
        if r["status"] == WRONG and r["reading"]:  # already read and paid for: just use it for this car
            _set(j, r["id"], status=READ, car_id=car.id, by_hand=p.name, flags=flags_for(r["kind"], r["reading"]))
            msg = f"Saved. The report is on stock {car.stock} now."
        else:
            _set(j, r["id"], status=NEW, tries=0, car_id=car.id, by_hand=p.name)
            msg = f"Saved for stock {car.stock}. Jimmy reads it at the next check."
        _rebuild(j, old or "")
        r["car_id"] = car.id
    else:
        return "Nothing changed."
    _rebuild(j, r["car_id"] or "")
    j.db.log("car_report_" + a, car_id=r["car_id"], person=p.name, actor=p.name, name=r["name"], report=r["kind"])
    return msg


# ---- the page --------------------------------------------------------------------------------------------------
CSS = """.crp .tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:12px 0}
.crp .tile{background:#fff;border-radius:12px;padding:12px;text-decoration:none;border-top:5px solid #56606e;display:block;
box-shadow:0 1px 2px rgba(0,0,0,.06);font-size:13px;color:#555}.crp .tile b{display:block;font-size:28px;color:#1f2328;line-height:1.15}
.crp .tile strong{display:block;color:#1f2328;font-size:14px}.crp h3{margin:0 0 4px}.crp .sub{color:#555;font-size:13.5px;margin:0 0 10px}
.crp .act{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:0}.crp .act button{font-size:13px;padding:8px 11px}
.crp .act input[name=stock]{width:92px;font-size:15px;padding:7px;border:1px solid #c9cdd3;border-radius:7px}
.crp .why{margin:4px 0 0;padding-left:18px;font-size:14px;color:#8e1b1b}.crp .bad{background:#fdecea;color:#8e1b1b;border-radius:8px;padding:10px 12px}
.crp .new{background:#c62828;color:#fff;border-radius:6px;padding:1px 7px;font-size:12px;font-weight:700}.crp .need{color:#8e1b1b}
.crp td .act{margin-top:4px}.crp .fn{word-break:break-word}.crp .top{display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap}
@media (max-width:760px){.crp .tiles{grid-template-columns:1fr 1fr}.crp .act button{min-height:44px}}"""


def _when(j: "Jimmy", v: Any) -> str:
    at = _utc(v)
    if at is None:
        return "never"
    d = local(j.cfg, at)
    return f"{fmt_date(d.date())} {d.strftime('%I:%M %p').lstrip('0')}"


def render(j: "Jimmy", snap: "Snapshot", viewer: Any = None, flash: str = "") -> str:
    from . import carpage, shell
    from .dashboard import page
    edit = can_edit(j, viewer)
    cars = {c.id: c for c in snap.cars}
    look, wait, st = _look(j, snap), waiting(j), state(j)
    every = gaps(j, snap, with_na=True)
    gs = [g for g in every if g.need]
    new, old = [g for g in gs if g.new], [g for g in gs if not g.new]
    got = sorted((r for r in rows(j, car_reports.c.status == READ) if r["car_id"] in cars), key=lambda r: r["read_at"], reverse=True)

    def car_cell(c: Any) -> str:
        if c is None:
            return "<span class=muted>none</span>"
        ymm = " ".join(x for x in (c.year, c.make, c.model) if x)
        return (f"<a href='/dashboard{escape(carpage.path(j.cfg, c), quote=True)}#purchase'><b>{escape(c.stock or c.vin[-6:])}</b></a>"
                f"<br><small>{escape(ymm)}</small>")

    def file_cell(r: dict) -> str:
        nm = escape(r["name"])
        link = f"<a class=fn href='/dashboard/carreports/file/{r['id']}' target=_blank>{nm}</a>" if r["storage_key"] else \
            f"<b class=fn>{nm}</b>" if r["drive_id"].startswith(SENT) else \
            f"<a class=fn href='https://drive.google.com/file/d/{escape(r['drive_id'], quote=True)}/view' target=_blank rel=noopener>{nm}</a>"
        return f"{link}<br><small>{'Sent to Jimmy' if r['drive_id'].startswith(SENT) else 'In the folder'} {_when(j, r['modified'])}</small>"

    def form(r: dict, inner: str) -> str:
        return (f"<form class=act method=post action='/dashboard/carreports'><input type=hidden name=id value={r['id']}>{inner}</form>")
    pick = ("<input name=stock placeholder='Stock #' aria-label='Stock number' required>"
            "<button name=action value=attach>Save</button>")
    bad = f"<p class=bad>{escape(st['error'])}</p>" if st.get("error") else ""
    capped = (f"<p class=bad>Jimmy stopped reading for this month: it reached the ${cap(j):.0f} limit in Settings.</p>"
              if st.get("capped") else "")
    left = f" {st['left']} more are in line." if st.get("left") else ""
    now_btn = ("<form method=post action='/dashboard/carreports'><button name=action value=check>Check now</button></form>" if edit else "")
    top = (f"<div class='card top'><div><h3>From Google Drive, every hour</h3><p class=sub style='margin:0'>Last checked "
           f"{_when(j, st.get('at'))}.{left} Reading them cost about ${spent(j):,.2f} so far this month.<br>Folders: "
           + ", ".join(f"<a href='{FOLDER_URL}{escape(folder_id(j, k), quote=True)}' target=_blank rel=noopener>{NAME[k]}s</a>" for k in KINDS)
           + f"</p></div>{now_btn}</div>{bad}{capped}")
    tiles = "".join(f"<a class=tile style='border-top-color:{col}' href='#{a}'><b>{n}</b><strong>{t}</strong>{s}</a>" for a, n, t, s, col in (
        ("missing", len(new), "New cars", "missing a Carfax or CR", "#c62828"),
        ("older", len(old), "Older cars", "missing a Carfax or CR", "#56606e"),
        ("look", len(look), "Need a look", "read, but check them", "#b45309"),
        ("waiting", len(wait), "No car yet", "files with no match", "#56606e")))

    lk = "".join(
        f"<tr><td>{car_cell(cars.get(r['car_id']))}</td><td>{NAME[r['kind']]}<br>{file_cell(r)}</td>"
        f"<td><ul class=why>{''.join(f'<li>{escape(str(x))}</li>' for x in (r['flags'] if r['status'] != FAILED else [r['error']]))}</ul></td>"
        + (f"<td>{form(r, '<button name=action value=checked>Checked</button><button class=sec name=action value=again>Read again</button>')}"
           + (form(r, pick) if r["status"] == WRONG else "") + "</td>" if edit else "") + "</tr>" for r in look[:60])
    look_card = ("<div class=card id=look><h3>Need a look</h3><p class=sub>Open the report, compare, then press Checked.</p>"
                 + (f"<div class=tw><table><tr><th>Car</th><th>Report</th><th>Why</th>{'<th>Done?</th>' if edit else ''}</tr>{lk}</table></div>"
                    if look else shell.empty("check", "Nothing to look at", "Every report read so far checks out.", good=True)) + "</div>")
    wt = "".join(f"<tr><td>{NAME[r['kind']]}</td><td>{file_cell(r)}</td><td>{escape(r['vin'] or 'no VIN in the name')}</td>"
                 + (f"<td>{form(r, pick)}{form(r, '<button class=sec name=action value=ignore>Not ours</button>')}</td>" if edit else "")
                 + "</tr>" for r in wait[:60])
    wait_card = ("<div class=card id=waiting><h3>No car yet</h3><p class=sub>Jimmy tries these again every hour, so a car that's "
                 "new to Kintone sorts itself out. Or type the stock number.</p>"
                 + (f"<div class=tw><table><tr><th>Kind</th><th>File</th><th>VIN</th>{'<th>Which car?</th>' if edit else ''}</tr>{wt}</table></div>"
                    + (f"<p class=muted>And {len(wait) - 60} more.</p>" if len(wait) > 60 else "")
                    if wait else "<p class=muted>None. Every recent file has a car.</p>") + "</div>")

    def kind_cell(g: Gap, k: str) -> str:
        def btn(act_: str, label: str) -> str:
            return (f"<form class=act method=post action='/dashboard/carreports'><input type=hidden name=car value='{escape(g.car.id, quote=True)}'>"
                    f"<input type=hidden name=kind value={k}><button class=sec name=action value={act_}>{label}</button></form>") if edit else ""
        if k in g.na:
            return f"<td class=muted>Not available<br><small>{escape(g.na[k].get('by', ''))}</small>{btn('want', 'Undo')}</td>"
        return f"<td><b class=need>Missing</b>{btn('na', 'Not available')}</td>" if k in g.need else "<td class=muted>Have it</td>"

    def gap_table(rs: list[Gap]) -> str:
        tr = "".join(f"<tr><td>{'<span class=new>New</span> ' if g.new else ''}{car_cell(g.car)}</td><td class=fn>{escape(g.car.vin)}</td>"
                     f"<td>{fmt_date(g.car.purchase_date) if g.car.purchase_date else ''}</td>{kind_cell(g, CARFAX)}{kind_cell(g, CR)}</tr>"
                     for g in rs)
        return f"<div class=tw><table><tr><th>Car</th><th>VIN</th><th>Bought</th><th>Carfax</th><th>CR</th></tr>{tr}</table></div>"
    who = [p.name for p in people(j, snap)]
    goes = (f"On {escape(' and '.join(who))}'s list" if who else "On nobody's list")
    if not holders(j, snap):
        goes += ", because nobody has the Carfax & CRs role on <a href='/dashboard/people'>People</a> yet"
    counts = " and ".join(f"{sum(k in g.need for g in old)} {w}" for k, w in ((CARFAX, "missing a Carfax"), (CR, "missing a CR")))
    gone = [g for g in every if not g.need]
    miss_card = (
        f"<div class=card id=missing><h3>Cars missing a report</h3><p class=sub>{goes}. Save each PDF in the folder with the VIN in its "
        "name, and the car drops off by itself. Can't get one? Press Not available.</p>"
        + (gap_table(new) if new else "<p class=muted>Every new car has both.</p>")
        + (f"<details id=older{' open' if len(old) <= 10 or not new else ''}><summary style='cursor:pointer;font-weight:600;margin-top:12px'>"
           f"{len(old)} older car{'s' if len(old) != 1 else ''}: {counts}</summary>{gap_table(old)}</details>" if old else "")
        + (f"<details><summary style='cursor:pointer;margin-top:12px'>{len(gone)} marked not available</summary>{gap_table(gone)}</details>"
           if gone else "") + "</div>")

    def said(r: dict) -> str:
        d = r["reading"]
        if r["kind"] == CARFAX:
            return escape(carfax_note(d))
        if not d.get("has_condition"):
            return "No condition section in this file."
        n, ok = len(d.get("rows") or []), count_ok(d)
        bits = [f"{n} item{'s' if n != 1 else ''}" + (", matches the report's count" if ok else ""),
                f"CR {_clean(d['grade'])}" if _clean(d.get("grade")) else "", light_text(d)]
        return escape(", ".join(b for b in bits if b))
    gt = "".join(f"<tr><td>{car_cell(cars.get(r['car_id']))}</td><td>{NAME[r['kind']]}<br>{file_cell(r)}</td><td>{said(r)}"
                 + (f"<br><small>Checked by {escape(r['checked_by'])}</small>" if r["checked_by"] else "") + "</td></tr>" for r in got[:30])
    got_card = ("<div class=card id=read><h3>Read lately</h3><p class=sub>What Jimmy took from each one. It's on the car page and the "
                "check-in form too.</p>" + (f"<div class=tw><table><tr><th>Car</th><th>Report</th><th>What it says</th></tr>{gt}</table></div>"
                                            if got else "<p class=muted>None yet.</p>") + "</div>")
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    body = (f"<style>{CSS}</style><div class=crp>{fl}{top}<div class=tiles>{tiles}</div>{miss_card}{look_card}"
            f"{wait_card}{got_card}</div>")
    return page("Carfax & CRs", "Glenside Auto Sales · reports from Google Drive, read into each car", body)


# ---- settings and routes ------------------------------------------------------------------------------------------
def settings_card(j: "Jimmy", snap: "Snapshot") -> str:
    from .sheetsetup import key_info
    email = key_info(j.cfg)[0] or "(Jimmy has no Google key yet)"
    who = ", ".join(escape(p.name) for p in people(j, snap)) or "nobody"
    st = state(j)
    says = (f"<p style='color:#b71c1c'><b>{escape(st['error'])}</b></p>" if st.get("error") else
            f"<p>Working. Last checked {_when(j, st['at'])}.</p>" if st.get("at") else "<p>Not checked yet.</p>")
    n = len(to_write(j, snap))
    fields = ", ".join(lbl for _k, lbl in WRITABLE)
    inputs = "".join(f"<p><label>{NAME[k]} folder link<br><input name=folder_{k} style='width:100%' "
                     f"value='{escape(FOLDER_URL + folder_id(j, k), quote=True)}'></label></p>" for k in KINDS)
    return (f"<div class=card id=carreports><h3 style='margin-top:0'>Carfax and condition reports from Google Drive</h3>{says}"
            f"<p>Share both folders with <code style='word-break:break-all'>{escape(email)}</code> as <b>Viewer</b>. Jimmy only reads them.</p>"
            f"<form method=post action='/dashboard/carreports/settings'>{inputs}"
            f"<p>Cars missing a report, and reports to look at, go to <b>{who}</b>. Change that with the <b>Carfax &amp; CRs</b> role on "
            "<a href='/dashboard/people'>People</a>.</p>"
            f"<p><label>Stop reading after this many dollars in a month<br><input name=cap inputmode=decimal value='{cap(j):g}' "
            "style='width:90px'></label></p>"
            f"<p><label><input type=checkbox name=write value=1{' checked' if write_on(j) else ''}> Also write what Jimmy reads into "
            f"Kintone</label><br><small>Only where Kintone is blank: {fields}. Right now that's {n} car{'s' if n != 1 else ''}. "
            "It never changes a value that's already there.</small></p>"
            "<p><button>Save</button></p></form><p><a href='/dashboard/carreports'>Open Carfax & CRs</a></p></div>")


def save_settings(j: "Jimmy", snap: "Snapshot", by: str, form: dict[str, str]) -> str:
    ids = {}
    for k in KINDS:
        m = re.search(r"folders/([A-Za-z0-9_-]{10,})", form.get("folder_" + k, "")) or \
            re.fullmatch(r"\s*([A-Za-z0-9_-]{20,})\s*", form.get("folder_" + k, ""))
        if not m:
            return f"Not saved: paste the link of the {NAME[k]} folder from Google Drive."
        ids[k] = m[1]
    if ids[CR] == ids[CARFAX]:
        return "Not saved: the two links are the same folder."
    try:
        c = float(form.get("cap", "").replace("$", "").replace(",", ""))
    except ValueError:
        c = -1.0
    if not 0 <= c <= 10000:
        return "Not saved: type a number of dollars, like 100."
    for k in KINDS:
        j.db.put(KEY_FOLDER + k, ids[k])
    j.db.put(KEY_CAP, f"{c:g}")
    was, on = write_on(j), form.get("write") == "1"
    j.db.put(KEY_WRITE, "1" if on else "0")
    j.db.log("car_reports_settings", person=by, actor=by, folders=ids, cap=c, kintone=on, kintone_before=was)
    return "Saved." + (" Jimmy fills the blank Kintone fields at the next check." if on and not was else
                       " Jimmy won't write these into Kintone any more." if was and not on else "")


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    """Dashboard: Office > Carfax & CRs, the PDFs, and the settings."""
    from urllib.parse import quote

    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from .dashboard import _vid, adapt
    from .purchase import response

    @app.get("/dashboard/carreports", response_class=HTMLResponse)
    def crp_get(req: Request, msg: str = "") -> str:
        snap, u = need(req)
        return adapt(j, _vid(render(j, snap, u.person, msg), "carreports"), u, "/carreports")

    @app.get("/dashboard/carreports/file/{rid}")
    def crp_file(req: Request, rid: int) -> Response:
        need(req)
        r = get(j, rid)
        got = file_bytes(j, f"report:{rid}")
        if r is None or got is None:
            raise HTTPException(404, "Jimmy doesn't have that file.")
        return response((*got, r["name"]))

    @app.post("/dashboard/carreports")
    async def crp_post(req: Request) -> Response:
        snap, u = need(req)
        form = {k: str(v)[:200] for k, v in (await req.form()).items()}
        edited(u, "car reports", form, req)
        return RedirectResponse(f"/dashboard/carreports?msg={quote(act(j, snap, u.person, form))}", status_code=303)

    @app.post("/dashboard/carreports/settings")
    async def crp_settings(req: Request) -> Response:
        snap, u = need(req, owner=True)
        form = {k: str(v)[:500] for k, v in (await req.form()).items()}
        edited(u, "car reports", {"action": "settings", **form}, req)
        return RedirectResponse(f"/dashboard/settings/connections?msg={quote(save_settings(j, snap, u.name, form))}#carreports",
                                status_code=303)
