"""Link by distance: how much of what the aircraft sent was lost at which
distance, on this flight and on the ones before from the same place.

Drawn and agreed on 2026-12-31. It remembers and does not reckon: tried on a
simulated radio, a limit worked out from one flight was wrong by twice (from
the strength of the signal) to twenty times and more (from what was lost),
while the average of earlier flights, kilometre by kilometre, was right to
one kilometre. So nothing here is a forecast of a radio, and it says so.

Nothing in this file can reach the aircraft. What is kept, in the settings on
this computer, is the place where the flights began, rounded to about a
kilometre, and figures; never a track.
"""

import math
import time
from collections import deque, namedtuple

from conditions import BAD, CARE, GOOD, NONE, leg

KM = 1000.0
Told = namedtuple("Told", "state big small line line_state")
Stretch = namedtuple("Stretch", "first end")    # end None: to the last known
Before = namedtuple("Before", "lost flights")   # percent, on average


def number(value, low, high):
    """A figure of the settings file, which may have been edited by hand."""
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not low <= value <= high):
        raise ValueError(value)
    return value


def percent(arrived, lost):
    return 100.0 * lost / (arrived + lost) if arrived + lost > 0 else None


def far_words(metres):
    return "%.1f km" % (metres / KM)


class Flight:
    """One flight, second by second, from takeoff to landing."""

    SETTLED = 90        # seconds after which the meter changes none any more
    GAP_S = 120         # of silence that is spread along the way between
    LAST_S = 30         # of silence that counts for where it was heard last
    LEAST_S = 10        # in a kilometre, before a figure is made of it

    def __init__(self, home, day):
        # The radio stands where it took off, also when home is moved later.
        self.home, self.day = home, day
        self.simulated = False
        self.good = self.far = None     # metres
        self.record = None              # what is kept of it, once it is
        self.over = False
        self._sums = {}                 # km: [arrived, lost, seconds]
        self._seconds = deque()         # [a second of the meter, metres]
        self._last = None               # where it was known to be last,
        self._gap = []                  # and the seconds since, of the above
        self._behind = deque(maxlen=int(self.LEAST_S))

    @staticmethod
    def _put(sums, second, metres):
        arrived, lost = second[1], second[2] + second[3]
        if arrived + lost > 0:
            km = sums.setdefault(int(metres // KM), [0.0, 0.0, 0])
            km[0] += arrived
            km[1] += lost
            km[2] += 1

    def add(self, second, metres, good):
        """`second` is the meter's own list for it, and not a copy: what was
        lost in a silence is known only once the aircraft is heard again.
        `metres` is None while it is not known where it is."""
        pair = [second, metres]
        if metres is None:
            if self._last is None:
                return
            self._gap.append(pair)
            self._seconds.append(pair)
            if len(self._gap) > self.GAP_S:
                # Too long to say where all of it was.
                self._end_gap()
                self._last = None
            return
        for i, silent in enumerate(self._gap):
            silent[1] = self._last + (metres - self._last) * (i + 1) / (
                len(self._gap) + 1)
        self._gap, self._last = [], metres
        self._seconds.append(pair)
        self.far = max(self.far or 0.0, metres)
        self._behind.append(metres)
        if good and len(self._behind) == self._behind.maxlen:
            # The meter goes back ten seconds: the least of them.
            self.good = max(self.good or 0.0, min(self._behind))
        while len(self._seconds) > self.SETTLED:
            self._put(self._sums, *self._seconds.popleft())

    def _end_gap(self):
        """A link that breaks for good breaks where it was heard last."""
        for _ in range(len(self._gap) - self.LAST_S):
            self._seconds.pop()
        for silent in self._gap[:self.LAST_S]:
            silent[1] = self._last
        self._gap = []

    def by_km(self):
        """{km: (arrived, lost)} of those with enough seconds."""
        sums = {km: list(s) for km, s in self._sums.items()}
        for second, metres in self._seconds:
            if metres is not None:
                self._put(sums, second, metres)
        for second, _ in self._gap[:self.LAST_S]:
            self._put(sums, second, self._last)
        return {km: (s[0], s[1]) for km, s in sums.items()
                if s[2] >= self.LEAST_S}


class Reach:
    """This flight, and what is remembered of the ones before."""

    KEY = "link_by_distance"
    PLACE_M = 2000.0        # home so near is the same place
    PLACES = 20
    EACH = 10               # flights, for each kilometre
    LANDED_S = 10.0         # on the ground so long, the flight is over
    BACK_S = 3600.0         # connected again within this, it goes on
    SOON_M, NOT_SOON_M = 500.0, 700.0
    AGAIN_M = 1000.0        # so far back, and "soon" can be again

    def __init__(self, quality, load=None, save=None):
        """`quality` is the link's meter (ai_helper.LinkQuality)."""
        self._quality = quality
        self._save = save or (lambda _key, _value: None)
        self.flight = None
        self.home = None            # of the aircraft on the link now
        self.metres = None          # how far it is from there, if heard now
        self.last_metres = None
        self.flying = False
        self.simulated = False
        self.soon = False
        self._been = None           # where the weak part began that it was in
        self._said = False
        self._closed = False        # the link, since that flight
        self._down_at = self._at = None
        self._memory = {}           # what it says, and of which flights
        self._seen = None
        try:
            self.places = self._read((load() if load else {}).get(self.KEY))
        except Exception:
            self.places = []

    # ---- what is kept ----

    @staticmethod
    def _read(kept):
        """The places of the settings file, without what is not one."""
        places = []
        for raw in kept if isinstance(kept, list) else []:
            try:
                place = {"lat": number(raw["lat"], -90, 90),
                         "lon": number(raw["lon"], -180, 180),
                         "simulated": raw.get("simulated") is True,
                         "far": number(raw.get("far", 0), 0, 1e7),
                         "flights": []}
                for flight in raw["flights"]:
                    parts = [p.split(":") for p in flight["km"].split()]
                    by_km = {}
                    for km, figures in parts:
                        came, lost = figures.split("/")
                        by_km[int(number(int(km), 0, 9999))] = (
                            number(int(came), 0, 1e9),
                            number(int(lost), 0, 1e9))
                    place["flights"].append({
                        "day": str(flight["day"])[:10], "by_km": by_km,
                        "good": number(flight.get("good", 0), 0, 1e7),
                        "far": number(flight.get("far", 0), 0, 1e7)})
            except (KeyError, TypeError, ValueError, AttributeError,
                    OverflowError):
                continue
            places.append(place)
        return places

    def _write(self):
        self._save(self.KEY, [{
            "lat": p["lat"], "lon": p["lon"], "simulated": p["simulated"],
            "far": round(p["far"]), "flights": [{
                "day": f["day"], "good": round(f["good"]),
                "far": round(f["far"]), "km": " ".join(
                    "%d:%d/%d" % (km, round(came), round(lost))
                    for km, (came, lost) in sorted(f["by_km"].items()))}
                for f in p["flights"]]} for p in self.places])

    def place(self):
        """What is remembered of here, or None."""
        home = self._from()
        if home is None:
            return None
        simulated = (self.flight.simulated if self.flight is not None
                     else self.simulated)
        near = [(leg((p["lat"], p["lon"]), home)[0], i)
                for i, p in enumerate(self.places)
                if p["simulated"] == simulated]
        near = min(near, default=None)
        return (self.places[near[1]] if near is not None
                and near[0] <= self.PLACE_M else None)

    def _from(self):
        return self.home if self.flight is None else self.flight.home

    def keep(self):
        """The flight is over, or the link is closed, or MavGCS is. What is
        kept already of the same flight is replaced."""
        flight = self.flight
        if flight is None or flight.over:
            return
        by_km = flight.by_km()
        if not by_km:
            return
        place = self.place()
        if place is None:
            place = {"lat": round(flight.home[0], 2),
                     "lon": round(flight.home[1], 2),
                     "simulated": flight.simulated, "far": 0, "flights": []}
        # The place flown from last is the first, and the last one goes.
        self.places = ([place] + [p for p in self.places if p is not place]
                       )[:self.PLACES]
        record = {"day": flight.day, "by_km": by_km,
                  "good": flight.good or 0.0, "far": flight.far or 0.0}
        place["far"] = max(place["far"], record["far"])
        flights = [record] + [f for f in place["flights"]
                              if f is not flight.record]
        # The last ten of each kilometre: short flights near the field do
        # not push out the few that went far.
        counted, stay = {}, []
        for f in flights:
            if any(counted.get(km, 0) < self.EACH for km in f["by_km"]):
                stay.append(f)
            for km in f["by_km"]:
                counted[km] = counted.get(km, 0) + 1
        place["flights"] = stay
        flight.record = record
        self._write()

    def forget(self):
        """The flights before, from here: another radio, another antenna."""
        place = self.place()
        if place is not None:
            self.places = [p for p in self.places if p is not place]
            self._write()
        if self.flight is not None and not self.flying:
            self.flight.over = True     # nor is this one kept any more

    # ---- the seconds ----

    def second(self, facts, now):
        """Once a second, with what the main window knows, after the meter
        has had the same second."""
        seen = self._quality.newest()
        # Its place stays known after the link is closed, its height does not.
        self.home = facts["home"] if facts["takeoff"] is not None else None
        self.simulated = self.simulated or bool(facts.get("simulated"))
        ago = facts["heard_ago"]
        heard = ago is not None and ago < self._quality.SILENT_S
        self.flying = bool(facts["flying"])
        if self.flying:
            self._down_at = None
            if self._closed and self.home is None:
                # Which flight this is, is not known yet.
                self.metres, self.soon = None, False
                return
            self._in_the_air(now)
        elif heard and self.flight is not None and not self.flight.over:
            if self._down_at is None:
                self._down_at = now
            if now - self._down_at >= self.LANDED_S:
                self.keep()
                self.flight.over = True
        if (self.flight is not None and not self.flying and self.flight.over
                and (self._closed or self.home is not None and leg(
                    self.flight.home, self.home)[0] > self.PLACE_M)):
            # Another aircraft maybe, or it stands somewhere else now.
            self.flight = None
        home, at = self._from(), facts["at"]
        self.metres = (None if home is None or at is None
                       else leg(home, at)[0])
        if self.metres is not None:
            self.last_metres = self.metres
        if not self.flying or self.flight is None:
            self.soon = False
            return
        self._at, self._closed = now, False
        if self.simulated and not self.flight.simulated:
            if self.flight.record is not None:
                # That one was a real flight, on the link before this one.
                self.flight.over = True
                self._in_the_air(now)
                if self.flight is None:
                    return
            self.flight.simulated = True
        if seen is not None and seen is not self._seen:
            word = self._quality.word(True, ago, now)[0]
            # In a silent second it is only known where it was before.
            self.flight.add(seen, None if seen[4] else self.metres,
                            word == "Good")
        self._seen = seen
        self._look_ahead()

    def _in_the_air(self, now):
        """Which flight this is. The one before the link was closed goes on,
        if that was not long ago; and home may be moved in the air."""
        flight = self.flight
        if flight is not None and not flight.over and (
                not self._closed or now - self._at <= self.BACK_S
                and leg(flight.home, self.home)[0] <= self.PLACE_M):
            return
        self.keep()         # one that was never seen to land
        self.flight = (None if self.home is None else
                       Flight(self.home, time.strftime("%Y-%m-%d")))
        self.soon = self._said = False
        self._been = None

    def _look_ahead(self):
        """Whether the part that was weak before begins soon."""
        if self.metres is None:
            return
        weak = self.weak(int(self.metres // KM))
        if weak is None or self.metres >= weak.first * KM:
            self.soon = False
            if weak is not None:
                self._been = weak.first
            return
        ahead = weak.first * KM - self.metres
        if ahead > self.AGAIN_M or self._been != weak.first:
            self._been = None
        self.soon = self._been is None and ahead <= (
            self.NOT_SOON_M if self.soon else self.SOON_M)

    def to_say(self):
        """To be said aloud, once in a flight."""
        if not self.soon or self._said:
            return ""
        self._said = True
        return "Link soon weak."

    def link_closed(self):
        self.keep()
        self.home = self.metres = self.last_metres = self._down_at = None
        self.simulated = self.flying = self.soon = False
        self._closed = True

    # ---- what is made of it ----

    def flights(self, last=False):
        """Those before, of this place, the newest first; with `last` also
        the one that has just ended."""
        place, flight = self.place(), self.flight
        mine = (None if flight is None or last and flight.over
                else flight.record)
        return [] if place is None else [
            f for f in place["flights"] if f is not mine]

    def before(self, last=True):
        """{km: Before}: each flight counts the same, however long it was
        there. On the ground the one that has just ended is one of them, but
        not beside its own bars (`last`)."""
        flights = self.flights(last)
        of, found = self._memory.get(last, ([], {}))
        if len(of) != len(flights) or any(
                a is not b for a, b in zip(of, flights)):
            found = {}
            for flight in flights:
                for km, figures in flight["by_km"].items():
                    lost = percent(*figures)
                    if lost is not None and len(
                            found.setdefault(km, [])) < self.EACH:
                        found[km].append(lost)
            self._memory[last] = flights, {
                km: Before(sum(l) / len(l), len(l))
                for km, l in found.items() if l}
            return self._memory[last][1]
        return found

    def weak(self, km):
        """The next stretch from this kilometre on that was weak before,
        each kilometre of it."""
        before = self.before()
        limit = self._quality.WEAK_PCT
        first = next((k for k in sorted(before)
                      if k >= km and before[k].lost >= limit), None)
        if first is None:
            return None
        while first - 1 in before and before[first - 1].lost >= limit:
            first -= 1                  # it is in the middle of it
        last = first
        while last + 1 in before and before[last + 1].lost >= limit:
            last += 1
        return Stretch(first, None if last == max(before) else last + 1)

    def _so_it_was(self, there, kms, weak, how):
        """`how` it was before in these kilometres, said of the flights that
        got to the kilometre `there`: if it is true of each of them."""
        every = self.flights(True)
        flights = [f["by_km"] for f in every if there in f["by_km"]
                   ][:self.EACH]
        for by_km in flights:
            for lost in (percent(*by_km[k]) for k in kms if k in by_km):
                if lost is not None and (
                        lost >= self._quality.WEAK_PCT) != weak:
                    return "On average, your flights from here were %s." % how
        count, all_ = len(flights), len(flights) == len(every)
        return "On %s from here it was %s." % (
            ("your last flight" if all_ else "an earlier flight")
            if count == 1 else ("your last %d flights" if all_ else
                                "%d earlier flights") % count, how)

    def _memory_told(self, metres):
        """(a sentence, and a few words) on what is known from before."""
        before = self.before()
        if not before:
            return ("Nothing is known yet from farther out: this is the first "
                    "flight remembered from here.",
                    "Farther out is not known yet.")
        if metres >= (max(before) + 1) * KM:
            return ("Nothing is known yet from farther out.",
                    "Farther out is not known yet.")
        here = int(metres // KM)
        weak = self.weak(here)
        if weak is None:
            last = max(before)
            out = far_words(min((last + 1) * KM, max(
                f["far"] for f in self.flights(True) if last in f["by_km"])))
            how = "up to %s" % out
            if any(before[k].lost >= self._quality.WEAK_PCT for k in before):
                how = "from %d km up to %s" % (here, out)   # nearer it was
            else:
                here = 0
            return (self._so_it_was(last, range(here, last + 1), False,
                                    "not weak " + how),
                    "not weak before %s." % how)
        kms = range(weak.first, weak.end or max(before) + 1)
        if weak == Stretch(0, None):
            how = on = "all the way"
        elif weak.end is None:
            how = "from %d km" % weak.first
            on = how + " on"
        else:
            how = on = "between %d and %d km" % weak
        return (self._so_it_was(weak.first, kms, True, "weak " + on),
                "weak %s before." % how)

    def told(self, connected, heard_ago, now):
        """How it stands: for the top of the window, and for the line in the
        AI Helper."""
        quality = self._quality
        if not connected:
            return Told(NONE, "Connect to the plane first",
                        "Below is your last flight." if self.flight is not None
                        else "Distances count from its home.", "", NONE)
        if heard_ago is None:
            return Told(NONE, "Waiting for the plane",
                        "Nothing was heard from it yet.", "", NONE)
        if heard_ago >= quality.SILENT_S:
            if not self.flying or self.last_metres is None:
                return Told(BAD, "No signal",
                            "Nothing is heard from the plane.", "", NONE)
            where = "Last heard %s from home." % far_words(self.last_metres)
            return Told(BAD, "No signal",
                        where + " " + self._memory_told(self.last_metres)[0],
                        where, CARE)
        if self._from() is None:
            return Told(NONE, "Home is not known yet",
                        "Distances count from it.", "", NONE)
        if not self.flying:
            sentence, short = self._memory_told(0.0)
            known = bool(self.before())
            return Told(NONE, "On the ground", sentence if known else
                        "Nothing is known yet from earlier flights.",
                        short[:1].upper() + short[1:] if known else "", NONE)
        if self.metres is None:
            return Told(NONE, "Not known", "Where the plane is, is not known "
                        "now.", "", NONE)
        word = quality.word(True, heard_ago, now)[0]
        lost, at = quality.lost(now), far_words(self.metres)
        if lost is None:
            return Told(NONE, "Measuring...", "It takes a few seconds.", "",
                        NONE)
        sentence, short = self._memory_told(self.metres)
        now_there = "%s now, %s" % (at, short) if short[0].islower() else (
            "%s now. %s" % (at, short))
        if word == "Weak":
            good = self.today("good")
            if good is not None and (good >= self.metres
                                     or far_words(good) == at):
                good = None         # that says nothing of here
            here = "You are at %s and %.0f %% is lost." % (at, lost)
            if good is not None:
                return Told(CARE, "Weak here", "%s It was good up to %s today."
                            % (here, far_words(good)),
                            "%s now, good up to %s today."
                            % (at, far_words(good)), CARE)
            return Told(CARE, "Weak here", here + (
                " " + sentence if self.before() else ""), now_there, CARE)
        if self.soon:
            return Told(CARE, "Soon weak", "You are at %s. %s" % (
                at, sentence), "Soon weak: " + now_there, CARE)
        if word == "Good":
            return Told(GOOD, "Good here", "You are at %s. %s" % (
                at, sentence), now_there, NONE)
        return Told(CARE, "Fair here", "You are at %s and %.0f %% is lost. %s"
                    % (at, lost, sentence), now_there, NONE)

    def today(self, what):
        """The farthest of today, `what` being "good" or "far"; or None."""
        flight, day = self.flight, time.strftime("%Y-%m-%d")
        found = [f[what] for f in self.flights() if f["day"] == day]
        if flight is not None and flight.day == day:
            found.append(getattr(flight, what) or 0.0)
        return max(found, default=0.0) or None

    def farthest(self):
        place = self.place()
        return max(0 if place is None else place["far"],
                   0 if self.flight is None else self.flight.far or 0) or None

    ROWS, MOST = 6, 10

    def table(self):
        """[(from km, to km, percent now or None, percent before or None,
        whether the aircraft is there)], in steps that give ten at most."""
        now = {} if self.flight is None else self.flight.by_km()
        before = self.before(False)
        here = (int(self.metres // KM) if self.metres is not None
                and self.flying else None)
        last = max(list(now) + list(before) + [here or 0, self.ROWS - 1]) + 1
        step = next((s for s in (1, 2, 5, 10, 20, 50, 100)
                     if last <= s * self.MOST), last)
        rows = []
        for low in range(0, max(last, step * self.ROWS), step):
            kms = range(low, low + step)
            mine = [now[k] for k in kms if k in now]
            old = [before[k].lost for k in kms if k in before]
            rows.append((low, low + step,
                         percent(sum(m[0] for m in mine),
                                 sum(m[1] for m in mine)),
                         sum(old) / len(old) if old else None,
                         here is not None and here in kms))
        return rows

    def remembered(self):
        """(how many flights that are over, whether of the simulator)"""
        place = self.place()
        count = 0 if place is None else len(place["flights"])
        if (self.flight is not None and not self.flight.over
                and self.flight.record is not None and count):
            count -= 1
        return count, (self.flight.simulated if self.flight is not None
                       else self.simulated)
