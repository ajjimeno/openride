import io

from PIL import Image

from openride.tiles import DemSampler


def terrarium_png(height_of) -> bytes:
    img = Image.new("RGB", (256, 256))
    px = img.load()
    for y in range(256):
        for x in range(256):
            v = height_of(x, y) + 32768
            r, g = int(v // 256), int(v % 256)
            px[x, y] = (r, g, int((v - int(v)) * 256))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class FakeCache:
    """z14 tile (0,0) is published empty; its parent at z13 slopes west to east."""

    def __init__(self):
        self.empty = terrarium_png(lambda x, y: -32768)
        self.parent = terrarium_png(lambda x, y: 100 + x)

    def get(self, kind, z, x, y):
        if (z, x, y) == (14, 0, 0):
            return self.empty
        if (z, x, y) == (13, 0, 0):
            return self.parent
        return None


def test_empty_tiles_fall_back_to_the_coarser_zoom():
    dem = DemSampler(FakeCache(), zoom=14)
    tile = dem._tile(0, 0)
    assert min(tile) > 0
    # the z14 tile covers the parent's west half: x 0..128 -> heights 100..228
    assert abs(tile[0] - 100) < 1 and abs(tile[255] - 227.5) < 1


# ------------------------------------------------- Bing through Cesium ion --

import os
import time

from openride.tiles import BING_SOURCE, CesiumBing, TileCache, quadkey


def test_quadkey_matches_bings_documented_example():
    assert quadkey(3, 3, 5) == "213"
    assert quadkey(1, 0, 0) == "0" and quadkey(1, 1, 1) == "3"


class FakeIon(CesiumBing):
    def __init__(self, token_fn, fail=False):
        super().__init__(token_fn)
        self.calls, self.fail = [], fail

    def _get_json(self, url, headers=None):
        self.calls.append((url, headers))
        if self.fail:
            raise OSError("offline")
        if "api.cesium.com" in url:
            return {"options": {"url": "https://bing.example", "key": "SESSION", "mapStyle": "Aerial"}}
        assert "key=SESSION" in url
        return {"resourceSets": [{"resources": [{
            "imageUrl": "https://{subdomain}.bing.example/a{quadkey}.jpeg?g=1", "imageUrlSubdomains": ["t0", "t1"]}]}]}


def test_bing_urls_come_from_cesium_ion_and_are_reused():
    tok = {"v": "ION"}
    b = FakeIon(lambda: tok["v"])
    assert b.url(3, 3, 5) == "https://t0.bing.example/a213.jpeg?g=1&n=z"
    assert b.calls[0][1] == {"Authorization": "Bearer ION"}
    b.url(3, 4, 5)
    assert len(b.calls) == 2                 # endpoint + metadata only once
    tok["v"] = "OTHER"; b.url(3, 3, 5)
    assert len(b.calls) == 4                 # a new token asks again
    tok["v"] = ""
    assert b.url(3, 3, 5) is None


def test_bing_without_a_working_token_gives_no_tiles_and_backs_off():
    b = FakeIon(lambda: "BAD", fail=True)
    assert b.url(3, 3, 5) is None and b.url(3, 3, 5) is None
    assert len(b.calls) == 1                 # not hammered on every tile


def test_tile_cache_with_url_fn_expiry_and_offline_fallback(tmp_path):
    src = tmp_path / "remote.jpg"
    src.write_bytes(b"one")
    state = {"url": src.as_uri()}
    cache = TileCache(tmp_path, {}, extra={"bing": {**BING_SOURCE, "url_fn": lambda z, x, y: state["url"]}})
    assert cache.get("bing", 5, 1, 2) == b"one"
    src.write_bytes(b"two")
    assert cache.get("bing", 5, 1, 2) == b"one"      # fresh copy kept
    p = cache.path("bing", 5, 1, 2)
    old = time.time() - 31 * 86400
    os.utime(p, (old, old))
    assert cache.get("bing", 5, 1, 2) == b"two"      # a month on, fetched again
    os.utime(p, (old, old))
    state["url"] = (tmp_path / "missing.jpg").as_uri()
    assert cache.get("bing", 5, 1, 2) == b"two"      # offline: the old copy beats nothing
    empty = tmp_path / "empty.jpg"; empty.write_bytes(b"")
    state["url"] = empty.as_uri()
    assert cache.get("bing", 6, 1, 2) is None        # Bing has no imagery there
    assert cache.get("bing", 25, 1, 2) is None       # past max zoom
