import os


def test_web_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/a.db")
    monkeypatch.setenv("JIMMY_ADMIN_TOKEN", "secret")
    monkeypatch.setenv("JIMMY_INBOUND_EMAIL_SECRET", "e")
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    import importlib
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    assert c.get("/health").json()["ok"]
    assert c.post("/admin/run").status_code == 403
    assert c.post("/admin/run", headers={"x-admin-token": "secret"}).status_code == 200
    r = c.post("/twilio/sms", data={"From": "+17175550101", "Body": "4821 yes", "NumMedia": "0"})
    assert r.status_code == 200 and "<Response>" in r.text
    assert c.post("/email/inbound?token=bad", json={}).status_code == 403
    r = c.post("/email/inbound?token=e", json={"From": "mech@example.com", "TextBody": "4790 invoice coming"})
    assert r.status_code == 200


def test_photo_page(tmp_path, monkeypatch):
    import base64, importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/b.db")
    monkeypatch.setenv("JIMMY_INBOUND_EMAIL_SECRET", "e")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    from jimmy import photos as P
    c = TestClient(appmod.app)
    att = [{"Name": "a.jpg", "ContentType": "image/jpeg", "Content": base64.b64encode(b"jpgbytes").decode()}]
    c.post("/email/inbound?token=e", json={"From": "body@example.com", "TextBody": "before 4821", "Attachments": att})
    sig = P.sign(appmod.jimmy.cfg, "c1")
    assert c.get("/photos/c1?sig=bad").status_code == 403
    page = c.get(f"/photos/c1?sig={sig}")
    assert page.status_code == 200 and "Before (1)" in page.text
    pid = appmod.jimmy.db.photos(car_id="c1")[0]["id"]
    assert c.get(f"/photos/c1/file/{pid}?sig={sig}").content == b"jpgbytes"
