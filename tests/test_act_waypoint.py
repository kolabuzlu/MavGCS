"""ACT, in a waypoint's popup: fly to this waypoint now, and on from there.

Asked for by the pilot on 2026-12-27: flying to waypoint 1, ACT on waypoint 2
turns the aircraft to waypoint 2. In three parts:

1. The page: when ACT can be pressed, and that it asks for the right point.
2. The link, against an aircraft that answers as ArduPlane does: what is
   sent, what counts as done, and what is never repeated or sent at all.
   RTL wins over it, whoever asked for either and in whichever order.
3. The window: which waypoint that is, and the question before a landing.
"""

import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication, QMessageBox

import app_paths
import fpv_view
import main as app_main
import map_view
import mavlink_link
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
var asked = [], closed = 0, open = null;
var bridge = {waypointAct: function (id) { asked.push(id); }};
var map = {closePopup: function () { closed += 1; open = null; }};
var button = {disabled: true};
var document = {getElementById: function (id) {
    return id === 'wp-act-btn' && open ? button : null; }};
var wpDefaultAlt = 100, wpAltBeforeLand = null, wpActReady = false;
function wpFrameNote() { return ''; }
function wpTypeOptions() { return ''; }
function wpIsDirty() { return false; }
function refreshWpIcon() {}
function refreshWaypointIcons() {}
function point(id, sent) {
    var m = {_wpId: id, _wpNum: id, _wpAlt: 100, _wpCmd: 'WAYPOINT',
             _wpSent: sent, isPopupOpen: function () { return open === m; }};
    return m;
}
var a = point(1, true), b = point(2, true), c = point(3, false);
var allWaypointLayers = [{}, a, b, c], sentLayers = [a, b, {}];
function offered(m) { return !/ disabled>ACT</.test(wpPopupHtml(m)); }
""" + "\n".join(map(function_source, (
    "wpPopupHtml", "wpCanAct", "setWaypointActReady", "refreshActButton",
    "actWaypoint", "setActiveWaypoint", "markMissionSent"))))
if loaded.isError():
    raise SystemExit("the page did not load: " + loaded.toString())


def js(expression):
    value = engine.evaluate(expression)
    if value.isError():
        raise RuntimeError(value.toString())
    return value.toVariant()


def offered():
    return [bool(js("offered(%s)" % m)) for m in "abc"]


note("every waypoint's window has ACT, next to Apply",
     all(js("/>Apply<.button> <button[^>]*>ACT</.test(wpPopupHtml(%s))" % m)
         for m in "abc"))
js("setWaypointActReady(true)")
note("not offered before the aircraft has accepted the mission",
     offered() == [False] * 3, offered())
js("markMissionSent(); setActiveWaypoint(1)")
note("in AUTO: offered on a waypoint it has and is not flying to",
     offered() == [False, True, False], offered())
js("setWaypointActReady(false)")
note("out of AUTO: on none", offered() == [False] * 3, offered())
js("setWaypointActReady(true); open = b; button.disabled = false;"
   "setWaypointActReady(false)")
note("a window that is open turns grey as AUTO ends",
     js("button.disabled") is True)
js("setWaypointActReady(true)")
note("comes back with it", js("button.disabled") is False)
js("setActiveWaypoint(2)")
note("and turns grey once the aircraft flies to that very point",
     js("button.disabled") is True and offered() == [True, False, False])
js("setActiveWaypoint(1); actWaypoint(2)")
note("pressed: asks for that waypoint, once, and closes",
     js("asked.join() + '/' + closed") == "2/1", js("asked.join()"))


# ---------------------------------------------------------------------------
MavlinkLink.MODE_RETRY_EVERY_S = 0.3
MavlinkLink.MODE_RETRY_FOR_S = 1.5
ROUTE = [(40.0 + i / 100.0, 29.0, 100.0) for i in range(1, 4)]
ROUTE[2] += ("LAND",)


class Link:
    """A real link and a scripted aircraft, flying ROUTE in AUTO."""

    def __init__(self, fly=True):
        self.plane = plane = Plane()
        mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
        self.link = MavlinkLink("scripted")
        self.said, self.done = [], []
        self.link.command_feedback.connect(
            self.said.append, Qt.ConnectionType.DirectConnection)
        self.link.mission_uploaded.connect(
            lambda: self.done.append(1), Qt.ConnectionType.DirectConnection)
        self.link.start()
        # The first heartbeat only makes the connection.
        self.wait(lambda: "FENCE_TYPE" in self.link._fence_params)
        plane.report()
        self.wait(lambda: self.link._was_armed and self.link._vehicle_mode)
        if fly:
            self.link.upload_and_start_mission(ROUTE, 100.0)
            self.wait(lambda: self.link._vehicle_mode == "AUTO"
                      and self.link._mission_now == 1)
            self.clean()

    def clean(self):
        self.plane.heard.clear()
        self.said.clear()

    def wait(self, ready, seconds=5.0):
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return True
            time.sleep(0.01)
        return bool(ready())

    def act(self, seq):
        return self.link.fly_to_mission_item(seq, *ROUTE[seq - 1][:2])

    def asked(self):
        return [m.seq for m in self.plane.sent("MISSION_SET_CURRENT")]

    def confirmed(self, seq):
        return self.wait(lambda: "ACT waypoint %d: confirmed by the aircraft"
                         % seq in self.said)

    def at(self, seq):
        """The aircraft says by itself which waypoint it is flying to."""
        self.plane.place = seq
        self.plane.say(M.MAVLink_mission_current_message(seq))
        self.wait(lambda: self.link._mission_now == seq)

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.link.stop()


print("")
print("2. the link")
with Link() as it:
    sent = it.act(2)
    note("flying to 1, ACT on 2: the aircraft goes to 2, and it is said",
         sent and it.confirmed(2)
         and it.plane.place == 2, it.said)
    time.sleep(0.8)
    note("asked for once, and nothing else is sent: no mode, no mission",
         it.asked() == [2] and not it.plane.sent(
             "COMMAND_LONG", "MISSION_COUNT", "MISSION_CLEAR_ALL"),
         it.asked())
    it.clean()
    it.act(1)
    note("back to 1", it.confirmed(1))
    it.clean()
    note("on the one it is flying to: said, and nothing sent",
         not it.act(1) and not it.asked(), it.said)
    note("what the last one is, for the question before it",
         [it.link.mission_item_type(n) for n in range(5)]
         == [None, "WAYPOINT", "WAYPOINT", "LAND", None])

with Link() as it:
    it.plane.lose_next["MISSION_SET_CURRENT"] = 2
    it.act(2)
    note("lost on the way, twice: sent again until it is there",
         it.confirmed(2)
         and it.asked() == [2, 2, 2] and it.plane.place == 2, it.asked())

with Link() as it:
    it.plane.lose_next["MISSION_SET_CURRENT"] = 99
    it.act(3)
    note("never there: given up, and the pilot is told",
         it.wait(lambda: any("was not confirmed" in s for s in it.said)),
         it.said[-1:])
    n = len(it.asked())
    time.sleep(0.7)
    note("and not sent after that", len(it.asked()) == n and n <= 6, n)

with Link() as it:
    it.plane.lose_next["MISSION_SET_CURRENT"] = 99
    it.act(3)
    it.at(2)
    n = len(it.asked())
    time.sleep(0.7)
    note("the aircraft goes on by itself meanwhile: not turned round",
         len(it.asked()) == n
         and any("went on to waypoint 2" in s for s in it.said), it.said[-1:])

for how in ("from the transmitter", "pressed here"):
    with Link() as it:
        it.plane.lose_next["MISSION_SET_CURRENT"] = 99
        it.act(2)
        if how == "pressed here":
            it.link.set_mode("RTL")
        else:
            it.plane.report(mode=RTL)
        it.wait(lambda: it.link._wp_wanted is None)
        n = len(it.asked())
        time.sleep(0.7)
        note("RTL %s: it is not sent again" % how,
             len(it.asked()) == n and it.plane.mode == RTL, it.said[-1:])

with Link() as it:
    it.plane.lose_next["COMMAND_LONG"] = 1      # the RTL that is lost
    it.link.set_mode("RTL")
    note("RTL pressed and not there yet: ACT is refused",
         not it.act(2) and not it.asked(), it.said[-1:])
    note("and RTL still comes", it.wait(lambda: it.plane.mode == RTL))

for name, mode in (("LOITER", LOITER), ("RTL", RTL)):
    with Link() as it:
        it.plane.report(mode=mode)
        it.wait(lambda: it.link._vehicle_mode == name)
        note("in %s: refused, and nothing sent" % name,
             not it.act(2) and not it.asked() and it.plane.mode == mode,
             it.said[-1:])

with Link(fly=False) as it:
    it.plane.report(mode=AUTO)
    it.wait(lambda: it.link._vehicle_mode == "AUTO")
    note("a mission that was not sent on this connection: refused",
         not it.act(2) and not it.asked(), it.said[-1:])
    it.link.upload_and_start_mission(ROUTE, 100.0, restart=False)
    it.wait(lambda: it.done)
    it.at(1)
    it.clean()
    note("after Update it works",
         it.act(2) and it.confirmed(2))

with Link() as it:
    it.plane.stop_asking_at = 2
    it.link.upload_and_start_mission(ROUTE, 100.0, restart=False)
    it.wait(lambda: len(it.plane.sent("MISSION_ITEM_INT")) == 2)
    note("while an Update is on its way: refused",
         not it.act(2) and not it.asked(), it.said[-1:])
    it.plane.carry_on()
    it.wait(lambda: it.done[1:])
    it.at(1)
    note("and not after it", it.act(2) and it.wait(
        lambda: it.plane.place == 2))

with Link() as it:
    note("another place under the same number: refused",
         not it.link.fly_to_mission_item(2, 41.0, 30.0) and not it.asked())
    it.plane.report(armed=False)
    it.wait(lambda: not it.link._was_armed)
    it.plane.report(armed=True)
    it.wait(lambda: it.link._was_armed)
    note("the next flight of the same mission: it works",
         it.act(2) and it.wait(lambda: it.plane.place == 2))
    it.link.clear_mission()
    it.wait(lambda: it.link._vehicle_mode == "LOITER")
    it.plane.report(mode=AUTO)
    it.wait(lambda: it.link._vehicle_mode == "AUTO")
    it.link._clear_mode_request()
    it.clean()
    note("a mission that was cleared: refused",
         not it.act(1) and not it.asked(), it.said[-1:])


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
    types = [None, "WAYPOINT", "WAYPOINT", "LAND"]
    went = []

    def heard(self):
        return True

    def mission_item_type(self, seq):
        return self.types[seq]

    def fly_to_mission_item(self, *a):
        self.went.append(a)


def ready():
    return [s for s in page if s.startswith("setWaypointActReady")]


w.link = Aircraft()
w._sent_mission = [
    {"id": 7 + i, "lat": p[0], "lon": p[1], "alt": 100.0,
     "cmd": "LAND" if i == 2 else "WAYPOINT"} for i, p in enumerate(ROUTE)]
asked, answer = [], [QMessageBox.No]
QMessageBox.question = staticmethod(
    lambda _p, _t, text, *_a: (asked.append(text), answer[0])[1])

w.on_status({"armed": "YES", "mode": "AUTO"})
w.on_status({"armed": "YES", "mode": "AUTO"})
note("AUTO: the map is told once that ACT can be pressed",
     ready() == ["setWaypointActReady(true);"], ready())
w.on_status({"armed": "YES", "mode": "RTL"})
note("RTL: and that it cannot", ready()[1:] == ["setWaypointActReady(false);"])
w.on_status({"armed": "YES", "mode": "AUTO"})
page.clear()
w._reset_vehicle_state()
note("so it is when the link goes",
     ready() == ["setWaypointActReady(false);"], ready())
w.on_status({"armed": "YES", "mode": "AUTO"})
w.on_mission_current(1)
w.map_view.waypoint_act.emit(8)
note("ACT on the second point: waypoint 2, and no question",
     w.link.went == [(2,) + ROUTE[1][:2]] and not asked, w.link.went)
w.link.went.clear()
w.on_waypoint_act(9)
note("on a landing it asks first, and No is no",
     len(asked) == 1 and "land" in asked[0] and not w.link.went)
answer[0] = QMessageBox.Yes
w.on_waypoint_act(9)
note("Yes is yes", w.link.went == [(3,) + ROUTE[2][:2]])
w.link.went.clear()
asked.clear()
w._sent_mission[1]["cmd"] = "LAND"      # changed on the map, Update not pressed
w.on_waypoint_act(8)
note("a point only just made a landing: it asks too", len(asked) == 1)
w._sent_mission[1]["cmd"] = "WAYPOINT"
w.link.went.clear()
asked.clear()
answer[0] = QMessageBox.No
w.on_mission_current(3)
w.on_waypoint_act(7)
note("while it is landing: it asks before breaking that off",
     len(asked) == 1 and "break" in asked[0] and not w.link.went)
w.on_waypoint_act(99)
note("a waypoint that is not on the aircraft: nothing sent",
     not w.link.went and "not on the aircraft" in w.command_label.text())
w.link = None

print("")
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.stdout.flush()
if sys.platform == "win32":
    # As in test_waypoint_drag: os._exit has Windows unload the browser in the
    # window as it runs, and now and then that was a crash after "all passed".
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(
        ctypes.c_void_p(-1), 1 if fails else 0)
os._exit(1 if fails else 0)
