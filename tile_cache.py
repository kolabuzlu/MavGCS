"""
Offline map support: a tiny local HTTP server that sits between Leaflet and
the online tile providers.

The map's layers point at this server rather than straight at Google/OSM/
Esri. For every tile it:

  1. serves it from disk if we already have it, so a previously-viewed area
     keeps working with no internet at all; otherwise
  2. fetches it upstream, hands it over, and (when caching is enabled)
     writes it to disk for next time.

A proxy rather than the browser's own HTTP cache: that cache obeys the
providers' expiry headers and evicts whatever it likes, so it can't be
relied on to still hold your flying site next weekend. Here, a tile that
has been saved stays saved until deleted.

Tiles land in <data_dir>/map_cache/<layer>/<z>/<x>/<y>.tile - one small
file each (typically 10-30 KB), so a working area over several zoom levels
runs to tens or low hundreds of MB.
"""

import shutil
import socket
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app_paths import data_dir, resource_path

CACHE_ROOT = data_dir() / "map_cache"
# Leaflet, shipped with the app rather than fetched from a CDN, so the map
# works with no internet at all.
# Third-party front-end libraries shipped with the app (Leaflet for
# the map, Cesium for the 3D FPV view), served from /lib/... so the
# pages never need a CDN.
LIB_ROOT = Path(resource_path("vendor"))

# Upstream templates, keyed by the short name used in the map's tile URLs.
# {s} is a subdomain slot, filled from SUBDOMAINS below.
PROVIDERS = {
    "google":  "https://mt{s}.google.com/vt/lyrs=y&x={x}&y={y}&z={z}",
    "osm":     "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
    "esri":    "https://server.arcgisonline.com/ArcGIS/rest/services/"
               "World_Imagery/MapServer/tile/{z}/{y}/{x}",
    "esriref": "https://server.arcgisonline.com/ArcGIS/rest/services/"
               "Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
    # Contour lines and hillshading over OSM data. Rendered by a small
    # volunteer-run service, so the disk cache below is doing it a favour
    # as much as us - and USER_AGENT matters here for the same reason it
    # does for OSM.
    "opentopo": "https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
}
SUBDOMAINS = {
    "google": ["0", "1", "2", "3"],
    "osm": ["a", "b", "c"],
    "opentopo": ["a", "b", "c"],
}

# OSM's tile policy expects a real identifying User-Agent.
USER_AGENT = "MavGCS (https://github.com/kolabuzlu/MavGCS)"
FETCH_TIMEOUT_S = 10

# Must match MIN_ZOOM/MAX_ZOOM in the map page (map_view.py). Zoom levels
# outside this range are refused, so they can never be fetched or cached.
MIN_ZOOM = 9
MAX_ZOOM = 18

def _content_type(blob: bytes) -> str:
    if blob.startswith(b"\x89PNG"):
        return "image/png"
    if blob.startswith(b"\xff\xd8"):
        return "image/jpeg"
    return "application/octet-stream"


# Leaflet abandons tiles constantly - every one you pan past is a fetch it
# no longer wants - and each abandonment reaches this server as a dropped
# connection partway through the answer. That is normal operation, not a
# fault, but socketserver's default is to print a full traceback for it.
#
# Guarding the individual writes did not hold: the drop lands wherever the
# response happened to be, and end_headers() flushing the header buffer
# raises just as readily as writing the body does. So it is filtered here
# instead, at the one point every failed request already passes through,
# which covers the sites that exist now and any added later.
#
# Only these three are silenced. Anything else still prints in full - a
# real bug in the handler must not be hidden by this.
GONE_AWAY = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


class _TileHTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], GONE_AWAY):
            return
        super().handle_error(request, client_address)


class _Handler(BaseHTTPRequestHandler):
    # Injected by TileCacheServer.
    server_version = "MavGCSTiles/1.0"

    def log_message(self, fmt, *args):
        pass  # stay out of stdout; tiles are far too chatty to log

    def do_GET(self):
        # What follows a "?" only makes the address a new one to the page,
        # after Clear: see saveTileAgain.
        parts = self.path.split("?")[0].strip("/").split("/")

        # /lib/... - Leaflet itself, served locally. It used to come from a
        # CDN, which meant that with no internet the library never loaded
        # and the whole map page died: no tiles, no layer switcher, no
        # terrain radar. Cached tiles are worthless if the thing that draws
        # them is missing.
        if parts and parts[0] == "lib":
            self._serve_lib(parts[1:])
            return

        # /t/<layer>/<z>/<x>/<y>
        if len(parts) != 5 or parts[0] != "t" or parts[1] not in PROVIDERS:
            self.send_error(404)
            return
        _, layer, z, x, y = parts
        if not (z.isdigit() and x.isdigit() and y.isdigit()):
            self.send_error(404)
            return
        # The map is limited to MIN_ZOOM..MAX_ZOOM; enforce it here as well
        # so nothing outside that range can be fetched or written to the
        # cache, whatever asks for it.
        if not MIN_ZOOM <= int(z) <= MAX_ZOOM:
            self.send_error(404)
            return

        blob = self.server.tile_cache.get_tile(layer, int(z), int(x), int(y))
        if blob is None:
            # A tile we can neither read from disk nor fetch is an ERROR,
            # and has to be reported as one. Answering 200 with a blank
            # image told Leaflet the tile had loaded fine, so it kept that
            # blank in its own tile cache and never asked again - the area
            # stayed empty after the internet came back no matter what
            # cache headers we sent. As a 404 the tile is marked failed,
            # displayed via the layer's transparent errorTileUrl (so the
            # map still looks clean), and re-requested on the next redraw.
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.end_headers()
            return

        self.send_response(200)
        self.send_header("Content-Type", _content_type(blob))
        self.send_header("Content-Length", str(len(blob)))
        # The FPV view draws these tiles into a canvas to build its terrain
        # texture, which taints the canvas - and breaks the WebGL upload -
        # unless the image was fetched with CORS. Its <img> tags therefore
        # set crossOrigin, and that only works if we say so here. Without
        # this header every FPV tile silently failed to load while the 2D
        # map, which never touches a canvas, was perfectly happy.
        self.send_header("Access-Control-Allow-Origin", "*")
        # Real tiles are immutable enough to keep, so panning back and
        # forth doesn't even reach this server.
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(blob)

    def _serve_lib(self, rel_parts):
        """Serve a file from the bundled vendor/leaflet directory."""
        # Refuse anything that tries to climb out of the vendor directory.
        if not rel_parts or any(p in ("", ".", "..") for p in rel_parts):
            self.send_error(404)
            return
        path = LIB_ROOT.joinpath(*rel_parts)
        try:
            path = path.resolve()
            path.relative_to(LIB_ROOT.resolve())
            blob = path.read_bytes()
        except (OSError, ValueError):
            self.send_error(404)
            return
        # Cesium pulls js, wasm, json, images and fonts out of here at
        # runtime. WebAssembly in particular is refused by the browser
        # unless it arrives as application/wasm.
        types = {
            ".js": "application/javascript", ".cjs": "application/javascript",
            ".css": "text/css", ".json": "application/json",
            ".wasm": "application/wasm", ".xml": "application/xml",
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".svg": "image/svg+xml",
            ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
        }
        self.send_response(200)
        self.send_header("Content-Type", types.get(path.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(blob)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(blob)


class TileCacheServer:
    """
    Local tile proxy. Starts on an ephemeral port on 127.0.0.1; the port is
    handed to the map so its layer URLs can point here.
    """

    def __init__(self):
        self._httpd = None
        self._thread = None
        self.port = None
        # Reads from the cache always happen - that's what makes a
        # previously-visited area work offline. The limit only governs
        # whether newly-fetched tiles are WRITTEN, and how much we keep.
        # 0 means "No Cache": serve what's already saved, save nothing new.
        self.size_limit_bytes = 0
        self._lock = threading.Lock()
        self._trimming = threading.Lock()
        self._bytes = 0
        self._count = 0
        self._scanned = False

    @property
    def caching_enabled(self) -> bool:
        return self.size_limit_bytes > 0

    def set_size_limit(self, limit_bytes: int):
        self.size_limit_bytes = max(0, int(limit_bytes))
        if self.caching_enabled:
            self._enforce_limit(wait=True)

    def _scan_existing(self):
        """Total up what's already on disk. Done once, off the GUI thread -
        a full cache can hold tens of thousands of files."""
        count = size = 0
        if CACHE_ROOT.exists():
            for p in CACHE_ROOT.rglob("*.tile"):
                try:
                    size += p.stat().st_size
                    count += 1
                except OSError:
                    pass
        with self._lock:
            self._bytes, self._count, self._scanned = size, count, True

    def stats(self):
        """(tile count, bytes used) - cheap, from the running totals."""
        with self._lock:
            return self._count, self._bytes

    def clear(self):
        """Delete every cached tile."""
        try:
            shutil.rmtree(CACHE_ROOT, ignore_errors=True)
        except OSError:
            pass
        with self._lock:
            self._bytes = self._count = 0

    def _enforce_limit(self, wait=False):
        """
        Trim the cache back under its limit, oldest tile first.

        Only runs when actually over the limit, and then trims to 90% so a
        cache sitting exactly at the boundary doesn't re-scan on every
        single tile that follows.
        """
        # One at a time. Tiles arrive several at once, and each that found the
        # cache over its limit cleared out the same oldest tenth for itself:
        # together they took up to four tenths of the saved map. A new limit
        # does wait, if it is a smaller one: the clean-up running may have
        # been given the old one.
        if not self._over_limit():
            return
        if not self._trimming.acquire(blocking=wait):
            return
        try:
            self._trim()
        finally:
            self._trimming.release()

    def _over_limit(self):
        with self._lock:
            return self._bytes > self.size_limit_bytes > 0

    def _trim(self):
        if not self._over_limit():
            return
        try:
            entries = []
            for p in CACHE_ROOT.rglob("*.tile"):
                try:
                    st = p.stat()
                    entries.append((st.st_mtime, st.st_size, p))
                except OSError:
                    pass
        except OSError:
            return
        entries.sort()  # oldest first
        target = int(self.size_limit_bytes * 0.9)
        freed = removed = 0
        with self._lock:
            current = self._bytes
        for _, size, path in entries:
            if current - freed <= target:
                break
            try:
                path.unlink()
                freed += size
                removed += 1
            except OSError:
                pass
        with self._lock:
            self._bytes = max(0, self._bytes - freed)
            self._count = max(0, self._count - removed)

    def start(self):
        self._httpd = _TileHTTPServer(("127.0.0.1", 0), _Handler)
        self._httpd.daemon_threads = True
        self._httpd.tile_cache = self
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        name="tile-cache", daemon=True)
        self._thread.start()
        # Totalling up an existing cache means stat()-ing potentially tens
        # of thousands of files, so keep it off the GUI thread.
        threading.Thread(target=self._scan_existing,
                         name="tile-cache-scan", daemon=True).start()
        return self.port

    def stop(self):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    @staticmethod
    def _path_for(layer, z, x, y) -> Path:
        return CACHE_ROOT / layer / str(z) / str(x) / f"{y}.tile"

    def get_tile(self, layer, z, x, y):
        """Cached bytes if we have them, else fetch upstream. None if the
        tile is neither on disk nor reachable (i.e. offline and not saved)."""
        path = self._path_for(layer, z, x, y)
        try:
            if path.is_file():
                return path.read_bytes()
        except OSError:
            pass

        blob = self._fetch(layer, z, x, y)
        if blob and self.caching_enabled:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                # Write-then-rename: a half-written tile would otherwise be
                # served as a corrupt image forever after.
                tmp = path.with_suffix(".part")
                tmp.write_bytes(blob)
                tmp.replace(path)
                with self._lock:
                    self._bytes += len(blob)
                    self._count += 1
            except OSError:
                pass
            self._enforce_limit()
        return blob

    def _fetch(self, layer, z, x, y):
        subs = SUBDOMAINS.get(layer)
        sub = subs[(x + y) % len(subs)] if subs else ""
        url = PROVIDERS[layer].format(s=sub, z=z, x=x, y=y)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_S) as resp:
                return resp.read()
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, socket.timeout):
            return None  # offline, or the provider refused this tile

