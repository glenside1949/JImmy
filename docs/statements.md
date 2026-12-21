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

## NextGear: the Exportable Inventory (Excel)

- Each report is kept; the newest Date Run is "current".
- **Principal**: written into the Inventory field the auction sheet uses for Principal (Settings > Auction sheet
  picks it) when it differs, for cars not sold. Read-only mode writes nothing; the first hourly run after Go live
  catches up. Logged as `ng_principal_written`.
- **Pay off NextGear**: a car on the current report whose Kintone car is SOLD, or that isn't in Kintone, is listed,
  Manheim-PAID cars first, with NextGear's status and due date.

## Daily task (Mon to Fri)

"Upload today's Manheim and NextGear files" sits on the uploader's to-do list until both files are in, or someone
taps **No files today** (holidays). Not done by 11 AM ET: urgent, plus one text (live mode only). Who: Settings >
Auction sheet & Ask Jimmy > Daily upload; nobody ticked = everyone with the Billing role.

## Who sees money

Owners: car page card "Manheim and NextGear", and Ask Jimmy over `manheim_sales`, `ng_units`, `stmt_files`
(owner-only tables; `statement*` events are hidden from `events_team`). Billing: the upload page. Nobody else.

## Safety

Same file (bytes) twice is refused; the same NextGear Date Run twice is refused. Original files are kept
(`statements/` in photo storage). Works in read-only mode.
