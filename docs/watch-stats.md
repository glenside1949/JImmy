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

## Next: YouTube stats (not built)
The training videos are also going up unlisted on Glenside's YouTube channel. Plan: once `jimmy/youtube.py`
(the YouTube upload work) is merged, a nightly import calls the YouTube Analytics API
(`reports.query`, `dimensions=video`, metrics `views, estimatedMinutesWatched, averageViewDuration,
averageViewPercentage`) for each live and retired copy (`youtube.current` / `youtube_videos`), using
`youtube.access_token(j)` (scope `yt-analytics.readonly`, same Google sign-in). Those numbers are totals per
video per day: YouTube never says who watched. They'd show as a YouTube column per video on this page.
