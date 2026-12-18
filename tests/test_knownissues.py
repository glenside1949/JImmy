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


def _marks(items, **by_text):
    """Form fields marking each issue: by_text maps a word in the issue to (mark, note)."""
    f = {}
    for i in items:
        mark, note = next((v for w, v in by_text.items() if w.lower() in i["text"].lower()), ("fixed", ""))
        f[f"ki_{i['key']}"] = mark
        f[f"kn_{i['key']}"] = note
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
    assert f"Known issues ({len(items)})" in page and "Not fixed: disclose" in page
    task = next(t for t in todo.tasks_for(j, snap, fran) if t.id == f"insp:{cid}:final")
    assert f"{len(items)} known issues to check" in task.detail


def test_every_known_issue_must_be_marked_and_na_needs_a_note(make, clock):
    j = make()
    cid = _ready_for_final(j, clock)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(video=YT), {})
    assert not ok and "Known issue 1 (Rear Bumper · Cracked): pick Fixed" in msg
    items = K.issues(j, snap.car(cid))
    ok, msg = I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(video=YT, **_marks(items, tires=("na", ""))), {})
    assert not ok and "say why it doesn't apply" in msg
    assert not K.marks(j, cid)


def test_not_fixed_is_flagged_everywhere_and_buyer_told(make, clock):
    j = make()
    cid = _ready_for_final(j, clock)
    snap = j.k.snapshot()
    fran = snap.person("Fran Final")
    items = K.issues(j, snap.car(cid))
    sent_before = len(j.sms.sent)
    form = _form(video=YT, **_marks(items, engine=("disclose", "Code P0420"), tires=("na", "Put new tires on at check-in"),
                                    frame=("disclose", "")))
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
    assert "Disclose at sale: 2 known issues not fixed" in page and "Put new tires on at check-in" in page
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
    I.save(j, snap, snap.car(cid), fran, I.FINAL, _form(video=YT, **_marks(items, engine=("disclose", ""))), {})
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
    ok, _ = I.save(j, snap, car, fran, I.FINAL, _form(video=YT, **_marks(items)), {})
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
