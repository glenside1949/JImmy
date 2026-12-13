# Approval wait (Marc, Dec 13)

How long vendor estimates wait on an approver, counted in **working hours only**:
Jimmy's texting hours (8 AM to 5 PM Mon-Wed, 6 PM Thu, 3 PM Fri, ET, no weekends;
`JIMMY_HOURS_START` / config `hours_end_by_day`).

## Rules
- The clock starts when the approver actually gets the estimate (their approval
  round text: 10 AM, 1 PM, an hour before closing; or straight away when rounds are off).
  Later rounds list it again but **do not restart the clock** (they used to, which meant
  reminders and escalations never fired with rounds on).
- At 2 working hours (`manager_nudge_hours`): one reminder text per person listing every
  overdue estimate. Skipped if the person is in Quiet mode, had an approval round in the
  last hour, has a round due within 30 minutes (the round shows "(waiting 3 hrs)" instead),
  or is at their daily text limit (tried again next hour).
- At 4 working hours (`manager_escalate_hours`) a manager's estimate goes to Ben; Ben's
  goes to Marc after 2 more (unchanged).
- Every time an estimate leaves an approver (answered or passed up) Jimmy logs an
  `approval_wait` event with the working hours it sat with them.

## Where to see it
Owner home: the "avg approval wait" tile, a Waiting column on "Waiting on approval",
and "Approval speed, last 30 days" per approver (answered, average, longest, over 2 hrs,
passed up, waiting now).

## For other reports
`jimmy/approvalwait.py`: `working_hours(cfg, start, end)`, `step_wait_hours(j, step_id)`,
`car_wait_hours(j, car_id)` (from first sent for approval to the decision, overlapping
quotes counted once), `by_person(j, days)`.

Screenshots (fictional): `python -m jimmy.approvalwait_mock /tmp/shots`.
