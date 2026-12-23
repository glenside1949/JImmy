"""Mock screenshots of known issues at the final inspection (fictional cars and people):
python -m jimmy.knownissues_mock /tmp/shots   (needs Playwright + Chromium and Pillow)."""
from __future__ import annotations

import pathlib
import re
import sys
import tempfile
from datetime import date

from . import auction, auctionsheet, board, carpage, inspections as I, knownissues as K, mockup, todo
from .inspection_mock import FILL, _img, shoot
from .models import DONE, Car, Person, Step

PRE = "Rear Bumper\tCracked\nRF Door\tDent/Paint Dmg\nCheck Engine Light\tOn\nWindshield\tStar in Glass"


def build(out_dir: str) -> dict:
    keep: dict = {}
    mockup.build(tempfile.mkdtemp(), keep)
    j, k, cfg, db, at = keep["j"], keep["k"], keep["cfg"], keep["db"], keep["at"]
    cfg.inspection_step_types["Body Damage"] = "BodyShop"
    k.team += [Person(id="t8", name="Nick Inspector", kind="team", mobile="717-555-0208", role="Check-in Inspector"),
               Person(id="t9", name="Ray Final", kind="team", mobile="717-555-0209", role="Final Inspector")]
    k.vendors += [Person(id="v7", name="Bucks Glass Co", kind="vendor", mobile="717-555-0109",
                         turnaround_days={"Glass": 2}, standard_price={"Glass": 240})]
    eq = Car(id="c4942", stock="4942", vin="2GNAXUEV1K6100942", year="2019", make="Chevrolet", model="Equinox LT",
             color="Silver", miles=88412, purchase_date=date(2026, 12, 4), target_sale=date(2026, 12, 18),
             current_location="Glenside lot", location_type="Lot", buyer="Ben Catanese", source="Manheim Pennsylvania")
    eq.purchase = {"light": "Yellow Light", "light_notes": "Check engine light on, announced", "cr_score": "2.8",
                   "pre_existing": PRE, "arb_requested": "No"}
    k.cars.append(eq)
    at(4, 14, 10)
    snap = k.snapshot()
    pic = [(_img("photo", (120, 60, 50)), "image/jpeg")]
    f = {f"r_{key}": "pass" for key, _ in I.CATEGORIES}
    f.update(r_body="fail", d_body="Rear bumper cracked on the left corner, RF door dent",
             r_glass="fail", d_glass="Star in the windshield, passenger side", v_body=mockup.V_BODY,
             v_glass="Bucks Glass Co", due_body="2026-12-11", due_glass="2026-12-10", parts="No", notes="Only one key", arb="1",
             arb_reason="Frame damage at the left rear rail, not announced")
    I.save(j, snap, snap.car("c4942"), snap.person("Nick Inspector"), I.CHECKIN, f, {"p_body": pic, "p_glass": pic})
    for s in k.snapshot().car("c4942").open_steps():
        k.update_step(s.id, {"status": DONE, "completed": date(2026, 12, 15)})
    at(16, 10, 30)
    snap = k.snapshot()
    ray = snap.person("Ray Final")

    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pages: dict = {}
    avatar = "data:image/jpeg;base64," + __import__("base64").b64encode(
        (pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes()).decode()

    def write(name: str, html: str, **how) -> None:
        p = out / f"{name}.html"
        p.write_text(re.sub(r"src='[^']*/photo/\d+'", "", html.replace("src='/jimmy.jpg'", f"src='{avatar}'")))
        pages[name] = (p, how)

    def cp(who: Person | None) -> str:
        c = snap.car("c4942")
        return carpage.render(j, snap, c, carpage.path(cfg, c), who, todo.code(cfg, who.name, db) if who else "")

    # 1. the final form, known issues at the top, marked
    items = K.issues(j, snap.car("c4942"))
    plan = {"Cracked": "fixed", "Dent/Paint": "fixed", "Check Engine Light · On": "disclose",
            "Check engine light on, announced": "disclose", "Star in Glass": "fixed", "windshield": "fixed",
            "Rear bumper cracked": "fixed", "Only one key": "disclose", "Frame damage": "disclose"}
    js = ["document.querySelector('input[name=ki_any][value=some]').click();",
          "const pick=(k,v)=>{if(v=='disclose')document.querySelector(`input[name=\"ki_${k}\"]`).click()};",
          "const note=(k,t)=>document.querySelector(`textarea[name=\"kn_${k}\"]`).value=t;"]
    for i in items:
        mark = next((v for w, v in plan.items() if w.lower() in i["text"].lower()), "fixed")
        js.append(f"pick({i['key']!r},'{mark}');")
    ce = next(i for i in items if i["text"].startswith("Check Engine"))
    js.append(f"note({ce['key']!r},'Code P0420, catalytic converter');")
    js.append("document.querySelector('input[name=video]') && (document.querySelector('input[name=video]').value='https://youtu.be/dQw4w9WgXcQ');"
              "document.querySelector('form.insp').dispatchEvent(new Event('change'));")
    FILL["known"] = "\n".join(js)
    write("01-final-form-known-issues", cp(ray), phone=True, anchor="inspect", fill="known", full=True, h=2300)

    # save that final check: 4 not fixed
    form = {f"r_{key}": "pass" for key, _ in I.CATEGORIES}
    form.update(ki_any="some", parts="No", video="https://youtu.be/dQw4w9WgXcQ")
    for i in items:
        if next((v for w, v in plan.items() if w.lower() in i["text"].lower()), "fixed") == "disclose":
            form[f"ki_{i['key']}"] = "1"
    form[f"kn_{ce['key']}"] = "Code P0420, catalytic converter"
    ok, msg = I.save(j, snap, snap.car("c4942"), ray, I.FINAL, form, {})
    assert ok, msg
    j.run()
    snap = k.snapshot()
    write("02-car-page-disclose", cp(snap.person("Joey")), phone=True, anchor="disclose")
    write("03-final-result-marks", cp(snap.person("Joey")), phone=True, anchor="inspect", full=True, h=1500)
    write("04-recon-board-tag", board.render(j, snap), anchor_text="Disclose 4")
    write("05-auction-list", auction.render(j, snap, date(2026, 12, 18), base="/t/sample"), anchor_text="Check Engine Light · On (Code")
    sheet = auctionsheet.build(j, snap, date(2026, 12, 18))
    write("06-auction-sheet-email", "<html><body style='margin:12px'>" + auctionsheet.html_table(sheet)
          + auctionsheet.announce_html(sheet) + "</body></html>")
    from html import escape
    text = escape(next((m["body"] for m in reversed(j.db.messages()) if "NOT fixed" in (m.get("body") or "")), ""))
    write("07-buyer-text", "<html><body style='font-family:-apple-system,sans-serif;background:#f2f2f7;padding:16px'>"
          "<div style='font-size:12px;color:#888;text-align:center'>Text from Jimmy (717) 899-9707</div>"
          f"<div style='background:#e5e5ea;border-radius:18px;padding:10px 14px;max-width:340px;margin-top:8px;"
          f"font-size:15px'>{text}</div></body></html>", phone=True)
    return pages


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else "knownissues-shots"
    for p in shoot(build(tempfile.mkdtemp()), d):
        print(p)
