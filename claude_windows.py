"""What Claude shows in the AI Helper: its panel, and the windows behind it.

Nothing here opens by itself but the answer to a question the pilot has
asked, and that does not take the keyboard away from the main window. None
of them blocks it.
"""

import html
import re
import time
import traceback

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QScrollArea,
                               QVBoxLayout)

import claude_online as online

GREEN, AMBER, RED, GREY = "#7ddc7d", "#e6a23c", "#ff8080", "#9aa4ad"
AS_BEFORE = " Everything else works as before."
WHAT, FLIGHT = "What happened?", "Flight report"

STYLE = """
    QCheckBox { color: #e6e6e6; font-size: 12px; }
    QLineEdit, QComboBox { background: #2b2d31; color: #e6e6e6;
        border: 1px solid #55595f; border-radius: 4px; padding: 4px 6px;
        font-size: 12px; }
    QComboBox QAbstractItemView { background: #2b2d31; color: #e6e6e6;
        selection-background-color: #474b51; }
    QPlainTextEdit { background: #202225; color: #d5d9dd;
        border: 1px solid #3a3d42; border-radius: 6px;
        font-family: Consolas, Menlo, monospace; font-size: 11px;
        padding: 6px; }
    QScrollBar:vertical { background: transparent; width: 9px; margin: 0; }
    QScrollBar::handle:vertical { background: #6b7178; border-radius: 3px;
        min-height: 24px; margin: 0 1px 0 2px; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0; }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: transparent; }
"""


def panel(outer, title, stretch=0):
    """A frame with a heading; what comes back is the layout inside it."""
    frame = QFrame()
    frame.setObjectName("panel")
    inside = QVBoxLayout(frame)
    inside.setContentsMargins(10, 8, 10, 8)
    inside.setSpacing(6)
    row = QHBoxLayout()
    head = QLabel(title)
    head.setObjectName("head")
    row.addWidget(head)
    row.addStretch(1)
    inside.addLayout(row)
    outer.addWidget(frame, stretch)
    return inside


def words(text="", small=False, rich=False):
    """A label for reading. Plain, unless it was written here: nothing that
    came over the internet or from the aircraft is ever taken for HTML."""
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.RichText if rich
                        else Qt.TextFormat.PlainText)
    label.setText(text)
    label.setWordWrap(True)
    if small:
        label.setObjectName("small")
    return label


def button(text, pressed):
    made = QPushButton(text)
    made.setAutoDefault(False)          # Enter must not press it
    made.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    made.clicked.connect(lambda: pressed())
    return made


def as_html(answer):
    """Claude's text, with its **bold** and its lists. All else in it is
    shown as it stands."""
    out = []
    for line in answer.replace("\r", "").split("\n"):
        line = html.escape(line.strip())
        line = re.sub(r"^#+ +(.+)$", r"<b>\1</b>", line)
        line = re.sub(r"^[-*] +", "- ", line)
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        out.append(line)
    text = "<br>".join(out)
    return re.sub(r"(?:<br>){3,}", "<br><br>", text)


def as_text(answer):
    return re.sub(r"\*\*(.+?)\*\*", r"\1", answer)


class ClaudePanel:
    """The panel at the bottom of the AI Helper."""

    def __init__(self, window, outer, claude, helper, look):
        self._window = window
        self.claude = claude
        self._helper = helper
        self._look = look
        self._answer = self._sent = self._set_up = None
        self._says = ""         # why a press did not lead to a question
        inside = panel(outer, "Claude")
        self.state = QLabel()
        inside.itemAt(0).layout().addWidget(self.state)
        self.line = words()
        inside.addWidget(self.line)
        row = QHBoxLayout()
        self.what_btn = button(WHAT, lambda: self.ask(WHAT))
        self.flight_btn = button(FLIGHT, lambda: self.ask(FLIGHT))
        self.set_up_btn = button("Set up...", self.open_set_up)
        row.addWidget(self.what_btn)
        row.addWidget(self.flight_btn)
        row.addStretch(1)
        row.addWidget(self.set_up_btn)
        inside.addLayout(row)

    # ---- asking ----

    def text_for(self, title, now):
        """What would be sent, or None if there is nothing to tell."""
        helper = self._helper
        known = dict(self._look())
        known["lost"] = helper.quality.lost(now)
        known["links"] = helper.quality.links
        known["reduced"] = helper.screen.reduced
        build = (online.what_happened if title == WHAT
                 else online.flight_report)
        return build(helper.flight, helper.log.orders, known, now)

    def ask(self, title):
        now = time.monotonic()
        self._says = ""
        try:
            text = self.text_for(title, now)
            if text is not None:
                self.claude.ask(title, text)
        except Exception as fault:
            traceback.print_exc()
            self._says = ("MavGCS had a fault (%s), so Claude was not asked."
                          % type(fault).__name__)
        else:
            if text is None:
                self._says = (
                    "Nothing was heard of a plane in the last 5 minutes."
                    if title == WHAT else "No flight yet: the plane was not "
                    "armed since MavGCS was opened.")
        self.refresh(now)

    def refresh(self, now):
        """Once a second, while the window is open."""
        claude = self.claude
        answered = claude.look(now)
        if answered is not None:
            self.show_answer(answered)
        asked = claude.question
        if not claude.on:
            state, colour = "Off", GREY
            line = "Claude is off. Nothing is sent to the internet."
        elif asked is not None:
            state, colour = "Asking... %.0f s" % asked.waited(now), AMBER
            line = "Claude is reading what happened. Fly on as usual."
        elif not claude.has_key:
            state, colour = "No key", AMBER
            line = "Claude needs your own API key. Type it in under Set up."
        elif self._says:
            state, colour, line = "Not asked", AMBER, self._says
        elif claude.problem:
            state, colour = "No answer", AMBER
            line = claude.problem + AS_BEFORE
        else:
            state, colour = "Ready", GREEN
            answers, cents = claude.today()
            line = "Asks only when you press."
            if cents:
                line += " Today: %d answer%s, %s." % (
                    answers, "" if answers == 1 else "s",
                    online.money(cents))
        self.state.setText(state)
        self.state.setStyleSheet("font-weight: bold; color: %s;" % colour)
        self.line.setText(line)
        ready = claude.on and claude.has_key and asked is None
        self.what_btn.setEnabled(ready)
        self.flight_btn.setEnabled(ready)

    # ---- its windows ----

    def show_answer(self, answered):
        if self._answer is None:
            self._answer = AnswerWindow(self._window, self.show_sent)
        self._answer.tell(answered)
        appear(self._answer, self._window)

    def show_sent(self, text, heading):
        if self._sent is None:
            self._sent = SentWindow(self._window)
        self._sent.tell(text, heading)
        appear(self._sent, self._window)

    def open_set_up(self):
        if self._set_up is None or not self._set_up.isVisible():
            self._set_up = SetUpWindow(self._window, self.claude,
                                       self.show_example, self._changed)
        self._says = ""
        appear(self._set_up, self._window)
        self._set_up.activateWindow()

    def _changed(self):
        self.refresh(time.monotonic())

    def show_example(self, model):
        """What would be sent this moment; with nothing known, an example."""
        text = self.text_for(WHAT, time.monotonic())
        heading = "This would be sent now, word for word"
        if text is None:
            text = example()
            heading = "An example of what is sent, word for word"
        self.show_sent(online.Question(WHAT, text, model).sent(), heading)

    def shut(self):
        """MavGCS closes."""
        self.claude.drop()
        for window in (self._answer, self._sent, self._set_up):
            if window is not None:
                window.close()


def appear(window, over):
    """Shown over the AI Helper, on the screen, and without the keyboard:
    the pilot may be typing a height in the main window just then."""
    if not window.isVisible():
        place = over.frameGeometry().topLeft()
        screen = over.screen().availableGeometry()
        size = window.size()
        window.move(
            max(screen.left(), min(place.x() + 12,
                                   screen.right() - size.width() - 16)),
            max(screen.top(), min(place.y() + 36,
                                  screen.bottom() - size.height() - 40)))
    window.show()
    window.raise_()


class Child(QDialog):
    """A window of the AI Helper. It has its looks from there."""

    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet(STYLE)
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(10, 10, 10, 10)
        self.outer.setSpacing(8)


class AnswerWindow(Child):

    WIDE, HIGH = 440, 460       # of the window; of the text, at the most

    def __init__(self, parent, show_sent):
        super().__init__(parent, "Claude")
        self.setMinimumWidth(380)
        self._answered = None
        inside = panel(self.outer, "", 1)
        self.head = inside.itemAt(0).layout().itemAt(0).widget()
        self.text = words(rich=True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignTop
                               | Qt.AlignmentFlag.AlignLeft)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.text)
        inside.addWidget(self.scroll, 1)
        self.note = words()
        self.note.setStyleSheet("color: %s;" % AMBER)
        inside.addWidget(self.note)
        self.asked = words(small=True)
        inside.addWidget(self.asked)
        self.outer.addWidget(words(
            "Claude can be wrong. It only explains: it cannot do anything to "
            "the plane.", small=True))
        row = QHBoxLayout()
        row.addWidget(button("See what was sent", lambda: show_sent(
            self._answered.sent(), "This is all that was sent, word for "
            "word")))
        row.addWidget(button("Copy", self.copy))
        row.addStretch(1)
        row.addWidget(button("Close", self.close))
        self.outer.addLayout(row)

    def tell(self, answered):
        self._answered = answered
        self.head.setText(answered.title + (
            "  (last 5 minutes)" if answered.title == WHAT else ""))
        self.text.setText(as_html(answered.answer))
        self.note.setText(answered.note)
        self.note.setVisible(bool(answered.note))
        self.asked.setText("Asked %s  -  %s  -  %s" % (
            answered.clock, answered.answered_by.name,
            online.money(answered.cents())))
        self.scroll.verticalScrollBar().setValue(0)
        if not self.isVisible():
            # As high as the answer needs. A long one is scrolled.
            high = self.text.heightForWidth(self.WIDE - 56) + 8
            self.scroll.setMinimumHeight(min(high, self.HIGH))
            self.outer.invalidate()
            self.resize(self.WIDE, max(
                self.outer.totalMinimumHeightForWidth(self.WIDE),
                self.outer.totalMinimumSize().height()))
            self.scroll.setMinimumHeight(60)

    def copy(self):
        answered = self._answered
        QApplication.clipboard().setText("%s\n\n%s\n%s\n%s" % (
            self.head.text(), as_text(answered.answer),
            "\n" + answered.note if answered.note else "",
            self.asked.text()))


class SentWindow(Child):

    def __init__(self, parent):
        super().__init__(parent, "What is sent to Claude")
        self.head = words()
        self.head.setObjectName("head")
        self.outer.addWidget(self.head)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMinimumSize(420, 430)
        self.outer.addWidget(self.text, 1)
        self.outer.addWidget(words(
            "Your key goes along as the login. Anthropic normally deletes "
            "what was sent and answered within 30 days, and does not train "
            "on it.", small=True))
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Close", self.close))
        self.outer.addLayout(row)
        self.resize(self.sizeHint())

    def tell(self, text, heading):
        self.head.setText(heading)
        self.text.setPlainText(text)


class SetUpWindow(Child):

    KEPT = "\u25cf" * 22        # a key is there; it is never shown again

    def __init__(self, parent, claude, show_example, changed):
        super().__init__(parent, "Set up Claude")
        self.setFixedWidth(440)
        self._claude = claude
        self._changed = changed
        self._test = None

        inside = panel(self.outer, "Claude (online)")
        self.use = QCheckBox("Use Claude")
        self.use.setChecked(claude.on)
        inside.addWidget(self.use)
        inside.addWidget(words("Off unless you tick this. Even then it asks "
                               "only when you press a button.", small=True))

        inside = panel(self.outer, "Your own API key")
        row = QHBoxLayout()
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setMaxLength(400)
        self.key.textEdited.connect(lambda: self.tell(""))
        self.test_btn = button("Test", self.test)
        self.remove_btn = button("Remove", self.remove)
        row.addWidget(self.key, 1)
        row.addWidget(self.test_btn)
        row.addWidget(self.remove_btn)
        inside.addLayout(row)
        inside.addWidget(words(
            "From platform.claude.com. You type it here yourself. "
            + claude.keys.where(), small=True))
        self.said = words()
        inside.addWidget(self.said)

        inside = panel(self.outer, "Which Claude")
        self.model = QComboBox()
        for model in online.MODELS:
            self.model.addItem("%s - %s" % (model.name, model.said), model.id)
        self.model.setCurrentIndex(online.MODELS.index(claude.model))
        self.model.currentIndexChanged.connect(self._show_cost)
        inside.addWidget(self.model)
        self.cost = words(small=True)
        inside.addWidget(self.cost)

        inside = panel(self.outer, "What leaves this computer when you press")
        inside.addWidget(words(
            '<table cellspacing="0" cellpadding="2">'
            '<tr><td><b style="color:%s">Sent</b></td><td width="16"></td>'
            '<td><b style="color:%s">Never sent</b></td></tr>' % (GREEN, RED)
            + "".join("<tr><td>%s</td><td></td><td>%s</td></tr>" % pair
                      for pair in (
                          ("link quality", "coordinates, home, waypoints"),
                          ("your commands and their results",
                           "your name or email"),
                          ("the plane's own messages",
                           "parameters, video, map"),
                          ("mode, height, speed, battery,<br>distance from "
                           "home", "aircraft nearby")))
            + "</table>", rich=True))

        row = QHBoxLayout()
        row.addWidget(button("See an example",
                             lambda: show_example(self._chosen())))
        row.addStretch(1)
        row.addWidget(button("Cancel", self.close))
        self.ok_btn = button("OK", self.take)
        row.addWidget(self.ok_btn)
        self.outer.addLayout(row)
        self.key.returnPressed.connect(self.take)

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._look_at_test)
        self._show_cost()
        self._show_key()
        self.tell("")

    def _chosen(self):
        return online.MODELS[self.model.currentIndex()]

    def _show_cost(self):
        model = self._chosen()
        self.cost.setText(
            "%s %s.  %s: %s.\nCheaper: Sonnet 5.6 (about half), Haiku 5.5 "
            "(under 1 cent)." % (WHAT, model.what, FLIGHT, model.flight))

    def _show_key(self):
        kept = self._claude.has_key
        self.key.setPlaceholderText(self.KEPT if kept
                                    else "Type or paste your key here")
        self.remove_btn.setEnabled(kept)

    def tell(self, text, colour=AMBER):
        self.said.setText(text)
        self.said.setStyleSheet("color: %s;" % colour)
        self.said.setVisible(bool(text))
        self.adjustSize()

    def _typed(self):
        """The key in the field; None if it is no key; "" if it is empty."""
        text = self.key.text().strip()
        return (online.proper_key(text) or None) if text else ""

    # ---- the buttons ----

    def test(self):
        key = self._typed()
        if key == "":
            key = self._claude.keys.read()
        if not key:
            self.tell("Type your key first." if key == "" else
                      "That does not look like a key. Copy all of it.")
            return
        self.test_btn.setEnabled(False)
        self.tell("Asking whether the key works. This costs nothing.", GREY)
        self._test = online.KeyTest(key, self._chosen())
        self._timer.start()

    def _look_at_test(self):
        test = self._test
        if test is None or not test.done:
            return
        self._timer.stop()
        self._test = None
        self.test_btn.setEnabled(True)
        self.tell(test.said, GREEN if test.good else AMBER)

    def remove(self):
        gone = self._claude.remove_key()
        self.key.clear()
        self._show_key()
        self.tell("The key is removed from this computer." if gone else
                  "Windows did not remove the key.",
                  GREEN if gone else RED)
        self._changed()

    def take(self):
        """OK."""
        key = self._typed()
        if key is None:
            self.tell("That does not look like a key. Copy all of it.")
            return
        if self.use.isChecked() and not key and not self._claude.has_key:
            self.tell("Type your key first, or take the tick away.")
            return
        kept = self._claude.set_up(self.use.isChecked(), self._chosen(), key)
        self.key.clear()
        self._changed()
        if not kept:
            self._show_key()
            self.tell("Windows did not keep the key. It works until MavGCS "
                      "is closed.")
            return
        self.close()

    def closeEvent(self, event):
        self._timer.stop()
        self._test = None
        self.key.clear()
        super().closeEvent(event)


def example():
    """What a question looks like, with a plane that never was: built by the
    same hand as the real one."""
    class Order:
        def __init__(self, at, clock, title, said):
            self.at, self.clock, self.title, self.said = at, clock, title, said

    log = online.FlightLog()
    clock = [""]
    log.clock = lambda: clock[0]

    def at(when, tell, *what):
        minute, second = divmod(37 * 60 + when - 100, 60)
        clock[0] = "08:%02d:%02d" % (minute, second)
        tell(*what + (when,))

    at(105, log.on_vehicle, "LOITER", False)
    at(109, log.on_vehicle, "TAKEOFF", False)
    at(110, log.on_vehicle, "TAKEOFF", True)
    at(111, log.on_text, "Takeoff to 150m for 250.0m heading 61.0")
    at(126, log.on_vehicle, "GUIDED", True)
    at(160, log.on_text, "Set airspeed 23 m/s")
    for when, height, away, lost in ((260, 748, 2900, 64),
                                     (311, 752, 3300, 81)):
        for name, value in (("height", height), ("away", away),
                            ("speed", 23), ("percent", 75)):
            at(when, log.on_reading, name, value)
        at(when, log.on_second, lost, ())
    orders = [Order(249, "08:39:29", "Fly to a point, 752 m",
                    "Confirmed by the plane"),
              Order(110, "08:37:10", "ARM", "Confirmed by the plane"),
              Order(109, "08:37:09", "Mode TAKEOFF",
                    "Confirmed by the plane")]
    return online.what_happened(log, orders, {
        "connected": True, "heard_ago": 0.1, "lost": 81.0}, 311)
