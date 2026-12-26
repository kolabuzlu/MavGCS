"""The camera window, the saved map and the ground height under the aircraft.

From the second round of the review of V2.5.4 (2026-12-26). Each numbered
part failed on V2.5.5:

1. A network camera that went silent left its last picture up as if live:
   half an hour passed before a word was said.
2. (On Windows a choice of UDP never reaches FFmpeg, and must not: every
   camera that plays, plays by its asking for TCP first.)
3. Typing a camera's address did not enable Start.
4. A camera stopped while it was still being opened crashed MavGCS on exit.
5. The saved map reaching its limit was cleared several times over at once.
6. One failed terrain download left Terrain Alt at "--" on a parked aircraft.
7. And with that put right, closing on a network that never answers took ten
   seconds instead of five.
"""

import ctypes
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QApplication

import terrain_provider
import tile_cache
import video_view as vv

app = QCoreApplication.instance() or QApplication(sys.argv)
fails = []
DIRECT = Qt.ConnectionType.DirectConnection


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


vv.load_settings = lambda: {}
vv.save_setting = lambda _k, _v: None
vv.list_devices = lambda: []

print("")
print("1. a camera that stops sending")


class Clock:
    now = 1000.0

    def monotonic(self):
        return self.now


class Camera:
    """cv2.VideoCapture, answering from a list: (seconds a read takes,
    whether a picture comes)."""

    def __init__(self, clock, answers):
        self.clock, self.answers, self.reads = clock, list(answers), 0

    def isOpened(self):
        return True

    def get(self, _what):
        return 4

    def set(self, *_a):
        return True

    def release(self):
        pass

    def read(self):
        if not self.answers:
            self.reader.stop()
            return False, None
        self.reads += 1
        took, picture = self.answers.pop(0)
        self.clock.now += took
        return picture, numpy.zeros((4, 4, 3), "uint8") if picture else None


def play(source, answers):
    """(pictures shown, what was said, reads made) of one session."""
    clock = Clock()
    camera = Camera(clock, answers)
    reader = camera.reader = vv._Reader(source)
    reader._open = lambda _cv2: camera
    reader.msleep = lambda _ms: None
    shown, said = [], []
    reader.frame_ready.connect(shown.append, DIRECT)
    reader.failed.connect(said.append, DIRECT)
    real, vv.time = vv.time, clock
    try:
        reader.run()
    finally:
        vv.time = real
    return len(shown), said, camera.reads


LIVE, SILENT = (0.04, True), (30.0, False)
WORDS = ["The stream stopped sending pictures."]
shown, said, reads = play("rtsp://x", [LIVE] * 5 + [SILENT] * 100)
note("said after the first half minute of silence",
     said == WORDS and reads == 6, "%d reads, %s" % (reads, said))
shown, said, reads = play("rtsp://x", [LIVE] * 5 + [(26.0, True)] + [LIVE] * 5)
note("a gap that ends by itself: the picture goes on",
     shown == 11 and not said, (shown, said))
shown, said, reads = play("rtsp://x", [LIVE, (0.02, False)] * 30)
note("pictures lost here and there: as before", shown == 30 and not said)
shown, said, reads = play("rtsp://x", [LIVE] + [(0.02, False)] * 100)
note("a run of them: as before", said == WORDS and reads == 62, reads)
shown, said, reads = play(0, [LIVE] + [SILENT] * 5 + [LIVE])
note("a camera on this computer: as before", shown == 2 and not said)

print("")
print("2. how the video is carried")


class FakeCv2:
    CAP_FFMPEG, CAP_PROP_HW_ACCELERATION, VIDEO_ACCELERATION_NONE = 1900, 0, 0

    def VideoCapture(self, *_a):
        if sys.platform == "win32":
            c = ctypes.CDLL("msvcrt")
            c.getenv.restype = ctypes.c_char_p
            self.seen = (c.getenv(b"OPENCV_FFMPEG_CAPTURE_OPTIONS")
                         or b"").decode()
        else:
            self.seen = os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"]


if sys.platform == "win32":
    putenv = ctypes.CDLL("msvcrt")._putenv
    # Nothing set, as on nearly every computer; and what a user set.
    for own in ("", "rtsp_transport;udp"):
        putenv(b"OPENCV_FFMPEG_CAPTURE_OPTIONS=" + own.encode())
        for label, transport in vv.TRANSPORTS:
            cv2 = FakeCv2()
            vv._Reader("rtsp://x", transport=transport)._open(cv2)
            note("%s: FFmpeg is left with %r, as in V2.5.4" % (label, own),
                 cv2.seen == own, cv2.seen)
    putenv(b"OPENCV_FFMPEG_CAPTURE_OPTIONS=")
else:
    cv2 = FakeCv2()
    vv._Reader("rtsp://x", transport="udp")._open(cv2)
    note("UDP is asked for, as before", "rtsp_transport;udp" in cv2.seen)

print("")
print("3. the Start button")
window = vv.VideoWindow()
window.source_combo.setCurrentIndex(1)
note("no address: nothing to start", not window.start_btn.isEnabled())
window.url_edit.setText("rtsp://192.168.1.10:554/cam")
note("an address typed: Start", window.start_btn.isEnabled())
window.url_edit.clear()
note("and taken out again: not", not window.start_btn.isEnabled())
window.source_combo.setCurrentIndex(0)
note("no camera found: nothing to start", not window.start_btn.isEnabled())
window.source_combo.setCurrentIndex(1)


class Stub:
    def connect(self, *_a):
        pass

    disconnect = connect


class FakeReader:
    """A reader that ends when asked, or only when terminated."""

    made = []
    stuck = False

    def __init__(self, *_a, **_k):
        self.frame_ready = self.failed = self.opened = self.finished = Stub()
        self.running, self.terminated = False, False
        FakeReader.made.append(self)

    def start(self):
        self.running = True

    def stop(self):
        self.running = self.stuck

    def wait(self, _ms=0):
        return not self.running

    def isRunning(self):
        return self.running

    def terminate(self):
        self.terminated, self.running = True, False

    def deleteLater(self):
        pass


real_reader, vv._Reader = vv._Reader, FakeReader
window.url_edit.setText("rtsp://x")
window.start_btn.click()
window.url_edit.clear()
note("playing: Stop stays, whatever is typed",
     window.start_btn.isEnabled() and window.start_btn.text() == "Stop",
     window.start_btn.text())
window.start_btn.click()
note("stopped, with no address: nothing to start",
     window.start_btn.text() == "Start" and not window.start_btn.isEnabled())

print("")
print("4. leaving while a camera is still being opened")
window.url_edit.setText("rtsp://x")
FakeReader.stuck = True
window.start_btn.click()
stuck = FakeReader.made[-1]
window.start_btn.click()                # Stop, which it does not notice
note("Stop does not wait for it, as before",
     window.start_btn.text() == "Start" and stuck.running)
FakeReader.stuck = False
window.start_btn.click()
window.start_btn.click()
fine = FakeReader.made[-1]
window.shutdown()
note("on leaving nothing is left running", not stuck.running)
note("and one that had ended is left alone", not fine.terminated)
vv._Reader = real_reader

print("")
print("5. the saved map at its limit")
root = pathlib.Path(tempfile.mkdtemp(prefix="mavgcs_tiles_"))
real_root, tile_cache.CACHE_ROOT = tile_cache.CACHE_ROOT, root / "tiles"
try:
    folder = tile_cache.CACHE_ROOT / "osm" / "10" / "5"
    folder.mkdir(parents=True)
    for n in range(1000):
        tile = folder / ("%d.tile" % n)
        tile.write_bytes(b"x" * 100)
        os.utime(tile, (1e9 + n, 1e9 + n))
    cache = tile_cache.TileCacheServer()
    cache._scan_existing()
    cache.size_limit_bytes = 99_000
    # As when a screenful of tiles arrives: all of them find it over.
    ready = threading.Barrier(8)

    def arrive():
        ready.wait()
        cache._enforce_limit()

    threads = [threading.Thread(target=arrive) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    left = sorted(int(p.stem) for p in folder.glob("*.tile"))
    note("the oldest tenth goes, once", len(left) == 891, len(left))
    note("the newest stay", left[-891:] == list(range(1000 - 891, 1000)))
    note("and the figure shown is what is there",
         cache.stats() == (len(left), 100 * len(left)), cache.stats())
    cache.set_size_limit(50_000)
    left = list(folder.glob("*.tile"))
    note("a smaller limit is applied at once", len(left) == 450, len(left))
    cache._trimming.acquire()           # a clean-up is running
    began = time.time()
    raising = threading.Thread(target=cache.set_size_limit,
                               args=(10_000_000,), daemon=True)
    raising.start()
    raising.join(2.0)
    note("a larger one does not wait for a clean-up", not raising.is_alive(),
         "%.1f s" % (time.time() - began))
    cache._trimming.release()
finally:
    tile_cache.CACHE_ROOT = real_root
    shutil.rmtree(root, ignore_errors=True)

print("")
print("6. the ground under a parked aircraft")


class Ground:
    """No network for the first two times of asking."""

    asked = 0

    def elevation(self, _lat, _lon):
        self.asked += 1
        return None if self.asked <= 2 else 906.0


worker = terrain_provider.VehicleTerrainWorker()
worker.INTERVAL_S, worker.POLL_INTERVAL_S = 0.1, 0.02
worker._provider = ground = Ground()
heights = []
worker.ready.connect(lambda _a, _b, h: heights.append(h), DIRECT)
worker.set_position(39.5, 32.5)
worker.start()
end = time.time() + 5
while time.time() < end and 906.0 not in heights:
    time.sleep(0.02)
note("is asked for until it is known", heights[-1:] == [906.0], heights)
time.sleep(0.5)
note("and then no more", ground.asked == 3 and heights.count(906.0) == 1,
     "%d times" % ground.asked)
worker.stop()

print("")
print("7. closing while the network does not answer")
waits = []
worker = terrain_provider.VehicleTerrainWorker()
worker.wait = lambda ms: waits.append(ms) or True
worker.stop()
note("by itself it is given five seconds", 4900 <= waits[-1] <= 5000, waits)
worker = terrain_provider.VehicleTerrainWorker()
worker.wait = lambda ms: waits.append(ms) or True
getattr(worker, "wind_down", lambda: None)()
time.sleep(0.6)
worker.stop()
note("told beforehand, what is left of them", waits[-1] <= 4450, waits)
import inspect
import main as app_main
closing = inspect.getsource(app_main.MainWindow.closeEvent)
note("and the window tells it before it waits for the radar",
     -1 < closing.find("vehicle_terrain_worker.wind_down()")
     < closing.find("self.terrain_worker.stop()"))

print("")
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
