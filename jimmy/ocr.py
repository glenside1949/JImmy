"""A second reader for receipts (Marc, Dec 29: "It would have to use AI and OCR ... Ideally a combination").

Claude reads every receipt first (brain.read_bill). OCR then reads the same picture on its own, with no AI, and the
total Claude read has to be one of the amounts OCR found. When it isn't, Claude looks again with OCR's text beside the
picture. Still not there: the amount isn't used, and Jimmy asks whoever sent it (bills.amount_question).

Printed receipts only: OCR can't read handwriting well enough to overrule anyone. A PDF's own text is used when it has
any. The OCR models ship inside the rapidocr package, so nothing is sent anywhere. If OCR can't run or finds no
amounts, Claude's reading stands, as before."""
from __future__ import annotations

import io
import re
import threading
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .brain import BillReading
    from .engine import Jimmy

_lock = threading.Lock()
_engine: Any = None
MAX_SIDE = 2000


def _picture(blob: bytes) -> str:
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(blob))).convert("RGB")
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    global _engine
    with _lock:  # one at a time: it's the web server's processor
        if _engine is None:
            from rapidocr import RapidOCR
            _engine = RapidOCR(params={"Global.log_level": "error", "EngineConfig.onnxruntime.intra_op_num_threads": 1})
        import numpy as np
        out = _engine(np.array(im)[:, :, ::-1])
    return "\n".join(out.txts or ())


def text(blob: bytes, ctype: str) -> str:
    """The words on a receipt, "" when there are none or it can't be read."""
    try:
        if ctype == "application/pdf":
            from pypdf import PdfReader
            pages = PdfReader(io.BytesIO(blob)).pages[:3]
            words = "\n".join(p.extract_text() or "" for p in pages)
            return words if amounts(words) else "\n".join(_picture(i.data) for p in pages for i in list(p.images)[:2])
        return _picture(blob) if ctype.startswith("image/") else ""
    except Exception:  # noqa: BLE001  (a second opinion must never stop a receipt)
        return ""


def amounts(words: str) -> set[float]:
    return {float(a.replace(",", "")) for a in re.findall(r"(?<![\d.,])\d{1,3}(?:,\d{3})+\.\d\d(?!\d)|(?<![\d.,])\d+\.\d\d(?!\d)",
                                                          words or "")}


def check(j: "Jimmy", rd: "BillReading", blob: bytes, ctype: str, message: str) -> "BillReading":
    """The reading, checked. When the two readers can't agree on the total, it comes back with no amount."""
    if rd.doc_type != "invoice" or rd.handwritten or rd.total is None:
        return rd
    words = text(blob, ctype)
    seen = amounts(words)
    if not seen:
        j.db.log("receipt_ocr", result="nothing readable", ai_total=rd.total)
        return rd
    if rd.total in seen:
        j.db.log("receipt_ocr", result="agrees", ai_total=rd.total)
        return rd
    first = rd.total
    try:
        again = j.brain.read_bill(blob, ctype, message, ocr=words)
    except Exception as e:  # noqa: BLE001
        j.db.log("receipt_ocr", result="second look failed", ai_total=first, error=repr(e)[:200])
        again = None
    if again is not None and again.doc_type == "invoice" and again.total in seen:
        j.db.log("receipt_ocr", result="corrected", ai_total=first, total=again.total)
        return again
    j.db.log("receipt_ocr", result="disagrees", ai_total=first, ocr=sorted(seen)[-8:])
    note = f"Jimmy read a total of ${first:,.2f}, but his OCR check didn't find that amount on the paper"
    rd.notes = f"{rd.notes}; {note}" if rd.notes else note
    if len(rd.lines) <= 1:  # one car: a person gives the amount. A sheet of cars keeps its lines, with the note.
        rd.doubt, rd.total = first, None
        for ln in rd.lines:
            ln.amount = None
    return rd
