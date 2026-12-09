"""Map / elevation tile fetching with an on-disk cache.

The browser never talks to the tile providers directly: it asks the local
server (``/tiles/<kind>/<z>/<x>/<y>``), which fetches once and caches on disk.
That avoids CORS issues, keeps us polite to the providers, and means a route
ridden once works offline afterwards.
"""
from __future__ import annotations

import io
import math
import threading
import urllib.request
from pathlib import Path
from typing import Optional

from PIL import Image

from .geo import decode_terrarium, lonlat_to_tile_frac

USER_AGENT = "openride/0.1 (+https://github.com/; open-source indoor cycling)"
DEM_ZOOM = 14


class TileCache:
    def __init__(self, cache_root: Path, sources: dict):
        self.root = cache_root / "tiles"
        self.sources = sources
        self._locks: dict[str, threading.Lock] = {}
        self._glock = threading.Lock()

    def _lock(self, key: str) -> threading.Lock:
        with self._glock:
            return self._locks.setdefault(key, threading.Lock())

    def path(self, kind: str, z: int, x: int, y: int) -> Path:
        ext = self.sources[kind].get("ext", "png")
        return self.root / kind / str(z) / str(x) / f"{y}.{ext}"

    def get(self, kind: str, z: int, x: int, y: int) -> Optional[bytes]:
        """Blocking fetch (call from a worker thread). Returns None if unavailable."""
        if kind not in self.sources:
            raise KeyError(kind)
        src = self.sources[kind]
        if z < 0 or z > int(src.get("max_zoom", 18)):
            return None
        n = 2 ** z
        if not (0 <= x < n and 0 <= y < n):
            return None
        p = self.path(kind, z, x, y)
        if p.exists():
            return p.read_bytes()
        with self._lock(str(p)):
            if p.exists():
                return p.read_bytes()
            url = src["url"].format(z=z, x=x, y=y)
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    data = r.read()
            except Exception:
                return None
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(p)
            return data


class DemSampler:
    """Bilinear elevation lookups from Terrarium tiles."""

    def __init__(self, cache: TileCache, zoom: int = DEM_ZOOM):
        self.cache = cache
        self.zoom = zoom
        self._tiles: dict[tuple[int, int], Optional[list[float]]] = {}

    def _tile(self, x: int, y: int) -> Optional[list[float]]:
        key = (x, y)
        if key not in self._tiles:
            data = self.cache.get("elevation", self.zoom, x, y)
            if data is None:
                self._tiles[key] = None
            else:
                img = Image.open(io.BytesIO(data)).convert("RGB")
                w, h = img.size
                px = img.tobytes()
                vals = [decode_terrarium(px[i], px[i + 1], px[i + 2]) for i in range(0, w * h * 3, 3)]
                self._tiles[key] = vals
        return self._tiles[key]

    def height(self, lat: float, lon: float) -> float:
        fx, fy = lonlat_to_tile_frac(lon, lat, self.zoom)
        # pixel centres: sample at (f*256 - 0.5)
        gx, gy = fx * 256 - 0.5, fy * 256 - 0.5
        x0, y0 = math.floor(gx), math.floor(gy)
        tx, ty = gx - x0, gy - y0

        def px(ix: int, iy: int) -> float:
            tile_x, tile_y = ix // 256, iy // 256
            t = self._tile(tile_x, tile_y)
            if t is None:
                raise IOError("elevation tile unavailable")
            return t[(iy % 256) * 256 + (ix % 256)]

        h00, h10 = px(x0, y0), px(x0 + 1, y0)
        h01, h11 = px(x0, y0 + 1), px(x0 + 1, y0 + 1)
        return (h00 * (1 - tx) + h10 * tx) * (1 - ty) + (h01 * (1 - tx) + h11 * tx) * ty

    def __call__(self, lats: list[float], lons: list[float]) -> Optional[list[float]]:
        try:
            return [self.height(a, b) for a, b in zip(lats, lons)]
        except IOError:
            return None
