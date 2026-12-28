"""What the link asks for again, whom it listens to, and what it says.

From flying V2.6.0 as a ground crew does (2026-12-27). A real MavlinkLink
against a scripted ArduPlane (scripted_plane.py). Each numbered part failed
on V2.6.0:

1. The AUTO and the "begin at waypoint 1" after an upload are sent once.
   One of them lost, and the aircraft stayed in LOITER under a line saying
   "starting AUTO", or flew the new mission from the old waypoint number.
2. A Fly to Here is sent once. Lost, the aircraft kept its old target and
   nothing said so.
3. So is a Change Altitude.
4. With the only radio silent, the meter said "loss 0.0%" and nothing else.
5. A second aircraft on the same port was mixed into the first one's numbers.
6. A Start Mission that went unanswered in AUTO left ACT and Update without
   the mission the aircraft was still flying.
7. A parameter changed outside the parameter window kept its old value there.

8. (Of the corrections themselves, found before they were released.) The
   window's thread can take an order away between two looks the link's thread
   has at it. That ended the link, with CONNECTED still up.

And what must never come of it: nothing that can change the mode or the height
is sent twice. On a poor link it would undo what another hand, or a failsafe,
has done since and nobody here has heard of.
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

import mavlink_link
from mavlink_link import PLANE_MODES, MavlinkLink
from scripted_plane import AUTO, LOITER, M, Plane

RTL, GUIDED, CRUISE = (PLANE_MODES[n] for n in ("RTL", "GUIDED", "CRUISE"))
GOTO = M.MAV_CMD_DO_REPOSITION
fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


app = QApplication.instance() or QApplication(sys.argv)
# The waits, shortened. The rules are what is under test.
MavlinkLink.MODE_RETRY_EVERY_S = 0.3
MavlinkLink.MODE_RETRY_FOR_S = 1.5
MavlinkLink.JUST_HEARD_S = 0.15
MavlinkLink.NO_ANSWER_S = 1.0
MavlinkLink.OTHER_AFTER_S = 0.3
MavlinkLink.CLEARED_BY_S = 0.3
MavlinkLink.FIX_FRESH_S = 0.4
MavlinkLink.SILENT_AFTER_S = 1.0
MavlinkLink.LINK_STATS_INTERVAL_S = 0.2
mavlink_link.MISSION_STEP_TIMEOUT_S = 1.0
ROUTE = [(40.0 + i / 100.0, 29.0, 100.0) for i in range(1, 5)]
HERE, THERE = (40.5, 29.5), (40.6, 29.6)


class Aircraft(Plane):
    """ArduPlane's side of the two orders, as well: a DO_REPOSITION puts it
    in GUIDED and is answered, an item with current=3 is answered."""

    def __init__(self, **params):
        super().__init__(**params)
        self.target = None
        self.alt = None
        self.refuse_goto = False
        self.lose_acks = {}             # command -> answers that never arrive

    def _obey(self, msg):
        t = msg.get_type()
        if t == "COMMAND_INT" and msg.command == GOTO:
            if self.lose_next.get("COMMAND_INT", 0) > 0:
                self.lose_next["COMMAND_INT"] -= 1
                return
            result = M.MAV_RESULT_DENIED if self.refuse_goto else 0
            if not self.refuse_goto:
                self.target = (msg.x / 1e7, msg.y / 1e7, msg.z)
                self.mode = GUIDED
            if self.lose_acks.get(GOTO, 0) > 0:
                self.lose_acks[GOTO] -= 1
                return
            self.say(M.MAVLink_command_ack_message(GOTO, result))
            return
        if t == "MISSION_ITEM" and msg.current == 3:
            if self.lose_next.get("MISSION_ITEM", 0) > 0:
                self.lose_next["MISSION_ITEM"] -= 1
                return
            self.alt = msg.z
        super()._obey(msg)


def position(lat, alt):
    msg = M.MAVLink_global_position_int_message(
        1000, int(lat * 1e7), int(29.0 * 1e7), 900000, int(alt * 1000),
        0, 0, 0, 0)
    return msg


class Link:
    def __init__(self):
        self.plane = plane = Aircraft()
        mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
        self.link = MavlinkLink("scripted")
        self.said, self.texts, self.stats, self.pending = [], [], [], []
        self.failed, self.moved, self.changed = [], [], []
        now = Qt.ConnectionType.DirectConnection
        self.link.command_feedback.connect(self.said.append, now)
        self.link.status_text_update.connect(
            lambda text, sev: self.texts.append((text, sev)), now)
        self.link.link_stats_update.connect(self.stats.append, now)
        self.link.mode_pending.connect(self.pending.append, now)
        self.link.mission_start_failed.connect(
            lambda: self.failed.append(1), now)
        self.link.position_update.connect(
            lambda lat, lon, alt, _h: self.moved.append((round(lat, 3), alt)),
            now)
        if hasattr(self.link, "param_changed"):
            self.link.param_changed.connect(
                lambda n, v: self.changed.append((n, v)), now)
        self.link.start()
        self.wait(lambda: "FENCE_TYPE" in self.link._fence_params)
        plane.report()
        self.wait(lambda: self.link._was_armed and self.link._vehicle_mode)
        self.clean()

    def clean(self):
        for heap in (self.plane.heard, self.said, self.texts, self.stats,
                     self.failed, self.moved, self.changed):
            heap.clear()

    def wait(self, ready, seconds=5.0):
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return True
            time.sleep(0.01)
        return bool(ready())

    def beat(self, seconds, every=0.1):
        """The aircraft going on talking, as one does."""
        end = time.time() + seconds
        while time.time() < end:
            self.plane.report()
            time.sleep(every)

    def modes_asked(self):
        return [int(m.param2) for m in self.plane.sent("COMMAND_LONG")
                if m.command == M.MAV_CMD_DO_SET_MODE]

    def gotos(self):
        return [(m.x / 1e7, m.y / 1e7, m.z)
                for m in self.plane.sent("COMMAND_INT")]

    def alts(self):
        return [m.z for m in self.plane.sent("MISSION_ITEM") if m.current == 3]

    def heard(self, words):
        return any(words in s for s in self.said)

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.link.stop()


print("")
print("1. Start Mission: AUTO, and from waypoint 1")
SAYS_NOT_AUTO = "has not gone to AUTO"
with Link() as it:
    it.link.upload_and_start_mission(ROUTE, 100.0)
    ok = it.wait(lambda: it.plane.mode == AUTO)
    it.beat(1.5)
    note("nothing lost: one AUTO, one 'begin at 1', and no word about it",
         ok and it.modes_asked() == [AUTO] and not it.heard(SAYS_NOT_AUTO)
         and len(it.plane.sent("MISSION_SET_CURRENT")) == 1,
         (it.modes_asked(), len(it.plane.sent("MISSION_SET_CURRENT"))))
with Link() as it:
    it.plane.lose_next["COMMAND_LONG"] = 99
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.link._mission_state is None, 3)
    it.beat(1.5)
    note("the AUTO lost: said, and not sent again",
         it.heard(SAYS_NOT_AUTO) and it.modes_asked() == [AUTO],
         (it.said[-1:], it.modes_asked()))
    note("once", len([s for s in it.said if SAYS_NOT_AUTO in s]) == 1)
with Link() as it:
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.link._mission_state is None, 3)
    it.wait(lambda: it.heard("DO_SET_MODE"))
    it.link._vehicle_mode = "LOITER"    # AUTO's heartbeat was lost, and the
    it.plane.report(LOITER)             # transmitter has put it back since
    it.beat(1.5)
    note("it went, and was taken out again unheard: no word",
         not it.heard(SAYS_NOT_AUTO), it.said[-1:])
for name, then in (("RTL from another hand", lambda it: it.plane.report(RTL)),
                   ("LOITER pressed here", lambda it: it.link.set_mode("LOITER")),
                   ("a Fly to Here", lambda it: it.link.fly_to(*HERE, 90.0))):
    with Link() as it:
        it.plane.lose_next["COMMAND_LONG"] = 1
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: it.link._mission_state is None, 3)
        then(it)
        it.beat(1.5)
        note(name + " over a lost AUTO: no AUTO after it, and no word",
             it.modes_asked().count(AUTO) == 1 and not it.heard(SAYS_NOT_AUTO),
             (it.modes_asked(), it.said[-1:]))


def begin_again(old, near, stale=False):
    """In AUTO on waypoint `old`, `near` degrees from the first waypoint of a
    new mission, that is started. "Begin at 1" never arrives - or did, and
    the aircraft has been past the first ones since: it reports `old`."""
    with Link() as it:
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: it.link._vehicle_mode == "AUTO")
        it.plane.place = old
        it.plane.say(M.MAVLink_mission_current_message(old))
        it.plane.say(M.MAVLink_global_position_int_message(
            1000, int((ROUTE[0][0] + near) * 1e7), int(ROUTE[0][1] * 1e7),
            200000, 100000, 0, 0, 0, 0))
        it.wait(lambda: it.link._mission_now == old and it.moved)
        if stale:
            time.sleep(MavlinkLink.FIX_FRESH_S)
        it.clean()
        it.plane.lose_next["MISSION_SET_CURRENT"] = 2
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: it.link._mission_state is None, 3)
        end = time.time() + 1.3
        while time.time() < end:
            it.plane.say(M.MAVLink_mission_current_message(it.plane.place))
            time.sleep(0.05)
        asked = len(it.plane.sent("MISSION_SET_CURRENT"))
        place = it.plane.place
        it.plane.place = 2              # and on it goes by itself
        for _ in range(8):
            it.plane.say(M.MAVLink_mission_current_message(2))
            time.sleep(0.05)
        return asked, place, len(it.plane.sent("MISSION_SET_CURRENT")) - asked


for old in (3, 2):
    got = begin_again(old, 0.04)
    note("'begin at 1' lost on %d, and 1 is 4 km away: asked again, until it "
         "flies to 1" % old, got == (3, 1, 0), got)
    got = begin_again(old, 0.002)
    note("and is 1 close by: it may have been there, so once, as before",
         got[0] == 1, got)
got = begin_again(3, 0.04, stale=True)
note("nor if it is not known where the aircraft is by now", got[0] == 1, got)
with Link() as it:
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.link._vehicle_mode == "AUTO")
    it.plane.say(position(ROUTE[0][0] + 0.04, 100.0))
    it.plane.say(M.MAVLink_mission_current_message(4))
    it.wait(lambda: it.link._mission_now == 4)
    it.clean()
    it.plane.say, say = (lambda msg: None if msg.get_type() ==
                         "MISSION_CURRENT" else say(msg)), it.plane.say
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.link._mission_state is None, 3)
    it.beat(2.0)
    note("no number heard since: nothing asked again, and nothing claimed",
         len(it.plane.sent("MISSION_SET_CURRENT")) == 1
         and not it.heard("still on waypoint"), it.said[-1:])

print("")
print("2. Fly to Here")
NO_ANSWER = "No answer to the "


def leave(it):
    """What each fly-to sent says about changing the mode."""
    return [int(m.param2) for m in it.plane.sent("COMMAND_INT")]


with Link() as it:
    it.link.fly_to(*HERE, 120.0)
    it.wait(lambda: it.plane.target)
    it.beat(1.5)
    note("answered: sent once, as before, and no word",
         leave(it) == [1] and not it.heard(NO_ANSWER), leave(it))
    it.clean()
    it.plane.lose_next["COMMAND_INT"] = 1
    it.link.fly_to(*THERE, 130.0)
    it.beat(1.0)
    note("lost in GUIDED: asked again, and it goes there",
         it.plane.target == THERE + (130.0,), it.plane.target)
    note("without leave to change the mode, and then no more",
         leave(it) == [1, 0], leave(it))
    it.clean()
    it.plane.lose_next["COMMAND_INT"] = 99
    it.link.fly_to(*HERE, 120.0)
    it.beat(2.2)
    n = len(it.gotos())
    note("never answered: given up, and said", it.heard(NO_ANSWER), it.said)
    note("a handful of times, not for ever", 3 <= n <= 7, n)
    it.clean()
    it.plane.lose_next["COMMAND_INT"] = 99
    it.link.fly_to(*HERE, 120.0)
    it.beat(3.0, every=MavlinkLink.MODE_RETRY_EVERY_S * 1.05)
    note("said also when it is heard only once between two of them, as it is "
         "in life", it.heard(NO_ANSWER), it.said)
    it.clean()
    it.link.fly_to(*HERE, 120.0)
    time.sleep(0.05)
    it.plane.report()                   # and then silent, past the next time
    time.sleep(0.75)
    note("on the last heartbeat's word, but not on an old one's",
         len(it.gotos()) == 1, len(it.gotos()))
for name, mode in (("LOITER", LOITER), ("AUTO", AUTO)):
    with Link() as it:
        it.plane.report(mode)
        it.wait(lambda: it.link._vehicle_mode == name)
        it.plane.lose_next["COMMAND_INT"] = 99
        it.link.fly_to(*HERE, 120.0)
        it.beat(1.5)
        note("lost in %s: said, and not sent again" % name,
             it.heard(NO_ANSWER) and leave(it) == [1],
             (leave(it), it.said[-1:]))
with Link() as it:
    it.plane.lose_acks[GOTO] = 99       # taken; only the answer is lost
    it.link.fly_to(*HERE, 120.0)
    it.beat(1.5)
    note("taken, only the answer lost: GUIDED says so, no word",
         leave(it) == [1] and not it.heard(NO_ANSWER), it.said[-1:])
    it.link.fly_to(*THERE, 120.0)       # in GUIDED now
    it.link.set_mode("RTL")
    it.beat(1.0)
    note("RTL pressed: the fly-to is not sent again, and no word",
         leave(it) == [1, 1] and it.plane.mode == RTL
         and not it.heard(NO_ANSWER), leave(it))
with Link() as it:
    it.plane.refuse_goto = True
    it.link.fly_to(*HERE, 120.0)
    it.beat(1.5)
    note("refused: that is an answer", leave(it) == [1]
         and not it.heard(NO_ANSWER), leave(it))
with Link() as it:
    it.link.fly_to(*HERE, 120.0)
    it.beat(0.3)
    it.plane.lose_next["COMMAND_INT"] = 1
    it.link.fly_to(*THERE, 130.0)       # lost ...
    it.link.change_altitude(90.0)       # ... and then a new altitude
    it.beat(1.2)
    note("an altitude chosen since is the one it flies there at",
         it.plane.target == THERE + (90.0,), it.plane.target)

print("")
print("3. Change Altitude")
with Link() as it:
    it.link.change_altitude(90.0)
    it.beat(1.5)
    note("answered: sent once, and no word",
         it.alts() == [90.0] and not it.heard(NO_ANSWER), it.alts())
    it.clean()
    it.plane.lose_next["MISSION_ITEM"] = 99
    it.link.change_altitude(70.0)
    it.beat(1.5)
    note("lost: said, and not sent again",
         it.heard(NO_ANSWER + "altitude change") and it.alts() == [70.0],
         (it.alts(), it.said[-1:]))
    it.clean()
    it.plane.lose_next["MISSION_ITEM"] = 1
    it.link.change_altitude(75.0)
    it.beat(0.3)
    it.link.change_altitude(75.0)       # the second press is answered
    it.beat(1.5)
    note("lost, and pressed again: answered, so no word",
         it.alts() == [75.0, 75.0] and not it.heard(NO_ANSWER), it.said)
    for name, then in (("RTL pressed", lambda: it.link.set_mode("RTL")),
                       ("RTL by a failsafe", lambda: it.plane.report(RTL)),
                       ("Fly to Here", lambda: it.link.fly_to(*HERE, 150.0))):
        it.link.set_mode("LOITER")
        it.beat(0.3)
        it.clean()
        it.link.change_altitude(60.0)
        then()
        it.beat(1.5)
        note(name + " after it: the altitude never comes again, and no word",
             it.alts() == [60.0]
             and not it.heard(NO_ANSWER + "altitude change"), it.said[-1:])
    note("and the fly-to keeps its own", it.plane.target == HERE + (150.0,),
         it.plane.target)
with Link() as it:
    it.plane.lose_next["MISSION_ITEM"] = 99
    it.link.change_altitude(70.0)
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.link._vehicle_mode == "AUTO")
    it.beat(1.5)
    note("a mission sent meanwhile: no word, and its answers are its own",
         not it.heard(NO_ANSWER) and it.heard("Mission uploaded"), it.said)

print("")
print("4. the radio goes silent")


def tell_home(plane):
    """As ArduPilot does when asked. Not told, it is asked again, and this
    plane's "accepted" to that would be no silence."""
    plane.say(M.MAVLink_home_position_message(
        406600000, 301050000, 1116090, 0, 0, 0, (1, 0, 0, 0), 0, 0, 0))


with Link() as it:
    tell_home(it.plane)
    it.beat(1.5)
    note("while it talks: no silence, and a loss",
         it.stats and not it.stats[-1].get("silent_s")
         and "loss_pct" in it.stats[-1])
    it.clean()
    time.sleep(2.0)
    last = it.stats[-1] if it.stats else {}
    note("silent: the meter knows for how long",
         1.0 <= last.get("silent_s", 0) <= 3.0, last.get("silent_s"))
    note("and Messages says it, once, as a warning",
         [s for t, s in it.texts if "No data from the aircraft" in t] == [4],
         it.texts)
    it.clean()
    it.beat(0.6)
    note("back: said once, and the meter is a meter again",
         len([1 for t, _s in it.texts if "is back" in t]) == 1
         and not it.stats[-1].get("silent_s"), it.texts)
MavlinkLink.LINK_REOPEN_S, reopen_s = 0.3, MavlinkLink.LINK_REOPEN_S
with Link() as it:
    hear, broken = it.plane.recv_match, [True]

    def recv_match(*a, **k):
        if broken:
            broken.clear()
            raise ConnectionError("closed by the other end")
        return hear(*a, **k)

    it.plane.recv_match = recv_match
    tell_home(it.plane)
    end = time.time() + 6
    while time.time() < end and not (it.link._multi and it.link._said_connected
                                     and it.link._links[0].conn is not None):
        it.beat(0.2)
    it.beat(1.5)
    note("broken once, and open again: no silence while it talks",
         it.link._multi and it.stats and not it.stats[-1].get("silent_s")
         and not any("No data" in t for t, _s in it.texts), it.texts)
    it.clean()
    it.wait(lambda: it.stats and it.stats[-1].get("silent_s"), 4)
    note("and silent then: the meter knows it there too",
         it.stats[-1].get("silent_s", 0) >= 1.0
         and [s for t, s in it.texts if "No data from the aircraft" in t]
         == [4], (it.stats[-1].get("silent_s"), it.texts))
MavlinkLink.LINK_REOPEN_S = reopen_s

print("")
print("5. another aircraft on the same port")
with Link() as it:
    tell_home(it.plane)
    other = M.MAVLink(None, srcSystem=2, srcComponent=1)
    companion = M.MAVLink(None, srcSystem=42, srcComponent=191)

    def say_as(who, msg):
        for got in it.plane._back.parse_buffer(msg.pack(who)) or []:
            with it.plane._ready:
                it.plane._queue.append(got)
                it.plane._ready.notify()

    def both():
        for _ in range(12):
            it.plane.report()
            it.plane.say(position(40.1, 50.0))
            say_as(other, it.plane._heartbeat())
            say_as(other, position(41.9, -0.2))
            time.sleep(0.05)
        time.sleep(0.2)

    both()
    it.clean()
    both()
    note("both there for a while: only the connected one's position is shown",
         set(it.moved) == {(40.1, 50.0)}, sorted(set(it.moved)))
    it.clean()
    for _ in range(40):
        say_as(other, it.plane._heartbeat())
        say_as(other, position(41.9, -0.2))
        time.sleep(0.05)
    note("ours goes silent: said, though the other goes on talking",
         it.stats[-1].get("silent_s", 0) >= 1.0
         and any("No data from the aircraft" in t for t, _s in it.texts)
         and not it.moved, (it.stats[-1].get("silent_s"), it.texts))
    both()
    it.clean()
    for autopilot in (M.MAV_AUTOPILOT_INVALID, M.MAV_AUTOPILOT_GENERIC):
        say_as(companion, M.MAVLink_heartbeat_message(
            M.MAV_TYPE_ONBOARD_CONTROLLER, autopilot, 0, 0, 4, 3))
        for _ in range(10):
            it.plane.report()
            time.sleep(0.05)
        say_as(companion, M.MAVLink_statustext_message(6, b"payload ready"))
    it.wait(lambda: len(it.texts) == 2, 1)
    note("something else that is not an aircraft is still heard",
         [t for t, _s in it.texts] == ["payload ready"] * 2, it.texts)
with Link() as it:
    it.beat(0.3)
    it.plane._mouth = M.MAVLink(None, srcSystem=9, srcComponent=1)
    it.clean()                          # SYSID_THISMAV written
    for i in range(20):
        it.plane.report()
        it.plane.say(position(40.1, 50.0 + i))
        time.sleep(0.1)
    note("the same aircraft under a new number is not shut out for a moment",
         len(it.moved) == 20, len(it.moved))
    note("nor called silent", not it.texts
         and not it.stats[-1].get("silent_s"), it.texts)

print("")
print("6. Start Mission, unanswered, while flying another")


def unanswered(mode=AUTO, silent=False, unheard=None):
    """Flying ROUTE, on 3. The next Start Mission gets no answer."""
    with Link() as it:
        it.link.upload_and_start_mission(ROUTE, 100.0)
        it.wait(lambda: it.link._vehicle_mode == "AUTO")
        it.plane.place = 3
        it.plane.say(M.MAVLink_mission_current_message(3))
        it.plane.report(mode)
        name = "AUTO" if mode == AUTO else "LOITER"
        it.wait(lambda: it.link._mission_now == 3
                and it.link._vehicle_mode == name)
        it.clean()
        if unheard is not None:
            it.plane.mode = unheard     # and no heartbeat of it arrived
        if silent:
            it.plane.say = lambda _msg: None
            it.plane.lose_next["MISSION_COUNT"] = 9
        elif mode == AUTO:
            it.plane.lose_next["MISSION_CLEAR_ALL"] = 9
        else:
            it.plane.lose_next["MISSION_COUNT"] = 9
        it.link.upload_and_start_mission(ROUTE[:2], 80.0)
        end = time.time() + 3
        while time.time() < end and not it.failed:
            it.plane.report()
            it.plane.say(M.MAVLink_mission_current_message(
                it.plane.place if it.plane.items[0] else 0))
            time.sleep(0.05)
        kept = getattr(it.link, "old_mission_kept", None)
        return (bool(it.failed), kept, len(it.plane.items[0]),
                it.link.mission_item_type(4) == "WAYPOINT"
                and bool(it.link.fly_to_mission_item(4, *ROUTE[3][:2])))


got = unanswered()
note("in AUTO, and heard flying it since: it still has the old one, and ACT "
     "can use it as before", got == (True, True, 5, True), got)
got = unanswered(mode=LOITER)
note("out of LOITER the clear was obeyed: it has none, and nothing says it "
     "has", got == (True, False, 0, False), got)
got = unanswered(silent=True, unheard=RTL)
note("in RTL by then with nobody hearing of it: nothing is claimed",
     got == (True, False, 0, False), got)

print("")
print("7. a parameter changed outside its window")
with Link() as it:
    it.link._params = {"WP_LOITER_RAD": (80.0, 9), "TRIM_THROTTLE": (45.0, 4)}
    it.plane.params["WP_LOITER_RAD"] = 80.0
    it.link.change_loiter_radius(145)
    it.wait(lambda: it.heard("Loiter radius now 145"))
    time.sleep(0.05)
    note("the list takes the new value",
         it.changed == [("WP_LOITER_RAD", 145.0)], it.changed)
    note("and keeps its type", it.link._params["WP_LOITER_RAD"] == (145.0, 9),
         it.link._params["WP_LOITER_RAD"])
    it.clean()
    it.plane.say(M.MAVLink_param_value_message(b"NOT_READ", 3.0, 9, 1, 0))
    it.plane.say(M.MAVLink_param_value_message(b"WP_LOITER_RAD", 145.0, 9, 1, 0))
    time.sleep(0.2)
    note("one it never held is not added, nor one unchanged told again",
         it.changed == [] and "NOT_READ" not in it.link._params, it.changed)

print("")
print("8. an order taken away by the other thread, at the worst moment")


class TakenAway:
    """An attribute that is gone after so many looks in one method."""

    def __init__(self):
        self.value, self.where, self.looks = None, None, 0

    def __get__(self, _link, _cls):
        if sys._getframe(1).f_code.co_name == self.where:
            if self.looks <= 0:
                self.value = None
            self.looks -= 1
        return self.value

    def __set__(self, _link, value):
        self.value = value


def alive(it):
    """Whether the link's thread still does its work."""
    it.clean()
    it.plane.report()
    it.plane.say(position(40.7, 61.0))
    return it.wait(lambda: (40.7, 61.0) in it.moved, 2)


with Link() as it:
    look = it.link._alt_is_alone

    def pressed_meanwhile():
        alone = look()
        if threading.current_thread() is not threading.main_thread():
            it.link._drop_orders()      # as RTL, pressed at that moment
        return alone

    it.link._alt_is_alone = pressed_meanwhile
    it.link.change_altitude(70.0)
    it.wait(lambda: it.link._alt_order is None, 2)
    note("Change Altitude answered as a mode is pressed: the link lives on",
         alive(it))
with Link() as it:
    MavlinkLink._goto = taken = TakenAway()
    del it.link.__dict__["_goto"]       # it would be looked at first
    it.link._goto = mavlink_link._Order("fly-to", HERE + (120.0,), "LOITER")
    taken.where, taken.looks = "_run_link", 1
    it.plane.say(M.MAVLink_command_ack_message(GOTO, 0))
    it.wait(lambda: taken.looks < 1, 2)
    note("the same for a Fly to Here", taken.looks < 1 and alive(it))
with Link() as it:
    it.link._goto = mavlink_link._Order("fly-to", HERE + (120.0,), "LOITER")
    taken.where, taken.looks = "change_altitude", 1
    it.link.change_altitude(80.0)
    it.wait(lambda: it.alts(), 1)
    note("Change Altitude as a fly-to ends: it is sent", it.alts() == [80.0],
         it.said)
    it.clean()
    taken.where, taken.looks = "fly_to", 0      # gone before the first look
    it.link.fly_to(*THERE, 90.0)
    it.wait(lambda: it.gotos(), 1)
    note("a Fly to Here dropped as it is made: it is sent",
         it.gotos() == [THERE + (90.0,)], it.said)
    del MavlinkLink._goto
with Link() as it:
    it.link.upload_and_start_mission(ROUTE, 100.0)
    it.wait(lambda: it.link._vehicle_mode == "AUTO")
    look, pressed = it.link._old_mission_is_aboard, []

    def cleared_meanwhile():
        is_aboard = look()
        pressed.append(threading.Thread(target=it.link.clear_mission))
        pressed[0].start()
        pressed[0].join(0.3)
        return is_aboard

    it.link._old_mission_is_aboard = cleared_meanwhile
    it.plane.lose_next["MISSION_CLEAR_ALL"] = 1
    it.link.upload_and_start_mission(ROUTE[:2], 80.0)
    end = time.time() + 4
    while time.time() < end and not it.failed:
        it.plane.report()
        it.plane.say(M.MAVLink_mission_current_message(3))
        time.sleep(0.05)
    if pressed:
        pressed[0].join(3)
    note("Clear, as a Start Mission is given up: the link lives on",
         bool(pressed) and alive(it))
    note("and the mission cleared is not taken to be aboard",
         it.link._mission_aboard is None and it.link._mission_items is None)

print("")
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.stdout.flush()
os._exit(1 if fails else 0)
