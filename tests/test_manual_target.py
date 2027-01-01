"""MANUAL: the distance to the waypoint and the line to it.

Found on the Mac on 2027-01-01 in simulated flights: ArduPlane sends no
NAV_CONTROLLER_OUTPUT in MANUAL, and in no other mode is it silent. "Dist to
WP" and the magenta line of the mode before stood still, as if live.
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

from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication

import app_paths
import fpv_view
import main as app_main
import map_view
import mavlink_link
import tile_cache
from scripted_plane import M, Plane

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
app = QApplication.instance() or QApplication(sys.argv)
w = app_main.MainWindow("udp:127.0.0.1:14999")

MANUAL, FBWA, AUTO_, RTL = 0, 5, 10, 11


class Steering(Plane):
    """Says what it steers at, as ArduPlane does: not in MANUAL."""

    target = (90, 800)

    def second(self):
        self.report()
        if self.mode != MANUAL:
            bearing, metres = self.target
            self.say(M.MAVLink_nav_controller_output_message(
                0, 0, bearing, bearing, metres, 0, 0, 0))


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
    end = time.time() + seconds
    while time.time() < end:
        plane.second()
        if spin(0.05, ready):
            return True
    return ready()


def shown():
    """The distance, the line (bearing, metres) and the time to go."""
    line = [s for s in page if s.startswith("setNavTarget(")][-1:]
    eta = [s for s in page if s.startswith("setEta(")][-1:]
    return (w.telemetry.labels["wp_dist"].text(),
            tuple(float(x) for x in line[0][13:].split(")")[0].split(","))
            if line else None, eta[0] if eta else None)


plane = Steering()
plane.mode = AUTO_
mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
plane.report()
w.on_connect_requested("tcp:127.0.0.1:1")
beats(plane, 4.0, lambda: shown()[0] == "800.00")
note("AUTO: the distance and the line", shown()[:2] == ("800.00", (90.0, 800.0)),
     shown())
for mode, name in ((RTL, "RTL"), (FBWA, "FBWA"), (AUTO_, "AUTO")):
    plane.mode, plane.target = mode, (180, 500)
    beats(plane, 0.4)
    before = shown()
    plane.mode = MANUAL
    beats(plane, 0.4)
    note("%s, then MANUAL: neither the distance nor the line of before" % name,
         before[:2] == ("500.00", (180.0, 500.0)) and shown()[0] == "--"
         and shown()[1][1] == 0.0, (before[:2], shown()))
    plane.mode, plane.target = mode, (270, 300)
    beats(plane, 0.4)
    note("  back in %s: there again, as it is now" % name,
         shown()[:2] == ("300.00", (270.0, 300.0)), shown())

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
