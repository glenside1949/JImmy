"""Plain domain objects. Kintone adapters convert to and from these, so the
rules never depend on Kintone field codes."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Optional

# Step status values (field spec, Recon Steps "Status")
NOT_SCHEDULED = "Not scheduled"
SCHEDULED = "Scheduled"
AT_VENDOR = "At vendor"
DONE = "Done"
PROBLEM = "Problem"
OPEN_STATUSES = (NOT_SCHEDULED, SCHEDULED, AT_VENDOR, PROBLEM)

# Bill status
BILL_NONE = "None"
BILL_AWAITING = "Awaiting invoice"
BILL_RECEIVED = "Received"
BILL_APPROVED = "Approved"
BILL_HELD = "Held"

# Estimate status
EST_AWAITING = "Awaiting estimate"
EST_SECOND = "Second quote requested"
EST_PENDING = "Pending approval"
EST_APPROVED = "Approved"
EST_DECLINED = "Declined"
EST_PHOTOS = "Waiting on before photos"  # estimate in, held until the vendor sends before photos (Marc, Dec 14)

# Car status
IN_STOCK = "IN STOCK"
PENDING = "PENDING"
SOLD = "SOLD"
NO_STATUS = "NO STATUS"  # Kintone's Status is blank: on no list, so a page must not say In stock (Rob, Dec 28)
VOIDED = "VOIDED"  # our purchase was undone: not ours any more, never a sale (Marc, Dec 22)


def is_void(status: str) -> bool:
    """Kintone's choice may be typed Void, Voided or VOIDED."""
    return (status or "").strip().upper() in ("VOID", VOIDED)

# Location types (car location design, proposed)
LOC_LOT = "Lot"
LOC_VENDOR = "At vendor"
LOC_TRANSIT = "In transit"
LOC_AUCTION = "Auction"
LOC_SOLD = "Sold / gone"
LOC_UNKNOWN = "Unknown"


@dataclass
class Person:
    """A vendor or a team member. kind is 'vendor' or 'team'."""

    id: str
    name: str
    kind: str
    mobile: str = ""
    email: str = ""
    role: str = ""  # team: Staff, Manager, Owner
    approval_limit: float = 0.0
    opted_in: bool = True
    contact_status: str = "Active"
    flag: str = "No"  # vendors: No, Watch, Flagged
    on_site: bool = False  # vendors who work at Glenside's building: no transport needed
    turnaround_days: dict[str, int] = field(default_factory=dict)  # vendors: step type -> days
    standard_price: dict[str, float] = field(default_factory=dict)
    step_types: list[str] = field(default_factory=list)  # vendors: kinds of work, even with no days or price yet
    # team texting preferences (Team tab); blank = Jimmy's defaults
    digest_times: str = ""
    approval_times: str = ""
    text_mode: str = "Normal"  # Normal, Quiet (morning digest only), Email (digests by email)
    daily_text_limit: int = 0
    # team: which inspections they do (Team tab "Inspects" column: Check-in, Final or Both).
    # A Role of "Check-in Inspector", "Final Inspector" or "Inspector" counts too.
    inspects: str = ""
    # team: Ask Jimmy (jimmy/askjimmy.py). Team tab "Prompt Permission" column, Yes/No;
    # blank = owners yes, everyone else no. An owner's switch on the People page wins.
    prompt_permission: str = ""
    # team: role tags set on Settings > People (jimmy/roles.py, Marc Dec 17), role -> locations
    # ("All" or location names). Empty = not set on People yet: roles.tags() works them out
    # from the Team tab role, the inspection/arbitration ticks and the departments setting.
    tags: dict = field(default_factory=dict)


@dataclass
class Step:
    id: str
    car_id: str
    type: str
    owner: str = ""  # step manager (Team name)
    vendor: str = ""  # Vendors name
    drop_off: Optional[date] = None
    due: Optional[date] = None
    original_due: Optional[date] = None
    completed: Optional[date] = None
    status: str = NOT_SCHEDULED
    estimate: Optional[float] = None
    invoice_amount: Optional[float] = None
    has_invoice_file: bool = False
    invoice_expected: bool = True
    bill_status: str = BILL_NONE
    last_contact: Optional[datetime] = None
    date_changes: int = 0
    waiting_on: str = ""
    slip_reason: str = ""
    notes: str = ""
    order: int = 0  # position in the car's step list
    before_photos: int = 0  # count of proof-of-repair photos received
    after_photos: int = 0
    photos_link: str = ""
    # estimate approval (estimate approval flow doc)
    estimate_status: str = ""  # Awaiting estimate, Waiting on before photos, Second quote requested, Pending approval, Approved, Declined
    approved_estimate: float | None = None
    approval_tier: str = ""  # Manager, Owner
    estimate_approved_by: str = ""
    estimate_approved_at: datetime | None = None
    done_reported: date | None = None  # vendor said done; Done once completed photos arrive
    ready_to_pay: date | None = None  # estimate approved + before + completed photos: Net 15 starts
    pay_by: date | None = None
    planned_due: date | None = None  # when this step must finish to hit the car's Target Run Date
    # vendor job status (jimmy/jobstatus.py, Marc Dec 16): what the vendor last told us
    job_status: str = ""  # Car here, Working on it, Waiting on parts, Waiting on Glenside, Problem
    job_status_at: datetime | None = None
    job_status_note: str = ""  # which part / what they're waiting on / the problem
    job_status_eta: date | None = None  # Waiting on parts: when the part should arrive
    job_status_by: str = ""  # who set it; ignored once the step goes to another vendor

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES


@dataclass
class Car:
    id: str
    stock: str
    vin: str
    year: str = ""
    make: str = ""
    model: str = ""
    status: str = IN_STOCK
    purchase_date: Optional[date] = None
    sold_date: Optional[date] = None
    # read from Kintone, used by the car search ("blue Chevy truck from JL Freed")
    color: str = ""
    miles: Optional[int] = None  # odometer (Marc, Dec 13)
    # Every field on the car's Kintone Inventory record, code -> text (Marc, Dec 13:
    # "all vehicle details ... hidden but could be opened"). Subtables and files left out.
    details: dict = field(default_factory=dict)
    # The Inventory app's Purchase Type section (Marc, Dec 14), item -> text, or a list of
    # files ({name, size, type, key}) for the CR report, Carfax and check-in photos. Read only.
    purchase: dict = field(default_factory=dict)
    body: str = ""  # body style: Truck, SUV, Sedan, Van...
    source: str = ""  # where it was bought (auction or seller), e.g. JL Freed
    buyer: str = ""
    # read only, for the underwater list (Marc, Dec 13). Purchase Price is Grok-synced;
    # MMR is the Manheim Market Report value at purchase, from an Inventory field
    # (Marc, Dec 13: "go off of purchase mmr", no depreciation estimate).
    # Jimmy never writes either one.
    purchase_price: Optional[float] = None
    mmr: Optional[float] = None
    # Jimmy-written fields
    current_location: str = ""
    location_type: str = ""
    location_since: Optional[datetime] = None
    location_source: str = ""
    next_destination: str = ""
    target_sale: Optional[date] = None
    est_ready_date: Optional[date] = None
    friday_slips: int = 0  # times the car missed its Target Run Date and was moved to a later sale
    gps_lat: Optional[float] = None  # last phone GPS fix from a driver/vendor tap
    gps_lng: Optional[float] = None
    gps_at: Optional[datetime] = None
    gps_by: str = ""
    off_track: str = ""  # Yes / No
    off_track_reason: str = ""
    days_behind: int = 0
    total_recon_cost: Optional[float] = None
    jimmy_page: str = ""  # link to the car's Jimmy page (Kintone "Jimmy Page" field)
    # inspections (jimmy/inspections.py): one-line results and the final check's walkaround video
    checkin_inspection: str = ""
    final_inspection: str = ""
    walkaround_video: str = ""  # YouTube URL from the final inspection
    unbilled_recon: Optional[float] = None
    steps: list[Step] = field(default_factory=list)

    @property
    def label(self) -> str:
        """How Jimmy names a car in texts: Y/M/M + stock + last 6 of VIN
        (proposed on the owner decision sheet)."""
        ymm = " ".join(x for x in (self.year, self.make, self.model) if x)
        vin6 = self.vin[-6:] if self.vin else "?"
        if self.stock and self.stock == vin6:  # the stock number IS the last 6 of the VIN (Marc, Dec 17: no repeat)
            return f"{ymm}, stock {self.stock}".strip(", ")
        return f"{ymm}, stock {self.stock}, VIN ..{vin6}".strip(", ")

    def open_steps(self) -> list[Step]:
        return sorted([s for s in self.steps if s.is_open], key=lambda s: s.order)


@dataclass
class Snapshot:
    """Everything one run reads from Kintone."""

    cars: list[Car]
    vendors: list[Person]
    team: list[Person]

    def car(self, car_id: str) -> Car | None:
        return next((c for c in self.cars if c.id == car_id), None)

    def step(self, step_id: str) -> tuple[Car, Step] | None:
        for c in self.cars:
            for s in c.steps:
                if s.id == step_id:
                    return c, s
        return None

    def person(self, name: str) -> Person | None:
        n = (name or "").strip().lower()
        for p in self.vendors + self.team:
            if p.name.strip().lower() == n:
                return p
        return None

    def person_by_contact(self, contact: str) -> Person | None:
        from .util import norm_phone

        c = (contact or "").strip().lower()
        ph = norm_phone(contact)
        for p in self.vendors + self.team:
            if ph and norm_phone(p.mobile) == ph:
                return p
            if p.email and p.email.strip().lower() == c:
                return p
        return None


def recon_only(snap: Snapshot) -> Snapshot:
    """The same snapshot without pending (sold, waiting on payment) cars, for the recon board."""
    return replace(snap, cars=[c for c in snap.cars if c.status != PENDING])
