"""The window keeps up with the aircraft, whatever has just happened to it.

From the second round of the review of V2.5.4 (2026-12-26). The real
MainWindow, with the web pages, the settings and the network kept out of it.
Each numbered part failed on V2.5.5:

1. Armed again with the Flight Summary still open: Save Track gave the new
   flight, and the first was lost.
2. Before its first position the aircraft was drawn at 0, 0 in the Atlantic,
   and thousands of kilometres were added to the flight.
3. A decimal parameter the aircraft had taken stayed marked as not written.
4. The 3D view kept the last height above ground after the aircraft had run
   out of terrain data, and after it was another aircraft.
5. A heartbeat crossing Disconnect put ARMED back up.
6. The waypoint "being flown to" stayed blue in RTL and other modes.
7. Another aircraft's clearances were worked out from the last one's home.
8. Efficiency over a flight with a gap divided all of the charge by a part
   of the distance.
9. One notch up in the message log was undone by the next message.
10. A serial port given on the command line was not the one shown.
11. The balance readings after a dropout went to the flight before it.
12. A Start Mission that failed left the points out of the queue.
13. A waypoint typed as 82.5 m was said to be set to 82 m.
"""

import os
import struct
import sys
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

from PySide6.QtCore import QEventLoop, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

import app_paths
import fpv_view
import main as app_main
import map_view
import mavlink_link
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
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: page.append(script)

app = QApplication.instance() or QApplication(sys.argv)
w = app_main.MainWindow("udp:127.0.0.1:14999")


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


def armed(yes, mode="AUTO"):
    w.on_status({"armed": "YES" if yes else "NO", "mode": mode})


print("")
print("1. armed again with the summary still open")
real_dialog = app_main.FlightSummaryDialog
flown = []


class Summary(real_dialog):
    """Left open while the aircraft is armed again."""

    def showEvent(self, event):
        super().showEvent(event)
        self.before = list(self._stats.track)
        armed(True)
        w.on_position(41.0, 30.0, 10.0, 0.0)
        flown.append((self.before, list(self._stats.track), self._stats))


app_main.FlightSummaryDialog = Summary
armed(True)
first = w._flight_stats
for n in range(5):
    w.on_position(40.0 + n / 1000.0, 29.0, 80.0, 0.0)
first.ever_airborne = True
first.start_time -= 120.0
armed(False)
spin(3.0, lambda: flown)
note("the summary opened", bool(flown))
if flown:
    before, after, shown = flown[0]
    note("its flight is still the one that was flown",
         len(before) == 5 and after == before,
         "%d points, then %d" % (len(before), len(after)))
    note("and the new one is recorded on its own",
         w._flight_stats is not shown and w._flight_stats.running
         and len(w._flight_stats.track) == 1)
app_main.FlightSummaryDialog = real_dialog
w._summary_window.close()

print("")
print("2. before the first position")
w._reset_vehicle_state()
w._last_lat = w._last_lon = None
w._flight_stats = stats = app_main.FlightStats()
armed(True)
page.clear()
w.on_position(0.0, 0.0, 35.0, 90.0)
# What ArduPlane 4.7.3 sent before its first fix: a second and eight
# minutes after its start, and after ten minutes of flying without GPS.
for lat, lon in ((8e-7, 9e-7), (0.00152, 0.00209), (0.0346, 0.1371)):
    w.on_position(lat, lon, 35.0, 90.0)
    w.on_ground_track(-1.0, 0.0)
note("nor is any of it called its place", w._last_lat is None, w._last_lat)
note("the aircraft is not drawn", not drawn("updatePosition"),
     drawn("updatePosition"))
note("its height is shown all the same",
     stats.alt_max == 35.0 and w._last_alt == 35.0)
w.on_position(40.0, 29.0, 36.0, 90.0)
w.on_position(40.001, 29.0, 37.0, 90.0)
note("then it is, and the flight is as long as it was",
     len(drawn("updatePosition")) == 2 and 100 < stats.distance_m < 120
     and len(stats.track) == 2, "%.0f m" % stats.distance_m)
w.on_position(0.0, 0.0, 38.0, 90.0)
w.on_position(0.00009, 0.00012, 38.0, 90.0)
note("lost again: the last one is kept",
     (w._last_lat, w._last_lon) == (40.001, 29.0), (w._last_lat, w._last_lon))
stats.on_position(40.0011, 0.0, 38.0)
note("on the meridian itself is a place", len(stats.track) == 3)
for where in ((51.478, 0.0), (5.55, -0.2), (0.31, 32.58), (0.0, 6.52)):
    stats.on_position(*where, 38.0)
note("and so are Greenwich, Accra, Kampala and the equator",
     len(stats.track) == 7, len(stats.track))
armed(False)

print("")
print("3. a decimal parameter")


def there(v):
    return struct.unpack("<f", struct.pack("<f", v))[0]


box = app_main.ParametersDialog(w)
model = box.table.model()


def typed(value, text):
    box.set_params({"BATT_AMP_PERVLT": (there(value), 9)})
    model.setData(model.index(0, 1), text, Qt.ItemDataRole.EditRole)


def colour():
    return box.table.item(0, 1).foreground().color().name()


for text in ("39.877", "0.35", "5.5", "-123.4"):
    typed(17.0, text)
    note("%s typed: waits to be written" % text,
         box.write_btn.isEnabled() and colour() == "#ffc107")
    want = box._edits["BATT_AMP_PERVLT"]
    box.set_write_results({"BATT_AMP_PERVLT": (want, there(want))})
    note("%s written: nothing left to write" % text,
         not box.write_btn.isEnabled() and not box._edits
         and colour() != "#ffc107" and "1 written" in box.status_label.text(),
         box.status_label.text())
typed(39.877, "39.877")
note("typing what is there already is no edit", not box._edits, box._edits)
typed(17.0, "20")
box.set_write_results({"BATT_AMP_PERVLT": (20.0, 18.0)})
note("two whole numbers a bit apart are not the same one",
     not mavlink_link.same_param_value(33554433, 33554432.0)
     and mavlink_link.same_param_value(5, 5.0))
note("one the aircraft really changed is still said to be",
     "1 written" != box.status_label.text(), box.status_label.text())
box.close()

print("")
print("4. the height above ground for the 3D view")
w._last_agl = 60.0
w.on_vehicle_terrain(900.0, 55.0, 100)
w.on_status({"agl": "55.0"})
note("known: used", w._last_agl == 55.0, w._last_agl)
w.on_vehicle_terrain(0.0, 0.0, 0)
note("no terrain data any more: not kept", w._last_agl is None, w._last_agl)

print("")
print("5. Disconnect, with a heartbeat on its way")


def connect(plane):
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
    w._connect_link("scripted")
    return spin(6.0, lambda: w.link is not None and w._was_connected
                and w.link._batt_params)


plane = Plane()
note("connected", connect(plane))
plane.report()
spin(2.0, lambda: w._armed)
note("armed is shown", w._armed)
link = w.link
crossing = threading.Thread(
    target=lambda: link.status_update.emit({"armed": "YES", "mode": "AUTO"}))
crossing.start()
crossing.join()
w.on_disconnect_requested()
spin(0.3)
note("disconnected: it does not come back", not w._armed)

print("")
print("6. the waypoint being flown to")
w._sent_mission = [{"id": n, "lat": 40 + n / 100, "lon": 29.0, "alt": 100.0,
                    "cmd": "WAYPOINT", "frame": "RELATIVE"} for n in (1, 2, 3)]


def blue():
    marks = drawn("setActiveWaypoint")
    return marks[-1] if marks else ""


w.on_status({"mode": "AUTO"})
w.on_mission_current(2)
marked = blue()
note("in AUTO: marked", "2" in marked, marked)
w.on_status({"mode": "RTL"})
none = blue()
w.on_mission_current(2)             # which it goes on saying
note("in RTL: not", none != marked and blue() == none, none)
w.on_status({"mode": "AUTO"})
note("back in AUTO: marked again", blue() == marked, blue())
w._sent_mission = []

print("")
print("7. another aircraft, whose home is not known yet")
w._home_alt_amsl = 500.0
w._last_agl = 60.0
note("connected", connect(Plane()))
note("the last one's home height is not used", w._home_alt_amsl is None,
     w._home_alt_amsl)
note("nor its height above ground", w._last_agl is None, w._last_agl)

print("")
print("11. the balance readings after a dropout")
w._flight_stats = app_main.FlightStats()        # as a dropout leaves it
seen = []
w._flight_stats.on_elevator = lambda *a: seen.append(a)
w._flight_stats.on_pitch_integrator = lambda v: seen.append(v)
w.link.elevator_update.emit(12, 0.1)
w.link.pitch_integrator_update.emit(0.5)
spin(0.2)
note("go to the flight being recorded", len(seen) == 2, seen)
w.on_disconnect_requested()

print("")
print("8. efficiency over a flight with a gap")


def part(start, minutes, metres, used_from, used_to):
    s = app_main.FlightStats()
    s.start_time, s.end_time = start, start + 60.0 * minutes
    s.distance_m, s.ever_airborne = metres, True
    s.mah_start, s.mah_end = used_from, used_to
    return s


one, two = part(0.0, 5, 5000.0, 0.0, 500.0), part(900.0, 5, 5000.0, 1500.0, 2000.0)
rows = dict(two.merged_with([one]).rows())
note("what was used while it was measured",
     rows["Efficiency"].startswith("100.0"), rows["Efficiency"])
note("Consumed is all of it, as before", rows["Consumed"] == "2000 mAh",
     rows["Consumed"])

print("")
print("9. the message log")
log = app_main.MessagesPanel()
log.resize(300, 300)
log.show()
spin()
bar = log.text_edit.verticalScrollBar()
line = log.text_edit.fontMetrics().lineSpacing()
for n in range(80):
    log.add_message("message %d" % n, 6)
note("follows", bar.value() == bar.maximum())


def wheel(notches):
    view = log.text_edit.viewport()
    at = QPointF(view.rect().center())
    app.sendEvent(view, QWheelEvent(
        at, QPointF(view.mapToGlobal(at.toPoint())), QPoint(),
        QPoint(0, 120 * notches), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


wheel(1)
kept = bar.value()
note("one notch is less than the slack it had",
     0 < bar.maximum() - kept <= 4, bar.maximum() - kept)
log.add_message("one more", 6)
note("scrolled back one notch: stays there", bar.value() == kept,
     (kept, bar.value()))
wheel(-2)
log.add_message("one more", 6)
note("and at the bottom again: follows again", bar.value() == bar.maximum())
bar.setValue(bar.maximum() - 1)         # Qt's doing, as the text wraps anew
log.add_message("one more", 6)
note("moved with nobody touching it: still follows",
     bar.value() == bar.maximum(), (bar.value(), bar.maximum()))
bar.triggerAction(bar.SliderAction.SliderSingleStepSub)
kept = bar.value()
log.add_message("one more", 6)
note("one line back with the keys: stays there", bar.value() == kept)
bar.triggerAction(bar.SliderAction.SliderToMaximum)
wheel(1)
tall = 300
while bar.maximum() > bar.value() and tall < 400:
    tall += 1                           # the end comes up to the reader
    log.resize(300, tall)
    spin()
log.add_message("one more", 6)
at_end = bar.value() == bar.maximum()
log.resize(300, tall - 2 * line)
spin()
log.add_message("one more", 6)
note("made larger, so that the end is in sight: follows again, and after",
     at_end and bar.value() == bar.maximum(), (bar.value(), bar.maximum()))
log.resize(300, 300)
spin()
bar.triggerAction(bar.SliderAction.SliderToMaximum)
wheel(1)
tall = 300
while bar.maximum() > bar.value() and tall < 400:
    tall += 1
    log.resize(300, tall)
    spin()
log.resize(300, tall - 2 * line)        # and no message in between
spin()
log.add_message("one more", 6)
note("made larger and smaller, and no message in between: the same",
     at_end and bar.value() == bar.maximum(), (bar.value(), bar.maximum()))
bar.triggerAction(bar.SliderAction.SliderToMaximum)
for less in (1, 2, 3, 4):
    log.resize(300, 300)
    spin()
    bar.setValue(bar.maximum())
    log.resize(300, 300 - less * line)
    spin()
    log.add_message("one more", 6)
    note("made %d lines shorter: still follows, as before" % less,
         bar.value() == bar.maximum(), (bar.value(), bar.maximum()))
for n in range(600):
    log.add_message("message %d" % n, 6)
note("full, and the oldest dropping off: still follows",
     bar.value() == bar.maximum())
log.close()

print("")
print("10. a serial port given on the command line")
import serial.tools.list_ports


class Port:
    def __init__(self, device):
        self.device, self.description, self.hwid = device, device, ""
        self.name, self.manufacturer, self.product = device, "", ""
        self.vid = self.pid = self.serial_number = self.location = None


real_ports = serial.tools.list_ports.comports
serial.tools.list_ports.comports = lambda *_a, **_k: [
    Port("COM3"), Port("COM7"), Port("COM9")]
try:
    panel = app_main.ConnectionPanel("Serial", "com7", "115200")
    note("is the one shown", panel.serial_port_combo.currentData() == "COM7"
         and panel.baud_combo.currentText() == "115200",
         (panel.serial_port_combo.currentData(), panel.baud_combo.currentText()))
    panel = app_main.ConnectionPanel("Serial", "com5", "57600")
    note("one that is not there: the first, as before",
         panel.serial_port_combo.currentData() == "COM3",
         panel.serial_port_combo.currentData())
finally:
    serial.tools.list_ports.comports = real_ports

print("")
print("12. a Start Mission that fails")
ask = app_main.MissionStartDialog.ask
app_main.MissionStartDialog.ask = staticmethod(
    lambda *_a, **_k: (120.0, "RELATIVE", "LOITER", True))


def queue(*ids):
    return [{"id": n, "lat": 40.0 + n / 100.0, "lon": 29.0, "alt": None,
             "cmd": "WAYPOINT", "frame": "RELATIVE"} for n in ids]


def failing():
    plane = Plane()
    connect(plane)
    plane.report()                      # armed: else Start changes no mode
    spin(4.0, lambda: w.link._was_armed)
    plane.lose_next = {"MISSION_CLEAR_ALL": 1}
    w._waypoint_queue = queue(1, 2, 3)
    w._sent_mission = []
    w.on_start_mission()
    return plane


plane = failing()
note("started: out of the queue, as before",
     not w._waypoint_queue and len(w._sent_mission) == 3)
page.clear()
w.link._mission_deadline = 0.0
spin(3.0, lambda: w._waypoint_queue)
note("no answer: in the queue again, as they were drawn",
     [(p["id"], p["alt"], p["cmd"]) for p in w._waypoint_queue]
     == [(n, None, "WAYPOINT") for n in (1, 2, 3)] and not w._sent_mission,
     w._waypoint_queue)
note("on the map too, and Start Mission can be pressed",
     len(drawn("uncommitWaypoints")) == 1
     and w.waypoint_panel.start_btn.isEnabled()
     and not w.waypoint_panel.update_btn.isEnabled())
w.on_start_mission()
note("pressed: it goes", spin(4.0, lambda: plane.mode == AUTO)
     and len(plane.items[0]) == 4 and len(w._sent_mission) == 3,
     "%d items" % len(plane.items[0]))
note("ending in a loiter, on the map as well",
     plane.items[0] and plane.items[0][-1].command == M.MAV_CMD_NAV_LOITER_UNLIM
     and drawn("setWaypointKind")[-1:] != [])
w.on_disconnect_requested()

plane = failing()
w._waypoint_queue = queue(4)            # the next one has been begun
page.clear()
w.link._mission_deadline = 0.0
spin(1.0, lambda: drawn("markMissionUnsent"))
note("with the next mission begun: that one is left alone",
     [p["id"] for p in w._waypoint_queue] == [4] and len(w._sent_mission) == 3
     and len(drawn("markMissionUnsent")) == 1)
w.on_disconnect_requested()

# A landing that Start made a loiter, all of it measured from sea level, and
# what the pilot did to it on the map while it was on its way.
app_main.MissionStartDialog.ask = staticmethod(
    lambda *_a, **_k: (900.0, "ABSOLUTE", "LOITER", True))
for what, edit, left in (
        ("made a waypoint", ("WAYPOINT", 900.0), ("WAYPOINT", 900.0)),
        ("given a height", ("LOITER", 950.0), ("LOITER", 950.0)),
        ("made a landing", ("LAND", 0.0), ("LAND", 0.0)),
        ("let be", None, ("LAND", 0.0))):
    w._mission_default_alt = 70.0
    plane = Plane()
    connect(plane)
    plane.lose_next = {"MISSION_CLEAR_ALL": 1}
    w._waypoint_queue = queue(1, 2)
    w._waypoint_queue[1].update(cmd="LAND", alt=0.0)
    w._sent_mission = []
    w.on_start_mission()
    if edit:
        w.on_waypoint_alt_changed(2, edit[1])
        w.on_waypoint_cmd_changed(2, edit[0])
    page.clear()
    w.link._mission_deadline = 0.0
    spin(3.0, lambda: w._waypoint_queue)
    note("a landing, %s: %s at %g m" % ((what,) + left),
         [(p["cmd"], p["alt"]) for p in w._waypoint_queue]
         == [("WAYPOINT", None), left], w._waypoint_queue)
    if edit:
        w.on_disconnect_requested()
note("and nothing left of what they were to be measured from",
     [p["frame"] for p in w._waypoint_queue] == ["RELATIVE"] * 2
     and w._mission_default_alt == 70.0
     and "RELATIVE" in drawn("uncommitWaypoints")[-1], w._mission_default_alt)
w.on_disconnect_requested()
app_main.MissionStartDialog.ask = ask

print("")
print("13. what is said about a waypoint's height")
w._waypoint_queue, w._sent_mission = queue(1), []
said = []
w.on_command_feedback = said.append
for metres, words in ((82.5, "82.5 m"), (82.25, "82.25 m"), (0.1, "0.1 m"),
                      (120.0, "120 m"), (0.0, "0 m"), (1200.0, "1200 m")):
    w.on_waypoint_alt_changed(1, metres)
    note("%s, and that is what it is" % words,
         said[-1] == "Waypoint altitude set to " + words
         and w._waypoint_queue[0]["alt"] == metres, said[-1])
w._waypoint_queue = []

w.close()
spin(0.2)
print("")
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
