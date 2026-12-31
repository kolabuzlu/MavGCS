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

And the Read button, new after V2.6.1:

12. What was read takes the place of what was sent, and only of that.

And the user's wish of 2026-12-28:

13. Clear of the geofence, clicked, only switches the fence off, and it stays
    on the map. Held for 3 s, the aircraft forgets its points as well.

And from the check of 2026-12-28 (see test_deep_check.py), 15 in V2.5.4 too:

14. A waypoint read from the aircraft and below home lost its minus when Apply
    was pressed, with nothing typed.
15. A second fence that failed, the answer to its clear lost: connected again,
    the first was drawn as armed, and the aircraft had no points.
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
var marker = null;
var fenceMarkers = [], fencePoints = [], fenceShape = null, fenceLive = null;
var fenceArmed = false, fenceNotSent = false, fenceInDoubt = false;
var trFan = null, TR_HALF_ANGLE = 60;
var TR_SCALE_MIN = 5, TR_SCALE_MAX = 2000, trScaleM = 120;
function trRenderTerrainRadar() {}
"""
NAMES = ("wpTypedAlt", "wpAltText", "wpFrameTag",
         "applyWaypoint", "wpIsDirty", "wpIsMoved", "noteMissionSending",
         "markMissionSent", "setWaypointKind", "refreshWaypointIcons",
         "refreshActButton", "wpCanAct",
         "markMissionUnsent", "commitWaypoints", "uncommitWaypoints",
         "setFenceAccepted", "setFenceArmed", "setFenceFailed", "clearFence",
         "takeFenceOff", "lonBeside", "placesOnMap", "realLon",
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
    js("clearFence(); takeFenceOff(); fenceShape = L.polygon(); setFenceFailed('no reply');")
    js("setFenceArmed(%s);" % on)
    note("failed, and the aircraft's fence is %s: still NOT SENT"
         % ("on" if on == "true" else "off"),
         js("fenceLive.tip") == "NOT SENT - no reply"
         and js("fenceLive.style.color") == "#d32f2f", js("fenceLive.tip"))
js("setFenceAccepted(%s); setFenceArmed(true);" % BOX)
js("setFenceFailed('no reply', false); setFenceArmed(true);")
note("one accepted before, and the aircraft may still have it: see 15",
     js("fenceLive.tip") != "SENDING - waiting for the aircraft",
     js("fenceLive.tip"))
js("setFenceFailed('no reply', true); setFenceArmed(true);")
note("but not once the aircraft had dropped it for the new one",
     js("fenceLive.tip") == "NOT SENT - no reply", js("fenceLive.tip"))
js("clearFence(); takeFenceOff(); fenceShape = L.polygon();"
   " setFenceFailed('no reply', true, true); setFenceArmed(true);")
note("only its last answer missing: NOT CONFIRMED, and red as ever",
     js("fenceLive.tip") == "NOT CONFIRMED - no reply"
     and js("fenceLive.style.color") == "#d32f2f", js("fenceLive.tip"))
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
    marker = null, homeMarker = null, animFrom = null, animTo = null,
    animStartTime = 0,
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
             "_animateMarker", "lonBeside", "lonOnMap"):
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
print("12. what was read from the aircraft")
js(r"""
var gone = [], shapes = [], asked = [], replacedLayers = [], WP_CMD_BADGES = {};
function shape(kind, at, style) {
    var s = L.polygon();
    s.kind = kind; s.at = at; s.made = style || {};
    s.bindPopup = function (p) { s.popup = p; return s; };
    shapes.push(s);
    return s;
}
var plainPolygon = L.polygon;
L.marker = function (at) {
    var s = shape('marker', at);
    s.getLatLng = function () { return {lat: at[0], lng: at[1]}; };
    return s;
};
L.polyline = function (at) { return shape('line', at); };
L.circle = function (at, style) { return shape('circle', at, style); };
L.circleMarker = function (at, style) { return shape('point', at, style); };
L.featureGroup = function (of) { var s = shape('group'); s.of = of; return s; };
function waypointIcon() {}
function wpFrameNote() { return ''; }
function wpPopupHtml() { return 'EDIT'; }
map.removeLayer = function (l) { gone.push(l); };
var canDrag = [];
function wireWaypointDrag(m) { canDrag.push(m._wpId); }
bridge.planReadPressed = function (edited) { asked.push(edited); };
var yellow = {_wpId: 1, _wpNum: 1, _wpAlt: null, _wpCmd: 'WAYPOINT'};
var old = {_wpId: 2, _wpNum: 1, _wpAlt: 80, _wpSentAlt: 80, _wpSent: true,
           _wpCmd: 'WAYPOINT', _wpSentCmd: 'WAYPOINT'};
waypointMarkers = [yellow]; sentLayers = [old];
allWaypointLayers = [yellow, old];
""")
for name in ("readPlanPressed", "showReadMission", "readWaypoint",
             "wpOtherPopupHtml", "showReadFence", "setReadFenceState"):
    engine.evaluate(function_source(name))
labels = re.search(r"\nvar READ_FENCE_LABELS = .*?;", PAGE, re.S)
engine.evaluate(labels.group() if labels else "")
js("readPlanPressed(); old._wpAlt = 90; readPlanPressed();", optional=True)
note("Read says whether the mission has changes not sent",
     js("asked") == [False, True], js("asked"))
js("showReadMission([[1000001, 2, 40.1, 30.1, 80, 'WAYPOINT', 'RELATIVE', true],"
   " [1000002, 4, 40.2, 30.2, 100, 'LOITER_TURNS', 'RELATIVE', false]]);",
   optional=True)
note("the sent mission is replaced, and the yellow point stays",
     js("gone.length == 1 && gone[0] === old && waypointMarkers.length == 1"
        " && allWaypointLayers[0] === yellow"
        " && allWaypointLayers.indexOf(old) < 0"))
note("with the aircraft's own numbers, and one line through them",
     js("sentLayers.map(function (l) { return l._wpNum || l.kind; })")
     == [2, 4, "line"])
note("a waypoint is edited as ever, and is not marked as changed",
     js("sentLayers[0].popup() == 'EDIT' && !wpIsDirty(sentLayers[0])",
        optional=True))
note("and it can be dragged, but not one of a type not made here",
     js("canDrag") == [1000001], js("canDrag"))
note("a type not made here is only shown, by its name",
     js("var html = sentLayers[1].popup(); html.indexOf('LOITER TURNS') > 0"
        " && html.indexOf('Update sends it back unchanged') > 0"
        " && html.indexOf('ACT') < 0", optional=True))
js("gone = []; showReadMission([]);", optional=True)
note("none aboard: none on the map but the yellow one",
     js("gone.length == 3 && sentLayers.length == 0"
        " && allWaypointLayers.length == 1"))
js("setFenceAccepted(%s); var before = fenceLive; gone = [];"
   " showReadFence([['in', %s, 0], ['out', [[40, 29]], 150],"
   " ['return', [[40, 29]], 0]]);" % (BOX, BOX), optional=True)
note("the fence: each of its shapes, and the one before it is gone",
     js("gone[0] === before && fenceLive.of.length == 3"
        " && fenceLive.of[1].kind == 'circle' && fenceLive.of[1].made.radius"
        " == 150 && fenceLive.of[2].kind == 'point'", optional=True))
for state, want in (("on", "Geofence ON"),
                    ("off", "GEOFENCE OFF - stored on the aircraft"),
                    ("ignored", "GEOFENCE NOT IN FORCE - FENCE_TYPE leaves it "
                     "out"),
                    ("reported", "GEOFENCE - the aircraft says a fence is ON "
                     "(FENCE_ENABLE is 0)"),
                    ("unknown", "GEOFENCE - no answer whether it is ON")):
    js("setReadFenceState('%s');" % state, optional=True)
    note("%s: %s" % (state, want), js("fenceLive.tip") == want
         and js("fenceArmed") == (state == "on"), js("fenceLive.tip"))
js("setFenceFailed('no reply', true);")
note("a new one failed after it: said on it, as ever",
     js("fenceLive.tip") == "NOT SENT - no reply")
js("showReadFence([]);", optional=True)
note("none aboard: none on the map", js("fenceLive === null"))

print("")
print("13. Clear of the geofence: clicked, and held")
engine.evaluate(r"""
var window = {on: {}, addEventListener: function (n, f) { window.on[n] = f; }};
var ticking = {}, timers = 0, told = [], cleared = 0;
function setInterval(f, ms) { ticking[++timers] = [f, ms]; return timers; }
function clearInterval(n) { delete ticking[n]; }
function pass(ms) {
    for (var t = 50; t <= ms; t += 50) {
        for (var n in ticking) { ticking[n][0](); }
    }
}
bridge.fenceCleared = function () { told.push('off'); };
bridge.fenceErased = function () { told.push('off, points too'); };
map.removeLayer = function () { cleared++; };
""")
begin = PAGE.find("var FENCE_HOLD_TICKS")
hold = PAGE[begin:PAGE.index("function clearFence(", begin)] if begin > 0 else ""
engine.evaluate(hold)
button = re.search(r'<button id="fence-clear".*?>Clear</button>', PAGE,
                   re.S).group()


def mouse(what, **event):
    """The button's own handler for this, as it is in the page."""
    handler = re.search(r'\son%s="([^"]*)"' % what, button)
    event = dict({"button": 0, "detail": 1}, **event)
    if handler:
        js("(function (event) { %s })({button: %d, detail: %d})"
           % (handler.group(1), event["button"], event["detail"]))


def pressed(ms, *ends, **event):
    """What the aircraft is told after a press of this long."""
    js("told = []; ticking = {}; fenceLive = L.polygon(); cleared = 0;"
       " fenceShape = L.polygon(); fencePoints = [1, 2, 3];")
    mouse("pointerdown", **event)
    js("pass(%d);" % ms)
    during = js("told.slice()")
    for end in ends:
        mouse(end, **event)
    js("pass(5000);")
    return during, js("told")


OFF, ERASE = ["off"], ["off, points too"]
got = pressed(100, "pointerup", "click")
note("clicked: off, when let go", got == ([], OFF), got)
note("what was being drawn is gone, the aircraft's fence is not",
     js("cleared == 1 && fenceShape === null && fencePoints.length == 0"
        " && fenceLive !== null"))
js("takeFenceOff();", optional=True)
note("until Python says that it is not aboard",
     js("cleared == 2 && fenceLive === null"))
got = pressed(2900, "pointerup", "click")
note("let go before 3 s: a click, no more", got == ([], OFF), got)
got = pressed(3000, "pointerup", "click")
note("held for 3 s: the points too, once, and no click after it",
     got == (ERASE, ERASE), got)
note("the fence is off the map as well",
     js("cleared == 2 && fenceLive === null && fenceShape === null"))
got = pressed(100, "pointerup", "click")
note("the next click is a click", got == ([], OFF), got)
got = pressed(3000, "pointerleave", "pointerup")
note("held, and let go beside the button: once", got == (ERASE, ERASE), got)
mouse("click", detail=0)
note("then one from the keyboard: a click", js("told") == ERASE + OFF,
     js("told"))
got = pressed(2000, "pointerleave", "pointerup")
note("slid off the button before that: nothing", got == ([], []), got)
got = pressed(2000, "pointercancel")
note("taken away: nothing", got == ([], []), got)
js("told = []; ticking = {};")
mouse("pointerdown")
js("pass(2000); window.on.blur && window.on.blur(); pass(5000);")
note("another window in front: nothing", js("told") == [], js("told"))
got = pressed(5000, "pointerup", button=2)
note("the right button: nothing", got == ([], []), got)
js("told = []; ticking = {}; fenceHoldDone = false;")
mouse("pointerdown")
mouse("pointerup")
mouse("pointerdown")
js("pass(2900);")
note("pressed again: counted from the start", js("told") == [], js("told"))
filled = js("document.getElementById('fence-clear').style.background")
mouse("pointerup")
plain = js("document.getElementById('fence-clear').style.background")
note("the button fills up, and is as before when it is let go",
     "96.6" in str(filled) and "background: %s;" % plain in button,
     (filled, plain))

print("")
print("14. a waypoint that was read, below home")
js("map = {removeLayer: function () {}, closePopup: function () {}};"
   " wp = {_wpId: 7, _wpCmd: 'LAND', _wpAlt: -40}; allWaypointLayers = [wp];")
js("document.getElementById('wp-cmd-input').value = 'LAND';")


def applied(own, text):
    js("altsTold = []; bridge.waypointAltChanged = function (id, v)"
       " { altsTold.push([id, v]); }; bridge.waypointCmdChanged ="
       " function () {}; wp._wpAlt = %s;"
       " document.getElementById('wp-alt-input').value = '%s';"
       " applyWaypoint(7);" % (own, text))
    return js("altsTold.length ? altsTold[0][1] : null"), js("wp._wpAlt")


for own, text, want in ((-40, "-40", -40), (-40.55, "-40.55", -40.55),
                        (-40, "-45,5", -45.5), (-40, "30", 30)):
    got = applied(own, text)
    note("%g m, and %s in the box: %g m" % (own, text, want),
         got == (want, want), got)
for own, text, want in ((80, "-20", 20), ("null", "-20", 20)):
    got = applied(own, text)
    note("one of %s m, -20 typed: %g m, as before" % (own, want),
         got == (want, want), got)

print("")
print("15. a fence that failed over one the aircraft had")
DOUBT = "NOT CONFIRMED - a geofence is ON, press Read to see it"
js("setFenceAccepted(%s); setFenceArmed(true);" % BOX)
js("setFenceFailed('no reply', false, false);")
note("failed: said so, as before", js("fenceLive.tip") == "NOT SENT - no reply",
     js("fenceLive.tip"))
js("setFenceArmed(true);")
note("a fence is on: not claimed to be this one, and still red",
     js("fenceLive.tip") == DOUBT
     and js("fenceLive.style.color") == "#d32f2f", js("fenceLive.tip"))
js("setFenceFailed('no reply', false, false); setFenceArmed(false);")
note("a fence is off: it goes on saying that it failed",
     js("fenceLive.tip") == "NOT SENT - no reply", js("fenceLive.tip"))
js("setFenceAccepted(%s); setFenceArmed(true);" % BOX)
note("one accepted after that: armed",
     js("fenceLive.tip") == "Geofence armed - RTL on breach",
     js("fenceLive.tip"))
js("setFenceFailed('no reply', false); takeFenceOff();"
   " setFenceAccepted(%s); setFenceArmed(true);" % BOX)
note("nor is there a doubt left after Clear",
     js("fenceLive.tip") == "Geofence armed - RTL on breach",
     js("fenceLive.tip"))

print("")
print("16. Done: a fence drawn, or the one stored on the aircraft")
js("var doneIs = document.getElementById('fence-done'); sentFences = [];"
   " bridge.fenceRequested = function (p) { sentFences.push(p); };"
   " bridge.fenceOnAgain = function () { sentFences.push('on again'); };"
   " setFenceDrawing = function (on) { fenceDrawing = on;"
   "   refreshFenceButtons(); };")
for name in ("refreshFenceButtons", "fenceCanGoOnAgain", "finishFence",
             "takeFenceOff", "setFenceAccepted", "setFenceFailed",
             "showReadFence", "setReadFenceState"):
    engine.evaluate(function_source(name) or "")


def done_after(steps):
    """Whether Done can be pressed, and what it sends if it is."""
    js("fenceLive = null; fenceShape = null; fencePoints = [];"
       " fenceNotSent = fenceInDoubt = fenceStoredOff = false;"
       " sentFences = []; " + steps + " refreshFenceButtons();", optional=True)
    can = not js("doneIs.disabled")
    js("finishFence();")
    return can, js("sentFences")


ABOARD = "showReadFence([['in', %s, 0]]); setReadFenceState('%%s');" % BOX
AGAIN, NOTHING = (True, ["on again"]), (False, [])
for what, steps, want in (
        ("nothing on the map", "", NOTHING),
        ("stored and off", ABOARD % "off", AGAIN),
        ("off, and the box ticked with no corner yet",
         ABOARD % "off" + " setFenceDrawing(true);", AGAIN),
        ("on", ABOARD % "on", NOTHING),
        ("asked for and not confirmed", ABOARD % "waiting", NOTHING),
        ("not known", ABOARD % "unknown", NOTHING),
        ("not in force by FENCE_TYPE", ABOARD % "ignored", NOTHING),
        ("one on beside FENCE_ENABLE", ABOARD % "reported", NOTHING),
        ("off, then on", ABOARD % "off" + " setReadFenceState('on');",
         NOTHING),
        ("off, then its points deleted", ABOARD % "off" + " takeFenceOff();",
         NOTHING),
        ("none aboard", "showReadFence([]); setReadFenceState('off');",
         NOTHING),
        ("off, and two corners of a new one",
         ABOARD % "off" + " fencePoints = [[1, 1], [2, 2]];", NOTHING),
        ("off, and a new one that failed",
         ABOARD % "off" + " setFenceFailed('no reply', true);", NOTHING),
        ("off, and a new one accepted",
         ABOARD % "off" + " setFenceAccepted(%s);" % BOX, NOTHING)):
    got = done_after(steps)
    note("%s: %s" % (what, "on again" if want[0] else "grey"), got == want,
         got)
got = done_after(ABOARD % "off" + " fencePoints = [[1, 1], [2, 2], [3, 1]];")
note("off, and a new one drawn: the new one is sent",
     got == (True, ["[[1,1],[2,2],[3,1]]"]), got)
js("fencePoints = [];")

print("")
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
