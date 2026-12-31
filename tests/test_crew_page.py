"""What the map page shows when something is not known, or did not happen.

From flying V2.6.0 as a ground crew does (2026-12-27). The page's own
JavaScript, taken from the page and run as it is, with stand-ins only for the
map and the document. Each numbered part failed on V2.6.0:

1. A terrain mission for an aircraft without terrain data had a calm green
   height above ground on every point.
2. The gap ahead was a calm white where the stored terrain ends, and the
   radar painted unknown ground like ground far below.
3. The height above ground was from where the ground was last read, not from
   where the aircraft is.
4. A Start Mission without an answer took the route being flown off the map.
5. The fly-to pin stayed when the aircraft had another target.
6. After Clear under Map the page went on using its own copies of the tiles,
   so they were never saved again.
"""

import json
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
                           ("  (%s)" % ascii(detail)) if detail != "" else ""))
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


def variable(name):
    """One of the page's own variables, as it declares it."""
    m = re.search(r"\nvar %s = .*?;" % re.escape(name), PAGE, re.S)
    return m.group() if m else ""


STAND_INS = r"""
function element() {
    var e = {style: {}, textContent: '', innerHTML: '', at: {},
             setAttribute: function (k, v) { e.at[k] = String(v); },
             appendChild: function () {}};
    return e;
}
var elements = {};
var document = {
    getElementById: function (id) {
        if (!elements[id]) { elements[id] = element(); }
        return elements[id];
    },
    createElementNS: element,
};
var onMap = [], marker = null;
var map = {
    removeLayer: function (l) {
        var at = onMap.indexOf(l);
        if (at >= 0) { onMap.splice(at, 1); }
    },
    addLayer: function (l) { if (onMap.indexOf(l) < 0) { onMap.push(l); } },
    getBounds: function () { return {contains: function () { return true; }}; },
};
function layer(more) {
    var l = {pts: [], style: {},
             addTo: function (m) { m.addLayer(l); return l; },
             setStyle: function (s) { l.style = s; return l; },
             setIcon: function (i) { l.icon = i; },
             bindTooltip: function () { return l; },
             addLatLng: function (p) { l.pts.push(p); }};
    for (var k in more) { l[k] = more[k]; }
    return l;
}
var L = {divIcon: function (o) { return o; },
         polyline: function () { return layer({}); },
         marker: function (at) { return layer({latlng: at}); }};
function setLegClearances() {}
function setFenceViolations() {}
function refreshActButton() {}
function trPx() { return [0, 0]; }
function trShowScale() {}
function tiles(url) {
    var t = {_url: url, redrawn: 0,
             setUrl: function (u, quiet) {
                 t._url = u; if (!quiet) { t.redrawn++; } return t; }};
    return t;
}
var googleHybrid = tiles('P/t/google/{z}/{x}/{y}'),
    osmStreets = tiles('P/t/osm/{z}/{x}/{y}'),
    esriWorldImagery = tiles('P/t/esri/{z}/{x}/{y}'),
    esriHybridImagery = tiles('P/t/esri/{z}/{x}/{y}'),
    esriHybridLabels = tiles('P/t/esriref/{z}/{x}/{y}'),
    openTopo = tiles('P/t/opentopo/{z}/{x}/{y}');
var wpDefaultAlt = null, waypointMarkers = [], sentLayers = [];
var wpHeld = false;
var targetMarker = null;
var trFan = null, TR_HALF_ANGLE = 1, TR_SIZE = 200, TR_APEX_Y = 190, TR_R = 180;
var trScaleM = 120, trPredictive = false, trAltMsl = 1000, trSpeed = 0;
var trVarioBuf = [], TR_RAMP = [[255, 0, 0], [0, 255, 0]];
var AP_L = 34, AP_R = 292, AP_T = 30, AP_B = 116;
"""
VARIABLES = ("WP_FRAME_TAGS", "WP_CMD_BADGES", "WP_DRAFT", "WP_NO_TERRAIN",
             "WP_TOO_HIGH", "LAND_TOO_HIGH_M",
             "vehicleLacksTerrain", "replacedLayers", "TR_UNKNOWN",
             "tileGeneration", "tilesSavedAgain", "savesTiles", "apElevs",
             "apBehind", "apAhead", "apAmsl", "apSlope", "apHistory",
             "apMoved")
FUNCTIONS = ("wpAltText", "wpAglText", "wpLandsTooHigh", "wpFrameTag", "wpIsDirty",
             "wpIsMoved", "lonBeside", "lonOnMap",
             "waypointIcon", "refreshWpIcon", "refreshWaypointIcons",
             "setVehicleLacksTerrain", "noteMissionSending",
             "markMissionSent", "commitWaypoints", "uncommitWaypoints",
             "clearWaypoints", "saveTileAgain", "setTileCacheStats",
             "showTarget", "clearTarget",
             "markTargetFlown", "clearFlownTarget", "forgetSavedTiles",
             "apNiceStep", "apHighPath", "setAglProfile", "setAglAltitude",
             "clearAglProfile", "drawAglProfile", "trRamp", "trSlope",
             "trColorFor", "setTerrainFan", "trBuildTerrainGeometry",
             "trRenderTerrainRadar")
engine = QJSEngine()
result = engine.evaluate(
    STAND_INS + "".join(map(variable, VARIABLES))
    + "\nvar waypointLine = L.polyline().addTo(map);"
      " var allWaypointLayers = [waypointLine];\n"
    + "\n".join(map(function_source, FUNCTIONS)))
if result.isError():
    raise SystemExit("the page's JavaScript did not load: " + result.toString())


def js(expression):
    value = engine.evaluate(expression)
    return None if value.isError() else value.toVariant()


print("")
print("1. a terrain mission, and an aircraft without terrain data")
js("var t = layer({_wpId: 1, _wpNum: 1, _wpAlt: 120, _wpSent: true,"
   " _clearance: 120, _wpFrame: 'TERRAIN'}),"
   " r = layer({_wpId: 2, _wpNum: 2, _wpAlt: 120, _wpSent: true,"
   " _clearance: 80, _wpFrame: 'RELATIVE'});"
   " allWaypointLayers.push(t, r); refreshWaypointIcons();")
note("as long as it has some: as before",
     "120m agl" in js("t.icon.html") and "color:#ffc107" not in
     js("t.icon.html"))
js("setVehicleLacksTerrain(true);")
note("it has none: no height above ground is promised",
     "agl<" not in js("t.icon.html") and "no terrain data" in
     js("t.icon.html"))
note("and it is not the calm green",
     'class="wp-agl-label" style="color:#ffc107"' in js("t.icon.html"))
note("a point measured from home is not touched by it",
     "80m agl" in js("r.icon.html"))
js("setVehicleLacksTerrain(false);")
note("it has some again: as before", "120m agl" in js("t.icon.html"))

js("var l = layer({_wpId: 3, _wpNum: 3, _wpAlt: 0, _wpSent: true,"
   " _clearance: 396.2, _wpCmd: 'LAND', _wpFrame: 'RELATIVE'});"
   " allWaypointLayers.push(l); refreshWaypointIcons();")


def land(clearance, more=""):
    js("l._clearance = %s; %s refreshWaypointIcons();" % (clearance, more))
    return js("l.icon.html")


AMBER = 'class="wp-agl-label" style="color:#ffc107"'
note("a landing 396 m up in the air is not the calm green",
     AMBER in land(396.2) and "396m agl - too high to land" in land(396.2))
note("nor is it while the aircraft flies to it",
     AMBER in land(396.2, "l._wpActive = true;"))
note("one on the field is as before", all(
    AMBER not in land(c, "l._wpActive = false;") and "%dm agl<" % c in land(c)
    for c in (0.4, 12, 50)))
note("one in the ground stays red", "color:#ff8a80" in land(
    -20, "l._belowTerrain = true;") and "too high" not in land(-20))
note("and one nobody can judge says nothing",
     "wp-agl-label" not in land("null", "l._belowTerrain = false;"))
note("an ordinary waypoint at that height is as before",
     AMBER not in land(396.2, "l._wpCmd = 'WAYPOINT';")
     and "396m agl<" in js("l.icon.html"))
js("allWaypointLayers.pop();")

print("")
print("2. ground nobody knows")


def ahead(elevs, behind=500.0, front=1500.0, slope=0.0):
    js("setAglProfile(%s, %s, %s); setAglAltitude(1000, %s, []);"
       % (json.dumps(elevs), behind, front, slope))
    return (js("document.getElementById('ap-ahead').textContent"),
            js("document.getElementById('ap-ahead').at['class']"))


note("all of it known: as before",
     ahead([900.0] * 21) == ("\u25b8 100 m", "ap-ahead"), ahead([900.0] * 21))
got = ahead([900.0] * 14 + [None] * 7)
note("part of it unknown: said, and not in white",
     "100 m" in got[0] and "?" in got[0] and got[1] == "ap-ahead warn", got)
got = ahead([900.0] * 8 + [1010.0] + [900.0] * 5 + [None] * 7)
note("a hill that is known stays red",
     "-10 m" in got[0] and got[1] == "ap-ahead bad", got)
got = ahead([None] * 5 + [900.0] * 16)
note("unknown only behind: nothing to say", got == ("\u25b8 100 m", "ap-ahead"),
     got)
js("setTerrainFan([700, null, 990, null], 900, 2, 2);")
note("the radar: far below is not painted, as before",
     js("trFan.cellEls[0].el.style.display") == "none")
note("near is painted, as before",
     str(js("trFan.cellEls[2].el.at.fill")).startswith("rgb("),
     js("trFan.cellEls[2].el.at.fill"))
note("unknown is painted as unknown",
     js("trFan.cellEls[1].el.style.display") == ""
     and js("trFan.cellEls[1].el.at.fill") == js("TR_UNKNOWN")
     and js("TR_UNKNOWN") is not None, js("trFan.cellEls[1].el.at.fill"))

print("")
print("3. the height above ground, between two readings of the ground")
# Rising half a metre a metre: 21 samples, 100 m apart, the fifth is here.
slope = [800.0 + 50.0 * (i - 5) for i in range(21)]


def agl(moved):
    js("setAglProfile(%s, 500, 1500); setAglAltitude(1000, 0, [], %s);"
       % (json.dumps(slope), moved))
    return js("document.getElementById('ap-agl').textContent")


note("where it was read: 200 m", agl(0) == "200 m", agl(0))
note("100 m on: 150 m", agl(100) == "150 m", agl(100))
note("and between two samples", agl(130) == "135 m", agl(130))
js("setAglAltitude(1000, 0, []);")
note("not told how far: as before",
     js("document.getElementById('ap-agl').textContent") == "200 m")
js("setAglProfile(%s, 500, 1500); setAglAltitude(1000, 0, [], 600);"
   % json.dumps([800.0] * 8 + [None] * 13))
note("over ground nobody knows: no number at all",
     js("document.getElementById('ap-agl').textContent") == "--",
     js("document.getElementById('ap-agl').textContent"))

print("")
print("4. a Start Mission that got no answer")
FRESH = ("clearWaypoints(); onMap = [waypointLine];"
         " function draw(ids) { for (var i = 0; i < ids.length; i++) {"
         "   var m = layer({_wpId: ids[i], _wpNum: i + 1, _wpAlt: 90,"
         "     _wpCmd: 'WAYPOINT', getLatLng: function () { return [0, 0]; }});"
         "   m.addTo(map); waypointMarkers.push(m); allWaypointLayers.push(m);"
         " } } function ids(of) { return of.filter(function (m) {"
         "   return m._wpId; }).map(function (m) { return m._wpId; }).join(); }"
         " draw([1, 2, 3]); commitWaypoints(); markMissionSent();"
         " var flownLine = sentLayers[3];"
         " draw([4, 5]); commitWaypoints();")
AGAIN = "[[4, null, 'WAYPOINT', 'RELATIVE'], [5, 90, 'WAYPOINT', 'RELATIVE']]"
js(FRESH)
note("sent: the old route makes room, as before", js("ids(onMap)") == "4,5",
     js("ids(onMap)"))
js("uncommitWaypoints(%s, true);" % AGAIN)
note("the old one still aboard: on the map again, and the sent one",
     js("ids(sentLayers)") == "1,2,3" and js("ids(onMap).split(',').length")
     == 5 and js("onMap.indexOf(flownLine) >= 0"),
     (js("ids(sentLayers)"), js("ids(onMap)")))
note("the new one is drawn only, once, with all of them known to the page",
     js("ids(waypointMarkers)") == "4,5"
     and js("ids(allWaypointLayers).split(',').sort().join()") == "1,2,3,4,5",
     js("ids(allWaypointLayers)"))
js(FRESH + "uncommitWaypoints(%s);" % AGAIN)
note("not known to be aboard: it stays away, as before",
     js("ids(onMap)") == "4,5" and js("sentLayers.length") == 0)
js(FRESH + "markMissionSent(); uncommitWaypoints(%s, true);" % AGAIN)
note("taken after all: the old one never comes back",
     js("ids(onMap)") == "4,5", js("ids(onMap)"))
js(FRESH + "clearWaypoints(); uncommitWaypoints(%s, true);" % AGAIN)
note("cleared meanwhile: nor then", js("ids(onMap)") == "", js("ids(onMap)"))

print("")
print("5. the fly-to pin")
js("showTarget(40, 29); clearFlownTarget();")
note("one that was only put there stays", js("targetMarker !== null"))
js("markTargetFlown(); clearFlownTarget();")
note("one that was flown to goes", js("targetMarker === null") is True)
js("clearFlownTarget(); markTargetFlown();")
note("and without a pin nothing happens", js("targetMarker === null") is True)

print("")
print("6. Clear under Map")
js("var asked = []; function Image() { asked.push(this); }"
   " function shows(url) { saveTileAgain({tile: {src: url}}); }"
   " function urls() { return asked.map(function (i) { return i.src; })"
   ".join(' '); }"
   " setTileCacheStats(5, 5000, 500e6); shows('P/t/osm/1/2/3');")
note("never cleared: nothing more is asked for", js("urls()") == "",
     js("urls()"))
js("var before = openTopo._url; forgetSavedTiles();"
   " shows('P/t/osm/1/2/3'); shows('P/t/osm/1/2/3');"
   " shows('data:image/png;base64,AAAA');")
note("a tile shown after it is asked for once more, once, to be saved",
     js("urls()") == "P/t/osm/1/2/3?1", js("urls()"))
js("asked[0].onerror(); shows('P/t/osm/1/2/3');")
note("no internet: again when it is next shown",
     js("urls()") == "P/t/osm/1/2/3?1 P/t/osm/1/2/3?1", js("urls()"))
js("asked = []; forgetSavedTiles(); shows('P/t/osm/1/2/3');")
note("cleared again: under another address",
     js("urls()") == "P/t/osm/1/2/3?2", js("urls()"))
js("asked = []; setTileCacheStats(0, 0, 0); shows('P/t/osm/1/2/4');")
note("No Cache chosen: nothing", js("urls()") == "", js("urls()"))
note("what is on the screen, and where the map gets it, stays as it is",
     js("openTopo._url === before && googleHybrid.redrawn === 0"),
     js("openTopo._url"))

print("")
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
