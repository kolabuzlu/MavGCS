"""Weather and battery in the AI Helper: the figures, and what goes out.

Asked for on 2026-12-30: an opinion on the weather where the plane flies, and
on whether the battery is enough to get home, wind included. Nothing here may
change anything in the aircraft, the weather is asked for only by a button,
and no figure that is not of now may stand there as if it were.

Nothing here reaches the internet: a server on this computer stands where the
weather service stands.

1. The way home, against the estimate on the map, and the mission.
2. The weather service: what is sent, and every way it can come back.
3. When it is good to fly, and when not.
4. The battery, before takeoff and in the air.
5. The warnings that are said aloud.
6. The two windows.
7. The real window and a scripted aircraft.
"""

import ast
import json
import math
import os
import re
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.pop("MAVGCS_WATCH_STATE", None)
os.environ["NO_PROXY"] = "127.0.0.1"

# Always ten minutes past the hour: how strong the wind is now lies between
# two full hours, so what is right to say of it changes with the minutes.
_clock, _MINUTES = time.time, 10
_ahead = _clock() // 3600 * 3600 + 60 * _MINUTES - _clock()
time.time = lambda: _clock() + _ahead

import urllib.request


def no_network(*_a, **_k):
    raise OSError("no network in this test")


urllib.request.urlopen = no_network

from PySide6.QtCore import QEventLoop, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

import ai_helper
import app_paths
import claude_online as online
import conditions
import conditions_windows as windows
import fpv_view
import main as app_main
import map_view
import mavlink_link
import weather_online as weather
from conditions import BAD, CARE, GOOD, KMH, NONE, Forecast, Hour, Watch
from scripted_plane import M, Plane

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % ascii(detail)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


def near(a, b, by):
    return a is not None and b is not None and abs(a - b) <= by


class Stand:
    """A server that stands where the weather service stands."""

    def __init__(self):
        self.heard = []         # (path, headers)
        self.plan = {}
        stand = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                stand.heard.append((self.path, dict(self.headers)))
                plan = stand.plan
                time.sleep(plan.get("wait", 0))
                said = plan.get("body")
                if said is None:
                    said = json.dumps(answer(**plan.get("told", {})))
                try:
                    self.send_response(plan.get("status", 200))
                    for name, value in plan.get("headers", {}).items():
                        self.send_header(name, value)
                    self.end_headers()
                    self.wfile.write(said.encode())
                except OSError:
                    pass                # it has gone away meanwhile

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.url = "http://127.0.0.1:%d/v1/forecast" % self.server.server_port


# hPa: metres above the sea, as on 2026-12-30.
AIR = {950: 540, 900: 990, 850: 1460, 800: 1950, 700: 3010, 600: 4200}


def answer(winds=(5, 5, 5, 5, 5, 5, 5, 5), codes=None, rain=None, ground=40.0,
           **units):
    """What Open-Meteo.com answered on 2026-12-30, with other figures."""
    hour = int(time.time() // 3600 * 3600)
    told = {"time": [hour + 3600 * i for i in range(-1, len(winds) - 1)],
            "wind_gusts_10m": [w * 1.5 for w in winds],
            "precipitation_probability": rain or [0] * len(winds),
            "weather_code": codes or [1] * len(winds)}
    for h in (10, 80, 120, 180):
        told["wind_speed_%dm" % h] = [w * (0.5 + h / 240.0) for w in winds]
        told["wind_direction_%dm" % h] = [270] * len(winds)
    for level, high in AIR.items():     # 1 m/s more every 100 m, from west
        told["geopotential_height_%dhPa" % level] = [high] * len(winds)
        told["wind_speed_%dhPa" % level] = [high / 100.0] * len(winds)
        told["wind_direction_%dhPa" % level] = [270] * len(winds)
        units.setdefault("geopotential_height_%dhPa" % level, "m")
        units.setdefault("wind_speed_%dhPa" % level, "m/s")
    named = dict({"time": "unixtime", "wind_gusts_10m": "m/s"},
                 **{"wind_speed_%dm" % h: "m/s" for h in (10, 80, 120, 180)})
    named.update(units)
    return {"latitude": 40.6, "longitude": 30.1, "elevation": ground,
            "hourly_units": named, "hourly": told}


def until(done, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        time.sleep(0.01)
    return done()


HOME = (40.66, 30.105)


def facts(**other):
    """What the main window tells: 3.2 km south of home, a wind of 24 km/h
    from the north, 10 A, 58 % left of 4000 mAh."""
    way = app_main.ReturnHomeEstimator()
    known = dict(
        heard_ago=0.1, flying=True, airspeed=22.0, capacity=4000.0,
        low_mah=0.0, used=1680.0, amps=10.0, dist=3200.0, home_bearing=0.0,
        too_windy=False, wind_from=0.0, wind=24 / KMH, height=120.0,
        volts=15.2, at=(40.6312, 30.105), home=HOME, seq=1, kind="plane",
        points=[], more=False)
    known.update(other)
    way.set_limits(known["capacity"], known["low_mah"])
    way.set_power(known["amps"], known["used"])
    way.set_distance(known["dist"])
    way.set_home_bearing(known["home_bearing"])
    way.set_wind(known["wind_from"], known["wind"])
    way.set_airspeed(known["airspeed"])
    known.setdefault("takeoff", 1116.0)
    known.setdefault("near", known["dist"] < way.MIN_DISTANCE_M)
    known.setdefault("need", way.needed_mah())
    known.setdefault("home_speed", way.groundspeed_home())
    return known


def watching(told, seconds=40, now=1000.0, kept=None, away=0.0, **settings):
    """A Watch that has been told the same for a while. `away`: m/s."""
    kept = {} if kept is None else kept
    watch = Watch(lambda: kept, kept.__setitem__)
    for name, value in settings.items():
        watch.on_setting(name, value)
    for ago in range(seconds, -1, -1):
        at = now - ago
        watch.on_power(told["amps"], told["used"], at)
        if told["wind"] is not None:
            watch.on_wind(told["wind"], at)
        watch.look(facts(**dict(told, dist=told["dist"] - away * ago)), at)
    return watch


print("")
print("1. the way home and the mission, in the wind")
far, bearing = conditions.leg((40.0, 30.0), (40.0, 30.1))
note("a leg: a tenth of a degree east at 40 north",
     near(far, 8518, 15) and near(bearing, 90.0, 0.1), (far, bearing))
way = app_main.ReturnHomeEstimator()
way.set_wind(300.0, 9.0)
note("the wind triangle is the one of the estimate on the map", all(
    near(conditions.ground_speed(20.0, 300.0, 9.0, b),
         way._groundspeed(20.0, b), 1e-9) for b in range(0, 360, 7)))
note("a wind across that is faster than the plane: no way there",
     conditions.ground_speed(8.0, 90.0, 9.0, 0.0) is None
     and conditions.along([(40, 30), (40.1, 30)], 8.0, 90.0, 9.0)[1] is None)
metres, there = conditions.along([(40.0, 30.0), (40.1, 30.0)], 20.0, 0.0, 5.0)
back = conditions.along([(40.1, 30.0), (40.0, 30.0)], 20.0, 0.0, 5.0)[1]
note("against the wind it takes longer than with it",
     near(there, metres / 15.0, 0.1) and near(back, metres / 25.0, 0.1))
note("a time is never told as longer than it is", [
    conditions.in_words(s) for s in (-3, 9, 59, 69.9, 119, 179, 600)]
    == ["0 s", "0 s", "50 s", "1 min 00 s", "1 min 50 s", "2 min", "10 min"],
    [conditions.in_words(s) for s in (-3, 9, 59, 69.9, 119, 179, 600)])

print("")
print("2. the weather service")
stand = Stand()
real_api, weather.API = weather.API, stand.url


def ask(lat=40.6612345, lon=30.1054321, **plan):
    stand.plan = plan
    asked = weather.Asked(lat, lon)
    until(lambda: asked.done)
    return asked


asked = ask()
path, headers = stand.heard[-1]
query = dict(p.split("=") for p in path.split("?")[1].split("&"))
note("the place goes out to a tenth of a degree, and no nearer",
     query["latitude"] == "40.7" and query["longitude"] == "30.1"
     and "40.66" not in path and "30.105" not in path, path[:60])
note("nothing else is in it but what is wanted", set(query) == {
    "latitude", "longitude", "hourly", "wind_speed_unit", "timeformat",
    "past_hours", "forecast_hours"})
note("nor in the headers: no key, no name", set(headers) <= {
    "Accept-Encoding", "Host", "User-Agent", "Connection"}
    and "MavGCS" not in str(headers), headers)
note("it is asked over a safe line", real_api.startswith("https://"))
note("it was understood", asked.forecast is not None and not asked.problem
     and near(asked.forecast.wind_at(120, time.time())[0], 5.0, 1e-6)
     and near(asked.forecast.wind_at(10, time.time())[0], 2.708, 0.01),
     asked.problem)
for name, plan, words in (
        ("too many questions", {"status": 429}, "asked too often"),
        ("a fault of the service", {"status": 502}, "fault just now (502)"),
        ("a question refused", {"status": 400}, "refused the question (400)"),
        ("led on to somewhere else: not followed", {
            "status": 302, "headers": {"Location": stand.url}}, "(302)"),
        ("no sense in it", {"body": "<html>Log in to the hotel"},
         "makes no sense"),
        ("a list where an answer should be", {"body": "[]"},
         "makes no sense"),
        ("another unit than was asked for", {
            "told": {"wind_speed_120m": "km/h"}}, "makes no sense"),
        ("nothing for this place", {"body": json.dumps(dict(
            answer(), hourly=dict(answer()["hourly"], **{
                "wind_speed_%dm" % h: [None] * 8 for h in (
                    10, 80, 120, 180)})))}, "no forecast for this place")):
    before = len(stand.heard)
    asked = ask(**plan)
    note(name, asked.forecast is None and words in asked.problem
         and len(stand.heard) == before + 1, asked.problem)
weather.Asked.WAIT_S = 0.3
asked = ask(wait=1.0)
note("no answer in time", asked.problem == weather.IN_TIME, asked.problem)
weather.Asked.WAIT_S = 20.0
weather.API = "http://127.0.0.1:1/"
note("nobody there", ask().problem == weather.NOT_REACHED)
weather.API = "http://no-such-place.invalid/"
asked = ask()
note("no internet", asked.problem in (weather.NO_INTERNET,
                                      weather.NOT_REACHED), asked.problem)
weather.API = stand.url
odd = answer()
odd["hourly"]["wind_speed_120m"][1] = 1e9
odd["hourly"]["weather_code"][2] = "fine"
asked = ask(body=json.dumps(odd))
note("a figure that cannot be is taken for none, not shown",
     asked.forecast.hours[1].winds[120] is None
     and asked.forecast.hours[2].code is None)

# A storm told at 20:00 comes between 19:00 and 20:00, and the gusts and the
# chance of rain are of that hour as well. Fog and the wind are of 20:00.
asked = ask(told=dict(codes=[1, 1, 95, 45, 3, 61, 45, 2],
                      rain=[0, 10, 20, 30, 40, 50, 60, 70],
                      winds=(1, 2, 3, 4, 5, 6, 7, 8)))
hours = asked.forecast.hours
note("a storm belongs to the hour before the time it is told for, fog to the "
     "one after it", [h.code for h in hours] == [1, 95, 45, 45, 61, 45, 45, 2],
     [h.code for h in hours])
note("gusts and the chance of rain too, and the wind stands as it is",
     [h.rain for h in hours] == [10, 20, 30, 40, 50, 60, 70, None]
     and [h.gust for h in hours] == [w * 1.5 for w in range(2, 9)] + [None]
     and [round(h.winds[120], 6) for h in hours] == list(range(1, 9)),
     ([h.rain for h in hours], [h.gust for h in hours]))

now = time.time()


def above(takeoff, forecast=None, heights=(100, 500, 1000), **told):
    forecast = forecast or ask(told=told).forecast
    found = [forecast.wind_above(h, takeoff, now) for h in heights]
    return [w and (round(w[0], 2), round(w[1])) for w in found]


note("wind by height: 500 and 1000 m above a takeoff point by the sea",
     above(50.0) == [(4.58, 270), (5.5, 270), (10.5, 270)], above(50.0))
note("and above one 1116 m up: it is another air there",
     above(1116.0, ground=1100.0)
     == [(4.58, 270), (16.16, 270), (21.16, 270)],
     above(1116.0, ground=1100.0))
note("a takeoff point high above the ground of the forecast: the wind of up "
     "there, not of the valley", above(2000.0, ground=1000.0)
     == [(21.0, 270), (25.0, 270), (30.0, 270)],
     above(2000.0, ground=1000.0))
note("one that is as good as level with it, or lies lower: as it was",
     above(89.0) == [(4.58, 270), (5.89, 270), (10.89, 270)]
     and above(50.0, ground=400.0) == above(50.0),
     (above(89.0), above(50.0, ground=400.0)))
note("the height of the takeoff point is not known: only what is known",
     above(None) == [(4.58, 270), None, None], above(None))
note("the rounded place lies on a mountain: no wind out of the ground",
     [row[0] for row in ask(told={"ground": 1500.0}).forecast.hours[0].high]
     == [1950, 3010, 4200])
gap = answer()
for level in (900, 850, 800, 700):
    gap["hourly"]["wind_speed_%dhPa" % level][1:3] = [None, None]
gap = ask(body=json.dumps(gap)).forecast
note("too far between two known heights: none, rather than a guess",
     above(50.0, gap)[1:] == [None, None]
     and above(50.0, gap, (450,)) == [(5.51, 270)], above(50.0, gap))
less = answer()
for name in list(less["hourly"]):
    if "hPa" in name:
        del less["hourly"][name]
del less["elevation"]
note("the service has nothing of the air higher up: the rest stands",
     above(50.0, ask(body=json.dumps(less)).forecast)
     == [(4.58, 270), None, None])
note("nor in another unit than asked for", above(50.0, None, **{
    "wind_speed_900hPa": "km/h", "wind_speed_850hPa": "km/h",
    "wind_speed_800hPa": "km/h", "wind_speed_700hPa": "km/h"})[2] is None)
turned = conditions.between([(400, 10.0, 350.0), (600, 10.0, 10.0)], 500)
note("between north-west and north-east is north, not south",
     near(turned[0], 9.85, 0.01) and min(turned[1], 360 - turned[1]) < 0.01,
     turned)

print("")
print("3. good to fly, or not")
HOUR = time.time() // 3600 * 3600


def forecast(*rows, asked_at=None):
    """rows: (wind at every height in km/h, rain %, code), from this hour."""
    hours = [Hour(HOUR + 3600 * i, {h: r[0] / KMH for h in (10, 80, 120, 180)},
                  {h: 0.0 for h in (10, 80, 120, 180)}, r[0] / KMH, r[1],
                  r[2]) for i, r in enumerate(rows)]
    return Forecast(hours, time.time() if asked_at is None else asked_at)


CRUISE = 79.2 / KMH
note("a third and a half of the cruise speed", [
    conditions.judge(w / KMH, CRUISE)[0] for w in (26, 27, 39, 40)]
    == [GOOD, CARE, CARE, BAD])
note("a storm and freezing rain are not to be flown in, however still",
     [conditions.judge(0.0, CRUISE, 0, c)[0] for c in (95, 99, 66, 57)]
     == [BAD] * 4)
note("snow, fog and rain: take care", [
    conditions.judge(0.0, CRUISE, r, c) for r, c in (
        (0, 73), (0, 45), (50, 61))]
    == [(CARE, "snow"), (CARE, "fog"), (CARE, "rain")])
note("without a cruise speed or a wind it is not called good",
     conditions.judge(1.0, None)[0] == conditions.judge(None, CRUISE)[0]
     == NONE)
clock = [conditions.clock_of(HOUR + 3600 * i) for i in range(9)]


def at(hours, minutes=0):
    return conditions.clock_of(HOUR + 3600 * hours + 60 * minutes)


drawn = forecast((18, 0, 1), (18, 0, 2), (30, 10, 3), (43, 40, 3),
                 (50, 70, 95), (41, 60, 61), (30, 30, 3))
told = drawn.advice(120, CRUISE, time.time())
note("as it was drawn, and to when the wind passes the limit", told == (
    GOOD, "Good until %s" % at(1, 40), "Best time: now until %s." % at(1, 40),
    "Then the wind grows, and from %s thunderstorms are possible. Plan to be "
    "on the ground by %s." % (clock[4], at(1, 40))), told)
calm = forecast(*[(10, 0, 1)] * 9)
note("good all along", calm.advice(120, CRUISE, time.time())[:3]
     == (GOOD, "Good", "Good for the next 6 hours."))
told = forecast((30, 0, 1), (30, 0, 1), (10, 0, 1)).advice(
    120, CRUISE, time.time())
note("strong now, better later", told == (
    CARE, "Take care", "Take care: the wind is strong.",
    "It gets better from %s." % at(1, 20)), told)
told = forecast((30, 0, 1), (45, 0, 1)).advice(120, CRUISE, time.time())
note("strong now, too strong later", told[3]
     == "From %s the wind grows: better not." % at(0, 40), told)

# ---- the review of 2026-12-30


def says(moment, *rows, cruise=CRUISE):
    """The advice at so many minutes past the hour, in one."""
    told = forecast(*rows).advice(120, cruise, HOUR + 60.0 * moment)
    return " ".join(told[2:]).strip()


told = says(50, (22, 0, 1), (34, 0, 1), (34, 0, 1))
note("over the limit now is not good until the next full hour",
     told.startswith("Take care: the wind is strong."), told)
told = says(5, (22, 0, 1), (34, 0, 1), (34, 0, 1))
note("and before that it is good to when it passes it", told.startswith(
    "Best time: now until %s." % at(0, 20)), told)
told = says(58, *[(10, 0, 1)] * 6, (10, 0, 95), (10, 0, 1))
note("six hours are six hours: a storm in the last of them is told", told
     == "Best time: now until %s. Then thunderstorms are possible. Plan to be "
     "on the ground by %s." % (at(6), at(6)), told)
told = says(0, (10, 0, 45), *[(32, 0, 1)] * 8)
note("fog in the first hour does not stay for six", told
     == "Take care: fog is likely. From %s the wind is strong. It does not "
     "get better in the next 6 hours." % at(0, 50), told)
told = says(0, (32, 0, 1), (32, 0, 1), (10, 0, 1), (10, 0, 95), (10, 0, 95))
note("better, and then a storm: both", told
     == "Take care: the wind is strong. It gets better from %s. From %s "
     "thunderstorms are possible." % (at(1, 20), at(3)), told)
told = says(0, (10, 0, 1), (10, 0, 1), (10, 0, 95), cruise=None)
note("a storm to come is told without the cruise speed as well",
     told == "The wind cannot be judged. From %s thunderstorms are possible. "
     "The speed that your plane cruises at is not known." % at(2), told)
told = says(0, (10, 0, 1), (10, 0, 1), (10, 60, 61), (10, 80, 95),
            (10, 80, 95), cruise=None)
note("rain and an hour later a storm: both are told", told
     == "The wind cannot be judged. From %s rain is likely, and from %s "
     "thunderstorms are possible. The speed that your plane cruises at is "
     "not known." % (at(2), at(3)), told)
told = says(0, (32, 0, 1), (10, 0, 1), (10, 60, 61), (10, 80, 95),
            (10, 80, 95))
note("so also where it gets better first", told
     == "Take care: the wind is strong. It gets better from %s. From %s rain "
     "is likely, and from %s thunderstorms are possible."
     % (at(0, 20), at(2), at(3)), told)
told = says(0, (10, 0, 1), (10, 60, 61), (10, 60, 61), (60, 60, 61),
            (60, 60, 61))
note("rain, and later too much wind: both", told
     == "Best time: now until %s. Then rain is likely, and from %s the wind "
     "grows. Plan to be on the ground by %s." % (at(1), at(2, 40), at(1)),
     told)
note("and as before: what stays as it is, stays so", says(
    0, *[(32, 0, 1)] * 9) == "Take care: the wind is strong. It stays so for "
    "the next 6 hours.")
note("without the cruise speed: not judged, and why",
     calm.advice(120, None, time.time())[1::2]
     == ("Not judged", "The speed that your plane cruises at is not known."))

# ---- the second review, of the night of 2026-12-30
RAIN, DRY = (10, 60, 61), (10, 0, 1)
told = says(0, RAIN, RAIN, *[DRY] * 7, cruise=None)
note("rain that ends does not stay for six hours", told
     == "Take care: rain is likely. That is over from %s, but the wind "
     "cannot be judged." % at(2), told)
told = says(0, RAIN, RAIN, DRY, DRY, (10, 80, 95), *[DRY] * 4, cruise=None)
note("nor does a storm after it hide that there is one", told
     == "Take care: rain is likely. From %s thunderstorms are possible: "
     "better not." % at(4), told)
told = says(0, (10, 80, 95), DRY, DRY, RAIN, *[DRY] * 5, cruise=None)
note("a storm now, and rain hours later", told
     == "Better not: thunderstorms are possible. That is over from %s, but "
     "the wind cannot be judged. From %s rain is likely." % (at(1), at(3)),
     told)
note("rain all along stays", says(0, *[RAIN] * 9, cruise=None) == "Take care: "
     "rain is likely. It stays so for the next 6 hours.")
gap = forecast((32, 0, 1), (32, 0, 1), *[DRY] * 7)
gap.hours = [h if i < 2 else h._replace(winds={}, froms={})
             for i, h in enumerate(gap.hours)]
told = gap.advice(120, CRUISE, HOUR)
note("a strong wind, and then none in the forecast: that is not over", told[3]
     == "How it is from %s cannot be judged." % at(2), told)

note("a forecast of two hours ago is old, and one from before midnight of a "
     "clock put back too", forecast((1, 0, 1), asked_at=time.time() - 7300)
     .old(time.time()) and forecast((1, 0, 1), asked_at=time.time() + 600)
     .old(time.time()) and not calm.old(time.time()))
note("one that is over says so",
     drawn.advice(120, CRUISE, HOUR + 9 * 3600)[1] == "Too old")
watch = watching(facts(), AIRSPEED_CRUISE=22.0)
note("not asked yet", watch.weather(1000.0)[1] == "Not asked yet"
     and watch.weather_line(1000.0)[2] == "Weather: not asked yet.")
watch.forecast = drawn
note("the plane's own wind beside it", watch.weather_line(1000.0)[2]
     == "Good until %s. The wind is stronger than forecast." % at(1, 40),
     watch.weather_line(1000.0))
strong = watching(facts(wind=45 / KMH), AIRSPEED_CRUISE=22.0)
strong.forecast = calm
note("what the plane measures counts more than a good forecast",
     strong.weather(1000.0)[0] == BAD
     and "the plane measures 45 km/h" in strong.weather(1000.0)[2]
     and strong.in_short(1000.0) == (BAD, "Better not"),
     strong.weather(1000.0))
strong.forecast = forecast((18, 0, 1), (18, 0, 1), (18, 0, 95), (18, 0, 95))
told = strong.weather(1000.0)
note("better not, and a best time is not named beside it", told[2:] == (
    "Better not: the plane measures 45 km/h of wind.",
    "The forecast has less wind now. From %s thunderstorms are possible."
    % clock[2]), told)
strong.forecast = forecast((10, 0, 1), (10, 0, 1), (10, 60, 61), (10, 80, 95),
                           (10, 80, 95))
told = strong.weather(1000.0)[3]
note("a storm that comes after rain is not left out", told
     == "The forecast has less wind now. From %s rain is likely, and from %s "
     "thunderstorms are possible." % (clock[2], clock[3]), told)
strong.forecast = forecast(*[(10, 0, 1)] * 9)
for hour in strong.forecast.hours:
    hour.winds[120] = None
note("a forecast without a wind there: nothing is said of its wind",
     strong.weather(1000.0)[1:] == (
         "Better not", "Better not: the plane measures 45 km/h of wind.", ""),
     strong.weather(1000.0))
strong.forecast = None
note("nor anything of a forecast that was not asked for",
     strong.weather(1000.0)[2:]
     == ("Better not: the plane measures 45 km/h of wind.", ""),
     strong.weather(1000.0))


def layers(*winds, ground=None, high=()):
    """The same for hours: km/h at 10, 80, 120 and 180 m, and higher up."""
    return Forecast([Hour(
        HOUR + 3600 * i, dict(zip((10, 80, 120, 180), (
            w / KMH for w in winds))), dict.fromkeys((10, 80, 120, 180), 0.0),
        None, 0, 1, high, ground) for i in range(9)], time.time())


for stands in (-0.08, 0.0, 0.12, 0.31, None):
    standing = watching(facts(flying=False, height=stands, wind=None),
                        AIRSPEED_CRUISE=22.0)
    standing.forecast = layers(17, 32, 38, 42)
    note("before takeoff it goes by the wind at 120 m, standing at %s m"
         % stands, standing.height() == 120
         and standing.weather(1000.0)[:2] == (CARE, "Take care"),
         standing.weather(1000.0))
    note("and so does the mission", near(standing.forecast_wind()[0] * KMH,
                                         38, 0.01))
high = watching(facts(height=1000.0, wind=60 / KMH), AIRSPEED_CRUISE=50.0)
high.forecast = layers(10, 20, 22, 24, ground=1100.0, high=(
    (1616.0, 40 / KMH, 0.0), (2116.0, 60 / KMH, 0.0)))
note("1000 m up it is held against the wind of up there", high.height() == 1000
     and near(high.against_forecast(1000.0)[1], 0.0, 0.01)
     and not high.too_high(), (high.height(), high.against_forecast(1000.0)))
high.forecast = layers(10, 20, 22, 24)
note("where the forecast has nothing so high up, it says so",
     high.height() == 180 and high.too_high())
abroad = watching(facts(at=(42.0, 32.0), home=(42.0, 32.0)),
                  AIRSPEED_CRUISE=22.0)
abroad.forecast = forecast(*[(10, 0, 95)] * 9)
abroad.forecast.place = (40.7, 30.1)
abroad.set_say(True)
note("another plane, 215 km away: that is not its weather",
     abroad.weather(1000.0) == (
         NONE, "Another place", "This forecast is for a place 215 km from "
         "here.", "Ask again.") and abroad.against_forecast(1000.0)[1] is None
     and "storm" not in [k for k, _ in abroad._true(1000.0)]
     and "for another place, so it is not told"
     in "\n".join(abroad.told(1000.0)), abroad.weather(1000.0))
abroad.look(facts(at=(40.30, 30.1)), 1000.0)
note("flown 44 km from there, with home there: its storm is told, its wind "
     "is not", abroad.weather(1000.0)[1] == "Another place"
     and abroad.against_forecast(1000.0)[1] is None
     and dict(abroad._true(1000.0)).get("storm")
     == "Thunderstorms are possible at home within two hours.",
     abroad._true(1000.0))
abroad.look(facts(at=(40.30, 30.1), home=None), 1000.0)
note("and nothing where home is not known",
     "storm" not in dict(abroad._true(1000.0)), abroad._true(1000.0))
abroad.look(facts(at=(40.60, 30.25)), 1000.0)
note("15 km from there it is", abroad.weather(1000.0)[1] == "Better not",
     abroad.weather(1000.0))
note("on the ground its wind is only a guess, and not told",
     watching(facts(flying=False, wind=45 / KMH)).wind(1000.0) is None)
note("nor is one that it has not told for a while",
     watch.wind(1000.0) is not None and watch.wind(1011.0) is None)
note("the older name of the cruise speed, in cm/s",
     near(watching(facts(), TRIM_ARSPD_CM=2200.0).cruise(), 22.0, 1e-9))

print("")
print("4. the battery")
watch = watching(facts())
r = watch.battery(1000.0)
note("as it was drawn: 58 % left, home with 44 %, back within 5 minutes",
     (r.state, r.word) == (GOOD, "Enough") and near(r.left, 58, 0.1)
     and near(r.need, 14.5, 0.2) and near(r.there, 43.5, 0.2)
     and near(r.within, 338, 3) and conditions.in_words(r.within) == "5 min"
     and conditions.in_words(r.away) == "1 min 50 s",
     (r.left, r.need, r.within, r.away))
# Its battery message is here up to a second before the main window's own
# word of it: for that long there is the one without the other.
early = Watch(lambda: {}, lambda *_a: None)
early.look(dict(facts(), used=None, amps=None, need=None), 1000.0)
early.on_power(10.0, 1680.0, 1000.5)
told = early.battery(1000.6)
note("half told, just after connecting: no figure yet, and no fault",
     told.state == NONE and told.left is None and told.within is None
     and early.ground(1000.6)[0] == NONE
     and early.mission(1000.6).need is None
     and early.battery_line(1000.6)[0] == NONE and early.told(1000.6),
     early.battery_line(1000.6))
early.look(facts(), 1001.0)
note("and counted as soon as it is told",
     near(early.battery(1001.0).left, 58, 0.1))
# Flown out in steps: at the moment that was told it is just enough.
spare, dist, used = r.away, 3200.0, 1680.0
out = conditions.ground_speed(22.0, 0.0, 24 / KMH, 180.0)
end = facts(dist=dist + out * spare, used=used + 10.0 * spare / 3.6)
left = 4000.0 - end["used"] - end["need"]
note("flying away for as long as it said, it is home with the reserve",
     near(left, 800.0, 5.0), left)
going = watching(facts(), away=out).battery(1000.0)
note("flying away from home, it counts so by itself",
     near(going.within, r.away, 8.0) and going.going > 20.0,
     (going.within, r.away))
homewards = watching(facts(used=2700.0), away=-15.3)
note("on the way home it is not told to turn back",
     homewards.battery(1000.0).word == "Under reserve"
     and "You will land under your reserve of 20 %"
     in homewards.battery_line(1000.0)[2], homewards.battery_line(1000.0))
late = watching(facts(used=2700.0))
note("the reserve is reached: turn back", late.battery_line(1000.0) == (
    CARE, "Turn back", "Battery 32 %. Turn back now, or you use your "
    "reserve."), late.battery_line(1000.0))
note("soon", watching(facts(used=2300.0)).battery(1000.0).word
     == "Turn back soon")
empty = watching(facts(used=3500.0))
note("not enough to get home at all", empty.battery_line(1000.0) == (
    BAD, "Not enough", "Battery 12 %. It is not enough to get home."),
    empty.battery_line(1000.0))
at_home = watching(facts(used=3300.0, dist=20.0))
note("at home it is told to land, not to turn back",
     at_home.battery_line(1000.0) == (
         CARE, "Land", "Battery 18 %. Land now, you are using your reserve."),
     at_home.battery_line(1000.0))
note("a wind it cannot get home against", watching(facts(
    too_windy=True, need=None, home_speed=None)).battery_line(1000.0)[:2]
    == (BAD, "Too windy"))
note("what the plane itself keeps back counts, if it is more", near(
    watching(facts(low_mah=1200.0)).battery(1000.0).reserve, 30.0, 1e-6))
edge = watching(facts())
line = 4000.0 - 800.0 - edge.facts["need"]      # mAh used: just enough
wobble = []
for step, more in enumerate((-8.0, 4.0, -8.0, -60.0, -100.0)):
    for second in range(1, 8):          # a better word waits for five
        at_ = 1000.0 + 7 * step + second
        edge.on_power(10.0, line + more, at_)
        edge.look(facts(used=line + more), at_)
    wobble.append(edge.battery(at_).word)
note("on the line it does not go back and forth", wobble == [
    "Turn back soon", "Turn back", "Turn back", "Turn back",
    "Turn back soon"], wobble)
for name, told, now, words in (
        ("a silent plane", facts(heard_ago=8.0), 1000.0, "not heard now"),
        ("a main window that stopped telling", facts(), 1006.0,
         "not heard now"),
        ("the capacity not told", facts(capacity=0.0), 1000.0,
         "How much the battery holds is not known: BATT_CAPACITY is 0"),
        ("gliding", facts(amps=0.0), 1000.0, "next to no current")):
    r = watching(told).battery(now)
    note("%s: no figures, and why" % name, r.state == NONE
         and r.within is None and words in r.why, r.why)
stale = watching(facts())
stale.look(facts(), 1012.0)
note("the battery not heard of for 12 s: said, not counted on",
     stale.battery(1012.0).left is None
     and "for 12 s" in stale.battery(1012.0).why)
gone = watching(facts(used=0.0))
gone.set_fill(70)
gone.on_power(10.0, 1680.0, 1000.0)
gone.clear()
note("the link closed: nothing is known",
     gone.battery(1000.0).why == "No plane is connected.")
gone.on_power(10.0, 1690.0, 1001.0)
gone.look(facts(used=1690.0), 1001.0)
note("connected again in the air, it is still counted from what was typed",
     near(gone.battery(1001.0).left, 27.75, 0.1))
gone.on_power(0.5, 1.0, 1060.0)
note("another battery, counted from nothing: full again until typed",
     gone.fill == 100 and not gone.typed)

# ---- the review of 2026-12-30
now_full = watching(facts())
now_full.set_fill(59)
note("how full it is, is how full it is now", near(
    now_full.battery(1000.0).left, 59.0, 0.1), now_full.battery(1000.0).left)
now_full.look(facts(used=2080.0), 1001.0)
note("and what is used from then on is taken from that", near(
    now_full.battery(1001.0).left, 49.0, 0.1), now_full.battery(1001.0).left)
changed = watching(facts(used=1600.0))
changed.clear()
changed.set_fill(50)
changed.on_power(0.4, 0.0, 1100.0)
changed.look(facts(used=0.0), 1100.0)
note("typed before the next battery is connected: it is for that one",
     changed.typed and near(changed.battery(1100.0).left, 50.0, 0.1),
     (changed.fill, changed.battery(1100.0).left))
changed.on_power(0.4, 500.0, 1101.0)
changed.on_power(0.4, 0.0, 1200.0)
note("and not for the one after it", not changed.typed)
pulled = watching(facts(used=2500.0))
pulled.look(facts(used=2500.0, heard_ago=20.0), 1020.0)
pulled.set_fill(50)
pulled.on_power(0.4, 0.3, 1040.0)
pulled.look(facts(used=0.3), 1040.0)
note("typed with the battery out and the link still open: for the next one",
     pulled.typed and near(pulled.battery(1040.0).left, 50.0, 0.1),
     (pulled.fill, pulled.battery(1040.0).left))
pulled.on_power(0.4, 0.0, 1041.0)
note("a message that comes a little late is no other battery", pulled.typed)


def around(centre, radius, speed, home, amps=10.0, used=1680.0, start=0.0,
           seconds=60, start_at=1000.0, **more):
    """A Watch of a plane that circles there: (watch, now, last facts)."""
    watch = Watch(lambda: {})
    for second in range(seconds):
        angle = start + second * speed / radius
        at = (centre[0] + radius * math.cos(angle) / 111195.0,
              centre[1] + radius * math.sin(angle) / 111195.0
              / math.cos(math.radians(centre[0])))
        told = facts(at=at, home=home, used=used,
                     dist=conditions.leg(at, home)[0], **more)
        now = start_at + second
        watch.on_power(amps, used, now)
        watch.look(told, now)
        watch.words = getattr(watch, "words", []) + [watch.battery(now).word]
    return watch, now, told


# Coming nearer is not being on its way home (third deep test, 2027-01-02,
# no. 11): in AUTO a leg that only passed home was called "On its way home",
# in green, and "Turn back now" came up to three minutes late.
PAST = [(HOME[0] + 0.0045, HOME[1] + 0.02, "WAYPOINT", 1),
        (HOME[0] + 0.05, HOME[1] + 0.04, "WAYPOINT", 2)]
BACK = [(HOME[0] - 0.002, HOME[1] + 0.001, "WAYPOINT", 1)]


def nearer(mode, used=2300.0, away=-15.0, **told):
    w_ = watching(facts(used=used, mode=mode, **told), away=away)
    return w_.battery(1000.0).word, w_.battery_line(1000.0)[2]


for name, mode, told, home_ in (
        ("RTL", "RTL", dict(points=PAST), True),
        ("no mode known: as before", None, dict(points=PAST), True),
        ("AUTO past home and on", "AUTO", dict(points=PAST), False),
        ("AUTO, the last leg ends at home", "AUTO", dict(points=BACK), True),
        ("AUTO, its mission is over", "AUTO", dict(
            points=PAST, seq=2, over=True), True),
        ("AUTO, and then it stays and circles", "AUTO", dict(
            points=[BACK[0][:2] + ("LOITER", 1)]), False),
        ("AUTO, and a jump back to the start", "AUTO", dict(
            points=BACK, jumps=[2]), False),
        ("AUTO with a mission that is not known", "AUTO", dict(
            points=[]), False),
        ("GUIDED to a place at home", "GUIDED", dict(
            points=[], target=(0.0, 3100.0)), True),
        ("GUIDED past home", "GUIDED", dict(
            points=[], target=(20.0, 7000.0)), False)):
    word, line_ = nearer(mode, **told)
    note("coming nearer, %s: %s" % (name, "on its way home" if home_
                                    else "told when to turn back"),
         ("On its way home" in line_) == home_
         and (home_ or "urn back" in line_), (word, line_))

for radius in (60.0, 150.0, 320.0):
    w_, now_, _ = around(HOME, radius, 22.0, HOME, used=3300.0)
    line = w_.battery_line(now_)
    note("circling over home at %d m under the reserve: land, not turn back"
         % radius, line[1] == "Land" and "Land now" in line[2]
         and "Battery. Land now." in [t for _, t in w_._true(now_)]
         and "Turn back" not in w_.words[31:], (line, set(w_.words)))
w_, now_, _ = around(HOME, 150.0, 22.0, HOME, used=4029.0)
note("at home and counted empty: still land, and not 'not enough to get home'",
     w_.battery_line(now_) == (
         BAD, "Land", "Battery 0 %. Land now, it is counted as empty.")
     and [t for _, t in w_._true(now_)][0] == "Battery. Land now.",
     (w_.battery_line(now_), w_._true(now_)))
for off, radius in ((150.0, 150.0), (200.0, 150.0), (300.0, 150.0),
                    (300.0, 320.0)):
    beside = (HOME[0] - off / 111195.0, HOME[1])
    for start in range(4):
        w_, now_, _ = around(beside, radius, 22.0, HOME, used=3300.0,
                             start=start * math.pi / 2, seconds=170)
        told = w_.words[w_.words.index("Land"):]
        note("circling %d m beside home: one instruction, and not another at "
             "each turn (%d)" % (off, start), set(told) == {"Land"},
             [(i, a) for i, (a, b) in enumerate(zip(told, told[1:]))
              if a != b])
away = Watch(lambda: {})
for second in range(60):
    at = (HOME[0] + 22.0 * second / 111195.0, HOME[1])
    away.on_power(10.0, 3300.0, 1000.0 + second)
    away.look(facts(at=at, used=3300.0, dist=22.0 * second,
                    home_bearing=180.0), 1000.0 + second)
    away.words = getattr(away, "words", []) + [
        away.battery(1000.0 + second).word]
note("flying away from home it is told to turn back, from 500 m on",
     away.words == ["Land"] * 23 + ["Turn back"] * 37, away.words)
FAR = (HOME[0] - 3000.0 / 111195.0, HOME[1])


def blown(radius, speed, wind, start, seconds=200, centre=FAR):
    """Going of a plane that keeps a circle over the ground in a wind from
    the north, second by second, once it is known."""
    watch, angle, seen = Watch(lambda: {}), start, []
    for second in range(seconds):
        angle += conditions.ground_speed(
            speed, 0.0, wind, (math.degrees(angle) + 90.0) % 360.0) / radius
        at = (centre[0] + radius * math.cos(angle) / 111195.0,
              centre[1] + radius * math.sin(angle) / 111195.0
              / math.cos(math.radians(centre[0])))
        watch.on_power(10.0, 1000.0, 1000.0 + second)
        watch.look(facts(at=at, used=1000.0, dist=conditions.leg(
            at, HOME)[0]), 1000.0 + second)
        seen.append(watch._going())
    return seen[90:]


for radius, speed, wind in ((150.0, 14.0, 8.0), (200.0, 14.0, 8.0),
                            (150.0, 16.0, 11.0), (200.0, 16.0, 11.0),
                            (200.0, 16.0, 9.0), (150.0, 22.0, 14.0)):
    seen = [g for start in range(4) for g in blown(
        radius, speed, wind, start * math.pi / 2)]
    note("a slow plane circling in a strong wind (%d m, %d, %d m/s): not on "
         "its way home" % (radius, speed, wind), set(seen) == {0.0},
         (sum(g != 0.0 for g in seen), len(seen)))
seen = set()
for start in range(12):
    w_, now_, _ = around(FAR, 150.0, 16.0, HOME, start=start * math.pi / 6)
    seen.add(w_._going())
note("circling 3 km out, wherever it is on the circle: not on its way home",
     seen == {0.0}, seen)
w_, now_, _ = around(FAR, 150.0, 22.0, HOME, used=3300.0)
note("and there it is told to turn back", w_.battery(now_).word == "Turn back",
     w_.battery(now_).word)
slow = Watch(lambda: {})
for second in range(50):
    at = (HOME[0] - (1174.0 - 7.0 * second) / 111195.0, HOME[1])
    slow.on_power(10.0, 3300.0, 1000.0 + second)
    slow.look(facts(at=at, used=3300.0, dist=conditions.leg(at, HOME)[0]),
              1000.0 + second)
note("straight home at 25 km/h over the ground is on its way home",
     slow._going() < -6.0 and slow.battery(1049.0).word == "Under reserve",
     (slow._going(), slow.battery(1049.0).word))

crawl = Watch(lambda: {})
for second in range(50):
    at = (HOME[0] - (1174.0 - 1.5 * second) / 111195.0, HOME[1])
    crawl.on_power(4.0, 3000.0, 1000.0 + second)
    crawl.look(facts(at=at, used=3000.0, amps=4.0, dist=conditions.leg(
        at, HOME)[0], wind=20.0), 1000.0 + second)
note("and so is one at 5 km/h, against a very strong wind",
     -1.7 < crawl._going() < -1.3 and "way" not in crawl.battery(1049.0).why
     and crawl.battery(1049.0).word == "Under reserve",
     (crawl._going(), crawl.battery(1049.0).word))
held = watching(facts(wind=26.0))
note("it does not get along against the wind now: said so, and not that it "
     "is not known", held.battery(1000.0).word == "Not known"
     and held.battery(1000.0).why == "At the speed it has now, it would not "
     "get home against this wind.", held.battery(1000.0).why)
note("and where no wind is known it is as before", watching(facts(
    airspeed=0.0)).battery(1000.0).why
    == "How fast it would get home is not known yet.")

ground = dict(flying=False, used=0.0, amps=0.4, dist=3.0, wind=None,
              airspeed=0.0, need=None, home_speed=None)
low = watching(facts(volts=15.6, **ground), kept={"battery_cells": 4})
after = watching(facts(volts=16.7, **ground), kept={"battery_cells": 4})
after.look(facts(**dict(ground, volts=15.6, used=1640.0)), 1400.0)
after.on_power(0.4, 1640.0, 1400.0)
note("a full one after its flight: it was full, and the figure holds, but "
     "whether that is enough for another flight is not said",
     after.battery_line(1400.0) == (
         NONE, "Used", "Battery 59 %. It was full at the start.")
     and "good" not in after.ground(1400.0)[2]
     and after.in_short(1400.0) == (NONE, "Used"), after.ground(1400.0))
after.look(facts(**dict(ground, volts=14.4, used=3700.0)), 1401.0)
note("used down under the reserve", after.ground(1401.0)[:2] == (CARE, "Used"),
     after.ground(1401.0))
joined = watching(facts(**dict(ground, volts=15.6, used=1640.0)),
                  kept={"battery_cells": 4})
note("never seen full: it says what it counts with", joined.battery_line(
    1000.0) == (CARE, "Was it full?",
                "Battery 59 %, if it was full at the start.")
     and "used 1640 mAh" in joined.ground(1000.0)[2], joined.ground(1000.0))
joined.set_fill(45)
note("typed then: that is what it has", joined.battery_line(1000.0)[2]
     == "Battery 45 %, as you typed.", joined.battery_line(1000.0))
joined.look(facts(**dict(ground, volts=15.5, used=1840.0)), 1001.0)
joined.on_power(0.4, 1840.0, 1001.0)
note("and it does not become good by using it", joined.battery_line(1001.0)
     == (CARE, "Used, as typed", "Battery 40 %. Counted from 45 %, as typed."),
     joined.battery_line(1001.0))
swapped = watching(facts(**dict(ground, volts=16.72, used=3.0)),
                   kept={"battery_cells": 4})
note("one battery is full", swapped.battery_line(1000.0)[1] == "Full")
swapped.look(facts(**dict(ground, volts=16.72, used=3.0, heard_ago=12.0)),
             1012.0)
swapped.on_power(0.4, 0.3, 1016.0)
swapped.look(facts(**dict(ground, volts=16.08, used=0.3)), 1016.0)
note("and the next one, of 4.02 V a cell, is not, with the link left open",
     swapped.battery_line(1016.0)[:2] == (CARE, "Not full"),
     swapped.battery_line(1016.0))
for volts, cells, words in (
        (12.4, 3, "if it has 3 cells. Type how many it has."),
        (21.0, 5, "if it has 5 cells. Type how many it has."),
        (25.2, 6, "if it has 6 cells. Type how many it has."),
        (33.5, 8, "if it has 8 cells. Type how many it has."),
        (38.0, 9, "if it has 9 cells. Type how many it has."),
        (41.6, 10, "if it has 10 cells. Type how many it has."),
        (45.6, 11, "if it has 11 cells. Type how many it has.")):
    odd = watching(facts(volts=volts, **ground))
    note("%.1f V may be more cells, and those empty: it asks" % volts,
         odd.battery_line(1000.0) == (
             CARE, "How many cells?", "Battery 100 %, " + words)
         and "As %d cells" % cells in odd.ground(1000.0)[2]
         and odd.in_short(1000.0)[0] == CARE and not odd._was_full,
         odd.battery_line(1000.0))
    if cells == 10:
        odd_ten = odd
note("and says what it would be with those", "As 3 cells it would be full, as "
     "4 it has only 3.10 V in each." in watching(facts(
         volts=12.4, **ground)).ground(1000.0)[2]
     and "as 12 it has only 3.47 V" in odd_ten.ground(1000.0)[2])
for cells, kept in ((2, {}), (4, {}), (14, {}), (3, {"battery_cells": 3}),
                    (6, {"battery_cells": 6}), (10, {"battery_cells": 10})):
    plain = watching(facts(volts=cells * 4.18, **ground), kept=kept)
    note("a full %dS is plainly full" % cells, plain.battery_line(1000.0)
         == (GOOD, "Full", "Battery 100 %. It is full."),
         plain.battery_line(1000.0))
note("a battery that is not full", low.ground(1000.0)[:2]
     == (CARE, "Not full") and near(low.cell(1000.0)[0], 3.9, 1e-6))
full = watching(facts(volts=16.7, **ground), kept={"battery_cells": 4})
note("and a full one", full.ground(1000.0)[:2] == (GOOD, "Full"))
note("a guess at the cells is told as one",
     "takes this one for 4 cells" in watching(facts(
         volts=16.7, **ground)).ground(1000.0)[2])
note("cells that cannot be", watching(
    facts(volts=16.7, **ground), kept={"battery_cells": 3}).ground(1000.0)[:2]
    == (CARE, "Look at it"))

ROUTE = [(40.62, 30.12, "WAYPOINT", 1), (40.63, 30.16, "WAYPOINT", 2),
         (40.66, 30.14, "WAYPOINT", 3)]
planned = dict(ground, points=ROUTE, kind="drawn", volts=16.7)
kept = {"battery_cells": 4, "battery_amps": 10.0}
plan = watching(facts(**planned), kept=dict(kept), AIRSPEED_CRUISE=22.0)
m = plan.mission(1000.0)
by_hand = sum(conditions.leg(a, b)[0] for a, b in zip(
    [HOME] + [p[:2] for p in ROUTE], [p[:2] for p in ROUTE] + [HOME]))
note("a drawn mission and the way home, in still air",
     near(m.metres, by_hand, 1) and near(m.seconds, by_hand / 22.0, 0.5)
     and near(m.need, 10 * m.seconds / 3.6 / 40, 0.01)
     and (m.state, m.word, m.wind)
     == (GOOD, "Enough", "without counting wind"), vars(m))
plan.forecast = forecast(*[(24, 0, 1)] * 4)
windy = plan.mission(1000.0)
note("with a forecast its wind is counted: a round trip takes longer",
     windy.seconds > m.seconds * 1.05
     and windy.wind == "with the forecast wind")
plan.set_fill(windy.need + 10)
note("under the reserve: take care", plan.mission(1000.0).state == CARE
     and 0 < plan.mission(1000.0).land < 20, plan.mission(1000.0).land)
plan.set_fill(20)
note("more than there is", plan.mission(1000.0).word == "Not enough")
half = watching(facts(**dict(planned, volts=15.6)), kept=dict(kept),
                AIRSPEED_CRUISE=22.0)
note("a battery that is not full: not a plain yes to the mission",
     half.mission(1000.0).state == CARE
     and half.mission(1000.0).word == "Only if it were full")
note("without the cruise speed, or a current: said, not guessed", [
    watching(facts(**planned), kept=k, **s).mission(1000.0).why for k, s in (
        (dict(kept), {}), ({"battery_cells": 4}, {"AIRSPEED_CRUISE": 22.0}))]
    == ["The speed that it cruises at is not known yet.",
        "Type the current that it flies with."])
flown = watching(facts(points=ROUTE, seq=3)).mission(1000.0)
note("in the air only what is left of it is counted", near(
    flown.metres, conditions.leg((40.6312, 30.105), ROUTE[2][:2])[0]
    + conditions.leg(ROUTE[2][:2], HOME)[0], 1))
note("flown to its end", watching(facts(points=ROUTE, seq=4)).mission(
    1000.0).word == "Flown")
landing = ROUTE[:2] + [(40.655, 30.11, "LAND", 3)]
m = watching(facts(points=landing)).mission(1000.0)
note("one that lands does not fly home after it", m.end == "LAND" and near(
    m.metres, sum(conditions.leg(a, b)[0] for a, b in zip(
        [(40.6312, 30.105)] + [p[:2] for p in landing],
        [p[:2] for p in landing])), 1))
m = watching(facts(points=[ROUTE[0], (40.63, 30.16, "LOITER", 2),
                           ROUTE[2]])).mission(1000.0)
note("one that circles on until called ends there", m.end == "LOITER"
     and m.metres < flown.metres + 9000)
note("no mission", watching(facts()).mission(1000.0).word == "None")
none = Watch(lambda: {}).mission(1000.0)
note("no plane: that is why, and not that there is no mission",
     none.why == "No plane is connected, so the mission is not counted."
     and none.metres is None, none.why)
plain = watching(facts(points=[p + ((),) for p in ROUTE])).mission(1000.0)
stay = [ROUTE[0] + ((),), ROUTE[1][:2] + ("LOITER_TIME", 2,
                                          (1200.0, 0.0, 0.0, 0.0)),
        ROUTE[2] + ((),)]
timed = watching(facts(points=stay)).mission(1000.0)
note("circling for 20 minutes on the way is counted", near(
    timed.seconds - plain.seconds, 1200.0, 0.1)
     and timed.need > plain.need + 80 and not timed.open,
     (plain.need, timed.need))
stay[1] = ROUTE[1][:2] + ("LOITER_TURNS", 2, (5.0, 0.0, -100.0, 0.0))
turns = watching(facts(points=stay)).mission(1000.0)
by_hand = 5 * 2 * math.pi * 100 / 22.0
note("and five turns of 100 m, in the wind a little longer than without",
     by_hand < turns.seconds - plain.seconds < 1.25 * by_hand,
     (turns.seconds - plain.seconds, by_hand))
for what, told in (("LOITER_TURNS", (5.0, 0.0, 0.0, 0.0)),
                   ("LOITER_TO_ALT", (0.0, 0.0, 0.0, 0.0)),
                   ("LOITER_TIME", ())):
    stay[1] = ROUTE[1][:2] + (what, 2, told)
    unknown = watching(facts(points=stay, used=0.0))
    m = unknown.mission(1000.0)
    note("%s without how long: not a plain Enough" % what,
         (m.state, m.word) == (CARE, "Not all counted")
         and "it circles on the way, and that is not counted"
         in "\n".join(unknown.told(1000.0)), (m.state, m.word))
note("where the plane is, is not known", "Where the plane is" in watching(
    facts(points=ROUTE, at=None)).mission(1000.0).why)

kept = {}
flight = watching(facts(**dict(ground)), kept=kept)
for second in range(0, 300):
    flight.on_power(12.0, second * 12.0 / 3.6, 1000.0 + second)
    flight.look(facts(used=second * 12.0 / 3.6), 1000.0 + second)
flight.look(facts(**ground), 1300.0)
note("the current of the last flight is kept for the next",
     near(kept["battery_amps"], 12.0, 0.1)
     and kept["battery_amps_typed"] is False, kept)
flight.set_amps(9.5)
note("until another is typed", kept["battery_amps"] == 9.5
     and kept["battery_amps_typed"] is True)
short = watching(facts(**ground), kept={"battery_amps": 7.0})
for second in range(0, 60):
    short.on_power(40.0, second * 11.0, 1000.0 + second)
    short.look(facts(used=second * 11.0), 1000.0 + second)
short.look(facts(**ground), 1060.0)
note("a hop of a minute does not count for one", short.amps == 7.0)
gap = watching(facts(**ground), kept={"battery_amps": 9.5})
for second in range(200):
    gap.on_power(10.0, second * 10.0 / 3.6, 1000.0 + second)
    gap.look(facts(used=second * 10.0 / 3.6), 1000.0 + second)
gap.clear()
for second in range(500, 680):
    gap.look(facts(used=second * 10.0 / 3.6), 1000.0 + second)
    gap.on_power(10.0, second * 10.0 / 3.6, 1000.0 + second)
gap.look(facts(**dict(ground, used=680 * 10 / 3.6)), 1680.0)
note("connected again in the air: the gap is not part of the current", near(
    gap.amps, 10.0, 0.2), gap.amps)
note("settings that make no sense are not taken", (
    lambda w: (w.reserve, w.cells, w.amps, w.say))(Watch(lambda: {
        "battery_reserve": "20", "battery_cells": 99, "battery_amps": True,
        "say_warnings": "yes"})) == (20, 0, 0.0, False))

OFF = dict(BATT_LOW_VOLT=0.0, BATT_LOW_MAH=0.0, BATT_CRT_VOLT=0.0,
           BATT_CRT_MAH=0.0)
for name, settings, state, words in (
        ("switched off", OFF, BAD, "will not come home by itself"),
        ("not told yet", dict(BATT_LOW_VOLT=0.0), NONE, "has not told"),
        ("what it does is not told yet", dict(OFF, BATT_LOW_VOLT=14.0), NONE,
         "has not told yet what it does"),
        ("it only warns", dict(OFF, BATT_LOW_VOLT=14.0, BATT_FS_LOW_ACT=0.0,
                               BATT_FS_CRT_ACT=1.0), CARE,
         "Low at 14.0 V: it only warns."),
        ("it comes home", dict(OFF, BATT_LOW_VOLT=14.0, BATT_LOW_MAH=800.0,
                               BATT_CRT_VOLT=13.2, BATT_FS_LOW_ACT=1.0,
                               BATT_FS_CRT_ACT=2.0), GOOD,
         "Low at 14.0 V or 800 mAh left: RTL. Critical at 13.2 V: Land.")):
    told = watching(facts(), **settings).own_warning()
    note("the plane's own warning: %s" % name,
         told[0] == state and words in told[2], told)

asking = watching(facts())
note("no window open: the plane is asked nothing",
     asking.to_read(1000.0) == [])
asking.opened()
note("a window is open: the settings that are missing, by their new name",
     set(asking.to_read(1000.0)) == set(conditions.SETTINGS)
     - {conditions.CRUISE_OLD})
note("and not again at once", asking.to_read(1001.0) == [])
asking.on_setting("AIRSPEED_CRUISE", 22.0)
asking.look(facts(), 1004.0)
note("then only what was not answered", "AIRSPEED_CRUISE"
     not in asking.to_read(1004.0))
times = 2
for second in range(1005, 1100):
    asking.look(facts(), float(second))
    times += bool(asking.to_read(float(second)))
note("five times in all, and no more", times == 5, times)
older = watching(facts())
older.opened()
asks = []
for second in range(1001, 1010):
    older.look(facts(), float(second))
    asks.append("TRIM_ARSPD_CM" in older.to_read(float(second)))
note("the old name only when the new one brings nothing",
     asks.index(True) >= 6, asks)
older.look(facts(heard_ago=9.0), 1010.0)
older.opened()
note("and a silent plane is not asked", older.to_read(1010.0) == [])

print("")
print("   the current of level flight")


def flight(*parts, kept=None, told=facts()):
    """(seconds, A, m/s of climb) one after the other."""
    watch, now, high = Watch(lambda: kept or {}), 1000.0, 20.0
    for seconds, amps, climbing in parts:
        for _ in range(seconds):
            now, high = now + 1.0, high + climbing
            watch.on_power(amps, 1680.0, now)
            watch.on_wind(told["wind"], now)
            # What the main window tells is the mean of all, climb or not.
            watch.look(dict(told, height=high), now)
    return watch, now


with_route = facts(points=ROUTE)
watch, now = flight((25, 26.0, 4.0), told=with_route)
note("still climbing after takeoff: the mission is not judged yet",
     watch.flow()[1] == "now" and watch.mission(now).word == "Not known"
     and "flown level" in watch.mission(now).why, watch.mission(now).why)
watch, now = flight((25, 26.0, 4.0), told=with_route,
                    kept={"battery_amps": 11.0})
note("or with the current of the last flight, if there was one",
     watch.flow() == (11.0, "last") and watch.mission(now).land is not None)
watch, now = flight((25, 26.0, 4.0), (30, 10.0, 0.0), told=with_route)
note("then the climb is left out", watch.flow()[1] == "level"
     and near(watch.flow()[0], 10.0, 0.01), watch.flow())
watch, now = flight((60, 10.0, 0.0), (25, 26.0, 4.0))
r = watch.battery(now)
note("climbing far out: no false alarm from the current of the climb",
     near(watch.flow()[0], 10.0, 0.4) and near(r.need, 14.5, 0.8),
     (watch.flow(), r.need))
watch, now = flight((60, 10.0, 0.0), (60, 1.0, -3.0), (4, 10.0, 0.0))
note("nor does a long descent make the battery look better than it is",
     near(watch.flow()[0], 10.0, 0.01), watch.flow())
watch, now = flight((60, 10.0, 0.0), (45, 16.0, 0.0))
note("but flown faster, it counts with what that takes",
     near(watch.flow()[0], 16.0, 0.01), watch.flow())
up = [(2, 10.0, 1.0), (2, 10.0, -1.0)] * 15
note("up and down by two metres, as in any wind, is level flight",
     flight(*up)[0].flow()[1] == "level")
watch.look(facts(**dict(ground, height=0.0)), now + 1.0)
note("landed: the next flight begins afresh", watch.flow()[1] != "level")

print("")
print("5. warnings aloud")


def said(watch, told, start, seconds, **more):
    """[(second, what was said)] of so many seconds of the same."""
    out = []
    for second in range(seconds):
        now = float(start + second)
        watch.on_power(10.0, told["used"], now)
        if told["wind"] is not None:
            watch.on_wind(told["wind"], now)
        watch.look(told, now)
        words = watch.to_say(now)
        if words:
            out.append((second, words))
    return out


quiet = watching(facts(used=2700.0))
note("as delivered nothing is said", not quiet.say
     and said(quiet, facts(used=2700.0), 1001, 90) == [])
quiet.set_say(True)
heard = said(quiet, facts(used=2700.0), 1100, 90)
note("ticked: after three seconds, and once a minute while it stands",
     heard == [(3, "Battery. Turn back now."),
               (63, "Battery. Turn back now.")], heard)
heard = said(quiet, facts(**ground), 1200, 30)
note("on the ground nothing is said", heard == [], heard)
heard = said(quiet, facts(used=2700.0), 1230, 10)
note("the next flight begins afresh", len(heard) == 1, heard)
gusty = watching(facts(), kept={"say_warnings": True}, AIRSPEED_CRUISE=22.0)
heard = said(gusty, facts(wind=30 / KMH), 1001, 200)
note("a strong wind once, not over and over", [t for _, t in heard]
     == ["The wind is strong. Take care."], heard)
gusty = watching(facts(), kept={"say_warnings": True}, AIRSPEED_CRUISE=22.0)
blip = []
for start in range(1001, 1061, 4):
    gusty.set_reserve(60)
    blip += said(gusty, facts(), start, 2)
    gusty.set_reserve(20)
    blip += said(gusty, facts(), start + 2, 2)
note("one that comes and goes within two seconds is not said", blip == [],
     blip)
silent = watching(facts(used=2700.0), kept={"say_warnings": True})
heard = said(silent, facts(used=2700.0, heard_ago=20.0), 1001, 20)
note("nor one about a plane that is not heard", heard == [], heard)
storm = watching(facts(), kept={"say_warnings": True}, AIRSPEED_CRUISE=22.0)
storm.forecast = forecast((24, 0, 1), (24, 80, 95), (24, 80, 95))
heard = said(storm, facts(), 1001, 30)
note("a storm in the next hour", [t for _, t in heard]
     == ["Thunderstorms are possible within two hours."], heard)

print("")
print("   the second review, of the night of 2026-12-30")


def called(state, now=1000.0, **told):
    """A Watch of a plane that calls its own battery so."""
    watch = watching(facts(**told), kept={"say_warnings": True})
    watch.on_called(state, now)
    return watch


for state, word in ((2, "low"), (3, "critical"), (4, "critical")):
    own = called(state)
    note("the plane calls its battery %s (%d): not All right" % (word, state),
         own.battery_line(1000.0) == (
             CARE, "Battery " + word, "Battery 58 % as counted, but the "
             "plane itself calls it " + word + ".")
         and own.in_short(1000.0) == (CARE, "Battery " + word),
         own.battery_line(1000.0))
    own.on_called(state, 1001.0)
    heard = said(own, facts(), 1001, 9)
    note("and it is said aloud, once", [t for _, t in heard]
         == ["Battery. The plane calls it %s." % word], heard)
    note("and to Claude", "the plane itself calls its battery " + word
         in "\n".join(own.told(1009.0)))
for state in (0, 1, 5, 6, 7):
    note("%d is no such word" % state, called(state).battery(1000.0).word
         == "Enough")
note("what is worse by the count stays as it is", [
    called(3, used=u).battery(1000.0).word for u in (2700.0, 3500.0)]
    == ["Turn back", "Not enough"])
note("Turn back soon is not worse than what the plane says",
     called(3, used=2300.0).battery(1000.0).word == "Battery critical")
own = called(3, used=2300.0)
own.on_called(1, 1001.0)
note("it takes it back: so does this", own.battery(1001.0).word
     == "Turn back soon")
note("said 12 s ago is not now", called(3, now=988.0).battery(1000.0).word
     == "Enough")
blind = Watch(lambda: {})
blind.look(dict(facts(), used=None, capacity=None), 1000.0)
blind.on_called(3, 1000.0)
note("said also where nothing can be counted", blind.battery_line(1000.0)
     == (CARE, "Battery critical", "Battery: the plane itself calls it "
         "critical."), blind.battery_line(1000.0))
own = called(3, volts=16.7, **ground)
note("on the ground too", own.in_short(1000.0) == (CARE, "Battery critical")
     and own.battery_line(1000.0)[2] == "Battery 100 % as counted, but the "
     "plane itself calls it critical.", own.battery_line(1000.0))
own = called(3, points=ROUTE, used=400.0)
note("nor is the mission a plain Enough", (own.mission(1000.0).state,
     own.mission(1000.0).word) == (CARE, "Battery critical"))
own.clear()
own.look(facts(), 1001.0)
own.on_power(10.0, 1680.0, 1001.0)
note("another link: that word was not of this one", own.called(1001.0) == "")

again = watching(facts(used=2300.0), now=1000.0)
again.look(facts(used=2300.0, heard_ago=8.0), 1008.0)
again.look(facts(used=2300.0), 1009.5)
again.on_power(10.0, 0.0, 1010.0)
note("the autopilot starts anew in the air: the battery is the same one, "
     "and at no moment full, nor twice as empty",
     near(again.battery(1010.0).left, 42.5, 0.1), again.battery(1010.0).left)
again.look(facts(used=0.0), 1010.5)
again.on_power(10.0, 40.0, 1011.0)
again.look(facts(used=40.0), 1011.0)
note("and it counts on from there", near(again.battery(1011.0).left, 41.5,
                                         0.1), again.battery(1011.0).left)
again.look(facts(used=40.0, heard_ago=8.0), 1019.0)
again.on_power(10.0, 1.0, 1021.0)
again.look(facts(used=1.0), 1021.0)
note("a second time as well", near(again.battery(1021.0).left, 41.5, 0.1),
     again.battery(1021.0).left)
slow = watching(facts(used=2300.0))
slow.set_fill(50)
slow.look(facts(used=2300.0, heard_ago=6.0), 1006.0)
slow.on_power(10.0, 2294.0, 1007.0)
slow.look(facts(used=2294.0), 1007.0)
note("a message out of turn after a break is no start from nothing",
     slow.typed and near(slow.battery(1007.0).left, 50.0, 0.2),
     (slow.typed, slow.battery(1007.0).left))
typed = watching(facts(used=1200.0))
typed.set_fill(60)
typed.on_power(10.0, 0.0, 1008.0)
typed.look(facts(used=0.0), 1008.0)
note("what was typed stands then", typed.typed and typed.fill == 60
     and near(typed.battery(1008.0).left, 60.0, 0.1),
     (typed.fill, typed.battery(1008.0).left))
typed.on_power(0.4, 20.0, 1012.0)
typed.look(facts(**dict(ground, used=20.0)), 1012.0)
typed.look(facts(**dict(ground, used=20.0, heard_ago=80.0)), 1092.0)
typed.on_power(0.4, 0.0, 1094.0)
note("landed, and a minute and a half later a battery that counts from "
     "nothing: another one", not typed.typed and typed.fill == 100)

jumping = dict(points=ROUTE, more=True, used=400.0)
note("(without a jump that battery is enough)",
     watching(facts(**jumping)).mission(1000.0).word == "Enough")
jump = watching(facts(jumps=(3,), **jumping))
m = jump.mission(1000.0)
note("a mission that jumps back repeats a part, and that is not counted: no "
     "plain Enough", (m.state, m.word) == (CARE, "Not all counted")
     and "it repeats a part of itself, and that is not counted"
     in "\n".join(jump.told(1000.0)), (m.word, jump.told(1000.0)))
note("once it is past the jump, it is", watching(facts(
    jumps=(3,), seq=4, **dict(jumping, points=ROUTE + [
        (40.65, 30.12, "WAYPOINT", 4)]))).mission(1000.0).word == "Enough")

over = watching(facts(points=ROUTE, seq=3, over=True))
note("the plane says the mission is over: flown, and not so many km left",
     (over.mission(1000.0).word, over.mission(1000.0).why)
     == ("Flown", "The mission is flown to its end."),
     vars(over.mission(1000.0)))
note("on the ground, or only drawn, that says nothing of it", [
    watching(facts(**dict(told, over=True)), kept=dict(
        battery_cells=4, battery_amps=10.0), AIRSPEED_CRUISE=22.0)
    .mission(1000.0).word for told in (planned, dict(planned, kind="plane"))]
    == ["Enough", "Enough"])

for speeds, words in (
        ([1.0] * 41, "How fast it flies is not known now."),
        ([22.0] * 30 + [0.4] * 11, "")):
    ill = Watch(lambda: {})
    for second, speed in enumerate(speeds):
        ill.on_power(10.0, 400.0, 960.0 + second)
        ill.on_wind(3.2, 960.0 + second)
        ill.look(facts(airspeed=speed, used=400.0, points=ROUTE, wind=3.2),
                 960.0 + second)
    m = ill.mission(1000.0)
    note("an airspeed sensor that has failed is no strong wind (%s)"
         % (words or "just now"), m.word == ("Not known" if words
                                             else "Enough")
         and m.why == words, (m.word, m.why))

swapped = watching(facts(restarts=0), AIRSPEED_CRUISE=22.0, BATT_LOW_VOLT=14.0)
swapped.opened()
swapped.look(facts(restarts=1), 1010.0)
note("started anew in the air: its settings are the same",
     swapped.cruise() == 22.0)
swapped.look(facts(restarts=1, **ground), 1011.0)
swapped.look(facts(restarts=1, heard_ago=60.0, **ground), 1071.0)
swapped.look(facts(restarts=2, **ground), 1090.0)
note("another plane on the same link: nothing of the first one's stands",
     swapped.settings == {} and swapped.own_warning()[1] == "Not known",
     swapped.settings)
note("and with a window open they are read again", set(swapped.to_read(1090.0))
     == set(conditions.SETTINGS) - {conditions.CRUISE_OLD})
swapped.on_setting("AIRSPEED_CRUISE", 15.0)
swapped.look(facts(restarts=2, **ground), 1091.0)
note("once", swapped.cruise() == 15.0)


def flown(silent, down=0, beats=True):
    """A flight, `down` seconds on the ground, `silent` seconds of nothing.
    Then it is switched on again, and what it has used counts from nothing:
    before that comes one look, with "it flies" still of before."""
    watch, at = watching(facts(restarts=0, volts=15.9, used=0.0),
                         AIRSPEED_CRUISE=22.0), 1000.0
    for second in range(30 + down):
        at += 1.0
        there = ground if second >= 30 else {}
        watch.on_beat(at)
        watch.on_power(10.0, 2700.0, at)
        watch.look(facts(restarts=0, **dict({"volts": 14.9, "used": 2700.0},
                                            **there)), at)
    now = dict(there, volts=None, used=2700.0)
    watch.look(facts(restarts=0, **dict(now, heard_ago=float(silent))),
               at + silent)
    at += silent + 0.5
    watch.look(facts(restarts=0, **now), at)
    at += 0.5
    if beats:
        watch.on_beat(at)
    watch.look(facts(restarts=1, **dict(ground, volts=None, used=2700.0)), at)
    watch.on_power(0.6, 0.0, at + 1.0)
    watch.look(facts(restarts=1, **dict(ground, volts=16.7, used=0.0)),
               at + 1.0)
    return watch, at + 1.0


for silent, down, left, words in (
        (7, 0, 32.5, "a restart in the air: the same battery"),
        (45, 0, 100.0, "landed out of reach, and fetched: a new one"),
        (12, 0, 32.5, "twelve seconds of nothing in the air"),
        (12, 8, 100.0, "landed, and a new one within half a minute")):
    watch, at = flown(silent, down)
    note("%s: %.0f %%" % (words, left),
         abs(watch.battery(at).left - left) < 0.1,
         (watch.battery(at).left, watch._used_then))
    note("   and the settings of the plane %s" % (
        "stand" if left < 100.0 else "are read again"),
         (watch.cruise() == 22.0) == (left < 100.0), watch.settings)

for right, high, low, flat in ((4, 17.03, 16.99, 12.6), (6, 25.55, 25.4, 19.0),
                               (3, 12.80, 12.70, 9.6)):
    much = watching(facts(**dict(ground, volts=high)), seconds=3)
    much.look(facts(**dict(ground, volts=low)), 1001.0)
    note("%d cells, full and measured a little high: %d at %.2f V"
         % (right, right, low), much.cell(1001.0)[1] == right,
         much.cell(1001.0))
    much.look(facts(volts=flat), 1002.0)
    note("   and so it stays, down to %.1f V" % flat,
         much.cell(1002.0)[1] == right, much.cell(1002.0))
up = watching(facts(volts=12.78), seconds=3)
up.look(facts(volts=12.70), 1001.0)
note("met in the air, four cells nearly empty stay four",
     up.cell(1001.0)[1] == 4, up.cell(1001.0))
usb = watching(facts(**dict(ground, volts=16.7)), seconds=3)
usb.look(facts(**dict(ground, volts=0.0)), 1001.0)
usb.look(facts(**dict(ground, volts=12.55)), 1002.0)
note("four cells taken out, on USB, and three put in",
     usb.cell(1002.0)[1] == 3, usb.cell(1002.0))

own = called(2, used=2300.0)
heard = said(own, facts(used=2300.0), 1000, 9)
note("the plane calls it low, and two minutes are left: both are said",
     [t for _, t in heard] == ["Battery. The plane calls it low.",
                               "Battery. Turn back within two minutes."],
     heard)
note("and the time stands in the line", re.match(
    r"Battery \d+ % as counted, but the plane itself calls it low\. Turn "
    r"back within .+\.$", own.battery_line(1000.0)[2]) is not None,
     own.battery_line(1000.0))

far_off = watching(facts(at=(41.0, 30.1)))
far_off.forecast = conditions.Forecast(calm.hours, time.time(),
                                       place=(40.6, 30.1))
note("(45 km from there: another place)", far_off.in_use() is None)
far_off.look(facts(at=None, heard_ago=12.0), 1012.0)
note("and still so when it is not heard", far_off.in_use() is None
     and far_off.weather(1012.0)[1] == "Another place",
     far_off.weather(1012.0))

pack = watching(facts(volts=16.4, **ground))
note("a full pack of four", pack.cell(1000.0)[1] == 4)
pack.look(facts(volts=16.0), 1001.0)
pack.look(facts(volts=12.5), 1002.0)
note("is still one of four as it sags", pack.cell(1002.0) == (12.5 / 4, 4)
     and "3.12 V in each of 4 cells (MavGCS's guess" in
     "\n".join(pack.told(1002.0)), (pack.cell(1002.0), pack.told(1002.0)[2]))
pack.look(facts(volts=12.6, **dict(ground, used=2900.0)), 1003.0)
note("and after the landing", pack.cell(1003.0)[1] == 4)
pack.look(facts(volts=0.2, **ground), 1010.0)
pack.look(facts(volts=12.5, **ground), 1040.0)
note("taken out, and one of three put in: three", pack.cell(1040.0)[1] == 3,
     pack.cell(1040.0))
pack.look(facts(volts=16.4, **ground), 1041.0)
pack.on_power(0.4, 900.0, 1041.0)
pack.on_power(0.4, 0.0, 1100.0)
pack.look(facts(volts=12.5, **ground), 1100.0)
note("and also where that was not seen", pack.cell(1100.0)[1] == 3)
pack = watching(facts(volts=12.5))
note("(connected to in the air, it can only guess)",
     pack.cell(1000.0)[1] == 3)
pack.look(facts(volts=14.0), 1001.0)
pack.look(facts(volts=12.5), 1002.0)
note("and it learns from the highest it has seen", pack.cell(1002.0)[1] == 4)
pack = watching(facts(volts=12.5), kept={"battery_cells": 4})
note("typed, it is no guess", "3.12 V in each of 4 cells\n"
     in "\n".join(pack.told(1000.0)))

circles = watching(facts(points=ROUTE[:2] + [(40.66, 30.14, "LOITER", 3)]))
note("Claude is told that the mission ends in circling",
     "it circles at the last point until the pilot calls it home, and that "
     "is not counted" in "\n".join(circles.told(1000.0)))
note("but of no other mission", "calls it home" not in "\n".join(
    watching(facts(points=ROUTE)).told(1000.0)))

print("")
print("   what Claude is told")
lines = "\n".join(storm.told(1030.0))
note("the figures, as they stand in the windows",
     "58 % left of 4000 mAh; the pilot's reserve is 20 %" in lines
     and "needs 14 %, there with 44 %. MavGCS says: Enough" in lines
     and "the plane cruises at 79" in lines, lines)
limit = watching(facts(low_mah=1200.0))
note("the plane's own limit is told, where it is what counts",
     "20 %, but the plane's own limit of 30 % is higher and counts"
     in "\n".join(limit.told(1000.0)), limit.told(1000.0)[1])
note("on the ground too", "limit of 30 %" in "\n".join(watching(
    facts(low_mah=1200.0, **ground)).told(1000.0)))
note("and never a place", not any(
    s in lines for s in ("40.6", "30.1", "40.7")), lines)
note("with nothing known it says so", "No plane is connected."
     in "\n".join(Watch().told(0.0)) and "no forecast was asked for"
     in "\n".join(Watch().told(0.0)))

print("")
print("6. the windows")
app = QApplication.instance() or QApplication([])


def spin(seconds, done=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.005)
    return done()


class Mouth:
    problem = ""

    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)

    def shut(self):
        self.said.append("(shut)")


def texts(window):
    return "\n".join(l.text() for l in window.findChildren(QLabel)
                     if l.isVisible())


def pressed(window, text):
    return next(b for b in window.findChildren(QPushButton)
                if b.text() == text)


class Pocket:
    lasting, where = True, "a pocket"

    def read(self):
        return "k"


kept = {"claude_on": True, "battery_cells": 4}
helper = ai_helper.Helper(lambda: kept, kept.__setitem__)
known = {"connected": True, "heard_ago": 0.1, "rates": (4.0, 2.0, False),
         "adsb": "on", "lat": None, "lon": None, "amsl": None, "last": None,
         "check": lambda: {      # for "Ready to fly?": see test_ready.py
             "armed": False, "home": None, "drawn": 0, "sent": 0,
             "fence": "off"}}
mouth = Mouth()
claude = online.Claude(lambda: kept, kept.__setitem__, Pocket())
window = ai_helper.HelperWindow(helper, lambda: known, None, claude, mouth,
                                app_main.NumberBox)
panel = window.conditions
note("the AI Helper is as high as it was drawn",
     (window.width(), window.height()) == (440, 750), window.size())
note("not open yet: nothing is to be asked of the plane",
     not helper.watch.wanted)
window.show()
note("nothing known: it says so in both lines",
     [l.text() for l in panel.lines] == [
         "Battery: no plane is connected.", "Weather: not asked yet."]
     and panel.head.word.text() == "Not known",
     [l.text() for l in panel.lines])
pressed(window, "Weather...").click()
sky = panel._windows[windows.WeatherWindow]
note("no place is known: there is nothing to ask for, and it says why",
     sky.isVisible() and not sky.get_btn.isEnabled()
     and "is not known yet" in sky.says.text(), sky.says.text())
note("what leaves the computer stands there before it does", all(
    s in texts(sky) for s in ("the place, rounded to about 10 km",
                              "the exact place", "Open-Meteo.com",
                              "up to 90 days")))
known.update(lat=40.6612345, lon=30.1054321)
window.refresh()
before = len(stand.heard)
spin(1.3)
note("it is not asked by itself", len(stand.heard) == before
     and sky.get_btn.isEnabled())
helper.watch.on_setting("AIRSPEED_CRUISE", 22.0)
helper.watch.on_wind(50 / KMH, time.monotonic())
helper.watch.look(facts(), time.monotonic())
window.refresh()
note("better not, before any forecast was asked for: it says why",
     sky.top.word.text() == "Better not" and "the plane measures 50 km/h of "
     "wind" in sky.says.text() and "Nothing is asked by itself"
     in sky.says.text(), sky.says.text())
helper.watch.clear()
stand.plan = {"status": 503}
sky.get_btn.click()
spin(4.0, lambda: panel.weather.problem)
sky.close()
window.refresh()
note("asked, and no answer: the AI Helper says that, its window closed or not",
     panel.lines[1].text().startswith("Weather: no answer. The weather "
                                      "service has a fault"),
     panel.lines[1].text())
pressed(window, "Weather...").click()
HILL = {"told": {"ground": 1100.0}}
stand.plan = dict(HILL, wait=0.4)
sky.get_btn.click()
note("asking: it says so, and cannot be pressed twice",
     sky.top.word.text().startswith("Asking...")
     and not sky.get_btn.isEnabled())
note("in the AI Helper too", panel.lines[1].text() == "Weather: asking...",
     panel.lines[1].text())
spin(4.0, lambda: helper.watch.forecast is not None)
helper.watch.on_setting("AIRSPEED_CRUISE", 22.0)
window.refresh()
note("one press, one question", len(stand.heard) == before + 2)
note("the answer", sky.after.isVisible() and not sky.before.isVisible()
     and "Good for the next 6 hours." in sky.says.text()
     and sky.hours.text().count("Good") == 6
     and sky.hours.text().count(">now<") == 1
     and "Open-Meteo.com" in sky.asked.text(), sky.says.text())
note("wind by height: the plane has not told its takeoff point yet",
     ">SFC (Surface)<" in sky.heights.text()
     and sky.heights.text().endswith(
         "<tr><td>10</td><td>16</td><td>-</td><td>-</td></tr></table>")
     and "has not told yet" in sky.above.text(), sky.heights.text())
helper.watch.look(facts(), time.monotonic())
window.refresh()
note("SFC, 100, 500 and 1000 m above it", all(
    ">%s</span>" % h in sky.heights.text() for h in (
        "SFC (Surface)", "100 m", "500 m", "1000 m"))
    and sky.heights.text().endswith(
        "<tr><td>10</td><td>16</td><td>58</td><td>76</td></tr></table>")
    and sky.above.text()
    == "100, 500 and 1000 m are above the takeoff point.",
    sky.heights.text())
was = helper.watch.forecast
for hour in was.hours:
    helper.watch.forecast.hours[was.hours.index(hour)] = hour._replace(
        ground=600.0)
window.refresh()
note("on a mountain it says that SFC is of the valley", "516 m above the "
     "ground of this forecast" in sky.above.text(), sky.above.text())
for hour in was.hours:
    was.hours[was.hours.index(hour)] = hour._replace(ground=1100.0)
stand.plan = {"status": 503}
sky.again_btn.click()
spin(4.0, lambda: panel.weather.problem)
window.refresh()
note("no answer the second time: why, and the first one stays with its time",
     helper.watch.forecast is was and "(503)" in sky.trouble.text()
     and sky.trouble.isVisible() and sky.after.isVisible(),
     sky.trouble.text())
was.asked_at -= 7300
window.refresh()
note("a forecast that is too old is not shown any more",
     not sky.after.isVisible() and sky.top.word.text() == "Old"
     and "(503)" in panel.lines[1].text(), panel.lines[1].text())
panel.weather.problem = ""
window.refresh()
note("and in the AI Helper it is old too",
     panel.lines[1].text() == "The forecast is old. Ask again.",
     panel.lines[1].text())
was.asked_at += 7300
known.update(lat=None, lon=None, last=(40.6612345, 30.1054321))
window.refresh()
note("where the plane is, is not known now: the title does not say it is",
     sky.top.title.text() == "Weather where the plane was last",
     sky.top.title.text())
stand.plan = HILL
sky.again_btn.click()
spin(4.0, lambda: helper.watch.forecast is not was)
window.refresh()
note("not heard now: for where it was last, and it says so",
     sky.top.title.text() == "Weather where the plane was last")


def tell(told, seconds=35):
    now = time.monotonic()
    for ago in range(seconds, -1, -1):
        helper.watch.on_power(told["amps"], told["used"], now - ago)
        if told["wind"] is not None:
            helper.watch.on_wind(told["wind"], now - ago)
        helper.watch.look(told, now - ago)
    window.refresh()


for name, value in OFF.items():
    helper.on_setting(name, value)
tell(facts(volts=15.6, points=ROUTE, kind="drawn", **ground))
pressed(window, "Battery...").click()
pack = panel._windows[windows.BatteryWindow]
note("before takeoff", pack.ground.isVisible() and not pack.flight.isVisible()
     and pack.pack.word.text() == "Not full"
     and "3.90 V" in texts(pack) and "4000 mAh" in texts(pack)
     and pack.own.word.text() == "Switched off"
     and "Type the current" in pack.plan_says.text(), texts(pack))
wide = pack.amps_says.fontMetrics().horizontalAdvance
note("the row with the current is no wider than with the longest of its "
     "texts that fits on a Mac",
     wide(pack.amps_says.text()) <= wide("as on the last flight."),
     pack.amps_says.text())
pack.amps.setFocus()
pack.amps.lineEdit().selectAll()
QTest.keyClicks(pack.amps, "9,5")
note("9,5 typed with a comma is 9.5, and is kept", kept["battery_amps"] == 9.5
     and pack.amps_says.text() == "as you typed."
     and "You would land with" in pack.plan_says.text(),
     (kept, pack.plan_says.text()))
pack.fill.lineEdit().selectAll()
QTest.keyClicks(pack.fill, "70")
note("how full it is", helper.watch.fill == 70
     and pack.pack_says.text() == "Counted from 70 %, as you typed."
     and panel.lines[0].text() == "Battery 70 %, as you typed.",
     panel.lines[0].text())


def typing(box, text, leave=True):
    """Selects what stands there and types; what the box shows after it."""
    box.typed_at = 0.0
    box.setFocus()
    box.lineEdit().selectAll()
    QTest.keyClicks(box, text)
    shown = box.text()
    if leave:
        box.clearFocus()
        pack.setFocus()
        box.typed_at = 0.0
        window.refresh()
    return shown


shown = typing(pack.reserve, "95", leave=False)
note("a reserve of 95 is not possible: the 20 counts on, and it says so",
     shown.startswith("95") and helper.watch.reserve == 20
     and kept.get("battery_reserve") == 20
     and pack.trouble.isVisible() and pack.trouble.text()
     == "Reserve: 95 % is not possible. Allowed here: 0 to 90 %. MavGCS "
     "counts with 20 %.", (shown, helper.watch.reserve, pack.trouble.text()))
QTest.keyClick(pack.reserve, Qt.Key.Key_Backspace)
note("taken back to 9, it is 9", helper.watch.reserve == 9
     and not pack.trouble.isVisible(), helper.watch.reserve)
typing(pack.reserve, "205")
note("left with a number that is not possible: the one that counts is shown",
     helper.watch.reserve == 9 and pack.reserve.text() == "9 %"
     and not pack.trouble.isVisible(), pack.reserve.text())
typing(pack.reserve, "20")
note("and one that is possible is taken", helper.watch.reserve == 20
     and pack.reserve.text() == "20 %", pack.reserve.text())
kept.pop("battery_cells"), setattr(helper.watch, "cells", 0)
window.refresh()
typing(pack.cells, "16")
note("16 cells are not possible: the guess stays a guess",
     helper.watch.cells == 0 and pack.cells.text() == "4", pack.cells.text())
typing(pack.cells, "4")
note("the guess typed as it is: now it is known", helper.watch.cells == 4)
helper.watch.put_fill(100, False, 0.0)
typing(pack.fill, "105")
note("105 % full is not possible: nothing was typed then",
     (helper.watch.fill, helper.watch.typed) == (100, False)
     and pack.fill.text() == "100 %", pack.fill.text())
typing(pack.fill, "70")
helper.watch.look(facts(**dict(ground, volts=15.6, used=400.0)),
                  time.monotonic())
window.refresh()
note("the box shows what is left now", pack.fill.text() == "60 %"
     and panel.lines[0].text() == "Battery 60 %. Counted from 70 %, as typed.",
     (pack.fill.text(), panel.lines[0].text()))
helper.watch.look(facts(**dict(ground, volts=15.6, points=ROUTE,
                               kind="drawn")), time.monotonic())
window.refresh()
pack.amps.clearFocus()
pack.setFocus()
wheel = QWheelEvent(QPointF(5, 5), QPointF(pack.reserve.mapToGlobal(
    QPoint(5, 5))), QPoint(0, 120), QPoint(0, 120), Qt.MouseButton.NoButton,
    Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
app.sendEvent(pack.reserve, wheel)
note("the wheel in passing changes no number", helper.watch.reserve == 20
     and pack.reserve.value() == 20, helper.watch.reserve)
note("silent as delivered", not pack.aloud.isChecked() and not mouth.said)
pack.aloud.click()
note("ticked: it is kept, and heard once", kept["say_warnings"] is True
     and mouth.said == ["Warnings will be said aloud."], mouth.said)
mouth.problem = "This computer has no English voice."
window.refresh()
note("a voice that fails is not hidden",
     mouth.problem in texts(pack))
mouth.problem = ""
helper.watch.put_fill(100, False, 0.0)
helper.watch._away.clear()              # it has not flown there: it is told so
tell(facts(points=[(40.63, 30.14, "WAYPOINT", 1),
                   (40.655, 30.15, "WAYPOINT", 2)]))
note("in the air", pack.flight.isVisible() and not pack.ground.isVisible()
     and all(s in texts(pack).replace("&nbsp;", " ") for s in (
         "58 %", "5 min", "44 %", "Home is 3.2 km away, against a wind of 24 "
         "km/h. You make 55 km/h, so it takes about 3 min and needs 580 "
         "of 2320 mAh (14 %).",
         "it would be <b>1 min 50 s</b>")), pack.way_says.text())
note("the wind it counts with is one of now", "the wind the plane measures now"
     in pack.counted.text(), pack.counted.text())
heard_at, helper.watch._wind_at = helper.watch._wind_at, 0.0
window.refresh()
note("or was", "the wind that the plane measured last" in pack.counted.text(),
     pack.counted.text())
helper.watch._wind_at = heard_at
helper.watch.look(facts(moved=True, points=ROUTE), time.monotonic())
window.refresh()
note("a waypoint moved, and not sent: it says so", "counted as the plane "
     "has it, until you press Update." in pack.rest_says.text(),
     pack.rest_says.text())
note("the AI Helper's own line", panel.lines[0].text()
     == "Battery 58 %. Turn back within 5 min.", panel.lines[0].text())
tell(facts(used=2700.0))
note("turn back: in both, and in amber", pack.way.word.text() == "Turn back"
     and panel.head.word.text() == "Turn back"
     and windows.AMBER in panel.lines[0].styleSheet()
     and "now" in [v.text() for _, v in pack.way_tiles._pairs])
helper.watch.look(facts(heard_ago=9.0), time.monotonic())
window.refresh()
note("the plane is not heard: no old figure is left standing",
     [v.text() for _, v in pack.way_tiles._pairs] == ["--"] * 3
     and pack.way.word.text() == "Not known"
     and "not heard now" in panel.lines[0].text(), texts(pack))
spin(0.2)
for each in (window, sky, pack):
    cut = [(l.text()[:40], l.height(), l.heightForWidth(l.width()))
           for l in each.findChildren(QLabel)
           if l.isVisible() and l.wordWrap() and l.window() is each
           and l is not window.orders
           and l.height() < l.heightForWidth(l.width()) - 1]
    note("nothing is cut off, Enter presses nothing: %s" % each.windowTitle(),
         not cut and not any(b.autoDefault() or b.isDefault()
                             for b in each.findChildren(QPushButton)), cut)
sent = []
claude.ask = lambda title, text: sent.append((title, text))
tell(facts())
helper.on_vehicle("AUTO", True)
pressed(pack, "Ask Claude").click()
note("Ask Claude: the figures and the question, and no place",
     len(sent) == 1 and sent[0][0] == "Weather and battery"
     and "58 % left of 4000 mAh" in sent[0][1]
     and "THE WIND AND THE WEATHER" in sent[0][1]
     and "40.6" not in sent[0][1] and "30.1" not in sent[0][1], sent)
claude.on = False
window.refresh()
note("Claude is off: the button is grey",
     not pressed(pack, "Ask Claude").isEnabled())
window.close()
note("the AI Helper closed, the Battery window goes on by itself",
     pack.isVisible() and pack._timer.isActive() and helper.watch.wanted)
drawn_again = []
pack.draw = drawn_again.append
spin(2.5, lambda: drawn_again)
note("and is drawn every second", bool(drawn_again))
del pack.draw


def broken(*_a):
    raise RuntimeError("a fault")


helper.watch.battery_line, fine = broken, helper.watch.battery_line
sys.stderr, screen = open(os.devnull, "w"), sys.stderr
panel.second()
sys.stderr = screen
note("a fault in it is said, not hidden",
     "MavGCS had a fault here" in pack.trouble.text()
     and pack.trouble.isVisible())
helper.watch.battery_line = fine
sky.close()
pack.close()
note("all closed: nothing more is asked of the plane",
     not helper.watch.wanted)
window.show()
sky.show()
window.shut()
note("closing MavGCS closes them all, and the voice",
     not any(e.isVisible() for e in (window, sky, pack))
     and mouth.said[-1] == "(shut)")
voice = windows.Voice(["mock"])
voice.say("One.")
note("the real voice, on Qt's silent engine: it speaks English",
     voice.problem == "" and voice._speech is not None
     and voice._speech.locale().name().startswith("en"), voice.problem)
voice.shut()
voice = windows.Voice([])
voice.say("One.")
note("without one that does, it says so", "no English voice"
     in voice.problem)

print("")
print("7. the real window and a scripted aircraft")
settings = {}
app_paths.load_settings = app_main.load_settings = lambda: dict(settings)
app_paths.save_setting = app_main.save_setting = settings.__setitem__
online.KeyStore = Pocket
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: None
app_main.Voice = Mouth
w = app_main.MainWindow("udp:127.0.0.1:14999")
OWN = {"AIRSPEED_CRUISE": 22.0, "BATT_LOW_VOLT": 0.0, "BATT_CRT_VOLT": 0.0,
       "BATT_CRT_MAH": 0.0, "BATT_FS_LOW_ACT": 0.0, "BATT_FS_CRT_ACT": 0.0}
plane = Plane(BATT_LOW_MAH=0.0, BATT_CAPACITY=4000.0, **OWN)
mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
w.on_connect_requested("tcp:127.0.0.1:1")
spin(5.0, lambda: "FENCE_TYPE" in w.link._fence_params)
plane.report()
spin(5.0, lambda: w.link._vehicle_mode)
LAT, LON = 40.6312345, 30.1054321


def fly():
    plane.report()
    plane.say(M.MAVLink_global_position_int_message(
        1000, int(LAT * 1e7), int(LON * 1e7), 1236000, 120000, 0, 2200, 0,
        0))
    plane.say(M.MAVLink_vfr_hud_message(22.0, 15.3, 0, 50, 1236.0, 0.0))
    plane.say(M.MAVLink_wind_message(0.0, 24 / KMH, 0.0))
    plane.say(M.MAVLink_battery_status_message(
        0, 0, 0, 3000, [3800] * 4 + [65535] * 6, 1000, 1680, -1, 58))
    plane.status(1)


plane.say(M.MAVLink_home_position_message(
    406600000, 301050000, 1116090, 0, 0, 0, [1, 0, 0, 0], 0, 0, 0))


def flying(seconds, done=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        fly()
        spin(0.25)
    return done()


def reads():
    return [m.param_id for m in plane.sent("PARAM_REQUEST_READ")
            if m.param_id in conditions.SETTINGS
            and m.param_id != "BATT_LOW_MAH"]


flying(2.5)
note("the helper was never opened: nothing is asked for it", reads() == [],
     reads())
before, asked = len(plane.heard), len(stand.heard)
w.connection_panel.helper_btn.click()
helper = w._helper
flying(4.0, lambda: len(helper.watch.settings) >= 7)
note("opened: its settings are read, each once on a good link",
     sorted(reads()) == sorted(OWN), reads())
note("and they came", helper.watch.settings == dict(OWN, BATT_LOW_MAH=0.0),
     helper.watch.settings)
kinds = {m.get_type() for m in plane.heard[before:]}
note("nothing else went out for it: no order, no parameter written",
     kinds <= {"PARAM_REQUEST_READ", "HEARTBEAT", "TIMESYNC"}, kinds)
flying(1.5)
r = helper.watch.battery(time.monotonic())
on_map = w._return_home
note("the way home costs what the map says it costs",
     r.need is not None and near(r.need * 40.0, on_map.needed_mah(), 0.5)
     and near(r.left, 58.0, 0.1), (r.need, on_map.needed_mah(), r.why))
line = w._helper_window.conditions.lines[0].text()
note("and the window tells it", line.startswith("Battery 58 %. Turn back "
                                                "within "), line)
note("no fault, and nothing in the message line about it",
     helper.fault == "" and "AIRSPEED" not in w.command_label.text(),
     helper.fault)
note("the forecast was not asked for by itself", len(stand.heard) == asked)
w._helper_window.conditions.open(windows.WeatherWindow)
sky = w._helper_window.conditions._windows[windows.WeatherWindow]
sky.get_btn.click()
flying(4.0, lambda: helper.watch.forecast is not None)
note("it knows how high the takeoff point lies, and sends it to nobody",
     near(helper.watch.facts["takeoff"], 1116.09, 0.001)
     and "1116" not in stand.heard[-1][0] and "-" not in
     sky.heights.text().split("</tr>")[1], sky.heights.text())
note("by the button it is, with the rounded place",
     len(stand.heard) == asked + 1
     and "latitude=40.6&longitude=30.1&" in stand.heard[-1][0]
     and helper.watch.forecast is not None)
figures = w._helper_window.claude.text_for("What happened?",
                                           time.monotonic())
note("Claude's other questions know the battery and the wind too",
     "10.0 A" in figures and "7 m/s of wind" in figures
     and "THE SENSORS" in figures, figures)
note("a change of a setting is seen too, whoever made it", (
    plane.params.update(AIRSPEED_CRUISE=18.0), plane._tell("AIRSPEED_CRUISE"),
    flying(3.0, lambda: helper.watch.cruise() == 18.0))[-1])
w._voice.said.clear()
helper.watch.set_say(True)
for m in range(2):
    helper.watch.set_reserve(60)
    flying(9.0, lambda: "Battery. Turn back now." in w._voice.said)
note("a warning is said through the real window",
     "Battery. Turn back now." in w._voice.said, w._voice.said)
note("and a voice that says it sends the plane nothing", not {
    m.get_type() for m in plane.heard[before:]} & {
        "COMMAND_LONG", "COMMAND_INT", "PARAM_SET", "SET_MODE",
        "MISSION_COUNT", "MISSION_ITEM_INT"})
w.on_disconnect_requested()
spin(0.5)
w._helper_window.refresh()
note("Disconnect: nothing of it is left standing",
     w._helper_window.conditions.lines[0].text()
     == "Battery: no plane is connected." and not helper.watch.settings,
     w._helper_window.conditions.lines[0].text())
# Connected again with the window open, and drawn at the worst moment: the
# battery is heard, what it has used is not in the last second's word yet.
plane = Plane(BATT_LOW_MAH=0.0, BATT_CAPACITY=4000.0, **OWN)
w.on_connect_requested("tcp:127.0.0.1:1")
spin(5.0, lambda: "FENCE_TYPE" in w.link._fence_params)
w._return_home.reset()
w._return_home.set_limits(4000.0, 0.0)
w._helper_second()
plane.report()
spin(5.0, lambda: w.link._vehicle_mode)
w._helper_second()
w._on_helper_power(10.0, 1680.0)
half = dict(helper.watch.facts)
w._helper_window.refresh()
note("connecting with the window open leaves no fault behind",
     helper.fault == "" and half["used"] is None
     and half["capacity"] == 4000.0 and half["heard_ago"] is not None,
     (helper.fault, half["used"], half["capacity"], half["heard_ago"]))
flying(2.5)
for second in range(12):
    helper.quality.add({"rx_mps": 20.0, "loss_pct": 30.0, "links": []},
                       time.monotonic() - 12 + second)
w._helper_window.refresh()
note("so the battery is counted, and on a weak link its button works",
     helper.fault == "" and w._helper_window.conditions.lines[0].text()
     .startswith("Battery 58 %.")
     and w._helper_window.reduce_btn.isEnabled(),
     (helper.fault, w._helper_window.conditions.lines[0].text(),
      w._helper_window.advice.text()))
sent_was = w._sent_mission
w._sent_mission = [
    {"id": 1, "lat": 40.6618, "lon": 30.1074, "cmd": "WAYPOINT",
     "aboard_at": (40.6735, 30.1228)},
    {"id": 2, "lat": 40.65, "lon": 30.11, "cmd": "LOITER_TIME", "seq": 5,
     "read": {"cmd": "LOITER_TIME", "raw": (19, 3, (60.0, 0.0, 0.0, 0.0),
                                            0, 0, 0.0)}}]
told = w._helper_facts()
note("a point dragged and not sent counts where the plane has it, and one "
     "that was read brings its time", told["points"] == [
         (40.6735, 30.1228, "WAYPOINT", 1, ()),
         (40.65, 30.11, "LOITER_TIME", 5, (60.0, 0.0, 0.0, 0.0))]
     and told["moved"] is True, told["points"])


def aboard():
    told = w._helper_facts()
    return [p[2:] for p in told["points"]], told["moved"]


w._sent_mission = [
    {"id": 101 + i, "lat": 40.66 + i / 100.0, "lon": 30.10, "alt": 100.0,
     "cmd": "WAYPOINT", "frame": "RELATIVE"} for i in range(3)]
as_sent = ([("WAYPOINT", i, ()) for i in (1, 2, 3)], False)
note("as sent", aboard() == as_sent, aboard())
w.on_waypoint_cmd_changed(101, "LAND")
kept_as = [dict(p) for p in w._sent_mission]
note("made a landing on the map, Update not pressed: the plane still has a "
     "waypoint there", aboard() == (as_sent[0], True), aboard())
note("and that note is kept beside the mission, not in it",
     set(kept_as[0]) == {"id", "lat", "lon", "alt", "cmd", "frame"}, kept_as)
w._note_sent_to()
w.on_waypoint_cmd_changed(102, "LAND")
note("sent, and not confirmed yet", aboard() == (as_sent[0], True), aboard())
w.on_mission_uploaded()
note("confirmed: the plane has what was sent, not what was changed since",
     aboard() == ([("LAND", 1, ()), ("WAYPOINT", 2, ()), ("WAYPOINT", 3, ())],
                  True), aboard())
w.on_waypoint_cmd_changed(102, "WAYPOINT")
note("put back as it is aboard: nothing is changed any more", aboard()
     == ([("LAND", 1, ()), ("WAYPOINT", 2, ()), ("WAYPOINT", 3, ())], False),
     aboard())
w._sent_mission = sent_was

# After its own failsafe the heartbeat says CRITICAL, in the air and on the
# ground alike. Connected only then, it was taken for one on the ground.
w.on_disconnect_requested()
spin(0.5)
plane = Plane(BATT_LOW_MAH=0.0, BATT_CAPACITY=4000.0, **OWN)


def critical():
    return M.MAVLink_heartbeat_message(
        M.MAV_TYPE_FIXED_WING, M.MAV_AUTOPILOT_ARDUPILOTMEGA,
        M.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED
        | (M.MAV_MODE_FLAG_SAFETY_ARMED if plane.armed else 0),
        plane.mode, M.MAV_STATE_CRITICAL, 3)


plane._queue.clear()
plane._heartbeat = critical
plane.report()
w.on_connect_requested("tcp:127.0.0.1:1")
spin(5.0, lambda: "FENCE_TYPE" in w.link._fence_params)
plane.say(M.MAVLink_home_position_message(
    406600000, 301050000, 1116090, 0, 0, 0, [1, 0, 0, 0], 0, 0, 0))
flying(4.0)
w._helper_window.refresh()
way, line = w._return_home, w._helper_window.conditions.lines[0].text()
note("connected after its own failsafe: it is in the air, and is told so",
     not way.flying and w._helper_facts()["flying"]
     and "Turn back" in line, line)
way.airspeed_mps = 0.0
note("as long as nothing is heard, that stands", w._in_the_air(None, None))
note("low and slow: on the ground", not w._in_the_air(2.0, 0.0))
note("high up and standing: on a hill", not w._in_the_air(40.0, 0.0))
note("and flying again", w._in_the_air(40.0, 22.0))
note("off a hill, and now below where it took off: it still flies",
     w._in_the_air(-20.0, 20.0) and w._in_the_air(-20.0, 4.0))
note("landed down there", not w._in_the_air(-20.0, 0.5))
note("and low over the ground at speed it flies", w._in_the_air(8.0, 20.0))
way.airspeed_mps = 9.0
note("standing in a gust on the ground it does not",
     not w._in_the_air(0.0, 0.3) and not w._in_the_air(0.0, 0.0))
way.airspeed_mps = 22.0
note("flying again", w._in_the_air(40.0, 22.0))

# ---- the second review, of the night of 2026-12-30
drawn = w._helper_window.conditions
drawn.open(windows.BatteryWindow)
own = drawn._windows[windows.BatteryWindow]


def called(state):
    """The plane's own word on its battery, in the message with the rest."""
    plane.say(M.MAVLink_battery_status_message(
        0, 0, 0, 3000, [3800] * 4 + [65535] * 6, 1000, 1680, -1, 58, 0,
        state))
    spin(0.3)
    w._helper_window.refresh()
    own.draw(time.monotonic())
    return drawn.lines[0].text()


helper.watch.set_reserve(20)
said = called(3)
note("the plane calls its battery critical: the helper does not say that all "
     "is well", "the plane itself calls it critical" in said
     and drawn.head.word.text() == "Battery critical"
     and "The plane itself calls its battery <b>critical</b>"
     in own.way_says.text(), (said, drawn.head.word.text()))
said = called(1)
note("and when it calls it well again, that is over",
     "itself" not in said and "itself" not in own.way_says.text(), said)


def state_of_mission(state):
    plane.say(M.MAVLink_mission_current_message(3, 3, state, 1))
    spin(0.3)
    return w._helper_facts()["over"]


note("a mission that is flown to its end is over, by the plane's word",
     [state_of_mission(s) for s in (3, 5, 3)] == [False, True, False])
sent_was, w._sent_mission = w._sent_mission, [
    {"id": 1, "lat": 40.66, "lon": 30.10, "cmd": "WAYPOINT", "seq": 1,
     "before": [], "after": []},
    {"id": 2, "lat": 40.67, "lon": 30.10, "cmd": "WAYPOINT", "seq": 4,
     "before": [
         {"seq": 2, "raw": (177, 0, (1.0, 0.0, 0.0, 0.0), 0, 0, 0.0)},
         {"seq": 3, "raw": (206, 0, (25.0, 0.0, 1.0, 0.0), 0, 0, 0.0)}],
     "after": [
         {"seq": 5, "raw": (177, 0, (1.0, 3.0, 0.0, 0.0), 0, 0, 0.0)},
         {"seq": 6, "raw": (177, 0, (7.0, 2.0, 0.0, 0.0), 0, 0, 0.0)},
         {"seq": 7, "raw": (601, 0, (9.0, -1.0, 0.0, 0.0), 0, 0, 0.0)}]}]
note("of a mission that was read, what flies a part of it once more: a jump "
     "back, not one that is never made, or that goes on",
     w._helper_facts()["jumps"] == [5, 7], w._helper_facts()["jumps"])
w._sent_mission = sent_was


def clock(ms):
    plane.say(M.MAVLink_attitude_message(ms, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))


for ms in (900000, 900250, 900200, 900500):
    clock(ms)
spin(0.4)
note("a message out of turn is no restart of the plane",
     w._helper_facts()["restarts"] == 0, w._helper_facts()["restarts"])
flying(3.0, lambda: "AIRSPEED_CRUISE" in helper.watch.settings)
w.on_flying(False)
way.airspeed_mps = 0.0
plane.armed = False
plane.report()
plane.say(M.MAVLink_vfr_hud_message(0.0, 0.0, 0, 0, 1116.0, 0.0))
spin(0.5)
w._helper_window.refresh()
note("(its settings are known)", helper.watch.settings.get(
    "AIRSPEED_CRUISE") == 22.0, helper.watch.settings)
before = len(reads())
helper.watch._flew_at = None            # it landed a while ago
clock(4000)
plane.params["AIRSPEED_CRUISE"] = 17.0
spin(5.0, lambda: helper.watch.settings.get("AIRSPEED_CRUISE") == 17.0)
note("another plane on the same link, by its clock: its settings are read, "
     "not those of the first kept", w._helper_facts()["restarts"] == 1
     and helper.watch.settings.get("AIRSPEED_CRUISE") == 17.0
     and len(reads()) > before, (w._helper_facts()["restarts"],
                                 helper.watch.settings, reads()[before:]))

told = []
w.link.link_stats_update.connect(lambda s: told.append(dict(s)))
plane.armed = True
flying(2.5)
note("how long ago it was heard is told as of when the messages were counted",
     told and all(0.0 <= s["heard_ago"] < 1.5 for s in told),
     [s.get("heard_ago") for s in told])
w.on_link_stats(dict(told[-1], heard_ago=6.0, rx_mps=1.0))
note("and so it is taken, though it has been heard again since",
     helper.quality._seen[-1][4] and w.link.heard_ago() < 2.0)

for flags, word in ((831, "position estimate (EKF): good"),
                    (303, "without a fixed position now")):
    plane.say(M.MAVLink_ekf_status_report_message(
        flags, 0.1, 0.1, 0.1, 0.1, 0.0))
    spin(0.3)
    figures = w._helper_window.claude.text_for("What happened?",
                                               time.monotonic())
    note("the plane's position estimate, with the flags %d" % flags,
         word in figures, [l for l in figures.split("\n") if "EKF" in l])


# The clock of the PC, set back by an hour in flight.
class Back:
    def __getattr__(self, name):
        return getattr(time, name)

    @staticmethod
    def time():
        return time.time() - 3600.0


told.clear()
mavlink_link.time = app_main.time = Back()
flying(4.0)
w._helper_window.refresh()
note("the PC's clock set back: the messages are still counted",
     len(told) >= 2, len(told))
note("the plane is heard, now and not in an hour",
     0.0 <= w.link.heard_ago() < 2.0, w.link.heard_ago())
facts_now = w._helper_facts()
note("and the figures of the battery go on", facts_now["at"] is not None
     and w._helper_look()["lat"] is not None
     and drawn.lines[0].text().startswith("Battery 58 %."),
     (facts_now["at"], drawn.lines[0].text()))
mavlink_link.time = app_main.time = time
note("without a fault", helper.fault == "", helper.fault)
flying(1.5)
lines = []
w.link.status_text_update.connect(lambda text, _severity: lines.append(text))
told.clear()
spin(6.7)
mavlink_link.time = Back()              # set back while nothing is heard
spin(2.5)
note("set back over a silence: it goes on being one, and nothing is 'back'",
     len([t for t in lines if t.startswith("No data from")]) == 1
     and not [t for t in lines if "is back" in t]
     and told[-1]["silent_s"] > 7.0, (lines, told[-1]["silent_s"]))
flying(1.5)
back = [t for t in lines if "is back" in t]
note("heard again: it is said once, with the seconds that it was",
     len(back) == 1 and 8 <= int(back[0].split()[-2]) <= 12
     and told[-1]["silent_s"] == 0.0, (lines, told[-1]["silent_s"]))
mavlink_link.time = time
w.on_flying(False)
w._beats_untold += 1
note("its own word counts for more", not w._in_the_air(120.0, 22.0))
w._beats_untold += 1
plane.armed = False
flying(1.5)
note("disarmed: on the ground", not w._helper_facts()["flying"])
w.close()
note("closed with it", w._voice.said[-1] == "(shut)"
     and not sky.isVisible())


def imports(name):
    with open(os.path.join(ROOT, name + ".py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    return ({a.name.split(".")[0] for n in ast.walk(tree)
             if isinstance(n, ast.Import) for a in n.names}
            | {n.module.split(".")[0] for n in ast.walk(tree)
               if isinstance(n, ast.ImportFrom)})


note("none of these files knows a way to the aircraft",
     imports("conditions") == {"math", "time", "collections", "types"}
     and imports("weather_online") == {
         "json", "math", "socket", "ssl", "threading", "time", "urllib",
         "conditions"}
     and imports("conditions_windows") == {
         "time", "traceback", "PySide6", "claude_windows", "conditions",
         "weather_online"}, [sorted(imports(n)) for n in (
             "conditions", "weather_online", "conditions_windows")])

print("")
print("FAILED: %s" % fails if fails else "all passed")
sys.stdout.flush()
if sys.platform == "win32":
    # As in test_waypoint_drag: os._exit has Windows unload the browser in the
    # window as it runs, and now and then that was a crash after "all passed".
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(
        ctypes.c_void_p(-1), 1 if fails else 0)
os._exit(1 if fails else 0)
