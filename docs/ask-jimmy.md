# Ask Jimmy: questions and scheduled reports

Marc (Dec 11): "Add claude prompt with scheduler to the dashboard for 'Prompt Permission' users so they can
schedule reports direct from the system", and "these people should also be able to access it via text and email".

Code: `jimmy/askjimmy.py` (logic), `jimmy/askpage.py` (pages), tests `tests/test_askjimmy.py`.
Screenshots with fictional data and sample answers: `python -m jimmy.ask_mock /tmp/shots` (in `docs/screenshots/ask-jimmy/`).

## Using it
- **Dashboard:** `/dashboard/ask` (nav: *Ask Jimmy*). Type or tap the mic and ask. Jimmy answers in a short report
  with tables. Under each answer: *How Jimmy got this* (every lookup he ran) and *Save as a scheduled report*.
- **Starter reports:** Friday run readiness, Aging cars, Vendor slowdowns, Weekly partner numbers. *Ask now* or
  *Schedule it*.
- **Scheduled reports:** every day, weekdays, weekly on a day, or monthly, at a time in 15-minute steps (Eastern).
  Sent by email (the whole report) and/or a text with a link. Add other people who have Prompt Permission. Every run is
  kept on the report's page; *Run and send now*, *Stop it*, *Change this report*.
- **By text or email** (to Jimmy's number or email): start with **Ask** ("Ask which cars could miss Friday?").
  Short answers come back in the reply; long ones as a one-line summary and a dashboard link (owners and managers),
  or the full report by email (others). An email whose subject starts with "Ask" counts too.
  "**Send me** aging cars every Monday 8am" saves a scheduled report; "**My reports**" lists them;
  "**Stop report** 3" stops one.

## Who can use it: Prompt Permission
- Owners have it by default. Anyone else needs it turned on.
- Team tab column **Prompt Permission** (Yes/No), or the switch on the **People page**, which only owners see.
  The People page switch wins over the Team tab. Every change is logged with who made it.
- Without it, the Ask Jimmy page doesn't exist for that person, and a text that starts with "Ask" gets a polite no.
  Other texts that only start with "Report" or "Send me" are read as ordinary replies, as before.

## Guardrails
- **Read-only.** Jimmy can run one SELECT at a time over these tables only: cars_current, steps_current,
  people_current, estimates, transport_jobs, photos, team_asks, comments, asks, events_team; owners also get events
  and messages (the full history log). Never kv (sign-in codes, link secrets) or anything else. Queries run in a
  read-only transaction with a 15-second limit, checked before they run (`sqlglot`). Nothing here writes to Kintone.
- **Texts only to the people on the report.** Reports go only to team members who have Prompt Permission (checked again
  at every send), never vendors. Links open only after dashboard sign-in. Scheduled texts wait for texting hours;
  emails go at the chosen time.
- **Monthly AI spend cap.** Owners set it on the Ask Jimmy page (starts at `JIMMY_AI_MONTHLY_CAP`, $100). At the cap,
  questions and scheduled reports pause until the 1st or until an owner raises it. One alert text at 80%.
  Cost is counted from Claude's token usage at Opus 5.5 prices.
- **Logged.** Every question, answer (with cost and the SQL), permission change, cap change, saved/changed/stopped
  report and delivery is in the History log (kind *Ask Jimmy*), and every run is kept in `ask_runs`.

## Texting Jimmy before go-live
- While Jimmy is read-only, any text or email from a team member with Prompt Permission (or a phone in
  `JIMMY_OWNER_PHONES`) is an Ask Jimmy question; no "Ask" needed. "Ask", "ask:", "Hey Jimmy, ask ..." and quoted
  text all count as Ask.
- Ask Jimmy keeps working in read-only mode (Owner settings): it only reads, so questions by text, email and the
  dashboard are answered and scheduled reports still go out. Every other incoming text is ignored until Go live.
- While Jimmy runs on sample data (`JIMMY_FAKE=1`) he sends no texts at all, except Ask Jimmy answers: those go back
  to the person who asked through the real Twilio number (like dashboard sign-in codes), starting with
  "(sample data until Jimmy goes live)".
- Jimmy has to recognize the phone. Until the Team tab has your mobile, list it in `JIMMY_OWNER_PHONES`
  ("Marc Rubino=717-..., Ben Catanese=717-..."). `JIMMY_ALERT_PHONE` / `JIMMY_TEST_PHONE` and
  `JIMMY_OWNER_EMAILS` also count as owners.
- Twilio's "A message comes in" webhook must be `https://<Jimmy's Render address>/twilio/sms` (HTTP POST). Jimmy checks
  Twilio's signature against that address or `JIMMY_PUBLIC_URL`; a rejected one shows in the History log as
  "twilio bad signature". `/health` shows `sample_data` and `ask_jimmy_replies_live`.
- Test mode and the allow list don't apply to Ask Jimmy answers: they go back to the owner who asked, not to
  `JIMMY_TEST_PHONE`. Scheduled reports still follow test mode.
- Owners see an **Ask Jimmy by text: check** card on the Ask Jimmy page: whether Twilio is set up in Render, which
  owner phones Jimmy knows, the webhook address to paste into Twilio, and the last texts that came in with what
  happened to each. If Twilio isn't set up, the History log shows "askjimmy send failed".

## Render
- `ANTHROPIC_API_KEY` (already set). Without it, Ask Jimmy shows sample answers.
- New cron job **jimmy-reports** every 15 minutes (`python -m jimmy.cli reports`), in render.yaml. The hourly run also
  checks for due reports, as a backup.
- Optional `JIMMY_AI_MONTHLY_CAP` (default 100).
- Text and email asks use the existing Twilio and Postmark inbound webhooks; nothing new to set up.
