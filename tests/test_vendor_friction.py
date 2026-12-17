"""Marc, Dec 17: the 10 vendor friction fixes found with View as vendor."""
import re

from jimmy import agreement, consent, todo
from jimmy.models import Car
from jimmy.util import step_name
from tests.test_bills import BODY, FIVE, sheet


def test_agreement_shows_no_dollars_and_old_wording_gets_a_fix(make):
    j = make()
    d = agreement.doc(j.db)
    assert "costs Glenside about" not in d["text"] and "costs Glenside money" in d["text"] and "info@" not in d["text"]
    assert agreement.suggested(j.db) is None
    # a version saved before Dec 17 keeps its wording until an owner saves the fix and approves it
    marc = j.k.snapshot().person("Marc Owner") or j.k.snapshot().team[0]
    old = d["text"].replace("costs Glenside money,", "costs Glenside about $27,")
    assert agreement.save_text(j, marc, old)[0]
    fixed = agreement.suggested(j.db)
    assert fixed and "$27" not in fixed and "costs Glenside money" in fixed
    assert "Save the fix" in agreement.suggest_card(j.db, "/dashboard/agreement/edit")


def test_car_name_does_not_repeat_the_vin_and_steps_are_plain_words():
    c = Car(id="1", stock="388127", vin="1C4RJFAG0GC388127", year="2016", make="Jeep", model="Grand Cherokee")
    assert c.label == "2016 Jeep Grand Cherokee, stock 388127"
    assert Car(id="2", stock="4800", vin="1HGCV1F30KA004800", year="2019", make="Honda").label.endswith("VIN ..004800")
    assert step_name("BodyShop") == "Body work" and step_name("SeatRepair") == "Seat repair" and step_name("PDR") == "Dent repair"


def test_vendor_page_is_simpler(make):
    j = make()
    j.run()
    snap = j.k.snapshot()
    v = snap.person("Sample Body Shop")
    page = todo.render(j, snap, v, "/t/x")
    assert "class=counts" not in page  # no count chips
    assert "Final invoices:</b>" not in page and "info@glensideauto.com" not in page
    assert "Need help?" in page  # the Help box
    if "value='status=" in page:  # a job card: one big next-step button, the rest under Something else
        assert "go big" in page and "Something else" in page and "Done: add completed photos" in page


def test_consent_box_says_why_texts_matter_when_optional(make):
    j = make()
    marc = j.k.snapshot().team[0]
    agreement.approve(j, marc)
    v = j.k.snapshot().person("Sample Body Shop")
    html = consent.preview_page(j, v, "/x")
    assert "Texts are how Jimmy tells you about your cars" in html and "(optional" in html


def test_vendor_bill_reply_names_no_staff(make):
    j = make()
    r = j.handle_inbound("sms", BODY, "", media=[(sheet(vendor="Sample Body Shop", lines=FIVE), "image/jpeg")])
    text = " ".join(r or [])
    assert "got your invoice. glenside will match" in text.lower()
    assert "Jimmy list" not in text and not re.search(r"Filed \d+ to their cars", text)
