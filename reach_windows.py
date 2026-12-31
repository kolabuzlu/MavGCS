"""Link by distance: its line and button in the AI Helper, and its window.

As drawn and agreed on 2026-12-31. What stands in them is worked out in
reach.py. Both only read: there is no button here that reaches the aircraft.
"""

import time
import traceback

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QVBoxLayout,
                               QWidget)

from claude_windows import AMBER, button, panel, words
from conditions import BAD, CARE, GOOD, NONE
from conditions_windows import COLOURS, ConditionsWindow
from reach import Told, far_words

FAULT = Told(BAD, "MavGCS had a fault here", "Do not go by these figures.",
             "Link by distance had a fault.", BAD)


class ReachLine:
    """Under what is said of the link, in the room that was free there."""

    def __init__(self, window, link, advice, buttons, reach, look):
        self.window, self.reach, self._look = window, reach, look
        self._failed = ""
        # As high as the advice alone was, so that nothing moves.
        room = QWidget()
        room.setMinimumHeight(advice.minimumHeight())
        advice.setMinimumHeight(0)
        inside = QVBoxLayout(room)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(2)
        self.line = QLabel()
        inside.addWidget(advice)
        inside.addWidget(self.line)
        inside.addStretch(1)
        link.addWidget(room)
        buttons.addWidget(button("By distance...", self.open))

    def open(self):
        self.window.conditions.open(ReachWindow)

    def failed(self, fault):
        if self._failed != repr(fault):         # once, not every second
            self._failed = repr(fault)
            traceback.print_exc()

    def told(self, now):
        try:
            known = self._look()
            told = self.reach.told(known["connected"], known["heard_ago"],
                                   now)
            return (told._replace(state=BAD, big="The helper had a fault",
                                  small="What stands here may be wrong.",
                                  line="", line_state=NONE)
                    if self.window._helper.fault else told)
        except Exception as fault:
            self.failed(fault)
            return FAULT

    def refresh(self, now):
        told = self.told(now)
        self.line.setText(told.line)
        self.line.setStyleSheet("color: %s;" % COLOURS[told.line_state])


class Bar(QWidget):
    """This flight as a bar, and a white mark for the flights before."""

    FULL = 40.0                 # percent, from one end to the other
    BACK, MARK = "#2a2d32", "#c9ccd1"

    def __init__(self):
        super().__init__()
        self.setFixedHeight(14)
        self.setMinimumWidth(40)
        self.now = self.before = None
        self.colour = COLOURS[GOOD]

    def tell(self, now, before, colour):
        if (now, before, colour) != (self.now, self.before, self.colour):
            self.now, self.before, self.colour = now, before, colour
            self.update()

    def _at(self, percent):
        return min(1.0, percent / self.FULL) * (self.width() - 2)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.BACK))
        painter.drawRoundedRect(QRectF(0, 2, self.width(), 10), 2, 2)
        if self.now is not None:
            painter.setBrush(QColor(self.colour))
            painter.drawRoundedRect(
                QRectF(0, 2, max(2.0, self._at(self.now)), 10), 2, 2)
        if self.before is not None:
            painter.fillRect(QRectF(round(self._at(self.before)), 0, 2, 14),
                             QColor(self.MARK))


def right(text="", wide=66):
    label = QLabel(text)
    label.setFixedWidth(wide)
    label.setAlignment(Qt.AlignmentFlag.AlignRight
                       | Qt.AlignmentFlag.AlignVCenter)
    return label


class Row(QWidget):
    """One stretch of the way."""

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(8)
        self.name, self.bar = QLabel(), Bar()
        self.name.setFixedWidth(62)
        self.now, self.before = right(), right()
        row.addWidget(self.name)
        row.addWidget(self.bar, 1)
        row.addWidget(self.now)
        row.addWidget(self.before)

    @staticmethod
    def _percent(value):
        # Not rounded up to a limit that it is still below.
        return ("\u2013" if value is None else
                "<1 %" if 0 < value < 1 else
                "%d %%" % (value if value < 10 else round(value)))

    def tell(self, row, good, weak):
        low, high, now, before, here = row
        self.name.setText("%d\u2013%d km" % (low, high))
        self.name.setStyleSheet("font-weight: bold;" if here else "")
        colour = COLOURS[NONE if now is None else
                         GOOD if now < good else CARE]
        self.bar.tell(now, before, colour)
        self.now.setText(
            ("here" if now is None else self._percent(now) + " here")
            if here else self._percent(now))
        self.now.setStyleSheet("color: %s;" % colour)
        self.before.setText(self._percent(before))
        self.before.setStyleSheet("color: %s;" % COLOURS[
            CARE if before is not None and before >= weak else NONE])


class ReachWindow(ConditionsWindow):

    READS = False               # nothing is asked of the aircraft for it
    SURE_S = 5.0                # for the second press

    def __init__(self, home):
        super().__init__(home, "Link by distance")
        outer = self.outer
        self._reach = home.window.reach.reach
        self._sure_until = 0.0
        frame = QFrame()
        frame.setObjectName("panel")
        inside = QVBoxLayout(frame)
        inside.setContentsMargins(10, 8, 10, 8)
        inside.setSpacing(2)
        self.big, self.small = words(), words()
        self.small.setStyleSheet("color: %s;" % COLOURS[NONE])
        # Room for two lines, so that nothing below it jumps in flight.
        self.small.setMinimumHeight(34)
        self.small.setAlignment(Qt.AlignmentFlag.AlignTop
                                | Qt.AlignmentFlag.AlignLeft)
        inside.addWidget(self.big)
        inside.addWidget(self.small)
        outer.addWidget(frame)

        self.lost = QFrame()
        self.lost.setObjectName("panel")
        inside = QVBoxLayout(self.lost)
        inside.setContentsMargins(10, 8, 10, 8)
        inside.setSpacing(1)
        head = QHBoxLayout()
        head.setSpacing(8)
        name = QLabel("Messages lost")
        name.setObjectName("head")
        head.addWidget(name)
        head.addStretch(1)
        for text in ("This flight", "Before"):
            label = right(text)
            label.setStyleSheet("color: %s;" % COLOURS[NONE])
            head.addWidget(label)
        inside.addLayout(head)
        self.rows = [Row() for _ in range(self._reach.MOST)]
        for row in self.rows:
            inside.addWidget(row)
        self.key = words(small=True)
        inside.addWidget(self.key)
        outer.addWidget(self.lost)

        self.far = QFrame()
        self.far.setObjectName("panel")
        inside = QVBoxLayout(self.far)
        inside.setContentsMargins(10, 8, 10, 8)
        inside.setSpacing(4)
        self.farthest = []
        for text in ("Farthest with a good link today",
                     "Farthest you have flown from here"):
            row = QHBoxLayout()
            value = QLabel()
            row.addWidget(QLabel(text))
            row.addStretch(1)
            row.addWidget(value)
            inside.addLayout(row)
            self.farthest.append(value)
        outer.addWidget(self.far)

        inside = panel(outer, "Remembered")
        head = inside.itemAt(0).layout()
        name = head.takeAt(0).widget()
        head.takeAt(0)
        left = QVBoxLayout()
        left.setSpacing(2)
        self.kept = words()
        self.kept.setStyleSheet("color: %s;" % COLOURS[NONE])
        left.addWidget(name)
        left.addWidget(self.kept)
        head.addLayout(left, 1)
        self.forget_btn = button("Forget them", self._forget)
        self.forget_btn.setFixedWidth(96)
        head.addWidget(self.forget_btn)

        self.trouble = words()
        self.trouble.setStyleSheet("color: %s;" % AMBER)
        self.trouble.hide()
        outer.addWidget(self.trouble)
        outer.addWidget(words(
            "This only reads. Distances count from home. What is remembered "
            "stays on this computer.", small=True))
        outer.addStretch(1)             # what it is too high goes here
        for label in self.findChildren(QLabel):
            if not label.wordWrap() and label.minimumWidth() == 0:
                label.setMinimumWidth(1)        # as in the other windows

    def _forget(self):
        """Gone is gone, so it takes a second press."""
        now = time.monotonic()
        if now < self._sure_until:
            self._sure_until = 0.0
            self._reach.forget()
        else:
            self._sure_until = now + self.SURE_S
        self._home.second()

    def draw(self, now):
        line, reach = self._home.window.reach, self._reach
        told = line.told(now)
        try:
            table = reach.table()
            far = reach.today("good"), reach.farthest()
            count, simulated = reach.remembered()
        except Exception as fault:
            line.failed(fault)
            told, table, far, count, simulated = FAULT, [], (None, None), 0, 0
        self.big.setText(told.big)
        self.big.setStyleSheet("font-size: 18px; font-weight: bold; "
                               "color: %s;" % COLOURS[told.state])
        self.small.setText(told.small)
        was = [part.isHidden() for part in [self.lost] + self.rows]
        self.lost.setVisible(bool(table))
        quality = self._home.window._helper.quality
        for i, row in enumerate(self.rows):
            row.setVisible(i < len(table))
            if i < len(table):
                row.tell(table[i], quality.GOOD_PCT, quality.WEAK_PCT)
        self.key.setText("Bar: this flight." + (
            " White mark: your flights before."
            if any(r[3] is not None for r in table) else ""))
        for label, metres in zip(self.farthest, far):
            label.setText("\u2013" if metres is None else far_words(metres))
        self.kept.setText(
            "%d flight%s from this place%s." % (
                count, "" if count == 1 else "s",
                ", in the simulator" if simulated else "") if count else
            "Nothing yet. This flight is kept when it ends." if reach.flying
            else "Nothing yet. A flight is kept when it ends.")
        if not count:
            self._sure_until = 0.0
        self.forget_btn.setEnabled(bool(count))
        self.forget_btn.setText("Press again" if now < self._sure_until
                                else "Forget them")
        self.trouble.hide()
        self.fit(was != [part.isHidden() for part in [self.lost] + self.rows])
