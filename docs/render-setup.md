# Setting up Jimmy on Render

1. In Render, click **New**, then **Blueprint**, and pick the `jimmy` repo. Render reads `render.yaml` and creates five things: the web service, the hourly job, the nightly backup job, the Postgres database, and a settings group named `jimmy-settings`.
2. Render then asks for every value marked "sync: false". Fill in the ones you have now and leave the rest blank, since Jimmy starts on sample data (`JIMMY_FAKE=1`) and sends nothing. You can add the others later under **Environment Groups**, then `jimmy-settings`.
3. Give Jimmy his own address. In the web service, go to **Settings**, then **Custom Domains**, and add `jimmy.glensideauto.com`. Render shows a CNAME record (pointing to something like `jimmy-web.onrender.com`). Ask your web guy to add that CNAME at glensideauto.com's DNS. Render issues the HTTPS certificate on its own. Then set `JIMMY_PUBLIC_URL` to `https://jimmy.glensideauto.com`. Everyone's page link then looks like `https://jimmy.glensideauto.com/t/<code>`, which matches the Twilio samples.
4. Once Kintone, Twilio and the Claude key are all in, set `JIMMY_FAKE` to `0`. `JIMMY_TEST_MODE` stays `true` until the pilot, so every text and email goes only to you.

Render fills these in automatically, so leave them alone: `DATABASE_URL`, `JIMMY_ADMIN_TOKEN`, `JIMMY_INBOUND_EMAIL_SECRET`, `JIMMY_LINK_SECRET`.

| Setting | What to put | Where it comes from |
|---|---|---|
| JIMMY_TEST_PHONE, JIMMY_ALERT_PHONE | Your cell, e.g. +12155551234 | You |
| JIMMY_TEST_EMAIL, JIMMY_ALERT_EMAIL | Your email | You |
| JIMMY_EMAIL_FROM | jimmy@glensideauto.com | The new jimmy@ account |
| JIMMY_PUBLIC_URL | `https://jimmy.glensideauto.com` | Custom domain (step 3) |
| JIMMY_DEPARTMENTS | `Parts=Joey <last name>;Detail=<Detail manager>`, spelled exactly as on the Team tab | You |
| JIMMY_DISPATCHER | Optional: the one person who gets driver moves. Leave blank to send moves to every Driver. | You |
| JIMMY_ALLOW_LIST | Leave blank for now. During the pilot, list the pilot phone numbers. | Later |
| KINTONE_DOMAIN | e.g. `glenside.kintone.com` | Your Kintone address |
| KINTONE_CAR_APP_ID | The number after /k/ in the Inventory app's address | Kintone |
| KINTONE_API_TOKEN | The Inventory app's API token (View + Edit) | Kintone, App Settings, then API Token |
| JIMMY_SHEET_ID | Optional: the Jimmy Lists sheet's whole link (or just its id). Easier: paste the link in Settings > Kintone & Jimmy Lists > Jimmy Lists sheet, which wins | Google Sheets |
| GOOGLE_SERVICE_ACCOUNT_JSON | The whole key file, pasted in | Google Cloud, created while signed in as jimmy@ (steps below) |
| TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN | The Account SID and Auth Token | Twilio Console home page |
| TWILIO_MESSAGING_SERVICE_SID | Starts with MG | Twilio, Messaging, then Services (after the number is registered) |
| POSTMARK_SERVER_TOKEN | Server API token | Postmark, your server, then API Tokens |
| ANTHROPIC_API_KEY | Starts with sk-ant- | console.anthropic.com, then API Keys |
| BACKUP_BUCKET, BACKUP_S3_ENDPOINT, BACKUP_KEY_ID, BACKUP_APP_KEY | The bucket name, its S3 endpoint, and the keyID and applicationKey of an application key limited to that bucket | Backblaze B2, Buckets and Application Keys |

## Google service account (lets Jimmy read the Jimmy Lists sheet)

1. Signed in as jimmy@, go to console.cloud.google.com and create a project named "Jimmy".
2. Under **APIs & Services**, then **Library**, turn on **Google Sheets API** and **Google Drive API** (Drive is for the Carfax and condition report folders).
3. Under **IAM & Admin**, then **Service Accounts**, click **Create**, name it "jimmy-sheets", and give it no roles.
4. Open the service account, go to **Keys**, click **Add key**, then **JSON**. A file downloads. Paste its entire contents into `GOOGLE_SERVICE_ACCOUNT_JSON`, then delete the file.
5. Share the Jimmy Lists sheet with the service account's email (it ends in `iam.gserviceaccount.com`) as **Editor**.

If your organization blocks service-account key downloads, tell Claude, and we'll switch Jimmy to another sign-in method.

Never paste keys or tokens into chat, email or a document. They go only into Render.
