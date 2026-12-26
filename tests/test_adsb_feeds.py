"""The ADS-B traffic survives a bad reply, and does not outlive its feeds.

From the review of V2.5.4 (2026-12-26): a reply cut off half-way ended the
traffic thread until MavGCS was restarted, and with both feeds failing the
last contacts stayed on the map for two minutes and more, as if live. On
V2.5.5 aircraft only the second feed sees went from the map at every poll,
until it had answered. The real AdsbWorker, with the feeds' answers standing
in for the feeds.
"""

import http.client
import io
import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt

import adsb_provider
from adsb_provider import AdsbWorker

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""))
    if not ok:
        fails.append(name)


app = QCoreApplication.instance() or QCoreApplication(sys.argv)


class Clock:
    """The worker's clock, moved on by hand rather than waited for."""

    now = 1000.0

    def time(self):
        return self.now

    monotonic = time


clock = Clock()
adsb_provider.time = clock


class Cut(io.BytesIO):
    def read(self, *_a):
        raise http.client.IncompleteRead(b"{")


def contact(key):
    return {"hex": key, "lat": 40.0, "lon": 29.0, "alt_baro": 9000}


feeds = {}          # which feed -> what it does


def urlopen(request, timeout=None):
    answer = feeds["fi" if "adsb.fi" in request.full_url else "lol"]
    if isinstance(answer, Exception):
        raise answer
    if isinstance(answer, tuple):           # (seconds it takes, the answer)
        clock.now += answer[0]
        answer = answer[1]
        if isinstance(answer, Exception):
            raise answer
    return answer if isinstance(answer, io.BytesIO) else io.BytesIO(
        json.dumps(answer).encode())


adsb_provider.urllib.request.urlopen = urlopen
FI, LOL = {"aircraft": [contact("aaa")]}, {"ac": [contact("bbb")]}
DOWN = urllib.error.URLError("no route")


class Traffic:
    def __init__(self):
        self.worker = AdsbWorker()
        self.map = None
        self.worker.contacts_ready.connect(
            self.draw, Qt.ConnectionType.DirectConnection)
        self.worker._enabled = True
        self.drawn = []

    def draw(self, contacts):
        self.map = sorted(c["hex"] for c in contacts)
        self.drawn.append(self.map)

    def poll(self, fi, lol, after=5.0):
        """One poll, `after` seconds on. False if it ended the thread."""
        clock.now += after
        feeds.update(fi=fi, lol=lol)
        try:
            self.worker._poll(40.0, 29.0)
        except Exception as error:
            return "%s ended the thread" % type(error).__name__
        return True


print("")
print("1. a reply that cannot be used")
for what, bad in (("cut off half-way", Cut()), ("null", None),
                  ("a list", [1, 2]), ("not JSON", io.BytesIO(b"<html>")),
                  ("a number for the aircraft", {"aircraft": 5}),
                  ("an empty one among them", {"aircraft": [None]})):
    t = Traffic()
    lived = t.poll(bad, LOL)
    note("%s: the other feed is still read" % what,
         lived is True and t.map == ["bbb"], t.map if lived is True else lived)

print("")
print("2. both feeds stop answering")
t = Traffic()
t.poll(FI, LOL)
note("traffic is up", t.map == ["aaa", "bbb"], t.map)
t.poll(DOWN, DOWN)
note("one poll missed: it stays", t.map == ["aaa", "bbb"], t.map)
for _ in range(3):
    t.poll(DOWN, DOWN)
note("twenty seconds without an answer: it is gone", t.map == [], t.map)
t.poll(FI, LOL, after=120.0)
note("and back as soon as a feed answers", t.map == ["aaa", "bbb"], t.map)

print("")
print("3. one feed down, the other working: as before")
t = Traffic()
for _ in range(8):
    t.poll(FI, DOWN)
note("the working feed's traffic stays up", t.map == ["aaa"], t.map)
# A dead feed was measured taking 18 s to fail. The other one has answered
# in the same poll, so its traffic is not old.
t = Traffic()
t.poll(FI, (18.0, DOWN))
note("even while the other takes 18 s to fail", t.map == ["aaa"], t.map)

print("")
print("4. aircraft only the second feed sees")
t = Traffic()
t.poll(FI, LOL)
t.drawn.clear()
t.poll(FI, LOL)
note("are on the map all the way through the next poll",
     all(d == ["aaa", "bbb"] for d in t.drawn), t.drawn)
t.poll(FI, {"ac": []})
note("gone once it no longer sees them", t.map == ["aaa"], t.map)
t.poll(FI, LOL)
t.poll(FI, DOWN)
note("and gone when it stops answering, as before", t.map == ["aaa"], t.map)
t.poll({"aircraft": []}, LOL, after=200.0)
note("those the first no longer sees go too", t.map == ["bbb"], t.map)
moved = dict(contact("bbb"), lat=40.5)
t.poll(FI, LOL)
seen = []
t.worker.contacts_ready.connect(
    lambda c: seen.append({x["hex"]: x["lat"] for x in c}),
    Qt.ConnectionType.DirectConnection)
t.poll({"aircraft": [contact("aaa"), moved]}, LOL)
note("one the first feed now sees is drawn where it says",
     [s["bbb"] for s in seen] == [40.5] * len(seen) and seen, seen)

print("")
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
