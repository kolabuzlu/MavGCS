"""The AI Helper looks on: it is right about what it says, and gives no orders.

Asked for on 2026-12-30, with two rules: Claude only when switched on (see
test_claude.py), and nothing that is critical to the flight ever goes to the
aircraft from here.

1. Every line the program says about an order is known to the helper, or is
   on the list below of those that are about no order. A line changed or
   added without the helper is a failure here, not a command that hangs on
   "Waiting" in a pilot's hand.
2. An order is confirmed when the aircraft has said so, and never else.
3. The link in figures; less screen data, and back, on a link that loses the
   request; the aircraft nearby.
4. The real window against a scripted aircraft: what goes out for the helper
   is two rates and nothing more, and only after its button.
5. AI Helper stands left of Find and has moved nothing.
"""

import ast
import os
import re
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.pop("MAVGCS_WATCH_STATE", None)

import urllib.request


def no_network(*_a, **_k):
    raise OSError("no network in this test")


urllib.request.urlopen = no_network

from PySide6.QtCore import QEventLoop, QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea

import adsb_provider
import ai_helper
import app_paths
import claude_online
import fpv_view
import main as app_main
import map_view
import mavlink_link
import multilink
from ai_helper import BAD, OK, WAIT, WARN
from scripted_plane import AUTO, LOITER, M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % ascii(detail)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


print("")
print("1. every line about an order is known")


def texts(node):
    """Everything an expression can say, the values in it as a hole."""
    if isinstance(node, ast.Constant):
        return [str(node.value)]
    if isinstance(node, ast.JoinedStr):
        said = [""]
        for part in node.values:
            if isinstance(part, ast.FormattedValue):
                part = (texts(part.value) if isinstance(part.value, ast.IfExp)
                        else ["\0"])
            else:
                part = texts(part)
            said = [a + b for a in said for b in part]
        return said
    if isinstance(node, ast.IfExp):
        return texts(node.body) + texts(node.orelse)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return [a + b for a in texts(node.left) for b in texts(node.right)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        return [re.sub(r"%[-+.0-9]*[sdfgr]", "\0", t)
                for t in texts(node.left)]
    return ["\0"]


def lines_of(name, is_said):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    return sorted({t for call in ast.walk(tree)
                   if isinstance(call, ast.Call) and is_said(call.func)
                   for t in texts(call.args[0])})


said = lines_of("mavlink_link.py", lambda f: isinstance(f, ast.Attribute)
                and f.attr == "emit" and isinstance(f.value, ast.Attribute)
                and f.value.attr == "command_feedback")
said += lines_of("main.py", lambda f: isinstance(f, ast.Attribute)
                 and f.attr == "on_command_feedback")

# About no order, or refused before it was one. "\0" stands for a value.
ABOUT_NOTHING_SENT = (
    "Not connected - can't ", "\0", "A fence needs at least three corners",
    "This link is MAVLink 1, which cannot carry a fence", "Fence not sent: ",
    "An upload is already in progress", "A mission upload is already in",
    "Already reading from the aircraft", "No waypoints to upload",
    "Terrain following changed to ", "Still reading parameters - wait",
    "Continuing on the current leg", "The mission is still being sent",
    "Not sure the aircraft has this mission", "ACT works in AUTO only",
    "Already flying to waypoint", "Aborting landing", "Unknown mode: ",
    "Video unavailable: ", "Graphics: ", "Landing just aborted",
    "Terrain Upload: ", "Looking up the ground height there",
    "No terrain data there - using", "That waypoint is not on the aircraft",
    "ACT does not go to ", "Waypoint set to ", "Waypoint altitude set to ",
    "Waypoint \0 moved", "Map cleared - ", "Mission altitudes are ",
    "The aircraft will circle waypoint ", "That waypoint was set to Land",
    "The aircraft says that it has NO geofence")
# Said in full by the source with a word left open; here with the word in.
SPELT_OUT = {
    "Requested \0": ("Requested ARM", "Requested ARM (forced)",
                     "Requested DISARM", "Requested DISARM (forced)"),
    "Writing \0 parameter\0...": ("Writing 1 parameter...",
                                  "Writing 12 parameters..."),
    "No answer to the \0 - see whether the aircraft does it, or press it "
    "again": ("No answer to the fly-to - see whether the aircraft does it, "
              "or press it again",
              "No answer to the altitude change - see whether the aircraft "
              "does it, or press it again",
              "No answer to the speed change - see whether the aircraft "
              "does it, or press it again",
              "No answer to the loiter radius change - see whether the "
              "aircraft does it, or press it again"),
    "\0 the \0: \0 of \0": ("Reading the mission: 3 of 9",
                            "Checking the geofence: 1 of 4"),
}
# The holes that are a whole line, by what is put in them.
WHOLE = ("No final answer from the aircraft - sending the mission again",
         "FENCE_ENABLE is 0, but the aircraft says a fence is still ON - hold "
         "Clear to delete the fence points",
         "Aircraft confirms geofence ON", "Aircraft confirms geofence OFF",
         "Mission cut off - the aircraft MAY have a part of it. Try Start "
         "Mission again.",
         "Read from the aircraft: 5 waypoints, no geofence")
ECHOES = ("Loiter radius now ", "Terrain following is ",
          "Aircraft confirms geofence ", "Starting AUTO")
with open(os.path.join(ROOT, "mavlink_link.py"), encoding="utf-8") as f:
    link_source = f.read()
with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as f:
    main_source = f.read()
unknown, used = [], set()
for line in said + list(WHOLE):
    for text in SPELT_OUT.get(line, (line,)):
        text = text.replace("\0", "7")
        known = bool(ai_helper._ACK.match(text)) or text.startswith(ECHOES)
        for table in (ai_helper.ENDS, ai_helper.ORDERS, ai_helper.GOES_ON):
            if known:
                break
            for row in table:
                if row[0].match(text):
                    known = True
                    used.add(row[0].pattern)
                    break
        if not known and not line.startswith(ABOUT_NOTHING_SENT):
            unknown.append(line)
note("there are lines to look at", len(said) > 120, len(said))
note("each is known to the helper, or is about no order", not unknown,
     unknown)
idle = [row[0].pattern for table in (ai_helper.ENDS, ai_helper.ORDERS,
                                     ai_helper.GOES_ON)
        for row in table if row[0].pattern not in used]
note("and the helper waits for no line that nobody says", not idle, idle)
note("nor do the lines given here in full have another wording by now",
     all(part in (link_source + main_source).replace('"\n', "")
         for part in ("No final answer from the aircraft - sending the ",
                      "Mission cut off - the aircraft MAY have a part of it. ",
                      '"speed change"', '"loiter radius change"',
                      "FENCE_ENABLE is 0, but the aircraft says a fence is ",
                      "Aircraft confirms geofence %s",
                      "Read from the aircraft: ", '"fly-to"',
                      '"altitude change"')))


print("")
print("2. confirmed when the aircraft has said so, and never else")


def fresh(mode="FBWA", armed=True):
    log = ai_helper.OrderLog()
    log.on_vehicle(mode, armed, 0.0)
    return log


def last(log):
    return log.orders[0].title, log.orders[0].state, log.orders[0].said


log = fresh()
log.hear("Requested mode change: RTL", 1.0)
note("a mode is waited for", last(log)[:2] == ("Mode RTL", WAIT), last(log))
log.hear("ACK: MAV_CMD_DO_SET_MODE -> MAV_RESULT_ACCEPTED", 1.4)
note("that it arrived is not that it took", last(log)[1] == WAIT, last(log))
note("but it is an answer, with its time", abs(log.answer_s - 0.4) < 1e-6,
     log.answer_s)
log.on_vehicle("FBWA", True, 1.6)
note("nor is a heartbeat in the old mode", last(log)[1] == WAIT)
log.on_vehicle("RTL", True, 2.6)
note("the heartbeat in the new one is",
     last(log) == ("Mode RTL", OK, "Confirmed by the plane"), last(log))

log = fresh()
log.hear("Requested mode change: RTL", 1.0)
log.hear("Mode change to RTL was not acknowledged - too much of the link is "
         "being lost. Press it again.", 11.0)
note("lost, it is not confirmed", last(log)[1] == WARN, last(log))
log = fresh()
log.hear("Requested mode change: LOITER", 1.0)
log.hear("Mode changed to RTL - not repeating LOITER", 2.0)
note("another mode instead is named",
     last(log)[1:] == (WARN, "The plane went to RTL instead"), last(log))
log = fresh()
log.hear("Requested mode change: AUTOLAND", 1.0)
log.hear("The aircraft refused AUTOLAND (MAV_RESULT_FAILED).", 1.5)
note("a refusal is a refusal",
     last(log)[1:] == (BAD, "Refused by the plane"), last(log))

# ---- the review of 2026-12-30
log = fresh("FBWA")
log.hear("Requested mode change: RTL", 1.0)
log.hear("Requested mode change: LOITER", 1.2)
log.hear("Mode changed to RTL - not repeating LOITER", 1.3)
log.on_vehicle("RTL", True, 1.3)
note("corrected quickly: first the plane says the mode before", last(log)
     == ("Mode LOITER", WARN, "The plane went to RTL instead"), last(log))
log.on_vehicle("LOITER", True, 1.5)
note("and then the one that was ordered", last(log)[1:]
     == (OK, "Confirmed by the plane"), last(log))
log = fresh("FBWA")
log.hear("Requested mode change: LOITER", 1.0)
log.hear("Mode changed to RTL - not repeating LOITER", 2.0)
log.on_vehicle("RTL", True, 2.0)
log.tick(12.5)
log.on_vehicle("LOITER", True, 60.0)
note("in it a minute later is no answer to that press", last(log)[1] == WARN,
     last(log))
log = fresh("LOITER")
log.hear("Uploading 3-waypoint mission...", 1.0)
log.hear("Mission uploaded (3 waypoints) - starting AUTO", 4.0)
log.hear("ACK: MAV_CMD_DO_SET_MODE -> MAV_RESULT_FAILED", 4.3)
note("the AUTO after an upload refused: it says so",
     last(log) == ("Mode AUTO", BAD, "Refused by the plane"), last(log))
for second in range(1, 25):
    log.on_vehicle("LOITER", True, 100.0 + second)
    log.tick(100.0 + second)
log.on_vehicle("AUTO", True, 130.0)
note("and that stands, also where the plane goes to AUTO much later",
     last(log)[1] == BAD, last(log))
log = fresh("LOITER")
log.hear("Uploading 3-waypoint mission...", 1.0)
log.hear("Requested mode change: AUTOLAND", 2.0)
log.hear("ACK: MAV_CMD_DO_SET_MODE -> MAV_RESULT_FAILED", 4.0)
log.hear("The aircraft refused AUTOLAND (MAV_RESULT_FAILED).", 4.0)
log.hear("Mission uploaded (3 waypoints) - starting AUTO", 4.5)
log.hear("ACK: MAV_CMD_DO_SET_MODE -> MAV_RESULT_FAILED", 5.5)
log.hear("ACK: MAV_CMD_DO_SET_MODE -> MAV_RESULT_ACCEPTED", 6.5)
log.on_vehicle("AUTO", True, 7.0)
note("a late refusal of the mode before it: the plane is in AUTO, and it is "
     "confirmed", last(log) == ("Mode AUTO", OK, "Confirmed by the plane"),
     last(log))
log = fresh("LOITER")
log.hear("Starting AUTO", 4.0)
log.hear("ACK: MAV_CMD_DO_SET_MODE -> MAV_RESULT_ACCEPTED", 4.3)
note("taken, the heartbeat has the word as ever", last(log)[1] == WAIT)
log.on_vehicle("AUTO", True, 5.0)
note("and says it", last(log)[1] == OK)
log = fresh("LOITER")
log.hear("Requested mode change: AUTO", 1.0)
log.hear("ACK: MAV_CMD_DO_SET_MODE -> MAV_RESULT_FAILED", 1.3)
note("of a button the link says it itself, and may ask again",
     last(log)[1] == WAIT, last(log))
log.hear("Starting AUTO", 2.0)
log.hear("ACK: MAV_CMD_DO_SET_MODE -> MAV_RESULT_FAILED", 2.3)
note("the same waiting already by the button: as of the button",
     last(log)[1] == WAIT and len(log.orders) == 1, last(log))

log = fresh()
log.hear("Requested speed change: 15.0 m/s", 1.0)
log.hear("Requested speed change: 18.0 m/s", 1.5)
log.hear("ACK: MAV_CMD_DO_CHANGE_SPEED -> MAV_RESULT_ACCEPTED", 1.8)
note("one answer to two presses is not taken for the second",
     last(log)[:2] == ("Speed 18.0 m/s", WAIT), last(log))
note("and the first is not called confirmed either",
     log.orders[1].state == WARN, log.orders[1].said)
log.hear("ACK: MAV_CMD_DO_CHANGE_SPEED -> MAV_RESULT_ACCEPTED", 2.1)
note("two answers are", last(log)[1] == OK, last(log))
log.hear("Requested speed change: 20.0 m/s", 5.0)
log.tick(14.0)
note("no answer is waited for a while", last(log)[1] == WAIT)
log.tick(15.1)
note("and then it is said that none was heard",
     last(log)[1:] == (WARN, ai_helper.NOT_HEARD), last(log))
log.hear("ACK: MAV_CMD_DO_CHANGE_SPEED -> MAV_RESULT_ACCEPTED", 16.0)
note("an answer that comes late is still one", last(log)[1] == OK, last(log))
log.hear("Requested speed change: 90.0 m/s", 20.0)
log.hear("ACK: MAV_CMD_DO_CHANGE_SPEED -> MAV_RESULT_DENIED", 20.5)
log.hear("The aircraft refused the new speed, 90.0 m/s (in FBWA)", 20.5)
note("a speed refused is one line, not two",
     last(log)[:2] == ("Speed 90.0 m/s", BAD) and len(log.orders) == 4,
     [o.title for o in log.orders])

log = fresh(armed=False)
log.hear("Requested ARM", 1.0)
log.on_vehicle("FBWA", False, 1.5)
note("ARM waits for the aircraft", last(log)[:2] == ("ARM", WAIT))
log.on_vehicle("FBWA", True, 2.5)
note("armed is the proof, its answer lost or not", last(log)[1] == OK)
log.hear("Requested DISARM (forced)", 3.0)
log.on_vehicle("FBWA", True, 3.5)
note("still armed is none for DISARM",
     last(log)[:2] == ("DISARM (forced)", WAIT), last(log))
log.hear("ACK: MAV_CMD_COMPONENT_ARM_DISARM -> MAV_RESULT_FAILED", 3.6)
note("a refusal is told", last(log)[1] == BAD, last(log))

log = fresh()
log.hear("Requested altitude change: 82.5 m relative", 1.0)
log.on_altitude_answer(True, 1.3)
note("an altitude is confirmed by its answer",
     last(log) == ("Altitude 82.5 m", OK, "Confirmed by the plane"), last(log))
log.hear("Requested altitude change: 90 m relative", 3.0)
log.on_altitude_answer(False, 3.3)
note("or refused by it", last(log)[1] == BAD, last(log))
log.hear("Requested altitude change: 70 m relative - FBWA does not use it",
         5.0)
log.on_altitude_answer(True, 5.3)
note("one that the mode does not use is not called done",
     last(log) == ("Altitude 70 m", WARN, "FBWA does not use it"), last(log))
log.hear("Requested loiter radius: 80 m", 6.0)
log.hear("Loiter radius now 60 m", 6.2)
note("another radius said back is no proof", last(log)[1] == WAIT)
log.hear("Loiter radius now 80 m", 6.4)
note("the one asked for is", last(log)[1] == OK)
log.hear("Loiter radius now 120 m", 9.0)
note("a reading nobody asked for is no command", len(log.orders) == 4)

# ---- the second review, of the night of 2026-12-30
LOST = ("Mode change to %s was not acknowledged - too much of the link is "
        "being lost. Press it again.")
log = fresh("LOITER")
log.hear("Requested mode change: RTL", 1.0)
log.hear(LOST % "RTL", 11.0)
log.on_vehicle("RTL", True, 14.0)
note("an RTL given up, and then heard to be flown: confirmed", last(log)[1:]
     == (OK, "Confirmed by the plane"), last(log))
for heard, what in ((True, "and the plane was heard in LOITER since"),
                    (False, "and nothing was heard of it for minutes")):
    log = fresh("LOITER")
    log.hear("Requested mode change: RTL", 1.0)
    log.hear(LOST % "RTL", 11.0)
    if heard:
        log.on_vehicle("LOITER", True, 12.0)
        log.on_vehicle("LOITER", True, 21.5)
    log.on_vehicle("RTL", True, 40.0 if heard else 72.0)
    note("an RTL that was lost, %s: that it goes home later was not this"
         % what, last(log)[1] == WARN, last(log))
log = fresh("LOITER")
log.hear("Requested mode change: RTL", 1.0)
log.hear(LOST % "RTL", 11.0)
log.on_vehicle("LOITER", True, 11.5)
log.on_vehicle("RTL", True, 13.0)
note("a heartbeat in the old mode just after is only a late one",
     last(log)[1] == OK, last(log))
log = fresh(armed=True)
log.hear("Requested DISARM", 1.0)
log.tick(12.0)
log.on_vehicle("FBWA", True, 23.0)
log.on_vehicle("FBWA", False, 30.0)
note("a DISARM that was lost: that it disarms after landing was not this",
     last(log)[:2] == ("DISARM", WARN), last(log))
log = fresh(armed=False)
log.hear("Requested ARM", 1.0)
log.tick(12.0)
log.on_vehicle("FBWA", True, 14.0)
note("(armed a moment later is)", last(log)[1] == OK, last(log))

log = fresh("RTL")
log.hear("Requested mode change: LOITER", 1.0)
log.hear("Requested mode change: RTL", 1.6)
log.on_vehicle("RTL", True, 1.8)
note("corrected within a second: that heartbeat may be of before",
     last(log)[:2] == ("Mode RTL", WAIT), last(log))
log.on_vehicle("LOITER", True, 2.8)
log.on_vehicle("RTL", True, 3.8)
note("the one after the mode in between is not",
     last(log)[1:] == (OK, "Confirmed by the plane"), last(log))
log = fresh("RTL")
log.hear("Requested mode change: LOITER", 1.0)
log.hear("Requested mode change: RTL", 1.6)
for second in range(2, 7):
    log.on_vehicle("RTL", True, float(second))
note("nor is one of five seconds later", last(log)[1] == WAIT)
log.on_vehicle("RTL", True, 7.0)
note("(that is)", last(log)[1] == OK, last(log))
log = fresh("FBWA")
log.hear("Requested mode change: LOITER", 1.0)
log.hear("Requested mode change: RTL", 1.6)
log.on_vehicle("RTL", True, 1.9)
note("a mode it was not in before is confirmed at once", last(log)[1] == OK,
     last(log))
log = fresh("FBWA")
log.hear("Requested mode change: RTL", 1.0)
log.hear("Requested mode change: LOITER", 1.5)
log.hear("Requested mode change: RTL", 2.0)
log.on_vehicle("RTL", True, 2.3)
note("to and back: it may have done the first, not the third",
     last(log)[1] == WAIT and log.orders[2].state == WARN,
     [(o.title, o.said) for o in log.orders])

TOOK = "ACK: MAV_CMD_DO_CHANGE_SPEED -> MAV_RESULT_ACCEPTED"
log = fresh()
log.hear("Requested speed change: 15.0 m/s", 1.0)
log.hear("Requested speed change: 15.0 m/s", 1.4)
log.hear("Requested speed change: 18.0 m/s", 1.8)
log.hear(TOOK, 2.0)
log.hear(TOOK, 2.2)
note("the same speed twice, then another: the first two answers are theirs",
     last(log)[:2] == ("Speed 18.0 m/s", WAIT), last(log))
log.hear(TOOK, 2.6)
note("the third is its own", last(log)[1] == OK, last(log))
log = fresh()
log.hear("Requested speed change: 15.0 m/s", 1.0)
log.hear("Requested speed change: 15.0 m/s", 1.4)
log.hear(TOOK, 1.6)
note("one answer is enough for the two", last(log)[1] == OK, last(log))
log.hear("Requested speed change: 18.0 m/s", 2.0)
log.hear(TOOK, 2.1)
note("but the other one is still on its way", last(log)[1] == WAIT)
log.hear(TOOK, 2.6)
note("(and then its own comes)", last(log)[1] == OK, last(log))
log = fresh()
log.hear("Requested speed change: 15.0 m/s", 1.0)
log.hear("Requested speed change: 15.0 m/s", 1.4)
log.hear(TOOK, 1.6)
log.hear(TOOK, 1.9)
log.hear("Requested speed change: 18.0 m/s", 2.4)
log.hear(TOOK, 2.7)
note("both answered before: the next answer is its own", last(log)[1] == OK,
     last(log))
log = fresh()
log.hear("Requested speed change: 15.0 m/s", 1.0)
log.hear("Requested speed change: 15.0 m/s", 1.4)
log.hear(TOOK, 1.6)
log.hear("Requested speed change: 18.0 m/s", 12.0)
log.hear(TOOK, 12.4)
note("so also ten seconds later: the lost one does not come any more",
     last(log)[1] == OK, last(log))
for after in (2.8, 4.0, 8.0):
    log = fresh()
    log.hear("Requested speed change: 15.0 m/s", 1.0)
    log.hear("Requested speed change: 15.0 m/s", 4.0)
    log.hear(TOOK, 4.4)
    log.hear("Requested speed change: 18.0 m/s", 4.0 + after)
    log.hear(TOOK, 4.4 + after)
    note("pressed again as the first press was lost, and another speed %.1f s "
         "after that: its answer is its own" % after, last(log)[1:]
         == (OK, "Confirmed by the plane"), last(log))
log = fresh(armed=False)
for at in (1.0, 3.0, 4.5):
    log.hear("Requested ARM", at)
    if at > 1.0:
        log.hear("ACK: MAV_CMD_COMPONENT_ARM_DISARM -> MAV_RESULT_FAILED",
                 at + 0.4)
note("ARM lost, refused, and refused again: that is said", last(log)
     == ("ARM", BAD, "Refused by the plane"), last(log))
log = fresh()
log.hear("Requested speed change: 15.0 m/s", 1.0)
log.hear("Requested speed change: 15.0 m/s", 1.4)
log.hear(TOOK, 5.0)
log.hear("Requested speed change: 18.0 m/s", 5.1)
log.hear(TOOK, 5.4)
note("a slow radio, four seconds there and back: the second answer is still "
     "of the speed before", last(log)[1] == WAIT, last(log))
log.hear(TOOK, 9.1)
note("(and its own four seconds later)", last(log)[1] == OK, last(log))
log = fresh()
for at, speed in ((1.0, 15), (1.4, 15), (1.9, 18)):
    log.hear("Requested speed change: %d.0 m/s" % speed, at)
log.hear(TOOK, 5.0)
log.hear(TOOK, 5.4)
note("so also where nothing was answered before", last(log)[1] == WAIT,
     last(log))

log = fresh("FBWA")
log.hear("Requested mode change: GUIDED", 1.0)
log.hear("Sent fly-to: 40.660000, 30.105000 @ 100 m (relative)", 1.8)
log.on_vehicle("GUIDED", True, 2.4)
note("GUIDED by its button just before a fly-to proves the button",
     (log.orders[0].state, log.orders[1].state) == (WAIT, OK),
     [(o.title, o.said) for o in log.orders])
log.hear("ACK: MAV_CMD_DO_REPOSITION -> MAV_RESULT_ACCEPTED", 2.6)
note("and its own answer the fly-to", last(log)[1] == OK, last(log))
log = fresh("FBWA")
log.hear("Requested mode change: GUIDED", 1.0)
log.hear("The aircraft refused GUIDED (MAV_RESULT_FAILED).", 1.5)
log.hear("Sent fly-to: 40.660000, 30.105000 @ 100 m (relative)", 3.0)
log.on_vehicle("GUIDED", True, 3.6)
note("a GUIDED that was refused is no hindrance", last(log)[1] == OK,
     last(log))

log = fresh("FBWA")
log.hear("Sent fly-to: 40.660000, 30.105000 @ 100 m (relative)", 1.0)
log.on_vehicle("GUIDED", True, 2.0)
note("a fly-to is proved by GUIDED",
     last(log)[1:] == (OK, "Confirmed by the plane"), last(log))
log.hear("Sent fly-to: 40.670000, 30.105000 @ 100 m (relative)", 5.0)
log.on_vehicle("GUIDED", True, 6.0)
note("but not in GUIDED already", last(log)[1] == WAIT, last(log))
log.hear("ACK: MAV_CMD_DO_REPOSITION -> MAV_RESULT_ACCEPTED", 6.5)
note("there its answer is", last(log)[1] == OK)

# The pilot's own flight of 2026-12-30: 3.3 km away on a bad radio the
# aircraft took a fly-to and both its answers were lost. It flew there, and
# the helper said "not confirmed" for good.
import math

HERE_AT = (40.660, 30.105)
GONE = "No answer to the fly-to - see whether the aircraft does it, or press "
GONE += "it again"


def heads_for(log, place, now, at=HERE_AT):
    """What the aircraft says of itself on its way to a place."""
    north = (place[0] - at[0]) * 111320.0
    east = ((place[1] - at[1]) * 111320.0 * math.cos(math.radians(at[0])))
    log.on_fix(at[0], at[1], now)
    log.on_target(float(int(math.degrees(math.atan2(east, north)) % 360)),
                  float(int(math.hypot(north, east))), now + 0.3)


def fly_to(log, place, now, alt=750):
    log.hear("Sent fly-to: %.6f, %.6f @ %d m (relative)" % (place + (alt,)),
             now)


A, B, C = (40.690, 30.120), (40.667, 30.121), (40.640, 30.080)
log = fresh("GUIDED")
heads_for(log, A, 1.0)
fly_to(log, B, 2.0)
heads_for(log, A, 3.0)
heads_for(log, A, 4.0)
log.hear(GONE, 7.0)
note("no answer to a fly-to, and it still flies to the old place",
     last(log)[1:] == (WARN, ai_helper.NOT_HEARD), last(log))
heads_for(log, B, 60.0)
note("one report of the new one is not taken for it yet",
     last(log)[1] == WARN, last(log))
heads_for(log, B, 60.5)
note("a second is: it obeyed, however late that is heard",
     last(log)[1:] == (OK, "Confirmed by the plane"), last(log))
fly_to(log, B, 70.0, 700)
for i in range(4):
    heads_for(log, B, 71.0 + i)
log.hear(GONE, 75.0)
heads_for(log, B, 76.0)
note("the same place at another height: that it flies there is no proof",
     last(log)[1:] == (WARN, ai_helper.NOT_HEARD), last(log))
fly_to(log, C, 80.0)
fly_to(log, (C[0] + 0.0005, C[1]), 81.0)
note("two places at one height are two orders",
     [o.said for o in list(log.orders)[:2]]
     == ["Waiting for the plane...", "Replaced by a newer press"],
     [o.said for o in list(log.orders)[:2]])
for i in range(4):
    heads_for(log, C, 82.0 + i)
note("the second close to the first: either may be what it took",
     last(log)[1] == WAIT, last(log))
fly_to(log, A, 100.0)
for i in range(2):
    heads_for(log, A, 101.0 + i)
note("a place it was at long before is no hindrance",
     last(log)[1:] == (OK, "Confirmed by the plane"), last(log))

log = fresh("LOITER")
heads_for(log, C, 0.5)
fly_to(log, A, 1.0)
log.hear("ACK: MAV_CMD_DO_REPOSITION -> MAV_RESULT_ACCEPTED", 1.3)
fly_to(log, B, 3.0)
log.on_vehicle("GUIDED", True, 5.0)
note("GUIDED may be of the fly-to before: the corrected one is not confirmed",
     [o.state for o in log.orders] == [WAIT, OK],
     [(o.title, o.said) for o in log.orders])
for i in range(3):
    heads_for(log, A, 6.0 + i)
log.hear(GONE, 9.0)
note("it flies to the first: no answer heard, as it is",
     last(log)[1:] == (WARN, ai_helper.NOT_HEARD), last(log))
log = fresh("LOITER")
heads_for(log, C, 0.5)
fly_to(log, A, 1.0)
fly_to(log, B, 3.0)
log.on_vehicle("GUIDED", True, 5.0)
for i in range(2):
    heads_for(log, B, 6.0 + i)
note("it flies to the second: that is the proof", last(log)[1] == OK,
     last(log))
log = fresh("LOITER")
fly_to(log, A, 1.0)
fly_to(log, B, 40.0)
log.on_vehicle("GUIDED", True, 42.0)
note("one of long before does not count", last(log)[1] == OK, last(log))
for alt, near_by, what in ((750, 0.0007, "78 m beside it"),
                           (900, 0.0, "at another height")):
    log = fresh("LOITER")
    heads_for(log, C, 0.5)
    fly_to(log, A, 1.0)
    log.hear("ACK: MAV_CMD_DO_REPOSITION -> MAV_RESULT_ACCEPTED", 1.2)
    log.on_vehicle("GUIDED", True, 1.3)
    heads_for(log, A, 2.0)
    log.hear("Requested mode change: LOITER", 6.0)
    log.on_vehicle("LOITER", True, 6.3)
    fly_to(log, (A[0] + near_by, A[1]), 10.0, alt)
    log.on_vehicle("GUIDED", True, 11.0)
    note("one that was obeyed, and left again, is over: the next %s is "
         "confirmed by GUIDED" % what, last(log)[1:]
         == (OK, "Confirmed by the plane"), last(log))
log = fresh("LOITER")
fly_to(log, A, 1.0)
log.on_vehicle("LOITER", True, 2.0)
fly_to(log, B, 5.0)
log.on_vehicle("GUIDED", True, 6.0)
note("one that never was may be what it obeys now", last(log)[1] == WAIT,
     last(log))

log = fresh("GUIDED")
heads_for(log, A, 1.0)
fly_to(log, B, 2.0)
log.hear(GONE, 7.0)
fly_to(log, B, 10.0)
log.hear(GONE, 15.0)
for i in range(2):
    heads_for(log, B, 40.0 + i)
note("pressed again, as it is told to: either press is what it obeyed",
     last(log)[1:] == (OK, "Confirmed by the plane"), last(log))
fly_to(log, C, 50.0, 700)
log.hear(GONE, 55.0)
fly_to(log, C, 60.0, 800)
log.hear(GONE, 65.0)
for i in range(2):
    heads_for(log, C, 70.0 + i)
note("but not at another height: that may be the press before",
     last(log)[1:] == (WARN, ai_helper.NOT_HEARD), last(log))

log = fresh("GUIDED")
fly_to(log, B, 2.0)
for i in range(4):
    heads_for(log, B, 3.0 + i)
note("never heard where it was going before: nothing is made of it",
     last(log)[1] == WAIT, last(log))
log = fresh("GUIDED")
heads_for(log, A, 1.0)
fly_to(log, B, 2.0)
log.on_vehicle("LOITER", True, 3.0)
log.hear(GONE, 7.0)
log.on_vehicle("GUIDED", True, 8.0)
for i in range(4):
    heads_for(log, B, 9.0 + i)
note("nor once it has been in another mode", last(log)[1] == WARN, last(log))
log = fresh("LOITER")
heads_for(log, A, 1.0)
fly_to(log, B, 2.0)
for i in range(4):
    heads_for(log, B, 3.0 + i)
note("nor in any mode but GUIDED", last(log)[1] == WAIT, last(log))
log.hear("Requested mode change: GUIDED", 8.0)
log.on_vehicle("GUIDED", True, 9.0)
note("GUIDED by its own button is not the fly-to",
     [o.state for o in log.orders] == [OK, WAIT],
     [(o.title, o.said) for o in log.orders])
log = fresh("GUIDED")
heads_for(log, A, 1.0)
fly_to(log, B, 2.0)
log.on_fix(HERE_AT[0], HERE_AT[1], 3.0)
for i in range(4):
    log.on_target(61.0, 1550.0, 5.0 + i)
note("nor with a position from seconds ago", last(log)[1] == WAIT, last(log))
heads_for(log, B, 10.0)
log.link_closed(10.4)
heads_for(log, B, 11.0)
heads_for(log, B, 11.5)
note("nor on the next connection", last(log)[1] == WARN, last(log))

log = fresh("LOITER")
log.hear("Requested mode change: RTL", 1.0)
log.hear("Mode change to RTL was not acknowledged - too much of the link is "
         "being lost. Press it again.", 11.0)
log.on_vehicle("LOITER", True, 12.0)
note("a mode given up on stays so in the old mode", last(log)[1] == WARN)
log.on_vehicle("RTL", True, 40.0)
note("and is set right when the aircraft turns out to be in it",
     last(log)[1:] == (OK, "Confirmed by the plane"), last(log))
log.hear("The aircraft has not gone to AUTO - press AUTO to fly the mission",
         50.0)
log.on_vehicle("AUTO", True, 55.0)
note("the AUTO after an upload as well",
     last(log) == ("Mode AUTO", OK, "Confirmed by the plane"), last(log))
log.hear("Requested mode change: LOITER", 60.0)
log.hear("Mode change to LOITER was not acknowledged - x", 70.0)
log.hear("Requested mode change: RTL", 80.0)
log.on_vehicle("LOITER", True, 81.0)
note("not one that a newer press has replaced",
     [o.state for o in list(log.orders)[:2]] == [WAIT, WARN],
     [(o.title, o.said) for o in list(log.orders)[:2]])
log = fresh(armed=True)
log.hear("Requested DISARM", 1.0)
log.tick(12.0)
note("DISARM without an answer", last(log)[1] == WARN, last(log))
log.on_vehicle("FBWA", False, 30.0)
note("shows when the aircraft says it is disarmed",
     last(log)[1:] == (OK, "Confirmed by the plane"), last(log))
log = fresh()
log.hear("Home change requested: 40.000000, 30.000000 at 100 m AMSL", 1.0)
log.hear("Home change requested: 41.000000, 30.000000 at 100 m AMSL", 2.0)
log.hear("ACK: MAV_CMD_DO_SET_HOME -> MAV_RESULT_ACCEPTED", 2.5)
note("two homes are two orders, and one answer is not both",
     last(log)[1] == WAIT and len(log.orders) == 2, last(log))

log = fresh("LOITER")
log.hear("Uploading 1-waypoint mission...", 1.0)
note("a mission is waited for",
     last(log)[:2] == ("Start Mission (1 waypoint)", WAIT), last(log))
log.hear("Mission uploaded (1 waypoints) - starting AUTO", 4.0)
note("aboard, and AUTO is an order of its own",
     [(o.title, o.state) for o in log.orders]
     == [("Mode AUTO", WAIT), ("Start Mission (1 waypoint)", OK)],
     [(o.title, o.state) for o in log.orders])
log.hear("The aircraft has not gone to AUTO - press AUTO to fly the mission",
         9.0)
note("that did not come",
     last(log)[1:] == (WARN, "The plane has not gone to AUTO. Press AUTO."),
     last(log))
log.hear("Updating 5-waypoint mission...", 10.0)
log.hear("Mission not confirmed - the aircraft MAY have it. Press Update "
         "again.", 30.0)
note("an update without a last word is not called done",
     last(log)[1] == WARN and "MAY" in last(log)[2], last(log))
log.hear("Updating 5-waypoint mission...", 40.0)
log.hear("Clearing mission...", 41.0)
log.hear("Cleared onboard mission", 42.0)
note("Clear ends an upload that was going on",
     [(o.title, o.state) for o in list(log.orders)[:2]]
     == [("Clear mission", OK), ("Update mission (5 waypoints)", WARN)],
     [(o.title, o.said) for o in list(log.orders)[:2]])

for by, title in (("Clearing mission...", "Clear mission"),
                  ("Fence OFF requested", "Geofence OFF")):
    log = fresh()
    log.hear("Uploading 40-corner fence...", 1.0)
    log.hear(by, 2.5)
    note("a fence on its way, and %s: it is stopped" % title, [
        (o.title, o.state, o.said) for o in log.orders][1]
        == ("Geofence (40 corners)", WARN, "Stopped by Clear")
        and last(log)[:2] == (title, WAIT),
        [(o.title, o.said) for o in log.orders])
log = fresh()
log.hear("Fence OFF requested", 1.0)
log.hear("Uploading 4-corner fence...", 2.0)
log.hear("Fence OFF requested", 3.0)
note("also when the OFF before is waited for still",
     last(log) == ("Geofence (4 corners)", WARN, "Stopped by Clear"),
     last(log))
READ = "Reading the mission and the geofence from the aircraft..."
for by in ("Clearing mission...", "Fence OFF requested",
           "Uploading 4-corner fence...", "Uploading 3-waypoint mission...",
           "Updating 3-waypoint mission..."):
    log = fresh()
    log.hear(READ, 1.0)
    log.hear(by, 2.0)
    note("a read ends with: %s" % by, log.orders[1].said
         == "Stopped by another command. Press Read again.",
         log.orders[1].said)
log = fresh()
log.hear("Uploading 4-corner fence...", 1.0)
log.hear(READ, 2.0)
log.hear("No reply to the fence upload - trying again", 6.0)
log.hear("Uploading 4-corner fence...", 6.1)
note("tried again, the upload stops no read pressed since: that one waits",
     last(log)[1] == WAIT, last(log))
log = fresh()
log.hear("Fence ON requested - breach action RTL", 1.0)
log.hear("The aircraft did not confirm the fence setting - do not rely on it.",
         9.0)
note("the fence not confirmed", last(log)[1:]
     == (WARN, "Not confirmed. Do not rely on the fence."), last(log))
log.hear("Aircraft confirms geofence OFF", 19.0)
note("OFF is no proof of it", last(log)[1] == WARN)
log.hear("Aircraft confirms geofence ON", 20.0)
note("confirmed after all", last(log)[1:]
     == (OK, "Confirmed by the plane"), last(log))

log = fresh()
log.hear("Reading the aircraft's fence settings first...", 1.0)
log.hear("Fence ON requested - breach action RTL", 2.0)
log.hear("Aircraft confirms geofence OFF", 2.2)
note("OFF said of an ON is no proof",
     last(log)[:2] == ("Geofence ON", WAIT) and len(log.orders) == 1,
     last(log))
log.hear("Aircraft confirms geofence ON", 2.5)
note("ON is", last(log)[1] == OK)
log.hear("The aircraft did not confirm the polygon fence - do not rely on "
         "it.", 12.0)
note("a fence that is not enforced after all is told",
     last(log)[:2] == ("Geofence ON", WARN), last(log))
log.hear("Aircraft confirms geofence ON", 14.0)
note("and its setting said once more does not take that back",
     last(log)[1] == WARN, last(log))
log.hear("Fence OFF requested", 20.0)
log.hear("FENCE_ENABLE is 0, but the aircraft says a fence is still ON - hold "
         "Clear to delete the fence points", 21.0)
note("off by its setting and still on is not off",
     last(log)[1] == WARN and "still ON" in last(log)[2], last(log))

log.hear("Writing 3 parameters...", 30.0)
log.hear("Parameters: 2 written, 1 not confirmed - the aircraft may have it",
         40.0)
note("parameters not all written are not done", last(log)[1] == WARN,
     last(log))
log.hear("Writing 1 parameter...", 41.0)
log.hear("Parameters: 1 written", 42.0)
note("all written are", last(log)[1] == OK, last(log))
log.hear("Reading the mission and the geofence from the aircraft...", 50.0)
for second in range(51, 120, 5):
    log.hear("Reading the mission: 3 of 9", float(second))
    log.tick(float(second))
note("a long read is not given up while it goes on", last(log)[1] == WAIT)
log.tick(200.0)
note("and is when nothing comes any more", last(log)[1] == WARN)
log.hear("Requested mode change: RTL", 210.0)
log.link_closed(211.0)
note("the link closed: nothing is left waiting",
     all(o.state != WAIT for o in log.orders)
     and "link was closed" in last(log)[2], last(log))
for text in ("ACK: MAV_CMD_SET_MESSAGE_INTERVAL -> MAV_RESULT_ACCEPTED",
             "ACK: MAV_CMD_DO_CHANGE_SPEED -> MAV_RESULT_ACCEPTED",
             "Link: COM5 lost", "Not connected - can't change mode"):
    before = len(log.orders)
    log.hear(text, 220.0)
    note("no command made of: %s" % text[:44], len(log.orders) == before)


print("")
print("3. the link, the screen data, the aircraft nearby")
Q = ai_helper.LinkQuality
quality = Q()
note("no link is no link", quality.word(False, None, 0)[0] == "Not connected")
note("not heard yet is not good",
     quality.word(True, None, 0)[0] == "Waiting for the plane")
for second in range(10):
    quality.add({"rx_mps": 40.0, "loss_pct": 0.0}, float(second))
note("all arrives: Good", quality.word(True, 0.2, 9.0) == ("Good", OK))
note("but not over a silence, whatever the figures were",
     quality.word(True, 5.0, 9.0)[0] == "No signal")
for second in range(10, 20):
    quality.add({"rx_mps": 34.0, "loss_pct": 15.0}, float(second))
note("15 % lost: Weak", quality.word(True, 0.2, 19.0) == ("Weak", WARN)
     and 13 < quality.lost(19.0) < 17, quality.lost(19.0))
for second in range(20, 30):
    quality.add({"rx_mps": 37.0, "loss_pct": 7.0}, float(second))
note("at 7 % it is weak still, not to and fro", quality.weak)
for second in range(30, 42):
    quality.add({"rx_mps": 40.0, "loss_pct": 1.0}, float(second))
note("at 1 % it is not", not quality.weak
     and quality.word(True, 0.2, 41.0) == ("Good", OK))
note("figures from before are none for now", quality.lost(80.0) is None)
quality.add({"rx_mps": 0.0, "loss_pct": 100.0}, 43.0)
note("nor does a second without a message break it", True)


# ---- the review of 2026-12-30
def second_by_second(*told, start=0):
    """A LinkQuality that was told these: (messages a second, % lost)."""
    q = Q()
    for i, (came, lost) in enumerate(told):
        q.add({"rx_mps": float(came), "loss_pct": float(lost)},
              float(start + i))
    return q, float(start + len(told) - 1)


q, now = second_by_second(*([(51, 0)] * 7 + [(0, 0)] * 3) * 3)
note("dead for 3 of every 10 s, and the meter counts none of it: not Good",
     25 < q.lost(now) < 40 and q.word(True, 1.0, now) == ("Weak", WARN),
     (q.lost(now), q.word(True, 1.0, now)))
q, now = second_by_second(*[(24, 0)] * 8, (0, 0), (0, 0), (24, 66.7),
                          *[(24, 0)] * 2)
note("where the meter counts them itself, they are not counted twice",
     13 < q.lost(now) < 22, q.lost(now))
q, now = second_by_second(*[(24, 0)] * 8, (0, 0), (48, 0), (24, 0))
note("late, and then all at once: nothing was lost", q.lost(now) == 0.0,
     q.lost(now))
q, now = second_by_second(*[(6, 0), (6, 0), (0, 0)] * 5)
note("six messages a second, and one second without: that is no loss",
     q.lost(now) == 0.0, q.lost(now))
q, now = second_by_second(*[(6, 0)] * 6, *[(0, 0)] * 4)
note("four are", 35 < q.lost(now) < 45, q.lost(now))
q, now = second_by_second(*[(0, 0)] * 9)
note("nothing ever heard: no figure", q.lost(now) is None)
q, now = second_by_second(*[(24, 0)] * 8, *[(0, 0)] * 45, (24, 0))
note("back after three quarters of a minute: most was lost",
     q.lost(now) > 80, q.lost(now))
q = Q()
for i in range(20):
    q.add({"rx_mps": 24.0 if i < 12 else 1.0, "loss_pct": 0.0,
           "heard_ago": max(0.1, i - 11.0)}, float(i))
note("a radio on the ground that goes on talking is not the plane",
     q.lost(19.0) > 60, q.lost(19.0))


def metered(rate, seconds, lost=lambda t: False, arrives=lambda t: t,
            several=False):
    """{second: (percent, word)}, out of the figures of the real meters: of
    the one link, or of one of several. `rate` gives how many messages a
    second are sent, `lost` which never arrive and `arrives` when."""
    q, seq, health = Q(), multilink.SequenceCounter(), multilink.LinkHealth()
    sent, t, n = [], 0.0, 0
    while t < seconds:
        if not rate(t):
            t += 0.01
            continue
        if not lost(t):
            sent.append((arrives(t), n % 256))
        n, t = n + 1, t + 1.0 / rate(t)
    found, heard, was = {}, None, 0
    for second in range(1, seconds + 1):
        now, came = float(second), 0
        while sent and sent[0][0] <= now:
            at, number = sent.pop(0)
            came, heard = came + 1, at
            seq.count((1, 1), number, at)
            health.on_frame(at, (1, 1), number, True)
        gone, was = seq.lost - was, seq.lost
        health.tick(now)
        told = {"rx_mps": float(came), "heard_ago": heard and now - heard,
                "loss_pct": 100.0 * gone / max(1, came + gone)}
        if several:
            told.update(rx_mps=health.rx_mps, loss_pct=health.loss_pct)
        q.add(told, now)
        found[second] = (q.lost(now), q.word(True, told["heard_ago"], now)[0])
    return found


def held(begin, seconds, faster):
    """Arrives late: the link stands still, and then brings all of it."""
    return lambda t: t if t < begin else max(
        t, begin + seconds + (t - begin) / faster)


for several in (False, True):
    for hz, seconds, faster in ((24, 3.0, 3.0), (24, 4.0, 2.0),
                                (24, 2.9, 10.0), (22, 3.4, 5.0),
                                (51, 4.0, 3.0)):
        begin = 20.3
        full = begin + seconds + seconds / (faster - 1.0)
        told = metered(lambda t: hz, 45, arrives=held(begin, seconds, faster),
                       several=several)
        # In the first second it is back, that may be not to be seen yet.
        after = {s: v for s, v in told.items() if s >= math.ceil(full) + (
            6 if several else 1)}
        note("still for %.1f s, and then all of it comes (%d a second%s): "
             "nothing is lost, and it is Good" % (
                 seconds, hz, ", several links" if several else ""),
             {w for _, w in after.values()} == {"Good"},
             {s: v for s, v in after.items() if v[1] != "Good"})
    for pause in (3.0, 4.0):
        told = metered(lambda t: 0 if 20.3 < t < 20.3 + pause else 23, 40,
                       several=several)
        note("the plane itself says nothing for %.0f s: that is no loss (%s)"
             % (pause, several), {told[s][1] for s in range(26, 41)}
             == {"Good"}, [told[s] for s in range(24, 36)])
    told = metered(lambda t: 24, 45, lost=lambda t: 20.3 < t < 23.3,
                   several=several)
    note("three seconds of it lost: about 30 %% of ten (%s)" % several,
         24 < told[28][0] < 36 and told[28][1] == "Weak",
         [told[s] for s in range(22, 36)])
    for busy in (100, 40):
        told = metered(lambda t: busy if t < 27 else 22, 50,
                       lost=lambda t: 36.0 < t < 39.0, several=several)
        note("so also where %d a second came until ten seconds before (%s)"
             % (busy, several), 24 < told[45][0] < 36,
             [told[s] for s in range(38, 48)])
told = metered(lambda t: 51, 60, lost=lambda t: t > 10 and t % 10 < 3.0)
note("dead for 3 of every 10 s, by the real meter: not Good",
     all(told[s][1] == "Weak" and 20 < told[s][0] < 42
         for s in range(35, 61)), [told[s] for s in range(35, 61)])


def fly(screen, seconds, hz, now, loss=0.0, every=None):
    """Attitude and position coming at these rates, thinned out by loss.
    How often the aircraft was asked again meanwhile."""
    asked, step = 0, 0.05
    kept = {"attitude": 0.0, "position": 0.0}
    n = 0
    for i in range(int(seconds / step)):
        now += step
        for what, rate in zip(("attitude", "position"), hz):
            kept[what] += rate * step
            if kept[what] >= 1.0:
                kept[what] -= 1.0
                n += 1
                if n * 37 % 100 >= loss:        # spread out evenly
                    screen.heard(what, now)
        if i % 20 == 19 and screen.tick(now, lambda _span: loss):
            asked += 1
            if every:
                hz = every(asked) or hz
    return asked, now


S = ai_helper.ScreenData
screen = S()
note("4 and 2 Hz can be less", S.can_reduce((4.0, 2.0, False)))
note("1 and 1 cannot", not S.can_reduce((1.0, 1.0, False)))
note("nothing is asked for by itself, whatever the link is like",
     fly(screen, 30, (4, 2), 0.0, 40)[0] == 0 and not screen.reduced)
screen.ask(True, (4.0, 2.0, False), 100.0, lambda _span: 12.0)
note("once is enough if it arrives", fly(screen, 30, (1, 1), 100.0)[0] == 0
     and screen.taken is True, screen.taken)
screen.ask(False, (4.0, 2.0, False), 200.0, lambda _span: 1.0)
note("and back the same", fly(screen, 30, (4, 2), 200.0)[0] == 0
     and screen.taken is True and not screen.reduced)
screen = S()
screen.ask(True, (4.0, 2.0, False), 100.0, lambda _span: 30.0)
asked, now = fly(screen, 60, (4, 2), 100.0, 30.0,
                 lambda n: (1, 1) if n == 2 else None)
note("lost twice, it is asked for twice more, and then no more",
     asked == 2 and screen.taken is True, asked)
screen = S()
screen.ask(True, (4.0, 2.0, False), 100.0, lambda _span: 0.0)
asked, now = fly(screen, 90, (1, 2), 100.0)
note("half of it is not it, and it is not asked for for ever",
     asked == S.TRIES - 1 and screen.taken is False, asked)
screen = S()
screen.ask(True, (4.0, 2.0, False), 100.0, lambda _span: None)
asked, now = fly(screen, 40, (0, 0), 100.0)
note("with nothing heard at all nothing is said of it",
     asked == 0 and screen.taken is None)



class Air:
    """A plane that sends both at these rates, and 14 other messages a
    second, over a radio with breaks; the meter as it is, which counts no
    break of a hundred messages or more; and the pilot's button."""

    def __init__(self, hz=(4.0, 2.0), full=False):
        self.screen, self.hz, self.full = S(), hz, full
        self.quality, self.gap, self.told = Q(), 0.0, [0.0, 0.0]
        self.heard = 0.0
        self.now, self.kept = 0.0, [0.0, 0.0]
        self.asked = []                 # when, by itself
        self.said = []                  # (when, taken) as it changes
        self.arrives = lambda t: True
        self.still = lambda t: False    # nothing is lost, it comes later
        self.rates = (4.0, 2.0)         # those in Settings
        self.held = []

    def lost(self, span):
        return self.quality.lost(self.now, span, late=True)

    def run(self, seconds, on_ask=None):
        for i in range(int(seconds * 20)):
            self.now = round(self.now + 0.05, 2)
            some, these = (sum(self.hz) + 14.0) * 0.05, []
            for k, what in enumerate(("attitude", "position")):
                self.kept[k] += self.hz[k] * 0.05
                if self.kept[k] >= 1.0 - 1e-9:
                    self.kept[k] -= 1.0
                    these.append(what)
            if self.arrives(self.now):
                self.held.append((some, these))
            else:
                self.gap += some
            # Held back, it comes three times as fast as usual.
            for _ in range(0 if self.still(self.now) else 3):
                if self.held:
                    some, these = self.held.pop(0)
                    self.told[0] += some
                    self.told[1] += self.gap if self.gap < 100.0 else 0.0
                    self.gap, self.heard = 0.0, self.now
                    for what in these:
                        self.screen.heard(what, self.now)
            if i % 20 == 19:
                came, lost = self.told
                self.told = [0.0, 0.0]
                self.quality.add({
                    "rx_mps": came, "heard_ago": self.now - self.heard,
                    "loss_pct": 100.0 * lost / (came + lost) if came else 0.0
                    }, self.now)
                if self.screen.tick(self.now, self.lost):
                    self.asked.append(self.now)
                    if on_ask and self.arrives(self.now):
                        on_ask()
                if not self.said or self.said[-1][1] != self.screen.taken:
                    self.said.append((self.now, self.screen.taken))
        return self

    def press(self, reduced, arrives=False, hz=(1.0, 1.0)):
        self.screen.ask(reduced, self.rates + (self.full,), self.now,
                        self.lost)
        self.said = []
        if arrives:
            self.hz = hz
        return self


for before, silent in ((1.0, 8.0), (4.0, 8.0), (0.5, 20.0), (5.5, 5.0)):
    air = Air().run(20)
    air.press(True)                     # lost on the way
    begins = air.now + before
    air.arrives = lambda t: not begins < t < begins + silent

    def obeys():
        air.hz = (1.0, 1.0)
    air.run(60, obeys)
    note("lost, and %.0f s of silence after %.1f s: asked again, and called "
         "done only then" % (silent, before), air.asked
         and air.screen.taken is True
         and not any(t is True and when < air.asked[-1]
                     for when, t in air.said), (air.asked, air.said))
air = Air().run(20)
for reduced, hz in ((True, (1.0, 1.0)), (False, (4.0, 2.0))):
    air.arrives = lambda t: True
    air.press(reduced, True, hz).run(20)
    start = air.now
    air.said = []
    air.arrives = lambda t: (t - start) % 40.0 > 12.0
    air.run(160)
    note("the plane does as asked, and four breaks of 12 s: it stays so (%s)"
         % reduced, [t for _, t in air.said] == [True], air.said)
for seconds, apart, normal in ((9.0, 15.0, (4.0, 2.0)),
                               (11.0, 17.0, (4.0, 2.0)),
                               (6.0, 9.0, (2.0, 2.0))):
    for reduced, hz in ((True, (1.0, 1.0)), (False, normal)):
        air = Air(normal).run(20)
        air.rates = normal
        air.press(True, True).run(30)
        if not reduced:
            air.press(False, True, hz).run(30)
        start = air.now
        air.said = []
        air.still = lambda t: 5.0 < t - start and (
            (t - start - 5.0) % apart < seconds and t - start < 5 + 4 * apart)
        air.run(120)
        note("a link that stands still for %.0f s again and again, and loses "
             "nothing: no word of it (%s)" % (seconds, reduced),
             [t for _, t in air.said] == [True], air.said)
import random
for seed in range(4):
    dice, air = random.Random(seed), Air().run(20)
    lost_until = [0.0]

    def bursts(t):
        if t > lost_until[0] + 0.4 and dice.random() < 0.05:
            lost_until[0] = t + dice.uniform(0.3, 2.0)
        return t > lost_until[0]
    for reduced, hz in ((True, (1.0, 1.0)), (False, (4.0, 2.0))):
        air.arrives = lambda t: True
        air.press(reduced, True, hz).run(15)
        air.said, air.arrives = [], bursts
        air.run(150)
        note("a radio that loses in bursts, %d %s: no word of it" % (
            seed, reduced), [t for _, t in air.said] == [True], air.said)
    for part in (0.3, 0.6):
        for obeyed_after in (1, 3):
            air = Air().run(20)
            air.arrives = lambda t: dice.random() >= part
            air.press(True)

            def when():
                if len(air.asked) >= obeyed_after - 1:
                    air.hz = (1.0, 1.0)
            when()
            air.run(150, when)
            does = air.hz == (1.0, 1.0)     # or every request was lost
            note("%.0f %% lost, the plane does it at time %d (%d): asked so "
                 "often, and said as it is" % (100 * part, obeyed_after,
                                               seed),
                 obeyed_after - 1 <= len(air.asked) < S.TRIES
                 and [t for _, t in air.said] == [None, does],
                 (air.asked, air.said))
air = Air().run(20)
air.press(True, True).run(20)
air.hz = (4.0, 2.0)
air.run(15)
note("the plane sends all of it again: that is seen still",
     air.screen.taken is False, air.said)
air = Air((16.0, 10.0), full=True).run(30).press(True)
rate = air.screen._normal
note("with full telemetry the rates are those that come",
     abs(rate["attitude"] - 16) < 1 and abs(rate["position"] - 10) < 1, rate)
for wait in (3, 4, 5, 7):
    air = Air((4.0, 4.0), full=True).run(wait)
    rate = air.press(True, True).screen._normal
    air.run(40)
    note("pressed %d s after connecting: the rates are right, and it is seen "
         "that it is done" % wait, rate and all(
             3.0 < r < 5.5 for r in rate.values()) and air.asked == []
         and [t for _, t in air.said] == [None, True],
         (rate, air.asked, air.said))
air.screen.reset()
air.screen.heard("attitude", 1000.0)
note("a link closed: what came over it does not count for the next",
     len(air.screen._at["attitude"]) == 1)
for reduced in (True, False):
    air = Air((1.0, 1.0), full=True).run(20)
    if not reduced:
        air.press(True).run(30)
        air.asked = []
    air.press(reduced).run(60)
    note("once a second as it is: asked for three times in all, and then it "
         "is said that it cannot be seen", len(air.asked) == 2
         and air.screen.unseen and air.screen.taken is None,
         (air.asked, air.screen.unseen))
air.press(True)
note("and pressed again it begins again", not air.screen.unseen)
air = Air().run(20).press(True, True).run(20)
air.asked, air.hz = [], (4.0, 0.0)
air.press(False).run(200)
note("one of the two never comes: it is not waited for without end",
     air.screen.unseen and len(air.asked) == S.TRIES - 1,
     (air.asked, air.screen.taken))
air.hz = (4.0, 2.0)
air.run(40)
note("and once it does come, it is seen", air.screen.taken is True
     and not air.screen.unseen, air.said)
air = Air((1.0, 1.0), full=True).run(20)
air.arrives = lambda t: False
air.press(True).run(60)
note("but not while nothing is heard", air.asked == []
     and not air.screen.unseen, air.asked)

contacts = [{"lat": 40.7, "lon": 30.1, "alt_baro": 10000, "flight": "ONE"},
            {"lat": 40.66, "lon": 30.2, "alt_baro": "ground", "flight": "",
             "hex": "4b1234"},
            {"lat": 41.6, "lon": 30.1, "alt_baro": 3000, "flight": "FAR"}]
near = ai_helper.nearby(contacts, 40.66, 30.105, 1200.0)
note("the nearest comes first, one too far away not at all",
     [n[2] for n in near] == ["ONE", "4b1234"], near)
note("4.5 km north, 1850 m higher", abs(near[0][0] - 4.47) < 0.1
     and near[0][1] == "N" and abs(near[0][3] - 1848) < 1, near[0])
for qnh, amsl in ((995.0, 1250.0), (1013.25, 1250.0), (1030.0, 1250.0),
                  (1030.0, 30.0)):
    # What the transponder of an aircraft right beside the plane sends.
    press = qnh * (1 - 0.0065 * amsl / 288.15) ** 5.255
    feet = 145366.45 * (1 - (press / 1013.25) ** 0.190284)
    height = ai_helper.pressure_height(amsl, qnh)
    note("QNH %.0f, %.0f m: one beside the plane is at its height"
         % (qnh, amsl), abs(feet * 0.3048 - height) < 8.0,
         (feet * 0.3048, height))
note("no pressure known: the height is not either",
     ai_helper.pressure_height(1250.0, None) is None
     and ai_helper.nearby(contacts, 40.66, 30.105, None)[0][3] is None)
note("8 km east, its height not known", abs(near[1][0] - 8.0) < 0.1
     and near[1][1] == "E" and near[1][3] is None, near[1])

worker = adsb_provider.AdsbWorker()
at = (40.66, 30.105, 20.0)
note("ADS-B off is off", worker.state(*at) == "off")
worker._enabled, worker._enabled_at = True, time.monotonic()
note("on, and no answer yet: not 'none'", worker.state(*at) == "silent")
worker._answered_at, worker._answered_for = time.monotonic(), (40.6, 30.0)
note("answered: on", worker.state(*at) == "on")
worker._answered_for = (52.5, 13.4)
note("asked about Berlin it knows nothing of here",
     worker.state(*at) == "elsewhere")
worker._answered_for = (40.6, 30.0)
worker._answered_at = worker._enabled_at = time.monotonic() - 60.0
note("a minute without an answer: not 'none' either",
     worker.state(*at) == "silent")


print("")
print("4. the real window and a scripted aircraft")
settings = {}
app_paths.load_settings = app_main.load_settings = lambda: dict(settings)
app_paths.save_setting = app_main.save_setting = settings.__setitem__
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: None
app = QApplication.instance() or QApplication(sys.argv)
# Not the pilot's own key.
claude_online._windows_read = claude_online._mac_read = lambda _name: ""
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


ATT, POS = M.MAVLINK_MSG_ID_ATTITUDE, M.MAVLINK_MSG_ID_GLOBAL_POSITION_INT


def rates(plane):
    """What it was asked for since: [(message, microseconds)]."""
    return [(int(m.param1), int(m.param2)) for m in plane.sent("COMMAND_LONG")
            if m.command == M.MAV_CMD_SET_MESSAGE_INTERVAL]


plane = Plane()
mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
w.on_connect_requested("tcp:127.0.0.1:1")
spin(5.0, lambda: "FENCE_TYPE" in w.link._fence_params)
plane.report()
spin(5.0, lambda: w.link._vehicle_mode)
spin(0.3)

before = len(plane.heard)
w.connection_panel.helper_btn.click()
window = w._helper_window
note("the button opens the window",
     window is not None and window.isVisible())
note("beside the others, not in their way", not window.isModal())
bar = window.findChild(QScrollArea).verticalScrollBar()
note("a long list of commands has the scroll bar of the other windows",
     bar.sizeHint().width() == 9, bar.sizeHint())
for i in range(12):                     # a poor link, for twelve seconds
    w.on_link_stats({"rx_bps": 900.0, "tx_bps": 50.0, "rx_mps": 30.0,
                     "loss_pct": 20.0, "silent_s": 0.0})
    spin(0.02)
window.refresh()
note("a poor link is called weak", window.word.text() == "Weak",
     window.word.text())
note("and less screen data is offered, with what it is good for",
     window.reduce_btn.isEnabled() and not window.normal_btn.isEnabled()
     and "does not help against a weak signal" in window.advice.text(),
     window.advice.text())
spin(1.2)


def helpers_doing(sent):
    """Commands beside those that go out by themselves all the time."""
    return [m.to_dict() for m in sent
            if m.get_type() not in ("HEARTBEAT", "PARAM_REQUEST_READ")
            and getattr(m, "command", None) not in (
                M.MAV_CMD_GET_HOME_POSITION, M.MAV_CMD_REQUEST_MESSAGE)]


note("opened, looked at and offering, it has sent nothing",
     not helpers_doing(plane.heard[before:]),
     helpers_doing(plane.heard[before:]))

before = len(plane.heard)
window.reduce_btn.click()
spin(2.0, lambda: len(rates(plane)) and rates(plane)[-1][0] == POS)
new = plane.heard[before:]
note("pressed: attitude and position at 1 Hz, and nothing more",
     [(int(m["param1"]), int(m["param2"])) for m in helpers_doing(new)]
     == [(ATT, 1000000), (POS, 1000000)], helpers_doing(new))
note("the rates in Settings are what they were",
     app_main.TelemetryRatesDialog.current() == (4.0, 2.0, False)
     and not any(k.startswith("telemetry") for k in settings))
note("it is not called done before the aircraft does it",
     "Asked the plane" in window.advice.text(), window.advice.text())
note("the way back is there", window.normal_btn.isEnabled())
note("a link opened again would ask for the same",
     (w.link._attitude_hz, w.link._position_hz) == (1.0, 1.0))
before = len(plane.heard)
window.normal_btn.click()
spin(2.0, lambda: len(rates(plane)) and rates(plane)[-1] == (POS, 500000))
note("Back to normal: the rates of Settings, and nothing more",
     [(int(m["param1"]), int(m["param2"]))
      for m in helpers_doing(plane.heard[before:])]
     == [(ATT, 250000), (POS, 500000)], helpers_doing(plane.heard[before:]))

settings["telemetry_full"] = True
w.link._full_telemetry = True
before = len(rates(plane))
w.on_helper_screen_data(True)           # what its button does
spin(2.0, lambda: len(rates(plane)) > before + 5)
spin(0.3)
asked = dict(rates(plane)[before:])
note("from full telemetry it is the lean set at 1 Hz",
     asked.get(ATT) == 1000000 and asked.get(POS) == 1000000
     and asked.get(M.MAVLINK_MSG_ID_RAW_IMU) == -1, len(asked))
before = len(rates(plane))
w.on_helper_screen_data(False)
spin(2.0, lambda: len(rates(plane)) >= before + len(asked))
note("and back it is all of it again",
     set(dict(rates(plane)[before:]).values()) == {0}
     and set(dict(rates(plane)[before:])) == set(asked))
settings["telemetry_full"] = False
w.link.set_stream_rates(4.0, 2.0, False)
spin(0.3)
w._tell_helper("ask_screen_data", True, (4.0, 2.0, False))
w._tell_helper("settings_taken")
note("OK in Settings ends it: those rates are asked for then",
     not w._helper.screen.reduced)

one, two = Plane(), Plane()
pair = mavlink_link.MavlinkLink("tcp:127.0.0.1:1")
pair._multi, pair.master = True, one
pair._links = [types.SimpleNamespace(conn=c) for c in (one, two, None)]
pair.ask_screen_data(1.0, 1.0, False)
note("two links open: both are asked, one that is down is not in the way",
     rates(one) == rates(two) == [(ATT, 1000000), (POS, 1000000)]
     and pair.master is one, (rates(one), rates(two)))


def order(title):
    return next((o for o in w._helper.log.orders if o.title == title), None)


w.link.set_mode("RTL")
spin(3.0, lambda: order("Mode RTL") and order("Mode RTL").state == OK)
note("a mode, by way of the real link",
     order("Mode RTL") and order("Mode RTL").state == OK)
spin(0.3)               # the link has noted that mode too: no hand is as fast
w.link.change_altitude(120.0)
spin(3.0, lambda: order("Altitude 120 m") and order("Altitude 120 m").state
     != WAIT)
note("an altitude, by its answer",
     order("Altitude 120 m") and order("Altitude 120 m").state == OK,
     order("Altitude 120 m") and order("Altitude 120 m").said)
plane.lose_next["MISSION_ITEM"] = 1
w.link.change_altitude(130.0)
spin(1.0)
note("lost on the way it is waited for",
     order("Altitude 130 m") and order("Altitude 130 m").state == WAIT)
plane.report()                          # heard since, and not a word of it
spin(8.0, lambda: order("Altitude 130 m").state != WAIT)
note("and then it is not confirmed",
     order("Altitude 130 m").state == WARN, order("Altitude 130 m").said)
window.refresh()
note("the window says all three",
     all(t in window.orders.text() for t in
         ("Mode RTL", "Altitude 120 m", "Altitude 130 m",
          "Confirmed by the plane", "No answer heard")))
w.link.set_mode("GUIDED")
spin(4.0, lambda: order("Mode GUIDED").state == OK)
heading = [lambda: w.link.position_update.emit(40.66, 30.105, 100.0, 0.0),
           lambda: w.link.nav_target_update.emit(20.0, 3000.0)]
[f() for f in heading]
plane.lose_next["COMMAND_INT"] = 9
w.link.fly_to(40.6690, 30.1050, 90.0)
[f() for f in heading * 3]
note("a fly-to without an answer waits, the old target proves nothing",
     order("Fly to a point, 90 m").state == WAIT,
     order("Fly to a point, 90 m").said)
heading[1] = lambda: w.link.nav_target_update.emit(0.0, 1001.0)
[f() for f in heading * 2]
note("and is seen to be obeyed by where the aircraft says it goes",
     order("Fly to a point, 90 m").said == "Confirmed by the plane",
     order("Fly to a point, 90 m").said)
plane.lose_next.pop("COMMAND_INT", None)

line = w.command_label._full
broken = w._helper.log.hear
w._helper.log.hear = None               # a fault in the helper
w.on_command_feedback("Requested mode change: LOITER")
note("a fault in it does not reach the message line",
     w.command_label._full == "Requested mode change: LOITER"
     and line != w.command_label._full)
window.refresh()
note("and is not hidden", "had a fault" in window.advice.text(),
     window.advice.text())
w._helper.log.hear, w._helper.fault = broken, ""

w._helper.screen.ask(True, (4.0, 2.0, False), time.monotonic(),
                     lambda _span: 10.0)
w.on_disconnect_requested()
window.refresh()
note("Disconnect: nothing of the old link is left standing",
     window.word.text() == "Not connected" and not w._helper.screen.reduced
     and all(v.text() == "--" for v in window.values)
     and not window.reduce_btn.isEnabled()
     and not window.normal_btn.isEnabled(),
     [window.word.text()] + [v.text() for v in window.values])
w.on_helper_screen_data(True)
note("and without one there is nobody to ask",
     w.link is None and not w._helper.screen.reduced)
window.close()
note("closed, it is not drawn any more", not window._timer.isActive())
w.connection_panel.helper_btn.click()
note("and opens again, the commands still there",
     window.isVisible() and "Mode RTL" in window.orders.text())

with open(os.path.join(ROOT, "ai_helper.py"), encoding="utf-8") as f:
    tree = ast.parse(f.read())
imported = {a.name.split(".")[0] for n in ast.walk(tree)
            if isinstance(n, ast.Import) for a in n.names}
imported |= {n.module.split(".")[0] for n in ast.walk(tree)
             if isinstance(n, ast.ImportFrom)}
note("the helper's file has no way to the aircraft, nor to the internet but "
     "by Claude's and the weather's",
     imported == {"html", "math", "re", "time", "traceback", "collections",
                  "PySide6", "claude_online", "claude_windows", "conditions",
                  "conditions_windows", "reach", "reach_windows", "ready",
                  "ready_windows"},
     sorted(imported))
hooks = [n for c in ast.walk(ast.parse(main_source))
         if isinstance(c, ast.ClassDef) and c.name == "MainWindow"
         for n in c.body if isinstance(n, ast.FunctionDef)
         and ("helper" in n.name or n.name == "_ask_screen_data")]
reached = {n.func.attr for h in hooks for n in ast.walk(h)
           if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
           and ast.unparse(n.func.value) in ("self.link", "link")}
note("and for it the main window asks the link five things only: none of them "
     "changes anything but how often it is told",
     len(hooks) >= 8 and reached == {"heard_ago", "ask_screen_data",
                                     "ask_settings", "read_fence_state",
                                     "simulated"},
     sorted(reached))


# ---- a low screen: 1080 lines at 175 % leave 539
import claude_windows

real = claude_windows.free_height
for module in (ai_helper, claude_windows):
    module.free_height = lambda _window: 539
import claude_online


class Nothing:
    lasting, locked = True, False

    def read(self):
        return ""

    def where(self):
        return "Nowhere."


class Mute:
    problem = ""

    def say(self, _text):
        pass

    def shut(self):
        pass


def ends(window, text):
    """Whether a button can be seen: at once, and once it is scrolled to."""
    made = next(b for b in window.findChildren(QPushButton)
                if b.text() == text)
    page = window.findChild(claude_windows.Page)

    def seen():
        at = made.mapTo(page.viewport(), made.rect().bottomRight())
        return page.viewport().rect().contains(at)
    first = seen()
    page.ensureWidgetVisible(made)
    spin(0.05)
    return first, seen()


def opened():
    kept = {}
    made = ai_helper.HelperWindow(
        ai_helper.Helper(), lambda: {
            "connected": False, "heard_ago": None, "rates": (4.0, 2.0, False),
            "adsb": "off", "lat": None, "lon": None, "amsl": None,
            "last": None}, None,
        claude_online.Claude(lambda: kept, kept.__setitem__, Nothing()),
        Mute(), app_main.NumberBox)
    made.show()
    spin(0.1)
    return made


low = opened()
note("a low screen: the window is no higher than it", low.height() == 539
     and low.minimumHeight() == 539, (low.height(), low.minimumHeight()))
note("and Claude's buttons can be reached, by scrolling",
     ends(low, "Flight report") == (False, True))
low.claude.open_set_up()
spin(0.1)
def wheel(window, x, y, notches):
    for _ in range(notches):
        QTest.wheelEvent(window.windowHandle(), QPointF(x, y), QPoint(0, -120))
        spin()


setting, page = low.claude._set_up, low.claude._set_up.page
box = setting.model
index, page_top = box.currentIndex(), page.verticalScrollBar()
page_top.setValue(0)
spin()
middle = box.mapTo(setting, box.rect().center())
wheel(setting, middle.x(), middle.y(), 3)
note("the wheel moves the page, not the box that slides under it",
     box.currentIndex() == index and page_top.value() > 0,
     (box.currentText(), page_top.value(), page_top.maximum()))
note("Set up the same", low.claude._set_up.height() == 539
     and ends(low.claude._set_up, "OK")[1], low.claude._set_up.height())
low.claude._set_up.close()
low.shut()
for module in (ai_helper, claude_windows):
    module.free_height = lambda _window: 1000
low = opened()
page = low.findChild(claude_windows.Page)
note("on any other there is nothing to scroll, and it is as high as drawn",
     (low.width(), low.height()) == (440, 750)
     and page.verticalScrollBar().maximum() == 0
     and not page.verticalScrollBar().isVisible()
     and page.widget().size() == low.size()
     and ends(low, "Flight report") == (True, True))
# Beside a scroll bar there is less room, and some text needs a line more
# there. The bar then held itself, and the buttons were cut off (the Mac,
# 2027-01-01). So with a text of every length, as other letters make it.
needed, cut = 0, []
for length in range(0, 80, 2):
    Nothing.where = lambda _self, more=length: "Nowhere. " + "x" * more
    low.claude._set_up = None
    low.claude.open_set_up()
    spin(0.02)
    setting = low.claude._set_up
    inside, bar = setting.page, setting.page.verticalScrollBar()
    needed += inside._need(440 - bar.sizeHint().width()) > inside._need(440)
    if bar.maximum() > 0 or inside.widget().size() != setting.size():
        cut.append((length, setting.height(), bar.maximum()))
    setting.close()
note("nor in Set up, where a bar would need more room than there is",
     needed > 0 and not cut, (needed, cut))
low.resize(440, 100)
spin(0.1)
note("and is not made lower than what is in it",
     low.height() == low.minimumHeight() > 600
     and page.verticalScrollBar().maximum() == 0, low.height())
low.shut()
for module in (ai_helper, claude_windows):
    module.free_height = real


print("")
print("5. AI Helper stands left of Find, and has moved nothing")
w.resize(1536, 816)
w.show()
panel = w.connection_panel
row = [panel.find_btn, panel.telemetry_btn, panel.update_btn,
       panel.connect_btn, panel.disconnect_btn]
for protocol in ("TCP", "Serial"):
    panel.protocol_combo.setCurrentText(protocol)
    for text in ("Check for Updates", "Checking..."):
        panel.set_update_state(text)
        spin(0.1)
        helper, find = panel.helper_btn.geometry(), panel.find_btn.geometry()
        note("%s, %s: beside Find, on its line" % (protocol, text),
             helper.right() == find.x() - 4 and helper.y() == find.y()
             and helper.height() == find.height() and helper.x() > 0,
             (helper.getRect(), find.getRect()))
        without = [b.geometry().getRect() for b in row]
        panel.helper_btn.hide()
        panel.layout().invalidate()
        panel.layout().activate()
        spin(0.05)
        note("the row is the same without it",
             [b.geometry().getRect() for b in row] == without)
        panel.helper_btn.show()
note("the Tab key goes the way it did",
     panel.helper_btn.focusPolicy() == Qt.FocusPolicy.NoFocus)
note("Enter in its window presses nothing",
     not any(b.autoDefault() or b.isDefault()
             for b in window.findChildren(QPushButton)))
w.close()
note("closing MavGCS closes the window too", not window.isVisible())

print("")
print("FAILED: %s" % fails if fails else "all passed")
sys.stdout.flush()
if sys.platform == "win32":
    # As in test_waypoint_drag: os._exit has Windows unload the browser in the
    # window as it runs, and now and then that was a crash after "all passed".
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(
        ctypes.c_void_p(-1), 1 if fails else 0)
os._exit(1 if fails else 0)
