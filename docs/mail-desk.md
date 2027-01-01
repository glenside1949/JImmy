# Inbox (Office > Inbox)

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
- Invoices, estimates and statements still go to Office > Invoices as before. A teammate's text goes here only when Jimmy can't do it.
- A Postmark retry of the same Message-ID is not filed twice.

## NextGear and Manheim emails, no person needed (Dec 25)
Marc: "payments receipts that are going to come in daily from nextgear and arbitration adjustments ... please process
without a human", the same for title alerts, "copy the email file to the car for reference", and match Manheim's daily
payment activity. These four are fixed forms, read by the code and not by Claude (`jimmy/automail.py`,
`jimmy/mhmail.py`). They show under "NextGear and Manheim emails" for Owners and Billing, with no check-off.

| Email | What Jimmy does |
|---|---|
| NextGear payment receipt (ACH) | Records each car's payment. A receipt number counts once; the lines must add up to the email's subtotal. Paid at least what the last NextGear report says is owed: off "Pay off NextGear", listed as "Paid, waiting to drop off NextGear" until a newer report proves it |
| Arbitration adjustment (Manheim to NextGear) | Updates the car's Sales ARB claim to Buyer withdrew, or opens one, and keeps the new due date. If Sales ARB says the sale stands, a person looks |
| Title alert (NextGear sent a title back) | Title Status becomes PROBLEM with a dated note, and the car joins one "Fix N titles NextGear sent back" card. Someone still has to fix the title |
| Daily Manheim payment activity | See docs/deal-jacket.md: a deposit is matched by its amount |
| Manheim's nightly report (a link to Payment_History.csv) | Downloads the file and files it on every car. See docs/statements.md |

- **Only from the real senders**: Cox Automotive, NextGear Capital or Manheim addresses, or a teammate's forward of one.
- **Anything that doesn't add up goes to a person**: it lands in To check with "Needs a person: <why>".
- **The email is kept on the car** (car page, "NextGear and Manheim emails"), as it arrived, with scripts and outside
  links to images turned off. Copies with purchase or floor plan money open for Owners and Billing only.
- Emails already in the Inbox when this went live are picked up within the hour.
- A person emailing from Manheim or NextGear about a car (an arbitration rep, say) is not one of these forms and still
  gets a person's check.
- Account numbers, only if they change: `JIMMY_NEXTGEAR_DEALER`, `JIMMY_MANHEIM_ACCOUNT`.

## Checked and Resolved on an arbitration (Dec 27)
**Checked: it's right** clears the claim's "not checked yet" tag. It closes the card only when nobody still has work from it; before, it
closed the card with asks still open. **Resolved** closes the card and takes open asks off everyone's list. An undone sale's card also links to
the "Car came back" form until the car is in stock (docs/pending-sold.md).

## Getting email to Jimmy (Dec 22)
jimmy@glensideauto.com is a Google mailbox. Jimmy only sees an email if that mailbox **forwards** to Postmark's inbound
address (Gmail > Settings > Forwarding and POP/IMAP) and Postmark's inbound webhook points at
`https://jimmy.glensideauto.com/email/inbound?token=<JIMMY_INBOUND_EMAIL_SECRET>`. Until Dec 22 this wasn't connected and
no email had ever arrived, while the team was emailing all along. To check it: History log, Texts and emails, "From".

- A teammate's own new email (not a "Re:") always lands here for a person, and never moves a car by itself (Kevin's
  "2 vehicles transport. Manheim to Salem"). Replies to Jimmy, "Ask ..." and "Help ..." work as before.
- An email whose attachment went to Invoices is listed too: To check when the email names cars the paper doesn't,
  otherwise under Jimmy handled.
- A bare number like "20 Fusion 183567" matches a car only when that car's model is on the same line.

**Bring in old emails** (owners, bottom of the page): upload the jimmy@ mailbox from Google Takeout (.zip or .mbox) or
single emails (.eml). Each lands in To check with its own sender and date. Old emails never text anyone, move a car, add a
cost, make an arbitration claim or go to Bill.com by themselves. An attached bill goes to Invoices when a person presses
"It's a bill: put it on Invoices". Emails are known by their Message-ID, so nothing comes in twice, live or
uploaded; emails Jimmy sent, spam, trash and drafts are left out and counted. Code: `jimmy/inboximport.py`.

**Costs** (Connor, Dec 30): type "add a $250 transport cost to Y23254, paid by check to Dokagc LLC, attach IMG_1995.jpeg" and Jimmy adds
a real cost with the picture. The type, how it was paid, who to, amount, date and picture are boxes to fix before Do it. Jimmy also
suggests one himself for a check or receipt he read. Never when the car already has that amount or the picture is already on a cost.
Owners, managers and Billing only; for anyone else it's an ask to Billing. "Put it on Invoices" works too. `jimmy/inboxcost.py`.
One check for several cars (Marc, Dec 31): the amount is the whole check, split evenly across the ticked cars, with the picture on each.
Jimmy reads the cars off a photo of a list too, or type the stock numbers in Add a car. A split he hasn't shown yet is shown before it runs.
Jimmy's answer is on the card itself, and what you typed stays in the box. "Read it again" reads an open card and its pictures afresh. Cards still
open from before the Jan 1 update (emails since costs moved to Jimmy, nobody worked on them yet, one message) are read again by
themselves, up to 60 an hour, before the old files. They only get new suggestions to tick. When a read fails, or the pictures don't open, the
card keeps its old read and says so (owners also see the reason), and Jimmy tries again the next hour, 5 times at most.
Cars that are sold or have a blank Status are found too, with the sold date shown; a number on a list photo that no car has is shown in red
("Not in the split"). Jimmy never changes such a car's status or run date from an email.

**Old files** (owners, bottom of the page): photos and PDFs from before Dec 30, read again. Jimmy shows what he would do
with each, and one button adds the ticked ones. See docs/papers.md.

## What Jimmy does
Claude reads each email once: summary, the real sender of a forward, which of our cars (VIN and "stock #" matches
are found without Claude), cars mentioned that aren't ours, urgent or not, and up to 3 suggested asks. Urgent emails
text whoever checks the Inbox once (held in read-only mode).

## Working an email
On the dashboard (Owners, Managers, Billing) or from the person's own list (`/t/<code>/emails`):
- Not right? Untick wrong cars, add the right one by stock or VIN, or type what Jimmy should do instead.
- Tick a suggestion and press Do it, or type an instruction. Jimmy shows a plan ("Ask Dan Driver, due today ...",
  "Send this email to Rob ...") and runs it only after Do it. Asks go to the top of people's lists with one text;
  asks can go to people or to everyone with a role (e.g. Driver). Every ticked car gets a note.
- **Jimmy does what he can himself** (Marc, Dec 22: "I just want it removed as I OK'd it"; `jimmy/inboxdo.py`). Each
  suggestion says "Jimmy will do this himself" or "Jimmy will ask Eleanor". A car's status (Sold, Pending, and Voided
  once `carstatus.py` has it) is changed by Jimmy, in Kintone too, when an owner or manager presses Do it. Sold needs the
  sold date, amount and how it was sold, asked for right there, or pick Pending; with anything missing, or if Kintone
  refuses, nothing else runs. For anyone else it's an ask to one owner or manager. Never done by "Let Jimmy handle these".
- **Run dates too** (Connor, Dec 28; `jimmy/textrun.py`). A manager's or owner's text like "Please add stock 301458 to 12.29
  run list" is done right away, with a text back, and never reaches the Inbox. Only a text that says that and nothing else:
  a condition, a second request or a question goes to a person. No date, a day with no sale or an unknown car gets a reply
  saying what to send. From an email, or someone who can't change dates, the card's suggestion changes the date itself when an
  owner or manager ticks it. Never done by "Let Jimmy handle these". Cards for texts Jimmy can't act on now say "Jimmy
  couldn't do all of this himself" instead of "couldn't fully read it".
- **An ask goes to one person**: the one named, else whoever holds the role with the fewest open asks (owners last). Pick
  someone else, or all of them, before Do it. Typing "ask the drivers" still asks every driver; the plan names them.
- **Nobody is asked twice**: a suggestion runs once per email, and an ask still open isn't sent to that person again.
- **Resolved also takes the email's open asks off people's lists.** No text is sent. The asks show as cancelled.
- Send it to someone (pick a name, say what you need) or comment with @name: it's on their list until they
  answer with a comment, and the sender hears the answer by text.
- **Resolved closes it for the whole team**, not only for the person who presses it. Until then it stays: To check, then In progress while anyone it was sent to or asked hasn't
  answered. The checker keeps an item on their list the whole time ("Waiting on Dan", then "Everyone answered:
  resolve ...").
- Just file it to the cars, or Not about our cars.
The car page shows "Emails about this car".

## One card per email, and whose job it is (Dec 26)
Rob, Dec 26: "What action am I supposed to take ... I don't wanna close it out for the team", and "split each action item
into separate cards".
- Each email is its own card: a gray header (subject, who it's from, when, the cars), then the body, with the page showing
  between cards. A reply to Jimmy's own email is titled "Kevin's reply to Jimmy" instead of "Re: Glenside Auto Sales".
- Each open card says whose job it is: "Yours to check" for whoever has the Inbox role, "Kim needs you on this" for
  someone it was sent to, and "Connor checks this one. You don't have to do anything" for everyone else.
- On the dashboard, someone who isn't a checker sees "Needs you" first, then "For Connor to check".
- **Answers to "Which vendor is it from?"** by email are matched to the paper by the question quoted under them (kind and
  amount), so an answer that comes late, or after Jimmy asked about another paper, is filed on the right one instead of
  landing here. One that's already here says whether its paper still needs a vendor.

## Messages about the same thing share a card (Dec 26)
Marc, Dec 26: "What about multiple emails or text for the same thing. Can it make a chain in a card".
- One card lists the messages oldest first (email or text, who, when, one line each, the whole message a tap away). The top
  says where the whole matter stands now. A long chain shows the last 3 and folds the older ones.
- A reply in the same email conversation joins its card. For anything else Claude compares it with the open cards; the same
  car alone isn't enough (a title and a pickup are two things), and when it isn't sure the message gets its own card. With
  Claude down: the same subject, from the same sender or about the same car.
- A joined message puts the card back under To check. If someone already worked on it, it's tagged "New message" and is at
  the top of the checker's list. Its cars and any new next steps are added to the card.
- One Resolved closes the whole card. A later reply starts a new card that says how the last one was closed.
- Arbitration check-offs stay with their own message. Checking one leaves the card open until Resolved.
- **Not the same thing: split it off** (under "Show the email") gives a message its own card again. **Same thing as another
  card?** (bottom of a card) combines two. Both are for people who can check the Inbox.
- Emails already in the Inbox when this went live are compared once, 25 an hour.
Code: `jimmy/inboxchain.py` (columns `chain` and `refs`), prompt `CHAIN_SYSTEM` in `jimmy/brain.py`, tests
`tests/test_inboxchain.py`.

## Learning (less work for people over time)
Every email is keyed by who really wrote it (for a teammate's forward, the original sender). When a new one comes
in, Jimmy is shown how people handled that sender's earlier emails and suggests the same steps. Once a sender's
emails were handled 2 times, an owner or manager can press "Let Jimmy handle these on its own": from then on Jimmy
runs its suggestion by itself when it's sure (every car found, nothing unmatched) and lists it under Jimmy handled.
Anything else still comes to a person. "Send them to a person again" turns it off. The top of the page shows the
share of the last 30 days' emails Jimmy handled alone.

## Arbitration emails (Dec 21)
Marc: "emails should create arbitrations and adjustments", sent direct by the auction or forwarded to jimmy@.
When an email in the Inbox talks about an arbitration, Jimmy reads it (`ARB_SYSTEM` in `jimmy/brain.py`) and,
when it's sure, puts it on the right page itself. A person then checks it off (Marc, Dec 21: "a human should have to
check off that it was created"): the email stays in the Inbox (To check) showing what Jimmy did, with **Checked:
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
  Kintone). Otherwise the email stays in the Inbox with why, a car box, and **Put it on Sales ARB** / **Put it on
  Purchase ARB** buttons (owners, managers and the ARB roles).
- A teammate who forwarded it gets "got it. Sales ARB new claim: ... It's in the Inbox for someone to check off."
- A new Pending sale claim gets a Jimmy ARB Intel check right away (docs/arb-intel.md).
Code: `jimmy/arbmail.py`, tests `tests/test_arbmail.py`. Nothing is texted or written to Kintone; works in read-only.

## Team texts (Dec 21)
Marc, Dec 21 (Danny texted a Manheim "Past purchases" screenshot, "This has been arbed take out of inventory please
someone send a bill for $200 for Trans Exotic"): a teammate's text with a picture that isn't a bill, or a text Jimmy
can't act on, lands in the Inbox too (picture kept), instead of a "couldn't read" text to a manager. Vendor texts
are unchanged. The arbitration reader also reads the picture (Claude sees the screenshot) and knows "arbed"; a Manheim
"Past purchases" page with "Arbitration - Buyer Withdrew" = we returned a car we bought (Purchase ARB). Every other ask
in the message becomes its own suggestion (one per task, e.g. Billing: add the $200 charge), and checking the
arbitration off leaves the email open until those are ticked or it's Resolved.

## How-to video
Public page /training/inbox (the old /training/maildesk link still works): the 3-minute Inbox video with the step-by-step guide under it. Linked at the
top of the Inbox page and in Help (Training videos) for anyone who can check the Inbox.

## Who checks them
Anyone with the **Inbox** role on Settings > People (Marc, Dec 20: Connor). Nobody with the role: the escalation
owner (JIMMY_ESCALATION_OWNER).

Code: `jimmy/inbox.py`, table `inbox_emails`, files under `inbox/` in the photo store. Prompts: `EMAIL_SYSTEM` and
`PLAN_SYSTEM` in `jimmy/brain.py`. Tests: `tests/test_inbox.py`.
