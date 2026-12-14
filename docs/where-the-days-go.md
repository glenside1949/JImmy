# Where the days go

Dashboard: **Reports > Where the days go** (`/dashboard/days`), owners and managers. Every car page also has a
"Where the days went" card.

Every calendar day from purchase to sale (or today, for a car in stock) goes in one bucket: what the car was
waiting on that day. When two things overlap, the one that holds the car up most wins:

| Bucket | From | To |
|---|---|---|
| Waiting on approval | estimate sent to the approver (the car's buyer, else the step's manager, or Ben) (`estimates.asked_ts`) | decided (`decided_ts`) |
| Waiting on estimate | `estimate_requested` event | first estimate for that step |
| Waiting on parts | Parts step first seen by Jimmy | completed |
| Waiting on driver | transport job created | delivered (also Transport steps) |
| At body shop / mechanic / other vendors | step drop-off | completed |
| Detail | drop-off, or the day the steps before it finished | completed |
| Waiting on final check | last step done | final inspection passed |
| Ready, waiting for sale | last step done (or final passed) | sold |
| Before recon started | purchase | first thing that happened |
| Idle, steps open | gaps with nothing above going on | |
| No record | days before Jimmy's first logged event that nothing explains, and sold cars with no step rows | |

Never guessed: a day nothing explains before Jimmy's records start is **No record**. A sold car with more than half
its days in No record is marked "thin history" and left out of the averages; the page says how many.

The headline names the biggest bucket and what halving it would do to the average. Code: `jimmy/daysplit.py`.
Screenshots with fictional data: `python -m jimmy.daysplit_mock /tmp/shots` (in `docs/screenshots/days/`).
