# Incoming emails (Cars > Incoming emails)

Marc, Dec 19: emails about our cars that are not invoices (a car has to be picked up, cars missing at the auction
after Friday's sale, anything else) go to an incoming email dashboard, are applied to the car, and a person checks
each one, with a prompt box to tell Jimmy what to do ("send an alert to the drivers, move it up on our to-do list").

## What lands there
- Emails from senders not on our lists (the auction, transporters, other dealers). They no longer text Marc an
  "unknown sender" alert.
- Emails a teammate forwards to Jimmy (Fwd:, or a quoted "Forwarded message"). The whole forward is kept.
- Vendor or team emails Jimmy couldn't fully read (before: a text to the step manager).
- Attachments that aren't an invoice, estimate or statement (gate pass, release form, photos).
- Every email while Jimmy is in read-only mode (before: dropped).
- Emails Jimmy handled itself are listed under "Jimmy handled" for oversight.
- Invoices, estimates and statements still go to Cars > Invoices exactly as before. Texts never go here.
- A Postmark retry of the same Message-ID is not filed twice.

## What Jimmy does
Claude reads each email once: summary, the real sender of a forward, which of our cars (VIN and "stock #" matches
are found without Claude), cars mentioned that aren't ours, urgent or not, and up to 3 suggested asks. Urgent emails
text whoever checks emails once (held in read-only mode).

## Checking one
On the dashboard (Owners, Managers, Billing) or from the checker's own list (`/t/<code>/emails`):
- untick wrong cars, add missed ones by stock or VIN;
- tick a suggestion and press Do it, or type an instruction: Jimmy shows a plan ("Ask Dan Driver, due today ...")
  and runs it only after Do it;
- Just file it to the cars, or Not about our cars.
Doing it puts a note on each car's thread and creates team asks at the top of people's lists (one text each).
Asks can go to people or to everyone with a role (e.g. Driver). The car page shows "Emails about this car".

## Who checks them
Anyone with the **Incoming Emails** role on Settings > People gets each new email on their daily list. Nobody with
the role: the escalation owner (JIMMY_ESCALATION_OWNER).

Code: `jimmy/inbox.py`, table `inbox_emails`, files under `inbox/` in the photo store. Prompts: `EMAIL_SYSTEM` and
`PLAN_SYSTEM` in `jimmy/brain.py`. Tests: `tests/test_inbox.py`.
