"""Kintone Purchase ARB report brought onto the Arbitration list (Marc, Dec 21)."""
from jimmy import arbimport as X, arbitration as A, purchase
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inspections import _new_car

HEAD = ('"Days","IN STOCK","YEAR","MAKE","MODEL & TRIM","Stock Number","Miles","Buyer","Source","PURCHASE TYPE",'
        '"Inventory Review Notes","Vehicle Location","Purchase ARB Requested","Purchase ARB Notes",'
        '"Requested Adjustment","Kevin ARB Notes","Purchase ARB Completion Date"\n')


def _csv(*rows):
    return (HEAD + "".join(rows)).encode()


ROW = ('"6","12/15/2026","2019","HONDA","ACCORD EX","04999","86209","Ben","MANHEIM HATFIELD","FLOORED",'
       '"12.18- manheim says bad battery, retest","GLENSIDE SHOP","12/17/2026","harsh 2-3 shift","$750",'
       '"12.18- manheim says bad battery, retest",""\n')
GONE = ('"6","12/15/2026","2017","NISSAN","ROGUE","NOPE1","1","Danny","X","FLOORED","","","12/18/2026","x","","",""\n')


def test_report_adds_cars_once_with_notes_and_no_text(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    msg = X.upload(j, snap, "Marc", "Purchase ARb.csv", _csv(ROW, GONE))
    assert "2 added to the list (4999, NOPE1)" in msg and "1 of them are sold" in msg and "Nobody was texted" in msg
    sold = A.for_car(j, "stock:NOPE1")
    assert sold["status"] == A.SUBMITTED and A.car_facts(j, snap, "stock:NOPE1")["make"] == "Nissan"
    assert "sold (not in Kintone's open cars)" in A.render(j, snap)
    r = A.for_car(j, cid)
    assert r["status"] == A.SUBMITTED and r["submitted_on"] == "2026-12-17" and r["requested"] == 750
    assert r["reason"] == "harsh 2-3 shift" and r["source"] == X.SOURCE
    texts = [n["text"] for n in r["notes"]]
    # Kevin's and the review notes say the same thing: one note
    assert texts == ["Inventory Review Notes (Kintone): 12.18- manheim says bad battery, retest"]
    assert not [m for m in j.db.messages() if m["direction"] == "out"]
    # same file again: nothing changes
    assert "0 added" in X.upload(j, snap, "Marc", "again.csv", _csv(ROW)) and "1 unchanged" in X.upload(j, snap, "Marc", "a.csv", _csv(ROW))
    assert len(A.rows(j)) == 2 and len(A.for_car(j, cid)["notes"]) == 1
    # a newer report: new Kevin note + completion date come in; Jimmy's own edits stay
    A.update(j, r["id"], "Ben Catanese", {**{k: str(r[k] or "") for k in ("submitted_on", "received", "received_on")},
                                          "requested": "900", "status": r["status"], "assigned_to": r["assigned_to"]})
    newer = ROW.replace(',"12.18- manheim says bad battery, retest",""\n', ',"12.21- auction paid $400","12/21/2026"\n')
    assert "1 already on it got new info" in X.upload(j, snap, "Marc", "new.csv", _csv(newer))
    r = A.for_car(j, cid)
    assert r["requested"] == 900 and r["status"] == A.RECEIVED and r["received_on"] == "2026-12-21"
    texts = [n["text"] for n in r["notes"]]
    assert "Kevin ARB Notes (Kintone): 12.21- auction paid $400" in texts
    assert any(t.startswith("Purchase ARB completed in Kintone on") and "Received $400" in t for t in texts)
    assert r["received"] == 400
    assert any(e["kind"] == "arb_import" for e in j.db.events())


def test_ignored_car_is_skipped_and_bad_file_explained(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    A.act(j, snap, snap.person("Ben Catanese"), {"action": "kintone_ignore", "car_id": cid})
    assert "Skipped 1 you ignored (4999)" in X.upload(j, snap, "Marc", "f.csv", _csv(ROW)) and not A.rows(j)
    assert "no Stock Number or VIN" in X.upload(j, snap, "Marc", "f.csv", b"a,b\n1,2\n")


def test_live_kintone_kevin_notes_and_completion_fields(make):
    j = make()
    codes = purchase.find_codes({"a": "DATE", "b": "MULTI_LINE_TEXT", "c": "MULTI_LINE_TEXT", "d": "DATE", "e": "NUMBER"},
                                {"a": "Purchase ARB Requested", "b": "Purchase ARB Notes", "c": "Kevin ARB Notes",
                                 "d": "Purchase ARB Completion Date", "e": "Requested Adjustment"})
    assert codes["arb_requested"] == "a" and codes["arb_notes"] == "b" and codes["arb_followup"] == "c"
    assert codes["arb_done"] == "d" and codes["arb_adjust"] == "e"
    cid = _new_car(j)
    car = next(c for c in getattr(j.k, "inner", j.k).cars if c.id == cid)
    car.purchase = {"arb_requested": "2026-12-17", "arb_notes": "Bad shift", "arb_followup": "KH opened claim"}
    snap = j.k.snapshot()
    A.act(j, snap, snap.person("Ben Catanese"), {"action": "kintone", "car_id": cid})
    r = A.for_car(j, cid)
    assert r["reason"] == "Bad shift" and r["submitted_on"] == "2026-12-17"
    assert [n["text"] for n in r["notes"]] == ["Kevin ARB notes (Kintone): KH opened claim"]
    assert "Kevin ARB notes" in A.kintone_kv(snap.car(cid))


def test_upload_on_the_dashboard(site):  # noqa: F811
    j, c, _ = site
    cid = _new_car(j)
    sign_in(j, c, "boss@example.com")
    assert "Bring in a Kintone ARB report" in c.get("/dashboard/arbitration").text
    j.cfg.read_only = True
    r = c.post("/dashboard/arbitration/import", files={"file": ("Purchase ARb.csv", _csv(ROW), "text/csv")},
               follow_redirects=False)
    assert r.status_code == 303 and A.for_car(j, cid)["reason"] == "harsh 2-3 shift"


def test_purchase_arb_stats_and_dollar_impact(make):
    j = make()
    a = _new_car(j)
    b = _new_car(j, cid="c8", stock="5000")
    snap = j.k.snapshot()
    ra, _ = A.flag(j, snap, snap.car(a), "Ben Catanese", "Frame", "arbitration list", tell=False)
    rb, _ = A.flag(j, snap, snap.car(b), "Ben Catanese", "Engine", "arbitration list", tell=False)
    today = j.today()
    sub = today.fromordinal(today.toordinal() - 10).isoformat()
    got = today.fromordinal(today.toordinal() - 4).isoformat()
    A.update(j, ra, "Ben", {"submitted_on": sub, "requested": "1000", "received": "600", "received_on": got,
                            "status": A.TO_SUBMIT})
    A.update(j, rb, "Ben", {"submitted_on": sub, "requested": "500", "status": A.DENIED})
    st = A.stats(j, j.k.snapshot(), 90)["all"]
    assert st["won"] == 1 and st["denied"] == 1 and st["win_rate"] == 0.5
    assert st["received"] == 600 and abs(st["recovery"] - 0.4) < 1e-9 and st["requested"] == 1500
    assert st["avg_days"] is not None
    page = A.render(j, j.k.snapshot())
    assert "Stats and dollar impact" in page and "50%" in page and "40%" in page and "Purchase ARB" in page


def test_purchase_arb_role_can_work_the_list(make):
    from jimmy import people, roles
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    dan = snap.person("Dan Driver")
    assert A.act(j, snap, dan, {"action": "flag", "car": "4999", "reason": "x"}).startswith("Only owners")
    people.save(j, dan, snap.person("Ben Catanese"), "Driver", [], "", ["arbitration"])
    assert A.handles(j, dan) and roles.role_label("Arbitration") == "Purchase ARB"
    assert "is on the list" in A.act(j, snap, dan, {"action": "flag", "car": "4999", "reason": "Frame"})
    assert A.for_car(j, cid)["reason"] == "Frame"
    assert "Purchase ARB" in people.role_table()


def test_completed_claims_get_an_outcome_from_the_notes():
    assert X.outcome(["10.9- GOT $500 ADJUSTMENT PER DT"], 500) == (A.RECEIVED, 500, "amount from the notes")
    assert X.outcome(["12.10- GOT 650 ADJUSTMENT, WAS NOT COVERED UNDER WARRANTY"], None)[:2] == (A.RECEIVED, 650)
    assert X.outcome(["9.30- MANHEIM SAYS ... UNDER THE MONEY BUT I WAS ABLE TO GET $600 GOODWILL"], 1350)[:2] == (A.RECEIVED, 600)
    assert X.outcome(["9.10- SELLER WOULD NOT GIVE REQUESTED ADJUSTMENT"], 3000)[0] == A.DENIED
    assert X.outcome(["8.28 CLAIM DENIED, BOUGHT IN LANE"], None)[0] == A.DENIED
    assert X.outcome(["11.16- well under the money. KH decided to hold up opening claim"], None)[0] == A.WITHDRAWN
    assert X.outcome(["9.10- closing out this claim as dt says americas going to get this reimbursed"], None)[:2] == (A.RECEIVED, None)
    assert X.outcome(["DT SENDING IN RO"], 750)[:2] == (A.RECEIVED, 750)
    assert X.outcome(["10.19- CHRIS, WAS JUST WHEEL BEARING"], None)[0] == A.WITHDRAWN
