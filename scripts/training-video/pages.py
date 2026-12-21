"""Page-by-page training videos (Marc, Dec 21: "all pages should have a video"). One short video per page,
filmed from the same fictional sample as the team and process videos (mockup.py + dashboard_mock.py, stock
number = last 6 of the VIN), without a server: the whole app runs in-process and each page is saved as HTML.

Run from an empty work folder for each video:
    PYTHONPATH=$R python $S/pages.py fixloc && node $S/maildesk.js     # html/ -> shots/ + meta.json
Words in scenes.py (FIXLOC, CARPAGE, BOARD, MYLIST ...).
"""
import base64
import json
import os
import re
import sys

os.environ["JIMMY_ASK_FAKE"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
from jimmy import cover, mockup  # noqa: E402

for t in mockup.TEAM:
    if t["name"] == "Dee Detail":
        t["role"] = "Staff"
cover.set_cover = lambda *a, **k: None
for c in mockup.CARS:  # Glenside's stock number is always the last 6 of the VIN (Marc, Dec 15)
    c["stock"] = str(250000 + int(c["stock"]))
    c["vin"] = "1HGCV1F3" + "0KA" + c["stock"]
from jimmy.dashboard_mock import sample  # noqa: E402

keep = sample()
j = keep["j"]
for car in j.k.cars:  # the dashboard sample's extra cars too
    if len(car.stock) == 4:
        car.stock = "25" + car.stock
        car.vin = car.vin[:-6] + car.stock
j.ask_sync = True
import jimmy.wiring as w  # noqa: E402

w.build = lambda *a, **k: j
import jimmy.app as A  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from jimmy import carpage, dashboard, onboarding, todo  # noqa: E402
from jimmy.dashboard import cookie_for  # noqa: E402

WHICH = sys.argv[1] if len(sys.argv) > 1 else "fixloc"
R = os.environ.get("R") or os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
j.cfg.public_base_url = "https://jimmy.glensideauto.com"
j.cfg.read_only = False
snap0 = j.k.snapshot()
for p in list(snap0.team) + list(snap0.vendors):
    for kind in ("team", "vendors", "dashboard"):
        onboarding.mark_done(j, kind, p.name)
c = TestClient(A.app, base_url="https://testserver", follow_redirects=True)
os.makedirs("html", exist_ok=True)
plan = {}
PHONE = re.compile(r"\(?\b\d{3}\)?[ .-]\d{3}-\d{4}\b")
LOGO = "data:image/jpeg;base64," + base64.b64encode(open(os.path.join(R, "jimmy", "static", "jimmy.jpg"), "rb").read()).decode()


def snap():
    return j.k.snapshot()


def code(name):
    return todo.code(j.cfg, name, j.db)


def clean(html):
    html = html.replace("src='/jimmy.jpg'", f"src='{LOGO}'").replace('src="/jimmy.jpg"', f'src="{LOGO}"')
    for f in os.listdir(os.path.join(R, "jimmy", "static", "training")):  # video posters on the pages
        if f.endswith(".jpg"):
            data = base64.b64encode(open(os.path.join(R, "jimmy", "static", "training", f), "rb").read()).decode()
            html = html.replace(f"/training/{f}", "data:image/jpeg;base64," + data)
    # every section heading gets an id (#h-where-it-is), so a scene can point at it
    html = re.sub(r"<h2>([^<]+)", lambda m: f"<h2 id=h-{re.sub(r'[^a-z]+', '-', m.group(1).lower()).strip('-')}>{m.group(1)}",
                  html)
    return PHONE.sub("Jimmy", html)  # Marc: no phone numbers in the videos


def get(path, who=None):
    """A page: who = an email (dashboard sign-in) or None (a to-do page link needs no sign-in)."""
    c.cookies.clear()
    if who:
        c.cookies.set(dashboard.COOKIE, cookie_for(j, who))
    r = c.get(path)
    assert r.status_code == 200, (path, r.status_code, r.text[:300])
    return clean(r.text)


def post(path, data, who=None):
    c.cookies.clear()
    if who:
        c.cookies.set(dashboard.COOKIE, cookie_for(j, who))
    return c.post(path, data=data)


def save(name, html, desk=False, **how):
    """Phone shots are filmed as the screen looks after scrolling to `at` (view), so sticky bars stay put."""
    open(f"html/{name}.html", "w").write(html)
    if not desk:
        how = {"view": True, "off": 150, **how}
    plan[name] = dict(desk=desk, **how)


def carp(stock, me=""):
    car = next(x for x in snap().cars if x.stock == stock)
    return carpage.path(j.cfg, car) + (f"?me={me}" if me else "")


MARC, BEN = "marc@example.com", "ben@example.com"


def dump():
    """Every page of the sample, full length, to look at before writing a video."""
    dan = code("Dan Driver")
    save("x_mylist", get(f"/t/{dan}"))
    save("x_fixloc", get(f"/t/{dan}/locations"))
    save("x_car", get(carp("254902", dan)))
    save("x_dcar", get("/dashboard" + carp("254902"), MARC), desk=True, top=True)
    save("x_board", get("/dashboard", MARC), desk=True, top=True)
    for pg in ("auction", "costs", "bills", "people"):
        h = get("/dashboard/" + pg, MARC)
        save("y_" + pg, h, desk=True, top=True)
        open(f"html/full_{pg}.html", "w").write(h)


def fixloc():
    from jimmy import fixloc as F
    OLD = ["MAA Lane 12", "Glenside", "VW storage", "Keystone Collision", "Glenside lot", "MAA"]
    for i, car in enumerate(j.k.cars[:9]):  # what came over from Kintone's Vehicle Location
        car.current_location, car.location_source = OLD[i % len(OLD)], "Kintone import"
    dan = code("Dan Driver")
    base = f"/t/{dan}/locations"
    save("fl_link", get(f"/t/{dan}"), at="a[href$='/locations']", hl=["p:has(> a[href$='/locations'])"])
    save("fl_page", get(base), top=True, hl=[".fl-tabs a.on", ".fl-car:first-of-type"])
    first = snap().cars[0]
    save("fl_tap", get(base), at=f"#r{first.id}", hl=[f"#r{first.id} .now", f"#r{first.id} button.go"])
    post(base, {"one": f"{first.id}|lot:Manheim", "show": "check"})
    msg = f"Moved stock {first.stock} to Manheim lot. Saved with your name."
    from urllib.parse import quote
    save("fl_moved", get(base + "?msg=" + quote(msg)), top=True, hl=[".fl-flash"])
    ids = [x.id for x in F.cars(snap(), "check")][:3]
    save("fl_bulk", get(base), at=f"#r{ids[0]}", tick=[f"input[value='{x}']" for x in ids],
         hl=[f"#r{ids[0]} input[type=checkbox]", "#flbulk"])
    save("fl_else", get(base), at=f"#r{ids[0]}", open=[f"#r{ids[0]} details"],
         type={f"#r{ids[0]} input[list=flplaces]": "Keystone Collision"},
         hl=[f"#r{ids[0]} details"])
    save("fl_search", get(base + "?show=all"), top=True, type={"#flq": "camry"},
         hl=["#flq", ".fl-tabs a.on"])
    car = next(x for x in snap().cars if x.id == ids[1])
    save("fl_car", get(carp(car.stock, dan)), at="#move", hl=["#move"])
    save("fl_dash", get("/dashboard/locations/fix", MARC), desk=True, top=True, hl=[".fl-tabs", ".fl-car:first-of-type"])


def carpage_():
    joey = code("Joey")
    car = "254901"
    from jimmy import costs as C
    c0 = next(x for x in snap().cars if x.stock == car)
    C.add(j, c0, "Ben Catanese", {"kind": "Parts", "paid_by": C.CREDIT_CARD, "paid_to": "Auto Parts Plus", "amount": "64.10",
                                  "on": "2026-12-14", "note": "Wiper blades"}, receipt=(open(os.path.join(R, "jimmy", "static", "jimmy.jpg"), "rb").read(), "image/jpeg"),
          source="costs page")
    path = carp(car, joey)
    teamasks_ask = {"action": "comment", "me": joey, "text": "@Dan please take it to Keystone Collision tomorrow morning",
                    "due": "2026-12-15"}
    save("cp_top", get(path), top=True, off=0, hl=[".card:first-of-type"])
    save("cp_days", get(path), at="#h-where-the-days-went", hl=["#h-where-the-days-went ~ .card"])
    save("cp_where", get(path), at="#h-where-it-is", hl=["#h-where-it-is + .card"])
    save("cp_notes", get(path), at="[id^=h-team-notes]", type={"textarea[placeholder^='Add a note']": teamasks_ask["text"]},
         hl=["textarea[placeholder^='Add a note']"])
    save("cp_steps", get(path), at="[id^=h-recon-steps]", hl=["[id^=h-recon-steps] + .card", "[id^=h-recon-steps] ~ .card.last, [id^=h-recon-steps] + .card + .card"])
    save("cp_hist", get(path), at="#history", hl=["#history + .card"])
    d = "/dashboard" + carp(car)
    save("cp_desk", get(d, MARC), desk=True, top=True, hl=[".card:first-of-type", "details:has(> summary)"])
    save("cp_costs", get(d, MARC), desk=True, at="#costs", hl=["#costs + *"])
    save("cp_find", get("/dashboard/search?q=white+camry", MARC), desk=True, top=True, hl=["form.srch", "main a[href*='/car/']"])


def board_():
    save("b_top", get("/dashboard", MARC), desk=True, top=True, hl=[".k", "form.srch"])
    save("b_loc", get("/dashboard", MARC), desk=True, top=True, hl=["a.tag[href*='loc=Manheim']", ".k"])
    save("b_cols", get("/dashboard", MARC), desk=True, at=".cols-h", hl=[".col-h", ".col-m.att"])
    save("b_card", get("/dashboard", MARC), desk=True, at=".cols-h", hl=["a.ccard", "a.ccard .tags"])
    save("b_more", get("/dashboard", MARC), desk=True, at="#waiting", hl=["#waiting"])
    joey = code("Joey")
    save("b_phone", get(f"/t/{joey}/board"), top=True, off=0, hl=[".k", "a.ccard"])


def mylist_():
    dan = code("Dan Driver")
    base = f"/t/{dan}"
    H = "#h-do-these-in-order-top-first"
    save("m_top", get(base), top=True, off=0, hl=["body > div:first-child, header", "form[role=search], form.srch"])
    save("m_next", get(base), top=True, off=0, hl=[".next, .donext, div:has(> .lbl)"])
    save("m_order", get(base), at=H, off=60, hl=[H, f"{H} ~ .card"])
    save("m_item", get(base), at=f"{H} ~ .card", off=60,
         type={f"{H} ~ .card textarea": "Yes, I'll take it Thursday morning with the others"},
         hl=[f"{H} ~ .card textarea"])
    save("m_moves", get(base), at=f"{H} ~ .card ~ .card", off=60,
         hl=[f"{H} ~ .card ~ .card button", f"{H} ~ .card ~ .card .why"])
    save("m_ask", get(base), at="details.card:not(#help)", off=200, open=["details.card:not(#help)"],
         hl=["details.card:not(#help)"])
    save("m_help", get(base), at="#help", off=200, open=["#help"], hl=["#help"])
    save("m_links", get(base), at="a[href$='/locations']", off=300, hl=["a[href$='/locations']", "a[href*='/auction']"])


def auction_():
    A_ = "/dashboard/auction"
    save("a_top", get(A_, MARC), desk=True, top=True, hl=["a[href*='videos.csv']"])
    save("a_cols", get(A_, MARC), desk=True, top=True, hl=["table tr:first-child", "table tr:nth-child(2)"])
    save("a_ready", get(A_, MARC), desk=True, top=True, hl=["table tr:nth-child(2) td:nth-child(9)", "table tr:nth-child(2) td:nth-child(12)"])
    save("a_notready", get(A_, MARC), desk=True, at="table tr:nth-child(4)", hl=["table tr:nth-child(4) td:nth-child(9)", "table tr:nth-child(4) td:nth-child(10)"])
    save("a_print", get(A_, MARC), desk=True, top=True, hl=["button.print"])
    dan = code("Dan Driver")
    save("a_link", get(f"/t/{dan}"), at="a[href*='/auction']", off=300, hl=["a[href*='/auction']"])
    save("a_phone", get(f"/t/{dan}/auction"), top=True, off=0, hl=["table tr:nth-child(2), .acar"])


def people_():
    P = "/dashboard/people"

    def page(path=P):
        h = get(path, MARC)
        return re.sub(r"<div class=n>([A-Za-z]+)", lambda m: f"<div class=n id=p-{m.group(1).lower()}>{m.group(1)}", h)
    save("pe_top", page(), desk=True, top=True, hl=["details[open] summary, details:first-of-type summary", "table.sm tr:nth-child(3)"])
    save("pe_roles", page(), desk=True, at="table.sm", hl=["table.sm tr:nth-child(4)", "table.sm tr:nth-child(4) td:nth-child(3)"])
    save("pe_filter", page(), desk=True, at="#filter", off=120, hl=["#filter", ".goal"])
    save("pe_card", page(), desk=True, at="#p-joey", off=60, hl=["div:has(> #p-joey)", "div:has(> #p-joey) .chips"])
    save("pe_edit", page(), desk=True, at="#p-joey", off=60, open=["div:has(> #p-joey) details"],
         hl=["div:has(> #p-joey) form.ctf .cg", "div:has(> #p-joey) table.rt"])
    save("pe_consent", page(), desk=True, at="#p-dan", off=60, hl=["div:has(> #p-dan) .ct:nth-of-type(2), div:has(> #p-dan) .cbadge",
                                                                   "div:has(> #p-dan) button"])
    save("pe_add", page(), desk=True, at="details.addp", off=60, open=["details.addp"], hl=["details.addp"])
    save("pe_locs", page(), desk=True, at="h3", off=60, open=["details"], hl=["form:has(input[value=roles_locations])", "form:has(input[value=roles_dept_types])"])


print(WHICH, {"auction": auction_, "people": people_, "dump": dump, "fixloc": fixloc, "carpage": carpage_, "board": board_, "mylist": mylist_}[WHICH]())
json.dump(plan, open("plan.json", "w"), indent=1)
print("shots:", list(plan))
