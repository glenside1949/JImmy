# Read-only mode (import the real cars, change nothing)

Marc, Dec 13: "i just want to import the records not edit yet."

**Where:** dashboard, **Settings > Kintone & Jimmy Lists**, the "Kintone and messages" box at the top (also on the Settings home's Launch checklist as "Go live").
One button: **Go live** (or **Switch to read-only** to go back). The choice is saved in
Jimmy's database and every part of Jimmy follows it from the next click or hourly run.
The switch shows in the sign-ins and edits list on the same page.

**Jimmy starts read-only.** Until an owner presses Go live, Jimmy is read-only
(Render env `JIMMY_READ_ONLY` can change that starting value; the owner's button wins).

While read-only:

| | |
|---|---|
| Kintone | Read only. Open cars and their recon steps are read every hour and copied into Jimmy's database (`cars_current`, `steps_current`). No field is ever written (`kintone_write_blocked` in the log if something tried). |
| Jimmy Lists sheet | Not written. If it can't be read yet (blank tabs, not shared), the cars still show, just without vendors and team. |
| Texts and emails | None sent. Anything Jimmy would have sent is kept in the History log with status "held (read-only)". Dashboard sign-in codes and Ask Jimmy answers are the exceptions. |
| Hourly run | Reads and copies the cars, then stops: no chasing, morning lists, alerts or auction lists, so nothing is marked "already sent" before going live. |
| Web pages | Everything shows. Buttons that change something (approve, reorder, check off...) answer "Nothing was changed". Sign in, sign out, Ask Jimmy and Settings still work. |
| Incoming texts and emails | Logged as `inbound_ignored`, not acted on. The exception is Ask Jimmy: a text or email starting with "Ask" from someone with Prompt Permission still gets its read-only answer (and scheduled reports still go out). |

To see real cars, Render also needs `JIMMY_FAKE=0` (with `JIMMY_FAKE=1` Jimmy uses sample data).
`/health` shows `"read_only": true|false`.
