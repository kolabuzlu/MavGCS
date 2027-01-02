"""The map's faults of the third deep test, 2027-01-02 (numbers 1, 9, 10, 12,
13, 15 and 17 of its report). Each part failed on V3.0.0.

On the map page itself, in the browser that shows it:

1. A click on the word "Leaflet" opened that website in place of the map.
2. Home, dragged with Follow UAV on, slid away from under the mouse.
3. Ctrl and the wheel over a panel enlarged the whole page.
4. A waypoint's window left open over Start Mission undid the loiter.
5. A landing at 0 m was red, and so was the way to it.
6. "Lowest ahead" and the AGL stood still while a terrain tile came down.

And what the ground check says of a mission:

7. A landing is meant to reach the ground; a hill before it stays a hill.
8. Ground that is known only in part is not all known, and is asked for again.
"""

import json
import os
import pathlib
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import urllib.request


def no_network(*_a, **_k):
    raise OSError("no network in this test")


urllib.request.urlopen = no_network

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QNativeGestureEvent, QPointingDevice
from PySide6.QtWidgets import QApplication

import main as app_main
import map_view
import ready
import terrain_provider as tp
import tile_cache

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


app = QApplication.instance() or QApplication(sys.argv)
map_view._clear_browser_cache = lambda: None
tile_cache.CACHE_ROOT = pathlib.Path(
    tempfile.mkdtemp(prefix="mavgcs-test-tiles-"))
server = tile_cache.TileCacheServer()
server.start()
view = map_view.MapView(server.port)
view.resize(1200, 800)
view.show()


def spin(seconds, ready_=lambda: False):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        if ready_():
            return True
        time.sleep(0.005)
    return False


def js(code):
    """What the page answers; None for an error, or for no answer."""
    box = []
    view.page().runJavaScript(
        "JSON.stringify([(function () { %s })()])" % code, 0, box.append)
    spin(20, lambda: box)
    return json.loads(box[0])[0] if box and box[0] else None


spin(60, lambda: view._page_ready)
note("the map is there", js("return typeof map.getZoom();") == "number")
# With PySide6 6.12.1 it was not: see requirements.txt.
spin(10, lambda: js("return !!bridge;"))
note("and what is pressed on it reaches the program", js("return !!bridge;"))

print("1. the word Leaflet")
at = view.url().toString()
gone = []
view.loadStarted.connect(lambda: gone.append(view.url().toString()))
# Not to the real website, should the click get through.
link = js("var a = document.querySelector('.leaflet-control-attribution a');"
          "a.href = 'http://127.0.0.1:9/elsewhere';"
          "var b = a.getBoundingClientRect(); a.click();"
          "return [a.textContent.trim(), b.width > 10, b.height > 5];")
spin(1.5)
note("is there to be read, as before", link == ["Leaflet", True, True], link)
note("and a click on it leaves the map where it is",
     js("return typeof map.getZoom();") == "number"
     and view.url().toString() == at, (view.url().toString(), gone))
if js("return typeof map.getZoom();") != "number":      # V3.0.0: start again
    view._page_ready = False
    view = map_view.MapView(server.port)
    view.resize(1200, 800)
    view.show()
    spin(60, lambda: view._page_ready)

print("2. home under the hand")
MOUSE = """
function mouse(kind, x, y) {
    var to = kind === 'mousedown' ? homeMarker._icon : document.body;
    to.dispatchEvent(new MouseEvent(kind, {bubbles: true, cancelable: true,
        button: 0, buttons: kind === 'mouseup' ? 0 : 1, view: window,
        clientX: x, clientY: y}));
}
"""
view.set_home(39.925, 32.836)
view.update_position(39.925, 32.830, 90.0)
spin(1.0)


def drag(follow):
    """Metres between home and the mouse that holds it, the aircraft having
    flown on by 240 m; and whether the map follows afterwards."""
    js("setFollow(%s); haveCentered = true;" % json.dumps(follow))
    spin(0.3)
    at = js(MOUSE + "var b = homeMarker._icon.getBoundingClientRect();"
            "var x = b.left + b.width / 2, y = b.top + b.height / 2;"
            "mouse('mousedown', x, y); mouse('mousemove', x + 10, y + 10);"
            "return [x + 10, y + 10];")
    for step in range(1, 13):
        view.update_position(39.925, drag.lon + 0.000235 * step, 90.0)
        spin(0.1)
        js(MOUSE + "mouse('mousemove', %r, %r);"
           % (at[0] + 5 * step, at[1] + 2 * step))
    drag.lon += 0.000235 * 12
    x, y = at[0] + 60, at[1] + 24
    off = js("return map.distance(homeMarker.getLatLng(),"
             "map.containerPointToLatLng([%r, %r]));" % (x, y))
    js(MOUSE + "mouse('mouseup', %r, %r);" % (x, y))
    was = js("return map.getCenter().lng;")
    view.update_position(39.925, drag.lon + 0.002, 90.0)
    spin(1.2)
    drag.lon += 0.002
    return off, abs(js("return map.getCenter().lng;") - was) > 0.0005


drag.lon = 32.830
off, follows = drag(False)
note("not followed: it is under the mouse", off is not None and off < 15.0,
     off)
off, follows = drag(True)
note("followed: it is as well", off is not None and off < 15.0, off)
note("let go: the map follows the aircraft again", follows)
js("setFollow(false);")

print("3. Ctrl and the wheel")
WHEEL = ("var e = new WheelEvent('wheel', {bubbles: true, cancelable: true,"
         " ctrlKey: %s, deltaY: -120}); %s.dispatchEvent(e);"
         " return e.defaultPrevented;")
rose = "document.getElementById('cp-rose')"
note("over a panel: nothing for the browser to enlarge",
     js(WHEEL % ("true", rose)) is True)
note("the wheel alone is left to it", js(WHEEL % ("false", rose)) is False)
zoom = js("return map.getZoom();")
js(WHEEL % ("true", "map.getContainer()"))
spin(1.0)
note("over the map it zooms the map, as before",
     js("return map.getZoom();") > zoom, (zoom, js("return map.getZoom();")))

# On a Mac two fingers tapped twice enlarged it as well, and since the above
# no pinch brought it back. Windows has no such gesture: there this only
# shows what the map is given.
class Given(QObject):
    """The gestures that get as far as the page."""

    def __init__(self):
        super().__init__()
        self.kinds = []

    def eventFilter(self, _watched, event):
        if event.type() == QEvent.Type.NativeGesture:
            self.kinds.append(event.gestureType())
        return False


def gesture(kind, at, value=0.0):
    to = view.focusProxy()
    QCoreApplication.sendEvent(to, QNativeGestureEvent(
        kind, QPointingDevice.primaryPointingDevice(), 2, QPointF(at),
        QPointF(at), QPointF(to.mapToGlobal(at)), value, QPointF(0, 0)))


TAP, PINCH = (Qt.NativeGestureType.SmartZoomNativeGesture,
              Qt.NativeGestureType.ZoomNativeGesture)
given = Given()
rose_at = QPoint(*[int(v) for v in js(
    "var b = %s.getBoundingClientRect();"
    "return [b.left + b.width / 2, b.top + b.height / 2];" % rose)])
was_mac = getattr(map_view, "MACOS", None)
for mac in (False, True):
    map_view.MACOS = mac
    view.focusProxy().removeEventFilter(view)
    view.focusProxy().installEventFilter(given)
    view._on_load_finished(True)        # asked first, if it asks at all
    del given.kinds[:]
    if mac or sys.platform != "darwin":
        gesture(TAP, rose_at)
        spin(1.0)
    gesture(PINCH, rose_at)
    spin(0.3)
    if mac:
        note("two fingers tapped twice, on a Mac: not given to the page",
             given.kinds == [PINCH], given.kinds)
        note("  and it is as large as before",
             js("return window.visualViewport.scale;") == 1,
             js("return window.visualViewport.scale;"))
    else:
        note("Windows: every gesture is given to it, as before",
             given.kinds == ([PINCH] if sys.platform == "darwin"
                             else [TAP, PINCH]), given.kinds)
view.focusProxy().removeEventFilter(given)
map_view.MACOS = was_mac
if was_mac is not True:
    view.focusProxy().removeEventFilter(view)

print("4. a window left open over Start Mission")
js("""
    for (var i = 1; i <= 2; i++) {
        var m = L.marker([39.92 + i * 0.001, 32.83]).addTo(map);
        m._wpId = i; m._wpNum = i; m._wpCmd = 'WAYPOINT'; m._wpAlt = null;
        m.bindPopup('<input id="wp-alt-input">');
        waypointMarkers.push(m); allWaypointLayers.push(m);
    }
    m.openPopup();
""")
OPEN = ("return allWaypointLayers.filter(function (m) { return m._wpId; })"
        ".map(function (m) { return m.isPopupOpen(); });")
note("open", js(OPEN) == [False, True], js(OPEN))
view.set_waypoint_kind(1, "LOITER", 100.0)
note("another point's loiter leaves it open", js(OPEN) == [False, True],
     js(OPEN))
view.set_waypoint_kind(2, "LOITER", 100.0)
note("its own closes it: it had the old type", js(OPEN) == [False, False],
     js(OPEN))

print("5. a landing at the ground")
RED = ("return allWaypointLayers.filter(function (m) { return m._wpId; })"
       ".map(function (m) { return !!m._belowTerrain; });")


def red(kind, *clear):
    js("allWaypointLayers.forEach(function (m) {"
       " if (m._wpId) { m._wpCmd = %s; } });" % json.dumps(kind))
    view.set_waypoint_clearances(list(enumerate(clear, 1)))
    return js(RED)


note("a waypoint at the ground, or in it, is red as before",
     red("WAYPOINT", 0.0, -3.0) == [True, True])
note("and one above it is not", red("WAYPOINT", 0.1, 50.0) == [False, False])
note("a landing that reaches the ground is not",
     red("LAND", 0.0, -3.0) == [False, False], js(RED))
note("nor one on VTOL motors", red("VTOL_LAND", 0.0, -3.0) == [False, False])
note("a landing inside a hill is", red("LAND", -10.0, -40.0) == [True, True])
note("the map and the ground check mean the same by it",
     js("return LAND_UNDER_M;")
     == getattr(tp.WaypointTerrainWorker, "LAND_UNDER_M", None) == 10.0)

print("6. the ground ahead, while no new ground comes")
SAID = ("return [document.getElementById('ap-agl').textContent,"
        " document.getElementById('ap-ahead').textContent,"
        " document.getElementById('ap-ahead').getAttribute('class')];")
# 81 samples, 50 m apart, from 1000 m behind to 3000 m ahead: a hill of
# 140 m at 500 m, the rest at 100 m, the aircraft at 300 m.
GROUND = [140.0 if i == 30 else 100.0 for i in range(81)]


def panel(moved, slope=0.0, ground=GROUND):
    view.update_agl_profile(ground, 1000.0, 3000.0)
    view.set_agl_altitude(300.0, slope, [], moved)
    return js(SAID)


note("just read", panel(0.0) == ["200 m", "▸ 160 m", "ap-ahead"],
     panel(0.0))
note("read again every 5 s: nothing new to see",
     panel(150.0) == ["200 m", "▸ 160 m", "ap-ahead"], panel(150.0))
note("flown over the hill, and no newer ground: it is not ahead any more, "
     "and the far end is not known",
     panel(700.0) == ["200 m", "▸ 200 m ?", "ap-ahead warn"],
     panel(700.0))
note("near its end: the ground below is still known",
     panel(2900.0)[:2] == ["200 m", "▸ 200 m ?"], panel(2900.0))
note("past its end: no number", panel(3100.0)[:2] == ["--", "--"],
     panel(3100.0))
note("the way down is measured from here as well",
     panel(2000.0, -0.1)[1] == "▸ 100 m ?", panel(2000.0, -0.1))

print("7. the way to a landing")


class Ground:
    """Flat, but for a hill between two places of the way; None: no tile."""

    def __init__(self, flat, hill=0.0, hole=None, pending=True):
        self.flat, self.hill, self.hole = flat, hill, hole
        self.pending = pending

    def elevation(self, lat, _lon):
        if self.hole and self.hole[0] < lat < self.hole[1]:
            return None
        return self.flat + (self.hill if 40.004 < lat < 40.006 else 0.0)

    def retry_pending(self):
        return self.pending


worker = tp.WaypointTerrainWorker()
worker._running = True
answers = []
worker.result_ready.connect(lambda c, g: answers.append((c, g)))


def answer(ground, *points):
    worker._provider = ground
    worker.check(100.0, points)
    worker._answer(worker._request)
    return answers[-1]


def way(land, ground, high=60.0, low=0.0, frame="RELATIVE"):
    """The worst of the way down to a landing, or to a waypoint there."""
    return answer(ground, (1, 40.0, 29.0, high, frame),
                  (2, 40.01, 29.0, low, frame) + ((True,) if land else ())
                  )[1][0][2]


note("to a waypoint at the ground: as before",
     way(False, Ground(100.0)) == 0.0
     and way(False, Ground(103.0)) == -3.0, way(False, Ground(103.0)))
note("to a landing there: clear", way(True, Ground(100.0)) > 0.0,
     way(True, Ground(100.0)))
note("its field 3 m higher than home says: clear",
     way(True, Ground(103.0)) > 0.0, way(True, Ground(103.0)))
note("a hill on the way down: in it, and by as much as before",
     way(True, Ground(100.0, 45.0)) == way(False, Ground(100.0, 45.0)) < -10.0,
     way(True, Ground(100.0, 45.0)))
note("the field far higher than where it lands: in it",
     way(True, Ground(120.0)) == -20.0, way(True, Ground(120.0)))


class Plateau:
    """Flat to where it rises, all at once, and lands up there."""

    def __init__(self, up, at=40.0035):
        self.up, self.at = up, at

    def elevation(self, lat, _lon):
        return 100.0 + (self.up if lat > self.at else 0.0)

    def retry_pending(self):
        return False


for up, high, low in ((100.0, 50.0, 100.0), (60.0, 50.0, 60.0),
                      (200.0, 50.0, 200.0)):
    note("climbing to a landing on ground %d m up: in the hill before it, "
         "as before" % up, way(True, Plateau(up), high, low)
         == way(False, Plateau(up), high, low) < 0.0,
         (way(True, Plateau(up), high, low),
          way(False, Plateau(up), high, low)))
note("level to a landing up there, over the ground: clear",
     way(True, Plateau(60.0), 60.5, 60.0) > 0.0,
     way(True, Plateau(60.0), 60.5, 60.0))
note("above the terrain, to a waypoint at 0 m: as before",
     way(False, Ground(100.0), frame="TERRAIN") == 0.0)
note("and to a landing: clear", way(True, Ground(100.0), frame="TERRAIN")
     == 60.0, way(True, Ground(100.0), frame="TERRAIN"))

print("8. ground known only in part")
TWO = ((1, 40.0, 29.0, 100.0), (2, 40.01, 29.0, 100.0))
found = answer(Ground(100.0), *TWO)
note("all of it known: as before, and not asked for again",
     found[1] == [(1, 2, 100.0)] and worker._retry_at is None, found[1])
found = answer(Ground(100.0, 250.0, (40.003, 40.007)), *TWO)
note("the part with the hill is not: it is said of the way",
     [tuple(g) for g in found[1]] == [(1, 2, 100.0, True)], found[1])
note("and it is asked for again", worker._retry_at is not None)
found = answer(Ground(100.0, 250.0, (40.003, 40.007), False), *TWO)
note("but not where there is none to be had", worker._retry_at is None)
found = answer(Ground(100.0, 250.0), *TWO)
note("once it came, the hill is found", found[1] == [(1, 2, -150.0)],
     found[1])

settings = {}
app_main.load_settings = lambda: dict(settings)
app_main.save_setting = settings.__setitem__
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = lambda *_a: None
w = app_main.MainWindow("udp:127.0.0.1:14999")
w.wp_terrain_worker.check = lambda *a: asked.append(a)
w.wp_terrain_worker.again = lambda: None
asked, told = [], []
w.on_command_feedback = lambda text, *_a, **_k: told.append(text)
w._sent_mission = [
    {"id": i, "lat": 40.0 + i / 100.0, "lon": 29.0, "alt": 100.0,
     "cmd": "WAYPOINT"} for i in (1, 2, 3)]
w._recheck_waypoint_terrain()
CLEAR = [(1, 100.0), (2, 100.0), (3, 100.0)]
w.on_wp_terrain_result(CLEAR, [(1, 2, 90.0), (2, 3, 100.0)])
seen = w._helper_check()
note("Ready to fly? has the lowest of a way that is known",
     seen["ground_known"] and seen["lowest"] == 90.0, seen["lowest"])
try:
    w.on_wp_terrain_result(CLEAR, [(1, 2, 90.0), (2, 3, 100.0, True)])
    note("and says so when a part of one is not",
         not w._helper_check()["ground_known"])
    w.on_wp_terrain_result(CLEAR, [(1, 2, -30.0, True), (2, 3, 100.0)])
    note("a hill that is known counts all the same",
         w._helper_check()["lowest"] == -30.0 and "cross terrain" in told[-1],
         told[-1:])
except ValueError as e:                 # V3.0.0 has no word for it
    note("and says so when a part of one is not", False, e)

del asked[:], told[:]
w.on_waypoint_alt_changed(3, 0.0)
w.on_waypoint_cmd_changed(3, "LAND")
note("a landing is asked about as one", [len(p) for p in asked[-1][1]]
     == [5, 5, 6] and asked[-1][1][2][5] is True, asked[-1][1])
del told[:]
w.on_wp_terrain_result([(1, 100.0), (2, 100.0), (3, 0.0)],
                       [(1, 2, 90.0), (2, 3, 0.5)])
note("and at the ground nothing is said against it", told == [], told)
w.on_wp_terrain_result([(1, 100.0), (2, 100.0), (3, -25.0)],
                       [(1, 2, 90.0), (2, 3, -25.0)])
note("inside a hill it is", told == [
    "1 waypoint at or below the terrain (worst 25 m under) - 1 leg cross "
    "terrain (worst 25 m under)"], told)
w.on_waypoint_cmd_changed(3, "WAYPOINT")
note("made a waypoint again: asked about as one",
     [len(p) for p in asked[-1][1]] == [5, 5, 5])

print("")
print("FAILED: %s" % ", ".join(fails) if fails else "all passed")
w.close()
server.stop()
sys.stdout.flush()
if sys.platform == "win32":
    # At once: see the end of test_deep_check.py.
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1),
                                            1 if fails else 0)
os._exit(1 if fails else 0)
