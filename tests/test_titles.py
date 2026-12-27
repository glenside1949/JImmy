"""Office > Titles: buckets, inline edits, the Titles role, Kintone's list (Marc, Dec 21)."""
from datetime import date

import httpx

from jimmy import carmoney, dealjacket, pulled, purchase, roles, titles as T, todo
from jimmy.config import Config
from jimmy.kintone import RealKintone
from jimmy.models import Car, Person
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inspections import _fake

HEAD = ('"VIN","Date Floored","Date We Paid","MODEL & TRIM","Stock Number","PURCHASE TYPE","Source","Sold Date","Net Sold For",'
        '"ETF or Check","Floorplan Payoff","Unapplied Funds","Sold/Title Notes (Diane)","Title Notes (Bobbi)","Title Status",'
        '"Title Turned In","Owed"\n')


def vin(n):
    return f"1FTEW1EG3HFC{n:05d}"


def line(n, sold, status, **k):
    v = {"net": "8940", "etf": "", "payoff": "7030.96", "un": "1909.04", "note": "", "turned": "", "type": "FLOORED", **k}
    return (f'"{vin(n)}","08/04/2026","08/17/2026","LEGACY PREMIUM","{n:06d}","{v["type"]}","MANHEIM HATFIELD","{sold}",'
            f'"{v["net"]}","{v["etf"]}","{v["payoff"]}","{v["un"]}","","{v["note"]}","{status}","{v["turned"]}","0"\n')


def load(j, *lines):
    return T.import_csv(j, "Ben Catanese", "titles.csv", (HEAD + "".join(lines)).encode())


def by_vin(j):
    return {r["vin"]: r for r in T.rows(j, j.k.snapshot())[0]}


def add_car(j, n, **k):
    kw = {"year": "2017", "make": "Ford", "model": "F150", "purchase_date": date(2026, 12, 1), **k}
    _fake(j).cars.append(Car(id=f"t{n}", stock=f"{n:06d}", vin=vin(n), **kw))


def edit(j, n, field, value, was=None, who="Ben Catanese", **k):
    snap = j.k.snapshot()
    was = by_vin(j)[vin(n)]["vals"][field] if was is None else was
    return T.save_cell(j, snap, snap.person(who), {"vin": vin(n), "field": field, "value": value, "was": was, **k})


def test_every_car_is_in_the_right_bucket(make, clock):
    clock.set(2026, 12, 21, 10)
    j = make()
    _fake(j).cars.clear()
    add_car(j, 1, purchase={"title_status": "YES"})
    add_car(j, 2)
    add_car(j, 3, target_sale=date(2026, 12, 29), purchase={"title_status": "Validated"})
    add_car(j, 4, target_sale=date(2026, 12, 29), purchase={"title_status": "BANK"})
    add_car(j, 5, status="PENDING", sold_date=date(2026, 12, 18), purchase={"title_status": "NO"})
    add_car(j, 6, sold_date=date(2026, 10, 1))  # back in stock after an undone sale: the old sale date doesn't count
    load(j, line(10, "12/05/2026", "NO"), line(11, "12/06/2026", "PROBLEM"), line(12, "12/18/2026", "YES"),
         line(13, "06/01/2026", "YES"), line(14, "", "NO"), line(15, "08/14/2026", "", turned="08/20/2026"))
    got = {v[-2:]: r["bucket"] for v, r in by_vin(j).items()}
    assert got == {"01": "stock_yes", "02": "stock_no", "03": "run_yes", "04": "run_no", "05": "sold_no", "06": "stock_no",
                   "10": "critical", "11": "sold_no", "12": "sold_yes", "13": "", "14": "sold_no", "15": ""}  # 16 days, 15 days
    # pulled from its run with no new date: not running
    snap = j.k.snapshot()
    j.db.put("setting:sale_moves", "{}")
    sale = pulled.current_sale(j)
    assert T.counts(list(by_vin(j).values()))["critical"] == 1
    _fake(j).cars[3].target_sale = sale
    snap = j.k.snapshot()
    pulled.pull(j, snap, snap.cars[3], sale, "Title or paperwork", "", "Ben Catanese", "by hand")
    assert by_vin(j)[vin(4)]["bucket"] == "stock_no"


def test_edit_in_the_list_moves_the_car_and_never_overwrites_someone_else(make, clock):
    clock.set(2026, 12, 21, 10)
    j = make()
    _fake(j).cars.clear()
    load(j, line(10, "12/01/2026", "NO", note="12/9 - EMAILED GAIL.      12/2 - EMAILED GAIL."))
    r = by_vin(j)[vin(10)]
    assert r["vals"]["notes_bobbi"] == "12/9 - EMAILED GAIL.\n12/2 - EMAILED GAIL."
    assert r["owed"] == 0 and r["vals"]["purchase_type"] == "Floorplan" and r["days"] == 20
    a = edit(j, 10, "title_status", "YES")
    assert a["ok"] and a["moved"] and "Sold with title" in a["msg"] and a["counts"]["critical"] == 0
    stale = edit(j, 10, "title_status", "PROBLEM", was="NO")
    assert not stale["ok"] and "Ben Catanese changed this" in stale["msg"]
    assert by_vin(j)[vin(10)]["vals"]["title_status"] == "YES"
    assert not edit(j, 10, "net_sold", "lots")["ok"] and not edit(j, 10, "sold_date", "soon")["ok"]
    assert edit(j, 10, "etf", "$1,000")["ok"]
    assert by_vin(j)[vin(10)]["owed"] == -1000
    assert not edit(j, 10, "stock", "x", was="")["ok"]  # what car it is can't be changed here
    # emptied is blank, not back to Kintone's
    assert edit(j, 10, "source", "")["ok"] and by_vin(j)[vin(10)]["vals"]["source"] == ""
    # uploading again keeps what was typed, and says what Kintone has now
    load(j, line(10, "12/01/2026", "PROBLEM"))
    r = by_vin(j)[vin(10)]
    assert r["vals"]["title_status"] == "YES" and r["kin"]["title_status"] == "PROBLEM"
    assert "Kintone now says" in T.cell_html(r, "title_status")
    assert edit(j, 10, "title_status", "", action="kintone")["ok"]
    r = by_vin(j)[vin(10)]
    assert r["vals"]["title_status"] == "PROBLEM" and not r["kin"].get("title_status")
    # the history says which box, never the amounts
    evs = [e["data"] for e in j.db.events("title_edit")]
    assert {"etf"} <= {f for e in evs for f in e["fields"]} and "1000" not in str(evs)


def test_turned_in_sets_yes_and_problem_stays(make, clock):
    clock.set(2026, 12, 21, 10)
    j = make()
    load(j, line(10, "12/01/2026", "NO"), line(11, "12/01/2026", "PROBLEM"))
    a = edit(j, 10, "turned_in", "12/21/2026")
    assert a["ok"] and by_vin(j)[vin(10)]["vals"]["title_status"] == "YES"
    edit(j, 11, "turned_in", "12/21/2026")
    assert by_vin(j)[vin(11)]["bucket"] == "critical"


def test_shares_dates_with_the_car_page_card_and_owed_with_deal_jacket(make, clock):
    clock.set(2026, 12, 21, 10)
    j = make()
    add_car(j, 5, status="PENDING", sold_date=date(2026, 12, 18))
    assert edit(j, 5, "date_paid", "12/03/2026")["ok"] and edit(j, 5, "purchase_type", "Cash")["ok"]
    snap = j.k.snapshot()
    vals = carmoney.values(j, next(c for c in snap.cars if c.id == "t5"))
    assert vals["date_paid"][0] == date(2026, 12, 3) and vals["purchase_type"][0] == "Cash"
    csv = ("Stock Number,VIN,Sold Price,Sold Date,Owed\n" f"000005,{vin(5)},9000,12/18/2026,8700\n").encode()
    dealjacket.import_kintone(j, snap, "Ben Catanese", "owed.csv", csv)
    r = by_vin(j)[vin(5)]
    assert r["owed"] == 8700 and "Deal Jacket" in T.owed_html(r)
    edit(j, 5, "turned_in", "12/21/2026")
    assert dealjacket.sales(j)[0]["title_in"] == "2026-12-21"


def test_titles_role_signs_in_to_titles_only_and_works_read_only(site, clock):  # noqa: F811
    j, c, _ = site
    di = Person(id="t31", name="Tina Titles", kind="team", mobile="717-555-0231", email="tina@example.com")
    di.tags = {"Titles": [roles.ALL]}
    _fake(j).team.append(di)
    today = j.today()
    old = f"{today.replace(day=1):%m/%d/%Y}" if today.day > 16 else "10/01/2026"
    load(j, line(10, old, "NO"))
    sign_in(j, c, "tina@example.com")
    page = c.get("/dashboard/titles").text
    assert "CRITICAL" in page and "000010" in page and "<small>Titles</small>" in page
    assert "/dashboard/costs" not in page and "/dashboard/dealjacket" not in page
    for path in ("/dashboard", "/dashboard/dealjacket", "/dashboard/people"):
        got = c.get(path, follow_redirects=False)
        assert got.status_code == 303 and got.headers["location"] == "/dashboard/titles", path
    j.cfg.read_only = True
    r = c.post("/dashboard/titles/cell", data={"vin": vin(10), "field": "follow_up", "value": today.isoformat(), "was": ""})
    assert r.json()["ok"] and r.json()["counts"]["due"] == 1
    j.cfg.read_only = False
    snap = j.k.snapshot()
    ids = {t.id for t in T.tasks(j, snap, snap.person("Tina Titles"))}
    assert ids == {"titles:critical", "titles:due", "titles:chase"}  # chase: the sample cars have no titles
    assert "still without a title" in todo.render(j, snap, snap.person("Tina Titles"), "/t/x")
    assert T.tasks(j, snap, snap.person(j.cfg.escalation_owner)) == []
    assert "000010" in c.get("/dashboard/titles?b=due").text and "000010" in c.get("/dashboard/titles?q=legacy").text
    up = c.post("/dashboard/titles/import", files={"file": ("k.csv", (HEAD + line(11, old, "NO")).encode(), "text/csv")})
    assert "1 cars read" in up.text


def test_managers_billing_and_staff_cannot_open_it(site):  # noqa: F811
    j, c, _ = site
    for role in ("Manager", "Billing"):
        p = Person(id=f"x{role}", name=f"Sam {role}", kind="team", email=f"{role.lower()}9@example.com", role=role)
        p.tags = {role: [roles.ALL]}
        _fake(j).team.append(p)
        sign_in(j, c, p.email)
        assert c.get("/dashboard/titles").status_code == 404
        assert c.post("/dashboard/titles/cell", data={"vin": vin(1), "field": "etf"}).status_code == 404
        assert "/dashboard/titles" not in c.get("/dashboard").text


def test_reads_sold_cars_from_kintone_by_field_name():
    form = {"Title_Status": ("Title Status", "DROP_DOWN"), "TN": ("Title Notes (Bobbi)", "MULTI_LINE_TEXT"),
            "SN": ("Sold/Title Notes (Diane)", "MULTI_LINE_TEXT"), "Turned": ("Title Turned In", "DATE"),
            "FU": ("Title Follow Up", "DATE"), "PA": ("PA Title Number", "SINGLE_LINE_TEXT"), "Sold": ("Sold Date", "DATE"),
            "Net": ("Net Sold For", "CALC"), "Pay": ("Floorplan Payoff", "NUMBER"), "ETF": ("ETF or Check", "NUMBER"),
            "Un": ("Unapplied Funds", "CALC"), "vin": ("VIN", "SINGLE_LINE_TEXT")}
    codes = purchase.find_codes({c: t for c, (_, t) in form.items()}, {c: lbl for c, (lbl, _) in form.items()})
    assert (codes["title_status"], codes["title_notes_bobbi"], codes["title_notes_diane"]) == ("Title_Status", "TN", "SN")
    assert (codes["title_turned_in"], codes["title_follow_up"], codes["pa_title_number"]) == ("Turned", "FU", "PA")
    asked = []

    def handler(req):
        if req.url.path.endswith("fields.json"):
            return httpx.Response(200, json={"properties": {c: {"label": lbl, "type": t} for c, (lbl, t) in form.items()}})
        asked.append(dict(req.url.params))
        return httpx.Response(200, json={"records": [{"$id": {"value": "7"}, "vin": {"value": vin(9)},
                                                      "Sold": {"type": "DATE", "value": "2026-12-04"},
                                                      "Title_Status": {"type": "DROP_DOWN", "value": "NO"}}]})
    k = RealKintone(Config(), httpx.Client(base_url="https://x", transport=httpx.MockTransport(handler)))
    got = k.sold_records(date(2026, 6, 24))
    assert got[0]["vin"] == vin(9) and got[0]["sold_date"] == "2026-12-04" and got[0]["purchase"]["title_status"] == "NO"
    assert asked[0]["query"].startswith('Sold >= "2026-06-24" and status not in ("IN STOCK", "PENDING")')
    assert "TN" in [v for f, v in asked[0].items() if f.startswith("fields[")]


def test_kintone_trouble_still_shows_the_page(make):
    j = make()

    class Down:
        def sold_records(self, since):
            raise RuntimeError("Kintone 520")
    j.kintone_raw = Down()
    page = T.render(j, j.k.snapshot())
    assert "couldn&#x27;t be read" in page or "couldn't be read" in page
    assert "Kintone 520" in page


def test_typed_status_shows_on_the_auction_sheet_and_cost_review(make, clock):
    from jimmy import auctionsheet, costreview
    j = make()
    sale = date(2026, 12, 29)
    add_car(j, 1, target_sale=sale, details={"Title_Status": "NO"}, purchase={"title_status": "NO"})
    j.db.put(auctionsheet.KEY_FIELD + "title", "Title_Status")

    def seen():
        snap = j.k.snapshot()
        row = next(r for r in auctionsheet.build(j, snap, sale).rows if r["_car"] == "t1")
        f = costreview.figures(j, snap, [snap.car("t1")])["t1"]
        return row["title"], f.title, costreview._title_in(f)
    assert seen() == ("NO", "NO", False)
    assert edit(j, 1, "title_status", "VALIDATED")["ok"]
    assert seen() == ("VALIDATED", "VALIDATED", True)


# ---- following each title (Marc, Dec 26: "Build it, 7 days") ------------------------------------------------
def _ids(j, who=None):
    snap = j.k.snapshot()
    return {t.id: t for t in T.tasks(j, snap, snap.person(who or j.cfg.escalation_owner))}


def test_a_car_with_no_title_goes_on_the_list_seven_days_after_we_buy_it(make, clock):
    clock.set(2027, 1, 11, 9)  # a Monday
    j = make()
    _fake(j).cars.clear()
    add_car(j, 1, purchase_date=date(2027, 1, 5))  # 6 days
    add_car(j, 2, purchase_date=date(2027, 1, 4))  # 7 days
    add_car(j, 3, purchase_date=date(2027, 1, 1), purchase={"title_status": "YES"})
    add_car(j, 4, purchase_date=None)  # can't count its days, so it isn't missed
    assert {v[-1] for v, r in by_vin(j).items() if r["chase"]} == {"2", "4"}
    t = _ids(j)["titles:chase"]
    assert t.title.startswith("2 cars without a title") and "000002 (7 days)" in t.detail and "000001" not in t.detail
    # a follow up date takes it off until that day
    assert edit(j, 2, "follow_up", "01/14/2027")["ok"] and edit(j, 4, "title_status", "YES")["ok"]
    assert not {"titles:chase", "titles:due"} & set(_ids(j))
    clock.set(2027, 1, 14, 9)
    r = by_vin(j)
    assert r[vin(2)]["due"] and not r[vin(2)]["chase"] and r[vin(1)]["chase"]
    # the days are a setting
    assert "Saved" in T.save_settings(j, "Marc", {"chase_days": "14", "presale_days": "2"})
    assert not by_vin(j)[vin(1)]["chase"]
    assert "Not saved" in T.save_settings(j, "Marc", {"chase_days": "soon", "presale_days": "2"}) and T.chase_days(j) == 14


def test_follows_a_title_from_received_to_nextgear_to_the_auction(make, clock):
    clock.set(2027, 1, 11, 9)
    j = make()
    _fake(j).cars.clear()
    add_car(j, 1, purchase={"purchase_kind": "Floorplan", "title_status": "BANK"})
    add_car(j, 2, purchase={"purchase_kind": "Cash"})

    def at(n):
        text, buttons = T.track(by_vin(j)[vin(n)])
        return text, [k for k, _ in buttons]
    assert at(1) == ("At the bank", ["received"]) and at(2) == ("We don't have it", ["received"])
    a = edit(j, 1, "received", "2027-01-11")
    assert a["ok"] and "YES" in a["msg"] and "Next: NextGear" in a["where"]
    assert at(1) == ("We have it. Next: NextGear", ["sent_ng", "turned_in"])
    edit(j, 1, "sent_ng", "2027-01-11")
    assert at(1) == ("At NextGear since 1/11/27", ["turned_in"])
    edit(j, 1, "turned_in", "2027-01-11")
    assert at(1) == ("At the auction since 1/11/27", [])
    # Title Status typed YES counts as received today
    assert "Title Received is today" in edit(j, 2, "title_status", "YES")["msg"]
    assert by_vin(j)[vin(2)]["vals"]["received"] == "2027-01-11" and at(2)[0] == "We have it. Next: the auction"
    assert not edit(j, 2, "sent_ng", "2027-01-12")["ok"]  # not come yet


def test_pre_sale_list_follows_the_sale_day_and_leaves_out_what_nextgear_has(make, clock):
    clock.set(2026, 12, 24, 9)  # Thursday; the next sale moved to Tue 12/29, so two working days before is Fri 12/25
    j = make()
    _fake(j).cars.clear()
    sale = date(2027, 1, 1)  # still set to the Friday: counts as Tuesday
    add_car(j, 1, target_sale=sale)
    add_car(j, 2, target_sale=sale, purchase={"title_status": "YES"})
    add_car(j, 3, target_sale=sale, purchase={"title_status": "YES", "title_turned_in": "2026-12-20"})
    add_car(j, 4, target_sale=sale, purchase={"title_status": "YES", "purchase_kind": "Floorplan"})
    add_car(j, 5, target_sale=date(2027, 1, 8))
    edit(j, 4, "sent_ng", "2026-12-20")
    assert T.next_sale(j) == date(2026, 12, 29) and T.presale_from(j, date(2026, 12, 29)) == date(2026, 12, 25)
    assert {v[-1] for v, r in by_vin(j).items() if r["presale"]} == {"1", "2", "4"}
    assert "titles:presale" not in _ids(j)
    clock.set(2026, 12, 25, 9)
    t = _ids(j)["titles:presale"]
    assert t.title == "2 titles not at the auction for Tue 12/29" and not t.urgent
    assert "don't have: 000001" in t.detail and "take in: 000002" in t.detail and "1 more is at NextGear" in t.detail
    clock.set(2026, 12, 28, 9)
    assert _ids(j)["titles:presale"].urgent
    snap = j.k.snapshot()
    pulled.pull(j, snap, snap.car("t1"), date(2026, 12, 29), "Title or paperwork", "", "Ben Catanese", "by hand")
    edit(j, 2, "turned_in", "2026-12-28")
    assert "titles:presale" not in _ids(j)  # only NextGear's is left


def test_columns_sort_and_show_the_buyer(make, clock):
    clock.set(2027, 1, 11, 9)
    j = make()
    _fake(j).cars.clear()
    add_car(j, 1, buyer="Ben Darrah", source="Manheim PA")
    page = T.render(j, j.k.snapshot(), b="stock_no")
    for k in ("days", "source", "purchase_type", "buyer", "where"):
        assert f"<th data-s={k} " in page
    assert "Ben Darrah" in page and "41 days" in page


def test_only_owners_change_the_titles_settings(site):  # noqa: F811
    j, c, _ = site
    p = Person(id="t32", name="Tina Titles", kind="team", email="tina@example.com")
    p.tags = {"Titles": [roles.ALL]}
    _fake(j).team.append(p)
    sign_in(j, c, p.email)
    c.post("/dashboard/titles/settings", data={"chase_days": "30", "presale_days": "2"})
    assert T.chase_days(j) == 7
