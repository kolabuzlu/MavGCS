"""The ground station's own heartbeat goes on while the PC's clock is set.

It was paced by the clock of the PC. Windows sets that by itself when it gets
internet again: set back by 20 s in flight, the aircraft heard nothing from
MavGCS for 20 s. One with FS_GCS_ENABL on can take that for a lost ground
station, and do its failsafe. So it was in V2.5.4 as well. Found in the check
of 2026-12-31, and changed on the user's word.

The real MavlinkLink against tests/scripted_plane.py, with one link and with a
second one beside it. Only what the link takes for the time is moved.
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication

import mavlink_link
from scripted_plane import M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


class Clock:
    """The clock of the PC, that somebody sets. The other one runs on."""
    moved = 0.0

    def __getattr__(self, name):
        return getattr(time, name)

    def time(self):
        return time.time() + self.moved


app = QCoreApplication.instance() or QCoreApplication([])
clock = mavlink_link.time = Clock()
planes = {}


def opened(where, *_args, **_kwargs):
    planes[where] = Plane()
    return planes[where]


mavlink_link._open_mavlink_connection = opened
link = mavlink_link.MavlinkLink("first")


def beats(plane, seconds):
    """How many heartbeats of the ground station come in so many seconds,
    and the longest time between two."""
    came = []
    seen, end, told = len(plane.heard), time.monotonic() + seconds, 0.0
    last = time.monotonic()
    longest = 0.0
    while time.monotonic() < end:
        app.processEvents()
        now = time.monotonic()
        if now - told > 0.5:
            told = now
            for each in list(planes.values()):
                each.report()
        for message in plane.heard[seen:]:
            seen += 1
            if message.get_type() == "HEARTBEAT":
                came.append(message)
                longest, last = max(longest, now - last), now
        time.sleep(0.01)
    return came, max(longest, time.monotonic() - last)


def steady(what, plane):
    """One a second, with room for a slow computer: never three without."""
    came, longest = beats(plane, 5.0)
    note(what, 3 <= len(came) <= 7 and longest < 3.0,
         "%d in 5 s, at most %.1f s without" % (len(came), longest))
    return came


print("")
print("the ground station's heartbeat, and the clock of the PC")
link.start()
end = time.monotonic() + 15.0
while time.monotonic() < end and not (
        "first" in planes and link._said_connected):
    app.processEvents()
    for each in list(planes.values()):
        each.report()
    time.sleep(0.05)
note("connected", link._said_connected)
first = planes["first"]
came = steady("one a second", first)
note("of a ground station", came and all(
    m.type == M.MAV_TYPE_GCS and m.autopilot == M.MAV_AUTOPILOT_INVALID
    for m in came))
clock.moved = -3600.0
steady("the clock set back by an hour: they go on", first)
clock.moved = 0.0
steady("set forward again: no more and no fewer", first)

link.add_link("second")
end = time.monotonic() + 15.0
while time.monotonic() < end and not (
        "second" in planes and len(link._links) == 2
        and all(each.conn is not None for each in link._links)):
    beats(first, 0.2)
note("a second link beside it", len(link._links) == 2, len(link._links))
beats(first, 2.0)
spare = next(each for each in link._links if each is not link._active_link)
steady("one a second on that too", spare.conn)
clock.moved = -3600.0
steady("the clock set back: they go on there", spare.conn)
steady("and on the link in use", link._active_link.conn)
clock.moved = 0.0

link.stop()
print("")
print("FAILED: %s" % "; ".join(fails) if fails else "all passed")
sys.stdout.flush()
os._exit(1 if fails else 0)
