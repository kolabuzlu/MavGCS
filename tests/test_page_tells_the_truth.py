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
NAMES = ("wpTypedAlt", "applyWaypoint", "wpIsDirty", "noteMissionSending",
         "markMissionSent", "setWaypointKind", "refreshWaypointIcons",
         "setFenceAccepted", "setFenceArmed", "setFenceFailed", "clearFence",
         "trBuildTerrainGeometry", "trApplyScale")
engine = QJSEngine()
result = engine.evaluate(STAND_INS + "\n".join(map(function_source, NAMES)))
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
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
