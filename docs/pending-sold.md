# In stock, Pending, Sold (Dec 22)

Marc: Ben couldn't find how to mark a car sold, so he typed "SOLD ReTail" as its location. "It should be at the top of the
car page with notes below it", and "anything flagged as pending [or] sold should be on a list and be followed up on weekly".

Code: `jimmy/carstatus.py`. Tests: `tests/test_carstatus.py`.

## Status on the car page

* In stock, Pending, Sold, first on the page, with Team notes under it. The newest 3 notes show; older ones open with a tap,
  and a note with an open ask always shows.
* Owners and Managers change it. The rest of the team sees it. Vendors don't.
* **Sold needs a sold date and a sold amount, for everyone** (Marc, Dec 22); without both it can only be Pending. A pop-up says
  what's missing and offers "Mark it Pending instead"; the server refuses it too. Neither box is filled in for the person.
* Written straight to Kintone's **Status**, never kept only in Jimmy. Sold also fills **Sold Date** (the field the Titles page
  finds sold cars by) and **Sold Price** (`SoldPrice`, before auction fees; Kintone works out Net Sold For), in one write:
  all three or none. Not sold after all: Jimmy clears the date and price only if Jimmy put them there. If Kintone refuses, nothing changes and the message says why. Off in read-only mode.
* The Jimmy API token needs edit permission on all three fields, and the drop-down needs the choices IN STOCK, PENDING and SOLD.
* Sold: the car leaves the board, run list and vendors' lists, and its open driver moves are cancelled. Pending: an open drive to
  the auction is cancelled.
* "Sold" or "pending" typed as a location (car page, Fix car locations, text) is refused.

## Office > Pending & sold

* Every PENDING car, and every sold car with money owed or no title. Cars, money and titles come from the Titles page's rows
  (`titles.rows`: Kintone + Deal Jacket Closing). A sold car comes off by itself at owed $0 with its title in.
* A car marked sold in Jimmy that has no money on file (a retail sale) shows "No proof it's paid" until someone takes it off.
* A car set to SOLD in Kintone itself with no sold date or amount is listed too, due right away, tagged "Missing sold date" or
  "Missing sold amount". Only from Dec 22, 2026 on (`RULE_FROM`); cars with no date are found by Kintone's Updated datetime.
* Due 7 days after the last follow-up; before the first one, 7 days after it was marked or sold.
* One item on the list of whoever has the **Pending & Sold** role on People; nobody has it: an Owner named Rob, else the
  escalation owner. No texts of its own.
* Follow-ups are saved in table `sold_followups` and in the car's Team notes.

## A sold car's page (Marc, Dec 22: "The car page should never go away")

Search finds a sold car by stock number or VIN and opens its full page: history of who changed what, photos, inspections,
walkaround and arbitration videos, costs, estimates, notes, days in stock. It is view only; only team notes and the Status box
still save. Sold cars are read one at a time when their page is opened (`jimmy/soldcar.py`) and are never added to
`snapshot()`, so the board, run list and vendors' lists don't change. What the car sold for shows only to Owners and Billing.
Vendors can't open it. Walkaround videos are still deleted `CF_STREAM_KEEP_DAYS` after they were recorded (0 = never).
