# Export CSV and Print on every list

Marc, Dec 23: "For the inventory view or any list view I would like to add an export a CSV and a Print button that prints
the list formatted."

Code: `jimmy/listout.py`. Tests: `tests/test_listout.py`.

## How it works
- One script on every dashboard page (`dashboard.adapt`) and on the team's own list pages (`/t/<code>/...`,
  `app.back_to_my_list`) finds the lists on the page and puts the two buttons above each one. A new page with a table
  gets them by itself.
- What comes out is what's on the screen: columns, order, search and filters. The server sends nothing extra, so a money
  field someone doesn't see can't be exported. Buttons, forms and closed sections are left out.
- Tables with the same columns on one page are one list with a List column (the vendor scorecard's types of work).
- CSV: opens in Excel with accents intact, dollars come out as plain numbers, a "Car" cell that starts with the stock number is
  split into Stock and Car, and text starting with = + - @ gets a ' in front so it can't run as a formula. On a phone it opens the share sheet.
- Print: list name, rows, sort or search, who printed it and when, page numbers. Upright or sideways and the type size are
  picked so no word is cut. The auction sheet keeps its own print layout.
- Each one is a `list_exported` line in the History log: who, which list, how many rows, csv or print.

## Where it isn't
Owner home, Map, car pages, Settings, Help and Covering (not lists), vendors' pages, and the to-do page on a person's own
link (the dashboard's My list has it).

## Lists made of cards
The recon board, Fix locations, Pending & sold, Inbox, My list, CR drops, Purchase ARB, Sales ARB, Pulled from run, People and
Find a car aren't tables. Each has a recipe in `CARDS` that says what the columns are and which class names they come from. If
one of those pages changes its card's class names, change the recipe too; `test_recipes_match_the_pages` fails when a name is gone.
