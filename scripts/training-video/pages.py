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
    html = re.sub(r"<h3( [^>]*)?>([^<]+)", lambda m: f"<h3 id=h-{re.sub(r'[^a-z]+', '-', m.group(2).lower()).strip('-')}"
                  f"{m.group(1) or ''}>{m.group(2)}", html)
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


def money_sample():
    """Purchase prices and MMRs (Underwater), incoming and sale CRs (CR drops), and a Manheim sales file plus a
    NextGear inventory file (Auction & NextGear), all made up."""
    import io

    import openpyxl

    from jimmy import crdrop, statements
    cars = {x.stock: x for x in j.k.cars}
    PRICE = {"254901": (14200, 13100), "254902": (16900, 17800), "254903": (12400, 11650), "254904": (21800, 22900),
             "254905": (15300, 15900), "254906": (9800, 8900), "254907": (11900, 12600), "254908": (13600, 14100),
             "254909": (18200, 18900), "254910": (10400, 11200), "254911": (8600, 9400), "254912": (17900, 18600)}
    for st, (price, mmr) in PRICE.items():
        if st in cars:
            cars[st].purchase_price, cars[st].mmr = float(price), float(mmr)
    CR = {"254911": ("4.2", "3.6"), "254912": ("3.9", "3.1"), "254905": ("4.0", "")}
    for st, (inc, sale) in CR.items():
        if st in cars:
            cars[st].purchase = {**(cars[st].purchase or {}), "cr_score": inc, **({"cr_sale": sale} if sale else {})}
    for x in snap().cars:
        crdrop.check(j, snap(), x, tell=False)
    head = ["VIN", "Year", "Make", "Model", "Trim", "Sale Date", "Lane", "Run", "Channel", "Title Status", "PSI Status",
            "Arbitration Status", "Buyer Dealership", "Buyer Contact Name", "Sale Price", "Sell Fee",
            "Sale Invoice Balance", "Other Charges", "Other Charges Balance", "Total Vehicle Balance",
            "Sale Invoice Status", "Sale Invoice Paid Date", "Exterior Color", "Interior Color", "Odometer", "Odometer Unit",
            "Facilitating Location", "Seller Name", "Pickup Location Address1", "Pickup Location City",
            "Pickup Location State", "Pickup Location Zip Code"]
    more = ["Gray", "Black", "52000", "mi", "Sample Auction", "Glenside Auto Sales", "100 Sample Road", "Manheim", "PA", "17545"]
    import csv
    b = io.StringIO()
    w_ = csv.writer(b)
    w_.writerow(head)
    sold = [("254911", "2017", "Ford", "Fusion", "SE", "9400", "Lakeside Motors", "Paid", "12/16/2026"),
            ("254912", "2019", "Mazda", "CX-5", "Touring", "18350", "Valley Auto Group", "Unpaid", "")]
    for st, y, mk, md, tr, price, buyer, inv, paid in sold:
        bal = "0" if inv == "Paid" else price
        w_.writerow([cars[st].vin, y, mk, md, tr, "2026/12/11 11:20:00 AM", "4", "112", "In-Lane", "Received",
                     "", "", buyer, "(sample)", price, "245", bal, "0", "0", bal, inv, paid, *more])
    # sold the week before, but the buyer gave it back: two sales on the car's Manheim sales report (Marc, Dec 22)
    w_.writerow([cars["254912"].vin, "2019", "Mazda", "CX-5", "Touring", "2026/12/04 10:05:00 AM", "4", "98", "In-Lane",
                 "Received", "", "Buyer withdrew", "Lakeside Motors", "(sample)", "18900", "245", "0", "0", "0", "0", "Paid", "",
                 *more])
    print(statements.upload(j, snap(), "Ben Catanese", "Sales.csv", b.getvalue().encode()))
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Exportable Inventory"
    for r in (["Exportable Inventory"], ["Date Run:  12/14/2026 07:40 AM            Floorplan Status - Approved  "],
              ["Disclaimer**"], [], ["000000 - Glenside Auto Sales"],
              ["Flooring Date", "Days on Floor", "Last Paid", "Floorplan Status", "Vehicle Status", "Vehicle Description",
               "Odometer", "VIN", "Stock #", "Title Status", "Due Date", "Source", "Principal + One Day Loan", "Fee",
               "Interest ", "Collateral Protection", "Other", "Total"]):
        ws.append(r)
    for st, desc, fl, days, prin in (("254904", "2017 Chevrolet Malibu", "11/30/2026", 14, 21800.0),
                                     ("254909", "2019 Subaru Outback", "12/02/2026", 12, 18200.0),
                                     ("254912", "2019 Mazda CX-5", "12/01/2026", 13, 17900.0)):
        if st in cars:
            ws.append([fl, days, "", "Approved", "In Stock", desc, 52000.0, cars[st].vin, st, "Auction", "01/29/2027",
                       "Manheim Pennsylvania", prin, 40.0, round(prin * 0.0003 * days, 2), 0.0, 0.0,
                       round(prin + 40 + prin * 0.0003 * days, 2)])
    b2 = io.BytesIO()
    wb.save(b2)
    print(statements.upload(j, snap(), "Ben Catanese", "Exportable Inventory.xlsx", b2.getvalue()))


def dump():
    """Every page of the sample, full length, to look at before writing a video."""
    if os.environ.get("MONEY"):
        money_sample()
    dan = code("Dan Driver")
    save("x_mylist", get(f"/t/{dan}"))
    save("x_fixloc", get(f"/t/{dan}/locations"))
    save("x_car", get(carp("254902", dan)))
    save("x_dcar", get("/dashboard" + carp("254902"), MARC), desk=True, top=True)
    save("x_board", get("/dashboard", MARC), desk=True, top=True)
    for pg in os.environ.get("PAGES", "auction costs bills people").split():
        h = get("/dashboard/" + pg, MARC)
        save("y_" + pg.replace("/", "_"), h, desk=True, top=True)
        open(f"html/full_{pg.replace('/', '_')}.html", "w").write(h)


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
    # or by text (PR 160): the reply is the real one from fixloc.text_move
    from jimmy.ask_mock import phone_html
    s0 = snap(); dan_p = next(x for x in s0.team if x.name == "Dan Driver")
    ask = f"Move {next(x for x in s0.cars if x.id == ids[2]).stock} to Keystone Collision"
    got = F.text_move(j, s0, dan_p, ask)
    save("fl_text", phone_html(j, [("me", ask), ("them", f"Jimmy at Glenside Auto Sales: {got}")], "Text message"), top=True)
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
    save("cp_status", get("/dashboard" + carp(car), MARC), desk=True, at="#status", off=70, hl=["#status + .card"])
    save("cp_top", get(path), at="#h-details", hl=["#h-details + .card"])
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


def pendingsold_():
    """Status on the car page, then Office > Pending & sold with made-up sales (jimmy/carstatus.py, Dec 22)."""
    from datetime import date, timedelta

    from jimmy import carstatus as CS, dealjacket
    CS.followers = lambda j_, s: [s.person("Joey")]  # a made-up person on film, whoever has the role
    today = j.today()
    ago = lambda n: today - timedelta(days=n)  # noqa: E731
    marc = next(p for p in snap().team if p.email == MARC)
    stock = [x for x in j.k.cars if x.status == "IN STOCK" and x.stock]
    a, pend, retail, sold, fell = stock[:5]
    d = "/dashboard" + carp(a.stock)

    def mark(car, new, n=0, **f):
        x = snap().car(car.id)
        print(car.stock, CS.car_act(j, x, marc, {"status": new, "sold_date": ago(n).isoformat(), "sold_price": "9200", **f}))
        with j.db.engine.begin() as cn:  # marked n days ago
            cn.execute(CS.log.update().where(CS.log.c.car_id == car.id).values(ts=j.now() - timedelta(days=n)))
    save("ps_status", get(d, MARC), desk=True, at="#status", off=70, hl=["#status + .card .seg"])
    save("ps_sold", get(d, MARC), desk=True, at="#status", off=70, js="document.getElementById('stsold').click()",
         type={"#status + .card input[name=sold_date]": today.isoformat(), "#status + .card input[name=sold_price]": "12,500"},
         select={"#status + .card select[name=how]": "Retail"}, hl=[".soldf"])
    save("ps_needs", get(d, MARC), desk=True, at="#status", off=70,
         js="document.getElementById('stsold').click();document.querySelector('.soldf .marksold').click()", hl=["#soldno"])
    save("ps_void", get(d, MARC), desk=True, at="#status", off=70, js="document.getElementById('stvoid').click()",
         type={".voidf input[name=note]": "Arbitrated back to the seller, void on NextGear"}, hl=[".voidf"])
    mark(pend, "PENDING", 8)
    mark(retail, "SOLD", 9, how="Retail", note="Sold to a local buyer")
    mark(sold, "SOLD", 11, how="Auction")
    mark(fell, "SOLD", 3, how="Auction")
    csv = "Stock Number,VIN,Sold Price,Sold Date,Owed\n" + "".join(
        f"{x.stock},{x.vin},{p},{ago(n):%m/%d/%Y},{o}\n" for x, p, n, o in ((sold, 9200, 11, 8940), (fell, 14100, 3, 13795)))
    dealjacket.import_kintone(j, snap(), "Bea Billing", "owed.csv", csv.encode())
    P = "/dashboard/pendingsold"

    def pick(car):
        return f".pc:has(input[value='{car.vin}'])"
    r = c.get(P + "?show=sold&msg=" + f"Stock {retail.stock} is now Sold. Kintone is updated. It left the board and stays on the "
              "Pending %26 sold list until it's paid and the title is in.")
    save("ps_kin", clean(r.text), desk=True, top=True, hl=[".ps .flash", pick(retail)])
    save("ps_top", get(P + "?show=all", MARC), desk=True, top=True, hl=[".ps .bk"])
    save("ps_card", get(P + "?show=all", MARC), desk=True, at=pick(retail), off=200, hl=[pick(retail)])
    save("ps_todo", get(f"/t/{code('Joey')}"), at="a[href='/dashboard/pendingsold']", off=330, hl=["a[href='/dashboard/pendingsold']"])
    save("ps_bulk", get(P, MARC), desk=True, at=pick(pend), off=200, tick=[f"input[value='{pend.vin}'][name=vins]"],
         type={"#bulk input[name=note]": "Buyer's bank is sending the check Friday"}, hl=[pick(pend), "#bulk"])
    fin = f"{pick(retail)} details:has(button[value=close])"
    save("ps_done", get(P, MARC), desk=True, at=pick(retail), off=200, open=[fin],
         type={f"{fin} input[name=note]": "Paid by check, bill of sale in the deal jacket"}, hl=[fin])
    back = f"{pick(fell)} details:has(input[value='IN STOCK'])"
    save("ps_back", get(P + "?show=sold", MARC), desk=True, at=pick(fell), off=200, open=[back], hl=[back])


def board_():
    seed_pulls()  # the Pulled from this week's run tile and card (PR 169)
    save("b_top", get("/dashboard", MARC), desk=True, top=True, hl=[".k", "form.srch"])
    save("b_loc", get("/dashboard", MARC), desk=True, top=True, hl=["a.tag[href*='loc=Manheim']", ".k"])
    save("b_cols", get("/dashboard", MARC), desk=True, at=".cols-h", hl=[".col-h", ".col-m.att"])
    save("b_card", get("/dashboard", MARC), desk=True, at=".cols-h", hl=["a.ccard", "a.ccard .tags"])
    save("b_pulled", get("/dashboard", MARC), desk=True, at="#pulled", off=160, hl=[".pr-tile", "#pulled", ".pr-flags"])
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
    """The run list: the cars, then (Dec 23) reordering, Change date, and moving the cars that didn't sell."""
    from datetime import date

    from jimmy import auction as AU, nosale, runmove, runorder

    class RunNo:  # the sample Kintone's Run # field (runnum.code finds it by name)
        names, form_codes, codes = {"Run_No": "Run #"}, ["Run_No"], []

        def labels(self):
            return self.names

    A_, sale = "/dashboard/auction", date(2026, 12, 18)
    j.kintone_raw = RunNo()
    cars = AU.cars_for(snap(), sale)
    j.k.set_run_numbers("Run_No", {x.id: str(i) for i, x in enumerate(cars, 1)})
    row = "tr[data-ro='{}']".format
    pg = get(A_, MARC)
    save("a_top", pg, desk=True, top=True, hl=["a[href*='videos.csv']"])
    save("a_cols", pg, desk=True, top=True, hl=["tr:has(+ tr[data-ro])", "tr[data-ro]"])
    ready = next(x for x in cars if not x.open_steps())
    todo_ = next(x for x in cars if x.open_steps())
    save("a_ready", pg, desk=True, at=row(ready.id), off=300, hl=[row(ready.id)])
    save("a_notready", pg, desk=True, at=row(todo_.id), off=300, hl=[row(todo_.id)])
    a, b_ = cars[4], cars[1]
    drag = ("(()=>{window.scrollTo(0,%d);const h=document.querySelector(\"%s .rog\"),t=document.querySelector(\"%s\").getBoundingClientRect(),"
            "r=h.getBoundingClientRect(),o=(n,y)=>h.dispatchEvent(new PointerEvent(n,{bubbles:true,cancelable:true,button:0,pointerId:1,"
            "clientX:r.left+9,clientY:y}));o('pointerdown',r.top+9);o('pointermove',r.top-9);o('pointermove',t.top+5)})()" % (430, row(a.id), row(b_.id)))
    save("a_drag", pg, desk=True, js=drag, hl=[f"{row(a.id)} .rog", ".rotip"])
    save("a_type", pg, desk=True, at=".robar", off=90, type={f"{row(a.id)} .ron input": "2"}, hl=[f"{row(a.id)} .ron input", ".robar"])
    r = runorder.act(j, snap(), sale, {"car": a.id, "pos": "2"}, "Marc")
    assert r["ok"], r
    say = "(()=>{const m=document.querySelector('.romsg');m.hidden=false;m.textContent=%s;const b=document.createElement('button');b.textContent='Undo';m.appendChild(b)})()"
    save("a_undo", get(A_, MARC), desk=True, at=".robar", off=90, js=say % json.dumps(r["msg"]), hl=[row(a.id), ".romsg"])
    late = todo_ if todo_ is not a else next(x for x in cars if x.open_steps() and x is not a)
    to, note = runmove.sales(j, sale)[2], "Waiting on the title"
    save("a_date", get(A_, MARC), desk=True, js=f"document.querySelector(\"{row(late.id)} .rmb\").click()",
         select={"dialog.rmd select[name=to]": to.isoformat()}, type={"dialog.rmd textarea": note}, hl=["dialog.rmd"])
    r = runmove.move(j, snap(), {"car": late.id, "sale": sale.isoformat(), "to": to.isoformat(), "note": note}, "Marc")
    assert r["ok"], r
    save("a_moved", get(f"{A_}?sale={to.isoformat()}", MARC), desk=True, at=row(late.id), off=300, hl=[row(late.id)])
    save("a_print", get(A_, MARC), desk=True, top=True, hl=["button.print"])
    dan = code("Dan Driver")
    save("a_link", get(f"/t/{dan}"), top=True, off=0, hl=["a[href$='/auction']"])
    save("a_phone", get(f"/t/{dan}/auction"), top=True, off=0, hl=["table tr:nth-child(2), .acar"])
    keep["at"](18, 17)  # the sale is over
    left = nosale.cars_for(j, snap(), sale)
    sold = left[0]
    save("a_nsline", get(A_, MARC), desk=True, top=True, hl=["p:has(> a[href$='/auction/nosale'])"])
    N_ = A_ + "/nosale"
    pg = get(N_, MARC)
    save("a_nslist", pg, desk=True, at="#nsf", off=230, js=f"document.querySelector(\"input[name=cars][value='{sold.id}']\").click()",
         hl=[f"tr:has(input[value='{sold.id}'])"])
    save("a_nsgo", pg, desk=True, at="#nsf .go", off=600, js=f"document.querySelector(\"input[name=cars][value='{sold.id}']\").click()",
         hl=["#nsf select[name=to]", "#nsf .go"])
    msg = nosale.move(j, snap(), sale, runmove.sales(j, sale)[0], [x.id for x in left[1:]], "No-sale 12/18", "Marc")
    assert not msg, msg
    save("a_nsdone", get(N_, MARC), desk=True, top=True, hl=[".nt > .card"])


def registerlist_():
    """Friday's run on Tuesday 12/15: Run #s, colors, miles and CRs filled in, and one car pulled."""
    from datetime import date

    from jimmy import auction as AU, pulled as PR

    class RunNo:  # the sample Kintone's Run # field (runnum.code finds it by name)
        names, form_codes, codes = {"Run_No": "Run #"}, ["Run_No"], []

        def labels(self):
            return self.names

    R_, sale = "/dashboard/auction/register", date(2026, 12, 18)
    keep["at"](15, 10)
    j.kintone_raw = RunNo()
    ids = [x.id for x in AU.cars_for(snap(), sale)]
    j.k.set_run_numbers("Run_No", {x: str(i) for i, x in enumerate(ids, 1)})
    colors = ["Silver", "Black", "White", "Blue", "Gray", "Red"]
    for i, x in enumerate(ids):
        car = next(z for z in j.k.cars if z.id == x)
        car.color, car.miles = car.color or colors[i % 6], car.miles or 41250 + 7311 * i
        car.purchase = {**(car.purchase or {}), **({} if i % 5 == 3 else
                        {"run_cr": str(round(4.1 + i % 7 / 10, 1)), "run_cr_date": f"2026-12-{8 + i % 6:02d}"})}
    s0 = snap()
    PR.pull(j, s0, s0.car(ids[-1]), sale, "Mechanical problem", "", "Marc", "by hand")
    pg = get(R_, MARC)
    save("rl_top", pg, desk=True, top=True, hl=["main > .card:has(.btn)"])
    save("rl_cols", pg, desk=True, at=".tw", off=120, hl=[".tw table"])
    save("rl_list", pg, desk=True, top=True, hl=["main a[href*='/dashboard/auction?sale']"])
    save("rl_pulled", pg, desk=True, at="main > .card:has(li)", off=260, hl=["main > .card:has(li)"])
    save("rl_get", pg, desk=True, top=True, hl=["a[href*='register.xlsx']"])


def accrual_():
    """Tuesday 12/15, one car with no purchase price, and November's list kept."""
    from datetime import date

    from jimmy import accrual as AC
    money_sample()
    A_ = "/dashboard/accrual"
    for x in j.k.cars[5:7]:
        x.status = "PENDING"
    for i, x in enumerate(j.k.cars):
        x.color, x.miles, x.source = x.color or ["Silver", "Black", "White", "Blue"][i % 4], x.miles or 41250 + 7311 * i, x.source or "Sample Auction"
        x.total_recon_cost = 37.5 + 212.25 * (i % 6)
        x.purchase_price = x.purchase_price or 9400.0 + 650 * i
        x.purchase = {**(x.purchase or {}), **({"date_we_paid": "2026-12-04"} if i % 4 == 3 else {"floored_date": "2026-12-03"}),
                      "run_cr_date": f"2026-12-{8 + i % 6:02d}", "checkin_date": f"2026-12-{4 + i % 5:02d}"}
    nov = [{**r, "in_stock": f"2026-11-{27 - i:02d}", "floored": r["floored"] and f"2026-11-{27 - i:02d}",
            "paid": r["paid"] and f"2026-11-{27 - i:02d}", "checkin": f"2026-11-{29 - i:02d}", "cr_date": "", "run": "2026-12-04"}
           for i, r in enumerate(AC.build(j, snap()).rows[3:])]
    for r in nov:
        r["days"] = 30 - int(r["in_stock"][-2:])
    AC.keep(j, AC.Accrual(date(2026, 11, 30), nov, date(2026, 11, 30)))
    next(x for x in j.k.cars if x.stock == "254903").purchase_price = None
    pg = get(A_, MARC)
    save("ac_top", pg, desk=True, top=True, hl=["main > .card table"])
    save("ac_noprice", pg, desk=True, top=True, hl=["main > .card p:has(b):nth-of-type(2)"])
    save("ac_cols", pg, desk=True, at=".tw", off=120, hl=[".tw table"])
    save("ac_get", pg, desk=True, top=True, hl=["a[href*='accrual.csv']"])
    save("ac_month", get(A_ + "?month=2026-11", MARC), desk=True, at="main > p.noprint:last-of-type", off=300, hl=["main > p.noprint:last-of-type"])


def notthere_():
    """Friday's run on Thursday: some cars at the auction, one on a truck, some ready on our lots, some in recon."""
    from jimmy import pulled as PR
    from jimmy.models import LOC_AUCTION, LOC_TRANSIT
    N_, sale = "/dashboard/auction/missing", PR.current_sale(j)
    cars = [x for x in j.k.cars if x.status == "IN STOCK"]
    for x in cars:
        x.target_sale = sale
        if (x.current_location or "Unknown") == "Unknown":
            x.current_location, x.location_type = "Manheim lot", "Lot"
        x.location_since, x.location_source = j.now(), "driver Dan Driver"
    done = [x for x in cars if x.steps and not x.open_steps()]
    for x in cars:  # enough finished cars to fill the page
        if len(done) >= 7:
            break
        if x not in done and x.steps:
            for s in x.steps:
                s.status = "Done"
            x.current_location, x.location_type = ("Wyandotte Road lot" if len(done) % 2 else "Manheim lot"), "Lot"
            done.append(x)
    for x in done[:2]:
        x.current_location, x.location_type = j.cfg.auction_location, LOC_AUCTION
    done[2].current_location, done[2].location_type = f"In transit to {j.cfg.auction_location}", LOC_TRANSIT
    save("nt_top", get(N_, MARC), desk=True, top=True, hl=[".nt .hero"])
    save("nt_why", get(N_, MARC), desk=True, at=".nt .tiles", off=80, hl=[".nt .tiles", ".nt .where"])
    save("nt_ready", get(N_, MARC), desk=True, at="#nt-ready", off=80, hl=["#nt-ready table"])
    save("nt_work", get(N_, MARC), desk=True, at="#nt-work", off=80, hl=["#nt-work table"])
    n = iter(range(99))
    ticked = re.sub(r"<input type=checkbox name=cars", lambda m: m.group(0) + (" checked" if next(n) < 2 else ""), get(N_, MARC))
    save("nt_mark", ticked, desk=True, at="#nt-ready", off=80, hl=["#nt-ready tr:nth-child(2) button", "#ntbulk button"])
    save("nt_phone", get(f"/t/{code('Dan Driver')}"), at="a[href*='/auction/missing']", off=300, hl=["a[href*='/auction/missing']"])


def tofinish_():
    """Cars with no confirmed location, no run date, or a check waiting."""
    F_ = "/dashboard/tofinish"
    cars = [x for x in j.k.cars if x.status == "IN STOCK"]
    for i, x in enumerate(cars):
        x.current_location, x.location_type = ("Manheim lot", "Wyandotte Road lot")[i % 2], "Lot"
        x.location_source, x.location_since = "Kintone import", None
        if i % 3 == 0:
            x.target_sale = None
        if i % 4 == 1:
            x.steps, x.checkin_inspection = [], "Done"
    from jimmy import tofinish as TF
    rows = TF.missing(j, snap())[1]
    first = next(x.id for x, n in rows if {"loc", "run"} <= set(n))
    fin = next(x.id for x, n in rows if "final" in n)
    save("tf_top", get(F_, MARC), desk=True, top=True, hl=[".tf .hero"])
    save("tf_tabs", get(F_, MARC), desk=True, at=".fl-tabs", off=120, hl=[".fl-tabs"])
    dan, ben = code("Dan Driver"), code("Ben Catanese")
    save("tf_loc", get(f"/t/{dan}/tofinish?show=loc"), at=f"#r{first}", off=230, hl=[f"#r{first} .row:nth-of-type(2)"])
    save("tf_date", get(f"/t/{ben}/tofinish?show=run"), at=f"#r{first}", off=230, hl=[f"#r{first} .row:has(select)"])
    ids = re.findall(r"id='r([^']+)'", get(f"/t/{ben}/tofinish?show=run"))[:2]
    save("tf_bulk", get(f"/t/{ben}/tofinish?show=run"), at=f"#r{ids[0]}", off=230, tick=[f"input[value='{x}']" for x in ids],
         hl=[f"#r{ids[0]} input[type=checkbox]", "#flbulk"])
    save("tf_final", get(f"/t/{ben}/tofinish?show=final"), at=f"#r{fin} a.go", off=400, hl=[f"#r{fin} .row:has(a.go)"])
    save("tf_phone", get(f"/t/{dan}"), at="a[href$='/tofinish']", off=300, hl=["p:has(> a[href$='/tofinish'])"])


def inventory_():
    """Every sample car with made-up buyers, sellers and prices; three saved views; a manager and a phone."""
    from jimmy import inventory as IV
    money_sample()
    I_ = "/dashboard/inventory"
    who, where = ["Ben Darrah", "Rob Sample", "Kim Buyer"], ["JL Freed", "Manheim PA", "Trade-in", "Harrisburg Auto Auction"]
    for i, x in enumerate(j.k.cars):
        x.buyer, x.source = who[i % 3], where[i % 4]
        x.purchase_price = x.purchase_price or 9900.0 + 850 * (i % 9)
        x.miles = x.miles or 41000 + 7300 * (i % 8)
        if (x.current_location or "Unknown") == "Unknown":
            x.current_location = ["Manheim lot", "Wyandotte Road lot", "Sample Body Shop"][i % 3]
        x.details = {**(x.details or {}), "Trim": ["SE", "Touring", "LT"][i % 3], "Keys": str(1 + i % 2), "Drivetrain": ["AWD", "FWD"][i % 2],
                     "Light": ["Green", "Red", "Green"][i % 3], "Last_Service_Date": f"2026-0{1 + i % 9}-14", "Carfax_Notes": "One owner"}
    for x in [x for x in j.k.cars if x.status == "IN STOCK"][3:12:4]:
        x.status = "PENDING"

    def make(who_, name, cols, sort, hide=0):
        with j.db.engine.begin() as c:
            return c.execute(IV.insert(IV.views_t).values(ts=j.now(), name=name, cols=json.dumps(cols), sort=sort, dir="desc",
                             hide_pending=hide, by=who_, status="active")).inserted_primary_key[0]
    make("Ben Catanese", "Buyers", ["buyer", "source", "year", "make", "model", "price", "days"], "buyer")
    save("in_top", get(I_, MARC), desk=True, top=True, hl=[".iv .tw"])
    save("in_sort", get(I_ + "?sort=price&dir=desc", MARC), desk=True, top=True, hl=["th[data-k=price]"])
    save("in_hide", get(I_, MARC), desk=True, top=True, tick=["#ivh"], hl=["label:has(#ivh)"])
    save("in_pick", get(I_, MARC), desk=True, at="#fields", off=70, open=["#fields"], hl=["#ivq", ".pick fieldset:nth-of-type(2)"])
    cols = ["year", "make", "model", "miles", "location", "step", "days", "price"]
    q = "?" + "&".join("c=" + k for k in cols)
    save("in_save", get(I_ + q, MARC), desk=True, at=".do", off=560, open=["#fields"], type={".do input[name=name]": "Miles and step"},
         hl=[".do"])
    mid = make("Marc Rubino", "Miles and step", cols, "miles", 1)
    save("in_view", get(f"{I_}?view={mid}", MARC), desk=True, top=True, hl=[".views"])
    mgr = next(p for p in snap().team if (p.role or "").lower() == "manager")
    save("in_mgr", get(f"{I_}?view={mid}", mgr.email), desk=True, top=True, hl=[".iv > p.muted"])
    save("in_car", get(I_, MARC), desk=True, top=True, hl=["#ivt tbody tr:nth-of-type(3)"])
    save("in_phone", get(I_, MARC), at=".iv .bar", off=130, hl=[".iv .bar"])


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


def card(h):
    """The card (or box) a heading id sits in."""
    return f"*:has(> #h-{h})"


def home_():
    money_sample()
    H = "/dashboard/home"
    T = ".tiles .tile:nth-child({})".format
    save("o_top", get(H, MARC), desk=True, top=True, hl=[T(1)])
    save("o_tiles", get(H, MARC), desk=True, top=True, hl=[T(2), T(3)])
    save("o_money", get(H, MARC), desk=True, top=True, hl=[T(4), T(5), T(6)])
    save("o_speed", get(H, MARC), desk=True, top=True, hl=[T(7), T(8)])
    save("o_chart", get(H, MARC), desk=True, at="#h-days-from-purchase-to-sale-by-week", off=80,
         hl=[card("days-from-purchase-to-sale-by-week")])
    save("o_stage", get(H, MARC), desk=True, at="#h-cars-in-recon-by-stage", off=80,
         hl=[card("cars-in-recon-by-stage"), card("next-sale-fri")])
    save("o_hold", get(H, MARC), desk=True, at="#h-holding-cost-to-date", off=80,
         hl=[card("holding-cost-to-date"), card("recon-spend-and-approvals")])
    save("o_approve", get(H, MARC), desk=True, at="#h-approval-speed-last-days", off=80,
         hl=[card("approval-speed-last-days")])
    save("o_people", get(H, MARC), desk=True, at="#h-vendors-last-days", off=80,
         hl=[card("vendors-last-days"), card("team-open-items-by-person")])
    save("o_goals", get(H, MARC), desk=True, at="#h-weekly-partner-scorecard", off=80,
         hl=[card("weekly-partner-scorecard"), card("goals")])


def map_():
    M = "/dashboard/map"
    save("mp_top", get(M, MARC), desk=True, top=True, wait=4000, hl=["#map"])
    save("mp_all", get(M, MARC), desk=True, top=True, wait=4000, js="document.getElementById('allv').click()",
         hl=["#allv", "#map"])
    save("mp_bar", get(M, MARC), desk=True, top=True, wait=4000, hl=[".bar label:nth-of-type(1)", ".bar .legend"])
    save("mp_pin", get(M, MARC), desk=True, top=True, wait=4000,
         js="document.querySelectorAll('.leaflet-marker-icon')[0].click()", hl=[".leaflet-popup"])
    save("mp_off", get(M, MARC), desk=True, top=True, wait=4000, hl=[".bar label:nth-of-type(4)", "#f_status"])
    save("mp_side", get(M, MARC), desk=True, at="#side", off=420, wait=4000, hl=["#side"])


def underwater_():
    money_sample()
    U = "/dashboard/underwater"
    save("u_top", get(U, MARC), desk=True, top=True, hl=["main > p:first-of-type, main .card:first-of-type"])
    save("u_under", get(U, MARC), desk=True, at="#h-underwater", off=80,
         hl=[card("underwater") + " tr:nth-child(2)", card("underwater") + " tr:nth-child(2) td:last-child"])
    save("u_above", get(U, MARC), desk=True, at="#h-above-water", off=80, hl=[card("above-water")])
    save("u_cant", get(U, MARC), desk=True, at="#h-can-t-tell-yet", off=80, hl=[card("can-t-tell-yet")])
    save("u_enter", get(U, MARC), desk=True, at="#h-enter-mmrs-at-purchase", off=80,
         type={"textarea": "254913, 13900\n254914, 15250"}, hl=[card("enter-mmrs-at-purchase")])


def crdrops_():
    money_sample()
    C = "/dashboard/crdrops"
    save("cr_top", get(C, MARC), desk=True, top=True, hl=["main .card:first-of-type"])
    save("cr_open", get(C, MARC), desk=True, at="#h-open", off=80, hl=[card("open") + " details:first-of-type summary"])
    save("cr_work", get(C, MARC), desk=True, at="#h-open", off=80,
         type={card("open") + " textarea": "Called the auction, sent before photos of the bumper."},
         hl=[card("open") + " select", card("open") + " textarea"])
    save("cr_type", get(C, MARC), desk=True, at="#h-type-a-sale-cr", off=200,
         hl=[card("type-a-sale-cr")])
    save("cr_car", get(carp("254912", code("Rob Florig"))), at="#crdrop", off=150,
         hl=["#crdrop + .card, #crdrop ~ .card"])


def seed_crs():
    """Kintone CRs for the sample cars: some good, some missing, old or marked FIX, and one that ran and didn't sell."""
    from datetime import timedelta

    from jimmy import pulled as PR
    from jimmy.models import LOC_LOT
    today, sale = j.today(), PR.current_sale(j)
    nxt = j.friday_for(sale + timedelta(days=1))
    PLAN = [("4.7", 2, ""), ("", None, ""), ("4.6", 9, ""), ("3.8", 3, "FIX-CR"), ("4.9", 1, ""), ("4.4", 41, ""),
            ("4.5", 5, "NEW CR"), ("", None, ""), ("4.8", 6, ""), ("4.2", 12, "BW-RSTK"), ("3.4", 4, "")]
    cars = [x for x in j.k.cars if x.status == "IN STOCK"]
    for i, x in enumerate(cars):
        cr, days, note = PLAN[i % len(PLAN)]
        x.purchase = {k: v for k, v in (x.purchase or {}).items() if not k.startswith("run_cr")}
        if cr:
            x.purchase.update(run_cr=cr, run_cr_date=(today - timedelta(days=days)).isoformat())
        if note:
            x.purchase["run_cr_notes"] = note
        x.purchase_date = min(x.purchase_date or today, today - timedelta(days=(days or 0) + 6))
        x.target_sale = None if i % 9 == 8 else nxt if i % 4 == 3 else sale
        if not x.current_location:
            x.current_location, x.location_type = "Main lot", LOC_LOT
    j.db.put(PR.LIST_KEY + (sale - timedelta(days=7)).isoformat(), json.dumps([cars[2].id]))  # ran last week
    return cars


def crtracker_():
    cars = seed_crs()
    C, NAV = "/dashboard/crs", "main .crt "
    opened = lambda h, n: h.replace("<details><summary>Update", "<details open><summary>Update", n)  # noqa: E731
    save("ct_top", get(C, MARC), desk=True, at=".hero", off=80, hl=[".hero", ".tiles"])
    save("ct_first", get(C, MARC), desk=True, at="#h-work-these-first", off=80, hl=[NAV + ".tw"])
    save("ct_log", opened(get(C, MARC), 1), desk=True, at="#h-work-these-first", off=80,
         type={NAV + "details[open] input[name=cr]": "4.7"}, hl=[NAV + "details[open] form"])
    save("ct_decide", opened(get(C + "/list?status=decide", MARC), 1), desk=True, at=NAV + ".tw", off=260,
         hl=[NAV + "td:nth-child(3)", NAV + "details[open] form:nth-of-type(2)"])
    save("ct_runs", get(C, MARC), desk=True, at="#h-by-run", off=80, hl=["#h-by-run ~ .run", NAV + ".two"])
    save("ct_list", get(C + "/list", MARC), desk=True, top=True, hl=[NAV + ".card:first-of-type", NAV + ".tw"])
    save("ct_car", get("/dashboard" + carp(cars[0].stock), MARC), desk=True, at="#crdrop", off=80, hl=["#crdrop + .card"])


def carreports_():
    from jimmy import carreports_mock
    cars = carreports_mock.build(j)
    from jimmy import carreports, roles, teamedits
    who = next(p for p in snap().team if p.name == "Marc Rubino")
    teamedits.add_tag(j.db, who, {**roles.tags(j, who), carreports.ROLE: [roles.ALL]})
    C, NAV = "/dashboard/carreports", "main .crp "
    save("rp_top", get(C, MARC), desk=True, top=True, hl=[NAV + ".top", NAV + ".tiles"])
    car = cars[2]  # the one with a warning light on
    save("rp_car", get("/dashboard" + carp(car.stock), MARC), desk=True, at="#purchase", off=80, hl=["#purchase + .card"])
    save("rp_form", get(carp(car.stock, code("Marc Rubino")) + "&insp=checkin#inspect"), open=["details:has(details.pi)"], at="details.pi", off=90,
         hl=["details.pi"])
    save("rp_look", get(C, MARC), desk=True, at="#look", off=80, hl=["#look .why", "#look td:last-child"])
    save("rp_wait", get(C, MARC), desk=True, at="#waiting", off=80, hl=["#waiting input[name=stock]", "#waiting button.sec"])
    save("rp_list", re.sub(r"(<div class=['\"]?card[^>]*)>(?=(?:(?!<div class=['\"]?card).)*?new cars? needs? a Carfax)", r"\1 id=rpnew>",
                           get(f"/t/{code(who.name)}"), count=1, flags=re.S), at="#rpnew", off=140, hl=["#rpnew"])
    save("rp_miss", get(C, MARC), desk=True, at="#missing", off=80, hl=["#missing tr:nth-child(2), #missing tr:nth-child(3)", "#missing td .act"])


def statements_():
    money_sample()
    S_ = "/dashboard/statements"
    save("st_top", get(S_, MARC), desk=True, top=True, hl=["main .stm:first-of-type p:first-of-type"])
    save("st_upload", get(S_, MARC), desk=True, top=True, hl=["main .stm:first-of-type form"])
    save("st_files", get(S_, MARC), desk=True, top=True, hl=["main .stm:nth-of-type(2) table"])
    save("st_car", get("/dashboard" + carp("254912"), MARC), desk=True, at="#auctionmoney", off=80,
         hl=["#auctionmoney ~ .card"])
    save("st_report", get("/dashboard" + carp("254912"), MARC), desk=True, at="#salesreport", off=80,
         open=["#salesreport"], hl=["#salesreport .scroll", "#salesreport .scroll:last-of-type tr:nth-child(-n+9)"])


def manheim_():
    """Office > Manheim payments with two made-up weeks of Manheim's Payment History."""
    import csv
    import io
    import random
    from datetime import date, timedelta

    from jimmy import paymatch
    rnd, out = random.Random(4), io.StringIO()
    w_ = csv.writer(out)
    w_.writerow(["Payment Date", "Account #", "Account Name", "Payment #", "Type of Payment", "Invoice #", "Invoice Date", "Location",
                 "VIN", "Year", "Make", "Model", "Trim", "Charges", "Credits", "Title Status"])
    cars_, n = [x for x in snap().cars if x.vin], 0
    for i in range(12):
        d = date(2026, 12, 7) + timedelta(days=i)
        for kind in rnd.choices("ddddfc", k=rnd.randint(3, 6)) if d.weekday() < 5 else ():
            n += 1
            x, on = cars_[n % len(cars_)], f"{d:%m/%d/%Y}"
            car = [x.vin, x.year, x.make, x.model, ""]
            if kind == "c":
                w_.writerow([on, j.cfg.manheim_account, "", 10500 + n, "Check Received", 111137000 + n, on, "Sample Auction", "", "", "", "", "",
                             rnd.choice(("95.00", "570.00", "245.00")), "", ""])
            elif kind == "f":
                w_.writerow([on, j.cfg.manheim_account, "", f"RCT-{n}", "Floor plan", 111157000 + n, on, "Sample Auction", *car,
                             f"{rnd.randint(9000, 24000)}.00", "", "Validated"])
            else:
                w_.writerow([on, j.cfg.manheim_account, "", 19900000 + d.day, "Deposit - ACH", 111119000 + n, on, "Sample Auction", *car, "",
                             f"-{rnd.randint(7000, 24000)}.00", "Validated"])
    print(paymatch.upload(j, snap(), "Bea Billing", "Payment_History.csv", out.getvalue().encode(), "history"))
    P_ = "/dashboard/manheim"
    save("mh_top", get(P_, MARC), desk=True, top=True, hl=["main .mh > .tiles", "a[href='/dashboard/manheim'][class*=on]"])
    save("mh_lines", get(P_, MARC), desk=True, at=".mh .tw", off=120, hl=[".mh .tw"])
    save("mh_search", get(P_ + "?q=honda", MARC), desk=True, at=".mh .find", off=100, hl=[".mh .find", ".mh .tw"])
    save("mh_days", get(P_ + "?view=days", MARC), desk=True, at=".mh .tw", off=140, hl=[".mh .tw"])
    save("mh_export", get(P_ + "?q=honda", MARC), desk=True, at=".mh .tw", off=300, hl=[".mh .lo"])
    save("mh_add", get(P_, MARC), desk=True, at="#add", off=300, hl=["#add + .card"])


def report_sample():
    """Processing locations for the cars in stock (Locations), and Ask Jimmy / Report builder runs with sample answers."""
    os.environ["JIMMY_ASK_FAKE"] = "1"
    from jimmy import askjimmy as AJ
    from jimmy import procloc
    from jimmy import reportbuilder as RB
    LOCS = ["Manheim", "Manheim", "Wyandotte Road", "Manheim", "Salem"]
    for i, x in enumerate(c_ for c_ in snap().cars if c_.status == "IN STOCK"):
        procloc.stamp(j, x, LOCS[i % len(LOCS)], "Marc Rubino", "check-in", force=True)
    s_ = snap()
    marc = s_.person("Marc Rubino")
    AJ.set_cap(j, marc, "100")
    run = AJ.ask(j, marc, "Which cars could miss Friday's sale?", "web")
    rid, _, _ = RB.create(j, s_, marc, "Every Monday at 8am, a PDF of cars in stock over 21 days with holding cost")
    return run.run_id, rid


def auctionsheet_():
    A_ = "/dashboard/auction-sheet"
    seed_pulls()  # one car on the sheet is pulled from this run
    save("as_top", get(A_, MARC), desk=True, top=True, hl=["main > .card:nth-of-type(1)"])
    save("as_cols", get(A_, MARC), desk=True, top=True, hl=["table.rt tr:first-child", "table.rt tr:nth-child(3)"])
    save("as_pulled", get(A_, MARC), desk=True, at="td:has(> b[style*='c62828'])", off=450,
         js="document.querySelector('main .tw').scrollLeft = 9999", hl=["td:has(> b[style*='c62828'])"])
    save("as_pdf", get(A_, MARC), desk=True, top=True, hl=["a.btn[href*='.pdf']", "a[href*='sale=']:not(.btn)"])
    save("as_email", get(A_, MARC), desk=True, top=True, hl=["form[action='/dashboard/auction-sheet'] button",
                                                         "main a[href*='/dashboard/settings']"])


def days_():
    D = "/dashboard/days"
    save("wd_top", get(D, MARC), desk=True, top=True, hl=["main > .card:nth-of-type(1)"])
    save("wd_avg", get(D, MARC), desk=True, at="#h-average-sold-car-last-days", off=80,
         hl=[card("average-sold-car-last-days")])
    save("wd_sold", get(D, MARC), desk=True, at="#h-each-sold-car", off=80, hl=[card("each-sold-car") + " tr:nth-child(2)"])
    save("wd_stock", get(D, MARC), desk=True, at="#h-in-stock-now", off=80,
         hl=[card("in-stock-now") + " p, " + card("in-stock-now") + " div:not(.card)", card("in-stock-now") + " tr:nth-child(2)"])


def locations_():
    report_sample()
    L = "/dashboard/locations"
    save("lo_top", get(L, MARC), desk=True, top=True, hl=["table.rt"])
    save("lo_cols", get(L, MARC), desk=True, top=True, hl=["table.rt tr:first-child", "table.rt tr:nth-child(2) td:first-child"])
    save("lo_period", get(L, MARC), desk=True, top=True, hl=[".chips"])


def usage_sample(kind, never=1, stale=1, cant=0):
    """Reports > scorecards, "Not using Jimmy" (Marc, Dec 22): most people used it today; the first with work waiting didn't."""
    from datetime import timedelta

    from jimmy import notusing
    people = snap().team if kind == "team" else snap().vendors
    busy = [p for p in people if any(t.to_do and t.group != "Updates" for t in todo.tasks_for(j, snap(), p))]
    skip = busy[:never + stale + cant]
    now = j.now()
    used = {p.name: now - timedelta(minutes=20 + 7 * i) for i, p in enumerate(people) if p not in skip}
    used.update({p.name: now - timedelta(days=6 + i) for i, p in enumerate(skip[never:never + stale])})
    sent = {p.name: now - timedelta(hours=5) for p in skip[:never + stale]}
    # the sample's own setup steps are logged under people's names and the log can't be changed, so answer from here
    notusing._latest = lambda j_, names: (used, {}, sent)
    gone = {p.name for p in skip[never + stale:]}
    for p in j.k.team + j.k.vendors:
        if p.name in gone:
            p.email, p.opted_in = "", False


def four_sample():
    """Has the car, estimate, done, invoice for the vendors on the Not using Jimmy card (jimmy/foursteps.py), with made-up counts."""
    from jimmy import foursteps, notusing
    rows = [r.person.name for r in notusing.collect(j, snap(), "vendor")[0] if r.group != notusing.IDLE]
    st = [x.stock for x in snap().cars][:5]
    T = foursteps.Thing
    counts = [[T(3, 0, [(s, False) for s in st[:3]]), T(3, 0, [(st[0], False), (st[1], True), (st[2], False)]), T(1, 0, [(st[2], False)]), T(1, 0, [(st[2], True)])],
              [T(2, 1, [(st[3], False)]), T(2, 2), T(1, 0, [(st[4], False)]), T()]]
    foursteps.collect = lambda *a: {n: dict(zip(foursteps.THINGS, t)) for n, t in zip(rows, counts)}


def vendors_():
    V = "/dashboard/vendors"
    usage_sample("vendors", cant=1)
    four_sample()
    save("v_unused", get(V, MARC), desk=True, at="#notusing", off=80, hl=["#notusing"])
    save("v_four", get(V, MARC), desk=True, at="#notusing table", off=80, hl=["#notusing table"])
    save("v_top", get(V, MARC), desk=True, top=True, hl=[".per", ".k"])
    save("v_type", get(V, MARC), desk=True, top=True, hl=["#h-mechanical", "#h-mechanical ~ table tr:nth-child(2)"])
    save("v_score", get(V, MARC), desk=True, top=True, hl=["#h-mechanical ~ table tr:nth-child(2) td:nth-child(2)",
                                                       "#h-mechanical ~ table tr:nth-child(2) td:nth-child(6)"])
    save("v_todo", get(V, MARC), desk=True, top=True, hl=["#h-mechanical ~ table tr:nth-child(2) td:nth-child(8)"])
    save("v_badges", get(V, MARC), desk=True, at="#h-body", off=80, hl=["#h-body ~ table tr:nth-child(3) td:first-child"])


def ask_():
    run_id, _ = report_sample()
    K = "/dashboard/ask"
    save("ak_top", get(K, MARC), desk=True, top=True, type={"textarea[name=prompt]": "Which cars could miss Friday's sale?"},
         hl=["form.askf:first-of-type"])
    save("ak_answer", get(f"/dashboard/ask/run/{run_id}", MARC), desk=True, top=True, hl=["main .q", "main .answer"])
    save("ak_starter", get(K, MARC), desk=True, at="#h-starter-reports", off=80, hl=[".tpls .tpl:nth-child(1)", ".tpls"])
    save("ak_sched", get(K + "/new?t=friday", MARC), desk=True, top=True, hl=["main form"])
    save("ak_spend", get(K, MARC), desk=True, at="#h-ai-spend", off=300, hl=[card("ai-spend")])


def builder_():
    _, rid = report_sample()
    B_ = "/dashboard/reports/builder"
    save("rb_top", get(B_, MARC), desk=True, top=True,
         type={"#rbtext": "Every Monday at 8am, a PDF of cars in stock over 21 days with holding cost"}, hl=["form.rbf"])
    save("rb_examples", get(B_, MARC), desk=True, top=True, hl=["button.ex"])
    save("rb_report", get(f"{B_}/{rid}", MARC), desk=True, top=True, hl=["main > .card:nth-of-type(1)"])
    save("rb_mine", get(B_, MARC), desk=True, at="#h-my-reports", off=200, hl=["#h-my-reports + .tw"])


def asks_():
    K = "/dashboard/asks"
    save("k_top", get(K, MARC), desk=True, top=True, hl=["main > p.muted", "table.rt"])
    save("k_row", get(K, MARC), desk=True, top=True, hl=["table.rt tr:nth-child(2) td:nth-child(4)",
                                                     "table.rt tr:nth-child(2) td:nth-child(5)"])
    save("k_who", get(K, MARC), desk=True, top=True, hl=["table.rt tr:nth-child(2) td:nth-child(1)",
                                                     "table.rt tr:nth-child(2) td:nth-child(3)"])
    jo = code("Joey")
    save("k_list", get(f"/t/{jo}"), at="details.card:not(#help)", off=200, open=["details.card:not(#help)"],
         hl=["details.card:not(#help)"])


def cover_():
    C = "/dashboard/cover"
    save("cv_top", get(C, MARC), desk=True, top=True, hl=["#h-out-now", "#h-out-now + p"])
    save("cv_who", get(C, MARC), desk=True, top=True, select={"select[name=absent]": "Joey", "select[name=cover]": "Ben Catanese"},
         hl=["select[name=absent]", "select[name=cover]"])
    save("cv_kind", get(C, MARC), desk=True, top=True, select={"select[name=absent]": "Joey", "select[name=cover]": "Ben Catanese"},
         hl=["div.kind"])
    save("cv_dates", get(C, MARC), desk=True, top=True, select={"select[name=absent]": "Joey", "select[name=cover]": "Ben Catanese"},
         type={"input[name=note]": "Vacation"}, hl=["main form div.row", "main form button"])


def settings_():
    S_ = "/dashboard/settings"
    save("se_top", get(S_, MARC), desk=True, top=True, hl=["label.ssearch"])
    save("se_launch", get(S_, MARC), desk=True, top=True, hl=["details.slaunch summary", "details.slaunch ol li:nth-child(1)"])
    save("se_groups", get(S_, MARC), desk=True, at="div.sgrid", off=80, hl=["#g-people", "#g-vendors", "#g-connections"])
    save("se_search", get(S_, MARC), desk=True, top=True, type={"label.ssearch input": "consent"}, hl=["label.ssearch"])
    save("se_adv", get(S_, MARC), desk=True, at="p.sadv", off=500, hl=["#g-security", "p.sadv"])


def roadmap_():
    """Settings > Roadmap: the items in docs/roadmap.md. The video opens without a sign-in, so only the items with a
    Public line are filmed (never the company financials), and real staff names are swapped for sample ones."""
    from jimmy import roadmap
    day, items = roadmap.load()
    roadmap.load = lambda: (day, [e for e in items if (e.fields.get("Public line") or e.status == roadmap.BUILT)
                                  and "Connor" not in e.title])
    html = get("/dashboard/settings/roadmap", MARC).replace("Kevin", "Kim")
    A = "#after-sale-review"
    save("rm_top", html, desk=True, top=True, hl=[".rm h3.rg"])
    save("rm_status", html, desk=True, at=A, off=120, hl=[f"{A} .st", "#money-and-title .st"])
    save("rm_open", html, desk=True, at=A, off=120, open=[A], hl=[f"{A} summary", f"{A} .in ol"])
    save("rm_decide", html, desk=True, at=f"{A} .dec", off=300, open=[A], hl=[f"{A} .dec"])
    save("rm_built", html, desk=True, at="#cost-review-and-estimates", off=120, open=["#cost-review-and-estimates"],
         hl=["#cost-review-and-estimates"])


def profit_():
    """Reports > Profit recommendations (profitplan.py): made-up sales, one recommendation the owners said yes to five weeks ago."""
    from datetime import timedelta

    from sqlalchemy import update

    from jimmy import learn, profitplan as pp
    today, names = j.today(), ("2018 Honda Civic EX", "2016 Ford Edge SEL", "2019 Kia Soul", "2017 Jeep Cherokee", "2015 Toyota Camry")

    def sold(n, source, profit, days, first, last):
        out = []
        for i in range(n):
            on = today - timedelta(days=first + i * (last - first) // n)
            out.append(pp.SoldCar(f"S{source}{i}", names[i % 5], "Ben", source, on - timedelta(days=days), on, days, 900 + i % 4 * 60,
                                  profit + (i % 5 - 2) * 90))
        return out

    def facts(day, claims):
        return pp.Facts(day, 27, sold=sold(24, "Hilltop Honda", 1450, 9, 2, 80) + sold(26, "Valley Auto", -150, 15, 3, 85) + sold(9, "Valley Auto", -1300, 62, 4, 60),
                        stock=[pp.StockCar(f"25{4300 + i * 37}", names[i % 5], "Valley Auto", day - timedelta(days=88 - i * 4), 88 - i * 4, i % 3 == 0, None if i % 4 else False)
                               for i in range(10)], claims=claims)
    was = today - timedelta(days=35)
    pp.gather = lambda *_a: facts(was, [pp.Claim(was - timedelta(days=5 * i), "Mechanical", 420) for i in range(14)])
    pp.make(j)
    row = next(r for r in pp.saved_recs(j) if r["key"].startswith("claims"))
    with j.db.engine.begin() as con:
        con.execute(update(pp.profit_recs).where(pp.profit_recs.c.id == row["id"]).values(
            status=pp.DOING, decided_on=was.isoformat(), decided_by="Marc Rubino"))
    pp.gather = lambda *_a: facts(today, [pp.Claim(today - timedelta(days=9 * i + 4), "Mechanical", 420) for i in range(6)])
    learn.study = lambda *_a: {"on": False, "changes": [], "would": [
        {"label": "Days Jimmy plans for Mechanical work", "old": 5, "new": 4, "unit": "days", "reason": "7 out of 10 Mechanical jobs are done in 4 days"}]}
    pp.make(j)
    html = get("/dashboard/profit", MARC)
    n = iter(range(1, 99))
    html = re.sub(re.escape(f"<div style='{pp.BOX}'>"), lambda m: f"<div class=pbox id=pb{next(n)} style='{pp.BOX}'>", html)
    html = html.replace("<form method=post action='/dashboard/profit' style=", "<form class=pans method=post action='/dashboard/profit' style=")
    html = re.sub(r"(<h[23] id=h-(?:checked|what-jimmy-can)[^>]*>.*?</h[23]>)<ul", r"\1<ul class=plist", html)
    follow = "#h-is-it-working"
    rec = "#h-what-to-do-next ~ .pbox"
    save("pf_top", html, desk=True, at="#h-the-last-days", off=260, hl=[".dnav a[href='/dashboard/profit']", "#h-the-last-days + table, #h-the-last-days ~ .tw"])
    save("pf_rec", html, desk=True, at="#h-what-to-do-next", off=100, hl=[rec])
    save("pf_answer", html, desk=True, at=f"{rec} .pans", off=500, hl=[f"{rec} .pans"])
    save("pf_follow", html, desk=True, at=follow, off=150, hl=[f"{follow} + .pbox"])
    save("pf_learn", html, desk=True, at="#h-what-jimmy-would-change-in-his-own-rules", off=250, hl=["#h-what-jimmy-would-change-in-his-own-rules + .pbox"])
    save("pf_missing", html, desk=True, at="#h-checked-but-nothing-to-act-on-yet", off=150, hl=["#h-checked-but-nothing-to-act-on-yet + ul", "[id^=h-what-jimmy-can] + ul"])
    st = get("/dashboard/settings/reports", MARC)
    st = re.sub(r"value='[^']*@[^']*'", "value='marc@example.com, ben@example.com'", st)
    save("pf_set", st, desk=True, at="#profit", off=120, hl=["#profit input[name=to]", "#profit button[value=settings]"])


def consent_():
    C = "/dashboard/consent"
    save("tc_top", get(C, MARC), desk=True, top=True, hl=["main > .card:nth-of-type(1)"])
    save("tc_send", get(C, MARC), desk=True, top=True, hl=["main > .card:nth-of-type(2)"])
    save("tc_only", get(C, MARC), desk=True, top=True, hl=["main > .card:nth-of-type(3)"])
    save("tc_table", get(C, MARC), desk=True, at="div.tw", off=80, hl=["table.rt tr:nth-child(2)",
                                                                   "table.rt tr:nth-child(2) td:last-child"])


def agreement_():
    A_ = "/dashboard/agreement"
    save("va_top", get(A_, MARC), desk=True, top=True, hl=["main > .card:nth-of-type(1) > p:first-child, main > .card:nth-of-type(1)"])
    save("va_approve", get(A_, MARC), desk=True, top=True, hl=["main p.bad", "a.btn"])
    save("va_invite", get(A_, MARC), desk=True, top=True, hl=["main > .card:nth-of-type(1) > p:nth-of-type(2)", "table.rt tr:nth-child(2) td:last-child"])
    save("va_table", get(A_, MARC), desk=True, top=True, hl=["table.rt tr:first-child", "table.rt tr:nth-child(2)"])
    save("va_csv", get(A_, MARC), desk=True, top=True, hl=["a[href$='.csv']"])


def activity_():
    H_ = "/dashboard/activity"
    save("hl_top", get(H_, MARC), desk=True, top=True, hl=["form.lsearch"])
    save("hl_kind", get(H_, MARC), desk=True, top=True, hl=["form.lsearch select:nth-of-type(1)", "form.lsearch select:nth-of-type(2)"])
    save("hl_say", get(H_, MARC), desk=True, top=True, type={"form.lsearch input[name=hq]": "keystone estimate last week"},
         hl=["form.lsearch .microw:first-of-type", "p.lnote:first-of-type"])
    save("hl_rows", get(H_, MARC), desk=True, at="div.tw", off=80, hl=["table.rt tr:first-child", "table.rt tr:nth-child(2)"])


def help_():
    H_ = "/dashboard/help"
    save("hp_top", get(H_, MARC), desk=True, top=True, type={"#helpq": "How do I cover for someone who is out?"},
         hl=["form.helpf .microw"])
    save("hp_sugg", get(H_, MARC), desk=True, top=True, hl=["div.sugg"])
    save("hp_videos", get(H_, MARC), desk=True, at="#videos", off=80, hl=["#h-training-videos", "#videos > div > a:first-child"])
    save("hp_phone", get(f"/t/{code('Dan Driver')}"), at="#help", off=200, open=["#help"], hl=["#help"])


def about_():
    A_ = "/dashboard/about"
    save("ab_top", get(A_, MARC), desk=True, top=True, hl=["main > p.card", "#videos"])
    save("ab_lead", get(A_, MARC), desk=True, top=True, hl=["div.lead", "section#how"])
    save("ab_chips", get(A_, MARC), desk=True, at="div.ov > div.chips", off=200, hl=["div.ov > div.chips"])
    save("ab_feature", get(A_, MARC), desk=True, at="#everyone", off=80, hl=["#your-own-to-do-page", "#one-morning-text"])


def videos_():
    """Reports > Training video views (Marc, Dec 21): sample plays, some by people Jimmy knows, some not."""
    from datetime import timedelta
    from sqlalchemy import insert
    from jimmy.watchstats import training_opens, training_watches
    now = j.now()
    P = [("Keystone Collision", "vendors", 213, 213, "phone", "list", 2), ("Route 309 Body Works", "vendors", 80, 213, "phone", "list", 1),
         ("Dee Detail", "team", 180, 180, "phone", "list", 3), ("Dan Driver", "team", 180, 180, "phone", "list", 1),
         ("Dan Driver", "fixloc", 60, 62, "phone", "list", 1), ("Joey", "team", 40, 180, "phone", "list", 2),
         ("Ben Catanese", "process", 514, 514, "computer", "dashboard", 4), ("Ben Catanese", "people", 60, 64, "computer", "dashboard", 4),
         ("Rob Florig", "board", 70, 70, "computer", "dashboard", 2), ("", "vendors", 213, 213, "phone", "", 1),
         ("", "vendors", 30, 213, "phone", "", 5), ("", "team", 120, 180, "computer", "", 6)]
    with j.db.engine.begin() as cx:
        for i, (who, v, secs, dur, dev, how, ago) in enumerate(P):
            t = now - timedelta(days=ago, hours=i)
            cx.execute(insert(training_opens).values(ts=t, video=v, viewer=who, how=how, device=dev))
            cx.execute(insert(training_watches).values(id=f"{v}:s{i}", video=v, viewer=who, how=how, device=dev, started=t,
                                                       last_seen=t, seconds=secs, furthest=secs, duration=dur,
                                                       finished=secs >= 0.9 * dur))
    from jimmy import youtube
    from jimmy.watchstats import youtube_stats
    j.cfg.youtube_client_id, j.cfg.youtube_client_secret = "sample", "sample"
    j.db.put(youtube.K_TOKEN, "sample")  # shows as connected; the numbers below stand in for YouTube's
    j.db.put("youtube:stats:last_run", now.isoformat())
    with j.db.engine.begin() as cx:
        for k, views, mins, pct in (("team", 14, 31.0, 74.0), ("vendors", 22, 58.0, 69.0), ("process", 6, 40.0, 61.0),
                                    ("billing", 3, 13.0, 82.0)):
            for d in range(2):
                day = (now.date() - timedelta(days=3 + d)).isoformat()
                cx.execute(insert(youtube_stats).values(id=f"yt{k}:{day}", video_id=f"yt{k}", kind=k, day=day,
                                                        views=views // 2, minutes=mins / 2, avg_seconds=0, avg_pct=pct))
    V = "/dashboard/videos"
    save("tv_top", get(V, MARC), desk=True, top=True, hl=[".vtiles", "main a[href*='days=7']"])
    save("tv_notyet", get(V, MARC), desk=True, at="#h-haven-t-watched-their-video-yet", off=120, hl=[card("haven-t-watched-their-video-yet")])
    save("tv_video", get(V, MARC), desk=True, at="#h-by-video", off=80, hl=[card("by-video")])
    save("tv_person", get(V, MARC), desk=True, at="#h-by-person", off=80, hl=[card("by-person")])
    save("tv_one", get(V + "?who=" + "Keystone Collision", MARC), desk=True, at="#plays", off=80, hl=["#plays"])
    save("tv_how", get(V, MARC), desk=True, at="main > p.sm:last-child", off=500, hl=["main > p.sm:last-child"])


def seed_pulls():
    """Sample cars pulled from this week's run (and two from last week, for the report). Returns the first."""
    from datetime import date, timedelta
    from jimmy import pulled as PR
    from jimmy.models import IN_STOCK, LOC_AUCTION
    sn = snap()
    sale = PR.current_sale(j)
    run = [x for x in sn.cars if x.target_sale == sale and x.status == IN_STOCK]
    a, b, c3 = run[0], run[1], run[2]
    j._write_car(a, {"current_location": j.cfg.auction_location, "location_type": LOC_AUCTION}, "Sam Manager", "sample")
    PR.pull(j, snap(), snap().car(a.id), sale, PR.AUTO_FINAL, "Failed: Mechanical (white smoke at start-up)",
            "Rob Florig", "failed final check", tell=False)
    from jimmy import salecal
    nxt = salecal.sale_for(sale + timedelta(days=1), j.cfg.sale_cutoff_weekday, j)
    for x in (b, c3):
        j._write_car(snap().car(x.id), {"target_sale": nxt, "current_location": "Manheim lot", "location_type": "Lot"},
                     "Sam Manager", "sample")
    PR.pull(j, snap(), snap().car(b.id), sale, "Title or paperwork", "Title not in from the seller", "Ben Darrah",
            "by hand", manheim=PR.TOLD_YES, new_run=nxt, tell=False)
    # Jimmy only flags (Marc, Dec 21: "I dont want them pulled automatically. I want them flagged ... Rob can decide")
    PR.flag(j, snap(), snap().car(c3.id), sale, PR.AUTO_MOVED, f"Target Run Date moved to {nxt:%-m/%-d}",
            "Sam Manager", "run date moved")
    if len(run) > 3:
        PR.flag(j, snap(), snap().car(run[3].id), sale, PR.AUTO_NOT_READY, "Not done at the cutoff: BodyShop, Detail",
                "Jimmy", "not ready at the cutoff")
    for k, (stk, why, who) in enumerate([("254902", "Recon not done by cutoff", "Jimmy"),
                                         ("254903", "Mechanical problem", "Sam Manager")]):  # last week, for the report
        old = sale - timedelta(days=7)
        r = {"car_id": f"old{k}", "stock": stk, "vin": "", "car": "2018 Ford Escape" if k else "2020 Toyota Camry",
             "sale": old.isoformat(), "reason": why, "note": "", "by": who, "how": "", "ts": j.now().isoformat(),
             "where": "", "at_auction": False, "manheim": PR.TOLD_NA if k == 0 else PR.TOLD_YES, "manheim_by": who,
             "manheim_ts": j.now().isoformat(), "new_run": ""}
        PR._put(j, r)
    return a


def pulled_():
    """Recon board's Pulled from this week's run card, the reason on the car's tile, the auction list and
    Reports > Pulled from run (Marc, Dec 21)."""
    from jimmy import pulled as PR
    a = seed_pulls()
    B = "/dashboard"
    save("pr_tile", get(B, MARC), desk=True, top=True, hl=[".pr-tile", ".pr-ftile"])
    save("pr_card", get(B, MARC), desk=True, at="#pulled .pr-row:not(.pr-flag)", off=200,
         hl=["#pulled .pr-row .why", "#pulled .pr-told.no"])
    save("pr_told", get(B, MARC), desk=True, at="#pulled .pr-row:not(.pr-flag)", off=200,
         hl=["#pulled .pr-row:not(.pr-flag) button.go"])
    save("pr_flag", get(B, MARC), desk=True, at="#pulled", off=60, hl=[".pr-flags", ".pr-flags button.go"])
    save("pr_add", get(B, MARC).replace("<details class=pr-add>", "<details class=pr-add open>"), desk=True,
         at=".pr-add", off=260, type={".pr-add input[name=stock]": a.stock[-6:],
                                      ".pr-add input[name=note]": "Blowing white smoke at Manheim"},
         select={".pr-add select[name=reason]": "Mechanical problem"}, hl=[".pr-add form"])
    save("pr_tag", get(B, MARC), desk=True, at=".cols-h", hl=["a.ccard .tg.red.pulltag", "a.ccard .tg.yel.pulltag"])
    save("pr_auction", get(B + "/auction", MARC), desk=True, top=True, hl=["td.no", "h3"])
    save("pr_report", get(B + "/pulled", MARC), desk=True, top=True, hl=["main .card:first-of-type", "main .card:nth-of-type(2)"])
    save("pr_phone", get(f"/t/{code('Joey')}/board"), at="#pulled", off=80, hl=["#pulled"])


def titles_():
    """Office > Titles on made-up title data: every bucket filled, notes, follow ups, a value Kintone changed since."""
    from datetime import date, timedelta

    from jimmy import dealjacket, roles, titles as TT
    today = j.today()
    ago = lambda n: f"{today - timedelta(days=n):%m/%d/%Y}"  # noqa: E731
    head = ("VIN,Stock Number,YEAR,MAKE,MODEL & TRIM,PURCHASE TYPE,Source,Date Floored,Date We Paid,Sold Date,Net Sold For,ETF or Check,"
            "Floorplan Payoff,Unapplied Funds,Title Notes (Bobbi),Title Status,Title Follow Up\n")
    m = lambda n: f"{(today - timedelta(days=n)).month}/{(today - timedelta(days=n)).day}"  # noqa: E731
    data = [("254931", "2019", "Subaru", "Legacy Premium", "FLOORED", "Sample Auto Auction", 24, "8940", "", "7030.96", "1909.04", "PROBLEM", 0,
             f"{m(3)} - EMAILED THE AUCTION FOR AN UPDATE.      {m(10)} - SELLER IS GETTING A DUPLICATE TITLE."),
            ("254932", "2018", "Nissan", "Rogue SV", "CASH", "Sample Honda", 17, "10715", "", "", "", "NO", 0,
             f"{m(5)} - CALLED THE SELLER. TITLE IS IN THE MAIL."),
            ("254933", "2020", "Honda", "CR-V LX", "FLOORED", "Sample Auto Auction", 12, "17920", "", "15200", "2720", "NO", 2, f"{m(4)} - TRACKING NUMBER SENT."),
            ("254934", "2017", "Toyota", "Corolla LE", "CASH", "Sample Honda", 10, "9530", "", "", "", "BANK", -3, ""),
            ("254935", "2016", "Buick", "Encore", "CASH", "Sample VW", 3, "6745", "", "", "", "NO", -4, ""),
            ("254936", "2021", "Kia", "Forte", "CASH", "Sample VW", 3, "11515", "11515", "", "", "YES", None, "")]
    rows = "".join(",".join(["1HGCV1F30KA" + s, s, y, mk, mo, pt, src, ago(d + 30) if pt == "FLOORED" else "", ago(d + 6), ago(d), net, etf, pay, un,
                             note, st, ago(fu) if fu is not None else ""]) + "\n"
                   for s, y, mk, mo, pt, src, d, net, etf, pay, un, st, fu, note in data)
    TT.import_csv(j, "Ben Catanese", "titles.csv", (head + rows).encode())
    for i, car in enumerate(j.k.cars):
        if car.status == "IN STOCK":
            car.purchase = {**(car.purchase or {}), "title_status": "YES" if i % 3 else "NO", "purchase_kind": "Cash" if i % 4 else "Floorplan"}
            car.buyer = ("Ben Catanese", "Sam Buyer", "Rob Sample")[i % 3]
    j.k.team.append(type(j.k.team[0])(id="tt1", name="Tina Titles", kind="team", email="tina@example.com", tags={"Titles": [roles.ALL]}))
    for kind in ("team", "vendors", "dashboard"):
        onboarding.mark_done(j, kind, "Tina Titles")
    TINA, B = "tina@example.com", "/dashboard/titles"
    row = lambda s: f"tr[data-vin='1HGCV1F30KA{s}']"  # noqa: E731
    save("tt_top", get(B + "?b=critical", TINA), desk=True, top=True, hl=[".bk", ".bk ~ .bk"])
    save("tt_crit", get(B + "?b=critical", TINA), desk=True, at=".bk", off=70, hl=[".bk a.critical", row("254931") + " td.days"])
    save("tt_sold", get(B + "?b=sold_no", TINA), desk=True, at="#list", off=80, hl=[row("254933") + " td.days"])
    save("tt_chase", get(B + "?b=chase", TINA), desk=True, at=".bk", off=70, hl=[".bk a.chase", ".ttl .tw tr:nth-child(2) td[data-f=follow_up]"])
    save("tt_track", get(B + "?b=presale", TINA), desk=True, at="#list", off=80, hl=[".ttl .tw tr:nth-child(2) td.where"])
    save("tt_presale", get(B + "?b=presale", TINA), desk=True, at=".bk", off=70, hl=[".bk a.presale", ".ttl .tw tr:nth-child(2) td.where"])
    save("tt_sort", get(B + "?b=run_yes", TINA), desk=True, at="#list", off=80,
         js="document.querySelector('th[data-s=buyer] button').click();"
            "document.querySelector('th[data-s=buyer]').scrollIntoView({inline:'center',block:'nearest'})",
         hl=["th[data-s=buyer]"])
    save("tt_status", get(B + "?b=critical", TINA), desk=True, at="#list", off=80,
         js=f"document.querySelector(\"{row('254932')} td[data-f=title_status]\").click()",
         hl=[row("254932") + " td[data-f=title_status]"])
    save("tt_note", get(B + "?b=critical", TINA), desk=True, at="#list", off=80,
         js=f"document.querySelector(\"{row('254931')} td[data-f=notes_bobbi]\").click();"
            "var t=document.querySelector('.ttl textarea');t.setRangeText('TITLE IS HERE.',t.selectionStart,t.selectionStart)",
         hl=[row("254931") + " td[data-f=notes_bobbi]"])
    save("tt_due", get(B + "?b=due", TINA), desk=True, at=".bk", off=70, hl=[".bk a.due", row("254931") + " td[data-f=follow_up]"])
    save("tt_list", get(f"/t/{code('Tina Titles')}"), at=".card:has(a[href*='b=critical'])", off=190,
         hl=[".card:has(a[href*='b=critical'])", ".card:has(a[href*='b=chase'])"])
    save("tt_owed", get(B + "?b=critical", TINA), desk=True, at="#list", off=80, js="document.querySelector('.ttl .tw').scrollLeft=1e5",
         hl=[row("254931") + " td.owed"])
    TT.save_cell(j, snap(), snap().person("Tina Titles"), {"vin": "1HGCV1F30KA254933", "field": "title_status", "value": "BANK", "was": "NO"})
    TT.import_csv(j, "Ben Catanese", "titles.csv", (head + rows.replace("TRACKING NUMBER SENT.,NO", "TRACKING NUMBER SENT.,PROBLEM")).encode())
    save("tt_kin", get(B + "?b=sold_no", TINA), desk=True, at="#list", off=80, hl=[row("254933") + " td[data-f=title_status]"])


def teamscore_():
    """Reports > Team scorecard (Marc, Dec 22): two sample weeks of details, checks, driver moves and answers."""
    import random
    from datetime import datetime, time, timedelta, timezone

    from sqlalchemy import insert

    from jimmy import teamasks
    from jimmy.approvalwait import WAIT_EVENT
    from jimmy.db import transport_jobs
    from jimmy.inspections import inspections
    from jimmy.mirror import steps_current
    from jimmy.models import Person
    keep["at"](17, 14, 30)  # Thursday afternoon
    j.k.team += [Person(id="t30", name="Pete Porter", kind="team", role="Driver", tags={"Driver": ["All"]}),
                 Person(id="t31", name="Nina Checks", kind="team", tags={"Check In / Final Check": ["All"]})]
    rnd, today = random.Random(4), j.today()
    cars = [x for x in snap().cars if x.stock]
    at = lambda d, h, m=0: datetime.combine(d, time(h, m), tzinfo=j.cfg.tz).astimezone(timezone.utc)  # noqa: E731
    n = 0
    with j.db.engine.begin() as cx:
        for tbl in (inspections, transport_jobs, teamasks.team_asks):
            cx.execute(tbl.delete())
    for back in range(10, -1, -1):
        d = today - timedelta(days=back)
        if d.weekday() > 4:
            continue
        for i in range(rnd.randint(2, 4)):  # details
            n += 1
            x, sid, when = cars[n % len(cars)], f"ts{n}", at(d, 10 + i, 20)
            with j.db.engine.begin() as cx:
                cx.execute(insert(steps_current).values(step_id=sid, car_id=x.id, type="Detail", vendor="", owner="Dee Detail",
                                                        status="Done", completed=d, first_seen=when - timedelta(hours=2)))
            j.db.log("step_added", car_id=x.id, step_id=sid, ts=when - timedelta(hours=rnd.randint(1, 3)))
            j.db.log("step_event", car_id=x.id, step_id=sid, event="done", by="Dee Detail", ts=when)
        for who, kind, k in (("Nina Checks", "checkin", 4), ("Joey", "checkin", 2), ("Nina Checks", "final", 3), ("Ben Catanese", "final", 2)):
            for i in range(rnd.randint(0, k)):
                n += 1
                with j.db.engine.begin() as cx:
                    cx.execute(insert(inspections).values(ts=at(d, 9 + i, 40), car_id=cars[n % len(cars)].id, kind=kind, inspector=who,
                                                          outcome="fail" if n % 6 == 0 else "pass", results="{}"))
        for who, k in (("Dan Driver", 4), ("Pete Porter", 3)):
            for i in range(rnd.randint(1, k)):
                n += 1
                x, a = cars[n % len(cars)], at(d, 8, 15)
                p, z = at(d, 9 + i, rnd.randint(0, 50)), at(d, 10 + i, 55)
                if z > j.now():
                    continue
                with j.db.engine.begin() as cx:
                    cx.execute(insert(transport_jobs).values(ts=a, car_id=x.id, kind="to_vendor", from_loc="Manheim lot", to_loc="Keystone Collision",
                                                             due=d.isoformat(), status="delivered", driver=who, picked_up_ts=p, delivered_ts=z))
                j.db.log("transport_picked_up", car_id=x.id, driver=who, from_loc="Manheim lot", ts=p)
                j.db.log("transport_delivered", car_id=x.id, driver=who, to_loc="Keystone Collision", ts=z)
            y = cars[(n + 3) % len(cars)]
            j.db.log("location_change", car_id=y.id, actor=who, new="Salem lot", source=f"set by {who} by text", ts=at(d, 13, 5))
        for who, hrs in (("Joey", 2), ("Dee Detail", 1), ("Ben Catanese", 4)):
            with j.db.engine.begin() as cx:
                cx.execute(insert(teamasks.team_asks).values(ts=at(d, 9), done_ts=at(d, 9 + rnd.randint(1, hrs), 10), from_person="Rob Florig",
                                                             to_person=who, text="Is the key with the car?", status="done"))
    with j.db.engine.begin() as cx:
        cx.execute(insert(teamasks.team_asks).values(ts=at(today, 9, 30), from_person="Rob Florig", to_person="Joey",
                                                     text="Did the bumper come in?", status="open"))
    V = "/dashboard/team-scorecard"
    usage_sample("team", never=2, stale=2)
    save("ts_unused", get(V, MARC), desk=True, at="#notusing", off=80, hl=["#notusing"])
    save("ts_top", get(V, MARC), desk=True, top=True, hl=[".tiles", ".wkbar"])
    save("ts_details", get(V, MARC), desk=True, at="#details", off=80, hl=["#details", "#checkins"])
    save("ts_finals", get(V, MARC), desk=True, at="#finals", off=80, open=["#finals details"], hl=["#finals > .tw", "#finals details"])
    save("ts_drivers", get(V, MARC), desk=True, at="#drivers", off=80, hl=["#drivers > .tw", "#drivers > .tw:nth-of-type(2)"])
    save("ts_resp", get(V, MARC), desk=True, at="#response", off=80, hl=["#response > .tw"])
    save("ts_clock", get(V, MARC), desk=True, at="#response details", off=300, open=["#response details"], hl=["#response details"])
    save("ts_phone", get(V, MARC), top=True, hl=[".tiles"])


def costreview_():
    """Office > Cost review (Marc, Dec 21): Bea Billing checks Friday's cars on Thursday afternoon."""
    from datetime import date

    from jimmy import costreview as CR, costs as C, kintonecosts
    from jimmy.models import Person
    keep["at"](17, 13, 10)  # Thursday, the day before the sale
    j.k.team.append(Person(id="t20", name="Bea Billing", kind="team", role="Billing", mobile="717-555-0220",
                           email="bea@example.com", tags={"Billing": ["All"]}))
    for kind in ("team", "dashboard"):
        onboarding.mark_done(j, kind, "Bea Billing")
    F = ("PURCHASE_PRICE", "TRANSPORT", "PARTS", "SERVICE", "BODY", "PDR", "DETAIL", "OTHER", "Credit_Card", "Estimates", "Title_Status")
    ROWS = [("14200", "150", "402", "45", "", "", "230", "37.50", "23.60", "", "YES"),
            ("16900", "225", "", "880", "", "", "", "", "", "355", "YES"),
            ("", "150", "", "", "", "", "230", "37.50", "", "", "YES"),
            ("21800", "330", "", "125", "650", "", "300", "", "", "355", "NO"),
            ("15300", "85", "65", "", "", "175", "", "", "", "", "YES"),
            ("9800", "150", "", "535", "", "", "275", "37.50", "116.40", "", "YES"),
            ("11900", "250", "", "", "", "", "", "", "", "", "BANK")]
    sale = date(2026, 12, 18)
    cars = [x for x in j.k.cars if x.status == "IN STOCK" and x.stock][:len(ROWS)]
    for x in j.k.cars:
        x.target_sale = sale if x in cars else (None if x.target_sale == sale else x.target_sale)
        x.details = {}
    for x, r in zip(cars, ROWS):
        x.details = dict(zip(F, r))
        x.steps = [s for s in x.steps if not s.is_open]
    kintonecosts.run(j, snap(), "Ben Catanese")
    bea = snap().person("Bea Billing")
    from jimmy import auctionsheet
    order = [x for x in auctionsheet.cars_for(snap(), sale)]
    priced = [x for x in order if x.details.get("PURCHASE_PRICE")]

    def do(car, a, **f):
        print(car.stock, a, CR.act(j, snap(), bea, sale, {"car": car.id, "action": a, **f}))

    def tick(car):
        f = CR.figures(j, snap(), [car])[car.id]
        do(car, "review", floor=f"{f.floor:.2f}")
    P, BEA = "/dashboard/costreview", "bea@example.com"
    a, b = priced[0], priced[1]
    ra, rb = f"[id='r{a.id}']", f"[id='r{b.id}']"
    noprice = next(x for x in order if not x.details.get("PURCHASE_PRICE"))
    rn = f"[id='r{noprice.id}']"
    save("cv_todo", get(f"/t/{code('Bea Billing')}"), at="a[href='/dashboard/costreview']", off=330,
         hl=["a[href='/dashboard/costreview']"])
    save("cv_top", get(P, BEA), desk=True, top=True, hl=["main > .card:nth-of-type(1)"])
    save("cv_car", get(P, BEA), desk=True, at=ra, off=190, hl=[ra])
    save("cv_lines", get(P, BEA), desk=True, at=ra, off=190, open=[f"{ra} + tr td > details"], hl=[f"{ra} + tr .ln"])
    save("cv_price", get(P, BEA), desk=True, at=rn, off=250, type={f"{rn} input[name=purchase_price]": "12,400"},
         hl=[f"{rn} td:nth-child(3)", f"{rn} td:nth-last-child(3)"])
    save("cv_add", get(P, BEA), desk=True, at=ra, off=190, type={f"{ra} + tr .e:last-child input[name=amount]": "200",
         f"{ra} + tr .e:last-child input[name=note]": "Bumper touch-up, no bill yet"},
         select={f"{ra} + tr .e:last-child select": "Body"}, hl=[f"{ra} + tr .e:last-child"])
    do(a, "add", amount="200", kind="Body", note="Bumper touch-up, no bill yet")
    save("cv_floor", get(P, BEA), desk=True, at=ra, off=190, hl=[f"{ra} td:nth-last-child(4)", f"{ra} td:nth-last-child(3)"])
    tick(a)
    do(noprice, "price", purchase_price="12,400")
    tick(b)
    save("cv_tick", get(P, BEA), desk=True, top=True, hl=[f"{ra} td:last-child", ".crst div:first-child"])
    keep["at"](17, 14, 30)
    print(C.add(j, a, "Bea Billing", {"kind": "Body", "paid_by": "Vendor bill", "amount": "215", "paid_to": "Ace Body",
                                      "note": "Bumper touch-up"}))
    save("cv_bill", get(P, BEA), desk=True, at=ra, off=190, hl=[f"{ra} + tr .e.bill", f"{ra} td:last-child"])
    save("cv_chips", get(P + "?show=title", BEA), desk=True, top=True, hl=[".crch"])
    e = CR.figures(j, snap(), [a])[a.id].ests[0]
    do(a, "billed", key=e["key"])
    tick(a)
    save("cv_sheet", get("/dashboard/auction-sheet", MARC), desk=True, top=True, hl=["main > .card:nth-of-type(1) p:first-child", "table.rt"])


def auctionresults_():
    """Reports > Auction results (Marc, Dec 22): Friday 12/18's sale, six cars sold and five with no result yet."""
    from datetime import date

    from jimmy import auctionresults as AR, carstatus, kintonecosts
    from jimmy.models import SOLD
    sale = AR.FIRST_SALE = date(2026, 12, 18)  # the sample's sale
    keep["at"](18, 15, 20)
    F = ("Days", "PURCHASE_TYPE", "Date_We_Paid", "Run", "PURCHASE_PRICE", "TRANSPORT", "SERVICE", "BODY", "DETAIL", "Estimates",
         "Principal", "Sold_Price", "Sold_To", "MMR", "PAAR")
    ROWS = [("21", "FLOORED", "11/27/2026", "4", "14200", "150", "402", "", "230", "355", "14200", "16900", "Manheim", "16100", "1318"),
            ("16", "FLOORED", "12/02/2026", "7", "9800", "150", "", "", "230", "355", "9800", "12100", "Manheim", "11250", "918"),
            ("34", "CASH", "11/14/2026", "11", "15300", "85", "1240", "650", "300", "0", "", "17200", "Manheim", "16800", "518"),
            ("12", "FLOORED", "12/06/2026", "15", "11900", "250", "", "", "230", "355", "11900", "14500", "OVE", "13400", "1218"),
            ("19", "FLOORED", "11/29/2026", "18", "16900", "225", "880", "", "275", "355", "16900", "19800", "Manheim", "19100", "1518"),
            ("27", "FLOORED", "11/21/2026", "22", "7400", "150", "310", "", "230", "0", "7400", "9600", "Manheim", "8700", "818")]
    cars = [x for x in j.k.cars if x.status == "IN STOCK" and x.stock][:len(ROWS) + 5]
    for x in j.k.cars:
        x.target_sale = sale if x in cars else (None if x.target_sale == sale else x.target_sale)
        x.details = {}
        for s in x.steps:
            if x in cars and s.is_open:
                s.status = "Done"
    for x, r in zip(cars, ROWS):
        floor = sum(float(v or 0) for k, v in zip(F, r) if k in ("PURCHASE_PRICE", "TRANSPORT", "SERVICE", "BODY", "DETAIL", "Estimates"))
        x.details = {**dict(zip(F, r)), "RUN_DATE": sale.isoformat(), "Floor": f"{floor:g}", "N_S": "12/11/2026" if r[0] == "34" else ""}
        x.buyer = x.buyer or "Ben"
        x.source = x.source or "MANHEIM"
        x.miles = x.miles or 61200
    for x in cars[len(ROWS):]:
        x.details = {"PURCHASE_PRICE": "8800"}
    kintonecosts.run(j, snap(), "Ben Catanese")
    first = cars[0]
    for x in cars[:len(ROWS)]:
        x.status, x.sold_date = SOLD, sale
    left = cars[len(ROWS):]
    AR.keep_run(j, snap(), sale)
    P = f"{AR.PATH}?sale={sale.isoformat()}"
    who = carstatus.followers(j, snap())[0].name
    miss, tbl = ".card:has(button[value=nosale])", ".tw:has(table[style])"
    print(who, AR.summary(AR.build(j, snap(), sale)), AR.build(j, snap(), sale).not_found, first.stock)
    save("ar_todo", get(f"/t/{code(who)}"), at=f"a[href*='{AR.PATH}']", off=330, hl=[f".card:has(a[href*='{AR.PATH}'])"])
    save("ar_miss", get(P, MARC), desk=True, at=miss, off=90, hl=[miss])
    save("ar_nosale", get(P, MARC), desk=True, at=miss, off=90, hl=[f"{miss} button[value=nosale_rest]", f"{miss} td:last-child button"])
    print(post(AR.PATH, {"sale": sale.isoformat(), "action": "nosale_rest"}, MARC).status_code)
    res = AR.build(j, snap(), sale)
    print(AR.summary(res), res.complete)
    save("ar_top", get(P, MARC), desk=True, top=True, hl=["main > .card:has(button[value=send_me])"])
    save("ar_left", get(P, MARC), desk=True, at=tbl, off=90, hl=[tbl])
    save("ar_right", get(P, MARC), desk=True, at=tbl, off=90, js=f"document.querySelector(\"{tbl}\").scrollLeft = 9999",
         hl=[f"{tbl} tr:nth-child(1) td:nth-last-child(2)", f"{tbl} tr:nth-child(1) td:nth-last-child(1)"])
    # the email scrolled to its right-hand side, big enough to read; the words around the table stay in view
    save("ar_email", clean("<style>body>div{width:max-content}p,ul{position:sticky;left:18px;width:max-content}</style>"
                           f"<body style='margin:0;padding:18px;background:#fff;zoom:1.25'>{AR.email(j, res)[2]}"), desk=True, top=True,
         js="window.scrollTo(9999, 0)", hl=["tr:nth-child(1) td:nth-last-child(2)", "tr:nth-child(1) td:nth-last-child(1)"])
    from jimmy import costs as C
    print(C.add(j, first, "Bea Billing", {"kind": "Service", "paid_by": "Vendor bill", "amount": "340", "paid_to": "Ace Wheels", "note": "Wheels"}))
    save("ar_diff", get(P, MARC), desk=True, at="ul:last-of-type", off=420, hl=["p:has(+ ul:last-of-type)", "ul:last-of-type"])
    save("ar_get", get(P, MARC), desk=True, top=True, hl=["a.btn", "button[value=send_me]"])
    save("ar_set", get("/dashboard/settings/reports", MARC), desk=True, at="#results", off=90, hl=["#results"])


def drivers_():
    """For the drivers: find any car (blue Jeep), tap where it is, several at once, by text, and their moves."""
    from urllib.parse import quote

    from jimmy import fixloc as F
    from jimmy.ask_mock import phone_html
    dan, jeep = code("Dan Driver"), next(x for x in j.k.cars if x.stock == "254906")
    jeep.color, jeep.current_location, jeep.location_type, jeep.location_source = "Blue", "Salem lot", "Lot", "Kintone import"
    for car, loc in zip([x for x in j.k.cars if x is not jeep][:6], ["Glenside", "MAA", "VW storage", "Glenside lot", "MAA Lane 12", "MAA"]):
        car.current_location, car.location_source = loc, "Kintone import"
    base = f"/t/{dan}"
    found = f"{base}/search?q=blue+jeep"
    save("dr_list", get(base), top=True, off=0, hl=["header", "form.srch"])
    save("dr_type", get(base), top=True, off=0, type={"form.srch input": "blue jeep"}, hl=["form.srch"])
    save("dr_found", get(found), top=True, off=0, hl=[".card .kv"])
    save("dr_tap", get(found), top=True, off=0, hl=[".mvhere .mvbtns"])
    r = post(carpage.path(j.cfg, jeep) + "/act", {"me": dan, "action": "move_car", "where": "lot:Manheim", "q": "blue jeep"})
    assert "Moved stock 254906 to Manheim lot" in r.text, r.text[:400]
    save("dr_moved", clean(r.text), top=True, off=0, hl=[".flash", ".card .kv"])
    save("dr_else", get(found), top=True, off=0, open=[".mvhere details"], type={".mvhere input[name=other]": "Keystone Collision"},
         hl=[".mvhere details"])
    save("dr_link", get(base), at="a[href$='/locations']", off=300, hl=["p:has(> a[href$='/locations'])"])
    ids = [x.id for x in F.cars(snap(), "check")][:3]
    save("dr_bulk", get(base + "/locations"), at=f"#r{ids[0]}", off=230, tick=[f"input[value='{x}']" for x in ids],
         hl=[f"#r{ids[0]} input[type=checkbox]", "#flbulk"])
    jeep.current_location = "Salem lot"
    s0 = snap()
    ask = "Move stock 254906 to Manheim lot"
    got = F.text_move(j, s0, s0.person("Dan Driver"), ask)
    save("dr_text", phone_html(j, [("me", ask), ("them", f"Jimmy at Glenside Auto Sales: {got}")], "Text message"), top=True)
    mv = ".card:has(button[value=picked_up])"
    save("dr_moves", get(base), at=mv, off=260, hl=[f"{mv} button[value=picked_up]", f"{mv} button[value=delivered]"])


print(WHICH, {"titles": titles_, "teamscore": teamscore_, "drivers": drivers_, "costreview": costreview_, "auctionresults": auctionresults_, "videos": videos_, "asks": asks_, "cover": cover_, "settings": settings_, "roadmap": roadmap_, "profit": profit_, "consent": consent_, "agreement": agreement_,
                "activity": activity_, "help": help_, "about": about_, "auctionsheet": auctionsheet_, "days": days_, "locations": locations_, "vendors": vendors_, "ask": ask_,
                "builder": builder_, "home": home_, "map": map_, "underwater": underwater_, "crdrops": crdrops_, "crtracker": crtracker_, "carreports": carreports_, "statements": statements_, "manheim": manheim_,
                "auction": auction_, "registerlist": registerlist_, "accrual": accrual_, "notthere": notthere_, "tofinish": tofinish_, "inventory": inventory_, "people": people_, "dump": dump, "pulled": pulled_, "fixloc": fixloc, "carpage": carpage_, "pendingsold": pendingsold_, "board": board_, "mylist": mylist_}[WHICH]())
json.dump(plan, open("plan.json", "w"), indent=1)
print("shots:", list(plan))
