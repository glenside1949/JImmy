# Small recon costs (Dec 17)

Marc: "Ideally everything is from a vendor and approved. That doesn't happen on a lot of little costs ... I need a way to add those costs and catalog them as any vendor type and then add: credit card."

**Cutoff:** costs through Thu Dec 17, 2026 stay in Kintone. From Fri Dec 18 every cost is entered in Jimmy, never typed into Kintone's Vehicle Costing boxes. (Setting key `setting:costs_start`, default 2026-12-18.)

## A cost line

Car, Type (Transport, Parts, Service, Body, PDR, Detail, Other), Paid by (Credit card, Vendor bill, Cash / check), Paid to, Amount, Receipt date, What it was for, Receipt (photo or PDF, required for credit card), who added it and when.

## Where to add one

- **Car page > Costs > Add a cost.** People who can edit costs, opening the car from their own list.
- **Costs page:** dashboard Cars > Costs, or the "Costs" link at the bottom of the person's own list (`/t/<code>/costs`). Six-row quick entry for a stack of receipts. A receipt for several cars: one row per car, attach it once, tick "same receipt as the row above".
- **Forwarded receipts:** anything texted to (717) 899-9707 or emailed to jimmy@glensideauto.com since the cutoff, filed to a car and not part of a vendor's recon step, is listed on the Costs page with one button to add it as a cost.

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
