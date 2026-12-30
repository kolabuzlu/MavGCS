"""The AI Helper: a window that looks on.

It shows how good the link is, what became of every order given, and the
aircraft nearby. It gives no orders. Nothing in this file knows the link to
the aircraft: the main window tells it what is said there, and the one thing
it can ask the main window for is less screen data, or normal screen data
again, when the pilot presses that button (the user's rules, 2026-12-30).

Claude has a panel here, and is off until the pilot switches it on: see
claude_windows.py for what it shows and claude_online.py for what it is told.

An order counts as confirmed only when the aircraft has said so: by its
answer or, when that was lost on the way, by what it says of itself (its
mode, armed or not, the place it flies to). What the main window's message
line says about an order is read here, as it stands; tests/test_ai_helper.py
fails when a message there is changed or added and this file does not know
it.
"""

import html
import math
import re
import time
import traceback
from collections import deque

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QVBoxLayout)

from claude_online import FlightLog
from claude_windows import ClaudePanel, panel

WAIT, OK, WARN, BAD = "wait", "ok", "warn", "bad"

CONFIRMED = "Confirmed by the plane"
UNCONFIRMED = "Not confirmed by the plane"
NOT_HEARD = "No answer heard. See whether the plane does it."
NOT_IN_AUTO = "The plane has not gone to AUTO. Press AUTO."
REFUSED = "Refused by the plane"
REPLACED = "Replaced by a newer press"

# An order going out: what the message line says, which kind of order it is,
# what it is called here, and how many seconds until it counts as not
# confirmed. The link itself gives up sooner on most, and says so.
ORDERS = [(re.compile(p), kind, title, wait) for p, kind, title, wait in (
    (r"Requested mode change: (.+)$", "mode", "Mode {0}", 15),
    (r"Requested (ARM|DISARM)( \(forced\))?$", "arm", "{0}{1}", 10),
    (r"Requested speed change: (.+)$", "speed", "Speed {0}", 10),
    (r"Requested altitude change: (\S+) m relative$", "altitude",
     "Altitude {0} m", 10),
    (r"Requested loiter radius: (\S+) m$", "radius", "Loiter radius {0} m",
     10),
    (r"Sent fly-to: (?P<lat>\S+), (?P<lon>\S+) @ (\S+) m \(relative\)$",
     "goto", "Fly to a point, {2} m", 15),
    (r"Requested waypoint (\d+)$", "act", "Fly to waypoint {0}", 15),
    (r"Requested preflight calibration", "calibration",
     "Preflight calibration", 15),
    (r"Home change requested: (?P<where>.*)", "home", "Move home", 20),
    (r"Uploading (\d+)-waypoint mission\.\.\.$", "mission",
     "Start Mission ({0} waypoints)", 300),
    (r"Updating (\d+)-waypoint mission\.\.\.$", "mission",
     "Update mission ({0} waypoints)", 300),
    (r"Clearing mission\.\.\.$", "clear", "Clear mission", 60),
    (r"Switching to LOITER, then clearing mission\.\.\.$", "clear",
     "Clear mission", 60),
    (r"Uploading (\d+)-corner fence\.\.\.$", "fence",
     "Geofence ({0} corners)", 300),
    (r"Checking the geofence on the aircraft\.\.\.$", "switch",
     "Geofence ON", 60),
    (r"Reading the aircraft's fence settings first\.\.\.$", "switch",
     "Geofence ON", 30),
    (r"Fence (ON|OFF) requested", "switch", "Geofence {0}", 30),
    (r"Terrain following: asked for (\S+)$", "terrain",
     "Terrain following {0}", 30),
    (r"Writing (\d+) parameters?\.\.\.$", "write", "Write {0} parameters",
     300),
    (r"Reading parameters from the vehicle\.\.\.$", "params",
     "Read parameters", 120),
    (r"Reading the mission and the geofence from the aircraft\.\.\.$", "plan",
     "Read mission and geofence", 25),
)]

# How an order ended: what the message line says, the kind, how it went, what
# is said of it here, and what to call it if no order of that kind is waiting
# (None: then it is about nothing that is shown here).
ENDS = [(re.compile(p), kind, state, said, title)
        for p, kind, state, said, title in (
    (r"Mode change to (.+) was not acknowledged", "mode", WARN,
     UNCONFIRMED + ". Press it again.", None),
    (r"Mode changed to (.+) - not repeating (.+)$", "mode", WARN,
     "The plane went to {0} instead", None),
    (r"The aircraft refused (\S+) \(", "mode", BAD, REFUSED, None),
    (r"The aircraft has not gone to AUTO", "mode", WARN,
     NOT_IN_AUTO, "Mode AUTO"),
    (r"AUTO not started \((.+)\)", "mode", WARN,
     "Not started ({0}). Press AUTO to fly the mission.", "Mode AUTO"),
    (r"The aircraft refused the new speed", "speed", BAD, REFUSED, None),
    (r"Requested altitude change: (\S+) m relative - (.+) does not use it$",
     "altitude", WARN, "{1} does not use it", "Altitude {0} m"),
    (r"No answer to the altitude change", "altitude", WARN, NOT_HEARD,
     None),
    (r"No answer to the fly-to", "goto", WARN, NOT_HEARD, None),
    (r"ACT waypoint (\d+): confirmed by the aircraft", "act", OK, CONFIRMED,
     None),
    (r"The aircraft went on to waypoint (\d+) - not repeating", "act", WARN,
     "The plane went on to waypoint {0}", None),
    (r"Leaving AUTO - not repeating waypoint", "act", WARN,
     "Stopped: leaving AUTO", None),
    (r"A mission is being sent - not repeating waypoint", "act", WARN,
     "Stopped: a mission is being sent", None),
    (r"Waypoint (\d+) was not confirmed", "act", WARN,
     UNCONFIRMED + ". Press ACT again.", None),
    (r"Home change accepted$", "home", OK, CONFIRMED, None),
    (r"Home change refused", "home", BAD, REFUSED, None),
    (r"No reply to the home change", "home", WARN, UNCONFIRMED, None),
    (r"The aircraft took the new home but has not said where", "home", WARN,
     "Taken, but the plane has not said where home is", "Move home"),
    (r"Mission uploaded \(\d+ waypoints\), mode not changed \((.+?)\)",
     "mission", OK, "On the plane. Mode not changed ({0}).",
     "Start Mission"),
    (r"Mission uploaded, AUTO not started \(RTL\)", "mission", WARN,
     "On the plane. AUTO not started (RTL).", "Start Mission"),
    (r"Mission uploaded \(\d+ waypoints\)( - starting AUTO)?$", "mission", OK,
     "On the plane", "Start Mission"),
    (r"Mission updated \(\d+ waypoints\) - the aircraft lost its place",
     "mission", WARN,
     "On the plane. It lost its place: AUTO begins at waypoint 1.",
     "Update mission"),
    (r"Mission updated \(\d+ waypoints\)( - continuing on the current leg)?$",
     "mission", OK, "On the plane", "Update mission"),
    (r"Mission not confirmed", "mission", WARN,
     "Not confirmed. The plane MAY have it. Send it again.", "Mission"),
    (r"Mission upload timed out", "mission", BAD,
     "No reply from the plane. Send it again.", "Mission"),
    (r"Mission upload failed: (.+)$", "mission", BAD, REFUSED + " ({0})",
     "Mission"),
    (r"Cleared onboard mission", "clear", OK, CONFIRMED, "Clear mission"),
    (r"The aircraft did not clear its mission", "clear", BAD,
     "The plane still has its mission. Hold Clear again.", "Clear mission"),
    (r"No answer to the clear", "clear", WARN,
     "Not confirmed. The plane may still have it. Hold Clear again.",
     "Clear mission"),
    (r"Fence uploaded", "fence", OK, "On the plane", "Geofence"),
    (r"Fence refused by the aircraft \((.+?)\)", "fence", BAD,
     REFUSED + " ({0})", "Geofence"),
    (r"Fence upload failed - no reply", "fence", BAD,
     "No reply from the plane. Send it again.", "Geofence"),
    (r"FENCE_ENABLE is 0, but the aircraft says a fence is still ON",
     "switch", WARN, "The plane says a fence is still ON", None),
    (r"The aircraft did not confirm the fence setting", "switch", WARN,
     "Not confirmed. Do not rely on the fence.", "Geofence"),
    (r"The aircraft did not confirm the polygon fence", "switch", WARN,
     "Not confirmed. Do not rely on the fence.", "Geofence ON"),
    (r"The geofence was NOT switched on", "switch", BAD,
     "NOT switched on. Press Done again.", "Geofence ON"),
    (r"The aircraft has another geofence", "switch", WARN,
     "NOT switched on. The plane has another geofence.", "Geofence ON"),
    (r"The aircraft has no fence points any more", "switch", WARN,
     "NOT switched on. The plane has no fence points.", "Geofence ON"),
    (r"Fence points removed from the aircraft - geofence OFF", "points", OK,
     CONFIRMED, "Remove geofence points"),
    (r"Fence points removed from the aircraft - but", "points", WARN,
     "Removed, but the plane says a fence is still ON",
     "Remove geofence points"),
    (r"The aircraft still has its fence points", "points", BAD,
     "The plane still has them. Hold Clear again.",
     "Remove geofence points"),
    (r"No answer about the fence points", "points", WARN,
     "Not confirmed. The plane may still have them. Hold Clear again.",
     "Remove geofence points"),
    (r"The aircraft did not confirm the fence is off", "points", WARN,
     "Not removed. Hold Clear again.", "Remove geofence points"),
    (r"The link broke before the fence points were removed", "points", WARN,
     "Not removed: the link broke. Hold Clear again.",
     "Remove geofence points"),
    (r"Terrain following: the aircraft never confirmed", "terrain", WARN,
     UNCONFIRMED + ". Press it again.", None),
    (r"Parameters: (.+)$", "write", None, "{0}", "Write parameters"),
    (r"Read (\d+) parameters$", "params", OK, "{0} read", None),
    (r"Read (\d+) of (\d+) parameters - (\d+) never arrived", "params", WARN,
     "{0} of {1} read, {2} never arrived", None),
    (r"The vehicle did not answer - no parameters were read", "params", BAD,
     "No answer from the plane", None),
    (r"Could not ask for parameters", "params", BAD, "Not sent", None),
    (r"(?:Armed - s|S)topped reading parameters at (\d+)", "params", WARN,
     "Stopped at {0}", None),
    (r"Read from the aircraft: (.+)$", "plan", OK, "On the map", None),
    (r"No answer about the mission", "plan", WARN,
     "No answer from the plane. Press Read again.", None),
    (r"The .+ on the aircraft was changed by somebody during the read",
     "plan", WARN, "Changed during the read. Press Read again.", None),
    (r"The link broke during the read", "plan", WARN,
     "The link broke. Press Read again when it is back.", None),
    (r"The mission on the map was changed during the read", "plan", WARN,
     "Changed during the read. Press Read again.", None),
    (r"Not confirmed that the aircraft keeps the ordered height", "height",
     WARN, "Not confirmed. See whether the plane keeps it.",
     "Ordered height"),
    (r"Not confirmed that the aircraft flies to the new place of waypoint "
     r"(\d+)", "place", WARN, "Not confirmed. Press LOITER, then AUTO.",
     "New place of waypoint {0}"),
    (r"Still flying to where waypoint (\d+) was: ", "place", WARN,
     "The plane still flies to the old place", "New place of waypoint {0}"),
    (r"Turning to the new place of waypoint (\d+)", "place", OK,
     "The plane is turning to it", "New place of waypoint {0}"),
    (r"Not confirmed that the mission began at waypoint 1", "begin", WARN,
     UNCONFIRMED, "Begin at waypoint 1"),
    (r"The aircraft is still on waypoint (\d+), not 1", "begin", WARN,
     "The plane is still on waypoint {0}", "Begin at waypoint 1"),
    (r"Failed to change mode: (.+)$", "mode", BAD, "Not sent: {0}", "Mode"),
    (r"Failed to arm/disarm: (.+)$", "arm", BAD, "Not sent: {0}",
     "ARM / DISARM"),
    (r"Failed to change speed: (.+)$", "speed", BAD, "Not sent: {0}",
     "Speed"),
    (r"Failed to change altitude: (.+)$", "altitude", BAD, "Not sent: {0}",
     "Altitude"),
    (r"Failed to change loiter radius: (.+)$", "radius", BAD,
     "Not sent: {0}", "Loiter radius"),
    (r"Failed to send fly-to command: (.+)$", "goto", BAD, "Not sent: {0}",
     "Fly to a point"),
    (r"Failed to change waypoint: (.+)$", "act", BAD, "Not sent: {0}",
     "Fly to waypoint"),
    (r"Failed to run preflight calibration: (.+)$", "calibration", BAD,
     "Not sent: {0}", "Preflight calibration"),
    (r"Failed to set home: (.+)$", "home", BAD, "Not sent: {0}",
     "Move home"),
    (r"Failed to start mission upload: (.+)$", "mission", BAD,
     "Not sent: {0}", "Mission"),
    (r"Failed to clear mission: (.+)$", "clear", BAD, "Not sent: {0}",
     "Clear mission"),
    (r"Fence upload failed: (.+)$", "fence", BAD, "Not sent: {0}",
     "Geofence"),
    (r"Failed to change the fence: (.+)$", "switch", BAD, "Not sent: {0}",
     "Geofence"),
    (r"Failed to set terrain following: (.+)$", "terrain", BAD,
     "Not sent: {0}", "Terrain following"),
    (r"Failed to write parameters: (.+)$", "write", BAD, "Not sent: {0}",
     "Write parameters"),
    (r"Failed to ask for parameters: (.+)$", "params", BAD, "Not sent: {0}",
     "Read parameters"),
)]

# Said along the way: the order is still being worked on.
GOES_ON = [(re.compile(p), kind) for p, kind in (
    (r"(?:Reading|Checking) the .+: \d+ of \d+", "plan"),
    (r"Asking again for \d+ of \d+ missing parameter", "params"),
    (r"No answer yet - asking for the parameters again", "params"),
    (r"\d+ of \d+ parameters - asking for the list again", "params"),
    (r".+ - asking for the parameters the older way", "params"),
    (r"No reply to the fence upload - trying again", "fence"),
    (r"No answer on FENCE_TYPE - enabling the polygon fence only", "switch"),
    (r"No final answer from the aircraft - sending the mission again",
     "mission"),
    (r"The aircraft refused a mode \(.+ - still asking for", "mode"),
)]

# A command the aircraft answers by name, and the kind of order it is.
ANSWERS = {
    "MAV_CMD_COMPONENT_ARM_DISARM": "arm",
    "MAV_CMD_DO_CHANGE_SPEED": "speed",
    "MAV_CMD_DO_REPOSITION": "goto",
    "MAV_CMD_PREFLIGHT_CALIBRATION": "calibration",
    "MAV_CMD_DO_SET_HOME": "home",
}
_ACK = re.compile(r"ACK: (\S+(?: \d+)?) -> (.+)$")


class Order:
    """One order the pilot gave, and what became of it."""

    def __init__(self, kind, title, now, until):
        self.kind = kind
        self.title = title
        self.clock = time.strftime("%H:%M:%S")
        self.at = now
        self.until = until
        self.state = WAIT
        self.said = "Waiting for the plane..."
        self.owed = 0           # answers still due to the presses before it
        self.answered = False
        self.mode = None        # what the aircraft was in when it was given
        self.armed = None
        self.what = ()          # what else tells it from another
        self.place = None       # where to, for a fly-to
        self.before = []        # and where the aircraft may have been going
        self.near = 0           # how often it has said that it goes there
        # No answer was heard. What the aircraft says of itself may still
        # show that it obeyed.
        self.unheard = False


class OrderLog:
    """Every order given, newest first."""

    KEEP = 40

    def __init__(self):
        self.orders = deque(maxlen=self.KEEP)
        self.answer_s = None        # how long the last answer took
        self._mode = None
        self._armed = None
        self._fix = None            # (when, lat, lon) of the aircraft
        self._goal = None           # (lat, lon, metres it may be off, when)
        self.changes = 0

    # ---- what is told from outside ----

    def hear(self, text, now):
        """One line of the main window's message line, or an ACK."""
        ack = _ACK.match(text)
        if ack:
            self._on_ack(ack.group(1), ack.group(2), now)
            return
        for pattern, kind, state, said, title in ENDS:
            found = pattern.match(text)
            if found:
                self._on_end(kind, state, said, title, found, now)
                if text.endswith(" - starting AUTO"):
                    self._give("mode", "Mode AUTO", 15, now)
                return
        for pattern, kind, title, wait in ORDERS:
            found = pattern.match(text)
            if found:
                self._give(kind, self._fill(title, found), wait, now,
                           tuple(found.groupdict().values()))
                return
        for pattern, kind in GOES_ON:
            if pattern.match(text):
                order = self._waiting(kind)
                if order is not None:
                    order.until = max(order.until, now + 25)
                return
        if text == "Starting AUTO":
            self._give("mode", "Mode AUTO", 15, now)
            return
        self._on_echo(text, now)

    def on_vehicle(self, mode, armed, now):
        """A heartbeat of the aircraft: the best proof there is."""
        order = self._open("mode")
        if order is not None and order.title == "Mode %s" % mode:
            self._end(order, OK, CONFIRMED, now)
        order = self._waiting("goto")
        if (order is not None and mode == "GUIDED"
                and order.mode not in (None, "GUIDED")
                and self._last_of_two(order, "mode")):
            self._end(order, OK, CONFIRMED, now)
        order = self._open("goto")
        if (order is not None and self._mode == "GUIDED"
                and mode != "GUIDED"):
            order.before = []           # it goes somewhere else since
        order = self._open("arm")
        if (order is not None and order.armed is not None
                and order.armed != armed
                and armed == (not order.title.startswith("DISARM"))):
            self._end(order, OK, CONFIRMED, now)
        self._mode, self._armed = mode, armed

    # The aircraft says which way its target is in whole degrees, and where
    # it is itself up to a second earlier. Measured on ArduPlane 4.7.3, 14
    # fly-tos of up to 4 km: 54 m off at the most, 1.7 % of the distance.
    FIX_AGE_S = 1.2
    OFF_M, OFF_PART = 60.0, 0.02
    UNDER_WAY_S = 20.0      # no order takes longer to arrive

    def on_fix(self, lat, lon, now):
        """Where the aircraft is."""
        self._fix = (now, lat, lon)

    def on_target(self, bearing_deg, distance_m, now):
        """Which way and how far off the place is that the aircraft flies to.

        In GUIDED that place changes with a fly-to and with nothing else. One
        that went there without its answer being heard shows here.
        """
        fix = self._fix
        if (fix is None or now - fix[0] > self.FIX_AGE_S
                or distance_m >= 65535):        # as far as the message goes
            return
        north = distance_m * math.cos(math.radians(bearing_deg))
        east = distance_m * math.sin(math.radians(bearing_deg))
        goal = (fix[1] + north / 111320.0,
                fix[2] + east / (111320.0 * math.cos(math.radians(fix[1]))),
                self.OFF_M + self.OFF_PART * distance_m, now)
        self._goal = goal
        order = self._open("goto")
        if (order is None or self._mode != "GUIDED" or not order.before
                or not self._last_of_two(order, "mode")):
            return
        if self._apart(order.place, goal) > goal[2]:
            order.near = 0
            return
        if any(self._apart(order.place, place) <= goal[2] + place[2]
               for place in order.before):
            return          # it may have been on its way there before
        order.near += 1
        if order.near >= 2:
            self._end(order, OK, CONFIRMED, now)

    def on_altitude_answer(self, accepted, now):
        self._answer("altitude", bool(accepted), now)

    def link_closed(self, now):
        """Nothing more can be heard of what is still waiting."""
        for order in self.orders:
            if order.state == WAIT:
                self._end(order, WARN, "Not confirmed: the link was closed",
                          now)
        for order in self.orders:
            order.unheard = False
        self.answer_s = self._mode = self._armed = None
        self._fix = self._goal = None
        self.changes += 1

    def tick(self, now):
        for order in self.orders:
            if order.state == WAIT and now >= order.until:
                self._end(order, WARN, NOT_HEARD, now)

    # ---- inside ----

    @staticmethod
    def _fill(text, found):
        text = text.format(*(g or "" for g in found.groups()))
        return re.sub(r"\b1 (waypoint|corner|parameter)s", r"1 \1", text)

    def _waiting(self, kind):
        return next((o for o in self.orders
                     if o.kind == kind and o.state == WAIT), None)

    def _open(self, kind):
        """The newest of its kind, if nothing has shown yet how it ended."""
        order = next((o for o in self.orders if o.kind == kind), None)
        return (order if order is not None
                and (order.state == WAIT or order.unheard) else None)

    def _last_of_two(self, order, kind):
        """No order of that kind was given after this one."""
        for other in self.orders:
            if other is order:
                return True
            if other.kind == kind:
                return False
        return False

    @staticmethod
    def _apart(one, two):
        """Metres between two places."""
        east = (two[1] - one[1]) * math.cos(math.radians(one[0]))
        return 111320.0 * math.hypot(two[0] - one[0], east)

    def _give(self, kind, title, wait, now, what=()):
        before = self._waiting(kind)
        if (before is not None and before.title == title
                and before.what == what):
            # The same once more: an answer to either is an answer to both.
            before.until = now + wait
            return
        if kind == "clear" and self._waiting("mission") is not None:
            self._end(self._waiting("mission"), WARN, "Stopped by Clear", now)
        order = Order(kind, title, now, now + wait)
        if before is not None:
            # The answer to that one may still come, and must not be taken
            # for the answer to this one.
            order.owed = before.owed + (0 if before.answered else 1)
            self._end(before, WARN, REPLACED, now)
        order.mode, order.armed = self._mode, self._armed
        order.what = what
        if kind == "goto":
            order.place = (float(what[0]), float(what[1]))
            # What it was last heard to fly to, and every place it may have
            # set out for since, unheard. Not the same order given before:
            # to obey that one is to obey this one.
            if self._goal is not None:
                order.before = [self._goal] + [
                    o.place + (self.OFF_M,) for o in self.orders
                    if o.place and (o.what, o.title) != (what, title)
                    and o.at > self._goal[3] - self.UNDER_WAY_S]
        self.orders.appendleft(order)
        self.changes += 1

    def _end(self, order, state, said, now):
        order.state = state
        order.said = said
        order.unheard = state == WARN and said.startswith(
            (UNCONFIRMED, NOT_HEARD, NOT_IN_AUTO))
        self.changes += 1

    def _on_end(self, kind, state, said, title, found, now):
        said = self._fill(said, found)
        if state is None:
            # The parameters' own summary: good only if all were taken.
            state = OK if re.match(r"\d+ written$", said) else WARN
        order = self._waiting(kind)
        if order is None:
            if title is None:
                return
            title = self._fill(title, found)
            order = Order(kind, title, now, now)
            self.orders.appendleft(order)
        self._end(order, state, said, now)

    def _on_ack(self, command, result, now):
        if result == "MAV_RESULT_IN_PROGRESS":
            return
        if command == "MAV_CMD_DO_SET_MODE":
            # It arrived. Whether the mode took, the heartbeat says.
            order = self._waiting("mode")
            if order is not None and not order.answered and not order.owed:
                order.answered = True
                self.answer_s = now - order.at
                self.changes += 1
            return
        kind = ANSWERS.get(command)
        if kind is not None:
            self._answer(kind, result == "MAV_RESULT_ACCEPTED", now)

    def _answer(self, kind, accepted, now):
        order = self._waiting(kind)
        if order is None:
            # Late, and nothing newer was asked meanwhile: still an answer.
            order = next((o for o in self.orders if o.kind == kind), None)
            if (order is None or not order.unheard
                    or now - order.at > 30):
                return
        if order.owed:
            order.owed -= 1
            return
        self.answer_s = now - order.at
        self._end(order, OK if accepted else BAD,
                  CONFIRMED if accepted else REFUSED, now)

    def _on_echo(self, text, now):
        """A setting said back by the aircraft: confirmed if it is the one
        that was asked for, and no news of an order if it is another."""
        for pattern, kind, title in (
                (r"Loiter radius now (\S+) m$", "radius",
                 "Loiter radius {0} m"),
                (r"Aircraft confirms geofence (ON|OFF)", "switch",
                 "Geofence {0}"),
                (r"Terrain following is (\S+)$", "terrain",
                 "Terrain following {0}")):
            found = re.match(pattern, text)
            order = self._waiting(kind) if found else None
            if order is not None and order.title == self._fill(title, found):
                self._end(order, OK, CONFIRMED, now)


class LinkQuality:
    """How much of what the aircraft sends arrives."""

    SPAN_S = 10.0
    SILENT_S = 5.0          # as the main window's own line has it
    WEAK_PCT = 10.0
    GOOD_PCT = 5.0

    def __init__(self):
        self.clear()

    def clear(self):
        self._seen = deque(maxlen=60)       # (when, arrived, lost) a second
        self.links = []
        self.weak = False

    def add(self, stats, now):
        arrived = max(0.0, float(stats.get("rx_mps", 0.0)))
        loss = min(99.9, max(0.0, float(stats.get("loss_pct", 0.0))))
        self._seen.append((now, arrived, arrived * loss / (100.0 - loss)))
        self.links = list(stats.get("links") or [])
        lost = self.lost(now)
        if lost is not None:
            self.weak = lost >= (self.GOOD_PCT if self.weak
                                 else self.WEAK_PCT)

    def lost(self, now, span=SPAN_S):
        """Percent of the messages that did not arrive, or None."""
        seen = [s for s in self._seen if now - s[0] <= span]
        arrived = sum(s[1] for s in seen)
        lost = sum(s[2] for s in seen)
        if len(seen) < 3 or arrived + lost <= 0:
            return None
        return 100.0 * lost / (arrived + lost)

    def word(self, connected, heard_ago, now):
        """(how the link is, in a word; its colour)"""
        if not connected:
            return "Not connected", "muted"
        if heard_ago is None:
            return "Waiting for the plane", "muted"
        if heard_ago >= self.SILENT_S:
            return "No signal", BAD
        lost = self.lost(now)
        if lost is None:
            return "Measuring...", "muted"
        if self.weak:
            return "Weak", WARN
        return ("Good", OK) if lost < self.GOOD_PCT else ("Fair", WARN)


class ScreenData:
    """Less screen data, and back. Asked for by the pilot only.

    The request is as easy to lose as anything else on a weak link, so it is
    asked again until the horizon and the position do come at the rate asked
    for. They say it themselves: nothing is taken for granted.
    """

    REDUCED_HZ = 1.0            # the lowest that Settings offers
    LOOK_S = 5.0
    AGAIN_S = 6.0
    TRIES = 5

    def __init__(self):
        self._at = {"attitude": deque(maxlen=200),
                    "position": deque(maxlen=200)}
        self.reset()

    def reset(self):
        """At the rates in Settings, and nothing asked for from here."""
        self.reduced = False
        self.taken = None           # None: not known yet
        self.tries = 0
        self.asked_at = None
        self.taken_at = None
        self.lost_before = None
        self._normal = {}

    def heard(self, what, now):
        self._at[what].append(now)

    def rate(self, what, now, span, lost):
        """How often the aircraft sends it, the lost ones counted in."""
        n = sum(1 for t in self._at[what] if now - t <= span)
        return n / span / (1.0 - min(lost or 0.0, 95.0) / 100.0)

    @classmethod
    def can_reduce(cls, rates):
        attitude, position, full = rates
        return bool(full or attitude > cls.REDUCED_HZ
                    or position > cls.REDUCED_HZ)

    def ask(self, reduced, rates, now, lost):
        """The button. `rates` are those in Settings."""
        if reduced and not self.reduced:
            self.lost_before = lost
            attitude, position, full = rates
            # With full telemetry the rate is the aircraft's own.
            self._normal = (
                {w: self.rate(w, now, 2 * self.LOOK_S, lost)
                 for w in self._at} if full
                else {"attitude": attitude, "position": position})
        self.reduced = bool(reduced)
        self.taken = self.taken_at = None
        self.tries = 1
        self.asked_at = now

    def tick(self, now, lost):
        """Once a second. True: ask the aircraft once more."""
        if self.asked_at is None or now - self.asked_at < self.AGAIN_S:
            return False
        # Once it is seen to, a longer look: it is not to go to and fro.
        taken = self._is_taken(
            now, lost, self.LOOK_S * (1 if self.taken is None else 2))
        if taken is None:
            return False
        if taken:
            if not self.taken:
                self.taken_at = now
            self.taken = True
            self.tries = self.TRIES     # seen to. From here on it only looks
            return False
        if self.taken is None and self.tries < self.TRIES:
            self.tries += 1
            self.asked_at = now
            return True
        self.taken = False
        return False

    def _is_taken(self, now, lost, span):
        """Whether both come as asked. None: it cannot be told."""
        told = []
        for what, normal in self._normal.items():
            if normal < 1.5 * self.REDUCED_HZ:
                continue                # no difference that could be seen
            rate = self.rate(what, now, span, lost)
            if rate <= 0:
                return None             # nothing is heard at all
            told.append((rate < (normal + self.REDUCED_HZ) / 2.0)
                        == self.reduced)
        return all(told) if told else None


def nearby(contacts, lat, lon, amsl_m, within_km=20.0, most=4):
    """The nearest aircraft as (km, compass word, name, metres higher)."""
    found = []
    for c in contacts:
        north = math.radians(c["lat"] - lat)
        east = math.radians(c["lon"] - lon)
        a = (math.sin(north / 2) ** 2 + math.cos(math.radians(lat))
             * math.cos(math.radians(c["lat"])) * math.sin(east / 2) ** 2)
        km = 2 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))
        if km > within_km:
            continue
        course = math.degrees(math.atan2(
            math.sin(east) * math.cos(math.radians(c["lat"])),
            math.cos(math.radians(lat)) * math.sin(math.radians(c["lat"]))
            - math.sin(math.radians(lat)) * math.cos(math.radians(c["lat"]))
            * math.cos(east))) % 360
        word = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[
            int((course + 22.5) // 45) % 8]
        feet = c.get("alt_baro")
        higher = (feet * 0.3048 - amsl_m
                  if isinstance(feet, (int, float)) and amsl_m is not None
                  else None)
        found.append((km, word, c.get("flight") or c.get("hex") or "unknown",
                      higher))
    found.sort(key=lambda f: f[0])
    return found[:most]


class Helper:
    """What the helper knows. The main window tells it; it asks nobody."""

    def __init__(self):
        self.log = OrderLog()
        self.quality = LinkQuality()
        self.screen = ScreenData()
        self.flight = FlightLog()       # for a question to Claude
        self.contacts = None
        self.fault = ""

    def hear(self, text):
        self.log.hear(text, time.monotonic())

    def on_vehicle(self, mode, armed):
        now = time.monotonic()
        self.log.on_vehicle(mode, armed, now)
        self.flight.on_vehicle(mode, armed, now)

    def on_text(self, text):
        """A line of the message log."""
        self.flight.on_text(text, time.monotonic())

    def on_reading(self, name, value):
        self.flight.on_reading(name, float(value), time.monotonic())

    # What the status of the aircraft carries, and its name in the flight log.
    READINGS = {"dist_home": "away", "battery_remaining": "percent",
                "battery_voltage": "volts", "battery_mah": "used"}

    def on_status(self, status):
        for key, name in self.READINGS.items():
            if status.get(key, "--") != "--":
                self.on_reading(name, status[key])

    def on_altitude_answer(self, accepted):
        self.log.on_altitude_answer(accepted, time.monotonic())

    def on_fix(self, lat, lon):
        self.log.on_fix(lat, lon, time.monotonic())

    def on_target(self, bearing_deg, distance_m):
        self.log.on_target(bearing_deg, distance_m, time.monotonic())

    def on_stats(self, stats):
        """The link's own figures, once a second. True: ask the aircraft
        for the screen data once more."""
        now = time.monotonic()
        self.quality.add(stats, now)
        self.log.tick(now)
        self.flight.on_second(self.quality.lost(now), self.quality.links, now)
        return self.screen.tick(
            now, self.quality.lost(now, ScreenData.LOOK_S))

    def on_screen_message(self, what):
        self.screen.heard(what, time.monotonic())

    def on_contacts(self, contacts):
        self.contacts = list(contacts)

    def ask_screen_data(self, reduced, rates):
        now = time.monotonic()
        self.screen.ask(reduced, rates, now, self.quality.lost(now))

    def settings_taken(self):
        """OK in Settings: from now on those rates are asked for."""
        self.screen.reset()

    def link_closed(self):
        self.log.link_closed(time.monotonic())
        self.flight.link_closed(time.monotonic())
        self.quality.clear()
        self.screen.reset()


class HelperWindow(QDialog):
    """The window. It draws what Helper knows, once a second."""

    # True: less screen data. False: back to the rates in Settings.
    screen_data_requested = Signal(bool)

    COLOURS = {OK: "#7ddc7d", WARN: "#e6a23c", BAD: "#ff8080",
               WAIT: "#9aa4ad", "muted": "#9aa4ad"}
    SHOWN = 20
    NEAR_KM = 20.0

    def __init__(self, helper, look, parent=None, claude=None):
        """`look` gives what only the main window knows, as a dict:
        connected, heard_ago, rates, adsb (off, silent, elsewhere or on),
        lat, lon, amsl - the last three None while they are not fresh.
        `claude` is on or off (claude_online.Claude), or not there at all."""
        super().__init__(parent)
        self._helper = helper
        self._look = look
        self._drawn = None
        self.setWindowTitle("AI Helper")
        self.setModal(False)
        self.setMinimumWidth(400)
        self.resize(440, 600)
        self.setStyleSheet("""
            QDialog { background: #2b2d31; }
            QLabel { color: #e6e6e6; font-size: 12px; background: transparent; }
            QLabel#head { font-weight: bold; }
            QLabel#small { color: #9aa4ad; font-size: 11px; }
            QFrame#panel { background: #202225; border: 1px solid #3a3d42;
                           border-radius: 6px; }
            QScrollArea, QScrollArea > QWidget > QWidget {
                background: transparent; border: none; }
            QPushButton { background: #3a3d42; color: #e6e6e6;
                          border: 1px solid #55595f; border-radius: 4px;
                          padding: 4px 10px; font-size: 12px; }
            QPushButton:hover { background: #474b51; }
            QPushButton:disabled { background: #26282c; color: #6b7178;
                                   border-color: #3a3d42; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)

        link = panel(outer, "Link to the plane")
        self.word = QLabel()
        link.itemAt(0).layout().addWidget(self.word)
        values = QHBoxLayout()
        link.addLayout(values)
        self.values = []
        for name in ("Messages lost", "Last message", "Last answer took"):
            column = QVBoxLayout()
            column.setSpacing(0)
            caption, value = QLabel(name), QLabel()
            caption.setObjectName("small")
            value.setStyleSheet("font-size: 16px;")
            column.addWidget(caption)
            column.addWidget(value)
            values.addLayout(column, 1)
            self.values.append(value)
        self.links = QLabel()
        self.links.setObjectName("small")
        self.links.setWordWrap(True)
        link.addWidget(self.links)
        self.advice = QLabel()
        self.advice.setWordWrap(True)
        self.advice.setAlignment(Qt.AlignmentFlag.AlignTop
                                 | Qt.AlignmentFlag.AlignLeft)
        # Room for the longest text, so that nothing below it jumps.
        self.advice.setMinimumHeight(72)
        link.addWidget(self.advice)
        buttons = QHBoxLayout()
        self.reduce_btn = self._button("Reduce screen data", True)
        self.normal_btn = self._button("Back to normal", False)
        buttons.addWidget(self.reduce_btn)
        buttons.addWidget(self.normal_btn)
        buttons.addStretch(1)
        link.addLayout(buttons)

        orders = panel(outer, "Your commands", 1)
        self.orders = QLabel()
        self.orders.setTextFormat(Qt.TextFormat.RichText)
        self.orders.setWordWrap(True)
        self.orders.setAlignment(Qt.AlignmentFlag.AlignTop
                                 | Qt.AlignmentFlag.AlignLeft)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self.orders)
        orders.addWidget(scroll, 1)

        air = panel(outer, "Aircraft nearby (ADS-B)")
        self.air = QLabel()
        self.air.setTextFormat(Qt.TextFormat.RichText)
        self.air.setWordWrap(True)
        self.air.setAlignment(Qt.AlignmentFlag.AlignTop
                              | Qt.AlignmentFlag.AlignLeft)
        self.air.setMinimumHeight(66)
        air.addWidget(self.air)

        self.claude = None
        if claude is not None:
            self.claude = ClaudePanel(self, outer, claude, helper, look)

        note = QLabel("The helper never flies the plane. All it can ask the plane "
                      "for is less screen data.")
        note.setObjectName("small")
        note.setWordWrap(True)
        outer.addWidget(note)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    def _button(self, text, reduced):
        button = QPushButton(text)
        # Enter must not press it: it would, being in a dialog.
        button.setAutoDefault(False)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.clicked.connect(
            lambda: (self.screen_data_requested.emit(reduced),
                     self.refresh()))
        return button

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def shut(self):
        """MavGCS closes, and a fault here must not keep it from that."""
        try:
            if self.claude is not None:
                self.claude.shut()
        except Exception:
            traceback.print_exc()
        self.close()

    # ---- drawing ----

    def _coloured(self, text, state):
        return '<span style="color:%s">%s</span>' % (
            self.COLOURS[state], html.escape(text))

    def refresh(self):
        now = time.monotonic()
        known = self._look()
        if known["connected"]:
            self._helper.log.tick(now)
        self._draw_link(known, now)
        self._draw_advice(known, now)
        self._draw_orders()
        self._draw_air(known)
        if self.claude is not None:
            try:
                self.claude.refresh(now)
            except Exception as exc:
                self._helper.fault = (self._helper.fault
                                      or type(exc).__name__)

    def _draw_link(self, known, now):
        quality = self._helper.quality
        heard = known["heard_ago"] if known["connected"] else None
        word, colour = quality.word(known["connected"], heard, now)
        self.word.setText(word)
        self.word.setStyleSheet("font-weight: bold; color: %s;"
                                % self.COLOURS[colour])
        silent = heard is None or heard >= quality.SILENT_S
        lost = None if silent else quality.lost(now)
        took = self._helper.log.answer_s
        for label, text in zip(self.values, (
                "--" if lost is None else "%.0f %%" % lost
                if lost >= 1 or lost == 0 else "under 1 %",
                "--" if heard is None else "%.1f s ago" % heard
                if heard < 10 else "%.0f s ago" % heard,
                "--" if took is None else "%.1f s" % took)):
            label.setText(text)
        links = quality.links if len(quality.links) > 1 else []
        self.links.setVisible(bool(links))
        self.links.setText("   ".join(
            "%s: %s" % (l.get("label", "?"),
                        {"active": "in use", "standby": "ready"}.get(
                            l.get("state"), l.get("state", "?")))
            for l in links))

    def _draw_advice(self, known, now):
        """What is said about the screen data, and which button does work."""
        screen, quality = self._helper.screen, self._helper.quality
        heard = known["heard_ago"]
        alive = (known["connected"] and heard is not None
                 and heard < quality.SILENT_S)
        lost = quality.lost(now) if alive else None
        reduce_, normal = False, screen.reduced and known["connected"]
        if self._helper.fault:
            text = ("The helper had a fault. What stands here may be wrong: "
                    + self._helper.fault)
        elif not known["connected"]:
            text = "Connect to the plane first."
        elif not alive:
            text = ("Nothing is heard from the plane."
                    + (" Screen data is reduced." if screen.reduced else ""))
        elif screen.reduced and screen.taken is None:
            text = "Asked the plane for less screen data..."
        elif screen.reduced and screen.taken:
            text = ("Screen data is reduced. The horizon moves less "
                    "smoothly.")
            if (screen.lost_before is not None and lost is not None
                    and now - screen.taken_at >= quality.SPAN_S):
                text += " Messages lost before: %.0f %%, now: %.0f %%." % (
                    screen.lost_before, lost)
            if not quality.weak and lost is not None and (
                    lost < quality.GOOD_PCT):
                text += " The link is good now."
        elif screen.reduced:
            text = ("The plane still sends more than was asked for. Press "
                    "Reduce again, or go back to normal.")
            reduce_ = True
        elif screen.asked_at is not None and screen.taken is None:
            text = "Asked the plane for normal screen data..."
        elif screen.asked_at is not None and not screen.taken:
            text = ("The plane still sends less than Settings asks for. "
                    "Press Back to normal again.")
            normal = True
        elif quality.weak and not screen.can_reduce(known["rates"]):
            text = ("The link is weak. Screen data is already as low as "
                    "Settings allows.")
        elif quality.weak:
            text = ("The link is weak. Less screen data leaves more room on "
                    "a slow radio, but does not help against a weak signal. "
                    "The horizon will move less smoothly.")
            reduce_ = True
        else:
            text = "Nothing to suggest."
        self.advice.setText(text)
        # Both keep their places: a second click of a hurried double one is
        # never on the other.
        self.reduce_btn.setEnabled(bool(reduce_))
        self.normal_btn.setEnabled(bool(normal))

    def _draw_orders(self):
        log = self._helper.log
        if self._drawn == log.changes:
            return
        self._drawn = log.changes
        if not log.orders:
            self.orders.setText(self._coloured("No commands yet.", "muted"))
            return
        self.orders.setText(
            '<table cellspacing="0" cellpadding="3" width="100%">' + "".join(
                '<tr><td width="58">%s</td><td width="42%%">%s</td>'
                "<td>%s</td></tr>" % (
                    self._coloured(o.clock, "muted"), html.escape(o.title),
                    self._coloured(o.said, o.state))
                for o in list(log.orders)[:self.SHOWN]) + "</table>")

    def _draw_air(self, known):
        adsb = known["adsb"]
        if adsb == "off":
            said = "ADS-B is switched off in the map."
        elif adsb == "silent" or self._helper.contacts is None:
            said = "No answer from the ADS-B service."
        elif known["lat"] is None:
            said = "The plane's position is not known now."
        elif adsb == "elsewhere":
            said = ("The map shows another area. Move it to the plane to see "
                    "the aircraft near it.")
        else:
            rows = nearby(self._helper.contacts, known["lat"], known["lon"],
                          known["amsl"], self.NEAR_KM)
            if rows:
                self.air.setText("<br>".join(
                    "%s &nbsp; %.1f km %s &nbsp; %s" % (
                        html.escape(name), km, word,
                        self._coloured(self._higher(higher), "muted"))
                    for km, word, name, higher in rows))
                return
            said = "None within %.0f km that send ADS-B." % self.NEAR_KM
        self.air.setText(self._coloured(said, "muted"))

    @staticmethod
    def _higher(metres):
        if metres is None:
            return "height not known"
        if abs(metres) < 50:
            return "about the same height"
        return "about %d m %s" % (
            round(abs(metres) / 50.0) * 50, "higher" if metres > 0 else "lower")
