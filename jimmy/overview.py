"""What Jimmy does: an overview of the platform and every feature in plain words (Marc, Dec 16: "give all of the
features and overview to the platform in the platform so everyone knows what it does").

Three versions of one page, written from docs/features.md, docs/build-spec.md and docs/roadmap.md:
* /dashboard/about   Owners and managers (Help > What Jimmy does). Every feature, with a link to where it lives.
* /about             Public, no sign-in, for the Glenside team (staff never sign in). Same features, no links into
                     the dashboard. Linked from every team member's to-do page, the Help page and /training.
* /about/vendors     Public, for vendors: only what a vendor does with Jimmy. No dollars, no other vendors, and no
                     pitch about getting paid faster.

Rules for the wording (Marc): say VIN, never V-I-N; no phone numbers; texting is essential; every setting lives under
Settings. When a feature is added or changed, add or change its line here (tests/test_overview.py checks the basics).
Each feature: (name, what it does, where it lives, dashboard path or "")."""
from __future__ import annotations

import re
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person

AS_OF = "December 17, 2026"

INTRO = [
    "Jimmy is Glenside Auto Sales' inventory and process manager. His job is to get every car from purchase to the "
    "Manheim sale faster: from about 26 to 28 days today toward 12.",
    "He does it by keeping track of every car and every recon step, chasing vendors, departments and drivers by text "
    "and email, keeping Kintone up to date, and giving each person one short to-do list, in order, every morning.",
    "People decide. Jimmy reminds, records and ranks.",
]
HOW_IT_RUNS = [
    "Every hour Jimmy reads every open car and its recon steps from Kintone, and the vendor, team and settings lists "
    "from the Jimmy Lists sheet.",
    "He works out what is due, late or off track against each car's Target Run Date (the Friday sale it's aimed at).",
    "He sends only the texts and emails that are needed, inside texting hours.",
    "Replies come back to Jimmy. The AI reads them and updates the car, the step and Kintone.",
    "Everything is logged, copied to reporting tables, and backed up every night.",
]

# (section key, title, one-line intro, [(name, text, where, dashboard path)])
Feature = tuple[str, str, str, str]
SECTIONS: list[tuple[str, str, str, list[Feature]]] = [
    ("everyone", "How everyone uses Jimmy", "Staff and vendors never sign in to anything: everything is a text and a link to tap.", [
        ("Your own to-do page", "Every team member and vendor has a private page at a link that never changes. Bookmark it or "
         "add it to your home screen. No sign-in, no password.", "The link in your welcome email and morning text", "/my"),
        ("One morning text", "Jimmy texts one link to your list each morning, plus a later one only if something new comes up. "
         "Drivers get theirs at 8, 11 and 2. No more than 5 texts a person a day.", "Texts", ""),
        ("Texting is essential", "Texts and replies are how Jimmy keeps car locations, dates and jobs up to date. "
         "Everyone signs a text consent first.", "Texts", ""),
        ("Your list is already in order", "Number one is always next. Teammates' asks come first, then items someone is "
         "waiting on (with who is waiting), then the rest, ranked by what waiting costs Glenside. Each item says why "
         "it's there, and the page opens with Do this next.", "Your to-do page", "/my"),
        ("Tap it and it's gone", "Finished a job? Tap Done. It disappears and the next one moves up. Only the top 10 "
         "show, the rest are behind Show more.", "Your to-do page", "/my"),
        ("Texts link to the car", "A text about one car opens that car on your page. When you're done, it takes you back "
         "to your list.", "Texts", ""),
        ("Just reply in plain words", "The AI reads every text and email reply: done, picked it up, need two more days "
         "for parts, a new phone number. Anything unclear goes to a person instead of being guessed.", "Texts and email", ""),
        ("Stock number = last 6 of the VIN", "Every car is known by the last 6 of its VIN, on pages, texts, invoices and "
         "search.", "Everywhere", ""),
        ("Photos straight from your phone", "Take a photo or pick one from the library. iPhone photos (HEIC) work, and "
         "recon photos are shrunk on the phone so they upload fast on a weak signal. Invoices and paperwork stay sharp "
         "enough to read.", "Any photo box", ""),
        ("Mic button", "Every text box has a mic button, so you can talk instead of type.", "Every text box", ""),
        ("Welcome email", "New people get a welcome email with their page link, a short video and what to do first. "
         "Employees and vendors get different versions. A manager can send it again from People.", "Email", "/people"),
        ("First-time walkthrough", "The first time anyone opens Jimmy, a short tour for their role explains what Jimmy "
         "does for them and how to use it. Open it again any time from Show me around.",
         "To-do pages and the dashboard; Help", "/help"),
        ("Training videos", "Short videos with captions: how Jimmy works for the team, how a car moves through Jimmy, and "
         "how Jimmy works for vendors. No sign-in needed.", "jimmy.glensideauto.com/training", ""),
        ("Help", "Ask how to do something in your own words (\"How do I approve an estimate?\") and get an answer for "
         "your role. Use the Need help box on your list, or text Jimmy the word Help and your question.",
         "Need help box, Help texts, dashboard Help", "/help"),
    ]),
    ("car", "A car from check-in to the auction", "Every car follows the same path, and its last stop is always Manheim Auto Auction.", [
        ("Check-in inspection", "Every newly stocked car waits on the list of whoever has Check In / Final Check at "
         "its location. On a phone at the car: "
         "Body, PDR, Glass, Upholstery, Mechanical, Fluids, Wheels and Detail, each Pass or Fail. Every Fail needs "
         "details; Body, PDR, Glass and Wheels Fails also need a photo. The form opens with what we knew at purchase (light, CR, Carfax, pre-existing "
         "conditions, check-in photos). Checked in at records which of our locations processes the car.", "The car's page", ""),
        ("Each Fail becomes a recon step", "With Jimmy's vendor pick, the notes and the photos, so the vendor sees exactly "
         "what the inspector saw. Parts needed puts a Parts task on the list of whoever has Parts at the car's location. "
         "A major mechanical issue texts the "
         "buyer.", "The car's page", ""),
        ("Arbitration", "Not what we bought? Tick Arbitrate this car and say why. It goes on the Arbitration list and to "
         "the person with the Arbitration role, who gets Submit arbitration at the top of their list, then Follow up "
         "if nothing comes back in 7 days. The list tracks date submitted, amount requested, amount received, date "
         "received and notes.", "Check-in inspection; Office > Purchase ARB", "/arbitration"),
        ("Jimmy ARB Intel", "A buyer arbitrated a car we sold? Jimmy pulls the condition report and Carfax we bought it on, our "
         "inspections and the recon work into a short synopsis, checks the claim against the arbitration policy, and says whether "
         "it looks valid, what to do next and which records are missing.", "Office > Sales ARB; the car's page", "/salearb"),
        ("Titles", "Whether we have the title for every car in stock, running and sold, changed right in the list. Tap when a "
         "title comes in, goes to NextGear or gets to the auction. Jimmy lists cars with no title 7 days after we buy them, and before each "
         "sale the running cars whose title isn't at the auction. Sold cars with no title 16 days after the sale turn red, before the buyer can arbitrate. Owners and the Titles role.",
         "Office > Titles", "/titles"),
        ("Cars that come back", "A buyer returned a car we sold? One form puts the same record back in stock here and in Kintone, with where it is, "
         "its next run date and the repair it needs. It also updates the Sales ARB claim and asks for a new check-in.",
         "The sold car's page; Office > Sales ARB; Office > Inbox", "/salearb"),
        ("Pending and sold cars", "Owners and managers mark a car In stock, Pending, Sold or Voided (our purchase was undone) at the top of its page, and Kintone "
         "changes too. Every pending car, and every sold car still waiting on money or a title, is followed up on once a week "
         "until it's finished.", "The car's page; Office > Pending & sold", "/pendingsold"),
        ("Target Run Date", "A person sets the Friday sale each car is aimed at. The car must be done by 6 PM the night "
         "before. Jimmy plans every step backward from it, and never sets or moves the date himself.", "The car's page", ""),
        ("Off track", "A car is off track if a step runs late, its projected ready date misses the cutoff, or it has no run "
         "date. Its manager gets one text. A car that misses its sale counts as a Friday slip, and Jimmy suggests the "
         "next sale it can make.", "Recon board", ""),
        ("Drag a car to its next step", "On a computer, owners and managers can drag a car's card from one step to another on "
         "the recon board. Before anything is saved, a box says what will happen: mark the earlier work done, do the new "
         "step first, or add a step the car doesn't have. A vendor's job still needs its approved estimate and completed "
         "photos to be marked done.", "Recon board (computer)", ""),
        ("Picking vendors", "For a step with no vendor, Jimmy ranks the best vendors by speed, workload and on-time record. "
         "A person confirms with one tap.", "The car's page", ""),
        ("Drivers move the cars", "Pickups, drop-offs and the Thursday auction run go on the drivers' lists. Vendors who "
         "work on site need no move. A driver's tap at the car moves it (the phone's location goes with the tap). Anyone "
         "on the team can also fix where a car is: Fix car locations on their list, or a text like \"Move stock "
         "B96936 to C&H Quality Car Care\".", "Drivers' lists", ""),
        ("Cars to update", "One list of the cars in stock that are missing something: a confirmed location, a run date, the "
         "check-in or the final check. Each car shows only what it's missing and is fixed right there, one at a time or "
         "several together. The number on top is how many are left.", "Cars > Cars to update", "/tofinish"),
        ("Estimate and before photos first", "When a car reaches a vendor, Jimmy asks for an estimate and a few before "
         "photos. No work until it's approved. No before photos, no approval. Detail, Parts and Transport skip the "
         "estimate.", "Vendor pages and texts", ""),
        ("Who approves", "The car's buyer approves up to $1,000 (or their own limit), Ben above that, with Marc as backup. "
         "Estimates come in rounds at 10, 1 and end of day: reply 12Y 13N, or tap Approve. Nobody answers? A reminder "
         "after 2 working hours, then it moves up the line.", "Approvers' lists and texts; rules in Settings", ""),
        ("Second quotes over $1,000", "Jimmy sends the photos to another vendor, and Ben picks A or B side by side.",
         "Ben's list", ""),
        ("Changes need approval", "Extra work on an approved job needs a new approval before it's done.", "Vendor pages", ""),
        ("Vendor job status", "Vendors tap Car here, Working on it, Waiting on parts (with the date it arrives) or Waiting "
         "on Glenside (keys, title, an answer). Waiting on Glenside texts the step's manager right away, again after 2 "
         "working hours, then goes up the line. The status shows on the recon board and the car page.",
         "Vendor pages; Recon board", ""),
        ("Completed photos close the job", "When a vendor says done, Jimmy asks for completed photos. With the approved "
         "estimate, before photos and completed photos all in, the step is Ready to Pay.", "Vendor pages", ""),
        ("Parts and in-house work", "Whoever has Parts at the car's location gets a list of cars needing parts ordered, "
         "on order or late, and orders without approval. Any other step can go to one of our in-house people "
         "(Detail, Wash, Mechanic, Wheel, Misc) at the car's location instead of a vendor: pick them in the vendor box. It "
         "shows on their list when it's ready to start, due or late.", "Their lists", ""),
        ("Processing location", "The check-in stamps which of our locations (Manheim, Wyandotte Road, Salem) processes the "
         "car, and it stays with the car even at a vendor. Its in-house work goes to that location's people. Managers can "
         "change it on the car page.", "The car's page", ""),
        ("Final inspection and walkaround video", "When recon is done, the car waits for the final check (Check In / Final Check at its location): the same form "
         "plus a walkaround video, recorded or picked on the phone, which keeps sending while the inspector goes on to the next car. Buyers watch it on a public "
         "Glenside page with no sign-in. The link goes on the car page, Kintone and the auction list. A Fail adds a redo "
         "step and marks the car off track.", "The car's page", ""),
        ("Thursday auction list", "A preview at noon and the final list at 5 PM, texted to drivers, managers and owners. "
         "Printable, with where each car is, what's left and its walkaround video. Download every car's video link as "
         "a spreadsheet.", "Office > Auction list", "/auction"),
        ("Register run list", "The list that tells the auction which cars we're running: Run #, run date, year, make, model, VIN, "
         "color, miles, CR date and CR. Download it as an Excel file and email it to the auction by Wednesday.",
         "Office > Register run list", "/auction/register"),
        ("Not at auction yet", "How many cars due for the next sale aren't at Manheim Auto Auction, where each one is, and "
         "whether it needs a ride, is on the way or is still being worked on. Anyone on the team taps It's there.",
         "Office > Not at auction yet", "/auction/missing"),
    ]),
    ("vendors", "Working with vendors", "What Jimmy handles with vendors, so nobody has to chase them by phone.", [
        ("Vendor agreement and insurance", "Vendors sign the agreement on a link, with text consent and their certificate "
         "of insurance on the same page. Jimmy tracks who signed and when insurance expires, and reminds them before it "
         "does.", "Settings > Vendor agreement", "/agreement"),
        ("Vendors see only their own cars", "A vendor's page shows the Glenside cars with them or coming their way, the "
         "most important job on top. Never prices of other jobs, never other vendors' names.", "Vendor pages", ""),
        ("Final invoices", "Vendors send final invoices on the car, by email to jimmy@glensideauto.com, or as a photo text. "
         "Jimmy files each one to its car and, once an owner turns it on, emails it to Bill.com once for payment.",
         "Office > Invoices", "/bills"),
        ("Forwarded bills", "Forward or text any invoice, estimate or statement, with the stock number in the message. The total "
         "becomes a cost on the car, with the vendor picked. If it's handwritten Jimmy asks which vendor. He files every car on "
         "it to that car (never twice), flags anything over the estimate, and puts lines he can't match on the sender's "
         "list.", "Office > Invoices", "/bills"),
        ("Bills with no stock number or VIN", "A bill with a car that has no stock number or VIN written goes to every "
         "Billing person's list as one needs-attention item, and to the top of the Costs page. The first one to sort it "
         "clears it for all.", "Office > Costs", "/costs"),
        ("Paid or not paid", "Jimmy reads whether an invoice is already paid: a PAID stamp, a $0 balance or a card, check or "
         "cash payment. Only unpaid invoices go to Bill.com. Paid ones are added as costs on the car instead. If Jimmy "
         "can't tell, Billing gets a Paid or not? item with two buttons.", "Office > Invoices", "/bills"),
        ("Accrual inventory", "At 11 PM on the last day of each month Jimmy emails every car in stock or pending as a CSV for accounting. Each month's "
         "list is kept.", "Reports > Accrual inventory", "/accrual"),
        ("Vendor scorecard", "Spend, turnaround against target, cars held, a score and advice for each vendor type, plus vendors who aren't using Jimmy.",
         "Reports > Vendor scorecard", "/vendors"),
        ("Team scorecard", "What our own team got done, by person and day: internal details, check-ins, final checks and cars "
         "moved by drivers, plus each person's average response time and who isn't using Jimmy. Owners only.", "Reports > Team scorecard",
         "/team-scorecard"),
    ]),
    ("team", "Team tools", "For managers and staff working the cars every day.", [
        ("Find a car", "Search by stock, VIN, year, make, model, vendor or location, or in plain words: \"blue Chevy truck "
         "from JL Freed last Tuesday\". Nothing matches? The AI suggests the closest cars. Inspectors can start a "
         "check-in or final check right from the result. On your own list, the same box filters your list as you type, and "
         "the count buttons show one kind of work.", "The search box", "/search"),
        ("Run list", "Every car in the next sale, one tap from any page: the Run list button on your list, on car pages and "
         "in the dashboard's top bar. Search it by stock, VIN or words, and tap a stock number to open the car.",
         "The Run list button", "/auction"),
        ("Car page", "Every car has one page: steps, vendors, estimates, photos, dates, location, map, notes, inspections, "
         "purchase info and full history. Kintone links to it. Managers can change the run date, location, step order, "
         "vendor, due dates and notes. Staff see it without prices; vendors never see team notes.", "Linked from Kintone and every list", ""),
        ("Team notes and @asks", "Tag a teammate with a request and a due date. It sits at the top of their list, the "
         "answer posts back on the car, and one text goes out only if it's overdue.", "Car pages; Team > Team asks", "/asks"),
        ("Recon board", "Every off-track car, top priorities right now, cars waiting for check-in or final inspection, "
         "vendors waiting on us and overdue asks. Pending cars are on Pending & sold, not here. Every car card has a mark: a green check on track, an "
         "amber ! at risk (its step is due), a red ! off track, plus days in step and days in stock. Each column says how "
         "many need attention.", "Cars > Recon board", ""),
        ("Map", "A Manheim-area map with a pin for each lot, vendor and auction that has cars there now, with the count. "
         "Tap a pin for its cars. Show all vendors adds the empty ones.", "Cars > Map", "/map"),
        ("Who's covering", "Hand someone's role and tasks to another person for a few days (it switches back on its own) "
         "or for good.", "Team > Covering", "/cover"),
    ]),
    ("owners", "For owners, managers and billing", "The dashboard. Owners, managers and Billing sign in with a code emailed to them, no password.", [
        ("Owner home", "Days from purchase to sale against the 12-day goal, recon by stage, off-track cars, this Friday's "
         "run and slips, holding cost, recon spend per car, estimates waiting, approval speed, vendor highlights and "
         "team items by person.", "Home", "/home"),
        ("TV recon board", "A full-screen board for the TV in the owners' area, at a secret link with no sign-in: headline "
         "numbers, off-track cars, this Friday's auction, vendors waiting on us and top priorities. It refreshes every "
         "minute and never shows VINs, phone numbers or prices; dollar totals only if an owner turns them on.",
         "Settings > TV recon board", "/settings/tv"),
        ("Underwater", "Each car's cost so far (purchase, recon and holding cost) against its MMR at purchase. MMR comes "
         "from Kintone or is typed in, never guessed.", "Office > Underwater", "/underwater"),
        ("Inventory", "Every car in stock or pending in one list. Sort by any column, hide pending cars, add any field from Jimmy or "
         "Kintone, and save it as a named view everyone can open. Click a car to open its page. Prices show only for Owners and Billing.",
         "Cars > Inventory", "/inventory"),
        ("Export CSV and Print", "Every list has both buttons. You get the list as you see it: your columns, sort and filters. The CSV opens in "
         "Excel or Google Sheets, and Print is a clean page with the list's name and the date.", "Above any list", ""),
        ("CR tracker", "Which cars on each run have a good CR, which need one, and which need a new one because it's old, needs "
         "fixing, or the car ran and didn't sell. Tap any number to see those cars.", "Office > CR tracker", "/crs"),
        ("Carfax & CRs", "Every hour Jimmy reads new Carfax and condition report PDFs from Google Drive, matches each to its car "
         "by VIN, and fills in the damage list, grade, light, Carfax notes and last service. Every car missing a "
         "Carfax or condition report is on the list of whoever has the Carfax & CRs role, new cars first, with one text for new "
         "cars, and drops off when the report comes in. It also flags the reports a person should look at.", "Office > Carfax & CRs", "/carreports"),
        ("Where the days go", "Splits each car's days by what it waited on (approval, estimate, parts, driver, vendor, "
         "detail, final check, the sale) to find the bottleneck.", "Reports > Where the days go", "/days"),
        ("Change the run order", "Drag a car or type its new Run # on the run list or the auction sheet. The cars between shift, "
         "Kintone gets the new numbers, and Undo takes it back. Owners and managers.", "Office > Auction list", "/auction"),
        ("Move a car to another sale", "Tap Change date on the run list, pick the sale and say why. The car moves to that run and its "
         "unfinished steps get new due dates. Owners and managers.", "Office > Auction list", "/auction"),
        ("Move the cars that didn't sell", "After a sale, one page lists its cars that still say In stock. Untick any that sold or "
         "shouldn't run again, and move the rest to the next sale in one step, with Undo. Owners and managers.",
         "Office > Auction list", "/auction"),
        ("Auction sheet", "At 8 PM the night before each sale the owners get the auction sheet by email, with a PDF. Same cars as the auction list.",
         "Reports > Auction sheet", "/auction-sheet"),
        ("Auction results", "After each sale, once every car has a result, the cars that sold go out by email with an Excel file: Floor, "
         "Estimated Profit and PAAR, with averages and totals. It goes to the owners.",
         "Reports > Auction results", "/auction-results"),
        ("Profit recommendations", "Each week, up to five things that would make more profit or save time, with the numbers behind them. "
         "Say which ones you're doing and Jimmy checks whether they worked. For the owners.",
         "Reports > Profit recommendations", "/profit"),
        ("Ask Jimmy", "Ask questions about the cars and numbers in plain English and get tables back. Save any answer as a "
         "scheduled report, or ask by text or email starting with Ask.", "Reports > Ask Jimmy", "/ask"),
        ("Report builder", "Describe a report in plain words and get it emailed as a PDF or spreadsheet, once or on a "
         "schedule.", "Reports > Report builder", "/reports/builder"),
        ("People, roles and locations", "Each person has one or more roles (Admin, Owner, Manager, Billing, Check In / Final "
         "Check, Parts, Driver, Internal Detail, Wash, Mechanic, Wheel, Misc, Arbitration, Buyer), most of them for All or "
         "for one or more of our locations. People shows what each role can and can't do, filters by role and location, "
         "and who can use Ask Jimmy. Changes take effect at once. Vendors stay on the Vendors list.", "Settings > People", "/people"),
        ("Locations report", "Our locations side by side, by where each car was checked in: cars in stock, off track, at "
         "risk, days in stock, days to sale, days to check-in, recon dollars per car and cars sold on their first run date. "
         "The recon board can show one location's cars.", "Reports > Locations", "/locations"),
        ("Small recon costs", "Every little cost (credit card receipts, parts runs, small services) goes in Jimmy with its "
         "receipt: one at a time on the car page, or a stack at once on the Costs page. Forwarded receipts wait there with "
         "an Add button. Nothing is erased: a wrong line is voided with a reason. Totals by Kintone cost box and a monthly "
         "credit card CSV. Owners, managers and Billing; vendors never see costs.", "Office > Costs", "/costs"),
        ("Cost review", "The day before each sale Billing checks every car on it: purchase price, costs by type, title status, "
         "and an estimate for anything not billed yet. Jimmy adds it up into the Floor on the auction sheet. Owners and Billing.",
         "Office > Cost review", "/costreview"),
        ("Billing", "The billing office signs in to see every car, its full history, invoices and costs, and adds costs and "
         "notes. Nothing else can be changed from a Billing sign-in.", "The dashboard", ""),
        ("History log", "Every text, email, edit, move, estimate, approval and sign-in, with who and when. Search it in "
         "plain words. It can't be edited or deleted.", "Settings > History log", "/activity"),
    ]),
    ("safety", "Safety, records and settings", "Every setting lives in one place: Settings.", [
        ("All settings in Settings", "People and access, vendors, Kintone and the Jimmy Lists sheet, texting and consent, "
         "estimate approvals, the auction sheet and Ask Jimmy, walkaround video quality, and security. Each card shows "
         "whether it's set up, with a launch checklist for go-live.", "Settings", "/settings"),
        ("Test mode and pilot list", "In test mode every text and email goes to the test phone and email instead, labeled "
         "with who it was for. With test mode off, only people on the pilot list get messages until everyone is "
         "added.", "Settings > Texting & consent", "/pilot"),
        ("Read-only until Go live", "Jimmy can read the real Kintone cars without changing anything or sending anything. "
         "An owner presses Go live when ready.", "Settings > Kintone & Jimmy Lists", "/settings/connections"),
        ("Texting hours", "8 AM to 5 PM Monday to Wednesday, 6 PM Thursday, 3 PM Friday. No weekends. Anything outside "
         "those hours waits.", "Texts", ""),
        ("Signed text consent", "Everyone signs a text consent on a link before Jimmy texts them, and the signed copy is "
         "kept on their profile. STOP, START and HELP always work; anyone who opts out gets email instead.",
         "Settings > Text consent", "/consent"),
        ("Runaway stop", "If one run tries to send too many messages, Jimmy pauses all texting and alerts Marc.", "Texts", ""),
        ("Kintone stays lean", "Only Jimmy writes to Kintone, and only the fields people act on, so we keep Kintone seats to "
         "a minimum. Everything else lives on the car page.", "Kintone", ""),
        ("Jimmy gets better every night", "Each night a Claude run tests Jimmy and looks for ways to make him faster and "
         "more reliable. Small fixes come as changes for an owner to approve; bigger ideas come back as suggestions. It "
         "never sends texts or emails.", "", ""),
        ("Everything kept", "Every message, change and decision is logged with who and when, copied to reporting tables "
         "every hour, and backed up offsite every night. If a run is missed or something breaks, Marc gets a text.",
         "Settings > History log", "/activity"),
    ]),
]

# The vendor version: only what a vendor does with Jimmy. No dollars, no pay pitch, no other vendors.
VENDOR_INTRO = [
    "Jimmy is Glenside Auto Sales' assistant for recon work. He keeps track of every Glenside car with you or coming your "
    "way, tells you what we need next, and passes your answers to the right person at Glenside.",
    "You never sign in to anything: everything is a text and a link to tap.",
]
VENDOR_SECTIONS: list[tuple[str, str, str, list[Feature]]] = [
    ("start", "Getting started", "", [
        ("A short tour", "The first time you open your page, a quick tour shows how it works. Open it again from "
         "Show me around at the bottom of your page.", "Your page", ""),
        ("Your welcome email", "It has the link to your own work page and a short video. The page is private, so please "
         "don't share the link.", "Email", ""),
        ("Sign the vendor agreement", "On one page: read and sign the agreement, agree to texts, and upload your certificate "
         "of insurance. Jimmy keeps a copy for you and reminds you before your insurance expires.", "The link in your welcome email", ""),
        ("Texting is essential", "Jimmy's texts and your replies keep car locations, dates and jobs up to date. Please keep "
         "texts on.", "Texts", ""),
    ]),
    ("page", "Your page", "", [
        ("Every car that's with you or coming your way", "The job we need most is on top. You only ever see Glenside's cars "
         "that are yours.", "Your page", ""),
        ("One link each morning", "Jimmy texts you a link to your list. A text about one car opens that car on your page.",
         "Texts", ""),
        ("Stock number = last 6 of the VIN", "Every car is known by the last 6 of its VIN. Put it on estimates, invoices and "
         "replies.", "Everywhere", ""),
    ]),
    ("job", "A job, step by step", "", [
        ("Car here", "Tap Car's here when it's dropped off, or text \"dropped off\".", "The car on your page", ""),
        ("Send your estimate first", "Tap Send estimate: the total, the work, the estimate itself and a few BEFORE photos. "
         "No work until Glenside approves it, and nothing can be approved without before photos.", "The car on your page", ""),
        ("Working on it", "Once it's approved, tap Working on it.", "The car on your page", ""),
        ("Waiting on something", "Waiting on parts? Say which part and the date it arrives. Waiting on Glenside (keys, title, "
         "an answer)? Say what for, and Jimmy tells the right person right away.", "The car on your page", ""),
        ("Found more work", "Send an extra-work estimate. Any change to the job needs a new approval before the extra work.",
         "The car on your page", ""),
        ("New date or a problem", "Tap New date with the reason, or Report a problem, and the Glenside manager is told.",
         "The car on your page", ""),
        ("Done", "Add your completed photos and tap Done.", "The car on your page", ""),
        ("Send your final invoice", "Tap Send final invoice on the car, email it to jimmy@glensideauto.com, or text a photo "
         "of it to Jimmy. Put the stock number on it.", "The car on your page", ""),
    ]),
    ("texts", "Texts and photos", "", [
        ("Just reply in plain words", "Reply with the stock number: yes, done, picked up, or a new date and the reason. "
         "Anything unclear goes to a person at Glenside.", "Texts", ""),
        ("Photos straight from your phone", "Take a photo or pick one from your library. iPhone photos work, and they're "
         "shrunk on the phone so they upload fast.", "Any photo box", ""),
        ("Texting hours", "Jimmy only texts during business hours on weekdays.", "Texts", ""),
        ("STOP and START", "Reply STOP to stop texts and START to turn them back on.", "Texts", ""),
    ]),
]

NEVER = "Jimmy never approves a bill, prices or sells a car, stops a purchase, or picks a vendor on his own."

CSS = """.ov{max-width:900px;margin:0 auto}.ov .lead p{font-size:16px;line-height:1.55;margin:0 0 10px}
.ov .chips{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.ov .chips a{background:#fff;border:1px solid #cfd3da;
border-radius:16px;padding:6px 12px;font-size:14px;color:#1f2328;text-decoration:none}
.ov .find{font-size:16px;padding:10px 12px;border:1px solid #cfd3da;border-radius:8px;width:100%;box-sizing:border-box}
.ov section{background:#fff;border-radius:12px;padding:6px 16px 10px;margin:14px 0;box-shadow:0 1px 2px rgba(0,0,0,.06)}
.ov h2{font-size:19px;margin:12px 0 2px;border-left:4px solid #c62828;padding-left:10px}.ov .si{color:#5b616b;
margin:2px 0 8px;font-size:14px}.ov dl{margin:0}.ov .f{padding:10px 0;border-top:1px solid #eef0f3}
.ov dt{font-weight:700;font-size:15px}.ov dd{margin:3px 0 0;font-size:15px;line-height:1.5;color:#33373d}
.ov .w{display:block;font-size:12px;color:#6b717b;margin-top:3px}.ov .w a{color:#c62828}
.ov .how{margin:6px 0 4px;padding-left:20px;line-height:1.5}.ov .never{background:#fff8e1;border-radius:10px;
padding:10px 14px;font-size:15px}.ov .videos{background:#33373d;color:#fff;border-radius:12px;padding:12px 14px;margin:0 0 14px}
.ov .videos{display:flex;flex-wrap:wrap;align-items:center;gap:10px 14px}.ov .videos span{font-size:14px;color:#dfe2e6}
.ov .vb{background:#c62828;color:#fff!important;text-decoration:none;border-radius:8px;padding:10px 14px;font-weight:600;
font-size:15px;min-height:44px;box-sizing:border-box;display:inline-flex;align-items:center;gap:4px}.ov .vb span{opacity:.8;
font-weight:400}.ov .asof{color:#6b717b;font-size:12px}.ov .none{display:none;color:#6b717b}"""

FIND_JS = """<script>(function(){var b=document.getElementById('ovfind');if(!b)return;b.addEventListener('input',function(){
var q=b.value.toLowerCase().trim(),n=0;document.querySelectorAll('.ov .f').forEach(function(f){var s=!q||f.textContent.toLowerCase().indexOf(q)>=0;
f.style.display=s?'':'none';if(s)n++});document.querySelectorAll('.ov section').forEach(function(s){
s.style.display=s.querySelector('.f:not([style*="none"])')?'':'none'});document.getElementById('ovnone').style.display=n?'none':'block'})})();</script>"""


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def count() -> int:
    return sum(len(items) for _, _, _, items in SECTIONS)


def _features(items: list[Feature], dash: bool) -> str:
    out = []
    for name, text, where, path in items:
        w = escape(where)
        if dash and path:
            w = f"<a href='/dashboard{escape(path)}'>{w}</a>"
        out.append(f"<div class=f id='{_slug(name)}'><dt>{escape(name)}</dt><dd>{escape(text)}"
                   f"<span class=w>Where: {w}</span></dd></div>")
    return "<dl>" + "".join(out) + "</dl>"


def videos_bar(kind: str, dash: bool = False) -> str:
    """The training videos page, as a link at the very top (Marc, Dec 16: "the videos ... should be a link at the top",
    "the training page is what it should open to"). Vendors get their own video page, never the team's."""
    from . import training
    href = training.path("vendors") if kind == "vendors" else "/training"
    what = (f"{training.VIDEOS['vendors']['title']} ({training.VIDEOS['vendors']['length']})" if kind == "vendors"
            else "How Jimmy works, how a car moves through Jimmy, the billing office" + (", and for vendors" if dash else ""))
    return (f"<div class=videos id=videos><a class=vb href='{href}' target=_blank rel=noopener>&#9654; Watch the "
            f"training videos</a><span>{escape(what)}. Short, with captions.</span></div>")


def body(kind: str = "team", dash: bool = False) -> str:
    """The page body. kind: team (everyone at Glenside) or vendors. dash: links into the dashboard."""
    from . import roadmap
    vendors = kind == "vendors"
    sections = VENDOR_SECTIONS if vendors else SECTIONS
    lead = "".join(f"<p>{escape(p)}</p>" for p in (VENDOR_INTRO if vendors else INTRO))
    chips = "".join(f"<a href='#{k}'>{escape(t)}</a>" for k, t, _, _ in sections)
    if not vendors:
        chips = "<a href='#how'>How it runs</a>" + chips + "<a href='#coming'>Coming next</a>"
    h = [f"<style>{CSS}</style><div class=ov>{videos_bar(kind, dash)}<div class=lead>{lead}</div>"]
    if not vendors:
        h.append("<section id=how><h2>How Jimmy runs</h2><ol class=how>"
                 + "".join(f"<li>{escape(s)}</li>" for s in HOW_IT_RUNS) + f"</ol><p class=never>{escape(NEVER)}</p></section>")
    h.append(f"<div class=chips>{chips}</div><input id=ovfind class=find type=search "
             f"placeholder='Search, e.g. {'estimate, photos, invoice' if vendors else 'estimate, photos, arbitration'}' aria-label='Search features'>"
             f"<p id=ovnone class=none>Nothing matches. Try another word.</p>")
    for k, title, intro, items in sections:
        h.append(f"<section id={k}><h2>{escape(title)}</h2>" + (f"<p class=si>{escape(intro)}</p>" if intro else "")
                 + _features(items, dash) + "</section>")
    if not vendors:
        h.append("<section id=coming><h2>Coming next</h2><p class=si>Planned, not built yet.</p><dl>"
                 + "".join(f"<div class=f><dt>{escape(t)}</dt>" + (f"<dd>{escape(d)}</dd>" if d else "") + "</div>"
                           for t, d in roadmap.coming()) + "</dl></section>")
    vid = "/training/vendors" if vendors else "/training"
    ask = ("Questions? Ask your Glenside contact." if vendors else
           "Questions? Use the Need help box on your list, or text Jimmy the word Help and your question.")
    h.append(f"<p>Prefer to watch? <a href='{vid}' target=_blank rel=noopener>Training videos</a>. {escape(ask)}</p>"
             f"<p class=asof>As of {AS_OF}.</p></div>" + FIND_JS)
    return "".join(h)


def path_for(p: "Person") -> str:
    return "/about/vendors" if getattr(p, "kind", "") == "vendor" else "/about"


def link_line(p: "Person") -> str:
    """One line for a to-do page, under the training video card."""
    return (f"<p style='text-align:center;font-size:14px'><a href='{path_for(p)}' target=_blank rel=noopener>"
            f"What Jimmy does: every feature in plain words</a></p>")


PUBLIC_CSS = """body{margin:0;background:#f3f4f6;color:#1f2328;font-family:-apple-system,system-ui,Segoe UI,Roboto,sans-serif}
header{display:flex;align-items:center;gap:12px;padding:14px 18px;background:#33373d;color:#fff;border-bottom:3px solid #c62828}
header img{width:42px;height:42px;border-radius:50%;border:2px solid #fff}header b{font-size:19px}
header span{display:block;font-size:13px;color:#cfd3da}main{padding:14px}a{color:#c62828}
footer{text-align:center;color:#6b717b;font-size:13px;padding:20px 0 30px}"""


def public_page(kind: str) -> str:
    title = "What Jimmy does for vendors" if kind == "vendors" else "What Jimmy does"
    sub = "Glenside Auto Sales · for vendors" if kind == "vendors" else "Glenside Auto Sales · every feature in plain words"
    return ("<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,"
            f"initial-scale=1'><title>{escape(title)} · Jimmy</title><meta property='og:title' content='{escape(title)}'>"
            f"<style>{PUBLIC_CSS}</style></head><body><header><img src='/jimmy.jpg' alt=''>"
            f"<div><b>{escape(title)}</b><span>{escape(sub)}</span></div></header><main>{body(kind)}</main>"
            "<footer>Glenside Auto Sales · Since 1949!</footer></body></html>")


def register(app: Any, j: "Jimmy") -> None:
    """Public pages: /about (the Glenside team) and /about/vendors."""
    from fastapi.responses import HTMLResponse

    @app.get("/about", response_class=HTMLResponse, include_in_schema=False)
    def about() -> str:
        j.db.log("overview_opened", version="team")
        return public_page("team")

    @app.get("/about/vendors", response_class=HTMLResponse, include_in_schema=False)
    def about_vendors() -> str:
        j.db.log("overview_opened", version="vendors")
        return public_page("vendors")


def register_dashboard(app: Any, j: "Jimmy", need: Any) -> None:
    """/dashboard/about: Help > What Jimmy does, with links to each page."""
    from fastapi.responses import HTMLResponse

    from .dashboard import adapt, page

    @app.get("/dashboard/about", response_class=HTMLResponse)
    def dash_about(req: Request) -> str:
        _, u = need(req)
        note = ("<p class=card style='font-size:14px'>Staff and vendors can read this without signing in: "
                "<a href='/about' target=_blank rel=noopener>team version</a> · "
                "<a href='/about/vendors' target=_blank rel=noopener>vendor version</a> (no dollars, only their part).</p>")
        return adapt(j, page("What Jimmy does", "Glenside Auto Sales · every feature in plain words",
                             note + body("team", dash=True)), u, "/about")
