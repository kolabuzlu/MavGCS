"""A mission upload on a link that loses messages.

For a waypoint that was lost ArduPlane asks again by itself. The clear before
the mission, the count that begins it and the answer that ends it nobody
repeated: one of those lost, and the upload had come to nothing, 3 of 14 with
a tenth of the messages missing (simulator, 4.7.3, 2026-12-29). The pilot
asked for that to be put right.

Here each of them is lost in turn, against an aircraft that answers as
ArduPlane does. And: with nothing lost not a message more is sent than
before, and where nothing comes back it ends as it did, in the same words.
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
from scripted_plane import AUTO, LOITER, M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


app = QCoreApplication.instance() or QCoreApplication(sys.argv)
# The waits, shortened. The rules are what is under test.
MavlinkLink.UPLOAD_EVERY_S = 0.25
MavlinkLink.UPLOAD_END_S = 0.4
MavlinkLink.CLEARED_BY_S = 0.3
MavlinkLink.GOAL_EVERY_S = 0.3
mavlink_link.MISSION_STEP_TIMEOUT_S = 1.6
FORMER = [(40.0 + i / 100.0, 29.0, 100.0, "WAYPOINT") for i in range(1, 5)]
ROUTE = [(41.0 + i / 100.0, 29.0, 100.0, "WAYPOINT") for i in range(1, 5)]
EDITED = [p[:2] + (120.0, "WAYPOINT") for p in FORMER]


class Aircraft(Plane):
    """And what it says to an item that nobody is waiting for."""

    def __init__(self):
        super().__init__()
        self.lose_last = 0              # answers that end an upload
        self.finishing = False
        self.deaf = False               # nothing gets there any more
        self.done = 0

    def _obey(self, msg):
        if self.deaf:
            return
        if msg.get_type() == "MISSION_ITEM_INT" and msg.current != 3:
            if self.coming is None:
                self._ack(M.MAV_MISSION_ERROR, 0)
                return
            if self.lose_items.get(msg.seq, 0) == 0:
                self.finishing = msg.seq == self.coming[1] - 1
        super()._obey(msg)
        self.finishing = False

    def _ack(self, result, kind):
        if self.finishing:
            self.done += 1
            if self.lose_last:
                self.lose_last -= 1
                return
        super()._ack(result, kind)

    def heights(self):
        return [round(m.x / 1e7, 5) for m in self.items[0][1:]
                if not isinstance(m, tuple)], [
                    m.z for m in self.items[0][1:]]


class Link:
    """In the air with FORMER aboard, in AUTO on waypoint 3."""

    def __init__(self, mode=AUTO):
        self.plane = plane = Aircraft()
        mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
        self.link = MavlinkLink("scripted")
        self.said, self.done, self.failed = [], [], []
        now = Qt.ConnectionType.DirectConnection
        self.link.command_feedback.connect(
            lambda text: text.startswith("ACK:") or self.said.append(text),
            now)
        self.link.mission_uploaded.connect(lambda: self.done.append(1), now)
        self.link.mission_start_failed.connect(
            lambda: self.failed.append(1), now)
        self.link.start()
        self.wait(lambda: "FENCE_TYPE" in self.link._fence_params)
        plane.report()
        self.wait(lambda: self.link._was_armed and self.link._vehicle_mode)
        self.link.upload_and_start_mission(FORMER, 100.0)
        self.wait(lambda: self.link._vehicle_mode == "AUTO" and self.done)
        plane.set_out(3)
        if mode != AUTO:
            plane.report(mode=mode)
            self.wait(lambda: self.link._vehicle_mode != "AUTO")
        self.tell()
        self.wait(lambda: self.link._mission_now == 3)
        time.sleep(0.05)
        for old in (plane.heard, self.said, self.done, self.failed):
            old.clear()
        plane.done = 0

    def tell(self):
        """What comes every second."""
        self.plane.report()
        self.plane.say(M.MAVLink_mission_current_message(self.plane.place))

    def wait(self, ready, seconds=6.0, telling=False):
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return True
            if telling:
                self.tell()
            time.sleep(0.02)
        return bool(ready())

    def start(self):
        self.link.upload_and_start_mission(ROUTE, 100.0)

    def update(self):
        self.link.upload_and_start_mission(EDITED, 100.0, restart=False,
                                           moved={})

    def ended(self, telling=False):
        ok = self.wait(lambda: self.link._mission_state is None,
                       telling=telling)
        time.sleep(0.1)
        return ok

    def count(self, kind):
        return len(self.plane.sent(kind))

    def modes(self):
        return [int(m.param2) for m in self.plane.sent("COMMAND_LONG")
                if m.command == M.MAV_CMD_DO_SET_MODE]

    def bad(self):
        return [s for s in self.said if "failed" in s or "timed out" in s
                or "not confirmed" in s]

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.link.stop()


print("")
print("1. one of the three lost")
LOSSES = (
    ("nothing", lambda p: None),
    ("the clear", lambda p: p.lose_next.update(MISSION_CLEAR_ALL=1)),
    ("the clear, twice", lambda p: p.lose_next.update(MISSION_CLEAR_ALL=2)),
    ("the answer to the clear", lambda p: p.lose_said.update(MISSION_ACK=1)),
    ("the count", lambda p: p.lose_next.update(MISSION_COUNT=1)),
    ("the count, three times", lambda p: p.lose_next.update(MISSION_COUNT=3)),
    ("the last answer", lambda p: setattr(p, "lose_last", 1)),
    ("the last answer, twice", lambda p: setattr(p, "lose_last", 2)),
    ("all of them once", lambda p: (
        p.lose_next.update(MISSION_CLEAR_ALL=1, MISSION_COUNT=1),
        setattr(p, "lose_last", 1))),
)
for mode, where in ((AUTO, "AUTO"), (LOITER, "LOITER")):
    for what, lose in LOSSES:
        with Link(mode) as it:
            lose(it.plane)
            it.start()
            it.ended()
            it.wait(lambda: it.modes(), 1.0, telling=what != "nothing")
            note("Start Mission in %s, lost: %s - the mission is aboard and "
                 "flown from 1" % (where, what),
                 it.done == [1] and not it.failed and not it.bad()
                 and it.plane.heights()[0] == [p[0] for p in ROUTE]
                 and it.plane.place == 1 and it.plane.mode == AUTO,
                 (it.done, it.plane.place, it.bad()))
            note("AUTO is asked for once, and not before it was accepted",
                 it.modes() == [AUTO], it.modes())
            if what == "nothing":
                note("and with nothing lost there is not a message more",
                     (it.count("MISSION_CLEAR_ALL"), it.count("MISSION_COUNT"),
                      it.count("MISSION_ITEM_INT")) == (1, 1, 5))
        with Link(mode) as it:
            lose(it.plane)
            it.update()
            it.ended()
            note("Update in %s, lost: %s - the heights are aboard, on the leg "
                 "it was on" % (where, what),
                 it.done == [1] and not it.bad()
                 and it.plane.heights()[1] == [120.0] * 4
                 and it.plane.place == 3 and it.plane.mode == mode
                 and not it.modes() and not it.count("MISSION_SET_CURRENT"),
                 (it.done, it.plane.place, it.bad()))
            if what == "nothing":
                note("and with nothing lost there is not a message more",
                     (it.count("MISSION_CLEAR_ALL"), it.count("MISSION_COUNT"),
                      it.count("MISSION_ITEM_INT"))
                     == (int(mode == AUTO), 1, 5))

print("")
print("2. what must not come of it")
with Link() as it:
    it.plane.lose_said["MISSION_ACK"] = 1
    it.plane.lose_items[4] = 0
    it.plane.lose_last = 1
    it.update()
    it.wait(lambda: it.plane.done == 1)
    it.link.master.mav.mission_item_int_send(   # asked for twice, sent twice
        1, 1, 4, 6, 16, 0, 1, 0, 0, 0, 0, 0, 0, 0.0)
    it.link._mission_last_sent = 2
    it.ended()
    note("its last waypoint sent twice, and the answer to the first lost: "
         "sent again, and aboard", it.done == [1] and not it.bad(),
         (it.done, it.said))
with Link() as it:
    it.plane.lose_last = 99
    it.update()
    it.ended()
    note("the last answer never comes: sent again three times, and no more",
         it.count("MISSION_COUNT") == 4 and it.plane.done == 4,
         (it.count("MISSION_COUNT"), it.plane.done))
    note("and it is not called sent: the aircraft MAY have it",
         not it.done and "the aircraft MAY have it. Press Update again"
         in it.said[-1], it.said[-1:])
    n = len(it.plane.heard)
    time.sleep(0.6)
    note("and that is the end of it", it.count("MISSION_COUNT") == 4)
for what, words in (("Start", "Try Start Mission again."),
                    ("Update", "Press Update again.")):
    with Link() as it:
        it.plane.deaf = True
        began = time.time()
        (it.start if what == "Start" else it.update)()
        it.ended(telling=True)
        note("%s, and nothing gets there: it ends when it did, in the same "
             "words" % what,
             1.5 < time.time() - began < 2.2 and it.said[-1]
             == "Mission upload timed out - no reply from the vehicle. "
             + words, (round(time.time() - began, 1), it.said[-1:]))
        if what == "Start":
            note("and the mission being flown is known to be there still",
                 it.failed == [1] and it.link.old_mission_kept
                 and it.link.mission_item_type(1) == "WAYPOINT")
        else:
            note("and it goes on where it was", it.plane.place == 3)
for what in ("Clear", "RTL"):
    with Link() as it:
        it.plane.lose_next["MISSION_COUNT"] = 1
        it.start()
        it.wait(lambda: it.count("MISSION_COUNT") == 1)
        if what == "Clear":
            it.link.clear_mission()
            time.sleep(0.6)
            note("Clear while it is being repeated: no count after that",
                 it.count("MISSION_COUNT") == 1 and not it.done)
        else:
            it.link.set_mode("RTL")
            it.ended()
            note("RTL while it is being repeated: aboard, and RTL it stays",
                 it.done == [1] and it.modes() == [PLANE_MODES["RTL"]]
                 and it.plane.mode == PLANE_MODES["RTL"], it.modes())

print("")
print("3. AUTO after an upload that was repeated: not over what came meanwhile")
RTL, CIRCLE, MANUAL = PLANE_MODES["RTL"], 1, 0
for mode, where in ((AUTO, "AUTO"), (LOITER, "LOITER")):
    for what, new, name in (("RTL on the transmitter", RTL, "RTL"),
                            ("a failsafe", CIRCLE, "CIRCLE"),
                            ("MANUAL on the transmitter", MANUAL, "MANUAL")):
        with Link(mode) as it:
            it.plane.lose_next["MISSION_COUNT"] = 1
            it.start()
            it.plane.mode = new                     # and nobody hears of it
            it.ended()
            note("Start in %s, %s while it is repeated: AUTO is not ordered "
                 "before the aircraft has said its mode" % (where, what),
                 it.done == [1] and not it.modes(), it.modes())
            it.wait(lambda: "not started" in it.said[-1], telling=True)
            time.sleep(0.4)
            note("nor after it: %s it stays, and that is said" % name,
                 not it.modes() and it.plane.mode == new and it.said[-1]
                 == "AUTO not started (%s) - press AUTO to fly the mission"
                 % name, (it.modes(), it.said[-1:]))
with Link(LOITER) as it:
    it.plane.lose_next["MISSION_COUNT"] = 1
    it.start()
    it.link.set_mode("CRUISE")
    it.ended()
    it.wait(lambda: "not started" in it.said[-1], telling=True)
    note("another mode by button while it is repeated: that one it stays",
         it.modes() == [PLANE_MODES["CRUISE"]]
         and "AUTO not started (CRUISE)" in it.said[-1], it.said[-1:])
with Link(LOITER) as it:
    it.plane.lose_next["MISSION_COUNT"] = 1
    it.start()
    it.ended()
    it.link.set_mode("RTL")
    it.wait(lambda: False, 0.6, telling=True)
    note("RTL by button in that second: no AUTO after it",
         it.modes() == [RTL] and it.plane.mode == RTL, it.modes())
with Link(LOITER) as it:
    it.plane.lose_next["MISSION_COUNT"] = 1
    it.start()
    it.ended()
    it.link.clear_mission()
    it.wait(lambda: False, 0.6, telling=True)
    note("Clear in that second: no AUTO after it", AUTO not in it.modes(),
         it.modes())
with Link(LOITER) as it:
    it.plane.lose_next["MISSION_COUNT"] = 1
    it.start()
    it.plane.armed = False
    it.ended()
    it.wait(lambda: "not started" in it.said[-1], telling=True)
    note("disarmed meanwhile: no AUTO", not it.modes()
         and "AUTO not started (disarmed)" in it.said[-1], it.said[-1:])
with Link(LOITER) as it:
    it.plane.lose_next["MISSION_COUNT"] = 1
    it.start()
    it.ended()
    started = it.link.upload_and_start_mission(ROUTE, 100.0, restart=False)
    note("Update in that second: refused, as during any upload",
         started is False
         and it.said[-1] == "A mission upload is already in progress")
    it.wait(lambda: it.plane.mode == AUTO, telling=True)
    note("and AUTO comes as promised", it.modes() == [AUTO]
         and "Starting AUTO" in it.said, it.said[-2:])
    note("after which Update is taken", it.link.upload_and_start_mission(
        ROUTE, 100.0, restart=False) and it.ended() and it.done == [1, 1])
with Link(LOITER) as it:
    MavlinkLink.START_WORD_S = 0.5
    it.plane.lose_next["MISSION_COUNT"] = 1
    it.start()
    it.ended()
    it.wait(lambda: "not started" in it.said[-1])
    note("and with no word from it at all: no AUTO, and that is said",
         not it.modes() and "(no word from the aircraft)" in it.said[-1],
         it.said[-1:])
    it.wait(lambda: False, 0.3, telling=True)
    note("nor later", not it.modes())

print("")
print("4. answers about something else")
with Link(LOITER) as it:
    it.plane.items[0] = it.plane.items[0][:2]   # another mission than ours
    it.link._mission_aboard = None              # as after connecting again
    it.plane.lose_said["MISSION_ACK"] = 1
    it.update()
    it.ended()
    note("a clear that is obeyed twice, its first answer lost: aboard, and "
         "the lost place is said",
         it.done == [1] and it.count("MISSION_CLEAR_ALL") == 2
         and "AUTO begins at waypoint 1" in it.said[-1], it.said[-1:])
with Link() as it:
    say, held = it.plane.say, []
    it.plane.say = held.append          # the answers come after both presses
    it.link.change_altitude(150.0)
    it.update()
    it.plane.say = say
    for msg in held:
        say(msg)
    it.ended()
    note("Change Altitude and Update right after it: the answer to the first "
         "does not end the second", it.done == [1] and not it.bad(),
         it.said[-1:])
with Link() as it:
    it.plane.lose_next["MISSION_CLEAR_ALL"] = 99
    it.plane.lose_next["MISSION_COUNT"] = 99
    it.link.upload_fence([(40.0, 29.0), (40.0, 29.1), (40.1, 29.1)])
    time.sleep(0.9)
    note("a geofence is left to its own repeat",
         it.count("MISSION_CLEAR_ALL") == 1 and not it.count("MISSION_COUNT"))

print("")
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.stdout.flush()
os._exit(1 if fails else 0)
