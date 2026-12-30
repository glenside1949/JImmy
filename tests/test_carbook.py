"""Jimmy keeps the car records himself: the copy from Kintone, the check, the switch, and everything after it (Marc, Dec 30)."""
import copy
import gzip
import json
import re
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from jimmy import backup, carbook, carcopy, carstatus
from jimmy.kintone import KintoneError, RealKintone
from jimmy.lean import LeanStore
from jimmy.models import Person
from tests.test_dashboard import sign_in, site  # noqa: F401

PROPS = {
    "Record_number": {"type": "RECORD_NUMBER", "label": "Record number"},
    "Updated_datetime": {"type": "UPDATED_TIME", "label": "Updated"},
    "stock_number": {"type": "SINGLE_LINE_TEXT", "label": "Stock Number"},
    "vin": {"type": "SINGLE_LINE_TEXT", "label": "VIN"},
    "year": {"type": "SINGLE_LINE_TEXT", "label": "Year"},
    "make": {"type": "SINGLE_LINE_TEXT", "label": "Make"},
    "model": {"type": "SINGLE_LINE_TEXT", "label": "Model"},
    "status": {"type": "DROP_DOWN", "label": "Status", "options": {o: {"label": o, "index": str(i)} for i, o in enumerate(("IN STOCK", "PENDING", "SOLD"))}},
    "in_stock": {"type": "DATE", "label": "In Stock"},
    "sold_date": {"type": "DATE", "label": "Sold Date"},
    "Sold_Price": {"type": "NUMBER", "label": "Sold Price"},
    "purchase_price": {"type": "NUMBER", "label": "Purchase Price"},
    "Fees": {"type": "NUMBER", "label": "Fees"},
    "All_in": {"type": "CALC", "label": "All in", "expression": "purchase_price + Fees", "format": "NUMBER"},
    "Tags": {"type": "CHECK_BOX", "label": "Tags", "options": {"Clean": {"label": "Clean", "index": "0"}, "Hail": {"label": "Hail", "index": "1"}}},
    "Carfax_Report": {"type": "FILE", "label": "Carfax Report"},
    "recon_steps": {"type": "SUBTABLE", "label": "Recon Steps", "fields": {
        "Type": {"type": "SINGLE_LINE_TEXT", "label": "Type"}, "Vendor": {"type": "SINGLE_LINE_TEXT", "label": "Vendor"},
        "Due": {"type": "DATE", "label": "Due"}, "Notes": {"type": "MULTI_LINE_TEXT", "label": "Notes"}}},
}
VINS = ["1HGCM82633A004352", "1M8GDM9AXKP042788", "5GZCZ43D13S812715"]


class Kintone:
    """A small stand-in for Kintone's web API: its own answers, not carbook's, so a mistake there shows."""

    def __init__(self, n_sold=0):
        self.recs, self.files, self.asked, self.writes = {}, {}, [], []
        self.now = datetime.now(timezone.utc) - timedelta(days=30)
        for i, vin in enumerate(VINS):
            self.add(i + 1, vin=vin, stock_number=vin[-6:], year="2020", make="Honda", model=f"M{i}", status=["IN STOCK", "PENDING", "SOLD"][i],
                     in_stock="2026-12-01", sold_date="2026-12-22" if i == 2 else "", purchase_price="10000", Fees="250", All_in="10250",
                     Tags=["Clean"])
        for i in range(n_sold):
            self.add(100 + i, stock_number=f"OLD{i}", vin=f"OLDVIN{i}", status="SOLD", sold_date="2020-01-05")
        self.attach(1, "Carfax_Report", "carfax.pdf", b"%PDF one")
        self.recs[1]["recon_steps"]["value"] = [{"id": "501", "value": {
            "Type": {"type": "SINGLE_LINE_TEXT", "value": "Detail"}, "Vendor": {"type": "SINGLE_LINE_TEXT", "value": ""},
            "Due": {"type": "DATE", "value": None}, "Notes": {"type": "MULTI_LINE_TEXT", "value": "wash\nwax"}}}]
        self.http = httpx.Client(base_url="https://kintone.test", transport=httpx.MockTransport(self.handle))

    def add(self, i, **v):
        rec = {"$id": {"type": "__ID__", "value": str(i)}, "$revision": {"type": "__REVISION__", "value": "1"}}
        for c, p in PROPS.items():
            rec[c] = {"type": p["type"], "value": v.get(c, [] if p["type"] in ("FILE", "SUBTABLE", "CHECK_BOX") else "")}
        rec["Record_number"]["value"] = str(i)
        self.recs[i] = rec
        self.touch(i)

    def touch(self, i, when=None):
        self.recs[i]["Updated_datetime"]["value"] = f"{when or self.now:%Y-%m-%dT%H:%M:00Z}"

    def attach(self, i, code, name, blob):
        key = f"kk{len(self.files)}"
        self.files[key] = blob
        self.recs[i][code]["value"].append({"fileKey": key, "name": name, "contentType": "application/pdf", "size": str(len(blob))})

    def find(self, q):
        if (m := re.search(r" ?limit (\d+)", q)):
            q, lim = q.replace(m.group(0), ""), int(m.group(1))
        else:
            lim = 100
        off = int(m.group(1)) if (m := re.search(r"offset (\d+)", q)) else 0
        q = re.sub(r"offset \d+", "", q).replace("order by $id asc", "").strip()
        out = []
        for i in sorted(self.recs):
            r = self.recs[i]

            def one(m):
                code, op, val = m.group(1), m.group(2), m.group(3)
                x = i if code == "$id" else str(r[code]["value"] or "")
                vals = [int(v) if code == "$id" else v for v in re.findall(r'"([^"]*)"', val) or [val]]
                return str({"in": x in vals, "not in": x not in vals, "=": x == vals[0], ">": x > vals[0], ">=": bool(x) and x >= vals[0]}[op])
            t = re.sub(r"([$\w]+) (not in|in|>=|=|>) (\([^)]*\)|\"[^\"]*\"|\d+)", one, q)
            assert not re.sub(r"True|False|and|or|[() ]", "", t), q
            if not t or eval(t):  # noqa: S307
                out.append(r)
        return out[off:off + lim], len(out)

    def handle(self, req):
        p, path = req.url.params, req.url.path
        self.asked.append((req.method, path, p.get("query", "")))
        if req.method != "GET":
            self.writes.append((path, json.loads(req.content)))
            return httpx.Response(200, json={"revision": "2", "id": "9"})
        if path.endswith("fields.json"):
            return httpx.Response(200, json={"properties": PROPS})
        if path.endswith("layout.json"):
            return httpx.Response(200, json={"layout": [{"type": "ROW", "fields": [{"type": "SINGLE_LINE_TEXT", "code": "vin"}]}]})
        if path.endswith("comments.json"):
            mine = [{"id": "1", "text": "Call the seller"}] if p["record"] == "1" else []
            return httpx.Response(200, json={"comments": mine, "older": False, "newer": False})
        if path.endswith("file.json"):
            return httpx.Response(200, content=self.files[p["fileKey"]]) if p["fileKey"] in self.files else httpx.Response(404, json={"code": "GAIA_BL01", "message": "no"})
        if path.endswith("record.json"):
            return httpx.Response(200, json={"record": copy.deepcopy(self.recs[int(p["id"])])})
        recs, n = self.find(p.get("query", ""))
        only = [v for k, v in p.multi_items() if k.startswith("fields[")]
        recs = [{k: v for k, v in r.items() if not only or k in only} for r in copy.deepcopy(recs)]
        return httpx.Response(200, json={"records": recs, "totalCount": str(n)})


class Bucket(dict):
    def put(self, key, blob, ctype):
        self[key] = blob

    def get(self, key):  # noqa: A003
        return self[key]


def wire(j, kin):
    """j on a "real" Kintone client, the way wiring.build does it."""
    j.cfg.kintone_car_app = "7"
    j.cfg.read_only = False
    j.photo_store = Bucket()
    raw = RealKintone(j.cfg, client=carbook.Client(j.cfg, j.db, j.photo_store, web=lambda: kin.http))
    j.kintone_raw, j.k = raw, LeanStore(j.cfg, j.db, raw, files=j.photo_store)
    return raw


@pytest.fixture
def kin(make):
    k = Kintone()
    j = make()
    wire(j, k)
    return j, k


def copied(j):
    j.db.put(carcopy.ON, "1")
    carcopy.tick(j)
    assert carcopy.state(j).get("error") == ""


def test_the_copy_has_every_car_file_and_comment_and_never_writes_to_kintone(kin):
    j, k = kin
    assert carcopy.tick(j) == "off" and not k.asked  # not before an owner starts it
    copied(j)
    p = carcopy.progress(j)
    assert (p["from_kintone"], p["files"], p["copied"], p["comments"]) == (3, 1, 1, 3)
    assert list(j.photo_store.values()) == [b"%PDF one"]
    k.recs[1]["model"]["value"] = "Civic"  # changed, added and deleted in Kintone meanwhile
    k.touch(1, datetime.now(timezone.utc))
    k.add(9, stock_number="NEW9", vin="NEWVIN9", status="IN STOCK")
    k.touch(9, datetime.now(timezone.utc))
    del k.recs[3]
    j.db.put(carcopy.STATE, json.dumps({**carcopy.state(j), "deleted_day": ""}))
    carcopy.tick(j)
    assert carbook.get_record(j.db, 1)["model"]["value"] == "Civic" and carbook.get_record(j.db, 9)
    assert carbook.get_record(j.db, 3) is None and carcopy.progress(j)["records"] == 3
    assert not k.writes


def test_a_copy_that_stops_halfway_carries_on(kin, monkeypatch):
    j, k = kin
    monkeypatch.setattr(carcopy, "DAY_LIMIT", 3)
    j.db.put(carcopy.ON, "1")
    carcopy.tick(j)
    n = len(k.asked)
    carcopy.tick(j)
    assert len(k.asked) - n <= 3  # today's questions are used up (only the form is asked for)
    monkeypatch.setattr(carcopy, "DAY_LIMIT", 6000)
    carcopy.tick(j)
    assert carcopy.progress(j)["copied"] == 1 and carcopy.state(j)["records_done"]


def test_files_are_not_called_copied_on_the_servers_own_disk(kin):
    from jimmy.photos import LocalPhotoStore
    j, _ = kin
    j.photo_store = LocalPhotoStore(j.cfg)
    copied(j)
    assert carcopy.progress(j)["copied"] == 0


def test_the_same_cars_come_out_both_ways_and_a_difference_stops_the_switch(kin):
    j, k = kin
    assert not carcopy.switch(j, "Marc")[0]  # nothing copied yet
    copied(j)
    r = carcopy.check(j)
    assert r["ok"] and r["open"] == 2 and r["sold"] == 1 and r["formulas"] == 1 and not r["off"]
    with j.db.engine.begin() as c:  # a copy that went wrong
        rec = carbook.get_record(j.db, 1)
        rec["make"]["value"] = "Hnda"
        c.execute(carbook.update(carbook.inv_records).where(carbook.inv_records.c.id == 1).values(record=json.dumps(rec)))
    r = carcopy.check(j)
    assert not r["ok"] and "make" in r["bad"]["004352"]
    done, said = carcopy.switch(j, "Marc")
    assert not done and not carbook.in_jimmy(j.db)
    k.touch(1, datetime.now(timezone.utc))
    assert carcopy.switch(j, "Marc")[0] and carbook.in_jimmy(j.db)


def test_a_formula_jimmy_gets_wrong_is_never_used(kin):
    j, k = kin
    k.recs[1]["All_in"]["value"] = "10251"
    copied(j)
    assert "All in" in carcopy.check(j)["off"]
    carcopy.switch(j, "Marc")
    j.kintone_raw.write_fields("1", {"Fees": "999"})
    assert carbook.get_record(j.db, 1)["All_in"]["value"] == "10251"


@pytest.fixture
def after(kin):
    j, k = kin
    copied(j)
    ok, said = carcopy.switch(j, "Marc")
    assert ok, said
    k.asked.clear()
    return j, k


def test_after_the_switch_nothing_asks_kintone_and_everything_still_saves(after):
    j, k = after
    raw = j.kintone_raw
    snap = j.k.snapshot()
    assert [c.stock for c in snap.cars] == ["004352", "042788"]
    car = snap.cars[0]
    assert car.steps[0].id == "1:501" and car.steps[0].notes == "wash\nwax"
    raw.update_step("1:501", {"vendor": "Shine Co"})
    new = raw.add_step("1", {"type": "Parts"})
    raw.reorder_steps("1", [new, "1:501"])
    raw.write_fields("1", {"Fees": "300", "Tags": ["Hail"]})
    raw.set_run_numbers("model", {"1": "R1", "2": "R2"})
    raw.attach_invoice("1:501", "inv.pdf", b"bill", "application/pdf") if "invoice_file" in PROPS["recon_steps"]["fields"] else None
    car = j.k.snapshot().cars[0]
    assert [(s.type, s.vendor) for s in car.steps] == [("Parts", ""), ("Detail", "Shine Co")]
    assert car.details["All_in"] == "10300" and car.details["Tags"] == "Hail" and car.model == "R1"
    raw.set_status("1", "SOLD", date(2027, 1, 8), 15000.0)
    assert [c.id for c in j.k.snapshot().cars] == ["2"]
    assert {r["car_id"] for r in raw.sold_records(date(2026, 12, 1))} == {"1", "3"}
    assert raw.one_car(vin=VINS[0]).status == "SOLD"
    assert [c.id for c in raw.sale_cars([], date(2027, 1, 8), [])] == ["1"]  # the auction results email
    raw.set_status("2", "VOIDED")  # the choice Kintone didn't have
    assert [r["car_id"] for r in raw.voided_records()] == ["2"]
    key = carbook.get_record(j.db, 1)["Carfax_Report"]["value"][0]["fileKey"]
    assert raw.download(key) == (b"%PDF one", "application/pdf")
    assert not k.asked and not k.writes
    assert set(carcopy.changed_here(j)) == {1, 2}


def test_two_people_saving_the_same_car(after):
    j, _ = after
    rev = carbook.get_record(j.db, 1)["$revision"]["value"]
    j.kintone_raw.write_fields("1", {"model": "A"})
    with pytest.raises(KintoneError, match="someone else changed"):
        j.kintone_raw._put("7", "1", {"model": {"value": "B"}}, rev)
    with pytest.raises(KintoneError, match="no field"):
        j.kintone_raw.write_fields("1", {"Nope": "x"})
    with pytest.raises(KintoneError, match="formula"):
        j.kintone_raw.write_fields("1", {"All_in": "1"})
    assert carbook.get_record(j.db, 1)["model"]["value"] == "A"


def test_a_copy_running_after_the_switch_never_writes_over_jimmys_cars(after):
    j, k = after
    j.kintone_raw.write_fields("1", {"model": "Jimmy's"})
    k.recs[1]["model"]["value"] = "Kintone's"
    k.touch(1, datetime.now(timezone.utc) + timedelta(minutes=5))
    k.add(20, stock_number="LATE", vin="LATEVIN", status="IN STOCK")
    k.touch(20, datetime.now(timezone.utc) + timedelta(minutes=5))
    carbook.store_copies(j.db, [copy.deepcopy(k.recs[1])])
    carcopy.tick(j)
    assert carbook.get_record(j.db, 1)["model"]["value"] == "Jimmy's"
    assert {(x["stock"], x["new"]) for x in carcopy.changed_there(j)} == {("004352", False), ("LATE", True)}
    assert "LATE" in carcopy.bring_in(j, "Marc")
    assert [c.stock for c in j.k.snapshot().cars] == ["004352", "042788", "LATE"]
    assert carbook.get_record(j.db, 1)["model"]["value"] == "Jimmy's"


def test_going_back_and_switching_again(after):
    j, k = after
    j.kintone_raw.write_fields("1", {"model": "Jimmy's"})
    cid = j.kintone_raw.add_car({"vin": "JJ", "stock_number": "JJ", "status": "IN STOCK"})
    assert int(cid) >= carbook.FIRST_ID
    assert "2 cars changed" in (said := carcopy.go_back(j, "Marc")) and "1 of them added" in said
    assert j.k.snapshot().cars[0].model == "M0"  # Kintone's own again
    ok, _ = carcopy.switch(j, "Marc")
    assert not ok  # everything is read again first
    carcopy.tick(j)
    ok, said = carcopy.switch(j, "Marc")
    assert ok, carcopy.json.loads(j.db.get(carcopy.CHECK))["bad"]


def test_past_ten_thousand_records(kin, monkeypatch):
    """Kintone refuses an offset over 10,000, and Glenside has 26,000 cars."""
    j, _ = kin
    big = Kintone(n_sold=10_700)
    raw = wire(j, big)
    got = raw._read_all("7", "", ["$id"])
    assert len(got) == len({r["$id"]["value"] for r in got}) == 10_703
    assert max(int(re.search(r"offset (\d+)", q).group(1)) for _, _, q in big.asked if "offset" in q) <= 10_000


def test_the_backup_has_every_car_and_cancelling_waits_for_it(after, tmp_path):
    j, _ = after
    j.cfg.backup_local_dir = str(tmp_path)
    j.db.clock = lambda: datetime.now(timezone.utc)
    assert not all(ok for ok, _ in carcopy.before_cancelling(j))
    up = {}

    class Up:
        def put(self, k, b):
            up[k] = b

        def get(self, k):  # noqa: A003
            return up[k]
    backup.run_backup(j.cfg, j.db, j.k, uploader=Up())
    name = next(n for n in up if n.endswith("inventory.jsonl.gz"))
    lines = [json.loads(x) for x in gzip.decompress(up[name]).splitlines()]
    assert [x["id"] for x in lines] == [1, 2, 3] and "Call the seller" in lines[0]["comments"]
    assert "car" not in json.loads(gzip.decompress(up[next(n for n in up if n.endswith("kintone.json.gz"))]))
    assert all(ok for ok, _ in carcopy.before_cancelling(j)), carcopy.before_cancelling(j)


def test_status_box_works_on_jimmys_records(after):
    j, _ = after
    c = j.k.snapshot().cars[0]
    j.cfg.owner_emails = "boss@example.com"
    boss = Person(id="o", name="Boss", kind="team", role="Owner", email="boss@example.com")
    ok, said = carstatus.set_status(j, boss, car_id=c.id, vin=c.vin, stock=c.stock, ymm="", old=c.status, new="PENDING")
    assert ok, said
    assert carbook.get_record(j.db, 1)["status"]["value"] == "PENDING"


def test_the_page_walks_an_owner_through_it(site):  # noqa: F811
    j, c, roles = site
    sign_in(j, c, "boss@example.com")
    assert "Practice mode" in c.get(carcopy.PATH).text
    j.k0, k = j.k, Kintone()
    fake = j.k
    j.kintone_raw = RealKintone(j.cfg, client=carbook.Client(j.cfg, j.db, None, web=lambda: k.http))
    j.cfg.kintone_car_app, j.cfg.read_only, j.photo_store = "7", False, Bucket()
    j.kintone_raw.http.files = j.photo_store
    assert j.k is fake
    page = c.get(carcopy.PATH).text
    assert "Kintone keeps the car records" in page and "Start copying" in page
    c.post(carcopy.PATH, data={"action": "start"})
    carcopy.tick(j)
    page = c.get(carcopy.PATH).text
    assert "Yes, every car matches." in page and "Switch to Jimmy" in page and "Don't cancel Kintone" in page
    c.post(carcopy.PATH, data={"action": "switch"})
    page = c.get(carcopy.PATH).text
    assert carbook.in_jimmy(j.db) and "Jimmy keeps the car records" in page and "Go back to Kintone" in page
    assert j.db.events("car_records_switched", last=1)[-1]["data"]["to"] == "jimmy"
    if roles.get("manager"):
        c.cookies.clear()
        sign_in(j, c, roles["manager"].email)
        assert c.get(carcopy.PATH).status_code == 404
