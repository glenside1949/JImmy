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
