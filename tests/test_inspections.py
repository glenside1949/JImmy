"""Check-in and final inspections (Marc, Dec 11)."""
from datetime import date

import pytest

from jimmy import auction, board, carpage, inspections as I, people, priority, salecal, todo
from jimmy.models import DONE, Car, Person

PIC = (b"\xff\xd8 fake jpeg", "image/jpeg")


def _fake(j):
    return getattr(j.k, "inner", j.k)


def _new_car(j, cid="c9", stock="4999", target=date(2026, 12, 18)):
    _fake(j).cars.append(Car(id=cid, stock=stock, vin=f"1HGCM82633A00{stock}", year="2019", make="Honda",
                             model="Accord EX", purchase_date=date(2026, 12, 14), target_sale=target,
                             current_location="Glenside lot", buyer="Ben Catanese", source="JL Freed"))
    _fake(j).team.append(Person(id="t9", name="Ivy Inspector", kind="team", mobile="717-555-0209",
                                role="Check-in Inspector"))
    _fake(j).team.append(Person(id="t10", name="Fran Final", kind="team", mobile="717-555-0210",
                                role="Final Inspector"))
    _fake(j).vendors.append(Person(id="v9", name="Bucks Glass Co", kind="vendor", mobile="717-555-0109",
                                   turnaround_days={"Glass": 2}, standard_price={"Glass": 240}))
    return cid


def _ok(j, cid):
    """None of the known issues are still on the car (the final form's one question)."""
    return {"ki_any": "none"}


def _form(fails=(), **extra):
    f = {k: ("fail" if k in fails else "pass") for k, _ in I.CATEGORIES}
    form = {f"r_{k}": v for k, v in f.items()}
    for k in fails:
        form[f"d_{k}"] = f"{k} problem"
        form[f"due_{k}"] = "2026-12-17"  # required at check-in (Dec 22)
    form["parts"] = "No"
    form.update(extra)
    return form


def test_new_car_waits_for_checkin_on_inspector_list_and_board(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    assert [c.id for c in I.waiting(j, snap, I.CHECKIN)] == [cid]
    # cars that already have recon steps don't wait, unless stocked after JIMMY_INSPECTIONS_START
    assert "c1" not in [c.id for c in I.waiting(j, snap, I.CHECKIN)]
    ivy = snap.person("Ivy Inspector")
    ts = [t for t in todo.tasks_for(j, snap, ivy) if t.group == "Check-in inspection"]
    assert len(ts) == 1 and ts[0].href.endswith("#inspect") and "?me=" in ts[0].href
    assert not [t for t in todo.tasks_for(j, snap, snap.person("Sam Manager")) if t.group.endswith("inspection")]
    html = todo.render(j, snap, ivy, "/t/x")
    assert "Start check-in inspection" in html and "Next car to inspect" in html
    b = board.render(j, snap)
    assert "Waiting for check-in inspection (1)" in b and "4999" in b and "Ivy Inspector" in b
    # ranked like everything else: it holds up the car
    ranked = priority.rank(j, snap, ts, ivy)
    assert ranked[0].score > 0 and ranked[0].why.startswith("Saves $")


def test_fail_needs_details_and_photo_unless_car_absent(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    car, ivy = snap.car(cid), snap.person("Ivy Inspector")
    form = _form(["glass"])
    form["d_glass"] = ""
    ok, msg = I.save(j, snap, car, ivy, I.CHECKIN, form, {})
    assert not ok and "Glass: say what failed" in msg and "Glass: add a photo" in msg
    ok, msg = I.save(j, snap, car, ivy, I.CHECKIN, _form(["glass"], car_absent="1", v_glass="Bucks Glass Co"), {})
    assert ok
    # a driver can't save one
    ok, msg = I.save(j, snap, car, snap.person("Dan Driver"), I.CHECKIN, _form(), {})
    assert not ok and "Check-in Inspector" in msg


def test_checkin_fails_become_steps_with_vendor_parts_and_buyer(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    car, ivy = snap.car(cid), snap.person("Ivy Inspector")
    pick, opts = I.vendor_choices(j, snap, car, "glass", I.CHECKIN)
    assert pick == "Bucks Glass Co" and opts[0][1].startswith("Jimmy picks Bucks Glass Co")
    form = _form(["glass", "mechanical", "fluids", "detail"], parts="Yes", major_mech="1", v_glass="Bucks Glass Co",
                 v_mechanical="Sample Mechanic", v_fluids="Sample Mechanic", v_detail="__dept__",
                 notes="needs a key fob")
    ok, msg = I.save(j, snap, car, ivy, I.CHECKIN, form,
                     {"p_glass": [PIC], "p_mechanical": [PIC, PIC], "p_fluids": [PIC], "p_detail": [PIC]})
    assert ok and "recon steps added" in msg and "buyer" in msg
    car = j.k.snapshot().car(cid)
    types = [(s.type, s.vendor, s.owner) for s in car.open_steps()]
    # Mechanical + Fluids share one step; Parts first, Detail last; Detail in-house (Dee)
    assert types[0] == ("Parts", "", "Joey Parts")
    assert types[-1] == ("Detail", "", "Dee Detail")
    assert ("Glass", "Bucks Glass Co") in [(t, v) for t, v, _ in types]
    mech = [s for s in car.open_steps() if s.type == "Mechanical"]
    assert len(mech) == 1 and "Fluids: fluids problem" in mech[0].notes and mech[0].vendor == "Sample Mechanic"
    # planned back from the Target Run Date right away
    assert all(s.planned_due for s in car.open_steps())
    # photos are kept with the step they became
    assert len([p for p in j.db.photos(step_id=mech[0].id) if p["phase"] == "checkin"]) == 3
    # buyer told about the major mechanical issue
    assert any("MAJOR MECHANICAL" in b and "4999" in b for _, b in j.sms.sent)
    # no longer waiting; the car says what happened
    snap = j.k.snapshot()
    assert cid not in [c.id for c in I.waiting(j, snap, I.CHECKIN)]
    assert car.checkin_inspection.startswith("4 Fails: Glass, Mechanical, Fluids, Detail")
    page = carpage.render(j, snap, snap.car(cid), "/car/x/y")
    assert "Check-in inspection: <span class=fail>Failed" in page and "step for Bucks Glass Co" in page
    assert "Check-in inspection failed" in page  # history


def test_final_inspection_video_fail_offtrack_then_pass(make, clock):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN, _form(["pdr"], v_pdr="Bucks Glass Co"),
           {"p_pdr": [PIC]})
    car = j.k.snapshot().car(cid)
    assert [s.type for s in car.open_steps()] == ["PDR"]
    pdr = car.open_steps()[0]
    _fake(j).update_step(pdr.id, {"status": DONE, "completed": date(2026, 12, 15), "vendor": "Dent Guy"})
    clock.set(2026, 12, 16, 9)
    snap = j.k.snapshot()
    assert cid in [c.id for c in I.waiting(j, snap, I.FINAL)]
    assert "c1" not in [c.id for c in I.waiting(j, snap, I.FINAL)]  # recon still open
    fran = snap.person("Fran Final")
    assert f"insp:{cid}:final" in [t.id for t in todo.tasks_for(j, snap, fran)]
    # the video link is required and must be YouTube
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(video="https://vimeo.com/123"), {})
    assert not ok and "YouTube" in msg
    # final fail: redo step with the vendor who did the work, car off track
    pick, _ = I.vendor_choices(j, snap, snap.car(cid), "pdr", I.FINAL)
    assert pick == "Dent Guy"
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL,
                     _form(["pdr"], v_pdr="Dent Guy", **_ok(j, cid), video="https://youtu.be/dQw4w9WgXcQ"), {"p_pdr": [PIC]})
    assert ok and "off track" in msg
    car = j.k.snapshot().car(cid)
    assert car.off_track == "Yes" and "failed final check" in car.off_track_reason
    assert [s.notes.startswith("Final check") for s in car.open_steps()] == [True]
    j.run()  # the hourly run keeps it off track
    assert j.k.snapshot().car(cid).off_track == "Yes"
    redo = j.k.snapshot().car(cid).open_steps()[0]
    _fake(j).update_step(redo.id, {"status": DONE, "completed": date(2026, 12, 16)})
    snap = j.k.snapshot()
    assert cid in [c.id for c in I.waiting(j, snap, I.FINAL)]
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL,
                     _form(**_ok(j, cid), video="https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=3s"), {})
    assert ok and "Ready for the Manheim run" in msg
    j.run()
    snap = j.k.snapshot()
    car = snap.car(cid)
    # a YouTube link still works; the car gets Jimmy's one public link, which plays the YouTube video
    assert car.off_track == "No" and car.walkaround_video == f"{j.cfg.public_base_url}/v/4999"
    assert cid not in [c.id for c in I.waiting(j, snap, I.FINAL)]
    page = carpage.render(j, snap, car, "/car/x/y")
    assert "img.youtube.com/vi/dQw4w9WgXcQ" in page and "Walkaround video" in page
    al = auction.render(j, snap, date(2026, 12, 18))
    assert "Final check / walkaround video" in al and "/v/4999" in al and "Passed" in al


@pytest.mark.parametrize("url,ok", [
    ("https://youtu.be/dQw4w9WgXcQ", True), ("youtube.com/shorts/dQw4w9WgXcQ", True),
    ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", True), ("https://www.youtube.com/live/dQw4w9WgXcQ?si=x", True),
    ("https://www.youtube.com/watch?feature=share&v=dQw4w9WgXcQ", True),
    ("https://youtube.com.evil.com/watch?v=dQw4w9WgXcQ", False), ("https://vimeo.com/1", False), ("", False)])
def test_youtube_links(url, ok):
    assert bool(I.youtube_id(url)) is ok


def test_people_page_sets_inspector_duty(make):
    j = make()
    snap = j.k.snapshot()
    sam, ben = snap.person("Sam Manager"), snap.person("Ben Catanese")
    assert not I.does(j, sam, I.CHECKIN)
    people.save(j, sam, ben, "Recon manager", ["approvals"], "", ["checkin"])
    assert I.does(j, sam, I.CHECKIN) and not I.does(j, sam, I.FINAL)
    assert "class=rtag>Check In / Final Check<" in people.render(j, snap, ben, "/t/x")
    # the Team tab "Inspects" column works too
    sam.inspects = "Both"
    assert I.does(j, sam, I.FINAL)


def test_lean_store_adds_step_to_kintone_and_keeps_summary_in_jimmy(make):
    j = make(lean=True)
    cid = _new_car(j)
    snap = j.k.snapshot()
    ok, _ = I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN,
                   _form(["glass"], v_glass="Bucks Glass Co"), {"p_glass": [PIC]})
    assert ok
    writes = _fake(j).writes
    new = [w for w in writes if w[0] == "new_step"]
    assert len(new) == 1 and new[0][2]["type"] == "Glass" and new[0][2]["vendor"] == "Bucks Glass Co"
    # the one-line result is not sent to Kintone until its field is added there
    assert not any("checkin_inspection" in w[2] for w in writes if w[0] == "car")
    assert j.k.snapshot().car(cid).checkin_inspection.startswith("1 Fail: Glass")


def test_inspect_route_with_photos(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/i.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    monkeypatch.setenv("JIMMY_INSPECTIONS_START", "2026-12-11")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    j = appmod.jimmy
    snap = j.k.snapshot()
    car = next(x for x in snap.cars if x.stock == "4810")  # stocked Dec 11
    assert I.needs_checkin(j, car)
    path = carpage.path(j.cfg, car)
    me = todo.code(j.cfg, "Sam Manager", j.db)
    page = c.get(f"{path}?me={me}").text
    assert "Waiting for check-in inspection" in page and "Save check-in inspection" in page
    assert "Save check-in" not in c.get(path).text  # the Kintone link is view only
    data = _form(["glass"], me=me, kind="checkin", v_glass=j.k.snapshot().vendors[0].name, due_glass=j.today().isoformat(),
                 run_date=salecal.sale_for(j.today(), j=j).isoformat())
    r = c.post(f"{path}/inspect", data=data, files=[("p_glass", ("g.jpg", b"jpegbytes", "image/jpeg"))],
               follow_redirects=False)
    assert r.status_code == 303 and "Check-in%20saved" in r.headers["location"]
    snap = j.k.snapshot()
    car = next(x for x in snap.cars if x.stock == "4810")
    assert any(s.type == "Glass" for s in car.open_steps()) and not I.needs_checkin(j, car)
    data["me"] = ""
    assert c.post(f"{path}/inspect", data=data).status_code == 403  # no list code: not allowed


def test_skip_checkin_and_do_final_check(make):
    """A car going straight to the sale: final check without a check-in (Marc, Dec 21)."""
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    fran, ivy = snap.person("Fran Final"), snap.person("Ivy Inspector")
    page = carpage.render(j, snap, snap.car(cid), "/car/x/y", viewer=fran)
    assert "Skip the check-in and do the final check" in page
    # a check-in-only inspector doesn't get the skip
    assert "Skip the check-in" not in carpage.render(j, snap, snap.car(cid), "/car/x/y", viewer=ivy)
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(video="https://youtu.be/dQw4w9WgXcQ"), {})
    assert ok, msg
    snap = j.k.snapshot()
    assert cid not in [c.id for c in I.waiting(j, snap, I.CHECKIN)]
    assert cid not in [c.id for c in I.waiting(j, snap, I.FINAL)]
    assert "Skip the check-in" not in carpage.render(j, snap, snap.car(cid), "/car/x/y", viewer=fran)


def test_final_check_offered_even_with_open_steps(make):
    """Marc, Dec 21: a final check is always there for final-check people, with what's still open."""
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN, _form(["pdr"], v_pdr="Bucks Glass Co"),
           {"p_pdr": [PIC]})
    snap = j.k.snapshot()
    car = snap.car(cid)
    assert car.open_steps() and not I.needs_final(j, car, I.latest(j).get(cid, {}))
    page = carpage.render(j, snap, car, "/car/x/y", viewer=fran)
    assert "Do a new final check" in page and "Recon steps still open: PDR" in page
    ok, msg = I.save(j, snap, car, fran, I.FINAL, _form(**_ok(j, car.id), video="https://youtu.be/dQw4w9WgXcQ"), {})
    assert ok and "Still open: PDR" in msg
    # a car with open steps and no inspections at all (e.g. started before Jimmy)
    assert "Do a final check" in carpage.render(j, snap, snap.car("c1"), "/car/x/y", viewer=fran)


def test_final_fail_when_kintone_has_no_steps_table(make, monkeypatch):  # noqa: D103
    """Dec 21: KeyError 'recon_steps' crashed final checks. Jimmy keeps the step itself."""
    from jimmy.kintone import NoStepsTable
    from jimmy.lean import is_local
    j = make(lean=True)
    cid = _new_car(j)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    inner = _fake(j)

    def no_table(car_id, values):
        raise NoStepsTable("the Inventory record has no 'recon_steps' table")
    monkeypatch.setattr(inner, "add_step", no_table)
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL,
                     _form(["pdr"], v_pdr="__manager__", video="https://youtu.be/dQw4w9WgXcQ"), {"p_pdr": [PIC]})
    assert ok, msg
    car = j.k.snapshot().car(cid)
    st = car.open_steps()
    assert len(st) == 1 and is_local(st[0].id) and st[0].type == "PDR" and st[0].notes.startswith("Final check")
    j.k.update_step(st[0].id, {"status": DONE, "completed": date(2026, 12, 21)})
    car = j.k.snapshot().car(cid)
    assert not car.open_steps() and I.needs_final(j, car, I.latest(j).get(cid, {}))
    j.run()


def test_crash_while_saving_leaves_nothing_half_saved(make, monkeypatch):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")

    def boom(*a, **k):
        raise KeyError("recon_steps")
    monkeypatch.setattr(_fake(j), "add_step", boom)
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL,
                     _form(["pdr"], v_pdr="__manager__", video="https://youtu.be/dQw4w9WgXcQ"), {"p_pdr": [PIC]})
    assert not ok and msg.startswith("Not saved") and "KeyError" in msg
    assert not [r for r in I.all_rows(j, cid)]
    assert cid in [c.id for c in I.waiting(j, j.k.snapshot(), I.CHECKIN)]  # still waiting, nothing recorded


def test_turned_back_final_keeps_the_uploaded_video(make):
    """Marc, Dec 21: a final check turned back (missing photo) keeps the walkaround already uploaded."""
    from jimmy import walkaround as W
    j = make(cf_account_id="acct", cf_stream_token="tok")
    cid = _new_car(j)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    car = snap.car(cid)
    from .test_walkaround import FakeStream
    j.stream = FakeStream()
    W._insert(j, car_id=cid, stock=car.stock, source="cloudflare", ref="abc123uid", state="uploading", by="Fran Final")
    ok, msg = I.save(j, snap, car, fran, I.FINAL, _form(["pdr"], v_pdr="__manager__", video_uid="abc123uid"), {})
    assert not ok and "PDR: add a photo" in msg
    html = I.form_html(j, snap, car, I.FINAL, "/car/x/y/inspect", "me")
    assert "value='abc123uid'" in html and "Video already uploaded" in html


def test_undo_half_saved_removes_only_crashed_checks(make):
    import json as _json
    from sqlalchemy import insert as _ins
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    ok, _ = I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN, _form(["pdr"], v_pdr="Bucks Glass Co"),
                   {"p_pdr": [PIC]})
    assert ok
    res = {k: {"result": "pass", "details": "", "vendor": "", "photos": 0, "step_id": ""} for k, _ in I.CATEGORIES}
    res["pdr"]["result"] = "fail"
    with j.db.engine.begin() as c:
        c.execute(_ins(I.inspections).values(ts=j.now(), car_id=cid, kind="final", inspector="Ben", outcome="fail",
                                             car_present=1, results=_json.dumps(res), parts="No", notes="",
                                             video_url="", major_mech=0))
    assert len(I.all_rows(j, cid)) == 2
    gone = I.undo_half_saved(j)
    assert len(gone) == 1 and [r["kind"] for r in I.all_rows(j, cid)] == ["checkin"]
    assert I.undo_half_saved(j) == []  # once only


def test_failed_final_check_needs_no_video(make):
    """Marc, Dec 21: car pouring smoke at Manheim, can't film it. A Fail saves without the walkaround."""
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(), {})
    assert not ok and "Walkaround video" in msg  # passing still needs it
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL,
                     _form(["mechanical"], v_mechanical="__manager__", d_mechanical="white smoke"),
                     {"p_mechanical": [PIC]})
    assert ok and "off track" in msg, msg
    car = j.k.snapshot().car(cid)
    assert car.off_track == "Yes" and [s.type for s in car.open_steps()] == ["Mechanical"]


def test_photo_optional_for_detail_and_parts_notes_go_on_parts_step(make):
    """Marc's inspector, Dec 21: detail doesn't need a photo; Parts = Yes says which parts."""
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    ivy = snap.person("Ivy Inspector")
    ok, msg = I.save(j, snap, snap.car(cid), ivy, I.CHECKIN, _form(["body"], v_body="Bucks Glass Co"), {})
    assert not ok and "Body Damage: add a photo" in msg
    ok, msg = I.save(j, snap, snap.car(cid), ivy, I.CHECKIN,
                     _form(["detail", "mechanical"], v_detail="Bucks Glass Co", v_mechanical="Bucks Glass Co", parts="Yes",
                           parts_notes="LF headlight assembly", notes="general note"), {})
    assert ok, msg
    car = j.k.snapshot().car(cid)
    parts = [s for s in car.open_steps() if s.type == "Parts"]
    assert parts and "LF headlight assembly" in parts[0].notes and "general note" not in parts[0].notes
    html = I.form_html(j, snap, car, I.CHECKIN, "/car/x/y/inspect", "me")
    assert "Which parts?" in html and "Detail photos (optional)" in html and "Body Damage photos (required)" in html


def test_failed_check_clip_never_becomes_the_walkaround(make):
    """Marc, Dec 21: only the full walkaround from a passing final check is the car's video."""
    from jimmy import walkaround as W
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    # a failed check with a short smoke clip: nothing public
    ok, _ = I.save(j, snap, snap.car(cid), fran, I.FINAL,
                   _form(["mechanical"], v_mechanical="__manager__", video="https://youtu.be/smokeclip01"), {})
    assert ok
    car = j.k.snapshot().car(cid)
    assert not car.walkaround_video and W.current(j, car_id=cid) is None and W.link_for(j, car) == ""
    assert W.rows(j, car_id=cid)[-1]["state"] == W.FAIL_CLIP
    # fixed, then a passing check with the full walkaround: that's the one
    redo = car.open_steps()[0]
    _fake(j).update_step(redo.id, {"status": DONE, "completed": date(2026, 12, 21)})
    snap = j.k.snapshot()
    ok, _ = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(**_ok(j, cid), video="https://youtu.be/fullwalk001"), {})
    assert ok
    assert W.current(j, car_id=cid)["ref"] == "fullwalk001"
    # a later failed check doesn't replace it
    snap = j.k.snapshot()
    I.save(j, snap, snap.car(cid), fran, I.FINAL,
           _form(["detail"], **_ok(j, cid), v_detail="__manager__", video="https://youtu.be/smokeclip02"), {})
    assert W.current(j, car_id=cid)["ref"] == "fullwalk001"
    assert "fullwalk001" in W.csv_for(j, [j.k.snapshot().car(cid)]) or W.link_for(j, j.k.snapshot().car(cid))


def test_fix_failed_clips_once(make):
    from jimmy import walkaround as W
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    car = snap.car(cid)
    ok, _ = I.save(j, snap, car, snap.person("Fran Final"), I.FINAL,
                   _form(["mechanical"], v_mechanical="__manager__", video="https://youtu.be/smokeclip01"), {})
    rid = W.rows(j, car_id=cid)[-1]["id"]
    W._update(j, rid, state="attached")  # as the old code left it
    assert W.current(j, car_id=cid) is not None
    assert W.fix_failed_clips(j) == 1 and W.current(j, car_id=cid) is None
    assert W.fix_failed_clips(j) == 0


def test_checkin_lists_every_vendor_and_step_types_alone_count(make):
    """Marc's inspector, Dec 22: only in-house people showed on a Fail, because no vendor had days or prices filled in."""
    j = make()
    cid = _new_car(j)
    _fake(j).vendors.append(Person(id="v20", name="Zed Upholstery", kind="vendor", email="z@example.com"))
    _fake(j).vendors.append(Person(id="v21", name="Old Shop", kind="vendor", contact_status="Inactive"))
    _fake(j).vendors.append(Person(id="v22", name="Seat Guys", kind="vendor", step_types=["upholstery"]))
    snap = j.k.snapshot()
    ivy, car = snap.person("Ivy Inspector"), snap.car(cid)
    pick, opts = I.vendor_choices(j, snap, car, "upholstery", I.CHECKIN)
    assert pick == "Seat Guys"
    rest = I.other_vendors(snap, opts)
    assert "Zed Upholstery" in rest and "Old Shop" not in rest and "Seat Guys" not in rest
    html = I.form_html(j, snap, car, I.CHECKIN, "/car/x/y/inspect", "m")
    assert "<optgroup label='Other vendors'>" in html and "<option>Zed Upholstery</option>" in html
    ok, msg = I.save(j, snap, car, ivy, I.CHECKIN, _form(["upholstery"], v_upholstery="Zed Upholstery"), {})
    assert ok and "Sent to Zed Upholstery" in msg
    assert j.k.snapshot().car(cid).open_steps()[0].vendor == "Zed Upholstery"


def test_checkin_sets_the_target_run_date(make):
    j = make()
    cid = _new_car(j, target=None)
    snap = j.k.snapshot()
    ivy, car = snap.person("Ivy Inspector"), snap.car(cid)
    assert ivy.role == "Check-in Inspector"  # not a manager
    box = I.run_date_box(j, car)
    assert "required" in box and "Pick a sale" in box and "may go back" in box
    assert "value='2026-12-22'" in box and "value='2026-12-25'" not in box  # the moved holiday sale
    for bad, why in (("2026-12-25", "no sale on"), ("2026-12-23", "sale day"), ("2026-12-04", "passed"), ("x", "pick one"),
                     ("", "pick the sale"), ("back", "pick a sale")):
        ok, msg = I.save(j, snap, car, ivy, I.CHECKIN, _form(run_date=bad), {})
        assert not ok and why in msg, msg
    ok, msg = I.save(j, snap, car, ivy, I.CHECKIN, _form(["glass"], v_glass="Bucks Glass Co", run_date="2026-12-22"),
                     {"p_glass": [PIC]})
    assert ok and "planned back from the Target Run Date" in msg
    assert j.k.snapshot().car(cid).target_sale == date(2026, 12, 22)
    assert any((e["data"] or {}).get("field") == "target_sale" and e["actor"] == ivy.name for e in j.db.events("field_change"))


def test_no_run_date_only_when_the_car_may_go_back(make):
    j = make()
    cid = _new_car(j, target=None)
    snap = j.k.snapshot()
    ok, msg = I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN,
                     _form(["glass"], v_glass="Bucks Glass Co", run_date="back", arb="1", arb_reason="Frame damage"),
                     {"p_glass": [PIC]})
    assert ok and "because the car may go back" in msg, msg
    assert j.k.snapshot().car(cid).target_sale is None


def test_checkin_fail_needs_who_does_it_and_a_due_date(make):
    """Marc, Dec 22: 'for a fail it must require a vendor and due date to save the inspection'."""
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    ivy, car = snap.person("Ivy Inspector"), snap.car(cid)
    pics = {"p_glass": [PIC]}

    def go(**x):
        return I.save(j, snap, car, ivy, I.CHECKIN, _form(["glass"], **x), pics)
    for who in ("", I.LEAVE, "Nobody Inc"):
        ok, msg = go(v_glass=who)
        assert not ok and "Glass: pick who does it" in msg
    for due, why in (("", "Glass: pick a due date"), ("soon", "Glass: pick a due date"), ("2026-12-01", "due date has passed")):
        ok, msg = go(v_glass="Bucks Glass Co", due_glass=due)
        assert not ok and why in msg
    assert not I.all_rows(j, cid)
    before = len(j.sms.sent)
    ok, msg = go(v_glass="Bucks Glass Co", due_glass="2026-12-16")
    assert ok, msg
    st = j.k.snapshot().car(cid).open_steps()[0]
    assert st.vendor == "Bucks Glass Co" and st.due == date(2026, 12, 16)
    assert any("Please have it done by" in b and "12/16" in b for _, b in j.sms.sent[before:])
    page = carpage.render(j, j.k.snapshot(), j.k.snapshot().car(cid), "/car/x/y", ivy, "m")
    assert "due Wed 12/16" in page
    # the final check keeps its own rules: no due date asked
    assert "name=due_glass" not in I.form_html(j, snap, car, I.FINAL, "/x/inspect", "m")
    assert "name=due_glass" in I.form_html(j, snap, car, I.CHECKIN, "/x/inspect", "m")


def test_a_car_that_may_go_back_saves_without_vendor_or_due_date(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    ok, msg = I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN,
                     _form(["glass"], v_glass="", due_glass="", arb="1", arb_reason="Frame damage"), {"p_glass": [PIC]})
    assert ok, msg
    st = j.k.snapshot().car(cid).open_steps()[0]
    assert not st.vendor and st.due is None


def test_same_work_for_two_shops_is_two_steps(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    ok, msg = I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN,
                     _form(["mechanical", "fluids"], v_mechanical="Bucks Glass Co", v_fluids=snap.vendors[0].name,
                           due_fluids="2026-12-16"), {})
    assert ok, msg
    got = {s.vendor: s.due for s in j.k.snapshot().car(cid).open_steps() if s.type == "Mechanical"}
    assert got == {"Bucks Glass Co": date(2026, 12, 17), snap.vendors[0].name: date(2026, 12, 16)}


def test_our_own_people_count_and_see_it_right_away(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    pick, opts = I.vendor_choices(j, snap, snap.car(cid), "detail", I.CHECKIN)
    assert I.DEPT in [v for v, _ in opts]
    ok, msg = I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN,
                     _form(["detail"], v_detail=I.DEPT, due_detail="2026-12-17"), {})
    assert ok, msg
    snap = j.k.snapshot()
    st = snap.car(cid).open_steps()[0]
    who = snap.person(j.dept_doer(snap, st, snap.car(cid)))
    assert st.due == date(2026, 12, 17) and not st.vendor
    assert f"step:{st.id}" in [t.id for t in todo.tasks_for(j, snap, who)]  # not hidden until the day before


def _two_mechanical(shop2, **extra):
    """Loud exhaust for one shop, a bad transmission for another (Marc's inspector, Dec 29)."""
    return _form(["mechanical"], d_mechanical="Loud exhaust", v_mechanical="Bucks Glass Co", due_mechanical="2026-12-16",
                 **{"d_mechanical_3": "Transmission slips", "v_mechanical_3": shop2, "due_mechanical_3": "2026-12-17", **extra})


def test_two_problems_in_one_category_are_two_jobs(make):
    from jimmy import arbintel, knownissues
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    ivy, shop2 = snap.person("Ivy Inspector"), snap.vendors[0].name
    before = len(j.sms.sent)
    ok, msg = I.save(j, snap, snap.car(cid), ivy, I.CHECKIN, _two_mechanical(shop2),
                     {"p_mechanical": [PIC], "p_mechanical_3": [PIC, PIC]})
    assert ok and "2 recon steps added" in msg and "Bucks Glass Co" in msg and shop2 in msg
    car = j.k.snapshot().car(cid)
    steps = {s.vendor: s for s in car.open_steps() if s.type == "Mechanical"}
    a, b = steps["Bucks Glass Co"], steps[shop2]
    assert (a.due, b.due) == (date(2026, 12, 16), date(2026, 12, 17))
    assert "Loud exhaust" in a.notes and "Transmission" not in a.notes
    assert "Transmission slips" in b.notes and "exhaust" not in b.notes
    # each shop gets its own photos and its own text with its own date
    assert (len(j.db.photos(step_id=a.id)), len(j.db.photos(step_id=b.id))) == (1, 2)
    texts = [t for _, t in j.sms.sent[before:] if "is assigned to you" in t]
    assert len(texts) == 2 and any("12/16" in t for t in texts) and any("12/17" in t for t in texts)
    # the car page shows both, each with its photos; the car's one line says so
    page = carpage.render(j, j.k.snapshot(), car, "/car/x/y", ivy, "m")
    assert "Loud exhaust" in page and "Mechanical (problem 2)" in page and "Transmission slips" in page
    row = I.all_rows(j, cid)[0]
    assert {k: len(v) for k, v in I._photos_for(j, car, row).items()} == {"mechanical": 1, "mechanical_2": 2}
    saved = next(e for e in j.db.events("inspection_saved"))["data"]
    assert saved["results"]["mechanical"]["more"][0]["step_id"] == b.id
    # both are known issues at the final check, each of the Mechanical category
    known = [i for i in knownissues.issues(j, car) if i["key"].startswith("chk:")]
    assert [i["text"] for i in known] == ["Loud exhaust", "Transmission slips"]
    assert len({i["key"] for i in known}) == 2 and {knownissues.category(i) for i in known} == {"mechanical"}
    secs: list = []
    arbintel._inspections(j, car, [cid], secs, [])
    assert "Failed Mechanical: Transmission slips" in secs[0]["lines"]


def test_a_second_problem_follows_the_same_rules(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    shop2 = snap.vendors[0].name

    def go(files=None, **x):
        return I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN, _two_mechanical(shop2, **x), files or {})
    for x, why in (({"d_mechanical_3": " "}, "Mechanical problem 2: say what failed"),
                   ({"v_mechanical_3": ""}, "Mechanical problem 2: pick who does it"),
                   ({"v_mechanical_3": I.LEAVE}, "Mechanical problem 2: pick who does it"),
                   ({"due_mechanical_3": ""}, "Mechanical problem 2: pick a due date"),
                   ({"due_mechanical_3": "2026-12-01"}, "Mechanical problem 2: that due date has passed")):
        ok, msg = go(**x)
        assert not ok and why in msg, msg
    # Glass needs a photo of each problem
    ok, msg = go({"p_glass": [PIC]}, r_glass="fail", d_glass="Chip", v_glass=shop2, due_glass="2026-12-17",
                 d_glass_2="Door glass", v_glass_2=shop2, due_glass_2="2026-12-17")
    assert not ok and "Glass problem 2: add a photo" in msg and "Glass: add" not in msg
    assert not I.all_rows(j, cid)
    # marked Pass after all: what was typed under it doesn't count
    ok, msg = go(r_mechanical="pass")
    assert ok and not j.k.snapshot().car(cid).open_steps()


def test_two_problems_for_one_shop_and_a_car_that_may_go_back(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    ok, msg = I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN, _two_mechanical("Bucks Glass Co"), {})
    assert ok, msg
    assert sorted(s.due for s in j.k.snapshot().car(cid).open_steps()) == [date(2026, 12, 16), date(2026, 12, 17)]
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    ok, msg = I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN,
                     _two_mechanical("", due_mechanical_3="", major_mech="1"), {})
    assert ok, msg
    assert len(j.k.snapshot().car(cid).open_steps()) == 2
    assert any("MAJOR MECHANICAL" in b and "Loud exhaust / Transmission slips" in b for _, b in j.sms.sent)


def test_only_the_check_in_form_offers_another_problem(make):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    f = I.form_html(j, snap, snap.car(cid), I.CHECKIN, "/x/inspect", "m")
    assert f.count("+ Add another") == len(I.CATEGORIES) and "name=v_mechanical___N__" in f and f.count("name=major_mech") == 1
    assert "Add another" not in I.form_html(j, snap, snap.car(cid), I.FINAL, "/x/inspect", "m")
