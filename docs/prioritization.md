# Automatic prioritization

Marc, Dec 11: "The system should always be ranking tasks and people's lists ... by priority that is assigned by
the system ... based off of highest and best use of their time for us to make the most amount of money", and
"almost make it so that it thinks for our people in their role".

## What everyone sees

- **Top of every page: "Do this next".** One plain sentence in that person's job words ("Drive the 2016 Jeep
  Cherokee, stock 4906: Glenside lot to Keystone Collision", "Detail the 2019 Honda Accord, stock 4901",
  "Approve or decline Keystone Collision $780 for the 2020 Toyota Camry"), the reason, then the next two.
- **The whole list is in Jimmy's order**, numbered #1, #2, ... Each card says what waiting costs:
  "Saves $197: car runs Fri 12/18 and is already behind: miss it and the car waits a week ($189)".
- **Vendors** get the same order and the date reason ("Car runs Fri 12/18, needed Thu 12/17"), never Glenside's dollars.
- **Recon board: "Top priorities right now"**, the 15 most valuable things anyone could do, with who, the car,
  the dollars and the reason.

## How Jimmy scores an item

Timing decides, not the size of the job. A $30 fix that lets a car make this Friday's sale beats a $1,500 job
that isn't needed until next Friday, because missing the sale costs 7 days x $27 = $189.

    cost if it waits = $27 (one more day the car sits, if the item holds the car up)
                     + chance the car misses its sale x 7 days x $27

The chance comes from working days left before the step's planned date (worked back from the Thursday 6 PM
cutoff): already behind 90%, 1 day 60%, 2 days 40%, 3 days 25%, 4 days 15%, 5 days 10%, more 5%. A car with no
Target Run Date (or one that missed it) counts 50%.

Items are ranked by that cost per minute of the person's time (a 3-minute approval before a 2-hour detail job
worth the same), then by the job's dollars, then by date. Items that don't hold up a car (an FYI, finished work
waiting only for completed photos) score $0 and sit lower. Items with nothing to tap are listed last.

A teammate's @ask always sits at the top of the person's list (Marc, Dec 11). It is scored like any item on its
car, using the ask's due date as the need-by date, so several asks are ordered by dollars and the person sees why.
An ask that isn't about a car scores $0 ("Not about a car"). On the recon board's top priorities, asks compete on
dollars alone.

## Settings (Jimmy Lists sheet, Settings tab)

| Setting | Default |
|---|---|
| Overhead per car per day | $20 |
| Interest per car per day (our money or the bank's) | $7 |
| Days lost when a car misses its sale | 7 |

The chance table and the minutes each kind of item takes are first guesses in `jimmy/priority.py`.

## People and roles (Marc, Dec 11)

Recon board → **people and roles** (`/t/<code>/people`). The top line is everyone's shared job: get every car to the
sale as fast, as efficiently and as cheaply as we can. Under it, each team member has a role profile: a job title,
what they watch for (checkboxes Jimmy can act on) and notes. Defaults come from their role or department
(Parts: parts and cars about to miss their sale; Detail: detail before the sale; Driver: moves and the auction run;
Manager: approvals, late vendors, new cars; Buyer: estimate approvals on the cars they bought; Owner: big repair bills, cars with no run date, off-track cars).

Items on a person's list that match what they watch for move up THEIR list (1.5x in the ranking) and the why line
ends "Your focus: ...". The dollars shown don't change. Their page shows "Your role: ... You watch for ...".

Managers and owners edit profiles from the board link on their own list; the plain board link is view only.
Profiles are kept in Jimmy's database; every edit is logged (`profile_edit` event: who, before, after).

## Top 10 at a time (Marc, Dec 11)

A long list is daunting, so each page shows only the person's top 10 tasks (Marc first said 5, then "Ok maybe 10"). The rest (and any for-your-info items)
wait at the bottom behind one "Show N more tasks" button; Find a car still finds anything. Finish one and the
next moves up. Settings tab: "Tasks shown at a time" (default 10).
