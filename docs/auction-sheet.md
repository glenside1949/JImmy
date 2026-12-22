# Thursday auction sheet email

Marc, Dec 13: "Thursday night at 8 PM, I would like this list recreated and emailed" (last week's
`12-11-26 Auction Sheet.pdf`).

**When:** every sale-cutoff day (Thursday, or the working day before a moved holiday sale) at 8 PM Eastern, once per sale. The 15-minute
`jimmy-reports` cron sends it (the hourly run also checks); a late run still sends until midnight.

**What:** an email with the sheet as a PDF (`MM-DD-YY Auction Sheet.pdf`, letter landscape, 22 cars a page, header on every
page, column widths copied from Marc's own printout, no Date We Paid) and the same table in the email itself. Each Stock Number links to the car's dashboard page.

**Who:** owners by default (Team tab owners with an email, plus `JIMMY_OWNER_EMAILS`). Owners change
the list on the dashboard page **Auction sheet** (`/dashboard/auction-sheet`, owners only). The people
on that list get it directly: test mode and the pilot allow-list don't reroute it. A box on the page
decides whether it goes out while Jimmy is still read-only (on by default; it only reads).

**Columns:** Run #, DAYS, IN STOCK, CR, YEAR, MAKE, MODEL & TRIM, Miles, Stock Number, Source, Buyer,
PAID, Date We Paid, ARB, Total Recon, Estimates, Principal, Floor, Title Status, Sold Price (blank).

- DAYS = sale date minus In Stock.
- CR, PAID, Date We Paid, ARB, Total Recon, Estimates, Principal, Title Status come from the Inventory
  field with that name. Jimmy finds each by name; owners can pick the right field under "Where each
  column comes from" on the page. PAID, Total Recon, Estimates and Floor are the Cost review's numbers since
  Dec 21 (docs/cost-review.md): a price typed in Jimmy wins, and a car with no price shows NO PRICE.
- Floor = PAID - ARB + Total Recon + Estimates (checked against all 122 rows of the 12/11 sheet).

**Run #** (Dec 22, `jimmy/runnum.py`): the Inventory field named "Run #" in Kintone. The sheet, the run list (auction list) and the
Cost review all show it and sort by it. Cars without one go last with a blank, and the pages name missing or repeated numbers. A change in Kintone shows on the next page load, or the one after (pages reuse a Kintone read for a few seconds up to 5 minutes).

**Changing the order** (`jimmy/runorder.py`): owners and managers drag a car by its handle or type its new Run #, on the run list
or the auction sheet page, computer or phone. Jimmy saves the new numbers in Kintone, so there is one order everywhere. The cars between
shift by one. Buttons: Number the cars without one, Renumber by make, and Undo after each change. A finished sale can't be changed.
Off while Jimmy is read-only.

**Which cars:** exactly the auction list's cars (`auction.cars_for`): IN STOCK and PENDING cars whose Target
Run Date is this sale (a moved holiday Friday counts as its moved day). Changed Dec 21 (Marc): the sheet used to
add cars with no Target Run Date and cars whose sale had passed, so it showed 163 cars for a 50-car sale.
A car pulled from this run stays on the sheet, with PULLED (and the reason, on screen and in the email) under
Sold Price; the top line counts them. The totals are the sum of every row shown. On sale day both pages stay on
that day's sale. Order: grouped by make in the
12/11 sheet's order (Cadillac, Buick, GMC, Chevrolet, Ford, Ram, Jeep...), then model.

The dashboard page also has "Download the PDF", "Next week's sale" and "Email this sheet to me now".
