# CR tracker (Office > CR tracker)

Marc, Dec 21: "Cars need a CR once they're on the runlist but I want a page that can show a list of all cars and their
CR status as sometimes they don't sell and we need to redo them. The CR is a critical step before the sale."

Code: `jimmy/crtrack.py`. Tests: `tests/test_crtrack.py`.

## Which CR

The CR the car is **sold** on. It is not the Incoming CR we bought the car on (`crdrop.py` compares the two).
The newest date wins; on the same date, the one saved in Jimmy wins:

1. Kintone's CR, CR Date and CR Notes, read live. Jimmy finds the fields by name; an owner can pick others on
   Settings > Inventory fields > Purchase info. The last uploaded Inventory export stands in when a car has none of them.
2. A CR saved on the tracker, or a sale CR typed for CR drops that differs from Kintone's.

A CR date in the future (a typo) is flagged and never beats a real one.

## Statuses

| Status | When |
|---|---|
| Needs CR | On a run, with no CR, or a CR date and no number |
| Redo CR | Someone tapped Redo; the Kintone note says FIX, NEEDS NEW CR or RE-CR (not DO NOT FIX); the CR is over 30 days old; or it is dated before we bought the car |
| Decide | It ran since its CR and didn't sell, or the Kintone note says SKIP though it's on a run |
| CR good | On a run and none of the above |
| No CR needed | Marked by hand on the tracker |
| Not on a run | No Target Run Date from today on, or pulled from that run |

"On a run" is the auction list's rule (Target Run Date, with holiday moves). Which sales a car ran in comes from the
run lists Jimmy has kept since Dec 21 (`runlist:<sale>`); pulled cars don't count. CR still good holds until the car
runs again or passes the age limit. Redo clears when a newer CR comes in.

## Who gets them done

Rob manages the CRs for now (Marc, Dec 21). One item on his daily list, "CRs for the <sale> run", names every car on the
next run without a good CR, and goes away as they get one. No extra text. An owner can pick someone else on the same
settings card.

## Where things are kept

Jimmy's database only (kv `crt:<car id>`), logged as `cr_tracker`. Nothing is written to Kintone and no texts are sent.
Owners, managers and CR Disputes change things, Billing looks, vendors never see it. The age limit is on
Settings > Auction sheet & Ask Jimmy > CR tracker.
