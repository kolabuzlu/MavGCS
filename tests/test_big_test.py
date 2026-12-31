"""The five faults of the big test, 2026-12-31. Each part failed before.

1. The aircraft's data stopped and its heartbeat went on: the old numbers
   stood there as if they were live, over "loss 0.0%".
2. Beyond the 180 degree line, a click, a waypoint and home went out as
   180.0047, which the aircraft refuses. A fence across that line is refused
   here, before the aircraft is asked to forget the one it has: ArduPlane
   takes the aircraft to be outside such a fence, and flies home.
3. An aircraft that crossed that line jumped across the map.
4. "nan", "inf" and 1e39 were taken for values of a parameter, and one too
   large to send stopped the writing without a word.
5. A wind that the aircraft does not know took the numbers off the HUD.

And everywhere else on the earth, nothing is any different.
"""

import math
import os
import random
import re
import sys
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

from PySide6.QtCore import Qt
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

import app_paths
import conditions
import fpv_view
import main as app_main
import map_view
import mavlink_link
import terrain_provider
import video_view
from mavlink_link import MavlinkLink
from scripted_plane import M, Plane

# As in test_multilink: a console may not have every mark in its code page.
try:
    sys.stdout.reconfigure(errors="backslashreplace")
except Exception:
    pass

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

app = QApplication.instance() or QApplication(sys.argv)

print("")
print("1. the data stops, the heartbeat goes on")
MavlinkLink.LINK_STATS_INTERVAL_S = 0.2
IN_THE_AIR_S = getattr(MavlinkLink, "OLD_AFTER_S", 0.0)
MavlinkLink.OLD_AFTER_S = 4.0           # 10 in the air; the rule is the same
plane = Plane()
mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
link = MavlinkLink("scripted")
texts, stats, winds, said = [], [], [], []
now = Qt.ConnectionType.DirectConnection
link.status_text_update.connect(lambda t, s: texts.append((t, s)), now)
link.link_stats_update.connect(stats.append, now)
link.wind_update.connect(lambda a, b: winds.append((a, b)), now)
link.command_feedback.connect(said.append, now)
link.start()


def position():
    plane.say(M.MAVLink_global_position_int_message(
        1000, 406600000, 301050000, 1200000, 100000, 0, 0, 0, 0))


def attitude():
    plane.say(M.MAVLink_attitude_message(1000, 0.1, 0.0, 1.0, 0, 0, 0))


def speed():
    plane.say(M.MAVLink_vfr_hud_message(20.0, 21.0, 90, 50, 100.0, 0.0))


def fly(seconds, *kinds):
    """So long, with a heartbeat and these ten times a second."""
    end = time.time() + seconds
    while time.time() < end:
        plane.report()
        for kind in kinds:
            kind()
        time.sleep(0.1)


def battery():
    plane.status(1)


def told():
    return [(t, s) for t, s in texts if "but its data" in t]


def old_s():
    return stats[-1].get("old_s", 0.0) if stats else 0.0


EVERYTHING = position, attitude, speed, battery
fly(6.0, *EVERYTHING)
note("all of it comes: nothing is said",
     stats and not told() and not old_s(), told())
fly(7.0, attitude, speed, battery)
note("position alone stops: said once, which, as a warning",
     [s for _t, s in told()] == [4]
     and "(position and height)" in told()[0][0], told())
note("and the meter knows for how long", 4.0 <= old_s() <= 9.0, old_s())
fly(1.0, *EVERYTHING)
note("it comes again: said once, and the meter is a meter again",
     len([1 for t, _s in texts if "coming again" in t]) == 1
     and old_s() == 0.0, texts[-2:])
texts.clear()
fly(6.0)
note("only the heartbeat is left: said once, of all of it",
     len(told()) == 1 and "its data has not come" in told()[0][0], told())
fly(1.0, *EVERYTHING)
texts.clear()
plane.say = lambda _msg: None       # not even an answer
time.sleep(6.5)
del plane.say
fly(1.0, *EVERYTHING)
note("a link that is silent is not this: only the old words for that",
     not told() and any("No data from the aircraft" in t for t, _s in texts),
     texts)


class Clock:
    """Seconds that pass at once."""
    now = 1000.0

    def monotonic(self):
        return self.now


class Poor:
    """A link on which the heartbeat comes each second, and nothing else."""
    SHOWN_DATA = getattr(MavlinkLink, "SHOWN_DATA", {})
    OLD_AFTER_S = IN_THE_AIR_S
    _said_connected = True
    _old_looked = None

    def __init__(self):
        self._shown_at = dict.fromkeys(self.SHOWN_DATA, Clock.now)
        self._shown_missed = dict.fromkeys(self.SHOWN_DATA, 0.0)
        self._shown_old = set()
        self.status_text_update = self
        self.said = []

    def emit(self, text, _severity):
        self.said.append(text)

    def heard_ago(self):
        return 0.5


def seconds_until_told(loss_pct):
    look = getattr(MavlinkLink, "_note_old_data", None)
    if look is None:
        return None
    real, mavlink_link.time = mavlink_link.time, Clock()
    try:
        poor = Poor()
        for second in range(120):
            mavlink_link.time.now = 1000.0 + second
            look(poor, loss_pct)
            if poor.said:
                return second
    finally:
        mavlink_link.time = real
    return None


link.stop()
waits = [seconds_until_told(loss) for loss in (0.0, 50.0, 96.0, 100.0)]
note("a poor radio may delay it, but for half a minute at the most",
     waits == [10, 20, 30, 30], waits)

plane = Plane()
link = MavlinkLink("scripted")
link.wind_update.connect(lambda a, b: winds.append((a, b)), now)
link.command_feedback.connect(said.append, now)
link.start()
w = app_main.MainWindow("udp:127.0.0.1:14999")
w.link = link
meter = {"rx_bps": 900.0, "rx_mps": 30.0, "tx_bps": 40.0, "loss_pct": 0.0,
         "silent_s": 0.0}
w.on_link_stats(dict(meter))
before = w.link_stats_label.text()
w.on_link_stats(dict(meter, old_s=0.0))
note("the window, while it comes: as before",
     before == w.link_stats_label.text() and before.endswith("loss 0.0%"),
     before)
w.on_link_stats(dict(meter, old_s=14.2))
note("and when it does not: said in amber, in place of the loss",
     w.link_stats_label.text().endswith("old data 14 s")
     and "#e6a23c" in w.link_stats_label.styleSheet(),
     w.link_stats_label.text())
two = [{"label": "UDP %d" % n, "state": "up", "active": n == 1,
        "rate": 40.0, "loss_pct": 0.0} for n in (1, 2)]
w.on_link_stats(dict(meter, links=two))
plain = w.link_stats_label.text()
w.on_link_stats(dict(meter, links=two, old_s=14.2))
both = w.link_stats_label.text()
note("with several links: in front of them, and they follow as they were",
     "old data 14 s" in both and both.index("old data") < both.index("UDP 1")
     and "UDP 1" in plain and "old data" not in plain)

print("")
print("2. the 180 degree line, where things are drawn and sent")
PAGE = map_view.LEAFLET_HTML


def function_source(name):
    """One named function of the page. None of these has a brace in a string
    or a comment, so counting them is enough."""
    m = re.search(r"\nfunction %s\s*\(" % name, PAGE)
    if not m:
        return ""
    i = PAGE.index("{", m.start())
    depth = 0
    while True:
        depth += {"{": 1, "}": -1}.get(PAGE[i], 0)
        i += 1
        if not depth:
            return PAGE[m.start():i]


engine = QJSEngine()
loaded = engine.evaluate("""
var marker = null, sent = null, fencePoints = [];
function at(lon) {
    marker = {getLatLng: function () { return {lat: -17, lng: lon}; }}; }
var bridge = {fenceRequested: function (t) { sent = t; }};
function fenceCanGoOnAgain() { return false; }
function setFenceDrawing() {}
// What a page without them did.
function lonOnMap(lon) { return lon; }
function realLon(lon) { return lon; }
function placesOnMap(places) { return places; }
""" + "\n".join(map(function_source, (
    "lonBeside", "lonOnMap", "realLon", "placesOnMap", "finishFence"))))
assert not loaded.isError(), loaded.toString()


def js(expression):
    value = engine.evaluate(expression)
    if value.isError():
        raise RuntimeError(value.toString())
    return value.toVariant()


draw = random.Random(20261231)
same = []
for _ in range(3000):
    here = draw.uniform(-179.0, 179.0)
    there = max(-180.0, min(180.0, here + draw.uniform(-0.9, 0.9)))
    js("at(%r)" % here)
    same.append(js("lonOnMap(%r)" % there) == there
                == js("realLon(%r)" % there)
                == js("placesOnMap([[1, %r]])[0][1]" % there))
note("anywhere else each longitude stays the very same number", all(same),
     "%d of %d" % (sum(same), len(same)))
js("at(179.99)")
note("a click beyond the line goes out as the place it is",
     abs(js("realLon(180.00474)") + 179.99526) < 1e-9
     and abs(js("realLon(-180.00474)") - 179.99526) < 1e-9,
     js("realLon(180.00474)"))
note("and what lies there is drawn beside the aircraft, both ways",
     abs(js("lonOnMap(-179.995)") - 180.005) < 1e-9
     and js("at(-179.99); lonOnMap(179.995)") is not None
     and abs(js("lonOnMap(179.995)") + 180.005) < 1e-9)
js("at(181.0)")
note("an aircraft that crossed it runs on, and does not jump",
     abs(js("lonOnMap(-178.9999)") - 181.0001) < 1e-9)


def fence(*corners):
    js("sent = null; fencePoints = %s; finishFence();" % (
        [list(c) for c in corners],))
    return [tuple(p) for p in js("JSON.parse(sent)")]


HERE_ONE = (40.1, 30.2), (40.1, 30.3), (40.0, 30.3), (40.0, 30.2)
note("a fence anywhere else goes out as it was drawn",
     fence(*HERE_ONE) == list(HERE_ONE))
beyond = fence((-17.0, 180.01), (-17.0, 180.03), (-17.1, 180.03))
note("one wholly beyond the line, as the places they are",
     [round(p[1], 6) for p in beyond] == [-179.99, -179.97, -179.97], beyond)
across = fence((-17.0, 179.98), (-17.0, 180.02), (-17.1, 180.02))
other = fence((-17.0, 180.02), (-17.1, 179.98), (-17.1, 180.02))
fly(0.3, *EVERYTHING)
plane.items[1] = kept = [("the fence", "it has")]
for shape in (across, other):
    plane.heard.clear()
    said.clear()
    began = link.upload_fence(shape)
    note("one across it: refused, said, and nothing is sent",
         began is False and any("Fence not sent" in t for t in said)
         and not plane.sent("MISSION_COUNT", "MISSION_CLEAR_ALL", "PARAM_SET")
         and plane.items[1] is kept, (shape, said))
plane.items[1] = []
note("exactly on the line is a place like any other",
     link.upload_fence([(-17.0, 179.9), (-17.0, 180.0), (-17.1, 180.0)]))

print("")
print("3. a leg over the line, for the terrain below it")
looked = []


class Ground:
    """As much of the provider as a leg is asked of: flat, at sea level."""

    def elevation(self, lat, lon):
        looked.append(lon)
        return 0.0


worker = terrain_provider.WaypointTerrainWorker()
worker._provider = Ground()
worker._running = True


def leg(lon1, lon2):
    looked.clear()
    lowest = worker._leg_clearance(0.0, (1, -17.0, lon1, 100.0, "ABSOLUTE"),
                                   (2, -17.0, lon2, 100.0, "ABSOLUTE"))
    return lowest, list(looked)


for ends in ((179.99, -179.99), (-179.99, 179.99)):
    lowest, places = leg(*ends)
    note("looked at the short way round, at places that are there",
         lowest == 100.0 and all(179.98 < abs(p) <= 180.0 for p in places),
         (len(places), min(map(abs, places))))
_lowest, places = leg(30.1, 30.2)
steps = len(places) - 1
note("and anywhere else at the very same places as before",
     places == [30.1 + (30.2 - 30.1) * (i / steps) for i in range(steps + 1)],
     steps)

print("")
print("4. the numbers of a parameter")
box = app_main.ParametersDialog()
box.set_params({"FENCE_RADIUS": (300.0, 9), "FENCE_ALT_MAX": (100.0, 9)})


def type_in(name, text):
    item = box.table.item(box._row_for(name), 1)
    item.setText(text)
    return item.text(), dict(box._edits), box.status_label.text()


for text in ("nan", "inf", "-inf", "NaN", "1e39", "-1e39", "1e400", "abc"):
    shown, edits, line = type_in("FENCE_RADIUS", text)
    note("%s is not taken, and the aircraft's own value stays" % text,
         shown == "300" and not edits and "left unchanged" in line, line)
shown, edits, _line = type_in("FENCE_ALT_MAX", "107.5")
note("and a number is", shown == "107.5" and edits == {"FENCE_ALT_MAX": 107.5},
     (shown, edits))
_shown, edits, _line = type_in("FENCE_RADIUS", "3.4e38")
note("the largest that can be sent as well", edits.get("FENCE_RADIUS")
     == 3.4e38, edits)

print("")
print("5. a wind that is not known")
winds.clear()
fly(0.3, *EVERYTHING)
plane.say(M.MAVLink_wind_cov_message(
    1, math.nan, math.nan, 0, 0, 0, 100, 0, 0))
plane.say(M.MAVLink_wind_cov_message(1, 3.0, 4.0, 0, 0, 0, 100, 0, 0))
end = time.time() + 5
while len(winds) < 2 and time.time() < end:
    time.sleep(0.02)
note("the link hands it on as not known, and a wind as a wind",
     len(winds) == 2 and all(map(math.isnan, winds[0]))
     and abs(winds[1][1] - 5.0) < 1e-6, winds)
w.on_wind(270.0, 6.0)
w.on_wind(math.nan, math.nan)
note("the window takes the old one away: on the HUD, which cannot draw it",
     w.horizon.wind_dir is None and w.horizon.wind_speed is None,
     (w.horizon.wind_dir, w.horizon.wind_speed))
note("and on the map", page[-1:] == ["forgetWind();"], page[-1:])
w.on_wind(270.0, 6.0)
note("and shows the next", page[-1].startswith("setWind("), page[-1])
watch = conditions.Watch()
watch.on_wind(6.0, 100.0)
watch.on_wind(math.nan, 101.0)
note("the AI Helper forgets it as well",
     watch._wind_at is None and not watch._winds)

w.link = None
link.stop()
w.close()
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
