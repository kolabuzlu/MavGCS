"""Read, on the map: the mission and the fence that are on the aircraft.

Asked for by the user, 2026-12-28. The real MavlinkLink reads them from
tests/scripted_plane.py, which gives items back as ArduPlane 4.7.3 does
(checked against SITL the same day), and the window's own handlers put them
on a map that only keeps what it is told.

1. What comes back is what is aboard, and nothing aboard is changed.
2. Over a radio that loses messages, and one that dies.
3. A mission with items that are not made here: Update sends them back as
   they are.
4. The aircraft's own numbers, for ACT and for the waypoint being flown.
5. Update of a mission that was read.
6. The fence: every shape, and on only when the aircraft says so.
7. What is sent, cleared or changed during a read goes first.
8. A list is looked through twice: another ground station putting a new one
   aboard meanwhile left half of each on the map (SITL, 2026-12-28).
"""

import itertools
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
from scripted_plane import AUTO, LOITER, Plane

app = QCoreApplication.instance() or QApplication(sys.argv)
fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""))
    if not ok:
        fails.append(name)


MavlinkLink.PLAN_READ_EVERY_S = 0.15
Z = (0, 0, 0, 0)
HOME = (16, 0, Z, 40.66, 30.105, 1116.0)
PLAIN = [HOME, (16, 3, Z, 40.6612345, 30.1054321, 82.25),
         (16, 0, Z, 40.662, 30.107, 1200), (16, 10, Z, 40.663, 30.108, 82.3),
         (17, 3, Z, 40.664, 30.109, 100), (21, 3, Z, 40.665, 30.11, 0)]
# As Mission Planner makes them: a takeoff without a place, a jump, a speed.
MIXED = [HOME, (22, 3, (15, 0, 0, 0), 0, 0, 50), (16, 3, Z, 40.661, 30.106, 80),
         (178, 0, (0, 22, 0, 0), 0, 0, 0), (18, 3, (3, 0, 60, 1), 40.662, 30.107, 80),
         (16, 3, Z, 40.663, 30.107, 60), (177, 0, (2, 3, 0, 0), 0, 0, 0),
         (21, 3, Z, 40.665, 30.107, 0)]
BOX = [(40.65, 30.09), (40.65, 30.12), (40.67, 30.12), (40.67, 30.09)]


def corners(points, command=5001):
    return [(command, 0, (len(points), 0, 0, 0), a, b, 0) for a, b in points]


class Map:
    """What the map was told: method -> the arguments, each time."""

    def __init__(self):
        self.told = []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args: self.told.append((name, args))

    def last(self, name):
        for told, args in reversed(self.told):
            if told == name:
                return args[0]
        return None


class Window(app_main.MainWindow):
    """Its handlers, on this link, without its widgets."""

    def __init__(self, link):       # not MainWindow's: no window is built
        d = self.__dict__
        d.update(
            link=link, map_view=Map(), said=[], messages=[], updates=[],
            _waypoint_queue=[], _sent_mission=[], _active_wp_id=-1,
            _mission_seq=0, _mode="LOITER", _armed=True, _start_undo=None,
            _start_before=None, _mission_link=None, _mission_default_alt=None,
            _last_alt=100.0, _pending_fence=[], _fence_points=[],
            _read_fence=None, _read_over=[], _mission_unconfirmed=False,
            _fence_clicked=False, _fence_again=None,
            _read_ids=itertools.count(1000001),
            _last_fence_warning=([], []), _home_alt_amsl=1116.0)
        d["wp_terrain_worker"] = type("W", (), {
            "check": lambda self, *a: None,
            "again": lambda self: None})()
        d["waypoint_panel"] = type("P", (), {
            "set_can_update": lambda self, on: d["updates"].append(on),
            "set_count": lambda self, n: None})()
        d["messages_panel"] = type("T", (), {
            "add_message": lambda self, t, s: d["messages"].append(t)})()
        d["on_command_feedback"] = d["said"].append


class Aboard:
    """An aircraft with this mission and fence, and a window connected."""

    def __init__(self, mission=(), fence=(), mode=LOITER, armed=True, **params):
        self.plane = plane = Plane(**params)
        plane.items = {0: list(mission), 1: list(fence)}
        plane.mode, plane.armed = mode, armed
        mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
        self.link = link = MavlinkLink("scripted")
        self.window = window = Window(link)
        self.reads = []
        direct = Qt.ConnectionType.DirectConnection
        link.command_feedback.connect(window.said.append, direct)
        link.plan_read.connect(self.reads.append, direct)
        link.mission_uploaded.connect(
            lambda: (window.on_mission_uploaded(),
                     window.said.append("UPLOADED")), direct)
        link.start()
        self.wait(lambda: link._batt_params
                  and "FENCE_TYPE" in link._fence_params)
        plane.report()
        self.wait(lambda: link._was_armed == armed and link._vehicle_mode)
        window._mode = link._vehicle_mode
        time.sleep(0.05)
        plane.heard.clear()

    def wait(self, ready, seconds=5.0):
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return True
            time.sleep(0.005)
        return bool(ready())

    def read(self, seconds=5.0):
        """Read pressed, and what came of it shown."""
        self.reads.clear()
        self.window.on_read_pressed(False)
        if self.wait(lambda: self.reads, seconds):
            self.window.on_plan_read(self.reads[0])
            return True
        return False

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.link.stop()


READS = {"MISSION_REQUEST_LIST", "MISSION_REQUEST_INT", "PARAM_REQUEST_READ",
         "MISSION_ACK", "HEARTBEAT"}

print("")
print("1. what is aboard, and nothing changed")
with Aboard(PLAIN, corners(BOX), mode=AUTO, FENCE_ENABLE=1.0) as it:
    it.plane.place = 2
    it.window._mission_seq = 2
    drafts = [{"id": 7, "lat": 1.0, "lon": 2.0, "alt": None}]     # outside
    it.window._waypoint_queue = drafts
    ok = it.read()
    w, sent = it.window, {m.get_type() for m in it.plane.heard}
    note("only asked: no message that changes anything was sent",
         ok and sent <= READS, sorted(sent))
    note("the mission, the fence, the place in it: as they were",
         it.plane.items == {0: PLAIN, 1: corners(BOX)} and it.plane.place == 2
         and it.plane.params["FENCE_ENABLE"] == 1.0
         and it.plane.mode == AUTO)
    note("every waypoint, its height, what that is measured from, its type",
         [(p["lat"], p["lon"], p["alt"], p["cmd"], p["frame"], p["seq"])
          for p in w._sent_mission] == [
             (40.6612345, 30.1054321, 82.25, "WAYPOINT", "RELATIVE", 1),
             (40.662, 30.107, 1200.0, "WAYPOINT", "ABSOLUTE", 2),
             (40.663, 30.108, 82.3, "WAYPOINT", "TERRAIN", 3),
             (40.664, 30.109, 100.0, "LOITER", "RELATIVE", 4),
             (40.665, 30.11, 0.0, "LAND", "RELATIVE", 5)],
         [p["alt"] for p in w._sent_mission])
    note("on the map as sent, Update on, the one being flown marked",
         w.map_view.last("show_read_mission") == w._sent_mission
         and w.updates[-1] is True
         and w.map_view.last("set_active_waypoint")
         == w._sent_mission[1]["id"])
    note("the fence, and that it is on",
         w.map_view.last("show_read_fence") == [("in", BOX, 0.0)]
         and w.map_view.last("set_read_fence_state") == "on"
         and w._fence_points == BOX)
    note("the points only drawn stay", w._waypoint_queue is drafts
         and w.map_view.last("clear_waypoints") is None)
    note("said in a line", w.said[-1] == "Read from the aircraft: 5 waypoints, "
         "geofence with 4 corners (ON)", w.said[-1])
    it.plane.heard.clear()
    time.sleep(0.5)
    note("and then it is quiet",
         not it.plane.sent("MISSION_REQUEST_LIST", "MISSION_REQUEST_INT"))
for held, what in (([], "no list at all"), ([HOME], "home alone")):
    with Aboard(held, []) as it:
        it.window._sent_mission = [{"id": 3, "lat": 1.0, "lon": 2.0,
                                    "alt": 5.0}]
        it.read()
        w = it.window
        note("%s: none on the map either, and Update off" % what,
             w._sent_mission == [] and w.updates[-1] is False
             and w.map_view.last("show_read_mission") == []
             and w.map_view.last("show_read_fence") == []
             and w.said[-1] == "Read from the aircraft: no waypoints, "
             "no geofence", w.said[-1])

print("")
print("2. a poor radio")
with Aboard(PLAIN, corners(BOX)) as it:
    it.plane.lose_next = {"MISSION_REQUEST_LIST": 3, "MISSION_REQUEST_INT": 4}
    it.plane.lose_reads = {"FENCE_ENABLE": 2, "FENCE_TYPE": 1}
    note("asked again for what was lost, and whole", it.read()
         and len(it.window._sent_mission) == 5
         and it.window.said[-1].endswith("4 corners (OFF)"),
         it.window.said[-1])
with Aboard(PLAIN, corners(BOX)) as it:
    say = it.plane.say
    it.plane.say = lambda m: (say(m), say(m))   # each answer comes twice
    note("answers that come twice: each counted once", it.read()
         and [p["seq"] for p in it.window._sent_mission] == [1, 2, 3, 4, 5]
         and it.window._read_fence == [("in", BOX, 0.0)])
MavlinkLink.PLAN_READ_TRIES = 4
with Aboard(PLAIN, corners(BOX)) as it:
    before = it.window._sent_mission = [{"id": 3, "lat": 1.0, "lon": 2.0,
                                         "alt": 5.0}]
    it.plane.lose_next = {"MISSION_REQUEST_INT": 99}
    read = it.read(2.0)
    note("no answer half-way: nothing on the map changed, and it is said",
         not read and it.window._sent_mission is before
         and not it.window.map_view.told
         and it.window.said[-1].startswith("No answer about the mission"),
         it.window.said[-1])
    it.plane.lose_next = {}
    note("and pressed again it works", it.read()
         and len(it.window._sent_mission) == 5)
with Aboard(PLAIN, corners(BOX)) as it:
    it.window._fence_points = BOX
    it.plane.one_list_only = True
    it.read()
    note("a firmware with one list: the mission, and the fence left alone",
         len(it.window._sent_mission) == 5
         and it.window.map_view.last("show_read_fence") is None
         and it.window._fence_points == BOX
         and it.window.said[-1].endswith("no answer about the geofence"),
         it.window.said[-1])
with Aboard(PLAIN, corners(BOX)) as it:
    it.plane.lose_reads = {"FENCE_ENABLE": 99}
    it.read()
    note("no word on whether the fence is on: not shown as on",
         it.window.map_view.last("set_read_fence_state") == "unknown"
         and it.window._fence_points == []
         and it.window.said[-1].endswith("(ON or OFF not known)"),
         it.window.said[-1])
with Aboard(PLAIN, corners(BOX)) as it:
    it.plane.lose_next = {"MISSION_REQUEST_INT": 2}
    hear, broken = it.plane.recv_match, [True]

    def recv_match(*a, **k):
        if broken:
            broken.clear()
            raise ConnectionError("closed by the other end")
        return hear(*a, **k)

    it.window.on_read_pressed(False)
    it.plane.recv_match = recv_match
    it.wait(lambda: any("link broke during" in t for t in it.window.said))
    it.plane.recv_match = hear
    time.sleep(0.3)
    note("the link breaks: given up, and said",
         it.link._plan_read is None and not it.reads
         and any("link broke during" in t for t in it.window.said))
MavlinkLink.PLAN_READ_TRIES = 10

print("")
print("3. a mission with items that are not made here")


def aboard(plane):
    """The list held, as the aircraft would give it back now."""
    told, say = [], plane.say
    plane.say = told.append
    for seq in range(1, len(plane.items[0])):
        plane._give(0, seq)
    plane.say = say
    return [(m.command, m.frame, (m.param1, m.param2, m.param3, m.param4),
             m.x, m.y, round(m.z, 3)) for m in told]


def updated(it):
    it.plane.heard.clear()
    it.window.said.clear()
    it.window.on_update_mission()
    return it.wait(lambda: "UPLOADED" in it.window.said)


with Aboard(MIXED, []) as it:
    it.read()
    w, was = it.window, aboard(it.plane)
    note("the places are shown, with the aircraft's own numbers",
         [(p["seq"], p["cmd"]) for p in w._sent_mission] == [
             (2, "WAYPOINT"), (4, "LOITER_TURNS"), (5, "WAYPOINT"),
             (7, "LAND")], [p["seq"] for p in w._sent_mission])
    note("the others are named, and Update is on", w.updates[-1] is True
         and len(w.messages) == 1 and "TAKEOFF, DO CHANGE SPEED, LOITER "
         "TURNS, DO JUMP." in w.messages[0]
         and w.said[-1] == "Read from the aircraft: 4 waypoints, 3 other "
         "items, no geofence", w.said[-1])
    note("Update: the aircraft holds the very same mission",
         updated(it) and len(it.plane.sent("MISSION_ITEM_INT")) == 8
         and aboard(it.plane) == was, len(was))
    note("and counts the waypoints in it",
         "Updating 4-waypoint mission..." in w.said and any(
             t.startswith("Mission updated (4 waypoints)") for t in w.said),
         [t for t in w.said if "updat" in t.lower()])
    w.on_waypoint_alt_changed(w._sent_mission[2]["id"], 75.5)
    want = list(was)
    want[4] = want[4][:5] + (75.5,)
    note("one height changed: that one is new, and nothing else",
         updated(it) and aboard(it.plane) == want)
    w.on_waypoint_cmd_changed(w._sent_mission[2]["id"], "LOITER")
    want[4] = (17,) + want[4][1:]
    note("one type changed: the same", updated(it)
         and aboard(it.plane) == want)
    note("read again: the same places, and numbers", it.read()
         and [(p["seq"], p["cmd"], p["alt"]) for p in w._sent_mission] == [
             (2, "WAYPOINT", 80.0), (4, "LOITER_TURNS", 80.0),
             (5, "LOITER", 75.5), (7, "LAND", 0.0)])
    kept = w._sent_mission
    w._start_undo = (None, [({"id": 9, "alt": None}, {"id": 9, "alt": 1.0})])
    w._start_before = (kept, None, None)
    w._sent_mission = [{"id": 9, "lat": 1.0, "lon": 2.0, "alt": 1.0}]
    it.link.old_mission_kept = True
    w.on_mission_start_failed()
    note("back on the map after a Start that failed: whole, with Update",
         w._sent_mission is kept and w.updates[-1] is True
         and updated(it) and aboard(it.plane) == want)
SETTINGS = [HOME, (16, 3, (5, 0, 0, 0), 40.661, 30.106, 80),
            (16, 3, (0, 30, 20, 0), 40.662, 30.106, 80.123),
            (17, 3, (0, 0, -80, 0), 40.663, 30.106, 80),
            (60000, 3, (1.5, 2.5, 3.5, 4.5), 40.664, 30.106, 60),
            (21, 3, (30, 0, 0, 1), 40.665, 30.106, 0),
            (20, 0, Z, 0, 0, 0), (178, 0, (0, 18, 0, 0), 0, 0, 0)]
with Aboard(SETTINGS, []) as it:
    it.read()
    w, was = it.window, aboard(it.plane)
    note("a hold time, a radius, a circle, an abort height, a number nobody "
         "knows, and what comes after the last place: all kept",
         updated(it) and aboard(it.plane) == was and len(was) == 7)
    w.on_waypoint_alt_changed(w._sent_mission[0]["id"], 90.0)
    w.on_waypoint_cmd_changed(w._sent_mission[3]["id"], "WAYPOINT")
    want = list(was)
    want[0] = want[0][:5] + (90.0,)
    want[4] = (16, 3, (0, 0, 0, 0)) + want[4][3:]
    note("a new height keeps the hold time; a landing made a waypoint does "
         "not keep the abort height as one", updated(it)
         and aboard(it.plane) == want, aboard(it.plane)[0][2])
with Aboard([HOME, (22, 3, (15, 0, 0, 0), 0, 0, 50), (20, 0, Z, 0, 0, 0)],
            []) as it:
    it.read()
    note("nothing but items without a place: nothing to update",
         it.window._sent_mission == [] and it.window.updates[-1] is False
         and it.window.said[-1] == "Read from the aircraft: no waypoints, 2 "
         "other items, no geofence", it.window.said[-1])

print("")
print("4. ACT, and the waypoint being flown")
with Aboard(MIXED, [], mode=AUTO) as it:
    it.read()
    w = it.window
    ids = {p["seq"]: p["id"] for p in w._sent_mission}
    for seq, marked in ((4, ids[4]), (1, -1), (5, ids[5]), (99, -1)):
        w.on_mission_current(seq)
        note("aircraft on item %d: %s" % (
            seq, "that one is marked" if marked > 0 else "none is marked"),
            w.map_view.last("set_active_waypoint") == marked)
    w.on_waypoint_act(ids[5])
    it.wait(lambda: it.plane.sent("MISSION_SET_CURRENT"))
    note("ACT on the third marker, number 5: the aircraft is sent to item 5",
         [m.seq for m in it.plane.sent("MISSION_SET_CURRENT")] == [5]
         and it.plane.place == 5)
    it.plane.heard.clear()
    w.on_waypoint_act(ids[4])
    note("ACT on a type not known here: refused", not it.plane.sent(
        "MISSION_SET_CURRENT") and w.said[-1] == "ACT does not go to LOITER "
        "TURNS", w.said[-1])
    asked = []
    question = app_main.QMessageBox.question
    app_main.QMessageBox.question = lambda *a: (
        asked.append(a[2]) or app_main.QMessageBox.No)
    w.on_waypoint_act(ids[7])
    note("ACT on the landing asks first, as ever",
         len(asked) == 1 and "is a landing" in asked[0]
         and not it.plane.sent("MISSION_SET_CURRENT"))
    app_main.QMessageBox.question = question

print("")
print("5. Update of a mission that was read")
with Aboard(PLAIN[:4], []) as it:
    it.plane.place = 2
    it.read()
    w = it.window
    w._sent_mission[2]["alt"] = 90.0
    w.on_update_mission()
    it.wait(lambda: "UPLOADED" in w.said)
    got = it.plane.items[0]
    note("it is the same mission with the new height",
         [(i.command, i.frame, i.x, i.y, round(i.z, 2)) for i in got[1:]] == [
             (16, 3, 406612345, 301054321, 82.25), (16, 0, 406620000,
              301070000, 1200.0), (16, 10, 406630000, 301080000, 90.0)],
         [round(i.z, 2) for i in got[1:]])
    note("in flight, out of AUTO: the aircraft keeps its place in it",
         it.plane.place == 2 and not it.plane.sent("MISSION_CLEAR_ALL"))
with Aboard(PLAIN[:4], []) as it:
    it.plane.report(armed=False)        # landed
    it.wait(lambda: it.link._place_is_old)
    it.read()
    it.plane.report(armed=True)
    it.wait(lambda: it.link._was_armed)
    it.window.on_update_mission()
    it.wait(lambda: "UPLOADED" in it.window.said)
    note("read after a landing: the next flight begins at the first",
         len(it.plane.sent("MISSION_CLEAR_ALL")) == 1)

print("")
print("6. the fence")
ALL = (corners(BOX) + corners(BOX[:3], 5002)
       + [(5003, 0, (900, 0, 0, 0), 40.66, 30.105, 0),
          (5004, 0, (60, 0, 0, 0), 40.668, 30.1, 0),
          (5000, 0, Z, 40.661, 30.105, 0)])
with Aboard(PLAIN, ALL, FENCE_ENABLE=1.0) as it:
    it.read()
    w = it.window
    note("polygons, circles and the return point",
         w.map_view.last("show_read_fence") == [
             ("in", BOX, 0.0), ("out", BOX[:3], 0.0),
             ("in", [(40.66, 30.105)], 900.0),
             ("out", [(40.668, 30.1)], 60.0),
             ("return", [(40.661, 30.105)], 0.0)])
    note("the mission is not judged by a part of it", w._fence_points == []
         and w.said[-1].endswith("geofence with 4 zones (ON)"), w.said[-1])
with Aboard(PLAIN, corners(BOX) * 2) as it:
    it.read()
    note("two polygons one after the other are two",
         it.window._read_fence == [("in", BOX, 0.0)] * 2)
with Aboard(PLAIN, corners(BOX), FENCE_ENABLE=1.0, FENCE_TYPE=3.0) as it:
    it.read()
    note("on, but its type leaves polygons out: not in force",
         it.window.map_view.last("set_read_fence_state") == "ignored"
         and it.window.said[-1].endswith("(not in force)")
         and it.window._fence_points == [], it.window.said[-1])
with Aboard(PLAIN, corners(BOX)) as it:
    it.read()
    w = it.window
    off = w.map_view.last("set_read_fence_state")
    it.plane.params["FENCE_ENABLE"] = 1.0       # by another ground station
    it.plane._tell("FENCE_ENABLE")
    it.wait(lambda: it.link._fence_params["FENCE_ENABLE"] == 1.0)
    w.on_fence_enabled(True)
    note("off, and then switched on by somebody: shown as on",
         off == "off" and w.map_view.last("set_read_fence_state") == "on"
         and w._fence_points == BOX
         and w.map_view.last("set_fence_armed") is None)
    w.on_fence_erased()
    it.wait(lambda: it.plane.items[1] == [])
    note("Clear, held, removes a fence that was read as well",
         it.plane.items[1] == [] and w._read_fence is None
         and w._fence_points == [])

# In force or not beside FENCE_ENABLE: by command, or on arming with
# FENCE_AUTOENABLE. The aircraft has that in SYS_STATUS.
MavlinkLink.FENCE_WORD_AFTER_S = 0.0
for what, setting, kinds, enforced, want, words, judged in (
        ("switched off by command, FENCE_ENABLE still 1: off",
         1.0, 4.0, 0, "off", "(OFF)", []),
        ("switched on by itself on arming, FENCE_ENABLE still 0: on",
         0.0, 4.0, 4, "on", "(ON)", BOX),
        ("the same, with other fences in FENCE_TYPE: what it says, no more",
         0.0, 7.0, 7, "reported", "(a fence is ON, FENCE_ENABLE is 0)", BOX),
        ("the same, and the polygon not in FENCE_TYPE: not in force",
         0.0, 3.0, 3, "ignored", "(not in force)", []),
        ("on by both", 1.0, 4.0, 4, "on", "(ON)", BOX),
        ("off by both", 0.0, 4.0, 0, "off", "(OFF)", [])):
    with Aboard(PLAIN, corners(BOX), FENCE_ENABLE=setting,
                FENCE_TYPE=kinds) as it:
        it.plane.enforced = enforced
        it.plane.status()
        it.wait(lambda: it.link._fence_word is not None, 1.0)
        it.read()
        w = it.window
        note(what, w.map_view.last("set_read_fence_state") == want
             and words in w.said[-1] and w._fence_points == judged,
             w.said[-1])
with Aboard(PLAIN, corners(BOX)) as it:
    it.link.fence_word_update.connect(it.window.on_fence_word,
                                      Qt.ConnectionType.DirectConnection)
    it.plane.status()
    it.read()
    said = len(it.window.said)
    it.plane.enforced = 4               # armed, with FENCE_AUTOENABLE 3
    it.plane.status()
    it.wait(lambda: it.window.map_view.last("set_read_fence_state") == "on",
            1.0)
    note("read before that: the map follows, without a word",
         it.window.map_view.last("set_read_fence_state") == "on"
         and len(it.window.said) == said, it.window.said[said:])

print("")
print("8. somebody else sends a mission during the read")
OTHER = [HOME] + [(16, 3, Z, 40.7 + n / 1000.0, 30.2, 60) for n in range(5)]


def swapped(new, after, kind=0, first=PLAIN):
    """Read, with the list replaced once so many items have been given."""
    it = Aboard(first, corners(BOX))
    give, given = it.plane._give, []

    def then(which, seq):
        give(which, seq)
        given.append(which)
        if given.count(kind) == after and which == kind:
            it.plane.items[kind] = list(new)

    it.plane._give = then
    it.window.on_read_pressed(False)
    it.wait(lambda: it.reads or any(
        "changed by somebody" in t for t in it.window.said))
    if it.reads:
        it.window.on_plan_read(it.reads[0])
    it.link.stop()
    return it.window


for what, new, after, kind in (
        ("another one of the same length", OTHER, 2, 0),
        ("one height of the first waypoint", [HOME, PLAIN[1][:5] + (90.0,)]
         + PLAIN[2:], 3, 0),
        ("two more waypoints at its end", PLAIN + OTHER[1:3], 3, 0),
        ("the fence", corners([(a + 0.1, b) for a, b in BOX]), 2, 1)):
    w = swapped(new, after, kind)
    note("%s: said, and nothing of it on the map" % what,
         w.map_view.last("show_read_mission") is None and any(
             "changed by somebody during the read" in t for t in w.said),
         w.said)
NAN = float("nan")
ODD = [HOME, (16, 3, (0, 0, 0, NAN), 40.661, 30.106, 80)] + PLAIN[1:]
w = swapped(ODD, 99, first=ODD)
note("the same one, a setting of it not a number: shown",
     len(w._sent_mission) == 6 and "Read from the aircraft" in w.said[-1],
     w.said[-1])
with Aboard(PLAIN, corners(BOX)) as it:
    it.plane.lose_next = {}
    it.plane.heard.clear()
    it.read()
    asked = [m.seq for m in it.plane.sent("MISSION_REQUEST_INT")
             if m.mission_type == 0]
    note("each waypoint asked for twice, and no more than that",
         asked == [1, 2, 3, 4, 5] * 2, asked)

print("")
print("7. something else during a read")
with Aboard(PLAIN, corners(BOX)) as it:
    w = it.window
    it.plane.lose_next = {"MISSION_REQUEST_INT": 3}
    w.on_read_pressed(False)
    it.wait(lambda: it.plane.sent("MISSION_REQUEST_INT"))
    it.link.upload_and_start_mission([(40.7, 30.1, 50.0)], 50.0)
    it.wait(lambda: "UPLOADED" in w.said)
    time.sleep(0.5)
    note("Start Mission: sent whole, and the read is given up",
         len(it.plane.items[0]) == 2 and not it.reads
         and it.link._plan_read is None
         and w.map_view.last("show_read_mission") is None)
with Aboard(PLAIN, corners(BOX)) as it:
    w = it.window
    w.on_read_pressed(False)
    it.wait(lambda: it.reads)
    it.link.upload_fence(BOX[:3])       # before the window came to it
    w.on_plan_read(it.reads[0])
    note("read, and then a fence sent: the old one is not put on the map",
         not w.map_view.told and w._read_fence is None)
for dragged in (False, True):
    with Aboard(PLAIN, corners(BOX)) as it:
        w = it.window
        it.read()
        w.on_waypoint_moved(w._sent_mission[0]["id"], 40.75, 29.25)
        question = app_main.QMessageBox.question
        app_main.QMessageBox.question = lambda *a: app_main.QMessageBox.Yes
        it.reads.clear()
        w.said.clear()
        w.map_view.told.clear()
        it.plane.stop_asking_at = 2
        w.on_update_mission()
        w.on_read_pressed(False)
        app_main.QMessageBox.question = question
        it.wait(lambda: it.plane.coming and len(it.plane.coming[2]) == 2)
        on_its_way = it.link._mission_state is not None
        it.plane.carry_on()
        if dragged:
            it.wait(lambda: "UPLOADED" in w.said)
            w.on_waypoint_moved(w._sent_mission[0]["id"], 40.76, 29.26)
        it.wait(lambda: it.reads)
        w.on_plan_read(it.reads[0])
        changed = any("was changed during the read" in s for s in w.said)
        shown = w.map_view.last("show_read_mission") is not None
        note("pressed with an Update still on its way, %s" % (
            "and a point dragged after it: not lost, and said" if dragged
            else "that is accepted then: read, and shown"),
            on_its_way and "UPLOADED" in w.said and changed == dragged
            and shown != dragged, (on_its_way, w.said[-2:]))
with Aboard(PLAIN, corners(BOX)) as it:
    w = it.window
    w._sent_mission = [{"id": 3, "lat": 1.0, "lon": 2.0, "alt": 5.0}]
    w.on_read_pressed(False)
    w._sent_mission[0]["alt"] = 60.0    # typed on the map meanwhile
    it.wait(lambda: it.reads)
    w.on_plan_read(it.reads[0])
    note("a height typed during it: not lost, and said",
         w._sent_mission[0]["alt"] == 60.0 and not w.map_view.told
         and "changed during the read" in w.said[-1], w.said[-1])
with Aboard(PLAIN, corners(BOX)) as it:
    w = it.window
    it.plane.lose_next = {"MISSION_REQUEST_INT": 2}
    w.on_read_pressed(False)
    w.on_read_pressed(False)
    it.wait(lambda: it.reads)
    note("pressed twice: read once",
         "Already reading from the aircraft" in w.said and len(it.reads) == 1)
with Aboard(PLAIN, corners(BOX)) as it:
    asked = []
    question = app_main.QMessageBox.question
    for answer, reads in ((app_main.QMessageBox.No, 0),
                          (app_main.QMessageBox.Yes, 1)):
        app_main.QMessageBox.question = lambda *a: asked.append(a) or answer
        it.window.on_read_pressed(True)
        it.wait(lambda: it.reads, 1.0 if reads else 0.4)
        note("changes on the map not sent yet: asked, and %s" % (
            "Yes reads" if reads else "No does nothing"),
            len(it.reads) == reads and len(asked) == reads + 1)
    app_main.QMessageBox.question = question
with Aboard(MIXED, []) as it:
    # The clear at the head of an Update arrives and the rest does not: the
    # aircraft has nothing now, and what was in it is on the map alone.
    it.read()
    w, kept = it.window, it.window._sent_mission
    it.plane.lose_next = {"MISSION_COUNT": 99}
    it.link._mission_aboard = None      # as after a landing
    w.on_update_mission()
    it.wait(lambda: it.link._mission_state == "uploading")
    it.link._mission_deadline = 0.0
    it.wait(lambda: any("timed out" in t for t in w.said))
    asked = []
    app_main.QMessageBox.question = lambda *a: (
        asked.append(a[2]) or app_main.QMessageBox.No)
    w.on_read_pressed(False)
    app_main.QMessageBox.question = question
    note("an Update that did not get through: asked, though nothing was "
         "typed", len(asked) == 1 and "if that is nothing" in asked[0]
         and it.link._plan_read is None and w._sent_mission is kept)
    it.plane.lose_next = {}
    note("and Update pressed again puts all of it back", updated(it)
         and [i[0] for i in aboard(it.plane)] == [i[0] for i in MIXED[1:]],
         w.said)
    asked.clear()
    app_main.QMessageBox.question = lambda *a: asked.append(a)
    note("confirmed: not asked any more", it.read() and not asked)
    app_main.QMessageBox.question = question

print("")
if fails:
    print("%d FAILED:" % len(fails))
    for name in fails:
        print("  - " + name)
    sys.exit(1)
print("all passed")
