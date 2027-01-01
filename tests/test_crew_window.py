"""The window, flown as a ground crew flies it.

From the ground crew check of V2.6.0 (2026-12-27). The real MainWindow, with
the web pages, the settings and the network kept out of it. Each numbered
part failed on V2.6.0:

1. "The aircraft reports no terrain data" was covered by the next line, and
   the map was not told.
2. Update gave the mission of one aircraft to the next one connected.
3. Start Mission remembered Absolute, and offered a height above home.
4. With the only radio silent, the meter was a calm "loss 0.0%".
5. The map was not told how far the aircraft is from where the ground was
   read.
6. Fly to Here deleted the drawn waypoints, also after Cancel.
7. A Start Mission without an answer took the route being flown away.
8. The fly-to pin stayed when the aircraft had another target.
9. The parameter window kept a value that had been changed elsewhere.
10. Home in a saved track was the landing place.
11. A frozen camera still said "26 fps".
12. After Clear under Map, the same places were not saved again.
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

real_urlopen = urllib.request.urlopen


def no_network(*_a, **_k):
    raise OSError("no network in this test")


urllib.request.urlopen = no_network

from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QLineEdit, QMessageBox, QPushButton)

import app_paths
import fpv_view
import main as app_main
import map_view
import mavlink_link
import tile_cache
import video_view
from scripted_plane import AUTO, M, Plane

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
video_view.load_settings = lambda: dict(settings)
video_view.save_setting = settings.__setitem__
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: page.append(script)

# Not the map saved in this folder: one of the parts below is about clearing.
tile_cache.CACHE_ROOT = pathlib.Path(
    tempfile.mkdtemp(prefix="mavgcs-test-tiles-"))

app = QApplication.instance() or QApplication(sys.argv)
w = app_main.MainWindow("udp:127.0.0.1:14999")
messages = []
w.messages_panel.add_message = lambda text, sev: messages.append((text, sev))
asked, answer = [], [QMessageBox.No]
QMessageBox.question = staticmethod(
    lambda _p, _t, text, *_a: (asked.append(text), answer[0])[1])


def spin(seconds=0.0, ready=lambda: False):
    end = time.time() + seconds
    while True:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        if ready():
            return True
        if time.time() >= end:
            return False
        time.sleep(0.005)


def drawn(name):
    return [s for s in page if s.startswith(name)]


def connect(plane):
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
    w.on_connect_requested("tcp:127.0.0.1:1")
    spin(5.0, lambda: "FENCE_TYPE" in w.link._fence_params)
    plane.report()
    spin(5.0, lambda: w._armed == plane.armed)


def queue(*ids):
    return [{"id": n, "lat": 40.0 + n / 100.0, "lon": 29.0, "alt": None,
             "cmd": "WAYPOINT", "frame": "RELATIVE"} for n in ids]


def start_with(alt=120.0, frame="RELATIVE", end="RTL"):
    app_main.MissionStartDialog.ask = staticmethod(
        lambda *_a, **_k: (alt, frame, end, True))


real_ask = app_main.MissionStartDialog.ask

print("")
print("1. a terrain mission, and an aircraft without terrain data")
plane = Plane()
connect(plane)
page.clear()
for _ in range(3):
    w.on_vehicle_terrain(0.0, 0.0, 0)
note("it says it has none: the map is told, once",
     drawn("setVehicleLacksTerrain") == ["setVehicleLacksTerrain(true);"],
     drawn("setVehicleLacksTerrain"))
start_with(frame="TERRAIN")
w._waypoint_queue = queue(1, 2)
messages.clear()
w.on_start_mission()
spin(4.0, lambda: plane.mode == AUTO)
note("the warning is in Messages, where nothing covers it",
     [s for t, s in messages if "reports no terrain data" in t] == [4],
     messages)
page.clear()
w.on_vehicle_terrain(812.0, 90.0, 30)
w.on_vehicle_terrain(0.0, 0.0, 0)
note("it has some: told, and one report without does not undo it",
     drawn("setVehicleLacksTerrain") == ["setVehicleLacksTerrain(false);"],
     drawn("setVehicleLacksTerrain"))
w._vehicle_terrain_at = None
w.on_vehicle_terrain(0.0, 0.0, 0)
page.clear()
w.on_disconnect_requested()
note("nothing is said of one that is not connected",
     drawn("setVehicleLacksTerrain") == ["setVehicleLacksTerrain(false);"])
page.clear()

print("")
print("2. Update, after another connection")
start_with()
plane = Plane()
connect(plane)
w._waypoint_queue = queue(1, 2, 3)
w.on_start_mission()
spin(4.0, lambda: plane.mode == AUTO)
plane.heard.clear()
w.on_update_mission()
spin(3.0, lambda: plane.sent("MISSION_COUNT"))
note("on the connection it was sent over: no question, as before",
     not asked and len(plane.sent("MISSION_COUNT")) == 1, asked)
spin(3.0, lambda: w.link._mission_state is None)
w.on_disconnect_requested()
other = Plane()
connect(other)
w.on_update_mission()
spin(0.5)
note("on another: it asks, and No sends nothing",
     len(asked) == 1 and not other.sent("MISSION_COUNT", "MISSION_CLEAR_ALL"),
     asked)
answer[0] = QMessageBox.Yes
w.on_update_mission()
spin(3.0, lambda: len(other.items[0]) == 4)
note("Yes sends it", len(other.items[0]) == 4 and len(asked) == 2)
spin(3.0, lambda: w.link._mission_state is None)
w.on_update_mission()
spin(0.5)
note("and it is not asked again", len(asked) == 2, len(asked))
answer[0] = QMessageBox.No
w.on_disconnect_requested()
asked.clear()

print("")
print("3. the height Start Mission offers")
app_main.MissionStartDialog.ask = real_ask
offered = []
app_main.MissionStartDialog.exec = lambda d: (
    offered.append((d.alt_spin.value(), d.frame_combo.currentData(), d)), 0)[1]
connect(Plane())
w._waypoint_queue = queue(1)
w._sent_mission = []
w._last_alt = 119.4


def offer(frame, home, amsl=0.0):
    w._mission_frame, w._home_alt_amsl = frame, home
    w._last_amsl_alt = amsl
    w.on_start_mission()
    return offered[-1]


note("Relative: the height above home, as before",
     offer("RELATIVE", 1116.0)[:2] == (119.0, "RELATIVE"), offered[-1][:2])
note("Terrain: as before", offer("TERRAIN", 1116.0)[:2] == (119.0, "TERRAIN"))
note("Absolute: the same height, above sea level",
     offer("ABSOLUTE", 1116.0)[:2] == (1235.0, "ABSOLUTE"), offered[-1][:2])
box = offered[-1][2]
box.frame_combo.setCurrentIndex(box.frame_combo.findData("RELATIVE"))
note("changed to Relative there: the height above home",
     box.alt_spin.value() == 119.0, box.alt_spin.value())
box.frame_combo.setCurrentIndex(box.frame_combo.findData("ABSOLUTE"))
note("and back", box.alt_spin.value() == 1235.0, box.alt_spin.value())
box.alt_spin.setValue(1300.0)
box.frame_combo.setCurrentIndex(box.frame_combo.findData("RELATIVE"))
note("a height typed there is left alone", box.alt_spin.value() == 1300.0,
     box.alt_spin.value())
note("home not known: from the aircraft's own two heights",
     offer("ABSOLUTE", None, 619.4)[:2] == (619.0, "ABSOLUTE"),
     offered[-1][:2])
note("a field near the sea keeps the box as it was",
     offer("ABSOLUTE", 30.0)[2].alt_spin.maximum() == 1000.0)
note("opened on Relative, changing the frame changes no number, as before",
     (lambda d: (d.frame_combo.setCurrentIndex(1), d.alt_spin.value())[1])(
         offer("RELATIVE", 1116.0)[2]) == 119.0)
w._mission_frame = "RELATIVE"
w._home_alt_amsl = None
del app_main.MissionStartDialog.exec
w._waypoint_queue = []

print("")
print("4. the radio meter")
stats = {"rx_bps": 900.0, "rx_mps": 30.0, "tx_bps": 40.0, "loss_pct": 0.0}
w.on_link_stats(dict(stats, silent_s=0.0))
before = w.link_stats_label.text()
note("a link that talks: as before", before.endswith("loss 0.0%"), before)
w.on_link_stats(dict(stats, silent_s=12.4))
note("one that does not: for how long, and in amber",
     "no data 12 s" in w.link_stats_label.text()
     and "loss" not in w.link_stats_label.text()
     and "#e6a23c" in w.link_stats_label.styleSheet(),
     w.link_stats_label.text())

print("")
print("5. how far on the aircraft is")
w._reset_vehicle_state()
w.on_status({"amsl_alt": "1000.00"})
w.on_position(40.0, 29.0, 100.0, 0.0)
if hasattr(w, "on_terrain_profile_at"):
    w.on_terrain_profile_at(40.0, 29.0, 0.0)
w.on_terrain_profile_ready([900.0] * 80, 300.0, 900.0)


def moved():
    try:
        return float(drawn("setAglAltitude")[-1].rstrip(");").split(",")[-1])
    except (IndexError, ValueError):
        return -1.0                     # an older page is not told


page.clear()
w.on_status({"amsl_alt": "1000.00"})
w.on_position(40.001, 29.0, 100.0, 0.0)
note("111 m on, along the way it was read",
     drawn("setAglAltitude") and abs(moved() - 111.2) < 1.0,
     drawn("setAglAltitude")[-1:])
w.on_position(40.001, 29.001, 100.0, 90.0)
note("sideways is not on", abs(moved() - 111.2) < 1.0, moved())
note("the page is told once for each position",
     len(drawn("setAglAltitude")) == 2, len(drawn("setAglAltitude")))

print("")
print("6. Fly to Here with waypoints drawn")
gone = []


class Goto:
    def heard(self):
        return True

    def fly_to(self, *a):
        gone.append(a)

    def set_mode(self, *_a):
        pass


real_link, w.link = w.link, Goto()
ask_number = app_main.ask_number
w._waypoint_queue = queue(1, 2)
w._sent_mission = []
page.clear()
app_main.ask_number = lambda *_a, **_k: (0.0, False)
w.on_fly_to_here(40.0, 29.0)
note("Cancel: they are still there",
     len(w._waypoint_queue) == 2 and not drawn("clearWaypoints") and not gone)
app_main.ask_number = lambda *_a, **_k: (80.0, True)
w.on_fly_to_here(40.0, 29.0)
note("OK: they go, and it is sent, as before",
     not w._waypoint_queue and len(drawn("clearWaypoints")) == 1
     and gone == [(40.0, 29.0, 80.0)], gone)

print("")
print("8. the fly-to pin")


def mode(name):
    w.on_status({"mode": name, "armed": "YES"})


mode("LOITER")
page.clear()
w.on_fly_to_here(40.0, 29.0)
note("sent: the pin is known to be flown to",
     len(drawn("markTargetFlown")) == 1)
mode("GUIDED")
mode("GUIDED")
note("the aircraft takes it: the pin stays", not drawn("clearFlownTarget"))
w.on_mode_requested("CRUISE")
mode("CRUISE")
note("another mode: it stays, as before", not drawn("clearFlownTarget"))
w.on_mode_requested("GUIDED")
mode("GUIDED")
note("GUIDED without a target from here: it goes",
     len(drawn("clearFlownTarget")) == 1)
page.clear()
w.on_mode_requested("LOITER")
w.on_fly_to_here(40.0, 29.0)
mode("LOITER")                          # only now
mode("GUIDED")
note("a mode still on its way when it was pressed does not take it away",
     not drawn("clearFlownTarget"))


class Later:
    """time, as main.py sees it, with a hand to move it."""

    now = 1000.0

    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self):
        return self.now


app_main.time = Later()
later = app_main.time
page.clear()
mode("AUTO")
w.on_fly_to_here(40.0, 29.0)
later.now += 2
mode("AUTO")
later.now += 28                         # not a word from it all this time
mode("GUIDED")
note("GUIDED heard late, over a silent radio: it stays",
     not drawn("clearFlownTarget"))
mode("AUTO")
page.clear()
w.on_fly_to_here(40.0, 29.0)
for _ in range(30):                     # it never took that
    later.now += 1
    mode("AUTO")
mode("GUIDED")
note("GUIDED long after one it did not take: it goes",
     len(drawn("clearFlownTarget")) == 1)
app_main.time = time
page.clear()
w._reset_vehicle_state()
mode("GUIDED")
note("nor does a connection", not drawn("clearFlownTarget"))
w.link = real_link
app_main.ask_number = ask_number
w.on_disconnect_requested()

print("")
print("7. a Start Mission that gets no answer, in AUTO")
start_with()


mavlink_link.MavlinkLink.CLEARED_BY_S = 0.05


def flying():
    plane = Plane()
    connect(plane)
    w._waypoint_queue, w._sent_mission = queue(1, 2, 3), []
    w.on_start_mission()
    spin(4.0, lambda: plane.mode == AUTO)
    plane.report()
    w.on_mission_current(2)
    spin(1.0, lambda: w._active_wp_id == 2)
    spin(0.2)
    return plane


def fail_next(plane):
    page.clear()
    plane.lose_next = {"MISSION_CLEAR_ALL": 1}
    w._waypoint_queue = queue(4, 5)
    start_with(alt=70.0)
    w.on_start_mission()
    spin(0.15)
    plane.report()                      # still there: see
    plane.say(M.MAVLink_mission_current_message(2))   # _old_mission_is_aboard
    spin(0.15)
    w.link._mission_deadline = 0.0
    spin(3.0, lambda: w._waypoint_queue)


plane = flying()
fail_next(plane)
note("the route it is flying is there again",
     [p["id"] for p in w._sent_mission] == [1, 2, 3]
     and drawn("uncommitWaypoints")[0].endswith(", true);"),
     [p["id"] for p in w._sent_mission])
note("the new one is drawn, to be started again",
     [p["id"] for p in w._waypoint_queue] == [4, 5]
     and w.waypoint_panel.start_btn.isEnabled())
note("with Update, and the waypoint it is flying to",
     w.waypoint_panel.update_btn.isEnabled() and w._active_wp_id == 2
     and drawn("setActiveWaypoint")[-1:] == ["setActiveWaypoint(2);"],
     w._active_wp_id)
note("at the heights it was sent with", w._mission_default_alt == 120.0
     and w._sent_mission[0]["alt"] == 120.0, w._mission_default_alt)
plane.report(mode=12)                   # LOITER
spin(1.0, lambda: w._mode == "LOITER")
fail_next(plane)
note("in LOITER the clear is obeyed: the old one stays away, as before",
     not w._sent_mission and len(w._waypoint_queue) == 2
     and not w.waypoint_panel.update_btn.isEnabled())
w.on_disconnect_requested()
app_main.MissionStartDialog.ask = real_ask

print("")
print("9. the parameter window")
w._params = {"WP_LOITER_RAD": (80.0, 9), "TRIM_THROTTLE": (45.0, 4)}
w._params_dialog = box = app_main.ParametersDialog(w)
box.set_params(w._params)
changed = getattr(w, "on_param_changed", lambda *_a: None)


def cell(name):
    return box.table.item(box._row_for(name), 1).text()


changed("WP_LOITER_RAD", 145.0)
note("takes over a value changed elsewhere",
     cell("WP_LOITER_RAD") == "145" and w._params["WP_LOITER_RAD"]
     == (145.0, 9), cell("WP_LOITER_RAD"))
note("which is not an edit of ours",
     not box._edits and not box.write_btn.isEnabled())
box.table.item(box._row_for("TRIM_THROTTLE"), 1).setText("50")
changed("TRIM_THROTTLE", 47.0)
note("but not the one being edited",
     cell("TRIM_THROTTLE") == "50" and box._edits == {"TRIM_THROTTLE": 50.0},
     (cell("TRIM_THROTTLE"), box._edits))
w._params["ARMING_CHECK"] = (1.0, 4)
box.set_params(w._params)
row = box._row_for("ARMING_CHECK")
box.table.editItem(box.table.item(row, 1))
typing = box.table.viewport().findChild(QLineEdit)
typing.setText("12")
changed("ARMING_CHECK", 95.0)
note("nor one just being typed", typing.text() == "12", typing.text())
changed("WP_LOITER_RAD", 160.0)
note("while the others go on", box.table.item(
    box._row_for("WP_LOITER_RAD"), 1).text() == "160",
     box.table.item(box._row_for("WP_LOITER_RAD"), 1).text())
box.table.setCurrentCell(row, 1)
box.table.setCurrentCell(box._row_for("WP_LOITER_RAD"), 1)
spin(0.1)
changed("ARMING_CHECK", 94.0)
note("and it too, once the typing is over", cell("ARMING_CHECK") == "94"
     or box._edits == {"ARMING_CHECK": 12.0}, (cell("ARMING_CHECK"),
                                               box._edits))
changed("NOT_THERE", 1.0)
note("and one it does not hold is not added", "NOT_THERE" not in w._params)

# Enter in the filter pressed Refresh, and what was typed but not written yet
# was gone with it.
reads = []
box.refresh_requested.connect(lambda: reads.append(1))
box.table.item(box._row_for("TRIM_THROTTLE"), 1).setText("52")
box.show()
spin(0.1)
for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
    box.filter_edit.setFocus()
    QTest.keyClicks(box.filter_edit, "W")
    QTest.keyClick(box.filter_edit, key)
    box.table.setFocus()
    QTest.keyClick(box.table, key)
spin(0.1)
note("Enter in the filter or on the list presses nothing, and the edits stay",
     not reads and box.isVisible()
     and box._edits.get("TRIM_THROTTLE") == 52.0, (reads, box._edits))
refresh = [b for b in box.findChildren(QPushButton)
           if b.text() == "Refresh"][0]
refresh.setFocus()
QTest.keyClick(refresh, Qt.Key.Key_Return)
note("on a button it presses that one, as ever", reads == [1], reads)
QTest.keyClick(box.filter_edit, Qt.Key.Key_Escape)
spin(0.1)
note("and Escape closes the window, as ever", not box.isVisible())
w._params, w._params_dialog = {}, None

print("")
print("10. home, in the track that is saved")
homes = []


real_dialog = app_main.FlightSummaryDialog


class Summary(real_dialog):
    def __init__(self, *_a, home=None):
        super().__init__(*_a, home=home)
        homes.append(home)


app_main.FlightSummaryDialog = Summary
clock = [1000.0]
real_monotonic, app_main.time.monotonic = time.monotonic, lambda: clock[0]


def flight(*steps):
    """Take off at 40.0, and land at 40.005: 556 m away."""
    w._reset_vehicle_state()
    w._suspended_flights = []
    w._fresh_flight_stats()
    w.on_status({"armed": "no", "mode": "LOITER"})
    w.on_position(40.0, 29.0, 0.0, 0.0)
    w._home_pos = None
    for step in steps:
        clock[0] += 5.0
        step()
    homes.clear()
    w._flight_stats.ever_airborne = True
    w._flight_stats.start_time -= 300.0
    w.on_status({"armed": "no", "mode": "LOITER"})
    return homes[0] if homes else "no summary"


def home(lat):
    return lambda: w.on_home_position(lat, 29.0, 100.0)


def arm():
    w.on_status({"armed": "YES", "mode": "LOITER"})


def at(lat, wait=0.0):
    def go():
        clock[0] += wait
        w.on_position(lat, 29.0, 20.0, 0.0)
    return go


try:
    note("not moved: as before",
         flight(home(40.0), arm, at(40.003), at(40.005, 60)) == (40.0, 29.0),
         homes)
    note("moved to the landing place as it disarms: where it took off",
         flight(home(40.0), arm, at(40.003), at(40.005, 60), home(40.005))
         == (40.0, 29.0), homes)
    note("set by arming itself",
         flight(home(39.99), arm, home(40.0), at(40.003), at(40.005, 60),
                home(40.005)) == (40.0, 29.0), homes)
    note("moved by hand in flight: that one",
         flight(home(40.0), arm, at(40.003), home(40.02), at(40.005, 60))
         == (40.02, 29.0), homes)
    note("only ever heard at the end: that one, as before",
         flight(arm, at(40.003), at(40.005, 60), home(40.005))
         == (40.005, 29.0), homes)
finally:
    app_main.time.monotonic = real_monotonic
    app_main.FlightSummaryDialog = real_dialog

print("")
print("11. a camera that stops")
video = video_view.VideoWindow(None, float_over=w)
now = [500.0]
real_time, video_view.time = video_view.time, type(
    "T", (), {"monotonic": staticmethod(lambda: now[0])})
picture = QImage(64, 48, QImage.Format.Format_RGB32)
tick = getattr(video, "_watch_picture", lambda: None)
try:
    video._reader = object()
    video._since, video._frames = now[0], 0
    video._say("rtsp://camera at 640 x 480")
    video._toggle_floating()
    tick()
    note("none yet: still opening, as before",
         video.status.text() == "rtsp://camera at 640 x 480")
    for _ in range(60):
        now[0] += 0.05
        video._show_frame(picture)
    tick()
    note("running: as before", "20 fps" in video.status.text(),
         video.status.text())
    now[0] += 7.0
    tick()
    note("stopped: said, and no rate",
         video.status.text()
         == "rtsp://camera at 640 x 480  -  no picture for 7 s",
         video.status.text())
    stalled = getattr(video._floating, "stalled", None)
    note("on the floating picture too",
         stalled is not None and not stalled.isHidden()
         and "7 s" in stalled.text())
    video._show_frame(picture)
    note("back: no longer said",
         "no picture" not in video.status.text()
         and (stalled is None or stalled.isHidden()), video.status.text())
    for _ in range(60):
        now[0] += 0.05
        video._show_frame(picture)
    note("and the rate is the new one, not the gap's",
         "20 fps" in video.status.text(), video.status.text())
finally:
    video._reader = None
    video_view.time = real_time
    video._floating.hide()
    video.close()

print("")
print("12. Clear under Map")
page.clear()
w.tile_server.clear = lambda: page.append("cleared")
w.on_tile_cache_clear()
note("the page forgets them after the disk has",
     page[:2] == ["cleared", "forgetSavedTiles();"], page[:3])
served = []
w.tile_server.get_tile = (
    lambda layer, z, x, y: served.append((layer, z, x, y)) or b"\x89PNG tile")
for tail in ("", "?3"):
    try:
        with real_urlopen("http://127.0.0.1:%d/t/osm/12/2400/1500%s"
                          % (w.tile_server.port, tail), timeout=5) as r:
            r.read()
    except Exception as e:
        served.append(str(e))
note("and a tile asked for under a new address is the same tile",
     served == [("osm", 12, 2400, 1500)] * 2, served)

w.close()
spin(0.2)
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
