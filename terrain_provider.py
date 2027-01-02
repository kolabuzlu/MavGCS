# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Derin Hakan Karakurt
#
# Portions derived from Kite Ground Control, Copyright (C) 2026 Marc Hoffmann
# (b14ckyy), https://github.com/b14ckyy/Kite-GC - the terrain radar, ported
# to Python and modified, 2026-08/09.

"""
Forward-looking terrain radar - background elevation lookups against the
free Copernicus GLO-30 DEM (public AWS Open Data bucket, no API key or
account needed - the same data source and tile format KiteGCS's own
terrain radar uses under the hood, confirmed by cross-checking a real tile
against a vehicle's own TERRAIN_REPORT reading: the two agreed to ~1m).

TerrainProvider does the actual tile fetch/decode/sample work and is Qt-
agnostic. TerrainRadarWorker wraps it in a QThread that watches telemetry
and (re)samples a forward "fan" of points ahead of the aircraft whenever
position/heading/range have moved enough to matter (ported from KiteGCS's
own re-sample-only-on-meaningful-change logic) - tile downloads take real
time (a few seconds each), so this must never run on the GUI thread.
"""

import io
import math
import os
import time
import threading
import urllib.request
import urllib.error
from collections import OrderedDict
from pathlib import Path

import numpy as np
import tifffile

from PySide6.QtCore import QThread, Signal

import copernicus_cells
from app_paths import data_dir

BASE_URL = "https://copernicus-dem-30m.s3.amazonaws.com"
# The same ground at 90 m (GLO-90), for the cells whose 30 m tiles the
# Copernicus programme withholds - Kars, Igdir and Cildir among them (see
# copernicus_cells). Tiles of about 5 MB, named _COG_30_ for their three
# arcseconds.
BASE_URL_90 = "https://copernicus-dem-90m.s3.amazonaws.com"
# Not next to the code: in a packaged build that's inside the unpacked
# bundle, which is replaced wholesale on upgrade (and may not be writable).
# See app_paths.data_dir().
CACHE_DIR = data_dir() / "terrain_cache"
MAX_CACHED_TILES = 4  # each decoded tile is ~50MB (3600x3600 float32)

EARTH_R = 6371000.0

# Terrain tiles are ~40MB each, so this cache grows far faster per tile than
# the map's. It used to be unbounded; a limit keeps it in check while still
# defaulting to caching, since a terrain radar that re-downloads 40MB for
# every fix would be unusable. 0 means "No Cache": use what's already saved,
# save nothing new.
_DEFAULT_CACHE_LIMIT = 2 * 1024 ** 3   # 2 GB
_cache_lock = threading.Lock()
_cache_limit_bytes = _DEFAULT_CACHE_LIMIT


def cache_limit_bytes() -> int:
    with _cache_lock:
        return _cache_limit_bytes


def set_cache_limit(limit_bytes: int):
    global _cache_limit_bytes
    with _cache_lock:
        _cache_limit_bytes = max(0, int(limit_bytes))
    if cache_limit_bytes() > 0:
        enforce_cache_limit()


def cache_stats():
    """(tile count, bytes on disk). Cheap to scan directly - even a large
    terrain cache is only tens of files, unlike the map's thousands."""
    count = size = 0
    if CACHE_DIR.exists():
        for p in CACHE_DIR.glob("*.tif"):
            try:
                size += p.stat().st_size
                count += 1
            except OSError:
                pass
    return count, size


def clear_cache():
    """Delete every cached elevation tile."""
    if not CACHE_DIR.exists():
        return
    for p in CACHE_DIR.glob("*.tif"):
        try:
            p.unlink()
        except OSError:
            pass


def enforce_cache_limit():
    """Trim back under the limit, oldest tile first (to 90%, so a cache
    sitting on the boundary doesn't re-scan after every single tile)."""
    limit = cache_limit_bytes()
    if limit <= 0:
        return
    entries = []
    try:
        for p in CACHE_DIR.glob("*.tif"):
            try:
                st = p.stat()
                entries.append((st.st_mtime, st.st_size, p))
            except OSError:
                pass
    except OSError:
        return
    total = sum(e[1] for e in entries)
    if total <= limit:
        return
    entries.sort()  # oldest first
    target = int(limit * 0.9)
    for _, size, path in entries:
        if total <= target:
            break
        try:
            path.unlink()
            total -= size
        except OSError:
            pass


def tile_name(lat: float, lon: float) -> str:
    """Copernicus GLO-30 tile name for the 1-degree cell containing lat/lon,
    e.g. (37.98, 41.84) -> 'Copernicus_DSM_COG_10_N37_00_E041_00_DEM'."""
    lat_i = math.floor(lat)
    lon_i = math.floor(lon)
    ns = "N" if lat_i >= 0 else "S"
    ew = "E" if lon_i >= 0 else "W"
    return f"Copernicus_DSM_COG_10_{ns}{abs(lat_i):02d}_00_{ew}{abs(lon_i):03d}_00_DEM"


def dest_point(lat, lon, bearing_deg, dist_m):
    """Great-circle destination point given a start, bearing, and distance."""
    ang_dist = dist_m / EARTH_R
    brng = math.radians(bearing_deg)
    lat1 = math.radians(lat)
    lon1 = math.radians(lon)
    lat2 = math.asin(
        math.sin(lat1) * math.cos(ang_dist) + math.cos(lat1) * math.sin(ang_dist) * math.cos(brng)
    )
    lon2 = lon1 + math.atan2(
        math.sin(brng) * math.sin(ang_dist) * math.cos(lat1),
        math.cos(ang_dist) - math.sin(lat1) * math.sin(lat2),
    )
    return math.degrees(lat2), math.degrees(lon2)


# A tile's own whole latitude comes out at row `height` give or take the
# last bits of a division; this much past it is still that line - a
# millionth of a sample, micrometres of ground - and nothing further south.
_EDGE_SLACK = 1e-6


class _TileData:
    """A decoded DEM tile: elevation grid + geographic transform, and
    which set it came from: "30 m", or "90 m" where the 30 m tile is
    withheld."""

    __slots__ = ("grid", "height", "width", "origin_lat", "origin_lon",
                 "px_lat", "px_lon", "source")

    def __init__(self, grid, origin_lat, origin_lon, px_lat, px_lon,
                 source="30 m"):
        self.grid = grid
        self.height, self.width = grid.shape
        self.origin_lat = origin_lat
        self.origin_lon = origin_lon
        self.px_lat = px_lat
        self.px_lon = px_lon
        self.source = source

    def sample(self, lat, lon):
        """Bilinear sample at lat/lon, or None if outside this tile.

        The bound is the tile's extent, not its last sample, and those are
        not the same thing. These tiles are PixelIsPoint: the tiepoint is
        the centre of pixel (0, 0), so a 3600-wide one-degree tile has its
        last sample at origin + 3599/3600 - a third of an arcsecond short
        of the next tile's first sample, with nothing in between.

        Bounding on `width - 1` therefore refused the last arcsecond of
        every tile, and the neighbour refused it too for being below its
        own origin: a 24 m strip along every edge answered "no elevation"
        with perfectly good ground on both sides of it. Tiles are chosen
        by the floor of the coordinate, so each owns a whole degree, and
        that is what decides whether a point is inside.

        Inside that last arcsecond both indices clamp to the edge sample,
        which is nearest-neighbour over at most one arcsecond rather than
        an interpolation towards a tile that is not loaded. Well inside
        the error the DEM already carries, and the alternative is a hole.

        In latitude the degree a tile owns ends on its SOUTH line, which
        is the far end of that last arcsecond rather than past it: rows
        run south from the north edge, so the degree's own whole latitude
        is row `height` exactly - and it is the first row of every square
        an aircraft files at the bottom of a degree. Refusing it there
        refused all of those squares (found 2026-10-13).
        """
        col = (lon - self.origin_lon) / self.px_lon
        row = (self.origin_lat - lat) / self.px_lat
        if (col < 0 or row < 0 or col >= self.width
                or row > self.height + _EDGE_SLACK):
            return None
        c0 = min(int(col), self.width - 1)
        r0 = min(int(row), self.height - 1)
        c1, r1 = min(c0 + 1, self.width - 1), min(r0 + 1, self.height - 1)
        fc, fr = col - c0, row - r0
        top = self.grid[r0, c0] * (1 - fc) + self.grid[r0, c1] * fc
        bot = self.grid[r1, c0] * (1 - fc) + self.grid[r1, c1] * fc
        return float(top * (1 - fr) + bot * fr)

    def sample_many(self, lats, lons):
        """sample() for whole arrays at once: NaN where a point is outside.

        The same bounds, the same clamping inside the last arcsecond and
        the same interpolation, so a height read this way is the height
        sample() gives for that point - the terrain upload puts on the
        aircraft exactly the ground the map's own checks are drawn from.
        It reads a thousand points per square, which one call at a time
        in Python would make the slowest part of the whole upload.
        """
        lats = np.asarray(lats, dtype=np.float64)
        lons = np.asarray(lons, dtype=np.float64)
        col = (lons - self.origin_lon) / self.px_lon
        row = (self.origin_lat - lats) / self.px_lat
        inside = ((col >= 0) & (row >= 0)
                  & (col < self.width) & (row <= self.height + _EDGE_SLACK))
        col = np.where(inside, col, 0.0)
        row = np.where(inside, row, 0.0)
        c0 = np.minimum(col.astype(np.int64), self.width - 1)
        r0 = np.minimum(row.astype(np.int64), self.height - 1)
        c1 = np.minimum(c0 + 1, self.width - 1)
        r1 = np.minimum(r0 + 1, self.height - 1)
        fc, fr = col - c0, row - r0
        g = self.grid
        top = g[r0, c0] * (1 - fc) + g[r0, c1] * fc
        bot = g[r1, c0] * (1 - fc) + g[r1, c1] * fc
        return np.where(inside, top * (1 - fr) + bot * fr, np.nan)


def _decode_tile(raw: bytes) -> _TileData:
    """Decode a Copernicus GLO-30 GeoTIFF tile into a _TileData."""
    # Closed by hand: tifffile's objects refer to one another, so they live
    # until Python's occasional full sweep - and through the buffer they
    # held the whole file, 47 MB of it per tile decoded, all that while.
    # Measured 2026-10-12: 46.7 MB still held after the tile was dropped,
    # 0.0 with the buffer closed.
    buf = io.BytesIO(raw)
    try:
        with tifffile.TiffFile(buf) as tif:
            page = tif.pages[0]
            grid = page.asarray().astype(np.float32)
            tags = page.tags
            scale = tags[33550].value  # ModelPixelScaleTag: (scaleX, scaleY, scaleZ)
            tie = tags[33922].value    # ModelTiepointTag: (i, j, k, x, y, z)
    finally:
        buf.close()
    px_lon, px_lat = abs(scale[0]), abs(scale[1])
    origin_lon = tie[3] - tie[0] * px_lon
    origin_lat = tie[4] + tie[1] * px_lat
    return _TileData(grid, origin_lat, origin_lon, px_lat, px_lon)


class _SeaTile:
    """Open sea: a cell neither Copernicus set has a tile for, where
    Copernicus says to take the height as 0 m. Its coastal tiles say the
    same of the sea inside them: 59% of the Istanbul tile is exactly 0 m
    (checked 2026-10-13). Which cells these are comes from the built-in
    list (copernicus_cells), never from the tile store's answer."""

    source = "sea"

    def sample(self, lat, lon):
        return 0.0

    def sample_many(self, lats, lons):
        return np.zeros(np.shape(lats), dtype=np.float64)


_SEA = _SeaTile()


def _cell(lat, lon):
    """The whole degrees of the cell holding lat/lon - the tile's, as
    tile_name() picks it."""
    return math.floor(lat), math.floor(lon)


# How long to leave a tile alone after a fetch that failed for a reason
# that might not last. Long enough that sampling a leg does not retry it
# hundreds of times, short enough that the ground appears soon after the
# network comes back.
TILE_RETRY_S = 15.0


class TerrainProvider:
    """
    Elevation lookups against Copernicus GLO-30 (EGM2008 geoid, ~= MSL - the
    same reference GPS altitude uses, so no geoid conversion is needed to
    compare against a vehicle's AMSL altitude). Tiles are ~40MB 1x1-degree
    GeoTIFFs, disk-cached under CACHE_DIR and kept as decoded numpy arrays
    in a small in-memory LRU (a handful of tiles is already tens of MB).

    Where the 30 m tile is withheld, the 90 m one (GLO-90) answers for the
    same ground; over open sea, 0 m (see copernicus_cells, 2026-10-13).

    Not thread-safe for concurrent callers - used exclusively from
    TerrainRadarWorker's own background thread.
    """

    def __init__(self, on_status=None):
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            # Not a reason not to start. What is loaded is then used from
            # memory and not kept, as when a tile cannot be written.
            print("Terrain cannot be kept on the disk: %a" % str(e),
                  flush=True)
        self._tiles = OrderedDict()  # key -> _TileData, most-recently-used last
        # Two different things that used to share one set. Land the store
        # says it has no tile for, in either set, will not grow one, and
        # remembering that is free. A tile we merely failed to fetch says
        # nothing about whether it exists, and remembering that one
        # permanently is how a single timeout used to remove that ground
        # for the rest of the session. (Open sea is neither: it is known
        # without asking - see copernicus_cells.)
        self._absent = set()        # no such tile, ever
        self._failed = {}           # key -> when it is worth trying again
        # key -> (bytes so far, bytes expected). Read from the GUI thread
        # while a worker thread writes it, hence the lock.
        self._fetching = {}
        self._lock = threading.Lock()
        # Called with a line of text, or None when there is nothing to
        # say. Set by the worker so a download can report itself while
        # it happens - polling cannot, because the thread that would do
        # the polling is the one blocked inside the download.
        self._on_status = on_status
        self._last_status = None
        self._last_status_at = 0.0

    def _load_tile(self, key: str, cell):
        if key in self._tiles:
            self._tiles.move_to_end(key)
            return self._tiles[key]
        kind = copernicus_cells.kind(*cell)
        if kind == "sea":
            # Known from the list, not asked for: nothing the store or the
            # network answers can make land read as sea.
            return _SEA
        if key in self._absent:
            return None
        retry_at = self._failed.get(key)
        if retry_at is not None:
            if time.monotonic() < retry_at:
                # Still cooling off. Returning now matters: a leg is
                # sampled hundreds of times, and without this every one
                # of them would sit through its own network timeout.
                return None
            del self._failed[key]

        # The 30 m tile where the 30 m set has the cell, and the 90 m one
        # where it withholds it - or should the 30 m store ever have no
        # tile for a cell its own list names. A fetch that failed says
        # nothing either way, so it goes no further than that.
        sources = [("90 m", key.replace("_COG_10_", "_COG_30_", 1),
                    BASE_URL_90)]
        if kind == "30 m":
            sources.insert(0, ("30 m", key, BASE_URL))
        for source, name, base in sources:
            tile, outcome = self._fetch(name, base)
            if tile is not None:
                tile.source = source
                self._tiles[key] = tile
                while len(self._tiles) > MAX_CACHED_TILES:
                    self._tiles.popitem(last=False)
                return tile
            if outcome == "failed":
                self._failed[key] = time.monotonic() + TILE_RETRY_S
                # _fetch has already said the download is over, but it could
                # not say how: this is where it becomes a failure.
                self._notify(force=True)
                return None
        # Land, by the list, that the store has no tile for in either set:
        # no data - never sea.
        self._absent.add(key)
        return None

    def _fetch(self, name, base):
        """(the decoded tile, "ok"); (None, "absent") where the store says
        it has no such tile; (None, "failed") for anything that might not
        last. From the disk cache when it is there."""
        path = CACHE_DIR / f"{name}.tif"
        raw = None
        if path.exists():
            try:
                raw = path.read_bytes()
            except OSError:
                raw = None
        if raw is None:
            url = f"{base}/{name}/{name}.tif"
            try:
                with urllib.request.urlopen(url, timeout=15) as resp:
                    # Read in chunks rather than in one call, so the
                    # download can say how far along it is. A tile is up
                    # to 41MB and can take minutes on a slow link; with
                    # one blocking read there is nothing to report and
                    # the app looks broken for the whole of it.
                    total = 0
                    try:
                        total = int(resp.headers.get("Content-Length") or 0)
                    except (TypeError, ValueError):
                        total = 0
                    chunks, got = [], 0
                    with self._lock:
                        self._fetching[name] = (0, total)
                    self._notify(force=True)
                    while True:
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        got += len(chunk)
                        with self._lock:
                            self._fetching[name] = (got, total)
                        self._notify()
                    raw = b"".join(chunks)
                if cache_limit_bytes() > 0:
                    # Write via a temporary file and rename: a tile is ~40MB,
                    # so a stop (or a crash) part-way through a direct write
                    # would leave a truncated file that then fails to decode
                    # forever.
                    #
                    # The temporary name is this writer's own. The terrain
                    # upload reads tiles on a thread of its own, with a
                    # provider of its own, while the radar reads them on
                    # its thread - and both can fetch the same tile at the
                    # same moment, the one the aircraft is sitting in. One
                    # shared ".part" would then be written by two at once
                    # and could be renamed into the cache half-finished.
                    tmp = path.with_suffix(".%d.%d.part" % (
                        os.getpid(), threading.get_ident()))
                    try:
                        tmp.write_bytes(raw)
                        os.replace(tmp, path)
                    except OSError:
                        # Not cached, but downloaded: the tile is good in
                        # memory, so use it rather than throw it away.
                        try:
                            tmp.unlink(missing_ok=True)
                        except OSError:
                            pass
                    enforce_cache_limit()
            except urllib.error.HTTPError as exc:
                # 404 or 403 from the tile store means there is no such
                # tile. That will not change; anything else might.
                return None, ("absent" if exc.code in (403, 404)
                              else "failed")
            except (urllib.error.URLError, OSError):
                # A timeout or a dropped connection. Try again shortly
                # rather than writing this ground off for good.
                return None, "failed"
            finally:
                with self._lock:
                    self._fetching.pop(name, None)
                self._notify(force=True)

        try:
            tile = _decode_tile(raw)
        except Exception:
            # Corrupt bytes. If they came off the disk, drop the file so
            # the next attempt fetches it again instead of re-reading the
            # same broken bytes for ever.
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return None, "failed"
        return tile, "ok"

    def _notify(self, force=False):
        """Tell whoever is listening what the terrain is doing.

        Throttled: a 41MB tile arrives in 164 chunks and the text only
        changes by a percent or so between them, so this is a few
        updates a second rather than a few hundred. force is for the
        edges - the first chunk and the last - which matter more than
        the ones between.
        """
        if self._on_status is None:
            return
        now = time.monotonic()
        if not force and now - self._last_status_at < 0.25:
            return
        state = self.fetch_state()
        if state == self._last_status and not force:
            return
        self._last_status = state
        self._last_status_at = now
        try:
            self._on_status(state)
        except Exception:
            pass

    def fetch_state(self):
        """What to tell the user about terrain right now, or None.

        None means there is nothing to say: either the ground is drawn
        or there is genuinely none for here. Anything else is a line of
        text for the radar to show in place of "no data", which is what
        it said for the whole of a 41MB download and which reads as a
        broken program rather than a busy one.
        """
        with self._lock:
            live = list(self._fetching.values())
        if live:
            got = sum(g for g, _t in live)
            total = sum(t for _g, t in live)
            if total > 0:
                return "Downloading terrain  %d%%  (%.0f of %.0f MB)" % (
                    100 * got // total, got / 1e6, total / 1e6)
            return "Downloading terrain  (%.0f MB)" % (got / 1e6)
        if self._failed:
            return "Terrain download failed - retrying"
        return None

    def retry_pending(self):
        """True while some tile failed in a way that might yet succeed.

        This is the difference between "there is no ground data here"
        and "we could not get it just now", which is what decides
        whether asking again is worth anything.
        """
        return bool(self._failed)

    def elevation(self, lat: float, lon: float):
        """Terrain elevation (m, ~= MSL) at lat/lon, or None if unavailable."""
        tile = self._load_tile(tile_name(lat, lon), _cell(lat, lon))
        return tile.sample(lat, lon) if tile else None

    def tile_for(self, lat: float, lon: float):
        """(the decoded tile holding lat/lon, or None; and why if None).

        Open sea comes back as a tile of 0 m, and a cell whose 30 m tile is
        withheld as its 90 m one: each tile says which in its .source.
        "absent" is land the store has no tile for in either set, and will
        not appear by asking again; "failed" is one that could not be
        fetched just now and might yet. The terrain upload needs the two
        kept apart: it must never send a height for ground it has no data
        for, and it should say which of the two it was.
        """
        key = tile_name(lat, lon)
        tile = self._load_tile(key, _cell(lat, lon))
        if tile is not None:
            return tile, "ok"
        return None, ("absent" if key in self._absent else "failed")

    def fan(self, lat, lon, heading_deg, half_angle_deg, range_m, ang_cells, rad_cells):
        """
        Elevations over a forward polar fan ahead of (lat, lon): angularly
        centred on heading_deg, spanning +/- half_angle_deg, out to
        range_m, sampled at each of ang_cells x rad_cells cell centres.
        Returns a flat list (row-major [a * rad_cells + b]) of elevation-or-
        None, matching the cell layout the map overlay's JS expects.
        """
        out = []
        for a in range(ang_cells):
            frac = (a + 0.5) / ang_cells
            bearing = heading_deg - half_angle_deg + 2 * half_angle_deg * frac
            for b in range(rad_cells):
                dist = range_m * (b + 0.5) / rad_cells
                clat, clon = dest_point(lat, lon, bearing, dist)
                out.append(self.elevation(clat, clon))
        return out

    def track_profile(self, lat, lon, heading_deg, behind_m, ahead_m,
                      samples):
        """The ground along the track, as a side-on slice.

        Evenly spaced from behind_m astern to ahead_m ahead, along the
        course the aircraft is actually making good rather than where its
        nose points - in a crosswind those differ by enough to matter over
        a couple of kilometres, and it is the ground it will fly over that
        counts.

        Elevations are AMSL, or None where no tile has arrived yet. The
        aircraft's own altitude is deliberately not applied here; see
        TerrainRadarWorker.profile_ready.
        """
        out = []
        span = behind_m + ahead_m
        if samples < 2 or span <= 0:
            return out
        for i in range(samples):
            dist = -behind_m + span * i / (samples - 1)
            if dist == 0:
                clat, clon = lat, lon
            else:
                clat, clon = dest_point(lat, lon, heading_deg, dist)
            out.append(self.elevation(clat, clon))
        return out


class TerrainRadarWorker(QThread):
    """
    Background thread that (re)samples a forward terrain fan as the vehicle
    moves, and emits it for the map overlay to render. Tile downloads take
    real time (a few seconds each), so this must never run on the GUI
    thread - update_telemetry() is the only method safe to call from there.
    """

    # elevations (flat list, row-major), range_m, ang_cells, rad_cells
    fan_ready = Signal(list, float, int, int)
    # A line of text about the terrain, or None when there is nothing to
    # say. Emitted from inside a download, which is the only place that
    # knows one is happening - the loop below is blocked while it runs.
    terrain_status = Signal(object)
    # The ground along the track as a side-on slice: elevations AMSL from
    # behind_m astern to ahead_m in front, evenly spaced. Sent without the
    # aircraft's own altitude on purpose - the ground changes slowly and
    # costs tile reads, the altitude changes every frame and costs
    # nothing, so they are combined where they are drawn rather than
    # re-sampling the hillside every time the aircraft moves a metre.
    profile_ready = Signal(list, float, float)
    # Where that was read from, and along which course: just before it.
    profile_at = Signal(float, float, float)
    # Behind is short: it is there for context - whether the ground has
    # been rising or falling - not for planning, which is all ahead.
    PROFILE_BEHIND_FRAC = 0.35
    PROFILE_SAMPLES = 80

    HALF_ANGLE_DEG = 60.0  # +/- -> 120 deg forward fan
    ANG_CELLS = 32
    RAD_CELLS = 16
    RANGE_STEPS = [300.0, 900.0, 1800.0, 3600.0]  # m, speed-driven
    LOOKAHEAD_S = 120.0  # pick the smallest range step covering speed * 120s
    STEP_DOWN_HYST = 0.7
    POLL_INTERVAL_S = 0.2

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = True
        self._lock = threading.Lock()
        self._telem = None  # (lat, lon, heading_deg, speed_mps, course_deg)
        self._range_m = self.RANGE_STEPS[0]
        self._last_sample = None  # (lat, lon, heading, range, time)

    def update_telemetry(self, lat, lon, heading_deg, speed_mps,
                         course_deg=None):
        """Thread-safe - call from the GUI thread on every position/vfr update.

        course_deg is the direction of travel, which in a crosswind is not
        where the nose points: the fan looks along the nose, the slice of
        ground along the track. None while it is unknown, standing still
        above all, and the nose is then the best there is for both.
        """
        with self._lock:
            self._telem = (lat, lon, heading_deg, speed_mps, course_deg)

    def _next_range(self, speed_mps):
        need = speed_mps * self.LOOKAHEAD_S
        steps = self.RANGE_STEPS
        i = steps.index(self._range_m) if self._range_m in steps else 0
        target = steps[-1]
        for s in steps:
            if s >= need:
                target = s
                break
        if target > self._range_m:
            return target
        if target < self._range_m and i > 0 and need < steps[i - 1] * self.STEP_DOWN_HYST:
            return target
        return self._range_m

    @staticmethod
    def _haversine_m(lat1, lon1, lat2, lon2):
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp = math.radians(lat2 - lat1)
        dl = math.radians(lon2 - lon1)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 2 * EARTH_R * math.asin(math.sqrt(a))

    @staticmethod
    def _angle_diff(a, b):
        return abs(((a - b + 540) % 360) - 180)

    def run(self):
        provider = TerrainProvider(on_status=self.terrain_status.emit)
        while self._running:
            with self._lock:
                telem = self._telem
            if telem is None:
                time.sleep(self.POLL_INTERVAL_S)
                continue
            lat, lon, heading, speed, course = telem
            self._range_m = self._next_range(speed)

            cell_m = self._range_m / self.RAD_CELLS
            stale = self._last_sample is None or (time.time() - self._last_sample[4]) > 5.0
            moved = self._last_sample is not None and self._haversine_m(
                self._last_sample[0], self._last_sample[1], lat, lon
            ) > cell_m * 0.5
            turned = self._last_sample is not None and self._angle_diff(
                heading, self._last_sample[2]
            ) > 2.0
            rescaled = self._last_sample is not None and self._last_sample[3] != self._range_m

            if stale or moved or turned or rescaled:
                try:
                    elev = provider.fan(
                        lat, lon, heading, self.HALF_ANGLE_DEG, self._range_m,
                        self.ANG_CELLS, self.RAD_CELLS,
                    )
                    self.fan_ready.emit(elev, self._range_m, self.ANG_CELLS, self.RAD_CELLS)
                except Exception:
                    pass
                try:
                    # Same pass, same provider, and mostly the same tiles
                    # the fan just read - the track runs up the middle of
                    # it, so this is nearly free.
                    behind = self._range_m * self.PROFILE_BEHIND_FRAC
                    along = heading if course is None else course
                    prof = provider.track_profile(
                        lat, lon, along,
                        behind, self._range_m, self.PROFILE_SAMPLES)
                    self.profile_at.emit(lat, lon, along)
                    self.profile_ready.emit(prof, behind, self._range_m)
                except Exception:
                    pass
                self._last_sample = (lat, lon, heading, self._range_m, time.time())

            time.sleep(self.POLL_INTERVAL_S)

    def clear_telemetry(self):
        """Forget the last fix so the radar stops re-sampling once the
        vehicle link is gone - otherwise it keeps refreshing off a stale
        position and looks live after a disconnect."""
        with self._lock:
            self._telem = None
        self._last_sample = None

    def stop(self):
        # A tile fetch can hold this thread for up to the 15s HTTP timeout,
        # so give it real time to unwind. terminate() is the last resort: a
        # QThread still running when Qt destroys it aborts the process, and
        # tile writes are atomic (see _load_tile), so a killed download
        # cannot leave a corrupt cache behind.
        self._running = False
        if not self.wait(5000):
            self.terminate()
            self.wait(1000)


class VehicleTerrainWorker(QThread):
    """Ground height under the aircraft, from our own terrain data.

    A standing worker rather than a thread per sample: the aircraft moves
    continuously, and starting a thread every few seconds for the rest of
    a flight is a lot of threads for one number.

    Only used when the aircraft cannot answer for itself. It carries its
    own terrain database on an SD card, and when that is missing or the
    feature is off it reports a ground height of zero - which is a real
    altitude, so it cannot be told apart from a correct reading by its
    value alone.
    """

    # lat, lon, metres above sea level (or None where the ground is unknown)
    ready = Signal(float, float, object)

    # How often to look. The ground moves slowly under an aeroplane
    # compared with everything else on the screen, and each look can cost
    # a tile download.
    INTERVAL_S = 3.0
    POLL_INTERVAL_S = 0.25

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = True
        self._lock = threading.Lock()
        self._where = None          # (lat, lon) asked for
        self._done = None           # (lat, lon) last answered
        self._next_at = 0.0
        self._stopped_at = None
        self._provider = TerrainProvider()

    def set_position(self, lat, lon):
        """Thread-safe; call from the GUI thread as position arrives."""
        with self._lock:
            self._where = (float(lat), float(lon))

    def clear(self):
        with self._lock:
            self._where = None
            self._done = None

    def run(self):
        while self._running:
            with self._lock:
                where = self._where
            now = time.time()
            if where is None or now < self._next_at:
                self.msleep(int(self.POLL_INTERVAL_S * 1000))
                continue
            # Moving less than about a tenth of a tile is not worth a new
            # answer; the ground has not meaningfully changed.
            if self._done is not None and \
                    abs(where[0] - self._done[0]) < 0.0005 and \
                    abs(where[1] - self._done[1]) < 0.0005:
                self._next_at = now + self.INTERVAL_S
                continue
            try:
                elev = self._provider.elevation(where[0], where[1])
            except Exception:
                elev = None
            if elev is not None:
                # Only an answer is one. A tile that would not download was
                # not asked for again until the aircraft had moved, so on
                # one parked there the height never came.
                self._done = where
            self._next_at = time.time() + self.INTERVAL_S
            if self._running:
                self.ready.emit(where[0], where[1], elev)

    def wind_down(self):
        """Look nothing more up. The time stop() waits starts now.

        On a network that never answers, this and the radar are both stuck
        in a request, and closing gave each its five seconds in turn.
        """
        self._running = False
        if self._stopped_at is None:
            self._stopped_at = time.monotonic()

    def stop(self):
        self.wind_down()
        waited = time.monotonic() - self._stopped_at
        if not self.wait(max(0, int(5000 - waited * 1000))):
            self.terminate()
            self.wait(1000)


class PointElevationWorker(QThread):
    """One ground height, off the GUI thread, then finished.

    Fetching a tile can take seconds, and the caller is the GUI thread
    answering a drag - so it cannot ask the question directly. Emits the
    elevation, or None when the ground there is not known.
    """

    ready = Signal(float, float, object)      # lat, lon, metres or None

    def __init__(self, lat, lon, parent=None):
        super().__init__(parent)
        self._lat = float(lat)
        self._lon = float(lon)

    def run(self):
        try:
            elev = TerrainProvider().elevation(self._lat, self._lon)
        except Exception:
            elev = None
        self.ready.emit(self._lat, self._lon, elev)

    def stop(self):
        """There is no safe way to interrupt a socket read, so this only
        waits. Called on the way out, where a running QThread would
        otherwise abort the process."""
        if not self.wait(3000):
            self.terminate()
            self.wait(1000)


# What a waypoint's altitude can be measured from, named as the map and
# the link name them. Anything else is read as RELATIVE, which is what
# the link sends for a frame it does not recognise - so the ground
# clearance drawn on the map is worked out for the mission the vehicle is
# actually given, not a different one.
WAYPOINT_FRAMES = ("RELATIVE", "ABSOLUTE", "TERRAIN")


class WaypointTerrainWorker(QThread):
    """
    Checks each waypoint against the ground underneath it, off the GUI
    thread.

    A waypoint carries a height and says what that height is measured
    from: home, sea level, or the ground directly beneath it. What decides
    whether it clears the ground is that height brought onto a common
    datum, compared with the terrain elevation at the waypoint - numbers
    that live in three different places, which is why this is worth doing
    in one spot rather than at each call site.

    The third frame is the interesting one. A waypoint already measured
    from the ground beneath it needs no terrain tile and no home position
    to be judged: the height it carries IS its clearance. That is the
    whole point of the frame, and it means a terrain mission can be
    checked over ground we have no data for at all.

    Nothing here changes what the aircraft flies. It answers one
    question for the map: how far above the ground each of these points
    would put the aeroplane, and so which of them would put it inside a
    hill.
    """

    # Two lists. First, [(waypoint id, clearance in metres)] for every
    # point it could judge. Second, [(from id, to id, worst clearance)]
    # for every leg between consecutive points of a route (see check's
    # ends). Negative means inside the
    # hill. Anything with no terrain data is simply absent - which is not
    # the same as a clearance of zero and must not be shown as one. A leg
    # whose ground is known only in part carries a fourth item, True.
    result_ready = Signal(list, list)

    # A waypoint exactly at terrain height is already wrong, so the test
    # is "at or below". This adds nothing on top - no invented safety
    # buffer, because the number a pilot can reason about is the one they
    # typed, not that number plus a margin somebody chose for them.
    CLEARANCE_M = 0.0

    # But a landing is meant to reach the ground, and was red at the 0 m the
    # map itself puts in. It is in a hill when the ground is this much higher
    # than where it lands; less is what home and the terrain data differ by.
    # The map has the same number (LAND_UNDER_M), for the point itself.
    LAND_UNDER_M = 10.0

    POLL_INTERVAL_S = 0.25

    # How finely a leg is walked. The terrain postings are 30m apart, so
    # this looks at roughly every third one - close enough not to step
    # over a ridge, and cheap because samples inside a tile already held
    # cost nothing but arithmetic. It is the tile downloads that are
    # slow, and those depend on how much ground the leg crosses rather
    # than on how often it is sampled.
    LEG_STEP_M = 90.0

    # A ceiling on the samples for one leg, so a hundred kilometre leg
    # does not take a hundred thousand of them. Past this the spacing
    # simply widens.
    LEG_MAX_SAMPLES = 400

    # How long before asking again after an answer that came out short
    # because a tile could not be fetched. The provider has its own
    # cooldown, so a pass before that expires costs nothing but the
    # arithmetic - and once it does expire the ground appears on its own.
    RETRY_INTERVAL_S = 5.0
    _request = None
    _leg_gap = False            # part of the leg last judged is not known

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = True
        self._lock = threading.Lock()
        # (home_alt_amsl, [(id, lat, lon, alt, frame)], ids ending a route)
        self._request = None
        self._last_done = None      # the request last answered, to avoid rework
        # When to have another go at a request that was answered only in
        # part. None means the answer was as complete as it will get.
        self._retry_at = None
        self._provider = TerrainProvider()

    def check(self, home_alt_amsl, waypoints, ends=()):
        """Thread-safe; call from the GUI thread whenever anything moves.

        waypoints is [(id, lat, lon, alt_m, frame)], where frame is one of
        WAYPOINT_FRAMES, and a sixth item, True, for a landing. Points whose
        altitude is not yet decided should simply be left out.

        ends: ids of points that finish a route. A leg is judged from each
        point to the next, but never from one of these. The list can hold
        two routes - the mission on the vehicle and the next one being
        drawn - and nothing flies from the end of one to the start of the
        other. Judged anyway, that leg was drawn red whenever it crossed
        the ground: a line from a draft point to the mission being flown,
        reported by the user on 2026-10-10.
        """
        with self._lock:
            self._request = (home_alt_amsl,
                             tuple(self._normalise(wp) for wp in waypoints),
                             frozenset(int(i) for i in ends))

    @staticmethod
    def _normalise(wp):
        """(id, lat, lon, alt, frame), whether or not a frame was given,
        and True after it for a landing.

        A four-field point is relative to home, which is what every point
        was before the frame could be chosen - so a caller that does not
        know about frames still gets the answer it used to get.
        """
        wp_id, lat, lon, alt = wp[0], wp[1], wp[2], wp[3]
        frame = str(wp[4]).upper() if len(wp) >= 5 and wp[4] else "RELATIVE"
        if frame not in WAYPOINT_FRAMES:
            frame = "RELATIVE"
        return (int(wp_id), float(lat), float(lon), float(alt), frame) + (
            (True,) if len(wp) >= 6 and wp[5] else ())

    def _amsl(self, home_alt, lat, lon, alt, frame):
        """The waypoint's height above sea level, or None.

        None is not zero. A point measured from home with no home position
        known, or from the ground over terrain we hold no tile for, has no
        height above sea level that can be stated - and a point that
        cannot be judged has to read as unjudged rather than as sitting at
        sea level.
        """
        if frame == "ABSOLUTE":
            return float(alt)
        if frame == "TERRAIN":
            ground = self._provider.elevation(lat, lon)
            return None if ground is None else float(ground + alt)
        return None if home_alt is None else float(home_alt + alt)

    def _clearance(self, home_alt, lat, lon, alt, frame):
        """How far above the ground this one waypoint sits, or None.

        A terrain waypoint is answered without looking anything up: its
        height is already measured from the ground beneath it.
        """
        if frame == "TERRAIN":
            return float(alt)
        amsl = self._amsl(home_alt, lat, lon, alt, frame)
        if amsl is None:
            return None
        ground = self._provider.elevation(lat, lon)
        return None if ground is None else float(amsl - ground)

    def again(self):
        """Answer the request there is once more. Thread-safe."""
        with self._lock:
            self._last_done = None

    def clear(self):
        with self._lock:
            self._request = (None, (), frozenset())
            self._last_done = None
            self._retry_at = None

    def run(self):
        while self._running:
            with self._lock:
                req = self._request
            settled = (req == self._last_done
                       and (self._retry_at is None
                            or time.monotonic() < self._retry_at))
            if req is None or settled:
                self.msleep(int(self.POLL_INTERVAL_S * 1000))
                continue

            try:
                self._answer(req)
            except Exception:
                # Whatever went wrong, this thread must survive it. It is
                # the only thing that measures ground clearance, and when
                # it dies the labels simply stop appearing with nothing
                # to say why - so back off and try the same request
                # again rather than taking the feature down for the rest
                # of the session.
                self._last_done = req
                self._retry_at = time.monotonic() + self.RETRY_INTERVAL_S

    def _answer(self, req):
        """One pass over a request: judge every point, then every leg."""
        home_alt, points, ends = req
        clearances = []
        for wp_id, lat, lon, alt, frame, *_lands in points:
            if not self._running:
                break
            # None where the answer cannot be had - no home position
            # against a relative height, or no tile for this spot. Left
            # out rather than guessed at: an unjudged waypoint reads as
            # "not checked", where a number would read as known.
            margin = self._clearance(home_alt, lat, lon, alt, frame)
            if margin is None:
                continue
            clearances.append((int(wp_id), margin))

        pairs = [(a, b) for a, b in zip(points, points[1:])
                 if a[0] not in ends]
        legs, partly = [], False
        for a, b in pairs:
            if not self._running:
                break
            worst = self._leg_clearance(home_alt, a, b)
            if worst is not None:
                legs.append((int(a[0]), int(b[0]), worst)
                            + ((True,) if self._leg_gap else ()))
                partly = partly or self._leg_gap

        if self._running:
            # An answer is only final when it covered everything
            # asked about. A request that came out short because a
            # tile would not download used to be filed as the last
            # word on it, which left a whole mission with no ground
            # clearance until the next mission replaced it. Now it is
            # asked again - but only while the provider says a fetch
            # might yet succeed, so ground that genuinely has no data
            # is not chased for ever.
            # Deliberately not "and home_alt is not None" any more: a
            # mission flown entirely above the terrain needs no home
            # position, and asking again for ever over ground it never
            # looked up would chase an answer it already has.
            complete = (len(clearances) == len(points)
                        and len(legs) == len(pairs) and not partly)
            self._last_done = req
            self._retry_at = (
                None if complete or not self._provider.retry_pending()
                else time.monotonic() + self.RETRY_INTERVAL_S)
            asked = self._request
            if asked is not None and asked is not req:
                # A tile can take long. A point put somewhere else, or to
                # another height, meanwhile: this is not about it any more.
                still = {p[0] for p in set(points) & set(asked[1])}
                clearances = [c for c in clearances if c[0] in still]
                legs = [g for g in legs if g[0] in still and g[1] in still]
            self.result_ready.emit(clearances, legs)

    def _leg_clearance(self, home_alt, a, b):
        """Lowest clearance anywhere along the straight leg from a to b.

        The aircraft's height is taken as a straight line between the two
        waypoints' altitudes. ArduPlane usually climbs harder than that
        and reaches the next altitude early, so on a climbing leg this
        assumes the aeroplane is lower than it will really be - the safe
        way round. On a descent its glide slope is close to straight, so
        the two agree.

        None when no part of the leg has terrain data. A leg only
        partially covered is judged on the part that is: half an answer
        about real ground beats none. _leg_gap then says that it is half.
        """
        self._leg_gap = False
        _ida, lat1, lon1, alt1, frame1 = a[:5]
        _idb, lat2, lon2, alt2, frame2 = b[:5]
        lands = len(b) > 5
        length = self._haversine_m(lat1, lon1, lat2, lon2)
        if length < 1.0:
            return None
        # A leg between two terrain waypoints is not a straight line
        # through the air: the aircraft holds the interpolated height above
        # whatever is beneath it, which is what the frame is for. So the
        # clearance along it is that interpolation, and being linear its
        # lowest point is simply the lower of the two ends - no ground
        # lookup can improve on that, and walking the terrain would invent
        # a hill the aeroplane climbs over.
        #
        # This trusts the aircraft to hold terrain data of its own, which
        # is what terrain following is flown against. An aircraft without
        # it will not hold this height over the ground, and the mission
        # uploads just the same - which is why choosing the frame checks
        # whether it has any and says so.
        if frame1 == "TERRAIN" and frame2 == "TERRAIN":
            if lands and alt2 > -self.LAND_UNDER_M:
                return float(alt1)
            return float(min(alt1, alt2))
        # Mixed, or neither: brought onto sea level at each end and walked.
        # Where one end is a terrain waypoint that straight line sits below
        # the height the aeroplane will really hold near it, so this warns
        # sooner than it needs to rather than later.
        amsl1 = self._amsl(home_alt, lat1, lon1, alt1, frame1)
        amsl2 = self._amsl(home_alt, lat2, lon2, alt2, frame2)
        if amsl1 is None or amsl2 is None:
            return None
        steps = int(min(self.LEG_MAX_SAMPLES, max(2, length / self.LEG_STEP_M)))
        east = lon2 - lon1
        if abs(east) > 180.0:           # over the 180 degree line
            east -= math.copysign(360.0, east)
        worst = None
        for i in range(steps + 1):
            if not self._running:
                break
            f = i / steps
            lat = lat1 + (lat2 - lat1) * f
            lon = lon1 + east * f
            if abs(lon) > 180.0:
                lon -= math.copysign(360.0, lon)
            ground = self._provider.elevation(lat, lon)
            if ground is None:
                self._leg_gap = True
                continue
            flown = amsl1 + (amsl2 - amsl1) * f
            margin = flown - ground
            if (lands and i and margin <= 0.0
                    and ground < amsl2 + self.LAND_UNDER_M
                    and flown > amsl2 - 0.01):
                # Where it comes down, not a hill. Climbing to a landing it
                # is under it until the end, and what it meets is a hill.
                continue
            if worst is None or margin < worst:
                worst = margin
        return None if worst is None else float(worst)

    @staticmethod
    def _haversine_m(lat1, lon1, lat2, lon2):
        r = 6371000.0
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp = math.radians(lat2 - lat1)
        dl = math.radians(lon2 - lon1)
        h = (math.sin(dp / 2) ** 2
             + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
        return 2 * r * math.asin(math.sqrt(h))

    def stop(self):
        self._running = False
        if not self.wait(5000):
            self.terminate()
            self.wait(1000)
