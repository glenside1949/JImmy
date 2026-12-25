# Keeping Jimmy up: safe updates, rollbacks and backups

Written Dec 18, 2026, after a morning outage: an update added a new table (CR drops) that was never
created on the live database, so every dashboard, car and to-do page showed "500" until a fix went live.
The tests passed because they build every table themselves. Marc's rule since then: **updates go live
only at night.**

## How an update reaches the live Jimmy now

1. **Every pull request is tested automatically** (GitHub Actions, `.github/workflows/tests.yml`):
   - all unit tests (about 575), and
   - the **page check** (`python -m jimmy.smoke`): starts Jimmy exactly the way Render does, on a real
     Postgres database, signs in as an Owner and opens every dashboard page, every person's to-do page and
     every car page (160+ pages). Any page that errors fails the check. It catches the Dec 18 bug.
   A red X on the PR means don't merge.
2. **Merging does NOT change the live Jimmy.** All four Render services have auto-deploy off
   (`autoDeployTrigger: "off"` in `render.yaml`).
3. **Every night at 11:30 PM Eastern** (`.github/workflows/deploy.yml` + `scripts/render_deploy.py`):
   1. runs all the tests and the page check again on the newest code; stops if anything fails,
   2. runs a fresh backup and waits for it to finish (no backup, no update),
   3. updates the website (Render switches over only once the new version answers `/health`),
   4. checks it: `/health` and `/health/deep` (database answers, every table exists),
   5. **rolls the website back by itself** if the check fails, and leaves the jobs alone,
   6. only then updates the hourly, reports and backup jobs.
   If nothing new was merged, nothing happens. Updates are refused between 5 AM and 9 PM Eastern.
4. Jimmy writes the result in the History log (`deploy_report`) and **texts/emails the alert contacts**
   when an update failed or was rolled back. GitHub also emails when the workflow fails.

**The roadmap doesn't wait for the night** (Marc, Dec 25). When a change to `docs/roadmap.md` is merged,
`.github/workflows/roadmap.yml` sends that text to the running Jimmy (`POST /admin/roadmap`), which keeps it in his database.
No code changes and nothing restarts. A mistyped file is refused and the page stays as it was. It's sent again at 1:45 AM.

## If something breaks during the day

- Jimmy **texts/emails the alert contacts within seconds of the first page error** (then at most once every
  15 minutes), with the page and the error. This works in read-only mode too.
- **Roll back** (puts the website and jobs back on the version before):
  - fastest: Render > jimmy-web > Events > pick the last good deploy > **Rollback** (about a minute,
    reuses the old build; note Render turns auto-deploy off when you do this from the dashboard, which is
    what we want anyway), or
  - GitHub > Actions > **Deploy to Render** > Run workflow > action **rollback** (does the jobs too).
- **Emergency fix in the daytime**: Actions > Deploy to Render > Run workflow > action **deploy** + tick
  **emergency**. Tests, page check, backup, health check and auto-rollback still all run.
- **Stop all texting**: the existing halt switch (Owner settings), unchanged.

## Backups

| What | Where | How long | How to get it back |
|---|---|---|---|
| Nightly backup 2:30 AM (+ one before each update): all Kintone apps Jimmy uses + Jimmy's whole database as JSON | Backblaze bucket (`BACKUP_*`) | per bucket rules (turn on Object Lock 90 days) | files under `jimmy/<date>/` |
| Render Postgres point-in-time recovery | Render | 3 days (Hobby workspace), 7 (Pro) | Render > jimmy-db > Recovery > Restore database |
| Render Postgres export | Render | 7 days | Render > jimmy-db > Recovery > Create export |

New on Dec 18:
- every backup file is **read back from the bucket and opened** after upload; the backup only counts as
  done (`verified`) if every file reads back the same. A failure texts the alert contacts.
- if no backup has finished in 26 hours, the hourly run **alerts once a day**.
- `/health/deep` shows when the last backup finished and whether it was verified.

## One-time setup (Marc)

1. Render > Account settings > **API keys** > Create API key with **Services: Read** and **Deploys: Run**.
   (If Render doesn't let that key start the backup job, the update uses last night's verified backup
   instead, as long as it's under 24 hours old; otherwise nothing is updated.)
2. GitHub > glenside1949/jimmy > Settings > Secrets and variables > Actions > **New repository secret**:
   - `RENDER_API_KEY` = the key from step 1
   - `JIMMY_ADMIN_TOKEN` = the value of `JIMMY_ADMIN_TOKEN` in Render (Environment group jimmy-settings)
3. Merge the PR **at night** (it is itself an update).
4. In Render, check each of jimmy-web, jimmy-hourly, jimmy-reports, jimmy-nightly-backup:
   Settings > Build & Deploy > **Auto-Deploy = Off** (the Blueprint sets it; set it by hand if not).
5. Make sure `JIMMY_ALERT_PHONE` and `JIMMY_ALERT_EMAIL` are set in Render (who gets the alerts).
6. Recommended: GitHub > Settings > Branches > add a rule for `main` > **Require status checks to pass**
   (pick "tests" and "page-check"), so a red PR can't be merged.
7. Recommended: a free outside uptime monitor (for example UptimeRobot) on
   `https://jimmy.glensideauto.com/health` every 5 minutes, texting Marc. Jimmy can't send an alert if the
   whole server is down; an outside monitor can.
