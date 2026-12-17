# Help: "how do I ...?" for the whole team

Marc (Dec 14): "We need a help prompt so my team can ask." Code: `jimmy/help.py`. Screenshots: `screenshots/help/` (`python -m jimmy.help_mock /tmp/shots`).

## Where people ask
- **Dashboard:** Help, at the bottom of the menu (phone: More > Help). Everyone who signs in (Owner, Admin, Manager, Billing), with or without Prompt Permission.
- **Staff to-do pages:** a "Need help? Ask how to use Jimmy" box at the bottom of every team member's list. Answers open on `/t/<code>/help`.
- **Text or email:** start with "Help" and the question: "Help how do I approve an estimate?", "help: where do I upload a bill". A bare HELP (or INFO) is the carrier keyword: it still gets the required reply (who Jimmy is, STOP to opt out), and team members also get one line on how to ask.
- Common questions show as buttons under the box, picked for the person's role.

## What it answers
How to use Jimmy: where a button is, which text to send, what a status means, who approves what. Claude answers from Jimmy's docs (this folder, read when Jimmy starts, so answers follow the docs as features change) plus the person's role tags and locations (Dec 17, [roles.md](roles.md)) and what those roles can and can't do:
- **Staff** aren't sent to dashboard pages they can't open.
- **Managers** aren't sent to owner-only pages.
- **Billing** is told it can add costs and notes and view everything else, and isn't sent to People, Covering or settings.
- **Only owners** get setup answers (Render, Kintone fields, Twilio); the setup docs aren't given to Claude for anyone else.

## How it differs from Ask Jimmy
- **No data access.** Claude gets no tools and never sees cars, vendors, dollars, people or the history log. A data question ("which cars are late?") gets pointed to search, the to-do list, Ask Jimmy (if they have Prompt Permission) or a manager.
- **For everyone on the team**, not only Prompt Permission people. Vendors don't get it.

## Limits and logs
- Same monthly AI budget as Ask Jimmy (`JIMMY_AI_MONTHLY_CAP`, set on the Ask Jimmy page); Help pauses at the cap. A question costs about a cent.
- 30 questions per person a day (`JIMMY_HELP_DAILY`).
- Works in read-only mode (it changes nothing).
- Every question and answer is kept (`help_runs` table; events `help_question`, `help_answer`). Each person sees only their own past questions.
