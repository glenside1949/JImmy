"""Known issues at the final inspection (Marc, Dec 17)."""
from datetime import date

from jimmy import arbitration, auction, auctionsheet, board, carpage, inspections as I, knownissues as K, todo
from jimmy.models import DONE

from .test_inspections import PIC, _fake, _form, _new_car

YT = "https://youtu.be/dQw4w9WgXcQ"


def _ready_for_final(j, clock):
    """A car with a CR damage list, a check-in Glass fail (fixed since) and an arbitration flag."""
    cid = _new_car(j)
    car = next(c for c in _fake(j).cars if c.id == cid)
    car.purchase = {"pre_existing": "Rear Bumper\tCracked\nCheck Engine Light\tOn", "light": "Yellow Light",
                    "light_notes": "Needs tires"}
    snap = j.k.snapshot()
    ivy = snap.person("Ivy Inspector")
    I.save(j, snap, snap.car(cid), ivy, I.CHECKIN, _form(["glass"], v_glass="Bucks Glass Co", arb="1",
                                                        arb_reason="Frame damage not announced"), {"p_glass": [PIC]})
    glass = j.k.snapshot().car(cid).open_steps()[0]
    _fake(j).update_step(glass.id, {"status": DONE, "completed": date(2026, 12, 15)})
    clock.set(2026, 12, 16, 9)
    return cid


def _left(items, **by_text):
    """The one question's answer: by_text maps a word in an issue still on the car to its note. None = No."""
    f = {"ki_any": "some" if by_text else "none"}
    for i in items:
        for w, note in by_text.items():
            if w.lower() in i["text"].lower():
                f[f"ki_{i['key']}"], f[f"kn_{i['key']}"] = "1", note
    return f


def test_known_issues_listed_from_cr_light_checkin_and_arbitration(make, clock):
    j = make()
    cid = _ready_for_final(j, clock)
    snap = j.k.snapshot()
    items = K.issues(j, snap.car(cid))
    texts = [i["text"] for i in items]
    assert "Rear Bumper · Cracked" in texts and "Check Engine Light · On" in texts
    assert "Needs tires" in texts and "glass problem" in texts and "Frame damage not announced" in texts
    glass = next(i for i in items if i["text"] == "glass problem")
    assert glass["source"].startswith("Check-in") and "Glass step (Bucks Glass Co): done" == glass["went"]
    # keys are stable from one page load to the next
    assert [i["key"] for i in K.issues(j, j.k.snapshot().car(cid))] == [i["key"] for i in items]
    # the final form lists them at the top, inspector's list says how many
    fran = snap.person("Fran Final")
    page = carpage.render(j, snap, snap.car(cid), "/car/x/y", fran, todo.code(j.cfg, fran.name, j.db))
    assert f"Known issues ({len(items)})" in page and "still on the car?" in page
    box = K.form_box(j, snap.car(cid))
    assert "<input" not in box and "<textarea" not in box  # a list to read, no buttons (Dec 22)
    task = next(t for t in todo.tasks_for(j, snap, fran) if t.id == f"insp:{cid}:final")
    assert f"{len(items)} known issues to check" in task.detail


def test_one_question_settles_the_known_issues(make, clock):
    j = make()
    cid = _ready_for_final(j, clock)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(video=YT), {})
    assert not ok and "say if any are still on the car" in msg
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(video=YT, ki_any="some"), {})
    assert not ok and "tick the ones still on the car" in msg
    assert not K.marks(j, cid)
    ok, _ = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(video=YT, ki_any="none"), {})
    assert ok and {m["mark"] for m in K.marks(j, cid)} == {K.GONE} and not K.disclosures(j, snap.car(cid))


def test_failed_category_keeps_its_known_issues_on_the_disclose_list(make, clock):
    j = make()
    cid = _ready_for_final(j, clock)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    by = {i["text"]: K.category(i) for i in K.issues(j, snap.car(cid))}
    assert by["Rear Bumper · Cracked"] == "body" and by["Check Engine Light · On"] == "mechanical"
    assert by["Needs tires"] == "wheels" and by["glass problem"] == "glass"
    assert K.category({"key": "pre:1", "text": "RF Door · Dent"}) == ""  # body or PDR: asked, not guessed
    before = len(j.sms.sent)
    # wheels failed: no need to tick the tires; the rest are answered No
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(["wheels"], ki_any="none"), {"p_wheels": [PIC]})
    assert ok, msg
    assert [m["text"] for m in K.disclosures(j, snap.car(cid))] == ["Needs tires"]
    assert not [b for _, b in j.sms.sent[before:] if "NOT fixed" in b]  # it has a redo step, no text
    # a later pass clears it
    snap = j.k.snapshot()
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(video=YT, ki_any="none"), {})
    assert ok and not K.disclosures(j, snap.car(cid)), msg


def test_not_fixed_is_flagged_everywhere_and_buyer_told(make, clock):
    j = make()
    cid = _ready_for_final(j, clock)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    items = K.issues(j, snap.car(cid))
    sent_before = len(j.sms.sent)
    form = _form(video=YT, **_left(items, engine="Code P0420", frame=""))
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL, form, {})
    assert ok and "Final check passed" in msg and "2 known issues not fixed" in msg and "Ben Catanese" in msg
    texts = [b for _, b in j.sms.sent[sent_before:] if "NOT fixed" in b]
    assert texts and "Check Engine Light · On (Code P0420)" in texts[0] and "Frame damage not announced" in texts[0]
    snap = j.k.snapshot()
    car = snap.car(cid)
    assert "2 known issues to disclose" in car.final_inspection
    assert [m["text"] for m in K.disclosures(j, car)] == ["Check Engine Light · On", "Frame damage not announced"]
    # car page card, the saved marks under the result, board tag, auction list, auction sheet
    page = carpage.render(j, snap, car, "/car/x/y")
    assert "Disclose at sale: 2 known issues not fixed" in page and "Not on the car now" in page
    assert "Disclose 2" in board.render(j, snap)
    al = auction.render(j, snap, date(2026, 12, 18))
    assert "Disclose:</b> Check Engine Light · On (Code P0420); Frame damage not announced" in al
    sheet = auctionsheet.build(j, snap, date(2026, 12, 18))
    assert sheet.announce and sheet.announce[0]["stock"] == "4999"
    assert "Announce at the sale (1 car)" in auctionsheet.announce_html(sheet) and "1 to announce" in auctionsheet.summary(sheet)
    assert auctionsheet.pdf(sheet, j.cfg)[:4] == b"%PDF"
    # vendors never see it
    assert "Disclose at sale" not in K.car_card(j, car, snap.person("Bucks Glass Co"))


def test_fixed_at_a_later_final_clears_it_and_new_issue_shows_unchecked(make, clock):
    j = make()
    cid = _ready_for_final(j, clock)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    items = K.issues(j, snap.car(cid))
    I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(video=YT, **_left(items, engine="")), {})
    assert len(K.disclosures(j, j.k.snapshot().car(cid))) == 1
    # a new arbitration reason after the final check is "not checked yet"
    a = arbitration.for_car(j, cid)
    arbitration.update(j, a["id"], "Ben Catanese", {"status": arbitration.WITHDRAWN})
    snap = j.k.snapshot()
    car = snap.car(cid)
    car.purchase["pre_existing"] += "\nLF Door\tDent"
    assert [i["text"] for i in K.unchecked(j, car)] == ["LF Door · Dent"]
    assert "1 known issue added since the final check" in K.car_card(j, car, None)
    # the buyer had it fixed; the next final check marks everything fixed
    items = K.issues(j, car)
    ok, _ = I.save(j, snap, car, fran, I.FINAL, _form(video=YT, **_left(items)), {})
    assert ok and not K.disclosures(j, car) and not K.unchecked(j, car) and K.car_card(j, car, None) == ""


def test_car_without_known_issues_saves_as_before(make, clock):
    j = make()
    cid = _new_car(j)
    snap = j.k.snapshot()
    I.save(j, snap, snap.car(cid), snap.person("Ivy Inspector"), I.CHECKIN, _form(), {})
    assert K.issues(j, j.k.snapshot().car(cid)) == []
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    page = carpage.render(j, snap, snap.car(cid), "/car/x/y", fran, todo.code(j.cfg, fran.name, j.db))
    assert "No known issues from the CR" in page


def test_imported_old_checkin_counts_once(make, clock):
    j = make()
    cid = _ready_for_final(j, clock)
    car = j.k.snapshot().car(cid)
    car.purchase["history"] = {"fields": {"pre_existing": "Rear Bumper\tCracked\nLR Door\tScratch",
                                          "review_notes": "Needs a second key"}}
    texts = [i["text"] for i in K.issues(j, car)]
    assert texts.count("Rear Bumper · Cracked") == 1 and "LR Door · Scratch" in texts and "Needs a second key" in texts
