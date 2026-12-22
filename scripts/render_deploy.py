#!/usr/bin/env python3
"""Night-only, checked, roll-back-able deploys of Jimmy to Render (Marc, Dec 18: "updates at night only").

Run by .github/workflows/deploy.yml after the tests and the page check pass. Uses only the Python
standard library, so it needs nothing installed.

  python scripts/render_deploy.py deploy --sha <commit>     backup, update the web service, check it,
                                                            roll back if broken, then the cron jobs
  python scripts/render_deploy.py rollback                  put the web service (and cron jobs) back on
                                                            the update before the one that's live now
  python scripts/render_deploy.py status                    what's live on each service

Settings (GitHub > Settings > Secrets and variables > Actions):
  RENDER_API_KEY      Render > Account settings > API keys
  JIMMY_ADMIN_TOKEN   the value Render generated for JIMMY_ADMIN_TOKEN (jimmy-settings group)
  JIMMY_URL           optional, default https://jimmy.glensideauto.com

Deploys happen only between NIGHT_START and NIGHT_END Eastern unless --anytime (an emergency fix
Marc asks for). See docs/safe-deploys.md.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

API = "https://api.render.com/v1"
ET = ZoneInfo("America/New_York")
NIGHT_START, NIGHT_END = 21, 5  # 9 PM to 5 AM Eastern
WEB = "jimmy-web"
CRONS = ["jimmy-hourly", "jimmy-reports", "jimmy-nightly-backup"]
BACKUP = "jimmy-nightly-backup"
DONE = {"live", "build_failed", "update_failed", "canceled", "deactivated", "pre_deploy_failed"}


class Problem(Exception):
    pass


# ---- small HTTP helpers (patched in tests) ---------------------------------------------------
def http(method: str, url: str, body: dict | None = None, headers: dict | None = None,
         timeout: int = 30) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Accept": "application/json", **({"Content-Type": "application/json"} if data else {}), **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310  (fixed https hosts)
            raw = r.read()
            return r.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode("utf-8", "replace")[:500]
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return 0, str(e)


sleep = time.sleep
now = lambda: datetime.now(timezone.utc)  # noqa: E731


class Render:
    def __init__(self, key: str):
        self.h = {"Authorization": f"Bearer {key}"}

    def call(self, method: str, path: str, body: dict | None = None) -> object:
        code, out = http(method, API + path, body, self.h)
        if code not in (200, 201, 202):
            raise Problem(f"Render API {method} {path} answered {code}: {out}")
        return out

    def service(self, name: str) -> dict:
        for row in self.call("GET", f"/services?name={name}&limit=20") or []:
            s = row.get("service", row)
            if s.get("name") == name:
                return s
        raise Problem(f"no Render service named {name}")

    def service_id(self, name: str) -> str:
        return self.service(name)["id"]

    def deploys(self, sid: str) -> list[dict]:
        return [row.get("deploy", row) for row in self.call("GET", f"/services/{sid}/deploys?limit=20") or []]

    def live(self, sid: str) -> dict | None:
        return next((d for d in self.deploys(sid) if d.get("status") == "live"), None)

    def previous_good(self, sid: str, current_id: str) -> dict | None:
        """The newest deploy before the live one that went live (now deactivated)."""
        seen = False
        for d in self.deploys(sid):  # newest first
            if d.get("id") == current_id:
                seen = True
                continue
            if seen and d.get("status") == "deactivated":
                return d
        return None

    def wait(self, sid: str, did: str, minutes: int = 25) -> dict:
        end = time.monotonic() + minutes * 60
        while True:
            d = self.call("GET", f"/services/{sid}/deploys/{did}")
            d = d.get("deploy", d) if isinstance(d, dict) else {}
            if d.get("status") in DONE:
                return d
            if time.monotonic() > end:
                raise Problem(f"deploy {did} still '{d.get('status')}' after {minutes} minutes")
            sleep(15)

    def deploy(self, sid: str, sha: str | None) -> dict:
        d = self.call("POST", f"/services/{sid}/deploys", {"commitId": sha} if sha else {})
        return d.get("deploy", d) if isinstance(d, dict) else {}

    def rollback(self, sid: str, deploy_id: str) -> dict:
        d = self.call("POST", f"/services/{sid}/rollback", {"deployId": deploy_id})
        return d.get("deploy", d) if isinstance(d, dict) else {}


# ---- Jimmy's own checks -----------------------------------------------------------------------
def jimmy_url() -> str:
    return (os.environ.get("JIMMY_URL") or "https://jimmy.glensideauto.com").rstrip("/")


def deep_health() -> tuple[bool, object]:
    code, out = http("GET", jimmy_url() + "/health/deep",
                     headers={"x-admin-token": os.environ.get("JIMMY_ADMIN_TOKEN", "")})
    return code == 200 and isinstance(out, dict) and bool(out.get("ok")), out


def healthy(tries: int = 6) -> tuple[bool, str]:
    why = ""
    for i in range(tries):
        code, out = http("GET", jimmy_url() + "/health")
        if code == 200:
            ok, deep = deep_health()
            if ok:
                return True, "ok"
            why = f"/health/deep: {deep}"
        else:
            why = f"/health answered {code}: {out}"
        if i < tries - 1:
            sleep(20)
    return False, why[:600]


def report(ok: bool, text: str) -> None:
    """Tell Jimmy (History log; a text/email alert to Marc when not ok). Never fails the run."""
    print(("OK: " if ok else "PROBLEM: ") + text, flush=True)
    http("POST", jimmy_url() + "/admin/deploy-report", {"ok": ok, "text": text[:600]},
         {"x-admin-token": os.environ.get("JIMMY_ADMIN_TOKEN", "")})


def is_night(t: datetime | None = None) -> bool:
    h = (t or now()).astimezone(ET).hour
    return h >= NIGHT_START or h < NIGHT_END


def fresh_backup(r: Render, minutes: int = 20) -> None:
    """Run the backup job now and wait until Jimmy says a backup finished after we asked."""
    asked = now()
    try:
        r.call("POST", f"/cron-jobs/{r.service_id(BACKUP)}/runs")
    except Problem as e:
        # a key with only Services: Read + Deploys: Run may not be allowed to start a job run.
        # Then last night's backup counts, if it finished and read back fine in the last 24 hours.
        _ok, out = deep_health()
        b = (out or {}).get("last_backup") or {} if isinstance(out, dict) else {}
        if b.get("at") and b.get("verified") and (b.get("hours_ago") or 99) < 24:
            print(f"couldn't start a fresh backup ({e}); using the verified backup from {b['at']}", flush=True)
            return
        raise Problem(f"couldn't start a backup ({e}) and there's no verified backup from the last 24 hours, "
                      f"so nothing was updated") from e
    end = time.monotonic() + minutes * 60
    while time.monotonic() < end:
        sleep(30)
        _ok, out = deep_health()
        at = ((out or {}).get("last_backup") or {}).get("at") if isinstance(out, dict) else None
        if at and datetime.fromisoformat(at) > asked:
            print(f"backup finished {at}", flush=True)
            return
    raise Problem(f"the pre-update backup didn't finish within {minutes} minutes, so nothing was updated")


# ---- commands ---------------------------------------------------------------------------------
def deploy(r: Render, sha: str, anytime: bool = False, skip_backup: bool = False) -> int:
    if not anytime and not is_night():
        print(f"It's {now().astimezone(ET):%-I:%M %p} Eastern: updates go live only between {NIGHT_START - 12} PM "
              f"and {NIGHT_END} AM (Marc's rule). Nothing was changed. Tick 'emergency' to override.", flush=True)
        return 3
    web = r.service_id(WEB)
    cur = r.live(web)
    if cur and (cur.get("commit") or {}).get("id") == sha:
        print(f"{WEB} already runs {sha[:7]}: nothing new to put live", flush=True)
        return 0
    if not skip_backup:
        fresh_backup(r)
    d = r.wait(web, r.deploy(web, sha)["id"])
    if d.get("status") != "live":
        report(False, f"Tonight's update {sha[:7]} did not go live ({d.get('status')}). The version from before "
                      f"is still running, nothing changed for anyone.")
        return 1
    ok, why = healthy()
    if not ok:
        if not cur:
            report(False, f"Update {sha[:7]} is live but failed its check and there is no earlier version to "
                          f"roll back to: {why}")
            return 1
        back = r.wait(web, r.rollback(web, cur["id"])["id"])
        ok2, _ = healthy(tries=3)
        report(False, f"Update {sha[:7]} failed its check after going live ({why}). Rolled back to "
                      f"{(cur.get('commit') or {}).get('id', '?')[:7]}: {back.get('status')}, "
                      f"{'healthy' if ok2 else 'STILL NOT HEALTHY'}.")
        return 1
    failed = []
    for name in CRONS:  # only after the web service is up and healthy on the new version
        sid = r.service_id(name)
        cd = r.wait(sid, r.deploy(sid, None)["id"])
        if cd.get("status") != "live":
            failed.append(f"{name}: {cd.get('status')}")
    if failed:
        report(False, f"Update {sha[:7]} is live on the website, but these jobs kept their old version: "
                      + "; ".join(failed))
        return 1
    report(True, f"Update {sha[:7]} is live and healthy (website + {len(CRONS)} jobs).")
    return 0


def rollback(r: Render) -> int:
    results = []
    for name in [WEB] + CRONS:
        sid = r.service_id(name)
        cur = r.live(sid)
        prev = r.previous_good(sid, cur["id"]) if cur else None
        if not prev:
            results.append(f"{name}: no earlier version to go back to")
            continue
        try:
            d = r.wait(sid, r.rollback(sid, prev["id"])["id"])
            results.append(f"{name}: back on {(prev.get('commit') or {}).get('id', '?')[:7]} ({d.get('status')})")
        except Problem as e:
            results.append(f"{name}: rollback failed ({e})")
    ok, why = healthy(tries=3)
    report(ok, "Rolled back. " + "; ".join(results) + ("" if ok else f". Health check: {why}"))
    return 0 if ok else 1


def busy(r: Render, minutes: int = 45) -> None:
    """How busy the website and the database are, and what each is allowed (is a bigger size needed, is it on yet)."""
    since = datetime.fromtimestamp(time.time() - minutes * 60, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = {}
    try:
        s = r.service(WEB)
        found[WEB] = s["id"]
        print("website changed:", s.get("updatedAt"))
        for d in r.deploys(s["id"])[:4]:
            print("  update:", d.get("status"), d.get("trigger"), d.get("createdAt"), d.get("finishedAt"))
    except Problem as e:
        print("updates:", str(e)[:200])
    try:
        for row in r.call("GET", "/postgres?limit=20") or []:
            pg = row.get("postgres", row)
            found[pg.get("name", "database")] = pg["id"]
            print(f"{pg.get('name')}: size {pg.get('plan')}")
    except Problem as e:
        print("database:", str(e)[:200])
    for name, rid in found.items():
        for what in ("cpu-limit", "cpu", "memory-limit", "memory"):
            try:
                for m in (r.call("GET", f"/metrics/{what}?resource={rid}&startTime={since}&resolutionSeconds=300") or [])[:3]:
                    vals = [round(v["value"], 3) if v["value"] < 1000 else f"{v['value'] / 1e6:.0f}MB" for v in m.get("values", [])]
                    print(f"{name} {what} (every 5 min, oldest first):", *vals[-10:])
            except (Problem, KeyError, TypeError) as e:
                print(f"{name} {what}:", str(e)[:200])


def status(r: Render) -> int:
    for name in [WEB] + CRONS:
        s = r.service(name)
        d = r.live(s["id"]) or {}
        size = (s.get("serviceDetails") or {}).get("plan", "?")  # should match "plan:" in render.yaml
        print(f"{name}: {(d.get('commit') or {}).get('id', '?')[:7]} live since {d.get('finishedAt', '?')}, size {size}")
    print("health:", healthy(tries=1))
    out = deep_health()[1]
    print("last backup:", out.get("last_backup") if isinstance(out, dict) else out)
    busy(r)
    return 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["deploy", "rollback", "status"])
    p.add_argument("--sha", default="")
    p.add_argument("--anytime", action="store_true", help="emergency: allow a daytime update")
    p.add_argument("--skip-backup", action="store_true")
    a = p.parse_args(argv)
    key = os.environ.get("RENDER_API_KEY", "")
    if not key or not os.environ.get("JIMMY_ADMIN_TOKEN"):
        print("RENDER_API_KEY and JIMMY_ADMIN_TOKEN must be set as GitHub Actions secrets (docs/safe-deploys.md)")
        return 2
    r = Render(key)
    try:
        if a.cmd == "deploy":
            if not a.sha:
                raise Problem("--sha is required")
            return deploy(r, a.sha, anytime=a.anytime, skip_backup=a.skip_backup)
        if a.cmd == "rollback":
            return rollback(r)
        return status(r)
    except Problem as e:
        report(False, f"{a.cmd}: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
