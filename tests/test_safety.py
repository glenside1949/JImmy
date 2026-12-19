"""Downtime safeguards (Dec 18): page-error alerts, /health/deep checks, backup read-back and
late-backup alerts, the pre-deploy page check, and the nightly Render deploy with automatic rollback."""
from __future__ import annotations

import gzip
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import safety
from jimmy.backup import run_backup

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---- page errors alert right away, at most every 15 minutes --------------------------------------
def test_page_error_calls_on_error_and_still_shows_friendly_page():
    from jimmy.shell import install_error_pages
    seen, logged = [], []
    app = FastAPI()
    install_error_pages(app, lambda kind, **d: logged.append((kind, d)), lambda p, e: seen.append((p, e)))

    @app.get("/dashboard/boom")
    def boom():  # noqa: ANN202
        raise RuntimeError("no such table: cr_drops")

    r = TestClient(app, raise_server_exceptions=False).get("/dashboard/boom")
    assert r.status_code == 500 and "Something went wrong" in r.text
    assert seen == [("/dashboard/boom", "RuntimeError: no such table: cr_drops")]
    assert logged[0][0] == "page_error"


def test_alert_failure_never_hides_the_error_page():
    from jimmy.shell import install_error_pages
    app = FastAPI()

    def bad(p, e):  # noqa: ANN001, ANN202
        raise ValueError("twilio down")

    install_error_pages(app, lambda kind, **d: None, bad)

    @app.get("/dashboard/boom")
    def boom():  # noqa: ANN202
        raise RuntimeError("x")

    assert TestClient(app, raise_server_exceptions=False).get("/dashboard/boom").status_code == 500


# ---- /health/deep --------------------------------------------------------------------------------
def test_deep_ok_then_reports_a_missing_table(make):
    j = make()
    out = safety.deep(j)
    assert out["ok"] is True and out["problems"] == [] and out["page_errors_last_hour"] == 0
    with j.db.engine.begin() as c:
        c.exec_driver_sql("DROP TABLE cr_drops")
    out = safety.deep(j)
    assert out["ok"] is False and "cr_drops" in out["problems"][0]


def test_deep_counts_page_errors_and_last_backup(make):
    j = make()
    j.db.log("page_error", where="/dashboard", error="boom")
    run_backup(j.cfg, j.db, j.k, now=j.now())
    out = safety.deep(j)
    assert out["page_errors_last_hour"] == 1 and out["last_page_error"]["error"] == "boom"
    assert out["last_backup"]["at"] and out["last_backup"]["uploaded"] is False


# ---- backups are read back, late backups alert ---------------------------------------------------
class Bucket:
    def __init__(self, corrupt: str = ""):
        self.files, self.corrupt = {}, corrupt

    def put(self, k, b):  # noqa: ANN001, ANN201
        self.files[k] = b

    def get(self, k):  # noqa: ANN001, ANN201
        return b"broken" if self.corrupt and k.endswith(self.corrupt) else self.files[k]


def test_backup_reads_every_file_back(make):
    j = make()
    up = Bucket()
    run_backup(j.cfg, j.db, j.k, now=j.now(), uploader=up)
    assert len(up.files) == 5
    assert all(isinstance(json.loads(gzip.decompress(b)), (list, dict)) for b in up.files.values())
    assert safety.last_backup(j.db)["verified"] is True


def test_backup_that_reads_back_wrong_fails(make):
    j = make()
    with pytest.raises(RuntimeError, match="reads back different"):
        run_backup(j.cfg, j.db, j.k, now=j.now(), uploader=Bucket(corrupt="messages.json.gz"))
    assert safety.last_backup(j.db)["at"] is None


def test_late_backup_alerts_once_a_day(make, monkeypatch):
    monkeypatch.delenv("JIMMY_FAKE", raising=False)
    j = make()
    safety.hourly(j)
    safety.hourly(j)
    alerts = [e for e in j.db.events("health_alert") if "backup is late" in e["data"]["reason"]]
    assert len(alerts) == 1 and "never" in alerts[0]["data"]["reason"]
    j2 = make()
    run_backup(j2.cfg, j2.db, j2.k, now=j2.now())
    n = len(j2.db.events("health_alert"))
    safety.hourly(j2)
    assert len(j2.db.events("health_alert")) == n  # fresh backup: no alert


# ---- the page check (python -m jimmy.smoke) ------------------------------------------------------
def test_page_check_opens_every_page_on_a_fresh_database(tmp_path):
    env = {**os.environ, "PYTHONPATH": ROOT, "JIMMY_FAKE": "1", "DATABASE_URL": f"sqlite:///{tmp_path}/s.db",
           "BACKUP_LOCAL_DIR": str(tmp_path / "b"), "JIMMY_PHOTO_DIR": str(tmp_path / "p")}
    env.pop("JIMMY_READ_ONLY", None)
    init = subprocess.run([sys.executable, "-m", "jimmy.cli", "init-db"], cwd=str(tmp_path), env=env,
                          capture_output=True, text=True, timeout=120)
    assert init.returncode == 0, init.stderr
    out = subprocess.run([sys.executable, "-m", "jimmy.smoke"], cwd=str(tmp_path), env=env,
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-3000:]
    n = int(out.stdout.split("opened ")[1].split(" ")[0])
    assert n > 100  # dashboard, every to-do page and every car page


# ---- nightly deploy to Render --------------------------------------------------------------------
def _load_deploy():
    spec = importlib.util.spec_from_file_location("render_deploy", os.path.join(ROOT, "scripts", "render_deploy.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class FakeRender:
    """Render API + Jimmy's health endpoints."""

    def __init__(self, m, new_build="live", healthy_after=True):  # noqa: ANN001
        self.m, self.new_build, self.healthy_after = m, new_build, healthy_after
        self.calls, self.reports = [], []
        self.deployed = False
        self.rolled_back = False
        self.backup_at = None
        self.svcs = {n: f"srv-{n}" for n in [m.WEB] + m.CRONS}
        self.deps = {sid: [{"id": f"{sid}-old", "status": "live", "commit": {"id": "aaaaaaa1"}},
                           {"id": f"{sid}-older", "status": "deactivated", "commit": {"id": "bbbbbbb2"}}]
                     for sid in self.svcs.values()}

    def __call__(self, method, url, body=None, headers=None, timeout=30):  # noqa: ANN001, ANN204
        self.calls.append((method, url, body))
        path = url.split("/v1", 1)[1] if "api.render.com" in url else url.split("glensideauto.com", 1)[1]
        if path.startswith("/services?name="):
            name = path.split("=")[1].split("&")[0]
            return 200, [{"service": {"id": self.svcs[name], "name": name}}]
        if path.startswith("/cron-jobs/") and path.endswith("/runs"):
            self.backup_at = (self.m.now() + timedelta(seconds=1)).isoformat()
            return 202, None
        if path.endswith("/deploys") and method == "POST":
            sid = path.split("/")[2]
            d = {"id": f"{sid}-new", "status": self.new_build, "commit": {"id": (body or {}).get("commitId", "")}}
            self.deps[sid].insert(0, d)
            if d["status"] == "live":
                self.deps[sid][1]["status"] = "deactivated"
            self.deployed = True
            return 201, d
        if "/deploys?" in path:
            return 200, [{"deploy": d} for d in self.deps[path.split("/")[2]]]
        if "/deploys/" in path:
            sid, did = path.split("/")[2], path.split("/")[4]
            return 200, next(d for d in self.deps[sid] if d["id"] == did)
        if path.endswith("/rollback"):
            self.rolled_back = True
            sid = path.split("/")[2]
            d = {"id": f"{sid}-rb", "status": "live", "commit": {"id": "rolledbk"}}
            self.deps[sid].insert(0, d)
            return 201, d
        if path == "/health":
            return 200, {"ok": True}
        if path == "/health/deep":
            ok = not (self.deployed and not self.healthy_after) or self.rolled_back
            return (200 if ok else 503), {"ok": ok, "problems": [] if ok else ["tables missing: cr_drops"],
                                          "last_backup": {"at": self.backup_at}}
        if path == "/admin/deploy-report":
            self.reports.append(body)
            return 200, {"ok": True}
        raise AssertionError(f"unexpected call {method} {url}")


@pytest.fixture
def dep(monkeypatch):
    m = _load_deploy()
    monkeypatch.setattr(m, "sleep", lambda s: None)
    monkeypatch.setattr(m, "now", lambda: datetime(2026, 12, 19, 4, 30, tzinfo=timezone.utc))  # 11:30 PM ET
    monkeypatch.setenv("JIMMY_ADMIN_TOKEN", "t")
    return m


def test_night_deploy_backs_up_first_then_web_then_jobs(dep, monkeypatch):
    f = FakeRender(dep)
    monkeypatch.setattr(dep, "http", f)
    assert dep.deploy(dep.Render("k"), "c0ffee12") == 0
    posts = [u for (meth, u, _b) in f.calls if meth == "POST" and "api.render.com" in u]
    assert posts[0].endswith("/cron-jobs/srv-jimmy-nightly-backup/runs")  # backup before anything changes
    assert posts[1].endswith("/services/srv-jimmy-web/deploys")
    assert [p.split("/")[-2] for p in posts[2:]] == [f"srv-{n}" for n in dep.CRONS]
    assert not f.rolled_back and f.reports[-1]["ok"] is True


def test_broken_update_is_rolled_back_and_jobs_not_touched(dep, monkeypatch):
    f = FakeRender(dep, healthy_after=False)
    monkeypatch.setattr(dep, "http", f)
    assert dep.deploy(dep.Render("k"), "c0ffee12") == 1
    rb = [(u, b) for (meth, u, b) in f.calls if u.endswith("/rollback")]
    assert rb == [("https://api.render.com/v1/services/srv-jimmy-web/rollback", {"deployId": "srv-jimmy-web-old"})]
    assert not any(u.endswith("/deploys") and "jimmy-hourly" in u for (meth, u, _b) in f.calls if meth == "POST")
    assert f.reports[-1]["ok"] is False and "Rolled back" in f.reports[-1]["text"]


def test_failed_build_leaves_old_version_running(dep, monkeypatch):
    f = FakeRender(dep, new_build="build_failed")
    monkeypatch.setattr(dep, "http", f)
    assert dep.deploy(dep.Render("k"), "c0ffee12") == 1
    assert not f.rolled_back and "still running" in f.reports[-1]["text"]


def test_no_daytime_updates_unless_emergency(dep, monkeypatch):
    f = FakeRender(dep)
    monkeypatch.setattr(dep, "http", f)
    monkeypatch.setattr(dep, "now", lambda: datetime(2026, 12, 18, 16, 0, tzinfo=timezone.utc))  # 11 AM ET
    assert dep.deploy(dep.Render("k"), "c0ffee12") == 3 and f.calls == []
    assert dep.deploy(dep.Render("k"), "c0ffee12", anytime=True) == 0


def test_nothing_new_means_no_deploy(dep, monkeypatch):
    f = FakeRender(dep)
    monkeypatch.setattr(dep, "http", f)
    assert dep.deploy(dep.Render("k"), "aaaaaaa1") == 0
    assert not any(meth == "POST" for (meth, _u, _b) in f.calls)


def test_rollback_by_hand_goes_to_the_version_before(dep, monkeypatch):
    f = FakeRender(dep)
    monkeypatch.setattr(dep, "http", f)
    assert dep.rollback(dep.Render("k")) == 0
    rb = [b for (meth, u, b) in f.calls if u.endswith("/rollback")]
    assert rb[0] == {"deployId": "srv-jimmy-web-older"} and len(rb) == 1 + len(dep.CRONS)


def test_key_without_job_permission_uses_last_nights_verified_backup(dep, monkeypatch):
    f = FakeRender(dep)
    real = f.__call__

    def no_runs(method, url, body=None, headers=None, timeout=30):  # noqa: ANN001, ANN202
        if "/cron-jobs/" in url:
            return 403, {"message": "forbidden"}
        code, out = real(method, url, body, headers, timeout)
        if url.endswith("/health/deep") and isinstance(out, dict):
            out["last_backup"] = {"at": "2026-12-18T07:31:00+00:00", "hours_ago": 21.0, "verified": verified[0]}
        return code, out

    verified = [True]
    monkeypatch.setattr(dep, "http", no_runs)
    assert dep.deploy(dep.Render("k"), "c0ffee12") == 0
    f2 = FakeRender(dep)
    real = f2.__call__
    verified[0] = False
    with pytest.raises(dep.Problem, match="no verified backup"):  # main() reports it and exits 1
        dep.deploy(dep.Render("k"), "c0ffee12")
    assert not any(meth == "POST" and u.endswith("/deploys") for (meth, u, _b) in f2.calls)
