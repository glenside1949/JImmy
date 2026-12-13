# Thursday auction sheet email

Marc, Dec 13: "Thursday night at 8 PM, I would like this list recreated and emailed" (last week's
`12-11-26 Auction Sheet.pdf`).

**When:** every sale-cutoff day (Thursday) at 8 PM Eastern, once per sale. The 15-minute
`jimmy-reports` cron sends it (the hourly run also checks); a late run still sends until midnight.

**What:** an email with the sheet as a PDF (`MM-DD-YY Auction Sheet.pdf`, letter, header on every
page) and the same table in the email itself. Each Stock Number links to the car's dashboard page.

**Who:** owners by default (Team tab owners with an email, plus `JIMMY_OWNER_EMAILS`). Owners change
the list on the dashboard page **Auction sheet** (`/dashboard/auction-sheet`, owners only). The people
on that list get it directly: test mode and the pilot allow-list don't reroute it. A box on the page
decides whether it goes out while Jimmy is still read-only (on by default; it only reads).

**Columns:** Run #, DAYS, IN STOCK, CR, YEAR, MAKE, MODEL & TRIM, Miles, Stock Number, Source, Buyer,
PAID, Date We Paid, ARB, Total Recon, Estimates, Principal, Floor, Title Status, Sold Price (blank).

- DAYS = sale date minus In Stock.
- CR, PAID, Date We Paid, ARB, Total Recon, Estimates, Principal, Title Status come from the Inventory
  field with that name. Jimmy finds each by name; owners can pick the right field under "Where each
  column comes from" on the page. Total Recon and Estimates fall back to Jimmy's own recon numbers
  when there's no such field.
- Floor = PAID - ARB + Total Recon + Estimates (checked against all 122 rows of the 12/11 sheet).

**Which cars:** IN STOCK and PENDING cars whose Target Run Date is this sale or an earlier one, plus
cars with no Target Run Date. Cars aimed at a later sale are left off. Order: grouped by make in the
12/11 sheet's order (Cadillac, Buick, GMC, Chevrolet, Ford, Ram, Jeep...), then model.

The dashboard page also has "Download the PDF", "Next week's sale" and "Email this sheet to me now".
