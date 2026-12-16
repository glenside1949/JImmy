# Welcome email (jimmy/welcome.py)

When someone is added on Settings > People (or a new vendor or team member appears on the
Jimmy Lists sheet), Jimmy sends one welcome email from Postmark.

- **Owners, Admins, Managers** (dashboard): their role, what the role can do, a **Sign in to Jimmy**
  button and "what to do first". The button opens the sign-in page with their email filled in;
  they tap "Email me a code" and type the 6-digit code. It is not a one-tap sign-in on purpose:
  a link that signs you in, sitting in an inbox for days, works like a password for anyone who
  sees the email. Owners and Admins land on the Settings home (launch checklist) after sign-in.
- **Employees vs vendors** (Marc, Dec 15): employees get "How Jimmy changes your work" (no chasing by phone, one list in priority order, cars to the sale faster); vendors get "What's in it for you" (more work, see incoming cars, estimates approved in writing, NET 15).
- **Staff and vendors**: their private to-do page link (/t/<code>) and what to do first for their role.
- **Training video** (Dec 15): every welcome has a "Watch the video" card (poster picture + link): employees get /training/team, vendors /training/vendors.
- **Text consent**: if they haven't signed, the consent link is inside the welcome (one email,
  not two). A consent link that still works is reused.
- **No email**: no welcome; the consent text goes out as before (no texting a welcome before consent).
- **Sends in read-only mode.** Dashboard people get it straight away, also in test mode
  (like sign-in codes). Staff and vendors follow test mode and the pilot list (like consent links).
  The hourly automatic send for people added on the sheet is held in test mode.
- **Resend welcome / Send welcome** on each person's People card (owners). A double tap sends one.
- Every send is in the History log: "Welcome email to Connor Smith (Owner) at ..., with their text consent link".

Screenshots: `screenshots/welcome/`.

## When a welcome is blocked (Dec 16)

The banner and the History log now say why. The usual reasons:

- **Test mode, no test email**: in test mode, staff and vendor emails go to `JIMMY_TEST_EMAIL` (or
  `JIMMY_ALERT_EMAIL`) instead of the person. If neither is set in Render, nothing goes out, even
  though the person's email is saved. The launch checklist shows this as "Test mode has a test phone and email".
- **Not on the pilot list**: with test mode off and `JIMMY_ALLOW_LIST` set, only addresses on that list
  get messages. Add the person's email and mobile to it.

## Test mode and pilot list in Jimmy (Dec 16)

Settings > Texting & consent > **Test mode and pilot list** (`/dashboard/pilot`; Owners, Admins and Managers). Turn test mode on/off, set the
test email and phone, and check the pilot people. Saved in Jimmy's database (works in read-only mode)
and wins over `JIMMY_TEST_MODE`, `JIMMY_TEST_EMAIL`, `JIMMY_TEST_PHONE`. The pilot people's current email
and mobile are added to `JIMMY_ALLOW_LIST` (Render's list still counts). Changes are logged as `pilot_settings`.

## When Postmark refuses a welcome email (Dec 16)

"welcome failed" in the History log means Postmark (Jimmy's email service) refused the email, so it never
left. Jimmy now shows Postmark's reason in plain words with its ErrorCode. The common ones:

- **412, account pending approval**: a new Postmark account only sends to addresses on the sender's own
  domain (@glensideauto.com), so a Gmail address is refused. Fix: in Postmark, request account approval.
- **400 / 401, sender not verified**: verify jimmy@glensideauto.com (Sender Signatures) or the
  glensideauto.com domain in Postmark.
- **406, inactive address**: the address bounced before or marked an email as spam. Reactivate it under
  Suppressions in Postmark.
- **10, bad token**: check POSTMARK_SERVER_TOKEN in Render.

After the fix, press Resend welcome on People. The text part of a welcome is not affected.
