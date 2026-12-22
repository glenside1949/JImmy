# Car walkaround and training videos on YouTube (jimmy/walkyt.py, jimmy/youtube.py)

## Car walkaround videos (Marc, Dec 21: "about 80 to 100 a week", not from anyone's computer)

Once YouTube is connected (setup below), the hourly run posts each car's full walkaround from a **passing final
check** (never a clip from a failed check) straight from Cloudflare Stream to YouTube:

- **Unlisted**, titled stock first like the channel's own: `147549- 2017 Chevrolet Silverado 1500 LT`;
- into that sale's playlist `MM-DD-YY Glenside Manheim Auto Auction Run List` (Marc: "Follow that naming
  convention each week"). Jimmy uses the playlist with that name if it's there, or makes it (Unlisted);
- a car that moves to a later sale is added to that sale's playlist too (same video); a car re-filmed gets the
  new video and the old copy is retired (Private by default);
- the link shows on the buyer page `/v/<stock>` and in the auction list's video links CSV;
- Settings > Videos has the on/off switch and the last run. Cars > Auction list > Walkaround videos for YouTube
  still shows every car, the skipped ones and why, and takes pasted links from hand uploads.

# Training videos on YouTube (jimmy/youtube.py)

Marc, Dec 21: after the first hand upload, "I want them to publish direct". Every training video in
`jimmy/static/training/` gets an **Unlisted** copy on Glenside's YouTube channel. When a video is remade (a new
`<kind>.mp4` merges and goes out with the 11:30 PM deploy), the nightly job (2:30 AM, after the backup):

1. uploads the new file as Unlisted, titled "Jimmy: <title>" with the page's words and step-by-step guide as the
   description, our captions (`.vtt`) and our poster (`.jpg`) as the thumbnail (YouTube only takes custom
   thumbnails from a phone-verified channel; without it the video is still fine);
2. checks YouTube really made it Unlisted. Until the Google Cloud project passes YouTube's API audit, Google
   forces API uploads to Private. Then Jimmy deletes that private copy, keeps the old link, pauses, and alerts;
   an owner presses **Try again** after Google approves;
3. retires the old copy: **Private** by default (its link stops playing, watch stats are kept), or deleted, or
   left Unlisted (Settings > Videos);
4. keeps the list of links: Settings > Videos > Training videos on YouTube, and **Download the links (CSV)**.

Jimmy's own pages (/training/...) keep playing Jimmy's own copies. Only training videos (made from sample data)
ever go to YouTube.

The first time it runs, Jimmy looks through the channel for videos already uploaded by hand (by title) and
records them instead of uploading them again. Anything it can't match can be pasted on the settings card.

**Quota.** Uploads have their own allowance of 100 a day; everything else (captions, thumbnails, playlists,
retiring an old copy) shares 10,000 units a day (both reset midnight Pacific;
developers.google.com/youtube/v3/determine_quota_cost). That covers 80 to 100 car videos a week plus the training
videos. Anything over the day's allowance waits for the next run. 1,000 units a day are kept for the watch stats import.

## Setup (once, about 20 minutes)

Nothing secret goes in chat or in git. The client secret goes only in Render; the channel sign-in is made in Jimmy.

1. **Google Cloud project.** Go to console.cloud.google.com, signed in with a Glenside Google account. Top bar >
   project picker > **New project**, name it `Jimmy YouTube`, Create, and select it.
2. **Turn on the two APIs.** APIs & Services > Library: search **YouTube Data API v3**, Enable. Back to Library:
   **YouTube Analytics API**, Enable (for the watch stats).
3. **Sign-in screen.** Google Auth Platform (also called OAuth consent screen) > Get started. App name `Jimmy`,
   support email support@glensideauto.com, Audience **External**, contact email support@glensideauto.com, agree,
   Create. Then **Audience > Publish app** so it says **In production**. (While it says "Testing", Google ends the
   sign-in after 7 days.) Google doesn't need to verify the app for Glenside's own use.
4. **Client.** Google Auth Platform > Clients > **Create client**. Type **Web application**, name `Jimmy`.
   Under Authorized redirect URIs add exactly `https://jimmy.glensideauto.com/dashboard/youtube/callback`.
   Create. Keep the window with the **Client ID** and **Client secret** open.
5. **Render.** Dashboard > Environment Groups > `jimmy-settings` > add `YOUTUBE_CLIENT_ID` and
   `YOUTUBE_CLIENT_SECRET` with those two values, Save. Do it in the evening (saving can restart the services),
   before the 11:30 PM deploy.
6. **Audit (needed for Unlisted).** Fill in Google's YouTube API Services form at
   support.google.com/youtube/contact/yt_api_form: choose the audit / quota extension, give the project from
   step 1, and say: Jimmy is Glenside Auto Sales' internal inventory system; it uploads walkaround videos of our own
   cars to our own channel as Unlisted, about 80 to 100 a week, adds them to each week's auction run list playlist
   for buyers at Manheim Auto Auction, and keeps our staff training videos there too. Google answers by email, usually in days to a few weeks. Until then
   Jimmy stays paused and safe; the hand uploads keep working.
7. **Connect.** After the deploy: Jimmy > Settings > Videos > **Connect YouTube**. Sign in with the Google account
   that manages Glenside's channel; if Google asks which channel, pick Glenside's; if it says "Google hasn't
   verified this app", click Advanced > Go to Jimmy; tick both boxes and Continue. The card then shows the channel
   name and every video's link.

To stop it: Settings > Videos > **Turn off** (remade videos stay on Jimmy's pages only) or **Disconnect YouTube**.

## For other code

- `youtube.access_token(j)`: a fresh access token ("" when not connected). The sign-in includes
  `yt-analytics.readonly` for the watch stats import.
- `youtube.current(j)`: `{kind: video_id}` of the live copies; table `youtube_videos` also keeps retired copies.
- `youtube.spend(j, units)`: count API units against today's quota.
