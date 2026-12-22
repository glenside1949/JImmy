"""Vendors who use email instead of texts (Marc, Dec 18): their own training video, welcome and email wording."""

from jimmy import onboarding, templates as T, training, welcome
from jimmy.models import Person


def vendor(**kw):
    return Person(id="v9", name="Lehigh Ford Service", kind="vendor", **kw)


def test_email_only_rules(make):
    j = make()
    assert training.email_only(vendor(email="service@lehighford.example.com"))
    assert not training.email_only(vendor(email="service@lehighford.example.com", mobile="+17175550199"))
    assert not training.email_only(vendor(mobile="+17175550199"))
    assert not training.email_only(Person(id="t1", name="Dee", kind="team", email="dee@example.com"))
    p = vendor(email="service@lehighford.example.com", mobile="+17175550199")
    j.db.set_contact(p.name, opted_out=1)  # replied STOP
    assert training.email_only(p, j) and training.kind_for(p, j) == "vendors-email"
    assert training.kind_for(p) == "vendors"


def test_for_email_drops_text_wording():
    body = T.for_email("Jimmy at Glenside Auto Sales: approved. When finished, text COMPLETED photos. Reply STOP to opt out.")
    assert "STOP" not in body and "reply with COMPLETED photos" in body
    assert T.for_email("x\nhttps://a/t/1\nYou can also reply by text. Reply STOP to opt out.").endswith(
        "You can also just reply to this email.")


def test_welcome_for_email_vendor(make):
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    p = vendor(email="service@lehighford.example.com")
    subject, text, html = welcome.compose(j, p, "Marc Rubino", "https://jimmy.example.com/c/abc", agreement=True)
    assert "/training/vendors-email" in text and "set up for email" in text
    assert "Texting is recommended" in text and "optional" not in text.lower()
    assert "text a photo" not in text


def test_email_vendor_tour_and_video_page(make):
    j = make()
    tour = onboarding.html(j, "vendors", "Lehigh Ford Service", "/t/x/tour", mark=False, email=True)
    assert "set up for email" in tour and "/training/vendors-email" in tour
    page = training.page(j, "vendors-email")
    assert "How Jimmy works for vendors by email" in page and "Step-by-step guide" in page
    assert "/training/vendors" in page  # the texting vendor video is linked too
