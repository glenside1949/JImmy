# Manheim and NextGear daily files (Dec 17)

Marc: "I want to upload daily manheim remittence statements and nextgear files starting 1/1." Then: "We would need it
to show the last date in the system. I would then use this nextgear report to update PRINCIPAL on the car. It would
then flag any car not in inventory to be paid off." And: "I want this as a task daily Monday - Friday."

## Where

Dashboard **Office > Auction & NextGear** (`/dashboard/statements`). Owners and Billing. Drop both files at once; Jimmy
tells them apart by their columns. Code: `jimmy/statements.py`.

## Manheim: the Sales export (CSV)

- One row per sale (VIN + sale date and time). A car re-run after an undone sale has two sales.
- Rows with no sale date only carry extra charges for a VIN; they're added to that VIN's latest sale on the file.
- Exports cover a date range and overlap. A sale already in Jimmy is updated with the newest values (PAID/UNPAID,
  balances, arbitration, title), never added twice. Each change is logged (`manheim_sale_changed`).
- The page and the daily to-do show **the latest sale date in Jimmy**, so the next export starts there.
- Arbitration status: `Buyer withdrew` = undone sale (`statement_undone_sale` event), `Buyer bought` = buyer kept it
  (`statement_arbitration`). Lists on the page: Pay off NextGear, Manheim unpaid, Manheim arbitrations.

## One upload marks the cars sold (Dec 29)

Rob asked whether he can stop typing each sale into Kintone at 2 PM; Marc: "Yes", have it ready for the January 8 sale. Code:
`jimmy/marksold.py`, tests `tests/test_marksold.py`.

- After the file is filed, each car on it goes to SOLD in Kintone with **Sold Date** and **Sold Price** (the file's Sale price, before
  fees), and **Sold To** (Manheim, or OVE) when that's blank and the field has that choice. Checked first on December: all 61 sales on both a
  Kintone export and the Manheim files had the same date and amount.
- **Export after the sale is over**, evening OVE sales included; a sale that isn't on the file yet is marked by the next one.
- **Old files change nothing**: only sales from January 1, 2027 on (`START`) and at most 14 days old (`DAYS`).
- Only a car In stock or Pending, matched by whole VIN, and only the VIN's newest sale. A resale is its own sale.
- **Undone**: "Buyer withdrew", or a Sales ARB claim that says so, is never marked. "In progress" and "Buyer bought" are sales. A sale
  undone after it was marked still needs the **Car came back** form.
- **What a person typed wins**: a car already Sold isn't changed; a blank date or price is filled in; a different price is listed.
- **Each sale is used once**: a car put back in stock stays there though later files still list the sale.
- **Listed on the page with the reason**, never guessed: VIN not in Kintone, two open cars with one VIN, Voided or blank status, no price,
  bought after the sale, still Sold from an earlier sale. **Check again** retries them.
- Whoever may upload (Owners, Billing) sets it off; the car's history says "Jimmy (Manheim file from ...)". Nobody is texted. Off in read-only
  mode. After 3 refusals in a row Jimmy stops asking Kintone; Check again picks it up.

## NextGear: the Exportable Inventory (Excel)

- Each report is kept; the newest Date Run is "current".
- **Principal**: written into the Inventory field the auction sheet uses for Principal (Settings > Auction sheet
  picks it) when it differs, for cars not sold. Read-only mode writes nothing; the first hourly run after Go live
  catches up. Logged as `ng_principal_written`.
- **Pay off NextGear**: a car on the current report whose Kintone car is SOLD, or that isn't in Kintone, is listed,
  Manheim-PAID cars first, with NextGear's status and due date.

## Daily task (Mon to Fri)

"Upload today's Manheim and NextGear files" sits on the uploader's to-do list until all four files are in (Manheim
Sales and Payment History, NextGear Exportable Inventory and Disbursement Detail; an empty one counts), or someone taps **No files today** (holidays). Not done by 11 AM ET: urgent, plus one text (live mode only). Who: Settings >
Auction sheet & Ask Jimmy > Daily upload; nobody ticked = everyone with the Billing role.

## Who sees money

Owners: car page card "Manheim and NextGear", and Ask Jimmy over `manheim_sales`, `ng_units`, `stmt_files`
(owner-only tables; `statement*` events are hidden from `events_team`). Billing: the upload page. Nobody else.

## Safety

Same file (bytes) twice is refused; the same NextGear Date Run twice is refused. Original files are kept
(`statements/` in photo storage). Works in read-only mode.

## Every column, on the car (Dec 22)

Marc: "we need all of the rest of the fields added on the car record in a section at the bottom that is minimized unless
you click it", then "if a car sells, then gets arbitrated, we get it back, then we sell it again. I would like the section
to be like a table that shows multiple sales."

- The same upload also keeps all 35 columns of the Manheim Sales export in `manheim_report` (`jimmy/salesreport.py`),
  one row per VIN + sale date and time. A line with only a charge and no sale is kept as "Charge only". Files uploaded
  before this are read once from the kept originals.
- Car page, last section, closed until tapped: **Manheim sales report**. One line per sale, newest first, then every
  field side by side per sale. Also on the car's Deal Jacket Closing page, because a sold car leaves Kintone's open list.
- Status: **Undone** ("Buyer withdrew", or a Sales ARB claim within 3 days of the sale with the car back), **Resold**
  (the sale after an undone one), **Sold**; plus "in arbitration" or "buyer kept it". The Sales ARB claim is linked.
- Found by VIN, so a car that comes back under a new Kintone record keeps its earlier sales.
- Owners and Billing. Ask Jimmy: Owners only.

## NextGear receipts by email (Dec 25)
NextGear's payment receipt emails are read without a person (`jimmy/automail.py`, docs/mail-desk.md). A car whose payments
since the last report cover its principal leaves **Pay off NextGear** and shows under **Paid, waiting to drop off
NextGear** until a later report no longer has it. A part payment (curtailment) only shows on the car. Principal still
comes from the NextGear report, never from an email.

## Manheim's nightly report email, loaded with no person (Dec 26)
Marc: "I have manheim sending a report directly to jimmy@ each night ... there is a link to a CSV that needs to be downloaded
then uploaded to Jimmy. Can the system do that?" Code: `jimmy/mhlink.py`, table `mh_links`.

- donotreply@manheim.com, "Click the link/s below to access the [...] report", with a link named `Payment_History.csv`. Jimmy
  downloads every link named like a report file (.csv, .xlsx) and files it as if someone had uploaded it here. The Payment
  History is read as Excel or CSV. The day's to-do then no longer asks for it.
- **Nothing counts twice**: the emails overlap, and a payment # + invoice # + car already in is skipped. The same file again
  still counts as today's.
- **Addresses**: manheim.com and coxautoinc.com are trusted. Any other address waits, with nothing downloaded, until an Owner
  presses "Yes, download from there" on this page (once per address). Only https, never a private network address.
- **Checked before anything is recorded**: our account number, the columns, a readable date, payment number and amount on every
  payment line, and deposits still shown as minus amounts. Manheim says it will change this report's column names, order and
  subtotals. The new names from its column mapping file (Sept 2026) are already in `paymatch.RENAMED`; any other layout Jimmy doesn't know records nothing and goes to the Inbox with "Needs a person" and the columns that came.
  Then add the new names to `paymatch.RENAMED`. The Seller Payment Remittance Detail gets new names too; its reader
  (`dealjacket.is_remittance`) doesn't know them yet.
- A failed download is tried again every hour, 6 times in all, then goes to a person.
- The link opens the report without a sign-in, so it's never logged or shown, and it's deleted once the file is in.

## Office > Manheim payments: the running sheet (Dec 26)
Marc: "I would like to keep a running spreadsheet style of all of the manheim payments and charges by day in the platform", "I also
want that file to be searchable". Code: `jimmy/mhsheet.py`, table `mh_lines`. Owners and Billing.

- Every line of every Payment History, with or without a car, newest day first with a total per day, or Day totals (one row a day).
- **Overlap**: a line is the same when date, payment #, invoice #, VIN and both amounts match. If one file has two equal lines
  (two $95 charges on one check), two are kept; loading those days again adds nothing. Order doesn't matter.
- Filled from `paymatch.upload`, so either upload page, this page and the nightly email all feed it. Files from before the page
  existed are read once from the kept originals.
- Search: several words must all match. `12/21` is a date, an amount with `$`, a comma or cents is an amount.
- "NextGear paid Manheim" = the Floor plan charges, for cars we bought. Manheim's sale fees aren't lines on this file: deposits
  come with them already taken out.
