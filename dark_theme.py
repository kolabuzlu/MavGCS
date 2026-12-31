"""MavGCS is dark, whatever the computer it runs on is set to.

Asked for by the user on 2026-12-30: "I do not want to tie the look of the
app to windows / mac theme, always fixed dark theme exactly as is now on this
computer." Until then nothing here said so, and Qt took the colours from the
system: light grey on a Windows set to light, and always so on Windows 10,
where Qt picks an older style that knows no dark at all.

On a computer that shows it as it should be, this changes nothing: there the
style and every colour are those below already.
"""

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette

STYLE = "windows11"

# What Qt makes of a Windows 11 set to dark, with its usual blue, as #AARRGGBB:
# in use, and greyed out.
COLOURS = {
    "WindowText": ("#ffffffff", "#ff9d9d9d"),
    "Button": ("#ff3c3c3c", "#ff3c3c3c"),
    "Light": ("#ff787878", "#ff787878"),
    "Midlight": ("#ff5a5a5a", "#ff5a5a5a"),
    "Dark": ("#ff1e1e1e", "#ff1e1e1e"),
    "Mid": ("#ff282828", "#ff282828"),
    "Text": ("#ffffffff", "#ff9d9d9d"),
    "BrightText": ("#ff99ebff", "#ff99ebff"),
    "ButtonText": ("#ffffffff", "#ff9d9d9d"),
    "Base": ("#ff2d2d2d", "#ff1e1e1e"),
    "Window": ("#ff1e1e1e", "#ff1e1e1e"),
    "Shadow": ("#ff000000", "#ff000000"),
    "Highlight": ("#ff0078d4", "#ff0078d4"),
    "HighlightedText": ("#ffffffff", "#ffffffff"),
    "Link": ("#ff99ebff", "#ff0000ff"),
    "LinkVisited": ("#ff4cc2ff", "#ffff00ff"),
    "AlternateBase": ("#0fffffff", "#ff343434"),
    "ToolTipBase": ("#ff3c3c3c", "#ffffffdc"),
    "ToolTipText": ("#ffd4d4d4", "#ff000000"),
    "PlaceholderText": ("#80ffffff", "#80ffffff"),
    "Accent": ("#ff4cc2ff", "#ff9d9d9d"),
}


def always_dark(app):
    """To be called before the first window is made."""
    if sys.platform == "win32" and app.style().name().lower() != STYLE:
        app.setStyle(STYLE)
    # Also the title bars, and it holds when the system's own setting is
    # changed while MavGCS runs.
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    if app.style().name().lower() != STYLE:
        return                  # a Mac: its own dark, and no other colours
    palette, other = app.palette(), False
    for name, (used, greyed) in COLOURS.items():
        role = getattr(QPalette.ColorRole, name)
        for group, wanted in ((QPalette.ColorGroup.Active, used),
                              (QPalette.ColorGroup.Inactive, used),
                              (QPalette.ColorGroup.Disabled, greyed)):
            if palette.color(group, role) != QColor(wanted):
                palette.setColor(group, role, QColor(wanted))
                other = True
    if other:
        app.setPalette(palette)
