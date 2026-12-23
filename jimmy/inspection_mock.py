"""Mock screenshots of the check-in and final inspections (fictional cars and people):
python -m jimmy.inspection_mock /tmp/shots   (needs Playwright + Chromium and Pillow)."""
from __future__ import annotations

import base64
import io
import pathlib
import re
import sys
import tempfile
from datetime import date

from . import auction, board, carpage, inspections as I, mockup, people, todo
from .models import DONE, Car, Person, Step


def _img(label: str, color: tuple[int, int, int], size=(200, 150)) -> bytes:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", size, color)
    ImageDraw.Draw(im).text((10, size[1] // 2 - 6), label, fill="white")
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


def build(out_dir: str) -> dict[str, tuple[pathlib.Path, dict]]:
    """Writes the HTML pages; returns name -> (file, how to shoot it)."""
    keep: dict = {}
    mockup.build(tempfile.mkdtemp(), keep)
    j, k, cfg, db, at = keep["j"], keep["k"], keep["cfg"], keep["db"], keep["at"]
    cfg.inspection_step_types["Body Damage"] = "BodyShop"  # the sample vendors call it BodyShop
    k.team += [Person(id="t8", name="Nick Inspector", kind="team", mobile="717-555-0208", role="Check-in Inspector"),
               Person(id="t9", name="Ray Final", kind="team", mobile="717-555-0209", role="Final Inspector")]
    k.vendors += [
        Person(id="v7", name="Bucks Glass Co", kind="vendor", mobile="717-555-0109", turnaround_days={"Glass": 2},
               standard_price={"Glass": 240}),
        Person(id="v8", name="Lancaster Dent Pros", kind="vendor", mobile="717-555-0110", on_site=True,
               turnaround_days={"PDR": 1}, standard_price={"PDR": 150}),
        Person(id="v9", name="Manheim Wheel & Tire", kind="vendor", mobile="717-555-0111",
               turnaround_days={"Wheels": 2}, standard_price={"Wheels": 120})]

    def car(n, ymm, bought, run, steps=(), loc="Glenside lot", buyer="Ben Catanese", src="JL Freed"):
        y, mk, md = ymm.split(" ", 2)
        c = Car(id=f"c{n}", stock=str(n), vin=f"1XXXX00000A00{n}", year=y, make=mk, model=md,
                purchase_date=date.fromisoformat(bought), target_sale=date.fromisoformat(run) if run else None,
                current_location=loc, location_type="Lot", buyer=buyer, source=src)
        for i, st in enumerate(steps):
            c.steps.append(Step(id=f"s{n}_{i}", car_id=c.id, order=i, **st))
        k.cars.append(c)

    car(4931, "2018 Toyota Highlander XLE", "2026-12-14", "2027-01-08")
    car(4932, "2017 Ford F-150 XLT", "2026-12-11", "2027-01-08", src="Manheim Pennsylvania")
    car(4933, "2020 Honda Civic LX", "2026-12-14", None, loc="Overflow lot")
    car(4934, "2019 Chevrolet Equinox LT", "2026-12-04", "2026-12-18", steps=[
        {"type": "BodyShop", "vendor": mockup.V_BODY, "status": DONE, "completed": date(2026, 12, 11),
         "approved_estimate": 640, "owner": "Joey"},
        {"type": "Detail", "status": DONE, "completed": date(2026, 12, 14), "owner": "Dee Detail"}])
    car(4935, "2016 Honda Pilot EX-L", "2026-12-01", "2026-12-18", steps=[
        {"type": "Mechanical", "vendor": mockup.V_MECH, "status": DONE, "completed": date(2026, 12, 10),
         "approved_estimate": 380, "owner": "Joey"}])

    snap = k.snapshot()
    nick, ray = snap.person("Nick Inspector"), snap.person("Ray Final")
    pic = [(_img(f"photo {i}", c), "image/jpeg") for i, c in
           enumerate([(120, 60, 50), (70, 70, 90), (60, 90, 70), (110, 100, 60)])]

    def form(fails: dict, **extra) -> dict:
        f = {f"r_{key}": "fail" if key in fails else "pass" for key, _ in I.CATEGORIES}
        for key, txt in fails.items():
            f[f"d_{key}"] = txt
        f.update(extra)
        return f

    # Friday: Nick checks in the F-150. Body, Glass and Fluids fail; parts needed; major mechanical? no
    at(11, 14, 20)
    I.save(j, snap, snap.car("c4932"), nick, I.CHECKIN, form(
        {"body": "Rear bumper scraped and cracked on the left corner, tailgate dent above the handle",
         "glass": "Windshield chip low on the passenger side, starting to run",
         "fluids": "Oil dark and a quart low, coolant low"},
        parts="Yes", notes="Missing second key. Tonneau cover latch broken.",
        v_body=mockup.V_BODY, v_glass="Bucks Glass Co", v_fluids=mockup.V_MECH,
        due_body="2026-12-23", due_glass="2026-12-18", due_fluids="2026-12-21"),
        {"p_body": pic[:2], "p_glass": pic[2:3], "p_fluids": pic[3:4]})
    # the Pilot passed its final check with a walkaround video
    at(11, 15, 40)
    snap = k.snapshot()
    I.save(j, snap, snap.car("c4935"), ray, I.FINAL, form({}, parts="No", video="https://youtu.be/dQw4w9WgXcQ"), {})
    at(14, 9, 15)
    j.run()
    snap = k.snapshot()

    pics = {ph["id"]: "data:image/jpeg;base64," + base64.b64encode(j.photo_store.get(ph["storage_key"])).decode()
            for ph in db.photos()}
    thumb = "data:image/jpeg;base64," + base64.b64encode(_img("  Walkaround video (YouTube)", (25, 25, 25), (320, 180))).decode()
    avatar = "data:image/jpeg;base64," + base64.b64encode(
        (pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes()).decode()

    def finish(html: str) -> str:
        html = html.replace("src='/jimmy.jpg'", f"src='{avatar}'")
        html = re.sub(r"(/car/[^'\"]+|/t/\w+)/photo/(\d+)", lambda m: pics.get(int(m.group(2)), ""), html)
        return re.sub(r"https://img\.youtube\.com/vi/[\w-]+/mqdefault\.jpg", thumb, html)

    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pages: dict[str, tuple[pathlib.Path, dict]] = {}

    def write(name: str, html: str, **how) -> None:
        f = out / f"{name}.html"
        f.write_text(finish(html))
        pages[name] = (f, how)

    def cp(n: str, who: Person | None) -> str:
        c = snap.car(f"c{n}")
        return carpage.render(j, snap, c, carpage.path(cfg, c), who, todo.code(cfg, who.name, db) if who else "")

    write("01-inspector-list", todo.render(j, snap, nick, f"/t/{todo.code(cfg, nick.name, db)}"), phone=True)
    write("02-checkin-form", cp(4931, nick), phone=True, anchor="inspect", fill="checkin", full=True, h=3300)
    write("03-checkin-saved", cp(4932, snap.person("Joey")), phone=True, anchor="inspect", full=True, h=2600)
    write("04-final-form", cp(4934, ray), phone=True, anchor="inspect", fill="final", full=True, h=3300)
    write("05-final-passed-video", cp(4935, None), phone=True, anchor="inspect")
    write("06-recon-board-waiting", board.render(j, snap), anchor="waiting")
    write("07-auction-list-video", auction.render(j, snap, date(2026, 12, 18), base="/t/sample"))
    write("08-people-inspectors", people.render(j, snap, snap.person("Ben Catanese"), "/t/x"), anchor_text="Nick Inspector")
    return pages


FILL = {
    "checkin": """
      const ic = (k, v) => document.querySelector(`input[name=r_${k}][value=${v}]`).click();
      for (const k of ['pdr','upholstery','mechanical','fluids','wheels']) ic(k, 'pass');
      ic('body', 'fail'); ic('glass', 'fail'); ic('detail', 'fail');
      document.querySelector('textarea[name=d_body]').value = 'Front bumper scuffed on the right corner, small dent in the right front fender';
      document.querySelector('textarea[name=d_glass]').value = 'Crack across the windshield, driver side';
      document.querySelector('input[name=parts][value=Yes]').click();
      document.querySelector('textarea[name=notes]').value = 'Needs a second key';
      document.querySelector('form.insp').dispatchEvent(new Event('change'));
    """,
    "final": """
      document.querySelector('input[name=video]').value = 'https://youtu.be/dQw4w9WgXcQ';
      for (const [k,_] of [['body'],['pdr'],['glass'],['upholstery'],['mechanical'],['fluids'],['wheels'],['detail']])
        document.querySelector(`input[name=r_${k}][value=pass]`).click();
      document.querySelector('input[name=parts][value=No]').click();
      document.querySelector('form.insp').dispatchEvent(new Event('change'));
    """,
}


def shoot(pages: dict, shots: str) -> list[pathlib.Path]:
    from playwright.sync_api import sync_playwright
    out = pathlib.Path(shots)
    out.mkdir(parents=True, exist_ok=True)
    files = []
    with sync_playwright() as pw:
        import os
        exe = os.environ.get("CHROMIUM_PATH") or ("/opt/pw-browsers/chromium" if os.path.isfile("/opt/pw-browsers/chromium") else None)
        b = pw.chromium.launch(executable_path=exe) if exe else pw.chromium.launch()
        for name, (f, how) in pages.items():
            phone = how.get("phone")
            pg = b.new_page(viewport={"width": 420 if phone else 1200, "height": 900}, device_scale_factor=2)
            pg.route("**/*", lambda r: r.abort() if r.request.url.startswith("http") else r.continue_())
            pg.goto(f.as_uri())
            if how.get("fill"):
                pg.evaluate(FILL[how["fill"]])
            dest = out / f"{name}.png"
            if how.get("anchor"):
                pg.evaluate(f"document.getElementById('{how['anchor']}').scrollIntoView()")
                if how.get("full"):
                    el = pg.locator(f"#{how['anchor']}")
                    top = el.evaluate("e => e.getBoundingClientRect().top + window.scrollY")
                    pg.screenshot(path=str(dest), full_page=True,
                                  clip={"x": 0, "y": top - 8, "width": 420, "height": how.get("h", 2200)})
                else:
                    pg.screenshot(path=str(dest))
            elif how.get("anchor_text"):
                pg.get_by_text(how["anchor_text"]).first.scroll_into_view_if_needed()
                pg.screenshot(path=str(dest))
            else:
                pg.screenshot(path=str(dest), full_page=True)
            files.append(dest)
            pg.close()
        b.close()
    return files


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else "inspection-shots"
    for p in shoot(build(tempfile.mkdtemp()), d):
        print(p)
