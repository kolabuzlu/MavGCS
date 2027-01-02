"""What the third deep test (2027-01-02) found in the window.

The numbers are those of its report. Each part failed on V3.0.0.

7.  Parameters were said to be NOT written although only the answer was lost.
    The old value typed back then looked like no change at all.
8.  A value typed while another was being written was thrown away.
14. OK stayed grey beside the number that an emptied box had got back.
16. A long silence was counted as a straight line in the Flight Summary.
20. Mac only: the question before writing left out a value still being typed,
    and it was written with the rest.
21. Mac only: the update window spoke of MavGCS.exe.
"""

import os
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("MAVLINK20", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import urllib.request


def no_network(*_a, **_k):
    raise OSError("no network in this test")


urllib.request.urlopen = no_network

from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtWidgets import (QApplication, QLineEdit, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

import app_paths
import main as app_main

settings, fails = {}, []
app_paths.load_settings = app_main.load_settings = lambda: dict(settings)
app_paths.save_setting = app_main.save_setting = settings.__setitem__


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % ascii(detail)) if detail != "" else ""),
          flush=True)
    if not ok:
        fails.append(name)


app = QApplication.instance() or QApplication(sys.argv)


def spin(seconds, done=lambda: False):
    end = time.time() + seconds
    while time.time() < end and not done():
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        time.sleep(0.005)
    return done()


asked = []


def says_yes(_parent, _title, text, *_a):
    """The question takes the focus, as it does on the screen."""
    asked.append(text)
    box.table.setFocus()
    app.processEvents()
    return QMessageBox.Yes


QMessageBox.question = staticmethod(says_yes)
box = app_main.ParametersDialog()
sent = []
box.write_requested.connect(sent.append)
YELLOW = "#ffc107"


def fresh(**values):
    box.set_params({n: (float(v), 9) for n, v in values.items()})
    del asked[:], sent[:]


def cell(name):
    return box.table.item(box._row_for(name), 1)


def put(name, text):
    """Typed, and Enter pressed."""
    box.table.model().setData(box.table.model().index(box._row_for(name), 1),
                              text, Qt.ItemDataRole.EditRole)


def yellow(name):
    return cell(name).foreground().color().name() == YELLOW


print("7. the answer to a write is lost")
fresh(ROLL_LIM=45)
put("ROLL_LIM", "50")
box._write()
box.set_write_results({"ROLL_LIM": (50.0, None)})
note("not called unwritten: nobody knows", "NOT written"
     not in box.status_label.text() and "may have"
     in box.status_label.text(), box.status_label.text())
note("  and still to be written", yellow("ROLL_LIM")
     and box.write_btn.isEnabled())
put("ROLL_LIM", "45")
note("the old value typed back: an edit, the aircraft may have the new one",
     yellow("ROLL_LIM") and box.write_btn.isEnabled(), box._edits)
box._write()
note("  it is sent", sent[-1:] == [{"ROLL_LIM": (45.0, 9)}], sent)
note("  and the question names both that it may have",
     "45 or 50" in (asked or [""])[-1], asked[-1:])
box.set_write_results({"ROLL_LIM": (45.0, 45.0)})
note("  answered: no edit any more", not yellow("ROLL_LIM")
     and not box._edits and "1 written" in box.status_label.text(),
     box.status_label.text())
for value in ("50", "45", "55"):
    put("ROLL_LIM", value)
    box._write()
    box.set_write_results({"ROLL_LIM": (float(value), None)})
put("ROLL_LIM", "45")
box._write()
note("three without an answer: all that it may have, each once",
     "45 or 50 or 55  ->  45" in (asked or [""])[-1], asked[-1:])
box.set_write_results({"ROLL_LIM": (45.0, 45.0)})
put("ROLL_LIM", "45")
note("  and what is there typed again is none", not box._edits, box._edits)

print("8. typed while another is being written")
fresh(ROLL_LIM=45)
put("ROLL_LIM", "50")
box._write()
put("ROLL_LIM", "55")
box.set_write_results({"ROLL_LIM": (50.0, 50.0)})
note("the newer value stays, to be written", cell("ROLL_LIM").text() == "55"
     and yellow("ROLL_LIM") and box._edits == {"ROLL_LIM": 55.0},
     (cell("ROLL_LIM").text(), box._edits))
box._write()
note("  and it is what is sent next, over the 50 that is there",
     sent[-1:] == [{"ROLL_LIM": (55.0, 9)}] and "50  ->  55" in asked[-1],
     (sent[-1:], asked[-1:]))
box.set_write_results({"ROLL_LIM": (55.0, 55.0)})
note("  written: done", not box._edits and not yellow("ROLL_LIM"))
fresh(ROLL_LIM=45)
put("ROLL_LIM", "50")
box._write()
put("ROLL_LIM", "45")
box.set_write_results({"ROLL_LIM": (50.0, 50.0)})
note("the old one typed back meanwhile: an edit, over the 50",
     box._edits == {"ROLL_LIM": 45.0} and cell("ROLL_LIM").text() == "45",
     (box._edits, cell("ROLL_LIM").text()))
fresh(ROLL_LIM=45)
put("ROLL_LIM", "50")
box._write()
box.set_write_results({"ROLL_LIM": (50.0, 48.0)})
note("nothing typed meanwhile: what the aircraft made of it, as before",
     cell("ROLL_LIM").text() == "48" and not box._edits
     and "changed by the aircraft" in box.status_label.text(),
     (cell("ROLL_LIM").text(), box.status_label.text()))

print("14. a box emptied and left")
home = QWidget()
layout = QVBoxLayout(home)
number, other, ok = app_main.NumberBox(), QLineEdit(), QPushButton("OK")
number.setRange(5.0, 60.0)
number.setValue(18.0)
number.lineEdit().textChanged.connect(
    lambda _t: ok.setEnabled(number.hasAcceptableInput()))
number.put_in.connect(
    lambda _t: ok.setEnabled(number.hasAcceptableInput()))
for widget in (number, other, ok):
    layout.addWidget(widget)
home.show()
home.activateWindow()
number.setFocus()
spin(1.0, number.hasFocus)
number.lineEdit().clear()
spin(0.05)
note("emptied: OK is grey", not ok.isEnabled())
other.setFocus()
spin(1.0, other.hasFocus)
note("left: the number is back, and OK with it",
     number.text().startswith("18") and ok.isEnabled(),
     (number.text(), ok.isEnabled()))
number.setFocus()
number.lineEdit().setText("75")
other.setFocus()
spin(0.1)
note("a number outside stays, and stays refused", number.text() == "75"
     and number.outside(), number.text())
home.hide()

print("16. a long silence in the Flight Summary")
clock = [1000.0]
app_main.time = types.SimpleNamespace(
    **{n: getattr(time, n) for n in dir(time) if not n.startswith("__")})
app_main.time.monotonic = lambda: clock[0]


def flight(*parts, mah=True, rate=3.0):
    """(seconds, heard): 20 m/s to the north, and `rate` mAh a second."""
    s, used, lat = app_main.FlightStats(), 100.0, 41.0
    s.start(False)
    for seconds, heard in parts:
        for _ in range(seconds):
            clock[0] += 1.0
            used += rate
            lat += 20.0 / 111195.0
            if heard:
                s.on_position(lat, 29.0, 120.0)
                if mah:
                    s.on_status({"battery_mah": "%.0f" % used})
    s.finish()
    return s, dict(s.rows())


def per_km(row):
    return float(row.get("Efficiency", "nan").split()[0])


whole, row = flight((300, True))
note("heard all the way: as before", "  of which not recorded" not in row
     and abs(per_km(row) - 150.0) < 3.0, row.get("Efficiency"))
short, row = flight((100, True), (8, False), (100, True))
note("eight seconds of silence: as before", "  of which not recorded"
     not in row and abs(per_km(row) - 150.0) < 3.0, row.get("Efficiency"))
long_, row = flight((100, True), (300, False), (100, True))
note("five minutes: named", row.get("  of which not recorded", "").strip()
     .startswith(("5:0", "05:0", "0:05:0", "00:05:0")),
     row.get("  of which not recorded"))
note("  the distance is that which was measured",
     abs(long_.distance_m - 3960.0) < 60.0, long_.distance_m)
note("  and the mAh/km is counted over the same part",
     abs(per_km(row) - 150.0) < 6.0, row.get("Efficiency"))
note("  all that was used is still told", abs(
    float(row["Consumed"].split()[0]) - 1497.0) < 5.0, row["Consumed"])
end, row = flight((100, True), (60, False))
note("silent to the end: named too", end.unrecorded_s > 55.0,
     end.unrecorded_s)
none, row = flight((100, True), (300, False), (100, True), mah=False)
note("no battery figure: nothing is made up", "Efficiency" not in row
     or not row["Efficiency"][:1].isdigit(), row.get("Efficiency"))
app_main.time = time

print("20. on the Mac: a value still being typed")
was = app_main.MACOS
app_main.MACOS = True
fresh(ROLL_LIM=45, YAW_RATE=10)
box.show()
box.activateWindow()
put("YAW_RATE", "12")
box.table.setCurrentItem(cell("ROLL_LIM"))
box.table.editItem(cell("ROLL_LIM"))
editor = None
for found in box.table.viewport().findChildren(QLineEdit):
    editor = found
note("(its box is open)", editor is not None)
if editor is not None:
    editor.setFocus()
    spin(1.0, editor.hasFocus)
    editor.setText("50")
    box._write()
    note("the question lists all that is sent", sent != []
         and all("%s:" % name in asked[-1] for name in sent[-1])
         and set(sent[-1]) == {"ROLL_LIM", "YAW_RATE"}, (asked, sent))
box.hide()

print("21. the update window")
result = {"ok": True, "newer": True, "error": "", "tag": "V9.9.9",
          "asset_size": 1, "notes": "", "asset_url": "https://localhost/a.zip",
          "page_url": ""}
SAVED = ("Saved and checksum verified:\nX\n\nClose MavGCS, unzip this over a "
         "new folder, and run the new MavGCS.exe. Your settings and caches "
         "are kept separately and carry over.")
OFFER = ("Downloads the zip - it does not install over your current copy. "
         "Unzip it and replace your MavGCS folder; your settings and map "
         "caches are stored elsewhere and are left alone.")
for mac in (False, True):
    app_main.MACOS = mac
    window = app_main.UpdateDialog(result, "3.0.0")
    offer = window.status.text()
    window._on_download_done("X") if hasattr(
        window, "_on_download_done") else window._on_done("X")
    saved = window.status.text()
    if mac:
        note("the Mac is told of MavGCS.app, and of no .exe",
             "MavGCS.app" in offer and "MavGCS.app" in saved
             and ".exe" not in offer + saved
             and "MavGCS folder" not in offer, (offer, saved))
    else:
        note("Windows: letter for letter as it was",
             offer == OFFER and saved == SAVED, (offer, saved))
    window.close()
app_main.MACOS = was

print("")
print("FAILED: %s" % "; ".join(fails) if fails else "All passed")
sys.stdout.flush()
if sys.platform == "win32":
    # At once: see the end of test_deep_check.py.
    import ctypes
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1),
                                            1 if fails else 0)
os._exit(1 if fails else 0)
