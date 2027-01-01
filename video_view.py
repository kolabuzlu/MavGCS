# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Derin Hakan Karakurt
#
# Portions derived from Kite Ground Control, Copyright (C) 2026 Marc Hoffmann
# (b14ckyy), https://github.com/b14ckyy/Kite-GC - the video settings form,
# ported to Python and modified, 2026-09.

"""
A window for whatever camera is plugged into the ground station, or for a
camera on the network.

Flying with a video feed usually means watching it in one program and the
map in another, and alt-tabbing between them at the worst moments. This
puts the picture in the same program as the map without pretending to be
anything more: pick a source, watch it.

Why DirectShow and not Qt's own camera support
----------------------------------------------
Qt on Windows enumerates cameras through Media Foundation, whichever
media backend is selected - both `windows` and `ffmpeg` were tried and
both report nothing for a virtual camera. OBS registers its virtual
camera as a DirectShow filter only, so Media Foundation structurally
cannot see it, and neither can Qt. DirectShow sees everything Media
Foundation sees and the virtual cameras as well, so there is one path
here rather than two.

That costs two libraries and they divide the work by what each is good
at. pygrabber enumerates: it returns real device names in DirectShow's
own order, which is the same order OpenCV opens them by, and that
correspondence is the whole difficulty of using OpenCV for capture.
OpenCV then does the capture, because pygrabber's own frame grabber
insists on RGB24 and fails against anything offering NV12 or YUY2 - OBS
included.

Cameras on macOS
----------------
AVFoundation is the only capture framework macOS has, so the question
DirectShow answers on Windows does not arise here: OpenCV's AVFoundation
backend opens devices by index out of the list AVFoundation itself
publishes, and there is no second list for it to disagree with.

Naming those indices is the awkward part, because AVFoundation is an
Objective-C framework with no binding in this app's dependencies. The
names come from `system_profiler SPCameraDataType`, which reports the
same devices AVFoundation does and gives them the same unique IDs - the
built-in camera's ID came back identical to the one Qt's AVFoundation
enumeration reports for it. It costs a subprocess and about half a
second, which is why it runs when the list is built rather than once per
frame.

That the two lists agree on ORDER, and not merely on contents, is an
assumption rather than something checked here, and it is the weak point
of this arrangement: a camera AVFoundation publishes but system_profiler
does not list - a virtual one, most likely - would shift every name onto
the wrong index and the window would play a different camera from the one
named. Worth going to first if that is ever the symptom.

Probing indices was the alternative and it cannot work. Opening a device
is what triggers the camera permission prompt, and OpenCV does not wait
for the answer: until permission has been granted once, every index
fails with "not authorized to capture video". An enumeration that needs
permission in order to count devices would report an empty list on every
first run, and light the camera up to do it.

Network cameras
---------------
RTSP goes straight to FFmpeg through OpenCV. No relay, no streaming
engine to install: those exist to solve problems this does not have, and
a ground station that downloads and installs a third-party binary is a
much larger thing than it appears.

Transport is worth choosing rather than leaving to chance. UDP loses
packets and tears the picture; TCP is steadier and is what most cameras
should be asked for over anything but a clean local network. Auto lets
FFmpeg decide, which usually means UDP first.

A wrong address takes about fifteen seconds to give up, so opening
happens on the worker thread and Stop works throughout - a mistyped URL
must not freeze the window that would let you fix it. It used to take
thirty, which was not a decision: the timeout option was misspelled and
FFmpeg ignored it, so there was no limit at all and thirty seconds was
simply where the network gave up on its own.

Two more decisions worth knowing:

  * Frames are read on a worker thread. cv2.VideoCapture.read() blocks
    until a frame arrives, and stalling the ground station's interface
    for a frame interval, thirty times a second, would be indefensible.
  * Closing the window releases the device. A capture device held open by
    a window nobody can see is how the next program to want it fails for
    no visible reason.
"""

import collections
import json
import os
import subprocess
import sys
import time

from PySide6.QtCore import QPoint, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QCloseEvent, QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

from app_paths import load_settings, save_setting

if sys.platform == "darwin":
    # Stop OpenCV asking macOS for camera permission itself.
    #
    # Its AVFoundation backend does ask, and can only do it from the main
    # thread, because it spins the main run loop to wait for the answer.
    # Captures here are opened on a worker thread, deliberately, since
    # read() blocks. So the request could not be made and the open failed:
    #
    #   OpenCV: not authorized to capture video (status 0), requesting...
    #   OpenCV: can not spin main run loop from other thread, set
    #           OPENCV_AVFOUNDATION_SKIP_AUTH=1 to disable authorization
    #           request and perform it in your application.
    #   OpenCV: camera failed to properly initialize!
    #
    # The part that mattered is what is missing from that: no prompt was
    # ever shown, so there was nothing for anyone to allow, and the window
    # sat there advising the user to allow a dialog that did not exist.
    #
    # VideoWindow._may_use_camera does the asking instead, on the thread
    # that can. This is set at import rather than next to the capture
    # because OpenCV caches configuration parameters the first time it
    # reads them, and by the time a worker thread is opening a device that
    # may already have happened.
    os.environ["OPENCV_AVFOUNDATION_SKIP_AUTH"] = "1"

AUTO = "Auto"
SOURCE_DEVICE = "Camera (device)"
SOURCE_RTSP = "RTSP (network)"

SETTING_URL = "video_rtsp_url"
SETTING_TRANSPORT = "video_rtsp_transport"
SETTING_BUFFER = "video_smoothing_frames"
SETTING_MIRROR = "video_mirror"
SETTING_NOACCEL = "video_no_hw_accel"

# Offered sizes. Anything the device refuses simply comes back at its own
# size, which is reported rather than hidden.
SIZES = [("1920 x 1080", (1920, 1080)),
         ("1280 x 720", (1280, 720)),
         ("640 x 480", (640, 480))]
RATES = [60, 30, 15]

# How long FFmpeg waits on a network camera, in microseconds.
#
# 15 seconds, and the number matters more than it looks. The option was
# spelled "stimeout" for years - the old FFmpeg name, dropped in favour
# of "timeout" - so the 5 seconds written here was never once in force:
# FFmpeg ignored the line, no limit applied, and a camera that went
# quiet could hang the reader indefinitely. Every release so far has run
# that way.
#
# Which makes fixing the spelling a behaviour change, not just a repair.
# Switching the old value on would have imposed 5 seconds for the first
# time on users calibrated to thirty - and a real camera on a congested
# link, the sort that took eight or twelve seconds to come up and then
# worked, would have started failing. 15 bounds the hang without
# reaching back into what already worked.
RTSP_TIMEOUT_US = 15_000_000
TRANSPORTS = [(AUTO, None), ("TCP", "tcp"), ("UDP", "udp")]
# A network camera silent for this long has stopped. A read waits half a
# minute by itself, so this is the first of them to come back with nothing;
# the count of missed frames, one per read, took half an hour to say so. A
# gap shorter than this can still end with the picture coming back.
RTSP_SILENT_S = 29.0


def _windows_devices():
    """DirectShow's own device order, which is OpenCV's index order."""
    from pygrabber.dshow_graph import FilterGraph
    return list(FilterGraph().get_input_devices())


def _macos_devices():
    """AVFoundation's device order, by way of system_profiler.

    -json arrived in macOS 12, which is also the oldest macOS the Qt
    wheels this app is built on support, so there is no machine that can
    run MavGCS and not answer this.

    A malformed entry is skipped rather than allowed to throw, because
    the alternative is losing every camera on the machine over one odd
    one.
    """
    out = subprocess.run(
        ["system_profiler", "-json", "SPCameraDataType"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=15, check=True).stdout
    names = []
    for item in json.loads(out).get("SPCameraDataType") or []:
        name = item.get("_name") if isinstance(item, dict) else None
        if name:
            names.append(str(name))
    return names


def list_devices():
    """Device names in the order OpenCV will open them by.

    Empty if the libraries or the platform are not there, which the
    caller shows as "no devices" rather than as an error - a machine
    without a capture stack should still get a ground station.
    """
    try:
        if sys.platform == "win32":
            return _windows_devices()
        if sys.platform == "darwin":
            return _macos_devices()
        # Raised rather than returned, so the one log line below is the
        # only place that has to explain an empty list.
        raise RuntimeError("no camera enumeration for platform %r"
                           % (sys.platform,))
    except Exception as exc:
        # Say why, into the log. A machine with no camera and a build that
        # failed to carry its COM support both end up showing an empty
        # list, and only one of those is the user's own problem - without
        # this line there is nothing to tell them apart.
        try:
            print("VIDEO: could not enumerate devices: %r" % (exc,),
                  flush=True)
        except Exception:
            pass            # frozen and windowed, there is no stdout
        return []


def _camera_backend(cv2):
    """The capture backend for a local device on this platform.

    Named explicitly on both rather than left to OpenCV's default:
    CAP_ANY on Windows resolves to Media Foundation, which is the one
    thing this window exists to avoid. Getting it wrong is quiet - the
    constants are defined on every platform, so cv2.CAP_DSHOW is still
    700 on a Mac and simply opens nothing - so it fails at Start rather
    than at import, which is the hardest kind of failure to place.
    """
    if sys.platform == "darwin":
        return cv2.CAP_AVFOUNDATION
    return cv2.CAP_DSHOW


def camera_permission():
    """macOS's answer to "may this program use a camera": granted, denied
    or not yet asked. None anywhere else, where the question is not put.

    Qt's own permission API rather than a new dependency, and it lives in
    QtCore rather than QtMultimedia, so nothing extra is bundled.
    """
    if sys.platform != "darwin":
        return None
    from PySide6.QtCore import QCameraPermission, QCoreApplication, Qt
    app = QCoreApplication.instance()
    if app is None:
        return None
    return app.checkPermission(QCameraPermission())


def request_camera_permission(context, bound_slot):
    """Put the question to the user; the answer arrives at bound_slot.

    Must run on the main thread, which is the whole reason this exists -
    see the note in VideoWindow.start.

    context is the object the answer belongs to. Qt drops it if that
    object is destroyed first, which is what should happen: the dialog is
    not modal, so the video window can be closed while it is still up,
    and answering it then must not reach into a window that has gone.

    bound_slot has to be a bound method and not a lambda. PySide6 reads
    __func__ off whatever it is given here, so a plain function raises
    AttributeError before the request is ever made.
    """
    from PySide6.QtCore import QCameraPermission, QCoreApplication
    QCoreApplication.instance().requestPermission(
        QCameraPermission(), context, bound_slot)


def _has_ffmpeg(cv2):
    """Whether this OpenCV can open a network stream at all.

    True when it cannot be determined: an unhelpful message beats an
    invented explanation, and this only decides which of two things to
    say about a failure that has already happened.
    """
    try:
        return bool(cv2.videoio_registry.hasBackend(cv2.CAP_FFMPEG))
    except Exception:
        return True


class _Reader(QThread):
    """Opens one source and emits frames until asked to stop."""

    frame_ready = Signal(QImage)
    failed = Signal(str)
    opened = Signal(int, int)

    def __init__(self, source, size=None, fps=None, transport=None,
                 smoothing=0, mirror=False, no_accel=False, parent=None):
        super().__init__(parent)
        self._source = source           # int index, or an rtsp:// string
        self._size = size
        self._fps = fps
        self._transport = transport
        self._smoothing = max(0, int(smoothing))
        self._mirror = bool(mirror)
        self._no_accel = bool(no_accel)
        self._stop = False

    def stop(self):
        self._stop = True

    def set_mirror(self, on):
        """Flip or unflip without reopening: it is only a bool."""
        self._mirror = bool(on)

    def _open(self, cv2):
        # Hardware decoding is an open-time choice, not a property that
        # can be set afterwards, which is why toggling it reopens the
        # stream rather than waiting for the next start.
        params = ([cv2.CAP_PROP_HW_ACCELERATION, cv2.VIDEO_ACCELERATION_NONE]
                  if self._no_accel else [])
        if isinstance(self._source, int):
            # See OPENCV_AVFOUNDATION_SKIP_AUTH at the top of this module
            # for why opening a camera here needs permission to have been
            # settled already.
            return cv2.VideoCapture(self._source, _camera_backend(cv2),
                                    params)
        # FFmpeg reads its options from the environment at capture time.
        # The timeout is in microseconds and stops a silent camera
        # hanging the read for ever; the transport is the part worth
        # choosing.
        #
        # Both spellings, because the option was renamed. "stimeout" is
        # what FFmpeg called it for years and what every example on the
        # internet still says; it became "timeout" and the old name was
        # dropped. OpenCV here bundles FFmpeg 7.1, which knows only the
        # new one - so the old name alone was being silently ignored and
        # there was no timeout at all. A camera that went quiet mid
        # stream left the reader waiting indefinitely, with the picture
        # frozen and no error to explain it.
        #
        # Passing both is safe in either direction: an option FFmpeg does
        # not recognise is left in the dictionary and ignored, not
        # rejected, so old builds take stimeout and new ones take
        # timeout.
        opts = ["timeout;%d" % RTSP_TIMEOUT_US,
                "stimeout;%d" % RTSP_TIMEOUT_US]
        if self._transport:
            opts.append("rtsp_transport;%s" % self._transport)
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "|".join(opts)
        # On Windows none of this reaches FFmpeg: its DLL reads a copy of the
        # environment made before the program started. It asks for TCP, and
        # for UDP if the camera will not have it, whichever was chosen, and
        # every camera set up here plays by that. Holding it to UDP lost the
        # picture of those behind a router and those with TCP only (tried
        # 2026-12-26), so it stays so.
        return cv2.VideoCapture(self._source, cv2.CAP_FFMPEG, params)

    def _why_not_open(self, cv2):
        """What to tell the user when the source refused to open."""
        if not isinstance(self._source, int):
            # An OpenCV with no FFmpeg fails exactly the way a mistyped
            # address does - instantly, with nothing to show - and
            # blaming the address sends the user to check the one thing
            # that is not wrong. The macOS opencv-python wheels stopped
            # carrying FFmpeg after 4.12; the Windows ones still do.
            #
            # Gated on the platform and not only on the probe, so that
            # Windows reaches the same line V2.1.7 did without asking a
            # question V2.1.7 never asked. The probe answering True on
            # every Windows build there has ever been would make this
            # gate redundant - but "the answer has always been the same"
            # is not the same as "the answer cannot differ", and the
            # released platform is held to the second one.
            if sys.platform == "darwin" and not _has_ffmpeg(cv2):
                return ("This build has no FFmpeg backend, so network "
                        "cameras cannot be opened at all. On macOS, "
                        "opencv-python-headless 4.12 is the last version "
                        "that ships one.")
            return "That address did not answer."
        if sys.platform == "darwin":
            # Permission is settled before the device is opened now, by
            # VideoWindow._may_use_camera, so reaching here with it
            # allowed means something else has the camera - which on a
            # Mac is usually a video call left running in a browser tab.
            return ("That device would not open. It is usually already in "
                    "use by another program - a video call in a browser "
                    "tab is the common one.")
        return ("That device would not open. It is usually already in use "
                "by another program.")

    def run(self):
        import cv2
        cap = self._open(cv2)
        if not cap.isOpened():
            cap.release()
            if self._stop:
                return          # cancelled while it was still trying
            self.failed.emit(self._why_not_open(cv2))
            return
        try:
            if isinstance(self._source, int):
                if self._size is not None:
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, self._size[0])
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self._size[1])
                if self._fps is not None:
                    cap.set(cv2.CAP_PROP_FPS, self._fps)
            self.opened.emit(int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                             int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))

            # The smoothing buffer: hold this many frames back before
            # showing anything, then show one for every one read. A
            # network stream that arrives in bursts then plays evenly,
            # at the cost of exactly this much added delay - which is
            # why it defaults to none. On a device it is pointless.
            queue = collections.deque()
            misses = 0
            network = not isinstance(self._source, int)
            heard = time.monotonic()
            while not self._stop:
                ok, frame = cap.read()
                if not ok or frame is None:
                    # A dropped frame is normal; a run of them is not.
                    misses += 1
                    if misses > 60 or (network and time.monotonic() - heard
                                       >= RTSP_SILENT_S):
                        if self._stop:
                            return
                        self.failed.emit("The stream stopped sending "
                                         "pictures.")
                        return
                    self.msleep(15)
                    continue
                misses = 0
                heard = time.monotonic()
                if self._mirror:
                    # Flipped here rather than on the way out: this thread
                    # already has the frame, and cv2.flip returns the
                    # contiguous buffer QImage needs, which a numpy
                    # reversed view would not.
                    frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                h, w, _ = rgb.shape
                # copy() because the buffer behind rgb is reused for the
                # next frame; without it the image tears or crashes once
                # it crosses to the GUI thread.
                image = QImage(rgb.data, w, h, 3 * w,
                               QImage.Format.Format_RGB888).copy()
                if self._smoothing:
                    queue.append(image)
                    if len(queue) <= self._smoothing:
                        continue
                    image = queue.popleft()
                self.frame_ready.emit(image)
        finally:
            cap.release()


def _running(reader):
    """Whether a reader that was let go is still at it. Finished, it may
    have been deleted already, which its Python half finds out by asking."""
    try:
        return reader.isRunning()
    except RuntimeError:
        return False


class _CornerGrip(QWidget):
    """Resizes the panel it belongs to, rather than the window behind it.

    Qt's own QSizeGrip cannot be used here: it resizes the top-level
    window, and this panel is a child of the map rather than a window of
    its own - so dragging Qt's grip stretched the entire ground station
    instead of the picture. This one moves only what it is part of.
    """

    SIZE = 16

    def __init__(self, panel):
        super().__init__(panel)
        self._panel = panel
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.setToolTip("Drag to resize the picture")
        self._from = None
        self._start = None

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setPen(QPen(QColor(255, 255, 255, 120), 1))
        for offset in (3, 7, 11):
            painter.drawLine(self.SIZE - offset, self.SIZE - 2,
                             self.SIZE - 2, self.SIZE - offset)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._from = event.globalPosition().toPoint()
            self._start = self._panel.size()

    def mouseMoveEvent(self, event):
        if self._from is None:
            return
        delta = event.globalPosition().toPoint() - self._from
        self._panel.resize_within(self._start.width() + delta.x(),
                                  self._start.height() + delta.y())

    def mouseReleaseEvent(self, _event):
        self._from = None


class FloatingVideo(QWidget):
    """The picture on top of the map, where the map is what you steer by.

    A separate window means a second monitor or a lot of alt-tabbing. This
    is the other arrangement: a panel laid over the map itself, moved and
    sized to sit where it is least in the way, so both are in one glance.

    Frameless and a child of the map rather than a window of its own, so
    it cannot wander behind the ground station or onto another screen and
    be lost. Dragged by its body, sized by the grip in the corner.
    """

    closed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("floatingVideo")
        # Without this Qt does not paint the background below: with no picture
        # the panel could not be seen, and took the clicks for the map.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        # Child, frameless, and painted rather than transparent: video
        # under a translucent panel is unreadable and the map under video
        # is worse.
        self.setStyleSheet(
            "#floatingVideo { background: #0b0b0b;"
            " border: 1px solid rgba(255,255,255,0.14);"
            " border-radius: 6px; }")
        self.resize(400, 260)
        self._drag = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        self.close_btn = QPushButton("✕")
        self.close_btn.setFixedSize(22, 22)
        self.close_btn.setToolTip("Close the floating picture")
        self.close_btn.setStyleSheet(
            "QPushButton { color: #ddd; background: rgba(255,255,255,0.06);"
            " border: none; border-radius: 11px; }"
            "QPushButton:hover { background: rgba(255,255,255,0.16); }")
        self.close_btn.clicked.connect(self._closed)
        top.addWidget(self.close_btn)
        top.addStretch(1)
        # Only while the picture stands still: this may be all of the video
        # that is on the screen.
        self.stalled = QLabel()
        self.stalled.setStyleSheet("color: #e6a23c; font-size: 11px;")
        self.stalled.hide()
        top.addWidget(self.stalled)
        layout.addLayout(top)

        self.view = QLabel("Video off")
        self.view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view.setStyleSheet("color: #8a8a8a; font-size: 12px;")
        self.view.setSizePolicy(QSizePolicy.Policy.Expanding,
                                QSizePolicy.Policy.Expanding)
        layout.addWidget(self.view, 1)

        # Placed by hand in resizeEvent rather than in the layout, so it
        # sits over the corner of the picture instead of stealing a row
        # of height from it.
        self._grip = _CornerGrip(self)
        layout.setContentsMargins(6, 6, 6, 6)

    MIN_W, MIN_H = 200, 140

    def resize_within(self, width, height):
        """Grow or shrink, but not past the map's edge or below usable."""
        parent = self.parentWidget()
        max_w = parent.width() - self.x() if parent is not None else width
        max_h = parent.height() - self.y() if parent is not None else height
        self.resize(max(self.MIN_W, min(int(width), max_w)),
                    max(self.MIN_H, min(int(height), max_h)))

    def resizeEvent(self, event):
        self._grip.move(self.width() - self._grip.width() - 4,
                        self.height() - self._grip.height() - 4)
        self._grip.raise_()
        super().resizeEvent(event)

    def show_frame(self, image):
        self.view.setPixmap(QPixmap.fromImage(image).scaled(
            self.view.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))

    def clear(self):
        """Back to saying nothing is playing, rather than a frozen frame."""
        self.view.clear()          # drops the pixmap; setText alone may not
        self.view.setText("Video off")
        self.set_stalled(0.0)

    def set_stalled(self, seconds):
        """No picture for this long, or 0: it moves."""
        self.stalled.setText("no picture for %.0f s" % seconds)
        self.stalled.setVisible(seconds > 0)

    def _closed(self):
        self.hide()
        self.closed.emit()

    # ---- dragging --------------------------------------------------------

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):
        if self._drag is None:
            return
        want = event.globalPosition().toPoint() - self._drag
        # Kept inside the map: a panel dragged off the edge cannot be
        # dragged back, because the part you would grab is the part that
        # left.
        parent = self.parentWidget()
        if parent is not None:
            want = QPoint(
                max(0, min(want.x(), parent.width() - self.width())),
                max(0, min(want.y(), parent.height() - self.height())))
        self.move(want)

    def mouseReleaseEvent(self, event):
        self._drag = None


class VideoWindow(QWidget):
    """Pick a video source and watch it."""

    def __init__(self, parent=None, float_over=None):
        # No parent on purpose: as a top-level window it gets its own
        # entry in the task bar and can be moved to another screen, which
        # is most of the point of having it in a window at all.
        #
        # float_over is a different thing - the widget the floating panel
        # is laid over, which is the map. Kept separate so this window
        # stays independent of it.
        super().__init__(None)
        self._float_over = float_over
        self._floating = None
        self.setWindowTitle("MavGCS Live Video")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.resize(760, 640)

        self._reader = None
        self._leaving = []      # stopped, and still winding up: see shutdown
        self._frames = 0
        self._since = 0.0
        self._last_frame = None     # when the last picture came, if any has
        self._stalled = False       # and whether it was said that none does
        self._names = []
        self._watch = QTimer(self)
        self._watch.setInterval(1000)
        self._watch.timeout.connect(self._watch_picture)
        self._watch.start()

        # Quitting is the one ordering closeEvent cannot cover: the
        # program can end with this window still open, and then nothing
        # has stopped the capture thread. aboutToQuit fires while the
        # event loop is still running, so shutdown() can still wait.
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        self.view = QLabel()
        self.view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view.setSizePolicy(QSizePolicy.Policy.Expanding,
                                QSizePolicy.Policy.Expanding)
        self.view.setMinimumHeight(240)
        self.view.setStyleSheet("background: #000;")
        layout.addWidget(self.view, 1)

        form = QFormLayout()
        form.setSpacing(6)

        self.source_combo = QComboBox()
        self.source_combo.addItems([SOURCE_DEVICE, SOURCE_RTSP])
        self.source_combo.currentTextChanged.connect(self._source_changed)
        form.addRow("Source", self.source_combo)

        self.device_combo = QComboBox()
        self.device_row = form.rowCount()
        form.addRow("Video device", self.device_combo)

        # The URL, the transport it should use, and a button to remember
        # it - a camera's address is typed once and wanted for ever.
        url_row = QHBoxLayout()
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("rtsp://192.168.1.10:554/cam")
        self.url_edit.textChanged.connect(self._refresh_start)
        url_row.addWidget(self.url_edit, 1)
        self.transport_combo = QComboBox()
        for label, value in TRANSPORTS:
            self.transport_combo.addItem(label, value)
        self.transport_combo.setToolTip(
            "How the video is carried. UDP is lower latency but tears the "
            "picture when packets go missing; TCP is steadier and is the "
            "better choice over anything but a clean local network.")
        url_row.addWidget(self.transport_combo)
        self.save_btn = QPushButton("Save")
        self.save_btn.setToolTip("Remember this address and transport.")
        self.save_btn.clicked.connect(self._save_url)
        url_row.addWidget(self.save_btn)
        self.url_widget = QWidget()
        self.url_widget.setLayout(url_row)
        url_row.setContentsMargins(0, 0, 0, 0)
        form.addRow("RTSP URL", self.url_widget)

        self.res_combo = QComboBox()
        form.addRow("Resolution", self.res_combo)
        self.fps_combo = QComboBox()
        form.addRow("Frame rate", self.fps_combo)

        self.buffer_spin = QSpinBox()
        self.buffer_spin.setRange(0, 30)
        self.buffer_spin.setToolTip(
            "Hold this many frames back before showing anything, so a "
            "stream that arrives in bursts plays evenly. Costs exactly "
            "this much delay, which is why it starts at none.")
        form.addRow("Smoothing buffer (frames)", self.buffer_spin)
        layout.addLayout(form)

        self.mirror_box = QCheckBox("Mirror horizontally")
        self.mirror_box.setToolTip(
            "Flip the picture left to right. For a camera pointed back at "
            "you, or one mounted mirrored.")
        self.mirror_box.toggled.connect(self._mirror_changed)
        layout.addWidget(self.mirror_box)

        self.accel_box = QCheckBox("Disable hardware acceleration")
        self.accel_box.toggled.connect(self._accel_changed)
        layout.addWidget(self.accel_box)

        accel_note = QLabel(
            "Forces the picture to be decoded in software. Only needed if "
            "it is broken or unstable with hardware acceleration.")
        accel_note.setWordWrap(True)
        accel_note.setStyleSheet("font-size: 11px; color: #8a8a8a;")
        layout.addWidget(accel_note)

        self.res_combo.addItem(AUTO, None)
        for label, size in SIZES:
            self.res_combo.addItem(label, size)
        self.fps_combo.addItem(AUTO, None)
        for r in RATES:
            self.fps_combo.addItem("%d fps" % r, r)

        buttons = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh list")
        self.refresh_btn.setToolTip(
            "Look for devices again. Needed after plugging in a capture "
            "card, or after starting a virtual camera such as OBS.")
        self.refresh_btn.clicked.connect(self.reload_devices)
        buttons.addWidget(self.refresh_btn)
        self.float_btn = QPushButton("Floating window")
        self.float_btn.setToolTip(
            "Lay the picture over the map, so the map and the view are in "
            "one glance. Drag it by its body, size it by the corner.")
        self.float_btn.clicked.connect(self._toggle_floating)
        self.float_btn.setEnabled(float_over is not None)
        buttons.addWidget(self.float_btn)
        buttons.addStretch(1)
        self.start_btn = QPushButton("Start")
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(self._toggle)
        buttons.addWidget(self.start_btn)
        layout.addLayout(buttons)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet("font-size: 11px; color: #aaa;")
        layout.addWidget(self.status)

        self._restore()
        self.reload_devices()
        self._source_changed(self.source_combo.currentText())

    # ---- settings --------------------------------------------------------

    def _restore(self):
        s = load_settings()
        self.url_edit.setText(s.get(SETTING_URL, "") or "")
        want = s.get(SETTING_TRANSPORT)
        idx = self.transport_combo.findData(want)
        if idx >= 0:
            self.transport_combo.setCurrentIndex(idx)
        self.buffer_spin.setValue(int(s.get(SETTING_BUFFER, 0) or 0))
        # Blocked so restoring a saved state does not count as the user
        # toggling it, which would write it straight back and, for the
        # acceleration box, restart a stream that has not begun.
        for box, key in ((self.mirror_box, SETTING_MIRROR),
                         (self.accel_box, SETTING_NOACCEL)):
            box.blockSignals(True)
            box.setChecked(bool(s.get(key, False)))
            box.blockSignals(False)

    def _mirror_changed(self, on):
        """Takes effect on the picture already playing."""
        save_setting(SETTING_MIRROR, bool(on))
        if self._reader is not None:
            self._reader.set_mirror(on)

    def _accel_changed(self, on):
        """Reopen, because this is decided when the stream is opened."""
        save_setting(SETTING_NOACCEL, bool(on))
        if self._reader is not None:
            self.start()        # start() stops the current one first

    def _save_url(self):
        save_setting(SETTING_URL, self.url_edit.text().strip())
        save_setting(SETTING_TRANSPORT, self.transport_combo.currentData())
        save_setting(SETTING_BUFFER, self.buffer_spin.value())
        self._say("Address remembered.")

    # ---- source ----------------------------------------------------------

    def _is_rtsp(self):
        return self.source_combo.currentText() == SOURCE_RTSP

    def _source_changed(self, _text=None):
        """Show only the controls that apply to the chosen source."""
        rtsp = self._is_rtsp()
        form = self.layout().itemAt(1).layout()
        for widget, hidden in ((self.device_combo, rtsp),
                               (self.url_widget, not rtsp),
                               (self.res_combo, rtsp),
                               (self.fps_combo, rtsp)):
            widget.setVisible(not hidden)
            label = form.labelForField(widget)
            if label is not None:
                label.setVisible(not hidden)
        # Resolution and frame rate belong to the device; a network camera
        # sends what it sends, and asking OpenCV to change it does nothing.
        self.refresh_btn.setVisible(not rtsp)
        self._refresh_start()

    def _refresh_start(self, _text=None):
        """Start needs something to open; Stop, only something playing."""
        self.start_btn.setEnabled(
            self._reader is not None
            or (bool(self.url_edit.text().strip()) if self._is_rtsp()
                else self.device_combo.isEnabled()))

    # ---- devices ---------------------------------------------------------

    def reload_devices(self):
        """Rebuild the list, keeping the current pick if it is still there."""
        was = self.device_combo.currentText()
        self._names = list_devices()
        self.device_combo.clear()

        if not self._names:
            if not self._is_rtsp():
                self._stop()
            self.device_combo.addItem("No video devices found")
            self.device_combo.setEnabled(False)
            if not self._is_rtsp():
                self.start_btn.setEnabled(False)
                self._say("Nothing to show. Plug in a camera or capture "
                          "card, or start a virtual camera, then press "
                          "Refresh list.")
            return

        for i, name in enumerate(self._names):
            self.device_combo.addItem(name, i)
        self.device_combo.setEnabled(True)
        if not self._is_rtsp():
            self.start_btn.setEnabled(True)
        if was in self._names:
            self.device_combo.setCurrentIndex(self._names.index(was))
        elif self._reader is not None and not self._is_rtsp():
            self._stop()
            self._say("The device that was playing has gone.")

    # ---- playing ---------------------------------------------------------

    def _toggle(self):
        if self._reader is not None:
            self._stop()
            self._say("Stopped.")
        else:
            self.start()

    def start(self):
        """Open the selected source and show it."""
        self._stop()
        if self._is_rtsp():
            url = self.url_edit.text().strip()
            if not url:
                return
            reader = _Reader(url, transport=self.transport_combo.currentData(),
                             smoothing=self.buffer_spin.value(),
                             mirror=self.mirror_box.isChecked(),
                             no_accel=self.accel_box.isChecked(), parent=self)
            what = url
        else:
            index = self.device_combo.currentData()
            if index is None:
                return
            if not self._may_use_camera():
                return
            reader = _Reader(index, size=self.res_combo.currentData(),
                             fps=self.fps_combo.currentData(),
                             smoothing=self.buffer_spin.value(),
                             mirror=self.mirror_box.isChecked(),
                             no_accel=self.accel_box.isChecked(), parent=self)
            what = self.device_combo.currentText()
        reader.frame_ready.connect(self._show_frame)
        reader.failed.connect(self._failed)
        reader.opened.connect(self._opened)
        self._reader = reader
        self._frames = 0
        self._since = time.monotonic()
        self._last_frame, self._stalled = None, False
        reader.start()
        self.start_btn.setText("Stop")
        self._say("Opening %s ..." % what)

    def _may_use_camera(self):
        """Whether a camera may be opened, asking macOS if it has not been
        asked before.

        False means do not open one now: either the user has refused, or
        the question has just been put and the answer will arrive later -
        in which case this starts again by itself once it has, so there is
        nothing for the user to press twice.

        This has to happen here rather than where the device is opened,
        because the request only works from the main thread and the device
        is opened on a worker. See _Reader._open.
        """
        from PySide6.QtCore import Qt
        status = camera_permission()
        if status is None or status == Qt.PermissionStatus.Granted:
            return True                 # not macOS, or already allowed
        if status == Qt.PermissionStatus.Denied:
            self._say("macOS is not allowing MavGCS to use the camera. "
                      "System Settings -> Privacy & Security -> Camera.")
            return False

        # Never asked. Put the question, and start when it is answered.
        self._say("Waiting for you to allow MavGCS to use the camera ...")
        request_camera_permission(self, self._camera_permission_answered)
        return False

    def _camera_permission_answered(self, permission):
        """macOS has an answer. Start if it was yes."""
        from PySide6.QtCore import Qt
        if permission.status() == Qt.PermissionStatus.Granted:
            self.start()
        else:
            self._say("Camera access was refused. System Settings -> "
                      "Privacy & Security -> Camera.")

    def _opened(self, w, h):
        what = (self.url_edit.text().strip() if self._is_rtsp()
                else self.device_combo.currentText())
        asked = self.res_combo.currentText()
        got = "%d x %d" % (w, h)
        # Say both only when they differ: a device that quietly ignored
        # the request should not look as though it honoured it.
        if self._is_rtsp() or asked in (AUTO, got):
            where = got
        else:
            where = "%s (asked for %s)" % (got, asked)
        self._say("%s at %s" % (what, where))

    def _toggle_floating(self):
        """Put the picture over the map, or take it away again."""
        if self._float_over is None:
            return
        if self._floating is not None and self._floating.isVisible():
            self._floating.hide()
            self.float_btn.setText("Floating window")
            return
        if self._floating is None:
            self._floating = FloatingVideo(self._float_over)
            self._floating.closed.connect(self._floating_closed)
            # Bottom left of the map, clear of the instrument column on
            # the right and the panels along the top.
            parent = self._float_over
            self._floating.move(16, max(0, parent.height()
                                        - self._floating.height() - 40))
        self._floating.show()
        self._floating.raise_()
        self.float_btn.setText("Hide floating")

    def _floating_closed(self):
        """The panel's own X was pressed."""
        self.float_btn.setText("Floating window")
        if not self.isVisible():
            # This window was closed earlier and the panel was the only
            # thing showing the picture. With it gone, nothing is, so
            # release the device rather than capture into nowhere.
            self._stop()

    # A network camera that stops sending raises no error for half a minute:
    # the last picture stood there under "26 fps".
    STALLED_S = 5.0

    def _watch_picture(self):
        """Once a second: say so when the picture has stopped."""
        if self._reader is None or self._last_frame is None:
            return
        still = time.monotonic() - self._last_frame
        if still < self.STALLED_S:
            return
        self._stalled = True
        self._say("%s  -  no picture for %.0f s"
                  % (self.status.text().split("  -  ")[0], still))
        if self._floating is not None:
            self._floating.set_stalled(still)

    def _show_frame(self, image):
        self._last_frame = time.monotonic()
        if self._stalled:
            # Moving again, with its rate counted from here.
            self._stalled = False
            self._say(self.status.text().split("  -  ")[0])
            if self._floating is not None:
                self._floating.set_stalled(0.0)
            self._frames, self._since = 0, self._last_frame
        self._frames += 1
        if self._floating is not None and self._floating.isVisible():
            self._floating.show_frame(image)
        self.view.setPixmap(QPixmap.fromImage(image).scaled(
            self.view.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        now = time.monotonic()
        if now - self._since >= 2.0:
            rate = self._frames / (now - self._since)
            text = self.status.text().split("  -  ")[0]
            self._say("%s  -  %.0f fps" % (text, rate))
            self._frames = 0
            self._since = now

    def _failed(self, message):
        self._stop()
        self._say(message)

    def _stop(self):
        reader, self._reader = self._reader, None
        if reader is not None:
            # Disconnect before stopping. Frames already queued for the
            # GUI thread are still delivered after stop() returns, and one
            # arriving late would repaint a picture we have just cleared -
            # leaving a frozen frame that looks live.
            for signal in (reader.frame_ready, reader.failed, reader.opened):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
            reader.stop()
            # An RTSP open that is still timing out can take a while to
            # notice. Give it a moment, then let it finish on its own
            # rather than blocking the interface waiting for it.
            if not reader.wait(1500):
                reader.finished.connect(reader.deleteLater)
                # Remembered until then: see shutdown.
                self._leaving = [r for r in self._leaving if _running(r)]
                self._leaving.append(reader)
            else:
                reader.deleteLater()
        if self._floating is not None:
            self._floating.clear()
        self.start_btn.setText("Start")
        self._refresh_start()

    def _say(self, text):
        self.status.setText(text)

    # ---- shutdown --------------------------------------------------------

    def shutdown(self):
        """Stop capture for good, without relying on the event loop.

        _stop() is the ordinary path and is allowed to give up on a
        reader that is slow to notice, handing it to the event loop to
        clean up later. That is right while the program is running and
        wrong while it is ending: the queue will not be serviced again,
        and Qt destroying a QThread that is still running aborts the
        process on the way out - which it did, every time, if the picture
        had been sent to the floating panel and this window then closed.

        So this one hands nothing to the event loop. It waits, and if
        waiting does not work it terminates: the same shape main.py
        already uses for the update checker, and for the same reason. A
        healthy reader sits between frames and is gone in well under the
        budget; one stuck inside FFmpeg was never going to answer, and
        waiting longer only lengthens the pause before the program ends.
        """
        reader, self._reader = self._reader, None
        if reader is not None:
            for signal in (reader.frame_ready, reader.failed, reader.opened):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
            reader.stop()
            if not reader.wait(1000):
                reader.terminate()
                reader.wait(500)
        # And those _stop() gave up on, which have had their moment.
        leaving, self._leaving = self._leaving, []
        for reader in leaving:
            if _running(reader):
                reader.terminate()
                reader.wait(500)
        floating, self._floating = self._floating, None
        if floating is not None:
            floating.close()

    # ---- window ----------------------------------------------------------

    def closeEvent(self, event: QCloseEvent):
        """Close the window, but not the picture if it is floating.

        Someone who has put the view over the map wants the map, and this
        window is then just the controls that got them there - closing it
        should tidy it away, not stop the video. Capture carries on for
        the floating panel and stops when nothing is showing it any more,
        which is either this closing with no panel up, or the panel's own
        X being pressed afterwards.
        """
        if self._floating is not None and self._floating.isVisible():
            super().closeEvent(event)
            return
        self._stop()
        if self._floating is not None:
            self._floating.deleteLater()
            self._floating = None
        super().closeEvent(event)
