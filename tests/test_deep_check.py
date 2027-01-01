"""What the check of 2026-12-28 found, on bad links above all.

Asked for by the user before trying what is new after V2.6.1. The real
MainWindow and the real MavlinkLink against tests/scripted_plane.py, with the
web pages, the settings and the network kept out of it. Each part failed
before; those marked * did so in V2.5.4 as well.

1. Disarmed in AUTO, one lost message was all between a new mission and the
   aircraft's old place in it: the next flight began in the middle.
2. Start Mission in the first second after connecting took an aircraft in the
   air for one on the ground, and left AUTO out.
3. Read, pressed while a fence is tried again, was dropped without a word.
4. A fence that was read and is not in force was shown as ON on connecting
   again, FENCE_TYPE being answered late or not at all.
5. ACT, lost and repeated, was repeated into the mission that replaced it.
6. * The refusal of one mode button was taken for that of the next: an RTL lost
   on the way was not asked for any more.
7. * A Change Altitude or a Fly to Here lost in a gap of the link was never
   told, not even when the aircraft was back.
8. * The home after a change was asked for once. That answer lost, the old one
   stayed.
9. Clear, held, said "geofence OFF" with an altitude fence still on.
10. Clear, held, said that the points are still there when nothing had been
    heard since they were deleted.
11. The battery warning came and went with two monitors and no current sensor
    on the first.
12. An aircraft without a position was shown the ground at the place of the
    one before it, and took the speed out of that one's last known position.
13. * What another ground station sends through the aircraft read as lost.
14. * A reply of GitHub cut off half-way left the button on "Checking...".

Two more are the map page's: see test_page_tells_the_truth.py, 14 and 15.

And from the flight on a bad link that followed it:

15. The answer to switching the fence on lost, and Clear clicked: it was off,
    and the app said that the aircraft says it is still ON.
16. * Connected again in the air, both questions for home lost: the distance
    of before stood there as if it were live.
17. * The last answer to a mission lost: "no reply", of an aircraft that had
    the mission and flew it.

And what the user asked for after trying V2.7.0 (2026-12-28):

18. Done, with nothing drawn, switches the fence that Clear had switched off
    on again - the one on the map, or none.
19. A drawn fence that something else switches off is shown as off, not as
    "SENDING" - and Done is there for it as well.
"""

import http.client
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.pop("MAVGCS_WATCH_STATE", None)

import urllib.request


def no_network(*_a, **_k):
    raise OSError("no network in this test")


urllib.request.urlopen = no_network

from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

import app_paths
import fpv_view
import main as app_main
import map_view
import mavlink_link
import multilink
import tile_cache
from mavlink_link import MavlinkLink
from scripted_plane import AUTO, LOITER, M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


settings, page = {}, []
app_paths.load_settings = app_main.load_settings = lambda: dict(settings)
app_paths.save_setting = app_main.save_setting = settings.__setitem__
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: page.append(script)
tile_cache.CACHE_ROOT = pathlib.Path(
    tempfile.mkdtemp(prefix="mavgcs-test-tiles-"))
QMessageBox.question = staticmethod(lambda *_a: QMessageBox.Yes)

# What the window says, whoever it is told by.
lines, says = [], app_main.MainWindow.on_command_feedback
app_main.MainWindow.on_command_feedback = lambda self, text: (
    lines.append(text), says(self, text))[1]

app = QApplication.instance() or QApplication(sys.argv)
w = app_main.MainWindow("udp:127.0.0.1:14999")
said = []

# Seconds between asking again; short here, so that a check takes moments.
MavlinkLink.LIMITS_EVERY_S = 0.3
MavlinkLink.FENCE_WORD_AFTER_S = 0.2


def spin(seconds=0.0, ready=lambda: False):
    end = time.time() + seconds
    while True:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        if ready():
            app.processEvents()     # what was sent the window before that
            return True
        if time.time() >= end:
            return False
        time.sleep(0.005)


def beats(plane, seconds, ready=lambda: False, every=0.1, more=()):
    """Time passes, the aircraft being heard all the while."""
    end = time.time() + seconds
    while time.time() < end:
        plane.report()
        for tell in more:
            tell()
        if spin(every, ready):
            return True
    return ready()


def heard(text):
    return any(text in line for line in said + lines)


def shown(name):
    """What the map was last told by this name."""
    last = [s for s in page if s.startswith(name)][-1:]
    return last[0] if last else None


def connect(plane, settle=True):
    if w.link is not None:
        w.on_disconnect_requested()
        spin(0.05)                  # the last words of the one before
    plane._queue.clear()
    plane.report()                  # as it is now, not as it was made
    said.clear()
    lines.clear()
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
    w.on_connect_requested("tcp:127.0.0.1:1")
    w.link.command_feedback.connect(said.append,
                                    Qt.ConnectionType.DirectConnection)
    if settle:
        spin(5.0, lambda: "FENCE_TYPE" in w.link._fence_params)
        plane.report()
        spin(5.0, lambda: w.link._vehicle_mode)
    else:
        # Its first heartbeat and no other: the moment after connecting.
        spin(5.0, lambda: w.link._heard_armed == plane.armed
             and w.link._vehicle_heard)
    return w.link


ROUTE = [(40.0 + i / 100.0, 29.0, 100.0) for i in range(1, 7)]
OTHER = [(41.0 + i / 100.0, 29.5, 90.0) for i in range(1, 7)]
BOX = [(40.0, 29.0), (40.1, 29.0), (40.1, 29.1), (40.0, 29.1)]
CORNER = M.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION


def corners(points=BOX):
    return [(CORNER, 0, (len(points), 0, 0, 0), a, b, 0.0) for a, b in points]


def send(plane, route=ROUTE, restart=True):
    """A mission, until it is aboard."""
    before = len([s for s in said if s.startswith(("Mission uploaded",
                                                   "Mission updated"))])
    ok = w.link.upload_and_start_mission(route, 100.0, restart=restart)
    return ok and spin(5.0, lambda: len(
        [s for s in said if s.startswith(("Mission uploaded",
                                          "Mission updated"))]) > before)


def places(plane):
    return [m.seq for m in plane.sent("MISSION_SET_CURRENT")]


print("")
print("1. disarmed in AUTO: the new mission is flown from its beginning")
for what, restart, lost in (("Start", True, 0), ("Start", True, 1),
                            ("Update", False, 1), ("Update", False, 99)):
    plane = Plane()
    plane.armed = False
    link = connect(plane)
    send(plane)
    spin(2.0, lambda: places(plane))    # said uploaded first, begun after
    plane.place = 4
    plane.report(mode=AUTO)

    def number():
        plane.say(M.MAVLink_mission_current_message(plane.place))
    number()
    spin(3.0, lambda: link._vehicle_mode == "AUTO" and link._mission_now == 4)
    plane.heard.clear()
    plane.lose_next["MISSION_SET_CURRENT"] = lost
    link.MODE_RETRY_FOR_S = 2.5
    send(plane, OTHER, restart)
    done = beats(plane, 5.0 if lost else 1.5, (
        lambda: heard("still on waypoint")) if lost > 1
        else (lambda: lost and plane.place == 1 and link._mission_now == 1),
        more=(number,))
    if lost > 1:
        note("%s, never getting there: told, and which button" % what,
             plane.place == 4 and heard("still on waypoint 4, not 1")
             and heard("Press Update again"), said[-1:])
    else:
        note("%s, %s" % (what, "lost once: asked for again" if lost
                         else "nothing lost: sent once"),
             plane.place == 1 and places(plane) == [1] * (lost + 1)
             and plane.mode == AUTO and not plane.armed,
             "waypoint %d, sent %s" % (plane.place, places(plane)))

print("")
print("2. connected to an aircraft in the air a moment ago")
plane = Plane()
link = connect(plane, settle=False)
assert link._vehicle_mode is None and not link._was_armed
send(plane)
note("Start: the mission, and AUTO", spin(3.0, lambda: plane.mode == AUTO)
     and heard("starting AUTO") and not heard("disarmed"), said[-1:])
plane = Plane()
plane.mode, plane.items[0] = AUTO, [(16, 3, (0, 0, 0, 0), 40.0, 29.0, 50.0)] * 3
link = connect(plane, settle=False)
link.clear_mission()
note("Clear: LOITER, and cleared",
     spin(4.0, lambda: heard("Cleared onboard mission"))
     and plane.mode == LOITER and not plane.items[0], said[-1:])
plane = Plane()
plane.armed = False
link = connect(plane, settle=False)
send(plane)
note("on the ground: the mission and no mode, as before",
     plane.mode == LOITER and heard("mode not changed (disarmed)"), said[-1:])

print("")
print("3. Read, pressed while the fence before it is still going up")
plane = Plane()
link = connect(plane)
plane.stop_asking_at = 1
link.upload_fence(BOX)
spin(3.0, lambda: plane.coming and len(plane.coming[2]) == 1)
note("Read is taken", link.read_plan() and heard("Reading the mission"))
plane.stop_asking_at = None
link._mission_deadline = 0.0
note("the fence is tried again and gets there",
     spin(5.0, lambda: heard("Fence uploaded")) and heard("trying again"))
note("and then it reads", spin(8.0, lambda: heard("Read from the aircraft")),
     said[-1:])

print("")
print("4. a fence that was read, FENCE_TYPE leaving it out")
plane = Plane(FENCE_ENABLE=1.0, FENCE_TYPE=1.0)
plane.items[1] = corners()
link = connect(plane)
link.read_plan()
spin(5.0, lambda: heard("Read from the aircraft"))
note("read: not in force", "ignored" in (shown("setReadFenceState") or ""),
     shown("setReadFenceState"))
again = Plane(FENCE_ENABLE=1.0, FENCE_TYPE=1.0)
again.items[1] = corners()
again.lose_reads["FENCE_TYPE"] = 3
page.clear()
connect(again, settle=False)
spin(3.0, lambda: "FENCE_ENABLE" in w.link._fence_params
     and shown("setReadFenceState"))
states = [s for s in page if s.startswith("setReadFenceState")]
note("connected again and FENCE_TYPE not heard yet: not called ON",
     states and not any('"on"' in s or "'on'" in s for s in states), states)
again.lose_reads.clear()
again._tell("FENCE_TYPE")
note("heard late: not in force, by itself",
     spin(3.0, lambda: "ignored" in (shown("setReadFenceState") or "")),
     shown("setReadFenceState"))
right = Plane(FENCE_ENABLE=1.0, FENCE_TYPE=4.0)
right.items[1] = corners()
connect(right)
note("one that is in force: ON, as before",
     spin(3.0, lambda: "on" in (shown("setReadFenceState") or "").split("'")
          or '"on"' in (shown("setReadFenceState") or "")),
     shown("setReadFenceState"))

print("")
print("5. ACT, lost, and then another mission")
for what, restart in (("Start", True), ("Update", False)):
    plane = Plane()
    link = connect(plane)
    send(plane)
    spin(3.0, lambda: plane.mode == AUTO and link._vehicle_mode == "AUTO"
         and link._mission_now == 1)
    plane.heard.clear()
    plane.lose_next["MISSION_SET_CURRENT"] = 1
    taken = link.fly_to_mission_item(4, *ROUTE[3][:2])
    send(plane, OTHER, restart)
    beats(plane, 2.6, more=(lambda: plane.say(
        M.MAVLink_mission_current_message(plane.place)),))
    note("%s: the old waypoint number is not asked for again" % what,
         taken and plane.place == 1 and places(plane).count(4) == 1
         and heard("not repeating waypoint 4"),
         "waypoint %d, sent %s" % (plane.place, places(plane)))
plane.lose_next["MISSION_SET_CURRENT"] = 1
link.fly_to_mission_item(3, *OTHER[2][:2])
note("and an ACT of its own is repeated, as before",
     beats(plane, 4.0, lambda: plane.place == 3), plane.place)

print("")
print("6. a mode that is refused, and the button pressed after it")


class Picky(Plane):
    """No VTOL motors: QLOITER is refused, a moment later."""

    refuse_after = 0.0
    slow = None

    def _obey(self, msg):
        if (msg.get_type() == "COMMAND_LONG"
                and msg.command == M.MAV_CMD_DO_SET_MODE):
            if msg.param2 in (19, 23):      # QLOITER, QACRO
                self.slow = M.MAVLink_command_ack_message(
                    msg.command, M.MAV_RESULT_FAILED)
                if not self.refuse_after:
                    self.say(self.slow)
                return
        super()._obey(msg)


RTL = 11
plane = Picky()
link = connect(plane)
link.set_mode("QLOITER")
note("refused: told so, and not repeated, as before",
     spin(3.0, lambda: heard("The aircraft refused QLOITER"))
     and link._mode_wanted is None, said[-1:])
for lost in (0, 1):
    plane = Picky()
    plane.refuse_after = 1
    link = connect(plane)
    link.set_mode("QLOITER")
    spin(0.1)
    if lost:
        keep, plane._obey = plane._obey, lambda _m: None
    link.set_mode("RTL")
    if lost:
        plane._obey = keep
        # Of the two it is QLOITER's refusal that comes back.
        plane.say(plane.slow)
    else:
        note("  RTL there first: in RTL", spin(2.0, lambda: plane.mode == RTL))
        plane.say(plane.slow)
    note("RTL %s: it is flown, and not said to be refused" % (
        "lost on the way" if lost else "not lost"),
        beats(plane, 4.0, lambda: plane.mode == RTL
              and link._vehicle_mode == "RTL")
        and not heard("refused RTL")
        and (not lost or heard("still asking for RTL")), said[-2:])
plane = Picky()
plane.refuse_after = 1
link = connect(plane)
link.set_mode("QLOITER")
spin(0.1)
link.set_mode("QACRO")
plane.refuse_after = 0
plane.say(plane.slow)
note("both refused: the second is told as well, and given up",
     beats(plane, 5.0, lambda: heard("The aircraft refused QACRO")
           and link._mode_wanted is None), said[-1:])

print("")
print("7. an order lost in a gap of the link")
MavlinkLink.NO_ANSWER_S, MavlinkLink.HEARD_AGAIN_S = 0.6, 0.3
MavlinkLink.MODE_RETRY_FOR_S = 0.8
for what, press, types_, mode in (
        ("Change Altitude", lambda l: l.change_altitude(120.0),
         ("MISSION_ITEM",), LOITER),
        ("Fly to Here", lambda l: l.fly_to(40.2, 29.2, 90.0),
         ("COMMAND_INT",), LOITER),
        ("Fly to Here in GUIDED", lambda l: l.fly_to(40.2, 29.2, 90.0),
         ("COMMAND_INT",), 15)):
    plane = Plane()
    plane.mode = mode
    link = connect(plane)
    plane.heard.clear()
    keep, plane._obey = plane._obey, lambda _m: None
    press(link)
    spin(1.6)
    note("%s: nothing claimed while nothing is heard" % what,
         not heard("No answer to the"), said[-1:])
    plane._obey = keep
    note("  told as soon as the aircraft is back",
         beats(plane, 2.0, lambda: heard("No answer to the")), said[-1:])
    beats(plane, 1.5)
    note("  and not sent again", len(plane.sent(*types_)) == 1
         and link._goto is None and link._alt_order is None,
         "%d sent" % len(plane.sent(*types_)))
plane = Plane()
link = connect(plane)
keep, plane._obey = plane._obey, lambda _m: None
link.fly_to(40.2, 29.2, 90.0)
spin(1.2)
plane._obey = keep
plane.mode = 15
beats(plane, 1.0)
note("in GUIDED when it is back: it got there, and nothing is said",
     not heard("No answer to the") and link._goto is None, said[-1:])
MavlinkLink.NO_ANSWER_S, MavlinkLink.HEARD_AGAIN_S = 5.0, 1.0
MavlinkLink.MODE_RETRY_FOR_S = 10.0

print("")
print("8. the home after a change")


class Homely(Plane):
    """Takes a new home, and says where it is when asked."""

    home = (40.5, 29.5)
    lose_home = 0

    def _obey(self, msg):
        t = msg.get_type()
        if (t in ("COMMAND_INT", "COMMAND_LONG")
                and msg.command == M.MAV_CMD_DO_SET_HOME):
            self.home = ((msg.x / 1e7, msg.y / 1e7) if t == "COMMAND_INT"
                         else (msg.param5, msg.param6))
            self.say(M.MAVLink_command_ack_message(
                msg.command, M.MAV_RESULT_ACCEPTED))
            return
        super()._obey(msg)
        if (t == "COMMAND_LONG"
                and msg.command == M.MAV_CMD_GET_HOME_POSITION):
            if self.lose_home:
                self.lose_home -= 1
                return
            self.say(M.MAVLink_home_position_message(
                int(self.home[0] * 1e7), int(self.home[1] * 1e7), 100000,
                0, 0, 0, (1, 0, 0, 0), 0, 0, 0))


MavlinkLink.HOME_EVERY_S, MavlinkLink.HOME_FOR_S = 0.3, 2.0
for lost, want in ((0, 1), (2, 3), (99, 0)):
    plane = Homely()
    link = connect(plane)
    spin(3.0, lambda: link._home_lat is not None)
    plane.lose_home = lost
    plane.heard.clear()
    link.set_home(40.7, 29.7, 100.0)

    def asked():
        return len([m for m in plane.sent("COMMAND_LONG")
                    if m.command == M.MAV_CMD_GET_HOME_POSITION])
    if want:
        beats(plane, 3.0, lambda: abs(link._home_lat - 40.7) < 1e-6)
        beats(plane, 0.8)
        note("the answer %s: the new home, asked for %d time%s" % (
            "lost twice" if lost else "not lost", want, "s"[:want - 1]),
            abs(link._home_lat - 40.7) < 1e-6 and asked() == want,
            (link._home_lat, asked()))
    else:
        note("never answered: told, and now asked less often",
             beats(plane, 4.0, lambda: heard("may be the old one"))
             and link._home_until is None, said[-1:])

print("")
print("9. Clear held, with an altitude fence on beside FENCE_ENABLE")
STILL = "FENCE_ENABLE is 0, but the aircraft says a fence is still ON"
for what, kinds, enforced, off in (
        ("altitude and polygon", 5.0, 1, False),
        ("the polygon alone", 4.0, 4, True)):
    plane = Plane(FENCE_TYPE=kinds)
    plane.items[1], plane.enforced = corners(), enforced
    link = connect(plane)
    time.sleep(0.3)
    plane.status(3)
    spin(3.0, lambda: link._fence_word)
    lines.clear()                   # of this press, not of connecting
    w.on_fence_erased()
    done = spin(5.0, lambda: heard("Fence points removed"))
    spin(0.2)
    last = [s for s in said if s.startswith("Fence points removed")][-1:]
    note("%s: the points go, and what is said is so" % what,
         done and not plane.items[1]
         and ("still ON" in last[0]) != off
         and ("geofence OFF" in last[0]) == off, last)
    note("  and FENCE_ENABLE 0 by itself was not called off",
         heard(STILL) and not heard("confirms geofence OFF"),
         [s for s in lines if "still ON" in s or "confirms" in s])
plane = Plane(FENCE_ENABLE=1.0, FENCE_TYPE=5.0)
plane.items[1] = corners()
link = connect(plane)
time.sleep(0.3)
plane.status(3)
spin(3.0, lambda: link._fence_word)
w.on_fence_erased()
spin(5.0, lambda: heard("Fence points removed"))
note("on by FENCE_ENABLE: off is off, as before",
     heard("Fence points removed from the aircraft - geofence OFF")
     and heard("Aircraft confirms geofence OFF") and not heard("still ON")
     and not plane.enforced, said[-1:])

print("")
print("10. Clear held, and silence from the delete on")


class Struck(Plane):
    """Forgets the points, and is not heard after that."""

    def _obey(self, msg):
        if (msg.get_type() == "MISSION_CLEAR_ALL" and msg.mission_type == 1):
            self.items[1] = []
            self.say = lambda _m: None
            return
        super()._obey(msg)


class Stubborn(Plane):
    """Keeps its points, and says so."""

    def _obey(self, msg):
        if (msg.get_type() == "MISSION_CLEAR_ALL" and msg.mission_type == 1):
            self._ack(M.MAV_MISSION_DENIED, 1)
            return
        super()._obey(msg)


MavlinkLink.FENCE_DROP_FOR_S, MavlinkLink.FENCE_DROP_EVERY_S = 1.0, 0.3
for kind, want, never in (
        (Struck, "No answer about the fence points", "still has its"),
        (Stubborn, "The aircraft still has its fence points", "No answer")):
    plane = kind(FENCE_ENABLE=1.0)
    plane.items[1] = corners()
    link = connect(plane)
    link.clear_fence()
    spin(5.0, lambda: heard("Hold Clear again"))
    note("%s: %s" % (kind.__doc__.split(",")[0], want),
         heard(want) and not heard(never), said[-1:])
MavlinkLink.FENCE_DROP_FOR_S, MavlinkLink.FENCE_DROP_EVERY_S = 15.0, 1.5

print("")
print("11. two battery monitors")


def battery(plane, which, state, used):
    plane.say(M.MAVLink_battery_status_message(
        which, 1, 1, 32767, [4000] + [65535] * 9, -1, used, -1, 80, 0, state))


for what, rounds, want in (
        ("no sensor on the first, that one critical: it stays",
         [((0, 3, -1), (1, 1, 100))] * 4, {3}),
        ("the second low: that stays as well",
         [((0, 1, -1), (1, 2, 100))] * 4, {2}),
        ("a sensor on the first: only that one counts, as before",
         [((0, 1, 200), (1, 3, 100))] * 4, {1}),
        ("one battery: as before", [((0, 2, 200),)] * 4, {2})):
    plane = Plane()
    link = connect(plane)
    states = []
    link.battery_state_update.connect(states.append,
                                      Qt.ConnectionType.DirectConnection)
    for one in rounds:
        for reading in one:
            battery(plane, *reading)
    spin(2.0, lambda: len(states) >= 4)
    spin(0.1)
    note(what, len(states) >= 4 and set(states[-3:]) == want, states)
battery(plane, 0, 1, 210)
spin(1.0, lambda: states[-1] == 1)
note("and it goes when the battery says so", states[-1] == 1, states)

print("")
print("12. an aircraft without a position, after another one")


def position(plane, lat, lon, alt=300.0, speed=(0, 0)):
    plane.say(M.MAVLink_global_position_int_message(
        int(time.time() * 1000) % 2 ** 31, int(lat * 1e7), int(lon * 1e7),
        1000000, int(alt * 1000), *speed, 0, 9000))


asked_ground = []
w.terrain_worker.update_telemetry = lambda *a: asked_ground.append(a)
plane = Plane()
connect(plane)
position(plane, 40.66, 30.10, speed=(2000, 1000))
spin(3.0, lambda: w._last_fix and w._last_fix.get("speed"))
fix = dict(w._last_fix)
note("in the air: the ground around it, as before",
     len(asked_ground) == 1 and fix["speed"] > 20.0, fix["speed"])
second = Plane()
connect(second)
asked_ground.clear()
for _ in range(3):
    position(second, 0.0, 0.0, alt=0.0)
# Counting on from there, as it does until its first fix.
position(second, 0.0000022, 0.0000025, alt=0.0)
position(second, 0.00152, 0.00209, alt=0.0)
spin(0.5)
note("the next one, no position yet: not the ground of the one before",
     not asked_ground, asked_ground[:1])
note("and the last known position is as it was",
     w._last_fix == fix, w._last_fix)
position(second, 41.0, 30.0, speed=(1000, 0))
note("its first position: its own ground, and its own place",
     spin(3.0, lambda: asked_ground
          and w._last_fix.get("speed") == 10.0)
     and abs(asked_ground[0][0] - 41.0) < 1e-6
     and abs(w._last_fix["lat"] - 41.0) < 1e-6)
far = []
w.link.home_distance_update.connect(far.append,
                                    Qt.ConnectionType.DirectConnection)
w.link._home_lat, w.link._home_lon = 41.0, 30.01
position(second, 41.0, 30.0)
spin(3.0, lambda: far)
note("home is as far as it is", len(far) == 1 and 800 < far[0] < 880, far)
position(second, 0.0000022, 0.0000025, alt=0.0)     # started again
position(second, 41.0, 30.0)
spin(3.0, lambda: len(far) > 1)
spin(0.3)
note("and not thousands of km while it has no place",
     len(far) == 2 and max(far) < 880, far)
w.telemetry.set_value("dist_home", "--")

print("")
print("13. another ground station, heard by way of the aircraft")


def numbered(who, seq):
    """A heartbeat of this sender with this number."""
    mouth = M.MAVLink(None, srcSystem=who[0], srcComponent=who[1])
    mouth.seq = seq
    kind = (M.MAV_TYPE_FIXED_WING if who[0] == 1 else M.MAV_TYPE_GCS)
    return M.MAVLink(None).parse_buffer(M.MAVLink_heartbeat_message(
        kind, M.MAV_AUTOPILOT_ARDUPILOTMEGA if who[0] == 1
        else M.MAV_AUTOPILOT_INVALID, 81, 12, 4, 3).pack(mouth))[0]


plane = Plane()
link = connect(plane)


def frames(*those):
    before = link._seq.lost
    with plane._ready:
        plane._queue.extend(numbered(*one) for one in those)
        plane._ready.notify()
    spin(2.0, lambda: not plane._queue)
    spin(0.2)
    return link._seq.lost - before


start = plane._mouth.seq
note("one frame in five of it passed on: nothing is lost",
     frames(*[((250, 191), n) for n in range(0, 100, 5)]) == 0)
lost = frames(((1, 1), start), ((1, 1), (start + 4) % 256))
note("the aircraft's own missing ones are, as before", lost == 3, lost)

both = multilink.LinkHealth()
several = MavlinkLink("scripted")
several._vehicle = (1, 1)
conn = types.SimpleNamespace(target_system=1, target_component=1)
one = types.SimpleNamespace(conn=conn, health=both, foreign=None)
several._active_link = types.SimpleNamespace(conn=None)


def through(*those):
    before = both.seq.lost
    for that in those:
        several._rx.put((one, conn, numbered(*that), None, time.time()))
        try:
            several._receive_multi()
        except AttributeError:
            pass        # a stand-in for a link has no more than is counted
    return both.seq.lost - before


note("with several links: the same",
     through(*[((250, 191), n) for n in range(0, 100, 5)]) == 0
     and through(((1, 1), 10), ((1, 1), 14)) == 3, both.seq.lost)


class Unknown:
    """A type pymavlink does not know: no sender, but the frame has one."""

    def __init__(self, seq):
        self._raw = bytes([0xFD, 0, 0, 0, seq, 1, 1, 0, 0, 0])

    def get_msgbuf(self):
        return self._raw


Unknown.__name__ = "MAVLink_unknown"
before = link._seq.lost
last = link._seq.last[(1, 1)]
link._count_sequence(Unknown((last + 1) % 256))
note("a type nobody here knows still takes up its number",
     link._seq.last[(1, 1)] == (last + 1) % 256 and link._seq.lost == before)

print("")
print("14. a reply of GitHub cut off half-way")


class Cut(io.BytesIO):
    def read(self, *_a):
        raise http.client.IncompleteRead(b"{", 500)


urllib.request.urlopen = lambda *_a, **_k: Cut()
told = []
app_main.UpdateDialog = lambda result, *_a: types.SimpleNamespace(
    exec=lambda: told.append(result["error"]))
button = w.connection_panel.update_btn
for press in (1, 2):
    w.on_check_updates()
    note("press %d: the button comes back" % press,
         spin(5.0, lambda: button.isEnabled()
              and button.text() == "Check for Updates"
              and w._update_checker is None)
         and len(told) == press and "Could not reach GitHub" in told[-1],
         (button.text(), told[-1:]))
urllib.request.urlopen = no_network

print("")
print("15. The ON of the fence never answered, then Clear")


class Unheard(Plane):
    """Every "FENCE_ENABLE is 1" of its is lost on the way."""

    def _tell(self, name):
        if name != "FENCE_ENABLE" or not self.params[name]:
            super()._tell(name)


STAYED = "Aircraft confirms geofence OFF - its points are still on the aircraft"
MavlinkLink.FENCE_AFRESH_S = 1.0


def fence_on_unheard(plane):
    """Sent, accepted and switched on, for all this side knows of it."""
    plane.items[1] = corners()
    link = connect(plane)
    w._read_fence, w._fence_points = None, list(BOX)
    link.set_fence_enabled(True)
    time.sleep(0.3)
    plane.status(3)
    spin(3.0, lambda: link._fence_word)
    lines.clear()
    return link


for what, press, want in (("clicked", w.on_fence_cleared, STAYED),
                          ("held", w.on_fence_erased,
                           "Aircraft confirms geofence OFF")):
    plane = Unheard()
    link = fence_on_unheard(plane)
    note("%s: it is on, by its own word alone" % what,
         plane.enforced and link._fence_word
         and link._fence_params["FENCE_ENABLE"] == 0.0)
    press()
    beats(plane, 3.0, lambda: heard("confirms geofence") or heard("still ON"),
          more=(lambda: plane.status(1),))
    beats(plane, 0.5, more=(lambda: plane.status(1),))
    note("  off is off", want in lines and not heard("still ON")
         and not plane.enforced, lines)
    if press == w.on_fence_cleared:
        note("  and so says the map",
             shown("setReadFenceState") == 'setReadFenceState("off");',
             shown("setReadFenceState"))
plane = Unheard()
link = fence_on_unheard(plane)
w.on_fence_cleared()
note("nothing heard of the fence after it: told all the same, once",
     beats(plane, 3.0, lambda: STAYED in lines)
     and not beats(plane, 1.3, lambda: lines.count(STAYED) > 1), lines)
plane = Plane(FENCE_TYPE=5.0)
plane.lose_writes = {"FENCE_ENABLE": 1}     # the ON itself never got there
plane.enforced = 1                          # a switch on the radio, say
link = fence_on_unheard(plane)
plane.params["FENCE_ENABLE"] = 0.0
w.on_fence_cleared()
beats(plane, 3.0, lambda: heard("still ON"), more=(lambda: plane.status(1),))
note("one really on beside FENCE_ENABLE: that is said, and never OFF",
     heard(STILL + " - hold Clear to delete the fence points")
     and not heard("confirms geofence OFF"), lines)
plane = Unheard()
link = fence_on_unheard(plane)
w.on_fence_cleared()
spin(1.0, lambda: getattr(link, "_fence_off_tell_at", None) is not None)
Unheard._tell = Plane._tell
link.set_fence_enabled(True)
beats(plane, 1.6, more=(lambda: plane.status(1),))
note("switched on again meanwhile: ON, and no OFF after it",
     "confirms geofence ON" in "".join(lines)
     and not heard("confirms geofence OFF"), lines)

print("")
print("16. * Connected again in the air, and where home is not answered")
MavlinkLink.HOME_ASK_EVERY_S = 0.3
cell = w.telemetry.labels["dist_home"]
HERE = (40.6, 29.5)


def homes(plane):
    return len([m for m in plane.sent("COMMAND_LONG")
                if m.command == M.MAV_CMD_GET_HOME_POSITION])


plane = Homely()
link = connect(plane)
beats(plane, 3.0, lambda: cell.text() not in ("--", ""),
      more=(lambda: position(plane, *HERE),))
note("a link that answers: the distance, asked for no more than before",
     abs(float(cell.text()) - 11119) < 20 and homes(plane) <= 2,
     (cell.text(), homes(plane)))
beats(plane, 1.0)
note("  nor later", homes(plane) <= 2, homes(plane))
again = Homely()
again.lose_home = 99
link = connect(again)
page.clear()
beats(again, 1.2, more=(lambda: position(again, *HERE),))
note("not answered: no old number in its place", cell.text() == "--",
     cell.text())
note("  and no arrow the old way", str(shown("setHomeBearing")).startswith(
     "setHomeBearing(-1"), shown("setHomeBearing"))
note("  asked again, and not in a rush", 3 <= homes(again) <= 7, homes(again))
again.lose_home = 0
note("answered at last: the distance is there",
     beats(again, 3.0, lambda: cell.text() != "--",
           more=(lambda: position(again, *HERE),))
     and abs(float(cell.text()) - 11119) < 20, cell.text())
count = homes(again)
beats(again, 1.0)
note("  and that was the last time", homes(again) == count,
     (count, homes(again)))


class Homeless(Plane):
    """No position yet, and so no home: it says so when asked."""

    def _obey(self, msg):
        if (msg.get_type() == "COMMAND_LONG"
                and msg.command == M.MAV_CMD_GET_HOME_POSITION):
            self.say(M.MAVLink_command_ack_message(
                msg.command, M.MAV_RESULT_FAILED))
            return
        super()._obey(msg)


plane = Homeless()
plane.armed = False
link = connect(plane)
beats(plane, 1.2)
note("it has none and says so: not asked over and over", homes(plane) == 1,
     homes(plane))

print("")
print("17. * Only the last answer to a mission lost")
step, mavlink_link.MISSION_STEP_TIMEOUT_S = (
    mavlink_link.MISSION_STEP_TIMEOUT_S, 0.8)
for restart, words in ((True, "Try Start Mission again."),
                       (False, "Press Update again.")):
    for stop, want in (
            (None, "Mission not confirmed - the aircraft MAY have it. "),
            (3, "Mission upload timed out - no reply from the vehicle. ")):
        plane = Plane()
        plane.stop_asking_at = stop
        link = connect(plane)
        ack, answers = plane._ack, []
        plane._ack = lambda *a: answers.append(a) or (
            len(answers) == 1 and ack(*a))
        link.upload_and_start_mission(ROUTE, 100.0, restart=restart)
        beats(plane, 4.0, lambda: heard("not confirmed")
              or heard("timed out"))
        note("%s, %s" % (words.split(" again")[0], "all sent" if stop is None
                         else "half sent"),
             want + words in said and link._mission_state is None
             and (len(plane.items[0]) == 7) == (stop is None), said[-1:])
mavlink_link.MISSION_STEP_TIMEOUT_S = step

print("")
print("18. Done on a fence that is stored and off")
MavlinkLink.PLAN_READ_EVERY_S = 0.1
MavlinkLink.FENCE_CONFIRM_S = 0.6
MavlinkLink.LIMITS_EVERY_S = 0.4
MavlinkLink.FENCE_ENFORCE_EVERY_S = 0.2
ON_IT_IS = "Aircraft confirms geofence ON"
NOT_ON = "The geofence was NOT switched on (%s). Press Done again."
FINE = [(a + 0.000000043, b + 0.000000043) for a, b in BOX]
WRITES = ("PARAM_SET", "MISSION_CLEAR_ALL", "MISSION_COUNT",
          "MISSION_ITEM_INT", "MISSION_ITEM", "COMMAND_LONG", "SET_MODE")


def told(plane):
    """All it was sent that can change anything. Where home is, is asked
    until it is known, and this plane never says."""
    return [(m.param_id, m.param_value) if m.get_type() == "PARAM_SET"
            else (m.command, m.param1) if m.get_type() == "COMMAND_LONG"
            else m.get_type() for m in plane.sent(*WRITES)
            if getattr(m, "command", 0) != M.MAV_CMD_GET_HOME_POSITION]


ON = [("FENCE_TYPE", 4.0), ("FENCE_ACTION", 1.0), ("FENCE_ENABLE", 1.0)]


def state():
    """What is said on the map of the fence."""
    return (shown("setReadFenceState") or "").split('"')[1:2]


def states():
    said_, out = [s for s in page if s.startswith("setReadFenceState")], []
    for s in said_:
        if s.split('"')[1] not in out[-1:]:
            out.append(s.split('"')[1])
    return out


def cleared(plane, points=BOX):
    """Drawn, sent, on, and Clear clicked once: stored, and off."""
    link = connect(plane)
    w.on_fence_requested(points)
    spin(4.0, lambda: heard(ON_IT_IS))
    w.on_fence_cleared()
    spin(3.0, lambda: STAYED in said and state() == ["off"])
    assert state() == ["off"] and not plane.enforced, (state(), said[-3:])
    plane.heard.clear()
    lines.clear()
    page.clear()
    return link


def done():
    """The click, as it comes from the page."""
    w.map_view._bridge.fenceOnAgain()


plane = Plane()
link = cleared(plane, FINE)
done()
note("the same fence, on again", spin(4.0, lambda: ON_IT_IS in lines)
     and plane.enforced == 4 and state() == ["on"], (lines, state()))
note("  sent for it: what Done sends, and no points", told(plane) == ON,
     told(plane))
note("  the points are as they were", len(plane.items[1]) == 4)
note("  waiting until the aircraft has said so", states() == ["waiting", "on"],
     states())
note("  and the mission is held against it again", w._fence_points == FINE)
note("  not a word of OFF on the way", not heard("geofence OFF"), lines)
w.on_fence_cleared()
note("Clear, and Done once more", spin(3.0, lambda: state() == ["off"])
     and (done() or spin(4.0, lambda: state() == ["on"]))
     and plane.enforced == 4, state())
plane.heard.clear()
done()
beats(plane, 0.5)
note("Done with the fence on: nothing goes out", told(plane) == []
     and state() == ["on"], told(plane))

plane = Plane()
cleared(plane)
done()
done()
spin(4.0, lambda: state() == ["on"])
beats(plane, 0.5)
note("clicked twice: once", told(plane) == ON, told(plane))

OTHERS = [(a + 1.0, b) for a, b in BOX]
plane = Plane()
cleared(plane)
plane.items[1] = corners(OTHERS)
done()
note("another fence is aboard: not switched on, and said",
     spin(4.0, lambda: heard("has another geofence")) and told(plane) == []
     and not plane.enforced, (lines, told(plane)))
note("  and that one is on the map, as off", state() == ["off"]
     and "41.1" in (shown("showReadFence") or ""), shown("showReadFence"))
done()
note("  looked at, and Done again: on", spin(4.0, lambda: state() == ["on"])
     and plane.enforced == 4 and told(plane) == ON, told(plane))
plane = Plane()
cleared(plane)
plane.items[1] = []
done()
note("none is aboard any more: nothing sent, none on the map",
     spin(4.0, lambda: heard("no fence points any more"))
     and told(plane) == [] and shown("showReadFence") == "showReadFence([]);",
     (lines, told(plane)))

cleared(Plane())
other = Plane()                         # connected to the next aircraft
other.items[1] = corners(OTHERS)
connect(other)
spin(3.0, lambda: state() == ["off"])
other.heard.clear()
done()
note("another aircraft, with a fence of its own: not switched on",
     spin(4.0, lambda: heard("has another geofence")) and told(other) == []
     and not other.enforced, (lines, told(other)))

plane = Plane()
cleared(plane)
plane.lose_next["MISSION_REQUEST_LIST"] = 99
done()
note("no answer: not switched on, and said",
     beats(plane, 5.0, lambda: NOT_ON % "no answer about its points" in lines)
     and told(plane) == [] and state() == ["off"], (lines, state()))
plane.lose_next.clear()
done()
note("  and Done again: on", spin(4.0, lambda: state() == ["on"]))
plane = Plane()
cleared(plane)
plane.lose_next.update(MISSION_REQUEST_LIST=1, MISSION_REQUEST_INT=2)
done()
note("some of it lost: asked for again, and on",
     beats(plane, 5.0, lambda: state() == ["on"]) and told(plane) == ON,
     (state(), told(plane)))
plane = Plane()
cleared(plane)
plane.items[1] = corners()[:3] + corners(OTHERS)[3:]
plane.lose_next["MISSION_REQUEST_INT"] = 3
done()
note("one corner of the four is another: not switched on",
     beats(plane, 5.0, lambda: heard("has another geofence"))
     and told(plane) == [] and not plane.enforced, (lines, told(plane)))
MANY = [(40.0 + i / 100.0, 29.0 + (i % 2) / 100.0) for i in range(11)]
plane = Plane()
cleared(plane, MANY)
plane.lose_next["MISSION_REQUEST_INT"] = 5
done()
note("eleven corners, five of the asks lost: on",
     beats(plane, 5.0, lambda: state() == ["on"]) and told(plane) == ON
     and len(plane.items[1]) == 11, (state(), told(plane)))
plane = Plane(FENCE_TYPE=5.0)           # an altitude fence beside it
link = cleared(plane)
link._fence_params.pop("FENCE_TYPE")    # and that was not heard
page.clear()
done()
note("FENCE_TYPE not known: asked first, and the altitude fence stays in it",
     beats(plane, 5.0, lambda: state() == ["on"]) and plane.enforced == 5
     and told(plane) == [("FENCE_TYPE", 5.0)] + ON[1:]
     and states() == ["waiting", "on"], (states(), told(plane)))

plane = Plane()
cleared(plane)
plane.lose_writes["FENCE_ENABLE"] = 1
done()
note("the ON itself lost: said, and never shown as on",
     beats(plane, 5.0, lambda: state() == ["off"])
     and heard("did not confirm the fence setting") and not plane.enforced
     and states() == ["waiting", "unknown", "off"], (states(), lines))
done()
note("  and Done again: on", spin(4.0, lambda: state() == ["on"])
     and plane.enforced == 4, state())


class Mute(Plane):
    """What it says of FENCE_ENABLE is lost, that many times."""

    mute = 0

    def _tell(self, name):
        if name == "FENCE_ENABLE" and self.mute:
            self.mute -= 1
            return
        super()._tell(name)


def on_unheard(plane, times):
    link = cleared(plane)
    write = plane._obey

    def obey(msg):
        if msg.get_type() == "PARAM_SET" and msg.param_id == "FENCE_ENABLE":
            plane.mute = times
        write(msg)
    plane._obey = obey
    return link


plane = Mute()
on_unheard(plane, 1)
done()
note("it is on, and only its answer lost: asked, and shown as on",
     beats(plane, 5.0, lambda: state() == ["on"]) and plane.enforced == 4
     and states() == ["waiting", "unknown", "on"] and told(plane) == ON,
     (states(), told(plane)))
plane = Mute()
on_unheard(plane, 99)
done()
beats(plane, 4.0)
note("never answered: neither on nor off is said of it",
     states() == ["waiting", "unknown"]
     and not heard("confirms geofence"), (states(), lines))
w.on_fence_cleared()
plane.mute = 0
plane._tell("FENCE_ENABLE")
note("  Clear: off, when it is heard", spin(3.0, lambda: state() == ["off"])
     and not plane.enforced and STAYED in lines, (state(), lines))
plane = Mute()
on_unheard(plane, 9)
done()
note("  nine answers lost, one after the other: asked on, and on",
     beats(plane, 8.0, lambda: state() == ["on"])
     and states() == ["waiting", "unknown", "on"], (states(), plane.mute))
plane = Mute()
on_unheard(plane, 99)
done()
beats(plane, 3.0, lambda: state() == ["unknown"])
lines.clear()
plane.lose_writes["FENCE_ENABLE"] = 1
w.on_fence_cleared()
beats(plane, 4.0, lambda: heard("did not confirm the fence setting"))
plane.mute = 0
note("  and Clear lost after that: asked on, and on, as it still is",
     beats(plane, 4.0, lambda: state() == ["on"]) and plane.enforced == 4
     and "off" not in states(), (states(), lines))

plane = Plane()
link = cleared(plane)
plane.lose_writes["FENCE_ENABLE"] = 1
done()
spin(3.0, lambda: ("FENCE_ENABLE", 1.0) in told(plane)
     or plane.lose_writes["FENCE_ENABLE"] == 0)
plane._tell("FENCE_ENABLE")             # a 0 of before, late
note("an old OFF heard after the ON was sent: still waited for",
     not beats(plane, 0.4, lambda: state() != ["waiting"]), states())
note("  and still said that it was not answered",
     beats(plane, 4.0, lambda: state() == ["off"])
     and heard("did not confirm the fence setting"), (state(), lines))

plane = Plane()
cleared(plane)
plane.lose_next["MISSION_REQUEST_LIST"] = 99
done()
spin(1.0, lambda: state() == ["waiting"])
w.on_fence_cleared()
plane.lose_next.clear()
beats(plane, 1.0)
note("Clear while it is being looked at: it stays off",
     not plane.enforced and told(plane) == [("FENCE_ENABLE", 0.0)]
     and state() == ["off"] and not heard("NOT switched on"),
     (told(plane), state(), lines))
plane = Plane()
link = cleared(plane)
plane.lose_next["MISSION_REQUEST_LIST"] = 99
done()
spin(1.0, lambda: state() == ["waiting"])
link.upload_and_start_mission(ROUTE, 100.0)
plane.lose_next.clear()
note("Start Mission meanwhile: said that the fence is not on",
     spin(2.0, lambda: heard("something else was sent meanwhile"))
     and state() == ["off"]
     and beats(plane, 4.0, lambda: heard("Mission uploaded"))
     and not plane.enforced, (state(), lines))

plane = Plane()
cleared(plane)
plane.lose_next["MISSION_REQUEST_LIST"] = 99
done()
spin(1.0, lambda: state() == ["waiting"])
w.on_fence_requested(OTHERS)
note("a new one drawn and sent meanwhile: that one, and nothing of the old",
     spin(4.0, lambda: heard(ON_IT_IS)) and not heard("NOT switched on")
     and plane.enforced == 4 and w._fence_points == OTHERS
     and w._fence_again is None, lines)
plane = Plane()
link = cleared(plane)
link._ask_after_fence_again(time.time())
note("Clear just as the time for an answer runs out: the ON is not wanted",
     link._fence_asked_until is None
     and link._fence_params.get("FENCE_ENABLE") == 0.0)

plane = Plane(FENCE_ENABLE=1.0)
plane.items[1] = corners()
MavlinkLink.FENCE_WORD_AFTER_S, after = 0.0, MavlinkLink.FENCE_WORD_AFTER_S
link = connect(plane)
link.read_plan()
spin(4.0, lambda: heard("Read from the aircraft"))
plane.enforced = 0                      # by a switch, FENCE_ENABLE left at 1
plane.status(3)
spin(3.0, lambda: state() == ["off"])
plane.heard.clear()
page.clear()
done()
note("off by a switch, with FENCE_ENABLE at 1: on by the command for it",
     beats(plane, 5.0, lambda: state() == ["on"]) and plane.enforced == 4
     and "off" not in states()
     and told(plane) == ON + [(M.MAV_CMD_DO_FENCE_ENABLE, 1.0)],
     (states(), told(plane)))


def by_switch(**params):
    """Read, and shown as off: FENCE_ENABLE is 1, a switch has it off."""
    plane = Plane(FENCE_ENABLE=1.0, **params)
    plane.items[1] = corners()
    link = connect(plane)
    link.read_plan()
    spin(4.0, lambda: heard("Read from the aircraft"))
    plane.enforced = 0
    plane.status(3)
    spin(3.0, lambda: state() == ["off"])
    assert state() == ["off"], state()
    plane.heard.clear()
    lines.clear()
    page.clear()
    return plane, link


def other_off(plane):
    """Another ground station switches it off."""
    plane.params["FENCE_ENABLE"], plane.enforced = 0.0, 0
    plane._tell("FENCE_ENABLE")


every, MavlinkLink.FENCE_ENFORCE_EVERY_S = (
    MavlinkLink.FENCE_ENFORCE_EVERY_S, 0.4)
STATUS = (lambda: plane.status(1),)
plane, link = by_switch()
plane.lose_next["COMMAND_LONG"] = 2
done()
spin(3.0, lambda: ("FENCE_ENABLE", 1.0) in told(plane)
     and not link.fence_on_awaited())
other_off(plane)
note("  switched off by another before that command got there: off, at once",
     spin(1.0, lambda: state() == ["off"]) and "on" not in states()
     and heard("confirms geofence OFF"), (states(), lines))
plane, link = by_switch()
plane.lose_next["COMMAND_LONG"] = 99
done()
note("  the command never gets there: said, and off as the aircraft says",
     beats(plane, 6.0, lambda: state() == ["off"], more=STATUS)
     and states() == ["waiting", "unknown", "off"]
     and heard("did not confirm the polygon fence"), (states(), lines))
plane.lose_next.clear()
done()
note("  and Done again: on", beats(plane, 5.0, lambda: state() == ["on"])
     and plane.enforced == 4, states())
plane, link = by_switch()
say, obey, deaf = plane.say, plane._obey, []


def obeys_unheard(message):
    if message.get_type() == "PARAM_SET":
        deaf.append(1)
    obey(message)


plane.say = lambda message: None if deaf else say(message)
plane._obey = obeys_unheard
done()
spin(6.0, lambda: heard("did not confirm the polygon fence"))
quiet = states()
plane.say, plane._obey = say, obey
link.read_plan()
note("  on, and nothing heard of it: not known, and Read ends that",
     quiet == ["waiting", "unknown"] and plane.enforced == 4
     and beats(plane, 6.0, lambda: state() == ["on"], more=STATUS)
     and w._fence_points, (states(), lines))
plane, link = by_switch()
link._fence_params.pop("FENCE_TYPE")
done()
note("  FENCE_TYPE not known then: not on before the aircraft says so",
     beats(plane, 5.0, lambda: state() == ["on"]) and plane.enforced == 4
     and states() == ["waiting", "on"]
     and (M.MAV_CMD_DO_FENCE_ENABLE, 1.0) in told(plane),
     (states(), told(plane)))
MavlinkLink.FENCE_ENFORCE_EVERY_S = every
MavlinkLink.FENCE_WORD_AFTER_S = after

plane = Plane()
cleared(plane)
plane.lose_next["MISSION_REQUEST_LIST"] = 99
done()
spin(1.0, lambda: state() == ["waiting"])
w.on_disconnect_requested()
note("disconnected meanwhile: it is not known, and nothing is waited for",
     state() == ["unknown"] and w._fence_again is None, state())
connect(plane)
note("  connected again: off, as it is", spin(3.0, lambda: state() == ["off"]),
     state())

print("")
print("19. A drawn fence that is on, switched off from elsewhere")
MavlinkLink.FENCE_WORD_AFTER_S = 0.0


def drawn():
    plane = Plane()
    connect(plane)
    w.on_fence_requested(BOX)
    spin(4.0, lambda: heard(ON_IT_IS))
    beats(plane, 0.5, more=(lambda: plane.status(1),))
    plane.heard.clear()
    lines.clear()
    page.clear()
    return plane


STATUS = (lambda: plane.status(1),)
plane = drawn()
plane.enforced = 0
note("by a switch, FENCE_ENABLE left at 1: off on the map, nothing sent",
     beats(plane, 3.0, lambda: state() == ["off"], more=STATUS)
     and told(plane) == [], (state(), page[-2:], told(plane)))
done()
note("  Done: that one on again",
     beats(plane, 5.0, lambda: state() == ["on"], more=STATUS)
     and plane.enforced == 4 and w._fence_points == BOX,
     (states(), told(plane)))
plane = drawn()
other_off(plane)
note("FENCE_ENABLE to 0 by another ground station: off on the map",
     beats(plane, 3.0, lambda: state() == ["off"], more=STATUS)
     and told(plane) == [], (state(), page[-2:], told(plane)))
plane.params["FENCE_ENABLE"], plane.enforced = 1.0, 4
plane._tell("FENCE_ENABLE")
note("  and to 1 by it: on, and the mission is held against it again",
     beats(plane, 3.0, lambda: state() == ["on"], more=STATUS)
     and w._fence_points == BOX, state())
plane = Plane()
connect(plane)
page.clear()
plane.lose_writes["FENCE_ENABLE"] = 1
w.on_fence_requested(BOX)
spin(3.0, lambda: heard("Fence ON requested"))
plane._tell("FENCE_ENABLE")
beats(plane, 0.6)
note("just sent, and an OFF of before the ON: still being sent",
     shown("setFenceArmed") == "setFenceArmed(false);" and state() == []
     and w._read_fence is None, page[-2:])
plane = drawn()
plane.lose_next["MISSION_COUNT"] = 99
w.on_fence_requested(OTHERS)
spin(0.2)
other_off(plane)
beats(plane, 0.6)
note("off while another one is being sent: not called stored",
     state() == [] and w._read_fence is None, page[-2:])

w.on_disconnect_requested()
print("")
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
else:
    print("all passed")
sys.stdout.flush()
if sys.platform == "win32":
    # At once. With os._exit one run in sixteen crashed after all was done,
    # threads of Qt's being at work still.
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1),
                                            1 if fails else 0)
os._exit(1 if fails else 0)
