""""Ready to fly?" in the AI Helper: what it says, and that it only looks.

Asked for on 2026-12-31. It must never call something good that is not known
to be so, nothing old may stand there as if it were of now, what is switched
off on purpose is no reason to worry, and it reaches the aircraft with
nothing but the reading of settings that the AI Helper did before.

1. Every line, in every state.
2. The answer at the top.
3. The row in the AI Helper, and the window.
4. The real window and a scripted aircraft.
"""

import ast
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

# Always ten minutes past the hour: what is right to say of the weather
# changes with the minutes.
_clock = time.time
_ahead = _clock() // 3600 * 3600 + 600 - _clock()
time.time = lambda: _clock() + _ahead

import urllib.request


def no_network(*_a, **_k):
    raise OSError("no network in this test")


urllib.request.urlopen = no_network

from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

import ai_helper
import app_paths
import claude_online
import claude_windows
import conditions
import conditions_windows
import fpv_view
import main as app_main
import map_view
import mavlink_link
import ready
from conditions import BAD, CARE, GOOD, KMH, NONE, Forecast, Hour
from ready import BLIND, WAITS, Row
from ready_windows import ReadyWindow
from scripted_plane import M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % ascii(detail)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


HOME = (40.66, 30.105)
ALL = 0x1000002F | ready.PREARM         # sensors that are there and in use
OFF = {"AIRSPEED_CRUISE": 22.0, "BATT_LOW_VOLT": 0.0, "BATT_LOW_MAH": 0.0,
       "BATT_CRT_VOLT": 0.0, "BATT_CRT_MAH": 0.0, "BATT_FS_LOW_ACT": 0.0,
       "BATT_FS_CRT_ACT": 0.0}
SEEN = {"armed": False, "home": (40.660036, 30.105), "drawn": 0, "sent": 9,
        "unconfirmed": False, "other_link": False, "moved": 0, "changed": 0,
        "outside": 0, "legs_outside": 0, "lowest": 64.2,
        "ground_known": True, "fence": "on", "fence_known": True,
        "shapes": None, "in_fence": True}
ROUTE = [(40.66 + 0.004 * i, 30.105 + 0.004 * (i % 2), "WAYPOINT", i + 1)
         for i in range(9)]


def forecast(speeds, gusts=None, rain=0.0):
    hour = time.time() // 3600 * 3600
    return Forecast([Hour(
        hour + 3600 * i, {h: s / KMH for h in conditions.HEIGHTS},
        {h: 240.0 for h in conditions.HEIGHTS},
        None if gusts is None else gusts[i] / KMH, rain, 1)
        for i, s in enumerate(speeds)], time.time(), place=HOME)


def stand(volts=16.7, used=4.0, fix=3, satellites=14, hdop=0.8, enabled=ALL,
          health=ALL, said=(), weather=forecast([14] * 9), settings=OFF,
          loss=0.3, age=0.0, kept=None, called=None, **facts):
    """A helper that has heard all this of a plane on the ground."""
    keep = {"battery_cells": 4, "battery_amps": 11.0,
            "battery_amps_typed": True} if kept is None else kept
    helper = ai_helper.Helper(lambda: keep, keep.__setitem__)
    now = time.monotonic()
    for name, value in (settings or {}).items():
        helper.on_setting(name, value)
    for i in range(12):
        helper.quality.add({"rx_mps": 60, "loss_pct": loss}, now - 11 + i)
    if fix is not None:
        helper.on_gps(fix, satellites, hdop)
    if enabled is not None:
        helper.on_sensors(ALL, enabled, health)
    for text in said:
        helper.on_text(*(text if isinstance(text, tuple) else (text,)))
    if used is not None:
        helper.on_power(0.4, used)
    if called:
        helper.on_called(called)
    helper.watch.forecast = weather
    for name, (when, value) in list(helper.flight._now.items()):
        helper.flight._now[name] = when - age, value
    told = {"heard_ago": 0.1, "flying": False, "airspeed": 0.0,
            "capacity": 4000.0, "low_mah": 0.0, "used": used, "amps": 0.4,
            "dist": 4.0, "home_bearing": 0.0, "near": True,
            "too_windy": False, "need": 0.0, "home_speed": None,
            "wind_from": None, "wind": None, "height": 0.0, "volts": volts,
            "at": HOME, "home": HOME, "seq": 0, "takeoff": 1116.0,
            "kind": "plane", "points": ROUTE, "moved": False, "more": False,
            "jumps": [], "over": False, "restarts": 0}
    told.update(facts)
    helper.watch.look(told, now)
    return helper


def look(**changes):
    return dict({"connected": True, "heard_ago": 0.1,
                 "rates": (4.0, 2.0, False), "adsb": "off", "lat": HOME[0],
                 "lon": HOME[1], "amsl": 1116.0, "last": HOME}, **changes)


class Asking:
    asked, problem = None, ""


def rows(helper=None, known=None, near=(), asking=Asking, **seen):
    return ready.Check(helper or stand(), known or look(),
                       dict(SEEN, **seen), asking, claude_online._SENSORS,
                       lambda: list(near), time.monotonic()).rows()


def row(name, *args, **kwargs):
    return next(r for r in rows(*args, **kwargs) if r.name == name)


def is_(name, got, state, word, text, unseen=""):
    note(name, got[1:] == (state, word, text, unseen), got[1:])


print("1. every line")
note("the eleven lines, in the order of the drawing",
     [r.name for r in rows()] == [
         "Autopilot", "GPS", "Sensors", "Battery", "Weather", "Mission",
         "Geofence", "Home", "Low battery failsafe", "Link",
         "Aircraft nearby"])
is_("ready to arm", row("Autopilot"), GOOD, "Ready to arm",
    "The plane says so itself.")
NOT = ALL & ~ready.PREARM
is_("not ready, with the reason", row("Autopilot", stand(
    health=NOT, said=["PreArm: GPS horiz error 1.85m"])), BAD,
    "Not ready to arm", "It says: GPS horiz error 1.85m")
is_("all the reasons of one round, each once, and none that it does not mind",
    row("Autopilot", stand(health=NOT, said=[
        "PreArm: GPS 1: Bad fix", "PreArm: Compass not calibrated",
        "PreArm: Compass not calibrated", ("PreArm: Logging failed", 7),
        "Mode MANUAL", "Arm: Throttle not zero"])), BAD, "Not ready to arm",
    "It says: GPS 1: Bad fix. Compass not calibrated. Throttle not zero")
is_("no reason heard", row("Autopilot", stand(health=NOT)), BAD,
    "Not ready to arm", "It has not said why yet.")
helper = stand(health=NOT, said=["PreArm: Bad fix"])
helper.reasons = [(helper.reasons[0][0] - 30.0, "Bad fix")]
helper.on_text("PreArm: Compass not calibrated")
is_("a new round takes the place of the last one", row("Autopilot", helper),
    BAD, "Not ready to arm", "It says: Compass not calibrated")
helper.reasons = [(time.monotonic() - 70.0, "Compass not calibrated")]
is_("and an old one does not stand there for ever", row("Autopilot", helper),
    BAD, "Not ready to arm", "It has not said why yet.")
is_("its checks switched off: that is no refusal", row("Autopilot", stand(
    enabled=NOT, health=NOT)), NONE, "Its checks are off",
    "The plane is set to be armed without checking itself.", BLIND)
helper = stand()
helper.on_sensors(0x2F, 0x2F, 0x2F)
is_("one that never tells it is not called unready", row("Autopilot", helper),
    NONE, "Not known", "This plane does not tell whether it can be armed.",
    BLIND)
is_("nothing heard of it yet", row("Autopilot", stand(enabled=None)), NONE,
    "Not known", "The plane has not said yet whether it can be armed.", WAITS)
is_("what was heard 16 s ago does not count", row("Autopilot", stand(
    age=16.0)), NONE, "Not known",
    "The plane has not said yet whether it can be armed.", WAITS)
is_("armed on the ground", row("Autopilot", armed=True), GOOD, "Armed",
    "It is armed already: stay clear of the propeller.")

is_("a good GPS", row("GPS"), GOOD, "Good", "14 satellites, HDOP 0.8.")
is_("a weak one", row("GPS", stand(satellites=5, hdop=1.2)), CARE, "Weak",
    "5 satellites, HDOP 1.2. Give it a minute under open sky.")
is_("the limit of the systems row, 1.4", row("GPS", stand(hdop=1.5)), CARE,
    "Weak", "14 satellites, HDOP 1.5. Give it a minute under open sky.")
is_("red where the plane itself names it", row("GPS", stand(
    satellites=6, hdop=2.9, health=NOT,
    said=["PreArm: GPS horiz error 1.85m"])), BAD, "Weak",
    "6 satellites, HDOP 2.9. Give it a minute under open sky.")
is_("also with good figures", row("GPS", stand(
    health=NOT, said=["PreArm: GPS horiz error 1.85m"])), BAD,
    "Not good yet", "14 satellites, HDOP 0.8. The plane itself is not "
    "content with it yet.")
is_("not for a reason that is over", row("GPS", stand(
    said=["PreArm: GPS horiz error 1.85m"])), GOOD, "Good",
    "14 satellites, HDOP 0.8.")
is_("no fix, and no HDOP with it", row("GPS", stand(
    fix=1, satellites=0, hdop=99.99)), BAD, "No position",
    "0 satellites. Give it a minute under open sky.")
is_("2D only", row("GPS", stand(fix=2, satellites=4, hdop=-1)), BAD,
    "No position", "4 satellites. Give it a minute under open sky.")
is_("the plane calls it faulty", row("GPS", stand(health=ALL & ~0x20)), BAD,
    "Not good yet", "14 satellites, HDOP 0.8. The plane itself is not "
    "content with it yet.")
is_("nothing heard of it", row("GPS", stand(fix=None)), NONE, "Not known",
    "Nothing was heard of it yet.", WAITS)

is_("no faulty sensor", row("Sensors"), GOOD, "Good",
    "None is reported as faulty.")
is_("a faulty compass", row("Sensors", stand(health=ALL & ~0x4)), BAD,
    "Faulty", "Reported as faulty: compass.")
is_("the GPS has its own line", row("Sensors", stand(health=ALL & ~0x20)),
    GOOD, "Good", "None is reported as faulty.")
helper = stand()
helper.on_sensors(ALL | 0x1000000, ALL | 0x1000000, ALL)
is_("it flies without its log", row("Sensors", helper), CARE, "Look at it",
    "Reported as faulty: logging.")
helper = stand()
helper.on_sensors(ALL | 0x400000, ALL | 0x400000, ALL)
is_("no terrain data is no faulty sensor", row("Sensors", helper), GOOD,
    "Good", "None is reported as faulty. The plane has no terrain data yet.")
helper.on_sensors(ALL | 0x400000, ALL | 0x400000, ALL & ~0x4)
is_("nor does it hide one", row("Sensors", helper), BAD, "Faulty",
    "Reported as faulty: compass, terrain data.")
is_("nothing heard of them", row("Sensors", stand(enabled=None)), NONE,
    "Not known", "The plane has not said yet how they are.", WAITS)

is_("full, and enough", row("Battery"), GOOD, "Full",
    "100 %, 16.7 V. Enough for the mission and the way home.")
is_("not full", row("Battery", stand(volts=15.9)), CARE, "Not full",
    "15.9 V. Charge it, or type how full it is.")
is_("full, no mission", row("Battery", stand(points=[])), GOOD, "Full",
    "100 %, 16.7 V.")
is_("full, and what it draws in flight is not known", row("Battery", stand(
    kept={"battery_cells": 4})), GOOD, "Full", "100 %, 16.7 V. Not counted "
    "whether it is enough for the mission: type the current that it flies "
    "with.")
FAR = [(40.66, 30.105, "WAYPOINT", 1), (40.9, 30.105, "WAYPOINT", 2)]
LESS = [(40.66, 30.105, "WAYPOINT", 1), (40.77, 30.105, "WAYPOINT", 2)]
is_("not enough for so far a mission", row("Battery", stand(points=FAR * 2)),
    BAD, "Not enough", "100 %, 16.7 V. It is not enough for the mission and "
    "the way home.")
is_("under the reserve", row("Battery", stand(points=LESS)), CARE,
    "Take care", "100 %, 16.7 V. You would land with less than your reserve "
    "of 20 %.")
helper = stand(volts=15.7)
helper.watch.set_fill(75)
is_("typed, and enough", row("Battery", helper), GOOD, "Enough",
    "75 %, 15.7 V. Enough for the mission and the way home.")
# A landing far from home has no way home after it, and none was counted
# (third deep test, 2027-01-02, no. 19).
got = row("Battery", stand(points=ROUTE[:-1] + [
    ROUTE[-1][:2] + ("LAND", 9)]))
note("that lands somewhere: enough for its landing, not for a way home",
     "the mission and its landing." in got.text
     and "way home" not in got.text, got)
is_("the plane calls it low", row("Battery", stand(called=2)), CARE,
    "Battery low", "The plane itself calls its battery low.")
helper = stand()
helper.on_sensors(ALL | 0x2000000, ALL | 0x2000000, ALL)
is_("the same, by its status", row("Battery", helper), CARE, "Look at it",
    "The plane says that it is low by its own limit, or that its battery "
    "monitor does not work.")
got = row("Battery", stand(used=None))
note("a plane that does not tell it", got.state == NONE and got.unseen
     == BLIND and "does not tell how much current" in got.text, got)
note("no voltage", row("Battery", stand(volts=None))[1:] == (
    NONE, "Not known", "The plane does not tell its voltage.", BLIND))

is_("good weather", row("Weather"), GOOD, "Good",
    "Wind at 120 m: 14 km/h. No rain.")
got = row("Weather", stand(weather=forecast([14] * 4 + [40] * 5,
                                            rain=20.0)))
note("good for some hours", got.state == GOOD and got.word.startswith(
    "Good until ") and got.text == "Wind at 120 m: 14 km/h. Rain: 20 %.",
     got)
soon = conditions.clock_of(time.time() // 3600 * 3600 + 1800)
got = row("Weather", stand(weather=forecast([14] + [36] * 8,
                                            [20] + [41] * 8)))
note("worse within the hour: orange, with the time",
     got.state == CARE and got.word.startswith("Take care from ")
     and got.word[-5:] <= soon and got.text == "The wind at 120 m grows to "
     "36 km/h, with gusts of 41 km/h.", (got, soon))
got = row("Weather", stand(weather=forecast([14] + [36] * 8, [20] * 9)))
note("gusts at the ground that are less than that wind are left out",
     got.state == CARE and got.text == "The wind at 120 m grows to 36 km/h.",
     got)
got = row("Weather", stand(weather=forecast([14] + [45] * 8)))
note("without a word on gusts", got.state == CARE and got.text
     == "The wind at 120 m grows to 45 km/h.", got)
wet = forecast([14] * 9)
wet.hours = wet.hours[:1] + [h._replace(code=95, rain=80.0)
                             for h in wet.hours[1:]]
got = row("Weather", stand(weather=wet, points=FAR))
note("a storm on its way: red, and by its own name", got.state == BAD
     and got.word.startswith("Better not from ") and got.text
     == "Thunderstorms are possible.", got)
until = row("Weather", stand(weather=forecast([14] * 3 + [40] * 6)))
long = row("Weather", stand(weather=forecast([14] * 3 + [40] * 6),
                            points=FAR * 3))
note("and where a long mission would end in it",
     until.state == GOOD and long.state in (CARE, BAD)
     and long.word[-5:] == until.word[-5:], (until, long))
is_("strong wind now", row("Weather", stand(weather=forecast([50] * 9))),
    BAD, "Better not", "The wind is strong. It stays so for the next 6 "
    "hours.")
is_("not asked", row("Weather", stand(weather=None)), NONE, "Not asked yet",
    "Weather... in the AI Helper asks for it.", BLIND)


class Waits:
    asked, problem = object(), ""


class Failed:
    asked, problem = None, "No internet."


is_("asked, and not here yet", row("Weather", stand(weather=None),
                                   asking=Waits), NONE, "Asking...",
    "The answer comes in a moment.", BLIND)
is_("no answer", row("Weather", stand(weather=None), asking=Failed), NONE,
    "No answer", "No internet.", BLIND)
old = forecast([14] * 9)
old.asked_at -= 3 * 3600.0
note("an old forecast is not one", row("Weather", stand(weather=old))[1:3]
     == (NONE, "Old"))
note("nor one without the speed it cruises at", row("Weather", stand(
    settings={}))[1:3] == (NONE, "Not judged"))

is_("the mission", row("Mission"), GOOD, "On the plane",
    "9 waypoints, 8.0 km. Lowest 64 m above the ground. Ends with RTL.")
for last, end in (("LAND", "a landing"), ("LOITER", "")):
    got = row("Mission", stand(points=ROUTE[:-1] + [
        ROUTE[-1][:2] + (last, 9)])).text
    note("that ends with %s" % last, got.endswith(
        "Ends with a landing." if end else
        "Ends circling its last waypoint."), got)
is_("none", row("Mission", sent=0, lowest=None), NONE, "None",
    "MavGCS knows of none. Read on the map shows what the plane has.")
is_("only drawn", row("Mission", sent=0, drawn=5, lowest=None), CARE,
    "Not on the plane", "5 waypoints are drawn and not sent. Start Mission "
    "sends them.")
is_("one drawn, another flown", row("Mission", drawn=1), CARE,
    "Not on the plane", "1 waypoint is drawn and not sent: the plane has the "
    "mission from before. Start Mission sends it.")
is_("moved", row("Mission", moved=3, changed=3), CARE, "Not up to date",
    "3 waypoints were moved after the last Update. The plane still has the "
    "old ones.")
is_("one with another height", row("Mission", changed=1), CARE,
    "Not up to date", "1 waypoint was changed after the last Update. The "
    "plane still has the old one.")
is_("sent, and not confirmed", row("Mission", unconfirmed=True, changed=2),
    CARE, "Not confirmed", "It was sent, and the plane has not confirmed it.")
is_("of the link before", row("Mission", other_link=True), CARE, "Not sure",
    "It was sent before the last Disconnect. Read on the map shows what this "
    "plane has.")
# What the aircraft says of it (third deep test, 2027-01-02, no. 3): another
# ground station had cleared it, and it was "On the plane".
is_("the plane says that it has as many", row("Mission", aboard=9, items=9),
    GOOD, "On the plane",
    "9 waypoints, 8.0 km. Lowest 64 m above the ground. Ends with RTL.")
is_("it does not say: as before", row("Mission", aboard=None, items=9), GOOD,
    "On the plane",
    "9 waypoints, 8.0 km. Lowest 64 m above the ground. Ends with RTL.")
is_("it says that it has none", row("Mission", aboard=0, items=9), CARE,
    "Not on the plane", "The plane says that it has no mission. Update on "
    "the map sends this one again.")
is_("it says another number", row("Mission", aboard=4, items=9), CARE,
    "Not sure", "The plane says that its mission has 4 items, and this one "
    "has 9. Read on the map shows what the plane has.")
is_("one drawn, and none aboard", row("Mission", drawn=1, aboard=0, items=9),
    CARE, "Not on the plane", "1 waypoint is drawn and not sent. Start "
    "Mission sends it.")
is_("outside the fence", row("Mission", outside=2), CARE,
    "Outside the fence", "2 of 9 waypoints lie outside the geofence.")
is_("only its way", row("Mission", legs_outside=1), CARE,
    "Outside the fence", "Between two waypoints it leaves the geofence.")
is_("into a hill, and all else that is wrong", row(
    "Mission", lowest=-12.0, outside=1), BAD, "Into the ground",
    "At its lowest it goes 12 m below the ground. 1 of 9 waypoints lies "
    "outside the geofence.")
is_("no ground known", row("Mission", lowest=None, ground_known=False), GOOD,
    "On the plane", "9 waypoints, 8.0 km. How high it is above the ground is "
    "not all known. Ends with RTL.")
is_("only some of it: no figure that is not the lowest", row(
    "Mission", lowest=64.0, ground_known=False), GOOD, "On the plane",
    "9 waypoints, 8.0 km. How high it is above the ground is not all known. "
    "Ends with RTL.")

is_("the fence, and all in it", row("Geofence"), GOOD, "On",
    "The plane and the whole mission are inside it.")
is_("not all of the mission", row("Geofence", outside=1), GOOD, "On",
    "The plane is inside it.")
is_("off: that is no reason to worry", row("Geofence", fence="off",
                                           fence_known=False), NONE,
    "Switched off", "No geofence holds the plane back.")
is_("gone: deleted on the plane", row("Geofence", fence="gone",
                                      fence_known=False), CARE,
    "Not on the plane", "The plane says that it has no geofence. Draw it "
    "again, and press Done.")
is_("the plane outside", row("Geofence", in_fence=False), BAD, "On",
    "The plane stands outside of it.")
is_("breached", row("Geofence", stand(health=ALL), in_fence=True), GOOD, "On",
    "The plane and the whole mission are inside it.")
helper = stand()
helper.on_sensors(ALL | 0x100000, ALL | 0x100000, ALL)
is_("and by the plane's own word", row("Geofence", helper), BAD, "Breached",
    "The plane says that it is outside of it.")
is_("one that MavGCS never saw", row("Geofence", fence_known=False), CARE,
    "On, but not shown", "MavGCS does not know its area. Read on the map "
    "brings it.")
note("several areas", row("Geofence", fence_known=False, shapes=2)[1:]
     == (NONE, "On", "It has more than one area. MavGCS does not check the "
         "mission against it.", BLIND))
note("read, and without any area", row(
    "Geofence", fence_known=False, shapes=0).state == NONE)
note("one left out by FENCE_TYPE", row("Geofence", fence="ignored",
                                       shapes=1)[1:3] == (CARE,
                                                          "Not in force"))
note("on its way", row("Geofence", fence="waiting")[1:3] == (
    CARE, "Not confirmed"))
note("not known", row("Geofence", fence=None, fence_known=False)[1:3]
     == (NONE, "Not known"))
note("where the plane is, is not known", row(
    "Geofence", in_fence=None).unseen == BLIND)

is_("home", row("Home"), GOOD, "Set", "The plane stands 4 m from it.")
is_("not set", row("Home", stand(satellites=6, hdop=2.9), home=None), CARE,
    "Not set yet", "The plane sets it once its GPS is good.")
is_("not told", row("Home", home=None), NONE, "Not known",
    "The plane has not told yet where it is.", WAITS)
got = row("Home", home=(40.67, 30.105))
note("far away", got[1:3] == (CARE, "Far away") and got.text.startswith(
    "The plane stands 1.1 km from it."), got)
note("no position now", row("Home", known=look(lat=None, lon=None)).unseen
     == BLIND)

FAILSAFE = "Low battery failsafe"
is_("switched off: grey, not orange", row(FAILSAFE), NONE, "Switched off",
    "The plane does nothing by itself when the battery is low.")
is_("on", row(FAILSAFE, stand(settings=dict(
    OFF, BATT_LOW_VOLT=14.0, BATT_FS_LOW_ACT=1.0))), GOOD, "On",
    "Low at 14.0 V: RTL.")
is_("only a warning", row(FAILSAFE, stand(settings=dict(
    OFF, BATT_LOW_VOLT=14.0))), NONE, "Warns only",
    "Low at 14.0 V: it only warns. It does nothing by itself.")
note("not told yet", row(FAILSAFE, stand(settings={})).unseen == BLIND)

is_("the link", row("Link"), GOOD, "Good", "0.3 % of the messages lost.")
is_("a perfect one", row("Link", stand(loss=0.0)), GOOD, "Good",
    "None of the messages was lost.")
is_("a fair one", row("Link", stand(loss=7.0)), CARE, "Fair",
    "7.0 % of the messages lost.")
is_("a weak one", row("Link", stand(loss=14.0)), CARE, "Weak",
    "14 % of the messages lost.")

AIR = "Aircraft nearby"
is_("not looked at", row(AIR), NONE, "Not looked at",
    "ADS-B is switched off in the map.")
helper = stand()
helper.on_contacts([])
on = look(adsb="on")
is_("none", row(AIR, helper, on), GOOD, "None",
    "None within 20 km that sends ADS-B.")
is_("one near", row(AIR, helper, on, near=[
    (3.21, "NE", "TC-ABC", 310.0)]), CARE, "Look at it",
    "TC-ABC, 3.2 km NE, 300 m higher.")
is_("one far above", row(AIR, helper, on, near=[
    (3.21, "NE", "THY1", 9000.0)]), GOOD, "Not close",
    "THY1, 3.2 km NE, 9000 m higher.")
is_("of several the one that is close", row(AIR, helper, on, near=[
    (1.0, "N", "THY1", 9000.0), (4.0, "S", "TC-X", None)]), CARE,
    "Look at it", "TC-X, 4.0 km S.")
for state in ("silent", "elsewhere"):
    note("not known: %s" % state, row(AIR, helper, look(
        adsb=state)).unseen == BLIND)

print("")
print("2. the answer at the top")
note("nothing against it", ready.verdict(rows()) == (
    GOOD, "Nothing against it", "Everything that MavGCS can see is all "
    "right."), ready.verdict(rows()))
note("what it could not see, it says", ready.verdict(rows(
    stand(weather=None))) == (
        GOOD, "Nothing against it", "Everything that MavGCS can see is all "
        "right. Not known: weather."))
note("one thing", ready.verdict(rows(outside=2)) == (
    CARE, "Look at 1 thing first", "Mission."))
note("three", ready.verdict(rows(stand(
    volts=15.9, weather=forecast([36] * 9)), moved=3, changed=3)) == (
        CARE, "Look at 3 things first", "Battery, weather and mission."))
note("not ready, whatever else there is", ready.verdict(rows(
    stand(health=NOT, volts=15.9))) == (
        BAD, "Not ready yet", "The plane does not let itself be armed."))
note("not ready by something else", ready.verdict(rows(
    stand(health=ALL & ~0x24), in_fence=False)) == (
        BAD, "Not ready yet", "GPS, sensors and geofence."))
for name, helper in (("GPS", stand(fix=None)),
                     ("autopilot and sensors", stand(enabled=None))):
    note("no green, and no orange, without the %s" % name,
         ready.verdict(rows(helper, outside=1)) == (
             NONE, "Not known yet", "Nothing was heard yet of: %s." % name),
         ready.verdict(rows(helper, outside=1)))
note("its own checks off: not red, and said", ready.verdict(rows(stand(
    enabled=NOT, health=NOT)))[0] == GOOD and "Not known: autopilot"
    in ready.verdict(rows(stand(enabled=NOT, health=NOT)))[2])
for name, known, flying, big in (
        ("not connected", look(connected=False), False,
         "Connect to the plane first"),
        ("not heard yet", look(heard_ago=None), False,
         "Waiting for the plane"),
        ("silent", look(heard_ago=5.0), False,
         "Nothing is heard from the plane"),
        ("silent in the air", look(heard_ago=5.0), True,
         "Nothing is heard from the plane"),
        ("in the air", look(), True, "The plane is flying")):
    note(name, ready.before(known, flying)[1] == big)
note("else there is something to check", ready.before(look(), False) is None)

print("")
print("3. the row and the window")
app = QApplication.instance() or QApplication([])


def spin(seconds, done=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.005)
    return done()


class Mouth:
    problem = ""

    def say(self, _text):
        pass

    def shut(self):
        pass


class Pocket:
    lasting, where = True, "a pocket"

    def read(self):
        return ""


def pressed(window, text):
    return next(b for b in window.findChildren(QPushButton)
                if b.text() == text)


kept = {}
helper, seen, known = stand(), dict(SEEN), look()
known["check"] = lambda: seen
window = ai_helper.HelperWindow(
    helper, lambda: known, None,
    claude_online.Claude(lambda: kept, kept.__setitem__, Pocket()), Mouth(),
    app_main.NumberBox)
window.show()
spin(0.1)
row_ = window.ready
frames = [f for f in window.findChildren(claude_windows.QFrame)
          if f.objectName() == "panel"]
note("it is the first row, and the rest is below it", min(
    frames, key=lambda f: f.y()).isAncestorOf(row_.line)
    and pressed(window, "Ready to fly?").isVisible())
note("its line", row_.line.text() == "Nothing against it."
     and conditions_windows.GREEN in row_.line.styleSheet(), row_.line.text())
pressed(window, "Ready to fly?").click()
check = window.conditions._windows[ReadyWindow]
note("one press opens the window", check.isVisible()
     and check.windowTitle() == "Ready to fly?" and check.width() == 440)


def told():
    return [(l.name.text(), l.word.text(), l.text.text())
            for l in check.lines]


note("it says what the check says", told() == [
    (r.name, r.word, r.text) for r in rows(helper, known)], told())
note("the answer in big letters", check.big.text() == "Nothing against it"
     and "18px" in check.big.styleSheet()
     and conditions_windows.GREEN in check.big.styleSheet())
note("grey for what is off on purpose", conditions_windows.GREY
     in check.lines[8].word.styleSheet())
texts = [l.text() for l in check.findChildren(QLabel)]
note("what only the pilot sees, and that it only reads",
     "Only you can see this" in texts
     and "Control surfaces, propeller, balance, and that nobody stands in "
     "the way." in texts and "This only reads. It never arms the plane, and "
     "never stops you from arming." in texts)
note("and there is no button in it", not check.findChildren(QPushButton))
seen.update(moved=3, changed=3)
spin(1.4)
note("it stays up to date by itself, both", check.big.text()
     == "Look at 1 thing first" and told()[5][1] == "Not up to date"
     and row_.line.text() == "Look at 1 thing first.", check.big.text())
page = check.findChild(claude_windows.Page)
labels = [l for l in check.findChildren(QLabel) if l.isVisible()]
note("nothing in it is cut off", page.verticalScrollBar().maximum() == 0
     and all(l.height() >= l.heightForWidth(l.width()) for l in labels
             if l.wordWrap()))
high = check.height()
known["heard_ago"] = 6.0
spin(1.3)
note("silence: nothing of before stands there any more",
     check.big.text() == "Nothing is heard from the plane"
     and not check.rows.isVisible() and check.height() < high,
     (check.big.text(), check.height()))
known["heard_ago"] = 0.1
spin(1.3)
note("heard again: all of it is back", check.rows.isVisible()
     and check.height() == high, (check.height(), high))
helper.watch.facts = dict(helper.watch.facts, flying=True)
spin(1.3)
note("in the air it only says that", check.big.text()
     == "The plane is flying" and check.small.text()
     == "This check is for the ground." and not check.rows.isVisible())
helper.watch.facts = dict(helper.watch.facts, flying=False)
window.close()
seen.update(moved=0, changed=0)
spin(1.3)
note("the AI Helper closed: the window goes on", check.big.text()
     == "Nothing against it" and helper.watch.wanted, check.big.text())
check.close()
note("both closed: nothing is asked of the plane for it",
     not helper.watch.wanted)
window.show()
pressed(window, "Ready to fly?").click()
helper.fault = "ValueError: made up"
spin(1.3)
note("a fault in the helper: no green", check.big.text()
     == "The helper had a fault" and conditions_windows.RED
     in check.big.styleSheet())
helper.fault = ""
hush, sys.stderr = sys.stderr, open(os.devnull, "w")
known["check"] = lambda: {}
spin(1.3)
sys.stderr.close()
sys.stderr = hush
note("a fault in the check: no green either", check.big.text()
     == "MavGCS had a fault here" and not check.rows.isVisible())
known["check"] = lambda: seen
real = claude_windows.free_height
for module in (ai_helper, claude_windows, conditions_windows):
    module.free_height = lambda _window: 539
check.close()
pressed(window, "Ready to fly?").click()
spin(0.1)
note("a low screen: no higher than it, and the rest by scrolling",
     check.height() == 539 and page.verticalScrollBar().maximum() > 0,
     (check.height(), page.verticalScrollBar().maximum()))
for module in (ai_helper, claude_windows, conditions_windows):
    module.free_height = real
window.shut()
note("closed with MavGCS", not check.isVisible())

print("")
print("4. the real window and a scripted aircraft")
settings = {}
app_paths.load_settings = app_main.load_settings = lambda: dict(settings)
app_paths.save_setting = app_main.save_setting = settings.__setitem__
claude_online.KeyStore = Pocket
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: None
app_main.Voice = Mouth
app_main.MissionStartDialog.ask = staticmethod(
    lambda *_a, **_k: (100.0, "RELATIVE", "RTL", True))
w = app_main.MainWindow("udp:127.0.0.1:14999")
asked = []
w.wp_terrain_worker.check = lambda *a: asked.append(a)
w.wp_terrain_worker.again = lambda: None


def join():
    made = Plane(BATT_CAPACITY=4000.0, **OFF)
    made.armed = False
    mavlink_link._open_mavlink_connection = lambda *_a, **_k: made
    w.on_connect_requested("tcp:127.0.0.1:1")
    return made


plane = join()
helper, FENCE = w._helper, M.MAV_SYS_STATUS_GEOFENCE


def ground(ready_=True):
    plane.report()
    plane.say(M.MAVLink_global_position_int_message(
        1000, int(HOME[0] * 1e7), int(HOME[1] * 1e7), 1116000, 0, 0, 0, 0,
        0))
    plane.say(M.MAVLink_gps_raw_int_message(
        1000, 3, int(HOME[0] * 1e7), int(HOME[1] * 1e7), 1116000, 80, 120, 0,
        0, 14))
    plane.say(M.MAVLink_battery_status_message(
        0, 0, 0, 3000, [4175] * 4 + [65535] * 6, 40, 4, -1, 100))
    there = FENCE if plane._there() else 0
    on = there if plane.enforced else 0
    plane.say(M.MAVLink_sys_status_message(
        ALL | there, ALL | on, (ALL if ready_ else NOT) | there, 0, 16700, 40,
        100, 0, 0, 0, 0, 0, 0))


def standing(seconds, done=lambda: False, ready_=True):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        ground(ready_)
        # The meter counts bytes on a wire, and here is none.
        helper.quality.add({"rx_mps": 40, "loss_pct": 0.0}, time.monotonic())
        spin(0.25)
        if w._helper_window is not None:
            w._helper_window.refresh()
    return done()


def line(name):
    return next((r for r in w._helper_window.ready.look(
        time.monotonic())[1] if r.name == name), Row(name, None, "", ""))


standing(5.0)
commands = {m.command for m in plane.sent("COMMAND_LONG")}
before = len(plane.heard)
w.connection_panel.helper_btn.click()
pressed(w._helper_window, "Ready to fly?").click()
standing(6.0, lambda: line("Link").state == GOOD
         and line(FAILSAFE).word == "Switched off")
kinds = {m.get_type() for m in plane.heard[before:]}
# After a break of a second or two, and a slow computer is enough for one, the
# link asks again for what it has asked on connecting.
OWN = {m.param_id for m in plane.heard[:before]
       if m.get_type() == "PARAM_REQUEST_READ"}
note("it only reads settings, and only those of the battery window",
     kinds <= {"PARAM_REQUEST_READ", "HEARTBEAT", "TIMESYNC", "COMMAND_LONG"}
     and {m.param_id for m in plane.heard[before:]
          if m.get_type() == "PARAM_REQUEST_READ"} - OWN
     <= set(conditions.SETTINGS)
     and {m.command for m in plane.heard[before:]
          if m.get_type() == "COMMAND_LONG"}
     <= {M.MAV_CMD_GET_HOME_POSITION}, (kinds, commands, [
         (m.command, m.param1) for m in plane.heard[before:]
         if m.get_type() == "COMMAND_LONG"]))
note("the plane ready, its GPS, sensors, failsafe and link",
     [line(n).word for n in ("Autopilot", "GPS", "Sensors", FAILSAFE,
                             "Link")] == ["Ready to arm", "Good", "Good",
                                          "Switched off", "Good"],
     [line(n) for n in ("Autopilot", "GPS", "Sensors", FAILSAFE, "Link")])
note("its battery", line("Battery").word == "Full"
     and line("Battery").text.startswith("100 %, 16.7 V."), line("Battery"))
note("home was not told yet", line("Home").unseen == WAITS, line("Home"))
note("and so there is no green", w._helper_window.ready.look(
    time.monotonic())[0][1] == "Not known yet")
plane.say(M.MAVLink_home_position_message(
    int(HOME[0] * 1e7), int(HOME[1] * 1e7), 1116000, 0, 0, 0, [1, 0, 0, 0],
    0, 0, 0))
standing(3.0, lambda: line("Home").state == GOOD)
note("told", line("Home").text == "The plane stands 0 m from it.",
     line("Home"))
note("no mission, no fence", line("Mission").word == "None"
     and line("Geofence").word == "Switched off",
     (line("Mission"), line("Geofence")))
note("nothing against it", w._helper_window.ready.look(
    time.monotonic())[0][1] == "Nothing against it",
     w._helper_window.ready.look(time.monotonic()))

plane.say(M.MAVLink_statustext_message(2, b"PreArm: Compass not calibrated"))
standing(3.0, lambda: line("Autopilot").state == BAD, ready_=False)
standing(1.0, ready_=False)
note("not ready, and why", line("Autopilot").text
     == "It says: Compass not calibrated", line("Autopilot"))
standing(3.0, lambda: line("Autopilot").state == GOOD)

POINTS = [(40.664, 30.105), (40.668, 30.109), (40.672, 30.105)]
for i, (lat, lon) in enumerate(POINTS):
    w.on_waypoint_added(lat, lon, i + 1)
standing(1.2)
note("drawn", line("Mission")[1:4] == (
    CARE, "Not on the plane", "3 waypoints are drawn and not sent. Start "
    "Mission sends them."), line("Mission"))
w.on_start_mission()
note("sent, and not confirmed yet", line("Mission").word == "Not confirmed",
     line("Mission"))
standing(6.0, lambda: line("Mission").word == "On the plane")
note("confirmed", line("Mission").text.startswith("3 waypoints, 2.9 km. How "
                                                  "high it is above the "
                                                  "ground is not all known"),
     line("Mission"))
ids = [wp["id"] for wp in w._sent_mission]
LEGS = [(ids[0], ids[1], 71.0), (ids[1], ids[2], 64.0)]
w.on_wp_terrain_result([(ids[0], 90.0), (ids[1], 80.0), (ids[2], 85.0)], LEGS)
note("the ground under it, its ways between the waypoints counted",
     "Lowest 64 m above the ground." in line("Mission").text,
     line("Mission"))
w.on_wp_terrain_result([(ids[0], 90.0), (ids[1], 80.0)], LEGS)
note("not all of it known: no figure", "not all known"
     in line("Mission").text, line("Mission"))
w.on_wp_terrain_result([(i, 90.0) for i in ids], LEGS)
w.on_waypoint_alt_changed(ids[1], 60.0)
note("another height: the plane has the old one, and the clearance of before "
     "is not told", line("Mission")[1:4] == (
         CARE, "Not up to date", "1 waypoint was changed after the last "
         "Update. The plane still has the old one."), line("Mission"))
w.on_waypoint_alt_changed(ids[1], 100.0)
note("put back: up to date, and the clearance holds again", line(
    "Mission").word == "On the plane" and "Lowest 64 m"
    in line("Mission").text, line("Mission"))
w.on_waypoint_cmd_changed(ids[2], "LAND")
note("another kind", line("Mission").word == "Not up to date")
w.on_waypoint_cmd_changed(ids[2], "WAYPOINT")
w.on_waypoint_moved(ids[0], 40.6641, 30.1051)
w.on_waypoint_moved(ids[1], 40.6681, 30.1091)
note("moved", line("Mission").text.startswith("2 waypoints were moved after "
                                              "the last Update."),
     line("Mission"))
w.on_waypoint_alt_changed(ids[1], 60.0)
w.on_update_mission()
standing(6.0, lambda: line("Mission").word == "On the plane")
note("Update takes all of it there", line("Mission").state == GOOD
     and plane.items[0][2].z == 60.0, line("Mission"))
w.on_waypoint_alt_changed(ids[1], 100.0)
note("and from then on the new height is the one aboard",
     line("Mission").word == "Not up to date")
w.on_waypoint_alt_changed(ids[1], 60.0)
w.on_waypoint_alt_changed(ids[2], 0.0)
w.on_waypoint_cmd_changed(ids[2], "LAND")
w.on_update_mission()
standing(6.0, lambda: line("Mission").text.endswith("Ends with a landing."))
w.on_wp_terrain_result([(ids[0], 90.0), (ids[1], 50.0), (ids[2], -0.4)],
                       [(ids[0], ids[1], 44.0), (ids[1], ids[2], -0.4)])
note("a landing goes down to the ground, and that is no fault",
     line("Mission").state == GOOD and "Lowest 44 m above the ground. Ends "
     "with a landing." in line("Mission").text, line("Mission"))

w.on_fence_requested([(40.65, 30.09), (40.65, 30.12), (40.6675, 30.12),
                      (40.6675, 30.09)])
note("a fence on its way", line("Geofence").word == "Not confirmed",
     line("Geofence"))
standing(8.0, lambda: line("Geofence").state == GOOD)
note("on, and the plane in it", line("Geofence")[1:4] == (
    GOOD, "On", "The plane is inside it."), line("Geofence"))
note("the mission is not", line("Mission").word == "Outside the fence"
     and line("Mission").text == "2 of 3 waypoints lie outside the geofence.",
     line("Mission"))
w.on_fence_cleared()
standing(8.0, lambda: line("Geofence").word == "Switched off")
note("off: nothing is outside of it", line("Mission").state == GOOD
     and line("Geofence").state == NONE, (line("Geofence"), line("Mission")))

w.on_disconnect_requested()
spin(0.5)
w._helper_window.refresh()
note("disconnected", w._helper_window.ready.line.text()
     == "Connect to the plane first.", w._helper_window.ready.line.text())
plane = join()
standing(6.0, lambda: line("Link").state == GOOD)
note("connected again: the home of before is not this plane's",
     line("Home").unseen == WAITS, line("Home"))
note("and whether it has that mission is not known", line("Mission")[1:3]
     == (CARE, "Not sure"), line("Mission"))
note("without a fault", helper.fault == "" and not w._helper_window.ready
     ._failed, (helper.fault, w._helper_window.ready._failed))
w.close()


def imports(name):
    with open(os.path.join(ROOT, name + ".py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    return ({a.name.split(".")[0] for n in ast.walk(tree)
             if isinstance(n, ast.Import) for a in n.names}
            | {n.module.split(".")[0] for n in ast.walk(tree)
               if isinstance(n, ast.ImportFrom)})


note("neither file knows a way to the aircraft",
     imports("ready") == {"time", "collections", "conditions"}
     and imports("ready_windows") == {
         "traceback", "PySide6", "claude_windows", "conditions",
         "conditions_windows", "ready"},
     [sorted(imports(n)) for n in ("ready", "ready_windows")])

print("")
print("FAILED: %s" % fails if fails else "all passed")
sys.stdout.flush()
if sys.platform == "win32":
    # As in test_conditions: a crash of the browser after "all passed".
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(
        ctypes.c_void_p(-1), 1 if fails else 0)
os._exit(1 if fails else 0)
