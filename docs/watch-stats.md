# Training video watch stats

Marc, Dec 21: "can we keep watch stats on the ones we host?" ... "in reports".

**Reports > Training video views** (`/dashboard/videos`, owners only, `jimmy/watchstats.py`).

## What's recorded
Every hosted training video plays on a `/training` page (each video's own page, and `/training` with all of
them). Dashboard page cards, to-do pages, Help and the welcome email all open those pages. A small inline
script there sends Jimmy a note (`POST /training/watch`, `navigator.sendBeacon`):
* `training_opens`: a training page was opened (video kind or `all`), who, phone or computer;
* `training_watches`: one row per play: seconds actually played (skipping ahead doesn't count), furthest
  point, length, finished (90%+ or played to the end).

No third-party trackers. Notes are capped (2 KB each, 120 a minute per IP, known video kinds only).

## Who watched
1. Signed in to the dashboard on that device (dashboard cookie), else
2. opened their own Jimmy list (`/t/<code>`) on that device (Jimmy keeps the code in cookie `jw` for a
   year, only to name the viewer), or came from their welcome email's video link (`?w=<code>`), else
3. "Someone not known".

## The page
Tiles (plays, people, watched to the end, time, page opens) for 7/30/90 days or all time; "Haven't watched
their video yet" (vendors: vendor video, team: team video, less than half, all time); by video; by person;
latest plays (or one person's / one video's). The page's own training video is `videostats`
(scripts/training-video/pages.py `videos`, scenes.py `VIDEOSTATS`).

## YouTube's numbers (Dec 21)
The training videos are also on Glenside's YouTube channel (`jimmy/youtube.py` uploads them). Each night
(`python -m jimmy.cli backup`, after YouTube publishing) `watchstats.youtube_import` asks the YouTube Analytics
API (`youtubeanalytics.googleapis.com/v2/reports`, `ids=channel==MINE`, `dimensions=day`,
`filters=video==<id>`, metrics `views, estimatedMinutesWatched, averageViewDuration, averageViewPercentage`)
for every live and retired copy in `youtube_videos`, using the owner's YouTube sign-in
(`youtube.access_token`, scope `yt-analytics.readonly`). The first run reaches back 120 days, later runs the
last 7 days (YouTube is usually 2-3 days behind). One row per copy per day in `youtube_stats`, updated in
place. Each call is counted with `youtube.spend(j, 1)`.

The page adds YouTube views, time and average watched per video (all copies of a video added together) and a
"YouTube views" tile, plus "Bring in YouTube numbers now" (owners). YouTube never says who watched. Nothing
shows until an owner connects YouTube on Settings.
