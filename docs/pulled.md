# Cars pulled from the run (Dec 21)

Marc: "anything pulled from the run list needs to be flagged on a dashboard for the week ... tracked by the week,
why it was pulled ... on the recon dashboard ... reset after each sale but always accessible in reports ... put the
reason on the tile." Code: `jimmy/pulled.py`; tests: `tests/test_pulled.py`; video: `/training/pulled`.

## What counts as a pull
One car taken off one sale's run, kept in Jimmy's database (`kv pulled:<sale>:<car id>`): reason, note, who, when,
how it was found, where the car was, Manheim told (no / yes with who and when / not needed), new run date.

* **By hand:** recon board > "Pull a car from this run" (managers and owners): stock or last 6 of the VIN, reason,
  note, new run date (next sale, or decide later) and "Manheim already told". Next sale writes the Target Run Date.
* **Failed final check** on a car set for this week's sale that is already at the auction, or failed on/after the
  cutoff day. Earlier in the week a failed final is only off track (it can still be redone in time).
* **Run date moved** off this sale during its week, by anyone, in Jimmy or Kintone (`watch()` remembers each sale's
  run list every run). "Who" = the last person who changed the Target Run Date in Jimmy, else "Kintone".
* **Not ready at the 6 PM cutoff:** every car still on the list with open recon, no check-in, or a failed last
  final check (Manheim told = not needed, and no texts, so the cutoff doesn't flood anyone).

## Where it shows
* Recon board (dashboard + managers' own board link): red tile with the reasons + "Manheim not told" count, the
  card with each car and buttons (Manheim told, Wasn't on their run, Back on this run), and a red "Pulled from ...
  run: reason" tag on the car's tile in Cars by step. Only the current sale; starts over the day after the sale.
  The shared board link (no person) shows the card without buttons.
* Reports > Pulled from run: all weeks, counts by reason, each week's cars.
* Auction list: PULLED + reason in the Ready column, "Pulled from this run" list for cars whose date already moved;
  no driver move to the auction (an open one is cancelled).
* Texts: when Manheim must be told (car at the auction, or pulled after the cutoff), one text to the person who
  pulled it and the escalation owner with their board link. Never in read-only mode.
