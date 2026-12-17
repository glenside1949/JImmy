# Vendor agreement and insurance

Marc, Dec 15: "shouldn't we add a vendor agreement", "it should have liability during their possession, that their
insurance covers it", "have vendors upload proof of insurance within 30 days with reminders", and "add the insurance
greenlight like the vendor text consent with expiration dates and tracking".

Code: `jimmy/agreement.py` (signing shares the text consent link in `jimmy/consent.py`). Tests: `tests/test_agreement.py`.

## The wording

- Settings > Vendor agreement > Edit the wording (owners). `##` heading, `-` bullet, `**bold**`.
- Every save is a new version with its SHA-256, and starts as a **draft**. No vendor gets a draft. An owner presses
  **Approve this version**; until then vendors keep getting the last approved version.
- Legal name: Glenside Auto Sales Company INC. On-site vendors (e.g. Rob Newton) are liable for a car only while working on it (Marc, Dec 15).
- Jimmy's starting draft (version 2026-12-15) matches the Claude Doc "Glenside Auto Sales vendor agreement".
  Have an attorney review it before approving.

## Signing

- One private link (`/c/<token>`, 14 days, one use). A vendor's link shows the agreement (required), Glenside's text
  consent (optional: texts are never a condition of doing business) if they haven't signed it, and an optional
  certificate of insurance upload with its expiry date.
- Kept forever on the vendor's record: typed name, title, optional drawn signature, time, IP, browser, version, the
  exact wording and its SHA-256, who approved that version, and who sent the link. Signing a new version adds an entry.
- `/c/<token>/agreement` shows the agreement full screen; after signing, the exact version signed (to print or save).

## Who gets a link, and when

- Owners and managers: Text the link / Email the link on Vendor agreement or the vendor's record.
- Owners: **Send to every vendor who hasn't signed** (used once after the first approval, for vendors already listed).
- Owners and managers: **Send welcome** / **Resend welcome** on each vendor row (Welcome column). Vendors already listed never got the automatic welcome; this sends it: their work page link, the vendor training video, and one link to sign the agreement + text consent (consent only while the agreement is not approved). Needs an email on the vendor; test mode and the pilot list still apply. Logged as welcome_sent.
- Automatic (owner switch, default on; held in test mode): a vendor added after the first approval gets it with their
  consent link; when a new version is approved, every vendor who signed an older one gets one link to sign again.
  Same text rules as consent links (8 AM to 8 PM Eastern Mon to Sat, one text a day, never to a STOP number).

## Insurance (certificate of insurance)

- Due 30 days after the vendor first signs. Upload on the signing page, on the vendor's to-do page (insurance box,
  shown until a current certificate is on file), or an owner or manager adds one on the vendor's record.
- Reminders (email first, else a text in Jimmy's texting hours; once each; held in read-only mode): days 7, 14, 21
  and 28 after signing, once when overdue, 30 days before the certificate expires, and once when it expires.
- Badge: green on file (with expiry), amber due or expiring within 30 days, red overdue or expired, gray nothing yet.
  Shown on Vendor agreement, Text consent, the vendor's record and the Vendor scorecard. Settings launch checklist
  has "Vendor agreement wording approved", "Vendors signed the vendor agreement" and "Vendors' insurance certificates
  current". Every upload, reminder and signature is in the History log.
- Overdue insurance is flagged only; Jimmy keeps assigning cars (Marc chose this, Dec 15).
