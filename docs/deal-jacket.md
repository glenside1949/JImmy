# Deal Jacket Closing (Dec 21)

Marc: "we also need a way to track the money we're paid when we sell a car ... We will be uploading the manheim
payment receipts and the nextgear statements. [A car] would remain on this list until the owed is $0." Page name:
"Deal Jacket Closing". Unapplied funds at NextGear are NOT owed (Marc, Dec 21): shown and totalled only.

## Where

Dashboard **Office > Deal Jacket Closing** (`/dashboard/dealjacket`), one page per sale (`/dashboard/dealjacket/<id>`),
and a card on the car page. Owners and Billing. Code: `jimmy/dealjacket.py`. Tables `dj_sales`, `dj_payments`,
`dj_files` (Ask Jimmy: Owners only). Nothing is written to Kintone; works in read-only mode.

## The numbers

- **Expected** = sold price minus the auction's fees (Kintone "Owed" when the car came from the Kintone list;
  Manheim sale price minus sell fee and other charges when it came from the Manheim Sales export).
- **Received** = active payments.
- **Owed** = expected - received. NextGear unapplied funds are shown beside the car, not counted. Over $0 = on the list. $0 = closed (dated,
  logged `deal_jacket_closed`). Voiding a payment reopens it.

## Files (one upload box, Jimmy tells them apart)

| File | What happens |
| --- | --- |
| Kintone sold-cars export (Stock Number, VIN, Sold Price, Owed, Unapplied Funds ...), or the "Owed" export (Stock Number only, Net Sold For, Floorplan Payoff, Title Status, Sold/Title Notes (Diane), Owed) | New sales added; Owed $0 cars come in paid ("Paid before Jimmy"). Again later: blanks filled, new notes added, cars Kintone now shows at $0 closed, unapplied funds Kintone no longer shows cleared. |
| Manheim "Seller Payment Remittance Detail with Pricing" CSV | Read directly. Each car's Sub-Total is a payment (AR Deduct = Manheim kept money for something else; noted). Matched by VIN and sold date. Payment # + invoice # make a line unique, so overlapping reports never double count. Arbitration rows for cars not on the list go under "Arbitration money from Manheim". |
| Manheim Sales export / NextGear Exportable Inventory | Handed to Auction & NextGear. Sales not on the list are added; Buyer withdrew = undone sale (off the list). Rows show "still on NextGear" / "off NextGear (paid off)". |
| Anything else (PDF, photo, CSV, Excel) | Claude reads each car's payment line; matched by VIN (full or last 6-8) or stock; unmatched lines wait under "Needs a car". |

The same file twice is refused. The same amount for the same car within 7 days is counted once.

## By hand (car's page)

Record a payment (ETF, check ...), Paid in full, Unapplied funds used or withdrawn at NextGear, Change what we expect (price
adjustment, with why), notes, Void a payment.

## The "Owed" export (Dec 21)

Stock numbers only, no VINs. Expected = Net Sold For; whatever Kintone already shows as paid (Net Sold For - Owed:
floor plan payoff, ETF/check) comes in as one "Paid before Jimmy (Kintone)" payment, so owed matches Kintone. Title
Status shows in the Title column (red on an owed car when not VALIDATED/YES). A car is the same sale on both kinds of
list when the VINs match, or, when either list has no VIN, the stock number matches with sold dates within 10 days.

## Sold, returned, sold again (Dec 22)

Each sale is its own deal jacket. The undone sale owes nothing and leaves the list; the resale is added with its own
expected amount, even a week later. A Kintone row is paired with the Manheim sale closest to its sold date. A Manheim
remittance line for the undone sale's date never counts toward the resale (it goes under arbitration money, or
"Needs a car").
