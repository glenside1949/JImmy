# Text consent (Settings > Text consent)

Marc, Dec 14: "the text consent should be a text link from the platform to a hosted page they sign and it's kept on their profile." Pilot task: collect a signed text consent from every pilot vendor and staff member (owner: Connor).

## How it works
1. An owner or manager opens **Settings > Text consent** (or the person's card on **People**) and presses **Text the link** or **Email the link**.
2. Jimmy sends that person **one** message with a private link, `https://<jimmy>/c/<token>`. The link is random, for that person only, and works for 14 days.
3. The page shows Glenside's consent wording (version `2026-12-14`), the person's name and the last 4 digits of the mobile it covers. They type their full name, can sign with a finger or mouse (optional: the typed name is the e-signature), tick **I agree** and press **I agree and sign**.
4. Jimmy stores the signed record in its own database and never overwrites it: typed name, drawn signature (PNG), time (UTC, shown in Eastern), IP address, browser, the exact wording and its SHA-256, the version, the phone and email covered, and who sent the link, when and how.
5. A signed consent sets **Text Opt-in = Yes** (laid over the Jimmy Lists sheet every time Jimmy reads it, and written to the sheet's Text Opt-In once Jimmy is live). **Record withdrawal** (when someone asks by phone or email) sets it to No. Replying STOP by text always wins.

The list page shows everyone's status (Not asked, Link texted/emailed, opened, Signed, Withdrawn, texted STOP), a count of who has signed, and a CSV download of every record. Each person has a record page with the signature, details and every link sent.

**Only text people who signed** (Settings > Owner settings > Text consent; default Off): when On, anyone without a signed consent counts as Text Opt-in = No.

## The request message (sent before consent exists)
> Glenside Auto Sales: Hi Ben, we'd like to text you about the cars you work on with us. Please review and sign our text consent: https://jimmy.glensideauto.com/c/… Msg & data rates may apply. Reply HELP for help, STOP to opt out.

Rules:
- Sent only when a person presses the button, one person at a time. Jimmy never sends or re-sends it on its own.
- Texts only 8 AM to 8 PM Eastern, Monday to Saturday; one per person per 24 hours; at most 3 unsigned consent texts per person in 30 days. Email has no hour limit.
- Never texted to someone who replied STOP: email the link instead.
- **Read-only mode:** consent links still send and people can still sign (it changes nothing in Kintone; the sheet write is dropped and logged). Test mode and the pilot allow-list still apply.

## Logged events
`consent_request_sent`, `consent_request_blocked`, `consent_request_failed`, `consent_page_viewed`, `consent_signed`, `consent_withdrawn`, `consent_required_changed`, `consent_export`. Texts and emails are also in the messages table like every other message.

## Changing the wording
Edit `wording()` in `jimmy/consent.py` and bump `CONSENT_VERSION`. Records already signed keep the wording they saw.

Screenshots (sample data): `screenshots/text-consent/`.
