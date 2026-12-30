# Forwarded invoices, estimates and statements

Marc (Dec 14): "we get people texting us images with invoices, emails with invoices and statements, bill.com has some ... it would be [filed] to the car." Code: `jimmy/bills.py`. Screenshots: `screenshots/bills/` (`python -m jimmy.bills_mock /tmp/shots [paper.jpg]`).

## How a bill gets to Jimmy
- **Text** a photo or screenshot to (717) 899-9707.
- **Email** it (PDF or photo attached) to Jimmy's inbound address (Postmark, `/email/inbound`).
- **Upload** it on the dashboard: Office > Invoices.
- **Vendors: "Send final invoice" on the car's card** on their Jimmy page (photo or PDF). It's tied to that car and that vendor, so Jimmy doesn't ask which vendor; a one-car paper is filed to that car even with no stock number written (a different car's stock or VIN written on it goes to a person). The card stays on their page until the invoice is in. Same duplicate checks and Bill.com send as everything else.
- **Bill.com (later):** call `bills.ingest(j, snap, source="billcom", blob=..., ctype=...)` with the bill's file. Same reading, matching and duplicate checks.

**Jimmy asks which vendor it's from** when it's handwritten or has no name he can read (Marc, Dec 14: Jimmy Shine wrote its bill on a Mahorsky Group pad, so the letterhead is never trusted). The reply to the text or email says what the paper is ("Got the invoice ($2,925.00, 9 cars). Which vendor is it from? The paper says Mahorsky Group, but that may be someone else's pad.") and nothing is filed until it's answered. Answer any of three ways: reply with the name (or YES when the printed name is one of our vendors), on the "Which vendor is this invoice from?" card at the top of the sender's list, or on the paper's page. The upload form asks for the vendor up front. Not asked: a vendor sending its own bill (the sender is the vendor) and Bill.com (names the vendor). A name not on the Vendors tab is accepted and noted on the paper. The question waits 48 hours for a text answer; after that the card and the page still work. In read-only mode the text is held like every reply, so the card and Office > Invoices are where it gets answered.

Anyone can forward: team members, vendors, and unknown numbers (an unknown sender's paper is kept, Marc gets an alert, and anything Jimmy can't match goes to the owner Jimmy escalates to).

## The stock number typed with it (Marc, Dec 28)
"They will text or email stock numbers with receipts attached." The stock number (or VIN ending) typed in the text, or in the email's subject or body, is the car. Any vendor's receipt; `bills.said_cars`.
- Only the sender's own words count, not the email they forwarded, and only a whole number that is exactly one of our cars'. Prices, years, phone numbers and pieces of order numbers don't count.
- It's for a one-car paper. Two stock numbers, or a paper that shows another make, year or stock number: a person picks, with those cars offered first.
- "NAPA 301458" also works as the answer to "Which vendor is it from?".
- Papers already waiting are checked again on every sync (`bills.recheck`), so ones kept before this change file themselves if their message or subject says the car. A line a person took off a car is left alone.
- A paper with no lines read now has a box for the car and the amount, and a Not our car button.

## The receipt becomes a cost, with the vendor picked (Marc, Dec 29)
"I don't want Jimmy just to file it to the car. I want the number of the receipt added as a cost and the vendor selected." Code: `costs.from_doc`, `bills.vendor_shown`. Any invoice or receipt filed to a car, paid or not.
- **Amount:** the receipt's total, tax included. Can't be read: Jimmy asks the sender, and a reply like "$84.17" adds it. The paper's page has an Amount box too.
- **Two readers (Marc, Dec 29: "AI and OCR ... ideally a combination"):** Claude reads the receipt, then OCR (`jimmy/ocr.py`, runs on our own server) reads it separately. On a printed receipt the total has to be one of the amounts OCR found. If not, Claude looks again with OCR's text; if they still disagree, no cost is added and nothing goes to Bill.com until the sender (or Billing on the paper's page) gives the amount. Handwriting, and pictures OCR finds no amounts on, go by Claude alone. Each check is logged as `receipt_ocr`.
- **Vendor:** the one typed in the message, else the name on a printed receipt from a team member (matched to the Vendors tab when it's there). Jimmy still asks when the bill is handwritten (it may be someone else's pad), no name can be read, or the sender isn't on our lists.
- **Type:** the vendor's recon step on the car, else the one kind of work that vendor does, else what the receipt says it was for.
- **Paid by:** what the receipt shows. Paid, but it doesn't say how: credit card, with a note on the cost. Not paid: Vendor bill, and it goes to Bill.com as before. Billing changing Paid / Not paid moves the cost to the right box.
- **Never twice:** one cost per line. If the car already has a typed cost for the same amount, Jimmy doesn't add it and says so; it waits on the Costs page. "Wrong car" takes the cost off; a cost a person voided stays off.
- **Cost review:** a step whose bill is already a cost no longer counts its estimate on top.
- Receipts from Dec 29 on are caught up on every sync. Older ones wait on the Costs page.

## eBay and Amazon (Marc, Dec 28)
"We need to add eBay and Amazon as a parts vendor." Code: `jimmy/stores.py`. They are stores, not on the Vendors tab, so they never get texts, a welcome email, the agreement or insurance reminders.
- Jimmy doesn't ask which vendor: the store's name on its own order page is the store.
- Orders count as already paid by credit card, so they never go to Bill.com. Once the car is known, the order is a **Parts** cost on it, at the order total, with the order as the receipt. Billing can still press "It's not paid".
- No stock number sent: Jimmy asks the sender for it, and a reply with the number files it. Billing also sees it on the Costs page, with a button for each car it could fit (same make and model, a year the part fits, not sold).
- eBay's or Amazon's own order email, forwarded with nothing attached, is kept as a PDF and read the same way. Refunds, offers, shipping notes with no total and emails with several orders go to the Inbox.

## What Jimmy does
1. Keeps the original file (B2, `bills/<yyyy-mm>/<sha256>.<ext>`) and its SHA-256.
2. Claude reads it once (`brain.read_bill`): invoice / estimate / statement, the name printed on the paper (kept, but only a hint), number, date, total, and one line per car (year, make, model, the stock number or VIN characters written, amount). Crossed-out values: the rewritten value. A number at the top that equals the sum of the lines is the total, not an invoice number.
3. Asks which vendor it's from (above), then runs the duplicate checks with that vendor.
4. Matches each line to a car (`match_line`):
   - written ID = stock number, or the end of the VIN → filed, unless the year disagrees;
   - handwriting slips (S/5, O/0, I/1, B/8, Z/2, G/6) → filed only when year and make agree too;
   - one character off, an unreadable line, no amount, or only year/make/model → **a person picks** (Jimmy shows its best guesses).
5. Filed lines show on the car page under **Invoices and bills**, each with a thumbnail of the paper. If that vendor has a recon step on the car, an invoice puts the amount and Bill Status "Received" on the step (only when Jimmy is live).
6. Lines Jimmy couldn't match put **one to-do** at the top of the sender's Jimmy list ("Match 1 car on the Jimmy Shine invoice"), with the picture. If a vendor sent it, the to-do goes to that vendor's step manager; otherwise to the escalation owner.
   **No stock number or VIN** (Marc, Dec 17): if any line still waiting has no stock number or VIN written on it, or Jimmy couldn't read any cars at all, the whole paper goes to the **billing team** instead: everyone with the Billing role (any location) gets the same needs-attention card ("No stock # or VIN: ..."), and the first one to sort it clears it for all. It also sits at the top of the Costs page ("Bills with no stock # or VIN") so billing works one list. If nobody has the Billing role yet, the usual routing above applies. Jimmy still asks which vendor first.
7. Money that doesn't fit the estimate is flagged for the step's manager (to-do + Office > Invoices): billed over the approved estimate, or no approved estimate. **Jimmy never approves a bill.**

## On to Bill.com (Marc, Dec 15)
Vendors email final invoices to **jimmy@glensideauto.com** (or text a photo) instead of info@glensideauto.com. Once a paper is an **invoice** and its **vendor is named**, Jimmy emails the original file to Glenside's Bill.com inbox (**glenside@bill.com**, set in Settings > Vendors > Bill.com). Code: `jimmy/billcom.py`.
- **Off until an owner turns it on** (Settings > Vendors > Bill.com). While off, invoices wait; "Send them now" sends the waiting ones. When on it sends even in read-only or test mode (the address was picked by an owner, like the auction sheet).
- **Never twice:** one send per file (SHA-256, unique in `billcom_sends`), and one per vendor + invoice number + total. A paper bills.py calls a duplicate never goes. Same number with a different total is held: an owner or manager presses **Send to Bill.com** on the paper's page if it's a real revised invoice.
- **Not sent:** estimates, statements, papers still asking "which vendor?", invoices with a line held as a possible duplicate (it goes once a person files or skips that line), papers whose lines were all left off our cars, and anything that came from Bill.com.
- **Shown:** "Sent to Bill.com" with the time on the paper's page, in Office > Invoices and on the car page. Logged as `billcom_sent`, `billcom_held`, `billcom_skipped`, `billcom_failed` (a failed send alerts Marc and can be sent again), `billcom_settings`.
- A team member who forwards an invoice gets "Sent to Bill.com" in Jimmy's reply. Jimmy never approves a bill: Bill.com's own approval still applies, and over-estimate flags stay on the step manager's list.

## Never twice
| Case | Result |
| --- | --- |
| Same file again (same SHA-256) | "Already have this one", nothing filed |
| Same vendor + invoice number (+ same total) | Duplicate, nothing filed |
| No number, but same vendor + total + same cars and amounts | Duplicate (another photo of the same sheet) |
| Same number, different total | Treated as a revised copy, noted on the paper |
| A line for a car that already has that vendor + amount from another paper | Held as "possible duplicate"; a person presses File anyway or skips it |
| Statement | Kept and listed with which invoices Jimmy has; never added to a car's cost |

## Read-only mode
Forwarded bills are still read and kept (Jimmy's own database only). Nothing is written to Kintone and replies are held like every other message.

## Logged
`bill_received`, `bill_read`, `bill_vendor_asked`, `bill_vendor_set`, `bill_line_filed`, `bill_line_review`, `bill_duplicate`, `bill_statement`, `bill_over_estimate`, `bill_line_action`, `bill_line_unfiled`, `bill_doc_done`, `bill_flag_seen`. Times show in Eastern.

## My calls (easy to change)
- Unmatched lines go to whoever sent the paper if they're on the Team tab (Marc: "possibly whoever uploaded it").
- The to-do sits at the top of the list, like a teammate's @ask.
- Staff who forward a bill see it and its amounts even though staff normally see no prices.
- Estimates forwarded by the team go for approval like the vendor's own (Marc, Dec 29), unless the step already has an approved estimate or the same amount is already in.
- An estimate and the invoice for the same amount aren't duplicates of each other.
- Files that aren't bills: docs/papers.md.


## Paid or not (Marc, Dec 17)

"Will it recognize an invoice that has been paid vs not? If it's not paid we can have it forward to Bill.com for payment."

- Jimmy reads it off the paper: a PAID stamp or "paid" written on it, a balance due of $0.00, a payment line (card, check, cash) or a store receipt means **paid**. A bill that asks for money, or says nothing about payment, is **not paid** (a normal bill). Mixed signals, like a PAID stamp with a balance still due or a deposit only, mean **can't tell**.
- **Not paid:** goes to Bill.com as before.
- **Paid:** never goes to Bill.com. Each car line becomes a cost line, with the invoice as the receipt. Paid by card goes in Credit card; check or cash goes in Cash / check. Otherwise it waits on the Costs page under "Forwarded receipts to add" with Paid by already picked.
- **Can't tell:** held. Everyone with the Billing role gets a "Paid or not?" card with two buttons: "Not paid: send to Bill.com" or "Already paid". If nobody has Billing, the card goes to whoever has the paper, else the escalation owner.
- Billing, managers and owners can change it on the paper's page ("It's already paid" / "It's not paid"). A person's answer always wins over Jimmy's reading, and it's logged (bill_paid_set). Papers from before this change count as not paid.
