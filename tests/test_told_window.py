"""What the pilot is told by the window, and was not (2026-12-27).

From the ground crew check of V2.6.0. The real MainWindow, with the web
pages, the settings and the network kept out of it.

1. 1300 typed where 1000 is the most became 130, -50 became 0, and went out.
2. ABORT LANDING pressed twice in a hurry started the landing again.
3. The Flight Summary held RTL and ARM until it was closed, and could not be
   opened again after that.
4. Home Reach: two dashes with a wind the aircraft cannot beat, and OK over a
   battery the aircraft itself calls critical.
5. The last known position had no time and no height, and was gone with
   MavGCS.
6. While connecting there was half a minute of DISCONNECTED.
7. NOT READY TO ARM for an aircraft lost in the air.
8. Clear in AUTO took the flown mission off the map without a word.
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

from PySide6.QtCore import QEvent, QEventLoop, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QFocusEvent, QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QDialogButtonBox, QDoubleSpinBox,
                               QLabel)

import app_paths
import fpv_view
import main as app_main
import map_view
import mavlink_link
from scripted_plane import Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % ascii(detail)) if detail != "" else ""),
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


def line():
    return w.command_label._full


class Clock:
    """time, as main.py sees it, with a hand to move it."""

    def __init__(self):
        self.now = 1000.0

    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self):
        return self.now


print("")
print("1. a number the box does not take")


def asked(act, value=50.0, low=0.0, high=1000.0, **more):
    """Lets act(dialog, box) loose on the dialog: (what came of it, text)."""
    seen = []

    def go():
        dialog = app.activeModalWidget()
        box = dialog.findChild(QDoubleSpinBox)
        box.setFocus()
        box.selectAll()
        act(dialog, box)
        seen.append((box.text(), [t.text() for t in dialog.findChildren(QLabel)
                                  if t.isVisible()]))
        if dialog.isVisible():
            dialog.reject()
    QTimer.singleShot(0, go)
    number, ok = app_main.ask_number(None, "Title", "Label:", value=value,
                                     minValue=low, maxValue=high, decimals=0,
                                     **more)
    return (number if ok else None,) + seen[0]


def ok_button(dialog):
    return dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok)


def typed(text, *after):
    def act(dialog, box):
        QTest.keyClicks(box, text)
        for step in after:
            step(dialog, box)
    return act


def press_ok(dialog, _box):
    QTest.mouseClick(ok_button(dialog), Qt.MouseButton.LeftButton)


def enter(_dialog, box):
    QTest.keyClick(box, Qt.Key.Key_Return)


def leave(dialog, box):
    dialog.findChild(QDialogButtonBox).button(
        QDialogButtonBox.Cancel).setFocus()
    app.sendEvent(box, QFocusEvent(QEvent.Type.FocusOut))


for name, after in (("OK", press_ok), ("Enter", enter)):
    got = asked(typed("1300", after))
    note("1300 and %s: it stays, and nothing is sent" % name,
         got[0] is None and got[1] == "1300", got)
got = asked(typed("1300", leave, press_ok))
note("nor after another place has been clicked",
     got[0] is None and got[1] == "1300", got)
note("what is allowed is said",
     "Allowed here: 0 to 1000" in got[2], got[2])
got = asked(typed("-50", press_ok), high=10000.0, tenths=True)
note("-50 is not 0", got[0] is None and got[1] == "-50", got)


def back(_dialog, box):
    QTest.keyClick(box, Qt.Key.Key_Backspace)


got = asked(typed("1300", back, press_ok))
note("one key back, and it goes", got[0] == 130.0, got)
got = asked(typed("120", press_ok))
note("an ordinary height: as before, and no word about limits",
     got[0] == 120.0, got)
got = asked(typed("1000", enter))
note("the last one that is allowed", got[0] == 1000.0, got)
got = asked(typed("1300", lambda _d, box: QTest.keyClick(box, Qt.Key.Key_Down)))
note("arrow down from 1300 is 1000, not 129", got[1] == "1000", got[1])

fly = app_main.FlyToDialog(45.0)
fly.lat_edit.setText("40.1")
fly.lon_edit.setText("29.1")
fly.show()
fly.alt_spin.setFocus()
fly.alt_spin.selectAll()
QTest.keyClicks(fly.alt_spin, "1300")
QTest.mouseClick(fly.fly_btn, Qt.MouseButton.LeftButton)
note("Fly to Lat / Lon: not sent, and why",
     fly.values() is None and fly.isVisible()
     and fly.error_label.text() == "Allowed here: 0 to 1000 m",
     (fly.values(), fly.error_label.text()))
fly.alt_spin.selectAll()
QTest.keyClicks(fly.alt_spin, "130")
note("put right, the word is gone", fly.error_label.text() == "")
QTest.mouseClick(fly.fly_btn, Qt.MouseButton.LeftButton)
note("and it goes", fly.values() == (40.1, 29.1, 130.0), fly.values())

start = app_main.MissionStartDialog(3, 45.0)
start.show()
ok = start.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok)
start.alt_spin.setFocus()
start.alt_spin.selectAll()
QTest.keyClicks(start.alt_spin, "1300")
start.frame_combo.setFocus()
note("Start Mission: OK is off, and why", not ok.isEnabled()
     and start.alt_spin.text() == "1300 m" and any(
         t.isVisible() and t.text() == "Allowed here: 0 to 1000 m"
         for t in start.findChildren(QLabel)), start.alt_spin.text())
start.alt_spin.selectAll()
QTest.keyClicks(start.alt_spin, "130")
note("put right, it is on", ok.isEnabled() and start.alt_spin.value() == 130.0)
start.close()

print("")
print("2. ABORT LANDING, twice")
panel = w.mode_panel
sent = []
panel.mode_requested.disconnect()
panel.abort_landing_requested.disconnect()
panel.mode_requested.connect(sent.append)
panel.abort_landing_requested.connect(lambda: sent.append("abort"))
clock = Clock()
app_main.time, real_time = clock, app_main.time
try:
    land = panel.buttons["AUTOLAND"]
    panel.set_active_mode("LOITER")
    land.click()
    note("AUTOLAND: at once, as before", sent == ["AUTOLAND"], sent)
    panel.set_active_mode("AUTOLAND")
    land.click()
    note("ABORT LANDING: at once, as before", sent[1:] == ["abort"], sent)
    land.click()
    note("again before it has answered: the abort again", sent[2:]
         == ["abort"], sent)
    panel.set_active_mode("RTL")
    clock.now += 0.4
    land.click()
    note("again once it has: not a new landing", sent[3:] == [], sent)
    note("and that is said", line()
         == "Landing just aborted - press AUTOLAND again to land", line())
    clock.now += 2.0
    land.click()
    note("2 s later it is meant", sent[3:] == ["AUTOLAND"], sent)
finally:
    app_main.time = real_time
panel.mode_requested.disconnect()
panel.abort_landing_requested.disconnect()
panel.mode_requested.connect(w.on_mode_requested)
panel.abort_landing_requested.connect(w.on_abort_landing)

print("")
print("3. the Flight Summary")


def armed(yes, mode="AUTO"):
    w.on_status({"armed": "YES" if yes else "NO", "mode": mode})


def flight(lat):
    armed(True)
    for n in range(5):
        w.on_position(lat + n / 1000.0, 29.0, 80.0, 0.0)
    w._flight_stats.ever_airborne = True
    w._flight_stats.start_time -= 120.0
    armed(False)


def summaries():
    spin(0.05)
    return [d for d in w.findChildren(app_main.FlightSummaryDialog)
            if d.isVisible()]


def click_time():
    at = QPointF(5, 5)
    app.sendEvent(w.flight_time_label, QMouseEvent(
        QEvent.Type.MouseButtonRelease, at, at, Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


held = []


def give_up():
    # Before, everything stood still here until it was closed.
    box = app.activeModalWidget()
    if box is not None:
        held.append(box.windowTitle())
        box.close()


QTimer.singleShot(500, give_up)
click_time()
note("before the first flight a click does nothing", not summaries())
flight(40.0)
up = summaries()
note("it opens, and holds nothing", len(up) == 1 and not held
     and app.activeModalWidget() is None, (len(up), held))
pressed = []
w.mode_panel.mode_requested.connect(pressed.append)
QTest.mouseClick(w.mode_panel.buttons["RTL"], Qt.MouseButton.LeftButton)
w.mode_panel.mode_requested.disconnect(pressed.append)
note("RTL works beside it", pressed == ["RTL"], pressed)
if up:
    first = up[0]._stats
    up[0].accept()
    note("closed", not summaries())
    click_time()
    up = summaries()
    note("the flight time, clicked: there it is again",
         len(up) == 1 and up[0]._stats is first)
    click_time()
    note("clicked again: still one", len(summaries()) == 1)
    armed(True)
    w.on_position(41.0, 29.0, 80.0, 0.0)
    note("flying again: the one shown stays the flight it was",
         w._flight_stats is not first and len(first.track) == 5,
         len(first.track))
    armed(False)
    note("a hop that is no flight does not take its place",
         w._last_summary[0] is first)
    up[0].accept()
    flight(42.0)
    up = summaries()
    note("the next flight has its own", len(up) == 1
         and up[0]._stats is not first and len(up[0]._stats.track) == 5)
    [d.accept() for d in up]

print("")
print("4. Home Reach")
clock = Clock()
app_main.time = clock
try:
    def aircraft(airspeed, wind, seconds=45, mode="RTL", flying=True,
                 battery=1, bearing=270.0, away=3000.0, wind_from=270.0,
                 over_ground=5.0):
        """What the box says of it: three kilometres east of home, by
        default, with the wind from the west."""
        est = app_main.ReturnHomeEstimator()
        w._return_home = est
        w._was_connected, w._mode = True, "MANUAL"
        w.on_status({"mode": mode})
        getattr(w, "on_flying", lambda _f: None)(flying)
        w.on_battery_limits(5000.0, 1000.0)
        getattr(w, "on_battery_state", lambda _s: None)(battery)
        w.on_home_distance(away)
        w.on_home_bearing(bearing)
        w.on_wind(wind_from, wind)
        w.on_nav_target(bearing, 1000.0)
        go_on(airspeed, seconds, over_ground)
        return drawn("setReturnHome")[-1]

    def go_on(airspeed, seconds, over_ground=5.0):
        """Whether it said NO, every half second of this."""
        said = []
        for _ in range(seconds * 2):
            clock.now += 0.5
            w.on_battery_power(10.0, 1000.0)
            w.on_vfr(airspeed, over_ground, 0.0)
            w._push_return_home()
            said.append('"NO"' in drawn("setReturnHome")[-1])
        return said

    def eta():
        return drawn("setEta")[-1]

    text = aircraft(15.0, 3.0)
    note("little wind: OK, as before", '"OK"' in text or "'OK'" in text, text)
    note("with a time to the waypoint", "3:20" in eta(), eta())
    text = aircraft(15.0, 18.0)
    note("a headwind of 18 against 15: NO", "NO" in text, text)
    note("and no time to a waypoint it is blown away from",
         "--" in eta() and "3:20" not in eta(), eta())
    text = aircraft(15.0, 18.0, wind_from=0.0)
    note("the same from the side", "NO" in text, text)
    text = aircraft(15.0, 18.0, wind_from=90.0)
    note("the same from behind: it gets home", "OK" in text, text)
    for name, more in (
            ("standing on the ground in that wind", {"flying": False}),
            ("on its rotors", {"mode": "QLOITER"}),
            ("half a minute after take-off", {"seconds": 35}),
            # A quadplane in a mission: its airspeed is the wind's, and its
            # mode does not say that it hovers.
            ("hovering in AUTO", {"mode": "AUTO", "over_ground": 1.0,
                                  "seconds": 300}),
            ("hovering in GUIDED, on its way at 6 m/s",
             {"mode": "GUIDED", "over_ground": 6.0, "seconds": 300})):
        text = aircraft(15.0, 18.0, **more)
        note("%s: nothing is claimed, as before" % name,
             "NO" not in text and "OK" not in text and "--" in text, text)
    aircraft(20.0, 8.0, mode="AUTO", over_ground=20.0)
    note("nor after flying there: a VTOL landing in AUTO, away from home",
         not any(go_on(8.0, 300, over_ground=1.0)))
    text = aircraft(15.0, 18.0, mode="AUTO", over_ground=30.0)
    note("on its wing in AUTO, with that wind at its back: NO", "NO" in text,
         text)
    aircraft(22.0, 18.0)
    note("slow for a moment, but it has flown faster: no NO from the wind",
         not any(go_on(14.0, 1)))
    # Take-off at full throttle, and then down to the speed it cruises at.
    aircraft(27.0, 18.0)
    said = go_on(15.0, 80)
    note("the climb out counts for a minute, not for the whole flight",
         not any(said[:110]) and all(said[-10:]),
         (said.index(True) / 2.0 if any(said) else None))
    text = aircraft(15.0, 3.0, battery=3)
    note("a critical battery, by its own word: not OK",
         "OK" not in text and "RETURN HOME" in text, text)
    note("low is the pilot's own limit: as before",
         "OK" in aircraft(15.0, 3.0, battery=2))
finally:
    app_main.time = real_time


def voltage(state):
    """The colours in the first row of the battery box."""
    hud = app_main.ArtificialHorizon()
    hud.resize(700, 500)
    hud.set_battery_voltage(11.1)
    if hasattr(hud, "set_battery_state"):
        hud.set_battery_state(state)
    picture = QImage(hud.size(), QImage.Format.Format_RGB32)
    hud.render(picture)
    box = hud._battery_box_rect().toRect()
    seen = {"white": 0, "yellow": 0, "red": 0}
    for y in range(box.top() + 3, box.top() + 20):
        for x in range(box.left() + 4, box.left() + 70):
            c = QColor(picture.pixel(x, y))
            r, g, b = c.red(), c.green(), c.blue()
            if r > 180:
                seen["white" if b > 180 else
                     "yellow" if g > 180 and b < 90 else
                     "red" if g < 110 and b < 110 else "white"] += 1
    return max(seen, key=seen.get), seen


for state, colour in ((0, "white"), (1, "white"), (2, "yellow"), (3, "red"),
                      (4, "red"), (6, "white")):
    got = voltage(state)
    note("battery state %d: the voltage in %s" % (state, colour),
         got[0] == colour, got)

print("")
print("5. the last known position")
folder = pathlib.Path(tempfile.mkdtemp(prefix="mavgcs-test-place-"))
kept = folder / "last_position.json"
shown = []


class Shown:
    def __init__(self, lat, lon, _parent=None, when=""):
        shown.append((lat, lon, when))

    def exec(self):
        pass


real_qr, app_main.PositionQrDialog = app_main.PositionQrDialog, Shown
w.on_disconnect_requested()
w._last_lat = w._last_lon = w._last_fix = None
w.on_qr_requested()
note("none yet, none kept: said, as before", not shown
     and line() == "No position yet - nothing to put in a QR code.", line())
armed(True)
w.on_position(40.123456, 29.654321, 120.4, 90.0)
w.on_ground_track(241.0, 18.2)
note("a test, or anything but main(), leaves nothing behind",
     w._position_file is None if hasattr(w, "_position_file") else False)
if hasattr(w, "keep_position_in"):
    w.keep_position_in(kept)
    w.on_position(40.123456, 29.654321, 120.4, 90.0)
    w.on_ground_track(241.0, 18.2)
    w.on_qr_requested()
    day = time.strftime("%Y-%m-%d %H:")
    note("when, how high, how fast and which way", shown[-1][:2]
         == (40.123456, 29.654321) and shown[-1][2].startswith(day)
         and shown[-1][2].endswith(
             "\n120 m above home, 18 m/s towards 241\u00b0"), shown[-1:])
    note("kept in the file while it flies", kept.exists())
    w.on_position(40.2, 29.7, 90.0, 90.0)
    w.on_ground_track(-1.0, 0.2)
    note("not at every message",
         "40.123456" in kept.read_text(encoding="utf-8"))
    armed(False)
    w._on_link_gone()
    note("but when the link is lost", "40.2" in kept.read_text("utf-8"))
    # Another aircraft, on the bench.
    armed(False)
    w.on_position(41.5, 28.5, 0.0, 0.0)
    w.on_ground_track(-1.0, 0.0)
    w._on_link_gone()
    note("one that was only looked at does not take its place",
         "40.2" in kept.read_text("utf-8"))
    # Opened again.
    w._last_lat = w._last_lon = w._last_fix = None
    w.on_qr_requested()
    note("after a restart it is still there", shown[-1][:2] == (40.2, 29.7)
         and shown[-1][2].endswith("\n90 m above home"), shown[-1:])
    for height, words in ((-8.4, "8 m below home"), (-0.4, "0 m above home")):
        text = app_main.describe_position({"at": 1.0, "alt": height})
        note("%s: %s" % (height, words), text.endswith("\n" + words), text)
    for bad in ("", "{", "[]", "3", '{"lat": 40.0}',
                '{"lat": 400, "lon": 29, "at": 1}',
                '{"lat": NaN, "lon": 29, "at": 1}',
                '{"lat": "x", "lon": 29, "at": 1}'):
        kept.write_text(bad, encoding="utf-8")
        before = len(shown)
        w.on_qr_requested()
        if len(shown) != before:
            note("a spoiled file is no position", False, bad)
            break
    else:
        note("a spoiled file is no position", True)
    w.keep_position_in(folder / "not there" / "x.json")
    w._last_fix = {"lat": 1.0, "lon": 2.0, "alt": 3.0, "at": time.time()}
    w._save_position()
    note("a folder that cannot be written to harms nothing", True)
    w.keep_position_in(None)
app_main.PositionQrDialog = real_qr
dialog = real_qr(40.0, 29.0, w)
note("the window itself: the same code and numbers as before",
     any(t.text() == "40.000000, 29.000000"
         for t in dialog.findChildren(QLabel)))
dialog.deleteLater()

print("")
print("6. while connecting")
quiet = Plane()
quiet._queue.clear()
mavlink_link._open_mavlink_connection = lambda *_a, **_k: quiet
w.on_connect_requested("scripted")
note("at once", line() == "Connecting...", line())
spin(20.0, lambda: "hear" in line())
note("nothing heard yet: that is what it waits for",
     line() == "Waiting to hear the aircraft - up to 30 seconds", line())
note("the big word stays what it is", w.status_label.text() == "DISCONNECTED")
quiet.report()
spin(20.0, lambda: w._was_connected)
note("heard: the line is gone", w._was_connected and line() != (
    "Waiting to hear the aircraft - up to 30 seconds"), line())

print("")
print("7. lost in the air")


def state():
    return w.vehicle_state_label.text()


quiet.report()
spin(20.0, lambda: state() == "ARMED")
note("armed", state() == "ARMED", state())
w.on_disconnect_requested()
note("disconnected: unknown, and it was armed",
     state() == "UNKNOWN - WAS ARMED", state())
w.on_disconnect_requested()
note("still, however often", state() == "UNKNOWN - WAS ARMED", state())
w.on_connect_requested("scripted")
note("nor is it known while connecting", state() == "UNKNOWN - WAS ARMED",
     state())
spin(20.0, lambda: quiet.report(armed=False) or (
    w._was_connected and state() != "UNKNOWN - WAS ARMED"))
note("heard again: what it says now", state() == "NOT READY TO ARM", state())
w.on_disconnect_requested()
note("lost on the ground, disarmed: as before", state() == "NOT READY TO ARM",
     state())

# A fence half-way up when Disconnect is pressed: neither it nor the one
# before is to come back as armed.
half, failed = Plane(FENCE_ENABLE=1.0), []
half.stop_asking_at = 2
mavlink_link._open_mavlink_connection = lambda *_a, **_k: half
w.on_connect_requested("scripted")
spin(20.0, lambda: half.report(armed=False) or w._was_connected)
told, w.map_view.set_fence_failed = (w.map_view.set_fence_failed,
                                     lambda *a: failed.append(a))
box = [(40.0, 29.0), (40.1, 29.0), (40.1, 29.1)]
w._fence_points = [(41.0, 29.0), (41.1, 29.0), (41.1, 29.1)]
w.on_fence_requested(box)
spin(20.0, lambda: len(half.sent("MISSION_ITEM_INT")) == 2)
w.on_disconnect_requested()
note("a fence half-way up: said on the map, and the old one is not believed",
     failed == [("disconnected", True, False)] and not w._pending_fence
     and not w._fence_points, failed)
w.on_connect_requested("scripted")
spin(20.0, lambda: half.report(armed=False) or w._was_connected)
w.on_disconnect_requested()
note("none on its way: nothing is said of one", len(failed) == 1, failed)
w.map_view.set_fence_failed = told

print("")
print("8. Clear in AUTO")
WORD = "Map cleared - the aircraft is still flying its mission"
route = [{"id": n, "lat": 40 + n / 100, "lon": 29.0, "alt": 100.0,
          "cmd": "WAYPOINT", "frame": "RELATIVE"} for n in (1, 2)]


def clear(mode="AUTO", sent=True, is_armed=True, connected=True):
    w._was_connected = connected
    w.on_status({"mode": mode, "armed": "YES" if is_armed else "NO"})
    w._sent_mission = list(route) if sent else []
    w._waypoint_queue = [] if sent else list(route)
    w.command_label.setText("")
    w.waypoint_panel.clear_btn.click()
    return line(), not w._sent_mission and not w._waypoint_queue


note("the mission being flown: said, and cleared as before",
     clear() == (WORD, True), line())
note("not flying it: nothing to say", clear(mode="LOITER") == ("", True))
note("only drawn: nothing to say", clear(sent=False) == ("", True))
note("on the ground: nothing to say", clear(is_armed=False) == ("", True))
note("not connected: nothing to say", clear(connected=False) == ("", True))


class Cleared:
    def heard(self):
        return True

    def clear_mission(self):
        pass


w.link = Cleared()
w.waypoint_panel.clear_mission_requested.emit()
note("held for 3 s it goes from the aircraft too: not said",
     clear() == ("", True), line())
w.link = None
w._was_connected = False
w._flight_stats = app_main.FlightStats()

panel, did = app_main.WaypointMissionPanel(), []
panel.HOLD_DURATION_MS = 200
panel.clear_mission_requested.connect(lambda: did.append("aircraft"))
panel.clear_requested.connect(lambda: did.append("map"))
panel.show()
button = panel.clear_btn
on, beside = button.rect().center(), QPoint(button.width() + 40, 5)


def hold(until, end):
    did.clear()
    QTest.mousePress(button, Qt.LeftButton, Qt.NoModifier, on)
    spin(20.0 if until else 0.05, lambda: until and did)
    QTest.mouseMove(button, end)
    QTest.mouseRelease(button, Qt.LeftButton, Qt.NoModifier, end)
    spin(0.1)
    return did


note("held to the end, let go on the button: both, once",
     hold(True, on) == ["aircraft", "map"], did)
note("held to the end, let go beside it: both as well, once",
     hold(True, beside) == ["aircraft", "map"], did)
note("a click: the map only", hold(False, on) == ["map"], did)
note("pressed, and slid off before the end: nothing",
     hold(False, beside) == [], did)
panel.close()

w.close()
print("")
print("FAILED: %s" % ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
