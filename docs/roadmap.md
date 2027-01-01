# Jimmy roadmap

**This file is the one place the roadmap lives.** Settings > Roadmap (`/dashboard/settings/roadmap`, Owners only) is drawn from
it, and so is "Coming next" on What Jimmy does (`/about`). Change it here and both pages change a few minutes after the
pull request is merged, with no release of Jimmy (`.github/workflows/roadmap.yml`). Don't keep a second list anywhere else.

How to keep it current (`tests/test_roadmap.py` checks the layout):

- **New idea from Marc:** add a `## ` section in the order it should show, with Status `Planned`.
- **Work ships:** in the same pull request, set Status to `Partly built` or `Built`, list what's live under `### Built so far`,
  and add `See it` with the page. Take out steps and questions that no longer apply.
- **Marc answers a question:** take it out of `### Still to decide` and put the answer in the steps.
- Change the `Updated` date every time.
- Lines under each title: `Status`, `When`, `Asked by`, `In short`, `Who uses it`, and optionally `See it` (page name, then
  the dashboard path) and `Public line`. `### How it works`, `### Built so far` and `### Still to decide` show on the page.
  `### Notes for the build` doesn't.
- `Public line` is shown to staff on `/about`, which needs no sign-in. Leave it out for anything only Owners should know about.

Updated: January 1, 2027

## Replace Kintone with Jimmy

- Status: Partly built
- When: Switch planned for the week of January 11, 2027. Until then cars stay in Kintone, including the January 8 sale. Cancel Kintone once Settings > Move off Kintone says everything is out.
- Asked by: Marc, Dec 30
- In short: Cars are entered and changed in Jimmy, Jimmy keeps the car records himself, and the Kintone account goes away.
- Who uses it: Owners, managers and billing add cars. Owners and managers change them. Owners make the switch.
- See it: Settings home, Move off Kintone = /settings; Cars > Add a car = /inventory/add
- Public line: New cars are typed straight into Jimmy instead of Kintone.

### How it works

1. An owner presses Start copying. Jimmy copies every car out of Kintone, sold ones too, with the attached files and comments, and keeps the copy current.
2. Jimmy compares every car in stock and pending with Kintone, field by field, and lists anything that differs.
3. When everything matches, everyone stops typing in Kintone and an owner presses Switch to Jimmy. Jimmy checks once more first.
4. Every page keeps working as before: car pages, history, run list, sales, titles and reports.
5. If something is wrong, an owner can go back to Kintone.
6. The page says when it's safe to cancel Kintone.

### Built so far

- Add a car, Edit vehicle fields, the copy, the check, the switch, going back, and all car records in the nightly backup.

### Still to decide

- What, besides people, still fills in Kintone. The Grok sync writes Purchase Price, Floored Date and Date We Paid, and has to send those to Jimmy instead.
- Whether any Kintone app other than Inventory is in use. Those aren't copied.

### Notes for the build

- Details: `docs/kintone-replacement.md`. Code: `jimmy/carbook.py`, `jimmy/carcopy.py`, `jimmy/addcar.py`, `jimmy/calcfields.py`.
- Left: change the word Kintone on Jimmy's other pages, and the training videos for the new pages.

## Jimmy learns from his results

- Status: Partly built
- When: The report goes live with the Dec 25 night update; rule changes stay off for now
- Asked by: Marc, Dec 25
- In short: Every Monday Jimmy recommends what would make more profit in less time, checks whether earlier advice worked, and adjusts a few of his own working rules.
- Who uses it: Marc gets the email. He adds Ben and Rob in Settings later. Owners can open the page.
- See it: Reports > Profit recommendations = /profit

### How it works

1. Every Monday Jimmy goes over the last 90 days: sales, costs, days in each step, vendors, and cars that came back.
2. He sends up to five recommendations with the dollars behind each one. When the records are too thin, he says so.
3. An owner taps "We're doing it" or "Not now." He measures the ones you're doing every week and says better, worse or about the same.
4. He compares what each one brought in with what he expected, and corrects his next estimates.
5. He changes a few of his own working rules in small steps, inside set limits. If things get worse he puts the rule back. Every change has an Undo.
6. Prices, approvals, vendor terms and who gets work stay with you. He only recommends those.

### Built so far

- The weekly report, the follow-up, the track record and the rules with their limits. The Monday email is on. Changing his own rules is off until an owner turns it on in Settings.

### Still to decide

- When to let him change the rules himself, and whether their limits are right.

### Notes for the build

- Details: `docs/profit-recommendations.md`. Code: `jimmy/profitplan.py` and `jimmy/learn.py`.
- Next, once there are results to learn from: use the Kintone history archive for more past sales, and learn which kinds of cars pay best.

## After-sale review

- Status: Partly built
- When: Not scheduled yet
- Asked by: Marc, Dec 22
- In short: After each auction, one page lists every car that didn't sell. Someone picks what each one needs next, and Jimmy hands out the tasks and chases them. It replaces the after-sale email list.
- Who uses it: Kevin fills it in. The people Kevin picks get the tasks. Owners and managers can see it.
- See it: Cars > Auction list = /auction; Office > Auction results = /auction-results
- Public line: After each auction, one page lists the cars that didn't sell, what each one needs next, and who is doing it.

### How it works

1. When the auction is over, Jimmy lists every car from that sale that didn't sell.
2. For each car, Kevin picks what's next: Rerun, New CR, Photo booth, Repair, or Waiting on an offer. A car can need more than one.
3. Kevin adds a note, a person and a due date, like "Take off the black wheel covers first."
4. Jimmy puts each task on that person's list, tied to the car. Tasks that have to wait for another one, like photos after a part goes on, open when the first is done.
5. Jimmy reminds people about late tasks, and the answers stay on the car's page.
6. The car isn't ready for its next sale until its tasks are done.
7. If someone still emails a list, it can be forwarded to Jimmy and checked in the Inbox.

### Built so far

- After a sale, the run list shows the cars that didn't sell and moves them all to the next sale in one step, with Undo.
- Auction results: an email after each sale with what sold, what didn't, the Floor and the profit. It's off until an owner turns it on.

### Still to decide

- Who does each kind of task by default: new CRs, photo booth requests, and offers?
- Should an unfinished task keep a car off the next run list, or only show a warning?
- Who fills in the page when Kevin is out?

### Notes for the build

- Starts from an email Kevin sent after the Dec 22 sale: one line per car under "Delete and re CR" and "Photo booth", with notes such as
  "wait for chrome piece" and "max offer Wednesday". Show Marc and Kevin a mockup first.
- Build on the "cars that didn't sell" page (PR 221), which moves no-sales to the next sale in one step. Rerun here should be
  that same move, not a second one. Reuse team asks for the tasks and the CR tracker for New CR.
- One card per person for the pile of work, not one card per car.

## Cars that come back after a sale

- Status: Partly built
- When: The form is ready for a night update; the rest isn't scheduled yet
- Asked by: Marc, Dec 17 and Dec 27
- In short: When a buyer returns a car, one form puts the same record back in stock and gets the car moving to its next sale.
- Who uses it: Owners and managers. Rob does most of them.
- See it: Office > Sales ARB = /salearb; Office > Inbox = /emails
- Public line: When a buyer returns a car, one form puts it back in stock and moving to its next sale.

### How it works

1. The arbitration email makes the Sales ARB claim, and its Inbox card links to the car.
2. An owner or manager says where the car is, its next Target Run Date, what it needs and when it came back.
3. The same Kintone record goes back to In stock, with no A or B record. The old sale is kept on the claim and cleared from Kintone.
4. The car waits for a new check-in and final check, and its repair is a normal step.

### Built so far

- The form, on the sold car's page, with links from the Inbox, Sales ARB and Pending & sold.
- An Inbox card stays open after "Checked" while someone still has work from it.

### Still to decide

- Whether Jimmy should write Undone Sale Charges and a Times Run count to Kintone. That needs the field codes.
- Merging the old A and B records on cars that are back in stock.
- A monthly list of undone sales against the 2% target.

## Automatic CR step before the auction

- Status: Planned
- When: Not scheduled yet
- Asked by: Marc, Dec 22
- In short: Every car needs a good condition report before the auction. Jimmy adds that step by himself and closes it when the report comes in.
- Who uses it: Whoever gets the CRs done (Rob for now). Everyone sees whether a car is ready.
- Public line: Every car gets a condition report step before the auction by itself, and it closes when a good report comes in.

### How it works

1. Every car gets a Condition report step after its recon steps, including cars already in stock. Nobody has to add it.
2. The step follows the CR tracker: it stays open while the car needs a CR or a redo.
3. It closes by itself when a good CR comes in, and opens again if a redo is needed.
4. A car whose recon is done but has no good CR doesn't show as Ready.
5. It sends no extra texts.

### Still to decide

- Who does the step? Rob manages CRs for now.
- Is the CR done at Glenside or at the auction? If it's at the auction, the step can't hold up the drive there.
- Should a missing CR also mark the car as one that may need pulling from the run?

### Notes for the build

Marc: "A CR is required as a step before the auction" and it should be automatic. "CR" is the condition report the car is
sold on, the one Office > CR tracker follows (`docs/cr-tracker.md`).

- **On every car, by itself:** a Condition report step after the recon steps and before the last stop at the auction.
  Nobody adds it, and cars already in stock get it too.
- **Follows the CR tracker:** open while the car is Needs CR, Redo CR or Decide; closed when it is CR good or No CR needed.
  It closes when a good CR comes in and opens again when a redo is needed. A car with no run date shows it as still to come.
- **Required:** a car whose recon is done but has no good CR isn't Ready on the recon board, auction list, Owner home or TV.
- **Work it out, don't save it:** as a real recon step it would make every car in stock look unfinished, hold up the drive
  to the auction and the final check, and set off texts. Worked out from the tracker, it needs no change to existing cars
  and sends nothing new.
- **Safety:** if no car at all has a CR on record, Jimmy isn't finding Kintone's CR fields, so no car should be held back.

Open for the build:

- Who does the step? Rob manages CRs for now and already gets one daily item listing the next run's cars.
- Where is the CR done, at Glenside or at the auction? If at the auction, the step can't hold up the drive there.
- Should a missing CR only show the car as not ready, or also flag it as may need pulling at the cutoff?

An unreleased, partly tested draft is in the project files: `jimmy-code/patches/automatic-cr-step.patch`.

## NextGear payoff list

- Status: Partly built
- When: Next up, no date yet
- Asked by: Marc, Dec 24
- In short: Manheim pays NextGear out of the sale proceeds, but now and then one is missed. When the files are uploaded, Jimmy checks every floored car against what sold and puts the missed ones on Marc's list.
- Who uses it: Marc gets the task. Owners and Billing can see the list.
- See it: Office > Auction & NextGear = /statements

### How it works

1. After the sale, the Manheim Sales file and the NextGear inventory are uploaded, the same as today.
2. Jimmy matches every car on the NextGear report to the sale by VIN and puts it in one group.
3. Payoff missed: the car sold and Manheim shows it paid, so NextGear should have been paid from the sale proceeds, but NextGear still has it floored.
4. Waiting on Manheim: the car sold, but Manheim hasn't shown it paid yet. If Manheim then shows it paid and NextGear still has it, it moves to Payoff missed.
5. Didn't sell, payment coming due: we still own the car, and its NextGear due date is close or past.
6. Refloored after an arbitration: NextGear put the car back on our line because the buyer arbitrated it. It's marked that way, not as missed.
7. Check this one: the car isn't in Kintone, or our purchase was voided. A person decides.
8. A sale the buyer backed out of counts as not sold, so that car isn't paid off by mistake.
9. Marc gets one card on My List with the number of cars and the total. Each car inside has the NextGear balance, the due date and its own check-off.
10. Marc finds out what happened to the payoff and checks off the car, with a note. The next NextGear report proves it: if the car is gone, it closes. If it's still there, it comes back marked "still on NextGear."
11. A car that leaves NextGear's report closes by itself, even if nobody checked it off.
12. Jimmy never sends a payment. If one is needed, a person makes it.

### Built so far

- A "Pay off NextGear" table on Auction & NextGear: cars on the newest NextGear report that Kintone says are sold, or that aren't in Kintone, with Manheim-paid cars first.

### Still to decide

- How many days after a sale should NextGear have the payoff before a car counts as missed?
- For cars that didn't sell, do you want them listed when a payment is due, or only when the full balance is due?
- Who gets the card when Marc is out?
- Is the weekly NextGear audit sheet still needed once this is running?

### Notes for the build

- Marc (Dec 24): "when we upload all of the next gear and Manheim statements and compare it to the cars that were sold or not
  sold at the sale. I need to create a list of cars that need to be paid off at Nextgear", then "Each one should also assign
  myself a task or show up on my list."
- Start from `statements.payoff_list`. What it lacks: it goes by Kintone's SOLD only, so a car Manheim sold but Kintone still
  shows in stock or pending is missed, and an undone sale Kintone still shows as sold is listed. No task, check-off or total.
- Marc (Dec 25): Manheim pays NextGear "out of sale proceeds, but every now and then something is missed, and we need to check it
  to make sure." So Payoff missed is the exceptions (see `paymatch.through_floor_plan`, `settle_floored`). Only compare a sale with a NextGear report run after the sale day, and use the car's latest sale.
- Tested on real files, the 12/18 sale against the NextGear report run 12/21: 5 sold cars were still floored, 4 of them paid by
  Manheim. One more was an undone sale from 12/4.
- NextGear's Due Date moves about 30 days after each payment, so on an unsold car it looks like a partial payment, not the
  payoff. The report doesn't say how much is due. 15 unsold cars on the 12/21 report were due by 12/28.
- One card, not one per car (Marc's rule: nobody's list is a pile of per-car cards). Who gets it is a setting, Marc by default.
  Balances show to Owners and Billing only.
- NextGear's email of Dec 24 shows a refloor after a Manheim arbitration: the sale proceeds go back to Manheim and the car is on
  the line again. PR 241 saves those in `ng_refloors` (vin, notice_date, due_date, claim_id): skip them as missed payoffs.
- Needs a training video on its page, like every page.

## NextGear and Manheim emails, filed by themselves

- Status: Built
- When: Live with the first night update after PR 241 is merged
- Asked by: Marc, Dec 25
- In short: Payment, arbitration and title emails from NextGear and Manheim go onto the right car as they come in, with nobody checking each one first.
- Who uses it: Billing, the Title Clerk, whoever has Sales ARB, and Owners.
- See it: Office > Inbox = /emails; Office > Auction & NextGear = /statements

### How it works

1. The emails are forwarded to Jimmy automatically, and he knows each kind by its sender and layout.
2. NextGear payment receipts: he finds the car by VIN and records the amount, date and receipt number.
3. NextGear arbitration notices: he updates the car's Sales ARB claim and tracks the date any balance is due.
4. NextGear title alerts: he updates the car's title status and puts the correction on the title person's list.
5. Manheim's daily payment activity: the email has amounts but no VINs, so he matches a deposit only when exactly one sold car is owed exactly that amount. Otherwise it waits for the uploaded Payment History report.
6. A payment that also comes in on an uploaded report counts once.
7. A copy of the email stays on the car. Copies with money on them show to Owners and Billing only.
8. Anything that doesn't add up, like a total that's off or a car he can't find, goes to the Inbox for a person, with the reason.
9. Manheim lines he can't match stay listed under NextGear and Manheim emails, so nothing is lost.
10. Manheim's nightly report email has only a link to the Payment History file. He downloads it and puts each payment on its car, with no upload. If the file's layout changes or the link won't open, nothing is recorded and a person is told.

### Built so far

- All four kinds of email, read and filed with no check-off.
- Cars paid in full come off Pay off NextGear and wait for the next NextGear report to confirm it.
- One card for titles NextGear sent back, due in 7 days.
- Emails already sitting in the Inbox are picked up too.
- The nightly Payment History is downloaded from Manheim's email, in today's layout or the new one Manheim announced.

### Notes for the build

- Marc (Dec 26): Manheim emails jimmy@ a link to Payment_History.csv each night. `jimmy/mhlink.py`, docs/statements.md.
- Built in PR 241 (`jimmy/automail.py`, `jimmy/mhmail.py`; docs/mail-desk.md). Only PDF printouts were tested, so check the first real emails.
- Marc (Dec 25): "please process without a human", "same with these titles ones", "I would copy the email file to the car for
  reference", and for Manheim "ideally the payment are matched."
- NextGear's title alert gives 7 days to fix the title or pay it off before it debits us or locks the line, so the task needs that date.

## Manheim payments and charges, day by day

- Status: Built
- When: Built Dec 26, live with the first night update after it's merged
- Asked by: Marc, Dec 26
- In short: One running, searchable spreadsheet in Jimmy of everything Manheim paid us and everything it charged, by day.
- Who uses it: Owners and Billing.
- See it: Office > Manheim payments = /manheim

### How it works

1. Manheim's nightly Payment History email fills it in by itself. Older files can be uploaded, several at once and in any order.
2. Every line on the file is kept, with or without a car: payments to us, what we paid Manheim, and what NextGear paid Manheim for cars we bought.
3. Days that are on more than one file count once. Two equal charges on the same day both stay.
4. Search by VIN, stock number, car, payment or invoice number, amount or date, or pick dates.
5. Day totals shows one row per day. Export CSV and Print give you what's on the screen.

### Built so far

- All of the above. Payment History files uploaded before the page existed are read in from the originals Jimmy kept.
- Manheim takes its sale fees out before it pays, and this file doesn't list them. Charges on each car are part of Daily Manheim remittance.

### Notes for the build

- Marc (Dec 26): "keep a running spreadsheet style of all of the manheim payments and charges by day in the platform", "I also want
  that file to be searchable". Code: `jimmy/mhsheet.py`, table `mh_lines`, docs/statements.md.

## Daily Manheim remittance, with amounts and charges

- Status: Partly built
- When: Waiting on Marc's sample
- Asked by: Marc, Dec 25
- In short: Each day's Manheim remittance is read car by car: what they paid us and every charge they took out, both recorded on the right car.
- Who uses it: Billing and Owners.
- See it: Office > Deal Jacket Closing = /dealjacket

### How it works

1. The daily remittance comes in to Jimmy, by itself if Manheim can email it, or uploaded if not.
2. He finds each car on it by VIN and sale date.
3. He records what Manheim paid for the car, with the payment number and date. It comes off what we're owed.
4. He records each charge on its own line on the car, with what it's for and the amount, so the profit is right.
5. Charges that aren't for one car are listed on their own for Billing.
6. He adds it up: payments minus charges has to match the remittance total. If it doesn't, Billing is told what's off.
7. A payment or charge that already came in from Manheim's daily email or another report counts once.

### Built so far

- Manheim's Seller Payment Remittance Detail file can be uploaded on Deal Jacket Closing. Each car's payment is recorded, and money Manheim kept back is noted on it. The charges aren't recorded one by one.
- Every payment and charge on the nightly Payment History is on Office > Manheim payments, by day.
- Manheim's daily payment email is read by itself, but it has no VINs, so most deposits can't be tied to a car from it alone.

### Still to decide

- Which charges should count as a cost on the car, and which are company expenses?
- Can Manheim email this report every day, or does someone have to download it?

### Notes for the build

- Marc (Dec 25): "Add daily Manheim payment remittance with the numbers and charges. to the roadmap, and I will give you a sample."
  Roadmap only so far. Check the steps against the sample first; they were written before seeing it.
- Extend `dealjacket.py`'s remittance reader (Sub-Total and AR Deduct today) rather than adding a second one. It should also settle
  the deposits `mhmail.py` left unmatched, and mustn't double the fees already in the sale's expected amount or in Costs.

## Titles, from the seller to the sale

- Status: Built
- When: Ready Dec 26, live with the next night update
- Asked by: Marc, Dec 11 and Dec 26
- In short: Know where every car's title is, and get it to NextGear or the auction in time.
- Who uses it: The Title Clerk and Owners.
- See it: Office > Titles = /titles
- Public line: Each title followed from the seller to NextGear or the auction, so no sale waits on one.

### How it works

1. A car with no title goes on the Title Clerk's list 7 days after we buy it. The Title Clerk calls the seller and sets a follow-up date, and the car comes back that day.
2. When a title comes in, the Title Clerk taps Got it. Jimmy says where it goes next: to NextGear if the car is floored, or to the auction.
3. The Title Clerk taps Sent to NextGear or At the auction, and the page shows where the title is.
4. Two working days before each sale, one list shows the cars on the run whose title isn't at the auction yet.
5. Sold cars with no title turn critical at 16 days, before we lose the sale to arbitration.

### Built so far

- The Titles page: every car in stock, running or sold, with or without its title, sorted by any column.
- One item each on the Title Clerk's list for critical cars, the next sale's titles, cars to chase and follow-ups that are due.
- When NextGear emails that a title needs a correction, it goes on the Title Clerk's list, due in 7 days.
- Both timings can be changed in Settings.

### Still to decide

- Does a title that's at NextGear need to reach the auction before the sale, or does NextGear send it after? Jimmy shows those cars but doesn't ask for them.

### Notes for the build

- `titles.py`: `track()` is the next stop, `tasks()` the cards. docs/titles.md has the rules.

## Pay-the-seller date for cash cars

- Status: Planned
- When: Not scheduled yet
- Asked by: Marc, Dec 11
- In short: A car bought with cash and not paid for yet gets a pay-by date and a person, so no seller is paid late.
- Who uses it: Billing and Owners.
- Public line: A pay-the-seller-by date for cash cars, on the right person's list.

### How it works

1. When a cash car isn't paid for yet, someone sets the date the payment is due and who pays it.
2. It goes on that person's list, and Jimmy flags it when the date is close or missed.
3. It closes when the date we paid is filled in.

### Still to decide

- Who pays the seller when nobody is picked?

### Notes for the build

- Marc (Dec 11): cash cars get NO default payment due date; it's set per car.

## Money on every car

- Status: Built
- When: Live since Dec 21
- Asked by: Marc, Dec 11
- In short: What we paid for each car, what we're owed on it, and what came in, followed until the car is at $0.
- Who uses it: Billing and Owners.
- See it: Office > Deal Jacket Closing = /dealjacket; Office > Auction & NextGear = /statements

### How it works

1. The car's page shows the purchase price, cash or floor plan, the dates, principal, and interest and fees.
2. When a car sells, it stays on Deal Jacket Closing until what we're owed is $0.
3. Payments from the Manheim and NextGear files are matched to each sale, with a tile for every sale that still has money due.
4. NextGear and Manheim payment emails are read and filed by themselves.

### Notes for the build

- What's left has its own items: the NextGear payoff list, the daily Manheim remittance with charges, and the pay-the-seller date.

## Purchase and sale checks

- Status: Planned
- When: Target Jan 15
- Asked by: Marc, in the first project outline
- In short: Jimmy compares every purchase and every sale with the paperwork and follows up on anything that doesn't match.
- Who uses it: Owners and Billing.
- Public line: Checking each purchase and sale against the paperwork.

### How it works

1. When we buy a car, Jimmy compares the Kintone price with the auction bill of sale, the NextGear amount and our payment.
2. He compares what we paid with MMR and the buyer's guide, and lists exceptions nobody approved.
3. When a car sells, he compares the Kintone sale price with Manheim's results, and flags a sale below the Floor.
4. Each mismatch goes to one person and stays open until it's settled.

### Still to decide

- Which buying guide and buy charts should he check against? They haven't been given to Jimmy yet.
- Who gets the purchase mismatches, and who gets the sale ones?

### Notes for the build

- From "Version 2: verify every purchase and sale" in the project outline. Manheim sales files, NextGear files and
  the per-sale payment match are already in Jimmy, so start from those.

## Company financials for Owners

- Status: Planned
- When: Not scheduled yet
- Asked by: Marc, Dec 17
- In short: All of Glenside's financials in Jimmy, for Owners only, and Owners can Ask Jimmy about them.
- Who uses it: Marc, Rob and Ben only.

### How it works

1. Every night Jimmy reads the numbers from the accounting system, the bank, NextGear and Manheim. He only reads them.
2. A Financials page shows profit and loss, the balance sheet, cash, floor plan, and profit per car and per week.
3. Owners can ask questions in plain words through Ask Jimmy.
4. Nobody else sees the page, the menu item or any number from it. Anyone else who asks is told no.
5. Every view and question is written to the History log.

### Still to decide

- Which accounting system and bank do we use, and will they let Jimmy read from them?
- How far back should the history go?
- Does Connor ever need a limited view?

### Notes for the build

Marc: "only accessible to Ben, Rob and I, I would like to have all of our financials in here and the ability to ask Jimmy about them."

- **What:** all of Glenside's company financials in Jimmy (P&L, balance sheet, cash, floor plan, profit per car and per week), on a Financials page and in Ask Jimmy.
- **Likely sources** (read-only, synced nightly into Jimmy's DB): the accounting system (QuickBooks or whatever Glenside uses), bank balances and transactions, NextGear floor plan balances and curtailments, Manheim sale and purchase settlements, plus Jimmy's own car costs and Kintone sale prices.
- **Access:** a new Owner-only gate, stricter than Manager or Billing. Only people holding the Owner role (today Marc, Rob and Ben) see the page, its menu item or any number from it. Admin alone does not unlock it, and the break-glass owner email list should not either. Every view, export and Ask about financials is written to the History log.
- **Ask Jimmy:** financial tables sit outside the normal Ask Jimmy allow-list. Only Owners' Asks can read them; a Manager or anyone else with Prompt Permission gets a polite no, and scheduled reports or emails built by non-owners can never include them. Owner reports with financials go only to Owners.

Open for the build: which accounting system and bank Glenside uses and what API access they allow, how far back to load history, and whether Connor ever needs a limited view.

## Carfax, condition reports and lights

- Status: Built
- When: Live since Dec 23
- Asked by: Marc, Dec 17
- In short: What the auction told us about a car is on its page and the check-in form: the light, the grade, the damage and the Carfax.
- Who uses it: Connor saves the files. The check-in inspector sees the result.
- See it: Office > Carfax & CRs = /carreports

### How it works

1. Connor saves condition reports and Carfax PDFs in the shared Google Drive folders, and Jimmy reads each one into its car every hour.
2. The red or green light and its notes come from Kintone. When Kintone's light is blank, Jimmy uses the one on the condition report, if it shows one.
3. The damage shows on the car's page and the check-in form, so the inspector only marks what's new or different.
4. Reports with a problem are flagged for a person to look at.
5. Cars missing a Carfax or a condition report go on the list of whoever has the Carfax & CRs permission.

### Still to decide

- Should check-in be blocked until the car has its Carfax and CR?

### Notes for the build

- Marc (Dec 22): don't write pre-existing conditions into Kintone. They live on the car page and the check-in form.
- Marc (Dec 26): Connor loads the reports in Drive, so the Excel upload of lights and comments is dropped.
- Details: `docs/car-reports.md`; the reading rules: `docs/condition-report-prompt.md`.

## Bill.com matching

- Status: Partly built
- When: Later
- Asked by: Marc, Dec 10
- In short: Jimmy checks each vendor bill in Bill.com against the approved estimate before anyone pays it.
- Who uses it: Billing and whoever approves bills.
- See it: Office > Invoices = /bills
- Public line: Jimmy reads vendor bills in Bill.com, matches each to its car and approved estimate, and flags anything that doesn't match. People still approve and pay.

### How it works

1. Vendors send final invoices to Jimmy, and he forwards each unpaid one to Bill.com once.
2. Next: every hour, Jimmy reads the new and open bills in Bill.com.
3. Next: he matches each bill to its car and approved estimate, and flags one that's over the estimate, missing photos or billed twice.
4. Next: when the estimate and all photos are in, he marks the bill clear to pay.
5. People approve and pay in Bill.com, the same as today. Jimmy never pays a bill.

### Built so far

- Final invoices are read, filed to their cars and emailed to Bill.com once each.

### Still to decide

- Which Bill.com plan do we have, and does it let Jimmy read bills?
- How are approvals set up in Bill.com now?

### Notes for the build

Glenside pays vendors through Bill.com, and vendors send their final bills there. Plan:

- **Read bills:** each hour, Jimmy reads new and open vendor bills from the Bill.com API with a read-only (or least-privilege) API user. He never pays, approves or edits a bill.
- **Match:** each bill is tied to a car and recon step using the vendor name (as on the Vendors tab), the stock number or VIN on the bill, and the amount. Bills Jimmy can't match go on Marc's page.
- **Check** each bill against the step:
  - over the approved estimate, including approved supplements: flag it with the difference;
  - no approved estimate, or before or completed photos missing: flag it;
  - the same vendor billing the same car and step twice: flag it as a possible duplicate;
  - transport: compare against the price-book rate.
- **Clear to pay:** when the step is Ready to Pay (approved estimate, before photos and completed photos all in), Jimmy marks the bill clear to pay. He does this with a tag or memo in Bill.com, or on the approver's page, whichever the Bill.com API and Marc's approval setup allow. Pay By is 15 days after Ready to Pay (NET15).
- **Show:** the approver's page gets a "Bills" section with the bill, the approved estimate, the photo link and any flags. People approve and pay in Bill.com as usual.
- **Record:** every bill read and every flag goes into the event log and an analysis table (`bills_current`), so recon cost per car comes from real bills.

Open questions for that build: which Bill.com plan and API access Glenside has, how approvals are set up in Bill.com now, and whether vendors put the stock number or VIN on their bills (if they don't, ask them to).

## Kintone history archive

- Status: Planned
- When: Plan it the week of Jan 4
- Asked by: Marc, Dec 21
- In short: Bring in the history of about 26,000 past cars from Kintone, so Jimmy can answer questions about the past.
- Who uses it: Owners and anyone with Ask Jimmy.

### How it works

1. Jimmy copies the old cars from Kintone once. He only reads them.
2. They go in an archive, apart from the live lists, so nobody's to-do page or board changes.
3. Ask Jimmy, the vendor scorecard and the days-per-step numbers can look back at them.
4. Past arbitrations help estimate what a new one is worth.
5. Once it's in, Jimmy can start predicting days, recon cost and profit for each new car.

### Still to decide

- How many years back is useful?
- Which questions do you want it to answer first?

## A prediction for every car

- Status: Planned
- When: After the Kintone history is loaded
- Asked by: Talked over with Marc, Dec 25
- In short: When we buy a car, Jimmy predicts its days to sale, recon cost and profit, then checks himself against what really happened.
- Who uses it: Owners and buyers.

### How it works

1. When a car comes in, Jimmy looks at past cars like it: make, model, year, miles, condition and where we bought it.
2. He predicts the days until it sells, what recon will cost, and the profit, each as a range.
3. The car's page shows the prediction and how many past cars it's based on. With too few, he says so and doesn't guess.
4. After the sale, he puts the real days, cost and profit beside the prediction.
5. He keeps score of how close he was, and corrects the next predictions with it.
6. A prediction changes nothing by itself. It doesn't set a price, a run date or an approval.

### Still to decide

- Who should see the profit prediction: Owners only, or the buyers too?
- Should it also be shown before we buy, to help decide on a car?

### Notes for the build

- Needs the Kintone history archive first: Jimmy's own finished cars are too few to learn from.
- Test it on past cars it hasn't seen before anyone relies on it. Save each prediction on the day it's made and never rewrite it.

## Pre-approval at price-book rates

- Status: Planned
- When: Later
- Asked by: First project outline
- In short: A vendor's estimate at or under the agreed price for that job is approved right away.
- Who uses it: Vendors, and whoever approves estimates.
- Public line: Estimates at or under the agreed price approved right away. Needs an owner's OK first.

### How it works

1. Each vendor's agreed prices are in the price book.
2. An estimate at or under that price, with before photos, is approved right away and the vendor can start.
3. Anything over the price, or not in the book, goes to a person the same as today.
4. Every pre-approved job shows on a list so owners can check them.

### Still to decide

- Do the owners agree to it? It can't start without their OK.
- Which kinds of work, and up to what dollar amount?

## Monday partner scorecard

- Status: Partly built
- When: Later
- Asked by: First project outline
- In short: One email every Monday that shows the partners whether we hit our goals last week.
- Who uses it: Marc, Rob and Ben.
- See it: Owner home = /home
- Public line: A Monday scorecard for the partners.

### How it works

1. The goals live on the Goals tab of the Jimmy Lists sheet, so partners can change them.
2. Next: every Monday morning, Jimmy emails the partners last week's numbers beside each goal, marked on or off target.
3. Next: cars at 60 and 90 days are named, with what they've cost us to hold.

### Built so far

- Owner home shows the goals with today's numbers, and last week beside this week.

### Still to decide

- Which numbers belong on it, and what time on Monday?

## Cost review and estimates

- Status: Built
- When: Live since Dec 21
- Asked by: Marc, Dec 16
- In short: The office adds estimated costs to a car until the real invoice comes in, and the total becomes the Floor on the auction sheet.
- Who uses it: Owners and Billing.
- See it: Office > Cost review = /costreview

### How it works

1. The day before each sale, Billing goes through every car on the run.
2. They add an estimate for anything not billed yet.
3. When a real bill of the same type comes in, Jimmy asks if it's the one, and one tap drops the estimate.
4. Purchase price plus costs plus estimates is the Floor on the auction sheet.

### Notes for the build

- Not built from the first plan: a list of estimates with no invoice after a set number of days, and writing the total to Kintone.
- Details: `docs/cost-review.md`.

## Arbitration flag at check-in

- Status: Built
- When: Live since Dec 15
- Asked by: Marc, Dec 15
- In short: A car that isn't what we thought we bought is flagged at check-in and followed until we get an answer.
- Who uses it: Check-in inspectors and whoever has the Arbitration role.
- See it: Office > Purchase ARB = /arbitration

### How it works

1. The inspector ticks Arbitrate this car, says why, and adds photos or a video.
2. It goes to the person with the Arbitration role, at the top of their list.
3. The list keeps the date submitted, the amounts requested and received, and notes.
4. If nothing comes back in 7 days, Jimmy reminds them to follow up.

### Notes for the build

- Ideas for later: hold recon on a car while its arbitration is open, track each auction's arbitration deadline, and an
  Owner home tile with dollars requested and received.
