# In stock, Pending, Sold, Voided (Dec 22)

Marc: Ben couldn't find how to mark a car sold, so he typed "SOLD ReTail" as its location. "It should be at the top of the
car page with notes below it", and "anything flagged as pending [or] sold should be on a list and be followed up on weekly".

Code: `jimmy/carstatus.py`. Tests: `tests/test_carstatus.py`.

## Status on the car page

* In stock, Pending, Sold, Voided, first on the page, with Team notes under it. The newest 3 notes show; older ones open with a tap,
  and a note with an open ask always shows.
* Owners and Managers change it. The rest of the team sees it. Vendors don't.
* **Sold needs a sold date and a sold amount, for everyone** (Marc, Dec 22); without both it can only be Pending. A pop-up says
  what's missing and offers "Mark it Pending instead"; the server refuses it too. Neither box is filled in for the person.
* Written straight to Kintone's **Status**, never kept only in Jimmy. Sold also fills **Sold Date** (the field the Titles page
  finds sold cars by) and **Sold Price** (`SoldPrice`, before auction fees; Kintone works out Net Sold For), in one write:
  all three or none. Marked sold by mistake: Jimmy clears the date and price only if Jimmy put them there. An undone sale always clears them (below). If Kintone refuses, nothing changes and the message says why. Off in read-only mode.
* The Jimmy API token needs edit permission on all three fields, and the drop-down needs the choices IN STOCK, PENDING, SOLD and VOIDED.
* Sold: the car leaves the board, run list and vendors' lists, and its open driver moves are cancelled. Pending: the car
  leaves the recon board (Marc, Dec 26; it still shows on the run list if it's on a run), and an open drive to the auction is cancelled.
* Auction sales don't need this by hand: the Manheim Sales file marks them (Dec 29, `jimmy/marksold.py`, docs/statements.md).
* "Sold", "pending" or "voided" typed as a location (car page, Fix car locations, text) is refused.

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

## Car came back: an undone sale (Marc, Dec 27)

Code: `jimmy/cameback.py`. Tests: `tests/test_cameback.py`. On a sold car, **In stock** opens a form. The car's Inbox card, its
Sales ARB claim and Pending & sold link to it. Owners and Managers.

* **One record per car** (Marc's SOP): the same Kintone record goes back to IN STOCK. Purchase price, in-stock date and stock number are never
  touched. Refused if another record with the VIN is in stock or pending.
* Sold Date and Sold Price are kept on the Sales ARB claim, then cleared in Kintone in the same write as the status. If Kintone
  refuses that, the status alone is written and the message says to clear them by hand.
* The claim for that sale becomes Buyer withdrew with the return date (added if there is none), plus the reason and undone sale charges if given.
* Where the car is, its next Target Run Date ("Don't know yet" puts it on Enter Target Run Dates) and the repair, as a normal recon step.
* Checks from before the return don't count: it waits for a new check-in and final check. The old ones stay on its page.
* The status goes first. If a later part fails, the message names what to do by hand. Nobody is texted.
* Not done here: the Undone Sale Charges box and a Times Run count in Kintone, re-flooring, merging old A/B records. Money owed on the undone
  sale stays with Deal Jacket Closing.
* `cameback:<car id>` in the database holds the last return; every return is in History as `car_came_back`.

**Status blank in Kintone** (Rob, Dec 28): such a car is on no list, so its page says "Status is blank in Kintone", never In stock, and offers the same form.

## Voided (Marc, Dec 22: "it was our purchase was undone")

Tests: `tests/test_voided.py`.

* A voided car leaves the board, run list, inventory, Titles and everyone's lists. It is never a sale: it's left out of cars
  bought, cars sold and days to sale. Its page stays, view only, marked Voided. Search finds it, and Pending & sold has a
  Voided view with nothing to follow up.
* Owners and Managers mark it, with an optional note, and can put it back in stock.
* Its driver moves, held notices, texts waiting for the morning and unanswered step questions are dropped, and nothing is sent.
  Teammates' own asks stay open and still name the car. A car voided in Kintone gets the same on the next hourly run.
* A floor plan still on the NextGear report stays on the pay-off list: "purchase voided: ask NextGear to void it too".
* Kintone's Status field needs the choice **VOIDED** ("Void" and "Voided" work too). Without it, Jimmy says what to add and
  changes nothing; once added, it works without a restart.
* Don't delete the Kintone record: Kintone can't bring it back, and the car then counts as gone from stock, not voided.

## A sold car's page (Marc, Dec 22: "The car page should never go away")

Search finds a sold car by stock number or VIN and opens its full page: history of who changed what, photos, inspections,
walkaround and arbitration videos, costs, estimates, notes, days in stock. It is view only; only team notes and the Status box
still save. Sold cars are read one at a time when their page is opened (`jimmy/soldcar.py`) and are never added to
`snapshot()`, so the board, run list and vendors' lists don't change. What the car sold for shows only to Owners and Billing.
Vendors can't open it. Walkaround videos are still deleted `CF_STREAM_KEEP_DAYS` after they were recorded (0 = never).
