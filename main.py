# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Derin Hakan Karakurt
#
# Portions derived from Kite Ground Control, Copyright (C) 2026 Marc Hoffmann
# (b14ckyy), https://github.com/b14ckyy/Kite-GC - the sensor status row,
# ported to Python and modified, 2026-08/09.

"""
MavGCS - main entry point.

Usage - SITL (default, for testing without hardware):
    python main.py                          # udpin:0.0.0.0:14550
                                             # matches ArduPilot sim_vehicle.py's
                                             # default telemetry output port

Usage - real ELRS module later (just swap the connection string):
    python main.py udpout:192.168.4.1:14550 # your ELRS module's WiFi AP + mavlink port
    python main.py udpin:0.0.0.0:14550      # if your module instead connects TO you
    python main.py tcp:192.168.1.50:5760
    python main.py com3:57600               # Windows serial telemetry radio
    python main.py /dev/ttyUSB0:57600       # Linux serial telemetry radio
    python main.py /dev/cu.usbserial-10:57600   # Mac serial telemetry radio
                                             # ls /dev/cu.* to find the name;
                                             # cu.* and not tty.*, which waits
                                             # for a carrier a radio never raises

Nothing else in this app changes when you switch from SITL to the real
vehicle - same parsing, same widgets. Only this one string differs.
"""

# This is MavGCS V1.15.0 - a flight summary when the vehicle disarms:
# time, distance, speeds, altitudes and battery use for the flight just
# flown. See CHANGELOG.md.
APP_VERSION = "V3.0.0"

# Whether to ask Windows for the discrete graphics card. Absent means
# never chosen, which counts as yes: this is on unless it is turned off.
# Only the Settings checkbox writes it.
GPU_CHOICE_SETTING = "gpu_preference_enabled"
# One restart, ever, to get off the integrated chip on the first launch
# after the preference is written. Set before restarting and cleared only
# once the program is actually running on the discrete card, so a machine
# that will not move is asked exactly once and then left alone.
GPU_RESTART_SETTING = "gpu_restart_attempted"
# Self-clearing: set when restarting, read and cleared by the launch that
# follows, purely so the window vanishing and coming back has an
# explanation rather than being alarming.
GPU_RESTART_NOTICE_SETTING = "gpu_restart_notice"
# Set when a restart did not help. Read at the top of this file, before
# Qt, to turn on CPU rasterisation on a machine Windows will not move.
GPU_ON_INTEGRATED_SETTING = "gpu_runs_on_integrated"

import sys
import os

# See the note in mavlink_link.py: this must be set before
# pymavlink is imported anywhere in the process.
os.environ.setdefault("MAVLINK20", "1")

# ----------------------------------------------------------------------
# The left-hand column's geometry, which is not the same on both
# platforms and must not be.
#
# Windows is the released platform and its layout is the one that shipped
# in V2.1.7, tested and known good, so it keeps every value it had. macOS
# needed its own: the same panels render around 160px shorter there, which
# left the column with slack Windows does not have, and the values that
# make a Mac look right make Windows worse than wrong. Rendered at
# 1536x816 - a maximised window on Windows - the macOS values pushed the
# column's content from 662px to 976px against a 796px viewport, so the
# scroll area activated for the first time and the data panel landed
# entirely below the fold. Airspeed, altitude, satellites and battery
# behind a scrollbar is not a cosmetic regression on a ground station.
#
# So: read this block as two layouts that happen to share one column of
# code, not as one layout with exceptions. Anything added here needs a
# value for both sides, and the Windows side's value is whatever it did
# before the question was asked.
MACOS = sys.platform == "darwin"

if MACOS:
    # Height of every button down the column - all twenty of them, across
    # four panels - because a column of controls at four different heights
    # reads as four different kinds of thing. Eight button rows answer to
    # it (two in Arm/Disarm, one in Preflight Calibration, four in Flight
    # Mode, one in Guided Control), and the column has a fixed amount of
    # height, so a pixel here costs eight. It is the column's one free
    # variable: 33 is what makes every other rule below come out exactly,
    # and 34 overflows by 6px.
    CONTROL_BUTTON_H = 33
    # Gap between those buttons, across and down. 4 against a 20px button
    # was a deliberate hairline; against a 33px one it reads as no gap and
    # the grid becomes a slab.
    CONTROL_BUTTON_GAP = 8
    # Gap between the seven sections of the column, and the only thing
    # that sets them - there is no stretch in the macOS column to open a
    # gap of its own.
    SECTION_GAP = 8
    # Inside the information section, which is one section of two rows.
    # Smaller than SECTION_GAP: those rows belong to each other.
    INFO_ROW_GAP = 4
    # Padding inside a panel, above and below its buttons. The QGroupBox
    # styling adds its own 6px margin and 4px padding on top, so 10 here
    # reserved 21px above the first button against 7 below it - most of
    # the height of a single-row panel like Guided Control.
    # The padding inside every panel in this window, left side and right.
    #
    # There were four different ones: the left column at 2, Connection at
    # (4,10,4,4), Multi-Waypoint at whatever Qt's style defaulted to, and
    # Messages and Systems at (6,10,6,6). Next to each other that reads as
    # carelessness rather than as four decisions - the Preflight frame was
    # a hair off its button where the Systems frame stood well clear of
    # its indicators.
    #
    # The 10px tops were for a title that used to hang into the frame.
    # GROUPBOX_TITLE lifts it clear, so the space it needed is gone and
    # one number does for every edge.
    PANEL_MARGINS = (6, 6, 6, 6)
    # Blank rows between the four groups of readings in the data panel,
    # which is what sets that panel's height. 12 gives it 169px where the
    # bare rows come to 133.
    #
    # It is also what takes height off the HUD, without the HUD being
    # mentioned: the HUD carries this column's stretch, so it is whatever
    # the panels above and below leave over, and every pixel the data
    # panel gains is one the HUD loses. At a 1000px window that is 345
    # against 133 becoming 309 against 169.
    TELEMETRY_GROUP_GAP = 12
    # None, as on Windows: the HUD carries the column's stretch factor
    # and absorbs whatever the panels above leave over.
    #
    # It was pinned at 484, which put the top edge of the HUD exactly on
    # the window's vertical middle - and pinned the whole block to one
    # height at every window size, so the column needed 978px whatever
    # window it was given. The data panel then ended at y=982 on a 775px
    # window as readily as on a 1000px one: off the bottom of the screen,
    # behind a scroll bar. That is the same fault that was just taken out
    # of the Windows column, and it was in this one, unnoticed because
    # this machine's screen happens to be exactly tall enough.
    #
    # Stretching costs the guarantee and keeps the result: measured at
    # WINDOW_H the top edge lands on 498 against a middle of 500. Two
    # pixels, and it is now a consequence of where the panels above end
    # rather than something enforced - so it holds at this window height
    # and drifts at others, which is the honest trade for a column that
    # cannot hide the flight readings.
    HUD_BLOCK_H = None
    # How far the HUD may be squeezed before the column gives up and
    # scrolls. 175 is what it has always asked for and what Windows still
    # gets.
    #
    # 84, and it is not free of the line above. This column's floor is
    # exactly 755px, which is the viewport a 13-inch MacBook Air with its
    # Dock showing leaves, and it had no slack at all: the data panel's
    # height counts against that floor, so giving it 36px took 36px from
    # somewhere. It comes from here, because the alternatives were the
    # button height and the section gaps, and both of those are visible
    # at every window size where this is visible only at the smallest.
    #
    # So the HUD is 84px rather than 120px on a screen short enough to be
    # at the floor, and 309px at WINDOW_H.
    HUD_MIN_H = 84
    # The fixed-width family for the readouts that are meant to line up:
    # the link statistics, which are rewritten every tick, and the message
    # log, where timestamps sit in a column.
    #
    # Not Consolas, which is what Windows asks for and has. A Mac does not
    # have it, and the rest of that declaration does not save it: measured,
    # "Consolas, monospace" resolves on this machine to .AppleSystemUIFont,
    # which is proportional. The generic monospace never gets a look in, so
    # the one property those two readouts are styled for was the one they
    # were not getting, and digits changing width made the numbers jitter
    # sideways as they updated. Qt says so on every launch - "Replace uses
    # of missing font family Consolas" - and spends about 200ms of startup
    # populating alias tables looking for it.
    #
    # Menlo rather than SF Mono: Menlo has shipped on every Mac since 10.6,
    # where SF Mono is not reliably available to applications outside Xcode
    # and Terminal. Consolas is left out of the list rather than kept in
    # front of it, because naming it is what triggers the lookup and it can
    # never match here.
    MONO_FAMILY = "Menlo, monospace"
    # Height of the eight indicator cells in the Systems panel - GYRO,
    # ACC, MAG, BARO, GPS, RNGFND, PITOT, EKF. 30px, half again the 20px
    # a 10px font and 3px of padding come to.
    #
    # Set as a minimum on each cell rather than by widening the padding
    # in SensorHealthPanel.BASE, for two reasons. BASE is shared by all
    # five state styles, and is a literal Windows reads too. And those
    # styles are swapped wholesale as a sensor changes state - absent,
    # off, ok, warn, failed - so a height written into one of them would
    # have to be written into all five and kept in step, where a minimum
    # survives any amount of restyling.
    SENSOR_CELL_H = 30
    # 1000 rather than 920. At 920 the panels above the HUD finish 71px
    # below the middle and the only way to pull them up was to take the
    # buttons back to the strips they started as. It is also as tall as a
    # 1792x1120 Retina display allows once the menu bar and Dock have
    # taken theirs.
    WINDOW_H = 1000
else:
    # Windows, as released. None means the height is never set at all, so
    # the platform's own button metrics decide it - which is what V2.1.7
    # shipped and what its column was laid out around.
    CONTROL_BUTTON_H = None
    CONTROL_BUTTON_GAP = 4
    SECTION_GAP = 4
    INFO_ROW_GAP = 4
    # None: each panel keeps the margins it shipped with, which are
    # passed at its own call site, and the two that never set any keep
    # whatever the Windows style gives them.
    PANEL_MARGINS = None
    # 0 means no blank rows at all, and the data panel keeps the two-row
    # stride it had.
    TELEMETRY_GROUP_GAP = 0
    # None means the HUD is not pinned but carries the column's stretch
    # factor, absorbing whatever the panels above it leave over. That is
    # the mechanism the Windows column is built on: it is what kept the
    # content exactly viewport-height and the scroll bar out of sight.
    HUD_BLOCK_H = None
    HUD_MIN_H = 175
    # Exactly what V2.1.7 declares, character for character.
    MONO_FAMILY = "Consolas, monospace"
    # None means the height is never set, so the cells are whatever their
    # padding and font make them - which is what V2.1.7 shows.
    SENSOR_CELL_H = None
    WINDOW_H = 920

# Why every button in the macOS column is given a background of its own.
#
# macOS draws a plain QPushButton as native artwork of a fixed height and
# centres it in whatever space the widget has. Ask for a 33px button and
# you get a 24px one with four and a half pixels of dead space above and
# below it - measured, at 2x: the drawn pixels of a plain button ran from
# row 9 to row 56 of 66, where a coloured one ran 1 to 65. The artwork
# cannot be stretched; macOS offers buttons in a few fixed sizes and that
# is all.
#
# A button whose style sheet sets a background is not drawn as artwork at
# all, it is drawn as a box, and a box fills its widget. That is the whole
# of the bug the Flight Mode panel showed: every button in it was exactly
# CONTROL_BUTTON_H tall, but the coloured ones filled that height and the
# plain ones did not, so the active mode looked taller than its
# neighbours.
#
# The colours are taken from the palette rather than written in, because
# this application sets no theme of its own - it follows the system's, in
# light mode and dark, and hard-coded greys would follow neither.
#
# Windows is deliberately left with its own drawing: the Windows style
# already paints a button across the full height of its widget, so there
# is nothing there to fix and no reason to change how it looks.
# Lift every section title clear of the frame it labels.
#
# A QGroupBox title is drawn in the margin above the frame, and both
# stylesheets that set one ask for "margin-top: 6px". The title is 12px
# tall at 10px bold, so it does not fit in six and overflows downward
# onto the frame's own top edge - the border is drawn with a gap punched
# either side of the text and the text sits in the line. It reads as a
# label stuck through the box rather than a name given to it.
#
# 14px is the title's own height and two to spare, so the whole of it
# clears the frame and the border runs unbroken underneath.
#
# Appended to those stylesheets rather than written into them: both are
# literals Windows reads, where this is empty and the 6px stands.
GROUPBOX_TITLE = ("""
            QGroupBox { margin-top: 18px; padding-top: 0px; }
            QGroupBox::title {
                subcontrol-origin: margin; subcontrol-position: top left;
                left: 6px; padding: 4px 2px 0 2px;
            }
""" if MACOS else "")

BUTTON_FILL = ("""
            QPushButton {
                background-color: palette(button);
                color: palette(button-text);
                border: 1px solid palette(mid);
                border-radius: 4px;
            }
            QPushButton:hover    { background-color: palette(midlight); }
            QPushButton:pressed  { background-color: palette(mid); }
            QPushButton:disabled { color: palette(mid); }
""" if MACOS else "")
# ----------------------------------------------------------------------



# A machine with only integrated graphics has no discrete card for the
# GPU preference to switch to, and still hits the WebEngine compositor
# fault after twenty minutes to an hour. Rasterising on the CPU keeps
# ANGLE's input layout cache from overflowing - two 70-minute runs on the
# Intel Iris, zero overflows, no change in frame rate - while compositing
# stays on the GPU, so it is not --disable-gpu and does not bring that
# flag's jitter. Chromium reads this variable when WebEngine starts, so it
# has to be decided here, before anything from Qt is imported. Dual-GPU
# machines are left exactly as they were. See gpu_preference.
import gpu_preference
from app_paths import load_settings as _settings_before_qt

# ...or when this machine owns a discrete card but was seen rendering on
# the integrated one anyway, and a restart did not move it. Windows does
# not always honour the preference - an OEM switching utility or a policy
# can override it - and such a machine would otherwise get no protection
# at all, because the check above only asks what hardware exists. See
# _maybe_restart_for_discrete_gpu, which is what writes this.
CPU_RASTERISATION = (
    gpu_preference.integrated_only()
    or _settings_before_qt().get("gpu_runs_on_integrated") is True)
if CPU_RASTERISATION:
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
        os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        + " --disable-gpu-rasterization").strip()

import math
import html
import itertools
import json
import re
import struct
import time
import traceback
import weakref
from collections import deque
from datetime import datetime
from functools import partial
from pathlib import Path
from PySide6.QtCore import (Signal, QCoreApplication, QEvent, QProcess,
                            QTimer, Qt)
from PySide6.QtGui import (QIcon, QImage, QPainter, QPixmap, QPen, QColor,
                           QDesktopServices, QValidator)
from PySide6.QtCore import (QBuffer, QByteArray, QIODevice, QPoint, QPointF,
                            QSize, QUrl, QStandardPaths)
from PySide6.QtGui import QRegion
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QLabel, QGridLayout, QFrame, QInputDialog,
    QPushButton, QGroupBox, QCheckBox, QMessageBox, QProgressBar,
    QScrollArea, QPlainTextEdit, QComboBox, QLineEdit, QStackedWidget,
    QSizePolicy,
    QDialog, QFormLayout, QDoubleSpinBox, QDialogButtonBox, QMenu,
    QFileDialog, QRadioButton, QButtonGroup, QStyle, QStyleOptionButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
)

from pymavlink import mavutil     # for the SYS_STATUS sensor bit names
from mavlink_link import (MavlinkLink, PLANE_MODES, no_position,
                          same_param_value)
import multilink
from artificial_horizon import ArtificialHorizon, opens_wider
from map_view import MapView
import terrain_provider
from terrain_provider import (TerrainRadarWorker, WaypointTerrainWorker,
                              PointElevationWorker)
from adsb_provider import AdsbWorker
from ai_helper import Helper, HelperWindow, ScreenData
from claude_online import Claude
from conditions import repeats
from conditions_windows import Voice
from dark_theme import always_dark
from tile_cache import TileCacheServer
from fpv_view import FpvView
from app_paths import (data_dir, is_frozen, load_settings,
                       resource_path, save_setting)
import gpu_preference
from update_check import UpdateChecker, UpdateDownloader, RELEASES_PAGE
from track_export import write_track


class _TappableLabel(QLabel):
    """A QLabel that says when it was pressed.

    QLabel has no clicked signal of its own, and the alternative - an
    event filter on the panel - puts the handling a long way from the
    widget it belongs to.
    """

    clicked = Signal()

    def mouseReleaseEvent(self, event):
        # On release rather than press, so a press that wanders off the
        # label before letting go does nothing, which is what every other
        # button on the screen does.
        if (event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class TelemetryPanel(QFrame):
    """4x4 dashboard grid: small label above a large value, all white
    text. Values are updated by key name, same pattern as before."""

    # Row-major order, 4 columns - matches the requested layout exactly.
    # Tapping either speed switches both, because comparing them is the
    # whole point of having them side by side - one in m/s against one in
    # kph would be a trap rather than a choice. Vertical speed is left
    # alone: a climb rate is quoted in m/s or feet per minute, never kph.
    SPEED_KEYS = ("airspeed", "groundspeed")
    SPEED_NAMES = {"airspeed": "AirSpeed", "groundspeed": "GroundSpeed"}
    SPEED_UNIT_SETTING = "speed_unit_kph"
    MPS_TO_KPH = 3.6

    # Blank rows between the four groups of readings, in pixels. This is
    # what sets the panel's overall height, and the HUD above it is sized
    # as a multiple of that height, so the two grow together.
    #
    # It buys the height here rather than by widening setVerticalSpacing
    # below, which would also push each caption away from its own number.
    # The two halves of a cell read as one thing and are spaced by 1px on
    # purpose; the air belongs between the rows, not inside them.
    GROUP_GAP = TELEMETRY_GROUP_GAP

    FIELDS = [
        ("airspeed", "AirSpeed (m/s)"),
        ("groundspeed", "GroundSpeed (m/s)"),
        ("vspeed_mps", "Vertical Speed (m/s)"),
        ("altitude", "Altitude (m)"),
        ("rangefinder_m", "Rangefinder (m)"),
        ("dist_home", "Dist to Home (m)"),
        ("wp_dist", "Dist to WP (m)"),
        ("sat_count", "Sat Count"),
        ("roll_deg", "Roll (deg)"),
        ("pitch_deg", "Pitch (deg)"),
        ("yaw_deg", "Yaw (deg)"),
        ("gps_hdop", "Gps HDOP"),
        ("wind_dir_deg", "Wind Direction (deg)"),
        ("wind_speed_mps", "Wind Velocity (kph)"),
        ("qnh", "QNH"),
        ("terrain_gl", "Terrain Alt (m)"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.StyledPanel)
        self.setStyleSheet("background-color: #202225;")
        grid = QGridLayout(self)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(1)
        grid.setContentsMargins(8, 6, 8, 6)
        self.labels = {}
        # The speeds as the aircraft reported them, in m/s, kept so that
        # switching units can redraw immediately instead of waiting for
        # the next telemetry frame - at 2 Hz on a poor link that wait is
        # long enough to look broken.
        self._speed_mps = {}
        self._speed_names = {}
        self._speed_kph = bool(
            load_settings().get(self.SPEED_UNIT_SETTING, False))
        # Three grid rows per group where there is a gap to insert -
        # caption, value, spacer - and the two the panel always had where
        # there is not. A zero-height spacer row is not the same as no
        # spacer row: it still collects setVerticalSpacing at both its
        # edges, which would move Windows by a few pixels for nothing.
        stride = 3 if self.GROUP_GAP else 2
        for i, (key, text) in enumerate(self.FIELDS):
            row = (i // 4) * stride
            col = i % 4
            speed = key in self.SPEED_KEYS
            name_label = _TappableLabel(text) if speed else QLabel(text)
            name_label.setAlignment(Qt.AlignCenter)
            name_label.setStyleSheet("color: white; font-size: 9px;")
            value_label = _TappableLabel("--") if speed else QLabel("--")
            value_label.setAlignment(Qt.AlignCenter)
            value_label.setStyleSheet("color: white; font-size: 14px; font-weight: bold;")
            grid.addWidget(name_label, row, col)
            grid.addWidget(value_label, row + 1, col)
            self.labels[key] = value_label
            if speed:
                # Both halves of the cell answer, because the caption and
                # the number read as one thing and there is no telling
                # which half a finger lands on.
                self._speed_names[key] = name_label
                for widget in (name_label, value_label):
                    widget.setCursor(Qt.CursorShape.PointingHandCursor)
                    widget.setToolTip("Tap to switch between m/s and kph")
                    widget.clicked.connect(self.toggle_speed_unit)
        if self.GROUP_GAP:
            for spacer_row in (2, 5, 8):
                grid.setRowMinimumHeight(spacer_row, self.GROUP_GAP)
        self._apply_speed_unit()

    def set_speed(self, key, mps):
        """A speed straight from the aircraft, in m/s. The panel converts."""
        self._speed_mps[key] = mps
        self._render_speed(key)

    def _render_speed(self, key):
        label = self.labels.get(key)
        if label is None:
            return
        mps = self._speed_mps.get(key)
        if mps is None:
            label.setText("--")
            return
        value = mps * self.MPS_TO_KPH if self._speed_kph else mps
        label.setText("%.2f" % value)
        if label.styleSheet() != self.NORMAL_STYLE:
            label.setStyleSheet(self.NORMAL_STYLE)

    def toggle_speed_unit(self):
        """Switch both speeds between m/s and kph, and remember it."""
        self._speed_kph = not self._speed_kph
        save_setting(self.SPEED_UNIT_SETTING, self._speed_kph)
        self._apply_speed_unit()

    def _apply_speed_unit(self):
        unit = "kph" if self._speed_kph else "m/s"
        for key in self.SPEED_KEYS:
            name_label = self._speed_names.get(key)
            if name_label is not None:
                name_label.setText("%s (%s)" % (self.SPEED_NAMES[key], unit))
            self._render_speed(key)

    # A reading that did not come from the aircraft. Grey rather than
    # white, so a borrowed number never passes for one the vehicle
    # measured itself.
    BORROWED_STYLE = ("color: #9aa4ad; font-size: 14px; font-weight: bold; "
                      "font-style: italic;")
    NORMAL_STYLE = "color: white; font-size: 14px; font-weight: bold;"

    def set_value(self, key, value, borrowed=False):
        label = self.labels.get(key)
        if label is None:
            return
        label.setText(str(value))
        want = self.BORROWED_STYLE if borrowed else self.NORMAL_STYLE
        if label.styleSheet() != want:
            label.setStyleSheet(want)


def _rate_text(bytes_per_s) -> str:
    """A link rate a pilot can read at a glance.

    In kB/s past a kilobyte, because that is the unit the radios are sold
    in - an ELRS link carries something like 1 to 2 kB/s, and "1.4 kB/s"
    against that is immediately meaningful where "1434 B/s" is not.
    """
    if bytes_per_s >= 1024.0:
        return "%.1f kB/s" % (bytes_per_s / 1024.0)
    return "%.0f B/s" % bytes_per_s


def _hms(seconds) -> str:
    hours, rem = divmod(int(seconds), 3600)
    minutes, secs = divmod(rem, 60)
    return "%02d:%02d:%02d" % (hours, minutes, secs)


def point_in_fence(lat, lon, fence):
    """Is this point inside the polygon? Ray casting, in plain lat/lon.

    Flat geometry rather than great-circle. Over the few kilometres a
    fence spans, the error from ignoring the curvature is far smaller
    than the width of the line the pilot drew with a mouse.

    A fence of fewer than three corners encloses nothing, and everything
    is reported inside it - there is no boundary to be outside of.
    """
    if not fence or len(fence) < 3:
        return True
    inside = False
    n = len(fence)
    j = n - 1
    for i in range(n):
        lat_i, lon_i = fence[i]
        lat_j, lon_j = fence[j]
        if (lat_i > lat) != (lat_j > lat):
            # Longitude where edge i-j crosses this latitude.
            cross = (lon_j - lon_i) * (lat - lat_i) / (lat_j - lat_i) + lon_i
            if lon < cross:
                inside = not inside
        j = i
    return inside


def _turns(a, b, c):
    """Sign of the cross product: which way the corner a-b-c bends."""
    return ((b[1] - a[1]) * (c[0] - a[0])
            - (b[0] - a[0]) * (c[1] - a[1]))


def segments_cross(p1, p2, p3, p4):
    """Do the two segments cross? Endpoints touching counts as crossing.

    Touching counts because a leg that grazes the fence line has reached
    the boundary, and the aircraft has no more room than that.
    """
    d1, d2 = _turns(p3, p4, p1), _turns(p3, p4, p2)
    d3, d4 = _turns(p1, p2, p3), _turns(p1, p2, p4)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        return True
    # Collinear cases: a zero turn means the point lies on the other
    # segment's line, so it counts if it also lies within its span.
    def on(a, b, c):
        return (min(a[0], b[0]) <= c[0] <= max(a[0], b[0])
                and min(a[1], b[1]) <= c[1] <= max(a[1], b[1]))
    return ((d1 == 0 and on(p3, p4, p1)) or (d2 == 0 and on(p3, p4, p2))
            or (d3 == 0 and on(p1, p2, p3)) or (d4 == 0 and on(p1, p2, p4)))


def leg_leaves_fence(a, b, fence):
    """Does the straight leg from a to b go outside the fence?

    Either end being outside is enough. Both ends inside is not enough
    on its own: a fence with a notch in it can be left and re-entered
    between two points that are both comfortably within, so the leg is
    also tested against every edge.
    """
    if not fence or len(fence) < 3:
        return False
    if not point_in_fence(a[0], a[1], fence):
        return True
    if not point_in_fence(b[0], b[1], fence):
        return True
    n = len(fence)
    for i in range(n):
        if segments_cross(a, b, fence[i], fence[(i + 1) % n]):
            return True
    return False


class KeptUp:
    """The best speed kept up for ten seconds, in the last minute."""

    FOR_S = 10.0
    LATELY_S = 60.0

    def __init__(self):
        self._now = []              # (monotonic seconds, m/s)
        self._means = []            # (monotonic seconds, the mean of those)

    def add(self, mps):
        now = time.monotonic()
        while self._means and now - self._means[0][0] > self.LATELY_S:
            self._means.pop(0)
        self._now.append((now, mps))
        if now - self._now[0][0] < self.FOR_S:
            return
        while now - self._now[1][0] >= self.FOR_S:
            self._now.pop(0)
        self._means.append(
            (now, sum(v for _, v in self._now) / len(self._now)))

    def clear(self):
        self._now.clear()
        self._means.clear()

    def best(self):
        return max((v for _, v in self._means), default=0.0)

    def seconds(self):
        """How much of the last minute it knows of."""
        return self._means[-1][0] - self._means[0][0] if self._means else 0.0


class ReturnHomeEstimator:
    """Can the aircraft still reach home on what is left in the pack?

    The naive answer - consumed mAh divided by distance flown, scaled to
    the distance home - is wrong in a way that flatters the aircraft. The
    climb out is in that average, loitering contributes consumption but
    no distance, and neither says anything about the leg home.

    Wind is what actually decides it, and it is the part a pilot is worst
    at eyeballing. Five kilometres downwind, an eighteen metre a second
    cruise and a ten metre a second headwind home is a groundspeed of
    eight: the return takes well over twice as long as the outbound leg
    that felt fine. So the time home is worked out through the wind
    triangle from the wind, the bearing home and the current airspeed,
    including the case where the crosswind alone exceeds the airspeed and
    the track cannot be held at all.

    Cost is then the trailing average current over that time. Average
    rather than instantaneous because a single sample swings with every
    gust and throttle nudge; current rather than consumed-so-far because
    what matters is the rate the aircraft is burning at now.

    What it does NOT account for, and no caller should pretend otherwise:
    the climb back to a safe altitude if the aircraft is low, terrain in
    the way, the circuit and landing at the end, and any change of wind
    on the way. It answers "does the straight line home fit in what is
    left", which is a floor, not a promise.
    """

    # How much recent current draw the average covers. Long enough to
    # ride out gusts and throttle nudges, short enough to follow a real
    # change in how hard the aircraft is working.
    CURRENT_WINDOW_S = 30.0

    # Below this airspeed the wind triangle stops meaning anything, and
    # on the ground airspeed reads near zero anyway.
    MIN_AIRSPEED_MPS = 3.0

    # A groundspeed home at or under this is not progress. Guards the
    # division and the case of being blown backwards.
    MIN_GROUNDSPEED_MPS = 1.0

    # Nearer than this, the question is not worth asking and the bearing
    # home is noise.
    MIN_DISTANCE_M = 50.0

    # Headroom over the estimate before it will say a plain yes. The
    # estimate is a floor - it knows nothing of the climb back up, the
    # circuit, or the wind changing on the way - so an answer with only a
    # little margin should not read as comfortable.
    #
    # Half the trip again, rather than the third it started at: MARGINAL
    # is the useful state, the one that says start thinking about home,
    # and it earns its keep by arriving while there is still something to
    # be done about it. OK on a whisker of margin is the answer nobody
    # needs.
    COMFORT_MARGIN = 0.50

    # Everything feeding the ratio moves: the wind estimate wanders, the
    # airspeed breathes, the current average follows the throttle. Sat on
    # a threshold, that is enough to flip the verdict every second or two,
    # and a warning that blinks is one you learn to ignore.
    #
    # So a worse verdict is sticky. Climbing back out of it needs the
    # ratio to clear the threshold by this much, where falling in needed
    # only to touch it.
    VERDICT_HYSTERESIS = 0.15

    # And a change has to persist before it is shown. Asymmetric on
    # purpose: bad news should arrive at once, good news can wait to be
    # sure of itself.
    WORSEN_HOLD_S = 1.0
    IMPROVE_HOLD_S = 5.0

    # Worst to best, for deciding which of the two holds above applies.
    _SEVERITY = {"no": 0, "marginal": 1, "yes": 2}

    # The wind is only called too strong against the best speed the aircraft
    # has kept up lately (KeptUp). Against the speed of the moment, a slow
    # turn into a gust would have been a NO; and against the whole flight,
    # the climb out at full throttle would have hidden every one. Not in the
    # first half minute: it is still gaining speed.
    KNOWN_FOR_S = 30.0

    # A quadplane hovers in AUTO and in GUIDED too, and says so nowhere: its
    # airspeed is the wind's then, which would read as a wind it cannot beat.
    # In all but these modes it has to be seen to get along, faster than one
    # goes on its rotors, before there is any talk of that.
    WING_MODES = ("MANUAL", "STABILIZE", "TRAINING", "ACRO", "FBWA", "FBWB",
                  "CRUISE", "AUTOTUNE", "LOITER", "CIRCLE", "RTL", "TAKEOFF",
                  "AUTOLAND")
    NO_HOVER_MPS = 8.0

    # MAV_BATTERY_CHARGE_STATE: critical, and emergency.
    BATTERY_CRITICAL = (3, 4)

    def __init__(self):
        self.battery_state = 0      # as the aircraft itself calls it
        self.flying = False
        self.mode = None
        self._airspeeds = KeptUp()
        self._groundspeeds = KeptUp()
        self.capacity_mah = None
        self.reserve_mah = 0.0
        self.consumed_mah = None
        self.dist_home_m = None
        self.home_bearing_deg = None
        self.wind_from_deg = None
        self.wind_speed_mps = None
        self.airspeed_mps = None
        self._samples = []          # (monotonic seconds, amps)
        self._state = None          # the verdict currently being shown
        self._pending = None        # one waiting out its hold
        self._pending_since = 0.0

    # ---------------------------------------------------------- inputs

    def set_limits(self, capacity_mah, low_mah):
        self.capacity_mah = capacity_mah if capacity_mah > 0 else None
        self.reserve_mah = max(0.0, low_mah)

    def set_power(self, amps, consumed_mah):
        self.consumed_mah = consumed_mah
        now = time.monotonic()
        self._samples.append((now, amps))
        cutoff = now - self.CURRENT_WINDOW_S
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.pop(0)

    def set_distance(self, metres):
        self.dist_home_m = metres

    def set_home_bearing(self, deg):
        # -1 is the "too close to say" sentinel the compass arrow uses.
        self.home_bearing_deg = deg if deg >= 0 else None

    def set_wind(self, from_deg, speed_mps):
        self.wind_from_deg = from_deg
        self.wind_speed_mps = speed_mps

    def set_airspeed(self, mps):
        self.airspeed_mps = mps
        if self.flying and not self.hovering():
            self._airspeeds.add(mps)

    def set_groundspeed(self, mps):
        if self.flying and not self.hovering():
            self._groundspeeds.add(mps)

    def set_flying(self, flying):
        """In the air, by the aircraft's own word."""
        self.flying = flying
        if not flying:
            self._airspeeds.clear()
            self._groundspeeds.clear()

    def set_mode(self, mode):
        self.mode = mode
        if self.hovering():
            self._airspeeds.clear()
            self._groundspeeds.clear()

    def hovering(self):
        """On its rotors for certain."""
        return self.mode is not None and self.mode.startswith("Q")

    def set_battery_state(self, state):
        self.battery_state = state

    def reset(self):
        self.__init__()

    # ------------------------------------------------------------ maths

    def average_amps(self):
        if not self._samples:
            return None
        return sum(a for _, a in self._samples) / len(self._samples)

    def groundspeed_home(self):
        """Groundspeed the aircraft would make on the bearing home.

        None when it could not hold that track at all - when the
        crosswind alone matches the airspeed there is no heading that
        flies the course, and no honest number to report.
        """
        return self._groundspeed(self.airspeed_mps, self.home_bearing_deg)

    def too_windy_for(self, bearing_deg):
        """Whether the wind keeps the aircraft from getting anywhere on this
        bearing, at the best speed it has flown lately. False unless it is
        known."""
        best = self._airspeeds.best()
        if (not self.flying or self.hovering() or bearing_deg is None
                or self._airspeeds.seconds() < self.KNOWN_FOR_S
                or best < self.MIN_AIRSPEED_MPS
                or self.wind_from_deg is None or self.wind_speed_mps is None):
            return False
        if (self.mode not in self.WING_MODES
                and self._groundspeeds.best() < self.NO_HOVER_MPS):
            return False
        gs = self._groundspeed(best, bearing_deg)
        return gs is None or gs < self.MIN_GROUNDSPEED_MPS

    def _groundspeed(self, v, bearing_deg):
        if v is None or v < self.MIN_AIRSPEED_MPS:
            return None
        if (bearing_deg is None or self.wind_from_deg is None
                or self.wind_speed_mps is None):
            return v                    # no wind known: still air is the
                                        # best guess available
        delta = math.radians(self.wind_from_deg - bearing_deg)
        head = self.wind_speed_mps * math.cos(delta)
        cross = self.wind_speed_mps * math.sin(delta)
        if abs(cross) >= v:
            return None
        return math.sqrt(v * v - cross * cross) - head

    def needed_mah(self):
        """What the leg home costs, at the present rate of burn."""
        amps = self.average_amps()
        gs = self.groundspeed_home()
        if amps is None or gs is None or gs < self.MIN_GROUNDSPEED_MPS:
            return None
        if self.dist_home_m is None:
            return None
        hours = (self.dist_home_m / gs) / 3600.0
        return amps * hours * 1000.0

    def available_mah(self):
        """What is left above the reserve the aircraft failsafes on."""
        if self.capacity_mah is None or self.consumed_mah is None:
            return None
        return self.capacity_mah - self.consumed_mah - self.reserve_mah

    def verdict(self):
        """(state, needed_mah, available_mah).

        state is 'off' when there is not enough to say anything, else
        'yes', 'marginal' or 'no'.
        """
        if self.dist_home_m is not None and self.dist_home_m < self.MIN_DISTANCE_M:
            # No cost to quote for a leg that is not worth flying, but
            # what is in the pack is still worth showing - it is the same
            # number the box reports everywhere else, and dropping it
            # only here made sitting on the strip look like knowing less
            # than sitting in the hangar.
            return "home", None, self.available_mah()
        need = self.needed_mah()
        have = self.available_mah()
        if (self.dist_home_m is not None
                and self.too_windy_for(self.home_bearing_deg)):
            # It cannot get there at all, whatever is in the pack. This was
            # two dashes, as if nothing were known.
            return self._settle(0.0), None, have
        if need is None or have is None or need <= 0.0:
            # Nothing to judge, so nothing to hold on to either - the next
            # real reading should be believed rather than argued with.
            self._state = self._pending = None
            return "off", need, have
        state = self._settle(have / need)
        if state == "yes" and self.battery_state in self.BATTERY_CRITICAL:
            # Not OK over an aircraft that calls its own battery critical.
            state = "marginal"
        return state, need, have

    def _raw_state(self, ratio):
        """The verdict this ratio calls for, given the one on show.

        The thresholds are not fixed: leaving a worse verdict costs more
        than falling into it, which is what stops the two swapping back
        and forth while the ratio hovers on a line.
        """
        ok = 1.0 + self.COMFORT_MARGIN
        current = self._SEVERITY.get(self._state, -1)
        # Climbing to a better verdict has to clear the line by the
        # hysteresis; staying where you are only has to touch it.
        ok_bar = ok if current >= self._SEVERITY["yes"] else ok + self.VERDICT_HYSTERESIS
        marginal_bar = (1.0 if current >= self._SEVERITY["marginal"]
                        else 1.0 + self.VERDICT_HYSTERESIS)
        if ratio >= ok_bar:
            return "yes"
        if ratio >= marginal_bar:
            return "marginal"
        return "no"

    def _settle(self, ratio):
        """Hold a change briefly before showing it."""
        raw = self._raw_state(ratio)
        if self._state is None:
            # First answer of the flight: say it straight away, there is
            # nothing yet for it to flicker against.
            self._state = raw
            self._pending = None
            return raw
        now = time.monotonic()
        if raw == self._state:
            self._pending = None
            return self._state
        if raw != self._pending:
            self._pending = raw
            self._pending_since = now
            return self._state
        worse = self._SEVERITY[raw] < self._SEVERITY[self._state]
        hold = self.WORSEN_HOLD_S if worse else self.IMPROVE_HOLD_S
        if now - self._pending_since >= hold:
            self._state = raw
            self._pending = None
        return self._state


class FlightStats:
    """Accumulates one flight's numbers, from arming to disarming.

    Totals (time, distance) span the whole armed period. Averages only
    count samples taken while actually airborne - idling on the ground for
    two minutes before takeoff would otherwise drag the average airspeed
    down far enough to be meaningless.
    """

    # What counts as airborne. Deliberately generous: this only decides
    # which samples feed the averages, not what gets reported.
    AIRBORNE_SPEED_MPS = 3.0
    AIRBORNE_ALT_M = 3.0

    # ---- balance, from the pitch integrator -----------------------------
    # ArduPilot's own guidance: a pitch integrator held consistently above
    # centre means the aircraft is carrying up elevator to stay level,
    # which is what nose-heavy looks like; below centre means the reverse.
    #
    # The elevator OUTPUT is read rather than the pitch integrator. Many
    # ArduPilot aircraft fly with SERVO_AUTO_TRIM enabled, which slowly
    # moves the servo trim to absorb whatever the integrator is holding.
    # On those aircraft the integrator settles back to zero while the
    # aircraft is still nose heavy - the offset has simply moved into the
    # trim. The servo output includes the trim, so it stays true either
    # way.
    #
    # That only holds in steady, hands-off, level flight, so a sample is
    # taken nowhere else. Averaging across turns, climbs and manual flying
    # would produce a confident number that means nothing at all - the one
    # outcome worse than saying "not enough evidence".
    BALANCE_MODES = ("CRUISE", "FBWB", "AUTO")
    BALANCE_MAX_ROLL_DEG = 5.0
    BALANCE_MAX_CLIMB_MPS = 0.5
    # The thrust line rarely passes through the centre of gravity, so
    # power changes pitch and the elevator has to answer for it. Only at
    # the cruise power the airframe was trimmed for does the elevator
    # position speak about the balance alone.
    #
    # Measured in SITL cruise: 82% of samples sat within 5 points of
    # TRIM_THROTTLE, and widening the window to 20 only reached 85 - the
    # rest being excursions all the way to the throttle limits, which are
    # exactly the moments worth throwing away. Ten points costs almost
    # nothing here and leaves room for a windier day.
    BALANCE_THROTTLE_TOL = 10.0
    # After a mode change the controller is still settling to its new
    # working point, and says more about the transition than the balance.
    BALANCE_SETTLE_S = 20.0
    # Less steady flight than this is not evidence of anything.
    BALANCE_MIN_SPAN_S = 30.0
    # Only the most recent stretch of level flight is averaged. The
    # centre of gravity is not a constant of the flight - fuel burns off,
    # payload shifts, and on a test rig it is moved deliberately - so
    # averaging everything since takeoff would take longer and longer to
    # notice a change and eventually never notice one at all.
    #
    # Measured from the newest sample rather than from the clock, because
    # sampling only happens in steady cruise: a few circuits in between
    # should not empty the window.
    #
    # 45s rather than 60: the verdict settles a third quicker after the
    # balance shifts, and there is still half again the minimum span to
    # average over. At the measured +-6us of cruise scatter, 45 samples
    # pin the mean to under 1us, so nothing is given away for the speed.
    BALANCE_WINDOW_S = 45.0
    # What matters is an offset held CONSISTENTLY, so consistency is
    # measured rather than just the size of the average. In turbulence the
    # elevator is busy either side of where it is held, and a small offset
    # inside that noise is correctly refused rather than called.
    BALANCE_AGREEMENT = 0.8
    # The integrator is asked first, and answers whenever it is holding
    # elevator. Measured on ArduPlane 4.8 in settled cruise: PIDP.I sat at
    # -11.8 with a spread of 1.3, so its working range is tens of units,
    # not fractions of one. About 45 centidegrees of surface per unit, so
    # a unit is roughly 5us of elevator on a 1000-2000 output.
    # Set from flight on 2026-09-03: 15us of elevator either side of
    # centre, about 1.4 degrees of surface. Both deadbands describe the
    # same physical deflection, using the measured 5us per integrator
    # unit, so neither tier is more eager than the other.
    #
    # This can go lower safely. Noise cannot manufacture a verdict at any
    # deadband, because the agreement test independently requires the
    # offset to sit on one side for 80% of a 30 second window; measured
    # SITL cruise scatter is about +-6us, which over 30 samples leaves
    # the mean good to around 1us.
    BALANCE_I_DEADBAND = 3.0        # ~15us of elevator

    # Second question, asked only when the integrator has gone quiet.
    # SERVO_AUTO_TRIM can shift the elevator centre by about 100us either
    # way and no further, so an imbalance it absorbed COMPLETELY - leaving
    # the integrator at nothing - is bounded by that, and is reported as
    # slight. Anything larger saturates the trim and the remainder goes
    # back into the integrator, where the first question catches it.
    BALANCE_AUTOTRIM_US = 100.0
    BALANCE_ELEV_DEADBAND_US = 15.0

    # The marker is placed by the total elevator being held, in
    # microseconds, WHICHEVER signal chose the words. The words say which
    # signal spoke; the position says how much elevator the aeroplane is
    # actually carrying, so the two cannot contradict each other and the
    # scale runs smoothly from one end to the other.
    #
    # Half deflection falls exactly where SERVO_AUTO_TRIM runs out of
    # authority, so a marker past halfway means the trim is saturated and
    # the controller is making up the rest.
    BALANCE_MARKER_FULL_US = 2 * BALANCE_AUTOTRIM_US
    # Only for placing the marker when the elevator could not be read at
    # all. A unit of PIDP.I is about 45 centidegrees of surface, roughly
    # 5us on a 1000-2000 output.
    BALANCE_US_PER_I = 5.0
    # Below this a report is not worth showing - an arm/disarm on the bench
    # is not a flight.
    MIN_REPORTABLE_S = 30.0

    def __init__(self):
        # Belongs to the aircraft rather than the flight, so it is set
        # here and not in reset(): a new flight must not forget it.
        self.trim_throttle = None
        self.reset()

    def reset(self):
        self.start_time = None
        self.end_time = None
        self.partial = False        # we joined after takeoff
        self.ever_airborne = False
        self._air_samples = 0
        self._ias_sum = 0.0
        self._gs_sum = 0.0
        self.ias_max = 0.0
        self.gs_max = 0.0
        self.alt_max = 0.0          # relative to home
        self.amsl_max = None
        self.dist_home_max = 0.0
        self.climb_max = 0.0
        self.sink_max = 0.0         # most negative climb, stored positive
        self.wind_max = 0.0
        self.volt_start = None
        self.volt_end = None
        self.volt_min = None
        self.mah_start = None
        self.mah_end = None
        self.distance_m = 0.0
        # Seconds of this flight that nobody recorded, because the link was
        # down or silent.
        self.unrecorded_s = 0.0
        # The battery used in such a silence, and what it had used before the
        # one that no newer figure came after yet.
        self._silent_mah = 0.0
        self._mah_before = None
        # On a merged view, what was used over the parts that distance_m
        # covers; less than 0 where that is not known. See _efficiency_text.
        self.recorded_mah = None
        self.suspended = False
        self._last_pos = None
        self._last_pos_at = None
        self._mah_then = None
        # The flown path, for the KMZ export: (unix time, lat, lon, AMSL,
        # altitude above home). Wall-clock rather than monotonic, because
        # Google Earth wants real timestamps to animate against. Bounded
        # only as a guard against something pathological - a two-hour
        # flight at 2Hz is about 14,000 points, a few hundred kilobytes.
        self.track = []
        self._amsl = None
        self.balance_samples = []   # (monotonic time, us off centre, fraction)
        self.integrator_samples = []    # (monotonic time, PIDP.I)
        self._roll_deg = 0.0
        self._climb = 0.0
        self._mode = None
        self._mode_since = None
        self._throttle = None
        self._alt = 0.0
        self._gs = 0.0

    # ---- lifecycle ------------------------------------------------------
    def start(self, partial: bool):
        self.reset()
        self.start_time = time.monotonic()
        self.partial = partial

    def finish(self):
        self.end_time = time.monotonic()
        self._note_silence(self.end_time)

    def suspend(self):
        """The link went while still armed.

        Stop accumulating, but keep everything: the aircraft may well still
        be flying the same sortie, and if it turns out to be the same one we
        do not want to have thrown this away. Whether it IS the same flight
        is not decided here.
        """
        self.end_time = time.monotonic()
        self._note_silence(self.end_time)
        self.suspended = True

    # Beyond this, an earlier segment is not plausibly the same flight and
    # is not offered for merging at all.
    MERGE_WINDOW_S = 30 * 60

    def mergeable_earlier(self, segments):
        """The run of earlier segments that plausibly belong to this flight.

        Walks backwards from this flight: each segment must end before the
        next one starts, separated by a gap short enough to be a dropout
        rather than a separate sortie. A marginal radio link does not fail
        once cleanly - it stutters repeatedly - so this has to chain any
        number of them, not just the most recent.

        Deliberately only a plausibility test, not a verdict. Nothing in the
        protocol distinguishes a dropout from a landing and a relaunch, so
        the software does not decide; it offers, with the numbers on screen.

        Returns oldest first. Empty if this flight never left the ground -
        an arm/disarm on the bench is not the continuation of anything - or
        if this GCS watched the vehicle sitting disarmed before this flight
        began, which is proof that whatever came earlier had already ended.
        That case is an observation rather than a guess, so it is settled
        here rather than being put to the user.
        """
        if not self.ever_airborne or self.start_time is None:
            return []
        if not self.partial:
            # partial is set only when we rejoined an aircraft that was
            # already armed. A flight that began after we saw it disarmed
            # cannot be the continuation of anything.
            return []
        candidates = [
            seg for seg in segments
            if seg.suspended and seg.ever_airborne
            and seg.start_time is not None and seg.end_time is not None
        ]
        chain = []
        next_start = self.start_time
        for seg in sorted(candidates, key=lambda x: x.start_time, reverse=True):
            gap = next_start - seg.end_time
            if not 0 <= gap <= self.MERGE_WINDOW_S:
                break
            chain.append(seg)
            next_start = seg.start_time
        return list(reversed(chain))

    def merged_with(self, earlier_segments):
        """A combined view of earlier segments and this one, oldest first.

        Time spans the first arming to this disarming, gaps included: the
        aircraft really was flying throughout. Distance and the maxima cover
        only what was recorded, so the unrecorded time is reported on its
        own line rather than quietly folded in - and the straight lines
        across the gaps are NOT counted as distance flown, because nobody
        measured those paths.
        """
        parts = list(earlier_segments) + [self]
        first = parts[0]
        m = FlightStats()
        m.start_time = first.start_time
        m.end_time = self.end_time
        m.partial = first.partial
        m.ever_airborne = True
        m.unrecorded_s = max(
            0.0, (m.end_time - m.start_time) - sum(p.duration_s for p in parts)
        ) + sum(p.unrecorded_s for p in parts)
        for p in parts:
            m._air_samples += p._air_samples
            m._ias_sum += p._ias_sum
            m._gs_sum += p._gs_sum
            m.ias_max = max(m.ias_max, p.ias_max)
            m.gs_max = max(m.gs_max, p.gs_max)
            m.alt_max = max(m.alt_max, p.alt_max)
            m.dist_home_max = max(m.dist_home_max, p.dist_home_max)
            m.climb_max = max(m.climb_max, p.climb_max)
            m.sink_max = max(m.sink_max, p.sink_max)
            m.wind_max = max(m.wind_max, p.wind_max)
            m.distance_m += p.distance_m
            m.track.extend(p.track)
            m.balance_samples.extend(p.balance_samples)
            m.integrator_samples.extend(p.integrator_samples)
            if p.amsl_max is not None:
                m.amsl_max = p.amsl_max if m.amsl_max is None else max(m.amsl_max, p.amsl_max)
            if p.volt_start is not None and m.volt_start is None:
                m.volt_start = p.volt_start
            if p.volt_end is not None:
                m.volt_end = p.volt_end
            if p.volt_min is not None:
                m.volt_min = p.volt_min if m.volt_min is None else min(m.volt_min, p.volt_min)
            if p.mah_start is not None and m.mah_start is None:
                m.mah_start = p.mah_start
            if p.mah_end is not None:
                m.mah_end = p.mah_end
        used = [p._measured_mah() for p in parts]
        # A counter that went backwards in any one of them spoils the sum
        # just as it spoils the one, and so does one without a figure.
        m.recorded_mah = (sum(used) if None not in used and min(used) >= 0
                          else -1.0)
        return m

    @property
    def duration_s(self) -> float:
        if self.start_time is None:
            return 0.0
        end = self.end_time if self.end_time is not None else time.monotonic()
        return end - self.start_time

    @property
    def running(self) -> bool:
        return self.start_time is not None and self.end_time is None

    def worth_reporting(self) -> bool:
        return self.ever_airborne and self.duration_s >= self.MIN_REPORTABLE_S

    @property
    def _airborne(self) -> bool:
        return self._gs >= self.AIRBORNE_SPEED_MPS or self._alt >= self.AIRBORNE_ALT_M

    # ---- sample feeds ---------------------------------------------------
    def on_vfr(self, airspeed, groundspeed, climb, throttle=None):
        if not self.running:
            return
        self._gs = groundspeed
        self._climb = climb
        if throttle is not None:
            self._throttle = throttle
        if self._airborne:
            self.ever_airborne = True
            self._air_samples += 1
            self._ias_sum += airspeed
            self._gs_sum += groundspeed
            self.ias_max = max(self.ias_max, airspeed)
            self.gs_max = max(self.gs_max, groundspeed)
            self.climb_max = max(self.climb_max, climb)
            self.sink_max = max(self.sink_max, -climb)

    def _measured_mah(self):
        """What was used while the distance was measured, or None."""
        if self.mah_start is None or self.mah_end is None:
            return None
        return self.mah_end - self.mah_start - self._silent_mah

    TRACK_MAX_POINTS = 250_000

    # Silent for longer, the way it flew is not known: a straight line across
    # five minutes of circling was 20 m. Up to this long that line is as good
    # as the way itself.
    SILENCE_S = 10.0

    def _note_silence(self, now):
        """Nothing was heard until now: told and not counted, as after a
        Disconnect."""
        if (self._last_pos_at is None
                or now - self._last_pos_at <= self.SILENCE_S):
            return
        self.unrecorded_s += now - self._last_pos_at
        self._last_pos = None
        if self._mah_before is None:
            self._mah_before = self._mah_then

    def on_position(self, lat, lon, alt_relative):
        if not self.running:
            return
        now = time.monotonic()
        self._note_silence(now)
        self._last_pos_at, self._mah_then = now, self.mah_end
        self._alt = alt_relative
        self.alt_max = max(self.alt_max, alt_relative)
        if no_position(lat, lon):
            return
        if len(self.track) < self.TRACK_MAX_POINTS:
            self.track.append((time.time(), lat, lon, self._amsl, alt_relative))
        # Ground track, summed between fixes. More honest than integrating
        # groundspeed, which drifts whenever telemetry stutters.
        if self._last_pos is not None:
            self.distance_m += self._haversine_m(
                self._last_pos[0], self._last_pos[1], lat, lon
            )
        self._last_pos = (lat, lon)

    def on_attitude(self, roll_deg):
        """Roll only - the balance check needs to know the wings are level."""
        self._roll_deg = roll_deg

    def _steady(self):
        """Whether right now is a moment worth sampling at all.

        Every rejection here is deliberate: a sample taken in a turn, a
        climb, or a mode where the pilot is flying the elevator says
        nothing about where the centre of gravity is.
        """
        if not self.running or not self.ever_airborne:
            return False
        if self._mode not in self.BALANCE_MODES:
            return False
        if self._mode_since is None:
            return False
        if time.monotonic() - self._mode_since < self.BALANCE_SETTLE_S:
            return False
        if abs(self._roll_deg) > self.BALANCE_MAX_ROLL_DEG:
            return False
        if abs(self._climb) > self.BALANCE_MAX_CLIMB_MPS:
            return False
        if (self.trim_throttle is not None and self._throttle is not None
                and abs(self._throttle - self.trim_throttle)
                > self.BALANCE_THROTTLE_TOL):
            return False
        return True

    def on_pitch_integrator(self, value):
        """One PID_TUNING pitch sample, kept only if the flight is steady."""
        if self._steady():
            self.integrator_samples.append((time.monotonic(), float(value)))
            self._trim_window(self.integrator_samples)

    def on_elevator(self, offset_us, fraction):
        """One elevator reading, kept only if the flight is steady."""
        if self._steady():
            self.balance_samples.append(
                (time.monotonic(), float(offset_us), float(fraction)))
            self._trim_window(self.balance_samples)

    def balance_status(self):
        """(state, text, marker position) for the indicator on the map.

        Deliberately shows the collecting as well as the answer: without
        it the readout would sit blank for a whole circuit and look
        broken, when in fact it is waiting for the level flight that makes
        the number mean anything.
        """
        # Progress comes from whichever signal has watched for longest:
        # the integrator arrives ten times faster than the elevator, and
        # on some aircraft one of the two never arrives at all.
        spans = [s[-1][0] - s[0][0]
                 for s in (self.integrator_samples, self.balance_samples) if s]
        if not spans:
            return ("waiting", "Waiting for level cruise", 0.0)
        span = max(spans)
        verdict = self.balance_verdict()
        if verdict is None:
            # Progress towards the minimum span a verdict needs. Clamped
            # below 100 because reaching it is what ends this state: a
            # bar sitting at 100% would look stuck rather than nearly
            # done. It can read over 100 otherwise - one signal can pass
            # the span while still holding too few samples to summarise.
            pct = max(0.0, min(99.0, span / self.BALANCE_MIN_SPAN_S * 100.0))
            return ("sampling", f"Evaluating CG {pct:.0f}%", 0.0)
        headline, _, shift, number = verdict
        # The marker position is decided in balance_verdict, where it is
        # known WHICH signal answered: a unit of integrator and a
        # microsecond of elevator are not the same size.
        text = f"{headline} ({number})" if number else headline
        return (headline, text, shift)

    def balance_verdict(self):
        """(headline, detail, marker, number), or None if nothing to say.

        Two questions in order, because the two signals fail in opposite
        places. The pitch integrator states the balance directly, but goes
        quiet on an aircraft that SERVO_AUTO_TRIM has trimmed level. The
        elevator position keeps the offset either way, but is the coarser
        read. So the integrator is asked first and the elevator only when
        it has nothing to say.

        Returning None is a real answer: a flight with no settled level
        cruise cannot tell you anything about the balance, and should say
        so rather than average whatever it happened to see.
        """
        # Both signals are summarised up front. The words come from
        # whichever answers first, but the marker is placed from the
        # elevator in either case, so it has to be in hand either way.
        # Merged flights can carry more than the window, so trim here
        # too: this is the point where correctness actually matters.
        self._trim_window(self.integrator_samples)
        self._trim_window(self.balance_samples)
        i_span, i_mean, i_agree = self._summarise(
            [(t, v) for t, v in self.integrator_samples])
        e_span, e_mean_us, e_agree = self._summarise(
            [(t, us) for t, us, _ in self.balance_samples])

        # First question: is the integrator holding elevator? While it is,
        # it states the balance directly and nothing else is needed.
        if (i_span is not None and abs(i_mean) >= self.BALANCE_I_DEADBAND
                and i_agree >= self.BALANCE_AGREEMENT):
            detail = (f"integrator {i_mean:+.1f} over {i_span:.0f}s level, "
                      f"{i_agree * 100:.0f}% same side")
            return ("Nose heavy" if i_mean > 0 else "Tail heavy", detail,
                    self._marker(e_mean_us, i_mean, 1 if i_mean > 0 else -1),
                    f"{i_mean:+.1f}")

        # Second question, and only now: the integrator has gone quiet, so
        # either the aircraft is in balance or SERVO_AUTO_TRIM has taken
        # the offset into the elevator centre. The elevator itself tells
        # the two apart.
        if (e_span is not None and abs(e_mean_us) >= self.BALANCE_ELEV_DEADBAND_US
                and e_agree >= self.BALANCE_AGREEMENT):
            detail = (f"elevator {e_mean_us:+.0f}us over {e_span:.0f}s level, "
                      f"{e_agree * 100:.0f}% same side, integrator quiet")
            return ("Slightly nose heavy" if e_mean_us > 0
                    else "Slightly tail heavy", detail,
                    self._marker(e_mean_us, i_mean,
                                 1 if e_mean_us > 0 else -1),
                    f"{e_mean_us:+.0f}us")

        # Neither is saying anything, which is what balance looks like.
        span = i_span if i_span is not None else e_span
        if span is None:
            return None
        return ("Balanced", f"nothing held over {span:.0f}s level", 0.0, "")

    def _marker(self, e_mean_us, i_mean, verdict_sign):
        """Where the marker sits, on one scale whoever answered.

        Held elevator in microseconds is the honest common quantity: the
        servo output already contains the trim AND whatever the
        controller is adding, so it measures the same physical thing in
        both cases. Placing one verdict by integrator units and the other
        by microseconds made a small nose-heavy verdict sit closer to
        centre than a larger slight one, which is nonsense to look at.

        If the elevator contradicts the signal that chose the words - it
        can, briefly, while autotrim is still catching up - the deciding
        signal places the marker instead. A caption saying nose heavy
        beside a marker sitting aft is worse than either alone.
        """
        us = None
        if e_mean_us is not None and (e_mean_us > 0) == (verdict_sign > 0):
            us = e_mean_us
        elif i_mean is not None:
            us = i_mean * self.BALANCE_US_PER_I
        elif e_mean_us is not None:
            us = e_mean_us
        if us is None:
            return 0.0
        # Positive is up elevator, which is nose heavy, and the nose is
        # drawn to the left - so the marker moves the other way.
        return max(-1.0, min(1.0, -us / self.BALANCE_MARKER_FULL_US))

    def _trim_window(self, samples):
        """Drop whatever has aged out of the trailing window."""
        if not samples:
            return
        cutoff = samples[-1][0] - self.BALANCE_WINDOW_S
        i = 0
        while i < len(samples) and samples[i][0] < cutoff:
            i += 1
        if i:
            del samples[:i]

    def _summarise(self, pairs):
        """(span, mean, agreement) for one signal, or Nones if too thin.

        Refusing to summarise is a real answer: a handful of samples over
        a few seconds cannot show that anything is being held steadily.
        """
        if len(pairs) < 5:
            return None, None, None
        span = pairs[-1][0] - pairs[0][0]
        if span < self.BALANCE_MIN_SPAN_S:
            return None, None, None
        values = [v for _, v in pairs]
        mean = sum(values) / len(values)
        # A sample sitting exactly on neutral is on neither side, so it
        # votes for neither. Writing this as (v > 0) == (mean > 0) over
        # every sample silently handed those to the negative side - zero
        # is not greater than zero, and neither is a negative mean - so
        # they counted against a nose-heavy verdict and for a tail-heavy
        # one. PWM is whole microseconds, so an elevator near centre sits
        # exactly on 1500 often, and a nose-heavy trim could read
        # Balanced while its mirror image read tail heavy.
        signed = [v for v in values if v != 0.0]
        agree = (sum(1 for v in signed if (v > 0) == (mean > 0)) / len(signed)
                 if signed else 0.0)
        return span, mean, agree

    def on_wind(self, speed_mps):
        if self.running:
            self.wind_max = max(self.wind_max, speed_mps)

    def on_status(self, status):
        if not self.running:
            return
        if "mode" in status and status["mode"] != self._mode:
            # The settle timer runs from the mode change, not from arming:
            # entering cruise is when the integrator starts winding to its
            # new working point.
            self._mode = status["mode"]
            self._mode_since = time.monotonic()
        if "amsl_alt" in status:
            try:
                amsl = float(status["amsl_alt"])
                # Kept for the track: Google Earth places an absolute
                # altitude correctly over its own terrain, where a
                # height above home would float or sink with the ground.
                self._amsl = amsl
                self.amsl_max = amsl if self.amsl_max is None else max(self.amsl_max, amsl)
            except ValueError:
                pass
        if "dist_home" in status:
            try:
                self.dist_home_max = max(self.dist_home_max, float(status["dist_home"]))
            except ValueError:
                pass
        if "battery_voltage" in status:
            try:
                volts = float(status["battery_voltage"])   # "--" raises
            except ValueError:
                volts = None
            if volts is not None:
                if self.volt_start is None:
                    self.volt_start = volts
                self.volt_end = volts
                self.volt_min = volts if self.volt_min is None else min(self.volt_min, volts)
        if "battery_mah" in status:
            try:
                mah = float(status["battery_mah"])
            except ValueError:
                mah = None
            if mah is not None:
                if self.mah_start is None:
                    self.mah_start = mah
                if self._mah_before is not None:
                    # A counter that began anew shows in the sum by itself.
                    self._silent_mah += max(0.0, mah - self._mah_before)
                    self._mah_before = None
                self.mah_end = mah

    @staticmethod
    def _haversine_m(lat1, lon1, lat2, lon2):
        r = 6371000.0
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp = math.radians(lat2 - lat1)
        dl = math.radians(lon2 - lon1)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 2 * r * math.asin(math.sqrt(a))

    # ---- output ---------------------------------------------------------
    def rows(self):
        """(label, value) pairs for the report, already formatted."""
        hms = _hms
        avg_ias = self._ias_sum / self._air_samples if self._air_samples else 0.0
        avg_gs = self._gs_sum / self._air_samples if self._air_samples else 0.0
        out = [
            ("Flight time", hms(self.duration_s) + (" +" if self.partial else "")),
        ]
        if self.unrecorded_s > 0:
            out.append(("  of which not recorded", hms(self.unrecorded_s)))
        out += [
            ("Distance flown", f"{self.distance_m / 1000.0:.2f} km"),
            ("Max distance from home", f"{self.dist_home_max:.0f} m"),
            ("Average airspeed", f"{avg_ias:.1f} m/s"),
            ("Max airspeed", f"{self.ias_max:.1f} m/s"),
            ("Average groundspeed", f"{avg_gs:.1f} m/s"),
            ("Max groundspeed", f"{self.gs_max:.1f} m/s"),
            ("Max altitude (above home)", f"{self.alt_max:.0f} m"),
        ]
        if self.amsl_max is not None:
            out.append(("Max altitude (AMSL)", f"{self.amsl_max:.0f} m"))
        out += [
            ("Max climb rate", f"{self.climb_max:.1f} m/s"),
            ("Max descent rate", f"{self.sink_max:.1f} m/s"),
            ("Max wind", f"{self.wind_max * 3.6:.1f} kph"),
        ]
        if self.volt_start is not None:
            out.append(("Battery start / end",
                        f"{self.volt_start:.2f} V / {self.volt_end:.2f} V"))
            out.append(("Battery lowest", f"{self.volt_min:.2f} V"))
        if self.mah_start is not None and self.mah_end is not None:
            consumed = self.mah_end - self.mah_start
            out.append(("Consumed", f"{consumed:.0f} mAh"))
            # What a kilometre costs out of the pack. Every other figure
            # here describes the flight; this one describes the aircraft,
            # which is why it is worth having - it is the number that
            # compares one propeller, one airframe or one loading against
            # another across flights of different lengths.
            # Over a flight with a gap in it, the pack went on emptying
            # while nobody measured the distance: only what was used while
            # it was being measured can be divided by it.
            if self.unrecorded_s > 0:
                consumed = (self._measured_mah() if self.recorded_mah is None
                            else self.recorded_mah)
            out.append(("Efficiency", self._efficiency_text(consumed)))
        return out

    # Under this, the answer is noise rather than efficiency. A stationary
    # aircraft still accumulates GPS scatter as distance flown, and the
    # milliamp-hours taken over the first hundred metres are mostly what
    # it burns sitting still with the motor armed. Dividing anyway gives a
    # confident four-figure number that means nothing, which is worse than
    # declining to answer.
    MIN_EFFICIENCY_DISTANCE_M = 100.0

    def _efficiency_text(self, consumed_mah):
        """Milliamp-hours per kilometre, or "--" where there is no answer.

        Negative consumption means the autopilot's counter was reset
        mid-flight; the subtraction is then measuring the reset rather
        than the aircraft.
        """
        if self.distance_m < self.MIN_EFFICIENCY_DISTANCE_M:
            return "--"
        if consumed_mah < 0:
            return "--"
        return "%.1f mAh/km" % (consumed_mah / (self.distance_m / 1000.0))

    def as_text(self) -> str:
        rows = self.rows()
        width = max(len(label) for label, _ in rows)
        lines = [f"{label.ljust(width)}  {value}" for label, value in rows]
        return chr(10).join(lines)


class TrackFormatDialog(QDialog):
    """Which file format to save the flown track as.

    Asked here rather than left to the save dialog's type list because the
    three are not interchangeable - GPX in particular cannot express an
    altitude measured from the ground - and a line of explanation beside
    each is worth more than three extensions in a dropdown.
    """

    # (extension, label, what it is good for)
    FORMATS = [
        (".kmz", "KMZ - Google Earth",
         "One compact file. Replays the flight with a time slider."),
        (".kml", "KML - Google Earth (uncompressed)",
         "The same document as KMZ, but plain text you can open and read."),
        (".gpx", "GPX - GPS exchange format",
         "Read by almost every mapping and GPS tool. Carries altitude only "
         "when the vehicle reported it above sea level."),
    ]

    def __init__(self, current=".kmz", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Save Track")
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        heading = QLabel("Save the flown track as:")
        heading.setStyleSheet("font-weight: bold;")
        layout.addWidget(heading)

        self._group = QButtonGroup(self)
        for ext, label, blurb in self.FORMATS:
            radio = QRadioButton(label)
            radio.setChecked(ext == current)
            self._group.addButton(radio)
            radio.setProperty("ext", ext)
            layout.addWidget(radio)

            note = QLabel(blurb)
            note.setWordWrap(True)
            note.setStyleSheet("font-size: 11px; color: #aaa;")
            note.setContentsMargins(22, 0, 0, 4)
            layout.addWidget(note)

        # Nothing matched the remembered value - fall back rather than
        # showing a dialog with no selection at all.
        if self._group.checkedButton() is None:
            self._group.buttons()[0].setChecked(True)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Choose File...")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def chosen(self) -> str:
        button = self._group.checkedButton()
        return button.property("ext") if button else ".kmz"


class FlightSummaryDialog(QDialog):
    """The post-flight report, shown once the vehicle disarms.

    If the link dropped earlier in the same session while the aircraft was
    armed, that segment is offered here rather than merged automatically.
    Nothing can distinguish a dropout from a landing and a relaunch, so the
    decision is left to the person who was there - made at the end, with
    both sets of numbers visible, rather than as a guess at reconnect time.
    """

    def __init__(self, stats, earlier=None, parent=None, home=None):
        super().__init__(parent)
        self.setWindowTitle("Flight Summary")
        self._home = home       # (lat, lon) for the KMZ, if it is known
        self._stats = stats
        self._earlier = list(earlier or [])
        layout = QVBoxLayout(self)

        if stats.partial:
            note = QLabel(
                "Connected after this flight began - these figures cover "
                "only the part seen by this GCS."
            )
            note.setStyleSheet("color: #e6a23c; font-size: 10px;")
            note.setWordWrap(True)
            layout.addWidget(note)

        self._merge_box = None
        if self._earlier:
            preview = stats.merged_with(self._earlier)
            recorded = sum(seg.duration_s for seg in self._earlier)
            if len(self._earlier) == 1:
                text = (f"Include the {_hms(recorded)} recorded before the link "
                        f"dropped ({_hms(preview.unrecorded_s)} unrecorded)")
            else:
                text = (f"Include the {len(self._earlier)} earlier segments "
                        f"({_hms(recorded)} recorded, "
                        f"{_hms(preview.unrecorded_s)} unrecorded)")
            self._merge_box = QCheckBox(text)
            # Ticked by default only when this segment alone would not have
            # been worth reporting - which is the only reason the dialog is
            # on screen at all. Opening on a view we had already judged too
            # short to show would be incoherent. Where both segments stand
            # on their own it stays clear, so merging remains deliberate.
            self._merge_box.setChecked(not stats.worth_reporting())
            self._merge_box.setToolTip(
                "Tick this if the aircraft stayed airborne through the "
                "dropout, so both segments are one flight. Leave it clear if "
                "it landed and took off again."
            )
            self._merge_box.setStyleSheet("font-size: 10px;")
            self._merge_box.toggled.connect(self._rebuild)
            layout.addWidget(self._merge_box)

        self._rows_host = QWidget()
        self._rows_layout = QGridLayout(self._rows_host)
        self._rows_layout.setHorizontalSpacing(18)
        self._rows_layout.setVerticalSpacing(3)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._rows_host)

        buttons = QDialogButtonBox()
        copy_btn = buttons.addButton("Copy", QDialogButtonBox.ActionRole)
        self._track_btn = buttons.addButton("Save Track...",
                                            QDialogButtonBox.ActionRole)
        self._track_btn.setToolTip(
            "Save the flown track as KMZ, KML or GPX - pick the format in "
            "the save dialog. Each point carries a timestamp, so Google "
            "Earth can replay the flight rather than only draw it.")
        buttons.addButton(QDialogButtonBox.Close)
        copy_btn.clicked.connect(self._copy)
        self._track_btn.clicked.connect(self._save_track)
        buttons.rejected.connect(self.accept)
        layout.addWidget(buttons)

        self._rebuild()

    def current_stats(self):
        """What is on screen: this flight, or both segments together."""
        if self._merge_box is not None and self._merge_box.isChecked():
            return self._stats.merged_with(self._earlier)
        return self._stats

    def _rebuild(self):
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for row, (label, value) in enumerate(self.current_stats().rows()):
            name = QLabel(label)
            name.setStyleSheet("color: #b8bcc2;")
            val = QLabel(value)
            val.setStyleSheet("color: white; font-weight: bold;")
            val.setAlignment(Qt.AlignRight)
            self._rows_layout.addWidget(name, row, 0)
            self._rows_layout.addWidget(val, row, 1)
        self.adjustSize()

    def _copy(self):
        QApplication.clipboard().setText(self.current_stats().as_text())

    # Offered in the save dialog's own type list, so choosing a format
    # costs no space in the summary itself.
    EXPORT_FILTERS = [
        ("Google Earth KMZ (*.kmz)", ".kmz"),
        ("Google Earth KML (*.kml)", ".kml"),
        ("GPX track (*.gpx)", ".gpx"),
    ]
    SETTING_EXPORT_FORMAT = "flight_export_format"

    def _save_track(self):
        """Write the flown track where and how the user asks.

        Uses whichever flight the summary is currently showing, so ticking
        the merge box and then saving gives the whole sortie rather than
        the last segment of it.
        """
        stats = self.current_stats()
        if not stats.track:
            QMessageBox.information(
                self, "Nothing to save",
                "This flight has no recorded positions, so there is no "
                "track to export. That happens when the vehicle never had "
                "a GPS fix while armed.")
            return

        stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
        folder = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation) or str(Path.home())

        # Ask the format here rather than in the file dialog's type list,
        # so each option can say what it is for. Defaults to whatever was
        # chosen last: the format is a habit, and re-picking it after every
        # flight would be a small irritation.
        remembered = load_settings().get(self.SETTING_EXPORT_FORMAT, ".kmz")
        chooser = TrackFormatDialog(remembered, self)
        if chooser.exec() != QDialog.Accepted:
            return
        ext = chooser.chosen()
        save_setting(self.SETTING_EXPORT_FORMAT, ext)

        label = next((f for f, e in self.EXPORT_FILTERS if e == ext),
                     self.EXPORT_FILTERS[0][0])
        suggested = str(Path(folder) / f"MavGCS-flight-{stamp}{ext}")

        path, _ = QFileDialog.getSaveFileName(
            self, f"Save flight track as {ext.lstrip('.').upper()}",
            suggested, label)
        come_back(self)
        if not path:
            return
        if not path.lower().endswith(ext):
            path += ext

        try:
            written = write_track(
                path, stats.track,
                name=f"MavGCS flight {stamp}",
                home=self._home,
                summary=stats.as_text(),
            )
        except Exception as e:
            QMessageBox.warning(self, "Could not save",
                                "Writing the track failed: " + str(e))
            return

        opens_in = ("Google Earth" if ext in (".kmz", ".kml")
                    else "any GPS or mapping tool that reads GPX")
        box = QMessageBox(self)
        box.setWindowTitle("Flight saved")
        box.setText(f"{len(stats.track)} track points written.")
        box.setInformativeText(
            f"{written}"
            f"\n\nOpen it in {opens_in}.")
        open_btn = box.addButton("Open Folder", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(written.parent)))


def come_back(window):
    """macOS only: in front again after the system's own save window. There
    the main window came to the front instead, and hid the one it was for."""
    if MACOS:
        window.raise_()
        window.activateWindow()


class NumberBox(QDoubleSpinBox):
    """A number box where a comma and a point are both the decimal point.

    Qt reads the one the computer's region does not use as a thousands
    mark, and drops it: with English settings 82,5 became 825, with Turkish
    ones 82.5 did, and Change Altitude sent the aircraft there (the pilot,
    2026-12-26). It does here exactly what the region's own point does, and
    stays on the screen as it was typed.

    A real thousand, 1,200 where that is how it is written, stays one.
    """

    # Qt put the number in itself. Its line does not say so, and a window that
    # goes by what is typed left OK grey beside a good number.
    put_in = Signal(str)

    # Set for a box that shows a whole number whole, with no ".0" to it.
    whole = False

    def textFromValue(self, value):
        text = super().textFromValue(value)
        if self.whole and text.endswith(self.locale().decimalPoint() + "0"):
            return text[:-2]
        return text

    def _misread(self, text):
        """(digits before, mark, digits after) of a lone mark that is not
        this region's decimal point, or None."""
        found = re.fullmatch(r"\s*[-+]?([0-9]*)([.,])([0-9]*)\s*",
                             text.replace(self.suffix(), ""))
        if found is None or found[2] == self.locale().decimalPoint():
            return None
        return found.groups()

    def _may_be_thousands(self, head, mark, tail):
        """Whether it could still be one, with three figures to follow."""
        most = max(abs(self.minimum()), abs(self.maximum()))
        return (mark == self.locale().groupSeparator() and len(tail) <= 3
                and 1 <= len(head) <= 3 and head[0] != "0"
                and int(head) * 1000 <= most)

    def _outside(self, text):
        """The number typed, if all that is wrong with it is that it is
        smaller or larger than this box takes; else None."""
        found = re.fullmatch(r"\s*([-+]?)([0-9]+)(?:([.,])([0-9]*))?\s*",
                             text.replace(self.suffix(), ""))
        if found is None:
            return None
        sign, head, mark, tail = found.groups()
        if (mark and len(tail) == 3
                and mark == self.locale().groupSeparator()
                and self._may_be_thousands(head, mark, tail)):
            head, tail = head + tail, ""
        number = float("%s%s.%s" % (sign, head, tail or "0"))
        return (None if self.minimum() <= number <= self.maximum()
                else number)

    def outside(self):
        """Whether what is typed is a number this box does not take."""
        return self._outside(self.text()) is not None

    def allowed(self):
        return "Allowed here: %g to %g%s" % (
            self.minimum(), self.maximum(), self.suffix())

    # A number outside the range stays as it was typed, and is refused. Qt
    # drops the key that takes it outside: 1300 became 130 where 1000 is the
    # most, -50 became 0, and OK sent that. The three below keep Qt from
    # putting the last number that fitted in its place later on.

    def focusOutEvent(self, event):
        typed = self.text() if self.outside() else None
        super().focusOutEvent(event)
        if typed is not None:
            self.lineEdit().setText(typed)
        self.put_in.emit(self.text())   # an emptied box has its number back

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and self.outside()):
            event.ignore()              # for the window, whose OK says no
            return
        super().keyPressEvent(event)

    def stepBy(self, steps):
        number = self._outside(self.text())
        if number is not None:
            self.setValue(number)       # the nearest it takes
        else:
            super().stepBy(steps)
        self.put_in.emit(self.text())

    def validate(self, text, pos):
        if self._outside(text) is not None:
            return QValidator.State.Intermediate, text, pos
        parts = self._misread(text)
        if parts and not self._may_be_thousands(*parts):
            read = text.replace(parts[1], self.locale().decimalPoint())
            return super().validate(read, pos)[0], text, pos
        return super().validate(text, pos)

    def valueFromText(self, text):
        parts = self._misread(text)
        # Whole numbers only: 1,20 is as far as 1,200 can be typed in a box
        # that ends at 1000. It is no 1 with a fraction to drop: a mission
        # went out at 1 m.
        least = 3 if self.decimals() else 2
        if parts and not (len(parts[2]) >= least
                          and self._may_be_thousands(*parts)):
            head, _mark, tail = parts
            value = float("%s.%s" % (head or "0",
                                     tail[:self.decimals()] or "0"))
            return -value if text.strip().startswith("-") else value
        return super().valueFromText(text)


class AskedNumber(NumberBox):
    """The box of ask_number, emptied as Qt's own one is: Enter brings the
    number back, and only the next Enter takes it."""

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not self.hasAcceptableInput() and not self.outside()):
            self.setValue(self.value())
            self.put_in.emit(self.text())
            return
        super().keyPressEvent(event)


def ask_number(parent, title, label, value, minValue, maxValue, decimals,
               tenths=False):
    """QInputDialog.getDouble, with a NumberBox in it: (number, accepted).

    Laid out as Qt lays that one out, which cannot be given another box.
    With tenths, a whole number is offered and shown as it is without, and
    82.5 can be typed over it.
    """
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinAndMaxSize)
    text = QLabel(label)
    text.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
    box = AskedNumber()
    box.setDecimals(decimals)
    box.setRange(minValue, maxValue)
    box.setValue(value)
    if tenths:
        box.whole = True
        box.setDecimals(1)
    box.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
    text.setBuddy(box)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
    # Only there while it has something to say: Qt's has no such line.
    limits = QLabel(box.allowed())
    limits.setStyleSheet("color: #e74c3c; font-size: 10px;")
    limits.hide()

    def typed(_text):
        ok.setEnabled(box.hasAcceptableInput())
        limits.setVisible(box.outside())

    box.lineEdit().textChanged.connect(typed)
    box.put_in.connect(typed)
    for widget in (text, box, limits, buttons):
        layout.addWidget(widget)
    box.setFocus()
    box.selectAll()
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    number = float(box.value())
    dialog.deleteLater()
    return number, accepted


class FlyToDialog(QDialog):
    """Type a coordinate and send the vehicle there.

    The map already offers this by clicking, but a typed coordinate is what
    you want when someone reads you a position over the radio, or when the
    point is off the visible map.
    """

    def __init__(self, default_alt: float, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Fly to Lat / Lon")
        form = QFormLayout(self)

        self.lat_edit = QLineEdit()
        self.lat_edit.setPlaceholderText("41.269549")
        self.lon_edit = QLineEdit()
        self.lon_edit.setPlaceholderText("36.364060")
        self.alt_spin = NumberBox()
        self.alt_spin.setRange(0.0, 1000.0)
        self.alt_spin.setDecimals(0)
        self.alt_spin.setValue(default_alt)
        self.alt_spin.setSuffix(" m")

        form.addRow("Latitude", self.lat_edit)
        form.addRow("Longitude", self.lon_edit)
        form.addRow("Relative altitude", self.alt_spin)

        self.error_label = QLabel("")
        self.error_label.setStyleSheet("color: #e74c3c; font-size: 10px;")
        self.error_label.setWordWrap(True)
        form.addRow(self.error_label)
        self.alt_spin.lineEdit().textChanged.connect(self._altitude_typed)
        self.alt_spin.put_in.connect(self._altitude_typed)

        buttons = QDialogButtonBox()
        self.fly_btn = buttons.addButton("Fly", QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Cancel)
        # Validate here rather than on the accepted signal: a bad number
        # should keep the dialog open with the reason showing, not close it.
        self.fly_btn.clicked.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        self._values = None

    def _altitude_typed(self, _text):
        if self.alt_spin.outside():
            self.error_label.setText(self.alt_spin.allowed())
        elif self.error_label.text() == self.alt_spin.allowed():
            self.error_label.setText("")

    def _validate_and_accept(self):
        if self.alt_spin.outside():
            self.error_label.setText(self.alt_spin.allowed())
            return
        try:
            lat = float(self.lat_edit.text().strip().replace(",", "."))
            lon = float(self.lon_edit.text().strip().replace(",", "."))
        except ValueError:
            self.error_label.setText("Latitude and longitude must be decimal degrees.")
            return
        if not -90.0 <= lat <= 90.0:
            self.error_label.setText("Latitude must be between -90 and 90.")
            return
        if not -180.0 <= lon <= 180.0:
            self.error_label.setText("Longitude must be between -180 and 180.")
            return
        self._values = (lat, lon, float(self.alt_spin.value()))
        self.accept()

    def values(self):
        """(lat, lon, alt) once accepted, else None."""
        return self._values


# MAV_PARAM_TYPE, in the words a pilot would use. Built from pymavlink's
# own enum rather than typed out: written by hand it had every signed and
# unsigned type the wrong way round, and nothing would ever have said so.
def _param_type_names():
    names = {}
    for short in ("UINT8", "INT8", "UINT16", "INT16", "UINT32", "INT32",
                  "UINT64", "INT64"):
        value = getattr(mavutil.mavlink, "MAV_PARAM_TYPE_" + short, None)
        if value is not None:
            names[int(value)] = short.lower()
    for short, shown in (("REAL32", "float"), ("REAL64", "double")):
        value = getattr(mavutil.mavlink, "MAV_PARAM_TYPE_" + short, None)
        if value is not None:
            names[int(value)] = shown
    return names


PARAM_TYPE_NAMES = _param_type_names()
# The ones that hold whole numbers, so 12 is not shown as 12.000000.
PARAM_INT_TYPES = frozenset(
    t for t, n in PARAM_TYPE_NAMES.items() if n.endswith(("8", "16", "32", "64")))


class NumericItem(QTableWidgetItem):
    """A table cell that sorts by its number and shows its text.

    QTableWidget sorts on what is displayed, so a column of numbers shown
    as text puts 9 after 10. This keeps the reading the pilot wants and
    the ordering the column means.
    """

    def __init__(self, text, value):
        super().__init__(text)
        self._value = float(value)

    def __lt__(self, other):
        if isinstance(other, NumericItem):
            return self._value < other._value
        return super().__lt__(other)


def format_param_value(value, ptype):
    """A parameter as a pilot would want to read it.

    Integers as integers, and floats with their trailing zeros taken off
    rather than padded to a fixed width - a list where every value is six
    decimal places is far harder to scan than one where 0.5 is 0.5.
    """
    if ptype in PARAM_INT_TYPES:
        return str(int(round(value)))
    text = "%.6f" % value
    text = text.rstrip("0").rstrip(".")
    return text if text not in ("", "-") else "0"


class ParamLoadingDialog(QDialog):
    """Shown while the parameter list is coming in, and blocks the rest.

    Application-modal on purpose: a half-read list is not the vehicle's
    settings, and letting somebody act on it is worse than making them
    wait. Cancel is there because the wait is not always short - around
    1300 parameters is 47 kB, which is nothing over USB and can be most
    of a minute over a radio that is also carrying telemetry - and being
    locked out of the controls for that long is its own problem.
    """

    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Parameters")
        self.setModal(True)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        # No close button in the title bar: the way out is Cancel, which
        # the window knows about.
        self.setWindowFlags(Qt.WindowType.Dialog
                            | Qt.WindowType.CustomizeWindowHint
                            | Qt.WindowType.WindowTitleHint)
        self.setFixedWidth(320)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(8)

        self.label = QLabel("Please wait, getting parameters.")
        self.label.setStyleSheet("font-size: 12px;")
        layout.addWidget(self.label)

        self.bar = QProgressBar()
        self.bar.setRange(0, 0)          # until the vehicle says how many
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        layout.addWidget(self.bar)

        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color: #9aa4ad; font-size: 10px;")
        layout.addWidget(self.count_label)

        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._cancel)
        row.addWidget(self.cancel_btn)
        layout.addLayout(row)

    def set_progress(self, got, total, percent=False):
        if percent:
            # A file transfer knows how much of the file has arrived, not
            # how many parameters are in it.
            self.bar.setRange(0, 100)
            self.bar.setValue(got)
            self.count_label.setText("%d%% downloaded" % got)
        elif total:
            self.bar.setRange(0, total)
            self.bar.setValue(got)
            self.count_label.setText("%d of %d" % (got, total))
        else:
            self.count_label.setText("%d so far" % got)

    def _cancel(self):
        self.cancelled.emit()
        self.reject()

    def reject(self):
        # Escape, or the title bar, should mean the same as Cancel rather
        # than leaving the read running behind a window that has gone.
        self.cancelled.emit()
        super().reject()


class ParametersDialog(QDialog):
    """The vehicle's parameters, read and written.

    Writing one is a different kind of act from reading it - a wrong
    parameter can leave an aircraft unflyable - so nothing is sent until
    Write is pressed, and then only the values actually edited, and then
    only after a list of them has been shown and agreed to.
    """

    refresh_requested = Signal()
    # {name: (value, mavlink type)} for the edited rows only.
    write_requested = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Vehicle Parameters")
        self.resize(560, 620)
        self._params = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        top = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter by name, e.g. FENCE")
        self.filter_edit.textChanged.connect(self._apply_filter)
        top.addWidget(self.filter_edit, stretch=1)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setToolTip("Read the whole list from the vehicle again")
        self.refresh_btn.clicked.connect(self.refresh_requested)
        top.addWidget(self.refresh_btn)
        self.save_btn = QPushButton("Save...")
        self.save_btn.setToolTip("Write these to a .param file")
        self.save_btn.clicked.connect(self._save)
        top.addWidget(self.save_btn)
        self.write_btn = QPushButton("Write")
        self.write_btn.setToolTip(
            "Send the edited values to the vehicle")
        self.write_btn.setEnabled(False)
        self.write_btn.clicked.connect(self._write)
        top.addWidget(self.write_btn)
        layout.addLayout(top)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Name", "Value"])
        self.table.verticalHeader().setVisible(False)
        # Only the value column is editable; the name is the vehicle's to
        # state, not ours. The type is still tracked - it decides how a
        # value is written and whether it is a whole number - it just does
        # not need a column of its own to say so.
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        # By name, A to Z. Turning sorting on applies whatever the header
        # is already indicating, which starts out descending - so a list
        # read in alphabetical order came back on screen reversed.
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        layout.addWidget(self.table, stretch=1)

        self.status_label = QLabel("Not read yet - press GET PARAMS.")
        layout.addWidget(self.status_label)

        # Edits waiting to be written: name -> new value. Kept apart from
        # the table so a filter or a re-sort cannot lose them.
        self._edits = {}
        # Typed since the last Write, while that is still on its way.
        self._typed_since = {}
        # Written without an answer: name -> all that was sent. The aircraft
        # may have it, so its old value is one to write as well.
        self._unsure = {}
        # True while the table is being filled, so filling it does not
        # look like editing.
        self._loading = False

    def keyPressEvent(self, event):
        """Enter ends what is being typed, and presses no button.

        A dialog gives it to its first button, and that is Refresh: the edits
        not written yet were gone with a filter typed and Enter. On a button
        of its own it presses that one, as ever.
        """
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not isinstance(self.focusWidget(), QPushButton)):
            return
        super().keyPressEvent(event)

    def set_progress(self, got, total, percent=False):
        if percent:
            self.status_label.setText("Reading... %d%% downloaded" % got)
        else:
            self.status_label.setText(
                "Reading... %d of %d" % (got, total) if total
                else "Reading... %d so far" % got)

    def set_params(self, params):
        """Replace the table with a fresh reading."""
        self._params = dict(params)
        self._edits = {}
        self._typed_since, self._unsure = {}, {}
        self._loading = True
        # Sorting while filling is both slow and wrong - rows move under
        # the insert - so it goes off for the duration.
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        for name in sorted(self._params):
            value, ptype = self._params[name]
            row = self.table.rowCount()
            self.table.insertRow(row)
            name_item = QTableWidgetItem(name)
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, name_item)
            # Sorts by number, shows the formatted text.
            value_item = NumericItem(format_param_value(value, ptype), value)
            value_item.setToolTip(
                "%s  (%s)" % (name, PARAM_TYPE_NAMES.get(ptype, str(ptype))))
            self.table.setItem(row, 1, value_item)
        self.table.setSortingEnabled(True)
        # Whatever the header was left indicating, a freshly read list
        # comes back in the order it reads best.
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self._loading = False
        self._refresh_write_button()
        self._apply_filter()

    EDITED_BRUSH = QColor("#ffc107")

    def _on_item_changed(self, item):
        """A value was typed. Remember it; nothing is sent yet."""
        if self._loading or item.column() != 1:
            return
        name_item = self.table.item(item.row(), 0)
        if name_item is None:
            return
        name = name_item.text()
        original, ptype = self._params.get(name, (None, None))
        if original is None:
            return
        text = item.text().strip()
        try:
            value = float(text)
            if not math.isfinite(value):
                raise ValueError(text)      # "nan" and "inf" are, to Python
            struct.pack("<f", value)        # as it is sent: may be too large
        except (ValueError, OverflowError) as wrong:
            # Not a number. Put the vehicle's value back rather than
            # leaving something unsendable in the cell.
            self._set_cell(item, format_param_value(original, ptype), original)
            self._edits.pop(name, None)
            self._typed_since.pop(name, None)
            self._mark_row(item.row(), False)
            self.status_label.setText("%s: %s - left unchanged" % (
                name, "too large a number" if isinstance(wrong, OverflowError)
                else "not a number"))
            self._refresh_write_button()
            return
        if ptype in PARAM_INT_TYPES:
            value = float(int(round(value)))
        changed = name in self._unsure or (
            abs(value - original) > 1e-9
            and not same_param_value(value, original))
        self._typed_since[name] = value
        if changed:
            self._edits[name] = value
        else:
            self._edits.pop(name, None)
        # Re-show it the way the rest of the column is written, and keep
        # the sort key in step with what is displayed.
        self._set_cell(item, format_param_value(value, ptype), value)
        self._mark_row(item.row(), changed)
        self._refresh_write_button()

    def _set_cell(self, item, text, value):
        """Set text and sort key without it counting as another edit."""
        was, self._loading = self._loading, True
        item.setText(text)
        if isinstance(item, NumericItem):
            item._value = float(value)
        self._loading = was

    def _mark_row(self, row, edited):
        # A colour is a change to the cell as Qt sees it, and was read back
        # as another edit of the value in it.
        was, self._loading = self._loading, True
        for col in range(self.table.columnCount()):
            cell = self.table.item(row, col)
            if cell is not None:
                cell.setForeground(self.EDITED_BRUSH if edited
                                   else self.table.palette().text())
        self._loading = was

    def _refresh_write_button(self):
        n = len(self._edits)
        self.write_btn.setText("Write (%d)" % n if n else "Write")
        self.write_btn.setEnabled(bool(n))

    def _write(self):
        """Show what is about to change, then ask for it to be sent."""
        if MACOS:
            # A button takes no focus there: a value still being typed was
            # left out of the question, and went out with the rest.
            self.table.setFocus()
        if not self._edits:
            return
        lines = []
        for name in sorted(self._edits):
            old_value, ptype = self._params[name]
            old = format_param_value(old_value, ptype)
            if name in self._unsure:
                old = " or ".join(dict.fromkeys([old] + [
                    format_param_value(v, ptype)
                    for v in self._unsure[name]]))
            lines.append("%s:  %s  ->  %s"
                         % (name, old,
                            format_param_value(self._edits[name], ptype)))
        shown = "\n".join(lines[:15])
        if len(lines) > 15:
            shown += "\n... and %d more" % (len(lines) - 15)
        reply = QMessageBox.question(
            self, "Write parameters",
            "Write %d parameter%s to the vehicle?\n\n%s\n\n"
            "A wrong value can leave the aircraft unflyable."
            % (len(lines), "" if len(lines) == 1 else "s", shown),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        self._typed_since = {}
        self.write_requested.emit(
            {n: (v, self._params[n][1]) for n, v in self._edits.items()})

    def note_changed(self, name, value):
        """The aircraft has another value for this one now, and not from
        here. One being edited is left as it was typed."""
        if name not in self._params:
            return
        ptype = self._params[name][1]
        self._params[name] = (value, ptype)
        self._unsure.pop(name, None)
        row = self._row_for(name)
        cell = None if row is None else self.table.item(row, 1)
        if (cell is not None and name not in self._edits
                and not self._being_typed(row)):
            self._set_cell(cell, format_param_value(value, ptype), value)

    def _being_typed(self, row):
        """Whether the box for typing a value is open on this row."""
        return any(not box.isHidden()
                   and self.table.rowAt(box.geometry().center().y()) == row
                   for box in self.table.viewport().findChildren(QLineEdit))

    def set_write_progress(self, done, total):
        self.status_label.setText("Writing... %d of %d" % (done, total))

    def set_write_results(self, results):
        """What the aircraft actually took.

        A value it clamped is not the value that was asked for, and
        saying "written" over the top of that would be a lie the pilot
        acts on.
        """
        took = clamped = lost = 0
        for name, (wanted, got) in results.items():
            row = self._row_for(name)
            newer = self._typed_since.pop(name, None)
            if got is None:
                lost += 1
                tried = self._unsure.setdefault(name, [])
                if wanted not in tried:
                    tried.append(wanted)
                if newer is not None and name not in self._edits:
                    # The old value, typed back: one to write, now.
                    self._edits[name] = newer
                    if row is not None:
                        self._mark_row(row, True)
                continue
            ptype = self._params.get(name, (0, 0))[1]
            self._params[name] = (got, ptype)
            self._unsure.pop(name, None)
            if newer is None or same_param_value(newer, got):
                self._edits.pop(name, None)
            else:
                # Typed while this one was being written: that stays.
                self._edits[name] = newer
                if row is not None:
                    self._mark_row(row, True)
                row = None
            if row is not None:
                cell = self.table.item(row, 1)
                if cell is not None:
                    self._set_cell(cell, format_param_value(got, ptype), got)
                self._mark_row(row, False)
            if (abs(got - wanted) > 1e-6
                    and not same_param_value(got, wanted)):
                clamped += 1
            else:
                took += 1
        parts = ["%d written" % took]
        if clamped:
            parts.append("%d changed by the aircraft" % clamped)
        if lost:
            parts.append("%d not confirmed: the aircraft may have %s - still "
                         "edited" % (lost, "it" if lost == 1 else "them"))
        self.status_label.setText(", ".join(parts))
        self._refresh_write_button()

    def _row_for(self, name):
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.text() == name:
                return row
        return None

    def _apply_filter(self):
        text = self.filter_edit.text().strip().upper()
        shown = 0
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            hide = bool(text) and text not in item.text().upper()
            self.table.setRowHidden(row, hide)
            shown += not hide
        total = self.table.rowCount()
        if not total:
            self.status_label.setText("Not read yet - press GET PARAMS.")
        elif shown == total:
            self.status_label.setText("%d parameters" % total)
        else:
            self.status_label.setText("%d of %d parameters" % (shown, total))

    def _save(self):
        if not self._params:
            return
        name = "parameters.param"
        if MACOS:
            # A Mac program starts in "/", where nothing can be saved.
            name = str(Path(QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DocumentsLocation)
                or Path.home()) / name)
        path, _ = QFileDialog.getSaveFileName(
            self, "Save parameters", name,
            "Parameter file (*.param);;All files (*)")
        come_back(self)
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                # The format Mission Planner and MAVProxy both read.
                for name in sorted(self._params):
                    value, ptype = self._params[name]
                    fh.write("%s,%s\n" % (name,
                                          format_param_value(value, ptype)))
        except OSError as e:
            # Or the line went on saying that the one before was saved.
            self.status_label.setText("Not saved")
            QMessageBox.warning(self, "Could not save",
                                "Writing the file failed: %s" % e)
            return
        self.status_label.setText("Saved %d parameters to %s"
                                  % (len(self._params), path))


# Height of the command buttons in the Preflight Calibration, Flight Mode
# and Guided Control panels. Their natural height is 20px - what a 10px
# font and 3px of padding come to - which on a Mac reads as a thin strip
# rather than something you would reach for in flight.
#
def _panel_margins(layout, *released):
    """Set a panel's inside padding.

    macOS uses PANEL_MARGINS for every panel. Windows is given whatever
    that panel shipped with, passed here by the caller so the value stays
    beside the panel it belongs to - and where a panel never set any, the
    caller passes none and Windows is left to its style's own default.
    """
    if PANEL_MARGINS is not None:
        layout.setContentsMargins(*PANEL_MARGINS)
    elif released:
        layout.setContentsMargins(*released)


def _set_button_height(panel, height=CONTROL_BUTTON_H):
    """Give every button in a panel a minimum height.

    Does nothing where height is None, which is Windows: its buttons are
    the height its own style makes them, as they were in V2.1.7, and the
    column there is laid out around that.

    A minimum height rather than the stylesheet padding that sets it
    otherwise, because ModePanel swaps whole stylesheets as the mode
    changes - normal, active, RTL, pending, abort, VTOL - and a padding
    written into one of them would have to be written into all of them
    and kept in step. A minimum survives any amount of restyling.
    """
    if height is None:
        return
    for btn in panel.findChildren(QPushButton):
        btn.setMinimumHeight(height)


class ModePanel(QGroupBox):
    """Row of flight-mode buttons; highlights whichever mode is currently
    active based on telemetry, so it also works as a mode indicator."""

    # Order matches the request: Manual, FBWA, Cruise, Loiter, AUTO, RTL,
    # Takeoff, Autoland, Autotune (lands directly below RTL in the
    # 3-column grid), Guided.
    MODE_ORDER = ["MANUAL", "FBWA", "CRUISE", "LOITER", "AUTO", "RTL", "TAKEOFF", "AUTOLAND", "AUTOTUNE", "GUIDED"]

    # The QuadPlane modes, behind one menu rather than seven more buttons.
    # A tailsitter or a quadplane has these as well as everything above,
    # and a pure fixed wing has none of them - a menu costs nothing on the
    # airframes that cannot use it.
    VTOL_MODES = ["QSTABILIZE", "QHOVER", "QLOITER", "QLAND", "QRTL",
                  "QAUTOTUNE", "QACRO"]

    mode_requested = Signal(str)
    fly_to_requested = Signal()
    abort_landing_requested = Signal()
    landing_held_back = Signal()

    # For so long after ABORT LANDING has become AUTOLAND again, a press was
    # still meant for the abort.
    ABORT_AGAIN_S = 2.0

    NORMAL_STYLE = "font-size: 10px; padding: 3px 4px;"
    ACTIVE_STYLE = "background-color: #2a6; color: white; font-weight: bold; font-size: 10px; padding: 3px 4px;"
    RTL_STYLE = "background-color: #a33; color: white; font-size: 10px; padding: 3px 4px;"
    # Orange, and not the green every other active mode gets: while this
    # button is lit it does something different from the label it was
    # pressed under, and it should not look like the rest of the row.
    ABORT_STYLE = "background-color: #e07a00; color: white; font-weight: bold; font-size: 10px; padding: 3px 4px;"
    ABORT_TEXT = "ABORT LANDING"
    # Asked for, not yet confirmed by the aircraft. Yellow because it sits
    # between the resting colours and the active green and reads as "on
    # its way" - and dark text, because nothing is legible in white on it.
    # Deliberately not the abort button's orange: that means something is
    # happening now, this means something is still being asked for.
    PENDING_STYLE = ("background-color: #d8b400; color: #2a2200; "
                     "font-weight: bold; font-size: 10px; padding: 3px 4px;")
    # Same weight of colour as RTL's red and the active-mode green, so it
    # reads as one of the panel's coloured controls rather than a sore thumb.
    FLY_TO_STYLE = "background-color: #36a; color: white; font-size: 10px; padding: 3px 4px;"
    # Light purple, and dark text on it: white on a colour this pale is
    # barely there. The menu indicator is drawn by the style rather than
    # painted here, so it takes the same foreground colour.
    VTOL_STYLE = ("background-color: #b39ddb; color: #241a3a; "
                  "font-size: 10px; padding: 3px 4px;")
    # The menu is a child of the button, so without a sheet of its own it
    # inherits the button's pale purple and becomes unreadable against the
    # rest of the app. Dark like every other panel, with the purple kept
    # only as the highlight, which is where it says what the menu belongs
    # to without having to be the whole background.
    VTOL_MENU_STYLE = """
        QMenu {
            background-color: #2b2f33;
            color: #e6e6e6;
            border: 1px solid #b39ddb;
            font-size: 10px;
            padding: 2px;
        }
        QMenu::item { padding: 4px 16px; }
        QMenu::item:selected { background-color: #b39ddb; color: #241a3a; }
    """

    def __init__(self, parent=None):
        super().__init__("Flight Mode", parent)
        grid = QGridLayout(self)
        grid.setSpacing(CONTROL_BUTTON_GAP)
        _panel_margins(grid, 6, 10, 6, 6)
        self.buttons = {}
        # True while the aircraft is actually in AUTOLAND, which is when
        # that one button stops being a mode request and becomes the way
        # out of the approach.
        self._landing = False
        self._landing_over_at = float("-inf")
        # The mode the aircraft reports, and the one asked for but not yet
        # confirmed. Kept so either can be repainted without the other
        # being passed in again.
        self._active = None
        self._pending = None
        for i, name in enumerate(self.MODE_ORDER):
            btn = QPushButton(name)
            btn.setStyleSheet(self.RTL_STYLE if name == "RTL" else self.NORMAL_STYLE)
            if name == "AUTOLAND":
                btn.clicked.connect(self._autoland_clicked)
            else:
                btn.clicked.connect(
                    lambda checked=False, n=name: self.mode_requested.emit(n))
            grid.addWidget(btn, i // 3, i % 3)
            self.buttons[name] = btn

        # Not a flight mode but the same kind of "go and do this" control,
        # and this is where the eye already is. Kept out of self.buttons so
        # set_active_mode never restyles it as though it were a mode.
        self.fly_to_btn = QPushButton("FLY TO LAT / LON")
        self.fly_to_btn.setStyleSheet(self.FLY_TO_STYLE)
        # White to match the button's own label - the source artwork is
        # black, which on this blue would read as a smudge.
        self.fly_to_btn.setIcon(globe_icon(12, gap=7))
        self.fly_to_btn.setIconSize(QSize(12 + 7, 12))
        self.fly_to_btn.setToolTip(
            "Type a coordinate and send the vehicle there in GUIDED mode."
        )
        self.fly_to_btn.clicked.connect(self.fly_to_requested)

        # The VTOL menu. Kept out of self.buttons for the same reason as
        # Fly To: set_active_mode restyles that dictionary wholesale, and
        # this one carries whichever Q mode is running rather than a mode
        # of its own.
        self.vtol_btn = QPushButton("VTOL")
        self.vtol_btn.setStyleSheet(self.VTOL_STYLE)
        self.vtol_btn.setToolTip("QuadPlane modes")
        menu = QMenu(self.vtol_btn)
        menu.setStyleSheet(self.VTOL_MENU_STYLE)
        for name in self.VTOL_MODES:
            menu.addAction(
                name,
                lambda checked=False, n=name: self.mode_requested.emit(n))
        self.vtol_btn.setMenu(menu)
        self._centre_vtol_label()

        # Row 3: GUIDED, VTOL, Fly To - one column each.
        last_row = (len(self.MODE_ORDER) - 1) // 3
        grid.addWidget(self.vtol_btn, last_row, 1)
        grid.addWidget(self.fly_to_btn, last_row, 2)

        # Last, so it reaches every button above including VTOL and Fly To.
        _set_button_height(self)

    def _centre_vtol_label(self):
        """Put VTOL back in the middle of its own button.

        A button with a menu has the indicator's width taken off the
        label's rectangle before the text is centred, so the word ends up
        centred in what is left - half the arrow's width to the left of
        the button's real centre. Padding the other side by the same
        amount puts it back. The width is asked of the style rather than
        assumed, because it is a theme and DPI dependent number.
        """
        # The metric is only right once the style has been applied to the
        # widget: asked before that, it answers for the default style and
        # comes back several pixels short.
        self.vtol_btn.ensurePolished()
        opt = QStyleOptionButton()
        opt.initFrom(self.vtol_btn)
        arrow = self.vtol_btn.style().pixelMetric(
            QStyle.PixelMetric.PM_MenuButtonIndicator, opt, self.vtol_btn)
        pad = "padding: 3px 4px 3px %dpx;" % (4 + max(0, arrow))
        base = self.VTOL_STYLE.replace("padding: 3px 4px;", "")
        active = self.ACTIVE_STYLE.replace("padding: 3px 4px;", "")
        # Both styles this button wears need it - otherwise the word jumps
        # sideways the moment a Q mode goes active.
        self._vtol_rest = base + pad
        self._vtol_active = active + pad
        self.vtol_btn.setStyleSheet(self._vtol_rest)

    def _autoland_clicked(self):
        """One button, two jobs, decided by what the aircraft is doing.

        Driven by the mode actually reported in telemetry rather than by
        what was last pressed, so a landing begun from the transmitter or
        from another GCS still offers the way out, and a request that the
        aircraft refused never leaves this armed.
        """
        if self._landing:
            self.abort_landing_requested.emit()
        elif (time.monotonic() - self._landing_over_at
              < self.ABORT_AGAIN_S):
            # The second press of a quick double one: it started the landing
            # again that the first had broken off.
            self.landing_held_back.emit()
        else:
            self.mode_requested.emit("AUTOLAND")

    def set_pending_mode(self, mode_name):
        """A mode has been asked for and not yet confirmed - or "" for none.

        Repainted through set_active_mode so there is one place that
        decides what every button looks like, rather than two that can
        disagree.
        """
        self._pending = mode_name or None
        self.set_active_mode(self._active)

    def set_active_mode(self, mode_name):
        self._active = mode_name
        # Confirmed: the aircraft is in the mode that was asked for, so
        # there is nothing pending even if the link's own signal has not
        # arrived yet.
        if self._pending is not None and mode_name == self._pending:
            self._pending = None
        if self._landing and mode_name not in (None, "AUTOLAND"):
            self._landing_over_at = time.monotonic()
        self._landing = mode_name == "AUTOLAND"
        # The menu button doubles as the indicator for everything under
        # it: seven modes share one square of panel, so it has to say
        # which one is running rather than only that one of them is.
        in_vtol = mode_name in self.VTOL_MODES
        # The menu button stands in for whichever of its seven modes is
        # running, so it has to carry a pending one too - otherwise asking
        # for QLOITER looks like nothing happened at all.
        pending_vtol = (not in_vtol and self._pending in self.VTOL_MODES)
        self.vtol_btn.setText(
            mode_name if in_vtol else (self._pending if pending_vtol
                                       else "VTOL"))
        self.vtol_btn.setStyleSheet(
            self._vtol_active if in_vtol
            else (self.PENDING_STYLE if pending_vtol else self._vtol_rest))
        land = self.buttons["AUTOLAND"]
        land.setText(self.ABORT_TEXT if self._landing else "AUTOLAND")
        land.setToolTip(
            "Break off the approach and climb away in "
            f"{MavlinkLink.ABORT_LANDING_MODE}"
            if self._landing else "Fly the automatic landing approach"
        )
        for name, btn in self.buttons.items():
            if name == "AUTOLAND" and self._landing:
                # Deliberately not the active-mode green. It is in
                # AUTOLAND, but pressing it now leaves AUTOLAND.
                btn.setStyleSheet(self.ABORT_STYLE)
            elif name == mode_name:
                btn.setStyleSheet(self.ACTIVE_STYLE)
            elif name == self._pending:
                # Taken, and still being sent. Ahead of RTL's red and the
                # resting style, so the press is visible wherever it landed.
                btn.setStyleSheet(self.PENDING_STYLE)
            elif name == "RTL":
                btn.setStyleSheet(self.RTL_STYLE)
            else:
                btn.setStyleSheet(self.NORMAL_STYLE)


def globe_icon(px: int, color: str = "#ffffff", gap: int = 0) -> QIcon:
    """A wireframe lat/lon globe, drawn rather than loaded from a file.

    Drawn because it has to work at about 14px on a button: a bitmap
    scaled down to that turns the fine grid into grey mush, and it would
    also arrive the wrong colour for a blue background. Painting it means
    it stays crisp at any DPI and takes the colour it is asked for.

    Deliberately fewer grid lines than a full globe illustration - at this
    size any more merge into a solid disc.

    `gap` adds empty space to the right of the globe, inside the icon. Qt
    centres a button's icon and text as one group with no spacing control
    between them, so carrying the gap in the artwork is what pushes the
    globe clear of the label.
    """
    scale = 4                       # supersample, then scale down smoothly
    s = px * scale
    pm = QPixmap(s + gap * scale, s)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(s * 0.055)
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)

    margin = s * 0.06
    r = (s - 2 * margin) / 2.0
    c = QPointF(s / 2.0, s / 2.0)

    painter.drawEllipse(c, r, r)                       # the sphere itself
    painter.drawLine(QPointF(c.x() - r, c.y()),
                     QPointF(c.x() + r, c.y()))        # equator, edge on
    painter.drawLine(QPointF(c.x(), c.y() - r),
                     QPointF(c.x(), c.y() + r))        # meridian, edge on

    # Latitudes: circles of shrinking radius, so they sit inside the sphere
    # rather than being drawn as if flat.
    for frac in (0.5,):
        dy = r * frac
        half_width = r * math.sqrt(max(0.0, 1.0 - frac * frac))
        for sign in (-1, 1):
            painter.drawEllipse(QPointF(c.x(), c.y() + dy * sign),
                                half_width, r * 0.13)
    # Meridians, seen at an angle - narrower ellipses on the same axis.
    for frac in (0.5,):
        painter.drawEllipse(c, r * frac, r)
    painter.end()

    return QIcon(pm.scaled(px + gap, px,
                           Qt.IgnoreAspectRatio, Qt.SmoothTransformation))


class ElidedLabel(QLabel):
    """One line that shortens its text with an ellipsis instead of wrapping.

    These lines carry command feedback and connection errors, and some of
    those run long - a Windows socket error in Turkish is well over a
    hundred characters. Wrapped, it became two or three lines, which grew
    the left column, which lives in a scroll area, which put a scrollbar
    down the whole panel over one message.

    The full text stays in the tooltip, so nothing is lost by shortening
    it on screen.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ""
        self.setWordWrap(False)
        # Ignored horizontally: a long message must not widen the column
        # either, which would produce a horizontal scrollbar instead.
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def setText(self, text):
        self._full = text or ""
        self.setToolTip(self._full)
        self._apply_elision()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_elision()

    def _apply_elision(self):
        width = max(0, self.width())
        super().setText(
            self.fontMetrics().elidedText(self._full, Qt.ElideRight, width)
        )


class MarqueeLabel(QLabel):
    """One line of text that scrolls itself only when it doesn't fit.

    Pre-arm reasons run long ("PreArm: GPS horiz error 1.85m") and the space
    beside the Force ARM checkbox is narrow. Eliding would hide the specific
    figure, which is the part worth reading, so it scrolls instead - and
    sits still when the text already fits, so a short reason doesn't wander
    about for no reason.
    """

    # ~62 px/s. At the original 1px/40ms (25 px/s) a long pre-arm reason
    # took over half a minute to scroll past once, which is no use at all
    # when the whole point is reading the end of it. A 16ms tick is also
    # smoother than covering the same ground in bigger jumps.
    STEP_PX = 1
    TICK_MS = 16
    PAUSE_MS = 1200          # hold at the start before scrolling begins

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""
        self._offset = 0
        self._pause_ticks = 0
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self._tick)

    def setMessage(self, text: str):
        if text == self._text:
            return
        self._text = text or ""
        self._offset = 0
        self._pause_ticks = self.PAUSE_MS // self.TICK_MS
        self.setToolTip(self._text)     # the full text, always readable
        self._restart()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._restart()

    def _text_width(self):
        return self.fontMetrics().horizontalAdvance(self._text)

    def _restart(self):
        if self._text and self._text_width() > self.width():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._offset = 0

    def _tick(self):
        if self._pause_ticks > 0:
            self._pause_ticks -= 1
            return
        # Scroll one full text width plus a gap, then wrap and pause again.
        span = self._text_width() + 30
        self._offset += self.STEP_PX
        if self._offset >= span:
            self._offset = 0
            self._pause_ticks = self.PAUSE_MS // self.TICK_MS
        self.update()

    def paintEvent(self, event):
        if not self._text:
            return
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        painter.setFont(self.font())
        y = self.fontMetrics().ascent() + (
            self.height() - self.fontMetrics().height()) // 2
        painter.drawText(-self._offset, y, self._text)
        # Second copy trailing the first, so the line reads continuously
        # rather than blanking between passes.
        if self._timer.isActive():
            painter.drawText(-self._offset + self._text_width() + 30, y, self._text)
        painter.end()


class ArmDisarmPanel(QGroupBox):
    """
    ARM/DISARM controls, kept as their own group below the flight modes.

    ARM is a single instant click (optionally forced via the checkbox,
    matching the mode buttons' philosophy).

    DISARM is different on purpose: it always sends a *forced* disarm
    (ArduPilot generally rejects a normal disarm mid-flight anyway), and
    only fires after the button is held down continuously for
    HOLD_DURATION_MS - a physical safeguard against an accidental click
    instantly cutting power, with the hold itself serving as the
    confirmation (no extra dialog on top of it).
    """

    HOLD_DURATION_MS = 2500
    HOLD_TICK_MS = 50

    # (arm: bool, force: bool) - ARM path only
    arm_requested = Signal(bool, bool)
    params_requested = Signal()
    get_params_requested = Signal()
    # Fired once, only after a completed hold on DISARM (HOLD_DURATION_MS)
    force_disarm_requested = Signal()

    ARM_STYLE = "background-color: #2a6; color: white; font-weight: bold; font-size: 10px; padding: 3px 4px;"
    ARM_ACTIVE_STYLE = "background-color: #184; color: white; font-weight: bold; border: 2px solid white; font-size: 10px; padding: 3px 4px;"
    DISARM_STYLE = "background-color: #666; color: white; font-weight: bold; font-size: 10px; padding: 3px 4px;"
    DISARM_ACTIVE_STYLE = "background-color: #444; color: white; font-weight: bold; border: 2px solid white; font-size: 10px; padding: 3px 4px;"

    def __init__(self, parent=None):
        super().__init__("Arm / Disarm", parent)
        layout = QVBoxLayout(self)
        layout.setSpacing(4)
        _panel_margins(layout, 6, 10, 6, 6)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        self.arm_btn = QPushButton("ARM")
        self.disarm_btn = QPushButton("Hold to DISARM")
        btn_row.addWidget(self.arm_btn)
        btn_row.addWidget(self.disarm_btn)
        layout.addLayout(btn_row)

        self.disarm_progress = QProgressBar()
        self.disarm_progress.setRange(0, self.HOLD_DURATION_MS)
        self.disarm_progress.setValue(0)
        self.disarm_progress.setTextVisible(False)
        self.disarm_progress.setFixedHeight(5)
        layout.addWidget(self.disarm_progress)

        force_row = QHBoxLayout()
        force_row.setSpacing(8)
        self.force_checkbox = QCheckBox("Force ARM (bypass pre-arm safety checks)")
        force_row.addWidget(self.force_checkbox)
        # The reason the vehicle won't arm, in the space to the right.
        self.prearm_label = MarqueeLabel()
        self.prearm_label.setStyleSheet("color: #e6a23c; font-size: 10px;")
        self.prearm_label.setMinimumWidth(60)
        force_row.addWidget(self.prearm_label, stretch=1)
        # At the end of the same row. The pre-arm reason keeps the stretch
        # and simply gets less of it - it scrolls when it does not fit, so
        # a long one is still readable, where a fixed share of the row
        # would have been taken from it whether there was a reason or not.
        # Reading them is a separate act from looking at them: the list
        # is a minute of radio on some links, so it happens when it is
        # asked for and not a moment before.
        self.get_params_btn = QPushButton("GET PARAMS")
        self.get_params_btn.setMinimumWidth(112)
        self.get_params_btn.setStyleSheet(
            "background-color: #3a4a5a; color: #e6e6e6; "
            "font-size: 10px; font-weight: bold; padding: 3px 8px;")
        self.get_params_btn.setToolTip(
            "Read the parameter list from the vehicle now")
        self.get_params_btn.clicked.connect(self.get_params_requested)
        force_row.addWidget(self.get_params_btn)

        self.params_btn = QPushButton("PARAMS")
        # Wide enough that the count it grows into - PARAMS 1234/1300 -
        # does not make the button jump about while the list comes in.
        self.params_btn.setMinimumWidth(112)
        self.params_btn.setStyleSheet(
            "background-color: #3a4a5a; color: #e6e6e6; "
            "font-size: 10px; font-weight: bold; padding: 3px 8px;")
        self.params_btn.setToolTip("Show the parameters read from the vehicle")
        self.params_btn.clicked.connect(self.params_requested)
        force_row.addWidget(self.params_btn)
        layout.addLayout(force_row)

        self.arm_btn.clicked.connect(
            lambda: self.arm_requested.emit(True, self.force_checkbox.isChecked())
        )

        self._hold_elapsed_ms = 0
        self._hold_timer = QTimer(self)
        self._hold_timer.setInterval(self.HOLD_TICK_MS)
        self._hold_timer.timeout.connect(self._tick_hold)
        self.disarm_btn.pressed.connect(self._start_hold)
        self.disarm_btn.released.connect(self._cancel_hold)

        # Every button in this panel, which is ARM and Hold to DISARM
        # plus GET PARAMS and PARAMS. The latter two share their row with
        # the Force ARM checkbox, so that row is as tall as a button now
        # and this panel accounts for two of the column's button rows -
        # see CONTROL_BUTTON_H, which is what pays for them.
        _set_button_height(self)

        self.set_armed_state(None)

    def _start_hold(self):
        self._hold_elapsed_ms = 0
        self.disarm_progress.setValue(0)
        self._hold_timer.start()

    def _cancel_hold(self):
        self._hold_timer.stop()
        self._hold_elapsed_ms = 0
        self.disarm_progress.setValue(0)

    def _tick_hold(self):
        self._hold_elapsed_ms += self.HOLD_TICK_MS
        self.disarm_progress.setValue(min(self._hold_elapsed_ms, self.HOLD_DURATION_MS))
        if self._hold_elapsed_ms >= self.HOLD_DURATION_MS:
            self._hold_timer.stop()
            self.disarm_progress.setValue(0)
            self.force_disarm_requested.emit()

    def set_prearm_reason(self, text: str):
        self.prearm_label.setMessage(text or "")

    def set_armed_state(self, armed):
        """armed: True, False, or None (unknown yet)."""
        if armed is True:
            self.arm_btn.setStyleSheet(self.ARM_ACTIVE_STYLE)
            self.disarm_btn.setStyleSheet(self.DISARM_STYLE)
        elif armed is False:
            self.arm_btn.setStyleSheet(self.ARM_STYLE)
            self.disarm_btn.setStyleSheet(self.DISARM_ACTIVE_STYLE)
        else:
            self.arm_btn.setStyleSheet(self.ARM_STYLE)
            self.disarm_btn.setStyleSheet(self.DISARM_STYLE)


class PreflightCalPanel(QGroupBox):
    """
    One press-and-hold button that triggers gyro + baro preflight
    calibration. Same hold-to-confirm pattern as the DISARM button - no
    separate dialog, the hold itself is the confirmation.
    """

    HOLD_DURATION_MS = 2500
    HOLD_TICK_MS = 50

    calibration_requested = Signal()

    BTN_STYLE = "font-size: 10px; padding: 3px 4px;"

    def __init__(self, parent=None):
        super().__init__("Preflight Calibration", parent)
        layout = QVBoxLayout(self)
        layout.setSpacing(CONTROL_BUTTON_GAP)
        _panel_margins(layout, 6, 10, 6, 6)

        self.cal_btn = QPushButton("Hold to Calibrate")
        self.cal_btn.setStyleSheet(self.BTN_STYLE)
        layout.addWidget(self.cal_btn)

        self.progress = QProgressBar()
        self.progress.setRange(0, self.HOLD_DURATION_MS)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        layout.addWidget(self.progress)

        self._hold_elapsed_ms = 0
        self._hold_timer = QTimer(self)
        self._hold_timer.setInterval(self.HOLD_TICK_MS)
        self._hold_timer.timeout.connect(self._tick_hold)
        self.cal_btn.pressed.connect(self._start_hold)
        self.cal_btn.released.connect(self._cancel_hold)

        _set_button_height(self)

    def _start_hold(self):
        self._hold_elapsed_ms = 0
        self.progress.setValue(0)
        self._hold_timer.start()

    def _cancel_hold(self):
        self._hold_timer.stop()
        self._hold_elapsed_ms = 0
        self.progress.setValue(0)

    def _tick_hold(self):
        self._hold_elapsed_ms += self.HOLD_TICK_MS
        self.progress.setValue(min(self._hold_elapsed_ms, self.HOLD_DURATION_MS))
        if self._hold_elapsed_ms >= self.HOLD_DURATION_MS:
            self._hold_timer.stop()
            self.progress.setValue(0)
            self.calibration_requested.emit()


class WaypointMissionPanel(QGroupBox):
    """
    Controls for queueing several map-click points into a real onboard
    AUTO mission (see MavlinkLink.upload_and_start_mission), rather than
    the single-point "Fly to Here" click.
    """

    mode_toggled = Signal(bool)
    start_requested = Signal()
    update_requested = Signal()
    clear_requested = Signal()
    # Fired once, only after a completed hold on Clear (HOLD_DURATION_MS) -
    # separate from clear_requested (a plain click, which still fires
    # normally on release regardless of hold duration) so a quick click
    # only tidies the map, while holding also wipes the vehicle's mission.
    clear_mission_requested = Signal()

    HOLD_DURATION_MS = 3000
    HOLD_TICK_MS = 50

    def __init__(self, parent=None):
        super().__init__("Multi-Waypoint Mission", parent)
        layout = QVBoxLayout(self)
        # No released margins to pass: this panel never set any, so on
        # Windows it keeps whatever its style gives it, untouched.
        _panel_margins(layout)

        self.queue_checkbox = QCheckBox("Queue waypoints on map click")
        self.queue_checkbox.toggled.connect(self.mode_toggled)
        layout.addWidget(self.queue_checkbox)

        row = QHBoxLayout()
        self.count_label = QLabel("0 waypoints queued")
        self.start_btn = QPushButton("Start Mission")
        self.start_btn.setEnabled(False)
        self.update_btn = QPushButton("Update")
        self.update_btn.setEnabled(False)
        self.update_btn.setToolTip(
            "Re-send the mission with your edited waypoint altitudes. "
            "The aircraft keeps flying the leg it is on - it does not restart."
        )
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setToolTip(
            "Click: clear the map.\nHold 3s: also erase the mission stored on the vehicle."
        )
        self.start_btn.clicked.connect(self.start_requested)
        self.update_btn.clicked.connect(self.update_requested)
        self.clear_btn.clicked.connect(self.clear_requested)
        row.addWidget(self.count_label, stretch=1)
        row.addWidget(self.start_btn)
        row.addWidget(self.update_btn)
        row.addWidget(self.clear_btn)
        layout.addLayout(row)

        self.clear_hold_progress = QProgressBar()
        self.clear_hold_progress.setRange(0, self.HOLD_DURATION_MS)
        self.clear_hold_progress.setValue(0)
        self.clear_hold_progress.setTextVisible(False)
        self.clear_hold_progress.setFixedHeight(4)
        layout.addWidget(self.clear_hold_progress)

        self._clear_hold_elapsed_ms = 0
        self._clear_hold_timer = QTimer(self)
        self._clear_hold_timer.setInterval(self.HOLD_TICK_MS)
        self._clear_hold_timer.timeout.connect(self._tick_clear_hold)
        self.clear_btn.pressed.connect(self._start_clear_hold)
        self.clear_btn.released.connect(self._cancel_clear_hold)
        # Held to the end, the aircraft's mission is gone, and the map goes
        # with it as the button is let go. The click does that - but let go
        # beside the button there is no click, and the map went on showing a
        # mission the aircraft did not have.
        self._clear_hold_done = False
        self.clear_btn.clicked.connect(self._clear_was_clicked)

    def _start_clear_hold(self):
        self._clear_hold_elapsed_ms = 0
        self.clear_hold_progress.setValue(0)
        self._clear_hold_timer.start()

    def _cancel_clear_hold(self):
        self._clear_hold_timer.stop()
        self._clear_hold_elapsed_ms = 0
        self.clear_hold_progress.setValue(0)
        if self._clear_hold_done:
            # The click, if there is one, is next.
            QTimer.singleShot(0, self._clear_let_go_beside)

    def _clear_was_clicked(self):
        self._clear_hold_done = False

    def _clear_let_go_beside(self):
        if self._clear_hold_done:
            self._clear_hold_done = False
            self.clear_requested.emit()

    def _tick_clear_hold(self):
        self._clear_hold_elapsed_ms += self.HOLD_TICK_MS
        self.clear_hold_progress.setValue(min(self._clear_hold_elapsed_ms, self.HOLD_DURATION_MS))
        if self._clear_hold_elapsed_ms >= self.HOLD_DURATION_MS:
            self._clear_hold_timer.stop()
            self.clear_hold_progress.setValue(0)
            self._clear_hold_done = True
            self.clear_mission_requested.emit()

    def set_can_update(self, can_update: bool):
        self.update_btn.setEnabled(can_update)

    def set_count(self, count):
        self.count_label.setText(f"{count} waypoint{'s' if count != 1 else ''} queued")
        self.start_btn.setEnabled(count > 0)
        # Clear stays enabled regardless of the current queue count -
        # markers from a previously-started mission can still be visible
        # on the map even when the active queue is empty, and clicking
        # Clear with nothing to clear is harmless.


class MissionStartDialog(QDialog):
    """How high the mission flies, and what that height is measured from.

    Mission Planner asks the same question as a Frame column, one row per
    waypoint. Asked once for the mission instead, because that is the
    choice a pilot actually makes: a plan is flown relative to home, or
    above sea level, or following the ground - not a different datum every
    leg. Whatever is chosen here goes on every point in the batch.

    It replaced a bare QInputDialog.getDouble, which is why the altitude
    box is a spin box with the same range and no decimals: the same
    question, answered the same way, with a second one underneath it.
    """

    # Name, what it is measured from, and the wire name the link knows.
    # The order is Mission Planner's, and Relative is first because it is
    # the default and the overwhelmingly common answer.
    FRAMES = (
        ("Relative", "above home, where the aircraft armed", "RELATIVE"),
        ("Absolute", "above mean sea level", "ABSOLUTE"),
        ("Terrain", "above the ground under each waypoint", "TERRAIN"),
    )

    # What happens when the aircraft reaches the end of the mission.
    #
    # RTL sends nothing extra. An ArduPilot mission that runs out of
    # items returns home on its own, so the option names what the
    # aircraft already does rather than adding a command to make it do
    # it - which is why it is first and why it is the default: it is the
    # behaviour every mission this has ever uploaded already had.
    #
    # Loiter is the one that changes the mission. The last waypoint goes
    # out as LOITER_UNLIM instead of an ordinary waypoint, and the
    # aircraft circles there until it is told otherwise.
    ENDINGS = (
        ("RTL", "the aircraft returns home when the mission ends", "RTL"),
        ("Loiter", "the aircraft circles the last waypoint until you tell "
                   "it otherwise", "LOITER"),
    )

    def __init__(self, count, alt, frame="RELATIVE", end="RTL", parent=None,
                 absolute=None):
        """absolute is the height offered above sea level, when Absolute is
        the frame it opens on - remembered from the mission before. The one
        above home stood there, 119 m for an aircraft at 1235 m."""
        super().__init__(parent)
        self.setWindowTitle("Start Mission")

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Fly through %d waypoint%s."
            % (count, "" if count == 1 else "s")))

        form = QFormLayout()
        self.alt_spin = NumberBox()
        self.alt_spin.setRange(0.0, 1000.0)
        self.alt_spin.setDecimals(0)
        self.alt_spin.setSuffix(" m")
        self.alt_spin.setValue(float(alt))
        form.addRow("Altitude", self.alt_spin)

        self.frame_combo = QComboBox()
        for name, _note, key in self.FRAMES:
            self.frame_combo.addItem(name, key)
        at = self.frame_combo.findData(frame)
        self.frame_combo.setCurrentIndex(at if at >= 0 else 0)
        form.addRow("Frame", self.frame_combo)
        self._offers = None
        if frame == "ABSOLUTE" and absolute is not None:
            if absolute > self.alt_spin.maximum():
                self.alt_spin.setMaximum(float(math.ceil(absolute)) + 1000.0)
            above_home = self.alt_spin.value()
            self.alt_spin.setValue(float(absolute))
            self._offers = (above_home, self.alt_spin.value())
            self.frame_combo.currentIndexChanged.connect(self._offer_height)

        self.end_combo = QComboBox()
        for name, _note, key in self.ENDINGS:
            self.end_combo.addItem(name, key)
        at = self.end_combo.findData(end)
        self.end_combo.setCurrentIndex(at if at >= 0 else 0)
        form.addRow("At the end", self.end_combo)
        layout.addLayout(form)
        self.limits = QLabel()
        self.limits.setStyleSheet("color: #e74c3c; font-size: 10px;")
        self.limits.hide()
        layout.addWidget(self.limits)

        # What the two choices mean, in words, under them. "Relative" and
        # "Absolute" both name a datum without saying what it is, and
        # mistaking one for the other is how an aeroplane gets sent at
        # 120 m through ground that is already 900 m up. The ending reads
        # plainly enough as a word, but what it does to the mission does
        # not: one of them rewrites the last waypoint.
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #9aa5ad; font-size: 11px;")
        layout.addWidget(self.note)
        self.frame_combo.currentIndexChanged.connect(self._show_note)
        self.end_combo.currentIndexChanged.connect(self._show_note)
        self._show_note()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.alt_spin.lineEdit().textChanged.connect(self._altitude_typed)
        self.alt_spin.put_in.connect(self._altitude_typed)

        # The altitude is what gets typed; the frame is usually left alone.
        self.alt_spin.setFocus()
        self.alt_spin.selectAll()

    def _altitude_typed(self, _text):
        outside = self.alt_spin.outside()
        self._ok_btn.setEnabled(not outside)
        self.limits.setText(self.alt_spin.allowed())
        self.limits.setVisible(outside)

    def _offer_height(self):
        """Another frame, another number for the same height - unless one has
        been typed."""
        above_home, above_sea = self._offers
        if (self.alt_spin.value() in self._offers
                and not self.alt_spin.outside()):
            self.alt_spin.setValue(
                above_sea if self.frame_combo.currentData() == "ABSOLUTE"
                else above_home)

    def _show_note(self):
        frame = max(0, self.frame_combo.currentIndex())
        end = max(0, self.end_combo.currentIndex())
        self.note.setText("Altitudes are %s.\nAt the end, %s."
                          % (self.FRAMES[frame][1], self.ENDINGS[end][1]))

    @classmethod
    def ask(cls, parent, count, alt, frame="RELATIVE", end="RTL",
            absolute=None):
        """(altitude, frame, ending, accepted).

        Every answer comes back whatever the outcome was, so a cancelled
        dialog cannot be mistaken for a mission at 0 m; the caller reads
        the flag, not the values.
        """
        dialog = cls(count, alt, frame, end, parent, absolute)
        ok = dialog.exec() == QDialog.DialogCode.Accepted
        return (float(dialog.alt_spin.value()),
                str(dialog.frame_combo.currentData()),
                str(dialog.end_combo.currentData()), ok)


def short_adapter(name):
    """The card's name out of the driver's full description.

    'ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU (0x000028A0)
    Direct3D11 vs_5_0 ps_5_0, D3D11)' becomes 'NVIDIA GeForce RTX 4060
    Laptop GPU'. Anything unexpected is returned unchanged rather than
    mangled - a name we cannot parse is still worth showing.
    """
    text = (name or "").strip()
    if not text:
        return ""
    if text.startswith("ANGLE (") and text.endswith(")"):
        inner = text[len("ANGLE ("):-1]
        vendor_and_rest = inner.split(", ", 1)
        text = vendor_and_rest[1] if len(vendor_and_rest) > 1 else inner
    cut = text.find(" (0x")
    if cut > 0:
        text = text[:cut]
    return text.strip()


class TelemetryRatesDialog(QDialog):
    """
    The Settings window, named in code for the bulk of what it holds.

    Mostly this is how much telemetry to ask the vehicle for, which is
    why the class is called what it is; the centre of gravity readout and
    the graphics card arrived later and had nowhere else to live.

    A slow RC link carries far less than a flight controller streams by
    default, and the radio drops whatever overflows without regard for
    which messages mattered. Asking for less means what we do ask for
    actually arrives - the 3D view is smoother at 5Hz requested than at
    10Hz sent and mostly discarded.

    Deliberately a dialog rather than controls in the connection panel:
    these are set once and forgotten, and the panel's layout is not worth
    disturbing for them.
    """

    SETTING_ATTITUDE = "telemetry_attitude_hz"
    SETTING_POSITION = "telemetry_position_hz"
    SETTING_FULL = "telemetry_full"
    SETTING_COG = "cog_check"
    # Which side of centre is up elevator. "auto" trusts SERVOn_REVERSED,
    # which is measured to decide the direction on any aircraft that
    # flies; the two explicit settings are for the case where an airframe
    # is wired in a way the parameter does not describe.
    SETTING_ELEV_DIR = "cog_elevator_dir"
    DEFAULT_ELEV_DIR = "auto"
    # On by default: it is a readout people ask for by name, and hiding it
    # behind a setting meant looking for something that was never switched
    # on. It costs about 40 B/s of telemetry and sets no flight parameter -
    # only whether the vehicle reports its pitch controller - and the link
    # puts that back as it found it on the way out.
    DEFAULT_COG = True

    @classmethod
    def elevator_direction(cls) -> str:
        """"auto", "above" or "below" - which side of centre is up."""
        value = load_settings().get(cls.SETTING_ELEV_DIR, cls.DEFAULT_ELEV_DIR)
        return value if value in ("auto", "above", "below") else "auto"

    @classmethod
    def cog_enabled(cls) -> bool:
        return bool(load_settings().get(cls.SETTING_COG, cls.DEFAULT_COG))

    # What a fresh install asks for (the pilot's choice, 2026-10-13). A rate
    # once chosen in the dialog is saved and stays.
    DEFAULT_ATTITUDE = 4.0
    DEFAULT_POSITION = 2.0
    CHOICES = [1.0, 2.0, 3.0, 4.0, 5.0]

    @classmethod
    def current(cls):
        """(attitude_hz, position_hz, full_telemetry) as configured.

        Falls back to the defaults for anything missing or unreadable. This
        runs on every connection, and a settings file with a null or a
        stray string in it must not be the reason a link fails to open.
        """
        s = load_settings()

        def rate(key, default):
            try:
                value = float(s.get(key, default))
            except (TypeError, ValueError):
                return default
            return value if value in cls.CHOICES else default

        return (rate(cls.SETTING_ATTITUDE, cls.DEFAULT_ATTITUDE),
                rate(cls.SETTING_POSITION, cls.DEFAULT_POSITION),
                bool(s.get(cls.SETTING_FULL, False)))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        att, pos, full = self.current()

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        blurb = QLabel(
            "How often to ask the vehicle for the two messages the 3D view "
            "and map depend on. Lower rates suit a slow radio link, where "
            "asking for more than it can carry means losing packets rather "
            "than gaining data."
        )
        blurb.setWordWrap(True)
        layout.addWidget(blurb)

        form = QFormLayout()
        self.attitude_combo = QComboBox()
        self.position_combo = QComboBox()
        for combo, value in ((self.attitude_combo, att),
                             (self.position_combo, pos)):
            for hz in self.CHOICES:
                combo.addItem(f"{hz:g} Hz", hz)
            idx = combo.findData(value)
            combo.setCurrentIndex(idx if idx >= 0 else combo.findData(
                self.DEFAULT_ATTITUDE if combo is self.attitude_combo
                else self.DEFAULT_POSITION))
        form.addRow("Attitude", self.attitude_combo)
        form.addRow("GPS position", self.position_combo)
        layout.addLayout(form)

        self.full_box = QCheckBox("Full MAVLink telemetry")
        self.full_box.setChecked(full)
        self.full_box.setToolTip(
            "Stream everything the flight controller sends at its own rates, "
            "ignoring the settings above. For fast links, and for capturing "
            "everything. Off by default: the reduced set is what fits a slow "
            "RC link."
        )
        self.full_box.toggled.connect(self._sync_enabled)
        layout.addWidget(self.full_box)

        self.cog_box = QCheckBox("Estimate center of gravity")
        self.cog_box.setChecked(self.cog_enabled())
        self.cog_box.setToolTip(
            "Reads where the elevator is held during steady level flight "
            "and shows it on the map: up elevator means nose heavy. Works "
            "with SERVO_AUTO_TRIM on, because the servo output includes "
            "the trim. Costs about 33 B/s. Assumes the elevator is faired "
            "at 1500us; elevon and V-tail aircraft are not supported.")
        layout.addWidget(self.cog_box)

        # What the app worked out about this aircraft, so a wrong reading
        # is caught on the ground rather than after a flight.
        self.cog_detail = QLabel()
        self.cog_detail.setWordWrap(True)
        self.cog_detail.setStyleSheet("font-size: 11px; color: #8fd18f;")
        layout.addWidget(self.cog_detail)

        self.elev_combo = QComboBox()
        self.elev_combo.addItem("Up elevator: detect automatically", "auto")
        self.elev_combo.addItem("Up elevator: below 1500us", "below")
        self.elev_combo.addItem("Up elevator: above 1500us", "above")
        idx = self.elev_combo.findData(self.elevator_direction())
        self.elev_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.elev_combo.setToolTip(
            "Automatic reads SERVOn_REVERSED, which was measured against "
            "ArduPlane to decide this correctly. Override it only if the "
            "reading above disagrees with your aircraft.")
        layout.addWidget(self.elev_combo)

        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("font-size: 11px; color: #aaa;")
        layout.addWidget(self.note)

        # Which card the map is drawing on. Here because the program has
        # always known it and had nowhere lasting to say it: the line it
        # writes at startup goes to the status label, where the next
        # message overwrites it within seconds. A laptop that quietly
        # runs this on its integrated chip is worth an hour of anyone's
        # time to discover, and this is where it stops being invisible.
        self._adapter = ""
        self.gpu_box = QCheckBox("Prefer the high-performance graphics card")
        self.gpu_box.setToolTip(
            "Writes the same per-application preference as Windows "
            "Settings > Display > Graphics, for your user account only and "
            "without administrator rights. Applies the next time MavGCS "
            "starts: a running program has already been given its adapter.")
        self.gpu_box.toggled.connect(lambda _on: self._refresh_gpu_detail())
        layout.addWidget(self.gpu_box)

        self.gpu_detail = QLabel()
        self.gpu_detail.setWordWrap(True)
        self.gpu_detail.setStyleSheet("font-size: 11px; color: #aaa;")
        layout.addWidget(self.gpu_detail)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._sync_enabled(self.full_box.isChecked())

    def _sync_enabled(self, full):
        self.attitude_combo.setEnabled(not full)
        self.position_combo.setEnabled(not full)
        self.note.setText(
            "The vehicle decides everything; these settings are ignored."
            if full else
            "Applied immediately while connected, and on every connection "
            "after this. Only this link is affected - another ground station "
            "talking to the same vehicle keeps its own rates."
        )

    def set_elevator_detail(self, text):
        """Show what the link found, or why it found nothing."""
        self.cog_detail.setText(text or "Elevator: not detected yet")
        self.cog_detail.setStyleSheet(
            "font-size: 11px; color: %s;" % ("#8fd18f" if text else "#aaa"))

    def set_graphics(self, adapter):
        """Show the card in use and reflect the current Windows setting."""
        self._adapter = adapter or ""
        windows = sys.platform == "win32"
        self.gpu_box.setVisible(windows)
        self.gpu_box.blockSignals(True)
        # The stored choice, not the registry: this is on unless it has
        # been turned off here, so a fresh install shows it ticked even
        # in the moment before the startup write lands.
        self.gpu_box.setChecked(
            windows and load_settings().get(GPU_CHOICE_SETTING) is not False)
        self.gpu_box.blockSignals(False)
        self._refresh_gpu_detail()

    def _refresh_gpu_detail(self):
        """Two facts: the card now, and what the next start will use."""
        now = short_adapter(self._adapter)
        lines = ["Now rendering on: %s" % (now or "not reported yet")]
        if sys.platform == "win32":
            wanted = self.gpu_box.isChecked()
            if wanted != gpu_preference.is_high_performance():
                lines.append(
                    "This takes effect the next time MavGCS starts."
                    if wanted else
                    "Windows will choose again from the next start.")
            elif wanted and now and "intel" in now.lower():
                # Set, but this session did not get it: the classic
                # first-run-after-enabling case, which otherwise looks
                # like the setting having no effect at all.
                lines.append("The setting is on but this session started "
                             "before it applied. Restart to use it.")
        self.gpu_detail.setText("  ".join(lines))

    def _save_graphics(self):
        """Record the choice, and act on it now rather than next start.

        The stored value is what startup reads, so unticking here is the
        one way to stop the program asking for the discrete card again.
        """
        if sys.platform != "win32":
            return
        want = self.gpu_box.isChecked()
        save_setting(GPU_CHOICE_SETTING, want)
        if want != gpu_preference.is_high_performance():
            gpu_preference.apply() if want else gpu_preference.clear()

    def values(self):
        return (self.attitude_combo.currentData(),
                self.position_combo.currentData(),
                self.full_box.isChecked())

    def save(self):
        att, pos, full = self.values()
        save_setting(self.SETTING_ATTITUDE, att)
        save_setting(self.SETTING_POSITION, pos)
        save_setting(self.SETTING_ELEV_DIR, self.elev_combo.currentData())
        save_setting(self.SETTING_FULL, full)
        save_setting(self.SETTING_COG, self.cog_box.isChecked())
        self._save_graphics()
        return att, pos, full


def write_position(path, fix):
    """Keep a position in a file: whole, or as it was before."""
    beside = path.with_name(path.name + ".new")
    try:
        beside.write_text(json.dumps(fix), encoding="utf-8")
        os.replace(beside, path)
    except OSError:
        pass


def read_position(path):
    """The position kept in that file, or None if there is no good one."""
    if path is None:
        return None
    try:
        fix = json.loads(path.read_text(encoding="utf-8"))
        fix = {key: float(fix[key])
               for key in ("lat", "lon", "alt", "at", "speed", "course")
               if key in fix or key in ("lat", "lon", "at")}
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if (not all(math.isfinite(v) for v in fix.values())
            or abs(fix["lat"]) > 90 or abs(fix["lon"]) > 180):
        return None
    return fix


def describe_position(fix):
    """When it was, how high, and which way it was going."""
    text = datetime.fromtimestamp(fix["at"]).strftime("%Y-%m-%d %H:%M:%S")
    if "alt" in fix:
        text += "\n%.0f m %s home" % (
            abs(fix["alt"]), "below" if fix["alt"] <= -0.5 else "above")
        if fix.get("speed", 0.0) >= 1.0:
            text += ", %.0f m/s" % fix["speed"]
            if fix.get("course", -1.0) >= 0.0:
                text += " towards %03.0f\u00b0" % (fix["course"] % 360)
    return text


class PositionQrDialog(QDialog):
    """The aircraft's last known position, as something a phone can scan.

    The case this is for is an aircraft on the ground somewhere it was not
    meant to be. The last fix is on screen already, but reading twelve
    digits off a laptop and typing them into a phone in a field, probably
    in a hurry, is exactly where a transposed digit costs an hour of
    walking. Scanning cannot transpose a digit.

    The link is usually gone by then, which is why this reads the last
    position MavGCS kept rather than asking for a fresh one.
    """

    # Drops a pin and offers directions from there. Deliberately the
    # universal https form rather than a geo: URI: geo: is Android-only
    # in practice, while this opens the Google Maps app when it is
    # installed and the website when it is not, on either phone.
    MAPS_URL = "https://www.google.com/maps/search/?api=1&query=%.6f,%.6f"

    def __init__(self, lat, lon, parent=None, when=""):
        super().__init__(parent)
        self.setWindowTitle("Last known position")
        self.setModal(True)
        self._url = self.MAPS_URL % (lat, lon)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        image = QLabel()
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pixmap = self._render(self._url)
        if pixmap is None:
            image.setText("A QR code could not be drawn.\n"
                          "The coordinates below are the same thing.")
            image.setStyleSheet("color: #e0b0b0; font-size: 12px;")
        else:
            image.setPixmap(pixmap)
            # White all the way to the edge: a scanner needs the quiet
            # zone around the code, and a dark dialog would eat it.
            image.setStyleSheet("background: white; border-radius: 6px;")
        layout.addWidget(image)

        coords = QLabel("%.6f, %.6f" % (lat, lon))
        coords.setAlignment(Qt.AlignmentFlag.AlignCenter)
        coords.setStyleSheet("font-size: 14px; font-weight: bold;")
        # Selectable so the numbers can still be copied out by hand -
        # scanning is the quick path, not the only one.
        coords.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(coords)

        if when:
            seen = QLabel(when)
            seen.setAlignment(Qt.AlignmentFlag.AlignCenter)
            seen.setStyleSheet("font-size: 12px;")
            layout.addWidget(seen)

        hint = QLabel("Scan with a phone to open it in Google Maps.")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet("color: #9aa4ad; font-size: 11px;")
        layout.addWidget(hint)

        row = QHBoxLayout()
        copy_btn = QPushButton("Copy coordinates")
        copy_btn.clicked.connect(self._copy)
        row.addWidget(copy_btn)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        close_btn.setDefault(True)
        row.addWidget(close_btn)
        layout.addLayout(row)

        self._coords_text = "%.6f, %.6f" % (lat, lon)
        self._copy_btn = copy_btn

    @staticmethod
    def _render(url):
        """The code as a pixmap, or None if it could not be made.

        Imported here rather than at the top so that a build missing the
        library still starts: a ground station that will not open is a
        far worse outcome than one without a QR code.
        """
        try:
            import io

            import segno
            buf = io.BytesIO()
            # Error correction M: readable with a quarter of the code
            # obscured, which on a laptop screen in daylight - fingerprints,
            # glare, a low-resolution phone camera - is the difference
            # between scanning first time and giving up.
            segno.make(url, error="m").save(buf, kind="png", scale=7,
                                            border=3)
            pixmap = QPixmap()
            if pixmap.loadFromData(buf.getvalue(), "PNG"):
                return pixmap
        except Exception:
            pass
        return None

    def _copy(self):
        QApplication.clipboard().setText(self._coords_text)
        self._copy_btn.setText("Copied")
        QTimer.singleShot(1200,
                          lambda: self._copy_btn.setText("Copy coordinates"))


class UpdateDialog(QDialog):
    """
    One dialog for every outcome of an update check - already current, a
    newer release available, or the check itself failed. Keeping the three
    together means there is a single place that explains what happened, and
    a single home for the "check at startup" preference, which otherwise
    has nowhere to live in a window with no menu bar.
    """

    SETTING_AUTO = "check_updates_on_start"

    def __init__(self, result, current_version, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MavGCS Updates")
        self.setMinimumWidth(420)
        self._result = result
        self._downloader = None
        self._saved_path = None

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        self.headline = QLabel()
        self.headline.setStyleSheet("font-size: 13px; font-weight: bold;")
        layout.addWidget(self.headline)

        self.detail = QLabel()
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)

        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setMaximumHeight(120)
        self.notes.setStyleSheet("font-size: 11px;")
        layout.addWidget(self.notes)
        self.notes.hide()

        self.bar = QProgressBar()
        self.bar.setTextVisible(True)
        layout.addWidget(self.bar)
        self.bar.hide()

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet("font-size: 11px; color: #aaa;")
        layout.addWidget(self.status)

        self.auto_box = QCheckBox("Check for updates when MavGCS starts")
        self.auto_box.setChecked(bool(load_settings().get(self.SETTING_AUTO, False)))
        self.auto_box.toggled.connect(
            lambda on: save_setting(self.SETTING_AUTO, bool(on)))
        layout.addWidget(self.auto_box)

        buttons = QHBoxLayout()
        self.action_btn = QPushButton()
        self.action_btn.clicked.connect(self._on_action)
        self.page_btn = QPushButton("Release Page")
        self.page_btn.clicked.connect(self._open_page)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        buttons.addWidget(self.action_btn)
        buttons.addWidget(self.page_btn)
        buttons.addStretch(1)
        buttons.addWidget(self.close_btn)
        layout.addLayout(buttons)

        self._render(current_version)

    def _render(self, current_version):
        r = self._result
        if not r["ok"]:
            self.headline.setText("Couldn't check for updates")
            self.detail.setText(r["error"] or "Unknown error.")
            self.action_btn.hide()
            return
        if not r["newer"]:
            self.headline.setText(f"MavGCS {current_version} is up to date")
            self.detail.setText(
                f"The newest release on GitHub is {r['tag']}.")
            self.action_btn.hide()
            return

        self.headline.setText(f"{r['tag']} is available")
        self.detail.setText(
            f"You are running {current_version}. "
            + (f"The download is {r['asset_size'] / 1e6:.0f} MB."
               if r["asset_size"] else "")
        )
        if r["notes"]:
            self.notes.setPlainText(r["notes"])
            self.notes.show()
        if r["asset_url"]:
            self.action_btn.setText("Download")
            self.status.setText(
                "Downloads the zip - it does not install over your current "
                "copy. Unzip it and "
                + ("put MavGCS.app in your Applications folder, in place of "
                   "the one there" if MACOS else "replace your MavGCS folder")
                + "; your settings and map caches are stored elsewhere and "
                "are left alone."
            )
        else:
            self.action_btn.hide()
            self.status.setText("This release has no downloadable zip.")

    def _open_page(self):
        QDesktopServices.openUrl(QUrl(self._result.get("page_url")
                                      or RELEASES_PAGE))

    def _on_action(self):
        if self._saved_path:
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(Path(self._saved_path).parent)))
            return
        if self._downloader is not None:
            self._downloader.cancel()
            return
        self._start_download()

    def _start_download(self):
        r = self._result
        folder = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation) or str(Path.home())
        dest = Path(folder) / (r["asset_name"] or "MavGCS-update.zip")

        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.show()
        self.status.setText(f"Downloading to {dest} ...")
        self.action_btn.setText("Cancel")

        self._downloader = UpdateDownloader(
            r["asset_url"], dest, r["asset_size"], r["asset_sha256"], self)
        self._downloader.progress.connect(self._on_progress)
        self._downloader.finished_ok.connect(self._on_done)
        self._downloader.failed.connect(self._on_failed)
        self._downloader.start()

    def _on_progress(self, received, total):
        if total > 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(int(received * 100 / total))
            self.bar.setFormat(
                f"{received / 1e6:.0f} / {total / 1e6:.0f} MB  (%p%)")
        else:
            self.bar.setRange(0, 0)   # unknown length: just show activity
            self.bar.setFormat(f"{received / 1e6:.0f} MB")

    def _on_done(self, path):
        self._downloader = None
        self._saved_path = path
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.bar.setFormat("Done")
        self.status.setText(
            f"Saved and checksum verified:\n{path}\n\n"
            "Close MavGCS, unzip this"
            + (", put the new MavGCS.app in your Applications folder in "
               "place of the old one, and open it" if MACOS else
               " over a new folder, and run the new MavGCS.exe")
            + ". Your settings and caches are kept separately and carry over."
        )
        self.action_btn.setText("Open Folder")

    def _on_failed(self, message):
        self._downloader = None
        self.bar.hide()
        self.status.setText(message)
        self.action_btn.setText("Download")

    def reject(self):
        if self._downloader is not None:
            self._downloader.cancel()
            self._downloader.wait(3000)
        super().reject()


class ConnectionPanel(QGroupBox):
    """
    Mission Planner-style connection bar: protocol dropdown (Serial/TCP/
    UDP), fields that change based on protocol, and a Connect button.
    For Serial, the second widget pair becomes a real dropdown of
    detected serial ports (via pyserial) plus a baud-rate dropdown,
    instead of free-text fields - so you pick from what's actually
    available rather than guessing a port name. Emits the constructed
    pymavlink connection string, or an empty string if the fields aren't
    usable (e.g. no serial port selected).

    Deliberately does NOT auto-connect - this only ever emits when the
    user clicks Connect.
    """

    # The same split Mission Planner draws between UDP and UDPCl, but
    # spelled out: "UDP (listen)" binds a port and waits for the vehicle to
    # stream to us, "UDP (connect to)" dials out to a specific host.
    # Previously a single "UDP" entry guessed between the two from whether
    # the host box was filled in, which silently produced an outgoing
    # connection for the common SITL case, where listening is what's needed.
    PROTOCOLS = ["Serial", "TCP", "UDP (listen)", "UDP (connect to)"]
    BAUD_RATES = ["4800", "9600", "19200", "38400", "57600", "115200",
                  "230400", "460800"]

    connect_requested = Signal(str)
    # The same fields, read while a link is already open: one more link to
    # the same aircraft rather than a replacement for the first.
    add_link_requested = Signal(str)
    # One of several links, closed for good - from the right-click menu.
    remove_link_requested = Signal(str)
    # A link to use by hand, or "" to choose automatically again - also
    # from the right-click menu.
    choose_link_requested = Signal(str)
    disconnect_requested = Signal()
    update_requested = Signal()
    telemetry_settings_requested = Signal()
    helper_requested = Signal()

    FIELD_HEIGHT = 24
    UPDATE_STYLE = "color: #aaa; font-size: 9px; padding: 2px 6px;"
    UPDATE_FOUND_STYLE = ("color: #7ddc7d; font-weight: bold; "
                          "font-size: 9px; padding: 2px 6px;")

    def __init__(self, default_protocol="TCP", default_host="127.0.0.1", default_port="5762", parent=None):
        super().__init__("Connection", parent)
        # No width cap: this sits directly above the mission panel, which has
        # none, so capping this one left the two group frames ending at
        # different places down the right-hand edge.
        self.setStyleSheet("""
            QGroupBox { font-size: 10px; font-weight: bold; margin-top: 6px; padding-top: 4px; }
            QGroupBox::title { subcontrol-origin: margin; left: 6px; padding: 0 2px; }
            QComboBox, QLineEdit, QPushButton { font-size: 10px; padding: 2px 4px; }
        """ + GROUPBOX_TITLE)
        outer = QVBoxLayout(self)
        _panel_margins(outer, 4, 10, 4, 4)
        outer.setSpacing(3)
        row = QHBoxLayout()
        row.setSpacing(3)
        refresh_row = QHBoxLayout()
        refresh_row.setSpacing(3)
        outer.addLayout(row)
        outer.addLayout(refresh_row)
        outer.addStretch(1)  # keep the rows pinned to the top, don't stretch vertically

        # Nothing to do with connecting to a vehicle, but this is the one
        # group that is always on screen and never scrolls, and a window
        # with no menu bar has nowhere else to put it.
        self.telemetry_btn = QPushButton("Settings")
        self.telemetry_btn.setFixedHeight(self.FIELD_HEIGHT)
        self.telemetry_btn.setStyleSheet(self.UPDATE_STYLE)
        self.telemetry_btn.setToolTip(
            "Telemetry rates, centre of gravity, and which graphics card "
            "the map draws on.")
        self.telemetry_btn.clicked.connect(self.telemetry_settings_requested)

        self.update_btn = QPushButton("Check for Updates")
        self.update_btn.setFixedHeight(self.FIELD_HEIGHT)
        self.update_btn.setStyleSheet(self.UPDATE_STYLE)
        self.update_btn.clicked.connect(self.update_requested)

        # Everything this bar asks for is already knowable: which port a
        # radio enumerated as, which port a simulator opened, what
        # address the machine running it has. This goes and looks.
        self.find_btn = QPushButton("Find")
        self.find_btn.setFixedHeight(self.FIELD_HEIGHT)
        # The same blue as Connect. These two are the only buttons on the
        # bar that act on the connection itself rather than opening a
        # window, so the colour groups them - Settings and Check for
        # Updates stay grey because that is what they are.
        self.find_btn.setStyleSheet(
            "color: #2af; font-size: 9px; padding: 2px 6px;")
        self.find_btn.setToolTip(
            "Find a connection. Searches serial ports, this computer's "
            "simulator ports, incoming telemetry, and the rest of this "
            "network. Pick a result and the fields above fill in.")
        self.find_btn.clicked.connect(self._on_find_clicked)


        self.protocol_combo = QComboBox()
        self.protocol_combo.addItems(self.PROTOCOLS)
        self.protocol_combo.setCurrentText(
            default_protocol if default_protocol in self.PROTOCOLS else "TCP"
        )
        self.protocol_combo.setFixedHeight(self.FIELD_HEIGHT)
        # Deliberately NOT a fixed width: it has to fit the longest entry
        # ("UDP (connect to)") or the label runs underneath the drop-down
        # arrow. Its size hint already accounts for that.
        self.protocol_combo.currentTextChanged.connect(self._on_protocol_changed)

        # Field 1: host (TCP/UDP) vs a real serial-port dropdown (Serial)
        self.field1_stack = QStackedWidget()
        self.field1_stack.setFixedHeight(self.FIELD_HEIGHT)
        # Minimum rather than fixed: this field absorbs the row's spare
        # width so the port box ends flush with the Disconnect button below.
        self.field1_stack.setMinimumWidth(90)
        self.host_edit = QLineEdit(default_host)
        self.serial_port_combo = QComboBox()
        self.field1_stack.addWidget(self.host_edit)          # index 0
        self.field1_stack.addWidget(self.serial_port_combo)  # index 1

        # Field 2: port (TCP/UDP) vs baud rate dropdown (Serial)
        self.field2_stack = QStackedWidget()
        self.field2_stack.setFixedHeight(self.FIELD_HEIGHT)
        self.field2_stack.setFixedWidth(66)
        self.port_edit = QLineEdit(default_port)
        self.baud_combo = QComboBox()
        self.baud_combo.addItems(self.BAUD_RATES)
        self.baud_combo.setCurrentText("57600")
        if MACOS:
            opens_wider(self.baud_combo, 110)
        self.field2_stack.addWidget(self.port_edit)   # index 0
        self.field2_stack.addWidget(self.baud_combo)  # index 1

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setToolTip("Re-scan for connected serial devices")
        self.refresh_btn.setFixedHeight(self.FIELD_HEIGHT)
        self.refresh_btn.setStyleSheet("font-size: 9px; padding: 2px 3px;")
        self.refresh_btn.clicked.connect(self._refresh_serial_ports)
        self.refresh_btn.setVisible(False)

        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setFixedHeight(self.FIELD_HEIGHT)
        self.connect_btn.setStyleSheet("color: #2af; font-weight: bold; font-size: 9px; padding: 2px 3px;")
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        # While a link is open this button adds another one; see
        # set_connected. Nothing about it changes until then.
        self._connected = False
        # Every link while there are two or more, and whether one was
        # chosen by hand - for the right-click menu. See set_links.
        self._links = []
        self._manual = False

        self.disconnect_btn = QPushButton("Disconnect")
        self.disconnect_btn.setFixedHeight(self.FIELD_HEIGHT)
        self.disconnect_btn.setStyleSheet("color: #f66; font-weight: bold; font-size: 9px; padding: 2px 3px;")
        self.disconnect_btn.clicked.connect(self.disconnect_requested)

        # Fields on the first row, actions on the second. Keeping all five
        # on one row needed more width than the panel gets, so the
        # fixed-width widgets overflowed into each other.
        row.addWidget(self.protocol_combo)
        row.addWidget(self.field1_stack, 1)   # takes the slack (no trailing
        row.addWidget(self.field2_stack)      # stretch, so the row ends flush)
        refresh_row.addWidget(self.refresh_btn)
        self.link_stats_label = QLabel("")
        # Right, so it lines up under the buttons above it rather than
        # sitting flush left against a row that is flush right.
        self.link_stats_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.link_stats_label.setStyleSheet(
            "color: #9aa4ad; font-size: 10px; font-family: %s;"
            % MONO_FAMILY)
        self.link_stats_label.setToolTip(
            "What the radio link is carrying: bytes and messages a second "
            "in and out, and the share of the vehicle's frames that did not "
            "arrive. A link near its limit shows a high rate with loss "
            "climbing; a quiet one shows neither.")
        # Never asks the column for width. A label's size hint is its
        # text, and in the left column any width it wins comes out of the
        # map - several links on this line made the whole column wider. It
        # already gets the panel's full width from the layout, so this
        # changes nothing until a line is too long, and then the line is
        # cut instead of the map.
        self.link_stats_label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                            QSizePolicy.Policy.Preferred)
        refresh_row.addStretch(1)
        # Shares the button row rather than taking one of its own: a row to
        # itself cost the map 27px of height for a control used once in a
        # while, and there is width to spare here.
        refresh_row.addWidget(self.find_btn)
        refresh_row.addWidget(self.telemetry_btn)
        refresh_row.addWidget(self.update_btn)
        refresh_row.addWidget(self.connect_btn)
        refresh_row.addWidget(self.disconnect_btn)

        # Its own line, added once the label exists. The button row had
        # 119px to spare, and nothing readable fits in that - shortened
        # enough to squeeze in, the meter became a row of numbers with no
        # way to tell what they were.
        outer.addWidget(self.link_stats_label)

        # In the empty stretch left of Find, and not in the row's layout: the
        # row is a few pixels short of it, and every button in it would have
        # moved (the user's word: "not any single pixel should move"). It is
        # put beside Find wherever that is. See eventFilter.
        self.helper_btn = QPushButton("AI Helper", self)
        self.helper_btn.setFixedHeight(self.FIELD_HEIGHT)
        self.helper_btn.setStyleSheet(
            "color: #b39ddb; font-size: 9px; padding: 2px 3px;")
        self.helper_btn.setToolTip(
            "How good the link is, what became of your commands, and the "
            "aircraft nearby. It never flies the plane: it can only ask for "
            "less screen data, and read settings.")
        # Not in the row of fields the Tab key goes through either.
        self.helper_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.helper_btn.clicked.connect(self.helper_requested)
        self.find_btn.installEventFilter(self)

        self._refresh_serial_ports()
        self._on_protocol_changed(self.protocol_combo.currentText())
        if self.protocol_combo.currentText() == "Serial":
            # A port and speed given on the command line.
            for i in range(self.serial_port_combo.count()):
                device = self.serial_port_combo.itemData(i)
                if device and device.lower() == default_host.lower():
                    self.serial_port_combo.setCurrentIndex(i)
            if default_port in self.BAUD_RATES:
                self.baud_combo.setCurrentText(default_port)

    def eventFilter(self, watched, event):
        """Find was placed: AI Helper goes to the left of it."""
        if watched is self.find_btn and event.type() in (
                QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show):
            width = self.helper_btn.sizeHint().width()
            self.helper_btn.setGeometry(
                self.find_btn.x() - 3 - width, self.find_btn.y(),
                width, self.FIELD_HEIGHT)
        return super().eventFilter(watched, event)

    def _refresh_serial_ports(self):
        self.serial_port_combo.clear()
        ports = []
        try:
            import serial.tools.list_ports
            ports = list(serial.tools.list_ports.comports())
        except Exception:
            ports = []

        if not ports:
            self.serial_port_combo.addItem("No serial ports found", None)
            self.serial_port_combo.setEnabled(False)
        else:
            self.serial_port_combo.setEnabled(True)
            for p in ports:
                label = f"{p.device} - {p.description}" if p.description else p.device
                self.serial_port_combo.addItem(label, p.device)

    def _on_protocol_changed(self, protocol):
        is_serial = protocol == "Serial"
        self.field1_stack.setCurrentIndex(1 if is_serial else 0)
        self.field2_stack.setCurrentIndex(1 if is_serial else 0)
        self.refresh_btn.setVisible(is_serial)
        if is_serial:
            self._refresh_serial_ports()

        # Plain "UDP" always binds every interface, so there's no host to
        # enter - grey the box out rather than letting it look meaningful.
        listening_udp = protocol == "UDP (listen)"
        self.host_edit.setEnabled(not listening_udp)
        self.host_edit.setPlaceholderText("(listening)" if listening_udp else "")

    def _on_find_clicked(self):
        """Open the search, and fill the fields with whatever comes back."""
        # Imported here rather than at the top: the finder pulls in
        # sockets, threads and a MAVLink parser, and none of that should
        # be a reason the program fails to start.
        try:
            from connection_finder import ConnectionFinderDialog
        except Exception as exc:
            QMessageBox.warning(self, "Find a connection",
                                "The connection finder could not be "
                                "loaded:\n\n%r" % (exc,))
            return
        dlg = ConnectionFinderDialog(self)
        if dlg.exec() and dlg.chosen() is not None:
            self.apply_candidate(dlg.chosen())

    def apply_candidate(self, cand):
        """Put a found connection into the fields, ready to connect.

        Stops short of connecting. The search can offer something that
        merely answered a socket, and a ground station that connected
        itself to whatever it found would be a worse tool than one that
        waits to be told.
        """
        if cand.protocol in self.PROTOCOLS:
            self.protocol_combo.setCurrentText(cand.protocol)
            # The combo only emits when the text actually changes, so a
            # candidate matching the current protocol would otherwise
            # leave the fields showing the wrong pair.
            self._on_protocol_changed(cand.protocol)
        if cand.protocol == "Serial":
            i = self.serial_port_combo.findData(cand.host)
            if i < 0:
                i = self.serial_port_combo.findText(cand.host,
                                                    Qt.MatchFlag.MatchContains)
            if i >= 0:
                self.serial_port_combo.setCurrentIndex(i)
            j = self.baud_combo.findText(str(cand.port))
            if j >= 0:
                self.baud_combo.setCurrentIndex(j)
        else:
            self.host_edit.setText(cand.host)
            self.port_edit.setText(str(cand.port))

    def contextMenuEvent(self, event):
        """Right-click reaches the same settings as the button, for anyone
        who looks for a context menu first - and, with several links open,
        is where a link is chosen by hand, handed back to the automatic
        choice, or closed."""
        self.build_context_menu().exec(event.globalPos())

    def build_context_menu(self):
        """The right-click menu, as it stands now."""
        menu = QMenu(self)
        menu.addAction("Settings...",
                       self.telemetry_settings_requested.emit)
        if len(self._links) >= 2:
            menu.addSeparator()
            # One tick between them: automatic, or exactly one link.
            group = QActionGroup(menu)
            group.setExclusive(True)
            auto = menu.addAction("Choose the link automatically")
            auto.setCheckable(True)
            auto.setChecked(not self._manual)
            group.addAction(auto)
            auto.triggered.connect(
                lambda checked=False: self.choose_link_requested.emit(""))
            for link in self._links:
                use = menu.addAction("Use %s" % link.get("label", "link"))
                use.setCheckable(True)
                use.setChecked(bool(self._manual and link.get("chosen")))
                group.addAction(use)
                use.triggered.connect(
                    lambda checked=False, c=link.get("connection", ""):
                    self.choose_link_requested.emit(c))
            menu.addSeparator()
            for link in self._links:
                menu.addAction(
                    "Remove link %s" % link.get("label", "link"),
                    lambda c=link.get("connection", ""):
                    self.remove_link_requested.emit(c))
        return menu

    def set_links(self, links, manual=False):
        """The links now open, and whether one was chosen by hand - kept
        only for the right-click menu."""
        self._links = list(links)
        self._manual = bool(manual)

    def set_update_state(self, text: str, found: bool = False, enabled: bool = True):
        """Reflect a check in the button itself, so a waiting or successful
        check is visible without a dialog being open."""
        self.update_btn.setText(text)
        self.update_btn.setEnabled(enabled)
        self.update_btn.setStyleSheet(
            self.UPDATE_FOUND_STYLE if found else self.UPDATE_STYLE)

    def set_connected(self, connected: bool):
        """A link is open, or none is: Connect becomes Add Link and back.

        Pressing Connect with a link already open used to throw that link
        away and open the new one. With several links to one aircraft the
        same button adds instead, and replacing a link is Disconnect then
        Connect. The label says which of the two a press will do.
        """
        self._connected = bool(connected)
        self.connect_btn.setText("Add Link" if self._connected else "Connect")
        self.connect_btn.setToolTip(
            "Add another link to the same aircraft - an RFD on a serial "
            "port alongside an LTE bridge, say. All of them stay open and "
            "the best one is used." if self._connected else "")

    def _on_connect_clicked(self):
        protocol = self.protocol_combo.currentText()
        emit = (self.add_link_requested.emit if self._connected
                else self.connect_requested.emit)

        if protocol == "Serial":
            device = self.serial_port_combo.currentData()
            if not device:
                emit("")
                return
            baud = self.baud_combo.currentText()
            connection_string = f"{device}:{baud}"
        elif protocol == "TCP":
            host = self.host_edit.text().strip()
            port = self.port_edit.text().strip()
            if not host or not port:
                emit("")
                return
            connection_string = f"tcp:{host}:{port}"
        elif protocol == "UDP (listen)":
            # Listen on every interface. This is what ArduPilot SITL and
            # most telemetry setups need: they stream TO a port rather than
            # accepting a connection, so we have to be bound to that port
            # to receive anything.
            port = self.port_edit.text().strip()
            if not port:
                emit("")
                return
            connection_string = f"udpin:0.0.0.0:{port}"
        elif protocol == "UDP (connect to)":
            # Dial out to a specific peer - e.g. an ESP32/ELRS WiFi bridge
            # that waits to hear from us before it starts streaming.
            host = self.host_edit.text().strip()
            port = self.port_edit.text().strip()
            if not host or not port:
                emit("")
                return
            connection_string = f"udpout:{host}:{port}"
        else:
            connection_string = ""

        emit(connection_string)


class MessagesPanel(QGroupBox):
    """Scrolling log of STATUSTEXT messages from the vehicle - same
    message stream Mission Planner's Messages tab shows, color-coded by
    MAV_SEVERITY."""

    SEVERITY_COLORS = {
        0: "#ff5555",  # EMERGENCY
        1: "#ff5555",  # ALERT
        2: "#ff5555",  # CRITICAL
        3: "#ff8844",  # ERROR
        4: "#ffcc44",  # WARNING
        5: "#ffffff",  # NOTICE
        6: "#cfd2d6",  # INFO
        7: "#888888",  # DEBUG
    }

    def __init__(self, parent=None):
        super().__init__("Messages", parent)
        layout = QVBoxLayout(self)
        _panel_margins(layout, 6, 10, 6, 6)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setReadOnly(True)
        self.text_edit.setMaximumBlockCount(500)  # cap memory growth
        # Watermark logo baked into the background layer itself (Qt style
        # sheets have no background-size, so mavgcs_logo_watermark.png is
        # pre-scaled/faded to sit right-aligned behind the scrolling text -
        # see the chroma-key + alpha-fade preprocessing that produced it).
        # Its right-hand gap is a transparent margin baked into the image,
        # NOT padding-right: on a scroll area Qt clips the background at the
        # viewport edge, so once enough messages arrive to raise the
        # scrollbar, padding-based positioning left the logo clipped mid-word
        # underneath it.
        logo_path = resource_path("mavgcs_logo_watermark.png").replace("\\", "/")
        self.text_edit.setStyleSheet(
            "background-color: #16171a; color: white; "
            f"font-family: {MONO_FAMILY}; font-size: 10px; border: none; "
            f"background-image: url({logo_path}); "
            "background-repeat: no-repeat; background-position: right; "
            # Without this the background belongs to the scrolled content and
            # slides up and down with the messages; "fixed" pins it to the
            # viewport so it stays put while text scrolls past it.
            "background-attachment: fixed;"
        )
        layout.addWidget(self.text_edit)
        self._scrolled_back = False
        bar = self.text_edit.verticalScrollBar()
        bar.actionTriggered.connect(self._on_reader_scroll)
        bar.valueChanged.connect(self._on_scrolled)
        # The end can come up to the reader too, in a window made larger.
        bar.rangeChanged.connect(self._on_range)

        # This sits beside the connection and mission panels. Its height is
        # deliberately NOT its own business: an explicit ceiling left it
        # stopping short of them whenever they grew, and letting its own
        # preferred height win made the whole row taller than the panels
        # needed, wasting space the map could have had. Ignoring the
        # vertical hint hands the decision to the stack beside it - this
        # then fills exactly that, no more.
        # Lowered from 130 when the systems strip moved in underneath.
        # The two share this column, and at 130 the log's own floor was
        # pushing the whole top row down and taking the difference off
        # the map. Around six lines of log, which is what it showed
        # before the strip arrived on a smaller window.
        self.setMinimumHeight(112)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Ignored)

    # How close to the bottom still counts as "following". A few pixels of
    # slack, because the scrollbar rarely sits exactly on maximum().
    FOLLOW_SLACK_PX = 4

    def _on_reader_scroll(self, _action):
        """Notes a scroll back. The bar counts lines, not pixels, and one
        notch of the wheel is three of them: inside the slack, which a
        window made a little shorter needs, so the next message undid it.

        Only the wheel, the keys and the bar itself come through here. The
        value also moves on its own when the text wraps anew, and taken for
        a scroll back that stopped the log with nobody touching it."""
        bar = self.text_edit.verticalScrollBar()
        self._scrolled_back = bar.sliderPosition() < bar.maximum()

    def _on_scrolled(self, value):
        """At the end again, however it got there."""
        if value >= self.text_edit.verticalScrollBar().maximum():
            self._scrolled_back = False

    def _on_range(self, _low, _high):
        self._on_scrolled(self.text_edit.verticalScrollBar().value())

    def add_message(self, text, severity):
        scrollbar = self.text_edit.verticalScrollBar()
        # Decide BEFORE appending. Afterwards maximum() has already grown by
        # the new line, so "were we at the bottom?" can no longer be asked.
        # At the end is following, however it came to be there.
        back = (self._scrolled_back
                and scrollbar.value() < scrollbar.maximum())
        following = (not back and scrollbar.value()
                     >= scrollbar.maximum() - self.FOLLOW_SLACK_PX)

        color = self.SEVERITY_COLORS.get(severity, "#cfd2d6")
        timestamp = datetime.now().strftime("%H:%M:%S")
        safe_text = html.escape(text)
        self.text_edit.appendHtml(
            f'<span style="color:{color};">{timestamp} : {safe_text}</span>'
        )

        # Follow the tail only if the reader was already at it. Scrolling
        # back to read something and being dragged to the bottom by the next
        # routine message made the log unreadable exactly when it mattered -
        # and made selecting text to copy impossible.
        if following:
            scrollbar.setValue(scrollbar.maximum())
        self._scrolled_back = back      # the message moving it is not a scroll


class SensorHealthPanel(QGroupBox):
    """Every subsystem the autopilot reports on, side by side.

    SYS_STATUS carries three bitmasks - present, enabled, healthy - and
    the interesting thing is that they answer different questions. A
    sensor can be fitted and switched off, or fitted and broken, and
    those are not the same trouble. Folding them into one green light
    would throw away the distinction that tells you which.

    So four states rather than two: nothing fitted, fitted but not in
    use, working, failed. The colours are the same ones the EKF and Vibe
    flags on the HUD already use, so a red here means what a red there
    means.
    """

    # Bit, label. Order is roughly the order they matter on a preflight:
    # the IMU, then what corrects it, then what it needs to navigate.
    SENSORS = [
        ("MAV_SYS_STATUS_SENSOR_3D_GYRO", "GYRO"),
        ("MAV_SYS_STATUS_SENSOR_3D_ACCEL", "ACC"),
        ("MAV_SYS_STATUS_SENSOR_3D_MAG", "MAG"),
        ("MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE", "BARO"),
        ("MAV_SYS_STATUS_SENSOR_GPS", "GPS"),
        ("MAV_SYS_STATUS_SENSOR_LASER_POSITION", "RNGFND"),
        ("MAV_SYS_STATUS_SENSOR_DIFFERENTIAL_PRESSURE", "PITOT"),
        ("MAV_SYS_STATUS_AHRS", "EKF"),
    ]

    BASE = ("border: 1px solid #3a3d42; border-radius: 3px; "
            "padding: 3px 0px; font-size: 10px; font-weight: bold;")
    STYLES = {
        # Not reported as present at all: nothing fitted, or this
        # autopilot does not say. Dim, because it is not a fault.
        "absent": BASE + "color: #5c6066; background-color: #1c1e21;",
        # Fitted but switched off. Cool rather than warm on purpose -
        # amber is reserved for something actually going wrong, and a
        # disabled airspeed sensor is a decision, not a warning.
        "off": BASE + "color: #7d8ea0; background-color: #1a1f24;",
        "ok": BASE + "color: #5ccf5c; background-color: #172117;",
        "warn": BASE + "color: #d8a23a; background-color: #241f16;",
        "failed": BASE + "color: #ff5555; background-color: #2a1616;",
    }
    # Mission Planner's own bands for an EKF variance: over 0.5 is
    # worth a look, over 0.8 means the filter is rejecting the
    # measurement.
    VARIANCE_WARN = 0.5
    VARIANCE_BAD = 0.8

    # What ArduPilot itself calls a good enough GPS to arm on:
    # GPS_HDOP_GOOD defaults to 1.4, and the arming check wants six
    # satellites. A fix that would not pass those is a fix, but it is
    # not a healthy GPS.
    HDOP_GOOD = 1.4
    SATS_GOOD = 6

    TIPS = {
        "absent": "not fitted, or not reported by this autopilot",
        "off": "fitted but not enabled",
        "ok": "present, enabled and healthy",
        "failed": "present and enabled, but reporting unhealthy",
    }

    def __init__(self, parent=None):
        super().__init__("Systems", parent)
        row = QHBoxLayout(self)
        _panel_margins(row, 6, 10, 6, 6)
        row.setSpacing(3)
        self.cells = {}
        for attr, label in self.SENSORS:
            cell = QLabel(label)
            cell.setAlignment(Qt.AlignCenter)
            if SENSOR_CELL_H is not None:
                cell.setMinimumHeight(SENSOR_CELL_H)
            row.addWidget(cell, stretch=1)
            self.cells[label] = (getattr(mavutil.mavlink, attr), cell)
        self._masks = None
        self._gps_fix = None
        self._ekf = None
        self._vibe = None
        self._sats = None
        self._hdop = None
        self._var = {}
        self.clear()
        # Whatever height the labels need and not a pixel more: this sits
        # under the messages log, and every row it takes is one that log
        # does not get.
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Fixed)

    # ------------------------------------------------------------ inputs

    def set_health(self, present, enabled, health):
        self._masks = (present, enabled, health)
        self._apply()

    def set_gps_quality(self, fix_type, sats, hdop):
        self._gps_fix = fix_type
        # -1 is the link's "the receiver did not say", not a bad value.
        self._sats = sats if sats >= 0 else None
        self._hdop = hdop if hdop >= 0 else None
        self._apply()

    def set_variances(self, velocity, compass, pos_horiz, pos_vert, terrain):
        self._var = {
            "MAG": compass, "GPS": pos_horiz,
            "BARO": pos_vert, "RNGFND": terrain,
        }
        self._apply()

    def set_ekf(self, colour):
        self._ekf = colour
        self._apply()

    def set_vibe(self, colour):
        self._vibe = colour
        self._apply()

    def clear(self):
        """Back to unknown, for when there is no aircraft to ask."""
        self._masks = None
        self._gps_fix = self._ekf = self._vibe = None
        self._sats = self._hdop = None
        self._var = {}
        for label, (_bit, cell) in self.cells.items():
            cell.setStyleSheet(self.STYLES["absent"])
            cell.setToolTip(f"{label} - no telemetry")

    # ------------------------------------------------------------ verdict

    def _base_state(self, bit):
        present, enabled, health = self._masks
        if not present & bit:
            return "absent"
        if not enabled & bit:
            return "off"
        return "ok" if health & bit else "failed"

    def _variance(self, label):
        """A cell's own EKF variance, if it has one, as a state."""
        v = self._var.get(label)
        if v is None or v < 0:
            return None
        if v > self.VARIANCE_BAD:
            return "failed", f"{label} variance high"
        if v > self.VARIANCE_WARN:
            return "warn", f"{label} variance raised"
        return None

    def _extra(self, label):
        """A second opinion, for the cells that have one.

        Green is meant to mean nothing is wrong, not merely that the
        autopilot has not declared the part broken. SYS_STATUS answers
        the narrower question - is the hardware working - and it goes on
        answering yes through a GPS with no fix, a compass arguing with
        its neighbours, and an airframe shaking itself apart. So where
        the aircraft sends something sharper, that decides too.

        It can only ever make a cell worse. Good numbers cannot argue an
        unhealthy sensor back to green.
        """
        worst = None

        def worse(candidate):
            nonlocal worst
            if candidate is None:
                return
            order = {"warn": 1, "failed": 2}
            if worst is None or order[candidate[0]] > order[worst[0]]:
                worst = candidate

        if label == "GPS":
            if self._gps_fix is not None:
                if self._gps_fix <= 1:
                    worse(("failed", "no fix"))
                elif self._gps_fix == 2:
                    worse(("warn", "2D fix only"))
            if self._sats is not None and self._sats < self.SATS_GOOD:
                worse(("warn", f"only {self._sats} satellites"))
            if self._hdop is not None and self._hdop > self.HDOP_GOOD:
                worse(("warn", f"HDOP {self._hdop:.1f}"))
            worse(self._variance("GPS"))
        elif label == "MAG":
            worse(self._variance("MAG"))
        elif label == "BARO":
            worse(self._variance("BARO"))
        elif label == "RNGFND":
            worse(self._variance("RNGFND"))
        elif label == "EKF" and self._ekf:
            if self._ekf == "red":
                worse(("failed", "EKF variances high"))
            elif self._ekf == "yellow":
                worse(("warn", "EKF variances raised"))
        elif label == "ACC" and self._vibe:
            # Vibration is measured off the accelerometers, so it belongs
            # to this cell: the sensor is healthy but what it is being
            # asked to measure through is not.
            if self._vibe == "red":
                worse(("failed", "vibration above 60"))
            elif self._vibe == "yellow":
                worse(("warn", "vibration above 30"))
        # GYRO and PITOT reach here with nothing. Neither the EKF nor any
        # other message carries a figure for them, so those two cells are
        # only ever as good as the autopilot's own health bit - worth
        # knowing when reading the strip.
        return worst

    def _apply(self):
        if self._masks is None:
            return
        for label, (bit, cell) in self.cells.items():
            state = self._base_state(bit)
            why = self.TIPS[state]
            if state == "ok":
                extra = self._extra(label)
                if extra:
                    state, why = extra
            cell.setStyleSheet(self.STYLES[state])
            cell.setToolTip(f"{label} - {why}")


class GuidedControlPanel(QGroupBox):
    """Change Speed / Change Altitude buttons, Mission Planner-style -
    each opens a small prompt for the new value, then sends it."""

    speed_requested = Signal(float)
    altitude_requested = Signal(float)
    loiter_radius_requested = Signal(float)

    def __init__(self, parent=None):
        super().__init__("Guided Control", parent)
        layout = QVBoxLayout(self)
        layout.setSpacing(CONTROL_BUTTON_GAP)
        _panel_margins(layout, 6, 10, 6, 6)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(CONTROL_BUTTON_GAP)
        self.speed_btn = QPushButton("Change Speed")
        self.altitude_btn = QPushButton("Change Altitude")
        self.loiter_radius_btn = QPushButton("Change Loiter Radius")
        btn_row.addWidget(self.speed_btn)
        btn_row.addWidget(self.altitude_btn)
        btn_row.addWidget(self.loiter_radius_btn)
        layout.addLayout(btn_row)

        self._last_speed = 15.0
        self._last_alt = 30.0
        self._last_loiter_radius = 100.0

        self.speed_btn.clicked.connect(self._prompt_speed)
        self.altitude_btn.clicked.connect(self._prompt_altitude)
        self.loiter_radius_btn.clicked.connect(self._prompt_loiter_radius)

        _set_button_height(self)

    def _prompt_speed(self):
        speed, ok = ask_number(
            self, "Change Speed", "New target airspeed (m/s):",
            value=self._last_speed, minValue=0.0, maxValue=100.0, decimals=1,
        )
        if ok:
            self._last_speed = speed
            self.speed_requested.emit(speed)

    def _prompt_altitude(self):
        alt, ok = ask_number(
            self, "Change Altitude", "New target altitude (m, relative to home):",
            value=self._last_alt, minValue=0.0, maxValue=10000.0, decimals=0,
            tenths=True,
        )
        if ok:
            self._last_alt = alt
            self.altitude_requested.emit(alt)

    def _prompt_loiter_radius(self):
        radius, ok = ask_number(
            self, "Change Loiter Radius",
            "New loiter radius (m)\n(negative = counter-clockwise):",
            value=self._last_loiter_radius,
            minValue=-5000.0, maxValue=5000.0, decimals=0,
        )
        if ok:
            self._last_loiter_radius = radius
            self.loiter_radius_requested.emit(radius)

    def set_last_alt(self, alt):
        """Called from live telemetry so the dialog defaults to something sane."""
        self._last_alt = alt


class _OverlayButtonArea(QWidget):
    """
    Holds the HUD/FPV stack with a small button floating along its top edge,
    centred in the gap between the heading tape and the battery box. The
    button is a plain child rather than a layout item, so it costs no height
    in the column it sits in - putting it in its own row was enough to make
    the whole left panel scroll on a shorter window.
    """

    MARGIN = 6

    def __init__(self, content: QWidget, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(content)

        # A live widget borrowed from the HUD for as long as the FPV view
        # is showing: (widget, callable giving its geometry).
        self._adopted = None

        self.button = QPushButton("FPV", self)
        self.button.setStyleSheet(
            "QPushButton { background: rgba(0,0,0,0.55); color: #fff; "
            "border: 1px solid rgba(255,255,255,0.35); border-radius: 4px; "
            "font-size: 10px; font-weight: bold; padding: 2px 10px; }"
            "QPushButton:hover { background: rgba(55,168,219,0.55); }"
        )
        self.button.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_button()
        if self._adopted is not None:
            widget, geometry_fn = self._adopted
            widget.setGeometry(geometry_fn())
            widget.raise_()

    def adopt(self, widget, geometry_fn):
        """Float one of the HUD's real child widgets over the view.

        The FPV scene carries the HUD as a flat image, so anything meant to
        be clicked has to be a live widget sitting on top of it - drawn into
        the image it would look right and do nothing.
        """
        self._adopted = (widget, geometry_fn)
        widget.setParent(self)      # reparenting hides it
        widget.setGeometry(geometry_fn())
        widget.show()
        widget.raise_()

    def release(self, back_to):
        """Hand the borrowed widget back to its owner."""
        if self._adopted is None:
            return
        widget, geometry_fn = self._adopted
        self._adopted = None
        widget.setParent(back_to)
        widget.setGeometry(geometry_fn())
        widget.show()

    def set_label(self, text: str):
        """Change the caption and re-centre: a different word is a different
        width, and off-centre by half a letter is visible."""
        self.button.setText(text)
        self._place_button()

    def _place_button(self):
        b = self.button
        b.adjustSize()
        # The HUD fills this widget, so its geometry is ours.
        center = ArtificialHorizon.top_gap_center_x(self.width(), self.height())
        x = int(round(center - b.width() / 2.0))
        # Narrow window: the gap can close up entirely, so keep the button
        # on screen rather than letting it slide off the edge.
        x = max(self.MARGIN, min(x, self.width() - b.width() - self.MARGIN))
        b.move(x, self.MARGIN)
        b.raise_()


class MainWindow(QMainWindow):
    def __init__(self, connection_string):
        super().__init__()
        self.setWindowTitle(f"MavGCS {APP_VERSION}")
        self.setWindowIcon(QIcon(resource_path("mavgcs_icon.png")))
        # 1000 high, not 920, and the extra 80px is not for show. The HUD's
        # top edge is meant to fall on the window's vertical middle, and
        # the panels above it have to end there for that to be possible.
        # At 920 they do not: they finish 71px lower, and the only way to
        # pull them up was to take the command buttons back down to the
        # thin strip they started as. 1000 is also as tall as this screen
        # allows once the menu bar and Dock are accounted for.
        self.resize(1300, WINDOW_H)

        self.horizon = ArtificialHorizon()
        self.horizon.setMinimumHeight(HUD_MIN_H)
        self.telemetry = TelemetryPanel()
        self.mode_panel = ModePanel()
        self.arm_panel = ArmDisarmPanel()
        self.preflight_cal_panel = PreflightCalPanel()
        self.guided_panel = GuidedControlPanel()
        # Must be listening before the map page loads, since its tile URLs
        # point at this proxy's port. See tile_cache.py.
        self.tile_server = TileCacheServer()
        _tile_port = self.tile_server.start()
        # Caching map tiles is what lets a previously flown area work with
        # no internet at the field, so it is on by default rather than
        # something to remember to switch on beforehand. The server itself
        # still defaults to off - that is a sensible default for a cache
        # component; wanting it on is this application's policy.
        self.tile_server.set_size_limit(self.MAP_CACHE_MB_DEFAULT
                                        * 1024 * 1024)
        self.map_view = MapView(_tile_port)
        self.fpv_view = FpvView(_tile_port, load_settings().get("cesium_ion_token", ""))
        self.waypoint_panel = WaypointMissionPanel()
        self.messages_panel = MessagesPanel()
        self.sensor_panel = SensorHealthPanel()
        self.connection_panel = ConnectionPanel(*self._split_connection_string(connection_string))
        # The AI Helper: what it knows, from the start, and its window, once
        # it is asked for.
        self._helper = Helper(load_settings, save_setting)
        self._helper_window = None
        self._voice = Voice()       # for its warnings; silent until ticked
        # The meter lives on the connection panel, beside the buttons
        # it belongs with; this is how the handler reaches it.
        self.link_stats_label = self.connection_panel.link_stats_label
        # Its own explanation, kept to put back when several links - which
        # carry a tooltip listing each one - go back down to one.
        self._link_stats_tip = self.link_stats_label.toolTip()
        self.status_label = QLabel()
        # True while the feedback line is showing a connection problem that
        # we put there, and may therefore remove again.
        self._link_message_shown = False
        self.command_label = ElidedLabel()
        self.command_label.setStyleSheet("color: #ccc; font-size: 9px;")
        self.ack_label = ElidedLabel()
        self.ack_label.setStyleSheet("color: #888; font-size: 9px;")
        self.vehicle_state_label = QLabel()
        self.vehicle_state_label.setAlignment(Qt.AlignCenter)
        self.flight_time_label = QLabel()
        self.flight_time_label.setAlignment(Qt.AlignCenter)
        self.flight_time_label.setStyleSheet(
            "background-color: black; color: #ccc; font-size: 11px; "
            "font-weight: bold; padding: 3px 12px; border-radius: 4px;"
        )
        # Counts up while armed, back to zero on disarm. Monotonic rather
        # than wall-clock so it can't jump if the system clock is corrected.
        self._flight_start = None
        # Accumulates the numbers reported after landing.
        self._flight_stats = FlightStats()
        # The flight last reported on: (its record, the parts before the
        # link dropped, home), and the window with it, while that is open.
        self._last_summary = None
        self._summary_window = None
        self.flight_time_label.mouseReleaseEvent = self._on_flight_time_click
        # Gone while armed, and not heard since.
        self._lost_armed = False
        self._vehicle_cleared_at = float("-inf")
        # The last place the aircraft was, with when and how high. Kept in
        # this file as well, if there is one: see keep_position_in.
        self._last_fix = None
        self._position_file = None
        self._position_saved_at = float("-inf")
        # Whether this is of a flight: an aircraft only looked at on the
        # bench must not take the place of the one still lying in a field.
        self._fix_flown = False
        self._wp_bearing = None
        # Can it still get home on what is left in the pack?
        self._return_home = ReturnHomeEstimator()
        # For the AI Helper: see _in_the_air.
        self._beats_untold = 0      # heartbeats since one said if it flies
        self._seems_in_air = False
        # For the helper's figures: what the aircraft has at a waypoint that
        # was made another kind on the map since. By its id.
        self._sent_cmds, self._aboard_cmds = {}, {}
        self._sent_alts, self._aboard_alts = {}, {}     # and its heights
        # How high the mission is above the ground, and of which request to
        # the worker that is the answer: (asked, of points, of legs).
        self._clearance_asked, self._clearances = None, (None, {}, {}, set())
        # SYS_STATUS's own remaining-percent figure, shown beneath the
        # verdict. Not an input to it: the estimate works in mAh, which
        # is the honest unit, while this is the autopilot's own reading.
        self._battery_pct = "--"
        # The verdict is pushed on a timer rather than on every input.
        # Its ingredients arrive at four different rates, and recomputing
        # on each would cross into the map page several times a second to
        # say the same thing.
        self._rh_timer = QTimer(self)
        self._rh_timer.setInterval(1000)
        self._rh_timer.timeout.connect(self._push_return_home)
        self._rh_timer.start()
        # Set by the link if this aircraft's elevator cannot be read.
        self._elevator_unavailable = ""
        self._wp_dist = None
        self._mode = None
        self._was_connected = False
        self._trim_throttle = None
        # Recent HUD state, so the overlay drawn over the 3D view can be
        # rendered at the moment that view is actually showing rather than
        # at the newest telemetry. Without this the instrument lines lead
        # the scene by the playback delay - rolling out of a turn, the
        # horizon line levelled a second before the ground did.
        self._home_pos = None       # (lat, lon) once the vehicle reports it
        self._home_wanted = None    # a home change that is not answered yet
        self._hud_history = deque(maxlen=240)
        # Where the aircraft has actually been, as (metres flown, AMSL),
        # so the AGL panel can draw the climb and descent it really did
        # rather than a straight line projected backwards from now.
        self._agl_history = deque()
        self._agl_flown_m = 0.0
        self._agl_last_fix = None
        self._agl_behind_m = 0.0
        # Where the ground was last read from: (lat, lon, course).
        self._agl_read_at = None
        self._att_interval_ms = 250.0
        self._pos_interval_ms = 350.0
        self._last_att_time = None
        self._last_pos_time = None
        # Flights whose link died before they could be closed off, oldest
        # first. A marginal radio drops repeatedly rather than once, so this
        # is a list: keeping only the most recent would silently discard the
        # earliest part of a stuttering flight.
        self._suspended_flights = []
        # Whether this link has ever reported the vehicle DISARMED. If it
        # hasn't by the time we first see it armed, we joined an aircraft
        # that was already flying and the clock can only be a lower bound.
        self._seen_disarmed = False
        self._flight_partial = False
        self._flight_timer = QTimer(self)
        # 250ms and a precise timer: the seconds digit is truncated, so a
        # coarse half-second tick can leave the display a whole second
        # behind what the clock actually says.
        self._flight_timer.setInterval(250)
        self._flight_timer.setTimerType(Qt.PreciseTimer)
        self._flight_timer.timeout.connect(self._update_flight_time)
        self._update_flight_time()
        self._armed = False
        self._ready_to_arm = False
        self._update_vehicle_state_label()
        self._last_alt = 30.0  # default guess used to pre-fill the fly-to dialog
        self._last_lat = None
        self._last_lon = None
        self._placed = True         # had the last position message a place?
        # One dict per waypoint: {"id", "lat", "lon", "alt"} with alt None
        # meaning "fly the mission default". _sent_mission holds references
        # to the very same dicts, so editing an altitude reaches both.
        self._waypoint_queue = []
        self._sent_mission = []
        # Which waypoint the aircraft is flying to, as a waypoint id. -1 is
        # none: not in AUTO, mission done, or nothing uploaded by us.
        self._active_wp_id = -1
        # What the aircraft last said it is flying to, or would go back to.
        self._mission_seq = 0
        # Whether the map has been told that ACT can be pressed.
        self._act_ready = False
        # The queue as it was before Start Mission, until the aircraft has
        # it: see on_mission_start_failed.
        self._start_undo = None
        # The mission before it, until then: (points, default altitude, the
        # connection it was sent over).
        self._start_before = None
        # The connection the mission on the map was sent over, as a weak
        # reference: it is not to be kept alive by this. Another one may be
        # to another aircraft: see on_update_mission.
        self._mission_link = None
        # When a fly-to was last sent and not yet seen to be taken: the
        # GUIDED it brings is not a change of target. See on_status.
        self._fly_to_at = None
        self._mission_default_alt = None
        # What the next mission's altitudes will be measured from, offered
        # as the answer already filled in. Relative to home is where this
        # starts and the only thing missions were sent with before the
        # Start Mission dialog asked.
        self._mission_frame = "RELATIVE"
        # What the next mission does when it runs out of waypoints, offered
        # as the answer already filled in. RTL is where this starts and
        # what every mission did before the dialog asked: ArduPilot returns
        # home at the end of a mission on its own.
        self._mission_end = "RTL"
        # Home's own height above sea level, which is what turns a
        # waypoint's relative altitude into something the terrain can be
        # compared against.
        self._home_alt_amsl = None
        # The homes this flight has had: (when, home, the aircraft then).
        self._flight_homes = []
        # Corners handed to the aircraft but not yet acknowledged.
        self._pending_fence = []
        # A click on Clear that the aircraft has yet to answer.
        self._fence_clicked = False
        # The aircraft has said that the fence drawn here is on.
        self._fence_was_on = False
        # The aircraft said that it has no fence, with this one on the map.
        self._fence_lost = False
        # Done, with nothing drawn: the stored fence on again. "asked" while
        # it is read whether it is the one on the map, "sent" until the
        # aircraft says that it is on, "unsure" if it did not. Else None.
        self._fence_again = None
        # The fence the aircraft is actually holding, kept so the mission
        # can be checked against it.
        self._fence_points = []
        # The one on the map came from the aircraft (Read) and not from here:
        # its shapes, as MavlinkLink._fence_zones gives them.
        self._read_fence = None
        # The mission on the map was sent, and the aircraft has not said that
        # it has it: this may be the only one there is.
        self._mission_unconfirmed = False
        # The mission as it stood on the map when Read was pressed.
        self._read_over = []
        # The ids of waypoints read. The map numbers those clicked on it,
        # from 1.
        self._read_ids = itertools.count(1000001)
        # A home change that has been sent and not yet answered.
        self._home_move_worker = None
        # The vehicle's parameters, and the window showing them.
        self._params = {}
        self._params_dialog = None
        self._params_loading = None
        self._home_move_timer = None
        # Remembered so the same warning is not announced on every recheck.
        self._last_terrain_warning = ([], [])
        # When the aircraft last reported ground it actually knew.
        # Until it does, anything shown is borrowed from our own
        self._vehicle_terrain_at = None
        # Whether the map has been told that it has none.
        self._terrain_lacking = False
        # The last answer from our own terrain, kept so the display can
        # fall back to it the moment the aircraft's own reading goes
        # stale - without waiting for the aeroplane to move far enough
        # for a fresh lookup to be worth doing.
        self._own_terrain_elev = None
        self._last_fence_warning = ([], [])
        self._last_amsl_alt = 0.0
        # True height above the terrain below, from TERRAIN_REPORT. None
        # until the vehicle sends one (it needs terrain data loaded), in
        # which case the 3D view falls back to height above home.
        self._last_agl = None
        # Attitude in degrees, kept for the 3D camera: the horizon
        # widget stores roll/pitch in radians and drops yaw entirely.
        self._last_att_deg = (0.0, 0.0, 0.0)   # yaw, pitch, roll
        self._last_groundspeed = 0.0
        self._last_heading = 0.0
        self._last_climb = 0.0

        # Runs independently of the mavlink connection lifecycle (it just
        # sits idle with no valid telemetry until on_position/on_vfr start
        # feeding it) - terrain tile downloads take real time, so this
        # can't run on the GUI thread. See terrain_provider.py.
        self.terrain_worker = TerrainRadarWorker(self)
        self.terrain_worker.fan_ready.connect(self.on_terrain_fan_ready)
        self.terrain_worker.profile_at.connect(self.on_terrain_profile_at)
        self.terrain_worker.profile_ready.connect(self.on_terrain_profile_ready)
        self.terrain_worker.terrain_status.connect(
            self.map_view.set_terrain_status)
        self.terrain_worker.start()
        self.vehicle_terrain_worker = terrain_provider.VehicleTerrainWorker(self)
        self.vehicle_terrain_worker.ready.connect(self.on_own_terrain)
        self.vehicle_terrain_worker.start()

        # Checks the mission against the ground under it. Its own thread
        # because a waypoint over unvisited country means downloading a
        # terrain tile, which takes seconds.
        self.wp_terrain_worker = WaypointTerrainWorker(self)
        self.wp_terrain_worker.result_ready.connect(self.on_wp_terrain_result)
        self.wp_terrain_worker.start()

        # Same idea for ADS-B - starts disabled, only fetches while the
        # map's "ADS-B" checkbox is on (see map_view.py's adsb_toggled).
        # Anything pushed before the page finishes loading is dropped, so
        # redraw the overlay once it's ready.
        self.fpv_view.loadFinished.connect(lambda ok: self._push_hud_overlay())
        # Apply the remembered cache sizes once the map page exists, and
        # point its dropdowns at what was applied, so the controls never
        # disagree with what is actually in force.
        self.map_view.loadFinished.connect(lambda ok: self._apply_cache_limits())

        self.adsb_worker = AdsbWorker(self)
        self.adsb_worker.contacts_ready.connect(self.map_view.update_adsb_contacts)
        self.adsb_worker.contacts_ready.connect(self._on_helper_contacts)
        self.adsb_worker.start()

        left_content = QWidget()
        left_content.setStyleSheet("""
            QPushButton { font-size: 10px; padding: 3px 4px; }
""" + BUTTON_FILL + """            QGroupBox {
                font-size: 10px; font-weight: bold;
                margin-top: 6px; padding-top: 4px;
            }
            QGroupBox::title {
                subcontrol-origin: margin; left: 6px; padding: 0 2px;
            }
            QLabel { font-size: 10px; }
            QCheckBox { font-size: 10px; }
        """ + GROUPBOX_TITLE)
        left_layout = QVBoxLayout(left_content)
        left_layout.setSpacing(SECTION_GAP)
        left_layout.setContentsMargins(6, 6, 6, 6)
        # The information section: link state and vehicle state on one
        # row, then the last command with its ACK and the flight timer.
        #
        # Two rows but one section, so they are wrapped in a layout of
        # their own. Added straight to the column they were two items,
        # which put a full SECTION_GAP between them - spacing meant for
        # the space between sections, opening up inside one.
        info_section = QVBoxLayout()
        info_section.setSpacing(INFO_ROW_GAP)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status_label, stretch=1)
        status_row.addWidget(self.vehicle_state_label)
        info_section.addLayout(status_row)
        # Command/ACK text on the left, flight time in the space beside it.
        info_row = QHBoxLayout()
        info_col = QVBoxLayout()
        info_col.setSpacing(INFO_ROW_GAP)
        info_col.addWidget(self.command_label)
        info_col.addWidget(self.ack_label)
        info_row.addLayout(info_col, stretch=1)
        info_row.addWidget(self.flight_time_label, alignment=Qt.AlignTop)
        info_section.addLayout(info_row)
        left_layout.addLayout(info_section)
        # No stretch anywhere in this column. There were three, then one,
        # and both arrangements bought the same thing at the same price:
        # a stretch absorbs leftover height by opening a gap, so whichever
        # gap it sits in stops being SECTION_GAP. As the one above this
        # panel it was 4px wide, which made the gap here 12 against the 8
        # everywhere else.
        #
        # With no stretch the seven sections are spaced by SECTION_GAP and
        # nothing else, and the column is sized to fill its viewport
        # exactly - see CONTROL_BUTTON_H, which is what the fit is tuned
        # with.
        left_layout.addWidget(self.arm_panel)
        # The button lives on the arm panel now; everything that
        # updates its text still reaches it through this name.
        self.params_btn = self.arm_panel.params_btn
        self.arm_panel.params_requested.connect(self.on_show_parameters)
        self.arm_panel.get_params_requested.connect(
            self.on_refresh_parameters)
        # The stretches between these four panels are what absorb the
        # height this column does not otherwise use, and they are here
        # rather than in one lump lower down for a reason worth writing
        # out.
        #
        # macOS lays these panels out about 160px shorter than Windows
        # does - same widgets, same rows, smaller font metrics - so a Mac
        # has slack in this column that Windows never has. Collected in a
        # single stretch it appeared as one conspicuous gap; spread
        # between the groups it reads as the spacing the Windows build
        # gets for free from its own taller panels.
        #
        # What it must not do is sit between the Guided Control panel and
        # the HUD, or below the data panel: the HUD belongs directly under
        # Guided Control, and the data panel belongs on the bottom edge.
        left_layout.addWidget(self.preflight_cal_panel)
        left_layout.addWidget(self.mode_panel)
        left_layout.addWidget(self.guided_panel)
        # HUD and 3D FPV occupy the same slot; the button swaps between them.
        self.view_stack = QStackedWidget()
        self.view_stack.addWidget(self.horizon)   # index 0
        self.view_stack.addWidget(self.fpv_view)  # index 1

        # The toggle floats over the view rather than sitting in its own
        # row: an extra row costs vertical space in this column, which on a
        # shorter window is enough to push the whole panel into scrolling.
        # It centres itself in the gap between the heading tape and the
        # battery box, so it covers neither.
        self.view_area = _OverlayButtonArea(self.view_stack)
        view_area = self.view_area
        self.view_toggle_btn = view_area.button
        self.view_toggle_btn.clicked.connect(self.on_toggle_view)
        # The HUD and the data panel beneath it are one unit, and
        # HUD_BLOCK_H is that unit's height. It is the number that decides
        # where the top edge of the HUD falls, because the data panel is
        # pinned to the bottom of this column: the block hangs from the
        # bottom, so its height is its top edge.
        #
        # 484 puts that edge on the window's vertical middle at the
        # default 1000px height. Stated as the block rather than as a
        # HUD-to-data ratio because the edge is the thing being placed;
        # a ratio got within 3px and could not be nudged closer without
        # becoming a magic number with no meaning of its own. The ratio
        # is still there as a consequence - 281 against 199, a little over
        # 1.4 - it is simply not what is being chosen.
        #
        # The HUD used to carry the only stretch factor in this column and
        # absorbed every pixel the panels above did not use: 377px against
        # the data panel's 133 on a 920-high window, nearly three times
        # the height it should have had.
        #
        # The 3D FPV view shares this slot on purpose and is therefore
        # sized by the same rule. That is the intent, not a side effect:
        # the slot is the HUD's space, whichever of the two is in it.
        if HUD_BLOCK_H is None:
            # Windows, as released. The HUD carries this column's only
            # stretch factor and absorbs whatever the panels above leave
            # over, which is what keeps the content exactly the height of
            # the viewport and the scroll bar out of sight. Neither half
            # is pinned: the data panel takes its natural height and the
            # HUD takes the rest.
            left_layout.addWidget(view_area, stretch=1)
            left_layout.addWidget(self.telemetry)
        else:
            # macOS. Both halves pinned, not merely given a size, so that
            # leftover height can never be handed to them - a QVBoxLayout
            # grows whatever will accept growth, and a data panel that
            # stretches moves the HUD's edge off the middle and spreads
            # its own rows while doing it.
            view_area.setFixedHeight(HUD_BLOCK_H - left_layout.spacing()
                                     - self.telemetry.sizeHint().height())
            self.telemetry.setFixedHeight(
                self.telemetry.sizeHint().height())
            # No stretch: the HUD sits directly beneath Guided Control and
            # the data panel on the bottom edge, and the column is sized
            # to fill its viewport exactly.
            left_layout.addWidget(view_area)
            left_layout.addWidget(self.telemetry)

        # Everything above is stacked with its natural size, not squeezed to
        # fit - if the window is too short to show it all, this scrolls
        # instead of compressing/overlapping widgets.
        left = QScrollArea()
        left.setWidget(left_content)
        left.setWidgetResizable(True)
        left.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left.setMinimumWidth(340)

        right = QWidget()
        # Kept, because the floating video is laid over it. Over the whole
        # right-hand side rather than only the map: the panels above the
        # map are as good a place to park a picture as the map itself,
        # and being unable to move it off the map made the top of the
        # window unusable for it.
        self.right_pane = right
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)

        top_right_stack = QVBoxLayout()
        top_right_stack.setSpacing(4)
        top_right_stack.addWidget(self.connection_panel)
        top_right_stack.addWidget(self.waypoint_panel)

        # The messages log with the systems strip beneath it. They share
        # the width the log used to have on its own, and between them the
        # height, so the row is no taller than it was and the map keeps
        # what it had.
        messages_stack = QVBoxLayout()
        messages_stack.setSpacing(4)
        messages_stack.addWidget(self.messages_panel, stretch=1)
        messages_stack.addWidget(self.sensor_panel)

        top_row = QHBoxLayout()
        top_row.addLayout(messages_stack, stretch=3)
        top_row.addLayout(top_right_stack, stretch=1)
        right_layout.addLayout(top_row)

        right_layout.addWidget(self.map_view, stretch=1)

        central = QWidget()
        main_layout = QHBoxLayout(central)
        main_layout.addWidget(left, stretch=2)
        main_layout.addWidget(right, stretch=3)
        self.setCentralWidget(central)

        # Deliberately NOT auto-connecting - self.link stays None until
        # the user clicks Connect in the Connection panel. The CLI
        # connection_string is only used to pre-fill that panel's fields.
        self.link = None
        self._set_link_status(False, "Not connected")
        self.connection_panel.connect_requested.connect(self.on_connect_requested)
        self.connection_panel.add_link_requested.connect(self.on_add_link_requested)
        self.connection_panel.remove_link_requested.connect(
            self.on_remove_link_requested)
        self.connection_panel.choose_link_requested.connect(
            self.on_choose_link_requested)
        self.connection_panel.disconnect_requested.connect(self.on_disconnect_requested)
        self.connection_panel.update_requested.connect(self.on_check_updates)
        self.connection_panel.telemetry_settings_requested.connect(
            self.on_telemetry_settings)
        self.connection_panel.helper_requested.connect(
            self.on_helper_requested)

        self.map_view.fly_to_here.connect(self.on_fly_to_here)
        self.map_view.waypoint_added.connect(self.on_waypoint_added)
        self.map_view.waypoint_alt_changed.connect(self.on_waypoint_alt_changed)
        self.map_view.waypoint_cmd_changed.connect(self.on_waypoint_cmd_changed)
        self.map_view.waypoint_act.connect(self.on_waypoint_act)
        self.map_view.waypoint_moved.connect(self.on_waypoint_moved)
        self.map_view.fence_requested.connect(self.on_fence_requested)
        self.map_view.home_moved.connect(self.on_home_moved)
        self.map_view.fence_cleared.connect(self.on_fence_cleared)
        self.map_view.fence_erased.connect(self.on_fence_erased)
        self.map_view.fence_on_again.connect(self.on_fence_on_again)
        self.map_view.plan_read_pressed.connect(self.on_read_pressed)
        self.map_view.terrain_upload_pressed.connect(
            self.on_terrain_upload_pressed)
        self.map_view.terrain_upload_requested.connect(
            self.on_terrain_upload_requested)
        self.map_view.terrain_upload_stopped.connect(
            self.on_terrain_upload_stopped)
        self.map_view.waypoint_mode_off.connect(
            self.on_map_waypoint_mode_off)
        self.map_view.adsb_toggled.connect(self.adsb_worker.set_enabled)
        self.map_view.adsb_center_changed.connect(self.adsb_worker.update_center)
        # Under the watcher only, say what the map is drawing every few
        # seconds. ANGLE's input layout cache overflows in a burst just
        # before the compositor faults, and that cache is keyed on what is
        # being drawn - but the log's run-up to a crash reads as entirely
        # idle, so there was nothing to correlate the burst against. Off
        # by default and costs nothing; watch.bat turns it on.
        self._draw_state_timer = None
        if os.environ.get("MAVGCS_WATCH_STATE") == "1":
            self._draw_state_timer = QTimer(self)
            self._draw_state_timer.timeout.connect(self._log_draw_state)
            self._draw_state_timer.start(5000)
        # Every log should say which card it ran on. The compositor crash
        # hunt turned entirely on that and no log recorded it, so the GPU
        # had to be inferred from what else was running at the time.
        # Retried rather than fired once: the map page takes a few
        # seconds and there is no ready signal to hang this on.
        self._adapter_tries = 0
        self._graphics_adapter = ""
        self._adapter_timer = QTimer(self)
        self._adapter_timer.timeout.connect(self._report_graphics_adapter)
        self._adapter_timer.start(3000)
        self.map_view.tile_cache_limit_changed.connect(self.on_tile_cache_limit)
        self.map_view.tile_cache_clear_requested.connect(self.on_tile_cache_clear)
        self.map_view.video_requested.connect(self.on_video_requested)
        self.map_view.qr_requested.connect(self.on_qr_requested)
        self.map_view.terrain_follow_requested.connect(
            self.on_terrain_follow_requested)
        self.map_view.terrain_cache_limit_changed.connect(self.on_terrain_cache_limit)
        self.map_view.terrain_cache_clear_requested.connect(self.on_terrain_cache_clear)
        # Keep the map's cache readout current: the size changes as tiles
        # stream in, not just when the user touches the control.
        self._tile_stats_timer = QTimer(self)
        self._tile_stats_timer.setInterval(2000)
        self._tile_stats_timer.timeout.connect(self._push_tile_cache_stats)
        self._tile_stats_timer.timeout.connect(self._push_cog_status)
        self._tile_stats_timer.start()

        self._update_checker = None
        self._update_silent = False
        # Set the moment closeEvent begins, and checked by anything that
        # would otherwise start work or open a window afterwards. The
        # startup check below is the case that bit: it fires on a timer,
        # and a close that took a second or two to get through - stopping
        # a video reader, say - let that timer land in a program that was
        # already on its way out, starting a thread that teardown then
        # destroyed while it ran. Qt aborts the process for that.
        self._closing = False
        if load_settings().get(UpdateDialog.SETTING_AUTO, False):
            # After the window is up, so a slow or hanging request cannot
            # delay the app appearing.
            QTimer.singleShot(4000, lambda: self.on_check_updates(silent=True))
        # Ask Windows to run this program on the discrete GPU. Every crash
        # the watcher caught happened while the map was on the integrated
        # one, and none on the GeForce - and Chromium's own switches do
        # not move it, so the per-application preference is the only lever
        # there is. It applies from the next start, never this one.
        QTimer.singleShot(1500, self._prefer_high_performance_gpu)
        self.waypoint_panel.mode_toggled.connect(self.on_waypoint_mode_toggled)
        self.waypoint_panel.start_requested.connect(self.on_start_mission)
        self.waypoint_panel.update_requested.connect(self.on_update_mission)
        self.waypoint_panel.clear_requested.connect(self.on_clear_pressed)
        self.waypoint_panel.clear_mission_requested.connect(self.on_clear_vehicle_mission)
        # These two go through wrapper methods rather than binding
        # directly to self.link.set_mode/preflight_calibration - a direct
        # bind captures whatever self.link IS at connect() time, and
        # would silently keep pointing at a stale, stopped link object
        # after any reconnect (self.link gets replaced with a new
        # instance, but the old binding doesn't follow it).
        self.mode_panel.mode_requested.connect(self.on_mode_requested)
        self.mode_panel.abort_landing_requested.connect(self.on_abort_landing)
        self.mode_panel.landing_held_back.connect(self.on_landing_held_back)
        self.mode_panel.fly_to_requested.connect(self.on_fly_to_latlon)
        self.arm_panel.arm_requested.connect(self.on_arm_requested)
        self.arm_panel.force_disarm_requested.connect(self.on_force_disarm)
        self.preflight_cal_panel.calibration_requested.connect(self.on_calibration_requested)
        self.guided_panel.speed_requested.connect(self.on_speed_requested)
        self.guided_panel.altitude_requested.connect(self.on_altitude_requested)
        self.guided_panel.loiter_radius_requested.connect(self.on_loiter_radius_requested)

    def on_attitude(self, roll, pitch, yaw):
        self.horizon.set_attitude(roll, pitch, yaw)
        self.telemetry.set_value("roll_deg", f"{math.degrees(roll):.2f}")
        self.telemetry.set_value("pitch_deg", f"{math.degrees(pitch):.2f}")
        # ATTITUDE.yaw is in radians over -pi..+pi (MAVLink spec), so a
        # raw degrees() conversion goes negative past 180 instead of
        # continuing to 360 - wrap it, same fix as the wind direction bug.
        self.telemetry.set_value("yaw_deg", f"{math.degrees(yaw) % 360:.2f}")
        # Drive the 3D camera from the same attitude. Only while the FPV
        # view is showing - each call crosses into the web page, and there's
        # no point paying that for a hidden widget.
        self._last_att_deg = (math.degrees(yaw) % 360,
                              math.degrees(pitch), math.degrees(roll))
        self._flight_stats.on_attitude(math.degrees(roll))
        self._last_att_time = self._note_interval("_att_interval_ms",
                                                  self._last_att_time)
        self._record_hud_state()
        if self.view_stack.currentIndex() == 1:
            self._push_fpv_attitude()
            self._push_hud_overlay()

    def on_ground_track(self, course_deg, groundspeed):
        """Direction of travel, which the map draws alongside the heading -
        the gap between the two is the crab angle."""
        self.map_view.set_ground_track(course_deg, groundspeed)
        # The terrain radar is told here and not in on_position, which the
        # same message reaches first: there the course was still the one
        # before, and in a turn the Live AGL slice trailed behind.
        if self._last_lat is None or not self._placed:
            # No position yet to look around, or to keep with this speed:
            # what is held is of the aircraft connected before.
            return
        self.terrain_worker.update_telemetry(
            self._last_lat, self._last_lon, self._last_heading,
            self._last_groundspeed, course_deg if course_deg >= 0.0 else None)
        self._keep_position(course_deg, groundspeed)

    # Below this the aircraft is not really going anywhere, and
    # distance/speed turns into hours that change every second.
    ETA_MIN_GS_MPS = 1.0
    # ArduPilot reports a distance of zero when there is no waypoint to
    # steer to, which is not the same as having arrived.
    ETA_MIN_DIST_M = 1.0
    # Past this the number is not telling anyone anything useful.
    ETA_MAX_S = 100 * 3600
    # The modes that actually fly to a waypoint, and so have an arrival
    # worth timing. Everything else shows a dash.
    #
    # This was the other way round once - a list of modes to suppress,
    # holding LOITER, CIRCLE and CRUISE - and every mode nobody had
    # thought of fell straight through it. Hand-flying in MANUAL or FBWA,
    # ArduPlane goes on reporting the distance to whatever waypoint it
    # was last steering to, so the box counted down towards a waypoint
    # the aircraft was not flying to and nothing was going to reach.
    # STABILIZE, ACRO, FBWB, TRAINING, AUTOTUNE and the quadplane hover
    # modes all did the same, as would any mode added to ArduPlane after
    # this was written. Naming what does navigate fails the safe way: a
    # mode this does not know about shows a dash rather than a number
    # that means nothing.
    #
    # TAKEOFF is deliberately left out. It climbs along the runway
    # heading to a target altitude rather than to a place, so its
    # distance recedes as you fly at it - the same reason CRUISE is not
    # in the list.
    ETA_NAV_MODES = ("AUTO", "GUIDED", "RTL", "AUTOLAND", "QRTL")
    ETA_LABEL = "ETA to WP : "

    def on_nav_target(self, bearing_deg, distance_m):
        self.map_view.set_nav_target(bearing_deg, distance_m)
        self._wp_dist = distance_m
        self._wp_bearing = bearing_deg
        self._push_eta()

    def _push_eta(self):
        """Time to the waypoint, from distance and groundspeed.

        Deliberately blank rather than approximate in the cases where the
        arithmetic runs away: standing still divides by nothing, and no
        waypoint reports zero distance, which reads as "arrived" if you
        let it.
        """
        # Not navigating says so rather than vanishing: the box
        # disappearing would look like a fault, where a dash says plainly
        # that there is no arrival to time.
        if getattr(self, "_mode", None) not in self.ETA_NAV_MODES:
            self.map_view.set_eta(self.ETA_LABEL, "--")
            return
        if self._return_home.too_windy_for(self._wp_bearing):
            # Held back or blown away by the wind: there is no arrival.
            self.map_view.set_eta(self.ETA_LABEL, "--")
            return
        dist = getattr(self, "_wp_dist", None)
        gs = self._last_groundspeed
        if (dist is None or dist < self.ETA_MIN_DIST_M
                or gs is None or gs < self.ETA_MIN_GS_MPS):
            self.map_view.set_eta("")
            return
        seconds = dist / gs
        if seconds > self.ETA_MAX_S:
            self.map_view.set_eta("")
            return
        self.map_view.set_eta(self.ETA_LABEL, self._hms(seconds))

    @staticmethod
    def _hms(seconds: float) -> str:
        """m:ss under an hour, h:mm:ss over it."""
        total = int(round(seconds))
        h, rem = divmod(total, 3600)
        m, sec = divmod(rem, 60)
        if h:
            return f"{h}:{m:02d}:{sec:02d}"
        return f"{m}:{sec:02d}"

    def on_turn_rate(self, deg_per_s):
        self.map_view.set_turn_rate(deg_per_s)

    def on_home_bearing(self, bearing_deg):
        self.map_view.set_home_bearing(bearing_deg)
        self._return_home.set_home_bearing(bearing_deg)

    def on_battery_power(self, amps, consumed_mah):
        self._return_home.set_power(amps, consumed_mah)
        self.horizon.set_battery_power(amps, consumed_mah)

    def on_battery_state(self, state):
        self._return_home.set_battery_state(state)
        self.horizon.set_battery_state(state)

    def on_flying(self, flying):
        self._return_home.set_flying(flying)
        self._beats_untold = 0

    def on_battery_limits(self, capacity_mah, low_mah):
        self._return_home.set_limits(capacity_mah, low_mah)

    def on_home_distance(self, metres):
        self._return_home.set_distance(metres)

    def _push_return_home(self):
        """Hand the map the verdict, once a second.

        The box is up for as long as there is an aircraft on the other
        end, not only once it can answer. Sitting on the ground it has no
        verdict to give - no airspeed to fly the wind triangle with, and
        home is under the wheels - but appearing halfway through a flight
        is how a readout gets missed. It shows dashes until it knows,
        which also makes it obvious when something never arrives.
        """
        if not self._was_connected:
            self.map_view.set_return_home("off", "", "", "")
            return
        state, need, have = self._return_home.verdict()
        percent = self._battery_pct
        # Counted together with the AI Helper's battery window, so that the
        # two never tell different things (2026-12-31). Without the helper it
        # is counted here, as before.
        shared = self._tell_helper("home_reach")
        if shared is not None:
            have, percent = shared.have, shared.left or percent
            if shared.state is not None:
                state, need = shared.state, shared.need
        if state in ("off", "home"):
            # Deliberately not one of the three verdict colours: no
            # judgement has been made, and grey is the honest colour for
            # that.
            state, text = "unknown", "--"
        else:
            text = (shared and shared.text) or self.RETURN_HOME_TEXT[state]
        need_s = "--" if need is None else f"{need:.0f}"
        have_s = "--" if have is None else f"{have:.0f}"
        self.map_view.set_return_home(
            state, text, f"{need_s} of {have_s} mAh", percent)

    def on_home_in_doubt(self):
        """Moved or not: nothing is measured to the old home any more."""
        self._home_pos = None
        self._return_home.set_distance(None)

    def on_home_position(self, lat, lon, alt_amsl):
        self._tell_home_change(lat, lon)
        self._home_pos = (lat, lon)     # marked in the exported KMZ too
        if self._flight_stats.running:
            self._flight_homes.append(
                (time.monotonic(), self._home_pos,
                 (self._last_lat, self._last_lon)))
        self._home_alt_amsl = alt_amsl
        self.map_view.set_home(lat, lon)
        # Every waypoint's clearance is measured from here, so a new home
        # changes all of them.
        self._recheck_waypoint_terrain()
        self._recheck_fence_containment()

    def _is_wanted_home(self, lat, lon):
        return max(abs(lat - self._home_wanted[0]),
                   abs(lon - self._home_wanted[1])) < 1e-6

    def _tell_home_change(self, lat, lon):
        """What became of a home change that drew no answer."""
        timer = self._home_move_timer
        if self._home_wanted is None or (
                timer is not None and timer.isActive()):
            return                      # its answer may still come
        taken, self._home_wanted = self._is_wanted_home(lat, lon), None
        if taken:
            self.on_command_feedback("Home change accepted")
        else:
            self.on_command_feedback(
                "Home was NOT moved there - the aircraft says that home is "
                "at %.6f, %.6f" % (lat, lon))

    def _recheck_waypoint_terrain(self):
        """Ask whether any waypoint is at or below the ground under it.

        Handed off whole each time rather than tracking what changed:
        moving home, editing one altitude or sending a new default all
        alter the answer for points that did not themselves move, and the
        worker skips a request identical to the one it just answered.
        """
        points, ends = [], []
        for route in self._mission_routes():
            for wp in route:
                alt = wp["alt"]
                if alt is None:
                    alt = self._mission_default_alt
                if alt is None:
                    # No altitude decided for this point yet, so there is
                    # nothing to check it against.
                    continue
                # The frame goes with the number: the same 80 is a
                # different height above the ground depending on what it
                # is measured from, and the worker is what turns one into
                # the other.
                points.append((wp["id"], wp["lat"], wp["lon"], float(alt),
                               wp.get("frame", "RELATIVE"))
                              + ((True,) if MainWindow._lands(wp) else ()))
            # No leg from the end of this route to the start of the next.
            if points:
                ends.append(points[-1][0])
        self.wp_terrain_worker.check(self._home_alt_amsl, points, ends)
        self._clearance_asked = (self._home_alt_amsl, points, ends)

    @staticmethod
    def _lands(wp):
        return wp.get("cmd") in ("LAND", "VTOL_LAND")

    def _mission_routes(self):
        """The waypoints as routes, each in flight order and each point
        once: the mission on the vehicle, then the one being drawn.

        Two routes, never one. Run together into a single list, the end of
        one met the start of the other as a leg nothing will ever fly -
        and the terrain check drew it red whenever it crossed the ground:
        a line from a new draft point to the mission being flown (user
        report, 2026-10-10). The fence check invented the same leg.

        _sent_mission holds the very same dicts as _waypoint_queue for a
        moment while a mission is started, so a point already on one
        route is not repeated on the other.
        """
        routes, seen = [], set()
        for batch in (self._sent_mission, self._waypoint_queue):
            route = [wp for wp in batch if wp["id"] not in seen]
            seen.update(wp["id"] for wp in route)
            if route:
                routes.append(route)
        return routes

    def _mission_points(self):
        """Every waypoint once, the routes one after the other. For what is
        asked of each point on its own - never for the legs between them,
        which belong to _mission_routes."""
        return [wp for route in self._mission_routes() for wp in route]

    def _recheck_fence_containment(self):
        """Which waypoints sit outside the fence, and which legs leave it.

        ArduPilot does not do this. Its only fence check on a coordinate
        is in the reposition handler, which is why Fly To Here is refused
        outside the fence while an AUTO mission is flown regardless - the
        firmware treats the fence as a boundary to breach in the air, not
        as something a mission is measured against. So the mission is
        measured against it here instead, and the answer is drawn rather
        than enforced: the aircraft will still fly whatever it is given.
        """
        pts = self._mission_points()
        if not self._fence_points or not pts:
            self.map_view.set_fence_violations([], [])
            self._last_fence_warning = ([], [])
            return
        outside = [wp["id"] for wp in pts
                   if not point_in_fence(wp["lat"], wp["lon"],
                                         self._fence_points)]
        legs = []
        for route in self._mission_routes():
            for a, b in zip(route, route[1:]):
                if leg_leaves_fence((a["lat"], a["lon"]),
                                    (b["lat"], b["lon"]), self._fence_points):
                    legs.append((a["id"], b["id"]))
        self.map_view.set_fence_violations(outside, legs)
        # Every edit to the route runs this again; the message is only
        # worth repeating when the answer has actually changed.
        state = (outside, legs)
        if (outside or legs) and state != self._last_fence_warning:
            parts = []
            if outside:
                parts.append("%d waypoint%s outside the fence"
                             % (len(outside), "" if len(outside) == 1 else "s"))
            if legs:
                parts.append("%d leg%s leaving it"
                             % (len(legs), "" if len(legs) == 1 else "s"))
            self.on_command_feedback(
                "%s - the mission will still fly" % ", ".join(parts))
        self._last_fence_warning = state

    def on_wp_terrain_result(self, clearances, legs):
        """Ground clearance for each waypoint the terrain is known under.

        The map is given every figure, not only the failures: knowing a
        point clears by eight metres is worth as much as knowing another
        one does not clear at all, and both come from the same
        subtraction.
        """
        self.map_view.set_waypoint_clearances(clearances)
        self.map_view.set_leg_clearances(legs)
        self._clearances = (self._clearance_asked, dict(clearances),
                            {(a, b): margin for a, b, margin, *_ in legs},
                            {(a, b) for a, b, _m, *partly in legs if partly})

        # A landing is meant to reach the ground, give or take.
        landings = {wp["id"] for wp in self._mission_points()
                    if MainWindow._lands(wp)}
        clearances = [(i, m) for i, m in clearances if i not in landings
                      or m <= -WaypointTerrainWorker.LAND_UNDER_M]
        bad = [wp_id for wp_id, margin in clearances if margin <= 0.0]
        bad_legs = [(a, b) for a, b, margin, *_ in legs if margin <= 0.0]
        state = (bad, bad_legs)
        if (bad or bad_legs) and state != self._last_terrain_warning:
            parts = []
            if bad:
                worst = min(m for _i, m in clearances if m <= 0.0)
                parts.append("%d waypoint%s at or below the terrain "
                             "(worst %.0f m under)"
                             % (len(bad), "" if len(bad) == 1 else "s",
                                abs(worst)))
            if bad_legs:
                worst = min(m for _a, _b, m, *_ in legs if m <= 0.0)
                parts.append("%d leg%s cross terrain (worst %.0f m under)"
                             % (len(bad_legs), "" if len(bad_legs) == 1 else "s",
                                abs(worst)))
            self.on_command_feedback(" - ".join(parts))
        self._last_terrain_warning = state

    def on_position(self, lat, lon, alt, heading):
        self.horizon.set_altitude(alt)
        # So the ground height can be looked up locally if the aircraft
        # turns out not to know its own. The worker decides how often it
        # is worth actually sampling.
        placed = self._placed = not no_position(lat, lon)
        if placed:
            self.vehicle_terrain_worker.set_position(lat, lon)
        self.horizon.set_heading(heading)
        self.horizon.set_position(lat, lon)
        self._flight_stats.on_position(lat, lon, alt)
        self._last_pos_time = self._note_interval("_pos_interval_ms",
                                                  self._last_pos_time)
        self._record_hud_state()
        if self.view_stack.currentIndex() == 1:
            self._push_fpv_position()
        self._last_alt = alt
        if placed:
            self._last_lat = lat
            self._last_lon = lon
            self._last_fix = {"lat": lat, "lon": lon, "alt": alt,
                              "at": time.time()}
            self._record_agl_history(lat, lon)
        self._push_agl_altitude()
        self.guided_panel.set_last_alt(alt)
        self.telemetry.set_value("altitude", f"{alt:.2f}")
        if placed:
            self.map_view.update_position(lat, lon, heading)
        else:
            self.map_view.update_heading(heading)
        self._last_heading = heading    # for on_ground_track, which is next
        self.map_view.update_terrain_reference(
            self._last_amsl_alt, self._last_groundspeed, self._last_climb
        )

    def _set_flight_timer_running(self, running: bool):
        """Start on arming, back to zero on disarming.

        Starting is guarded on _flight_start, so the 'armed' that arrives
        with every heartbeat restarts nothing - only the transition counts.
        """
        if running:
            if self._flight_start is None:
                # No MAVLink message carries time-since-arming - every
                # timestamp in the protocol is since-boot or epoch - so
                # joining an already-armed aircraft means the real flight
                # is older than anything we can measure. Say so rather
                # than showing a confidently wrong number.
                self._flight_partial = not self._seen_disarmed
                self._flight_start = time.monotonic()
                self._flight_timer.start()
        else:
            self._seen_disarmed = True
            self._flight_start = None
            self._flight_partial = False
            self._flight_timer.stop()
        self._update_flight_time()

    def _update_flight_time(self):
        elapsed = 0 if self._flight_start is None else int(
            time.monotonic() - self._flight_start)
        hours, rem = divmod(elapsed, 3600)
        minutes, seconds = divmod(rem, 60)
        # A trailing + means "at least this long": we connected mid-flight.
        mark = "+" if self._flight_partial else ""
        self.flight_time_label.setText(
            f"GCS Flight Time : {hours:02d}:{minutes:02d}:{seconds:02d}{mark}")
        self.flight_time_label.setToolTip(
            "The aircraft was already armed when this GCS connected, so it "
            "has been flying at least this long - the autopilot doesn't "
            "report when it armed." if self._flight_partial
            else "" if self._last_summary is None
            else "Click to see the summary of the last flight again.")

    def _update_vehicle_state_label(self):
        """Single box: ARMED (red) while armed; otherwise READY TO ARM
        (green) / NOT READY TO ARM (red) from the prearm-check status -
        "ready to arm" only means anything pre-arm, so armed always wins."""
        if self._armed:
            text, color = "ARMED", "#e74c3c"
        elif self._lost_armed:
            # NOT READY TO ARM stood there for an aircraft in the air.
            text, color = "UNKNOWN - WAS ARMED", "#e6a23c"
        elif self._ready_to_arm:
            text, color = "READY TO ARM", "#2ecc71"
        else:
            text, color = "NOT READY TO ARM", "#e74c3c"
        self.vehicle_state_label.setText(text)
        self.vehicle_state_label.setStyleSheet(
            f"background-color: black; color: {color}; font-weight: bold; "
            "padding: 3px 12px; border-radius: 4px;"
        )

    # ---- update checking ------------------------------------------------

    def on_terrain_follow_requested(self, on):
        """The Terrain Follow button, pressed.

        Allowed in the air on purpose. The armed gate stops MavGCS
        talking to a flying aircraft on its own account; it was never
        meant to stop the pilot pressing something, and terrain following
        is exactly the sort of thing wanted while flying.
        """
        link = self._require_link()
        if link:
            link.set_terrain_follow(bool(on))

    def on_qr_requested(self):
        """Show the last known position as a QR code.

        Deliberately the last position MavGCS has, not a live one: the
        moment this is wanted most is after the aircraft is down and the
        link with it. _last_lat is never cleared when a link drops, so
        the fix outlives the telemetry that carried it.
        """
        fix = self._last_fix
        if fix is None:
            # Nothing heard since MavGCS was opened: the one from before.
            fix = read_position(self._position_file)
        if fix is None:
            self._show_link_message(
                "No position yet - nothing to put in a QR code.")
            return
        PositionQrDialog(fix["lat"], fix["lon"], self,
                         when=describe_position(fix)).exec()

    # Often enough to be close to where it is, seldom enough for the disk.
    POSITION_SAVE_S = 5.0

    def keep_position_in(self, path):
        """Keep the last known position in a file, for after a restart.

        Set by main() and nowhere else, so that a test flying at 40 north
        cannot leave a place behind that somebody then goes to look for.
        """
        self._position_file = path

    def _keep_position(self, course_deg, groundspeed):
        if self._last_fix is None:
            return
        self._last_fix["speed"] = groundspeed
        self._last_fix["course"] = course_deg
        if self._armed:
            self._fix_flown = True
        if (self._armed and time.monotonic() - self._position_saved_at
                >= self.POSITION_SAVE_S):
            self._save_position()

    def _save_position(self):
        if (self._position_file is not None and self._last_fix is not None
                and self._fix_flown):
            self._position_saved_at = time.monotonic()
            write_position(self._position_file, self._last_fix)

    def on_video_requested(self):
        """Open the video window, or bring it back if it is already up.

        Kept on self rather than made fresh each time so that a second
        press raises the existing window instead of opening a rival one
        holding the same device - the second would simply fail, and the
        reason would not be obvious.

        Imported here rather than at the top: the video window pulls in
        OpenCV and DirectShow, and a machine where that is broken or
        absent should still get a ground station.
        """
        try:
            if getattr(self, "_video_window", None) is None:
                from video_view import VideoWindow
                # The whole right-hand side, so the picture can be
                # parked over the map or over the panels above it. The
                # left side is deliberately not included: that is where
                # the flight instruments live.
                self._video_window = VideoWindow(
                    float_over=self.right_pane)
            win = self._video_window
            win.show()
            win.raise_()
            win.activateWindow()
        except Exception as exc:
            self.on_command_feedback("Video unavailable: %s" % exc)

    def on_telemetry_settings(self):
        """Edit the requested rates, and push them to a live link at once."""
        dialog = TelemetryRatesDialog(self)
        dialog.set_graphics(self._graphics_adapter)
        # Show what the link has worked out about this aircraft's elevator,
        # so a wrong direction is visible before a flight rather than after.
        dialog.set_elevator_detail(
            self._elevator_unavailable
            or (self.link.elevator_description() if self.link else ""))
        if dialog.exec() != QDialog.Accepted:
            return
        att, pos, full = dialog.save()
        if self.link is not None:
            self.link.set_stream_rates(att, pos, full)
            self._tell_helper("settings_taken")
            self.link.set_elevator_direction(dialog.elev_combo.currentData())
            self.link.set_cog_enabled(dialog.cog_box.isChecked())
        self._push_cog_status()

    def on_check_updates(self, silent: bool = False):
        """Ask GitHub what the latest release is, off the GUI thread.

        `silent` is used by the optional check at startup: it reports only
        when there is something to report, so a launch with no network - or
        no new version - passes without a dialog in the way.
        """
        if getattr(self, "_closing", False):
            return          # the program is ending; nothing to report to
        if getattr(self, "_update_checker", None) is not None:
            return          # one at a time
        self._update_silent = silent
        if not silent:
            self.connection_panel.set_update_state("Checking...", enabled=False)
        self._update_checker = UpdateChecker(APP_VERSION, self)
        self._update_checker.result_ready.connect(self._on_update_result)
        self._update_checker.finished.connect(self._clear_update_checker)
        self._update_checker.start()

    def _prefer_high_performance_gpu(self):
        """Ask for the discrete card, unless it has been switched off.

        On by default. A fresh install asks Windows for the discrete GPU,
        which is where the WebEngine compositor crashes stop appearing,
        and it asks again on every start so the setting cannot drift away
        unnoticed.

        Turning off the checkbox in Settings is the only thing
        that stops it, and that is deliberate. An earlier version treated
        any change made in Windows Settings as a decision to respect,
        which meant a preference removed for an unrelated reason stayed
        removed for good, with nothing on screen to say why the program
        was still on the integrated chip.
        """
        try:
            if load_settings().get(GPU_CHOICE_SETTING) is False:
                return                      # switched off in the dialog
            if gpu_preference.is_high_performance():
                return                      # already right; write nothing
            if not gpu_preference.apply():
                return                      # not Windows, or refused
            if is_frozen():
                self.on_command_feedback(
                    "Graphics: asked Windows to run MavGCS on the "
                    "high-performance GPU. Takes effect next start.")
            else:
                # From source the executable is python.exe, which is shared
                # with everything else Python runs here - so say so.
                self.on_command_feedback(
                    "Graphics: asked Windows to run Python on the "
                    "high-performance GPU - this covers other Python "
                    "programs too. Undo it in Windows Settings > Display "
                    "> Graphics. Takes effect next start.")
        except Exception:
            pass                            # never stop a flight over this

    def _report_graphics_adapter(self):
        """Ask the map which GPU it is on, and say so once."""
        self._adapter_tries += 1
        try:
            self.map_view.dump_graphics_adapter(self._on_graphics_adapter)
        except Exception as exc:
            self._adapter_timer.stop()
            # Said, not swallowed. V2.3.2 failed here on every launch and
            # nothing anywhere recorded it, so the lost graphics-card
            # restart was found by the user rather than by any log.
            try:
                print("GPUADAPTER failed: %r" % (exc,), flush=True)
            except Exception:
                pass

    def _on_graphics_adapter(self, name):
        """The answer, or nothing yet if the page is still coming up."""
        name = (name or "").strip()
        if not name:
            if self._adapter_tries >= 10:     # the page is never coming
                self._adapter_timer.stop()
            return
        self._adapter_timer.stop()
        self._graphics_adapter = name
        try:
            # Frozen and windowed there is no console, and stdout can be
            # None - so this must never be the thing that stops a start.
            print("GPUADAPTER %s" % name, flush=True)
        except Exception:
            pass
        # Say when rasterisation has been moved off the GPU, so a report
        # from an integrated-only machine shows the fix took - and so a
        # dual-GPU machine's line still reads exactly as it always has.
        self.on_command_feedback(
            "Graphics: rendering on %s%s." % (
                name, ", rasterising on the CPU" if CPU_RASTERISATION else ""))
        self._settle_graphics_card(name)

    def _settle_graphics_card(self, name):
        """Get onto the discrete card, or arrange protection without it.

        Windows chooses a program's graphics card when it starts it, and
        reads the preference this app writes only at that moment - so the
        very first launch after a fresh install runs on the integrated
        chip no matter what, and that is exactly the launch the
        compositor fault can reach, because CPU rasterisation is off
        wherever a discrete card exists.

        So: if a discrete card is here, the preference is written, and we
        are demonstrably not on it, restart once and let Windows read the
        note. If that does not work - some machines have an OEM switching
        utility or a policy that overrides it - give up on restarting and
        remember it, so the next launch rasterises on the CPU instead.
        Either way the fault is covered; the restart is only the better
        of the two outcomes.
        """
        if sys.platform != "win32":
            return
        settings = load_settings()
        if settings.get(GPU_RESTART_NOTICE_SETTING) is True:
            # The launch after a restart. Explain it once, whatever came
            # of it, then clear it so it is never said twice.
            save_setting(GPU_RESTART_NOTICE_SETTING, False)
            self.on_command_feedback(
                "Graphics: MavGCS restarted once to change graphics card.")
        if gpu_preference.rendering_on_discrete(name):
            # Where we want to be. Disarm both flags, so that a machine
            # whose driver or hardware changes later gets its one restart
            # again, and so a stale "runs on integrated" cannot keep CPU
            # rasterisation on a card that does not need it.
            for key in (GPU_RESTART_SETTING, GPU_ON_INTEGRATED_SETTING):
                if settings.get(key) is True:
                    save_setting(key, False)
            return
        if gpu_preference.integrated_only():
            return          # nothing to move to; CPU rasterisation has it
        if settings.get(GPU_CHOICE_SETTING) is False:
            return          # the user asked to stay on this card
        if not gpu_preference.is_high_performance():
            return          # no note written yet, so a restart cannot help
        if self.link is not None:
            return          # connected: never pull the link out from under
        if settings.get(GPU_RESTART_SETTING) is True:
            # Restarted once already and still here, so Windows is not
            # going to move this machine. Protect it where it is.
            if settings.get(GPU_ON_INTEGRATED_SETTING) is not True:
                save_setting(GPU_ON_INTEGRATED_SETTING, True)
                self.on_command_feedback(
                    "Graphics: Windows keeps MavGCS on the integrated "
                    "chip. Rasterising on the CPU from the next start, "
                    "which is what stops the map crashing there.")
            return
        save_setting(GPU_RESTART_SETTING, True)
        save_setting(GPU_RESTART_NOTICE_SETTING, True)
        self.on_command_feedback(
            "Graphics: restarting to move onto the discrete card...")
        QTimer.singleShot(1200, self._restart_for_graphics_card)

    def _restart_for_graphics_card(self):
        """Start a fresh copy and close this one.

        Detached, so the new process is not a child that dies with this
        one. Frozen, the program is its own executable and sys.argv[0] is
        that same path, so only the arguments after it are passed on;
        from source the interpreter needs the script named as well.
        """
        try:
            if is_frozen():
                program, arguments = sys.executable, sys.argv[1:]
            else:
                program, arguments = sys.executable, list(sys.argv)
            started = QProcess.startDetached(program, arguments, os.getcwd())
        except Exception:
            started = False
        if not started:
            # Could not relaunch, so this is as good as Windows refusing:
            # take the other route rather than leaving it unprotected.
            save_setting(GPU_RESTART_NOTICE_SETTING, False)
            save_setting(GPU_ON_INTEGRATED_SETTING, True)
            self.on_command_feedback(
                "Graphics: could not restart. Rasterising on the CPU from "
                "the next start instead.")
            return
        self.close()

    def _log_draw_state(self):
        """One line of map state into the watcher's log."""
        try:
            self.map_view.dump_draw_state(self._print_draw_state)
        except Exception as exc:          # never let the probe stop a flight
            print("DRAWSTATE failed: %r" % exc, flush=True)

    @staticmethod
    def _print_draw_state(payload):
        print("DRAWSTATE %s" % payload, flush=True)

    def _clear_update_checker(self):
        self._update_checker = None

    def _on_update_result(self, result):
        # An answer that arrives after closeEvent has run is delivered
        # from the event queue, so a disconnect made during the close
        # cannot recall it. Opening a dialog here would be a top-level
        # window appearing over an empty desktop with the program that
        # owns it gone - and it would keep the process alive.
        if getattr(self, "_closing", False):
            return
        found = bool(result.get("ok") and result.get("newer"))
        if found:
            self.connection_panel.set_update_state(
                f"Update: {result['tag']}", found=True)
        else:
            self.connection_panel.set_update_state("Check for Updates")

        # A startup check stays quiet unless there is genuinely something
        # new - being told "no update" every launch is noise, and being
        # told the network is down is the network's business, not the
        # program's.
        if getattr(self, "_update_silent", False) and not found:
            return
        UpdateDialog(result, APP_VERSION, self).exec()

    def _note_interval(self, attr, previous):
        """Rolling average of how often one message type arrives."""
        now = time.monotonic()
        if previous is not None:
            gap_ms = (now - previous) * 1000.0
            # Ignore a duplicate arrival and anything after a long silence:
            # neither says what the normal rate is.
            if 20.0 < gap_ms < 3000.0:
                current = getattr(self, attr)
                setattr(self, attr, current + (gap_ms - current) * 0.2)
        return now

    # Matches playbackDelayMs() in the 3D page, which takes this value from
    # here rather than working it out again.
    # Cache sizes in MB. Both are remembered between runs; these are
    # only what a fresh install starts with.
    MAP_CACHE_MB_DEFAULT = 500
    TERRAIN_CACHE_MB_DEFAULT = 2048
    SETTING_MAP_CACHE = "map_cache_mb"
    SETTING_TERRAIN_CACHE = "terrain_cache_mb"

    HUD_DELAY_MIN_MS = 150.0
    HUD_DELAY_MAX_MS = 1600.0
    HUD_DELAY_FACTOR = 1.6

    def _playback_delay_ms(self) -> float:
        slowest = max(self._att_interval_ms, self._pos_interval_ms)
        return max(self.HUD_DELAY_MIN_MS,
                   min(self.HUD_DELAY_MAX_MS, slowest * self.HUD_DELAY_FACTOR))

    def _record_hud_state(self):
        """Snapshot what the HUD is showing, with the time it was true."""
        if self._last_att_time is None:
            # No attitude has arrived yet, so the instruments are still at
            # their defaults. Recording that would have the overlay show a
            # level horizon for the length of the playback delay after
            # connecting, while the 3D already showed the real attitude.
            return
        h = self.horizon
        self._hud_history.append({
            "t": time.monotonic(),
            "roll": h.roll, "pitch": h.pitch, "heading": h.heading,
            "airspeed": h.airspeed, "altitude": h.altitude,
            "throttle": h.throttle,
            "lat": h.lat, "lon": h.lon,
        })

    @staticmethod
    def _blend(a, b, u):
        if a is None or b is None:
            return b if b is not None else a
        return a + (b - a) * u

    @staticmethod
    def _blend_angle(a, b, u):
        """Degrees, the short way round, so 359 -> 1 turns 2 not -358."""
        if a is None or b is None:
            return b if b is not None else a
        return a + (((b - a + 540.0) % 360.0) - 180.0) * u

    @staticmethod
    def _blend_rad(a, b, u):
        """The same for radians - roll comes off ATTITUDE over -pi..+pi, so
        rolling through inverted wraps and a plain average would spin the
        horizon the long way round."""
        if a is None or b is None:
            return b if b is not None else a
        return a + (((b - a + 3.0 * math.pi) % (2.0 * math.pi)) - math.pi) * u

    def _hud_state_at(self, when):
        """What the HUD was showing at `when`, from the two snapshots either
        side of it. None if there is nothing to interpolate between."""
        history = self._hud_history
        if len(history) < 2:
            return None
        if when <= history[0]["t"]:
            # Nothing recorded that far back yet - hold the oldest sample,
            # which is what the 3D view does with its own buffer.
            return history[0]
        if when >= history[-1]["t"]:
            return history[-1]
        for i in range(len(history) - 2, -1, -1):
            a, b = history[i], history[i + 1]
            if a["t"] <= when <= b["t"]:
                span = b["t"] - a["t"]
                u = (when - a["t"]) / span if span > 0 else 1.0
                return {
                    "roll": self._blend_rad(a["roll"], b["roll"], u),
                    "pitch": self._blend(a["pitch"], b["pitch"], u),
                    "heading": self._blend_angle(a["heading"], b["heading"], u),
                    "airspeed": self._blend(a["airspeed"], b["airspeed"], u),
                    "altitude": self._blend(a["altitude"], b["altitude"], u),
                    "throttle": self._blend(a["throttle"], b["throttle"], u),
                    "lat": self._blend(a["lat"], b["lat"], u),
                    "lon": self._blend(a["lon"], b["lon"], u),
                }
        return history[-1]

    def _push_fpv_position(self):
        """Hand one position sample to the 3D view.

        Position and attitude are pushed separately, as each arrives, rather
        than being paired up. They come in different MAVLink messages at
        different rates, so pairing them repeated whichever was older and
        made the view step instead of move.
        """
        if self._last_lat is None or self._last_lon is None:
            self.fpv_view.set_status("Waiting for position...")
            return
        self.fpv_view.set_status("")
        # Height above ground, which is what the 3D camera is positioned by.
        # TERRAIN_REPORT's is the real thing; height above home is the
        # fallback, and only differs once the ground itself rises or falls.
        agl = self._last_agl if self._last_agl is not None else self._last_alt
        self.fpv_view.set_position(self._last_lat, self._last_lon,
                                   self._last_amsl_alt, agl)

    def _push_fpv_attitude(self):
        yaw_deg, pitch_deg, roll_deg = self._last_att_deg
        self.fpv_view.set_playback_delay(self._playback_delay_ms())
        self.fpv_view.set_attitude(yaw_deg, pitch_deg, roll_deg)

    def _update_fpv_camera(self):
        """Both channels at once - used when switching into the view, so it
        has something to show before the next telemetry arrives."""
        self._push_fpv_position()
        self._push_fpv_attitude()

    def _push_hud_overlay(self):
        """
        Render the HUD widget transparently and hand it to the FPV view.

        Drawing the very same widget - rather than reimplementing its
        instruments in the 3D page - is what keeps the two views identical;
        there's only ever one HUD to change. It's pushed as an image rather
        than layered as a sibling widget because stacking a normal widget
        over a web view isn't reliable.
        """
        if self.view_stack.currentIndex() != 1:
            return
        size = self.view_stack.size()
        if size.width() <= 0 or size.height() <= 0:
            return
        if self.horizon.size() != size:
            # A QStackedWidget doesn't resize the page it isn't showing, so
            # after the window is resized in FPV mode the HUD is still at its
            # old size - and the image gets stretched to fill the 3D view,
            # distorting every instrument on it. Keep the two in step.
            self.horizon.resize(size)
        # Draw the instruments at the moment the scene below them is
        # showing, not at the newest telemetry. The 3D view plays back
        # slightly in the past so it moves smoothly on a slow link; drawing
        # the HUD live made the lines lead the terrain by that much, which
        # showed up as the horizon levelling before the ground did.
        h = self.horizon
        live = (h.roll, h.pitch, h.heading, h.airspeed, h.altitude, h.lat,
                h.lon, h.throttle)
        delayed = self._hud_state_at(time.monotonic() - self._playback_delay_ms() / 1000.0)
        if delayed is not None:
            h.roll, h.pitch = delayed["roll"], delayed["pitch"]
            h.heading, h.airspeed = delayed["heading"], delayed["airspeed"]
            h.altitude = delayed["altitude"]
            h.throttle = delayed["throttle"]
            h.lat, h.lon = delayed["lat"], delayed["lon"]

        image = QImage(size, QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        self.horizon.overlay_mode = True
        try:
            # DrawChildren only: without excluding DrawWindowBackground the
            # widget's own palette background is painted in too, and the
            # whole overlay comes out opaque grey, hiding the 3D entirely.
            self.horizon.render(image, QPoint(), QRegion(),
                                QWidget.RenderFlag.DrawChildren)
        finally:
            self.horizon.overlay_mode = False
            # The widget is shared with the 2D HUD, which must stay live.
            (h.roll, h.pitch, h.heading, h.airspeed,
             h.altitude, h.lat, h.lon, h.throttle) = live

        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        image.save(buf, "PNG")
        data = bytes(buf.data().toBase64()).decode("ascii")
        self.fpv_view.set_hud_image("data:image/png;base64," + data)

    def _ensure_ion_token(self) -> bool:
        """
        Ask for a Cesium Ion token the first time the 3D view is opened.

        The token is per-user on purpose: shipping one inside the app would
        bill everybody's streaming to a single account, and it would be
        readable straight out of the download anyway.
        """
        if self.fpv_view.has_token:
            return True
        token, ok = QInputDialog.getText(
            self, "Cesium Ion token",
            "The 3D view streams terrain and imagery from Cesium Ion.\n"
            "Create a free account at cesium.com/ion, then paste your\n"
            "access token here:",
        )
        token = (token or "").strip()
        if not ok or not token:
            return False
        save_setting("cesium_ion_token", token)
        self.fpv_view.set_token(token)
        return True

    def on_toggle_view(self):
        showing_fpv = self.view_stack.currentIndex() == 1
        if not showing_fpv and not self._ensure_ion_token():
            return          # no token: stay on the HUD rather than a blank view
        self.view_stack.setCurrentIndex(0 if showing_fpv else 1)
        if showing_fpv:
            self.view_area.release(self.horizon)
        else:
            area = self.view_area
            self.view_area.adopt(
                self.horizon.cell_selector,
                lambda: ArtificialHorizon.cell_selector_rect_for(
                    area.width(), area.height()))
        # Label names the view you'll get, not the one you're on.
        self.view_area.set_label("FPV" if showing_fpv else "HUD")
        if not showing_fpv:
            # Place the camera and HUD straight away. Otherwise the view sits
            # at Cesium's default whole-globe shot until the next ATTITUDE
            # message arrives - which, disconnected, is never.
            self._update_fpv_camera()
            self._push_hud_overlay()

    def on_terrain_fan_ready(self, elevations, range_m, ang_cells, rad_cells):
        self.map_view.update_terrain_fan(elevations, range_m, ang_cells, rad_cells)

    # Beyond about a 30-degree climb the aircraft is not flying a
    # trajectory any more, it is in trouble, and the line would leave the
    # box. And a groundspeed near zero makes the gradient meaningless -
    # sitting still, "where will I be in two kilometres" has no answer.
    AGL_MAX_SLOPE = 0.55
    AGL_MIN_GROUNDSPEED = 3.0

    # More than the longest look-behind the panel ever asks for, so a
    # change of range never finds the history already thrown away.
    AGL_HISTORY_MAX_M = 4000.0
    # Below this the aircraft has not really gone anywhere, and recording
    # it would fill the track with a stack of points at one spot.
    AGL_HISTORY_STEP_M = 2.0

    def _record_agl_history(self, lat, lon):
        """One more point on the flown track, if it has moved far enough."""
        previous = self._agl_last_fix
        if previous is None:
            self._agl_last_fix = (lat, lon)
            return
        step = terrain_provider.TerrainRadarWorker._haversine_m(
            previous[0], previous[1], lat, lon)
        if step < self.AGL_HISTORY_STEP_M:
            return
        self._agl_last_fix = (lat, lon)
        self._agl_flown_m += step
        self._agl_history.append((self._agl_flown_m, self._last_amsl_alt))
        cutoff = self._agl_flown_m - self.AGL_HISTORY_MAX_M
        while self._agl_history and self._agl_history[0][0] < cutoff:
            self._agl_history.popleft()

    def _agl_track(self):
        """The flown track as the panel wants it: astern, oldest first."""
        behind = self._agl_behind_m
        if behind <= 0:
            return []
        now = self._agl_flown_m
        return [[round(now - flown, 1), round(amsl, 1)]
                for flown, amsl in self._agl_history
                if 0 <= now - flown <= behind]

    def _agl_slope(self):
        """Metres of height per metre along the track, or 0 if unknowable."""
        gs = self._last_groundspeed
        if gs is None or gs < self.AGL_MIN_GROUNDSPEED:
            return 0.0
        slope = (self._last_climb or 0.0) / gs
        return max(-self.AGL_MAX_SLOPE, min(self.AGL_MAX_SLOPE, slope))

    def on_terrain_profile_at(self, lat, lon, course):
        """Where the ground that comes next was read from."""
        self._agl_read_at = (lat, lon, course)

    def _agl_moved(self):
        """Metres flown along the slice of ground since it was read."""
        if self._agl_read_at is None or self._last_lat is None:
            return 0.0
        lat, lon, course = self._agl_read_at
        away = terrain_provider.TerrainRadarWorker._haversine_m(
            lat, lon, self._last_lat, self._last_lon)
        if away < 1.0:
            return 0.0
        bearing = MavlinkLink._bearing_deg(
            lat, lon, self._last_lat, self._last_lon)
        return away * math.cos(math.radians(bearing - course))

    def _push_agl_altitude(self):
        """Cheap, and the half of the profile that changes constantly: the
        ground it is drawn against is only re-read when the aircraft has
        actually moved somewhere new."""
        self.map_view.set_agl_altitude(self._last_amsl_alt, self._agl_slope(),
                                       self._agl_track(), self._agl_moved())

    def on_terrain_profile_ready(self, elevations, behind_m, ahead_m):
        """The ground along the track, freshly sampled.

        Sent with the altitude straight after, so the panel has both
        halves the first time it draws rather than waiting for the next
        telemetry frame to arrive and show itself empty in the meantime.
        """
        self._agl_behind_m = behind_m
        self.map_view.update_agl_profile(elevations, behind_m, ahead_m)
        self._push_agl_altitude()

    def on_vfr(self, airspeed, groundspeed, climb, throttle=None):
        # Handed over in m/s as the aircraft sends them; the panel decides
        # whether to show m/s or kph, so that tapping it can convert what
        # is already on screen rather than only what arrives next.
        self.telemetry.set_speed("airspeed", airspeed)
        self.telemetry.set_speed("groundspeed", groundspeed)
        self.telemetry.set_value("vspeed_mps", f"{climb:.2f}")
        self.horizon.set_airspeed(airspeed)
        self.horizon.set_climb(climb)
        self._return_home.set_airspeed(airspeed)
        self._return_home.set_groundspeed(groundspeed)
        if throttle is not None:
            self.horizon.set_throttle(throttle)
        self._last_groundspeed = groundspeed
        self._push_eta()
        self._last_climb = climb
        self._flight_stats.on_vfr(airspeed, groundspeed, climb, throttle)

    def on_wind(self, direction, speed):
        if not (math.isfinite(direction) and math.isfinite(speed)):
            # The aircraft says that it does not know: as before the first.
            self.horizon.set_wind(None, None)
            self.map_view.forget_wind()
            self._return_home.set_wind(None, None)
            self.telemetry.set_value("wind_dir_deg", "--")
            self.telemetry.set_value("wind_speed_mps", "--")
            return
        self.horizon.set_wind(direction, speed)
        self.map_view.set_wind(direction, speed)
        self._flight_stats.on_wind(speed)
        self._return_home.set_wind(direction, speed)
        # direction from atan2-based math (WIND_COV path) can come out
        # negative before wrapping - the HUD widget wraps it internally
        # (self.wind_dir = direction_deg % 360), but this text field was
        # displaying the raw unwrapped value, hence e.g. -21.27 here vs
        # 339 (its wrapped equivalent) on the HUD.
        direction_wrapped = direction % 360
        self.telemetry.set_value("wind_dir_deg", f"{direction_wrapped:.2f}")
        self.telemetry.set_value("wind_speed_mps", f"{speed * 3.6:.2f}")

    def _require_link(self):
        """Returns self.link if connected, else shows feedback and
        returns None. Every handler that sends a command through
        self.link needs this now, since self.link starts as None until
        the user clicks Connect (see 'no auto-connect' above)."""
        if self.link is None:
            self.command_label.setText("Not connected - click Connect first")
            return None
        if not self.link.heard():
            # Nobody to send it to: see MavlinkLink._run_link.
            self.command_label.setText("Not connected - no aircraft heard yet")
            return None
        return self.link

    # On the slowest link the GUIDED a fly-to brings is heard by then: an
    # aircraft still heard in another mode has not taken it. One not heard
    # at all may well have.
    FLY_TO_TAKEN_S = 12.0

    def on_mode_requested(self, mode_name):
        link = self._require_link()
        if link:
            if mode_name != "GUIDED":
                self._fly_to_at = None      # over: GUIDED after this is new
            link.set_mode(mode_name)

    def on_abort_landing(self):
        """Break off an AUTOLAND approach.

        No confirmation dialog, for the same reason the mode buttons have
        none: this is wanted in a hurry and with one hand.
        """
        link = self._require_link()
        if link:
            link.abort_landing()

    def on_landing_held_back(self):
        self.on_command_feedback(
            "Landing just aborted - press AUTOLAND again to land")

    def on_calibration_requested(self):
        link = self._require_link()
        if link:
            link.preflight_calibration()

    def on_speed_requested(self, speed_mps):
        link = self._require_link()
        if link:
            link.change_speed(speed_mps)

    def on_altitude_requested(self, alt_relative_m):
        link = self._require_link()
        if link:
            link.change_altitude(alt_relative_m, current_alt_relative_m=self._last_alt)

    def on_loiter_radius_requested(self, radius_m):
        link = self._require_link()
        if link:
            link.change_loiter_radius(radius_m)

    def on_status(self, status_dict):
        for key, value in status_dict.items():
            self.telemetry.set_value(key, value)
        if "mode" in status_dict and "armed" in status_dict:
            self._tell_helper("on_vehicle", status_dict["mode"],
                              status_dict["armed"] == "YES")
        self._tell_helper("on_status", status_dict)
        # The EKF and vibration colours already exist for the HUD flags;
        # the systems strip takes the same readings so a raised variance
        # or a shaking airframe shows there too.
        if "ekf_color" in status_dict:
            self.sensor_panel.set_ekf(status_dict["ekf_color"])
        if "vibe_color" in status_dict:
            self.sensor_panel.set_vibe(status_dict["vibe_color"])
        if "battery_remaining" in status_dict:
            # Already formatted for the telemetry row, and already '--'
            # where the autopilot is not reporting it, so it is carried
            # through as it stands rather than parsed and reformatted.
            self._battery_pct = status_dict["battery_remaining"]
        self._flight_stats.on_status(status_dict)
        if "mode" in status_dict:
            if status_dict["mode"] != "GUIDED":
                if (self._fly_to_at is not None and time.monotonic()
                        - self._fly_to_at > self.FLY_TO_TAKEN_S):
                    self._fly_to_at = None
            elif self._mode not in (None, "GUIDED"):
                # Into GUIDED by a fly-to it goes to the pin. By the button
                # or the transmitter it circles where it is, and the pin of
                # the last fly-to went on claiming to be its target.
                if self._fly_to_at is None:
                    self.map_view.clear_flown_target()
                self._fly_to_at = None
            self.mode_panel.set_active_mode(status_dict["mode"])
            self._mode = status_dict["mode"]
            self._return_home.set_mode(self._mode)
            if self._mode == "MANUAL":
                # The one mode in which ArduPlane says nothing of a target:
                # the distance and the line of the mode before stood still.
                self.telemetry.set_value("wp_dist", "--")
                self.map_view.set_nav_target(0.0, 0.0)
                self._wp_dist = self._wp_bearing = None
            self._push_eta()
            self._mark_active_waypoint()
            self._set_act_ready(self._mode == "AUTO")
        if "armed" in status_dict:
            armed = status_dict["armed"] == "YES"
            self._armed = armed
            self._beats_untold += 1
            self._lost_armed = False
            self.arm_panel.set_armed_state(armed)
            self._update_vehicle_state_label()
            self._set_flight_timer_running(armed)
            if armed:
                self.arm_panel.set_prearm_reason("")
                if not self._flight_stats.running:
                    if (self._last_summary is not None and
                            self._flight_stats is self._last_summary[0]):
                        # Its summary is still open, for its track to be
                        # saved from, or can be opened again: the new flight
                        # gets a record of its own.
                        self._fresh_flight_stats()
                    # Same test the flight timer uses: if this link never saw
                    # the vehicle disarmed, we joined a flight already under
                    # way and the figures cover only part of it.
                    self._flight_stats.start(partial=not self._seen_disarmed)
                    self._flight_homes = (
                        [] if self._home_pos is None
                        else [(float("-inf"), self._home_pos, None)])
            elif self._flight_stats.running:
                self._finish_flight()
        if "ekf_color" in status_dict:
            self.horizon.set_ekf_status(status_dict["ekf_color"])
        if "vibe_color" in status_dict:
            self.horizon.set_vibe_status(status_dict["vibe_color"])
        if "battery_voltage" in status_dict:
            # "--" when the autopilot doesn't report voltage; the HUD already
            # renders None as "-- V".
            raw_voltage = status_dict["battery_voltage"]
            try:
                self.horizon.set_battery_voltage(float(raw_voltage))
            except ValueError:
                self.horizon.set_battery_voltage(None)
        if "amsl_alt" in status_dict:
            # Drawn with the position that comes with it: _push_agl_altitude.
            self._last_amsl_alt = float(status_dict["amsl_alt"])
        if "agl" in status_dict:
            try:
                self._last_agl = float(status_dict["agl"])
            except (TypeError, ValueError):
                pass
        if "ready_to_arm" in status_dict:
            self._ready_to_arm = status_dict["ready_to_arm"] == "YES"
            if self._ready_to_arm:
                # Whatever it was complaining about has cleared.
                self.arm_panel.set_prearm_reason("")
            self._update_vehicle_state_label()

    LINK_STATUS_STYLE = "font-weight: bold; font-size: 15px; color: {};"

    def _set_link_status(self, connected: bool, detail: str = ""):
        """The link indicator: just CONNECTED or DISCONNECTED, large enough
        to read at a glance, which across a field is the only part that
        matters.

        The specifics - sysid/compid, "waiting for heartbeat", or why a
        connection failed - go into the tooltip rather than being thrown
        away. That text is exactly what you need when a link will not come
        up at all, so it stays reachable.
        """
        self.status_label.setText("CONNECTED" if connected else "DISCONNECTED")
        self.status_label.setStyleSheet(
            self.LINK_STATUS_STYLE.format("lightgreen" if connected else "orange")
        )
        self.status_label.setToolTip(detail)

    def on_connection_status(self, connected, message):
        # Losing the aircraft while in the hidden view puts you back on the
        # HUD, where the arm state and the messages are. Only on the
        # transition: a disconnected link repeats this, and being thrown
        # out over and over while poking about on the bench would be
        # worse than staying.
        # On the transition only: a link that is down repeats this
        # status, and "waiting for heartbeat" arrives before ever being
        # connected, neither of which should clear anything.
        if self._was_connected and not connected:
            self._on_link_gone()
        if connected and not self._was_connected:
            # A new vehicle, so whatever was read from the last one is not
            # this one's. Nothing is read from this one either until it is
            # asked for - the list is a minute of radio on some links, and
            # that is not a cost to impose on every connection.
            self._forget_parameters()
            self.horizon.set_battery_state(0)
        self._was_connected = connected
        self._set_link_status(connected, message)
        # Once the aircraft has been heard, Connect becomes Add Link - and
        # stays so through a dropout, so a link added to recover from one
        # joins the others instead of replacing them. A first connection
        # that never came up has nothing to add to.
        if connected:
            self.connection_panel.set_connected(True)
        elif message.lower().startswith("connection failed"):
            self.connection_panel.set_connected(False)
        # A failure reason is worth more than a tooltip - it is the thing
        # you need when nothing will connect, so put it on the line below,
        # where command feedback already appears.
        if not connected and message.lower().startswith("connection failed"):
            self._show_link_message(message)
        elif not connected and message.startswith("Waiting for heartbeat"):
            # Half a minute of DISCONNECTED and nothing else.
            self._show_link_message(
                "Waiting to hear the aircraft - up to 30 seconds")
        elif connected:
            # Once connected, the last attempt's complaint is history, and
            # it reads as a live problem sitting under a green CONNECTED.
            self._clear_link_message()

    def _show_link_message(self, text: str):
        """Put a connection problem on the feedback line, and remember that
        we were the ones who wrote it."""
        self.command_label.setText(text)
        self._link_message_shown = True

    def _clear_link_message(self):
        """Remove a connection problem, but never anything else.

        Tracked with a flag rather than by matching the text: there is more
        than one such message ("Connection failed: ..." from the link,
        "Can't connect: ..." from the panel's own validation), and matching
        one prefix meant the other stayed on screen under a green
        CONNECTED. A flag cannot be forgotten when a third message is added.
        """
        if self._link_message_shown:
            self.command_label.setText("")
            self._link_message_shown = False

    def on_command_feedback(self, message):
        if message.startswith("ACK:"):
            self.ack_label.setText(message)
        else:
            if message.startswith("Requested speed change"):
                # Said before it is sent. An answer to the one before it
                # would stand there as the answer to this.
                self.ack_label.setText("")
            self.command_label.setText(message)
            # Whatever was there is now overwritten by real feedback, so
            # it is no longer ours to clear.
            self._link_message_shown = False
        self._tell_helper("hear", message)

    # ---- the AI Helper (see ai_helper.py) ---------------------------------

    def _tell_helper(self, what, *args):
        """Pass on to the helper what has just happened here.

        It only looks on, so a fault in it must not reach anything else. It
        is not hidden either: its window says so.
        """
        try:
            return getattr(self._helper, what)(*args)
        except Exception as exc:
            if not self._helper.fault:
                traceback.print_exc()
            self._helper.fault = "%s: %s" % (type(exc).__name__, exc)
            return None

    def _on_helper_contacts(self, contacts):
        self._tell_helper("on_contacts", contacts)

    def _on_helper_attitude(self, *_reading):
        self._tell_helper("on_screen_message", "attitude")

    def _on_helper_position(self, lat, lon, alt_relative, *_reading):
        self._tell_helper("on_screen_message", "position")
        self._tell_helper("on_fix", lat, lon)
        self._tell_helper("on_reading", "height", alt_relative)

    def _on_helper_speed(self, _airspeed, groundspeed, *_reading):
        self._tell_helper("on_reading", "speed", groundspeed)

    def _on_helper_text(self, text, severity):
        self._tell_helper("on_text", text, severity)

    def _on_helper_power(self, amps, consumed_mah):
        self._tell_helper("on_power", amps, consumed_mah)

    def _on_helper_battery(self, state):
        self._tell_helper("on_called", state)

    def _on_helper_wind(self, _direction, speed):
        self._tell_helper("on_wind", speed)

    def _on_helper_gps(self, fix_type, sats, hdop):
        self._tell_helper("on_gps", fix_type, sats, hdop)

    def _on_helper_sensors(self, present, enabled, health):
        self._tell_helper("on_sensors", present, enabled, health)

    def _on_helper_setting(self, name, value):
        self._tell_helper("on_setting", name, value)

    def _on_helper_target(self, bearing_deg, distance_m):
        self._tell_helper("on_target", bearing_deg, distance_m)

    def _on_helper_altitude(self, accepted):
        self._tell_helper("on_altitude_answer", accepted)

    def on_helper_requested(self):
        """The AI Helper button."""
        if self._helper_window is None:
            self._helper_window = HelperWindow(
                self._helper, self._helper_look, self,
                Claude(load_settings, save_setting), self._voice, NumberBox)
            self._helper_window.screen_data_requested.connect(
                self.on_helper_screen_data)
        window = self._helper_window
        window.show()
        window.raise_()
        window.activateWindow()

    def _helper_look(self):
        """What the helper's window asks for each time it is drawn."""
        fix = self._last_fix
        fresh = (self.link is not None and self._placed and fix is not None
                 and abs(time.time() - fix["at"]) < 5.0)
        lat, lon = (fix["lat"], fix["lon"]) if fresh else (None, None)
        near = (lat, lon) if fresh else (self._last_lat, self._last_lon)
        return {
            "connected": self.link is not None,
            "heard_ago": self.link.heard_ago() if self.link else None,
            "rates": TelemetryRatesDialog.current(),
            "adsb": self.adsb_worker.state(
                near[0] or 0.0, near[1] or 0.0, HelperWindow.NEAR_KM),
            "lat": lat, "lon": lon,
            "amsl": self._last_amsl_alt if fresh else None,
            "last": (self._last_lat, self._last_lon),
            "check": self._helper_check,
        }

    def _helper_check(self):
        """What "Ready to fly?" in the AI Helper needs from here. Only read:
        nothing is sent for it, and nothing here is changed."""
        link, sent = self.link, self._sent_mission
        moved = changed = 0
        for wp in sent:
            place, key = (wp["lat"], wp["lon"]), wp["id"]
            cmd = wp.get("cmd", "WAYPOINT")
            elsewhere = wp.get("aboard_at", place) != place
            moved += elsewhere
            changed += (elsewhere
                        or self._aboard_cmds.get(key, cmd) != cmd
                        or self._aboard_alts.get(key, wp["alt"]) != wp["alt"])
        ids = {wp["id"] for wp in sent}
        state = link.read_fence_state() if link else None
        if self._pending_fence or self._fence_again:
            state = "waiting"
        elif self._fence_lost and state == "off" and link.fence_gone:
            state = "gone"
        outside, legs = (([], []) if state in ("off", "gone")
                         else self._last_fence_warning)
        # A landing is meant to go down to the ground.
        air = [wp["id"] for wp in sent
               if wp.get("cmd") not in ("LAND", "VTOL_LAND")]
        ways = [(a["id"], b["id"]) for a, b in zip(sent, sent[1:])
                if a["id"] in air and b["id"] in air]
        asked, points, along, partly = self._clearances
        if asked != self._clearance_asked:
            points, along = {}, {}      # of before the last change
        margins = [points[i] for i in air if i in points] + [
            along[way] for way in ways if way in along]
        fix = self._last_fix
        placed = (self._placed and fix is not None
                  and abs(time.time() - fix["at"]) < 5.0)
        zones = None if self._read_fence is None or self._fence_lost else [
            z for z in self._read_fence if z[0] != "return"]
        return {
            "armed": self._armed,
            # Its height goes with the link, the place stays for the KMZ.
            "home": None if self._home_alt_amsl is None else self._home_pos,
            "drawn": len(self._waypoint_queue), "sent": len(sent),
            # What the aircraft says it has, and what it was sent.
            "aboard": link.mission_total if link else None,
            "items": sum(len(self._to_send(wp)) for wp in sent),
            "unconfirmed": self._mission_unconfirmed,
            "other_link": self._mission_link is None
            or self._mission_link() is not link,
            "moved": moved, "changed": changed,
            "outside": len(ids.intersection(outside)),
            "legs_outside": sum(ids.issuperset(way) for way in legs),
            "lowest": min(margins) if margins else None,
            "ground_known": len(margins) == len(air) + len(ways)
            and not partly.intersection(ways),
            "fence": state, "fence_known": bool(self._fence_points),
            "shapes": None if zones is None else len(zones),
            "in_fence": point_in_fence(fix["lat"], fix["lon"],
                                       self._fence_points)
            if placed and self._fence_points else None,
        }

    def _in_the_air(self, height, speed):
        """Whether the aircraft flies, for the helper's figures. After a
        failsafe its heartbeats say CRITICAL, in the air and on the ground:
        connected only then, on_flying never hears that it flies. So by its
        height and speed. The estimate on the map goes on as it was."""
        way = self._return_home
        if way.flying or not self._armed or self._beats_untold < 2:
            self._seems_in_air = False
            return way.flying
        fast = max(speed or 0.0, way.airspeed_mps or 0.0)
        if height is not None:
            # Off a hill it flies below where it took off as well.
            if height > 10.0 and fast > 5.0 or (speed or 0.0) > 8.0:
                self._seems_in_air = True
            elif height < 5.0 and (speed or 0.0) < 2.0:
                self._seems_in_air = False
        return self._seems_in_air

    def _helper_facts(self):
        """What the weather and battery windows go by. The way home is the
        estimate on the map (ReturnHomeEstimator): read here, not changed."""
        way = self._return_home
        now = time.monotonic()

        def fresh(name):
            last = self._helper.flight.reading(name)
            return None if last is None or now - last[1] > 15.0 else last[0]
        fix = self._last_fix
        at = ((fix["lat"], fix["lon"]) if self._placed and fix is not None
              and abs(time.time() - fix["at"]) < 10.0 else None)
        height = fresh("height")
        flying = self._in_the_air(height, fresh("speed"))
        aboard = bool(self._sent_mission) and (
            flying or not self._waypoint_queue)
        mission = self._sent_mission if aboard else self._waypoint_queue

        def as_aboard(wp):
            cmd = wp.get("cmd", "WAYPOINT")
            return self._aboard_cmds.get(wp["id"], cmd) if aboard else cmd

        def point(number, wp):
            """As the aircraft has it: one dragged or made another kind since
            is not sent. And what an item that was read says of how long it
            circles there."""
            read, cmd = wp.get("read"), as_aboard(wp)
            return wp.get("aboard_at", (wp["lat"], wp["lon"])) + (
                cmd, wp.get("seq", number),
                read["raw"][2] if read and read["cmd"] == cmd else ())
        return {
            "heard_ago": self.link.heard_ago() if self.link else None,
            "flying": flying, "airspeed": way.airspeed_mps,
            "mode": self._mode, "target": (
                None if None in (self._wp_bearing, self._wp_dist)
                else (self._wp_bearing, self._wp_dist)),
            "capacity": way.capacity_mah, "low_mah": way.reserve_mah,
            "used": way.consumed_mah, "amps": way.average_amps(),
            "dist": way.dist_home_m, "home_bearing": way.home_bearing_deg,
            "near": (way.dist_home_m is not None
                     and way.dist_home_m < way.MIN_DISTANCE_M),
            "too_windy": way.too_windy_for(way.home_bearing_deg),
            "need": way.needed_mah(), "home_speed": way.groundspeed_home(),
            "wind_from": way.wind_from_deg, "wind": way.wind_speed_mps,
            "height": height, "volts": fresh("volts"),
            "at": at, "home": self._home_pos, "seq": self._mission_seq,
            "takeoff": self._home_alt_amsl,
            "kind": "plane" if aboard else "drawn",
            "points": [point(i + 1, wp) for i, wp in enumerate(mission)],
            "moved": any(wp.get("aboard_at", (wp["lat"], wp["lon"]))
                         != (wp["lat"], wp["lon"])
                         or as_aboard(wp) != wp.get("cmd", "WAYPOINT")
                         for wp in mission),
            "more": any(wp.get("before") or wp.get("after")
                        for wp in mission),
            "jumps": [item["seq"] for wp in mission for item in
                      list(wp.get("before", ())) + list(wp.get("after", ()))
                      if repeats(item)],
            "over": self.link is not None and self.link.mission_over,
            "restarts": self.link.restarts if self.link else 0,
            "simulated": self.link is not None and self.link.simulated(),
        }

    def _helper_second(self):
        """Once a second, for those two windows. Settings are only read, and
        only while one of them is open or warnings are to be said."""
        wanted = self._tell_helper("on_facts", self._helper_facts)
        if wanted is None:
            return
        names, warning = wanted
        if names:
            self.link.ask_settings(names)
        if warning:
            self._voice.say(warning)

    def on_helper_screen_data(self, reduced):
        """Reduce screen data, or Back to normal, pressed in its window."""
        if self.link is None:
            return
        self._tell_helper("ask_screen_data", reduced,
                          TelemetryRatesDialog.current())
        self._ask_screen_data()

    def _ask_screen_data(self):
        """How often the aircraft is to send its attitude and position: the
        one thing that ever goes out for the helper."""
        hz = ScreenData.REDUCED_HZ
        self.link.ask_screen_data(
            *((hz, hz, False) if self._helper.screen.reduced
              else TelemetryRatesDialog.current()))

    def on_arm_requested(self, arm, force):
        link = self._require_link()
        if not link:
            return
        # Only ever called for ARM now - DISARM goes through the
        # press-and-hold mechanism (see on_force_disarm) instead.
        if force:
            reply = QMessageBox.question(
                self,
                "Force ARM",
                "Force ARM bypasses ArduPilot's pre-arm safety checks "
                "(e.g. GPS lock, RC failsafe).\n\n"
                "Are you sure?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
        link.send_arm(arm, force)

    def on_force_disarm(self):
        link = self._require_link()
        if not link:
            return
        # No confirmation dialog here on purpose - the hold on
        # the DISARM button already served as the deliberate confirmation.
        link.send_arm(False, force=True)

    def on_fly_to_here(self, lat, lon):
        link = self._require_link()
        if not link:
            self.map_view.clear_target()
            return

        alt, ok = ask_number(
            self,
            "Fly to Here",
            f"Target: {lat:.6f}, {lon:.6f}\n\nRelative altitude (m):",
            value=self._last_alt if self._last_alt else 30.0,
            minValue=0.0, maxValue=1000.0, decimals=0,
        )
        if not ok:
            self.map_view.clear_target()
            return

        # Switching back to single-click fly-to mode - clear any
        # leftover multi-waypoint markers/queue from before, so the map
        # doesn't stay cluttered with an old route. Harmless no-op if
        # there weren't any. Not before the OK: Cancel left nothing of a
        # mission that had only been drawn.
        self.on_clear_waypoints()
        self._fly_to(link, lat, lon, alt)

    def _fly_to(self, link, lat, lon, alt):
        """To the pin on the map."""
        self.map_view.mark_target_flown()
        self._fly_to_at = time.monotonic()
        link.fly_to(lat, lon, alt)

    def on_fly_to_latlon(self):
        """The FLY TO LAT / LON button: same command as clicking the map,
        but for a coordinate you have been given rather than one you can see.
        Deliberately leaves any planned waypoints alone - typing a coordinate
        shouldn't silently wipe a mission you have drawn."""
        link = self._require_link()
        if not link:
            return
        dialog = FlyToDialog(self._last_alt if self._last_alt else 30.0, self)
        if dialog.exec() != QDialog.Accepted:
            return
        lat, lon, alt = dialog.values()
        self.map_view.show_target(lat, lon)
        self._fly_to(link, lat, lon, alt)

    # How long before a disarm is noticed it may have happened, and how near
    # the aircraft a home is that was set by it.
    HOME_AFTER_LANDING_S = 10.0
    HOME_AFTER_LANDING_M = 50.0

    def _home_of_flight(self):
        """Home as it was in the flight, for its saved track.

        ArduPlane moves home to where it stands as soon as it is disarmed,
        and may say so before the heartbeat that says it is disarmed: Home
        in the track was then the landing place, 700 m from the take-off.
        """
        now = time.monotonic()
        for when, home, aircraft in reversed(self._flight_homes):
            if (aircraft is not None and aircraft[0] is not None
                    and now - when <= self.HOME_AFTER_LANDING_S
                    and terrain_provider.TerrainRadarWorker._haversine_m(
                        *home, *aircraft) <= self.HOME_AFTER_LANDING_M):
                continue
            return home
        return self._home_pos

    def _finish_flight(self):
        """Close the flight off and show its report.

        Nothing is shown for a brief arm/disarm that never left the ground -
        a bench test is not a flight, and a dialog for one would be noise.
        """
        self._flight_stats.finish()
        earlier = self._flight_stats.mergeable_earlier(self._suspended_flights)
        # Judged on the whole flight, not just the piece we were connected
        # for. Reconnecting on short final and landing twenty seconds later
        # would otherwise throw away the quarter of an hour before it.
        whole = (self._flight_stats.merged_with(earlier) if earlier
                 else self._flight_stats)
        if not whole.worth_reporting():
            # An arm/disarm that never left the ground is not a flight, and
            # is not the continuation of one either. Any suspended segments
            # are left alone: a bench test between sorties should not
            # silently discard them.
            return
        # Offered once. Keeping them would let them resurface against an
        # unrelated flight later in the session. Before the summary rather
        # than after it: a flight begun while it is open may have been cut
        # short by the link, and that part is not this flight's to forget.
        self._suspended_flights = []
        self._last_summary = (self._flight_stats, earlier,
                              self._home_of_flight())
        self.flight_time_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_flight_time()
        self._open_summary()

    def _open_summary(self):
        """The report of the last flight, in a window beside this one.

        It used to hold everything else until it was closed: RTL and ARM did
        nothing, with the next aircraft already waiting to go.
        """
        stats, earlier, home = self._last_summary
        window = FlightSummaryDialog(stats, earlier, self, home=home)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._summary_window = window
        window.finished.connect(partial(self._summary_closed, window))
        window.show()

    def _summary_closed(self, window, _result=0):
        if self._summary_window is window:
            self._summary_window = None

    def _on_flight_time_click(self, _event):
        """The flight time, clicked: the summary of the last flight again."""
        if self._summary_window is not None:
            self._summary_window.raise_()
            self._summary_window.activateWindow()
        elif self._last_summary is not None:
            self._open_summary()

    def _fresh_flight_stats(self):
        self._flight_stats = FlightStats()
        self._flight_stats.trim_throttle = self._trim_throttle

    def on_status_text(self, text, severity):
        """Surface the reason the vehicle won't arm.

        NOT READY TO ARM says only that it is refusing, not why. ArduPilot
        does say why - "PreArm: GPS horiz error 1.85m" - but only as one
        line in a scrolling log that has usually moved on by the time you
        look. It costs nothing to keep the latest one in view, and it turns
        a dead-end indicator into something you can act on.
        """
        if self._armed:
            # Pre-arm advice is meaningless once it is flying, and stale
            # text on a panel you glance at is worse than none.
            return
        stripped = (text or "").strip()
        # ArduPilot uses "PreArm:" for checks that block arming and "Arm:"
        # for a rejected arming attempt. Both answer the same question.
        if stripped.startswith("PreArm:") or stripped.startswith("Arm:"):
            self.arm_panel.set_prearm_reason(stripped)

    def on_fence_requested(self, points):
        """Corners drawn on the map, on their way to the aircraft.

        Held until the vehicle acknowledges: only then is the shape drawn
        as a real fence, so what is on screen and what is on the aircraft
        cannot drift apart.
        """
        link = self._require_link()
        if not link:
            return
        # Only if it was started. Refused - another upload still going -
        # these corners are not on their way, and held here they were drawn
        # as the armed fence when the other one was accepted.
        again, self._fence_again = self._fence_again, None
        if link.upload_fence(points):
            self._pending_fence = list(points)
            self._fence_clicked = False
        else:
            self._fence_again = again

    def on_fence_on_again(self):
        """Done, with nothing drawn: the fence on the map, stored on the
        aircraft and off, is to go on again (the user's wish, 2026-12-28).

        The map has it from before. Meanwhile it can have been changed from
        another ground station, or this can be another aircraft, and what was
        switched on then was a fence nobody had looked at. So it is read
        first, and goes on only if it is the one on the map.
        """
        link = self._require_link()
        if not link or not self._read_fence or self._fence_again in (
                "asked", "sent"):
            return
        if (link.read_fence_state() == "off"
                and link.check_fence(self._read_fence)):
            self._fence_again = "asked"
        self._show_read_fence_state()

    def on_fence_checked(self, fence, why):
        """The fence aboard, read for on_fence_on_again."""
        if self._fence_again != "asked" or not self.link:
            return                  # cleared, or on already, meanwhile
        self._fence_again = None
        if fence is None:
            self.on_command_feedback(
                "The geofence was NOT switched on (%s). Press Done again."
                % why)
        elif self.link.same_fence(fence, self._read_fence):
            self._fence_again = "sent"
            self.link.fence_on_again()
        else:
            self._read_fence = fence
            self.map_view.show_read_fence(fence)
            self.on_command_feedback(
                "The aircraft has another geofence than the map showed. It is "
                "on the map now, and NOT switched on - press Done for that."
                if fence else
                "The aircraft has no fence points any more - there is nothing "
                "to switch on. Draw the geofence again.")
        self._show_read_fence_state()

    def on_fence_on_unanswered(self):
        """Whether it is on, nobody knows: it is being asked."""
        if (self._read_fence is None and self._fence_points
                and not (self._pending_fence or self._fence_was_on)):
            # The one just drawn and accepted: stored there, as after Read.
            self._fence_as_stored()
            self._fence_again = "sent"
        if self._fence_again == "sent" and self.link:
            self._fence_again = "unsure"
            self.link.hear_fence_afresh()
            self._show_read_fence_state()

    def _fence_as_stored(self):
        """The fence sent from here, shown as one that was read."""
        self._read_fence = [("in", self._fence_points, 0.0)]
        self.map_view.show_read_fence(self._read_fence)

    def _drop_fence_again(self):
        """This link is closed: no answer comes any more."""
        if self._fence_again:
            self._fence_again = None
            self._show_read_fence_state(known=False)

    def on_fence_cleared(self):
        """Clear, clicked: the aircraft is to switch its fence off. The
        points stay there, so it stays on the map, and is shown as off once
        the aircraft says so. Anything else is off the map."""
        stays = []
        if not (self._pending_fence or self._fence_lost):
            # One on its way has begun with the aircraft forgetting this.
            stays = self._read_fence or (
                [("in", self._fence_points, 0.0)] if self._fence_points
                else [])
        link = self._fence_off_the_map()
        if link:
            if link.cancel_fence_upload():
                stays = []
            self._fence_clicked = True
            link.clear_fence(points=False)
        if link and stays:
            self._read_fence = stays
            self.map_view.show_read_fence(stays)
            self._show_read_fence_state()
        else:
            self.map_view.take_fence_off()

    def on_fence_erased(self):
        """Clear, held: the aircraft is to forget its points as well."""
        self._fence_clicked = False
        link = self._fence_off_the_map()
        if link:
            # One still on its way as well, or it is accepted a moment later
            # and switched on with nothing drawn to show for it.
            link.cancel_fence_upload()
            link.clear_fence()

    def _fence_off_the_map(self):
        """Nothing is held as a fence any more. The link, or None."""
        self._fence_again = None
        self._fence_was_on = self._fence_lost = False
        self._pending_fence = []
        self._fence_points = []
        self._read_fence = None
        self._recheck_fence_containment()
        return self._require_link()

    def on_fence_uploaded(self):
        """Accepted by the vehicle: enable it, and draw it as real."""
        if not self._pending_fence:
            # Cleared while this answer was on its way here.
            return
        link = self._require_link()
        if link:
            link.set_fence_enabled(True)
        if self._pending_fence:
            self.map_view.set_fence_accepted(self._pending_fence)
            self._read_fence = None
            self._fence_was_on = self._fence_lost = False
            self._fence_points = self._pending_fence
            self._pending_fence = []
            self._recheck_fence_containment()

    def on_fence_failed(self, reason):
        """The fence never reached the aircraft.

        The map is told as well as the message log: the shape is what the
        pilot is looking at while wondering whether it worked, and a fence
        that was never sent has to look nothing like one that was.
        """
        self._pending_fence = []
        self._fence_points = []
        self._fence_was_on = self._fence_lost = False
        if (self._read_fence and self.link
                and self.link.fence_state() == "off"):
            # It is the drawing that failed, not this one.
            self._read_fence = None
            self.map_view.take_fence_off()
        # The one that was read is gone, or whether it is has not been heard:
        # an upload begins with the aircraft forgetting it.
        self._read_fence = None
        self._recheck_fence_containment()
        self.map_view.set_fence_failed(
            reason, bool(self.link and self.link.fence_wiped),
            bool(self.link and self.link.fence_unsure))

    def on_fence_enabled(self, enabled):
        """What the aircraft says its fence is doing.

        The only word on this that is worth anything. A PARAM_SET draws
        no acknowledgement, so until this arrives the fence has only been
        asked for - which is why the map draws it differently until the
        aircraft agrees.
        """
        if not enabled and (self._fence_again == "asked" or (
                self._fence_again == "sent" and self.link
                and self.link.fence_on_awaited())):
            # From before Done. The answer to that comes yet, or
            # on_fence_on_unanswered.
            return
        self._fence_again = None
        said = "Aircraft confirms geofence %s" % ("ON" if enabled else "OFF")
        gone = bool(self.link and self.link.fence_gone)
        if enabled and gone:
            said = "FENCE_ENABLE is 1, but the aircraft has no geofence"
        if not enabled:
            clicked, self._fence_clicked = self._fence_clicked, False
            if self.link and self.link.fence_state() in ("on", "reported"):
                # Switched on beside FENCE_ENABLE, which was 0 already.
                said = ("FENCE_ENABLE is 0, but the aircraft says a fence is "
                        "still ON")
                if clicked:
                    said += " - hold Clear to delete the fence points"
            elif clicked and self._read_fence:
                said += " - its points are still on the aircraft"
        self.on_command_feedback(said)
        if (not enabled and self._fence_was_on and self._read_fence is None
                and self._fence_points and not self._pending_fence):
            # It was on, and was switched off from elsewhere: stored there
            # and off, as after Clear, and shown as after Clear.
            self._fence_as_stored()
        # Said to be on after a new Connect, before it is known that there is
        # none any more: then it has to be said again. See on_fence_word.
        self._fence_was_on = enabled and (
            self._read_fence is None or (self._fence_lost and not gone))
        if self._read_fence is not None:
            self._show_read_fence_state()
        else:
            self.map_view.set_fence_armed(enabled)

    def on_fence_word(self):
        """In force or not all the same, FENCE_ENABLE as it was. Only a fence
        that was read is shown with that."""
        if (self._fence_again == "unsure" and self.link
                and not self.link.fence_on_unsure):
            self._fence_again = None        # it has said now
        if self.link and self.link.fence_gone and (
                self._fence_was_on or not self._fence_lost):
            self._on_no_fence()
        if self._read_fence is not None:
            self._show_read_fence_state()

    def _on_no_fence(self):
        """The aircraft says that it has no fence: another ground station
        deleted it, or this is another aircraft. Whatever fence it has one
        day, it is not the one on the map."""
        was_on = self._fence_was_on or self.link.fence_is_set()
        if (self._read_fence is None and self._fence_points
                and not self._pending_fence):
            self._fence_as_stored()
        self._fence_was_on = False
        if self._read_fence:
            self._fence_lost = True
            self._fence_again = None
        if was_on:
            self.on_command_feedback(
                "The aircraft says that it has NO geofence - nothing holds "
                "it back")

    # ---- Read: what is on the aircraft, put on the map --------------------

    def on_read_pressed(self, edited):
        """The map's Read button. `edited`: the mission on the map has
        changes the aircraft has not been sent. An Update that did not get
        through can have left it with none at all."""
        link = self._require_link()
        if not link:
            return
        unsure = self._sent_mission and self._mission_unconfirmed
        if (edited or unsure) and (QMessageBox.question(
                self, "Read",
                "The aircraft has not confirmed the mission as it is on the "
                "map now. Read replaces it with what the aircraft has - and "
                "if that is nothing, it is gone.\n\n"
                "Read now?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes or link is not self.link):
            return
        if link.read_plan():
            self._read_over = self._sent_as_drawn()

    def _sent_as_drawn(self):
        """The sent mission, without the notes kept of where the aircraft has
        each point: its accepting an upload is no change made here."""
        return [{key: value for key, value in wp.items()
                 if key not in ("sent_to", "aboard_at")}
                for wp in self._sent_mission]

    def on_plan_read(self, read):
        """The mission and the fence aboard, whole: they take the place of
        the sent ones on the map. What is only drawn stays as it is.

        A mission can have items that are not made here - a takeoff, a jump,
        a waypoint with a hold time. Each point keeps the item it is, and
        those before it that are no places, and Update sends them all back as
        they are (the user's wish, 2026-12-28). It never adds a point nor
        takes one out, so that a jump goes on naming the same one.
        """
        link = self.link
        if link is None:
            return
        if self._sent_as_drawn() != self._read_over:
            self.on_command_feedback(
                "The mission on the map was changed during the read - press "
                "Read again")
            return
        if not link.take_plan(read):
            return                      # something else was sent since
        points, others = [], []
        for item in read.mission:
            if not item["placed"]:
                others.append(item)
                continue
            points.append(
                {"id": next(self._read_ids), "lat": item["lat"],
                 "lon": item["lon"], "alt": item["alt"], "cmd": item["cmd"],
                 "frame": item["frame"], "seq": item["seq"], "read": item,
                 "before": others, "after": []})
            others = []
        if points:
            points[-1]["after"] = others
        self._sent_mission = points
        self._mission_unconfirmed = False
        self._start_undo = self._start_before = None
        self._mission_link = weakref.ref(link)
        self._active_wp_id = -1
        self.map_view.show_read_mission(self._sent_mission)
        self.waypoint_panel.set_can_update(bool(points))
        self._mark_active_waypoint()
        if read.fence is not None:
            self._pending_fence = []
            self._fence_lost = False
            self._read_fence = read.fence
            self.map_view.show_read_fence(read.fence)
            if (self._fence_again == "unsure"
                    and "FENCE_ENABLE" in read.params):
                self._fence_again = None    # it has said now
            self._show_read_fence_state("FENCE_ENABLE" in read.params)
        self._recheck_waypoint_terrain()
        self._recheck_fence_containment()
        self._say_what_was_read(read)

    @staticmethod
    def _to_send(wp):
        """A waypoint of the sent mission as the link takes it, with whatever
        the aircraft had around it when it was read."""
        def as_it_is(item):
            return (item["lat"], item["lon"], item["alt"], item["cmd"],
                    item["frame"], item["raw"])

        point = (wp["lat"], wp["lon"], wp["alt"], wp.get("cmd", "WAYPOINT"),
                 wp.get("frame", "RELATIVE"))
        read = wp.get("read")
        if read is not None:
            # All that can be new is the place, the height, and the type: its
            # settings are for the type it was.
            command, frame, params, x, y, z = read["raw"]
            if point[:2] != (read["lat"], read["lon"]):
                x, y = int(wp["lat"] * 1e7), int(wp["lon"] * 1e7)
            if wp["alt"] != read["alt"]:
                z = float(wp["alt"])
            if point[3] != read["cmd"]:
                command = MavlinkLink.MISSION_COMMANDS[point[3]]
                params = (0, 0, 0, 0)
            point += ((command, frame, params, x, y, z),)
        return ([as_it_is(item) for item in wp.get("before", ())] + [point]
                + [as_it_is(item) for item in wp.get("after", ())])

    def _show_read_fence_state(self, known=True):
        """On, off or ignored - and the mission is held against it only
        while it is one plain area, and on or likely so."""
        state = self.link.read_fence_state() if known and self.link else None
        if self._fence_again:
            # Neither: it is on its way, or was not answered.
            state = "unknown" if self._fence_again == "unsure" else "waiting"
        if self._fence_lost:
            state = ("gone" if self.link and self.link.fence_gone
                     else "changed")
        self.map_view.set_read_fence_state(state or "unknown")
        zones = [z for z in self._read_fence if z[0] != "return"]
        plain = (state in ("on", "reported")
                 and len(zones) == 1 and zones[0][0] == "in"
                 and len(zones[0][1]) >= 3)
        self._fence_points = list(zones[0][1]) if plain else []
        self._recheck_fence_containment()

    def _say_what_was_read(self, read):
        def some(count, what):
            return "%s %s%s" % (count or "no", what, "" if count == 1 else "s")

        said = "Read from the aircraft: " + some(
            len(self._sent_mission), "waypoint")
        others = [item for item in read.mission if not item["placed"]]
        if others:
            said += ", " + some(len(others), "other item")
        if read.fence is None:
            said += ", no answer about the geofence"
        elif not read.fence:
            said += ", no geofence"
        else:
            state = (self.link.read_fence_state()
                     if "FENCE_ENABLE" in read.params else None)
            zones = [z for z in read.fence if z[0] != "return"]
            shape = (some(len(zones[0][1]), "corner")
                     if len(zones) == 1 and len(zones[0][1]) > 1
                     else some(len(zones), "zone"))
            said += ", geofence with %s (%s)" % (shape, {
                "on": "ON", "off": "OFF", "ignored": "not in force",
                "reported": "a fence is ON, FENCE_ENABLE is 0",
            }.get(state, "ON or OFF not known"))
        ids = {wp["id"] for wp in self._sent_mission}
        outside, legs = self._last_fence_warning
        if ids.intersection(outside) or any(ids.issuperset(l) for l in legs):
            said += " - part of the mission is outside it"
        names = []
        for item in read.mission:
            name = item["cmd"].replace("_", " ")
            if not (item["known"] and item["placed"]) and name not in names:
                names.append(name)
        if names:
            # The next line covers the other one. Here it stays.
            self.messages_panel.add_message(
                "The mission read has items MavGCS does not make itself: %s. "
                "Update sends them back unchanged." % ", ".join(names), 6)
        self.on_command_feedback(said)

    # ---- Terrain Upload (see terrain_upload.py) ---------------------------

    def _terrain_upload_blocker(self):
        if self.link is None:
            return ("Terrain Upload: connect to the aircraft first - over "
                    "the flight controller's own USB cable.")
        return self.link.terrain_upload_blocker()

    def on_terrain_upload_pressed(self):
        """The map's Terrain Upload button.

        Drawing starts only if the upload could go - over the flight
        controller's own USB cable, the aircraft disarmed - so an area is
        never drawn for nothing. Asked again on Done, and once more on the
        link before anything is sent.
        """
        reason = self._terrain_upload_blocker()
        if reason:
            self.on_command_feedback(reason)
            return
        self.map_view.set_terrain_upload_state("drawing")
        self.on_command_feedback(
            "Terrain Upload: click the corners of the area on the map, "
            "then Done")

    def on_terrain_upload_requested(self, points):
        """Done pressed on a drawn area."""
        reason = self._terrain_upload_blocker()
        if reason:
            self.on_command_feedback(reason)
            self.map_view.set_terrain_upload_state("idle")
            return
        self.map_view.set_terrain_upload_state("uploading", "Starting")
        self.link.start_terrain_upload(points)

    def on_terrain_upload_stopped(self):
        if self.link is not None:
            self.link.stop_terrain_upload()

    def on_terrain_upload_progress(self, done, total, text):
        self.map_view.set_terrain_upload_state("uploading", text)

    def on_terrain_upload_finished(self, ok, summary):
        # The summary is on the feedback line and in the message log
        # already - see MavlinkLink._terrain_event.
        self.map_view.set_terrain_upload_state("idle")

    # How long to wait for the vehicle to answer a home change before asking
    # it where home is. No answer does not say that it was not moved.
    HOME_MOVE_TIMEOUT_MS = 6000

    def on_home_moved(self, lat, lon):
        """The home marker was dragged. Ask before doing anything with it.

        Home is where RTL goes and what every relative altitude is
        measured from, so a drag - which is easy to do by accident on a
        map you are panning - is treated as a proposal rather than an
        instruction.
        """
        link = self._require_link()
        if link is None:
            self._revert_home()
            return

        where = ""
        if self._home_pos is not None:
            moved = FlightStats._haversine_m(
                self._home_pos[0], self._home_pos[1], lat, lon)
            where = "\n\nThat is %.0f m from where home is now." % moved

        reply = QMessageBox.question(
            self,
            "Move home?",
            "Set the vehicle's home position to\n"
            "%.6f, %.6f ?%s\n\n"
            "RTL returns to home, and every waypoint altitude is measured "
            "from it." % (lat, lon, where),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            self._revert_home()
            return

        # The ground height there decides the new home's altitude, and
        # looking it up can mean fetching a tile - not something to do on
        # this thread while the map waits.
        self._stop_home_worker()
        self.on_command_feedback("Looking up the ground height there...")
        self._home_move_worker = PointElevationWorker(lat, lon, self)
        self._home_move_worker.ready.connect(self._send_home)
        self._home_move_worker.start()

    def _stop_home_worker(self):
        if self._home_move_worker is not None:
            self._home_move_worker.stop()
            self._home_move_worker = None

    def _send_home(self, lat, lon, elevation):
        """Ground height in hand (or not), ask the vehicle to move home."""
        link = self._require_link()
        if link is None:
            self._revert_home()
            return
        if elevation is None:
            # No terrain data there. The old home's height is a poor guess
            # on a slope, so say which was used rather than let a silent
            # substitution shift every relative altitude.
            alt = self._home_alt_amsl if self._home_alt_amsl is not None else 0.0
            self.on_command_feedback(
                "No terrain data there - using the previous home height "
                "of %.0f m AMSL" % alt)
        else:
            alt = float(elevation)
        link.set_home(lat, lon, alt)

        # The marker stays amber until the vehicle says something. If it
        # says nothing, it is asked where home is.
        self._home_wanted = (lat, lon)
        if self._home_move_timer is None:
            self._home_move_timer = QTimer(self)
            self._home_move_timer.setSingleShot(True)
            self._home_move_timer.timeout.connect(self._home_move_timed_out)
        self._home_move_timer.start(self.HOME_MOVE_TIMEOUT_MS)

    def _revert_home(self):
        """The marker back to where home is - if that is known."""
        if self._home_pos is not None:
            self.map_view.revert_home()

    def _home_move_timed_out(self):
        """The order or its answer was lost, and it cannot be told which.

        The marker went back to the old home here, as if confirmed, with the
        new one in the aircraft: RTL then flew somewhere else.
        """
        if self._home_wanted is None:
            return                      # connected anew since
        if self._home_pos is not None and self._is_wanted_home(
                *self._home_pos):
            # Only the OK was lost: it has said that home is there.
            self._tell_home_change(*self._home_pos)
            return
        self.on_command_feedback(
            "No reply to the home change - home may be the old one or the "
            "new one" + (
                ". Asking the aircraft..." if self.link is not None else ""))
        if self.link is not None:
            self.link.home_unanswered()

    def on_set_home_result(self, accepted, detail):
        """What the vehicle made of the home change."""
        if self._home_move_timer is not None:
            self._home_move_timer.stop()
        self._home_wanted = None
        if accepted:
            # The marker is not moved here. The vehicle has been asked
            # where home is now, and its answer draws it.
            self.on_command_feedback("Home change accepted")
        else:
            self.on_command_feedback("Home change refused (%s)" % detail)
            self._revert_home()

    # Above this, the meter goes amber: a link losing more than a frame in
    # fifty is not comfortable, and it is worth noticing before it becomes
    # a link that has stopped.
    LINK_LOSS_WARN_PCT = 2.0

    # How long the aircraft's own terrain reading stays good for. Longer
    # than the message interval, so one dropped report does not make the
    # display flicker between sources.
    VEHICLE_TERRAIN_GOOD_S = 6.0

    def on_vehicle_terrain(self, terrain_height, agl, spacing):
        """What the aircraft says about the ground under it.

        spacing is zero when it has no terrain data of its own, and then
        the heights are zero too - which is why this cannot be left to the
        number alone. Only a reading it actually made counts.
        """
        if spacing > 0:
            self._vehicle_terrain_at = time.time()
            self._set_terrain_lacking(False)
        else:
            if not self._vehicle_terrain_is_good():
                self._set_terrain_lacking(True)
            # It is still reporting, just with nothing behind the figure.
            self._show_borrowed_terrain()
            # Nor a height above it, for the 3D view: height above home is
            # the fallback, not the last one it had.
            self._last_agl = None

    def _set_terrain_lacking(self, on):
        """Keep the map's terrain waypoints honest: see wpAglText."""
        if on != self._terrain_lacking:
            self._terrain_lacking = on
            self.map_view.set_vehicle_lacks_terrain(on)

    def on_own_terrain(self, lat, lon, elev):
        """Ground height from our own terrain data."""
        self._own_terrain_elev = elev
        self._show_borrowed_terrain()

    def _show_borrowed_terrain(self):
        """Put our own ground height up, greyed, unless the aircraft has
        given a real one recently.

        Driven from the incoming reports rather than only from a fresh
        lookup: an aeroplane that is holding station still needs the
        display to change the moment its own terrain data runs out, and
        by then the lookup has nothing new to say.
        """
        if self._vehicle_terrain_is_good():
            return
        elev = self._own_terrain_elev
        self.telemetry.set_value(
            "terrain_gl", "--" if elev is None else "%.2f" % elev,
            borrowed=True)

    def _vehicle_terrain_is_good(self):
        return (self._vehicle_terrain_at is not None
                and time.time() - self._vehicle_terrain_at
                <= self.VEHICLE_TERRAIN_GOOD_S)

    def _clear_link_line(self):
        """No link, no figures - as at startup.

        Left alone, the line went on showing the last link's numbers
        after Disconnect, which reads as a live link; with several links
        it even marked one of them as in use.
        """
        self.link_stats_label.setTextFormat(Qt.TextFormat.AutoText)
        self.link_stats_label.setText("")
        self.link_stats_label.setToolTip(self._link_stats_tip)
        self.connection_panel.set_links([])
        self._tell_helper("link_closed")

    def on_link_stats(self, stats):
        """The radio meter, once a second."""
        if self.link is None:
            # Sent just before the link stopped, delivered just after:
            # it would put back the figures Disconnect has just cleared.
            return
        if self._tell_helper("on_stats", dict(
                {"heard_ago": self.link.heard_ago()}, **stats)):
            self._ask_screen_data()
        self._helper_second()
        links = stats.get("links") or []
        if len(links) >= 2:
            # Several links to the aircraft: every one of them on the same
            # line, the one in use marked. One link keeps the line below,
            # unchanged, so a single radio looks as it always has.
            # Monospaced, so the room is a count of characters. Two short
            # of it, for marks that the font may draw from a wider one.
            label = self.link_stats_label
            room = None
            if label.width() > 50:
                room = max(10, label.width()
                           // max(1, label.fontMetrics().horizontalAdvance("0"))
                           - 2)
            manual = bool(stats.get("manual"))
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setText(multilink.link_line_html(
                links, room, manual, self._old_data_text(stats)))
            self.link_stats_label.setToolTip(
                multilink.link_tooltip(links, manual))
            self.link_stats_label.setStyleSheet(
                "color: #9aa4ad; font-size: 10px; font-family: %s;"
                % MONO_FAMILY)
            self.connection_panel.set_links(links, manual)
            return
        self.connection_panel.set_links([])
        self.link_stats_label.setTextFormat(Qt.TextFormat.AutoText)
        self.link_stats_label.setToolTip(self._link_stats_tip)
        rx = stats.get("rx_bps", 0.0)
        tx = stats.get("tx_bps", 0.0)
        loss = stats.get("loss_pct", 0.0)
        # Nothing at all from the aircraft is not a loss of 0.0%.
        silent = stats.get("silent_s", 0.0)
        old = self._old_data_text(stats)
        self.link_stats_label.setText(
            "RX %s  %.0f/s     TX %s     %s"
            % (_rate_text(rx), stats.get("rx_mps", 0.0), _rate_text(tx),
               "no data %.0f s" % silent if silent
               else old or "loss %.1f%%" % loss))
        self.link_stats_label.setStyleSheet(
            "color: %s; font-size: 10px; font-family: %s;"
            % ("#e6a23c" if silent or old or loss >= self.LINK_LOSS_WARN_PCT
               else "#9aa4ad", MONO_FAMILY))

    @staticmethod
    def _old_data_text(stats):
        """In place of the loss: the aircraft is heard, but something that is
        shown has not come for so long. Messages says what."""
        old = stats.get("old_s", 0.0)
        return "old data %.0f s" % old if old else ""

    def _forget_parameters(self):
        """Drop the list, so nothing on screen outlives the vehicle."""
        # A modal window waiting on a vehicle that has gone would wait
        # for ever, with everything else locked out behind it.
        self._hide_param_loading()
        self._params = {}
        self.params_btn.setText("PARAMS")
        if self._params_dialog is not None:
            self._params_dialog.set_params({})

    def on_show_parameters(self):
        """Open the parameter window, reading them if that has not happened."""
        if self._params_dialog is None:
            self._params_dialog = ParametersDialog(self)
            self._params_dialog.refresh_requested.connect(
                self.on_refresh_parameters)
            self._params_dialog.write_requested.connect(
                self.on_write_parameters)
            if self._params:
                self._params_dialog.set_params(self._params)
        self._params_dialog.show()
        self._params_dialog.raise_()
        self._params_dialog.activateWindow()

    def on_refresh_parameters(self):
        link = self._require_link()
        if not link:
            return
        # Ask whether a read can start before putting anything on screen.
        # Armed, not connected yet, or a write still going: each of those
        # refuses without ever emitting params_ready, so the window went
        # up and stayed up - busy bar running, "0 so far" - while the one
        # line explaining why sat on the status line behind it. It read
        # as an aircraft that had stopped answering.
        blocked = link.param_read_blocked()
        if blocked:
            self.on_command_feedback(blocked)
            return
        self._show_param_loading()
        # Let the window paint before the reading starts. Everything that
        # follows runs on this thread, so starting it here means the
        # dialog is shown but never drawn until the work is done - a bare
        # white rectangle for however long that takes. A single turn of
        # the event loop costs nothing and guarantees it is on screen
        # first, whatever the reading turns out to cost.
        QTimer.singleShot(0, link.request_parameters)

    def _show_param_loading(self):
        """Put the waiting window up, and keep everything else out."""
        if self._params_loading is None:
            self._params_loading = ParamLoadingDialog(self)
            self._params_loading.cancelled.connect(self.on_cancel_parameters)
        self._params_loading.set_progress(0, 0)
        self._params_loading.show()
        self._params_loading.raise_()
        # Draw it now, synchronously. Everything that follows runs on this
        # thread, and a paint event queued behind that work leaves the
        # window on screen as a bare white rectangle until it finishes -
        # a zero timer does not help, because Qt delivers those ahead of
        # paints.
        self._params_loading.repaint()

    def _hide_param_loading(self):
        if self._params_loading is not None:
            self._params_loading.hide()

    def on_cancel_parameters(self):
        if self.link is not None:
            self.link.cancel_parameters()

    def on_param_progress(self, got, total, percent=False):
        if percent:
            self.params_btn.setText("PARAMS %d%%" % got)
        else:
            self.params_btn.setText("PARAMS %d/%d" % (got, total) if total
                                    else "PARAMS %d" % got)
        if self._params_dialog is not None:
            self._params_dialog.set_progress(got, total, percent)
        if self._params_loading is not None:
            self._params_loading.set_progress(got, total, percent)

    def on_write_parameters(self, changes):
        """Send the edited values, if there is a vehicle to send them to."""
        link = self._require_link()
        if link:
            link.write_parameters(changes)

    def on_param_write_progress(self, done, total):
        if self._params_dialog is not None:
            self._params_dialog.set_write_progress(done, total)

    def on_param_write_done(self, results):
        # Keep our own copy in step with what the aircraft actually took,
        # so a later Save writes the real values rather than the asked-for
        # ones.
        for name, (wanted, got) in results.items():
            if got is not None and name in self._params:
                self._params[name] = (got, self._params[name][1])
        if self._params_dialog is not None:
            self._params_dialog.set_write_results(results)

    def on_param_changed(self, name, value):
        """One of the parameters read has another value now: set by one of
        our own buttons, or by another ground station."""
        if name in self._params:
            self._params[name] = (value, self._params[name][1])
        if self._params_dialog is not None:
            self._params_dialog.note_changed(name, value)

    def on_params_ready(self, params):
        self._hide_param_loading()
        self._params = dict(params)
        self.params_btn.setText("PARAMS (%d)" % len(self._params))
        if self._params_dialog is not None:
            self._params_dialog.set_params(self._params)

    def on_waypoint_mode_toggled(self, enabled):
        self.map_view.set_waypoint_mode(enabled)

    def on_map_waypoint_mode_off(self):
        """The map stopped queueing waypoints itself - drawing a fence or
        a terrain area takes its clicks - so the box says so as well,
        rather than staying ticked over clicks that queue nothing."""
        self.waypoint_panel.queue_checkbox.setChecked(False)

    def on_waypoint_added(self, lat, lon, wp_id):
        self._waypoint_queue.append(
            {"id": int(wp_id), "lat": lat, "lon": lon, "alt": None,
             "cmd": "WAYPOINT", "frame": "RELATIVE"}
        )
        self.waypoint_panel.set_count(len(self._waypoint_queue))
        self._recheck_waypoint_terrain()
        self._recheck_fence_containment()

    def on_mission_current(self, seq):
        """Mark on the map which waypoint the aircraft is flying to.

        Every ArduPilot mission starts with a home placeholder at item 0,
        so the vehicle's sequence is one ahead of our own list. A sequence
        outside it - item 0 itself, or a mission we did not upload - marks
        nothing rather than guessing.
        """
        self._mission_seq = int(seq)
        self._mark_active_waypoint()

    def _mark_active_waypoint(self):
        """Flying to it means in AUTO: in RTL, LOITER or MANUAL the aircraft
        goes on naming the waypoint it would go back to."""
        wp_id = -1
        if self._mode == "AUTO":
            for index, wp in enumerate(self._sent_mission):
                if self._aboard_as(index) == self._mission_seq:
                    wp_id = int(wp["id"])
        if wp_id == self._active_wp_id:
            return
        self._active_wp_id = wp_id
        self.map_view.set_active_waypoint(wp_id)

    def _aboard_as(self, index):
        """The aircraft's number for a waypoint of the sent mission. Item 0
        is home; one that was read can have others between that are not
        places."""
        return self._sent_mission[index].get("seq", index + 1)

    def _set_act_ready(self, on):
        """ACT means something only in AUTO, on a link that is up."""
        if on != self._act_ready:
            self._act_ready = on
            self.map_view.set_waypoint_act_ready(on)

    def on_waypoint_act(self, wp_id):
        """ACT in a waypoint's popup: leave the leg being flown and go to
        this one now, in AUTO, and on from there.

        Asked about first where a landing is involved, either way round: one
        started by a slip of the hand, or broken off close to the ground, is
        not put right by pressing something else.
        """
        link = self._require_link()
        if not link:
            return
        ids = [int(wp["id"]) for wp in self._sent_mission]
        if int(wp_id) not in ids:
            self.on_command_feedback(
                "That waypoint is not on the aircraft - press Start Mission")
            return
        index = ids.index(int(wp_id))
        seq = self._aboard_as(index)
        wp = self._sent_mission[index]
        if wp.get("cmd", "WAYPOINT") not in self.WAYPOINT_CMD_NAMES:
            self.on_command_feedback(
                "ACT does not go to %s" % wp["cmd"].replace("_", " "))
            return
        question = None
        if "LAND" in (link.mission_item_type(seq), wp.get("cmd")):
            question = ("Waypoint %d is a landing. The aircraft will fly there "
                        "now and land.\n\nStart the landing?" % seq)
        elif self._armed and link.mission_item_type(
                self._mission_seq) in ("LAND", "VTOL_LAND"):
            question = ("The aircraft is landing. It will break the landing off "
                        "and fly to waypoint %d.\n\nBreak off the landing?" % seq)
        if question is not None and QMessageBox.question(
                self, "Fly to waypoint %d" % seq, question,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        # The link looks again: the mode may have changed under the question.
        link.fly_to_mission_item(seq, wp["lat"], wp["lon"])

    # What a waypoint can be, as the map and the link both name it, and
    # what to call it in a sentence. Anything else is an ordinary
    # waypoint - a type nobody has heard of must not reach the aircraft.
    WAYPOINT_CMD_NAMES = {
        "WAYPOINT": "ordinary waypoint",
        "LAND": "LAND",
        "LOITER": "a loiter the aircraft holds until told otherwise",
    }

    def on_waypoint_cmd_changed(self, wp_id, cmd):
        """A waypoint was made a landing, a loiter, or an ordinary point.

        Looks in the sent mission as well as the queue, for the same reason
        the altitude does: a point stays editable after it has flown to the
        vehicle, and Update re-sends it.
        """
        cmd = str(cmd).upper()
        if cmd not in self.WAYPOINT_CMD_NAMES:
            cmd = "WAYPOINT"
        for wp in self._waypoint_queue + self._sent_mission:
            if wp["id"] == int(wp_id):
                if wp.get("cmd") == cmd:
                    return
                was = wp.get("cmd", "WAYPOINT")
                wp["cmd"] = cmd
                sent = wp in self._sent_mission
                if sent:
                    self._aboard_cmds.setdefault(wp["id"], was)
                self._recheck_waypoint_terrain()    # a landing: another rule
                self.on_command_feedback(
                    "Waypoint set to %s" % self.WAYPOINT_CMD_NAMES[cmd]
                    + (" - press Update to send it" if sent else "")
                )
                return

    # What each frame is called where a pilot reads it. Used in the
    # feedback line so the choice is confirmed in words rather than only
    # by a four-letter tag beside the altitude on the map.
    MISSION_FRAME_NAMES = {
        "RELATIVE": "relative to home",
        "ABSOLUTE": "above sea level",
        "TERRAIN": "above the terrain",
    }

    def _warn_if_vehicle_has_no_terrain(self):
        """Say so when a terrain mission is planned for an aircraft that
        has no terrain data to fly it against.

        A terrain-frame waypoint is flown against terrain data the AIRCRAFT
        holds, not ours. ArduPilot wants TERRAIN_ENABLE on and tiles for
        the area - on its own card, or streamed to it by a ground station
        that serves them, which this never does in flight: Terrain Upload
        puts them on the card, on the ground, over the flight controller's
        USB. Without them it will not hold the height above the ground
        that was asked for, and nothing about the upload says so: the
        mission is accepted either way.

        TERRAIN_REPORT's spacing is zero when the aircraft holds none,
        which is what _vehicle_terrain_is_good watches - so this is
        answered from what the aircraft said rather than guessed at.
        """
        if self.link is None or self._vehicle_terrain_is_good():
            return
        text = ("Note: the aircraft reports no terrain data of its own. A "
                "terrain mission needs TERRAIN_ENABLE on and tiles for this "
                "area on its card - load them on the ground with Terrain "
                "Upload (USB). MavGCS never streams them in flight.")
        self.on_command_feedback(text)
        # The upload's next line covers that one at once. Here it stays.
        self.messages_panel.add_message(text, 4)

    def on_waypoint_alt_changed(self, wp_id, alt):
        """An altitude typed into a waypoint's popup on the map.

        Searches both the pending queue and the mission already sent - a
        point stays editable after it has been flown to the vehicle, which
        is the whole point of the Update button.
        """
        for wp in self._waypoint_queue + self._sent_mission:
            if wp["id"] == int(wp_id):
                if wp in self._sent_mission:
                    self._aboard_alts.setdefault(wp["id"], wp["alt"])
                wp["alt"] = float(alt)
                which = "queued" if wp in self._waypoint_queue else "sent"
                self.on_command_feedback(
                    f"Waypoint altitude set to {round(float(alt), 2):.10g} m"
                    + (" - press Update to send it" if which == "sent" else "")
                )
                break
        # The point that moved is not necessarily the only one affected -
        # recheck the lot.
        self._recheck_waypoint_terrain()
        self._recheck_fence_containment()

    def on_waypoint_moved(self, wp_id, lat, lon):
        """A waypoint held and dragged to another place on the map.

        Like the height, it changes what is drawn or was sent, and nothing on
        the aircraft: Update takes it there.
        """
        for batch in (self._waypoint_queue, self._sent_mission):
            for index, wp in enumerate(batch):
                if wp["id"] != int(wp_id):
                    continue
                sent = batch is self._sent_mission
                if sent:
                    # Where the aircraft has it: see on_update_mission.
                    wp.setdefault("aboard_at", (wp["lat"], wp["lon"]))
                wp["lat"], wp["lon"] = lat, lon
                self.on_command_feedback(
                    "Waypoint %d moved" % (self._aboard_as(index) if sent
                                           else index + 1)
                    + (" - press Update to send it" if sent else ""))
                self._recheck_waypoint_terrain()
                # The map took down what it said of this one as it was picked
                # up. Put back where it was, or without a height yet, that is
                # a request already answered - and it is to be said again.
                self.wp_terrain_worker.again()
                self._recheck_fence_containment()
                return

    def on_clear_pressed(self):
        """The Clear button, clicked: the map only.

        In AUTO that takes the mission being flown off the map, and not a
        word said that the aircraft goes on with it. Held for 3 s it clears
        the aircraft first, and the click comes after that all the same.
        """
        flown = (self._sent_mission and self._was_connected and self._armed
                 and self._mode == "AUTO"
                 and time.monotonic() - self._vehicle_cleared_at > 30.0)
        self.on_clear_waypoints()
        if flown:
            self.on_command_feedback(
                "Map cleared - the aircraft is still flying its mission")

    def on_clear_waypoints(self):
        self._waypoint_queue = []
        self._sent_mission = []
        # Nothing left to be flying to. Without this the next MISSION_CURRENT
        # would be measured against an empty list and mark nothing anyway,
        # but the id would go stale in the meantime.
        self._active_wp_id = -1
        self.map_view.clear_waypoints()
        self.waypoint_panel.set_count(0)
        self.waypoint_panel.set_can_update(False)

    def on_clear_vehicle_mission(self):
        """Fired only after a completed 3s hold on the Clear button (see
        WaypointMissionPanel.clear_mission_requested) - erases the mission
        actually stored on the vehicle. A plain click of the same button
        still only clears the map (on_clear_waypoints, via clear_requested,
        fires normally on release regardless of hold duration)."""
        link = self._require_link()
        if link:
            self._vehicle_cleared_at = time.monotonic()
            link.clear_mission()

    def on_start_mission(self):
        if not self._waypoint_queue:
            return
        link = self._require_link()
        if not link:
            return
        height = self._last_alt if self._last_alt else 30.0
        # And the same height above sea level, for a remembered Absolute.
        home = self._home_alt_amsl
        if home is None and self._last_alt and self._last_amsl_alt:
            home = self._last_amsl_alt - self._last_alt
        alt, frame, end, ok = MissionStartDialog.ask(
            self, len(self._waypoint_queue), height,
            self._mission_frame, self._mission_end,
            absolute=None if home is None else home + height,
        )
        if not ok:
            return
        drawn = [dict(wp) for wp in self._waypoint_queue]
        # One frame for the whole mission: every point in the batch is
        # measured from the same thing, which is the question the dialog
        # asked.
        for wp in self._waypoint_queue:
            wp["frame"] = frame
        # Loiter rewrites the last waypoint, and only the last: the
        # aircraft never reaches an item after a LOITER_UNLIM, so putting
        # one anywhere else would silently discard the rest of the
        # mission. RTL rewrites nothing - a mission that runs out of
        # items returns home by itself, which is what every mission this
        # has uploaded already did.
        #
        # It overwrites a landing too. That is the user's decision, asked
        # and answered: the dialog is the more recent statement of
        # intent. It is not allowed to be a silent one, so it is said
        # out loud below.
        last = self._waypoint_queue[-1]
        overwrote_landing = (end == "LOITER"
                             and last.get("cmd", "WAYPOINT") == "LAND")
        if end == "LOITER":
            last["cmd"] = "LOITER"
        if overwrote_landing:
            # Its altitude was where it would touch down - 0, on the ground -
            # and circling at that flies into it. The mission's altitude,
            # like any point that was given none of its own.
            last["alt"] = None
        started = link.upload_and_start_mission(
            [(w["lat"], w["lon"], w["alt"], w.get("cmd", "WAYPOINT"),
              w.get("frame", "RELATIVE"))
             for w in self._waypoint_queue], alt
        )
        # Remembered for the next mission, the way the altitude is: a pilot
        # flying a terrain survey plans several in a row.
        self._mission_frame = frame
        self._mission_end = end
        if not started:
            # Refused before anything was sent, and the link has said why.
            # The mission is still only drawn, so it stays in the queue as
            # it was, and Start Mission with it.
            for wp, was in zip(self._waypoint_queue, drawn):
                wp.clear()
                wp.update(was)
            return
        # Pin down what each point was actually sent with, so the record on
        # the map can't drift when a later mission uses a different default.
        for wp in self._waypoint_queue:
            if wp["alt"] is None:
                wp["alt"] = float(alt)
        if end == "LOITER":
            # The map has to know: it said Waypoint - or LAND, at 0 m - and
            # Apply sent that back, so a height changed there and an Update
            # took the loiter out of the mission.
            self.map_view.set_waypoint_kind(last["id"], "LOITER", last["alt"])
        self.map_view.set_waypoint_frame(frame)
        # Said after the upload line rather than before it, so the log
        # reads in the order things happened. Relative says nothing: it is
        # what every mission was before the dialog asked, and a line
        # announcing the default would be noise on every flight. RTL says
        # nothing for the same reason.
        if frame != "RELATIVE":
            self.on_command_feedback(
                "Mission altitudes are %s"
                % self.MISSION_FRAME_NAMES.get(frame, frame))
        if frame == "TERRAIN":
            self._warn_if_vehicle_has_no_terrain()
        if end == "LOITER":
            self.on_command_feedback(
                "The aircraft will circle waypoint %d until told otherwise"
                % len(self._waypoint_queue))
        # Overwriting a landing is allowed and was asked for, but it is
        # not allowed to be quiet about it: the point that was going to
        # put the aeroplane on the ground is now going to keep it in the
        # air indefinitely.
        if overwrote_landing:
            self.on_command_feedback(
                "That waypoint was set to Land - it is now a loiter at "
                "%.0f m, so the mission no longer lands." % alt)
        # Keep the batch: its altitudes stay editable, and Update re-sends it.
        self._start_before = (self._sent_mission, self._mission_default_alt,
                              self._mission_link)
        self._mission_link = weakref.ref(link)
        self._sent_mission = list(self._waypoint_queue)
        self._note_sent_to()
        self._start_undo = (self._mission_default_alt,
                            [(was, dict(wp)) for was, wp
                             in zip(drawn, self._waypoint_queue)])
        self._mission_default_alt = alt
        self.map_view.set_waypoint_default_alt(alt)
        # Every point that was flying the default now has a number, and
        # the default itself is new, so nothing about the old answer
        # holds.
        self._recheck_waypoint_terrain()
        self._recheck_fence_containment()
        self.waypoint_panel.set_can_update(True)
        # A leftover Fly-to-Here target marker is a separate thing from
        # the waypoint queue - clear it too, since starting a mission
        # supersedes any pending single-point target.
        self.map_view.clear_target()
        # Keep the markers on the map as a visible record of what was
        # sent - only remove them when the user explicitly clicks Clear.
        self._waypoint_queue = []
        self._mission_unconfirmed = True
        self.map_view.commit_waypoints()
        self.map_view.note_mission_sending(self._sent_mission, alt)
        self.waypoint_panel.set_count(0)

    def on_mission_uploaded(self):
        """The vehicle accepted the mission, so the map can stop flagging
        edited altitudes as unsent. Driven by the acknowledgement rather
        than by pressing send, so a failed upload stays flagged."""
        self._start_undo = self._start_before = None
        self._mission_unconfirmed = False
        self._aboard_cmds = dict(self._sent_cmds)
        self._aboard_alts = dict(self._sent_alts)
        for wp in self._sent_mission:
            # One dragged on since it was sent is not where the map has it.
            sent_to = wp.pop("sent_to", None)
            if sent_to == (wp["lat"], wp["lon"]):
                wp.pop("aboard_at", None)
            elif sent_to is not None:
                wp["aboard_at"] = sent_to
        self.map_view.mark_mission_sent()

    def on_mission_start_failed(self):
        """Start Mission came to nothing: no answer, or the aircraft would
        not have it.

        The mission goes back to being one that is only drawn - in the
        queue, with Start Mission to press again, which is what the message
        says to do. It used to stay drawn as sent, with the button grey. The
        altitude, what it is measured from and the ending, which Start's
        dialog had filled in, come out again, so that it asks for them
        afresh. A point edited on the map since stays as it was left: half
        of a landing put back made a waypoint at 0 m of it.

        The mission flown until then was taken off the map for this one. If
        the aircraft certainly has it still, it is back, with Update and ACT
        - see MavlinkLink.old_mission_kept.
        """
        undo, self._start_undo = self._start_undo, None
        before, self._start_before = self._start_before, None
        if not undo or not self._sent_mission:
            return                      # cleared in the meantime
        if self._waypoint_queue:
            # The next mission is being drawn already, and there is one
            # queue. It keeps its place on the map, marked as not sent;
            # Update sends it.
            self.map_view.mark_mission_unsent()
            return
        self._mission_default_alt, points = undo
        for wp, (was, filled) in zip(self._sent_mission, points):
            place = {"lat": wp["lat"], "lon": wp["lon"]}    # dragged since
            if all(wp.get(key) == filled.get(key) for key in ("alt", "cmd")):
                wp.clear()
                wp.update(was)
            wp.update(place)
            wp.pop("aboard_at", None)
            wp.pop("sent_to", None)
        self._waypoint_queue, self._sent_mission = self._sent_mission, []
        self._mission_unconfirmed = False
        kept = bool(before and before[0] and self.link is not None
                    and self.link.old_mission_kept)
        if kept:
            (self._sent_mission, self._mission_default_alt,
             self._mission_link) = before
            self._active_wp_id = -1     # to be marked on it afresh
        self.map_view.uncommit_waypoints(self._waypoint_queue, kept)
        self.waypoint_panel.set_count(len(self._waypoint_queue))
        self.waypoint_panel.set_can_update(kept)
        self._mark_active_waypoint()
        self._recheck_waypoint_terrain()
        self._recheck_fence_containment()

    def on_update_mission(self):
        """Re-send the mission that is already on the vehicle, with whatever
        altitudes have been edited since, and waypoints moved. Deliberately
        does NOT restart it - the aircraft carries on from the leg it is
        flying. Only if the end of that leg was moved it turns there."""
        if not self._sent_mission:
            return
        link = self._require_link()
        if not link:
            return
        if self._mission_link is not None and self._mission_link() is not link:
            # The mission stays on the map over a Disconnect, and the next
            # aircraft connected may be another one, with a mission of its
            # own. They cannot be told apart: most have the same number.
            if QMessageBox.question(
                self,
                "Update",
                "This mission was sent before the last Disconnect. If the "
                "aircraft connected now is another one, Update replaces the "
                "mission it has with this one.\n\n"
                "Send this mission to the aircraft connected now?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            ) != QMessageBox.Yes or link is not self.link:
                return
        default = self._mission_default_alt if self._mission_default_alt else self._last_alt
        items, moved = [], {}
        for wp in self._sent_mission:
            was_at = wp.get("aboard_at")
            if was_at is not None and was_at != (wp["lat"], wp["lon"]):
                # By the aircraft's number for it: item 0 is home.
                moved[len(items) + len(wp.get("before", ())) + 1] = was_at
            items += self._to_send(wp)
        if link.upload_and_start_mission(
            items,
            default,
            restart=False,
            moved=moved,
        ):
            self._note_sent_to()
            self._mission_link = weakref.ref(link)
            self._mission_unconfirmed = True
            self.map_view.note_mission_sending(self._sent_mission, default)

    def _note_sent_to(self):
        """Where each waypoint was as the mission left for the aircraft."""
        self._sent_cmds = {wp["id"]: wp.get("cmd", "WAYPOINT")
                           for wp in self._sent_mission}
        self._sent_alts = {wp["id"]: wp["alt"] for wp in self._sent_mission}
        for wp in self._sent_mission:
            wp["sent_to"] = (wp["lat"], wp["lon"])

    @staticmethod
    def _split_connection_string(connection_string):
        """Parse a pymavlink connection string into (protocol, host, port)
        to pre-fill the Connection panel with whatever was passed on the
        command line, so it starts showing the truth instead of a
        hardcoded default."""
        parts = connection_string.split(":")
        if connection_string.startswith("tcp:") and len(parts) == 3:
            return ("TCP", parts[1], parts[2])
        if connection_string.startswith("udpout:") and len(parts) == 3:
            return ("UDP (connect to)", parts[1], parts[2])
        if connection_string.startswith(("udpin:", "udp:")) and len(parts) == 3:
            return ("UDP (listen)", parts[1], parts[2])
        if len(parts) == 2:
            # Anything else with a single colon is treated as Serial
            # (device:baud), e.g. "com3:57600" or "/dev/ttyUSB0:57600".
            return ("Serial", parts[0], parts[1])
        return ("TCP", "127.0.0.1", "5762")

    def _connect_link(self, connection_string):
        """
        Create a MavlinkLink for connection_string and wire up all its
        signals. Used both at startup and by the Connection panel's
        Connect button for runtime reconnection - factored out so both
        paths stay identical instead of duplicating the wiring list.
        """
        # A new connection is a new flight: start with a clean trail rather
        # than drawing this one on top of the last one's.
        self.map_view.clear_trail()
        # Home belongs to the vehicle we were talking to, not the next one,
        # and so do its height and the clearances measured from it.
        self.map_view.clear_home()
        self._home_wanted = None
        self._home_alt_amsl = None
        self._recheck_waypoint_terrain()
        self._last_agl = None
        att, pos, full = TelemetryRatesDialog.current()
        self.link = MavlinkLink(connection_string, attitude_hz=att,
                                position_hz=pos, full_telemetry=full)
        # Off unless asked for: this one sets a parameter on the aircraft,
        # which every other ground station shares.
        self.link.set_elevator_direction(
            TelemetryRatesDialog.elevator_direction())
        self.link.set_cog_enabled(TelemetryRatesDialog.cog_enabled())
        self.link.attitude_update.connect(self.on_attitude)
        self.link.attitude_update.connect(self._on_helper_attitude)
        self.link.position_update.connect(self.on_position)
        self.link.position_update.connect(self._on_helper_position)
        self.link.altitude_answered.connect(self._on_helper_altitude)
        self.link.ground_track_update.connect(self.on_ground_track)
        self.link.nav_target_update.connect(self.on_nav_target)
        self.link.nav_target_update.connect(self._on_helper_target)
        self.link.turn_rate_update.connect(self.on_turn_rate)
        self.link.home_bearing_update.connect(self.on_home_bearing)
        self.link.home_position_update.connect(self.on_home_position)
        self.link.home_in_doubt.connect(self.on_home_in_doubt)
        self.link.elevator_update.connect(self._on_elevator)
        self.link.pitch_integrator_update.connect(self._on_pitch_integrator)
        self.link.trim_throttle_update.connect(self._on_trim_throttle)
        self.link.elevator_status.connect(self._on_elevator_status)
        self.link.vfr_update.connect(self.on_vfr)
        self.link.vfr_update.connect(self._on_helper_speed)
        self.link.battery_power_update.connect(self.on_battery_power)
        self.link.battery_power_update.connect(self._on_helper_power)
        self.link.battery_state_update.connect(self._on_helper_battery)
        self.link.battery_limits_update.connect(self.on_battery_limits)
        self.link.battery_state_update.connect(self.on_battery_state)
        self.link.flying_update.connect(self.on_flying)
        self.link.home_distance_update.connect(self.on_home_distance)
        self.link.wind_update.connect(self.on_wind)
        self.link.wind_update.connect(self._on_helper_wind)
        self.link.status_update.connect(self.on_status)
        self.link.mission_uploaded.connect(self.on_mission_uploaded)
        self.link.mission_start_failed.connect(self.on_mission_start_failed)
        self.link.connection_status.connect(self.on_connection_status)
        self.link.command_feedback.connect(self.on_command_feedback)
        self.link.mode_pending.connect(self.mode_panel.set_pending_mode)
        self.link.status_text_update.connect(self.messages_panel.add_message)
        self.link.sensor_health_update.connect(self.sensor_panel.set_health)
        self.link.sensor_health_update.connect(self._on_helper_sensors)
        self.link.gps_quality_update.connect(self._on_helper_gps)
        self.link.setting_read.connect(self._on_helper_setting)
        self.link.gps_quality_update.connect(self.sensor_panel.set_gps_quality)
        self.link.fence_uploaded.connect(self.on_fence_uploaded)
        self.link.fence_enabled_update.connect(self.on_fence_enabled)
        self.link.fence_word_update.connect(self.on_fence_word)
        self.link.terrain_follow_update.connect(
            self.map_view.set_terrain_follow)
        self.link.fence_failed.connect(self.on_fence_failed)
        self.link.fence_checked.connect(self.on_fence_checked)
        self.link.fence_on_unanswered.connect(self.on_fence_on_unanswered)
        self.link.plan_read.connect(self.on_plan_read)
        self.link.set_home_result.connect(self.on_set_home_result)
        self.link.param_progress.connect(self.on_param_progress)
        self.link.params_ready.connect(self.on_params_ready)
        self.link.param_changed.connect(self.on_param_changed)
        self.link.mission_current_update.connect(self.on_mission_current)
        self.link.param_write_progress.connect(self.on_param_write_progress)
        self.link.param_write_done.connect(self.on_param_write_done)
        self.link.link_stats_update.connect(self.on_link_stats)
        self.link.vehicle_terrain_update.connect(self.on_vehicle_terrain)
        self.link.terrain_upload_progress.connect(
            self.on_terrain_upload_progress)
        self.link.terrain_upload_finished.connect(
            self.on_terrain_upload_finished)
        self.link.ekf_variances_update.connect(self.sensor_panel.set_variances)
        self.link.status_text_update.connect(self.on_status_text)
        self.link.status_text_update.connect(self._on_helper_text)
        self.link.start()

    def on_add_link_requested(self, connection_string):
        """One more link to the aircraft already connected.

        See MavlinkLink.add_link. The panel only offers this while a link
        is open; with none, it is an ordinary Connect.
        """
        if not connection_string:
            self._show_link_message(
                "Can't add a link: missing or invalid connection details")
            return
        if self.link is None:
            self.on_connect_requested(connection_string)
            return
        self._clear_link_message()
        self.link.add_link(connection_string)

    def on_remove_link_requested(self, connection_string):
        """One of several links closed, from the right-click menu."""
        if self.link is not None:
            self.link.remove_link(connection_string)

    def on_choose_link_requested(self, connection_string):
        """A link chosen by hand - or "" for automatic - from the
        right-click menu. See MavlinkLink.choose_link."""
        if self.link is not None:
            self.link.choose_link(connection_string)

    def on_connect_requested(self, connection_string):
        if not connection_string:
            self._show_link_message(
                "Can't connect: missing or invalid connection details"
            )
            return
        old_link = getattr(self, "link", None)
        if old_link is not None:
            old_link.stop()
            self._on_mission_cut_off(old_link.cut_off_mission_upload())
            self._drop_fence_again()
        # Connect again until this one is up: Add Link means "to the
        # aircraft already connected", and there is none yet.
        self.connection_panel.set_connected(False)
        self._clear_link_line()
        self._set_link_status(False, "Connecting...")
        # Clear the previous attempt's complaint as soon as a new one
        # starts, rather than leaving it up through "Connecting...".
        self._show_link_message("Connecting...")
        self._connect_link(connection_string)

    def _on_mission_cut_off(self, said):
        """The link was closed with the mission still on its way: it was
        shown as sent, all of it, and the aircraft flew the part it had."""
        if said:
            self.on_mission_start_failed()      # does nothing for an Update
            self.on_command_feedback(said)

    def on_disconnect_requested(self):
        cut_off = None
        if self.link is not None:
            self.link.stop()
            # What it had already sent is delivered now, before everything
            # below is cleared: delivered after, a heartbeat put ARMED and
            # the running clock back up with nothing connected.
            for receiver in (self, self.mode_panel, self.sensor_panel,
                             self.map_view, self.messages_panel):
                QCoreApplication.sendPostedEvents(
                    receiver, QEvent.Type.MetaCall.value)
            if self.link.cut_off_fence_upload():
                # Left as it was, the old one came back as "armed" on
                # connecting again, and the aircraft had none.
                self.on_fence_failed("disconnected")
            cut_off = self.link.cut_off_mission_upload()
            self.link = None
            self._drop_fence_again()
        self.connection_panel.set_connected(False)
        self._clear_link_line()
        self._set_link_status(False, "Disconnected by the user")
        self._was_connected = False
        self.command_label.setText("")
        self._link_message_shown = False
        self.ack_label.setText("")
        self._on_link_gone()
        self._on_mission_cut_off(cut_off)

    def on_tile_cache_limit(self, megabytes):
        self.tile_server.set_size_limit(int(megabytes) * 1024 * 1024)
        save_setting(self.SETTING_MAP_CACHE, int(megabytes))
        self._push_tile_cache_stats()

    def _apply_cache_limits(self):
        """Put the saved cache sizes into force and show them in the UI."""
        settings = load_settings()

        def size(key, default):
            try:
                return max(0, int(settings.get(key, default)))
            except (TypeError, ValueError):
                return default

        map_mb = size(self.SETTING_MAP_CACHE, self.MAP_CACHE_MB_DEFAULT)
        terrain_mb = size(self.SETTING_TERRAIN_CACHE,
                          self.TERRAIN_CACHE_MB_DEFAULT)
        self.tile_server.set_size_limit(map_mb * 1024 * 1024)
        terrain_provider.set_cache_limit(terrain_mb * 1024 * 1024)
        self.map_view.show_cache_limits(map_mb, terrain_mb)
        self._push_tile_cache_stats()

    # By way of the window, not straight to the flight's own record: that is
    # replaced when the link drops, and the readings went on to the old one.
    def _on_elevator(self, offset_us, fraction):
        self._flight_stats.on_elevator(offset_us, fraction)

    def _on_pitch_integrator(self, value):
        self._flight_stats.on_pitch_integrator(value)

    def _on_trim_throttle(self, value):
        """The cruise power this airframe was trimmed for.

        Kept on the window as well as on the flight, because a new flight
        starts a fresh FlightStats and would otherwise lose it.
        """
        self._trim_throttle = value
        self._flight_stats.trim_throttle = value

    def _on_elevator_status(self, why):
        """The link saying whether it can read this aircraft's elevator.

        A property of the aircraft rather than of the flight, so it is
        kept here: FlightStats.reset() runs every flight and would drop
        it at the first takeoff.
        """
        self._elevator_unavailable = why
        self._push_cog_status()

    def _push_cog_status(self):
        """Keep the map's balance readout current, or hide it."""
        if not TelemetryRatesDialog.cog_enabled():
            # Left on screen deliberately. Hiding it made a switched-off
            # readout indistinguishable from a broken one, with nowhere
            # to find out which.
            self.map_view.set_cog_status("off", "Not enabled", 0.0)
            return
        if self._elevator_unavailable:
            # Say why nothing is coming, rather than sit on "Waiting for
            # level cruise" forever on an aircraft this cannot read.
            #
            # Anything missing means no readout. A verdict is a number
            # somebody moves a battery on the strength of, and one built
            # from half the inputs the design calls for is worth less
            # than none - the two signals exist to check each other.
            self.map_view.set_cog_status(
                "unavailable", self._elevator_unavailable, 0.0)
            return
        state, text, shift = self._flight_stats.balance_status()
        self.map_view.set_cog_status(state, text, shift)

    def on_tile_cache_clear(self):
        self.tile_server.clear()
        self.map_view.forget_saved_tiles()
        self._push_tile_cache_stats()

    def on_terrain_cache_limit(self, megabytes):
        terrain_provider.set_cache_limit(int(megabytes) * 1024 * 1024)
        save_setting(self.SETTING_TERRAIN_CACHE, int(megabytes))
        self._push_tile_cache_stats()

    def on_terrain_cache_clear(self):
        terrain_provider.clear_cache()
        self._push_tile_cache_stats()

    def _push_tile_cache_stats(self):
        tiles, used = self.tile_server.stats()
        self.map_view.update_tile_cache_stats(
            tiles, used, self.tile_server.size_limit_bytes
        )
        t_tiles, t_used = terrain_provider.cache_stats()
        self.map_view.update_terrain_cache_stats(
            t_tiles, t_used, terrain_provider.cache_limit_bytes()
        )

    def _on_link_gone(self):
        """Everything that must happen when the aircraft is no longer there.

        Deliberately one body shared by both ways of losing it - a link
        error and the Disconnect button - because they had drifted apart
        twice already. Each addition went to whichever path was in hand
        and the other quietly fell behind: a dropped radio left the panel
        reading ARMED while the button cleared it properly.
        """
        self._reset_vehicle_state()
        self._fence_clicked = False
        # The parameters belong to the vehicle that has gone. Left on
        # screen they read as this one's, and the next vehicle may not be
        # the same airframe at all.
        self._forget_parameters()
        # Same for what it knew about the ground: the next aircraft may
        # carry terrain data where this one did not, and the worker should
        # stop sampling a position nothing is flying over any more.
        self._vehicle_terrain_at = None
        self._set_terrain_lacking(False)
        self._own_terrain_elev = None
        self.vehicle_terrain_worker.clear()
        # An area being drawn or loaded has nothing to go to any more.
        self.map_view.set_terrain_upload_state("idle")

    # The middle state says what to do about it rather than what it is.
    # "MARGINAL" described the margin; by the time the margin is that
    # thin the only useful thing the box can say is turn back, so it says
    # it. The colour is unchanged - amber, not the green of OK.
    RETURN_HOME_TEXT = {
        "yes": "OK",
        "marginal": "RETURN HOME",
        "no": "NO",
    }

    def _reset_vehicle_state(self):
        """
        Clear the indicators that would be actively wrong once the link is
        gone - the armed state above all, which left alone still reads
        ARMED in red after the vehicle is out of contact, along with the
        flight mode, the EKF/Vibe flags and the pre-arm reason.

        The last telemetry frame itself is deliberately left on screen:
        attitude, speeds, altitude, battery, and the position on the HUD
        and map. After a link loss - which is when this matters - that
        frame is the last thing known about the aircraft, and the position
        in particular is how you go and find it.
        """
        # Until an aircraft is heard again. Both ways of losing it can come
        # through here one after the other, the second with nothing armed.
        self._lost_armed = self._lost_armed or self._armed
        self._save_position()
        self._fix_flown = False
        self._armed = False
        self._ready_to_arm = False
        # Same reason the EKF and Vibe flags go: a strip of green lights
        # for sensors nobody can see any more is worse than blank.
        self.sensor_panel.clear()
        # The estimate is about an aircraft that is still flying. With the
        # link gone the current draw is a stale number that would go on
        # being averaged into a verdict about nothing.
        self._return_home.reset()
        self._battery_pct = "--"
        self.map_view.set_return_home("off", "", "", "")
        self._update_vehicle_state_label()
        self._set_flight_timer_running(False)
        # A flight is closed off by the disarm arriving over telemetry. If
        # the link goes first that never comes, so the accumulator must not
        # simply stay open - the NEXT flight would be added onto this one,
        # counting the gap between them as flight time and the hop between
        # two locations as distance flown.
        #
        # It is not thrown away either. The aircraft may still be flying the
        # same sortie, in which case these figures are half of it. It is set
        # aside, and the next landing offers to include it.
        if self._flight_stats.running:
            self._flight_stats.suspend()
            self._suspended_flights.append(self._flight_stats)
            self._fresh_flight_stats()
            # Anything too old to be part of a current flight is just memory.
            cutoff = time.monotonic() - FlightStats.MERGE_WINDOW_S
            self._suspended_flights = [
                seg for seg in self._suspended_flights if seg.end_time >= cutoff
            ]
        self._seen_disarmed = False   # nothing known about a link not yet up
        # The last telemetry frame stays on screen, but the ETA is not
        # part of it: altitude and position remain true of the moment the
        # link died, where "arriving in 6:40" stops being true the instant
        # it does. Nothing recomputes it either - it is pushed by incoming
        # messages - so left alone it sits there indefinitely.
        self._wp_dist = None
        # Same reasoning as the ETA: with the link down there is no longer
        # a leg being flown that we know of, and a blue waypoint left on
        # the map would keep saying there is.
        self._active_wp_id = -1
        self._mission_seq = 0
        self.map_view.set_active_waypoint(-1)
        self._set_act_ready(False)
        self.map_view.set_eta("")
        self.arm_panel.set_prearm_reason("")
        self.arm_panel.set_armed_state(None)
        self.mode_panel.set_active_mode(None)
        # With the link gone nothing is being sent any more, so a button
        # left lit would be claiming MavGCS is still trying.
        self.mode_panel.set_pending_mode("")
        # Same reasoning: with no aircraft to ask, the button cannot claim
        # to know what TERRAIN_FOLLOW is, and it certainly is not still
        # trying to set it.
        self.map_view.set_terrain_follow(False, False)
        self.horizon.set_ekf_status("white")
        self.horizon.set_vibe_status("white")
        # Stop the terrain radar refreshing off the last known position.
        self.terrain_worker.clear_telemetry()
        # No aircraft, so no height above anything - and the track it
        # flew belongs to that flight, not to whatever connects next.
        self._agl_history.clear()
        self._agl_flown_m = 0.0
        self._agl_last_fix = None
        self._agl_read_at = None
        self.map_view.clear_agl_profile()

    def closeEvent(self, event):
        # First, before anything below has a chance to take long enough
        # for a timer to fire into the middle of it. See _closing.
        self._closing = True
        self._save_position()
        for summary in self.findChildren(FlightSummaryDialog):
            summary.close()
        self._tell_helper("closing")
        if self._helper_window is not None:
            self._helper_window.shut()
        self._voice.shut()
        if self.link is not None:
            self.link.stop()
        self.vehicle_terrain_worker.wind_down()
        self.terrain_worker.stop()
        self.wp_terrain_worker.stop()
        self.vehicle_terrain_worker.stop()
        self.adsb_worker.stop()
        self.tile_server.stop()
        # The update check is a child of this window and gives GitHub
        # fifteen seconds to answer. Quitting inside that window - which
        # is exactly what happens with no network, since the automatic
        # check starts four seconds after launch - left Qt destroying a
        # thread that was still running, and that aborts the process on
        # the way out. Nothing is lost by abandoning the answer.
        self._stop_home_worker()
        checker = getattr(self, "_update_checker", None)
        if checker is not None and checker.isRunning():
            checker.result_ready.disconnect()
            if not checker.wait(2000):
                checker.terminate()
                checker.wait(1000)
        # The Live Video window is a top-level of its own, not a child of
        # this one, so closing the ground station left it on screen and
        # the program running with no ground station in it - the window
        # gone, the process still in the task list, the camera still
        # open. aboutToQuit cannot help: nothing was quitting.
        #
        # shutdown() rather than close(): this window has not hidden yet,
        # so a floating panel still counts as visible and closeEvent
        # would take its early return and leave capture running.
        video = getattr(self, "_video_window", None)
        if video is not None:
            video.shutdown()
            video.close()
        event.accept()


def _selftest(connection_string):
    """
    Headless check that this build can actually open a MAVLink connection,
    run as:  MavGCS.exe --selftest [connection-string]

    Exists because a packaged build can start, draw its whole UI, and still
    be unable to connect at all - pymavlink resolves its dialect through a
    runtime import that a bundler can silently drop. Launching the GUI
    proves nothing about that; this does.

    Results go to a file as well as stdout: the shipped executable is built
    windowed, so it has no console to print to.
    """
    lines = [f"MavGCS {APP_VERSION} self-test", f"connection: {connection_string}"]
    ok = False
    try:
        from pymavlink import mavutil
        from mavlink_link import _open_mavlink_connection

        lines.append(f"pymavlink dialect module: {mavutil.mavlink.__name__}")
        master = _open_mavlink_connection(connection_string)
        lines.append("connection opened OK")
        hb = master.recv_match(type="HEARTBEAT", blocking=True, timeout=10)
        if hb is None:
            lines.append("no heartbeat within 10s (link opened, nothing transmitting)")
        else:
            lines.append(f"heartbeat received from sysid={hb.get_srcSystem()}")
        master.close()
        ok = True
    except Exception as e:
        lines.append(f"FAILED: {type(e).__name__}: {e}")

    lines.append("RESULT: " + ("PASS" if ok else "FAIL"))
    report = "\n".join(lines)

    # Write the log FIRST: it's the part that has to survive, and it's UTF-8
    # so it copes with anything.
    try:
        (data_dir() / "selftest.log").write_text(report, encoding="utf-8")
    except OSError:
        pass

    # Printing is the fragile step. Windows consoles are typically not UTF-8
    # (cp1252 here), and OS error messages arrive in the system language -
    # a Turkish socket error was enough to kill the whole self-test on the
    # print alone, losing the diagnosis it existed to produce.
    try:
        print(report)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        print(report.encode(enc, errors="replace").decode(enc, errors="replace"))
    except OSError:
        pass  # windowed build with no console attached at all

    return 0 if ok else 1


# The screen this layout was drawn for: a 16-inch MacBook Pro, 1792x1120
# points. Every macOS constant in the block at the top of this file was
# chosen against it, and on it the column is right.
DESIGN_SCREEN_POINTS = (1792, 1120)


def _macos_screen_points():
    """The main display's size in points, before Qt exists to be asked.

    Qt could answer this and cannot answer it in time: QT_SCALE_FACTOR is
    read when QGuiApplication is constructed, and constructing one to
    find the screen size is the very thing we need the answer before
    doing. CoreGraphics has no such ordering problem - it is a C call
    against the window server, answerable at any point in the process's
    life.

    Points rather than backing pixels, which is what CGDisplayPixelsWide
    reports for the current mode and the unit every number in the layout
    is written in. A Retina display in its default scaled mode says 1470
    wide, not 2940.

    None when it cannot be had - no display, a headless runner, a
    framework that would not load. The caller then leaves the scale
    alone, which is what this shipped with.
    """
    try:
        import ctypes
        lib = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework"
            "/ApplicationServices")
        lib.CGMainDisplayID.restype = ctypes.c_uint32
        lib.CGDisplayPixelsWide.argtypes = [ctypes.c_uint32]
        lib.CGDisplayPixelsWide.restype = ctypes.c_size_t
        lib.CGDisplayPixelsHigh.argtypes = [ctypes.c_uint32]
        lib.CGDisplayPixelsHigh.restype = ctypes.c_size_t
        display = lib.CGMainDisplayID()
        width = int(lib.CGDisplayPixelsWide(display))
        height = int(lib.CGDisplayPixelsHigh(display))
    except Exception:
        return None
    return (width, height) if width > 0 and height > 0 else None


def display_scale_for(screen_points, design=DESIGN_SCREEN_POINTS):
    """The factor that fits the design screen onto this one, or None.

    One number for both axes, so the picture keeps its shape. The smaller
    of the two ratios, because the larger one would fit the picture to
    the axis it is not constrained by and push the other off the edge.

    None means leave it alone: a screen that IS the design screen, give
    or take a rounding error, would otherwise be scaled by something like
    0.998 and put every widget in the window on a fractional boundary for
    no gain whatever.

    Separate from the call that applies it so the arithmetic can be
    tested off a Mac. It is the part with a wrong answer available to it;
    the rest is a window-server call and an environment variable.
    """
    if not screen_points or min(screen_points) <= 0:
        return None
    scale = min(screen_points[0] / design[0], screen_points[1] / design[1])
    return None if abs(scale - 1.0) < 0.01 else scale


def apply_macos_display_scale():
    """Fit the whole window to this display as one picture, macOS only.

    The column is built out of fixed-height panels above a HUD that
    carries the only stretch factor, so the HUD is the residual: every
    pixel a shorter screen takes comes out of it and nothing else. On a
    13.6-inch Air that leaves 89 points of artificial horizon against 260
    on the 16-inch it was drawn for, with the pitch ladder clipped by the
    data panel - the instrument loses information, not just size. It is
    5 points off its own floor, and the column is 5 points from
    scrolling.

    Tuning individual constants for each screen is the other answer and
    it is the wrong one: it fixes the screens somebody owns and leaves
    the next one broken. Scaling is the only fix that is independent of
    the display. So the layout is treated as a photograph - everything
    keeps its position and its proportion relative to everything else,
    and the whole thing is sized to the screen it is shown on.

    QT_SCALE_FACTOR does this as a real re-layout at a different scale
    rather than a stretched bitmap, so it stays sharp: at 0.82 a 10px
    font is laid out and hinted at 8.2px, not drawn at 10 and squashed.

    One honest limit. This is a FIT, not a four-corner stretch: the
    factor is one number, so the picture keeps its aspect ratio and one
    axis is left with slack rather than being pulled out to the edge.
    A true independent x and y stretch needs the widget tree inside a
    QGraphicsProxyWidget, and QWebEngineView cannot live in a
    QGraphicsScene - the map is one, and so is the FPV view, which sits
    in the HUD's own slot. The slack is not wasted: the layout is still a
    layout, so it goes where leftover height always goes, which is the
    HUD.

    One limit inherent to the mechanism rather than to this code:
    QT_SCALE_FACTOR is process-global and read once, so the factor is
    whatever the main display asked for at startup. Dragging the window
    to a second display of a different size does not rescale it, and a
    display that changes mid-session needs a restart. There is no version
    of this that reacts live - the factor is not a property a running
    QGuiApplication will re-read.

    Returns (factor, screen) applied, or (None, screen) if nothing was
    changed - the screen alongside it so a caller that wants to report
    what happened does not have to ask the window server a second time
    and handle it answering differently. An existing QT_SCALE_FACTOR is
    left alone, so setting it by hand still wins.
    """
    if not MACOS or os.environ.get("QT_SCALE_FACTOR"):
        return None, None
    screen = _macos_screen_points()
    if screen is None:
        return None, None
    scale = display_scale_for(screen)
    if scale is None:
        return None, screen
    os.environ["QT_SCALE_FACTOR"] = "%.4f" % scale
    return scale, screen


def main():
    args = sys.argv[1:]
    if args and args[0] == "--selftest":
        sys.exit(_selftest(args[1] if len(args) > 1 else "udpin:0.0.0.0:14550"))

    connection_string = args[0] if args else "udpin:0.0.0.0:14550"
    # Before QApplication, which is the only moment QT_SCALE_FACTOR is
    # read. Windows never reaches this: apply_macos_display_scale returns
    # immediately off a Mac and sets nothing.
    scale, screen = apply_macos_display_scale()
    if scale is not None:
        print("Display scale %.3f (screen %dx%d points against the "
              "%dx%d this was drawn for)"
              % ((scale,) + screen + DESIGN_SCREEN_POINTS))
    app = QApplication(sys.argv)
    always_dark(app)
    window = MainWindow(connection_string)
    window.keep_position_in(data_dir() / "last_position.json")
    window.showMaximized()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
