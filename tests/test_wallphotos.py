"""Wall colours from street photos (wallphotos.py): shapes, shade, directions, matching, without
the network."""
import base64
import json
import math
import time

from PIL import Image

from simbici import wallphotos as WP
from simbici.osm import Frame

LAT0, LON0 = 40.0, 0.0
M_LAT = 111_320.0
KX = M_LAT * math.cos(math.radians(LAT0))


def ll(east, north):
    return [LAT0 + north / M_LAT, LON0 + east / KX]


# ----------------------------------------------------------- a vector tile, by hand --
def varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


def field(f, payload):          # length-delimited
    return varint(f << 3 | 2) + varint(len(payload)) + payload


def zz(n):
    return (n << 1) ^ (n >> 31)


def tile(ring, extent=4096):
    """One layer, one polygon feature with the ring (tile units)."""
    x0, y0 = ring[0]
    g = [1 << 3 | 1, zz(x0), zz(y0), (len(ring) - 1) << 3 | 2]
    px, py = x0, y0
    for x, y in ring[1:]:
        g += [zz(x - px), zz(y - py)]
        px, py = x, y
    g.append(7 << 3 | 1)
    geom = b"".join(varint(v) for v in g)
    feature = varint(3 << 3 | 0) + varint(3) + field(4, geom)
    layer = field(1, b"mpy-or") + field(2, feature) + varint(5 << 3 | 0) + varint(extent) + varint(15 << 3 | 0) + varint(2)
    return base64.b64encode(field(3, layer)).decode()


def test_polygons_from_a_detection():
    rings = WP.polygons(tile([(0, 0), (2048, 0), (2048, 1024), (0, 1024)]))
    assert rings == [[(0.0, 0.0), (0.5, 0.0), (0.5, 0.25), (0.0, 0.25)]]


# ------------------------------------------------------------------- colour --
def test_shade_corrected_to_the_wall_seen_in_sunlight():
    salmon, sunlit = WP.albedo((104, 93, 106), 167)       # a salmon wall in shade, the road in sun
    assert sunlit is False
    r, g, b = salmon
    assert r > g > b and r > 190 and r - b > 40, salmon
    same, sunlit = WP.albedo((200, 150, 130), 167)
    assert sunlit and abs(same[0] - 200) < 15
    grey, _ = WP.albedo((120, 150, 200), 130)              # blue: the sky in windows
    h = [c / 255 for c in grey]
    assert max(h) - min(h) < 0.2
    dark, _ = WP.albedo((20, 18, 16), 0)
    assert sum(dark) / 3 > 255 * 0.3                       # never darker than a wall


def test_strips_read_the_lower_wall_and_the_sunlit_road():
    img = Image.new("RGB", (200, 100), (40, 120, 250))               # sky
    for x in range(200):
        for y in range(30, 70):
            img.putpixel((x, y), (220, 160, 140) if y > 45 else (90, 90, 90))   # a dark cornice, then wall
        for y in range(70, 100):
            img.putpixel((x, y), (180, 178, 175))                      # road in sun
    wall = [[(0.0, 0.3), (1.0, 0.3), (1.0, 0.7), (0.0, 0.7)]]
    car = [[(0.5, 0.3), (1.0, 0.3), (1.0, 0.7), (0.5, 0.7)]]          # the right half hidden
    road = [[(0.0, 0.7), (1.0, 0.7), (1.0, 1.0), (0.0, 1.0)]]
    cols, ref = WP.strips(img, wall, car, road, n=4)
    assert abs(ref - 177.7) < 2
    assert [round(x, 3) for x, _, _ in cols] == [0.125, 0.375]
    assert all(c == (220, 160, 140) for _, c, _ in cols)


def test_bearings():
    assert WP.bearing(0.5, 90, "perspective", [0.8]) == 90
    assert abs(WP.bearing(1.0, 0, "perspective", [0.5]) - 45) < 1e-9
    assert abs(WP.bearing(1.0, 0, "fisheye", [0.5]) - math.degrees(1.0)) < 1e-9
    assert WP.bearing(0.0, 10, "spherical", None) == 190
    assert WP.bearing(0.75, 350, "perspective", None) % 360 < 30     # no parameters: a typical lens


def test_a_ray_finds_the_first_wall():
    fr = Frame(LAT0, LON0)
    square = lambda e, n, s=10: {"id": 1, "p": [ll(e, n), ll(e + s, n), ll(e + s, n + s), ll(e, n + s)]}
    near, far = square(-5, 20), square(-5, 40)
    far["id"] = 2
    fp = WP.Footprints([far, near], fr)
    assert fp.hit(0, 0, 0) == 1                 # north: the nearer of the two
    assert fp.hit(0, 0, 180) is None
    assert fp.hit(0, 0, 0, reach=15) is None


def test_a_buildings_colour_and_what_osm_maps_first():
    # the sunlit sightings win over the shaded one, however big
    assert WP.colour_of([((200, 150, 130), True, 10), ((100, 90, 100), False, 99), ((210, 160, 140), True, 5)]) == "#d2a08c"
    assert WP.colour_of([((100, 90, 100), False, 1)]) == "#645a64"
    assert WP.colour_of([]) is None
    sc = {"buildings": [{"id": 1, "p": []}, {"id": 2, "p": [], "wc": "#ffffff"}, {"p": []}]}
    assert WP.apply(sc, {"1": "#c8a07d", "2": "#000000"}) == 1
    assert sc["buildings"][0]["wc"] == "#c8a07d" and sc["buildings"][1]["wc"] == "#ffffff"


def test_cached_or_in_the_background(tmp_path, monkeypatch):
    route = {"id": "r1", "name": "T", "points": [[LAT0, LON0, 0, 0], [*ll(0, 500), 0, 500]]}
    sc = {"buildings": [{"id": 7, "p": [ll(5, 50), ll(15, 50), ll(15, 60)]}]}
    assert WP.with_walls(route, sc, "", tmp_path) is sc and "walls_pending" not in sc   # no token: nothing
    done = []

    def compute(r, s, tok, cache):
        time.sleep(0.2)
        p = WP.cache_path(cache, r["id"])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"version": WP.VERSION, "colours": {"7": "#c8a07d"}}), encoding="utf-8")
        done.append(s)
    monkeypatch.setattr(WP, "compute", compute)
    WP._jobs.clear()
    out = WP.with_walls(route, sc, "tok", tmp_path)
    assert out["walls_pending"] is True and "wc" not in sc["buildings"][0]
    WP._jobs["r1"].join(5)
    assert done and "tok" not in WP.cache_path(tmp_path, "r1").read_text(encoding="utf-8")
    again = {"buildings": [{"id": 7, "p": []}]}
    WP.with_walls(route, again, "tok", tmp_path)
    assert again["buildings"][0]["wc"] == "#c8a07d" and again["mapillary"] == 1 and "walls_pending" not in again


def test_a_huge_image_is_not_decoded(monkeypatch):
    import io
    buf = io.BytesIO()
    Image.new("RGB", (3000, 2000)).save(buf, "JPEG")

    class Resp:
        def read(self, n=-1): return buf.getvalue()
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(WP.mapillary, "_open", lambda req: Resp())
    try:
        WP._thumb("https://example.invalid/x.jpg")
        assert False, "decoded"
    except ValueError:
        pass


def test_nothing_cached_when_every_photo_fails(tmp_path, monkeypatch):
    route = {"id": "r2", "name": "T", "points": [[LAT0, LON0, 0, 0], [*ll(0, 500), 0, 500]]}
    sc = {"buildings": [{"id": 7, "p": [ll(5, 50), ll(15, 50), ll(15, 60)]}]}
    monkeypatch.setattr(WP, "pick_photos", lambda *a: [{"id": "1"}, {"id": "2"}])
    def boom(*a):
        raise OSError("offline")
    monkeypatch.setattr(WP, "sightings", boom)
    try:
        WP.compute(route, sc, "tok", tmp_path)
        assert False
    except OSError:
        pass
    assert not WP.cache_path(tmp_path, "r2").exists()
