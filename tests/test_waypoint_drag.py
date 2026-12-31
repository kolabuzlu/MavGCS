"""A waypoint held and dragged to another place on the map.

Asked for by the pilot on 2026-12-29. In three parts:

1. The page: what is a drag of the waypoint, and what goes on being a click
   on it or a drag of the map; and that it is marked until it is sent.
2. The link, against an aircraft that answers as ArduPlane does. Two things
   were seen in SITL (4.7.3): given a new place for the waypoint it was
   flying to, the aircraft flew on to the old one; and an Update from LOITER
   took the place in the mission away, so AUTO went back to waypoint 1.
   And the faults of the check of 2026-12-29, each seen there too.
3. The window: what is remembered, and what Update sends.
"""

import math
import os
import re
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

import app_paths
import fpv_view
import main as app_main
import map_view
import mavlink_link
import terrain_provider
from mavlink_link import PLANE_MODES, MavlinkLink
from scripted_plane import AUTO, LOITER, M, Plane

RTL = PLANE_MODES["RTL"]
fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


app = QApplication.instance() or QApplication(sys.argv)
PAGE = map_view.LEAFLET_HTML


def function_source(name):
    """One named function of the page. None of these has a brace in a string
    or a comment, so counting them is enough."""
    m = re.search(r"\nfunction %s\s*\(" % name, PAGE)
    i = PAGE.index("{", m.start())
    depth = 0
    while True:
        depth += {"{": 1, "}": -1}.get(PAGE[i], 0)
        i += 1
        if not depth:
            return PAGE[m.start():i]


print("")
print("1. the page")
engine = QJSEngine()
loaded = engine.evaluate(r"""
var moved = [], cleared = 0, closed = 0, timers = [], mapDrags = true;
var bridge = {waypointMoved: function (id, a, o) { moved.push([id, a, o]); }};
function setTimeout(f, ms) { timers.push([f, ms]); return timers.length; }
function clearTimeout(n) { if (timers[n - 1]) { timers[n - 1][0] = null; } }
function elapse(ms) {
    var due = timers;
    for (var i = 0; i < due.length; i++) {
        if (due[i][0] && due[i][1] <= ms) {
            var f = due[i][0]; due[i][0] = null; f();
        }
    }
}
var classes = {add: function () {}, remove: function () {}};
var L = {DomUtil: {disableTextSelection: function () {},
                   enableTextSelection: function () {}}};
// One pixel is a hundredth of a degree.
var map = {
    dragging: {disable: function () { mapDrags = false; },
               enable: function () { mapDrags = true; }},
    getContainer: function () { return {classList: classes}; },
    getSize: function () { return {x: 1000, y: 800}; },
    closePopup: function () { closed += 1; },
    removeLayer: function () {},
    latLngToContainerPoint: function (p) {
        return {x: p.lng * 100, y: 800 - p.lat * 100}; },
    containerPointToLatLng: function (p) {
        return {lat: (800 - p[1]) / 100, lng: p[0] / 100}; }
};
function setLegClearances() { cleared += 1; }
function refreshWpIcon(m) { m.drawn = wpIsDirty(m); }
function refreshWaypointIcons() {
    sentLayers.forEach(function (m) { if (m._wpId) { refreshWpIcon(m); } }); }
function refreshActButton() {}
function Line() { this.at = null; }
Line.prototype.setLatLngs = function (p) {
    this.at = p.map(function (q) { return [q.lat, q.lng]; }); };
function Point(id, lat, lng, sent) {
    this._wpId = id; this.p = {lat: lat, lng: lng}; this._wpSent = sent;
    this._wpAlt = 100; this._wpCmd = 'WAYPOINT'; this.el = null;
    this.on = function (what, f) { this.down = f; };
    this.getLatLng = function () { return this.p; };
    this.setLatLng = function (p) { this.p = p; };
    this.held = false;
    var me = this;
    this.getElement = function () { return {classList: {
        toggle: function (c, on) { me.held = on; }}}; };
    wireWaypointDrag(this);
}
var wpHeld = false, wpPress = null, wpDropped = false;
var WP_HOLD_MS = %s, WP_STILL_PX = %s;
var fenceLegLayers = [], replacedLayers = [], legWarningLayers = [];
""" % (re.search(r"WP_HOLD_MS = (\d+)", PAGE).group(1),
       re.search(r"WP_STILL_PX = (\d+)", PAGE).group(1))
    + "\n".join(map(function_source, (
        "wireWaypointDrag", "showWaypointHeld", "holdWaypoint",
        "dragWaypoint", "dropWaypoint", "redrawRouteOf", "wpIsDirty",
        "wpIsMoved", "noteMissionSending", "markMissionSent",
        "lonBeside", "realLon")))
    + r"""
var a = new Point(1, 1, 1, true), b = new Point(2, 2, 2, true);
var c = new Point(3, 3, 3, false), d = new Point(4, 4, 4, false);
var sentLine = new Line(), waypointLine = new Line();
var sentLayers = [a, b, sentLine], waypointMarkers = [c, d];
var allWaypointLayers = [a, b, sentLine, c, d, waypointLine];
function down(m, x, y, more) {
    var e = {button: 0, shiftKey: false, clientX: x, clientY: y};
    for (var k in more || {}) { e[k] = more[k]; }
    m.down({originalEvent: e});
}
function move(x, y, buttons) {
    dragWaypoint({clientX: x, clientY: y,
                  buttons: buttons === undefined ? 1 : buttons}); }
""")
if loaded.isError():
    raise SystemExit("the page did not load: " + loaded.toString())


def js(expression):
    value = engine.evaluate(expression)
    if value.isError():
        raise RuntimeError(value.toString())
    return value.toVariant()


def told():
    got = js("var t = moved; moved = []; t")
    return [[int(t[0]), round(t[1], 6), round(t[2], 6)] for t in got]


js("down(d, 500, 500); dropWaypoint(); elapse(1000)")
note("a click is a click: nothing moved, nothing held",
     told() == [] and js("closed") == 0 and js("mapDrags && !wpDropped"))
js("down(d, 500, 500); move(530, 500); elapse(1000); move(560, 500);"
   "dropWaypoint()")
note("a press that moves at once drags the map, as it did",
     told() == [] and js("mapDrags && d.p.lat === 4 && d.p.lng === 4"))
js("down(d, 500, 500); elapse(1000)")
note("held: marked, and the map does not come along",
     js("d.held && !mapDrags"))
js("move(501, 501); dropWaypoint()")
note("a slow click with a hand that is not still opens the popup, as it did",
     told() == [] and js("mapDrags && !d.held && !wpDropped && closed === 0"))
js("down(d, 500, 500, {button: 2}); elapse(1000); move(600, 500);"
   "dropWaypoint()")
note("the right button does not", told() == [])
js("down(d, 500, 500); elapse(1000); move(600, 450)")
note("held and dragged: it goes along, with the line of its own route",
     js("d.p.lat === 4.5 && d.p.lng === 5")
     and js("waypointLine.at.join('/')") == "3,3/4.5,5"
     and js("sentLine.at") is None, js("waypointLine.at.join('/')"))
note("and nothing is told before it is let go", told() == [])
js("dropWaypoint()")
note("let go: told once, where it is", told() == [[4, 4.5, 5]])
note("the click that comes with that is not one", js("wpDropped"))
js("elapse(0)")
note("and the next click is", js("!wpDropped && mapDrags && !d.held"))
js("down(d, 500, 450); elapse(1000); move(9000, -9000); dropWaypoint();"
   "elapse(0)")
note("not out of the map", told() == [[4, 8, 10]])
js("down(d, 900, 100); elapse(1000); move(800, 200); move(300, 700, 0)")
note("the button let go where the page did not see it: it ends there",
     told() == [[4, 7, 9]] and js("wpPress") is None and js("mapDrags"))
js("elapse(0); down(d, 800, 100); elapse(1000); move(700, 200);"
   "waypointMarkers = [c]; allWaypointLayers = [a, b, sentLine, c, waypointLine];"
   "dropWaypoint(); elapse(0)")
note("cleared under the hand: nothing is told", told() == [])

js("noteMissionSending([[1, 100, 'WAYPOINT', [1, 1]],"
   " [2, 100, 'WAYPOINT', [2, 2]]]); markMissionSent()")
note("on the aircraft: not marked", js("!a.drawn && !b.drawn"))
js("down(b, 200, 600); elapse(1000); move(250, 600); dropWaypoint();"
   "elapse(0)")
note("dragged: marked as not sent, that one only",
     js("b.drawn && !a.drawn") and told() == [[2, 2, 2.5]]
     and js("sentLine.at.join('/')") == "1,1/2,2.5")
js("noteMissionSending([[1, 100, 'WAYPOINT', [1, 1]],"
   " [2, 100, 'WAYPOINT', [2, 2.5]]])")
js("down(b, 250, 600); elapse(1000); move(300, 600); dropWaypoint();"
   "elapse(0); markMissionSent()")
note("dragged on while Update is on its way: still marked", js("b.drawn"))
js("down(b, 300, 600); elapse(1000); move(250, 600); dropWaypoint(); elapse(0)")
note("back where the aircraft has it: not marked", js("!b.drawn"))
js("var others = {_wpEnds: [c, d]}, its = {_wpEnds: [a, b]};"
   "legWarningLayers = [others, its];"
   "down(b, 250, 600); elapse(1000); move(300, 600)")
note("the red legs of the others stay, only those to and from it go",
     js("legWarningLayers.length === 1 && legWarningLayers[0] === others"))
js("dropWaypoint(); elapse(0)")
note("one of a type that is not made here cannot be dragged",
     "if (p[7]) { wireWaypointDrag(m); }" in PAGE)


# ---------------------------------------------------------------------------
MavlinkLink.MODE_RETRY_EVERY_S = 0.3
MavlinkLink.MODE_RETRY_FOR_S = 1.5
MavlinkLink.GOAL_EVERY_S = 0.3
MavlinkLink.LEG_HEARD_S = 0.1
ROUTE = [(40.0 + i / 100.0, 29.0, 100.0, "WAYPOINT") for i in range(1, 5)]
NEW = (40.02, 28.95)
HOME_M = Plane.HOME[2]


def moved_to(number, place=NEW, cmd="WAYPOINT", alt=100.0):
    route = list(ROUTE)
    route[number - 1] = place + (alt, cmd)
    return route


class Link:
    """A real link and a scripted aircraft, flying ROUTE in AUTO."""

    def __init__(self, on=2, route=ROUTE):
        self.plane = plane = Plane()
        mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
        self.link = MavlinkLink("scripted")
        self.said, self.done = [], []
        self.link.command_feedback.connect(
            self.said.append, Qt.ConnectionType.DirectConnection)
        self.link.mission_uploaded.connect(
            lambda: self.done.append(1), Qt.ConnectionType.DirectConnection)
        self.link.start()
        self.wait(lambda: "FENCE_TYPE" in self.link._fence_params)
        plane.report()
        plane.say(M.MAVLink_global_position_int_message(
            1000, int(40.0 * 1e7), int(28.99 * 1e7),
            int((HOME_M + 100) * 1000), 100000, 0, 0, 0, 0))
        self.wait(lambda: self.link._was_armed and self.link._vehicle_mode
                  and self.link._home_amsl is not None)
        self.link.upload_and_start_mission(route, 100.0)
        self.wait(lambda: self.link._vehicle_mode == "AUTO"
                  and self.link._mission_now == 1)
        if on != 1:
            self.at(on)
        self.clean()

    def clean(self):
        self.plane.heard.clear()
        self.said.clear()
        self.done.clear()

    def wait(self, ready, seconds=5.0):
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return True
            time.sleep(0.01)
        return bool(ready())

    def number(self):
        """MISSION_CURRENT, as it comes every second."""
        self.plane.say(M.MAVLink_mission_current_message(self.plane.place))

    def at(self, seq):
        self.plane.set_out(seq)
        self.number()
        self.wait(lambda: self.link._mission_now == seq)

    def update(self, route, moved):
        self.link.upload_and_start_mission(route, 100.0, restart=False,
                                           moved=moved)
        self.wait(lambda: self.done and self.link._mission_state is None)

    def settle(self, seconds=2.5):
        """Until nothing is asked any more, the numbers coming in."""
        end = time.time() + seconds
        while time.time() < end and self.link._turn is not None:
            self.number()
            time.sleep(0.1)
        time.sleep(0.1)
        return self.link._turn is None

    def asked(self):
        return [m.seq for m in self.plane.sent("MISSION_SET_CURRENT")]

    def heights(self):
        return [m.z for m in self.plane.sent("MISSION_ITEM")]

    def flies_to(self):
        """Where, and how high above home."""
        lat, lon, alt = self.plane.goal
        return (round(lat, 6), round(lon, 6)), round(alt - HOME_M)

    def last(self, text):
        return self.wait(lambda: any(text in s for s in self.said), 0.5)

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.link.stop()


# What the ground is like is answered later, and can come in meanwhile.
engine.evaluate(r"""
var drawnLegs = [];
L.polyline = function (ends) {
    var line = {addTo: function () { return line; },
                bindTooltip: function () {}};
    drawnLegs.push(ends); return line; };
function clearancesOf() { return [a, b, c, d].map(function (m) {
    return m._clearance === undefined ? null : m._clearance; }); }
""" + "\n".join(map(function_source, (
    "underTheHand", "setLegClearances", "setWaypointClearances"))))
ANSWER = "setWaypointClearances([[1, 50], [2, 60], [3, 70], [4, -5]]);"
LEGS = "drawnLegs = []; setLegClearances([[1, 2, -3], [3, 4, -5]]);"
js("allWaypointLayers = [a, b, sentLine, c, d, waypointLine];" + ANSWER + LEGS)
note("the ground's answer: every point has its own, and both legs are drawn",
     list(js("clearancesOf()")) == [50, 60, 70, -5]
     and js("drawnLegs.length") == 2, js("clearancesOf()"))
js("down(d, 500, 500); elapse(1000); move(600, 450);" + ANSWER + LEGS)
note("it comes in with one in the hand: not said of that one, which has left "
     "the place, nor of its leg",
     list(js("clearancesOf()")) == [50, 60, 70, None]
     and js("drawnLegs.length") == 1 and js("d._belowTerrain") is False,
     js("clearancesOf()"))
js("dropWaypoint(); elapse(0);" + ANSWER + LEGS)
note("let go, the next answer is about it again",
     js("d._clearance") == -5 and js("drawnLegs.length") == 2)


class SlowGround:
    """Flat at 100 m, a hill of 400 m east of 30, and slow the first time."""

    def __init__(self):
        self.asked, self.go = threading.Event(), threading.Event()

    def elevation(self, _lat, lon):
        self.asked.set()
        self.go.wait(5.0)
        return 400.0 if lon > 30.0 else 100.0

    def retry_pending(self):
        return False


for what, second, late, last in (
        ("dragged onto a hill", (2, 40.0, 30.5, 100.0),
         [(1, 200.0), (3, 200.0)], -100.0),
        ("given another height", (2, 40.0, 29.2, 10.0),
         [(1, 200.0), (3, 200.0)], 110.0),
        ("nothing changed", (2, 40.0, 29.2, 100.0),
         [(1, 200.0), (2, 200.0), (3, 200.0)], 200.0)):
    judge, ground, got = terrain_provider.WaypointTerrainWorker(), \
        SlowGround(), []
    judge._provider = ground
    judge.result_ready.connect(lambda c, legs: got.append((c, legs)),
                               Qt.ConnectionType.DirectConnection)
    judge.start()
    route = [(1, 40.0, 29.1, 100.0), (2, 40.0, 29.2, 100.0),
             (3, 40.0, 29.3, 100.0)]
    judge.check(200.0, route)
    ground.asked.wait(5.0)
    judge.check(200.0, [route[0], second, route[2]])
    judge.again()
    ground.go.set()
    end = time.time() + 5.0
    answers = 1 if len(late) == 3 else 2
    while time.time() < end and len(got) < answers:
        time.sleep(0.02)
    judge.stop()
    note("a slow answer, and one %s meanwhile: the others have it at once, "
         "that one only what is true of it" % what,
         len(got) >= answers and got[0][0] == late
         and dict(got[-1][0]).get(2) == last
         and len(got[0][1]) == (2 if len(late) == 3 else 0), got[:1])

print("")
print("2. the link")
OLD = ROUTE[1][:2]
FAR = (40.05, 28.9)
with Link() as it:
    it.update(moved_to(2), {2: OLD})
    note("the one it is flying to was moved: it is sent there, and that is "
         "said", it.last("Turning to the new place of waypoint 2")
         # The order goes out just after it is said.
         and it.wait(lambda: it.asked() == [2]
                     and it.flies_to()[0] == NEW, 0.5),
         (it.asked(), it.said[-1:]))
    note("it flies there: asked for once",
         it.settle() and it.asked() == [2], it.asked())
    note("no mode is sent", not [
        m for m in it.plane.sent("COMMAND_LONG", "SET_MODE")
        if m.get_type() == "SET_MODE"
        or m.command == M.MAV_CMD_DO_SET_MODE])
    n = it.plane.goal_asked
    time.sleep(0.7)
    note("and it is not asked where it flies to for ever",
         it.plane.goal_asked == n <= 3, n)
    note("nor is the answer to that shown to the pilot",
         not any("REQUEST_MESSAGE" in s for s in it.said), it.said)
    note("and ACT knows the new place",
         it.link.fly_to_mission_item(1, *ROUTE[0][:2]))

with Link() as it:
    it.plane.lose_next["MISSION_SET_CURRENT"] = 2
    it.update(moved_to(2), {2: OLD})
    note("lost on the way: asked again until it flies to the new place",
         it.settle() and it.asked() == [2, 2, 2]
         and it.flies_to()[0] == NEW, it.asked())
    note("and nothing is said of a failure",
         not any("Not confirmed" in s for s in it.said), it.said)

for lost in ("POSITION_TARGET_GLOBAL_INT", "MISSION_SET_CURRENT"):
    with Link() as it:
        (it.plane.lose_said if lost.startswith("POS")
         else it.plane.lose_next)[lost] = 99
        it.update(moved_to(2), {2: OLD})
        it.settle(5.0)
        note("%s never gets through: that is said" % lost,
             it.last("Not confirmed that the aircraft flies to the new place "
                     "of waypoint 2"), it.said[-1:])
        n = len(it.asked()), it.plane.goal_asked
        time.sleep(0.7)
        note("and it is not asked for ever",
             (len(it.asked()), it.plane.goal_asked) == n and n[0] <= 6, n)

for what in ("it is past it", "RTL from the transmitter", "RTL pressed here",
             "disarmed"):
    with Link() as it:
        it.plane.lose_next["MISSION_SET_CURRENT"] = 1
        it.update(moved_to(2), {2: OLD})
        it.wait(lambda: it.asked())
        if what == "it is past it":
            it.at(3)
        elif what == "RTL pressed here":
            it.link.set_mode("RTL")
        elif what == "disarmed":
            it.plane.report(armed=False)
        else:
            it.plane.report(mode=RTL)
        it.settle(1.0)
        note("%s: it is not turned back" % what,
             it.link._turn is None and len(it.asked()) == 1, it.asked())

# Seen in the simulator (4.7.3): the new place near, and the radio silent for
# seven seconds. By the time it was heard again it was past the new place.
with Link() as it:
    it.update(moved_to(2), {2: OLD})
    it.wait(lambda: it.asked())
    it.plane.lose_said["POSITION_TARGET_GLOBAL_INT"] = 2
    it.plane.set_out(3)                 # and MISSION_CURRENT not heard
    it.settle()
    note("past the new place with nobody hearing of it: not sent back to it",
         it.asked() == [2] and it.plane.place == 3, it.asked())

with Link(on=1) as it:
    it.plane.stop_asking_at = 2
    it.link.upload_and_start_mission(moved_to(2), 100.0, restart=False,
                                     moved={2: OLD})
    it.wait(lambda: it.plane.coming and len(it.plane.coming[2]) == 2)
    it.plane.set_out(2)                 # reads the old one, not heard yet
    it.plane.carry_on()
    it.wait(lambda: it.done)
    time.sleep(0.15)
    note("it set out for the old place while the new one was on its way: "
         "nothing is claimed before that is known",
         not it.asked() and not any("ontinuing" in s for s in it.said),
         it.said)
    it.settle()
    note("and then it is sent to the new one",
         it.asked() == [2] and it.flies_to()[0] == NEW
         and it.last("Turning to the new place of waypoint 2"),
         (it.asked(), it.flies_to()))

with Link() as it:
    it.plane.lose_next["MISSION_SET_CURRENT"] = 1
    it.update(moved_to(2), {2: OLD})
    it.wait(lambda: it.asked())
    it.done.clear()
    it.update(moved_to(2), {})
    it.settle()
    note("Update pressed again before a lost order was repeated: the turn is "
         "not forgotten", it.flies_to()[0] == NEW, it.flies_to())
with Link() as it:
    it.plane.lose_next["MISSION_SET_CURRENT"] = 1
    it.update(moved_to(2), {2: OLD})
    it.wait(lambda: it.asked())
    it.done.clear()
    it.update(moved_to(2, FAR), {2: NEW})
    it.settle()
    note("nor if it was dragged on in between", it.flies_to()[0] == FAR,
         it.flies_to())

for metres in (3, 15, -20):
    near = (OLD[0], round(OLD[1] + metres / 85000.0, 7))
    with Link() as it:
        it.plane.lose_next["MISSION_SET_CURRENT"] = 1
        it.update(moved_to(2, near), {2: OLD})
        it.settle()
        note("moved by %d m only, the first order lost: it gets there, and "
             "nothing false is said" % metres,
             it.asked() == [2, 2] and abs(it.plane.goal[1] - near[1]) < 2e-7
             and not any("Not confirmed" in s for s in it.said),
             (it.asked(), it.said[-1:]))

with Link() as it:
    it.link.change_altitude(180.0)
    it.wait(lambda: it.heights())
    it.update(moved_to(2), {2: OLD})
    it.settle()
    note("sent to a height with Change Altitude: the turn keeps that, and it "
         "is said", it.flies_to() == (NEW, 180)
         and it.last("waypoint 2, at the ordered 180 m"),
         (it.flies_to(), it.said[-1:]))
with Link() as it:
    it.link.change_altitude(180.0)
    it.wait(lambda: it.heights())
    it.plane.lose_next["MISSION_ITEM"] = 2
    it.update(moved_to(2), {2: OLD})
    it.settle()
    note("also if that is lost on the way", it.flies_to() == (NEW, 180)
         and it.asked() == [2], (it.flies_to(), it.heights()))
with Link() as it:
    it.link.change_altitude(180.0)
    it.wait(lambda: it.heights())
    it.plane.lose_next["MISSION_ITEM"] = 99
    it.update(moved_to(2), {2: OLD})
    it.settle(5.0)
    note("and if it never gets there, that is said",
         it.last("Not confirmed that the aircraft keeps the ordered height"),
         it.said[-1:])
with Link() as it:
    it.plane.goal = (40.0177, 29.0288, HOME_M + 100.0)
    it.update(moved_to(2), {2: OLD})
    time.sleep(0.2)
    note("on 2, but to a place another ground station gave it: not judged "
         "before it is heard again", not it.asked() and not any(
             "leg" in s or "Turning" in s for s in it.said), it.said[-1:])
    end = time.time() + 1.5
    while time.time() < end and it.link._turn is not None:
        it.number()
        it.plane.report()
        time.sleep(0.05)
    note("still in AUTO and on 2: it is sent to the new place",
         it.asked() == [2] and it.flies_to() == (NEW, 100)
         and it.last("Turning to the new place of waypoint 2"),
         (it.asked(), it.said[-1:]))
with Link() as it:
    it.plane.mode = 12                      # LOITER, not heard of yet
    it.plane.goal = (40.0177, 29.0288, HOME_M + 100.0)
    it.update(moved_to(2), {2: OLD})
    end = time.time() + 0.8
    while time.time() < end:
        it.number()
        time.sleep(0.05)
    it.plane.report()
    time.sleep(0.3)
    note("in LOITER by the transmitter, which nobody has heard: nothing is "
         "sent", not it.asked() and it.link._turn is None
         and not any("Turning" in s for s in it.said), it.said[-1:])
RTL = 11
for what in ("on to the next, its number not heard yet",
             "on to the next, and that is heard", "RTL, not heard of yet"):
    with Link() as it:
        it.link.change_altitude(180.0)
        it.wait(lambda: it.heights())
        it.plane.lose_next["MISSION_ITEM"] = 1
        it.update(moved_to(2), {2: OLD})
        it.wait(lambda: len(it.heights()) == 2)     # the second was lost
        if what.startswith("RTL"):
            it.plane.mode, it.plane.goal = RTL, Plane.HOME[:2] + (
                HOME_M + 100.0,)
        else:
            it.plane.set_out(3)
            if what.endswith("is heard"):
                it.link._leg_alt = it.link._leg_alt[:2] + (time.time() + 9,)
                it.number()
        it.wait(lambda: it.link._turn is None, 2.5)
        time.sleep(0.2)
        note("that lost, and the aircraft goes %s: the height was for the leg "
             "that is over" % what, it.flies_to()[1] == 100
             and len(it.heights()) == 2 and it.asked() == [2]
             and it.link._turn is None, (it.flies_to(), it.heights()))


class SlowPort(Plane):
    """RTL takes a moment to be written, and just then it is heard where the
    aircraft flies to."""

    def write(self, data):
        for msg in M.MAVLink(None).parse_buffer(bytes(data)) or []:
            if msg.get_type() == "COMMAND_LONG" and msg.param2 == RTL:
                self.lose_said.clear()
                self.say_goal()
                time.sleep(0.05)
        super().write(data)


fast, Plane = Plane, SlowPort
for ordered in (False, True):
    with Link() as it:
        if ordered:
            it.link.change_altitude(180.0)
            it.wait(lambda: it.heights())
        it.plane.lose_said["POSITION_TARGET_GLOBAL_INT"] = 99
        it.update(moved_to(2), {2: OLD})
        it.clean()
        it.link.set_mode("RTL")
        time.sleep(0.4)
        note("RTL by button at that very moment%s: nothing follows it" % (
            ", a height ordered" if ordered else ""), it.plane.mode == RTL
             and not it.asked() and not it.heights()
             and not any("Turning" in s for s in it.said),
             (it.asked(), it.heights(), it.said[-2:]))
Plane = fast
with Link() as it:
    it.plane.lose_next["MISSION_SET_CURRENT"] = 1
    it.update(moved_to(2), {2: OLD})
    it.wait(lambda: it.asked())
    it.link.change_altitude(160.0)
    it.settle()
    note("a height ordered while the turn is repeated is not undone by that",
         it.flies_to() == (NEW, 160), (it.flies_to(), it.heights()))
with Link() as it:
    it.update(moved_to(2, alt=130.0), {2: OLD})
    it.settle()
    note("none ordered: the waypoint's own height, and no order for one",
         it.flies_to() == (NEW, 130) and not it.heights())
with Link(on=1) as it:
    it.link.change_altitude(180.0)
    it.wait(lambda: it.heights())
    time.sleep(0.15)
    it.at(2)
    it.clean()
    it.update(moved_to(2), {2: OLD})
    it.settle()
    note("ordered on the leg before: it is over with that leg",
         it.flies_to() == (NEW, 100) and not it.heights(), it.flies_to())
with Link() as it:
    it.plane.lose_next["MISSION_ITEM"] = 1
    it.link.change_altitude(180.0)
    time.sleep(0.2)
    it.clean()
    it.update(moved_to(2), {2: OLD})
    it.settle()
    note("the aircraft never got that order: it is not climbed by the turn, "
         "and that is said", it.flies_to() == (NEW, 100)
         and it.last("at the height the waypoint has"), it.said[-1:])

MavlinkLink.LEG_HEARD_S = 0.3
with Link(on=1) as it:
    it.plane.set_out(2)                 # and that is not heard
    it.link.change_altitude(180.0)
    it.wait(lambda: it.heights())
    time.sleep(0.5)
    it.number()
    it.wait(lambda: it.link._mission_now == 2)
    it.update(moved_to(2), {2: OLD})
    it.settle()
    note("ordered as the leg had just changed, unheard: it is for this one, "
         "and the turn keeps it", it.flies_to() == (NEW, 180)
         and it.last("waypoint 2, at the ordered 180 m"),
         (it.flies_to(), it.said[-1:]))
with Link(on=1) as it:
    it.link.change_altitude(180.0)
    it.wait(lambda: it.heights())
    time.sleep(0.5)
    it.number()
    time.sleep(0.1)
    it.at(2)
    note("the number before still heard after it: over with that leg",
         it.link._leg_alt is None)
MavlinkLink.LEG_HEARD_S = 0.1
for lost, by in ((True, "Start"), (False, "Start"), (True, "AUTO")):
    with Link() as it:
        if by == "Start":
            it.plane.set_out(1)
        it.plane.report(mode=LOITER)
        it.wait(lambda: it.link._vehicle_mode == "LOITER")
        it.clean()
        it.plane.lose_said["HEARTBEAT"] = 1
        if by == "Start":
            it.link.upload_and_start_mission(ROUTE, 100.0)
        else:
            it.link.set_mode("AUTO")
        it.wait(lambda: it.plane.mode == AUTO)
        it.link.change_altitude(180.0)
        it.wait(lambda: it.heights())
        unheard = it.link._vehicle_mode == "LOITER"
        if lost:                        # said before it had obeyed
            it.plane.mode = LOITER
            it.plane.report()
            it.plane.mode = AUTO
            time.sleep(0.1)
        it.plane.report()
        it.wait(lambda: it.link._vehicle_mode == "AUTO")
        on = it.plane.place
        it.number()
        it.wait(lambda: it.link._mission_now == on)
        it.wait(lambda: it.link._mission_state is None)
        time.sleep(0.2)
        it.clean()
        it.update(moved_to(on), {on: ROUTE[on - 1][:2]})
        it.settle()
        note("ordered after %s, before it is heard to be in AUTO%s: kept, "
             "and said" % (by, ", an old LOITER heard" if lost else ""),
             unheard and it.flies_to() == (NEW, 180)
             and it.last("at the ordered 180 m"),
             (unheard, it.flies_to(), it.said[-1:]))
with Link() as it:
    it.plane.goal = it.plane.goal[:2] + (HOME_M + 180.0,)
    it.update(moved_to(2), {2: OLD})
    it.settle()
    note("at a height that was not ordered here: going to the waypoint's is "
         "said", it.flies_to() == (NEW, 100)
         and it.last("at the height the waypoint has"), it.said[-1:])
with Link() as it:
    it.update(moved_to(2), {2: OLD})
    it.settle()
    note("at the waypoint's: nothing is said of heights", any(
        s == "Turning to the new place of waypoint 2" for s in it.said),
        it.said[-1:])
for command, turned in ((114, False), (183, False), (189, False), (20, True)):
    with Link() as it:
        extra = (0.0, 0.0, 0.0, "WAYPOINT", "RELATIVE",
                 (command, 3, (600.0, 0.0, 0.0, 0.0), 0, 0, 0.0))
        it.link.upload_and_start_mission(ROUTE + [extra], 100.0,
                                         restart=False)
        it.wait(lambda: it.done and it.link._mission_state is None)
        it.clean()
        it.update(moved_to(2) + [extra], {2: OLD})
        it.settle()
        note("a mission with command %d in it: %s" % (
            command, "turned as ever" if turned else
            "not turned, for that would skip some, and it is said"),
            it.asked() == ([2] if turned else [])
            and it.last("press LOITER, then AUTO") != turned,
            (it.asked(), it.said[-1:]))

with Link() as it:
    it.update(moved_to(3), {3: ROUTE[2][:2]})
    it.settle()
    note("another one was moved: the leg goes on as before, nothing is sent",
         not it.asked() and it.last("Continuing on the current leg")
         and any(s == "Mission updated (4 waypoints)" for s in it.said),
         it.said)
with Link() as it:
    it.update([p[:2] + (120.0,) + p[3:] for p in ROUTE], {})
    time.sleep(0.4)
    note("only heights: as before, and the aircraft is asked nothing",
         not it.asked() and not it.plane.goal_asked and it.last(
             "Mission updated (4 waypoints) - continuing on the current leg"))
with Link() as it:
    it.update(moved_to(2, cmd="LAND"), {2: OLD})
    it.settle()
    note("a landing is not turned aside, and that is said",
         not it.asked() and it.last("Still flying to where waypoint 2 was"),
         it.said[-1:])
LOOP = ROUTE + [ROUTE[0]]               # the last where the first is
with Link(on=5, route=LOOP) as it:
    it.update([NEW + ROUTE[0][2:]] + LOOP[1:], {1: ROUTE[0][:2]})
    it.settle()
    note("the first one moved, and the last, where that was, being flown to: "
         "it goes on to the last", not it.asked() and it.plane.place == 5,
         it.asked())

OTHER = [(41.0, 30.0, 100.0, "WAYPOINT"), (41.1, 30.0, 100.0, "WAYPOINT")]
for lost in (0, 1):
    with Link(on=1) as it:
        it.plane.lose_next["MISSION_SET_CURRENT"] = lost
        it.link.upload_and_start_mission(OTHER, 100.0)
        it.wait(lambda: it.done)
        it.settle()
        note("Start Mission in AUTO on waypoint 1, \"begin at 1\" %s: it "
             "flies to the 1 of this mission" % ("lost" if lost else "heard"),
             it.flies_to()[0] == OTHER[0][:2]
             and it.asked() == [1] * (1 + lost), (it.flies_to(), it.asked()))
        note("with nothing more to say about it",
             [s for s in it.said if not s.startswith("ACK:")][-1].endswith(
                 "starting AUTO"), it.said[-2:])
with Link(on=1) as it:
    it.plane.lose_next["MISSION_SET_CURRENT"] = 1
    it.plane.lose_said["POSITION_TARGET_GLOBAL_INT"] = 1
    it.link.upload_and_start_mission(OTHER, 100.0)
    it.wait(lambda: it.done)
    it.plane.set_out(2)                 # by itself, and not heard of
    it.settle()
    note("past that one by now: it is not turned back",
         it.asked() == [1] and it.plane.place == 2, it.asked())

for moved, name in (({3: ROUTE[2][:2]}, "moved in LOITER: AUTO goes on where "
                     "it was"),
                    ({}, "other places than the aircraft has: the clear goes "
                     "first, as before")):
    with Link() as it:
        it.plane.report(mode=LOITER)
        it.wait(lambda: it.link._vehicle_mode == "LOITER")
        it.update(moved_to(3), moved)
        cleared = len(it.plane.sent("MISSION_CLEAR_ALL"))
        note(name, (cleared, it.plane.place) == ((0, 2) if moved else (1, 0))
             and not it.asked(), (cleared, it.plane.place))
        note("and which of the two is said", it.last(
            "continuing on the current leg" if moved else
            "the aircraft lost its place, AUTO begins at waypoint 1"),
            it.said[-1:])
with Link() as it:
    it.plane.report(mode=LOITER)
    it.wait(lambda: it.link._vehicle_mode == "LOITER")
    it.update(moved_to(3), {3: ROUTE[2][:2]})
    it.clean()
    it.update(moved_to(4, FAR), {3: NEW, 4: ROUTE[3][:2]})
    note("and a second time", not it.plane.sent("MISSION_CLEAR_ALL")
         and it.plane.place == 2, it.plane.place)


# ---------------------------------------------------------------------------
print("")
print("3. the window")
settings, page = {}, []
app_paths.load_settings = app_main.load_settings = lambda: dict(settings)
app_paths.save_setting = app_main.save_setting = settings.__setitem__
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: page.append(script)
w = app_main.MainWindow("udp:127.0.0.1:14999")


class Aircraft:
    old_mission_kept = False

    def __init__(self):
        self.sent = []

    def upload_and_start_mission(self, items, alt, restart=True, moved=None):
        self.sent.append((items, moved))
        return True

    def mission_item_type(self, _seq):
        return "WAYPOINT"


w.link = link = Aircraft()
w._require_link = lambda: w.link
app_main.MissionStartDialog.ask = staticmethod(
    lambda *_a, **_k: (120.0, "RELATIVE", "RTL", True))


def places():
    return [(wp["lat"], wp["lon"]) for wp in w._sent_mission]


def moved_by_update():
    w.on_update_mission()
    return link.sent[-1][1]


for n, p in enumerate(ROUTE[:3]):
    w.on_waypoint_added(p[0], p[1], n + 1)
checked = []
w.wp_terrain_worker.check = lambda _home, points, _ends: checked.append(points)
again = []
w.wp_terrain_worker.again = lambda: again.append(len(checked))
w.map_view.waypoint_moved.emit(2, 41.0, 30.0)
note("one that is only drawn: it is there, and says no Update",
     (w._waypoint_queue[1]["lat"], w._waypoint_queue[1]["lon"]) == (41.0, 30.0)
     and w.command_label.text() == "Waypoint 2 moved", w.command_label.text())
w.on_start_mission()
note("the map took its marks down, so the ground is answered for again, "
     "even if nothing has changed", again == [1], again)
note("Start Mission sends that place",
     link.sent[-1][0][1][:2] == (41.0, 30.0) and link.sent[-1][1] is None)
w.on_waypoint_moved(1, 41.5, 30.5)
w.on_mission_uploaded()
checked.clear()
note("dragged while that was on its way: Update knows where the aircraft "
     "has it", moved_by_update() == {1: ROUTE[0][:2]}, link.sent[-1][1])
w.on_mission_uploaded()
note("and once it is aboard, nothing has moved", moved_by_update() == {})
w.on_mission_uploaded()
page.clear()
sent = len(link.sent)
w.on_waypoint_moved(3, 42.0, 31.0)
note("one the aircraft has: nothing is sent by that, and Update is asked for",
     len(link.sent) == sent
     and w.command_label.text() == "Waypoint 3 moved - press Update to send it",
     w.command_label.text())
note("its ground is looked at afresh",
     checked and [p[1:3] for p in checked[-1]] == places())
w.on_waypoint_moved(3, 42.5, 31.5)
note("Update without an answer, and once more: the place the aircraft has",
     moved_by_update() == {3: ROUTE[2][:2]}
     and moved_by_update() == {3: ROUTE[2][:2]}
     and link.sent[-1][0][2][:2] == (42.5, 31.5), link.sent[-1])
w.on_mission_uploaded()
w.on_waypoint_moved(3, 43.0, 32.0)
w.on_waypoint_moved(3, 42.5, 31.5)
note("dragged away and back: not moved", moved_by_update() == {})
w.on_mission_uploaded()
w.on_waypoint_moved(99, 1.0, 1.0)
note("one that is gone: nothing", moved_by_update() == {})

w.on_clear_waypoints()
for n, p in enumerate(ROUTE[:2]):
    w.on_waypoint_added(p[0], p[1], 11 + n)
w.on_start_mission()
w.on_waypoint_moved(12, 44.0, 33.0)
w.on_mission_start_failed()
note("dragged, and Start Mission came to nothing: drawn again, where it was "
     "dragged to",
     [(wp["lat"], wp["lon"], wp["alt"]) for wp in w._waypoint_queue]
     == [ROUTE[0][:2] + (None,), (44.0, 33.0, None)]
     and not any(k in wp for wp in w._waypoint_queue
                 for k in ("aboard_at", "sent_to")), w._waypoint_queue)

read = {"lat": 40.5, "lon": 29.5, "alt": 80.0, "cmd": "WAYPOINT",
        "frame": "RELATIVE",
        "raw": (16, 3, (1.0, 2.0, 3.0, 4.0), 405000000, 295000000, 80.0)}
other = dict(read, cmd="DO_CHANGE_SPEED",
             raw=(178, 0, (0.0, 22.0, 0.0, 0.0), 0, 0, 0.0))
w.on_clear_waypoints()
w._sent_mission = [
    {"id": 21, "lat": 40.4, "lon": 29.4, "alt": 80.0, "cmd": "WAYPOINT",
     "frame": "RELATIVE", "seq": 1},
    {"id": 22, "lat": 40.5, "lon": 29.5, "alt": 80.0, "cmd": "WAYPOINT",
     "frame": "RELATIVE", "seq": 3, "read": read, "before": [other],
     "after": []}]
w.on_waypoint_moved(22, 40.75, 29.25)
note("one that was read: named by the aircraft's number",
     w.command_label.text().startswith("Waypoint 3 moved"))
moved = moved_by_update()
items = link.sent[-1][0]
note("sent to its new place, with all it had, and what is between unchanged",
     moved == {3: (40.5, 29.5)} and items[1][5] == other["raw"]
     and items[2][5] == (16, 3, (1.0, 2.0, 3.0, 4.0), 407500000, 292500000,
                         80.0), (moved, items[2]))
w.link = None

print("")
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.stdout.flush()
if sys.platform == "win32":
    # os._exit has Windows unload the browser in the window as it runs, and
    # one time in ten that was a crash, with everything above passed.
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(
        ctypes.c_void_p(-1), 1 if fails else 0)
os._exit(1 if fails else 0)
