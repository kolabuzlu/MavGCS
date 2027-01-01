"""ACT, and the aircraft's answers lost for longer than it is asked for.

Found on 2026-12-31 in simulated flights: ACT on a waypoint, 14 s without a
word from the aircraft, and it had obeyed at once. Back in contact it said
every second that it flies there, and MavGCS still said "was not confirmed -
Press ACT again". Who does so after that waypoint turns the aircraft back.

What must not happen instead: to call it confirmed where the order never
arrived and the aircraft came to that waypoint by itself.
"""

import math
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import ai_helper
import mavlink_link
from mavlink_link import PLANE_MODES, MavlinkLink
from scripted_plane import AUTO, M, Plane

RTL = PLANE_MODES["RTL"]
fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


app = QApplication.instance() or QApplication(sys.argv)
MavlinkLink.MODE_RETRY_EVERY_S = 0.1
MavlinkLink.MODE_RETRY_FOR_S = 0.5


def place(north, east):
    """So many metres from the first waypoint."""
    return (40.66 + north / 111320.0,
            30.1 + east / (111320.0 * math.cos(math.radians(40.66))))


# 1 - 600 m north - 2 - 600 m east - 3 - 600 m south - 4
CORNERS = [(0, 0), (600, 0), (600, 600), (0, 600)]
ROUTE = [place(*c) + (100.0, "WAYPOINT") for c in CORNERS]


class Air(Plane):
    """An aircraft whose words can be lost, with a clock of its own."""

    lost = False            # nothing it says arrives
    ms = 60000              # its clock

    def say(self, msg):
        if not self.lost:
            super().say(msg)

    def at(self, north, east, after=1.0, speed=25.0):
        """It is there now, so many seconds of its clock later."""
        self.ms += int(after * 1000)
        lat, lon = place(north, east)
        self.say(M.MAVLink_global_position_int_message(
            self.ms, int(lat * 1e7), int(lon * 1e7), 1200000, 100000,
            int(speed * 100), 0, 0, 0))

    def second(self, north, east, **how):
        """All that a second brings: where it is, its mode, its waypoint."""
        self.at(north, east, **how)
        self.say(M.MAVLink_mission_current_message(self.place))
        self.report()
        self.at(north, east, after=0.2)
        time.sleep(0.06)


class Flight:
    """On the way from 1 to 2, with the AI Helper listening."""

    def __init__(self, route=ROUTE, to=2):
        self.air = air = Air()
        mavlink_link._open_mavlink_connection = lambda *_a, **_k: air
        self.link = MavlinkLink("scripted")
        self.said, self.log = [], ai_helper.OrderLog()
        self.link.command_feedback.connect(self._hear,
                                           Qt.ConnectionType.DirectConnection)
        self.link.start()
        self.wait(lambda: "FENCE_TYPE" in self.link._fence_params)
        air.report()
        self.wait(lambda: self.link._was_armed and self.link._vehicle_mode)
        self.link.upload_and_start_mission(route, 100.0)
        self.wait(lambda: self.link._vehicle_mode == "AUTO"
                  and self.link._mission_now == 1)
        air.place = to
        air.second(100, 0)
        air.second(125, 0)
        self.wait(lambda: self.link._mission_now == to)
        self.said.clear()
        air.heard.clear()

    def _hear(self, text):
        # MavGCS asks for the home position by itself now and then, and the
        # answer can come right after the words looked for here.
        if not text.startswith("ACK: MAV_CMD_GET_HOME_POSITION"):
            self.said.append(text)
        self.log.hear(text, time.monotonic())

    def wait(self, ready, seconds=3.0):
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return True
            time.sleep(0.01)
        return bool(ready())

    def act(self, seq, arrives=True):
        if not arrives:
            self.air.lose_next["MISSION_SET_CURRENT"] = 999
        return self.link.fly_to_mission_item(seq, *ROUTE[seq - 1][:2])

    def given_up(self):
        return self.wait(lambda: any("was not confirmed" in s
                                     for s in self.said))

    def helper(self):
        order = next((o for o in self.log.orders if o.kind == "act"), None)
        return order and order.said

    def sent(self):
        return [m.get_type() for m in list(self.air.heard)
                if m.get_type() != "HEARTBEAT"]

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.link.stop()
        self.link.wait(3000)


YES = "ACT waypoint %d: confirmed by the aircraft"
BY_ITSELF = "The aircraft went on to waypoint %d"
NO = "Not confirmed by the plane. Press ACT again."


def called(it, text):
    return it.wait(lambda: it.said[-1:] == [text], 1.0)


print("")
print("it obeyed, and its answers were lost")
with Flight() as it:
    it.air.lost = True
    it.act(4)
    note("no answer: given up as ever, and said so",
         it.given_up() and it.helper() == NO, it.said[-1:])
    n = len(it.sent())
    it.air.lost = False
    for k in range(3):          # 15 s later, 375 m on towards waypoint 4
        it.air.second(70 - 2 * k, 350 + 25 * k, after=15 if not k else 1)
    note("heard again, flying there: confirmed, in the main window",
         called(it, YES % 4), it.said)
    note("and in the AI Helper, with the words it always has",
         it.helper() == "Confirmed by the plane", it.helper())
    note("said once", it.said.count(YES % 4) == 1)
    note("and nothing at all is sent for it", len(it.sent()) == n,
         it.sent()[n:])

with Flight() as it:
    it.air.lost = True
    it.act(3)
    it.given_up()
    it.air.lost = False
    for k in range(3):          # straight across, 350 m off waypoint 2
        it.air.second(330 + 18 * k, 260 + 18 * k, after=13 if not k else 1)
    note("the very next waypoint, and it cut the corner: confirmed",
         called(it, YES % 3), it.said)

with Flight() as it:
    it.air.lost = True
    it.act(1)
    it.given_up()
    it.air.lost = False
    for k in range(3):
        it.air.second(20 - 20 * k, 0, after=16 if not k else 1)
    note("back to one it had passed: confirmed", called(it, YES % 1),
         it.said)

with Flight() as it:            # a slow radio: old words come after it
    it.air.lost = True
    it.act(4)
    it.given_up()
    it.air.place = 2
    it.air.lost = False
    for k in range(3):
        it.air.second(150 + 25 * k, 0)
    note("still the old waypoint: nothing new is said",
         "was not confirmed" in it.said[-1] and it.helper() == NO)
    it.air.place = 4
    for k in range(3):
        it.air.second(215, 20 + 25 * k)
    note("the new one after it, far from the old: confirmed",
         called(it, YES % 4), it.said)

for kind, says, name in (
        ("LOITER", YES, "off a loiter, which it never leaves by itself: "
                        "confirmed, near as it is"),
        ("LAND", BY_ITSELF, "off a landing: not said to be by ACT")):
    with Flight([w[:3] + ("WAYPOINT",) for w in ROUTE[:3]]
                + [ROUTE[3][:3] + (kind,)], to=4) as it:
        it.air.second(10, 590)
        it.air.lost = True
        it.act(2)
        it.given_up()
        it.air.lost = False
        for k in range(3):
            it.air.second(100 + 20 * k, 500 - 20 * k, after=15 if not k else 1)
        note(name, called(it, says % 2), it.said)

print("")
print("it came there by itself")
with Flight() as it:
    it.air.lost = True
    it.act(3, arrives=False)
    it.given_up()
    it.air.place = 3
    it.air.lost = False
    for k in range(3):          # over waypoint 2 in 24 s, and 125 m on
        it.air.second(600, 125 + 25 * k, after=24 if not k else 1)
    note("the order never arrived: not called confirmed",
         not any("confirmed by" in s for s in it.said), it.said)
    note("but no longer 'Press ACT again' either",
         called(it, BY_ITSELF % 3), it.said[-1:])
    note("nor in the AI Helper",
         it.helper() == "The plane went on to waypoint 3", it.helper())

with Flight() as it:
    it.act(3, arrives=False)
    it.given_up()
    for k in range(18):
        it.air.second(150 + 25 * k, 0)
    it.air.place = 3
    for k in range(3):
        it.air.second(590, 20 + 25 * k)
    note("heard all the way, over waypoint 2: not called confirmed",
         called(it, BY_ITSELF % 3)
         and not any("confirmed by" in s for s in it.said), it.said)

with Flight() as it:
    it.air.lost = True
    it.act(3, arrives=False)
    it.given_up()
    it.air.place = 3
    it.air.lost = False
    for k in range(3):          # 12 m/s as it was lost, 38 with the wind
        it.air.second(600, 160 + 38 * k, after=18 if not k else 1, speed=38.0)
    note("with a strong wind behind it: not called confirmed",
         called(it, BY_ITSELF % 3), it.said)

with Flight() as it:
    it.air.lost = True
    it.act(3)
    it.given_up()
    it.air.ms = 1000            # its clock began again
    it.air.lost = False
    for k in range(3):
        it.air.second(330, 260 + 25 * k)
    note("nothing to reckon with, its clock began again: not confirmed",
         it.wait(lambda: BY_ITSELF % 3 in it.said)
         and YES % 3 not in it.said, [s for s in it.said if "oint" in s])

print("")
print("what else can have happened")


def after(what, name, seq=4, now_on=4, mode=None):
    """Given up; then `what`; then heard to be on `now_on`."""
    with Flight() as it:
        it.air.lost = True
        it.act(seq)
        it.given_up()
        what(it)
        before = list(it.said)
        it.air.place = now_on
        if mode is not None:
            it.air.mode = mode
        it.air.lost = False
        for k in range(4):
            it.air.second(70, 350 + 25 * k, after=15 if not k else 1)
        time.sleep(0.1)
        new = [s for s in it.said[len(before):]
               if "confirmed by" in s or "went on to" in s]
        note(name, not new, new)


after(lambda it: None, "on a third waypoint: nothing is called confirmed",
      now_on=3)
after(lambda it: None, "in RTL by itself meanwhile: not called confirmed",
      mode=RTL)
after(lambda it: it.link.set_mode("RTL"),
      "RTL pressed after it: ACT is not spoken of again", mode=RTL)
after(lambda it: it.link.upload_and_start_mission(ROUTE, 90.0, restart=False),
      "an Update sent after it: the numbers may mean others, nothing is said")

with Flight() as it:
    it.air.lost = True
    it.act(4)
    it.given_up()
    it.air.lost = False
    it.air.say(M.MAVLink_mission_current_message(4))
    it.wait(lambda: it.link._mission_now == 4)
    time.sleep(0.05)            # the clock can move in steps of 16 ms
    it.air.report()
    time.sleep(0.2)
    note("its number heard, but not yet where it is: it waits",
         "was not confirmed" in it.said[-1], it.said[-1:])
    it.air.at(70, 350, after=15)
    note("and then tells", called(it, YES % 4), it.said[-1:])

with Flight() as it:
    it.air.lost = True
    it.act(4)
    it.given_up()
    it.air.lost = False
    it.act(3)
    it.air.place = 3
    for k in range(4):
        it.air.second(330, 260 + 25 * k, after=13 if not k else 1)
    note("ACT on another one meanwhile: only that one is spoken of",
         YES % 3 in it.said and not any("waypoint 4:" in s or "on to" in s
                                        for s in it.said), it.said)

with Flight() as it:
    it.act(3)
    note("with a good link: as it always was",
         called(it, YES % 3) and it.helper() == "Confirmed by the plane",
         it.said)
    it.air.second(330, 260)
    it.air.second(340, 280)
    note("and said once", it.said.count(YES % 3) == 1)

print("")
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
