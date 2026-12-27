"""A height typed with a comma, in every box that takes a number.

82,5 typed into Change Altitude in GUIDED sent the aircraft to 825 m (the
pilot, on the simulator, 2026-12-26). Qt reads the mark the computer's
region does not use as a thousands separator, and drops it: the comma with
English settings, the point with Turkish ones.

The boxes are the real ones, typed into key by key. What is checked:
either mark is the decimal point; a real thousand stays one; with no mark
typed at all, every box gives exactly what Qt's own dialog gives; and a
number the box does not take stays as it was typed, and cannot be sent.
"""

import os
import sys
from functools import partial

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QLocale, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QDialogButtonBox,
                               QDoubleSpinBox, QInputDialog)

import main as app_main

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""))
    if not ok:
        fails.append(name)


app = QApplication.instance() or QApplication(sys.argv)


def answer(text):
    """Types into the dialog that opens next, and presses OK if it can be."""
    def go():
        dialog = app.activeModalWidget()
        box = dialog.findChild(QDoubleSpinBox)
        box.setFocus()
        box.selectAll()
        if text is not None:
            QTest.keyClicks(box, text)
        shown[:] = [box.text()]
        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok)
        ok.click() if ok.isEnabled() else dialog.reject()
    QTimer.singleShot(0, go)


panel = app_main.GuidedControlPanel()
sent, shown = [], []
for signal in (panel.speed_requested, panel.altitude_requested,
               panel.loiter_radius_requested):
    signal.connect(sent.append)


def pressed(button, text):
    del sent[:]
    answer(text)
    button.click()
    return list(sent)


def spun(dialog, text):
    box = dialog.alt_spin
    box.selectAll()
    QTest.keyClicks(box, text)
    return box.value()


for region, name in (("en_GB", "English"), ("tr_TR", "Turkish")):
    QLocale.setDefault(QLocale(region))
    print("")
    print("%s regional settings" % name)
    for text in ("82,5", "82.5"):
        got = pressed(panel.altitude_btn, text)
        note("Change Altitude: %s is 82.5 m" % text, got == [82.5], got)
        note("and it is shown as it was typed", shown == [text], shown)
        # Whole metres, as these boxes have always been.
        got = pressed(panel.loiter_radius_btn, text)
        note("Change Loiter Radius: %s is 82 m" % text, got == [82.0], got)
        got = spun(app_main.MissionStartDialog(3, 45.0), text)
        note("Start Mission: %s is 82 m" % text, got == 82.0, got)
        got = spun(app_main.FlyToDialog(45.0), text)
        note("Fly to Lat / Lon: %s is 82 m" % text, got == 82.0, got)
    for text in ("20,5", "20.5"):
        got = pressed(panel.speed_btn, text)
        note("Change Speed: %s is 20.5 m/s" % text, got == [20.5], got)
    got = pressed(panel.loiter_radius_btn, "-90,5")
    note("a counter-clockwise radius keeps its sign", got == [-90.0], got)

    thousand = "1,200" if region == "en_GB" else "1.200"
    got = pressed(panel.altitude_btn, thousand)
    note("%s is still twelve hundred" % thousand, got == [1200.0], got)
    # A box that ends at 1000 took no more than 1,20 of it. That went out
    # as a mission at 1 m, or 120. It stays there whole, and does not go.
    for box in (app_main.MissionStartDialog(3, 45.0),
                app_main.FlyToDialog(45.0)):
        spun(box, thousand)
        note("where 1000 is the most, %s stays and is refused" % thousand,
             box.alt_spin.outside() and thousand in box.alt_spin.text(),
             box.alt_spin.text())
        got = spun(box, thousand.replace("2", "0"))
        note("and a thousand is a thousand", got == 1000.0, got)
    panel.set_last_alt(123.4)
    got = pressed(panel.altitude_btn, None)
    note("it opens on whole metres, and OK sends the height shown",
         got == [123.0] and shown == ["123"], (got, shown))

    same, kept = [], []
    for low, high, decimals in ((0.0, 100.0, 1), (0.0, 10000.0, 0),
                                (-5000.0, 5000.0, 0), (0.0, 1000.0, 0)):
        for text in ("0", "7", "82", "120", "1200", "99999", "-90", "abc", ""):
            asks = [QInputDialog.getDouble, app_main.ask_number]
            if not decimals:
                asks.append(partial(app_main.ask_number, tenths=True))
            answers = []
            for ask in asks:
                answer(text)
                number, ok = ask(None, "Title", "Label:", value=50.0,
                                 minValue=low, maxValue=high,
                                 decimals=decimals)
                answers.append((number if ok else None, shown[0]))
            try:
                taken = low <= float(text) <= high
            except ValueError:
                taken = True
            if taken:
                same.append(len(set(answers)) == 1)
            else:
                kept.append(all(a == (None, text) for a in answers[1:]))
    note("with no mark typed, all four dialogs answer as Qt's own did",
         all(same), "%d of %d" % (sum(same), len(same)))
    note("a number it does not take stays, and OK does not send another",
         all(kept) and kept, "%d of %d" % (sum(kept), len(kept)))

print("")
print("FAILED: %s" % ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
