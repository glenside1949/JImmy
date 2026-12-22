# Carfax & CRs (Office > Carfax & CRs)

Marc, Dec 22: "We need to automatically bring in the carfax and condition reports from our google drive then digest them."

Code: `jimmy/carreports.py`; the reading prompts are in `jimmy/brain.py` (`CR_SYSTEM`, `CARFAX_SYSTEM`), and Marc's own
extraction prompt, `docs/condition-report-prompt.md`, is used as the rules for the damage rows. Tests: `tests/test_carreports.py`.

## What it does

Every hour (and on **Check now**) Jimmy lists the Carfax folder and the Condition Reports folder in Google Drive, matches
each new PDF to a car in stock, has Claude read it, and fills in what's blank on the car page and the check-in form:

- **Condition report:** the damage items (Pre-Existing Conditions), the grade (Incoming CR), the light when the report shows
  one, and the PDF itself. A warnings box lists structure items, warning lights and other serious things.
- **Carfax:** a short note (damage, owners, title, recalls, warranty, service records), the last service date, and the PDF.

What's in Kintone always wins. Values from a report say "(read from the report)". Final inspection's known issues include
the damage items, as they do when they're typed in Kintone.

## Matching a file to a car

1. The full VIN in the file name. 2. The last 6 or more characters of one, if only one car in stock fits
(`Condition_Report_Z900294.pdf`). 3. A VIN printed inside the PDF that is one of our cars'. 4. A person types the stock number.

Files with no car wait and are tried again every hour, at no cost. Files saved more than 45 days before we bought the car
are from an earlier time we owned it and are skipped. The newest file of each kind counts. The same file is never paid for
twice. If the VIN inside isn't the car's, nothing is filled in until a person says so.

## Who does what

Whoever has the **Carfax & CRs** role (Settings > People) gets the work on their daily list. The first time this runs, Connor
gets the role because he saves the files; after that only People decides. While nobody has it, it goes to whoever manages the
CRs. Someone with only this role can sign in to the dashboard for this page alone. Owners, managers and CR Disputes can press
the buttons too; Billing looks; vendors never see any of it.

## Cars missing a report

Marc, Dec 22: "When a car comes in it immediately needs a carfax and CR ... Any car without the carfax and cr should be on
that list."

- Every car in stock with no Carfax or no condition report is on **Cars missing a report**, saying which one. Kintone's own
  Carfax, Carfax Notes, CR file or Pre-Existing Conditions count as having it; an Incoming CR grade alone doesn't.
- On the daily list it is **one item** for all of them. New cars (bought or first seen in the last 7 days) are named first
  and put the item near the top; the older ones are a count.
- A car drops off by itself when the report is read or typed in Kintone. **Not available** takes one report off for one car,
  with the person's name; **Undo** puts it back.
- **Texts:** when new cars come in, one text covers all of them, at most every 2 hours and only in texting hours. The cars in
  stock when this started are never texted. A car shows on the list within minutes of being in Kintone; the text goes with
  the hourly check.

"Need a look" means: the number of rows doesn't match the report's own count, there is no condition section, the wrong VIN,
a structure or other serious item, total loss, structural damage, airbags, title brand, odometer problem, moderate or severe
Carfax damage, or a file that couldn't be read after 3 tries. An open recall shows on the car but isn't on the list.

## Settings (Settings > Kintone & Jimmy Lists)

The two folder links, the monthly dollar limit ($100 to start), and **Also write what Jimmy reads into
Kintone**, off to start. When on, it fills only blank Pre-Existing Conditions, Incoming CR, Carfax Notes and Last Service
Date, and leaves out a condition report whose count didn't check out until a person presses Checked. Nothing is written in
read-only mode.

## Setup

1. Share both folders with Jimmy's Google address (shown on the settings card) as **Viewer**.
2. In the same Google Cloud project as Jimmy's key, turn on the **Google Drive API** (APIs & Services > Library).

## Not built

Reading Red/Green lights and comments from Connor's Excel. "A Carfax and a CR required to finish check-in" is Marc's call.
