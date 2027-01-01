import hashlib, os, sys, json, numpy as np, soundfile as sf
KD = os.environ.get("KOKORO_DIR", "kokoro")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenes import VENDOR, STAFF, PROCESS, BILLING, MAILDESK, KINTONECOSTS, PURCHASEARB, SALESARB, CARMONEY, DEALJACKET, FIXLOC, CARPAGE, PENDINGSOLD, BOARD, MYLIST, AUCTION, PEOPLE, COSTSPAGE, INVOICES, OWNERHOME, CARMAP, UNDERWATER, CRDROPS, STATEMENTS, MANHEIM, AUCTIONSHEET, DAYSPLIT, LOCSTATS, SCORECARD, ASKPAGE, BUILDER, TEAMASKS, COVERING, SETTINGSHOME, ROADMAP, PROFIT, CONSENTPAGE, AGREEMENTPAGE, HISTORYLOG, HELPPAGE, ABOUTPAGE, PULLED, VIDEOSTATS, CRTRACKER, CARREPORTS, REGISTERLIST, ACCRUAL, NOTTHERE, TOFINISH, INVENTORY, TITLES, COSTREVIEW, AUCTIONRESULTS, TEAMSCORE, VENDOR_EMAIL, DRIVERS
VOICE, SPEED = "am_michael", 1.02
ALL = {"vendor": VENDOR, "staff": STAFF, "process": PROCESS, "billing": BILLING, "maildesk": MAILDESK, "kintonecosts": KINTONECOSTS, "purchasearb": PURCHASEARB, "salesarb": SALESARB, "carmoney": CARMONEY, "dealjacket": DEALJACKET, "fixloc": FIXLOC, "carpage": CARPAGE, "pendingsold": PENDINGSOLD, "board": BOARD, "mylist": MYLIST, "auction": AUCTION, "people": PEOPLE, "costspage": COSTSPAGE, "invoices": INVOICES, "ownerhome": OWNERHOME, "map": CARMAP, "underwater": UNDERWATER, "crdrops": CRDROPS, "statements": STATEMENTS, "manheim": MANHEIM, "auctionsheet": AUCTIONSHEET, "days": DAYSPLIT, "locations": LOCSTATS, "scorecard": SCORECARD, "ask": ASKPAGE, "builder": BUILDER, "teamasks": TEAMASKS, "covering": COVERING, "settings": SETTINGSHOME, "roadmap": ROADMAP, "profit": PROFIT, "consentpage": CONSENTPAGE, "agreementpage": AGREEMENTPAGE, "history": HISTORYLOG, "helppage": HELPPAGE, "about": ABOUTPAGE, "pulled": PULLED, "videostats": VIDEOSTATS, "crtracker": CRTRACKER, "carreports": CARREPORTS, "registerlist": REGISTERLIST, "accrual": ACCRUAL, "notthere": NOTTHERE, "tofinish": TOFINISH, "inventory": INVENTORY, "titles": TITLES, "costreview": COSTREVIEW, "auctionresults": AUCTIONRESULTS, "teamscore": TEAMSCORE, "vendor_email": VENDOR_EMAIL, "drivers": DRIVERS}
CACHE = os.path.join("audio", "cache")  # one wav per voiceover text: only new or changed scenes get voiced


def key(vo: str) -> str:
    return hashlib.sha1(f"{VOICE}|{SPEED}|{vo}".encode()).hexdigest()[:16]


if __name__ == "__main__":
    os.makedirs(CACHE, exist_ok=True)
    k = None
    for name in sys.argv[1:] or ALL:
        V = ALL[name]
        for i, s in enumerate(V["scenes"]):
            hit = os.path.join(CACHE, key(s["vo"]) + ".wav")
            cached = os.path.exists(hit)
            if cached:
                a, sr = sf.read(hit)
            else:
                if k is None:
                    from kokoro_onnx import Kokoro
                    k = Kokoro(os.path.join(KD, "kokoro.onnx"), os.path.join(KD, "voices.bin"))
                a, sr = k.create(s["vo"], voice=VOICE, speed=SPEED, lang="en-us")
                sf.write(hit, a, sr)
            sf.write(f"audio/{name}_{i:02d}.wav", a, sr)
            print(name, i, round(len(a)/sr, 1), "cached" if cached else "voiced", flush=True)
