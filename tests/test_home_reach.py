"""Home Reach on the map and the AI Helper's battery window: one calculation.

Asked for on 2026-12-31: "They both must point to similar calculation." The
gauge counted with the current of the last 30 seconds, so a climb made home
look far and a descent made it look near; and it knew nothing of the reserve.
Now both show the same mAh and never say different things.

A small model of an aircraft flies here, a second at a time and with a clock
that is moved by hand, past the real main window.

1. A flight like the one it was asked for: up, away, and home in time.
2. The next flight: what a climb and a descent make of it.
3. What the pilot types, and what the aircraft itself says.
4. Silence, a fault in the helper, Disconnect.
5. All sorts of figures: never two different stories.
"""

import json
import os
import random
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.pop("MAVGCS_WATCH_STATE", None)

import urllib.request


def no_network(*_a, **_k):
    raise OSError("no network in this test")


urllib.request.urlopen = no_network

from PySide6.QtWidgets import QApplication

import ai_helper
import app_paths
import claude_online as online
import conditions
import conditions_windows as windows
import fpv_view
import main as app_main
import map_view
from conditions import BAD, CARE, GOOD, NONE

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % ascii(detail)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


def near(a, b, by):
    return a is not None and abs(a - b) <= by


class Clock:
    """time, with a hand to move it."""
    now = 1000.0

    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self):
        return self.now


class Pocket:
    """In place of the system's own store of keys."""

    def __getattr__(self, _name):
        return lambda *_a, **_k: ""


clock = Clock()
app_main.time = ai_helper.time = clock
settings, page = {}, []
app_paths.load_settings = app_main.load_settings = lambda: dict(settings)
app_paths.save_setting = app_main.save_setting = settings.__setitem__
online.KeyStore = Pocket
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: page.append(script)
app = QApplication.instance() or QApplication(sys.argv)
w = app_main.MainWindow("udp:127.0.0.1:14999")
w._rh_timer.stop()                  # its second is done by hand here
helper, watch = w._helper, w._helper.watch
SAYS = {GOOD: "OK", CARE: "RETURN HOME", BAD: "NO"}


class Flight:
    """An aircraft that makes 21 m/s, level with 11 A, and what the main
    window hears of it."""

    def __init__(self, used=0.0, capacity=4000.0, low=0.0, dist=0.0,
                 height=0.0, wind=(0.0, 0.0), level=11.0, speed=21.0):
        self.used, self.capacity, self.low = used, capacity, low
        self.dist, self.height, self.wind = dist, height, wind
        self.level, self.speed, self.flying = level, speed, True
        self.out, self.up, self.heard, self.motor = 1, 0.0, True, True
        self.state, self.battery, self.windy = 1, True, False
        self.seen = []
        if w._was_connected:
            leave()
        w._was_connected = True
        w.link = types.SimpleNamespace(
            heard_ago=lambda: 0.1 if self.heard else 30.0, restarts=0,
            mission_over=False, simulated=lambda: False,
            ask_settings=lambda _names: None)
        w.on_battery_limits(capacity, low)
        w._home_pos = (40.0, 30.0)

    def amps(self):
        return (0.0 if not self.motor else
                20.0 if self.up > 0 else 2.0 if self.up < 0 else self.level)

    def second(self):
        """One more of them, and what the gauge and the window say then."""
        clock.now += 1.0
        bearing = 180.0 if self.out >= 0 else 0.0
        over = conditions.ground_speed(self.speed, self.wind[0], self.wind[1],
                                       bearing) or 0.0
        if self.flying:
            self.dist = max(0.0, self.dist + self.out * over)
            self.height = max(0.0, self.height + self.up)
            self.used += self.amps() / 3.6
        if self.heard:
            w.on_flying(self.flying)
            watch.on_beat(clock.now)
            if self.battery:
                w.on_battery_power(self.amps(), self.used)
                w._on_helper_power(self.amps(), self.used)
                w.on_battery_state(self.state)
                w._on_helper_battery(self.state)
                w._battery_pct = "%d" % (100 - 100 * self.used
                                         / self.capacity)
            w.on_vfr(self.speed if self.flying else 0.0, over, 0.0)
            w.on_wind(self.wind[0], self.wind[1])
            w._on_helper_wind(self.wind[0], self.wind[1])
            w.on_home_distance(self.dist)
            w.on_home_bearing(0.0)
            at = (40.0 - self.dist / 111195.0, 30.0)
            w._placed = True
            w._last_fix = {"lat": at[0], "lon": at[1], "at": time.time()}
            w._tell_helper("on_reading", "height", self.height)
            w._tell_helper("on_reading", "speed", over)
        w._helper_second()
        w._push_return_home()
        self.seen.append(self.both())
        return self.seen[-1]

    def both(self):
        r = watch.battery(clock.now)
        own.draw(clock.now)
        return types.SimpleNamespace(gauge=gauge(), r=r,
                                     says=own.way_says.text())

    def go(self, seconds, done=lambda now: False):
        for _ in range(seconds):
            if done(self.second()):
                return True
        return False


def gauge():
    """[colour, word, mAh, per cent] as they went to the map."""
    last = [s for s in page if s.startswith("setReturnHome")][-1]
    del page[:-50]
    return json.loads("[" + last[last.index("(") + 1:last.rindex(")")] + "]")


def leave():
    w.link = None
    w._reset_vehicle_state()
    w._clear_link_line()
    w._was_connected = False


def differ(seen):
    """Where the two do not say the same."""
    out = []
    for s in seen:
        g, r = s.gauge, s.r
        if not r.flying or r.state == NONE or r.there is None:
            continue
        word = "LAND" if r.near and r.state != GOOD else SAYS[r.state]
        if g[1] == "--" and r.near:
            continue                # at home the gauge has nothing to say
        # (At home the window has a sentence without them.)
        if g[1] != word or (not r.near and r.home_s and g[2] not in s.says):
            out.append((g, r.word, s.says[:120]))
    return out


w.connection_panel.helper_btn.click()
w._helper_window.conditions.open(windows.BatteryWindow)
own = w._helper_window.conditions._windows[windows.BatteryWindow]

print("")
print("1. a flight like the one it was asked for")
plane = Flight()
plane.up = 6.4
plane.go(30)
first = plane.second()
note("nothing is known of its current yet: only a rough figure, and why",
     "Only a rough figure while it is climbing" in first.says, first.says)
plane.go(80)
climb = plane.seen[-1]
note("so far both count with the current of the climb", near(
    climb.r.needs, plane.dist / 21.0 * 20.0 / 3.6, 1.0), climb.r.needs)
plane.up = 0.0
plane.go(60)
level = plane.seen[-1]
note("flying level: with that current, and nothing rough", near(
    level.r.needs, plane.dist / 21.0 * 11.0 / 3.6, 1.0)
    and "rough" not in level.says, (level.r.needs, level.says))
note("the same mAh on the map and in the window, letter by letter",
     level.gauge[2] == "%.0f of %.0f mAh" % (level.r.needs, level.r.have)
     and level.gauge[2] in level.says, level.gauge)
note("it is sent away until it is told to turn back", plane.go(
    1500, lambda s: s.r.word == "Turn back") and plane.seen[-1].gauge[:2]
    == ["marginal", "RETURN HOME"], plane.seen[-1].gauge)
soon = next(i for i, s in enumerate(plane.seen)
            if s.r.word == "Turn back soon")
note("two minutes before that both said so", near(
    len(plane.seen) - soon, 120, 5) and plane.seen[soon].gauge[1]
    == "RETURN HOME" and plane.seen[soon - 1].gauge[1] == "OK",
    len(plane.seen) - soon)
told = plane.seen[soon].r.within
plane.out = -1
plane.go(2000, lambda s: plane.dist < 30.0)
left = 100.0 - plane.used / 40.0
note("and it comes home with the reserve of 20 %", 19.0 <= left <= 21.5, left)
note("in all that time never two different stories",
     differ(plane.seen) == [], differ(plane.seen)[:3])
plane.flying = False
plane.go(8)
note("on the ground: no word, and what is left in both", plane.seen[-1].gauge[
    :3] == ["unknown", "--", "-- of %.0f mAh" % (4000 - plane.used)],
    plane.seen[-1].gauge)
note("the current of level flight is kept for the next one, not that of the "
     "whole flight", near(settings["battery_amps"], 11.0, 0.05)
     and settings["battery_amps_of"] == 4000.0
     and settings["battery_amps_typed"] is False, settings)

plane = Flight(used=800.0, dist=4000.0, height=700.0)
plane.go(40)
plane.motor, plane.up = False, -2.0
plane.go(40)
points = [(39.99, 30.0, "WAYPOINT", 1)]
watch.facts.update(points=points, seq=1, kind="plane")
glide, trip = plane.seen[-1], watch.mission(clock.now)
note("gliding with the motor off: both count with level flight, and so does "
     "the mission", glide.gauge[1] == "OK" and near(
         glide.r.needs, plane.dist / 21.0 * 11.0 / 3.6, 1.0)
     and trip.land is not None and trip.why == "",
     (glide.gauge, trip.word, trip.why))
kept = watch.amps, watch.amps_typed, watch.amps_of
watch.set_amps(0.0)
plane = Flight(used=800.0, dist=4000.0, height=700.0)
plane.motor, plane.up = False, -2.0
plane.go(30)
watch.facts.update(points=points, seq=1, kind="plane")
glide, trip = plane.seen[-1], watch.mission(clock.now)
note("and if no current is known at all, neither makes one up",
     glide.gauge[1] == "--" and "next to no current" in glide.says
     and "next to no current" in trip.why, (glide.gauge, trip.why))
watch.set_say(True)
plane = Flight(used=1520.0)
plane.up, aloud = 6.4, []
real_say, w._voice.say = w._voice.say, aloud.append
plane.go(60)
r = plane.seen[-1].r
note("the first climb with 58 % left: its rough figure makes no early alarm",
     r.rough == "climbing" and r.within < 120.0 and aloud == []
     and {(s.gauge[1], s.r.word) for s in plane.seen[10:]}
     <= {("OK", "Enough"), ("--", "Enough")},
     (r.within, aloud, {(s.gauge[1], s.r.word) for s in plane.seen}))
plane.go(200, lambda s: s.r.word != "Enough")
note("but it does say turn back, if the climb goes on for so long",
     plane.seen[-1].r.word == "Turn back"
     and plane.seen[-1].gauge[1] == "RETURN HOME",
     (plane.seen[-1].r.word, plane.seen[-1].gauge))
watch.set_say(False)
w._voice.say = real_say
leave()
watch.set_amps(*kept[:2])
watch.amps_of = kept[2]

print("")
print("2. the next flight")
plane = Flight()
plane.up = 6.4
plane.go(115)
r = plane.seen[-1].r
note("in the climb it counts with the last flight's: 5 minutes and more, "
     "where it said 2", r.within > 300.0 and near(
         r.needs, plane.dist / 21.0 * 11.0 / 3.6, 1.0)
     and "rough" not in plane.seen[-1].says, (r.within, r.needs))
note("and the gauge as well", plane.seen[-1].gauge[1] == "OK"
     and plane.seen[-1].gauge[2].startswith("%.0f of " % r.needs),
     plane.seen[-1].gauge)
note("never two different stories", differ(plane.seen) == [],
     differ(plane.seen)[:3])
plane = Flight(used=3040.0, dist=8000.0, height=750.0)
plane.go(30)
plane.up = -5.0
plane.go(60)
old = w._return_home.verdict()
note("24 % left, 8 km out and going down with 2 A: no more OK", old[0] == "yes"
     and plane.seen[-1].gauge[1] == "NO" and plane.seen[-1].r.word
     == "Not enough", (old, plane.seen[-1].gauge))
note("never two different stories", differ(plane.seen) == [],
     differ(plane.seen)[:3])
plane = Flight(capacity=10000.0)
plane.up = 6.4
plane.go(60)
note("another battery, so likely another aircraft: not with that current",
     near(plane.seen[-1].r.needs, plane.dist / 21.0 * 20.0 / 3.6, 1.0)
     and "rough" in plane.seen[-1].says, plane.seen[-1].r.needs)
plane.up = 0.0
plane.level = 30.0
plane.go(80)
leave()
note("closed in the air, what it flew level with is kept", near(
    settings["battery_amps"], 30.0, 0.3)
    and settings["battery_amps_of"] == 10000.0, settings)
plane = Flight(capacity=10000.0, level=33.0)
plane.go(130)
w._tell_helper("closing")
note("and when MavGCS is closed in the air", near(
    settings["battery_amps"], 33.0, 0.3), settings)
leave()
watch.set_amps(0.0)

print("")
print("3. what is typed, and what the aircraft says")
plane = Flight(used=400.0, dist=3000.0, height=100.0)
plane.go(60)
watch.set_fill(60)
plane.go(8)
last = plane.seen[-1]
note("typed that it is 60 % full: the gauge counts from there too",
     near(last.r.left, 60.0, 1.0) and last.gauge[2] in last.says
     and last.gauge[3] == "%.0f" % last.r.left, (last.gauge, last.r.left))
watch.put_fill(100, False, 0.0)
plane.go(8)
note("as it was: the plane's own per cent again",
     plane.seen[-1].gauge[3] == w._battery_pct, plane.seen[-1].gauge)
watch.set_reserve(85)
now = plane.second()
note("a reserve that is typed counts at once, in both", now.r.word
     == "Turn back" and now.gauge[1] == "RETURN HOME", now.gauge)
watch.set_reserve(20)
now = plane.second()
note("and so when it is put back", now.r.word == "Enough"
     and now.gauge[1] == "OK", now.gauge)
for state, word in ((2, "low"), (3, "critical")):
    plane.state = state
    now = plane.second()
    note("the plane calls its battery %s: OK in neither" % word,
         now.r.word == "Battery " + word and now.gauge[1] == "RETURN HOME",
         (now.r.word, now.gauge))
plane.state = 1
note("never two different stories", differ(plane.seen) == [],
     differ(plane.seen)[:3])
plane = Flight(used=2200.0, dist=7000.0, height=100.0, low=1000.0)
plane.go(60)
last = plane.seen[-1]
note("the plane's own limit is taken off in both, and it gets there with "
     "less than that: NO in both", last.gauge[1:3]
     == ["NO", "%.0f of %.0f mAh" % (last.r.needs, 3000.0 - plane.used)]
     and last.r.word == "Not enough" and last.r.there > 0.0
     and "The plane's own limit of 1000 mAh is taken off" in
     own.counted.text(), (last.gauge, last.r.there))
note("in words that are true", "It reaches the plane's own limit of 1000 mAh "
     "before it is home." in watch.battery_line(clock.now)[2]
     and dict(watch._true(clock.now)) == {"turn": "Battery. Turn back now."},
     (watch.battery_line(clock.now), watch._true(clock.now)))
plane = Flight(used=100.0, dist=18000.0, height=100.0)
plane.go(60)
last = plane.seen[-1]
note("a long way home: half of it is kept once more, as the gauge has always "
     "asked", last.r.long and last.gauge[1] == "RETURN HOME"
     and last.r.word == "Turn back" and last.r.there > 20.0
     and "Half of the way home is kept once more" in own.counted.text()
     and "little to spare" in watch.battery_line(clock.now)[2],
     (last.gauge, last.r.word, last.r.there))
plane.out = -1
plane.go(45)
note("on its way home then: little to spare, and it is not called under the "
     "reserve", "Little to spare" in {s.r.word for s in plane.seen[-10:]}
     and "Under reserve" not in {s.r.word for s in plane.seen}
     and differ(plane.seen) == [], (plane.seen[-1].r.word,
                                    differ(plane.seen)[:3]))
plane = Flight(used=3300.0, dist=120.0, height=100.0, speed=12.0)
plane.out = 0
plane.go(40)
last = plane.seen[-1]
note("at home and under the reserve: it is there, so LAND in both",
     last.gauge[:2] == ["marginal", "LAND"] and last.r.word == "Land",
     (last.gauge, last.r.word))
plane = Flight(used=400.0, dist=3000.0, height=100.0, wind=(0.0, 25.0))
plane.out = 0
plane.go(50)
last = plane.seen[-1]
note("a wind it cannot beat: NO in both, as before", last.gauge[1] == "NO"
     and last.gauge[2] == "-- of %.0f mAh" % last.r.have
     and last.r.word == "Too windy", (last.gauge, last.r.word))

print("")
print("4. silence, a fault, Disconnect")
plane = Flight(used=1200.0, dist=5000.0, height=100.0)
plane.go(60)
before = plane.seen[-1].gauge
plane.heard = False
plane.go(60)
note("not heard: the gauge keeps what it had, as it always has",
     plane.seen[-1].gauge == before, (before, plane.seen[-1].gauge))
plane.heard = True
plane.go(5)
plane.battery = False
plane.go(20)
last = plane.seen[-1]
note("only the battery is not heard: the window says so, the gauge goes on "
     "with the way that grows", last.r.state == NONE and "Nothing was heard "
     "of the battery" in last.says and last.gauge[1] == "OK"
     and int(last.gauge[2].split()[0]) > int(before[2].split()[0]),
     (last.gauge, last.says))
plane.battery = True
plane.go(10)


def as_before():
    """The gauge as it was counted before there was a helper."""
    state, need, have = w._return_home.verdict()
    return [{"off": "unknown", "home": "unknown"}.get(state, state),
            w.RETURN_HOME_TEXT.get(state, "--"), "%s of %s mAh" % tuple(
                "--" if v is None else "%.0f" % v for v in (need, have)),
            w._battery_pct]


def broken(*_a):
    raise ValueError("on purpose")


real, watch.home_reach = watch.home_reach, broken
plane.up = 5.0
plane.go(40)
note("a fault in the helper: the gauge counts by itself, as before",
     plane.seen[-1].gauge == as_before()
     and near(int(plane.seen[-1].gauge[2].split()[0]),
              plane.dist / 21.0 * 20.0 / 3.6, 2.0), plane.seen[-1].gauge)
note("and the helper's window does not hide it", "on purpose" in helper.fault)
helper.fault, watch.home_reach = "", real
real, watch.look = watch.look, broken
for _ in range(6):
    plane.second()
note("the same when it is told nothing any more: nothing old is shown",
     plane.seen[-1].gauge == as_before(), plane.seen[-1].gauge)
helper.fault, watch.look = "", real
plane.second()
note("and when that is over, both together again", differ(plane.seen[-1:])
     == [] and plane.seen[-1].gauge != as_before(), plane.seen[-1].gauge)
plane.heard = False
w._return_home.reset()              # as when nothing is heard for so long
plane.second()
note("a link that was lost: what it had is not there when it comes back",
     watch.home_reach(clock.now) is None, watch.home_reach(clock.now))
leave()
w._push_return_home()
note("Disconnect: nothing is left standing", gauge()[0] == "off"
     and watch.home_reach(clock.now) is None, gauge())

print("")
print("5. all sorts of figures")
rng = random.Random(20261231)
stories, count, same, states, flips = [], 0, [], set(), 0
for turn in range(60):
    watch.set_reserve(rng.choice((0, 10, 20, 20, 30)))
    watch.set_amps(rng.choice((0.0, 11.0, 14.0)))
    plane = Flight(used=rng.uniform(0.0, 3800.0), low=rng.choice(
        (0.0, 0.0, 400.0)), dist=rng.uniform(100.0, 15000.0), height=300.0,
        wind=(rng.uniform(0.0, 360.0), rng.uniform(0.0, 14.0)))
    for _ in range(4):
        plane.out, plane.up = rng.choice((1, 1, -1, 0)), rng.choice(
            (0.0, 0.0, 4.0, -3.0))
        plane.state = rng.choice((1, 1, 1, 1, 2, 3))
        plane.go(rng.randrange(10, 60))
    stories += differ(plane.seen)
    count += len(plane.seen)
    states |= {(s.gauge[1], s.r.word) for s in plane.seen}
    words = [s.gauge[1] for s in plane.seen]
    flips += sum(a != b and a == c and "--" not in (a, b)
                 for a, b, c in zip(words, words[1:], words[2:]))
note("and no word that is there for a second only", flips == 0, flips)
note("%d seconds of 60 flights: never two different stories" % count,
     stories == [], stories[:3])
note("and all of them came up", {g for g, _ in states} >= {
    "OK", "RETURN HOME", "NO", "LAND"}, sorted(states))
watch.set_reserve(0)
for turn in range(25):
    watch.set_amps(0.0)
    plane = Flight(used=rng.uniform(0.0, 3500.0), low=rng.choice(
        (0.0, 500.0)), dist=rng.uniform(300.0, 9000.0), height=300.0,
        wind=(rng.uniform(0.0, 360.0), rng.uniform(0.0, 10.0)))
    plane.out = 0
    plane.go(50)
    if plane.seen[-1].r.word != "Turn back soon":   # that is new
        same.append((plane.seen[-1].gauge, as_before()))
note("level flight and no reserve: the gauge says what it always said "
     "(%d times)" % len(same), len(same) > 10 and all(
         a[:2] == b[:2] and all(
             abs(float(x) - float(y)) <= 1.0
             for x, y in zip(a[2].split()[::2], b[2].split()[::2]))
         for a, b in same),
     [s for s in same if s[0][:2] != s[1][:2]][:3])
note("and no fault in all of this", helper.fault == "", helper.fault)
leave()
own.close()
w.close()

print("")
print("FAILED: %s" % fails if fails else "all passed")
sys.exit(1 if fails else 0)
