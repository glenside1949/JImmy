"""Kintone access.

`KintoneStore` is the interface the rest of Jimmy uses. `FakeKintone` keeps
everything in memory (tests, dry runs). `RealKintone` talks to the Kintone
REST API using API tokens (no user seat needed).

Field codes come from FIELD_MAP below, which uses the codes suggested in the
field spec. Once Marc exports the real field codes, put any differences in a
JSON file and point JIMMY_FIELDMAP at it; no code change needed.

Jimmy never writes the Grok-synced fields (Purchase Price, Floored Date,
Date We Paid); they are not in the write maps, and `_guard` refuses them.
"""
from __future__ import annotations

import copy
import json
import os
import re
import time
from datetime import date, datetime
from typing import Any, Protocol

import httpx

from .config import Config
from . import purchase
from .models import NO_STATUS, Car, Person, Snapshot, Step, is_void

GROK_FIELDS = {"purchase_price", "floored_date", "date_we_paid"}

FIELD_MAP: dict[str, dict[str, str]] = {
    "car": {
        "stock": "stock_number",
        "vin": "vin",
        "year": "year",
        "make": "make",
        "model": "model",
        "status": "status",
        "purchase_date": "in_stock",  # labeled "In Stock" in Kintone (Marc, Dec 10)
        "sold_date": "sold_date",
        # read only, for the car search. Codes are guesses until the real export: fix them in JIMMY_FIELDMAP
        "color": "color",
        "body": "body_style",
        "source": "source",  # where it was bought (auction / seller)
        "buyer": "buyer",
        "purchase_price": "purchase_price",  # Grok-synced, read only
        "mmr": "mmr_at_purchase",  # Manheim Market Report value when we bought the car, read only
        "current_location": "current_location",
        "location_type": "location_type",
        "location_since": "location_since",
        "location_source": "location_source",
        "next_destination": "next_destination",
        "target_sale": "target_run_date",  # Target Run Date (sale the car is aimed at)
        "gps_lat": "gps_lat",
        "gps_lng": "gps_lng",
        "gps_at": "gps_at",
        "gps_by": "gps_by",
        "off_track": "off_track",
        "off_track_reason": "off_track_reason",
        "days_behind": "days_behind",
        "est_ready_date": "est_ready_date",
        "friday_slips": "friday_slips",
        "total_recon_cost": "total_recon_cost",
        "unbilled_recon": "unbilled_recon",
        "jimmy_page": "jimmy_page",  # Link field: the car's Jimmy page
        # inspections (off until added in Kintone and listed in JIMMY_KINTONE_CAR_FIELDS)
        "checkin_inspection": "checkin_inspection",
        "final_inspection": "final_inspection",
        "walkaround_video": "final_check_video",  # Link field: the car's public walkaround link (Marc, Dec 16)
        "steps_subtable": "recon_steps",  # only used when steps are a subtable
    },
    "step": {
        "car_ref": "car_record_id",  # only used when steps are their own app
        "type": "Type",
        "owner": "Owner",
        "vendor": "Vendor",
        "drop_off": "Drop_Off",
        "due": "Due",
        "completed": "Date_Completed",
        "notes": "Notes",
        "status": "step_status",
        "original_due": "original_due",
        "estimate": "estimate",
        "invoice_amount": "invoice_amount",
        "invoice_file": "invoice_file",
        "invoice_expected": "invoice_expected",
        "bill_status": "bill_status",
        "last_contact": "last_contact",
        "date_changes": "date_changes",
        "waiting_on": "waiting_on",
        "slip_reason": "slip_reason",
        "before_photos": "before_photos",
        "after_photos": "after_photos",
        "photos_link": "photos_link",
        "estimate_status": "estimate_status",
        "approved_estimate": "approved_estimate",
        "approval_tier": "approval_tier",
        "estimate_approved_by": "estimate_approved_by",
        "estimate_approved_at": "estimate_approved_at",
        "done_reported": "done_reported",
        "ready_to_pay": "ready_to_pay",
        "pay_by": "pay_by",
        "planned_due": "planned_due",
        "job_status": "job_status",  # Text, optional (jimmy/jobstatus.py): vendor's job status in plain words
    },
    "vendor": {
        "name": "name",
        "mobile": "mobile",
        "email": "email",
        "opted_in": "text_opt_in",
        "flag": "vendor_flag",
        "on_site": "works_on_site",
        "contact_status": "contact_status",
        "turnaround": "turnaround_table",  # subtable: step_type, days, price
    },
    "team": {
        "name": "name",
        "mobile": "mobile",
        "email": "email",
        "role": "role",
        "limit": "bill_approval_limit",
        "contact_status": "contact_status",
    },
}


# Field codes an owner set in Settings (readonly.load keeps it current), e.g. the walkaround
# video's Kintone field on Settings > Videos.
CAR_OVERRIDES: dict[str, str] = {}


def load_field_map() -> dict[str, dict[str, str]]:
    fm = copy.deepcopy(FIELD_MAP)
    path = os.environ.get("JIMMY_FIELDMAP")
    if path and os.path.exists(path):
        with open(path) as f:
            for section, vals in json.load(f).items():
                fm.setdefault(section, {}).update(vals)
    return fm


class NoStepsTable(Exception):
    """The car's Kintone record has no Recon Steps table (field code steps_subtable): Jimmy
    keeps the step itself (jimmy/lean.py). Marc, Dec 21: final check saves crashed on this."""


def _steps_rows(full: dict, sub: str) -> list:
    if sub not in full:
        raise NoStepsTable(f"the Inventory record has no '{sub}' table")
    return full[sub]["value"]


class KintoneStore(Protocol):
    def snapshot(self) -> Snapshot: ...
    def update_step(self, step_id: str, changes: dict[str, Any]) -> None: ...
    def update_car(self, car_id: str, changes: dict[str, Any]) -> None: ...
    def set_status(self, car_id: str, status: str, sold_date: date | None = None, sold_price: float | None = None,
                   clear_sale: bool = False, sold_to: str = "") -> None: ...
    def update_person(self, person: Person, changes: dict[str, Any]) -> None: ...
    def add_message_log(self, row: dict[str, Any]) -> None: ...
    def add_date_change(self, row: dict[str, Any]) -> None: ...
    def attach_invoice(self, step_id: str, filename: str, content: bytes, content_type: str) -> None: ...
    def reorder_steps(self, car_id: str, step_ids: list[str]) -> None: ...
    def add_step(self, car_id: str, values: dict[str, Any]) -> str: ...
    def set_run_numbers(self, field: str, numbers: dict[str, str]) -> None: ...


def _guard(changes: dict[str, Any]) -> None:
    bad = GROK_FIELDS & set(changes)
    if bad:
        raise ValueError(f"Jimmy never writes Grok fields: {bad}")


# ---------------------------------------------------------------------------
class FakeKintone:
    """In-memory Kintone. Load from a fixture dict shaped like the domain."""

    def __init__(self, data: dict[str, Any]):
        self.cars: list[Car] = [_car_from_fixture(c) for c in data.get("cars", [])]
        self.vendors = [Person(kind="vendor", **v) for v in data.get("vendors", [])]
        self.team = [Person(kind="team", **t) for t in data.get("team", [])]
        self.locations: list[dict] = data.get("locations", [])  # stands in for the sheet's Locations tab
        self.message_log: list[dict] = []
        self.date_change_log: list[dict] = []
        self.attachments: dict[str, list[str]] = {}
        self.writes: list[tuple[str, str, dict]] = []

    @classmethod
    def from_file(cls, path: str) -> "FakeKintone":
        with open(path) as f:
            return cls(json.load(f))

    def snapshot(self) -> Snapshot:
        return Snapshot(
            cars=copy.deepcopy([c for c in self.cars if not is_void(c.status)]), vendors=copy.deepcopy(self.vendors), team=copy.deepcopy(self.team)
        )

    def sale_cars(self, days: list[date], sold_on: date, ids: list[str]) -> list[Car]:
        return copy.deepcopy([c for c in self.cars if c.target_sale in days or c.sold_date == sold_on or c.id in ids])

    def sold_since(self, since: date) -> list[Car]:
        return copy.deepcopy([c for c in self.cars if (c.status or "").upper() == "SOLD" and c.sold_date and c.sold_date >= since])

    def one_car(self, vin: str = "", stock: str = "", car_id: str = "") -> Car | None:
        got = [c for c in self.cars if (car_id and c.id == car_id) or (vin and c.vin.upper() == vin.upper())
               or (stock and c.stock.upper() == stock.upper())]
        return copy.deepcopy(max(got, key=lambda c: c.sold_date or date.min)) if got else None

    def _step(self, step_id: str) -> Step:
        for c in self.cars:
            for s in c.steps:
                if s.id == step_id:
                    return s
        raise KeyError(step_id)

    def update_step(self, step_id: str, changes: dict[str, Any]) -> None:
        _guard(changes)
        s = self._step(step_id)
        for k, v in changes.items():
            setattr(s, k, v)
        self.writes.append(("step", step_id, dict(changes)))

    def update_car(self, car_id: str, changes: dict[str, Any]) -> None:
        _guard(changes)
        c = next(c for c in self.cars if c.id == car_id)
        for k, v in changes.items():
            setattr(c, k, v)
        self.writes.append(("car", car_id, dict(changes)))

    def set_status(self, car_id: str, status: str, sold_date: date | None = None, sold_price: float | None = None,
                   clear_sale: bool = False, sold_to: str = "") -> None:
        self.update_car(car_id, {"status": status, **({"sold_date": sold_date, "sold_price": sold_price}
                                                      if sold_date or clear_sale else {}), **({"sold_to": sold_to} if sold_to else {})})

    # what Add a car and Edit all fields use (addcar.py), over a made-up form
    FORM = {"stock": ("Stock Number", "SINGLE_LINE_TEXT"), "vin": ("VIN", "SINGLE_LINE_TEXT"), "year": ("Year", "SINGLE_LINE_TEXT"),
            "make": ("Make", "SINGLE_LINE_TEXT"), "model": ("Model", "SINGLE_LINE_TEXT"), "color": ("Color", "SINGLE_LINE_TEXT"),
            "miles": ("Miles", "NUMBER"), "source": ("Source", "SINGLE_LINE_TEXT"), "buyer": ("Buyer", "SINGLE_LINE_TEXT"),
            "purchase_price": ("Purchase Price", "NUMBER"), "purchase_date": ("In Stock", "DATE"), "status": ("Status", "DROP_DOWN")}

    def code_of(self, name: str) -> str:
        return FIELD_MAP["car"].get(name, name)

    def form_fields(self) -> dict[str, dict]:
        out = {self.code_of(n): {"code": self.code_of(n), "label": lbl, "type": t} for n, (lbl, t) in self.FORM.items()}
        out["status"]["options"] = {o: {"label": o, "index": str(i)} for i, o in enumerate(("IN STOCK", "PENDING", "SOLD"))}
        out["Keys"] = {"code": "Keys", "label": "Keys", "type": "NUMBER"}
        out["Notes"] = {"code": "Notes", "label": "Notes", "type": "MULTI_LINE_TEXT"}
        return out

    def raw_fields(self, car_id: str) -> dict[str, Any]:
        c = next(c for c in self.cars if c.id == car_id)
        out = dict(c.details or {})
        for n in self.FORM:
            v = getattr(c, n)
            out[self.code_of(n)] = "" if v is None else v.isoformat() if isinstance(v, date) else str(v)
        return out

    def write_fields(self, car_id: str, values: dict[str, Any]) -> None:
        c = next(c for c in self.cars if c.id == car_id)
        names = {self.code_of(n): n for n in self.FORM}
        for code, v in values.items():
            n = names.get(code)
            if n is None:
                c.details = {**(c.details or {}), code: v}
            else:
                setattr(c, n, _d(v) if n == "purchase_date" else _int(v) if n == "miles" else _money(v) if n == "purchase_price" else v)
        self.writes.append(("car", car_id, dict(values)))

    def add_car(self, values: dict[str, Any]) -> str:
        cid = f"new{len(self.cars) + 1}"
        self.cars.append(Car(id=cid, stock="", vin=""))
        self.write_fields(cid, values)
        return cid

    def update_person(self, person: Person, changes: dict[str, Any]) -> None:
        for p in self.vendors + self.team:
            if p.id == person.id and p.kind == person.kind:
                for k, v in changes.items():
                    setattr(p, k, v)
        self.writes.append((person.kind, person.id, dict(changes)))

    def add_message_log(self, row: dict[str, Any]) -> None:
        self.message_log.append(row)

    def add_date_change(self, row: dict[str, Any]) -> None:
        self.date_change_log.append(row)

    def attach_invoice(self, step_id: str, filename: str, content: bytes, content_type: str) -> None:
        self.attachments.setdefault(step_id, []).append(filename)
        self._step(step_id).has_invoice_file = True

    def reorder_steps(self, car_id: str, step_ids: list[str]) -> None:
        c = next(c for c in self.cars if c.id == car_id)
        pos = {sid: i for i, sid in enumerate(step_ids)}
        c.steps.sort(key=lambda s: pos.get(s.id, len(pos)))
        for i, s in enumerate(c.steps):
            s.order = i
        self.writes.append(("car", car_id, {"step_order": list(step_ids)}))

    def set_run_numbers(self, field: str, numbers: dict[str, str]) -> None:
        for c in self.cars:
            if c.id in numbers:
                c.details = {k: v for k, v in (c.details or {}).items() if k != field} | (
                    {field: numbers[c.id]} if numbers[c.id] else {})
                self.writes.append(("car", c.id, {field: numbers[c.id]}))

    def add_step(self, car_id: str, values: dict[str, Any]) -> str:
        """A new Recon Steps row at the end of the car's list. Returns its id."""
        _guard(values)
        c = next(c for c in self.cars if c.id == car_id)
        n = 1 + max([int(s.id.rsplit("_n", 1)[1]) for s in c.steps if "_n" in s.id] + [0])
        s = Step(id=f"{car_id}_n{n}", car_id=car_id, order=len(c.steps), type=values.get("type", ""))
        for k, v in values.items():
            setattr(s, k, v)
        c.steps.append(s)
        self.writes.append(("new_step", s.id, dict(values)))
        return s.id


def _d(v: Any) -> date | None:
    if not v:
        return None
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _dt(v: Any) -> datetime | None:
    if not v:
        return None
    if isinstance(v, datetime):
        return v
    return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def _car_from_fixture(c: dict) -> Car:
    c = dict(c)
    steps = c.pop("steps", [])
    for k in ("purchase_date", "sold_date", "target_sale", "est_ready_date"):
        c[k] = _d(c.get(k))
    for k in ("location_since", "gps_at"):
        c[k] = _dt(c.get(k))
    car = Car(**c)
    for i, s in enumerate(steps):
        s = dict(s)
        for k in ("drop_off", "due", "original_due", "completed", "done_reported", "ready_to_pay", "pay_by",
                  "planned_due"):
            s[k] = _d(s.get(k))
        s["last_contact"] = _dt(s.get("last_contact"))
        s.setdefault("order", i)
        car.steps.append(Step(car_id=car.id, **s))
    return car


# ---------------------------------------------------------------------------
def _money(v: Any) -> float | None:
    """A dollar amount from a Number or text field ("$12,500", "12500.00"); None when blank or not a number."""
    if v in (None, ""):
        return None
    try:
        x = float(str(v).replace("$", "").replace(",", "").strip())
    except ValueError:
        return None
    return x if x > 0 else None


def _int(v: Any) -> int | None:
    try:
        return int(float(str(v).replace(",", "").strip())) if v not in (None, "") else None
    except ValueError:
        return None


NO_VOID = ("Kintone's Status field has no VOIDED choice yet. In Kintone, open the Inventory app's settings, then the Status "
           "field, add the choice VOIDED, save, and press Update App")


class KintoneError(RuntimeError):
    pass


def _check(r: httpx.Response, doing: str) -> None:
    """Raise with Kintone's own explanation (which field, which permission),
    never the API token."""
    if r.status_code < 400:
        return
    try:
        j = r.json()
        why = f"{j.get('code', '')} {j.get('message', '')}".strip()
        if j.get("errors"):
            why += " " + json.dumps(j["errors"])[:400]
    except Exception:  # noqa: BLE001
        why = r.text[:300]
    hint = {401: " (API token wrong or missing)", 403: " (the API token doesn't have permission for this app)",
            404: " (wrong app number or domain)", 520: " (Kintone rejected the request)"}.get(r.status_code, "")
    raise KintoneError(f"Kintone {r.status_code} {doing}{hint}: {why}"[:800])


class RealKintone:
    """Kintone REST API client using API tokens.

    Steps can live either in their own app (KINTONE_STEPS_APP_ID set) or as a
    subtable on the car record. In subtable mode every write sends the whole
    subtable back with row ids and the record revision, so a row is never
    dropped and a change made by someone else in the meantime is not overwritten
    (Kintone rejects the write; Jimmy retries next run).
    """

    OPEN_CAR_QUERY = 'status in ("IN STOCK", "PENDING")'

    def __init__(self, cfg: Config, client: httpx.Client | None = None):
        self.cfg = cfg
        self.fm = load_field_map()
        self.http = client or httpx.Client(
            base_url=f"https://{cfg.kintone_domain}",
            headers={"X-Cybozu-API-Token": cfg.kintone_token},
            timeout=30,
        )
        self._step_rows: dict[str, tuple[str, str]] = {}  # step_id -> (car_id, row_id) in subtable mode
        self._found: dict[str, str] = {}  # field codes found by name (see _find_code)
        self.used: dict[str, str] = {}  # the code each found field came from on the last read
        self.codes: list[str] = []  # every field code on an Inventory record (Owner settings shows them)
        self.sample: dict[str, str] = {}  # one example value per code, so the owner can tell fields apart
        self._labels: dict[str, str] | None = None
        self.form_props: dict[str, dict] = {}  # the form as Kintone describes it, field code -> its settings (from labels())
        self.form_codes: list[str] = []  # every field on the Inventory app's form (from labels())
        self.form_error = ""  # why the form's field list couldn't be read, shown on Owner settings
        self.probe_error = ""  # why the one-record field probe failed (probe_fields)
        self.form_types: dict[str, str] = {}  # field code -> Kintone field type, from the form
        self.form_options: dict[str, list[str]] = {}  # drop-down field code -> its choices, from the form
        self._void_asked = 0.0  # when the form was last read again for a Voided choice (void_choice)
        self._codes_for: tuple[tuple, dict[str, str]] | None = None  # the fields purchase_codes was last worked out from
        self.purchase_codes: dict[str, str] = {}  # purchase item -> field code used on the last read (purchase.py)
        self.file_codes: list[str] = []  # FILE fields on the Inventory app (pickable for purchase files)
        from .speed import Recent
        self.recent = Recent("kintone")  # recent reads, web service only (speed.py); every write clears it

    def probe_fields(self) -> list[str]:
        """Read ONE Inventory record (any status) just to learn its field codes, for when the
        form can't be read and no open cars have been read yet. Needs only view-records permission."""
        self.probe_error = ""
        try:
            r = self.http.get("/k/v1/records.json", params={"app": self.cfg.kintone_car_app, "query": "limit 1"})
        except Exception as e:  # noqa: BLE001
            self.probe_error = f"{e.__class__.__name__}: {e}"[:200]
            return []
        if r.status_code >= 400:
            self.probe_error = f"Kintone said {r.status_code}: {r.text[:160]}"
            return []
        recs = r.json().get("records", [])
        if not recs:
            self.probe_error = f"the app (id {self.cfg.kintone_car_app or 'blank'}) has no records"
            return []
        rec = recs[0]
        codes = sorted(k for k, f in rec.items() if not k.startswith("$") and isinstance(f, dict)
                       and f.get("type") not in self.SKIP_TYPES)
        if not self.codes:
            self.codes = codes
            self.sample = {k: str(self._v(rec, k))[:30] for k in codes}
        return codes

    def refresh_fields(self) -> None:
        """Forget found codes and the form, so the next read picks up new fields and new picks."""
        self._found, self._labels, self.codes, self.sample = {}, None, [], {}
        self.purchase_codes, self._codes_for = {}, None

    def labels(self) -> dict[str, str]:
        """Field code -> its name in Kintone, when the token may read the form (best effort)."""
        if self._labels is None:
            self._labels = {}
            try:
                r = self.http.get("/k/v1/app/form/fields.json", params={"app": self.cfg.kintone_car_app})
                self.form_error = "" if r.status_code < 400 else f"Kintone said {r.status_code}: {r.text[:160]}"
                if r.status_code < 400:
                    props = r.json().get("properties", {})
                    self._labels = {c: str(f.get("label", "")) for c, f in props.items()}
                    self.form_props = props
                    self.form_types = {c: str(f.get("type", "")) for c, f in props.items()}
                    self.form_options = {c: list(f["options"]) for c, f in props.items() if isinstance(f.get("options"), dict)}
                    self.form_codes = sorted(c for c, f in props.items() if f.get("type") not in self.SKIP_TYPES)
            except Exception as e:  # noqa: BLE001
                self.form_error = f"{e.__class__.__name__}: {e}"[:200]
        return self._labels

    # ---- low level ----------------------------------------------------------
    def _get_all(self, app: str, query: str = "") -> list[dict]:
        def written_only(recs: list[dict], ids: set[str]) -> list[dict]:
            """The kept list with just the records Jimmy wrote read again (sold cars drop out)."""
            these = " or ".join(f'$id = "{int(i)}"' for i in sorted(ids))
            new = self._read_all(app, f"({query}) and ({these})" if query else f"({these})")
            out = [r for r in recs if r["$id"]["value"] not in ids] + new
            return sorted(out, key=lambda r: int(r["$id"]["value"]))
        return self.recent.get(self._kept_key(app, query), lambda: self._read_all(app, query), written_only)

    def _kept_key(self, app: str, query: str) -> tuple:
        return (self.cfg.kintone_domain, app, query)

    def _wrote(self, app: str, rec_id: str) -> None:
        """Jimmy wrote this record: a car is read again by itself, anything else drops the kept copies."""
        if app and str(app) == str(self.cfg.kintone_car_app) and str(rec_id).isdigit():
            self.recent.touch(self._kept_key(app, self.OPEN_CAR_QUERY), str(rec_id))
        else:
            self.recent.clear()

    def _read_all(self, app: str, query: str = "", fields: list[str] | None = None) -> list[dict]:
        only = {f"fields[{i}]": c for i, c in enumerate(fields or [])}
        out: list[dict] = []
        offset, last = 0, 0
        while True:
            q = f"{query} order by $id asc limit 500 offset {offset}".strip()
            if last:  # Kintone refuses an offset over 10,000: go on from the last record number
                q = (f"({query}) and " if query else "") + f"$id > {last} order by $id asc limit 500"
            try:
                r = self.http.get("/k/v1/records.json", params={"app": app, "query": q, **only})
            except httpx.HTTPError as e:
                raise KintoneError(f"couldn't reach Kintone at {self.cfg.kintone_domain or '(KINTONE_DOMAIN is blank)'}: "
                                   f"{e.__class__.__name__}") from e
            _check(r, f"reading app {app}")
            recs = r.json()["records"]
            out.extend(recs)
            if len(recs) < 500:
                return out
            offset += 500
            if offset > 10_000 and "$id" in recs[-1]:
                last = int(recs[-1]["$id"]["value"])

    def _put(self, app: str, rec_id: str, record: dict, revision: str | None = None) -> None:
        self._wrote(app, rec_id)
        body: dict[str, Any] = {"app": app, "id": rec_id, "record": record}
        if revision:
            body["revision"] = revision
        r = self.http.put("/k/v1/record.json", json=body)
        self._wrote(app, rec_id)  # (again: a background read may have started during the write)
        _check(r, f"updating app {app} record {rec_id}")

    def _post(self, app: str, record: dict) -> str:
        if not app:
            return ""  # nothing is written, so the kept copies are still right
        self.recent.clear()
        r = self.http.post("/k/v1/record.json", json={"app": app, "record": record})
        self.recent.clear()
        _check(r, f"adding to app {app}")
        return str(r.json().get("id", ""))

    @staticmethod
    def _v(rec: dict, code: str, default: Any = "") -> Any:
        f = rec.get(code)
        if not f:
            return default
        v = f.get("value")
        if isinstance(v, list) and v and isinstance(v[0], dict) and "code" in v[0]:  # user selection
            return v[0].get("name", "")
        return v if v not in (None, "") else default

    @staticmethod
    def _num(v: Any) -> float | None:
        try:
            return float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None

    # ---- reads ------------------------------------------------------------------
    # Fields whose Kintone code Jimmy finds by name (Marc, Dec 13: "we need color",
    # "miles" and "source" in the database). The mapped code wins when the record
    # has it; otherwise the first code with one of the words (preferred words first).
    FIND = {"stock": (("stock",), ("stock",), ()),
            "vin": (("vin",), ("vin",), ()),
            "year": (("year",), ("model_year", "year"), ()),
            "make": (("make",), ("make",), ()),
            "model": (("model",), ("model",), ("year",)),
            "color": (("color", "colour"), ("ext",), ("int",)),
            "miles": (("mile", "odometer", "odo"), ("mile",), ()),
            "source": (("source", "purchased_from", "bought_from", "seller"),
                       ("source",), ("auction_date", "sale_date")),
            "buyer": (("buyer", "purchased_by", "bought_by"), ("buyer",), ()),
            "purchase_price": (("purchase", "price", "cost", "paid"), ("purchase_price", "purchase"),
                               ("date", "sale", "sold", "mmr", "recon", "retail", "list", "asking", "by", "from",
                                "transport", "fee", "_we_paid")),
            "mmr": (("mmr",), ("purchase", "buy", "bought"), ())}

    SKIP_TYPES = {"SUBTABLE", "FILE", "REFERENCE_TABLE", "GROUP", "LABEL", "SPACER", "HR", "RECORD_NUMBER",
                  "__ID__", "__REVISION__", "CREATOR", "MODIFIER", "CREATED_TIME", "UPDATED_TIME", "STATUS_ASSIGNEE",
                  "CATEGORY"}

    def _details(self, rec: dict) -> dict[str, str]:
        out: dict[str, str] = {}
        for code, f in rec.items():
            if code.startswith("$") or not isinstance(f, dict) or f.get("type") in self.SKIP_TYPES:
                continue
            v = f.get("value")
            if isinstance(v, list):
                if v and isinstance(v[0], dict):
                    if "name" not in v[0]:
                        continue  # subtable rows or files
                    v = ", ".join(str(x.get("name", "")) for x in v)
                else:
                    v = ", ".join(str(x) for x in v)
            if v in (None, ""):
                continue
            out[code] = str(v)[:300]
        return out

    def _find_code(self, rec: dict, name: str, wanted: str) -> str:
        if not self.codes:
            self.codes = sorted(k for k in rec if not k.startswith("$"))
            self.sample = {k: str(self._v(rec, k))[:30] for k in self.codes
                           if not isinstance((rec.get(k) or {}).get("value"), list)
                           or (rec[k]["value"] and isinstance(rec[k]["value"][0], dict) and "code" in rec[k]["value"][0])}
        code = self._pick(rec, name, wanted)
        self.used[name] = code if code in rec else ""
        return code

    def _pick(self, rec: dict, name: str, wanted: str) -> str:
        picked = getattr(self.cfg, "field_picks", {}).get(name)  # chosen on Owner settings
        if picked:
            return picked
        if wanted in rec:
            return wanted
        if name not in self._found:
            words, prefer, avoid = self.FIND[name]
            codes = [k for k in rec if any(w in k.lower() for w in words) and not any(a in k.lower() for a in avoid)]
            codes.sort(key=lambda k: (0 if any(p in k.lower() for p in prefer) else 1, len(k)))
            self._found[name] = codes[0] if codes else ""
        return self._found[name] or wanted

    def _purchase_codes(self, rec: dict) -> dict[str, str]:
        """Where each Purchase Type item is (purchase.find_codes): found once per read by its
        name in Kintone; an owner's pick on Owner settings wins."""
        if not self.purchase_codes:
            picks = getattr(self.cfg, "purchase_picks", {})
            sig = (tuple((k, str(f.get("type", ""))) for k, f in rec.items() if isinstance(f, dict)), id(self._labels),
                   tuple(sorted(picks.items())))
            if self._labels is not None and self._codes_for and self._codes_for[0] == sig:  # same fields as last time
                self.purchase_codes = dict(self._codes_for[1])
                return self.purchase_codes
            try:
                names = self.labels()
            except Exception:  # noqa: BLE001
                names = {}
            types = dict(self.form_types)
            for k, f in rec.items():
                if isinstance(f, dict) and not k.startswith("$"):
                    types.setdefault(k, str(f.get("type", "")))
            self.file_codes = sorted(c for c, t in types.items() if t == "FILE")
            self.purchase_codes = purchase.find_codes(types, names, picks)
            self._codes_for = ((sig[0], id(self._labels), sig[2]), dict(self.purchase_codes))
        return self.purchase_codes

    def download(self, file_key: str) -> tuple[bytes, str] | None:
        """One file from a Kintone record (CR report, Carfax, photo), read with Jimmy's API token."""
        try:
            r = self.http.get("/k/v1/file.json", params={"fileKey": file_key})
        except httpx.HTTPError:
            return None
        if r.status_code >= 400:
            return None
        return r.content, r.headers.get("content-type", "application/octet-stream").split(";")[0]

    def _car(self, r: dict) -> Car:
        """One Inventory record as a Car, with the recon steps in its own table."""
        cf = {**self.fm["car"], **CAR_OVERRIDES}
        cid = r["$id"]["value"]
        car = Car(
            id=cid,
            stock=str(self._v(r, self._find_code(r, "stock", cf["stock"]))),
            vin=str(self._v(r, self._find_code(r, "vin", cf["vin"]))),
            year=str(self._v(r, self._find_code(r, "year", cf["year"]))),
            make=str(self._v(r, self._find_code(r, "make", cf["make"]))),
            model=str(self._v(r, self._find_code(r, "model", cf["model"]))),
            status=self._v(r, cf["status"], "IN STOCK"),
            purchase_date=_d(self._v(r, cf["purchase_date"], None)),
            sold_date=_d(self._v(r, cf["sold_date"], None)),
            color=str(self._v(r, self._find_code(r, "color", cf.get("color", "color")))),
            miles=_int(self._v(r, self._find_code(r, "miles", cf.get("miles", "miles")), None)),
            body=str(self._v(r, cf.get("body", "body_style"))),
            source=str(self._v(r, self._find_code(r, "source", cf.get("source", "source")))),
            buyer=str(self._v(r, self._find_code(r, "buyer", cf.get("buyer", "buyer")))),
            purchase_price=_money(self._v(r, self._find_code(r, "purchase_price",
                                                             cf.get("purchase_price", "purchase_price")), None)),
            mmr=_money(self._v(r, self._find_code(r, "mmr", cf.get("mmr", "mmr")), None)),
            current_location=self._v(r, cf["current_location"]),
            location_type=self._v(r, cf["location_type"]),
            location_since=_dt(self._v(r, cf["location_since"], None)),
            location_source=self._v(r, cf["location_source"]),
            next_destination=self._v(r, cf["next_destination"]),
            target_sale=_d(self._v(r, cf["target_sale"], None)),
            est_ready_date=_d(self._v(r, cf["est_ready_date"], None)),
            friday_slips=int(self._num(self._v(r, cf["friday_slips"], 0)) or 0),
            gps_lat=self._num(self._v(r, cf["gps_lat"], None)),
            gps_lng=self._num(self._v(r, cf["gps_lng"], None)),
            gps_at=_dt(self._v(r, cf["gps_at"], None)),
            gps_by=self._v(r, cf["gps_by"]),
            off_track=self._v(r, cf["off_track"]),
            off_track_reason=self._v(r, cf["off_track_reason"]),
            days_behind=int(self._num(self._v(r, cf["days_behind"], 0)) or 0),
            jimmy_page=self._v(r, cf["jimmy_page"]),
            checkin_inspection=str(self._v(r, cf.get("checkin_inspection", "checkin_inspection"))),
            final_inspection=str(self._v(r, cf.get("final_inspection", "final_inspection"))),
            walkaround_video=str(self._v(r, cf.get("walkaround_video", "walkaround_video"))),
        )
        car.details = self._details(r)
        car.purchase = purchase.extract(r, self._purchase_codes(r))
        if not self.cfg.kintone_steps_app:
            rows = r.get(cf["steps_subtable"], {}).get("value", [])
            for i, row in enumerate(rows):
                sid = f"{cid}:{row['id']}"
                self._step_rows[sid] = (cid, row["id"])
                car.steps.append(self._step_from(row["value"], sid, cid, i))
        return car

    def one_car(self, vin: str = "", stock: str = "", car_id: str = "") -> Car | None:
        """One car whatever its status, read by itself: snapshot() only has the cars in stock and pending, so a
        sold car's page asks for its record here (soldcar.py). The record with the latest sale when a VIN has more than one. Read only."""
        cf = {**self.fm["car"], **CAR_OVERRIDES}
        if car_id:
            if not str(car_id).isdigit():
                return None
            query = f'$id = "{car_id}"'
        else:
            name, value = ("vin", vin) if vin else ("stock", stock)
            code = self.used.get(name) or getattr(self.cfg, "field_picks", {}).get(name) or cf[name]
            if not re.fullmatch(r"[A-Za-z0-9 ./_-]{1,40}", value or ""):
                return None
            query = f'{code} = "{value}"'
        app = self.cfg.kintone_car_app
        recs = self.recent.get(self._kept_key(app, "one:" + query), lambda: self._read_all(app, query))
        if not recs:
            return None
        sold = self._items().get("sold_on") or cf["sold_date"]  # found by its name, as the Titles page does

        def when(r: dict) -> date:
            return _d(self._v(r, cf["sold_date"], None)) or _d(self._v(r, sold, None)) or date.min
        rec = max(recs, key=lambda r: (when(r), int(r["$id"]["value"])))  # A98079 has an empty copy dated 1900 (Dec 23)
        car = self._car(rec)
        if not self._v(rec, cf["status"]):  # blank isn't in stock: OPEN_CAR_QUERY leaves it off every list
            car.status = NO_STATUS
        car.sold_date = car.sold_date or _d(self._v(rec, sold, None))
        if self.cfg.kintone_steps_app:
            q = f'{self.fm["step"]["car_ref"]} in ("{car.id}")'
            for i, r in enumerate(self.recent.get(self._kept_key(self.cfg.kintone_steps_app, q),
                                                  lambda: self._read_all(self.cfg.kintone_steps_app, q))):
                car.steps.append(self._step_from(r, r["$id"]["value"], car.id, i))
        return car

    def snapshot(self) -> Snapshot:
        self.purchase_codes = {}
        cf, sf = {**self.fm["car"], **CAR_OVERRIDES}, self.fm["step"]
        cars_raw = self._get_all(self.cfg.kintone_car_app, self.OPEN_CAR_QUERY)
        cars: dict[str, Car] = {}
        for r in cars_raw:
            cars[r["$id"]["value"]] = self._car(r)
        if self.cfg.kintone_steps_app:
            ids = ",".join(f'"{c}"' for c in cars) or '"0"'
            for i, r in enumerate(self._get_all(self.cfg.kintone_steps_app, f"{sf['car_ref']} in ({ids})")):
                cid = str(self._v(r, sf["car_ref"]))
                if cid in cars:
                    cars[cid].steps.append(self._step_from(r, r["$id"]["value"], cid, i))
        vendors = [self._person(r, "vendor") for r in self._get_all(self.cfg.kintone_vendors_app)] \
            if self.cfg.kintone_vendors_app else []
        team = [self._person(r, "team") for r in self._get_all(self.cfg.kintone_team_app)] \
            if self.cfg.kintone_team_app else []
        return Snapshot(cars=list(cars.values()), vendors=vendors, team=team)

    def _items(self) -> dict[str, str]:
        """Purchase item -> field code; from the form when no open car has been read yet."""
        if self.purchase_codes:
            return dict(self.purchase_codes)
        names = self.labels()
        return purchase.find_codes(self.form_types, names, getattr(self.cfg, "purchase_picks", {}))

    VOID_AGAIN = 600  # seconds before the form is read again to see whether the choice was added

    def void_choice(self, now: bool = False) -> str:
        """The Status choice for an undone purchase, spelled the way Kintone has it; "" when it has none. Kintone
        refuses a whole search that names a choice it doesn't have, so nothing asks for Voided before this says so."""
        code = {**self.fm["car"], **CAR_OVERRIDES}["status"]

        def look() -> str:
            self.labels()
            return next((o for o in self.form_options.get(code, []) if is_void(o)), "")
        found = look()
        if not found and (now or time.monotonic() - self._void_asked > self.VOID_AGAIN):
            self._void_asked, self._labels = time.monotonic(), None
            found = look()
        return found

    def _left(self) -> str:
        """The statuses that aren't a sale, for a search: in stock, pending, and Voided once Kintone has it."""
        void = self.void_choice()
        return 'not in ("IN STOCK", "PENDING"' + (f', "{void}"' if void else "") + ")"

    def voided_records(self) -> list[dict]:
        """Every car whose purchase was undone (carstatus.py). Read only."""
        void = self.void_choice()
        if not void:
            return []
        cf = {**self.fm["car"], **CAR_OVERRIDES}
        ident = {k: self.used.get(k) or getattr(self.cfg, "field_picks", {}).get(k) or cf[k]
                 for k in ("stock", "vin", "year", "make", "model")}
        query, fields = f'{cf["status"]} in ("{void}")', sorted({"$id", *ident.values()})
        recs = self.recent.get((self.cfg.kintone_domain, self.cfg.kintone_car_app, query, tuple(fields)),
                               lambda: self._read_all(self.cfg.kintone_car_app, query, fields))
        return [{"car_id": r["$id"]["value"], **{k: str(self._v(r, c)) for k, c in ident.items()}} for r in recs]

    def sold_undated(self, since: date) -> list[dict]:
        """Cars someone set to SOLD in Kintone with no Sold Date, changed since a date. sold_records can't find these.
        Kintone's own Updated datetime keeps years of old records out; an app without that field gives none."""
        cf = {**self.fm["car"], **CAR_OVERRIDES}
        items = self._items()
        self.labels()  # reads the form (field types) once
        changed = next((c for c, t in self.form_types.items() if t == "UPDATED_TIME"), "")
        if not changed:
            return []
        ident = {k: self.used.get(k) or getattr(self.cfg, "field_picks", {}).get(k) or cf[k]
                 for k in ("stock", "vin", "year", "make", "model")}
        query = (f'{items.get("sold_on") or cf["sold_date"]} = "" and {cf["status"]} not in ("IN STOCK", "PENDING") '
                 f'and {changed} >= "{since.isoformat()}T00:00:00Z"')
        fields = sorted({"$id", cf["status"], *ident.values()})
        recs = self.recent.get((self.cfg.kintone_domain, self.cfg.kintone_car_app, query, tuple(fields)),
                               lambda: self._read_all(self.cfg.kintone_car_app, query, fields))
        return [{"car_id": r["$id"]["value"], **{k: str(self._v(r, c)) for k, c in ident.items()}} for r in recs
                if str(self._v(r, cf["status"])).strip().upper() == "SOLD"]

    def sale_cars(self, days: list[date], sold_on: date, ids: list[str]) -> list[Car]:
        """The cars of one auction, whatever their status now, for the results email (auctionresults.py): on the run
        (Target Run Date or RUN DATE on one of these days), sold that day, or one of these records. Read only; steps
        kept in their own app aren't read."""
        cf = {**self.fm["car"], **CAR_OVERRIDES}
        run = {cf["target_sale"]} | {c for c, label in self.labels().items() if label.strip().upper() == "RUN DATE"}
        known = self.form_types  # empty when the form can't be read: then only the mapped fields are asked for
        parts = [f'{c} = "{d.isoformat()}"' for c in sorted(run) if not known or c in known for d in days]
        sold = self._items().get("sold_on") or cf["sold_date"]
        parts.append(f'{sold} = "{sold_on.isoformat()}"')
        nums = [f'"{int(i)}"' for i in ids if str(i).isdigit()]
        if nums:
            parts.append(f"$id in ({', '.join(nums)})")
        query = " or ".join(parts)
        recs = self.recent.get((self.cfg.kintone_domain, self.cfg.kintone_car_app, query),
                               lambda: self._read_all(self.cfg.kintone_car_app, query))
        out = []
        for r in recs:
            car = self._car(r)
            car.sold_date = car.sold_date or _d(self._v(r, sold, None))
            out.append(car)
        return out

    def sold_since(self, since: date) -> list[Car]:
        """Every car sold since a date with all its fields, for the profit recommendations (profitplan.py). Read only;
        steps kept in their own app aren't read."""
        cf = {**self.fm["car"], **CAR_OVERRIDES}
        sold = self._items().get("sold_on") or cf["sold_date"]
        query = f'{sold} >= "{since.isoformat()}" and {cf["status"]} {self._left()}'
        recs = self.recent.get((self.cfg.kintone_domain, self.cfg.kintone_car_app, query),
                               lambda: self._read_all(self.cfg.kintone_car_app, query))
        out = []
        for r in recs:
            car = self._car(r)
            car.sold_date = car.sold_date or _d(self._v(r, sold, None))
            out.append(car)
        return out

    def sold_records(self, since: date) -> list[dict]:
        """Cars sold since a date, for the Titles page (titles.py) and payments for older sales (paymatch.py): they've left
        OPEN_CAR_QUERY, so snapshot() never has them. Read only. Only the few fields those show are asked for."""
        cf = {**self.fm["car"], **CAR_OVERRIDES}
        items = self._items()
        sold = items.get("sold_on") or cf["sold_date"]
        ident = {k: self.used.get(k) or getattr(self.cfg, "field_picks", {}).get(k) or cf[k]
                 for k in ("stock", "vin", "year", "make", "model", "source")}
        for k in ("color", "buyer"):  # only a field the cars in stock are known to have (search.py, titles.py)
            if self.used.get(k):
                ident[k] = self.used[k]
        keep = {k: c for k, c in items.items() if k in purchase.TITLE_KEYS or k == "sold_price"}
        fields = sorted({"$id", sold, *ident.values(), *keep.values()})
        query = f'{sold} >= "{since.isoformat()}" and status {self._left()}'
        recs = self.recent.get((self.cfg.kintone_domain, self.cfg.kintone_car_app, query, tuple(fields)),
                               lambda: self._read_all(self.cfg.kintone_car_app, query, fields))
        return [{"car_id": r["$id"]["value"], **{k: str(self._v(r, c)) for k, c in ident.items()},
                 "sold_date": str(self._v(r, sold))[:10], "purchase": purchase.extract(r, keep)} for r in recs]

    def _step_from(self, rec: dict, sid: str, cid: str, order: int) -> Step:
        sf = self.fm["step"]
        files = self._v(rec, sf["invoice_file"], [])
        return Step(
            id=sid,
            car_id=cid,
            type=self._v(rec, sf["type"]),
            owner=self._v(rec, sf["owner"]),
            vendor=self._v(rec, sf["vendor"]),
            drop_off=_d(self._v(rec, sf["drop_off"], None)),
            due=_d(self._v(rec, sf["due"], None)),
            original_due=_d(self._v(rec, sf["original_due"], None)),
            completed=_d(self._v(rec, sf["completed"], None)),
            status=self._v(rec, sf["status"], "Not scheduled"),
            estimate=self._num(self._v(rec, sf["estimate"], None)),
            invoice_amount=self._num(self._v(rec, sf["invoice_amount"], None)),
            has_invoice_file=bool(files),
            invoice_expected=self._v(rec, sf["invoice_expected"], "Yes") != "No",
            bill_status=self._v(rec, sf["bill_status"], "None"),
            last_contact=_dt(self._v(rec, sf["last_contact"], None)),
            date_changes=int(self._num(self._v(rec, sf["date_changes"], 0)) or 0),
            waiting_on=self._v(rec, sf["waiting_on"]),
            slip_reason=self._v(rec, sf["slip_reason"]),
            notes=self._v(rec, sf["notes"]),
            order=order,
            before_photos=int(self._num(self._v(rec, sf["before_photos"], 0)) or 0),
            after_photos=int(self._num(self._v(rec, sf["after_photos"], 0)) or 0),
            photos_link=self._v(rec, sf["photos_link"]),
            estimate_status=self._v(rec, sf["estimate_status"]),
            approved_estimate=self._num(self._v(rec, sf["approved_estimate"], None)),
            approval_tier=self._v(rec, sf["approval_tier"]),
            estimate_approved_by=self._v(rec, sf["estimate_approved_by"]),
            estimate_approved_at=_dt(self._v(rec, sf["estimate_approved_at"], None)),
            done_reported=_d(self._v(rec, sf["done_reported"], None)),
            ready_to_pay=_d(self._v(rec, sf["ready_to_pay"], None)),
            pay_by=_d(self._v(rec, sf["pay_by"], None)),
            planned_due=_d(self._v(rec, sf["planned_due"], None)),
            job_status=self._v(rec, sf["job_status"]),
        )

    def _person(self, r: dict, kind: str) -> Person:
        f = self.fm[kind]
        p = Person(
            id=r["$id"]["value"],
            name=str(self._v(r, f["name"])),
            kind=kind,
            mobile=str(self._v(r, f["mobile"])),
            email=str(self._v(r, f["email"])),
            contact_status=self._v(r, f["contact_status"], "Active"),
        )
        if kind == "vendor":
            p.opted_in = self._v(r, f["opted_in"], "No") == "Yes"
            p.flag = self._v(r, f["flag"], "No")
            p.on_site = self._v(r, f["on_site"], "No") == "Yes"
            for row in r.get(f["turnaround"], {}).get("value", []):
                v = row["value"]
                t = self._v(v, "step_type")
                if t:
                    days = self._num(self._v(v, "days", None))
                    price = self._num(self._v(v, "price", None))
                    if days is not None:
                        p.turnaround_days[t] = int(days)
                    if price is not None:
                        p.standard_price[t] = price
        else:
            p.role = self._v(r, f["role"])
            p.approval_limit = self._num(self._v(r, f["limit"], 0)) or 0.0
        return p

    # ---- writes -------------------------------------------------------------------
    @staticmethod
    def _enc(v: Any) -> Any:
        if isinstance(v, bool):
            return "Yes" if v else "No"
        if isinstance(v, datetime):
            return v.strftime("%Y-%m-%dT%H:%M:%SZ") if v.tzinfo else v.isoformat()
        if isinstance(v, date):
            return v.isoformat()
        if v is None:
            return ""
        return v

    def _encode(self, section: str, changes: dict[str, Any]) -> dict:
        _guard(changes)
        f = {**self.fm[section], **CAR_OVERRIDES} if section == "car" else self.fm[section]
        return {f[k]: {"value": self._enc(v)} for k, v in changes.items() if k in f}

    def update_car(self, car_id: str, changes: dict[str, Any]) -> None:
        rec = self._encode("car", changes)
        if rec:
            self._put(self.cfg.kintone_car_app, car_id, rec)

    def code_of(self, name: str) -> str:
        """The field code of a car detail ("stock", "vin", "miles"...), as the last read found it."""
        cf = {**self.fm["car"], **CAR_OVERRIDES}
        return self.used.get(name) or getattr(self.cfg, "field_picks", {}).get(name) or cf.get(name, name)

    def form_fields(self) -> dict[str, dict]:
        self.labels()
        return self.form_props

    def write_fields(self, car_id: str, values: dict[str, Any]) -> None:
        """Fields by their own code, as a person typed them on Edit all fields (addcar.py). All saved, or none."""
        self._put(self.cfg.kintone_car_app, car_id, {c: {"value": self._enc(v)} for c, v in values.items()})

    def add_car(self, values: dict[str, Any]) -> str:
        """A new Inventory record, by field code (addcar.py). Returns its number."""
        return self._post(self.cfg.kintone_car_app, {c: {"value": self._enc(v)} for c, v in values.items()})

    def raw_fields(self, car_id: str) -> dict[str, Any]:
        """One record as it's kept: field code -> value."""
        r = self.http.get("/k/v1/record.json", params={"app": self.cfg.kintone_car_app, "id": car_id})
        _check(r, f"reading record {car_id}")
        return {c: f.get("value") for c, f in r.json()["record"].items() if isinstance(f, dict) and not c.startswith("$")}

    def set_status(self, car_id: str, status: str, sold_date: date | None = None, sold_price: float | None = None,
                   clear_sale: bool = False, sold_to: str = "") -> None:
        """The car's own Status, Sold Date and Sold Price, in one write: all of them or none (carstatus.py). The Sold
        Date goes to the field sold_records reads, so a car marked sold in Jimmy is found there."""
        cf = {**self.fm["car"], **CAR_OVERRIDES}
        if is_void(status):
            status = self.void_choice() or self.void_choice(now=True)
            if not status:
                raise KintoneError(NO_VOID)
        rec: dict[str, Any] = {cf["status"]: {"value": status}}
        if sold_date or sold_price or clear_sale:
            items = self._items()
            price = items.get("sold_price")
            if not price or self.form_types.get(price) == "CALC":
                raise KintoneError("Jimmy can't find a Sold Price field it can fill in")
            rec[items.get("sold_on") or cf["sold_date"]] = {"value": self._enc(sold_date)}
            rec[price] = {"value": "" if sold_price is None else f"{sold_price:.2f}"}
            code = self.sold_to_code() if sold_to else ""
            choice = next((o for o in self.form_options.get(code, [sold_to]) if o.strip().lower() == sold_to.lower()), "")
            if code and choice:  # one Kintone has: it refuses the whole write over a choice it doesn't know
                rec[code] = {"value": choice}
        self._put(self.cfg.kintone_car_app, car_id, rec)

    def sold_to_code(self) -> str:
        """The "Sold To" field (Manheim, OVE ...), when it's one Jimmy can type in."""
        return next((c for c, name in self.labels().items() if name.strip().lower() == "sold to"
                     and self.form_types.get(c) in ("SINGLE_LINE_TEXT", "DROP_DOWN", "RADIO_BUTTON")), "")

    def update_step(self, step_id: str, changes: dict[str, Any]) -> None:
        rec = self._encode("step", changes)
        if not rec:
            return
        if self.cfg.kintone_steps_app:
            self._put(self.cfg.kintone_steps_app, step_id, rec)
            return
        car_id, row_id = self._step_rows[step_id]
        sub = self.fm["car"]["steps_subtable"]
        r = self.http.get("/k/v1/record.json", params={"app": self.cfg.kintone_car_app, "id": car_id})
        r.raise_for_status()
        full = r.json()["record"]
        rows = _steps_rows(full, sub)
        for row in rows:
            if row["id"] == row_id:
                row["value"].update(rec)
        # Send every row back (rows left out would be deleted), only editable fields.
        clean_rows = [
            {"id": row["id"], "value": {k: {"value": v["value"]} for k, v in row["value"].items()}}
            for row in rows
        ]
        self._put(self.cfg.kintone_car_app, car_id, {sub: {"value": clean_rows}}, full["$revision"]["value"])

    def reorder_steps(self, car_id: str, step_ids: list[str]) -> None:
        """Reorder the Recon Steps rows on the car (subtable mode). Rows keep
        their ids and values; the record revision guards against overwriting
        someone else's edit."""
        if self.cfg.kintone_steps_app:
            raise NotImplementedError("step order lives in the subtable; separate steps app has no order field")
        sub = self.fm["car"]["steps_subtable"]
        r = self.http.get("/k/v1/record.json", params={"app": self.cfg.kintone_car_app, "id": car_id})
        r.raise_for_status()
        full = r.json()["record"]
        rows = _steps_rows(full, sub)
        pos = {self._step_rows.get(sid, (None, None))[1]: i for i, sid in enumerate(step_ids)}
        rows.sort(key=lambda row: pos.get(row["id"], len(pos)))
        clean_rows = [{"id": row["id"], "value": {k: {"value": v["value"]} for k, v in row["value"].items()}}
                      for row in rows]
        self._put(self.cfg.kintone_car_app, car_id, {sub: {"value": clean_rows}}, full["$revision"]["value"])

    def add_step(self, car_id: str, values: dict[str, Any]) -> str:
        """Add a Recon Steps row (inspection Fails become steps). Subtable mode:
        every existing row is sent back unchanged with the new one at the end,
        guarded by the record revision; then the record is read again to learn
        the new row's id. Returns the step id Jimmy uses."""
        rec = self._encode("step", values)
        if self.cfg.kintone_steps_app:
            rec[self.fm["step"]["car_ref"]] = {"value": car_id}
            return self._post(self.cfg.kintone_steps_app, rec)
        sub = self.fm["car"]["steps_subtable"]
        r = self.http.get("/k/v1/record.json", params={"app": self.cfg.kintone_car_app, "id": car_id})
        r.raise_for_status()
        full = r.json()["record"]
        rows = _steps_rows(full, sub)
        before = {row["id"] for row in rows}
        clean_rows = [{"id": row["id"], "value": {k: {"value": v["value"]} for k, v in row["value"].items()}}
                      for row in rows] + [{"value": rec}]
        self._put(self.cfg.kintone_car_app, car_id, {sub: {"value": clean_rows}}, full["$revision"]["value"])
        r = self.http.get("/k/v1/record.json", params={"app": self.cfg.kintone_car_app, "id": car_id})
        r.raise_for_status()
        new = [row["id"] for row in r.json()["record"][sub]["value"] if row["id"] not in before]
        if not new:
            raise RuntimeError("Kintone did not return the new recon step row")
        sid = f"{car_id}:{new[-1]}"
        self._step_rows[sid] = (car_id, new[-1])
        return sid

    def set_run_numbers(self, field: str, numbers: dict[str, str]) -> None:
        """Run # on several cars at once (runorder.py). Kintone saves a batch of up to 100 all together or not at all."""
        app, ids = self.cfg.kintone_car_app, list(numbers)
        for i in range(0, len(ids), 100):
            part = ids[i:i + 100]
            r = self.http.put("/k/v1/records.json", json={"app": app, "records": [
                {"id": cid, "record": {field: {"value": numbers[cid]}}} for cid in part]})
            self.recent.clear()
            _check(r, "saving run numbers")

    def update_person(self, person: Person, changes: dict[str, Any]) -> None:
        app = self.cfg.kintone_vendors_app if person.kind == "vendor" else self.cfg.kintone_team_app
        rec = self._encode(person.kind, changes)
        if app and rec:
            self._put(app, person.id, rec)

    def add_message_log(self, row: dict[str, Any]) -> None:
        self._post(self.cfg.kintone_message_log_app, {k: {"value": self._enc(v)} for k, v in row.items()})

    def add_date_change(self, row: dict[str, Any]) -> None:
        self._post(self.cfg.kintone_date_log_app, {k: {"value": self._enc(v)} for k, v in row.items()})

    def attach_invoice(self, step_id: str, filename: str, content: bytes, content_type: str) -> None:
        r = self.http.post("/k/v1/file.json", files={"file": (filename, content, content_type)})
        r.raise_for_status()
        key = r.json()["fileKey"]
        self.update_step(step_id, {"invoice_file": [{"fileKey": key}]})
