# Auction results email

Marc, Dec 22: "After the sale we want an email sent like this once all the data is in", with his Kintone export of the 12 cars
sold on 12/22. Code: `jimmy/auctionresults.py`. Page: **Reports > Auction results** (`/dashboard/auction-results`, owners only).

**What:** the cars that sold, in Marc's 24 columns and order, with averages (Days, Total Recon, Estimates) and totals (Estimated
Profit, PAAR) above the headings. The same table is attached as `MM-DD-YY Auction Results.xlsx`. Below it: cars still missing a
result, pending cars, cars that didn't sell and why, and cars whose Floor differs from Kintone's.

**When:** once every car on the run has a result, checked every 15 minutes from noon on sale day. A result is: Sold with a sold
date, sold price and purchase price; Pending; no-sale (Kintone's N/S date is this sale, or marked on the page); pulled; or moved
to another sale. If some cars never get one, it goes out at 10 AM the day after the sale and names them. When the rest come in
within 7 days, one complete copy follows. Never more than two emails a sale.

A car that sold at a later sale is a no-sale here ("No-sale, sold Tue 12/29") and counts only in the sale it sold at. One sold between the two sales (OVE) still counts here.

**Missing cars:** from 3 PM on sale day they are one item on the list of the owner who follows up pending and sold cars (no
texts). The page has a No-sale button per car and one for all the rest. A car Manheim's Sales file says sold is never swept up by
that button. The marks stay in Jimmy; Kintone's N/S isn't changed.

**Who:** every owner on the People page (Marc, Dec 22), starting with the Tue 12/29 sale. Owners can change the list or turn it
off in Settings > Auction sheet & Ask Jimmy. Like the auction sheet, it goes straight to the people on the list, past test mode.

**Numbers:** Total Recon, Estimates and Floor are the Cost review's, the same as the auction sheet. Estimated Profit = Sold Price
- Floor. Days, PAAR, MMR, N/S, Sold To and the rest are read from Kintone's own fields by name. PAAR on Marc's 12 cars is Sold
Price - Purchase Price - $1,382, but Jimmy reads Kintone's field and never works it out.

**Checked:** all 288 cells of Marc's 12/22 spreadsheet, plus its averages and totals, fed through the same code. The live Kintone
read (`RealKintone.sale_cars`) is only tested against a stand-in.

## Training video

`/training/auctionresults` (2½ minutes), shown at the top of the page and in the owners' Help. Remake it with `scripts/training-video/pages.py auctionresults`.
