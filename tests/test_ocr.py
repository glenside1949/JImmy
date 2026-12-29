"""OCR as a second reader of a receipt's total (Marc, Dec 29)."""
import io

import pytest

from jimmy import billcom, bills, ocr
from jimmy.brain import BillLine, BillReading

from .test_receipt_costs import j, live, text  # noqa: F401  (j is a fixture)


def picture(*rows, angle=0, kind="JPEG"):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (900, 1100), (240, 238, 232))
    d = ImageDraw.Draw(im)
    for i, t in enumerate(rows):
        d.text((90, 100 + i * 110), t, fill=(40, 40, 40), font_size=44)
    b = io.BytesIO()
    im.rotate(angle, fillcolor=(120, 110, 100)).save(b, kind, **({"quality": 70} if kind == "JPEG" else {}))
    return b.getvalue()


ROWS = ("NAPA AUTO PARTS", "BRAKE PAD SET   79.41", "TAX   4.76", "TOTAL   84.17")


def reads(j, *totals, **kw):  # noqa: F811
    """Claude's answers, one per look."""
    left, asked = list(totals), []

    def read_bill(blob, ctype, hint="", ocr=""):
        asked.append(ocr)
        t = left.pop(0)
        return BillReading("invoice", "NAPA", "", None, t, [BillLine(amount=t)],
                           **{"handwritten": False, "category": "Parts", "paid": "paid", "paid_how": "card", **kw})
    j.brain.read_bill = read_bill
    return asked


def result(j):  # noqa: F811
    return [e["data"]["result"] for e in j.db.events() if e["kind"] == "receipt_ocr"]


@pytest.mark.parametrize("angle,kind", [(0, "JPEG"), (4, "PNG")])
def test_reads_a_receipt(angle, kind):
    assert {79.41, 4.76, 84.17} <= ocr.amounts(ocr.text(picture(*ROWS, angle=angle, kind=kind), f"image/{kind.lower()}"))


def test_amounts():
    assert ocr.amounts("TOTAL $1,284.17 card 4417 12.5 v1.234 12/29/26") == {1284.17}


def test_pdf_text():
    from jimmy.stores import _pdf
    assert 54.80 in ocr.amounts(ocr.text(_pdf("Order", "Order total: $54.80"), "application/pdf"))
    assert ocr.text(b"junk", "application/pdf") == ocr.text(b"junk", "image/jpeg") == ""


def test_both_agree(j):  # noqa: F811
    asked = reads(j, 84.17)
    text(j, "4790", picture(*ROWS))
    assert live(j)[0]["amount"] == 84.17 and asked == [""] and result(j) == ["agrees"]


def test_second_look_corrects_the_total(j):  # noqa: F811
    asked = reads(j, 34.17, 84.17)
    text(j, "4790", picture(*ROWS))
    assert live(j)[0]["amount"] == 84.17 and "84.17" in asked[1] and result(j) == ["corrected"]


def test_still_disagree_asks_the_sender(j):  # noqa: F811
    reads(j, 34.17, 34.17, paid="unpaid", paid_how="")
    r = text(j, "4790", picture(*ROWS))
    assert "looks like $34.17, but please check it" in r and not live(j) and not billcom.sends(j)
    assert bills.docs(j)[-1]["status"] == "review"
    text(j, "$84.17")
    assert live(j)[0]["amount"] == 84.17 and len(billcom.sends(j)) == 1


def test_handwriting_and_unreadable_pictures_go_by_claude(j):  # noqa: F811
    reads(j, 34.17, 12.0, handwritten=True)
    text(j, "4790 Sample Mechanic", picture(*ROWS))
    assert live(j)[0]["amount"] == 34.17 and not result(j)
    reads(j, 15.0)
    text(j, "4790", picture("no money here"))
    assert len(live(j)) == 2 and result(j) == ["nothing readable"]
