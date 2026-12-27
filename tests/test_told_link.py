"""What the pilot is told by the link, and was not (ground crew, 2026-12-27).

A real MavlinkLink against a scripted ArduPlane. How the real one answers was
measured on ArduPlane SITL the same day: DO_CHANGE_SPEED is FAILED in all but
GUIDED and AUTO, an altitude is accepted everywhere and used in no mode whose
height is the stick's, a lost fix draws no text at all, and charge_state is 2
at BATT_LOW_* and 3 at BATT_CRT_*.

1. A mode the aircraft has gone to by itself was never put in words, and one
   without a button was named nowhere.
2. "Requested speed change" stayed under a refusal.
3. So did "Requested altitude change" in a mode that ignores it.
4. A GPS that has lost its fix in flight was one small red box.
5. The state of the battery, and whether it is flying, by its own word.
6. Why a connection did not open came in the system's words and language.
"""

import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import main as app_main
import mavlink_link
from mavlink_link import PLANE_MODES, MavlinkLink
from scripted_plane import AUTO, LOITER, M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % ascii(detail)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


app = QApplication.instance() or QApplication(sys.argv)
MavlinkLink.GPS_LOST_S = 1.5
CIRCLE = 1
RTL, GUIDED, CRUISE = (PLANE_MODES[n] for n in ("RTL", "GUIDED", "CRUISE"))
SPEED = M.MAV_CMD_DO_CHANGE_SPEED


class Aircraft(Plane):
    speed_result = M.MAV_RESULT_ACCEPTED

    def _obey(self, msg):
        t = msg.get_type()
        if t == "COMMAND_LONG" and msg.command == SPEED:
            # No aircraft answers in the same instant: the word that it was
            # asked is written after the sending.
            threading.Timer(0.3, self.say, [M.MAVLink_command_ack_message(
                SPEED, self.speed_result)]).start()
        elif (t == "COMMAND_INT"
              and msg.command == M.MAV_CMD_DO_REPOSITION):
            self.report(mode=GUIDED)
            self.say(M.MAVLink_command_ack_message(msg.command, 0))
        else:
            super()._obey(msg)


class Link:
    def __init__(self, mode=LOITER):
        self.plane = plane = Aircraft()
        plane._queue.clear()
        plane.report(mode=mode)
        mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
        self.link = MavlinkLink("scripted")
        self.said, self.texts, self.battery, self.flying = [], [], [], []
        self.marks = 0
        now = Qt.ConnectionType.DirectConnection
        self.link.command_feedback.connect(self.said.append, now)
        self.link.status_text_update.connect(
            lambda text, sev: self.texts.append((text, sev)), now)
        for name in ("battery_state", "flying"):
            signal = getattr(self.link, name + "_update", None)
            if signal is not None:
                signal.connect(getattr(self, name.split("_")[0]).append, now)
        self.link.start()
        self.wait(lambda: "FENCE_TYPE" in self.link._fence_params)
        self.beat()
        self.wait(lambda: self.link._was_armed and self.link._vehicle_mode)

    def wait(self, ready, seconds=20.0):
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return True
            time.sleep(0.01)
        return bool(ready())

    def beat(self, mode=None, times=3):
        for _ in range(times):
            self.plane.report(mode=mode)
        self.settle()

    def settle(self):
        """Until all said so far has been dealt with, however slow this
        computer: a last word is sent after it, and waited for."""
        self.marks += 1
        mark = "mark %d" % self.marks
        self.plane.say(M.MAVLink_statustext_message(6, mark.encode()))
        self.wait(lambda: (mark, 6) in self.texts)
        time.sleep(0.02)

    def modes(self):
        return [t for t, _s in self.texts if t.startswith("The aircraft ")]

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.link.stop()


print("")
print("1. a mode it has gone to by itself")
with Link() as it:
    note("in LOITER on connecting: nothing to say, its button is lit",
         not it.modes(), it.modes())
    it.beat(CIRCLE)
    note("CIRCLE", it.modes() == ["The aircraft changed to CIRCLE"],
         it.modes())
    it.beat(RTL)
    it.beat()
    note("then RTL, each once", it.modes()[1:]
         == ["The aircraft changed to RTL"], it.modes())
with Link() as it:
    it.link.set_mode("AUTO")
    it.wait(lambda: it.plane.mode == AUTO)
    it.beat()
    note("asked for with a button: not a word", not it.modes(), it.modes())
    it.link.fly_to(40.1, 29.1, 100.0)
    it.wait(lambda: it.plane.mode == GUIDED)
    it.beat()
    note("GUIDED by a fly-to: neither", not it.modes(), it.modes())
    it.link.abort_landing()
    it.wait(lambda: it.plane.mode == RTL)
    it.beat()
    note("RTL by Abort Landing: neither", not it.modes(), it.modes())
    it.link.clear_mission()
    it.wait(lambda: it.plane.mode == LOITER)
    it.beat()
    note("LOITER by clearing the mission: neither", not it.modes(),
         it.modes())
    it.link.upload_and_start_mission(
        [(40.0 + i / 100.0, 29.0, 100.0) for i in range(1, 4)], 100.0)
    it.wait(lambda: it.plane.mode == AUTO)
    it.beat()
    note("AUTO by Start Mission: neither", not it.modes(), it.modes())
    it.beat(RTL)
    note("but the mission running out is said",
         it.modes() == ["The aircraft changed to RTL"], it.modes())
with Link() as it:
    it.link.set_mode("AUTO")
    it.wait(lambda: it.plane.mode == AUTO)
    it.beat()
    it.beat(CIRCLE)
    it.beat(AUTO)
    note("back in the mode once asked for, by another hand: said",
         it.modes() == ["The aircraft changed to CIRCLE",
                        "The aircraft changed to AUTO"], it.modes())
with Link() as it:
    it.beat(RTL)
    del it.texts[:]
    it.beat(LOITER, times=1)
    it.beat(RTL)
    note("one late word of the old mode is no change", not it.modes(),
         it.modes())
with Link(CIRCLE) as it:
    note("already in CIRCLE on connecting: named",
         it.modes() == ["The aircraft is in CIRCLE"], it.modes())
panel = app_main.ModePanel
note("every mode with a button is known here as one",
     set(getattr(MavlinkLink, "BUTTON_MODES", ()))
     == set(panel.MODE_ORDER) | set(panel.VTOL_MODES))

print("")
print("2. a speed it refuses")
with Link() as it:
    it.plane.speed_result = M.MAV_RESULT_FAILED
    it.link.change_speed(16.0)
    it.wait(lambda: any("CHANGE_SPEED" in s for s in it.said))
    it.settle()
    note("said, with the number and the mode", it.said[-1:]
         == ["The aircraft refused the new speed, 16.0 m/s (in LOITER)"],
         it.said[-1:])
    del it.said[:]
    it.plane.say(M.MAVLink_command_ack_message(SPEED, M.MAV_RESULT_FAILED))
    it.settle()
    note("somebody else's speed is not ours", len(it.said) == 1
         and it.said[0].startswith("ACK:"), it.said)
    it.plane.speed_result = M.MAV_RESULT_ACCEPTED
    it.link.change_speed(17.0)
    it.wait(lambda: any("ACCEPTED" in s for s in it.said))
    it.settle()
    note("accepted: as before", it.said[1:]
         == ["Requested speed change: 17.0 m/s",
             "ACK: MAV_CMD_DO_CHANGE_SPEED -> MAV_RESULT_ACCEPTED"],
         it.said[1:])

print("")
print("3. an altitude the mode does not use")
with Link() as it:
    del it.said[:]
    it.link.change_altitude(120.0)
    note("in LOITER: as before",
         "Requested altitude change: 120 m relative" in it.said, it.said)
    it.beat(CRUISE)
    del it.said[:], it.plane.heard[:]
    it.link.change_altitude(120.0)
    note("in CRUISE: said to be without effect",
         "Requested altitude change: 120 m relative - CRUISE does not use it"
         in it.said, it.said)
    note("and sent all the same, as before",
         [m.z for m in it.plane.sent("MISSION_ITEM")] == [120.0])

print("")
print("4. a GPS that loses its fix in flight")


def gps(fix):
    return M.MAVLink_gps_raw_int_message(
        0, fix, 400000000, 290000000, 900000, 100, 100, 0, 0, 12)


def told_gps(it):
    return [(t, s) for t, s in it.texts if t.startswith("GPS")]


def fixes(it, fix, seconds):
    end = time.time() + seconds
    while time.time() < end:
        it.plane.say(gps(fix))
        time.sleep(0.05)
    it.settle()


with Link() as it:
    fixes(it, 1, 2.0)
    note("never had one: nothing is lost", not told_gps(it), told_gps(it))
    fixes(it, 3, 0.1)
    fixes(it, 1, 0.15)
    fixes(it, 3, 0.1)
    note("a hiccup is not worth a line", not told_gps(it), told_gps(it))
    fixes(it, 1, 2.2)
    note("lost: said once, as a warning", told_gps(it) ==
         [("GPS 1 has lost its fix - the position shown may be wrong", 4)],
         told_gps(it))
    fixes(it, 3, 0.1)
    note("and so is having it back", told_gps(it)[1:]
         == [("GPS 1 has its fix back", 6)], told_gps(it))
with Link() as it:
    it.plane.report(armed=False)
    fixes(it, 3, 0.1)
    fixes(it, 1, 2.2)
    note("on the ground, disarmed: the strip is enough", not told_gps(it),
         told_gps(it))

print("")
print("5. by its own word")
with Link() as it:
    for state in (1, 2, 3):
        it.plane.say(M.MAVLink_battery_status_message(
            0, 0, 3, 0, [11000] + [65535] * 9, 1500, 900, -1, 40, 0, state))
    it.settle()
    note("the state of its battery", it.battery == [1, 2, 3], it.battery)
    note("in the air", it.flying and it.flying[-1] is True, it.flying)

    def says(state, armed=True):
        it.plane.say(M.MAVLink_heartbeat_message(
            M.MAV_TYPE_FIXED_WING, M.MAV_AUTOPILOT_ARDUPILOTMEGA,
            M.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED
            | (M.MAV_MODE_FLAG_SAFETY_ARMED if armed else 0),
            LOITER, state, 3))
        it.settle()
        return it.flying[-1:]

    note("in a failsafe it does not say: as it was",
         says(M.MAV_STATE_CRITICAL) == [True])
    note("landed", says(M.MAV_STATE_STANDBY) == [False])
    note("a failsafe on the ground is no take-off",
         says(M.MAV_STATE_CRITICAL) == [False])
    says(M.MAV_STATE_ACTIVE)
    note("disarmed", says(M.MAV_STATE_CRITICAL, armed=False) == [False])

print("")
print("6. why it did not open")
why = getattr(mavlink_link, "why_not_open", lambda *_a: "")
Serial = type("SerialException", (OSError,), {})
for error, where, words in (
        # As Windows says it, on a computer set to Turkish.
        (Serial("could not open port 'COM99': FileNotFoundError(2, 'Sistem "
                "belirtilen dosyayi bulamiyor.', None, 2)"),
         "COM99:57600", "COM99 is not there - is it plugged in?"),
        (Serial("could not open port 'COM7': PermissionError(13, 'Erisim "
                "engellendi.', None, 5)"),
         "COM7:57600", "COM7 is not free - is another program using it?"),
        # And as macOS does.
        (Serial("[Errno 2] could not open port /dev/cu.usb1: [Errno 2] No "
                "such file or directory: '/dev/cu.usb1'"),
         "/dev/cu.usb1:57600", "/dev/cu.usb1 is not there - is it plugged in?"),
        (Serial("[Errno 16] could not open port /dev/cu.usb1: [Errno 16] "
                "Resource busy: '/dev/cu.usb1'"),
         "/dev/cu.usb1:57600",
         "/dev/cu.usb1 is not free - is another program using it?"),
        (ConnectionRefusedError(10061, "Hedef makine"), "tcp:127.0.0.1:5760",
         "nothing is listening at 127.0.0.1:5760"),
        (TimeoutError(10060, "Baglanilan"), "tcp:10.0.0.9:5760",
         "no answer from 10.0.0.9:5760"),
        (mavlink_link.__dict__.get("socket", __import__("socket")).gaierror(
            11001, "getaddrinfo failed"), "tcp:nohost.invalid:5760",
         "no such address: nohost.invalid"),
        (ValueError("anything else"), "tcp:1.2.3.4:x", "")):
    note(words or "anything else is passed on as it is",
         why(error, where) == words, why(error, where))


def refused(*_a, **_k):
    raise ConnectionRefusedError(10061, "Hedef makine")


mavlink_link._open_mavlink_connection = refused
link, heard = MavlinkLink("tcp:127.0.0.1:5760"), []
link.connection_status.connect(lambda ok, text: heard.append((ok, text)),
                               Qt.ConnectionType.DirectConnection)
link.start()
link.wait(20000)
note("the words first, the system's own after them", heard[-1:] == [
    (False, "Connection failed: nothing is listening at 127.0.0.1:5760 "
            "([Errno 10061] Hedef makine)")], heard)

print("")
print("FAILED: %s" % ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
