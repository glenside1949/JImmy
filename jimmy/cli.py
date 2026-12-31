"""Command line entry points (Render cron jobs call these).

  python -m jimmy.cli run       hourly loop
  python -m jimmy.cli reports   Ask Jimmy scheduled reports that are due, and the Thursday 8 PM
                                auction sheet, auction results and month-end accrual inventory emails (every 15 minutes)
  python -m jimmy.cli backup    nightly backup, walkaround clean-up, training videos to YouTube
  python -m jimmy.cli init-db   create tables
  python -m jimmy.cli demo      a simulated week on fake data, prints every message
"""
from __future__ import annotations

import sys

from .backup import run_backup
from .wiring import build


def _reports(j) -> int:  # noqa: ANN001
    from . import askjimmy, auctionsheet
    n = 0
    try:
        n += askjimmy.tick(j)
    except Exception as e:  # noqa: BLE001  (a report problem never stops the chasing)
        j.db.log("askjimmy_tick_failed", error=repr(e)[:500])
    try:
        n += auctionsheet.tick(j)  # Thursday 8 PM auction sheet email
    except Exception as e:  # noqa: BLE001
        j.db.log("auction_sheet_failed", error=repr(e)[:500])
    try:
        from . import auctionresults
        n += auctionresults.tick(j)  # the results email, once every car from the sale has a result
    except Exception as e:  # noqa: BLE001
        j.db.log("auction_results_failed", error=repr(e)[:500])
    try:
        from . import accrual
        n += accrual.tick(j)  # 11 PM on the last day of the month: the accrual inventory CSV
    except Exception as e:  # noqa: BLE001
        j.db.log("accrual_failed", error=repr(e)[:500])
    try:
        from . import profitplan
        n += profitplan.tick(j)  # Monday 7 AM profit recommendations, once an owner turns them on
    except Exception as e:  # noqa: BLE001
        j.db.log("profitplan_failed", error=repr(e)[:500])
    return n


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "run"
    if cmd == "init-db":
        build()
        print("tables ready")
        return 0
    if cmd == "run":
        j = build()
        r = j.run()
        _reports(j)
        try:  # new Carfax and condition reports from Google Drive (jimmy/carreports.py)
            from .carreports import hourly as reports_hourly
            print(reports_hourly(j))
        except Exception as e:  # noqa: BLE001
            j.db.log("car_reports_failed", error=repr(e)[:400])
        try:  # open sale arbitrations against the car's records and the policy (jimmy/arbintel.py)
            from .arbintel import hourly as intel_hourly
            print(intel_hourly(j))
        except Exception as e:  # noqa: BLE001
            j.db.log("arbintel_hourly_failed", error=repr(e)[:300])
        try:  # once a day: how much time each car has before its sale, and whether it made it (jimmy/learn.py)
            from . import learn
            print(f"sale timing noted={learn.watch(j)}")
        except Exception as e:  # noqa: BLE001
            j.db.log("learn_watch_failed", error=repr(e)[:300])
        try:  # final checks whose walkaround video arrived after the phone was put away
            from .walkaround import sweep
            print(f"walkaround videos arrived={sweep(j)}")
        except Exception as e:  # noqa: BLE001
            j.db.log("walkaround_sweep_failed", error=repr(e)[:300])
        try:  # car walkaround videos to Glenside's YouTube channel (jimmy/walkyt.py)
            from .walkyt import hourly as walk_hourly
            print(walk_hourly(j))
        except Exception as e:  # noqa: BLE001
            j.db.log("walkaround_youtube_hourly_failed", error=repr(e)[:300])
        try:  # nightly backup late? one alert a day (jimmy/safety.py)
            from .safety import hourly
            hourly(j)
        except Exception as e:  # noqa: BLE001
            j.db.log("safety_check_failed", error=repr(e)[:300])
        try:  # files sent in before Jimmy could read every kind (jimmy/oldfiles.py); last, as it can take minutes
            from .oldfiles import hourly as old_hourly
            print(old_hourly(j))
        except Exception as e:  # noqa: BLE001
            j.db.log("old_files_failed", error=repr(e)[:400])
        print(f"sent={r.sent} writes={r.kintone_writes} errors={len(r.errors)} halted={r.halted} {r.skipped}")
        for e in r.errors:
            print(f"ERROR: {e}", flush=True)
        if j.cfg.read_only:
            ev = j.db.events("kintone_read", last=1)
            if ev and not r.errors:
                print(f"read-only: copied {ev[-1].get('data', {}).get('cars', '?')} cars from Kintone", flush=True)
        return 1 if r.errors else 0
    if cmd == "reports":
        j = build()
        print(f"reports sent={_reports(j)}")
        try:  # copying the car records out of Kintone, once an owner starts it (jimmy/carcopy.py)
            from .carcopy import tick
            print(f"car copy: {tick(j)}")
        except Exception as e:  # noqa: BLE001
            j.db.log("car_copy_failed", error=repr(e)[:400])
        return 0
    if cmd == "backup":
        j = build()
        try:
            files = run_backup(j.cfg, j.db, j.k)
        except Exception as e:  # noqa: BLE001
            j.db.log("backup_failed", error=repr(e))
            j.alert(f"nightly backup failed: {e!r}"[:300])
            return 1
        print("\n".join(files))
        try:  # old walkaround videos off Cloudflare (CF_STREAM_KEEP_DAYS)
            from .walkaround import cleanup
            print(f"walkaround videos deleted={cleanup(j)}")
        except Exception as e:  # noqa: BLE001
            j.db.log("walkaround_cleanup_failed", error=repr(e)[:300])
        try:  # arbitration video uploads that were never saved (saved ones are evidence and are kept)
            from .arbitration import cleanup as arb_cleanup
            print(f"unsaved arbitration videos deleted={arb_cleanup(j)}")
        except Exception as e:  # noqa: BLE001
            j.db.log("arb_cleanup_failed", error=repr(e)[:300])
        try:  # new or remade training videos up to Glenside's YouTube channel (jimmy/youtube.py)
            from .youtube import nightly
            print(nightly(j))
        except Exception as e:  # noqa: BLE001
            j.db.log("youtube_nightly_failed", error=repr(e)[:300])
        try:  # YouTube's watch numbers for those videos (Reports > Training video views, jimmy/watchstats.py)
            from .watchstats import youtube_import
            print(youtube_import(j))
        except Exception as e:  # noqa: BLE001
            j.db.log("youtube_stats_failed", error=repr(e)[:300])
        return 0
    if cmd == "demo":
        from .demo import main as demo_main

        demo_main()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
