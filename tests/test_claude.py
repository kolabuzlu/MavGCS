"""Claude in the AI Helper: off means off, and what is promised is kept.

Asked for on 2026-12-30, with two fixed rules: Claude is asked online only
when it is switched on (and then only when a button is pressed), and nothing
that is critical to the flight ever goes to the aircraft from here.

Nothing here reaches the internet. A server on this computer stands where
Anthropic stands, and the key is a made-up one.

1. No place, address or board number is in what is sent; old figures carry
   their age; a flight is told as a whole.
2. The question as it goes out, and every way it can come back.
3. The key: in the password store, and nowhere else.
4. The windows: what they say, and that nothing in an answer is obeyed.
5. The real window and a scripted aircraft: off, nothing is asked. On, the
   window goes on working meanwhile, and the aircraft gets nothing of it.
"""

import ast
import json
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

import urllib.request


def no_network(*_a, **_k):
    raise OSError("no network in this test")


urllib.request.urlopen = no_network

from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton

import ai_helper
import app_paths
import claude_online as online
import claude_windows as windows
import fpv_view
import main as app_main
import map_view
import mavlink_link
from scripted_plane import M, Plane

fails = []
KEY = "made-up-key-of-a-test-0123456789"


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % ascii(detail)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


class Stand:
    """A server that stands where Anthropic stands, and says what `plan`
    has it say."""

    def __init__(self):
        self.heard = []         # (method, path, headers, body)
        self.plan = {}
        stand = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a):
                pass

            def do_GET(self):
                stand.answer(self, None)

            def do_POST(self):
                stand.answer(self, self.rfile.read(
                    int(self.headers["Content-Length"])))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.url = "http://127.0.0.1:%d/v1/" % self.server.server_port

    def answer(self, to, body):
        self.heard.append((to.command, to.path, dict(to.headers), body))
        plan = self.plan
        try:
            self._answer(to, body, plan)
        except OSError:
            pass                # it has gone away meanwhile

    def _answer(self, to, body, plan):
        time.sleep(plan.get("wait", 0))
        if "status" in plan or to.command == "GET":
            said = plan.get("body", {
                "type": "model", "id": to.path.rsplit("/", 1)[-1]})
            said = said if isinstance(said, bytes) else json.dumps(
                said).encode()
            to.send_response(plan.get("status", 200))
            for name, value in plan.get("headers", {}).items():
                to.send_header(name, value)
            to.send_header("Content-Length", str(len(said)))
            to.end_headers()
            to.wfile.write(said)
            return
        to.send_response(200)
        to.send_header("Content-Type", "text/event-stream")
        to.send_header("Transfer-Encoding", "chunked")
        to.end_headers()

        def say(kind, **what):
            line = ("event: %s\ndata: %s\n\n" % (kind, json.dumps(
                dict(what, type=kind), ensure_ascii=False))).encode("utf-8")
            to.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
            to.wfile.flush()

        say("message_start", message={
            "id": "m", "content": [], "model": plan.get(
                "model", json.loads(body.decode())["model"]),
            "usage": {"input_tokens": 1500, "output_tokens": 2}})
        say("content_block_start", index=0,
            content_block={"type": "thinking", "thinking": ""})
        say("content_block_delta", index=0,
            delta={"type": "signature_delta", "signature": "x"})
        say("content_block_stop", index=0)
        say("ping")
        time.sleep(plan.get("think", 0))
        say("content_block_start", index=1,
            content_block={"type": "text", "text": ""})
        for n, piece in enumerate(plan.get("text", ["**Fine.**", " Yes."])):
            if plan.get("cut") == n:
                to.close_connection = True
                to.connection.close()
                return
            if plan.get("fault") == n:
                say("error", error={"type": "overloaded_error"})
                return
            say("content_block_delta", index=1,
                delta={"type": "text_delta", "text": piece})
        say("content_block_stop", index=1)
        say("message_delta", delta={"stop_reason": plan.get(
            "stop", "end_turn")}, usage={"output_tokens": 1200})
        say("message_stop")
        to.wfile.write(b"0\r\n\r\n")


stand = Stand()
online.API = stand.url


def order(at, title, said="Confirmed by the plane", clock="12:00:00"):
    return types.SimpleNamespace(at=at, clock=clock, title=title, said=said)


print("")
print("1. what is told of a flight")
clean = online.clean
for said, told in (
        ("ground around 40.660 N 30.105 E is missing",
         "ground around [place] is missing"),
        ("Home at 40.66,30.105", "Home at [place]"),
        ("Set HOME to -40.6600000 130.1050000 at 1116.00m",
         "Set HOME to [place] at [height]"),
        ("Field Elevation Set: 1116m", "Field Elevation Set: [height]"),
        ("lat 40.6 lng: 30.1", "[place] [place]"),
        ("Latitude=40 longitude=30", "[place] [place]"),
        ("at 40.66012", "at [number]"),
        ("at 406601234 301051234", "at [number] [number]"),
        ("40\u00b039'36.0\"N", "[place]"),
        ("N40E030.DAT missing", "[place].DAT missing"),
        ("speedybeef4 001A002B 3131510F 36383438", "speedybeef4 [board]"),
        ("Link: TCP 192.168.1.5:5760 lost", "Link: TCP [address] lost"),
        ("Link: TCP field.example.org:5760 lost",
         "Link: TCP [address] lost")):
    note("hidden: %s" % ascii(said), clean(said) == told, clean(said))
for said in ("Takeoff to 150m for 250.0m heading 61.0",
             "ArduPlane V4.7.3 (f1aee7a9)", "Battery 1 is low 10.10V used "
             "3400 mAh", "PreArm: GPS horiz error 1.85m (need 1.50)",
             "Not started (RTL). Press AUTO to fly the mission.",
             "12:04:31 Fly to a point, 752 m", "EKF3 IMU0 is using GPS",
             "Failsafe. Long event on: type=2/reason=3"):
    note("left as it is: %s" % said, clean(said) == said, clean(said))
note("a cable's own name is not told",
     clean("Link: usbserial-A10K5 lost", ["COM7", "usbserial-A10K5"])
     == "Link: link 2 lost")

log = online.FlightLog()
known = {"connected": True, "heard_ago": 0.1, "lost": 12.0,
         "links": [{"label": "COM7"}], "reduced": False}
note("nothing is known: there is no question",
     online.what_happened(log, [], known, 1000.0) is None
     and online.flight_report(log, [], known, 1000.0) is None)
log.on_vehicle("LOITER", False, 1000.0)
note("not armed yet: no flight to report",
     online.flight_report(log, [], known, 1001.0) is None)
log.on_text("PreArm: Compass not healthy", 1005.0)
log.on_text("ArduPlane V4.7.3 (f1aee7a9)", 1006.0)
for name, value in (("percent", 98.0), ("volts", 12.6), ("used", 10.0)):
    log.on_reading(name, value, 1050.0)
log.on_vehicle("TAKEOFF", True, 1060.0)
for i in range(1200):
    at = 1060.0 + i
    log.on_reading("height", min(2.0 * i - 0.3, 300.0), at)
    log.on_reading("away", 4.0 * i if i < 600 else 4800.0 - 4.0 * i, at)
    log.on_reading("speed", 45.0 if i == 700 else 20.0, at)
    if i % 2:
        log.on_reading("percent", 98.0 - i / 60.0, at)
        log.on_reading("volts", 12.6 - i / 1000.0, at)
        log.on_reading("used", 10.0 + i, at)
    log.on_second(40.0 if i == 905 else 3.0, [{"label": "COM7"}], at)
log.on_vehicle("RTL", True, 1900.0)
log.on_vehicle("RTL", False, 2260.0)
orders = [order(1950.0, "Speed 25", "No answer heard. See whether the plane "
                "does it."), order(1055.0, "Mode TAKEOFF")]
text = online.flight_report(log, orders, known, 2300.0)
print("\n".join("      " + line for line in text.split("\n")[:24]))
note("a flight as a whole: how long, how high, how far, how fast",
     "disarmed" in text and "20 min 0 s" in text
     and "highest 300 m above home" in text
     and "farthest 2400 m from home" in text
     and "fastest 45 m/s over ground" in text)
note("the battery at both ends, and what was used",
     "battery 98 % at the start, 78 % as last heard" in text
     and "12.6 V at the start, 11.4 V as last heard" in text
     and "1198 mAh used" in text)
note("every order and every mode of it",
     "Mode TAKEOFF - Confirmed by the plane" in text
     and "Speed 25 - No answer heard" in text and "mode RTL" in text)
note("what it said before it was armed too", "Compass not healthy" in text)
rows = re.findall(r"^\d\d:\d\d:\d\d \w+; .+$", text, re.M)
note("its figures in sixty lines at the most, the worst loss among them",
     40 <= len(rows) <= 60 and any(r.endswith("; 40") or r.endswith("; 3")
                                   for r in rows), len(rows))
note("a height of nothing is 0, one that is not heard is none",
     online._figures([(0.0, "12:00:00", "FBWA", {
         "height": -0.3, "speed": 0.0, "percent": None, "lost": None})], 9)[1]
     == "12:00:00 FBWA; 0; -; 0; -; -")
note("not more than Claude costs a few cents for", len(text) < 12000,
     len(text))
text = online.what_happened(log, orders, known, 2300.0)
note("the last five minutes are the last five minutes",
     "Speed 25" not in text and "Compass" not in text
     and "disarmed" in text)
note("figures that are not of now have their age",
     re.search(r"300 m above home \(41 s old\)", text) is not None,
     [l for l in text.split("\n") if "above home" in l][:2])
silent = online.what_happened(log, orders, dict(known, heard_ago=39.0),
                              2300.0)
note("and so has the mode of a plane that is silent",
     "as last heard 39 s ago: disarmed, mode RTL" in silent)
log.link_closed(2301.0)
text = online.what_happened(log, orders, {"connected": False}, 2302.0)
note("with the link closed it is not said to be heard",
     "not heard now" in text and "\nclosed\n" in text
     and "no figures of height" in text)
note("and the flight can still be reported",
     "highest 300 m" in online.flight_report(log, orders,
                                             {"connected": False}, 2400.0))
note("an hour later there is nothing to ask about the last five minutes",
     online.what_happened(log, orders, {"connected": False}, 6000.0) is None)
log.on_vehicle("AUTO", True, 6100.0)
text = online.flight_report(log, orders, known, 6130.0)
note("connected to one in the air: a flight of its own, and joined",
     "armed already when MavGCS connected" in text
     and "highest" not in text and "still armed" in text, text[:400])
log.link_closed(6140.0)
log.on_vehicle("AUTO", True, 6200.0)
note("a link lost and back is still the same flight", log.start == 6100.0)
many = online.FlightLog()
many.on_vehicle("AUTO", True, 1.0)
for i in range(2000):
    many.on_text("message %d of 40.6600000 30.1050000" % i, 2.0 + i / 100.0)
text = online.flight_report(many, [], known, 30.0)
note("a chattering plane does not make it dear",
     len(text) < 9000 and "left out)" in text and "message 1999" in text
     and "40.66" not in text, len(text))


print("")
print("2. the question, and every way it can come back")


def finish(asked, longest=10.0):
    end = time.monotonic() + longest
    while not asked.done and time.monotonic() < end:
        time.sleep(0.01)
    return asked


asks = []


def ask(model=online.MODELS[0], **plan):
    asks.append(plan)
    stand.plan = plan
    asked = online.Question("What happened?", "QUESTION\nWhat?", model)
    asked.ask(KEY)
    return finish(asked)


asked = ask()
method, path, headers, body = stand.heard[-1]
headers = {k.lower(): v for k, v in headers.items()}
body = json.loads(body.decode("utf-8"))
note("one question is one request", len(stand.heard) == 1)
note("to the one address there is", (method, path)
     == ("POST", "/v1/messages")
     and 'API = "https://api.anthropic.com/v1/"' in open(
         online.__file__, encoding="utf-8").read())
note("the key as the login, the version, and no name of anybody",
     headers["x-api-key"] == KEY
     and headers["anthropic-version"] == "2026-10-21"
     and headers["user-agent"] == "MavGCS"
     and set(headers) == {"x-api-key", "anthropic-version", "user-agent",
                          "content-type", "content-length", "host",
                          "accept-encoding", "connection"}, sorted(headers))
note("Claude is given no tools and nothing but the text",
     set(body) == {"model", "max_tokens", "stream", "output_config",
                   "system", "messages"}
     and body["messages"] == [{"role": "user",
                               "content": "QUESTION\nWhat?"}],
     sorted(body))
note("it is told that it cannot control the plane",
     "You cannot control the plane" in body["system"])
sent = asked.sent()
note("'what was sent' has every word of it, and not the key",
     body["system"] in sent and body["messages"][0]["content"] in sent
     and body["model"] in sent and "16000" in sent and KEY not in sent)
note("the answer, whole", (asked.answer, asked.problem, asked.note)
     == ("**Fine.** Yes.", "", ""))
note("what it cost: 1500 in and 1200 out are 3 cents",
     abs(asked.cents() - 3.0) < 0.01, asked.cents())
note("and with the others 1.5 cents and a tenth of one",
     abs(ask(online.MODELS[1]).cents() - 1.5) < 0.01
     and abs(ask(online.MODELS[2]).cents() - 0.075) < 0.001)
note("money in words", [online.money(c) for c in (0.0, 0.9, 1.0, 1.6, 3.2,
                                                  99.4, 120.0)]
     == ["under 1 cent", "under 1 cent", "about 1 cent", "about 2 cents",
         "about 3 cents", "about 99 cents", "about 1.20 dollars"])
asked = ask(text=["gr\u00fc\u00dfe \u2708 ", "and more"])
note("letters of every kind", asked.answer
     == "gr\u00fc\u00dfe \u2708 and more")
asked = ask(stop="max_tokens")
note("one that became too long is shown, and says so",
     asked.answer == "**Fine.** Yes." and asked.note == online.TOO_LONG)
asked = ask(cut=1)
note("one cut off half-way is shown, and says so",
     asked.answer == "**Fine.**" and asked.note == online.CUT_OFF,
     (asked.answer, asked.note, asked.problem))
asked = ask(cut=0)
note("cut off before a word it is no answer",
     not asked.answer and asked.problem == online.NOT_REACHED,
     asked.problem)
asked = ask(fault=1)
note("a fault of theirs half-way is not hidden",
     asked.answer == "**Fine.**" and asked.note == online.CUT_OFF)
asked = ask(stop="refusal")
note("declined: nothing of it is shown",
     not asked.answer and "declined" in asked.problem, asked.problem)
asked = ask(text=[], stop="max_tokens")
note("all thought and no word: no answer", asked.problem != "",
     asked.problem)


asked = ask(text=[])
note("ended without a word: said as it is", asked.problem == online.NO_WORD,
     asked.problem)


def refused(status, kind="x", message="", code=None):
    error = {"type": kind, "message": message}
    if code:
        error["details"] = {"error_code": code}
    return ask(status=status, body={"type": "error", "error": error}).problem


for status, code, words in (
        (401, None, "key was not accepted"), (402, None, "no credit"),
        (404, None, "not open to your key"),
        (429, None, "Try again in a minute"),
        (429, "enforced_spend_limit_reached", "monthly limit"),
        (500, None, "too busy"), (529, None, "too busy")):
    said = refused(status, code=code)
    note("%d %s" % (status, code or ""), words in said, said)
said = refused(400, message="Your credit balance is too low <b>now</b>")
note("400: in Anthropic's own words",
     said == "Claude refused the question (400): Your credit balance is too "
     "low <b>now</b>", said)
note("a refusal that cannot be read is one all the same",
     ask(status=403, body=b"\xff<html>").problem
     == "Claude refused the question (403).")
note("asked again by itself it never is", len(stand.heard) == len(asks),
     (len(stand.heard), len(asks)))

other = Stand()
asked = ask(status=307, headers={"Location": other.url + "messages"},
            body=b"")
note("sent on to another address, the key does not go there",
     not other.heard and asked.problem != "", (other.heard, asked.problem))
online.API = "http://127.0.0.1:1/v1/"
asked = ask()
note("nobody there", asked.problem == online.NOT_REACHED, asked.problem)
online.API = "http://no-such-place.invalid/v1/"
asked = ask()
note("no internet: it says so", asked.problem == online.NO_INTERNET,
     asked.problem)
online.API = stand.url
online.Question.SILENT_S = 0.5
note("no word in time", ask(wait=1.5).problem == online.IN_TIME)
note("silent half-way, before a word of the answer",
     ask(think=1.5).problem == online.IN_TIME)
online.Question.SILENT_S = 60.0
online.Question.LONGEST_S = 0.3
note("no question goes on for ever", ask(
    think=0.5).problem == online.IN_TIME)
online.Question.LONGEST_S = 300.0
note("a key that cannot be one is not used",
     [online.proper_key(k) for k in ("", "short", KEY + "\nx: y", KEY + " z",
                                     KEY + "\u00e9", " " + KEY + " \n")]
     == ["", "", "", "", "", KEY])
test = finish(online.KeyTest(KEY, online.MODELS[0]))
stand.plan = {}
test = finish(online.KeyTest(KEY, online.MODELS[0]))
note("Test asks about the model, not the model",
     test.good and test.said == "The key works."
     and stand.heard[-1][:2] == ("GET", "/v1/models/claude-opus-5-6"))
stand.plan = {"status": 401, "body": {"error": {"message": "invalid"}}}
test = finish(online.KeyTest(KEY, online.MODELS[0]))
note("and says when the key is not accepted",
     not test.good and "not accepted" in test.said, test.said)


print("")
print("3. the key")
NAME = "MavGCS test %d" % os.getpid()
keys = online.KeyStore(NAME)
if sys.platform == "win32":
    try:
        note("none is there", keys.read() == "")
        note("kept by Windows", keys.keep(KEY) and not keys._held)
        note("and there for the next start",
             online.KeyStore(NAME).read() == KEY)
        note("another takes its place", keys.keep(KEY + "2")
             and online.KeyStore(NAME).read() == KEY + "2")
    finally:
        note("Remove removes it", keys.remove()
             and online.KeyStore(NAME).read() == "")
    note("and once more is no fault", keys.remove())
    write, online._windows_write = online._windows_write, lambda *_a: False
    note("not kept: said, and held until MavGCS closes",
         not keys.keep(KEY) and keys.read() == KEY and keys.remove())
    online._windows_write = write
    read, online._windows_read = online._windows_read, None
    note("a Windows without a password store does not stop MavGCS",
         keys.read() == "")
    online._windows_read = read
else:
    note("held until MavGCS closes, and said to be",
         not keys.keep(KEY) and keys.read() == KEY and not keys.lasting
         and "until MavGCS is closed" in keys.where())
    note("Remove removes it", keys.remove() and keys.read() == "")


class Pocket(online.KeyStore):
    """For the windows: a store that is this test's own."""

    def __init__(self, *_a):
        super().__init__("none")

    def _store(self, what, *args):
        if what is online._windows_write:
            Pocket.key = args[0]
        elif what is online._windows_delete:
            Pocket.key = ""
        return Pocket.key if what is online._windows_read else True


Pocket.key = ""
settings = {}
claude = online.Claude(lambda: dict(settings), settings.__setitem__,
                       Pocket())
note("it comes switched off, with the most careful one chosen",
     not claude.on and claude.model.name == "Opus 5.6")
before = len(stand.heard)
note("off, it cannot be asked", not claude.ask("t", "x")
     and claude.question is None)
claude.set_up(True, online.MODELS[1], KEY)
note("nor can it be without a key",
     claude.has_key and not claude.remove_key() is None
     and not claude.has_key and not claude.ask("t", "x")
     and len(stand.heard) == before)
claude.set_up(True, online.MODELS[1], KEY)
note("OK is kept for the next start, and the key is not among it",
     settings == {"claude_on": True, "claude_model": "claude-sonnet-5-6"},
     settings)
again = online.Claude(lambda: dict(settings), settings.__setitem__, Pocket())
note("and found there", again.on and again.model.name == "Sonnet 5.6"
     and again.has_key)
for odd in ({"claude_on": "yes"}, {"claude_on": 1}, {"claude_on": None},
            {"claude_model": ["x"]}, {"claude_today": "x"},
            {"claude_today": [time.strftime("%Y-%m-%d"), None, "x"]}):
    odd = online.Claude(lambda: odd, settings.__setitem__, Pocket())
    note("settings that make no sense do not switch it on",
         not odd.on and odd.model is online.MODELS[0]
         and odd.today() == (0, 0.0))
stand.plan = {}
for n in (1, 2):
    claude.ask("t", "x")
    note("one at a time", not claude.ask("t", "y"))
    finish(claude.question)
    note("answered once", claude.look(time.monotonic()) is not None
         and claude.look(time.monotonic()) is None)
note("today: two answers, three cents", claude.today() == (2, 3.0),
     claude.today())
stand.plan = {"stop": "refusal"}
claude.ask("t", "x")
finish(claude.question)
note("one that came to nothing is paid for, and counted",
     claude.look(time.monotonic()) is None and "declined" in claude.problem
     and claude.today() == (2, 4.5), claude.today())
claude._today[0] = "2026-01-01"
note("tomorrow it starts at nothing", claude.today() == (0, 0.0))
stand.plan = {"wait": 1.0}
claude.ask("t", "x")
claude.question.at -= 400.0
note("a thread that hangs does not hold it up",
     claude.look(time.monotonic()) is None and claude.question is None
     and claude.problem == online.IN_TIME)
claude.ask("t", "x")
claude.set_up(False, online.MODELS[0])
note("switched off, it waits for no answer", claude.question is None)


print("")
print("4. the windows")
app = QApplication.instance() or QApplication(sys.argv)


def spin(seconds=0.0, ready=lambda: False):
    end = time.time() + seconds
    while True:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        if ready():
            return True
        if time.time() >= end:
            return False
        time.sleep(0.005)


html = windows.as_html("**Good.** 3 < 4 & <img src='file:///x'>\n\n\n\n"
                       "## What *you* can do\n* one\n- two <a href='x'>y</a>")
note("an answer is text: only its bold and its lists are drawn",
     html == "<b>Good.</b> 3 &lt; 4 &amp; &lt;img src=&#x27;file:///x&#x27;"
     "&gt;<br><br><b>What *you* can do</b><br>- one<br>- two &lt;a href="
     "&#x27;x&#x27;&gt;y&lt;/a&gt;", html)

Pocket.key = ""
settings.clear()
claude = online.Claude(lambda: dict(settings), settings.__setitem__,
                       Pocket())
helper = ai_helper.Helper()
look = {"connected": True, "heard_ago": 0.1, "rates": (4.0, 2.0, False),
        "adsb": "off", "lat": None, "lon": None, "amsl": None}
window = ai_helper.HelperWindow(helper, lambda: look, None, claude)
window.show()
panel = window.claude


def answered():
    return claude.question is None or claude.question.done


def state():
    window.refresh()
    return (panel.state.text(), panel.line.text(),
            panel.what_btn.isEnabled(), panel.flight_btn.isEnabled())


note("the window is as large as it was", (window.width(), window.height())
     == (440, 600), (window.width(), window.height()))
note("off", state() == ("Off", "Claude is off. Nothing is sent to the "
                        "internet.", False, False), state())
panel.set_up_btn.click()
setup = panel._set_up
note("Set up opens beside the rest, and blocks nothing",
     setup.isVisible() and not setup.isModal()
     and not setup.use.isChecked())
panel.set_up_btn.click()
note("a second press opens no second one", panel._set_up is setup)
note("the key is typed behind dots",
     setup.key.echoMode() == QLineEdit.EchoMode.Password)
setup.use.setChecked(True)
setup.take()
note("ticked without a key: it says what is missing and stays",
     setup.isVisible() and "Type your key first" in setup.said.text()
     and not claude.on)
setup.key.setText("not a key")
setup.take()
note("nor with something that is none", setup.isVisible()
     and "does not look like a key" in setup.said.text() and not claude.on)
setup.key.setText(KEY)
setup.close()
note("Cancel changes nothing", not claude.on and not Pocket.key
     and not settings)
panel.set_up_btn.click()
setup = panel._set_up
setup.key.setText(KEY)
stand.plan = {}
setup.test()
spin(5.0, lambda: setup._test is None)
note("Test", setup.said.text() == "The key works."
     and not claude.on and not Pocket.key, setup.said.text())
setup.use.setChecked(True)
setup.take()
note("OK: on, and the window is gone", claude.on and Pocket.key == KEY
     and not setup.isVisible())
note("ready", state() == ("Ready", "Asks only when you press.", True, True),
     state())
panel.set_up_btn.click()
setup = panel._set_up
note("the key is never shown again, nor kept in the window",
     KEY not in "".join(e.text() + e.placeholderText()
                        for e in setup.findChildren(QLineEdit))
     and setup.remove_btn.isEnabled())
setup.take()
note("OK with the field empty keeps the key", Pocket.key == KEY)
before = len(stand.heard)
panel.what_btn.click()
note("with nothing known nothing is asked", len(stand.heard) == before
     and state()[0] == "Not asked"
     and "Nothing was heard of a plane" in state()[1], state())
helper.on_vehicle("LOITER", False)
panel.flight_btn.click()
note("nor about a flight that was none", len(stand.heard) == before
     and "No flight yet" in state()[1], state())
stand.plan = {"wait": 0.6, "text": ["**All is well.**\n", "- <i>fine</i>"]}
panel.what_btn.click()
note("asking: it says so, and cannot be pressed again",
     state()[0].startswith("Asking... ") and not state()[2]
     and not state()[3], state())
spin(5.0, answered)
window.refresh()
answer = panel._answer
note("the answer opens in its own window, beside the rest",
     answer is not None and answer.isVisible() and not answer.isModal())
note("and does not take the keyboard away",
     answer.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
note("what it says", answer.head.text() == "What happened?  (last 5 minutes)"
     and "&lt;i&gt;fine&lt;/i&gt;" in answer.text.text()
     and not answer.note.isVisible()
     and answer.asked.text().endswith("-  Opus 5.6  -  about 3 cents"),
     answer.asked.text())
note("that it can be wrong is said beside it", any(
    "Claude can be wrong" in l.text() for l in answer.findChildren(QLabel)))
note("what it cost today", state()[1]
     == "Asks only when you press. Today: 1 answer, about 3 cents.", state())
answer.copy()
copied = app.clipboard().text()
note("Copy", not copied or "All is well.\n- <i>fine</i>" in copied, copied)
[b for b in answer.findChildren(QPushButton)
 if b.text() == "See what was sent"][0].click()
body = json.loads(stand.heard[-1][3].decode("utf-8"))
shown = panel._sent.text.toPlainText()
note("See what was sent: the very words",
     body["system"] in shown and body["messages"][0]["content"] in shown
     and KEY not in shown)
stand.plan = {"text": ["word " * 1500], "stop": "max_tokens"}
answer.close()
helper.on_vehicle("AUTO", True)
panel.flight_btn.click()
spin(5.0, answered)
window.refresh()
note("a long one stays on the screen, and says that it stops",
     answer.isVisible() and answer.height() <= 700
     and answer.note.text() == online.TOO_LONG
     and answer.head.text() == "Flight report", answer.height())
stand.plan = {"status": 529}
panel.what_btn.click()
spin(5.0, answered)
note("no answer: why, and that the rest goes on", state()[0] == "No answer"
     and state()[1].endswith("Everything else works as before.")
     and state()[2], state())
helper.flight.on_text = None
broken, panel.text_for = panel.text_for, None
panel.what_btn.click()
note("a fault of its own is said too", state()[0] == "Not asked"
     and "fault" in state()[1], state())
panel.text_for = broken
note("an example can be seen with nothing known",
     "08:39:29 Fly to a point, 752 m" in windows.example())
panel.show_example(online.MODELS[0])
note("and what would be sent now, before it ever is",
     "sent now" in panel._sent.head.text())
panel.set_up_btn.click()
panel._set_up.remove()
note("Remove: gone, and not to be asked", not Pocket.key
     and state()[0] == "No key" and not state()[2], state())
note("Enter presses nothing in any of them", not any(
    b.autoDefault() or b.isDefault() for each in (
        window, answer, panel._sent, panel._set_up)
    for b in each.findChildren(QPushButton)))
window.shut()
note("closing MavGCS closes them all", not any(
    each.isVisible() for each in (window, answer, panel._sent,
                                  panel._set_up)))


print("")
print("5. the real window and a scripted aircraft")
settings.clear()
app_paths.load_settings = app_main.load_settings = lambda: dict(settings)
app_paths.save_setting = app_main.save_setting = settings.__setitem__
online.KeyStore = Pocket
app_main.MainWindow._prefer_high_performance_gpu = lambda _s: None
app_main.MainWindow._report_graphics_adapter = lambda _s: None
map_view.MapView.setHtml = fpv_view.FpvView.setHtml = lambda *_a: None
map_view.MapView._run_js = lambda _s, script: None
w = app_main.MainWindow("udp:127.0.0.1:14999")
plane = Plane()
mavlink_link._open_mavlink_connection = lambda *_a, **_k: plane
before = len(stand.heard)
w.on_connect_requested("tcp:127.0.0.1:1")
spin(5.0, lambda: "FENCE_TYPE" in w.link._fence_params)
plane.report()
spin(5.0, lambda: w.link._vehicle_mode)
LAT, LON = 40.6612345, 30.1054321


def fly():
    plane.say(M.MAVLink_global_position_int_message(
        1000, int(LAT * 1e7), int(LON * 1e7), 1266000, 150000, 1500, 1500, 0,
        4500))
    plane.say(M.MAVLink_vfr_hud_message(20.0, 21.4, 45, 50, 1266.0, 0.0))
    plane.status(1)


plane.say(M.MAVLink_home_position_message(
    406600000, 301050000, 1116090, 0, 0, 0, [1, 0, 0, 0], 0, 0, 0))
for text in ("Clear of 40.6612345 30.1054321", "Battery 1 is low"):
    plane.say(M.MAVLink_statustext_message(4, text.encode()))
fly()
spin(0.5)
fly()
w._on_helper_contacts([{"lat": 40.7, "lon": 30.1, "alt_baro": 10000,
                        "flight": "TBN7282"}])
w.link.fly_to(40.6690123, 30.1150456, 90.0)
spin(1.0)
w.connection_panel.helper_btn.click()
panel = w._helper_window.claude
spin(1.2)
note("as delivered: off, and nobody was asked",
     panel.state.text() == "Off" and not panel.claude.on
     and len(stand.heard) == before)
panel.ask("What happened?")
note("not even past its button", len(stand.heard) == before
     and panel.claude.question is None)
panel.claude.set_up(True, online.MODELS[0], KEY)
stand.plan = {"wait": 1.5}
spin(0.5)
sent = len(plane.heard)
panel._changed()
panel.what_btn.click()
began, longest, last = time.monotonic(), 0.0, time.monotonic()
while panel.claude.question is not None and time.monotonic() - began < 10:
    app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
    longest, last = max(longest, time.monotonic() - last), time.monotonic()
note("the answer came", panel._answer is not None
     and panel._answer.isVisible() and time.monotonic() - began > 1.4,
     panel.claude.problem)
note("and the window did not stand still for it", longest < 0.5,
     "%.2f s" % longest)
own = {"HEARTBEAT", "PARAM_REQUEST_READ"}
commands = {M.MAV_CMD_GET_HOME_POSITION, M.MAV_CMD_REQUEST_MESSAGE,
            M.MAV_CMD_SET_MESSAGE_INTERVAL}
extra = [m.to_dict() for m in plane.heard[sent:]
         if m.get_type() not in own
         and getattr(m, "command", None) not in commands
         and not (m.get_type() == "COMMAND_INT"
                  and m.command == M.MAV_CMD_DO_REPOSITION)]
note("the aircraft got nothing of it", not extra, extra)
told = stand.heard[-1][3].decode("utf-8")
print("\n".join("      " + line for line in json.loads(told)["messages"][0][
    "content"].split("\n")))
note("what it was told: how it flies, the order, its messages",
     "150 m above home" in told and "21 m/s over ground" in told
     and "from home" in told and "battery 80 %" in told
     and "Fly to a point, 90 m" in told and "Battery 1 is low" in told)
note("and where it is, was or was sent to is not in it",
     not re.search(r"40\.6|30\.1|4066|3010|1116|1266|14999|TBN|127\.0", told),
     re.findall(r".{12}(?:40\.6|30\.1|4066|3010|1116|1266|TBN|127\.0).{12}",
                told))
note("nor the key, or a parameter", KEY not in told
     and "FENCE" not in told and "BATT_" not in told)
note("the key is in no setting", KEY not in json.dumps(settings)
     and settings["claude_on"] is True, settings)
stand.plan = {"wait": 5.0}
panel.what_btn.click()
spin(0.3)
link, shut = w.link, panel.shut


def faulty():
    shut()
    raise OSError("a full disk")


panel.shut = faulty
began = time.monotonic()
w.close()
note("closing MavGCS does not wait for an answer",
     time.monotonic() - began < 4.0 and not panel._answer.isVisible()
     and panel.claude.question is None,
     "%.1f s" % (time.monotonic() - began))
note("and a fault in this does not keep it from closing the link",
     not link.isRunning() and not w.isVisible())


def imports(name):
    with open(os.path.join(ROOT, name + ".py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    return ({a.name.split(".")[0] for n in ast.walk(tree)
             if isinstance(n, ast.Import) for a in n.names}
            | {n.module.split(".")[0] for n in ast.walk(tree)
               if isinstance(n, ast.ImportFrom)})


note("no file of Claude's knows a way to the aircraft",
     imports("claude_online") == {
         "json", "re", "ssl", "socket", "sys", "threading", "time", "urllib",
         "collections", "ctypes"}
     and imports("claude_windows") == {
         "html", "re", "time", "traceback", "PySide6", "claude_online"},
     (sorted(imports("claude_online")), sorted(imports("claude_windows"))))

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
