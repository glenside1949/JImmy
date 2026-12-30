# Replacing Kintone (Marc, Dec 30, 2026)

Jimmy asks Kintone a handful of questions over the web (`RealKintone` in `jimmy/kintone.py`). `carbook.Client` answers the same questions
from Jimmy's own database, with the same record numbers, field codes and table row ids. So everything saved by car keeps
belonging to its car, and no page had to change. One setting, `setting:car_records` (`kintone` / `jimmy`), says who answers.

| File | What it does |
|---|---|
| `jimmy/carbook.py` | The records, Kintone's search language, saving, attached files |
| `jimmy/calcfields.py` | Kintone's calculated fields. One that got any car wrong in the check is not used and keeps its value |
| `jimmy/carcopy.py` | The copy, the check, the switch, going back, and the page |
| `jimmy/addcar.py` | Cars > Add a car, and Edit vehicle fields on a car's page |

## The steps

1. Settings > Move off Kintone > **Start copying**. The `jimmy-reports` cron job (every 15 minutes) copies for up to 8 minutes a run and
   at most 6,000 questions a day (Kintone allows 10,000 per app). Kintone is only read. Records take minutes. Files and
   comments take one question each, so 26,000 cars need several days.
2. The check runs by itself every 6 hours, or with **Check it now**.
3. Everyone stops typing in Kintone. **Switch to Jimmy** catches up, checks again, and switches only if every car matches. It
   refuses in read-only mode.
4. Files not copied yet still open from Kintone, so the account has to stay until the page says everything is out.
5. **Go back to Kintone** is always there while the account exists. Changes made in Jimmy meanwhile are listed in `inv_changes`
   and have to be typed into Kintone. The next switch starts with a fresh copy.

## Good to know

- Files count as copied only in the online photo storage (BACKUP settings), never on the server's own disk.
- After the switch a copy never writes over a car Jimmy has. New cars typed into Kintone by mistake can be brought in; changes are listed.
- Not copied: other Kintone apps, and Kintone's own change history of each record.
- The nightly backup has every record in `inventory.jsonl.gz`.
- New cars get numbers from 1,000,001 up.
- Tried on Postgres with 26,000 made-up cars: about 110 MB; saves and page reads well under a second.
