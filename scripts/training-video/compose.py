import os, sys, json, subprocess, numpy as np, soundfile as sf
from PIL import Image, ImageDraw, ImageFont, ImageFilter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenes import VENDOR, STAFF, PROCESS, BILLING, MAILDESK, KINTONECOSTS, PURCHASEARB, SALESARB, CARMONEY, DEALJACKET, FIXLOC, CARPAGE, PENDINGSOLD, BOARD, MYLIST, AUCTION, PEOPLE, COSTSPAGE, INVOICES, OWNERHOME, CARMAP, UNDERWATER, CRDROPS, STATEMENTS, MANHEIM, AUCTIONSHEET, DAYSPLIT, LOCSTATS, SCORECARD, ASKPAGE, BUILDER, TEAMASKS, COVERING, SETTINGSHOME, ROADMAP, PROFIT, CONSENTPAGE, AGREEMENTPAGE, HISTORYLOG, HELPPAGE, ABOUTPAGE, PULLED, VIDEOSTATS, CRTRACKER, CARREPORTS, REGISTERLIST, ACCRUAL, NOTTHERE, TOFINISH, INVENTORY, TITLES, COSTREVIEW, AUCTIONRESULTS, TEAMSCORE, VENDOR_EMAIL, DRIVERS
W, H, FPS = 1920, 1080, 24
FB = "/usr/share/fonts/opentype/inter/Inter-Bold.otf"; FR = "/usr/share/fonts/opentype/inter/Inter-Regular.otf"
FS = "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf"
f_title, f_body, f_tag, f_big, f_sub = (ImageFont.truetype(FB, 64), ImageFont.truetype(FR, 40), ImageFont.truetype(FS, 28),
                                        ImageFont.truetype(FB, 92), ImageFont.truetype(FR, 44))
BG, RED, WHITE, GREY = (34, 37, 42), (200, 32, 46), (255, 255, 255), (205, 208, 214)
meta = json.load(open("meta.json"))
SW, SH = 470, 1017                     # phone screen (CSS 390x844 at 1.205)
PX, PY = 250, (H - SH) // 2            # screen top-left
SC = SW / 390
logo = Image.open("logo.jpg").convert("RGB")

def wrap(d, text, font, width):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if d.textlength(t, font=font) > width and cur:
            lines.append(cur); cur = w
        else:
            cur = t
    return lines + [cur]

def rmask(size, r):
    m = Image.new("L", size, 0); ImageDraw.Draw(m).rounded_rectangle((0, 0, size[0]-1, size[1]-1), r, fill=255); return m
SMASK = rmask((SW, SH), 44)
# computer screens (the dashboard): a 1280x800 window in a monitor frame, text on the right
DW, DH = 1200, 750
DX, DY = 50, (H - DH) // 2 - 20
DSC = DW / 1280
DMASK = rmask((DW, DH), 10)

def base(V, i, n, sc, desk=False):
    im = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(im)
    if desk:  # monitor
        d.rounded_rectangle((DX-14, DY-14, DX+DW+14, DY+DH+14), 18, fill=(12, 12, 14), outline=(70, 72, 78), width=3)
        d.polygon([(DX+DW//2-70, DY+DH+14), (DX+DW//2+70, DY+DH+14), (DX+DW//2+100, DY+DH+70), (DX+DW//2-100, DY+DH+70)], fill=(52, 55, 60))
        x0, y, tw = 1310, 230, 570
    else:  # phone body
        d.rounded_rectangle((PX-16, PY-16, PX+SW+16, PY+SH+16), 60, fill=(12, 12, 14), outline=(70, 72, 78), width=3)
        x0, y, tw = 880, 250, 920
    d.text((x0, y), f"{V['tag'].upper()}  ·  STEP {i} OF {n}", font=f_tag, fill=RED); y += 60
    for ln in wrap(d, sc["t"], f_title, tw):
        d.text((x0, y), ln, font=f_title, fill=WHITE); y += 78
    y += 24
    for ln in wrap(d, sc["c"], f_body, tw - 20):
        d.text((x0, y), ln, font=f_body, fill=GREY); y += 56
    return im

def card(V, sc):
    im = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(im)
    L = logo.resize((220, 220), Image.LANCZOS); m = Image.new("L", (220, 220), 0); ImageDraw.Draw(m).ellipse((0, 0, 219, 219), fill=255)
    im.paste(L, ((W-220)//2, 210), m)
    y = 490
    for ln in wrap(d, sc["t"], f_big, 1600):
        d.text(((W - d.textlength(ln, font=f_big))//2, y), ln, font=f_big, fill=WHITE); y += 108
    y += 10
    for ln in wrap(d, sc["s"], f_sub, 1500):
        d.text(((W - d.textlength(ln, font=f_sub))//2, y), ln, font=f_sub, fill=GREY); y += 60
    d.rectangle(((W-160)//2, 440, (W+160)//2, 446), fill=RED)
    d.text(((W - d.textlength("Glenside Auto Sales · Since 1949!", font=f_tag))//2, 960), "Glenside Auto Sales · Since 1949!", font=f_tag, fill=(150, 154, 160))
    return im

def ease(t): t = min(1, max(0, t)); return t*t*(3-2*t)

def build(name, V):
    scenes = V["scenes"]; n = sum(1 for s in scenes if not s.get("card"))
    audio, sr, plan = [], 24000, []
    for i, sc in enumerate(scenes):
        a, sr = sf.read(f"audio/{name}_{i:02d}.wav")
        lead, tail = 0.35, 0.75
        dur = lead + len(a)/sr + tail
        audio += [np.zeros(int(lead*sr)), a, np.zeros(int(tail*sr))]
        plan.append(dur)
    full = np.concatenate(audio).astype(np.float32); sf.write(f"out_{name}.wav", full, sr)
    total = sum(plan)
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                           "-i", f"out_{name}.wav", "-c:v", "libx264", "-preset", "medium", "-crf", "26", "-tune", "stillimage", "-pix_fmt", "yuv420p",
                           "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", "-shortest", f"{name}.mp4"], stdin=subprocess.PIPE)
    t0, step = 0.0, 0
    for i, sc in enumerate(scenes):
        dur = plan[i]; nf = round((t0 + dur) * FPS) - round(t0 * FPS)
        if sc.get("card"):
            bg = card(V, sc); shot = None
        else:
            step += 1; m = meta[sc["shot"]]; desk = bool(m.get("desk")); bg = base(V, step, n, sc, desk)
            shot = Image.open(f"shots/{sc['shot']}.png").convert("RGB")
        if not sc.get("card") and desk:  # a still computer screen with its highlights
            scr = shot.resize((DW, DH), Image.LANCZOS)
            lit = scr.copy(); d = ImageDraw.Draw(lit)
            for k in sc.get("hl", []):
                if k < len(m["boxes"]):
                    bx, by, bw, bh = m["boxes"][k]
                    d.rounded_rectangle(((bx-4)*DSC, (by-4)*DSC, (bx+bw+4)*DSC, (by+bh+4)*DSC), 8, outline=RED, width=5)
            plain, hot = bg.copy(), bg.copy()
            plain.paste(scr, (DX, DY), DMASK); hot.paste(lit, (DX, DY), DMASK)
            for f in range(nf):
                t = f / FPS
                out = hot if t > 0.7 else plain
                if t < 0.3: out = Image.blend(bg, plain, t/0.3)
                ff.stdin.write(out.tobytes())
            t0 += dur; continue
        if not sc.get("card"):
            hpx = shot.size[1] / 2
            y0, y1 = sc.get("pan", (0, 0)); maxy = max(0, hpx - 844)
            if "pan" not in sc and V.get("autopan") and sc.get("hl") and sc["hl"][0] < len(m["boxes"]):
                y0 = y1 = max(0, round(m["boxes"][sc["hl"][0]][1] - 220))  # page videos: open on the first ringed box
            elif "pan" in sc and sc.get("hl"):
                # a fixed pan that no longer shows its ringed boxes (the page grew since): start on the first ringed
                # box and end on the last
                rb = [m["boxes"][k] for k in sc["hl"] if k < len(m["boxes"])]
                top_in = lambda b, y: y - 10 <= b[1] <= y + 700
                if not all(top_in(b, y0) or top_in(b, y1) for b in rb):
                    y0 = max(0, round(rb[0][1] - 220))
                    y1 = max(y0, round(rb[-1][1] - 220))
            y0, y1 = min(y0, maxy), min(y1, maxy)
            if shot.size[1] < 1688:
                pad = Image.new("RGB", (780, 1688), (243, 244, 246)); pad.paste(shot, (0, 0)); shot = pad
            boxes = [m["boxes"][k] for k in sc.get("hl", []) if k < len(m["boxes"])]
        last_y, frame_cache = None, None
        for f in range(nf):
            t = f / FPS
            if shot is None:
                fr = bg
                if t < 0.4: fr = Image.blend(Image.new("RGB", (W, H), BG), bg, t/0.4)
                ff.stdin.write(fr.tobytes()); continue
            pt = ease((t - 0.9) / max(0.8, dur - 2.4))
            y = round(y0 + (y1 - y0) * pt)
            hl_on = t > 0.7
            key = (y, hl_on)
            if key != last_y:
                crop = shot.crop((0, y*2, 780, y*2 + 1688)).resize((SW, SH), Image.LANCZOS)
                if hl_on and boxes:
                    d = ImageDraw.Draw(crop)
                    for (bx, by, bw, bh) in boxes:
                        r = ((bx-4)*SC, (by-y-4)*SC, (bx+bw+4)*SC, (by+bh-y+4)*SC)
                        d.rounded_rectangle(r, 14, outline=RED, width=6)
                fr = bg.copy(); fr.paste(crop, (PX, PY), SMASK)
                d = ImageDraw.Draw(fr)
                frame_cache, last_y = fr, key
            out = frame_cache
            if t < 0.3:
                out = Image.blend(bg, frame_cache, t/0.3)
            ff.stdin.write(out.tobytes())
        t0 += dur
    ff.stdin.close(); ff.wait()
    print(name, round(total, 1), "s")

for nm in sys.argv[1:]:
    build(nm, {"vendor": VENDOR, "staff": STAFF, "process": PROCESS, "billing": BILLING, "maildesk": MAILDESK, "kintonecosts": KINTONECOSTS, "purchasearb": PURCHASEARB, "salesarb": SALESARB, "carmoney": CARMONEY, "dealjacket": DEALJACKET, "fixloc": FIXLOC, "carpage": CARPAGE, "pendingsold": PENDINGSOLD, "board": BOARD, "mylist": MYLIST, "auction": AUCTION, "people": PEOPLE, "costspage": COSTSPAGE, "invoices": INVOICES, "ownerhome": OWNERHOME, "map": CARMAP, "underwater": UNDERWATER, "crdrops": CRDROPS, "statements": STATEMENTS, "manheim": MANHEIM, "auctionsheet": AUCTIONSHEET, "days": DAYSPLIT, "locations": LOCSTATS, "scorecard": SCORECARD, "ask": ASKPAGE, "builder": BUILDER, "teamasks": TEAMASKS, "covering": COVERING, "settings": SETTINGSHOME, "roadmap": ROADMAP, "profit": PROFIT, "consentpage": CONSENTPAGE, "agreementpage": AGREEMENTPAGE, "history": HISTORYLOG, "helppage": HELPPAGE, "about": ABOUTPAGE, "pulled": PULLED, "videostats": VIDEOSTATS, "crtracker": CRTRACKER, "carreports": CARREPORTS, "registerlist": REGISTERLIST, "accrual": ACCRUAL, "notthere": NOTTHERE, "tofinish": TOFINISH, "inventory": INVENTORY, "titles": TITLES, "costreview": COSTREVIEW, "auctionresults": AUCTIONRESULTS, "teamscore": TEAMSCORE, "vendor_email": VENDOR_EMAIL, "drivers": DRIVERS}[nm])
