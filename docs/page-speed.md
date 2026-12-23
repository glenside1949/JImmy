# Page speed

Marc, Dec 22: "the system seems very slow today to open each screen", the day after vendors and the whole
team started. Measured that morning on the live site: a page that does nothing took 0.5 to 2.9 seconds.

**Causes**
1. Every request (pages, pictures, the health check) first applied about 60 owner settings with one database
   trip each, on the one thread that hands out all pages. So clicks queued behind each other.
2. A save, or a text or email Jimmy was reading, held that same thread until Kintone or Claude answered.
3. Every save threw away the kept copy of all open cars, so everyone's next page read them all from Kintone.
4. Some pages asked the same thing once per car or person (People 580 and Map 476 database trips).

**What changed**
- `db.keep_settings()`: all `setting:` entries in one read, kept 5 seconds, dropped on every save. Web service only.
- `offloop.py`: form saves, texts and emails run on worker threads, still one at a time.
- `speed.Recent.touch()`: after a save only that car is read again; pages opened together share one read.
- `db.get()` and the list reads are read once per page; Kintone field matching is remembered.
- The sign-in buttons take one press ("One moment...").

**Rule for new code:** keep owner settings under `setting:` keys, read them with `db.get`, and don't put a
database read in a loop over cars or people without `speed.memo` / `speed.rows`.

**Render sizes** (Dec 22, 2026): website `1c-2g` (1 CPU, 2 GB), database `0.5c-1g` (0.5 CPU, 1 GB; it was 0.1 CPU).
The database made the difference: My list went from about 3.5 seconds to 0.7, the board's Refresh from 9 to 4.6.
After changing a size in Render, change `render.yaml` to match, or its next edit puts the old size back.

**Recon board and Owner home (Dec 22):** `savedpages.py` works both out in the background every 5 minutes and they
open from that copy, with "Updated 9:20 AM" and a Refresh button. After a change on the board itself, or for one
location, the page is worked out live. A copy older than 20 minutes is never shown. Live that morning, before this:
board 9 to 14 seconds, Owner home about 6.
Your own save shows on your next opening; everyone else's copy is redone within about a minute and a half of any save.

Also Dec 22: each vendor's record, each estimate and each step's photos are read or worked out once per page
instead of once per to-do, which halved the board, Owner home, My list and People.

**The other heavy pages (Dec 22, later):** Costs looked every line up twice (143 trips on test data, now 20). Vendors,
Settings and People read one entry per vendor or person: `db.get()` now reads a whole kind ("welcome:", "agreement:")
once a page asks for a fourth entry of it. Arbitration reads all its photos and videos once instead of per row.

**Is it the website or the database?** Each page's `Server-Timing` header gives its total time, its database time
and the number of trips (browser tools > Network > the page > Timing). GitHub > Actions > Deploy to Render > Run
workflow > status prints the website's size, CPU and memory. Dec 22: moving the website from 0.5 to 1 CPU left My
list at about 3.5 seconds, which points at the database (0.1 CPU).
