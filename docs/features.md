# Jimmy: Features and Roadmap

*As of December 17, 2026*

Jimmy is Glenside Auto Sales' inventory and process manager. He chases vendors, departments and drivers by text and email, keeps Kintone up to date, and gives everyone a simple daily to-do page. He never approves a bill, prices or sells a car, stops a purchase or picks a vendor on his own.

---

## Part 1: What's built

### Safety first
- **Test mode is on until we say go.** Every text and email goes only to Marc, labeled with who it was meant for. Marc can reply as that person to try it out.
- **Pilot list.** When test mode is off, Jimmy only texts the people on an approved list.
- **Set both in Jimmy (Dec 16).** Owners, admins and managers turn test mode on or off, set the test email and phone, and tick the pilot people on Settings > Texting & consent (or the Test mode & pilot page). No Render change needed; what's set in Jimmy wins over Render.
- **Runaway stop.** If one run tries to send too many messages, Jimmy pauses all texting and alerts Marc. Marc texts RESUME to restart.
- **Texting hours.** 8 AM to 5 PM Mon to Wed, 6 PM Thu, 3 PM Fri. No weekends. Anything outside those hours waits.
- **STOP, START and HELP** work as the law requires. Anyone who opts out of texts gets email instead.

### Every hour, Jimmy checks every car
- Reads each car and its recon steps from Kintone.
- Fills in the fields people use (current location, next stop, estimated ready date, total recon cost and so on).
- Sends only what's needed: check-ins before a due date, a nudge, a call to the manager on the due date, firmer reminders when late, and Ben when a car is 5 days late.
- **One text per vendor per run.** If a vendor has three cars to talk about, they get one message, not three.

### Estimate first, then work
- When a car reaches a vendor, Jimmy asks for an **estimate and before photos**. No work starts until it's approved.
- Detail, Parts and Transport skip the estimate.
- Any change or extra work on an approved estimate needs approval before it's done.

### Check-in and final inspections (Dec 11)
- **Newly stocked cars wait for a check-in inspection.** They show as "Waiting for check-in inspection" on the recon board and dashboard, and on the list of whoever has the **Check-in Inspector** role (Team tab, or ticked on the People page).
- **The inspection is on the car's Jimmy page**, made for a phone on the lot: Body Damage, PDR, Glass, Upholstery, Mechanical, Fluids, Wheels and Detail, each Pass or Fail, with details (type or use the mic) and photos (camera or library), plus Parts Y/N and Inventory Review Notes. Every Fail needs details; Body Damage, PDR, Glass and Wheels Fails also need a photo unless the car isn't there (other photos optional). Parts = Yes opens a "Which parts?" box that goes on the Parts task.
- **Each Fail becomes a recon step.** Next to it is a vendor box with Jimmy's pick for that work; the inspector can pick any active vendor or one of our own people. Every Fail at check-in needs who does it and a due date before the check-in can be saved, unless the car may go back (arbitration or a major mechanical issue). On save the steps are added in Kintone with the details and photos and planned back from the Target Run Date. Parts = Yes puts a Parts task on Joey's list. A major mechanical Fail texts the buyer so they can decide whether to return the car.
- **Final inspection** when recon is done, before the Manheim run: same form plus the **walkaround video** (required, see Walkaround videos below). Any Fail adds a redo step (the vendor who did the work is filled in) and marks the car off track until a new final check passes. Cars waiting show for the **Final Inspector**.
- Both kinds are ranked by Automatic Prioritization like every other task.

### Walkaround videos (Dec 16)
Replaces filming, uploading to YouTube and pasting the link into Kintone.
- **Recorded in Jimmy.** On the final inspection the inspector taps **Record or pick walkaround video**. The phone sends it straight to Cloudflare Stream, in pieces, and picks up where it left off if the signal drops.
- **Public buyer page:** every car has one link, `jimmy.glensideauto.com/v/<stock>`, with the Glenside header, the car and the player. No sign-in, any phone or computer, so buyers can watch while they bid. A redo replaces the video and keeps the same link.
- **Named** "Glenside Auto Sales - VIN - Year - Make - Model" in Cloudflare, on the buyer page and in the export.
- **The link goes everywhere:** car page, Kintone's **Final Check Video** field (`final_check_video`, on by default; the field code can be changed or turned off in Settings > Walkaround videos) and the Thursday auction list. **Download walkaround video links (CSV)** on the auction list exports stock, VIN, car, video name and link for every car in that sale.
- **Quality setting:** Settings > Walkaround videos, **720p** to start (good quality, smaller uploads) or 1080p, plus how many days videos are kept (365 to start). The form tells the inspector which camera setting to use.
- **Before Cloudflare is set up**, a pasted YouTube link still works, and the car gets the same `/v/<stock>` link.
- About $10 a month at first, about $50 a month once a year of videos is stored (~80 a week).

### Photos from any phone (Dec 16)
- **iPhone photos (HEIC) are accepted everywhere:** to-do pages, inspections, texts and emails.
- **Photos are shrunk on the phone before they're sent**, so they upload fast on a weak signal: car photos to about 640 x 480, photos of paper (estimates, invoices, insurance) to 1600 px so they stay readable.

### Vendor job statuses (Dec 16)
- **Vendors tap, or text, where each job stands:** **Car here**, **Working on it**, **Waiting on parts** (which part and when it arrives) or **Waiting on Glenside** (keys, title, an answer). Done, New date, Send final invoice, Found more work (an extra-work estimate) and Report a problem are on the same card.
- **Working on it is refused until the estimate is approved.** No work before approval.
- **Waiting on Glenside** texts the step's manager right away, again after 2 working hours, then the owner after 4. Those cars show in **Vendors waiting on us** on the recon board.
- **Waiting on parts** with a date after the due date asks the vendor for a new date; when the part's date passes, the card asks "still waiting?"
- Jimmy fills in the rest himself: Scheduled, Needs estimate, Needs before photos, Waiting on approval, Finished, Ready for pickup, Done.
- Every car card on the recon board shows a coloured status tag with how long; the car page shows the status history and time in each status. Optional Kintone field: `job_status`.

### Learning Jimmy (Dec 16)
- **First-time tour.** The first time someone opens their to-do page or the dashboard, a short tour for their role opens over the page (6 cards). It pops up only once per person; **Show me around** opens it again any time.
- **What Jimmy does:** every feature in plain words. On the dashboard under Help, and public pages for the team (`/about`) and vendors (`/about/vendors`, no dollars or other vendors). Linked from every to-do page, Help, the training page and the welcome email.
- **Training videos** at jimmy.glensideauto.com/training (team, car process, vendors), linked at the top of every to-do page and What Jimmy does.

### Recon board at a glance (Dec 16)
- **Every car card says how it's doing:** green check on track, amber ! at risk (its step is due today, tomorrow or past due), red ! off track (behind its Target Run Date). Cars with no run date keep their yellow "No run date" tag instead.
- **Days in step and days in stock** on every card; days in stock turns amber at 12 (the goal) and red at 20.
- **Each column says how many need attention**, with a green/amber/red bar.
- **Drag a car to its next step (Dec 22):** on a computer, owners and managers drag a card to another column. A box says what will happen and nothing is saved until **Move the car**: mark the earlier steps done, do the new step first, or add a step the car doesn't have. A vendor's step can't be marked done without an approved estimate and completed photos, and the check-in and final check still use their forms. Phones keep swiping between the columns.
- **TV recon board:** a full-screen board for the TV in the owners' area at a secret link, no sign-in, refreshing every minute: headline numbers, Off track, this Friday's auction, Vendors waiting on us and Top priorities. Never VINs, phones, prices or MMRs; dollar totals only if an owner turns them on. Owners turn it on, copy it, make a new link or turn it off in Settings > TV recon board.

### Jimmy improves himself every night (Dec 16)
- At 12:47 AM a Claude run checks Jimmy (both test suites) and looks for ways to make him faster and more reliable. At most one small, tested change a night, as a PR for Marc to merge; bigger ideas come back as suggestions. It never sends texts or emails and never touches Render, Twilio, Kintone or the sheet.

### Arbitration (Dec 15)
For cars that aren't what we thought we were buying.
- **Check-in inspection: "Arbitrate this car."** Ticking it makes **Why** required. On save the car goes on the Arbitration list, and the person assigned gets one text plus a **Submit arbitration** item at the top of their list until a date submitted is entered, then **Follow up arbitration** if nothing is received 7 days after submitting.
- **Arbitration duty (who it's assigned to):** tick **Arbitration** for a person on Settings > People (or give them a Team tab role of Arbitration). New flags go to that person; with nobody ticked, to whoever bought the car, else Ben. Each car's **Assigned to** can be changed on the list.
- **Arbitration list** (dashboard, Office > Arbitration, owners and managers): each car with its reason, status (To submit, Submitted, Received, Denied, Withdrawn), **date submitted, amount requested, amount received, date received** and dated **notes**. A date submitted moves it to Submitted; a date or amount received moves it to Received. Totals on top: open, to submit, requested and received. Missed it at check-in? Flag a car by stock or VIN on the same page. Cars whose Kintone **Purchase ARB requested** field says yes show there with an "Add to the list" button.
- **Car page:** an Arbitration card with all of the above (team only, never vendors), and every change in the car's History. Owners, managers and whoever has the Arbitration duty can also **Flag this car for arbitration** right on the car page.
- **Photos and video (Dec 17):** the check-in box, the car page (**Add photos, video or a note**, anyone on the team) and the list (flag and each car's Save) take any number of photos (iPhone HEIC fine) and a video. Photos are kept at **2048 px** (recon photos are 640 px) because they go to the auction. Videos go from the phone straight to Cloudflare Stream like walkaround videos, never appear on the public /v/ page and are never auto-deleted; unsaved uploads are cleaned up after 2 days. The car page and list show the photos and a player, with **Download all photos (.zip)** and **Video link for the auction**. Photos are in the photos table (phase `arb`), videos in `arbitration_videos`; logged as arb_evidence.
- Kept in Jimmy's database (`arbitrations` table) and logged (arb_flagged, arb_updated, arb_note); works in read-only mode. Nothing is written to Kintone.

### Approval by text (or one tap)
- Small estimates can go to a set person (e.g. Joey up to $1,000); above that the car's **buyer** approves up to **$1,000** or their own limit. Owners adjust this, per buyer too, in Settings > Estimate approvals (the step's manager if the car has no buyer on the Team tab). Above that, it goes to Ben, with Marc as backup.
- **No before photos, no approval.** An estimate without the vendor's before photos waits until they come in; nobody can approve it before then.
- Ben also gets it if the estimate is more than 10% over the vendor's normal price, the car's total recon passes $2,500, or the vendor is flagged.
- People reply with short codes like **Y12** (yes), **N12** (no), **CALL12** or **Q12** (get a second quote), or approve on their page.
- If nobody answers, Jimmy nudges after 2 business hours, then moves it up the line.
- Only replies from the approver's own phone count.

### Second quotes over $1,000
- Jimmy sends the photos to another vendor who does that kind of work.
- After 1 business day, Ben gets both quotes side by side and picks one.
- If Ben picks the other vendor, the first is told not to start and a driver move is set up.

### Photos close the job, and the pay clock
- When a vendor says "done," Jimmy asks for **completed photos**.
- When the approved estimate, before photos and completed photos are all in, Jimmy stamps the step **Ready to Pay** and sets **Pay By** 15 days later (NET15).
- Jimmy no longer chases vendors for invoices.

### Jimmy reads replies and photos
- Claude (the AI) reads every text and email reply and understands things like "done," "need two more days because of parts," "picked it up," or a new contact number.
- Anything unclear goes to a person instead of being guessed.
- Photos and files are sorted (estimate, invoice or car photo), matched to the right car, and saved safely. The step in Kintone shows the photo counts and a private link.

### Few texts, one to-do page each
- Every team member and vendor has a **personal to-do page** at a permanent link they can bookmark.
- Items include estimates to approve (with photos), parts to order, detail jobs due, driver moves, and photos to upload. **Tap an item and it disappears.**
- **One morning text** with the link, plus a later one only if something new comes up. Drivers get 8, 11 and 2.
- **Approval rounds** at 10 AM, 1 PM and end of day: one text listing every estimate waiting. Reply "12Y 13N" or tap on the page.
- **One-off texts only when something is off track,** like a late vendor, work started without approval, or a car missing at auction.
- **No more than 5 texts a person a day.** Each person's times and limits can be changed in the Jimmy Lists sheet.
- Nobody needs a Kintone login. Only Jimmy writes to Kintone, so we keep seats to a minimum.

### Roles and locations (Dec 17)
- **Each person has role tags** on Settings > People: Admin, Owner, Manager, Billing, Check In / Final Check, Parts, Driver, Internal Detail, Internal Wash, Internal Mechanic, Internal Wheel, Internal Misc, Arbitration and Buyer. A person can have several. There is no "Staff" role.
- **Most roles work by location:** All, or one or more of our locations (Manheim, Wyandotte Road, Salem). Example: Joey is Parts at Manheim, Danny at Wyandotte Road, Kevin at Salem.
- **People shows a Can / Can't table** for every role, and filter chips by role and by location. Owners change everyone except Owners and Admins; only an Admin changes those.
- **Billing** signs in to the dashboard, sees every car with its full history, invoices and costs, and adds costs and notes. Nothing else.
- **Processing location:** the check-in inspection's required "Checked in at" box stamps the location that processes the car, for good. Managers can change it on the car page.
- **Work goes to the right location:** Parts and in-house steps go to the person with that role at the car's processing location, then to whoever has it for All. Inspectors see only their locations' cars.
- **Reports > Locations** compares our locations side by side (days in stock, days to sale, days to check-in, recon dollars per car, sold on first run date). The recon board can show one location's cars.
- Full details: the Roles, locations and who does what guide.

### Departments and drivers
- **Parts:** a morning list of cars needing parts ordered, on order, or late, for the cars at your location. Parts orders without approval.
- **In-house Detail, Wash, Mechanic, Wheel and Misc:** detail steps go to Internal Detail at the car's location. Any other step can be given to an in-house person instead of a vendor: pick **In-house: name** in the vendor box on the car page or the check-in. It shows on their list when ready to start, due or late.
- **Drivers:** pickup when a car is done at an off-site vendor, drop-off at the next one, and Thursday's auction run. Vendors who work on-site need no move. A car comes back to the lot it was checked in at (Salem cars to the Salem lot), else the main lot.
- **Vendors picked at an inspection get the job when it's saved:** they're told, it's on their list, and the driver move is set up. If the car may go back (arbitration or a major mechanical issue), nobody is told until the step's manager taps **Send to [vendor]** on their list.

### Small recon costs (Dec 17)
- **Every little cost goes in Jimmy** from Fri Dec 18: credit card receipts, parts runs, small services. Type, paid by (credit card, vendor bill, cash or check), paid to, amount, date, what it was for and the receipt.
- **Where:** the car page's Costs card, the Costs page (Office > Costs, or the Costs link on your list) for a stack of receipts, or forwarded receipts waiting on the Costs page.
- **Who:** Owners, Admins, Managers and Billing. Vendors never see costs.
- Nothing is erased: a wrong line is voided with who, when and why. Possible duplicates are marked. Totals show per Kintone Vehicle Costing box, and a monthly CSV matches the credit card statement.

### Target Run Date and off-track cars
- A person enters each car's **Target Run Date** (the Friday sale it's aimed at) at check-in.
- The car must be done by **6 PM the night before**. Jimmy plans every step backward from that.
- A car is flagged **off track** if a step runs late, the projected ready date misses the cutoff, or no run date was entered. Its manager gets one text. A car whose work is done isn't off track on sale day. If its sale is over and it isn't marked sold, it joins the one "Enter Target Run Dates" item.
- Jimmy never sets or moves the date himself. If a car misses its sale, he counts a "Friday Slip" and suggests the next sale it can make.
- **Recon board:** one page listing every off-track car.

### Car locations and the map
- When a driver or vendor taps Picked up, Delivered or Done, their phone shares its GPS location with the tap.
- **Only a driver's tap can move a car,** and only if they're actually at the pickup or drop-off spot. A manager updating a car from the office never moves it.
- **Inventory map** of the Manheim area: each lot, vendor and the auction shows as a pin with its car count while cars are there, and drops off when it's empty. Show all vendors adds the vendors with no cars. Tap a pin to see its cars. Filter by off track, status and so on.

### Each car's Jimmy page
- Every car has its own page with its steps, vendors, photos, dates, location and full history. Kintone links to it.
- We keep Kintone lean. Only the fields people act on go there. Everything else lives on the car page.
- **Managers can** move steps earlier or later and change a step's vendor. The old vendor is told to stop, the new one is told the car is theirs, and a driver move is set up if needed.
- **Vendor suggestions:** for a step with no vendor, Jimmy ranks the best vendors (speed, workload, on-time record) and the manager confirms with one tap.
- **Mic button** on every text box for speech-to-text.

### Jimmy Lists (Google Sheet)
- Vendors, Team, Price Book, Locations, Step Templates, Settings and Goals live in one Google Sheet instead of extra Kintone apps.
- Jimmy checks every change. Bad rows are skipped and Marc gets a text about them.
- Jimmy writes back contact fixes and keeps a **Vendor Stats** tab up to date.

### Everything logged and backed up
- **Every** message, field change, date change, location change, move and decision is saved with who did it and when. The log can't be edited or deleted.
- **Nightly backup** of everything to Backblaze, a separate offsite copy.
- **Reporting tables** updated every hour, so we can answer questions later without digging through Kintone.
- If Jimmy misses a run or something fails, Marc gets a text.

### Also built
- **"Since 1949!" footer** on every page.
- **Last stop is always Manheim Auto Auction.** Each car page shows its auction drive date.
- **Thursday auction list:** a printable page, plus texts with the link to drivers, managers and owners at noon (preview) and 5 PM (final).
- **Find a car search** on the recon board and team pages. Search by stock number, last 6 of the VIN, year, make, model, vendor or location.
  - **Managers and owners** can edit the Target Run Date, where the car is, and each step's due date and notes. Every edit is logged with their name.
  - **Other staff** see any car, assigned to them or not (where it is and what step it's on, no prices), and tap where it is now if Jimmy has it wrong (Dec 22).
  - **Vendors** don't get search and see only their own cars.
  - **Inspectors** (and managers and owners) can start a check-in or final check right from a result.
- **Short lists (Dec 22).** More than 3 of the same kind of work (check-ins, final checks, moves to one place, cars to schedule, updates) show as one card with the count; Show all opens every car with its own buttons, and typing in the Find box opens it for you. Updates have a "Got it, clear all" button. News clears itself after 3 days (History keeps it); vendor problems and vendors waiting on us stay until someone taps Got it. The morning text counts each pile as one item.
- **Find on your own list.** The box at the top of My list filters the list as you type: stock, any part of the VIN, make, color, truck or SUV, location. The count buttons (Check-in inspection: 14) show one kind of work. It all happens on the phone, so it adds nothing to the page's load. Vendors get the same box over their own jobs only.
- **Run list, one tap away.** The auction list for the next sale opens from a Run list button that stays at the top of My list, car pages, every page opened from a list, and the dashboard's top bar. It has its own search, and each stock number opens the car. Team only.
- **Automatic Prioritization.** Every person's page is sorted by what it costs Glenside if each item waits ($27 a day per car; a missed Friday sale is a week, about $189). Each item shows a short "why" and the page opens with "Do this next." People and roles page lets managers set each role's watch-fors.
- **Plain-English search.** "Blue Chevy truck I bought at JL Freed last Tuesday" works; if nothing matches, AI suggests the closest cars.
- **Team notes and @asks on car pages.** Tag a teammate with a request and a due date; it sits at #1 on their page with its dollar score, the answer posts back on the car, and one text goes out only if it's overdue.
- **Who's covering.** Hand someone's role and tasks to another person for a few days (vacation, sick day) or for good.
- **Vendor scorecard.** Spend, turnaround vs target, cars held, holding cost, a score and advice for each vendor type. **Not using Jimmy (Dec 22):** at the top, vendors with work waiting who haven't opened a page, tapped, texted or emailed in 2 working days (never, not lately, or can't be reached and why). Vendors never see it.
- **Team scorecard (Dec 22).** Internal details, check-ins, final checks and cars moved by drivers, per person by day and week, and each person's average response time in working hours. The same Not using Jimmy list for our own people. Owners only.

---

## Part 2: What we're working on next

### In progress now
1. **V2: Money and title (target Jan 15).** A mockup is ready. It tracks each car's title, sends it to NextGear if the car is floored, collects payment once it's sold, and confirms NextGear is paid off. Marc's answers so far: the Title Clerk follows up on titles and gets them to the sale or NextGear; a weekly NextGear audit (Grok bot) catches cars not paid off from the sale; cash cars get no default payment due date.
   - **New for V2: paying for cash cars.** If a car was bought with cash (not floored) and wasn't paid for at purchase, Jimmy tracks when the payment is due and gives the payment task to a person. It shows on that person's to-do page, and Jimmy flags it if the due date gets close or is missed.

### Setup to go live
2. **Jimmy Lists sheet:** fill in the remaining mobiles, emails and other blanks, then connect it.
3. **Walkaround videos:** Cloudflare Stream is set up in Render (Dec 16); record a test video on a final inspection.
4. **Kintone fields:** add Jimmy's fields to the Inventory app.
5. **Twilio:** point incoming texts at Jimmy, and collect signed consent forms from pilot vendors and staff.
6. **Pilot:** tick the pilot people in Settings, press Go live, then turn test mode off.

### Later builds
7. **Bill.com matching.** Jimmy reads vendor bills in Bill.com, matches each one to the car and approved estimate, flags anything over the estimate, missing photos or duplicates, and marks bills clear to pay. People still approve and pay in Bill.com.
8. **Estimated costs until the invoice arrives (Marc, Dec 16, planned).** The office adds estimate lines to a car's cost (what for, vendor, amount) for work not yet invoiced. Car cost = purchase price + invoices + open estimates, with the estimated part shown separately. When the real invoice is filed, Jimmy swaps it in and shows the difference; estimates with no invoice after a set number of days go on the office's list.
9. **Pre-approval at price-book rates** (needs owner sign-off).
10. **Goals and the Monday partner scorecard.**
11. **V2: purchase and sale verification** (target Jan 15).

### Timeline
- **Now to Dec 18:** finish the build with all texts going only to Marc.
- **Week of Dec 21:** pilot with a few vendors and staff.
- **Jan 4:** all vendors.
- **Jan 15:** V2.
