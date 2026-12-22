"""Reference lists from one Google Sheet, "Jimmy Lists" (Marc, Dec 10), instead
of extra Kintone apps. Kintone keeps only the Inventory app (cars + the Recon
Steps table) with plain text fields.

Tabs and headers (row 1 of each tab; extra columns are ignored, column order
doesn't matter, header case doesn't matter):

  Vendors        Name | Contact Name | Mobile | Email | Step Types | Turnaround Days |
                 Works On Site | Text Opt-In | Opt-In Date | Contact Status
  Team           Name | Mobile | Email | Role | Department | Approval Limit | Contact Status |
                 Digest Times | Approval Times | Text Mode | Daily Text Limit | Inspects |
                 Prompt Permission (last six optional)
  Price Book     Service Item | Step Type | Vendor | Book Price | Unit | Effective Date | Set By
  Locations      Name | Type | Address | Notes
  Step Templates Template | Order | Step Type | Default Vendor
  Settings       Setting | Value
  Goals          Goal | Target | Warning Level | Alert | Effective Date
  Vendor Stats   written by Jimmy: Vendor | Open Cars | Late Now | Date Changes 30d |
                 Avg Slip Days | Flag | (scorecard: Type ... Score | Trend | Recommendation) | Updated

Turnaround Days is either one number for every step type, or per type:
"BodyShop=7, Mechanical=5". Role is Staff, Manager, Owner, Buyer, Driver, Check-in
Inspector, Final Inspector or Inspector (both). Inspects (Check-in, Final or Both)
lets someone with another role, like a manager, do inspections too. Prompt Permission
(Yes/No) lets someone use Ask Jimmy; blank means owners yes, everyone else no.
A Price Book row with Vendor "Any" applies to every vendor; a vendor's own row
wins. Book price for a step type is the row whose Service Item is blank or
"Standard".

Every read is checked. Rows with problems (bad phone, duplicate name, unknown
role) are skipped and reported; if a whole tab is missing or unreadable, Jimmy
keeps the last good copy. Problems are texted to Marc once per version, and
every new version of the sheet is saved in the event log.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Protocol

import httpx

from .config import Config
from .models import OPEN_STATUSES, Person, Snapshot
from .util import norm_phone

TABS = ["Vendors", "Team", "Price Book", "Locations", "Step Templates", "Settings", "Goals"]
REQUIRED = {
    "Vendors": ["name", "mobile"],
    "Team": ["name", "mobile", "role"],
    "Price Book": ["step type", "vendor", "book price"],
    "Locations": ["name", "type"],
    "Step Templates": ["template", "order", "step type"],
    "Settings": ["setting", "value"],
    "Goals": ["goal", "target"],
}
ROLES = {"staff", "manager", "owner", "driver", "buyer", "inspector", "check-in inspector", "final inspector",
         # role tags (jimmy/roles.py, Dec 17); several per person are ticked on Settings > People
         "admin", "billing", "check in / final check", "parts", "arbitration", "internal detail", "internal wash",
         "internal mechanic", "internal wheel", "internal misc"}
STATS_TAB = "Vendor Stats"
STATS_HEADER = ["Vendor", "Open Cars", "Late Now", "Date Changes 30d", "Avg Slip Days", "Flag", "Updated"]
# Vendor scorecard columns (scorecard.py) go between Flag and Updated.

# Settings tab: label (or the attribute name itself) -> Config attribute
SETTING_KEYS = {
    "days before due to remind": "remind_days_before_due",
    "nudges before manager": "nudges_before_manager",
    "days late before owner escalation": "owner_escalation_days_late",
    "no-response business hours": "no_response_business_hours",
    "transport days between vendors": "transport_days_between_vendors",
    "second quote over": "second_quote_over",
    "manager approval limit": "default_manager_limit",
    "car total owner limit": "car_total_owner_limit",
    "over book % to owner": "over_book_pct_owner",
    "manager nudge hours": "manager_nudge_hours",
    "manager escalate hours": "manager_escalate_hours",
    "owner escalate hours": "owner_escalate_hours",
    "second quote wait business days": "second_quote_wait_business_days",
    "payment terms days": "payment_terms_days",
    "overhead per car per day": "daily_overhead_cost",
    "interest per car per day": "daily_interest_cost",
    "tasks shown at a time": "page_top_tasks",
    "days lost when a car misses its sale": "missed_sale_days",
    "flag changes per car": "flag_changes_per_car",
    "flag changes per 30 days": "flag_changes_per_30d",
    "flag average slip days": "flag_avg_slip_days",
    "max messages per run": "max_messages_per_run",
    "escalation owner": "escalation_owner",
    "escalation backup": "escalation_backup",
    "nudges before escalating": "nudges_before_manager",
    "days past due to owner": "owner_escalation_days_late",
    "no-response hours": "no_response_business_hours",
    "days to wait for invoice": "invoice_wait_days",
    "estimate tolerance": "over_book_pct_owner",
    "dispatcher": "dispatcher",
    "home location": "home_location",
    "auction location": "auction_location",
}


class SheetSource(Protocol):
    def fetch(self) -> dict[str, list[list[str]]]: ...
    def write_tab(self, tab: str, rows: list[list[Any]]) -> None: ...
    def update_cell(self, tab: str, row: int, col: int, value: str) -> None: ...


@dataclass
class FakeSheet:
    tabs: dict[str, list[list[str]]]
    writes: list[tuple] = field(default_factory=list)

    def fetch(self) -> dict[str, list[list[str]]]:
        return json.loads(json.dumps(self.tabs))

    def write_tab(self, tab: str, rows: list[list[Any]]) -> None:
        self.tabs[tab] = [[str(c) for c in r] for r in rows]
        self.writes.append(("tab", tab))

    def update_cell(self, tab: str, row: int, col: int, value: str) -> None:
        t = self.tabs[tab]
        while len(t[row]) <= col:
            t[row].append("")
        t[row][col] = value
        self.writes.append(("cell", tab, row, col, value))


class GoogleSheet:
    """Sheets API v4 with a service account. Share the sheet with the service
    account's email as Editor (Jimmy writes Vendor Stats and contact fixes).

    The sheet is cfg.sheet_id, read on every call, so a link pasted in Owner
    settings applies on the next read (sheetsetup.py). Tab names are matched
    loosely ("vendors " finds Vendors), and a tab that isn't there is left out
    instead of failing the whole read, so the checks in parse() can say which."""

    def __init__(self, cfg: Config, client: httpx.Client | None = None):
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account

        info = json.loads(cfg.google_service_account_json)
        self._creds = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
        self._Request = Request
        self.cfg = cfg
        self.http = client or httpx.Client(base_url="https://sheets.googleapis.com/v4/spreadsheets", timeout=30)
        self._names: dict[str, str] = {}  # Jimmy's tab name -> the name on the sheet

    @property
    def sheet_id(self) -> str:
        return self.cfg.sheet_id

    def _h(self) -> dict:
        if not self._creds.valid:
            self._creds.refresh(self._Request())
        return {"Authorization": f"Bearer {self._creds.token}"}

    def tab_names(self) -> list[str]:
        r = self.http.get(f"/{self.sheet_id}", params={"fields": "properties.title,sheets.properties.title"},
                          headers=self._h())
        r.raise_for_status()
        return [s["properties"]["title"] for s in r.json().get("sheets", [])]

    def _map(self, names: list[str]) -> dict[str, str]:
        by = {tab_key(n): n for n in names}
        self._names = {t: by[tab_key(t)] for t in TABS + [STATS_TAB] if tab_key(t) in by}
        return self._names

    def _q(self, tab: str) -> str:
        return "'" + self._names.get(tab, tab).replace("'", "''") + "'"

    def fetch(self) -> dict[str, list[list[str]]]:
        names = self._map(self.tab_names())
        want = [t for t in TABS if t in names]
        if not want:
            return {}
        params = [("ranges", self._q(t)) for t in want] + [("valueRenderOption", "FORMATTED_VALUE")]
        r = self.http.get(f"/{self.sheet_id}/values:batchGet", params=params, headers=self._h())
        r.raise_for_status()
        back = {tab_key(v): k for k, v in names.items()}
        out = {}
        for vr in r.json().get("valueRanges", []):
            tab = vr["range"].rsplit("!", 1)[0].strip("'").replace("''", "'")
            out[back.get(tab_key(tab), tab)] = vr.get("values", [])
        return out

    def write_tab(self, tab: str, rows: list[list[Any]]) -> None:
        if tab not in self._names:
            self._map(self.tab_names())
        if tab not in self._names:
            # Jimmy's own output tab (Vendor Stats): add it if the sheet doesn't have one yet
            self.http.post(f"/{self.sheet_id}:batchUpdate", headers=self._h(),
                           json={"requests": [{"addSheet": {"properties": {"title": tab}}}]}).raise_for_status()
            self._names[tab] = tab
        q = self._q(tab)
        self.http.post(f"/{self.sheet_id}/values/{q}:clear", headers=self._h()).raise_for_status()
        self.http.put(f"/{self.sheet_id}/values/{q}!A1", params={"valueInputOption": "RAW"}, headers=self._h(),
                      json={"values": [[str(c) for c in r] for r in rows]}).raise_for_status()

    def update_cell(self, tab: str, row: int, col: int, value: str) -> None:
        a1 = f"{self._q(tab)}!{_col(col)}{row + 1}"
        self.http.put(f"/{self.sheet_id}/values/{a1}", params={"valueInputOption": "RAW"}, headers=self._h(),
                      json={"values": [[value]]}).raise_for_status()


def tab_key(name: str) -> str:
    """Tab names match whatever the case and spacing ("price  book " is Price Book)."""
    return " ".join((name or "").split()).lower()


def _col(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


# ---------------------------------------------------------------------------
@dataclass
class Lists:
    vendors: list[Person] = field(default_factory=list)
    team: list[Person] = field(default_factory=list)
    price_book: list[dict] = field(default_factory=list)
    locations: list[dict] = field(default_factory=list)
    templates: dict[str, list[dict]] = field(default_factory=dict)
    settings: dict[str, str] = field(default_factory=dict)
    goals: list[dict] = field(default_factory=list)
    rows: dict[tuple[str, str], int] = field(default_factory=dict)  # (tab, name) -> row index
    headers: dict[str, list[str]] = field(default_factory=dict)


# Other spellings accepted for a header (the setup doc's names) -> the name Jimmy uses
ALIASES = {
    "vendor name": "name", "location name": "name", "template name": "template",
    "location type": "type", "standard price": "book price", "default days": "turnaround days",
    "bill approval limit": "approval limit", "alert who": "alert", "takes effect": "effective date",
    "text opt in": "text opt-in", "on site": "works on site",
    "lat": "latitude", "lng": "longitude", "long": "longitude", "gps": "coordinates", "map pin": "coordinates",
}


def _records(rows: list[list[str]], tab: str = "") -> tuple[list[str], list[tuple[int, dict]]]:
    if not rows:
        return [], []
    head = [re.sub(r"\s+", " ", h.strip().lower()) for h in rows[0]]
    head = [("vendor" if h == "vendor name" and tab in ("Price Book", "Locations") else ALIASES.get(h, h))
            for h in head]
    out = []
    for i, r in enumerate(rows[1:], start=1):
        if not any(str(c).strip() for c in r):
            continue
        out.append((i, {head[j]: str(r[j]).strip() if j < len(r) else "" for j in range(len(head))}))
    return head, out


def coords(r: dict) -> tuple[float, float] | None:
    """'Coordinates' (pasted from Google Maps: '40.1157, -75.1546') or Latitude + Longitude columns."""
    txt = r.get("coordinates") or ""
    if not txt and r.get("latitude") and r.get("longitude"):
        txt = f"{r['latitude']}, {r['longitude']}"
    m = re.fullmatch(r"\s*(-?\d{1,2}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)\s*", txt)
    if not m:
        return None
    lat, lng = float(m.group(1)), float(m.group(2))
    return (lat, lng) if -90 <= lat <= 90 and -180 <= lng <= 180 else None


def _money(v: str) -> float | None:
    v = re.sub(r"[$,\s]", "", v or "")
    try:
        return float(v) if v else None
    except ValueError:
        return None


def parse(raw: dict[str, list[list[str]]]) -> tuple[Lists, list[str], list[str]]:
    """Returns (lists, fatal problems, row problems)."""
    L = Lists()
    fatal: list[str] = []
    probs: list[str] = []
    recs: dict[str, list[tuple[int, dict]]] = {}
    for tab in TABS:
        if tab not in raw or not raw[tab]:
            if tab in ("Goals", "Step Templates", "Locations"):
                probs.append(f"{tab} tab is missing or empty")
                recs[tab] = []
                continue
            fatal.append(f"{tab} tab is missing or empty")
            continue
        head, rs = _records(raw[tab], tab)
        L.headers[tab] = head
        missing = [c for c in REQUIRED[tab] if c not in head]
        if missing:
            (fatal if tab in ("Vendors", "Team") else probs).append(f"{tab} tab is missing columns: {', '.join(missing)}")
            recs[tab] = []
            continue
        recs[tab] = rs

    # price book first: it feeds vendor standard prices
    for i, r in recs.get("Price Book", []):
        price = _money(r.get("book price", ""))
        if price is None or not r.get("step type"):
            probs.append(f"Price Book row {i + 1}: needs a step type and a price")
            continue
        days = r.get("turnaround days", "").strip()
        L.price_book.append({"item": r.get("service item", ""), "step_type": r["step type"],
                             "vendor": r.get("vendor") or "Any", "price": price, "unit": r.get("unit", ""),
                             "effective": r.get("effective date", ""),
                             "days": int(float(days)) if re.fullmatch(r"\d+(\.0+)?", days) else None})

    seen: set[str] = set()
    for i, r in recs.get("Vendors", []):
        name = r.get("name", "")
        if not name:
            probs.append(f"Vendors row {i + 1}: no name")
            continue
        if name.lower() in seen:
            probs.append(f"Vendors row {i + 1}: duplicate name {name}")
            continue
        if r.get("active", "yes").lower() in ("no", "n", "false"):
            continue
        mobile = norm_phone(r.get("mobile"))
        if r.get("mobile") and not mobile:
            probs.append(f"Vendors row {i + 1} ({name}): bad mobile number '{r['mobile']}'")
        email = r.get("email", "")
        if email and "@" not in email:
            probs.append(f"Vendors row {i + 1} ({name}): bad email '{email}'")
            email = ""
        if not mobile and not email:
            probs.append(f"Vendors row {i + 1} ({name}): no working mobile or email")
        types = [t.strip() for t in r.get("step types", "").split(",") if t.strip()]
        ta: dict[str, int] = {}
        raw_ta = r.get("turnaround days", "")
        if "=" in raw_ta:
            for part in raw_ta.split(","):
                if "=" in part:
                    k, v = part.split("=", 1)
                    if v.strip().isdigit():
                        ta[k.strip()] = int(v.strip())
        elif raw_ta.strip().isdigit():
            ta = {t: int(raw_ta) for t in types}
        prices: dict[str, float] = {}
        for pb in L.price_book:
            if pb["item"].lower() in ("", "standard") and pb["vendor"].lower() in ("any", name.lower()):
                if pb["vendor"].lower() == name.lower() or pb["step_type"] not in prices:
                    prices[pb["step_type"]] = pb["price"]
                    if pb["days"] and (pb["vendor"].lower() == name.lower() or pb["step_type"] not in ta):
                        ta[pb["step_type"]] = pb["days"]
        p = Person(id=f"sheet:vendor:{i}", name=name, kind="vendor", mobile=mobile, email=email,
                   opted_in=(r.get("text opt-in") or "Yes").lower() not in ("no", "n", "false"),
                   contact_status=r.get("contact status") or "Active",
                   on_site=r.get("works on site", "").lower() in ("yes", "y", "true"),
                   turnaround_days={k: v for k, v in ta.items() if v},
                   standard_price={t: v for t, v in prices.items() if not types or t in types},
                   step_types=types, digest_times=r.get("digest times", ""))
        L.vendors.append(p)
        L.rows[("Vendors", name.lower())] = i
        seen.add(name.lower())

    for i, r in recs.get("Team", []):
        name = r.get("name", "")
        if not name:
            probs.append(f"Team row {i + 1}: no name")
            continue
        if name.lower() in seen:
            probs.append(f"Team row {i + 1}: duplicate name {name}")
            continue
        if r.get("active", "yes").lower() in ("no", "n", "false"):
            continue
        mobile = norm_phone(r.get("mobile"))
        if not mobile:
            probs.append(f"Team row {i + 1} ({name}): bad or missing mobile '{r.get('mobile', '')}'")
        role = r.get("role", "").strip().lower().replace("checkin", "check-in").replace("check in", "check-in")
        if role not in ROLES:
            probs.append(f"Team row {i + 1} ({name}): role must be Staff, Manager, Owner, Buyer, Driver, "
                         f"Check-in Inspector, Final Inspector or Inspector")
        role = {"check-in inspector": "Check-in Inspector", "final inspector": "Final Inspector"}.get(role, role.title())
        mode = (r.get("text mode") or "Normal").strip().title()
        if mode not in ("Normal", "Quiet", "Email"):
            probs.append(f"Team row {i + 1} ({name}): Text Mode must be Normal, Quiet or Email")
            mode = "Normal"
        lim = r.get("daily text limit", "").strip()
        L.team.append(Person(id=f"sheet:team:{i}", name=name, kind="team", mobile=mobile,
                             email=r.get("email", ""), role=role, inspects=r.get("inspects", ""),
                             prompt_permission=r.get("prompt permission", ""),
                             approval_limit=_money(r.get("approval limit", "")) or 0.0,
                             contact_status=r.get("contact status") or "Active",
                             digest_times=r.get("digest times", ""), approval_times=r.get("approval times", ""),
                             text_mode=mode, daily_text_limit=int(lim) if lim.isdigit() else 0))
        L.rows[("Team", name.lower())] = i
        seen.add(name.lower())
        dept = r.get("department", "")
        if dept:
            L.settings.setdefault(f"__dept__{dept}", name)

    for i, r in recs.get("Locations", []):
        if r.get("name"):
            ll = coords(r)
            if not ll:
                probs.append(f"Locations row {i + 1} ({r['name']}): add Coordinates (right-click the spot in "
                             f"Google Maps and copy the numbers) so it shows on the map")
            L.locations.append({"name": r["name"], "type": r.get("type", ""), "address": r.get("address", ""),
                                "vendor": r.get("vendor", ""), "lat": ll[0] if ll else None,
                                "lng": ll[1] if ll else None})
    # a vendor with its own Address/Coordinates on the Vendors tab is a map pin too
    for i, r in recs.get("Vendors", []):
        ll = coords(r)
        if r.get("name") and ll and not any(x["name"].lower() == r["name"].lower() or
                                            x["vendor"].lower() == r["name"].lower() for x in L.locations):
            L.locations.append({"name": r["name"], "type": "Vendor", "address": r.get("address", ""),
                                "vendor": r["name"], "lat": ll[0], "lng": ll[1]})
    for i, r in recs.get("Step Templates", []):
        if r.get("template") and r.get("step type"):
            L.templates.setdefault(r["template"], []).append(
                {"order": int(r["order"]) if r.get("order", "").isdigit() else 99, "step_type": r["step type"],
                 "vendor": r.get("default vendor", "")})
            if r.get("default vendor") and r["default vendor"].lower() not in seen:
                probs.append(f"Step Templates row {i + 1}: vendor '{r['default vendor']}' isn't on the Vendors tab")
    for i, r in recs.get("Settings", []):
        if r.get("setting"):
            L.settings[r["setting"].strip()] = r.get("value", "")
    for i, r in recs.get("Goals", []):
        if r.get("goal"):
            L.goals.append(dict(r))
    return L, fatal, probs


# Read and kept for dashboards later; hours and the sale cutoff come from Jimmy's
# own settings (Marc's confirmed times), not this tab.
IGNORED_SETTINGS = {"business hours", "sale cutoff", "daily holding cost", "backed-up late cars"}


def apply_settings(cfg: Config, L: Lists) -> list[str]:
    """Settings tab overrides the defaults. Returns problems."""
    probs = []
    for k, v in L.settings.items():
        if k.startswith("__dept__"):
            continue
        if k.strip().lower() in IGNORED_SETTINGS:
            continue
        attr = SETTING_KEYS.get(k.strip().lower(), k.strip() if hasattr(cfg, k.strip()) else None)
        if not attr:
            probs.append(f"Settings: unknown setting '{k}'")
            continue
        cur = getattr(cfg, attr)
        try:
            if isinstance(cur, bool):
                val: Any = v.strip().lower() in ("yes", "true", "1", "on")
            elif isinstance(cur, int):
                val = int(float(re.sub(r"[$,%\s]", "", v)))
            elif isinstance(cur, float):
                val = float(re.sub(r"[$,%\s]", "", v))
            else:
                val = v.strip()
        except ValueError:
            probs.append(f"Settings: '{k}' value '{v}' isn't a number")
            continue
        setattr(cfg, attr, val)
    depts = {k[len("__dept__"):]: v for k, v in L.settings.items() if k.startswith("__dept__")}
    for dept, name in depts.items():
        if dept.lower() in ("parts", "detail"):
            cfg.departments.setdefault(dept.title(), name)
    return probs


def digest(raw: Any) -> str:
    return hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
class ListsCache:
    """Reads the sheet, checks it, keeps the last good copy, reports problems
    to Marc once per version and logs every new version."""

    KV_GOOD = "sheet:last_good"

    def __init__(self, cfg: Config, db: Any, source: SheetSource):
        self.cfg, self.db, self.source = cfg, db, source
        self.pending_alerts: list[str] = []
        self._defaults: dict[str, Any] = {}
        from .speed import Recent
        self.recent = Recent("sheet")  # recent reads, web service only (speed.py); Jimmy's sheet writes clear it

    def load(self) -> Lists:
        raw: dict | None
        try:
            raw = self.recent.get(self.cfg.sheet_id, self.source.fetch)
            err = ""
        except Exception as e:  # noqa: BLE001
            raw, err = None, f"couldn't read the Jimmy Lists sheet ({e.__class__.__name__})"
        fatal: list[str] = [err] if err else []
        probs: list[str] = []
        L = None
        if raw is not None:
            raw = {t: raw[t] for t in TABS if t in raw}  # Vendor Stats is Jimmy's own output
            L, f2, probs = parse(raw)
            fatal += f2
        if fatal:
            good = self.db.get(self.KV_GOOD)
            self._report(digest({"fatal": fatal}), fatal + ["Jimmy is using the last good copy of the sheet."
                                                            if good else "No good copy saved yet."])
            if not good:
                raise RuntimeError("; ".join(fatal))
            raw = json.loads(good)
            L, _, probs = parse(raw)
        else:
            h = digest(raw)
            if self.db.get("sheet:version") != h:
                self.db.put("sheet:version", h)
                self.db.put(self.KV_GOOD, json.dumps(raw))
                self.db.log("lists_version", version=h, tabs=raw)
        assert L is not None
        probs += self._apply_settings(L)
        if probs:
            self._report(digest(raw) + digest(probs), probs)
        return L

    def _apply_settings(self, L: Lists) -> list[str]:
        # reset anything a previous read changed, so a row deleted from Settings goes back to default
        for attr, v in self._defaults.items():
            setattr(self.cfg, attr, v)
        for k in L.settings:
            attr = SETTING_KEYS.get(k.strip().lower(), k.strip())
            if hasattr(self.cfg, attr) and attr not in self._defaults:
                self._defaults[attr] = getattr(self.cfg, attr)
        probs = apply_settings(self.cfg, L)
        names = {x["name"].lower() for x in L.locations}
        if names:
            for label, loc in (("home location", self.cfg.home_location), ("auction location", self.cfg.auction_location)):
                if loc.lower() not in names:
                    probs.append(f"Locations tab has no row for the {label} '{loc}'")
        return probs

    def _report(self, key: str, lines: list[str]) -> None:
        if self.db.already_sent(f"sheet_problem:{key}"):
            return
        self.db.mark_sent(f"sheet_problem:{key}")
        self.db.log("sheet_problems", problems=lines)
        shown = lines[:6] + ([f"...and {len(lines) - 6} more"] if len(lines) > 6 else [])
        self.pending_alerts.append("Jimmy Lists sheet needs a fix: " + "; ".join(shown))


class SheetBackedStore:
    """Cars and recon steps from Kintone (Inventory app); vendors, team, price
    book, locations and settings from the Jimmy Lists sheet. Message and date
    change logs live only in Jimmy's database (events table)."""

    def __init__(self, cfg: Config, db: Any, cars: Any, source: SheetSource):
        self.cfg, self.db, self.cars, self.source = cfg, db, cars, source
        self.cache = ListsCache(cfg, db, source)
        self.lists: Lists | None = None

    @property
    def pending_alerts(self) -> list[str]:
        return self.cache.pending_alerts

    def snapshot(self) -> Snapshot:
        L = self.cache.load()
        self.lists = L
        base = self.cars.snapshot()
        states = self.db.get_prefix("person:")  # one query for everyone, not two per person
        contacts = self.db.contacts()
        for p in L.vendors + L.team:
            st = json.loads(states.get(f"person:{p.name.lower()}") or "{}")
            if "contact status" not in L.headers.get("Vendors" if p.kind == "vendor" else "Team", []):
                p.contact_status = st.get("contact_status", p.contact_status)
            p.flag = st.get("flag", p.flag)
            if (contacts.get(p.name) or {}).get("opted_out"):
                p.opted_in = False
        return Snapshot(cars=base.cars, vendors=L.vendors, team=L.team)

    def location_name(self, text: str) -> str:
        """The exact Locations-tab spelling for a place name, or the text as given."""
        for x in (self.lists.locations if self.lists else []):
            if x["name"].lower() == (text or "").strip().lower():
                return x["name"]
        return text

    # ---- writes -------------------------------------------------------------------
    def update_step(self, step_id: str, changes: dict[str, Any]) -> None:
        self.cars.update_step(step_id, changes)

    def update_car(self, car_id: str, changes: dict[str, Any]) -> None:
        if "current_location" in changes:
            changes = {**changes, "current_location": self.location_name(changes["current_location"])}
        self.cars.update_car(car_id, changes)

    def reorder_steps(self, car_id: str, step_ids: list[str]) -> None:
        self.cars.reorder_steps(car_id, step_ids)

    def add_step(self, car_id: str, values: dict[str, Any]) -> str:
        return self.cars.add_step(car_id, values)

    def set_run_numbers(self, field: str, numbers: dict[str, str]) -> None:
        self.cars.set_run_numbers(field, numbers)

    def attach_invoice(self, step_id: str, filename: str, content: bytes, content_type: str) -> None:
        self.cars.attach_invoice(step_id, filename, content, content_type)

    def add_message_log(self, row: dict[str, Any]) -> None:  # already in the messages table
        pass

    def add_date_change(self, row: dict[str, Any]) -> None:  # already a date_change event
        pass

    CELL = {"mobile": ("mobile", norm_phone), "email": ("email", str),
            "contact_status": ("contact status", str), "opted_in": ("text opt-in", lambda v: "Yes" if v else "No")}

    def update_person(self, person: Person, changes: dict[str, Any]) -> None:
        for k, v in changes.items():
            setattr(person, k, v)
        key = f"person:{person.name.lower()}"
        st = json.loads(self.db.get(key) or "{}")
        st.update({k: v for k, v in changes.items() if k in ("contact_status", "flag", "opted_in")})
        self.db.put(key, json.dumps(st))
        self.db.log("person_update", person=person.name, changes=changes)
        tab = "Vendors" if person.kind == "vendor" else "Team"
        L = self.lists
        row = L.rows.get((tab, person.name.lower())) if L else None
        if row is None:
            return
        for k, v in changes.items():
            if k not in self.CELL:
                continue
            col_name, enc = self.CELL[k]
            head = L.headers.get(tab, [])
            if col_name in head:
                try:
                    self.source.update_cell(tab, row, head.index(col_name), enc(v))
                    self.cache.recent.clear()
                except Exception as e:  # noqa: BLE001
                    self.db.log("sheet_write_failed", tab=tab, person=person.name, field=k, error=repr(e))

    def write_vendor_stats(self, snap: Snapshot, today: date, now: datetime) -> None:
        since = now - timedelta(days=30)
        changes = self.db.events("date_change", since=since)
        from . import scorecard
        try:
            cards = scorecard.cards(self.cfg, self.db, snap, today)
        except Exception as e:  # noqa: BLE001  (the basic stats still go out)
            cards = {}
            self.db.log("scorecard_failed", error=repr(e))
        rows: list[list[Any]] = [STATS_HEADER[:-1] + scorecard.STATS_COLUMNS + STATS_HEADER[-1:]]
        for v in snap.vendors:
            steps = [s for c in snap.cars for s in c.steps if s.vendor == v.name and s.status in OPEN_STATUSES]
            late = [s for s in steps if s.due and s.due < today]
            mine = [(e["data"] or {}) for e in changes if (e["data"] or {}).get("vendor") == v.name]
            slips = [(date.fromisoformat(d["new"][:10]) - date.fromisoformat(d["old"][:10])).days
                     for d in mine if d.get("old") and d.get("new")]
            avg = f"{sum(slips) / len(slips):.1f}" if slips else ""
            rows.append([v.name, len({s.car_id for s in steps}), len(late), len(mine), avg, v.flag,
                         *scorecard.stats_cells(cards.get(v.name)), now.strftime("%Y-%m-%d %H:%M")])
        h = digest([r[:-1] for r in rows])
        if self.db.get("sheet:stats") == h:
            return
        try:
            self.source.write_tab("Vendor Stats", rows)
            self.db.put("sheet:stats", h)
        except Exception as e:  # noqa: BLE001
            self.db.log("sheet_write_failed", tab="Vendor Stats", error=repr(e))
