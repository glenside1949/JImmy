"""Settings, read from environment variables (set in Render, never committed).

Every number here is a starting default. Once the Kintone Settings app exists,
values found there override these at the start of each run (see settings.py).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _host(v: str) -> str:
    """glenside.kintone.com, even if pasted as https://glenside.kintone.com/k/ ."""
    v = (v or "").strip()
    v = v.split("://", 1)[-1]
    return v.split("/", 1)[0]


def _app_id(v: str) -> str:
    """The app number, even if the app's address was pasted (…/k/12/)."""
    v = (v or "").strip()
    m = re.search(r"/k/(\d+)", v)
    return m.group(1) if m else v


def sheet_id_from(text: str) -> str:
    """The Google Sheet id from whatever was pasted: the whole link from the
    browser (https://docs.google.com/spreadsheets/d/<id>/edit#gid=0), or the id
    itself. Blank stays blank."""
    t = (text or "").strip().strip('"').strip("'").strip()
    m = re.search(r"/spreadsheets/(?:u/\d+/)?d/([A-Za-z0-9_-]+)", t)
    if m:
        return m.group(1)
    m = re.search(r"[?&]id=([A-Za-z0-9_-]{20,})", t)  # drive.google.com/open?id=...
    if m:
        return m.group(1)
    return t if re.fullmatch(r"[A-Za-z0-9_-]+", t) else t.split("/")[0].split("?")[0].split("#")[0]


def _url(v: str) -> str:
    v = (v or "").strip().rstrip("/")
    return v if not v or "://" in v else "https://" + v


@dataclass
class Config:
    # --- safety ---------------------------------------------------------
    # TEST MODE: every outbound text/email goes to Marc only, labelled with who
    # it was meant for. Stays on until Marc turns it off for the pilot.
    test_mode: bool = field(default_factory=lambda: _bool("JIMMY_TEST_MODE", True))
    # READ-ONLY (Marc, Dec 13): read the real Kintone cars, but never write to
    # Kintone or the sheet and never text or email anyone (jimmy/readonly.py).
    # Owners switch it on the dashboard's Owner settings; this is only the
    # starting value until they do, and it starts ON.
    read_only: bool = field(default_factory=lambda: _bool("JIMMY_READ_ONLY", True))
    # Kintone field codes an owner picked for car details (Owner settings), e.g. {"miles": "Odometer"}
    field_picks: dict = field(default_factory=dict)
    # Inventory fields an owner hid from "All vehicle details" and search (Owner settings, Car details).
    # Only hidden in Jimmy; nothing in Kintone changes.
    hidden_fields: set = field(default_factory=set)
    # Kintone field codes an owner picked for the Purchase Type items (Owner settings, purchase.py)
    purchase_picks: dict = field(default_factory=dict)
    test_phone: str = field(default_factory=lambda: _env("JIMMY_TEST_PHONE"))
    test_email: str = field(default_factory=lambda: _env("JIMMY_TEST_EMAIL"))
    # Phone/email that gets health alerts (Marc).
    alert_phone: str = field(default_factory=lambda: _env("JIMMY_ALERT_PHONE"))
    alert_email: str = field(default_factory=lambda: _env("JIMMY_ALERT_EMAIL"))
    # Hard stop: a run that wants to send more than this stops and alerts Marc.
    max_messages_per_run: int = field(default_factory=lambda: int(_env("JIMMY_MAX_MESSAGES_PER_RUN", "60")))
    # Pilot allow-list: when set (comma separated phones/emails), only these
    # people are ever messaged, even with test mode off.
    allow_list: list[str] = field(
        default_factory=lambda: [x.strip() for x in _env("JIMMY_ALLOW_LIST").split(",") if x.strip()]
    )

    # --- texting hours (Marc, Dec 10): 8 AM to 5 PM Mon-Wed, 6 PM Thu, 3 PM Fri, ET ---
    nextgear_dealer: str = field(default_factory=lambda: _env("JIMMY_NEXTGEAR_DEALER", "112045"))  # on every NextGear email
    manheim_account: str = field(default_factory=lambda: _env("JIMMY_MANHEIM_ACCOUNT", "5048500"))
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo(_env("JIMMY_TZ", "America/New_York")))
    hours_start: int = field(default_factory=lambda: int(_env("JIMMY_HOURS_START", "8")))
    # End hour for Mon..Sun; 0 means no texting that day.
    hours_end_by_day: list[int] = field(
        default_factory=lambda: [int(x) for x in _env("JIMMY_HOURS_END_BY_DAY", "17,17,17,18,15,0,0").split(",")]
    )

    @property
    def work_days(self) -> list[int]:
        return [d for d, h in enumerate(self.hours_end_by_day) if h > 0]

    def hours_end(self, weekday: int) -> int:
        return self.hours_end_by_day[weekday]

    # --- rule timing (Kintone Settings app overrides) --------------------
    remind_days_before_due: int = 2
    nudges_before_manager: int = 1
    owner_escalation_days_late: int = 5
    invoice_wait_days: int = 3
    estimate_tolerance_pct: float = 10.0
    no_response_business_hours: int = 24
    transport_days_between_vendors: int = 1
    # Friday cutoff: car must be ready by this weekday/hour before the sale.
    sale_cutoff_weekday: int = 3  # Thursday 6 PM (Marc, Dec 10)
    sale_cutoff_hour: int = 18
    # Used when a vendor has no turnaround of its own (Marc, Dec 10)
    default_turnaround: dict[str, int] = field(default_factory=lambda: {
        "Mechanical": 5, "BodyShop": 7, "Body": 7})
    fallback_turnaround_days: int = 3
    pending_followup_days: int = 7
    # Date-change watch
    flag_changes_per_car: int = 2
    flag_changes_per_30d: int = 3
    flag_avg_slip_days: float = 2.0

    # Repairs over this need a second quote (Marc, Dec 10). Used by the
    # estimate-approval flow; Jimmy flags, a person decides.
    second_quote_over: float = field(default_factory=lambda: float(_env("JIMMY_SECOND_QUOTE_OVER", "1000")))

    # In-house departments: step type -> manager (Team name). Their steps have
    # no outside vendor; the manager gets a daily list instead of vendor texts.
    # e.g. JIMMY_DEPARTMENTS="Parts=Jane Doe;Detail=John Roe"
    departments: dict[str, str] = field(default_factory=lambda: dict(
        tuple(x.split("=", 1)) for x in _env("JIMMY_DEPARTMENTS").split(";") if "=" in x))
    # In-house step types that never carry a vendor bill.
    inhouse_no_invoice: list[str] = field(default_factory=lambda: [
        x.strip() for x in _env("JIMMY_INHOUSE_NO_INVOICE", "Detail").split(",") if x.strip()])

    # Drivers: Team members with role "Driver" get moves. The dispatcher (if
    # set) gets every new job and the Friday auction run list.
    dispatcher: str = field(default_factory=lambda: _env("JIMMY_DISPATCHER"))
    home_location: str = field(default_factory=lambda: _env("JIMMY_HOME_LOCATION", "Glenside lot"))
    auction_location: str = field(default_factory=lambda: _env("JIMMY_AUCTION_LOCATION", "Manheim Auto Auction"))
    # Auction-run moves are created from the cutoff day (the day before the sale)
    # for finished cars aimed at that sale, as each car finishes. Kept for old
    # configs; the cutoff day now comes from jimmy/salecal.py.
    auction_run_list_weekday: int = 3

    # Proof-of-repair photos: vendors send before photos at drop-off and after
    # photos when done. Empty list = every vendor step type.
    photo_step_types: list[str] = field(default_factory=lambda: [
        x.strip() for x in _env("JIMMY_PHOTO_STEP_TYPES").split(",") if x.strip()])
    photo_local_dir: str = field(default_factory=lambda: _env("PHOTO_LOCAL_DIR", "photos"))
    # Secret used to sign the private photo-page links put in Kintone.
    link_secret: str = field(default_factory=lambda: _env("JIMMY_LINK_SECRET", "dev-only"))

    # Estimates (estimate approval flow): vendor steps need an approved
    # estimate before work. Types listed here skip it (in-house detail).
    no_estimate_types: list[str] = field(default_factory=lambda: [
        x.strip() for x in _env("JIMMY_NO_ESTIMATE_TYPES", "Detail,Parts,Transport").split(",") if x.strip()])
    default_manager_limit: float = 1000.0  # Marc, Dec 10; a Team row's own limit wins
    car_total_owner_limit: float = field(default_factory=lambda: float(_env("JIMMY_CAR_TOTAL_OWNER_LIMIT", "2500")))  # guess
    over_book_pct_owner: float = 10.0  # more than this over the vendor's standard price -> owner
    manager_nudge_hours: float = 2.0
    manager_escalate_hours: float = 4.0
    owner_escalate_hours: float = 2.0
    second_quote_wait_business_days: int = 1
    approval_expiry_days: int = 14
    payment_terms_days: int = 15  # Net 15, starting at Ready to Pay
    # Automatic prioritization (Marc, Dec 11): every day a car sits costs this,
    # and a car that misses its Friday sale waits this many more days.
    daily_overhead_cost: float = field(default_factory=lambda: float(_env("JIMMY_DAILY_OVERHEAD_COST", "20")))
    daily_interest_cost: float = field(default_factory=lambda: float(_env("JIMMY_DAILY_INTEREST_COST", "7")))
    missed_sale_days: int = 7
    # Marc, Dec 11: each page shows only the top few tasks; the rest wait behind a "Show more" button
    page_top_tasks: int = 10  # Marc: "Ok maybe 10"
    # Check-in and final inspections (jimmy/inspections.py, Marc Dec 11). Each Fail becomes a
    # recon step of this type, e.g. JIMMY_INSPECTION_STEP_TYPES="Body Damage=BodyShop;Fluids=Mechanical"
    inspection_step_types: dict[str, str] = field(default_factory=lambda: {
        "Body Damage": "Body", "PDR": "PDR", "Glass": "Glass", "Upholstery": "Upholstery",
        "Mechanical": "Mechanical", "Fluids": "Mechanical", "Wheels": "Wheels", "Detail": "Detail",
        **dict(tuple(x.strip().split("=", 1)) for x in _env("JIMMY_INSPECTION_STEP_TYPES").split(";") if "=" in x)})
    # Cars stocked on or after this date (YYYY-MM-DD) wait for a check-in inspection even if
    # someone already added recon steps. Blank: only cars with no recon steps yet wait.
    inspections_start: str = field(default_factory=lambda: _env("JIMMY_INSPECTIONS_START"))
    chase_invoices: bool = field(default_factory=lambda: _bool("JIMMY_CHASE_INVOICES", False))  # Marc: estimates, not invoices

    # Who hears escalations: names that must exist in the Team list.
    escalation_owner: str = field(default_factory=lambda: _env("JIMMY_ESCALATION_OWNER", "Ben Catanese"))
    escalation_backup: str = field(default_factory=lambda: _env("JIMMY_ESCALATION_BACKUP", "Marc Rubino"))
    date_watch_recipients: list[str] = field(
        default_factory=lambda: [
            x.strip() for x in _env("JIMMY_DATE_WATCH_TO", "Ben Catanese,Marc Rubino").split(",") if x.strip()
        ]
    )

    # --- services ---------------------------------------------------------
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "sqlite:///jimmy.db"))
    public_base_url: str = field(default_factory=lambda: _env("JIMMY_PUBLIC_URL", "http://localhost:8000"))
    admin_token: str = field(default_factory=lambda: _env("JIMMY_ADMIN_TOKEN"))
    # Web dashboard sign-in (jimmy/dashboard.py). These emails can always sign in
    # as Owner, even before they're on the Team tab (comma separated).
    owner_emails: list[str] = field(
        default_factory=lambda: [x.strip().lower() for x in _env("JIMMY_OWNER_EMAILS").split(",") if x.strip()]
    )
    # Ask Jimmy by text before the Team tab is filled in: these mobiles are owners.
    # "Marc Rubino=717-555-0202, Ben Catanese=717-555-0201" (a bare number works too).
    owner_phones: dict[str, str] = field(default_factory=lambda: {
        (x.split("=", 1)[1] if "=" in x else x).strip(): (x.split("=", 1)[0].strip() if "=" in x else "Owner")
        for x in _env("JIMMY_OWNER_PHONES").split(",") if x.strip()})

    kintone_domain: str = field(default_factory=lambda: _host(_env("KINTONE_DOMAIN")))  # e.g. glenside.kintone.com
    kintone_token: str = field(default_factory=lambda: _env("KINTONE_API_TOKEN"))  # comma-separated if several apps
    # Which of Jimmy's fields go to Kintone (Marc, Dec 10: keep Kintone lean).
    # Everything else Jimmy tracks stays in its own database and shows on the
    # car's Jimmy page. To turn a field back on later: add the field in Kintone
    # with the code from docs/kintone-fields.md, then add its name here (Render
    # env var, comma-separated). Names are Jimmy's names (see FIELD_MAP).
    kintone_car_fields: list[str] = field(default_factory=lambda: [
        x.strip() for x in _env("JIMMY_KINTONE_CAR_FIELDS",
                                "current_location,location_type,jimmy_page").split(",") if x.strip()])
    kintone_step_fields: list[str] = field(default_factory=lambda: [
        x.strip() for x in _env("JIMMY_KINTONE_STEP_FIELDS",
                                "status,estimate,estimate_status,approved_estimate,photos_link,ready_to_pay,pay_by,"
                                "vendor,drop_off,due,completed,notes").split(",") if x.strip()])
    kintone_car_app: str = field(default_factory=lambda: _app_id(_env("KINTONE_CAR_APP_ID")))
    kintone_steps_app: str = field(default_factory=lambda: _env("KINTONE_STEPS_APP_ID"))  # blank = steps are a subtable
    kintone_vendors_app: str = field(default_factory=lambda: _env("KINTONE_VENDORS_APP_ID"))
    kintone_team_app: str = field(default_factory=lambda: _env("KINTONE_TEAM_APP_ID"))
    kintone_settings_app: str = field(default_factory=lambda: _env("KINTONE_SETTINGS_APP_ID"))
    kintone_message_log_app: str = field(default_factory=lambda: _env("KINTONE_MESSAGE_LOG_APP_ID"))
    kintone_date_log_app: str = field(default_factory=lambda: _env("KINTONE_DATE_LOG_APP_ID"))

    twilio_account_sid: str = field(default_factory=lambda: _env("TWILIO_ACCOUNT_SID").strip().strip('"'))
    twilio_auth_token: str = field(default_factory=lambda: _env("TWILIO_AUTH_TOKEN").strip().strip('"'))
    twilio_messaging_service_sid: str = field(default_factory=lambda: _env("TWILIO_MESSAGING_SERVICE_SID").strip().strip('"'))
    twilio_from_number: str = field(default_factory=lambda: _env("TWILIO_FROM_NUMBER").strip().strip('"'))

    postmark_token: str = field(default_factory=lambda: _env("POSTMARK_SERVER_TOKEN"))
    email_from: str = field(default_factory=lambda: _env("JIMMY_EMAIL_FROM", "jimmy@glensideauto.com"))
    inbound_email_secret: str = field(default_factory=lambda: _env("JIMMY_INBOUND_EMAIL_SECRET"))

    # Team texts: digests and approval rounds instead of a text per event
    team_batching: bool = field(default_factory=lambda: _env("JIMMY_TEAM_BATCHING", "1") == "1")
    team_digest_hours: str = field(default_factory=lambda: _env("JIMMY_DIGEST_HOURS", "8, end"))
    driver_digest_hours: str = field(default_factory=lambda: _env("JIMMY_DRIVER_DIGEST_HOURS", "8, 11, 2pm"))
    approval_hours: str = field(default_factory=lambda: _env("JIMMY_APPROVAL_HOURS", "10, 1pm, end"))
    vendor_pages: bool = field(default_factory=lambda: _env("JIMMY_VENDOR_PAGES", "1") == "1")
    vendor_digest_hours: str = field(default_factory=lambda: _env("JIMMY_VENDOR_DIGEST_HOURS", "8, 1pm"))
    team_daily_limit: int = field(default_factory=lambda: int(_env("JIMMY_TEAM_DAILY_LIMIT", "5")))
    # Google Sheet "Jimmy Lists" (vendors, team, price book, locations, settings)
    google_service_account_json: str = field(default_factory=lambda: _env("GOOGLE_SERVICE_ACCOUNT_JSON"))
    sheet_id: str = field(default_factory=lambda: sheet_id_from(_env("JIMMY_SHEET_ID")))  # link or id
    anthropic_model: str = field(default_factory=lambda: _env("JIMMY_MODEL", "claude-opus-5-5"))

    backup_bucket: str = field(default_factory=lambda: _env("BACKUP_BUCKET"))
    # B2 S3 endpoint; Backblaze shows it without https://, so add it (Dec 13 deploy failed on that)
    backup_endpoint: str = field(default_factory=lambda: _url(_env("BACKUP_S3_ENDPOINT")))
    backup_key_id: str = field(default_factory=lambda: _env("BACKUP_KEY_ID"))
    backup_key: str = field(default_factory=lambda: _env("BACKUP_APP_KEY"))
    backup_local_dir: str = field(default_factory=lambda: _env("BACKUP_LOCAL_DIR", "backups"))
    # Walkaround videos (jimmy/walkaround.py, Dec 16): Cloudflare Stream
    cf_account_id: str = field(default_factory=lambda: _env("CF_ACCOUNT_ID"))
    cf_stream_token: str = field(default_factory=lambda: _env("CF_STREAM_TOKEN"))
    cf_stream_keep_days: int = field(default_factory=lambda: int(_env("CF_STREAM_KEEP_DAYS", "365") or 365))
    # Training videos on Glenside's YouTube channel (jimmy/youtube.py, Dec 21): a Google Cloud OAuth client.
    # The refresh token comes from Settings > Videos > Connect YouTube (kept in the database); this env wins if set.
    youtube_client_id: str = field(default_factory=lambda: _env("YOUTUBE_CLIENT_ID"))
    youtube_client_secret: str = field(default_factory=lambda: _env("YOUTUBE_CLIENT_SECRET"))
    youtube_refresh_token: str = field(default_factory=lambda: _env("YOUTUBE_REFRESH_TOKEN"))

    support_line: str = field(
        default_factory=lambda: _env(
            "JIMMY_SUPPORT_LINE", "Glenside Auto Sales support: support@glensideauto.com"
        )
    )
