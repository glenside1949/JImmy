"""The Ask Jimmy pages on the dashboard (/dashboard/ask...). The logic is in askjimmy.py."""
from __future__ import annotations

from datetime import datetime
from html import escape
from typing import TYPE_CHECKING, Any, Callable

from fastapi import Request
from fastapi.responses import Response

from . import askjimmy as A
from .util import SPEECH_JS, fmt_time, local

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .dashboard import User
    from .engine import Jimmy

CSS = """<style>
.ask textarea{width:100%;box-sizing:border-box;font-size:17px;font-family:inherit;padding:12px;border:1px solid #ccd;
border-radius:10px;min-height:92px;resize:vertical}.ask .row{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:10px}
.ask .hint{font-size:13px;color:#666}.tpls{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:10px}
.tpl{background:#fff;border-radius:12px;padding:12px 14px;box-shadow:0 1px 2px rgba(0,0,0,.06);display:flex;flex-direction:column}
.tpl b{font-size:16px}.tpl p{font-size:13px;color:#555;margin:6px 0 10px;flex:1}.tpl form{display:inline}
.tpl .btns{display:flex;gap:6px}.tpl button,.tpl a.sb{font-size:13px;padding:7px 12px}
a.sb{display:inline-block;background:#fff;color:#14365d;border:1px solid #14365d;border-radius:8px;text-decoration:none;font-weight:600}
.answer{background:#fff;border-radius:12px;padding:6px 18px 14px;box-shadow:0 1px 2px rgba(0,0,0,.06);font-size:15px;line-height:1.45}
.answer h3,.answer h4,.answer h5{color:#14365d;margin:16px 0 6px}.answer table{font-size:14px}.answer p:first-child{font-size:17px;font-weight:600}
.q{background:#eef1f5;border-radius:10px;padding:10px 12px;font-size:15px}.meta{font-size:12px;color:#777;margin:6px 0}
.spend{height:10px;background:#eef1f5;border-radius:5px;overflow:hidden;margin:6px 0}.spend i{display:block;height:100%;background:#14365d}
.spend i.hi{background:#c62828}.f2{display:grid;grid-template-columns:1fr 1fr;gap:10px}@media(max-width:700px){.f2{grid-template-columns:1fr}}
.f2 label,.fl{display:block;font-size:13px;color:#555;font-weight:600}.f2 select,.f2 input[type=text],.f2 input[type=number]{width:100%;
font-size:15px;padding:8px;border:1px solid #ccd;border-radius:8px;box-sizing:border-box;margin-top:3px;background:#fff}
label.cb{display:inline-block;margin:4px 14px 4px 0;font-size:14px;font-weight:400;color:#222}
.tag.on{background:#e8f5e9;color:#1b5e20}.tag.off{background:#eee;color:#777}
#working{display:none;margin-left:6px;color:#14365d;font-weight:600}.busy #working{display:inline}
</style>"""

BUSY_JS = """<script>document.querySelectorAll('form.askf').forEach(function(f){f.addEventListener('submit',function(){
f.classList.add('busy');var b=f.querySelector('button[type=submit]');if(b){b.disabled=true;b.textContent='Working…'}})})</script>"""


def _t(j: "Jimmy", ts: datetime | None, fmt: str = "%a %-m/%-d %-I:%M %p") -> str:
    return fmt_time(j.cfg, ts, fmt) or "-"


def _status(r: dict) -> str:
    s = r.get("status") or ""
    return {"done": "", "running": "<span class=tag>working</span>", "capped": "<span class='tag late'>spend cap</span>",
            "refused": "<span class='tag late'>not answered</span>", "error": "<span class='tag late'>error</span>"}.get(s, s)


def check_card(j: "Jimmy", here: str) -> str:
    c = A.texting_check(j, here)

    def ok(b: bool, good: str, bad: str) -> str:
        return f"<span class='tag on'>✓ {escape(good)}</span>" if b else f"<span class='tag late'>✗ {escape(bad)}</span>"
    rows = [
        ("Twilio account", ok(c["account_sid"] and c["auth_token"], "TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN set",
                              "missing in Render: " + " and ".join(n for n, have in (("TWILIO_ACCOUNT_SID", c["account_sid"]),
                                                                                      ("TWILIO_AUTH_TOKEN", c["auth_token"])) if not have)
                              + " (Twilio Console → Account → API keys & tokens). Without it Jimmy can't text back.")),
        ("Sends from", ok(bool(c["sender"]), c["sender"], "add TWILIO_MESSAGING_SERVICE_SID (or TWILIO_FROM_NUMBER) in Render")),
        ("Phones Jimmy knows as owners", escape(", ".join(f"{n}: {p}" for n, p in c["owners"])) or
         "<span class='tag late'>✗ none: add an owner's mobile on Settings &gt; People (or JIMMY_OWNER_PHONES in Render)</span>"),
        ("Twilio webhook", "In Twilio, (717) 899-9707 → Messaging → “A message comes in”: Webhook, HTTP POST, one of:<br>"
         + "<br>".join(f"<code>{escape(w)}</code>" for w in c["webhooks"])
         + "<br><small>Test: open <a href='/twilio/sms'>/twilio/sms</a> on this site; it should say the webhook is up."
           " If the number is in a Messaging Service, also check Messaging → Services → (the service) → Integration → "
           "Incoming Messages: set it to “Send a webhook” with the address above (otherwise the service's setting wins)."
         + (f" Last test {escape(_t(j, c['webhook_hits'][-1]))}." if c["webhook_hits"] else "") + "</small>"),
    ]
    if c["bad_signature"]:
        rows.append(("Last rejected text", "<span class='tag late'>Twilio's signature didn't match "
                     + escape(_t(j, c["bad_signature"]["ts"])) + "</span> Use the first webhook address above."))
    trs = "".join(f"<tr><td><b>{a}</b></td><td>{b}</td></tr>" for a, b in rows)
    tx = "".join(f"<tr><td><small>{_t(j, t['ts'])}</small></td><td>{escape(t['from'])}</td><td>{escape(t['body'])}</td>"
                 f"<td><small>{escape(' → '.join(t['then']))}</small></td></tr>" for t in c["texts"])
    return (f"<div class=card><h3 style='margin-top:0'>Ask Jimmy by text: check <small class=muted>(owners only)</small></h3>"
            f"<div class=tw><table>{trs}</table></div><p class=fl style='margin-top:10px'>Texts Jimmy received (last 2 days)</p>"
            + (f"<div class=tw><table><tr><th>When</th><th>From</th><th>Text</th><th>What happened</th></tr>{tx}</table></div>"
               if tx else "<p class=muted>None. If you texted Jimmy, Twilio isn't reaching him: check the webhook and the Messaging "
                          "Service above, then Twilio Console → Monitor → Logs → Messaging: open your text and look "
                          "for an error code (11200 = Twilio couldn't reach the address; 30xxx = carrier).</p>") + "</div>")


def main_page(j: "Jimmy", u: "User", flash: str = "", q: str = "", everyone: bool = False, here: str = "") -> str:
    from .dashboard import page
    f = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    box = (f"<div class='card ask'><form class=askf method=post action='/dashboard/ask'>"
           f"<textarea name=prompt required placeholder='Ask Jimmy anything: which cars could miss Friday? How long is Keystone "
           f"taking this month? What did we spend on recon per car in November?'>{escape(q)}</textarea>"
           f"<div class=row><button type=submit>Ask Jimmy</button><span id=working>Jimmy is pulling the numbers. This can "
           f"take up to a minute.</span></div></form>"
           f"<p class=hint>Type or tap the mic and say it. Jimmy only reads: he can't change anything or text anyone. "
           f"You can also text or email Jimmy a question that starts with <b>Ask</b>, or say <b>“send me aging cars every "
           f"Monday 8am”</b> to get a report.</p></div>")
    tpls = "".join(
        f"<div class=tpl><b>{escape(t['title'])}</b><p>{escape(t['prompt'][:150])}…</p><div class=btns>"
        f"<form class=askf method=post action='/dashboard/ask'><input type=hidden name=prompt value='{escape(t['prompt'])}'>"
        f"<button type=submit class=sec>Ask now</button></form>"
        f"<a class=sb href='/dashboard/ask/new?t={t['key']}'>Schedule it</a></div>"
        f"<p class=meta style='flex:0'>Suggested: {escape(A.when_text(t))}</p></div>" for t in A.TEMPLATES)
    mine = A.reports(j, None if (u.owner and everyone) else u.name, kind="")
    if not (u.owner and everyone):
        mine += [r for r in A.reports(j, kind="") if u.name in r["recipients"] and r["person"] != u.name]
    rrows = "".join(
        f"<tr><td><a href='/dashboard/ask/report/{r['id']}'><b>{escape(r['title'])}</b></a>"
        + (f"<br><small>by {escape(r['person'])}</small>" if r["person"] != u.name else "")
        + f"</td><td>{escape(A.when_text(r))}</td><td>{' + '.join(x for x, on in (('Email', r['email']), ('Text link', r['text'])) if on)}"
          f"<br><small>to {escape(', '.join(r['recipients']))}</small></td>"
          f"<td><small>{_t(j, r['next_run']) if r['active'] else '-'}</small></td>"
          f"<td><span class='tag {'on' if r['active'] else 'off'}'>{'On' if r['active'] else 'Stopped'}</span></td></tr>"
        for r in mine)
    reps = (f"<h3>Scheduled reports</h3><div class=tw><table><tr><th>Report</th><th>When (Eastern)</th><th>Sent by</th>"
            f"<th>Next run</th><th></th></tr>{rrows}</table></div>") if rrows else (
        "<h3>Scheduled reports</h3><p class=muted>None yet. Ask a question, then tap <b>Save as a scheduled report</b>, "
        "or tap <b>Schedule it</b> on a starter report.</p>")
    rs = A.runs(j, None if (u.owner and everyone) else u.name, limit=25)
    titles = {r["id"]: r["title"] for r in A.reports(j)}

    def qtext(r: dict) -> str:
        if r.get("report_id") in titles:
            return f"Report: {titles[r['report_id']]}"
        p = r["prompt"] or ""
        return p if len(p) <= 140 else p[:137] + "…"
    hrows = "".join(
        f"<tr><td style='white-space:nowrap'><small>{_t(j, r['ts'])}</small></td>"
        + (f"<td>{escape(r['person'])}</td>" if u.owner and everyone else "")
        + f"<td><a href='/dashboard/ask/run/{r['id']}'>{escape(qtext(r))}</a> {_status(r)}"
          f"{' <span class=tag>scheduled</span>' if r['channel'] == 'schedule' else ''}"
          f"{' <span class=tag>by ' + escape(r['channel']) + '</span>' if r['channel'] in ('sms', 'email') else ''}</td>"
          f"<td class=num><small>${(r['cost'] or 0):.2f}</small></td></tr>" for r in rs)
    who_col = "<th>Who</th>" if u.owner and everyone else ""
    toggle = (f" <a style='font-size:13px;font-weight:600' href='/dashboard/ask?all={0 if everyone else 1}'>"
              f"{'Just mine' if everyone else 'Everyone'}</a>") if u.owner else ""
    hist = (f"<h3>Recent questions{toggle}</h3><div class=tw><table><tr><th>When</th>{who_col}<th>Question</th>"
            f"<th class=num>Cost</th></tr>{hrows}</table></div>") if hrows else ""
    own = ""
    if u.owner:
        sp, c = A.spent(j), A.cap(j)
        pct = min(100, round(100 * sp / c)) if c else 100
        snap = j.k.snapshot()
        who = ", ".join(p.name for p in snap.team if A.has_permission(j, p)) or "only owners"
        own = (f"<div class=card><h3 style='margin-top:0'>AI spend <small class=muted>(owners only)</small></h3>"
               f"<b>${sp:,.2f}</b> of <b>${c:,.0f}</b> this month"
               f"<div class=spend><i class='{'hi' if pct >= 80 else ''}' style='width:{pct}%'></i></div>"
               f"<p style='font-size:14px'><b>Prompt Permission:</b> {escape(who)}.</p>"
               f"<p class=muted style='font-size:13px;margin-bottom:0'>Change the monthly cap and who can ask in "
               f"<a href='/dashboard/settings/reports#ask'>Settings &gt; Auction sheet &amp; Ask Jimmy</a>; the texting "
               f"check is in <a href='/dashboard/settings/texting#texting'>Settings &gt; Texting &amp; consent</a>.</p></div>")
    body = f"{CSS}{f}{box}<h3>Starter reports</h3><div class=tpls>{tpls}</div>{reps}{hist}{own}{SPEECH_JS}{BUSY_JS}"
    return page("Ask Jimmy", "Questions and reports from Jimmy's records · read-only", body)


def settings_card(j: "Jimmy", here: str = "", check: bool = True) -> str:
    """Ask Jimmy's settings and the texting check, shown on Owner settings (Marc, Dec 13: every setting under Settings)."""
    sp, c = A.spent(j), A.cap(j)
    pct = min(100, round(100 * sp / c)) if c else 100
    snap = j.k.snapshot()
    who = ", ".join(p.name for p in snap.team if A.has_permission(j, p)) or "only owners"
    return (f"<div class=card id=ask><h3 style='margin-top:0'>Ask Jimmy</h3>"
            f"<b>${sp:,.2f}</b> of <b>${c:,.0f}</b> this month"
            f"<div class=spend style='height:8px;background:#eee;border-radius:4px;margin:6px 0'><i style='display:block;"
            f"height:8px;border-radius:4px;background:{'#c62828' if pct >= 80 else '#2e7d32'};width:{pct}%'></i></div>"
            f"<form method=post action='/dashboard/ask/settings' style='display:flex;gap:8px;align-items:center'>"
            f"<input type=hidden name=back value=owner>"
            f"<label class=muted style='font-size:13px'>Monthly cap $ <input type=text name=cap inputmode=decimal value='{c:g}' "
            f"style='width:90px;font-size:15px;padding:6px;border:1px solid #ccd;border-radius:8px'></label>"
            f"<button class=sec>Save cap</button></form>"
            f"<p class=muted style='font-size:13px'>At the cap Ask Jimmy pauses (questions and scheduled reports) until "
            f"the 1st or until you raise it. You get a text at 80%.</p>"
            f"<p style='font-size:14px'><b>Prompt Permission:</b> {escape(who)}. Change it on the "
            f"<a href='/dashboard/people'>People page</a> or the Team tab's Prompt Permission column.</p></div>"
            + (check_card(j, here) if check else ""))


def report_form(j: "Jimmy", u: "User", rep: dict, action: str, button: str) -> str:
    snap = j.k.snapshot()
    cad = "".join(f"<option value={k}{' selected' if k == rep.get('cadence') else ''}>{v}</option>" for k, v in A.CADENCES)
    days = "".join(f"<option value={i}{' selected' if i == int(rep.get('weekday') or 0) else ''}>{d}</option>"
                   for i, d in enumerate(A.DAYS))
    at = A._at(rep.get("at")).strftime("%H:%M")
    times = []
    for m in range(5 * 60, 21 * 60 + 1, 15):
        v = f"{m // 60:02d}:{m % 60:02d}"
        lbl = datetime(2026, 1, 5, m // 60, m % 60).strftime("%-I:%M %p")
        times.append(f"<option value='{v}'{' selected' if v == at else ''}>{lbl}</option>")
    others = [p for p in snap.team if p.name != u.name and A.has_permission(j, p) and p.contact_status != "Inactive"]
    rec = rep.get("recipients") or []
    who = "".join(f"<label class=cb><input type=checkbox name=recipients value='{escape(p.name)}'"
                  f"{' checked' if p.name in rec else ''}> {escape(p.name)}</label>" for p in others)
    return (f"<form method=post action='{action}' class=card>"
            f"<label class=fl>Title</label><input type=text name=title value='{escape(rep.get('title') or '')}' "
            f"placeholder='Aging cars' required>"
            f"<label class=fl style='margin-top:10px'>What the report covers</label>"
            f"<div class=ask><textarea name=prompt required>{escape(rep.get('prompt') or '')}</textarea></div>"
            f"<div class=f2 style='margin-top:10px'><label>How often<select name=cadence>{cad}</select></label>"
            f"<label>Time (Eastern)<select name=at>{''.join(times)}</select></label>"
            f"<label>Day (weekly)<select name=weekday>{days}</select></label>"
            f"<label>Day of month (monthly)<input type=number name=monthday min=1 max=28 value='{int(rep.get('monthday') or 1)}'></label></div>"
            f"<p class=fl style='margin-top:12px'>Send it by</p>"
            f"<label class=cb><input type=checkbox name=email value=1{' checked' if rep.get('email', True) else ''}> Email (the whole report)</label>"
            f"<label class=cb><input type=checkbox name=text value=1{' checked' if rep.get('text') else ''}> Text with a link "
            f"<small class=muted>(inside texting hours)</small></label>"
            + (f"<p class=fl style='margin-top:12px'>Also send to <small class=muted>(only people with Prompt Permission)</small></p>{who}"
               if who else "")
            + f"<p style='margin-top:14px'><button>{button}</button></p></form>")


def new_page(j: "Jimmy", u: "User", t: str = "", run: dict | None = None) -> str:
    from .dashboard import page
    tpl = next((x for x in A.TEMPLATES if x["key"] == t), None)
    rep: dict[str, Any] = {"cadence": "weekly", "weekday": 0, "at": "07:30", "email": True, "text": False}
    if tpl:
        rep.update({k: tpl[k] for k in ("title", "prompt", "cadence", "weekday", "at")})
    if run:
        rep.update({"title": (run["prompt"] or "")[:60], "prompt": run["prompt"]})
    return page("New scheduled report", "Ask Jimmy · Jimmy runs it on schedule and sends it to you",
                CSS + report_form(j, u, rep, "/dashboard/ask/report", "Save scheduled report") + SPEECH_JS)


def run_page(j: "Jimmy", u: "User", run: dict, flash: str = "") -> str:
    from .dashboard import page
    import json
    f = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    rep = A.report(j, run["report_id"]) if run.get("report_id") else None
    src = (f"Scheduled report <a href='/dashboard/ask/report/{rep['id']}'>{escape(rep['title'])}</a> · " if rep else "")
    meta = (f"<p class=meta>{src}Asked by {escape(run['person'])} {('by ' + run['channel']) if run['channel'] in ('sms', 'email') else ''} · "
            f"{_t(j, run['ts'])} · AI cost ${(run['cost'] or 0):.2f}</p>")
    qs = json.loads(run.get("queries") or "[]")
    how = ""
    if qs:
        how = ("<details style='margin-top:10px'><summary class=muted style='cursor:pointer;font-size:13px'>How Jimmy got "
               "this (the read-only lookups he ran)</summary><ol style='font-size:12px'>"
               + "".join(f"<li><code>{escape(q.get('sql') or q.get('tool') or '')}</code>"
                         + (f" <small class=muted>{q['rows']} rows</small>" if q.get("rows") is not None else "")
                         + (f" <small style='color:#c62828'>{escape(q['error'])}</small>" if q.get("error") else "") + "</li>"
                         for q in qs) + "</ol></details>")
    save = ""
    if not rep and run["status"] == "done":
        save = (f"<p><a class=sb style='padding:9px 14px' href='/dashboard/ask/new?run={run['id']}'>Save as a scheduled report</a> "
                f"<a class=sb style='padding:9px 14px' href='/dashboard/ask?q={escape(run['prompt'] or '')}'>Ask again or change it</a></p>")
    body = (f"{CSS}{f}<div class=q>{escape(run['prompt'] or '')}</div>{meta}"
            f"<div class=answer>{A.render_md(run['answer'] or ('Working on it… refresh in a minute.' if run['status'] == 'running' else ''))}</div>"
            f"{how}{save}<p><a href='/dashboard/ask'>← Ask Jimmy</a></p>")
    return page("Ask Jimmy", "Glenside Auto Sales · read-only answer from Jimmy's records", body)


def report_page(j: "Jimmy", u: "User", rep: dict, flash: str = "") -> str:
    from .dashboard import page
    f = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    mine = rep["person"] == u.name or u.owner
    rs = A.runs(j, report_id=rep["id"], limit=60)
    rows = "".join(f"<tr><td><a href='/dashboard/ask/run/{r['id']}'>{_t(j, r['ts'])}</a> {_status(r)}</td>"
                   f"<td>{escape(A.summary(r['answer'] or '')[:180])}</td><td class=num><small>${(r['cost'] or 0):.2f}</small></td></tr>"
                   for r in rs)
    acts = ""
    if mine:
        acts = (f"<form method=post action='/dashboard/ask/report/{rep['id']}/act' class=askf style='display:inline'>"
                f"<input type=hidden name=action value=run><button type=submit class=sec>Run and send now</button>"
                f"<span id=working> Working…</span></form> "
                f"<form method=post action='/dashboard/ask/report/{rep['id']}/act' style='display:inline'>"
                f"<input type=hidden name=action value={'stop' if rep['active'] else 'resume'}>"
                f"<button class=sec>{'Stop it' if rep['active'] else 'Turn it back on'}</button></form>")
    head = (f"<div class=card><b style='font-size:18px'>{escape(rep['title'])}</b> "
            f"<span class='tag {'on' if rep['active'] else 'off'}'>{'On' if rep['active'] else 'Stopped'}</span>"
            f"<p class=meta>{escape(A.when_text(rep))} (Eastern) · by "
            f"{' and '.join(x for x, on in (('email', rep['email']), ('text link', rep['text'])) if on)} to "
            f"{escape(', '.join(rep['recipients']))} · owner {escape(rep['person'])}"
            + (f" · next run {_t(j, rep['next_run'])}" if rep["active"] else "") + f"</p>"
            f"<div class=q>{escape(rep['prompt'])}</div><p>{acts}</p></div>")
    edit = (f"<details><summary style='cursor:pointer;color:#14365d;font-weight:600'>Change this report</summary>"
            + report_form(j, u, rep, f"/dashboard/ask/report/{rep['id']}", "Save changes") + "</details>") if mine else ""
    past = (f"<h3>Past runs</h3><div class=tw><table><tr><th>When</th><th>Summary</th><th class=num>Cost</th></tr>{rows}"
            f"</table></div>") if rows else "<p class=muted>No runs yet.</p>"
    return page("Scheduled report", "Ask Jimmy · every run is kept here",
                f"{CSS}{f}{head}{edit}{past}<p><a href='/dashboard/ask'>← Ask Jimmy</a></p>{SPEECH_JS}{BUSY_JS}")


def form_vals(data: Any) -> dict:
    return {"title": str(data.get("title", "")), "prompt": str(data.get("prompt", "")),
            "cadence": str(data.get("cadence", "")), "weekday": str(data.get("weekday", "0")) or "0",
            "monthday": str(data.get("monthday", "1")) or "1", "at": str(data.get("at", "")),
            "email": bool(data.get("email")), "text": bool(data.get("text")),
            "recipients": [str(x) for x in data.getlist("recipients")]}


def register(app: "FastAPI", j: "Jimmy", need: Callable, go: Callable, edited: Callable) -> None:
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse

    from .dashboard import adapt

    def asker(req: Request):
        snap, u = need(req)
        if not u.prompt:
            raise HTTPException(404)
        return snap, u

    @app.get("/dashboard/ask", response_class=HTMLResponse)
    def ask_home(req: Request, msg: str = "", q: str = "", all: int = 0) -> str:  # noqa: A002
        snap, u = asker(req)
        proto = req.headers.get("x-forwarded-proto", req.url.scheme).split(",")[0].strip()
        here = f"{proto}://{req.headers.get('x-forwarded-host') or req.headers.get('host') or req.url.netloc}"
        return adapt(j, main_page(j, u, msg, q, bool(all) and u.owner, here), u, "/ask")

    @app.post("/dashboard/ask")
    async def ask_post(req: Request) -> Response:
        snap, u = asker(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        prompt = form.get("prompt", "").strip()
        if not prompt:
            return go("/dashboard/ask", "Type a question first.")
        from starlette.concurrency import run_in_threadpool
        ans = await run_in_threadpool(A.ask, j, u.person, prompt, "web")
        return go(f"/dashboard/ask/run/{ans.run_id}")

    @app.get("/dashboard/ask/run/{run_id}", response_class=HTMLResponse)
    def ask_run(req: Request, run_id: int, msg: str = "") -> str:
        snap, u = asker(req)
        run = A.get_run(j, run_id)
        if run is None or not A.can_see_run(j, run, u.person):
            raise HTTPException(404)
        return adapt(j, run_page(j, u, run, msg), u, "/ask")

    @app.get("/dashboard/ask/new", response_class=HTMLResponse)
    def ask_new(req: Request, t: str = "", run: int = 0) -> str:
        snap, u = asker(req)
        r = A.get_run(j, run) if run else None
        if r is not None and not A.can_see_run(j, r, u.person):
            r = None
        return adapt(j, new_page(j, u, t, r), u, "/ask")

    @app.post("/dashboard/ask/report")
    async def ask_report_new(req: Request) -> Response:
        snap, u = asker(req)
        data = await req.form()
        edited(u, "ask jimmy", {k: str(v) for k, v in data.items()}, req)
        try:
            rid, msg = A.save_report(j, snap, u.person, form_vals(data))
        except ValueError as e:
            return go("/dashboard/ask", str(e))
        return go(f"/dashboard/ask/report/{rid}", msg)

    def my_report(u: "User", rid: int, edit: bool = False) -> dict:
        rep = A.report(j, rid)
        if rep is None or not A.can_see_report(j, rep, u.person):
            raise HTTPException(404)
        if edit and not (rep["person"] == u.name or u.owner):
            raise HTTPException(404)
        return rep

    @app.get("/dashboard/ask/report/{rid}", response_class=HTMLResponse)
    def ask_report(req: Request, rid: int, msg: str = "") -> str:
        snap, u = asker(req)
        return adapt(j, report_page(j, u, my_report(u, rid), msg), u, "/ask")

    @app.post("/dashboard/ask/report/{rid}")
    async def ask_report_edit(req: Request, rid: int) -> Response:
        snap, u = asker(req)
        rep = my_report(u, rid, edit=True)
        data = await req.form()
        edited(u, "ask jimmy", {k: str(v) for k, v in data.items()}, req)
        owner_p = snap.person(rep["person"]) or u.person
        try:
            _, msg = A.save_report(j, snap, owner_p, {**form_vals(data), "_changed": True}, rid)
        except ValueError as e:
            msg = str(e)
        return go(f"/dashboard/ask/report/{rid}", msg)

    @app.post("/dashboard/ask/report/{rid}/act")
    async def ask_report_act(req: Request, rid: int) -> Response:
        snap, u = asker(req)
        rep = my_report(u, rid, edit=True)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "ask jimmy", form, req)
        a = form.get("action")
        if a in ("stop", "resume"):
            return go(f"/dashboard/ask/report/{rid}", A.set_active(j, rid, u.person, a == "resume"))
        if a == "run":
            owner_p = snap.person(rep["person"]) or u.person
            from starlette.concurrency import run_in_threadpool
            ans = await run_in_threadpool(A.ask, j, owner_p, rep["prompt"], "schedule", rid)
            await run_in_threadpool(A.send_report, j, snap, rep, ans)
            return go(f"/dashboard/ask/run/{ans.run_id}", "Done, and sent to everyone on the report.")
        raise HTTPException(400)

    @app.post("/dashboard/ask/settings")
    async def ask_settings(req: Request) -> Response:
        snap, u = asker(req)
        if not u.owner:
            raise HTTPException(404)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "ask jimmy settings", form, req)
        msg = A.set_cap(j, u.person, form.get("cap", ""))
        return go("/dashboard/owner" if form.get("back") == "owner" else "/dashboard/ask", msg)

