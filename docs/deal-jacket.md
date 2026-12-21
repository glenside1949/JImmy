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
| Kintone sold-cars export (Stock Number, VIN, Sold Price, Owed, Unapplied Funds ...) | New sales added; Owed $0 cars come in paid ("Paid before Jimmy"). Again later: blanks filled, new notes added, cars Kintone now shows at $0 closed, unapplied funds Kintone no longer shows cleared. |
| Manheim "Seller Payment Remittance Detail with Pricing" CSV | Read directly. Each car's Sub-Total is a payment (AR Deduct = Manheim kept money for something else; noted). Matched by VIN and sold date. Payment # + invoice # make a line unique, so overlapping reports never double count. Arbitration rows for cars not on the list go under "Arbitration money from Manheim". |
| Manheim Sales export / NextGear Exportable Inventory | Handed to Auction & NextGear. Sales not on the list are added; Buyer withdrew = undone sale (off the list). Rows show "still on NextGear" / "off NextGear (paid off)". |
| Anything else (PDF, photo, CSV, Excel) | Claude reads each car's payment line; matched by VIN (full or last 6-8) or stock; unmatched lines wait under "Needs a car". |

The same file twice is refused. The same amount for the same car within 7 days is counted once.

## By hand (car's page)

Record a payment (ETF, check ...), Paid in full, Unapplied funds used or withdrawn at NextGear, Change what we expect (price
adjustment, with why), notes, Void a payment.
