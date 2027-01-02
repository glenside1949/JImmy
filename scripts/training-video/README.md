# Remaking the training videos

The videos at /training/team, /training/process, /training/billing and /training/vendors (see `jimmy/training.py`, `docs/training.md`) are made
from Jimmy's real pages with the fictional sample data (`jimmy/mockup.py`, `jimmy/dashboard_mock.py`).
Remake them when the pages change enough that the videos look out of date.

Needs: Python with `requirements.txt`, Node with Playwright and Chromium, ffmpeg, Inter fonts, and the
offline voice: `pip install kokoro-onnx soundfile` plus `kokoro-v1.0.int8.onnx` (saved as `kokoro.onnx`) and
`voices-v1.0.bin` (saved as `voices.bin`) from github.com/thewh1teagle/kokoro-onnx releases, in `$KOKORO_DIR`.

From an empty work folder (S = this folder, R = the repo root):

    python $S/mkmedia.py                                      # made-up photos and documents
    PYTHONPATH=$R JIMMY_FAKE=1 python $S/serve.py 8765 &      # sample Jimmy on 127.0.0.1 only (writes codes.json)
    node $S/capture.js && node $S/phones.js                   # phone-size screenshots -> shots/, meta.json
    node $S/capture_process.js                                # car process screens (after the two above)
    node $S/capture_billing.js                                # billing office screens (dashboard at 1280x800 + phone)
    python $S/voice.py                                        # voiceover per scene -> audio/ (mkdir audio first)
                                                              # audio/cache/ keeps one wav per voiceover text: keep it, and only new
                                                              # or changed scenes get voiced next time (~1 min each)
    python $S/compose.py vendor staff process billing && python $S/vtt.py   # vendor/staff/process/billing.mp4 + captions
    ffmpeg -ss 2 -i vendor.mp4 -frames:v 1 -vf scale=1280:-1 vendor.jpg   # posters (same for staff)

Copy them into `jimmy/static/training/` as `vendors.*`, `team.*` (staff -> team), `process.*` and `billing.*`. `compose.py` needs
the G49 logo as `logo.jpg` in the work folder (the sample server serves it at /jimmy.jpg).

The team and vendor videos also use screens from `capture_process.js` (`p_checkin_arb`, `s_waiting`, `v_waiting`, `s_parts_loc`),
so run it before composing them. `capture_process.js` also sets up the sample's roles by location (Dec 17: Parts at Manheim,
Wyandotte Road and Salem, an inspector for Salem) and gives the sample cars processing locations, for the People, check-in
and Reports > Locations screens. `serve.py` swaps in a stand-in Cloudflare Stream so the final inspection shows the walkaround
recorder; `capture_process.js` answers the phone's upload itself and shows a stand-in player on the buyer page, so nothing
leaves the machine. `mkmedia.py` makes a 2-minute test-pattern walkaround video (needs ffmpeg).

The words (on-screen captions and the voiceover) are in `scenes.py`. `serve.py` is a local test harness: it
turns off read-only and has a `/preview/run` hook that runs Python inside the sample, so never deploy it.
Never film real data: the pages must come from the sample.

Say VIN as one word: write `vin` in a scene's `vo` (the voice spells out `VIN` letter by letter); `vtt.py` writes
it back as VIN in the captions.

The billing video (Marc, Dec 17) is mostly dashboard screens. Since Dec 17 it also films a bill with no stock number (`d_nostock`), a paid invoice (`d_paid`) and the "Paid or not?" card (`b_paid`). `capture_billing.js` signs Bea Billing (role Billing) in
with a cookie, moves the sample clock to Fri 12/18 (the first day costs go in Jimmy), and marks a shot `desk: true` in
meta.json; `compose.py` shows those in a monitor frame (still, with highlights) instead of the phone. Run it on a fresh
sample server: it enters costs, so a second run on the same server finds them already there.

## Inbox feature video (Dec 19)

A short feature video for Cars > Inbox (`jimmy/inbox.py`), words in `scenes.py` MAILDESK. It doesn't use
`serve.py`: `maildesk.py` builds its own sample Jimmy in memory (sample emails from Manheim, Ace Transport and a bank,
a sample "Kim Office" with the Inbox role) and saves each page as HTML, and `maildesk.js` films them:

    PYTHONPATH=$R python $S/maildesk.py && node $S/maildesk.js     # html/ -> shots/ + meta.json
    python $S/voice.py maildesk && python $S/compose.py maildesk && python $S/vtt.py maildesk

## Billing update: costs now that Kintone's are in Jimmy (Dec 21)

A short billing video for /training/costs (Marc, Dec 21), after Bring over Kintone costs (`jimmy/kintonecosts.py`).
Words in `scenes.py` KINTONECOSTS. Like the Inbox video it builds its own sample Jimmy in memory (Bea Billing,
owner Ben, Kintone boxes with vendor fields on three cars) and films it with `maildesk.js`:

    PYTHONPATH=$R python $S/kintonecosts.py && node $S/maildesk.js                    # html/ -> shots/ + meta.json
    python $S/voice.py kintonecosts && python $S/compose.py kintonecosts && python $S/vtt.py kintonecosts

Copy `kintonecosts.*` into `jimmy/static/training/` as `costs.*` (poster: `ffmpeg -ss 2 -i kintonecosts.mp4 ...`).

## Pending & sold (Dec 22)

`pages.py pendingsold` films Status on the car page and Office > Pending & sold (`jimmy/carstatus.py`); words in
`scenes.py` PENDINGSOLD. The car page video was filmed again the same day, because Status and the notes moved to the top.

## Money page videos (Dec 21)

Marc (Dec 21): "make videos for each of the pages", then "all pages should have a video". One short video per
page: Cars > Purchase ARB (`purchasearb`), Cars > Sales ARB (`salesarb`), the car page's Purchase and floor plan
card (`carmoney`) and Cars > Deal Jacket Closing (`dealjacket`). Each page shows its own video at the top
(`training.page_link`). Words in `scenes.py` PURCHASEARB, SALESARB, CARMONEY, DEALJACKET. Like the Inbox video,
`moneypages.py` builds its own sample Jimmy in memory (made-up cars, Kate Claims with Purchase ARB, Rick Returns
with Sale ARB, Bea Billing, a sample NextGear report, Kintone exports and a Manheim remittance) and `maildesk.js`
films it. One empty work folder per video:

    PYTHONPATH=$R python $S/moneypages.py purchasearb && node $S/maildesk.js
    python $S/voice.py purchasearb && python $S/compose.py purchasearb && python $S/vtt.py purchasearb

Copy `<name>.mp4/.vtt` into `jimmy/static/training/` and make the poster (`ffmpeg -ss 2 ...`). Film once more after
the posters are in: the pages show their own poster on the "Watch how this page works" card.

## Page videos (Dec 21, "all pages should have a video")

One short video per page, shown on the page itself (`training.page_link` card, or `training.slim_link` on the car
page and the to-do page). `pages.py` runs the whole app in-process on the same sample as the team and process videos
(no server) and saves each page as HTML; `maildesk.js` films it (phone shots as the screen looks after scrolling, so
sticky bars stay put). Every section heading gets an id like `#h-where-it-is` for pointing at it. Words in
`scenes.py` (FIXLOC, CARPAGE, BOARD, MYLIST ...; `autopan` opens a phone shot on its first ringed box):

    PYTHONPATH=$R python $S/pages.py carpage && node $S/maildesk.js
    python $S/voice.py carpage && python $S/compose.py carpage && python $S/vtt.py carpage

`pages.py auction`, `people`, `home`, `map`, `underwater`, `crdrops`, `crtracker`, `carreports`, `registerlist`, `accrual`, `notthere`, `tofinish`, `inventory`, `statements`, `manheim`, `auctionsheet`, `days`, `locations`, `vendors` (kind `scorecard`), `ask`, `builder`, `asks`, `cover`, `settings`, `roadmap`, `consent`, `agreement`, `activity`, `help` and `about` film those pages the same way (`money_sample()` adds made-up purchase prices, MMRs, CRs and Manheim/NextGear files). The Costs and
Invoices page videos (COSTSPAGE, INVOICES) reuse the billing video's scenes and shots: run `capture_billing.js` on a
fresh sample server, then `compose.py costspage invoices` in that folder.

After a new video's poster is in `jimmy/static/training`, film its page again so the page shows its own video card.

`python $S/pages.py dump` saves every page of the sample, full length, to look at before writing a new video.

## Training video views (Dec 21)

Reports > Training video views (`jimmy/watchstats.py`), words in `scenes.py` VIDEOSTATS. `pages.py videos` adds
sample plays (named and not known) and saves the page:

    PYTHONPATH=$R python $S/pages.py videos && node $S/maildesk.js
    python $S/voice.py videostats && python $S/compose.py videostats && python $S/vtt.py videostats

## Cost review (Dec 21)

`pages.py costreview` puts seven sample cars with cost boxes on Friday's sale and signs Bea Billing in on Thursday 12/17;
words in `scenes.py` COSTREVIEW.

## Auction results (Dec 24)

`pages.py auctionresults` sells six sample cars on Friday 12/18 and leaves five with no result; words in `scenes.py`
AUCTIONRESULTS.

## Dec 21 notes

- The vendor job card (PR 117) says "stock 254901, Body work" and keeps Waiting on something under Something else; the
  capture scripts look for those. Shots scroll back to the top before the full-page screenshot, so the pinned
  "Back to my list" bar (PR 158) stays at the top instead of floating over the form.
- A scene's fixed `pan` that no longer shows its ringed boxes (the page grew) falls back to panning from the first
  ringed box to the last (`compose.py`), so a longer page doesn't film empty space.
- Moving a car by text (PR 160) is in the team video (`s_movetext`, `phones.js`) and Fix car locations (`fl_text`, the
  real reply from `fixloc.text_move`).

## Titles (Dec 21)

Office > Titles (`jimmy/titles.py`), words in `scenes.py` TITLES. `pages.py titles` adds made-up title data to the sample:

    PYTHONPATH=$R python $S/pages.py titles && node $S/maildesk.js
    python $S/voice.py titles && python $S/compose.py titles && python $S/vtt.py titles

## Team scorecard (Dec 22)

Reports > Team scorecard (`jimmy/teamscore.py`), words in `scenes.py` TEAMSCORE. `pages.py teamscore` adds two sample weeks of work.
Its Not using Jimmy scene, and the vendor scorecard's, come from `usage_sample()`.

## YouTube (Dec 21)

Nothing to do by hand: once a remade `<kind>.mp4` is merged and deployed, the nightly job uploads it to Glenside's
YouTube channel as Unlisted and retires the old copy (`jimmy/youtube.py`, docs/youtube.md). A brand-new video kind
in `training.VIDEOS` goes up the same way. Keep the title in `training.VIDEOS` stable: it's the YouTube title too.

## Jimmy for drivers (Dec 22)

`/training/drivers`, words in `scenes.py` DRIVERS, filmed by `pages.py drivers` (a made-up blue Jeep, stock 254906):

    PYTHONPATH=$R python $S/pages.py drivers && node $S/maildesk.js
    python $S/voice.py drivers && python $S/compose.py drivers && python $S/vtt.py drivers

## Auction list: run order, Change date and no-sales (Dec 23)

`pages.py auction` gives the sample cars run numbers, films a drag part way, a typed number, Change date and the cars that
didn't sell (the sample clock moves to Friday 5 PM). The Cars that didn't sell page (`jimmy/nosale.py`) links the same video.

## Profit recommendations (Dec 25)

Reports > Profit recommendations (`jimmy/profitplan.py`), words in `scenes.py` PROFIT. `pages.py profit` fills the page with made-up sales
and one recommendation the owners said yes to five weeks earlier. The file and kind are both `profit`.
