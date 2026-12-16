# First-time walkthrough (onboarding tour)

Marc, Dec 16: "I want this to be self-explained to everybody on onboarding ... so everybody knows how this works."
Code: `jimmy/onboarding.py` (the wording lives there).

- The first time a person opens Jimmy, a short tour for their role opens over the page (6 cards, Next/Back/Skip):
  - **Staff:** on their to-do page. What Jimmy is, this page is your list, #1 is always next, texting is essential, cars/photos/notes, Help.
  - **Vendors:** on their work page. Only their part: their page, estimate and before photos first, tapping a status, texting, questions. No dollars, no pay talk.
  - **Owners and managers:** on the dashboard, on whichever page they land after signing in. Cars, My list and approvals, Reports, Settings, Help.
- The last card links the training video and "What Jimmy does" (`/about`, `/about/vendors`, `/dashboard/about`).
- Finish or Skip and it won't pop up again for that person (saved in Jimmy's database as `tour_done:<kind>:<name>`, so it follows them to any phone; logged as `tour_done`).
- Reopen any time: **Show me around** at the bottom of every to-do page, in the Need help box, and on the Help page (dashboard and staff). Any link to `#tour` opens it.
- To show someone the tour again automatically, delete their `tour_done:` key.
- Screenshots: docs/screenshots/onboarding/.
