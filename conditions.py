"""Weather and battery: is there enough left to get home, and for how long.

Asked for on 2026-12-30. Worked out here from what the aircraft says and,
when the pilot has asked for it, from a forecast (weather_online.py). It only
ever tells: nothing here can reach the aircraft. The way home itself is the
estimate that the map shows (main.ReturnHomeEstimator), not another one, so
that the two never differ in what the way home costs. What is added is how
long that stays so, a reserve of the pilot's own, and the mission.

All inside is in metres, seconds and m/s; km/h is only what is shown.
"""

import math
import time
from collections import deque, namedtuple
from types import SimpleNamespace

NONE, GOOD, CARE, BAD = 0, 1, 2, 3          # how it stands, better to worse

KMH = 3.6

# Read out of the aircraft for these windows, and never written.
# m/s, and cm/s under its name before ArduPlane 4.5.
CRUISE, CRUISE_OLD = "AIRSPEED_CRUISE", "TRIM_ARSPD_CM"
WARNINGS = ("BATT_LOW_VOLT", "BATT_LOW_MAH", "BATT_CRT_VOLT", "BATT_CRT_MAH")
ACTIONS = ("BATT_FS_LOW_ACT", "BATT_FS_CRT_ACT")
SETTINGS = (CRUISE, CRUISE_OLD) + WARNINGS + ACTIONS


# ---- on the ground and through the air --------------------------------------

def leg(a, b):
    """(metres, bearing in degrees) from a to b, each (lat, lon)."""
    lat1, lon1, lat2, lon2 = map(math.radians, a[:2] + b[:2])
    east = math.sin(lon2 - lon1) * math.cos(lat2)
    north = (math.cos(lat1) * math.sin(lat2)
             - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1))
    half = (math.sin((lat2 - lat1) / 2.0) ** 2 + math.cos(lat1)
            * math.cos(lat2) * math.sin((lon2 - lon1) / 2.0) ** 2)
    return (2.0 * 6371000.0 * math.asin(min(1.0, math.sqrt(half))),
            math.degrees(math.atan2(east, north)) % 360.0)


def ground_speed(v, wind_from, wind, bearing):
    """What is made good on a bearing at airspeed v. None: that course
    cannot be held at all. With no wind known it is still air."""
    if wind_from is None or wind is None:
        return v
    off = math.radians(wind_from - bearing)
    across = wind * math.sin(off)
    if abs(across) >= v:
        return None
    return math.sqrt(v * v - across * across) - wind * math.cos(off)


def along(points, v, wind_from, wind):
    """(metres, seconds) from the first point to the last. The seconds are
    None where the wind is too strong for a part of it."""
    metres = seconds = 0.0
    for a, b in zip(points, points[1:]):
        far, bearing = leg(a, b)
        metres += far
        made = ground_speed(v, wind_from, wind, bearing)
        if far < 1.0 or seconds is None:
            continue
        seconds = None if made is None or made < 1.0 else seconds + far / made
    return metres, seconds


def repeats(item):
    """Whether an item of a mission that was read has a part of it flown
    once more: DO_JUMP to an earlier one, or DO_JUMP_TAG, whose place is not
    known here. A count of 0 does not jump."""
    command, what = item["raw"][0], item["raw"][2]
    return bool(command in (177, 601) and len(what) > 1 and what[1]
                and (command == 601 or what[0] < item["seq"]))


def circling(turns, radius, v, wind_from, wind):
    """How many seconds so many turns take. None: not in this wind."""
    made = [ground_speed(v, wind_from, wind, b) for b in range(0, 360, 15)]
    if any(m is None or m < 1.0 for m in made):
        return None
    return turns * 2.0 * math.pi * radius * sum(
        1.0 / m for m in made) / len(made)


def lower_first(text):
    """For the middle of a sentence. A name in capitals stays: GPS."""
    return text if text[1:2].isupper() else text[:1].lower() + text[1:]


def in_words(seconds):
    """How long there is, rounded down: it must not promise more."""
    if seconds >= 120.0:
        return "%d min" % (seconds // 60)
    if seconds >= 60.0:
        return "1 min %02d s" % (seconds % 60 // 10 * 10)
    return "%d s" % (max(0.0, seconds) // 10 * 10)


# ---- the weather ------------------------------------------------------------

HEIGHTS = (10, 80, 120, 180)        # above the ground, what the service has
# "Wind by height" (2026-12-30): above the takeoff point, after the surface.
SHOWN_HEIGHTS = (100, 500, 1000)

# at: when it begins, seconds since 1970. winds and froms: at that minute, by
# height, m/s and degrees. gust, rain, code: of the hour from then on.
# high: the air higher up, (m above the sea, m/s, from where) of each level.
# ground: m above the sea, where the forecast is for.
Hour = namedtuple("Hour", "at winds froms gust rain code high ground",
                  defaults=((), None))

STORM = (95, 96, 97, 99)                    # WMO weather codes
ICE = (56, 57, 66, 67)
SNOW = (71, 73, 75, 77, 85, 86)
FOG = (45, 48)

REASONS = {"wind": "the wind grows", "storm": "thunderstorms are possible",
           "ice": "freezing rain is possible", "snow": "snow is likely",
           "fog": "fog is likely", "rain": "rain is likely"}
NOW = {"wind": "the wind is strong", "storm": "thunderstorms are possible",
       "ice": "freezing rain is possible", "snow": "snow is likely",
       "fog": "fog is likely", "rain": "rain is likely"}
RAIN_LIKELY = 50.0


def judge(wind, cruise, rain=None, code=None):
    """(how it stands, why) for a plane that cruises at so much. NONE: the
    wind or the cruise speed is not known, and nothing else is wrong."""
    if code in STORM:
        return BAD, "storm"
    if code in ICE:
        return BAD, "ice"
    if cruise and wind is not None and wind > cruise / 2.0:
        return BAD, "wind"
    if cruise and wind is not None and wind > cruise / 3.0:
        return CARE, "wind"
    if code in SNOW:
        return CARE, "snow"
    if code in FOG:
        return CARE, "fog"
    if rain is not None and rain >= RAIN_LIKELY:
        return CARE, "rain"
    return (GOOD if cruise and wind is not None else NONE), ""


def height_for(metres):
    """The height of the forecast that is nearest to where it flies."""
    return min(HEIGHTS, key=lambda h: abs(h - metres))


def between(known, height):
    """(m/s, from where) at a height between two of [(m, m/s, from)], as
    arrows; or None. Never further out than what is known."""
    known = sorted(k for k in known if None not in k)
    below = [k for k in known if k[0] <= height]
    above = [k for k in known if k[0] >= height]
    if not below or not above or above[0][0] - below[-1][0] > 1500.0:
        return None
    low, high = below[-1], above[0]
    part = (height - low[0]) / ((high[0] - low[0]) or 1.0)
    east, north = (low[1] * turn(math.radians(low[2])) * (1.0 - part)
                   + high[1] * turn(math.radians(high[2])) * part
                   for turn in (math.sin, math.cos))
    return (math.hypot(east, north),
            math.degrees(math.atan2(east, north)) % 360.0)


def clock_of(at):
    return time.strftime("%H:%M", time.localtime(at))


class Forecast:
    """An answer of the weather service, and since when it is there."""

    OLD_S = 2 * 3600.0          # ask again
    SHOWN = 6                   # hours
    STEP_S = 600.0              # how closely those are looked at
    ABOVE = 250.0               # from here on 180 m says little
    UPHILL = 50.0               # m, what two heights of one field may differ
    FAR_M = 30000.0             # from its place: another one's weather

    def __init__(self, hours, asked_at, last_place=False, place=None):
        self.hours = sorted(hours, key=lambda h: h.at)
        self.asked_at = asked_at
        # For where the plane was last, it not being heard at the moment.
        self.last_place = last_place
        self.place = place      # (lat, lon), as it was asked for

    def elsewhere(self, at):
        """How many metres from there it is, if that is another place."""
        far = leg(self.place, at)[0] if self.place and at else 0.0
        return far if far > self.FAR_M else 0.0

    def old(self, now):
        return not 0.0 <= now - self.asked_at + 60.0 <= self.OLD_S

    def next_hours(self, now):
        """The hour that is running, and those after it."""
        return [h for h in self.hours if h.at > now - 3600.0][:self.SHOWN]

    def wind_at(self, height, now):
        """(m/s, from where) this moment, between the hours; or None."""
        return self.wind_above(height, None, now)

    def wind_above(self, height, takeoff, now):
        """The same, so high above the takeoff point: that lies `takeoff`
        metres above the sea, or None while the plane has not said."""
        return self._now(now, lambda hour: self._wind_in(hour, height,
                                                         takeoff))

    @classmethod
    def uphill(cls, hour, takeoff):
        """How many metres the takeoff point lies above the ground that the
        forecast is for; 0 for as good as level with it."""
        if takeoff is None or hour.ground is None:
            return 0.0
        up = takeoff - hour.ground
        return up if up > cls.UPHILL else 0.0

    @classmethod
    def _wind_in(cls, hour, height, takeoff):
        """(m/s, from where) as an hour begins, or two times None. The lowest
        winds are told by their height above the ground, those above 200 m
        by their height above the sea. From a takeoff point up on a mountain
        the lowest ones blow below it, in the valley."""
        up = cls.uphill(hour, takeoff)
        if not up and height in HEIGHTS:
            return hour.winds.get(height), hour.froms.get(height)
        known = [(h - up, hour.winds.get(h), hour.froms.get(h))
                 for h in HEIGHTS]
        if takeoff is not None:
            known += [(sea - takeoff, wind, where)
                      for sea, wind, where in hour.high
                      if sea - takeoff + up > 200.0]
        return between(known, height) or (None, None)

    def _now(self, now, pick):
        before = [h for h in self.hours if h.at <= now]
        after = [h for h in self.hours if h.at > now]
        if not before or not after:
            return None
        a, b = before[-1], after[0]
        (u, u_from), (v, v_from) = pick(a), pick(b)
        if u is None or v is None or b.at - a.at > 3 * 3600.0:
            return None
        part = (now - a.at) / (b.at - a.at)
        return u + (v - u) * part, u_from if part < 0.5 else v_from

    def rows(self, height, cruise, now, takeoff=None):
        """(when, m/s, the Hour, how it stands) of the next hours. The first
        is of now, and its `when` is None: what the wind was as that hour
        began is over."""
        found = []
        for hour in self.next_hours(now):
            wind = self._wind_in(hour, height, takeoff)[0]
            when = hour.at
            if when <= now:
                when, wind = None, (self.wind_above(height, takeoff, now)
                                    or (wind, None))[0]
            found.append((when, wind, hour, judge(wind, cruise, hour.rain,
                                                  hour.code)[0]))
        return found

    def _moments(self, height, cruise, now, takeoff):
        """[(when, how it stands, why)]: now, and every ten minutes of the
        next six hours. The wind changes on the way from one full hour to
        the next, the rest with the hour."""
        coming = [h for h in self.hours if h.at > now - 3600.0]
        winds = [self._wind_in(h, height, takeoff)[0] for h in coming]
        found, when = [], now
        while when < now + self.SHOWN * 3600.0:
            i = next((i for i, h in enumerate(coming)
                      if h.at <= when < h.at + 3600.0), None)
            if i is not None:
                wind, hour = winds[i], coming[i]
                if (wind is not None and i + 1 < len(coming)
                        and winds[i + 1] is not None):
                    wind += (winds[i + 1] - wind) * (when - hour.at) / (
                        coming[i + 1].at - hour.at)
                found.append((when,) + judge(wind, cruise, hour.rain,
                                             hour.code))
            when = (when // self.STEP_S + 1.0) * self.STEP_S
        return found

    def _hours_from(self, now):
        """How many whole hours from now on have been looked at."""
        end = min(now + self.SHOWN * 3600.0, self.hours[-1].at + 3600.0)
        return max(1, int((end - now + 1.0) // 3600.0))

    def _tells(self, when):
        """Whether it has a word on rain or storm for that moment."""
        return any(h.at <= when < h.at + 3600.0 and h.code is not None
                   for h in self.hours)

    @staticmethod
    def _from(moment):
        return "from %s %s" % (clock_of(moment[0]), REASONS[moment[2]])

    def _and_worse(self, moments, first):
        """", and from 22:00 thunderstorms are possible", or "": what is not
        to be flown in, and comes after a first thing that is less."""
        worse = next((m for m in moments if m[1] == BAD
                      and m[2] != first[2]), None)
        return "" if worse is None else ", and " + self._from(worse)

    def _then(self, moments, than):
        """"From 21:00 rain is likely, and from 22:00 thunderstorms are
        possible.": what is worse than that, or ""."""
        first = next((m for m in moments if m[1] > max(GOOD, than)), None)
        return "" if first is None else "F%s%s." % (
            self._from(first)[1:], self._and_worse(moments, first))

    def gets_worse(self, height, cruise, now, takeoff=None):
        moments = self._moments(height, cruise, now, takeoff)
        return self._then(moments, moments[0][1]) if moments else ""

    def change(self, height, cruise, now, takeoff=None):
        """(when, how it stands then, why, what the wind at that height
        grows to by the next full hour, the strongest gust until an hour
        later) of the end of good weather, at the time that `advice` names;
        or None. In m/s."""
        moments = self._moments(height, cruise, now, takeoff)
        i = next((i for i, m in enumerate(moments)
                  if m[1] not in (GOOD, NONE)), None)
        if not i:
            return None
        when, state, why = moments[i]
        wind = next((self._wind_in(h, height, takeoff)[0]
                     for h in self.hours if h.at >= when), None)
        gusts = [h.gust for h in self.hours if h.gust is not None
                 and when - 3600.0 < h.at < when + 3600.0]
        if why == "wind" and i > 1:
            when = moments[i - 1][0]
        return when, state, why, wind, max(gusts, default=None)

    def advice(self, height, cruise, now, takeoff=None):
        """(how it stands, in a word or two, the main sentence, the rest)."""
        moments = self._moments(height, cruise, now, takeoff)
        if not moments:
            return NONE, "Too old", "This forecast is over.", "Ask again."
        state, why = moments[0][1:]
        if state == NONE:
            worse = self.gets_worse(height, cruise, now, takeoff)
            return (NONE, "Not judged", ("The wind cannot be judged. "
                                         + worse).strip(),
                    "The speed that your plane cruises at is not known."
                    if not cruise else "The forecast has no wind for it.")
        i = next((i for i, m in enumerate(moments)
                  if m[1] not in (state, NONE)), None)
        turn = None if i is None else moments[i]
        whole = self._hours_from(now)
        if state == GOOD:
            if turn is None:
                return (GOOD, "Good", "Good for the next %d hours." % whole,
                        "")
            # The wind has passed the limit somewhere since the look before.
            until = clock_of(moments[i - 1][0] if turn[2] == "wind" and i > 1
                             else turn[0])
            rest = "Then %s%s" % (REASONS[turn[2]],
                                  self._and_worse(moments, turn))
            return (GOOD, "Good until %s" % until,
                    "Best time: now until %s." % until,
                    "%s. Plan to be on the ground by %s." % (rest, until))
        word = "Take care" if state == CARE else "Better not"
        main = "%s: %s." % (word, NOW[why])
        over = next((m for m in moments[:i] if m[1] == NONE), None)
        if over is not None and (turn is None or turn[1] < state):
            # It ends there, and how it is from then on is not known.
            rest = ("That is over from %s, but the wind cannot be judged."
                    if why != "wind" and self._tells(over[0]) else
                    "How it is from %s cannot be judged.") % clock_of(over[0])
            return state, word, main, ("%s %s" % (rest, self._then(
                moments[moments.index(over):], NONE))).strip()
        if turn is None:
            other = next((m for m in moments if m[2] and m[2] != why), None)
            if other is None:
                return state, word, main, (
                    "It stays so for the next %d hours." % whole)
            return state, word, main, (
                "From %s %s. It does not get better in the next %d hours."
                % (clock_of(other[0]), NOW[other[2]], whole))
        if turn[1] > state:
            return state, word, main, "F%s: better not." % self._from(turn)[1:]
        rest = "It gets better from %s. %s" % (
            clock_of(turn[0]), self._then(moments[i:], turn[1]))
        return state, word, main, rest.strip()


# ---- the battery ------------------------------------------------------------

def _actions(settings):
    """What the aircraft does about a low battery, by its own settings:
    AP_BattMonitor's values for Plane."""
    names = {1: "RTL", 2: "Land", 3: "Terminate", 4: "QLand",
             5: "the parachute", 6: "Loiter to QLand", 7: "AUTOLAND or RTL"}
    return [names.get(int(settings[a]), "action %d" % settings[a])
            if settings[a] else "" for a in ACTIONS]


# The gauge on the map: its colour, word, mAh for the way home, mAh there are,
# and the per cent that are left if the plane's own figure is another one.
HomeReach = namedtuple("HomeReach", "state text need have left")


class Watch:
    """What is known of battery and wind, and what is to be said of it.

    The main window gives it the facts once a second (see look), and tells
    it when current and wind were heard. With no news they are not judged.
    """

    OLD_S = 10.0                # current and wind come every second or two
    OUT_S, OUT_M = 30.0, 250.0  # flying away, or home: more than circling
    LEG_M, PATH_M = 15.0, 30.0  # moved so far, a course is one
    BENDS = 15.0                # degrees in 10 s, all the time: it circles
    HOME_M = 250.0              # so near, it is told to land
    AWAY = 2.0                  # and until it is so many times as far
    WIDEST_M = 500.0            # and wider than this is no circle
    SOON_S, NOT_SOON_S = 120.0, 150.0
    # As the gauge on the map has counted from the start: half of the way
    # home once more is to be left, and a change is shown when it has stood.
    MARGIN = 0.5
    DETOUR = 1.25               # longer than straight home, it is no way home
    WORSE_S, BETTER_S = 1.0, 5.0
    HARDLY = 2.0                # %, to be enough again after it was not
    LEVEL_S, LEVEL_LEAST_S = 30.0, 20.0     # of level flight, for its current
    LEVEL_MPS, LEVEL_LAG_S = 1.0, 3.0
    FULL_V = 4.10               # in each cell, at rest
    EMPTY_V = 3.0
    HIGH_V = 4.42               # more than that is no cell measured wrong
    MADE = (1, 2, 3, 4, 6, 8, 10, 12, 14)   # cells: others hardly exist
    GAP_S = 5.0                 # not heard for so long, it may be another one
    ANEW_S = 30.0               # it flew so shortly before: the same battery
    DOWN_S = 5.0                # but not where it was on the ground for this
    # MAV_BATTERY_CHARGE_STATE, as the aircraft calls its own battery.
    CALLED = {2: "low", 3: "critical", 4: "critical"}
    FULL_LEFT = 97.0            # %, nothing worth a word taken from it
    LEAST_FLIGHT_S = 120.0      # for the current of "the last flight"
    ASK_S, ASK_TIMES = 3.0, 5
    MORE = 5.0 / KMH            # than forecast, to be worth a word
    MUCH_MORE = 15.0 / KMH      # and to be worth a warning

    RESERVE, CELLS, AMPS, AMPS_TYPED, AMPS_OF, SAY = (
        "battery_reserve", "battery_cells", "battery_amps",
        "battery_amps_typed", "battery_amps_of", "say_warnings")

    def __init__(self, load=None, save=None):
        self._save = save or (lambda _name, _value: None)
        kept = load() if load else {}

        def number(name, least, most, other):
            value = kept.get(name)
            return (value if isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and least <= value <= most else other)
        self.reserve = int(number(self.RESERVE, 0, 90, 20))
        self.cells = int(number(self.CELLS, 1, 14, 0))      # 0: a guess
        self.amps = float(number(self.AMPS, 0.1, 500, 0.0))
        self.amps_typed = kept.get(self.AMPS_TYPED) is True
        # mAh, the battery that current was seen with. 0: not known
        self.amps_of = float(number(self.AMPS_OF, 0, 1e6, 0.0))
        self.say = kept.get(self.SAY) is True
        self.forecast = None
        self.wanted = False         # one of the windows is open
        self.fill = 100             # %: full, or as typed by the pilot
        self.typed = False
        self._at = None             # where the plane was last
        self._used = None           # mAh, as last heard
        self._used_then = 0.0       # as `fill` was typed. None: as soon as
        self._flat = [0.0, 0.0]     # the plane tells. (s, A s) of all level
        self._flight = None         # flight since takeoff
        self.facts = None
        self.clear()

    def clear(self):
        """The link is closed: of the plane nothing is known any more. What
        the pilot has typed of the battery stands, though: connected again
        in the air, it would be counted as full without a word."""
        self.keep_level()
        self._flat = [0.0, 0.0]
        self.facts, self._looked = None, 0.0
        self.settings = {}
        self._power_at = self._wind_at = self._flew_at = None
        self._beat_at = None        # its last heartbeat, and since when it
        self._down_at = None        # does not fly
        self._called = None         # (when, CHARGE_STATE)
        self._most = 0.0            # V, the highest seen of this battery,
        self._new = True            # and whether that was before a flight
        self._flown = False
        self._winds = deque()       # (when, m/s)
        self._away = deque()        # (when, metres from home)
        self._track = deque()       # (when, (lat, lon))
        self._was_full = False      # seen so, before anything was taken
        self._speeds = deque()      # (when, airspeed)
        self._heights = deque()     # (when, m), of the last seconds
        self._draws = deque(maxlen=200)     # (when, A), not sorted yet
        self._drew_at = None
        self._level = deque()       # (seconds, A), while it flew level
        self._flight = None         # (when, mAh used) as it took off
        self._turn = False          # "turn back" stands
        self._home = False          # and "land", not "turn back"
        self._round = False         # it circles
        self._shown = None          # (how it stands, word), and what is to
        self._next = None           # follow it: (how, since when)
        self._reach = None          # what the gauge on the map shows
        self._asked = 0
        self._ask_next = 0.0
        self._stands = {}           # warning: since when it is true
        self._said = {}             # warning: when it was last said

    FLOWS = {"level": "the current of level flight",
             "last": "the current of the last flight",
             "typed": "the current that you typed",
             "now": "the current of the last 30 seconds"}

    # ---- what the main window tells ----

    def on_power(self, amps, used, now):
        gap = self._power_at is None or now - self._power_at > self.GAP_S
        if self._used is not None and used < self._used - (
                0.0 if gap else 5.0):
            # It counts from nothing again: started anew.
            if self._just_flew(now) and self._used_then is not None:
                # In the air, so with the same battery: what was used of it
                # before counts on. (Or it is a message out of turn.)
                if used < self._used / 2.0:
                    self._used_then -= self._used
                    if self._flight is not None:
                        self._flight = (self._flight[0],
                                        self._flight[1] - self._used)
                    self.facts = dict(self.facts, used=used)
            else:                   # another battery as likely as not
                self._flight, self._was_full = None, False
                self._most, self._flown = 0.0, False
                if self._used_then is not None:
                    self.fill, self.typed, self._used_then = 100, False, 0.0
        if self._used_then is None:
            self._used_then = used      # typed for this one
        self._used = used
        self._power_at = now
        self._draws.append((now, amps))

    def on_beat(self, now):
        """A heartbeat of the aircraft: only that tells whether it flies."""
        self._beat_at = now

    def on_called(self, state, now):
        """What the aircraft calls its own battery."""
        self._called = (now, state)

    def on_wind(self, speed, now):
        if not math.isfinite(speed):    # the aircraft does not know it
            self._wind_at = None
            self._winds.clear()
            return
        self._wind_at = now
        self._winds.append((now, speed))
        while self._winds[0][0] < now - 60.0:
            self._winds.popleft()

    def on_setting(self, name, value):
        if name in SETTINGS and math.isfinite(value):
            self.settings[name] = value

    def look(self, facts, now):
        """Once a second, with what the main window knows."""
        was = self.facts
        self.facts, self._looked = facts, now
        flying = facts["flying"]
        if (was is not None and not self._just_flew(now)
                and facts.get("restarts") != was.get("restarts")):
            # Started anew on the ground, and maybe not the same aircraft.
            self.settings, self._asked = {}, 0
        if flying:
            self._down_at = None
            # Heard again after a silence, "it flies" can be of before it.
            if self.heard(now) and (self._beat_at is None
                                    or now - self._beat_at <= self.GAP_S):
                self._flew_at = now
        elif self.heard(now):
            if self._down_at is None or (
                    facts.get("restarts") != was.get("restarts")):
                self._down_at = now
            elif now - self._down_at >= self.DOWN_S:
                self._flew_at = None    # landed: it can get a new battery
        if facts["at"] is not None:
            self._at = facts["at"]
        self._count_cells(now)
        if facts["dist"] is not None and self.heard(now):
            self._away.append((now, facts["dist"]))
            if facts["at"] is not None and (
                    not self._track or facts["at"] != self._track[-1][1]):
                self._track.append((now, facts["at"]))
        for kept in (self._away, self._track):
            while kept and kept[0][0] < now - self.OUT_S - 2.0:
                kept.popleft()
        # Slower than that it does not fly: the sensor has failed.
        if flying and (facts["airspeed"] or 0.0) >= 3.0 and self.heard(now):
            self._speeds.append((now, facts["airspeed"]))
        while self._speeds and self._speeds[0][0] < now - self.OUT_S:
            self._speeds.popleft()
        if (flying and self._flight is None and self._used is not None
                and self._power_at is not None):    # not of before the gap
            self._flight = (now, self._used)
        elif not flying and was is not None and was["flying"]:
            self._landed(now)
        self._sort_draws(now)
        if not flying:
            self._flight, self._turn, self._home = None, False, False
            self._said.clear()
            if self.ground(now)[1] == "Full":
                self._was_full = True
        if self.heard(now):         # else the map keeps what it shows
            self._reach = self._for_map(now)
        elif facts["used"] is None:
            self._reach = None      # but not of a link that was lost

    def _just_flew(self, now):
        return (self._flew_at is not None
                and now - self._flew_at <= self.ANEW_S)

    def _count_cells(self, now):
        """A guess at how many cells the battery has. Under load, or nearly
        empty, one of four looks like one of three: so by the most that was
        seen of it."""
        volts = self.facts["volts"]
        if volts is None or not self.heard(now):
            return
        if volts < self.EMPTY_V:    # it is taken out
            self._most, self._flown = 0.0, False
            return
        self._flown = self._flown or self.facts["flying"]
        if volts > self._most:
            self._most, self._new = volts, not self._flown

    def _guess(self, volts):
        cells = max(1, math.ceil(max(volts, self._most) / 4.25))
        # A full one of four measured a little high looked like one of five.
        if (self._new and cells > 1 and volts <= 4.25 * (cells - 1)
                and self._most <= self.HIGH_V * (cells - 1)):
            cells -= 1
        return cells

    def _sort_draws(self, now):
        """Keeps the current of level flight. A climb takes more than twice
        as much and a descent next to nothing: with the current of either,
        the way home would look far too long, or far too easy."""
        if not self.facts["flying"]:
            self._heights.clear()
            self._draws.clear()
            self._level.clear()
            self._flat = [0.0, 0.0]
            self._drew_at = None
            return
        height, lag = self.facts["height"], self.LEVEL_LAG_S
        if height is not None and self.heard(now):
            self._heights.append((now, height))
        while self._heights and self._heights[0][0] < now - 2 * lag - 0.5:
            self._heights.popleft()
        heights = [h for _, h in self._heights]
        seconds = now - self._heights[0][0] if heights else 0.0
        level = (seconds >= 1.5 * lag
                 and max(heights) - min(heights) < self.LEVEL_MPS * seconds)
        # One that is `lag` old: by now its climb would show on both sides.
        while self._draws and self._draws[0][0] <= now - lag:
            when, amps = self._draws.popleft()
            if level and self._drew_at is not None:
                self._level.append((min(3.0, when - self._drew_at), amps))
                self._flat[0] += self._level[-1][0]
                self._flat[1] += self._level[-1][0] * amps
            self._drew_at = when
        while (sum(s for s, _ in self._level)
               - (self._level[0][0] if self._level else 0.0) > self.LEVEL_S):
            self._level.popleft()

    def flow(self):
        """(A, of what): the current that the way ahead is counted with."""
        seconds = sum(s for s, _ in self._level)
        if seconds >= self.LEVEL_LEAST_S:
            return sum(s * a for s, a in self._level) / seconds, "level"
        # Not long enough in the air for that yet: as before, if that was
        # not with another battery, so most likely another aircraft.
        full = self.facts["capacity"]
        if self.amps >= 0.5 and (not self.amps_of or not full
                                 or abs(self.amps_of - full) < 1.0):
            return self.amps, "typed" if self.amps_typed else "last"
        return self.facts["amps"], "now"

    def _landed(self, now):
        if self.keep_level() or self.amps >= 0.5:
            return
        if self._flight is None or self._used is None:
            return
        seconds, used = now - self._flight[0], self._used - self._flight[1]
        if seconds >= self.LEAST_FLIGHT_S and used > 0.0:
            self.set_amps(round(used * 3.6 / seconds, 1), typed=False)

    def keep_level(self):
        """The current of all level flight since takeoff, for the climb of
        the next one. Whether there was enough of it."""
        seconds, drawn = self._flat
        if (self._flight is None or seconds < self.LEVEL_LEAST_S
                or self._looked - self._flight[0] < self.LEAST_FLIGHT_S
                or drawn < 0.5 * seconds):
            return False
        self.set_amps(round(drawn / seconds, 1), typed=False)
        return True

    def _leaning(self):
        """"climbing" or "descending", over the last seconds; or ""."""
        if len(self._heights) < 2:
            return ""
        (then, was), (now, is_) = self._heights[0], self._heights[-1]
        if now - then < self.LEVEL_LAG_S:
            return ""
        rate = (is_ - was) / (now - then)
        return ("climbing" if rate >= self.LEVEL_MPS else
                "descending" if rate <= -self.LEVEL_MPS else "")

    def heard(self, now):
        """Whether what is known is of now."""
        ago = (self.facts or {}).get("heard_ago")
        return ago is not None and ago + max(0.0, now - self._looked) < 5.0

    def to_read(self, now):
        """The settings to ask the aircraft for, now. Only for a window that
        is open or warnings that are to be said, and not for ever."""
        if not (self.wanted or self.say) or not self.heard(now):
            return []
        missing = [n for n in SETTINGS if n not in self.settings]
        if CRUISE in self.settings or CRUISE_OLD in self.settings:
            missing = [n for n in missing if n not in (CRUISE, CRUISE_OLD)]
        elif self._asked < 2:
            missing.remove(CRUISE_OLD)      # its name before ArduPlane 4.5
        if (not missing or self._asked >= self.ASK_TIMES
                or now < self._ask_next):
            return []
        self._asked += 1
        self._ask_next = now + self.ASK_S
        return missing

    def opened(self):
        """A window is open: what is still missing is asked for afresh."""
        self.wanted = True
        self._asked = 0

    # ---- what the pilot types ----

    def set_reserve(self, percent):
        self.reserve, self._shown = int(percent), None      # counts at once
        self._save(self.RESERVE, self.reserve)

    def set_cells(self, cells):
        self.cells = int(cells)
        self._was_full = False      # that was seen with another number
        self._save(self.CELLS, self.cells)

    def set_amps(self, amps, typed=True):
        self.amps, self.amps_typed = float(amps), typed
        self._shown = None
        self.amps_of = float((self.facts or {}).get("capacity") or 0.0)
        self._save(self.AMPS, self.amps)
        self._save(self.AMPS_TYPED, typed)
        self._save(self.AMPS_OF, self.amps_of)

    def set_fill(self, percent):
        """How full it is now, not how full it was once."""
        self.fill, self.typed, self._shown = int(percent), True, None
        ago = (self.facts or {}).get("heard_ago")
        # Not heard, its battery is out: typed for the next one.
        self._used_then = (None if self._power_at is None or ago is None
                           or ago >= self.GAP_S else self._used)

    def fill_now(self):
        """What set_fill has set, to put it back."""
        return self.fill, self.typed, self._used_then

    def put_fill(self, fill, typed, used_then):
        self.fill, self.typed, self._used_then = fill, typed, used_then
        self._shown = None

    def set_say(self, on):
        self.say = bool(on)
        self._stands, self._said = {}, {}
        self._save(self.SAY, self.say)

    # ---- how it stands ----

    def cruise(self):
        """m/s, or None while the aircraft has not said."""
        value = self.settings.get(CRUISE)
        if value is None and CRUISE_OLD in self.settings:
            value = self.settings[CRUISE_OLD] / 100.0
        return value if value and value > 3.0 else None

    def wind(self, now):
        """What the plane measures, over the last minute; or None. Only of
        one in the air: on the ground it is a guess of the plane's."""
        if (self._wind_at is None or now - self._wind_at > self.OLD_S
                or not (self.facts or {}).get("flying")):
            return None
        return sum(w for _, w in self._winds) / len(self._winds)

    def height(self):
        """Of the forecast that is shown, above the takeoff point: where it
        flies, and before takeoff where it is going to, not where it stands.
        """
        facts, flies = self.facts or {}, 120.0
        if facts.get("flying"):
            flies = facts.get("height") or flies
        if flies > Forecast.ABOVE and self.forecast is not None:
            high = round(flies / 100.0) * 100
            if self.forecast.wind_above(high, facts.get("takeoff"),
                                        time.time()) is not None:
                return high
        return height_for(flies)

    def in_use(self):
        """The forecast, if there is one of today and of here; or None."""
        forecast = self.forecast
        return (None if forecast is None or forecast.old(time.time())
                or forecast.elsewhere(self._at) else forecast)

    def forecast_wind(self):
        """(m/s, from where) that it has where the plane flies, or is going
        to; or None."""
        forecast = self.in_use()
        return forecast and forecast.wind_above(
            self.height(), (self.facts or {}).get("takeoff"), time.time())

    def _airspeed(self):
        if not self._speeds:
            return None
        return sum(v for _, v in self._speeds) / len(self._speeds)

    def _path(self):
        """(metres, how wide it circles) of the last half minute. 0 m: where
        it was is not known. None: it does not circle."""
        if (not self._track or self._track[-1][0] - self._track[0][0]
                < self.OUT_S - 5.0):
            self._round = False
            return 0.0, None
        legs, start = [], self._track[0]        # (when, metres, bearing)
        for when, at in list(self._track)[1:]:
            far, bearing = leg(start[1], at)
            if far >= self.LEG_M:
                legs.append((when, far, bearing))
                start = (when, at)
        metres = sum(far for _, far, _ in legs)
        first, last = self._track[0][0], self._track[-1][0]
        third = (last - first) / 3.0
        turned, early, late = 0.0, 0.0, 0.0
        for (_, _, a), (when, _, b) in zip(legs, legs[1:]):
            by = (b - a + 180.0) % 360.0 - 180.0
            turned += by
            early += by if when <= first + third else 0.0
            late += by if when > last - third else 0.0
        # Against a strong wind a slow one bends little: having circled so
        # far, it does until it flies straight.
        bends = self.BENDS / (5.0 if self._round else 1.0)
        self._round = (min(abs(early), abs(late)) >= bends
                       and early * late > 0.0 and early * turned > 0.0
                       and metres / abs(math.radians(turned)) <= self.WIDEST_M)
        return metres, (metres / abs(math.radians(turned)) if self._round
                        else None)

    def _going(self):
        """m/s away from home, over the last half minute; 0 while it only
        circles; less than 0 on the way home."""
        if len(self._away) < 2:
            return 0.0
        (then, was), (now, is_) = self._away[0], self._away[-1]
        metres, circle = self._path()
        # In a strong wind home it is slow, and yet on its way.
        enough = (self.OUT_M if metres < self.PATH_M
                  else min(self.OUT_M, 0.7 * metres))
        if (circle is not None or now - then < self.OUT_S - 5.0
                or abs(is_ - was) < enough):
            return 0.0
        return (is_ - was) / (now - then)

    def _homeward(self):
        """Whether it is on its way home while it comes nearer. To a waypoint
        it also does that where it only flies past home, and goes on."""
        facts = self.facts
        mode, far = facts.get("mode"), facts["dist"]
        if mode == "AUTO":
            if not facts["points"] or facts["kind"] != "plane" or any(
                    number >= facts["seq"]
                    for number in facts.get("jumps", ())):
                return False
            m = SimpleNamespace(kind="plane", word="", why="", end="RTL",
                                stays=[])
            route, home = self._route(m), facts["home"]
            if m.word == "Flown":
                return True
            if (route is None or m.end == "LOITER"
                    or any(s[0] != "LOITER_TO_ALT" for s in m.stays)
                    or home is None or leg(route[-1], home)[0] > self.HOME_M):
                return False
            rest = along(route, 1.0, None, None)[0]
        elif mode == "GUIDED":
            target, home = facts.get("target"), facts["home_bearing"]
            if target is None or home is None or far is None:
                return False
            bearing, metres = target
            rest = metres + math.sqrt(max(0.0, (
                far * far + metres * metres - 2.0 * far * metres
                * math.cos(math.radians(bearing - home)))))
        else:
            return True
        return far is not None and rest <= (self.DETOUR * far
                                            + 2.0 * self.HOME_M)

    def _at_home(self):
        """Whether it is to be told to land, not to turn back: it is there,
        or circles around it as it does after RTL. Once so, a circle beside
        home does not change it at each turn."""
        far = self.facts["dist"]
        self._home = bool(self.facts["near"]) or far is not None and (
            far < max(self.HOME_M, 1.5 * (self._path()[1] or 0.0))
            * (self.AWAY if self._home else 1.0))
        return self._home

    @staticmethod
    def _held(facts):
        """The way home cannot be flown at this airspeed, in this wind."""
        if None in (facts["home_bearing"], facts["wind_from"],
                    facts["wind"]) or (facts["airspeed"] or 0.0) < 3.0:
            return False
        home = ground_speed(facts["airspeed"], facts["wind_from"],
                            facts["wind"], facts["home_bearing"])
        return home is None or home < 1.0

    def called(self, now, fresh=True):
        """"low" or "critical" while the aircraft calls its own battery so,
        whatever is counted here; or ""."""
        if (self._called is None or not self.heard(now)
                or fresh and now - self._called[0] > self.OLD_S):
            return ""
        return self.CALLED.get(self._called[1], "")

    def battery(self, now, fresh=True, held=True):
        """How the battery stands, as a SimpleNamespace. `why` says what is
        missing where nothing can be said. Not `fresh`: with the last that
        was heard of the battery, however old that is. Not `held`: how it is
        this moment, see _settle."""
        r = self._counted(now, fresh)
        if held and r.state != NONE and self._shown is not None:
            r.state, r.word = self._shown
        r.called = self.called(now, fresh)
        r.soon = r.word.endswith(" soon")
        if r.called and r.flying and (r.state <= GOOD or r.soon):
            r.state, r.word = CARE, "Battery " + r.called
        return r

    def _settle(self, r, now):
        """What is shown of it, here and on the map: a word that blinks is
        one you learn to ignore. Bad news comes at once, good news waits to
        be sure of itself."""
        if (r.state == NONE or self._shown is None
                or r.state == self._shown[0]):
            self._shown = None if r.state == NONE else (r.state, r.word)
            self._next = None
            return
        if self._next is None or self._next[0] != r.state:
            self._next = (r.state, now)
        if now - self._next[1] >= (self.WORSE_S if r.state > self._shown[0]
                                   else self.BETTER_S):
            self._shown, self._next = (r.state, r.word), None

    def _for_map(self, now):
        """The gauge "Home Reach", counted with the same figures. It goes on
        with the last that was heard of the battery, as it always has."""
        seen, facts = self._counted(now, False), self.facts
        self._settle(seen, now)
        r = self.battery(now, False)
        if r.left is None:
            return None             # it says itself that it does not know
        # Where it was typed how full it was, or the plane has started anew
        # in the air, the plane's own figure is another one.
        own = 100.0 - 100.0 * facts["used"] / facts["capacity"]
        left = "%.0f" % r.left if abs(own - r.left) > 2.0 else None
        if not r.flying:
            return HomeReach(None, "", None, r.have, left)
        if facts["near"]:
            return HomeReach("home", "--", None, r.have, left)
        if seen.state == NONE:
            return HomeReach("off", "--", None, r.have, left)
        state, text = {GOOD: ("yes", "OK"), CARE: ("marginal", "RETURN HOME"),
                       BAD: ("no", "NO")}[r.state]
        if r.near and r.state != GOOD:
            text = "LAND"           # it is there
        return HomeReach(state, text, r.needs, r.have, left)

    def home_reach(self, now):
        """That, or None while it is not counted here once a second."""
        return (self._reach if self.facts is not None
                and now - self._looked < 5.0 else None)

    def _counted(self, now, fresh=True):
        """The same, as it is counted here."""
        facts = self.facts
        r = SimpleNamespace(
            state=NONE, word="Not known", why="", flying=False, left=None,
            within=None, circling=None, away=None, need=None, there=None,
            home_s=None, going=0.0, coming=False, speed=None, near=False,
            reserve=self.reserve, needs=None, have=None, long=False,
            rough="")
        if facts is None:
            r.why = "No plane is connected."
            return r
        r.flying = facts["flying"]
        if not self.heard(now):
            r.why = "The plane is not heard now, so nothing is counted."
            return r
        # The plane's battery message is here up to a second before what it
        # has used is in the main window's facts.
        if self._power_at is None or facts["used"] is None:
            r.why = ("The plane does not tell how much current it uses, so "
                     "nothing can be counted.")
            return r
        if not facts["capacity"]:
            r.why = ("How much the battery holds is not known: BATT_CAPACITY "
                     "is 0 in the plane, or was not heard yet.")
            return r
        if fresh and now - self._power_at > self.OLD_S:
            r.why = ("Nothing was heard of the battery for %d s."
                     % (now - self._power_at))
            return r
        full = facts["capacity"]
        left = full * self.fill / 100.0 - max(
            0.0, facts["used"] - (self._used_then or 0.0))
        r.left = max(0.0, 100.0 * left / full)
        low = facts["low_mah"] or 0.0
        reserve = max(full * self.reserve / 100.0, low)
        r.reserve = 100.0 * reserve / full
        r.have = left - low         # mAh, as on the map
        if not r.flying:
            return r
        flow, of = self.flow()
        if (not flow or flow < 0.5) and (facts["near"]
                                         or not facts["too_windy"]):
            r.why = "The plane uses next to no current now."
            return r
        if of == "now":
            r.rough = self._leaning() or "short"
        r.going = self._going()
        r.coming = r.going < 0.0 and self._homeward()
        r.near = self._at_home()
        if facts["near"] or r.near and not facts["too_windy"] and (
                facts["need"] is None or not facts["home_speed"]):
            need = r.home_s = 0.0
        elif facts["too_windy"]:
            r.state, r.word = BAD, "Too windy"
            r.why = ("The wind is so strong that it does not get home "
                     "against it.")
            return r
        elif facts["need"] is None or not facts["home_speed"]:
            r.why = ("At the speed it has now, it would not get home against "
                     "this wind." if self._held(facts) else
                     "How fast it would get home is not known yet.")
            return r
        else:
            r.speed = facts["home_speed"]
            r.home_s = facts["dist"] / r.speed
            need = r.home_s * flow / 3.6
        r.needs = need
        r.need = 100.0 * need / full
        r.there = 100.0 * (left - need) / full
        home = r.speed or facts["airspeed"] or 1.0
        r.long = low + self.MARGIN * need > reserve

        def spare(out):
            """Seconds until it has to turn back, flying away at `out` m/s:
            what is left goes down, and what the way home needs goes up."""
            more = 1.0 + self.MARGIN
            return min((left - reserve - need) / (1.0 + out / home),
                       (left - low - more * need) / (1.0 + more * out / home)
                       ) * 3.6 / flow
        r.circling = spare(0.0)
        if (facts["home_bearing"] is not None and facts["airspeed"]
                and not r.near):
            out = ground_speed(facts["airspeed"], facts["wind_from"],
                               facts["wind"],
                               (facts["home_bearing"] + 180.0) % 360.0)
            if out is not None and out > 0.0:
                r.away = spare(out)
        r.within = spare(max(0.0, r.going))
        # On the line it does not go back and forth.
        self._turn = r.within <= (30.0 if self._turn else 0.0)
        was = GOOD if self._shown is None else self._shown[0]
        if r.have - need <= (full * self.HARDLY / 100.0 if was == BAD
                             else 0.0):
            r.state, r.word = BAD, "Land" if r.near else "Not enough"
        elif self._turn:
            r.state = CARE
            r.word = ("Land" if r.near else "Turn back" if not r.coming
                      else "Little to spare" if r.long
                      and r.there >= r.reserve else "Under reserve")
        # With the current of a climb the time is told far too short: no
        # early notice from that. "Turn back" itself does not wait.
        elif not r.coming and r.rough != "climbing" and r.within < (
                self.SOON_S if was <= GOOD else self.NOT_SOON_S):
            r.state = CARE
            r.word = "Land soon" if r.near else "Turn back soon"
        else:
            r.state, r.word = GOOD, "Enough"
        return r

    def cell(self, now):
        """(volts in each cell, how many cells), or None."""
        volts = (self.facts or {}).get("volts")
        if not volts or not self.heard(now):
            return None
        cells = self.cells or self._guess(volts)
        return volts / cells, cells

    # Its figures hold only if it was full, and that is not known.
    DOUBTS = ("Not full", "Was it full?", "How many cells?")

    def ground(self, now):
        """(how it stands, word, sentence) of a battery on the ground."""
        r = self.battery(now)
        cell = self.cell(now)
        if r.called:
            return CARE, "Battery " + r.called, (
                "The plane itself calls its battery %s." % r.called)
        if r.left is None:
            return NONE, r.word, r.why
        if cell is None:
            return NONE, "Not known", "The plane does not tell its voltage."
        if not 3.0 <= cell[0] <= 4.40:
            return CARE, "Look at it", (
                "%.2f V is not what a cell has. Is the number of cells right?"
                % cell[0])
        fresh = r.left >= self.fill - 100.0 + self.FULL_LEFT
        # Whether what is left is enough depends on the next flight.
        enough = NONE if r.left > r.reserve and (
            self.fill >= self.FULL_LEFT) else CARE
        if self.typed:
            if fresh and self.fill == 100:
                return GOOD, "Full, as typed", "Counted from a full battery."
            told = "Counted from %d %%, as you typed" % self.fill
            return (CARE, "Not full, as typed", told + ".") if fresh else (
                enough, "Used, as typed",
                told + ", less what was used since.")
        if fresh and cell[0] >= self.FULL_V:
            volts = cell[0] * cell[1]
            more = next((n for n in self.MADE if n > cell[1]
                         and volts / n >= self.EMPTY_V), None)
            if not self.cells and more is not None:
                return CARE, "How many cells?", (
                    "As %d cells it would be full, as %d it has only %.2f V "
                    "in each. Type how many it has." % (
                        cell[1], more, volts / more))
            return GOOD, "Full", (
                "A full battery has about 4.2 V in each cell." + (
                    "" if self.cells else " MavGCS takes this one for %d "
                    "cells: if that is wrong, it is not full." % cell[1]))
        if self._was_full and (not fresh or cell[0] >= 4.0):
            return enough, "Used", (
                "It was full at the start, and what the plane has used since "
                "is counted.")
        if not fresh:
            return CARE, "Was it full?", (
                "The plane has used %.0f mAh since it was switched on, and "
                "that is counted as if it was full then. If it was not, type "
                "how full it is now." % self.facts["used"])
        return CARE, "Not full", (
            "A full battery has about 4.2 V in each cell. The plane counts as "
            "if it were full, so its figures would be too good. Charge it, or "
            "type how full it is.")

    def own_warning(self):
        """(how it stands, word, sentence): what the aircraft itself does
        about a low battery."""
        if any(n not in self.settings for n in WARNINGS):
            return NONE, "Not known", ("The plane has not told its settings "
                                       "for this yet.")
        volt, mah, crit_volt, crit_mah = (self.settings[n] for n in WARNINGS)
        if not any(v > 0 for v in (volt, mah, crit_volt, crit_mah)):
            return BAD, "Switched off", (
                "BATT_LOW_VOLT and BATT_LOW_MAH are 0. The plane will not "
                "warn you about a low battery, and will not come home by "
                "itself.")
        if any(n not in self.settings for n in ACTIONS):
            return NONE, "Not known", ("The plane has not told yet what it "
                                       "does when the battery is low.")
        told = []
        for name, v, m, act in (
                ("Low", volt, mah, _actions(self.settings)[0]),
                ("Critical", crit_volt, crit_mah,
                 _actions(self.settings)[1])):
            at = ["%.1f V" % v] * (v > 0) + ["%.0f mAh left" % m] * (m > 0)
            if at:
                told.append("%s at %s: %s." % (
                    name, " or ".join(at), act or "it only warns"))
        acts = any(a for a, v in zip(_actions(self.settings),
                                     (volt + mah, crit_volt + crit_mah))
                   if v > 0)
        return (GOOD if acts else CARE, "On" if acts else "Warns only",
                " ".join(told))

    def _route(self, m):
        """The places from here to the end of the mission and home, or None
        with the reason in m.why. `points` are (lat, lon, what, number)."""
        facts = self.facts
        points = facts["points"]    # and what the plane has with it, if read
        if facts["flying"] and m.kind == "plane" and facts["seq"] > 0:
            points = [p for p in points if p[3] >= facts["seq"]]
            # The last one stays the one it is on. That it is over, the
            # aircraft says by itself.
            if not points or facts.get("over"):
                m.word, m.why = "Flown", "The mission is flown to its end."
                return None
        start = facts["at"] if facts["flying"] else (
            facts["home"] or facts["at"])
        if start is None:
            m.why = "Where the plane is, is not known now."
            return None
        route = [start]
        for lat, lon, what, _, *more in points:
            route.append((lat, lon))
            if what in ("LOITER_TIME", "LOITER_TURNS", "LOITER_TO_ALT"):
                m.stays.append((what, more[0] if more else ()))
            if what == "LAND":
                m.end = "LAND"
                return route
            if what == "LOITER":        # it circles there until it is told
                m.end = "LOITER"
                break
        home = facts["home"] or (None if facts["flying"] else start)
        if home is None:
            m.why = "Where home is, is not known yet."
            return None
        return route + [home]

    def way(self):
        """(metres, how it ends) of the mission and the way home, whatever
        is known of the battery; or None."""
        if self.facts is None or not self.facts["points"]:
            return None
        m = SimpleNamespace(kind=self.facts["kind"], word="", why="",
                            end="RTL", stays=[])
        route = self._route(m)
        return None if route is None else (
            along(route, 1.0, None, None)[0], m.end)

    def mission(self, now):
        """The mission to its end, and home: a SimpleNamespace."""
        facts = self.facts
        m = SimpleNamespace(state=NONE, word="Not known", why="", metres=None,
                            seconds=None, need=None, land=None, wind="",
                            kind=None, end="RTL", amps=None, more=False,
                            reserve=self.reserve, stays=[], open=False,
                            again=False, moved=False)
        if facts is None:
            m.why = ("No plane is connected, so the mission is not counted.")
            return m
        if not facts["points"]:
            m.word = "None"
            m.why = "There is no mission that MavGCS knows."
            return m
        m.kind, m.more = facts["kind"], facts["more"]
        m.moved = bool(facts.get("moved"))
        # Parts that are flown once more, as far as they are still to come.
        m.again = any(not facts["flying"] or m.kind != "plane"
                      or number >= facts["seq"]
                      for number in facts.get("jumps", ()))
        r = self.battery(now)
        if r.left is None:
            m.why = r.why
            return m
        if r.flying:
            v, (m.amps, of) = self._airspeed(), self.flow()
            fresh = self._wind_at is not None and (now - self._wind_at
                                                   <= self.OLD_S)
            blows = ((facts["wind_from"], facts["wind"]) if fresh
                     else (None, None))
            m.wind = "with this wind" if fresh else "without counting wind"
        else:
            v, m.amps = self.cruise(), self.amps
            blows, m.wind = (None, None), "without counting wind"
            found = self.forecast_wind()
            if found and found[1] is not None:
                blows, m.wind = (found[1], found[0]), "with the forecast wind"
        if not v:
            m.why = ("How fast it flies is not known now." if r.flying else
                     "The speed that it cruises at is not known yet.")
            return m
        route = self._route(m)
        if route is None:
            return m
        m.metres, m.seconds = along(route, v, *blows)
        if m.seconds is None:
            m.state, m.word = BAD, "Too windy"
            m.why = "The wind is too strong for a part of it."
            return m
        for what, told in m.stays:
            # Seconds; or turns, and how wide if not as is usual for it.
            stay = (None if not told else told[0] if what == "LOITER_TIME"
                    else circling(told[0], abs(told[2]), v, *blows)
                    if what == "LOITER_TURNS" and told[2] else None)
            if stay is None:
                m.open = True
            else:
                m.seconds += stay
        if r.flying and (not m.amps or m.amps < 0.5):
            m.why = "The plane uses next to no current now."
            return m
        if r.flying and of == "now":
            m.why = "Counted once it has flown level for half a minute."
            return m
        if not m.amps or m.amps < 0.5:
            m.why = "Type the current that it flies with."
            return m
        m.need = 100.0 * m.amps * m.seconds / 3.6 / facts["capacity"]
        m.land = r.left - m.need
        m.reserve = max(self.reserve, 100.0 * (facts["low_mah"] or 0.0)
                        / facts["capacity"])
        m.state, m.word = ((BAD, "Not enough") if m.land <= 0.0 else
                           (CARE, "Take care") if m.land < m.reserve else
                           (GOOD, "Enough"))
        if m.state == GOOD and r.called:
            m.state, m.word = CARE, "Battery " + r.called
        if m.state == GOOD and (m.open or m.again):
            m.state, m.word = CARE, "Not all counted"
        if (m.state == GOOD and not r.flying
                and self.ground(now)[1] in self.DOUBTS):
            # Counted from a full battery, and it is not.
            m.state, m.word = CARE, "Only if it were full"
        return m

    # ---- the wind against the forecast ----

    def against_forecast(self, now):
        """(measured, how much more than forecast or None), or None."""
        measured = self.wind(now)
        if measured is None:
            return None
        found = self.forecast_wind()
        return measured, (measured - found[0]) if found else None

    def weather(self, now):
        """(how it stands, word, main sentence, the rest) - what the plane
        measures counts more than the forecast."""
        wall = time.time()
        cruise = self.cruise()
        measured = self.wind(now)
        state, why = judge(measured, cruise) if measured is not None else (
            NONE, "")
        facts = self.facts or {}
        where = (self.height(), cruise, wall, facts.get("takeoff"))
        if self.forecast is None:
            told = (NONE, "Not asked yet", "", "")
        elif self.forecast.old(wall):
            told = (NONE, "Old", "Asked %s: too long ago." % clock_of(
                self.forecast.asked_at), "Ask again.")
        elif self.in_use() is None:
            told = (NONE, "Another place", "This forecast is for a place "
                    "%.0f km from %s." % (
                        self.forecast.elsewhere(self._at) / 1000.0,
                        "here" if facts.get("at") else
                        "where the plane was last"), "Ask again.")
        else:
            told = self.forecast.advice(*where)
        if state > max(GOOD, told[0]):
            word = "Take care" if state == CARE else "Better not"
            rest = " ".join(told[2:]).strip()
            if self.in_use() is not None:
                # Its "best time" is not one with this wind.
                less = (self.against_forecast(now)[1] or 0.0) > 0.0
                rest = ("The forecast has less wind now. " * less
                        + self.forecast.gets_worse(*where)).strip()
            return (state, word, "%s: the plane measures %.0f km/h of wind."
                    % (word, measured * KMH), rest)
        return told

    def too_high(self):
        """It flies higher than the forecast has any wind for."""
        facts = self.facts or {}
        return bool(facts.get("flying") and (facts.get("height") or 0.0)
                    > Forecast.ABOVE and self.height() == HEIGHTS[-1])

    # ---- in one line each, for the AI Helper's own window ----

    def battery_line(self, now):
        """(how it stands, word, line)."""
        r = self.battery(now)
        if r.called and (not r.flying or r.word == "Battery " + r.called):
            return CARE, "Battery " + r.called, (
                "Battery: the plane itself calls it %s." % r.called
                if r.left is None else "Battery %.0f %% as counted, but the "
                "plane itself calls it %s.%s" % (
                    r.left, r.called, " %s within %s." % (
                        "Land" if r.near else "Turn back",
                        in_words(r.within)) if r.soon else ""))
        if r.left is None:
            return NONE, r.word, "Battery: " + r.why[0].lower() + r.why[1:]
        if not r.flying:
            state, word, _ = self.ground(now)
            if word == "How many cells?":
                line = ("if it has %d cells. Type how many it has."
                        % self.cell(now)[1])
            else:
                line = {
                    "Full": "It is full.",
                    "Full, as typed": "It is full, as typed.",
                    "Not full, as typed": "as you typed.",
                    "Used, as typed": "Counted from %d %%, as typed."
                    % self.fill,
                    "Not full": "It was not full.",
                    "Used": "It was full at the start.",
                    "Was it full?": "if it was full at the start.",
                    "Look at it": "Look at its voltage."}.get(
                        word, "Its voltage is not known.")
            return state, word, "Battery %.0f %%%s %s" % (
                r.left, "." if line[0].isupper() else ",", line)
        said = {
            "Turn back": "Turn back now, there is little to spare for the "
            "way home." if r.long else
            "Turn back now, or you use your reserve.",
            "Little to spare": "On its way home, with little to spare.",
            "Land": "Land now, you are using your reserve." if r.there is None
            or r.there > 0.0 else "Land now, it is counted as empty.",
            "Under reserve": "You will land under your reserve of %.0f %%."
            % r.reserve,
            "Not enough": "It is not enough to get home."
            if r.there is None or r.there <= 0.0 else
            "It is hardly enough to get home." if not self.facts["low_mah"]
            else "It reaches the plane's own limit of %.0f mAh before it is "
            "home." % self.facts["low_mah"]}.get(r.word)
        if said is None and r.within is None:
            said = r.why
        elif said is None:
            said = ("Land within %s." if r.near else "On its way home, with "
                    "%s to spare." if r.coming else
                    "Turn back within %s.") % in_words(r.within)
        return r.state, r.word, "Battery %.0f %%. %s" % (r.left, said)

    def weather_line(self, now):
        state, word, main, _ = self.weather(now)
        line = {"Not asked yet": "Weather: not asked yet.",
                "Old": "The forecast is old. Ask again.",
                "Another place": "The forecast is for another place. Ask "
                "again."}.get(word)
        if line is None:
            line = word + "." if word.startswith("Good until") else main
            found = self.against_forecast(now)
            if found is not None and found[1] is not None and (
                    found[1] >= self.MORE):
                line += " The wind is stronger than forecast."
        return state, word, line

    def in_short(self, now):
        """(how it stands, word) of both together."""
        battery, weather = self.battery_line(now), self.weather_line(now)
        if weather[0] > max(GOOD, battery[0]):
            return weather[:2]
        if battery[0] == GOOD:
            return GOOD, "All right"
        return battery[:2]

    # ---- warnings, to be said aloud ----

    HOLD_S = 3.0                # true for so long before it is said
    # And again after this, if it still stands.
    AGAIN_S = {"turn": 60.0, "land": 60.0, "home": 60.0}

    def _true(self, now):
        """The warnings that hold this moment, the most pressing first."""
        if not self.heard(now) or not self.facts["flying"]:
            return []
        found = []
        r = self.battery(now, held=False)       # it waits by itself
        if r.word == "Land":
            found.append(("land", "Battery. Land now."))
        elif (r.state == BAD and self.facts["low_mah"] and r.there
              and r.there > 0.0):
            # Not empty, but under the plane's own limit.
            found.append(("turn", "Battery. Turn back now.")
                         if not r.coming else
                         ("home", "Battery. The plane will reach its own "
                          "limit before it is home."))
        elif r.state == BAD:
            found.append(("home", "The wind is too strong to get home."
                          if r.word == "Too windy"
                          else "Battery. Not enough to get home."))
        elif r.word == "Turn back":
            found.append(("turn", "Battery. Turn back now."))
        else:
            if r.called:
                found.append((r.called, "Battery. The plane calls it %s."
                              % r.called))
            if r.soon:
                found.append(("soon", "Battery. %s within two minutes."
                              % ("Land" if r.near else "Turn back")))
        measured = self.against_forecast(now)
        if measured is not None:
            state = judge(measured[0], self.cruise())[0]
            if state == BAD:
                found.append(("gale", "The wind is very strong."))
            elif state == CARE:
                found.append(("wind", "The wind is strong. Take care."))
            if measured[1] is not None and measured[1] >= self.MUCH_MORE:
                found.append(("more", "The wind is stronger than forecast."))
        forecast, home = self.forecast, self.facts.get("home")
        if forecast is not None and not forecast.old(time.time()) and any(
                h.code in STORM
                for h in forecast.next_hours(time.time())[:2]):
            if self.in_use() is not None:
                found.append(("storm", "Thunderstorms are possible within "
                              "two hours."))
            elif home is not None and not forecast.elsewhere(home):
                # Far out, and it has to come back there.
                found.append(("storm", "Thunderstorms are possible at home "
                              "within two hours."))
        return found

    REST_S = 300.0              # gone for so long, it is news once more

    def to_say(self, now):
        """The sentence to say aloud now, or "". One at a time, and each
        once, until it has been gone for a while."""
        if not self.say:
            return ""
        true = dict(self._true(now))
        for key in list(self._stands):
            if key not in true:
                del self._stands[key]
        for key in list(self._said):
            if key in true:
                self._said[key][1] = now
            elif now - self._said[key][1] > self.REST_S:
                del self._said[key]
        for key, text in true.items():
            since = self._stands.setdefault(key, now)
            if now - since < self.HOLD_S:
                continue
            said = self._said.get(key)
            again = self.AGAIN_S.get(key)
            if said is None or again and now - said[0] >= again:
                self._said[key] = [now, now]
                return text
        return ""

    # ---- for Claude: never a place ----

    def told(self, now):
        """The lines that are sent when Claude is asked for an opinion."""
        r, m = self.battery(now), self.mission(now)
        lines = ["THE BATTERY"]
        if r.left is None:
            lines.append(r.why)
        else:
            lines.append("%.0f %% left of %.0f mAh; the pilot's reserve is "
                         "%d %%%s" % (
                             r.left, self.facts["capacity"], self.reserve,
                             "" if r.reserve <= self.reserve else
                             ", but the plane's own limit of %.0f %% is "
                             "higher and counts" % r.reserve))
            cell = self.cell(now)
            if cell is not None:
                lines.append("%.2f V in each of %d cells" % cell + (
                    "" if self.cells else
                    " (MavGCS's guess at how many it has)"))
            if self.typed:
                lines.append(
                    "the pilot typed that it was %d %% full, and %.0f mAh "
                    "were used since" % (self.fill, max(
                        0.0, self.facts["used"] - (self._used_then or 0.0))))
            if not r.flying:
                lines.append("on the ground: " + self.ground(now)[1])
            elif r.there is None:
                lines.append("the way home: %s. %s" % (r.word, r.why))
            else:
                lines.append(
                    "the way home: %.1f km, %.0f min, needs %.0f %%, there "
                    "with %.0f %%. MavGCS says: %s" % (
                        self.facts["dist"] / 1000.0, r.home_s / 60.0, r.need,
                        r.there, r.word))
                keep = ("half of the way home once more" if r.long
                        else "the reserve")
                lines.append(
                    "even if it turns back now it does not keep " + keep
                    if r.within <= 0.0 else
                    "to keep %s it must turn back within %s%s" % (
                        keep, in_words(r.within),
                        "" if r.away is None else "; flying straight away "
                        "from home, within " + in_words(r.away)))
                lines.append("it is %s now" % (
                    "flying away from home" if r.going > 0 else
                    "flying towards home" if r.coming else
                    "coming nearer to home, but not on its way there"
                    if r.going < 0 else
                    "staying at this distance"))
                lines.append("counted with %.1f A: %s" % (
                    self.flow()[0], self.FLOWS[self.flow()[1]].replace(
                        "you", "the pilot")))
                if r.rough:
                    lines.append("only a rough figure: it has not flown "
                                 "level for 20 seconds yet")
            lines.append("not counted: a climb, circling before the landing, "
                         "a change of the wind")
            state, word, text = self.own_warning()
            lines.append("the plane's own low battery warning: %s. %s" % (
                word, text))
        if r.called:
            lines.append("the plane itself calls its battery " + r.called)
        lines += ["", "THE MISSION, TO ITS END AND HOME"]
        if m.metres is None:
            lines.append(m.why)
        else:
            lines.append("%s; %.1f km%s" % (
                "as sent to the plane" if m.kind == "plane"
                else "drawn, not sent yet",
                m.metres / 1000.0, "" if m.seconds is None else
                ", %.0f min %s" % (m.seconds / 60.0, m.wind)))
            if m.more:
                lines.append("it has commands in it that are not counted")
            if m.again:
                lines.append("it repeats a part of itself, and that is not "
                             "counted")
            if m.open:
                lines.append("it circles on the way, and that is not counted")
            if m.end == "LOITER":
                lines.append("it circles at the last point until the pilot "
                             "calls it home, and that is not counted")
            if m.moved:
                lines.append("the pilot has changed a waypoint and not sent "
                             "it yet: counted as the plane has it")
            lines.append(m.why if m.land is None else
                         "needs %.0f %%, would land with %.0f %%. MavGCS "
                         "says: %s" % (m.need, m.land, m.word))
        lines += ["", "THE WIND AND THE WEATHER (km/h)"]
        cruise = self.cruise()
        lines.append("the plane cruises at %.0f" % (cruise * KMH) if cruise
                     else "the plane's cruise speed is not known")
        measured = self.against_forecast(now)
        if measured is not None:
            lines.append("the plane measures %.0f of wind now%s" % (
                measured[0] * KMH, "" if measured[1] is None else
                ", %+.0f against the forecast" % (measured[1] * KMH)))
        wall = time.time()
        if self.forecast is None:
            lines.append("no forecast was asked for")
        elif self.in_use() is None:
            lines.append("the forecast is %s" % (
                "too old" if self.forecast.old(wall) else
                "for another place, so it is not told"))
        else:
            height, facts = self.height(), self.facts or {}
            lines.append("forecast, asked %s; it is %s now" % (
                clock_of(self.forecast.asked_at), clock_of(wall)))
            lines.append("hour from; wind at %d m; gusts at the ground; "
                         "chance of rain %%; WMO weather code" % height)
            for when, wind, h, _ in self.forecast.rows(
                    height, cruise, wall, facts.get("takeoff")):
                lines.append("%s; %s; %s; %s; %s" % (
                    "now" if when is None else clock_of(when), *(
                        "-" if v is None else "%.0f" % v for v in (
                            None if wind is None else wind * KMH,
                            None if h.gust is None else h.gust * KMH,
                            h.rain, h.code))))
            if self.too_high():
                lines.append("the plane flies at %.0f m, higher than the "
                             "forecast goes" % facts["height"])
        return lines
