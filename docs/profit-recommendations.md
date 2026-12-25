# Profit recommendations, and Jimmy learning from results

Marc, Dec 25: Jimmy should keep making recommendations toward "the most profit in the least amount of time", study his own results
without being asked, and change his own rules based on what worked. The email goes to Marc alone for now ("Turn on the report for me only now. I will add them later", meaning Ben and Rob).

Page: **Reports > Profit recommendations** (`/dashboard/profit`, owners only). Settings: **Auction sheet & Ask Jimmy**.
Code: `jimmy/profitplan.py` (the report) and `jimmy/learn.py` (his own rules). Tests: `tests/test_profitplan.py`.

**The Monday 7 AM email is on. Jimmy adjusting his own rules is off** until an owner turns it on. While that is off,
the report says what he would have changed.

## The loop

1. **Look.** The last 90 days of sales, costs, step times, vendor jobs and buyer claims. Plain arithmetic, no AI and no AI cost.
2. **Recommend.** At most five, each with what to do, what it could be worth a month and how that was worked out.
3. **Answer.** "We're doing it" or "Not now" (hidden for 60 days). Both are kept.
4. **Measure.** The same number again every week, only on what happened after the yes: better, worse or about the same. Final after 8 weeks.
5. **Learn.** What it brought in is kept beside what was expected (table `profit_recs`). After three measured ones of a kind, that kind's
   next estimates are scaled by how they turned out (25% to 125%). A kind turned down three times and never accepted goes last.

## What he looks for

| Check | Needs |
|---|---|
| Cars in stock over 45 days (and what cars that old sold for) | always; the profit part needs 8 sold cars on each side |
| Finished cars with no run date | recon steps on the car |
| The step cars wait in longest | 8 sold cars with most of their days on record |
| The vendor furthest past target | 3 finished jobs with dates |
| Places to buy more or bid lower; a buyer to go over | 8 cars on each side, $200 a car, and a gap of 2.5 standard errors |
| Recon over $1,220 | the same |
| Why buyers bring cars back | 5 claims, 3 of them for one reason |

Profit is sold price minus Floor, the same as Estimated Profit in the auction results email. It leaves out auction fees and the $27 a
day. Cars over a year old on paper are listed as records to check. The dollar amounts overlap and are never added up.

## The rules he may change

| Rule | Starts at | Limits | At a time | Looks at |
|---|---|---|---|---|
| Days planned for a kind of work, when the vendor has no number of its own | 5 Mechanical, 7 Body, 3 others | 3 less to 2 more | 1 day | how long 7 out of 10 jobs take |
| Days before a due date to ask a vendor for an update | 2 | 1 to 4 | 1 day | share of vendor jobs on time |
| Working hours before reminding someone about an estimate | 2 | 1 to 3 | half an hour | how long estimates wait |
| Chance a car misses its sale with 0 to 5 working days left (orders the lists) | 90, 60, 40, 25, 15, 10% | 20 points either way, never out of order | 5 points | cars that made it or didn't |

- Each change needs 20 results behind it, and at most 2 rules change a week.
- 28 days later he compares the result with before. Worse by more than 5% = put back and left alone for 60 days.
- Undo on the page does the same. A number a person changes in the Jimmy Lists sheet always wins.
- The vendor scorecard and vendor terms keep the agreed targets. The escalation time (4 hours) doesn't move.
- The odds need records first: the hourly run notes once a day how much time each car has left, starting the day this goes live.

**Never changed by Jimmy:** prices, approval limits, who approves, vendor terms, which vendor gets work, who does which job, sale dates,
texting hours, Kintone.

## Limits worth knowing

- A number moving doesn't prove the advice did it. The report says so.
- Checking many sources and buyers at once means a chance gap can still slip through now and then.
- Training video: `/training/profit`, shown on the page (`scripts/training-video`, PROFIT).
- The live Kintone read of sold cars (`RealKintone.sold_since`) is only tested against a stand-in.
