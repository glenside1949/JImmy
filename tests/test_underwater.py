"""Underwater cars: cost so far (purchase + recon + $27/day) vs MMR (Marc, Dec 13)."""
import json
from datetime import timedelta

import httpx

from jimmy import underwater
from tests.test_dashboard import sign_in, site  # noqa: F401


def _live(snap):
    return [c for c in snap.cars if c.status in ("IN STOCK", "PENDING")]


def test_math_and_never_guesses(make):
    j = make()
    snap = j.k.snapshot()
    a, b, c = _live(snap)[:3]
    for car in (a, b, c):
        car.purchase_date = j.today() - timedelta(days=10)
        car.steps = []
    a.purchase_price, a.mmr = 10_000, 10_100  # cost 10,270 > 10,100: under by 170
    b.purchase_price, b.mmr = 10_000, 11_000  # cushion 730 = 27 days
    c.purchase_price, c.mmr = 10_000, None   # can't tell
    rows = {r.car.id: r for r in underwater.rows(j, snap)}
    assert rows[a.id].cost == 10_270 and rows[a.id].gap == -170
    assert rows[b.id].gap == 730 and rows[b.id].mmr_from == "Inventory app"
    assert not rows[c.id].known
    html = underwater.render(j, snap)
    assert "Underwater (" in html and "$170" in html and "27 days" in html and "tell yet (" in html


def test_typed_mmr_wins_and_is_logged(make):
    j = make()
    snap = j.k.snapshot()
    car = _live(snap)[0]
    car.purchase_price, car.mmr = 5_000, 9_000
    msg = underwater.save(j, snap, "Marc", f"Stock,MMR\n{car.stock}, $4,500\nNOPE123, 100")
    assert "Saved 1 MMR." in msg and "NOPE123" in msg
    r = next(r for r in underwater.rows(j, snap) if r.car.id == car.id)
    assert r.mmr == 4500 and r.mmr_from.startswith("entered by Marc") and r.gap < 0
    assert any(e["kind"] == "mmr_entered" for e in j.db.events())
    underwater.save(j, snap, "Marc", f"{car.vin}\t0")  # 0 clears: back to the Inventory field
    r = next(r for r in underwater.rows(j, snap) if r.car.id == car.id)
    assert r.mmr == 9000 and r.mmr_from == "Inventory app"


def test_page_for_managers_and_post_works_read_only(site):  # noqa: F811
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/underwater")
    assert page.status_code == 200 and "Underwater cars" in page.text and "/t/" not in page.text
    assert "cars underwater" in c.get("/dashboard/home").text
    j.cfg.read_only = True
    car = _live(j.k.snapshot())[0]
    r = c.post("/dashboard/underwater", data={"mmrs": f"{car.stock}, 12000"}, follow_redirects=False)
    assert r.status_code == 303 and "Saved" in r.headers["location"].replace("%20", " ")
    assert json.loads(j.db.get(underwater.KEY + car.id))["value"] == 12000


def test_kintone_purchase_price_and_mmr_read():
    from jimmy.config import Config
    from jimmy.kintone import RealKintone
    recs = [{"$id": {"value": "1"}, "stock": {"value": "S1"}, "status": {"value": "IN STOCK"},
             "Purchase_Date": {"value": "2026-12-01"}, "Purchase_Price": {"value": "8,500"},
             "MMR_at_Purchase": {"value": "9000"}, "MMR": {"value": "$8,900"}}]
    cfg = Config()
    cfg.kintone_car_app, cfg.kintone_steps_app = "7", ""
    k = RealKintone(cfg, client=httpx.Client(base_url="https://x.invalid",
                                             transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"records": recs}))))
    car = k.snapshot().cars[0]
    assert car.purchase_price == 8500 and car.mmr == 9000  # MMR at purchase, not a later MMR
