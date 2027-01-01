"""Help: "how do I ...?" answers for the whole team (Marc, Dec 14: "We need a help prompt so
my team can ask").

What it is
* A Help box anyone on the team can use, not only Prompt Permission people:
  - dashboard: the Help page in the menu (owners and managers, phone too);
  - staff to-do pages: a "Need help?" box at the bottom of every team member's list;
  - by text or email: start the message with "Help" and the question, e.g.
    "Help how do I approve an estimate?". A bare HELP still gets the carrier-required
    reply (who Jimmy is, STOP to opt out), with one line on how to ask a question.
* It answers how to USE Jimmy (where a button is, what a status means, how approvals,
  bills, inspections, covering and @asks work), grounded in Jimmy's own docs (docs/*.md,
  read live, so the answers follow the docs as features change) and the asker's role.

How it differs from Ask Jimmy (askjimmy.py)
* No data access at all: Claude gets no tools and never sees cars, vendors, dollars or the
  history log. Questions about the data ("which cars are late?") get pointed to Ask Jimmy
  (if they have Prompt Permission), their to-do page, or a manager.
* Answers are tailored to the role: staff aren't told about dashboard pages they can't
  open, and only owners get setup steps (Render, Kintone, Twilio).

Guardrails
* Counts against the same monthly AI spend cap as Ask Jimmy (shared spend), and is paused
  at the cap. HELP_DAILY questions per person a day.
* Team members only (active Team tab rows, or an owner phone/email from Render). Vendors
  don't get it.
* Logged: every question and answer (events help_question / help_answer) and help_runs.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, and_, func, insert, select

from . import askjimmy as A
from . import training
from .db import _row, metadata
from .util import local

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person

help_runs = Table(
    "help_runs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("person", String(200), index=True),
    Column("role", String(40)),
    Column("channel", String(8)),  # web (dashboard), page (to-do page), sms, email
    Column("question", Text),
    Column("answer", Text),
    Column("status", String(16)),  # done, capped, limit, error, refused
    Column("cost", Float),
    Column("input_tokens", Integer),
    Column("output_tokens", Integer),
)

HELP_DAILY = int(os.environ.get("JIMMY_HELP_DAILY", "30") or 30)
SMS_MAX = 600
DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"
OWNER_ONLY_DOCS = {"render-setup.md", "kintone-fields.md", "analytics.md", "build-spec.md", "roadmap.md"}

# "Help how do I ...", "Jimmy help: ...", "help? where do I ..." (a bare HELP is the carrier keyword)
HELP_RE = re.compile(r"^[\s\"'“”‘’*>]*((hey|hi)[\s,]+)?(jimmy[\s,:.!-]+)?help(\s+me)?\b[\s:,.?!-]*(?P<q>[^\W_].*)$", re.I | re.S)

# Common questions: the suggestions under the box, and the stand-in answers when there's no API key.
FAQ = [
    ("approve", "How do I approve an estimate?",
     "Estimates come to the car's buyer (small ones can go to a set person first; big ones go to Ben). They come in "
     "one text per round (10 AM, 1 PM and end of day) and sit at the top of your to-do page with the vendor's "
     "estimate and before photos. Nothing can be approved until the before photos are in.\n\n"
     "- **On your page:** open the item, look at the photos, tap **Approve**, **Decline**, **Get 2nd quote** or **I'll call**.\n"
     "- **By text:** reply with the code and the number, like **Y12** (yes), **N12** (no), **Q12** (second quote) "
     "or **CALL12**. Several at once works too: \"12Y 13N\".\n\n"
     "Only replies from the approver's own phone count. Over $1,000 Jimmy gets a second quote first."),
    ("bill invoice upload statement paid unpaid bill.com", "Where do I upload a bill or invoice, and what happens to it?",
     "Any of these work, and Jimmy files each line to its car:\n\n"
     "- **Text** a photo or screenshot of it to Jimmy at (717) 899-9707.\n"
     "- **Email** it to jimmy@glensideauto.com with the PDF or photo attached.\n"
     "- **Dashboard** (owners, managers and Billing): Office > Invoices > upload.\n\n"
     "**Type the stock number with it**, in the text or in the email's subject or body. Jimmy adds the receipt's total to that car as a cost, with the vendor picked.\n\n"
     "Then:\n\n"
     "1. **Jimmy asks which vendor it's from** when the bill is handwritten (the paper may be someone else's pad) or he can't read the name. eBay and Amazon orders he adds to the car as a Parts cost paid by credit card. Nothing is filed until it's named.\n"
     "2. **Each car on it is filed to that car** by stock number or VIN, never twice.\n"
     "3. **No stock number or VIN on a car?** The paper goes on every Billing person's list (\"No stock # or VIN\") "
     "and at the top of Office > Costs. Open it, type the stock number, or leave the line off if it isn't ours. "
     "A stock number that doesn't match a car goes to whoever sent it.\n"
     "4. **Paid or not?** Jimmy reads it off the paper. **Not paid** (it asks for money or says nothing about "
     "payment): it's emailed to Bill.com (glenside@bill.com) once, for payment. **Already paid** (a PAID stamp, a "
     "$0 balance, a card, check or cash payment, or a store receipt): it never goes to Bill.com; it's added as a "
     "cost on the car, or waits on Office > Costs to add with one tap. **Can't tell:** Billing gets a \"Paid or not?\" "
     "card with two buttons. Billing, managers and owners can change it on the invoice's page.\n\n"
     "Estimates and statements never go to Bill.com. Bills over the approved estimate are flagged to the step's "
     "manager. Jimmy never approves or pays a bill."),
    ("arbitrate arbitration arb", "How do I flag a car for arbitration?",
     "On the **check-in inspection**, tick **Arbitrate this car** and say why (frame or flood damage, engine, miles, "
     "title or announcements that were wrong: anything that isn't what we thought we bought). The reason is required. "
     "When you save, the car goes on the **Arbitration list** and the buyer gets a text and a \"Submit arbitration\" "
     "item at the top of their list.\n\n"
     "Owners and managers keep the list on the dashboard (Office > Purchase ARB): date submitted, amount requested, "
     "amount received, date received and notes. Missed it at check-in? Flag the car right on that page. The car "
     "page shows it too.\n\n"
     "**Photos and video:** the Arbitrate box, the car page and the list all have a photo box and a **Record or pick "
     "a video** button. Add as many photos as you need, any time (open the car, then **Add photos, video or a note**). "
     "Photos stay sharp for the auction, and **Download all photos (.zip)** and **Video link for the auction** are "
     "right on the car page to send to Manheim."),
    ("sold pending voided void undone in stock status mark retail sale fell through", "How do I mark a car pending, sold or voided?",
     "Open the car. **Status** is at the top of the page: **In stock**, **Pending** (sold, waiting on payment), **Sold** or **Voided** (our purchase was undone). "
     "Owners and managers can change it, and Jimmy changes it in Kintone too. Sold needs the sold date and the "
     "sold amount; if you don't have both, mark it Pending. Don't type Sold as the location.\n\n"
     "Sold at the auction? You don't have to do each car: after the sale, upload Manheim's Sales export under "
     "**Office > Auction & NextGear** and Jimmy marks them Sold in Kintone with the date and price.\n\n"
     "The car then leaves the recon board and goes on **Office > Pending & sold**, where someone follows up on it every week until it's paid and the "
     "title is in. If a pending sale falls through, put it back in stock from that list.\n\n"
     "A sold car keeps its page for good, with its history, photos, videos, costs and notes. Find it with **search** by "
     "stock number or VIN. The page is view only, but you can still add a note.\n\n"
     "**Voided** means we don't own the car any more because the purchase was undone. It leaves the board, the run list and "
     "everyone's lists, and doesn't count as sold. Its page and history stay, and **Pending & sold** has a **Voided** view. "
     "Don't delete the car in Kintone: a deleted record can't be brought back. If it was floored, check that NextGear voided it."),
    ("came back returned undone sale buyer withdrew arbitrated unwound buyback back in stock put back resolved checked",
     "A car we sold came back. How do I put it back in stock?",
     "Owners and managers: open the car (search the VIN, or tap **Put it in stock** on its Inbox card or Sales ARB claim). Under **Status** tap "
     "**In stock** and fill in the form: where it is, its next Target Run Date, what it needs and when it came back.\n\n"
     "The same record goes back to In stock here and in Kintone, so don't make an A or B record. Its Sales ARB claim is updated, and it "
     "waits for a new check-in and final check.\n\n"
     "On the Inbox card, **Checked: it's right** says the claim is right. The card stays open while someone still has work from it. "
     "Press **Resolved** when nobody has anything left to do: it takes the job off everyone's list."),
    ("title titles bobbi follow up critical received sent nextgear auction chase clerk", "Where do I see which cars are missing a title?",
     "**Office > Titles** (Owners and people with the **Titles** role). Every car is in one bucket: running, in stock or "
     "sold, with or without a title. **CRITICAL** is sold cars with no title 16 or more days after the sale.\n\n"
     "Tap any box in the list to change it: Title Status, Title Follow Up, notes, dates or money. It saves when you leave "
     "the box. Setting Title Status to YES or VALIDATED moves the car to the bucket with a title. Tap a column's name to sort. "
     "Changes are saved in Jimmy, not in Kintone.\n\n"
     "**Where it is** has buttons for each step: **Got it**, **Sent to NextGear**, **At the auction**. Each saves today's date. Tapped "
     "the wrong one? Change that date box, and Title Status if it changed too.\n\n"
     "Jimmy puts these on the title person's list by himself, one item each: cars with no title 7 days after we bought them (set a "
     "**Title Follow Up** date and the car comes back that day), and before each sale, running cars whose title isn't at the auction."),
    ("find search car stock vin", "How do I find a car?",
     "Use the search box at the top of your to-do page (on the dashboard it's the search in the top bar). "
     "Type a stock number, the last 6 of the VIN, year, make, model, vendor or location. Plain English works "
     "too, like \"blue Chevy truck from JL Freed last Tuesday\". On a car that comes up, tap where it is now if Jimmy has it wrong."),
    ("ask teammate @ note", "How do I ask a teammate for something?",
     "At the bottom of your to-do page, open **Ask someone on the team**, pick the person, type what you need, "
     "add a stock number if it's about a car, set the due date and tap **Send**. On a car page you can also "
     "write a note and tag them with @name. It goes to #1 on their list, and the answer comes back to you."),
    ("list page link todo to-do", "Where is my to-do list?",
     "Your list is the link in Jimmy's morning text. It always has the same address, so bookmark it or add it "
     "to your home screen. The most important item is always #1 at the top; tap an item when it's done and it "
     "disappears. Lost the link? Ask a manager to resend it."),
    ("inspection check-in final", "How do I do a check-in or final inspection?",
     "Cars waiting for you are on your to-do page. Tap its **Start** button to open the form on the car page. "
     "Mark each area Pass or Fail; every Fail needs details (type or use the mic), and Body Damage, PDR, Glass and Wheels Fails also need a photo (others optional). At check-in every Fail also needs who does it and a due date, unless the car may go back. Two separate problems in one area (loud exhaust and a bad transmission)? Tap Add another problem under it: each gets its own vendor, due date and step. Parts needed? Tap Yes and say which parts; it goes on the Parts task. Each Fail becomes "
     "a recon step. A passing final inspection also needs the walkaround video (a failed one can be saved without it): tap **Record or pick walkaround video**, "
     "pick the video, and once it says **Kept on this phone** you can save the check and go to the next car while it sends. "
     "Keep Jimmy open with the screen on until the bar at the bottom says it's sent; if you lock the phone or leave Jimmy, it carries on "
     "when you open Jimmy again. The car passes once its video is in. Set the camera to what the form shows "
     "(720p HD at 30 fps to start; owners can pick 1080p in Settings > Videos): 4K only makes the upload slower. Buyers get a public "
     "link to watch it, and the auction list has a CSV of every car's link."),
    ("cover covering vacation sick", "How do I cover for someone who is out?",
     "Managers and owners: on the dashboard go to Team > Covering (or tap \"Who's covering\" on your list). Pick "
     "who is out, who covers, and the dates (or for good). Their tasks show on the cover's list until they're back."),
    ("off track run date target", "What does \"off track\" mean?",
     "Every car has a Target Run Date: the Friday Manheim sale it's aimed at. It has to be finished by 6 PM the "
     "night before. A car is off track when a step is late, its projected ready date misses that cutoff, or no "
     "run date was entered. Off-track cars show on the recon board."),
    ("role roles permission permissions access location who", "Who can do what, and how do I give someone a role?",
     "Everyone on **Settings > People** has one or more roles: Admin, Owner, Manager, Billing, Check In / Final Check, "
     "Parts, Driver, Internal Detail, Wash, Mechanic, Wheel or Misc, Purchase ARB and Buyer. Most roles work by "
     "location: All, or Manheim, Wyandotte Road or Salem. People shows what each role **can** and **can't** do.\n\n"
     "1. Settings > People, tap **Edit ...'s phone, email and roles** on the person.\n"
     "2. Tick each role, and tick All or the locations it covers.\n"
     "3. Save. It works right away and is in the History log.\n\n"
     "Owners change everyone except Owners and Admins; only an Admin changes those. Vendors aren't on People: "
     "they're on the Vendors list."),
    ("move car where is location wrong fix locations change update", "How do I change where a car is?",
     "Anyone on the team can, no manager needed (vendors can't).\n\n"
     "- **By text:** text Jimmy the stock number and the place, like \"Move stock B96936 to C&H Quality Car Care\" "
     "or \"Move 4821 to Manheim lot\". Use a vendor's name as it is on Jimmy's list, one of our lots, or Manheim "
     "Auto Auction. Don't start it with Help.\n"
     "- **On your Jimmy list:** tap **Fix car locations**, then one tap per car (tick several to move them together).\n"
     "- **On the car page:** the **Where it is** box.\n\n"
     "Every move is saved with your name. Our Manheim lot and Manheim Auto Auction are different places."),
    ("cars to update up to date missing still need something left tuesday", "Which cars aren't up to date?",
     "Tap **Cars to update** at the bottom of your Jimmy list (on the dashboard: **Cars > Cars to update**). The number is how many "
     "cars in stock still need something, and each car shows only what it's missing:\n\n"
     "- **Location:** tap **Yes, it's there**, or say where it really is.\n"
     "- **Run date:** pick the sale and tap **Set**. Managers and owners can, and so can Check In / Final Check and Parts people "
     "when the car has no good date.\n"
     "- **Check-in** and **Final check:** the button opens the form on the car's page.\n\n"
     "Tick several cars to confirm, move or date them together. A car drops off when nothing is missing."),
    ("run list run date target run date add car put on run sale auction change text", "How do I put a car on a run list?",
     "Owners and managers can:\n\n"
     "- **By text:** text Jimmy the stock number and the sale, like \"Add 4821 to the 12/29 run list\" or \"Move 4821 to the "
     "1/8 run list\". One text can name several cars. Jimmy changes the Target Run Date and texts back. Don't start it with "
     "Help, and keep other requests in a separate text.\n"
     "- **On the car page:** change **Target Run Date**.\n"
     "- **On the run list:** **Change date** on the car's row.\n\n"
     "Anyone else's text goes to the Inbox, where an owner or manager can do it with one tick. To take a car off a run with no new "
     "date, use **Pull a car from this run** on the recon board."),
    ("processing location locations checked in salem wyandotte manheim", "What is a car's processing location?",
     "It's the Glenside location that checked the car in, picked in the **Checked in at** box on the check-in "
     "inspection. It stays with the car, even while it's at a vendor. Parts and in-house work for the car go to "
     "whoever has that role at that location. Managers can change it on the car page. **Reports > Locations** "
     "compares our locations side by side, and the recon board has a chip for each location."),
    ("cost costs receipt credit card small", "How do I add a small cost or a receipt?",
     "Owners, managers and Billing add every small cost in Jimmy (from Fri 12/18), never in Kintone's cost boxes.\n\n"
     "- **One car:** open the car page, Costs, **Add a cost**: type, paid by, paid to, amount, date, what it was for "
     "and the receipt photo (required for credit card).\n"
     "- **A stack of receipts:** Office > Costs (or the Costs link on your list) has quick rows; one receipt for "
     "several cars is one row per car.\n"
     "- **Forwarded receipts** texted or emailed to Jimmy wait on the Costs page with an Add button.\n\n"
     "A wrong line is voided with a reason, never erased. Vendors never see costs."),
    ("register run list auction excel send wednesday which cars running", "How do I send the auction our run list?",
     "Open **Office > Register run list**. It has the cars running the next sale with the columns the auction needs. Tap "
     "**Download the Excel file** and email it to the auction. It's due Wednesday for a Friday sale. Pulled cars are left off."),
    ("month end accrual inventory csv accounting last day email", "Where is the month-end inventory for accruals?",
     "Jimmy emails it at 11 PM on the last day of each month: every car in stock or pending, but not Annville cars, with what we paid and total recon, as a CSV. "
     "Owners and Billing can open **Reports > Accrual inventory** any day to see it or tap **Download the CSV**. Past months stay "
     "there. Cars with no purchase price are named, because the total leaves them out."),
    ("not at auction yet missing needs a ride", "Which cars aren't at the auction yet?",
     "Open **Office > Not at auction yet**, or the link at the bottom of your own Jimmy list. The big number is how many cars "
     "due for the next sale aren't at Manheim Auto Auction, with where each one is and what's holding it up. If one is "
     "already there, tap **It's there**."),
    ("run order run number reorder move car auction list sheet drag", "How do I change the run order?",
     "Owners and managers: open the **Run list** (or Reports > Auction sheet). Drag a car by the three lines, or type its new "
     "**Run #** and press Enter. The cars between shift by one and Kintone gets the new numbers. Tap **Undo** to take it back."),
    ("change auction date move car next sale different run postpone", "How do I move a car to another auction date?",
     "Owners and managers: open the **Run list** and tap **Change date** under the car's stock number. Pick the new sale and say "
     "why it's moving. The car goes to that run list, its unfinished steps get new due dates planned back from the new sale, "
     "and its old Run # is cleared."),
    ("no sale no-sale didn't sell unsold next week target run date move all", "What do I do with the cars that didn't sell?",
     "Owners and managers: first upload Manheim's Sales export under **Office > Auction & NextGear**, which marks the sold cars **Sold** "
     "(or mark them on their car pages). Then open the **Run list** and tap "
     "**Move the ones that didn't sell to the next sale** at the top (from noon on sale day). Check the list, untick any car that "
     "shouldn't move, and tap **Move**. The cars go to the next sale in Jimmy and Kintone, and **Undo** puts them back."),
    ("cost review estimate floor sale day before auction sheet reviewed", "How do I do the cost review before a sale?",
     "Owners and Billing: open **Office > Cost review** the day before the sale. It lists every car running.\n\n"
     "1. Check each car's purchase price and costs. **No price** means the car has no Floor until you type one.\n"
     "2. Add an estimate (amount, type, what for) for anything we haven't been billed for yet.\n"
     "3. Tap **Mark reviewed**. If the car's Floor changes later, it asks for another look.\n\n"
     "**Floor** = purchase price - ARB credit + costs + estimates. It goes on the auction sheet, emailed at 8 PM the night "
     "before the sale. When a real bill comes in, tap **Yes, drop the estimate** so it isn't counted twice."),
    ("video training watch new learn start", "Is there a video that shows how Jimmy works?",
     "Yes. Tap **How Jimmy works** near the bottom of your to-do page (or the link in your welcome email) for a "
     "short video with captions: the morning link, your list in order, checking items off, asking a teammate, "
     "and Help. Vendors have their own video on their page. The billing office has one too, on entering costs and "
     "receipts: jimmy.glensideauto.com/training/billing, and a short one on entering costs now that the old Kintone "
     "costs are in Jimmy: jimmy.glensideauto.com/training/costs."),
    ("stop texts opt out", "How do I stop or restart Jimmy's texts?",
     "Reply STOP to stop texts (you'll get email instead) and START to turn them back on."),
    ("ask jimmy report data", "What's the difference between Help and Ask Jimmy?",
     "Help explains how to use Jimmy. Ask Jimmy answers questions about the cars and numbers (\"which cars are "
     "late?\") and can schedule reports; it's for people with Prompt Permission, which an owner turns on."),
]

# Vendors (Marc, Dec 17): the same Help box on their page, answered from vendor docs only (no dollars, no other vendors)
VENDOR_FAQ = [
    ("note", "Can I leave Glenside a note about a car?",
     "Yes. On the car's card, open **Note to Glenside**, type your note and tap **Send note**. It goes on the car for "
     "Glenside's team and to the car's manager. For a problem that stops the work, use **Something else > Report a "
     "problem** instead."),
    ("estimate", "How do I send an estimate?",
     "Open the car on your page and tap **Send estimate**. Type the total and the work, add a photo or PDF of the "
     "estimate and a few BEFORE photos, then send. Don't start until Glenside approves it: you'll get a text."),
    ("invoice", "How do I send my final invoice?",
     "Tap **Send final invoice** on the car (photo or PDF), or email it to jimmy@glensideauto.com, or text a photo to "
     "Jimmy. Put the stock number (the last 6 of the VIN) on it."),
    ("done finished photos", "The job is done. What do I do?",
     "Open the car, tap **Done: add completed photos**, add the photos and tap **Done**."),
    ("parts wait waiting", "I'm waiting on a part. What do I tap?",
     "Open the car, tap **Something else**, type the part and the date it arrives, and tap **Waiting on parts**."),
    ("more extra work problem", "I found more work. What do I do?",
     "Open the car, tap **Something else**, type the extra amount and what you found, add photos and tap **Send "
     "extra-work estimate**. Don't do the extra work until Glenside approves it."),
    ("stop texts", "How do I stop texts?",
     "Reply STOP to any text from Jimmy. Texts are how Jimmy tells you about your cars, so without them you'll only "
     "get email."),
]

VENDOR_SYSTEM = """You are the Help desk for Jimmy, Glenside Auto Sales' assistant for recon work. The person asking is \
one of Glenside's VENDORS (a body shop, mechanic, detailer or similar), not an employee.

Your job: answer HOW-TO questions about using their Jimmy work page and Jimmy's texts: which button to tap, what a \
word means, what to send, and what happens next.

Rules
- Base every answer on the vendor docs below. If they don't cover it, say you're not sure and tell them to call \
Glenside at 215-784-7052. Never invent buttons, pages or rules.
- You have NO access to their cars, dollars, payments or messages. For a question about a car, a payment or an \
approval, tell them to reply to Jimmy's text with the stock number, or call Glenside.
- Never mention what anything costs Glenside, other vendors, employees' names, the dashboard or internal pages.
- Vendors never sign in: everything is their private work page link and texts.
- Be short and practical: lead with the answer, then numbered steps if there are steps. Plain words.

<docs>
{docs}
</docs>"""


def vendor_docs() -> str:
    from . import overview
    parts = ["\n".join(overview.VENDOR_INTRO)]
    for _k, title, _sub, feats in overview.VENDOR_SECTIONS:
        parts.append(f"## {title}\n" + "\n".join(f"- {f[0]}: {f[1]}" for f in feats))
    parts.append("## The vendor training video, step by step\n"
                 + "\n".join(f"- {a}: {b}" for a, b in training.GUIDE["vendors"]))
    parts.append("## The email vendor training video (vendors who use email instead of texts), step by step\n"
                 + "\n".join(f"- {a}: {b}" for a, b in training.GUIDE["vendors-email"]))
    parts.append("## Common questions\n" + "\n".join(f"Q: {q}\nA: {a}" for _k, q, a in VENDOR_FAQ))
    return "\n\n".join(parts)


SYSTEM = """You are the Help desk for Jimmy, Glenside Auto Sales' inventory and process manager (a used car \
dealer near Manheim, PA). Jimmy chases recon steps, vendors, estimates, drivers and bills by text and email, \
keeps Kintone up to date, and gives every person a to-do page; owners and managers also have a web dashboard.

Your job: answer HOW-TO questions about using Jimmy for the team member asking: where to find something, which \
button to tap, what a status or word means, what text to send, who approves what, and what happens next.

Rules
- Base every answer on Jimmy's documentation below. If the docs don't cover it, say you're not sure and tell \
them who to ask (their manager, or Marc). Never invent buttons, pages or rules.
- You have NO access to live data (cars, vendors, dollars, people, messages). If they ask about the data \
("where is stock 1234?", "which cars are late?"), say Help can't see the cars, and point them to the search box \
on their page or dashboard, their to-do list, Ask Jimmy if they have Prompt Permission, or a manager.
- Answer for THEIR role (given with the question). Staff without dashboard sign-in use their to-do page link, the \
car pages it links to, and texts; don't send them to dashboard pages. Managers sign in to the dashboard but can't \
open owner-only pages (Owner home, the owner-only Settings cards, History log, Auction sheet settings). Only give setup steps \
(Render, Kintone fields, Twilio, environment variables, keys) to owners; others should ask an owner.
- Never reveal secrets, codes or private links. Never promise Jimmy will do something it doesn't.
- Be short and practical: lead with the answer, then numbered steps if there are steps. Plain words a busy \
lot worker understands; no code, no file names, no technical terms.

<docs>
{docs}
</docs>"""

SMS_NOTE = ("This question came by text: answer in at most 3 short sentences of plain text (no markdown, no "
            "lists, no tables), under 450 characters.")


# ---- docs ---------------------------------------------------------------------------------
_docs_cache: dict[bool, str] = {}


def forget_docs() -> None:
    """The roadmap changed without a release: read the docs again."""
    _docs_cache.clear()


def docs_text(owner: bool) -> str:
    """Jimmy's docs folder, read once per process. Non-owners don't get the setup docs."""
    if owner in _docs_cache:
        return _docs_cache[owner]
    from . import roadmap
    parts = []
    for f in sorted(DOCS_DIR.glob("*.md")):
        if not owner and f.name in OWNER_ONLY_DOCS:
            continue
        try:
            body = roadmap.text() if f.name == "roadmap.md" else f.read_text(encoding="utf-8")
            parts.append(f"<doc name=\"{f.stem}\">\n{body}\n</doc>")
        except OSError:
            continue
    faq = "\n".join(f"Q: {q}\nA: {a}" for _k, q, a in FAQ)
    parts.append(f"<doc name=\"common-questions\">\n{faq}\n</doc>")
    _docs_cache[owner] = "\n\n".join(parts)
    return _docs_cache[owner]


# ---- who --------------------------------------------------------------------------------
def can_use(p: "Person | None") -> bool:
    """Help by text and email: team members."""
    return p is not None and p.kind == "team" and p.contact_status != "Inactive"


def can_ask(p: "Person | None") -> bool:
    """The Help box on a person's page: team members and vendors (Dec 17)."""
    return p is not None and p.kind in ("team", "vendor") and p.contact_status != "Inactive"


def role_of(p: "Person") -> str:
    """owner / manager / billing / staff / vendor: which pages they can be sent to (main role from their tags)."""
    if p.kind == "vendor":
        return "vendor"
    r = (p.role or "").strip().lower()
    if r in ("owner", "admin"):
        return "owner"
    return r if r in ("manager", "billing") else "staff"


def role_text(j: "Jimmy", p: "Person") -> str:
    r = role_of(p)
    if r == "vendor":
        return f"Asked by {p.name}, a Glenside vendor (no sign-in; their private work page and texts only)."
    out = [f"Asked by {p.name.split()[0]}, role: {p.role or 'no role yet'}"]
    try:
        from . import people
        title = people.profile(j, p).get("title")
        if title and title.lower() != (p.role or "").lower():
            out.append(f"job: {title}")
    except Exception:  # noqa: BLE001
        pass
    try:  # role tags with locations (jimmy/roles.py, Dec 17) and what each lets them do
        from . import roles
        t = roles.tags(j, p)
        if t:
            out.append(f"role tags: {roles.label_tags(t)}")
            out.append("what their roles allow: " + " ".join(f"[{k}] can: {roles.CAN_DO[k]} can't: {roles.CANT_DO[k]}"
                                                            for k in t if k in roles.CAN_DO))
    except Exception:  # noqa: BLE001
        pass
    out.append({"owner": "an owner: full dashboard including every Settings card and the History log",
                "manager": "a manager: signs in to the dashboard (no owner-only pages), approves estimates on cars they "
                           "bought (or their steps when a car has no buyer), edits cars and steps, sets up covering",
                "billing": "Billing: signs in to the dashboard and sees every car, its full history, invoices and costs; "
                           "can add and void costs and write notes and answer team asks, nothing else (no People, "
                           "Covering or settings pages; can't edit cars or steps or approve estimates)",
                "staff": "staff: no dashboard sign-in; uses their own to-do page link, car pages and texts; car search "
                         "is view only"}[r])
    out.append("has Prompt Permission (can use Ask Jimmy)" if A.has_permission(j, p) else "no Prompt Permission")
    return "; ".join(out) + "."


# ---- asking ------------------------------------------------------------------------------
@dataclass
class HelpAnswer:
    run_id: int
    text: str
    status: str
    cost: float


def asked_today(j: "Jimmy", name: str) -> int:
    start = local(j.cfg, j.now()).replace(hour=0, minute=0, second=0, microsecond=0)
    with j.db.engine.connect() as c:
        return int(c.execute(select(func.count()).select_from(help_runs).where(and_(
            help_runs.c.person == name, help_runs.c.ts >= start, help_runs.c.status == "done"))).scalar() or 0)


def _fake_answer(q: str, faq: list | None = None) -> str:
    """Without an API key (sample data, tests): the closest common question."""
    words = set(re.findall(r"[a-z@-]+", q.lower()))
    best, score = None, 0
    for keys, question, ans in (faq or FAQ):
        s = sum(2 for k in keys.split() if k in words or any(w.startswith(k) for w in words))
        s += len(words & set(re.findall(r"[a-z]+", question.lower())) - {"how", "do", "i", "a", "the", "what", "is", "my"})
        if s > score:
            best, score = (question, ans), s
    if best is None:
        return ("I'm not sure about that one. Try asking another way, or ask your manager. Help explains how to use "
                "Jimmy; it can't look up cars or numbers.")
    return best[1]


def ask(j: "Jimmy", who: "Person", question: str, channel: str = "web", where: str = "") -> HelpAnswer:
    """Answer one how-to question for this person. where = the page they asked from (dashboard)."""
    question = (question or "").strip()[:2000]
    r = role_of(who)
    now = j.now()

    def done(text: str, status: str, cost: float = 0.0, tin: int = 0, tout: int = 0) -> HelpAnswer:
        with j.db.engine.begin() as c:
            rid = c.execute(insert(help_runs).values(
                ts=now, person=who.name, role=r, channel=channel, question=question, answer=text, status=status,
                cost=round(cost, 5), input_tokens=tin, output_tokens=tout)).inserted_primary_key[0]
        j.db.log("help_answer", person=who.name, actor="jimmy", channel=channel, run_id=rid, status=status,
                 cost=round(cost, 4), summary=A.summary(text)[:300])
        return HelpAnswer(rid, text, status, cost)

    j.db.log("help_question", person=who.name, actor=who.name, channel=channel, question=question[:1000], page=where[:100])
    if not (can_use(who) or (channel == "page" and can_ask(who))):
        return done("Help is for the Glenside team. Questions about a car? Reply to Jimmy's text or call the office.",
                    "refused")
    if not question:
        return done("Type a question, like \"How do I approve an estimate?\"", "refused")
    if A.over_cap(j):
        return done("Help is paused for the rest of the month: the AI budget is used up. Ask your manager, or an "
                    "owner can raise the cap on the Ask Jimmy page.", "capped")
    if asked_today(j, who.name) >= HELP_DAILY:
        return done(f"That's {HELP_DAILY} Help questions today, the daily limit. Ask your manager, or try again "
                    "tomorrow.", "limit")
    cl = A.client(j)
    if isinstance(cl, A.FakeClaude):
        return done(_fake_answer(question, VENDOR_FAQ if r == "vendor" else None), "done")
    today = local(j.cfg, now)
    intro = (f"Today is {today.strftime('%A %-m/%-d/%Y')}. {role_text(j, who)} Asked by "
             f"{ {'web': 'the dashboard', 'page': 'their to-do page', 'sms': 'text', 'email': 'email'}.get(channel, channel)}"
             + (f" (on the {where} page)" if where else "") + "."
             + ("\n" + SMS_NOTE if channel == "sms" else "")
             + f"\n\n<question>\n{question}\n</question>")
    text_ = VENDOR_SYSTEM.format(docs=vendor_docs()) if r == "vendor" else SYSTEM.format(docs=docs_text(r == "owner"))
    system = [{"type": "text", "text": text_, "cache_control": {"type": "ephemeral"}}]
    try:
        resp = cl.beta.messages.create(
            model=j.cfg.anthropic_model, max_tokens=2000, system=system,
            messages=[{"role": "user", "content": intro}], output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        cost, tin, tout = A._add_cost(j, resp.usage)
        if resp.stop_reason == "refusal":
            return done("Help can't answer that one. Ask your manager.", "refused", cost, tin, tout)
        text = "\n".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
        return done(text or "No answer came back. Try asking another way.", "done" if text else "error", cost, tin, tout)
    except Exception as e:  # noqa: BLE001
        j.db.log("help_error", person=who.name, error=repr(e)[:500])
        return done("Help hit an error. Try again in a minute, or ask your manager.", "error")


def runs(j: "Jimmy", person: str | None = None, limit: int = 20) -> list[dict]:
    q = select(help_runs).order_by(help_runs.c.id.desc()).limit(limit)
    if person:
        q = q.where(help_runs.c.person == person)
    with j.db.engine.connect() as c:
        return [_row(r) for r in c.execute(q)]


def get_run(j: "Jimmy", run_id: int) -> dict | None:
    with j.db.engine.connect() as c:
        r = c.execute(select(help_runs).where(help_runs.c.id == run_id)).first()
    return _row(r) if r else None


# ---- text and email ---------------------------------------------------------------------------
def question_in(body: str) -> str | None:
    """The question in "Help how do I ...", or None (not a help question; a bare HELP isn't one)."""
    m = HELP_RE.match(body or "")
    return m.group("q").strip() if m else None


HELP_HINT = " Team: text Help and your question, like \"Help how do I approve an estimate?\""


def handle_message(j: "Jimmy", p: "Person", channel: str, from_addr: str, body: str) -> list[str] | None:
    """A "Help ..." text or email from a team member. None = not a help question."""
    q = question_in(body)
    if q is None or not can_use(p):
        return None

    def work() -> None:
        try:
            ans = ask(j, p, q, channel)
            text = A.plain(ans.text)
            if channel == "sms":
                if len(text) > SMS_MAX:
                    text = text[:SMS_MAX].rsplit(" ", 1)[0] + "…"
                A._reply(j, p, "sms", from_addr, f"Jimmy: {text}", "Jimmy help")
            else:
                A._reply(j, p, "email", from_addr, text + "\n\nJimmy\nGlenside Auto Sales · Since 1949!",
                         f"Jimmy help: {q[:70]}")
        except Exception as e:  # noqa: BLE001
            j.db.log("help_error", person=p.name, error=repr(e)[:500], channel=channel)
    if getattr(j, "ask_sync", False):
        work()
    else:  # Twilio and Postmark don't wait long for a webhook
        import threading
        threading.Thread(target=work, daemon=True).start()
    return []


# ---- pages ------------------------------------------------------------------------------------
CSS = """<style>
.help textarea{width:100%;box-sizing:border-box;font-size:17px;font-family:inherit;padding:12px;border:1px solid #ccd;
border-radius:10px;min-height:76px;resize:vertical}.help .row{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:10px}
.help .hint{font-size:13px;color:#666}.sugg{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0 0}
.sugg button{font:inherit;font-size:14px;background:#fff;color:#2b2f36;border:1px solid #cfd3da;border-radius:16px;padding:6px 12px;
cursor:pointer;font-weight:500}.sugg button:hover{border-color:#2b2f36}
.hans{background:#fff;border-radius:12px;padding:6px 18px 12px;box-shadow:0 1px 2px rgba(0,0,0,.06);font-size:15px;line-height:1.5;margin:12px 0}
.hans .q{background:#eef1f5;border-radius:10px;padding:10px 12px;font-size:15px;margin:12px 0 4px;font-weight:600}
.hans h3,.hans h4,.hans h5{margin:14px 0 6px}.hans .meta{font-size:12px;color:#777;margin:8px 0 0}
.hpast{font-size:14px}.hpast li{margin:4px 0}
#hworking{display:none;margin-left:6px;font-weight:600}.busy #hworking{display:inline}
</style>"""

BUSY_JS = """<script>document.querySelectorAll('form.helpf').forEach(function(f){f.addEventListener('submit',function(){
f.classList.add('busy');var b=f.querySelector('button[type=submit]');if(b){b.disabled=true;b.textContent='Thinking…'}})});
document.querySelectorAll('.sugg button').forEach(function(b){b.addEventListener('click',function(e){e.preventDefault();
var f=b.closest('form'),t=f.querySelector('textarea');t.value=b.textContent;f.requestSubmit?f.requestSubmit():f.submit()})})</script>"""


def suggestions(p: "Person") -> list[str]:
    r = role_of(p)
    if r == "vendor":
        return [q for _k, q, _a in VENDOR_FAQ]
    keys = {"billing": ["cost costs receipt credit card small", "bill invoice upload statement",
                        "find search car stock vin", "processing location locations checked in salem wyandotte manheim",
                        "ask teammate @ note", "ask jimmy report data"],
            "staff": ["list page link todo to-do", "find search car stock vin", "ask teammate @ note",
                      "inspection check-in final", "bill invoice upload statement", "stop texts opt out"],
            }.get(r, ["approve", "role roles permission permissions access location who", "cost costs receipt credit card small",
                      "cover covering vacation sick", "find search car stock vin", "ask jimmy report data"])
    return [q for k, q, _a in FAQ if k in keys]


def box(action: str, p: "Person", q: str = "", compact: bool = False) -> str:
    chips = "".join(f"<button type=button>{escape(s)}</button>" for s in suggestions(p))
    return (f"<form method=post action='{escape(action)}' class='help helpf'>"
            f"<textarea name=q id=helpq placeholder='Ask how to do something in Jimmy, e.g. "
            f"{'How do I send an estimate?' if p.kind == 'vendor' else 'How do I approve an estimate?'}' "
            f"required>{escape(q)}</textarea><div class=row><button type=submit class=go>Ask</button>"
            "<span id=hworking></span>"
            + ("" if compact else "<span class=hint>Help explains how to use Jimmy. It can't see cars or numbers.</span>")
            + f"</div><div class=sugg>{chips}</div></form>")


def answer_html(j: "Jimmy", run: dict) -> str:
    when = local(j.cfg, run["ts"]).strftime("%a %-m/%-d %-I:%M %p") if run.get("ts") else ""
    return (f"<div class=hans id=answer><div class=q>{escape(run['question'] or '')}</div>{A.render_md(run['answer'] or '')}"
            f"<p class=meta>{escape(when)} · Not right? Ask your manager, or ask again another way.</p></div>")


def past_html(j: "Jimmy", name: str, base: str, skip: int = 0) -> str:
    rs = [r for r in runs(j, name, 8) if r["id"] != skip and r["status"] == "done"]
    if not rs:
        return ""
    return ("<h3>Your recent questions</h3><ul class=hpast>" + "".join(
        f"<li><a href='{escape(base)}?run={r['id']}#answer'>{escape((r['question'] or '')[:120])}</a></li>" for r in rs)
        + "</ul>")


def staff_box(base: str, p: "Person") -> str:
    """The 'Need help?' box at the bottom of a team member's to-do page."""
    return (f"<style>.help textarea{{min-height:60px}}.help .sugg button{{width:auto;display:inline-block;margin:0;"
            f"padding:6px 12px;font-size:14px;font-weight:500;border-radius:16px;color:#2b2f36;border:1px solid #cfd3da;"
            f"background:#fff;min-height:0}}</style><details class=card id=help><summary>Need help? Ask how to "
            f"use Jimmy</summary>{box(base + '/help', p, compact=True)}{training.help_line(p)}"
            f"<p style='font-size:14px;margin:6px 0 0'><a href='#tour'>Show me around: how Jimmy works</a></p></details>")


def help_page_body(j: "Jimmy", p: "Person", base: str, run: dict | None, msg: str = "") -> str:
    owner_note = ""
    if role_of(p) == "owner":
        owner_note = (f"<p class=hint style='font-size:12px;color:#777'>Help uses the same monthly AI budget as Ask Jimmy "
                      f"(${A.spent(j):,.2f} of ${A.cap(j):,.0f} used). {HELP_DAILY} questions per person a day.</p>")
    return (CSS + (f"<p class=flash>{escape(msg)}</p>" if msg else "")
            + (answer_html(j, run) if run else "")
            + f"<div class=card>{box(base, p)}</div>"
            + training.section(p, both=base.startswith("/dashboard"), j=j)
            + ("<p class=card style='font-size:14px'>What can Jimmy do? <a href='"
               + ("/dashboard/about" if base.startswith("/dashboard") else "/about/vendors" if p.kind == "vendor" else "/about")
               + "'>Every feature in plain words</a>. New here? <a href='"
               + ("#tour" if base.startswith("/dashboard") else base.rsplit("/help", 1)[0] + "#tour")
               + "'>Show me around</a>.</p>")
            + past_html(j, p.name, base, run["id"] if run else 0) + owner_note + BUSY_JS)


def register(app: Any, j: "Jimmy", need: Any, go: Any) -> None:
    """Dashboard: /dashboard/help (everyone who signs in)."""
    from fastapi.responses import HTMLResponse, Response
    from starlette.concurrency import run_in_threadpool

    from .dashboard import adapt, page
    from .util import SPEECH_JS

    @app.get("/dashboard/help", response_class=HTMLResponse)
    def help_get(req: Request, run: int = 0, msg: str = "") -> str:
        snap, u = need(req)
        r = get_run(j, run) if run else None
        if r is not None and r["person"] != u.person.name:
            r = None
        body = help_page_body(j, u.person, "/dashboard/help", r, msg) + SPEECH_JS
        return adapt(j, page("Help", "Glenside Auto Sales · ask how to do something in Jimmy", body), u, "/help")

    @app.post("/dashboard/help")
    async def help_post(req: Request) -> Response:
        snap, u = need(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        q = form.get("q", "").strip()
        if not q:
            return go("/dashboard/help", "Type a question first.")
        ans = await run_in_threadpool(ask, j, u.person, q, "web")
        return go(f"/dashboard/help?run={ans.run_id}#answer")


def register_staff(app: Any, j: "Jimmy") -> None:
    """/t/<code>/help: the Help answer page for a team member's own link."""
    from urllib.parse import quote

    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response
    from starlette.concurrency import run_in_threadpool

    from . import todo
    from .dashboard import page
    from .util import SPEECH_JS

    def me(c: str) -> "Person":
        snap = j.k.snapshot()
        name = todo.lookup(j.cfg, c, j.db, [p.name for p in snap.team + snap.vendors if p.contact_status != "Inactive"])
        p = snap.person(name) if name else None
        if not can_ask(p):
            raise HTTPException(404)
        return p

    @app.get("/t/{c}/help", response_class=HTMLResponse)
    def staff_help(c: str, run: int = 0, msg: str = "") -> str:
        p = me(c)
        r = get_run(j, run) if run else None
        if r is not None and r["person"] != p.name:
            r = None
        body = help_page_body(j, p, f"/t/{c}/help", r, msg) + SPEECH_JS
        return page("Help", f"Glenside Auto Sales · <a href='/t/{c}' style='color:inherit'>back to my list</a>", body)

    @app.post("/t/{c}/help")
    async def staff_help_post(c: str, req: Request) -> Response:
        p = me(c)
        q = str((await req.form()).get("q") or "").strip()
        if not q:
            return RedirectResponse(f"/t/{c}/help?msg={quote('Type a question first.')}", status_code=303)
        ans = await run_in_threadpool(ask, j, p, q, "page")
        return RedirectResponse(f"/t/{c}/help?run={ans.run_id}#answer", status_code=303)

