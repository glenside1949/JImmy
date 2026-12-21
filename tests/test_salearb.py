"""Sale arbitrations: a buyer arbitrated a car we sold, with what it cost (Marc, Dec 21)."""
from datetime import date

from jimmy import carpage, costs, purchase, salearb as S, todo
from jimmy.models import Car
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inspections import _fake

VIN = "1FTEW1EG3HFC00001"
NOTES = ("BW-RSTK-26-12 - B/W 10/30 - B/W 12/4 === UNDONE 1 === SALE: 10/30/26 OVE - $15,700 BUYER: SAMPLE MOTORS "
         "CLAIM: 111 REASON: CONDITION - ROOF PEELING RESULT: BUYER WITHDREW / BUYBACK 11/11 TAKEN BACK: $15,575 NET "
         "CHARGES: OFFSITE CR $37.50 / NG REFLOOR FEES $45.00 / TOTAL $82.50 === UNDONE 2 === SALE: 12/4/26 MANHEIM PA "
         "8-57 - $14,800 BUYER: TEST FORD CLAIM: 222 REASON: MECHANICAL - TRANSFER CASE NOISE RESULT: BUYER WITHDREW / "
         "BUYBACK 12/7 CHARGES: NG REFLOOR FEES $45.00 / TOTAL $45.00 === TOTAL UNDONE SALE CHARGES: $127.50 ===")

CSV = ('"Days","IN STOCK","Sold Date","YEAR","MAKE","MODEL & TRIM","VIN","Stock Number","Source","Arbitration",'
       '"Arbitration Notes","ARB Status[Mechanical]","ARB Status[Title]","Inventory Update","Inventory Review Notes",'
       '"Arbitration Deduction","PURCHASE PRICE","Vehicle Location"\n'
       f'"76","10/06/2026","","2017","FORD","F150 XLT","{VIN}","5001","GARDEN SPOT","YES - BUYER WITHDREW",'
       f'"{NOTES}","1",,"","12.16 MAA 705","","11345","MAA - At Sale to Run"\n'
       '"0","01/01/1900","01/01/1900","2015","NISSAN","ALTIMA","1N4BL3APXFC000002","5002B","PRIVATE","YES - BUYER WITHDREW",'
       '"BW-RSTK-26-11 - ARB B/W 11/6",,"1","Consolidated into #1","","","0","SOLD"\n'
       '"3","11/03/2026","11/06/2026","2015","NISSAN","ALTIMA","1N4BL3APXFC000002","5002","PRIVATE","YES - BUYER WITHDREW",'
       '"BW-RSTK-26-11 - ARB B/W 11/6",,"1","","TITLE ISSUE","","6500","SOLD"\n')


def _car(j, cid="c9", stock="5001", vin=VIN, purchase=None):
    _fake(j).cars.append(Car(id=cid, stock=stock, vin=vin, year="2017", make="Ford", model="F150 XLT",
                             purchase_date=date(2026, 10, 6), source="Garden Spot", purchase_price=11345,
                             buyer="Ben Catanese", purchase=purchase or {}))
    return cid


def test_reads_the_offices_notes():
    cs = S.parse_notes(NOTES, date(2026, 12, 21))
    assert [c["sale_on"] for c in cs] == ["2026-10-30", "2026-12-04"]  # B/W dates match the UNDONE blocks
    a, b = cs
    assert a["sale_price"] == 15700 and a["buyer"] == "SAMPLE MOTORS" and a["claim_no"] == "111"
    assert a["reason_type"] == "Condition" and a["outcome"] == S.WITHDREW and a["returned_on"] == "2026-11-11"
    assert a["charges"] == 82.5 and a["resale_on"] == "2026-12-04" and a["resale_price"] == 14800
    assert b["reason_type"] == "Mechanical" and b["charges"] == 45 and b["returned_on"] == "2026-12-07"
    # plain B/W dates, no year: the restock code's year
    cs = S.parse_notes("BW-RSTK-26-09 - ARB B/W 8/21 - RESOLD MAA 8/21 - ARB B/W 6/12 - ARB B/W 4/3", date(2026, 12, 21))
    assert [c["sale_on"] for c in cs] == ["2026-04-03", "2026-06-12", "2026-08-21"]
    assert cs[0]["resale_on"] == "2026-06-12" and cs[-1].get("resale_on") is None
    assert S.outcome_of("YES - BUYER WITHDREW") == S.WITHDREW and S.outcome_of("No") == ""
    assert S.outcome_of("Yes - adjustment") == S.ADJUSTED and S.outcome_of("Yes") == S.PENDING


def test_csv_twins_give_way_to_the_real_row():
    recs = {r["vin"]: r for r in S.parse_csv(CSV.encode())}
    assert len(recs) == 2
    alt = recs["1N4BL3APXFC000002"]
    assert alt["stock"] == "5002" and alt["purchase_price"] == 6500 and alt["statuses"] == ["Title"]


def test_import_costs_and_typed_values_stay(make):
    j = make()
    cid = _car(j)
    snap = j.k.snapshot()
    msg = S.import_csv(j, snap, "Marc", "ARB Import.csv", CSV.encode())
    assert "2 cars" in msg and "3 new claims" in msg
    rs = S.rows(j, VIN)
    assert len(rs) == 2 and all(r["car_id"] == cid for r in rs) and rs[-1]["kintone"]["location"] == "MAA - At Sale to Run"
    # a repair on the car after the second buyback counts toward that claim
    costs.add(j, snap.car(cid), "Billing", {"kind": "Service", "amount": "1400", "paid_on": "2026-12-10",
                                            "paid_by": "Vendor bill", "paid_to": "Cottman"})
    im = S.impact(j, rs[-1], snap.car(cid))
    assert im["repairs"] == 1400 and im["charges"] == 45 and im["still_back"]
    days = (j.today() - date(2026, 12, 7)).days
    assert im["days"] == days and im["hold"] == days * 27
    first = S.impact(j, rs[0], snap.car(cid))
    assert first["drop"] == 900 and first["days"] == 23 and first["total"] == 82.5 + 900 + 23 * 27
    # the sold car (not in Kintone's open list) is still there, with no holding cost guessed
    sold = S.rows(j, "1N4BL3APXFC000002")[0]
    assert sold["car_id"] == "" and S.impact(j, sold, None)["hold"] is None
    # typed in Jimmy wins over a later import
    assert S.update(j, rs[-1]["id"], "Marc", {"charges": "500", "note": "Called Manheim"}) == "Saved."
    S.import_csv(j, snap, "Marc", "again.csv", CSV.encode())
    r = S.get(j, rs[-1]["id"])
    assert r["charges"] == 500 and r["notes"][0]["text"] == "Called Manheim" and len(S.rows(j)) == 3
    assert "Not saved" in S.update(j, r["id"], "Marc", {"sale_price": "lots"})


def test_live_kintone_fields_and_purchase_items_stay_apart(make):
    fields = {"ARB_Req": "DATE", "ARB_Notes": "MULTI_LINE_TEXT", "Arbitration": "DROP_DOWN",
              "Arbitration_Notes": "MULTI_LINE_TEXT", "ARB_Status": "CHECK_BOX", "Arbitration_Deduction": "NUMBER"}
    labels = {"ARB_Req": "Purchase ARB Requested", "ARB_Notes": "Purchase ARB Notes", "Arbitration": "Arbitration",
              "Arbitration_Notes": "Arbitration Notes", "ARB_Status": "ARB Status",
              "Arbitration_Deduction": "Arbitration Deduction"}
    codes = purchase.find_codes(fields, labels)
    assert codes["arb_requested"] == "ARB_Req" and codes["arb_notes"] == "ARB_Notes"
    assert codes["sale_arb"] == "Arbitration" and codes["sale_arb_notes"] == "Arbitration_Notes"
    assert codes["sale_arb_status"] == "ARB_Status" and codes["sale_arb_deduction"] == "Arbitration_Deduction"
    j = make()
    cid = _car(j, purchase={"sale_arb": "YES - ADJUSTMENT", "sale_arb_status": "Title",
                            "sale_arb_deduction": "1000"})
    assert S.sync(j, j.k.snapshot()) == 1
    r = S.rows(j, VIN)[0]
    assert r["outcome"] == S.ADJUSTED and r["adjustment"] == 1000 and r["reason_type"] == "Title" and r["car_id"] == cid
    assert S.sync(j, j.k.snapshot()) == 0


def test_page_log_a_claim_and_the_list(site):  # noqa: F811
    j, c, roles = site
    cid = _car(j)
    sign_in(j, c, "boss@example.com")
    r = c.get("/dashboard/salearb")
    assert r.status_code == 200 and "Sales ARB" in r.text and "No sale arbitrations yet" in r.text
    r = c.post("/dashboard/salearb", data={"action": "add", "car": "5001", "sale_on": "2026-12-18", "sale_price": "14800",
                                           "reason_type": "Mechanical", "reason": "Trans slips"})
    assert r.status_code == 200 and "is on the list" in r.text
    row = S.rows(j, VIN)[0]
    assert row["outcome"] == S.PENDING and row["sale_price"] == 14800 and row["assigned_to"]
    snap = j.k.snapshot()
    who = snap.person(row["assigned_to"])
    ts = [t for t in todo.tasks_for(j, snap, who) if t.id.startswith("sarb:")]
    assert len(ts) == 1 and ts[0].group == "Sale arbitration" and todo._task_car(j, snap, ts[0]).id == cid
    r = c.post("/dashboard/salearb", data={"action": "save", "id": str(row["id"]), "outcome": S.WITHDREW,
                                           "returned_on": "2026-12-19", "charges": "650"})
    assert S.get(j, row["id"])["outcome"] == S.WITHDREW
    assert not [t for t in todo.tasks_for(j, snap, who) if t.id.startswith("sarb:")]
    page = c.get("/dashboard/salearb").text
    assert "back in stock" in page and "$650 undone charges" in page and "Mechanical" in page
    r = c.post("/dashboard/salearb/import", files={"file": ("ARB.csv", CSV.encode(), "text/csv")})
    assert "Imported 2 cars" in r.text


def test_car_page_card_team_only(make):
    j = make()
    cid = _car(j)
    snap = j.k.snapshot()
    S.import_csv(j, snap, "Marc", "x.csv", CSV.encode())
    car = snap.car(cid)
    page = carpage.render(j, snap, car, "/dashboard/car/x/y", viewer=snap.person("Ben Catanese"))
    assert "id=salearb" in page and "Arbitrated <b>2</b> times" in page
    assert "id=salearb" not in carpage.render(j, snap, car, "/car/x/y", viewer=snap.person("Sample Mechanic"))


def test_sale_arb_role_signs_in_to_its_page_only(site):  # noqa: F811
    from jimmy import roles
    from jimmy.models import Person
    j, c, roles_ = site
    _car(j)
    kev = Person(id="t30", name="Kevin Parts", kind="team", mobile="717-555-0230", role="Parts",
                 email="kevin@example.com")
    _fake(j).team.append(kev)
    assert c.post("/dashboard/login", data={"email": "kevin@example.com"}).status_code == 200
    assert not S.handles(j, kev)
    kev.tags = {"Parts": ["Salem"], "Sale ARB": [roles.ALL]}
    assert S.handles(j, kev) and roles.main_role(kev.tags) == "Parts"
    sign_in(j, c, "kevin@example.com")
    r = c.get("/dashboard/salearb")
    assert r.status_code == 200 and "Sales ARB" in r.text and "Kevin Parts" in r.text
    assert "/dashboard/costs" not in r.text and "Recon board" not in r.text  # menu: their page and Help
    for path in ("/dashboard", "/dashboard/costs", "/dashboard/arbitration", "/dashboard/people"):
        got = c.get(path, follow_redirects=False)
        assert got.status_code == 303 and got.headers["location"] == "/dashboard/salearb", path
    r = c.post("/dashboard/salearb", data={"action": "add", "car": "5001", "sale_on": "2026-12-18"})
    assert "is on the list" in r.text and S.rows(j, VIN)[0]["assigned_to"] == "Kevin Parts"
    got = c.post("/dashboard/salearb/import", files={"file": ("a.csv", CSV.encode(), "text/csv")})
    assert len(S.rows(j)) == 1  # import is for owners and managers
    assert c.post("/dashboard/costs", data={}, follow_redirects=False).status_code == 303
    # Purchase ARB too: both pages
    kev.tags["Arbitration"] = [roles.ALL]
    assert c.get("/dashboard/arbitration").status_code == 200


def _log_xlsx() -> bytes:
    import io
    from datetime import datetime

    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Email Sent (ET)", "Year", "Make", "Model", "VIN", "Stock", "Sale Date", "Arbitration Date",
               "Sale-to-ARB Days", "Buyer Name", "B/W Reason", "MAA Notes", "Fee Date 1", "Fee Note 1", "Fee Amount 1"])
    ws.append([datetime(2026, 12, 6, 8), 2026, "FORD", "F150 XLT", VIN, "5001", datetime(2026, 12, 4), datetime(2026, 12, 5),
               1, "TEST FORD", "TRANSFER CASE NOISE", "CLAIM IS CLOSED AS BUYER WITHDREW - SELLER BUYBACK.",
               datetime(2026, 12, 7), "Transportation - Mechanical : Other", 650])
    old = wb.create_sheet("OLD REP")
    old.append(["Email Sent (ET)", "Year", "Make", "Model", "VIN", "B/W Reason", "MAA Notes", "Fee Date 1", "Fee Note 1",
                "Fee Amount 1"])
    old.append([datetime(2025, 3, 3, 9), 2019, "DODGE", "DURANGO", "1C4RDJDG7KC000003", "REAR SEAT RIPPED",
                "CLOSING BUYER BOUGHT WITH AN ADJUSTMENT OF $750.00 FROM GLENSIDE. (EARLIER: I WILL ASK)", None, None, None])
    old.append([datetime(2024, 5, 1, 9), 2017, "GMC", "SIERRA", "3GTU2PEJ1HG000004", "ENGINE CODES", "CLOSED BUYER BOUGHT. "
                "INVALID CLAIM.", None, None, None])
    old.append([datetime(2024, 6, 1, 9), 2015, "GMC", "TERRAIN", "2GKFLVEK2F6000005", "FRAME RUSTED THRU",
                "THIS IS BACK HERE CONFIRMED", datetime(2024, 6, 3), "Transportation (no category given)", 300])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_claim_log_import_matches_kintone_claims(make):
    j = make()
    cid = _car(j)
    snap = j.k.snapshot()
    S.import_csv(j, snap, "Marc", "x.csv", CSV.encode())
    before = len(S.rows(j))
    msg = S.import_claim_log(j, snap, "Marc", "ARB-CLAIM-LOG.xlsx", _log_xlsx())
    assert "Read 4 claims" in msg and "3 new, 1 matched" in msg, msg
    assert len(S.rows(j)) == before + 3
    dec = next(r for r in S.rows(j, VIN) if r["sale_on"] == "2026-12-04")
    assert dec["charges"] == 650  # charges follow the newest source
    assert dec["buyer"] == "TEST FORD" and dec["car_id"] == cid and "Claim log" in dec["origin"]
    adj = S.rows(j, "1C4RDJDG7KC000003")[0]
    assert adj["outcome"] == S.ADJUSTED and adj["adjustment"] == 750 and adj["arb_on"] == "2025-03-03"
    assert adj["sale_on"] in ("", None) and adj["reason_type"] == "Condition"
    assert S.rows(j, "3GTU2PEJ1HG000004")[0]["outcome"] == S.DENIED
    frame = S.rows(j, "2GKFLVEK2F6000005")[0]
    assert frame["outcome"] == S.WITHDREW and frame["charges"] == 300 and frame["reason_type"] == "Structural"
    # again: nothing new
    assert "0 new" in S.import_claim_log(j, snap, "Marc", "again.xlsx", _log_xlsx())


def test_undecided_source_never_undoes_an_outcome(make):
    j = make()
    _car(j)
    S.put(j, VIN, {"sale_on": "2026-11-27", "outcome": S.WITHDREW}, "Kintone")
    S.put(j, VIN, {"sale_on": "2026-11-27", "outcome": S.PENDING, "buyer": "X"}, "Claim log")
    r = S.rows(j, VIN)[0]
    assert r["outcome"] == S.WITHDREW and r["buyer"] == "X"
    S.put(j, VIN, {"sale_on": "2026-11-27", "outcome": S.ADJUSTED}, "Claim log")
    assert S.rows(j, VIN)[0]["outcome"] == S.ADJUSTED
