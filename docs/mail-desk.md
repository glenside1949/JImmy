# Mail Desk (Office > Mail Desk)

Marc, Dec 19: emails about our cars that are not invoices (a car has to be picked up, cars missing at the auction
after Friday's sale, anything else) go to one place, are applied to the car, and a person checks each one, with a
prompt box to tell Jimmy what to do ("send an alert to the drivers, move it up on our to-do list"). It can be sent
to someone to approve, decide or give feedback (tagging), and it doesn't go away until it's resolved.

## What lands there
- Emails from senders not on our lists (the auction, transporters, other dealers). They no longer text an
  "unknown sender" alert.
- Emails a teammate forwards to Jimmy (Fwd:, or a quoted "Forwarded message"). The whole forward is kept.
- Vendor or team emails Jimmy couldn't fully read (before: a text to the step manager).
- Attachments that aren't an invoice, estimate or statement (gate pass, release form, photos).
- Every email while Jimmy is in read-only mode (before: dropped).
- Emails Jimmy handled itself are listed under "Jimmy handled".
- Invoices, estimates and statements still go to Office > Invoices as before. Texts never go here.
- A Postmark retry of the same Message-ID is not filed twice.

## What Jimmy does
Claude reads each email once: summary, the real sender of a forward, which of our cars (VIN and "stock #" matches
are found without Claude), cars mentioned that aren't ours, urgent or not, and up to 3 suggested asks. Urgent emails
text whoever checks the Mail Desk once (held in read-only mode).

## Working an email
On the dashboard (Owners, Managers, Billing) or from the person's own list (`/t/<code>/emails`):
- Not right? Untick wrong cars, add the right one by stock or VIN, or type what Jimmy should do instead.
- Tick a suggestion and press Do it, or type an instruction. Jimmy shows a plan ("Ask Dan Driver, due today ...",
  "Send this email to Rob ...") and runs it only after Do it. Asks go to the top of people's lists with one text;
  asks can go to people or to everyone with a role (e.g. Driver). Every ticked car gets a note.
- Send it to someone (pick a name, say what you need) or comment with @name: it's on their list until they
  answer with a comment, and the sender hears the answer by text.
- Resolved closes it. Until then it stays: To check, then In progress while anyone it was sent to or asked hasn't
  answered. The checker keeps an item on their list the whole time ("Waiting on Dan", then "Everyone answered:
  resolve ...").
- Just file it to the cars, or Not about our cars.
The car page shows "Emails about this car".

## Learning (less work for people over time)
Every email is keyed by who really wrote it (for a teammate's forward, the original sender). When a new one comes
in, Jimmy is shown how people handled that sender's earlier emails and suggests the same steps. Once a sender's
emails were handled 2 times, an owner or manager can press "Let Jimmy handle these on its own": from then on Jimmy
runs its suggestion by itself when it's sure (every car found, nothing unmatched) and lists it under Jimmy handled.
Anything else still comes to a person. "Send them to a person again" turns it off. The top of the page shows the
share of the last 30 days' emails Jimmy handled alone.

## Arbitration emails (Dec 21)
Marc: "emails should create arbitrations and adjustments", sent direct by the auction or forwarded to jimmy@.
When an email on the Mail Desk talks about an arbitration, Jimmy reads it (`ARB_SYSTEM` in `jimmy/brain.py`) and,
when it's sure, puts it on the right page itself. A person then checks it off (Marc, Dec 21: "a human should have to
check off that it was created"): the email stays on the Mail Desk (To check) showing what Jimmy did, with **Checked:
it's right** and, for a claim Jimmy made, **Wrong: remove it**; until then the claim is tagged "From an email: not
checked yet" on its page:
- **Sales ARB** (a buyer arbitrating a car we sold, e.g. Manheim's Arbitration Services "I have a 2013 Ram ... being
  arbitrated for structural damage"): a new claim is Pending, on the Sale ARB person's list. "A small adjustment to keep
  this sold" -> Price adjustment; the amount is filled in only when the email gives one and Glenside pays it (an
  adjustment the auction pays isn't our cost). Unwound -> Buyer withdrew (car back); denied, dropped likewise.
- **Purchase ARB** (our claim on a car we bought): the claim is Submitted; money agreed to us -> Received with the
  amount; denied / withdrawn.
- An open claim for the car is updated; otherwise a new one is made. Closed claims only get a note. Anything typed
  in Jimmy is never overwritten. Every email adds a dated note with a link back to the email. Two copies of the
  same email (direct and forwarded) count once.
- Sure means: Claude is sure, there's a VIN or stock number, and it fits what Jimmy knows (an open claim on one page
  decides; a sale claim needs the car sold or gone from Kintone's open cars; a purchase claim needs the car in
  Kintone). Otherwise the email stays on the Mail Desk with why, a car box, and **Put it on Sales ARB** / **Put it on
  Purchase ARB** buttons (owners, managers and the ARB roles).
- A teammate who forwarded it gets "got it. Sales ARB new claim: ... It's on the Mail Desk for someone to check off."
Code: `jimmy/arbmail.py`, tests `tests/test_arbmail.py`. Nothing is texted or written to Kintone; works in read-only.

## Team texts (Dec 21)
Marc, Dec 21 (Danny texted a Manheim "Past purchases" screenshot, "This has been arbed take out of inventory please
someone send a bill for $200 for Trans Exotic"): a teammate's text with a picture that isn't a bill, or a text Jimmy
can't act on, lands on the Mail Desk too (picture kept), instead of a "couldn't read" text to a manager. Vendor texts
are unchanged. The arbitration reader also reads the picture (Claude sees the screenshot) and knows "arbed"; a Manheim
"Past purchases" page with "Arbitration - Buyer Withdrew" = we returned a car we bought (Purchase ARB). Every other ask
in the message becomes its own suggestion (one per task, e.g. Billing: add the $200 charge), and checking the
arbitration off leaves the email open until those are ticked or it's Resolved.

## How-to video
Public page /training/maildesk: the 3-minute Mail Desk video with the step-by-step guide under it. Linked at the
top of the Mail Desk page and in Help (Training videos) for anyone who can check the Mail Desk.

## Who checks them
Anyone with the **Mail Desk** role on Settings > People (Marc, Dec 20: Connor). Nobody with the role: the escalation
owner (JIMMY_ESCALATION_OWNER).

Code: `jimmy/inbox.py`, table `inbox_emails`, files under `inbox/` in the photo store. Prompts: `EMAIL_SYSTEM` and
`PLAN_SYSTEM` in `jimmy/brain.py`. Tests: `tests/test_inbox.py`.
