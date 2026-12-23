# Owner, manager and billing dashboard

One address for owners and managers: **https://jimmy.glensideauto.com/dashboard**
(the bare https://jimmy.glensideauto.com goes there too). Code: `jimmy/dashboard.py`,
owner pages `jimmy/owner.py`, tests `tests/test_dashboard.py`.

## Signing in
1. Type your email. Jimmy emails a 6-digit code (and a one-tap link) through Postmark.
2. Type the code. That device stays signed in for 30 days. No passwords.

Who can sign in: people on **Settings > People** with the **Owner**, **Admin**, **Manager** or **Billing**
role (Dec 17: role tags, see [roles.md](roles.md)), Active, with an Email. **Billing** sees every page a
manager sees (cars, full history, invoices, costs) but only adds costs and notes; People, Covering and
settings pages are off for Billing. Roles and permissions are managed there by owners (Dec 15); a
People value wins over the Team tab, every role change is in the History log, and the
last Owner who can sign in can't be demoted, turned off or lose their email.
**Admin** (Dec 15) sits above Owner: only an Admin can make, change, turn off, delete or
restore an Owner or Admin; Owners still manage Managers and staff. Jimmy never lets the
last Admin go. While no Admin exists, any Owner can make the first one, and a
`JIMMY_OWNER_EMAILS` person on People who signs in is saved as Admin (break-glass).
**Delete** (with a typed-name confirm) removes someone from every list and page and
signs them out; the Render list can't let a deleted email back in. Restore it from
"Deleted people" on People. People edits work in read-only mode (before Go live).
`JIMMY_OWNER_EMAILS` in Render is only a fallback: an email there signs in as Owner
before it's on People, or as break-glass when nobody on People is an Owner with an
email. The first time a Render owner signs in after this change, a People/Team tab
row that says something else is saved as Owner on People (once), so nobody loses
access. Access is checked on every page: change
someone's roles so none of them signs in, or mark them Inactive, and they're locked out on their next click.

Codes work once, for 15 minutes, 5 tries; at most 5 codes per email per hour. The page
never says whether an email is allowed. Sign-in emails go straight to the person: test
mode and `JIMMY_FAKE=1` don't redirect them, so Marc can sign in while Jimmy still runs
on sample data.

## What's in it
| Page | Who |
|---|---|
| Owner home: days purchase to sale vs goal (trend), recon by stage, off track, this Friday's run and slips, holding cost ($20 + $7 per car per day), recon spend per car vs $1,220, estimates waiting, second-quote compliance, vendor highlights, team items by person, Goals tab, weekly partner scorecard, V2 money and title placeholder | Owners |
| Recon board (with a chip per location), Find a car (car pages with manager edit), Map, Vendor scorecard, People, Covering, Auction list, Team asks, My list | Owners and managers (Billing: view only, plus costs and notes; no People or Covering) |
| Reports > Locations: our locations side by side by processing location (in stock, off track, at risk, days in stock, days to sale, days to check-in, recon $ per car, sold on first run date; 30/60/90/180 days) | Owners, managers and Billing |
| Office > Costs: small recon costs and receipts (see [costs.md](costs.md)) | Owners, managers and Billing |
| History log: every text and email, every edit (who changed what), every move, estimate and sign-in. Search it in plain English (with the mic): "keystone estimates last week", "texts to Joey yesterday", "4904"; filter by kind, person and date range | Owners |
| People (Settings > People): add a person, or change anyone's mobile, email, role or Active switch. Saved in Jimmy's database and used instead of the Team tab ("Use the Team tab again" undoes it). US mobiles only; one phone per person. An Owner's phone set here works for Ask Jimmy by text like JIMMY_OWNER_PHONES, and an email set here can sign in. Every change is logged (team_contact_edit) | Owners |
| Text consent (Settings > Text consent): text or email a person a private link to sign Glenside's text consent; the signed record (name, drawn signature, time, IP, browser, wording version) is kept on their record and sets Text Opt-in. See [text-consent.md](text-consent.md) | Owners and managers |
| Ask Jimmy: ask questions about the cars, vendors and history in plain English (with the mic), save any of them as a scheduled report by email or text link, starter reports. See [ask-jimmy.md](ask-jimmy.md) | People with Prompt Permission (owners by default) |
| Report builder: tell Jimmy in plain words what report you want, when, and PDF or CSV; he emails it to you once or on a schedule. Edit, Send now, Delete on each. See [report-builder.md](report-builder.md) | People with Prompt Permission, own reports only |
| Each car page's History has the same search box | Everyone who opens the car page |
| Settings home: a search box, a Launch checklist (owners) and one card per group with its status (green fine, amber needs a look, red needs a fix): People & access, Kintone & Jimmy Lists, Texting & consent, Estimate approvals, Auction sheet & Ask Jimmy, Security & history. Each card opens a short page with only those settings. "All owner settings on one page" is under Advanced | Owners see every card; managers see People and Text consent |

## The menu
Five sections instead of one long row (Marc, Dec 13: "shorten the menu ... clean this up for growth"):

| Section | Pages |
|---|---|
| Home | Owner home (owners) |
| Cars | Recon board, Map, Auction list, Underwater |
| Reports | Auction sheet (owners), Vendor scorecard, Ask Jimmy and Report builder (Prompt Permission) |
| Team | My list, Team asks, Covering |
| Settings | Settings home, People, Text consent, Roadmap (owners), History log (owners) |

Find a car is a small search box in the top blue bar of every dashboard page (a magnifier on
phones) that widens when tapped; Enter opens the Find a car results.

On a computer the bar shows only the section names: hover one to drop down its pages, and the
section you're in lists its pages on a second row. On a phone, Menu opens every page under its
section heading. A section someone can't use any page of is hidden. To add a page, add one line
to `MENU` in `jimmy/dashboard.py` under its section. Menu screenshots:
`python -m jimmy.dashboard_mock /tmp/shots --menu`.

Every sign-in, code request, sign-out, page view and edit is logged in `events`
(kinds starting `dash_`) with person, email, IP and browser.

## Render settings
- `JIMMY_OWNER_EMAILS` = break-glass owner emails (e.g. your own). Not how roles are managed: use Settings > People.
- `POSTMARK_SERVER_TOKEN` and `JIMMY_EMAIL_FROM` (already set for Jimmy's email).
- `JIMMY_PUBLIC_URL` = https://jimmy.glensideauto.com once the DNS CNAME is in (used for
  the one-tap link in the email; the typed code works on any address).

Screenshots with fictional data: `python -m jimmy.dashboard_mock /tmp/shots`.
