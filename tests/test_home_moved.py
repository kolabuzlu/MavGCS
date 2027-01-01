"""Home moved on the map, and the aircraft's answer lost on the way.

Found on the Mac on 2027-01-01 in simulated flights: home dragged in the air,
the order arrived, and the aircraft's OK and its one word on the new home were
lost in a few seconds without reception. MavGCS said "putting the marker back"
and showed the old home as if it were confirmed. RTL flew to the new one, 300
to 500 m away.

What must not happen instead: the order sent twice, or the new home shown as
confirmed where the order never arrived.
"""

import os
import pathlib
import sys
import tempfile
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

from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

import ai_helper
import app_paths
import fpv_view
import main as app_main
import map_view
import mavlink_link
import tile_cache
from mavlink_link import MavlinkLink
from scripted_plane import M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


settings, page, lines = {}, [], []
app_paths.load_settings = app_main.load_settings = lambda: dict(settings)
app_paths.save_setting = app_main.save_setting = settings.__setitem__
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: page.append(script)
tile_cache.CACHE_ROOT = pathlib.Path(
    tempfile.mkdtemp(prefix="mavgcs-test-tiles-"))
QMessageBox.question = staticmethod(lambda *_a: QMessageBox.Yes)
says = app_main.MainWindow.on_command_feedback
log = ai_helper.OrderLog()
app_main.MainWindow.on_command_feedback = lambda self, text: (
    lines.append(text), log.hear(text, time.monotonic()),
    says(self, text))[2]


class Ground(QObject):
    """The height of the ground there, known at once."""

    ready = Signal(float, float, object)

    def __init__(self, lat, lon, parent=None):
        super().__init__(parent)
        self.at = lat, lon

    def start(self):
        QTimer.singleShot(0, lambda: self.ready.emit(*self.at, 100.0))

    def stop(self):
        pass


app_main.PointElevationWorker = Ground
app = QApplication.instance() or QApplication(sys.argv)
w = app_main.MainWindow("udp:127.0.0.1:14999")

# A tenth of the real times, so that a check takes moments.
app_main.MainWindow.HOME_MOVE_TIMEOUT_MS = 600
MavlinkLink.HOME_EVERY_S = 0.15
MavlinkLink.HOME_FOR_S = 1.0
MavlinkLink.HOME_ASK_EVERY_S = 0.3
OLD, NEW = (40.5, 29.5), (40.504, 29.5)     # 445 m
HERE_NOW = (40.6, 29.5)
ORDER, ASK = M.MAV_CMD_DO_SET_HOME, M.MAV_CMD_GET_HOME_POSITION


class Homely(Plane):
    """Takes a new home and says so, once, as ArduPilot does."""

    home = OLD
    silent = False          # nothing it says arrives
    deaf = False            # nothing said to it arrives
    answer = M.MAV_RESULT_ACCEPTED
    loses = ()              # message types of its own that are lost

    def say(self, msg):
        if not self.silent and msg.get_type() not in self.loses:
            super().say(msg)

    def say_home(self, at=None):
        lat, lon = at or self.home
        self.say(M.MAVLink_home_position_message(
            int(round(lat * 1e7)), int(round(lon * 1e7)), 100000,
            0, 0, 0, (1, 0, 0, 0), 0, 0, 0))

    def _obey(self, msg):
        if self.deaf:
            return
        command = getattr(msg, "command", None)
        if msg.get_type() == "COMMAND_INT" and command == ORDER:
            if self.answer == M.MAV_RESULT_ACCEPTED:
                self.home = msg.x / 1e7, msg.y / 1e7
                self.say_home()
            self.say(M.MAVLink_command_ack_message(command, self.answer))
            return
        super()._obey(msg)
        if msg.get_type() == "COMMAND_LONG" and command == ASK:
            self.say(M.MAVLink_command_ack_message(
                command, M.MAV_RESULT_ACCEPTED))
            self.say_home()


def spin(seconds, ready=lambda: False):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        if ready():
            app.processEvents()
            return True
        time.sleep(0.005)
    return False


def beats(plane, seconds, ready=lambda: False):
    """Time passes, the aircraft talking all the while."""
    end = time.time() + seconds
    while time.time() < end:
        plane.report()
        plane.say(M.MAVLink_global_position_int_message(
            int(time.time() * 1000) & 0xFFFFFF, int(HERE_NOW[0] * 1e7),
            int(HERE_NOW[1] * 1e7), 200000, 100000, 0, 0, 0, 0))
        if spin(0.05, ready):
            return True
    return ready()


def on_map():
    """The home the map shows as confirmed; None while it waits."""
    sure = at = None
    for script in page:
        if script.startswith("setHome("):
            sure = at = tuple(float(x) for x in
                              script[8:].split(")")[0].split(","))
        elif script.startswith("revertHome("):
            at = sure
        elif script == "DRAGGED":
            at = None
    return at


def is_at(place, want):
    return place is not None and max(
        abs(a - b) for a, b in zip(place, want)) < 1e-6


def orders(plane, command=ORDER):
    return len([m for m in plane.heard
                if getattr(m, "command", None) == command])


def told(text):
    return any(text in line for line in lines)


def flying():
    """Connected in the air, its home known and shown."""
    if w.link is not None:
        w.on_disconnect_requested()
        spin(0.05)
    plane = Homely()
    plane._queue.clear()
    page.clear()
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
    plane.report()
    w.on_connect_requested("tcp:127.0.0.1:1")
    beats(plane, 4.0, lambda: is_at(on_map(), OLD))
    beats(plane, 0.5)               # all that connecting asks for is over
    plane.heard.clear()
    lines.clear()
    log.orders.clear()
    return plane


def drag(to=NEW):
    page.append("DRAGGED")          # what the page does by itself
    w.on_home_moved(*to)


def helper():
    """What the AI Helper says of the newest order."""
    return log.orders[0].said if log.orders else None


def distance():
    try:
        return float(w.telemetry.labels["dist_home"].text())
    except ValueError:
        return None


print("1. the order arrives, the OK and the word on the new home are lost")
for quiet, what in ((0.4, "4 s"), (0.9, "9 s"), (2.5, "25 s")):
    plane = flying()
    plane.silent = True
    drag()
    seen = []
    beats(plane, quiet, lambda: seen.append(on_map()) and False)
    if quiet > 0.8:
        plane.silent, plane.loses = False, ("HOME_POSITION", "COMMAND_ACK")
        beats(plane, 0.3)
        note("  not known where home is: no distance, no estimate to the old",
             (distance(), w._return_home.dist_home_m, w._home_pos)
             == (None, None, None),
             (distance(), w._return_home.dist_home_m, w._home_pos))
        plane.silent, plane.loses = True, ()
    note("%s without a word: the old home is not shown as confirmed" % what,
         not any(is_at(s, OLD) for s in seen))
    plane.silent = False
    note("  heard again: the map shows the home RTL goes to",
         beats(plane, 1.5, lambda: is_at(on_map(), NEW)), on_map())
    beats(plane, 0.4)
    note("  and the distance home is to that one",
         distance() is not None and abs(distance() - 10686) < 30, distance())
    note("  and the order was sent once", orders(plane) == 1, orders(plane))
    note("  told as accepted, by the AI Helper too",
         told("Home change accepted") and helper() == "Confirmed by the plane",
         (lines[-2:], helper()))
    count = orders(plane, ASK)
    beats(plane, 1.2)
    note("  and the asking has ended", orders(plane, ASK) == count,
         (count, orders(plane, ASK)))

print("2. the order itself is lost")
plane = flying()
plane.deaf = True
drag()
beats(plane, 0.4)
plane.deaf = False
note("the map goes back to the home the aircraft has",
     beats(plane, 2.0, lambda: is_at(on_map(), OLD)), on_map())
beats(plane, 1.0)
note("  the new one is never shown as confirmed, and nothing is sent again",
     is_at(on_map(), OLD) and orders(plane) == 1, (on_map(), orders(plane)))
note("  and the pilot is told that it was not moved",
     told("Home was NOT moved there") and not told("accepted")
     and "Not done" in helper(), (lines[-2:], helper()))
note("  and the distance home is there again",
     distance() is not None and abs(distance() - 11119) < 30, distance())
count = orders(plane, ASK)
beats(plane, 1.2)
note("  and the asking has ended", orders(plane, ASK) == count,
     (count, orders(plane, ASK)))

print("3. nothing is lost")
plane = flying()
drag()
beats(plane, 1.0, lambda: is_at(on_map(), NEW))
beats(plane, 1.5)
note("the new home, told as accepted", is_at(on_map(), NEW)
     and told("Home change accepted") and not told("No reply"), lines)
note("  one order, one question, as before",
     (orders(plane), orders(plane, ASK)) == (1, 1),
     (orders(plane), orders(plane, ASK)))

print("4. refused")
plane = flying()
plane.answer = M.MAV_RESULT_DENIED
drag()
note("back at once, and told so", beats(
    plane, 0.5, lambda: is_at(on_map(), OLD) and told("refused")), lines)
beats(plane, 1.5)
note("  and nothing is asked because of it",
     (orders(plane), orders(plane, ASK)) == (1, 0),
     (orders(plane), orders(plane, ASK)))

print("5. an old answer comes in just after the order")
plane = flying()
plane.silent = True
drag()
spin(0.1)
plane.silent = False
plane.say_home(OLD)                 # asked for before, and late
plane.silent = True
beats(plane, 0.4)
plane.silent = False
note("it does not end the asking: the new home is shown",
     beats(plane, 1.5, lambda: is_at(on_map(), NEW)), on_map())

print("6. only the OK is lost")
plane = flying()
plane.loses = ("COMMAND_ACK",)
drag()
beats(plane, 1.3)
note("the new home, told as accepted, and nothing more asked",
     is_at(on_map(), NEW) and told("Home change accepted")
     and not told("No reply") and orders(plane, ASK) == 0
     and helper() == "Confirmed by the plane",
     (on_map(), lines[-2:], orders(plane, ASK)))

print("7. the OK arrives, and the word on the new home is lost for long")
plane = flying()
plane.loses = ("HOME_POSITION",)
drag()
beats(plane, 2.0, lambda: told("may be the old one"))
beats(plane, 0.5)
note("told, and no distance to the old home",
     told("may be the old one") and distance() is None
     and w._return_home.dist_home_m is None and not is_at(on_map(), OLD),
     (lines[-1:], distance(), on_map()))
plane.loses = ()
note("  heard again: the map shows the home RTL goes to",
     beats(plane, 1.5, lambda: is_at(on_map(), NEW)), on_map())
beats(plane, 0.4)
note("  and the distance is there again",
     distance() is not None and abs(distance() - 10686) < 30, distance())
note("  one order", orders(plane) == 1, orders(plane))

print("8. dragged once more while that is not known, and No said")
plane = flying()
plane.silent = True
drag()
beats(plane, 0.9)
yes, QMessageBox.question = QMessageBox.question, staticmethod(
    lambda *_a: QMessageBox.No)
drag((40.51, 29.5))
QMessageBox.question = yes
note("the old home is not put back as if confirmed", on_map() is None,
     on_map())
plane.silent = False
note("  heard again: the new home", beats(
    plane, 1.5, lambda: is_at(on_map(), NEW)), on_map())
QMessageBox.question = staticmethod(lambda *_a: QMessageBox.No)
drag((40.51, 29.5))
QMessageBox.question = yes
note("  and then No puts the marker back to it", is_at(on_map(), NEW),
     on_map())

print("9. connected anew before the answer")
plane = flying()
plane.silent = True
drag()
beats(plane, 0.2)
other = flying()
beats(other, 1.5)
note("nothing of that order is said of this connection",
     not told("No reply") and not told("NOT moved") and is_at(on_map(), OLD)
     and distance() is not None, (lines, on_map(), distance()))

if w.link is not None:
    w.on_disconnect_requested()
    spin(0.1)
print("")
print("FAILED: %s" % "; ".join(fails) if fails else "All passed")
sys.stdout.flush()
if sys.platform == "win32":
    # At once: see the end of test_deep_check.py.
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1),
                                            1 if fails else 0)
os._exit(1 if fails else 0)
