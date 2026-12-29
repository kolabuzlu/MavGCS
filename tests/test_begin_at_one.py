"""Start Mission in AUTO, and "begin at waypoint 1" is lost on the way.

The aircraft kept the number it had, 3 say, and flew the new mission from
there. It was asked again only with waypoint 1 more than 1000 m away, and any
closer nothing was said either (every version up to V2.7.2; ArduPlane 4.7.3,
2026-12-29). Now it is asked again for as long as it cannot have been at 1
yet, and is otherwise told. It is never turned back to a 1 it has passed.
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt

import mavlink_link
from mavlink_link import MavlinkLink
from scripted_plane import M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


app = QCoreApplication.instance() or QCoreApplication(sys.argv)
ROUTE = [(40.0 + i / 100.0, 29.0, 100.0) for i in range(1, 6)]
UNSURE = "Not confirmed that the mission began at waypoint 1"


def begin(metres, old=3, lost=1, speed=22.0, seconds=3.6, then=None,
          fresh=True):
    """In AUTO on number `old`, a new mission whose waypoint 1 is some metres
    away, "begin at 1" lost that many times. Returns the numbers sent, where
    the aircraft is, and whether it was said not to be confirmed."""
    plane, said = Plane(), []
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
    link = MavlinkLink("scripted")
    link.command_feedback.connect(said.append,
                                  Qt.ConnectionType.DirectConnection)
    link.start()

    def wait(ready, limit=5.0):
        end = time.time() + limit
        while time.time() < end and not ready():
            time.sleep(0.01)
        return ready()

    def number():
        plane.say(M.MAVLink_mission_current_message(plane.place))

    wait(lambda: "FENCE_TYPE" in link._fence_params)
    plane.report()
    wait(lambda: link._was_armed and link._vehicle_mode)
    link.upload_and_start_mission(ROUTE, 100.0)
    wait(lambda: link._mission_state is None)
    plane.report()
    wait(lambda: link._vehicle_mode == "AUTO")
    plane.place = old
    number()
    if fresh:
        plane.say(M.MAVLink_global_position_int_message(
            1000, int((ROUTE[0][0] + metres / 111195.0) * 1e7),
            int(ROUTE[0][1] * 1e7), 200000, 100000,
            int(-speed * 100), 0, 0, 0))
    wait(lambda: link._mission_now == old and bool(link._fix) == fresh)
    plane.heard.clear()
    said.clear()
    plane.lose_next["MISSION_SET_CURRENT"] = lost
    link.upload_and_start_mission(ROUTE, 100.0)
    wait(lambda: link._mission_state is None)
    begun, silent = time.time(), False
    while time.time() < begun + seconds:
        if then:
            silent = then(link, plane, time.time() - begun)
        if not silent:
            number()
        time.sleep(0.05)
    link.stop()
    return ([m.seq for m in plane.sent("MISSION_SET_CURRENT")], plane.place,
            any(s.startswith(UNSURE) for s in said))


print("")
print("1. it cannot have been at 1: asked again")
for metres, old in ((800, 3), (500, 3), (500, 2), (300, 3)):
    got = begin(metres, old)
    note("lost once on %d, 1 is %d m away" % (old, metres),
         got == ([1, 1], 1, False), got)
got = begin(500, lost=0)
note("nothing lost: sent once, as before", got == ([1], 1, False), got)
got = begin(500, lost=99, seconds=6.5)
note("lost each time: until it could have been there, then it is said",
     2 <= len(got[0]) <= 4 and got[1:] == (3, True), got)

print("")
print("2. it may have been there: not asked again, but said")
for metres, speed in ((200, 22.0), (300, 45.0), (60, 22.0)):
    got = begin(metres, speed=speed)
    note("1 is %d m away, at %d m/s" % (metres, speed),
         got == ([1], 3, True), got)
got = begin(500, fresh=False)
note("it is not known where the aircraft is", got == ([1], 3, True), got)


def flies_on(_link, plane, t):
    """Past 1 and on to 2, and nothing is heard of it."""
    if t > 2.0:
        plane.place = 2
    return t < 2.6


got = begin(300, 2, lost=0, seconds=5.0, then=flies_on)
note("1 passed in silence, and on 2 as before: never turned back",
     got[:2] == ([1], 2), got)

print("")
print("3. something else was asked for meanwhile")


def act(link, plane, t):
    if t > 0.3 and plane.lose_next.get("MISSION_SET_CURRENT"):
        plane.lose_next.clear()
        link.fly_to_mission_item(4, *ROUTE[3][:2])
    return False


got = begin(500, lost=9, then=act)
note("ACT on waypoint 4: that one, and 1 is not asked for again",
     got == ([1, 4], 4, False), got)

print("")
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.stdout.flush()
os._exit(1 if fails else 0)
