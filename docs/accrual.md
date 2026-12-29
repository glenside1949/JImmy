# Month-end accrual inventory

Marc, Dec 28: "an email with a CSV of the inventory for accrual purposes. Like the attached" (his 11/30/26 list), then "It's just
the month end accrual inventory. I will do the month end later", and "It need to be sent at 11:00 pm EST in csv format and
include all the fields like in my file". Code: `jimmy/accrual.py`, table `month_lists`.
Page: **Office > Accrual inventory** (`/dashboard/accrual`), Owners and Billing.

**When:** 11 PM Eastern on the last day of each month, from 12/31/2026, by the 15-minute reports cron. The list is saved at that
moment. If nothing could run that hour, it's made at the first chance in the next 5 days, and the email says which day it shows.

**Which cars:** In stock only. None of the cars on Marc's Dec 21 Owed export that sold before 11/30 is on his 11/30 list, so
sold cars waiting on money (Pending) are left out.

**The CSV:** `MM-DD-YY Accrual Inventory.csv`, his 18 columns in his order, newest first, with the PURCHASE PRICE total after the
last column (one empty column between) on the first car's line, where his file has it.
- Purchase price, CASH / FLOORED, Date Floored and Date We Paid: the car's Purchase and floor plan card (`carmoney.py`).
- Total Recon: the Cost review's costs, because costs have gone in Jimmy and not Kintone since Dec 18.
- Check In Date: Kintone's, else Jimmy's check-in inspection. RUN DATE: Target Run Date, on the moved day in a holiday week.
- CR Date: the CR tracker's.

**No purchase price:** the car is on the list but not in the total, and the email and page name it. (Marc's 11/30 list had five.)
Filled in later, it shows on the saved month and in "Email it to me now".

**Who gets it:** Marc. Owners add people or turn it off in Settings > Auction sheet & Ask Jimmy.
