# Jimmy roadmap

## Later build: Bill.com bill matching (approved by Marc, Dec 10, not started)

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

## Built Dec 15: arbitration flag at check-in

Marc (Dec 15): "an incoming arbitration flag ... on the initial inspection ... flag a car to be arbitrated and why. It then
goes on a list, and there are notes, dates submitted, amount requested, amount received, date received." Goal: arbitrate
cars that aren't what we thought we were buying. Built right away (see docs/features.md, Arbitration). Ideas for later:
hold recon on a car while its arbitration is open, track each auction's arbitration deadline, and an owner-home tile with
dollars requested vs received.

## Built Dec 21 as Office > Cost review (docs/cost-review.md): estimated costs until the invoice arrives

Not built from the list below: the stale-estimates list, and writing the total to Kintone. The notes as planned Dec 16:

Marc: the office should be able to add estimates onto the cost of a car for items we haven't got the invoice for yet.

- **Estimate line** on the car page: what it's for, vendor, amount, who added it, date.
- **Car cost** = purchase price + invoiced costs + open estimate lines, with the estimated part shown separately.
- **Swap in the real invoice:** when an invoice for that car and vendor is filed (forwarded bills, vendor upload, Bill.com later), Jimmy replaces the estimate line with it and shows the difference.
- **Stale estimates:** an estimate with no invoice after a set number of days goes on the office's list.

Open for the build: who can add estimate lines, whether approved vendor estimates count automatically, and whether the total is written to a Kintone cost field.

## Planned (Marc, Dec 22, not started): automatic CR step before the auction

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

## Planned (Marc, Dec 17, not started): owners-only company financials + Ask Jimmy

Marc: "only accessible to Ben, Rob and I, I would like to have all of our financials in here and the ability to ask Jimmy about them."

- **What:** all of Glenside's company financials in Jimmy (P&L, balance sheet, cash, floor plan, profit per car and per week), on a Financials page and in Ask Jimmy.
- **Likely sources** (read-only, synced nightly into Jimmy's DB): the accounting system (QuickBooks or whatever Glenside uses), bank balances and transactions, NextGear floor plan balances and curtailments, Manheim sale and purchase settlements, plus Jimmy's own car costs and Kintone sale prices.
- **Access:** a new Owner-only gate, stricter than Manager or Billing. Only people holding the Owner role (today Marc, Rob and Ben) see the page, its menu item or any number from it. Admin alone does not unlock it, and the break-glass owner email list should not either. Every view, export and Ask about financials is written to the History log.
- **Ask Jimmy:** financial tables sit outside the normal Ask Jimmy allow-list. Only Owners' Asks can read them; a Manager or anyone else with Prompt Permission gets a polite no, and scheduled reports or emails built by non-owners can never include them. Owner reports with financials go only to Owners.

Open for the build: which accounting system and bank Glenside uses and what API access they allow, how far back to load history, and whether Connor ever needs a limited view.

## Planned (Marc, Dec 17, not started): condition reports read at check-in

Today (Marc's "Condition Report Check in" note): Connor downloads every condition report from Manheim, Northeast PAA, America's, Garden Spot and Central PA auctions, saves each as "Condition Report (VIN)" in a shared Google Drive folder, and runs the extraction prompt (kept in `docs/condition-report-prompt.md`) through Claude to get each car's pre-existing damage. Red/Green lights and comments are gathered by hand.

- **Read the folder:** Connor gives Jimmy's Google service account editor access to the Drive folder. Every hour Jimmy picks up new PDFs, matches each to a car by the VIN in the file name (or inside the report), and skips files he has already read.
- **Extract:** Jimmy runs the extraction prompt on the PDF (Manheim, Manheim Inspection Report, CRSimplified/AAA, CPAAA formats), using page images when the text comes out scrambled, and checks the row count against the report's header counts.
- **Write and show:** the damage lines go into the Kintone "Preexisting Conditions" field and appear on the car page and the check-in inspection form, so the inspector only marks what is new or different (feeds the arbitration flag).
- **Flags:** structure/frame items, mechanical problems, warning lights, missing catalytic converter, Title Absent or Open Recall, and a failed count check go on Connor's list and the buyer's page instead of being written silently.
- **Lights and comments:** Connor uploads the Excel of Red/Green lights and comments on a Jimmy import page; Jimmy matches rows by VIN, shows a preview, then writes the Kintone fields.

Open for the build: the exact Kintone field codes for lights and comments, whether the report link or PDF should also be stored on the car, and whether Jimmy should overwrite a Preexisting Conditions field that already has text.

## Other items not built yet

- Pre-approval at the price-book rate (needs owner sign-off)
- Goals and Monday partner scorecard
- V2: purchase and sale verification
