"""One-time training video send to the whole team (Marc, Dec 22: "Can you actually push it to my team tomorrow AM
first thing?" and "push the drivers video to all drivers tomorrow am").

* Who: every active team member (Settings > People), never vendors. Everyone gets the car process video. Anyone with
  the Driver role also gets the drivers' video, first, in the same message.
* How: added to the person's own first text of the day, at the hour picked for them, so nobody gets an extra text.
  Someone with nothing on their list gets one short text with just the video. Same rules as that text: email for
  anyone Jimmy can't text (no mobile, STOP, no opt-in, or Text Mode Email).
* Once per person. Someone out on START, or whose message failed, gets it with their first text on the next work day,
  up to END.
* A driver waits until the drivers' video is in Jimmy, so nobody gets a link that doesn't work.
* Links carry the person's list code like the welcome email's, so Reports > Training video views shows who watched.
* Every send is in the History log ("team_video_sent").
"""
from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from . import templates as T
from .util import local

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot

START = date(2026, 12, 23)
END = date(2026, 12, 30)


def _key(name: str) -> str:
    return f"team_video:{START.isoformat()}:{name.strip().lower()}"


def videos_for(j: "Jimmy", p: "Person") -> list[str]:
    from . import roles
    return (["drivers"] if roles.has(j, p, "Driver") else []) + ["process"]


def due(j: "Jimmy", p: "Person") -> bool:
    """This person still needs the video, and it can go today."""
    from . import training
    return (START <= j.today() <= END and p.kind == "team" and p.contact_status != "Inactive"
            and all(k in training.VIDEOS for k in videos_for(j, p)) and not j.db.already_sent(_key(p.name)))


def lines(j: "Jimmy", p: "Person") -> str:
    """The words and links."""
    from . import training, watchstats

    def link(kind: str) -> str:
        return watchstats.welcome_link(j, training.url(j, kind), p.name)

    def mins(kind: str) -> str:
        return training.VIDEOS[kind]["length"].replace("½", ".5")  # ½ makes a text three times as long to send
    if "drivers" in videos_for(j, p):
        return (f"Two new videos to watch today, please. For drivers ({mins('drivers')}): {link('drivers')}\n"
                f"How a car moves through Jimmy ({mins('process')}): {link('process')}")
    return (f"New video to watch today, please: how a car moves through Jimmy, check-in to auction "
            f"({mins('process')}): {link('process')}")


def add(j: "Jimmy", p: "Person", body: str) -> str:
    """body, with the video added when this person still needs it."""
    return f"{body}\n{lines(j, p)}" if due(j, p) else body


def mark(j: "Jimmy", p: "Person", kind: str) -> None:
    """Call once a message with the video went out."""
    if not due(j, p):
        return
    j.db.mark_sent(_key(p.name))
    j.db.log("team_video_sent", person=p.name, videos=videos_for(j, p), with_message=kind)


def rest(j: "Jimmy", snap: "Snapshot", early: bool = False) -> None:
    """After the page-link texts: one short message to anyone whose morning hour has come and who didn't get one."""
    from . import cover
    from . import teamtexts as TT
    if j.today().weekday() not in j.cfg.work_days:
        return
    hour = local(j.cfg, j.now()).hour
    for p in snap.team:
        picked = TT.morning_hour(j, p)
        if early and not 0 < picked < j.cfg.hours_start:
            continue
        if hour < (picked or TT.default_morning(j)) or not due(j, p) or cover.stand_in(j, p.name) != p.name:
            continue
        TT.send_video(j, p, f"{T.SIGN}: good morning {p.name.split()[0]}. {lines(j, p)}\nReply STOP to opt out.")
