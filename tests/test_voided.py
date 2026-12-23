"""Voided: our purchase was undone (Marc, Dec 22). The fourth status, never a sale, and the page stays."""
from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from jimmy import carstatus as CS, owner, search, soldcar, teamasks, titles, todo
from jimmy.kintone import RealKintone
from jimmy.models import IN_STOCK, SOLD, VOIDED
from tests.test_dashboard import sign_in, site  # noqa: F401


def _first(j):
    return next(c for c in j.k.snapshot().cars if c.status == IN_STOCK and c.open_steps())


def _void(j, car, note=""):
    return CS.car_act(j, car, j.k.snapshot().person("Ben Catanese"), {"status": VOIDED, "note": note})


def test_voided_leaves_every_list_quietly_and_can_come_back(make):
    j = make(lean=True)
    j.run()
    car, other = _first(j), next(c for c in j.k.snapshot().cars if c.id != _first(j).id)
    who = j.k.snapshot().person("Dan Driver")
    assert "Only owners and managers" in CS.car_act(j, car, who, {"status": VOIDED})
    j.db.add_job(car_id=car.id, kind="move", from_loc="x", to_loc="y", due="2026-12-17", step_id=None)
    for ids, body in (([car.id], "about it"), ([car.id, other.id], "about two cars")):
        j.db.add_message(direction="held", channel="sms", person="Dan Driver", body=body, status="held", car_ids=ids, step_ids=[])
        j.db.queue_message(channel="sms", person="Dan Driver", intended_to="+17175550100", subject="", body=body, car_ids=ids,
                           step_ids=[], provider_id="x")
    j.db.open_ask(car.open_steps()[0].vendor or "Vendor", "chase", car.id, car.open_steps()[0].id, "when?")
    teamasks.post(j, j.k.snapshot(), j.k.snapshot().person("Ben Catanese"), car, "@Dan is it void on NextGear?")
    sent = len(j.db.messages("out"))
    msg = _void(j, car, "Back to the seller")
    assert "is now Voided" in msg and "NextGear" in msg and "open recon step" in msg
    snap = j.k.snapshot()
    assert snap.car(car.id) is None and not j.db.jobs(car_id=car.id)
    assert [m["body"] for m in j.db.held() if car.id in m["car_ids"]] == ["about two cars"]
    assert [m["body"] for m in j.db.queued() if car.id in m["car_ids"]] == ["about two cars"]
    assert not [a for a in j.db.open_asks() if a["car_id"] == car.id]
    assert len(j.db.messages("out")) == sent  # nobody was told
    ask = next(t for t in todo.team_tasks(j, snap, snap.person("Dan Driver")) if t.id.startswith("ask:"))
    assert car.stock in ask.detail  # a teammate's own question stays, and still says which car
    assert car.id not in {g.car_id for g in owner.gone_cars(j, snap)}
    assert car.vin not in {r["vin"] for r in titles.rows(j, snap)[0]} | {r["vin"] for r in CS.rows(j, snap)[0]}
    # back again
    gone = soldcar.load(j, vin=car.vin)
    assert gone.status == VOIDED and "back in stock" in CS.car_act(j, gone, snap.person("Ben Catanese"), {"status": IN_STOCK})
    assert j.k.snapshot().car(car.id) is not None and not CS.voided(j)


def test_its_page_search_and_the_voided_view(site):  # noqa: F811
    j, c, who = site
    sign_in(j, c, who["owner"].email)
    car = _first(j)
    path = "/dashboard" + soldcar.path(j.cfg, car.vin, car.stock)
    html = c.get(path).text
    assert "Mark it voided" in html and "stvoid" in html
    r = c.post(path + "/act", data={"action": "car_status", "status": VOIDED, "note": "Seller took it back"}, follow_redirects=False)
    page = c.get(r.headers["location"]).text
    assert "is now Voided" in page and ">Voided</span>" in page and soldcar.VOID_ONLY in page and soldcar.VIEW_ONLY not in page
    assert "Mark it voided" not in page and "Status IN STOCK → VOIDED" in page
    found = search.render(j, j.k.snapshot(), who["owner"], car.stock, "/t/x/search", "/t/x", me="x")
    assert "Our purchase was undone" in found and ">Sold</span>" not in found and "1 voided car" in found
    view = c.get("/dashboard/pendingsold?show=voided").text
    assert car.stock in view and "Seller took it back" in view
    assert car.stock not in c.get("/dashboard/titles?b=sold_no").text


def _kintone(j, choices):
    sent, asked = [], []

    def handler(req):
        if req.method == "PUT":
            sent.append(json.loads(req.content)["record"])
            return httpx.Response(200, json={"revision": "2"})
        if req.url.path.endswith("fields.json"):
            return httpx.Response(200, json={"properties": {
                "status": {"type": "DROP_DOWN", "label": "Status", "options": {c: {"label": c, "index": "0"} for c in choices}}}})
        asked.append(req.url.params["query"])
        rec = {"$id": {"value": "5"}, "vin": {"value": "1HGCM82633A000005"}, "stock_number": {"value": "S5"}}
        return httpx.Response(200, json={"records": [rec]})
    j.cfg.kintone_car_app = "7"
    return RealKintone(j.cfg, httpx.Client(base_url="https://x.example.com", transport=httpx.MockTransport(handler))), sent, asked


@pytest.mark.parametrize("choice", ["VOIDED", "Voided", "Void"])
def test_real_kintone_uses_its_own_spelling(make, choice):
    k, sent, asked = _kintone(make(), ["IN STOCK", "PENDING", "SOLD", choice])
    k.set_status("5", VOIDED)
    assert sent == [{"status": {"value": choice}}]
    assert k.voided_records()[0]["stock"] == "S5" and asked[-1].startswith(f'status in ("{choice}")')
    k.sold_records(date(2026, 12, 1))
    assert f'not in ("IN STOCK", "PENDING", "{choice}")' in asked[-1]


def test_real_kintone_without_the_choice(make):
    """Kintone refuses a search or a save that names a choice it doesn't have, so neither is tried."""
    choices = ["IN STOCK", "PENDING", "SOLD"]
    k, sent, asked = _kintone(make(), choices)
    assert k.voided_records() == [] and not asked
    k.sold_records(date(2026, 12, 1))
    assert 'not in ("IN STOCK", "PENDING")' in asked[-1]
    with pytest.raises(Exception, match="add the choice VOIDED"):
        k.set_status("5", VOIDED)
    assert not sent
    choices.append("VOIDED")  # added while Jimmy is running: the next press sees it
    k.set_status("5", VOIDED)
    assert sent and k.voided_records()


def test_voided_in_kintone_itself_stops_on_the_next_run(make):
    j = make(lean=True)
    j.run()
    car = _first(j)
    CS._store(j).set_status(car.id, VOIDED)
    j.kintone_raw = type("K", (), {"voided_records": lambda self: [
        {"car_id": car.id, "vin": car.vin, "stock": car.stock, "year": car.year, "make": car.make, "model": car.model}]})()
    j.db.add_job(car_id=car.id, kind="move", from_loc="x", to_loc="y", due="2026-12-17", step_id=None)
    assert not j.run().errors
    assert not j.db.jobs(car_id=car.id) and car.id not in {g.car_id for g in owner.gone_cars(j, j.k.snapshot())}


def test_sold_then_voided_clears_the_sale_jimmy_wrote(make):
    j = make(lean=True)
    car = _first(j)
    ben = j.k.snapshot().person("Ben Catanese")
    CS.car_act(j, car, ben, {"status": SOLD, "how": "Retail", "sold_date": j.today().isoformat(), "sold_price": "9500"})
    assert "now Voided" in _void(j, soldcar.load(j, vin=car.vin))
    got = soldcar.load(j, vin=car.vin)
    assert (got.status, got.sold_date) == (VOIDED, None)
    assert car.vin not in {r["vin"] for r in CS.rows(j, j.k.snapshot())[0]}
