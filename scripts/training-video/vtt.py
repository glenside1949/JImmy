import os, sys, re, soundfile as sf
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenes import VENDOR, STAFF, PROCESS, BILLING, MAILDESK, KINTONECOSTS, PURCHASEARB, SALESARB, CARMONEY, DEALJACKET, FIXLOC, CARPAGE, PENDINGSOLD, BOARD, MYLIST, AUCTION, PEOPLE, COSTSPAGE, INVOICES, OWNERHOME, CARMAP, UNDERWATER, CRDROPS, STATEMENTS, MANHEIM, AUCTIONSHEET, DAYSPLIT, LOCSTATS, SCORECARD, ASKPAGE, BUILDER, TEAMASKS, COVERING, SETTINGSHOME, ROADMAP, PROFIT, CONSENTPAGE, AGREEMENTPAGE, HISTORYLOG, HELPPAGE, ABOUTPAGE, PULLED, VIDEOSTATS, CRTRACKER, CARREPORTS, REGISTERLIST, ACCRUAL, NOTTHERE, TOFINISH, INVENTORY, TITLES, COSTREVIEW, AUCTIONRESULTS, TEAMSCORE, VENDOR_EMAIL, DRIVERS, PH, JN
def ts(t): h=int(t//3600); m=int(t%3600//60); s=t%60; return f"{h:02d}:{m:02d}:{s:06.3f}"
ALL = {"vendor": VENDOR, "staff": STAFF, "process": PROCESS, "billing": BILLING, "maildesk": MAILDESK, "kintonecosts": KINTONECOSTS, "purchasearb": PURCHASEARB, "salesarb": SALESARB, "carmoney": CARMONEY, "dealjacket": DEALJACKET, "fixloc": FIXLOC, "carpage": CARPAGE, "pendingsold": PENDINGSOLD, "board": BOARD, "mylist": MYLIST, "auction": AUCTION, "people": PEOPLE, "costspage": COSTSPAGE, "invoices": INVOICES, "ownerhome": OWNERHOME, "map": CARMAP, "underwater": UNDERWATER, "crdrops": CRDROPS, "statements": STATEMENTS, "manheim": MANHEIM, "auctionsheet": AUCTIONSHEET, "days": DAYSPLIT, "locations": LOCSTATS, "scorecard": SCORECARD, "ask": ASKPAGE, "builder": BUILDER, "teamasks": TEAMASKS, "covering": COVERING, "settings": SETTINGSHOME, "roadmap": ROADMAP, "profit": PROFIT, "consentpage": CONSENTPAGE, "agreementpage": AGREEMENTPAGE, "history": HISTORYLOG, "helppage": HELPPAGE, "about": ABOUTPAGE, "pulled": PULLED, "videostats": VIDEOSTATS, "crtracker": CRTRACKER, "carreports": CARREPORTS, "registerlist": REGISTERLIST, "accrual": ACCRUAL, "notthere": NOTTHERE, "tofinish": TOFINISH, "inventory": INVENTORY, "titles": TITLES, "costreview": COSTREVIEW, "auctionresults": AUCTIONRESULTS, "teamscore": TEAMSCORE, "vendor_email": VENDOR_EMAIL, "drivers": DRIVERS}
for name in sys.argv[1:] or ALL:
    V = ALL[name]
    out, t0 = ["WEBVTT", ""], 0.0
    for i, sc in enumerate(V["scenes"]):
        info = sf.info(f"audio/{name}_{i:02d}.wav"); a = info.frames / info.samplerate
        dur = 0.35 + a + 0.75
        txt = sc["vo"].replace(PH, "215-784-7052").replace(JN, "(717) 899-9707").replace("jimmy at glenside auto dot com", "jimmy@glensideauto.com")
        txt = re.sub(r"\bvin\b", "VIN", txt).replace("P D R", "PDR").replace("P D Fs", "PDFs").replace("E T F", "ETF").replace("seven twenty p", "720p")  # VIN spoken as one word, written VIN
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", txt) if s.strip()]
        tot = sum(len(s) for s in sents); t = t0 + 0.35
        for s in sents:
            d = a * len(s) / tot
            out += [ts(t) + " --> " + ts(t + d), s, ""]; t += d
        t0 += dur
    open(f"{name}.vtt", "w").write("\n".join(out))
    print(name, t0)
