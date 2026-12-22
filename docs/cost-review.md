# Cost review before each sale (Dec 21)

Marc: the day before a sale Billing looks at every car's costs, puts estimates on for what isn't billed yet, and the total
becomes the Floor on the auction sheet. Office > **Cost review** (`/dashboard/costreview`, code `jimmy/costreview.py`).
Owners, Admins and Billing only (`carmoney.can_see`).

**Cars:** the auction list's cars (`auction.cars_for`), in run number order (Kintone's Run #). Next sale is one tap away.

**Floor = purchase price - ARB credit + costs + estimates.** On Marc's Dec 21 Kintone export (50 cars) purchase + the
8 cost boxes + Estimates equals Kintone's Floor on 46; two of the others are cars a buyer returned, which points to
Undone Sale Charges (a box the export didn't have), one had a purchase arbitration, and one is unexplained. When Jimmy's Floor differs from the
Kintone "Floor" field the row says what Kintone says.

- **Purchase price:** typed in Jimmy > the field picked for PAID > Purchase Price. None (or $0) = no Floor, and "NO PRICE"
  on the auction sheet. It can be typed on the page (saved like the car page's Purchase and floor plan card).
- **Costs:** live cost lines by Kintone box. Kintone box amounts not brought over yet, or changed since, count too.
  Undone Sale Charges is read from Kintone. If none of the box fields can be read, Kintone's Total Recon is used.
- **Estimates:** typed here (table `cost_estimates`: type, amount, what for); Kintone's Estimates field, until edited or
  removed here (it counts again only if Kintone's number changes); and, only when Kintone's Estimates is blank, vendor
  work not billed yet: open steps at their approved estimate (else the vendor's), and steps finished since costs moved to
  Jimmy whose cost box is still empty. Vendor work that isn't counted is offered with "Add as an estimate".
- **The bill comes in:** a cost of the same type added after a typed estimate asks "Is this the bill?". One tap drops the
  estimate. Jimmy never drops one by itself.
- **Mark reviewed:** per car and sale (table `cost_reviews`), with the Floor at that moment. If the Floor moves, the car
  goes back to review and says what it was. Cars pulled from the run don't need a review.

Nothing is erased: edited, removed and billed estimates stay in the table, and changes are in the History log (never the
purchase price or Floor). Nothing is written to Kintone. Works in read-only mode.

**On Billing's list:** the day before the sale, #1 on every Billing person's list until all cars are reviewed. No texts.

**Auction sheet:** PAID, Total Recon, Estimates and Floor come from `costreview.figures()`, and its top line says how many
cars are reviewed. It still goes out at 8 PM when the review isn't finished. The ARB column now only uses a field that
holds numbers, never "Purchase ARB Notes" or "Purchase ARB Requested".

Video: /training/costreview (`pages.py costreview`, scenes COSTREVIEW).
