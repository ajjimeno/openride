"""Small geodesy + Web-Mercator tile helpers shared by routes and the tile service."""
from __future__ import annotations

import math

EARTH_R = 6378137.0  # WGS84 / Web Mercator radius (m)


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371008.8 * math.asin(min(1.0, math.sqrt(a)))


def lonlat_to_tile_frac(lon: float, lat: float, z: int) -> tuple[float, float]:
    """Fractional tile coordinates (x, y) at zoom z."""
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    lat = max(-85.0511, min(85.0511, lat))
    r = math.radians(lat)
    y = (1.0 - math.log(math.tan(r) + 1.0 / math.cos(r)) / math.pi) / 2.0 * n
    return x, y


def decode_terrarium(r: int, g: int, b: int) -> float:
    return (r * 256.0 + g + b / 256.0) - 32768.0
