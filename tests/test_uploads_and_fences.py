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
        ("on the ground: as before, begins at the start", AUTO, False, 0, 1)):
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
    def __init__(self):
        self.accepted = []

    def set_fence_accepted(self, points):
        self.accepted.append(list(points))


def window_for(it):
    """The window's own fence handlers, on this link."""
    w = type("Window", (), {})()
    w._pending_fence, w._fence_points = [], []
    w._recheck_fence_containment = lambda: None
    w.map_view = Map()
    w._require_link = lambda: it.link
    for name in ("on_fence_requested", "on_fence_cleared",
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
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
