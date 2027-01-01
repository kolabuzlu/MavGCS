"""Link by distance in the AI Helper: what it remembers, and what it says.

Asked for on 2026-12-31. It must never show a limit that was only worked out,
say of earlier flights what was not so, or count a flight of the simulator,
or of another place, with the real ones from here. And it only reads: nothing
goes to the aircraft for it, and the place is told to nobody.

1. One flight, kilometre by kilometre.
2. What is remembered, and for how long.
3. The words, and "soon weak".
4. The window, and its line in the AI Helper.
5. The real window and a scripted aircraft.
"""

import ast
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.pop("MAVGCS_WATCH_STATE", None)

if time.monotonic() < 1000.0:
    # Apple's Python 3.9 counts from the start of the program, and part 4
    # goes back 150 s from now: that was before its clock began.
    _since_start = time.monotonic
    time.monotonic = lambda: 1000.0 + _since_start()

import urllib.request


def no_network(*_a, **_k):
    raise OSError("no network in this test")


urllib.request.urlopen = no_network

from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication, QPushButton

import ai_helper
import app_paths
import claude_online
import claude_windows
import fpv_view
import main as app_main
import map_view
import mavlink_link
import reach
import reach_windows
from conditions import BAD, CARE, GOOD, NONE
from reach_windows import ReachWindow
from scripted_plane import M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % ascii(detail)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


HOME, AWAY = (40.66, 30.105), (41.10, 29.02)
DEGREE = 111194.93              # metres of latitude
WORSE = (1, 2, 4, 14, 22, 30)   # percent lost, kilometre by kilometre


def facts(metres=0.0, flying=True, ago=0.1, home=HOME, **changes):
    return dict({"heard_ago": ago, "flying": flying, "home": home,
                 "takeoff": 1116.0, "simulated": False,
                 "at": None if metres is None or home is None else
                 (home[0] + metres / DEGREE, home[1])}, **changes)


class Pilot:
    """A meter, what is remembered, and a clock of its own."""

    def __init__(self, kept=None):
        self.kept = {} if kept is None else kept
        self.now = 1000.0
        self.restart()

    def restart(self):
        self.quality = ai_helper.LinkQuality()
        self.reach = reach.Reach(self.quality, lambda: self.kept,
                                 self.kept.__setitem__)
        self.said = []

    def second(self, metres, lost=1.0, ago=0.1, **changes):
        self.now += 1.0
        self.quality.add({"rx_mps": 0 if ago >= 1.0 else 60 * (1 - lost / 100),
                          "loss_pct": 0 if ago >= 1.0 else lost,
                          "heard_ago": ago}, self.now)
        self.reach.second(facts(metres, ago=ago, **changes), self.now)
        self.said.append(self.reach.to_say())

    def fly(self, start, end, lost=WORSE, step=20.0, **changes):
        metres = start
        while metres != end:
            metres = (min(end, metres + step) if end > start
                      else max(end, metres - step))
            self.second(metres, lost[min(len(lost) - 1, int(metres // 1000))]
                        if isinstance(lost, tuple) else lost, **changes)

    def silent(self, seconds, metres, **changes):
        for i in range(seconds):
            self.second(metres, ago=float(i + 1), **changes)

    def land(self, seconds=12, **changes):
        for _ in range(seconds):
            self.second(3.0, flying=False, **changes)

    def trip(self, far, lost=WORSE, **changes):
        self.fly(0.0, far, lost, **changes)
        self.fly(far, 0.0, lost, **changes)
        self.land(**changes)

    def told(self, ago=0.1, connected=True):
        return self.reach.told(connected, ago, self.now)


print("1. one flight")
p = Pilot()
p.fly(0.0, 4500.0)
lost = {km: reach.percent(*f) for km, f in p.reach.flight.by_km().items()}
note("the loss of each kilometre", all(
    abs(lost[km] - WORSE[km]) < 0.3 for km in range(5)) and len(lost) == 5,
     lost)
note("the farthest, and the farthest that was good",
     abs(p.reach.farthest() - 4500.0) < 1.0
     and 2700.0 < p.reach.today("good") < 3200.0,
     (p.reach.farthest(), p.reach.today("good")))
p = Pilot()
p.fly(0.0, 1100.0)
note("a few seconds in a kilometre make no figure",
     sorted(p.reach.flight.by_km()) == [0], p.reach.flight.by_km())
p = Pilot()
p.fly(0.0, 1900.0, 0.0)
p.silent(20, 1900.0)
p.second(2340.0, 0.0)
p.fly(2340.0, 2900.0, 0.0)
lost = {km: reach.percent(*f) for km, f in p.reach.flight.by_km().items()}
note("a silence is spread along the way", lost[0] == 0.0
     and 5.0 < lost[1] < 12.0 and 25.0 < lost[2] < 45.0, lost)
p = Pilot()
p.fly(0.0, 1900.0, 0.0)
p.silent(50, 1900.0)
broken = {km: reach.percent(*f) for km, f in p.reach.flight.by_km().items()}
note("a link that breaks for good, where it was heard last: half a minute "
     "of it", 35.0 < broken[1] < 45.0 and broken[0] == 0.0, broken)
p.silent(200, 1900.0)
long = {km: reach.percent(*f) for km, f in p.reach.flight.by_km().items()}
note("and not more, however long it lasts", long == broken, long)
p.fly(5000.0, 5400.0, 0.0)
after = {km: reach.percent(*f) for km, f in p.reach.flight.by_km().items()}
note("heard again far away: nothing is made up of the way between",
     sorted(after) == [0, 1, 5] and after[5] == 0.0
     and abs(after[1] - broken[1]) < 0.1, after)
p = Pilot()
p.fly(0.0, 700.0, 0.0)
for _ in range(30):
    p.second(None, 0.0)
note("no position, no kilometre", p.told().big == "Not known"
     and p.told().line == "", p.told())
p = Pilot()
p.second(100.0, home=None)
note("no home, no flight", p.reach.flight is None
     and p.told().big == "Home is not known yet", p.told())
p.second(100.0, takeoff=None)
note("a home of the link before is none", p.reach.flight is None)
p.fly(100.0, 1500.0)
note("told in the air: it begins there", p.reach.flight is not None
     and p.told().big == "Good here", p.told())
p = Pilot()
p.fly(0.0, 1500.0, 0.0)
for _ in range(3):
    p.silent(3, 1500.0)
    p.second(1500.0, 0.0)
note("a break of a few seconds: it is still known where it is",
     p.told(3.0).big != "Not known", p.told(3.0))

print("")
print("2. what is remembered")
p = Pilot()
p.trip(4500.0)
kept = p.kept[p.reach.KEY]
note("kept when it has landed", len(kept) == 1
     and len(kept[0]["flights"]) == 1 and p.reach.remembered() == (1, False),
     kept)
note("the place only roughly, and no track",
     round(kept[0]["lat"], 2) == kept[0]["lat"] == 40.66
     and round(kept[0]["lon"], 2) == kept[0]["lon"] != HOME[1]
     and set(kept[0]) == {"lat", "lon", "simulated", "far", "flights"}
     and set(kept[0]["flights"][0]) == {"day", "good", "far", "km"}, kept)
note("the settings file can hold it", json.loads(json.dumps(p.kept))
     == p.kept and len(json.dumps(kept)) < 400, len(json.dumps(kept)))
before = p.reach.before()
p.restart()
p.land(3)
note("read again when MavGCS is started again", {
    k: round(b.lost) for k, b in p.reach.before().items()}
     == {k: round(b.lost) for k, b in before.items()}
     and p.reach.remembered() == (1, False), p.reach.before())
p.land(30)
note("standing there keeps nothing", len(p.kept[p.reach.KEY][0]["flights"])
     == 1)
p.trip(2500.0)
p.trip(1500.0)
note("each flight once", p.reach.remembered() == (3, False))
p.trip(3500.0, home=(HOME[0] + 0.004, HOME[1]))
note("400 m beside it is the same place", p.reach.remembered() == (4, False))
p.land(3, home=AWAY)
note("another place: nothing is known there", p.reach.remembered()
     == (0, False) and p.reach.before() == {}, p.reach.before())
p.trip(1500.0, home=AWAY)
note("each has its own", [len(q["flights"]) for q in p.kept[p.reach.KEY]]
     == [1, 4], [len(q["flights"]) for q in p.kept[p.reach.KEY]])
p.reach.link_closed()
p.trip(5500.0, 20.0, simulated=True)
note("the simulator's are kept apart", p.reach.remembered() == (1, True)
     and len(p.kept[p.reach.KEY]) == 3)
p.reach.link_closed()
p.land(1)
note("connected again: the flight before may have been another plane's",
     p.reach.flight is None)
p.land(3)
note("and the real ones are as before", p.reach.remembered() == (4, False)
     and round(p.reach.before()[0].lost) == 1, p.reach.before())

p = Pilot()
p.trip(5500.0)
for _ in range(14):
    p.trip(1500.0, 3.0)
known = p.reach.before()
note("ten flights near the field do not push out the one that went far",
     round(known[5].lost) == 30 and known[5].flights == 1, known)
note("of each kilometre the last ten", known[0].flights == 10
     and round(known[0].lost) == 3
     and p.reach.remembered() == (11, False), (known[0],
                                               p.reach.remembered()))
p = Pilot()
for i in range(25):
    p.trip(700.0, home=(10.0 + i, 20.0))
note("twenty places at most, the last ones", len(p.kept[p.reach.KEY]) == 20
     and p.kept[p.reach.KEY][0]["lat"] == 34.0
     and p.kept[p.reach.KEY][-1]["lat"] == 15.0)

p = Pilot()
p.fly(0.0, 2500.0)
p.reach.link_closed()
note("closed in flight: kept so far",
     len(p.kept[p.reach.KEY][0]["flights"]) == 1)
p.now += 60.0
p.fly(2500.0, 0.0)
note("connected again it is the same flight", p.reach.remembered()
     == (0, False) and p.reach.before() == {}, p.reach.remembered())
p.land()
note("and one in the end", p.reach.remembered() == (1, False)
     and sorted(p.reach.before()) == [0, 1, 2], p.reach.before())
p.fly(0.0, 1500.0)
p.reach.link_closed()
p.now += 2 * 3600.0
p.fly(1500.0, 0.0)
note("two hours later it is another one", p.reach.remembered()
     == (2, False), p.reach.remembered())
p = Pilot()
p.fly(0.0, 1500.0)
p.fly(1500.0, 2500.0, home=HOME)
far = facts(2500.0)["at"]
for _ in range(20):
    p.second(None, home=AWAY, at=far)
note("home moved far away in flight: the radio still stands where it was",
     abs(p.reach.metres - 2500.0) < 1.0 and p.reach.flight.home == HOME)
p.fly(2500.0, 0.0)
p.land()
note("and it is one flight", len(p.kept[p.reach.KEY]) == 1
     and p.reach.remembered() == (1, False), p.kept)
p.fly(0.0, 1500.0)
p.reach.link_closed()
for _ in range(4):
    p.second(None, takeoff=None, at=(AWAY[0] + 0.02, AWAY[1]))
note("connected in the air: until home is told it belongs to no flight",
     p.reach.metres is None and p.reach.flight.far < 1501.0
     and p.told().big == "Not known", p.told())
p.fly(1500.0, 2500.0, home=AWAY)
note("another plane, far away: another flight", p.reach.flight.home == AWAY
     and sorted(p.reach.flight.by_km()) == [1, 2]
     and len(p.kept[p.reach.KEY]) == 1, p.reach.flight.by_km())
p = Pilot()
p.fly(0.0, 1500.0, 30.0)
p.reach.link_closed()
p.second(500.0, 0.0, simulated=True)
p.fly(500.0, 2500.0, 0.0, simulated=True)
p.land(simulated=True)
note("a real flight and one of the simulator are never one",
     [(q["simulated"], len(q["flights"])) for q in p.kept[p.reach.KEY]]
     == [(True, 1), (False, 1)] and p.reach.before()[0].lost == 0.0,
     p.kept)

p = Pilot()
p.trip(4500.0)
p.trip(1500.0, home=AWAY)
p.reach.forget()
note("Forget them: those of this place only",
     [q["lat"] for q in p.kept[p.reach.KEY]] == [40.66]
     and p.reach.remembered() == (0, False), p.kept)
p.land(30, home=AWAY)
note("and they do not come back", len(p.kept[p.reach.KEY]) == 1)
p.fly(0.0, 1500.0, home=AWAY)
p.reach.forget()
p.fly(1500.0, 0.0, home=AWAY)
p.land(home=AWAY)
note("pressed in flight, that flight is kept", p.reach.remembered()
     == (1, False), p.reach.remembered())

whole = json.loads(json.dumps(p.kept[p.reach.KEY]))
for bad in ("x", 7, None, {}, [7], [{}], [{"lat": 1}],
            [{"lat": "1", "lon": 2, "flights": []}],
            [{"lat": float("nan"), "lon": 2, "flights": []}],
            [{"lat": 10 ** 400, "lon": 2, "flights": []}],
            [{"lat": 1, "lon": 2, "flights": 5}],
            [{"lat": 1, "lon": 2, "flights": [{"day": "", "km": "0:1"}]}],
            [{"lat": 1, "lon": 2, "flights": [{"day": "", "km": "-1:1/1"}]}],
            [{"lat": 1, "lon": 2, "flights": [{"day": "", "km": "a:b/c"}]}]):
    p = Pilot({"link_by_distance": bad})
    empty = p.reach.places
    p = Pilot({"link_by_distance": (bad if isinstance(bad, list) else [bad])
               + whole})
    note("a damaged entry harms no other: %.40r" % (bad,), empty == []
         and len(p.reach.places) == len(whole), (empty, p.reach.places))


def broken_file():
    raise ValueError("the settings file")


note("nor does a file that cannot be read", reach.Reach(
    ai_helper.LinkQuality(), broken_file).places == [])

print("")
print("3. the words")
p = Pilot()
p.land(4)
note("on the ground, nothing known", p.told()[:2] == (NONE, "On the ground")
     and p.told().small == "Nothing is known yet from earlier flights."
     and p.told().line == "", p.told())
p.fly(0.0, 1400.0)
note("the first flight says that nothing is known", p.told() == (
    GOOD, "Good here", "You are at 1.4 km. Nothing is known yet from farther "
    "out: this is the first flight remembered from here.",
    "1.4 km now. Farther out is not known yet.", NONE), p.told())
p.fly(1400.0, 5800.0)
note("weak: how much, and how far it was good", p.told().big == "Weak here"
     and p.told().small.startswith("You are at 5.8 km and 30 % is lost. It "
                                   "was good up to 2.")
     and p.told().line.startswith("5.8 km now, good up to 2."), p.told())
note("never soon weak without a flight before", not any(p.said), p.said)
p.fly(5800.0, 0.0)
p.land()
note("landed: that flight counts now", p.told().small == "On your last flight "
     "from here it was weak from 3 km on." and p.told().line
     == "Weak from 3 km before.", p.told())
for _ in range(4):
    p.trip(5800.0)
p.said = []
p.fly(0.0, 1400.0)
note("good, and where it was weak", p.told() == (
    GOOD, "Good here", "You are at 1.4 km. On your last 5 flights from here "
    "it was weak from 3 km on.", "1.4 km now, weak from 3 km before.", NONE),
     p.told())
note("nothing is said yet", not any(p.said))
p.fly(1400.0, 2700.0)
note("soon weak", p.told() == (
    CARE, "Soon weak", "You are at 2.7 km. On your last 5 flights from here "
    "it was weak from 3 km on.",
    "Soon weak: 2.7 km now, weak from 3 km before.", CARE), p.told())
note("said once", [s for s in p.said if s] == ["Link soon weak."])
p.fly(2700.0, 2350.0)
note("a little back it still stands", p.told().big == "Soon weak", p.told())
p.fly(2350.0, 2200.0)
note("farther back it does not", p.told().big == "Good here", p.told())
p.fly(2200.0, 2900.0)
p.fly(2900.0, 3500.0)
note("there it is weak", p.told().big == "Weak here", p.told())
p.fly(3500.0, 2600.0)
note("on the way back it is not soon weak", p.told().big in (
    "Good here", "Fair here"), p.told())
p.fly(2600.0, 1500.0)
p.fly(1500.0, 2700.0)
note("out again after that it is", p.told().big == "Soon weak", p.told())
note("and is not said a second time", len([s for s in p.said if s]) == 1)
p.fly(2700.0, 3400.0)
p.silent(8, 3400.0)
note("no signal: where it was heard last", p.told(8.0) == (
    BAD, "No signal", "Last heard 3.4 km from home. On your last 5 flights "
    "from here it was weak from 3 km on.", "Last heard 3.4 km from home.",
    CARE), p.told(8.0))
p.fly(3400.0, 0.0)
p.land()
p.fly(0.0, 2700.0)
note("the next flight says it again", len([s for s in p.said if s]) == 2)
p.reach.link_closed()
note("not connected", p.told(None, False)[:3] == (
    NONE, "Connect to the plane first", "Below is your last flight.")
     and p.told(None, False).line == "", p.told(None, False))
note("connected, and nothing heard", p.told(None).big
     == "Waiting for the plane")

p = Pilot()
for far in (2500.0, 2500.0, 4500.0):
    p.trip(far, 1.0)
p.fly(0.0, 1500.0)
note("only some of them went so far, and it was not weak", p.told().small
     == "You are at 1.5 km. On an earlier flight from here it was not weak up "
     "to 4.5 km." and p.told().line
     == "1.5 km now, not weak before up to 4.5 km.", p.told())
p.fly(1500.0, 5200.0, 0.0)
note("farther than ever", p.told().small == "You are at 5.2 km. Nothing is "
     "known yet from farther out.", p.told())
p = Pilot()
p.trip(4500.0, 1.0)
p.trip(4500.0, 1.0)
p.trip(4500.0, 60.0)
p.fly(0.0, 700.0, 0.0)
note("one bad flight among good ones is not said of all of them",
     "On average, your flights from here were weak all the way."
     in p.told().small and p.told().line
     == "0.7 km now, weak all the way before.", p.told())
p = Pilot()
p.trip(5900.0, (1, 14, 1, 1, 14, 14))
p.fly(0.0, 700.0, 0.0)
note("weak in between", p.told().small == "You are at 0.7 km. On your last "
     "flight from here it was weak between 1 and 2 km."
     and p.told().big == "Soon weak", p.told())
p.fly(700.0, 3700.0, 0.0)
note("and again farther out", p.told().big == "Soon weak"
     and p.told().line == "Soon weak: 3.7 km now, weak from 4 km before.",
     p.told())
p = Pilot()
p.trip(5900.0, (1, 14, 7, 14, 14, 14))
p.fly(0.0, 700.0, 0.0)
note("a kilometre that was only fair is not called weak", p.told().small
     == "You are at 0.7 km. On your last flight from here it was weak between "
     "1 and 2 km.", p.told())
p.fly(700.0, 2300.0, 0.0)
note("and the next stretch begins after it", p.told().small
     == "You are at 2.3 km. On your last flight from here it was weak from "
     "3 km on.", p.told())
p = Pilot()
p.trip(5900.0, (1, 14, 1, 1, 1, 1))
p.fly(0.0, 2700.0, 0.0)
note("past the weak part: only from here on it was not", p.told().small
     == "You are at 2.7 km. On your last flight from here it was not weak "
     "from 2 km up to 5.9 km." and p.told().line
     == "2.7 km now, not weak before from 2 km up to 5.9 km.", p.told())
p = Pilot()
p.trip(5900.0, (1, 30, 1, 1, 1, 1))
for _ in range(4):
    p.trip(2900.0, 1.0)
p.fly(0.0, 700.0, 0.0)
note("the one that got there was weak on its way: not said of it",
     p.told().small == "You are at 0.7 km. On average, your flights from here "
     "were not weak up to 5.9 km.", p.told())
p = Pilot()
p.trip(3500.0, (20, 20, 20, 20))
p.fly(0.0, 500.0, 1.0)
note("weak from the start is not soon", p.told().big == "Good here"
     and not any(p.said), p.told())
p = Pilot()
p.fly(0.0, 2000.0, 1.0)
p.fly(2000.0, 700.0, 20.0)
note("weak nearer than it was good: no such sentence", p.told().small
     == "You are at 0.7 km and 20 % is lost." and p.told().line
     == "0.7 km now. Farther out is not known yet.", p.told())
p = Pilot()
p.fly(0.0, 1500.0, 1.0)
for lost in [1.0] * 15 + [20.0] * 9:
    p.second(1490.0, lost)
note("nor when it was good up to right here", "good up to"
     not in p.told().small + p.told().line, p.told())
p = Pilot()
p.trip(4500.0)
p.fly(0.0, 700.0, 30.0)
note("weak where it never was: what is known of before", p.told().small
     == "You are at 0.7 km and 30 % is lost. On your last flight from here it "
     "was weak from 3 km on." and p.told().line
     == "0.7 km now, weak from 3 km before.", p.told())
p = Pilot()
p.trip(18500.0, tuple([1] * 12 + [15] * 7), step=60.0)
p.fly(0.0, 13500.0, 1.0, step=60.0)
table = p.reach.table()
note("far flights: rows of two kilometres", len(table) == 10
     and table[6][:2] == (12, 14) and table[6][4]
     and round(table[6][3]) == 15 and table[8][2] is None, table)

print("")
print("4. the window")
app = QApplication.instance() or QApplication([])


def spin(seconds, done=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.005)
    return done()


class Mouth:
    problem = ""
    said = []

    def say(self, text):
        self.said.append(text)

    def shut(self):
        pass


class Pocket:
    lasting, where = True, "a pocket"

    def read(self):
        return ""


def pressed(window, text):
    return next(b for b in window.findChildren(QPushButton)
                if b.text() == text)


def helped(p):
    """The AI Helper with what this pilot has flown."""
    helper = ai_helper.Helper(lambda: p.kept, p.kept.__setitem__)
    helper.quality = p.quality
    helper.reach = p.reach
    known = {"connected": True, "heard_ago": 0.1, "rates": (4.0, 2.0, False),
             "adsb": "off", "lat": HOME[0], "lon": HOME[1], "amsl": 1116.0,
             "last": HOME, "check": lambda: dict(
                 armed=True, home=HOME, drawn=0, sent=0, unconfirmed=False,
                 other_link=False, moved=0, changed=0, outside=0,
                 legs_outside=0, lowest=None, ground_known=False, fence="off",
                 fence_known=True, shapes=None, in_fence=None)}
    window = ai_helper.HelperWindow(
        helper, lambda: known, None,
        claude_online.Claude(lambda: p.kept, p.kept.__setitem__, Pocket()),
        Mouth(), app_main.NumberBox)
    window.show()
    spin(0.1)
    return helper, known, window


def places(window):
    return [(type(b).__name__, b.mapTo(window, b.rect().topLeft()).toTuple(),
             b.size().toTuple())
            for b in window.findChildren(claude_windows.QFrame)
            if b.objectName() == "panel"]


p = Pilot()
for _ in range(5):
    p.trip(5800.0)
p.now = time.monotonic() - 150.0
p.fly(0.0, 2700.0)
p.now = time.monotonic()
helper, known, window = helped(p)
line = window.reach.line
now = p.quality._seen[-1][0]
window.reach.refresh(now)
note("the line in the AI Helper", line.text()
     == "Soon weak: 2.7 km now, weak from 3 km before."
     and claude_windows.AMBER in line.styleSheet(), line.text())
stood = places(window)
room = window.advice.parentWidget()
note("its room is as high as the advice alone was, and three lines of that, "
     "the longest, leave place for it", room.minimumHeight() == 72
     and 3 * window.advice.fontMetrics().lineSpacing() + 2
     + line.sizeHint().height() <= 72,
     (window.advice.fontMetrics().lineSpacing(), line.sizeHint().height()))
window.reach.line.setText("")
window.advice.setText("Nothing to suggest.")
spin(0.1)
note("and without it all stands where it stood", places(window) == stood)
note("the size is as before", window.width() == 440
     and window.height() <= 750, window.size().toTuple())
button = pressed(window, "By distance...")
note("the button is at the right end of the row",
     button.mapTo(window, button.rect().center()).y()
     == window.normal_btn.mapTo(
         window, window.normal_btn.rect().center()).y()
     and button.x() > window.normal_btn.geometry().right(),
     (button.geometry().getRect(), window.normal_btn.geometry().getRect()))
button.click()
spin(0.2)
shown = window.conditions._windows[ReachWindow]
shown.draw(now)
note("the top", (shown.big.text(), shown.small.text())
     == ("Soon weak", "You are at 2.7 km. On your last 5 flights from here it "
         "was weak from 3 km on."), shown.small.text())
rows = [r for r in shown.rows if r.isVisible()]
note("six rows, this flight and those before", [
    (r.name.text(), r.now.text(), r.before.text()) for r in rows] == [
        ("0\u20131 km", "1 %", "1 %"), ("1\u20132 km", "2 %", "2 %"),
        ("2\u20133 km", "4 % here", "4 %"),
        ("3\u20134 km", "\u2013", "14 %"), ("4\u20135 km", "\u2013", "22 %"),
        ("5\u20136 km", "\u2013", "30 %")],
     [(r.name.text(), r.now.text(), r.before.text()) for r in rows])
note("the one it is in stands out", ["bold" in r.name.styleSheet()
                                     for r in rows]
     == [False, False, True, False, False, False])
note("weak ones in orange", [reach_windows.COLOURS[CARE]
                             in r.before.styleSheet() for r in rows]
     == [False] * 3 + [True] * 3)
note("the farthest", [v.text() for v in shown.farthest][1] == "5.8 km"
     and shown.kept.text() == "5 flights from this place.",
     [v.text() for v in shown.farthest])
high = shown.height()
shown.small.setText("You are at 2.7 km.")
spin(0.1)
note("nothing jumps with a shorter sentence", shown.height() == high)
note("it is as wide as the other windows", shown.width() == 440)
note("not rounded up to a limit", [
    reach_windows.Row._percent(v) for v in (None, 0.0, 0.8, 4.9, 9.9, 13.6)]
     == ["\u2013", "0 %", "<1 %", "4 %", "9 %", "14 %"])
note("it asks nothing of the aircraft", helper.watch.wanted
     is window.isVisible() or not shown.READS)
forget = pressed(shown, "Forget them")
forget.click()
note("Forget them takes two presses", shown.forget_btn.text() == "Press again"
     and p.reach.remembered() == (5, False), shown.forget_btn.text())
shown._sure_until = 0.0
shown.draw(now)
note("too late is not the second one", forget.text() == "Forget them")
forget.click()
forget.click()
note("then they are gone", p.reach.remembered() == (0, False)
     and p.kept["link_by_distance"] == []
     and not forget.isEnabled() and shown.kept.text()
     == "Nothing yet. This flight is kept when it ends."
     and forget.text() == "Forget them", shown.kept.text())
shown.draw(now)
note("the white marks as well", shown.key.text() == "Bar: this flight."
     and all(r.bar.before is None for r in shown.rows))
known["connected"], known["heard_ago"] = False, None
shown.draw(now)
window.reach.refresh(now)
note("not connected", shown.big.text() == "Connect to the plane first"
     and line.text() == "")
known["connected"], known["heard_ago"] = True, 0.1


def breaks(*_a):
    raise ZeroDivisionError("on purpose")


held, sys.stderr = sys.stderr, open(os.devnull, "w")
p.reach.table = breaks
shown.draw(now)
note("a fault is told, and no figure stands there", shown.big.text()
     == "MavGCS had a fault here" and not shown.lost.isVisible()
     and not forget.isEnabled(), shown.big.text())
del p.reach.table
helper.reach.second = breaks
helper.watch.say = True
helper.watch.to_say = lambda _now: "Battery at half."
helper.watch.look = lambda *_a: None
answer = helper.on_facts(lambda: facts(10.0))
sys.stderr = held
note("and it does not hold back what the battery has to say",
     answer[1] == "Battery at half." and "ZeroDivisionError" in helper.fault,
     (answer, helper.fault))
window.reach.refresh(now)
shown.draw(now)
note("the fault is told in both places", shown.big.text()
     == "The helper had a fault" and line.text() == "", shown.big.text())
window.shut()

helper = ai_helper.Helper(lambda: {}, lambda *_a: None)
helper.watch.look = lambda *_a: None
helper.reach.second = lambda *_a: None
helper.reach.soon = True
helper.watch.to_say = lambda _now: ""
helper.watch.say = False
note("nothing is said while warnings are not to be said",
     helper.on_facts(dict)[1] == "" and not helper.reach._said)
helper.watch.say = True
helper.watch.to_say = lambda _now: "Turn back now."
note("a warning of the battery goes first", helper.on_facts(dict)[1]
     == "Turn back now." and not helper.reach._said)
helper.watch.to_say = lambda _now: ""
note("then this one", helper.on_facts(dict)[1] == "Link soon weak.")
note("once", helper.on_facts(dict)[1] == "")

print("")
print("5. the real window and a scripted aircraft")
settings = {"say_warnings": True}
app_paths.load_settings = app_main.load_settings = lambda: dict(settings)
app_paths.save_setting = app_main.save_setting = settings.__setitem__
claude_online.KeyStore = Pocket
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: None
app_main.Voice = Mouth
reach.Reach.LANDED_S = 2.0
w = app_main.MainWindow("udp:127.0.0.1:14999")
helper = w._helper
counted = helper.quality.add
# The meter counts bytes on a wire, and here is none.
helper.quality.add = lambda stats, now: counted(
    dict(stats, rx_mps=40, loss_pct=1.0), now)


def join(**params):
    made = Plane(BATT_CAPACITY=4000.0, **params)
    made.armed = True
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: made
    w.on_connect_requested("tcp:127.0.0.1:1")
    made.say(M.MAVLink_home_position_message(
        int(HOME[0] * 1e7), int(HOME[1] * 1e7), 1116000, 0, 0, 0,
        [1, 0, 0, 0], 0, 0, 0))
    return made


def stay(seconds, metres, done=lambda: False, armed=True, speed=20.0):
    """There for so long: a flight is as long as its seconds are."""
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        plane.report(armed=armed)
        lat = HOME[0] + metres / DEGREE
        height = 100000 if armed else 0
        plane.say(M.MAVLink_global_position_int_message(
            1000, int(lat * 1e7), int(HOME[1] * 1e7), 1116000 + height,
            height, int(speed * 100), 0, 0, 0))
        plane.say(M.MAVLink_gps_raw_int_message(
            1000, 3, int(lat * 1e7), int(HOME[1] * 1e7), 1116000, 80, 120,
            int(speed * 100), 0, 14))
        plane.say(M.MAVLink_vfr_hud_message(
            speed, speed, 0, 50, 1116.0 + height / 1000.0, 0.0))
        spin(0.25)
        if w._helper_window is not None:
            w._helper_window.refresh()
    return done()


known = reach.Reach(ai_helper.LinkQuality(), None, settings.__setitem__)
known.home = HOME
known.places = known._read([{
    "lat": 40.66, "lon": 30.1, "far": 5600, "flights": [
        {"day": "2026-12-30", "good": 2900, "far": 5600,
         "km": "0:900/9 1:900/18 2:900/30 3:800/130 4:700/200 5:300/120"}]}])
known._write()
helper.reach.places = known._read(settings[known.KEY])
plane = join()
w.connection_panel.helper_btn.click()
stay(9.0, 2700.0, lambda: helper.reach.flight is not None
     and helper.reach.soon)
before = len(plane.heard)
pressed(w._helper_window, "By distance...").click()
shown = w._helper_window.conditions._windows[ReachWindow]
stay(13.0, 2700.0)
note("in the air, near where it was weak before", shown.big.text()
     == "Soon weak" and w._helper_window.reach.line.text()
     == "Soon weak: 2.7 km now, weak from 3 km before.",
     (shown.big.text(), shown.small.text(),
      w._helper_window.reach.line.text(), helper.fault))
note("said aloud, once", Mouth.said.count("Link soon weak.") == 1, Mouth.said)
heard = plane.heard[before:]
note("for the open window nothing goes to the aircraft but what went before",
     {m.get_type() for m in heard} <= {
         "PARAM_REQUEST_READ", "HEARTBEAT", "TIMESYNC"},
     [m.to_dict() for m in heard if m.get_type() != "HEARTBEAT"][:9])
sent = claude_online.what_happened(
    helper.flight, helper.log.orders, w._helper_look(), time.monotonic())
report = claude_online.flight_report(
    helper.flight, helper.log.orders, w._helper_look(), time.monotonic())
opinion = claude_online.opinion(
    helper.flight, helper.log.orders, w._helper_look(), time.monotonic(),
    helper.watch.told(time.monotonic()))
texts = " ".join(map(str, (sent, report, opinion)))
note("Claude is told neither the place nor what is remembered",
     len(texts) > 500 and "40.6" not in texts and "30.1" not in texts
     and "link_by_distance" not in texts and "weak from" not in texts)
note("not of the simulator", not w.link.simulated()
     and not helper.reach.flight.simulated)
count = len(settings[known.KEY][0]["flights"])
stay(8.0, 3.0, lambda: len(settings[known.KEY][0]["flights"]) > count,
     armed=False, speed=0.0)
flights = settings[known.KEY][0]["flights"]
note("landed: it is kept", len(flights) == 2
     and flights[0]["km"].startswith("2:") and flights[0]["far"] > 2600,
     flights)
stay(1.5, 3.0, armed=False, speed=0.0)
note("and the window says so", shown.kept.text()
     == "2 flights from this place." and shown.big.text() == "On the ground",
     (shown.kept.text(), shown.big.text()))
w.on_disconnect_requested()
spin(0.5)
w._helper_window.refresh()
note("disconnected", w._helper_window.reach.line.text() == "")

plane = join(SIM_SPEEDUP=1.0)
stay(6.0, 1500.0, lambda: w.link.simulated())
stay(13.0, 1500.0)
note("the simulator is known as one", w.link.simulated()
     and helper.reach.flight.simulated and helper.reach.remembered()
     == (0, True), helper.reach.remembered())
note("without a fault", helper.fault == ""
     and not w._helper_window.reach._failed, helper.fault)
w.close()
note("MavGCS closed in flight: kept as well, and apart",
     [(q["simulated"], len(q["flights"])) for q in settings[known.KEY]]
     == [(True, 1), (False, 2)], settings[known.KEY])


def imports(name):
    with open(os.path.join(ROOT, name + ".py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    return ({a.name.split(".")[0] for n in ast.walk(tree)
             if isinstance(n, ast.Import) for a in n.names}
            | {n.module.split(".")[0] for n in ast.walk(tree)
               if isinstance(n, ast.ImportFrom)})


note("neither file knows a way to the aircraft, or to the internet",
     imports("reach") == {"math", "time", "collections", "conditions"}
     and imports("reach_windows") == {
         "time", "traceback", "PySide6", "claude_windows", "conditions",
         "conditions_windows", "reach"},
     [sorted(imports(n)) for n in ("reach", "reach_windows")])

print("")
print("FAILED: %s" % fails if fails else "all passed")
sys.stdout.flush()
if sys.platform == "win32":
    # As in test_conditions: a crash of the browser after "all passed".
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(
        ctypes.c_void_p(-1), 1 if fails else 0)
os._exit(1 if fails else 0)
