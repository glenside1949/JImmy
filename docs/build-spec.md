# Jimmy build spec

*As of December 16, 2026. Shared copy: [Jimmy build spec](https://claude.ai/artifact/8FSZao8ypVofQi2KcHmK7e)*

## What Jimmy is

Jimmy is Glenside Auto Sales' inventory and process manager. His job is to cut purchase-to-sale time from about 26 to 28 days toward 12. He does it by chasing vendors, departments and drivers by text and email, keeping Kintone current, and giving everyone a short daily to-do page.

Jimmy never approves a bill, prices or sells a car, stops a purchase, or picks a vendor on his own. People decide; Jimmy reminds, records and ranks.

**How it runs, end to end:**

1. Every hour, Jimmy reads every open car and its Recon Steps from the Kintone Inventory app, and the vendor, team and settings lists from the "Jimmy Lists" Google Sheet.
2. He works out what is due, late or off track against each car's Target Run Date (the Friday sale it is aimed at; done by 6 PM the night before).
3. He sends only the texts and emails that are needed, inside texting hours, through Twilio (texts) and Postmark (email).
4. Replies come back to Jimmy's web service. Claude (the AI) reads them and updates the car, step and Kintone.
5. Everything is logged in Jimmy's own database, copied to reporting tables, and backed up every night offsite.
6. Owners and managers see it all on the dashboard at jimmy.glensideauto.com/dashboard. Staff and vendors each get a personal page link.

Today Jimmy reads the real Kintone cars in **read-only** mode: he writes nothing and sends nothing until an owner presses Go live in Settings.

## Services and tools

Jimmy runs on about a dozen outside services. The running cost is roughly **$100 to $200 a month** at pilot volume, most of it texts and AI. Prices below were checked Dec 13, 2026 on each company's pricing page; usage figures are estimates.

| Service | What it does for Jimmy | Why we chose it | Cost (approx.) | Settings it needs |
| --- | --- | --- | --- | --- |
| **Render** (web service) | Hosts Jimmy's website: dashboard, car pages, to-do pages, and the doors that receive texts and emails | Simple hosting that deploys straight from GitHub, no server to manage; picked Dec 9 | $25/mo (1 CPU, 2 GB) | Set up from `render.yaml` |
| **Render** (3 scheduled jobs) | Hourly run (5 past every hour), reports run every 15 minutes, nightly backup 2:30 AM | Same account, billed by the minute | About $1 to $3/mo total | Same settings group |
| **Render Postgres** | Jimmy's own database: full history log, messages, estimates, reporting tables | Kept next to the app, daily snapshots by Render | $19/mo (0.5 CPU, 1 GB) | `DATABASE_URL` (automatic) |
| **Twilio** (A2P 10DLC) | Sends and receives texts on Jimmy's number (717) 899-9707 | Standard US business texting; campaign approved Dec 10 | Each text about $0.012 incl. carrier fees ($0.0083 + $0.0035 to $0.005). Number $1.15/mo. 10DLC: \~$44 brand + $15 vetting one-time, plus a small monthly campaign fee. Est. $30 to $60/mo at pilot volume | `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_MESSAGING_SERVICE_SID`, `TWILIO_FROM_NUMBER` |
| **Postmark** | Sends Jimmy's email (sign-in codes, reports, auction sheet) and receives replies to jimmy@glensideauto.com | Reliable delivery for system email, handles inbound mail too | $15/mo for 10,000 emails in and out | `POSTMARK_SERVER_TOKEN`, `JIMMY_EMAIL_FROM`, `JIMMY_INBOUND_EMAIL_SECRET` |
| **Claude API** (Anthropic, Opus 5.5) | Reads text and email replies, sorts photos, plain-English search, Ask Jimmy, Report builder | Best at understanding loose replies like "need 2 more days for parts"; separate Glenside Console account | $4 per million tokens read, $20 per million written (a million tokens is about 750,000 words). Replies est. $10 to $40/mo; Ask Jimmy and reports capped at $100/mo | `ANTHROPIC_API_KEY`, `JIMMY_AI_MONTHLY_CAP`, `JIMMY_MODEL` (optional) |
| **Kintone** (Inventory app) | The system of record for cars and Recon Steps. Jimmy reads every hour and writes a few lean fields | Glenside already runs on it; only Jimmy writes, so no extra seats | Existing subscription, no new seats | `KINTONE_DOMAIN`, `KINTONE_CAR_APP_ID`, `KINTONE_API_TOKEN` |
| **Google Sheet "Jimmy Lists"** | Vendors, Team, Price Book, Locations, Step Templates, Settings, Goals, Vendor Stats tabs | Easy for people to edit; avoided new Kintone apps (Marc, Dec 10) | Free | `JIMMY_SHEET_ID`, `GOOGLE_SERVICE_ACCOUNT_JSON` |
| **Grok sync** | Fills Purchase Price, Floored Date and Date We Paid in Kintone; weekly NextGear audit (V2) | Already in place at Glenside | Existing | None. Jimmy reads these fields and is blocked from writing them |
| **Backblaze B2** | Nightly offsite backup and repair photos, locked 90 days so nothing can be deleted | A separate company from Render; very cheap | First 10 GB free, then $6.95 per TB a month. Expect under $1/mo | `BACKUP_BUCKET`, `BACKUP_S3_ENDPOINT` (with https://), `BACKUP_KEY_ID`, `BACKUP_APP_KEY` |
| **Cloudflare Stream** | Walkaround videos: the phone uploads straight to it, it converts them to play on any device, and buyers watch on Jimmy's public /v/<stock> page | Resumable phone uploads, plays everywhere, no YouTube copy and paste | $5 per 1,000 minutes stored a month + $1 per 1,000 minutes watched. At ~80 two-minute videos a week kept a year: about $10/mo at first, about $50/mo after a year (\~$17/mo if kept 90 days) | `CF_ACCOUNT_ID`, `CF_STREAM_TOKEN`, `CF_STREAM_KEEP_DAYS` (default 365) |
| **YouTube (Google Cloud)** | Car walkaround videos from passing final checks posted hourly as Unlisted into each sale's run list playlist; Unlisted copies of every training video, remade ones uploaded nightly | No downloading or uploading by hand; watch stats from YouTube Analytics | Free (YouTube Data API: 100 uploads a day + 10,000 units for everything else) | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` (the channel sign-in is made with Connect YouTube in Settings > Videos) |
| **GitHub** (glenside1949/jimmy, private) | Holds the code; tests + page check run on every PR (GitHub Actions); merged changes go live only at night via the Deploy to Render workflow, with backup first and automatic rollback (docs/safe-deploys.md) | Version history and reviewable changes | Free | None |
| **Leaflet + OpenStreetMap** | The inventory map and car-page map, loaded in the browser | Free and needs no account or key | Free | Coordinates on the Locations and Vendors tabs |
| **jimmy.glensideauto.com** | Jimmy's web address (CNAME at Glenside's DNS to Render) | Links in texts look like Glenside, matching the Twilio samples | Existing domain | `JIMMY_PUBLIC_URL` |

Reports are made into PDFs inside Jimmy (ReportLab), and Ask Jimmy's lookups are safety-checked before they run (sqlglot). Both are free code libraries, not services.

Sources: [Render pricing](https://render.com/pricing), [Twilio US SMS pricing](https://www.twilio.com/en-us/sms/pricing/us), [Postmark pricing](https://postmarkapp.com/pricing), [Backblaze B2 pricing](https://www.backblaze.com/cloud-storage/pricing), [Cloudflare Stream pricing](https://developers.cloudflare.com/stream/pricing/). Claude prices from Anthropic's published model rates.

## What it's written in

Jimmy is written in **Python 3.13**. His web pages are plain HTML built by the server, with a little JavaScript for the map, the mic button and phone GPS. There is no separate phone app; every page works in a phone's browser.

| Piece | What it does | Why |
| --- | --- | --- |
| Python 3.13 | The language for all of Jimmy's logic | The most widely known language, easy to hire for, and first-class support from every service we use |
| FastAPI + Uvicorn | The web server: dashboard, pages, and the doors for incoming texts and emails | Fast, simple and standard for Python web services; runs well on Render |
| PostgreSQL (SQLAlchemy, psycopg) | Jimmy's database and reporting tables | Reliable, free, and readable by Metabase or Looker Studio |
| Anthropic Python SDK | Talks to Claude | Anthropic's official library |
| httpx, requests | Talk to Kintone, Twilio and Postmark | Standard web-request libraries |
| pypdf | Finds the VIN inside a PDF whose file name has none | Pure Python, no cost per file |
| google-auth | Signs in to the Jimmy Lists sheet | Google's official library |
| rapidocr, onnxruntime | Second reading of a receipt's total, on our own server | Free, and the models come with the package |
| boto3 | Uploads backups and photos to Backblaze (it speaks the Amazon S3 format) | The standard S3 library |
| ReportLab | Builds the PDF reports and the auction sheet | Mature, free PDF maker |
| sqlglot | Checks every Ask Jimmy lookup is read-only before it runs | Catches anything that could change data |
| Leaflet (JavaScript) | Draws the maps in the browser | Free, light, no key needed |
| pytest | The automated tests Claude runs on every change | Python's standard test tool |

The code lives in the private GitHub repo glenside1949/jimmy, mostly in the `jimmy/` folder, one file per feature (for example `dashboard.py`, `todo.py`, `auctionsheet.py`).

## Render settings (keys and switches)

All settings live in Render under Environment Groups, then **jimmy-settings**, shared by the web service and all three jobs. Keys and tokens go only there, never in chat, email or a document.

**Filled in automatically by Render (leave alone):** `DATABASE_URL`, `JIMMY_ADMIN_TOKEN`, `JIMMY_INBOUND_EMAIL_SECRET`, `JIMMY_LINK_SECRET`.

| Setting | What it controls | Current value or source |
| --- | --- | --- |
| `JIMMY_FAKE` | 1 = sample cars, 0 = real Kintone cars | 0 since Dec 13 |
| `JIMMY_TEST_MODE` | true = every text and email goes only to Marc, labeled with who it was for. Starting value only: Settings > Test mode and pilot list wins | true until the pilot |
| `JIMMY_READ_ONLY` | Starting value of the read-only switch; the Settings button wins | Starts read-only |
| `JIMMY_TEST_PHONE`, `JIMMY_TEST_EMAIL` | Where test-mode messages go | Marc |
| `JIMMY_ALERT_PHONE`, `JIMMY_ALERT_EMAIL` | Who gets "something broke" alerts | Marc |
| `JIMMY_ALLOW_LIST` | Pilot phone numbers allowed to get texts once test mode is off. The pilot list ticked in Settings wins | Blank until pilot |
| `JIMMY_PUBLIC_URL` | Address used in every link | https://jimmy.glensideauto.com |
| `JIMMY_OWNER_EMAILS` | Break-glass owner emails: Owner before they're on People, or when nobody on People is an Owner with an email | Owners |
| `JIMMY_OWNER_PHONES` | Owner phones for Ask Jimmy by text before the Team tab is filled | Owners |
| `JIMMY_EMAIL_FROM` | Jimmy's sending address | jimmy@glensideauto.com |
| `JIMMY_DEPARTMENTS` | Who runs Parts and Detail | Parts = Joey; Detail = Detail manager |
| `JIMMY_DISPATCHER` | Optional single person who gets all driver moves | Blank = every driver |
| `JIMMY_AI_MONTHLY_CAP` | Starting monthly AI spend cap for Ask Jimmy, reports and Help | $100 |
| `JIMMY_HELP_DAILY` | Help questions per person a day | 30 |
| `KINTONE_DOMAIN`, `KINTONE_CAR_APP_ID`, `KINTONE_API_TOKEN` | Kintone Inventory app access | Set Dec 10 |
| `JIMMY_KINTONE_CAR_FIELDS`, `JIMMY_KINTONE_STEP_FIELDS` | Which lean fields Jimmy may write to Kintone | Optional; adding a name later backfills |
| `GOOGLE_SERVICE_ACCOUNT_JSON` (+ optional `JIMMY_SHEET_ID`, link or id) | Jimmy Lists sheet access; the sheet link is normally pasted in Settings > Kintone & Jimmy Lists > Jimmy Lists sheet | Needed when the sheet is ready |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_MESSAGING_SERVICE_SID`, `TWILIO_FROM_NUMBER` | Texting | Auth token added Dec 11; number +17178999707 |
| `POSTMARK_SERVER_TOKEN` | Email in and out | Postmark server token |
| `ANTHROPIC_API_KEY` | Claude | Added Dec 11 |
| `BACKUP_BUCKET`, `BACKUP_S3_ENDPOINT`, `BACKUP_KEY_ID`, `BACKUP_APP_KEY` | Backblaze backup and photos | Endpoint must start with https:// |
| `CF_ACCOUNT_ID`, `CF_STREAM_TOKEN` | Cloudflare Stream walkaround videos | Token needs Stream: Edit. Without them the final check asks for a YouTube link |
| `CF_STREAM_KEEP_DAYS` | Days to keep walkaround videos on Cloudflare | Default 365; 0 keeps them forever |
| `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | Training videos to Glenside's YouTube channel (docs/youtube.md) | Google Cloud OAuth client (Web application), redirect URI https://jimmy.glensideauto.com/dashboard/youtube/callback. Then an owner presses Connect YouTube in Settings > Videos. Optional `YOUTUBE_REFRESH_TOKEN` overrides the stored sign-in |

**Optional tuning (defaults are built in, change only if needed):** texting hours (`JIMMY_HOURS_START`, `JIMMY_HOURS_END_BY_DAY`, `JIMMY_TZ`), daily text limit per person (`JIMMY_TEAM_DAILY_LIMIT`, default 5), approval round and morning-list times (`JIMMY_APPROVAL_HOURS`, `JIMMY_DIGEST_HOURS`, `JIMMY_DRIVER_DIGEST_HOURS`, `JIMMY_VENDOR_DIGEST_HOURS`), runaway stop (`JIMMY_MAX_MESSAGES_PER_RUN`), second quote threshold (`JIMMY_SECOND_QUOTE_OVER`, $1,000), escalation people (`JIMMY_ESCALATION_OWNER` = Ben, `JIMMY_ESCALATION_BACKUP` = Marc), car-total owner limit (`JIMMY_CAR_TOTAL_OWNER_LIMIT`, $2,500), day cost (`JIMMY_DAILY_OVERHEAD_COST` $20, `JIMMY_DAILY_INTEREST_COST` $7), auction (`JIMMY_AUCTION_LOCATION` = Manheim Auto Auction), home lot (`JIMMY_HOME_LOCATION`), steps with no estimate (`JIMMY_NO_ESTIMATE_TYPES`: Detail, Parts, Transport), inspection settings (`JIMMY_INSPECTIONS_START`, `JIMMY_INSPECTION_STEP_TYPES`), our NextGear dealer and Manheim account numbers for reading their emails (`JIMMY_NEXTGEAR_DEALER`, `JIMMY_MANHEIM_ACCOUNT`), and AI model (`JIMMY_MODEL`, default Claude Opus 5.5). Most of these can also be set on the Settings tab of the Jimmy Lists sheet.

## Every feature and where it lives

Jimmy has four places people meet him: the **dashboard** (owners and managers), **personal pages** (everyone, by link), **texts and emails**, and **scheduled jobs** that run on their own. Everything below is merged into main unless marked pending.

### Dashboard: jimmy.glensideauto.com/dashboard

Sign in with an emailed 6-digit code or one-tap link; no passwords; the device stays signed in 30 days. A **Find a car** search box sits in the blue bar on every page: stock, last 6 of VIN, year, make, model, vendor, location, or plain English ("blue Chevy truck from JL Freed last Tuesday"), with AI suggestions when nothing matches.

**Mobile-first layout (Dec 13):** on a computer the menu is a dark sidebar with an icon per section and a red marker on the open page (other sections' pages pop out on hover; tablets get a narrow icon rail). On a phone a bottom tab bar holds the most-used pages by role: Home (owners), Board, My list (if the person has one), Asks, then Map or Auction to fill four, plus **More** for every other page and Sign out. The open section's pages are a row of chips under the header. Wide tables turn into one card per row on a phone, the Recon board has swipeable "Cars by step" columns, everything tappable is at least 44px tall, grey skeleton placeholders show while a page loads, and empty spots and errors say what to do next. Staff and vendor to-do pages and car pages get the same tap sizes, loading and empty/error states. Screenshots: docs/screenshots/mobile-first/ (regen: `python -m jimmy.dashboard_mock out --mobile`).

| Menu section | Page | What it does | Who |
| --- | --- | --- | --- |
| Home | Owner home | Days purchase to sale vs the 12-day goal, recon by stage, off-track cars, this Friday's run and slips, holding cost ($27 per car per day), recon spend per car vs $1,220, estimates waiting, second-quote compliance, vendor highlights, team items by person, Goals, weekly partner numbers, underwater tile, V2 money and title placeholder | Owners |
| Cars | Recon board | Every off-track car, top priorities right now, cars waiting for check-in or final inspection, overdue team asks. Each car card shows the vendor's job status tag (Car here, Working on it, Waiting on parts, Waiting on Glenside...) with how long, and **Vendors waiting on us** lists every vendor waiting on Glenside, longest first. **Cars by step** columns: each car card has a mark (green check on track, amber ! at risk = its step is due today, tomorrow or past due, red ! off track = behind its Target Run Date), days in step and days in stock (amber at 12, red at 20); each column header says how many need attention, with a green/amber/red bar (Dec 16). **Pulled from this week's run** (Dec 21): a red tile with the reasons and a card listing every car taken off the current sale's run (reason, who pulled it and when, where it is, new run date, Manheim told yes/no with a Manheim told button); a pulled car's tile in Cars by step says why. Starts over the day after each sale (jimmy/pulled.py). **Not at auction yet** and **need a CR** tiles (Dec 22) count this sale's cars; the TV board shows both | Owners, managers |
| Cars | Add a car | Type a new car straight into Jimmy (Dec 30, jimmy/addcar.py, docs/kintone-replacement.md): the VIN fills in year, make and model, and the stock number is its last 6. Refuses a VIN already in stock or pending and a stock number already used. Goes to Kintone until Settings > Move off Kintone switches, into Jimmy's own records after it | Owners, managers, Billing |
| Cars | Inventory | Every car in stock or pending, one row each (Dec 22, jimmy/inventory.py, docs/inventory.md): opens with year, make, model, buyer, source, location, Target Run Date, days in stock and purchase price, oldest first. Sort by any column, Hide pending, Choose fields (any Jimmy or Kintone field), and save it all as a named view that everyone who signs in can open. Money fields only for Owners, Admins and Billing | Owners, managers, Billing |
| Cars | Map | Manheim-area map: each lot, vendor and the auction with cars there now as a pin with its car count (empty places are hidden; Show all vendors adds the rest); tap for the cars; filter by off track and status | Owners, managers |
| Cars | Cars to update | What each car in stock is still missing (Marc, Dec 31; jimmy/tofinish.py): a confirmed location, a run date, its check-in or its final check, fixed on the same page one car at a time or several together. The number on top is how many cars are left. A location is asked about when nobody confirmed it in Jimmy, or when no recon work is open on the car and nobody has confirmed it for 7 days. Also on every team member's own list (/t/<code>/tofinish). Check In / Final Check and Parts people can set a run date here only on a car that needs one | Everyone on the team; vendors never |
| Cars | Auction list | This Thursday's run list: stock, VIN, car, where it is now, ready or not, what's left, walkaround video, driver notes; printable. **Download walkaround video links (CSV)**: stock, VIN, car, video name and public link for every car in that sale | Owners, managers |
| Office | Register run list | The list that tells the auction which cars we're running (Marc, Dec 28, from Rob's file; jimmy/registerlist.py): the auction list's cars in Run # order, minus pulled ones, with Run #, RUN DATE, YEAR, MAKE, MODEL & TRIM, VIN, Color, Miles, CR Date and CR. **Download the Excel file** gives GS-RUN-MM-DD-YY.xlsx to email to the auction; Jimmy doesn't send it. Due two days before the sale (Wednesday for a Friday, Monday for a Tuesday) | Owners, managers, Billing |
| Office | Not at auction yet | How many cars due for the next sale aren't at the auction (Dec 21, jimmy/notthere.py): the auction list's cars, minus pulled ones, minus those already there. Grouped as Ready, needs a ride / On the way / Still being worked on, with where each is, what's left, a "not confirmed" tag on old Kintone locations, and It's there (one car or several). Count on the recon board, Owner home, the auction list and every team member's own list | Owners, managers, Billing; the whole team from their own list; the board link looks only |
| Cars | Underwater | Cost so far (purchase + recon + $27/day) vs MMR at purchase; MMR from Kintone or typed in, never guessed | Owners, managers |
| Cars | Arbitration | Cars that aren't what we thought we bought: flagged on the check-in inspection (Arbitrate this car + why) or on this page; status, date submitted, amount requested, amount received, date received, notes, photos (2048 px, .zip download) and video (Cloudflare Stream) added at check-in, on the car page or here; Kintone "Purchase ARB requested" cars to add. The buyer gets a text and a Submit arbitration item. See docs/features.md | Owners, managers |
| Office | CR tracker | Every car's CR status before the sale (Dec 21, jimmy/crtrack.py): ready count for the next sale, a tile per status (Needs CR, Redo CR, Decide, CR good, No CR needed, Not on a run), work-these-first, each run by status, CR numbers and ages; every number opens the matching list (search, CSV). Reads Kintone's CR, CR Date and CR Notes; new CRs and marks saved in Jimmy only. Redo after 30 days: Settings > Auction sheet & Ask Jimmy > CR tracker | Owners, managers, CR Disputes edit; Billing views |
| Reports | Profit recommendations | Up to five recommendations a week for more profit in less time, with the numbers behind each one, whether earlier ones worked, and the small changes Jimmy made to his own working rules (Dec 25, jimmy/profitplan.py, jimmy/learn.py, docs/profit-recommendations.md). No AI cost. The Monday email is on (Marc only for now); the rule changes are off. Both are in Settings > Auction sheet & Ask Jimmy | Owners |
| Office | Jimmy ARB Intel (on Sales ARB and the car page) | For each arbitration on a car we sold (Dec 23, jimmy/arbintel.py, docs/arb-intel.md): the purchase condition report, Carfax, inspections and recon work as a synopsis, and whether the claim holds up under the NAAA policy and Manheim's rules. The policy is under Settings > Auction sheet & Ask Jimmy |
| Office | Carfax & CRs | Carfax and condition report PDFs from two Google Drive folders (Dec 22, jimmy/carreports.py, docs/car-reports.md): checked hourly, matched by VIN, read by Claude, and used to fill blank damage items, grade, light, Carfax notes and last service on the car page and check-in form. Lists what needs a look, files with no car, and cars missing a report. Writing into blank Kintone fields is a Settings switch, off to start | Owners, managers, CR Disputes edit; Billing views |
| Cars | CR drops | Cars the auction graded lower for the sale than the CR we bought them on (Incoming CR vs Sale CR). Sale CR typed on the car page or here (or a Kintone "Sale CR" field). Each drop gets an estimated cost ($250 per 0.1 to start, Settings > Auction sheet & Ask Jimmy > CR drops); whoever has the CR Disputes role (else Rob) gets one text and a Fight CR drop item at the top of their list, ranked by dollars. Status To dispute / Disputed / Raised / Lost / Let it go, notes, CR after the dispute | Owners, managers |
| Cars | Invoices | Forwarded invoices, estimates and statements (text, email or upload): Jimmy always asks which vendor (never trusts the letterhead), then every car on the paper filed to its car with a copy, never twice; lines Jimmy can't match go on the sender's list; bills over the estimate flagged. Final invoices are then emailed to Bill.com (glenside@bill.com) once, when an owner turns it on in Settings > Vendors > Bill.com. Jimmy never approves a bill. Files that aren't bills (titles, buyer's orders, condition reports, Carfax, payment papers, insurance, Word and Excel files) are read and applied too: docs/papers.md. See docs/bills.md | Owners, managers |
| Cars | Car page | Steps, vendors, estimates, photos, dates, location, map, team notes and @asks, purchase info from Kintone (Red/Green Light, CR score and report, Carfax, last service, check-in notes, pre-existing conditions, check-in photos, purchase ARB; not for vendors), inspections, arbitration, all vehicle details, searchable history. Managers can reorder steps, change vendors, edit Target Run Date, location, due dates and notes. A sold car keeps its page for good, opened from search: view only except team notes and Status, never for vendors (jimmy/soldcar.py) | Owners, managers (staff view only, no prices) |
| Office | Manheim payments | Every line of Manheim's Payment History by day (Dec 26, jimmy/mhsheet.py, docs/statements.md): paid to us, what we paid Manheim, what NextGear paid Manheim, with or without a car. Search by VIN, stock, car, payment or invoice number, amount or date; date range; day totals; upload several files at once. Overlapping files count once. Filled by the nightly Manheim email | Owners, Billing |
| Office | Titles | Every car in stock and sold with its title status, in buckets: running / in stock / sold, with and without a title, and CRITICAL (sold, no title, 16+ days since the sale). Every value is changed in the list and saved in Jimmy, never in Kintone. Critical cars and Title Follow Up dates go on the title clerk's list. See docs/titles.md | Owners, Titles role |
| Cars | Car came back (on a sold car's page) | One form for an undone sale: same Kintone record back to In stock, old sold date and price cleared, Sales ARB claim updated, location, next run date and repair set, new check-in needed (Dec 27, jimmy/cameback.py, docs/pending-sold.md) | Owners, managers |
| Office | Pending & sold | Every PENDING car, and every sold car still owed money or with no title. Status (In stock, Pending, Sold, Voided) is set at the top of the car page by owners and managers and written to Kintone's Status, Sold Date and Sold Price. Sold needs a date and an amount. One weekly item on the list of whoever has the Pending & Sold role (nobody: an Owner named Rob). See docs/pending-sold.md | Owners, managers, Billing, Pending & Sold role |
| Office | Cost review | Every car on the next sale, the day before: purchase price, costs by type, estimates for what isn't billed yet, title status, a Reviewed tick, and the Floor (purchase - ARB + costs + estimates) that goes on the auction sheet. On Billing's list until done (docs/cost-review.md) | Owners, Billing |
| Cars | Deal Jacket Closing | Money owed on cars we sold, until it's $0. Starts from the Kintone sold-cars (Owed) export; Manheim Seller Payment Remittance CSVs are read directly and matched by VIN + sold date (Sub-Total counts, AR Deduct noted); other receipts/NextGear statements read by Claude; NextGear unapplied funds shown, not counted as owed. Never written to Kintone. Manheim Payment History and NextGear Disbursement Detail (Excel) are read directly too; a tile per sale with money due filters the list to that sale: due, paid to us, paid to NextGear, still due (paymatch.py). See docs/deal-jacket.md | Owners, Billing |
| Reports | Auction sheet | 8 PM sheet the night before each sale, same cars as the auction list, pulled cars marked: recipients, column sources, download PDF, next week, email me now | Owners |
| Reports | Vendor scorecard | Spend, turnaround vs target, cars held, holding cost, a score and advice per vendor type; vendors not using Jimmy, when they last did, what's waiting on them, and how many jobs they said has the car, estimate, done and invoice on, with the stock numbers missed (jimmy/foursteps.py) | Owners, managers |
| Reports | Team scorecard | People not using Jimmy, when they last did and what's waiting on them; our own team by person, a column per day and this week vs the week before: internal details, check-ins, final checks, cars moved by driver, and average response time in working hours by kind of task; the cars behind each number (Dec 22, jimmy/teamscore.py) | Owners |
| Reports | Ask Jimmy | Ask questions in plain English (type or mic); answers with tables and "how Jimmy got this"; save as a scheduled report; starter reports | Prompt Permission (owners by default) |
| Reports | Report builder | Describe a report in plain words; emailed as PDF or CSV once or on a schedule; Edit, Send now, Delete | Prompt Permission, own reports only |
| Reports | Locations | The three locations side by side: cars in stock, off track, at risk, days in stock, sold, days purchase to sale, days to check-in, recon $ per car, sold on first run date. Each car counts at the location that checked it in; tap a location for its recon board | Owners, managers, Billing |
| Reports | Pulled from run | Every week's cars pulled from the run: counts by reason (all weeks), each week's total and Manheim-not-told count, each car with reason, who pulled it and Manheim told (Dec 21, jimmy/pulled.py) | Owners, managers |
| Reports | Where the days go | Splits each car's days by what it waited on (approval, estimate, parts, driver, vendor, detail, final check, waiting for sale) to find the bottleneck; card on each car page | Owners, managers |
| Reports | Accrual inventory | Every car in stock or pending, without Annville cars, with Marc's 18 columns from his 11/30/26 file plus STATUS: days, dates, purchase type, purchase price and total recon, with the purchase price total (Dec 28, jimmy/accrual.py, docs/accrual.md). Emailed as a CSV at 11 PM on the last day of each month; each month's list is kept. Who gets it: Settings > Auction sheet & Ask Jimmy | Owners, Billing |
| Team | My list | Your own to-do list inside the dashboard | Anyone on the Team tab |
| Team | Team asks | Every open @ask, who owes it, due date, overdue | Owners, managers |
| Team | Covering | Hand someone's role to another person for a few days (reverts itself) or for good (moves their open steps and estimates) | Owners, managers |
| Settings | People | Role tags with locations (several per person, ticked in a grid: All or Manheim / Wyandotte Road / Salem), filter by role and location, titles, watch-for focus items, Prompt Permission switch. Roles and permissions card: what each role can do, our locations and other spellings, which step type each in-house role does, and Set from where cars are now (processing locations for cars already in stock) | Owners edit roles; managers view |
| Settings | Vendor agreement | Each vendor's agreement status (green signed, amber pending or older version, gray not sent) and insurance status (green on file with expiry, amber due or expiring within 30 days, red overdue or expired); Text or Email the link; record page with signed copies, certificate history and upload; CSV. Owners: edit the wording (every save is a new draft version), Approve this version, Send to every vendor who hasn't signed, automatic links on or off | Owners, managers (wording: owners) |
| Settings | Test mode and pilot list | Test mode on or off, the test email and phone, and tick who is on the pilot list. Saved in Jimmy and wins over Render; works in read-only mode (Dec 16) | Owners, admins, managers |
| Settings | Videos: walkaround videos | Video quality for the final inspection: 720p to start, or 1080p (the form tells the inspector which camera setting), and how many days videos are kept (365 to start) | Owners |
| Settings | Training videos on YouTube (Settings > Videos) | Connect YouTube; each training video's YouTube link (Unlisted) and whether a remade one is waiting to go up; Publish now / Try again; Turn off; what happens to the old copy when a video is remade (Private, delete, or leave Unlisted); paste links of hand uploads; Download the links (CSV). The nightly job uploads new and remade videos (up to 100 uploads a day, YouTube's quota). Car walkaround videos: on/off and the last hourly run (see Auction list > Walkaround videos for YouTube) | Owners |
| Settings | Roadmap | What's planned, partly built and built, with how each item works and what's still to decide. Drawn from `docs/roadmap.md` | Owners |
| Settings | History log | Every text, email, edit, move, estimate and sign-in; plain-English search; filters | Owners |
| Settings | TV recon board | Turn the TV board on (makes its secret link), View, Copy, New link (old link stops at once), Turn off, and Show dollar totals (off by default). See the TV recon board under Personal pages | Owners |
| Settings | Settings home | Search box, Launch checklist (owners), and one card per group with its status: People & access, Kintone & Jimmy Lists, Texting & consent, Estimate approvals, Auction sheet & Ask Jimmy, Videos, TV recon board, Security & history. Each card opens a page with only those settings | Owners (managers see People and Text consent) |
| Settings | Settings > each group (and Advanced > All owner settings on one page) | Go live or read-only switch, Jimmy Lists sheet (paste link, Jimmy's email to share with, Test connection), who can sign in, everyone's page links with New link, sign-in log, sign out every device, which Kintone field feeds each car detail, estimate approval rules (small-estimate person and amount, buyer limits, per buyer) | Owners |
| Help | Help | Ask how to use Jimmy ("How do I approve an estimate?"); answers from Jimmy's docs for your role, with common questions to tap; can't see cars or numbers | Everyone who signs in |
| Help | What Jimmy does | Every feature in plain words, grouped by area, each linking to its page; training videos link at the top. Public versions for the team (/about) and vendors (/about/vendors: no dollars, no other vendors) (Dec 16) | Everyone who signs in |

**Approval wait (PR 33):** an "avg approval wait" tile and "Approval speed, last 30 days" table on Owner home, counting working hours only, with a reminder text after 2 hours.

### Personal pages (no login, private link)

- **First-time tour** (Dec 16): the first time someone opens their to-do page (staff, vendors) or the dashboard (owners, managers), a 6-card walkthrough for their role opens over the page. It pops up once per person; **Show me around** on the to-do page, Need help box and Help page opens it again. The last card links the training video and What Jimmy does
- **Daily to-do page** for every team member and vendor at a permanent link (jimmy.glensideauto.com/t/code). Order: teammate @asks first, then items someone else is waiting on (by dollars held up, with who is waiting), then the rest. Only the top 10 show, the rest behind "Show more". Tap an item done and it disappears. Opens with a role-worded "Do this next". Vendors also see an insurance box (upload a certificate) until a current one is on file.
- **Signing page** (/c/code, 14 days, one use): text consent for staff; for vendors the vendor agreement (required), text consent (optional) and an optional certificate of insurance upload, on one page.
- **Automatic prioritization:** ranked by what waiting costs Glenside ($27 a car per day; a missed Friday sale is about 7 days, $189), per minute of effort. Each item shows a short "why". Vendors never see dollars or other vendors' names.
- **Car page** for each car (jimmy.glensideauto.com/car/code/VIN), linked from Kintone's Jimmy Page field. Edit controls only through a person's own list; the Kintone link is view only.
- **Check-in and final inspections** on the car page, built for a phone on the lot: Body, PDR, Glass, Upholstery, Mechanical, Fluids, Wheels, Detail, each Pass or Fail with details and photos. The check-in form also asks for the Target Run Date (required, picked from the next sales; only a car flagged for arbitration or a major mechanical issue can go without). Each Fail becomes a recon step with a suggested vendor; any active vendor can be picked. Who does it and a due date are required on every Fail, unless the car may go back. One failed area can hold several separate problems (loud exhaust and a bad transmission), each with its own details, photos, vendor, due date and step. Final adds the required walkaround video: **Record or pick walkaround video** sends it from the phone straight to Cloudflare Stream, and buyers get a public page with a player at jimmy.glensideauto.com/v/<stock> (no sign-in). That link goes on the car page, Kintone and the auction list, whose **Download walkaround video links (CSV)** exports every car's link for the sale. A YouTube link still works as a backup. The check-in form has an **Arbitrate this car** box with a required reason, which puts the car on Office > Arbitration. Both forms open with the car's purchase info from Kintone (light, CR, Carfax, pre-existing conditions, check-in photos) so the inspector knows what was already there. Kintone files open through Jimmy's API token (no Kintone seat needed); fields are found by name and can be re-picked on Settings > Inventory fields > Purchase info. **Import old check-ins** (Settings > Kintone & Jimmy Lists) takes the Kintone Inventory export (CSV) and keeps each car's check-in fields (check-in date, CR date and CR, inventory review notes, Kintone location, light and notes, factory warranty, last service, pre-existing conditions, Carfax notes, check-in notes) and its recon step rows; they show as a read-only "History before Jimmy" box on the check-in inspection and car page, the board marks those cars "Imported check-in" until someone re-does the check-in in Jimmy, and a car with an old check-in date or notes counts as checked in. Purchase ARB Requested, ARB Notes and Requested Adjustment show only with arbitration, and "Add to the list" carries them in as date submitted and amount requested.
- **Vendor job statuses** on each job card of a vendor's page: **Car here**, **Working on it** (only after the estimate is approved), **Waiting on something**: **Waiting on parts** (which part, date it arrives) or **Waiting on Glenside** (what for). Also Done with completed photos, New date, Send final invoice, Found more work (extra-work estimate) and Report a problem. Text replies work too ("in progress", "waiting on a fender, here Thursday", "waiting on you for the keys"). Jimmy fills in the rest (Scheduled, Needs estimate, Needs before photos, Waiting on approval, Finished, Ready for pickup, Done). The car page shows the status history and time in each status. See docs/vendor-statuses.md
- **Photos from any phone:** iPhone HEIC photos are accepted everywhere (pages, texts, emails). Photos are shrunk on the phone before upload: car photos to about 640 x 480, photos of paper to 1600 px so they stay readable
- **Photo page** for each car's before and after photos.
- **TV recon board** (jimmy.glensideauto.com/tv/secret, no sign-in) for the TV in the owners' area: full screen, big type, refreshes itself every minute. Headline numbers (cars in recon, off track, ready for this Friday, vendors waiting on us, days in stock, days to sale vs the goal), then four boxes: Off track, this Friday's auction, Vendors waiting on us, Top priorities. Nothing on it can be clicked or changed, and it never shows VINs, phones, emails, prices, MMRs or estimates; dollar totals only if an owner turns them on. Off until an owner turns it on in Settings > TV recon board, where New link and Turn off kill the old link at once (Dec 16).
- **Mic button** on every text box for speech to text.
- **Need help?** box at the bottom of every team member's list: ask how to use Jimmy and get an answer for your role (not on vendor pages).
- Pages for search, board, map, people, cover, auction list and vendor scorecard also open from a team member's link, with the same role rules.
- **Training videos** (public, no login), all three on jimmy.glensideauto.com/training: /training/team (employees, about 2.75 minutes), /training/process (How a car moves through Jimmy, about 6.5 minutes) and /training/vendors (about 3.5 minutes), each with a voiceover, captions and a step-by-step guide. Updated Dec 16 for vendor job statuses, walkaround videos recorded in Jimmy with the public buyer page and CSV, and iPhone photos. Linked from the welcome email, a "How Jimmy works" card on every to-do page (staff and vendors), the Help box and the dashboard Help page.

### Texts (Twilio) and email (Postmark)

| What | When | To |
| --- | --- | --- |
| Morning link to the to-do page, plus one later only if something new | 8 AM (drivers 8, 11 and 2); a manager or owner can pick 6 to 11 AM per team member on People | Each team member and vendor |
| Approval round: every estimate waiting, reply "12Y 13N" | 10 AM, 1 PM, end of day | Approvers |
| Estimate request with before photos; completed photos when done | When a car reaches a vendor; when they say done | Vendor |
| Off-track or late alerts, one text each | As it happens | Step manager; Ben at 5 days late |
| Escalation over $1,000, over price book by 10%, car total over $2,500, or flagged vendor | As it happens | Ben, Marc as backup |
| Second quote over $1,000 | Photos to a second vendor; both quotes to Ben after 1 business day | Vendors, Ben |
| Vendor waiting on Glenside (keys, title, an answer) | Right away, a reminder after 2 working hours | The step's manager |
| Vendor still waiting on Glenside after 4 working hours | Once | Ben (escalation owner) |
| Overdue @ask | Once | The person who owes it |
| Auction list preview and final | Thursday noon and 5 PM | Drivers, managers, owners |
| Auction sheet email (PDF + table) | Thursday 8 PM | Owners (list set on the page) |
| Ask Jimmy by text or email: start with "Ask"; "Send me ... every Monday 8am"; "My reports"; "Stop report 3" | Any time; answers wait for texting hours | People with Prompt Permission |
| Help by text or email: start with "Help" and the question ("Help how do I find a car?"). A bare HELP still gets the required opt-out reply, plus how to ask | Any time | Anyone on the team |
| Dashboard sign-in code | On request | Owners and managers |
| Something broke, or a run was missed | As it happens | Marc |

**Rules for every text:** texting hours 8 AM to 5 PM Mon to Wed, 6 PM Thu, 3 PM Fri, no weekends. At most 5 texts per person per day. One text per vendor per run. STOP, START and HELP honored; opted-out people get email. Reply codes: Y12 yes, N12 no, CALL12, Q12 second quote. Only the approver's own phone counts. A runaway stop pauses all texting if one run tries to send too many; Marc texts RESUME. Claude reads every reply; anything unclear goes to a person.

### Rules Jimmy enforces

- Estimate and before photos first; no work until approved. No approval without before photos: an estimate without them waits ("Waiting on before photos") and the vendor is asked again daily. Detail, Parts and Transport skip the estimate. Changes need approval before work.
- Estimate approvals (Settings > Estimate approvals, adjustable per buyer): small estimates to a set person if one is set (e.g. Joey up to $1,000), then the car's buyer up to $1,000 or their own limit (the step's manager if the car has no buyer on the Team tab); above that Ben, with Marc as backup. Joey orders parts without approval.
- **Ready to Pay** when approved estimate, before photos and completed photos are all in; Pay By is 15 days later (NET15). Jimmy does not chase invoices.
- Every car's last stop is Manheim Auto Auction; done by 6 PM the night before its Target Run Date. Jimmy never sets or moves that date; he flags it and counts a Friday Slip.
- Only a driver's tap at the right spot (phone GPS) moves a car.
- A vendor can't mark a job Working on it before its estimate is approved.

### Scheduled jobs (Render)

| Job | When | What it does |
| --- | --- | --- |
| jimmy-hourly | 5 minutes past every hour | Reads Kintone and the sheet, updates reporting tables, plans steps, sends due texts, writes lean Kintone fields |
| jimmy-reports | Every 15 minutes | Scheduled Ask Jimmy and Report builder reports; Thursday 8 PM auction sheet |
| Nightly tune-up (Claude scheduled task, not Render) | 12:47 AM Eastern | Claude runs both test suites and looks for ways to make Jimmy faster and more reliable: at most one small PR a night, with tests, never merged by itself (Marc merges), no texts, emails or changes to Render, Twilio, Kintone or the sheet; bigger ideas come back as suggestions |
| jimmy-nightly-backup | 2:30 AM Eastern | Kintone records and the day's history to Backblaze; deletes walkaround videos older than `CF_STREAM_KEEP_DAYS` |

## Who sees what

Roles and permissions are managed in Jimmy on Settings > People (owners only; People wins over the Team tab of the Jimmy Lists sheet). Every role change is in the History log, and the last Owner who can sign in can't be demoted. Admin sits above Owner: only an Admin changes or deletes Owners and Admins, and Jimmy always keeps one Admin. Delete person (typed-name confirm) removes someone everywhere; Restore undoes it. `JIMMY_OWNER_EMAILS` is only a break-glass fallback. Since Dec 17 a person can hold several role tags (Owner, Admin, Manager, Billing, Check In / Final Check, Parts, Driver, Internal Detail/Wash/Mechanic/Wheel/Misc, Arbitration, CR Disputes, Buyer), each for All locations or for some of them; there is no Staff role. Work for a car (Parts, in-house steps, check-ins) goes to the role holder at the car's processing location, then to whoever has the role for All. Billing signs in, sees everything, and can only add costs and notes. Access is checked on every click, so changing a role or marking someone Inactive takes effect at once.

| Role | Dashboard | Prices | Can edit | Ask Jimmy and reports |
| --- | --- | --- | --- | --- |
| Owner (Ben, Marc, Rob) | Everything, including Owner home, Auction sheet, History log, Settings | Yes | Everything, plus who signs in and the Go live switch | Yes by default |
| Manager | Everything except owner-only pages | Yes | Target Run Date, location, step order, vendor, due dates, notes, estimate approvals up to $1,000 on cars where they are the buyer, or on their steps when the car has no buyer | Only if an owner turns on Prompt Permission |
| Buyer (e.g. Ben, Danny) | As their dashboard role allows | Yes | Approves estimates on the cars they bought (Kintone Buyer), up to their Team tab limit or $1,000; nothing is approvable until the vendor's before photos are in | As their role allows |
| Staff (Parts, Detail, drivers, title clerk) | No; personal page only | No | Check off their own items, inspections if they hold an inspector role, notes and @asks | Only with Prompt Permission |
| Vendor | No; personal page only, their own cars | Their own estimates only | Estimates, photos, done | Never |

Every edit is logged with the person's name and time.

## Data, logs and backups

Everything Jimmy sees or does is kept, as Marc asked, so later questions can be answered from history.

- **History log:** every message in and out, field change, date change, location move, estimate, approval, page tap and sign-in, with who and when. It can't be edited or deleted.
- **Reporting tables**, refreshed every hour: cars\_current, steps\_current, people\_current, plus messages, estimates, photos, transport\_jobs and team asks. Metabase or Looker Studio can connect with a read-only login (see docs/analytics.md).
- **Kintone stays lean:** Jimmy writes only the fields people act on (Target Run Date, current location, location type, step status, estimate, estimate status, approved estimate, photos link, Ready to Pay, Pay By, and the Jimmy Page link). He never writes the Grok fields.
- **Photos** are stored in Backblaze, not Kintone; Kintone gets counts and a private link.
- **Nightly backup** of the Kintone records and the day's history to Backblaze, locked for 90 days. Render also snapshots the database.
- **Read-only mode** keeps all of this running while sending nothing; held messages show in the log as "held (read-only)".

Updates, rollbacks and downtime alerts (Dec 18): see `docs/safe-deploys.md`.

## Status and what's next

**Built and merged:** everything above, through PR 87 on Dec 16 (car pages, lean Kintone, to-do pages, prioritization, search, team asks, covering, vendor scorecard, dashboard, inspections, arbitration, Ask Jimmy, report builder, auction sheet, underwater, where the days go, approval wait, read-only mode, text consent, vendor agreement, welcome emails, training videos, test mode and pilot list in Settings, iPhone photos, walkaround videos on Cloudflare Stream, vendor job statuses). Real Kintone cars have loaded on the dashboard in read-only mode since Dec 13.

**Left before go-live:**

- [ ] Fill the Jimmy Lists sheet (mobiles, emails, step types, coordinates) and connect it (`GOOGLE_SERVICE_ACCOUNT_JSON` in Render, then paste the link in Settings > Kintone & Jimmy Lists > Jimmy Lists sheet and press Test connection)
- [ ] Confirm the domain in Render and set `JIMMY_PUBLIC_URL`
- [ ] Point Twilio incoming texts and Postmark inbound email at Jimmy, and forward the jimmy@ Google mailbox to Postmark (docs/mail-desk.md)
- [ ] Collect signed text consents from pilot vendors and staff
- [ ] Approve the vendor agreement wording (attorney review), then send it to the pilot vendors
- [ ] Confirm the real Kintone field codes under Settings, Car details
- [x] Cloudflare Stream account and `CF_ACCOUNT_ID` / `CF_STREAM_TOKEN` in Render (walkaround videos, Dec 16)
- [ ] Record a test walkaround on a final inspection
- [ ] Tick the pilot people on Settings > Test mode and pilot list
- [ ] Press Go live, then turn test mode off in Settings

**Roadmap:** `docs/roadmap.md` is the only list. The dashboard shows it on Settings > Roadmap (Owners), a few minutes after a change is merged, with no release.

| When | Milestone |
| --- | --- |
| Week of Dec 21 | Pilot with a few vendors and staff |
| Jan 4 | All vendors on |
| Jan 15 | V2: money and title, and purchase and sale checks |
