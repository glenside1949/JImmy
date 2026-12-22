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

Owners, managers and CR Disputes press the buttons; Billing looks; vendors never see any of it. One item on one person's
daily list when something needs a look: the person picked in Settings, else an Owner named Connor. No texts.

"Need a look" means: the number of rows doesn't match the report's own count, there is no condition section, the wrong VIN,
a structure or other serious item, total loss, structural damage, airbags, title brand, odometer problem, moderate or severe
Carfax damage, or a file that couldn't be read after 3 tries. An open recall shows on the car but isn't on the list.

## Settings (Settings > Kintone & Jimmy Lists)

The two folder links, who gets the list, the monthly dollar limit ($100 to start), and **Also write what Jimmy reads into
Kintone**, off to start. When on, it fills only blank Pre-Existing Conditions, Incoming CR, Carfax Notes and Last Service
Date, and leaves out a condition report whose count didn't check out until a person presses Checked. Nothing is written in
read-only mode.

## Setup

1. Share both folders with Jimmy's Google address (shown on the settings card) as **Viewer**.
2. In the same Google Cloud project as Jimmy's key, turn on the **Google Drive API** (APIs & Services > Library).

## Not built

Reading Red/Green lights and comments from Connor's Excel. "A Carfax and a CR required to finish check-in" is Marc's call.
