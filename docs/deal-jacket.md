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

| Manheim **Payment History** (Excel or CSV; by itself from Manheim's nightly email, docs/statements.md) | Credits go on the car's sale by VIN, whatever the sale date. A small credit that isn't the sale's money is kept on the car as other money. Charges (our checks, floor plan purchases) are kept, never counted. |
| NextGear **Disbursement Detail** (Excel) | Unapplied funds sent to our bank (one total, no VINs) and floor plan advances. Never sale money. |

The same file twice is refused. The same amount for the same car within 7 days is counted once.

## By hand (car's page)

Record a payment (ETF, check ...), Paid in full, Unapplied funds used or withdrawn at NextGear, Change what we expect (price
adjustment, with why), notes, Void a payment.

## The "Owed" export (Dec 21)

A stock number is the end of the VIN, so once Manheim's Sales file has a car sold within 3 days whose VIN ends that way, the row is that
sale: it gets the VIN, or, when the sale is already on the list, the second copy goes to Removed (Put back undoes it). Stock numbers only, no VINs. Expected = Net Sold For; whatever Kintone already shows as paid (Net Sold For - Owed:
floor plan payoff, ETF/check) comes in as one "Paid before Jimmy (Kintone)" payment, so owed matches Kintone. Title
Status shows in the Title column (red on an owed car when not VALIDATED/YES). A car is the same sale on both kinds of
list when the VINs match, or, when either list has no VIN, the stock number matches with sold dates within 10 days.

## Sold, returned, sold again (Dec 22)

Each sale is its own deal jacket. The undone sale owes nothing and leaves the list; the resale is added with its own
expected amount, even a week later. A Kintone row is paired with the Manheim sale closest to its sold date. A Manheim
remittance line for the undone sale's date never counts toward the resale (it goes under arbitration money, or
"Needs a car").

## Matching a sale's money, every week (Dec 22)

Marc: "Ideally between these two reports they equal the money due from the sale import. These payments might also be from
previous sales where the title was held up so they should be put on all cars", and "a process, not a one time thing".
Then: "At the top of the deal jacket closing should be a tile of each sale that has an open amount due. It would show sale
date, cars sold, amount due from sale." Code: `jimmy/paymatch.py`. Each tile filters the list on the same page to that
sale (`?sale=YYYY-MM-DD`). A tile goes away once the sale is fully paid. Undone and removed sales don't count. "On file"
instead of "sold" means only Kintone's Owed cars are in Jimmy for that day, not the whole sale.

**What Manheim owes** (Marc, Dec 30: Jimmy said $971,275, Manheim's site $224,460). The main number, and the big number on each
sale's tile, is only the open cars Manheim's newest Sales file says are UNPAID. The rest is shown apart: Manheim paid NextGear
(waiting for a newer NextGear inventory), Manheim says it paid us (waiting for the Payment History), and cars on no Manheim file.
On his 12/1 to 12/30 file: 16 of 67 cars, $201,475. Sales from before the file starts aren't in it, so Manheim's own total can be higher.

1. After the auction and each weekday: upload the Manheim Sales export, Manheim Payment History, NextGear Exportable
   Inventory, and NextGear Disbursement Detail (even an empty one). Either upload box takes all of them. The daily to-do
   asks for all four and says which date to export from. Overlap is fine.
2. Each payment lands on its car's sale, old sales too, and shows on the car page. A sale stays open until it's $0.
3. A sale's list shows due = paid to us + paid to NextGear + still due, and why each car waits
   (title absent, still on NextGear, payment report not uploaded ...).

Floored cars: Manheim pays NextGear, and no report lists it by car. On the Sales export they have no Sell fee (true for
every floored car and no cash car in the December files). Jimmy settles one as "paid to NextGear" once Manheim shows it
PAID and a NextGear inventory run after the sale day no longer has it. The note says it was worked out; a real payment
line replaces it; voiding it keeps the sale open. A car from Kintone's Owed list settles the same way once a NextGear inventory
run after the day that list came in no longer has it (Dec 30; before, those stayed due for good). A car from that list also closes
when Kintone's own numbers reach $0 (Net Sold For less check, payoff and unapplied funds), unless Manheim's file says UNPAID.

Due = Manheim's balance while unpaid, else price minus sell fee. The $37.50-type other charges are billed apart. A floored
car is due its full price, because the fee isn't on the file. "Left over" is an estimate from the last NextGear payoff.

A payment on both the Payment History and the remittance report has the same payment # and invoice #, so it counts once.

## Older sales and payments waiting for a car (Dec 29)

Marc: "We have 45 payments from Manheim not matched to a car. How can we clear them?" Every time sales are loaded, the
payments under "Needs a car" are tried again. A sale Manheim already showed PAID, more than 14 days after it ran, when its
file first came in is not added as money due. It goes on the list only when waiting money pays it (within $100), so it
arrives closed. So a whole year of sales can be uploaded: no money due, tiles or Titles to-dos come from the paid ones.
An old sale Manheim still shows UNPAID is real money due and is added.

- **Paid in parts**: lines for one car are added up ("Debit Applied" parts too), and only the ones that make up the price count.
- **Sales that were undone** (Buyer withdrew on the Sales file, or Sales ARB says the car came back): the payment is kept as
  other money and the car never looks sold and paid. Arbitration still open, or the car in stock in Kintone: it waits.
- **Other money**, cleared with no file: credits of $1,000 or less (price adjustments, mostly on cars we bought), and lines
  that name an old invoice instead of a VIN ("INV...REFNO...").
- **What's left** is for a person: Match (also finds older sales by VIN), Not sale money (ours, but not what a car sold for),
  or Not ours.
- **Older than Manheim's Sales export goes back** (Dec 30: the portal only reached Dec 1): Jimmy looks the car up in
  Kintone's sold cars, read only. Same VIN, sold within 6 days of the date on Manheim's invoice, and the money is its Net Sold
  For (within $100): the sale goes on the list, already closed (`origin` = sold). A different amount waits for a person, with
  Kintone's sale shown on the line. Kintone keeps only a car's newest sale, so the first payment on a car that came back and
  sold again is grouped as undone when Sales ARB says the buyer withdrew.
- **Grouped by what clears them**: sale not in Jimmy yet (with the dates to export), older sale Jimmy can't find, car came back, amount is different,
  probably refunds on cars we bought (another Manheim location; ours all sell at Manheim Pennsylvania), and no sale of that
  car on the files. The last two, and undone sales, have one button for the whole group; "Not sale money" lines have Put back.

## Manheim's daily payment activity email (Dec 25)
The email lists a date, words and an amount, with no VIN; the cars are behind links to account.manheim.com, which Jimmy
does not open (`jimmy/mhmail.py`). So:
- **Deposit**: matched when exactly one sold car is owed exactly that amount. Two that fit, or a deposit covering several
  cars, stays "not matched" and is tried again every hour for 21 days.
- **Floor plan charge**: tied to the one car we bought in the last 14 days at exactly that price. It's NextGear paying
  Manheim for a purchase, so it never changes what a sale is owed.
- **Nothing counts twice**: when the Payment History report is uploaded, its payments replace the email's.
- Fees, checks, credits and NextGear's "Seller Arb I/C" lines are listed, not matched.
