""""Ready to fly?": its row in the AI Helper, and its window.

As drawn and agreed on 2026-12-31. What stands in them is worked out in
ready.py. Both only read: there is no button here that reaches the aircraft.
"""

import traceback

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from claude_windows import AMBER, button, panel, words
from conditions import BAD, NONE
from conditions_windows import COLOURS, ConditionsWindow
from ready import Check, before, verdict


class ReadyPanel:
    """The first row of the AI Helper."""

    def __init__(self, window, outer, helper, look, sensors, nearby):
        """`sensors` names the bits of what can be faulty, and `nearby` gives
        the aircraft around what `look` tells of the plane."""
        self.window = window
        self._helper, self._look = helper, look
        self._sensors, self._nearby = sensors, nearby
        self._failed = ""
        inside = panel(outer, "Before takeoff")
        # Its name and the line below it on the left, the button right.
        head = inside.itemAt(0).layout()
        name = head.takeAt(0).widget()
        head.takeAt(0)
        left = QVBoxLayout()
        left.setSpacing(2)
        self.line = QLabel()
        left.addWidget(name)
        left.addWidget(self.line)
        head.addLayout(left, 1)
        head.addWidget(button("Ready to fly?", self.open))

    def open(self):
        self.window.conditions.open(ReadyWindow)

    def look(self, now):
        """(verdict, rows) of this moment."""
        try:
            known = self._look()
            facts = self._helper.watch.facts or {}
            told = before(known, facts.get("flying"))
            if told is not None:
                return told, []
            rows = Check(self._helper, known, known["check"](),
                         self.window.conditions.weather, self._sensors,
                         lambda: self._nearby(known), now).rows()
            told = verdict(rows)
            if self._helper.fault:
                told = BAD, "The helper had a fault", (
                    "Do not go by this check: what stands here may be wrong.")
            return told, rows
        except Exception as exc:
            if self._failed != repr(exc):       # once, not every second
                self._failed = repr(exc)
                traceback.print_exc()
            return (BAD, "MavGCS had a fault here",
                    "Do not go by this check."), []

    def refresh(self, now):
        state, big, _ = self.look(now)[0]
        self.line.setText(big + ("" if big.endswith("?") else "."))
        self.line.setStyleSheet("color: %s;" % COLOURS[state])


class Line:
    """One row of the window: what, how it stands, and a sentence."""

    def __init__(self, inside, first):
        self.rule = None
        if not first:
            self.rule = QFrame()
            self.rule.setFixedHeight(1)
            self.rule.setStyleSheet("background: #2e3136; border: none;")
            inside.addWidget(self.rule)
        row = QHBoxLayout()
        self.name, self.word = QLabel(), QLabel()
        self.name.setObjectName("head")
        row.addWidget(self.name)
        row.addStretch(1)
        row.addWidget(self.word)
        self.text = words()
        self.text.setStyleSheet("color: %s;" % COLOURS[NONE])
        block = QVBoxLayout()
        block.setSpacing(1)
        block.addLayout(row)
        block.addWidget(self.text)
        inside.addLayout(block)

    def tell(self, row):
        self.name.setText(row.name)
        self.word.setText(row.word)
        self.word.setStyleSheet("font-weight: bold; color: %s;"
                                % COLOURS[row.state])
        self.text.setText(row.text)


class ReadyWindow(ConditionsWindow):

    LINES = 11

    def __init__(self, home):
        super().__init__(home, "Ready to fly?")
        outer = self.outer
        frame = QFrame()
        frame.setObjectName("panel")
        inside = QVBoxLayout(frame)
        inside.setContentsMargins(10, 8, 10, 8)
        inside.setSpacing(2)
        self.big, self.small = words(), words()
        self.small.setStyleSheet("color: %s;" % COLOURS[NONE])
        inside.addWidget(self.big)
        inside.addWidget(self.small)
        outer.addWidget(frame)

        self.rows = QFrame()
        self.rows.setObjectName("panel")
        inside = QVBoxLayout(self.rows)
        inside.setContentsMargins(10, 8, 10, 8)
        inside.setSpacing(5)
        self.lines = [Line(inside, not i) for i in range(self.LINES)]
        outer.addWidget(self.rows)

        yours = panel(outer, "Only you can see this")
        yours.setSpacing(2)
        text = words("Control surfaces, propeller, balance, and that nobody "
                     "stands in the way.")
        text.setStyleSheet("color: %s;" % COLOURS[NONE])
        yours.addWidget(text)
        self.trouble = words()
        self.trouble.setStyleSheet("color: %s;" % AMBER)
        self.trouble.hide()
        outer.addWidget(self.trouble)
        outer.addWidget(words(
            "This only reads. It never arms the plane, and never stops you "
            "from arming.", small=True))
        outer.addStretch(1)             # what it is too high goes here
        for label in self.findChildren(QLabel):
            if not label.wordWrap():
                label.setMinimumWidth(1)        # as in the other windows

    def draw(self, now):
        (state, big, small), rows = self._home.window.ready.look(now)
        self.big.setText(big)
        self.big.setStyleSheet("font-size: 18px; font-weight: bold; "
                               "color: %s;" % COLOURS[state])
        self.small.setText(small)
        was = self.rows.isHidden()
        self.rows.setVisible(bool(rows))
        for line, row in zip(self.lines, rows):
            line.tell(row)
        self.trouble.hide()
        self.fit(was != self.rows.isHidden())
