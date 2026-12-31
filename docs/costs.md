# Small recon costs (Dec 17)

Marc: "Ideally everything is from a vendor and approved. That doesn't happen on a lot of little costs ... I need a way to add those costs and catalog them as any vendor type and then add: credit card."

**Cutoff:** costs through Thu Dec 17, 2026 stay in Kintone. From Fri Dec 18 every cost is entered in Jimmy, never typed into Kintone's Vehicle Costing boxes. (Setting key `setting:costs_start`, default 2026-12-18.)

## A cost line

Car, Type (Transport, Parts, Service, Body, PDR, Detail, Other), Paid by (Credit card, Vendor bill, Cash / check), Paid to, Amount, Receipt date, What it was for, Receipt (photo or PDF, required for credit card), who added it and when.

## Where to add one

- **Car page > Costs > Add a cost.** People who can edit costs, opening the car from their own list.
- **Costs page:** dashboard Office > Costs, or the "Costs" link at the bottom of the person's own list (`/t/<code>/costs`). Six-row quick entry for a stack of receipts. A receipt for several cars: one row per car, attach it once, tick "same receipt as the row above".
- **Find a car's costs (Dec 30):** at the top of the Costs page, type a stock number or VIN to see every cost on that car, sold cars too, and void one. The Latest costs list only goes back 60 lines, and a sold car's page is view only.
- **By text or email:** a receipt sent with the stock number becomes a cost by itself, vendor picked (docs/bills.md, Dec 29).
- **Forwarded receipts Jimmy didn't add himself:** anything texted to (717) 899-9707 or emailed to jimmy@glensideauto.com since the cutoff, filed to a car and not part of a vendor's recon step, is listed on the Costs page with one button to add it as a cost.

## No match yet (Marc, Dec 17)

A cost typed for a stock number Kintone doesn't have is still saved, on the Costs page's **No match yet** list. Every hourly run and every Costs page view checks again and files it to the car when it shows up. "File it" fixes a typo by hand; "Not ours" voids it with that reason, so we can see when we're billed for cars that aren't ours.

Since Dec 31 (`jimmy/offlist.py`) the hourly run also looks among sold cars and cars with a blank Status in Kintone, by stock number or 6+ from the end of the VIN (sold in the last 400 days), and adds the cost there by itself, with the sold date shown. If that car already has the same amount from the same vendor, the line stays on the list as "Probably a double" for a person. Lines marked Not ours are looked up once too; the ones that are our cars get a "Put it on the car" button. Receipts and invoices (`bills.py`) match the same way, never touching a sold car's recon steps; a paper that was already waiting isn't sent to Bill.com by itself.

## Type-ahead

The stock number box suggests every car in Kintone (sold ones too, since bills come late). Paid to suggests vendors from the Vendors list, then stores already used; anything typed is still allowed.

## Who

One gate: `costs.can_edit_costs(j, person)`. Owners, Admins, Managers and anyone with the **Billing** role on Settings > People (Billing signs in to the dashboard, sees every car and its full history, and adds costs and notes, nothing else). Older Team tab roles Costs, Office, Bookkeeper or Accounting count as Billing. Vendors never see costs.

## Kintone boxes

Each line goes in one Vehicle Costing box: **Credit Card** when paid by credit card, otherwise its type's box. The car page and the Costs page show the totals per box (`costs.box_totals`). Writing them to Kintone, and loading each car's opening balance from Kintone, follows once the real field codes are confirmed.

## Safety

- Nothing is erased: a wrong line is voided with who, when and why, and stays listed crossed out.
- Same car + amount + date + paid to as another live line: saved, marked "possible duplicate" until one is voided.
- Every add and void is logged (`cost_added`, `cost_voided`); lines live in table `cost_lines` (nightly backup). Works in read-only mode.
- Monthly CSV of credit card lines for matching the card statement, and of all lines.

Screenshots: `docs/screenshots/costs/`.

## Bringing over the Kintone boxes (Dec 21)

Office > Costs > **Bring over Kintone costs** (`/dashboard/costs/kintone`, owners). For every car in stock or
pending, each Kintone Vehicle Costing box with money in it (Transport, Parts, Service, Body, PDR, Detail,
Other, Credit Card) becomes one cost line, dated the day before the cutoff, in the same box. Paid to = the
vendor field Kintone keeps next to that box (e.g. "Transport Vendor"), or "Kintone (before Jimmy)". Preview
first, then one Import button; pressing it again only picks up changes (changed amount = old line voided +
new one; vendor changed = Paid to updated). Fields are found by name and can be picked per box on the page.
Undone Sale Charges is left out. Nothing is written to Kintone; works in read-only mode. Code: jimmy/kintonecosts.py.
