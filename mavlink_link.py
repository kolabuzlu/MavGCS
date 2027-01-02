"""
Background thread that opens a MAVLink connection and turns incoming
messages into Qt signals the GUI can listen to.

Running this on a QThread (instead of the main thread) is important:
recv_match(blocking=True) would otherwise freeze your whole UI.
"""

# MAVLink 2, chosen before pymavlink is imported because that import is
# when it picks a dialect and the choice is then fixed for the process.
#
# Not a preference. A polygon geofence travels over the mission protocol
# and is told apart from the flight plan only by the mission_type field,
# which exists solely in version 2. On a version 1 link that field is not
# just dropped - the argument slot it would occupy belongs to
# force_mavlink1 instead, so a fence upload goes out as an ordinary
# mission and its corners replace the waypoints, silently. ArduPilot has
# spoken version 2 for years and answers in whichever version it is
# addressed in.
import os
os.environ.setdefault("MAVLINK20", "1")

import errno
import time
import math
import queue
import re
import socket
import struct
import threading
from PySide6.QtCore import QThread, Signal
from pymavlink import mavutil

import multilink
import terrain_upload

# Recent pymavlink versions dropped the "device:baud with no known prefix
# means serial" fallback - mavlink_connection() now treats ANY string
# containing a colon (that isn't a known tcp:/udp:/etc. prefix) as a UDP
# host:port, which sends "COM3" through socket.getaddrinfo() and fails
# with "[Errno 11001] getaddrinfo failed". So for serial connection
# strings like "com3:57600" we split the baud out ourselves and pass it
# as mavlink_connection()'s separate baud= argument instead.
_NETWORK_PREFIXES = (
    "tcp:", "tcpin:", "udp:", "udpin:", "udpout:", "udpbcast:",
    "mcast:", "ws:", "wss:", "wsserver:",
)


def _open_mavlink_connection(connection_string):
    if connection_string.startswith(_NETWORK_PREFIXES):
        # retries=1, not pymavlink's default of 3. For TCP each attempt is
        # a blocking socket connect with no timeout on it, and a host that
        # is routed but silent - a typo'd address, an aircraft powered
        # off, an LTE modem that has dropped - costs Windows its full SYN
        # timeout of about 21 seconds. Three of those plus the two
        # one-second sleeps between them is the 65 seconds this used to
        # take to admit it had failed. One attempt says the same thing in
        # a third of the time; a link worth having answers immediately.
        return mavutil.mavlink_connection(connection_string, retries=1)
    if ":" in connection_string:
        device, baud_str = connection_string.rsplit(":", 1)
        try:
            return _read_serial_promptly(
                mavutil.mavlink_connection(device, baud=int(baud_str)))
        except ValueError:
            pass
    return _read_serial_promptly(mavutil.mavlink_connection(connection_string))


def why_not_open(error, connection_string):
    """Why a connection did not open, in a pilot's words, or "" where it is
    none of the reasons known here.

    The system has its own words, and has them in its own language: a radio
    pulled out read "FileNotFoundError(2, 'Sistem belirtilen dosyayi ...".
    """
    parts = connection_string.split(":")
    if type(error).__name__ == "SerialException":
        port = connection_string.rsplit(":", 1)[0]
        text = str(error)
        if "FileNotFoundError" in text or "No such file" in text:
            return f"{port} is not there - is it plugged in?"
        if "PermissionError" in text or "Resource busy" in text:
            return f"{port} is not free - is another program using it?"
        return ""
    if len(parts) != 3:
        return ""
    host, port = parts[1], parts[2]
    if isinstance(error, ConnectionRefusedError):
        return f"nothing is listening at {host}:{port}"
    if isinstance(error, TimeoutError):
        return f"no answer from {host}:{port}"
    if isinstance(error, socket.gaierror):
        return f"no such address: {host}"
    if (parts[0] in ("udp", "udpin") and isinstance(error, OSError)
            and (getattr(error, "winerror", None) in (10013, 10048)
                 or error.errno == errno.EADDRINUSE)):
        return f"port {port} is not free - is another program using it?"
    return ""


def _log(kind, text):
    """One line for the log of a watched run (tools/watch_run.py keeps
    everything printed), with the time of day. Nothing reads it in an
    ordinary run, and nothing about it may ever stop the link."""
    try:
        print("%s %s %s" % (kind, time.strftime("%H:%M:%S"), text),
              flush=True)
    except Exception:
        pass


# How often a serial port with no file handle is looked at for new bytes.
SERIAL_POLL_S = 0.005


def _read_serial_promptly(conn, waiting=None):
    """Make a serial port on Windows hand over frames as they arrive.

    Waiting for more data, pymavlink uses select() on the port's file
    handle - and on Windows a serial port has none, so it sleeps instead:
    half the read's timeout, up to half a second, each time it has caught
    up. Measured with the timeouts MavGCS reads with, against a link that
    is read the same way: every frame 0.25 s late on average and up to
    0.5 s with one link, the HUD moving in half-second jumps, as it has
    since the first version; 0.13 s and up to 0.25 s on each of several,
    which made an RFD look slower than a modem on 2G. Looking at the port
    for bytes every few milliseconds instead: 4 ms on average, 7 at worst.

    A port with a handle - every serial port on macOS and Linux, and
    every network link - waits properly already and is left alone.
    waiting: what says how many bytes are waiting; the port's own count
    unless a test stands something else in for it.
    """
    if getattr(conn, "fd", 0) is not None:
        return conn
    if waiting is None:
        port = getattr(conn, "port", None)
        if not hasattr(port, "in_waiting"):
            return conn
        waiting = lambda: port.in_waiting

    def select(timeout):
        end = time.time() + timeout
        while True:
            try:
                if waiting():
                    return True
            except Exception:
                return True         # the read that follows says what is wrong
            if time.time() >= end:
                return False
            time.sleep(SERIAL_POLL_S)

    conn.select = select
    return conn

# ArduPlane flight modes this app exposes as buttons, with their
# custom_mode numbers confirmed against pymavlink's mode_mapping_apm.
# (Different vehicle types - copter, rover - use different numbers for
# the same names, so this mapping is ArduPlane-specific.)
PLANE_MODES = {
    "MANUAL": 0,
    "FBWA": 5,
    "CRUISE": 7,
    "LOITER": 12,
    "AUTO": 10,
    "RTL": 11,
    "TAKEOFF": 13,
    "AUTOLAND": 26,
    "AUTOTUNE": 8,
    "GUIDED": 15,
    # QuadPlane modes, offered from the VTOL menu. An airframe with no
    # VTOL motors simply refuses them, the same as it refuses any other
    # mode it cannot fly, so they are safe to offer unconditionally.
    "QSTABILIZE": 17,
    "QHOVER": 18,
    "QLOITER": 19,
    "QLAND": 20,
    "QRTL": 21,
    "QAUTOTUNE": 22,
    "QACRO": 23,
}


def same_param_value(a, b):
    """Whether two values are one and the same to the aircraft, which holds
    and sends 32-bit numbers: 0.35 typed is 0.3499999940395355 there.

    Two different whole numbers are different, though: past 24 bits they can
    round to the same one, and then a bit of a mask really was lost."""
    if a != b and float(a).is_integer() and float(b).is_integer():
        return False
    try:
        return struct.pack("<f", a) == struct.pack("<f", b)
    except (OverflowError, struct.error):
        return a == b


def no_position(lat, lon):
    """Whether a reported position is no position at all.

    Until it has its first one ArduPilot counts from latitude 0, longitude
    0: exactly there at first, and then away from it by as much as it takes
    itself to have moved - 35 m a minute standing on the ground, 16 km in
    ten minutes of flying without GPS - with an altitude and a heading that
    are real. Taken for a place, it is a spot in the Atlantic: thousands of
    kilometres flown, a line across the map when the first real one comes,
    and the last real position forgotten. Within a degree of it there is
    open sea and no land.
    """
    return abs(lat) < 1.0 and abs(lon) < 1.0


def _is_vehicle_heartbeat(msg):
    """True only for a heartbeat from an actual flight controller.

    Everything else that shares a MAVLink link - telemetry radios,
    companion computers, gimbals, ADS-B receivers, other GCSs, our own
    heartbeat echoed back by SITL/MAVProxy - reports its autopilot field
    as MAV_AUTOPILOT_INVALID. Their custom_mode and armed bit mean nothing
    for this vehicle.

    This is what distinguishes the vehicle, not "whoever heartbeat first".
    SITL has only the one heartbeat so anything works there, but a real
    airframe usually has several components talking, and locking onto the
    wrong one leaves the mode and armed state stuck forever - the GCS then
    reads READY TO ARM through an entire flight, because ready_to_arm
    comes from SYS_STATUS and isn't filtered, while armed comes from the
    heartbeats being thrown away.
    """
    return (msg.type != mavutil.mavlink.MAV_TYPE_GCS
            and msg.autopilot != mavutil.mavlink.MAV_AUTOPILOT_INVALID)


def _sentence(text):
    """A reason ending in its own stop - so "unplugged?" is not followed
    by a second one, as it was on the user's first real two-link test:
    "the device went away - unplugged?. Reopening."
    """
    text = str(text).rstrip()
    return text if text[-1:] in ".?!" else text + "."


def _describe_link_error(error):
    """Why a link failed, in words rather than an error number.

    The operating system's own text is in the operating system's own
    language - Turkish, on the machine this was written for - and names
    the socket call rather than what happened to the link. The common
    cases get a plain phrase; anything else keeps its original text.
    """
    winerror = getattr(error, "winerror", None)
    text = str(error)
    if isinstance(error, ConnectionRefusedError) or winerror == 10061:
        return "nothing is listening there"
    if (isinstance(error, (ConnectionResetError, ConnectionAbortedError,
                           BrokenPipeError))
            or winerror in (10053, 10054) or text == "closed by the other end"):
        return "closed by the other end"
    if isinstance(error, TimeoutError) or winerror == 10060:
        return "no answer"
    if winerror == 10048 or "address already in use" in text.lower():
        return "that port is already in use by another program"
    lowered = text.lower()
    code = getattr(error, "errno", None)
    # pyserial's messages. On Windows they carry Python class names, the
    # same in every language. First: a radio pulled out mid-read reports
    # ClearCommError wrapping a PermissionError, and must not be taken for
    # a port another program holds. On macOS the same events read
    # differently - the port still selects as readable but gives nothing,
    # or the read says the device is gone - and each got its raw text
    # until the Mac's own check of 2026-10-07 asked what a Mac would say.
    if ("clearcommerror" in lowered or "returned no data" in lowered
            or "device not configured" in lowered
            or "input/output error" in lowered):
        return "the device went away - unplugged?"
    if "filenotfounderror" in lowered or (
            code == errno.ENOENT and "could not open port" in lowered):
        return "no such port - is the radio plugged in?"
    if "permissionerror" in lowered or code == errno.EBUSY:
        return "the port is in use by another program"
    return text


class _Link:
    """One of several connections to the same aircraft. See add_link.

    Owned by the link thread: created, opened, read and judged there, so
    nothing about it needs a lock beyond the hand-overs in add_link and
    the opening thread.
    """

    def __init__(self, connection_string, order):
        self.connection_string = connection_string
        self.label = multilink.link_label(connection_string)
        self.order = order
        self.conn = None                # the pymavlink connection, once open
        self.health = multilink.LinkHealth()
        self.opening = False
        self.next_open_at = 0.0
        self.open_failures = 0
        self.error = None               # why it last failed, for the tooltip
        self.ever_up = False            # has heard the aircraft at least once
        self.was_alive = False          # so each change is reported once
        self.up_since = None            # working without a break since
        self.drop_outs = multilink.DropOuts()
        # This break already counted: a link that goes quiet and then
        # fails is one drop, not two.
        self.down_counted = False
        self.foreign = None             # another aircraft's id, if that is all
        self.foreign_reported = False
        self.rates_at = float("-inf")   # when its stream rates were last set


class _Order:
    """Something asked of the aircraft, until it answers or shows it.

    See MavlinkLink._drive_orders.
    """

    def __init__(self, what, target, mode, owed=0, again=False):
        self.what = what
        self.target = target
        self.mode = mode                # any other mode since ends it
        self.owed = owed                # answers due to the press before
        self.again = again              # may it be sent again?
        self.made_at = self.sent_at = time.time()
        self.until = self.sent_at + (MavlinkLink.MODE_RETRY_FOR_S if again
                                     else MavlinkLink.NO_ANSWER_S)


class _Turn:
    """An aircraft that may still be flying to where a waypoint was.

    See MavlinkLink._drive_turn.
    """

    def __init__(self, places, landings, quiet=False):
        self.places = places            # number -> the places it was at, with
        #                                 None for one that is not known
        self.landings = landings        # the numbers that are landings
        self.quiet = quiet              # nothing to say if all is well
        self.until = time.time() + MavlinkLink.MODE_RETRY_FOR_S
        self.ask_at = 0.0               # when to ask where it flies to
        self.told_at = None             # when it was last sent there
        self.there = False              # flies there, by its own word
        self.keep = None                # the waypoint it is to fly to at
        #                                 the height it was ordered to
        self.commands = False           # more than places in the mission
        self.heights = {}               # number -> (height, frame) it has


class _LateWaypoint:
    """A waypoint asked for with ACT and given up on, while the aircraft may
    have gone there unheard. See MavlinkLink._drive_late_waypoint.
    """

    def __init__(self, wanted, before, items):
        self.wanted = wanted
        self.before = before            # the one it was flying to then
        self.items = items              # of the mission it was asked in
        self.heard_at = None            # when it was heard on the wanted one
        self.left = None                # where it last was on the one before


class _FenceDrop:
    """The fence points Clear has asked the aircraft to forget.

    See MavlinkLink.clear_fence.
    """

    def __init__(self, until, ask_at):
        self.until = until              # given up then
        self.off = False                # the aircraft says its fence is off
        self.held = 0                   # points it last said it has
        self.told = False               # and said so since told to forget them
        self.next = ask_at              # when to ask (again)


class PlanRead:
    """The mission and the fence on the aircraft, while they are read.

    See MavlinkLink.read_plan. Or the fence alone: MavlinkLink.check_fence.
    """

    def __init__(self, fence=None):
        self.only_fence = fence is not None
        self.expected = fence           # the one it is thought to be
        self.some = {}                  # its items, in any order
        # "mission", then "fence", then "state"
        self.step = "fence" if self.only_fence else "mission"
        self.count = None               # items in this step's list, once told
        self.first = 0                  # the first of them wanted
        self.got = []                   # those that have come
        self.left = None                # whole: those not looked at again yet
        self.counted = False            # and whether they are still as many
        self.asked = ()                 # the ones asked for together
        self.tries = 0                  # asked without an answer
        self.next = 0.0                 # when to ask (again)
        self.told_at = 0.0              # when the pilot last heard of it
        self.mission = None             # as dicts, once whole
        self.fence = None
        self.params = {}                # FENCE_ENABLE, _TYPE and _ACTION


# How long a mission upload may go without progress before it is abandoned.
# The upload is a request/response conversation with the vehicle, and every
# step of it can be lost on a radio link. Without a deadline a single
# dropped packet left the upload half-finished forever, and because a
# half-finished upload blocks the next one, Start Mission stopped working
# for the rest of the session. Refreshed on every step, so a long mission
# over a slow link is never cut short - this is "no progress at all", not
# "total time".
MISSION_STEP_TIMEOUT_S = 10.0


class _TerrainLinkIO:
    """What a terrain upload needs from the link (see
    terrain_upload.TerrainUpload) - and the rule a second time, here at the
    link: terrain goes out only on the flight controller's own USB - or to
    ArduPilot's simulator, which cannot fly - and only while the aircraft
    is disarmed. A setting or a message rate the upload puts back goes out
    only there as well, armed or not."""

    def __init__(self, link):
        self._link = link

    def where(self):
        return self._link._terrain_where()

    def armed(self):
        return bool(self._link._was_armed)

    def send_terrain(self, fn):
        if self._link._was_armed or not self._link._terrain_where()[0]:
            return False
        return self._link._terrain_send(fn)

    def send_setting(self, fn):
        if not self._link._terrain_where()[0]:
            return False
        return self._link._terrain_send(fn)

    def progress(self, done, total, text):
        self._link.terrain_upload_progress.emit(int(done), int(total), text)

    def note(self, text):
        self._link._terrain_event(text, 6)

    def finished(self, ok, text):
        self._link._terrain_event(text, 6 if ok else 4)
        self._link.terrain_upload_finished.emit(bool(ok), text)


class MavlinkLink(QThread):
    # roll, pitch, yaw in radians
    attitude_update = Signal(float, float, float)
    # lat, lon (deg), relative altitude (m), heading (deg)
    position_update = Signal(float, float, float, float)
    # airspeed, groundspeed, climb rate (m/s)
    vfr_update = Signal(float, float, float, float)   # ..., throttle %
    # wind direction (deg, coming FROM), wind speed (m/s)
    wind_update = Signal(float, float)
    # generic dict for things like mode/armed/battery
    status_update = Signal(dict)
    # connected flag + human-readable message
    connection_status = Signal(bool, str)
    # human-readable feedback after sending a command (success or failure)
    command_feedback = Signal(str)
    # The mode asked for but not yet seen in a heartbeat, or "" when there
    # is nothing outstanding. Lets the panel show that a press was taken
    # and is being worked on, rather than looking as though it did nothing.
    mode_pending = Signal(str)
    # Raised when the vehicle has ACCEPTED a mission, so the map can stop
    # showing edited altitudes as pending. Deliberately driven by the
    # vehicle's acknowledgement rather than by us pressing send.
    mission_uploaded = Signal()
    mission_start_failed = Signal()     # a Start Mission that came to nothing
    # STATUSTEXT from the vehicle: message text, MAV_SEVERITY (0-7)
    status_text_update = Signal(str, int)

    # Where the aircraft is actually travelling, as opposed to where its
    # nose points. Both come off GLOBAL_POSITION_INT, which already carries
    # ground velocity - it was simply being dropped. The two differ by the
    # crab angle, which is what makes the wind's effect visible on the map.
    ground_track_update = Signal(float, float)   # course deg, groundspeed m/s

    # What the navigation controller is steering at. NAV_CONTROLLER_OUTPUT
    # was already being parsed for the Dist to WP readout; these are the
    # bearings in the same message.
    nav_target_update = Signal(float, float)     # bearing deg, distance m

    # Which mission item the aircraft is flying to. ArduPilot sends
    # MISSION_CURRENT on its own whenever the leg changes, so the map can
    # mark the active waypoint without the GCS tracking progress itself.
    mission_current_update = Signal(int)         # mission sequence number

    # Yaw rate, for drawing where the current turn leads.
    turn_rate_update = Signal(float)             # deg/s

    # Which way home lies, for the arrow on the compass. -1 when the vehicle
    # is close enough that the bearing is meaningless.
    home_bearing_update = Signal(float)          # deg, or -1
    home_in_doubt = Signal()        # a home change, and no word on it

    # Where the elevator is actually being held. In steady level flight
    # that position IS the balance: a nose-heavy aircraft carries up
    # elevator to stay level, a tail-heavy one carries down.
    #
    # This is read from the servo output rather than from the pitch
    # controller's integrator (PIDP.I) because SERVO_AUTO_TRIM, which many
    # ArduPilot aircraft fly with, slowly drains that integrator into the
    # servo trim. The integrator then settles back to zero on an aircraft
    # that is still out of balance, and reports nothing wrong. The servo
    # output carries the offset whichever place it ended up living in.
    elevator_update = Signal(float, float)   # us off centre, fraction of travel
    elevator_status = Signal(str)            # '' if usable, else why not

    # The pitch controller's integrator - PIDP.I in the dataflash log. This
    # is consulted first: while it is holding elevator it states the
    # balance directly. It goes quiet on an aircraft flying level on
    # autotrim alone, which is what the elevator reading above is for.
    # Needs GCS_PID_MASK bit 1, which is a vehicle-wide parameter.
    pitch_integrator_update = Signal(float)

    # TRIM_THROTTLE, the cruise power this airframe was trimmed for.
    trim_throttle_update = Signal(float)

    # Where home actually is, for the map marker - and how high it is,
    # which is what turns a waypoint's relative altitude into a height
    # above sea level that can be compared against the terrain there.
    home_position_update = Signal(float, float, float)  # lat, lon, alt AMSL

    # What the pack is doing right now, for the can-I-get-home estimate.
    # Current is the one that matters: consumed mAh says where you have
    # been, current says what the trip home will cost per second.
    battery_power_update = Signal(float, float)   # amps, consumed mAh

    # BATT_CAPACITY and BATT_LOW_MAH, read once on connect. The first is
    # what the pack holds, the second is the reserve the aircraft will
    # failsafe on - so arriving with less than that is not arriving.
    battery_limits_update = Signal(float, float)  # capacity mAh, low mAh
    # What the aircraft itself says of the pack: MAV_BATTERY_CHARGE_STATE, by
    # the limits set in it. 1 is fine, 2 low, 3 critical, 0 does not say.
    battery_state_update = Signal(int)
    # Whether it is in the air, by its own word.
    flying_update = Signal(bool)

    # Straight-line distance to home in metres. Already computed for the
    # telemetry row, but that one is a formatted string.
    home_distance_update = Signal(float)

    # SYS_STATUS's three sensor bitmasks, passed on whole rather than
    # picked apart here. Which bits matter is a question about what the
    # panel chooses to show, and that belongs with the panel.
    sensor_health_update = Signal(int, int, int)   # present, enabled, health

    # GPS_RAW_INT.fix_type. SYS_STATUS's GPS health bit says the receiver
    # is talking, which it goes on saying with no fix at all - so the fix
    # type is the number that actually answers "is the GPS working".
    # Fix type, satellites and HDOP together. A 3D fix on five
    # satellites with an HDOP of three is a fix, but it is not a healthy
    # GPS, and the systems strip is asked to tell the difference.
    gps_quality_update = Signal(int, int, float)   # fix, sats, hdop

    # Whether the aircraft says its fence is on, read from FENCE_ENABLE
    # rather than remembered from whatever was last pressed here.
    fence_enabled_update = Signal(bool)
    # Another fence_state(), with FENCE_ENABLE as it was: see _on_fence_word.
    fence_word_update = Signal()

    # TERRAIN_FOLLOW as the aircraft reports it, from any source: our own
    # write, the parameter window, or another ground station entirely.
    # The bool is the state; the second says whether a write of ours is
    # still outstanding, so the button can show it is working rather than
    # looking as though the press did nothing.
    terrain_follow_update = Signal(bool, bool)

    # The vehicle accepted a fence, so the map may stop showing it as
    # pending.
    fence_uploaded = Signal()
    # The upload did not get there, and why. Without this the map has
    # no way to know, and a fence that was never sent looks exactly
    # like one still being drawn.
    fence_failed = Signal(str)
    # What the aircraft has aboard, read whole: a PlanRead.
    plan_read = Signal(object)
    # A Change Altitude answered by the aircraft: taken, or refused.
    altitude_answered = Signal(bool)
    # The fence aboard, as check_fence read it, or None and why not.
    fence_checked = Signal(object, str)
    # The fence was to go on again, and the aircraft has not said that it is.
    fence_on_unanswered = Signal()
    # (accepted, the vehicle's own word for why) - so the map can put
    # a refused home marker back where it was.
    set_home_result = Signal(bool, str)
    # (received so far, how many the vehicle says there are)
    # done, total, and whether those are a percentage rather than a
    # count. A file transfer cannot know how many parameters are in the
    # file until it has decoded it, so it reports how much of the file
    # has arrived - which read as "100 of 100 parameters" until the
    # difference was said out loud.
    param_progress = Signal(int, int, bool)
    # {name: (value, mavlink type)} once the list is complete, or as
    # complete as it is going to get.
    params_ready = Signal(dict)
    # One of that list, heard since with another value: the loiter radius,
    # terrain following, or a change made by another ground station.
    param_changed = Signal(str, float)
    # One that ask_settings has asked for, as the aircraft says it.
    setting_read = Signal(str, float)
    # (written so far, how many were asked for)
    param_write_progress = Signal(int, int)
    # {name: (asked, got_back_or_None)} once every write has been
    # answered or given up on. got_back is None where nothing came
    # back at all, and can differ from asked where the aircraft
    # clamped the value to something it would accept.
    param_write_done = Signal(dict)
    # How hard the radio is working: bytes and messages a second each
    # way, and what fraction of the vehicle's frames never arrived.
    link_stats_update = Signal(dict)
    # What the aircraft says about the ground beneath it, and whether
    # it actually knows: spacing is the grid size of its terrain data
    # and comes back zero when it has none.
    vehicle_terrain_update = Signal(float, float, int)
    # Terrain Upload (see terrain_upload.py): squares done, squares in all,
    # and a line for the map's control; then whether it all went in and
    # read back as sent, and what happened.
    terrain_upload_progress = Signal(int, int, str)
    terrain_upload_finished = Signal(bool, str)

    # The five EKF variances, sent apart from the single worst-of figure
    # the HUD flag uses. Buried in that max() a variance can only say the
    # state estimate is unhappy; on their own they say which sensor is
    # upsetting it. -1 for any the message did not carry.
    ekf_variances_update = Signal(float, float, float, float, float)

    # What to ask for, in Hz, for everything the app actually displays.
    # ATTITUDE and GLOBAL_POSITION_INT are left out because the user sets
    # those two: they dominate the budget and they are what the 3D view
    # rides on.
    #
    # Anything NOT listed here and not in DISABLED_MESSAGES keeps whatever
    # rate the vehicle chose. The lists are derived from the message types
    # handled in _handle_message() - if you start consuming a new message,
    # add it here, and check it is not in the disable list below.
    SUPPORTING_RATES = {
        "VFR_HUD": 2.0,                 # airspeed, altitude, climb
        "SYS_STATUS": 1.0,              # battery voltage, sensor health
        "GPS_RAW_INT": 1.0,             # satellite count, HDOP
        "NAV_CONTROLLER_OUTPUT": 2.0,   # wp distance and the map's bearings
        "WIND": 1.0,                    # compass wind arrow
        "TERRAIN_REPORT": 1.0,          # terrain altitude, and the FPV camera height
        "BATTERY_STATUS": 0.5,          # consumed mAh
        "EKF_STATUS_REPORT": 0.5,       # EKF indicator
        "VIBRATION": 0.5,               # vibe indicator
        "SCALED_PRESSURE": 0.5,         # QNH
        "MISSION_CURRENT": 1.0,         # which waypoint is being flown to
        "RANGEFINDER": 1.0,
        "DISTANCE_SENSOR": 0.5,
    }

    # Streamed by ArduPilot but never read by this app. On a link with
    # bandwidth to spare these are harmless; on a slow RC link they crowd
    # out the messages that matter, and the radio drops whatever overflows
    # without caring which. Measured on ArduPlane 4.8: these accounted for
    # roughly three quarters of the default stream.
    # SRV_Channel::Aux_servo_function_t values.
    SERVO_FUNCTION_ELEVATOR = 19
    # Aircraft that mix pitch across a pair of surfaces: the pitch being
    # held is the common mode of the two, not one channel's offset. Rather
    # than report a number that means something else, these say so.
    SERVO_FUNCTION_MIXED = {77: "elevon", 78: "elevon",
                            79: "V-tail", 80: "V-tail"}
    # A centred surface, and the reference the number is quoted against.
    SERVO_NEUTRAL_US = 1500.0
    SERVO_SCAN_CHANNELS = 16
    # Twelve passes WITHOUT PROGRESS, three seconds apart, rather than
    # twelve passes in total. The reads are sequential - the elevator's
    # trim cannot be asked for until its channel is known - so a flat
    # budget can be spent entirely on the first step and leave nothing
    # for the rest, which is exactly what a lossy link makes happen. Any
    # answer at all resets the count, so it keeps going while it is
    # getting somewhere and gives up only on real silence.
    # A mode change is one COMMAND_LONG, and on a link that is dropping
    # packets one is easy to lose - the button goes nowhere and the only
    # way to tell is that nothing happens, so the pilot presses again.
    # MavGCS repeats it instead, until a heartbeat comes back in that mode.
    #
    # Ten seconds, and no longer, for two reasons. A dropout that outlasts
    # it is a bigger problem than a missed mode change. And the pilot has
    # a mode switch on the transmitter: repeating for minutes could put
    # the aircraft back into a mode they had just taken it out of by hand,
    # which is the one thing this must never do.
    MODE_RETRY_EVERY_S = 1.0
    MODE_RETRY_FOR_S = 10.0

    PARAM_RETRY_EVERY_S = 3.0
    PARAM_RETRY_MAX = 12

    DISABLED_MESSAGES = (
        "SIMSTATE", "ESC_TELEMETRY_1_TO_4", "AOA_SSA", "AHRS", "AHRS2",
        "RAW_IMU", "SCALED_IMU2", "SCALED_IMU3", "SCALED_PRESSURE2",
        "SERVO_OUTPUT_RAW", "RC_CHANNELS", "MEMINFO", "POWER_STATUS",
        "LOCAL_POSITION_NED", "POSITION_TARGET_GLOBAL_INT", "SYSTEM_TIME",
    )

    def __init__(self, connection_string="udpin:0.0.0.0:14550", parent=None,
                 attitude_hz=4.0, position_hz=2.0, full_telemetry=False,
                 usb_check=None):
        """
        connection_string examples:
          "udpin:0.0.0.0:14550"   -> listen for incoming UDP packets on 14550
                                      (typical when the vehicle/companion
                                      computer streams telemetry TO you)
          "udpout:192.168.1.50:14550" -> actively connect out to a UDP endpoint
          "tcp:192.168.1.50:5760"     -> TCP connection
          "com3:57600" / "/dev/ttyUSB0:57600" -> serial telemetry radio
        """
        super().__init__(parent)
        self.connection_string = connection_string
        self._running = True
        # True only while the opening socket connect is in progress - the
        # one stretch of this thread's life that cannot notice _running.
        self._connecting = False
        # The mode asked for and not yet confirmed by a heartbeat, with
        # when to send it again and when to stop trying. See set_mode.
        self._mode_wanted = None
        self._mode_retry_next = 0.0
        self._mode_retry_until = 0.0
        # The aircraft's mode by its last heartbeat, and what it was when
        # the outstanding mode was asked for - so a change made some other
        # way, by the pilot's switch or a failsafe, can be told from a
        # request that was lost. See _note_vehicle_mode.
        self._vehicle_mode = None
        self._mode_before = None
        # What has been sent from here that can change it, {mode: when}, the
        # mode the pilot knows of, and one heard only once so far. See
        # _tell_mode_change.
        self._modes_asked = {}
        # When it was last heard in each mode, and when a mode was last pressed.
        self._modes_heard = {}
        self._mode_pressed_at = 0.0
        self._mode_known = None
        self._mode_news = None
        # A speed on its way, (m/s, when): see COMMAND_ACK.
        self._speed_asked = None
        # And until when, and for a new loiter radius: see _drive_orders.
        self._speed_order = self._radius_order = None
        # See _note_gps_fix.
        self._gps_had_fix = False
        self._gps_lost_at = None
        self._gps_lost_said = False
        # TERRAIN_FOLLOW: what the aircraft last said, and what we have
        # asked it to be and not yet seen echoed. See set_terrain_follow.
        self._terrain_follow = None
        self._tf_wanted = None
        self._tf_retry_next = 0.0
        self._tf_retry_until = 0.0
        # The connection orders go out on. None until an aircraft was heard:
        # see _run_link, which has it in _unheard until then.
        self.master = None
        self._unheard = None
        # mav.xxx_send() ends up doing a single socket write, but it's
        # called both from this thread's heartbeat loop and from the GUI
        # thread (fly_to, send_arm) - a lock keeps those from interleaving.
        # Re-entrant because of _on_link: with several links, sending down
        # one in particular means pointing self.master at it for the length
        # of a call that takes this lock itself, and nothing else may send
        # while it is pointed there.
        self._send_lock = threading.RLock()
        # Several links to the one aircraft - see add_link. Nothing here is
        # used until a second link is asked for: with one link the thread
        # reads self.master directly, exactly as it always has.
        self._multi = False
        self._links = []                # _Link, in the order added
        self._active_link = None
        self._vehicle = (0, 0)          # the aircraft's system and component
        # (link, connection, frame, error, when it arrived)
        self._rx = queue.Queue()
        self._link_lock = threading.Lock()
        self._add_requests = []         # from the GUI thread
        # Terrain Upload: the one running, if any; what the GUI asked for,
        # waiting for this thread; and whether each link is the flight
        # controller's own USB, worked out once per link per upload.
        # usb_check is for tests, which have no flight controller to plug
        # in: the app always gets the real one.
        self._terrain_upload = None
        self._terrain_cmds = []
        self._usb_known = {}
        self._usb_check = usb_check or terrain_upload.flight_controller_usb
        self._vehicle_heard = False
        # Whether the aircraft is ArduPilot's simulator (SITL): it has
        # settings a flight controller does not - see
        # _request_simulator_check. Tied to what answered - the connection
        # and, on a listening UDP link, the one device sending to it - and
        # to it not going quiet since: see _simulator_holds.
        self._simulator = False
        self._simulator_peer = None
        self._simulator_asks_left = 0
        self._simulator_ask_at = 0.0
        # When the aircraft's own heartbeat last came on the link in use.
        self._vehicle_hb_at = 0.0
        self._remove_requests = []      # likewise
        self._choice_requests = []      # likewise; "" means automatic
        # The link the user picked by hand, as its connection string - or
        # None, and the chooser picks. See _follow_choice.
        self._chosen = None
        self._opened = []               # from the opening threads
        self._chooser = multilink.LinkChooser()
        self._links_eval_at = 0.0
        self._links_hb_at = float("-inf")   # by time.monotonic()
        self._links_log_at = 0.0
        self._link_bytes_last = None    # (connection, time, rx, tx)
        # State for values MAVLink doesn't hand us directly - we compute
        # these ourselves from other messages (see run()).
        self._attitude_hz = attitude_hz
        self._position_hz = position_hz
        # Finding which output drives the elevator, and how it is set up.
        # Every one of these is a parameter READ: unlike the PID mask this
        # replaced, nothing about the vehicle's configuration is changed,
        # so nothing has to be put back when the link closes.
        self._want_elevator = False
        # GCS_PID_MASK is vehicle-wide, not a per-link stream rate: turning
        # it on affects every ground station talking to this aircraft. The
        # value found on arrival is remembered and put back when the link
        # closes, and only the pitch bit is ever touched.
        self._pid_mask_original = None
        self._pid_mask_current = None
        # What we have asked the aircraft to hold, until it echoes back
        # that value. A PARAM_SET is not acknowledged, so without this a
        # write lost in the air is indistinguishable from one that landed.
        self._pid_mask_wanted = None
        self._pid_mask_sent_at = 0.0
        self._elevator_ch = None            # 1-based servo output
        self._elevator_mixed = False        # elevons or a V-tail instead
        self._elevator_half_us = 400.0      # (MAX-MIN)/2, refined on arrival
        self._elevator_min = None
        self._elevator_max = None
        self._elevator_reversed = False
        # "auto" trusts SERVOn_REVERSED. Measured against ArduPlane 4.8:
        # with REVERSED=1 a nose-up demand comes out BELOW centre, with
        # REVERSED=0 above it, so the parameter alone decides the sign.
        # The override exists for an airframe wired in some way the
        # parameter does not describe.
        self._elev_dir_override = "auto"
        self._elevator_trim = None
        self._servo_scan_seen = set()
        # Parameter reads are fire-and-forget. On a link losing most of
        # its packets a single request often goes unanswered, so what has
        # not come back is asked for again - see _retry_missing_params.
        # Our own sequence accounting; see _count_sequence for why
        # pymavlink's cannot be used over UDP.
        self._seq = multilink.SequenceCounter()
        self._param_retry_next = 0.0
        self._param_retries = 0
        self._param_progress = None
        self._trim_throttle = None
        self._batt_params = {}
        # {battery id: [reports heard, has a current sensor]}
        self._batteries = {}
        self._battery_states = {}       # id -> (charge state, when)
        self._settings_asked = frozenset()  # by ask_settings
        # Reads made on connecting and still unanswered: _ask_limits_again.
        self._limits_tries = 0
        self._limits_next = 0.0
        self._home_alt = None       # metres AMSL, from HOME_POSITION
        # Until when to go on asking where a home just changed is, and when
        # next. See _drive_home.
        self._home_until = None
        self._home_next = 0.0
        # When to ask again, for as long as it is not known at all. None: it
        # is known, or the aircraft says that it has none.
        self._home_ask_next = None
        # A home change without an answer: it may be the old one or the new.
        self._home_open = self._home_unheard = False
        self._full_telemetry = full_telemetry
        self._home_lat = None
        # Arming is when ArduPilot sets home, so an arm is the cue to ask
        # again rather than trust that the announcement reached us.
        self._was_armed = False
        # What the aircraft's own heartbeats say, the one that made the
        # connection included - for _set_pid_mask. _was_armed is behind it
        # by a heartbeat on connecting: the moments above are transitions.
        self._heard_armed = False
        # The aircraft's clock, which only a restart sets back.
        self._boot_ms = None
        self.restarts = 0               # of the aircraft, for the AI Helper
        self.mission_over = False       # by its own word, for the same
        # How many items the aircraft says its mission has, home not among
        # them; None while it has not said. See _note_mission_total.
        self.mission_total = self._total_said = None
        # Whether the window was last told CONNECTED. See _tell_carried.
        self._said_connected = False
        self._home_lon = None
        self._last_amsl_alt_m = None  # from GLOBAL_POSITION_INT.alt (AMSL)
        self._gps_fix_type = None  # from GPS_RAW_INT.fix_type, used by the EKF status color
        self._clear_mission_deadline = None  # time.time() deadline for clear_mission()'s deferred send
        self._clear_answer_by = None   # and for the aircraft's answer to it
        self._clear_refused = False    # which may have been a refusal
        # Long messages still arriving: see _gather_text.
        self._texts = {}

        # Multi-waypoint mission upload state machine (see
        # upload_and_start_mission() and the MISSION_* handlers in run()).
        self._mission_pending = None   # list of (lat, lon, alt) once upload starts
        self._mission_deadline = None  # give up if the vehicle stops responding
        self._mission_restart = True   # False when updating a mission in flight
        self._rtl_over_start = False   # see RTL_MODES
        # Whether the aircraft was armed as Start Mission was pressed, and
        # whether it was disarmed and in AUTO. See upload_and_start_mission.
        self._start_armed = False
        self._auto_on_ground = False
        self._mission_state = None     # None | 'awaiting_clear_ack' | 'uploading'
        # Which list the vehicle is being sent: the flight plan or the
        # fence. They share this one state machine and the same protocol,
        # separated only by the mission_type field - so every send and
        # every reply has to agree about which is in flight, or a fence
        # upload would be answered out of the waypoint list.
        self._mission_kind = "mission"   # 'mission' | 'fence'
        self._fence_params = {}          # FENCE_* read once on connect
        # An enable waiting on FENCE_TYPE, and an enable waiting
        # to be confirmed. Both are deadlines run() watches.
        self._fence_enable_pending = None
        self._fence_confirm_deadline = None
        # A PARAM_REQUEST_READ can be lost as easily as anything else, and
        # losing it is what sends the enable down the polygon-only path.
        # One more ask costs three small packets.
        self._fence_read_retry = None
        # A polygon added to a fence that was already on: whether the
        # aircraft still has to be told to enforce it, and the tries left.
        # See _drive_fence_enforce.
        self._fence_enforce_needed = False
        self._fence_enforce_tries = 0
        self._fence_enforce_next = 0.0
        # Until when FENCE_ENABLE coming back as 1 is the answer to our own
        # asking. Gone the moment the fence is switched off again.
        self._fence_asked_until = None
        # The polygon was added to FENCE_TYPE while the fence was on, by
        # whatever hand, and nothing has made the aircraft take it in since.
        self._fence_polygon_late = False
        # Whether any fence is in force, by the aircraft's own word, what it
        # said last, and from when on that counts. See _on_fence_word.
        self._fence_word = None
        self._fence_word_seen = None
        self._fence_word_from = 0.0
        # An ON of ours that was never answered, and until when to wait for
        # that word before saying that the fence is off. See _tell_fence_off.
        self._fence_on_unheard = False
        self._fence_off_tell_at = None
        # Our last word on the fence was fence_on_again, still unanswered.
        self._fence_again = False
        # And that was told, and the aircraft has not spoken of it since.
        self.fence_on_unsure = False
        self._fence_forgotten = False
        # It has none at all, by its own word: see _note_no_fence.
        self.fence_gone = False
        self._no_fence_said = None
        # When it last said that it knows where it is; None if it does not.
        self._placed_at = None
        # The points of a fence being cleared, until they are gone.
        self._fence_drop = None
        # A Read in progress, and one that is whole and not on the map yet.
        self._plan_result = None
        # Landed since it was last given a mission: the place it remembers in
        # that one is the last flight's.
        self._place_is_old = False
        # The aircraft has dropped the fence it held to make room for one
        # that has not been accepted yet: it certainly has none.
        self.fence_wiped = False
        # How often the last corner of the fence has gone out since the
        # aircraft last said that it holds none, and whether it may have a
        # fence that failed all the same. See _fence_certainty.
        self._fence_last_sent = 0
        self.fence_unsure = False
        # Whether the last item of the upload in progress has gone out.
        self._mission_all_sent = False
        # Answers still owed to a Change Altitude pressed during it, and
        # until when to wait to see whose answer the last one was.
        self._alt_acks_due = 0
        self._late_items = None
        self._late_until = 0.0
        self._mission_item_sent = False
        # How often the last item of the mission has gone out.
        self._mission_last_sent = 0
        # The positions of the mission the aircraft last accepted, while its
        # place in that one still means something. See keep_place.
        self._mission_aboard = None
        # The same mission as [(lat, lon, type), ...] for as long as the
        # aircraft holds it, landed or not: what ACT may name a waypoint of.
        self._mission_items = None
        # The waypoint ACT asked for and not yet confirmed, which one was
        # being flown to then, and when to ask again and when to stop. See
        # fly_to_mission_item.
        self._wp_wanted = None
        self._wp_before = None
        self._wp_retry_next = 0.0
        self._wp_retry_until = 0.0
        # ACT given up on, until the aircraft is heard on that waypoint
        # after all: see _drive_late_waypoint. And where it was as it last
        # named the waypoint it was flying to.
        self._wp_late = None
        self._leg_fix = None
        self._mission_now = None        # by the aircraft's last word
        self._mission_heard_at = 0.0    # and when that was
        # The waypoint the aircraft was on when a mission just sent was to
        # begin at 1, until it is seen to: see _drive_begin.
        self._begin_from = None
        self._begin_sent = 0.0
        self._begin_until = 0.0
        self._begin_by = "Start Mission"
        self._begin_near = False
        # {number: (lat, lon)} of the waypoints an Update brings to another
        # place, where the aircraft has them until then. And a _Turn, until
        # it is known not to fly to one of those. See _drive_turn.
        self._mission_moved = {}
        self._turn = None
        self._goal = None               # (when, lat, lon, metres AMSL) of
        self._goal_asked = 0.0          # where it says it flies to
        # A Change Altitude in AUTO: (metres, home's height then, when), for
        # as long as the aircraft is on that leg.
        self._leg_alt = None
        self._home_amsl = None          # home's height, by its position
        # A mission upload: when to send again what it may be waiting for,
        # whether that was done, how often the whole of it may yet be, and
        # whether the aircraft can have it. See _drive_upload.
        self._upload_next = float("inf")
        self._upload_again = False
        self._upload_rounds = 0
        self._mission_was_sent = False
        self._clear_is_refused = False
        self._place_lost = False        # by the clear before an Update
        # A Fly to Here, a Change Altitude and the AUTO after a Start
        # Mission, not answered yet.
        self._goto = None
        self._alt_order = None
        self._auto_order = None
        # By when the aircraft is to have said its mode, for that AUTO; and
        # the modes it may be in. See _start_after_word.
        self._auto_due = None
        self._start_modes = ()
        # (mission aboard, its items) while a Start Mission has certainly
        # not touched the one being flown, and whether the last to fail had
        # not. See upload_and_start_mission.
        self._start_keeps = None
        self.old_mission_kept = False
        # Other aircraft heard here: id -> when first, and None once ours was
        # heard well after that.
        self._others = {}
        self._fix = None                # where the aircraft last was,
        self._fix_at = 0.0              # and when
        self._fix_speed = 0.0           # over the ground, m/s
        self._fix_told = None           # by its clock: (ms, place, speed)
        # When the aircraft last sent anything, and since when it has not,
        # once that has been said.
        self._heard_at = 0.0
        self._heard_mono = None         # the same, for heard_ago
        self._silent_since = None
        # Of each kind in SHOWN_DATA: when it last came, and for how many
        # seconds it could have come since and did not. See _note_old_data.
        self._shown_at = {}
        self._shown_missed = {}
        self._shown_old = set()         # said to be old
        self._old_looked = None
        # When each kind of message last came, how often what stopped has
        # been asked for, and when next. See _drive_data_again.
        self._kinds_at = {}
        self._data_asks = 0
        self._data_next = None
        self._data_fine_at = 0.0
        self._data_asked_at = float("-inf")
        # The aircraft's own clock in its last attitude. Of each attitude
        # since the last look: when it came, less that clock; the least that
        # has been; by how much the last ones were later; since when that is
        # too much, whether it has been said, and what was asked about it.
        # See _note_late.
        self._attitude_ms = None
        self._offsets = []
        self._soonest = None
        self._behind = 0.0
        self._late_since = None
        self._late = False
        self._time_asks = []
        # Kept so a failed upload can be tried again without making
        # the pilot draw the whole thing a second time.
        self._fence_retry_left = 0
        self._fence_retry_points = None
        # The full parameter list, while it is arriving.
        self._params = {}            # name -> (value, type)
        self._param_index = {}       # index -> name, to spot the gaps
        self._param_total = None     # what the vehicle says there are
        self._param_quiet_at = None  # when to chase what is missing
        self._param_chasing = False  # asked for one by one, not as a list
        self._param_rounds = 0       # how many times we have chased
        self._param_active = False
        self._param_seen = 0
        self._ftp = None                # a parameter transfer in progress
        self._ftp_progress_at = 0.0
        self._param_list_requests = 0
        # Writes still waiting for the aircraft to echo them back:
        # name -> [wanted, type, tries so far, when to retry].
        self._param_writes = {}
        self._param_write_results = {}
        self._param_write_total = 0
        # Last reading of pymavlink's own counters, so the meter can
        # report a rate rather than a total.
        self._stats_at = None
        self._stats_last = None

    def run(self):
        try:
            self._run_link()
        finally:
            # A terrain upload still running: put back what it changed on
            # the aircraft while the link is still open, and say how far it
            # got - no waiting for an answer on the way out.
            if self._terrain_upload is not None:
                try:
                    self._terrain_upload.close("the link was closed")
                except Exception:
                    pass
                self._terrain_upload = None
            # Hand the vehicle back as we found it. Stream rates live in the
            # autopilot, not here, so anything we asked for outlives this
            # process: close the app, downgrade it, and the vehicle is still
            # sending the reduced set with nothing left to explain why. Best
            # effort - on a link that has already dropped this goes nowhere,
            # and that is fine.
            self._restore_pid_mask()
            self._restore_default_rates()
            # The thread owns the connection and closes it on its own way
            # out. Closing it from stop() instead meant the socket could be
            # pulled out from under this thread while it was still reading,
            # since stop() only waited a couple of seconds before giving up.
            master, self.master = self.master, None
            # Every link this thread opened, not only the one in use - and
            # each just once, since the one in use is in the list as well.
            closed = set()
            for conn in [master, self._unheard] + [
                    link.conn for link in self._links]:
                if conn is None or id(conn) in closed:
                    continue
                closed.add(id(conn))
                try:
                    conn.close()
                except Exception:
                    pass

    def _run_link(self):
        # Load the FTP support now, on this thread, rather than when the
        # user first presses GET PARAMS. It costs about two hundred
        # milliseconds the first time, and there it lands on the interface
        # thread between showing the progress window and painting it -
        # leaving a bare white rectangle on screen for exactly that long.
        # Here it is free: this thread is about to sit waiting on a socket.
        try:
            import pymavlink.mavftp        # noqa: F401
        except Exception:
            pass                # absent or broken; the caller handles it

        try:
            # Marked so stop() knows not to sit waiting for a thread that
            # is inside a socket connect and cannot see _running.
            self._connecting = True
            try:
                # Not self.master yet. Everything that sends goes by that,
                # and with no aircraft heard there is none to send to: an
                # order pressed now went to every one on the link, and ARM
                # and TAKEOFF were obeyed with nothing connected here. So it
                # is refused, RTL too (the user's decision, 2027-01-01).
                conn = self._unheard = _open_mavlink_connection(
                    self.connection_string)
            finally:
                self._connecting = False
            # A TCP link closed from the far end must fail rather than go
            # quiet - see _fail_on_eof. Nothing changes for any other kind.
            self._fail_on_eof(conn)

            # Announce ourselves BEFORE the first read. On an outgoing UDP
            # connection ("udpout:") pymavlink never binds the socket, and
            # Windows fails a recv on an unbound UDP socket outright with
            # WSAEINVAL 10022 ("an invalid argument was supplied") instead
            # of just blocking as POSIX does - so the very first read threw
            # before any telemetry could arrive. Sending first implicitly
            # binds the socket and clears that. It's also what a WiFi
            # telemetry bridge needs anyway: those only start streaming back
            # once they've heard from us (see the heartbeat loop below).
            try:
                with self._send_lock:
                    conn.mav.heartbeat_send(
                        mavutil.mavlink.MAV_TYPE_GCS,
                        mavutil.mavlink.MAV_AUTOPILOT_INVALID,
                        0, 0, 0,
                    )
            except Exception:
                pass

            self.connection_status.emit(False, "Waiting for heartbeat...")
            # Deliberately NOT wait_heartbeat(timeout=30): that blocks the
            # whole 30s with no way to interrupt it, so a Disconnect (or a
            # reconnect elsewhere) during it left this thread running long
            # after stop() returned - still wired to the GUI, pushing stale
            # status into it. Polling in one-second slices lets stop() take
            # effect almost immediately.
            hb = None
            deadline = time.time() + 30
            while self._running and time.time() < deadline:
                try:
                    hb = conn.recv_match(
                        type="HEARTBEAT", blocking=True, timeout=1)
                except OSError as e:
                    # As in the loop below: a bridge that is not listening
                    # yet, which is what this is waiting for.
                    if not (getattr(e, "winerror", None) == 10054
                            and isinstance(conn, mavutil.mavudp)):
                        raise
                    hb = None
                    time.sleep(0.5)
                if hb is None and not getattr(conn, "udp_server", True):
                    # On an outgoing UDP link nothing comes before the bridge
                    # has heard from us, and the heartbeat before this one
                    # may have gone to nobody. Only Windows says so.
                    with self._send_lock:
                        conn.mav.heartbeat_send(
                            mavutil.mavlink.MAV_TYPE_GCS,
                            mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
                    continue
                # Only a real flight controller can be the vehicle. Our own
                # heartbeat comes back off SITL/MAVProxy, another GCS may
                # share the port, and a real airframe has companions,
                # gimbals and radios heartbeating too - locking onto any of
                # those aims every command at it and, worse, makes the
                # filter below discard the vehicle's own heartbeats.
                if hb is not None and not _is_vehicle_heartbeat(hb):
                    hb = None
                    continue
                if hb is not None:
                    break
            if not self._running:
                return
            if hb is None:
                self.connection_status.emit(
                    False, "Connection failed: nothing heard from the "
                    "aircraft in 30 s (no heartbeat received)")
                return
            # wait_heartbeat() in this pymavlink version doesn't populate
            # target_component itself (only target_system gets locked onto
            # the first vehicle heartbeat internally) - set both explicitly
            # from the heartbeat we just got, since the HEARTBEAT filter
            # below and every command_long_send() call rely on them being
            # the real autopilot's ids, not the (0, 0) default.
            conn.target_system = hb.get_srcSystem()
            conn.target_component = hb.get_srcComponent()
            self.master, self._unheard = conn, None
            self._vehicle_heard = True
            self._vehicle_hb_at = self._heard_at = time.time()
            self._heard_mono = time.monotonic()
            # Before anything is asked: connected to in the air, it is armed
            # already, and the balance check's one write is for the ground.
            self._heard_armed = bool(
                hb.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
            self._said_connected = True
            self.connection_status.emit(
                True,
                f"Connected (sysid={self.master.target_system}, "
                f"compid={self.master.target_component})",
            )
            # HOME_POSITION is usually only sent once (at boot or arming),
            # so ask for it explicitly in case we connected after that -
            # needed for the "Dist to Home" calculation.
            self._home_ask_next = time.time() + self.HOME_ASK_EVERY_S
            with self._send_lock:
                self.master.mav.command_long_send(
                    self.master.target_system,
                    self.master.target_component,
                    mavutil.mavlink.MAV_CMD_GET_HOME_POSITION,
                    0, 0, 0, 0, 0, 0, 0, 0,
                )
            self.apply_stream_rates()
            self._request_battery_limits()
            self._request_fence_params()
            self._request_terrain_follow()
            self._request_simulator_check()
            self._limits_tries = self.LIMITS_TRIES
            self._limits_next = time.time() + self.LIMITS_EVERY_S
            self._param_retries = 0
            self._param_retry_next = time.time() + self.PARAM_RETRY_EVERY_S
            if self._want_elevator:
                self._scan_servo_functions()
                self._request_pid_mask()
                self._request_trim_throttle()
        except Exception as e:
            why = why_not_open(e, self.connection_string)
            self.connection_status.emit(
                False, f"Connection failed: {why} ({e})" if why
                else f"Connection failed: {e}")
            return

        last_heartbeat_sent = float("-inf")

        while self._running:
            # Announce ourselves as a GCS once a second. For WiFi bridges
            # (ESP32/ESP8266-based modules, which is what most "ELRS module
            # hosts WiFi + MAVLink" setups use under the hood) this is also
            # what makes the module start unicasting telemetry back to us -
            # it's listening on UDP and won't send anything until it has
            # received a packet from our address.
            #
            # Paced by a clock that nobody sets. The PC's own was set back
            # by N seconds in flight, and the aircraft heard nothing from
            # here for N seconds: enough for its GCS failsafe, where on.
            now, beat = time.time(), time.monotonic()
            if beat - last_heartbeat_sent > 1.0:
                try:
                    with self._send_lock:
                        self.master.mav.heartbeat_send(
                            mavutil.mavlink.MAV_TYPE_GCS,
                            mavutil.mavlink.MAV_AUTOPILOT_INVALID,
                            0, 0, 0,
                        )
                except Exception:
                    pass
                last_heartbeat_sent = beat

            # Several links: links asked for, links opened, heartbeats on
            # the ones not in use, and which one should be. Returns at once
            # while there is only the one link.
            self._links_tick(now)

            # Chase up the parameter reads the balance check depends on.
            # Only while it is switched on, only until they arrive, and
            # only a bounded number of times - then say so, because a
            # readout that never fills in should tell you it gave up
            # rather than look like it is still trying.
            # A mode press that the link swallowed, sent again.
            self._drive_mode_request(now)
            # And for a waypoint asked for with ACT.
            self._drive_waypoint_request(now)
            # And for the ends of a mission upload.
            self._drive_upload(now)
            # And for a mission just sent, to be flown from its beginning.
            self._drive_begin(now)
            # And for a waypoint moved while it is being flown to.
            self._drive_turn(now)
            # And for a Fly to Here; and a word about what got no answer.
            self._drive_orders(now)
            # And where a home just changed is now.
            self._drive_home(now)
            # And for its data, when that has stopped.
            self._drive_data_again()
            # And the same for a terrain-following press.
            self._drive_terrain_follow(now)
            # And for a polygon added to a fence that was already on.
            self._drive_fence_enforce(now)
            # And for the points of a fence being cleared.
            self._drive_fence_drop(now)
            # And for what a Clear has left, if its answer may be another's.
            self._drive_clear_count(now)
            # And for what is aboard, while that is being read.
            self._drive_plan_read(now)
            # What the aircraft was asked on connecting and never answered.
            self._ask_limits_again(now)
            # A terrain upload, if one is running or was asked for.
            self._drive_terrain_upload(now)
            # A long message whose last piece never came.
            if self._texts:
                self._say_unfinished_texts(now)

            if self._ftp is not None:
                self._drive_param_ftp(now)

            if (self._want_elevator and not self._was_armed
                    and now >= self._param_retry_next):
                if self._retry_missing_params():
                    self._param_retries += 1
                    if self._param_retries >= self.PARAM_RETRY_MAX:
                        self._param_retry_next = float("inf")
                        missing = []
                        if self._elevator_ch is None:
                            missing.append("which output is the elevator")
                        if self._pid_mask_current is None:
                            missing.append("GCS_PID_MASK")
                        elif self._pid_mask_wanted is not None:
                            missing.append("the GCS_PID_MASK write")
                        if missing and not self._no_elevator():
                            self.elevator_status.emit(
                                "no answer from the aircraft for %s - too "
                                "much of the link is being lost"
                                % " and ".join(missing))
                    else:
                        self._param_retry_next = now + self.PARAM_RETRY_EVERY_S
                else:
                    self._param_retry_next = float("inf")

            # A mission upload that has stopped making progress is dead:
            # release it so the next Start Mission isn't refused as "already
            # in progress" for the rest of the session.
            if (
                self._mission_state is not None
                and self._mission_deadline is not None
                and now >= self._mission_deadline
            ):
                was_fence = self._mission_kind == "fence"
                restart = self._mission_restart
                self._mission_state = None
                self._mission_pending = None
                self._mission_deadline = None
                self._mission_kind = "mission"
                if was_fence:
                    # Saying "try Start Mission again" for a fence sent the
                    # pilot to the wrong button entirely.
                    if self._fence_retry_left > 0 and self._fence_retry_points:
                        self._fence_retry_left -= 1
                        self.command_feedback.emit(
                            "No reply to the fence upload - trying again")
                        self.upload_fence(self._fence_retry_points,
                                          _retry=True)
                    else:
                        self.command_feedback.emit(
                            "Fence upload failed - no reply from the vehicle. "
                            + self._fence_certainty())
                        self.fence_failed.emit("no reply from the vehicle")
                else:
                    self.command_feedback.emit(
                        # The last item has gone out: the aircraft can have
                        # the mission, and only its answer be lost.
                        ("Mission not confirmed - the aircraft MAY have it. "
                         if self._mission_was_sent else
                         "Mission upload timed out - no reply from the "
                         "vehicle. ")
                        + ("Try Start Mission again." if restart
                           else "Press Update again.")
                    )
                    if restart:
                        # Together: Clear, on the window's thread, forgets
                        # the same three.
                        with self._send_lock:
                            if self._old_mission_is_aboard():
                                (self._mission_aboard,
                                 self._mission_items) = self._start_keeps[1:]
                                self.old_mission_kept = True
                            self._start_keeps = None
                        self.mission_start_failed.emit()

            # Halfway through the wait with still no answer: ask once more
            # before falling back to the lossy path.
            if (self._fence_read_retry is not None
                    and now >= self._fence_read_retry):
                self._fence_read_retry = None
                if self._fence_params.get("FENCE_TYPE") is None:
                    self._request_fence_params()

            # An enable that was waiting to learn FENCE_TYPE. Going ahead
            # without it is the lesser evil - the pilot asked for a fence -
            # but it has to be said plainly, because it turns off whatever
            # else the mask held.
            if (self._fence_enable_pending is not None
                    and now >= self._fence_enable_pending):
                self._fence_enable_pending = None
                self._fence_read_retry = None
                self.command_feedback.emit(
                    "No answer on FENCE_TYPE - enabling the polygon fence "
                    "only. Any altitude or circle fence set on the aircraft "
                    "is switched off by this.")
                self._apply_fence_enabled(True)

            # (Below 0: the PC's clock was set back.)
            if (self._stats_at is None or not 0.0 <= now - self._stats_at
                    < self.LINK_STATS_INTERVAL_S):
                self._emit_link_stats(now)

            if self._param_writes:
                self._check_param_writes(now)

            # The parameter stream has gone quiet: chase the gaps, or
            # settle for what arrived.
            if (self._param_quiet_at is not None
                    and now >= self._param_quiet_at):
                self._param_stream_quiet()

            # A fence parameter the aircraft never echoed back.
            if (self._fence_confirm_deadline is not None
                    and now >= self._fence_confirm_deadline):
                self._fence_confirm_deadline = None
                self.command_feedback.emit(
                    "The aircraft did not confirm the fence setting - "
                    "do not rely on the fence. Check FENCE_ENABLE.")
                if (self._fence_again
                        or self._fence_asked_until is not None):
                    self._ask_after_fence_again(now)
                elif (self._fence_forgotten
                        and "FENCE_ENABLE" not in self._fence_params):
                    # Clear after that, and no answer to it either.
                    self._ask_fence_enable(now)
            tell_at = self._fence_off_tell_at   # read once: see MISSION_ACK
            if tell_at is not None and now >= tell_at:
                self._tell_fence_off()

            # Deferred half of clear_mission() (see there for why) - fires
            # once the LOITER mode switch it requested has had time to take
            # effect. Checked here in the background thread's own loop
            # rather than blocking the GUI thread that called clear_mission().
            if self._clear_mission_deadline is not None and now >= self._clear_mission_deadline:
                self._clear_mission_deadline = None
                try:
                    with self._send_lock:
                        self.master.mav.mission_clear_all_send(
                            self.master.target_system,
                            self.master.target_component,
                        )
                    # Said to be cleared when the aircraft says so: see
                    # MISSION_ACK. The clear can be lost, and is refused if
                    # the LOITER before it was.
                    self._clear_refused = False
                    self._clear_answer_by = now + self.CLEAR_ANSWER_S
                except Exception as e:
                    self.command_feedback.emit(f"Failed to clear mission: {e}")

            if self._clear_answer_by is not None and now >= self._clear_answer_by:
                self._clear_answer_by = None
                self.command_feedback.emit(
                    "The aircraft did not clear its mission - it keeps it "
                    "in AUTO. Change the mode, then hold Clear again."
                    if self._clear_refused and not self._was_armed
                    and self._vehicle_mode == "AUTO" else
                    "The aircraft did not clear its mission - it still has "
                    "it. Hold Clear again." if self._clear_refused else
                    "No answer to the clear - the aircraft may still have "
                    "its mission. Hold Clear again.")

            if self._multi:
                # Every link is read by its own thread into one queue;
                # this hands back only what the link in use carried.
                msg = self._receive_multi()
            else:
                try:
                    msg = self.master.recv_match(blocking=True, timeout=1)
                except OSError as e:
                    # WSAECONNRESET (10054) is routine on Windows UDP, not a
                    # broken link: sending to a peer that isn't listening yet
                    # bounces an ICMP "port unreachable" back, and the next read
                    # reports it. With "UDP (connect to)" against a bridge that
                    # hasn't booted, surfacing it would flood the status line
                    # with alarming errors while we wait perfectly normally.
                    # UDP only: on TCP the same number is a real reset, and
                    # skipping it re-read the dead socket in a tight loop.
                    if (getattr(e, "winerror", None) == 10054
                            and isinstance(self.master, mavutil.mavudp)):
                        continue
                    self._single_link_failed(e)
                    continue
                except Exception as e:
                    self._single_link_failed(e)
                    continue

            if msg is None:
                continue

            # With several links each one keeps its own count; this one
            # would see every switch as a gap the size of a sequence.
            if not self._multi:
                self._count_sequence(msg)
            mtype = msg.get_type()
            if self._from_another_aircraft(msg, mtype):
                continue
            if mtype != "BAD_DATA":
                src = msg.get_srcSystem()
                if (src == self.master.target_system
                        or self._others.get(src) is not None):
                    # Or from itself, under a new number. Not from one that
                    # is certainly another aircraft (None).
                    self._heard_at = time.time()
                    self._heard_mono = time.monotonic()
                    self._kinds_at[mtype] = self._heard_mono
                    if mtype in self.SHOWN_DATA:
                        self._shown_at[mtype] = self._heard_mono
                        self._shown_missed[mtype] = 0.0

            if mtype == "FILE_TRANSFER_PROTOCOL":
                # Belongs to the parameter transfer and to nothing else.
                self._feed_param_ftp(msg)
                continue

            # The aircraft asking for terrain, and its answers to the
            # upload's questions, go to the upload while one runs - and to
            # nothing at all otherwise. An answer about a square of the
            # area is not about the ground under the aircraft, so it goes
            # no further.
            if (self._terrain_upload is not None
                    and mtype in terrain_upload.HEARD):
                if self._terrain_upload.on_message(msg, mtype):
                    continue

            if mtype == "ATTITUDE":
                self._note_boot_clock(msg)
                self.attitude_update.emit(msg.roll, msg.pitch, msg.yaw)
                self.turn_rate_update.emit(math.degrees(self._heading_rate(msg)))

            elif mtype == "TIMESYNC":
                self._note_time_answer(msg)

            elif mtype == "GLOBAL_POSITION_INT":
                self._note_boot_clock(msg)
                lat = msg.lat / 1e7
                lon = msg.lon / 1e7
                alt = msg.relative_alt / 1000.0
                heading = msg.hdg / 100.0 if msg.hdg != 65535 else 0.0
                self._fix_speed = math.hypot(msg.vx, msg.vy) / 100.0
                self._fix, self._fix_at = (lat, lon), time.time()
                self._fix_told = (msg.time_boot_ms, self._fix,
                                  self._fix_speed)

                # AMSL first, deliberately. Both come out of this one
                # message, but the flight track records a point the moment
                # the position arrives and stamps it with whatever altitude
                # it has at that instant. Emitted the other way round, the
                # first point of every flight was stamped with no altitude
                # at all. AMSL (not relative) because the terrain radar
                # compares it against geoid-referenced elevation data.
                self._last_amsl_alt_m = msg.alt / 1000.0
                self._home_amsl = (msg.alt - msg.relative_alt) / 1000.0
                self.status_update.emit({"amsl_alt": f"{self._last_amsl_alt_m:.2f}"})

                self.position_update.emit(lat, lon, alt, heading)

                # vx/vy are ground velocity north/east in cm/s. Below a
                # walking pace their direction is GPS noise rather than a
                # heading, so the course is reported as unknown (-1) instead
                # of spinning a track line around a parked aircraft.
                groundspeed = math.hypot(msg.vx, msg.vy) / 100.0
                course = (math.degrees(math.atan2(msg.vy, msg.vx)) % 360.0
                          if groundspeed >= 1.0 else -1.0)
                self.ground_track_update.emit(course, groundspeed)

                # ArduPilot without a position is not a place to measure from:
                # home came out thousands of kilometres away.
                if (self._home_lat is not None and not self._home_open
                        and not no_position(lat, lon)):
                    dist_home = self._haversine_m(lat, lon, self._home_lat, self._home_lon)
                    self.status_update.emit({"dist_home": f"{dist_home:.2f}"})
                    self.home_distance_update.emit(dist_home)
                    # Standing on the launch point, "which way is home" has no
                    # answer - the bearing would swing wildly on GPS noise
                    # alone, so the arrow is hidden instead.
                    self.home_bearing_update.emit(
                        self._bearing_deg(lat, lon, self._home_lat, self._home_lon)
                        if dist_home > 15.0 else -1.0
                    )
                elif self._home_lat is None or self._home_open:
                    # Not known. What stands there is from before connecting
                    # again, and does not move with the aircraft.
                    self.status_update.emit({"dist_home": "--"})
                    self.home_bearing_update.emit(-1.0)

            elif mtype == "VFR_HUD":
                self.vfr_update.emit(msg.airspeed, msg.groundspeed, msg.climb,
                                     float(msg.throttle))

            elif mtype == "MISSION_ACK":
                # Read once: a mode button can take it away from the window's
                # thread.
                order = self._alt_order
                if (order is not None
                        and self._alt_is_alone()
                        and getattr(msg, "mission_type", 0) == 0):
                    # No upload and no clear to be about: Change Altitude's.
                    self._order_answered(order)
                    self.altitude_answered.emit(
                        msg.type == mavutil.mavlink.MAV_MISSION_ACCEPTED)
                    continue
                # Both lists speak this protocol, so an ACK for the one we
                # are not uploading is somebody else's business. Older
                # firmware may omit the field, in which case it means the
                # flight plan.
                if ((self._clear_answer_by is not None
                     or self._clear_mission_deadline is not None)
                        and getattr(msg, "mission_type", 0) == 0
                        and (self._mission_state is None
                             or self._mission_kind == "fence")):
                    # The answer to Clear (clear_mission), a fence on its way
                    # by now or not.
                    self._on_clear_answer(msg.type)
                    continue
                if (self._mission_state is not None
                        and getattr(msg, "mission_type", 0)
                        != self.MISSION_TYPES[self._mission_kind]):
                    continue
                # Read once: a Clear can empty it from the window's thread.
                pending = self._mission_pending
                if self._mission_state is not None and pending is None:
                    continue
                if self._mission_state == "awaiting_clear_ack":
                    # Whatever the clear result, proceed to upload - clearing
                    # an already-empty mission can ACK oddly on some
                    # firmware and shouldn't block a fresh upload.
                    with self._send_lock:
                        if self._mission_state != "awaiting_clear_ack":
                            continue
                        self._mission_state = "uploading"
                        self._mission_deadline = time.time() + MISSION_STEP_TIMEOUT_S
                        # The count below cuts the old mission to size.
                        self._start_keeps = None
                        self._upload_next = time.time() + self.UPLOAD_EVERY_S
                        self._place_lost = (
                            msg.type == mavutil.mavlink.MAV_MISSION_ACCEPTED
                            and not self._clear_is_refused)
                        if (self._mission_kind == "fence" and msg.type
                                == mavutil.mavlink.MAV_MISSION_ACCEPTED):
                            self.fence_wiped = True
                            self._fence_last_sent = 0
                        self.master.mav.mission_count_send(
                            self.master.target_system,
                            self.master.target_component,
                            len(pending),
                            **self._mission_type_kwargs(),
                        )
                elif self._mission_state == "uploading":
                    if (msg.type == mavutil.mavlink.MAV_MISSION_ACCEPTED
                            and not self._mission_all_sent):
                        # Not about this upload: the aircraft accepts a list
                        # only once it has the last item, and it has not
                        # been given that yet. Change Altitude draws the
                        # same message, and taken as the end it started AUTO
                        # on the few waypoints that had arrived.
                        if self._mission_item_sent or not self._upload_again:
                            self._alt_ack_came()    # not a clear's, sent twice
                        continue
                    if (msg.type == mavutil.mavlink.MAV_MISSION_ERROR
                            and self._mission_kind == "mission"
                            and not self._mission_item_sent
                            and (self._upload_again
                                 or self._clear_is_refused
                                 or time.time() < self._late_until)):
                        # Of this mission it has not been sent an item yet:
                        # this is about the last of the one before, sent
                        # twice (see MISSION_REQUEST), or about the clear -
                        # with the answer to a Change Altitude just before
                        # taken for the clear's, the upload ended here.
                        continue
                    if (msg.type == mavutil.mavlink.MAV_MISSION_ERROR
                            and self._mission_kind == "mission"
                            and self._mission_last_sent > 1
                            and self._upload_rounds > 0):
                        # Asked for twice on a slow link, the last item was
                        # sent twice. It says this to the second, having
                        # taken the mission with the first - and its answer
                        # to that was lost.
                        self._upload_next = 0.0     # see _drive_upload
                        continue
                    if (msg.type
                            == mavutil.mavlink.MAV_MISSION_INVALID_SEQUENCE):
                        # An item it already had: slow to answer, it was
                        # asked for twice and so sent twice. The aircraft
                        # drops the spare, says this, and goes on asking for
                        # the rest - taken as the end, the rest never came.
                        # If nothing more does come, the time-out ends it.
                        continue
                    if (msg.type == mavutil.mavlink.MAV_MISSION_ACCEPTED
                            and self._mission_kind == "fence"):
                        # A fence has no home placeholder to discount, and
                        # nothing to start: it simply exists once accepted.
                        self.fence_wiped = False
                        self.command_feedback.emit(
                            f"Fence uploaded ({len(pending)} corners)")
                        self.fence_uploaded.emit()
                    elif msg.type == mavutil.mavlink.MAV_MISSION_ACCEPTED:
                        if self._alt_ack_came():
                            # Change Altitude, pressed during this upload,
                            # draws the very same answer. If it is that one
                            # the last item never arrived, and is asked for
                            # again in a moment: see MISSION_REQUEST.
                            self._late_items = pending
                            self._late_until = time.time() + self.LATE_ITEMS_S
                        n_real_waypoints = self._places_in(pending)
                        self._place_is_old = False
                        turn = self._what_was_moved(pending)
                        self._mission_aboard = [(p[0], p[1]) for p in pending]
                        self._mission_items = [
                            (p[0], p[1], p[3]) for p in pending]
                        self.mission_uploaded.emit()
                        if self._mission_restart:
                            # One lock from the look to the send: see
                            # set_mode.
                            with self._send_lock:
                                if self._mission_state is None:
                                    continue    # Clear, this very moment
                                # Armed when Start was pressed, and still.
                                saved = not (self._start_armed
                                             and self._known_armed())
                                stay = self._rtl_over_start or saved
                                # See _start_after_word.
                                wait = self._upload_again and not stay
                                self.command_feedback.emit(
                                    f"Mission uploaded ({n_real_waypoints} "
                                    "waypoints), mode not changed (%s)" % (
                                        "it was disarmed"
                                        if self._known_armed()
                                        else "disarmed")
                                    + ("" if self._vehicle_mode == "AUTO"
                                       else " - press AUTO to fly it")
                                    if saved else
                                    "Mission uploaded, AUTO not started (RTL)"
                                    " - press AUTO to fly it" if stay else
                                    f"Mission uploaded ({n_real_waypoints} "
                                    "waypoints)" if wait else
                                    f"Mission uploaded ({n_real_waypoints} waypoints) - starting AUTO"
                                )
                                self.master.mav.mission_set_current_send(
                                    self.master.target_system,
                                    self.master.target_component,
                                    1,  # index 1: the first REAL waypoint, index 0 is the home placeholder
                                )
                                self._hold_begin()
                                if not stay:
                                    self._turn = self._former_first(pending)
                                    self._goal = None
                                if wait:
                                    self._auto_due = (
                                        time.time() + self.START_WORD_S)
                                elif not stay:
                                    self._order_auto()
                        else:
                            # Deliberately no set_current and no mode change:
                            # the aircraft keeps flying the leg it is on.
                            # But for one that kept its place on the ground
                            # only because the clear was left out.
                            if self._auto_on_ground and not self._was_armed:
                                with self._send_lock:
                                    self.master.mav.mission_set_current_send(
                                        self.master.target_system,
                                        self.master.target_component, 1)
                                    self._hold_begin()
                            lost = self._place_lost and self._was_armed
                            self._turn = None if lost else turn
                            self._goal = None
                            self.command_feedback.emit(
                                f"Mission updated ({n_real_waypoints} waypoints)"
                                + (" - the aircraft lost its place, AUTO "
                                   "begins at waypoint 1" if lost else
                                   # Said once the aircraft has.
                                   "" if turn else
                                   " - continuing on the current leg")
                            )
                    elif self._mission_kind == "fence":
                        try:
                            why = mavutil.mavlink.enums[
                                "MAV_MISSION_RESULT"][msg.type].name
                        except (KeyError, AttributeError):
                            why = "result %s" % msg.type
                        self.command_feedback.emit(
                            "Fence refused by the aircraft (%s). " % why
                            + self._fence_certainty(refused=True))
                        self.fence_failed.emit(why)
                    else:
                        try:
                            result_name = mavutil.mavlink.enums["MAV_MISSION_RESULT"][msg.type].name
                        except (KeyError, AttributeError):
                            result_name = str(msg.type)
                        if (msg.type == mavutil.mavlink.MAV_MISSION_ERROR
                                and self._mission_last_sent > 1):
                            # Asked for twice on a slow link, the last item
                            # was sent twice. The aircraft says this to the
                            # second, having taken the whole mission with
                            # the first - and its answer to that was lost.
                            self.command_feedback.emit(
                                "Mission not confirmed - the aircraft MAY "
                                "have it. "
                                + ("Try Start Mission again."
                                   if self._mission_restart
                                   else "Press Update again."))
                        else:
                            self.command_feedback.emit(
                                f"Mission upload failed: {result_name}")
                        if self._mission_restart:
                            self.mission_start_failed.emit()
                    self._mission_state = None
                    self._mission_pending = None
                    self._mission_deadline = None
                    self._mission_kind = "mission"

            elif mtype == "MISSION_COUNT":
                self._on_fence_count(msg)
                self._on_clear_count(msg)
                self._on_plan_count(msg)

            elif mtype == "MISSION_ITEM_INT":
                self._on_plan_item(msg)

            elif mtype in ("MISSION_REQUEST_INT", "MISSION_REQUEST"):
                # ArduPilot may use either depending on version - handle both.
                # Read once: a Clear can empty it from the window's thread.
                pending = self._mission_pending
                late = (self._mission_state is None
                        and time.time() < self._late_until)
                if late:
                    # Of the mission taken to be aboard: it was not, quite.
                    # Only the last item can be missing, or the aircraft
                    # would not have asked for that one.
                    pending = self._late_items
                    if pending is None or msg.seq != len(pending) - 1:
                        continue
                if (
                    (self._mission_state == "uploading" or late)
                    and pending is not None
                    and msg.seq < len(pending)
                    and getattr(msg, "mission_type", 0) == self.MISSION_TYPES[self._mission_kind]
                ):
                    item = pending[msg.seq]
                    lat, lon, alt = item[0], item[1], item[2]
                    wp_cmd = item[3] if len(item) >= 4 else "WAYPOINT"
                    wp_frame = (item[4] if len(item) >= 5
                                else self.DEFAULT_MISSION_FRAME)
                    # The vehicle is still asking for items, so the upload is
                    # alive however long the whole mission takes.
                    if not late:
                        self._mission_deadline = (
                            time.time() + MISSION_STEP_TIMEOUT_S)
                        self._mission_item_sent = True
                        self._upload_next = (
                            time.time() + self.UPLOAD_END_S
                            if msg.seq == len(pending) - 1 else float("inf"))
                    with self._send_lock:
                        if self._mission_kind == "fence":
                            # A fence vertex carries no altitude, and
                            # param1 is how many corners the polygon has.
                            # Every vertex states the same total, which is
                            # how the vehicle knows where the polygon ends.
                            self.master.mav.mission_item_int_send(
                                self.master.target_system,
                                self.master.target_component,
                                msg.seq,
                                mavutil.mavlink.MAV_FRAME_GLOBAL,
                                mavutil.mavlink.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION,
                                0, 1,
                                float(len(pending)),
                                0, 0, 0,
                                int(lat * 1e7),
                                int(lon * 1e7),
                                0.0,
                                mavutil.mavlink.MAV_MISSION_TYPE_FENCE,
                            )
                        elif len(item) >= 6 and item[5] is not None:
                            command, frame, params, x, y, z = item[5]
                            self.master.mav.mission_item_int_send(
                                self.master.target_system,
                                self.master.target_component,
                                msg.seq, frame, command,
                                0,  # current
                                1,  # autocontinue
                                *params, x, y, z)
                        else:
                            self.master.mav.mission_item_int_send(
                                self.master.target_system,
                                self.master.target_component,
                                msg.seq,
                                self.MISSION_FRAMES.get(
                                    wp_frame,
                                    mavutil.mavlink
                                    .MAV_FRAME_GLOBAL_RELATIVE_ALT_INT),
                                self.MISSION_COMMANDS.get(
                                    wp_cmd,
                                    mavutil.mavlink.MAV_CMD_NAV_WAYPOINT),
                                0,  # current
                                1,  # autocontinue
                                0, 0, 0, 0,  # param1-4
                                int(lat * 1e7),
                                int(lon * 1e7),
                                float(alt),
                            )
                    if msg.seq == len(pending) - 1:
                        self._mission_all_sent = True
                        if self._mission_kind == "fence":
                            self._fence_last_sent += 1
                        elif not late:
                            self._mission_last_sent += 1
                            self._mission_was_sent = True

            elif mtype == "STATUSTEXT":
                text = msg.text
                if isinstance(text, bytes):
                    text = text.decode(errors="replace")
                text = text.rstrip("\x00")
                if getattr(msg, "id", 0):
                    self._gather_text(msg, text)
                else:
                    self.status_text_update.emit(text.strip(), msg.severity)

            elif mtype == "COMMAND_ACK":
                try:
                    cmd_name = mavutil.mavlink.enums["MAV_CMD"][msg.command].name
                except (KeyError, AttributeError):
                    cmd_name = f"command {msg.command}"
                try:
                    result_name = mavutil.mavlink.enums["MAV_RESULT"][msg.result].name
                except (KeyError, AttributeError):
                    result_name = f"result {msg.result}"
                if (msg.command != mavutil.mavlink.MAV_CMD_REQUEST_MESSAGE
                        and not self._answers_data_again(msg)):
                    # Those are asked by _drive_turn and _drive_data_again,
                    # not by the pilot.
                    self.command_feedback.emit(
                        f"ACK: {cmd_name} -> {result_name}")
                about = (self._mode_answered() if msg.command
                         == mavutil.mavlink.MAV_CMD_DO_SET_MODE else None)
                wanted = self._mode_wanted
                if (msg.command == mavutil.mavlink.MAV_CMD_DO_SET_MODE
                        and wanted is not None
                        and msg.result != mavutil.mavlink.MAV_RESULT_ACCEPTED
                        and about not in (None, wanted)):
                    # The button before this one. Taken for the answer to
                    # this, it ended an RTL that had been lost on the way.
                    self.command_feedback.emit(
                        f"The aircraft refused a mode ({result_name}), most "
                        f"likely {about} - still asking for {wanted}")
                elif (msg.command == mavutil.mavlink.MAV_CMD_DO_SET_MODE
                        and self._mode_wanted is not None
                        and msg.result != mavutil.mavlink.MAV_RESULT_ACCEPTED):
                    # It arrived and the aircraft refused it - too low for
                    # AUTOLAND, no VTOL motors for a Q mode. Repeating a
                    # refusal only wastes the link, and leaving the button
                    # lit would promise something that is not coming.
                    wanted = self._mode_wanted
                    self._clear_mode_request()
                    self.command_feedback.emit(
                        f"The aircraft refused {wanted} ({result_name}).")
                if msg.command == mavutil.mavlink.MAV_CMD_DO_SET_MODE:
                    # Whatever it was, it has answered: nothing more to say.
                    self._auto_order = None
                order = self._goto      # read once, as above
                if (msg.command == mavutil.mavlink.MAV_CMD_DO_REPOSITION
                        and order is not None):
                    # Taken or refused, it arrived: the line above says which.
                    self._order_answered(order)
                if (msg.command == mavutil.mavlink.MAV_CMD_DO_CHANGE_SPEED
                        and msg.result
                        != mavutil.mavlink.MAV_RESULT_IN_PROGRESS):
                    asked, self._speed_asked = self._speed_asked, None
                    order = self._speed_order       # read once, as above
                    if order is not None:
                        self._order_answered(order)
                    if (asked is not None
                            and time.time() - asked[1] <= self.SPEED_ANSWER_S
                            and msg.result
                            != mavutil.mavlink.MAV_RESULT_ACCEPTED):
                        # "Requested speed change" went on standing there.
                        self.command_feedback.emit(
                            "The aircraft refused the new speed, %.1f m/s"
                            % asked[0] + (" (in %s)" % self._vehicle_mode
                                          if self._vehicle_mode else ""))
                if msg.command == mavutil.mavlink.MAV_CMD_DO_FENCE_ENABLE:
                    self._on_fence_enforce_ack(msg.result)
                if (msg.command == mavutil.mavlink.MAV_CMD_GET_HOME_POSITION
                        and msg.result != mavutil.mavlink.MAV_RESULT_ACCEPTED):
                    self._home_ask_next = None      # it has none yet
                if msg.command == mavutil.mavlink.MAV_CMD_DO_SET_HOME:
                    accepted = (msg.result
                                == mavutil.mavlink.MAV_RESULT_ACCEPTED)
                    if accepted:
                        # Ask where home is now rather than assuming it
                        # went where it was asked to go.
                        self._home_next = time.time() + self.HOME_EVERY_S
                        self._home_until = time.time() + self.HOME_FOR_S
                        self._request_home()
                    self.set_home_result.emit(accepted, result_name)

            elif mtype == "PID_TUNING":
                # axis 2 is pitch (PID_TUNING_PITCH).
                if msg.axis == 2:
                    self.pitch_integrator_update.emit(float(msg.I))

            elif mtype == "SERVO_OUTPUT_RAW":
                if self._elevator_ch is not None:
                    raw = getattr(msg, f"servo{self._elevator_ch}_raw", None)
                    reading = self._elevator_offset(raw)
                    if reading is not None:
                        self.elevator_update.emit(*reading)

            elif mtype == "PARAM_VALUE":
                # Confirmation for change_loiter_radius() - a PARAM_SET is
                # fire-and-forget (no COMMAND_ACK), so the echoed
                # PARAM_VALUE is the only proof the vehicle took the value.
                param_id = msg.param_id
                if isinstance(param_id, bytes):
                    param_id = param_id.decode(errors="replace")
                name = param_id.rstrip("\x00")

                # Every PARAM_VALUE counts towards the list, whichever
                # request drew it - an echo from a PARAM_SET is as good a
                # reading as one from the stream.
                if self._param_active:
                    self._collect_param(name, msg)
                else:
                    self._note_param_change(name, float(msg.param_value))
                # An echo is the only answer a PARAM_SET gets, so it is
                # also how a write is confirmed.
                if self._param_writes:
                    self._on_param_write_echo(name, msg.param_value)
                if self._terrain_upload is not None:
                    self._terrain_upload.on_param(name, msg.param_value)
                if name in self._settings_asked:
                    self.setting_read.emit(name, float(msg.param_value))
                if name == "WP_LOITER_RAD":
                    order = self._radius_order      # read once, as above
                    if order is not None and same_param_value(
                            order.target, float(msg.param_value)):
                        self._radius_order = None
                    self.command_feedback.emit(
                        f"Loiter radius now {msg.param_value:.0f} m"
                    )
                elif (name == "SIM_SPEEDUP"
                      and math.isfinite(msg.param_value)):
                    self._note_simulator_answer(time.time())
                elif name == "TERRAIN_FOLLOW":
                    # Whatever drew this reading - our own write, the
                    # parameter window, another ground station, a
                    # parameter file - the button follows the aircraft.
                    self._on_terrain_follow_value(msg.param_value)
                elif name == "TRIM_THROTTLE":
                    self._trim_throttle = float(msg.param_value)
                    self.trim_throttle_update.emit(self._trim_throttle)
                elif name.startswith("FENCE_"):
                    before = self._fence_params.get(name)
                    if (name == "FENCE_TYPE" and before is not None
                            and not int(before) & self.FENCE_TYPE_POLYGON_BIT
                            and int(msg.param_value) & self.FENCE_TYPE_POLYGON_BIT
                            and self._fence_params.get("FENCE_ENABLE")):
                        self._fence_polygon_late = True
                    self._fence_params[name] = float(msg.param_value)
                    if (name in self.PLAN_FENCE_PARAMS
                            and before != self._fence_params[name]):
                        # What it said of its fence was before this.
                        self._forget_fence_word()
                    elif (name == "FENCE_ENABLE" and self._fence_on_unheard
                            and self._fence_word
                            and not int(msg.param_value)):
                        # No change that is known of. But the ON before this
                        # can have got there, only its answer lost, and what
                        # the aircraft said since was of that.
                        self._fence_on_unheard = False
                        self._forget_fence_word()
                        self._fence_off_tell_at = (
                            time.time() + self.FENCE_AFRESH_S)
                    self._on_plan_param(name, float(msg.param_value))
                    if (name in ("FENCE_TYPE", "FENCE_ACTION")
                            and before != self._fence_params[name]):
                        # Heard after FENCE_ENABLE it says something else of
                        # the same fence.
                        self.fence_word_update.emit()
                    if name == "FENCE_ENABLE":
                        # Under the lock, or fence_on_again comes between.
                        with self._send_lock:
                            if int(msg.param_value) or not self._fence_again:
                                # A 0 can be from before fence_on_again: the
                                # answer to that is still to come.
                                self._fence_confirm_deadline = None
                                self._fence_again = False
                        if int(msg.param_value):
                            self._fence_on_unheard = False
                            self._fence_off_tell_at = None
                        # Under the lock, as switching it off is: an answer
                        # to the ON must not start this after the OFF.
                        with self._send_lock:
                            asked = (int(msg.param_value)
                                     and self._fence_asked_until is not None)
                            if asked:
                                asked = time.time() < self._fence_asked_until
                                self._fence_asked_until = None
                            if asked and not (self._fence_holds_polygon()
                                              and self._fence_means_rtl()):
                                # On, but the write of FENCE_TYPE before it
                                # has not been answered: without the polygon
                                # in it the corners are ignored. Or that of
                                # FENCE_ACTION: left at 0, the aircraft says
                                # that it is outside and flies on. Written
                                # again, and enforced, before anything is
                                # called armed.
                                self._fence_enforce_needed = True
                                if not self._fence_enforce_tries:
                                    self._fence_enforce_next = 0.0
                                    self._fence_enforce_tries = (
                                        self.FENCE_ENFORCE_TRIES)
                        if not int(msg.param_value):
                            # Off, so turning it on again takes in every
                            # type, the polygon with them.
                            self._fence_enforce_needed = False
                            self._fence_polygon_late = False
                            if self._fence_asked_until is None:
                                # And not from before an ON of ours that is
                                # still to be answered: somebody switched it
                                # off, and it is not asked for any more.
                                self._fence_enforce_tries = 0
                        if (not self._fence_enforce_needed
                                and self._fence_off_tell_at is None):
                            # Not "on" while the polygon itself is still
                            # being asked for: _on_fence_enforce_ack says
                            # that, once the aircraft has.
                            # Nor by the setting, against its own word.
                            self.fence_enabled_update.emit(
                                bool(int(msg.param_value))
                                and not (self._fence_said_off()
                                         and self._fence_holds_polygon()))
                        self._fence_drop_heard(bool(int(msg.param_value)))
                    if (name == "FENCE_TYPE"
                            and self._fence_enable_pending is not None):
                        # The answer an enable was waiting for.
                        self._fence_enable_pending = None
                        self._fence_read_retry = None
                        self._apply_fence_enabled(True)
                elif name in ("BATT_CAPACITY", "BATT_LOW_MAH"):
                    self._batt_params[name] = float(msg.param_value)
                    if "BATT_CAPACITY" in self._batt_params:
                        # LOW_MAH may legitimately be 0 (failsafe off), so
                        # only capacity is waited for; the reserve then
                        # defaults to nothing held back, which is what the
                        # aircraft itself would do.
                        self.battery_limits_update.emit(
                            self._batt_params["BATT_CAPACITY"],
                            self._batt_params.get("BATT_LOW_MAH", 0.0),
                        )
                elif name == "GCS_PID_MASK":
                    self._on_pid_mask(int(msg.param_value))
                elif name.startswith("SERVO"):
                    self._on_servo_param(name, msg.param_value)

            elif mtype == "WIND":
                # ArduPilot-specific message (id 168): direction is where
                # the wind is coming FROM, in degrees; speed in m/s.
                self.wind_update.emit(msg.direction, msg.speed)

            elif mtype == "WIND_COV":
                # The "common"/official wind message - some ArduPilot
                # configs stream this instead of (or as well as) the
                # legacy WIND message above. Gives a NED wind *velocity*
                # vector (the direction air is moving TOWARD), which we
                # convert to the same "coming FROM" convention as WIND.
                #
                # Note the negated wind_y: empirically (confirmed against
                # a real vehicle) using it unnegated mirrored the result
                # (output = 360 - actual direction). That's the signature
                # of a flipped sign on the East component - negating it
                # here corrects it.
                if not (math.isfinite(msg.wind_x)
                        and math.isfinite(msg.wind_y)):
                    # "NaN if unknown", and not whatever it was before.
                    self.wind_update.emit(math.nan, math.nan)
                    continue
                speed = math.hypot(msg.wind_x, msg.wind_y)
                bearing_toward = math.degrees(math.atan2(-msg.wind_y, msg.wind_x))
                direction_from = (bearing_toward + 180) % 360
                self.wind_update.emit(direction_from, speed)

            elif mtype == "HOME_POSITION":
                lat = msg.latitude / 1e7
                lon = msg.longitude / 1e7
                # HOME_POSITION.altitude is millimetres above mean sea
                # level, not above the ground and not relative to
                # anything - which is exactly what is wanted here.
                alt_amsl = msg.altitude / 1000.0
                moved = (self._home_lat is None or self._home_open
                         or abs(lat - self._home_lat) > 1e-7
                         or abs(lon - self._home_lon) > 1e-7
                         or self._home_alt is None
                         or abs(alt_amsl - self._home_alt) > 0.5)
                self._home_lat = lat
                self._home_lon = lon
                self._home_alt = alt_amsl
                self._home_until = None
                self._home_ask_next = None
                self._home_open = False
                # Only on a real change: this arrives again every time it is
                # re-requested, and redrawing an unmoved marker is noise.
                if moved:
                    self.home_position_update.emit(lat, lon, alt_amsl)

            elif mtype == "GPS_RAW_INT":
                sat_count = "--" if msg.satellites_visible == 255 else str(msg.satellites_visible)
                hdop = "--" if msg.eph == 65535 else f"{msg.eph / 100.0:.2f}"
                self.status_update.emit({"sat_count": sat_count, "gps_hdop": hdop})
                self._gps_fix_type = msg.fix_type
                self._note_gps_fix(msg.fix_type, time.time())
                # -1 where the receiver reports the "unknown" sentinel,
                # so a missing figure is never mistaken for a bad one.
                self.gps_quality_update.emit(
                    int(msg.fix_type),
                    -1 if msg.satellites_visible == 255 else int(msg.satellites_visible),
                    -1.0 if msg.eph == 65535 else msg.eph / 100.0,
                )

            elif mtype == "EKF_STATUS_REPORT":
                # Ported from Mission Planner's own CurrentState.cs/HUD.cs
                # (not just the general ArduPilot variance guidance) so the
                # HUD's EKF indicator matches MP's exactly: > 0.5 -> yellow,
                # > 0.8 -> red, taken from the worst of all 5 variances
                # (MP's own code comment: "> 1, between 0-1 typical > 1 =
                # reject measurement - red / 0.5 > amber"), overridden to
                # red if EKF_ATTITUDE is missing, if EKF_VELOCITY_HORIZ is
                # missing while we have a GPS fix, or if EKF_UNINITIALIZED
                # is set. MP does NOT check EKF_GPS_GLITCHING/
                # EKF_CONST_POS_MODE here, despite their names suggesting
                # otherwise.
                self.ekf_variances_update.emit(
                    float(msg.velocity_variance), float(msg.compass_variance),
                    float(msg.pos_horiz_variance), float(msg.pos_vert_variance),
                    float(msg.terrain_alt_variance),
                )
                ekfstatus = max(
                    msg.velocity_variance,
                    msg.compass_variance,
                    msg.pos_horiz_variance,
                    msg.pos_vert_variance,
                    msg.terrain_alt_variance,
                )
                have_gps_fix = (self._gps_fix_type or 0) > 0
                placed = bool(msg.flags
                              & mavutil.mavlink.EKF_POS_HORIZ_ABS)
                self._placed_at = time.monotonic() if placed else None
                if not (msg.flags & mavutil.mavlink.EKF_ATTITUDE):
                    ekfstatus = 1.0
                elif not (msg.flags & mavutil.mavlink.EKF_VELOCITY_HORIZ) and have_gps_fix:
                    ekfstatus = 1.0
                elif msg.flags & mavutil.mavlink.EKF_UNINITIALIZED:
                    ekfstatus = 1.0

                if ekfstatus > 0.8:
                    ekf_color = "red"
                elif ekfstatus > 0.5:
                    ekf_color = "yellow"
                else:
                    ekf_color = "white"
                self.status_update.emit({
                    "ekf_color": ekf_color,
                    # For the AI Helper: whether it knows a fixed position.
                    "ekf_placed": placed})

            elif mtype == "VIBRATION":
                # Ported from Mission Planner's HUD.cs: > 30 -> yellow,
                # > 60 -> red, on the raw per-axis vibration values. MP's
                # HUD does NOT factor in the clipping counters here (that
                # was our own addition, and was the bug - clipping starts
                # incrementing well before 30-60 on plenty of boards, which
                # was forcing red and skipping the yellow range entirely).
                vibe_max = max(msg.vibration_x, msg.vibration_y, msg.vibration_z)
                if vibe_max > 60:
                    vibe_color = "red"
                elif vibe_max > 30:
                    vibe_color = "yellow"
                else:
                    vibe_color = "white"
                self.status_update.emit({"vibe_color": vibe_color})

            elif mtype == "NAV_CONTROLLER_OUTPUT":
                self.status_update.emit({"wp_dist": f"{msg.wp_dist:.2f}"})
                # The same message says which way the controller is steering
                # and how far it has to go - enough to draw the line to the
                # waypoint without downloading the mission.
                self.nav_target_update.emit(float(msg.target_bearing),
                                            float(msg.wp_dist))

            elif mtype == "POSITION_TARGET_GLOBAL_INT":
                self._goal = (time.time(), msg.lat_int / 1e7,
                              msg.lon_int / 1e7, msg.alt)

            elif mtype == "MISSION_CURRENT":
                # The sequence the vehicle is steering at. Item 0 is the
                # home placeholder every ArduPilot mission starts with, so
                # this is one ahead of our own list - main.py does that
                # subtraction, since it owns the list.
                self.mission_current_update.emit(int(msg.seq))
                self._note_mission_item(int(msg.seq))
                # MISSION_STATE_COMPLETE; 0 from one that does not say.
                self.mission_over = getattr(msg, "mission_state", 0) == 5
                self._note_mission_total(msg)

            elif mtype == "RANGEFINDER":
                self.status_update.emit({"rangefinder_m": f"{msg.distance:.2f}"})

            elif mtype == "DISTANCE_SENSOR":
                # More commonly streamed than the legacy RANGEFINDER message
                # above on current ArduPilot builds. current_distance is in
                # cm, so divide by 100 to match RANGEFINDER's meters.
                # orientation 25 = ROTATION_PITCH_270 = downward-facing,
                # the standard altitude rangefinder - what "Rangefinder"
                # means here. Other orientations (obstacle-avoidance
                # sensors etc.) are ignored.
                if msg.orientation == mavutil.mavlink.MAV_SENSOR_ROTATION_PITCH_270:
                    self.status_update.emit({"rangefinder_m": f"{msg.current_distance / 100.0:.2f}"})

            elif mtype == "SCALED_PRESSURE":
                # MAVLink has no native "QNH" field - we estimate it from
                # absolute pressure and AMSL altitude using the standard
                # ISA barometric formula (the same relationship a real
                # altimeter setting is derived from). Needs an AMSL
                # altitude reading first, so this stays "--" until then.
                if self._last_amsl_alt_m is not None:
                    qnh = msg.press_abs / (
                        (1 - 0.0065 * self._last_amsl_alt_m / 288.15) ** 5.255
                    )
                    self.status_update.emit({"qnh": f"{qnh:.2f}"})

            elif mtype == "TERRAIN_REPORT":
                # current_height is the vehicle's height above the terrain
                # right beneath it - true AGL, which the 3D view needs to
                # place its camera without depending on a sea-level datum.
                #
                # spacing is the grid size of the terrain data the aircraft
                # holds. Zero means it holds none - no card, no tiles for
                # here, or the feature switched off - and then the heights
                # it reports are zero, which is a perfectly ordinary
                # altitude and so indistinguishable from a real reading.
                # Handing the number on with that flag lets the display
                # fall back to our own terrain rather than showing a zero
                # that means nothing.
                spacing = int(getattr(msg, "spacing", 0))
                self.vehicle_terrain_update.emit(
                    float(msg.terrain_height), float(msg.current_height),
                    spacing)
                if spacing > 0:
                    self.status_update.emit({
                        "terrain_gl": f"{msg.terrain_height:.2f}",
                        "agl": f"{msg.current_height:.2f}",
                    })

            elif mtype == "BATTERY_STATUS":
                # Consumed capacity is the number that actually tells you
                # how much of the pack you used - voltage sags under load
                # and recovers, so it is a poor proxy. -1 means the
                # autopilot has no current sensor, so there is nothing to
                # report rather than a misleading zero.
                if not self._is_flight_battery(msg):
                    self._battery_states.pop(int(getattr(msg, "id", 0)), None)
                    continue
                self.battery_state_update.emit(self._worst_battery(
                    int(getattr(msg, "id", 0)),
                    int(getattr(msg, "charge_state", 0)), time.time()))
                consumed = getattr(msg, "current_consumed", -1)
                if consumed >= 0:
                    self.status_update.emit(
                        {"battery_mah": f"{consumed}"}
                    )
                # current_battery is the whole-pack draw in centiamps, or
                # -1 where there is no sensor. Named for the singular
                # field it is: BATTERY_STATUS carries an array of cell
                # VOLTAGES but only one current, and reading a plural
                # "currents" off it silently yielded nothing at all.
                raw = getattr(msg, "current_battery", -1)
                amps = raw / 100.0 if raw >= 0 else -1.0
                # Both halves are needed before the estimate means
                # anything, so they travel together.
                if amps >= 0.0 and consumed >= 0:
                    self.battery_power_update.emit(amps, float(consumed))

            elif mtype == "SYS_STATUS":
                # MAV_SYS_STATUS_PREARM_CHECK is just another bit in the
                # sensor present/enabled/health bitmasks - "present" gates
                # whether the bit means anything at all (mirrors how every
                # other sensor flag here is interpreted), "healthy" is the
                # actual pass/fail Mission Planner's "Ready to arm" reflects.
                prearm_bit = mavutil.mavlink.MAV_SYS_STATUS_PREARM_CHECK
                ready_to_arm = bool(
                    msg.onboard_control_sensors_present & prearm_bit
                    and msg.onboard_control_sensors_health & prearm_bit
                )
                self.sensor_health_update.emit(
                    int(msg.onboard_control_sensors_present),
                    int(msg.onboard_control_sensors_enabled),
                    int(msg.onboard_control_sensors_health),
                )
                self._on_fence_word(msg)
                self.status_update.emit(
                    {
                        # SYS_STATUS uses sentinels for "the autopilot isn't
                        # reporting this": UINT16_MAX for voltage and -1 for
                        # remaining. Taken literally those render as a
                        # plausible-looking 65.54 V / 16.38 V per cell.
                        "battery_voltage": (
                            "--" if msg.voltage_battery == 65535
                            else f"{msg.voltage_battery / 1000.0:.2f}"
                        ),
                        "battery_remaining": (
                            "--" if msg.battery_remaining == -1
                            else f"{msg.battery_remaining}"
                        ),
                        "ready_to_arm": "YES" if ready_to_arm else "NO",
                    }
                )

            elif mtype == "HEARTBEAT":
                # Only the vehicle's own heartbeats carry a mode and armed
                # bit that mean anything. Without this the mode display
                # flickers between the real mode and whatever the other
                # components on the link report (usually 0/no match).
                #
                # Matched on system id plus "is a flight controller" rather
                # than on an exact component id: the component id is only a
                # guess at connect time, and if that guess is wrong every
                # real heartbeat gets dropped and the mode and armed state
                # never update again.
                if not _is_vehicle_heartbeat(msg):
                    continue
                if msg.get_srcSystem() != self.master.target_system:
                    continue
                self._note_vehicle_heartbeat(time.time())

                try:
                    mode = mavutil.mode_string_v10(msg)
                except Exception:
                    mode = str(msg.custom_mode)
                armed = bool(
                    msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED
                )
                self._heard_armed = armed
                self.status_update.emit({"mode": mode, "armed": "YES" if armed else "no"})

                # ACTIVE is ArduPlane's is_flying(), STANDBY that it is not. In
                # a failsafe it says CRITICAL instead, of either.
                if not armed or (msg.system_status
                                 == mavutil.mavlink.MAV_STATE_STANDBY):
                    self.flying_update.emit(False)
                elif msg.system_status == mavutil.mavlink.MAV_STATE_ACTIVE:
                    self.flying_update.emit(True)

                # The aircraft saying which mode it is in is the only
                # confirmation worth having - an ACK says the command was
                # received, not that the mode took.
                self._note_vehicle_mode(mode)
                self._start_after_word(mode, armed)

                # ArduPilot sets home at arming and announces it once. Once
                # is not much of a guarantee over a radio link that drops
                # packets, and missing it means no home marker for the whole
                # flight - so ask directly on the transition.
                if armed and not self._was_armed:
                    if self._home_lat is None:
                        self._home_ask_next = (
                            time.time() + self.HOME_ASK_EVERY_S)
                    self._request_home()
                    if self._param_active:
                        # Keep what arrived and stop chasing the rest. The
                        # vehicle finishes sending whatever it has already
                        # queued - there is no way to call that back - but
                        # nothing further is asked for.
                        self.command_feedback.emit(
                            "Armed - stopped reading parameters at %d"
                            % len(self._params))
                        self.cancel_parameters()
                    # Arming is the moment the balance check stops being
                    # able to finish. If it has not, say that rather than
                    # let the readout sit on "Waiting for level cruise",
                    # which would be a lie: it is not waiting for cruise,
                    # it is waiting for parameters it will not ask for
                    # again until this aircraft is back on the ground.
                    if self._want_elevator and not self._no_elevator():
                        missing = self._cg_setup_missing()
                        if missing:
                            self.elevator_status.emit(
                                "not set up - %s never arrived. Connect on "
                                "the ground and wait for this to fill in "
                                "before arming." % missing)
                elif self._was_armed and not armed:
                    # Landed in AUTO, the aircraft still remembers where it
                    # had got to. The next flight does not go on from there.
                    self._mission_aboard = None
                    self._place_is_old = True
                    # Nor is anything asked of the flight asked of the ground.
                    self._drop_orders()
                    self._begin_from = None
                    self._start_keeps = None
                    # Back on the ground: let it try again from scratch,
                    # including after it had given up, and take the
                    # message down so the readout speaks for itself.
                    if (self._want_elevator and not self._no_elevator()
                            and self._cg_setup_missing()):
                        self._param_retries = 0
                        self._param_retry_next = time.time()
                        self.elevator_status.emit("")
                self._was_armed = armed

    @staticmethod
    def _heading_rate(msg):
        """How fast the heading is turning, rad/s, from an ATTITUDE.

        yawspeed is not that: it is the gyro's rate about the aircraft's own
        vertical axis, which leans over with the aircraft. In a 45 degree
        bank it is 0.7 of the turn, and the rest is in pitchspeed.
        """
        c = math.cos(msg.pitch)
        if abs(c) < 0.1:
            return msg.yawspeed         # pointing straight up or down
        return (msg.pitchspeed * math.sin(msg.roll)
                + msg.yawspeed * math.cos(msg.roll)) / c

    # A message over 50 characters comes in pieces sharing an id, numbered
    # from 0; the last is the one that is not full. How long to wait for a
    # piece before saying what did arrive.
    TEXT_PIECE = 50
    TEXT_WAIT_S = 2.0

    def _gather_text(self, msg, text):
        key = (msg.get_srcSystem(), msg.get_srcComponent(), msg.id)
        held = self._texts.setdefault(key, {"severity": msg.severity,
                                            "pieces": {}})
        held["pieces"][msg.chunk_seq] = text
        held["until"] = time.time() + self.TEXT_WAIT_S
        pieces = held["pieces"]
        last = max(pieces)
        if len(pieces[last]) < self.TEXT_PIECE and len(pieces) == last + 1:
            self._say_text(key)

    def _say_unfinished_texts(self, now):
        for key in [k for k, held in self._texts.items()
                    if now >= held["until"]]:
            self._say_text(key)

    def _say_text(self, key):
        held = self._texts.pop(key)
        pieces, last = held["pieces"], max(held["pieces"])
        # A piece that was lost is shown as lost, not closed up.
        text = "".join(pieces.get(n, "...") for n in range(last + 1))
        self.status_text_update.emit(text.strip(), held["severity"])

    def set_stream_rates(self, attitude_hz: float, position_hz: float,
                         full_telemetry: bool):
        """Change the requested rates and push them to the vehicle now."""
        self._attitude_hz = attitude_hz
        self._position_hz = position_hz
        self._full_telemetry = full_telemetry
        self.apply_stream_rates()

    def ask_screen_data(self, attitude_hz: float, position_hz: float,
                        full_telemetry: bool):
        """set_stream_rates, for the AI Helper: sparing with a weak link.

        Between two sets of rates without full telemetry only these two
        differ, so only these two go out. Kept as the others are, they are
        what a link opened again asks for, and what is put back at the end.
        """
        if full_telemetry or self._full_telemetry:
            self.set_stream_rates(attitude_hz, position_hz, full_telemetry)
            return
        self._attitude_hz = attitude_hz
        self._position_hz = position_hz
        if self._multi:
            for link in list(self._links):
                self._on_link(link, self._ask_screen_data_here)
            return
        self._ask_screen_data_here()

    def ask_settings(self, names):
        """Read these settings, for the AI Helper: the cruise speed and
        when the aircraft warns of its battery. Only ever read, never set.
        The answers come as setting_read, and any later change of them."""
        if self.master is None:
            return
        self._settings_asked = self._settings_asked.union(names)
        try:
            with self._send_lock:
                for name in names:
                    self.master.mav.param_request_read_send(
                        self.master.target_system,
                        self.master.target_component, name.encode(), -1)
        except Exception:
            pass        # seen to: the helper asks again, a few times

    def _ask_screen_data_here(self):
        """ask_screen_data, on whichever link self.master is."""
        if self.master is None:
            return
        try:
            with self._send_lock:
                self._set_interval(
                    mavutil.mavlink.MAVLINK_MSG_ID_ATTITUDE,
                    int(1_000_000 / self._attitude_hz))
                self._set_interval(
                    mavutil.mavlink.MAVLINK_MSG_ID_GLOBAL_POSITION_INT,
                    int(1_000_000 / self._position_hz))
        except Exception:
            pass        # seen to: the helper asks again until it is so

    def heard_ago(self):
        """Seconds since the aircraft was last heard, None if it never was."""
        # By a clock that nobody sets, as the PC's own can be in flight.
        at = self._heard_mono
        return None if at is None else time.monotonic() - at

    # ------------------------------------------------------------------
    # Several links to the one aircraft.
    #
    # MAVProxy's "link add": an RFD on a serial port and an LTE bridge on
    # a socket, say, both open at once, and the ground station using
    # whichever is working. The first link is opened by Connect as it
    # always was; add_link opens more. Every link is read, but only the
    # one in use is acted on - the others are watched, for whether they
    # carry the aircraft, how much they lose and how late they run - and
    # every command goes out on the one in use, because that is what
    # self.master is. MAVProxy instead takes frames from all of them and
    # drops the duplicates; here a message from the aircraft is seen
    # once, and a mission, a fence or a parameter transfer is one
    # conversation on one link, never two half-conversations.

    LINK_REOPEN_S = 2.0
    LINK_REOPEN_MAX_S = 10.0
    LINK_EVAL_EVERY_S = 0.25
    LINK_RATES_AGAIN_S = 30.0

    def add_link(self, connection_string):
        """Open one more link to the aircraft already connected. GUI thread.

        Only queued here. Opening can block for many seconds - a TCP
        connect to an address that does not answer - and everything else
        about links is decided on the link thread, so the only things
        shared with this thread are these lists and the opened list.
        """
        with self._link_lock:
            self._add_requests.append(connection_string)

    def remove_link(self, connection_string):
        """Close one of several links for good. GUI thread; queued, as
        add_link is. See _end_link for what is refused."""
        with self._link_lock:
            self._remove_requests.append(connection_string)

    def choose_link(self, connection_string):
        """Use this link by hand - or, given "" or None, choose again
        automatically. GUI thread; queued. See _follow_choice."""
        with self._link_lock:
            self._choice_requests.append(connection_string or "")

    def _links_tick(self, now):
        """Everything about several links except a frame arriving."""
        if not (self._multi or self._add_requests or self._opened
                or self._remove_requests or self._choice_requests):
            return
        with self._link_lock:
            requests, self._add_requests = self._add_requests, []
            removals, self._remove_requests = self._remove_requests, []
            choices, self._choice_requests = self._choice_requests, []
            opened, self._opened = self._opened, []
        for connection_string in requests:
            self._begin_link(connection_string, now)
        for link, conn, error in opened:
            self._link_opened(link, conn, error, now)
        for connection_string in removals:
            self._end_link(connection_string, now)
        for connection_string in choices:
            self._set_choice(connection_string, now)
        if not self._multi:
            return
        beat = time.monotonic()
        if beat - self._links_hb_at >= 1.0:
            # The loop's own heartbeat goes out on the link in use; the
            # rest need theirs too. The aircraft's GCS failsafe hears a
            # ground station on ANY link, so the link in use dying does
            # not trip it while another is alive - and a WiFi or LTE
            # bridge sends nothing until it has heard from us.
            self._links_hb_at = beat
            for link in self._links:
                if link is self._active_link or link.conn is None:
                    continue
                try:
                    with self._send_lock:
                        link.conn.mav.heartbeat_send(
                            mavutil.mavlink.MAV_TYPE_GCS,
                            mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
                except Exception:
                    pass
        for link in self._links:
            if (link.conn is None and not link.opening
                    and now >= link.next_open_at):
                self._open_link(link)
        if now >= self._links_eval_at:
            self._links_eval_at = now + self.LINK_EVAL_EVERY_S
            self._note_link_changes(now)
            if self._chosen is not None:
                self._follow_choice(now)
            else:
                self._choose_link(now)
            self._tell_carried(now)

    def _begin_link(self, connection_string, now):
        """A link asked for: refuse a duplicate, else start opening it."""
        wanted = connection_string.strip().lower()
        have = ([l.connection_string for l in self._links]
                or [self.connection_string])
        label = multilink.link_label(connection_string)
        if wanted in (c.strip().lower() for c in have):
            self._link_event("Link: %s is already connected" % label, 6)
            return
        if not self._multi:
            self._start_multi(now)
        link = _Link(connection_string, len(self._links))
        self._links.append(link)
        self._link_event("Link: adding %s" % link.label, 6)
        self._open_link(link)

    def _start_multi(self, now, read=True):
        """The one link becomes one of several - or, broken, one that is
        reopened (see _single_link_failed), for which read is False."""
        first = _Link(self.connection_string, 0)
        first.conn = self.master
        first.ever_up = first.was_alive = True
        first.up_since = now
        first.rates_at = now
        first.health.last_vehicle_at = first.health.alive_since = now
        self._vehicle = (self.master.target_system,
                         self.master.target_component)
        self._links = [first]
        self._active_link = first
        self._fail_on_eof(first.conn)
        if read:
            self._read_link(first)
        self._multi = True

    def _single_link_failed(self, error):
        """The one link broke: close it and open it again.

        It used to be read again at once, broken, in a tight loop for as
        long as the program ran - a TCP link whose far end had restarted
        pinned a processor core, printed pymavlink's complaint over a
        million times in ten seconds, and never carried another frame
        though the far end was listening again. Measured on V2.3.3.

        The machinery for several links already closes, reports and
        reopens a broken link, so the one link is handed to it. With one
        link it keeps the single link's own way of saying so: DISCONNECTED
        when it breaks, as before, and CONNECTED when it is back.
        """
        now = time.time()
        self._start_multi(now, read=False)
        self._link_broke(self._links[0], error, now)

    def _open_link(self, link):
        """Open a link on a thread of its own, and hand it back when done."""
        link.opening = True

        def work():
            conn, error = None, None
            try:
                conn = _open_mavlink_connection(link.connection_string)
                # Before anything is read, as on the first link: an
                # outgoing UDP socket is unbound until it sends, and a
                # bridge streams nothing until it hears from us.
                try:
                    conn.mav.heartbeat_send(
                        mavutil.mavlink.MAV_TYPE_GCS,
                        mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
                except Exception:
                    pass
            except Exception as e:
                error = e
            if not self._running:
                # Closed while this was opening: nobody will adopt it.
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                return
            with self._link_lock:
                self._opened.append((link, conn, error))

        threading.Thread(target=work, daemon=True,
                         name="MavGCS link open").start()

    def _end_link(self, connection_string, now):
        """Close one link and forget it - refused if nothing else would be
        left carrying the aircraft, which is what Disconnect is for."""
        wanted = connection_string.strip().lower()
        link = next((l for l in self._links
                     if l.connection_string.strip().lower() == wanted), None)
        if link is None:
            return
        if len(self._links) == 1:
            self._link_event("Link: %s is the only link - Disconnect closes it"
                             % link.label, 6)
            return
        if link is self._active_link:
            others = [l for l in self._links if l is not link
                      and l.conn is not None and l.health.alive(now)]
            if not others:
                self._link_event(
                    "Link: %s is the only one carrying the aircraft - "
                    "not removed" % link.label, 4)
                return
            new = min(others, key=lambda l: (l.health.loss_pct, l.order))
            self._use_link(new, "Link: now using %s - %s removed"
                           % (new.label, link.label), 6)
        if self._chosen_link() is link:
            self._chosen = None
            self._link_event("Link: %s was the one chosen by hand - "
                             "choosing automatically again" % link.label, 6)
        self._links.remove(link)
        conn, link.conn = link.conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        self._link_event("Link: %s removed" % link.label, 6)

    def _link_opened(self, link, conn, error, now):
        """An opening thread has finished, one way or the other."""
        if link not in self._links:
            # Removed while it was opening.
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            return
        link.opening = False
        if error is not None or conn is None:
            link.open_failures += 1
            link.error = _describe_link_error(error)
            link.next_open_at = now + min(
                self.LINK_REOPEN_MAX_S, self.LINK_REOPEN_S * link.open_failures)
            if link.open_failures == 1 and not link.drop_outs.unsteady:
                # Once: a link that will not open is retried quietly, and
                # its state stays on the link line for as long as it fails.
                self._link_event("Link: could not open %s - %s Still trying."
                                 % (link.label, _sentence(link.error)), 4)
            return
        link.open_failures = 0
        link.error = None
        # A new connection: if it fails too, that is a drop of its own.
        link.down_counted = False
        conn.target_system, conn.target_component = self._vehicle
        self._fail_on_eof(conn)
        link.conn = conn
        if link is self._active_link:
            # The link in use, opened again after it broke.
            with self._send_lock:
                self.master = conn
        self._read_link(link)

    @staticmethod
    def _fail_on_eof(conn):
        """Make a TCP link closed from the far end fail, not go quiet.

        pymavlink's answer to a closed TCP socket is to print "EOF on TCP
        socket" and carry on returning nothing, at full speed, for ever:
        the link looks merely silent and is never opened again. Raising
        instead sends it down the same road as any broken link - closed,
        reported, and reopened - which is what an LTE bridge restarting
        its server needs.
        """
        if isinstance(conn, mavutil.mavtcp):
            def eof():
                raise ConnectionError("closed by the other end")
            conn.handle_eof = eof
            # A reset already raises; pymavlink only adds a line printed
            # to the console first. The failure is reported where it is
            # read, so that line is just noise in the log.
            conn.handle_disconnect = lambda: None

    def _read_link(self, link):
        """Start the thread that reads one link into the shared queue."""
        conn = link.conn

        def read():
            while self._running and link.conn is conn:
                try:
                    msg = conn.recv_match(blocking=True, timeout=0.5)
                except OSError as e:
                    # As on the single link: an ICMP echo of a UDP send to
                    # a bridge not yet listening, not a broken link. On UDP
                    # only. Windows reports a TCP connection reset with the
                    # same number, and there it IS a broken link: skipping
                    # it re-read the dead socket in a tight loop for ever -
                    # over a million times in the test that found it.
                    if (getattr(e, "winerror", None) == 10054
                            and isinstance(conn, mavutil.mavudp)):
                        continue
                    self._rx.put((link, conn, None, e, time.time()))
                    return
                except Exception as e:
                    self._rx.put((link, conn, None, e, time.time()))
                    return
                if msg is not None:
                    # Timed here, as it arrives: a frame that then waits
                    # its turn in the queue has not taken the link longer.
                    self._rx.put((link, conn, msg, None, time.time()))

        threading.Thread(target=read, daemon=True,
                         name="MavGCS link read").start()

    def _receive_multi(self):
        """The next frame to act on: from the link in use, or None."""
        try:
            link, conn, msg, error, now = self._rx.get(timeout=0.25)
        except queue.Empty:
            return None
        if conn is not link.conn:
            return None                 # from a connection since replaced
        if error is not None:
            self._link_broke(link, error, now)
            return None
        mtype = msg.get_type()
        if mtype == "BAD_DATA":
            return msg if link is self._active_link else None
        sysid, compid = msg.get_srcSystem(), msg.get_srcComponent()
        if (mtype == "HEARTBEAT" and _is_vehicle_heartbeat(msg)
                and sysid != self._vehicle[0]):
            link.foreign = sysid
        key, seq, checked = multilink.sender_and_sequence(msg)
        link.health.on_frame(
            now, key, seq, sysid == self._vehicle[0],
            msg.time_boot_ms if mtype == "ATTITUDE" else None, checked,
            key[0] == self._vehicle[0])     # see _count_sequence
        if mtype == "FILE_TRANSFER_PROTOCOL":
            # A parameter transfer is a conversation with one link - the
            # one it started on, which is where the aircraft answers.
            ftp = self._ftp
            return (msg if ftp is not None
                    and getattr(ftp, "master", None) is conn else None)
        return msg if link is self._active_link else None

    def _link_broke(self, link, error, now):
        """A link's connection failed: close it, and open it again later."""
        self._usb_known.pop(link.connection_string, None)
        if link is self._active_link and self._terrain_upload is not None:
            self._terrain_upload.stop("the link it was on broke (%s)"
                                      % _describe_link_error(error))
        drop = self._fence_drop
        if (link is self._active_link and drop is not None
                and self._end_fence_drop(drop)):
            # What it is opened again to can be another aircraft.
            self.command_feedback.emit(
                "The link broke before the fence points were removed - hold "
                "Clear again when it is back.")
        if (link is self._active_link
                and self._stop_plan_read("the link broke")):
            self.command_feedback.emit(
                "The link broke during the read - nothing was changed on the "
                "map. Press Read again when it is back.")
        conn, link.conn = link.conn, None
        link.error = _describe_link_error(error)
        link.next_open_at = now + self.LINK_REOPEN_S
        # Said here, so not said again as "lost" by _note_link_changes.
        link.was_alive = False
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if self._count_drop(link, now):
            self._link_event(
                "Link: %s keeps dropping out (%s) - not reported again until "
                "it has worked for %.0f s" % (link.label, link.error,
                                              multilink.DropOuts.STEADY_S), 4)
        elif not link.drop_outs.unsteady:
            self._link_event("Link: %s failed - %s Reopening."
                             % (link.label, _sentence(link.error)), 4)
        if link is self._active_link:
            # Off it at once, if anything else is carrying the aircraft -
            # by the rules for a link chosen by hand, if one was: by the
            # automatic ones, a chosen link that failed was left without
            # a word about coming back to it.
            if self._chosen is not None:
                self._follow_choice(now)
            else:
                self._choose_link(now)
        self._tell_carried(now, broke=True)

    def _tell_carried(self, now, broke=False):
        """The big indicator: DISCONNECTED once the link in use has broken and
        no other carries the aircraft, CONNECTED when one does again.

        A link that is only quiet still counts as connected, as the one link
        always has. However many links there are: it went by there being
        exactly one, so two that both broke left CONNECTED up over nothing,
        and a second link added to recover from a break never put it back.
        """
        link = self._active_link
        if link.conn is not None and link.health.alive(now):
            if not self._said_connected:
                self._said_connected = True
                self.connection_status.emit(
                    True, "Connected (sysid=%d, compid=%d)" % self._vehicle)
                # The window forgot these with the link, and the aircraft
                # was asked for them only on connecting.
                self._request_battery_limits()
                self._terrain_follow = None
                self._request_terrain_follow()
                self._limits_tries = self.LIMITS_TRIES
                self._limits_next = now + self.LIMITS_EVERY_S
        elif ((self._said_connected or broke) and link.conn is None
              and not any(l.conn is not None and l.health.alive(now)
                          for l in self._links)):
            self._said_connected = False
            # Not known again until its next heartbeat; see _set_pid_mask.
            self._heard_armed = True
            self.connection_status.emit(
                False, "Link error: %s Reopening." % _sentence(link.error))

    def _note_link_changes(self, now):
        """Say when a link comes up, drops, or carries another aircraft."""
        for link in self._links:
            alive = link.conn is not None and link.health.alive(now)
            if alive and not link.was_alive:
                link.up_since = now
                link.down_counted = False
                if not link.ever_up:
                    link.ever_up = True
                    self._link_event("Link: %s is up - same aircraft, ready"
                                     % link.label, 6)
                else:
                    if not link.drop_outs.unsteady:
                        self._link_event("Link: %s is back" % link.label, 6)
                if now - link.rates_at >= self.LINK_RATES_AGAIN_S:
                    # Its own rates, as every link needs - and again after
                    # a long silence, in case the aircraft restarted.
                    link.rates_at = now
                    self._on_link(link, self._apply_stream_rates_here)
            elif link.was_alive and not alive:
                # The link in use going quiet with another to move to is
                # said once, by the move itself: "now using X - Y went
                # quiet". Said here too, it was two lines for one event.
                # "Another to move to" is the chooser's own test - heard
                # from within the last second - or with both links failing
                # together neither loss was ever said: this one waited for
                # a move that the chooser, rightly, never made.
                fresh = multilink.LinkChooser.FRESH_S
                moving = link is self._active_link and any(
                    other is not link and other.conn is not None
                    and other.health.alive(now)
                    and now - other.health.last_vehicle_at <= fresh
                    for other in self._links)
                if self._count_drop(link, now):
                    # Said even with a move to say: it is why nothing more
                    # is heard about this link for a while.
                    self._link_event(
                        "Link: %s keeps dropping out - not reported again "
                        "until it has worked for %.0f s"
                        % (link.label, multilink.DropOuts.STEADY_S), 4)
                elif not moving and not link.drop_outs.unsteady:
                    self._link_event("Link: %s lost" % link.label, 4)
            elif alive and link.drop_outs.steady(now, link.up_since):
                self._link_event("Link: %s is steady again" % link.label, 6)
            link.was_alive = alive
            if (link.foreign is not None and not link.ever_up
                    and not link.foreign_reported):
                link.foreign_reported = True
                self._link_event(
                    "Link: %s carries a different aircraft (system %d) - "
                    "not used" % (link.label, link.foreign), 3)

    @staticmethod
    def _count_drop(link, now):
        """This link has stopped working: one drop, however it was noticed.
        True if it is the drop that makes it unsteady, to be said once."""
        if link.down_counted:
            return False
        link.down_counted = True
        return link.drop_outs.dropped(now)

    # ------------------------------------------------------------------
    # Terrain Upload. The work is terrain_upload.TerrainUpload's; this is
    # where it meets the link.

    def heard(self):
        """Whether an aircraft was heard on it at all. Stays so."""
        return self._vehicle_heard

    def terrain_upload_blocker(self):
        """Why a terrain upload cannot start now, or None. GUI thread."""
        if self.master is None or not self._vehicle_heard:
            return ("Terrain Upload: connect to the aircraft first - over "
                    "the flight controller's own USB cable.")
        self._usb_known.pop(self._active_connection(), None)
        allowed, what = self._terrain_where()
        if not allowed:
            return ("Terrain Upload works only over the flight controller's "
                    "own USB cable (or with ArduPilot's simulator). The link "
                    "in use, %s, is %s."
                    % (multilink.link_label(self._active_connection()), what))
        if self._was_armed:
            return "Terrain Upload: the aircraft is armed - disarm it first."
        if self._terrain_upload is not None or self._terrain_cmds:
            return "A terrain upload is already running."
        return None

    def start_terrain_upload(self, polygon):
        """Load the terrain of this area onto the aircraft. GUI thread;
        queued, and checked again on the link thread before anything is
        sent."""
        with self._link_lock:
            self._terrain_cmds.append(("start", list(polygon)))

    def stop_terrain_upload(self, reason="Stop was pressed"):
        with self._link_lock:
            self._terrain_cmds.append(("stop", reason))

    def _active_connection(self):
        if self._multi and self._active_link is not None:
            return self._active_link.connection_string
        return self.connection_string

    def _usb_where(self):
        """(is the link in use the flight controller's own USB, what it
        is). Asked of the operating system once per link per upload:
        listing the ports takes a moment, and a port does not change what
        it is while it stays plugged in."""
        connection = self._active_connection()
        known = self._usb_known.get(connection)
        if known is None:
            known = self._usb_check(connection)
            self._usb_known[connection] = known
        return known

    def _terrain_event(self, text, severity):
        """News of a terrain upload: on the feedback line, kept in the
        message log - a summary is longer than that line shows - and in a
        watched run's log."""
        self.command_feedback.emit(text)
        self.status_text_update.emit(text, severity)
        _log("TERRAIN", text)

    def _terrain_where(self):
        """(may terrain go to the aircraft on the link in use, what it is):
        the flight controller's own USB, or ArduPilot's simulator."""
        usb, what = self._usb_where()
        if usb:
            return True, what
        if self._simulator_holds(time.time()):
            return True, "ArduPilot's simulator (SITL)"
        return False, what

    # The simulator's answer stands for as long as the same device keeps
    # talking on the same connection. A pause this long in its heartbeat,
    # another connection, or another device sending, and it does not.
    SIMULATOR_QUIET_S = 10.0
    # On a listening UDP link, the devices heard from within this long are
    # the ones that could have answered.
    SIMULATOR_SENDER_S = 5.0
    # Once the answer stops standing, asked again this often, this many
    # times: the simulator started again says so as soon as the one it
    # replaced has been quiet long enough not to be taken for it, and
    # anything else never will.
    SIMULATOR_ASK_EVERY_S = 2.0
    SIMULATOR_ASKS = 8

    def _link_peer(self, now):
        """(the connection in use, the devices sending to it lately) - what
        the simulator's answer is tied to. The devices are known only on a
        listening UDP link, where anything may start sending to the port;
        on any other link the set is empty, and the connection is all.
        None for the devices if they could not be read."""
        conn = (self._active_link.conn
                if self._multi and self._active_link is not None
                else self.master)
        heard = getattr(conn, "clients_last_alive", None)
        if not heard:
            return conn, frozenset()
        try:
            return conn, frozenset(address for address, at
                                   in list(heard.items())
                                   if now - at <= self.SIMULATOR_SENDER_S)
        except RuntimeError:            # changed while being read
            return conn, None

    def _note_simulator_answer(self, now):
        """SIM_SPEEDUP answered with a value: the simulator - on the link in
        use, and from the one device sending on it. With two sending at
        once there is no telling which one answered, so neither is
        believed."""
        conn, senders = self._link_peer(now)
        if conn is None or senders is None or len(senders) > 1:
            return
        self._simulator = True
        self._simulator_peer = (conn, senders)
        self._simulator_asks_left = 0

    def _simulator_holds(self, now):
        """The simulator answered on this very connection, nothing else has
        sent on it since, and it has not gone quiet."""
        if not self._simulator or self._simulator_peer is None:
            return False
        conn, senders = self._link_peer(now)
        then_conn, then_senders = self._simulator_peer
        return (conn is not None and conn is then_conn
                and senders is not None and senders <= then_senders
                and now - self._vehicle_hb_at <= self.SIMULATOR_QUIET_S)

    def simulated(self):
        """Whether it is ArduPilot's simulator that is heard: by its answer,
        or because it has sent SIMSTATE, as no aircraft does. Only for what
        is told and kept here: terrain goes by _terrain_where alone."""
        return (self._simulator_holds(time.time())
                or "SIMSTATE" in getattr(self._link_peer(0.0)[0], "messages",
                                         ()))

    # Set back by more than this, the aircraft's clock has started again. Less
    # is a frame that arrived out of turn, or a switch to a link running late.
    BOOT_CLOCK_BACK_MS = 10_000

    def _note_boot_clock(self, msg):
        """Ask for the stream rates again if the aircraft has restarted.

        They are the aircraft's to remember, and it forgets them with its
        power: after a battery swap it streams its own defaults, and with
        the ground radio left on nothing here said it had been away.
        """
        if (msg.get_srcSystem() != self.master.target_system
                or msg.get_srcComponent() != self.master.target_component):
            return
        if (msg.get_type() == "ATTITUDE"
                and msg.time_boot_ms != self._attitude_ms):
            # A clock that stands still says nothing.
            self._attitude_ms = msg.time_boot_ms
            self._offsets.append(self._heard_mono - msg.time_boot_ms / 1000.0)
        before, self._boot_ms = self._boot_ms, msg.time_boot_ms
        if before is None or msg.time_boot_ms + self.BOOT_CLOCK_BACK_MS >= before:
            return
        self.restarts += 1
        self._placed_at = None
        self._soonest = None
        del self._offsets[:-1]
        now = time.time()
        for link in self._links:
            # Those not heard get theirs as they come back.
            link.rates_at = (now if link.conn is not None
                             and link.health.alive(now) else float("-inf"))
        self.apply_stream_rates()

    def _note_vehicle_heartbeat(self, now):
        """The aircraft's own heartbeat, on the link in use. When what said
        it was the simulator may no longer be what is talking - the link
        was switched or opened again, another device sent, or it went quiet
        - the answer is forgotten and the question asked again: the
        simulator says so again, an aircraft never does."""
        if (not self._multi and self._vehicle_hb_at
                and now - self._vehicle_hb_at >= self.LINK_RATES_AGAIN_S):
            # As each of several links does: _note_link_changes.
            self.apply_stream_rates()
        if self._simulator and not self._simulator_holds(now):
            self._simulator = False
            self._simulator_peer = None
            self._simulator_asks_left = self.SIMULATOR_ASKS
            self._simulator_ask_at = now
        if self._simulator_asks_left and now >= self._simulator_ask_at:
            self._simulator_asks_left -= 1
            self._simulator_ask_at = now + self.SIMULATOR_ASK_EVERY_S
            self._request_simulator_check()
        self._vehicle_hb_at = now
        for other, first in self._others.items():
            if first is not None and now - first >= self.OTHER_AFTER_S:
                self._others[other] = None      # both are there: not ours

    def _terrain_send(self, fn):
        try:
            with self._send_lock:
                if self.master is None:
                    return False
                fn(self.master.mav, self.master.target_system,
                   self.master.target_component)
            return True
        except Exception as e:
            _log("TERRAIN", "send failed: %s" % (e,))
            return False

    def _drive_terrain_upload(self, now):
        with self._link_lock:
            cmds, self._terrain_cmds = self._terrain_cmds, []
        for kind, arg in cmds:
            if kind == "start":
                if self._terrain_upload is None:
                    self._usb_known.clear()
                    self._terrain_upload = terrain_upload.TerrainUpload(
                        arg, _TerrainLinkIO(self))
            elif self._terrain_upload is not None:
                self._terrain_upload.stop(arg)
        if self._terrain_upload is not None:
            self._terrain_upload.tick()
            if self._terrain_upload.ended:
                self._terrain_upload = None

    def _link_busy(self):
        """Half-way through a conversation with the aircraft on one link."""
        return (self._mission_state is not None or self._ftp is not None
                or self._param_active or bool(self._param_writes)
                or self._fence_enable_pending is not None
                or self._fence_confirm_deadline is not None
                or bool(self._fence_enforce_tries)
                or self._fence_drop is not None
                or self._terrain_upload is not None)

    def _choose_link(self, now):
        """Ask the chooser whether to move, and move if it says so."""
        open_links = [l for l in self._links if l.conn is not None]
        lag = multilink.lags(now, {id(l): l.health for l in open_links})
        views = [multilink.LinkView(
                    id(l), l.conn is not None and l.health.alive(now),
                    l.health.alive_since, l.health.loss_pct,
                    lag.get(id(l), 0.0), l.order,
                    None if l.health.last_vehicle_at is None
                    else now - l.health.last_vehicle_at)
                 for l in self._links]
        key, why = self._chooser.decide(now, views, id(self._active_link),
                                        busy=self._link_busy())
        if key is None or key == id(self._active_link):
            return
        new = next(l for l in self._links if id(l) == key)
        old = self._active_link
        if why == "silent":
            # Unplugged or closed is not quiet: said as it is.
            reason = "%s %s" % (old.label, "failed" if old.conn is None
                                else "went quiet")
        elif why in ("loss", "lossy"):
            reason = "%s was losing %.0f%% of what the aircraft sent" % (
                old.label, old.health.loss_pct)
        elif why == "late":
            reason = "%s was %.1f s behind" % (old.label, lag.get(id(old), 0.0))
        else:
            # "now using A - A is 0.9 s quicker" named the same link twice
            # and left out the one it was quicker than.
            reason = "%.1f s quicker than %s" % (
                lag.get(id(old), 0.0) - lag.get(id(new), 0.0), old.label)
        self._use_link(new, "Link: now using %s - %s" % (new.label, reason),
                       4 if why in ("silent", "lossy", "late") else 6)

    def _use_link(self, new, text, severity):
        """Make this link the one in use, and say so."""
        with self._send_lock:
            self._active_link = new
            self.master = new.conn
            if (self._mission_state is not None and not self._mission_all_sent
                    and self._mission_kind == "mission"):
                # The aircraft asks for the items on the link it got the
                # count on. Offered here at once: see _drive_upload.
                self._upload_next = 0.0
        self._link_event(text, severity)

    def _chosen_link(self):
        """The link chosen by hand, or None."""
        if self._chosen is None:
            return None
        wanted = self._chosen.strip().lower()
        return next((l for l in self._links
                     if l.connection_string.strip().lower() == wanted), None)

    def _set_choice(self, connection_string, now):
        """By hand, or automatically again - as asked from the window."""
        if not connection_string:
            if self._chosen is not None:
                self._chosen = None
                # The chooser starts from here: no move the moment it is
                # handed back, only when one is earned again.
                self._chooser.last_move_at = now
                self._link_event("Link: choosing automatically again", 6)
            return
        self._chosen = connection_string
        link = self._chosen_link()
        if link is None:
            self._chosen = None
            return
        self._chooser.last_move_at = now
        if link is self._active_link:
            self._link_event("Link: %s chosen by hand - staying on it"
                             % link.label, 6)
        elif link.conn is not None and link.health.alive(now):
            self._use_link(link, "Link: now using %s - chosen by hand"
                           % link.label, 6)
        else:
            self._link_event(
                "Link: %s chosen by hand, but it is not carrying the "
                "aircraft yet - it will be used when it is" % link.label, 4)

    # A chosen link that went quiet is taken back only after it has
    # worked again for this long, so one flickering in and out does not
    # drag the ground station back and forth with it.
    CHOSEN_SETTLE_S = 3.0

    def _follow_choice(self, now):
        """Manual: the link chosen by hand - never left for being slower or
        lossier, which is the point of choosing. Left only while it is
        silent, for a link that works, and returned to once it has worked
        again for CHOSEN_SETTLE_S - or, if it keeps dropping out, once it
        is steady again (multilink.DropOuts): a ground station that stuck
        to a dead link because it was told to would leave the pilot with
        nothing.
        """
        chosen = self._chosen_link()
        if chosen is None:
            self._chosen = None
            return
        active = self._active_link

        def working(link):
            return (link is not None and link.conn is not None
                    and link.health.alive(now))

        if working(chosen):
            if active is chosen:
                return
            h = chosen.health
            # One that keeps dropping out is taken back only once it is
            # steady again: otherwise every few seconds of it working
            # dragged the ground station back, for the next drop to drag
            # it away. But at once if the link standing in for it has
            # stopped too - a chosen link just back beats one not working
            # at all, which is where it used to stay until the wait ran out.
            if (not working(active)
                    or (now - h.alive_since >= self.CHOSEN_SETTLE_S
                        and not chosen.drop_outs.unsteady)):
                self._use_link(chosen, "Link: back on %s - chosen by hand"
                               % chosen.label, 6)
            return
        if active is not chosen and working(active):
            return                      # already standing in for it
        fresh = [l for l in self._links if l is not chosen
                 and l.conn is not None and l.health.alive(now)
                 and now - l.health.last_vehicle_at
                 <= multilink.LinkChooser.FRESH_S]
        if not fresh:
            return
        stand_in = min(fresh, key=lambda l: (l.health.loss_pct, l.order))
        when = ("once it has worked for %.0f s" % multilink.DropOuts.STEADY_S
                if chosen.drop_outs.unsteady else "when it returns")
        self._use_link(stand_in, "Link: now using %s - %s, chosen by hand, "
                       "%s; back to it %s"
                       % (stand_in.label, chosen.label,
                          "failed" if chosen.conn is None else "went quiet",
                          when), 4)

    def _on_link(self, link, fn):
        """Run fn with every send going out on this link, then put it back.

        Holds the send lock throughout, so nothing else can send while
        self.master points somewhere other than the link in use.
        """
        if link.conn is None:
            return
        with self._send_lock:
            active = self.master
            self.master = link.conn
            try:
                fn()
            except Exception:
                pass
            finally:
                self.master = active

    def _link_event(self, text, severity=6):
        """A link change: on the feedback line now, and in the message log.

        And on the link line at once, rather than at its next second: in
        the rehearsal a screenshot taken 0.8 s after a move still showed
        the old link marked in use.
        """
        self.command_feedback.emit(text)
        self.status_text_update.emit(text, severity)
        self._stats_at = None
        _log("LINK", text[len("Link: "):] if text.startswith("Link: ")
             else text)

    # How often the log of a watched run gets every link's figures.
    LINKS_LOG_EVERY_S = 10.0

    def _log_links(self, now, out):
        """What each link measures, for the log a watched run keeps.

        The link line shows messages a second and loss; the delay is only
        in its tooltip, and the wait before a move by choice nowhere. So
        when the user's 2G test stayed on the slow link, the log could not
        say why. With these lines it can.
        """
        if len(out) < 2 or now < self._links_log_at:
            return
        self._links_log_at = now + self.LINKS_LOG_EVERY_S
        chosen = self._chosen_link()
        if chosen is not None:
            how = "chosen by hand: %s" % chosen.label
        else:
            left = (self._chooser.last_move_at + self._chooser.dwell(now)
                    - now)
            how = "automatic, a move by choice allowed %s" % (
                "now" if left <= 0 else "in %.0f s" % left)
            if self._link_busy():
                how += " once the transfer in progress is done"
        _log("LINKS", "%s | %s" % (how, " | ".join(
            "%s %s %.0f/s %.1f%% lost %.2f s behind"
            % (l["label"], l["state"], l["rx_mps"], l["loss_pct"],
               l["lag_s"]) for l in out)))

    def _emit_links_stats(self, now):
        """The link line's figures, one entry per link."""
        self._stats_at = now
        open_links = [l for l in self._links if l.conn is not None]
        lag = multilink.lags(now, {id(l): l.health for l in open_links})
        out = []
        for link in self._links:
            link.health.tick(now)
            alive = link.conn is not None and link.health.alive(now)
            if link.conn is None and not link.ever_up and link.error:
                state = "failed"
            elif not link.ever_up:
                # Still being opened counts as waiting: called "failed"
                # until its port opened, a radio just added read as
                # broken for its first second.
                state = "other" if link.foreign is not None else "waiting"
            elif not alive:
                state = "lost"
            elif link is self._active_link:
                state = "active"
            else:
                state = "standby"
            out.append({"label": link.label,
                        "connection": link.connection_string,
                        "chosen": link is self._chosen_link(),
                        "state": state,
                        "rx_mps": link.health.rx_mps,
                        "loss_pct": link.health.loss_pct,
                        "lag_s": lag.get(id(link), 0.0),
                        "error": link.error})
        self._log_links(now, out)
        # Bytes each way on the link in use, for the line as one link
        # draws it - which is how a single link reopened by this
        # machinery is still shown. pymavlink counts them per connection,
        # so a reopened connection starts again from zero and is only a
        # baseline the first time.
        active = self._active_link
        rx_bps = tx_bps = 0.0
        totals = None
        if active is not None and active.conn is not None:
            try:
                mav = active.conn.mav
                totals = (int(mav.total_bytes_received),
                          int(mav.total_bytes_sent))
            except Exception:
                totals = None
        last = self._link_bytes_last
        if (totals is not None and last is not None
                and last[0] is active.conn and now > last[1]):
            span = now - last[1]
            rx_bps = max(0, totals[0] - last[2]) / span
            tx_bps = max(0, totals[1] - last[3]) / span
        self._link_bytes_last = ((active.conn, now) + totals
                                 if totals is not None else None)
        self.link_stats_update.emit({
            "rx_bps": rx_bps, "tx_bps": tx_bps,
            "rx_mps": active.health.rx_mps if active else 0.0,
            "loss_pct": active.health.loss_pct if active else 0.0,
            "links": out,
            "manual": self._chosen is not None,
            # Drawn for one link only, opened again after a break. Each of
            # several says for itself that it is lost.
            "silent_s": self._note_silence(now) if len(out) == 1 else 0.0,
            "old_s": max(self._note_old_data(
                active.health.loss_pct if active else 0.0),
                self._note_late()),
            "heard_ago": self.heard_ago(),
        })

    def apply_stream_rates(self):
        """Tell the vehicle what to send us.

        Rates are per-link in ArduPilot, so this only shapes our own
        connection - another GCS talking to the same vehicle is unaffected.

        With full telemetry on, every message this class touches is put
        back to the vehicle's own default rate. Simply not asking is NOT
        enough: ArduPilot remembers a rate per ground station, not per
        connection, so a previously reduced set survives a reconnect and
        "full telemetry" would quietly deliver the reduced one.

        Every request is best effort. A vehicle that ignores these behaves
        exactly as it did before, so a firmware that does not support
        SET_MESSAGE_INTERVAL loses nothing.
        """
        if self._multi:
            # Per link, as above: every output port on the aircraft keeps
            # its own rates. A backup link left alone would carry the
            # vehicle's default stream, and a switch onto it would land on
            # something quite unlike the link it replaced.
            for link in list(self._links):
                self._on_link(link, self._apply_stream_rates_here)
            return
        self._apply_stream_rates_here()

    def _apply_stream_rates_here(self):
        """apply_stream_rates, on whichever link self.master is."""
        if self.master is None:
            return
        self._send_intervals(self._wanted_intervals())

    def _wanted_intervals(self):
        """What the aircraft is asked for: {message: microseconds between
        two, 0 for its own rate, -1 for none}."""
        wanted = dict(self.SUPPORTING_RATES)
        wanted["ATTITUDE"] = self._attitude_hz
        wanted["GLOBAL_POSITION_INT"] = self._position_hz

        if self._full_telemetry:
            # 0 means "your default rate", as distinct from -1 for off.
            intervals = {name: 0 for name in wanted}
            intervals.update({name: 0 for name in self.DISABLED_MESSAGES})
        else:
            intervals = {name: int(1_000_000 / hz) if hz > 0 else -1
                         for name, hz in wanted.items()}
            intervals.update({name: -1 for name in self.DISABLED_MESSAGES})
            if self._want_elevator:
                # The balance check reads the elevator output, so this one
                # comes back off the disabled list while the check is on.
                # 1 Hz is ample: no verdict is given on less than 30
                # seconds of steady flight, and it costs about 33 B/s.
                intervals["SERVO_OUTPUT_RAW"] = 1_000_000
        return intervals

    def _send_intervals(self, intervals):
        try:
            with self._send_lock:
                for name, interval in intervals.items():
                    msg_id = getattr(mavutil.mavlink,
                                     f"MAVLINK_MSG_ID_{name}", None)
                    if msg_id is not None:
                        self._set_interval(msg_id, interval)
        except Exception:
            pass

    def set_cog_enabled(self, enabled: bool):
        """Ask the vehicle for its elevator output, or stop asking.

        Stream rates and parameter reads only. Nothing on the vehicle is
        reconfigured, so switching this off leaves no trace to undo.
        """
        was = self._want_elevator
        self._want_elevator = bool(enabled)
        if self._want_elevator and not was:
            self._param_retries = 0
            self._param_retry_next = time.time() + self.PARAM_RETRY_EVERY_S
            self._scan_servo_functions()
            self._request_pid_mask()
            self._request_trim_throttle()
        elif self._pid_mask_current is not None:
            self._apply_pid_mask()
        self.apply_stream_rates()



    def _cg_setup_missing(self):
        """What the balance check still lacks, named, or "" if it is ready.

        Pure: it asks nothing of the aircraft. The retry decides what to
        request; this only reports what is still absent, so the arm
        transition can say whether the readout is going to work.
        """
        if self._elevator_ch is None:
            return "which output is the elevator"
        if (self._elevator_trim is None or self._elevator_min is None
                or self._elevator_max is None):
            return "the elevator's travel and trim"
        if self._pid_mask_current is None or self._pid_mask_wanted is not None:
            return "the pitch telemetry setting"
        return ""

    def _no_elevator(self):
        """Whether it is known that this aircraft has no elevator to read.

        An answer, and already on screen in its own words - not one still
        awaited, which is how arming and disarming used to report it.
        """
        return self._elevator_ch is None and (
            self._elevator_mixed
            or len(self._servo_scan_seen) >= self.SERVO_SCAN_CHANNELS)

    def _may_configure(self):
        """Whether this is a moment to be talking to the aircraft at all.

        Nothing the balance check needs is urgent and none of it has to
        happen in the air, so all of it waits for the ground. A ground
        station repeating parameter reads and writing a parameter while
        somebody is trying to fly is not a thing worth defending, whatever
        the measured risk turns out to be.

        Connected to in flight, the first second still counts as the ground:
        the reads sent on connecting are what the balance check has to go
        on for that flight. The one write does not go: see _set_pid_mask.
        """
        return self.master is not None and not self._was_armed

    def _retry_missing_params(self):
        """Ask again for anything the balance check still has not got.

        True while something is outstanding, False once everything has
        arrived - which is what stops the retrying.

        This exists because every one of these reads is fire-and-forget.
        Nothing acknowledges them and nothing notices a reply that never
        comes, so on a lossy link the elevator channel simply never
        arrives, the pitch PID bit is never set, and the CG readout waits
        for level cruise for ever with nothing on screen to say why. It
        worked on SITL for years because SITL loses nothing.
        """
        if not self._may_configure():
            return True             # not connected, or armed; keep waiting
        # What is known now. If this differs from last time then something
        # arrived, and a link still answering deserves to keep being asked.
        progress = (self._elevator_ch, len(self._servo_scan_seen),
                    self._elevator_trim, self._elevator_min,
                    self._elevator_max, self._pid_mask_current,
                    self._trim_throttle)
        if progress != self._param_progress:
            self._param_progress = progress
            self._param_retries = 0
        outstanding = False
        try:
            if self._elevator_ch is None:
                todo = [n for n in range(1, self.SERVO_SCAN_CHANNELS + 1)
                        if n not in self._servo_scan_seen]
                if todo:
                    outstanding = True
                    with self._send_lock:
                        for n in todo:
                            self.master.mav.param_request_read_send(
                                self.master.target_system,
                                self.master.target_component,
                                f"SERVO{n}_FUNCTION".encode(), -1)
            elif (self._elevator_trim is None or self._elevator_min is None
                    or self._elevator_max is None):
                # The channel is known but its travel and trim are not,
                # and without those an offset in microseconds cannot be
                # turned into a verdict.
                outstanding = True
                self._request_elevator_setup(self._elevator_ch)

            if self._pid_mask_current is None:
                # Without this the pitch bit is never set, so PID_TUNING
                # never arrives and the integrator - the faster of the two
                # signals - is silent.
                outstanding = True
                self._request_pid_mask()
            elif self._pid_mask_wanted is not None:
                # Read answered, write not yet echoed back. A lost
                # PARAM_SET is silent and the pitch telemetry it was meant
                # to switch on never starts, so it is sent again - but not
                # before the aircraft has had an interval to answer the
                # one already in flight. Writing twice because the echo
                # was merely slow is not a retry, it is a stutter.
                outstanding = True
                if (time.monotonic() - self._pid_mask_sent_at
                        >= self.PARAM_RETRY_EVERY_S):
                    self._set_pid_mask(self._pid_mask_wanted)
            if self._trim_throttle is None:
                outstanding = True
                self._request_trim_throttle()
        except Exception:
            return True
        return outstanding

    def _scan_servo_functions(self):
        """Ask what each output does, to find the one driving the elevator.

        One read per output, once, rather than a full parameter list: the
        vehicle carries about 1500 parameters and we want four of them.
        """
        if not self._may_configure():
            return
        self._servo_scan_seen.clear()
        self._elevator_ch = None
        self._elevator_mixed = False
        try:
            with self._send_lock:
                for n in range(1, self.SERVO_SCAN_CHANNELS + 1):
                    self.master.mav.param_request_read_send(
                        self.master.target_system,
                        self.master.target_component,
                        f"SERVO{n}_FUNCTION".encode(), -1)
        except Exception:
            pass

    # A fence travels over the mission protocol, told apart from the
    # flight plan only by the mission_type field - and that field exists
    # only in MAVLink 2. On a version 1 link it is not merely dropped:
    # the third argument of mission_clear_all_send is force_mavlink1
    # there, so a mission_type passed positionally is silently read as
    # that flag instead. The upload then goes out as an ordinary mission
    # and the fence corners overwrite the flight plan, with nothing
    # anywhere reporting a problem. So it is checked, once, up front.
    @staticmethod
    def _mission_type_supported():
        return "mission_type" in getattr(
            mavutil.mavlink.MAVLink_mission_item_int_message, "fieldnames", ())

    # Which MAVLink mission list each kind of upload is.
    MISSION_TYPES = {
        "mission": mavutil.mavlink.MAV_MISSION_TYPE_MISSION,
        "fence": mavutil.mavlink.MAV_MISSION_TYPE_FENCE,
    }

    def _mission_type_kwargs(self):
        """The mission_type argument, where the link can carry one.

        Passed by keyword, never by position. On a version 1 link the
        slot a positional would land in is force_mavlink1, so passing a
        type there sets a completely unrelated flag - and quietly.
        """
        if not self._mission_type_supported():
            return {}
        return {"mission_type": self.MISSION_TYPES[self._mission_kind]}

    # FENCE_ACTION 1 is RTL on Plane, and bit 2 of FENCE_TYPE is the
    # inclusion/exclusion polygon fence - both read off ArduPilot's own
    # parameter definitions rather than guessed.
    # How long to wait for the aircraft to say what its fence is set to
    # before enabling with only what is known. Enabling means adding the
    # polygon bit to FENCE_TYPE, and doing that without knowing the rest
    # of the mask switches off whatever else was in it.
    FENCE_PARAM_WAIT_S = 3.0
    # How long to wait for the aircraft to echo a fence parameter back. A
    # PARAM_SET draws no COMMAND_ACK, so the echo is the only proof it
    # landed - and a fence the pilot believes is on when it is not is
    # worse than no fence at all.
    FENCE_CONFIRM_S = 3.0
    # And how long one that comes later than that is still taken for the
    # answer. It can be the one that shows the polygon was left out.
    FENCE_ANSWER_S = 15.0

    # A parameter list arrives as a stream with no end marker, so "done"
    # is decided by it going quiet. Long enough that a slow radio mid-list
    # is not mistaken for the end.
    # How often the link meter reports. A second is short enough to see a
    # link go bad while it is happening, and long enough that the numbers
    # are not jittering too fast to read.
    LINK_STATS_INTERVAL_S = 1.0

    # How long to wait for the aircraft to echo a parameter back before
    # trying again. A PARAM_SET draws no acknowledgement of its own, so
    # the echo is the only evidence the value landed.
    PARAM_WRITE_ACK_S = 2.0
    # How many times to send one parameter before giving up on it.
    PARAM_WRITE_TRIES = 3

    # The counting rules - and the reasons for them - live with the
    # counter itself, multilink.SequenceCounter, which the single link and
    # each of several links all use. Named here as well for anything that
    # still looks for them on this class.
    SEQ_REORDER_LIMIT = multilink.SequenceCounter.REORDER_LIMIT
    SEQ_RADIO_TUPLE = multilink.SequenceCounter.RADIO

    # A stall really does mean stalled. PARAM_REQUEST_LIST restarts the
    # vehicle's streaming from the beginning, so a chase round started too
    # eagerly costs every parameter that was in flight - three seconds was
    # short enough on an LTE modem to restart the list before it had got
    # past the first few, for ever. A completed list finishes the moment
    # its last index lands, so waiting longer here costs nothing when the
    # download works.
    # ArduPilot serves its whole parameter set as one packed file over
    # MAVLink FTP, and that is how every current ground station reads
    # them: a chunked transfer with sequence numbers, gap detection and
    # retries, instead of thirteen hundred unacknowledged messages sent
    # once and hoped for. On a link that drops packets the difference is
    # not speed, it is whether the read completes at all.
    PARAM_FTP_FILE = "@PARAM/param.pck?withdefaults=1"
    # Long, because this is minutes of work on a slow link. Measured from
    # the last sign of progress rather than from the start, so a transfer
    # that is still moving is never cut off.
    PARAM_FTP_STALL_S = 40.0
    # The pack carries ArduPilot's own type codes, which are not
    # MAV_PARAM_TYPE. Mapped here so a value edited in the parameter
    # window goes back as the type the vehicle actually holds.
    PARAM_FTP_TYPES = {
        1: mavutil.mavlink.MAV_PARAM_TYPE_INT8,
        2: mavutil.mavlink.MAV_PARAM_TYPE_INT16,
        3: mavutil.mavlink.MAV_PARAM_TYPE_INT32,
        4: mavutil.mavlink.MAV_PARAM_TYPE_REAL32,
    }

    PARAM_QUIET_S = 12.0
    # The FIRST reply gets far longer. A vehicle behind an LTE modem can
    # take many seconds to start streaming, and three seconds of quiet
    # before it has said anything is not evidence that it has finished -
    # it is evidence that it has not begun.
    PARAM_FIRST_WAIT_S = 20.0
    # How many rounds WITHOUT PROGRESS before settling for what there is.
    # Counted that way rather than as attempts: a slow link can spend the
    # whole budget making steady headway and be cut off while it is still
    # working, which is what a fixed count did. Twenty of them at three
    # seconds is a minute of complete silence before giving up, and a
    # link that is answering at all never reaches it.
    PARAM_MAX_ROUNDS = 20
    # Asking for the whole list again is a blunt instrument: it restarts
    # the vehicle from parameter zero and discards whatever position it
    # had reached. Allowed twice, no more, and only while almost nothing
    # has arrived - after that the gaps are asked for by index, which is
    # what leaves a slow stream alone to finish.
    PARAM_MAX_LIST_REQUESTS = 2
    # Small batches, because the vehicle answers PARAM_REQUEST_READ one
    # at a time and a burst of a hundred and fifty is mostly dropped on
    # the floor. Twenty at a time, answered, beats a hundred and fifty
    # ignored.
    PARAM_CHASE_BATCH = 20
    # Once chasing by index the cycle is short: a batch is sent, its
    # answers come back, the next batch goes. Twelve seconds between
    # batches of twenty would take half an hour to walk a full list.
    PARAM_CHASE_QUIET_S = 3.0

    # A fence upload is a conversation of a dozen messages over a radio
    # that drops them. One lost item stalls the whole thing, and the pilot
    # is left looking at a shape that never changed - so try again before
    # saying it failed.
    FENCE_UPLOAD_RETRIES = 1

    FENCE_ACTION_RTL = 1
    FENCE_TYPE_POLYGON_BIT = 4

    def upload_fence(self, vertices, _retry=False):
        """Send a polygon inclusion fence and switch it on.

        Uses the same upload machinery as a mission, told to speak about
        the fence list instead. The two cannot overlap: whichever is in
        flight owns the state machine until it finishes or times out.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't upload fence")
            return False
        if len(vertices) < 3:
            self.command_feedback.emit(
                "A fence needs at least three corners")
            return False
        if any(abs(lon) > 180.0 for _lat, lon in vertices):
            # Longitudes start again there, and AC_PolyFence_loader::breached
            # compares them as they are: seen in SITL, the aircraft inside
            # such a fence was outside at once and flew home. Refused before
            # the aircraft is asked to forget the fence it has.
            self.command_feedback.emit(
                "Fence not sent: it crosses the 180 degree longitude line, "
                "and there the autopilot takes the aircraft to be outside")
            return False
        if not self._mission_type_supported():
            self.command_feedback.emit(
                "This link is MAVLink 1, which cannot carry a fence - "
                "the corners would be uploaded as waypoints and would "
                "replace the mission. Refusing.")
            return False
        if self._mission_state is not None:
            self.command_feedback.emit("An upload is already in progress")
            return False
        if not _retry:
            # Tried again, there is nothing to stop: a Read pressed since
            # has been waiting for this to end, and goes on waiting.
            self._stop_plan_read()

        # No home placeholder here - that is a flight-plan convention, and
        # a fence's first item is a real corner.
        if not _retry:
            # A fresh request gets a fresh allowance of retries; a retry
            # must not top its own allowance back up.
            self._fence_retry_left = self.FENCE_UPLOAD_RETRIES
            self._fence_retry_points = list(vertices)
            self._fence_last_sent = 0
        self._mission_all_sent = False
        self._mission_pending = [(lat, lon, 0.0) for lat, lon in vertices]
        self._mission_kind = "fence"
        self._mission_restart = False
        self._mission_state = "awaiting_clear_ack"
        self._mission_deadline = time.time() + MISSION_STEP_TIMEOUT_S
        self.command_feedback.emit(
            f"Uploading {len(vertices)}-corner fence...")
        try:
            with self._send_lock:
                # These are to stay: the last Clear has nothing more to say.
                self._fence_drop = None
                self.fence_gone, self._no_fence_said = False, None
                self.master.mav.mission_clear_all_send(
                    self.master.target_system,
                    self.master.target_component,
                    **self._mission_type_kwargs(),
                )
        except Exception as e:
            self._mission_state = None
            self._mission_pending = None
            self._mission_deadline = None
            self._mission_kind = "mission"
            self.command_feedback.emit(f"Fence upload failed: {e}")
            self._fence_certainty()
            self.fence_failed.emit(str(e))
            return False
        return True

    def _fence_certainty(self, refused=False):
        """What is certain about a fence that failed, for the pilot.

        The aircraft takes a fence as it gets the last corner, and its answer
        to that can be lost: then it has the fence, in force if one was on
        before. Only a last corner that never went out, or that it refused,
        is a fence it certainly does not have. A corner it was sent twice it
        refuses the second time, having taken it the first.
        """
        sent = self._fence_last_sent
        if refused and self._mission_all_sent:
            sent -= 1
        self.fence_unsure = sent > 0
        return ("The aircraft MAY have this fence." if self.fence_unsure
                else "The aircraft does NOT have this fence.")

    def cancel_fence_upload(self):
        """Drop a fence that is still on its way: the pilot cleared it.

        Left running it was accepted a moment later and switched on, with
        nothing on the map to show for it. True if there was one to drop.
        """
        with self._send_lock:
            self._fence_retry_left = 0
            if self._mission_state is None or self._mission_kind != "fence":
                return False
            self._mission_state = None
            self._mission_pending = None
            self._mission_deadline = None
            self._mission_kind = "mission"
            return True

    def cut_off_mission_upload(self):
        """The link was closed with a mission on its way. What to tell the
        pilot of it, or None if there was none.

        The aircraft goes on with the items that it got, and whether those
        were all of them is not heard any more.
        """
        with self._send_lock:
            if self._mission_state is None or self._mission_kind != "mission":
                return None
            self._mission_state = None
            self._mission_pending = None
            self._mission_deadline = None
        return (("Mission not confirmed - the aircraft MAY have it. "
                 if self._mission_was_sent else
                 "Mission cut off - the aircraft MAY have a part of it. ")
                + ("Try Start Mission again." if self._mission_restart
                   else "Press Update again."))

    def cut_off_fence_upload(self):
        """The link was closed with a fence on its way. True if one was.

        An upload begins with the aircraft forgetting the fence before, and
        whether it did is not heard any more. So neither of the two is to be
        shown as its fence when it says, connected again, that one is on.
        """
        if not self.cancel_fence_upload():
            return False
        self._fence_certainty()
        self.fence_wiped = True
        return True

    # The aircraft takes nothing about its fence for eight seconds after an
    # upload that stopped half-way, so longer than that.
    FENCE_DROP_FOR_S = 15.0
    FENCE_DROP_EVERY_S = 1.5

    def clear_fence(self, points=True):
        """Switch the fence off, and have the aircraft forget its points.

        Without `points` it is only switched off.

        Off alone left them stored: any other ground station went on drawing
        the fence, and FENCE_ENABLE = 1 brought it back.

        First off, then the points, and gone only when the aircraft says that
        it has none. It is asked how many it has before it is told to forget
        them: a firmware from before there was a list for the fence would take
        that for the mission. Such a one answers about the mission as well.

        The OFF itself is sent once, as ever. Its answer can be lost, so it
        is asked whether the fence is off.
        """
        self._stop_plan_read()
        if (points and self.master is not None
                and self._mission_type_supported()):
            now = time.time()
            with self._send_lock:
                self._fence_drop = _FenceDrop(
                    now + self.FENCE_DROP_FOR_S,
                    now + self.FENCE_DROP_EVERY_S)
        self.set_fence_enabled(False)

    # ---- Read: what is aboard ----------------------------------------------
    #
    # Asks and never tells: MISSION_REQUEST_LIST, MISSION_REQUEST_INT and
    # PARAM_REQUEST_READ, and the MISSION_ACK that closes a list. Nothing on
    # the aircraft is changed by it, in flight or on the ground.
    PLAN_READ_EVERY_S = 1.5
    PLAN_READ_TRIES = 10
    # A list is looked through a second time before it is believed. Another
    # ground station that put a new one aboard meanwhile left the first half
    # of the old mission and the second half of its own on the map, as what
    # the aircraft has, and Update sent that. Nothing is waited for in turn
    # the second time, so several are asked for at once.
    PLAN_CHECK_AT_ONCE = 4
    PLAN_FENCE_PARAMS = ("FENCE_ENABLE", "FENCE_TYPE", "FENCE_ACTION")
    _plan_read = None       # the read in progress, a PlanRead
    # From here on commands are not places flown to (MAV_CMD_NAV_LAST).
    PLAN_NAV_LAST = 95
    PLAN_FRAMES = {
        mavutil.mavlink.MAV_FRAME_GLOBAL: "ABSOLUTE",
        mavutil.mavlink.MAV_FRAME_GLOBAL_INT: "ABSOLUTE",
        mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT: "RELATIVE",
        mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT: "RELATIVE",
        mavutil.mavlink.MAV_FRAME_GLOBAL_TERRAIN_ALT: "TERRAIN",
        mavutil.mavlink.MAV_FRAME_GLOBAL_TERRAIN_ALT_INT: "TERRAIN",
    }

    def read_plan(self):
        """Read the mission and the fence that are aboard. True if started.

        plan_read says when both are there, whole. Until then, and if they
        never are, nothing has changed anywhere.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't read")
            return False
        with self._send_lock:
            if self._plan_read is not None:
                self.command_feedback.emit("Already reading from the aircraft")
                return False
            self._plan_result = None
            self._plan_read = PlanRead()
        self.command_feedback.emit(
            "Reading the mission and the geofence from the aircraft...")
        return True

    def check_fence(self, expected):
        """Read the fence that is aboard, alone, which should be this one, as
        _fence_zones gives them. True if started.

        fence_checked says what it is. Asks and never tells, as read_plan,
        but for all of it at once: on a poor link that is a few seconds, and
        was half a minute. And once is enough, if it is the one expected.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't change the fence")
            return False
        if not self._mission_type_supported():
            self.command_feedback.emit(
                "This link is MAVLink 1, which cannot carry a fence.")
            return False
        with self._send_lock:
            if self._plan_read is not None:
                self.command_feedback.emit("Already reading from the aircraft")
                return False
            self._plan_result = None
            self._plan_read = PlanRead(fence=expected)
        self.command_feedback.emit("Checking the geofence on the aircraft...")
        return True

    def _stop_plan_read(self, why="something else was sent meanwhile"):
        """What is aboard is about to be something else. True if it was
        being read."""
        with self._send_lock:
            was, self._plan_read = self._plan_read, None
            self._plan_result = None
        if was is not None and was.only_fence:
            self.fence_checked.emit(None, why)
            return False
        return was is not None

    def take_plan(self, read):
        """Before a read is put on the map: True if it is still what is
        aboard. From then on this link goes by it as well."""
        with self._send_lock:
            if self._plan_result is not read:
                return False
            self._plan_result = None
            places = [(i["lat"], i["lon"]) for i in read.mission]
            self._mission_items = self._mission_aboard = None
            if places:
                home = ((self._home_lat, self._home_lon)
                        if self._home_lat is not None
                        and self._home_lon is not None else places[0])
                self._mission_items = [home + ("WAYPOINT",)] + [
                    (i["lat"], i["lon"], i["cmd"]) for i in read.mission]
                if self._was_armed or not self._place_is_old:
                    # Its place is in this one. See upload_and_start_mission.
                    self._mission_aboard = [home] + places
            return True

    def _drive_plan_read(self, now):
        """Ask for the next piece, and for one that did not come again."""
        read = self._plan_read
        if read is None or now < read.next or self.master is None:
            return
        if (self._mission_state is not None or self._fence_drop is not None
                or self._alt_order is not None or not self._alt_is_alone()):
            return                      # those first: they share its answers
        if read.tries >= self.PLAN_READ_TRIES:
            self._plan_step_done(read, None)
            return
        try:
            with self._send_lock:
                if self._plan_read is not read:
                    return
                read.tries += 1
                read.next = now + self.PLAN_READ_EVERY_S
                mav = self.master.mav
                to = (self.master.target_system, self.master.target_component)
                if read.step == "state":
                    for name in self.PLAN_FENCE_PARAMS:
                        if name not in read.params:
                            mav.param_request_read_send(
                                *to, name.encode(), -1)
                    return
                kind = ({"mission_type": self.MISSION_TYPES[read.step]}
                        if self._mission_type_supported() else {})
                if read.count is None or (read.left is not None
                                          and not read.counted):
                    mav.mission_request_list_send(*to, **kind)
                elif read.only_fence and read.left is None:
                    read.asked = [i for i in range(read.count)
                                  if i not in read.some
                                  ][:self.PLAN_CHECK_AT_ONCE]
                    for index in read.asked:
                        mav.mission_request_int_send(*to, index, **kind)
                elif read.left is not None:
                    read.asked = sorted(read.left)[:self.PLAN_CHECK_AT_ONCE]
                    for index in read.asked:
                        mav.mission_request_int_send(
                            *to, read.first + index, **kind)
                else:
                    mav.mission_request_int_send(
                        *to, read.first + len(read.got), **kind)
        except Exception:
            pass                        # the tries end it

    def _plan_is_about(self, read, msg):
        """Whether this message belongs to the list being read."""
        return (read is not None and read.tries > 0
                and read.step in self.MISSION_TYPES
                and getattr(msg, "mission_type", 0)
                == self.MISSION_TYPES[read.step])

    def _on_plan_count(self, msg):
        read = self._plan_read          # read once: see MISSION_ACK
        if not self._plan_is_about(read, msg):
            return
        if read.count is not None:
            if read.left is not None and not read.counted:
                if msg.count != read.count:
                    self._plan_changed(read)
                    return
                read.counted = True
                read.tries, read.next = 0, 0.0
                self._drive_plan_read(time.time())
            return
        read.count = msg.count
        # The first of a mission is home, and no waypoint.
        read.first = 1 if read.step == "mission" else 0
        read.tries, read.next = 0, 0.0
        if read.count <= read.first:
            self._plan_step_done(read, [])
        else:
            self._drive_plan_read(time.time())

    def _on_plan_item(self, msg):
        read = self._plan_read
        if not self._plan_is_about(read, msg) or read.count is None:
            return
        now = time.time()
        if read.left is not None:
            index = msg.seq - read.first
            if index not in read.left:
                return
            # As text: a setting can be NaN, which is not equal to itself.
            if repr(self._plan_item(msg)) != repr(read.got[index]):
                self._plan_changed(read)
                return
            read.left.discard(index)
            read.tries = 1              # the rest of them are on their way
            if read.left.isdisjoint(read.asked):
                read.next = 0.0
        elif read.only_fence:
            if not 0 <= msg.seq < read.count or msg.seq in read.some:
                return
            read.some[msg.seq] = self._plan_item(msg)
            read.tries = 1              # as above
            if all(i in read.some for i in read.asked):
                read.next = 0.0
            if len(read.some) == read.count:
                read.got = [read.some[i] for i in range(read.count)]
                read.left, read.counted, read.tries = set(), False, 0
                if not self.same_fence(self._fence_zones(read.got),
                                       read.expected):
                    # Another one, or the halves of two. Looked at again.
                    read.left = set(range(read.count))
        elif msg.seq != read.first + len(read.got):
            return
        else:
            read.got.append(self._plan_item(msg))
            read.tries, read.next = 0, 0.0
            if read.first + len(read.got) >= read.count:
                read.left, read.counted = set(range(len(read.got))), False
        if read.left is not None and not read.left:
            try:
                with self._send_lock:
                    self.master.mav.mission_ack_send(
                        self.master.target_system,
                        self.master.target_component,
                        mavutil.mavlink.MAV_MISSION_ACCEPTED,
                        **({"mission_type": msg.mission_type}
                           if self._mission_type_supported() else {}))
            except Exception:
                pass                    # it closes the list; no more
            self._plan_step_done(read, read.got)
            return
        if now - read.told_at >= 1.0:
            read.told_at = now
            total = len(read.got) or len(read.some)
            self.command_feedback.emit("%s the %s: %d of %d" % (
                "Reading" if read.left is None else "Checking",
                "mission" if read.step == "mission" else "geofence",
                total if read.left is None else total - len(read.left),
                read.count - read.first))
        self._drive_plan_read(now)

    def _plan_changed(self, read):
        """Looked at again, the list is another one than it was."""
        with self._send_lock:
            if self._plan_read is not read:
                return
            self._plan_read = None
        if read.only_fence:
            self.fence_checked.emit(None, "somebody is changing it")
            return
        self.command_feedback.emit(
            "The %s on the aircraft was changed by somebody during the read "
            "- nothing was changed on the map. Press Read again."
            % ("mission" if read.step == "mission" else "geofence"))

    def _on_plan_param(self, name, value):
        read = self._plan_read
        if read is None or read.step != "state" or not read.tries:
            return
        read.params[name] = value
        if all(want in read.params for want in self.PLAN_FENCE_PARAMS):
            self._plan_step_done(read, None)

    def _plan_step_done(self, read, items):
        """One list is whole - or, as None, there was no answer about it."""
        if read.step == "mission":
            if items is None:
                with self._send_lock:
                    if self._plan_read is not read:
                        return
                    self._plan_read = None
                self.command_feedback.emit(
                    "No answer about the mission - nothing was changed on "
                    "the map. Press Read again.")
                return
            read.mission = items
            # Without a place for the type, that would be the mission again.
            step = "fence" if self._mission_type_supported() else None
        elif read.step == "fence":
            read.fence = None if items is None else self._fence_zones(items)
            step = "state" if items and not read.only_fence else None
        else:
            step = None
        if step is not None:
            read.count, read.got, read.tries, read.next = None, [], 0, 0.0
            read.left = None
            read.step = step
            return
        with self._send_lock:
            if self._plan_read is not read:
                return
            self._plan_read = None
            if not read.only_fence:
                self._plan_result = read
        if not read.only_fence:
            self.plan_read.emit(read)
        else:
            self.fence_checked.emit(
                read.fence, "no answer about its points"
                if read.fence is None else "")

    def _places_in(self, pending):
        """How many waypoints a mission going out has: without the home
        placeholder, and without what is no place in one that was read."""
        return sum(1 for p in pending[1:]
                   if len(p) < 6 or p[5] is None
                   or self._is_place(p[5][0], p[5][3], p[5][4]))

    def _is_place(self, command, x, y):
        """Whether an item is somewhere the aircraft flies to."""
        return bool(x or y) and command < self.PLAN_NAV_LAST

    def _plan_item(self, msg):
        """An item as the window keeps a waypoint, with the aircraft's own
        number. `placed`: somewhere it is flown to. `raw`: the item itself,
        for upload_and_start_mission to send it again as it is, whatever it
        is - ArduPlane then holds the very same (56 kinds tried in SITL,
        2026-12-28)."""
        name = next((n for n, command in self.MISSION_COMMANDS.items()
                     if command == msg.command), None)
        known = name is not None        # one that can be made here
        if not known:
            try:
                name = mavutil.mavlink.enums["MAV_CMD"][msg.command].name
                name = name.replace("MAV_CMD_NAV_", "").replace("MAV_CMD_", "")
            except KeyError:
                name = "COMMAND %d" % msg.command
        frame = self.PLAN_FRAMES.get(msg.frame)
        placed = (frame is not None
                  and self._is_place(msg.command, msg.x, msg.y))
        return {
            "seq": msg.seq, "lat": msg.x / 1e7, "lon": msg.y / 1e7,
            # To the centimetre, which is what the aircraft keeps.
            "alt": round(msg.z, 2), "cmd": name, "frame": frame,
            "known": known, "placed": placed,
            "raw": (msg.command, msg.frame,
                    (msg.param1, msg.param2, msg.param3, msg.param4),
                    msg.x, msg.y, msg.z),
        }

    @staticmethod
    def _fence_zones(items):
        """The items of a fence as the shapes they make: [(kind, points,
        radius), ...], kind being "in", "out" or "return"."""
        m = mavutil.mavlink
        polygons = {m.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION: "in",
                    m.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION: "out"}
        circles = {m.MAV_CMD_NAV_FENCE_CIRCLE_INCLUSION: "in",
                   m.MAV_CMD_NAV_FENCE_CIRCLE_EXCLUSION: "out"}
        zones, left = [], 0
        for item in items:
            place = (item["lat"], item["lon"])
            command, params = item["raw"][0], item["raw"][2]
            if command in polygons:
                if left <= 0:
                    # Every corner says how many its polygon has.
                    left = int(params[0])
                    zones.append((polygons[command], [], 0.0))
                zones[-1][1].append(place)
                left -= 1
            elif command in circles:
                zones.append((circles[command], [place], params[0]))
            elif command == m.MAV_CMD_NAV_FENCE_RETURN_POINT:
                zones.append(("return", [place], 0.0))
        return zones

    @staticmethod
    def same_fence(one, other):
        """The same shapes, corner by corner. The aircraft keeps a corner to
        the centimetre, and what is drawn on the map is finer than that."""
        return len(one) == len(other) and all(
            a[0] == b[0] and len(a[1]) == len(b[1])
            and abs(a[2] - b[2]) < 0.01
            and all(abs(p[0] - q[0]) < 2.5e-7 and abs(p[1] - q[1]) < 2.5e-7
                    for p, q in zip(a[1], b[1]))
            for a, b in zip(one, other))

    def _end_fence_drop(self, drop):
        """True if it was still this one."""
        with self._send_lock:
            if self._fence_drop is not drop:
                return False
            self._fence_drop = None
            return True

    def _fence_drop_heard(self, on):
        """What the aircraft says of FENCE_ENABLE, on the link's thread."""
        drop = self._fence_drop         # read once: see MISSION_ACK
        if drop is None:
            return
        if on:
            if drop.off:
                self._end_fence_drop(drop)  # somebody wants it after all
        elif not drop.off:
            drop.until = time.time() + self.FENCE_DROP_FOR_S
            drop.next = 0.0
            drop.off = True

    def _on_fence_count(self, msg):
        """How many points the aircraft says it has."""
        drop = self._fence_drop
        if (drop is None or not drop.off
                or getattr(msg, "mission_type", 0)
                != self.MISSION_TYPES["fence"]):
            return
        if msg.count:
            if not drop.held:
                drop.next = 0.0         # known now: it can go
            drop.held = msg.count
            drop.told = True
        elif self._end_fence_drop(drop) and drop.held:
            self.command_feedback.emit(
                "Fence points removed from the aircraft - " + (
                    "but it says a fence is still ON (FENCE_ENABLE is 0)"
                    if self.fence_state() == "reported" else "geofence OFF"))

    def _drive_fence_drop(self, now):
        """Have the points forgotten, and see that they are."""
        drop = self._fence_drop
        if drop is None:
            return
        if now >= drop.until:
            if (drop.held and not drop.told
                    and now < drop.next):
                return                  # its answer can still be on the way
            if self._end_fence_drop(drop):
                self.command_feedback.emit(
                    ("The aircraft still has its fence points"
                     if drop.told else
                     "No answer about the fence points - the aircraft may "
                     "still have them" if drop.off else
                     "The aircraft did not confirm the fence is off - its "
                     "points were not removed") + ". Hold Clear again.")
            return
        if (now < drop.next or self.master is None
                or self._mission_state is not None):
            return
        fence = self.MISSION_TYPES["fence"]
        try:
            with self._send_lock:
                if self._fence_drop is not drop:
                    return              # another fence, a moment ago
                drop.next = now + self.FENCE_DROP_EVERY_S
                to = (self.master.target_system, self.master.target_component)
                if not drop.off:
                    self.master.mav.param_request_read_send(
                        *to, b"FENCE_ENABLE", -1)
                    return
                if drop.held:
                    drop.told = False   # how many now, it has yet to say
                    self.master.mav.mission_clear_all_send(
                        *to, mission_type=fence)
                self.master.mav.mission_request_list_send(
                    *to, mission_type=fence)
        except Exception:
            pass                        # the time above ends it

    def fence_state(self):
        """What the aircraft last said of its polygons: "on", "off", or
        "ignored" - on, but with FENCE_TYPE leaving polygons out. Or
        "reported": a fence is in force, FENCE_ENABLE is 0, and whether it is
        the polygon or another one of FENCE_TYPE it does not say. None
        without its word."""
        if self.fence_gone:
            return "off"                # whatever FENCE_ENABLE is
        on = self._fence_params.get("FENCE_ENABLE")
        if on is None:
            return None
        kinds = self._fence_params.get("FENCE_TYPE")
        if (kinds is not None and not self._fence_holds_polygon()
                and (on or self._fence_word)):
            return "ignored"
        if on:
            if self._fence_said_off():
                return "off"
            if (self._fence_word is False
                    and self._fence_params.get("FENCE_ACTION") is None):
                return None
            return "on"
        if not self._fence_word:
            return "off"
        if kinds is None:
            return None
        return ("on" if int(kinds) == self.FENCE_TYPE_POLYGON_BIT
                else "reported")

    def fence_is_set(self):
        """Whether FENCE_ENABLE is 1, whatever that is worth."""
        return bool(self._fence_params.get("FENCE_ENABLE"))

    def read_fence_state(self):
        """The same, for a fence that was read. One sent from here has the
        polygon in FENCE_TYPE; of any other that is not known until the
        aircraft has said so."""
        state = self.fence_state()
        if state == "on" and self._fence_params.get("FENCE_TYPE") is None:
            return None
        return state

    # FENCE_ENABLE is a setting, and no more than that. From ArduPlane 4.6 on
    # a fence is switched on and off beside it - by MAV_CMD_DO_FENCE_ENABLE
    # from anywhere, by a switch on the transmitter, on arming with
    # FENCE_AUTOENABLE - and the setting stays as it was. Going by it alone,
    # Done said "armed" and Read said "ON" of a fence the aircraft flew
    # straight through, and "OFF" of one that sent it home.
    #
    # SYS_STATUS has it, whether any fence is in force: the bit is off exactly
    # when none is (AC_Fence::sys_status_enabled, read in 4.3 to 4.7), or when
    # FENCE_ACTION is 0. It means nothing without the "present" bit: there
    # are no points, as for a moment during every upload.
    #
    # Believed when it has been said twice, and not within these seconds of a
    # change to the settings: the echo of FENCE_ENABLE is up to a tenth of a
    # second ahead of the fence itself.
    FENCE_WORD_AFTER_S = 2.0

    def _note_mission_total(self, msg):
        """How many items its mission has: another ground station can have
        cleared it, or this can be another aircraft. ArduPlane says so from
        4.5 on, and a mission_state with it; before, both were 0. Believed
        when said twice, and not of a mission that is just being sent."""
        total = int(getattr(msg, "total", 0))
        said = (total if getattr(msg, "mission_state", 0) and total < 65535
                and self._mission_state is None else None)
        self.mission_total = said if said == self._total_said else None
        self._total_said = said

    # No points, and no other kind of fence in FENCE_TYPE: that is when the
    # "present" bit is off (AC_Fence::present, read in 4.1 to 4.7). Said for
    # so long, and not while a fence is being sent from here, it has none.
    # But one that it has stored is not counted before the aircraft knows
    # where it is (load_from_storage in AC_PolyFence_loader.cpp): after a
    # change of the battery every fence was called gone until the GPS was
    # there (simulator, 2027-01-02).
    NO_FENCE_S, NO_FENCE_TIMES = 5.0, 3

    def _note_no_fence(self, present):
        sending = self._fence_drop is not None or (
            self._mission_state is not None and self._mission_kind == "fence")
        if (present or sending or not self._fence_holds_polygon()
                or self._placed_at is None):
            # (Without the polygon in FENCE_TYPE it says so of any.)
            self._no_fence_said = None
            if self.fence_gone and (present or self._placed_at is not None):
                self.fence_gone = False
                self.fence_word_update.emit()
            return
        now = time.monotonic()
        since, times = self._no_fence_said or (now, 0)
        self._no_fence_said = (since, times + 1)
        if (not self.fence_gone and times + 1 >= self.NO_FENCE_TIMES
                and now - since >= self.NO_FENCE_S
                and self._placed_at >= since):
            self.fence_gone = True
            self.fence_word_update.emit()

    def _on_fence_word(self, msg):
        bit = mavutil.mavlink.MAV_SYS_STATUS_GEOFENCE
        self._note_no_fence(bool(msg.onboard_control_sensors_present & bit))
        if (not msg.onboard_control_sensors_present & bit
                or time.time() < self._fence_word_from):
            self._fence_word_seen = None
            if (self._fence_off_tell_at is not None
                    and time.time() >= self._fence_word_from):
                self._tell_fence_off()      # no points left, and no fence
            return
        word = bool(msg.onboard_control_sensors_enabled & bit)
        seen, self._fence_word_seen = self._fence_word_seen, word
        if (self.fence_on_unsure and word is seen
                and not self._fence_enforce_tries
                and self._fence_off_tell_at is None
                and self._fence_params.get("FENCE_ENABLE") is not None):
            # Said since hear_fence_afresh, so told, be it the same as ever.
            self.fence_on_unsure = False
            self._fence_word = word
            self.fence_word_update.emit()
            return
        if word is not seen or word is self._fence_word:
            return
        before = self.fence_state()
        self._fence_word = word
        if self._fence_off_tell_at is not None:
            self._tell_fence_off()
            return
        state = self.fence_state()
        if state == before:
            return
        if (self._fence_params.get("FENCE_ENABLE") and state in ("on", "off")
                and not (self._fence_enforce_tries
                         or self._fence_enforce_needed
                         or self._fence_polygon_late)):
            self.fence_enabled_update.emit(state == "on")
        else:
            self.fence_word_update.emit()

    def _forget_fence_word(self, word=None):
        self._fence_word = word
        self._fence_word_seen = None
        self._fence_word_from = time.time() + self.FENCE_WORD_AFTER_S

    # How long to wait for the aircraft's word on its fence, after an OFF that
    # followed an ON it never answered. Twice on a poor link, and the above.
    FENCE_AFRESH_S = 6.0

    def _tell_fence_off(self):
        """FENCE_ENABLE is 0, and the aircraft has said afresh whether a fence
        is on all the same - or has not been heard on it in time. Told at once
        it was by its word of before: "still ON", of a fence just gone off."""
        self._fence_off_tell_at = None
        self.fence_enabled_update.emit(False)

    def _fence_said_off(self):
        """Whether nothing is in force by the aircraft's own word. With
        FENCE_ACTION 0 it says so of every fence, so that must be known."""
        return (self._fence_word is False
                and bool(self._fence_params.get("FENCE_ACTION")))

    def fence_on_again(self):
        """Switch on the fence that is aboard, as it is: no points are sent.

        What goes out is what goes out for one just uploaded. Unanswered, it
        is asked whether the fence is on, and fence_on_unanswered says so.
        """
        self.set_fence_enabled(True, again=True)

    def fence_on_awaited(self):
        """fence_on_again is not answered yet: an OFF can be from before."""
        return self._fence_again

    def hear_fence_afresh(self):
        """That was not answered. What the aircraft says of its fence from
        now on is told by fence_word_update, and fence_on_unsure over."""
        with self._send_lock:
            self._forget_fence_word()
            self.fence_on_unsure = True

    def _ask_after_fence_again(self, now):
        """No answer to fence_on_again, or to the ON after an upload: on the
        link's thread, once."""
        # Under the lock, as switching it off is: not wanted any more, the
        # answer must not be taken for one to an ON.
        with self._send_lock:
            if not self._fence_again and self._fence_asked_until is None:
                return
            self._fence_again = False
            # Not known any more.
            self._fence_params.pop("FENCE_ENABLE", None)
            self._fence_forgotten = True
            self._ask_fence_enable(now)
            # What comes now is the answer to that ON.
            self._fence_asked_until = now + self.FENCE_ANSWER_S
        self.fence_on_unanswered.emit()

    def _ask_fence_enable(self, now):
        """_ask_limits_again asks for what is not known: for a minute here,
        as the map says until then that nobody knows."""
        self._limits_tries, self._limits_next = 4 * self.LIMITS_TRIES, now

    def set_fence_enabled(self, on: bool, again=False):
        """Turn the fence on or off, and make sure it is a fence.

        Enabling does three things, because FENCE_ENABLE alone is not
        enough: the polygon bit has to be set in FENCE_TYPE or the corners
        are ignored, and FENCE_ACTION decides what a breach does. The
        polygon bit is added to whatever FENCE_TYPE already holds rather
        than written over it - an altitude fence somebody set up is not
        ours to switch off.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't change the fence")
            return
        with self._send_lock:
            self.fence_on_unsure = False
            self._fence_again = bool(on and again)
            if (self._fence_again and self._fence_said_off()
                    and self._fence_params.get("FENCE_ENABLE")):
                # On by its setting and switched off beside it, as below. Seen
                # here: asked for anew, the settings are not known for a while.
                self._fence_enforce_needed = True
        if not on:
            # An enable still waiting for FENCE_TYPE would otherwise switch
            # it back on when the answer came.
            self._fence_enable_pending = None
            self._fence_read_retry = None
            with self._send_lock:
                self._fence_enforce_tries = 0
                self._fence_enforce_needed = False
                self._fence_asked_until = None
        else:
            with self._send_lock:
                self._fence_drop = None
        if on and self._fence_params.get("FENCE_TYPE") is None:
            # Ask what the mask holds and finish the job when the answer
            # arrives, rather than writing the polygon bit over the top of
            # an altitude fence somebody is relying on.
            self._request_fence_params()
            now_ = time.time()
            self._fence_enable_pending = now_ + self.FENCE_PARAM_WAIT_S
            self._fence_read_retry = now_ + self.FENCE_PARAM_WAIT_S / 2.0
            self.command_feedback.emit(
                "Reading the aircraft's fence settings first...")
            return
        self._apply_fence_enabled(on)

    def _apply_fence_enabled(self, on: bool):
        """Write the fence parameters and wait to be told they took."""
        if self.master is None:
            return
        if on and self._fence_params.get("FENCE_ENABLE"):
            # Already on, for an altitude or circle fence, and the polygon
            # new to it: see _drive_fence_enforce. Or on by its setting, and
            # switched off beside it: see _on_fence_word.
            had = self._fence_params.get("FENCE_TYPE")
            if (had is None or self._fence_polygon_late
                    or self._fence_said_off()
                    or not int(had) & self.FENCE_TYPE_POLYGON_BIT):
                self._fence_enforce_needed = True
        # Before the writes: the answer can be here before they are all out.
        self._fence_confirm_deadline = time.time() + self.FENCE_CONFIRM_S
        self._fence_asked_until = (time.time() + self.FENCE_ANSWER_S
                                   if on else None)
        if on:
            self._fence_on_unheard = True
            self._fence_off_tell_at = None
        try:
            with self._send_lock:
                if on:
                    known = self._fence_params.get("FENCE_TYPE")
                    want = (float(self.FENCE_TYPE_POLYGON_BIT) if known is None
                            else float(int(known) | self.FENCE_TYPE_POLYGON_BIT))
                    self._set_param(b"FENCE_TYPE", want)
                    self._set_param(b"FENCE_ACTION",
                                    float(self.FENCE_ACTION_RTL))
                self._set_param(b"FENCE_ENABLE", 1.0 if on else 0.0)
            if on and self._fence_enforce_needed:
                # After the writes: the command counts on FENCE_TYPE.
                self._fence_enforce_next = 0.0
                self._fence_enforce_tries = self.FENCE_ENFORCE_TRIES
            # Deliberately not "Fence enabled" - nothing has confirmed it
            # yet, and saying so before the aircraft agrees is how a lost
            # PARAM_SET becomes a fence the pilot thinks is protecting them.
            self.command_feedback.emit(
                "Fence ON requested - breach action RTL" if on
                else "Fence OFF requested")
        except Exception as e:
            self._fence_confirm_deadline = None
            self.command_feedback.emit(f"Failed to change the fence: {e}")

    # ArduPlane up to 4.7.3 works out which fences it enforces only when
    # FENCE_ENABLE changes. With one already on - an altitude fence, say -
    # writing FENCE_ENABLE=1 again changes nothing, and a polygon added to
    # FENCE_TYPE was stored and never enforced: the map said armed and the
    # aircraft flew straight through it. MAV_CMD_DO_FENCE_ENABLE switches
    # the polygon on by itself. Turning FENCE_ENABLE off and on would do it
    # too, but one lost packet between the two would leave the aircraft
    # without the fence it had.
    FENCE_ENFORCE_TRIES = 5
    FENCE_ENFORCE_EVERY_S = 1.5

    def _drive_fence_enforce(self, now):
        """Ask for the polygon to be enforced until the aircraft agrees."""
        if not self._fence_enforce_tries or self.master is None:
            return
        if now < self._fence_enforce_next:
            return
        if self._fence_enforce_tries == 1:
            self._fence_not_enforced()
            return
        held = self._fence_params.get("FENCE_TYPE")
        try:
            with self._send_lock:
                if not self._fence_enforce_tries:
                    return      # switched off a moment ago
                self._fence_enforce_tries -= 1
                self._fence_enforce_next = now + self.FENCE_ENFORCE_EVERY_S
                if not self._fence_holds_polygon():
                    # That write has not been echoed, and without it the
                    # command below is refused.
                    self._set_param(b"FENCE_TYPE", float(
                        int(held or 0) | self.FENCE_TYPE_POLYGON_BIT))
                if not self._fence_means_rtl():
                    self._set_param(b"FENCE_ACTION",
                                    float(self.FENCE_ACTION_RTL))
                self.master.mav.command_long_send(
                    self.master.target_system, self.master.target_component,
                    mavutil.mavlink.MAV_CMD_DO_FENCE_ENABLE, 0,
                    1, self.FENCE_TYPE_POLYGON_BIT, 0, 0, 0, 0, 0)
        except Exception:
            pass

    def _fence_holds_polygon(self):
        """Whether FENCE_TYPE, as the aircraft last gave it, has the polygon."""
        held = self._fence_params.get("FENCE_TYPE")
        return held is not None and bool(int(held) & self.FENCE_TYPE_POLYGON_BIT)

    def _fence_means_rtl(self):
        """Whether FENCE_ACTION, as the aircraft last gave it, is the RTL
        that "armed" on the map speaks of."""
        return self._fence_params.get("FENCE_ACTION") == self.FENCE_ACTION_RTL

    def _on_fence_enforce_ack(self, result):
        """The aircraft's answer to _drive_fence_enforce."""
        if not self._fence_enforce_tries:
            return
        if (result == mavutil.mavlink.MAV_RESULT_ACCEPTED
                and self._fence_holds_polygon() and self._fence_means_rtl()):
            self._forget_fence_word(True)       # this is a newer one
            self._fence_enforce_tries = 0
            self._fence_enforce_needed = False
            self._fence_polygon_late = False
            self.fence_enabled_update.emit(True)
        # Anything else is asked again: the corners may still be settling
        # in, and the last try says so if it never comes right.

    def _fence_not_enforced(self):
        self._fence_enforce_tries = 0
        self.command_feedback.emit(
            "The aircraft did not confirm the polygon fence - do not rely "
            "on it.")
        self.fence_on_unanswered.emit()

    def _set_param(self, name: bytes, value: float):
        """One PARAM_SET. Caller holds the send lock."""
        self.master.mav.param_set_send(
            self.master.target_system, self.master.target_component,
            name, float(value), mavutil.mavlink.MAV_PARAM_TYPE_REAL32)

    def _request_fence_params(self):
        """What the aircraft's fence is set to do, before we change it.

        FENCE_TYPE especially: it is a bitmask, and a polygon is only one
        bit of it. Writing the polygon bit without knowing what else was
        set would quietly switch off an altitude fence somebody was
        relying on.
        """
        if self.master is None:
            return
        self._fence_params.clear()
        try:
            with self._send_lock:
                for name in (b"FENCE_ENABLE", b"FENCE_ACTION", b"FENCE_TYPE"):
                    self.master.mav.param_request_read_send(
                        self.master.target_system,
                        self.master.target_component, name, -1)
        except Exception:
            pass

    # Terrain following is a parameter, not a command, and a PARAM_SET is
    # fire-and-forget: there is no acknowledgement, only the echoed
    # PARAM_VALUE. On a link that drops packets a press can therefore go
    # nowhere silently, and a pilot believing terrain following is on when
    # it is off is the wrong way round for that mistake. So it is repeated
    # until the aircraft echoes it, on the same bounded terms as a mode
    # change: long enough to ride out a dropout, short enough that it
    # cannot fight somebody changing it elsewhere.
    TF_RETRY_EVERY_S = 1.5
    TF_RETRY_FOR_S = 12.0

    def _request_simulator_check(self):
        """Ask whether the aircraft is ArduPilot's simulator.

        SIM_SPEEDUP is one of the simulator's own settings; a flight
        controller has none of them. A real aircraft answers this read with
        PARAM_ERROR "does not exist" (or, on older firmware, not at all) -
        no message for the pilot either way - and the simulator with its
        value. That answer is what lets Terrain Upload run against SITL,
        which talks over the network, while a real aircraft on any link but
        its USB - a radio, or LTE arriving on 127.0.0.1 - is still refused.
        Asked on connecting, and asked again whenever the answer stops
        standing (_note_vehicle_heartbeat): a real aircraft reached later
        in the same session, by Add Link or on the same port, is never
        taken for the simulator that answered before it.
        """
        if self.master is None:
            return
        try:
            with self._send_lock:
                self.master.mav.param_request_read_send(
                    self.master.target_system, self.master.target_component,
                    b"SIM_SPEEDUP", -1)
        except Exception:
            pass

    def _request_terrain_follow(self):
        """Ask what TERRAIN_FOLLOW is, rather than assuming it is off."""
        if self.master is None:
            return
        try:
            with self._send_lock:
                self.master.mav.param_request_read_send(
                    self.master.target_system, self.master.target_component,
                    b"TERRAIN_FOLLOW", -1)
        except Exception:
            pass

    def set_terrain_follow(self, on: bool):
        """Turn terrain following on or off on the aircraft.

        Deliberately allowed in flight. The armed gate exists to stop
        MavGCS chattering at a flying aircraft on its own account - the
        balance check's reads, the whole parameter list - not to stop the
        pilot from pressing something. Terrain following is exactly the
        kind of thing wanted in the air, and it is one small write.
        """
        if self.master is None:
            self.command_feedback.emit(
                "Not connected - can't change terrain following")
            return
        want = bool(on)
        self._tf_wanted = want
        now = time.time()
        self._tf_retry_next = now + self.TF_RETRY_EVERY_S
        self._tf_retry_until = now + self.TF_RETRY_FOR_S
        self._send_terrain_follow(want)
        # Report straight away so the button can show it is working; the
        # state shown is still the aircraft's last word, not the wish.
        self._emit_terrain_follow()
        self.command_feedback.emit(
            "Terrain following: asked for %s" % ("on" if want else "off"))

    def _send_terrain_follow(self, want):
        try:
            with self._send_lock:
                self._set_param(b"TERRAIN_FOLLOW", 1.0 if want else 0.0)
        except Exception as e:
            self.command_feedback.emit(
                "Failed to set terrain following: %s" % e)

    def _emit_terrain_follow(self):
        self.terrain_follow_update.emit(bool(self._terrain_follow),
                                        self._tf_wanted is not None)

    def _drive_terrain_follow(self, now):
        """Send the outstanding TERRAIN_FOLLOW again, or give up on it."""
        if self._tf_wanted is None or self.master is None:
            return
        if now >= self._tf_retry_until:
            wanted = self._tf_wanted
            self._tf_wanted = None
            self._emit_terrain_follow()
            self.command_feedback.emit(
                "Terrain following: the aircraft never confirmed %s - too "
                "much of the link is being lost. Press it again."
                % ("on" if wanted else "off"))
            return
        if now < self._tf_retry_next:
            return
        self._tf_retry_next = now + self.TF_RETRY_EVERY_S
        self._send_terrain_follow(self._tf_wanted)
        # Ask as well as tell: on a link losing packets in both directions
        # the echo is as likely to go missing as the write.
        self._request_terrain_follow()

    def _on_terrain_follow_value(self, value):
        """A TERRAIN_FOLLOW reading, from wherever it came."""
        state = bool(int(value))
        # The first reading is not a change: there is nothing it was before.
        changed = (self._terrain_follow is not None
                   and state != self._terrain_follow)
        self._terrain_follow = state
        if self._tf_wanted is not None and state == self._tf_wanted:
            self._tf_wanted = None          # the aircraft agrees; done
            self.command_feedback.emit(
                "Terrain following is %s" % ("on" if state else "off"))
        elif changed:
            # Somebody else moved it - the parameter window, another
            # ground station, or a parameter file being loaded.
            self.command_feedback.emit(
                "Terrain following changed to %s on the aircraft"
                % ("on" if state else "off"))
        self._emit_terrain_follow()

    def _request_battery_limits(self):
        """What the pack holds, and what the aircraft calls too low.

        Two reads rather than a parameter list, the same as every other
        parameter this program wants.
        """
        if self.master is None:
            return
        self._batt_params.clear()
        try:
            with self._send_lock:
                for name in (b"BATT_CAPACITY", b"BATT_LOW_MAH"):
                    self.master.mav.param_request_read_send(
                        self.master.target_system,
                        self.master.target_component, name, -1)
        except Exception:
            pass

    # A few more tries at the reads made on connecting that something on
    # screen depends on, then no more: an aircraft without a battery monitor
    # never answers for a battery.
    LIMITS_TRIES = 5
    LIMITS_EVERY_S = 3.0

    def _ask_limits_again(self, now):
        """Repeat the reads made on connecting that were never answered.

        Each was asked for once. One packet lost, and the reserve was taken
        as nothing for the rest of the session - Home Reach saying OK where
        the answer was NO - or the capacity stayed unknown, or the Terrain
        Follow button stayed dark over an aircraft that had it on, or a
        fence already on was not known to be, and a polygon added to it was
        drawn as armed and never enforced. Reads only, and none at all on a
        link that answered.
        """
        if not self._limits_tries or now < self._limits_next:
            return
        missing = [name for name in ("BATT_CAPACITY", "BATT_LOW_MAH")
                   if name not in self._batt_params]
        if self._terrain_follow is None:
            missing.append("TERRAIN_FOLLOW")
        if (self._fence_enable_pending is None
                and self._fence_confirm_deadline is None):
            # Not in the middle of changing it: that brings its own answers.
            missing += [name for name in ("FENCE_ENABLE", "FENCE_TYPE")
                        if name not in self._fence_params]
        if not missing or self.master is None:
            self._limits_tries = 0
            return
        self._limits_tries -= 1
        self._limits_next = now + self.LIMITS_EVERY_S
        try:
            with self._send_lock:
                for name in missing:
                    self.master.mav.param_request_read_send(
                        self.master.target_system,
                        self.master.target_component, name.encode(), -1)
        except Exception:
            pass

    def _is_flight_battery(self, msg):
        """Whether this BATTERY_STATUS is the one everything else describes.

        An aircraft with two battery monitors reports them in turn, told
        apart only by id, and BATT_CAPACITY, BATT_LOW_MAH and SYS_STATUS are
        all about the first. Read as one pack, Home Reach averaged the two
        and said OK where the answer was NO.

        The first with a current sensor, that is: where only the second has
        one, its figures go on being shown as they always were. A battery
        other than the first is believed once it has come round again
        without a better one turning up in between.
        """
        this = int(getattr(msg, "id", 0))
        seen = self._batteries.setdefault(this, [0, False])
        seen[0] += 1
        seen[1] = getattr(msg, "current_consumed", -1) >= 0
        if this == 0:
            return True
        if any(other < this and has_current
               for other, (_n, has_current) in self._batteries.items()):
            return False
        return seen[0] >= 2

    # Each is heard of every second or two.
    BATTERY_FRESH_S = 10.0

    def _worst_battery(self, this, state, now):
        """The charge state to show, `this` one's being `state`.

        Without a current sensor on the first battery two of them count, and
        with each shown as it was heard the warning came and went every other
        second. So the worse of them: low, critical, emergency.
        """
        self._battery_states[this] = (state, now)
        return max((s for s, at in self._battery_states.values()
                    if now - at <= self.BATTERY_FRESH_S),
                   key=lambda s: s if s <= 4 else 0)

    def _request_trim_throttle(self):
        """The cruise power the airframe was trimmed for.

        Thrust line offset means throttle changes pitch, so the elevator
        only says something about the balance at this power setting.
        """
        if not self._may_configure():
            return
        try:
            with self._send_lock:
                self.master.mav.param_request_read_send(
                    self.master.target_system, self.master.target_component,
                    b"TRIM_THROTTLE", -1)
        except Exception:
            pass

    def _request_elevator_setup(self, ch):
        """Travel and reversal for the output we settled on.

        The travel sets what counts as a large offset - 40us means
        something different on a 1000-2000 setup than on 1100-1900 - and
        the reversal decides which way is up.
        """
        if not self._may_configure():
            return
        try:
            with self._send_lock:
                for suffix in ("MIN", "MAX", "REVERSED", "TRIM"):
                    self.master.mav.param_request_read_send(
                        self.master.target_system,
                        self.master.target_component,
                        f"SERVO{ch}_{suffix}".encode(), -1)
        except Exception:
            pass

    def _elevator_offset(self, raw):
        """(microseconds off centre, fraction of half travel) for one PWM.

        Above centre is nose-up demand on a normal channel, which is the
        up elevator a nose-heavy aircraft has to carry to stay level. A
        reversed output means the same demand comes out the other side of
        centre, so the sign follows SERVOn_REVERSED.
        """
        if not raw:
            return None
        offset = float(raw) - self.SERVO_NEUTRAL_US
        if self.elevator_up_is_below():
            offset = -offset
        return offset, offset / self._elevator_half_us

    def elevator_up_is_below(self) -> bool:
        """Whether up elevator lies below centre on this aircraft."""
        if self._elev_dir_override == "below":
            return True
        if self._elev_dir_override == "above":
            return False
        return self._elevator_reversed

    def set_elevator_direction(self, mode: str):
        """"auto", "below" or "above"."""
        self._elev_dir_override = (
            mode if mode in ("auto", "below", "above") else "auto")

    def elevator_description(self) -> str:
        """One line describing what was found, for the settings dialog.

        Shown so that a wrong conclusion is caught on the ground, in
        seconds, rather than by disbelieving a verdict after a flight.
        """
        if self._elevator_ch is None:
            return ""
        ch = self._elevator_ch
        side = "below" if self.elevator_up_is_below() else "above"
        bits = [f"Elevator on output {ch}, up is {side} 1500us"]
        if self._elev_dir_override == "auto":
            bits.append(f"(SERVO{ch}_REVERSED={int(self._elevator_reversed)})")
        else:
            bits.append("(set by you)")
        if self._elevator_trim is not None:
            bits.append(f", trim {self._elevator_trim:.0f}us")
        if self._elevator_min is not None and self._elevator_max is not None:
            bits.append(f", travel {self._elevator_min:.0f}-"
                        f"{self._elevator_max:.0f}us")
        return " ".join(bits[:2]) + "".join(bits[2:])

    def _on_servo_param(self, name, value):
        """One SERVOn_* parameter, while working out the elevator."""
        m = re.fullmatch(r"SERVO(\d+)_(\w+)", name)
        if not m:
            return
        ch, suffix = int(m.group(1)), m.group(2)

        if suffix == "FUNCTION":
            func = int(value)
            self._servo_scan_seen.add(ch)
            mixed = self.SERVO_FUNCTION_MIXED.get(func)
            if mixed is not None and self._elevator_ch is None:
                self._elevator_mixed = True
                self.elevator_status.emit(f"{mixed} mixing not supported")
                return
            if func == self.SERVO_FUNCTION_ELEVATOR:
                self._elevator_ch = ch
                self.elevator_status.emit("")
                self._request_elevator_setup(ch)
            elif (self._elevator_ch is None and not self._elevator_mixed
                    and len(self._servo_scan_seen) >= self.SERVO_SCAN_CHANNELS):
                self.elevator_status.emit("no elevator output found")
            return

        if self._elevator_ch != ch:
            return
        if suffix == "REVERSED":
            self._elevator_reversed = bool(int(value))
        elif suffix == "TRIM":
            self._elevator_trim = float(value)
        elif suffix in ("MIN", "MAX"):
            setattr(self, f"_elevator_{suffix.lower()}", float(value))
            lo, hi = self._elevator_min, self._elevator_max
            if lo is not None and hi is not None and hi > lo:
                self._elevator_half_us = (hi - lo) / 2.0

    # Bit 1 (value 2) is pitch, per GCS_PID_MASK's own documentation.
    PID_MASK_PITCH = 2

    def _request_pid_mask(self):
        if not self._may_configure():
            return
        try:
            with self._send_lock:
                self.master.mav.param_request_read_send(
                    self.master.target_system, self.master.target_component,
                    b"GCS_PID_MASK", -1)
        except Exception:
            pass

    def _on_pid_mask(self, value: int):
        """The vehicle told us its current mask.

        Latched on first sighting only: this also fires for the echo of
        our own write, and taking that as the original would mean
        restoring the aircraft to our value rather than to its own.
        """
        if self._pid_mask_original is None:
            self._pid_mask_original = value
        self._pid_mask_current = value
        if self._pid_mask_wanted is not None and value == self._pid_mask_wanted:
            self._pid_mask_wanted = None        # confirmed by the aircraft
        self._apply_pid_mask()

    def _apply_pid_mask(self):
        """Set or clear only the pitch bit, leaving the rest as found."""
        if self._pid_mask_current is None:
            return
        if self._want_elevator:
            wanted = self._pid_mask_current | self.PID_MASK_PITCH
        else:
            # Back to whatever the pitch bit was before we arrived, rather
            # than simply clearing it - somebody may have wanted it on.
            was_set = (self._pid_mask_original or 0) & self.PID_MASK_PITCH
            wanted = ((self._pid_mask_current & ~self.PID_MASK_PITCH)
                      | was_set)
        if wanted != self._pid_mask_current:
            self._set_pid_mask(wanted)
        else:
            self._pid_mask_wanted = None        # nothing outstanding

    def _restore_pid_mask(self):
        """Put the mask back exactly as it was found."""
        if (self._pid_mask_original is None
                or self._pid_mask_current == self._pid_mask_original):
            return
        self._set_pid_mask(self._pid_mask_original)

    def _set_pid_mask(self, value: int):
        """Ask for a mask. Believed only when the aircraft echoes it back.

        Deliberately does not record the value as current: a PARAM_SET
        gets no acknowledgement, and on a link losing most of its packets
        assuming success means the pitch telemetry silently never starts
        and nothing anywhere reports a problem.
        """
        if not self._may_configure():
            return
        self._pid_mask_wanted = value
        if self._heard_armed:
            return              # owed: it is written once back on the ground
        self._pid_mask_sent_at = time.monotonic()
        try:
            with self._send_lock:
                self.master.mav.param_set_send(
                    self.master.target_system, self.master.target_component,
                    b"GCS_PID_MASK", float(value),
                    mavutil.mavlink.MAV_PARAM_TYPE_INT16)
        except Exception:
            pass

    def _restore_default_rates(self):
        """Put every message we touched back to the vehicle's own rate."""
        if self._multi:
            # On every link: each one's rates were set separately.
            for link in list(self._links):
                self._on_link(link, self._restore_default_rates_here)
            return
        self._restore_default_rates_here()

    def _restore_default_rates_here(self):
        """_restore_default_rates, on whichever link self.master is."""
        if self.master is None or self._full_telemetry:
            return          # full telemetry never changed anything
        names = list(self.SUPPORTING_RATES) + list(self.DISABLED_MESSAGES) + [
            "ATTITUDE", "GLOBAL_POSITION_INT"]
        try:
            with self._send_lock:
                for name in names:
                    msg_id = getattr(mavutil.mavlink,
                                     f"MAVLINK_MSG_ID_{name}", None)
                    if msg_id is not None:
                        self._set_interval(msg_id, 0)   # 0 = vehicle default
        except Exception:
            pass

    def _set_interval(self, msg_id: int, interval_us: int):
        """One SET_MESSAGE_INTERVAL: microseconds between messages,
        0 for the vehicle's default rate, -1 to stop it entirely."""
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL,
            0, msg_id, interval_us, 0, 0, 0, 0, 0,
        )

    def set_home(self, lat: float, lon: float, alt_amsl: float):
        """Move the vehicle's home to a coordinate.

        Sent as COMMAND_INT rather than COMMAND_LONG on purpose: the long
        form carries a coordinate in float32 parameters, which cannot hold
        a latitude to better than about a metre. The int form carries it
        as degrees times 1e7, which is exact.

        param1 = 0 means "use the location in this message" rather than
        "use where the vehicle is standing".

        Nothing here decides whether the vehicle will accept it. Home is
        refused in some states, and the COMMAND_ACK that comes back is
        the only answer that counts - which is why the marker is not moved
        until the vehicle reports its new home itself.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't set home")
            return
        try:
            with self._send_lock:
                self.master.mav.command_int_send(
                    self.master.target_system,
                    self.master.target_component,
                    mavutil.mavlink.MAV_FRAME_GLOBAL,
                    mavutil.mavlink.MAV_CMD_DO_SET_HOME,
                    0, 0,                      # current, autocontinue
                    0,                         # param1: use the location below
                    0, 0, 0,
                    int(round(lat * 1e7)),
                    int(round(lon * 1e7)),
                    float(alt_amsl),
                )
            self.command_feedback.emit(
                "Home change requested: %.6f, %.6f at %.0f m AMSL"
                % (lat, lon, alt_amsl))
        except Exception as e:
            self.command_feedback.emit(f"Failed to set home: {e}")

    def _count_sequence(self, msg):
        """Count genuinely missing frames, per sender.

        pymavlink's own counter cannot be used for this. It computes
        diff = (seq2 - seq) % 256, so a frame arriving one place late
        wraps to 255 and a single reordered packet is reported as 256
        lost. Over UDP, where reordering and duplication are routine,
        that turns a link losing a few percent into one that appears to
        lose ninety - measured on this project's own aircraft, reading
        87% and 6% alternately while sitting still on a bench.

        Sequence numbers belong to the sender, so they are counted per
        (system, component): two sources interleaving are not losses.

        The rules themselves are multilink.SequenceCounter's, shared with
        every one of several links. Out of order or duplicated, a frame
        takes back the loss it was counted as when its successor came
        first; heard again after a silence, a sender is resumed rather
        than read as a long run of late frames - which once took back
        every loss counted before an outage.
        """
        try:
            key, seq, checked = multilink.sender_and_sequence(msg)
        except Exception:
            return
        if self.master is not None and key[0] != self.master.target_system:
            # Another ground station, by way of the aircraft: it passes on
            # some of what that one sends and not the rest, and the rest
            # read as lost.
            return
        self._seq.count(key, seq, time.time(), checked)

    # How long after another aircraft is first heard ours has to be heard.
    OTHER_AFTER_S = 3.0

    def _from_another_aircraft(self, msg, mtype):
        """Whether this is from an aircraft other than the one connected.

        Two radios on one frequency, or two simulators on one port, and
        both came through here: the position on the map jumped from one
        aircraft to the other, and so did every number.

        A payload, a tracker or a companion computer has a number of its own
        as well, so what tells is an aircraft's heartbeat from ArduPilot. And
        an aircraft given a new number (SYSID_THISMAV) looks like another
        one, except that the old one is not heard again: nothing is shut out
        until ours has been heard well after it.
        """
        src = msg.get_srcSystem()
        if src == self.master.target_system:
            return False
        if mtype == "HEARTBEAT":
            if (msg.autopilot == mavutil.mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA
                    and msg.type not in (
                        mavutil.mavlink.MAV_TYPE_GCS,
                        mavutil.mavlink.MAV_TYPE_ANTENNA_TRACKER)):
                self._others.setdefault(src, time.time())
            return False                # where they are read, ours is asked for
        return self._others.get(src, 0) is None

    # The aircraft says something every second at the least.
    SILENT_AFTER_S = 5.0

    def _note_silence(self, now):
        """For how long the aircraft has said nothing, if it is too long.

        The meter said "loss 0.0%" over a dead radio: with nothing coming in
        there is no gap in the numbers to count. The radio itself may well
        go on talking, so this goes by the aircraft's own messages.
        """
        # The longer of the two: the PC's clock can be set back meanwhile.
        silent = max(now - self._heard_at, self.heard_ago() or 0.0)
        if not self._said_connected or silent < self.SILENT_AFTER_S:
            if self._silent_since is not None:
                if self._said_connected:
                    self.status_text_update.emit(
                        "Data from the aircraft is back after %.0f s"
                        % max(self._heard_at - self._silent_since[0],
                              self._heard_mono - self._silent_since[1]), 6)
                self._silent_since = None
            return 0.0
        if self._silent_since is None:
            self._silent_since = self._heard_at, self._heard_mono
            self.status_text_update.emit(
                "No data from the aircraft for %.0f s - what is shown is the "
                "last it sent" % silent, 4)
        return silent

    # What the window shows, a kind for each stream of the aircraft: any of
    # them can stop by itself, with the heartbeat going on.
    SHOWN_DATA = {"GLOBAL_POSITION_INT": "position and height",
                  "ATTITUDE": "attitude", "VFR_HUD": "speed",
                  "SYS_STATUS": "battery"}
    # Each comes once a second at the least, or every four while the
    # aircraft sends its parameters.
    OLD_AFTER_S = 10.0

    def _note_old_data(self, loss_pct):
        """For how long something that is shown has not come, though the
        aircraft is heard, if that is too long. Once a second.

        A heartbeat alone kept "loss 0.0%" and CONNECTED over numbers that
        stood still: another ground station had stopped the aircraft's data
        (2026-12-31).

        Only what came before can be missing. A second counts for as much as
        the radio lets through, but for a third at the least: half a minute
        is too long however poor it is. One in which nothing is heard does
        not count: a fade is for _note_silence to tell.
        """
        now = time.monotonic()
        last, self._old_looked = self._old_looked, now
        if last is None or not self._said_connected:
            return 0.0
        if (self.heard_ago() or 0.0) < 2.0:
            counts = (min(now - last, 2.0)
                      * max(1.0 - loss_pct / 100.0, 1.0 / 3.0))
            for kind in self._shown_missed:
                self._shown_missed[kind] += counts
        old = {kind for kind, missed in self._shown_missed.items()
               if missed >= self.OLD_AFTER_S}
        if old - self._shown_old:
            # Those that stopped together are said together.
            old |= {kind for kind, missed in self._shown_missed.items()
                    if missed >= self.OLD_AFTER_S - 3.0}
            what = ("" if len(old) == len(self._shown_missed) else " (%s)"
                    % ", ".join(name for kind, name in self.SHOWN_DATA.items()
                                if kind in old))
            self.status_text_update.emit(
                "The aircraft is heard, but its data%s has not come for %.0f s"
                " - what is shown is the last it sent"
                % (what, now - min(self._shown_at[kind] for kind in old)), 4)
        elif self._shown_old and not old:
            self.status_text_update.emit(
                "The aircraft's data is coming again", 6)
        self._shown_old = old
        return max((now - self._shown_at[kind] for kind in old), default=0.0)

    LATE_S = 2.0
    LATE_FOR_S = 5.0

    def _note_late(self):
        """How old the aircraft's data is because it comes late, if that is too
        much and lasts. Once a second.

        A radio that carries everything, but late, loses nothing and is never
        silent: "loss 0.0%" and CONNECTED stood over a place 160 m behind
        the aircraft (2026-12-31).

        Each attitude has the aircraft's clock in it, which says how much
        later it comes than the soonest one did - if that clock and the PC's
        run alike. They need not, and a simulator's can stand still. So it
        only makes suspicious: then the aircraft is asked (TIMESYNC, which
        draws an answer and changes nothing there), and one that comes within
        LATE_S proves that nothing is so late. See _note_time_answer.

        Late already on connecting, it cannot be seen.
        """
        now, silent = time.monotonic(), self.heard_ago() or 0.0
        came, self._offsets = self._offsets, []
        if came:
            soonest = min(came)
            if self._soonest is None or soonest < self._soonest:
                self._soonest = soonest
            self._behind = soonest - self._soonest
        elif not self._late:
            # Nothing new to judge by. A fade is for _note_silence to tell.
            if silent >= 2.0:
                self._late_since = None
            return 0.0
        if (not self._said_connected
                or self._behind < self.LATE_S / (2.0 if self._late else 1.0)):
            if self._late and self._said_connected:
                self.status_text_update.emit(
                    "The aircraft's data comes in time again", 6)
            self._late, self._late_since = False, None
            self._time_asks = []
            return 0.0
        if self._late_since is None:
            self._late_since = now
        elif not self._late and now - self._late_since >= self.LATE_FOR_S:
            self._late = True
            self.status_text_update.emit(
                "The aircraft's data comes %.0f s late - what is shown is how "
                "it was then" % self._behind, 4)
        if (not self._time_asks or now - self._time_asks[-1] / 1e9
                >= (5.0 if self._late else 0.9)):
            self._time_asks.append(time.monotonic_ns())
            try:
                with self._send_lock:
                    self.master.mav.timesync_send(0, self._time_asks[-1])
            except Exception:
                pass        # seen to: it is asked again
        return self._behind + silent if self._late else 0.0

    def _note_time_answer(self, msg):
        """The aircraft's answer to _note_late, with the question's own time
        in it. Both ways took it less than LATE_S: so does the data. Then it
        was the clocks, and they are compared anew."""
        if (msg.get_srcSystem() == self.master.target_system
                and msg.get_srcComponent() == self.master.target_component
                and msg.ts1 in self._time_asks
                and time.monotonic() - msg.ts1 / 1e9 < self.LATE_S):
            self._offsets, self._soonest, self._behind = [], None, 0.0

    DATA_AGAIN_TIMES = 5
    DATA_AGAIN_EVERY_S = 10.0
    DATA_FINE_S = 60.0
    DATA_ANSWER_S = 5.0

    def _drive_data_again(self):
        """Ask the aircraft for its data again when that has stopped.

        What Connect asks for, how often to send a message, and nothing
        else; and only for what came before and does not now. A few times at
        most, then it is said: another ground station may have stopped it,
        and that is not to be fought. They are given back once the data has
        come for a minute.

        Not into a radio that is silent, and not while a mode is on its way
        up. (The user's wish, 2026-12-31.)
        """
        now = time.monotonic()
        if self._shown_old:
            self._data_fine_at = now
            if (self._data_next is None
                    and self._data_asks < self.DATA_AGAIN_TIMES):
                self._data_next = now
        elif (self._data_next is None
                and now - self._data_fine_at >= self.DATA_FINE_S):
            self._data_asks = 0
        if (self._data_next is None or now < self._data_next
                or self.master is None or not self._said_connected
                or self._mode_wanted is not None
                or (self.heard_ago() or 0.0) >= 2.0):
            return
        # Those that stopped together are asked for together.
        gone = {kind: us for kind, us in self._wanted_intervals().items()
                if us >= 0 and (kind in self._shown_old
                                or now - self._kinds_at.get(kind, now)
                                >= self.OLD_AFTER_S - 3.0)}
        if not gone or self._data_asks >= self.DATA_AGAIN_TIMES:
            self._data_next = None
            if gone and self._shown_old:
                self.status_text_update.emit(
                    "The aircraft was asked %d times for its data and does "
                    "not send it" % self._data_asks, 4)
            return
        self._data_asks += 1
        if self._shown_old:
            self.status_text_update.emit(
                "Asking the aircraft for its data again (%d of %d)"
                % (self._data_asks, self.DATA_AGAIN_TIMES), 6)
        self._data_next = now + self.DATA_AGAIN_EVERY_S
        self._data_asked_at = now
        self._send_intervals(gone)

    def _answers_data_again(self, ack):
        """Is this only the aircraft's yes to _drive_data_again? It would
        stand in place of the answer to what the pilot pressed."""
        return (ack.command == mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL
                and ack.result == mavutil.mavlink.MAV_RESULT_ACCEPTED
                and time.monotonic() - self._data_asked_at
                < self.DATA_ANSWER_S)

    def _emit_link_stats(self, now):
        """What the radio is actually carrying, once a second.

        pymavlink counts all of this already - bytes and packets both
        ways, frames that failed their checksum, and frames missing from
        the sequence. Taking the difference since last time turns those
        totals into the rates a pilot can act on: a link near its ceiling
        looks completely different from one that is simply quiet, and
        without this the app says only CONNECTED for both.

        Loss is measured over the last interval rather than since the
        connection opened. A cumulative figure barely moves once a flight
        has been going a while, which is exactly when it would matter.
        """
        if self._multi:
            self._emit_links_stats(now)
            return
        if self.master is None:
            return
        try:
            mav = self.master.mav
            totals = (int(mav.total_bytes_received), int(mav.total_bytes_sent),
                      int(mav.total_packets_received), int(mav.total_packets_sent),
                      int(self._seq.lost),
                      int(mav.total_receive_errors))
        except Exception:
            return

        last, then = self._stats_last, self._stats_at
        self._stats_last, self._stats_at = totals, now
        if last is None or then is None:
            return                      # first reading is only a baseline
        span = now - then
        if span <= 0:
            return

        # Counters only ever climb; a negative step means the link was
        # replaced underneath us, so start again rather than report nonsense.
        deltas = [a - b for a, b in zip(totals, last)]
        if any(d < 0 for d in deltas):
            return
        rx_b, tx_b, rx_p, tx_p, lost, errors = deltas

        arrived = rx_p + lost
        loss = (100.0 * lost / arrived) if arrived else 0.0
        self.link_stats_update.emit({
            "rx_bps": rx_b / span,
            "tx_bps": tx_b / span,
            "rx_mps": rx_p / span,
            "tx_mps": tx_p / span,
            "loss_pct": loss,
            "errors": errors,
            "silent_s": self._note_silence(now),
            "old_s": max(self._note_old_data(loss), self._note_late()),
            "heard_ago": self.heard_ago(),
        })

    def param_read_blocked(self):
        """Why a parameter read cannot start right now, or None if it can.

        Separate from request_parameters so a caller can ask BEFORE it
        commits to anything. Each of these refuses without ever emitting
        params_ready, so a progress window opened first would sit there
        with nothing coming to take it down, and would cover the very
        message explaining why - which is exactly what it used to do.
        """
        if self.master is None:
            return "Not connected - can't read parameters"
        if self._was_armed:
            # Four full passes of a 1300-parameter list is the better part
            # of two minutes with the downlink almost entirely full, and
            # the telemetry it crowds out is the telemetry being flown on.
            # There is nothing in the list worth that during a flight.
            return ("Parameters are not read while armed - it would crowd "
                    "out the telemetry. Land first.")
        if self._param_writes:
            # Same collision from the other side.
            return ("Still writing parameters - wait for that to finish, "
                    "then read")
        return None

    def request_parameters(self):
        """Ask the vehicle for its whole parameter list.

        PARAM_REQUEST_LIST makes the vehicle stream every parameter it
        has - around 1300 on an ArduPlane, some 47 kB on the wire. That
        is nothing over USB or UDP and the better part of a minute over a
        radio that is also carrying telemetry, so the caller is given
        progress rather than a wait.
        """
        blocked = self.param_read_blocked()
        if blocked:
            self.command_feedback.emit(blocked)
            return
        self._params = {}
        self._param_index = {}
        self._param_total = None
        self._param_rounds = 0
        self._param_seen = 0
        self._param_chasing = False
        self._param_list_requests = 1       # the one about to be sent
        self._param_active = True

        # Try the file transfer first. It falls back to the streaming
        # request on anything older or anything that says no, so a
        # vehicle without FTP behaves exactly as it did before.
        if self._start_param_ftp():
            return
        self._param_quiet_at = time.time() + self.PARAM_FIRST_WAIT_S
        try:
            with self._send_lock:
                self.master.mav.param_request_list_send(
                    self.master.target_system, self.master.target_component)
            self.command_feedback.emit("Reading parameters from the vehicle...")
        except Exception as e:
            self._param_active = False
            self._param_quiet_at = None
            self.command_feedback.emit(f"Failed to ask for parameters: {e}")

    def _start_param_ftp(self):
        """Begin the packed-file read. False if it cannot even be tried.

        Started rather than waited on: cmd_get sends the open and returns,
        and the transfer is then driven from the receive loop like
        everything else. pymavlink's own pump calls recv_match itself,
        which would take messages out of that loop and stop telemetry for
        the several minutes a slow transfer lasts.
        """
        try:
            from pymavlink.mavftp import MAVFTP
        except Exception:
            return False                # no FTP support in this pymavlink

        class _QuietMAVFTP(MAVFTP):
            """MAVFTP that never reads the link itself.

            The note above was right about the transfer and missed two
            places: the constructor resets the aircraft's FTP sessions
            and then waits for the answer, and every finished transfer
            ends its session the same way - each through
            process_ftp_reply, which loops on recv_match(type=FTP) for up
            to five seconds. recv_match with a type takes frames off the
            link and throws away every one that is not FTP: attitude,
            position, heartbeats. And the constructor runs on the GUI
            thread, so pressing PARAMS also froze the window while it
            read a link the receive thread was reading too. With several
            links it made a healthy link look dead - its frames were
            being eaten - and the ground station moved off it.

            Nothing is lost by not waiting: those two answers matter to
            nobody, the aircraft acts on the requests in the order they
            arrive, and every FTP frame still reaches the transfer
            through _feed_param_ftp.
            """

            def process_ftp_reply(self, operation_name, timeout=5):
                from pymavlink.mavftp import FtpError, MAVFTPReturn
                return MAVFTPReturn(operation_name, FtpError.Success)

        try:
            ftp = _QuietMAVFTP(self.master, self.master.target_system,
                               self.master.target_component)
            # The incremental entry points are private to the class. They
            # are what MAVProxy drives it by, and the alternative is
            # letting it own the link.
            if not (hasattr(ftp, "_MAVFTP__mavlink_packet")
                    and hasattr(ftp, "_MAVFTP__idle_task")):
                return False
        except Exception:
            return False

        # Adopted BEFORE the open goes out, because the reply is handled
        # on the receive thread while this runs on the caller's. Over a
        # radio the round trip hides the gap; over TCP to a simulator on
        # the same machine the answer can arrive first, find nowhere to
        # go, and be dropped - after which the transfer never starts.
        self._ftp = ftp
        self._ftp_progress_at = time.time()
        # The streaming chase must not run alongside a transfer: it would
        # ask the vehicle to restart the very list this is fetching.
        self._param_quiet_at = None
        try:
            ftp.cmd_get([self.PARAM_FTP_FILE],
                        callback=self._on_param_ftp_done,
                        progress_callback=self._on_param_ftp_progress)
        except Exception:
            self._ftp = None
            return False
        self.command_feedback.emit("Reading parameters from the vehicle...")
        return True

    def _feed_param_ftp(self, msg):
        """Hand one FILE_TRANSFER_PROTOCOL frame to the transfer."""
        ftp = self._ftp
        if ftp is None:
            return
        try:
            ftp._MAVFTP__mavlink_packet(msg)
        except Exception:
            self._param_ftp_failed("the transfer could not be read")

    def _drive_param_ftp(self, now):
        """Tick the transfer's own retries, and give up if it dies."""
        ftp = self._ftp
        if ftp is None:
            return
        try:
            ftp._MAVFTP__idle_task()
        except Exception:
            self._param_ftp_failed("the transfer stopped")
            return
        if now - self._ftp_progress_at > self.PARAM_FTP_STALL_S:
            # Measured from the last sign of life, so a transfer that is
            # merely slow is never cut off - only one that has died.
            self._param_ftp_failed("no answer to the file transfer")

    def _on_param_ftp_progress(self, fraction):
        if fraction is None:
            return
        self._ftp_progress_at = time.time()
        self.param_progress.emit(
            int(max(0.0, min(1.0, fraction)) * 100), 100, True)

    def _on_param_ftp_done(self, fh):
        """The file arrived, or the vehicle refused it."""
        self._ftp = None
        if fh is None:
            self._param_ftp_failed("the vehicle would not send the file")
            return
        try:
            from pymavlink.mavftp import MAVFTP
            fh.seek(0)
            pdata = MAVFTP.ftp_param_decode(fh.read())
            if pdata is None:
                raise ValueError("the parameter file did not decode")
            values = MAVFTP.extract_params(pdata.params, "none")
        except Exception:
            self._param_ftp_failed("the parameter file did not decode")
            return
        # Back into the same shape the streaming path produces, with the
        # pack's own type codes translated to MAVLink's.
        self._params = {
            name: (float(value),
                   int(self.PARAM_FTP_TYPES.get(
                       int(ptype), mavutil.mavlink.MAV_PARAM_TYPE_REAL32)))
            for name, (value, ptype) in values.items()}
        self._param_active = False
        self._param_quiet_at = None
        self.param_progress.emit(len(self._params), len(self._params),
                                 False)
        self.command_feedback.emit("Read %d parameters" % len(self._params))
        self.params_ready.emit(dict(self._params))

    def _param_ftp_failed(self, why):
        """Fall back to asking the vehicle to stream them instead."""
        self._stop_param_ftp()
        if not self._param_active:
            return                      # cancelled, or already finished
        self.command_feedback.emit(
            "%s - asking for the parameters the older way" % why.capitalize())
        self._param_quiet_at = time.time() + self.PARAM_FIRST_WAIT_S
        try:
            with self._send_lock:
                self.master.mav.param_request_list_send(
                    self.master.target_system, self.master.target_component)
        except Exception:
            self._param_active = False
            self.command_feedback.emit("Could not ask for parameters")
            self.params_ready.emit(dict(self._params))

    def _stop_param_ftp(self):
        ftp, self._ftp = self._ftp, None
        if ftp is not None:
            try:
                ftp.cmd_cancel()
            except Exception:
                pass

    def cancel_parameters(self):
        """Stop waiting for the rest of the list.

        The vehicle keeps sending whatever is already in flight - there is
        no way to tell it to stop - so this only stops us waiting on it.
        Whatever arrived is kept.
        """
        if not self._param_active:
            return
        # Before the transfer is stopped, not after: ending it calls back
        # as if the aircraft had refused the file, and while this still
        # said a read was running that asked for the whole list instead -
        # over a thousand messages, on Cancel or at take-off.
        self._param_active = False
        self._stop_param_ftp()
        self._param_quiet_at = None
        self.command_feedback.emit(
            "Stopped reading parameters at %d" % len(self._params))
        self.params_ready.emit(dict(self._params))

    def write_parameters(self, changes):
        """Write parameters, and confirm each one landed.

        `changes` is {name: (value, mavlink type)}.

        A PARAM_SET is answered only by the aircraft echoing the parameter
        back, so that echo is what counts as success - and the value in it
        is the value the aircraft actually took, which is not always the
        one asked for. It clamps anything outside a parameter's range, and
        a pilot who is not told that would believe a setting they do not
        have.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't write parameters")
            return
        if not changes:
            return
        if self._param_active:
            # A read streams every parameter past, old values and all, and
            # a write is confirmed by nothing more than the aircraft
            # echoing the name back. Let the two overlap and the stream
            # answers the write with the value it is replacing - the write
            # would be reported as landed, or as clamped back to what it
            # already was, without a single one of them having been sent.
            self.command_feedback.emit(
                "Still reading parameters - wait for that to finish, "
                "then write")
            return
        now = time.time()
        self._param_writes = {}
        self._param_write_results = {}
        for name, (value, ptype) in changes.items():
            self._param_writes[name] = [float(value), int(ptype), 0, now]
        self._param_write_total = len(self._param_writes)
        self.command_feedback.emit(
            "Writing %d parameter%s..."
            % (self._param_write_total,
               "" if self._param_write_total == 1 else "s"))
        self.param_write_progress.emit(0, self._param_write_total)
        self._send_pending_writes(now)

    def _send_pending_writes(self, now):
        """Send every write that is due, and count the attempt."""
        if self.master is None:
            return
        try:
            with self._send_lock:
                for name, entry in self._param_writes.items():
                    value, ptype, tries, due = entry
                    if now < due:
                        continue
                    self.master.mav.param_set_send(
                        self.master.target_system,
                        self.master.target_component,
                        name.encode(), float(value), int(ptype))
                    entry[2] = tries + 1
                    entry[3] = now + self.PARAM_WRITE_ACK_S
        except Exception as e:
            self.command_feedback.emit(f"Failed to write parameters: {e}")
            self._finish_writes()

    def _note_param_change(self, name, value):
        """One of the parameters already read, heard again on its own.

        Another value than the one held is the aircraft's now, whoever set
        it: the parameter window went on showing the old one.
        """
        held = self._params.get(name)
        if held is None or same_param_value(held[0], value):
            return
        self._params[name] = (value, held[1])
        if name not in self._param_writes:      # its own writes it knows of
            self.param_changed.emit(name, value)

    def _on_param_write_echo(self, name, value):
        """The aircraft echoed a parameter we were writing."""
        entry = self._param_writes.pop(name, None)
        if entry is None:
            return
        wanted = entry[0]
        self._param_write_results[name] = (wanted, float(value))
        self.param_write_progress.emit(
            len(self._param_write_results), self._param_write_total)
        if not self._param_writes:
            self._finish_writes()

    def _check_param_writes(self, now):
        """Retry the ones that have gone unanswered, or give up on them."""
        if not self._param_writes:
            return
        overdue = [n for n, e in self._param_writes.items()
                   if now >= e[3]]
        if not overdue:
            return
        for name in overdue:
            if self._param_writes[name][2] >= self.PARAM_WRITE_TRIES:
                # Nothing came back after every attempt: the aircraft may
                # have this value or not, and the pilot has to be told which.
                self._param_write_results[name] = (
                    self._param_writes.pop(name)[0], None)
        self.param_write_progress.emit(
            len(self._param_write_results), self._param_write_total)
        if self._param_writes:
            self._send_pending_writes(now)
        else:
            self._finish_writes()

    def _finish_writes(self):
        results = dict(self._param_write_results)
        self._param_writes = {}
        self._param_write_results = {}
        self._param_write_total = 0
        if not results:
            return
        took = sum(1 for w, g in results.values() if g is not None)
        lost = len(results) - took
        clamped = sum(1 for w, g in results.values()
                      if g is not None and abs(g - w) > 1e-6
                      and not same_param_value(g, w))
        parts = ["%d written" % took]
        if clamped:
            parts.append("%d changed by the aircraft" % clamped)
        if lost:
            parts.append("%d not confirmed - the aircraft may have %s"
                         % (lost, "it" if lost == 1 else "them"))
        self.command_feedback.emit("Parameters: " + ", ".join(parts))
        self.param_write_done.emit(results)

    def _collect_param(self, name, msg):
        """One parameter off the stream."""
        self._params[name] = (float(msg.param_value), int(msg.param_type))
        idx = int(getattr(msg, "param_index", 65535))
        # 65535 means "not part of a list" - an echo from a set, say.
        if idx != 65535:
            self._param_index[idx] = name
        total = int(getattr(msg, "param_count", 0))
        if total > 0:
            self._param_total = total
        # Still arriving, so push the quiet deadline out again. Not for one of
        # the aircraft's own: on the ground it sends its air pressure every
        # 12 s by itself, and the gaps were never asked for. And while they
        # are, on the short cycle, as _param_stream_quiet has it.
        if idx != 65535:
            self._param_quiet_at = time.time() + (
                self.PARAM_CHASE_QUIET_S if self._param_chasing
                else self.PARAM_QUIET_S)
        self.param_progress.emit(len(self._params),
                                 self._param_total or 0, False)
        # A complete list is complete now, not twelve seconds from now.
        # Finishing here is what lets the stall window be generous.
        if (self._param_total
                and len(self._param_index) >= self._param_total):
            self._param_active = False
            self._param_quiet_at = None
            self.command_feedback.emit(
                "Read %d parameters" % len(self._params))
            self.params_ready.emit(dict(self._params))

    def _param_stream_quiet(self):
        """Nothing has arrived for a while. Chase the gaps or stop."""
        self._param_quiet_at = None
        if not self._param_active:
            return
        if self._was_armed:
            # Belt and braces: the arm transition already stops this, but
            # a chase round is the heaviest thing this program can put on
            # a link and it should not depend on one code path to prevent.
            self.cancel_parameters()
            return
        total = self._param_total or 0
        # Nothing at all has arrived - not even how many there are. An
        # empty list of gaps here means no information, NOT nothing
        # missing, and the two were treated the same: a link slow enough
        # to miss the first window reported "Read 0 parameters" and shut
        # the window, which is what an LTE modem produced.
        heard_nothing = total == 0
        missing = [i for i in range(total) if i not in self._param_index]

        # Any new parameter since the last check is progress, and a link
        # still delivering deserves to keep being asked. Only rounds that
        # bring nothing count against the budget.
        progressed = len(self._params) > self._param_seen
        if progressed:
            self._param_seen = len(self._params)
            self._param_rounds = 0

        finished = not heard_nothing and not missing
        if finished or self._param_rounds >= self.PARAM_MAX_ROUNDS:
            self._param_active = False
            if heard_nothing:
                self.command_feedback.emit(
                    "The vehicle did not answer - no parameters were read")
            elif missing:
                self.command_feedback.emit(
                    "Read %d of %d parameters - %d never arrived"
                    % (len(self._params), total, len(missing)))
            else:
                self.command_feedback.emit(
                    "Read %d parameters" % len(self._params))
            self.params_ready.emit(dict(self._params))
            return

        if not progressed:
            self._param_rounds += 1
        chasing = False
        try:
            if heard_nothing:
                # Not a word yet, so there are no gaps to ask for by
                # index - the only thing to do is ask for the list again
                # and give it the long window, as at the start.
                self.command_feedback.emit(
                    "No answer yet - asking for the parameters again")
                with self._send_lock:
                    self.master.mav.param_request_list_send(
                        self.master.target_system,
                        self.master.target_component)
                self._param_quiet_at = time.time() + self.PARAM_FIRST_WAIT_S
                return
            hardly_any = len(self._param_index) * 10 < total
            if (hardly_any
                    and self._param_list_requests < self.PARAM_MAX_LIST_REQUESTS):
                # Barely anything came, so the stream itself did not take.
                # Worth one more from the top - but only a couple of
                # times ever, because each one restarts the vehicle at
                # parameter zero and throws away wherever it had got to.
                self._param_list_requests += 1
                self.command_feedback.emit(
                    "%d of %d parameters - asking for the list again"
                    % (len(self._params), total))
                with self._send_lock:
                    self.master.mav.param_request_list_send(
                        self.master.target_system,
                        self.master.target_component)
            else:
                chasing = True
                batch = missing[:self.PARAM_CHASE_BATCH]
                self.command_feedback.emit(
                    "Asking again for %d of %d missing parameter%s..."
                    % (len(batch), len(missing),
                       "" if len(missing) == 1 else "s"))
                with self._send_lock:
                    for idx in batch:
                        self.master.mav.param_request_read_send(
                            self.master.target_system,
                            self.master.target_component, b"", idx)
        except Exception:
            pass
        # Chasing runs on a short cycle; waiting on the vehicle's own
        # streaming runs on the long one.
        self._param_chasing = chasing
        self._param_quiet_at = time.time() + (
            self.PARAM_CHASE_QUIET_S if chasing else self.PARAM_QUIET_S)

    def _request_home(self):
        """Ask the vehicle to send HOME_POSITION now."""
        if self.master is None:
            return
        try:
            with self._send_lock:
                self.master.mav.command_long_send(
                    self.master.target_system,
                    self.master.target_component,
                    mavutil.mavlink.MAV_CMD_GET_HOME_POSITION,
                    0, 0, 0, 0, 0, 0, 0, 0,
                )
        except Exception:
            # Best effort: the marker simply waits for the next arm.
            pass

    HOME_EVERY_S = 1.5
    HOME_FOR_S = 10.0
    HOME_ASK_EVERY_S = 3.0

    def home_unanswered(self):
        """No answer to a home change. _drive_home sees to it."""
        self._home_unheard = True

    def _doubt_home(self, ask_at):
        """It may be the old one or the new: neither is shown as home, and
        the aircraft is asked until it says. Asked only - to move home is
        not sent again."""
        self._home_open = True
        self._home_ask_next = ask_at
        self.home_in_doubt.emit()

    def _drive_home(self, now):
        """Ask again where a home just changed is, until the aircraft says.

        Its word on that can be lost like any other. The old home then stayed
        on the map, and the distance and the way home were counted to it.

        And where it is at all, until that is known: asked for twice on
        connecting in the air, and with both lost never again.
        """
        if self._home_unheard:
            self._home_unheard = False
            self._doubt_home(now)
        if (self._home_ask_next is not None and now >= self._home_ask_next
                and self.master is not None):
            self._home_ask_next = now + self.HOME_ASK_EVERY_S
            self._request_home()
        if self._home_until is None or self.master is None:
            return
        if now >= self._home_until:
            self._home_until = None
            self._doubt_home(now + self.HOME_ASK_EVERY_S)
            self.command_feedback.emit(
                "The aircraft took the new home but has not said where it is "
                "- the home on the map may be the old one")
        elif now >= self._home_next:
            self._home_next = now + self.HOME_EVERY_S
            self._request_home()

    # Force-arm/disarm magic value per MAV_CMD_COMPONENT_ARM_DISARM's spec:
    # bypasses ArduPilot's pre-arm safety checks.
    MAV_ARM_DISARM_FORCE_MAGIC = 21196

    def send_arm(self, arm: bool, force: bool = False):
        """
        Arm or disarm via MAV_CMD_COMPONENT_ARM_DISARM. With force=True,
        bypasses ArduPilot's pre-arm safety checks (e.g. arming without
        GPS lock, or disarming mid-flight) - use deliberately.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't arm/disarm")
            return
        try:
            with self._send_lock:
                self.master.mav.command_long_send(
                    self.master.target_system,
                    self.master.target_component,
                    mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
                    0,
                    1 if arm else 0,
                    self.MAV_ARM_DISARM_FORCE_MAGIC if force else 0,
                    0, 0, 0, 0, 0,
                )
            action = "ARM" if arm else "DISARM"
            if force:
                action += " (forced)"
            self.command_feedback.emit(f"Requested {action}")
        except Exception as e:
            self.command_feedback.emit(f"Failed to arm/disarm: {e}")

    def preflight_calibration(self):
        """
        Trigger ground pressure (baro) + airspeed calibration via
        MAV_CMD_PREFLIGHT_CALIBRATION - confirmed against a real vehicle's
        message log to match exactly what Mission Planner's "Preflight
        Calibration" Do Action sends (baro calibrates first, then
        airspeed - same order ArduPilot logs them in). An earlier version
        of this used gyro instead of airspeed, which was wrong - ArduPilot
        produced no calibration messages at all for that combination.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't run preflight calibration")
            return
        try:
            with self._send_lock:
                self.master.mav.command_long_send(
                    self.master.target_system,
                    self.master.target_component,
                    mavutil.mavlink.MAV_CMD_PREFLIGHT_CALIBRATION,
                    0,
                    0,  # param1: gyro - off
                    0,  # param2: magnetometer - off
                    1,  # param3: ground pressure (baro) calibration
                    0,  # param4: RC - off
                    0,  # param5: accelerometer - off
                    2,  # param6: airspeed calibration
                    0,  # param7: ESC - off
                )
            self.command_feedback.emit("Requested preflight calibration (baro + airspeed)")
        except Exception as e:
            self.command_feedback.emit(f"Failed to run preflight calibration: {e}")

    # What a waypoint's type means on the wire: an ordinary point to fly
    # through, one to land at, and one to circle at until told otherwise.
    # Anything not named here falls back to an ordinary waypoint rather
    # than being dropped, so an unknown type cannot silently shorten a
    # mission.
    #
    # LOITER_UNLIM ends a mission rather than continuing it - the
    # aircraft orbits that point and never reaches an item after it. It
    # is therefore only ever put on the last one.
    MISSION_COMMANDS = {
        "WAYPOINT": mavutil.mavlink.MAV_CMD_NAV_WAYPOINT,
        "LAND": mavutil.mavlink.MAV_CMD_NAV_LAND,
        "LOITER": mavutil.mavlink.MAV_CMD_NAV_LOITER_UNLIM,
    }

    # What a waypoint's altitude is measured from - the Frame column in
    # Mission Planner's plan tab, and the same three choices it offers:
    #
    #   Relative  above home, which is wherever the aircraft armed
    #   Absolute  above mean sea level
    #   Terrain   above the ground directly beneath the waypoint
    #
    # The _INT variants because these go out as MISSION_ITEM_INT, where
    # the coordinates are 1e7 integers; the non-INT frames mean the same
    # datum on a message that carries floats, and mixing them is how you
    # get a waypoint a thousand kilometres away.
    #
    # An unrecognised name falls back to Relative rather than being
    # dropped, for the same reason an unknown command falls back to
    # WAYPOINT: a frame nobody has heard of must not silently shorten a
    # mission.
    MISSION_FRAMES = {
        "RELATIVE": mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
        "ABSOLUTE": mavutil.mavlink.MAV_FRAME_GLOBAL_INT,
        "TERRAIN": mavutil.mavlink.MAV_FRAME_GLOBAL_TERRAIN_ALT_INT,
    }
    # Relative was the only frame this ever sent, so a mission planned
    # without touching the column goes out exactly as it did before.
    DEFAULT_MISSION_FRAME = "RELATIVE"

    def upload_and_start_mission(self, waypoints, alt_relative_m: float,
                                 restart: bool = True, moved=None):
        """
        Upload a sequence of (lat, lon) points as a real onboard AUTO
        mission, then switch to AUTO to fly it - if the aircraft is armed.
        Disarmed, it is given the mission and no mode: the user's wish
        (2026-12-28). Unlike fly_to(), this
        doesn't depend on the GCS staying connected once it's uploaded -
        ArduPilot owns the waypoint-to-waypoint progression itself, onboard,
        using its own WP_RADIUS "close enough" logic. This is the same
        underlying mechanism Mission Planner's flight-plan tab uses.

        This kicks off a small state machine (see the MISSION_ACK and
        MISSION_REQUEST_INT/MISSION_REQUEST handlers in run()) - clear any
        existing mission, upload the new one item-by-item as the vehicle
        requests each one, then start it.

        `moved`, for an update: {number: (lat, lon)}, where the aircraft has
        each waypoint that is now somewhere else.

        True if the upload was started, False if it was refused.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't upload mission")
            return False
        if not waypoints:
            self.command_feedback.emit("No waypoints to upload")
            return False
        if self._mission_state is not None or self._auto_due is not None:
            self.command_feedback.emit("A mission upload is already in progress")
            return False
        self._stop_plan_read()

        # ArduPilot convention (which Mission Planner also follows): mission
        # item 0 is treated as a home/reference placeholder, not the first
        # real waypoint - AUTO execution starts at item 1. Without this,
        # the vehicle silently starts at the SECOND clicked point instead
        # of the first, since it treats item 0 as home rather than flying
        # to it. Use the known home position if we have it; otherwise fall
        # back to duplicating the first real waypoint (still gives a valid
        # item 0, just without a truly meaningful "home" coordinate).
        if self._home_lat is not None and self._home_lon is not None:
            placeholder = (self._home_lat, self._home_lon, 0.0)
        else:
            placeholder = (waypoints[0][0], waypoints[0][1], 0.0)

        # Each point may carry its own altitude; those that don't take the
        # mission default. Each may also say what kind of item it is -
        # an ordinary waypoint or a landing - and what its altitude is
        # measured from. Written as (lat, lon), (lat, lon, alt),
        # (lat, lon, alt, command) or (lat, lon, alt, command, frame). One
        # that was read from the aircraft may bring itself along as a sixth,
        # (command, frame, params, x, y, z), and goes as that.
        resolved = []
        for wp in waypoints:
            cmd = wp[3] if len(wp) >= 4 and wp[3] else "WAYPOINT"
            frame = wp[4] if len(wp) >= 5 and wp[4] else self.DEFAULT_MISSION_FRAME
            if len(wp) >= 3 and wp[2] is not None:
                alt = float(wp[2])
            elif str(cmd).upper() == "LAND":
                # A landing's altitude is where it touches down. Falling
                # back to the mission's cruise height here would upload a
                # landing thirty metres above the ground.
                alt = 0.0
            else:
                alt = float(alt_relative_m)
            resolved.append((wp[0], wp[1], alt, str(cmd).upper(),
                             str(frame).upper(),
                             wp[5] if len(wp) >= 6 else None))
        self._mission_all_sent = False
        self._mission_item_sent = False
        self._mission_last_sent = 0
        self._mission_was_sent = False
        self.mission_total = self._total_said = None    # of the one before
        self._upload_again = False
        self._upload_rounds = self.UPLOAD_ROUNDS
        self._alt_acks_due = 0
        self._late_items = None
        # Item 0 keeps the frame it has always had. It is a placeholder the
        # vehicle reads as home and never flies to, and the one thing that
        # must not become interesting.
        self._mission_pending = [
            placeholder + ("WAYPOINT", self.DEFAULT_MISSION_FRAME)] + resolved
        # An update to a mission already flying must not send the aircraft
        # back to waypoint 1 - it carries on from wherever it is and picks
        # up the new altitudes on the legs it hasn't flown yet.
        #
        # In AUTO the aircraft refuses the clear and keeps its place. In
        # any other mode it obeys, and forgets which waypoint it had
        # reached: updated from LOITER, AUTO then flew back to waypoint 1,
        # under a line saying "continuing on the current leg". So there the
        # clear is left out - the new count replaces the list by itself.
        # Flying only: on the ground there is no leg to go on with, and the
        # clear is what makes the next flight begin at waypoint 1. And only
        # the mission it accepted during this flight or before it: a Start
        # that was refused or never got there leaves the place it remembers
        # in the mission before, and a landing leaves it in the last flight.
        # The same waypoints, that is, and not home before them: the aircraft
        # sets home again as it arms, a hand's breadth beside where it was
        # when the mission went up on the ground, and keeps its own whatever
        # is sent as item 0. Compared with it, the place was lost after all.
        #
        # One that was moved is compared by where it was: it is the same
        # waypoint, and without that the place was lost with the first drag.
        self._mission_moved = dict(moved or {})
        self._clear_answer_by = None    # an answer from here on is this one's
        self._alt_order = None
        with self._send_lock:
            act, self._wp_wanted = self._wp_wanted, None
            self._wp_late = None
        if act is not None:
            # Of the mission before this one: sent again, it took the
            # aircraft to the waypoint of that number in this one.
            self.command_feedback.emit(
                f"A mission is being sent - not repeating waypoint {act}")
        if restart:
            # In AUTO the clear that goes first is refused. If nothing more
            # than that is ever sent, the mission being flown is still
            # there - so long as it was in AUTO when that arrived.
            self.old_mission_kept = False
            self._start_keeps = (
                (time.time(), self._mission_aboard, self._mission_items)
                if self._was_armed and self._vehicle_mode == "AUTO"
                else None)
            self._drop_orders()
            self._begin_from = None
            self._turn = self._leg_alt = None
            self._mission_aboard = None
            self._mission_items = None
        keep_place = (not restart and self._was_armed
                      and self._vehicle_mode not in (None, "AUTO")
                      and self._mission_aboard is not None
                      and self._mission_aboard[1:]
                      == [self._mission_moved.get(number, (p[0], p[1]))
                          for number, p in enumerate(self._mission_pending)
                          if number])
        # Disarmed in AUTO it obeys the clear, and without a mission it goes
        # to RTL by itself: so there the clear is left out as well.
        self._auto_on_ground = (not self._was_armed
                                and self._vehicle_mode == "AUTO")
        no_clear = keep_place or self._auto_on_ground
        self._clear_is_refused = (self._was_armed
                                  and self._vehicle_mode == "AUTO")
        self._place_lost = False
        self._mission_restart = restart
        self._start_armed = self._known_armed()
        self._rtl_over_start = False
        self._start_modes = (self._vehicle_mode, self._mode_wanted, "AUTO",
                             None)
        self._upload_next = time.time() + self.UPLOAD_EVERY_S
        self._mission_state = "uploading" if no_clear else "awaiting_clear_ack"
        self._mission_deadline = time.time() + MISSION_STEP_TIMEOUT_S
        self.command_feedback.emit(
            f"{'Uploading' if restart else 'Updating'} "
            f"{self._places_in(self._mission_pending)}-waypoint mission..."
        )
        try:
            with self._send_lock:
                if no_clear:
                    self.master.mav.mission_count_send(
                        self.master.target_system,
                        self.master.target_component,
                        len(self._mission_pending),
                        **self._mission_type_kwargs(),
                    )
                else:
                    self.master.mav.mission_clear_all_send(
                        self.master.target_system,
                        self.master.target_component,
                        **self._mission_type_kwargs(),
                    )
        except Exception as e:
            self._mission_state = None
            self._mission_pending = None
            self._mission_deadline = None
            self.command_feedback.emit(f"Failed to start mission upload: {e}")
            return False
        return True

    # How long the clear or the count of a mission upload may go unanswered;
    # how long its last item may, the aircraft asking for that again after a
    # second, or three on a slow link; and how often it is all sent again.
    UPLOAD_EVERY_S = 1.5
    UPLOAD_END_S = 4.0
    UPLOAD_ROUNDS = 3

    def _drive_upload(self, now):
        """Send again what a mission upload may be waiting for.

        An item that was lost the aircraft asks for again by itself. The
        clear, the count and its own last word it cannot: one of those lost
        ended the upload, and with a tenth of the messages missing that was 3
        of 14 (simulator, 2026-12-29).

        Each may arrive twice. A clear is of a mission that is to go anyway,
        and in AUTO it is refused as before. A count makes the aircraft ask
        from the first item again, and leaves it its place. The last word is
        got by sending it all once more, the same items over the same: what
        the pilot was told to press for. Until then nobody knows whether the
        aircraft has the mission, and it is not said to.
        """
        if self._auto_due is not None and now >= self._auto_due:
            self._start_after_word()
        if self._mission_state is None or now < self._upload_next:
            return
        said = None
        try:
            # In one with the look: Clear takes the upload away.
            with self._send_lock:
                pending = self._mission_pending
                if (self._mission_state is None or pending is None
                        or self._mission_kind != "mission"):
                    return
                self._upload_next = now + self.UPLOAD_EVERY_S
                if (self._mission_state == "awaiting_clear_ack"
                        and (self._mission_restart
                             or not self._clear_is_refused)):
                    if (now > self._mission_deadline - self.CLEARED_BY_S
                            - self.UPLOAD_EVERY_S):
                        return      # see _old_mission_is_aboard
                    if self._start_keeps is not None:
                        self._start_keeps = (now,) + self._start_keeps[1:]
                    self._upload_again = True
                    self.master.mav.mission_clear_all_send(
                        self.master.target_system,
                        self.master.target_component,
                        **self._mission_type_kwargs(),
                    )
                    return
                if self._mission_all_sent:
                    if not self._upload_rounds:
                        return
                    self._upload_rounds -= 1
                    self._mission_all_sent = False
                    self._mission_item_sent = False
                    self._mission_last_sent = 0
                    said = ("No final answer from the aircraft - sending the "
                            "mission again")
                # An update in AUTO: that clear does nothing there but be
                # refused, and is not waited for.
                self._mission_state = "uploading"
                self._upload_again = True
                self.master.mav.mission_count_send(
                    self.master.target_system,
                    self.master.target_component,
                    len(pending),
                    **self._mission_type_kwargs(),
                )
        except Exception:
            pass                    # the deadline ends it
        if said:
            self.command_feedback.emit(said)

    def _order_auto(self):
        """AUTO, for a Start Mission. Under the lock."""
        self._modes_asked["AUTO"] = time.time()
        self._mode_sends += (("AUTO", time.time()),)
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_DO_SET_MODE,
            0,
            mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
            PLANE_MODES["AUTO"],
            0, 0, 0, 0, 0,
        )
        # Once: asked for again it could undo a failsafe not heard of yet.
        if self._vehicle_mode not in (None, "AUTO"):
            self._auto_order = _Order("AUTO", None, self._vehicle_mode)

    # How long to wait for that heartbeat.
    START_WORD_S = 5.0

    def _start_after_word(self, mode=None, armed=False):
        """AUTO for a mission that had to be sent again, or not.

        Messages were lost, so some seconds have gone by since Start Mission
        was pressed, and what the aircraft did meanwhile may not have been
        heard: RTL on the transmitter, or a failsafe because of that very
        link. Before there were repeats such an upload failed, and AUTO was
        not ordered at all. So its next word is waited for - a heartbeat, a
        second at the most - and in any other mode than the one Start was
        pressed in, it is left there and the pilot is told.
        """
        with self._send_lock:
            if self._auto_due is None:
                return
            self._auto_due = None
            why = ("no word from the aircraft" if mode is None else
                   "disarmed" if not armed else
                   self._mode_wanted
                   if self._mode_wanted not in self._start_modes else
                   mode if mode not in self._start_modes else None)
            if why is None:
                self._order_auto()
        self.command_feedback.emit(
            "Starting AUTO" if why is None else
            f"AUTO not started ({why}) - press AUTO to fly the mission")

    # How long after the clear a waypoint number is certainly not from before.
    CLEARED_BY_S = 3.0

    def _old_mission_is_aboard(self):
        """Whether an unanswered Start Mission left the one before it alone.

        Only a clear was sent, and that is refused in AUTO. In any other mode
        it is obeyed, and with the mission goes the place in it: so an
        aircraft that says, well after the clear, that it is in AUTO and
        flying to a waypoint, has its mission. Not heard saying so, it is
        not claimed to.
        """
        return (self._start_keeps is not None and bool(self._mission_now)
                and self._vehicle_mode == "AUTO"
                and min(self._mission_heard_at, self._vehicle_hb_at)
                >= self._start_keeps[0] + self.CLEARED_BY_S)

    # How long the aircraft may still ask for an item of a mission taken to be
    # aboard. It asks again after a second, or three on a slow link, and gives
    # up by itself after eight.
    LATE_ITEMS_S = 10.0

    def _alt_ack_came(self):
        """Count one answer off those Change Altitude still has coming.

        False if it has none, and the answer is about something else.
        """
        with self._send_lock:
            if not self._alt_acks_due:
                return False
            self._alt_acks_due -= 1
            return True

    # How long the aircraft has to answer a clear before the pilot is told
    # that it did not, and how long after a refusal.
    CLEAR_ANSWER_S = 5.0
    CLEAR_REFUSED_S = 2.0
    CLEAR_COUNT_EVERY_S = 1.5
    # Whether Clear stopped an upload that may be owed its own answer, and
    # when to ask next how many waypoints are left.
    _clear_doubt = False
    _clear_count_next = None

    def _on_clear_answer(self, result):
        """An answer about the mission, with one to Clear expected."""
        if result == mavutil.mavlink.MAV_MISSION_INVALID_SEQUENCE:
            return              # a spare item of the upload Clear stopped
        if result != mavutil.mavlink.MAV_MISSION_ACCEPTED:
            # A refusal, or that spare item again, finding the upload over.
            # If the clear was obeyed, its own answer is close behind.
            if self._clear_answer_by is not None:
                self._clear_refused = True
                self._clear_answer_by = min(
                    self._clear_answer_by, time.time() + self.CLEAR_REFUSED_S)
            return
        if self._alt_ack_came():
            return              # Change Altitude's: it is the very same one
        if self._clear_answer_by is None:
            # The upload's own, and the clear has not even gone out.
            self._clear_doubt = False
            return
        if self._clear_doubt:
            # Or of the upload Clear stopped, and the clear itself lost: that
            # was "Cleared" with the whole new mission aboard. How many
            # waypoints it has now tells the one from the other.
            if self._clear_count_next is None:
                now = time.time()
                self._clear_count_next = now
                self._clear_answer_by = now + self.CLEAR_ANSWER_S
            return
        self._clear_answer_by = None
        self.command_feedback.emit("Cleared onboard mission")

    def _drive_clear_count(self, now):
        """Ask how many waypoints are left after a Clear, until told."""
        if self._clear_count_next is None or now < self._clear_count_next:
            return
        if self._clear_answer_by is None or self.master is None:
            self._clear_count_next = None
            return
        self._clear_count_next = now + self.CLEAR_COUNT_EVERY_S
        try:
            with self._send_lock:
                self.master.mav.mission_request_list_send(
                    self.master.target_system, self.master.target_component)
        except Exception:
            pass                        # the wait for the answer ends it

    def _on_clear_count(self, msg):
        if (self._clear_count_next is None or self._clear_answer_by is None
                or getattr(msg, "mission_type", 0) != 0):
            return
        if msg.count > 1:               # the first is home, and no waypoint
            # Asked once more before the pilot is told so.
            self._clear_refused = True
            self._clear_answer_by = min(
                self._clear_answer_by, time.time() + self.CLEAR_REFUSED_S)
            return
        self._clear_count_next = None
        self._clear_answer_by = None
        self.command_feedback.emit("Cleared onboard mission")

    def clear_mission(self):
        """
        Erase the vehicle's onboard mission via MISSION_CLEAR_ALL, standalone
        from upload_and_start_mission()'s own clear-then-upload state
        machine - used by the waypoint panel's Clear button, which should
        wipe the vehicle's mission even when there's nothing queued up to
        upload in its place. Also aborts any upload that happens to be
        mid-flight, since a stale MISSION_ACK arriving afterward would
        otherwise be misread as this clear's result.

        ArduPilot refuses to clear/modify a mission while it's
        actively flying it in AUTO (confirmed by testing: the identical
        clear works instantly in LOITER, but does nothing in AUTO) - so
        this forces LOITER first, then sends the actual clear ~0.5s later
        via the run() loop rather than blocking here with a sleep (this
        method is called directly from the GUI thread), giving the mode
        switch time to take effect onboard before the clear arrives.
        Whether it was cleared is the aircraft's to say: see MISSION_ACK.

        Disarmed, the mission is deleted and the mode is left alone, as
        Start Mission leaves it: the user's wish (2026-12-28), an aircraft
        on the ground having been put in LOITER by this. It obeys the clear
        in AUTO as well then - up to ArduPlane 4.4 it did not, and that is
        said - and goes to RTL by itself, with no mission left to be in.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't clear mission")
            return
        self._stop_plan_read()
        with self._send_lock:
            fence_stopped = (self._mission_state is not None
                             and self._mission_kind == "fence")
            self._clear_doubt = (self._mission_state == "uploading"
                                 and self._mission_kind == "mission")
            self._clear_count_next = None
            self._mission_state = None
            self._mission_pending = None
            self._mission_deadline = None
            # Back to missions, as everything else that ends an upload does.
            # Left at "fence", the next Start Mission was sent to the
            # aircraft as a geofence through its waypoints, and switched on.
            self._mission_kind = "mission"
            self._mission_aboard = None
            self._mission_items = None
            self._start_keeps = None
            self._begin_from = None
            if fence_stopped:
                self._fence_retry_left = 0
            armed = self._known_armed()
        if fence_stopped:
            self._fence_certainty()
            self.fence_failed.emit("stopped by Clear")
        if armed:
            self.set_mode("LOITER")
        elif self._mode_wanted == "AUTO":
            # Asked for and not there yet: not to be repeated to an aircraft
            # without a mission.
            self._clear_mode_request()
        self._clear_answer_by = None
        self._alt_acks_due = 0
        self._late_items = None
        self._clear_mission_deadline = time.time() + 0.5
        self.command_feedback.emit(
            "Switching to LOITER, then clearing mission..." if armed
            else "Clearing mission...")

    def fly_to(self, lat: float, lon: float, alt_relative_m: float):
        """
        Send the vehicle to (lat, lon, alt_relative_m) using
        MAV_CMD_DO_REPOSITION - the standard MAVLink "guided goto" command
        (see mavlink.io common.xml). It's sent via COMMAND_INT so we can
        specify the altitude frame explicitly, and with the
        MAV_DO_REPOSITION_FLAGS_CHANGE_MODE bit set in param2 so the
        vehicle switches into GUIDED mode as part of this same command -
        no separate DO_SET_MODE call needed.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't send fly-to command")
            return

        try:
            with self._send_lock:
                # Sent once, any answer will do. Sent again, the answer to
                # the press before it is not to end that.
                again = self._vehicle_mode == "GUIDED"
                owed = 1 if again and self._goto is not None else 0
                self._drop_orders()
                self._goto = _Order(
                    "fly-to", (lat, lon, alt_relative_m), self._vehicle_mode,
                    owed, again)
                # Not from the order: the link's thread can have dropped it.
                self._put_goto(lat, lon, alt_relative_m)
            self.command_feedback.emit(
                f"Sent fly-to: {lat:.6f}, {lon:.6f} @ {alt_relative_m:.0f} m (relative)"
            )
        except Exception as e:
            self._goto = None
            self.command_feedback.emit(f"Failed to send fly-to command: {e}")

    def _put_goto(self, lat, lon, alt_relative_m, change_mode=1):
        """Put one fly-to on the wire. Without change_mode the aircraft takes
        it in GUIDED only, and refuses it in any other mode."""
        if change_mode:
            self._modes_asked["GUIDED"] = time.time()
        self.master.mav.command_int_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
            mavutil.mavlink.MAV_CMD_DO_REPOSITION,
            0,  # current
            0,  # autocontinue
            -1,  # param1: ground speed, -1 = leave unchanged
            change_mode,  # param2: MAV_DO_REPOSITION_FLAGS_CHANGE_MODE
            0,  # param3: loiter radius (planes only)
            float("nan"),  # param4: yaw, NaN = autopilot default
            int(lat * 1e7),
            int(lon * 1e7),
            float(alt_relative_m),
        )

    # ---- what got no answer ----

    # A radio that is slow and an aircraft that is busy have answered by now.
    NO_ANSWER_S = 5.0
    JUST_HEARD_S = 0.3
    HEARD_AGAIN_S = 1.0

    def _alt_is_alone(self):
        """Nothing else under way that draws the answer Change Altitude does."""
        return (self._mission_state is None
                and self._clear_answer_by is None
                and self._clear_mission_deadline is None)

    def _drop_orders(self):
        """Something else is wanted now. Under the lock, or on the link's
        thread."""
        self._goto = self._alt_order = self._auto_order = None
        self._auto_due = self._turn = self._wp_late = None

    def _drop_order(self, order):
        if order is self._goto:
            self._goto = None
        elif order is self._alt_order:
            self._alt_order = None
        elif order is self._auto_order:
            self._auto_order = None
        elif order is self._speed_order:
            self._speed_order = None
        elif order is self._radius_order:
            self._radius_order = None

    def _order_answered(self, order):
        """The aircraft has answered, unless it was the press before this."""
        if order.owed:
            order.owed -= 1
        else:
            self._drop_order(order)

    def _drive_orders(self, now):
        """See to what the aircraft has not answered.

        A Fly to Here, a Change Altitude and the AUTO after an upload are
        sent once. On a link dropping packets the aircraft went on to its old
        target, stayed at its old height or stayed in LOITER, and nothing
        said so. Now it is said.

        They are not sent again. Whatever was last heard of the aircraft is
        older than the link is slow: with half the packets lost, an AUTO
        asked for again undid an RTL in 8 flights of 21 (simulator,
        2026-12-27). The one exception cannot do that: a fly-to in GUIDED,
        sent again without leave to change the mode. The aircraft itself
        refuses it anywhere but in GUIDED.
        """
        for order in (self._goto, self._alt_order, self._auto_order,
                      self._speed_order, self._radius_order):
            if order is None:
                continue
            if order is self._alt_order and not self._alt_is_alone():
                self._drop_order(order)     # its answer could not be told
            elif (now >= order.until
                  and self._vehicle_hb_at <= order.made_at):
                # Not a word from the aircraft since. That is said elsewhere;
                # this is said once it is heard again, an answer that was
                # held up having had its moment. An old order by then, it is
                # not sent again.
                order.again = False
                order.until = now + self.HEARD_AGAIN_S
            elif now >= order.until:
                self._drop_order(order)
                if order.what == "AUTO":
                    self.command_feedback.emit(
                        "The aircraft has not gone to AUTO - press AUTO to "
                        "fly the mission")
                else:
                    self.command_feedback.emit(
                        f"No answer to the {order.what} - see whether the "
                        f"aircraft does it, or press it again")
            elif (order.again
                  and now - order.sent_at >= self.MODE_RETRY_EVERY_S
                  and self._mode_wanted is None
                  and self._vehicle_hb_at > order.sent_at
                  and now - self._vehicle_hb_at <= self.JUST_HEARD_S):
                try:
                    # In one with the look: a mode pressed meanwhile goes
                    # after this, or takes it away.
                    with self._send_lock:
                        if order is self._goto:
                            order.sent_at = time.time()
                            self._put_goto(*order.target, change_mode=0)
                except Exception:
                    pass                    # the time above ends it

    # An answer later than this is to something else.
    SPEED_ANSWER_S = 10.0

    def change_speed(self, speed_mps: float, speed_type: int = 0):
        """
        Change the commanded speed via MAV_CMD_DO_CHANGE_SPEED (id 178).
        Reverted back to this after confirming DO_REPOSITION (used for a
        prior version of this method) is gated in ArduPlane's firmware
        behind "already in a guided-family mode" - it silently does
        nothing outside GUIDED/AUTO/etc unless the CHANGE_MODE flag is
        set, which is exactly why altitude changes were failing in
        LOITER, and switching speed onto that same command would have
        broken it too. DO_CHANGE_SPEED has no such restriction - it just
        updates the target airspeed value the active mode's speed
        controller reads, regardless of mode.
        speed_type: 0=airspeed, 1=groundspeed (SPEED_TYPE enum).
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't change speed")
            return
        # Said before it is sent: a refusal can be back before the next line
        # here is reached, and must not be covered by this.
        self.command_feedback.emit(f"Requested speed change: {speed_mps:.1f} m/s")
        try:
            with self._send_lock:
                self._speed_asked = (speed_mps, time.time())
                self._speed_order = _Order(
                    "speed change", speed_mps, None,
                    owed=1 if self._speed_order is not None else 0)
                self.master.mav.command_long_send(
                    self.master.target_system,
                    self.master.target_component,
                    mavutil.mavlink.MAV_CMD_DO_CHANGE_SPEED,
                    0,
                    speed_type,
                    float(speed_mps),
                    -1,  # throttle: -1 = no change
                    0,   # 0 = absolute (not relative)
                    0, 0, 0,
                )
        except Exception as e:
            self._speed_order = None
            self.command_feedback.emit(f"Failed to change speed: {e}")

    # Accepted here as anywhere, and nothing comes of it: the height is the
    # stick's in these. Tried on the simulator, each of them.
    OWN_HEIGHT_MODES = ("CRUISE", "FBWB", "FBWA", "MANUAL", "STABILIZE",
                        "TRAINING", "ACRO", "AUTOTUNE")

    def change_altitude(self, alt_relative_m: float, current_alt_relative_m: float = None, rate_mps: float = 0.0):
        """
        Change target altitude via MAV_CMD_NAV_WAYPOINT (id 16) wrapped in
        a MISSION_ITEM message with current=3 - confirmed by directly
        capturing Mission Planner's own traffic (via a .tlog file) while
        its Change Altitude button worked correctly in LOITER on real
        hardware. current=3 is an ArduPilot-specific convention distinct
        from the well-known current=2 "guided mode override" trick: it
        means "update only the altitude of the current navigation
        target," leaving position and flight mode untouched - which is
        exactly why it works in LOITER where GUIDED_CHANGE_ALTITUDE and
        DO_REPOSITION (both tried first) do not. x/y are sent as 0 since
        they're ignored under current=3.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't change altitude")
            return
        try:
            with self._send_lock:
                if ((self._mission_state == "uploading"
                     and self._mission_kind == "mission")
                        or self._clear_answer_by is not None
                        or self._clear_mission_deadline is not None):
                    self._alt_acks_due += 1
                order = self._goto      # read once: see MISSION_ACK
                if order is not None:
                    # Where it is being sent, it is to be at this height.
                    order.target = order.target[:2] + (alt_relative_m,)
                if self._alt_is_alone():
                    self._alt_order = _Order(
                        "altitude change", alt_relative_m, self._vehicle_mode)
                self._leg_alt = (
                    (float(alt_relative_m), self._home_amsl, time.time())
                    if (self._vehicle_mode == "AUTO"
                        or self._auto_on_its_way())
                    and self._home_amsl is not None else None)
                self._put_altitude(alt_relative_m)
            self.command_feedback.emit(
                f"Requested altitude change: {alt_relative_m:g} m relative"
                + (f" - {self._vehicle_mode} does not use it"
                   if self._vehicle_mode in self.OWN_HEIGHT_MODES else "")
            )
        except Exception as e:
            self._alt_order = None
            self.command_feedback.emit(f"Failed to change altitude: {e}")

    def _put_altitude(self, alt_relative_m):
        """Put one altitude change on the wire."""
        self.master.mav.mission_item_send(
            self.master.target_system,
            self.master.target_component,
            0,  # seq
            mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT,
            mavutil.mavlink.MAV_CMD_NAV_WAYPOINT,
            3,  # current = 3: ArduPilot's altitude-only update, no mode change
            1,  # autocontinue
            0, 0, 0, 0,  # param1-4
            0.0, 0.0,  # x, y - ignored when current=3
            float(alt_relative_m),  # z: target altitude
        )

    def change_loiter_radius(self, radius_m: float):
        """
        Change the loiter radius by setting ArduPlane's WP_LOITER_RAD
        parameter via PARAM_SET - the same mechanism Mission Planner uses
        for this (it's a parameter, not a command: there is no MAVLink
        "set loiter radius" message). Applies to every loiter the vehicle
        flies from then on - LOITER mode, RTL's circle, AUTO loiter
        waypoints - not just the current one.

        A negative radius is meaningful to ArduPlane, not an error: it
        makes the aircraft circle counter-clockwise instead of clockwise.

        The vehicle echoes a PARAM_VALUE back on success, which the run()
        loop turns into confirmation feedback.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't change loiter radius")
            return
        try:
            with self._send_lock:
                self._radius_order = _Order(
                    "loiter radius change", float(radius_m), None)
                self.master.mav.param_set_send(
                    self.master.target_system,
                    self.master.target_component,
                    b"WP_LOITER_RAD",
                    float(radius_m),
                    mavutil.mavlink.MAV_PARAM_TYPE_REAL32,
                )
            self.command_feedback.emit(f"Requested loiter radius: {radius_m:.0f} m")
        except Exception as e:
            self._radius_order = None
            self.command_feedback.emit(f"Failed to change loiter radius: {e}")

    # Chosen while Start Mission is uploading, these win: the mission goes
    # aboard, and AUTO is left to the pilot (the user's decision,
    # 2026-12-26). Other modes are followed by AUTO, as Start Mission says.
    RTL_MODES = ("RTL", "QRTL")

    def set_mode(self, mode_name: str):
        """
        Request a flight mode change via MAV_CMD_DO_SET_MODE. Deliberately
        no confirmation dialog at this layer - mode buttons (especially
        RTL) need to be instant, single-click actions the way they are in
        Mission Planner/QGC, since a pilot may need one in a hurry.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't change mode")
            return

        custom_mode = PLANE_MODES.get(mode_name)
        if custom_mode is None:
            self.command_feedback.emit(f"Unknown mode: {mode_name}")
            return

        # Before it goes: AUTO, if it is just being sent, is sent before this
        # or not at all.
        if mode_name in self.RTL_MODES:
            self._rtl_over_start = True
        elif mode_name == "AUTO":
            self._rtl_over_start = False
        with self._send_lock:
            turn = self._turn
            self._drop_orders()     # none of them is wanted after this
            if mode_name == "AUTO":
                self._turn = turn   # but this is about flying the mission
            if not self._send_mode(mode_name, custom_mode):
                return
        # Hold it open until a heartbeat says the aircraft is in it. A
        # second press replaces this one rather than adding to it, so
        # there is only ever one mode outstanding.
        now = time.time()
        self._mode_wanted = mode_name
        self._mode_before = self._vehicle_mode
        self._mode_pressed_at = now
        self._mode_retry_next = now + self.MODE_RETRY_EVERY_S
        self._mode_retry_until = now + self.MODE_RETRY_FOR_S
        self.mode_pending.emit(mode_name)
        self.command_feedback.emit(f"Requested mode change: {mode_name}")

    def _send_mode(self, mode_name, custom_mode) -> bool:
        """Put one mode request on the wire. True if it went."""
        self._modes_asked[mode_name] = time.time()
        try:
            with self._send_lock:
                self._mode_sends += ((mode_name, time.time()),)
                self.master.mav.command_long_send(
                    self.master.target_system,
                    self.master.target_component,
                    mavutil.mavlink.MAV_CMD_DO_SET_MODE,
                    0,
                    mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
                    custom_mode,
                    0, 0, 0, 0, 0,
                )
            return True
        except Exception as e:
            self.command_feedback.emit(f"Failed to change mode: {e}")
            return False

    # Mode requests sent and not answered yet: ((mode, when), ...).
    _mode_sends = ()

    def _mode_answered(self):
        """Which mode an answer to a mode request is about.

        It does not say. The aircraft answers in turn, so it is the oldest
        request that has none; if that one was lost on the way, it is a later
        one, and the next repeat puts that right. None if nothing is due.
        """
        with self._send_lock:
            since = time.time() - self.MODE_RETRY_FOR_S
            due = tuple(s for s in self._mode_sends if s[1] >= since)
            self._mode_sends = due[1:]
            return due[0][0] if due else None

    def _clear_mode_request(self):
        """Nothing outstanding any more, whatever the reason."""
        if self._mode_wanted is None:
            return
        self._mode_wanted = None
        self._mode_before = None
        self._mode_retry_next = 0.0
        self._mode_retry_until = 0.0
        self.mode_pending.emit("")

    def _note_vehicle_mode(self, mode):
        """A heartbeat from the aircraft: the mode it is in now.

        In the mode asked for, however it got there, there is nothing left
        to chase. In a mode that is neither that one nor the one it was in
        when the button was pressed, something else has changed it - the
        pilot's switch, a failsafe, a mission running out - and repeating
        the button would fight it. It used to, for the rest of the ten
        seconds: on a poor link, a mode chosen on the transmitter could be
        undone by a press it had overtaken. The pilot asked for that to
        stop (2026-10-12). Still in the mode it was in, the request may
        simply have been lost, and repeating it is what the repeat is for.
        """
        if (mode in self.RTL_MODES
                and self._mode_wanted not in self.RTL_MODES
                and self._vehicle_mode not in (None, "AUTO") + self.RTL_MODES):
            # From the transmitter, or a failsafe. Out of AUTO it can also be
            # the mission before this one that has run out, which is no
            # reason not to start the new one.
            self._rtl_over_start = True
        if self._mode_wanted is not None:
            if mode == self._mode_wanted:
                self._clear_mode_request()
                with self._send_lock:
                    self._mode_sends = ()   # answered, by being in it
            elif (self._mode_wanted in self.RTL_MODES
                    and mode not in self.RTL_MODES
                    and max(self._modes_heard.get(mode, 0.0),
                            self._mode_pressed_at - self.MODE_RETRY_FOR_S)
                    < self._modes_asked.get(mode, 0.0)
                    <= self._mode_pressed_at):
                # Ordered from here just before RTL was, and not heard until
                # now: it has obeyed that press, not somebody else. RTL is
                # still wanted, and from now on this is the mode it was in.
                self._mode_before = mode
            elif self._mode_before is not None and mode != self._mode_before:
                wanted = self._mode_wanted
                self._clear_mode_request()
                self.command_feedback.emit(
                    f"Mode changed to {mode} - not repeating {wanted}")
        for order in (self._goto, self._alt_order, self._auto_order):
            if order is None or mode == order.mode:
                continue
            if order.mode is None:
                order.mode = mode           # the first it has said of it
            elif not (order is self._alt_order and self._goto is not None
                      and mode == "GUIDED"):
                self._drop_order(order)     # taken, or something else is now
        if mode != "AUTO":
            self._start_keeps = None
            if not self._auto_on_its_way():
                self._leg_alt = None    # AUTO will take the waypoint's again
        self._vehicle_mode = mode
        self._modes_heard[mode] = time.time()
        self._tell_mode_change(mode, time.time())

    # A press is repeated for MODE_RETRY_FOR_S, and answered after that.
    ASKED_MODE_S = 15.0
    # The modes with a button that lights: main.ModePanel's.
    BUTTON_MODES = ("MANUAL", "FBWA", "CRUISE", "LOITER", "AUTO", "RTL",
                    "TAKEOFF", "AUTOLAND", "AUTOTUNE", "GUIDED",
                    "QSTABILIZE", "QHOVER", "QLOITER", "QLAND", "QRTL",
                    "QAUTOTUNE", "QACRO")

    def _tell_mode_change(self, mode, now):
        """Put in words a mode the aircraft has gone to by itself.

        The transmitter, a failsafe, a mission that has run out: a button
        lights up, and for CIRCLE there is not even a button. What was asked
        for from here is no news. Said once it has been heard twice, so that
        the old mode, late on a second radio, is not taken for a change.
        """
        if mode == self._mode_known:
            self._mode_news = None
        elif self._mode_known is None:
            if mode == "INITIALISING":
                return
            self._mode_known = mode
            if mode not in self.BUTTON_MODES:
                self.status_text_update.emit(f"The aircraft is in {mode}", 5)
        elif now - self._modes_asked.get(mode, 0.0) <= self.ASKED_MODE_S:
            del self._modes_asked[mode]
            self._mode_known, self._mode_news = mode, None
        elif mode != self._mode_news:
            self._mode_news = mode
        else:
            self._mode_known, self._mode_news = mode, None
            self.status_text_update.emit(f"The aircraft changed to {mode}", 5)

    # Shorter than this is a hiccup, and the strip shows it.
    GPS_LOST_S = 2.0

    def _note_gps_fix(self, fix, now):
        """Say that the GPS has lost its fix in flight, and has it again.

        One small box went red and nothing else: ArduPlane has no word for
        it. This message is about the first receiver, and so are the words.
        """
        if fix >= mavutil.mavlink.GPS_FIX_TYPE_3D_FIX:
            if self._gps_lost_said:
                self.status_text_update.emit("GPS 1 has its fix back", 6)
            self._gps_had_fix = True
            self._gps_lost_at = None
            self._gps_lost_said = False
        elif self._gps_had_fix and self._heard_armed:
            if self._gps_lost_at is None:
                self._gps_lost_at = now
            elif (not self._gps_lost_said
                  and now - self._gps_lost_at >= self.GPS_LOST_S):
                self._gps_lost_said = True
                self.status_text_update.emit(
                    "GPS 1 has lost its fix - the position shown may be wrong",
                    4)

    def _drive_mode_request(self, now):
        """Send the outstanding mode again, or give up on it."""
        if self._mode_wanted is None or self.master is None:
            return
        if now >= self._mode_retry_until:
            wanted = self._mode_wanted
            self._clear_mode_request()
            self.command_feedback.emit(
                f"Mode change to {wanted} was not acknowledged - too much "
                f"of the link is being lost. Press it again.")
            return
        if now < self._mode_retry_next:
            return
        self._mode_retry_next = now + self.MODE_RETRY_EVERY_S
        custom_mode = PLANE_MODES.get(self._mode_wanted)
        if custom_mode is None:
            self._clear_mode_request()
            return
        self._send_mode(self._mode_wanted, custom_mode)

    # ---- Start Mission: from its first waypoint ----

    # Farther than an aircraft gets while "begin at 1" is being repeated.
    BEGIN_FAR_M = 1000.0
    FIX_FRESH_S = 5.0

    def _known_armed(self):
        """Whether the aircraft is armed, by the last it said. _was_armed is
        behind by a heartbeat on connecting: a Start pressed in that moment
        took an aircraft in the air for one on the ground."""
        return self._was_armed or (self._vehicle_mode is None
                                   and self._heard_armed)

    def _hold_begin(self):
        """"Begin at waypoint 1" has just been sent: see that it is done.

        Lost, and in AUTO, the aircraft kept the number it had in the
        mission before and flew the new one from the middle. On 1 already
        the number does not tell: see _former_first. With 1 close by it is
        asked again only for as long as the aircraft cannot have been there,
        with nobody hearing of it: it is not to be turned back. After that
        it is said.

        Disarmed as this went up it has flown nowhere, so there it is seen to
        however close 1 is. In AUTO on the ground nothing else makes it
        forget its place: the clear was left out.
        """
        now = time.time()
        self._begin_by = "Start Mission" if self._mission_restart else "Update"
        self._begin_near = not (self._auto_on_ground
                                or self._far_from_first())
        self._begin_from = (
            self._mission_now
            if self._mission_now != 1 and (self._mission_now
                                           or not self._begin_near)
            else None)
        self._begin_sent = now
        self._begin_until = now + (self._first_ahead_s() if self._begin_near
                                   else self.MODE_RETRY_FOR_S)

    def _far_from_first(self):
        """Whether waypoint 1 is certainly not one it has just passed."""
        if (time.time() - self._fix_at > self.FIX_FRESH_S
                or len(self._mission_items or ()) < 2):
            return False
        lat, lon = self._mission_items[1][:2]
        return self._haversine_m(*self._fix, lat, lon) > self.BEGIN_FAR_M

    # ArduPlane takes a waypoint for reached from WP_RADIUS, but from no
    # farther than its L1 distance (AP_L1_Control::turn_distance): 6 s of
    # flight with a NAVL1_PERIOD of 25.
    REACHED_FROM_S = 6.0

    def _first_ahead_s(self):
        """For how many seconds waypoint 1 is certainly still ahead, at the
        speed BEGIN_FAR_M goes by. 0 if that is not known."""
        if (time.time() - self._fix_at > self.FIX_FRESH_S
                or len(self._mission_items or ()) < 2):
            return 0.0
        lat, lon = self._mission_items[1][:2]
        way = (self._haversine_m(*self._fix, lat, lon)
               - self.REACHED_FROM_S * max(self._fix_speed, 25.0))
        return max(0.0, way * self.MODE_RETRY_FOR_S / self.BEGIN_FAR_M)

    def _drive_begin(self, now):
        """Say "begin at waypoint 1" again, while the aircraft is heard to be
        on the number it had. In no mode does this start anything."""
        if (self._begin_from is None or self._mission_state is not None
                or self._mission_heard_at <= self._begin_sent):
            return
        if self._begin_near and now >= self._begin_until:
            # Heard well after it was sent, and not from before it came.
            late = self._mission_heard_at - self._begin_sent
            if (late < self.LEG_HEARD_S
                    and now - self._begin_sent < self.MODE_RETRY_FOR_S):
                return
            if (self.LEG_HEARD_S <= late < self.MODE_RETRY_FOR_S
                    and self._mission_now == self._begin_from):
                self.command_feedback.emit(
                    "Not confirmed that the mission began at waypoint 1 - "
                    f"the aircraft is on waypoint {self._begin_from}")
            self._begin_from = None
        elif now >= self._begin_until:
            if self._begin_from:
                self.command_feedback.emit(
                    f"The aircraft is still on waypoint {self._begin_from}, "
                    f"not 1 - too much of the link is being lost. Press "
                    f"{self._begin_by} again.")
            self._begin_from = None
        elif now - self._begin_sent >= self.MODE_RETRY_EVERY_S:
            self._begin_sent = now
            self._send_waypoint(1)

    # ---- the waypoint being flown to, moved ----

    # Its word on where it flies to is exact. Nearer than this is there.
    GOAL_M = 1.0
    GOAL_EVERY_S = 1.5
    HEIGHT_M = 2.0
    LEG_HEARD_S = 2.0           # by when the next number has been heard

    def _auto_on_its_way(self):
        """AUTO was ordered from here, and may be obeyed already, unheard."""
        return (time.time() - self._modes_asked.get("AUTO", 0.0)
                < self.MODE_RETRY_FOR_S)

    def _what_was_moved(self, pending):
        """A _Turn for the waypoints this update moves, if the aircraft may be
        flying to where one of them was."""
        if (self._mission_restart or not self._was_armed
                or "AUTO" not in (self._vehicle_mode, self._mode_wanted)
                or self._mode_wanted not in (None, "AUTO")):
            return None
        places = {seq: (was,) for seq, was in self._mission_moved.items()
                  if seq < len(pending)}
        aboard = self._mission_aboard or ()
        for seq, were in (self._turn.places if self._turn else {}).items():
            # Moved by the update before this one, and not seen to by now.
            if (seq < min(len(pending), len(aboard)) and aboard[seq]
                    == self._mission_moved.get(seq, tuple(pending[seq][:2]))):
                places[seq] = places.get(seq, ()) + were
        if not places:
            return None
        turn = _Turn(places, {seq for seq in places if "LAND" in (
            self.mission_item_type(seq), pending[seq][3])})
        turn.commands = any(
            p[5] is not None and p[5][0] > mavutil.mavlink.MAV_CMD_NAV_LAST
            for p in pending[1:])
        turn.heights = {
            seq: (pending[seq][2], pending[seq][4]) for seq in places}
        return turn

    def _former_first(self, pending):
        """The same for a Start Mission in AUTO on waypoint 1, where the
        number is 1 before and after: with "begin at 1" lost the aircraft
        flew on to the first waypoint of the mission before."""
        if (self._vehicle_mode != "AUTO" or self._mission_now != 1
                or len(pending) < 2 or pending[1][5] is not None
                or pending[1][3] == "LAND"):
            return None
        return _Turn({1: (None,)}, (), quiet=True)

    def _drive_turn(self, now):
        """Send the aircraft to the new place of the waypoint it is flying to,
        if it is flying to the old one.

        ArduPlane reads a waypoint once, as it sets out for it. Given a new
        place for that one it flew on to the old (SITL, 4.7.3, 2026-12-29:
        within 40 m of it), with the map showing the new. Told to go to the
        same waypoint again it reads it afresh, and flies straight there.

        Whether it has to be told, the aircraft is asked: it knows the very
        place it is flying to. The number of the waypoint is the same for
        both, and by the time it is heard may be of the one before - it can
        set out for the old place while the new one is on its way.
        """
        turn = self._turn
        if turn is None or self._mission_state is not None:
            return
        if (self._wp_wanted is not None or not self._was_armed
                or self._mode_wanted not in (None, "AUTO")
                or (self._vehicle_mode != "AUTO"
                    and self._mode_wanted is None)):
            # Something else is wanted: RTL, whoever asked for it, is never
            # followed by this.
            self._turn = None
            return
        goal = self._goal
        if (goal is not None and goal[0] > self._goal_asked > 0.0
                and self._vehicle_mode == "AUTO"
                and self._goal_tells(turn, goal, now)):
            return
        if now >= turn.until:
            self._turn = None
            if turn.there:
                self.command_feedback.emit(
                    "Not confirmed that the aircraft keeps the ordered height "
                    "- see whether it does, or press Change Altitude again")
            elif (self._vehicle_mode == "AUTO"
                    and self._mission_now in turn.places):
                self.command_feedback.emit(
                    f"Not confirmed that the aircraft flies to the new place "
                    f"of waypoint {self._mission_now} - press LOITER, then "
                    f"AUTO")
        elif now >= turn.ask_at:
            self._ask_goal(turn)

    def _ask_goal(self, turn):
        """Ask the aircraft for the place it is flying to."""
        self._goal_asked = time.time()
        turn.ask_at = self._goal_asked + self.GOAL_EVERY_S
        try:
            with self._send_lock:
                self.master.mav.command_long_send(
                    self.master.target_system,
                    self.master.target_component,
                    mavutil.mavlink.MAV_CMD_REQUEST_MESSAGE, 0,
                    mavutil.mavlink.MAVLINK_MSG_ID_POSITION_TARGET_GLOBAL_INT,
                    0, 0, 0, 0, 0, 0)
        except Exception:
            pass                        # asked again in a moment

    def _goal_tells(self, turn, goal, now):
        """What follows from where it says it is flying to. True if that is
        all there is to do for now."""
        seq, aboard = self._mission_now, self._mission_aboard
        if aboard is None or seq is None or not seq < len(aboard):
            return False

        def off(place):
            return self._haversine_m(goal[1], goal[2], *place)

        there = off(aboard[seq])
        were = turn.places.get(seq, ())
        if there < self.GOAL_M and not any(
                p and off(p) < there for p in were):
            return self._flies_there(turn, goal, now, seq)
        if None in were:
            # On 1, by a number heard since, and not on the way there: so on
            # the way to a 1 of the mission before.
            if self._mission_heard_at <= goal[0]:
                return False
        elif not any(off(p) < self.GOAL_M for p in were):
            if any(p and off(p) < self.GOAL_M
                   for places in turn.places.values() for p in places):
                return False            # the number is of the one before
            if not were or any(off(p) < self.GOAL_M for p in aboard):
                # Somewhere else by now: to the next one, its number not
                # heard yet, or home. An ordered height was for the leg that
                # is over.
                return self._flies_there(turn, goal, now, None)
            # To a place not known here. Heard since to be in AUTO and on
            # that number still, it is on the way to one another ground
            # station had given it.
            if min(self._mission_heard_at, self._vehicle_hb_at) <= goal[0]:
                return False
        if now >= turn.until:
            return False                # not to be asked for ever
        if turn.commands or seq in turn.landings:
            # An approach is not turned aside by an update. And told to go to
            # a waypoint, ArduPlane drops what it still had to do on the way
            # there - a servo waiting for a distance never moved (SITL,
            # 4.7.3, 2026-12-29) - and that it is in a landing sequence.
            self._turn = None
            self.command_feedback.emit(
                f"Still flying to where waypoint {seq} was: "
                + ("a landing is not turned aside" if seq in turn.landings
                   else "turning now could skip a command of this mission - "
                        "press LOITER, then AUTO, to go to the new place"))
            return True
        if turn.told_at is not None and (
                now - turn.told_at < self.MODE_RETRY_EVERY_S):
            self._goal = None           # told only just: look again then
            turn.ask_at = turn.told_at + self.MODE_RETRY_EVERY_S
            return True
        # The last look and the order in one: see set_mode.
        with self._send_lock:
            if self._turn is not turn:
                return True             # RTL, or another order, just now
            ordered = self._leg_alt
            own, frame = turn.heights.get(seq, (0.0, None))
            if frame == "RELATIVE" and self._home_amsl is not None:
                own += self._home_amsl
            elif frame != "ABSOLUTE":
                own = goal[3]           # not known
            if ordered is not None and (
                    ordered[2] > goal[0]
                    or abs(goal[3] - ordered[1] - ordered[0]) < self.HEIGHT_M):
                # Told to go there again it takes the waypoint's own height as
                # well, and an ordered one was gone without a word.
                turn.keep = seq
            if turn.told_at is None:
                turn.until = now + self.MODE_RETRY_FOR_S
                if not turn.quiet:
                    self.command_feedback.emit(
                        f"Turning to the new place of waypoint {seq}"
                        + (f", at the ordered {ordered[0]:g} m"
                           if turn.keep == seq else
                           ", at the height the waypoint has"
                           if ordered is not None
                           or abs(goal[3] - own) >= self.HEIGHT_M else ""))
            turn.told_at, turn.there = now, False
            self._send_waypoint(seq)
            if turn.keep == seq:
                self._keep_height()
        self._ask_goal(turn)
        return True

    def _flies_there(self, turn, goal, now, seq):
        """It flies where it should: to `seq`, or somewhere else altogether
        if that is None. At the height it was ordered to for that one?"""
        ordered = self._leg_alt
        if (seq is not None and turn.keep == seq and ordered is not None
                and abs(goal[3] - ordered[1] - ordered[0]) >= self.HEIGHT_M):
            turn.there = True
            if now >= turn.until:
                return False
            if now - turn.told_at < self.MODE_RETRY_EVERY_S:
                self._goal = None
                turn.ask_at = turn.told_at + self.MODE_RETRY_EVERY_S
                return True
            with self._send_lock:
                if self._turn is not turn:
                    return True         # as above
                turn.told_at = now
                self._keep_height()
            self._ask_goal(turn)
            return True
        self._turn = None
        if turn.told_at is None and not turn.quiet:
            self.command_feedback.emit("Continuing on the current leg")
        return True

    def _keep_height(self):
        """Give the aircraft its ordered height again."""
        try:
            with self._send_lock:
                if self._leg_alt is None:
                    return
                height, home, _when = self._leg_alt
                if abs(home - self._home_amsl) >= self.HEIGHT_M:
                    height += home - self._home_amsl    # home was moved since
                self._put_altitude(height)
        except Exception:
            pass                        # seen to by what it says next

    # ---- ACT: fly to this waypoint of the mission now ----

    def mission_item_type(self, seq):
        """What an item of the mission on the aircraft is - WAYPOINT, LAND
        or LOITER - or None for one it has not been given from here."""
        items = self._mission_items
        if items is None or not 0 < seq < len(items):
            return None
        return items[seq][2]

    def fly_to_mission_item(self, seq, lat, lon):
        """Leave the leg being flown and go straight to this waypoint, in
        AUTO. From there the mission goes on as it always does.

        MISSION_SET_CURRENT, and not the command that does the same: with
        that one ArduPlane first joins the line from the waypoint before,
        500 m aside in the simulator, where this one flies straight there.
        The message has no answer of its own. What confirms it is the
        aircraft naming the waypoint it is flying to, and until it does the
        press is sent again, the way a mode is - see _drive_waypoint_request.

        AUTO only. In RTL the aircraft would take it, stay in RTL, and go
        there the next time AUTO is pressed, long after it was meant.
        """
        self._wp_wanted = None          # this press replaces the one before
        if self.master is None:
            self.command_feedback.emit("Not connected - can't change waypoint")
            return False
        if (self._mission_state is not None
                and self._mission_kind == "mission"):
            self.command_feedback.emit(
                "The mission is still being sent - press ACT again after it")
            return False
        items = self._mission_items
        if (items is None or not 0 < seq < len(items)
                or items[seq][:2] != (lat, lon)):
            # Connected since the mission was sent, or it was cleared: its
            # waypoint of that number may be another one altogether.
            self.command_feedback.emit(
                "Not sure the aircraft has this mission - press Update, "
                "then ACT")
            return False
        if self._vehicle_mode != "AUTO" or self._mode_wanted not in (
                None, "AUTO"):
            self.command_feedback.emit(
                "ACT works in AUTO only - waypoint not changed")
            return False
        if self._mission_now == seq:
            self.command_feedback.emit(f"Already flying to waypoint {seq}")
            return False
        self._wp_before = self._mission_now
        self._begin_from = None
        self._drop_orders()
        if not self._send_waypoint(seq):
            return False
        now = time.time()
        self._wp_retry_next = now + self.MODE_RETRY_EVERY_S
        self._wp_retry_until = now + self.MODE_RETRY_FOR_S
        self.command_feedback.emit(f"Requested waypoint {seq}")
        self._wp_wanted = seq           # last: the link's thread reads it
        if self._mission_now == seq:
            self._note_mission_item(seq)    # answered before that line ran
        return True

    def _send_waypoint(self, seq):
        """Put one waypoint request on the wire. True if it went."""
        try:
            with self._send_lock:
                self.master.mav.mission_set_current_send(
                    self.master.target_system,
                    self.master.target_component,
                    seq,
                )
            return True
        except Exception as e:
            self.command_feedback.emit(f"Failed to change waypoint: {e}")
            return False

    def _note_mission_item(self, seq):
        """The aircraft saying which waypoint it is flying to.

        The one asked for: done. Neither that one nor the one it was flying
        to then: it has moved on by itself, perhaps past the very waypoint
        that was asked for, and asking again would turn it back.
        """
        ordered = self._leg_alt
        if (seq != self._mission_now and ordered is not None
                and self._mission_heard_at - ordered[2] > self.LEG_HEARD_S):
            # The number before was still heard after it: it was for that
            # leg. Not heard since, it may be for this one, and the aircraft
            # is to tell: see _goal_tells.
            self._leg_alt = None
        self._mission_now = seq
        self._mission_heard_at = time.time()
        if self._begin_from is not None and seq not in (0, self._begin_from):
            self._begin_from = None     # on 1, or past it by now
        left, self._leg_fix = self._leg_fix, self._fix_told
        late = self._wp_late
        if late is not None:
            if seq != late.wanted:
                late.heard_at = None
                if seq != late.before:
                    self._wp_late = None        # on to another one
            elif late.heard_at is None:
                late.left, late.heard_at = left, self._mission_heard_at
        wanted = self._wp_wanted
        if wanted is None:
            return
        if seq == wanted:
            self._wp_wanted = None
            self.command_feedback.emit(
                f"ACT waypoint {seq}: confirmed by the aircraft")
        elif self._wp_before is not None and seq != self._wp_before:
            self._wp_wanted = None
            self.command_feedback.emit(
                f"The aircraft went on to waypoint {seq} - not repeating "
                f"{wanted}")

    def _drive_waypoint_request(self, now):
        """Ask for the waypoint again, or give up on it."""
        wanted = self._wp_wanted
        if wanted is None or self.master is None:
            self._drive_late_waypoint()
            return
        if self._vehicle_mode != "AUTO" or self._mode_wanted not in (
                None, "AUTO"):
            # RTL, whoever asked for it, is never followed by this.
            self._wp_wanted = None
            self.command_feedback.emit(
                f"Leaving AUTO - not repeating waypoint {wanted}")
        elif now >= self._wp_retry_until:
            self._wp_wanted = None
            self._wp_late = _LateWaypoint(wanted, self._wp_before,
                                          self._mission_items)
            self.command_feedback.emit(
                f"Waypoint {wanted} was not confirmed - too much of the link "
                f"is being lost. Press ACT again.")
        elif now >= self._wp_retry_next:
            self._wp_retry_next = now + self.MODE_RETRY_EVERY_S
            # In one with the look: a mission sent meanwhile goes after
            # this, or takes it away.
            with self._send_lock:
                if self._wp_wanted == wanted:
                    self._send_waypoint(wanted)

    def _drive_late_waypoint(self):
        """Given up on, and now the aircraft says that it flies there.

        "Press ACT again" is wrong from then on: pressed after that waypoint
        it turns the aircraft back. Confirmed it is only if the aircraft
        cannot have come there by itself. Nothing is sent for this.
        """
        late = self._wp_late
        if late is None or late.heard_at is None or (
                min(self._fix_at, self._vehicle_hb_at) <= late.heard_at):
            return                      # where it is, and its mode, since then
        self._wp_late = None
        if (self._vehicle_mode != "AUTO" or not late.items
                or self._mission_items is not late.items):
            return
        if self._turned_by_act(late):
            self.command_feedback.emit(
                f"ACT waypoint {late.wanted}: confirmed by the aircraft")
        else:
            self.command_feedback.emit(
                f"The aircraft went on to waypoint {late.wanted}")

    def _turned_by_act(self, late):
        """Whether the way over the waypoint it was flying to is longer than
        the aircraft can have flown, by its own clock. By itself it goes to
        no other before it has reached that one, see REACHED_FROM_S."""
        if late.before is None or not 0 < late.before < len(late.items):
            return False
        *over, kind = late.items[late.before]
        if kind == "LOITER":
            return True     # never left by itself: see MISSION_COMMANDS
        if kind != "WAYPOINT" or late.left is None:
            return False
        left_ms, left, left_speed = late.left
        ms, here, speed = self._fix_told
        seconds = (ms - left_ms) / 1000.0
        way = (self._haversine_m(*left, *over)
               + self._haversine_m(*over, *here))
        return seconds > 0 and way > max(25.0, left_speed, speed) * (
            seconds + 2 * self.REACHED_FROM_S)

    # Where an aborted landing goes. RTL climbs to RTL_ALTITUDE and heads
    # for home or the nearest rally point, which is the behaviour of a
    # missed approach: get height first. LOITER would circle at whatever
    # altitude the abort happened at, and on short final that is feet.
    ABORT_LANDING_MODE = "RTL"

    def abort_landing(self):
        """Break off an AUTOLAND approach and climb away.

        Not MAV_CMD_DO_GO_AROUND, which is what Mission Planner's Abort
        Landing button sends. That command reaches ArduPlane's
        trigger_land_abort(), which returns false unless control_mode is
        AUTO - so in AUTOLAND it is refused outright and the aeroplane
        carries on down. ArduPlane's own documentation says as much: the
        go-around triggers "will only work while in AUTO mode and
        currently executing a NAV_LAND waypoint mission item", while for
        AUTOLAND "switching out of AUTOLAND to another mode aborts the
        landing and returns control to that new mode".

        So the abort is a mode change, which is the sanctioned way, and
        it is the one thing the firmware is guaranteed to honour.
        """
        if self.master is None:
            self.command_feedback.emit("Not connected - can't abort landing")
            return
        self.command_feedback.emit("Aborting landing")
        self.set_mode(self.ABORT_LANDING_MODE)

    @staticmethod
    def _haversine_m(lat1, lon1, lat2, lon2):
        """Great-circle distance in meters between two lat/lon points."""
        r = 6371000.0  # Earth radius, m
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp = math.radians(lat2 - lat1)
        dl = math.radians(lon2 - lon1)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 2 * r * math.asin(math.sqrt(a))

    @staticmethod
    def _bearing_deg(lat1, lon1, lat2, lon2):
        """Initial great-circle bearing from the first point to the second,
        in degrees clockwise from north."""
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dl = math.radians(lon2 - lon1)
        y = math.sin(dl) * math.cos(p2)
        x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
        return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0

    def stop(self):
        """
        Ask the thread to finish and wait for it. The socket is closed by
        run()'s own finally block, not here - see the note there.

        Every blocking read in this thread uses a one-second timeout, so it
        notices _running within about a second; the generous wait is only
        so a reconnect can't race a still-live thread that is still wired to
        the GUI's slots. terminate() is a last resort for a thread wedged
        somewhere uninterruptible, which is better than letting Qt destroy
        it while it runs (that aborts the process).

        The opening connect is the exception, and the docstring above was
        never true of it: it is a blocking socket connect that cannot see
        _running, so waiting for it means waiting out the operating
        system's SYN timeout. This is called straight from GUI slots -
        Connect, Disconnect, closing the window - so that wait froze the
        entire ground station for the full five seconds, every press.
        There is nothing to unwind at that point: no vehicle has been
        spoken to yet, so terminating is not merely safe, it is the only
        thing that can end it.
        """
        self._running = False
        grace = 250 if self._connecting else 5000
        if not self.wait(grace):
            self.terminate()
            self.wait(1000)
