"""Arbitration flag at check-in and the Arbitration list (Marc, Dec 15)."""
from jimmy import arbitration as A, carpage, inspections as I, people, priority, todo
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inspections import _form, _new_car


def _checkin(j, cid, **extra):
    snap = j.k.snapshot()
    return I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN, _form(**extra), {})


def test_checkin_box_needs_a_reason_and_puts_car_on_list(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    html = I.form_html(j, snap, snap.car(cid), I.CHECKIN, "/car/x/y/inspect", "")
    assert "Arbitrate this car" in html and "name=arb_reason" in html
    assert "Arbitrate this car" not in I.form_html(j, snap, snap.car(cid), I.FINAL, "/car/x/y/inspect", "")
    ok, msg = _checkin(j, cid, arb="1", arb_reason=" ")
    assert not ok and "Arbitration: say why" in msg and not A.rows(j)
    ok, msg = _checkin(j, cid, arb="1", arb_reason="Frame damage not on the CR")
    assert ok and "Arbitration list" in msg
    r = A.for_car(j, cid)
    assert r["status"] == A.TO_SUBMIT and r["reason"] == "Frame damage not on the CR"
    assert r["flagged_by"] == "Ivy Inspector" and r["source"] == "check-in inspection" and r["inspection_id"]
    # the buyer (Ben) got a text about it
    sent = [m for m in j.db.messages() if m["direction"] == "out" and "ARBITRATE" in (m["body"] or "")]
    assert sent and sent[-1]["person"] == "Ben Catanese" and r["assigned_to"] == "Ben Catanese"
    assert "Ben Catanese was texted" in msg
    ev = next(e for e in j.db.events() if e["kind"] == "inspection_saved")
    assert ev["data"]["arbitrate"] == "Frame damage not on the CR"


def test_no_box_no_flag(make):
    j = make()
    cid = _new_car(j)
    ok, _ = _checkin(j, cid)
    assert ok and A.for_car(j, cid) is None


def test_list_edits_move_status_and_keep_notes(make):
    j = make()
    cid = _new_car(j)
    _checkin(j, cid, arb="1", arb_reason="Miles not as announced")
    aid = A.for_car(j, cid)["id"]
    snap = j.k.snapshot()
    boss = snap.person("Ben Catanese")
    assert A.act(j, snap, snap.person("Dan Driver"), {"action": "save", "id": str(aid)}).startswith("Only owners")
    msg = A.act(j, snap, boss, {"action": "save", "id": str(aid), "status": A.TO_SUBMIT, "submitted_on": "2026-12-15",
                               "requested": "$1,500", "note": "Sent photos to the auction"})
    assert msg == "Saved."
    r = A.get(j, aid)
    assert r["status"] == A.SUBMITTED and r["requested"] == 1500 and r["notes"][0]["text"] == "Sent photos to the auction"
    A.act(j, snap, boss, {"action": "save", "id": str(aid), "status": A.SUBMITTED, "submitted_on": "2026-12-15",
                          "requested": "1500", "received": "900", "received_on": "12/22/2026"})
    r = A.get(j, aid)
    assert r["status"] == A.RECEIVED and r["received"] == 900 and r["received_on"] == "2026-12-22"
    assert "dates must look like" in A.update(j, aid, "Ben Catanese", {"submitted_on": "next week"})
    kinds = [e["kind"] for e in j.db.events(car_id=cid)]
    assert "arb_flagged" in kinds and "arb_updated" in kinds and "arb_note" in kinds
    # car page: team sees it with the history; vendors never do
    car = j.k.snapshot().car(cid)
    page = carpage.render(j, snap, car, "/car/x/y", viewer=boss)
    assert "id=arbitration" in page and "Miles not as announced" in page and "$900" in page
    assert "Flagged for arbitration" in page and "Arbitration note" in page
    assert "id=arbitration" not in carpage.render(j, snap, car, "/car/x/y", viewer=snap.person("Sample Mechanic"))


def test_flag_again_adds_a_note_not_a_second_row(make):
    j = make()
    cid = _new_car(j)
    _checkin(j, cid, arb="1", arb_reason="Bad transmission")
    snap = j.k.snapshot()
    msg = A.act(j, snap, snap.person("Ben Catanese"), {"action": "flag", "car": "4999", "reason": "Also flood"})
    assert "already on the list" in msg and len(A.rows(j)) == 1 and "Also flood" in A.rows(j)[0]["notes"][0]["text"]
    assert "No car" in A.act(j, snap, snap.person("Ben Catanese"), {"action": "flag", "car": "nope", "reason": "x"})


def test_buyer_gets_submit_item_at_top_until_submitted(make):
    j = make()
    cid = _new_car(j)
    _checkin(j, cid, arb="1", arb_reason="Title brand not announced")
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")
    ts = [t for t in todo.tasks_for(j, snap, ben) if t.id.startswith("arb:")]
    assert len(ts) == 1 and ts[0].urgent and ts[0].group == "Submit arbitration"
    ranked = priority.rank(j, snap, todo.tasks_for(j, snap, ben), ben)
    assert ranked[0].id.startswith("arb:") and "Arbitration windows" in ranked[0].why
    assert todo._task_car(j, snap, ts[0]).id == cid
    assert not [t for t in todo.tasks_for(j, snap, snap.person("Ivy Inspector")) if t.id.startswith("arb:")]
    A.update(j, A.for_car(j, cid)["id"], "Ben Catanese", {"submitted_on": "2026-12-16"})
    assert not [t for t in todo.tasks_for(j, snap, ben) if t.id.startswith("arb:")]


def test_kintone_arb_field_shows_for_adding(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    car = next(c for c in getattr(j.k, "inner", j.k).cars if c.id == cid)
    car.purchase = {"arb_requested": "Yes", "arb_notes": "Seller hid a check engine light"}
    snap = j.k.snapshot()
    assert "Kintone says ARB requested (1)" in A.render(j, snap)
    A.act(j, snap, snap.person("Ben Catanese"), {"action": "kintone", "car_id": cid})
    r = A.for_car(j, cid)
    assert r["reason"] == "Seller hid a check engine light" and r["source"] == "Kintone ARB field"
    assert "Kintone says ARB requested" not in A.render(j, j.k.snapshot())


def test_dashboard_page_and_post_work_read_only(site):  # noqa: F811
    j, c, _ = site
    cid = _new_car(j)
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/arbitration")
    assert page.status_code == 200 and "Arbitration" in page.text and "Flag a car" in page.text
    j.cfg.read_only = True
    r = c.post("/dashboard/arbitration", data={"action": "flag", "car": "4999", "reason": "Engine knock"},
               follow_redirects=False)
    assert r.status_code == 303 and "on%20the%20list" in r.headers["location"]
    assert A.for_car(j, cid)["reason"] == "Engine knock"
    assert "Engine knock" in c.get("/dashboard/arbitration").text


def test_arbitration_duty_on_people_page_gets_the_car(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    assert not A.handles(j, sam)
    people.save(j, sam, snap.person("Ben Catanese"), "Manager", [], "", ["arbitration"])
    assert A.handles(j, sam) and not I.does(j, sam, I.CHECKIN)
    page = people.render(j, snap, snap.person("Ben Catanese"), "/dashboard")
    assert "Arbitration (submits" in page and "class=insp>Arbitration<" in page
    ok, msg = _checkin(j, cid, arb="1", arb_reason="Flood car")
    assert ok and "Sam Manager was texted" in msg
    snap = j.k.snapshot()
    assert [t.group for t in todo.tasks_for(j, snap, sam) if t.id.startswith("arb:")] == ["Submit arbitration"]
    assert not [t for t in todo.tasks_for(j, snap, snap.person("Ben Catanese")) if t.id.startswith("arb:")]
    # reassign on the list
    aid = A.for_car(j, cid)["id"]
    A.update(j, aid, "Ben Catanese", {"assigned_to": "Ben Catanese"})
    snap = j.k.snapshot()
    assert not [t for t in todo.tasks_for(j, snap, sam) if t.id.startswith("arb:")]
    assert [t for t in todo.tasks_for(j, snap, snap.person("Ben Catanese")) if t.id.startswith("arb:")]
    # submitted 7+ days ago with nothing received: a follow-up
    A.update(j, aid, "Ben Catanese", {"assigned_to": "Ben Catanese", "submitted_on": "2026-12-01"})
    ts = [t for t in todo.tasks_for(j, j.k.snapshot(), snap.person("Ben Catanese")) if t.id.startswith("arb:")]
    assert [t.group for t in ts] == ["Follow up arbitration"]
    # a Team tab role counts too
    sam.role = "Arbitration"
    assert A.handles(j, sam)


def test_table_is_created_in_a_fresh_database(tmp_path):
    import subprocess
    import sys
    code = ("from jimmy.db import DB\nfrom sqlalchemy import inspect\n"
            f"d = DB('sqlite:///{tmp_path}/x.db')\nd.create_all()\nprint('arbitrations' in inspect(d.engine).get_table_names())")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(__import__("pathlib").Path(__file__).parents[1]))
    assert out.stdout.strip() == "True", out.stderr
