# Jimmy

Jimmy is Glenside Auto Sales' inventory and process manager. He works by text and email: he chases recon vendors, in-house departments and drivers, reads their replies, and keeps Kintone up to date. He never approves a bill, prices or sells a car, stops a purchase or changes a vendor.

**Owner overview:** [docs/build-spec.md](docs/build-spec.md) lists every service Jimmy uses, why, what it costs, the Render settings it needs, and every feature and where it lives.

## Safety switches (read first)

| Switch | Default | What it does |
| --- | --- | --- |
| `JIMMY_TEST_MODE` | `true` | Every text and email goes only to `JIMMY_TEST_PHONE` / `JIMMY_TEST_EMAIL` (Marc), labelled `[TEST to <name>]`. Marc's replies are read as coming from the last person shown, or write `as <name>: <reply>`. |
| `JIMMY_ALLOW_LIST` | empty | With test mode off, only these phones/emails are ever messaged (the pilot list). |
| `JIMMY_MAX_MESSAGES_PER_RUN` | 60 | A run that tries to send more stops, pauses all sending and alerts Marc. Marc texts `RESUME` to restart. |
| Texting hours | 8 AM to 5 PM Mon-Wed, 6 PM Thu, 3 PM Fri, ET | Outside these, messages wait in a queue. Direct answers to someone who just texted go right away. |
| STOP / START / HELP | on | Opt-outs are honoured and recorded; opted-out vendors get email instead. |

## What it does

- **Hourly run** (`python -m jimmy.cli run`): reads Kintone, fills the fields Jimmy owns (Original Due, Bill Status, Total Recon Cost, Unbilled Recon, Current Location, Next Destination, Estimated Ready Date, Target Sale Friday, Friday Slips), then sends:
  - vendor check-ins 2 days before due, one nudge, manager call on the due date, daily late reminders with a sharper tone, owner escalation at 5 days late;
  - **estimate first**: when a car reaches a vendor, the vendor is asked for an ESTIMATE and BEFORE photos. No due-date chasing until it's approved. Steps of types in `JIMMY_NO_ESTIMATE_TYPES` (default Detail, Parts, Transport) skip this;
  - **approval by text** (see `jimmy/approvals.py`): a set person for small estimates if an owner set one (Settings > Estimate approvals, e.g. Joey up to $1,000, adjustable per buyer), otherwise the car's **buyer** (Kintone Buyer, matched to the Team tab; a first name like "Danny" works when it fits one person) up to their limit ($1,000 default, or the Team row's own); the step's manager when the car has no buyer on the Team tab; otherwise Ben, with Marc as backup (and Marc when Ben is the buyer and doesn't answer). **No approval without before photos**: an estimate that arrives without them waits as "Waiting on before photos", the vendor is asked again each business day, and it goes to the approver the moment they arrive; Y / A / B and the page's Approve button are refused while the step has none. Also Ben when the estimate is more than 10% over the vendor's standard price, the car's approved recon would pass $2,500 (guess), or the vendor is Flagged. Replies: `Y12`, `N12`, `CALL12`, `Q12` (second quote), `A12`/`B12` between two quotes, `Y ALL`. Nudge after 2 business hours, Ben after 4, Marc after 2 more. Only answers from the approver's own phone count;
  - **second quote** when a step's estimate is over $1,000: another vendor for that step type gets the photos link; after 1 business day the quote(s) go to Ben side by side. If Ben picks the other vendor, the first is told not to start and a driver move is set up;
  - **changes need approval**: extra work on an approved estimate goes through the same approval on the new step total before it's done;
  - **completed photos close the job**: "done" from the vendor records Done Reported and asks for COMPLETED photos; the step is marked Done when they arrive. Then **Ready to Pay** and **Pay By** (Net 15) are stamped, once the approved estimate, before photos and completed photos are all in;
  - invoices are not chased (`JIMMY_CHASE_INVOICES=true` turns the old invoice chase back on); an invoice that is sent is still read and attached;
  - morning lists for step managers, the Parts department (cars needing parts ordered, on order, late) and in-house Detail (ready to start, coming next, due, late);
  - driver moves: pickup when a car is finished at an off-site vendor, delivery to the next off-site vendor, and Thursday's auction run for every finished car aimed at Friday. Vendors marked "works on site" need no move;
  - Friday slip notices (to the step manager; to Ben after a second slip);
  - date-change watch flags to Ben and Marc;
  - unresponsive contacts: after 24 business hours, the other channel; after another 24, the manager is asked to call.
- **Replies** (`/twilio/sms`, `/email/inbound`): Claude reads each reply against that person's open items and returns structured actions (on track, new date with reason, done, problem, waiting on Glenside, picked up, dropped off, location, invoice amount, new contact details). Anything unclear goes to a person. Invoice photos/PDFs are read, matched to the car and attached to the step.
- **Photos and estimate files**: images sent by text or email are sorted into estimates, invoices and vehicle photos, matched to the car (stock number in the message, or the only car waiting), and saved to B2 (`photos/<stock>/<step>/before|after/`, `estimates/<stock>/<step>/`, with a SHA-256 in the log). The step in Kintone gets Before Photos and After Photos counts and a private link to the car's photo page. Set `JIMMY_PHOTO_STEP_TYPES` to limit which step types need photos (default: every vendor step).
- **Everything logged**: every message, field change (old and new value, who caused it), date change, location change, move, decision and run goes into the append-only `events` table. The database refuses updates and deletes on it.
- **One text per vendor per run**: late cars, check-ins, nudges, photo requests and invoice requests for the same vendor go out as one message.
- **Nightly backup** (`python -m jimmy.cli backup`): all Kintone apps, new events, messages and moves as gzip JSON, to Backblaze B2 (turn on 90-day Object Lock on the bucket).
- **Health**: `/health` alerts Marc if no hourly run finished in 90 minutes during texting hours; a failed run texts Marc.

## Find any car

A search box sits on the recon board and on every team member's daily page (`jimmy/search.py`). It finds a car by stock number, last 6 of the VIN, year, make, Model & Trim, vendor or location ("silverado 4471", "camry keystone", "overflow"); every word has to match. The box has the mic, and spoken numbers ("four four seven one") work.

Plain language works too: "blue Chevy truck I bought at JL Freed last Tuesday". Jimmy pulls out the color, body (truck, SUV, van, sedan; taken from the model name when Kintone has no body style), make, where it was bought and when (yesterday, last Tuesday, last week, 12/8, Dec 8), and filters the inventory, sold cars included. A detail Kintone doesn't have for a car never rules it out. If that finds nothing, Claude reads the description against the inventory list and shows up to 5 best guesses, each with a one-line reason; it can only name cars that are in the list. Both kinds of search are logged (`car_search`, `car_search_ai`). Color, body style, source and buyer are read from the Inventory app fields `color`, `body_style`, `source` and `buyer` (guessed codes: fix them in `JIMMY_FIELDMAP` once the real export arrives). Jimmy never writes them.

- **Managers and owners** (Team role Manager or Owner) get every car with a link to its car page, where "Edit this car" changes the Target Run Date and where the car is, and each open step's due date and notes. The board opened from their own list (`/t/<code>/board`) works the same way.
- **Other staff** (drivers, detail, parts) see every car view only: where it is, the step it's on, the next stop and its auction run. No prices. They still check off only their own tasks.
- **Vendors** have no search; they see only their own cars.
- The shared recon board link searches like a manager, but its car pages open view only, because the link isn't one person.

Every edit is a `field_change` event with the person's name, old and new value and the time, and shows in the car's history. Every search is logged too (`car_search`). The Target Run Date is written straight to Kintone, never to Jimmy's lean copy.

## Team notes and asks

Every car page has a **Team notes** thread (`jimmy/teamasks.py`). Any team member who opened the car from their own Jimmy list can post; vendors never see it.

- **@name makes it an ask.** "@Joey is the tint film in stock?" with a due date (blank = next business day) goes to the top of Joey's daily page under **Someone needs you**. Tap a name button under the box to add it; first names work, or the full name with no spaces when two people share one. Several @names = one ask each.
- **Answers come back.** Joey types an answer (or taps Done) on his page or on the car page. It posts on the car's thread and lands on the asker's page as an update.
- **Asks not about a car** go from the "Ask someone on the team" box at the bottom of your own page. A stock number there puts it on that car. Your open asks show under "Waiting on others".
- **Overdue:** an ask still open after its due date gets one text to the person. It counts toward their daily text limit (over the limit it waits for the next list text), and it shows under "Team asks overdue" on the recon board until answered.
- New asks and answers don't text anyone on their own: they ride on the person's normal list texts.

Everything is logged (`comment_posted`, `team_ask_created`, `team_ask_answered`, `team_ask_overdue_text`). Notes live in Jimmy's database (`comments`, `team_asks`), not Kintone. Mock screenshots: `screenshots/team-asks/`.

## Check-in and final inspections

On each car page (`jimmy/inspections.py`). A car newly stocked in Kintone (no recon steps yet, or stocked on/after `JIMMY_INSPECTIONS_START`) is "Waiting for check-in inspection" on the recon board, the dashboard and the list of anyone with the **Check-in Inspector** role (Team tab Role, the Team tab "Inspects" column, or the People page). The form has Body Damage, PDR, Glass, Upholstery, Mechanical, Fluids, Wheels and Detail (Pass/Fail, details with the mic, photos), Parts Y/N and Inventory Review Notes; a Fail needs details and a photo unless the car isn't there. At check-in, "Add another <area> problem" under a Fail adds a separate problem with its own details, photos, vendor, due date and step (loud exhaust and a bad transmission; stored under the result's `more`). Each Fail becomes a Recon Steps row with the vendor in its box (Jimmy's pick filled in; every other active vendor is listed too) and its due date, both required unless the car may go back (arbitration, major mechanical), planned back from the Target Run Date (picked on the same form; required unless the car may go back) at once, and that vendor is told when the form is saved (held for the manager's tap if the car is flagged for arbitration or has a major mechanical issue); Parts = Yes adds a Parts step; a major mechanical Fail texts the buyer. When recon is done the car waits for the **Final Inspector**: same form plus a required walkaround video, recorded on the phone and uploaded straight to Cloudflare Stream (`jimmy/walkaround.py`, docs/walkaround-videos.md; a YouTube link also works), with a public page per car at `/v/<stock>` that goes on the car page, into Kintone and on the auction list (CSV export of the links); a Fail adds a redo step and keeps the car off track until a final check passes. The final form starts with the car's known issues as a list to read; one question after the categories asks if any are still on the car, and those (plus the ones in a failed category) are disclosed at the sale (`jimmy/knownissues.py`). Fail categories map to step types with `JIMMY_INSPECTION_STEP_TYPES` (default Body Damage=Body, Fluids=Mechanical, others by name); new vendor steps are managed by `JIMMY_RECON_MANAGER` (default: whoever manages most vendor steps now). Mock screenshots: `python -m jimmy.inspection_mock /tmp/shots`.

## Owner and manager dashboard
https://jimmy.glensideauto.com/dashboard: sign in with an emailed code (no password),
remembered for 30 days. Owners get an Owner home with the KPIs, an activity and audit
log and owner settings; managers get everything else. See docs/dashboard.md.

**Read-only switch.** Settings has a "Kintone and messages" switch. Jimmy starts read-only: it reads the
real cars from Kintone and shows them, but writes nothing to Kintone and sends no texts or emails until an owner
presses Go live. See docs/read-only.md.

## Forwarded invoices and statements
Text a photo of any invoice, estimate or statement to Jimmy, email it, or upload it under Cars → Invoices. Jimmy
reads every car on it, files each line to its car (with a copy of the paper on the car page), never files the same
bill twice, and puts any line he can't match on the sender's list. See [docs/bills.md](docs/bills.md)
and, for every other kind of file, [docs/papers.md](docs/papers.md).

## Report builder
Reports → Report builder: tell Jimmy what report you want, when, and PDF or CSV; he emails it to you once or on a
schedule. See [docs/report-builder.md](docs/report-builder.md).

## Ask Jimmy (questions and scheduled reports)
People with Prompt Permission (owners by default; owners turn it on for others on the People page or the Team tab)
ask Jimmy questions on the dashboard, by text or by email ("Ask which cars could miss Friday?"), and schedule reports
by email or text link ("send me aging cars every Monday 8am"). Read-only, with a monthly AI spend cap, and everything
logged. See docs/ask-jimmy.md.

## Running locally

```
pip install -r requirements.txt
python -m pytest -q                 # tests on fake Kintone/Twilio data
python -m jimmy.cli demo            # a simulated week, prints every message
JIMMY_FAKE=1 uvicorn jimmy.app:app  # web service on fake data
```

## Deploying on Render

`render.yaml` creates the web service, the hourly job, the nightly backup job and the Postgres database. Enter the secret values in the Render dashboard (never in git). Point Twilio's incoming-message webhook at `https://<web service>/twilio/sms` and Postmark's inbound webhook at `https://<web service>/email/inbound?token=<JIMMY_INBOUND_EMAIL_SECRET>`.

## Kintone

Recon Steps are a table inside the Inventory app (set `KINTONE_CAR_APP_ID`, leave `KINTONE_STEPS_APP_ID` empty). Each write sends the whole table back with row ids and the record revision, so no row is dropped and a change someone made in the meantime is never overwritten.

Field codes default to the ones suggested in the field spec (`jimmy/kintone.py`, `FIELD_MAP`). When the real export arrives, put differences in a JSON file and set `JIMMY_FIELDMAP` to its path. Jimmy never writes Purchase Price, Floored Date or Date We Paid (Grok's fields).

**Lean Kintone and the car page.** Kintone gets only the fields people act on (list and codes: `docs/kintone-fields.md`). Everything else Jimmy tracks stays in its own database (`jimmy/lean.py`) and shows on each car's Jimmy page, `/car/<code>/<VIN>` (`jimmy/carpage.py`), which Jimmy links from the car's "Jimmy Page" field. The code in the link is signed, so a VIN alone can't open a page. To move a field into Kintone later, add it there and add its name to `JIMMY_KINTONE_CAR_FIELDS` or `JIMMY_KINTONE_STEP_FIELDS`; Jimmy copies what it already knows on the next run. Jimmy's picture on the page headers is `jimmy/static/jimmy.jpg`.

**Vendors and step order (`jimmy/assign.py`).** Managers (and a step's own manager) can, from the car page opened through their Jimmy list, move steps earlier or later (Kintone's Recon Steps rows are reordered) and change a step's vendor. A change texts the old vendor to stop and the new vendor that the car is theirs, clears the step's estimate, approval and photo state, keeps the old vendor's part in the event log, and sets up a driver move if the car is at the old shop. For a step with no vendor, Jimmy ranks the vendors who do that work (turnaround, open cars, late cars, date changes, on-time record) and the manager confirms with one tap on their list. Jimmy never picks a vendor on his own.

Settings that need names from the Team list: `JIMMY_DEPARTMENTS` (e.g. `Parts=Joey ...;Detail=...`), `JIMMY_DISPATCHER` (optional; otherwise every Team member with role Driver gets moves), `JIMMY_ESCALATION_OWNER` (default Ben Catanese), `JIMMY_ESCALATION_BACKUP` (Marc Rubino).

New Kintone step fields used by the approval flow: Estimate Status, Approved Estimate, Approval Tier, Estimate Approved By, Estimate Approved At, Done Reported, Ready To Pay, Pay By, Before Photos, After Photos, Photos Link.

## Someone out, or a role handed over

Managers and owners open **Who's covering** from their list (or the recon board): pick who is out, who covers, and
either the first and last day out (sick day, vacation) or **Permanent** (new role, someone leaving, new hire).

- While someone is out, the cover's list shows their items under "Covering for <name>", their texts and approval
  rounds go to the cover marked "[For <name>]", and the cover approves with the absent person's limit. Kintone isn't
  changed, so it all goes back by itself the morning after the last day. "Back early" ends it sooner.
- Permanent: open steps and waiting estimates move to the new person now; done steps and past decisions keep the
  original name; anything still naming the old person (a department, dispatcher) keeps going to the new one.
- A new hire must be on the Team tab first. Everything is logged (`cover_set`, `cover_ended`, `handoff*`,
  `message_rerouted`). Code: `jimmy/cover.py`. Mock pages: `screenshots/cover/`.

## Jimmy Lists (Google Sheet)

Vendors, Team, Price Book, Locations, Step Templates, Settings and Goals live in one Google Sheet instead of extra Kintone apps (`jimmy/sheets.py`). Kintone holds only the Inventory app: cars plus the Recon Steps table, with plain text fields that Jimmy fills with the exact names from the sheet. The message log and date-change history stay in Jimmy's database.

Paste the sheet's link in Settings > Kintone & Jimmy Lists > Jimmy Lists sheet, or set `JIMMY_SHEET_ID` (the whole link or just the id; the Settings link wins) and `GOOGLE_SERVICE_ACCOUNT_JSON` (a Google Cloud service account key; share the sheet with that account's email as Editor). Without `JIMMY_SHEET_ID`, Jimmy falls back to the old Kintone vendors and team apps.

Every read is checked: rows with a bad phone, duplicate name or unknown role are skipped, a missing tab means Jimmy keeps the last good copy, problems are texted to Marc once per version, and every new version is saved in the event log (`lists_version`). Header names are matched without regard to case or order, and the setup doc's names (Vendor Name, Standard Price, Default Days, Bill Approval Limit and so on) work too. Rows with Active = No are ignored. The Settings tab can change rule numbers (manager approval limit, which is also the buyers' default, second quote over, reminder days and so on); texting hours and the sale cutoff stay in Jimmy's own settings. Jimmy writes contact fixes (new mobile or email, opt-outs) back to the sheet and rewrites the Vendor Stats tab when the numbers change.

## Few texts, one to-do page each

Team members and vendors each have a private to-do page at a permanent link (`https://jimmy.glensideauto.com/t/<code>`), so they can bookmark it or add it to their home screen. The page is rebuilt from Kintone every time it opens. Items include estimates to approve (with photos and the estimate file), parts to order, detail jobs due, driver moves, estimates and photos to upload, and new dates. Tapping an item does the work through Jimmy, and the item disappears. Only Jimmy's API token writes to Kintone, so nobody needs a login or a seat. If a link leaks, `POST /admin/rotate-link {"name": ...}` issues a new one.

Texts (`jimmy/teamtexts.py`):
- **Daily link:** one text a day with the page link, plus a later one only when new items arrive. Default times are 8 AM and one hour before texting ends; drivers get 8, 11 and 2. Vendors get 8 and 1.
- **Approval rounds:** at 10 AM, 1 PM and one hour before texting ends, one text lists every estimate. People can approve on the page or reply "12Y 13N".
- **One-off texts:** sent only for off-track items: a late vendor or no reply, work started without approval, a car missing at auction, and a car slipping on cutoff day.
- **Daily limit:** at most 5 texts per person per day, not counting answers to a text the person sent first.
- **Team tab overrides:** each person can change these with the Digest Times, Approval Times, Text Mode (Normal, Quiet or Email) and Daily Text Limit columns.

The demo (`python -m jimmy.cli demo`) prints a texts-per-person-per-day table for a simulated week.

## Target Run Date

A person enters each car's Target Run Date at check-in (Kintone field `target_run_date`): the sale the car is aimed at. The car must be finished by 6 PM the night before. Jimmy plans every open step backward from that cutoff, using turnaround days plus a transport day between steps, and writes each step's `planned_due`. A car is marked off track (`off_track`, `off_track_reason`, `days_behind`) in four cases: a step's due date is after its planned date, a step is still open past its planned date, the projected ready date is after the cutoff, or no run date has been entered. When a car goes off track, its manager gets one text. Jimmy never sets or moves the date himself. If a car misses its sale, he counts a Friday Slip and suggests the earliest sale it can still make. The recon board (its own `/t/<code>` link) lists every off-track car. `GET /admin/links` gives everyone's page link plus the board link. `python -m jimmy.mockup DIR` builds sample pages from fictional data.

## Car locations and the map

When a driver or vendor taps Picked up, Delivered or Done on their page, the phone's browser asks once for location permission and sends GPS with the tap. Jimmy saves it on the car (`gps_lat`, `gps_lng`, `gps_at`, `gps_by`) and in the event log. The inventory map (the board's link + `/map`) shows each lot, auction and vendor that has a car there now as a pin with its car count; empty places stay off the map. **Show all vendors** adds the active vendors with no car. Tapping a pin lists its cars. A car on the road shows at its last GPS point. Filters cover lots, vendors, auctions, off track only and status. Pins come from the Locations tab: add a Coordinates column (right-click the spot in Google Maps and copy the numbers). Vendors can also carry Coordinates on the Vendors tab. The map loads Leaflet and OpenStreetMap tiles in the viewer's browser.

## Reporting

Every run copies Kintone's current state into `cars_current`, `steps_current` and `people_current` in Jimmy's Postgres. For a read-only reporting login, see `docs/analytics.md`.

## Not built yet

See `docs/roadmap.md`, the one list of what's planned. The dashboard shows it on Settings > Roadmap (Owners).


Pre-approval at book price (needs owner sign-off), estimates are kept in Jimmy's database, parts order tracking fields, vendor digest and one-tap car pages, check-in and final check, dashboards, goals and the Monday scorecard, Version 2 purchase and sale verification.
