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

## How-to video
Public page /training/maildesk: the 3-minute Mail Desk video with the step-by-step guide under it. Linked at the
top of the Mail Desk page and in Help (Training videos) for anyone who can check the Mail Desk.

## Who checks them
Anyone with the **Mail Desk** role on Settings > People (Marc, Dec 20: Connor). Nobody with the role: the escalation
owner (JIMMY_ESCALATION_OWNER).

Code: `jimmy/inbox.py`, table `inbox_emails`, files under `inbox/` in the photo store. Prompts: `EMAIL_SYSTEM` and
`PLAN_SYSTEM` in `jimmy/brain.py`. Tests: `tests/test_inbox.py`.
