"""What the third deep test (2027-01-02) found between window and aircraft.

The numbers are those of its report. The real MainWindow and the real
MavlinkLink against tests/scripted_plane.py. Each part failed on V3.0.0.

2.  The fence stayed "armed" on the map after another ground station had
    deleted it, or with another aircraft at the other end.
3.  The mission was "on the plane" after it had been cleared there.
4.  Disconnect in the middle of an upload: the whole mission was shown as
    sent, and the aircraft had the first few waypoints.
5.  The one message that switches a new fence on lost: "SENDING" for good.
6.  A Change Speed or a loiter radius lost: never told, and the ACCEPTED of
    the one before it stood there as the answer.
18. A change of link in the middle of an upload ended the upload.

And what must not come of it: no order is sent twice, and nothing that an
aircraft does not say is made up.
"""

import collections
import os
import pathlib
import sys
import tempfile
import threading
import time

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

import ai_helper
import app_paths
import fpv_view
import main as app_main
import map_view
import mavlink_link
import tile_cache
from mavlink_link import MavlinkLink
from scripted_plane import AUTO, LOITER, M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % ascii(detail)[:300]) if detail != "" else ""),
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
lines, says = [], app_main.MainWindow.on_command_feedback
app_main.MainWindow.on_command_feedback = lambda self, text: (
    lines.append(text), says(self, text))[1]
app = QApplication.instance() or QApplication(sys.argv)
w = app_main.MainWindow("udp:127.0.0.1:14999")

MavlinkLink.LIMITS_EVERY_S = 0.3
MavlinkLink.FENCE_CONFIRM_S = 0.6
MavlinkLink.NO_ANSWER_S = 1.0
MavlinkLink.NO_FENCE_S = 1.0            # the waits of V3.0.0 are the others
ROUTE = [(40.0 + i / 100.0, 29.0, 100.0) for i in range(1, 7)]
BOX = [(40.0, 29.0), (40.1, 29.0), (40.1, 29.1), (40.0, 29.1)]
ON = "Aircraft confirms geofence ON"


class Aircraft(Plane):
    """It says of its mission what ArduPlane says from 4.5 on."""

    tells = True
    # Whether it knows where it is. Before that it has not loaded the fence
    # that it has stored, and says that there is none (load_from_storage in
    # AC_PolyFence_loader.cpp). None: it says nothing about it.
    placed = True
    ms = 100000

    def _there(self):
        return super()._there() if self.placed is not False else 0

    def about_place(self):
        self.ms += 250
        self.say(M.MAVLink_attitude_message(self.ms, 0, 0, 0, 0, 0, 0))
        if self.placed is not None:
            flags = M.EKF_ATTITUDE | M.EKF_VELOCITY_HORIZ
            self.say(M.MAVLink_ekf_status_report_message(
                flags | (M.EKF_POS_HORIZ_ABS if self.placed
                         else M.EKF_CONST_POS_MODE), 0, 0, 0, 0, 0))

    def about_mission(self):
        total = max(0, len(self.items[0]) - 1)
        msg = M.MAVLink_mission_current_message(
            self.place, total if self.tells else 0,
            (3 if total else 1) if self.tells else 0)
        self.say(msg)

    def beat(self):
        self.report()
        self.about_place()
        self.status(1)
        self.about_mission()


def spin(seconds=0.0, ready=lambda: False):
    end = time.time() + seconds
    while True:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        if ready():
            app.processEvents()
            return True
        if time.time() >= end:
            return False
        time.sleep(0.005)


def beats(plane, seconds, ready=lambda: False, every=0.1):
    """Time passes, the aircraft being heard all the while."""
    end = time.time() + seconds
    while time.time() < end:
        plane.beat()
        if spin(every, ready):
            return True
    return ready()


def heard(text):
    return any(text in line for line in lines)


def said():
    """What was said, without the plain answers to questions."""
    return [line for line in lines if not line.startswith("ACK:")]


def told(plane):
    """All it was sent that can change anything. Where home is, is asked
    until it is known, and this plane never says."""
    return [m.get_type() for m in plane.sent(
        "PARAM_SET", "MISSION_COUNT", "MISSION_CLEAR_ALL", "COMMAND_LONG",
        "MISSION_ITEM_INT", "SET_MODE")
        if getattr(m, "command", 0) != M.MAV_CMD_GET_HOME_POSITION]


def connect(plane):
    if w.link is not None:
        w.on_disconnect_requested()
        spin(0.05)
    plane._queue.clear()
    plane.report()
    lines.clear()
    page.clear()
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
    w.on_connect_requested("tcp:127.0.0.1:1")
    spin(6.0, lambda: "FENCE_TYPE" in w.link._fence_params)
    plane.report()
    spin(5.0, lambda: w.link._vehicle_mode)
    return w.link


def label():
    """What is said of the fence on the map: the last state it was given."""
    last = [s for s in page if s.startswith(("setReadFenceState",
                                             "setFenceEnabled"))][-1:]
    return last[0] if last else ""


def draw_route():
    w.on_clear_waypoints()
    for i, (lat, lon, alt) in enumerate(ROUTE):
        w.on_waypoint_added(lat, lon, 1000 + i)
        w._waypoint_queue[-1]["alt"] = alt


def start(alt=100.0):
    app_main.MissionStartDialog.ask = staticmethod(
        lambda *_a, **_k: (alt, "RELATIVE", "RTL", True))
    w.on_start_mission()


def fenced(plane):
    link = connect(plane)
    w.on_fence_requested(BOX)
    beats(plane, 5.0, lambda: heard(ON))
    assert heard(ON), lines
    page.clear()
    lines.clear()
    return link


print("2. the fence is no longer on the aircraft")
plane = Aircraft()
link = fenced(plane)
beats(plane, 2.0)
note("there: nothing is said, and it is on", w._helper_check()["fence"]
     == "on" and not said() and not label(), (said(), label()))
plane.items[1] = []                     # another ground station deletes it
plane.heard.clear()
note("deleted there: said", beats(plane, 5.0, lambda: heard(
    "has NO geofence")), lines)
note("  on the map too", '"gone"' in label(), label())
note("  and in Ready to fly?", w._helper_check()["fence"] == "gone",
     w._helper_check()["fence"])
beats(plane, 1.5)
note("  once", len([s for s in lines if "NO geofence" in s]) == 1, lines)
note("  and nothing is sent for it", not told(plane), told(plane))
plane._tell("FENCE_ENABLE")             # 1, as it was left
beats(plane, 0.5)
note("  FENCE_ENABLE at 1 is not called a fence that is on", not heard(ON)
     and '"gone"' in label(), (lines, label()))
link = connect(plane)                   # it is read again, and 1 as it was
note("connected again: FENCE_ENABLE is heard before it is known that there "
     "is none", beats(plane, 3.0, lambda: heard(ON)), lines)
beats(plane, 5.0, lambda: heard("has NO geofence"))
beats(plane, 1.5)
about = [line for line in lines if "geofence" in line]
note("  so it is said again, once, and ON is not the last word",
     [ON in about, len([s for s in about if "NO geofence" in s]),
      "NO geofence" in about[-1]] == [True, 1, True]
     and '"gone"' in label(), (about, label()))
plane._tell("FENCE_ENABLE")
beats(plane, 1.0)
note("  nor after one more word about the setting", "no geofence" in [
    line for line in lines if "geofence" in line][-1]
     and len([s for s in lines if "NO geofence" in s]) == 1, lines)
plane.items[1] = [(M.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION, 0,
                   (4, 0, 0, 0), a + 1, b, 0.0) for a, b in BOX]
note("another one put there: not taken for the one on the map",
     beats(plane, 4.0, lambda: '"changed"' in label())
     and w._helper_check()["in_fence"] is None, label())
lines.clear()
w.on_fence_requested(BOX)
note("drawn again and sent: on", beats(plane, 5.0, lambda: heard(ON))
     and not getattr(w, "_fence_lost", True) and w._helper_check()["fence"] == "on",
     (lines[-3:], w._helper_check()["fence"]))

plane = Aircraft()
link = fenced(plane)
real, plane.stop_asking_at = plane.items[1], 2
w.on_fence_requested(BOX)               # half-way, it has none
beats(plane, 2.5)
note("none while a new one is on its way: not said", not heard(
    "NO geofence") and not getattr(link, "fence_gone", True),
     lines)
plane.carry_on()
note("  and that one is on then", beats(plane, 5.0, lambda: heard(ON)), lines)

plane = Aircraft(FENCE_TYPE=7.0)        # height and circle as well
link = fenced(plane)
plane.items[1] = []
beats(plane, 2.5)
note("with another kind of fence set it cannot be told: nothing is made up",
     not heard("NO geofence"), lines)

plane = Aircraft()
fenced(plane)
w.on_fence_cleared()
beats(plane, 2.0, lambda: '"off"' in label())
plane.items[1] = []
lines.clear()
beats(plane, 2.5, lambda: '"gone"' in label())
note("switched off before: shown on the map, and no alarm", '"gone"'
     in label() and not heard("NO geofence"), (label(), said()))

plane = Aircraft()
fenced(plane)
plane.placed, plane.ms = False, 1000    # a new battery: it starts again
beats(plane, 3.0)
note("just started, it does not know where it is: its fence is not loaded "
     "yet, and is not called gone", not said() and not label(),
     (said(), label()))
plane.placed = True
beats(plane, 2.5)
note("  it knows: the fence is there, as before", not said() and not label()
     and w._helper_check()["fence"] == "on",
     (said(), label(), w._helper_check()["fence"]))
plane.placed, plane.ms, plane.items[1] = False, 1000, []    # another one
beats(plane, 2.5)
note("another aircraft in its place, without one: not said before it knows "
     "where it is", not heard("NO geofence"), lines)
plane.placed = True
note("  and said then", beats(plane, 5.0, lambda: heard("NO geofence")),
     lines)

plane = Aircraft()
link = connect(plane)
plane.placed = False
beats(plane, 0.5)
w.on_fence_requested(BOX)
beats(plane, 4.0)
note("drawn and sent before it knows where it is: not called gone",
     heard(ON) and not heard("NO geofence") and '"gone"' not in label(),
     (lines, label()))

link = w.link
link.fence_gone, link._placed_at = True, None
getattr(link, "_note_no_fence", lambda _there: None)(True)
note("gone, and there again while it has lost its place: believed",
     not link.fence_gone)

plane = Aircraft()
plane.placed = None
fenced(plane)
plane.items[1] = []
beats(plane, 2.5)
note("one that never says whether it knows: nothing is made up",
     not heard("NO geofence"), lines)

print("3. the mission is no longer on the aircraft")
plane = Aircraft()
plane.armed = False
connect(plane)
draw_route()
start()
beats(plane, 5.0, lambda: heard("Mission uploaded"))
beats(plane, 1.0)
seen = w._helper_check()
note("there: as many as were sent", (seen.get("aboard"), seen.get("items"))
     == (6, 6), (seen.get("aboard"), seen.get("items")))
plane.items[0] = []
beats(plane, 1.0)
note("cleared there: it has none", w._helper_check().get("aboard") == 0,
     w._helper_check().get("aboard"))
plane.items[0] = [None] * 4
beats(plane, 1.0)
note("another one there: three", w._helper_check().get("aboard") == 3,
     w._helper_check().get("aboard"))
plane.tells = False
beats(plane, 1.0)
note("an older ArduPlane does not say: not known, and not none",
     "aboard" in seen and w._helper_check()["aboard"] is None,
     w._helper_check().get("aboard"))

print("4. Disconnect in the middle of an upload")
for stop, part in ((3, "MAY have a part of it"), (None, "MAY have it")):
    plane = Aircraft()
    plane.stop_asking_at = stop
    if stop is None:
        ack, answers = plane._ack, []
        plane._ack = lambda *a: answers.append(a) or (
            len(answers) == 1 and ack(*a))
    connect(plane)
    draw_route()
    start()
    beats(plane, 3.0, lambda: len(plane.sent("MISSION_ITEM_INT"))
          == (stop or 7))
    spin(0.1)
    page.clear()
    lines.clear()
    w.on_disconnect_requested()
    what = "half sent" if stop else "all sent, and not confirmed"
    note("%s: said, and it stays there" % what, heard(part) and heard(
        "Start Mission again") and w.command_label.text()[:20]
        == lines[-1][:20], said())
    note("  no longer shown as sent: to be started again",
         not w._sent_mission and len(w._waypoint_queue) == 6
         and any(s.startswith("uncommitWaypoints") for s in page),
         (len(w._sent_mission), len(w._waypoint_queue)))
    plane = Aircraft()
    connect(plane)
    start()
    note("  connected again, Start Mission sends all of it", beats(
        plane, 5.0, lambda: heard("Mission uploaded"))
        and len(plane.items[0]) == 7, (len(plane.items[0]), lines[-2:]))
plane.stop_asking_at = 3
w.on_update_mission()
beats(plane, 0.5)
lines.clear()
w.on_disconnect_requested()
note("an Update: said, and Update again", heard("Press Update again")
     and len(w._sent_mission) == 6 and w._mission_unconfirmed, lines)
plane = Aircraft()
connect(plane)
draw_route()
start()
beats(plane, 5.0, lambda: heard("Mission uploaded"))
lines.clear()
w.on_disconnect_requested()
note("with nothing on its way: not a word, and it stays as sent",
     not said() and len(w._sent_mission) == 6, said())

print("5. the one message that switches a new fence on is lost")
plane = Aircraft()
link = connect(plane)
plane.lose_writes["FENCE_ENABLE"] = 1
w.on_fence_requested(BOX)
page.clear()
note("said, as before", beats(plane, 5.0, lambda: heard(
    "did not confirm the fence setting")), lines)
beats(plane, 3.0, lambda: '"off"' in label())
note("no SENDING for good: off, as the aircraft says", '"off"' in label()
     and any('"unknown"' in s for s in page), label())
wrote = [m for m in plane.sent("PARAM_SET") if m.param_id == "FENCE_ENABLE"]
note("  asked, and not switched on by itself", not wrote[1:]
     and not plane.enforced and len([m for m in plane.sent(
         "PARAM_REQUEST_READ") if m.param_id == "FENCE_ENABLE"]) >= 2,
     len(wrote))
w.map_view._bridge.fenceOnAgain()
note("  Done switches it on", beats(plane, 5.0, lambda: heard(ON))
     and plane.enforced == 4, lines[-2:])


class Mute(Aircraft):
    mute = 0

    def _tell(self, name):
        if name == "FENCE_ENABLE" and self.mute:
            self.mute -= 1
            return
        super()._tell(name)


plane = Mute()
connect(plane)
plane.mute = 1
w.on_fence_requested(BOX)
beats(plane, 6.0, lambda: heard(ON))
note("only its answer lost: asked, and shown as on", heard(ON)
     and w._helper_check()["fence"] == "on" and plane.enforced == 4,
     (lines, label()))

print("6. a Change Speed, or a loiter radius, is lost")
plane = Aircraft()
plane.params["WP_LOITER_RAD"] = 60.0
link = connect(plane)
speed, radius = link.change_speed, link.change_loiter_radius


def last_answer():
    return w.ack_label.text()


speed(20.0)
beats(plane, 2.0, lambda: "DO_CHANGE_SPEED" in last_answer())
note("answered: shown", "DO_CHANGE_SPEED" in last_answer(), last_answer())
beats(plane, 1.5)
note("  and no word of no answer", not heard("No answer to the speed"), lines)
lines.clear()
plane.heard.clear()
plane.lose_next["COMMAND_LONG"] = 1
speed(25.0)
spin(0.1)
note("the next one lost: the old answer does not stand there",
     "DO_CHANGE_SPEED" not in last_answer(), last_answer())
note("  it is said that none came", beats(plane, 4.0, lambda: heard(
    "No answer to the speed change")), lines)
beats(plane, 1.5)
note("  once, and it was sent once", len([
    s for s in lines if "No answer" in s]) == 1 and len([
        m for m in plane.sent("COMMAND_LONG")
        if m.command == M.MAV_CMD_DO_CHANGE_SPEED]) == 1, lines)
lines.clear()
plane.lose_next["COMMAND_LONG"] = 0
speed(20.0)
plane.lose_next["COMMAND_LONG"] = 1
speed(28.0)
beats(plane, 3.0, lambda: heard("No answer to the speed"))
note("two pressed at once, the second lost: the answer to the first is not "
     "taken for its own", heard("No answer to the speed change"), lines)
lines.clear()
speed(20.0)
speed(28.0)
beats(plane, 3.0)
note("  and both answered: no such word", not heard("No answer"), lines)
lines.clear()
radius(80.0)
beats(plane, 2.0)
note("the radius answered: no such word", not heard("No answer"), lines)
lines.clear()
plane.heard.clear()
plane.lose_writes["WP_LOITER_RAD"] = 1
radius(90.0)
note("the radius lost: said", beats(plane, 4.0, lambda: heard(
    "No answer to the loiter radius change")), lines)
note("  and sent once", len(plane.sent("PARAM_SET")) == 1,
     len(plane.sent("PARAM_SET")))
note("the AI Helper knows both sentences", all(any(
    p.match(s) for p, *_ in ai_helper.ENDS) for s in (
        "No answer to the speed change - see", "No answer to the loiter "
        "radius change - see")))

print("18. another link in the middle of an upload")


class Wire:
    """One of two connections to the same aircraft."""

    def __init__(self, plane):
        self.plane, self.dead = plane, False
        self.mav = M.MAVLink(self, srcSystem=255, srcComponent=190)
        self.target_system = self.target_component = 1
        self.ears = M.MAVLink(None)
        self.queue, self.ready = collections.deque(), threading.Condition()

    def write(self, data):
        if not self.dead:
            self.plane.by = self
            self.plane.write(data)

    def bring(self, data):
        if self.dead:
            return
        for msg in self.ears.parse_buffer(data) or []:
            with self.ready:
                self.queue.append(msg)
                self.ready.notify()

    def recv_match(self, type=None, blocking=False, timeout=None, **_k):
        with self.ready:
            if not self.queue:
                self.ready.wait(min(timeout or 0.0, 0.05))
            return self.queue.popleft() if self.queue else None

    def close(self):
        self.dead = True


class TwoWires(Aircraft):
    """It asks for the items of a mission on the one the count came by, as
    ArduPilot does (MissionItemProtocol), and says the rest on both."""

    wires, by, asks = (), None, None

    def _obey(self, msg):
        if msg.get_type() == "MISSION_COUNT":
            self.asks = self.by
        super()._obey(msg)

    def say(self, msg):
        only = (self.asks if msg.get_type() == "MISSION_REQUEST"
                else None)
        data = msg.pack(self._mouth)
        for wire in self.wires:
            if only is None or wire is only:
                wire.bring(data)


for restart in (True, False):
    plane = TwoWires()
    first, second = plane.wires = Wire(plane), Wire(plane)
    if w.link is not None:
        w.on_disconnect_requested()
        spin(0.05)
    lines.clear()
    mavlink_link._open_mavlink_connection = (
        lambda where, *_a, **_k: first if "one" in where else second)
    plane.report()
    w.on_connect_requested("udpin:one:1")
    beats(plane, 6.0, lambda: "FENCE_TYPE" in w.link._fence_params
          and w.link._vehicle_mode)
    w.link.add_link("udpin:two:2")
    beats(plane, 6.0, lambda: len(w.link._links) == 2
          and w.link._links[1].conn is second)
    beats(plane, 2.0)
    link = w.link
    plane.stop_asking_at = 3
    link.upload_and_start_mission(ROUTE, 100.0, restart=restart)
    beats(plane, 3.0, lambda: len(plane.sent("MISSION_ITEM_INT")) == 3)
    counts = len(plane.sent("MISSION_COUNT"))
    first.dead, plane.stop_asking_at = True, None
    beats(plane, 9.0, lambda: link._active_link.conn is second)
    moved = time.time()
    note("(the other link is used now)", link._active_link.conn is second)
    what = "Start Mission" if restart else "Update"
    done = beats(plane, 12.0, lambda: heard("Mission uploaded")
                 or heard("Mission updated") or heard("timed out"))
    took = time.time() - moved
    note("%s goes on over it at once" % what, done and not heard("timed out")
         and len(plane.items[0]) == 7 and took < 4.0, (said()[-2:],
                                                       round(took, 1)))
    if restart:
        note("  and it is flown", beats(plane, 4.0, lambda: plane.mode
                                         == AUTO), (plane.mode, said()[-3:]))
    note("  offered once more, and no more", len(plane.sent("MISSION_COUNT"))
         == counts + 1, len(plane.sent("MISSION_COUNT")) - counts)
first.dead = False
beats(plane, 3.0)
plane.heard.clear()
second.dead = True
beats(plane, 9.0, lambda: link._active_link.conn is first)
beats(plane, 1.0)
note("with nothing on its way, nothing of a mission is sent for a change",
     link._active_link.conn is first and not plane.sent(
         "MISSION_COUNT", "MISSION_CLEAR_ALL", "MISSION_ITEM_INT",
         "MISSION_SET_CURRENT"), [m.get_type() for m in plane.heard][-4:])

w.on_disconnect_requested()
print("")
print("FAILED: %s" % "; ".join(fails) if fails else "All passed")
sys.stdout.flush()
if sys.platform == "win32":
    # At once: see the end of test_deep_check.py.
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1),
                                            1 if fails else 0)
os._exit(1 if fails else 0)
