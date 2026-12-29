"""RTL pressed just after something else, on a radio that is gone.

AUTO, LOITER, Fly to Here or Start Mission was obeyed, but nothing the
aircraft said was heard; RTL was pressed next and lost. Back, the radio brought
"I am in AUTO" first, and that was taken for somebody else's doing: "Mode
changed to AUTO - not repeating RTL" (every version up to V2.7.2; ArduPlane
4.7.3, 2026-12-29). What was ordered from here is nobody else's.

And a mode that somebody else did choose is still never fought.
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt

import mavlink_link
from mavlink_link import PLANE_MODES, MavlinkLink
from scripted_plane import Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


app = QCoreApplication.instance() or QCoreApplication(sys.argv)
MavlinkLink.MODE_RETRY_EVERY_S = 0.2
MavlinkLink.MODE_RETRY_FOR_S = 1.5
NAMES = {number: name for name, number in PLANE_MODES.items()}
ROUTE = [(40.0 + i / 100.0, 29.0, 100.0, "WAYPOINT") for i in range(1, 4)]


class Air(Plane):
    """Its words can be lost, and what is sent to it."""

    mute = deaf = False
    mute_from_mode = False      # from the moment it is told a mode

    def say(self, msg):
        if not self.mute:
            super().say(msg)

    def write(self, data):
        if not self.deaf:
            super().write(data)

    def _obey(self, msg):
        if (self.mute_from_mode and msg.get_type() == "COMMAND_LONG"
                and msg.command == 176):
            self.mute = True
        super()._obey(msg)
        if msg.get_type() == "COMMAND_INT" and msg.command == 192:
            self.mode = PLANE_MODES["GUIDED"]


class Link:
    def __init__(self, mode="LOITER"):
        self.plane = plane = Air()
        mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
        self.link = MavlinkLink("scripted")
        self.said = []
        self.link.command_feedback.connect(
            self.said.append, Qt.ConnectionType.DirectConnection)
        self.link.start()
        self.wait(lambda: "FENCE_TYPE" in self.link._fence_params)
        self.hears(mode)
        plane.heard.clear()
        self.said.clear()

    def wait(self, ready, seconds=4.0):
        end = time.time() + seconds
        while time.time() < end and not ready():
            time.sleep(0.01)
        return bool(ready())

    def hears(self, mode=None):
        """A heartbeat arrives, of an aircraft that is in this mode by now."""
        if mode:
            self.plane.mode = PLANE_MODES[mode]
        self.plane.report()
        self.wait(lambda: self.link._vehicle_mode == self.mode())
        time.sleep(0.03)

    def mode(self):
        return NAMES[self.plane.mode]

    def lost(self, act):
        self.plane.deaf = True
        act()
        time.sleep(0.05)

    def back(self, seconds=0.7):
        """The radio is back, and a heartbeat is the first thing heard."""
        self.plane.mute = False
        self.hears()
        self.plane.deaf = False
        end = time.time() + seconds
        while time.time() < end:
            time.sleep(0.05)
            self.plane.report()
        return self.mode()

    def gave_up(self):
        return [s for s in self.said if "not repeating" in s]

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.link.stop()


print("")
print("1. what was ordered here is no reason to give RTL up")
for what, start, act, goes in (
        ("AUTO", "LOITER", lambda k: k.set_mode("AUTO"), "AUTO"),
        ("LOITER", "AUTO", lambda k: k.set_mode("LOITER"), "LOITER"),
        ("CRUISE", "AUTO", lambda k: k.set_mode("CRUISE"), "CRUISE"),
        ("Fly to Here", "LOITER", lambda k: k.fly_to(40.1, 29.1, 100.0),
         "GUIDED"),
        ("the AUTO of Start Mission", "LOITER", None, "AUTO")):
    with Link(start) as it:
        if act:
            it.plane.mute = True
            act(it.link)
        else:
            it.plane.mute_from_mode = True
            it.link.upload_and_start_mission(ROUTE, 100.0)
            # Heard up to the last answer, and nothing after it.
            it.wait(lambda: it.plane.mode == PLANE_MODES["AUTO"])
        it.wait(lambda: it.mode() == goes)
        note("%s was obeyed, unheard" % what, it.mode() == goes
             and it.link._vehicle_mode == start, it.link._vehicle_mode)
        it.plane.mute_from_mode = False
        it.lost(lambda: it.link.set_mode("RTL"))
        note("RTL after it, lost, and the radio back: RTL it is",
             it.back() == "RTL" and not it.gave_up(), it.said[-2:])
        it.hears("LOITER")
        time.sleep(0.5)
        note("and that is the end of it: taken out of it by the transmitter, "
             "it is left there", it.mode() == "LOITER")

print("")
print("2. what somebody else chose is not fought, as before")
for mode in ("MANUAL", "FBWA", "CRUISE", "AUTO", "GUIDED", "QRTL"):
    with Link() as it:
        it.lost(lambda: it.link.set_mode("RTL"))
        it.plane.mode = PLANE_MODES[mode]
        note("RTL lost, %s by the transmitter: it stays" % mode,
             it.back() == mode and it.gave_up()
             == ["Mode changed to %s - not repeating RTL" % mode],
             it.said[-1:])
with Link() as it:
    it.plane.mute = True
    it.link.set_mode("AUTO")
    it.lost(lambda: it.link.set_mode("RTL"))
    it.plane.mode = PLANE_MODES["MANUAL"]
    note("AUTO here, RTL lost, MANUAL by the transmitter: it stays",
         it.back() == "MANUAL" and len(it.gave_up()) == 1, it.said[-1:])
with Link() as it:
    it.plane.mute = True
    it.link.set_mode("AUTO")
    it.lost(lambda: it.link.set_mode("RTL"))
    it.plane.mute = False
    it.hears()
    it.hears("MANUAL")
    it.plane.deaf = False
    time.sleep(0.5)
    note("the same, with AUTO heard before that", it.mode() == "MANUAL"
         and len(it.gave_up()) == 1, it.said[-1:])
with Link() as it:
    it.lost(lambda: it.link.set_mode("AUTO"))
    it.wait(lambda: it.link._mode_wanted is None)
    time.sleep(1.6)
    it.link.set_mode("RTL")
    it.plane.mode = PLANE_MODES["AUTO"]
    note("AUTO lost and given up long ago, RTL lost, AUTO by the transmitter: "
         "it stays", it.back() == "AUTO" and it.gave_up(), it.said[-1:])
with Link() as it:
    it.link.set_mode("AUTO")
    it.hears()
    it.link.set_mode("LOITER")
    it.hears()
    it.lost(lambda: it.link.set_mode("RTL"))
    it.plane.mode = PLANE_MODES["AUTO"]
    note("AUTO here, and heard; LOITER, and heard; RTL lost, AUTO by the "
         "transmitter: it stays", it.back() == "AUTO" and it.gave_up(),
         it.said[-1:])
with Link() as it:
    it.lost(lambda: it.link.set_mode("RTL"))
    it.plane.deaf, it.plane.mute = False, True
    it.link.fly_to(40.1, 29.1, 100.0)
    note("RTL lost, then Fly to Here: it flies there", it.back() == "GUIDED",
         it.said[-1:])
with Link("AUTO") as it:
    it.plane.mute = True
    it.link.set_mode("RTL")
    it.lost(lambda: it.link.set_mode("AUTO"))
    note("RTL obeyed, unheard, and AUTO after it lost: RTL it stays",
         it.back() == "RTL" and it.gave_up(), it.said[-1:])
with Link() as it:
    it.plane.mute = True
    it.link.set_mode("AUTO")
    it.lost(lambda: it.link.set_mode("CRUISE"))
    note("another mode than RTL: as before, and said", it.back() == "AUTO"
         and it.gave_up() == ["Mode changed to AUTO - not repeating CRUISE"],
         it.said[-1:])
with Link() as it:
    it.lost(lambda: it.link.set_mode("RTL"))
    it.plane.mute = True
    it.wait(lambda: it.link._mode_wanted is None)
    it.plane.mute = it.plane.deaf = False
    it.hears()
    time.sleep(0.5)
    note("RTL lost for as long as it is repeated: given up and said, as "
         "before", it.mode() == "LOITER" and any(
             "was not acknowledged" in s for s in it.said), it.said[-1:])

print("")
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.stdout.flush()
os._exit(1 if fails else 0)
