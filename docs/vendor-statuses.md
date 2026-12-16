# Vendor job statuses

Marc, Dec 16: vendors set a status on each car, best in class but simple. Code: `jimmy/jobstatus.py`.

## What vendors tap (their to-do page, or by text)

| Status | How | What Jimmy does |
|---|---|---|
| Car here | "Car's here" button, or text "dropped off" | Step goes to At vendor, drop-off date set, car location = the vendor (not for on-site vendors) |
| Working on it | "Working on it" button, or text "in progress" / "started" | Refused until the estimate is approved (no work before approval) |
| Waiting on parts | "Waiting on something": which part + the date it arrives | If the part lands after the due date, asks for a new date. When the date passes, the card turns red: "still waiting?" |
| Waiting on Glenside | "Waiting on something": what for (keys, title, an answer) | Texts the step's manager now, again after 2 working hours, then the escalation owner after 4. Shown on the recon board under "Vendors waiting on us" |

Also on the card: **Done** (completed photos, as before), **New date**, **Send final invoice**, **Found more work** (sends an extra-work estimate; work waits for approval) and **Report a problem** (manager is texted).

## What Jimmy fills in itself

Not scheduled, Scheduled, Needs estimate, Needs before photos, Waiting on approval, Finished (vendor said done, photos pending), Ready for pickup (done, car still at the vendor), Done, Problem.

## Where it shows

* Recon board: a coloured tag on every car card (with how long), a red "vendors waiting on us" tile and table.
* Car page: status with since/note/part date, the status history and working hours in each status.
* Kintone: optional. The step_status drop-down is unchanged. To see the status in Kintone, add a Text field `job_status` to the Recon Steps table and add `job_status` to `JIMMY_KINTONE_STEP_FIELDS`.

Every change is logged as a `job_status` event with how long the step sat in the previous status, for reports (time waiting on parts, waiting on us, by vendor).
