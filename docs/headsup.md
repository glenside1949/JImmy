# Heads-up before launch ("Jimmy starts Monday")

One email to everyone before Jimmy goes live, sent once from **Settings > People & access > Heads-up before launch**
(`/dashboard/headsup`). Owners, Admins and Managers. Code: `jimmy/headsup.py`.

- **Vendors:** what changes for them, the vendor how-to video (`/training/vendors`), What Jimmy does for vendors
  (`/about/vendors`), what happens next (welcome email, agreement and text sign-up). Questions to info@glensideauto.com.
  No pay pitch.
- **Everyone else, any role:** the whole overview: "How a car moves through Jimmy" (`/training/process`) and
  "How Jimmy works for the Glenside team" (`/training/team`), plus What Jimmy does (`/about`). Questions to their manager.
- The start day ("Monday, December 21") can be changed on the page.
- **Email only** (most people haven't signed text consent). No phone numbers in the wording. Texting is essential.
- **Preview** both versions on the page, or "Email me both versions" (straight to you).
- **Send:** vendors, staff or both; tick "I've read both versions". Skips people who already got it, and by default
  people who already got their welcome email. Lists who has no email.
- Test mode and the pilot list apply (like staff/vendor welcomes). Someone the pilot list held back stays unsent,
  so Send again reaches them later. Works in read-only mode.
- History log: `headsup_sent`, `headsup_blocked`, `headsup_run`, `headsup_preview_sent`.
- Not the welcome email: welcomes (own page link + agreement/consent) still go out person by person.
