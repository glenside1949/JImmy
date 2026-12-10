# Jimmy

Jimmy is Glenside Auto Sales' inventory and process manager. He works by text and email: he chases recon vendors, in-house departments and drivers, reads their replies, and keeps Kintone up to date. He never approves a bill, prices or sells a car, stops a purchase or changes a vendor.

## Safety switches (read first)

| Switch | Default | What it does |
| --- | --- | --- |
| `JIMMY_TEST_MODE` | `true` | Every text and email goes only to `JIMMY_TEST_PHONE` / `JIMMY_TEST_EMAIL` (Marc), labelled `[TEST to <name>]`. Marc's replies are read as coming from the last person shown, or write `as <name>: <reply>`. |
| `JIMMY_ALLOW_LIST` | empty | With test mode off, only these phones/emails are ever messaged (the pilot list). |
| `JIMMY_MAX_MESSAGES_PER_RUN` | 60 | A run that tries to send more stops, pauses all sending and alerts Marc. Marc texts `RESUME` to restart. |
| Texting hours | 8 AM to 5 PM Mon-Wed, 6 PM Thu, 3 PM Fri, ET | Outside these, messages wait in a queue. Direct answers to someone who just texted go right away. |
| STOP / START / HELP | on | Opt-outs are honoured and recorded; opted-out vendors get email instead. |

## What it does

- **Hourly run** (`python -m jimmy.cli run`): reads Kintone, fills the fields Jimmy owns (Original Due, Bill Status, Total Recon Cost, Unbilled Recon, Current Location, Next Destination, Estimated Ready Date, Target Sale Friday, Friday Slips), then sends:
  - vendor check-ins 2 days before due, one nudge, manager call on the due date, daily late reminders with a sharper tone, owner escalation at 5 days late;
  - invoice requests when a step is done, manager follow-up after 3 business days;
  - morning lists for step managers, the Parts department (cars needing parts ordered, on order, late) and in-house Detail (ready to start, coming next, due, late);
  - driver moves: pickup when a car is finished at an off-site vendor, delivery to the next off-site vendor, and Thursday's auction run for every finished car aimed at Friday. Vendors marked "works on site" need no move;
  - Friday slip notices (to the step manager; to Ben after a second slip);
  - date-change watch flags to Ben and Marc;
  - unresponsive contacts: after 24 business hours, the other channel; after another 24, the manager is asked to call.
- **Replies** (`/twilio/sms`, `/email/inbound`): Claude reads each reply against that person's open items and returns structured actions (on track, new date with reason, done, problem, waiting on Glenside, picked up, dropped off, location, invoice amount, new contact details). Anything unclear goes to a person. Invoice photos/PDFs are read, matched to the car and attached to the step.
- **Proof-of-repair photos**: vendors are asked for BEFORE photos when a car is dropped off and AFTER photos when they report it done (folded into that vendor's one text). Photos sent by text or email are sorted from invoices, matched to the car (stock number in the message, or the only car waiting), saved to B2 under `photos/<stock>/<step>/before|after/`, counted on the step in Kintone (Before Photos, After Photos) with a private link to Jimmy's photo page for the car. An invoice that arrives before the after photos is recorded but held back from approval until they come in; missing after photos show on the manager's morning list. Set `JIMMY_PHOTO_STEP_TYPES` to limit which step types need photos (default: every vendor step).
- **Everything logged**: every message, field change (old and new value, who caused it), date change, location change, move, decision and run goes into the append-only `events` table. The database refuses updates and deletes on it.
- **One text per vendor per run**: late cars, check-ins, nudges, photo requests and invoice requests for the same vendor go out as one message.
- **Nightly backup** (`python -m jimmy.cli backup`): all Kintone apps, new events, messages and moves as gzip JSON, to Backblaze B2 (turn on 90-day Object Lock on the bucket).
- **Health**: `/health` alerts Marc if no hourly run finished in 90 minutes during texting hours; a failed run texts Marc.

## Running locally

```
pip install -r requirements.txt
python -m pytest -q                 # tests on fake Kintone/Twilio data
python -m jimmy.cli demo            # a simulated week, prints every message
JIMMY_FAKE=1 uvicorn jimmy.app:app  # web service on fake data
```

## Deploying on Render

`render.yaml` creates the web service, the hourly job, the nightly backup job and the Postgres database. Enter the secret values in the Render dashboard (never in git). Point Twilio's incoming-message webhook at `https://<web service>/twilio/sms` and Postmark's inbound webhook at `https://<web service>/email/inbound?token=<JIMMY_INBOUND_EMAIL_SECRET>`.

## Kintone

Recon Steps are a table inside the Inventory app (set `KINTONE_CAR_APP_ID`, leave `KINTONE_STEPS_APP_ID` empty). Each write sends the whole table back with row ids and the record revision, so no row is dropped and a change someone made in the meantime is never overwritten.

Field codes default to the ones suggested in the field spec (`jimmy/kintone.py`, `FIELD_MAP`). When the real export arrives, put differences in a JSON file and set `JIMMY_FIELDMAP` to its path. Jimmy never writes Purchase Price, Floored Date or Date We Paid (Grok's fields).

Settings that need names from the Team list: `JIMMY_DEPARTMENTS` (e.g. `Parts=Joey ...;Detail=...`), `JIMMY_DISPATCHER` (optional; otherwise every Team member with role Driver gets moves), `JIMMY_ESCALATION_OWNER` (default Ben Catanese), `JIMMY_ESCALATION_BACKUP` (Marc Rubino).

## Not built yet (by plan)

Bill approval texts (managers up to $1,000, then owners; second quote over $1,000 except parts), vendor digest and one-tap car pages, check-in and final check, dashboards, goals and the Monday scorecard, Version 2 purchase and sale verification.
