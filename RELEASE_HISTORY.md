# Release history

Every version this project has tagged, and the commit it was cut from.

Kept as a file because the Releases page only ever shows the current
version, so it is no record of what came before. Every tag from V1.10.0
on is on GitHub and every commit is in main's history; this is what says
which commit belongs to which version, and which versions were cut more
than once.

The V1.x tags were missing from GitHub for a while, removed along with
their releases, and were restored on 2026-09-11 from a local clone that
still had them. Should any go missing again:

    git tag -a V1.15.0 -m 'MavGCS V1.15.0' <commit>
    git push origin refs/tags/V1.15.0

A version marked `(re-cut)` was rebuilt and republished under the same
number; its row names the commit the published build came from, not the
one first tagged.

| Version | Commit | Date | Cut from |
| --- | --- | --- | --- |
| V1.10.0 | `920433bce2` | 2026-08-28 | MavGCS V1.10.0: vehicle state indicator + Messages logo watermark |
| V1.11.0 | `c1d5db631d` | 2026-08-28 | MavGCS V1.11.0: ADS-B traffic, Change Loiter Radius, maximized window |
| V1.12.0 | `d2813fca97` | 2026-08-29 | Open the map at a fixed home view on ESRI World Imagery |
| V1.13.0 | `009984657c` | 2026-08-30 | Place the 3D camera from terrain height, not sea level |
| V1.14.0 | `4fc7affc49` | 2026-09-01 | Only follow the message log when already at its tail |
| V1.14.1 | `33d6936a3f` | 2026-09-01 | V1.14.1 |
| V1.15.0 | `b6210e67c5` | 2026-09-01 | Play the 3D view back smoothly on a slow telemetry link |
| V1.16.0 | `fc8421b530` | 2026-09-02 | Update CHANGELOG.md |
| V1.17.0 | `9d549a61e4` | 2026-09-02 | Update CHANGELOG.md |
| V1.17.1 | `3fe3f2aa1c` | 2026-09-02 | Mark home on the map |
| V1.17.2 | `eae31f4ade` | 2026-09-02 | Export the flown track as a KMZ for Google Earth |
| V1.17.3 | `72a58fb31b` | 2026-09-02 | Offer the flight track as KMZ, KML or GPX |
| V1.17.4 | `9d203915ab` | 2026-09-02 | Let a drag take the map back from Follow UAV |
| V1.17.5 | `82388c8f5d` | 2026-09-03 | Release V1.17.5 |
| V1.17.6 | `d78059d84d` | 2026-09-03 | Stop the throttle caption reaching the frame on any display |
| V1.18.0 | `11c696152a` | 2026-09-04 | Darken the wind arrow away from the wind speed text |
| V1.18.1 | `02f5a73063` | 2026-09-05 | Release V1.18.1 |
| V1.18.2 | `8a9c3f6105` | 2026-09-05 | Release V1.18.2 |
| V1.19.0 | `f9d7d64395` | 2026-09-05 | Check the legs between waypoints, not only the waypoints |
| V2.0.0 | `81af4b13d9` | 2026-09-05 | Record V2.0.0 in the release history |
| V2.0.1 | `9248c6fc62` | 2026-09-05 | Record V2.0.1 in the release history |
| V2.0.2 | `adc6540162` | 2026-09-05 | Record V2.0.2 in the release history |
| V2.0.3 | `16ae8a36ca` | 2026-09-07 | Rebuilt: parameter window, and the WebEngine compositor crash fix |
| V2.0.4 | `aa0ad83d24` | 2026-09-07 | Record V2.0.4 in the release history |
| V2.0.5 | `6a05d78ee7` | 2026-09-07 | Record V2.0.5 in the release history |
| V2.0.6 | `7b405833a0` | 2026-09-07 | Dark zoom and basemap controls (re-cut) |
| V2.0.7 | `aa1a49d471` | 2026-09-07 | Release V2.0.7 |
| V2.0.8 | `4620638120` | 2026-09-07 | Follow UAV centring (re-cut) |
| V2.0.9 | `d533c71ca8` | 2026-09-09 | Discrete card by default, chosen in Telemetry Rates (re-cut) |
| V2.1.0 | `cebd4155bd` | 2026-09-10 | Live video: a camera, a capture card or an RTSP stream (re-cut) |
| V2.1.1 | `39baaa0593` | 2026-09-11 | Nothing is read from or written to a flying aircraft (re-cut) |
| V2.1.2 | `b71602aac4` | 2026-09-11 | Parameters read over MAVLink FTP, and an honest loss figure (re-cut) |
| V2.1.3 | `d088791c4e` | 2026-09-13 | Release V2.1.3 (re-cut) |
| V2.1.4 | `8801b79dbf` | 2026-09-14 | Release V2.1.4 (re-cut) |
| V2.1.5 | `ebb12706ee` | 2026-09-17 | Position QR code, and terrain read to the tile edge |
| V2.1.6 | `6233881493` | 2026-09-17 | Terrain Follow button, following the aircraft's own parameter |
| V2.1.7 | `ea1dadeb72` | 2026-09-17 | Live AGL profile: the ground along the track, and the path flown |
| V2.2.0 | `c3b13159df` | 2026-09-18 | macOS build added, and the Windows release held unchanged |
| V2.2.1 | `6c09e8b6fc` | 2026-09-18 | Find button, and terrain that says it is downloading |
| V2.2.2 | `d7e21e247a` | 2026-09-18 | A network-camera timeout that was chosen rather than inherited |
| V2.2.3 | `abbf393d26` | 2026-09-18 | Mission altitude frames: relative to home, above sea level, or above the terrain |
| V2.2.4 | `2224873dcc` | 2026-09-19 | The macOS window sized to the screen it is shown on |
| V2.2.5 | `b4cc9befe8` | 2026-09-19 | A mission that ends in a loiter instead of coming home |
| V2.3.0 | `1e7132096d` | 2026-09-19 | Vertical speed indicator, and a frozen check that can see the HUD |
| V2.3.1 | `f554e636c6` | 2026-09-19 | Efficiency in the flight summary, in mAh per km |
| V2.3.2 | `e0719e10a6` | 2026-09-28 | Nothing sent to the map can be lost, and both platforms have a layout gate (re-cut) |
| V2.3.3 | `427d6ca068` | 2026-09-28 | The first launch moves onto the discrete graphics card again |
| V2.4.0 | `4535f177ef` | 2026-10-07 | Link switching: several links to one aircraft, the best one used by itself |
| V2.4.1 | `afc2cf0c18` | 2026-10-10 | Draft waypoints in yellow, and a drawn mission no longer joined to the one in the air |
| V2.4.2 | `5084227bdb` | 2026-10-12 | A mode button's repeat never fights the pilot's switch or a failsafe |
| V2.5.0 | `60acee5a7c` | 2026-10-12 | Terrain Upload: an area's terrain onto the aircraft, over USB only |
| V2.5.1 | `1a05547795` | 2026-10-13 | Review fixes: Terrain Upload's simulator rule, degree-line squares and thin strips, the card's pauses, no SD card said at once; the waypoint box unticks |
| V2.5.2 | `d26752f7c9` | 2026-10-13 | Attitude and GPS position rates: 4 Hz offered, and a fresh install starts at 4 Hz attitude, 2 Hz position |
| V2.5.3 | `5dd508a570` | 2026-10-13 | Terrain Upload sends each part once, again only if still missing 2 s later: no more flooding a flight controller's USB |
| V2.5.4 | `3d044c5877` | 2026-10-13 | Terrain over open sea as 0 m, and from the 90 m map where Copernicus withholds its 30 m one (Kars, Igdir, Cildir) |
| V2.5.5 | `5548d7e3b0` | 2026-12-26 | 17 bugs from the full review of V2.5.4: missions, fence, battery, traffic, updater; a comma is a decimal point in every number box. Windows only |
| V2.5.6 | `520dd021b0` | 2026-12-27 | The rest of the full review of V2.5.4, RTL winning over a Start Mission still on its way, and four faults from the final check against V2.5.4. Both platforms |
| V2.6.0 | `9d57cd526b` | 2026-12-27 | Active WP: ACT in a waypoint's popup flies to that waypoint now, in AUTO only. Both platforms |
| V2.6.1 | `5df81b7d16` | 2026-12-28 | 16 faults found by flying V2.6.0 as a ground crew, 14 things the pilot is now told, and seven corrections from the last check. Both platforms |
| V2.7.0 | `d3ae7e4bbd` | 2026-12-28 | Read button: mission and geofence from the aircraft onto the map. Geofence Clear is a click (off, points stay) or a hold (points deleted), Start Mission, Update and Clear send no mode while disarmed, and 28 faults found by three checks. Both platforms |
| V2.7.1 | `eead670e76` | 2026-12-28 | Geofence Done, with nothing new drawn, switches the stored fence on again after a click on Clear: the one aboard is read first, and goes on only if it is the one on the map. Both platforms |
| V2.7.2 | `0fc922464e` | 2026-12-29 | A drawn geofence that a transmitter switch or another ground station switches off is shown as off, not as being sent, and Done switches it on again. Both platforms |
| V2.8.0 | `73d01093b2` | 2026-12-29 | Waypoint dragging: held, moved, sent with Update, and the aircraft turns to the new place if it is flying to that one. Lost upload messages are sent again, RTL pressed after another order is repeated until heard, and the faults of two checks. Both platforms |
| V3.0.0 | `505d40e355` | 2027-01-02 | AI Helper: watches the link, explains what happened, Ready to fly check, battery, weather and link by distance, and Claude online only when switched on; it never sends a flight command. Always dark. Nothing is sent before an aircraft was heard, home is right after a lost answer, and the faults of the big tests on both computers. Both platforms |
