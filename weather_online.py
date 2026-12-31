"""The forecast for where the plane is, from Open-Meteo.com.

Asked for only when the pilot presses the button (2026-12-30), and once for
each press. All that goes out is the place, rounded to a tenth of a degree,
which is about 10 km: no key, no name, nothing of the aircraft. The service
is free for this without a key; its data are under CC BY 4.0, so the window
names it.

Nothing here knows the link, and nothing in an answer is more than numbers.
"""

import json
import math
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from conditions import HEIGHTS, Forecast, Hour

API = "https://api.open-meteo.com/v1/forecast"
HOURS = 12
# Higher up it has the wind by air pressure, with the height of each above
# the sea. These reach 1000 m above any ground up to about 3000 m.
LEVELS = (950, 900, 850, 800, 700, 600)     # hPa

NO_INTERNET = "No internet, so the weather could not be asked."
IN_TIME = "The weather service did not answer in time."
NOT_REACHED = "The weather service could not be reached."
NOT_UNDERSTOOD = "The weather service gave an answer that makes no sense."
TOO_OFTEN = "The weather service was asked too often. Try again later."


class NotAsked(Exception):
    """Why there is no forecast, in words for the pilot."""


def rounded(lat, lon):
    """The place as it is sent: to a tenth of a degree."""
    return round(lat, 1) + 0.0, round(lon, 1) + 0.0


def address(lat, lon):
    """All that is sent."""
    lat, lon = rounded(lat, lon)
    names = (["wind_speed_%dm" % h for h in HEIGHTS]
             + ["wind_direction_%dm" % h for h in HEIGHTS]
             + ["wind_gusts_10m", "precipitation_probability",
                "weather_code"]
             + ["%s_%dhPa" % (name, level) for name in (
                 "wind_speed", "wind_direction", "geopotential_height")
                for level in LEVELS])
    return API + "?" + urllib.parse.urlencode((
        ("latitude", "%.1f" % lat), ("longitude", "%.1f" % lon),
        ("hourly", ",".join(names)), ("wind_speed_unit", "ms"),
        ("timeformat", "unixtime"), ("past_hours", 1),
        ("forecast_hours", HOURS)), safe=",")


def _number(value, least, most):
    """The number, or None: not told, or not one that can be."""
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not least <= value <= most):
        return None
    return value


def _weather(begins, ends):
    """The weather code of an hour, out of those told at its two ends. Rain,
    snow and storms are told for the hour before; clouds and fog (all below
    50) for that very minute."""
    if ends is not None and ends >= 50:
        return ends
    return ends if begins is not None and begins >= 50 else begins


def _higher_up(told, i):
    """((m above the sea, m/s, from), ...) of the air higher up. A level that
    lies in the ground there, or that it has not told, is left out."""
    units, hourly = told["hourly_units"], told["hourly"]
    ground = _number(told.get("elevation"), -500, 9000)
    found = []
    for level in LEVELS:
        row = []
        for name, unit, least, most in (
                ("geopotential_height", "m", -500, 9000),
                ("wind_speed", "m/s", 0, 150),
                ("wind_direction", None, 0, 360)):
            name = "%s_%dhPa" % (name, level)
            values = hourly.get(name)
            row.append(_number(values[i], least, most)
                       if isinstance(values, list) and i < len(values)
                       and (unit is None or units.get(name) == unit)
                       else None)
        if None not in row and (ground is None or row[0] > ground):
            found.append(tuple(row))
    return tuple(found)


def understood(answer):
    """The hours in an answer. It is taken only in the units asked for.

    An hour is the one that begins at its time. The wind is told for that
    minute, but gusts, the chance of rain and whatever falls are told for the
    hour that ends then (open-meteo.com/en/docs): so those come from the time
    after it. Taken as they stand, a storm came an hour too late.
    """
    try:
        told = json.loads(answer.decode("utf-8"))
        units, hourly = told["hourly_units"], told["hourly"]
        if units["time"] != "unixtime" or any(
                units["wind_speed_%dm" % h] != "m/s" for h in HEIGHTS
                ) or units["wind_gusts_10m"] != "m/s":
            raise NotAsked(NOT_UNDERSTOOD)
        hours, times = [], hourly["time"]
        ground = _number(told.get("elevation"), -500, 9000)
        for i, at in enumerate(times):
            def value(name, least, most):
                return _number(hourly[name][i], least, most)

            def by_its_end(name, least, most):
                there = i + 1 < len(times) and times[i + 1] - at == 3600
                return (_number(hourly[name][i + 1], least, most) if there
                        else None)
            code = _weather(value("weather_code", 0, 99),
                            by_its_end("weather_code", 0, 99))
            hours.append(Hour(
                float(at),
                {h: value("wind_speed_%dm" % h, 0, 150) for h in HEIGHTS},
                {h: value("wind_direction_%dm" % h, 0, 360)
                 for h in HEIGHTS},
                by_its_end("wind_gusts_10m", 0, 150),
                by_its_end("precipitation_probability", 0, 100),
                None if code is None else int(code), _higher_up(told, i),
                ground))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise NotAsked(NOT_UNDERSTOOD)
    if not any(v is not None for h in hours for v in h.winds.values()):
        raise NotAsked("The weather service has no forecast for this place.")
    return hours


def _trouble(error):
    reason = getattr(error, "reason", error)
    if isinstance(reason, socket.gaierror) or getattr(
            reason, "winerror", None) in (10050, 10051, 10065) or getattr(
            reason, "errno", None) in (50, 51, 65, 100, 101, 113):
        return NO_INTERNET
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return IN_TIME
    if isinstance(reason, ssl.SSLCertVerificationError):
        return ("This network does not lead safely to the weather service "
                "(its certificate is wrong), so nothing was sent.")
    return NOT_REACHED


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The place goes to that service and to nobody a redirect names."""

    def redirect_request(self, *_args, **_kwargs):
        return None


class Asked:
    """One question, on a thread of its own. The window looks at it now and
    then; nothing is called from the thread. A daemon, so that closing
    MavGCS never waits for it."""

    WAIT_S = 20.0

    def __init__(self, lat, lon, last_place=False):
        self.forecast = None
        self.problem = ""
        self.done = False
        self.at = time.monotonic()
        self._last_place = last_place
        self._place = rounded(lat, lon)
        self._address = address(lat, lon)
        threading.Thread(target=self._run, daemon=True,
                         name="weather").start()

    def waited(self, now):
        return max(0.0, now - self.at)

    def overdue(self, now):
        """Stuck where no time limit reaches (looking up the name)."""
        return not self.done and self.waited(now) > self.WAIT_S + 10.0

    def _run(self):
        try:
            hours = understood(self._read())
            self.forecast = Forecast(hours, time.time(), self._last_place,
                                     self._place)
        except NotAsked as why:
            self.problem = str(why)
        except Exception as fault:
            self.problem = "MavGCS had a fault (%s)." % type(fault).__name__
        self.done = True

    def _read(self):
        try:
            # Made anew each time: this computer's proxy may have changed.
            with urllib.request.build_opener(_NoRedirect).open(
                    self._address, timeout=self.WAIT_S) as reply:
                return reply.read(200000)
        except urllib.error.HTTPError as error:
            with error:
                raise NotAsked(
                    TOO_OFTEN if error.code == 429 else
                    "The weather service has a fault just now (%d). Try "
                    "again later." % error.code if error.code >= 500 else
                    "The weather service refused the question (%d)."
                    % error.code)
        except OSError as error:
            raise NotAsked(_trouble(error))
        except Exception:
            raise NotAsked(NOT_REACHED)


class Weather:
    """The question being asked, and why the last one brought nothing."""

    def __init__(self, watch):
        self._watch = watch         # conditions.Watch: it keeps the answer
        self.asked = None
        self.problem = ""

    def ask(self, lat, lon, last_place=False):
        """The button."""
        if self.asked is None:
            self.problem = ""
            self.asked = Asked(lat, lon, last_place)

    def look(self, now):
        """Now and then. True: a new forecast is there."""
        asked = self.asked
        if asked is None:
            return False
        if asked.overdue(now):
            self.asked, self.problem = None, IN_TIME
            return False
        if not asked.done:
            return False
        self.asked, self.problem = None, asked.problem
        if asked.forecast is None:
            return False            # the one from before stays, with its age
        self._watch.forecast = asked.forecast
        return True
