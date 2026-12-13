# Report builder

Marc (Dec 13): "Under reports I want a report builder prompt per user. It can email the user the report in pdf or
csv one time or on a schedule and day and time automatically." Then: "I want the user to be able to talk to the
prompt to create the report. Under the box give the user examples to ask and schedule so they understand. Each one
should have edit or delete."

Dashboard → **Reports → Report builder** (`/dashboard/reports/builder`). Code: `jimmy/reportbuilder.py`.

## How it works
- One box (type or tap the mic): say what you want, when, and PDF or CSV.
  - "Email me a CSV of every car in stock with days since purchase": no time given, so Jimmy builds it now and emails it.
  - "Every Monday at 8am, a PDF of cars in stock over 21 days with holding cost": saved, runs every Monday at 8 AM Eastern.
  - "Tomorrow at 6am ..." or "On Friday at 7am ...": one time, that day.
  - Also: every day, weekdays, Thursdays, on the 1st of each month.
- Under the box: examples to **get one now** and to **schedule it**. Tap one to put it in the box.
- **My reports**: each has **Edit** (title, what it covers, PDF/CSV, one time / daily / weekdays / weekly / monthly,
  date, day, time), **Send now** and **Delete**. Scheduled ones can be paused.
- **Sent to you**: every past report, with PDF and CSV downloads.

## Rules
- Only people with Prompt Permission (same as Ask Jimmy). Each person sees, edits and gets only their own reports,
  emailed to their own address (Team tab email; owners without one use `JIMMY_OWNER_EMAILS`). Never vendors.
- Same read-only lookups, table allow-list and owner/manager limits as Ask Jimmy. Counts toward the monthly AI cap.
- Reports email out even in read-only mode and on sample data, like Ask Jimmy answers.
- The CSV is the report's main table (Jimmy picks it with a read-only query, up to 5,000 rows). The PDF has the
  headline, Jimmy's write-up and tables, then that table.
- Uses the Ask Jimmy scheduler (cron `jimmy-reports`, every 15 minutes). Logged in the History log
  ("askjimmy builder saved", "askjimmy builder sent", "askjimmy report deleted").

## My guesses (easy to change)
- No time given = send now. Default time 7:00 AM when a day is given without a time.
- Reports go only to the person who built them (no "also send to").

Screenshots (fictional sample data): `docs/screenshots/report-builder/`. Regenerate:
`python -m jimmy.builder_mock /tmp/shots`.
