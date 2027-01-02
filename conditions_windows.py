"""The Weather and the Battery window, and their panel in the AI Helper.

As drawn and agreed on 2026-12-30. They show what conditions.Watch knows,
once a second, and change nothing in the aircraft. The weather is asked for
only by a button, and Claude too.
"""

import time
import traceback

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (QAbstractSpinBox, QCheckBox, QDoubleSpinBox,
                               QHBoxLayout, QLabel, QVBoxLayout, QWidget)

from claude_windows import (AMBER, GREEN, GREY, RED, Child, appear, button,
                            free_height, panel, words)
from conditions import (BAD, CARE, FOG, GOOD, HEIGHTS, ICE, KMH, NONE,
                        SHOWN_HEIGHTS, SNOW, STORM, clock_of, in_words)
from weather_online import Weather

OPINION = "Weather and battery"
COLOURS = {NONE: GREY, GOOD: GREEN, CARE: AMBER, BAD: RED}
WIDE = 440


def coloured(text, state):
    return '<span style="color:%s">%s</span>' % (COLOURS[state], text)


def table(head, rows):
    return ('<table width="100%%" cellspacing="0" cellpadding="3"><tr>%s'
            '</tr>%s</table>' % (
                "".join('<td><span style="color:%s">%s</span></td>' % (GREY, h)
                        for h in head),
                "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in r)
                        for r in rows)))


def minutes(seconds):
    whole = round(seconds / 60.0)
    return "about %d min" % whole if whole else "less than a minute"


class Voice:
    """The computer's own voice, in English. Nothing goes over the internet
    for it. It is not even looked for before the first word."""

    def __init__(self, engines=None):
        self._engines = engines
        self._speech = None
        self.problem = ""

    def say(self, text):
        """Said after what is being said already, not in its middle."""
        try:
            if self._speech is None:
                self._speech = self._find()
            if self._speech is not None:
                self.problem = ""
                self._speech.enqueue(text)
        except Exception as fault:
            self.problem = ("This computer cannot say it aloud (%s)."
                            % type(fault).__name__)

    def _find(self):
        from PySide6.QtCore import QLocale
        from PySide6.QtTextToSpeech import QTextToSpeech
        names = self._engines
        if names is None:
            first = QTextToSpeech().engine()
            names = [first] + [n for n in QTextToSpeech.availableEngines()
                               if n not in (first, "mock")]
        for name in names:
            speech = QTextToSpeech(name)
            english = [l for l in speech.availableLocales()
                       if l.language() == QLocale.Language.English]
            if not english or speech.state() == QTextToSpeech.State.Error:
                continue
            if speech.locale().language() != QLocale.Language.English:
                speech.setLocale(english[0])
            speech.errorOccurred.connect(self._failed)
            return speech
        self.problem = ("This computer has no English voice, so nothing can "
                        "be said aloud.")
        return None

    def _failed(self, _reason, text):
        self.problem = "Not said aloud: %s" % (text or "the voice failed")

    def shut(self):
        """MavGCS closes, and a fault here must not keep it from that."""
        speech, self._speech = self._speech, None
        try:
            if speech is not None:
                speech.stop()
        except Exception:
            traceback.print_exc()


class Tiles:
    """Figures side by side, each under its name."""

    def __init__(self, inside, count):
        row = QHBoxLayout()
        inside.addLayout(row)
        self._pairs = []
        for _ in range(count):
            column = QVBoxLayout()
            column.setSpacing(0)
            caption, value = QLabel(), QLabel()
            caption.setObjectName("small")
            value.setStyleSheet("font-size: 16px;")
            column.addWidget(caption)
            column.addWidget(value)
            row.addLayout(column, 1)
            self._pairs.append((caption, value))

    def show(self, *told):
        for (caption, value), (name, text) in zip(self._pairs, told):
            caption.setText(name)
            value.setText(text)


class Head:
    """A panel with a word on its state, top right."""

    def __init__(self, outer, title):
        self.inside = panel(outer, title)
        row = self.inside.itemAt(0).layout()
        self.title = row.itemAt(0).widget()
        self.word = QLabel()
        row.addWidget(self.word)

    def tell(self, word, state):
        self.word.setText(word)
        self.word.setStyleSheet("font-weight: bold; color: %s;"
                                % COLOURS[state])


class ConditionsWindow(Child):
    """What the two windows share: their size, and their second."""

    READS = True        # open, it has settings read from the aircraft

    def __init__(self, home, title):
        super().__init__(home.window, title, "fixed")
        self._home = home
        self._asked_claude = False
        self.setFixedWidth(WIDE)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._home.second)

    def add_foot(self, *left):
        """Trouble, and the row of buttons at the bottom."""
        self.outer.addStretch(1)        # what it is too high goes here
        self.trouble = words()
        self.trouble.setStyleSheet("color: %s;" % AMBER)
        self.trouble.hide()
        self.outer.addWidget(self.trouble)
        row = QHBoxLayout()
        for made in left:
            row.addWidget(made)
        self.claude_btn = button("Ask Claude", self.ask_claude)
        row.addWidget(self.claude_btn)
        row.addStretch(1)
        row.addWidget(button("Close", self.close))
        self.outer.addLayout(row)
        for label in self.findChildren(QLabel):
            if not label.wordWrap():
                # With a wide font it gives way. Else the panel around it
                # counts as wider than the window, and too low with that.
                label.setMinimumWidth(1)

    def ask_claude(self):
        self._asked_claude = True
        self._home.ask_claude()

    def draw_foot(self, trouble=""):
        claude = self._home.claude
        self.claude_btn.setVisible(claude is not None)
        if claude is not None:
            waits = claude.claude.question is not None
            self.claude_btn.setText("Claude reads..." if waits
                                    else "Ask Claude")
            self.claude_btn.setEnabled(claude.ready())
            self.claude_btn.setToolTip(
                "" if claude.ready() or waits else
                "Claude is off, or has no key: see Set up in the AI Helper.")
            if self._asked_claude and not trouble:
                trouble = claude.trouble()
        self.trouble.setText(trouble)
        self.trouble.setVisible(bool(trouble))

    def fit(self, anew=False):
        """As high as it needs. It grows with a longer sentence, and does
        not shrink again under the hand of the pilot."""
        # Its texts have changed, and Qt goes by the heights they had: the
        # innermost first, or the outer ones take over the old.
        for part in reversed(self.findChildren(QWidget)):
            if part.layout() is not None:
                part.layout().invalidate()
                part.updateGeometry()
        self.outer.invalidate()
        high = min(max(self.outer.totalHeightForWidth(WIDE),
                       self.outer.totalMinimumSize().height()),
                   free_height(self))
        if anew or high > self.height():
            self.setFixedHeight(high)

    def showEvent(self, event):
        super().showEvent(event)
        self._asked_claude = False
        if self.READS:
            self._home.opened()
        self.fit(True)
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)
        self._home.closed()


class WeatherWindow(ConditionsWindow):

    def __init__(self, home):
        super().__init__(home, "Weather")
        outer = self.outer
        self.top = Head(outer, "Weather where the plane is")
        self.says = words(rich=True)
        self.top.inside.addWidget(self.says)
        self.get_btn = button("Get the weather", self._home.ask_weather)
        row = QHBoxLayout()
        row.addWidget(self.get_btn)
        row.addStretch(1)
        self.top.inside.addLayout(row)

        self.before = QWidget()
        inside = QVBoxLayout(self.before)
        inside.setContentsMargins(0, 0, 0, 0)
        leaves = panel(inside, "What leaves this computer when you press")
        leaves.addWidget(words(
            '<table cellspacing="0" cellpadding="2">'
            '<tr><td><b style="color:%s">Sent to Open-Meteo.com</b></td>'
            '<td width="24"></td>'
            '<td><b style="color:%s">Never sent</b></td></tr>' % (GREEN, RED)
            + "".join("<tr><td>%s</td><td></td><td>%s</td></tr>" % pair
                      for pair in (
                          ("the place, rounded to about 10 km",
                           "the exact place"),
                          ("&nbsp;", "your name, email or key"),
                          ("&nbsp;", "anything about the plane")))
            + "</table>", rich=True))
        leaves.addWidget(words(
            "It is a free weather service. It may keep the rounded place in "
            "its logs for up to 90 days. Claude never gets the place, only "
            "the weather figures.", small=True))
        outer.addWidget(self.before)

        self.after = QWidget()
        inside = QVBoxLayout(self.after)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(8)
        hours = panel(inside, "The next hours  (km/h)")
        self.hours = words(rich=True)
        hours.addWidget(self.hours)
        self.rule = words(small=True)
        hours.addWidget(self.rule)
        heights = panel(inside, "Wind by height, now  (km/h)")
        self.heights = words(rich=True)
        heights.addWidget(self.heights)
        self.above = words(small=True)
        heights.addWidget(self.above)
        self.measured = words(rich=True)
        heights.addWidget(self.measured)
        self.asked = words(small=True)
        inside.addWidget(self.asked)
        outer.addWidget(self.after)

        self.again_btn = button("Ask again", self._home.ask_weather)
        self.add_foot(self.again_btn)

    def draw(self, now):
        watch, weather = self._home.watch, self._home.weather
        forecast, asked = watch.forecast, weather.asked
        usable = watch.in_use() is not None
        was = self.after.isHidden()
        place = self._home.place()
        # Not heard now, or another one connected and not placed yet.
        last = forecast is not None and (forecast.last_place
                                         or place is None or place[2])
        self.top.title.setText("Weather where the plane was last" if last
                               else "Weather where the plane is")
        state, word, main, rest = watch.weather(now)
        if asked is not None:
            self.top.tell("Asking... %.0f s" % asked.waited(now), CARE)
        elif weather.problem and forecast is None:
            self.top.tell("No answer", CARE)
        else:
            self.top.tell(word, state)
        trouble = weather.problem and weather.problem + (
            " Everything else works as before.")
        if forecast is None:
            # What the plane measures may be a reason not to fly by itself.
            self.says.setText((main and "<b>%s</b><br>" % main) + (
                "Nothing is asked by itself. Press the button and MavGCS gets "
                "the forecast for the next hours." if place is not None else
                "Where the plane is, is not known yet, so there is no place "
                "to ask for."))
        else:
            self.says.setText("<b>%s</b> %s" % (main, rest))
        ready = asked is None and place is not None
        self.get_btn.setVisible(forecast is None)
        self.get_btn.setEnabled(ready)
        self.again_btn.setVisible(forecast is not None)
        self.again_btn.setEnabled(ready)
        self.before.setVisible(forecast is None)
        self.after.setVisible(usable)
        if usable:
            self._draw_forecast(forecast, watch, now)
        self.draw_foot(trouble)
        self.claude_btn.setVisible(self._home.claude is not None
                                   and forecast is not None)
        self.fit(was != self.after.isHidden())

    def _draw_forecast(self, forecast, watch, now):
        height, cruise = watch.height(), watch.cruise()
        takeoff = (watch.facts or {}).get("takeoff")
        rows = []
        for when, wind, hour, state in forecast.rows(height, cruise,
                                                     time.time(), takeoff):
            also = next((name for codes, name in (
                (STORM, "storm"), (ICE, "ice"), (SNOW, "snow"), (FOG, "fog"))
                if hour.code in codes), "")
            rain = "-" if hour.rain is None else "%.0f %%" % hour.rain
            rows.append((
                "now" if when is None else clock_of(when),
                "-" if wind is None else "%.0f" % (wind * KMH),
                "-" if hour.gust is None else "%.0f" % (hour.gust * KMH),
                rain + (", " + also if also else ""),
                "-" if wind is None or not cruise
                else "%.0f" % (max(0.0, cruise - wind) * KMH),
                coloured({GOOD: "Good", CARE: "Take care", BAD: "Better not",
                          NONE: "-"}[state], state)))
        self.hours.setText(table((
            "", "Wind<br>at %d m" % height, "Gusts at<br>the ground",
            "Rain<br>&nbsp;", "Your speed<br>against it", ""), rows))
        self.rule.setText(
            "Your plane cruises at %.0f km/h. Take care: wind over a third "
            "of that. Better not: over half of it, or a storm."
            % (cruise * KMH) if cruise else
            "The speed that your plane cruises at is not known yet, so the "
            "wind is not judged.")
        winds = [forecast.wind_at(HEIGHTS[0], time.time())] + [
            forecast.wind_above(h, takeoff, time.time())
            for h in SHOWN_HEIGHTS]
        self.heights.setText(table(["SFC (Surface)"] + [
            "%d m" % h for h in SHOWN_HEIGHTS], [
            ["-" if w is None else "%.0f" % (w[0] * KMH) for w in winds]]))
        self.above.setText(
            "100, 500 and 1000 m are above the takeoff point." if takeoff
            is not None else "100, 500 and 1000 m are above the takeoff "
            "point, and the plane has not told yet how high that lies.")
        up = forecast.uphill(forecast.hours[0], takeoff)
        if up > 200.0:
            self.above.setText(self.above.text() + (
                " That lies %.0f m above the ground of this forecast: at the "
                "surface there it can blow harder than under SFC." % up))
        found = watch.against_forecast(now)
        self.measured.setVisible(found is not None)
        if found is not None:
            told = "The plane measures %.0f km/h now" % (found[0] * KMH)
            more = None if found[1] is None else round(
                found[0] * KMH) - round((found[0] - found[1]) * KMH)
            much = found[1] is not None and found[1] >= watch.MORE
            told += ("." if more is None else ": as forecast." if not more
                     else ": %d %s than forecast." % (
                         abs(more), "more" if more > 0 else "less"))
            self.measured.setText(coloured(told, CARE) if much else told)
        self.asked.setText(
            ("The plane flies at %.0f m, higher than this forecast goes.\n"
             % watch.facts["height"] if watch.too_high() else "")
            + "A forecast is not exact. What the plane measures counts more."
            "\nAsked %s. Weather data by Open-Meteo.com."
            % clock_of(forecast.asked_at))


class BatteryWindow(ConditionsWindow):

    PAUSE_S = 1.5               # between two numbers typed in one box

    def __init__(self, home, number_box):
        super().__init__(home, "Battery")
        self._box = number_box
        self._showing = False       # what changes in a box is not typed
        watch = home.watch
        self.ground, ground = self._page()
        self.pack = Head(ground, "Before takeoff")
        self.volts = Tiles(self.pack.inside, 3)
        self.pack_says = words()
        self.pack.inside.addWidget(self.pack_says)
        self.cells = self._number("Cells", 1, 14, "", 44, watch.set_cells,
                                  lambda: (watch.cells,))
        self.fill = self._number("How full it is", 1, 100, " %", 66,
                                 watch.set_fill, watch.fill_now,
                                 watch.put_fill)
        self._line(self.pack.inside, "Cells", self.cells, "    It is about",
                   self.fill, "full")
        self.plan = Head(ground, "Enough for the mission?")
        self.plan_says = words(rich=True)
        self.plan.inside.addWidget(self.plan_says)
        self.amps = self._number("Current", 0, 500, " A", 66, watch.set_amps,
                                 lambda: (watch.amps, watch.amps_typed),
                                 decimals=1)
        self.amps_says = QLabel()
        self.reserve = self._number("Reserve", 0, 90, " %", 54,
                                    watch.set_reserve,
                                    lambda: (watch.reserve,))
        self._line(self.plan.inside, "Counted with", self.amps,
                   self.amps_says, "  Reserve", self.reserve)
        self.own = Head(ground, "The plane's own battery warning")
        self.own_says = words()
        self.own.inside.addWidget(self.own_says)

        self.flight, flight = self._page()
        self.way = Head(flight, "The way home")
        self.way_tiles = Tiles(self.way.inside, 3)
        self.way_says = words(rich=True)
        self.way.inside.addWidget(self.way_says)
        self.rest = Head(flight, "If you fly the mission to its end, then "
                         "home")
        self.rest_says = words(rich=True)
        self.rest.inside.addWidget(self.rest_says)
        counted = panel(flight, "How it is counted")
        self.keep = self._number("Reserve", 0, 90, " %", 54,
                                 watch.set_reserve, lambda: (watch.reserve,))
        self._line(counted, "Keep in reserve", self.keep)
        self.counted = words(small=True)
        counted.addWidget(self.counted)

        self.aloud = QCheckBox("Say warnings aloud")
        self.aloud.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.aloud.clicked.connect(self._say)
        self.outer.addWidget(self.aloud)
        self.voice_says = words(small=True)
        self.voice_says.setStyleSheet("color: %s;" % AMBER)
        self.voice_says.hide()
        self.outer.addWidget(self.voice_says)
        self.add_foot()

    # ---- its parts ----

    def _page(self):
        page = QWidget()
        inside = QVBoxLayout(page)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(8)
        self.outer.addWidget(page)
        return page, inside

    def _number(self, name, least, most, suffix, wide, changed, now,
                put=None, decimals=0):
        """A box for a number. `changed` is told what is typed there; `now`
        tells what counts, for `put` (or `changed`) to put it back."""
        box = self._box()
        box.setObjectName(name)
        box.setDecimals(decimals)
        box.whole = True                # 10 A, not 10.0 A (NumberBox)
        box.setRange(least, most)
        box.setSuffix(suffix)
        box.setFixedWidth(wide)
        box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        box.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        box.installEventFilter(self)
        box.setStyleSheet(
            "QAbstractSpinBox { background: #2b2d31; color: #e6e6e6; "
            "border: 1px solid #55595f; border-radius: 4px; "
            "padding: 4px 6px; font-size: 12px; }")
        # What counts, as shown; that and all of it before this typing.
        box.counts = box.stood = box.value()
        box.before, box.typed_at, box.by_hand = now(), 0.0, False

        def edited(_text):              # before textChanged, by hand only
            box.by_hand = True
        box.lineEdit().textEdited.connect(edited)
        box.lineEdit().textChanged.connect(
            lambda _text: self._typed(box, changed, now, put or changed))
        return box

    def eventFilter(self, box, event):
        """Not by the wheel in passing: only when it was clicked into."""
        if event.type() == QEvent.Type.Wheel and (
                self.page.scrolls() or not box.hasFocus()):
            event.ignore()
            return True
        return super().eventFilter(box, event)

    def _line(self, inside, *parts):
        row = QHBoxLayout()
        row.setSpacing(6)
        for part in parts:
            row.addWidget(QLabel(part) if isinstance(part, str) else part)
        row.addStretch(1)
        inside.addLayout(row)

    @staticmethod
    def _outside(box):
        """Whether a number stands in it that it does not take: NumberBox
        leaves it there, for a window that has an OK to refuse it."""
        return hasattr(box, "outside") and box.outside()

    def _typed(self, box, changed, now, put):
        """On the way to 95 there is a 9. Where 95 is not possible, that 9 is
        not what was meant: what stood there before counts."""
        if self._showing:
            return
        by_hand, box.by_hand = box.by_hand, False
        at = time.monotonic()
        if at - box.typed_at > self.PAUSE_S:
            box.stood, box.before = box.counts, now()
        box.typed_at = at
        if self._outside(box):
            if now() != box.before:
                put(*box.before)
            box.counts = box.stood
        elif box.hasAcceptableInput() and (by_hand
                                           or box.value() != box.counts):
            # The number that stood there already, too: it was a guess.
            box.counts = box.value()
            changed(box.counts)
        self._home.second()

    def _show(self, box, value):
        """What is kept, unless the pilot is typing there."""
        if box.hasFocus():
            return
        wrong = self._outside(box)
        if wrong and time.monotonic() - box.typed_at < self.PAUSE_S:
            return
        box.counts = value
        if wrong or box.value() != value:
            self._showing = True
            box.lineEdit().clear()      # or the same value changes nothing
            box.setValue(value)
            box.lineEdit().setText(box.textFromValue(value) + box.suffix())
            self._showing = False

    def _not_possible(self):
        """What to say of a number that is not taken, or ""."""
        for box in (self.cells, self.fill, self.amps, self.reserve, self.keep):
            if box.isVisible() and self._outside(box):
                return ("%s: %s is not possible. %s. MavGCS counts with %g%s."
                        % (box.objectName(), box.text(), box.allowed(),
                           box.counts, box.suffix()))
        return ""

    def _say(self, on):
        self._home.watch.set_say(on)
        if on:
            self._home.voice.say("Warnings will be said aloud.")
        self._home.second()

    # ---- drawing ----

    def draw(self, now):
        watch = self._home.watch
        r = watch.battery(now)
        turned = r.flying == self.flight.isHidden()
        self.ground.setVisible(not r.flying)
        self.flight.setVisible(r.flying)
        if r.flying:
            self._draw_flight(watch, r, now)
        else:
            self._draw_ground(watch, r, now)
        self.aloud.setChecked(watch.say)
        problem = self._home.voice.problem if watch.say else ""
        self.voice_says.setText(problem)
        self.voice_says.setVisible(bool(problem))
        self.draw_foot(self._not_possible())
        self.fit(turned)

    def _draw_ground(self, watch, r, now):
        state, word, says = watch.ground(now)
        self.pack.tell(word, state)
        cell = watch.cell(now)
        full = (watch.facts or {}).get("capacity")
        self.volts.show(
            ("Voltage", "--" if cell is None
             else "%.1f V" % (cell[0] * cell[1])),
            ("Each cell", "--" if cell is None else "%.2f V" % cell[0]),
            ("Capacity", "%.0f mAh" % full if full else "--"))
        self.pack_says.setText(says)
        self._show(self.cells, watch.cells or (cell[1] if cell else 4))
        self._show(self.fill, watch.fill if r.left is None
                   else max(1, round(r.left)))

        m = watch.mission(now)
        self.plan.tell(m.word, m.state)
        told = m.why
        if m.metres is not None:
            told = "%s: %.1f km%s." % (
                "The mission and its landing" if m.end == "LAND"
                else "The mission and the way home", m.metres / 1000.0,
                "" if m.seconds is None else ", %s %s" % (
                    minutes(m.seconds), m.wind))
            told += "<br>" + (m.why if m.land is None else
                              self._landing(m, "It needs %.0f %%. " % m.need))
        if m.kind == "drawn":
            told += " This is the mission you are drawing."
        self.plan_says.setText(told)
        self._show(self.amps, watch.amps)
        self.amps_says.setText(
            "- type its current." if not watch.amps else
            "as you typed." if watch.amps_typed else "as on the last flight.")
        self._show(self.reserve, watch.reserve)

        state, word, says = watch.own_warning()
        self.own.tell(word, state)
        self.own_says.setText(says)

    @staticmethod
    def _landing(m, first=""):
        if m.land <= 0.0:
            told = "It needs %.0f %%: that is more than there is." % m.need
        else:
            under = m.reserve - m.land
            told = first + "You would land with <b>%.0f %%</b>%s" % (
                m.land, "." if under <= 0.0 else
                ", just under your reserve." if first and under <= 3.0 else
                ", under your reserve of %.0f %%." % m.reserve)
        if m.end == "LOITER":
            told += (" It circles at the last point until you call it home: "
                     "that is not counted.")
        if m.again:
            told += " It repeats a part of it, and that is not counted."
        if m.open:
            told += " It circles on the way, and that is not counted."
        if m.more:
            told += " It has commands in it that are not counted."
        if m.moved:
            told += (" You changed a waypoint: counted as the plane has it, "
                     "until you press Update.")
        return told

    def _draw_flight(self, watch, r, now):
        facts = watch.facts
        self.way.tell(r.word, r.state)
        within = "Land within" if r.near else "Turn back within"
        self.way_tiles.show(
            ("Left now", "--" if r.left is None else "%.0f %%" % r.left),
            ("To spare", in_words(max(0.0, r.within)))
            if r.within is not None and r.coming and not r.near else
            (within, "--" if r.within is None else "now"
             if r.word in ("Turn back", "Land", "Not enough")
             else in_words(r.within)),
            ("At home with", "--" if r.there is None
             else "%.0f %%" % max(0.0, r.there)))
        self.way_says.setText((
            "The plane itself calls its battery <b>%s</b>, whatever is "
            "counted here.<br>" % r.called if r.called else "")
            + self._way(facts, r))

        m = watch.mission(now)
        self.rest.title.setText(
            "If you fly the mission to its landing" if m.end == "LAND"
            else "If you fly the mission to its end, then home")
        self.rest.tell(m.word, m.state)
        told = m.why
        if m.metres is not None:
            told = "%.1f km are left%s. " % (
                m.metres / 1000.0, "" if m.seconds is None else
                ", %s %s" % (minutes(m.seconds), m.wind))
            told += m.why if m.land is None else self._landing(m)
        self.rest_says.setText(told)

        self._show(self.keep, watch.reserve)
        amps, of = watch.flow()
        told = "Nothing can be counted now. " if r.within is None else (
            "With %s%s and %s. " % (
                watch.FLOWS[of], " (%.0f A)" % amps if amps else "",
                "without wind, which it has not told yet"
                if facts["wind"] is None else
                "the wind the plane measures now" if watch.wind(now)
                is not None else "the wind that the plane measured last"))
        if watch.typed and watch.fill < 100:
            told += "Counted from %d %%, as you typed. " % watch.fill
        if r.within is not None and facts["low_mah"]:
            told += ("The plane's own limit of %.0f mAh is taken off. "
                     % facts["low_mah"])
        if r.within is not None and r.long:
            told += ("Half of the way home is kept once more, as that is "
                     "more than your reserve. ")
        self.counted.setText(
            told + "Not counted: a climb on the way, circling before the "
            "landing, and a change of the wind.")

    @staticmethod
    def _way(facts, r):
        if r.within is None:
            return r.why
        if r.near:
            return "It is at home. Counted as it flies now."
        wind = ""
        if facts["wind"] is not None and facts["airspeed"]:
            helps = r.speed - facts["airspeed"]
            wind = ", %s of %.0f km/h" % (
                "against a wind" if helps < -1.0 else
                "with a tailwind" if helps > 1.0 else "across a wind",
                facts["wind"] * KMH)
        told = ("Home is %.1f km away%s. You make %.0f km/h, so it takes %s "
                "and needs %.0f of %.0f mAh (%.0f %%)." % (
                    facts["dist"] / 1000.0, wind, r.speed * KMH,
                    minutes(r.home_s), r.needs, r.have, r.need))
        if r.rough:
            told += " Only a rough figure%s, until it has flown level for " \
                "20 seconds." % ("" if r.rough == "short" else
                                 " while it is " + r.rough)
        if r.circling <= 0.0:
            return told
        circling = in_words(r.circling)
        if r.going < 0.0 and not r.coming:
            return told + ("<br><b>%s</b>, counted as if it circled here: it "
                           "comes nearer to home, but is not on its way "
                           "there." % circling)
        if r.coming:
            return told + ("<br>It is on its way home. It could still circle "
                           "for %s before that." % circling)
        if r.going > 0.0:
            return told + ("<br><b>%s</b> while it flies on away from home, "
                           "as now. Circling here, it would be %s." % (
                               in_words(r.within), circling))
        return told + "<br>%s while it circles here, as now.%s" % (
            circling, "" if r.away is None else
            " Flying on away from home, it would be <b>%s</b>."
            % in_words(r.away).replace(" ", "&nbsp;"))


class Conditions:
    """The panel in the AI Helper, and the two windows behind it."""

    def __init__(self, window, outer, watch, look, voice, number_box=None):
        self.window = window
        self.watch = watch
        self.voice = voice
        self.claude = None          # the ClaudePanel, if there is one
        self.weather = Weather(watch)
        self._look = look
        self._number_box = number_box or QDoubleSpinBox
        self._windows = {}
        self.head = Head(outer, OPINION)
        self.lines = []
        for name, kind in (("Battery...", BatteryWindow),
                           ("Weather...", WeatherWindow)):
            row = QHBoxLayout()
            line = words()
            # Room for two lines, so that nothing below it jumps.
            line.setMinimumHeight(32)
            row.addWidget(line, 1)
            made = button(name, lambda kind=kind: self.open(kind))
            made.setFixedWidth(84)
            row.addWidget(made)
            self.head.inside.addLayout(row)
            self.lines.append(line)

    def open(self, kind):
        window = self._windows.get(kind)
        if window is None:
            window = (BatteryWindow(self, self._number_box)
                      if kind is BatteryWindow else kind(self))
            self._windows[kind] = window
        window.draw(time.monotonic())
        appear(window, self.window)
        window.activateWindow()

    # ---- which of them is open: what the aircraft is asked depends on it

    def opened(self):
        self.watch.opened()

    def closed(self):
        self.watch.wanted = self.window.isVisible() or any(
            w.isVisible() for w in self._windows.values() if w.READS)

    # ---- the buttons ----

    def place(self):
        """(lat, lon, whether it is only where the plane was last)."""
        known = self._look()
        if known["lat"] is not None:
            return known["lat"], known["lon"], False
        lat, lon = known.get("last") or (None, None)
        return None if lat is None or lon is None else (lat, lon, True)

    def ask_weather(self):
        place = self.place()
        if place is not None:
            self.weather.ask(*place)
        self.second()

    def ask_claude(self):
        self.claude.ask(OPINION)
        self.second()

    # ---- drawing ----

    def second(self):
        """The second of a window behind the AI Helper, which may be closed
        itself: an answer has to come all the same."""
        now = time.monotonic()
        try:
            if self.claude is not None and not self.window.isVisible():
                self.claude.refresh(now)
            self.refresh(now)
        except Exception:
            traceback.print_exc()
            for window in self._windows.values():
                window.trouble.setText("MavGCS had a fault here. Do not go "
                                       "by these figures.")
                window.trouble.show()

    def refresh(self, now):
        self.weather.look(now)
        watch = self.watch
        weather = watch.weather_line(now)
        if weather[1] in ("Not asked yet", "Old", "Another place"):
            # Its own window tells this too, and may be closed.
            if self.weather.asked is not None:
                weather = CARE, "", "Weather: asking..."
            elif self.weather.problem:
                weather = CARE, "", ("Weather: no answer. "
                                     + self.weather.problem)
        for line, (state, _, text) in zip(self.lines, (
                watch.battery_line(now), weather)):
            line.setText(text)
            line.setStyleSheet("color: %s;" % COLOURS[state]
                               if state >= CARE else "")
        state, word = watch.in_short(now)
        self.head.tell(word, state)
        for window in self._windows.values():
            if window.isVisible():
                window.draw(now)

    def shut(self):
        for window in self._windows.values():
            window.close()
        self.voice.shut()
