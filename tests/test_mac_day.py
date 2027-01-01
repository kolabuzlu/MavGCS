"""What the day of testing on the Mac found, 2027-01-01.

1. An order pressed while the aircraft was still waited for went out to every
   one on the link: the simulated one armed and took off, with MavGCS saying
   DISCONNECTED. And RTL stayed amber after "Connection failed", on the next
   connection too, which was never sent it. All of it is refused now until an
   aircraft was heard (the user's decision).
2. Parameters asked for one by one came twelve seconds apart, not three, and
   stood still while the aircraft sent its own air pressure every twelve.
3. One map tile that could not be loaded took all of them off the screen,
   every fifteen seconds.
4. Reload in the map's menu emptied the map of everything drawn on it.
5. A click inside the fence put a thick orange box around it.
6. Change Speed emptied, then Enter: the number was back and OK stayed grey.
7. Where the map's data folder takes nothing, MavGCS did not start.
8. The floating video without a picture could not be seen.
9. On the Mac only: Save parameters opened where nothing can be saved, the
   window went behind the main one after it, and two lists were cut off.
"""

import io
import os
import pathlib
import re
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

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtQml import QJSEngine
from PySide6.QtTest import QTest
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWidgets import (QApplication, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QLabel, QMessageBox, QWidget)

import app_paths
import artificial_horizon
import fpv_view
import main as app_main
import map_view
import mavlink_link
import terrain_provider
import tile_cache
import video_view
from mavlink_link import MavlinkLink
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
QMessageBox.question = staticmethod(lambda *_a: QMessageBox.Yes)


app = QApplication.instance() or QApplication(sys.argv)
w = app_main.MainWindow("udp:127.0.0.1:14999")


def spin(seconds, ready=lambda: False):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        if ready():
            app.processEvents()
            return True
        time.sleep(0.005)
    return False


print("1. pressed before an aircraft was heard")


class Nobody(Plane):
    """Takes what is sent, says nothing, and then the connection breaks."""

    until = None

    def _obey(self, _msg):
        pass

    def recv_match(self, *_a, **_k):
        if self.until is not None and time.time() > self.until:
            raise ConnectionError("nobody there")
        time.sleep(0.02)
        return None


FENCE = [(40.0, 29.0), (40.1, 29.0), (40.1, 29.1)]
real_ask = app_main.ask_number
app_main.ask_number = lambda *_a, **_k: (100.0, True)
real_start = app_main.MissionStartDialog.ask
app_main.MissionStartDialog.ask = staticmethod(
    lambda *_a, **_k: (100.0, "RELATIVE", "RTL", True))


def each_order():
    """Every button that sends something, one after the other."""
    yield "RTL", lambda: w.mode_panel.mode_requested.emit("RTL")
    yield "TAKEOFF", lambda: w.mode_panel.mode_requested.emit("TAKEOFF")
    yield "ARM", lambda: w.on_arm_requested(True, False)
    yield "force disarm", w.on_force_disarm
    yield "abort landing", w.on_abort_landing
    yield "calibration", w.on_calibration_requested
    yield "speed", lambda: w.on_speed_requested(20.0)
    yield "altitude", lambda: w.on_altitude_requested(120.0)
    yield "loiter radius", lambda: w.on_loiter_radius_requested(80.0)
    yield "terrain following", lambda: w.on_terrain_follow_requested(True)
    yield "fly to here", lambda: w.on_fly_to_here(40.0, 29.0)
    yield "fence", lambda: w.on_fence_requested(FENCE)
    yield "fence off", w.on_fence_cleared
    yield "fence gone", w.on_fence_erased
    yield "home", lambda: w.on_home_moved(40.0, 29.0)
    yield "mission", w.on_start_mission
    yield "clear mission", w.on_clear_vehicle_mission
    yield "read", lambda: w.on_read_pressed(False)
    yield "parameters", w.on_refresh_parameters
    yield "write parameters", lambda: w.on_write_parameters(
        {"RTL_RADIUS": (80.0, 9)})
    # And at the link itself, whoever asks it.
    for name, args in (("set_mode", ("RTL",)), ("send_arm", (True,)),
                       ("fly_to", (40.0, 29.0, 100.0)),
                       ("fence_on_again", ()), ("request_parameters", ()),
                       ("set_home", (40.0, 29.0, 100.0))):
        yield "link." + name, lambda n=name, a=args: getattr(w.link, n)(*a)


def connect(plane):
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
    w.on_connect_requested("tcp:127.0.0.1:1")


def told(text):
    return [s for s in page if s.startswith(text)]


nobody = Nobody()
connect(nobody)
spin(5, lambda: "aiting for heartbeat" in w.command_label.text())
w._waypoint_queue = [{"id": 1, "lat": 40.0, "lon": 29.0, "alt": None,
                      "cmd": "WAYPOINT"}]
del page[:]
sent, amber = [], []
for what, press in each_order():
    before = len(nobody.heard)
    try:
        press()
    except Exception as e:
        sent.append((what, repr(e)))
    spin(0.03)
    sent += [(what, m.get_type()) for m in nobody.heard[before:]
             if m.get_type() != "HEARTBEAT"]
    if w.mode_panel._pending is not None:
        amber.append(what)
note("nothing of it leaves the computer", not sent, sent[:6])
note("no button is amber", not amber and w.mode_panel._pending is None, amber)
w.mode_panel.mode_requested.emit("RTL")
note("it says why, and the whole of it fits", w.command_label.text()
     == "Not connected - no aircraft heard yet", w.command_label.text())
note("no fence and no home is on its way", not w._pending_fence
     and w._home_wanted is None, (w._pending_fence, w._home_wanted))
note("and the map shows no target flown to",
     not told("markTargetFlown(") and told("clearTarget("))
note("the drawn waypoints are still there", len(w._waypoint_queue) == 1)
nobody.until = 0
failed = spin(10, lambda: "onnection failed" in w.command_label.text())
note("the connection fails as before", failed, w.command_label.text())
spin(5, lambda: not w.link.isRunning())
note("and is closed", w.link.master is None and not w.link.isRunning())

nobody = Nobody()
connect(nobody)
spin(5, lambda: "aiting for heartbeat" in w.command_label.text())
w.mode_panel.mode_requested.emit("RTL")
plane = Plane()
connect(plane)          # another one, without waiting for the first to fail
for _ in range(12):
    plane.status()
    plane.say(plane._heartbeat())
    spin(0.15)
note("the next aircraft is heard, in LOITER", w._mode == "LOITER", w._mode)
note("RTL is not amber for it", w.mode_panel._pending is None,
     w.mode_panel._pending)


def orders():
    return [(m.target_system, int(m.param2)) for m in plane.heard
            if m.get_type() == "COMMAND_LONG"
            and m.command == M.MAV_CMD_DO_SET_MODE]


note("and it was sent none of it", not orders(), orders())
w.mode_panel.mode_requested.emit("RTL")
spin(0.5)
note("RTL pressed now goes out, to this aircraft alone",
     orders() and {o[0] for o in orders()} == {1}, orders())
# In flight and not heard for a while: it still goes out.
n = len(orders())
spin(4.0)
w.mode_panel.mode_requested.emit("LOITER")
spin(0.5)
note("and after seconds without hearing it, as ever", len(orders()) > n,
     orders())
app_main.ask_number = real_ask


print("2. parameters asked for one by one")
# A tenth of the real times, so that a check takes moments.
for name in ("PARAM_QUIET_S", "PARAM_FIRST_WAIT_S", "PARAM_CHASE_QUIET_S",
             "PARAM_FTP_STALL_S"):
    setattr(MavlinkLink, name, getattr(MavlinkLink, name) / 10)
MavlinkLink.PARAM_FTP_STALL_S = 0.5


class Lossy(Plane):
    """Sends its list with gaps, and its own air pressure all the time."""

    COUNT = 200
    began = None
    own = 0.0

    def _obey(self, msg):
        kind = msg.get_type()
        if kind == "PARAM_REQUEST_LIST":
            for i in range(self.COUNT):
                if i % 2:
                    self.one(i)
        elif kind == "PARAM_REQUEST_READ" and msg.param_index >= 0:
            self.began = self.began or time.time()
            self.one(msg.param_index)
        elif kind != "FILE_TRANSFER_PROTOCOL":
            super()._obey(msg)

    def one(self, i):
        self.say(M.MAVLink_param_value_message(
            b"P%04d" % i, float(i), 9, self.COUNT, i))

    def by_itself(self):
        if time.time() >= self.own:
            self.own = time.time() + self.EVERY
            self.say(M.MAVLink_param_value_message(
                b"BARO1_GND_PRESS", 101325.0, 9, self.COUNT, 65535))


for every, what in ((99.0, "nothing of its own"),
                    (0.9, "its air pressure as well")):
    plane = Lossy()
    plane.armed, plane.EVERY = False, every
    connect(plane)
    for _ in range(6):
        plane.say(plane._heartbeat())
        spin(0.1)
    done = []
    w.link.params_ready.connect(lambda p: done.append(len(p)))
    w.link.request_parameters()
    end = time.time() + 9
    while time.time() < end and not done:
        plane.by_itself()
        plane.say(plane._heartbeat())
        spin(0.1)
    # Five batches of twenty, so four times 0.3 s. At 1.2 s it was 4.8.
    took = time.time() - (plane.began or time.time())
    note("all there, the aircraft sending " + what,
         bool(done) and len(w.link._param_index) == 200 and took < 3.5,
         "%s after %.1f s" % (len(w.link._param_index), took))
w.on_disconnect_requested()


print("3. one tile that cannot be loaded")
PAGE = map_view.LEAFLET_HTML


def function_source(name):
    """One function as the page has it: it ends at the first "}" that stands
    at the beginning of a line."""
    start = PAGE.index("\nfunction %s(" % name)
    return PAGE[start:PAGE.index("\n}", start) + 2]


js = QJSEngine()
answer = js.evaluate("""
var TILE_ERROR_IMG = 'none', asked = [], off = 0, tilesFailed = true;
function layer(name, tiles) {
    return {_tileZoom: 14, _tiles: tiles,
        redraw: function () { for (var k in tiles) { off++; } },
        _wrapCoords: function (c) { return {x: c.x % 16384, y: c.y, z: c.z}; },
        getTileUrl: function (c) { return name + c.x + '/' + c.y; }};
}
function tile(x, z, src) {
    return {coords: {x: x, y: 5, z: z}, el: {src: src,
        getAttribute: function () { return this.src; }}};
}
var googleHybrid = layer('g', {a: tile(1, 14, 'g1/5'), b: tile(2, 14, 'none'),
                               c: tile(16387, 14, 'none'),
                               d: tile(4, 13, 'none')});
var osmStreets = {_tileZoom: 14}, esriWorldImagery = {}, openTopo = {},
    esriHybridImagery = {}, esriHybridLabels = {};
""" + function_source("retryFailedTiles") + """
retryFailedTiles();
var t = googleHybrid._tiles;
[off, t.a.el.src, t.b.el.src, t.c.el.src, t.d.el.src, tilesFailed].join(' ')
""").toString()
note("no tile is taken off the map", answer.startswith("0 "), answer)
note("only the failed ones are asked for again, by their right number",
     answer.split(" ")[1:] == ["g1/5", "g2/5", "g3/5", "none", "false"],
     answer)


print("4. and 5. the map's menu, and a click on a shape")
note("no Reload in the menu", not w.map_view.pageAction(
    QWebEnginePage.WebAction.Reload).isVisible())
note("the rest of it is as it was", all(
    w.map_view.pageAction(a).isVisible() for a in (
        QWebEnginePage.WebAction.Copy, QWebEnginePage.WebAction.Paste,
        QWebEnginePage.WebAction.Undo)))
note("no box around a shape that was clicked", re.search(
    r"path\.leaflet-interactive:focus\s*{\s*outline:\s*none", PAGE))


print("6. Change Speed, emptied")
seen = []


def type_it():
    window = app.activeModalWidget()
    box = window.findChild(QDoubleSpinBox)
    ok = window.findChild(QDialogButtonBox).button(
        QDialogButtonBox.StandardButton.Ok)
    box.lineEdit().selectAll()
    QTest.keyClick(box, Qt.Key.Key_Delete)
    seen.append((box.lineEdit().text(), ok.isEnabled(), window.isVisible()))
    for _ in range(2):
        if window.isVisible():
            QTest.keyClick(box, Qt.Key.Key_Return)
            app.processEvents()
            seen.append((box.lineEdit().text(), ok.isEnabled(),
                         window.isVisible()))
    if window.isVisible():
        window.reject()


QTimer.singleShot(200, type_it)
got = app_main.ask_number(w, "Change Speed", "New speed:", 22.0, 1.0, 100.0, 1)
# With the region's own decimal point: "22,0" on a computer set to Turkish.
SHOWN = w.locale().toString(22.0, "f", 1)
note("emptied: nothing to accept", seen[0] == ("", False, True), seen[0])
note("Enter brings the number back, and OK with it",
     seen[1] == (SHOWN, True, True), seen[1])
note("and only the next Enter takes it", got == (22.0, True)
     and seen[2:] == [(SHOWN, True, False)], (got, seen[2:]))


def then_arrow_up(typed, ask):
    """[OK usable, warning shown, number in the box] after typing that and
    pressing the arrow key."""
    found = []

    def go():
        window = app.activeModalWidget()
        box = [b for b in window.findChildren(QDoubleSpinBox)
               if b.isVisible()][0]
        ok = (window.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Ok)
            or getattr(window, "fly_btn", None))
        box.lineEdit().selectAll()
        if typed:
            QTest.keyClicks(box, typed)
        else:
            QTest.keyClick(box, Qt.Key.Key_Delete)
        QTest.keyClick(box, Qt.Key.Key_Up)
        app.processEvents()
        found.extend([ok.isEnabled(), any(
            text.isVisible() and "Allowed here" in text.text()
            for text in window.findChildren(QLabel)), box.value()])
        window.reject()

    QTimer.singleShot(200, go)
    ask()
    return found


def speed():
    app_main.ask_number(w, "Change Speed", "New speed:", 22.0, 1.0, 100.0, 1)


for what, typed, ask, number in (
        ("Change Speed, emptied", "", speed, 22.0),
        ("Change Speed, 150", "150", speed, 100.0),
        ("Fly to Lat / Lon, 5000", "5000",
         lambda: app_main.FlyToDialog(100.0, w).exec(), 1000.0),
        ("Start Mission, 50000", "50000",
         lambda: real_start(w, 2, 120.0, "RELATIVE", "RTL", absolute=None),
         1000.0)):
    got = then_arrow_up(typed, ask)
    note(what + ", arrow up: the number is good, and OK with it",
         got == [True, False, number], got)


print("7. a data folder that takes nothing")
there = terrain_provider.CACHE_DIR
in_the_way = pathlib.Path(tempfile.mkdtemp(prefix="mavgcs-test-")) / "file"
in_the_way.write_text("x")
terrain_provider.CACHE_DIR = in_the_way / "terrain_cache"
try:
    terrain_provider.TerrainProvider()
    note("the ground is asked for all the same", True)
except OSError as e:
    note("the ground is asked for all the same", False, repr(e))
terrain_provider.CACHE_DIR = there
before = app_paths.is_frozen, dict(os.environ)
app_paths.is_frozen = lambda: True      # the finished program's own folder
os.environ["LOCALAPPDATA"] = os.environ["HOME"] = str(in_the_way)
try:
    app_paths.data_dir()
    note("nor is one that cannot be made at all a reason not to start", True)
except OSError as e:
    note("nor is one that cannot be made at all a reason not to start",
         False, repr(e))
# What is said about it may go into a file that takes Windows's old letters
# only. One it did not have ended the program as it started.
strange = in_the_way.with_name("\u015f")
strange.write_text("x")
terrain_provider.CACHE_DIR = strange / "terrain_cache"
os.environ["LOCALAPPDATA"] = os.environ["HOME"] = str(strange)
for what, start in (("the ground", terrain_provider.TerrainProvider),
                    ("the folder itself", app_paths.data_dir)):
    kept, sys.stdout = sys.stdout, io.TextIOWrapper(io.BytesIO(), "cp1252")
    wrong = None
    try:
        start()
    except (OSError, UnicodeError) as e:
        wrong = ascii(e)
    said = sys.stdout.buffer.getvalue() if wrong is None else b""
    sys.stdout = kept
    note("and saying so is none either, in any letters: " + what,
         wrong is None and b"u015f" in said, wrong or said)
terrain_provider.CACHE_DIR = there
app_paths.is_frozen = before[0]
os.environ.clear()
os.environ.update(before[1])


print("8. the floating video without a picture")
behind = QWidget()
behind.setObjectName("behind")
behind.setStyleSheet("#behind { background: #00ff00; }")
behind.resize(600, 400)
panel = video_view.FloatingVideo(behind)
panel.move(50, 50)
behind.show()
spin(0.2)
at = behind.grab().toImage().pixelColor(60, 50 + panel.height() // 2)
note("is a dark panel on the map", at == QColor("#0b0b0b"), at.name())


print("9. on the Mac")
asked_for, front = [], []
QFileDialog.getSaveFileName = staticmethod(
    lambda _p, _t, name, *_a: (asked_for.append(name), ("", ""))[1])
window = app_main.ParametersDialog(w)
window._params = {"A": (1.0, 9)}
window.raise_ = lambda: front.append("raised")
window.activateWindow = lambda: front.append("active")
was = app_main.MACOS, artificial_horizon.MACOS
for mac in (False, True):
    app_main.MACOS = artificial_horizon.MACOS = mac
    del asked_for[:], front[:]
    window._save()
    bar, horizon = (app_main.ConnectionPanel(),
                    artificial_horizon.ArtificialHorizon())
    bar.field2_stack.setCurrentIndex(1)
    lists = []
    for home, box in ((bar, bar.baud_combo), (horizon, horizon.cell_selector)):
        home.show()
        spin(0.1)
        closed = box.view().minimumWidth()
        QTest.mouseClick(box, Qt.MouseButton.LeftButton)
        spin(0.1)
        lists.append((closed, box.view().minimumWidth(),
                      box.view().isVisible()))
        box.hidePopup()
        home.hide()
    if mac:
        note("parameters are offered a folder that can be written",
             pathlib.Path(asked_for[0]).is_absolute()
             and pathlib.Path(asked_for[0]).name == "parameters.param",
             asked_for)
        note("their window is in front again", front == ["raised", "active"],
             front)
        note("the two lists are as wide as what is in them, once open",
             lists == [(0, 110, True), (0, 80, True)], lists)
    else:
        note("everywhere else all of it is as it was",
             asked_for == ["parameters.param"] and not front
             and lists == [(0, 0, True)] * 2, (asked_for, front, lists))
app_main.MACOS, artificial_horizon.MACOS = was
QFileDialog.getSaveFileName = staticmethod(
    lambda *_a: (str(in_the_way / "a.param"), ""))
QMessageBox.warning = staticmethod(lambda *_a: None)
window.status_label.setText("Saved 1 parameters to somewhere else")
window._save()
note("a save that failed does not leave the line saying Saved",
     not window.status_label.text().startswith("Saved"),
     window.status_label.text())


print("FAILED: %s" % "; ".join(fails) if fails else "All passed")
sys.stdout.flush()
if sys.platform == "win32":
    # At once: see the end of test_deep_check.py.
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1),
                                            1 if fails else 0)
os._exit(1 if fails else 0)
