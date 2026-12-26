"""The Live AGL slice is cut along the track, not along the nose.

In a crosswind the two differ, and the ground the aircraft will fly over is
under the track. The panel was given the heading for both: with 15 degrees
of crab, a hill 200 m above the aircraft on its track read as 300 m clear
(review of V2.5.4, 2026-12-26). The real link, the real worker and the
window's own handlers, in the order the link calls them, with a stand-in
only for the ground and the aircraft.
"""

import math
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import main as app_main
import mavlink_link
import terrain_provider
from scripted_plane import M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""))
    if not ok:
        fails.append(name)


app = QApplication.instance() or QApplication(sys.argv)


class Ground:
    """Which way the worker looked, for the fan and for the slice."""

    looked = []

    def __init__(self, on_status=None):
        pass

    def fan(self, _lat, _lon, heading, *_a):
        self.fan_way = heading
        return []

    def track_profile(self, _lat, _lon, way, *_a):
        Ground.looked.append((self.fan_way, way))
        return []


terrain_provider.TerrainProvider = Ground


class Anything:
    """Every part of the window these two handlers touch but this test."""

    def __getattr__(self, _name):
        return Anything()

    def __call__(self, *_a, **_k):
        return 0


class Window(Anything):
    def __init__(self, worker):
        self.terrain_worker = worker
        self._last_groundspeed = 20.0
        self.view_stack = type("S", (), {"currentIndex": lambda _s: 0})()


def fly(window, *moments):
    """The real link reports each (heading, course, speed) to the window."""
    plane = Plane()
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
    link = mavlink_link.MavlinkLink("scripted")
    told = []
    direct = Qt.ConnectionType.DirectConnection
    link.position_update.connect(
        lambda *a: app_main.MainWindow.on_position(window, *a), direct)

    def track(*a):
        app_main.MainWindow.on_ground_track(window, *a)
        told.append(window.terrain_worker._telem)

    link.ground_track_update.connect(track, direct)
    link.start()
    for number, (heading, course, speed) in enumerate(moments, 1):
        way = math.radians(max(course, 0.0))
        plane.say(M.MAVLink_global_position_int_message(
            0, int(40.0e7), int(29.0e7), 200000, 100000,
            int(round(speed * 100 * math.cos(way))),
            int(round(speed * 100 * math.sin(way))), 0, int(heading * 100)))
        end = time.time() + 5.0
        while len(told) < number and time.time() < end:
            time.sleep(0.005)
    link.stop()
    return told


def looked(heading, course, speed=20.0):
    """One position from the aircraft, then where the worker looked."""
    Ground.looked = []
    worker = terrain_provider.TerrainRadarWorker()
    fly(Window(worker), (heading, course, speed))
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    end = time.time() + 5.0
    while not Ground.looked and time.time() < end:
        time.sleep(0.01)
    worker._running = False
    thread.join(5.0)
    return tuple(round(way, 1) for way in Ground.looked[0]
                 ) if Ground.looked else None


print("")
note("crosswind: the fan along the nose, the slice along the track",
     looked(15.0, 30.0) == (15.0, 30.0), looked(15.0, 30.0))
note("no crosswind: both the same way, as before",
     looked(30.0, 30.0) == (30.0, 30.0))
note("tracking due north is a course, not an unknown one",
     looked(350.0, 0.0) == (350.0, 0.0), looked(350.0, 0.0))
note("standing still there is no track: the nose, as before",
     looked(15.0, -1.0, 0.2) == (15.0, 15.0), looked(15.0, -1.0, 0.2))

# A turn in still air, where the nose is the track: 8 degrees a position.
# The course has to be the one that came with the position, not the one
# before it.
worker = terrain_provider.TerrainRadarWorker()
turn = fly(Window(worker), *[(h, h, 20.0) for h in range(90, 171, 8)])
off = [round(t[4] - t[2], 1) for t in turn]
note("in a turn the slice keeps up with the nose",
     len(off) == 11 and max(map(abs, off)) < 0.2, off)

print("")
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
