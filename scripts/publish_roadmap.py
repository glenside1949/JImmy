"""Send docs/roadmap.md to the running Jimmy (.github/workflows/roadmap.yml), so Settings > Roadmap changes without a release.

Environment: JIMMY_ADMIN_TOKEN, and optionally JIMMY_URL and GITHUB_SHA. Only the standard library."""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "roadmap.md"
TRIES, WAIT = 4, 20


def send() -> tuple[int, str]:
    """(HTTP status, answer); 0 = no answer."""
    url = (os.environ.get("JIMMY_URL") or "https://jimmy.glensideauto.com").rstrip("/") + "/admin/roadmap"
    body = json.dumps({"text": DOC.read_text(encoding="utf-8"), "sha": os.environ.get("GITHUB_SHA", "")}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "content-type": "application/json", "user-agent": "jimmy-roadmap", "x-admin-token": os.environ.get("JIMMY_ADMIN_TOKEN", "")})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode()[:500]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:500]
    except OSError as e:
        return 0, str(e)[:500]


def main() -> int:
    code, answer = 0, ""
    for i in range(TRIES):
        code, answer = send()
        if 0 < code < 500:
            break
        if i < TRIES - 1:
            time.sleep(WAIT)
    if code == 404:  # the release that adds /admin/roadmap isn't live yet; the nightly send catches up
        print("::warning::The live Jimmy can't take the roadmap yet. It's sent again after tonight's update.")
        return 0
    print(f"{code}: {answer}")
    return 0 if code == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
