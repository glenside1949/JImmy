# Jimmy ARB Intel

Marc, Dec 23: when a buyer arbitrates a car we sold, pull the purchase condition report and info, the Carfax and what we did
in recon into a synopsis, and check the claim against the NAAA arbitration policy. Also on the car's page.

**Where:** each claim on Office > Sales ARB; the Sales ARB card on the car's page (sold cars too; team only, never vendors); one
line on the claim's item on the Sale ARB person's list.

**What it says:** Looks valid / Looks like we can fight it / Can't tell yet, with why; did we know, did recon work on it, was it
disclosed; the rules that decide it; what to do next and what to find out. The records it used and the ones that are missing
fold out below. It is Jimmy's read: the auction decides, and Jimmy sends nothing and changes nothing on the claim.

**When:** right after a claim is typed or comes from an email, and hourly for Pending claims from the last 120 days, but only
when something changed (the reason, a report, the sale file, the policy). Up to 10 an hour. Closed claims only on **Check this
claim**. A failed check is tried 3 times; the last good answer stays.

**Records:** found by VIN, in stock or not (`soldcar.load`). Condition report and Carfax: the Drive PDFs (one nobody read, because
the car had left, is read now and its status left alone), else the file on the Kintone record, else what is typed in Kintone. Plus
light, purchase notes, our own purchase arbitration, inspections, recon steps, invoice and cost lines (words, no dollars), team
notes, the disclose list, the sale CR and the Manheim Sales file's line. The page shows a price band, never the price.

**Policy:** Settings > Auction sheet & Ask Jimmy > Arbitration policy (owners change it). Jimmy comes with the NAAA policy effective
August 5, 2024 (`jimmy/policy/`, not public) and Manheim's own rules with the June 1, 2026 NAAA changes
(`jimmy/policy/auction-rules.md`, sources at the bottom); the auction's rules win. Upload the 2026 edition there. Monthly limit $50.

**Manheim's policies online** (Marc, Dec 25: https://site.manheim.com/solutions/arbitration; `jimmy/arbpages.py`): once a day Jimmy reads
that page, the policies it links to and the related ones (timelines, limited rights, timed sales, post-sale inspection, Ready+2,
electric and hybrid, seller guide) and gives their current words to every check. They win over the summary. A changed page is
marked on the Settings card with the date and open claims are checked again. A page that can't be read never replaces the last good
copy. The NAAA policy on Manheim's site is a PDF (June 1, 2026 edition when checked Dec 25): Jimmy uses it as the policy, so nobody has to
upload one. An owner's upload wins until they press **Use Manheim's current copy instead**. **Read them now** is on the card.

Code: `jimmy/arbintel.py`, `check_arbitration` in `jimmy/brain.py`, table `arb_intel`, tests `tests/test_arbintel.py`. Nothing goes to
Kintone; works in read-only.
