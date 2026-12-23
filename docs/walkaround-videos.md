# Walkaround videos (Cloudflare Stream)

Marc, Dec 16: walkaround videos used to be uploaded to YouTube and the link pasted
into Kintone. Now the final inspector records them in Jimmy, and buyers at the sale
watch them on a public Glenside page.

## How it works

Every video is named **Glenside Auto Sales - VIN - Year - Make - Model** (Marc, Dec 16): the
name in Cloudflare, the title of the buyer page and the "Video name" column of the CSV.

1. On the final inspection, the inspector taps **Record or pick walkaround video**.
   On a phone this opens the camera or the photo library.
2. The phone copies the video into the browser's own storage (seconds), then sends it straight to
   Cloudflare Stream in 5 MB pieces (the tus protocol). Jimmy's server never handles the video file.
3. When it says **Kept on this phone**, the inspector saves the inspection and goes to the next car.
   Every Jimmy page carries on sending (see below). The car passes once Cloudflare has the whole video
   and can play it. Jimmy then writes the car's public link,
   `https://jimmy.glensideauto.com/v/<stock>`, to the car page, Kintone's
   `walkaround_video` field and the auction list.
4. `/v/<stock>` is public with no sign-in: Glenside header, the car, stock and VIN, and the
   Cloudflare player, which works on any phone or computer. Link previews in texts show the
   video's thumbnail. A new final inspection replaces the video, and the link stays the same.
5. **Export:** the auction list has **Download walkaround video links (CSV)**. It lists
   stock, VIN, year, make, model, color, miles, the video name and the link for every car in that sale.
   It's at `/dashboard/auction/videos.csv?sale=YYYY-MM-DD`, or `/t/<code>/auction/videos.csv`.

A YouTube link still works as a backup ("Or paste a YouTube link instead"), and it's the
only option until Cloudflare is set up. The car still gets the same `/v/<stock>` link,
which then plays the YouTube video.

## Sending in the background (Dec 22)

Marc's inspector had to sit on a car's page for minutes, and leaving it lost the video. Now:

- **`static/videoqueue.js`** is on every `/dashboard`, `/t/` and `/car/` page. It keeps videos in IndexedDB,
  sends them one at a time, and asks Cloudflare how much arrived before carrying on. One tab sends at a time.
- **The bar at the bottom** shows what's sending and what wasn't sent. Tap it for one line per car.
- **What phones allow.** iPhone (Safari) stops a page's work when the phone is locked or another app or tab is
  in front, and has no background upload for web pages (no Background Fetch or Background Sync). Android can
  pause it too. So Jimmy has to stay open with the screen on; the page asks the phone not to dim (iOS 16.4+,
  Android). After an interruption it carries on when any Jimmy page is opened in the same browser. A separate
  upload tab would be paused the same way as soon as the inspector looked at another tab.
- **A saved check whose video isn't in yet** has the outcome `sending`: not a pass. The car stays on the final
  check list, the auction list says the video is still sending, and the buyer page shows only finished videos.
  `walkaround.arrived()` turns it into a pass; the phone asks for it, and so does the hourly run.
  A failed check saves at once, with or without its clip.
- **More than 2 hours without the video:** the car page and lists say so in plain words. **Film it again** on the
  car page sends another video without filling in the form again.
- **No room on the phone, or private browsing:** the page says to stay until it's uploaded, as before.
- **History log:** `walkaround_upload_started` has the size, picture size and length; `walkaround_arrived` has the
  minutes it took. Look there first when uploads are slow.

## Quality (Marc, Dec 16: good quality, not full resolution)

Cloudflare plays videos at up to **1080p**. It makes 1080p, 720p, 480p and 360p copies and
picks the best one for each buyer's connection. Filming in 4K doesn't make the video any
sharper for buyers, but it makes the upload 3 to 4 times bigger.

**Settings > Walkaround videos** (owners) picks the quality, and it starts at **720p HD at 30 fps**,
the lowest we recommend. 1080p is the other choice. The phone's camera decides the file size, so the
final inspection tells the inspector which camera setting to use (iPhone: Settings > Camera >
Record Video). If a bigger video is picked, it still uploads, and a tip appears to switch the camera.
A 2-minute walkaround is about 130 to 180 MB at 720p and 250 to 350 MB at 1080p. Quality doesn't
change Cloudflare's price, which is per minute. The same box sets how many days videos are kept.
It starts at `CF_STREAM_KEEP_DAYS` (365).

## Kintone

The link is written to the Inventory field **final_check_video** (Marc, Dec 16), a Link field.
Settings > Walkaround videos can change the field code, or turn the write off when the box is
left blank. Cars filmed before the field was turned on are copied over on the next run.

## Setup (once)

1. Create a Cloudflare account (free) at dash.cloudflare.com with a Glenside email.
2. Go to **Stream** and subscribe. Plans start at $5/mo and are billed for
   minutes stored and minutes watched.
3. Copy the **Account ID** from the account home page (right side).
4. Go to **My Profile > API Tokens > Create Token > Custom token**. Set the permission to
   Account / **Stream** / **Edit**, limited to that account. Copy the token.
5. In Render, open the `jimmy-settings` environment group and add `CF_ACCOUNT_ID` and
   `CF_STREAM_TOKEN`. Optionally add `CF_STREAM_KEEP_DAYS` (default 365).
   Render redeploys, and the button appears on the final inspection.

## Cost

$5 per 1,000 minutes stored a month, plus $1 per 1,000 minutes watched
([pricing](https://developers.cloudflare.com/stream/pricing/)). At about 80 videos a week of about
2 minutes each, with each video watched about 10 times:

| Keep videos | Stored | About |
|---|---|---|
| First month | ~700 min | $10/mo |
| 90 days (`CF_STREAM_KEEP_DAYS=90`) | ~2,100 min | $17/mo |
| 1 year (default) | ~8,300 min | $50/mo |

The nightly backup job deletes videos older than `CF_STREAM_KEEP_DAYS`. It also deletes
uploads that were never saved on an inspection after 2 days. Every upload, view and
deletion is in Jimmy's History log.

Code: `jimmy/walkaround.py` (table `walkaround_videos`), tests `tests/test_walkaround.py`.

Screenshots: `docs/screenshots/walkaround/` (the player in 03/04 is a stand-in, since the sandbox can't reach Cloudflare). The upload was checked in a phone browser against a fake tus server that drops the signal halfway through a piece; it picked up from where it left off.
