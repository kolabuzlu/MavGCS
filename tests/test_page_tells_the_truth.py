"""What the map page says about waypoints, the fence and the terrain radar.

From the review of V2.5.4 (2026-12-26). The page's own JavaScript, taken
from the page and run as it is, with stand-ins only for the map and the
document. Each numbered part failed on V2.5.4:

1. An altitude typed with a decimal comma went ten times too high: "120,5"
   was sent as 1205.
2. An altitude edited while Update was on its way was marked as sent, and
   the aircraft flew the old one.
3. A landing made a loiter in the Start Mission dialog stayed a landing at
   0 m on the map.
4. A fence that never reached the aircraft was drawn as armed on the next
   connection.
5. The terrain radar drew its rings over ground it knew nothing about,
   which looks the same as all clear, and hid the text saying so.

And these on V2.5.5:

6. A sent waypoint whose type was changed was not marked as unsent.
7. A Start Mission that never got through left its points drawn as sent.
8. "Queue waypoints" ticked while a fence was being drawn: the clicks went
   on placing fence corners.
9. Clicking the Hybrid basemap when it was chosen already took the satellite
   picture away.
10. A waypoint typed as 82.5 m was labelled 83m on the map, though it was
    sent, and flown, as 82.5.

And this one between V2.5.5 and the version after it:

11. The compass did not turn until the aircraft had a position, and stood
    still at the heading of the one connected before.
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

import map_view

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""))
    if not ok:
        fails.append(name)


app = QApplication.instance() or QApplication(sys.argv)
PAGE = map_view.LEAFLET_HTML


def function_source(name):
    """One named function, exactly as the page has it."""
    m = re.search(r"\nfunction %s\s*\(" % re.escape(name), PAGE)
    if m is None:
        return ""               # an older page: the checks fail instead
    i, depth, quote = PAGE.index("{", m.start()), 0, None
    while True:
        c = PAGE[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif PAGE.startswith("//", i):
            i = PAGE.index("\n", i)
            continue
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return PAGE[m.start():i + 1]
        i += 1


STAND_INS = r"""
var altsTold = [];
var bridge = {
    waypointAltChanged: function (id, v) { altsTold.push([id, v]); },
    waypointCmdChanged: function () {}, fenceCleared: function () {},
};
function element() {
    return {style: {}, textContent: '', value: '', innerHTML: '',
            setAttribute: function () {}, appendChild: function () {}};
}
var elements = {};
var document = {
    getElementById: function (id) {
        if (!elements[id]) { elements[id] = element(); }
        return elements[id];
    },
    createElementNS: element,
};
var map = {removeLayer: function () {}, closePopup: function () {}};
var L = {polygon: function () {
    var shape = {
        style: {}, tip: null,
        setStyle: function (s) { for (var k in s) { shape.style[k] = s[k]; } },
        bindTooltip: function (t) { shape.tip = t; return shape; },
        unbindTooltip: function () { shape.tip = null; return shape; },
        addTo: function () { return shape; },
    };
    return shape;
}};
function refreshWpIcon() {}
function setFenceDrawing() {}
function refreshFenceButtons() {}
function trPx() { return [0, 0]; }
var allWaypointLayers = [], sentLayers = [], waypointMarkers = [];
var fenceMarkers = [], fencePoints = [], fenceShape = null, fenceLive = null;
var fenceArmed = false, fenceNotSent = false;
var trFan = null, TR_HALF_ANGLE = 60;
var TR_SCALE_MIN = 5, TR_SCALE_MAX = 2000, trScaleM = 120;
function trRenderTerrainRadar() {}
"""
NAMES = ("wpTypedAlt", "wpAltText", "wpFrameTag",
         "applyWaypoint", "wpIsDirty", "noteMissionSending",
         "markMissionSent", "setWaypointKind", "refreshWaypointIcons",
         "refreshActButton", "wpCanAct",
         "markMissionUnsent", "commitWaypoints", "uncommitWaypoints",
         "setFenceAccepted", "setFenceArmed", "setFenceFailed", "clearFence",
         "trBuildTerrainGeometry", "trApplyScale")
TAGS = re.search(r"\nvar WP_FRAME_TAGS = .*?;", PAGE, re.S).group()
engine = QJSEngine()
result = engine.evaluate(STAND_INS + TAGS
                         + "\n".join(map(function_source, NAMES)))
if result.isError():
    raise SystemExit("the page's JavaScript did not load: " + result.toString())


def js(expression, optional=False):
    value = engine.evaluate(expression)
    if value.isError():
        if optional:
            return None
        raise RuntimeError(value.toString())
    return value.toVariant()


print("")
print("1. the altitude typed into a waypoint")
js("var wp = {_wpId: 7, _wpCmd: 'WAYPOINT', _wpAlt: null};"
   " allWaypointLayers = [wp];")
js("document.getElementById('wp-cmd-input').value = 'WAYPOINT';")


def typed(text):
    js("altsTold = []; wp._wpAlt = null;"
       " document.getElementById('wp-alt-input').value = '%s';"
       " applyWaypoint(7);" % text)
    told = js("altsTold.length ? altsTold[0][1] : null")
    return told, js("wp._wpAlt")


for text, metres in (("120,5", 120.5), ("82,25", 82.25), ("120,0", 120)):
    got = typed(text)
    note("%s is %g m" % (text, metres), got == (metres, metres), got[0])
# These worked, and must go on giving exactly what they gave.
for text, metres in (("120", 120), ("120.5", 120.5), ("1,200", 1200),
                     ("1,200.5", 1200.5), ("150m", 150), (" 90 ", 90),
                     ("0", 0), (",150", 150), ("120,500", 120500)):
    got = typed(text)
    note("%s is still %g m" % (text.strip(), metres), got == (metres, metres),
         got[0])
note("and nothing usable still changes nothing", typed("abc") == (None, None))

print("")
print("2. an altitude edited while Update is on its way")
js("var a = {_wpId: 1, _wpSent: true, _wpAlt: 100, _wpSentAlt: 100},"
   "    b = {_wpId: 2, _wpSent: true, _wpAlt: 100, _wpSentAlt: 100};"
   " sentLayers = [a, b]; allWaypointLayers = [a, b];")
js("a._wpAlt = 180; b._wpAlt = 150;")
note("edited, both say so", js("wpIsDirty(a) && wpIsDirty(b)"))
js("noteMissionSending([[1, 180], [2, 150]]);", optional=True)
js("b._wpAlt = 220;")               # and once more, before the answer
js("markMissionSent();")
note("accepted: the one that was sent is live", js("!wpIsDirty(a)"))
note("the one edited since is not", js("wpIsDirty(b)"))
js("noteMissionSending([[1, 180], [2, 220]]); markMissionSent();",
   optional=True)
note("until it has been sent too", js("!wpIsDirty(b)"))

print("")
print("3. a landing made a loiter by the Start Mission dialog")
js("var c = {_wpId: 3, _wpCmd: 'LAND', _wpAlt: 0};"
   " allWaypointLayers = [a, c];")
js("setWaypointKind(3, 'LOITER', 120);", optional=True)
note("the marker is a loiter at the mission's altitude",
     js("c._wpCmd === 'LOITER' && c._wpAlt === 120"),
     js("c._wpCmd + ' ' + c._wpAlt"))
note("and no other point is touched", js("a._wpAlt === 180 && !a._wpCmd"))

print("")
print("6. the type of a sent waypoint")
js("var t = {_wpId: 11, _wpSent: true, _wpAlt: 100, _wpCmd: 'WAYPOINT'};"
   " sentLayers = [t]; allWaypointLayers = [t];")
js("noteMissionSending([[11, 100, 'WAYPOINT']]); markMissionSent();")
note("sent: nothing to say", js("!wpIsDirty(t)"))
js("t._wpCmd = 'LOITER';")
note("made a loiter: not sent yet", js("wpIsDirty(t)"))
js("noteMissionSending([[11, 100, 'LOITER']]); t._wpCmd = 'LAND';"
   " markMissionSent();")
note("changed again while that was on its way: still not", js("wpIsDirty(t)"))
js("t._wpCmd = 'LOITER';")
note("and back to what the aircraft has: nothing to say", js("!wpIsDirty(t)"))

print("")
print("7. a Start Mission that never got through")
DRAW = (" waypointMarkers = [m1, m2]; waypointLine = {pts: [1, 2], style: {},"
        "   setStyle: function (s) { this.style = s; }};"
        " allWaypointLayers = [m1, m2, waypointLine]; sentLayers = [];")
js("var wpDefaultAlt = null, WP_DRAFT = 'yellow', waypointLine = null;"
   " L.polyline = function () { return {pts: [], style: {},"
   "   addTo: function () { return this; },"
   "   setStyle: function (s) { this.style = s; },"
   "   addLatLng: function (p) { this.pts.push(p); }}; };"
   " var m1 = {_wpId: 1, _wpAlt: null, _wpCmd: 'WAYPOINT', _wpNum: 1},"
   "     m2 = {_wpId: 2, _wpAlt: 90, _wpCmd: 'WAYPOINT', _wpNum: 2};"
   + DRAW + " var first = waypointLine;")
js("commitWaypoints(); m2._wpCmd = 'LOITER'; m1._wpAlt = 100;")
note("started: drawn as sent, as before",
     js("m1._wpSent && m2._wpSent && waypointMarkers.length === 0"))
js("uncommitWaypoints([[1, null, 'WAYPOINT'], [2, 90, 'WAYPOINT']]);",
   optional=True)
note("failed: a drawing again, as it was before Start",
     js("!m1._wpSent && !m2._wpSent && m1._wpAlt === null && m2._wpAlt === 90"
        " && m2._wpCmd === 'WAYPOINT' && waypointMarkers.length === 2"
        " && sentLayers.length === 0"))
note("on its own line, and with no other left over",
     js("waypointLine === first && waypointLine.style.color === 'yellow'"
        " && allWaypointLayers.length === 3"))
js("commitWaypoints(); markMissionUnsent();", optional=True)
note("the next one already begun: those that never went say so",
     js("wpIsDirty(m1) && wpIsDirty(m2)"))
js("noteMissionSending([[1, 100, 'WAYPOINT'], [2, 90, 'WAYPOINT']]);"
   " m1._wpAlt = 100; markMissionSent();")
note("until an Update has taken them", js("!wpIsDirty(m1) && !wpIsDirty(m2)"))
js("allWaypointLayers = [a, c];")

print("")
print("8. what a click on the map means")
body = function_source("setWaypointMode")
engine.evaluate("(function () { return this; })().fenceDrawing = true;")
js("var fenceDrawing = true, terrainDrawing = true, waypointMode = false,"
   " turnedOff = [];"
   " setFenceDrawing = function (on) { turnedOff.push(['fence', on]);"
   "   fenceDrawing = on; };"
   " function setTerrainUploadState(s) { turnedOff.push(['terrain', s]);"
   "   terrainDrawing = false; }"
   " map.getContainer = function () { return element(); };")
engine.evaluate(body)
js("setWaypointMode(true);", optional=True)
note("waypoints asked for: fence and terrain drawing are off",
     js("!fenceDrawing && !terrainDrawing"), js("JSON.stringify(turnedOff)"))
js("turnedOff = []; fenceDrawing = true; setWaypointMode(false);", optional=True)
note("waypoints turned off: a fence being drawn is left alone",
     js("fenceDrawing && turnedOff.length === 0"))

print("")
print("10. the height on a waypoint's label")
js("var wpDefaultAlt = null, h = {_wpId: 21, _wpFrame: 'RELATIVE'};")
for metres, label in ((82.5, "82.5m"), (82.25, "82.25m"), (120.05, "120.05m"),
                      (0.1, "0.1m"), (1050.75, "1050.75m"),
                      # As they have always been.
                      (120, "120m"), (0, "0m"), (-20, "-20m"), (1200, "1200m"),
                      (90.0, "90m")):
    js("h._wpAlt = %r;" % metres)
    note("%g m" % metres, js("wpAltText(h)") == label, js("wpAltText(h)"))
js("h._wpAlt = 82.5; h._wpFrame = 'ABSOLUTE';")
note("above sea level: said as before", js("wpAltText(h)") == "82.5m amsl",
     js("wpAltText(h)"))
js("h._wpAlt = null; h._wpFrame = 'RELATIVE';")
note("none decided yet: no label, as before", js("wpAltText(h)") == "")
js("wpDefaultAlt = 100;")
note("the mission's own: as before", js("wpAltText(h)") == "100m",
     js("wpAltText(h)"))
js("wpDefaultAlt = null;")

print("")
print("9. the Hybrid basemap")
groups = re.findall(r"L\.layerGroup\(\[([^\]]*)\]\)", PAGE)
listed = re.search(r"L\.control\.layers\(\s*\{(.*?)\}", PAGE, re.S)
alone = re.findall(r":\s*(\w+)", listed.group(1)) if listed else []
note("shares no layer with an entry of its own",
     bool(groups) and bool(alone) and not [
         name for g in groups for name in re.split(r"[,\s]+", g)
         if name and name in alone], groups)

print("")
print("4. the fence")
BOX = "[[40, 29], [40.1, 29], [40.1, 29.1]]"
js("setFenceAccepted(%s); setFenceArmed(true);" % BOX)
note("accepted and on: armed, as before",
     js("fenceLive.tip") == "Geofence armed - RTL on breach", js("fenceLive.tip"))
js("setFenceArmed(false);")
note("off: waiting, as before", js("fenceLive.tip").startswith("SENDING"))
for on in ("true", "false"):
    js("clearFence(); fenceShape = L.polygon(); setFenceFailed('no reply');")
    js("setFenceArmed(%s);" % on)
    note("failed, and the aircraft's fence is %s: still NOT SENT"
         % ("on" if on == "true" else "off"),
         js("fenceLive.tip") == "NOT SENT - no reply"
         and js("fenceLive.style.color") == "#d32f2f", js("fenceLive.tip"))
js("setFenceAccepted(%s); setFenceArmed(true);" % BOX)
js("setFenceFailed('no reply', false); setFenceArmed(true);")
note("one accepted before, and the aircraft may still have it: as before",
     js("fenceLive.tip") == "Geofence armed - RTL on breach", js("fenceLive.tip"))
js("setFenceFailed('no reply', true); setFenceArmed(true);")
note("but not once the aircraft had dropped it for the new one",
     js("fenceLive.tip") == "NOT SENT - no reply", js("fenceLive.tip"))
js("setFenceAccepted(%s); setFenceArmed(true);" % BOX)
note("sent again and accepted: armed",
     js("fenceLive.tip") == "Geofence armed - RTL on breach", js("fenceLive.tip"))

print("")
print("5. the terrain radar")


def radar(elevations):
    js("trFan = {elev: %s, rangeM: 900, angCells: 2, radCells: 2};" % elevations)
    # Only what is shown is looked at here, not what is drawn after it.
    js("trBuildTerrainGeometry();", optional=True)
    return (js("document.getElementById('tr-svg').style.display"),
            js("document.getElementById('tr-placeholder').style.display"))


note("nothing known: the text, not empty rings",
     radar("[null, null, null, null]") == ("none", "flex"),
     radar("[null, null, null, null]"))
note("some of it known: the radar, as before",
     radar("[null, 12, null, null]") == ("block", "none"))
note("open sea at 0 m is known ground",
     radar("[0, 0, 0, 0]") == ("block", "none"))

# The scale it is coloured by: a comma was dropped here too.
for typed, want in (("82,5", 82.5), ("82.5", 82.5), ("120m", 120),
                    (" 150 m", 150), ("1,200", 1200), ("9999", 2000)):
    js("trScaleM = 120; document.getElementById('tr-scale-input').value = %r;"
       " trApplyScale()" % typed)
    note("scale typed as %s: %g m" % (typed.strip(), want),
         js("trScaleM") == want, js("trScaleM"))

print("")
print("11. the compass of an aircraft with no position yet")
page = QJSEngine()
page.installExtensions(QJSEngine.Extension.ConsoleExtension)


def on_page(code):
    r = page.evaluate(code)
    assert not r.isError(), "%s in %s" % (r.toString(), code[:200])
    return r.toVariant()


on_page('''
var clock = 1000, shown = null, places = [], followDrone = false,
    haveCentered = false, trackCourse = -1, currentCourse = 0,
    animCourseFrom = 0, animCourseTo = 0, lastMarkerDeg = null, rotWrites = 0,
    lastOverlayMs = -1e9, OVERLAY_INTERVAL_MS = 33, animDuration = 450,
    marker = null, animFrom = null, animTo = null, animStartTime = 0,
    overlaysSettled = false, animHeadingFrom = 0, animHeadingTo = 0,
    currentHeading = 0, noseOnly = false, weatherEnabled = false,
    droneIcon = null, map = {};
var performance = {now: function () { return clock; }};
var L = {marker: function (at) {
    return {at: at, addTo: function () { return this; },
            getLatLng: function () { return {lat: this.at[0], lng: this.at[1]}; },
            setLatLng: function (p) { this.at = p; places.push(p); },
            getElement: function () { return null; }}; }};
function requestAnimationFrame() {}
function addTrailPoint() {}
function _drawVectors() {}
function _updateCompass(heading) { shown = Math.round(heading) % 360; }
function pass(ms) {
    for (var end = clock + ms; clock < end; clock += 16) {
        _animateMarker(clock);
    }
    return shown;
}
''')
for name in ("overlaysNeedRedraw", "updatePosition", "updateHeading",
             "_animateMarker"):
    on_page(function_source(name))
if not function_source("updateHeading"):
    on_page("function updateHeading() {}")
on_page("updateHeading(57)")
note("it shows the heading", on_page("pass(500)") == 57, on_page("shown"))
on_page("updateHeading(350)")
part = on_page("pass(200)")
note("and turns to the next, the short way round",
     on_page("pass(500)") == 350 and (part < 57 or part > 350), part)
note("with nothing drawn on the map", on_page("marker === null"))
on_page("shown = null")
note("a heading that stays costs nothing", on_page("pass(300)") is None)
on_page("updatePosition(40.66, 30.105, 200)")
note("the first position takes over",
     on_page("pass(500)") == 200 and on_page("marker.at[0]") == 40.66)
on_page("updateHeading(15)")
note("the next aircraft's is shown, not the last one's",
     on_page("pass(500)") == 15, on_page("shown"))
note("and no place is made up for it", on_page("marker.at[0]") == 40.66)
told = []


class Anything:
    def __getattr__(self, name):
        return lambda *a: told.append((name,) + a)


class Window:
    horizon = vehicle_terrain_worker = _flight_stats = guided_panel = \
        telemetry = map_view = Anything()
    view_stack = type("Stack", (), {"currentIndex": lambda self: 0})()
    _last_pos_time = _last_amsl_alt = _last_groundspeed = _last_climb = None
    _push_agl_altitude = _note_interval = _record_hud_state = \
        _record_agl_history = lambda self, *_a: None


import main as app_main
app_main.MainWindow.on_position(Window(), 0.0, 0.0, 12.0, 57.0)
note("0, 0 gives the map the heading and no position",
     ("update_heading", 57.0) in told
     and not any(t[0] == "update_position" for t in told))
del told[:]
app_main.MainWindow.on_position(Window(), 40.66, 30.105, 12.0, 57.0)
note("a real place goes there as before",
     ("update_position", 40.66, 30.105, 57.0) in told
     and not any(t[0] == "update_heading" for t in told))

print("")
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
