"""Missions and fences reach the aircraft whole, and only as they were asked for.

From the review of V2.5.4 (2026-12-26). The real MavlinkLink runs its real
loop against tests/scripted_plane.py, which answers as ArduPlane does. Each
numbered part failed on V2.5.4:

1. Change Altitude during an upload was taken for the end of it, and AUTO
   started on the waypoints that had arrived.
2. Update outside AUTO cleared the mission first, and the aircraft forgot
   which waypoint it had reached.
3. Clear held during a fence upload left the next mission to be sent as a
   fence.
4. A fence cleared on the map while on its way was switched on anyway.
5. A second fence drawn during an upload was drawn as the one accepted.
6. A polygon added to an altitude fence already on was never enforced.
7. A setting lost on connecting stayed lost: no battery reserve.
8. A second battery's figures were read as the first one's.
9. Cancel during a parameter read asked for the whole list again.

And these on V2.5.5:

10. The last waypoint lost in the moment Change Altitude was pressed never
    reached the aircraft: its answer ends the upload, and the aircraft asking
    for the waypoint again was not heard.
11. A waypoint asked for twice and sent twice ended the upload: the aircraft
    drops the spare, and says so.
12. "Cleared onboard mission" was said whatever the aircraft answered, and
    when it did not answer at all.
13. The one write that adds the polygon to FENCE_TYPE lost: the fence was
    shown as armed, and the aircraft ignored its corners.
14. A Start Mission that failed left nothing to press but Update.

And these are what the first fixes of 10 to 14 got wrong, found by a second
reader before they were released. V2.5.5 had them right, but for the two
marked *:

15. AUTO waited, to be sure of the mission, and then undid an RTL chosen in
    the meantime. It does not wait.
16. The spare of the last waypoint, or of any other, was taken for a refusal:
    of the mission, or of a Clear. * Change Altitude's answer was taken for
    that of a Clear which never arrived.
17. A fence cleared again at once, or switched off in the parameter window,
    came back on. * And one confirmed late was
    shown as armed without its polygon.

And one the user decided, 2026-12-26:

18. RTL pressed while Start Mission is uploading was undone by the AUTO at the
    end of it. RTL wins; nothing else about the start of a mission changes.

And one the user asked for after flying V2.6.1, 2026-12-28:

19. Clear on the map switched the fence off and left its points stored in the
    aircraft, where any other ground station went on showing them. They go as
    well - and nothing else does: not the mission, not a fence drawn since,
    and nothing on an aircraft that has one list for both.
20. "The aircraft does NOT have this fence" was said, and drawn on the map,
    when only its last answer was lost: then it has the fence, in force if one
    was on before. (A corner sent twice it takes, and then refuses: checked
    against ArduPlane SITL.) V2.5.4 said it as well.

And from the check of missions and fences the user asked for, 2026-12-28,
each of them seen on ArduPlane SITL first. V2.5.4 had 21 to 24 as well:

21. Update from LOITER lost the aircraft's place after all, when the mission
    had gone up on the ground: arming sets home again, and home was compared
    with the waypoints.
22. "Armed - RTL on breach" was said of a fence the aircraft flies straight
    through: the write of FENCE_ACTION lost, or the fence switched off by
    MAV_CMD_DO_FENCE_ENABLE, which leaves FENCE_ENABLE at 1.
23. The upload's own late answer was taken for that of the Clear which stopped
    it, the clear itself lost: "Cleared", with the new mission aboard.
24. Disconnect in the middle of a fence upload: connected again, the old fence
    was shown as armed, and the aircraft had none.
25. "Mission upload failed" of a mission the aircraft has: its answer lost,
    and the last waypoint sent twice.
26. Disarmed, Start Mission only saves the waypoints and Clear only deletes
    them, and no mode is sent. Armed, both are as they were. The user's wish,
    2026-12-28. ArduPlane in AUTO on the ground goes to RTL by itself when its
    mission is cleared (SITL), so there an upload does without the clear.

And the user's wish of 2026-12-28:

27. Clear of the geofence, clicked, only switches the fence off: its points
    stay on the aircraft, and it stays on the map, as OFF. Held for 3 s, they
    are deleted as well.
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QApplication

import main as app_main
import mavlink_link
from mavlink_link import MavlinkLink
from scripted_plane import AUTO, LOITER, M, POLYGON, Plane

app = QCoreApplication.instance() or QApplication(sys.argv)
fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""))
    if not ok:
        fails.append(name)


# Seconds between asking again; short here, so that a check takes moments.
MavlinkLink.LIMITS_EVERY_S = 0.3
MavlinkLink.FENCE_ENFORCE_EVERY_S = 0.3


ACCEPTED, ERROR = M.MAV_MISSION_ACCEPTED, M.MAV_MISSION_ERROR


class Held:
    """The aircraft's answers of these types, kept back until let go."""

    def __init__(self, plane, *types):
        self.plane, self.types, self.kept = plane, types, []
        self.say, plane.say = plane.say, self.hold

    def hold(self, msg):
        if msg.get_type() in self.types:
            self.kept.append(msg)
        else:
            self.say(msg)

    def let_go(self):
        self.plane.say = self.say
        for msg in self.kept:
            self.say(msg)


class Link:
    """A real link, connected to a scripted aircraft."""

    def __init__(self, plane):
        self.plane = plane
        mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
        self.link = MavlinkLink("scripted")
        self.said, self.fence, self.fence_on = [], [], []
        self.limits, self.power, self.missions = [], [], []
        direct = Qt.ConnectionType.DirectConnection
        for signal, act in (
                (self.link.command_feedback, self.said.append),
                (self.link.fence_uploaded, lambda: self.fence.append("ok")),
                (self.link.fence_failed, self.fence.append),
                (self.link.fence_enabled_update, self.fence_on.append),
                (self.link.battery_limits_update,
                 lambda *a: self.limits.append(a)),
                (self.link.battery_power_update,
                 lambda *a: self.power.append(a)),
                (self.link.mission_uploaded,
                 lambda: self.missions.append("ok"))):
            signal.connect(act, direct)
        self.link.start()
        self.wait(lambda: self.link._batt_params
                  and "FENCE_TYPE" in self.link._fence_params)
        plane.report()
        self.wait(lambda: self.link._was_armed == plane.armed
                  and self.link._vehicle_mode)

    def wait(self, ready, seconds=5.0):
        """True once ready() is, watched rather than slept through."""
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return True
            time.sleep(0.01)
        return bool(ready())

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.link.stop()


ROUTE = [(40.0 + i / 100.0, 29.0, 100.0) for i in range(1, 7)]
BOX = [(40.0, 29.0), (40.1, 29.0), (40.1, 29.1), (40.0, 29.1)]


print("")
print("1. Change Altitude in the middle of an upload")
with Link(Plane()) as it:
    it.plane.stop_asking_at = 3
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 3)
    it.link.change_altitude(80.0)
    it.wait(lambda: it.plane.sent("MISSION_ITEM"))
    time.sleep(0.2)
    note("its answer is not taken for the end of the upload",
         not it.missions and it.plane.mode != AUTO, it.said[-1])
    it.plane.carry_on()
    note("the whole mission arrives, and only then AUTO starts",
         it.wait(lambda: it.plane.mode == AUTO)
         and len(it.plane.items[0]) == 7 and it.missions == ["ok"],
         "%d items" % len(it.plane.items[0]))

print("")
print("2. Update, and the aircraft's place in the mission")
for what, mode, armed, place, clears in (
        ("flying in LOITER: the place is kept", LOITER, True, 4, 0),
        ("flying in AUTO: as before, cleared and refused", AUTO, True, 4, 1),
        ("on the ground in AUTO: stays in it, begins at the start",
         AUTO, False, 1, 0)):
    with Link(Plane()) as it:
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: it.missions)
        it.wait(lambda: it.link._vehicle_mode == "AUTO")
        it.plane.place = 4
        it.plane.report(mode=mode, armed=armed)
        it.wait(lambda: it.link._was_armed == armed and it.link._vehicle_mode
                == {AUTO: "AUTO", LOITER: "LOITER"}[mode])
        it.plane.heard.clear()
        new = [(a, b, 150.0) for a, b, _c in ROUTE]
        it.link.upload_and_start_mission(new, 100.0, restart=False)
        it.wait(lambda: len(it.missions) == 2)
        note(what, it.plane.place == place
             and len(it.plane.sent("MISSION_CLEAR_ALL")) == clears,
             "waypoint %d, %d clears" % (it.plane.place, len(
                 it.plane.sent("MISSION_CLEAR_ALL"))))
        note("  and the new altitudes are there",
             [round(m.z) for m in it.plane.items[0]] == [0] + [150] * 6
             and it.plane.mode == mode)

with Link(Plane()) as it:
    # Start Mission got no further than the first item - and this aircraft
    # still remembers the place it had reached in the mission before.
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.missions)
    it.wait(lambda: it.link._vehicle_mode == "AUTO")
    it.plane.report(mode=LOITER)
    it.wait(lambda: it.link._vehicle_mode == "LOITER")
    it.plane.stop_asking_at = 1
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.plane.coming and it.plane.coming[2])
    it.link._mission_deadline = 0.0
    it.wait(lambda: it.link._mission_state is None)
    it.plane.stop_asking_at, it.plane.place = None, 4
    it.link.upload_and_start_mission(ROUTE, 100.0, restart=False)
    it.wait(lambda: len(it.missions) == 2)
    note("a mission it never accepted: as before, begins at the start",
         it.plane.place == 0 and len(it.plane.items[0]) == 7, it.plane.place)

with Link(Plane()) as it:
    # Another mission, its Start refused because a fence was still going up,
    # so that Update is what sends it.
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.missions)
    it.wait(lambda: it.link._vehicle_mode == "AUTO")
    it.plane.report(mode=LOITER)
    it.wait(lambda: it.link._vehicle_mode == "LOITER")
    it.plane.place, it.plane.stop_asking_at = 4, 2
    it.link.upload_fence(BOX)
    other = [(a + 1.0, b, c) for a, b, c in ROUTE]
    it.link.upload_and_start_mission(other, 100.0)
    it.wait(lambda: it.plane.coming and len(it.plane.coming[2]) == 2)
    it.plane.carry_on()
    it.wait(lambda: it.fence)
    it.wait(lambda: it.link._mission_state is None)
    it.link.upload_and_start_mission(other, 100.0, restart=False)
    it.wait(lambda: len(it.missions) == 2)
    note("another mission: as before, begins at the start",
         it.plane.place == 0 and "An upload is already in progress" in
         " ".join(it.said).replace("A mission upload", "An upload"),
         it.plane.place)

with Link(Plane()) as it:
    # Landed in AUTO, where the aircraft keeps the place, and armed again.
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.missions)
    it.wait(lambda: it.link._vehicle_mode == "AUTO")
    it.plane.place = 6
    it.plane.report(armed=False)
    it.wait(lambda: not it.link._was_armed)
    it.plane.report(mode=LOITER, armed=True)
    it.wait(lambda: it.link._was_armed
            and it.link._vehicle_mode == "LOITER")
    it.link.upload_and_start_mission(ROUTE, 100.0, restart=False)
    it.wait(lambda: len(it.missions) == 2)
    note("the next flight: as before, begins at the start",
         it.plane.place == 0, it.plane.place)
    it.plane.place = 3
    it.link.upload_and_start_mission(ROUTE, 100.0, restart=False)
    it.wait(lambda: len(it.missions) == 3)
    note("  and from then on the place is kept again",
         it.plane.place == 3, it.plane.place)

print("")
print("3. Clear held while a fence is on its way, then a mission")
with Link(Plane()) as it:
    it.plane.stop_asking_at = 2
    it.link.upload_fence(BOX)
    it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 2)
    it.link.clear_mission()
    note("the map is told the fence did not get there",
         it.fence and it.fence != ["ok"], it.fence)
    it.wait(lambda: "Cleared onboard mission" in it.said)
    it.plane.stop_asking_at = None
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.plane.items[0] or it.plane.items[1])
    note("the mission arrives as a mission, not as a fence",
         len(it.plane.items[0]) == 7 and not it.plane.items[1],
         "%d mission items, %d fence corners" % (
             len(it.plane.items[0]), len(it.plane.items[1])))


class Map:
    """What is drawn as the aircraft's fence, and what is said on it."""

    def __init__(self):
        self.accepted = []
        self.fence, self.state = None, None

    def set_fence_armed(self, on):
        self.state = "armed" if on else "sending"

    def set_fence_accepted(self, points):
        self.accepted.append(list(points))
        self.fence = [("in", list(points), 0.0)]

    def show_read_fence(self, zones):
        self.fence = zones

    def set_read_fence_state(self, state):
        self.state = state

    def set_fence_failed(self, reason, wiped=False, unsure=False):
        self.state = "the drawing failed" if self.fence is None else "failed"

    def take_fence_off(self):
        self.fence = self.state = None


def window_for(it):
    """The window's own fence handlers, on this link."""
    w = type("Window", (), {})()
    w._pending_fence, w._fence_points = [], []
    w._read_fence, w._fence_clicked, w._fence_again = None, False, None
    w._fence_lost = False
    w.link, w.told = it.link, []
    w.on_command_feedback = w.told.append
    w._recheck_fence_containment = lambda: None
    w.map_view = Map()
    w._require_link = lambda: it.link
    for name in ("on_fence_requested", "on_fence_cleared", "on_fence_erased",
                 "_fence_off_the_map", "on_fence_enabled",
                 "_show_read_fence_state", "on_fence_failed",
                 "on_fence_uploaded"):
        setattr(w, name, getattr(app_main.MainWindow, name).__get__(w))
    return w


print("")
print("4. a fence cleared on the map while it is on its way")
with Link(Plane()) as it:
    window = window_for(it)
    it.plane.stop_asking_at = 2
    window.on_fence_requested(BOX)
    it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 2)
    window.on_fence_cleared()
    it.plane.carry_on()
    time.sleep(0.4)
    if it.fence:
        window.on_fence_uploaded()
        time.sleep(0.2)
    note("it is not finished and not switched on",
         it.fence == [] and it.plane.params["FENCE_ENABLE"] == 0.0,
         "FENCE_ENABLE %g" % it.plane.params["FENCE_ENABLE"])
with Link(Plane()) as it:
    # The acknowledgement crossing the click: already on its way to the
    # window when Clear is pressed.
    window = window_for(it)
    window.on_fence_requested(BOX)
    it.wait(lambda: it.fence)
    window.on_fence_cleared()
    window.on_fence_uploaded()
    time.sleep(0.2)
    note("nor when it was accepted just before",
         it.plane.params["FENCE_ENABLE"] == 0.0 and not window.map_view.accepted)
    window.on_fence_requested(BOX)
    it.wait(lambda: len(it.fence) == 2)
    window.on_fence_uploaded()
    note("and a fence drawn after that works as ever",
         it.wait(lambda: it.plane.enforced == POLYGON
                 and it.fence_on[-1:] == [True])
         and window.map_view.accepted == [BOX])

for what, lost, wiped in (("the clear and all", 0, False),
                          ("only the corners", 2, True)):
    with Link(Plane()) as it:
        if lost:
            it.plane.stop_asking_at = lost
        else:
            it.plane._obey = lambda _msg: None
        it.link._fence_retry_left = 0
        it.link.upload_fence(BOX)
        it.link._fence_retry_left = 0
        it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == lost
                and it.plane.sent("MISSION_CLEAR_ALL"))
        it.link._mission_deadline = 0.0
        it.wait(lambda: it.fence)
        note("%s lost: the aircraft has %s fence" % (
            what, "certainly no" if wiped else "perhaps still its old"),
            it.fence and it.link.fence_wiped is wiped, it.fence)

print("")
print("5. a second fence drawn while the first is on its way")
with Link(Plane()) as it:
    window = window_for(it)
    it.plane.stop_asking_at = 2
    window.on_fence_requested(BOX)
    it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 2)
    window.on_fence_requested([(41.0, 30.0), (41.1, 30.0), (41.1, 30.1)])
    note("it is refused, as before",
         "An upload is already in progress" in it.said)
    it.plane.carry_on()
    it.wait(lambda: it.fence)
    window.on_fence_uploaded()
    note("what is drawn is what the aircraft has",
         window.map_view.accepted == [BOX] and window._fence_points == BOX,
         window.map_view.accepted)

print("")
print("6. a polygon, with an altitude fence already on")


def fence(plane):
    with Link(plane) as it:
        window = window_for(it)
        window.on_fence_requested(BOX)
        it.wait(lambda: it.fence)
        it.fence_on.clear()
        window.on_fence_uploaded()
        it.wait(lambda: it.fence_on, 3.0)
        time.sleep(0.2)
        commands = [m for m in plane.sent("COMMAND_LONG")
                    if m.command == M.MAV_CMD_DO_FENCE_ENABLE]
        return it, commands


it, asked = fence(Plane(FENCE_ENABLE=1.0, FENCE_TYPE=1.0))
note("both are enforced", it.plane.enforced == 1 | POLYGON, it.plane.enforced)
note("and the map hears it is on", it.fence_on[-1:] == [True], it.fence_on)
note("the fence was never switched off on the way",
     not [m for m in it.plane.sent("PARAM_SET")
          if m.param_id == "FENCE_ENABLE" and not m.param_value])
it, asked = fence(Plane(FENCE_ENABLE=0.0, FENCE_TYPE=1.0))
note("fence off before: as it was, no extra command",
     it.plane.enforced == 1 | POLYGON and not asked
     and it.fence_on[-1:] == [True], "%d commands" % len(asked))
it, asked = fence(Plane(FENCE_ENABLE=1.0, FENCE_TYPE=5.0))
note("a polygon already on, replaced: as it was, no extra command",
     it.plane.enforced == 1 | POLYGON and not asked
     and it.fence_on[-1:] == [True], "%d commands" % len(asked))


class Deaf(Plane):
    """Never answers MAV_CMD_DO_FENCE_ENABLE."""

    def _obey(self, msg):
        if getattr(msg, "command", None) != M.MAV_CMD_DO_FENCE_ENABLE:
            super()._obey(msg)


with Link(Deaf(FENCE_ENABLE=1.0, FENCE_TYPE=1.0)) as it:
    it.fence_on.clear()
    it.link.upload_fence(BOX)
    it.wait(lambda: it.fence)
    it.link.set_fence_enabled(True)
    warned = it.wait(lambda: any("do not rely on it" in t for t in it.said))
    note("no answer: said out loud, and never shown as on",
         warned and True not in it.fence_on, it.fence_on)

plane = Plane(FENCE_ENABLE=1.0, FENCE_TYPE=1.0)
plane.lose_reads = {"FENCE_ENABLE": 1}
with Link(plane) as it:
    it.wait(lambda: "FENCE_ENABLE" in it.link._fence_params, 2.0)
    it.link.upload_fence(BOX)
    it.wait(lambda: it.fence)
    it.link.set_fence_enabled(True)
    note("the same when the first answer about the fence was lost",
         it.wait(lambda: plane.enforced == 1 | POLYGON, 2.0), plane.enforced)

with Link(Plane(FENCE_ENABLE=1.0, FENCE_TYPE=1.0)) as it:
    # FENCE_TYPE changed in the parameter window, and then the polygon.
    it.plane.params["FENCE_TYPE"] = 5.0
    it.plane._tell("FENCE_TYPE")
    it.wait(lambda: it.link._fence_params["FENCE_TYPE"] == 5.0)
    it.link.upload_fence(BOX)
    it.wait(lambda: it.fence)
    it.link.set_fence_enabled(True)
    note("the same when FENCE_TYPE was changed by hand first",
         it.wait(lambda: it.plane.enforced == 1 | POLYGON, 2.0),
         it.plane.enforced)


class Crossing:
    """The link's lock, with something done just before it is next taken."""

    def __init__(self, lock, act):
        self.lock, self.act = lock, act

    def __enter__(self):
        act, self.act = self.act, None
        if act:
            act()
        return self.lock.__enter__()

    def __exit__(self, *a):
        return self.lock.__exit__(*a)


with Link(Plane(FENCE_ENABLE=1.0, FENCE_TYPE=1.0)) as it:
    # Switched off in the instant before the command goes out. Driven from
    # here, with the link's own loop stopped, so that it happens every time.
    link, plane = it.link, it.plane
    link.upload_fence(BOX)
    it.wait(lambda: it.fence)
    link._running = False
    link.wait(3000)
    link.master = plane
    link.set_fence_enabled(True)
    link._send_lock = Crossing(link._send_lock,
                               lambda: link.set_fence_enabled(False))
    link._drive_fence_enforce(time.time() + 60)
    note("switched off at that very moment: it stays off",
         plane.enforced == 0 and plane.params["FENCE_ENABLE"] == 0.0,
         plane.enforced)

print("")
print("7. a setting whose answer was lost on connecting")
plane = Plane()
plane.lose_reads = {"BATT_LOW_MAH": 1, "TERRAIN_FOLLOW": 1}
with Link(plane) as it:
    note("the battery reserve is asked for again",
         it.wait(lambda: it.limits[-1:] == [(5000.0, 1500.0)], 2.0), it.limits)
    note("and Terrain Follow",
         it.wait(lambda: it.link._terrain_follow is not None, 2.0))
with Link(Plane()) as it:
    time.sleep(1.0)
    asked = [m.param_id for m in it.plane.sent("PARAM_REQUEST_READ")]
    note("nothing is asked for twice on a link that answered",
         all(asked.count(n) == 1 for n in
             ("BATT_CAPACITY", "BATT_LOW_MAH", "TERRAIN_FOLLOW")), asked)
plane = Plane()
del plane.params["BATT_LOW_MAH"]
with Link(plane) as it:
    time.sleep(2.6)
    asked = [m.param_id for m in it.plane.sent("PARAM_REQUEST_READ")]
    note("one the aircraft does not have is given up on",
         1 < asked.count("BATT_LOW_MAH") <= 6, asked.count("BATT_LOW_MAH"))

print("")
print("8. two batteries")


def battery(number, amps, used):
    return M.MAVLink_battery_status_message(
        number, 0, 0, 0, [4000] * 10, int(amps * 100), used, -1, 50)


for what, reports, wanted in (
        ("only the first is read", [(0, 20, 3000), (1, 2, 60)] * 3,
         {(20.0, 3000.0)}),
        ("one battery: as before", [(0, 20, 3000)] * 3, {(20.0, 3000.0)}),
        ("only the second has a current sensor: it is still shown",
         [(0, -0.01, -1), (1, 2, 60)] * 3, {(2.0, 60.0)})):
    with Link(Plane()) as it:
        for report in reports:
            it.plane.say(battery(*report))
        it.wait(lambda: len(it.power) >= 2, 2.0)
        time.sleep(0.1)
        note(what, set(it.power) == wanted, sorted(set(it.power)))

print("")
print("10. Change Altitude in the moment the last waypoint is lost")
with Link(Plane()) as it:
    it.plane.lose_items = {6: 1}
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: 6 in [m.seq for m in it.plane.sent("MISSION_ITEM_INT")])
    it.link.change_altitude(80.0)
    note("AUTO starts, as it always has", it.wait(
        lambda: it.plane.mode == AUTO) and it.missions == ["ok"])
    count = len(it.plane.sent("MISSION_ITEM_INT"))
    it.plane._ask(3)
    time.sleep(0.2)
    note("nobody is sent any other waypoint of it",
         len(it.plane.sent("MISSION_ITEM_INT")) == count)
    it.plane._ask(6)            # as ArduPilot does after a second
    note("and the last waypoint is sent when it is asked for again",
         it.wait(lambda: len(it.plane.items[0]) == 7),
         "%d items" % len(it.plane.items[0]))
    # The next mission at once, while an answer about a spare of that
    # waypoint is still on its way.
    held = Held(it.plane, "MISSION_ACK")
    it.link.upload_and_start_mission(ROUTE[:4], 100.0, restart=False)
    it.wait(lambda: held.kept)
    held.kept.insert(0, M.MAVLink_mission_ack_message(255, 190, ERROR, 0))
    held.let_go()
    note("nor does that one stand in the way of the next mission",
         it.wait(lambda: it.missions == ["ok", "ok"])
         and len(it.plane.items[0]) == 5, (it.missions, it.said[-1]))
    count = len(it.plane.sent("MISSION_ITEM_INT"))
    it.link._late_until = 0.0
    it.plane.coming = [0, 7, []]
    it.plane._ask(6)
    time.sleep(0.2)
    note("but not for ever", len(it.plane.sent("MISSION_ITEM_INT")) == count)
with Link(Plane()) as it:
    it.plane.lose_items = {6: 1}
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: 6 in [m.seq for m in it.plane.sent("MISSION_ITEM_INT")])
    it.link.change_altitude(80.0)
    it.wait(lambda: it.plane.mode == AUTO)
    it.link.clear_mission()
    count = len(it.plane.sent("MISSION_ITEM_INT"))
    it.plane._ask(6)
    time.sleep(0.2)
    note("nor after Clear", len(it.plane.sent("MISSION_ITEM_INT")) == count)

print("")
print("11. a waypoint the aircraft had already")
with Link(Plane()) as it:
    it.plane.stop_asking_at = 3
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 3)
    it.plane._ack(M.MAV_MISSION_INVALID_SEQUENCE, 0)
    time.sleep(0.2)
    note("does not end the upload",
         it.link._mission_state == "uploading", it.said[-1])
    it.plane.carry_on()
    note("and the mission arrives whole",
         it.wait(lambda: it.plane.mode == AUTO)
         and len(it.plane.items[0]) == 7)

print("")
print("12. what is said about a Clear")
MavlinkLink.CLEAR_ANSWER_S = 0.6
for what, lose, words in (
        ("obeyed", {}, "Cleared onboard mission"),
        ("refused, LOITER never having arrived", {"COMMAND_LONG": 1},
         "did not clear its mission"),
        ("never arrived", {"MISSION_CLEAR_ALL": 1}, "No answer to the clear")):
    with Link(Plane()) as it:
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: it.plane.mode == AUTO and it.missions)
        it.said.clear()
        it.plane.lose_next = dict(lose)
        it.link.clear_mission()
        it.wait(lambda: any(words in t for t in it.said), 3.0)
        time.sleep(0.8)
        cleared = any("Cleared onboard mission" in t for t in it.said)
        note(what, any(words in t for t in it.said)
             and cleared == (not it.plane.items[0]),
             "%d items left; %s" % (len(it.plane.items[0]), it.said[-1]))

print("")
print("13. the write that adds the polygon lost, the fence off before")
for what, lose in (("lost once", 1), ("lost twice", 2)):
    plane = Plane(FENCE_ENABLE=0.0, FENCE_TYPE=3.0)
    plane.lose_writes = {"FENCE_TYPE": lose}
    with Link(plane) as it:
        it.link.upload_fence(BOX)
        it.wait(lambda: it.fence)
        it.fence_on.clear()
        early = []
        it.link.fence_enabled_update.connect(
            lambda on: early.append((on, plane.enforced & POLYGON)),
            Qt.ConnectionType.DirectConnection)
        it.link.set_fence_enabled(True)
        it.wait(lambda: any(on for on, _p in early), 4.0)
        note("%s: written again, and only then shown as armed" % what,
             early[-1:] == [(True, POLYGON)] and all(p for on, p in early if on)
             and plane.params["FENCE_TYPE"] == 7.0, early)
plane = Plane(FENCE_ENABLE=0.0, FENCE_TYPE=3.0)
plane.lose_writes = {"FENCE_TYPE": 99}
with Link(plane) as it:
    it.link.upload_fence(BOX)
    it.wait(lambda: it.fence)
    it.fence_on.clear()
    it.link.set_fence_enabled(True)
    warned = it.wait(lambda: any("do not rely on it" in t for t in it.said))
    note("never got through: said out loud, and never shown as armed",
         warned and True not in it.fence_on, it.fence_on)

print("")
print("14. a Start Mission that failed")
for what, restart, words in (("Start", True, "Try Start Mission again"),
                             ("Update", False, "Press Update again")):
    with Link(Plane()) as it:
        failed = []
        if hasattr(it.link, "mission_start_failed"):
            it.link.mission_start_failed.connect(
                lambda: failed.append(1), Qt.ConnectionType.DirectConnection)
        it.plane.lose_next = {"MISSION_CLEAR_ALL": 1}
        it.link.upload_and_start_mission(ROUTE, 100.0, restart=restart)
        it.link._mission_deadline = 0.0
        it.wait(lambda: any("timed out" in t for t in it.said))
        time.sleep(0.05)
        note("%s: told what to press, and the window hears of it: %s" % (
            what, restart), words in it.said[-1]
            and bool(failed) == restart, it.said[-1])


print("")
print("15. a mode chosen just after the mission has arrived")
for what, lost in (("and Change Altitude's answer", 0),
                   ("and Change Altitude lost", 1)):
    with Link(Plane()) as it:
        it.plane.stop_asking_at = 4
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 4)
        it.plane.lose_next = {"MISSION_ITEM": lost}
        it.link.change_altitude(80.0)
        it.plane.carry_on()
        it.wait(lambda: len(it.plane.items[0]) == 7)
        came = time.time()
        started = it.wait(lambda: it.plane.mode == AUTO)
        note("%s: AUTO does not wait" % what, started
             and time.time() - came < 0.5 and it.plane.place == 1)
        it.link.set_mode("RTL")
        it.wait(lambda: it.plane.mode == 11)
        time.sleep(0.3)
        note("RTL after it stays", it.plane.mode == 11
             and it.missions == ["ok"], it.plane.mode)

print("")
print("16. answers about something else")
SPARE = M.MAV_MISSION_INVALID_SEQUENCE
with Link(Plane()) as it:
    held = Held(it.plane, "MISSION_ACK")
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.plane.sent("MISSION_CLEAR_ALL"))
    held.let_go()
    held = Held(it.plane, "MISSION_ACK")
    it.wait(lambda: held.kept)
    it.plane.coming = [0, 7, []]
    it.plane._ask(6)            # and so it is sent twice
    it.wait(lambda: len([m for m in it.plane.sent("MISSION_ITEM_INT")
                         if m.seq == 6]) == 2)
    it.plane.coming = None
    it.link.change_altitude(80.0)
    it.wait(lambda: it.plane.sent("MISSION_ITEM"))
    held.kept = [M.MAVLink_mission_ack_message(255, 190, a, 0)
                 for a in (ACCEPTED, ERROR, ACCEPTED)]
    held.let_go()
    it.wait(lambda: it.plane.mode == AUTO)
    time.sleep(0.1)
    note("the last waypoint sent twice: the mission starts",
         it.plane.mode == AUTO and it.missions == ["ok"]
         and not any("failed" in t for t in it.said), it.said[-1])

MavlinkLink.CLEAR_ANSWER_S = 1.0
MavlinkLink.CLEAR_REFUSED_S = 0.4
YES, NO, SILENT = ("Cleared onboard mission", "did not clear its mission",
                   "No answer to the clear")
for what, answers, words in (
        ("a spare waypoint first", (SPARE, ACCEPTED), YES),
        ("a spare that found the upload over", (ERROR, ACCEPTED), YES),
        ("really refused", (ERROR,), NO)):
    with Link(Plane()) as it:
        held = Held(it.plane, "MISSION_ACK")
        it.link.clear_mission()
        it.wait(lambda: held.kept)
        time.sleep(0.05)
        held.kept = [M.MAVLink_mission_ack_message(255, 190, a, 0)
                     for a in answers]
        held.let_go()
        it.wait(lambda: any(words in t for t in it.said), 3.0)
        time.sleep(0.5)
        note("Clear, %s" % what, [w for w in (YES, NO, SILENT)
                                  if any(w in t for t in it.said)] == [words],
             it.said[-1])
for what, lose, words in (
        ("the Clear lost", {"MISSION_CLEAR_ALL": 1}, SILENT),
        ("nothing lost", {}, YES)):
    with Link(Plane()) as it:
        it.plane.lose_next = dict(lose)
        it.link.clear_mission()
        it.wait(lambda: it.plane.sent("MISSION_CLEAR_ALL"))
        it.link.change_altitude(80.0)
        it.wait(lambda: any(words in t for t in it.said), 3.0)
        time.sleep(0.2)
        note("Clear and Change Altitude, %s" % what,
             [w for w in (YES, NO, SILENT)
              if any(w in t for t in it.said)] == [words], it.said[-1])
with Link(Plane()) as it:
    held = Held(it.plane, "MISSION_ACK")
    it.link.clear_mission()
    it.wait(lambda: held.kept)
    it.link.upload_fence(BOX)
    held.let_go()
    it.wait(lambda: it.fence)
    time.sleep(1.2)
    note("Clear, and a fence sent before its answer: both are heard",
         any(YES in t for t in it.said) and it.fence == ["ok"]
         and not any(SILENT in t for t in it.said)
         and len(it.plane.items[1]) == 4, it.said[-1])

print("")
print("17. a fence switched on, and what is heard of it late")
for what, lose in (("FENCE_TYPE lost", {"FENCE_TYPE": 1}), ("nothing lost", {})):
    with Link(Plane(FENCE_ENABLE=0.0, FENCE_TYPE=3.0)) as it:
        it.link.upload_fence(BOX)
        it.wait(lambda: it.fence)
        it.plane.lose_writes = dict(lose)
        held = Held(it.plane, "PARAM_VALUE")
        it.link.set_fence_enabled(True)
        it.wait(lambda: it.plane.params["FENCE_ENABLE"] == 1.0)
        it.link.cancel_fence_upload()
        it.link.set_fence_enabled(False)        # Clear, on the map
        it.wait(lambda: it.plane.params["FENCE_ENABLE"] == 0.0)
        it.fence_on.clear()
        held.let_go()
        time.sleep(0.9)
        note("cleared again at once, %s: it stays off" % what,
             it.plane.enforced == 0 and it.plane.params["FENCE_ENABLE"] == 0.0
             and it.fence_on[-1:] == [False], it.fence_on)
with Link(Plane(FENCE_ENABLE=0.0, FENCE_TYPE=3.0)) as it:
    it.link.upload_fence(BOX)
    it.wait(lambda: it.fence)
    it.plane.lose_writes = {"FENCE_TYPE": 1}
    held = Held(it.plane, "COMMAND_ACK")        # so it is asked for again
    it.link.set_fence_enabled(True)
    it.wait(lambda: it.plane.enforced & POLYGON)
    it.link.write_parameters({"FENCE_ENABLE": (0.0, 2)})
    it.wait(lambda: it.plane.params["FENCE_ENABLE"] == 0.0)
    time.sleep(0.9)
    held.let_go()
    time.sleep(0.2)
    note("switched off in the parameter window: it stays off",
         it.plane.enforced == 0 and it.fence_on[-1:] == [False],
         (it.plane.enforced, it.fence_on))
MavlinkLink.FENCE_CONFIRM_S = 0.2
with Link(Plane(FENCE_ENABLE=0.0, FENCE_TYPE=3.0)) as it:
    it.link.upload_fence(BOX)
    it.wait(lambda: it.fence)
    it.plane.lose_writes = {"FENCE_TYPE": 1}
    held = Held(it.plane, "PARAM_VALUE")
    early = []
    it.link.fence_enabled_update.connect(
        lambda on: early.append((on, it.plane.enforced & POLYGON)),
        Qt.ConnectionType.DirectConnection)
    it.link.set_fence_enabled(True)
    it.wait(lambda: any("did not confirm the fence" in t for t in it.said))
    held.let_go()
    it.wait(lambda: any(on for on, _p in early))
    note("confirmed late: armed only once the polygon is enforced",
         early[-1:] == [(True, POLYGON)] and all(p for on, p in early if on),
         early)
MavlinkLink.FENCE_CONFIRM_S = 3.0

print("")
print("9. Cancel during a parameter read")
plane = Plane()
plane.armed = False             # they are not read in flight
with Link(plane) as it:
    it.link.request_parameters()
    note("the read has begun",
         it.wait(lambda: it.plane.sent("FILE_TRANSFER_PROTOCOL"))
         and it.link._param_active)
    it.link.cancel_parameters()
    time.sleep(0.3)
    note("the whole list is not asked for",
         not it.plane.sent("PARAM_REQUEST_LIST"), it.said[-2:])

print("")
print("19. Clear takes the points out of the aircraft")
MavlinkLink.FENCE_DROP_EVERY_S = 0.2
GONE = "Fence points removed from the aircraft - geofence OFF"
CORNERS = [M.MAVLink_mission_item_int_message(
    255, 190, i, 0, M.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION, 0, 1, 4, 0,
    0, 0, int(a * 1e7), int(b * 1e7), 0, 1) for i, (a, b) in enumerate(BOX)]


def fenced(**params):
    """An aircraft with a fence on and a mission, both sent earlier."""
    plane = Plane(**dict({"FENCE_ENABLE": 1.0}, **params))
    plane.items = {0: ["home", "1", "2"], 1: list(CORNERS)}
    return plane


def order(plane):
    """What was sent about the fence, in the order it was."""
    out = []
    for m in plane.heard:
        t = m.get_type()
        if t == "PARAM_SET" and m.param_id == "FENCE_ENABLE":
            out.append("on" if m.param_value else "off")
        elif t == "MISSION_REQUEST_LIST":
            out.append("how many?" if m.mission_type == 1 else "MISSION?")
        elif t == "MISSION_CLEAR_ALL":
            out.append("forget" if m.mission_type == 1 else "MISSION")
    return out


with Link(fenced()) as it:
    window = window_for(it)
    it.plane.heard.clear()
    window.on_fence_erased()
    it.wait(lambda: GONE in it.said)
    note("off, and then the points", order(it.plane)
         == ["off", "how many?", "forget", "how many?"], order(it.plane))
    note("the aircraft has none, and that is said once",
         it.plane.items[1] == [] and it.plane.params["FENCE_ENABLE"] == 0.0
         and it.said.count(GONE) == 1, it.said[-2:])
    note("the mission is as it was", it.plane.items[0] == ["home", "1", "2"])
    it.plane.heard.clear()
    time.sleep(0.7)
    note("and nothing more is sent", order(it.plane) == [], order(it.plane))
    window.on_fence_erased()
    it.wait(lambda: it.link._fence_drop is None)
    note("Clear with none there: off, and no word of points",
         order(it.plane) == ["off", "how many?"] and it.said.count(GONE) == 1
         and it.fence_on[-1] is False, order(it.plane))
    window.on_fence_requested(BOX)
    it.wait(lambda: it.fence)
    window.on_fence_uploaded()
    note("a fence drawn after that works as ever",
         it.wait(lambda: it.fence_on[-1:] == [True])
         and it.plane.enforced == POLYGON and len(it.plane.items[1]) == 4)
with Link(fenced()) as it:
    it.plane.lose_next = {"MISSION_REQUEST_LIST": 2, "MISSION_CLEAR_ALL": 2}
    it.link.clear_fence()
    note("over a radio that loses them: asked again until they are gone",
         it.wait(lambda: GONE in it.said) and it.plane.items[1] == [],
         order(it.plane))
with Link(fenced()) as it:
    held = Held(it.plane, "PARAM_VALUE")
    it.link.clear_fence()
    it.wait(lambda: held.kept)
    held.kept.clear()                   # that one never arrives
    it.plane.say = held.say
    note("the answer to the OFF lost: it is asked, not switched, again",
         it.wait(lambda: GONE in it.said)
         and order(it.plane).count("off") == 1 and it.plane.items[1] == [],
         order(it.plane))
with Link(fenced()) as it:
    held = Held(it.plane, "PARAM_VALUE")
    it.plane.heard.clear()
    it.link.clear_fence()
    time.sleep(0.6)
    note("not a point before the aircraft says that the fence is off",
         order(it.plane) == ["off"] and len(it.plane.items[1]) == 4,
         order(it.plane))
    held.let_go()
    note("then they go", it.wait(lambda: GONE in it.said))
with Link(fenced()) as it:
    it.plane.receiving = True           # an upload stopped by this Clear
    it.link.clear_fence()
    time.sleep(0.6)
    before = len(it.plane.items[1])
    it.plane.receiving = False
    note("refused while it waits for the rest of an upload: again after it",
         before == 4 and it.wait(lambda: GONE in it.said)
         and it.plane.items[1] == [])
MavlinkLink.FENCE_DROP_FOR_S = 0.8
with Link(fenced()) as it:
    it.plane.one_list_only = True
    it.plane.heard.clear()
    it.link.clear_fence()
    it.wait(lambda: it.said[-1].endswith("Hold Clear again."))
    note("an old firmware with one list: nothing is deleted, the mission stays",
         "forget" not in order(it.plane) and "MISSION" not in order(it.plane)
         and it.plane.items[0] == ["home", "1", "2"], order(it.plane))
    note("and it is said", it.said[-1].startswith(
        "No answer about the fence points") and GONE not in it.said,
        it.said[-1])
with Link(fenced()) as it:
    it.link._mission_type_supported = lambda: False
    it.plane.heard.clear()
    it.link.clear_fence()
    it.wait(lambda: it.plane.params["FENCE_ENABLE"] == 0.0)
    time.sleep(0.5)
    note("MAVLink 1, which cannot name the list: off, and nothing else",
         order(it.plane) == ["off"] and it.plane.items[0] == [
             "home", "1", "2"], order(it.plane))
with Link(fenced()) as it:
    it.plane.lose_next = {"MISSION_CLEAR_ALL": 99}
    it.link.clear_fence()
    it.wait(lambda: it.said[-1].endswith("Hold Clear again."))
    note("never obeyed: said, and not called removed",
         it.said[-1].startswith("The aircraft still has its fence points")
         and GONE not in it.said, it.said[-1])
with Link(fenced()) as it:
    it.plane.lose_writes = {"FENCE_ENABLE": 9}
    it.plane.heard.clear()
    it.link.clear_fence()
    it.wait(lambda: it.said[-1].endswith("Hold Clear again."))
    note("the OFF lost: the fence is on and whole, and that is said",
         it.fence_on[-1:] == [True] and
         order(it.plane) == ["off"] and it.plane.enforced == POLYGON
         and len(it.plane.items[1]) == 4
         and it.said[-1].startswith("The aircraft did not confirm the fence"),
         it.said[-1])
    it.plane.lose_writes = {}
    it.plane.params["FENCE_ENABLE"] = 0.0
    it.plane.heard.clear()
    it.plane._tell("FENCE_ENABLE")
    time.sleep(0.5)
    note("and hearing it off much later deletes nothing",
         order(it.plane) == [] and len(it.plane.items[1]) == 4)
MavlinkLink.FENCE_DROP_FOR_S = 15.0
with Link(fenced()) as it:
    window = window_for(it)
    held = Held(it.plane, "MISSION_COUNT")
    window.on_fence_erased()
    it.wait(lambda: held.kept)
    window.on_fence_requested(BOX)      # the next one, at once
    it.wait(lambda: it.fence)
    window.on_fence_uploaded()
    held.let_go()
    it.wait(lambda: it.fence_on[-1:] == [True])
    time.sleep(0.7)
    note("a new fence sent at once: it stays, on and whole",
         len(it.plane.items[1]) == 4 and it.plane.enforced == POLYGON
         and GONE not in it.said, order(it.plane))
with Link(fenced()) as it:
    held = Held(it.plane, "MISSION_COUNT")
    it.link.clear_fence()
    it.wait(lambda: held.kept)
    it.plane.params["FENCE_ENABLE"] = 1.0       # by another ground station
    it.plane._tell("FENCE_ENABLE")
    it.wait(lambda: it.link._fence_drop is None)
    held.let_go()
    time.sleep(0.5)
    note("switched on again by another hand: its points stay",
         len(it.plane.items[1]) == 4 and "forget" not in order(it.plane),
         order(it.plane))
with Link(fenced()) as it:
    held = Held(it.plane, "PARAM_VALUE")
    it.link.clear_fence()
    it.plane.stop_asking_at = 2
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 2)
    held.let_go()
    time.sleep(0.6)
    waited = "how many?" not in order(it.plane)
    it.plane.carry_on()
    note("a mission on its way goes first, and both get there",
         waited and it.wait(lambda: GONE in it.said) and it.missions == ["ok"]
         and len(it.plane.items[0]) == 7 and it.plane.items[1] == [],
         order(it.plane))
with Link(fenced()) as it:
    held = Held(it.plane, "MISSION_COUNT")
    it.link.clear_fence()
    it.wait(lambda: held.kept)
    hear, broken = it.plane.recv_match, [True]

    def recv_match(*a, **k):
        if broken:
            broken.clear()
            raise ConnectionError("closed by the other end")
        return hear(*a, **k)

    it.plane.recv_match = recv_match
    it.wait(lambda: it.link._fence_drop is None)
    it.plane.recv_match = hear
    held.let_go()
    it.wait(lambda: it.link._multi and it.link._links[0].conn is not None)
    time.sleep(0.5)
    note("the link breaks: what comes back can be another aircraft, and "
         "keeps its fence", len(it.plane.items[1]) == 4
         and any("link broke before" in t for t in it.said),
         order(it.plane))

print("")
print("20. a fence that failed, and may be aboard all the same")
MAY, NOT = "The aircraft MAY have this fence.", "The aircraft does NOT have this fence."


def failed(it):
    """What was said last of a fence that failed, and what the map is told."""
    it.wait(lambda: it.fence)
    time.sleep(0.05)
    told = []
    w = window_for(it)
    w.link = it.link
    w.map_view.set_fence_failed = lambda *a: told.append(a)
    app_main.MainWindow.on_fence_failed(w, it.fence[-1])
    said = [t for t in it.said if t.endswith((MAY, NOT))]
    return said[-1:], told[0][2], len(it.plane.items[1])


def time_out(it):
    it.link._mission_deadline = 0.0


def last_corner_out(it):
    return it.wait(lambda: it.link._fence_last_sent > 0)


for on in (0.0, 1.0):
    with Link(Plane(FENCE_ENABLE=on)) as it:
        ack, answers = it.plane._ack, []
        it.plane._ack = lambda *a: answers.append(a) or (
            len(answers) == 1 and ack(*a))
        it.link.upload_fence(BOX)
        it.link._fence_retry_left = 0
        last_corner_out(it)
        time_out(it)
        said, unsure, corners = failed(it)
        note("the last answer lost, a fence %s before: it may have it, and it "
             "does" % ("on" if on else "off"),
             said[0].endswith(MAY) and unsure and corners == 4
             and it.plane.params["FENCE_ENABLE"] == on, (said, corners))
with Link(Plane()) as it:
    it.plane.lose_items = {3: 99}
    it.link.upload_fence(BOX)
    it.link._fence_retry_left = 0
    last_corner_out(it)
    time_out(it)
    said, unsure, corners = failed(it)
    note("the last corner sent and lost: from here that is the same",
         said[0].endswith(MAY) and unsure and corners == 0, said)
with Link(Plane()) as it:
    it.plane.stop_asking_at = 2
    it.link.upload_fence(BOX)
    it.link._fence_retry_left = 0
    it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 2)
    time_out(it)
    said, unsure, corners = failed(it)
    note("the last corner never sent: it does NOT, as before",
         said == ["Fence upload failed - no reply from the vehicle. " + NOT]
         and not unsure and corners == 0, said)
for what, wiped in (("the clear of it is lost", False),
                    ("the clear of it arrives", True)):
    with Link(Plane()) as it:
        ack, answers = it.plane._ack, []
        it.plane._ack = lambda *a: answers.append(a) or (
            len(answers) != 2 and ack(*a))
        it.link.upload_fence(BOX)
        last_corner_out(it)
        if wiped:
            it.plane.stop_asking_at = 1
        else:
            it.plane.lose_next = {"MISSION_CLEAR_ALL": 1}
        time_out(it)
        it.wait(lambda: len(it.plane.sent("MISSION_CLEAR_ALL")) == 2)
        it.wait(lambda: it.link._fence_last_sent == (0 if wiped else 1))
        if wiped:
            it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 5)
        time_out(it)
        said, unsure, corners = failed(it)
        note("tried again, and %s: %s" % (
            what, "it does NOT" if wiped else "it may have the first"),
            said[0].endswith(NOT if wiped else MAY)
            and unsure is (not wiped) and corners == (0 if wiped else 4),
            (said, corners))
with Link(Plane()) as it:
    ack, answers = it.plane._ack, []
    it.plane._ack = lambda *a: answers.append(a) or (
        len(answers) == 1 and ack(*a))
    it.link.upload_fence(BOX)
    last_corner_out(it)
    it.plane.say(M.MAVLink_mission_request_message(255, 190, 3, 1))
    it.wait(lambda: it.link._fence_last_sent == 2)
    ack(ERROR, 1)
    said, unsure, corners = failed(it)
    note("the last corner sent twice, and the spare refused: it may have it",
         said[0].endswith("(MAV_MISSION_ERROR). " + MAY) and unsure
         and corners == 4, said)
with Link(Plane()) as it:
    ack, answers = it.plane._ack, []
    it.plane._ack = lambda _r, kind: answers.append(kind) or ack(
        ACCEPTED if len(answers) == 1 else ERROR, kind)
    it.link.upload_fence(BOX)
    said, unsure, _corners = failed(it)
    note("refused: it does NOT, as before", said == [
        "Fence refused by the aircraft (MAV_MISSION_ERROR). " + NOT]
        and not unsure, said)

print("")
print("21. home set again on arming, and Update from LOITER")
for what, change, place in (
        ("home moved a little since: the place is kept", None, 4),
        ("another waypoint moved as well: begins at the start", 2, 0)):
    with Link(Plane()) as it:
        it.link._home_lat, it.link._home_lon = 40.66, 30.105
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: it.missions)
        it.wait(lambda: it.link._vehicle_mode == "AUTO")
        it.link._home_lat, it.link._home_lon = 40.6600008, 30.1050011
        it.plane.place = 4
        it.plane.report(mode=LOITER)
        it.wait(lambda: it.link._vehicle_mode == "LOITER")
        it.link.upload_and_start_mission(
            [(a + (0.001 if n == change else 0.0), b, 150.0)
             for n, (a, b, _c) in enumerate(ROUTE)], 100.0, restart=False)
        it.wait(lambda: len(it.missions) == 2)
        note(what, it.plane.place == place and [
            round(m.z) for m in it.plane.items[0]] == [0] + [150] * 6,
            "waypoint %d" % it.plane.place)

print("")
print("22. armed is what the aircraft enforces, and with RTL")
MavlinkLink.FENCE_WORD_AFTER_S = 0.0
plane = Plane(FENCE_ACTION=0.0)
plane.lose_writes = {"FENCE_ACTION": 1}
it, asked = fence(plane)
note("the write of FENCE_ACTION lost once: written again, then shown as on",
     plane.params["FENCE_ACTION"] == 1.0 and plane.enforced == POLYGON
     and it.fence_on == [True], (plane.params["FENCE_ACTION"], it.fence_on))
plane = Plane(FENCE_ACTION=0.0)
plane.lose_writes = {"FENCE_ACTION": 99}
with Link(plane) as it:
    it.fence_on.clear()
    it.link.upload_fence(BOX)
    it.wait(lambda: it.fence)
    it.link.set_fence_enabled(True)
    warned = it.wait(lambda: any("do not rely on it" in t for t in it.said))
    note("never written: said, and never shown as on",
         warned and True not in it.fence_on, it.fence_on)
it, asked = fence(Plane())
note("FENCE_ACTION as it should be: as it was, no extra message",
     not asked and it.fence_on == [True]
     and len([m for m in it.plane.sent("PARAM_SET")]) == 3,
     len(it.plane.sent("PARAM_SET")))


def flown(**params):
    """A link to an aircraft with a fence that is on."""
    it = Link(Plane(**dict({"FENCE_ENABLE": 1.0}, **params)))
    it.plane.items[1] = list(BOX)
    it.plane.status()
    it.wait(lambda: it.link._fence_word is not None, 0.5)
    it.fence_on.clear()
    return it


def off(it, times=2):
    """Switched off by another ground station, by command."""
    it.plane.enforced = 0
    it.plane.status(times)
    time.sleep(0.15)


with flown() as it:
    off(it)
    note("switched off beside its setting: heard, and not shown as on",
         it.fence_on == [False] and it.link.fence_state() == "off",
         it.fence_on)
    it.plane._tell("FENCE_ENABLE")
    it.wait(lambda: len(it.fence_on) > 1, 0.5)
    note("nor when somebody reads the setting", True not in it.fence_on,
         it.fence_on)
    window = window_for(it)
    window.on_fence_requested(BOX)
    it.wait(lambda: it.fence)
    it.fence_on.clear()
    window.on_fence_uploaded()
    it.wait(lambda: it.fence_on, 3.0)
    it.plane.status(3)
    time.sleep(0.2)
    note("then Done: enforced, and only then shown as on, once",
         it.plane.enforced == POLYGON and it.fence_on == [True], it.fence_on)
with flown() as it:
    window = window_for(it)
    window.on_fence_requested(BOX)
    it.plane.status(1)
    it.wait(lambda: it.fence)
    window.on_fence_uploaded()
    it.wait(lambda: it.fence_on, 3.0)
    it.plane.status(3)
    time.sleep(0.2)
    note("one in force, replaced: as it was, no extra command",
         it.fence_on == [True] and not [
             m for m in it.plane.sent("COMMAND_LONG")
             if m.command == M.MAV_CMD_DO_FENCE_ENABLE], it.fence_on)
with flown() as it:
    off(it)
    it.plane.enforced = POLYGON
    it.plane.status()
    it.wait(lambda: len(it.fence_on) == 2, 0.5)
    note("and switched on again by them: shown as on",
         it.fence_on == [False, True], it.fence_on)
with flown() as it:
    off(it, times=1)
    note("said once only: not believed yet", it.fence_on == [], it.fence_on)
with flown(FENCE_ACTION=0.0) as it:
    note("FENCE_ACTION 0, where it never says a fence is on: as before",
         it.link.fence_state() == "on" and it.fence_on == [], it.fence_on)
with flown() as it:
    it.plane.items[1] = []
    off(it)
    note("no points, as during an upload: that says nothing",
         it.fence_on == [] and it.link.fence_state() == "on", it.fence_on)
MavlinkLink.FENCE_WORD_AFTER_S = 0.5
with Link(Plane()) as it:
    it.plane.items[1] = list(BOX)
    it.fence_on.clear()
    it.plane.params["FENCE_ENABLE"] = 1.0
    it.plane._tell("FENCE_ENABLE")
    it.plane.status()               # still from before the setting took
    it.plane.enforced = POLYGON
    time.sleep(0.6)
    it.plane.status()
    time.sleep(0.15)
    note("just switched on: what it said a moment too early is not heard",
         it.fence_on == [True], it.fence_on)

print("")
print("23. the upload's own answer, and that of the Clear which stopped it")
MavlinkLink.CLEAR_ANSWER_S, MavlinkLink.CLEAR_REFUSED_S = 0.8, 0.4
MavlinkLink.CLEAR_COUNT_EVERY_S = 0.2
for what, lose, words in (
        ("the clear lost: not said to be cleared", 1, "still has it"),
        ("the clear obeyed: cleared", 0, "Cleared onboard mission")):
    with Link(Plane()) as it:
        held = Held(it.plane, "MISSION_ACK")
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: held.kept)
        held.say(held.kept.pop())       # to the clear at the head of it
        it.wait(lambda: len(it.plane.items[0]) == 7)
        it.said.clear()
        it.link.clear_mission()
        it.plane.lose_next = {"MISSION_CLEAR_ALL": lose}
        it.wait(lambda: it.link._clear_answer_by is not None)
        held.let_go()
        it.wait(lambda: any(words in t for t in it.said), 3.0)
        time.sleep(0.5)
        cleared = "Cleared onboard mission" in it.said
        note(what, any(words in t for t in it.said)
             and cleared == (not it.plane.items[0])
             and it.link._clear_count_next is None,
             "%d items; %s" % (len(it.plane.items[0]), it.said[-1]))
with Link(Plane()) as it:
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.plane.mode == AUTO and it.missions)
    it.plane.heard.clear()
    it.link.clear_mission()
    it.wait(lambda: "Cleared onboard mission" in it.said, 3.0)
    note("no upload to stop: as before, nothing asked",
         "Cleared onboard mission" in it.said
         and not it.plane.sent("MISSION_REQUEST_LIST"))

print("")
print("24. Disconnect with a fence half-way up")
for what, stop_at, sent, words in (
        ("the last corner never sent", 2, 2, NOT),
        ("the last corner sent, its answer not heard", None, 4, MAY)):
    with Link(Plane(FENCE_ENABLE=1.0)) as it:
        it.plane.stop_asking_at = stop_at
        ack, answers = it.plane._ack, []
        it.plane._ack = lambda *a: answers.append(a) or (
            len(answers) == 1 and ack(*a))
        it.link.upload_fence(BOX)
        it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == sent)
        it.wait(lambda: stop_at or it.link._fence_last_sent)
        it.link.stop()
        note(what, it.link.cut_off_fence_upload() and it.link.fence_wiped
             and it.link.fence_unsure == (words is MAY)
             and not it.link.cut_off_fence_upload())
with Link(Plane()) as it:
    note("none on its way: nothing", not it.link.cut_off_fence_upload()
         and not it.link.fence_wiped)

print("")
print("25. the last waypoint sent twice, and the answer lost")
for restart, words in ((True, "Try Start Mission again."),
                       (False, "Press Update again.")):
    with Link(Plane()) as it:
        ack, answers = it.plane._ack, []
        it.plane._ack = lambda *a: answers.append(a) or (
            len(answers) == 1 and ack(*a))
        it.link.upload_and_start_mission(ROUTE, 100.0, restart=restart)
        it.link._upload_rounds = 0      # it was all sent again before this:
        #                                 see test_upload_repeats.py
        it.wait(lambda: len(it.plane.items[0]) == 7)
        it.plane.say(M.MAVLink_mission_request_message(255, 190, 6, 0))
        it.wait(lambda: len([m for m in it.plane.sent("MISSION_ITEM_INT")
                             if m.seq == 6]) == 2)
        time.sleep(0.05)
        ack(ERROR, 0)
        it.wait(lambda: it.link._mission_state is None)
        note("the aircraft MAY have it - and it does", it.said[-1]
             == "Mission not confirmed - the aircraft MAY have it. " + words
             and not it.missions, it.said[-1])
with Link(Plane()) as it:
    ack, answers = it.plane._ack, []
    it.plane._ack = lambda _r, kind: answers.append(kind) or ack(
        ACCEPTED if len(answers) == 1 else ERROR, kind)
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: any("failed" in t for t in it.said))
    note("sent once, and refused: failed, as before",
         it.said[-1] == "Mission upload failed: MAV_MISSION_ERROR",
         it.said[-1])

print("")
print("26. disarmed: the waypoints, and no mode")
SET_MODE = M.MAV_CMD_DO_SET_MODE


def lying(it, mode, armed=False):
    """In this mode, and heard to be."""
    it.plane.report(mode=mode, armed=armed)
    it.wait(lambda: it.link._was_armed == armed
            and it.link._vehicle_mode == {0: "MANUAL", AUTO: "AUTO",
                                          LOITER: "LOITER"}[mode])
    it.plane.heard.clear()


def modes_sent(it):
    return [int(m.param2) for m in it.plane.sent("COMMAND_LONG")
            if m.command == SET_MODE]


for name, mode, more in (("MANUAL", 0, " - press AUTO to fly it"),
                         ("LOITER", LOITER, " - press AUTO to fly it"),
                         ("AUTO", AUTO, "")):
    with Link(Plane()) as it:
        lying(it, mode)
        it.plane.place = 4
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: it.missions)
        time.sleep(0.2)
        note("%s, Start: saved, from its first waypoint, and still %s"
             % (name, name), len(it.plane.items[0]) == 7
             and it.plane.place == 1 and it.plane.mode == mode
             and not modes_sent(it) and it.said[-1]
             == "Mission uploaded (6 waypoints), mode not changed (disarmed)"
             + more, (it.plane.mode, it.said[-1]))
        it.said.clear()
        it.link.clear_mission()
        it.wait(lambda: "Cleared onboard mission" in it.said, 3.0)
        note("  and Clear: deleted, and no mode sent",
             it.plane.items[0] == [] and not modes_sent(it)
             and it.said == ["Clearing mission...", "Cleared onboard mission"]
             and it.plane.mode == (11 if mode == AUTO else mode), it.said)
for name, mode in (("LOITER", LOITER), ("AUTO", AUTO)):
    with Link(Plane()) as it:
        lying(it, mode, armed=True)
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: it.missions and it.plane.mode == AUTO)
        note("armed, in %s: Start goes to AUTO, as before" % name,
             it.plane.mode == AUTO and modes_sent(it) == [AUTO]
             and "Mission uploaded (6 waypoints) - starting AUTO" in it.said,
             it.said)
        it.link.clear_mission()
        it.wait(lambda: "Cleared onboard mission" in it.said, 3.0)
        note("  and Clear to LOITER, as before", it.plane.mode == LOITER
             and modes_sent(it) == [AUTO, LOITER]
             and it.plane.items[0] == [], modes_sent(it))
for before, words in ((False, "(it was disarmed)"), (True, "(disarmed)")):
    with Link(Plane()) as it:
        lying(it, LOITER, armed=before)
        it.plane.stop_asking_at = 3
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 3)
        it.plane.report(armed=not before)
        it.wait(lambda: it.link._was_armed != before)
        it.plane.carry_on()
        it.wait(lambda: it.missions)
        time.sleep(0.2)
        note("%s during the upload: no AUTO nobody expects"
             % ("disarmed" if before else "armed"),
             it.plane.mode == LOITER and not modes_sent(it)
             and words in it.said[-1], it.said[-1])
with Link(Plane()) as it:
    lying(it, 0)
    it.plane.lose_next = {"COMMAND_LONG": 1}
    it.link.set_mode("AUTO")
    it.link.clear_mission()
    time.sleep(it.link.MODE_RETRY_EVERY_S + 0.5)
    note("AUTO pressed and lost, then Clear: not asked for again",
         modes_sent(it) == [AUTO] and it.plane.mode == 0, modes_sent(it))


class Older(Plane):
    """ArduPlane 4.3 and 4.4: refuses the clear in AUTO, disarmed or not."""

    def _obey(self, msg):
        if msg.get_type() == "MISSION_CLEAR_ALL" and self.mode == AUTO:
            self._ack(ERROR, msg.mission_type)
        else:
            super()._obey(msg)


with Link(Older()) as it:
    lying(it, AUTO)
    it.plane.items[0] = list(ROUTE)
    it.link.clear_mission()
    it.wait(lambda: any("did not clear" in t for t in it.said), 3.0)
    note("an older ArduPlane keeps it in AUTO: said, with what to do",
         it.said[-1] == "The aircraft did not clear its mission - it keeps it "
         "in AUTO. Change the mode, then hold Clear again."
         and not modes_sent(it), it.said[-1])

print("")
print("18. RTL while the mission is on its way")
RTL, QRTL = 11, 21


def on_its_way(it, meanwhile):
    """Start Mission; halfway, this; then the rest of the upload. How the
    aircraft ends up, a moment after it has all of it."""
    it.plane.stop_asking_at = 4
    seen = len(it.plane.sent("MISSION_ITEM_INT"))
    done = len(it.missions)
    it.plane.items[0] = []
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == seen + 4)
    meanwhile()
    time.sleep(0.2)
    it.plane.carry_on()
    it.wait(lambda: len(it.missions) > done)
    time.sleep(0.3)
    return it.plane.mode


def known(it, mode):
    it.plane.report(mode=mode)
    name = {AUTO: "AUTO", LOITER: "LOITER", RTL: "RTL"}[mode]
    return it.wait(lambda: it.link._vehicle_mode == name)


for name, number in (("RTL", RTL), ("QRTL", QRTL)):
    with Link(Plane()) as it:
        known(it, LOITER)
        ends = on_its_way(it, lambda: it.link.set_mode(name))
        note("%s pressed: it stays" % name, ends == number, ends)
        note("the mission is aboard, and is said not to have started",
             len(it.plane.items[0]) == 7 and "AUTO not started" in it.said[-1],
             it.said[-1])
        it.link.set_mode("AUTO")
        note("AUTO pressed then: flown from waypoint 1", it.wait(
            lambda: it.plane.mode == AUTO) and it.plane.place == 1)
        known(it, LOITER)
        ends = on_its_way(it, lambda: None)
        note("the next Start Mission starts", ends == AUTO, ends)
with Link(Plane()) as it:
    known(it, LOITER)
    it.plane.lose_next = {"COMMAND_LONG": 1}
    ends = on_its_way(it, lambda: it.link.set_mode("RTL"))
    note("RTL lost on the way: no AUTO, and it is sent again",
         ends != AUTO and it.wait(lambda: it.plane.mode == RTL, 6.0), ends)
with Link(Plane()) as it:
    known(it, LOITER)
    ends = on_its_way(it, lambda: it.plane.report(mode=RTL))
    note("RTL from the transmitter, or a failsafe: it stays", ends == RTL, ends)
with Link(Plane()) as it:
    known(it, LOITER)
    ends = on_its_way(it, lambda: (it.link.set_mode("RTL"),
                                   it.link.set_mode("AUTO")))
    note("RTL and then AUTO pressed: AUTO", ends == AUTO, ends)
with Link(Plane()) as it:
    known(it, LOITER)
    ends = on_its_way(it, lambda: it.link.set_mode("LOITER"))
    note("any other mode: AUTO, as before", ends == AUTO, ends)
with Link(Plane()) as it:
    known(it, RTL)
    ends = on_its_way(it, lambda: it.plane.report())
    note("Start Mission pressed in RTL: AUTO, as before", ends == AUTO, ends)
with Link(Plane()) as it:
    known(it, LOITER)
    held = Held(it.plane, "HEARTBEAT")
    it.link.set_mode("RTL")
    ends = on_its_way(it, held.let_go)
    note("and pressed right after RTL: AUTO, as before", ends == AUTO, ends)
with Link(Plane()) as it:
    known(it, AUTO)
    ends = on_its_way(it, lambda: it.plane.report(mode=RTL))
    note("the old mission ran out meanwhile: the new one starts, as before",
         ends == AUTO, ends)

print("")
print("27. Clear of the geofence, clicked: off, and its points stay")
STAYED = "Aircraft confirms geofence OFF - its points are still on the aircraft"
STILL = ("FENCE_ENABLE is 0, but the aircraft says a fence is still ON - hold "
         "Clear to delete the fence points")


def answered(it, window):
    """What the window says to the next word on FENCE_ENABLE."""
    it.wait(lambda: it.fence_on)
    window.on_fence_enabled(it.fence_on[-1])
    it.fence_on.clear()
    return window.told[-1]


with Link(fenced()) as it:
    window = window_for(it)
    window.map_view.set_fence_accepted(BOX)
    window._fence_points = list(BOX)
    it.plane.heard.clear()
    it.fence_on.clear()
    held = Held(it.plane, "PARAM_VALUE")
    window.on_fence_cleared()
    asked = window.map_view.state       # before the aircraft has answered
    held.let_go()
    told = answered(it, window)
    time.sleep(0.7)
    note("the OFF is sent and nothing else", order(it.plane) == ["off"],
         order(it.plane))
    note("the fence is off, and whole",
         it.plane.params["FENCE_ENABLE"] == 0.0 and it.plane.enforced == 0
         and len(it.plane.items[1]) == 4)
    note("it stays on the map, and is called off only once it is",
         window.map_view.fence == [("in", BOX, 0.0)]
         and (asked, window.map_view.state) == ("on", "off"),
         (asked, window.map_view.state))
    note("and the mission is not held against it any more",
         window._fence_points == [])
    note("the mission is as it was", it.plane.items[0] == ["home", "1", "2"])
    note("and it is said that the points are still there", told == STAYED, told)
    window.on_fence_cleared()
    note("clicked again: the same",
         answered(it, window) == STAYED and window.map_view.state == "off"
         and window.map_view.fence == [("in", BOX, 0.0)], window.told[-1])
    it.plane.params["FENCE_ENABLE"] = 1.0       # by another ground station
    it.plane._tell("FENCE_ENABLE")
    said = answered(it, window)
    note("switched on from elsewhere: it is on, on the map as well",
         said == "Aircraft confirms geofence ON"
         and window.map_view.state == "on" and window._fence_points == BOX,
         (said, window.map_view.state))
    it.plane.heard.clear()
    window.on_fence_erased()
    note("held after that: the points go",
         it.wait(lambda: GONE in it.said) and it.plane.items[1] == []
         and order(it.plane) == ["off", "how many?", "forget", "how many?"],
         order(it.plane))
with Link(fenced()) as it:
    window = window_for(it)
    window._fence_points = list(BOX)
    it.fence_on.clear()
    window.on_fence_erased()
    note("held: not a word that they are still there",
         answered(it, window) == "Aircraft confirms geofence OFF"
         and it.wait(lambda: GONE in it.said), window.told)
with Link(fenced()) as it:
    window = window_for(it)
    window._fence_points = list(BOX)
    window.on_fence_erased()
    window.on_fence_cleared()           # at once after it
    note("a click does not call back a hold",
         it.wait(lambda: GONE in it.said) and it.plane.items[1] == [])
with Link(fenced()) as it:
    window = window_for(it)
    window._fence_points = list(BOX)
    it.plane.lose_writes = {"FENCE_ENABLE": 1}
    window.on_fence_cleared()
    note("the OFF lost: it is on, and nothing else is said",
         answered(it, window) == "Aircraft confirms geofence ON",
         window.told[-1])
    window.on_fence_cleared()
    note("clicked again: off, and that the points are there",
         answered(it, window) == STAYED, window.told[-1])
with Link(Plane()) as it:
    window = window_for(it)
    window._fence_points = list(BOX)
    it.plane.stop_asking_at = 2
    window.on_fence_requested(BOX)
    it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 2)
    window.on_fence_cleared()
    note("a new one half sent, which begins with the old one forgotten: "
         "no word of points, and neither is on the map",
         answered(it, window) == "Aircraft confirms geofence OFF"
         and window.map_view.fence is None, window.told[-1])
with Link(Plane()) as it:
    window = window_for(it)
    window.map_view.set_fence_accepted(BOX)
    window._fence_points = list(BOX)
    window.on_fence_requested([(a + 1, b) for a, b in BOX])
    it.wait(lambda: it.fence)
    window.on_fence_cleared()           # its answer on the way to the window
    note("a new one aboard a moment ago: the old one is not left as aboard",
         answered(it, window) == "Aircraft confirms geofence OFF"
         and window.map_view.fence is None and window._read_fence is None,
         window.map_view.fence)
with Link(fenced()) as it:
    window = window_for(it)
    window.map_view.set_fence_accepted(BOX)
    window._fence_points = list(BOX)
    window._require_link = lambda: None
    window.on_fence_cleared()
    note("not connected: off the map, as ever",
         window.map_view.fence is None and window._read_fence is None)
for wiped in (False, True):
    with Link(fenced()) as it:
        window = window_for(it)
        window.map_view.set_fence_accepted(BOX)
        window._fence_points = list(BOX)
        it.fence_on.clear()
        window.on_fence_cleared()
        answered(it, window)
        it.link.fence_wiped = wiped     # a new one was drawn, and failed
        window.on_fence_failed("no reply")
        note("then a new drawing fails%s: that is said on the drawing"
             % (", the old one gone" if wiped else ""),
             window.map_view.state == "the drawing failed"
             and window._read_fence is None, window.map_view.state)
with Link(fenced()) as it:
    window = window_for(it)
    window.map_view.set_fence_accepted(BOX)
    window._fence_points = list(BOX)
    window.on_fence_failed("no reply")
    note("with one that is on it is said as before",
         window.map_view.state == "failed", window.map_view.state)
with Link(fenced()) as it:
    held = Held(it.plane, "MISSION_COUNT")
    it.link.read_plan()
    it.wait(lambda: held.kept)
    window_for(it).on_fence_cleared()
    note("a read under way ends with it, or the fence is back on the map",
         it.link._plan_read is None and it.link._plan_result is None)
MavlinkLink.FENCE_WORD_AFTER_S = 0.0
for what, kinds, want in (
        ("on by a switch, FENCE_ENABLE 0 before: it is not called off",
         4.0, STILL),
        ("the same, with other fences beside it", 7.0, STILL)):
    with Link(fenced(FENCE_ENABLE=0.0, FENCE_TYPE=kinds)) as it:
        window = window_for(it)
        window._fence_points = list(BOX)
        it.plane.enforced = int(kinds)
        it.plane.status()
        it.wait(lambda: it.link._fence_word)
        it.fence_on.clear()
        window.on_fence_cleared()
        told = answered(it, window)
        note(what, told == want and it.plane.enforced == int(kinds)
             and window.map_view.state in ("on", "reported"),
             (told, window.map_view.state))
with Link(fenced()) as it:
    window = window_for(it)
    window._fence_points = list(BOX)
    it.plane.status()
    it.wait(lambda: it.link._fence_word)
    it.fence_on.clear()
    window.on_fence_cleared()
    told = answered(it, window)
    note("nor called on by its word from before the click", told == STAYED,
         told)
MavlinkLink.FENCE_WORD_AFTER_S = 2.0

print("")
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
