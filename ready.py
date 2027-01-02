""""Ready to fly?": what MavGCS can see before a takeoff, line by line.

Drawn and agreed on 2026-12-31. It only ever tells: nothing here can reach
the aircraft, it does not arm it, and it does not keep the pilot from arming
it. What another window of the AI Helper judges already - the battery, the
weather, the link - is taken from there, so that no two of them differ.

Green is fine, orange is to be looked at first, red is not ready. Grey is
for the pilot to know and no more: what is switched off on purpose is grey.
"""

import time
from collections import namedtuple

from conditions import (BAD, CARE, GOOD, KMH, NONE, REASONS, clock_of, leg,
                        lower_first)

# `unseen`: why a line says nothing. WAITS: the aircraft has not said yet.
# BLIND: MavGCS cannot see it, now or at all.
WAITS, BLIND = "waits", "blind"
Row = namedtuple("Row", "name state word text unseen", defaults=("",))

# What the aircraft says of itself in SYS_STATUS.
PREARM = 0x10000000             # MAV_SYS_STATUS_PREARM_CHECK
GPS_BIT, FENCE_BIT, BATTERY_BIT = 0x20, 0x100000, 0x2000000
TERRAIN_BIT = 0x400000
# Without these it flies, only with less: terrain data, logging, rangefinder.
LESS = TERRAIN_BIT | 0x1000000 | 0x100

FRESH_S = 15.0                  # the slowest of it comes every few seconds
SILENT_S = 5.0                  # as in the rest of the AI Helper
REASON_S = 65.0                 # two rounds of reasons, 30 s apart
FAR_HOME_M = 200.0
SOON_S = 3600.0                 # worse weather so soon is worth a look
SPARE_S = 1800.0                # or so long after the mission
AIR_KM, AIR_M = 5.0, 1000.0     # another aircraft so near is worth one


def prearm(present, enabled, health):
    """1: it says that it can be armed. 0: that it cannot. 2: its own checks
    are all switched off - then it has nothing to say, and that looks like 0
    but for the missing "enabled" (GCS::update_sensor_status_flags). 3: this
    one never tells it."""
    if not present & PREARM:
        return 3
    if health & PREARM:
        return 1
    return 0 if enabled & PREARM else 2


def some(count, what):
    return "%d %s%s" % (count, what, "" if count == 1 else "s")


def listed(names):
    """"Battery, weather and mission"."""
    names = [lower_first(n) for n in names]
    told = " and ".join(([", ".join(names[:-1])] if names[1:] else [])
                        + names[-1:])
    return told[:1].upper() + told[1:]


class Check:
    """One look at everything. `known` is what the AI Helper's window goes
    by, `seen` what only the main window knows (MainWindow._helper_check),
    and `weather` the asking for it (weather_online.Weather)."""

    def __init__(self, helper, known, seen, weather, sensors, nearby, now):
        self.helper, self.watch = helper, helper.watch
        self.known, self.seen, self.weather = known, seen, weather
        self._names, self._nearby, self._now = sensors, nearby, now

    def fresh(self, name):
        last = self.helper.flight.reading(name)
        return (None if last is None or self._now - last[1] > FRESH_S
                else last[0])

    def rows(self):
        return [self.autopilot(), self.gps(), self.sensors(), self.battery(),
                self.sky(), self.mission(), self.fence(), self.home(),
                self.failsafe(), self.link(), self.air()]

    # ---- the lines, in their order ----

    def reasons(self):
        """What it said last of why it cannot be armed."""
        said = self.helper.reasons
        if not said or self._now - said[-1][0] > REASON_S:
            return []
        return [text for _, text in said]

    def autopilot(self):
        ready = self.fresh("ready")
        if self.seen["armed"]:
            return Row("Autopilot", GOOD, "Armed", "It is armed already: "
                       "stay clear of the propeller.")
        if ready is None:
            return Row("Autopilot", NONE, "Not known", "The plane has not "
                       "said yet whether it can be armed.", WAITS)
        if ready == 1:
            return Row("Autopilot", GOOD, "Ready to arm",
                       "The plane says so itself.")
        if ready == 2:
            return Row("Autopilot", NONE, "Its checks are off", "The plane "
                       "is set to be armed without checking itself.", BLIND)
        if ready == 3:
            return Row("Autopilot", NONE, "Not known", "This plane does not "
                       "tell whether it can be armed.", BLIND)
        said = self.reasons()
        return Row("Autopilot", BAD, "Not ready to arm",
                   "It says: " + ". ".join(said) if said else
                   "It has not said why yet.")

    def gps(self):
        fix, satellites, hdop = map(self.fresh, ("fix", "satellites",
                                                 "hdop"))
        if fix is None:
            return Row("GPS", NONE, "Not known", "Nothing was heard of it "
                       "yet.", WAITS)
        told = ", ".join(
            ([] if satellites is None else ["%d satellites" % satellites])
            + ([] if hdop is None or hdop >= 99.0 else ["HDOP %.1f" % hdop]))
        told += "." if told else ""
        wait = " Give it a minute under open sky."
        if fix < 3:
            return Row("GPS", BAD, "No position", (told + wait).strip())
        # The same limits as in the main window's row of systems.
        weak = (satellites is not None and satellites < 6
                or hdop is not None and hdop > 1.4)
        blamed = (not self.seen["armed"] and self.fresh("ready") == 0
                  and any("GPS" in r.upper() for r in self.reasons()))
        if weak:
            return Row("GPS", BAD if blamed else CARE, "Weak", told + wait)
        if blamed or int(self.fresh("faulty") or 0) & GPS_BIT:
            return Row("GPS", BAD, "Not good yet", (
                told + " The plane itself is not content with it yet."
                ).strip())
        return Row("GPS", GOOD, "Good", told or "It has a position.")

    def sensors(self):
        faulty = self.fresh("faulty")
        if faulty is None:
            return Row("Sensors", NONE, "Not known", "The plane has not said "
                       "yet how they are.", WAITS)
        faulty = int(faulty) & ~GPS_BIT         # that has its own line
        names = [name for bit, name in self._names if faulty & bit]
        if not names:
            return Row("Sensors", GOOD, "Good", "None is reported as faulty.")
        if not any(faulty & bit & ~TERRAIN_BIT for bit, _ in self._names):
            # No sensor: it has no height of the ground for where it is
            # (AP_Terrain::update), as everywhere that none was loaded for.
            # With a mission that needs it, it does not let itself be armed.
            return Row("Sensors", GOOD, "Good", "None is reported as faulty. "
                       "The plane has no terrain data yet.")
        bad = any(faulty & bit & ~LESS for bit, _ in self._names)
        return Row("Sensors", BAD if bad else CARE,
                   "Faulty" if bad else "Look at it",
                   "Reported as faulty: %s." % ", ".join(names))

    def battery(self):
        watch, now = self.watch, self._now
        state, word, why = watch.ground(now)
        r, cell = watch.battery(now), watch.cell(now)
        if int(self.fresh("faulty") or 0) & BATTERY_BIT and not r.called:
            return Row("Battery", CARE, "Look at it", "The plane says that "
                       "it is low by its own limit, or that its battery "
                       "monitor does not work.")
        if r.left is None or cell is None:
            return Row("Battery", state, word, why,
                       "" if state >= CARE else BLIND)
        volts = "%.1f V." % self.watch.facts["volts"]
        if word == "Not full":
            return Row("Battery", state, word, volts + " Charge it, or type "
                       "how full it is.")
        if r.called or word in watch.DOUBTS or word == "Look at it":
            return Row("Battery", state, word, why)
        told = "%.0f %%, %s" % (r.left, volts)
        m = watch.mission(now)
        # A landing, wherever that is, ends the mission: no way home after it.
        then = "its landing" if m.end == "LAND" else "the way home"
        if m.word == "Enough":
            return Row("Battery", GOOD, word if state == GOOD else "Enough",
                       told + " Enough for the mission and %s." % then)
        said = {
            "Not enough": "It is not enough for the mission and %s." % then,
            "Too windy": "The wind is too strong for a part of the mission.",
            "Take care": "You would land with less than your reserve of "
            "%.0f %%." % m.reserve,
            "Not all counted": "Not all of the mission can be counted."}.get(
                m.word)
        if said is not None:
            return Row("Battery", m.state, m.word, told + " " + said)
        if m.word != "None" and m.why:
            told += (" Not counted whether it is enough for the mission: "
                     + lower_first(m.why))
        return Row("Battery", state, word, told)

    def sky(self):
        """The weather: never asked for from here."""
        watch, name = self.watch, "Weather"
        state, word, main, rest = watch.weather(self._now)
        if state == NONE:
            if self.weather is not None and self.weather.asked is not None:
                return Row(name, NONE, "Asking...", "The answer comes in a "
                           "moment.", BLIND)
            if self.weather is not None and self.weather.problem:
                return Row(name, NONE, "No answer", self.weather.problem,
                           BLIND)
            if word == "Not asked yet":
                main = "Weather... in the AI Helper asks for it."
            return Row(name, NONE, word, (
                main + (" " + rest if word in ("Old", "Another place")
                        else "")).strip(), BLIND)
        if state != GOOD:
            why = main.partition(": ")[2] or main
            return Row(name, state, word, (why[:1].upper() + why[1:] + " "
                                           + rest).strip())
        wall, height = time.time(), watch.height()
        takeoff = (watch.facts or {}).get("takeoff")
        change = watch.forecast.change(height, watch.cruise(), wall, takeoff)
        if change is not None:
            when, turned, why, wind, gust = change
            m = watch.mission(self._now)
            if when - wall < max(SOON_S, (m.seconds or 0.0) + SPARE_S):
                told = REASONS[why][:1].upper() + REASONS[why][1:] + "."
                if why == "wind" and wind is not None:
                    told = "The wind at %d m grows to %.0f km/h%s." % (
                        height, wind * KMH, "" if gust is None or gust <= wind
                        else ", with gusts of %.0f km/h" % (gust * KMH))
                return Row(name, turned, "%s from %s" % (
                    "Take care" if turned == CARE else "Better not",
                    clock_of(when)), told)
        wind = watch.forecast_wind()
        rain = next((h.rain for h in watch.forecast.next_hours(wall)[:1]),
                    None)
        told = "" if wind is None else "Wind at %d m: %.0f km/h." % (
            height, wind[0] * KMH)
        if rain is not None:
            told += " Rain: %.0f %%." % rain if rain >= 1.0 else " No rain."
        return Row(name, state, word, told.strip() or main)

    def mission(self):
        seen, name = self.seen, "Mission"
        count, drawn = seen["sent"], seen["drawn"]
        aboard = seen.get("aboard")     # None: the plane does not say
        if not count and not drawn:
            return Row(name, NONE, "None", "MavGCS knows of none. Read on "
                       "the map shows what the plane has.")
        if drawn:
            return Row(name, CARE, "Not on the plane", (
                "%s drawn and not sent%s. Start Mission sends %s." % (
                    some(drawn, "waypoint") + (
                        " is" if drawn == 1 else " are"),
                    ": the plane has the mission from before" if count
                    and aboard != 0 else "", "it" if drawn == 1 else "them")))
        if aboard == 0:
            return Row(name, CARE, "Not on the plane", "The plane says that "
                       "it has no mission. Update on the map sends this one "
                       "again.")
        found = []              # (state, word, what is said of it)
        low = seen["lowest"]
        if low is not None and low <= 0.0:
            found.append((BAD, "Into the ground", "At its lowest it goes "
                          "%.0f m below the ground." % -low if low <= -0.5
                          else "At its lowest it goes along the ground."))
        if seen["unconfirmed"]:
            found.append((CARE, "Not confirmed", "It was sent, and the plane "
                          "has not confirmed it."))
        elif aboard is not None and aboard != seen["items"]:
            found.append((CARE, "Not sure", "The plane says that its mission "
                          "has %s, and this one has %d. Read on the map shows "
                          "what the plane has." % (
                              some(aboard, "item"), seen["items"])))
        elif seen["other_link"]:
            found.append((CARE, "Not sure", "It was sent before the last "
                          "Disconnect. Read on the map shows what this plane "
                          "has."))
        elif seen["changed"]:
            found.append((CARE, "Not up to date", (
                "%s %s %s after the last Update. The plane still has the old "
                "%s." % (some(seen["changed"], "waypoint"),
                         "was" if seen["changed"] == 1 else "were",
                         "moved" if seen["changed"] == seen["moved"]
                         else "changed",
                         "one" if seen["changed"] == 1 else "ones"))))
        if seen["outside"]:
            found.append((CARE, "Outside the fence", (
                "%d of %s %s outside the geofence." % (
                    seen["outside"], some(count, "waypoint"),
                    "lies" if seen["outside"] == 1 else "lie"))))
        elif seen["legs_outside"]:
            found.append((CARE, "Outside the fence", (
                "Between two waypoints it leaves the geofence.")))
        if found:
            return Row(name, found[0][0], found[0][1],
                       " ".join(f[2] for f in found))
        told, way = some(count, "waypoint"), self.watch.way()
        if way is not None:
            told += ", %.1f km" % (way[0] / 1000.0)
        told += "."
        if low is not None and seen["ground_known"]:
            told += " Lowest %.0f m above the ground." % low
        elif not seen["ground_known"]:
            told += " How high it is above the ground is not all known."
        if way is not None:
            told += {"LAND": " Ends with a landing.",
                     "LOITER": " Ends circling its last waypoint."}.get(
                         way[1], " Ends with RTL.")
        return Row(name, GOOD, "On the plane", told)

    def fence(self):
        seen, name, state = self.seen, "Geofence", self.seen["fence"]
        if int(self.fresh("faulty") or 0) & FENCE_BIT:
            return Row(name, BAD, "Breached", "The plane says that it is "
                       "outside of it.")
        if state == "waiting":
            return Row(name, CARE, "Not confirmed", "It was sent, and the "
                       "plane has not confirmed it.")
        if state == "gone":
            return Row(name, CARE, "Not on the plane", "The plane says that "
                       "it has no geofence. Draw it again, and press Done.")
        if state == "off":
            return Row(name, NONE, "Switched off", "No geofence holds the "
                       "plane back.")
        if state == "ignored":
            if seen["shapes"]:
                return Row(name, CARE, "Not in force", "It is switched on, "
                           "but FENCE_TYPE leaves its area out.")
            return Row(name, NONE, "On", "It has no area: it only limits the "
                       "height, or how far away the plane may fly.")
        if state not in ("on", "reported"):
            return Row(name, NONE, "Not known", "The plane has not said yet "
                       "whether one is on.", BLIND)
        if not seen["fence_known"]:
            if seen["shapes"] is None:
                return Row(name, CARE, "On, but not shown", "MavGCS does not "
                           "know its area. Read on the map brings it.")
            if not seen["shapes"]:
                return Row(name, NONE, "On", "It has no area: it only limits "
                           "the height, or how far away the plane may fly.")
            return Row(name, NONE, "On", "It has more than one area. MavGCS "
                       "does not check the mission against it.", BLIND)
        if seen["in_fence"] is None:
            return Row(name, NONE, "On", "Where the plane is, is not known "
                       "now.", BLIND)
        if not seen["in_fence"]:
            return Row(name, BAD, "On", "The plane stands outside of it.")
        whole = seen["sent"] and not (seen["drawn"] or seen["outside"]
                                      or seen["legs_outside"])
        return Row(name, GOOD, "On", "The plane and the whole mission are "
                   "inside it." if whole else "The plane is inside it.")

    def home(self):
        home, name = self.seen["home"], "Home"
        if home is None:
            if self.gps().state == GOOD:
                return Row(name, NONE, "Not known", "The plane has not told "
                           "yet where it is.", WAITS)
            return Row(name, CARE, "Not set yet", "The plane sets it once "
                       "its GPS is good.")
        if self.known["lat"] is None:
            return Row(name, NONE, "Set", "Where the plane is, is not known "
                       "now.", BLIND)
        far = leg((self.known["lat"], self.known["lon"]), home)[0]
        told = ("The plane stands %.0f m from it." % far if far < 1000.0
                else "The plane stands %.1f km from it." % (far / 1000.0))
        if far > FAR_HOME_M:
            return Row(name, CARE, "Far away", told + " It comes back there, "
                       "not to where it stands.")
        return Row(name, GOOD, "Set", told)

    def failsafe(self):
        state, word, why = self.watch.own_warning()
        name = "Low battery failsafe"
        if word == "Not known":
            return Row(name, NONE, word, why, BLIND)
        if word == "Switched off":
            why = "The plane does nothing by itself when the battery is low."
        elif word == "Warns only":
            why += (" It does nothing by itself.")
        return Row(name, GOOD if state == GOOD else NONE, word, why)

    def link(self):
        quality = self.helper.quality
        word = quality.word(True, self.known["heard_ago"], self._now)[0]
        lost = quality.lost(self._now)
        if quality.old_s:
            return Row("Link", CARE, "Old data", "What is shown is %.0f s "
                       "old." % quality.old_s)
        if lost is None:
            return Row("Link", NONE, "Measuring...", "It takes a few "
                       "seconds.", WAITS)
        return Row("Link", GOOD if word == "Good" else CARE, word, (
            "None of the messages was lost." if lost <= 0.0 else
            "%s %% of the messages lost." % (
                "%.0f" % lost if lost >= 10.0 else "%.1f" % max(0.1, lost))))

    def air(self):
        adsb, name = self.known["adsb"], "Aircraft nearby"
        if adsb == "off":
            return Row(name, NONE, "Not looked at", "ADS-B is switched off "
                       "in the map.")
        why = ("No answer from the ADS-B service."
               if adsb == "silent" or self.helper.contacts is None else
               "The plane's position is not known now."
               if self.known["lat"] is None else
               "The map shows another area." if adsb == "elsewhere" else "")
        if why:
            return Row(name, NONE, "Not known", why, BLIND)
        found = self._nearby()
        if not found:
            return Row(name, GOOD, "None", "None within 20 km that sends "
                       "ADS-B.")
        close = [f for f in found if f[0] <= AIR_KM
                 and (f[3] is None or abs(f[3]) <= AIR_M)]
        km, where, who, higher = (close or found)[0]
        told = "%s, %.1f km %s" % (who, km, where)
        if higher is not None:
            told += ", %.0f m %s" % (
                round(abs(higher) / 50.0) * 50,
                "higher" if higher > 0 else "lower")
        return Row(name, CARE if close else GOOD,
                   "Look at it" if close else "Not close", told + ".")


# ---- the whole of it --------------------------------------------------------

def before(known, flying):
    """What stands there while there is nothing to check, or None."""
    if not known["connected"]:
        return (NONE, "Connect to the plane first",
                "What MavGCS can see of it then stands here.")
    if known["heard_ago"] is None:
        return NONE, "Waiting for the plane", "Nothing was heard from it yet."
    if known["heard_ago"] >= SILENT_S:
        return (CARE, "Nothing is heard from the plane",
                "How it is now is not known.")
    if flying:
        return NONE, "The plane is flying", "This check is for the ground."
    return None


def verdict(rows):
    """(how it stands, in big letters, in small ones)."""
    red = [r for r in rows if r.state == BAD]
    orange = [r for r in rows if r.state == CARE]
    if red:
        return BAD, "Not ready yet", (
            "The plane does not let itself be armed."
            if red[0].name == "Autopilot"
            else listed([r.name for r in red]) + ".")
    waits = [r.name for r in rows if r.unseen == WAITS]
    if waits:
        return NONE, "Not known yet", "Nothing was heard yet of: %s." % (
            lower_first(listed(waits)))
    if orange:
        return CARE, "Look at %s first" % some(len(orange), "thing"), (
            listed([r.name for r in orange]) + ".")
    blind = [r.name for r in rows if r.unseen]
    return GOOD, "Nothing against it", (
        "Everything that MavGCS can see is all right."
        + (" Not known: %s." % lower_first(listed(blind)) if blind else ""))
