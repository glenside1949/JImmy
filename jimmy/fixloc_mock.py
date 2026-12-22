"""Mock screenshots of Fix car locations (fictional cars and people):
python -m jimmy.fixloc_mock /tmp/shots   (needs Playwright + Chromium)."""
from __future__ import annotations

import base64
import pathlib
import sys
import tempfile

from . import carpage, fixloc, mockup, todo
from .dashboard import page
from .inspection_mock import shoot

OLD = ["MAA Lane 12", "Glenside", "VW storage", "Keystone Collision", "Glenside lot", "MAA"]


def build(out_dir: str) -> dict:
    keep: dict = {}
    mockup.build(tempfile.mkdtemp(), keep)
    j, k, cfg, db = keep["j"], keep["k"], keep["cfg"], keep["db"]
    for i, c in enumerate(k.cars[:9]):  # what came over from Kintone's Vehicle Location
        c.current_location, c.location_source = OLD[i % len(OLD)], "Kintone import"
    snap = k.snapshot()
    dan = snap.person("Dan Driver")
    code = todo.code(cfg, dan.name, db)
    avatar = "data:image/jpeg;base64," + base64.b64encode(
        (pathlib.Path(__file__).parent / "static" / "jimmy.jpg").read_bytes()).decode()
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pages: dict = {}

    def write(name: str, html: str, **how) -> None:
        f = out / f"{name}.html"
        f.write_text(html.replace("src='/jimmy.jpg'", f"src='{avatar}'"))
        pages[name] = (f, how)

    msg = "Moved stock 4904 to Manheim lot. Saved with your name."
    body = fixloc.body(j, snap, dan, f"/t/{code}/locations", f"/t/{code}/locations", "check", msg,
                       lambda c: carpage.path(cfg, c))
    write("01-fix-locations-phone", page("Fix car locations", "Glenside Auto Sales · back to my list", body), phone=True)
    ticked = body.replace("type=checkbox name=cars value='c4901'", "type=checkbox checked name=cars value='c4901'") \
        .replace("type=checkbox name=cars value='c4902'", "type=checkbox checked name=cars value='c4902'") \
        .replace("type=checkbox name=cars value='c4903'", "type=checkbox checked name=cars value='c4903'")
    write("02-move-several-at-once", page("Fix car locations", "Glenside Auto Sales · back to my list", ticked),
          phone=True, anchor="flbulk")
    c = snap.car("c4902") or snap.cars[1]
    write("03-car-page-move-buttons", carpage.render(j, snap, c, carpage.path(cfg, c), dan, code), phone=True,
          anchor="move")
    return pages


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else "fixloc-shots"
    for p in shoot(build(tempfile.mkdtemp()), d):
        print(p)
