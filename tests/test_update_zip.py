"""Check for Updates offers the zip made for this computer.

GitHub lists a release's files by name, so "macos" comes before "windows",
and the first zip was taken: every Windows user who pressed Download was
given the Mac one (review of V2.5.4, 2026-12-26). The real UpdateChecker,
with GitHub's answer standing in for GitHub.
"""

import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, Qt

import update_check

fails = []


def note(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                           ("  (%s)" % (detail,)) if detail != "" else ""))
    if not ok:
        fails.append(name)


app = QCoreApplication.instance() or QCoreApplication(sys.argv)
WIN, MAC = "MavGCS-V9.9.9-windows.zip", "MavGCS-V9.9.9-macos-x86_64.zip"


def offered(platform, names):
    """What the checker offers on this platform, given these files."""
    reply = json.dumps({"tag_name": "V9.9.9", "assets": [
        {"name": n, "size": 1, "browser_download_url": "https://x/" + n}
        for n in names]}).encode()
    was = update_check.urllib.request.urlopen, sys.platform
    update_check.urllib.request.urlopen = lambda *_a, **_k: io.BytesIO(reply)
    got = []
    checker = update_check.UpdateChecker("V1.0.0")
    checker.result_ready.connect(got.append,
                                 Qt.ConnectionType.DirectConnection)
    try:
        sys.platform = platform
        checker.run()
    finally:
        update_check.urllib.request.urlopen, sys.platform = was
    assert got[0]["ok"] and got[0]["newer"]
    assert got[0]["asset_url"].endswith(got[0]["asset_name"])
    return got[0]["asset_name"]


print("")
for order in ([MAC, WIN], [WIN, MAC]):
    first = "macos" if order[0] == MAC else "windows"
    note("Windows, %s listed first" % first,
         offered("win32", order) == WIN, offered("win32", order))
    note("macOS, %s listed first" % first,
         offered("darwin", order) == MAC, offered("darwin", order))
note("Windows, only the Mac zip up yet: none, not the wrong one",
     offered("win32", [MAC]) == "", offered("win32", [MAC]))
note("macOS, only the Windows zip up yet: none",
     offered("darwin", [WIN]) == "", offered("darwin", [WIN]))
note("a zip that names no system, as before V2.2.0: still offered",
     offered("win32", ["notes.txt", "MavGCS.zip"]) == "MavGCS.zip")
note("a release without a zip: none, as before",
     offered("win32", ["notes.txt"]) == "" and offered("win32", []) == "")

print("")
if fails:
    print("%d FAILED:" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("all passed")
