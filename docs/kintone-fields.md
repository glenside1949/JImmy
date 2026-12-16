# Jimmy: Kintone fields and sheet headers

**Lean Kintone (Marc, Dec 10).** Kintone gets only the fields your team acts on, plus one link per car to that car's **Jimmy page**. Everything else Jimmy tracks (location history, off-track status, days behind, approvals, photo counts, contact dates, missed sales) stays in Jimmy's own database and shows on the Jimmy page. Nothing is lost: it is all in the database and the analytics tables.

All "who / where / vendor" fields are plain **Text (single line)**. Jimmy writes the exact names from the Jimmy Lists sheet. There are no lookups and no User selection fields.

## Inventory app: car record

Fields Jimmy reads that already exist (confirmed by Marc, Dec 10):

| Label | Type | Field code |
|---|---|---|
| Stock Number | Text | stock_number |
| VIN | Text | vin |
| Year | Text or Number | year |
| Make | Text | make |
| Model & Trim | Text | model |
| Status | Drop-down (IN STOCK, PENDING, SOLD) | status |
| In Stock (the date the car came in) | Date | in_stock |
| Sold Date | Date | sold_date |

**New fields to add (4):**

| Label | Type | Field code | Who fills it |
|---|---|---|---|
| Target Run Date | Date | target_run_date | A person, at check-in. Jimmy reads it and never changes it. |
| Current Location | Text | current_location | Jimmy. Exact name from the Locations tab. |
| Location Type | Text | location_type | Jimmy. Lot, At vendor, In transit, Auction, Sold / gone, Unknown. |
| Jimmy Page | Link (Web URL) | jimmy_page | Jimmy. The car's page, e.g. `https://jimmy.glensideauto.com/car/Xy12Ab34Cd56/1HGCV1F30KA004821` |

**Inspection fields (optional, Dec 11).** Inspections live in Jimmy and on the car's Jimmy page. To also see the results in Kintone, add these and list their names in `JIMMY_KINTONE_CAR_FIELDS` (Jimmy then copies what it already has):

| Label | Type | Field code | Jimmy name |
|---|---|---|---|
| Check-in Inspection | Text | checkin_inspection | checkin_inspection (e.g. "3 Fails: Body Damage, Glass, Fluids (Fri 12/11, Nick)") |
| Final Inspection | Text | final_inspection | final_inspection (e.g. "Passed all 8 (Mon 12/14, Ray)") |
| Final Check Video | Link (Web URL) | final_check_video | walkaround_video: the car's public walkaround link (jimmy.glensideauto.com/v/<stock>) from the final check. **On by default** (Marc, Dec 16). The field code can be changed, or the write turned off, on Settings > Walkaround videos |

Each inspection Fail adds a row to the Recon Steps table (Type, Owner, Vendor, Notes, Status: columns you already have), so no new step columns are needed.

The Jimmy Page link ends with the VIN. The code before the VIN is signed, so knowing a VIN alone can't open a page.

Jimmy never writes Purchase Price, Floored Date or Date We Paid (Grok's fields).

## Recon Steps table (inside the Inventory app)

Columns Jimmy reads that already exist (Jimmy also updates Vendor, Drop Off, Due, Date Completed and Notes when a vendor or driver reports something):

| Label | Type | Field code |
|---|---|---|
| Type | Drop-down | Type |
| Owner (step manager) | Text | Owner |
| Vendor | Text | Vendor |
| Drop Off | Date | Drop_Off |
| Due | Date | Due |
| Date Completed | Date | Date_Completed |
| Notes | Text area | Notes |

**New columns to add (7):**

| Label | Type | Field code | Values |
|---|---|---|---|
| Status | Drop-down | step_status | Not scheduled, Scheduled, At vendor, Done, Problem |
| Estimate | Number | estimate | |
| Estimate Status | Text | estimate_status | Awaiting estimate, Second quote requested, Pending approval, Approved, Declined |
| Approved Estimate | Number | approved_estimate | |
| Photos Link | Link (Web URL) | photos_link | |
| Ready To Pay | Date | ready_to_pay | Approved estimate + before + completed photos all in |
| Pay By | Date | pay_by | Ready To Pay + 15 days |

That's 11 new fields in total (4 on the car, 7 in the steps table).

## Kept in Jimmy only (can be added to Kintone later)

These are tracked in Jimmy's database and shown on the Jimmy page. To put one in Kintone later:

1. Add the field in Kintone with the code below.
2. In Render, add its Jimmy name to `JIMMY_KINTONE_CAR_FIELDS` or `JIMMY_KINTONE_STEP_FIELDS` (comma-separated; the defaults are listed under "Settings" below).
3. On the next hourly run Jimmy copies what it already knows into the new field for every open car, then keeps it up to date.

Car (Jimmy name = field code unless shown):

| Label | Type | Field code |
|---|---|---|
| Location Since | Date and time | location_since |
| Location Source | Text | location_source |
| Next Destination | Text | next_destination |
| Estimated Ready Date | Date | est_ready_date |
| Friday Slips | Number | friday_slips |
| Total Recon Cost | Number | total_recon_cost |
| Unbilled Recon | Number | unbilled_recon |
| Off Track | Text | off_track |
| Off Track Reason | Text area | off_track_reason |
| Days Behind | Number | days_behind |
| GPS Latitude / Longitude | Number (6 decimals) | gps_lat, gps_lng |
| GPS Time | Date and time | gps_at |
| GPS By | Text | gps_by |

Recon Steps:

| Label | Type | Field code |
|---|---|---|
| Original Due | Date | original_due |
| Planned Due | Date | planned_due |
| Approval Tier | Text | approval_tier |
| Estimate Approved By | Text | estimate_approved_by |
| Estimate Approved At | Date and time | estimate_approved_at |
| Done Reported | Date | done_reported |
| Before Photos | Number | before_photos |
| After Photos | Number | after_photos |
| Invoice Amount | Number | invoice_amount |
| Invoice | Attachment | invoice_file |
| Invoice Expected | Text | invoice_expected |
| Bill Status | Text | bill_status |
| Last Contact | Date and time | last_contact |
| Date Changes | Number | date_changes |
| Waiting On | Text | waiting_on |
| Slip Reason | Text | slip_reason |
| Job Status | Text | job_status |

Job Status is the vendor's status in plain words (Car here, Working on it, Waiting on parts, Waiting on Glenside, Problem; see `jimmy/jobstatus.py`). It is separate from the Status drop-down, so the drop-down never needs new options. Use a Text field, not a drop-down. When it is on, the step's "since" time, note and part date still stay in Jimmy.

## Settings (Render environment)

| Variable | Default |
|---|---|
| JIMMY_KINTONE_CAR_FIELDS | `current_location,location_type,jimmy_page` (plus `walkaround_video` → final_check_video, on by default from Settings > Walkaround videos) |
| JIMMY_KINTONE_STEP_FIELDS | `status,estimate,estimate_status,approved_estimate,photos_link,ready_to_pay,pay_by,vendor,drop_off,due,completed,notes` |

Leave them unset to use the defaults. Names are Jimmy's names from `FIELD_MAP` in `jimmy/kintone.py` (for example `status` is the `step_status` column).

## Jimmy Lists tabs

Headers are matched without regard to case or order, and extra columns are ignored. Where a column has a second accepted name, it is shown after the slash.

- **Vendors**: Vendor Name / Name, Contact Name, Mobile, Email, Step Types, Works On Site (Yes/No), Text Opt-in, Opt-in Date, Payment Terms, Active, Contact Status (optional; Jimmy writes it), Address and Coordinates (optional, for the map). Required: name and Mobile.
- **Price Book**: Vendor Name / Vendor (or "Any"), Step Type, Standard Price / Book Price, Default Days / Turnaround Days, Service Item (optional; blank = standard).
- **Locations**: Location Name / Name, Location Type / Type, Address, Contact, Vendor Name, Coordinates (e.g. `40.1634, -76.3950`; right-click the spot in Google Maps to copy it). Latitude and Longitude as two columns also work.
- **Team**: Name, Mobile, Email, Role (Staff, Manager, Owner, Buyer, Driver, Check-in Inspector, Final Inspector, or Inspector for both), Bill Approval Limit / Approval Limit, Department (Parts or Detail), Text Opt-in, Active, and optionally Digest Times, Approval Times, Text Mode, Daily Text Limit, Inspects (Check-in, Final or Both: lets a manager or other role do inspections too).
- **Step Templates**: Template Name / Template, Order, Step Type, Default Vendor.
- **Settings**: Setting, Value, Unit, Notes. Recognised settings: manager approval limit (also the default for buyers, who approve estimates on their cars), second quote over, car total owner limit, estimate tolerance, days before due to remind, nudges before escalating, days past due to owner, no-response hours, days to wait for invoice, transport days between vendors, flag changes per car, flag changes per 30 days, flag average slip days, payment terms days, overhead per car per day (default $20), interest per car per day (default $7), days lost when a car misses its sale (default 7), escalation owner, escalation backup, dispatcher, home location, auction location.
- **Goals**: Goal, Target, Warning Level, Alert Who, Takes Effect.
- **Vendor Stats** (Jimmy writes this tab): Vendor, Open Cars, Late Now, Date Changes 30d, Avg Slip Days, Flag, Updated.

## Jimmy's picture

The picture in every page header is `jimmy/static/jimmy.jpg`. To change it, replace that file with a square photo (256 x 256 is plenty) and redeploy.
