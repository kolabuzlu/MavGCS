"""The aircraft's data stopped, and it is asked for it again (2026-12-31).

The user's wish: "yes, build it please, a few times at most". Until then a
number that stood still was only said to be old, and it took a Disconnect and
a Connect to have the aircraft send it again.

What is sent is what Connect sends, "how often to send this message", and
nothing else: no mode, no waypoint, no parameter. Only for what came before
and stopped, and it ends by itself.
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt

import mavlink_link
from mavlink_link import MavlinkLink
from scripted_plane import M, Plane

app = QCoreApplication.instance() or QCoreApplication(sys.argv)
fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


ASK = M.MAV_CMD_SET_MESSAGE_INTERVAL
KINDS = {
    "GLOBAL_POSITION_INT": lambda: M.MAVLink_global_position_int_message(
        1000, 406600000, 301050000, 1200000, 100000, 0, 0, 0, 0),
    "ATTITUDE": lambda: M.MAVLink_attitude_message(1000, .1, 0, 1, 0, 0, 0),
    "VFR_HUD": lambda: M.MAVLink_vfr_hud_message(20.0, 21.0, 90, 50, 100., 0.),
    "SYS_STATUS": lambda: M.MAVLink_sys_status_message(
        0, 0, 0, 0, 12000, 100, 80, 0, 0, 0, 0, 0, 0),
    "WIND": lambda: M.MAVLink_wind_message(90.0, 5.0, 0.0),
    "GPS_RAW_INT": lambda: M.MAVLink_gps_raw_int_message(
        1000, 3, 406600000, 301050000, 1200000, 80, 120, 0, 0, 14),
}
SHOWN = {"GLOBAL_POSITION_INT", "ATTITUDE", "VFR_HUD", "SYS_STATUS"}
NAMES = {getattr(M, "MAVLINK_MSG_ID_" + kind): kind for kind in dir(M)
         for kind in [kind[len("MAVLINK_MSG_ID_"):]]
         if hasattr(M, "MAVLINK_MSG_ID_" + kind)}


class Streaming(Plane):
    """It sends what it was asked for, until something stops it."""

    def __init__(self):
        self.on = set(KINDS)
        self.asked = []         # (kind, microseconds)
        self.lost = {}          # kind -> how many requests never arrive
        self.stubborn = False   # answers, and sends nothing all the same
        super().__init__()

    def _obey(self, msg):
        if msg.get_type() == "COMMAND_LONG" and msg.command == ASK:
            kind = NAMES[int(msg.param1)]
            self.asked.append((kind, int(msg.param2)))
            if self.lost.get(kind, 0) > 0:
                self.lost[kind] -= 1
                return
            if kind in KINDS and not self.stubborn:
                (self.on.add if msg.param2 >= 0 else self.on.discard)(kind)
        super()._obey(msg)


def fly(seconds, until=None):
    end = time.time() + seconds
    while time.time() < end and not (until and until()):
        plane.report()
        for kind in list(plane.on):
            plane.say(KINDS[kind]())
        time.sleep(0.1)


def kinds():
    return [kind for kind, _us in plane.asked]


print("")
print("the data stops, and is asked for again")
MavlinkLink.LINK_STATS_INTERVAL_S = 0.2
MavlinkLink.OLD_AFTER_S = 4.0           # 10 in the air, as the next
MavlinkLink.DATA_AGAIN_EVERY_S = 4.5
plane = Streaming()
mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
link = MavlinkLink("scripted", attitude_hz=4.0, position_hz=2.0)
texts, said = [], []
now = Qt.ConnectionType.DirectConnection
link.status_text_update.connect(lambda t, s: texts.append((t, s)), now)
link.command_feedback.connect(said.append, now)
link.start()

fly(3.0)
connect = dict(plane.asked)
note("Connect asks, as ever", SHOWN < set(connect), len(connect))
plane.asked.clear()
fly(6.0)
note("while the data comes, nothing is asked", not plane.asked, plane.asked)

plane.on.discard("GLOBAL_POSITION_INT")
plane.heard.clear()
said.clear()
fly(9.0, lambda: plane.asked)
fly(1.5)
note("position alone stops: only that is asked for, once, as Connect did",
     plane.asked == [("GLOBAL_POSITION_INT", connect["GLOBAL_POSITION_INT"])],
     plane.asked)
note("and it comes again, which is said",
     "GLOBAL_POSITION_INT" in plane.on
     and any("coming again" in t for t, _s in texts), texts)
note("it is said that it is asked for",
     [t for t, _s in texts if "Asking the aircraft" in t]
     == ["Asking the aircraft for its data again (1 of 5)"], texts)
answers = [line for line in said if "SET_MESSAGE_INTERVAL" in line]
note("the pilot's line is left alone by the answer",
     bool(plane.asked) and not answers, answers)

plane.asked.clear()
texts.clear()
plane.on.clear()
plane.lost = {"WIND": 1, "GPS_RAW_INT": 2}
fly(9.0, lambda: plane.asked)
fly(0.5)
note("all of it stops: all that came before is asked for, and no more",
     sorted(kinds()) == sorted(KINDS), plane.asked)
note("and at the rates of Connect, none switched off",
     all(connect[kind] == us > 0 for kind, us in plane.asked)
     and bool(plane.asked), plane.asked)
plane.asked.clear()
fly(6.0, lambda: plane.asked)
fly(0.5)
first = sorted(kinds())
plane.asked.clear()
fly(6.0, lambda: plane.asked)
fly(0.5)
note("a request that was lost is sent again, that one and no other",
     (first, kinds()) == (["GPS_RAW_INT", "WIND"], ["GPS_RAW_INT"]),
     (first, kinds()))
plane.asked.clear()
fly(6.0)
note("then all of it comes, and nothing more is asked",
     not plane.asked and plane.on == set(KINDS), (plane.asked, plane.on))
other = [m.get_type() for m in plane.heard if m.get_type() != "HEARTBEAT"
         and not (m.get_type() == "COMMAND_LONG" and m.command in (
             ASK, M.MAV_CMD_GET_HOME_POSITION))
         and m.get_type() != "PARAM_REQUEST_READ"]
note("no mode, no waypoint, no parameter was sent with it", not other, other)

said.clear()
link._data_asked_at = float("-inf")     # long ago, as in the air
link.set_stream_rates(2.0, 1.0, False)
fly(1.0)
note("the answers to what the pilot asks for are shown as before",
     any("SET_MESSAGE_INTERVAL" in line for line in said))
link.stop()
link.wait(3000)


class Clock:
    """Seconds that pass at once."""
    now = 1000.0

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def sleep(self, _s):
        pass


def timetable(seconds, stops, comes=lambda _s: False, silent=lambda _s: False,
              mode=lambda _s: False, rate=(4.0, 2.0, False)):
    """At which seconds the real link asks, by the numbers of the air. The
    data comes until `stops`, and whenever `comes` says so."""
    drive = getattr(MavlinkLink, "_drive_data_again", None)
    if drive is None:
        return None, None, None
    link = MavlinkLink("scripted", attitude_hz=rate[0], position_hz=rate[1],
                       full_telemetry=rate[2])
    texts, sent = [], []
    link.status_text_update.connect(lambda t, s: texts.append((t, s)),
                                    Qt.ConnectionType.DirectConnection)
    link.master = link._said_connected = True
    link._set_interval = lambda msg_id, us: sent.append(
        (second, NAMES[msg_id], us))
    real, mavlink_link.time = mavlink_link.time, Clock()
    try:
        for second in range(seconds):
            at = mavlink_link.time.now = 1000.0 + second
            if not silent(second):
                link._heard_mono = at
                if second < stops or comes(second):
                    for kind in KINDS:
                        link._kinds_at[kind] = at
                        if kind in SHOWN:
                            link._shown_at[kind] = at
                            link._shown_missed[kind] = 0.0
            link._mode_wanted = "RTL" if mode(second) else None
            link._note_old_data(0.0)
            link._drive_data_again()
    finally:
        mavlink_link.time = real
    return sorted({s for s, _k, _u in sent}), sent, texts


print("")
print("a few times at most")
MavlinkLink.OLD_AFTER_S, MavlinkLink.DATA_AGAIN_EVERY_S = 10.0, 10.0
at, sent, texts = timetable(1200, 100)
note("an aircraft that never sends it: five times in 40 s, and never again",
     at == [108, 118, 128, 138, 148], at)
note("each time is said, and the end of it once, as a warning",
     [(t, s) for t, s in texts or () if "sk" in t.split("but its")[0]]
     == [("Asking the aircraft for its data again (%d of 5)" % n, 6)
         for n in (1, 2, 3, 4, 5)]
     + [("The aircraft was asked 5 times for its data and does not send it",
         4)], texts)
at, sent, texts = timetable(900, 100, comes=lambda s: s % 30 > 12)
note("another ground station that stops it each time is not fought",
     at == [128, 158, 188, 218, 248] and not [
         t for t, _s in texts if "does not send it" in t], at)
at, sent, texts = timetable(400, 100, comes=lambda s: 112 < s < 300)
note("after a minute of good data, it is asked for again",
     at == [108, 308, 318, 328, 338, 348], at)
at, sent, texts = timetable(200, 100, silent=lambda s: s >= 104)
note("nothing is sent into a silent radio", at == [], at)
at, sent, texts = timetable(200, 100, silent=lambda s: 104 <= s < 130,
                            comes=lambda s: s >= 130)
note("a fade is a fade: nothing is asked after it", at == [], at)
at, sent, texts = timetable(200, 100, mode=lambda s: 100 <= s < 115)
note("a mode that was pressed goes first", at and at[0] == 115, at)
at, sent, texts = timetable(130, 100, rate=(4.0, 2.0, True))
note("with full telemetry: the aircraft's own rates, as Connect asks",
     bool(sent) and all(us == 0 for _s, _k, us in sent), sent)

print("")
if fails:
    print("FAILED: %s" % ", ".join(fails))
    sys.exit(1)
print("all passed")
