"""Read-only mode (Marc, Dec 13: "i just want to import the records not edit yet").

Marc (Dec 13) wanted it as a switch in Jimmy itself, so it's on the dashboard:
Owner settings, "Kintone and messages", one button. The choice is saved in
Jimmy's database and every part of Jimmy (web pages, hourly run, reports)
follows it from the next click or run. Until an owner presses the button the
Render env JIMMY_READ_ONLY decides, and it defaults to ON, so switching
JIMMY_FAKE to 0 can never start writing or texting by surprise.

While read-only is on, Jimmy:
  * reads the real cars and recon steps from Kintone into its own database
    (the hourly run copies them into cars_current / steps_current, see
    mirror.py) so they show on the dashboard, recon board, map and car pages;
  * never writes to Kintone or to the Jimmy Lists sheet (every write is
    dropped here and logged as kintone_write_blocked);
  * never texts or emails anyone: the Outbox keeps each message in the
    History log as "held" instead of sending it (dashboard sign-in codes are
    the one exception, so owners can still sign in);
  * skips all chasing in the hourly run (no asks, morning lists, alerts...),
    so nothing is marked "already sent" before Jimmy goes live;
  * turns off every button that changes something on the web pages
    (app.py blocks those POSTs).

Reading cars does not depend on the Jimmy Lists sheet: if the sheet can't be
read (not shared yet, tabs still blank) Jimmy shows the Kintone cars anyway,
just without vendors and team.

Turn it off from Owner settings when Marc is ready for Jimmy to write and send.
"""
from __future__ import annotations

from typing import Any

from .models import Snapshot

WRITES = ("update_step", "update_car", "update_person", "add_message_log", "add_date_change",
          "attach_invoice", "reorder_steps", "set_run_numbers", "add_step", "write_vendor_stats")

# POSTs that still work in read-only mode: signing in/out, asking Jimmy a question, owner settings, typed MMRs.
POST_ALLOWED = ("/dashboard/login", "/dashboard/login/verify", "/dashboard/logout", "/dashboard/ask", "/dashboard/help",
                "/dashboard/owner", "/dashboard/auction-sheet", "/dashboard/auction-results",
                "/dashboard/profit",  # profit recommendations: Jimmy's own database (profitplan.py)
                "/admin/run",
                "/admin/deploy-report",  # the nightly deploy reporting in: History log + alert only (safety.py)
                "/admin/roadmap",  # GitHub sending the roadmap text: Jimmy's own database only (roadmap.py)
                "/dashboard/crs", "/dashboard/crs/settings",  # CR tracker: Jimmy's own database (crtrack.py)
                "/dashboard/crdrops", "/dashboard/crdrops/settings",  # CR drops: Jimmy's own database (crdrop.py)
                "/dashboard/salearb", "/dashboard/salearb/import", "/dashboard/salearb/intel",
                "/dashboard/salearb/policy",  # sale arbitrations: Jimmy's own database (salearb.py)
                "/dashboard/arbitration",  # the Arbitration list is kept in Jimmy's own database (arbitration.py)
                "/dashboard/inventory",  # saved list views: Jimmy's own database (inventory.py)
                "/dashboard/underwater",  # MMRs are saved in Jimmy's own database, never in Kintone
                "/dashboard/agreement",  # vendor agreement links, wording and insurance certificates (agreement.py)
                "/dashboard/consent",  # text consent links: one message an owner/manager asked for (consent.py)
                # People: adding people and setting phones, emails, roles and Prompt Permission is saved in
                # Jimmy's own database (teamedits.py), never Kintone, so onboarding works before Go live (Dec 15)
                "/dashboard/people",
                "/dashboard/headsup",  # the one-time heads-up email before launch (headsup.py)
                "/dashboard/pilot",  # test mode and pilot list: Jimmy's own database (pilot.py)
                "/dashboard/billcom",  # Bill.com address and on/off switch (billcom.py)
                "/dashboard/costs",  # small recon costs: Jimmy's own database (costs.py)
                "/dashboard/costs/kintone", "/dashboard/costs/kintone/fields",  # Kintone cost boxes copied into Jimmy's database (kintonecosts.py)
                "/dashboard/emails/oldfiles",  # old files read again: Jimmy's own database (oldfiles.py)
                "/dashboard/emails",  # incoming non-invoice emails: Jimmy's own database (inbox.py)
                "/dashboard/bills",  # forwarded invoices: kept and matched in Jimmy's own database (bills.py)
                "/dashboard/checkin-import/upload", "/dashboard/checkin-import/locations")  # old Kintone check-ins: Jimmy's own database (checkinimport.py)
POST_ALLOWED_PREFIXES = ("/dashboard/ask/", "/dashboard/costreview", "/dashboard/manheim", "/dashboard/accrual", "/dashboard/dealjacket",  # Manheim payments (mhsheet.py), Deal Jacket Closing: Jimmy's own database (dealjacket.py)
                         "/dashboard/carreports",  # Carfax and condition reports: Jimmy's own database (carreports.py)
                         "/dashboard/titles",  # Titles: Jimmy's own database (titles.py)
                         "/dashboard/reports/builder", "/dashboard/bills/",
                         "/c/",  # /c/<token>: a vendor or staff member signing text consent
                         "/dashboard/pendingsold")  # follow-up notes: Jimmy's own database; a status change checks read-only itself (carstatus.py)
BILL_PAGE = (r"^(/t/[^/]+/(bills/\d+|help|insurance|costs|emails)|(/dashboard)?/car/[^/]+/[^/]+/(cost|money)"  # matching a forwarded invoice's cars from your own list (bills.py); Help questions (help.py)
             r"|/dashboard/car/[^/]+/[^/]+/crdrop|(/dashboard)?/car/[^/]+/[^/]+/arb(/video/start)?|/dashboard/arbitration/video/start)$")  # arbitration photos/video: Jimmy's own database + Cloudflare (arbitration.py)
KEY = "setting:read_only"

NOTICE = ("Jimmy is in read-only mode: it shows the cars from Kintone but doesn't change anything "
          "or send any texts or emails yet.")


PICKS = ("stock", "vin", "year", "make", "model", "color", "miles", "source", "buyer", "purchase_price", "mmr")  # car details whose Kintone field an owner can pick


def load(cfg: Any, db: Any) -> bool:
    """Apply the owner's saved choices (read-only switch, Kintone field picks) to cfg."""
    v = db.get(KEY)
    if v in ("0", "1"):
        cfg.read_only = v == "1"
    cfg.field_picks = {n: c for n in PICKS if (c := db.get(f"setting:field:{n}") or "")}
    from .purchase import KEYS as PURCHASE
    cfg.purchase_picks = {n: c for n in PURCHASE if (c := db.get(f"setting:pfield:{n}") or "")}
    import json as _json
    cfg.hidden_fields = set(_json.loads(db.get("setting:hidden_fields") or "[]"))
    from . import search
    search.HIDDEN = cfg.hidden_fields
    from . import walkaround
    walkaround.load(cfg, db)  # the walkaround video's Kintone field (Settings > Videos)
    from . import pilot
    pilot.load(cfg, db)  # test mode, test email/phone and pilot list set in Jimmy win over Render
    return cfg.read_only


def switch(cfg: Any, db: Any, on: bool, by: str) -> None:
    db.put(KEY, "1" if on else "0")
    cfg.read_only = on
    db.log("read_only_changed", person=by, actor=by, read_only=on)


class ReadOnlyStore:
    """Wraps the store Jimmy normally uses. While read-only is on, reads pass
    through and writes are dropped; while it's off, everything passes through."""

    def __init__(self, cfg: Any, db: Any, inner: Any, cars_only: Any = None):
        self.cfg, self.db, self.inner, self.cars_only = cfg, db, inner, cars_only
        self.blocked = 0

    def snapshot(self) -> Snapshot:
        from . import consent, teamedits  # Settings > People edits win over the Team tab; signed consent sets Text Opt-in
        try:
            snap = consent.apply(self.db, teamedits.apply(self.db, self.inner.snapshot()))
            from . import checkinimport  # old Kintone check-ins from an uploaded export fill blank purchase fields
            checkinimport.apply(self.db, snap)
            from . import carreports  # then Carfax and condition reports from Google Drive fill what's still blank
            carreports.apply(self.db, snap)
            from . import pilot
            pilot.refresh(self.cfg, self.db, snap)  # pilot people's current email/mobile into the allow-list
            return snap
        except Exception as e:  # noqa: BLE001
            if self.cars_only is None or not self.cfg.read_only:
                raise
            # The Jimmy Lists sheet isn't ready: show the Kintone cars anyway.
            self.db.log("sheet_skipped", reason=f"{e.__class__.__name__}: {e}"[:300])
            from . import carreports, checkinimport
            return carreports.apply(self.db, checkinimport.apply(self.db, consent.apply(self.db, teamedits.apply(self.db, self.cars_only.snapshot()))))

    def _blocked(self, name: str) -> Any:
        def drop(*args: Any, **kw: Any) -> Any:
            self.blocked += 1
            ids = [a for a in args if isinstance(a, str)][:2]
            fields = sorted(next((a for a in args if isinstance(a, dict)), {}).keys())
            self.db.log("kintone_write_blocked", write=name, ids=ids, fields=fields)
            return "" if name == "add_step" else None
        return drop

    def __getattr__(self, name: str) -> Any:
        if name in WRITES and self.cfg.read_only:
            return self._blocked(name)
        return getattr(self.inner, name)
