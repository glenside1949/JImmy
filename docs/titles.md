# Titles (Dec 21)

Marc: "we also need a Titles Page that shows cars in stock and then sold and the title status ... editable in list
view ... 16 days after the sale is a critical alert bucket for cars without a title because we will lose the sale due
to arbitration in a few days. This permission is for our title girl."

Dashboard **Office > Titles** (`/dashboard/titles`). Owners, Admins and the **Titles** role (Settings > People). Someone
with only that role signs in to this page and nothing else. Managers and Billing don't see it unless they also have the
role. Code: `jimmy/titles.py`. Tables `title_edits`, `title_cars` (Ask Jimmy: Owners only).

## Buckets

| Bucket | Cars |
| --- | --- |
| CRITICAL | Sold, no title, 16+ days since the sale |
| Sold without title | Sold, no title, under 16 days (each row counts down), or no sale date yet |
| Running with / without title | Not sold, has a Target Run Date (a car pulled from that run doesn't count) |
| In stock with / without title | Not sold, no run date |
| Sold with title | Title in, sold in the last 45 days |

A car is in exactly one. **Follow ups due** is a second view: no title, and Title Follow Up is today or past.
With title = Title Status YES or VALIDATED, or a Title Turned In date while the status is blank. NO, PROBLEM, BANK and
blank are without. PENDING in Kintone counts as sold.

## Where the values come from

1. Typed in Jimmy. Purchase Type, Date Floored and Date We Paid are the same boxes as the car page's Purchase and
   floor plan card.
2. Kintone, live: open cars, and cars sold in the last 180 days (`RealKintone.sold_records`). Fields are found by name;
   an owner can pick another on Owner settings > Inventory fields > Purchase info.
3. Kintone's title list uploaded on the page (for older sales).
4. Deal Jacket Closing's sales.

**Edits stay in Jimmy.** Nothing is written to Kintone. When Kintone later changes a box someone typed over, the cell
shows Kintone's value with "Use it". Two people changing the same box: the second one is told, and nothing is overwritten.

The auction sheet and Cost review show the status typed here in place of Kintone's.

Owed can't be typed: it's Deal Jacket Closing's number when the car is there, else Net Sold For - ETF or Check -
Floorplan Payoff - Unapplied Funds (Kintone's own sum). A Title Turned In date sets a blank or NO status to YES.

## Where each title is (Dec 26)

Marc (Dec 26): "what is the ideal process for having our title girl stay on top of things?", then "Build it, 7 days".

| Date box | Means | Button |
| --- | --- | --- |
| Title Received | We have it | Got it |
| Sent to NextGear | NextGear has it (floored cars) | Sent to NextGear |
| Title Turned In (Kintone's own box) | It's at the auction | At the auction |

**Where it is** shows the last stop and the next one. Floored cars that haven't sold go to NextGear next, everything else to the auction. Any
of the three dates sets a blank, NO or BANK status to YES. Typing YES with no dates sets Title Received to today. When
NextGear sends a title back, Sent to NextGear is cleared. The first two boxes are only in Jimmy.

## Work these

Three views next to the critical bucket. Each is one card on the title person's list, never one per car, and no texts.

- **No title yet: chase it**: no title, 7 days after we bought the car (or sold, or no purchase date), and no Title Follow
  Up date. Setting a date takes it off; it comes back that day under Follow ups due.
- **Next sale: title not at the auction**: cars running the next sale (holiday moves included, pulled cars left out). The
  card shows from two working days before the sale and is urgent the day before. Titles at NextGear are on the page's list but don't
  keep the card open.
- **Follow ups due**: as before.

7 and 2 are on Settings > Auction sheet & Ask Jimmy > Titles (Owners). With nobody in the Titles role, every card but
follow ups goes to the escalation owner.

## Sorting

Tap a column's name (Marc, Dec 26: "sort by days, source, purchase type, buyer"); again reverses it. Blanks stay last. On a
phone it's the Sort by box. The address keeps the sort, and it carries over to the other tiles. Buyer comes from Kintone,
the uploaded list or Deal Jacket Closing.

## Title alerts from NextGear (Dec 25)
A "Negotiable / Non-Negotiable Title Alert" email sets the car's Title Status to PROBLEM, adds NextGear's reason as a
dated note and puts the car on one card, "Fix N titles NextGear sent back", for whoever has Titles, due in 7 days. A car
that isn't on Titles goes to the Inbox for a person instead. Code: `jimmy/automail.py`.
