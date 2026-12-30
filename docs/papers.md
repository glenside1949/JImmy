# Every file sent to Jimmy is read and applied

Marc (Dec 29): "All files sent in to Jimmy via text or email should be read and applied. The goal is not just attach it to the car, but it's to actually put the cost on the car or whatever it says." Code: `jimmy/papers.py`, with `jimmy/bills.py` for bills.

| File | What Jimmy does |
| --- | --- |
| Receipt, vendor invoice, transport bill, photo of a handwritten bill | A cost on each car, with the vendor (docs/bills.md). Handwritten: asks which vendor |
| Estimate | Filed, and sent for approval when that vendor has open work on the car and nothing is approved yet. Never a cost |
| Statement | Checked against the invoices Jimmy has. Never a cost |
| Buyer's order, bill of sale for a car we bought | The car's Buyer's order box. Fills the purchase price when it's blank. Never a cost, never Bill.com |
| Title | The car's Title box. Doesn't change the title status |
| Condition report, Carfax (PDF) | Read into the car like one in the Drive folder. A second condition report goes to a person: it may be the one for our sale |
| Payment receipt or remittance | Deal Jacket Closing, when an owner or Billing sends it |
| Photo of a check Glenside wrote | With the stock number typed or written, and the payee, amount and what it was for clear: a cost on the car, paid by check. Otherwise the Inbox card has the cost filled in, ready to confirm. A check to Glenside is a payment paper |
| Manheim or NextGear report (Excel, CSV) by email | Filed like its upload page, when an owner or Billing sends it |
| Insurance certificate | The vendor's insurance and expiry date. A vendor can only send its own |
| Arbitration paper | Sales ARB or Purchase ARB through the Inbox (docs/mail-desk.md) |
| Word, Excel, CSV, text file or an email attached to an email | Opened, and what's inside is read like any other paper |
| Car photos from the team, gate passes, anything else | The Inbox, where Claude now reads the picture or PDF itself, not only its name |

## Only what's clear
- The car comes from the paper's VIN or stock number, or the stock number typed with it. A full VIN has to match exactly. If the message and the paper disagree, or neither names a car, Jimmy asks and a reply with the stock number applies it (48 hours). It's in the Inbox too, and the answer clears it there.
- A plain receipt with no car on it is asked about the same way, for any vendor. Sending the same file again with the stock number works too.
- Papers from people not on our lists are never applied without a person.
- What we paid for a car and payment papers can only be opened by Owners, Billing and whoever sent them.
- A signature's logo next to a real paper is ignored.
- Logged: `paper_applied`, `paper_car_asked`, `paper_not_applied`, `paper_apply_failed`, `paper_open_failed`, `paper_price_differs`.

## Files from before Dec 30
Marc (Dec 30): "can you scan the inbox with the new read feature?" ... "And old texts". Code: `jimmy/oldfiles.py`, page: Office > Inbox > Old files (Owners).

- **What he looks at:** photos and PDFs that came by text or email before Dec 30, 6:25 AM ET: files on Inbox emails (old emails brought in from a mailbox file too), papers that weren't bills, bills still waiting for a vendor's name, and invoices filed to a car since costs moved to Jimmy that have no cost. The same file counts once.
- **Reading:** 60 files each hour, newest first, up to 400. After that an owner presses "Read the ones left now". Reading changes nothing.
- **Adding:** the page shows how many are ready to add, already in Jimmy, left for a person (and why) and with nothing to add. An owner presses "Add the ticked ones". Each file is checked again first.
- **A cost only when it's plain:** the car, vendor, amount and type are clear, the paper is dated on or after the day costs moved to Jimmy, and that amount, that paper or that step's bill isn't there already.
- **Never by itself:** Bill.com (an old bill may be paid; an owner or manager can press Send on its page), texts, questions, to-do cards, approvals from old estimates, payments on a sale, car moves. Papers from people not on our lists aren't read.
- The Inbox email stays open, with a note of what was added.
- Logged: `old_files_found`, `old_file_applied`, `old_file_not_applied`, `old_file_read_failed`, `old_file_judge_failed`, `old_file_failed`.
