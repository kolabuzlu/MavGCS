"""Everything comes, but late (found on the crew day, 2026-12-31).

The radio lost nothing and was never silent, and brought all of it 6.6 s
late: "loss 0.0%", CONNECTED and a good link stood over a place that was
160 m behind the aircraft. Now it is said, as it is for data that stopped.

And nothing is said while the data is in time, whatever the clocks do: the
aircraft's and the PC's run apart, a simulator's can stand still. Then the
aircraft is asked, and its quick answer is the proof.
"""

import collections
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import mavlink_link
from mavlink_link import MavlinkLink
from scripted_plane import M, Plane

app = QApplication.instance() or QApplication(sys.argv)
fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


class Late(Plane):
    """Its radio carries everything, in order, some seconds late."""

    def __init__(self):
        self.down = self.up = 0.0           # seconds, each way
        self.pace = 1.0                     # of its clock
        self.dead = False                   # says nothing at all
        self.held_until = 0.0               # nothing arrives before
        self._clock, self._clock_at = 100.0, time.monotonic()
        self._on_its_way = collections.deque(), collections.deque()
        super().__init__()

    def clock(self, back=0.0):
        """Seconds since it was switched on."""
        now = time.monotonic()
        self._clock += (now - self._clock_at) * self.pace - back
        self._clock_at = now
        return self._clock

    def say(self, msg):
        if not self.dead:
            self._on_its_way[0].append((max(
                time.monotonic() + self.down, self.held_until), msg))

    def write(self, data):
        for msg in self._ears.parse_buffer(bytes(data)) or []:
            self.heard.append(msg)
            self._on_its_way[1].append((time.monotonic() + self.up, msg))

    def recv_match(self, *args, **kwargs):
        for way, arrive in zip(self._on_its_way,
                               (super().say, self._obey)):
            while way and way[0][0] <= time.monotonic():
                arrive(way.popleft()[1])
        return super().recv_match(*args, **kwargs)

    def _obey(self, msg):
        if (msg.get_type() == "TIMESYNC" and msg.tc1 == 0
                and not self.lose_next.get("TIMESYNC", 0)):
            # GCS_MAVLINK::handle_timesync: at once, its own clock in tc1,
            # and ts1 as it came.
            self.say(M.MAVLink_timesync_message(
                time.monotonic_ns(), msg.ts1))
        super()._obey(msg)


def fly(seconds, until=None):
    """So long, or `until`: everything that is shown, ten times a second."""
    end = time.time() + seconds
    while time.time() < end and not (until and until()):
        ms = int(plane.clock() * 1000)
        plane.report()
        plane.say(M.MAVLink_attitude_message(ms, 0.1, 0.0, 1.0, 0, 0, 0))
        plane.say(M.MAVLink_global_position_int_message(
            ms, 406600000, 301050000, 1200000, 100000, 0, 0, 0, 0))
        plane.say(M.MAVLink_vfr_hud_message(20.0, 21.0, 90, 50, 100.0, 0.0))
        plane.status(1)
        time.sleep(0.1)


def told():
    return [(t, s) for t, s in texts if " late" in t]


def again():
    return [t for t, _s in texts if "in time again" in t]


def asked():
    return [m for m in list(plane.heard) if m.get_type() == "TIMESYNC"]


def old_s():
    return stats[-1].get("old_s", 0.0) if stats else 0.0


def afresh():
    texts.clear()
    stats.clear()
    plane.heard.clear()


MavlinkLink.LINK_STATS_INTERVAL_S = 0.2
IN_THE_AIR = getattr(MavlinkLink, "LATE_FOR_S", None)
MavlinkLink.LATE_FOR_S = 2.0            # 5 in the air; the rule is the same
plane = Late()
mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
link = MavlinkLink("scripted", attitude_hz=4.0, position_hz=2.0)
texts, stats = [], []
now = Qt.ConnectionType.DirectConnection
link.status_text_update.connect(lambda t, s: texts.append((t, s)), now)
link.link_stats_update.connect(stats.append, now)
link.start()

print("")
print("everything comes, but late")
fly(3.0)
afresh()
fly(3.0)
note("in time: nothing is said, and the aircraft is asked nothing",
     stats and not told() and not old_s() and not asked(),
     (told(), len(asked())))

afresh()
plane.down = plane.up = 3.0
fly(8.0, told)
fly(1.0)
note("3 s late, and nothing lost: said once, as a warning",
     [s for _t, s in told()] == [4], texts)
note("the meter says how old the data is, in place of 'loss 0.0%'",
     2.5 <= old_s() <= 3.5, old_s())
note("though it was heard a moment ago, and the loss is 0.0%",
     stats[-1]["loss_pct"] == 0.0 and stats[-1]["heard_ago"] < 1.0,
     (stats[-1]["loss_pct"], stats[-1]["heard_ago"]))
# The rest is what is asked now and then in any flight: questions, too.
kinds = {(m.get_type(), m.command if m.get_type() == "COMMAND_LONG" else 0)
         for m in list(plane.heard)}
note("all that is sent for it is a question that changes nothing",
     asked() and all(m.tc1 == 0 for m in asked())
     and kinds <= {("HEARTBEAT", 0), ("TIMESYNC", 0),
                   ("COMMAND_LONG", M.MAV_CMD_REQUEST_MESSAGE),
                   ("COMMAND_LONG", M.MAV_CMD_GET_HOME_POSITION)}, kinds)
count = len(told())
fly(3.0)
note("it is not said over and over", len(told()) == count == 1, told())

plane.dead = True
time.sleep(6.0)                         # what is on its way still comes
note("then silent, too: what is shown grows older by that",
     5.5 <= old_s() <= 7.0, old_s())

plane.dead = False
plane.down = plane.up = 0.0
fly(8.0, again)
fly(1.0)
note("in time again: said once, and the meter is a meter again",
     len(again()) == 1 and old_s() == 0.0, (again(), old_s()))
afresh()
fly(2.0)
note("and nothing more is asked", not asked() and not told(), len(asked()))

afresh()
plane.down = 3.0
fly(8.0, told)
note("late on the way down alone: said too", len(told()) == 1, texts)
plane.down = 0.0
fly(8.0, again)
fly(1.0)

afresh()
plane.down = plane.up = 3.0
plane.lose_next["TIMESYNC"] = 1000
fly(8.0, told)
note("and if the question is never answered: said all the same",
     len(told()) == 1, texts)
plane.lose_next.clear()
plane.down = plane.up = 0.0
fly(8.0, again)
fly(1.0)

print("")
print("no false alarm")
afresh()
plane.down = plane.up = 1.2
fly(6.0)
note("1.2 s late, as a slow radio can be: nothing is said",
     not told() and not old_s(), texts)
plane.down = plane.up = 0.0
fly(3.0)

afresh()
plane.down = 3.0
fly(0.7)
plane.down = 0.0
fly(5.0)
note("held up for a moment, and all of it at once then: not late",
     not told() and not old_s(), told())

afresh()
plane.down = 2.6
fly(1.2)
plane.down, plane.held_until = 0.0, time.monotonic() + 7.0
fly(11.0)
note("late for a moment, then a fade, and all at once after it: not late",
     not told() and not old_s(), told())

afresh()
plane.clock(back=4.0)
fly(4.0)
note("its clock fell 4 s behind, the data is in time: asked, and not late",
     asked() and not told() and not old_s(), (len(asked()), told()))
afresh()
fly(2.0)
note("once is enough", not asked(), len(asked()))

afresh()
plane.clock(back=4.0)
plane.lose_next["TIMESYNC"] = 1
fly(4.0)
note("the same, with the first question lost: asked again, and not late",
     len(asked()) >= 2 and not told(), (len(asked()), told()))

afresh()
plane.clock()
plane.pace = 0.4
fly(8.0)
note("a simulator at less than half its pace: not late",
     not told() and not old_s(), (len(asked()), told()))

afresh()
plane.clock()
plane.pace = 0.0
fly(8.0)
note("a clock that does not run at all: not late, and nothing is asked",
     not told() and not old_s() and len(asked()) <= 1,
     (len(asked()), told()))
plane.clock()
plane.pace = 1.0

afresh()
plane.clock(back=plane.clock())
fly(4.0)
note("it was switched off and on: not late", not told() and not old_s(),
     told())
link.stop()
link.wait(3000)


class Clock:
    """Seconds that pass at once."""
    now = 1000.0

    def monotonic(self):
        return self.now

    def monotonic_ns(self):
        return int(self.now * 1e9)

    def time(self):
        return self.now


def hours(seconds, drift, late=lambda _s: 0.0, answer=True):
    """By the numbers of the air, second by second: when it is said, and how
    often the aircraft is asked. Its clock is slow by `drift`."""
    if not hasattr(MavlinkLink, "_note_late"):
        return None, None
    link = MavlinkLink("scripted")
    texts, asks = [], []
    link.status_text_update.connect(
        lambda t, _s: texts.append((second, t)), now)
    link.master = plane
    link._said_connected = True
    plane.target_system = plane.target_component = 1
    send, plane.mav.timesync_send = (
        plane.mav.timesync_send, lambda tc1, ts1: asks.append((second, ts1)))
    real, mavlink_link.time = mavlink_link.time, Clock()
    try:
        for second in range(seconds):
            at = mavlink_link.time.now = 1000.0 + second
            link._heard_mono = at
            msg = M.MAVLink_attitude_message(
                int(1000 * (50.0 + (second - late(second)) * (1 - drift))),
                0, 0, 0, 0, 0, 0)
            msg.pack(plane._mouth)
            link._note_boot_clock(msg)
            if asks and asks[-1][0] == second - 1 and answer and not late(
                    second):
                reply = M.MAVLink_timesync_message(1, asks[-1][1])
                reply.pack(plane._mouth)
                link._note_time_answer(reply)
            link._note_late()
    finally:
        mavlink_link.time = real
        plane.mav.timesync_send = send
    return texts, asks


print("")
print("the same, by the numbers of the air")
MavlinkLink.LATE_FOR_S = IN_THE_AIR
texts, asks = hours(3 * 3600, 0.0022)
note("clocks that run apart by 8 s an hour, as in real logs: 3 h, no word",
     texts == [], texts)
note("and a question only now and then", asks and len(asks) <= 20,
     asks and len(asks))
texts, asks = hours(3600, 0.00007)
note("clocks as good as most: an hour, not one question",
     texts == [] and asks == [], (texts, asks and len(asks)))
texts, asks = hours(900, 0.0, late=lambda s: 6.6 if 300 <= s < 600 else 0.0)
note("6.6 s late for five minutes: said within ten seconds, and the end",
     texts and [t for _s, t in texts if "7 s late" in t] and len(texts) == 2
     and 300 <= texts[0][0] <= 310 and 600 <= texts[1][0] <= 602, texts)
note("and the aircraft is not asked every second for five minutes",
     asks and len(asks) <= 70, asks and len(asks))

print("")
print("and the windows")
import ai_helper
import ready

kept = {}
helper = ai_helper.Helper(lambda: kept, kept.__setitem__)
look = {"connected": True, "heard_ago": 0.1, "rates": (4.0, 2.0),
        "adsb": "off", "lat": None, "lon": None, "amsl": None, "last": None}
window = ai_helper.HelperWindow(helper, lambda: dict(look))
meter = {"rx_mps": 40.0, "loss_pct": 0.0, "heard_ago": 0.1}


def shows(**changes):
    """(the AI Helper's word, its colour, the link in "Ready to fly?")"""
    at = time.monotonic()
    for i in range(12):
        helper.quality.add(dict(meter, **changes), at - 11 + i)
    window.refresh()
    check = ready.Check.__new__(ready.Check)
    check.helper, check.known, check._now = helper, look, at
    row = check.link()
    return (window.word.text(), window.word.styleSheet().split()[-1][:7],
            row.state, row.word, row.text)


good = ("Good", ai_helper.HelperWindow.COLOURS[ai_helper.OK], ready.GOOD,
        "Good", "None of the messages was lost.")
note("in time: as before", shows() == shows(old_s=0.0) == good, shows())
late = shows(old_s=6.6)
note("late: not called good, in the AI Helper and in 'Ready to fly?'",
     late == ("Old data", ai_helper.HelperWindow.COLOURS[ai_helper.WARN],
              ready.CARE, "Old data", "What is shown is 7 s old."), late)
note("and good again after it", shows(old_s=0.0) == good, shows())
look["heard_ago"] = 9.0
note("nothing heard is still 'No signal'", shows(old_s=6.6)[0] == "No signal",
     shows(old_s=6.6)[0])

print("")
if fails:
    print("FAILED: %s" % ", ".join(fails))
    sys.exit(1)
print("all passed")
