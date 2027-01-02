# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Derin Hakan Karakurt
#
# Portions derived from Kite Ground Control, Copyright (C) 2026 Marc Hoffmann
# (b14ckyy), https://github.com/b14ckyy/Kite-GC - the terrain radar, ADS-B
# overlay, compass rose and cache size presets, ported to JavaScript and
# modified, 2026-08/09.

"""
Map display built on Leaflet.js, hosted inside a QWebEngineView, with a
QWebChannel bridge so a map click can call back into Python (used for the
"Fly to Here" guided-mode command).
"""

import json
import os
import sys

from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtCore import QEvent, QUrl, QObject, Qt, Signal, Slot

MACOS = sys.platform == "darwin"


def _clear_browser_cache():
    """
    Drop the browser's HTTP cache at startup.

    Everything this page loads - Leaflet and every map tile - now comes
    from our own local proxy, which answers from disk in about a
    millisecond, so the browser cache buys very little here and can cost
    correctness: one stale entry keeps an area blank long after the tile
    is available again.

    Done unconditionally rather than once behind a marker file. A one-shot
    cleanup can be silently used up - a test run consumed it on this
    machine already - leaving the real users it was meant for uncleaned.
    """
    try:
        QWebEngineProfile.defaultProfile().clearHttpCache()
    except Exception:
        pass

LEAFLET_HTML = """
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<link rel="stylesheet" href="%%TILE_PROXY%%/lib/leaflet/leaflet.css" />
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<style>
  html, body, #map { height: 100%; margin: 0; padding: 0; background:#222; }
  .fly-to-btn {
    margin-top: 4px; padding: 4px 10px; cursor: pointer;
    background: #2a6; color: white; border: none; border-radius: 4px;
  }
  /* ACT, in a waypoint's popup: the blue the waypoint turns once the
     aircraft is flying to it, and grey while it could not be. */
  .fly-to-btn.act-btn { background: #2979ff; }
  .fly-to-btn.act-btn:disabled { background: #9aa5ad; cursor: default; }
  /* The Fly To Here bubble, at half opacity so the map shows through it.
     Deliberately the background alone rather than opacity on the whole
     bubble: that would take the coordinates and the button down with it,
     and a position you have to squint at is worse than an opaque box.
     The tip - the little pointer under the bubble - has to match or it
     stays a solid white triangle hanging off a see-through box.
     Scoped by class so the waypoint popups, which hold an input to type
     an altitude into, keep their solid background. */
  .flyto-popup .leaflet-popup-content-wrapper,
  .flyto-popup .leaflet-popup-tip {
    background: rgba(255, 255, 255, 0.5);
    box-shadow: 0 3px 14px rgba(0, 0, 0, 0.25);
  }
  /* Leaflet's #333 was picked to sit on solid white. Through a half
     transparent bubble over dark ground it falls to about 3.7:1, which
     is thin for a coordinate you are about to fly to. Black takes it
     back over 6:1 at the same spot and costs nothing on light ground. */
  .flyto-popup .leaflet-popup-content { color: #000; }
  /* The basemap selector expands downwards into the boxes laid over the
     map. Leaflet parks its control corners at z-index 1000 and every one
     of those boxes is also 1000, so the tie was broken by document order
     - and they are all written after the map, so they won and the open
     selector was covered by Clear Trail and Vectors.

     Lifting the corner rather than the control itself is what actually
     works: .leaflet-top is positioned and carries its own z-index, so it
     opens a stacking context its children cannot climb out of, and
     raising .leaflet-control-layers on its own would do nothing. Only
     this corner moves, and the selector is the only thing in it. */
  .leaflet-top.leaflet-right { z-index: 1200; }
  /* ---- Leaflet's own two controls, in the dark livery everything else
     laid over this map already wears. They ship black-on-white, which
     left the zoom buttons and the basemap selector as the only bright
     boxes on the screen.

     The background is the same rgba(0,0,0,0.6) as the overlay toggles,
     the cache panel and the zoom indicator - and the indicator sits
     directly beneath the +/- buttons deliberately, so matching it
     exactly is what makes those two finally read as one control. ---- */
  /* Both selectors twice over: Leaflet ships a .leaflet-touch variant of
     each of these that sets a dark 2px border, and two classes beat one,
     so on a touchscreen machine the single-class form is simply ignored.
     This laptop has a touchscreen, which is how that was caught. */
  .leaflet-bar,
  .leaflet-control-layers,
  .leaflet-touch .leaflet-bar,
  .leaflet-touch .leaflet-control-layers {
    /* No outline and no shadow. Leaflet gives both of these a light
       border, and a pale edge against the map read as a faint glow around
       the only two boxes that had one - every other box laid over this map
       is a plain rgba(0,0,0,0.6) panel with rounded corners and nothing
       else. These now match them exactly.

       Still written twice over: Leaflet sets that border in a
       .leaflet-touch variant as well, and two classes beat one. */
    border: none;
    box-shadow: none;
  }
  .leaflet-bar a,
  .leaflet-bar a:hover,
  .leaflet-bar a:focus {
    background-color: rgba(0,0,0,0.6);
    color: #ffffff;
    border-bottom-color: rgba(255,255,255,0.15);
  }
  .leaflet-bar a:hover,
  .leaflet-bar a:focus { background-color: rgba(255,255,255,0.22); }
  /* At the zoom limits the button does nothing. Leaflet greys it to
     #f4f4f4 on #bbb, which on a dark ground reads as the enabled state
     rather than the dead one - so it is dimmed instead. */
  .leaflet-bar a.leaflet-disabled,
  .leaflet-bar a.leaflet-disabled:hover {
    background-color: rgba(0,0,0,0.6);
    color: rgba(255,255,255,0.28);
  }
  .leaflet-control-layers {
    background: rgba(0,0,0,0.6);
    color: #ffffff;
    border-radius: 4px;
  }
  /* Leaflet's own layers glyph is a dark PNG meant for a white button,
     and it all but vanishes once the button goes dark. Drawn here in
     white instead, as an inline SVG so it stays sharp at any scale and
     the retina variant needs no separate file. */
  .leaflet-control-layers-toggle,
  .leaflet-retina .leaflet-control-layers-toggle {
    background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='%23ffffff'%3E%3Cpath d='M11.99 18.54l-7.37-5.73L3 14.07l9 7 9-7-1.63-1.27-7.38 5.74zM12 16l7.36-5.73L21 9l-9-7-9 7 1.63 1.27L12 16z'/%3E%3C/svg%3E");
    background-size: 20px 20px;
  }
  .leaflet-control-layers-expanded {
    background: rgba(0,0,0,0.6);
    color: #ffffff;
    font-family: sans-serif;
  }
  .leaflet-control-layers label { cursor: pointer; user-select: none; }
  /* The same blue the cache bar and the radar's focus ring use, so the
     selected basemap is marked in the app's accent rather than the
     browser's default. */
  .leaflet-control-layers-selector { accent-color: #37a8db; cursor: pointer; }
  .leaflet-control-layers-separator {
    border-top-color: rgba(255,255,255,0.15);
  }
  /* The attribution bar was the last white box left on the map once the
     zoom and basemap controls went dark. Restyled rather than hidden:
     OpenStreetMap and Esri both require their credit to stay visible, and
     it is Leaflet's own too. Written with .leaflet-container in front to
     match the specificity Leaflet sets its own background at, which is
     two classes - the same trap as the touch borders above. */
  .leaflet-container .leaflet-control-attribution {
    background: rgba(0,0,0,0.6);
    color: #b8c0c6;
  }
  .leaflet-control-attribution a { color: #6fc3e8; }
  .leaflet-control-attribution a:hover,
  .leaflet-control-attribution a:focus { color: #9ad8f2; }
  #video-btn {
    /* Completes the right-hand column. The terrain radar sits at
       bottom:26 and the compass at bottom:234, both 200 wide against
       right:8 - this takes the next slot up, at 234 + 200 + 8, so the
       three share an edge and read as one stack rather than three things
       that happen to be near each other.

       Black rather than the panels' rgba(30,30,30): those are surfaces to
       read through, and this is a control to press. */
    position: absolute; bottom: 442px; right: 8px;
    /* 202 and border-box, not 200: the panels below are divs at
       width:200 with a 1px border and no border-box, so their outer edge
       is 202. Matching the outer box is what makes the column line up,
       and pinning it here means the browser's default button padding
       cannot widen it. */
    box-sizing: border-box;
    width: 202px; height: 34px;
    padding: 0;
    margin: 0;
    /* A muted red: enough to separate a control from the two panels
       below it, dark enough not to compete with the compass's north
       needle or with a red warning on the map itself. */
    background: rgba(146,62,62,0.85);
    border: 1px solid rgba(255,255,255,0.10);
    border-radius: 8px;
    color: #fff;
    font-family: sans-serif; font-size: 13px;
    cursor: pointer;
    z-index: 1000;
  }
  #video-btn:hover { background: rgba(170,74,74,0.92); }
  #video-btn:active { background: rgba(120,48,48,1); }

  #qr-btn {
    /* Sized and coloured to sit beside the credit as its equal: the same
       black backing and the same corner radius, square because the icon
       is. Height matches the caption's box - 11px text in 4px padding -
       so the two share a baseline instead of one floating against the
       other. */
    box-sizing: border-box;
    /* 25, deliberately a little taller than the 20px caption beside it
       rather than flush with it. Matching the two exactly was tried and
       looked meaner than it reads here: the caption is text to glance
       at, this is a target to hit, and a couple of pixels of presence is
       what separates the two. The row centres them, so the overhang is
       even top and bottom. */
    width: 25px; height: 25px;
    padding: 0;
    display: flex; align-items: center; justify-content: center;
    background: rgba(0,0,0,0.6);
    border: 1px solid rgba(255,255,255,0.14);
    border-radius: 4px;
    color: #fff;
    cursor: pointer;
    /* The row above ignores clicks so it cannot shadow the map; this one
       element has to take them back. */
    pointer-events: auto;
  }
  #qr-btn:hover { background: rgba(0,0,0,0.8); border-color: rgba(255,255,255,0.30); }
  #qr-btn:active { background: rgba(0,0,0,0.95); }

  #tf-btn {
    /* Top of the left-hand stack: balance at 40, home reach at 109, ETA
       at 162. That one is a single 21px row, so this clears it at 191.
       Same backing, padding and radius as those readouts, because it
       belongs to that column - the border is what says it can be pressed. */
    position: absolute; bottom: 191px; left: 8px;
    box-sizing: border-box;
    padding: 4px 10px;
    background: rgba(0,0,0,0.6);
    border: 1px solid rgba(255,255,255,0.14);
    border-radius: 4px;
    color: #cfd8e0;
    font-family: sans-serif; font-size: 11px;
    cursor: pointer;
    z-index: 1000;
  }
  #tf-btn:hover { border-color: rgba(255,255,255,0.32); }
  /* The same green the active flight mode uses, so "this is on" reads the
     same wherever it appears. */
  #tf-btn.on {
    background: rgba(34,170,102,0.88);
    border-color: rgba(255,255,255,0.25);
    color: #fff; font-weight: bold;
  }
  /* Asked for, not yet confirmed - the amber the mode buttons use for the
     same thing. It sits on top of the green class so a press away from an
     already-on state still reads as pending rather than staying green. */
  #tf-btn.pending {
    background: rgba(216,180,0,0.88);
    border-color: rgba(255,255,255,0.25);
    color: #2a2200; font-weight: bold;
  }

  #compass {
    /* Directly above the terrain radar (which is 200px tall at bottom:26px),
       same size and position so the two read as one stack of instruments.
       Deliberately more transparent than the radar: that one is a data
       display which needs its own ground, while this is a dial you read
       against the map underneath it. */
    position: absolute; bottom: 234px; right: 8px;
    width: 200px; height: 200px;
    background: rgba(30,30,30,0.50);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 8px;
    z-index: 1000;
    overflow: hidden;
    font-family: sans-serif;
  }
  #compass svg { display: block; width: 100%; height: 100%; }
  #compass .cp-face { fill: rgba(0,0,0,0.22); }
  #compass .cp-rim { fill: none; stroke: rgba(255,255,255,0.18); stroke-width: 2; }
  #compass .cp-tick { stroke: rgba(255,255,255,0.55); stroke-width: 1.5; }
  #compass .cp-tick.major { stroke: #ffffff; stroke-width: 2.5; }
  #compass .cp-card {
    fill: #ffffff; font-size: 20px; font-weight: 700;
    text-anchor: middle; dominant-baseline: middle;
  }
  #compass .cp-card.cp-north { fill: #ff4d4d; }
  /* Two markers at the top of the dial. The white one is fixed: the card
     turns under it, so it always marks the nose. The amber one rides the
     card at the course over ground, so the gap between them IS the drift
     angle - it shows up as a separation you can see, rather than as the
     difference between two numbers you have to subtract. */
  #compass .cp-index { fill: #ffffff; }
  #compass .cp-track { fill: #ffc83d; }
  #compass .cp-course {
    fill: #ffa726; font-size: 13px; font-weight: 600;
    text-anchor: middle; dominant-baseline: middle;
  }
  #compass .cp-heading {
    fill: #ffffff; font-size: 25px; font-weight: 700;
    text-anchor: middle; dominant-baseline: middle;
  }
  #compass .cp-windtext {
    fill: #4fc3f7; font-size: 13px; font-weight: 600;
    text-anchor: middle; dominant-baseline: middle;
  }
  #compass #cp-wind { opacity: 0.78; }
  /* Home. Still ends short of the wind arrow's head, so when the two
     happen to point the same way you see two arrowheads at different radii
     rather than one muddled shape - though the margin is now only a few
     pixels. */
  #compass .cp-home-shaft { stroke: #6ee787; stroke-width: 4; stroke-linecap: round; }
  #compass .cp-home-head { fill: #6ee787; }
  /* A darker blue than the wind speed text below it. Same hue, so the
     two still read as one instrument; darker, so the arrow sitting out
     on the card is told apart at a glance from the number in the middle
     rather than the eye having to work out which blue is which. */
  #compass .cp-wind-shaft { stroke: #1e9fd6; stroke-width: 4; stroke-linecap: round; }
  #compass .cp-wind-head { fill: #1e9fd6; }
  #agl-profile {
    /* Immediately left of the terrain radar, sharing its bottom edge and
       its backing, so the two read as one instrument: the radar says
       where the ground is around you, this says where it is along the
       track you are actually making good. Wider than tall because it is
       a side-on slice - distance runs a long way, height does not. */
    position: absolute; bottom: 26px; right: 216px;
    width: 300px; height: 140px;
    background: rgba(30,30,30,0.75);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 8px;
    z-index: 1000;
    overflow: hidden;
    font-family: sans-serif;
    display: none;          /* until there is ground to draw */
  }
  #agl-profile svg { display: block; width: 100%; height: 100%; }
  #agl-profile .ap-cap { fill: #37a8db; font-size: 10px; font-weight: bold; }
  #agl-profile .ap-agl { fill: #fff; font-size: 15px; font-weight: bold; }
  #agl-profile .ap-ahead { fill: #cfd8e0; font-size: 13px; font-weight: bold; }
  /* Turns amber then red as the gap ahead closes - the number is the
     point of the whole panel, so it should not need reading to alarm. */
  #agl-profile .ap-ahead.warn { fill: #e8c33a; }
  #agl-profile .ap-ahead.bad  { fill: #ff6b6b; }
  #agl-profile .ap-axis { stroke: rgba(255,255,255,0.14); stroke-width: 1; }
  #agl-profile .ap-tick { fill: #8e9aa4; font-size: 8px; }
  #agl-profile .ap-ground { fill: rgba(181,160,122,0.55); stroke: #b5a07a; stroke-width: 1; }
  /* Ground standing above the aircraft is not scenery, it is the thing
     you hit, so it is drawn in its own colour rather than the same tan. */
  #agl-profile .ap-ground-high { fill: rgba(200,80,80,0.45); stroke: #e06060; stroke-width: 1; }
  #agl-profile .ap-level { stroke: #37a8db; stroke-width: 1.5; }
  #agl-profile .ap-level-ahead { stroke: #37a8db; stroke-width: 1.5; stroke-dasharray: 5 4; }
  #agl-profile .ap-now { stroke: rgba(255,255,255,0.30); stroke-width: 1; stroke-dasharray: 3 3; }
  #agl-profile .ap-uav-ring { fill: rgba(55,168,219,0.25); stroke: #fff; stroke-width: 2; }
  #agl-profile .ap-uav-dot { fill: #fff; }

  #terrain-radar {
    position: absolute; bottom: 26px; right: 8px;
    width: 200px; height: 200px;
    background: rgba(30,30,30,0.75);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 8px;
    z-index: 1000;
    overflow: hidden;
    font-family: sans-serif;
  }
  #terrain-radar svg { display: block; width: 100%; height: 100%; }
  #terrain-radar .tr-arc { fill: none; stroke: rgba(255,255,255,0.22); stroke-width: 1; }
  #terrain-radar .tr-edge { fill: none; stroke: rgba(255,255,255,0.28); stroke-width: 1; }
  #terrain-radar .tr-hdg { stroke: rgba(255,255,255,0.35); stroke-width: 1; stroke-dasharray: 4 3; }
  #terrain-radar .tr-dist-label { fill: #b8b8b8; }
  #terrain-radar .tr-uav-ring { fill: rgba(55,168,219,0.25); stroke: #fff; stroke-width: 2; }
  #terrain-radar .tr-uav-dot { fill: #fff; stroke: #1a1a1a; stroke-width: 1; }
  #terrain-radar .tr-mode {
    position: absolute; top: 4px; padding: 2px 8px; font-size: 12px; font-weight: 700;
    letter-spacing: 0.05em; color: #37a8db; background: rgba(0,0,0,0.4);
    border: 1px solid rgba(55,168,219,0.4); border-radius: 6px; cursor: pointer;
    font-family: sans-serif;
  }
  #terrain-radar .tr-mode.left { left: 4px; }
  #terrain-radar .tr-mode.right { right: 4px; }
  /* The scale control is a real text input so the value can be typed, but
     it should read as the same chip the mode button on the right is. */
  #terrain-radar input.tr-mode {
    width: 46px; text-align: center; cursor: text; outline: none;
  }
  #terrain-radar input.tr-mode:focus {
    background: rgba(0,0,0,0.75); border-color: #37a8db; color: #ffffff;
  }
  /* Sits to the right of the Follow UAV / ADS-B toggles, spanning the
     same vertical band, rather than stacking underneath them. */
  /* Sits directly under Leaflet's own +/- buttons, matching their width so
     it reads as part of that control. Useful when caching for offline use:
     the cache is per zoom level, so it tells you which one you're filling. */
  /* The fence's own state, written on it. Deliberately loud: this is
     the difference between the aircraft having a fence and not. */
  .fence-state {
    background: rgba(20,20,20,0.82); border: none; box-shadow: none;
    font-family: sans-serif; font-size: 11px; font-weight: 700;
    letter-spacing: 0.4px; padding: 2px 7px; border-radius: 3px;
  }
  .fence-state::before { display: none; }
  .fence-state-wait   { color: #ffc107; }
  .fence-state-failed { color: #ff6b6b; }
  /* Done before the third corner: dimmed, so it reads as not yet - the
     buttons' own white text would otherwise look the same either way. */
  #terrain-upload-control button:disabled { opacity: 0.4; cursor: default; }
  #zoom-indicator {
    position: absolute; top: 76px; left: 10px; width: 30px;
    background: rgba(0,0,0,0.6); color: white;
    padding: 3px 0; border-radius: 4px;
    font-family: sans-serif; font-size: 11px; font-weight: 700;
    text-align: center; z-index: 1000; user-select: none;
  }
  /* The Read button's own box, to the right of the trail controls by as
     much as those are of the cache panel. Hung on them and not given a
     place of its own, as they are as wide as the font makes their words;
     and out of their row, so that they are no wider for it. */
  #read-control {
    position: absolute; top: 0; left: 100%; margin-left: 10px;
    box-sizing: border-box; height: 100%;
    background: rgba(0,0,0,0.6);
    padding: 4px 8px; border-radius: 4px;
    display: flex; align-items: center;
  }
  /* A window too narrow for it there: it would be under the layer selector
     or off the map, and bring a scroll bar. Below the row, then, clear of
     the video button. */
  @media (max-width: 894px) {
    #read-control {
      position: fixed; top: 76px; left: auto; right: 220px;
      margin-left: 0; height: 24px;
    }
  }
  /* Map and Terrain side by side rather than stacked. */
  #tilecache-control .tc-cols { display: flex; gap: 10px; }
  #tilecache-control .tc-col { flex: 1; min-width: 0; }
  #tilecache-control .tc-colsep {
    padding-left: 10px;
    border-left: 1px solid rgba(255,255,255,0.15);
  }
  #tilecache-control {
    position: absolute; top: 10px; left: 166px; width: 430px;
    background: rgba(0,0,0,0.6); color: white;
    padding: 5px 8px 6px; border-radius: 4px;
    font-family: sans-serif; font-size: 12px; z-index: 1000;
  }
  #tilecache-control .tc-row {
    display: flex; align-items: center; gap: 6px; margin-bottom: 4px;
  }
  #tilecache-control .tc-title { flex: 1; user-select: none; }
  #tilecache-control select {
    background: #1e1e1e; color: #fff; border: 1px solid rgba(255,255,255,0.25);
    border-radius: 3px; font-size: 11px; padding: 1px 2px; cursor: pointer;
  }
  #tilecache-control .tc-bar {
    flex: 1; height: 6px; background: rgba(255,255,255,0.15);
    border-radius: 3px; overflow: hidden;
  }
  #tilecache-control .tc-bar > div {
    height: 100%; width: 0%; background: #37a8db; border-radius: 3px;
  }
  #tilecache-control button {
    background: rgba(255,255,255,0.12); color: #fff;
    border: 1px solid rgba(255,255,255,0.25); border-radius: 3px;
    font-size: 10px; padding: 1px 7px; cursor: pointer; font-family: sans-serif;
  }
  #tilecache-control button:hover { background: rgba(255,255,255,0.22); }
  #tilecache-control .tc-text {
    font-size: 10px; color: #b8c0c6; white-space: nowrap;
  }
  .adsb-icon { background: none; border: none; }
  /* Altitude above each waypoint. Absolutely positioned so the icon box
     stays 22x22 and the circle keeps sitting on the exact coordinate. */
  .waypoint-icon .wp-alt-label {
    position: absolute; bottom: 24px; left: 50%; transform: translateX(-50%);
    white-space: nowrap; font-family: sans-serif; font-size: 10px;
    font-weight: 700; color: #ffffff;
    text-shadow: 0 0 3px #000, 0 0 3px #000, 0 0 3px #000;
    pointer-events: none;
  }
  .waypoint-icon .wp-cmd-label {
    position: absolute; left: 50%; transform: translateX(-50%);
    white-space: nowrap; font-family: sans-serif; font-size: 9px;
    font-weight: 700; letter-spacing: 0.5px; color: #7ee08a;
    text-shadow: 0 0 3px #000, 0 0 3px #000, 0 0 3px #000;
    pointer-events: none;
  }
  .waypoint-icon.wp-held > div:last-child {
    box-shadow: 0 0 0 6px rgba(255,255,255,0.55) !important;
  }
  .wp-holding, .wp-holding .leaflet-interactive { cursor: grabbing !important; }
  /* A shape with a tooltip takes the focus when it is clicked, and was given
     the browser's thick orange box around all of it. */
  path.leaflet-interactive:focus { outline: none; }
  .waypoint-icon .wp-agl-label {
    position: absolute; bottom: 24px; left: 50%; transform: translateX(-50%);
    white-space: nowrap; font-family: sans-serif; font-size: 9px;
    font-weight: 700; color: #9fd3a0;
    text-shadow: 0 0 3px #000, 0 0 3px #000, 0 0 3px #000;
    pointer-events: none;
  }
  .adsb-icon .adsb-label {
    position: absolute; top: 34px; left: 50%; transform: translateX(-50%);
    white-space: nowrap; font-family: sans-serif; font-size: 10px;
    font-weight: 700; color: #ffffff;
    text-shadow: 0 0 3px #000, 0 0 3px #000, 0 0 3px #000;
    pointer-events: none;
  }
  .adsb-tip {
    background: rgba(255,255,255,0.95); color: #111;
    border: none; border-radius: 8px; padding: 4px 9px;
    font-family: sans-serif; font-size: 11px; font-weight: 600;
    box-shadow: 0 2px 6px rgba(0,0,0,0.4);
  }
  .adsb-tip::before { border-top-color: rgba(255,255,255,0.95); }
  #terrain-radar .tr-placeholder {
    position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
    color: #888; font-size: 11px; text-align: center; padding: 0 8px;
  }
</style>
</head>
<body>
<div id="map"></div>
<!-- One box, three toggles. They were three separate boxes stacked with
     gaps between them, which read as three unrelated controls rather
     than as the map's overlay switches.

     The slot spans the gap between Leaflet's zoom buttons (which end at
     43px) and the cache panel (which starts at 166px), and centres the
     box in it. Done this way rather than with a measured left offset so
     the box stays centred whatever width its widest label happens to
     render at. It takes no clicks of its own - only the box inside it
     does - or it would swallow map clicks across that whole strip. -->
<div id="overlay-slot" style="
    position: absolute; top: 10px; left: 43px; width: 123px;
    z-index: 1000; display: flex; flex-direction: column;
    align-items: center; gap: 8px;
    pointer-events: none;
">
<div id="overlay-control" style="
    background: rgba(0,0,0,0.6); color: white;
    padding: 5px 8px; border-radius: 4px;
    font-family: sans-serif; font-size: 12px;
    display: flex; flex-direction: column; gap: 5px;
    pointer-events: auto;
">
    <div style="display: flex; align-items: center; gap: 4px;">
        <input type="checkbox" id="follow-checkbox" checked
               onchange="followDrone = this.checked;"
               style="margin: 0; cursor: pointer;">
        <label for="follow-checkbox" style="cursor: pointer; user-select: none;">Follow UAV</label>
    </div>
    <div style="display: flex; align-items: center; gap: 4px;">
        <input type="checkbox" id="adsb-checkbox"
               onchange="setAdsbEnabled(this.checked);"
               style="margin: 0; cursor: pointer;">
        <label for="adsb-checkbox" style="cursor: pointer; user-select: none;">ADS-B</label>
    </div>
    <div style="display: flex; align-items: center; gap: 4px;">
        <input type="checkbox" id="weather-checkbox"
               onchange="setWeatherEnabled(this.checked);"
               style="margin: 0; cursor: pointer;">
        <label for="weather-checkbox" style="cursor: pointer; user-select: none;">Weather</label>
    </div>
</div>
<!-- Terrain Upload, under the switches: the same black, 8px below as the
     boxes in the right-hand column are spaced, and its left edge on the
     switches' left edge (alignTerrainPanel). A longer line widens it to
     the right, where the map is empty under the cache panel, and never
     towards the zoom readout to the left of this column. -->
<div id="terrain-upload-control" style="
    background: rgba(0,0,0,0.6); color: white;
    padding: 5px 8px; border-radius: 4px;
    font-family: sans-serif; font-size: 12px;
    display: flex; flex-direction: column; align-items: center; gap: 5px;
    align-self: flex-start;
    pointer-events: auto;
">
    <button id="tu-start" onclick="terrainUploadPressed();"
            title="Draw an area and load its terrain onto the aircraft's SD card - over the flight controller's own USB cable, disarmed"
            style="background: rgba(255,255,255,0.12); color: #fff;
                   border: 1px solid rgba(255,255,255,0.25); border-radius: 3px;
                   font-family: sans-serif; font-size: 11px; padding: 1px 6px;
                   cursor: pointer;">Terrain Upload</button>
    <span id="tu-title" style="display: none; user-select: none;
                               font-weight: 700;">Terrain Upload</span>
    <span id="tu-text" style="display: none; user-select: none;
                              white-space: nowrap;"></span>
    <div id="tu-buttons" style="display: none; gap: 4px;">
        <button id="tu-done" onclick="finishTerrainArea();" disabled
                title="Load the terrain of this area, and a margin round it"
                style="background: rgba(255,255,255,0.12); color: #fff;
                   border: 1px solid rgba(255,255,255,0.25); border-radius: 3px;
                   font-family: sans-serif; font-size: 11px; padding: 1px 6px;
                   cursor: pointer;">Done</button>
        <button id="tu-cancel" onclick="cancelTerrainArea();"
                title="Discard the drawing"
                style="background: rgba(255,255,255,0.12); color: #fff;
                   border: 1px solid rgba(255,255,255,0.25); border-radius: 3px;
                   font-family: sans-serif; font-size: 11px; padding: 1px 6px;
                   cursor: pointer;">Cancel</button>
        <button id="tu-stop" onclick="stopTerrainUpload();"
                title="Stop loading; what is on the card stays there"
                style="background: rgba(255,255,255,0.12); color: #fff;
                   border: 1px solid rgba(255,255,255,0.25); border-radius: 3px;
                   font-family: sans-serif; font-size: 11px; padding: 1px 6px;
                   cursor: pointer;">Stop</button>
    </div>
</div>
</div>
<div id="zoom-indicator">Z--</div>
<div id="trail-control" style="
    /* Just past the map/terrain cache panel, which runs from 166px to
       612px (430 wide plus its 8px padding either side). The layer
       selector is anchored to the map's right edge, so this sits in the
       gap between the two. */
    position: absolute; top: 10px; left: 622px;
    background: rgba(0,0,0,0.6); color: white;
    padding: 4px 8px; border-radius: 4px;
    font-family: sans-serif; font-size: 12px;
    z-index: 1000; display: flex; align-items: center; gap: 4px;
">
    <button onclick="clearTrail();" title="Erase the red flight trail"
            style="background: rgba(255,255,255,0.12); color: #fff;
                   border: 1px solid rgba(255,255,255,0.25); border-radius: 3px;
                   font-family: sans-serif; font-size: 11px; padding: 1px 6px;
                   cursor: pointer;">Clear Trail</button>
    <!-- Sits in the same flex row as the button rather than at its own
         absolute position, so it stays put if the button's width changes. -->
    <input type="checkbox" id="vectors-checkbox" checked
           onchange="setVectorsEnabled(this.checked);"
           style="margin: 0 0 0 8px; cursor: pointer;">
    <label for="vectors-checkbox" style="cursor: pointer; user-select: none;"
           title="Ground track, nose heading, bearing to waypoint and the current turn"
           >Vectors</label>
    <div id="read-control">
        <button id="plan-read" onclick="readPlanPressed();"
                title="Read the mission and the geofence that are on the aircraft, and show them on the map"
                style="background: rgba(255,255,255,0.12); color: #fff;
                       border: 1px solid rgba(255,255,255,0.25); border-radius: 3px;
                       font-family: sans-serif; font-size: 11px; padding: 1px 6px;
                       cursor: pointer;">Read</button>
    </div>
</div>
<div id="fence-control" style="
    /* Directly under the trail controls, same left edge and the same
       black, so the two read as one column rather than two floating
       boxes. 42px is that box's height plus a 6px gap. */
    position: absolute; top: 42px; left: 622px;
    background: rgba(0,0,0,0.6); color: white;
    padding: 4px 8px; border-radius: 4px;
    font-family: sans-serif; font-size: 12px;
    z-index: 1000; display: flex; align-items: center; gap: 4px;
">
    <input type="checkbox" id="fence-checkbox"
           onchange="setFenceDrawing(this.checked);"
           style="margin: 0; cursor: pointer;">
    <label for="fence-checkbox" style="cursor: pointer; user-select: none;"
           title="Click the map to place fence corners, then Done"
           >Geofence</label>
    <button id="fence-done" onclick="finishFence();" disabled
            title="Send the fence and switch it on, with RTL on breach.&#10;Nothing drawn: switch the stored one on again."
            style="background: rgba(255,255,255,0.12); color: #fff;
                   border: 1px solid rgba(255,255,255,0.25); border-radius: 3px;
                   font-family: sans-serif; font-size: 11px; padding: 1px 6px;
                   margin-left: 6px; cursor: pointer;">Done</button>
    <button id="fence-clear" onclick="fenceClearClicked(event);"
            onpointerdown="fenceHoldBegin(event);" onpointerup="fenceHoldEnd();"
            onpointerleave="fenceHoldEnd();" onpointercancel="fenceHoldEnd();"
            title="Click: discard the drawing and switch the fence off.&#10;Hold 3s: also delete its points from the aircraft."
            style="background: rgba(255,255,255,0.12); color: #fff;
                   border: 1px solid rgba(255,255,255,0.25); border-radius: 3px;
                   font-family: sans-serif; font-size: 11px; padding: 1px 6px;
                   cursor: pointer;">Clear</button>
</div>
<div id="tilecache-control">
  <div class="tc-cols">
    <div class="tc-col">
        <div class="tc-row">
            <span class="tc-title">Map</span>
            <select id="tc-limit" onchange="setTileCacheLimit(this.value);">
                <!-- 500 MB by default, matching what the app applies at
                     startup. Caching map tiles is what makes a previously
                     flown area work with no internet at the field, and half
                     a gigabyte is a few hundred square kilometres. The app
                     overwrites this selection with the saved preference as
                     soon as the page loads; the value here only has to
                     agree with that default so the two never disagree. -->
                <option value="0">No Cache</option>
                <option value="100">100 MB</option>
                <option value="200">200 MB</option>
                <option value="500" selected>500 MB</option>
                <option value="1024">1 GB</option>
                <option value="2048">2 GB</option>
                <option value="5120">5 GB</option>
            </select>
        </div>
        <div class="tc-row">
            <div class="tc-bar"><div id="tc-fill"></div></div>
            <button onclick="clearTileCache();">Clear</button>
        </div>
        <div id="tc-text" class="tc-text">&nbsp;</div>
    </div>

    <div class="tc-col tc-colsep">
        <div class="tc-row">
            <span class="tc-title">Terrain</span>
            <!-- Bigger steps than the map: one elevation tile is ~40MB, and
                 it defaults to caching because a terrain radar that
                 re-downloaded 40MB per fix would be unusable. -->
            <select id="tr-limit" onchange="setTerrainCacheLimit(this.value);">
                <option value="0">No Cache</option>
                <option value="512">500 MB</option>
                <option value="1024">1 GB</option>
                <option value="2048" selected>2 GB</option>
                <option value="5120">5 GB</option>
                <option value="10240">10 GB</option>
            </select>
        </div>
        <div class="tc-row">
            <div class="tc-bar"><div id="tr-fill"></div></div>
            <button onclick="clearTerrainCache();">Clear</button>
        </div>
        <div id="tr-text" class="tc-text">&nbsp;</div>
    </div>
  </div>
</div>
<div id="rth-readout" style="
    /* Directly above the balance indicator, which is 63px tall and sits
       at 40, so this clears it with a 6px gap. Same left edge and the
       same black as the credit line, so the corner reads as one stack
       rather than several unrelated labels. */
    position: absolute; bottom: 109px; left: 8px;
    background: rgba(0,0,0,0.6); color: #cfd8e0;
    padding: 4px 8px; border-radius: 4px;
    font-family: sans-serif; font-size: 11px; white-space: nowrap;
    z-index: 1000; pointer-events: none; display: none;
"></div>
<div id="eta-readout" style="
    /* Top of the same left-hand stack: balance at 40, home reach at 109.
       That one is three rows and 46px tall, so this sits at 162 to clear
       it by 7px. Worth remembering that the box below is anchored by its
       bottom edge, so every row added to it grows upward into this one -
       both times a row was added, they overlapped by six until this
       number was moved. */
    position: absolute; bottom: 162px; left: 8px;
    background: rgba(0,0,0,0.6); color: #cfd8e0;
    padding: 4px 8px; border-radius: 4px;
    font-family: sans-serif; font-size: 11px; white-space: nowrap;
    z-index: 1000; pointer-events: none; display: none;
"></div>
<div id="cog-readout" style="
    /* Directly above the credit line, same styling, so the two read as one
       corner rather than two competing labels. */
    position: absolute; bottom: 40px; left: 8px;
    background: rgba(0,0,0,0.6);
    padding: 4px 6px 3px 6px; border-radius: 4px;
    font-family: sans-serif;
    /* Fixed to the widest caption the app can produce, measured at this
       font: Slightly nose heavy (+100us) comes to 129px. The gauge must
       not resize as the verdict changes - a box that grows and shrinks
       in the corner of the map is a distraction, and the aeroplane
       inside would shift with it. No quote marks in here: this is a
       double-quoted HTML attribute, and one would end it early and
       silently drop everything after it. */
    width: 134px;
    z-index: 1000; pointer-events: none; display: none;
">
    <!-- Rendered at 90% of the space it is drawn in, and cropped to the
         aeroplane: the coordinates below, and the marker's travel, stay
         as written while the black behind them stops at the wingtips. -->
    <svg id="cog-svg" width="108" height="39.6" viewBox="16 0 120 44"
         style="display: block; margin: 0 auto;">
        <!-- Plan view, nose to the left, so fore and aft run the way the
             marker slides. Drawn once; only the marker moves. -->
        <g id="cog-plane" fill="#8f9aa3">
            <!-- Blunt nose at the left, tapering to a point at the tail.
                 Which end is the nose IS the meaning here, so the two ends
                 must never look alike. -->
            <path d="M17.8,22 Q17.8,15.5 37.6,15.5 L113.2,18.5 L133,22
                     L113.2,25.5 L37.6,28.5 Q17.8,28.5 17.8,22 Z"/>
            <!-- Main wing, swept back, centred on the neutral line. -->
            <path d="M57.4,17 L82.6,17 L91.6,2 L77.2,2 Z"/>
            <path d="M57.4,27 L82.6,27 L91.6,42 L77.2,42 Z"/>
            <!-- Tailplane: clearly the smaller pair, and well aft. -->
            <path d="M107.8,19 L120.4,19 L125.8,10 L116.8,10 Z"/>
            <path d="M107.8,25 L120.4,25 L125.8,34 L116.8,34 Z"/>
            <!-- The fin, edge on from above - a last cue for the tail. -->
            <path d="M102.4,20.4 L131.2,21.5 L131.2,22.5 L102.4,23.6 Z"
                  fill="#c3ced6"/>
        </g>
        <!-- Where a balanced aircraft would sit, so the marker has
             something to be displaced from. -->
        <line id="cog-neutral" x1="70" y1="6" x2="70" y2="38"
              stroke="#3dff85" stroke-width="1.4"
              stroke-dasharray="3 2.5" opacity="0.95"/>
        <!-- The surveyor's centre-of-gravity symbol: a quartered circle.
             Recognisable to anyone who has balanced an aeroplane. -->
        <g id="cog-marker">
            <circle cx="70" cy="22" r="6.5" fill="#ffffff"
                    stroke="#111" stroke-width="1"/>
            <path d="M70,15.5 A6.5,6.5 0 0,1 76.5,22 L70,22 Z" fill="#111"/>
            <path d="M70,28.5 A6.5,6.5 0 0,1 63.5,22 L70,22 Z" fill="#111"/>
        </g>
    </svg>
    <!-- One line, always. nowrap keeps the longest verdict on a single
         row; the ellipsis is a backstop so that even an unforeseen
         caption truncates instead of resizing the gauge. -->
    <div id="cog-label" style="font-size: 10px; color: #cfd8e0;
         text-align: center; margin-top: 1px; line-height: 1.15;
         white-space: nowrap; overflow: hidden;
         text-overflow: ellipsis;"></div>
</div>
<!-- The credit and the QR button ride in one row so the button stays
     beside the text whatever the text measures - the caption is a name
     and names are not a fixed width. The row itself takes no clicks;
     only the button inside it does. -->
<div id="credit-row" style="
    position: absolute; bottom: 8px; left: 8px;
    display: flex; align-items: center; gap: 6px;
    z-index: 1000; pointer-events: none;
">
  <div id="credit" style="
      background: rgba(0,0,0,0.6); color: white;
      padding: 4px 10px; border-radius: 4px;
      font-family: sans-serif; font-size: 11px;
  ">Created by Derin Hakan Karakurt</div>
  <button id="qr-btn" type="button"
          title="Show the aircraft's last position as a QR code, to scan with a phone">
    <!-- Drawn rather than an image file, the same way the globe icon on
         Fly To is: at this size a scaled bitmap turns the fine squares
         into mush, and this stays crisp at any display scaling. Three
         finder squares and a few modules - a QR code at a glance, not a
         scannable one. -->
    <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
      <g fill="currentColor">
        <path d="M3 3h7v7H3V3zm2 2v3h3V5H5z"/>
        <path d="M14 3h7v7h-7V3zm2 2v3h3V5h-3z"/>
        <path d="M3 14h7v7H3v-7zm2 2v3h3v-3H5z"/>
        <rect x="14" y="14" width="3" height="3"/>
        <rect x="18" y="18" width="3" height="3"/>
        <rect x="14" y="19" width="2" height="2"/>
        <rect x="19" y="14" width="2" height="2"/>
      </g>
    </svg>
  </button>
</div>
<button id="video-btn" type="button"
        title="Show a camera or capture card in its own window">Live Video</button>
<button id="tf-btn" type="button"
        title="TERRAIN_FOLLOW on the aircraft - green when it is on">Terrain Follow</button>
<div id="compass" title="Heading (white), course over ground (orange), wind (blue)">
    <svg id="cp-svg" viewBox="0 0 200 200">
        <circle class="cp-face" cx="100" cy="100" r="94" />
        <circle class="cp-rim" cx="100" cy="100" r="94" />
        <!-- Everything inside this group turns with the aircraft, so the
             card is heading-up: what is at the top is straight ahead. -->
        <g id="cp-rose">
            <g id="cp-ticks"></g>
            <!-- Points the way the wind is blowing TO. Drawn pointing up so
                 a rotation of B aims it at bearing B. Placed before the
                 cardinals so that where it reaches out far enough to cross
                 them, they paint over it and stay the readable thing. -->
            <g id="cp-wind" style="display:none">
                <line class="cp-wind-shaft" x1="100" y1="72" x2="100" y2="42" />
                <path class="cp-wind-head" d="M100,28 L91,46 L100,41 L109,46 Z" />
            </g>
            <g id="cp-home" style="display:none">
                <line class="cp-home-shaft" x1="100" y1="66" x2="100" y2="46" />
                <path class="cp-home-head" d="M100,34 L92,50 L100,45 L108,50 Z" />
            </g>
            <text class="cp-card cp-north" x="100" y="34">N</text>
            <text class="cp-card" x="166" y="100">E</text>
            <text class="cp-card" x="100" y="166">S</text>
            <text class="cp-card" x="34" y="100">W</text>
            <!-- Course over ground, riding the card at its own bearing. -->
            <path class="cp-track" id="cp-trackmark" d="M100,28 L91,6 L109,6 Z"
                  style="display:none" />
        </g>
        <path class="cp-index" d="M100,4 L94,22 L106,22 Z" />
        <text class="cp-course" id="cp-course" x="100" y="79">---</text>
        <text class="cp-heading" id="cp-heading" x="100" y="103">---</text>
        <text class="cp-windtext" id="cp-windtext" x="100" y="134">--</text>
    </svg>
</div>
<div id="agl-profile" title="Height above ground along the track: behind on the left, ahead on the right">
    <svg id="ap-svg" viewBox="0 0 300 140">
        <!-- Painted in order, so what comes last sits on top. The flight
             path is scaled to the ground rather than to itself, which
             means a climb or descent runs out of the plot box - and it is
             allowed to carry on to the edge of the panel, passing behind
             the readouts and the axis labels rather than stopping dead at
             an invisible line. Nothing clips it: the panel's own
             overflow does that at the edge, which is where it belongs.
             Hence the order here - grid, ground, path, marker, then every
             piece of text. -->
        <g id="ap-grid"></g>
        <path id="ap-ground" class="ap-ground" d="" />
        <path id="ap-ground-high" class="ap-ground-high" d="" />
        <path id="ap-level-back" class="ap-level" fill="none" d="" />
        <line id="ap-level-fwd" class="ap-level-ahead" x1="0" y1="0" x2="0" y2="0" />
        <line id="ap-now" class="ap-now" x1="0" y1="0" x2="0" y2="0" />
        <circle id="ap-uav-ring" class="ap-uav-ring" cx="0" cy="0" r="6" />
        <circle id="ap-uav-dot" class="ap-uav-dot" cx="0" cy="0" r="2" />
        <g id="ap-labels"></g>
        <text id="ap-cap" class="ap-cap" x="96" y="18" text-anchor="end">AGL</text>
        <text id="ap-agl" class="ap-agl" x="100" y="19">--</text>
        <text id="ap-ahead" class="ap-ahead" x="292" y="18" text-anchor="end">--</text>
    </svg>
</div>
<div id="terrain-radar">
    <svg id="tr-svg" viewBox="0 0 200 200" style="display:none;">
        <defs>
            <clipPath id="tr-fan-clip"><path id="tr-fan-sector" d="" /></clipPath>
        </defs>
        <g id="tr-cells" clip-path="url(#tr-fan-clip)" opacity="0.85"></g>
        <g id="tr-arcs"></g>
        <path id="tr-edges" class="tr-edge" d="" />
        <line id="tr-hdg-line" class="tr-hdg" x1="100" y1="0" x2="100" y2="0" />
        <g id="tr-labels"></g>
        <circle id="tr-uav-ring" class="tr-uav-ring" cx="100" cy="191" r="6" />
        <circle id="tr-uav-dot" class="tr-uav-dot" cx="100" cy="191" r="3" />
    </svg>
    <div id="tr-placeholder" class="tr-placeholder">Terrain Radar - no data</div>
    <input class="tr-mode left" id="tr-scale-input" type="text" value="120m"
           title="Clearance colour scale - type a value in metres and press Enter">
    <button class="tr-mode right" onclick="toggleTerrainMode()" id="tr-mode-btn">REL</button>
</div>
<script>
// Substituted by MapView with the local tile proxy's address (see
// tile_cache.py) - the map's layers are all served through it.
var TILE_PROXY = '%%TILE_PROXY%%';

// Set up before Leaflet loads and stays independent of it, so a map/tile
// failure can't also take down the fly-to bridge.
var bridge = null;
new QWebChannel(qt.webChannelTransport, function(channel) {
    bridge = channel.objects.bridge;
});

function flyToHere(lat, lon) {
    if (bridge) {
        bridge.flyToHere(lat, realLon(lon));
    }
}

// The Video button. Leaflet's own helpers stop the click reaching the map
// underneath: without them, pressing this while "Queue waypoints on map
// click" is on would also drop a waypoint behind the button.
function wireVideoButton() {
    var btn = document.getElementById('video-btn');
    if (!btn) { return; }
    L.DomEvent.disableClickPropagation(btn);
    L.DomEvent.disableScrollPropagation(btn);
    btn.addEventListener('click', function (e) {
        e.preventDefault();
        if (bridge) { bridge.videoRequested(); }
    });
}

// What the aircraft last said TERRAIN_FOLLOW is. The button sends the
// opposite of this, so it toggles what is actually set rather than what
// was last pressed here - those differ the moment anything else changes
// it.
var terrainFollowOn = false;

function setTerrainFollow(on, pending) {
    var btn = document.getElementById('tf-btn');
    terrainFollowOn = !!on;
    if (!btn) { return; }
    btn.classList.toggle('on', !!on);
    btn.classList.toggle('pending', !!pending);
}

function wireTerrainFollowButton() {
    var btn = document.getElementById('tf-btn');
    if (!btn) { return; }
    L.DomEvent.disableClickPropagation(btn);
    L.DomEvent.disableScrollPropagation(btn);
    btn.addEventListener('click', function (e) {
        e.preventDefault();
        if (bridge) { bridge.terrainFollowRequested(!terrainFollowOn); }
    });
}

function wireQrButton() {
    var btn = document.getElementById('qr-btn');
    if (!btn) { return; }
    // Without these the press also reaches the map underneath and drops a
    // waypoint or opens Fly To, which is the last thing wanted from a
    // button sitting on top of it.
    L.DomEvent.disableClickPropagation(btn);
    L.DomEvent.disableScrollPropagation(btn);
    btn.addEventListener('click', function (e) {
        e.preventDefault();
        if (bridge) { bridge.qrRequested(); }
    });
}

// Each waypoint gets a stable id so an altitude edit can name exactly
// which point it applies to, whichever batch it belongs to.
var wpSeq = 0;
// Mission default, echoed back from Python once a mission has been sent,
// so a point with no altitude of its own shows the value it will actually fly.
var wpDefaultAlt = null;

function setWaypointDefaultAlt(alt) {
    wpDefaultAlt = alt;
    // Points with no altitude of their own now have a number to show.
    refreshWaypointIcons();
}

// What a waypoint's altitude is measured from. Relative - above home -
// is the default and the only one this had before, so it is the one that
// says nothing: a mission planned without touching the frame looks
// exactly as it always did.
var WP_FRAME_TAGS = {ABSOLUTE: ' amsl', TERRAIN: ' terr'};

// Spelt out in the popup, where a height is typed. "Relative" and
// "Absolute" name a datum without saying what it is, and getting the two
// the wrong way round puts an aeroplane underground.
var WP_FRAME_NOTES = {
    RELATIVE: '', ABSOLUTE: ', above sea level',
    TERRAIN: ', above the terrain',
};

// What a waypoint can be. Loiter is here because the Start Mission
// dialog can put it on the last point, and a popup that did not offer it
// would show that point as an ordinary waypoint and silently turn it
// back into one the moment Apply was pressed.
var WP_TYPES = [
    ['WAYPOINT', 'Waypoint'], ['LAND', 'Land'], ['LOITER', 'Loiter'],
];
// The badge drawn above the marker, and its colour. An ordinary waypoint
// has none - it is the default, and a badge on every point would say
// nothing. Green reads as "this is where it comes down"; blue as "this
// is where it stays".
var WP_CMD_BADGES = {LAND: ['LAND', '#7ee08a'], LOITER: ['LOITER', '#8ab4f8']};

function wpTypeOptions(current) {
    var html = '';
    for (var i = 0; i < WP_TYPES.length; i++) {
        var key = WP_TYPES[i][0];
        html += '<option value="' + key + '"' +
                (current === key ? ' selected' : '') + '>' +
                WP_TYPES[i][1] + '</option>';
    }
    return html;
}

function wpFrameTag(m) {
    return WP_FRAME_TAGS[m._wpFrame] || '';
}

function wpFrameNote(m) {
    return WP_FRAME_NOTES[m._wpFrame] || '';
}

// The frame chosen for the mission, applied to every point in it. Echoed
// back from Python the same way the default altitude is, because the map
// has to label the height it shows with what that height is measured
// from - "120m" alone means three different places.
//
// The batch being sent, not every marker on the map: an older mission
// still drawn was sent with whatever frame it was sent with, and
// relabelling it would rewrite history.
function setWaypointFrame(frame) {
    for (var i = 0; i < waypointMarkers.length; i++) {
        var m = waypointMarkers[i];
        if (m && m._wpId) { m._wpFrame = frame; }
    }
    refreshWaypointIcons();
}

// The altitude a waypoint will actually be flown at: its own if it has
// one, otherwise the mission default. Blank until either is known.
function wpAltText(m) {
    var a = (m._wpAlt !== null && m._wpAlt !== undefined) ? m._wpAlt : wpDefaultAlt;
    if (a === null || a === undefined) return '';
    // To the centimetre, which is what the aircraft keeps: 82.5 typed was
    // flown at 82.5 and labelled 83. A whole number shows as one.
    return Math.round(a * 100) / 100 + 'm' + wpFrameTag(m)
        + (wpIsDirty(m) ? ' *' : '');
}

// The aircraft says it has no terrain data. A height above the ground is
// flown against its own, not ours: without any, a point measured from the
// terrain was marked "120m agl" in a calm green, and flown 120 m above home.
var vehicleLacksTerrain = false;
var WP_NO_TERRAIN = 'no terrain data';
var WP_TOO_HIGH = ' - too high to land';

function setVehicleLacksTerrain(on) {
    vehicleLacksTerrain = on;
    refreshWaypointIcons();
}

// How far above the ground a waypoint sits, once Python has worked it
// out. Blank until then, and blank for a point with no terrain data -
// which is not the same as a clearance of zero and must not look like
// one.
//
// A landing is flown down to its height, and ends there: at 396 m above the
// ground it had the same calm green as one on the runway. Not before 50 m,
// which no terrain data is wrong by on a field, nor any tree or roof high.
var LAND_TOO_HIGH_M = 50;

// And it is meant to reach the ground: 0 m above it was drawn in red, on
// every landing above the terrain. Only this far under it is it in a hill;
// less is what home and the terrain data differ by. As in Python
// (WaypointTerrainWorker), which judges the leg into it.
var LAND_UNDER_M = 10;

function wpLandsTooHigh(m) {
    return m._wpCmd === 'LAND' && m._clearance !== null
        && m._clearance !== undefined && m._clearance > LAND_TOO_HIGH_M;
}

function wpAglText(m) {
    if (vehicleLacksTerrain && m._wpFrame === 'TERRAIN') return WP_NO_TERRAIN;
    if (m._clearance === null || m._clearance === undefined) return '';
    if (wpLandsTooHigh(m)) {
        return Math.round(m._clearance) + 'm agl' + WP_TOO_HIGH;
    }
    // Negative carries its own minus sign, so both cases read the same
    // way: the height above the ground, which for a point inside a hill
    // is simply below zero.
    return Math.round(m._clearance) + 'm agl';
}

// An altitude edited since the vehicle last accepted this mission, or the
// point dragged elsewhere. Until Update is pressed the aircraft will still
// fly the old figure, so the map must not show the new one as though it
// were live.
function wpIsDirty(m) {
    return !!m._wpSent
        && m._wpSentAlt !== undefined
        && (m._wpAlt !== m._wpSentAlt
            || (m._wpCmd || 'WAYPOINT') !== m._wpSentCmd
            || wpIsMoved(m));
}

// Not where the aircraft has it. The place goes through Python and back:
// a hundredth of a millimetre is none.
function wpIsMoved(m) {
    if (!m._wpSentAt) { return false; }
    var at = m.getLatLng();
    return Math.abs(at.lat - m._wpSentAt[0]) > 1e-10
        || Math.abs(at.lng - lonBeside(m._wpSentAt[1], at.lng)) > 1e-10;
}

// What has just left for the vehicle, [[id, altitude, type, [lat, lon]], ...].
// Kept apart from what the markers say, which can be edited again before
// the vehicle has answered.
function noteMissionSending(sent) {
    var byId = {};
    for (var i = 0; i < sent.length; i++) { byId[sent[i][0]] = sent[i]; }
    for (var j = 0; j < sentLayers.length; j++) {
        var m = sentLayers[j];
        if (m && m._wpId && byId[m._wpId] !== undefined) {
            m._wpSendingAlt = byId[m._wpId][1];
            m._wpSendingCmd = byId[m._wpId][2];
            m._wpSendingAt = byId[m._wpId][3];
        }
    }
}

// Called once the VEHICLE has acknowledged the mission - not when we press
// send, so a failed or lost upload keeps showing as pending. What it has
// is what was sent, not what the marker says by now: an altitude edited in
// between was shown as live, and the aircraft flew the old one.
function markMissionSent() {
    replacedLayers = [];
    for (var i = 0; i < sentLayers.length; i++) {
        var m = sentLayers[i];
        if (m && m._wpId) {
            m._wpSentAlt = (m._wpSendingAlt !== undefined)
                ? m._wpSendingAlt : m._wpAlt;
            m._wpSentCmd = (m._wpSendingCmd !== undefined)
                ? m._wpSendingCmd : (m._wpCmd || 'WAYPOINT');
            if (m._wpSendingAt) { m._wpSentAt = m._wpSendingAt; }
        }
    }
    refreshWaypointIcons();
    refreshActButton();
}

// A Start Mission that never got through, with the next mission already
// being drawn: the aircraft has none of these, so all of them say so.
function markMissionUnsent() {
    for (var i = 0; i < sentLayers.length; i++) {
        var m = sentLayers[i];
        if (m && m._wpId && m._wpSentAlt === undefined) {
            m._wpSentAlt = null;
            m._wpSentCmd = null;
        }
    }
    refreshWaypointIcons();
}

// A waypoint Python has changed: the Start Mission dialog made a loiter of
// a landing, at the mission's altitude. Without this the marker went on
// saying LAND at 0 m, and Apply would have sent that.
function setWaypointKind(id, cmd, alt) {
    for (var i = 0; i < allWaypointLayers.length; i++) {
        var m = allWaypointLayers[i];
        if (!m || m._wpId !== id) { continue; }
        m._wpCmd = cmd;
        m._wpAlt = alt;
        refreshWpIcon(m);
        // Left open over Start Mission, its window still had the old type,
        // and Apply in it took the loiter out of the mission again.
        if (m.isPopupOpen && m.isPopupOpen()) { m.closePopup(); }
    }
}

function refreshWaypointIcons() {
    for (var i = 0; i < allWaypointLayers.length; i++) {
        var m = allWaypointLayers[i];
        if (m && m._wpId) {
            refreshWpIcon(m);
        }
    }
}

// Which waypoints sit at or below the ground under them, worked out in
// Python where home's height above sea level and the terrain tiles both
// live. An empty list clears every warning, which is also what arrives
// when the answer is not known - so a stale red never outlives the
// reason for it.
// Legs whose straight line passes through the ground, drawn as a red
// overlay on top of the dashed mission line rather than by recolouring
// it. The mission line is one polyline through every point, so there is
// no per-leg style to change - and an overlay also leaves the original
// visible underneath, which keeps the route readable where it is bad.
var legWarningLayers = [];

// Waypoints outside the fence, and legs that leave it. ArduPilot flies
// an AUTO mission without consulting the fence at all, so this is the
// only warning there is - and it is a warning, not a veto.
var fenceLegLayers = [];

function setFenceViolations(outsideIds, legs) {
    var flagged = {};
    for (var i = 0; i < outsideIds.length; i++) { flagged[outsideIds[i]] = true; }
    var byId = {};
    for (var j = 0; j < allWaypointLayers.length; j++) {
        var m = allWaypointLayers[j];
        if (m && m._wpId) {
            m._outsideFence = !!flagged[m._wpId];
            byId[m._wpId] = m;
        }
    }
    for (var k = 0; k < fenceLegLayers.length; k++) {
        map.removeLayer(fenceLegLayers[k]);
    }
    fenceLegLayers = [];
    for (var n = 0; n < legs.length; n++) {
        var a = byId[legs[n][0]], b = byId[legs[n][1]];
        if (!a || !b) { continue; }
        var line = L.polyline([a.getLatLng(), b.getLatLng()],
                              {color: '#ef6c00', weight: 4, opacity: 0.8,
                               dashArray: '10,6'}).addTo(map);
        line.bindTooltip('leaves the geofence', {sticky: true});
        fenceLegLayers.push(line);
    }
    refreshWaypointIcons();
}

function setLegClearances(legs) {
    for (var i = 0; i < legWarningLayers.length; i++) {
        map.removeLayer(legWarningLayers[i]);
    }
    legWarningLayers = [];
    if (!legs || !legs.length) { return; }

    var byId = {};
    for (var j = 0; j < allWaypointLayers.length; j++) {
        var m = allWaypointLayers[j];
        if (m && m._wpId) { byId[m._wpId] = m; }
    }
    for (var k = 0; k < legs.length; k++) {
        var fromId = legs[k][0], toId = legs[k][1], worst = legs[k][2];
        if (worst > 0) { continue; }
        var a = byId[fromId], b = byId[toId];
        if (!a || !b || underTheHand(a) || underTheHand(b)) { continue; }
        var line = L.polyline([a.getLatLng(), b.getLatLng()],
                              {color: '#d32f2f', weight: 4, opacity: 0.85})
                    .addTo(map);
        line.bindTooltip(Math.round(worst) + 'm agl at its worst',
                         {sticky: true});
        line._wpEnds = [a, b];
        legWarningLayers.push(line);
    }
}

function setWaypointClearances(pairs) {
    var byId = {};
    for (var i = 0; i < pairs.length; i++) { byId[pairs[i][0]] = pairs[i][1]; }
    for (var j = 0; j < allWaypointLayers.length; j++) {
        var m = allWaypointLayers[j];
        if (!m || !m._wpId) { continue; }
        if (Object.prototype.hasOwnProperty.call(byId, m._wpId)
                && !underTheHand(m)) {
            m._clearance = byId[m._wpId];
            m._belowTerrain = m._clearance <= (
                m._wpCmd === 'LAND' || m._wpCmd === 'VTOL_LAND'
                    ? -LAND_UNDER_M : 0);
        } else {
            // Not judged this time round - no home altitude, or no
            // terrain tile. Forget rather than keep: a stale figure is
            // worse than none.
            m._clearance = null;
            m._belowTerrain = false;
        }
    }
    refreshWaypointIcons();
}

function wpPopupHtml(m) {
    var own = (m._wpAlt !== null && m._wpAlt !== undefined);
    var shown = own ? m._wpAlt : (wpDefaultAlt !== null ? wpDefaultAlt : '');
    var hint = own ? '' :
        '<div style="font-size:10px;color:#aaa">mission default</div>';
    if (wpIsDirty(m)) {
        hint = '<div style="font-size:10px;color:#ffc107">not sent yet - ' +
               'press Update</div>';
    }
    var cmd = m._wpCmd || 'WAYPOINT';
    var isLand = (cmd === 'LAND');
    wpAltBeforeLand = null;
    // A landing point's altitude is where it touches down, which is the
    // ground - so it says 0 rather than inheriting the mission's cruise
    // height, which would be a landing thirty metres up.
    var landNote = isLand
        ? '<div style="font-size:10px;color:#7ee08a">touchdown height</div>'
        : '';
    return '<div style="text-align:center;min-width:150px">' +
           '<b>Waypoint ' + m._wpNum + '</b>' +
           '<div style="margin:4px 0">Type</div>' +
           '<select id="wp-cmd-input" onchange="wpTypeChanged()" ' +
           'style="width:96px;text-align:center">' +
           wpTypeOptions(cmd) + '</select>' +
           '<div style="margin:4px 0">Altitude (m)' + wpFrameNote(m) +
           '</div>' +
           '<input id="wp-alt-input" type="text" value="' + shown + '" ' +
           'style="width:70px;text-align:center" ' +
           'onkeydown="if(event.key===&quot;Enter&quot;){applyWaypoint(' +
           m._wpId + ');}">' + (isLand ? landNote : hint) +
           '<div style="margin-top:6px">' +
           '<button class="fly-to-btn" onclick="applyWaypoint(' + m._wpId +
           ')">Apply</button> ' +
           '<button id="wp-act-btn" class="fly-to-btn act-btn" ' +
           'title="Fly to this waypoint now (AUTO only)" ' +
           'onclick="actWaypoint(' + m._wpId + ')"' +
           (wpCanAct(m) ? '' : ' disabled') + '>ACT</button></div></div>';
}

// ACT: leave the leg being flown and go to this waypoint now. Offered only
// in AUTO - in RTL or LOITER it would change nothing that can be seen - and
// only for a point the aircraft has accepted and is not flying to already.
var wpActReady = false;

function wpCanAct(m) {
    return wpActReady && !!m._wpSent && !!m._wpSentCmd && !m._wpActive;
}

function setWaypointActReady(on) {
    wpActReady = !!on;
    refreshActButton();
}

// The popup can be open while the aircraft changes mode or waypoint.
function refreshActButton() {
    var btn = document.getElementById('wp-act-btn');
    if (!btn) { return; }
    for (var i = 0; i < allWaypointLayers.length; i++) {
        var m = allWaypointLayers[i];
        if (m && m._wpId && m.isPopupOpen && m.isPopupOpen()) {
            btn.disabled = !wpCanAct(m);
        }
    }
}

// Python asks the aircraft. The blue follows once the aircraft says that it
// is flying there, as it does on any other leg.
function actWaypoint(id) {
    if (bridge) { bridge.waypointAct(id); }
    map.closePopup();
}

// Height held aside while a point is switched to Land, so switching back
// in the same popup puts it back rather than leaving the pilot to retype
// what they had.
var wpAltBeforeLand = null;

// Choosing Land drops the altitude to 0 there and then, where it can be
// seen, rather than silently at upload. The altitude of a landing is
// where it touches down, and inheriting the mission's cruise height would
// upload a landing fifty metres up - which is what this used to do, since
// the box arrives pre-filled with that default and a filled box was taken
// as a deliberate choice.
function wpTypeChanged() {
    var cmdEl = document.getElementById('wp-cmd-input');
    var altEl = document.getElementById('wp-alt-input');
    if (!cmdEl || !altEl) { return; }
    if (cmdEl.value === 'LAND') {
        if (String(altEl.value) !== '0') { wpAltBeforeLand = altEl.value; }
        altEl.value = '0';
    } else if (wpAltBeforeLand !== null) {
        altEl.value = wpAltBeforeLand;
        wpAltBeforeLand = null;
    }
}

// The altitude typed into the box. "120,5" is a hundred and twenty and a
// half wherever the decimal point is a comma; with the comma simply dropped
// it was sent as 1205. "1,200" goes on being twelve hundred.
function wpTypedAlt(text) {
    var t = String(text).replace(/[^0-9.,]/g, '');
    if (/^[0-9]+,[0-9]*$/.test(t) && !/^[0-9]{1,3},[0-9]{3}$/.test(t)) {
        t = t.replace(',', '.');
    }
    return parseFloat(t.replace(/,/g, ''));
}

// Applied to the marker and reported to Python, which owns the mission.
// Nothing reaches the vehicle until Start or Update Mission is pressed.
function applyWaypoint(id) {
    var altEl = document.getElementById('wp-alt-input');
    var cmdEl = document.getElementById('wp-cmd-input');
    var cmd = cmdEl ? cmdEl.value : 'WAYPOINT';
    var v = altEl ? wpTypedAlt(altEl.value) : NaN;
    for (var i = 0; i < allWaypointLayers.length; i++) {
        var m = allWaypointLayers[i];
        if (!m || m._wpId !== id) { continue; }
        m._wpCmd = cmd;
        // wpTypeChanged() has normally put 0 in the box already; this
        // catches a landing applied with nothing usable in it at all.
        if (cmd === 'LAND' && !isFinite(v)) { v = 0; }
        // One read from the aircraft can be below home. Without its minus it
        // was sent back as far above, with nothing typed but Apply.
        if (m._wpAlt < 0 && /^ *-/.test(altEl ? altEl.value : '')) { v = -v; }
        if (isFinite(v)) {
            m._wpAlt = v;
            if (bridge) { bridge.waypointAltChanged(id, v); }
        }
        if (bridge) { bridge.waypointCmdChanged(id, cmd); }
        refreshWpIcon(m);
        map.closePopup();
        break;
    }
}

// Mark one waypoint as the leg being flown, and clear the rest. -1 means
// none - not in AUTO, mission finished, or the link dropped.
function setActiveWaypoint(id) {
    for (var i = 0; i < allWaypointLayers.length; i++) {
        var m = allWaypointLayers[i];
        if (!m) { continue; }
        var want = (m._wpId === id);
        if (!!m._wpActive === want) { continue; }
        m._wpActive = want;
        refreshWpIcon(m);
    }
    refreshActButton();
}

function waypointAdded(lat, lon, id) {
    if (bridge) {
        bridge.waypointAdded(lat, realLon(lon), id);
    }
}
</script>

<script src="%%TILE_PROXY%%/lib/leaflet/leaflet.js"></script>
<script>
// Zoom is deliberately restricted to Z9-Z18. Levels outside that range
// can't be reached, so nothing outside it is ever requested or cached
// either. The proxy enforces the same range independently (see
// tile_cache.py), so a stray request can't slip tiles into the cache.
var MIN_ZOOM = 9, MAX_ZOOM = 18;
var map = L.map('map', {
    minZoom: MIN_ZOOM,
    maxZoom: MAX_ZOOM,
});

// Where the map opens before any telemetry arrives. Once the vehicle
// reports its first fix, updatePosition() recentres on it (see
// haveCentered), so this is purely the starting view.
//
// This setView puts it at the geometric centre; the block just after
// followCentreFor() then shifts it onto the same clear spot Follow UAV
// uses, which it cannot do here because FOLLOW_INSET is not in scope yet.
// Leaflet needs a view set before a tile layer is added, which is why
// this one stays.
var HOME_LAT = 39.925386148184316, HOME_LON = 32.83652351127223;
var HOME_ZOOM = 16;
map.setView([HOME_LAT, HOME_LON], HOME_ZOOM);

// Google's hybrid (satellite + roads/labels) tiles, unauthenticated -
// no API key needed, same tile source Mission Planner uses for its
// satellite view. lyrs=y is hybrid; lyrs=s is satellite-only.
// Every layer is fetched through MavGCS's own local tile proxy (see
// tile_cache.py) rather than straight from the provider. The proxy serves
// any tile it has already saved from disk, which is what makes a
// previously-viewed area work with no internet at all; TILE_PROXY is
// substituted with its port when this page is loaded.
var TILE_URL = TILE_PROXY + '/t/';
// Shown in place of a tile that couldn't be fetched. The proxy answers 404
// for those, so Leaflet records the tile as FAILED (unlike a 200 blank,
// which it would keep forever as a successful load) and asks again on the
// next redraw - while this transparent pixel keeps the map looking clean.
// Genuinely transparent (RGBA 0,0,0,0) and verified as such - an earlier
// hand-written blob here decoded to semi-transparent BLUE, which painted
// every failed tile blue instead of leaving the background showing.
var TILE_ERROR_IMG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB' +
    'CAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABpfZFQAAAAABJRU5ErkJggg==';

var googleHybrid = L.tileLayer(
    TILE_URL + 'google/{z}/{x}/{y}',
    {
        maxZoom: MAX_ZOOM,
        errorTileUrl: TILE_ERROR_IMG,
        attribution: 'Imagery &copy; Google',
    }
);

var osmStreets = L.tileLayer(TILE_URL + 'osm/{z}/{x}/{y}', {
    maxZoom: MAX_ZOOM,
    errorTileUrl: TILE_ERROR_IMG,
    attribution: '&copy; OpenStreetMap contributors',
});

// ESRI World Imagery, unauthenticated (no API key) - satellite-only, no
// road/label overlay unlike Google Hybrid above.
var esriWorldImagery = L.tileLayer(
    TILE_URL + 'esri/{z}/{x}/{y}',
    {
        maxZoom: MAX_ZOOM,
        errorTileUrl: TILE_ERROR_IMG,
        attribution: 'Imagery &copy; Esri',
    }
);

// ESRI's own "Imagery Hybrid" basemap is actually two stacked services -
// World_Imagery underneath, with this reference layer (roads/labels/
// boundaries, transparent PNG tiles) drawn on top. Grouped together so
// it behaves as a single selectable layer, like Google Hybrid does.
var esriHybridLabels = L.tileLayer(
    TILE_URL + 'esriref/{z}/{x}/{y}',
    {
        maxZoom: MAX_ZOOM,
        errorTileUrl: TILE_ERROR_IMG,
        attribution: 'Imagery &copy; Esri',
    }
);
// Its own copy of the imagery, not the entry above: choosing Hybrid when it
// was chosen already made Leaflet take down every other entry's layer, and
// with a shared one that was the picture under the labels.
var esriHybridImagery = L.tileLayer(
    TILE_URL + 'esri/{z}/{x}/{y}',
    {
        maxZoom: MAX_ZOOM,
        errorTileUrl: TILE_ERROR_IMG,
        attribution: 'Imagery &copy; Esri',
    }
);
var esriWorldImageryHybrid = L.layerGroup([esriHybridImagery, esriHybridLabels]);

// OpenTopoMap: contour lines and hillshading, drawn over the usual OSM
// roads and place names - a hiking map rather than bare relief.
//
// It renders no deeper than zoom 17 where the rest of the map goes to
// 18. maxNativeZoom stops Leaflet asking for a tile that does not exist
// and has it stretch the z17 one instead, so the last zoom step goes
// soft rather than blank. Same treatment the weather radar gets.
var openTopo = L.tileLayer(
    TILE_URL + 'opentopo/{z}/{x}/{y}',
    {
        minZoom: MIN_ZOOM,
        maxZoom: MAX_ZOOM,
        maxNativeZoom: 17,
        errorTileUrl: TILE_ERROR_IMG,
        attribution: 'Map data &copy; OpenStreetMap contributors, SRTM | ' +
                     'Style &copy; OpenTopoMap (CC-BY-SA)',
    }
);

// ESRI World Imagery is the layer shown on startup (satellite only - the
// hybrid variant adds the roads/labels overlay).
esriWorldImagery.addTo(map);
L.control.layers(
    {
        'Google Hybrid': googleHybrid,
        'OpenStreetMap': osmStreets,
        'ESRI World Imagery': esriWorldImagery,
        'ESRI World Imagery Hybrid': esriWorldImageryHybrid,
        'OpenTopoMap': openTopo,
    },
    {},
    { position: 'topright' }
).addTo(map);

var DRONE_ICON_W = 92, DRONE_ICON_H = 78;  // 722x605 source, 2x the original ~39px-tall icon size
// Where on the aeroplane the coordinate actually is.
//
// This used to be half the icon's height, which is not a point on the
// aircraft at all - it is the middle of the picture. The artwork is
// centred in its canvas and the tail is long, so that landed on the
// wing's trailing edge: about six screen pixels behind where the
// aeroplane reads as being. Against open map it is invisible; against a
// waypoint or a fence line it is not, which is where it was noticed.
//
// Row 253 of the 605px source is the widest part of the drawing - the
// wing line - and that is what the eye takes as the aircraft's position.
var DRONE_ANCHOR_FRAC = 253 / 605;              // 0.418 down the icon
var DRONE_ANCHOR_Y = DRONE_ICON_H * DRONE_ANCHOR_FRAC;   // 32.6 of 78
var droneIcon = L.divIcon({
    className: 'drone-icon',
    html: '<div style="width:' + DRONE_ICON_W + 'px;height:' + DRONE_ICON_H +
          'px;transform-origin:50% ' + (DRONE_ANCHOR_FRAC * 100).toFixed(3) +
          '%;">' +
          '<img src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAtIAAAJdCAYAAAAfjJCnAAAAAXNSR0IB2cksfwAAAARnQU1BAACxjwv8YQUAAAAgY0hSTQAAeiYAAICEAAD6AAAAgOgAAHUwAADqYAAAOpgAABdwnLpRPAAAAAlwSFlzAAASdAAAEnQB3mYfeAAAAAd0SU1FB+oIHAgVM9fC5xgAACAASURBVHja7N15cFzXfSf67zl36UY30N1oNBpbEwQpiaRoarMl2ZFlJc4kzp7YcRyPkziZeYniem/+eFPzXlVm3ktN1bzJZOLEdixPYkemlZmKMxXLihd57CS241WWKImiVooSNxAEsaPR+3LXc94fICVR4gI0AXQ39P1U8Q/LAPr2ueee+72/e+65ABERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERERER0ZuXYBMQEXWW0pNPnWmem8kFlaoZ1moAALO3F0aiL+gZG5lJvePtu9hKREQM0kREBCD/rX/+fPHJI+ON05PpoFjMBdVaQnmeVJ4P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" ' +
          'style="width:100%;height:100%;display:block;" /></div>',
    iconSize: [DRONE_ICON_W, DRONE_ICON_H],
    iconAnchor: [DRONE_ICON_W / 2, DRONE_ANCHOR_Y]
});

// Tiles that failed (offline, or the provider hiccupped) stay failed until
// something asks for them again. Leaflet tells us via 'tileerror'; we then
// keep retrying periodically until a pass produces no further errors.
//
// Not driven by the browser's 'online' event alone: that depends on
// Chromium noticing the network state change, which it doesn't always do
// promptly - so the timer is the dependable path and 'online' just makes it
// react faster when it does fire.
function updateZoomIndicator() {
    var el = document.getElementById('zoom-indicator');
    if (el) el.textContent = 'Z' + map.getZoom();
}
map.on('zoomend', updateZoomIndicator);
updateZoomIndicator();

// After Leaflet exists, because the button borrows its click guards.
wireVideoButton();
wireQrButton();
wireTerrainFollowButton();

var tilesFailed = false;
var TILE_RETRY_MS = 15000;

function retryFailedTiles() {
    if (!tilesFailed) return;
    tilesFailed = false;   // set again by tileerror if they fail once more
    [googleHybrid, osmStreets, esriWorldImagery, esriHybridImagery,
     esriHybridLabels, openTopo].forEach(function (l) {
        // Only the tiles that failed, each where it stands. redraw() took
        // the whole map off the screen for it, and while one tile went on
        // failing, it went dark every fifteen seconds. A layer that isn't
        // displayed has no tiles, and one of another zoom is on its way out.
        for (var key in l._tiles) {
            var tile = l._tiles[key];
            if (tile.coords.z === l._tileZoom
                && tile.el.getAttribute('src') === TILE_ERROR_IMG) {
                tile.el.src = l.getTileUrl(l._wrapCoords(tile.coords));
            }
        }
    });
}

[googleHybrid, osmStreets, esriWorldImagery, esriHybridImagery,
 esriHybridLabels, openTopo].forEach(function (l) {
    l.on('tileerror', function () { tilesFailed = true; });
    l.on('tileload', saveTileAgain);
});
window.addEventListener('online', retryFailedTiles);
setInterval(retryFailedTiles, TILE_RETRY_MS);

var marker = null;

// The map runs on past 180 degrees, where longitudes start again at -180.
// What is drawn stays beside the aircraft, whichever side of that line it is
// on, and what is handed on is a longitude again. Anywhere else each of
// these gives back the very number it was given.
function lonBeside(lon, other) {
    var d = lon - other;
    return Math.abs(d) <= 180 ? lon : lon - 360 * Math.round(d / 360);
}
function lonOnMap(lon) {
    return marker ? lonBeside(lon, marker.getLatLng().lng) : lon;
}
function realLon(lon) { return lonBeside(lon, 0); }
// [[lat, lon], ...] of one shape: beside each other, if nothing else.
function placesOnMap(places) {
    if (!places.length) { return places; }
    var by = marker ? marker.getLatLng().lng : places[0][1];
    return places.map(function (p) { return [p[0], lonBeside(p[1], by)]; });
}
var path = L.polyline([], {color: 'red', weight: 2}).addTo(map);
// Every position update redraws the whole polyline, so an uncapped trail
// costs more per update the longer you fly - measured at 0.12ms per update
// at 1000 points and 3.27ms at 20000, climbing roughly linearly, all of it
// on the GUI thread.
var TRAIL_MAX_POINTS = %%TRAIL_MAX%%;   // 8000 is about 45 minutes at 3Hz

// What is on the map right now, as counts. Only ever called by the
// watcher: the ANGLE cache that overflows just before the compositor
// faults is keyed on what is being drawn, and nothing in the log said
// what that was - the run-up to a crash reads as completely idle. These
// are the quantities that could plausibly drive it.
function mavgcsDrawState() {
    var pane = document.querySelector('.leaflet-map-pane');
    var transformed = 0;
    if (pane) {
        var all = pane.querySelectorAll('*');
        for (var i = 0; i < all.length; i++) {
            var t = getComputedStyle(all[i]).transform;
            if (t && t !== 'none') { transformed++; }
        }
    }
    return {
        zoom: map.getZoom(),
        layers: Object.keys(map._layers).length,
        adsb: adsbEnabled ? Object.keys(adsbMarkers).length : -1,
        weather: weatherEnabled ? 1 : 0,
        trail: path.getLatLngs().length,
        wps: waypointMarkers.length,
        fence: fenceLegLayers.length,
        // Every element carrying a transform is a candidate for its own
        // composited layer, which is the thing that multiplies draw calls.
        transformed: transformed,
        canvases: document.querySelectorAll('canvas').length,
        // The vector overlay redraws differently in a turn: the turn arc
        // is up to 49 points that are REPLACED, not appended to, twice a
        // second, and in straight flight it is empty. The trail was ruled
        // out by flying with it capped, and the crash follows LOITER and
        // the loiter after RTL, so what the turn draws is the question.
        // Whether the aircraft was actually turning, and how hard the
        // rotations are being written. A run with no crash proves nothing
        // unless hdg was moving - which is why the quiet SITL runs earlier
        // told us nothing at all.
        hdg: Math.round(currentHeading),
        rotw: rotWrites,
        vectors: vectorsEnabled ? 1 : 0,
        arc: turnArc.getLatLngs().length,
        track: trackLine.getLatLngs().length,
        nav: navLine.getLatLngs().length,
        nodes: pane ? pane.querySelectorAll('*').length : -1
    };
}

function addTrailPoint(latlng) {
    path.addLatLng(latlng);
    var pts = path.getLatLngs();
    if (pts.length <= TRAIL_MAX_POINTS) return;
    // Halve the resolution of the older half rather than discarding it.
    // Dropping the oldest points would erase where you have been, which is
    // what the trail is for; thinning keeps the whole shape of the route
    // and gives up only fine detail on the parts you flew longest ago.
    var half = Math.floor(pts.length / 2);
    var thinned = [];
    for (var i = 0; i < half; i += 2) { thinned.push(pts[i]); }
    path.setLatLngs(thinned.concat(pts.slice(half)));
}
var followDrone = true;
var haveCentered = false;

// Follow UAV used to put the aircraft at the geometric centre of the map
// widget. That is the true centre, and it is also not where the middle of
// the map LOOKS to be: the instrument column runs down the right, the
// controls sit across the top, and the readouts are bottom left, so the
// part you actually see the map through is a rectangle well left of and
// below the widget's centre. The aircraft therefore read as high and to
// the right even though it was pixel-perfect centred.
//
// These are how much of each edge the panels cover. They are pixels
// because the panels are anchored in pixels - the instrument column is
// 200px wide against the right edge whatever the window does - so they
// stay right as the window resizes.
var FOLLOW_INSET = {left: 150, top: 95, right: 262, bottom: 20};

// A nudge on top of that, purely to taste. The insets above say where the
// panels are, which is measurable; this says where the aircraft is wanted
// inside what they leave, which is a judgement about how it looks. Kept
// apart so either can be changed without disturbing the other. Negative y
// moves the aircraft up the screen.
var FOLLOW_NUDGE = {x: 0, y: -5};

function followTargetPoint() {
    var s = map.getSize();
    var l = FOLLOW_INSET.left, t = FOLLOW_INSET.top;
    var r = s.x - FOLLOW_INSET.right, b = s.y - FOLLOW_INSET.bottom;
    // On a window too small to hold the panels the clear area collapses,
    // and offsetting would put the aircraft off the edge. Plain centre is
    // the safe answer there.
    if (r - l < s.x * 0.25 || b - t < s.y * 0.25) { return s.divideBy(2); }
    return L.point((l + r) / 2 + FOLLOW_NUDGE.x,
                   (t + b) / 2 + FOLLOW_NUDGE.y);
}

// Move the map so the aircraft sits at that point rather than at the
// centre. panTo/setView both take the latlng that ends up in the middle,
// so the shift is applied to the centre we ask for.
function followCentreFor(latlng) {
    var want = followTargetPoint();
    var mid = map.getSize().divideBy(2);
    var here = map.latLngToContainerPoint(latlng);
    return map.containerPointToLatLng(mid.add(here.subtract(want)));
}

// The opening view gets the same treatment. HOME_LAT/HOME_LON went to the
// widget's geometric centre, which puts the starting coordinate under the
// instrument column - the same complaint the aircraft had, in the one view
// you see before any telemetry arrives.
//
// Done down here rather than beside HOME_LAT because FOLLOW_INSET does not
// exist yet up there. The plain setView up there still has to happen:
// Leaflet needs a view before a tile layer can be added. Both run before
// the first paint, so there is nothing to see in between.
// Once, and never again: the shift does not depend on the window size.
// The insets are fixed pixels, so it works out to (right - left) / 2
// across and (bottom - top) / 2 - nudge down - 56 and 32 here - whatever
// getSize() returns, and Leaflet keeps a pixel offset from the centre
// across a resize. Re-running this on resize was tried: it moved the view
// by a pixel of rounding, and cost a listener on every map move, of which
// there are ~57 a second while Follow UAV is on.
(function () {
    // A point at absolute pixel P shows at mid + (P - centre), so for HOME
    // to land on the target point the centre must be HOME + (mid - want).
    var shift = map.getSize().divideBy(2).subtract(followTargetPoint());
    var centre = map.project([HOME_LAT, HOME_LON], HOME_ZOOM).add(shift);
    map.setView(map.unproject(centre, HOME_ZOOM), HOME_ZOOM,
                {animate: false});
})();
var targetMarker = null;

// Waypoint queue mode - clicking the map adds numbered points to a
// sequence instead of showing the single Fly to Here popup.
var waypointMode = false;
var waypointMarkers = [];  // markers in the CURRENT (uncommitted) queue
// A point drawn but not yet on the aircraft, and the line joining them:
// yellow, as the user asked (2026-10-10), replacing a light blue. The
// amber-yellow every other "not sent yet" on this map already uses - an
// altitude changed since sending, a fence waiting for the vehicle - so
// the colour says one thing wherever it appears. Sent points go grey,
// the one being flown blue.
var WP_DRAFT = '#ffc107';
var waypointLine = L.polyline([], {color: WP_DRAFT, weight: 2, dashArray: '6,6'}).addTo(map);
// Everything ever added (current queue + previously committed/sent
// batches) - this is what Clear actually removes. Committing a queue
// (see commitWaypoints) keeps items here but out of waypointMarkers, so
// a new queue can start fresh without touching what was already sent.
var allWaypointLayers = [waypointLine];
// The batch currently sitting on the vehicle. Sending a new mission
// replaces it, on the map as well as on the aircraft.
var sentLayers = [];
// The one before it, taken off the map for the one just sent, until the
// aircraft has taken that. See uncommitWaypoints.
var replacedLayers = [];

// Where the vehicle will return to. Drawn beneath the aircraft and the
// waypoints - it is a reference point, not something you interact with, and
// it must never hide the thing you are actually watching.
var homeMarker = null;
var homeIcon = L.divIcon({
    className: 'home-icon',
    html: '<svg width="34" height="34" viewBox="0 0 28 28">' +
          '<circle cx="14" cy="14" r="12" fill="rgba(20,20,20,0.72)" ' +
          'stroke="#4caf50" stroke-width="2"/>' +
          '<path d="M14 6 L22 13.5 L6 13.5 Z" fill="#ffffff"/>' +
          '<rect x="8.5" y="13.5" width="11" height="7" fill="#ffffff"/>' +
          '<rect x="12.2" y="16" width="3.6" height="4.5" fill="#4caf50"/>' +
          '</svg>',
    iconSize: [34, 34],
    iconAnchor: [17, 17]
});

// The same house in amber, for a home that has been dragged somewhere
// and not yet agreed to by the aircraft. Home is where RTL goes, so the
// difference between asked-for and confirmed has to be visible.
var homePendingIcon = L.divIcon({
    className: 'home-icon',
    html: '<svg width="34" height="34" viewBox="0 0 28 28">' +
          '<circle cx="14" cy="14" r="12" fill="rgba(20,20,20,0.72)" ' +
          'stroke="#ffb300" stroke-width="2" stroke-dasharray="4,3"/>' +
          '<path d="M14 6 L22 13.5 L6 13.5 Z" fill="#ffffff"/>' +
          '<rect x="8.5" y="13.5" width="11" height="7" fill="#ffffff"/>' +
          '<rect x="12.2" y="16" width="3.6" height="4.5" fill="#ffb300"/>' +
          '</svg>',
    iconSize: [34, 34],
    iconAnchor: [17, 17]
});

// Where the vehicle last said home was. A drag is only a request, so
// this is what the marker goes back to if the vehicle says no.
var homeConfirmed = null;

function placeHome(at) {
    if (lonOnMap(at.lng) !== at.lng) {
        homeMarker.setLatLng([at.lat, lonOnMap(at.lng)]);
    }
}

function setHome(lat, lon) {
    var ll = [lat, lonOnMap(lon)];
    if (homeMarker === null) {
        homeMarker = L.marker(ll, {icon: homeIcon, zIndexOffset: -500,
                                   interactive: true,
                                   draggable: true}).addTo(map);
        homeMarker.on('dragend', function () {
            var q = homeMarker.getLatLng();
            homeMarker.setIcon(homePendingIcon);
            homeMarker.bindTooltip(
                'Home change requested - waiting for the aircraft',
                {direction: 'top', offset: [0, -14]});
            if (bridge) { bridge.homeMoved(q.lat, realLon(q.lng)); }
        });
    } else {
        homeMarker.setLatLng(ll);
    }
    homeConfirmed = ll;
    homeMarker.setIcon(homeIcon);
    homeMarker.bindTooltip('Home ' + lat.toFixed(6) + ', ' + lon.toFixed(6) +
                           ' - drag to move it',
                           {direction: 'top', offset: [0, -14]});
}

// While it is in the hand the map stands still, as for a waypoint: following
// on took home away from under the mouse, by as far as the aircraft flew.
// Leaflet itself says what is held: nothing is left over if it is removed.
function homeHeld() {
    var drag = homeMarker && homeMarker.dragging;
    return !!(drag && drag._draggable
              && L.Draggable._dragging === drag._draggable);
}

// The vehicle refused it, or the pilot changed their mind at the prompt.
function revertHome() {
    if (homeMarker === null) { return; }
    if (homeConfirmed !== null) { homeMarker.setLatLng(homeConfirmed); }
    homeMarker.setIcon(homeIcon);
    var ll = homeMarker.getLatLng();
    homeMarker.bindTooltip('Home ' + ll.lat.toFixed(6) + ', ' +
                           realLon(ll.lng).toFixed(6) + ' - drag to move it',
                           {direction: 'top', offset: [0, -14]});
}

function clearHome() {
    if (homeMarker !== null) {
        map.removeLayer(homeMarker);
        homeMarker = null;
    }
    homeConfirmed = null;
}

// `sent` draws the muted version used for a mission already uploaded.
// Numbering restarts at 1 for each mission because that is what the
// vehicle receives - so without a visual difference a map holding two
// batches shows two markers labelled "1" and no way to tell them apart.
// Draw a waypoint from the marker itself. The argument list below had
// grown to seven and was written out at every call site, so anything new
// meant editing all of them - the waypoint type included.
function refreshWpIcon(m) {
    m.setIcon(waypointIcon(m._wpNum, !!m._wpSent, wpAltText(m), wpIsDirty(m),
                           !!m._belowTerrain, wpAglText(m), !!m._outsideFence,
                           m._wpCmd, !!m._wpActive));
    if (wpHeld && wpPress.m === m) { showWaypointHeld(m, true); }
}

function waypointIcon(number, sent, altText, dirty, belowTerrain, aglText,
                      outsideFence, wpCmd, isActive) {
    var fill   = sent ? '#5b6b78' : WP_DRAFT;
    // Dark on the yellow: white on it could not be read.
    var text   = sent ? '#cfd8e0' : '#212121';
    var border = sent ? 'rgba(255,255,255,0.55)' : 'white';
    var ring   = '';
    // The one the aircraft is flying to. Once a mission is sent every
    // point goes the same grey, and picking out which leg is being flown
    // meant reading the numbers. Blue against that grey is immediate.
    if (isActive) {
        fill   = '#2979ff';
        text   = 'white';
        border = '#ffffff';
        ring   = 'box-shadow:0 0 0 3px rgba(41,121,255,0.45);';
    }
    // Outside the fence: the fence's own orange, so the warning points
    // at the thing that caused it rather than being a second kind of
    // red to work out.
    if (outsideFence) {
        fill = '#ef6c00';
        text = 'white';
        border = '#ffcc80';
    }
    // At or below the ground beneath it. Red wins over both the sent and
    // unsent colours, and over the fence - a fence breach turns the
    // aeroplane round, where a hill does not.
    if (belowTerrain) {
        fill = '#d32f2f';
        text = 'white';
        border = '#ff8a80';
    }
    // A hazard colour above has taken the fill back off an active point -
    // a hill or a fence breach matters more than which leg is being flown.
    // The halo stays either way, so the active point is never lost.
    if (isActive) {
        border = '#ffffff';
        ring = 'box-shadow:0 0 0 3px rgba(41,121,255,0.45);';
    }
    var labelColour = belowTerrain ? '#ff8a80'
                    : (outsideFence ? '#ffcc80' : (dirty ? '#ffc107' : ''));
    // Clearance sits on its own line under the altitude, so the height
    // asked for and the height above the ground are never mistaken for
    // one another. The altitude line is lifted to make room for it.
    var agl = '';
    if (aglText) {
        agl = '<div class="wp-agl-label"' +
              (belowTerrain ? ' style="color:#ff8a80"'
               : aglText === WP_NO_TERRAIN
                 || aglText.slice(-WP_TOO_HIGH.length) === WP_TOO_HIGH
               ? ' style="color:#ffc107"'
               : '') + '>' +
              aglText + '</div>';
    }
    // A landing or a loiter is marked by a badge rather than a colour:
    // the colours here already carry state - sent, unsent, outside the
    // fence, into the ground - and either type can be any of those at the
    // same time. The badge sits above the altitude so the stack reads
    // downwards as type, height, clearance.
    var badge = WP_CMD_BADGES[wpCmd];
    var cmd = badge
        ? '<div class="wp-cmd-label" style="color:' + badge[1] + ';bottom:' +
          (aglText ? 48 : (altText ? 36 : 24)) + 'px">' + badge[0] + '</div>'
        : '';
    var label  = altText
        ? '<div class="wp-alt-label"' +
          ' style="bottom:' + (aglText ? 36 : 24) + 'px' +
          (labelColour ? ';color:' + labelColour : '') + '">' +
          altText + '</div>'
        : '';
    return L.divIcon({
        className: 'waypoint-icon',
        html: cmd + label + agl +
              '<div style="width:22px;height:22px;border-radius:50%;' +
              'background:' + fill + ';color:' + text + ';font-family:sans-serif;' +
              'font-size:12px;font-weight:bold;display:flex;' +
              'align-items:center;justify-content:center;' +
              'border:2px solid ' + border + ';' + ring + '">' +
              number + '</div>',
        iconSize: [22, 22],
        iconAnchor: [11, 11],
    });
}


// Real telemetry position updates arrive at only ~2-3 Hz, which looks
// jumpy on a map. Instead of snapping the marker directly to each new
// fix, interpolate smoothly between the last two real fixes over a
// fixed duration using requestAnimationFrame - the same technique flight
// trackers use to animate aircraft between ADS-B updates.
var animFrom = null, animTo = null, animStartTime = 0;
// The marker itself is interpolated every frame - it is the thing being
// watched, and it should glide. The overlays hanging off it are a different
// matter: four polylines (one of up to 49 points) plus the compass rose,
// all rewritten 60 times a second to show quantities that evolve over
// seconds. That is a great deal of continuous compositing for no visible
// gain, and on a machine whose driver is unhappy with sustained GPU work it
// is enough to take the browser engine down. 20Hz is indistinguishable here
// and costs a third as much.
var OVERLAY_INTERVAL_MS = 50;
var lastOverlayMs = 0;
// Set once the overlays have been drawn at the end of an animation leg,
// and cleared by anything that changes what they show. Without it the
// "draw the final frame exactly" rule fired on EVERY frame once a leg had
// finished - so with telemetry stopped, the cap was defeated and the map
// redrew flat out for as long as the app stayed open, which is the very
// load this throttle exists to avoid.
var overlaysSettled = false;

// Every entry point that changes what the overlays display calls this, so
// a change with no accompanying position update still gets drawn.
function overlaysNeedRedraw() { overlaysSettled = false; }
var animDuration = 450;  // ms - tuned to sit comfortably above a 2-3 Hz update interval
var animHeadingFrom = 0, animHeadingTo = 0, currentHeading = 0;

function updatePosition(lat, lon, heading) {
    var latlng = [lat, lonOnMap(lon)];

    if (marker === null) {
        marker = L.marker(latlng, {icon: droneIcon}).addTo(map);
        if (homeMarker !== null) { placeHome(homeMarker.getLatLng()); }
        animFrom = latlng;
        animHeadingFrom = heading;
    } else {
        // Start the new interpolation leg from wherever the marker
        // actually is right now (which may still be mid-animation
        // toward the previous target) rather than assuming it already
        // reached animTo - keeps motion smooth even if updates arrive
        // at an uneven rate.
        var current = marker.getLatLng();
        animFrom = [current.lat, current.lng];
        animHeadingFrom = currentHeading;
    }
    animTo = latlng;
    animHeadingTo = heading;
    animStartTime = performance.now();
    overlaysNeedRedraw();

    addTrailPoint(latlng);
    if (weatherEnabled) { updateWeatherClip(); }

    if (!haveCentered) {
        // Only take over the view if Follow UAV is on. With it off the user
        // has deliberately chosen where to look, and the first fix is
        // exactly when they are most likely to have arranged it - planning
        // while waiting for GPS lock.
        //
        // The zoom is left alone too. This used to force zoom 17, which
        // threw away a deliberate wider view even for someone who did want
        // to follow the aircraft.
        if (followDrone) {
            map.setView(followCentreFor(latlng), map.getZoom());
        }
        // Set either way: _animateMarker gates its panning on this, so
        // ticking Follow UAV later still starts tracking immediately.
        haveCentered = true;
    }
    // Panning while following now happens every animation frame (see
    // _animateMarker below), matching the marker's smooth interpolated
    // motion - not here, which only fired once per real telemetry
    // update (~2-3 Hz) and looked jerky compared to the marker itself.
}

// The nose alone, from an aircraft that has no position yet. The compass
// needs none: it stood still, at the last aircraft's heading, until the
// first fix.
var noseOnly = false;
function updateHeading(heading) {
    if (marker) {
        var current = marker.getLatLng();
        animFrom = [current.lat, current.lng];
        animHeadingFrom = currentHeading;
    } else {
        animHeadingFrom = noseOnly ? currentHeading : heading;
        noseOnly = true;
    }
    animHeadingTo = heading;
    animStartTime = performance.now();
    overlaysNeedRedraw();
}

// ---- vectors attached to the aircraft --------------------------------
// Every one of these is drawn from telemetry the link already receives -
// ground velocity out of GLOBAL_POSITION_INT, the bearings out of
// NAV_CONTROLLER_OUTPUT, yaw rate out of ATTITUDE - so none of it costs
// any bandwidth on a link that has little to spare.
//
// They are redrawn from the marker's interpolated position on every
// animation frame rather than on each telemetry update, so they travel
// with the icon instead of stepping along behind it.
var vectorsEnabled = true;
var trackCourse = -1;     // deg over ground, -1 while too slow to know
var trackSpeed = 0;       // m/s
// The course is interpolated on the same clock as the heading. Drawing one
// from smoothed values and the other from the newest telemetry made the
// angle between them - the crab angle, the whole reason for showing both -
// read several degrees out through a turn.
var animCourseFrom = 0, animCourseTo = 0, currentCourse = -1;
var lastMarkerDeg = null;   // last angle actually written to the icon
// How many rotations have actually been written to the DOM. Before
// the angles were rounded this climbed at 60 a second in a turn and
// never repeated an angle, which is what overflowed the GPU's cache.
// In the log it is the fix working or not, as a number.
var rotWrites = 0;
var navBearing = null;    // deg, what the controller is steering at
var navDistance = 0;      // m to that point
var turnRate = 0;         // deg/s

// Lengths are given in SECONDS of flight, not metres, so a line always
// means "where this takes you" whatever the speed - and shrinks to nothing
// on the ground instead of covering the map.
var TRACK_SECONDS = 16;
var ARC_SECONDS = 12;
// The nose line states a direction rather than a prediction, so it stays a
// fixed length - set to roughly what the track line reaches at cruise, so
// the two are comparable and the crab angle between them reads easily.
var HEADING_LINE_M = 300;
var MIN_TURN_RATE = 2;      // deg/s; below this the turn arc is just the track
var MIN_ARC_SPEED = 1;      // m/s

var trackLine = L.polyline([], {color: '#00e5ff', weight: 3, opacity: 0.9}).addTo(map);
var headingLine = L.polyline([], {color: '#ffffff', weight: 1.5, opacity: 0.85,
                                  dashArray: '4,4'}).addTo(map);
var navLine = L.polyline([], {color: '#ff2fd0', weight: 2, opacity: 0.9}).addTo(map);
var turnArc = L.polyline([], {color: '#ffd24a', weight: 2, opacity: 0.9}).addTo(map);

function offsetLatLng(lat, lon, bearingDeg, metres) {
    // Equirectangular offset: under a metre of error over the few hundred
    // metres these lines span, and much cheaper than the spherical form
    // when it runs several times per frame.
    var R = 6378137.0;
    var br = bearingDeg * Math.PI / 180;
    var dLat = (metres * Math.cos(br)) / R;
    var dLon = (metres * Math.sin(br)) / (R * Math.cos(lat * Math.PI / 180));
    return [lat + dLat * 180 / Math.PI, lon + dLon * 180 / Math.PI];
}

function setGroundTrack(course, speed) {
    trackSpeed = speed;
    trackCourse = course;
    overlaysNeedRedraw();
    if (course < 0) { currentCourse = -1; return; }
    // Arrives in the same telemetry cycle as the position, so it rides the
    // animation the marker has just started.
    animCourseFrom = (currentCourse >= 0) ? currentCourse : course;
    animCourseTo = course;
}
function setNavTarget(bearing, distance) {
    navBearing = bearing; navDistance = distance; overlaysNeedRedraw();
}
function setTurnRate(rate) { turnRate = rate; overlaysNeedRedraw(); }

function setVectorsEnabled(on) {
    vectorsEnabled = on;
    overlaysNeedRedraw();
    var cb = document.getElementById('vectors-checkbox');
    if (cb) { cb.checked = on; }
    if (!on) {
        trackLine.setLatLngs([]); headingLine.setLatLngs([]);
        navLine.setLatLngs([]); turnArc.setLatLngs([]);
    }
}

function _drawVectors(lat, lon, heading, course) {
    if (!vectorsEnabled) { return; }

    // Where the nose points.
    headingLine.setLatLngs([[lat, lon],
                            offsetLatLng(lat, lon, heading, HEADING_LINE_M)]);

    // Where it is actually going. The angle between this and the nose line
    // is the crab angle, so the wind's effect can be read at a glance
    // rather than worked out from the wind readout.
    if (course >= 0 && trackSpeed > 0) {
        var reach = Math.max(120, trackSpeed * TRACK_SECONDS);
        trackLine.setLatLngs([[lat, lon],
                              offsetLatLng(lat, lon, course, reach)]);
    } else {
        trackLine.setLatLngs([]);
    }

    // Straight at whatever the navigation controller is steering for - the
    // current waypoint in AUTO, the loiter point in RTL, and so on.
    if (navBearing !== null && navDistance > 0) {
        navLine.setLatLngs([[lat, lon],
                            offsetLatLng(lat, lon, navBearing, navDistance)]);
    } else {
        navLine.setLatLngs([]);
    }

    // Where the turn currently leads, integrated forward a few seconds. A
    // straight-line prediction would be wrong exactly when it matters most,
    // which is mid-turn.
    if (Math.abs(turnRate) >= MIN_TURN_RATE && trackSpeed > MIN_ARC_SPEED
        && course >= 0) {
        var h = (course >= 0) ? course : heading;
        var pts = [[lat, lon]], la = lat, lo = lon, step = 0.25, swept = 0;
        for (var t = 0; t < ARC_SECONDS; t += step) {
            var p = offsetLatLng(la, lo, h, trackSpeed * step);
            la = p[0]; lo = p[1];
            h += turnRate * step;
            pts.push([la, lo]);
            // In a hard turn the horizon is long enough to come all the way
            // round. Stopping at one revolution shows the turn circle, which
            // is the useful part, without the line crossing back over itself.
            swept += Math.abs(turnRate) * step;
            if (swept >= 360) { break; }
        }
        turnArc.setLatLngs(pts);
    } else {
        turnArc.setLatLngs([]);
    }
}

// ---- compass rose ----------------------------------------------------
// Heading-up: the card turns under a fixed index, so whatever sits at the
// top of the dial is straight ahead. Everything shown here is telemetry the
// app already had - heading, the course over ground added for the track
// line, and the wind the HUD was already displaying.
var windFrom = null;      // deg the wind is coming FROM (the WIND convention)
var windSpeed = 0;        // m/s

(function buildCompassTicks() {
    var g = document.getElementById('cp-ticks');
    if (!g) { return; }
    for (var deg = 0; deg < 360; deg += 10) {
        var major = (deg % 30) === 0;
        var r1 = 94, r2 = major ? 80 : 87;
        var rad = (deg - 90) * Math.PI / 180;
        var ln = document.createElementNS('http://www.w3.org/2000/svg', 'line');
        ln.setAttribute('x1', (100 + r1 * Math.cos(rad)).toFixed(2));
        ln.setAttribute('y1', (100 + r1 * Math.sin(rad)).toFixed(2));
        ln.setAttribute('x2', (100 + r2 * Math.cos(rad)).toFixed(2));
        ln.setAttribute('y2', (100 + r2 * Math.sin(rad)).toFixed(2));
        ln.setAttribute('class', major ? 'cp-tick major' : 'cp-tick');
        g.appendChild(ln);
    }
})();

var homeBearing = null;   // deg to home, null until known

// state is 'off', 'waiting', 'sampling' or a verdict; only the verdict
// is coloured, because that is the only one saying anything about the
// aeroplane rather than about the data collection.
var COG_COLOURS = {
    'Nose heavy': '#ffa726',
    'Tail heavy': '#ffa726',
    // Paler, because these come from the elevator trim alone: the pitch
    // integrator had nothing to say, so whatever is out is small enough
    // that SERVO_AUTO_TRIM absorbed all of it.
    'Slightly nose heavy': '#ffd08a',
    'Slightly tail heavy': '#ffd08a',
    'Balanced': '#7ddc7d'
};

// How far the marker may slide from neutral, in SVG units. Bounded on
// purpose: held elevator says which way the balance is out and roughly
// how far, not where the centre of gravity is in millimetres, and a
// marker running off the tail would claim precision that is not there.
var COG_MAX_SHIFT = 26;

function setEta(label, value) {
    var el = document.getElementById('eta-readout');
    if (!el) { return; }
    // An empty label means there is nothing worth saying - no waypoint,
    // or not moving - and the box goes away rather than showing a dash.
    if (!label) { el.style.display = 'none'; return; }
    el.style.display = '';
    // Built as nodes rather than assembled into innerHTML: the value is
    // only ever a time from this program, but a readout that parses
    // whatever it is handed as markup is a habit worth not forming.
    el.textContent = '';
    el.appendChild(document.createTextNode(label));
    var b = document.createElement('b');
    b.textContent = value;
    el.appendChild(b);
}

// Green reads as permission, and this is an estimate of a straight line
// home with nothing spare for the circuit - so even the good answer is
// the colour of "fine for now", not of "safe".
var RTH_COLOURS = {
    'yes': '#8fd98f',
    'marginal': '#ffd08a',
    'no': '#ff8a8a',
    // Not a verdict. On the ground, or before the numbers arrive, the
    // box is up but has nothing to say, and grey is the honest colour
    // for that - anything warmer would read as an answer.
    'unknown': '#9aa6b0'
};

function setReturnHome(state, text, detail, batteryPct) {
    var el = document.getElementById('rth-readout');
    if (!el) { return; }
    // Visibility is the caller's decision, carried by an empty text: the
    // box is up whenever there is an aircraft connected, showing dashes
    // until it can answer, and down only when there is not.
    if (!text) {
        el.style.display = 'none';
        return;
    }
    el.style.display = '';
    // Nodes rather than innerHTML, same as the ETA readout above.
    el.textContent = '';

    // Two rows: the verdict, and the arithmetic behind it underneath.
    // The verdict is what you read at a glance; the mAh are what you
    // check when it says something you did not expect.
    var top = document.createElement('div');
    top.appendChild(document.createTextNode('Home Reach : '));
    var b = document.createElement('b');
    b.textContent = text;
    b.style.color = RTH_COLOURS[state] || '#cfd8e0';
    top.appendChild(b);
    el.appendChild(top);

    if (detail) {
        var s = document.createElement('div');
        s.style.color = '#9aa6b0';
        s.style.marginTop = '1px';
        s.textContent = detail;
        el.appendChild(s);
    }

    // The autopilot's own remaining-percent, reported rather than used.
    // The verdict above is worked out in mAh, which is the unit that
    // survives a sagging pack; this is here because it is the number
    // most people have in their head, not because it feeds anything.
    if (batteryPct) {
        var p = document.createElement('div');
        p.style.color = '#9aa6b0';
        p.style.marginTop = '1px';
        p.textContent = 'Battery % : ' + batteryPct;
        el.appendChild(p);
    }
}

function setCogStatus(state, text, deflection) {
    var el = document.getElementById('cog-readout');
    if (!el) { return; }
    // 'off' used to hide the panel entirely. It now stays and says so:
    // an instrument that vanishes reads as broken, and leaves nowhere to
    // learn that the estimate is simply switched off. It falls through
    // to the ordinary path, where an unrecognised state dims the
    // aeroplane and centres the marker - which is exactly right for a
    // readout that is not running.
    el.style.display = '';

    var label = document.getElementById('cog-label');
    if (label) {
        label.textContent = text;
        label.style.color = (state === 'off') ? '#8a8a8a'
                            : (COG_COLOURS[state] || '#cfd8e0');
    }

    var settled = COG_COLOURS.hasOwnProperty(state);
    var plane = document.getElementById('cog-plane');
    var marker = document.getElementById('cog-marker');
    // While still collecting, the aeroplane and the symbol are dimmed and
    // the marker sits at neutral: it has nothing to report yet, and a
    // confident-looking marker would be a lie.
    if (plane) { plane.setAttribute('opacity', settled ? '1' : '0.45'); }
    if (marker) {
        marker.setAttribute('opacity', settled ? '1' : '0.35');
        var d = settled ? Math.max(-1, Math.min(1, deflection || 0)) : 0;
        marker.setAttribute('transform',
                            'translate(' + (d * COG_MAX_SHIFT).toFixed(1) + ',0)');
    }
}

function setHomeBearing(deg) {
    homeBearing = (deg >= 0) ? (((deg % 360) + 360) % 360) : null;
    overlaysNeedRedraw();
}

function forgetWind() { windFrom = null; overlaysNeedRedraw(); }
function setWind(fromDeg, speedMps) {
    windFrom = ((fromDeg % 360) + 360) % 360;
    windSpeed = speedMps;
    overlaysNeedRedraw();
}

// Every rotation on the compass goes through here.
//
// These are written from the same 60fps animation loop as the aircraft
// marker, and they had the same fault: an unrounded float meant a fresh
// angle on every frame and never the same one twice. Each distinct angle
// costs an entry in the GPU's input layout cache, which holds 512, and a
// few minutes of turning overflowed it - taking the compositor down with
// an access violation. toFixed(2) made 36000 possible angles per element.
//
// Whole degrees give 360, which fits and repeats, and the guard means a
// steady heading writes nothing at all. On a 200px dial one degree is
// under two pixels at the rim.
function _setRotation(el, deg) {
    if (!el) { return; }
    var d = ((Math.round(deg) % 360) + 360) % 360;
    if (el.__rotDeg === d) { return; }
    el.__rotDeg = d;
    rotWrites++;
    el.setAttribute('transform', 'rotate(' + d + ' 100 100)');
}

function _updateCompass(heading, course) {
    var rose = document.getElementById('cp-rose');
    if (!rose) { return; }
    _setRotation(rose, -heading);

    var h = document.getElementById('cp-heading');
    if (h) { h.textContent = Math.round(heading % 360) + '\u00b0'; }

    // Course is blank rather than zero when the aircraft is too slow for
    // the GPS to have a direction - a false 0 would read as due north.
    var c = document.getElementById('cp-course');
    if (c) { c.textContent = (course >= 0) ? (Math.round(course) + '\u00b0') : '---'; }

    // The amber marker sits at the course, inside the card - so on screen it
    // lands (course - heading) from the top, which is the drift angle.
    var tm = document.getElementById('cp-trackmark');
    if (tm) {
        if (course >= 0) {
            tm.style.display = '';
            _setRotation(tm, course);
        } else {
            tm.style.display = 'none';
        }
    }

    var hg = document.getElementById('cp-home');
    if (hg) {
        if (homeBearing === null) {
            hg.style.display = 'none';
        } else {
            hg.style.display = '';
            _setRotation(hg, homeBearing);
        }
    }

    var wg = document.getElementById('cp-wind');
    var wt = document.getElementById('cp-windtext');
    if (windFrom === null) {
        if (wg) { wg.style.display = 'none'; }
        if (wt) { wt.textContent = '--'; }
        return;
    }
    if (wg) {
        wg.style.display = '';
        // WIND reports where the wind comes FROM; the arrow shows where it
        // is pushing the aircraft, which is the opposite way.
        var toward = (windFrom + 180) % 360;
        _setRotation(wg, toward);
    }
    // km/h, matching the wind readout in the telemetry panel.
    if (wt) { wt.textContent = (windSpeed * 3.6).toFixed(1) + ' km/h'; }
}

function _animateMarker(now) {
    if (marker && animFrom && animTo) {
        var t = Math.min(1, (now - animStartTime) / animDuration);
        var lat = animFrom[0] + (animTo[0] - animFrom[0]) * t;
        var lon = animFrom[1] + (animTo[1] - animFrom[1]) * t;
        marker.setLatLng([lat, lon]);

        // Shortest-path heading interpolation, so crossing the 0/360
        // boundary doesn't spin the icon the long way around.
        var diff = ((animHeadingTo - animHeadingFrom + 540) % 360) - 180;
        currentHeading = (animHeadingFrom + diff * t + 360) % 360;
        var el = marker.getElement();
        if (el) {
            var inner = el.querySelector('div');
            // Whole degrees, and only when the degree actually changes.
            //
            // This line used to write the raw interpolated float on every
            // animation frame, so a turn produced a brand new rotation
            // angle 60 times a second and never the same one twice. Each
            // distinct angle costs an entry in the GPU's input layout
            // cache, which holds 512; a few minutes of loitering overflows
            // it, and the eviction that follows takes the compositor down
            // with an access violation inside Qt6WebEngineCore.
            //
            // That is the crash: it needed a turn, which is why it struck
            // in LOITER and in the loiter after RTL and never on a
            // straight leg. Rounding bounds the set to 360 angles, which
            // fits in the cache and repeats instead of growing, and the
            // guard means a steady heading writes nothing at all. One
            // degree on a 92px icon moves its tip by under a pixel.
            if (inner) {
                var deg = Math.round(currentHeading) % 360;
                if (deg !== lastMarkerDeg) {
                    inner.style.transform = 'rotate(' + deg + 'deg)';
                    lastMarkerDeg = deg;
                    rotWrites++;
                }
            }
        }

        if (trackCourse >= 0) {
            var cdiff = ((animCourseTo - animCourseFrom + 540) % 360) - 180;
            currentCourse = (animCourseFrom + cdiff * t + 360) % 360;
        }
        // Capped mid-leg; drawn once more exactly where the marker
        // settles; then nothing at all until something changes. Idle costs
        // no redraws, which is the state the app sits in whenever the link
        // is quiet.
        if (!overlaysSettled) {
            var settling = t >= 1;
            if (settling || now - lastOverlayMs >= OVERLAY_INTERVAL_MS) {
                lastOverlayMs = now;
                overlaysSettled = settling;
                _drawVectors(lat, lon, currentHeading, currentCourse);
                // Driven from the same interpolated values as the marker,
                // so the card turns as smoothly as the aircraft icon does.
                _updateCompass(currentHeading, currentCourse);
            }
        }

        if (followDrone && haveCentered && !wpHeld && !homeHeld()) {
            // Skip sub-pixel pans. panTo() repositions the whole tile layer
            // and every marker on the map, and its cost scales with the
            // viewport - which got much bigger once the app started opening
            // maximized. At 2-3Hz telemetry interpolated over 450ms most
            // frames move the map by well under a pixel, so those pans cost
            // real work while changing nothing on screen. Drift accumulates
            // until it crosses the threshold, so motion stays smooth.
            var target = map.latLngToContainerPoint([lat, lon]);
            var want = followTargetPoint();
            if (Math.abs(target.x - want.x) >= 1 || Math.abs(target.y - want.y) >= 1) {
                map.panTo(followCentreFor([lat, lon]), {animate: false});
            }
        }
    } else if (noseOnly && !overlaysSettled) {
        var part = Math.min(1, (now - animStartTime) / animDuration);
        if (part >= 1 || now - lastOverlayMs >= OVERLAY_INTERVAL_MS) {
            lastOverlayMs = now;
            overlaysSettled = part >= 1;
            var turn = ((animHeadingTo - animHeadingFrom + 540) % 360) - 180;
            currentHeading = (animHeadingFrom + turn * part + 360) % 360;
            _updateCompass(currentHeading, -1);
        }
    }
    requestAnimationFrame(_animateMarker);
}
requestAnimationFrame(_animateMarker);

// Dragging the map is the user asking to look somewhere else, and
// following would spend every frame tugging it back. So following steps
// aside the moment a drag begins, and the checkbox unticks to say so -
// rather than the map appearing to fight, or to ignore, the mouse.
//
// Deliberately 'dragstart' and not 'movestart': the latter also fires for
// the panTo this very feature performs while following, which would
// switch itself off on the first frame.
map.on('dragstart', function () {
    if (followDrone) {
        setFollow(false);
    }
});

function setFollow(v) {
    followDrone = v;
    var cb = document.getElementById('follow-checkbox');
    if (cb) { cb.checked = v; }
}
function clearTrail() { path.setLatLngs([]); }

// ---- geofence -------------------------------------------------------
// Corners are collected here while drawing and handed to Python whole on
// Done. Nothing is sent to the aircraft until then: a half-drawn polygon
// is not a fence, and uploading one corner at a time would leave the
// vehicle holding a shape nobody asked for.
var fenceDrawing = false;
var fencePoints = [];
var fenceMarkers = [];
var fenceShape = null;      // the polygon while being drawn
var fenceLive = null;       // the polygon the aircraft has been given

function fenceCornerIcon(n) {
    return L.divIcon({
        className: 'fence-corner',
        html: '<div style="width:12px;height:12px;border-radius:50%;' +
              'background:#ff9800;border:2px solid #fff;"></div>',
        iconSize: [12, 12], iconAnchor: [6, 6],
    });
}

function setFenceDrawing(on) {
    fenceDrawing = !!on;
    var cb = document.getElementById('fence-checkbox');
    if (cb) { cb.checked = fenceDrawing; }
    // Drawing a fence and queueing waypoints both want map clicks, so
    // turning one on turns the other off rather than letting a click
    // mean two things.
    if (fenceDrawing && waypointMode) { stopQueueingWaypoints(); }
    if (fenceDrawing && terrainDrawing) { setTerrainUploadState('idle', ''); }
    refreshFenceButtons();
}

function refreshFenceButtons() {
    var done = document.getElementById('fence-done');
    if (done) {
        done.disabled = fencePoints.length < 3 && !fenceCanGoOnAgain();
    }
}

// The fence on the map is the aircraft's and off, and none is being drawn:
// Done switches that one on again. The user's wish, 2026-12-28.
var fenceStoredOff = false;

function fenceCanGoOnAgain() {
    return fenceStoredOff && !!fenceLive && fencePoints.length === 0;
}

function addFenceCorner(lat, lon) {
    fencePoints.push([lat, lon]);
    var mk = L.marker([lat, lon], {icon: fenceCornerIcon()}).addTo(map);
    fenceMarkers.push(mk);
    if (fenceShape) { map.removeLayer(fenceShape); }
    // Shown as a polygon from three corners on, and as a plain line
    // before that - two points do not enclose anything, and drawing them
    // as a filled shape would suggest they did.
    fenceShape = (fencePoints.length >= 3
        ? L.polygon(fencePoints, {color: '#ff9800', weight: 2,
                                  fillOpacity: 0.06, dashArray: '5,5'})
        : L.polyline(fencePoints, {color: '#ff9800', weight: 2,
                                   dashArray: '5,5'})).addTo(map);
    refreshFenceButtons();
}

function finishFence() {
    if (fenceCanGoOnAgain()) {
        setFenceDrawing(false);
        bridge.fenceOnAgain();
        return;
    }
    if (fencePoints.length < 3) { return; }
    // Whole: one that lies across the 180 degree line stays as drawn, and
    // is refused by upload_fence.
    var first = fencePoints[0][1], by = realLon(first) - first;
    bridge.fenceRequested(JSON.stringify(fencePoints.map(function (p) {
        return [p[0], p[1] + by];
    })));
    setFenceDrawing(false);
}

// Clear, clicked, switches the fence off. Its points stay on the aircraft,
// and so it stays on the map, as OFF. Held, as Clear of the waypoints is,
// the aircraft forgets them as well. The user's wish, 2026-12-28.
//
// The hold is counted and not timed: a click during which the page stood
// still for some seconds is a click all the same.
var FENCE_HOLD_TICKS = 60, FENCE_HOLD_TICK_MS = 50;     // 3 s, as there
var fenceHoldTimer = null, fenceHoldTicks = 0, fenceHoldDone = false;

function fenceHoldFill(percent) {
    var plain = 'rgba(255,255,255,0.12)';
    document.getElementById('fence-clear').style.background = percent
        ? 'linear-gradient(to right, #d32f2f ' + percent + '%, ' + plain
          + ' ' + percent + '%)' : plain;
}

function fenceHoldBegin(e) {
    if (e.button) { return; }
    fenceHoldEnd();
    fenceHoldDone = false;
    fenceHoldTimer = setInterval(fenceHoldTick, FENCE_HOLD_TICK_MS);
}

function fenceHoldTick() {
    fenceHoldTicks += 1;
    fenceHoldFill(100 * fenceHoldTicks / FENCE_HOLD_TICKS);
    if (fenceHoldTicks < FENCE_HOLD_TICKS) { return; }
    fenceHoldEnd();
    fenceHoldDone = true;
    clearFence(true);
}

// Let go, slid off the button, or another window in front.
function fenceHoldEnd() {
    if (fenceHoldTimer === null) { return; }
    clearInterval(fenceHoldTimer);
    fenceHoldTimer = null;
    fenceHoldTicks = 0;
    fenceHoldFill(0);
}
window.addEventListener('blur', fenceHoldEnd);

function fenceClearClicked(e) {
    // The click that ends a hold. One from the keyboard has no detail.
    if (fenceHoldDone && e.detail) { fenceHoldDone = false; return; }
    clearFence(false);
}

function clearFence(erase) {
    for (var i = 0; i < fenceMarkers.length; i++) { map.removeLayer(fenceMarkers[i]); }
    fenceMarkers = [];
    fencePoints = [];
    if (fenceShape) { map.removeLayer(fenceShape); fenceShape = null; }
    setFenceDrawing(false);
    // Clicked, Python says whether the other one is aboard, and stays.
    if (erase) { takeFenceOff(); bridge.fenceErased(); }
    else { bridge.fenceCleared(); }
}

function takeFenceOff() {
    if (fenceLive) {
        fenceLive.unbindTooltip();
        map.removeLayer(fenceLive);
        fenceLive = null;
    }
    fenceNotSent = false;
    fenceInDoubt = false;
    fenceStoredOff = false;
    refreshFenceButtons();
}

// Called once the aircraft has accepted it: the dashed drawing becomes a
// solid shape, so what is on the vehicle looks different from what is
// merely sketched on the screen.
function setFenceAccepted(pts) {
    for (var i = 0; i < fenceMarkers.length; i++) { map.removeLayer(fenceMarkers[i]); }
    fenceMarkers = [];
    if (fenceShape) { map.removeLayer(fenceShape); fenceShape = null; }
    if (fenceLive) { map.removeLayer(fenceLive); fenceLive = null; }
    if (pts && pts.length >= 3) {
        // Dashed until the aircraft confirms it is switched on. The
        // corners being accepted is not the same as the fence being
        // armed, and drawing both the same way would say it is.
        fenceLive = L.polygon(placesOnMap(pts), {
                                    color: '#ff9800', weight: 2,
                                    fillOpacity: 0.05,
                                    dashArray: '6,5'}).addTo(map);
        // A label that is always on, not a hover tooltip. Dashed-while-
        // waiting looked all but identical to dashed-while-drawing - two
        // states a pilot has to be able to tell apart, since one means the
        // aircraft has the fence and the other means it has nothing.
        fenceLive.bindTooltip('SENDING - waiting for the aircraft',
                              {permanent: true, direction: 'center',
                               className: 'fence-state fence-state-wait'});
    }
    fencePoints = [];
    fenceArmed = false;
    fenceNotSent = false;
    fenceInDoubt = false;
    fenceStoredOff = false;
    refreshFenceButtons();
}

// Whether the aircraft has told us its fence is on. Only an echoed
// FENCE_ENABLE sets this; asking for it does not.
var fenceArmed = false;
// The shape on the map is not one the aircraft is known to have.
var fenceNotSent = false;
// It was the aircraft's, and one that was to replace it failed: whether it
// had been dropped for that by then, nobody has heard.
var fenceInDoubt = false;

function setFenceArmed(on) {
    fenceArmed = !!on;
    if (!fenceLive) { return; }
    // The aircraft's fence is on, but it is not this one: that failed, and
    // it goes on saying so until one is accepted or it is cleared.
    if (fenceNotSent) { return; }
    if (fenceInDoubt) {
        // A fence is on. Drawn as armed, it was one the aircraft had no
        // points of.
        if (fenceArmed) {
            fenceLive.unbindTooltip();
            fenceLive.bindTooltip(
                'NOT CONFIRMED - a geofence is ON, press Read to see it',
                {permanent: true, direction: 'center',
                 className: 'fence-state fence-state-failed'});
        }
        return;
    }
    fenceLive.setStyle(fenceArmed
        ? {color: '#ff9800', dashArray: null, weight: 3, fillOpacity: 0.08}
        : {color: '#ff9800', dashArray: '6,5', weight: 2, fillOpacity: 0.05});
    fenceLive.unbindTooltip();
    if (fenceArmed) {
        // Armed is the state it should be in, so it gets no shouting
        // label - solid says it, and the detail is there on hover.
        fenceLive.bindTooltip('Geofence armed - RTL on breach',
                              {direction: 'center'});
    } else {
        fenceLive.bindTooltip('SENDING - waiting for the aircraft',
                              {permanent: true, direction: 'center',
                               className: 'fence-state fence-state-wait'});
    }
}

// The upload did not get there. Red, and it says so on the map rather
// than only in the message log, because the shape is what the pilot is
// looking at when they wonder whether it worked.
//
// wiped: the aircraft had already dropped the fence it held. Without that,
// one accepted before may be in force still, or not: the aircraft saying
// that a fence is on is passed on, and not that it is this one.
//
// unsure: only its last answer is missing, so it may have this one.
function setFenceFailed(reason, wiped, unsure) {
    if (!fenceLive) {
        // Nothing was ever accepted, so it is the drawing that failed.
        if (!fenceShape) { return; }
        fenceLive = fenceShape;
        fenceShape = null;
        wiped = true;
    }
    fenceArmed = false;
    fenceStoredOff = false;
    refreshFenceButtons();
    if (wiped) { fenceNotSent = true; } else { fenceInDoubt = true; }
    fenceLive.setStyle({color: '#d32f2f', weight: 3, dashArray: '6,5',
                        fillOpacity: 0.06});
    fenceLive.unbindTooltip();
    fenceLive.bindTooltip((unsure ? 'NOT CONFIRMED - ' : 'NOT SENT - ')
                          + (reason || 'upload failed'),
                          {permanent: true, direction: 'center',
                           className: 'fence-state fence-state-failed'});
}

// ---- read: what is on the aircraft ------------------------------------
// Python reads it and hands it over whole. It takes the place of what was
// sent before, waypoints and fence, because that is what it is. What is
// only being drawn - yellow points, the corners of a fence - stays.
function readPlanPressed() {
    var edited = false;
    for (var i = 0; i < sentLayers.length; i++) {
        var m = sentLayers[i];
        if (m && m._wpId && wpIsDirty(m)) { edited = true; }
    }
    if (bridge) { bridge.planReadPressed(edited); }
}

// [[id, number on the aircraft, lat, lon, altitude, type, frame, whether
// that is a type of ours], ...]
function showReadMission(points) {
    for (var i = 0; i < sentLayers.length; i++) {
        map.removeLayer(sentLayers[i]);
        var at = allWaypointLayers.indexOf(sentLayers[i]);
        if (at >= 0) { allWaypointLayers.splice(at, 1); }
    }
    replacedLayers = [];
    sentLayers = [];
    var places = placesOnMap(points.map(function (p) {
        return [p[2], p[3]];
    }));
    for (var j = 0; j < points.length; j++) {
        points[j][3] = places[j][1];
        sentLayers.push(readWaypoint(points[j]));
    }
    if (points.length) {
        sentLayers.push(L.polyline(places, {
            color: '#5b6b78', weight: 2, dashArray: '6,6', opacity: 0.7
        }).addTo(map));
    }
    allWaypointLayers = allWaypointLayers.concat(sentLayers);
}

function readWaypoint(p) {
    var m = L.marker([p[2], p[3]], {icon: waypointIcon(p[1], true)}).addTo(map);
    m._wpId = p[0];
    m._wpNum = p[1];
    m._wpAlt = m._wpSentAlt = p[4];
    m._wpCmd = m._wpSentCmd = p[5];
    m._wpSentAt = [p[2], p[3]];
    m._wpFrame = p[6];
    m._wpSent = true;
    if (p[5] !== 'WAYPOINT' && !WP_CMD_BADGES[p[5]]) {
        WP_CMD_BADGES[p[5]] = [p[5].replace(/_/g, ' '), '#cfd8e0'];
    }
    refreshWpIcon(m);
    m.bindPopup(function () {
        return p[7] ? wpPopupHtml(m) : wpOtherPopupHtml(m);
    });
    if (p[7]) { wireWaypointDrag(m); }
    return m;
}

// A waypoint of a type that is not made here: there is nothing in it to
// change, and Update sends it back as it came.
function wpOtherPopupHtml(m) {
    return '<div style="text-align:center;min-width:150px">' +
           '<b>Waypoint ' + m._wpNum + '</b>' +
           '<div style="margin:4px 0">' + m._wpCmd.replace(/_/g, ' ') +
           '</div>' +
           '<div style="margin:4px 0">' + m._wpAlt + ' m' + wpFrameNote(m) +
           '</div>' +
           '<div style="font-size:10px;color:#aaa">Update sends it back ' +
           'unchanged</div></div>';
}

// The aircraft's fence, every shape of it: [[kind, [[lat, lon], ...],
// radius], ...]. Filled red is where it must not go. As one layer, so that
// all that is done to a fence sent from here can be done to it.
function showReadFence(zones) {
    if (fenceLive) { fenceLive.unbindTooltip(); map.removeLayer(fenceLive); }
    fenceLive = null;
    fenceArmed = false;
    fenceNotSent = false;
    fenceInDoubt = false;
    fenceStoredOff = false;
    refreshFenceButtons();
    if (!zones.length) { return; }
    var shapes = [];
    for (var i = 0; i < zones.length; i++) {
        var kind = zones[i][0], radius = zones[i][2];
        var places = placesOnMap(zones[i][1]);
        var style = {color: '#ff9800', weight: 2, dashArray: '6,5',
                     fillOpacity: 0.05};
        if (kind === 'out') {
            style.fillColor = '#d32f2f';
            style.fillOpacity = 0.25;
        }
        if (kind === 'return') {
            style.radius = 5;
            shapes.push(L.circleMarker(places[0], style));
        } else if (radius > 0) {
            style.radius = radius;
            shapes.push(L.circle(places[0], style));
        } else {
            shapes.push(L.polygon(places, style));
        }
    }
    fenceLive = L.featureGroup(shapes).addTo(map);
}

var READ_FENCE_LABELS = {
    off: 'GEOFENCE OFF - stored on the aircraft',
    ignored: 'GEOFENCE NOT IN FORCE - FENCE_TYPE leaves it out',
    unknown: 'GEOFENCE - no answer whether it is ON',
    reported: 'GEOFENCE - the aircraft says a fence is ON (FENCE_ENABLE is 0)',
    waiting: 'SENDING - waiting for the aircraft',
    gone: 'GEOFENCE NOT ON THE AIRCRAFT - it says that it has none',
    changed: 'GEOFENCE MAY BE ANOTHER ONE NOW - press Read to see it',
};

function setReadFenceState(state) {
    fenceArmed = (state === 'on');
    fenceStoredOff = (state === 'off' && !!fenceLive && !fenceNotSent);
    refreshFenceButtons();
    if (!fenceLive || fenceNotSent) { return; }
    fenceLive.setStyle(fenceArmed
        ? {color: '#ff9800', dashArray: null, weight: 3}
        : {color: '#ff9800', dashArray: '6,5', weight: 2});
    fenceLive.unbindTooltip();
    if (fenceArmed) {
        fenceLive.bindTooltip('Geofence ON', {sticky: true});
    } else {
        fenceLive.bindTooltip(READ_FENCE_LABELS[state],
                              {permanent: true, direction: 'center',
                               className: 'fence-state fence-state-wait'});
    }
}

// ---- terrain upload --------------------------------------------------
// The area is drawn here as a fence is, corner by corner, and handed to
// Python whole on Done. Whether it may go at all is Python's to say - only
// over the flight controller's own USB cable, only disarmed - so the
// button asks first, and drawing begins only when Python says so.
var terrainDrawing = false;
var terrainPoints = [];
var terrainMarkers = [];
var terrainShape = null;

function terrainUploadPressed() {
    if (bridge) { bridge.terrainUploadPressed(); }
}

// The switches' box is centred in its column, so where its left edge falls
// depends on how wide its labels render. Measured rather than assumed.
function alignTerrainPanel() {
    var box = document.getElementById('overlay-control');
    var slot = document.getElementById('overlay-slot');
    var panel = document.getElementById('terrain-upload-control');
    if (!box || !slot || !panel) { return; }
    panel.style.marginLeft = (box.getBoundingClientRect().left -
                              slot.getBoundingClientRect().left) + 'px';
}
alignTerrainPanel();
if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(alignTerrainPanel);
}

function terrainCornerIcon() {
    return L.divIcon({
        className: 'terrain-corner',
        html: '<div style="width:10px;height:10px;border-radius:50%;' +
              'background:#26c6da;border:2px solid #fff;"></div>',
        iconSize: [10, 10], iconAnchor: [5, 5],
    });
}

function clearTerrainArea() {
    for (var i = 0; i < terrainMarkers.length; i++) {
        map.removeLayer(terrainMarkers[i]);
    }
    terrainMarkers = [];
    terrainPoints = [];
    if (terrainShape) { map.removeLayer(terrainShape); terrainShape = null; }
}

function addTerrainCorner(lat, lon) {
    terrainPoints.push([lat, lon]);
    terrainMarkers.push(L.marker([lat, lon], {icon: terrainCornerIcon(),
                                              interactive: false}).addTo(map));
    if (terrainShape) { map.removeLayer(terrainShape); }
    // A line until there are three corners - two points enclose nothing.
    terrainShape = (terrainPoints.length >= 3
        ? L.polygon(terrainPoints, {color: '#26c6da', weight: 2,
                                    fillOpacity: 0.06, dashArray: '5,5',
                                    interactive: false})
        : L.polyline(terrainPoints, {color: '#26c6da', weight: 2,
                                     dashArray: '5,5', interactive: false})
    ).addTo(map);
    var done = document.getElementById('tu-done');
    if (done) { done.disabled = terrainPoints.length < 3; }
}

function finishTerrainArea() {
    if (terrainPoints.length < 3 || !bridge) { return; }
    // Whole: its corners stay beside each other.
    var first = terrainPoints[0][1], by = realLon(first) - first;
    bridge.terrainUploadRequested(JSON.stringify(
        terrainPoints.map(function (p) { return [p[0], p[1] + by]; })));
}

function cancelTerrainArea() {
    setTerrainUploadState('idle', '');
}

function stopTerrainUpload() {
    if (bridge) { bridge.terrainUploadStopped(); }
}

// What the control shows, from Python: 'idle' (the button), 'drawing'
// (Done and Cancel) or 'uploading' (how far it has got, and Stop).
function setTerrainUploadState(state, text) {
    var show = function (id, on, shown) {
        var el = document.getElementById(id);
        if (el) { el.style.display = on ? (shown || '') : 'none'; }
    };
    terrainDrawing = (state === 'drawing');
    if (terrainDrawing) {
        // Clicks on the map mean corners now, and nothing else.
        if (fenceDrawing) { setFenceDrawing(false); }
        if (waypointMode) { stopQueueingWaypoints(); }
    }
    if (state === 'idle') { clearTerrainArea(); }
    if (state === 'uploading' && terrainShape && terrainShape.setStyle) {
        terrainShape.setStyle({dashArray: null, fillOpacity: 0.1});
    }
    show('tu-start', state === 'idle');
    show('tu-title', state !== 'idle');
    show('tu-buttons', state !== 'idle', 'flex');
    show('tu-done', state === 'drawing');
    show('tu-cancel', state === 'drawing');
    show('tu-stop', state === 'uploading');
    var t = document.getElementById('tu-text');
    if (t) {
        t.textContent = (state === 'drawing') ? 'Click the corners'
                                              : (text || '');
        t.style.display = (state === 'idle') ? 'none' : '';
    }
    var done = document.getElementById('tu-done');
    if (done) { done.disabled = terrainPoints.length < 3; }
    alignTerrainPanel();
}

map.on('click', function(e) {
    var lat = e.latlng.lat;
    var lon = e.latlng.lng;

    if (terrainDrawing) {
        addTerrainCorner(lat, lon);
        return;
    }

    if (fenceDrawing) {
        addFenceCorner(lat, lon);
        return;
    }

    if (waypointMode) {
        var m = L.marker([lat, lon], {icon: waypointIcon(waypointMarkers.length + 1)}).addTo(map);
        m._wpId = ++wpSeq;
        m._wpNum = waypointMarkers.length + 1;
        m._wpAlt = null;                 // null = fly the mission default
        m._wpCmd = 'WAYPOINT';           // or 'LAND'; set from the popup
        // What the altitude is measured from. Above home unless the popup
        // says otherwise, which is the only thing this ever sent before.
        m._wpFrame = 'RELATIVE';         // or 'ABSOLUTE' / 'TERRAIN'
        m._wpSent = false;
        refreshWpIcon(m);
        // A function, not a fixed string: the popup is rebuilt each time it
        // opens, so it shows the current altitude and picks up the mission
        // default once one has been set.
        m.bindPopup(function () { return wpPopupHtml(m); });
        wireWaypointDrag(m);
        waypointMarkers.push(m);
        allWaypointLayers.push(m);
        waypointLine.addLatLng([lat, lon]);
        waypointAdded(lat, lon, m._wpId);
        return;
    }

    if (targetMarker) {
        map.removeLayer(targetMarker);
    }
    targetMarker = L.marker([lat, lon], {opacity: 0.85}).addTo(map);

    var popupHtml =
        '<div style="text-align:center">' +
        lat.toFixed(6) + ', ' + realLon(lon).toFixed(6) + '<br>' +
        '<button class="fly-to-btn" onclick="flyToHere(' + lat + ',' + lon + ')">' +
        'Fly to Here</button>' +
        '</div>';
    targetMarker.bindPopup(popupHtml, {className: 'flyto-popup'}).openPopup();

    // Closing a Leaflet popup (its own built-in x button) only hides the
    // popup bubble - it does NOT remove the marker underneath by itself.
    // Tie them together explicitly so clicking that x actually clears
    // the pin too, not just the popup.
    (function (thisMarker) {
        thisMarker.on('popupclose', function () {
            if (targetMarker === thisMarker) {
                map.removeLayer(thisMarker);
                targetMarker = null;
            }
        });
    })(targetMarker);
});

// ---- a waypoint held, and dragged to another place --------------------
// Held first, for this long. A press that moves at once goes on dragging the
// map, and a click goes on opening the popup, as they always did - and no
// waypoint is moved by a slip of the hand.
//
// Nothing reaches the vehicle by it: like an altitude typed into the popup,
// it goes with Start Mission or Update.
var WP_HOLD_MS = 300;
var WP_STILL_PX = 3;        // as far as the map lets a click wander
var wpPress = null;         // the button is down on a waypoint
var wpHeld = false;         // and has been for long enough
var wpDropped = false;      // let go this moment: the click after it is none

function wireWaypointDrag(m) {
    m.on('mousedown', function (e) {
        var ev = e.originalEvent;
        dropWaypoint();
        if (ev.button !== 0 || ev.shiftKey) { return; }
        wpPress = {m: m, x: ev.clientX, y: ev.clientY, moved: false,
                   timer: setTimeout(holdWaypoint, WP_HOLD_MS)};
    });
}

// Being dragged: what comes in about it is about the place it has left.
function underTheHand(m) { return !!wpPress && wpPress.moved && wpPress.m === m; }

function showWaypointHeld(m, on) {
    var el = m.getElement();
    if (el) { el.classList.toggle('wp-held', on); }
}

function holdWaypoint() {
    if (!wpPress || allWaypointLayers.indexOf(wpPress.m) < 0) { return; }
    wpHeld = true;
    wpPress.at = map.latLngToContainerPoint(wpPress.m.getLatLng());
    map.dragging.disable();             // this press is not the map's any more
    L.DomUtil.disableTextSelection();
    map.getContainer().classList.add('wp-holding');
    showWaypointHeld(wpPress.m, true);
}

function dragWaypoint(ev) {
    if (!wpPress) { return; }
    if (!(ev.buttons & 1)) { dropWaypoint(); return; }  // let go out of sight
    var dx = ev.clientX - wpPress.x, dy = ev.clientY - wpPress.y;
    var m = wpPress.m;
    if (!wpPress.moved) {
        if (Math.abs(dx) + Math.abs(dy) < WP_STILL_PX) { return; }
        if (!wpHeld) { dropWaypoint(); return; }        // the map's
        wpPress.moved = true;
        map.closePopup();
        // About the place it is leaving: worked out afresh where it is put.
        m._clearance = null;
        m._belowTerrain = m._outsideFence = false;
        refreshWpIcon(m);
        legWarningLayers = legWarningLayers.filter(function (line) {
            if (line._wpEnds.indexOf(m) < 0) { return true; }
            map.removeLayer(line);
            return false;
        });
        while (fenceLegLayers.length) { map.removeLayer(fenceLegLayers.pop()); }
    }
    // Not out of the map, where it could not be taken hold of again.
    var size = map.getSize();
    m.setLatLng(map.containerPointToLatLng([
        Math.max(0, Math.min(size.x, wpPress.at.x + dx)),
        Math.max(0, Math.min(size.y, wpPress.at.y + dy))]));
    redrawRouteOf(m);
}

function dropWaypoint() {
    var press = wpPress;
    if (!press) { return; }
    clearTimeout(press.timer);
    wpPress = null;
    if (!wpHeld) { return; }
    wpHeld = false;
    map.dragging.enable();
    L.DomUtil.enableTextSelection();
    map.getContainer().classList.remove('wp-holding');
    showWaypointHeld(press.m, false);
    if (!press.moved) { return; }
    wpDropped = true;
    setTimeout(function () { wpDropped = false; }, 0);
    // Cleared or replaced under the hand.
    if (allWaypointLayers.indexOf(press.m) < 0) { return; }
    refreshWpIcon(press.m);
    var at = press.m.getLatLng();
    if (bridge) {
        bridge.waypointMoved(press.m._wpId, at.lat, realLon(at.lng));
    }
}

// The line through the waypoints of the route this one is of.
function redrawRouteOf(m) {
    var route = waypointMarkers.indexOf(m) >= 0
        ? waypointMarkers.concat([waypointLine]) : sentLayers;
    if (route.indexOf(m) < 0) { return; }
    var places = [], line = null;
    for (var i = 0; i < route.length; i++) {
        if (route[i]._wpId) { places.push(route[i].getLatLng()); }
        else { line = route[i]; }
    }
    if (line) { line.setLatLngs(places); }
}

// Ctrl and the wheel over the map zoom the map. Over a panel they enlarged
// the whole page, and the fence's buttons slid out of sight.
document.addEventListener('wheel', function (e) {
    if (e.ctrlKey) { e.preventDefault(); }
}, {passive: false});

document.addEventListener('mousemove', dragWaypoint, true);
document.addEventListener('mouseup', dropWaypoint, true);
document.addEventListener('click', function (e) {
    if (wpDropped) { e.stopPropagation(); e.preventDefault(); }
}, true);

function setWaypointMode(enabled) {
    waypointMode = enabled;
    // As in setFenceDrawing, and the other way round: a click means one
    // thing, the last one asked for.
    if (enabled && fenceDrawing) { setFenceDrawing(false); }
    if (enabled && terrainDrawing) { setTerrainUploadState('idle', ''); }
}

function stopQueueingWaypoints() {
    // Queueing is the window's setting - its "Queue waypoints on map
    // click" box - so when the map turns it off itself, the window is told.
    // Otherwise the box stayed ticked while clicks queued nothing and
    // dropped Fly to Here pins instead (found 2026-10-13).
    setWaypointMode(false);
    if (bridge) { bridge.waypointModeOff(); }
}

function commitWaypoints() {
    // Called after a mission is sent: keep the just-drawn markers/line
    // visible on the map (don't remove anything), just stop tracking
    // them as the "current queue" so the next batch of clicks starts
    // fresh without extending this route.
    //
    // Grey the batch as it goes, because the next queue starts numbering
    // at 1 again - matching the mission the vehicle actually gets. Left
    // in the planning yellow, the map would show two "1"s with nothing to
    // say which had been flown and which was still being planned.
    // A new mission REPLACES the old one on the vehicle, so the old one
    // stops being drawn here too. Left up, the map showed two batches that
    // both looked live - two markers numbered "1", only one of which the
    // aircraft actually had.
    for (var i = 0; i < sentLayers.length; i++) {
        map.removeLayer(sentLayers[i]);
        var at = allWaypointLayers.indexOf(sentLayers[i]);
        if (at >= 0) { allWaypointLayers.splice(at, 1); }
    }
    replacedLayers = sentLayers;
    sentLayers = waypointMarkers.slice();
    sentLayers.push(waypointLine);

    for (var i = 0; i < waypointMarkers.length; i++) {
        var m = waypointMarkers[i];
        // Freeze the altitude this point was actually sent with. Left
        // following the shared default, a later mission at a different
        // altitude would silently relabel this batch with a figure the
        // vehicle was never given.
        if (m._wpAlt === null || m._wpAlt === undefined) { m._wpAlt = wpDefaultAlt; }
        m._wpSent = true;
        refreshWpIcon(m);
    }
    // The next batch has no altitude decided yet, so it shows none rather
    // than borrowing this mission's.
    wpDefaultAlt = null;
    waypointLine.setStyle({color: '#5b6b78', opacity: 0.7});
    waypointMarkers = [];
    waypointLine = L.polyline([], {color: WP_DRAFT, weight: 2, dashArray: '6,6'}).addTo(map);
    allWaypointLayers.push(waypointLine);
}

// commitWaypoints taken back: a Start Mission that never got through. The
// points are the current queue again, yellow, as [[id, altitude or null,
// type], ...] says they were before it. With oldIsAboard the aircraft is
// still flying the mission it was, and that one is on the map again too.
function uncommitWaypoints(points, oldIsAboard) {
    var byId = {};
    for (var i = 0; i < points.length; i++) { byId[points[i][0]] = points[i]; }
    var markers = [], line = null;
    for (var j = 0; j < sentLayers.length; j++) {
        var m = sentLayers[j];
        if (!m._wpId) { line = m; continue; }
        if (byId[m._wpId] === undefined) { continue; }
        m._wpSent = false;
        m._wpAlt = byId[m._wpId][1];
        m._wpCmd = byId[m._wpId][2];
        m._wpFrame = byId[m._wpId][3];
        m._wpSentAlt = m._wpSentCmd = undefined;
        m._wpSendingAlt = m._wpSendingCmd = undefined;
        m._wpSentAt = m._wpSendingAt = undefined;
        markers.push(m);
    }
    if (!markers.length || !line) { return; }
    // The empty line that was waiting for the next mission.
    map.removeLayer(waypointLine);
    var at = allWaypointLayers.indexOf(waypointLine);
    if (at >= 0) { allWaypointLayers.splice(at, 1); }
    waypointLine = line;
    waypointLine.setStyle({color: WP_DRAFT, opacity: 1});
    // One clicked in this very moment comes after them.
    for (var k = 0; k < waypointMarkers.length; k++) {
        waypointLine.addLatLng(waypointMarkers[k].getLatLng());
        waypointMarkers[k]._wpNum = markers.length + 1;
        markers.push(waypointMarkers[k]);
    }
    waypointMarkers = markers;
    sentLayers = oldIsAboard ? replacedLayers : [];
    replacedLayers = [];
    for (var n = 0; n < sentLayers.length; n++) {
        map.addLayer(sentLayers[n]);
        allWaypointLayers.push(sentLayers[n]);
    }
    wpDefaultAlt = null;
    refreshWaypointIcons();
}

function clearWaypoints() {
    setLegClearances([]);
    setFenceViolations([], []);
    for (var i = 0; i < allWaypointLayers.length; i++) {
        map.removeLayer(allWaypointLayers[i]);
    }
    allWaypointLayers = [];
    waypointMarkers = [];
    sentLayers = [];
    replacedLayers = [];
    waypointLine = L.polyline([], {color: WP_DRAFT, weight: 2, dashArray: '6,6'}).addTo(map);
    allWaypointLayers.push(waypointLine);
}

// How much map to keep for offline use. "No Cache" (0) stops saving new
// tiles; whatever is already saved is still served from disk, so choosing
// it never loses what you've collected - only Clear does that.
// Set both dropdowns to what the app has actually applied. Assigning
// .value does not fire onchange, so this cannot loop back into the app.
function showCacheLimits(mapMb, terrainMb) {
    var m = document.getElementById('tc-limit');
    var t = document.getElementById('tr-limit');
    if (m) { m.value = String(mapMb); }
    if (t) { t.value = String(terrainMb); }
}

function setTileCacheLimit(megabytes) {
    if (bridge) {
        bridge.tileCacheLimitChanged(parseInt(megabytes, 10));
    }
}

function clearTileCache() {
    if (bridge) {
        bridge.tileCacheClearRequested();
    }
}

// The saved map has been cleared. This page keeps the tiles it has shown for
// a day, so the same places came from here and were never asked for, nor
// saved, again: gone at the next start, and black without internet. So a tile
// shown after that is asked for once more, unseen and under another address,
// for the program to save it. What is on the screen is not touched by it.
var tileGeneration = 0;
var tilesSavedAgain = {};
var savesTiles = false;
function forgetSavedTiles() {
    tileGeneration++;
    tilesSavedAgain = {};
}

function saveTileAgain(e) {
    var url = e.tile.src;
    if (!tileGeneration || !savesTiles || url.indexOf('/t/') < 0
        || tilesSavedAgain[url]) return;
    tilesSavedAgain[url] = true;
    var unseen = new Image();
    unseen.onerror = function () { delete tilesSavedAgain[url]; };
    unseen.src = url + '?' + tileGeneration;
}

function fmtSize(bytes) {
    if (bytes >= 1073741824) return (bytes / 1073741824).toFixed(1) + ' GB';
    if (bytes >= 1048576) return Math.round(bytes / 1048576) + ' MB';
    if (bytes >= 1024) return Math.round(bytes / 1024) + ' KB';
    return bytes + ' B';
}

function setTerrainCacheLimit(megabytes) {
    if (bridge) {
        bridge.terrainCacheLimitChanged(parseInt(megabytes, 10));
    }
}

function clearTerrainCache() {
    if (bridge) {
        bridge.terrainCacheClearRequested();
    }
}

function _renderCacheRow(fillId, textId, tiles, usedBytes, limitBytes) {
    var fill = document.getElementById(fillId);
    var text = document.getElementById(textId);
    if (!fill || !text) return;
    var pct = limitBytes > 0 ? Math.min(100, (usedBytes / limitBytes) * 100) : 0;
    fill.style.width = pct.toFixed(1) + '%';
    // Over ~90% full the oldest tiles start being dropped - worth seeing.
    fill.style.background = pct >= 90 ? '#e0a030' : '#37a8db';
    var t = tiles + (tiles === 1 ? ' tile' : ' tiles');
    text.textContent = limitBytes > 0
        ? fmtSize(usedBytes) + ' / ' + fmtSize(limitBytes) + '  ' + t
        : fmtSize(usedBytes) + ' stored  ' + t + '  (not saving)';
}

// Both pushed from Python (see MapView.update_cache_stats).
function setTileCacheStats(tiles, usedBytes, limitBytes) {
    savesTiles = limitBytes > 0;
    _renderCacheRow('tc-fill', 'tc-text', tiles, usedBytes, limitBytes);
}

function setTerrainCacheStats(tiles, usedBytes, limitBytes) {
    _renderCacheRow('tr-fill', 'tr-text', tiles, usedBytes, limitBytes);
}

// Drop a marker on a coordinate that was typed rather than clicked, and
// bring it into view - the whole point of typing one is that it may be
// somewhere you are not currently looking.
function showTarget(lat, lon) {
    clearTarget();
    var at = [lat, lonOnMap(lon)];
    targetMarker = L.marker(at, {opacity: 0.85}).addTo(map);
    targetMarker.bindTooltip('Fly to ' + lat.toFixed(6) + ', ' + lon.toFixed(6),
                             {direction: 'top', offset: [0, -12]});
    if (!map.getBounds().contains(at)) {
        map.panTo(at);
    }
}

function clearTarget() {
    if (targetMarker) {
        map.removeLayer(targetMarker);
        targetMarker = null;
    }
}

// The aircraft has been sent to the pin on the map ...
function markTargetFlown() {
    if (targetMarker) { targetMarker._flown = true; }
}

// ... and now flies to somewhere else in GUIDED. A pin only just put there,
// for the next Fly to Here, is not about that and stays.
function clearFlownTarget() {
    if (targetMarker && targetMarker._flown) { clearTarget(); }
}

// ---- Weather radar overlay ------------------------------------------------
// Precipitation radar from RainViewer's free public API - no key, no
// account. New frames appear roughly every 10 minutes.
//
// Confined to a circle around the aircraft: the radar is here to show what
// you are about to fly into, and an unclipped national mosaic just buries
// the map underneath it.
var WEATHER_RADIUS_M = 50000;
// ADS-B contacts are shown over the same ground the weather radar covers,
// centred the same way, so the two agree about what counts as "nearby".
// The feed is queried far wider than this - filtering here rather than at
// the request keeps contacts available the moment the aircraft moves,
// instead of waiting for the next poll to widen.
var ADSB_RADIUS_M = WEATHER_RADIUS_M;
// RainViewer's free tiles stop at zoom 7. Ask for anything deeper and it
// serves a "Zoom Level Not Supported" placeholder instead of radar - the
// same 1370-byte image for every tile on earth, which tiles across the map
// looking like a broken overlay.
//
// Leaflet's URL zoom is min(mapZoom, maxNativeZoom) + zoomOffset, so 9 with
// an offset of -2 asks for zoom 7 and never deeper, whatever the map shows
// (the map itself never goes below zoom 9).
//
// Tile size is the one dial left for detail, since the zoom is pinned: a
// 1024px tile covers the same ground as a 256px one but with sixteen times
// the pixels, 234m per radar pixel rather than 937m. Most of that is the
// server resampling rather than new data - measured against upscaling the
// smaller tile ourselves, only a couple of percent of pixels genuinely
// differ - but it upscales more cleanly at flight zoom and costs only tens
// of kilobytes, because the whole 50km circle is one or two tiles.
var WEATHER_MAX_NATIVE_ZOOM = 9;
var WEATHER_TILE_SIZE = 1024;
var WEATHER_ZOOM_OFFSET = -2;
var WEATHER_REFRESH_MS = 5 * 60 * 1000;

var weatherEnabled = false;
var weatherLayer = null;
var weatherFramePath = null;
var weatherTimer = null;

function setWeatherEnabled(enabled) {
    weatherEnabled = enabled;
    if (enabled) {
        if (!map.getPane('weatherPane')) {
            var pane = map.createPane('weatherPane');
            pane.style.zIndex = 250;          // over the map, under the markers
            pane.style.pointerEvents = 'none';
        }
        weatherRefresh();
        weatherTimer = setInterval(weatherRefresh, WEATHER_REFRESH_MS);
    } else {
        if (weatherTimer) { clearInterval(weatherTimer); weatherTimer = null; }
        if (weatherLayer) { map.removeLayer(weatherLayer); weatherLayer = null; }
        weatherFramePath = null;
    }
}

function weatherRefresh() {
    if (!weatherEnabled) return;
    fetch('https://api.rainviewer.com/public/weather-maps.json', {cache: 'no-store'})
        .then(function (resp) { return resp.json(); })
        .then(function (index) {
            if (!weatherEnabled) return;
            var past = index && index.radar && index.radar.past;
            if (!past || !past.length) return;
            var path = past[past.length - 1].path;
            if (path === weatherFramePath) return;      // same frame, nothing to do
            weatherFramePath = path;
            // colour scheme 2 (universal blue), smoothed, snow shown apart
            var fresh = L.tileLayer(
                index.host + path + '/' + WEATHER_TILE_SIZE + '/{z}/{x}/{y}/2/1_1.png', {
                pane: 'weatherPane',
                opacity: 0.65,
                // Their free tier asks for a credit. Leaflet shows it only
                // while the layer is on, and drops it when Weather is off.
                attribution: 'Radar &copy; RainViewer',
                tileSize: WEATHER_TILE_SIZE,
                zoomOffset: WEATHER_ZOOM_OFFSET,
                maxNativeZoom: WEATHER_MAX_NATIVE_ZOOM,
                minZoom: MIN_ZOOM,
                maxZoom: MAX_ZOOM
            });
            fresh.addTo(map);
            // Keep the old frame up until the new one has drawn, so the
            // radar doesn't blink out every time it refreshes.
            var previous = weatherLayer;
            weatherLayer = fresh;
            if (previous) {
                fresh.once('load', function () { map.removeLayer(previous); });
                setTimeout(function () {
                    if (map.hasLayer(previous)) { map.removeLayer(previous); }
                }, 5000);
            }
            updateWeatherClip();
        })
        .catch(function () {
            // Offline, or the API is down. Leave whatever is drawn rather
            // than clearing it - stale radar still beats none.
        });
}

// Confine the radar to WEATHER_RADIUS_M around the aircraft.
function updateWeatherClip() {
    var pane = map.getPane('weatherPane');
    if (!pane) return;
    // Before the aircraft has a position - not connected yet, or no GPS
    // fix - fall back to the middle of the map. Clipping to a zero-radius
    // circle instead just hides the whole layer, which looks exactly like
    // a broken feature. With Follow UAV on, the two are the same point
    // anyway once telemetry arrives.
    var at = marker ? marker.getLatLng() : map.getCenter();
    // Ground resolution shrinks with latitude as well as zoom, so the
    // circle has to be sized from both or 25km is only right at the equator.
    var metresPerPixel = 156543.03392804097 *
        Math.cos(at.lat * Math.PI / 180) / Math.pow(2, map.getZoom());
    var radiusPx = WEATHER_RADIUS_M / metresPerPixel;
    var point = map.latLngToLayerPoint(at);
    pane.style.clipPath = 'circle(' + radiusPx.toFixed(1) + 'px at ' +
                          point.x.toFixed(1) + 'px ' + point.y.toFixed(1) + 'px)';
}

// Layer points are stable while panning (the whole pane is transformed),
// but a zoom or a view reset moves them.
map.on('zoomend viewreset moveend', updateWeatherClip);

// ---- ADS-B traffic overlay ------------------------------------------------
// Nearby manned air traffic from adsb.lol's free public API (no key/account
// needed, no local receiver hardware - one of the same built-in sources
// KiteGCS's own Radar tool uses). The actual polling happens in Python
// (see AdsbWorker in adsb_provider.py) and NOT here via fetch() - the API
// has no CORS headers, so a browser-context fetch() from this page gets
// blocked outright (confirmed directly: "blocked by CORS policy"), while a
// plain server-side request from Python has no such restriction. This side
// just renders whatever contact list Python pushes via renderAdsbContacts().
var adsbMarkers = {};   // ICAO hex -> marker, reused across polls

// Top-down airliner silhouette (swept wings + tailplane), sized and shaped
// so its heading reads at a glance - the previous small arrow made the
// direction ambiguous. The plane rotates to the aircraft's track; the
// callsign label underneath deliberately does NOT rotate (hence the
// separate .adsb-rot element that the rotation is applied to).
function adsbIconFor(callsign) {
    return L.divIcon({
        className: 'adsb-icon',
        html:
            '<div style="width:34px;height:46px;position:relative;">' +
              '<div class="adsb-rot" style="width:34px;height:34px;">' +
                '<svg width="34" height="34" viewBox="-12 -12 24 24" xmlns="http://www.w3.org/2000/svg">' +
                  '<path d="M0,-11 C1.1,-11 1.7,-9.6 1.7,-8 L1.7,-4.2 L10.5,1.6 L10.5,4 L1.7,1.6 ' +
                  'L1.7,6.4 L4.6,8.6 L4.6,10.4 L0,9.2 L-4.6,10.4 L-4.6,8.6 L-1.7,6.4 L-1.7,1.6 ' +
                  'L-10.5,4 L-10.5,1.6 L-1.7,-4.2 L-1.7,-8 C-1.7,-9.6 -1.1,-11 0,-11 Z" ' +
                  'fill="#ff2e63" stroke="#ffffff" stroke-width="0.9" stroke-linejoin="round"/>' +
                '</svg>' +
              '</div>' +
              '<div class="adsb-label">' + callsign + '</div>' +
            '</div>',
        iconSize: [34, 46],
        iconAnchor: [17, 17]   // anchor on the plane itself, not the label
    });
}

var adsbEnabled = false;

function setAdsbEnabled(enabled) {
    adsbEnabled = enabled;
    if (bridge) {
        // Send the centre first so the immediate poll this triggers has
        // somewhere to look.
        sendAdsbCenter();
        bridge.adsbToggled(enabled);
    }
    if (!enabled) {
        clearAdsbMarkers();
    }
}

// Traffic is fetched around the area you're LOOKING AT (the map centre),
// not around the UAV - the same thing KiteGCS does for its online feeds.
// These community feeds only cover where volunteers run receivers, so a
// rural flying site can legitimately show nothing while the map centred on
// a nearby airway/airport shows plenty.
function sendAdsbCenter() {
    if (!bridge) return;
    var c = map.getCenter();
    bridge.adsbCenter(c.lat, realLon(c.lng));
}

// Throttled hard: while Follow UAV is on we call map.panTo() on EVERY
// animation frame, and panTo fires 'moveend' each time - an unthrottled
// handler here would fire a QWebChannel message to Python ~60x/second and
// visibly wreck the map's smoothness.
var adsbLastCenterSent = 0;
map.on('moveend', function () {
    if (!adsbEnabled) return;
    var now = Date.now();
    if (now - adsbLastCenterSent < 2000) return;
    adsbLastCenterSent = now;
    sendAdsbCenter();
});

function clearAdsbMarkers() {
    for (var k in adsbMarkers) {
        map.removeLayer(adsbMarkers[k]);
    }
    adsbMarkers = {};
}

// Great-circle distance in km - used for the "how far from me" figure in
// each contact's readout, measured from the UAV when we have its position
// (what actually matters in flight), else from the map centre.
function adsbDistanceKm(lat, lon) {
    var ref = marker ? marker.getLatLng() : map.getCenter();
    var R = 6371, d2r = Math.PI / 180;
    var dLat = (lat - ref.lat) * d2r, dLon = (lon - ref.lng) * d2r;
    var a = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
            Math.cos(ref.lat * d2r) * Math.cos(lat * d2r) *
            Math.sin(dLon / 2) * Math.sin(dLon / 2);
    return 2 * R * Math.asin(Math.min(1, Math.sqrt(a)));
}

function adsbReadout(ac, callsign, track) {
    // Feeds report feet / knots / feet-per-minute; shown in metric to match
    // the rest of this app's telemetry.
    var parts = [callsign];
    if (typeof ac.alt_baro === 'number') {
        parts.push(Math.round(ac.alt_baro * 0.3048) + ' m');
    }
    if (typeof ac.vert_rate === 'number' && Math.abs(ac.vert_rate) >= 50) {
        var vs = ac.vert_rate * 0.00508;  // ft/min -> m/s
        parts.push((vs > 0 ? '▲' : '▼') + Math.abs(vs).toFixed(1) + ' m/s');
    }
    if (typeof ac.gs === 'number') {
        parts.push(Math.round(ac.gs * 1.852) + ' km/h');
    }
    parts.push(adsbDistanceKm(ac.lat, ac.lon).toFixed(0) + ' km');
    parts.push(Math.round(track) + '°');
    return parts.join(' · ');
}

// Markers are keyed by ICAO hex and REUSED across polls (moved/relabelled
// in place), not torn down and rebuilt. At ~70 contacts refreshed every 5s,
// recreating every divIcon + tooltip + popup meant a burst of DOM churn on
// each poll - exactly the kind of hitch we just finished removing from the
// map's motion.
// Same centre the weather clip uses: the aircraft, or the middle of the
// map before there is a fix, so the two circles always coincide.
function adsbCentre() {
    return marker ? marker.getLatLng() : map.getCenter();
}

function metresBetween(a, bLat, bLon) {
    var R = 6371008.8;
    var p1 = a.lat * Math.PI / 180, p2 = bLat * Math.PI / 180;
    var dp = p2 - p1;
    var dl = (bLon - a.lng) * Math.PI / 180;
    var h = Math.sin(dp / 2) * Math.sin(dp / 2) +
            Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) * Math.sin(dl / 2);
    return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

function renderAdsbContacts(contacts) {
    var seen = {};
    var centre = adsbCentre();
    for (var i = 0; i < contacts.length; i++) {
        var ac = contacts[i];
        if (typeof ac.lat !== 'number' || typeof ac.lon !== 'number') continue;
        // Outside the circle it is not drawn, and any marker it already had
        // is dropped below with everything else that went unseen.
        if (metresBetween(centre, ac.lat, ac.lon) > ADSB_RADIUS_M) continue;
        var track = typeof ac.track === 'number' ? ac.track : 0;
        var callsign = (ac.flight || ac.hex || '?').trim();
        var key = ac.hex || callsign;
        seen[key] = true;

        var m = adsbMarkers[key], at = [ac.lat, lonOnMap(ac.lon)];
        if (!m) {
            m = L.marker(at, { icon: adsbIconFor(callsign) }).addTo(map);
            m.bindTooltip('', { direction: 'top', offset: [0, -14], className: 'adsb-tip' });
            m.bindPopup('');
            adsbMarkers[key] = m;
        } else {
            m.setLatLng(at);
        }

        // Rotated the same way our own plane marker is (see _animateMarker):
        // a CSS transform on the icon's rotating element, since vanilla
        // Leaflet has no marker-rotation option built in.
        var el = m.getElement();
        if (el) {
            var rot = el.querySelector('.adsb-rot');
            // Whole degrees, and only on a change - the same reason as the
            // aircraft marker and the compass. Every contact carries its
            // own angle, so with traffic about this multiplies.
            if (rot) {
                var td = ((Math.round(track) % 360) + 360) % 360;
                if (rot.__rotDeg !== td) {
                    rot.__rotDeg = td;
                    rot.style.transform = 'rotate(' + td + 'deg)';
                }
            }
            var lbl = el.querySelector('.adsb-label');
            if (lbl && lbl.textContent !== callsign) lbl.textContent = callsign;
        }

        m.setTooltipContent(adsbReadout(ac, callsign, track));
        m.setPopupContent(
            '<b>' + callsign + '</b>' +
            (ac.type ? ('<br>Type: ' + ac.type) : '') +
            (ac.squawk ? ('<br>Squawk: ' + ac.squawk) : '') +
            (ac.hex ? ('<br>ICAO: ' + ac.hex) : '')
        );
    }

    // Drop contacts that have dropped out of the feed.
    for (var k in adsbMarkers) {
        if (!seen[k]) {
            map.removeLayer(adsbMarkers[k]);
            delete adsbMarkers[k];
        }
    }
}

// ---- Terrain Radar overlay -----------------------------------------------
// Forward-looking, track-up terrain-awareness fan (EGPWS-style), ported
// from KiteGCS's own terrain radar widget - same idea, same free Copernicus
// GLO-30 elevation source (see terrain_provider.py), plain SVG here instead
// of Svelte. Python pushes two kinds of updates:
//   setTerrainFan()  - raw elevations. Rare: only when the vehicle's
//                       position/heading/range moved enough to matter,
//                       since a new fan can mean a fresh terrain tile
//                       download on the Python side.
//   setTerrainRef()  - current altitude/speed/climb. Frequent and cheap:
//                       just recolours the already-sampled cells, no new
//                       sampling - mirrors Kite's split between expensive
//                       geometry and live colour.
var TR_SIZE = 200;
var TR_HALF_ANGLE = 60 * Math.PI / 180;  // must match TerrainRadarWorker.HALF_ANGLE_DEG
var TR_RING_R = 6, TR_APEX_Y = TR_SIZE - TR_RING_R - 3, TR_R = TR_APEX_Y - 6;
// Total clearance colour scale in metres - how much terrain clearance the
// red->green ramp spans. Freely typeable (60/120/250 were just KiteGCS's
// presets, not anything the maths depends on); clamped only to keep the
// ramp meaningful.
var TR_SCALE_MIN = 5, TR_SCALE_MAX = 2000;
var trScaleM = 120;
var trPredictive = false;
var trFan = null;  // {elev, rangeM, angCells, radCells, cellEls}
var trAltMsl = 0, trSpeed = 0;
var trVarioBuf = [];

function trPx(thetaRel, dist, range) {
    var r = (dist / range) * TR_R;
    return [TR_SIZE / 2 + r * Math.sin(thetaRel), TR_APEX_Y - r * Math.cos(thetaRel)];
}

var TR_RAMP = [[231, 76, 60], [230, 126, 34], [241, 196, 15], [46, 204, 113]];
function trRamp(t) {
    var x = Math.min(1, Math.max(0, t)) * (TR_RAMP.length - 1);
    var i = Math.min(TR_RAMP.length - 2, Math.floor(x));
    var f = x - i, a = TR_RAMP[i], b = TR_RAMP[i + 1];
    return 'rgb(' + Math.round(a[0] + (b[0] - a[0]) * f) + ',' +
        Math.round(a[1] + (b[1] - a[1]) * f) + ',' + Math.round(a[2] + (b[2] - a[2]) * f) + ')';
}

function trSlope() {
    if (trSpeed <= 2 || trVarioBuf.length === 0) return 0;
    var avg = trVarioBuf.reduce(function (a, b) { return a + b; }, 0) / trVarioBuf.length;
    return avg / trSpeed;
}

// Continuous red -> green ramp over 0..scale (clearance < 0 clamps red,
// terrain more than `scale` below the reference is unpainted/transparent).
function trColorFor(elev, dist) {
    if (elev === null || elev === undefined) return null;
    var scale = trScaleM;
    var ref = trPredictive ? (trAltMsl + trSlope() * dist) : trAltMsl;
    var clear = ref - elev;
    if (clear >= scale) return null;
    return trRamp(clear / scale);
}

function setTerrainRef(altMsl, groundSpeed, climbMps) {
    trAltMsl = altMsl;
    trSpeed = groundSpeed;
    trVarioBuf.push(climbMps);
    if (trVarioBuf.length > 5) trVarioBuf.shift();
    trRenderTerrainRadar();
}

// ---- height above ground along the track ------------------------------
//
// Two inputs arriving at very different rates. The ground comes from a
// worker thread whenever the aircraft has moved far enough to be worth
// re-reading tiles - seconds apart, sometimes longer. The altitude comes
// with every telemetry frame. Keeping them apart means the trace follows
// a climb or descent smoothly without asking the disk for a hillside that
// has not moved.
var apElevs = null;      // metres AMSL, or null per sample where no tile
var apBehind = 0;        // metres of track astern
var apAhead = 0;         // metres ahead
var apAmsl = null;       // the aircraft, metres AMSL
// Metres of height per metre along the track. The flight path is drawn at
// this gradient rather than level, and - the part that matters - the gap
// ahead is measured against it. Descending towards rising ground, a level
// line flatters the situation exactly when it should not.
var apSlope = 0;
// Where the aircraft has actually been: [metres astern, altitude AMSL],
// oldest first. The line behind is drawn through these rather than
// projected backwards at the current gradient, because behind is history
// and history is known - it climbed and descended, and a straight line
// would be inventing a flight that was never flown.
var apHistory = null;
// How far along the slice the aircraft has flown since it was read. The
// ground is read seconds apart, and over a rising slope the number for right
// here was that of where the aircraft had been: 697 m, and 617 m was real.
var apMoved = 0;

var AP_L = 34, AP_R = 292, AP_T = 30, AP_B = 116;   // the plot box

function setTerrainStatus(text) {
    // The radar's placeholder says what the terrain is doing, not just
    // that there is none of it. "no data" was shown for the whole of a
    // 41MB download, which reads as a broken program rather than a busy
    // one, and cost somebody twenty minutes deciding which.
    //
    // Only while there is nothing drawn: once the fan is up the radar
    // shows the ground, and a download for the next tile along is not
    // worth covering it with.
    var box = document.getElementById('tr-placeholder');
    if (!box) { return; }
    box.textContent = text || 'Terrain Radar - no data';
}

function setAglProfile(elevs, behindM, aheadM) {
    apElevs = elevs;
    apBehind = behindM;
    apAhead = aheadM;
    drawAglProfile();
}

function setAglAltitude(amsl, slope, history, movedM) {
    apAmsl = amsl;
    apSlope = slope || 0;
    apHistory = history || null;
    apMoved = movedM || 0;
    drawAglProfile();
}

function clearAglProfile() {
    apElevs = null;
    apAmsl = null;
    var box = document.getElementById('agl-profile');
    if (box) { box.style.display = 'none'; }
}

function apNiceStep(span, want) {
    // A round number of metres per gridline, whatever the span turns out
    // to be - 1, 2 or 5 times a power of ten. `want` is roughly how many
    // gridlines are wanted: five reads about right at this size, and
    // three left the distance axis labelled only at 0 and 2000.
    var raw = span / (want || 5.0);
    var mag = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10));
    var n = raw / mag;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * mag;
}

function drawAglProfile() {
    var box = document.getElementById('agl-profile');
    if (!box) { return; }
    if (!apElevs || !apElevs.length || apAmsl === null) {
        box.style.display = 'none';
        return;
    }
    // Relative to the aircraft: negative is below it, positive is ground
    // standing higher than it is flying.
    var n = apElevs.length, span = apBehind + apAhead;
    var rel = [], any = false, lo = 0, hi = 0;
    for (var i = 0; i < n; i++) {
        var e = apElevs[i];
        if (e === null || e === undefined) { rel.push(null); continue; }
        var r = e - apAmsl;
        rel.push(r);
        if (!any) { lo = hi = r; any = true; }
        lo = Math.min(lo, r); hi = Math.max(hi, r);
    }
    if (!any) { box.style.display = 'none'; return; }
    // 'block', not '': the stylesheet hides this panel until there is
    // ground to draw, and clearing the inline style just lets that rule
    // win again. It has to be overridden with a real value.
    box.style.display = 'block';

    // Always show the aircraft's own level, and never squash the picture
    // into a sliver when the ground happens to be flat. The flight path's
    // far ends count too, or a steep descent would leave the line drawn
    // off the bottom of the box.
    var pathBack = apSlope * -apBehind, pathFwd = apSlope * apAhead;
    hi = Math.max(hi, 0); lo = Math.min(lo, 0);
    // The track flown behind has to fit, because it happened. The
    // projection ahead deliberately does NOT: a steep climb would put its
    // far end a kilometre above everything else and squash the ground -
    // the thing the panel is for - into a band a few pixels tall. It is
    // allowed to run off the edge instead, and is clipped there.
    if (apHistory) {
        for (i = 0; i < apHistory.length; i++) {
            var hr = apHistory[i][1] - apAmsl;
            hi = Math.max(hi, hr); lo = Math.min(lo, hr);
        }
    }
    if (hi - lo < 60) { lo = hi - 60; }
    var pad = (hi - lo) * 0.12;
    hi += pad; lo -= pad;

    var xOf = function (d) {
        return AP_L + (AP_R - AP_L) * (d + apBehind) / span;
    };
    var yOf = function (r) {
        return AP_B - (AP_B - AP_T) * (r - lo) / (hi - lo);
    };
    var distOf = function (i) { return -apBehind + span * i / (n - 1); };

    // The ground, as one filled shape down to the bottom of the box. Gaps
    // where no tile has arrived break it rather than being bridged with a
    // straight line, which would draw ground that was never measured.
    var below = [], above = [];
    var run = null;
    for (i = 0; i < n; i++) {
        if (rel[i] === null) {
            if (run && run.length > 1) { below.push(run); }
            run = null;
            continue;
        }
        if (!run) { run = []; }
        run.push([xOf(distOf(i)), yOf(rel[i])]);
    }
    if (run && run.length > 1) { below.push(run); }

    var d = '';
    below.forEach(function (seg) {
        d += 'M' + seg[0][0].toFixed(1) + ',' + AP_B.toFixed(1);
        seg.forEach(function (p) { d += 'L' + p[0].toFixed(1) + ',' + p[1].toFixed(1); });
        d += 'L' + seg[seg.length - 1][0].toFixed(1) + ',' + AP_B.toFixed(1) + 'Z';
    });
    document.getElementById('ap-ground').setAttribute('d', d);

    // Anything above the aircraft's level again, clipped at that level, so
    // the part that is actually a problem is the part that is red.
    var dh = '';
    below.forEach(function (seg) {
        var start = null, pts = [];
        seg.forEach(function (p) {
            if (p[1] <= yOf(0)) {           // smaller y is higher up
                if (start === null) { start = p[0]; pts = []; }
                pts.push(p);
            } else if (start !== null) {
                dh += apHighPath(start, pts, yOf(0));
                start = null;
            }
        });
        if (start !== null) { dh += apHighPath(start, pts, yOf(0)); }
    });
    document.getElementById('ap-ground-high').setAttribute('d', dh);

    // The flight path, at the gradient the aircraft is actually on:
    // solid behind, where it has been, dashed ahead, because ahead is a
    // projection of the present climb rate rather than a fact.
    var y0 = yOf(0), x0 = xOf(0);
    var back = document.getElementById('ap-level-back');
    var bd = '';
    if (apHistory && apHistory.length > 1) {
        // Oldest first, so this runs left to right and finishes at the
        // aircraft. Anything older than the panel's span is dropped
        // rather than drawn off the edge.
        apHistory.forEach(function (pt) {
            var hx = xOf(-pt[0]);
            if (hx < AP_L) { return; }
            bd += (bd ? 'L' : 'M') + hx.toFixed(1) + ','
                + yOf(pt[1] - apAmsl).toFixed(1);
        });
    }
    if (bd) {
        bd += 'L' + x0.toFixed(1) + ',' + y0.toFixed(1);
    } else {
        // Nothing flown yet - just connected, or stationary. Fall back to
        // the gradient, which at least says which way it is going.
        bd = 'M' + AP_L + ',' + yOf(pathBack).toFixed(1)
           + 'L' + x0.toFixed(1) + ',' + y0.toFixed(1);
    }
    back.setAttribute('d', bd);
    var fwd = document.getElementById('ap-level-fwd');
    fwd.setAttribute('x1', x0); fwd.setAttribute('x2', AP_R);
    fwd.setAttribute('y1', y0); fwd.setAttribute('y2', yOf(pathFwd));
    var now = document.getElementById('ap-now');
    now.setAttribute('x1', x0); now.setAttribute('x2', x0);
    now.setAttribute('y1', AP_T); now.setAttribute('y2', AP_B);
    document.getElementById('ap-uav-ring').setAttribute('cx', x0);
    document.getElementById('ap-uav-ring').setAttribute('cy', y0);
    document.getElementById('ap-uav-dot').setAttribute('cx', x0);
    document.getElementById('ap-uav-dot').setAttribute('cy', y0);

    // Gridlines under everything, their labels over it, so a flight path
    // crossing the bottom of the panel passes behind the distances rather
    // than through them.
    var grid = '', labels = '';
    var vstep = apNiceStep(hi - lo);
    for (var v = Math.ceil(lo / vstep) * vstep; v <= hi; v += vstep) {
        var y = yOf(v);
        grid += '<line class="ap-axis" x1="' + AP_L + '" y1="' + y.toFixed(1)
              + '" x2="' + AP_R + '" y2="' + y.toFixed(1) + '"/>';
        labels += '<text class="ap-tick" x="' + (AP_L - 4) + '" y="' + (y + 3).toFixed(1)
                + '" text-anchor="end">' + Math.round(v) + '</text>';
    }
    var hstep = apNiceStep(span);
    for (var dm = -Math.floor(apBehind / hstep) * hstep; dm <= apAhead; dm += hstep) {
        var x = xOf(dm);
        labels += '<text class="ap-tick" x="' + x.toFixed(1) + '" y="' + (AP_B + 12)
                + '" text-anchor="middle">' + Math.abs(Math.round(dm)) + '</text>';
    }
    document.getElementById('ap-grid').innerHTML = grid;
    document.getElementById('ap-labels').innerHTML = labels;

    // The two numbers. AGL is the gap right here; the one on the right is
    // the smallest gap anywhere ahead - measured against the path the
    // aircraft is on, not against its present altitude held level, so a
    // descent towards rising ground reads as the problem it is.
    //
    // Ahead of where it is by now, not of where the ground was read: that
    // waits while a terrain tile is downloaded, minutes on a slow link. Far
    // past the usual - it is read again every 5 s - the far end of the way
    // ahead is not known.
    var worst = null, worstGap = null;
    var unknownAhead = Math.abs(apMoved) > apAhead * 0.1;
    for (i = 0; i < n; i++) {
        var on = distOf(i) - apMoved;
        if (rel[i] === null) {
            if (on >= 0) { unknownAhead = true; }
            continue;
        }
        if (on >= 0) {
            var gap = apSlope * on - rel[i];
            if (worstGap === null || gap < worstGap) { worstGap = gap; worst = i; }
        }
    }
    var aglEl = document.getElementById('ap-agl');
    // Between the two samples it is over now; one of them, if the other is
    // not known; and no number over ground that nobody knows.
    var here = Math.max(0, Math.min(n - 1,
                                    (apMoved + apBehind) / span * (n - 1)));
    var i0 = Math.floor(here), i1 = Math.min(n - 1, i0 + 1);
    var under = (apMoved > apAhead || apMoved < -apBehind) ? null
        : rel[i0] === null ? rel[i1] : rel[i1] === null ? rel[i0]
        : rel[i0] + (rel[i1] - rel[i0]) * (here - i0);
    aglEl.textContent = (under === null) ? '--' : Math.round(-under) + ' m';
    var aheadEl = document.getElementById('ap-ahead');
    aheadEl.setAttribute('class', 'ap-ahead');
    if (worst === null) {
        aheadEl.textContent = '--';
    } else {
        var clear = worstGap;
        // With a "?" where part of the way is not known: the gap to the
        // ground that is known is not the smallest there is.
        aheadEl.textContent = '▸ ' + Math.round(clear) + ' m'
            + (unknownAhead ? ' ?' : '');
        if (clear <= 0) { aheadEl.setAttribute('class', 'ap-ahead bad'); }
        else if (clear < 50 || unknownAhead) {
            aheadEl.setAttribute('class', 'ap-ahead warn');
        }
    }
}

function apHighPath(x0, pts, yLevel) {
    if (!pts.length) { return ''; }
    var s = 'M' + x0.toFixed(1) + ',' + yLevel.toFixed(1);
    pts.forEach(function (p) { s += 'L' + p[0].toFixed(1) + ',' + p[1].toFixed(1); });
    s += 'L' + pts[pts.length - 1][0].toFixed(1) + ',' + yLevel.toFixed(1) + 'Z';
    return s;
}

function setTerrainFan(elevJson, rangeM, angCells, radCells) {
    trFan = { elev: elevJson, rangeM: rangeM, angCells: angCells, radCells: radCells };
    trBuildTerrainGeometry();
    trRenderTerrainRadar();
}

function trBuildTerrainGeometry() {
    if (!trFan) return;
    // Nothing known anywhere ahead is nothing drawn, and then the text says
    // why. Hidden behind an empty fan, "download failed - retrying" was
    // never seen by anybody.
    var known = trFan.elev.some(function (e) {
        return e !== null && e !== undefined;
    });
    document.getElementById('tr-svg').style.display = known ? 'block' : 'none';
    document.getElementById('tr-placeholder').style.display =
        known ? 'none' : 'flex';

    var range = trFan.rangeM, ang = trFan.angCells, rad = trFan.radCells;
    var half = TR_HALF_ANGLE;
    var SVGNS = 'http://www.w3.org/2000/svg';

    var cellsG = document.getElementById('tr-cells');
    cellsG.innerHTML = '';
    trFan.cellEls = [];
    for (var a = 0; a < ang; a++) {
        var tA = -half + (2 * half * a) / ang, tB = -half + (2 * half * (a + 1)) / ang;
        for (var b = 0; b < rad; b++) {
            var r0 = range * b / rad, r1 = range * (b + 1) / rad;
            var p0 = trPx(tA, r0, range), p1 = trPx(tB, r0, range);
            var p2 = trPx(tB, r1, range), p3 = trPx(tA, r1, range);
            var path = document.createElementNS(SVGNS, 'path');
            path.setAttribute('d',
                'M' + p0[0].toFixed(1) + ' ' + p0[1].toFixed(1) +
                'L' + p1[0].toFixed(1) + ' ' + p1[1].toFixed(1) +
                'L' + p2[0].toFixed(1) + ' ' + p2[1].toFixed(1) +
                'L' + p3[0].toFixed(1) + ' ' + p3[1].toFixed(1) + 'Z');
            cellsG.appendChild(path);
            trFan.cellEls.push({ el: path, dist: range * (b + 0.5) / rad, elev: trFan.elev[a * rad + b] });
        }
    }

    // Fan sector (apex -> outer arc -> apex), used to clip the cells above.
    var sectorD = 'M' + (TR_SIZE / 2) + ' ' + TR_APEX_Y;
    for (var s = 0; s <= ang; s++) {
        var th = -half + (2 * half * s) / ang;
        var p = trPx(th, range, range);
        sectorD += 'L' + p[0].toFixed(1) + ' ' + p[1].toFixed(1);
    }
    document.getElementById('tr-fan-sector').setAttribute('d', sectorD + 'Z');

    // Range arcs (thirds) + distance labels.
    var arcsG = document.getElementById('tr-arcs');
    var labelsG = document.getElementById('tr-labels');
    arcsG.innerHTML = '';
    labelsG.innerHTML = '';
    for (var k = 1; k <= 3; k++) {
        var dist = range * k / 3;
        var d = '';
        for (var s2 = 0; s2 <= ang; s2++) {
            var th2 = -half + (2 * half * s2) / ang;
            var pa = trPx(th2, dist, range);
            d += (s2 === 0 ? 'M' : 'L') + pa[0].toFixed(1) + ' ' + pa[1].toFixed(1);
        }
        var arcPath = document.createElementNS(SVGNS, 'path');
        arcPath.setAttribute('class', 'tr-arc');
        arcPath.setAttribute('d', d);
        arcsG.appendChild(arcPath);

        var rr = (dist / range) * TR_R;
        var label = document.createElementNS(SVGNS, 'text');
        label.setAttribute('class', 'tr-dist-label');
        label.setAttribute('x', TR_SIZE / 2 + 3);
        label.setAttribute('y', TR_APEX_Y - rr + 4);
        label.setAttribute('style', 'font-size:9px;');
        label.textContent = Math.round(dist);
        labelsG.appendChild(label);
    }

    // Fan edges + heading line (always straight up - the fan is already
    // track-up since terrain was sampled relative to heading, not true bearing).
    var l = trPx(-half, range, range), r = trPx(half, range, range);
    document.getElementById('tr-edges').setAttribute('d',
        'M' + (TR_SIZE / 2) + ' ' + TR_APEX_Y + 'L' + l[0].toFixed(1) + ' ' + l[1].toFixed(1) +
        'M' + (TR_SIZE / 2) + ' ' + TR_APEX_Y + 'L' + r[0].toFixed(1) + ' ' + r[1].toFixed(1));
    var top = trPx(0, range, range);
    var hdgLine = document.getElementById('tr-hdg-line');
    hdgLine.setAttribute('x1', TR_SIZE / 2); hdgLine.setAttribute('y1', TR_APEX_Y);
    hdgLine.setAttribute('x2', top[0].toFixed(1)); hdgLine.setAttribute('y2', top[1].toFixed(1));

    trShowScale();
    document.getElementById('tr-mode-btn').textContent = trPredictive ? 'PRED' : 'REL';
}

// Ground nobody knows, past the edge of the stored terrain. Unpainted it
// looked just like ground far below.
var TR_UNKNOWN = 'rgba(150,160,170,0.45)';

function trRenderTerrainRadar() {
    if (!trFan || !trFan.cellEls) return;
    for (var i = 0; i < trFan.cellEls.length; i++) {
        var c = trFan.cellEls[i];
        var fill = (c.elev === null || c.elev === undefined)
            ? TR_UNKNOWN : trColorFor(c.elev, c.dist);
        if (fill) {
            c.el.setAttribute('fill', fill);
            c.el.style.display = '';
        } else {
            c.el.style.display = 'none';
        }
    }
}

function toggleTerrainMode() {
    trPredictive = !trPredictive;
    document.getElementById('tr-mode-btn').textContent = trPredictive ? 'PRED' : 'REL';
    trRenderTerrainRadar();
}
function trShowScale() {
    var el = document.getElementById('tr-scale-input');
    // Don't fight the user while they're mid-edit.
    if (el && document.activeElement !== el) el.value = trScaleM + 'm';
}

function trApplyScale() {
    var el = document.getElementById('tr-scale-input');
    if (!el) return;
    // Tolerate "120", "120m", " 120 m" alike.
    var v = wpTypedAlt(el.value);
    if (isFinite(v) && v > 0) {
        trScaleM = Math.min(TR_SCALE_MAX, Math.max(TR_SCALE_MIN, v));
        trRenderTerrainRadar();
    }
    el.value = trScaleM + 'm';   // echo back what was actually applied
}

(function () {
    var el = document.getElementById('tr-scale-input');
    if (!el) return;
    el.addEventListener('keydown', function (e) {
        // The map binds its own keys (+/- zoom, arrows pan) - keep typing
        // here from also driving the map underneath.
        e.stopPropagation();
        if (e.key === 'Enter') { trApplyScale(); el.blur(); }
        else if (e.key === 'Escape') { el.value = trScaleM + 'm'; el.blur(); }
    });
    el.addEventListener('blur', trApplyScale);
    el.addEventListener('focus', function () {
        el.value = String(trScaleM);   // drop the 'm' so it's ready to overtype
        el.select();
    });
    // Clicking the field shouldn't also register as a map click.
    el.addEventListener('mousedown', function (e) { e.stopPropagation(); });
    el.addEventListener('dblclick', function (e) { e.stopPropagation(); });
})();
</script>
</body>
</html>
"""


class Bridge(QObject):
    """
    The Python-side object exposed to JavaScript via QWebChannel - Qt's
    actual supported mechanism for JS-to-Python calls in QWebEngine.
    """
    fly_to_here = Signal(float, float)
    waypoint_added = Signal(float, float, int)
    waypoint_alt_changed = Signal(int, float)
    waypoint_cmd_changed = Signal(int, str)
    waypoint_act = Signal(int)
    waypoint_moved = Signal(int, float, float)
    adsb_toggled = Signal(bool)
    adsb_center_changed = Signal(float, float)
    tile_cache_limit_changed = Signal(int)
    tile_cache_clear_requested = Signal()
    terrain_cache_limit_changed = Signal(int)
    terrain_cache_clear_requested = Signal()
    video_requested = Signal()
    qr_requested = Signal()
    terrain_follow_requested = Signal(bool)
    fence_requested = Signal(list)
    fence_cleared = Signal()
    fence_erased = Signal()
    fence_on_again = Signal()
    home_moved = Signal(float, float)
    plan_read_pressed = Signal(bool)
    terrain_upload_pressed = Signal()
    terrain_upload_requested = Signal(list)
    terrain_upload_stopped = Signal()
    waypoint_mode_off = Signal()

    @Slot(float, float)
    def flyToHere(self, lat, lon):
        self.fly_to_here.emit(lat, lon)

    @Slot(float, float)
    def homeMoved(self, lat, lon):
        self.home_moved.emit(lat, lon)

    @Slot(float, float, int)
    def waypointAdded(self, lat, lon, wp_id):
        self.waypoint_added.emit(lat, lon, wp_id)

    @Slot(int, str)
    def waypointCmdChanged(self, wp_id, cmd):
        """Waypoint or Land, chosen in the point's own popup."""
        self.waypoint_cmd_changed.emit(int(wp_id), str(cmd))

    @Slot(int, float)
    def waypointAltChanged(self, wp_id, alt):
        self.waypoint_alt_changed.emit(wp_id, alt)

    @Slot(int)
    def waypointAct(self, wp_id):
        """ACT pressed in a waypoint's popup: fly to it now."""
        self.waypoint_act.emit(int(wp_id))

    @Slot(int, float, float)
    def waypointMoved(self, wp_id, lat, lon):
        """A waypoint held and dragged to another place."""
        self.waypoint_moved.emit(int(wp_id), lat, lon)

    @Slot(str)
    def fenceRequested(self, points_json):
        """The drawn corners, as JSON, once Done is pressed.

        JSON rather than a nested array: QWebChannel flattens those on
        the way across, and a fence is exactly a nested array.
        """
        try:
            pts = json.loads(points_json)
        except (ValueError, TypeError):
            return
        self.fence_requested.emit(
            [(float(a), float(b)) for a, b in pts if a is not None])

    @Slot()
    def fenceCleared(self):
        self.fence_cleared.emit()

    @Slot()
    def fenceErased(self):
        self.fence_erased.emit()

    @Slot()
    def fenceOnAgain(self):
        self.fence_on_again.emit()

    @Slot(bool)
    def planReadPressed(self, edited):
        self.plan_read_pressed.emit(edited)

    @Slot()
    def terrainUploadPressed(self):
        self.terrain_upload_pressed.emit()

    @Slot(str)
    def terrainUploadRequested(self, points_json):
        """The drawn area's corners, as JSON - see fenceRequested."""
        try:
            pts = json.loads(points_json)
        except (ValueError, TypeError):
            return
        self.terrain_upload_requested.emit(
            [(float(a), float(b)) for a, b in pts if a is not None])

    @Slot()
    def terrainUploadStopped(self):
        self.terrain_upload_stopped.emit()

    @Slot()
    def waypointModeOff(self):
        """The page stopped queueing waypoints by itself: drawing a fence
        or a terrain area takes the map's clicks."""
        self.waypoint_mode_off.emit()

    @Slot(bool)
    def adsbToggled(self, enabled):
        self.adsb_toggled.emit(enabled)

    @Slot(float, float)
    def adsbCenter(self, lat, lon):
        self.adsb_center_changed.emit(lat, lon)

    @Slot(int)
    def tileCacheLimitChanged(self, megabytes):
        self.tile_cache_limit_changed.emit(megabytes)

    @Slot()
    def videoRequested(self):
        self.video_requested.emit()

    @Slot()
    def qrRequested(self):
        self.qr_requested.emit()

    @Slot(bool)
    def terrainFollowRequested(self, on):
        self.terrain_follow_requested.emit(bool(on))

    @Slot()
    def tileCacheClearRequested(self):
        self.tile_cache_clear_requested.emit()

    @Slot(int)
    def terrainCacheLimitChanged(self, megabytes):
        self.terrain_cache_limit_changed.emit(megabytes)

    @Slot()
    def terrainCacheClearRequested(self):
        self.terrain_cache_clear_requested.emit()


class MapView(QWebEngineView):
    fly_to_here = Signal(float, float)
    waypoint_added = Signal(float, float, int)
    waypoint_alt_changed = Signal(int, float)
    waypoint_cmd_changed = Signal(int, str)
    waypoint_act = Signal(int)
    waypoint_moved = Signal(int, float, float)
    adsb_toggled = Signal(bool)
    adsb_center_changed = Signal(float, float)
    tile_cache_limit_changed = Signal(int)
    tile_cache_clear_requested = Signal()
    terrain_cache_limit_changed = Signal(int)
    terrain_cache_clear_requested = Signal()
    video_requested = Signal()
    qr_requested = Signal()
    terrain_follow_requested = Signal(bool)
    fence_requested = Signal(list)
    fence_cleared = Signal()
    fence_erased = Signal()
    fence_on_again = Signal()
    home_moved = Signal(float, float)
    plan_read_pressed = Signal(bool)
    terrain_upload_pressed = Signal()
    terrain_upload_requested = Signal(list)
    terrain_upload_stopped = Signal()
    waypoint_mode_off = Signal()

    def __init__(self, tile_proxy_port: int, parent=None):
        super().__init__(parent)
        _clear_browser_cache()

        self._bridge = Bridge()
        # Queued, every one of them, and this matters.
        #
        # A bridge slot is called by JavaScript, synchronously, while
        # WebEngine is part-way through its own call. Anything the
        # handler then does that re-enters the page - running more
        # JavaScript, or opening a modal dialog and spinning a nested
        # event loop - happens underneath that call. Qt WebEngine faults
        # on this: six access violations inside Qt6WebEngineCore have
        # been logged against builds that did it, the Clear fence button
        # among them, which reaches the page again through the fence
        # warnings before its own JavaScript has returned.
        #
        # Queuing the hop lets the JavaScript call finish first and runs
        # the handler on the next turn of the event loop, where the page
        # is no longer in the middle of anything.
        self._bridge.fly_to_here.connect(
            self.fly_to_here, Qt.ConnectionType.QueuedConnection)
        self._bridge.waypoint_added.connect(
            self.waypoint_added, Qt.ConnectionType.QueuedConnection)
        self._bridge.waypoint_alt_changed.connect(
            self.waypoint_alt_changed, Qt.ConnectionType.QueuedConnection)
        self._bridge.waypoint_cmd_changed.connect(
            self.waypoint_cmd_changed, Qt.ConnectionType.QueuedConnection)
        self._bridge.waypoint_act.connect(
            self.waypoint_act, Qt.ConnectionType.QueuedConnection)
        self._bridge.waypoint_moved.connect(
            self.waypoint_moved, Qt.ConnectionType.QueuedConnection)
        self._bridge.fence_requested.connect(
            self.fence_requested, Qt.ConnectionType.QueuedConnection)
        self._bridge.fence_cleared.connect(
            self.fence_cleared, Qt.ConnectionType.QueuedConnection)
        self._bridge.fence_erased.connect(
            self.fence_erased, Qt.ConnectionType.QueuedConnection)
        self._bridge.fence_on_again.connect(
            self.fence_on_again, Qt.ConnectionType.QueuedConnection)
        self._bridge.home_moved.connect(
            self.home_moved, Qt.ConnectionType.QueuedConnection)
        self._bridge.plan_read_pressed.connect(
            self.plan_read_pressed, Qt.ConnectionType.QueuedConnection)
        self._bridge.terrain_upload_pressed.connect(
            self.terrain_upload_pressed, Qt.ConnectionType.QueuedConnection)
        self._bridge.terrain_upload_requested.connect(
            self.terrain_upload_requested, Qt.ConnectionType.QueuedConnection)
        self._bridge.terrain_upload_stopped.connect(
            self.terrain_upload_stopped, Qt.ConnectionType.QueuedConnection)
        self._bridge.waypoint_mode_off.connect(
            self.waypoint_mode_off, Qt.ConnectionType.QueuedConnection)
        self._bridge.adsb_toggled.connect(
            self.adsb_toggled, Qt.ConnectionType.QueuedConnection)
        self._bridge.adsb_center_changed.connect(
            self.adsb_center_changed, Qt.ConnectionType.QueuedConnection)
        self._bridge.tile_cache_limit_changed.connect(
            self.tile_cache_limit_changed, Qt.ConnectionType.QueuedConnection)
        self._bridge.tile_cache_clear_requested.connect(
            self.tile_cache_clear_requested, Qt.ConnectionType.QueuedConnection)
        self._bridge.video_requested.connect(
            self.video_requested, Qt.ConnectionType.QueuedConnection)
        self._bridge.qr_requested.connect(
            self.qr_requested, Qt.ConnectionType.QueuedConnection)
        self._bridge.terrain_follow_requested.connect(
            self.terrain_follow_requested, Qt.ConnectionType.QueuedConnection)
        self._bridge.terrain_cache_limit_changed.connect(
            self.terrain_cache_limit_changed, Qt.ConnectionType.QueuedConnection)
        self._bridge.terrain_cache_clear_requested.connect(
            self.terrain_cache_clear_requested, Qt.ConnectionType.QueuedConnection)

        self._channel = QWebChannel()
        self._channel.registerObject("bridge", self._bridge)
        self.page().setWebChannel(self._channel)

        # The tile proxy's port is only known once it's listening, so it's
        # substituted into the page here rather than hardcoded.
        html = LEAFLET_HTML.replace(
            "%%TILE_PROXY%%", f"http://127.0.0.1:{tile_proxy_port}"
        )
        # The trail is the one thing on the map that grows without bound,
        # and it is the current suspect for the compositor fault - so it
        # can be capped from outside to fly a comparison. Normal runs set
        # nothing and get the full 8000.
        try:
            trail_max = int(os.environ.get("MAVGCS_TRAIL_MAX", "8000"))
        except ValueError:
            trail_max = 8000
        trail_max = max(2, min(trail_max, 100000))
        html = html.replace("%%TRAIL_MAX%%", str(trail_max))
        # Reload in the map's right-click menu built the page again, empty:
        # the mission, home, the trail and the fence were gone from it, all
        # of them still there for the aircraft. The rest of the menu stays.
        self.pageAction(QWebEnginePage.WebAction.Reload).setVisible(False)
        # Held until the page can run them - see _run_js. Connected before
        # setHtml, because the load this starts is the one being waited on.
        self._page_ready = False
        self._pending_js = []
        self.loadFinished.connect(self._on_load_finished)
        self.page().navigationRequested.connect(self._stay_on_the_map)

        # base URL lets the relative CDN references resolve sanely
        self.setHtml(html, QUrl("https://localhost/"))

    @staticmethod
    def _stay_on_the_map(request):
        """No other page in place of the map. A click on "Leaflet" in its
        corner opened that website here, and the aircraft, the mission and
        the fence were gone. The map itself comes from setHtml, as data:."""
        if request.url().scheme() != "data":
            request.reject()

    # A page that never loads is a broken application, not a queue to
    # manage, so this only has to stop an unbounded list. Position arrives
    # at a few hertz and the load takes about a second, so a normal run
    # holds a handful.
    MAX_PENDING_JS = 500

    def _run_js(self, script: str):
        """Run one statement in the page, or hold it until the page exists.

        Everything this class sends the map goes through here, because the
        page is not ready when the application starts pushing to it. The
        window is short - construction to loadFinished - but four calls
        land inside it on a normal launch, and before this they were lost
        with a ReferenceError into a console nobody reads.

        All four self-correct, and the first version of this note said
        otherwise. It claimed the cache readouts were pushed once at
        startup and never again, so that losing that call left them blank
        for the whole session. That is wrong: _tile_stats_timer in main.py
        fires every 2000ms and pushes the cache figures and the centre of
        gravity, and the return-home badge comes with telemetry. The
        author had grepped for the wrong name and believed the answer.

        So the real cost of this was four errors in a console nobody
        reads and up to two seconds of blank readouts at startup.

        It is still worth holding them. A statement that vanishes without
        trace is a bad mechanism however harmless today's losses happen to
        be, and the protection this gives is for the call somebody adds
        next - one not backed by a timer, which would disappear for good
        with nothing on screen to say so.

        Held in order and replayed in order rather than collapsed by
        function name. Collapsing would be a sound optimisation for the
        setters that make up all of this page's API today and a silent
        fault the day somebody adds one that accumulates; replaying a
        dozen redundant statements costs nothing worth having.

        Statements only. The two questions this class asks the page -
        dump_graphics_adapter and dump_draw_state - go straight to it, and
        must: a question wants its answer now, and this runner has no way
        to hand one back. V2.3.2 routed both through here, so both raised
        a TypeError on every call, and main.py's adapter check swallowed
        it. That release never learned which graphics card it was on - so
        it never made the one restart onto the discrete card, and never
        printed the card at all. Asked before the page is up, a question
        simply answers empty and its caller asks again, as in V2.3.1.
        """
        if self._page_ready:
            self.page().runJavaScript(script)
            return
        if len(self._pending_js) >= self.MAX_PENDING_JS:
            del self._pending_js[0]
        self._pending_js.append(script)

    def _on_load_finished(self, ok: bool):
        """The page is up. Send it everything that arrived while it wasn't.

        A failed load leaves the queue alone: there is nothing to run the
        statements in, and dropping them would turn a page that recovers
        on a reload into one that comes back blank.
        """
        if not ok:
            return
        self._page_ready = True
        held, self._pending_js = self._pending_js, []
        for script in held:
            self.page().runJavaScript(script)
        # What shows the page is there only now.
        if MACOS and self.focusProxy() is not None:
            self.focusProxy().installEventFilter(self)

    def eventFilter(self, watched, event):
        """macOS only, see _on_load_finished. Two fingers tapped twice on the
        trackpad enlarged the whole page, to three times its size over the
        compass: the other panels were out of sight, and a pinch over a panel
        does not bring them back. The map itself is zoomed by the pinch."""
        if (event.type() == QEvent.Type.NativeGesture and event.gestureType()
                == Qt.NativeGestureType.SmartZoomNativeGesture):
            return True
        return super().eventFilter(watched, event)

    def update_position(self, lat: float, lon: float, heading: float = 0.0):
        self._run_js(f"updatePosition({lat}, {lon}, {heading});")

    def set_ground_track(self, course_deg: float, groundspeed: float):
        """Course over ground and speed - the direction of travel, which is
        not the heading whenever there is any wind."""
        self._run_js(
            f"setGroundTrack({float(course_deg)}, {float(groundspeed)});"
        )

    def set_nav_target(self, bearing_deg: float, distance_m: float):
        """Where the vehicle's navigation controller is steering."""
        self._run_js(
            f"setNavTarget({float(bearing_deg)}, {float(distance_m)});"
        )

    def set_terrain_follow(self, on: bool, pending: bool = False):
        """Show what TERRAIN_FOLLOW is on the aircraft.

        `on` is the aircraft's own last word, never what was pressed
        here: those part company the moment the parameter window or
        another ground station changes it. `pending` says a write of ours
        is still outstanding.
        """
        self._run_js(
            "setTerrainFollow(%s, %s);"
            % (json.dumps(bool(on)), json.dumps(bool(pending))))

    def set_eta(self, label: str, value: str = ""):
        """Time to the next waypoint, above the balance indicator.

        The label is plain and the value is bold, which is why they
        arrive separately. An empty label hides the box: no waypoint, or
        too slow for the arithmetic to mean anything.
        """
        self._run_js(
            f"setEta({json.dumps(label)}, {json.dumps(value)});")

    def set_return_home(self, state: str, text: str, detail: str = "",
                        battery_pct: str = ""):
        """Whether the pack still has the leg home in it.

        state is 'yes', 'marginal' or 'no'; 'off' when there is not
        enough to say, and 'home' when the aircraft is close enough that
        the question has no meaning. Both of those hide the box.

        Three rows: the verdict, the mAh behind it, and the autopilot's
        own remaining percent - which is shown, not used.
        """
        self._run_js(
            "setReturnHome(%s, %s, %s, %s);"
            % (json.dumps(state), json.dumps(text), json.dumps(detail),
               json.dumps(battery_pct)))

    def set_cog_status(self, state: str, text: str, deflection: float = 0.0):
        """The live balance indicator above the credit line.

        `deflection` runs -1 (fully forward) to +1 (fully aft) and only
        positions the marker; it is not a centre-of-gravity measurement.
        """
        self._run_js(
            f"setCogStatus({json.dumps(state)}, {json.dumps(text)}, "
            f"{float(deflection)});")

    def show_cache_limits(self, map_mb: int, terrain_mb: int):
        """Point the cache dropdowns at what the app has actually applied."""
        self._run_js(
            f"showCacheLimits({int(map_mb)}, {int(terrain_mb)});")

    def set_home(self, lat: float, lon: float):
        """Place (or move) the home marker."""
        self._run_js(f"setHome({float(lat)}, {float(lon)});")

    def clear_home(self):
        self._run_js("clearHome();")

    def set_home_bearing(self, bearing_deg: float):
        """Which way home lies, for the compass arrow. Negative hides it."""
        self._run_js(f"setHomeBearing({float(bearing_deg)});")

    def update_heading(self, heading: float):
        """Where the nose points, from an aircraft with no position yet."""
        self._run_js(f"updateHeading({heading});")

    def set_wind(self, direction_from_deg: float, speed_mps: float):
        """Wind for the compass rose. Direction is where it blows FROM, the
        convention the WIND message and the HUD both use."""
        self._run_js(
            f"setWind({float(direction_from_deg)}, {float(speed_mps)});"
        )

    def forget_wind(self):
        """The wind is not known any more."""
        self._run_js("forgetWind();")

    def set_turn_rate(self, deg_per_s: float):
        self._run_js(f"setTurnRate({float(deg_per_s)});")

    def set_follow(self, follow: bool):
        self._run_js(f"setFollow({'true' if follow else 'false'});")

    def clear_trail(self):
        self._run_js("clearTrail();")

    def show_target(self, lat: float, lon: float):
        """Mark a typed fly-to coordinate, panning to it if it's off screen."""
        self._run_js(f"showTarget({float(lat)}, {float(lon)});")

    def clear_target(self):
        self._run_js("clearTarget();")

    def mark_target_flown(self):
        """The aircraft has been sent to the pin on the map."""
        self._run_js("markTargetFlown();")

    def clear_flown_target(self):
        """It flies to somewhere else now: take that pin away."""
        self._run_js("clearFlownTarget();")

    def set_vehicle_lacks_terrain(self, on: bool):
        """The aircraft says it has no terrain data, or that it has."""
        self._run_js("setVehicleLacksTerrain(%s);" % ("true" if on else "false"))

    def forget_saved_tiles(self):
        """The saved map was cleared: have what is shown from now on saved
        again."""
        self._run_js("forgetSavedTiles();")

    def set_waypoint_mode(self, enabled: bool):
        self._run_js(f"setWaypointMode({'true' if enabled else 'false'});")

    def clear_waypoints(self):
        self._run_js("clearWaypoints();")

    def commit_waypoints(self):
        self._run_js("commitWaypoints();")

    def set_terrain_status(self, text):
        """What the terrain is doing, shown where "no data" used to be."""
        self._run_js(
            "setTerrainStatus(%s);" % json.dumps(text or ""))

    def update_agl_profile(self, elevations: list, behind_m: float,
                           ahead_m: float):
        """The ground along the track. Rare: only when it has changed."""
        self._run_js(
            "setAglProfile(%s, %.1f, %.1f);"
            % (json.dumps(elevations), behind_m, ahead_m))

    def set_agl_altitude(self, amsl: float, slope: float = 0.0,
                         history=None, moved_m: float = 0.0):
        """Where the aircraft is, where it is going, and where it has been.

        `slope` is metres of height gained per metre travelled along the
        track, so the panel can draw where the aircraft will be rather
        than only where it is. `history` is [[metres astern, altitude
        AMSL], ...] oldest first - the climb and descent actually flown,
        which is what the line behind is drawn through. `moved_m` is how
        far along it the aircraft has flown since the ground was read.
        """
        self._run_js(
            "setAglAltitude(%.2f, %.6f, %s, %.1f);"
            % (amsl, slope, json.dumps(history or []), moved_m))

    def clear_agl_profile(self):
        self._run_js("clearAglProfile();")

    def update_terrain_fan(self, elevations: list, range_m: float, ang_cells: int, rad_cells: int):
        """Push a freshly-sampled terrain fan (see TerrainRadarWorker) - rare,
        only called when position/heading/range moved enough to matter."""
        elev_json = json.dumps(elevations)
        self._run_js(
            f"setTerrainFan({elev_json}, {range_m}, {ang_cells}, {rad_cells});"
        )

    def update_terrain_reference(self, alt_msl: float, ground_speed: float, climb_mps: float):
        """Push current altitude/speed/climb for the terrain radar's live
        (no new sampling) colour recompute - called on every telemetry tick."""
        self._run_js(f"setTerrainRef({alt_msl}, {ground_speed}, {climb_mps});")

    def note_mission_sending(self, waypoints, default_alt):
        """The altitudes just sent, for when the vehicle accepts them."""
        self._run_js("noteMissionSending(%s);" % json.dumps(
            [[w["id"], float(default_alt if w["alt"] is None else w["alt"]),
              w.get("cmd", "WAYPOINT"), [w["lat"], w["lon"]]]
             for w in waypoints]))

    def set_waypoint_kind(self, wp_id, cmd, alt):
        """A waypoint's type and altitude, changed here and not on the map."""
        self._run_js("setWaypointKind(%d, %s, %s);"
                     % (int(wp_id), json.dumps(str(cmd)), float(alt)))

    def mark_mission_unsent(self):
        """A Start Mission failed, and the points stay on the map as sent."""
        self._run_js("markMissionUnsent();")

    def uncommit_waypoints(self, waypoints, old_is_aboard=False):
        """A Start Mission failed: the points are only drawn again. The
        mission before them is back as well if the aircraft still has it."""
        self._run_js("uncommitWaypoints(%s, %s);" % (json.dumps(
            [[w["id"], w["alt"], w.get("cmd", "WAYPOINT"), w.get("frame")]
             for w in waypoints]), "true" if old_is_aboard else "false"))

    def mark_mission_sent(self):
        """The vehicle has accepted the mission: edited altitudes are live."""
        self._run_js("markMissionSent();")

    def set_fence_accepted(self, points):
        """The aircraft has taken this fence: draw it as real, not drawn."""
        self._run_js(
            "setFenceAccepted(%s);"
            % json.dumps([[float(a), float(b)] for a, b in points]))

    def revert_home(self):
        """Put the home marker back where the vehicle last said it was."""
        self._run_js("revertHome();")

    # WebGL is the only thing that will name the adapter Chromium
    # actually got. The Windows preference records what was asked for,
    # and Chromium's own --gpu-* switches likewise report the request
    # rather than the result - neither settles which card a run used.
    _ADAPTER_PROBE = """
    (function () {
      try {
        var c = document.createElement('canvas');
        var gl = c.getContext('webgl') || c.getContext('experimental-webgl');
        if (!gl) { return ''; }
        var dbg = gl.getExtension('WEBGL_debug_renderer_info');
        if (!dbg) { return gl.getParameter(gl.RENDERER) || ''; }
        return gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) || '';
      } catch (e) { return ''; }
    })()
    """

    # The two questions. Straight to the page, never through _run_js,
    # which cannot return an answer - see the note there.
    def dump_graphics_adapter(self, callback):
        """Which GPU the map is drawing on. Empty until the page is up."""
        self.page().runJavaScript(self._ADAPTER_PROBE, callback)

    def dump_draw_state(self, callback):
        """Ask the page what it is currently drawing (watcher only)."""
        self.page().runJavaScript("JSON.stringify(mavgcsDrawState());",
                                  callback)

    def set_terrain_upload_state(self, state, text=""):
        """What the Terrain Upload control shows: "idle", "drawing" or
        "uploading", with a line saying how far it has got."""
        self._run_js("setTerrainUploadState(%s, %s);"
                     % (json.dumps(str(state)), json.dumps(str(text))))

    def show_read_mission(self, waypoints):
        """The mission read from the aircraft, in place of the sent one."""
        self._run_js("showReadMission(%s);" % json.dumps(
            [[w["id"], w["seq"], w["lat"], w["lon"], w["alt"], w["cmd"],
              w["frame"], w["read"]["known"]] for w in waypoints]))

    def show_read_fence(self, zones):
        """The fence read from the aircraft, in place of the sent one."""
        self._run_js("showReadFence(%s);" % json.dumps(zones))

    def take_fence_off(self):
        """No fence on the map any more, but for one being drawn."""
        self._run_js("takeFenceOff();")

    def set_read_fence_state(self, state):
        """on, off, ignored, reported, waiting or unknown."""
        self._run_js("setReadFenceState(%s);" % json.dumps(state))

    def set_fence_failed(self, reason, wiped=False, unsure=False):
        """The upload did not get there - say so on the shape itself."""
        self._run_js("setFenceFailed(%s, %s, %s);" % (
            json.dumps(str(reason)), json.dumps(bool(wiped)),
            json.dumps(bool(unsure))))

    def set_active_waypoint(self, wp_id):
        """Mark the leg being flown. -1 clears it."""
        self._run_js("setActiveWaypoint(%d);" % int(wp_id))

    def set_waypoint_act_ready(self, on):
        """Whether ACT, in a waypoint's popup, can do anything now."""
        self._run_js("setWaypointActReady(%s);" % ("true" if on else "false"))

    def set_fence_armed(self, on):
        """Draw the fence as armed only once the aircraft has said so."""
        self._run_js("setFenceArmed(%s);"
                                  % ("true" if on else "false"))

    def set_fence_violations(self, outside_ids, legs):
        """Waypoints outside the fence, and legs that leave it.

        Empty lists clear both, which is also what arrives when there is
        no fence - so a warning never outlives the boundary that caused
        it.
        """
        self._run_js(
            "setFenceViolations(%s, %s);"
            % (json.dumps([int(i) for i in outside_ids]),
               json.dumps([[int(a), int(b)] for a, b in legs])))

    def set_leg_clearances(self, legs):
        """Worst ground clearance along each leg, as [(from, to, metres)].

        Legs that pass through the ground get a red line drawn over the
        mission route. An empty list clears them, which is also what
        arrives when nothing is known.
        """
        data = [[int(a), int(b), round(float(m), 1)] for a, b, m, *_ in legs]
        self._run_js("setLegClearances(%s);" % json.dumps(data))

    def set_waypoint_clearances(self, pairs):
        """Ground clearance per waypoint, as [(id, metres)].

        Only the points the terrain is actually known under appear. Any
        left out have their figure and their warning cleared, so neither
        a number nor a red marker outlives the reason for it.
        """
        data = [[int(i), round(float(m), 1)] for i, m in pairs]
        self._run_js(
            "setWaypointClearances(%s);" % json.dumps(data))

    def set_waypoint_default_alt(self, alt: float):
        """So a waypoint with no altitude of its own shows what it will fly."""
        self._run_js(f"setWaypointDefaultAlt({float(alt)});")

    def set_waypoint_frame(self, frame: str):
        """What the batch being sent measures its altitudes from.

        json.dumps rather than an f-string quote: this crosses into
        JavaScript source, and the one thing that must not be possible is
        a value that closes the string and continues as code.
        """
        self._run_js(
            "setWaypointFrame(%s);" % json.dumps(str(frame)))

    def update_adsb_contacts(self, contacts: list):
        """Push a freshly-fetched ADS-B contact list (see AdsbWorker) for the
        map to render as markers - replaces whatever was shown before."""
        self._run_js(f"renderAdsbContacts({json.dumps(contacts)});")

    def update_tile_cache_stats(self, tiles: int, used_bytes: int, limit_bytes: int):
        """Refresh the map-cache readout (bar and figures)."""
        self._run_js(
            f"setTileCacheStats({tiles}, {used_bytes}, {limit_bytes});"
        )

    def update_terrain_cache_stats(self, tiles: int, used_bytes: int, limit_bytes: int):
        """Refresh the terrain-cache readout (bar and figures)."""
        self._run_js(
            f"setTerrainCacheStats({tiles}, {used_bytes}, {limit_bytes});"
        )

