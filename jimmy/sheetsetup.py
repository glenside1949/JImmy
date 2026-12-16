"""Connecting the Jimmy Lists Google Sheet from Owner settings (Marc, Dec 15:
"isn't there a way to just code in the sheet URL?").

The sheet stays private. Jimmy reads it with a Google service account (a robot
Google user whose key is GOOGLE_SERVICE_ACCOUNT_JSON in Render). The owner:
  1. shares the sheet with the robot's email (shown on the card) as Editor,
  2. pastes the sheet's link from the browser into Owner settings,
  3. presses Test connection, which says in plain words what's wrong, if anything.

A pasted link is saved in Jimmy's database and wins over JIMMY_SHEET_ID in
Render (which also takes the whole link now). It applies at once, no restart.
The key itself stays in Render only: it is a password, so it is never shown,
saved in the database or put in the nightly backup.
"""
from __future__ import annotations

import json
import re
from html import escape
from typing import TYPE_CHECKING, Any

import httpx

from .config import sheet_id_from

if TYPE_CHECKING:
    from .engine import Jimmy

KEY = "setting:sheet_id"      # the id from the link pasted in Owner settings ("" = use Render's)
LINK = "setting:sheet_link"   # what was pasted, to show it back
LAST = "setting:sheet_check"  # last Test connection result
SHEETS_API = "https://console.cloud.google.com/apis/library/sheets.googleapis.com"
# Tabs Jimmy can't work without (parse() in sheets.py stops on these); the rest only warn.
MUST = ("Vendors", "Team", "Price Book", "Settings")


def load(cfg: Any, db: Any) -> None:
    """A link pasted in Owner settings wins over JIMMY_SHEET_ID."""
    if not hasattr(cfg, "sheet_id_env"):
        cfg.sheet_id_env = cfg.sheet_id
    saved = db.get(KEY) or ""
    cfg.sheet_id = saved or cfg.sheet_id_env


def key_info(cfg: Any) -> tuple[str, str]:
    """(the robot's email, what's wrong with the key or "")."""
    raw = (cfg.google_service_account_json or "").strip()
    if not raw:
        return "", ("Jimmy doesn't have its Google key yet: GOOGLE_SERVICE_ACCOUNT_JSON is blank in Render. "
                    "See \"How to make Jimmy's Google key\" below.")
    try:
        info = json.loads(raw)
    except ValueError:
        return "", ("GOOGLE_SERVICE_ACCOUNT_JSON in Render isn't the whole key file. Open the .json file Google "
                    "downloaded, copy everything from the first { to the last }, and paste it in as the value.")
    if not isinstance(info, dict):
        return "", "GOOGLE_SERVICE_ACCOUNT_JSON in Render isn't a Google key file."
    if info.get("type") != "service_account":
        return "", ("GOOGLE_SERVICE_ACCOUNT_JSON in Render is a different kind of Google file (an OAuth client, not a "
                    "service account key). Make the key from IAM & Admin > Service accounts > Keys > Add key > JSON.")
    email = str(info.get("client_email") or "")
    if not info.get("private_key") or not email:
        return email, "The key in GOOGLE_SERVICE_ACCOUNT_JSON is missing parts. Download a new JSON key and paste all of it."
    return email, ""


def save(j: "Jimmy", text: str, by: str) -> str:
    """Owner pasted a link (or blank to go back to Render's). Saves it, reconnects, tests."""
    t = (text or "").strip()
    sid = sheet_id_from(t)
    if t and not re.fullmatch(r"[A-Za-z0-9_-]{20,}", sid):
        return ("That doesn't look like a Google Sheet link. Open the sheet in your browser and copy the whole "
                "address (it starts with https://docs.google.com/spreadsheets/d/).")
    j.db.put(KEY, sid)
    j.db.put(LINK, t)
    load(j.cfg, j.db)
    j.db.log("dash_sheet_link", person=by, actor=by, sheet_id=sid)
    problem = connect(j)
    lines = check(j)
    ok = not any(lvl == "bad" for lvl, _ in lines)
    if not sid:
        return "Saved. Jimmy uses the sheet from Render (JIMMY_SHEET_ID)" + (" again." if j.cfg.sheet_id else ", which is blank.")
    if problem and ok:
        return f"Saved, but Jimmy couldn't switch to it: {problem}"
    return "Saved. The sheet is connected." if ok else "Saved. The test below says what still needs fixing."


def connect(j: "Jimmy", sheet: Any = None) -> str:
    """Point the running Jimmy at cfg.sheet_id (no restart). Returns a problem or ""."""
    from .readonly import ReadOnlyStore
    from .sheets import GoogleSheet, SheetBackedStore
    ro = j.k
    if not isinstance(ro, ReadOnlyStore) or getattr(j, "kintone_raw", None) is None and sheet is None:
        return ""  # practice mode (JIMMY_FAKE=1) or a test: nothing to rewire
    base = ro.cars_only or (ro.inner.cars if isinstance(ro.inner, SheetBackedStore) else ro.inner)
    if not j.cfg.sheet_id:
        ro.inner, ro.cars_only = base, None
        return ""
    if isinstance(ro.inner, SheetBackedStore) and sheet is None:
        return ""  # GoogleSheet reads cfg.sheet_id on every call
    try:
        ro.inner, ro.cars_only = SheetBackedStore(j.cfg, j.db, base, sheet or GoogleSheet(j.cfg)), base
    except Exception as e:  # noqa: BLE001  (usually the key isn't in Render yet)
        return key_info(j.cfg)[1] or f"{e.__class__.__name__}: {e}"[:200]
    return ""


def _google_says(e: Exception, email: str) -> str:
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        try:
            msg = str(e.response.json().get("error", {}).get("message", ""))
        except ValueError:
            msg = e.response.text[:300]
        if code == 404:
            return ("Google says there's no sheet at that link. Open the sheet, copy the whole address from the "
                    "browser's address bar and paste it again.")
        if code == 403 and re.search(r"has not been used|is disabled|SERVICE_DISABLED", msg + e.response.text):
            m = re.search(r"https://console\.developers\.google\.com/\S+", msg)
            return ("The Google Sheets API is turned off in the Google Cloud project that owns Jimmy's key. "
                    f"Turn it on here (press Enable), wait a minute, then test again: {m.group(0) if m else SHEETS_API}")
        if code == 403:
            return (f"The sheet isn't shared with Jimmy. In the sheet press Share, add {email or 'the email above'} "
                    "as Editor, untick Notify people, press Share, then test again.")
        if code == 400 and "not supported for this document" in msg:
            return ("That link is an Excel file (.xlsx) sitting in Google Drive, not a Google Sheet. Open it, choose "
                    "File > Save as Google Sheets, and paste the new sheet's link.")
        return f"Google answered {code}: {msg[:200]}"
    name = e.__class__.__name__
    if "RefreshError" in name:
        return (f"Google turned down Jimmy's key ({str(e)[:120]}). It may have been deleted or disabled. Make a new "
                "JSON key and paste it into GOOGLE_SERVICE_ACCOUNT_JSON in Render.")
    if isinstance(e, httpx.TransportError):
        return f"Jimmy couldn't reach Google just now ({name}). Try again in a minute."
    return f"{name}: {str(e)[:200]}"


def check(j: "Jimmy", sheet: Any = None) -> list[tuple[str, str]]:
    """Test connection: [(ok|warn|bad, plain words)], also saved for the card. Reads only:
    the Editor check is an update with nothing in it."""
    from .sheets import TABS, GoogleSheet, parse, tab_key
    cfg = j.cfg
    out: list[tuple[str, str]] = []
    title = ""

    def done() -> list[tuple[str, str]]:
        j.db.put(LAST, json.dumps({"at": j.now().isoformat(), "lines": out, "title": title, "sheet": cfg.sheet_id}))
        j.db.log("sheet_check", lines=out)
        return out

    email, key_problem = key_info(cfg)
    if not cfg.sheet_id:
        out.append(("bad", "No sheet link yet. Paste the sheet's link above and press Save and test."))
    elif "rtpof=true" in (j.db.get(LINK) or ""):
        out.append(("warn", "That link looks like an Excel file opened in Google Sheets. If the test fails, use "
                            "File > Save as Google Sheets and paste the new link."))
    if key_problem:
        out.append(("bad", key_problem))
    if any(lvl == "bad" for lvl, _ in out):
        return done()
    try:
        s = sheet or GoogleSheet(cfg)
        r = s.http.get(f"/{cfg.sheet_id}", params={"fields": "properties.title,sheets.properties.title"},
                       headers=s._h())
        r.raise_for_status()
        meta = r.json()
    except Exception as e:  # noqa: BLE001
        out.append(("bad", _google_says(e, email)))
        return done()
    title = str(meta.get("properties", {}).get("title", ""))
    names = [x["properties"]["title"] for x in meta.get("sheets", [])]
    out.append(("ok", f"Jimmy can open the sheet \"{title}\"."))
    have = {tab_key(n): n for n in names}
    missing = [t for t in TABS if tab_key(t) not in have]
    odd = [f"'{have[tab_key(t)]}' (read as {t})" for t in TABS if tab_key(t) in have and have[tab_key(t)] != t]
    for t in missing:
        out.append(("bad" if t in MUST else "warn",
                    f"No tab named {t}." + (" Jimmy needs it." if t in MUST else " Jimmy works without it, but add it soon.")))
    if not missing:
        out.append(("ok", "All the tabs are there: " + ", ".join(TABS) + "."))
    if odd:
        out.append(("ok", "Spelled a little differently, which is fine: " + "; ".join(odd) + "."))
    extra = [n for n in names if tab_key(n) not in {tab_key(t) for t in TABS + ["Vendor Stats"]}]
    if extra:
        out.append(("ok", "Other tabs Jimmy ignores: " + ", ".join(extra[:8]) + "."))
    try:
        raw = s.fetch()
        from . import speed
        speed.clear_all()  # the sheet was just edited, most likely: pages read it fresh again
        _, fatal, probs = parse(raw)
        for p in fatal:
            if not any(t in p and "tab is missing or empty" in p and t in missing for t in TABS):
                out.append(("bad", p))
        probs = [p for p in probs if not any(f"{t} tab is missing" in p for t in missing)]
        if probs:
            out.append(("warn", f"{len(probs)} row{'s' if len(probs) != 1 else ''} to fix (Jimmy skips "
                                f"{'them' if len(probs) != 1 else 'it'}): " + "; ".join(probs[:6])
                        + (f"; ...and {len(probs) - 6} more" if len(probs) > 6 else "")))
        elif not fatal:
            n = {t: max(0, len(raw.get(t, [])) - 1) for t in ("Vendors", "Team", "Locations")}
            out.append(("ok", f"Read {n['Vendors']} vendors, {n['Team']} team members and {n['Locations']} locations "
                              "with no problems."))
    except Exception as e:  # noqa: BLE001
        out.append(("bad", "Jimmy opened the sheet but couldn't read the tabs: " + _google_says(e, email)))
    try:
        r = s.http.post(f"/{cfg.sheet_id}:batchUpdate", headers=s._h(), json={"requests": []})
        if r.status_code == 403:
            out.append(("bad", f"Jimmy can read the sheet but not edit it. In Share, change {email or 'its email'} "
                               "from Viewer to Editor (Jimmy writes the Vendor Stats tab and fixes contact info)."))
        elif r.is_success:
            out.append(("ok", "Jimmy can edit the sheet (needed for Vendor Stats)."))
        else:
            out.append(("warn", f"Couldn't confirm Jimmy can edit (Google answered {r.status_code}). Make sure "
                                f"{email or 'its email'} is an Editor, not a Viewer."))
    except Exception:  # noqa: BLE001
        out.append(("warn", f"Couldn't confirm Jimmy can edit. Make sure {email or 'its email'} is an Editor."))
    return done()


KEY_STEPS = """<details style='margin-top:10px'><summary><b>How to make Jimmy's Google key</b> (one time, about 10 minutes)</summary>
<ol style='line-height:1.6'>
<li>Go to <a href='https://console.cloud.google.com/projectcreate' target=_blank>console.cloud.google.com/projectcreate</a>
 signed in as a Glenside Google account. Name the project <b>Jimmy</b> and press Create.</li>
<li>Turn on the Sheets API: <a href='https://console.cloud.google.com/apis/library/sheets.googleapis.com' target=_blank>Google Sheets API</a>
 (check the Jimmy project is picked at the top), press <b>Enable</b>.</li>
<li>Go to <a href='https://console.cloud.google.com/iam-admin/serviceaccounts' target=_blank>IAM &amp; Admin &gt; Service accounts</a>,
 press <b>Create service account</b>, name it <b>jimmy</b>, press Create and continue, then Done (skip the roles).</li>
<li>Click the new account, open the <b>Keys</b> tab, <b>Add key &gt; Create new key &gt; JSON &gt; Create</b>.
 A .json file downloads. It is a password: don't email it.</li>
<li>In <a href='https://dashboard.render.com' target=_blank>Render</a>: the Jimmy service &gt; Environment &gt; Add environment
 variable. Key <code>GOOGLE_SERVICE_ACCOUNT_JSON</code>, value: open the .json file in Notepad or TextEdit, copy all of it,
 paste. Save, rebuild and deploy.</li>
<li>When Jimmy is back up, this card shows Jimmy's email. Share the sheet with it as Editor, then press Test connection.</li>
</ol>
<p class=muted style='font-size:13px'>If Google says "Service account key creation is disabled", your Google Workspace blocks keys:
 an admin turns off the policy "Disable service account key creation" under IAM &amp; Admin &gt; Organization policies.</p></details>"""


def settings_card(j: "Jimmy") -> str:
    """Owner settings > Jimmy Lists sheet."""
    cfg = j.cfg
    email, key_problem = key_info(cfg)
    try:
        last = json.loads(j.db.get(LAST) or "{}")
    except ValueError:
        last = {}
    if last.get("sheet") != cfg.sheet_id:
        last = {}
    lines = [tuple(x) for x in last.get("lines", [])]
    bad = any(lvl == "bad" for lvl, _ in lines)
    if not cfg.sheet_id:
        status = "<span class='tag late'>Not connected</span>"
    elif not lines:
        status = "<span class=tag>Not tested yet</span>"
    elif bad:
        status = "<span class='tag late'>Needs a fix</span>"
    else:
        status = f"<span class=tag>Connected</span> {escape(last.get('title', ''))}"
    practice = getattr(j, "kintone_raw", None) is None
    pasted = j.db.get(LINK) or ""
    link = pasted or (f"https://docs.google.com/spreadsheets/d/{cfg.sheet_id}/edit" if cfg.sheet_id else "")
    from_render = bool(cfg.sheet_id) and not (j.db.get(KEY) or "")
    if email:
        share = (f"<p><b>1. Share the sheet with Jimmy.</b> In the sheet press <b>Share</b>, paste this email, pick "
                 f"<b>Editor</b>, untick Notify people, press Share:</p><p><code id=sheetbot style='font-size:15px'>"
                 f"{escape(email)}</code> <button type=button class=sec onclick=\"navigator.clipboard.writeText("
                 f"document.getElementById('sheetbot').textContent);this.textContent='Copied'\">Copy</button></p>")
    else:
        share = f"<p><b>1. Share the sheet with Jimmy.</b> <span class='tag late'>Not yet</span> {escape(key_problem)}</p>"
    res = ""
    if lines:
        icon = {"ok": "&#10003;", "warn": "!", "bad": "&#10007;"}
        color = {"ok": "#1b7f3b", "warn": "#9a6a00", "bad": "#b3261e"}
        from datetime import datetime as _dt
        from .util import fmt_time
        try:
            when = fmt_time(cfg, _dt.fromisoformat(last["at"]), "%a %-m/%-d %-I:%M %p")
        except (KeyError, ValueError):
            when = ""
        res = (f"<p class=muted style='margin-bottom:4px'>Last test {escape(when)}:</p><ul style='list-style:none;padding-left:0'>"
               + "".join(f"<li style='margin:4px 0'><b style='color:{color[l]};display:inline-block;width:18px'>{icon[l]}</b>"
                         f"{escape(t)}</li>" for l, t in lines) + "</ul>")
    return (f"<div class=card id=sheet><h3 style='margin-top:0'>Jimmy Lists sheet: {status}</h3>"
            "<p class=muted>Vendors, team, price book, locations, step templates, settings and goals come from this "
            "Google Sheet. It stays private: only people you share it with, and Jimmy, can open it.</p>"
            + ("<p class=muted><b>Practice mode</b> (JIMMY_FAKE=1): Jimmy uses sample lists, so the sheet is only "
               "tested here.</p>" if practice else "")
            + share
            + "<form method=post action='/dashboard/owner'><input type=hidden name=action value=sheet_save>"
              "<p><b>2. Paste the sheet's link</b> (copy it from the browser's address bar while the sheet is open):</p>"
              f"<p><input name=link value='{escape(link)}' placeholder='https://docs.google.com/spreadsheets/d/...' "
              "style='width:100%;max-width:640px'></p>"
            + ("<p class=muted style='font-size:13px'>This one comes from JIMMY_SHEET_ID in Render. A link saved here "
               "wins.</p>" if from_render else "")
            + "<p><button>Save and test</button></p></form>"
              "<form method=post action='/dashboard/owner'><input type=hidden name=action value=sheet_test>"
              "<p><b>3. Test it.</b> Jimmy checks the link, the sharing, the tab names and every row, and changes nothing. "
              "<button class=sec>Test connection</button></p></form>"
            + res + (KEY_STEPS.replace("<details", "<details open", 1) if key_problem else KEY_STEPS)
            + "</div>")
