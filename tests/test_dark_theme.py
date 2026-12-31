"""MavGCS looks the same whatever the computer is set to.

Asked for on 2026-12-30: "always fixed dark theme exactly as is now on this
computer." On a Windows set to light it was light, on Windows 10 always, and
when the setting was changed it changed in the middle of a flight.

Each look is drawn by a process of its own, which is made to see a Windows
set to light or to dark: its registry of the user is a small file in a
temporary folder. The settings of the computer itself are neither read by it
nor written.

1. main() asks for it before the first window.
2. Windows: each look against the dark one, pixel by pixel.
3. A Mac: its own style and colours, only always the dark ones.
"""

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           "  (%s)" % (detail,) if detail and not ok else ""))
    if not ok:
        fails.append(name)


PRETEND = r'''
import ctypes, os, sys, winreg
from ctypes import wintypes
WHERE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
api = ctypes.WinDLL("advapi32")
api.RegLoadAppKeyW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p,
                               wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
api.RegOverridePredefKey.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
mine = ctypes.c_void_p()
assert api.RegLoadAppKeyW(os.path.join(os.environ["FOLDER"], "user%d"
                          % os.getpid()), ctypes.byref(mine), 0xF003F, 0,
                          0) == 0
def windows_is(light):
    key = winreg.CreateKey(mine.value, WHERE)
    winreg.SetValueEx(key, "AppsUseLightTheme", 0, winreg.REG_DWORD,
                      int(light))
windows_is(os.environ["LIGHT"] == "1")
user = ctypes.c_void_p(ctypes.c_long(0x80000001 - (1 << 32)).value)
assert api.RegOverridePredefKey(user, mine) == 0
seen = winreg.QueryValueEx(winreg.OpenKey(winreg.HKEY_CURRENT_USER, WHERE),
                           "AppsUseLightTheme")[0]
assert seen == int(os.environ["LIGHT"])
'''

LOOK = r'''
import json, os, sys, time
sys.path.insert(0, os.environ["TREE"])
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
    QGroupBox, QLabel, QLineEdit, QMenu, QMessageBox, QProgressBar,
    QPushButton, QRadioButton, QSlider, QSpinBox, QTableWidget, QToolTip,
    QVBoxLayout)
from dark_theme import COLOURS, always_dark
app = QApplication([])
# On a Mac the message box below would be macOS' own, which waits for a click.
app.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
if os.environ.get("ACCENT"):
    palette = app.palette()
    for role in ("Accent", "Highlight", "Link"):
        palette.setColor(getattr(QPalette.ColorRole, role), QColor("#ff0000"))
    app.setPalette(palette)
before = [app.style().name(), app.palette().window().color().name()]
if os.environ["FIXED"] == "1":
    always_dark(app)
box = QDialog(); box.setWindowTitle("Look"); rows = QVBoxLayout(box)
group = QGroupBox("Group", box); inside = QVBoxLayout(group)
check = QCheckBox("Check"); check.setChecked(True)
radio = QRadioButton("Radio"); radio.setChecked(True)
grey = QPushButton("Greyed out"); grey.setEnabled(False)
own = QPushButton("By the palette"); own.setStyleSheet(
    "QPushButton { background-color: palette(button); color: "
    "palette(button-text); border: 1px solid palette(mid); }")
combo = QComboBox(); combo.addItems(["One", "Two"])
bar = QProgressBar(); bar.setValue(40)
slider = QSlider(Qt.Orientation.Horizontal); slider.setValue(30)
table = QTableWidget(3, 2); table.setAlternatingRowColors(True)
table.selectRow(1)
for widget in (QLabel("Text <a href='x'>link</a>"), check, radio, grey,
               QPushButton("Button"), own, QLineEdit("typed"), QSpinBox(),
               combo, bar, slider, table):
    inside.addWidget(widget)
rows.addWidget(group)
menu = QMenu(); menu.addAction("First"); menu.addAction("Second")
message = QMessageBox(QMessageBox.Icon.Question, "Title", "Really?",
                      QMessageBox.StandardButton.Yes
                      | QMessageBox.StandardButton.No)
windows = [box, menu, message]
for window in windows:
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()

def settle(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)

def draw(name):
    settle(0.3)
    app.setActiveWindow(None)
    for window in windows:
        if app.focusWidget():
            app.focusWidget().clearFocus()
    for window in windows:
        window.grab()       # a round button opens its ring from here on
    settle(1.0)
    for i, window in enumerate(windows):
        window.grab().save(os.path.join(os.environ["FOLDER"], "%s_%d.png" % (
            name, i)))

def colours():
    palette, groups = app.palette(), QPalette.ColorGroup
    return {name: [palette.color(group, getattr(QPalette.ColorRole, name))
                   .name(QColor.NameFormat.HexArgb)
                   for group in (groups.Active, groups.Inactive,
                                 groups.Disabled)] for name in COLOURS}

def title_bar(window):
    if sys.platform != "win32":
        return None
    import ctypes
    dark = ctypes.c_int(-1)
    ctypes.windll.dwmapi.DwmGetWindowAttribute(
        ctypes.c_void_p(int(window.winId())), 20, ctypes.byref(dark), 4)
    return dark.value

told = {"before": before}
def tell(name):
    draw(name)
    told[name] = [app.style().name(), app.styleHints().colorScheme().name,
                  colours(), title_bar(box),
                  QToolTip.palette().toolTipBase().color().name()]
tell(os.environ["NAME"])
if os.environ.get("SWITCH"):
    import ctypes
    windows_is(True)
    user32 = ctypes.windll.user32; hers = []
    kind = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    def each(handle, _):
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(handle),
                                        ctypes.byref(pid))
        if pid.value == os.getpid():
            hers.append(handle)
        return 1
    user32.EnumWindows(kind(each), 0)
    word = ctypes.c_wchar_p("ImmersiveColorSet")
    for handle in hers:                 # to this process's windows only
        user32.SendMessageW(ctypes.c_void_p(handle), 0x1A, 0, word)
    settle(0.5)
    tell(os.environ["NAME"] + "_switched")
print("TOLD" + json.dumps(told))
sys.stdout.flush()
os._exit(0)
'''


def look(name, folder, fixed=True, light=False, style="", **more):
    env = dict(os.environ, TREE=ROOT, FOLDER=folder, NAME=name,
               FIXED=str(int(fixed)), LIGHT=str(int(light)), **more)
    for unwanted in ("QT_STYLE_OVERRIDE", "QT_QPA_PLATFORM"):
        env.pop(unwanted, None)
    if style:
        env["QT_STYLE_OVERRIDE"] = style
    if sys.platform not in ("win32", "darwin"):
        env["QT_QPA_PLATFORM"] = "offscreen"
    script = os.path.join(folder, name + ".py")
    with open(script, "w", encoding="utf-8") as f:
        f.write((PRETEND if sys.platform == "win32" else "") + LOOK)
    done = subprocess.run([sys.executable, script], env=env, timeout=120,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    lines = [line for line in done.stdout.decode("utf-8", "replace")
             .splitlines() if line.startswith("TOLD")]
    if not lines:
        note("%s could be drawn" % name, False,
             done.stderr.decode("utf-8", "replace")[-600:])
        return None
    return json.loads(lines[0][4:])


print("1. main() asks for it before the first window")
with open(os.path.join(ROOT, "main.py"), encoding="utf-8") as f:
    tree = ast.parse(f.read())
start = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name == "main")
called = [n.func.id for n in ast.walk(start) if isinstance(n, ast.Call)
          and isinstance(n.func, ast.Name)]
note("after the application, before the window",
     [c for c in called if c in ("QApplication", "always_dark", "MainWindow")]
     == ["QApplication", "always_dark", "MainWindow"], called)

folder = tempfile.mkdtemp(prefix="look")
try:
    if sys.platform == "win32":
        from PySide6.QtWidgets import QApplication
        sys.path.insert(0, ROOT)
        from dark_theme import COLOURS, STYLE
        from PySide6.QtGui import QImage

        def same(one, other):
            """The pictures of both, the three windows each."""
            pairs = [[QImage(os.path.join(folder, "%s_%d.png" % (n, i)))
                      for n in (one, other)] for i in range(3)]
            return all(not a.isNull() and a == b for a, b in pairs)

        wanted = {name: [used, used, greyed]
                  for name, (used, greyed) in COLOURS.items()}
        # How this Windows is really set. A light one can not be pretended to
        # be dark: only a part of what Qt asks for its colours is pretended.
        # The other way round Qt asks no more, as MavGCS wants it dark.
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software\\Microsoft"
                                "\\Windows\\CurrentVersion\\Themes"
                                "\\Personalize") as key:
                bright = winreg.QueryValueEx(key, "AppsUseLightTheme")[0] != 0
        except OSError:
            bright = True
        print("2. Windows (set to %s)" % ("light" if bright else "dark"))
        plain = look("plain", folder, fixed=False, light=bright)
        dark = look("dark", folder, light=bright)
        note("the colours are those that are asked for",
             dark and dark["dark"][:3] == [STYLE, "Dark", wanted], dark)
        note("the title bar is dark, and so are the hints",
             dark and dark["dark"][3:] == [1, "#3c3c3c"], dark)
        if plain and plain["plain"][:3] == [STYLE, "Dark", wanted]:
            note("where it was right already nothing changes",
                 same("plain", "dark"))
        else:
            print("       (Windows itself has other colours here)")
        light = look("light", folder, fixed=False, light=True)
        note("this test sees a light Windows as light",
             light and light["light"][1] == "Light"
             and not same("light", "dark"), light)
        for name, said, how in (
                ("on_light", "on a light Windows", dict(light=True)),
                ("on_10", "with the style of Windows 10, set to light",
                 dict(light=True, style="windowsvista")),
                ("on_10_dark", "and set to dark", dict(style="windowsvista")),
                ("on_red", "with another colour chosen in Windows",
                 dict(light=bright, ACCENT="1"))):
            if bright and name == "on_10_dark":
                continue
            told = look(name, folder, **how)
            note("%s it looks the same" % said, told and dark
                 and told[name] == dark["dark"] and same(name, "dark"),
                 told)
        if not bright:
            told = look("then", folder, SWITCH="1")
            note("Windows set to light while it runs changes nothing",
                 told and told["then_switched"] == told["then"]
                 and same("then_switched", "dark") and same("then", "dark"),
                 told)
            told = look("was", folder, fixed=False, SWITCH="1")
            note("(as it did before)", told
                 and told["was_switched"][1] == "Light", told)
    else:
        print("3. a Mac, or another system")
        plain = look("plain", folder, fixed=False)
        dark = look("dark", folder)
        note("the style is the system's own", plain and dark
             and dark["dark"][0] == plain["plain"][0], dark)
        if sys.platform == "darwin":
            note("and it is dark", dark and dark["dark"][1] == "Dark"
                 and dark["dark"][2]["Window"][0] < "#ff606060", dark)
        if plain and plain["plain"][1] == "Dark":
            note("where it was dark already the colours stay",
                 dark and dark["dark"][2] == plain["plain"][2], dark)
finally:
    shutil.rmtree(folder, ignore_errors=True)

print("")
if fails:
    print("FAILED: %s" % (fails,))
    sys.exit(1)
print("all passed")
