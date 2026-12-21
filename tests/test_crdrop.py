"""CR drops: sale CR lower than the CR we bought on goes on Rob's list (Marc, Dec 18)."""
from datetime import date

from jimmy import carpage, crdrop as C, priority, purchase, todo
from jimmy.models import Car, Person
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inspections import _fake


def _car(j, cid="c9", stock="4999", incoming="4.9", spent=3500):
    _fake(j).cars.append(Car(id=cid, stock=stock, vin=f"1HGCM82633A00{stock}", year="2019", make="Honda",
                             model="Accord EX", purchase_date=date(2026, 12, 1), target_sale=date(2026, 12, 18),
                             buyer="Ben Catanese", source="JL Freed", total_recon_cost=spent,
                             purchase={"cr_score": incoming} if incoming else {}))
    return cid


def _rob(j):
    _fake(j).team.append(Person(id="t20", name="Rob Owner", kind="team", mobile="717-555-0220", role="Owner"))


def test_parse_cr():
    assert C.parse_cr("4.9") == 4.9 and C.parse_cr("4.8 Clean") == 4.8 and C.parse_cr("49") == 4.9
    assert C.parse_cr("3,5") == 3.5 and C.parse_cr("") is None and C.parse_cr("n/a") is None
    assert C.parse_cr("72") is None and C.parse_cr(None) is None


def test_typed_drop_goes_to_rob_with_dollars_and_text(make):
    j = make()
    _rob(j)
    cid = _car(j)
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")
    msg = C.type_sale(j, snap, snap.car(cid), ben, "4.7")
    assert "0.2 under the 4.9" in msg and "Rob Owner" in msg
    r = C.for_car(j, cid)
    assert r["status"] == C.TO_FIGHT and r["incoming"] == 4.9 and r["sale"] == 4.7 and r["est_cost"] == 500
    assert r["assigned_to"] == "Rob Owner"
    sent = [m for m in j.db.messages() if m["direction"] == "out" and "CR DROP" in (m["body"] or "")]
    assert sent and sent[-1]["person"] == "Rob Owner" and "$3,500 recon" in sent[-1]["body"] and "$500" in sent[-1]["body"]
    # same numbers again: nothing new
    C.type_sale(j, snap, snap.car(cid), ben, "4.7")
    assert len(C.rows(j)) == 1
    # Rob's list: a Fight CR drop item, ranked by what it costs
    rob = snap.person("Rob Owner")
    ts = [t for t in todo.tasks_for(j, snap, rob) if t.id.startswith("crd:")]
    assert len(ts) == 1 and ts[0].group == "Fight CR drop" and ts[0].urgent and "About $500" in ts[0].detail
    assert todo._task_car(j, snap, ts[0]).id == cid
    ranked = priority.rank(j, snap, todo.tasks_for(j, snap, rob), rob)
    top = next(t for t in ranked if t.id.startswith("crd:"))
    assert top.score == 500 and "about $500" in top.why


def test_bigger_drop_ranks_first(make):
    j = make()
    _rob(j)
    a, b = _car(j, "c9", "4999"), _car(j, "c8", "4888", incoming="4.5")
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")
    C.type_sale(j, snap, snap.car(a), ben, "4.8")  # 0.1 = $250
    C.type_sale(j, snap, snap.car(b), ben, "3.9")  # 0.6 = $1,500
    rob = snap.person("Rob Owner")
    ranked = [t for t in priority.rank(j, snap, todo.tasks_for(j, snap, rob), rob) if t.id.startswith("crd:")]
    assert [t.score for t in ranked] == [1500, 250]


def test_no_drop_no_flag_and_raise_closes(make):
    j = make()
    _rob(j)
    cid = _car(j)
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")
    C.type_sale(j, snap, snap.car(cid), ben, "4.9")
    assert C.for_car(j, cid) is None
    C.type_sale(j, snap, snap.car(cid), ben, "4.6")
    assert C.for_car(j, cid)["status"] == C.TO_FIGHT and C.for_car(j, cid)["est_cost"] == 750
    msg = C.type_sale(j, snap, snap.car(cid), ben, "4.9")
    assert "Raised" in msg and C.for_car(j, cid)["status"] == C.RAISED


def test_list_updates_move_status(make):
    j = make()
    _rob(j)
    cid = _car(j)
    snap = j.k.snapshot()
    C.type_sale(j, snap, snap.car(cid), snap.person("Ben Catanese"), "4.7")
    did = C.for_car(j, cid)["id"]
    rob = snap.person("Rob Owner")
    assert C.act(j, snap, snap.person("Dan Driver"), {"action": "save", "id": str(did)}).startswith("Only")
    assert C.act(j, snap, rob, {"action": "save", "id": str(did), "status": C.TO_FIGHT, "disputed_on": "12/18/2026",
                                "note": "Sent before photos to Manheim"}) == "Saved."
    r = C.get(j, did)
    assert r["status"] == C.DISPUTED and r["notes"][0]["text"] == "Sent before photos to Manheim"
    assert not [t for t in todo.tasks_for(j, snap, rob) if t.id.startswith("crd:")]  # disputed today: off the list
    C.act(j, snap, rob, {"action": "save", "id": str(did), "status": C.DISPUTED, "result_cr": "4.8"})
    assert C.get(j, did)["status"] == C.RAISED and C.get(j, did)["result_cr"] == 4.8
    assert "must look like" in C.update(j, did, "Rob Owner", {"result_cr": "great"})


def test_role_wins_over_rob_and_kintone_field_is_read(make):
    j = make()
    _rob(j)
    _fake(j).team.append(Person(id="t21", name="Cara Claims", kind="team", mobile="717-555-0221", role="CR Disputes"))
    cid = _car(j)
    next(c for c in _fake(j).cars if c.id == cid).purchase["cr_sale"] = "4.4"
    snap = j.k.snapshot()
    assert C.sync(j, snap) == 1
    r = C.for_car(j, cid)
    assert r["assigned_to"] == "Cara Claims" and r["sale_source"] == "Kintone" and r["est_cost"] == 1250
    assert C.sync(j, snap) == 0


def test_no_rob_falls_back_to_escalation_owner_and_settings(make):
    j = make()
    cid = _car(j)
    snap = j.k.snapshot()
    assert "Not saved" in C.save_settings(j, "Marc Rubino", {"per_tenth": "x", "min_drop": "0.1"})
    C.save_settings(j, "Marc Rubino", {"per_tenth": "300", "min_drop": "0.2"})
    C.type_sale(j, snap, snap.car(cid), snap.person("Ben Catanese"), "4.8")
    assert C.for_car(j, cid) is None  # under the minimum
    C.type_sale(j, snap, snap.car(cid), snap.person("Ben Catanese"), "4.6")
    r = C.for_car(j, cid)
    assert r["est_cost"] == 900 and r["assigned_to"] == j.cfg.escalation_owner


def test_car_page_card_team_only(make):
    j = make()
    _rob(j)
    cid = _car(j)
    snap = j.k.snapshot()
    C.type_sale(j, snap, snap.car(cid), snap.person("Ben Catanese"), "4.7")
    car = j.k.snapshot().car(cid)
    page = carpage.render(j, snap, car, "/dashboard/car/x/y", viewer=snap.person("Ben Catanese"))
    assert "id=crdrop" in page and "down 0.2" in page and "name=sale_cr" in page
    assert "id=crdrop" not in carpage.render(j, snap, car, "/car/x/y", viewer=snap.person("Sample Mechanic"))


def test_purchase_finds_sale_cr_field_separately():
    fields = {"CR": "NUMBER", "Sale_CR": "NUMBER"}
    labels = {"CR": "Incoming CR", "Sale_CR": "Sale CR"}
    codes = purchase.find_codes(fields, labels)
    assert codes["cr_score"] == "CR" and codes["cr_sale"] == "Sale_CR"


def test_dashboard_page_and_car_form(site):  # noqa: F811
    j, c, roles = site
    _rob(j)
    cid = _car(j)
    sign_in(j, c, "boss@example.com")
    r = c.get("/dashboard/crdrops")
    assert r.status_code == 200 and "CR drops" in r.text
    r = c.post("/dashboard/crdrops", data={"action": "sale", "car": "4999", "sale_cr": "4.7"})
    assert r.status_code == 200 and C.for_car(j, cid)["sale"] == 4.7
    assert "4.9 → 4.7" in c.get("/dashboard/crdrops").text
    car = j.k.snapshot().car(cid)
    path = "/dashboard" + carpage.path(j.cfg, car)
    r = c.post(path + "/crdrop", data={"sale_cr": "4.9"}, follow_redirects=False)
    assert r.status_code == 303 and C.for_car(j, cid)["status"] == C.RAISED
    assert "crdrops" in c.get("/dashboard/settings/reports").text
