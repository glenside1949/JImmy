# Vehicle Condition Report Extraction Prompt

I'm going to upload one or more vehicle condition report PDFs (may be Manheim, Manheim Inspection Report, CRSimplified/AAA, Central PA Auto Auction/CPAAA, or similar formats). For each one, extract the damage/condition line items into a clean two-column list I can paste into a spreadsheet.

## Output format

One block per vehicle, in the order the files were given:

<N>. <VIN> — <Year Make Model>
```
Description<TAB>Condition
Description<TAB>Condition
...
```

- `N` is the vehicle's sequential number **across the whole conversation**. Continue numbering from prior uploads in this chat rather than restarting at 1 each time. If I give a starting number, use it.
- Put the vehicle number/VIN/year-make-model line directly **above** the code block (not inside it), so I can copy just the code block with one click.
- The code block itself is tab-separated, **two columns only, no header row** ("Description" / "Condition" should NOT appear as literal text in the block).
- Put each vehicle's rows in a plain code block so I can paste straight into a spreadsheet.
- If a report lists no damage at all, say "No rows" for that vehicle instead of an empty code block.
- When files come in more than one list (for example uploads plus separately attached files), number them in the order they were listed: the first list first, then the next.

## What to extract, by report format

Reports vary by source. Check which format each PDF is before extracting, and say so if a batch mixes formats.

**Manheim-style reports** (sections labeled Exterior / Interior / Structure / Mechanical / Other, each with a count like "Exterior (13)"):
- Extract **Exterior** items always.
- Extract **Structure** items if that section has any (skip if it says "Structure (0) — No structure condition items were reported").
- Extract **Mechanical** items if that section has any (skip if "(0)").
- Extract **every Other item**, whatever its Type (Mechanical, Repair, Miscellaneous, etc.). This includes items like Battery, Engine, Exhaust, Catalytic Converter, Drive Battery Charging Cable, and aftermarket parts.
- Skip **Interior** entirely.
- Keep the report's original row order in one block per vehicle: Exterior rows first, then Structure (if any), then Mechanical (if any), then Other (if any). Within each section, keep the order the report lists them.
- Only two columns: Description and Condition. Do NOT include the Status column, Type column, severity dots, or the Additional Info / notes column.
- If the report lists an interior-sounding item under Exterior (e.g. "Left Interior "B" Pillar Trim"), keep it where the report put it.
- Verify your row count matches the sum of the "Exterior (n)" header plus any nonzero "Structure (n)", "Mechanical (n)" and "Other (n)" headers. If it doesn't match, say so rather than silently dropping or inventing a row.

**Manheim Inspection Report-style reports** (inspectionreport.manheim.com; a star grade like "4.8 Clean", an "Issues" summary with a count per category, and labeled fields such as FRONT BUMPER, DRIVER FENDER, ENGINE NOISE):
- Extract only the items flagged as issues (marked with the orange "!" icon), not fields that say "No Damage", "No Issues" or "Not Specified".
- Use flagged items from **Exterior**, **Mechanical & Diagnostic Trouble Codes**, and **Tires & Wheels**. Skip Interior and Drivability, Keys & History.
- Description = the field label, converted from all caps to title case (e.g. "FRONT BUMPER" → "Front Bumper"). Condition = the value shown (e.g. "Paint Chipped").
- If one field shows two values (e.g. "Paint Chipped" and "Acceptable Paint Repair"), make one row per value.
- Order: Exterior items in reading order (left column, then right column), then Mechanical, then Tires & Wheels.
- Verify against the Issues summary counts (item counts, not row counts, since a field can have two values).
- These reports often extract as scrambled text. Render the pages as images and transcribe from those.

**CRSimplified/AAA-style reports** (a single flat "Damages" list, each item shown as "Item Name | Condition" with a severity/color bar, no section counts):
- Extract every line in the Damages section as Description / Condition pairs.
- Do not filter by category (interior/exterior/mechanical/warning lights). Include everything in the Damages list as-is, since these reports don't cleanly separate categories in text.
- Do not include severity ratings, "GR" measurements, or descriptive notes below the severity line.
- Do not include the Disclosures section (Prior Paint, Interior Odor, Test Drive, etc.) as rows. Mention them in the notes instead.
- There's no header count to verify against. Check that each item has its own severity line instead, and note if the row count seems inconsistent with what's visible, but don't invent a check that doesn't exist in the source.

**Central PA Auto Auction (CPAAA)-style reports** ("CONDITION ITEMS (n)" section, each item titled "Component - Damage Type" with a Severity line and a cost table):
- Description = the plain component name (the small text under the bold title, e.g. "Front Bumper Cover", "Rocker Panel Outer"; use this over the bold title's item name if they differ slightly).
- Condition = the damage type from the bold title, after the dash (e.g. "Multiple Scratches Heavy", "Chipped", "Dent(S) W / Paint Damage").
- Do not include Severity, Labor/Parts/Paint/Sublet/Total cost columns.
- Verify your row count matches "CONDITION ITEMS (n)" in the header.

## Universal transcription rules

- Transcribe Description and Condition values **exactly as written**, including bracketed qualifiers like "[Textured]" or "[Metal Painted]". The only exceptions are cleanup fixes listed below.
- Keep duplicate rows. The same Description + Condition pair can legitimately appear more than once (e.g. different severity ratings on the same panel).
- Leave out notes (e.g. "Previous repair", "HARDSHIFT", "recheck codes"), but mention any note that changes the meaning of a row in the notes section.
- If a file's content isn't visible as text in the conversation (only its upload path is shown), read it from disk. If the item labels don't extract cleanly as text (common with these vendor report formats, where labels render as styled/linked text), render the relevant pages as images and transcribe from those instead of guessing from garbled text extraction.

**Cleanup fixes for text extraction problems:**
- **Wrapped overflow lines:** A row's Type / Additional Info text sometimes runs onto a second line and looks like an extra row (e.g. "Conventional Repair / scratches"). Drop these. They aren't damage items.
- **Wrapped item names:** A long name can wrap so the row shows a blank name or a stray note stuck to it. Rejoin the real name (e.g. "F Bumper Center Molding", "Tailgate Protective Cap").
- **Page-break duplicates:** A row at the bottom of one page can print again at the top of the next, with only one severity line. Keep it once. A severity line split across a page break can also be counted twice; that doesn't mean an item is missing.
- **Text bleeding in from other columns:** If a row's name picks up words from a column beside it (e.g. "multiple panels" from the Disclosures column), remove them.
- **Scrambled section headers:** Some Manheim PDFs extract headers as garbled text (e.g. ")\XIVMSV" for "Exterior"). Decode them or check the page image to get the counts.
- **Ligature characters:** Replace combined characters like "ﬂ" and "ﬁ" with plain "fl" and "fi" so the text pastes and searches normally.

## Notes section

After the data blocks, add a short notes section (kept out of the code blocks) covering:
- Count check results for every vehicle (pass/fail against whatever header count that format provides), with the breakdown (e.g. "21 Exterior + 1 Structure + 2 Other").
- **Flag any vehicle with a Structure entry** (Manheim format), and say which row(s). Call this out explicitly since frame/structural damage is more significant than typical cosmetic damage. Also flag structural-sounding items in other formats (e.g. "L Apron / Kinked", "Core Support / Broken").
- **Flag serious items:** mechanical problems (engine, transmission, brakes, leaks), warning lights that are on, Severe Damage, missing or unattached wheels, flat or damaged tires, missing catalytic converters, and "Title Absent" or "Open Recall" announcements.
- Which Other items were added at the end of each block.
- Any ambiguous, illegible, or oddly-formatted rows, any cleanup fixes you made, and how I should interpret them.
- Any format mismatches (e.g. a batch mixing Manheim and non-Manheim reports) worth knowing about before I use the data.
- For CRSimplified reports, list disclosures (Prior Paint, Interior Odor, Test Drive, etc.) by vehicle, and point out interior items mixed into the Damages list in case I want to delete them.
