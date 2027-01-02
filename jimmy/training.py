"""Training videos (Marc, Dec 15: "generic vendor training videos ... part of the welcome and help. Same for
employees").

Short videos with a voiceover and captions, made from Jimmy's real pages with made-up sample data:
* /training/team     How Jimmy works for the Glenside team (morning link, the to-do list in order, checking
                     items off, @asks, the Help box and "Help" texts, a vendor waiting on us, flagging a car for arbitration, the first-time tour). About 2.75 minutes.
* /training/drivers  Jimmy for drivers (Marc, Dec 22): look up any car in plain words, assigned or not, tap where it
                     is now, several at once, by text, and Picked up / Delivered. A driver's own video on their list,
                     Help and welcome email (kind_for).
* /training/process  How a car moves through Jimmy (Marc, Dec 15): check-in inspection, recon steps, vendors,
                     driver moves, estimates and approvals, completed photos, final inspection, auction list.
                     A narrated version of the team guide, including arbitration, vendor job statuses and the
                     walkaround video recorded in Jimmy, car card status marks. About 6.5 minutes.
* /training/billing  Jimmy for the billing office (Marc, Dec 17: "I need a video for my billing team"): costs go in
                     Jimmy from Fri Dec 18 (Costs page rows, receipts, one receipt for several cars, Kintone boxes, the car
                     page, duplicates and voids), receipts texted or emailed in, vendor invoices filed to cars, the month's
                     credit card CSV, and what the Billing role can and can't change. bills with no stock number, paid vs unpaid invoices and Bill.com. Mostly dashboard screens. About 6 minutes.
* /training/costs    Costs now that Kintone's are in Jimmy (Marc, Dec 21): the Kintone Vehicle Costing boxes brought
                     over (kintonecosts.py) as one line per box, new costs, late bills from before the cutoff without
                     counting them twice, the card statement, and a wrong Kintone amount (owner fixes Kintone, Import
                     again; never void a Kintone line). For Billing. About 3.5 minutes.
* /training/vendors  How Jimmy works for vendors (welcome email, signing the agreement and text consent,
                     insurance, their page, estimate + before photos then wait for approval, changes need
                     approval, completed photos, final invoice, job statuses, replying to texts, the first-time tour). About 3.5 minutes.
* /training/purchasearb, /training/salesarb, /training/carmoney, /training/dealjacket  One per money page (Marc,
                     Dec 21: "make videos for each of the pages", "all pages should have a video"): Office > Purchase ARB,
                     Office > Sales ARB, the car page's Purchase and floor plan card, Office > Deal Jacket Closing. Each page
                     shows its own video at the top (page_link). Filmed by scripts/training-video/moneypages.py.
* /training/vendors-email  How Jimmy works for vendors by email (Marc, Dec 18): texting is recommended; a vendor who
                     won't text must use email (or isn't in the system and gets no work). The same job, with the
                     welcome, the morning list, approvals and questions by email, and replying to Jimmy's emails.
                     Shown instead of the vendor video to vendors with no mobile, who replied STOP, or who signed
                     the agreement without text consent (email_only). About 4 minutes.

The pages are public (no names, no data) so a link can be texted or emailed to anyone. Files live in
jimmy/static/training/ (<kind>.mp4, .vtt captions, .jpg poster). To remake them after the pages change, see
scripts/training-video/README.md.

Where they're linked: the welcome email (welcome.py), every to-do page (todo.py), the Help box and the
dashboard Help page (help.py), and Help's common questions."""
from __future__ import annotations

from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person

DIR = Path(__file__).resolve().parent / "static" / "training"

VIDEOS: dict[str, dict[str, str]] = {
    "team": {"label": "Team training", "for": "For Glenside employees", "title": "How Jimmy works for the Glenside team", "short": "How Jimmy works", "length": "3½ min",
             "who": "Glenside employees", "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
             "covers": "The first-time tour, the morning link, your list in order, how your roles and locations bring you your work, checking items off, when a vendor is waiting on us, moving a car by text, asking a teammate, and Help."},
    # Marc, Dec 22: "I need a video for the drivers as I dont believe theyre using this"
    "drivers": {"label": "Driver training", "for": "For drivers", "title": "Jimmy for drivers", "short": "Jimmy for drivers", "length": "2 min",
                "who": "Glenside's drivers", "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                "covers": "Looking up any car in plain words (blue Jeep), even one that isn't on your list, tapping where it is now, "
                          "moving several at once, texting Jimmy a move, and Picked up and Delivered."},
    "vendors": {"label": "Vendor training", "for": "For vendors", "title": "How Jimmy works for vendors", "short": "How Jimmy works", "length": "3½ min",
                "who": "Glenside vendors", "ask": "Questions? Ask your Glenside contact.",
                "covers": "Signing up, the first-time tour, your page, estimates and approvals, telling us where the job stands, completed photos, "
                          "final invoices, and replying to Jimmy's texts."},
    # Marc, Dec 18: vendors who won't text must use email, or they aren't in the system and get no work
    "vendors-email": {"label": "Vendor training (email)", "for": "For vendors who use email", "title": "How Jimmy works for vendors by email",
                      "short": "How Jimmy works by email", "length": "4 min",
                      "who": "Glenside vendors who use email instead of texts", "ask": "Questions? Ask your Glenside contact.",
                      "covers": "Texting is recommended; without it, everything comes by email. Signing up for email, your page, the morning email, "
                                "estimates and approvals by email, job status, completed photos, final invoices, and replying to Jimmy's emails."},
    # Marc, Dec 15: a narrated version of the team guide "How a car moves through Jimmy"
    "process": {"label": "Car process", "for": "For the Glenside team", "title": "How a car moves through Jimmy", "short": "How a car moves through Jimmy", "length": "10 min",
                "who": "Glenside employees", "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                "covers": "One car from the check-in inspection to the Manheim auction, with the newest features: vendors told when the "
                          "check-in is saved, cars held for arbitration, parts, driver moves, finding any car and tapping where it is, estimates with "
                          "before photos, approvals and second quotes, vendor job statuses, the TV board, completed photos, the final inspection "
                          "with every known issue, a walkaround video that sends while you go to the next car, the buyers' video page, the run list and the cars not at the auction yet."},
    # Marc, Dec 17: "I need a video for my billing team" (costs in Jimmy from Fri Dec 18, the Billing role)
    "billing": {"label": "Billing training", "for": "For the billing office", "title": "Jimmy for the billing office", "short": "Jimmy for billing", "length": "6 min",
                "who": "Glenside's billing office", "ask": "Questions? Ask your manager, or text Jimmy HELP and your question.",
                "covers": "Entering costs and receipts from Fri Dec 18, one receipt for several cars, Kintone boxes, duplicates and voids, "
                          "texting or emailing receipts, vendor invoices, bills with no stock number, paid vs unpaid invoices and Bill.com, the credit card CSV, and what the Billing role can change."},
    # Marc, Dec 21: "a new billing video on how to enter the costs now that we brought the old ones in from Kintone"
    "costs": {"label": "Billing: Kintone costs", "for": "For the billing office", "title": "Costs now that Kintone's are in Jimmy",
              "short": "Costs after the Kintone move", "length": "3½ min", "who": "Glenside's billing office",
              "ask": "Questions? Ask your manager, or text Jimmy HELP and your question.",
              "covers": "The old Kintone Vehicle Costing boxes on every car (one line per box, dated 12/17, paid to Kintone's vendor), "
                        "entering new costs, late bills from before 12/18 without counting them twice, the card statement, "
                        "and what to do when a Kintone amount is wrong."},
    # Marc, Dec 19-20: the Inbox (inbox.py) feature video and how-to, for whoever checks it (Connor)
    "maildesk": {"label": "Inbox", "for": "For whoever checks the Inbox", "title": "Inbox: emails and texts about our cars",
                 "short": "Inbox", "length": "3 min", "who": "Glenside's Inbox", "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                 "covers": "Emails about our cars that aren't invoices: Jimmy's read and the cars it found, fixing what's wrong, suggestions and "
                           "telling Jimmy what to do, sending an email to someone or tagging them, keeping it open until it's resolved, "
                           "and how Jimmy learns to handle a sender's emails on its own."},
    # Marc, Dec 21: "make videos for each of the pages" (and "all pages should have a video"): one per money page,
    # shown on the page itself (page_link) and on Help for the people who can open that page.
    "mylist": {"label": "Your Jimmy list", "for": "For the Glenside team", "title": "Your Jimmy list",
               "short": "Your Jimmy list", "length": "2 min", "who": "Glenside employees",
               "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
               "covers": "The morning link, Do this next, your list in order, answering and tapping Done, asking a teammate, Help, "
                         "and the links at the bottom."},
    "carpage": {"label": "The car page", "for": "For the Glenside team", "title": "The car page",
                "short": "The car page", "length": "2 min", "who": "Glenside employees",
                "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                "covers": "Status (In stock, Pending, Sold, Voided), team notes and @asks, on track, run date, where the days went, where it is, "
                          "recon steps, history, costs, and finding any car."},
    "pendingsold": {"label": "Pending & sold", "for": "For owners, managers and the Pending & Sold role", "title": "Pending and sold cars",
                    "short": "Pending & sold", "length": "2½ min", "who": "Glenside's owners and managers",
                    "ask": "Questions? Text Jimmy HELP and your question.",
                    "covers": "Marking a car Pending, Sold or Voided on the car page, what changes in Kintone, and the weekly follow-up "
                              "until it's paid and the title is in."},
    "board": {"label": "Recon board", "for": "For owners and managers", "title": "The recon board",
              "short": "Recon board", "length": "1½ min", "who": "Glenside's owners and managers",
              "ask": "Questions? Text Jimmy HELP and your question.",
              "covers": "The numbers at the top, picking a location, cars by step, each car card, what's below the columns, "
                        "and the board on a phone."},
    "pulled": {"label": "Pulled from run", "for": "For owners and managers", "title": "Cars pulled from the run",
               "short": "Pulled from run", "length": "2 min", "who": "Glenside's owners and managers",
               "ask": "Questions? Text Jimmy HELP and your question.",
               "covers": "The red tile and card on the recon board, telling Manheim, Jimmy's May need pulling flags for Rob, the reason "
                         "on the car's tile, pulling a car by hand, the auction list, and every week in Reports."},
    "fixloc": {"label": "Fix car locations", "for": "For the Glenside team", "title": "Fix car locations",
               "short": "Fix car locations", "length": "2 min", "who": "Glenside employees",
               "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
               "covers": "Moving a car in one tap from your list: Check these first, our lots vs Manheim Auto Auction, several "
                         "cars at once, somewhere else, finding a car, and from the car page."},
    "purchasearb": {"label": "Purchase ARB", "for": "For owners, managers and the Purchase ARB role", "title": "Purchase ARB: arbitrating cars we bought",
                    "short": "Purchase ARB", "length": "2½ min", "who": "Glenside's Purchase ARB team",
                    "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                    "covers": "The numbers at the top, the Purchase ARB role, cars flagged at check-in, submitting and following up, "
                              "money received, cars Kintone marked for ARB, bringing in Kintone's ARB report, and stats by auction and buyer."},
    "salesarb": {"label": "Sales ARB", "for": "For owners, managers and the Sale ARB role", "title": "Sales ARB: cars a buyer arbitrated after we sold them",
                 "short": "Sales ARB", "length": "2½ min", "who": "Glenside's Sale ARB team",
                 "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                 "covers": "What sale arbitrations cost us, the Sale ARB role, bringing in Kintone's export, cost by month and reason, "
                           "each car's cost, filling in buybacks, repairs and resales, logging a claim and picking its outcome."},
    "carmoney": {"label": "Purchase and floor plan", "for": "For owners and billing", "title": "Purchase and floor plan on each car",
                 "short": "Purchase and floor plan", "length": "1½ min", "who": "Glenside's owners and billing office",
                 "ask": "Questions? Ask your manager, or text Jimmy HELP and your question.",
                 "covers": "The car page card: purchase price, Cash or Floorplan, dates paid and floored, principal, Int & Fees, where each "
                           "number comes from, fixing one, and the buyer's order and title."},
    "dealjacket": {"label": "Deal Jacket Closing", "for": "For owners and billing", "title": "Deal Jacket Closing: money owed on sold cars",
                   "short": "Deal Jacket Closing", "length": "2½ min", "who": "Glenside's owners and billing office",
                   "ask": "Questions? Ask your manager, or text Jimmy HELP and your question.",
                   "covers": "Kintone's Owed list, what we're owed, uploading Manheim receipts and NextGear statements, unapplied funds "
                             "(not owed), matching a payment, recording one by hand, and closing at $0."},
    "titles": {"label": "Titles", "for": "For owners and the Titles role", "title": "Titles: every car's title, in stock and sold",
               "short": "Titles", "length": "3 min", "who": "Glenside's title clerk and owners",
               "ask": "Questions? Ask your manager, or text Jimmy HELP and your question.",
               "covers": "What to work each day, the red bucket for sold cars with no title after 16 days, cars with no title 7 days after we buy them, "
                         "tapping where each title is, the list before each sale, changing and sorting the list, "
                         "notes, Title Follow Up dates, the money, and what Kintone sees."},
    "costreview": {"label": "Cost review", "for": "For owners and billing", "title": "The cost review before each sale",
                   "short": "Cost review", "length": "2½ min", "who": "Glenside's owners and billing office",
                   "ask": "Questions? Ask your manager, or text Jimmy HELP and your question.",
                   "covers": "Every car running the next sale: costs by type, a missing purchase price, adding estimates, the Floor, "
                             "the Reviewed tick, when the real bill comes in, and the auction sheet."},
    "auction": {"label": "Auction list", "for": "For the Glenside team", "title": "The auction list",
                "short": "Auction list", "length": "4 min", "who": "Glenside employees",
                "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                "covers": "Each car's row, ready or not and what's still to do, changing the run order, moving a car to another "
                          "sale, moving the cars that didn't sell, printing it, and the list on a phone."},
    "inventory": {"label": "Inventory", "for": "For owners, managers and Billing", "title": "The inventory page",
                  "short": "Inventory", "length": "1½ min", "who": "Glenside's owners, managers and Billing",
                  "ask": "Questions? Text Jimmy HELP and your question.",
                  "covers": "Every car in stock or pending in one list, sorting by any column, hiding pending cars, adding any field, "
                            "and saving it all as a named view."},
    "registerlist": {"label": "Register run list", "for": "For owners, managers and Billing", "title": "The register run list",
                     "short": "Register run list", "length": "1 min", "who": "Glenside's owners, managers and Billing",
                     "ask": "Questions? Text Jimmy HELP and your question.",
                     "covers": "The list that tells the auction which cars we're running: when it's due, checking it, and the Excel "
                               "file to email."},
    "tofinish": {"label": "Cars to update", "for": "For the Glenside team", "title": "Cars to update",
                 "short": "Cars to update", "length": "1 min", "who": "Glenside employees",
                 "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                 "covers": "What each car is still missing, confirming where it is, setting run dates, and starting its checks."},
    "notthere": {"label": "Not at auction yet", "for": "For the Glenside team", "title": "Not at the auction yet",
                 "short": "Not at auction yet", "length": "1 min", "who": "Glenside employees",
                 "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                 "covers": "How many cars due for the sale aren't at the auction, where each one is, what's holding it up, and "
                           "marking the ones that are there."},
    "people": {"label": "People and roles", "for": "For owners and managers", "title": "People and roles",
               "short": "People and roles", "length": "2 min", "who": "Glenside's owners and managers",
               "ask": "Questions? Text Jimmy HELP and your question.",
               "covers": "What each role can do, roles by location, finding people, each person's card, editing roles, text consent, "
                         "who can use Ask Jimmy, adding a person, and locations."},
    "costspage": {"label": "Costs", "for": "For billing", "title": "The Costs page",
                  "short": "Costs", "length": "3 min", "who": "Glenside's billing office",
                  "ask": "Questions? Ask your manager, or text Jimmy HELP and your question.",
                  "covers": "One row per receipt, credit card receipts, one receipt for several cars, Kintone's boxes, No match yet, "
                            "doubles and voids, texted and forwarded receipts, and the card statement."},
    "invoices": {"label": "Invoices", "for": "For billing", "title": "The Invoices page",
                 "short": "Invoices", "length": "1½ min", "who": "Glenside's billing office",
                 "ask": "Questions? Ask your manager, or text Jimmy HELP and your question.",
                 "covers": "Vendor invoices filed to each car once, bills with no stock number, paid vs unpaid, and Bill.com."},
    "ownerhome": {"label": "Owner home", "for": "For owners", "title": "Owner home",
                  "short": "Owner home", "length": "2 min", "who": "Glenside's owners",
                  "ask": "Questions? Text Jimmy HELP and your question.",
                  "covers": "Days from purchase to sale, cars in recon and ready for the sale, holding cost, underwater, recon "
                            "spend, approval speed, second quotes, the weekly trend, vendors, the team, the scorecard and goals."},
    "map": {"label": "Inventory map", "for": "For owners and managers", "title": "The inventory map",
            "short": "Map", "length": "1 min", "who": "Glenside's owners and managers",
            "ask": "Questions? Text Jimmy HELP and your question.",
            "covers": "Pins for the places with cars now, Show all vendors, tapping a pin, cars at risk, and cars with no position."},
    "underwater": {"label": "Underwater", "for": "For owners and managers", "title": "Underwater cars",
                   "short": "Underwater", "length": "1½ min", "who": "Glenside's owners and managers",
                   "ask": "Questions? Text Jimmy HELP and your question.",
                   "covers": "Cost so far vs the MMR at purchase, underwater cars, the cushion on the rest, cars Jimmy can't "
                             "tell yet, and entering MMRs."},
    "crtracker": {"label": "CR tracker", "for": "For owners, managers and CR Disputes", "title": "The CR tracker",
                  "short": "The CR tracker", "length": "1½ min", "who": "Glenside's owners, managers and CR Disputes",
                  "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                  "covers": "Which cars on a run still need a CR or a new one, saving a new CR, cars that didn't sell, and "
                            "drilling down to lists."},
    "carreports": {"label": "Carfax & CRs", "for": "For owners, managers and the Carfax & CRs role", "title": "Carfax & CRs",
                   "short": "Carfax & CRs", "length": "2 min", "who": "Glenside's owners, managers and whoever gets the reports",
                   "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                   "covers": "New cars that need a Carfax or a condition report on your list, how reports in Google Drive fill in "
                             "each car, the ones to look at, and files with no car."},
    "crdrops": {"label": "CR drops", "for": "For owners, managers and CR Disputes", "title": "CR drops",
                "short": "CR drops", "length": "1½ min", "who": "Glenside's owners, managers and CR Disputes",
                "ask": "Questions? Text Jimmy HELP and your question, or ask your manager.",
                "covers": "Money at stake, each drop and who fights it, disputing and notes, closing as Raised or Lost, "
                          "typing a sale CR, and the car page."},
    "statements": {"label": "Auction & NextGear", "for": "For owners and billing", "title": "Auction & NextGear files",
                   "short": "Auction & NextGear", "length": "1¼ min", "who": "Glenside's owners and billing office",
                   "ask": "Questions? Ask your manager, or text Jimmy HELP and your question.",
                   "covers": "Which dates to export, uploading the Manheim Sales and NextGear files, no doubles, each car's numbers, and the whole Manheim "
                             "sales report on the car, one line per sale."},
    # Marc, Dec 26: every Manheim payment and charge by day (mhsheet.py)
    "manheim": {"label": "Manheim payments", "for": "For owners and billing", "title": "Manheim payments, day by day",
                "short": "Manheim payments", "length": "1¼ min", "who": "Glenside's owners and billing office",
                "ask": "Questions? Ask your manager, or text Jimmy HELP and your question.",
                "covers": "Every Manheim payment and charge by day, searching for a car, amount or date, day totals, exporting, and adding older files."},
    # Marc, Dec 28: the month-end inventory for accruals (accrual.py)
    "accrual": {"label": "Accrual inventory", "for": "For owners and billing", "title": "The month-end accrual inventory",
                "short": "Accrual inventory", "length": "1¼ min", "who": "Glenside's owners and billing office",
                "ask": "Questions? Text Jimmy HELP and your question.",
                "covers": "The list of every car in stock or pending that Jimmy emails at 11 PM on the last day of the month: the totals, cars with no price, "
                          "the CSV, and past months."},
    'auctionsheet': {"label": 'Auction sheet', "for": 'For owners', "title": 'The auction sheet',
           "short": 'Auction sheet', "length": '1 min', "who": "Glenside's owners",
           "ask": 'Questions? Text Jimmy HELP and your question.',
           "covers": "Which cars are on it, the 8 PM email and PDF, pulled cars, every car's numbers and Floor, the next sale, and who gets it."},
    'days': {"label": 'Where the days go', "for": 'For owners and managers', "title": 'Where the days go',
           "short": 'Where the days go', "length": '1 min', "who": "Glenside's owners and managers",
           "ask": 'Questions? Text Jimmy HELP and your question.',
           "covers": 'One bucket per day, the average sold car, each sold car, and what each car in stock is waiting on today.'},
    'locations': {"label": 'Locations', "for": 'For owners and managers', "title": 'Locations',
           "short": 'Locations', "length": '1 min', "who": "Glenside's owners and managers",
           "ask": 'Questions? Text Jimmy HELP and your question.',
           "covers": 'Which location a car belongs to, each location side by side, the best in each column, and picking a period.'},
    'scorecard': {"label": 'Vendor scorecard', "for": 'For owners and managers', "title": 'The vendor scorecard',
           "short": 'Vendor scorecard', "length": '1½ min', "who": "Glenside's owners and managers",
           "ask": 'Questions? Text Jimmy HELP and your question.',
           "covers": "Spend and cars past target, vendors by type, score and turnaround, what to do, who isn't using Jimmy, and each vendor's paperwork."},
    'ask': {"label": 'Ask Jimmy', "for": 'For people with Prompt Permission', "title": 'Ask Jimmy',
           "short": 'Ask Jimmy', "length": '1 min', "who": "Glenside's owners and managers",
           "ask": 'Questions? Text Jimmy HELP and your question.',
           "covers": 'Asking in plain words, the answer, starter reports, scheduling a report, and AI spend.'},
    'builder': {"label": 'Report builder', "for": 'For people with Prompt Permission', "title": 'The report builder',
           "short": 'Report builder', "length": '1 min', "who": "Glenside's owners and managers",
           "ask": 'Questions? Text Jimmy HELP and your question.',
           "covers": 'Saying what report you want and when, examples, checking it, and My reports.'},
    'teamasks': {"label": 'Team asks', "for": 'For owners and managers', "title": 'Team asks',
           "short": 'Team asks', "length": '1 min', "who": "Glenside's owners and managers",
           "ask": 'Questions? Text Jimmy HELP and your question, or ask your manager.',
           "covers": "Every open @ask, who's waiting on whom, what's overdue, and asking from your own list."},
    'covering': {"label": "Who's covering", "for": 'For owners and managers', "title": "Who's covering",
           "short": "Who's covering", "length": '1 min', "who": "Glenside's owners and managers",
           "ask": 'Questions? Text Jimmy HELP and your question, or ask your manager.',
           "covers": "Who's out now, setting up a cover, for a while or for good, and what the person covering gets."},
    'settings': {"label": 'Settings', "for": 'For owners', "title": 'Settings',
           "short": 'Settings', "length": '1 min', "who": "Glenside's owners",
           "ask": 'Questions? Text Jimmy HELP and your question, or ask your manager.',
           "covers": 'Searching settings, the launch checklist, the grouped cards and their status, and the History log.'},
    'roadmap': {"label": 'Roadmap', "for": 'For owners', "title": 'The Roadmap',
           "short": 'Roadmap', "length": '1 min', "who": "Glenside's owners",
           "ask": 'Questions? Text Jimmy HELP and your question.',
           "covers": "What's coming next, how each thing will work, what's still to decide, and what's been built."},
    # Marc, Dec 25: the weekly profit report (profitplan.py)
    'profit': {"label": 'Profit recommendations', "for": 'For owners', "title": 'Profit recommendations',
           "short": 'Profit recommendations', "length": '2 min', "who": "Glenside's owners",
           "ask": 'Questions? Text Jimmy HELP and your question.',
           "covers": "Reading the weekly recommendations, telling Jimmy yes or no, whether they're working, his own rules, and who gets the email."},
    'consentpage': {"label": 'Text consent', "for": 'For owners and managers', "title": 'Text consent',
           "short": 'Text consent', "length": '1 min', "who": "Glenside's owners and managers",
           "ask": 'Questions? Text Jimmy HELP and your question, or ask your manager.',
           "covers": "Who signed, sending links to everyone not asked yet, texting only people who signed, and each person's row."},
    'agreementpage': {"label": 'Vendor agreement', "for": 'For owners and managers', "title": 'Vendor agreement',
           "short": 'Vendor agreement', "length": '1 min', "who": "Glenside's owners and managers",
           "ask": 'Questions? Text Jimmy HELP and your question, or ask your manager.',
           "covers": 'The one link vendors sign, approving the wording, inviting a vendor, each vendor at a glance, and the download.'},
    'history': {"label": 'History log', "for": 'For owners', "title": 'The History log',
           "short": 'History log', "length": '1 min', "who": "Glenside's owners",
           "ask": 'Questions? Text Jimmy HELP and your question, or ask your manager.',
           "covers": 'Searching everything Jimmy did by kind, days or in plain words, and what each entry shows.'},
    'helppage': {"label": 'Help', "for": 'For everyone', "title": 'Help',
           "short": 'Help', "length": '1 min', "who": 'Everyone at Glenside',
           "ask": 'Questions? Text Jimmy HELP and your question, or ask your manager.',
           "covers": 'Asking how to do something, common questions, the training videos, and Help on your own list.'},
    'about': {"label": 'What Jimmy does', "for": 'For everyone', "title": 'What Jimmy does',
           "short": 'What Jimmy does', "length": '1 min', "who": 'Everyone at Glenside',
           "ask": 'Questions? Text Jimmy HELP and your question, or ask your manager.',
           "covers": 'What Jimmy is for, the team and vendor versions, jumping to a part, and every feature in one line.'},
    # Marc, Dec 21: watch stats on the videos Jimmy hosts, under Reports (watchstats.py)
    'videostats': {"label": 'Training video views', "for": 'For owners', "title": 'Training video views',
           "short": 'Training video views', "length": '1½ min', "who": "Glenside's owners",
           "ask": 'Questions? Text Jimmy HELP and your question.',
           "covers": "Who watched which training video and how much, who hasn't watched theirs yet, and how Jimmy knows who watched."},
    # Marc, Dec 22: what sold and what we made, after each sale (auctionresults.py)
    "auctionresults": {"label": "Auction results", "for": "For owners", "title": "Auction results after each sale",
                       "short": "Auction results", "length": "2½ min", "who": "Glenside's owners",
                       "ask": "Questions? Text Jimmy HELP and your question.",
                       "covers": "The email after each sale, giving every car a result, No-sale, Floor, Estimated Profit and PAAR, "
                                 "costs that don't match Kintone, the Excel file, and who gets it."},
    # Marc, Dec 22: our own team's work by day and week (teamscore.py)
    'teamscore': {"label": 'Team scorecard', "for": 'For owners', "title": 'The team scorecard',
           "short": 'Team scorecard', "length": '2 min', "who": "Glenside's owners",
           "ask": 'Questions? Text Jimmy HELP and your question.',
           "covers": "Internal details, check-ins, final checks and driver moves by person and day, the cars behind each number, "
                     "and how average response time is worked out."},
}
# Which videos go with which dashboard page (shown on the page: page_link)
MONEY = ("purchasearb", "salesarb", "carmoney", "titles", "dealjacket", "pendingsold")
PAGES = ("mylist", "carpage", "board", "fixloc", "tofinish", "auction", "registerlist", "notthere", "inventory", "people", "ownerhome", "map", "underwater", "crtracker", "carreports", "crdrops",
         "auctionsheet", "days", "locations", "scorecard", "ask", "builder", "teamasks", "covering", "settings", "roadmap", "profit",
         "consentpage", "agreementpage", "history", "helppage", "about", "pulled", "videostats", "costreview", "auctionresults", "teamscore")  # one video per page (Dec 21)
# The written guide: the same steps as the video, word for word with its on-screen captions
# (scripts/training-video/scenes.py). Keep the two in step when a video is remade.
GUIDE: dict[str, list[tuple[str, str]]] = {
    'drivers': [
        ('Open your Jimmy list', "Tap the link Jimmy texts you in the morning. No sign-in. Add it to your home screen so it's always there."),
        ('Look up any car', "It doesn't have to be on your list. Type it like you'd say it, like blue Jeep. A stock number or the last 6 of the VIN works too."),
        ('See where Jimmy has it', 'Every match comes up, with where Jimmy thinks the car is and what it needs next.'),
        ('Not there? Tap where it is now', "Pick the lot it's on, or Manheim Auto Auction. Our Manheim lot and the auction are two different buttons."),
        ("That's it, it's saved", 'Everyone sees the new spot right away, with your name on it.'),
        ('At a vendor?', 'Open Somewhere else, type or pick the vendor, and tap Save.'),
        ('Moved a bunch of cars?', 'Tap Fix car locations, near the bottom of your list.'),
        ('Tick them, then tap one place', "Tick every car that's there, then tap the place in the bar at the bottom. They all move at once."),
        ('Or just text Jimmy', 'Text the stock number and where it is, like "Move stock 254906 to Manheim lot".'),
        ('When a move is on your list', "Tap Picked up when you get the car, and Delivered when you drop it off. Do it at the car: your phone's location is checked."),
    ],
    'team': [
        ('Your welcome email', 'It has the link to your own to-do page. Bookmark it or add it to your home screen. No sign-in, no dashboard: everything is a text and a link.'),
        ('A quick tour the first time', 'The first time you open your list, a short tour shows how it works. Open it again any time from Show me around. What Jimmy does explains every feature in plain words.'),
        ('One text each morning', 'Jimmy texts you one link to your list, plus urgent texts only. Texting is essential: it keeps car locations up to date and work moving.'),
        ('Number one is always next', 'Your list is already in order. #1 is the most important thing to do next.'),
        ('Your roles bring you your work', 'Your manager gives you roles on People, each for your locations, like Parts at Salem or Check In / Final Check at Manheim. Work for cars at your locations lands on your list.'),
        ('Teammates who need you come first', 'Type an answer and tap Send answer, or tap Done.'),
        ('Answered', 'It goes back to them, and drops off your list.'),
        ('A vendor is waiting on us', 'When a vendor is stuck waiting on Glenside (keys, a title, an answer), the manager gets a text right away. No answer in 2 working hours? A reminder. After 4, the owner hears.'),
        ('Check it off', 'Finished a job? Tap Done. It disappears and the next one moves up.'),
        ('Moved a car? Text Jimmy', 'Text the stock number and where the car is, like "Move 254903 to Keystone Collision". Saved with your name. Or tap Fix car locations on your list.'),
        ('Not what we bought? Flag it', 'On the check-in inspection, tick Arbitrate this car, say why, and add photos or a short video of the problem. It goes on the Arbitration list and to the person with the Arbitration role.'),
        ('Ask a teammate', 'Pick the person, type what you need, add the stock number (always the last 6 of the VIN), and tap Send. It lands at the top of their list.'),
        ('Need help? Just ask', 'Open Need help, ask in your own words, and tap Ask.'),
        ('Jimmy answers right away', 'Plain answers about how to use Jimmy.'),
        ('Or text Help', 'Text Jimmy the word Help and your question.'),
    ],
    'vendors': [
        ('Your welcome email', "Tap Open my work page. It's your own private page, so please don't share the link. No sign-in, no dashboard: everything is a text and a link."),
        ('Sign the vendor agreement', 'Tap Review and sign at the bottom of the email.'),
        ('Read the agreement', 'It covers estimates and approvals, turnaround times, payment, and insurance for our cars.'),
        ('Sign and add your insurance', "Type your name, upload your insurance certificate, sign with your finger, and tick both boxes. Texting is essential: it's how Jimmy keeps car locations and jobs up to date."),
        ('All set', 'Jimmy keeps a copy for you, and reminds you before your insurance expires.'),
        ('A quick tour the first time', 'The first time you open your page, a short tour shows how it works. Open it again any time from Show me around. What Jimmy does explains every feature in plain words.'),
        ('Your page', "Every Glenside car that's with you or coming your way, the job we need most on top. The stock number is always the last 6 of the VIN."),
        ('One link each morning', 'Jimmy texts you a link to your list. Keep texts on: your replies keep car locations and dates current.'),
        ('Send your estimate first', "Tap Send estimate. Enter the total and the work, then add the estimate and a few BEFORE photos. Photos straight from your phone's camera are fine, iPhone too."),
        ('Wait for approval', 'No work until Glenside approves the estimate.'),
        ('Approval comes in writing', 'Any change to the job needs a new approval before the extra work.'),
        ('Tell us where the job stands', "Tap Car's here or Working on it. Waiting on something? Open Something else and say what: a part and the date it arrives, or something you need from Glenside."),
        ('Waiting on us? We hear about it', 'You can text it too. Waiting on Glenside goes straight to your Glenside contact, and Jimmy keeps after it until you have an answer.'),
        ('Finished? Add completed photos', 'Open the car, add your completed photos, and tap Done.'),
        ('Send your final invoice', 'Tap Send final invoice on the car, email it to jimmy@glensideauto.com, or text a photo of it to Jimmy. Put the stock number (last 6 of the VIN) on it.'),
        ("Just reply to Jimmy's texts", 'When a car needs an answer, reply in plain words with the stock number: yes, done, or a new date and the reason.'),
    ],
    'vendors-email': [
        ('Your welcome email', "Tap Open my work page. It's your own private page, so please don't share the link. No sign-in, no dashboard: everything is an email and a link."),
        ("You're set up for email", 'Check this inbox during the day. Jimmy emails a link to your list each morning, and writes about a car only when it needs you.'),
        ('Sign the vendor agreement', 'Tap Review and sign at the bottom of the email.'),
        ('Read the agreement', 'It covers estimates and approvals, turnaround times, payment, and insurance for our cars.'),
        ('Sign, and leave the text box unticked', 'Type your name, upload your insurance certificate, sign, and tick I agree to the vendor agreement. Not texting? Leave the text box unticked, and Jimmy uses your email.'),
        ('All set', 'Jimmy keeps a copy for you, reminds you before your insurance expires, and emails you instead of texting.'),
        ('A quick tour the first time', 'The first time you open your page, a short tour shows how it works. Open it again any time from Show me around.'),
        ('Your page', "Every Glenside car that's with you or coming your way, the job we need most on top. The stock number is always the last 6 of the VIN."),
        ('One email each morning', 'Jimmy emails you a link to your list each morning. Open it first thing, so no car waits on you.'),
        ('Send your estimate first', 'Tap Send estimate. Enter the total and the work, then add the estimate and a few BEFORE photos.'),
        ('Wait for approval', 'No work until Glenside approves the estimate.'),
        ('Approval comes in writing', 'The approval shows on the car on your page. Any change to the job needs a new approval before the extra work.'),
        ('Tell us where the job stands', 'Tap Working on it. Waiting on something? Open Something else and say what: a part and the date it arrives, or something you need from Glenside.'),
        ('Finished? Add completed photos', 'Open Done: add completed photos, add them, and tap Done.'),
        ('Send your final invoice', 'Tap Send just the final invoice on the car, or email it to jimmy@glensideauto.com. Put the stock number (last 6 of the VIN) on it.'),
        ("Just reply to Jimmy's emails", 'When a car needs an answer, Jimmy emails you. Reply in plain words with the stock number: yes, done, or a new date and the reason.'),
    ],
    'process': [
        ('New cars wait for a check-in', 'Every newly stocked car shows on the list of whoever has Check In / Final Check at its location. Tap Start check-in inspection.'),
        ('New: find a car on your list', 'Type a stock number, part of the VIN, a color or a model, and your list shows only those cars. Run list, next to it, opens every car on the next sale.'),
        ('Pass or Fail, eight areas', "Every Fail needs details. Body Damage, PDR, Glass and Wheels also need a photo, unless the car isn't here; other photos are optional. Every Fail also needs who does it and a due date before you can save. Two separate problems in one area? Tap Add another problem, and each gets its own vendor and due date. Parts needed? Tap Yes and say which parts. Any phone photo works, iPhone too. Jimmy fills in his vendor pick for each Fail. Change it to any vendor, or to one of our in-house people."),
        ("Where it's checked in counts", 'Checked in at starts on where the car is. That location processes the car from now on, even at a vendor, and gets the credit on Reports > Locations.'),
        ('New: pick the sale at check-in', 'Target Run Date is required. Pick the sale the car is aimed at. No date is only for a car you flag for arbitration or a major mechanical issue.'),
        ('Not what we bought? Arbitrate it', 'Tick Arbitrate this car and say why: frame or flood damage, engine, miles, title, or anything announced wrong. The reason is required. Add photos or a short video as proof.'),
        ('Parts, notes, save', "Parts needed? Tap Yes and say which parts: it goes on a Parts task for whoever has Parts at the car's location. A major mechanical issue texts the buyer."),
        ('Save it, and the work goes out', 'Each Fail becomes a recon step with your notes and photos. The vendor you picked is told right away, and the driver move is set up. This car may go back, so its vendors wait.'),
        ('Held? The manager sends it', "If a car is flagged for arbitration or has a major mechanical issue, the manager taps Send to the vendor once it's staying."),
        ("Work goes to that location's people", "This car was checked in at Salem, so its parts went to Kevin, who has Parts at Salem. Detail goes the same way, and any step can be given to an in-house person at the car's location."),
        ('On the Arbitration list', "The car page shows the arbitration: why, who flagged it, who it's assigned to, and the photos and video. More can be added later."),
        ('Straight to whoever handles arbitration', 'The person with the Arbitration role on Settings > People gets one text, and Submit arbitration at the top of their list.'),
        ('Planned back from the sale', 'Every car must be done by 6 PM the day before its sale, usually Thursday. A holiday week can move the sale. A car that slips is flagged off track.'),
        ('A person picks the vendor', 'Jimmy ranks vendors by speed, workload and on-time record. One tap assigns it.'),
        ('Drivers move the cars', 'Tap Picked up and Delivered at the car. Jimmy checks the phone is really there.'),
        ('New: find any car, tap where it is', 'Search in plain words, like blue Mazda, from the top of your list. Car not where Jimmy says? Tap where it is now. Anyone on the team can, for any car.'),
        ('Estimate and before photos first', "The vendor sends the total, the estimate and a few before photos. No work until it's approved. No before photos, no approval."),
        ('The buyer approves', "The car's buyer approves up to $1,000. Estimates come in rounds at 10, 1 and end of day. Reply 41Y, or tap Approve on your list."),
        ('Over $1,000? Two quotes', 'Jimmy gets a second quote, and Ben picks A or B. Extra work on a job needs a new approval first.'),
        ('Vendors say where each job stands', 'Car here, Working on it, Waiting on parts, or Waiting on Glenside, by tap or text. Waiting on Glenside texts the manager now, again at 2 working hours, then the owner at 4.'),
        ("Every car card says if it's on track", 'A green check is on track, an amber ! at risk (its step is due), a red ! off track. Tags show days in step and days in stock.'),
        ('New on the TV board', "How many cars on the next sale still need a CR, and how many aren't at the auction yet."),
        ('Completed photos close the job', 'Done plus completed photos. With the approved estimate and before photos in, the step is Ready to Pay: NET15.'),
        ('The final inspection', 'When every recon step is done, the car waits for its final check, on the list of whoever has Check In / Final Check at its location.'),
        ('New: see every known issue first', "The form starts with a list of everything we knew about the car: the CR, the light, the check-in and arbitration. Look for each one. There's nothing to tap here."),
        ('New: film it, and go to the next car', "Tap Record or pick walkaround video. When it says Kept on this phone, save the check and go to the next car. Keep Jimmy open with the screen on until the bar says it's sent. Camera at 720p."),
        ('The eight areas, then one question', "Same eight areas as the check-in. Then: are any of the known issues still on the car? Tick the ones still there. They're announced at the sale. A Fail adds a redo step, and saves without the video."),
        ('Ready for the Manheim run', "The video's link goes on the car page, in Kintone and on the auction list."),
        ('Buyers watch it at the sale', 'One public link per car: jimmy.glensideauto.com/v/ and the stock number. No sign-in, any phone or computer. Named Glenside Auto Sales - VIN - Year - Make - Model.'),
        ('The run list, the day before', "A text with the preview at noon, the final list at 5 PM. Download walkaround video links (CSV) exports every video link for the sale. Every car's last stop is Manheim Auto Auction."),
        ('New: Not at the auction yet', "The link is on your own list, with the count. Every car due at the sale that isn't there, where it is, and what's holding it up. Already there? Tap It's there."),
    ],
    'billing': [
        ('Sign in with an email code', 'Billing signs in to the dashboard with a code sent to your email. You see every car: the recon board, car pages, Invoices and Costs.'),
        ('Costs from Friday on go in Jimmy', "Open Office > Costs. Costs through Thursday 12/17 stay in Kintone. From Friday 12/18, enter them here, never in Kintone's Vehicle Costing boxes."),
        ('One row per receipt', 'The car (stock number, always the last 6 of the VIN: start typing and Jimmy suggests it), type, how it was paid, who was paid, the amount, the date, what it was for, and the receipt.'),
        ('Credit card? Attach the receipt', "A credit card line without its receipt isn't saved. Attach a photo or the PDF. Small costs need no approval."),
        ('One receipt, several cars', 'One row per car. Attach the receipt on the first row, and tick Same receipt as the row above on the rest.'),
        ('Filed in the right Kintone box', "Credit card buys count in the Credit Card box. Everything else counts in its type's box: Transport, Parts, Service, Body, PDR, Detail or Other."),
        ('Stock number not found? It waits', "A cost for a stock number Kintone doesn't have yet is still saved, on the No match yet list. Jimmy checks again every hour and files it when the car shows up. A typo? File it. Not our car? Not ours."),
        ('Every car shows its costs', "Tap the stock number to open the car. Its Costs card totals each box. Vendor work with an approved estimate is shown above it: don't enter it again."),
        ('Or add it on the car page', 'Open Add a cost, fill it in, attach the receipt, and tap Add the cost.'),
        ('Jimmy catches doubles', "Same car, amount, date and store as another line? It's saved, but marked Possible duplicate until one is voided."),
        ('Void it, never delete it', 'Open Void, say why, and tap Void it. The line stays listed, crossed out, with who and why.'),
        ('Text or email a receipt', "Text a photo of the receipt to Jimmy with the stock number, or email it to jimmy@glensideauto.com. Jimmy always asks who it's from."),
        ('Forwarded receipts wait for you', 'They show on the Costs page, read and matched to the car. Pick the type and how it was paid, then tap Add as a cost.'),
        ('Vendor invoices file themselves', "Final invoices that vendors send are read and filed to each car. A stock number that doesn't match goes to whoever sent it. Statements are kept, never counted."),
        ('No stock number or VIN? It comes to you', "A bill with a car that has no stock number or VIN goes on every Billing person's list, and at the top of Costs. Open it, type the stock number, or leave the line off if it isn't ours. The first of you to sort it clears it for all."),
        ('Only unpaid invoices go to Bill.com', "Jimmy reads whether an invoice is paid. Not paid: emailed to Bill.com for payment, once. Already paid, like a PAID stamp, a zero balance or a card payment: not sent, and added as a cost on the car."),
        ("Paid or not? You decide", "When Jimmy can't tell, you get a Paid or not? item: tap Not paid to send it to Bill.com, or Already paid. You can change it any time on the invoice's page."),
        ('Match the card statement', "At the bottom of Costs: the month's credit card total, and a CSV of the credit card lines to check against the card statement."),
        ('The full history of every car', "Billing sees every car's full history: every estimate, approval, invoice, cost and text. Search it, and add notes or ask a teammate."),
        ('What Billing can change', 'Billing adds costs and notes. Everything else, like steps, estimates, vendors and settings, is view only. Need a change? Ask a manager.'),
        ('On your phone, too', 'Your own to-do page has a Costs link at the bottom, for adding a receipt on the go.'),
    ],
    'costs': [
        ('The Kintone boxes came over', 'An owner pressed Bring over Kintone costs. Every car in stock or pending got its Vehicle Costing boxes from Kintone, as they stood at the cutoff, Thu 12/17.'),
        ('One line per Kintone box', "Each box with money in it is one line on the car, dated 12/17, in the same box, marked Kintone ... box, before Jimmy. The box totals now show the car's whole cost."),
        ('Paid to the vendor Kintone named', "Paid to is the vendor from the box's vendor field in Kintone, or Kintone (before Jimmy) when there was none. No receipt: it's a total, and the paper stays where it was filed."),
        ('Already counted: leave them be', "They're on the Costs page too. Don't enter them again, and don't void them. The month's credit card total and CSV leave out the Kintone Credit Card box totals."),
        ('New costs: same as always', "Everything from Fri 12/18 on goes in Jimmy, one row per receipt, with the date on the receipt. Never type a cost in Kintone's Vehicle Costing boxes again."),
        ('Old and new add up on the car', 'The new receipt sits with the Kintone lines, and the box totals add them together. Credit card buys count in the Credit Card box, as always.'),
        ('A late bill from before 12/18?', "Work done before the cutoff that was never typed in Kintone: enter it in Jimmy, with the real date from the bill. Don't go back to Kintone for it."),
        ("First, check Kintone's line on the car", "If Kintone's amount for that box already included the bill, don't enter it. Jimmy can't spot this double: the Kintone line is a total. Not sure? Ask before you enter it."),
        ('Saved with its real date', "It shows its real date and counts in its box, along with Kintone's amount."),
        ('A Kintone amount is wrong? Tell an owner', "Don't void a Kintone line or add a correction. An owner fixes the box in Kintone and presses Import again."),
        ('The old line stays, crossed out', 'Import voids the old amount and adds the new one. Nothing is deleted: the old line stays listed, crossed out, with who changed it and why.'),
    ],
    'maildesk': [
        ('One place for car emails', 'The auction, transporters, banks, other dealers, and anything your team forwards to jimmy@glensideauto.com. Invoices still go to Office > Invoices.'),
        ('Jimmy reads it and finds the cars', "A one-line summary, who it's really from, which of our cars it's about, and whether it's urgent. Urgent ones also text whoever runs the Inbox."),
        ('Not right? Fix it', "Untick a wrong car, add the right one by stock number or VIN, or tell Jimmy what to do instead. A car Jimmy couldn't match is listed, so nothing is missed."),
        ('Tick a suggestion, press Do it', 'Jimmy suggests the next step, like asking the drivers to take the cars to Manheim today. Tick it and press Do it.'),
        ('Or tell Jimmy in your own words', 'Type what you want: alert the drivers, move it up our to-do list, send it to someone to approve.'),
        ('Check the plan, then Do it', 'Jimmy shows exactly what it will do. Nothing happens until you press Do it. Each car also gets a note with the email.'),
        ('Straight to the top of their list', 'Each person asked gets it at the top of their list, with one text. They answer or tap Done, and the answer comes back.'),
        ('Send it to someone', "Need an approval, a decision or someone's opinion? Pick the person, say what you need, and press Send. Or type @name in a comment to tag them."),
        ('It stays on their list until they answer', 'It goes to the top of their list, with a text, and stays there until they answer.'),
        ("It stays open until it's resolved", "Every answer and comment stays on the email. It doesn't go away until someone presses Resolved."),
        ('Jimmy learns from your team', "Jimmy remembers how your team handled each sender's emails, and suggests the same next time."),
        ('Then it handles them on its own', "An owner or manager can press Let Jimmy handle these on its own. Jimmy then does it by itself when it's sure, and anything it isn't sure about still comes to a person."),
        ('Less and less work for people', 'The top of the Inbox shows how much Jimmy handled alone in the last 30 days. It should keep growing.'),
        ('Arbitration emails: check what Jimmy did', "Jimmy puts arbitration emails on Sales ARB or Purchase ARB by itself, then waits for a person. Open it, then press Checked: it's right, or Wrong: remove it."),
        ('Not sure? You pick the page', "When Jimmy isn't sure which car or which way it goes, it says why. Check the car and tap Put it on Sales ARB or Put it on Purchase ARB."),
        ('Texts with a screenshot and several asks', 'A teammate texts jimmy a screenshot and two or three asks. Jimmy puts the arbitration on its page for you to check, and each other ask gets its own tick-box.'),
        ("On every car's page", 'Each car shows the emails about it, and a note in Team notes.'),
    ],
    'purchasearb': [
        ('The numbers at the top', 'Cars open, dollars still requested, dollars received, win rate, how much of what we asked for came back, and days open. Last 90 days or all time.'),
        ('One person runs it', 'Tick Purchase ARB for them on Settings > People. They can sign in to this page only. With nobody ticked, new cars go to whoever bought them.'),
        ('Flagged at check-in, it lands here', 'The inspector ticks Arbitrate this car, says why and adds photos. It shows as To submit, and the Purchase ARB person gets a text and a to-do at the top of their list.'),
        ('Submit it, then type the date and amount', 'File the claim with the auction. Then type the date submitted and the amount requested, add a note, and press Save.'),
        ('It moves to Submitted', 'The date moves it along. Every note is kept with who wrote it. Nothing back in 7 days? A Follow up arbitration to-do comes up.'),
        ('Money back? Type it in', 'Type the amount and date received and it moves to Received. Denied or Withdrawn close it by hand.'),
        ('Kintone says ARB requested', "Cars with Purchase ARB Requested in Kintone that aren't on the list yet. Press Add to the list or Add all, or Ignore one that doesn't need it. Nobody gets a text."),
        ('Bring in a Kintone ARB report', 'Upload the Purchase ARB view from Kintone as a CSV. Each car comes in with its dates, notes and adjustment. Upload it again any time: nothing comes in twice.'),
        ("The auction's emails update it too", 'Emails about our claims, sent or forwarded to jimmy@, update the car: money agreed goes in as Received, a denial as Denied, with a note from the email.'),
        ('Which auctions and buyers it comes from', 'Open By auction and by buyer to see where arbitrations come from, how much came back, and how often we win.'),
        ("On the car's page too", 'The team sees the Arbitration card on the car, with its photos and notes. Vendors never see it.'),
    ],
    'salesarb': [
        ('What sale arbitrations cost us', 'Claims and cost over the last 12 months, cost per claim, cars back in stock and what they cost to hold each day, and pending claims.'),
        ('One person works the claims', 'Tick Sale ARB for them on Settings > People. They can sign in to this page only. A pending claim sits on their list until it has an outcome. No texts.'),
        ("Bring in Kintone's export", 'Upload an Inventory export from Kintone (CSV) with the Arbitration columns. Cars that sold since stay on the page. Upload again to update: anything typed in Jimmy is never overwritten.'),
        ('By month, why, where we bought it, outcome', 'See which months, which reasons, which auctions we bought from, and which outcomes cost us the most.'),
        ('Costliest cars first', 'Each car shows its total and every claim: undone sale charges, repairs after it came back, a lower resale price, and holding cost at $27 a day.'),
        ("Fill in what Kintone doesn't know", "Bought back on, repairs after, resold on and resale price. Leave Repairs blank and Jimmy adds the car's cost lines from the return to the resale."),
        ('A new claim? Log it', 'Stock number or VIN, the sale, the buyer, the claim number and why. It goes on the list as Pending.'),
        ("The auction's emails add claims by themselves", 'Arbitration emails sent or forwarded to jimmy@ go on Sales ARB as Pending, with the reason and a note from the email, tagged Not checked yet until someone checks it off in the Inbox.'),
        ('And update them', 'An adjustment to keep it sold, an unwound sale or a denial updates the open claim. Amounts only when the email gives one. Not sure? It waits in the Inbox.'),
        ('Pending claims sit on top', "Open and ready to work, with who it's assigned to."),
        ('Pick the outcome', 'Buyer withdrew (car back), price adjustment (sale stands), denied, or the buyer dropped the claim. Type the adjustment or charges, add a note, and Save.'),
        ("On the car's page too", 'The Sales ARB card shows every claim on the car and what it cost. Team only, never vendors.'),
    ],
    'carmoney': [
        ("On every car's page", 'Purchase price, Cash or Floorplan, date we paid, date floored, principal, and Int & Fees. Only Owners and Billing see this card.'),
        ('Each number says where it came from', 'Typed in Jimmy wins, then the newest NextGear report, then Kintone. Cash or Floorplan is worked out when nobody typed it, and says so.'),
        ('A cash car', 'Paid and never floored: Jimmy calls it Cash, and the floor plan lines just say cash car.'),
        ('Missing or wrong? Fix or fill in', 'Open Fix or fill in, type the right value, and Save. Leave a box blank to use Kintone or NextGear.'),
        ('Saved, with who typed it', 'The card shows it was typed in Jimmy, by whom and when. Nothing is written back to Kintone.'),
        ("Add the buyer's order and the title", "Pick a photo or PDF under Buyer's order or Title and press Upload. More than one is fine, like the title's front and back."),
        ('The paperwork stays with the car', 'Tap one to open it full size.'),
        ('Wrong file? Remove it with a reason', "Removing a file needs a reason, and it stays in the car's history."),
    ],
    'dealjacket': [
        ("Start from Kintone's Owed list", "Owners and Billing open Office > Deal Jacket Closing. Upload Kintone's sold-cars list (CSV) once. Cars at $0 come in closed. Upload it again any time: nothing comes in twice."),
        ("What we're owed, at a glance", 'Owed to us, cars waiting, cars sold over 7 days ago, and NextGear unapplied funds, shown on their own and not counted in owed.'),
        ('Every sold car that still owes', "Sold for, the auction's fees, received, owed, unapplied funds, title turned in, and whether the buyer paid Manheim or the car is still on NextGear."),
        ('Upload the Manheim payment receipts', "Drop in Manheim's Seller Payment Remittance report, NextGear statements, PDFs or photos. Several at once is fine."),
        ('Jimmy takes each payment off', "Jimmy finds each car's payment and takes it off what's owed. The same file twice is refused, and the same payment on two papers is counted once."),
        ('Unapplied funds are not owed', "NextGear's leftover after a payoff shows beside the car and in the total, but never keeps a car on the list."),
        ("A payment Jimmy couldn't match", 'It waits under Needs a car. Type the stock number or VIN and press Match, or press Not ours.'),
        ('Open a car to see its payments', "What it sold for, the fees, what we should be paid, what came in and what's still owed, with every payment and its paper."),
        ('Record a payment by hand', "A check or ETF that isn't on a paper: type the amount, how, the date and the number, and Save. Or press Paid in full. A wrong payment can be voided."),
        ('At $0 the deal jacket closes', 'The car drops off the Owed list and moves to Closed, with the date. Undone sales have their own tab.'),
        ("On the car's page too", "Owners and Billing see what the car's sale still owes, right on its page."),
    ],
    'mylist': [
        ('One link, every morning', "Jimmy texts you one link each morning. It's yours: no sign-in. Bookmark it or add it to your home screen."),
        ('Do this next', 'The top card says what matters most right now, and what comes after it.'),
        ('In order, top first', "Jimmy sorts your list by what it costs us if it waits. A teammate's @ask always comes first."),
        ('Answer or tap Done', 'Type your answer and tap Send answer, or tap Done. It goes back to whoever asked, and onto the car.'),
        ("One tap when it's done", 'Each item has its button, like Picked up and Delivered. Tap it and the item drops off your list.'),
        ('Ask someone on the team', 'Pick who you need, say what you need, add a stock number and a due date, and tap Send.'),
        ('Need help?', 'Ask how to do something in your own words, or tap a common question.'),
        ('Everything else, at the bottom', 'Fix car locations, the auction list, the training videos and What Jimmy does.'),
    ],
    'carpage': [
        ('Status, then the notes', "Open a car from your list, the board or Find a car. In stock, Pending, Sold or Voided is at the top, with the team's notes below. Owners and managers change it, and Kintone changes too."),
        ('Team notes and @asks', 'Write a note for the team. Type @name to ask someone: it goes to the top of their list, with the due date, until they answer.'),
        ('The car at a glance', "Details says if it's on track, its Target Run Date, stock, VIN, and where we bought it."),
        ('Where the days went', "How many days it's been in stock, and where the days went. Tap Day by day for each one."),
        ('Where it is', 'Its location right now. Not right? Tap where it really is. Saved with your name.'),
        ('Recon steps', 'Every step with its vendor or department, status and dates. Managers move dates or change the vendor here. The last stop is always Manheim Auto Auction.'),
        ("The car's whole history", 'Every text, estimate, approval, move, cost and note, newest first. Search it by word.'),
        ('On the dashboard', 'Owners, managers and billing see the same page on the dashboard, with Edit this car for managers.'),
        ('Costs', 'Every cost on the car by Kintone box, with its receipt. Billing adds costs here or on the Costs page.'),
        ('Find any car', 'Type a stock number, the last 6 of the VIN, or words like white Camry, and tap the car.'),
    ],
    'pendingsold': [
        ('Set it on the car page', "Open the car. Status is at the top: In stock, Pending, Sold or Voided. Pending means it's sold and waiting on payment."),
        ('Marking it Sold', 'Tap Sold. Enter the sold date and the sold amount, pick Auction, Retail or Other, and tap Mark it sold.'),
        ('No date or amount yet?', "Nobody can mark a car Sold without both. Put it as Pending until you get them: tap Mark it Pending instead."),
        ('Kintone changes too', "Jimmy changes the Status in Kintone. A sold car leaves the board, the run list and vendors' lists. Don't type Sold as a location."),
        ('Office, then Pending & sold', 'Every pending car, and every sold car still waiting on money or a title.'),
        ('What each car is waiting on', "Tags show it: Waiting on payment, Owed, No proof it's paid, No title. Money comes from Deal Jacket Closing and titles from Titles."),
        ('Once a week, on your list', 'The cars due show as one item on your Jimmy list. Each car comes back 7 days after its last follow-up.'),
        ('Save what you found out', "Tick one car or several, type what you found out, and tap Save follow-up. It goes in each car's notes too."),
        ('When a car comes off', "A sold car comes off by itself when it's owed $0 and the title is in. Finished another way? Say why and take it off."),
        ('The sale fell through?', 'Owners and managers can put it back in stock from here. Kintone changes back too.'),
        ('Our purchase was undone?', "Tap Voided, say what happened, and tap Mark it voided. It leaves every list and never counts as sold. Its page stays. Don't delete it in Kintone."),
    ],
    'board': [
        ('The numbers at the top', 'Cars in recon, on track, off track, with no run date, and waiting for check-in or the final check. Find a car by stock, VIN or words.'),
        ('Pick a location', 'All locations, or just one lot.'),
        ('Cars by step', 'One column per step: how many cars, how many need attention, the open work in dollars, and a bar of on track, at risk and off track.'),
        ('Each car card', 'Stock number, car, vendor or person, status, days in this step and in stock, and the run date. A check mark means on track. Tap it to open the car.'),
        ("Pulled from this week's run", "A car taken off this week's sale shows in red: the reason, who pulled it, its new run date, and whether Manheim was told. Cars Jimmy flags as may need pulling show in amber until Rob decides."),
        ('Below the columns', "Cars waiting for an inspection, team asks that are overdue, who's covering for whom, and cars by run date."),
        ('On your phone', 'Managers open the board from their own list. Swipe left for the next step.'),
    ],
    'titles': [
        ('Office, then Titles', 'Work these is what needs you today. Every car, under it, puts each car in one bucket: running, in stock or sold, with or without a title. Tap a tile to see its cars.'),
        ('Start with the red one', 'CRITICAL is sold cars with no title 16 or more days after the sale. The buyer can arbitrate, and we lose the sale. Oldest sale first.'),
        ('See the next ones coming', 'Sold without title counts down each car: days since the sale, and how many days until it turns critical.'),
        ('No title after 7 days', 'A car with no title goes on this list by itself 7 days after we buy it. Call the seller, add a note, and set a Title Follow Up date. The car comes back that day.'),
        ('Tap where the title is', 'Where it is shows the next stop. Tap Got it when the title comes in, then Sent to NextGear or At the auction. Each tap saves the date.'),
        ('Before each sale', 'Two working days before a sale, this list has every running car whose title is not at the auction. Tap At the auction as you turn each one in.'),
        ('Change it right in the list', 'Tap any box to change it. Pick YES when the title is here. It saves by itself, and the car moves to its new bucket.'),
        ('Add a note', "Tap the notes box. Today's date is already there, so just type. Older notes stay underneath. Tap Save."),
        ('Title Follow Up', 'Set a Title Follow Up date and the car shows under Follow ups due that day. After you follow up, set the next date.'),
        ('Sort by any column', "Tap a column's name to sort by it: days, source, purchase type, buyer. Tap it again to turn the order around."),
        ('On your Jimmy list too', 'Critical cars, titles for the next sale, cars to chase and follow ups that are due each show as one item on your own Jimmy list. Nobody gets an extra text.'),
        ('The money', 'Net Sold For, ETF or Check, Floorplan Payoff and Unapplied Funds are here too. Owed adds itself up, or comes from Deal Jacket Closing.'),
        ('Saved in Jimmy, not Kintone', "What you type stays in Jimmy. If Kintone changes the same box later, Jimmy shows you Kintone's value. Tap Use it to take it."),
    ],
    'pulled': [
        ("Pulled from this week's run", "On the recon board, a red tile counts the cars pulled from this sale's run, with the reasons. An amber tile counts the cars Jimmy flagged as may need pulling."),
        ('Each pulled car, and why', 'The card lists each car: the reason, who pulled it and when, where it is now, its new run date, and whether Manheim was told.'),
        ('Tell Manheim, then tap', "Red means Manheim still has it on the run. Call them, then tap Manheim told. Wasn't on their run? Tap that instead."),
        ('Jimmy flags, Rob decides', 'Jimmy never pulls a car itself. A failed final check at the auction or after the cutoff, a run date moved off this sale, or a car not ready at the 6 PM cutoff shows as May need pulling. Rob gets one text and taps Pull it or Keep it on the run.'),
        ("The reason is on the car's tile", "In Cars by step, a pulled car's tile says which run it came off and why. A flagged car's tile says May need pulling, in amber."),
        ('Pull a car by hand', 'Type the stock number or last 6 of the VIN, pick why, say what happened, and pick the new run date. Tap Pull it.'),
        ('On the auction list too', "The car's row says PULLED and why, and Jimmy won't set up its drive to Manheim."),
        ('Every week, in Reports', 'The board starts over the day after each sale. Reports, then Pulled from run keeps every week: why cars get pulled, and each car.'),
        ('On your phone', 'Managers see the same card on the board from their own Jimmy list.'),
    ],
    'fixloc': [
        ('From your own Jimmy list', 'Tap Fix car locations near the bottom of your list. Everyone on the team can move cars. No sign-in.'),
        ('Check these first', "Cars nobody in Jimmy has confirmed yet: blank, Unknown, or only Kintone's old Vehicle Location."),
        ('Tap where it really is', "Each car shows where Jimmy has it now. Tap the lot it's on, or Manheim Auto Auction. Our Manheim lot and the auction are different buttons."),
        ('Saved with your name', 'The car moves and drops off Check these first. Every move is logged with your name and the time.'),
        ('Move several at once', 'Tick the cars, then tap one place in the bar at the bottom. Handy when a whole row is on the Manheim lot.'),
        ('Somewhere else?', 'At a vendor or another place: open Somewhere else, pick or type it, and tap Save.'),
        ('Find a car fast', "Type a stock number, the last 6 of the VIN, a make or a color. All cars in stock shows every car, to fix one that's wrong."),
        ("From any car's page too", 'Open a car from your list. Under Where it is, tap where it really is.'),
        ('Or text Jimmy', "Text the stock number and where the car is, like \"Move 254904 to Keystone Collision\". Our lots, the auction, vendors and Jimmy's list of places work."),
        ('Managers: Cars > Fix locations', 'Owners and managers have the same page on the dashboard.'),
    ],
    'auction': [
        ('Office, then Auction list', 'The sale day and the cutoff are at the top. Download the walkaround video links for the auction listing.'),
        ('One row per car, in run order', 'The Run # from Kintone, stock, vin, the car, and where it is now.'),
        ('Ready, and on the move', 'Ready means recon is done. Move to auction shows the driver and the pickup.'),
        ("Not ready? See what's left", 'Still to do lists the steps left and where the car is. These are the cars to chase.'),
        ('Change the order: drag a car', 'Owners and managers: hold the three lines next to the run number and drag. The red line shows where the car will land.'),
        ('Or type its new number', 'Type the new Run # and press Enter. If cars have no number yet, tap Number the cars without one.'),
        ('It changes in Kintone too', 'The other cars shift to make room, and the new numbers save in Kintone. Tap Undo to put them back.'),
        ('Change date: move a car to another sale', "Tap Change date on the car's row. Pick the new auction date, say why it's moving, and tap Move it."),
        ('Its steps get new due dates', "The car is on the new date's list with your note. Unfinished steps are planned again, and the old run number is cleared."),
        ("After the sale: cars that didn't sell", "From noon on sale day, this line shows how many cars still say In stock. Tap it to move the ones that didn't sell."),
        ('Check the list first', "Untick any car that sold, and mark it Sold or Pending on its car page. Untick any car that shouldn't run again yet."),
        ('Pick the sale and tap Move', 'The next sale is already picked. The button says how many cars will move.'),
        ('See what moved, or undo it', 'Every car that moved is listed, and so are any that may not be done in time. Undo puts them back.'),
        ('Print it', 'Print gives a paper copy, with a column for drivers and notes.'),
        ('The team opens it from their list', 'Tap Run list at the top of your own Jimmy list. No sign-in.'),
        ('Same list on the phone', 'Drivers tap Picked up and Delivered on their own list, at the car, like every other move.'),
    ],
    'inventory': [
        ('Cars, then Inventory', "Every car in stock or pending, one row each. It opens with the car that's been here longest at the top."),
        ('Sort by any column', "Click a column's name to sort by it. Click it again to flip the order."),
        ('Hide pending', 'Tick Hide pending to see only the cars still in stock.'),
        ('Add any field', 'Open Choose fields. Type to find a field, tick it, then tap Show these fields.'),
        ('Save it as a view', 'Give it a name and tap Save as a new view. It keeps the fields, the sort and Hide pending.'),
        ('Open a view any time', 'Saved views are at the top, for everyone who signs in. Only the person who made one, or an owner, can change it.'),
        ('Prices are for Owners and Billing', 'Everyone else sees the same views without the money fields.'),
        ('Click a car to open it', 'Click anywhere on its row. Back brings you to the same list.'),
        ('On your phone', 'Each car is a card. Pick what to sort by at the top, and tap a car to open it.'),
    ],
    'registerlist': [
        ('Office, then Register run list', "The cars running the next sale. The top says how many, and the day it's due at the auction."),
        ('The columns the auction needs', 'Run #, run date, year, make, model, VIN, color, miles, CR date and CR. No prices.'),
        ('Fix it on the auction list', 'Same cars, same order. Change a Run # or a sale date on the auction list, and it changes here.'),
        ('Pulled cars are left off', "They're named here with the reason, so you know why they aren't on the file."),
        ('Download, then email it', 'Tap Download the Excel file, and email it to the auction. Jimmy does not send it.'),
    ],
    'tofinish': [
        ('Cars, then Cars to update', 'The big number is how many cars in stock still need something. Get it to zero.'),
        ('Work on one thing at a time', 'Tap Location to check, Run date, Check-in or Final check to see just those cars.'),
        ('Is the car really there?', "Tap Yes, it's at, or tap No, it is somewhere else and say where."),
        ('Set the run date', 'Pick the sale and tap Set. Managers, owners, inspectors and Parts can, when the car has no good date.'),
        ('Several cars at once', 'Tick the cars, then confirm them, move them, or give them one run date with the bar at the bottom.'),
        ('Check-in and Final check', 'The button opens the form. Car not ready? A Fail on the final check adds the work it needs.'),
        ('On your phone', 'The link is at the bottom of your own Jimmy list, with the count. No sign-in.'),
    ],
    'notthere': [
        ('Office, then Not at auction yet', "The big number is how many cars due for the next sale aren't at Manheim Auto Auction."),
        ("Why they aren't there", 'Ready, needs a ride. On the way. Still being worked on. Tap one to jump to those cars.'),
        ('Ready, needs a ride', 'Recon is done. The list is in order of where the cars are, so one trip can get several.'),
        ('Still being worked on', "What's left on each car, where it is, and when it's due."),
        ('Already there? Say so', "Tap It's there, or tick several cars and use the red button. It's saved with your name."),
        ('On your phone too', 'The link is at the bottom of your own Jimmy list, with the count. No sign-in.'),
    ],
    'people': [
        ('Settings, then People', "Roles and permissions shows what each role can and can't do. Owners see this part."),
        ('A role can be for one location', 'Each role has its own line. Most roles can be for all locations, or just one.'),
        ('Find people by role or location', 'Tap a role or a location to see just those people.'),
        ('One card per person', 'Their roles, and what Jimmy watches for them and puts on their list.'),
        ('Edit phone, email and roles', 'Owners change a phone, an email or roles. Tick a role for all locations or just one.'),
        ('Text consent and Ask Jimmy', 'Send the text consent link and the welcome email from the card. Prompt Permission turns Ask Jimmy on or off.'),
        ('Add a person', 'Name, mobile, email, and their roles, then tap Add.'),
        ('Locations and in-house work', 'Owners keep the list of locations, and who does each kind of in-house work.'),
    ],
    'costspage': [
        ('Costs from Friday on go in Jimmy', "Open Office > Costs. Costs through Thursday 12/17 stay in Kintone. From Friday 12/18, enter them here, never in Kintone's Vehicle Costing boxes."),
        ('One row per receipt', 'The car (stock number, always the last 6 of the VIN: start typing and Jimmy suggests it), type, how it was paid, who was paid, the amount, the date, what it was for, and the receipt.'),
        ('Credit card? Attach the receipt', "A credit card line without its receipt isn't saved. Attach a photo or the PDF. Small costs need no approval."),
        ('One receipt, several cars', 'One row per car. Attach the receipt on the first row, and tick Same receipt as the row above on the rest.'),
        ('Filed in the right Kintone box', "Credit card buys count in the Credit Card box. Everything else counts in its type's box: Transport, Parts, Service, Body, PDR, Detail or Other."),
        ('Stock number not found? It waits', "A cost for a stock number Kintone doesn't have yet is still saved, on the No match yet list. Jimmy checks again every hour and files it when the car shows up. A typo? File it. Not our car? Not ours."),
        ('Jimmy catches doubles', "Same car, amount, date and store as another line? It's saved, but marked Possible duplicate until one is voided."),
        ('Void it, never delete it', 'Open Void, say why, and tap Void it. The line stays listed, crossed out, with who and why.'),
        ('Text or email a receipt', "Text a photo of the receipt to Jimmy with the stock number, or email it to jimmy@glensideauto.com. Jimmy always asks who it's from."),
        ('Forwarded receipts wait for you', 'They show on the Costs page, read and matched to the car. Pick the type and how it was paid, then tap Add as a cost.'),
        ('Match the card statement', "At the bottom of Costs: the month's credit card total, and a CSV of the credit card lines to check against the card statement."),
    ],
    'invoices': [
        ('Vendor invoices file themselves', "Final invoices that vendors send are read and filed to each car. A stock number that doesn't match goes to whoever sent it. Statements are kept, never counted."),
        ('No stock number or VIN? It comes to you', "A bill with a car that has no stock number or VIN goes on every Billing person's list, and at the top of Costs. Open it, type the stock number, or leave the line off if it isn't ours. The first of you to sort it clears it for all."),
        ('Only unpaid invoices go to Bill.com', 'Jimmy reads whether an invoice is paid. Not paid: emailed to Bill.com for payment, once. Already paid, like a PAID stamp, a zero balance or a card payment: not sent, and added as a cost on the car.'),
        ('Paid or not? You decide', "When Jimmy can't tell, you get a Paid or not? item: tap Not paid to send it to Bill.com, or Already paid. You can change it any time on the invoice's page."),
    ],
    'ownerhome': [
        ('Days from purchase to sale', 'The number that matters most: average days from purchase to sale over 30 days, against the goal of 12.'),
        ('Cars in recon, ready for the sale', 'How many cars are in recon and how many are off track, and how many are ready for the next sale.'),
        ('What waiting costs', 'Holding cost to date at $20 overhead + $7 interest per car per day, cars underwater, and recon spend per car vs the $1,220 baseline.'),
        ('Approvals and second quotes', 'How long estimates wait for an answer, in working hours, and second quotes on repairs over $1,000.'),
        ('The trend, week by week', 'Days from purchase to sale for the cars that left each week. Hover a point for the count.'),
        ('Where the cars are, and the next sale', 'Cars in recon by stage, and every car not yet ready for the next sale, with its stage.'),
        ('The most expensive cars', 'The cars costing the most to hold, estimates waiting on an approval, and repairs over $1,000 with or without a second quote.'),
        ('Approval speed by person', "Each approver's average and longest wait. Jimmy reminds them at 2 hours and hands it to Ben at 4."),
        ('Vendors and the team', "Vendor spend and scores for 30 days, and each person's open items, urgent items and @asks."),
        ('Partner scorecard and goals', 'Last week vs this week, and each goal with its target, warning and alert levels.'),
    ],
    'map': [
        ('Cars, then Map', 'Each pin is a place with cars there now, and how many. An empty place drops off the map.'),
        ('Show all vendors', 'Adds every active vendor, even with no cars there. Press it again to go back to only places with cars.'),
        ('Lots, vendors and auctions', 'Turn lots, vendors or auctions on and off. The colors tell them apart; Phone GPS shows where a car was last checked in from a phone.'),
        ('Tap a pin', 'See every car there: its step, its run date, and a link to the car.'),
        ('Just the cars at risk', 'Off track only shows the cars at risk of missing their sale. Pick a status to see only in stock or pending.'),
        ('No map position?', "Cars Jimmy can't place are listed under the map. Fix them on Fix car locations."),
    ],
    'underwater': [
        ('Office, then Underwater', 'Cost so far = purchase price + recon + $27 a day. Underwater = cost so far is more than the MMR at purchase.'),
        ('Underwater, worst first', 'Days in stock, purchase, recon, holding, cost so far, the MMR, and how far under.'),
        ('Above water, closest first', 'Cushion = how much room is left. Underwater in = days until holding cost eats the cushion, with no more recon.'),
        ("Can't tell yet", 'Jimmy needs both a purchase price and an MMR at purchase. It never guesses either one.'),
        ('Enter MMRs at purchase', 'One car per line: stock number or vin, then the MMR. Pasting from a spreadsheet works. A 0 clears it.'),
    ],
    'crtracker': [
        ('Office, then CR tracker', 'The top line counts the cars ready for the next sale. Each tile is a status: tap it to see those cars.'),
        ('Work these first', 'Cars on the next run without a good CR, and why: no CR yet, an old one, or a Kintone note that says fix it.'),
        ('Got a new CR? Save it', 'Tap Update, type the number and the date, and Save new CR. A CR entered in Kintone shows up by itself.'),
        ("Didn't sell? You decide", "A car that ran and didn't sell shows as Decide on its next run. Tap CR still good, or Redo CR."),
        ('By run, by number, by age', 'Tap a color or a bar to see just those cars, like the CRs under 3.5 or over 30 days old.'),
        ('The full list', 'Filter by status and run, search by stock, VIN, note or location, and download it.'),
        ('On the car page too', "The car's Condition report card says if its CR is ready for the run."),
    ],
    'carreports': [
        ('Office, then Carfax & CRs', "Jimmy checks both folders every hour. Tap Check now if you can't wait. Each tile jumps to its list."),
        ('New cars go on your list', 'With the Carfax & CRs role, cars missing a report are one item on your list. New cars come first, and send one text.'),
        ('Cars missing a report', "It says which one is missing. Save the PDF with the VIN in its name, and the car drops off. Can't get one? Not available."),
        ('What it fills in', "The light, the grade, each damage item, Carfax notes and last service. What's already in Kintone always stays."),
        ('On the check-in form too', 'Whoever checks the car in sees the warnings and the damage list first.'),
        ('Need a look', "A warning light, structural damage, or a count that's off. Open the report, compare, press Checked."),
        ('No car yet', 'Jimmy tries again every hour. Or type the stock number. Not our car? Tap Not ours.'),
    ],
    'crdrops': [
        ('Office, then CR drops', 'Open drops, money at stake, and money won back. Each 0.1 lower is about $250.'),
        ('Each drop, biggest first', "Incoming CR, sale CR, how far it dropped and what it costs, and who's fighting it."),
        ('Fight it, and keep notes', 'Set Disputed and the date, add a note, and save. Type the CR after the dispute: it closes as Raised or Lost.'),
        ('Type a sale CR', 'Stock number or vin and the sale CR. Lower than the incoming CR? It goes on the list.'),
        ('On the car page too', "The car's Condition report card shows both CRs, the drop and the fight."),
    ],
    'statements': [
        ('Office, then Auction & NextGear', 'Jimmy shows the latest Manheim sale date it has. Export Sales from that date on: overlap is fine.'),
        ('Upload both files', 'Manheim: the Sales export (CSV). NextGear: the Exportable Inventory (Excel). Several at once is fine.'),
        ('Never counted twice', 'Each file is listed with what Jimmy found. The same file twice is refused, and a sale already in Jimmy is updated, never added twice.'),
        ('Filed on each car', "Owners see each car's NextGear numbers and its Manheim sale on the car page."),
        ('The whole report on the car', 'At the bottom of the car page, tap Manheim sales report. Every sale has its own line, an undone sale too, then every field on the report.'),
    ],
    'auctionresults': [
        ('An email after every sale', 'Every owner gets it: each car that sold, with its Floor, sold price, Estimated Profit and PAAR. The same table is attached in Excel.'),
        ('It waits for every car', 'It goes out once every car on the run has a result, from noon on sale day. Cars still missing one are an item on the list of the owner who follows up.'),
        ('Reports, then Auction results', "The cars with no result are at the top, with what's missing. Sold or pending? Set the Status on the car's page or in Kintone."),
        ("Didn't sell? Tap No-sale", "One car at a time, or all the rest at once. That mark stays in Jimmy and doesn't change Kintone. There's an Undo."),
        ('The sale at a glance', 'How many sold, total Estimated Profit, total PAAR and average days. If cars are still missing, the email goes at 10 AM the next day anyway and names them.'),
        ('One row per car that sold', 'In Run # order: days, purchase, Total Recon, Estimates and Floor. The averages are on top. Scroll right for the rest.'),
        ('Estimated Profit and PAAR', 'Estimated Profit = Sold Price less Floor. PAAR comes straight from Kintone. The totals are on top, and a loss is in red.'),
        ("When the costs don't match", "If Jimmy's Floor isn't the same as Kintone's, the car is named with both numbers. Usually a bill was entered in Jimmy only. Check it wasn't entered in both places."),
        ('Get a copy any time', 'Download the Excel file, or email it to yourself. Sale before opens an older sale.'),
        ('Who gets it', "It shows profit, so it's for owners. Change who gets it, or turn it off, in Settings, under Auction sheet & Ask Jimmy."),
    ],
    'costreview': [
        ("It's on your list the day before", 'Billing gets a Cost review item on their Jimmy list the day before each sale. It clears when every car is reviewed.'),
        ('Office, then Cost review', 'Every car running the next sale, the same cars as the auction list. The top shows how many are reviewed and the totals.'),
        ('One row per car', 'Purchase price, then costs by type: Transport, Parts, Service, Body, PDR, Detail, Other and Card. Then estimates, the Floor and the title status.'),
        ("See what's behind a number", 'Tap cost lines under a car to see each cost and who was paid.'),
        ('No purchase price, no Floor', 'A car with no purchase price is marked No price. Type the price right there and Save.'),
        ("Add an estimate for what isn't billed yet", "Type the amount, pick the type, say what it's for, then Add estimate. A number typed in Kintone's Estimates counts too."),
        ('The Floor adds itself up', 'Floor = purchase price, less any ARB credit, plus costs, plus estimates.'),
        ('Mark reviewed', 'When a car looks right, tap Mark reviewed. The row turns green, with your name and the time.'),
        ('When the real bill comes in', "Jimmy asks if a new cost is the bill for your estimate. Tap Yes, drop the estimate, so it isn't counted twice. Then review the car again."),
        ('Go straight to what needs a look', 'The buttons show only some cars: still to review, no purchase price, no estimate, or title not in.'),
        ('Your Floors go on the auction sheet', 'The auction sheet uses these numbers. Jimmy emails it at 8 PM the night before the sale, so finish before then.'),
    ],
    'manheim': [
        ('Office, then Manheim payments', 'Paid to us, what we paid Manheim, and what NextGear paid Manheim for cars we bought.'),
        ('Every line, by day', "Newest day first, with that day's totals. A charge with no car on it is here too."),
        ('Search for anything', 'VIN, stock number, car, payment or invoice number, amount, or a date like 12/21. Or pick dates.'),
        ('Day totals', 'One row per day. Tap a date to see its lines.'),
        ('Export CSV or Print', "You get what's on the screen, after your search."),
        ('It fills itself in', "Manheim's nightly email adds new days. Upload older Payment History files here, in any order. Nothing counts twice."),
    ],
    'accrual': [
        ('Reports, then Accrual inventory', "Every car in stock or pending today, with what we paid, the recon, and both together: inventory at cost."),
        ('Cars with no price are named', 'The total leaves them out. Open the car, fill in the purchase price, and it counts.'),
        ('The same columns as before', 'Days, dates, the car, cash or floored, purchase price and total recon. The new last column says in stock or pending.'),
        ('11 PM on the last day', 'Jimmy emails the CSV by himself. Need it sooner? Download the CSV, or email it to yourself.'),
        ('Past months stay here', "Pick a month end to see that night's list. It doesn't change when cars sell."),
    ],
    'auctionsheet': [
        ('Reports, then Auction sheet', 'The same cars as the auction list: every car whose Target Run Date is this sale. Jimmy emails it, with the PDF, at 8 PM the night before the sale.'),
        ('Every car, every number', 'Run #, days in stock, CR, the car, source and buyer, paid, ARB, recon, estimates, principal, Floor and title status.'),
        ('Pulled cars are marked', 'A car pulled from this run stays on the sheet with PULLED in red under Sold Price, and the top line counts them.'),
        ('Download it, or look ahead', 'Download the PDF any time. Next sale shows the sheet for the sale after.'),
        ('Email it now, or change who gets it', 'Email this sheet to me now sends it right away. Who gets it, and where each column comes from, is in Settings.'),
    ],
    'days': [
        ('Reports, then Where the days go', 'Every day from purchase to sale goes in one bucket: what the car was waiting on. If two overlap, the one holding it up most wins.'),
        ('The average sold car', 'How many days the average sold car waited on each thing. It fills in as cars bought since Jimmy started sell.'),
        ('Each sold car', 'Every sold car, its days, its split, and where most of its days went.'),
        ('Cars in stock now', "Each car in stock so far, longest first, and what it's waiting on today."),
    ],
    'locations': [
        ('Reports, then Locations', 'Each car belongs to the location that checked it in: Manheim, Wyandotte Road or Salem.'),
        ('Side by side', 'In stock, off track, at risk, days in stock, sold, days to sale, days to check-in, recon per car, and sold on the first run date. A star marks the best.'),
        ('Pick a period', 'Sold counts cars sold or gone in the period you pick: 30, 60, 90 or 180 days.'),
    ],
    'scorecard': [
        ('Reports, then Vendor scorecard', "Pick a period. Spend, cars at vendors now, cars past their target, and what that's costing us."),
        ('Not using Jimmy', "Vendors with work waiting who haven't opened a page, tapped, texted or emailed in 2 working days. See when they last did, what's waiting, and why if Jimmy can't reach them."),
        ('The four things on every job', "Under each of Has the car, Estimate, Done and Invoice: how many jobs the vendor told Jimmy about, out of the ones due in 30 days, and the stock numbers they missed. Our team means one of us put it in."),
        ('Grouped by type', 'Mechanical, Body, Detail and the rest, each with its vendors.'),
        ('Score and cars there now', "Each vendor's score, spend, turnaround and on time. Cars there now show their days and how far past target."),
        ('What to do', 'Jimmy says what to do: call them today, send fewer jobs until they catch up, or wait for more history.'),
        ('Paperwork at a glance', 'Badges show text consent, the vendor agreement and the insurance certificate.'),
    ],
    'ask': [
        ('Reports, then Ask Jimmy', "Type it, or tap the mic and say it, then tap Ask Jimmy. Jimmy only reads: he can't change anything or text anyone."),
        ('The answer', 'A short answer first, then the details, with what it cost.'),
        ('Starter reports', 'Ready-made questions. Tap Ask now, or Schedule it.'),
        ('Get it every week', 'Pick the day and time, and email or text. Jimmy sends it on schedule.'),
        ('AI spend', "Owners see the month's AI spend against the cap, and who has Prompt Permission."),
    ],
    'builder': [
        ('Reports, then Report builder', 'Say what you want, when, and PDF or CSV. Type it or tap the mic, then Build my report.'),
        ('Start from an example', 'Tap an example to put it in the box, and change it if you like.'),
        ('Check it, then save', "Jimmy shows the report's name, what's in it, when it runs and the file type. Fix anything, then save."),
        ('My reports', "Every report you've built, when it runs next, and its files."),
    ],
    'teamasks': [
        ('Team, then Team asks', 'Every open @ask, soonest due first. People answer from their own list or the car page.'),
        ("Who's waiting on whom", "Who it's waiting on, who asked, and the car it's about."),
        ("The ask and when it's due", 'Overdue asks show in red, with how many days over.'),
        ('Asking is one tap away', 'Anyone asks from their own list: pick who, say what, add the stock number and a due date. It goes to the top of their list.'),
    ],
    'covering': [
        ('Team, then Covering', "Out now shows who's out today and who's covering for them."),
        ('Who is out, and who covers', "Pick the person who's out, and the person who covers."),
        ('For a while, or for good', 'Out for a while: sick day or vacation, goes back by itself. Permanent: new role, left, new hire; moves open work now.'),
        ('Pick the days, and save', 'First and last day out, an optional note, then Save. Every change is logged with your name.'),
    ],
    'settings': [
        ('Settings, then Settings home', 'Search for any setting by a word, like MMR or consent.'),
        ('The launch checklist', "What's done, and what still needs doing. Tap Fix to go straight to it."),
        ('Grouped cards', 'People, vendors, Kintone, texting, approvals, reports, videos, the TV board and security. Each card shows its status.'),
        ('Type a word, see just that', 'The cards narrow to the settings that match.'),
        ('History and all settings', 'Security & history has the History log and sign-ins. All owner settings on one page is at the bottom.'),
    ],
    'roadmap': [
        ('Settings, then Roadmap', 'Owners only. Coming up is at the top, in order.'),
        ('Planned, or partly built', "Planned hasn't been started. Partly built means some of it already works."),
        ('Tap one to see how it works', 'Who uses it, and the steps, one at a time.'),
        ('Still to decide', "The yellow box lists the questions an owner needs to answer before it's built."),
        ('Built from this roadmap', 'Finished items move to the bottom, with a link to the page.'),
    ],
    'profit': [
        ('Reports, then Profit recommendations', 'Owners only. The last 30 days at the top, with the 30 days before under each number.'),
        ('What to do next', 'Up to five recommendations, with what each could be worth a month and the numbers behind it.'),
        ('Tell Jimmy yes or no', "We're doing it, or Not now. Not now hides it for 60 days."),
        ('Is it working?', "He measures the ones you're doing every week: better, worse or about the same."),
        ('His own rules', 'Small changes to how he plans and reminds. While this is off, he only says what he would change.'),
        ("What he can't tell yet", "When there aren't enough cars or dates on record, he says so instead of guessing."),
        ('Who gets the Monday email', 'Settings > Auction sheet & Ask Jimmy. Put a comma between email addresses, then Save.'),
    ],
    'consentpage': [
        ('Settings, then Text consent', 'How many signed. Each link opens a private page to sign; the signed copy is kept on their record.'),
        ('Not signed yet', "Everyone who hasn't signed. Send to everyone not asked yet, in one tap."),
        ('Only text people who signed', 'The switch is in Settings > Texting & consent.'),
        ('One row per person', 'Their consent, agreement and insurance badges, and a button to text or email them the link.'),
    ],
    'agreementpage': [
        ('Settings, then Vendor agreement', 'One private link asks a vendor to sign the agreement, their text consent, and upload their insurance certificate.'),
        ('An owner approves the wording first', 'No vendor gets a link until an owner reads the wording and presses Approve this version.'),
        ('Invite a vendor', 'Press Send welcome on their row: one email with their work page and the vendor training video.'),
        ('Every vendor at a glance', 'Agreement, insurance, text consent and welcome for each vendor. View as vendor shows their screens.'),
        ('Download them all', 'A spreadsheet of every signed agreement.'),
    ],
    'history': [
        ('Settings, then History log', 'Search everything Jimmy did, newest first.'),
        ('Pick the kind and the days', 'Texts and emails, changes, estimates, moves, notes, sign-ins or Ask Jimmy, over 1 to 365 days.'),
        ('Or just say it', "Type or tap the mic: 'keystone estimate last week'. Dates, kinds and names all work."),
        ('When, who, what, and the car', 'Each entry shows when, who, what happened, and the car.'),
    ],
    'helppage': [
        ('Help, then ask', "Type or tap the mic and say it, then tap Ask. Help explains how to use Jimmy; it can't see cars or numbers."),
        ('Common questions', 'Tap one to ask it.'),
        ('Every training video', 'The videos for your role, with a link to the page with all of them.'),
        ('On your list, too', 'The team asks from their own list, or texts Jimmy the word help and the question.'),
    ],
    'about': [
        ('Help, then What Jimmy does', 'Staff and vendors can read it without signing in. The training videos are at the top.'),
        ('What Jimmy is for', 'Get every car from purchase to the Manheim sale faster, toward 12 days. People decide; Jimmy reminds, records and ranks.'),
        ('Jump to a part', 'How it runs, how everyone uses it, a car from check-in to the auction, vendors, team tools, owners, and safety.'),
        ('Every feature, one line each', 'Each feature says what it does and where to find it.'),
    ],
    'teamscore': [
        ('Reports, then Team scorecard', 'Internal details, check-ins, final checks and cars moved: this week, today, and the week before. Owners only.'),
        ('Not using Jimmy', "Our people with work waiting who haven't opened a page, tapped, texted or emailed in 2 working days. See when they last did and what's waiting. Nothing to do isn't a problem."),
        ('Each person, day by day', 'One row per person, one column per day, then the week. An internal detail is one our own people finished, not a vendor.'),
        ('See the cars behind a number', 'Open the line under any table for the cars: when, who, and for checks, passed or failed. Tap a car to open it.'),
        ('Drivers', "Cars moved per driver, by day and week. Below: pickups, deliveries, location updates and last activity. Moves nobody reported to Jimmy aren't here."),
        ('Average response time', "How long a task sits with someone before they do it, in working hours. Nights and weekends don't count. Slowest first."),
        ('When the clock starts and stops', "Open this for the rules. Check-ins aren't timed, because Jimmy doesn't know when a bought car really arrives."),
    ],
    'videostats': [
        ('Reports, then Training video views', 'Plays, people who watched, how many watched to the end, and time watched. Pick a period. Owners only.'),
        ("Haven't watched their video yet", "Vendors who haven't watched the vendor video, and team members who haven't watched the team video. Tap a name to see their plays."),
        ('By video', "Page opens, plays, people, plays by someone not known, watched to the end, and the average watched. Then YouTube's own numbers. Tap a video to see who watched it."),
        ('By person', 'Each person, the videos they played, and how much of each.'),
        ("One person's plays", 'When, which video, how much, phone or computer, and how Jimmy knew who it was.'),
        ('How Jimmy knows who watched', "Signed in to the dashboard, or opened their own Jimmy list or welcome email link on that phone. Skipping ahead doesn't count. No outside trackers."),
    ],
}


TYPES = {"mp4": "video/mp4", "vtt": "text/vtt; charset=utf-8", "jpg": "image/jpeg"}


def email_only(p: "Person", j: "Jimmy | None" = None) -> bool:
    """A vendor who works with Jimmy by email instead of texts (Marc, Dec 18: texting is recommended; a vendor who
    won't text must use email, or they aren't in the system). True for a vendor with an email and no mobile, and,
    when j is given, one who replied STOP or signed the agreement without ticking text consent."""
    if getattr(p, "kind", "") != "vendor" or not (getattr(p, "email", "") or "").strip():
        return False
    if not (getattr(p, "mobile", "") or "").strip():
        return True
    if j is None:
        return False
    try:
        if j.db.contact(p.name).get("opted_out"):
            return True
        from . import agreement, consent
        return agreement.signed_current(j.db, p.name) and not consent.signed(j.db, p.name)
    except Exception:  # noqa: BLE001  a video choice never breaks a page
        return False


def kind_for(p: "Person", j: "Jimmy | None" = None) -> str:
    if getattr(p, "kind", "") == "vendor":
        return "vendors-email" if email_only(p, j) else "vendors"
    if (getattr(p, "role", "") or "").strip().lower() == "driver":  # main role Driver (Marc, Dec 22)
        return "drivers"
    return "team"


def list_link(p: "Person") -> str:
    """The one-line video link at the top of a team member's list: drivers get their own video."""
    return slim_link("drivers", text="Drivers: find any car, say where it is") if kind_for(p) == "drivers" else slim_link("mylist", "your list")


def is_vendor_kind(kind: str) -> bool:
    return kind.startswith("vendors")


# Public link names that differ from the kind (Marc, Dec 21: the Mail Desk is now the Inbox; /training/maildesk keeps working)
URL_NAME = {"maildesk": "inbox"}
KIND_OF = {v: k for k, v in URL_NAME.items()}


def path(kind: str) -> str:
    return f"/training/{URL_NAME.get(kind, kind)}"


def url(j: "Jimmy", kind: str) -> str:
    """Full link (for emails and texts)."""
    return (j.cfg.public_base_url or "").rstrip("/") + path(kind)


def link_card(p: "Person", j: "Jimmy | None" = None) -> str:
    """The small "watch the video" card on a to-do page."""
    k = kind_for(p, j)
    v = VIDEOS[k]
    return (f"<a class=card href='{path(k)}' target=_blank rel=noopener style='display:flex;gap:12px;align-items:center;"
            f"text-decoration:none;color:inherit'><span style='flex:none;width:44px;height:44px;border-radius:50%;"
            f"background:#c62828;color:#fff;font-size:20px;line-height:44px;text-align:center'>&#9654;</span>"
            f"<span><b>{escape(v['short'])}</b> <span style='color:#666'>({escape(v['length'])} video)</span><br>"
            f"<span style='font-size:13px;color:#555'>{escape(v['covers'])}</span></span></a>")


def top_link(p: "Person", j: "Jimmy | None" = None) -> str:
    """A slim link at the top of a to-do page: the person's video, then What Jimmy does (Marc, Dec 16)."""
    k = kind_for(p, j)
    about = "/about/vendors" if is_vendor_kind(k) else "/about"
    href = path(k) if is_vendor_kind(k) else "/training"  # team: the training page with all its videos (Marc, Dec 16)
    return (f"<p class=vtop style='margin:8px 0 12px;font-size:14px;text-align:center'><a href='{href}' target=_blank "
            f"rel=noopener style='color:#c62828;font-weight:700;text-decoration:none'>&#9654; Watch the training "
            f"videos</a> &middot; <a href='{about}' target=_blank rel=noopener>"
            f"What Jimmy does</a></p>")


def help_line(p: "Person", j: "Jimmy | None" = None) -> str:
    """One line for the Help box and the Help page."""
    k = kind_for(p, j)
    return (f"<p style='font-size:14px;margin:10px 0 0'>New to Jimmy? <a href='{path(k)}' target=_blank rel=noopener>"
            f"Watch the {escape(VIDEOS[k]['length'])} video</a>.</p>")


def page_link(kind: str) -> str:
    """A small "watch how this page works" card at the top of a dashboard page (Marc, Dec 21: "put the videos on
    the pages"). Opens the video page (player + step-by-step guide) in a new tab."""
    v = VIDEOS[kind]
    return (f"<a class=vidlink href='{path(kind)}' target=_blank rel=noopener style='display:flex;gap:12px;align-items:center;"
            "text-decoration:none;color:inherit;background:#fff;border:1px solid #e1e4e8;border-radius:10px;padding:8px 12px;"
            f"margin:0 0 12px;max-width:640px'><img src='{path(kind)}.jpg' alt='' style='width:120px;height:auto;"
            "border-radius:6px;flex:none'><span><b style='color:#c62828'>&#9654; Watch how this page works</b> "
            f"<span style='color:#666'>({escape(v['length'])} video)</span><br><span style='font-size:13px;color:#555'>"
            f"{escape(v['covers'])}</span></span></a>")


def slim_link(kind: str, what: str = "this page", text: str = "") -> str:
    """One line, for pages where a card would be too much (every car page, every to-do page)."""
    return (f"<p class=vidline style='margin:6px 0 10px;font-size:14px'><a href='{path(kind)}' target=_blank rel=noopener "
            f"style='color:#c62828;font-weight:700;text-decoration:none'>&#9654; {escape(text or f'How {what} works')}</a> "
            f"<span style='color:#666'>({escape(VIDEOS[kind]['length'])} video)</span></p>")


def guide_html(kind: str) -> str:
    """The step-by-step guide that goes with a video."""
    items = "".join(f"<li><b>{escape(t)}.</b> {escape(c)}</li>" for t, c in GUIDE[kind])
    return (f"<details class=guide open><summary>Step-by-step guide</summary><ol>{items}</ol></details>")


def section(p: "Person", both: bool = False, j: "Jimmy | None" = None) -> str:
    """The "Training videos" box at the top of the Help page: poster cards that open the video.
    Team members also get the car process video, and people who enter costs (Billing) the billing video.
    both=True (dashboard) shows them all, with the vendor video, to send to new vendors."""
    kinds = (["team", "drivers", "process", *PAGES, "billing", "costs", "costspage", "invoices", "statements", "manheim", "accrual", "maildesk", *MONEY,
              "vendors", "vendors-email"] if both else
             [kind_for(p, j)] + (["team"] if kind_for(p) == "drivers" else [])
             + ([] if is_vendor_kind(kind_for(p)) else ["process", "mylist", "carpage", "fixloc", "tofinish", "auction", "notthere"]))
    if not both and j is not None and not is_vendor_kind(kind_for(p)):
        from . import arbitration, carmoney, carstatus, costs, dealjacket, inbox, salearb, titles
        if costs.can_edit_costs(j, p):
            kinds += ["billing", "costs", "costspage", "invoices", "statements", "manheim"]
        if inbox.can_check(j, p):
            kinds.append("maildesk")
        if (p.role or "").lower() in ("owner", "manager"):
            kinds += ["registerlist", "board", "inventory", "pulled", "people", "map", "underwater", "crtracker", "carreports", "crdrops", "days", "locations", "scorecard", "teamasks",
                      "covering", "consentpage", "agreementpage"]
            if (p.role or "").lower() == "owner":
                kinds += ["ownerhome", "auctionsheet", "settings", "roadmap", "profit", "history", "videostats", "auctionresults", "teamscore"]
        from . import askjimmy
        if askjimmy.has_permission(j, p):
            kinds += ["ask", "builder"]
        if arbitration.handles(j, p):
            kinds.append("purchasearb")
        if salearb.handles(j, p):
            kinds.append("salesarb")
        if carmoney.can_see(j, p):
            kinds += ["carmoney", "costreview", "accrual"]
        if titles.can_see(j, p):
            kinds.append("titles")
        if dealjacket.can_see(j, p):
            kinds.append("dealjacket")
        if carstatus.can_see(j, p):
            kinds.append("pendingsold")
    cards = "".join(
        f"<a href='{path(k)}' target=_blank rel=noopener style='flex:1 1 240px;max-width:420px;display:block;"
        f"text-decoration:none;color:inherit;border:1px solid #e1e4e8;border-radius:10px;overflow:hidden;background:#fff'>"
        f"<span style='display:flex;justify-content:space-between;align-items:center;background:#1f2328;color:#fff;"
        f"padding:8px 12px;font-size:15px'><b>{escape(VIDEOS[k]['label'])}</b><span style='font-size:12px;"
        f"color:#cfd3da'>{escape(VIDEOS[k]['for'])}</span></span>"
        f"<img src='{path(k)}.jpg' alt='' style='display:block;width:100%;height:auto'><span style='display:block;"
        f"padding:10px 12px;font-size:14px'><b style='color:#c62828'>&#9654; {escape(VIDEOS[k]['title'])}</b> "
        f"<span style='color:#666'>({escape(VIDEOS[k]['length'])})</span><br><span style='color:#555'>"
        f"{escape(VIDEOS[k]['covers'])}</span></span></a>" for k in kinds)
    note = (" No sign-in needed: send anyone the page with all the videos," if both else "")
    return (f"<div class=card id=videos><h3 style='margin:0 0 4px'>Training videos</h3><p style='font-size:13px;"
            f"color:#666;margin:0 0 10px'>Short walk-throughs with captions.{escape(note)}"
            + (" <a href='/training' target=_blank rel=noopener>jimmy.glensideauto.com/training</a>." if both else "")
            + "</p>"
            f"<div style='display:flex;flex-wrap:wrap;gap:12px'>{cards}</div></div>")


CSS = """body{margin:0;background:#1f2328;color:#fff;font-family:-apple-system,system-ui,Segoe UI,Roboto,sans-serif}
header{display:flex;align-items:center;gap:12px;padding:14px 18px;background:#33373d;border-bottom:3px solid #c62828}
header img{width:42px;height:42px;border-radius:50%;border:2px solid #fff}header b{font-size:19px}
header span{display:block;font-size:13px;color:#cfd3da}main{max-width:960px;margin:0 auto;padding:18px}
video{width:100%;border-radius:10px;background:#000;display:block}h1{font-size:24px;margin:18px 0 6px}
p{color:#d8dadf;line-height:1.5}a{color:#ff8a8a}.other{font-size:14px;margin-top:18px}
footer{text-align:center;color:#9aa1ab;font-size:13px;padding:24px 0 30px}
.guide{background:#2a2e34;border-radius:10px;padding:12px 16px;margin:12px 0}.guide summary{cursor:pointer;font-weight:700;
font-size:16px}.guide ol{margin:10px 0 0;padding-left:22px;color:#d8dadf;line-height:1.5}.guide li{margin:0 0 8px}
.guide b{color:#fff}"""


def page(j: "Jimmy", kind: str) -> str:
    v = VIDEOS[kind]
    others = [k for k in VIDEOS if k != kind and (not is_vendor_kind(kind) or is_vendor_kind(k) or k == "team")]
    return ("<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,"
            f"initial-scale=1'><title>{escape(v['title'])} · Jimmy</title><meta property='og:title' "
            f"content='{escape(v['title'])}'><meta property='og:image' content='{escape(url(j, kind))}.jpg'>"
            f"<style>{CSS}</style></head><body><header><img src='/jimmy.jpg' alt=''>"
            f"<div><b>Jimmy</b><span>Glenside Auto Sales · training</span></div></header><main>"
            f"<video controls playsinline preload=metadata poster='{path(kind)}.jpg'>"
            f"<source src='{path(kind)}.mp4' type='video/mp4'>"
            f"<track kind=captions src='{path(kind)}.vtt' srclang=en label=English></video>"
            f"<h1>{escape(v['title'])}</h1><p>{escape(v['covers'])} About {escape(v['length'])}, with captions.</p>"
            + guide_html(kind)
            + f"<p>{escape(v['ask'])}</p>"
            + "<p class=other>More videos: " + " · ".join(f"<a href='{path(o)}'>{escape(VIDEOS[o]['title'])}</a>" for o in others)
            + " · <a href='/training'>All videos</a> · <a href='" + ("/about/vendors" if is_vendor_kind(kind) else "/about")
            + "'>What Jimmy does</a></p>"
            "</main><footer>Glenside Auto Sales · Since 1949!</footer></body></html>")


def index_page(j: "Jimmy") -> str:
    """/training: all the videos on one public page, labelled, to send to anyone for a preview."""
    blocks = "".join(
        f"<section style='margin:0 0 34px'><div style='display:flex;justify-content:space-between;align-items:baseline;"
        f"gap:10px;flex-wrap:wrap;border-left:4px solid #c62828;padding-left:10px;margin:0 0 10px'><h2 style='margin:0;"
        f"font-size:22px'>{escape(v['label'])}</h2><span style='color:#cfd3da;font-size:14px'>{escape(v['for'])} · "
        f"{escape(v['length'])}</span></div><video controls playsinline preload=metadata poster='{path(k)}.jpg'>"
        f"<source src='{path(k)}.mp4' type='video/mp4'><track kind=captions src='{path(k)}.vtt' srclang=en "
        f"label=English></video><p><b style='color:#fff'>{escape(v['title'])}.</b> {escape(v['covers'])}</p>"
        f"{guide_html(k)}<p style='font-size:13px'>Own link: <a href='{path(k)}'>{escape(url(j, k) or path(k))}</a></p></section>"
        for k, v in VIDEOS.items())
    return ("<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,"
            "initial-scale=1'><title>Jimmy training videos · Glenside Auto Sales</title><meta property='og:title' "
            f"content='Jimmy training videos'><meta property='og:image' content='{escape(url(j, 'team'))}.jpg'>"
            f"<style>{CSS}</style></head><body><header><img src='/jimmy.jpg' alt=''>"
            "<div><b>Jimmy training videos</b><span>Glenside Auto Sales</span></div></header><main>"
            "<p style='margin-top:4px'>Short walk-throughs with captions: how Jimmy works for the Glenside team, Jimmy for drivers, "
            "how a car moves through Jimmy, Jimmy for the billing office, costs now that Kintone's are in Jimmy, the Inbox, Purchase ARB, Sales ARB, purchase and floor plan, Titles, Deal Jacket Closing, pending and sold cars, the cost review, and how Jimmy works for vendors, by text or by email. No sign-in needed. Prefer to read? "
            "<a href='/about'>What Jimmy does</a>, every feature in plain words.</p>" + blocks
            + "</main><footer>Glenside Auto Sales · Since 1949!</footer></body></html>")


def register(app: Any, j: "Jimmy") -> None:
    """Public pages and files: /training/team, /training/process, /training/billing, /training/vendors,
    /training/vendors-email, and their .mp4/.vtt/.jpg."""
    from fastapi import HTTPException
    from fastapi.responses import FileResponse, HTMLResponse

    @app.get("/training", include_in_schema=False)
    def training_index() -> HTMLResponse:
        j.db.log("training_opened", video="all")
        return HTMLResponse(index_page(j))

    @app.get("/training/{name}")
    def training(name: str):
        kind, _, ext = name.partition(".")
        kind = KIND_OF.get(kind, kind)
        if kind not in VIDEOS:
            raise HTTPException(404)
        if not ext:
            j.db.log("training_opened", video=kind)
            return HTMLResponse(page(j, kind))
        f = DIR / f"{kind}.{ext}"
        if ext not in TYPES or not f.is_file():
            raise HTTPException(404)
        # FileResponse answers Range requests, which phones need to play and seek a video
        return FileResponse(f, media_type=TYPES[ext], headers={"Cache-Control": "public, max-age=86400"})
